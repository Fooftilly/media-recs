"""Authenticated owner operations. Never mount these on an MCP listener."""

import json
from typing import Annotated, Literal

from fastapi import Body, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

import access
import crossref
import discovery
import launch_guard
import management
import musicbrainz
import open_library
import organizer
import reports
import screen_metadata
import tmdb
import work_merge
from browse import Browse, browse, hidden, queue
from catalog import SAVED_TITLE, WORK_CREDIT, Rule, same_titles
from insights import LibraryReport, Report, library_stats, recommendation_stats
from library import Group, tag_name, upsert_rule
from management import (
    Bulk,
    Edit,
    GroupRename,
    Rename,
    Settings,
    bulk,
    edit,
    merge,
    rename_group,
    retry,
    settings,
)
from media import OwnerMedia
from sessions import history
from taste import ProfileEdit, Reasons
from thumbnails import ThumbnailUnavailable

Rating = Literal["like", "neutral", "dislike"]


class ImportLinks(OwnerMedia):
    urls: list[str] = Field(max_length=200)
    rating: Rating | None = None
    group_id: int | None = None
    title: str = Field(default="", max_length=250)
    tags: list[str] = Field(default_factory=list, max_length=25)
    # Similar items the owner has reviewed, in ID order. Omit to save without a title check.
    separate_from: list[int] | None = Field(default=None, max_length=3)


class PossibleDuplicate(Exception):
    """Roll back a single addition until the owner has seen the similar items."""

    def __init__(self, items):
        self.items = items


class Comment(BaseModel):
    edit_version: int | None = None
    user_comment: str = Field(max_length=2000)
    feedback: Reasons | None = None


class Tags(BaseModel):
    tags: list[str] = Field(min_length=1, max_length=25)


class Feedback(BaseModel):
    edit_version: int | None = None
    rating: Rating | None


def routes(app, db, thumbnails):
    organizer.routes(app, db)
    work_merge.routes(app, db)
    musicbrainz.routes(app)
    open_library.routes(app)
    crossref.routes(app)
    app.get("/screen/providers")(screen_metadata.providers)
    app.post("/screen/search")(screen_metadata.lookup)
    app.post("/screen/tmdb")(tmdb.details)
    app.post("/screen/episodes")(tmdb.episodes)
    app.post("/screen/wikidata")(screen_metadata.supplement)
    app.post("/screen/tvmaze")(screen_metadata.tvmaze_details)
    reports.routes(app, db)
    discovery.routes(app, db)

    @app.get("/items/{item_id}")
    def item_detail(item_id: int):
        with db.transaction(write=False) as conn:
            rows = (
                db.items(item_id=item_id, full=False, include_defaults=True)
                if 0 < item_id < 2**63
                else []
            )
            if not rows:
                raise HTTPException(
                    404, "Item not found. It may have been moved to the recycle bin."
                )
            rows[0]["later"] = bool(
                conn.execute("SELECT 1 FROM watch_later WHERE item_id=?", (item_id,)).fetchone()
            )
            return rows[0]

    @app.get("/items/{item_id}/thumbnail")
    async def thumbnail(item_id: int):
        try:
            data = await thumbnails.get(item_id)
        except ThumbnailUnavailable:
            return Response(status_code=503)
        if not data:
            return Response(status_code=204)
        content_type, body = data
        return Response(
            body, media_type=content_type, headers={"X-Content-Type-Options": "nosniff"}
        )

    @app.put("/items/{item_id}/finished")
    def finished_route(item_id: int, body: management.FinishedEdit):
        return management.set_finished(db, item_id, body)

    @app.post("/bulk")
    def bulk_route(body: Bulk):
        return bulk(db, body)

    @app.put("/items/{item_id}/details")
    def edit_route(item_id: int, body: Edit):
        return edit(db, item_id, body)

    @app.put("/items/{item_id}/progress")
    def progress(item_id: int, body: management.ProgressEdit):
        return management.set_progress(db, item_id, body)

    @app.put("/items/{item_id}/episodes")
    def episodes(item_id: int, body: management.Episode):
        management.mark_episode(db, item_id, body)

    @app.put("/items/{item_id}/episodes/bulk")
    def bulk_episodes(item_id: int, body: management.EpisodeBatch):
        return management.mark_episodes(db, item_id, body)

    @app.put("/groups/{group_id}")
    def rename(group_id: int, body: GroupRename):
        rename_group(db, group_id, body)

    @app.post("/tags/merge")
    def merge_route(body: Rename):
        return merge(db, body)

    @app.get("/sessions")
    def sessions(
        before: Annotated[int, Query(gt=0, le=2**63 - 1)] | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ):
        return history(db, before, limit)

    @app.put("/taste")
    def update_taste(body: ProfileEdit):
        management.save_profile(db, body)

    @app.post("/rules")
    def save_rule(body: Rule):
        with db.transaction() as conn:
            upsert_rule(conn, body)

    @app.delete("/rules/{rule_id}")
    def remove_rule(rule_id: int):
        db.owner_change("DELETE FROM rules WHERE id=?", (rule_id,))

    @app.patch("/settings")
    def settings_route(body: Settings):
        return settings(db, body)

    @app.post("/retry")
    def retry_route():
        return retry(db)

    @app.post("/agents")
    def issue(body: Group):
        return access.issue(db, body.name)

    @app.delete("/agents/{agent_id}")
    def revoke(agent_id: int):
        access.revoke(db, agent_id)

    @app.post("/browsers")
    def remember(request: Request):
        try:
            return access.remember_browser(db, request.headers.get("user-agent", ""))
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None

    @app.delete("/browsers/current")
    def forget_current():
        browser = access.owner_browser.get()
        if browser is None:
            raise HTTPException(409, "This browser is not remembered.")
        access.revoke(db, browser, kind="owner")

    @app.delete("/browsers/{browser_id}")
    def forget(browser_id: int):
        access.revoke(db, browser_id, kind="owner")

    @app.get("/library")
    def library(params: Annotated[Browse, Query()]):
        return browse(db, params, overview=True)

    @app.get("/page")
    def page(params: Annotated[Browse, Query()]):
        return browse(db, params, overview=False)

    @app.post("/items/hidden")
    def hidden_items(
        params: Annotated[Browse, Query()],
        ids: Annotated[list[Annotated[int, Field(gt=0, lt=2**63)]], Body(max_length=5000)],
    ):
        return hidden(db, params, ids)

    @app.get("/insights/library")
    def library_insights(params: Annotated[LibraryReport, Query()]):
        with db.transaction(write=False) as conn:
            return library_stats(conn, params)

    @app.get("/insights")
    def insights(params: Annotated[Report, Query()]):
        with db.transaction(write=False) as conn:
            return recommendation_stats(conn, params)

    @app.get("/connection")
    def connection():
        with db.transaction(write=False) as conn:
            last = conn.execute(
                """SELECT * FROM history WHERE operation != 'save_video'
                AND instr(operation,'browser_')!=1 AND instr(operation,'capture_')!=1
                ORDER BY id DESC LIMIT 1"""
            ).fetchone()
        return {**launch_guard.status(), "last_operation": dict(last) if last else None}

    @app.get("/queue")
    def status():
        with db.transaction(write=False) as conn:
            return queue(conn)

    @app.post("/items")
    def add(body: ImportLinks):
        title = body.title.strip() if len(body.urls) <= 1 else ""
        if len(body.urls) > 1 and body.identity.stored() != "{}":
            raise ValueError(
                "Add one work at a time when specifying identifiers or alternate links."
            )
        if len(body.urls) > 1 and body.screen:
            raise ValueError("Choose one work per metadata match.")
        if len(body.urls) > 1 and (body.creator or body.release_year):
            raise ValueError("Enter creator and year for one work at a time.")
        if len(body.urls) > 1 and body.separate_from is not None:
            raise ValueError("Compare titles for one work at a time.")
        try:
            with db.transaction() as conn:
                added = db.insert(
                    [(url, title, "") for url in (body.urls or [None])],
                    fields=body,
                    source="owner",
                    rating=body.rating,
                    group_id=body.group_id,
                    tags=body.tags,
                )
                if body.separate_from is not None and added[0]["inserted"]:
                    check_title(conn, added[0]["id"], body.separate_from)
                return added
        except PossibleDuplicate as found:
            return [{"inserted": False, "possible": found.items}]

    def check_title(conn, item, reviewed):
        saved = conn.execute(
            f"SELECT media_type,{SAVED_TITLE} FROM items WHERE id=?", (item,)
        ).fetchone()
        matches = same_titles(conn, *saved, exclude=item)
        if matches and matches != reviewed:
            raise PossibleDuplicate(
                [
                    dict(row)
                    for row in conn.execute(
                        f"""SELECT id,media_type,{SAVED_TITLE} AS title,{WORK_CREDIT} AS credit,
                        release_year FROM items WHERE id IN (SELECT value FROM json_each(?))
                        ORDER BY id""",
                        (json.dumps(matches),),
                    )
                ]
            )

    def single(item_id, action, value="", version=None):
        versions = {} if version is None else {item_id: version}
        return management.bulk(
            db, management.Bulk(ids=[item_id], action=action, value=value, versions=versions)
        )

    @app.post("/items/{item_id}/refresh", status_code=202)
    def refresh_metadata(item_id: int):
        single(item_id, "refresh")

    @app.put("/items/{item_id}/comment")
    def set_comment(item_id: int, body: Comment):
        management.set_comment(db, item_id, body.user_comment, body.edit_version, body.feedback)

    @app.post("/items/{item_id}/tags")
    def add_tags(item_id: int, body: Tags):
        return db.add_tags(item_id, body.tags, source="owner")

    @app.delete("/items/{item_id}/tags")
    def remove_tag(item_id: int, tag: str):
        with db.transaction() as conn, organizer.record_edit(conn, "tag", [item_id]):
            db.owner_change(
                "DELETE FROM item_tags WHERE item_id=? AND tag_key=?",
                (item_id, tag_name(tag).casefold()),
            )

    @app.patch("/items/{item_id}")
    def rate(item_id: int, body: Feedback):
        return single(item_id, "rate", body.rating or "", body.edit_version)

    @app.delete("/items/{item_id}")
    def remove(item_id: int, edit_version: int | None = None):
        return single(item_id, "delete", version=edit_version)

    @app.post("/groups")
    def create(body: Group):
        return db.create_group(body)

    @app.delete("/groups/{group_id}")
    def remove_group(group_id: int):
        with db.transaction() as conn:
            organizer.drop_group(conn, group_id)

    @app.post("/groups/{group_id}/{item_id}")
    def attach(group_id: int, item_id: int):
        with db.transaction() as conn, organizer.record_edit(conn, "group", [item_id]):
            return db.attach(item_id, group_id)

    @app.delete("/groups/{group_id}/{item_id}")
    def detach(group_id: int, item_id: int):
        with db.transaction() as conn, organizer.record_edit(conn, "group", [item_id]):
            db.owner_change(
                "DELETE FROM memberships WHERE group_id=? AND item_id=?", (group_id, item_id)
            )

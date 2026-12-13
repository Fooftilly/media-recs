"""Owner-only edits. Each bulk request commits all changes together."""

import json
import sqlite3
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

import media
from catalog import validate_corrections
from library import Group, add_membership, insert_tags, tag_name
from organizer import record_edit, renamed_views
from taste import write_profile

QUEUE = "metadata_status='queued',next_refresh=-1,revision=revision+1,failure=NULL"


class Bulk(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    action: Literal["rate", "tag", "group", "delete", "refresh", "status"]
    value: str = ""
    tags: list[str] = Field(default_factory=list, max_length=25)
    group_id: int | None = None
    versions: dict[int, int] = Field(default_factory=dict)


class Settings(BaseModel):
    automatic: bool | None = None
    days: int | None = Field(default=None, ge=1, le=3650)
    retry_hours: int | None = Field(default=None, ge=1, le=8760)


class GroupRename(Group):
    previous: str | None = None


def rename_group(library, group_id, body):
    with library.transaction() as db:
        if not db.execute(
            "UPDATE topics SET name=? WHERE id=? AND (? IS NULL OR name=? COLLATE BINARY)",
            (body.name, group_id, body.previous, body.previous),
        ).rowcount:
            raise StaleEdit("This group changed. Refresh and review it before renaming.")


class Rename(BaseModel):
    old: str
    new: str


class Edit(media.OwnerMedia):
    title: str = Field(max_length=250)
    corrections: dict
    discard_progress: bool = False
    edit_version: int | None = None


class StaleEdit(ValueError):
    pass


def check_version(db, item, version):
    row = db.execute("SELECT edit_version FROM items WHERE id=?", (item,)).fetchone()
    if row is None:
        raise ValueError("A selected item no longer exists.")
    if version is not None and row[0] != version:
        raise StaleEdit("This item changed. Refresh and review it before saving.")


def save_profile(library, body):
    with library.transaction() as db:
        if not write_profile(db, body.profile, body.revision):
            raise StaleEdit(
                "Taste profile changed. Refresh and review the new values before saving."
            )


def set_comment(library, item_id, comment, version, feedback):
    with library.transaction() as db:
        check_version(db, item_id, version)
        db.execute(
            """UPDATE items SET user_comment=?, feedback=coalesce(?,feedback) WHERE id=?""",
            (comment.strip(), json.dumps(feedback) if feedback is not None else None, item_id),
        )


def bulk(library, body: Bulk):
    if body.action == "rate" and body.value not in ("", "like", "neutral", "dislike"):
        raise ValueError("Invalid rating.")
    if body.action == "status" and body.value not in get_args(media.ReviewStatus):
        raise ValueError("Invalid status.")
    with library.transaction() as db, record_edit(db, body.action, body.ids):
        for item in set(body.ids):
            check_version(db, item, body.versions.get(item))
            if body.action == "delete":
                db.execute("DELETE FROM items WHERE id=?", (item,))
            elif body.action == "rate":
                db.execute("UPDATE items SET rating=? WHERE id=?", (body.value or None, item))
            elif body.action == "status":
                db.execute("UPDATE items SET status=? WHERE id=?", (body.value, item))
            elif body.action == "tag":
                insert_tags(db, item, body.tags, "owner")
            elif body.action == "group":
                if not body.group_id:
                    raise ValueError("Choose a group.")
                add_membership(db, item, body.group_id)
            else:
                db.execute(f"UPDATE items SET {QUEUE} WHERE id=? AND kind!='work'", (item,))


def edit(library, item_id: int, body: Edit):
    validate_corrections(body.corrections)
    with library.transaction() as db:
        check_version(db, item_id, body.edit_version)
        row = db.execute(
            "SELECT kind,media_type,creator,release_year,screen FROM items WHERE id=?", (item_id,)
        ).fetchone()
        media_type = body.media_type or row["media_type"]
        creator = body.creator.strip() if "creator" in body.model_fields_set else row["creator"]
        year = body.release_year if "release_year" in body.model_fields_set else row["release_year"]
        screen = body.screen
        saved = json.loads(row["screen"])
        if "screen" not in body.model_fields_set and media_type == row["media_type"]:
            screen = media.ScreenDetails.model_validate(saved) if saved else None
        if saved and saved.get("watched_episodes"):
            previous = media.ScreenDetails.model_validate(saved)
            if screen and screen.identity == previous.identity:
                screen.watched_episodes = previous.watched_episodes
            elif not body.discard_progress:
                raise ValueError(
                    "Changing this match would remove watched episodes. Confirm in the owner editor."
                )
        elif screen and screen.watched_episodes:
            raise ValueError("Use episode controls to change progress.")
        title = body.title.strip()
        key = (
            media.work_key(media_type, title, creator, year, screen)
            if row["kind"] == "work"
            else None
        )
        try:
            db.execute(
                "UPDATE items SET title=?,corrections=?,media_type=?,creator=?,release_year=?,work_key=?,screen=? WHERE id=?",
                (
                    title,
                    json.dumps(body.corrections),
                    media_type,
                    creator,
                    year,
                    key,
                    screen.model_dump_json() if screen else "null",
                    item_id,
                ),
            )
        except sqlite3.IntegrityError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                raise ValueError("This work is already saved.") from error
            raise


class Episode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_version: int
    season: media.SeasonNumber
    episode: media.EpisodeNumber
    watched: bool


def mark_episode(library, item_id, change):
    with library.transaction() as db:
        check_version(db, item_id, change.edit_version)
        row = db.execute("SELECT screen,media_type FROM items WHERE id=?", (item_id,)).fetchone()
        if row["media_type"] != "tv_show" or not (saved := json.loads(row["screen"])):
            raise ValueError("Choose a TV match first.")
        screen = media.ScreenDetails.model_validate(saved)
        watched = set(screen.watched_episodes)
        key = (change.season, change.episode)
        if change.watched:
            watched.add(key)
        else:
            watched.discard(key)
        if len(watched) > 20000:
            raise ValueError("Episode tracking limit reached.")
        screen.watched_episodes = sorted(watched)
        db.execute(
            """UPDATE items SET screen=?, status=CASE WHEN status='pending' AND ?
            THEN 'in_progress' ELSE status END WHERE id=?""",
            (screen.model_dump_json(), change.watched, item_id),
        )


class AgentChanges(media.MediaFields):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=250)
    screen: media.ScreenMatch | None = None


def edit_media(library, item_id, version, changes, agent):
    patch = changes.model_dump(exclude_unset=True)
    if not patch or any(patch[k] is None for k in ("title", "media_type") if k in patch):
        raise ValueError("Specify changed fields. Title and type cannot be null.")
    with library.transaction() as db:
        check_version(db, item_id, version)
        row = db.execute(
            "SELECT title,media_type,corrections,url FROM items WHERE id=?", (item_id,)
        ).fetchone()
        data = dict(
            title=row["title"],
            media_type=row["media_type"],
            corrections=json.loads(row["corrections"]),
            edit_version=version,
        )
        data.update(patch)
        body = Edit.model_validate(data)
        if body.screen:
            from library import imdb_title

            if imdb := imdb_title(row["url"]):
                if body.screen.imdb_id and body.screen.imdb_id != imdb:
                    raise ValueError("The IMDb URL and metadata identify different titles.")
                body.screen.imdb_id = imdb
        with record_edit(db, "agent edit", [item_id], agent=agent):
            edit(library, item_id, body)
        return {
            "id": item_id,
            "edit_version": db.execute(
                "SELECT edit_version FROM items WHERE id=?", (item_id,)
            ).fetchone()[0],
        }


def recycle_media(library, item_id, version, agent):
    with library.transaction() as db:
        check_version(db, item_id, version)
        with record_edit(db, "delete", [item_id], agent=agent):
            db.execute("DELETE FROM items WHERE id=?", (item_id,))
    return {"id": item_id, "recycled": True}


def merge(library, body: Rename):
    old = tag_name(body.old).casefold()
    name = tag_name(body.new)
    with library.transaction() as db:
        ids = [r[0] for r in db.execute("SELECT item_id FROM item_tags WHERE tag_key=?", (old,))]
        changes = renamed_views(db, old, name)
        with record_edit(db, "tag", ids, views=changes):
            rename_tag(db, old, name)
            db.executemany(
                "UPDATE saved_views SET spec=? WHERE id=?",
                [(spec, key) for key, spec in changes.items()],
            )


def rename_tag(db, old, name):
    if old != name.casefold():
        db.execute(
            """DELETE FROM item_tags WHERE tag_key=? AND item_id IN
                (SELECT item_id FROM item_tags WHERE tag_key=?)""",
            (old, name.casefold()),
        )
    db.execute(
        "UPDATE item_tags SET name=?,tag_key=? WHERE tag_key=?",
        (name, name.casefold(), old),
    )


def settings(library, body: Settings):
    with library.transaction() as db:
        db.execute(
            """UPDATE settings SET automatic=coalesce(?,automatic),
               days=coalesce(?,days),retry_hours=coalesce(?,retry_hours)""",
            (body.automatic, body.days, body.retry_hours),
        )
        if body.days is None and body.retry_hours is None:
            return
        days, retry_hours = db.execute("SELECT days,retry_hours FROM settings").fetchone()
        db.execute(
            """UPDATE items SET next_refresh=last_attempt+CASE WHEN metadata_status='failed'
                   THEN ? ELSE ? END WHERE last_attempt IS NOT NULL AND next_refresh>0""",
            (retry_hours * 3600, days * 86400),
        )


def retry(library):
    with library.transaction() as db:
        return {
            "queued": db.execute(
                f"UPDATE items SET {QUEUE} WHERE metadata_status='failed'"
            ).rowcount
        }

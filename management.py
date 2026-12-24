"""Owner-only edits. Each bulk request commits all changes together."""

import json
import sqlite3
from datetime import date
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

import media
import metadata
import work_identity as works
from catalog import set_status, validate_corrections
from library import (
    Group,
    add_membership,
    bind_imdb,
    insert_tags,
    screen_claims,
    screen_item,
    tag_name,
)
from organizer import record_edit, remember, renamed_views
from taste import write_profile

QUEUE = "metadata_status='queued',next_refresh=-1,revision=revision+1,failure=NULL"


class Bulk(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    action: Literal["rate", "favorite", "tag", "group", "delete", "refresh", "status"]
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
    if body.action == "favorite" and body.value not in ("set", "clear"):
        raise ValueError("Choose set or clear for Favorites.")
    if body.action == "rate" and body.value not in ("", "like", "neutral", "dislike"):
        raise ValueError("Invalid rating.")
    if body.action == "status" and body.value not in get_args(media.ReviewStatus):
        raise ValueError("Invalid status.")
    with library.transaction() as db, record_edit(db, body.action, body.ids) as receipt:
        for item in set(body.ids):
            check_version(db, item, body.versions.get(item))
            if body.action == "delete":
                db.execute("DELETE FROM items WHERE id=?", (item,))
            elif body.action == "favorite":
                db.execute(
                    "UPDATE items SET favorite=? WHERE id=? AND favorite!=?",
                    (body.value == "set", item, body.value == "set"),
                )
            elif body.action == "rate":
                db.execute("UPDATE items SET rating=? WHERE id=?", (body.value or None, item))
            elif body.action == "status":
                set_status(db, item, body.value)
            elif body.action == "tag":
                insert_tags(db, item, body.tags, "owner")
            elif body.action == "group":
                if not body.group_id:
                    raise ValueError("Choose a group.")
                add_membership(db, item, body.group_id)
            else:
                db.execute(f"UPDATE items SET {QUEUE} WHERE id=? AND kind!='work'", (item,))
    return receipt or None


def edit(library, item_id: int, body: Edit):
    if "identity" in body.model_fields_set and body.edit_version is None:
        raise ValueError("Review the current item before changing its identity.")
    with library.transaction() as db:
        write_details(db, item_id, body)


def write_details(db, item_id, body: Edit, *, check_new_matches=False):
    validate_corrections(body.corrections)
    check_version(db, item_id, body.edit_version)
    row = db.execute(
        "SELECT kind,media_type,title,creator,release_year,screen,url,progress,work_key,identity FROM items WHERE id=?",
        (item_id,),
    ).fetchone()
    media_type = body.media_type or row["media_type"]
    creator = body.creator.strip() if "creator" in body.model_fields_set else row["creator"]
    year = body.release_year if "release_year" in body.model_fields_set else row["release_year"]
    screen = body.screen
    saved = json.loads(row["screen"])
    previous = media.ScreenDetails.model_validate(saved) if saved else None
    if "screen" not in body.model_fields_set and media_type == row["media_type"]:
        screen = previous
    bind_imdb(screen, row["url"])
    previous_identity = works.Identity.model_validate_json(row["identity"])
    work = works.prepare(
        body.identity if "identity" in body.model_fields_set else previous_identity,
        media_type,
        row["url"],
        screen,
    )
    if works.find(db, work.keys(), item_id):
        raise ValueError("A source or identifier belongs to another item. Review duplicates first.")
    if check_new_matches and screen:
        current = screen_claims(previous, row["url"])
        restored = screen_claims(screen, row["url"])
        added = dict(restored.items() - current.items())
        if added and screen_item(db, added, exclude_id=item_id):
            raise ValueError("Another item already holds this screen match.")
    if previous and previous.watched_episodes:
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
        media.work_key(media_type, title, creator, year, screen, work)
        if row["kind"] == "work"
        else None
    )
    if row["progress"] != "null":
        # URL and YouTube IDs cannot change. Guard the owner-supplied work details too.
        changed = (
            key != row["work_key"]
            if key
            else (media_type, title, creator, year)
            != (row["media_type"], row["title"].strip(), row["creator"], row["release_year"])
        )
        if changed or previous_identity.qualifier() != work.qualifier():
            raise ValueError(
                "Reset reading or course progress before changing the work or edition."
            )
    try:
        db.execute(
            "UPDATE items SET title=?,corrections=?,media_type=?,creator=?,release_year=?,work_key=?,screen=?,identity=? WHERE id=?",
            (
                title,
                json.dumps(body.corrections),
                media_type,
                creator,
                year,
                key,
                screen.model_dump_json() if screen else "null",
                work.stored(),
                item_id,
            ),
        )
    except sqlite3.IntegrityError as error:
        if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise ValueError("This work is already saved.") from error
        raise


class ProgressEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_version: int = Field(strict=True, ge=0)
    media_type: media.MediaType
    progress: media.WorkProgress | None


def set_progress(library, item_id, change):
    with library.transaction() as db:
        check_version(db, item_id, change.edit_version)
        row = db.execute("SELECT media_type, progress FROM items WHERE id=?", (item_id,)).fetchone()
        if row["media_type"] != change.media_type:
            raise StaleEdit("The media type changed. Refresh and review this item.")
        before = json.loads(row["progress"])
        value = change.progress
        if value:
            value.check_type(row["media_type"])
            if before and before["edition"] != value.edition:
                raise ValueError("Reset progress before changing the edition or course version.")
        if before == (value.model_dump() if value else None):
            raise ValueError("No change to progress.")
        with record_edit(db, "progress", [item_id]) as receipt:
            db.execute(
                """UPDATE items SET progress=?, status=CASE WHEN status='pending' AND ?
                   THEN 'in_progress' ELSE status END WHERE id=?""",
                (
                    value.model_dump_json() if value else "null",
                    bool(value and value.position),
                    item_id,
                ),
            )
        return receipt


class FinishedEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_version: int = Field(strict=True, ge=0)
    finished: date | None


def set_finished(library, item_id, change):
    if change.finished and change.finished > date.today():
        raise ValueError("Choose today or an earlier date.")
    with library.transaction() as db:
        check_version(db, item_id, change.edit_version)
        if db.execute("SELECT status FROM items WHERE id=?", (item_id,)).fetchone()[0] != "watched":
            raise ValueError("Only completed items have a finished date.")
        with record_edit(db, "finished", [item_id]) as receipt:
            db.execute(
                "UPDATE items SET finished=? WHERE id=?",
                (change.finished and change.finished.isoformat(), item_id),
            )
        return receipt or None


class Episode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_version: int
    season: media.SeasonNumber
    episode: media.EpisodeNumber
    watched: bool


class EpisodeBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_version: int = Field(strict=True, ge=0)
    provider: Literal["TMDB", "TVmaze"]
    source_id: str = Field(pattern=r"^[1-9][0-9]{0,23}$")
    episodes: list[tuple[media.SeasonNumber, media.EpisodeNumber]] = Field(
        min_length=1, max_length=20000
    )


def episode_match(db, item_id, version):
    check_version(db, item_id, version)
    row = db.execute("SELECT screen,media_type FROM items WHERE id=?", (item_id,)).fetchone()
    if row["media_type"] != "tv_show" or not (saved := json.loads(row["screen"])):
        raise ValueError("Choose a TV match first.")
    return media.ScreenDetails.model_validate(saved)


def save_progress(db, item_id, screen, watched, advance):
    if len(watched) > 20000:
        raise ValueError("Episode tracking limit reached.")
    screen.watched_episodes = sorted(watched)
    db.execute(
        """UPDATE items SET screen=?, status=CASE WHEN status='pending' AND ?
        THEN 'in_progress' ELSE status END WHERE id=?""",
        (screen.model_dump_json(), advance, item_id),
    )


def mark_episode(library, item_id, change):
    with library.transaction() as db:
        screen = episode_match(db, item_id, change.edit_version)
        watched = set(screen.watched_episodes)
        key = (change.season, change.episode)
        if change.watched:
            watched.add(key)
        else:
            watched.discard(key)
        save_progress(db, item_id, screen, watched, change.watched)


def mark_episodes(library, item_id, change):
    # Only add the exact pairs confirmed in the preview. A count is not an airing schedule.
    with library.transaction() as db:
        screen = episode_match(db, item_id, change.edit_version)
        if (screen.provider, screen.source_id) != (change.provider, change.source_id):
            raise StaleEdit("The series match changed. Refresh before marking episodes.")
        additions = set(change.episodes)
        if len(additions) != len(change.episodes) or not additions.isdisjoint(
            screen.watched_episodes
        ):
            raise ValueError("Preview distinct, unwatched episodes first.")
        with record_edit(db, "episodes", [item_id]) as receipt:
            save_progress(db, item_id, screen, additions.union(screen.watched_episodes), True)
        return dict(added=len(additions), undo_id=receipt["undo_id"])


class AgentChanges(media.MediaFields):
    identity: works.Identity | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=250)
    screen: media.ScreenMatch | None = None


def agent_details(db, item_id):
    row = db.execute(
        "SELECT title,media_type,creator,release_year,screen,identity,corrections FROM items WHERE id=?",
        (item_id,),
    ).fetchone()
    if not row:
        raise ValueError("This item no longer exists.")
    fields = dict(row)
    fields["corrections"] = json.loads(fields["corrections"])
    fields["identity"] = json.loads(fields["identity"])
    # Normalize missing optional fields without ever recording owner progress.
    if screen := json.loads(fields["screen"]):
        fields["screen"] = media.ScreenDetails.model_validate(screen).model_dump(
            mode="json", exclude={"watched_episodes"}
        )
    else:
        fields["screen"] = None
    return fields


def details_delta(before, after):
    return {key: [value, after[key]] for key, value in before.items() if value != after[key]}


def remember_agent_edit(db, item_id, agent, before, after):
    fields = details_delta(before, after)
    if not fields:
        return
    data = {"id": item_id, "fields": fields}
    if before["screen"] and after["screen"] and "screen" in fields:
        old, new = fields["screen"]
        identity = media.ScreenMatch.model_validate(old).identity
        if identity == media.ScreenMatch.model_validate(new).identity:
            # A refresh of the same work can be undone field by field.
            del fields["screen"]
            data["identity"] = identity
            data["metadata"] = details_delta(old, new)
    remember(db, "agent edit", f"{agent} · #{item_id} · {before['title']}", data)


def undo_agent_edit(db, data):
    item_id = data["id"]
    current = agent_details(db, item_id)

    def restore(values, changes):
        for key, (old, new) in changes.items():
            if values[key] != new:
                raise ValueError("A later change to the same field prevents undo.")
            values[key] = old

    restore(current, data["fields"])
    if "metadata" in data:
        screen = current["screen"]
        if not screen or media.ScreenMatch.model_validate(screen).identity != tuple(
            data["identity"]
        ):
            raise ValueError("The screen match changed. Cannot undo these metadata edits.")
        restore(screen, data["metadata"])
    body = Edit.model_validate(current)
    # Recompute the work key from the merged fields. The normal write also
    # preserves progress for the same match and rejects a destructive switch.
    write_details(db, item_id, body, check_new_matches=True)


def edit_media(library, item_id, version, changes, agent):
    patch = changes.model_dump(exclude_unset=True)
    if not patch or any(patch[k] is None for k in ("title", "media_type") if k in patch):
        raise ValueError("Specify changed fields. Title and type cannot be null.")
    with library.transaction() as db:
        check_version(db, item_id, version)
        before = agent_details(db, item_id)
        data = dict(
            title=before["title"],
            media_type=before["media_type"],
            corrections=before["corrections"],
            edit_version=version,
        )
        if "identity" in patch:
            if changes.identity is None:
                raise ValueError("Supply a work identity.")
            changes.identity.check_agent(works.Identity.model_validate(before["identity"]))
            from catalog import rules

            if works.source_block(rules(db), changes.identity):
                raise ValueError("Excluded site")
        data.update(patch)
        body = Edit.model_validate(data)
        write_details(db, item_id, body)
        remember_agent_edit(db, item_id, agent, before, agent_details(db, item_id))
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
                   THEN ? ELSE ? END WHERE last_attempt IS NOT NULL AND next_refresh>0
                   AND failure IS NOT ?""",
            (retry_hours * 3600, days * 86400, metadata.RATE_LIMITED),
        )


def retry(library):
    with library.transaction() as db:
        return {
            "queued": db.execute(
                f"UPDATE items SET {QUEUE} WHERE metadata_status='failed'"
            ).rowcount
        }

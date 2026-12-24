"""Local YouTube companion. Keys save videos by default. Optional grants apply per action."""

from typing import Annotated, Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

import access
from catalog import Rule, set_status
from library import WATCH_PREFIX, Group, add_membership, insert_tags, upsert_rule
from organizer import record_edit

SAVE_PATH = "/companion/videos"


ACTION_PATH = "/companion/action"
Scope = Literal[
    "tag_suggestions",
    "status",
    "details",
    "rate",
    "tag",
    "group",
    "progress",
    "watched",
    "block_channel",
]


class BrowserKey(Group):
    scopes: list[Scope] = Field(default_factory=list, max_length=9)


class CheckKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["permissions"]


class Permissions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: list[Scope] = Field(max_length=9)
    scopes: list[Scope] = Field(max_length=9)


class BlockChannel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["block_channel"]
    channel_id: str = Field(pattern=r"^UC[A-Za-z0-9_-]{22}$")


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")


class Lookup(Target):
    action: Literal["status", "details", "watched", "resume", "watch_target"]


class Rate(Target):
    action: Literal["rate"]
    rating: Literal["like", "dislike", "neutral"]


class SaveRating(Target):
    action: Literal["save_rate"]
    rating: Literal["like", "dislike", "neutral"]
    title: str = Field(default="", max_length=250)


class TagSuggestions(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["tag_suggestions"]
    prefix: str = Field(min_length=1, max_length=60)


class Tag(Target):
    action: Literal["tag"]
    tags: list[str] = Field(min_length=1, max_length=25)


class Assign(Target):
    action: Literal["group"]
    group: str = Field(min_length=1, max_length=80)


class Completion(Target):
    action: Literal["complete"]
    item_id: int = Field(gt=0, strict=True)
    revision: int = Field(ge=0, strict=True)


class Progress(Target):
    action: Literal["progress"]
    seconds: int = Field(ge=0, le=31536000, strict=True)
    item_id: int = Field(gt=0, strict=True)
    revision: int | None = Field(default=None, ge=0, strict=True)


Action = Annotated[
    CheckKey
    | BlockChannel
    | Lookup
    | Rate
    | SaveRating
    | TagSuggestions
    | Tag
    | Assign
    | Progress
    | Completion,
    Field(discriminator="action"),
]


def apply(db, body):
    row = db.execute(
        "SELECT id,rating,user_comment,status FROM items WHERE youtube_id=?", (body.video_id,)
    ).fetchone()
    if body.action == "status":
        return {"saved": bool(row), "rated": bool(row and row["rating"] is not None)}
    if not row:
        raise HTTPException(404, "Save this video first.")
    item = row["id"]
    if body.action == "details":
        return {"rating": row["rating"], "comment": row["user_comment"]}
    if body.action in ("resume", "watch_target", "progress", "complete"):
        position = db.execute(
            "SELECT seconds,revision FROM playback WHERE item_id=?", (item,)
        ).fetchone()
        seconds, revision = position or (0, 0)
        if body.action in ("resume", "watch_target"):
            # Record even a zero baseline so recycle undo can advance every
            # revision already handed out for this item.
            if position is None:
                db.execute("INSERT INTO playback VALUES(?,0,0)", (item,))
            target = {"item_id": item, "revision": revision}
            if body.action == "resume":
                target["seconds"] = seconds
            return target
        # A delayed reset can overwrite newer progress just like a delayed seek.
        if body.item_id != item or position is None or body.revision != revision:
            raise HTTPException(409, "Playback changed. Resume or restart this video.")
        # Completion invalidates outstanding progress even for watched-only keys.
        db.execute(
            "UPDATE playback SET seconds=?,revision=revision+1 WHERE item_id=?",
            (body.seconds if isinstance(body, Progress) else 0, item),
        )
        if isinstance(body, Completion):
            mark_watched(db, item)
        return {"ok": True, "item_id": item, "revision": revision + 1}
    if isinstance(body, (Rate, SaveRating)):
        if row["rating"] != body.rating:
            with record_edit(db, "rate", [item]):
                db.execute("UPDATE items SET rating=? WHERE id=?", (body.rating, item))
    elif isinstance(body, Tag):
        with record_edit(db, "tag", [item]):
            insert_tags(db, item, body.tags, "owner")
    elif isinstance(body, Assign):
        group = db.execute("SELECT id FROM topics WHERE name=?", (body.group.strip(),)).fetchone()
        if not group:
            raise HTTPException(404, "Choose an existing group.")
        with record_edit(db, "group", [item]):
            add_membership(db, item, group[0])
    elif body.action == "watched":
        mark_watched(db, item)
    return {"ok": True}


def mark_watched(db, item):
    with record_edit(db, "status", [item]):
        status = db.execute("SELECT status FROM items WHERE id=?", (item,)).fetchone()[0]
        if status in ("pending", "in_progress"):
            set_status(db, item, "watched")


class Video(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    title: str = Field(default="", max_length=250)


def authenticate(library, header):
    with library.connect() as db:
        return access.companion_name(db, header)


def routes(app, library):
    @app.post("/companion/keys")
    def issue(body: BrowserKey):
        return access.issue(library, body.name, kind="youtube", scopes=body.scopes)

    @app.put("/companion/keys/{key_id}/permissions")
    def permissions(key_id: int, body: Permissions):
        with library.transaction() as db:
            if not db.execute(
                "SELECT 1 FROM credentials WHERE id=? AND instr(digest,?)=1",
                (key_id, access.COMPANION_PREFIX),
            ).fetchone():
                raise HTTPException(404, "Browser key no longer exists.")
            current = {
                row[0]
                for row in db.execute(
                    "SELECT scope FROM browser_grants WHERE credential_id=?", (key_id,)
                )
            }
            if current != set(body.previous):
                raise HTTPException(409, "Permissions changed. Refresh and review this key again.")
            db.execute("DELETE FROM browser_grants WHERE credential_id=?", (key_id,))
            db.executemany(
                "INSERT INTO browser_grants VALUES(?,?)",
                [(key_id, scope) for scope in set(body.scopes)],
            )
            access.record(db, "browser_permissions", "ok")
        return {"ok": True}

    @app.post(ACTION_PATH)
    def action(request: Request, body: Action):
        header = request.headers.get("authorization", "")
        with library.transaction() as db:
            name = access.companion_name(db, header)
            if not name or name != access.identity.get():
                raise HTTPException(401, "Reconnect the YouTube companion.")
            if isinstance(body, CheckKey):
                scopes = [
                    row[0]
                    for row in db.execute(
                        """SELECT scope FROM browser_grants JOIN credentials ON credential_id=id
                    WHERE name=? ORDER BY scope""",
                        (name,),
                    )
                ]
                access.record(db, "browser_permissions", "ok")
                return {"name": name, "scopes": scopes}
            scope = {
                "resume": "progress",
                "save_rate": "rate",
                "watch_target": "watched",
                "complete": "watched",
            }.get(body.action, body.action)
            if not db.execute(
                """SELECT 1 FROM browser_grants JOIN credentials ON credential_id=id
              WHERE name=? AND scope=?""",
                (name, scope),
            ).fetchone():
                raise HTTPException(403, "Browser key lacks this permission.")
            if isinstance(body, BlockChannel):
                upsert_rule(db, Rule(kind="channel", value=body.channel_id))
                result = {"ok": True}
            elif isinstance(body, TagSuggestions):
                result = {"tags": [r["name"] for r in library.list_tags(body.prefix, 12, 0)]}
            else:
                if isinstance(body, SaveRating):
                    library.insert(
                        [(WATCH_PREFIX + body.video_id, body.title.strip(), "")],
                        source="owner",
                        skip_known=True,
                    )
                result = apply(db, body)
            access.record(db, "browser_" + body.action, "ok")
            return result

    @app.delete("/companion/keys/{key_id}")
    def revoke(key_id: int):
        access.revoke(library, key_id, kind="youtube")

    @app.post(SAVE_PATH)
    def save(request: Request, body: Video):
        # Check the key under the same write lock as the insert and audit record.
        header = request.headers.get("authorization", "")
        with library.transaction() as db:
            name = access.companion_name(db, header)
            if not name or name != access.identity.get():
                raise HTTPException(401, "Connect the YouTube companion in Library tools.")
            (row,) = library.insert(
                [(WATCH_PREFIX + body.video_id, body.title.strip(), "")],
                source="owner",
                skip_known=True,
            )
            access.record(db, "save_video", "added" if row["inserted"] else "existing")
            return {"inserted": row["inserted"]}

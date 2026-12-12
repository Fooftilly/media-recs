"""Owner-only edits. Each bulk request commits all changes together."""

import http.client
import json
import re
from typing import Literal

from fastapi import Response
from pydantic import BaseModel, Field

import access
from catalog import Rule, rules
from library import Group, insert_tags, tag_name, upsert_rule

QUEUE = "metadata_status='queued',next_refresh=-1,revision=revision+1,failure=NULL"


class Bulk(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    action: Literal["rate", "tag", "group", "delete", "refresh", "status"]
    value: str = ""
    tags: list[str] = Field(default_factory=list, max_length=25)
    group_id: int | None = None


class Settings(BaseModel):
    automatic: bool | None = None
    days: int | None = Field(default=None, ge=1, le=3650)
    retry_hours: int | None = Field(default=None, ge=1, le=8760)


class Rename(BaseModel):
    old: str
    new: str


class Edit(BaseModel):
    title: str = Field(max_length=250)
    corrections: dict[str, str | int]


def dashboard(library):
    with library.connect() as db:
        db.execute("BEGIN")
        cfg = dict(db.execute("SELECT * FROM settings").fetchone())
        counts = dict(
            db.execute("SELECT metadata_status,count(*) FROM items GROUP BY metadata_status")
        )
        manual = db.execute("SELECT count(*) FROM items WHERE next_refresh=-1").fetchone()[0]
        due = db.execute("SELECT count(*) FROM items WHERE next_refresh<=unixepoch()").fetchone()[0]
        active = db.execute("SELECT active FROM runtime").fetchone()[0]
        stats = dict(
            db.execute("""SELECT count(*) total,count(rating) rated,
            count(*) FILTER(WHERE source='agent') recommended,
            count(*) FILTER(WHERE source='agent' AND rating='like') accepted,
            count(*) FILTER(WHERE status='watched') watched,
            count(*) FILTER(WHERE status='dismissed') dismissed FROM items""").fetchone()
        )
        return {
            "settings": cfg,
            "queue": counts,
            "due": due,
            "manual": manual,
            "active": active,
            "stats": stats,
            "rules": rules(db),
            "agents": [
                dict(r) for r in db.execute("SELECT id,name,created FROM credentials ORDER BY name")
            ],
            "history": [
                dict(r) for r in db.execute("SELECT * FROM history ORDER BY id DESC LIMIT 100")
            ],
        }


def routes(app, library):
    @app.get("/items/{item_id}/thumbnail")
    def thumbnail(item_id: int):
        # Even an idle tab must check the current setting before a new lookup.
        with library.connect() as db:
            row = db.execute(
                """SELECT youtube_id FROM items WHERE id=? AND kind='video'
                   AND (SELECT automatic FROM settings WHERE id=1)""",
                (item_id,),
            ).fetchone()
        if not row or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", row[0]):
            return Response(status_code=204)

        client = http.client.HTTPSConnection("i.ytimg.com", timeout=5)
        try:
            client.request("GET", f"/vi/{row[0]}/mqdefault.jpg")
            response = client.getresponse()
            if response.status == 200 and response.getheader("Content-Type") == "image/jpeg":
                limit = 512 * 1024
                data = response.read(limit + 1)
                if 0 < len(data) <= limit:
                    return Response(data, media_type="image/jpeg")
        except (OSError, http.client.HTTPException):
            return Response(status_code=502)
        finally:
            client.close()
        return Response(status_code=204)

    @app.post("/bulk")
    def bulk(body: Bulk):
        with library.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for item in set(body.ids):
                if not db.execute("SELECT 1 FROM items WHERE id=?", (item,)).fetchone():
                    raise ValueError("A selected item no longer exists.")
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
                    db.execute(
                        "INSERT INTO memberships VALUES(?,?) ON CONFLICT DO NOTHING",
                        (item, body.group_id),
                    )
                else:
                    db.execute(f"UPDATE items SET {QUEUE} WHERE id=?", (item,))

    @app.put("/items/{item_id}/details")
    def edit(item_id: int, body: Edit):
        allowed = {
            "title",
            "description",
            "channel",
            "channel_id",
            "author",
            "language",
            "published",
            "duration_seconds",
        }
        for key, value in body.corrections.items():
            if key not in allowed or len(str(value)) > 5000:
                raise ValueError("Invalid correction field or length.")
            if key == "duration_seconds":
                if not isinstance(value, int) or value < 0:
                    raise ValueError("Duration must be a nonnegative integer.")
            elif not isinstance(value, str):
                raise ValueError("Use text for metadata fields.")
        library.owner_change(
            "UPDATE items SET title=?,corrections=? WHERE id=?",
            (body.title.strip(), json.dumps(body.corrections), item_id),
        )

    @app.put("/groups/{group_id}")
    def rename(group_id: int, body: Group):
        library.owner_change("UPDATE topics SET name=? WHERE id=?", (body.name, group_id))

    @app.post("/tags/merge")
    def merge(body: Rename):
        old = tag_name(body.old).casefold()
        name = tag_name(body.new)
        with library.connect() as db:
            db.execute("BEGIN IMMEDIATE")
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

    @app.post("/rules")
    def save_rule(body: Rule):
        with library.connect() as db:
            upsert_rule(db, body)

    @app.delete("/rules/{rule_id}")
    def remove_rule(rule_id: int):
        library.owner_change("DELETE FROM rules WHERE id=?", (rule_id,))

    @app.patch("/settings")
    def settings(body: Settings):
        with library.connect() as db:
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

    @app.post("/retry")
    def retry():
        with library.connect() as db:
            return {
                "queued": db.execute(
                    f"UPDATE items SET {QUEUE} WHERE metadata_status='failed'"
                ).rowcount
            }

    @app.post("/agents")
    def issue(body: Group):
        return access.issue(library, body.name)

    @app.delete("/agents/{agent_id}")
    def revoke(agent_id: int):
        library.owner_change("DELETE FROM credentials WHERE id=?", (agent_id,))

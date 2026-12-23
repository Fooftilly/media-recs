"""Owner-only review, merge and recovery of duplicate works."""

import hashlib
import json

from pydantic import BaseModel, Field

import media
import organizer
import work_identity as works
from management import StaleEdit, check_version


class Merge(BaseModel):
    review: str = Field(pattern="^[a-f0-9]{64}$")


def capture(db, item):
    if not 0 < item < 2**63:
        raise ValueError("Invalid item number.")
    data = organizer.capture(db, "delete", [item])
    if not data["items"]:
        raise ValueError("Item no longer exists.")
    return data


def fingerprint(*records):
    return hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()


def position(data):
    return data["watch_later"][0]["position"] if data["watch_later"] else None


def summary(data):
    row = data["items"][0]
    screen = json.loads(row["screen"]) or {}
    return dict(
        id=row["id"],
        title=row["title"] or json.loads(row["metadata"]).get("title"),
        url=row["url"],
        youtube_id=row["youtube_id"],
        creator=row["creator"],
        year=row["release_year"],
        media_type=row["media_type"],
        identity=json.loads(row["identity"]),
        rating=row["rating"],
        favorite=bool(row["favorite"]),
        status=row["status"],
        comment=row["user_comment"],
        feedback=json.loads(row["feedback"]),
        progress=json.loads(row["progress"]),
        episodes=len(screen.get("watched_episodes", [])),
        provider=screen.get("provider"),
        provider_id=screen.get("source_id"),
        tags=len(data["item_tags"]),
        groups=len(data["memberships"]),
        queue=position(data),
        source=row["source"],
        agent=row["agent"],
        session_id=row["session_id"],
    )


def plan(db, keep, drop):
    a, b = keep["items"][0], drop["items"][0]
    if a["id"] == b["id"] or a["media_type"] != b["media_type"]:
        raise ValueError("Select two different items of the same media type.")
    if b["kind"] == "video" or drop["playback"]:
        raise ValueError(
            "Keep the YouTube item to preserve playback. Separate videos cannot merge."
        )
    if b["source"] != "owner" or b["agent"] or b["reason"] or drop["evidence"]:
        raise ValueError("Keep the recommended item. Separate recommendations cannot merge.")
    if db.execute(
        """WITH citations(likes, favorites) AS (
               SELECT likes, favorites FROM evidence
               UNION ALL
               SELECT json_extract(e.value, '$.likes'), json_extract(e.value, '$.favorites')
               FROM recycle AS r, json_each(r.data, '$.evidence') AS e
               WHERE r.action IN ('delete', 'agent delete')
           )
           SELECT 1 FROM citations WHERE ? IN (
               SELECT value FROM json_each(likes)
               UNION ALL SELECT value FROM json_each(favorites)
           ) LIMIT 1""",
        (b["id"],),
    ).fetchone():
        raise ValueError("Keep the item cited as recommendation evidence.")
    if b["corrections"] != "{}" or b["transcript"]:
        raise ValueError("Keep the item with source corrections or a transcript.")
    first = works.Identity.model_validate_json(a["identity"])
    second = works.Identity.model_validate_json(b["identity"])
    if first.unit != second.unit or first.qualifier().get("edition") != second.qualifier().get(
        "edition"
    ):
        raise ValueError("Different units or editions cannot merge.")
    for name in ("isbn", "doi", "openlibrary_edition", "openlibrary_work", "musicbrainz"):
        if value := getattr(second, name):
            first.bind(name, value)
    if second.music:
        if first.music and first.music != second.music:
            raise ValueError("Review conflicting MusicBrainz matches before merging.")
        first.music = second.music
    if second.paper:
        if first.paper and first.paper != second.paper:
            raise ValueError("Review conflicting Crossref matches before merging.")
        first.paper = second.paper
    if second.book:
        if first.book and first.book != second.book:
            raise ValueError("Review conflicting Open Library matches before merging.")
        first.book = second.book
    if b["url"]:
        first.sources.append(works.Source(url=b["url"], role="other"))
    first.sources.extend(s.model_copy(update={"primary": False}) for s in second.sources)
    if len(first.sources) > 8:
        raise ValueError("Keep at most eight alternate links. Remove unneeded links first.")
    changes = {}
    for field, blank in (
        ("creator", ""),
        ("release_year", None),
        ("rating", None),
        ("user_comment", ""),
        ("feedback", "[]"),
        ("status", "pending"),
        ("progress", "null"),
        ("screen", "null"),
    ):
        left, right = a[field], b[field]
        if field in ("feedback", "progress", "screen"):
            # Interactive saves and portable restores use different JSON formatting.
            left, right = json.loads(left), json.loads(right)
            empty = json.loads(blank)
        else:
            empty = blank
        if left != empty and right != empty and left != right:
            raise ValueError(f"Conflicting {field.replace('_', ' ')}. Review both items first.")
        changes[field] = b[field] if left == empty else a[field]
    screen = (
        media.ScreenDetails.model_validate_json(changes["screen"])
        if changes["screen"] != "null"
        else None
    )
    work = works.prepare(first, a["media_type"], a["url"], screen)
    for row in (a, b):
        if (
            row["progress"] != "null"
            and works.Identity.model_validate_json(row["identity"]).qualifier() != work.qualifier()
        ):
            raise ValueError("Reset progress before changing the work or edition.")
    if screen:
        changes["screen"] = screen.model_dump_json()
    # Keep the latest completion when both records have one.
    dates = [row["finished"] for row in (a, b) if row["finished"]]
    changes.update(
        finished=max(dates, default=None),
        favorite=max(a["favorite"], b["favorite"]),
        identity=work.stored(),
        work_key=None,
    )
    if a["kind"] == "work":
        changes["work_key"] = media.work_key(
            a["media_type"], a["title"], changes["creator"], changes["release_year"], screen, work
        )
    return changes


def update(db, item, fields):
    db.execute(
        "UPDATE items SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?",
        (*fields.values(), item),
    )


MERGED_FIELDS = (
    "creator",
    "release_year",
    "rating",
    "user_comment",
    "feedback",
    "status",
    "finished",
    "progress",
    "screen",
    "favorite",
    "identity",
    "work_key",
)


def guard(data):
    # An automatic source refresh alone must not prevent undo.
    row = data["items"][0]
    return fingerprint(
        {
            k: row[k]
            for k in ("id", "kind", "url", "youtube_id", "title", "media_type", *MERGED_FIELDS)
        },
        data["item_tags"],
        data["memberships"],
        position(data),
    )


def merge(db, keep, drop, review):
    if fingerprint(keep, drop) != review:
        raise StaleEdit("Items changed. Review both items again.")
    changes = plan(db, keep, drop)
    a, b = keep["items"][0], drop["items"][0]
    item = a["id"]
    db.execute(
        "INSERT OR IGNORE INTO item_tags SELECT ?,tag_key,name,source FROM item_tags WHERE item_id=?",
        (item, b["id"]),
    )
    db.execute(
        "INSERT OR IGNORE INTO memberships SELECT ?,group_id FROM memberships WHERE item_id=?",
        (item, b["id"]),
    )
    db.execute("DELETE FROM items WHERE id=?", (b["id"],))
    update(db, item, changes)
    if position(drop) and (not position(keep) or position(drop) < position(keep)):
        db.execute("INSERT OR REPLACE INTO watch_later VALUES(?,?)", (item, position(drop)))
    key = organizer.remember(
        db,
        "merge",
        f"#{b['id']} into #{item}",
        dict(keep=keep, drop=drop, after=guard(capture(db, item))),
    )
    return {"id": item, "undo_id": key}


def undo(db, data):
    keep = data["keep"]
    row = keep["items"][0]
    item = row["id"]
    if guard(capture(db, item)) != data["after"]:
        raise ValueError("The merged item changed. Undo later edits first.")
    for pos in (position(keep), position(data["drop"])):
        if (
            pos
            and db.execute(
                "SELECT 1 FROM watch_later WHERE position=? AND item_id!=?", (pos, item)
            ).fetchone()
        ):
            raise ValueError("The queue changed. Cannot restore the original order.")
    update(db, item, {key: row[key] for key in MERGED_FIELDS})
    for table in ("memberships", "item_tags", "watch_later"):
        db.execute(f"DELETE FROM {table} WHERE item_id=?", (item,))
        data["drop"][table].extend(keep[table])
    return data["drop"]


def routes(app, library):
    @app.get("/items/{item}/merge/{other}")
    def preview(item: int, other: int):
        with library.transaction(write=False) as db:
            keep, drop = capture(db, item), capture(db, other)
            response = dict(keep=summary(keep), drop=summary(drop))
            try:
                plan(db, keep, drop)
            except ValueError as exc:
                return dict(response, conflict=str(exc).splitlines()[0])
            return dict(response, review=fingerprint(keep, drop))

    @app.post("/items/{item}/merge/{other}")
    def confirm(item: int, other: int, body: Merge):
        with library.transaction() as db:
            return merge(db, capture(db, item), capture(db, other), body.review)

    @app.delete("/items/{item}/original")
    def detach(item: int, edit_version: int):
        with library.transaction() as db:
            check_version(db, item, edit_version)
            row = db.execute("SELECT * FROM items WHERE id=?", (item,)).fetchone()
            if row["kind"] != "page" or row["source"] != "owner" or row["transcript"]:
                raise ValueError("Keep original recommendations and videos with their source.")
            screen = (
                media.ScreenDetails.model_validate_json(row["screen"])
                if row["screen"] != "null"
                else None
            )
            work = works.Identity.model_validate_json(row["identity"])
            key = media.work_key(
                row["media_type"], row["title"], row["creator"], row["release_year"], screen, work
            )
            db.execute(
                """UPDATE items SET kind='work',work_key=?,url=NULL,
                metadata='{}',metadata_status='manual',last_attempt=NULL,refreshed_at=NULL,
                next_refresh=0,failure=NULL,revision=revision+1,edit_version=edit_version+1 WHERE id=?""",
                (key, item),
            )

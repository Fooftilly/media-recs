"""Catalog migrations, full-text projection and explicit recommendation policy."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: Literal["like", "neutral", "dislike", "unrated"] | None = None
    kind: Literal["video", "page"] | None = None
    status: Literal["pending", "watched", "dismissed"] | None = None
    channel: str | None = None
    since: date | None = None
    until: date | None = None
    date_field: Literal["added", "published"] = "added"
    group_id: int | None = None
    tag: str | None = None


class Rule(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    kind: Literal["video", "channel", "topic"]
    value: str = Field(min_length=1, max_length=160)
    preference: Literal["exclude", "prefer", "avoid"] = "exclude"


def install(db):
    fields = {r["name"] for r in db.execute("PRAGMA table_info(items)")}
    for name, definition in {
        "status": "TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','watched','dismissed'))",
        "agent": "TEXT",
        "channel_hint": "TEXT",
        "channel_id_hint": "TEXT",
        "corrections": "TEXT NOT NULL DEFAULT '{}'",
        "transcript": "TEXT",
        "failure": "TEXT",
        "revision": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        if name not in fields:
            db.execute(f"ALTER TABLE items ADD COLUMN {name} {definition}")
    db.execute("""CREATE TABLE IF NOT EXISTS rules(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, value TEXT, preference TEXT,
        UNIQUE(kind,value))""")
    db.execute("""CREATE TABLE IF NOT EXISTS settings(
        id INTEGER PRIMARY KEY CHECK(id=1), automatic INTEGER NOT NULL,
        days INTEGER NOT NULL, retry_hours INTEGER NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO settings VALUES(1,1,7,24)")
    db.execute("""CREATE TABLE IF NOT EXISTS credentials(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE,
        digest TEXT UNIQUE, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TABLE IF NOT EXISTS history(
        id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT, operation TEXT, outcome TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP)""")
    db.execute(
        "CREATE TABLE IF NOT EXISTS runtime(id INTEGER PRIMARY KEY CHECK(id=1), active INTEGER, epoch INTEGER DEFAULT 0)"
    )
    db.execute("INSERT OR IGNORE INTO runtime(id) VALUES(1)")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='library_fts'").fetchone():
        return
    db.execute(
        "CREATE VIRTUAL TABLE library_fts USING fts5(content,tokenize='unicode61 remove_diacritics 2')"
    )
    db.execute("""CREATE VIEW documents AS
        SELECT i.id, i.title||' '||i.user_comment||' '||i.reason||' '||
        coalesce(i.channel_hint,'')||' '||coalesce(i.transcript,'')||' '||
        coalesce((SELECT group_concat(value,' ') FROM json_each(json_patch(i.metadata,i.corrections))
                  WHERE key IN ('title','channel','author','description','categories','tags')),'')
        ||' '||coalesce((SELECT group_concat(name,' ') FROM item_tags WHERE item_id=i.id),'') AS content
        FROM items i""")
    db.execute("INSERT INTO library_fts(rowid,content) SELECT id,content FROM documents")
    for table, column, events in [
        (
            "items",
            "id",
            [
                "INSERT",
                "UPDATE OF title,user_comment,metadata,corrections,transcript,channel_hint",
                "DELETE",
            ],
        ),
        ("item_tags", "item_id", ["INSERT", "UPDATE", "DELETE"]),
    ]:
        for event in events:
            ref = ("old" if event == "DELETE" else "new") + "." + column
            db.execute(f"""CREATE TRIGGER index_{table}_{event.split()[0]} AFTER {event} ON {table}
                BEGIN DELETE FROM library_fts WHERE rowid={ref};
                INSERT INTO library_fts(rowid,content) SELECT id,content FROM documents WHERE id={ref}; END""")


def criteria(filters, query):
    tests, args = [], []
    for key in ("kind", "status", "rating"):
        value = getattr(filters, key)
        if value == "unrated":
            tests.append("rating IS NULL")
        elif value:
            tests.append(key + "=?")
            args.append(value)
    meta = "json_patch(metadata,corrections)"
    if filters.channel:
        tests.append(f"""(? COLLATE NOCASE IN (coalesce(json_extract({meta},'$.channel'),channel_hint),
                       coalesce(json_extract({meta},'$.channel_id'),channel_id_hint)))""")
        args.append(filters.channel)
    field = "created" if filters.date_field == "added" else f"json_extract({meta},'$.published')"
    for op, day in [(">=", filters.since), ("<=", filters.until)]:
        if day:
            tests.append(f"date({field}){op}?")
            args.append(day.isoformat())
    if query is not None:
        words = re.findall(r"[^\W_]+", query)
        if not 1 <= len(words) <= 32 or len(query) > 500:
            raise ValueError("Search with 1–32 words.")
        tests.append("id IN (SELECT rowid FROM library_fts WHERE library_fts MATCH ?)")
        args.append(" AND ".join(f'"{word}"*' for word in words))
    return tests, args


def rules(db):
    return [dict(row) for row in db.execute("SELECT * FROM rules ORDER BY id")]


def excluded(policy, video, channels, topics, require_channel=False):
    names = {v.strip().casefold() for v in channels if v}
    texts = [str(v).casefold() for v in topics if v]
    for rule in policy:
        if rule["preference"] != "exclude":
            continue
        kind, value = rule["kind"], rule["value"]
        if kind == "video" and video == value:
            return "Excluded video"
        if kind == "channel":
            if require_channel and not all(channels):
                return "Supply channel and channel_id to check exclusions"
            if value.casefold() in names:
                return "Excluded channel"
        if kind == "topic" and any(
            re.search(r"(?<!\w)" + re.escape(value.casefold()) + r"(?!\w)", text) for text in texts
        ):
            return "Excluded topic"
    return None


def compact(item):
    data = {
        key: item[key]
        for key in (
            "id",
            "url",
            "kind",
            "title",
            "rating",
            "status",
            "tags",
            "groups",
            "user_comment",
            "agent",
            "created",
            "metadata_status",
            "excluded",
            "has_transcript",
        )
    }
    data["metadata"] = {
        k: item["metadata"][k]
        for k in (
            "title",
            "channel",
            "channel_id",
            "published",
            "duration_seconds",
            "author",
            "language",
        )
        if item["metadata"].get(k) is not None
    }
    data["truncated"] = (
        len(item["user_comment"]) > 400
        or len(item["reason"]) > 180
        or len(item["tags"]) > 16
        or len(item["groups"]) > 16
    )
    data["user_comment"] = data["user_comment"][:400]
    data["reason"] = item["reason"][:180]
    data["tags"] = data["tags"][:16]
    data["groups"] = data["groups"][:16]
    return data

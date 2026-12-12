"""One local library. All writes use short SQLite transactions."""
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, ValidationError

HTTP = TypeAdapter(HttpUrl)
DEFAULT_DB = Path.home() / ".yt-recs" / "library.sqlite3"


class Group(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class Recommendation(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    url: str = Field(max_length=2083)
    title: str = Field(min_length=1, max_length=250)
    reason: str = Field(min_length=1, max_length=600)


def normalize(raw: str) -> tuple[str, str]:
    raw = raw.strip()
    if not re.match(r"^https?://", raw, re.I) or re.search(r"[\s\\\x00-\x1f]", raw):
        raise ValueError("Use a full http:// or https:// URL without spaces.")
    try:
        parsed = HTTP.validate_python(raw)
    except ValidationError:
        raise ValueError("Invalid web address.") from None
    if parsed.username or parsed.password:
        raise ValueError("Remove login information from the URL.")
    host = parsed.host.rstrip(".")
    parts = urlsplit(str(parsed))
    path = parts.path.strip("/").split("/")
    if host in {"youtu.be", "www.youtu.be"}:
        video = path[0]
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
                  "www.youtube-nocookie.com", "youtube-nocookie.com"}:
        if path[0] == "watch":
            video = parse_qs(parts.query).get("v", [""])[0]
        elif len(path) == 2 and path[0] in {"shorts", "embed", "live", "v"}:
            video = path[1]
        else:
            raise ValueError("Use a direct YouTube video link.")
    else:
        return str(parsed), "page"
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise ValueError("Invalid YouTube video ID.")
    return "https://www.youtube.com/watch?v=" + video, "video"


class Library:
    def __init__(self, path=DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE COLLATE NOCASE NOT NULL
                );
                CREATE TABLE IF NOT EXISTS items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT UNIQUE NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('video','page')),
                    title TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    source TEXT NOT NULL CHECK(source IN ('owner','agent')),
                    rating TEXT CHECK(rating IN ('like','neutral','dislike')),
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS memberships (
                    item_id INTEGER REFERENCES items ON DELETE CASCADE,
                    group_id INTEGER REFERENCES topics ON DELETE CASCADE,
                    PRIMARY KEY(item_id,group_id)
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def groups(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM topics ORDER BY name")]

    def create_group(self, group: Group):
        with self.connect() as db:
            db.execute("INSERT INTO topics(name) VALUES (?) ON CONFLICT DO NOTHING", (group.name,))
            return dict(db.execute("SELECT * FROM topics WHERE name=?", (group.name,)).fetchone())

    def attach(self, item_id, group_id):
        with self.connect() as db:
            try:
                result = db.execute("INSERT INTO memberships VALUES (?,?) ON CONFLICT DO NOTHING",
                                    (item_id, group_id))
            except sqlite3.IntegrityError:
                raise ValueError("Unknown item or group.") from None
            return {"added": bool(result.rowcount)}

    def insert(self, entries, *, source, rating=None, group_id=None):
        """Owner imports may re-rate known URLs. Agent duplicates are strict no-ops."""
        results = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if group_id is not None and not db.execute(
                "SELECT 1 FROM topics WHERE id=?", (group_id,)
            ).fetchone():
                raise ValueError("Unknown group.")
            for index, (raw, title, reason) in enumerate(entries, 1):
                try:
                    url, kind = normalize(raw)
                except ValueError as exc:
                    raise ValueError(f"Link {index}: {exc}") from None
                if source == "agent" and (kind != "video" or rating is not None):
                    raise ValueError("Agents can only recommend unrated YouTube videos.")
                result = db.execute("""
                    INSERT INTO items(url,kind,title,reason,source,rating)
                    VALUES (?,?,?,?,?,?) ON CONFLICT(url) DO NOTHING
                """, (url, kind, title, reason, source, rating))
                added = bool(result.rowcount)
                item_id = db.execute("SELECT id FROM items WHERE url=?", (url,)).fetchone()[0]
                if not added and source == "owner":
                    db.execute("UPDATE items SET rating=? WHERE id=?", (rating, item_id))
                if group_id is not None and (added or source == "owner"):
                    db.execute("INSERT INTO memberships VALUES (?,?) ON CONFLICT DO NOTHING",
                               (item_id, group_id))
                results.append({"id": item_id, "url": url, "inserted": added})
        return results

    def items(self, *, sample=None, group_id=None, url=None):
        conditions, args = [], []
        if group_id is not None:
            conditions.append("id IN (SELECT item_id FROM memberships WHERE group_id=?)")
            args.append(group_id)
        if url is not None:
            conditions.append("url=?")
            args.append(normalize(url)[0])
        if sample is not None:
            conditions.append("rating IS NOT NULL")
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        query = "SELECT * FROM items" + where + " ORDER BY id DESC"
        if sample is not None:
            # Round-robin across ratings so sparse negative feedback stays visible.
            query = f"""
                SELECT *, row_number() OVER (PARTITION BY rating ORDER BY random()) AS ordinal
                FROM items {where} ORDER BY ordinal, random() LIMIT ?
            """
            args.append(sample)
        with self.connect() as db:
            db.execute("BEGIN")
            rows = [dict(row) for row in db.execute(query, args)]
            for row in rows:
                row.pop("ordinal", None)
                row["groups"] = [r[0] for r in db.execute(
                    "SELECT group_id FROM memberships WHERE item_id=?", (row["id"],))]
            return rows

    def owner_change(self, sql, args):
        with self.connect() as db:
            if not db.execute(sql, args).rowcount:
                raise ValueError("Entry no longer exists. Refresh the library.")

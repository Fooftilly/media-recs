"""Portable owner archives, Takeout imports and explicit YouTube requests."""

import csv
import io
import json
import re
import sys
from datetime import datetime
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from fastapi.responses import Response
from pydantic import BaseModel, Field

from catalog import Rule
from library import WATCH_PREFIX, Group, normalize, tag_name
from metadata import failure, run_bounded

VERSION = "yt-recs/1"
HEADERS = ["record", "url", "title", "rating", "status", "data"]
csv.field_size_limit(16 * 1024 * 1024)


class Transfer(BaseModel):
    format: Literal["csv", "json"]
    text: str = Field(max_length=50_000_000)
    mode: Literal["merge", "restore", "likes"] = "merge"


class Playlist(BaseModel):
    url: str = Field(max_length=2083)
    group_id: int | None = None


class Record(BaseModel):
    url: str
    title: str = Field(default="", max_length=250)
    rating: Literal["like", "dislike", "neutral"] | None = None
    status: Literal["watched", "pending", "dismissed"] = "pending"
    source: Literal["owner", "agent"] = "owner"
    user_comment: str = Field(default="", max_length=2000)
    reason: str = Field(default="", max_length=600)
    tags: list[str] = []
    groups: list[str] = []
    metadata: dict = {}
    corrections: dict = {}
    agent: str | None = None
    created: str | None = None
    channel_hint: str | None = None
    channel_id_hint: str | None = None
    transcript: str | None = None
    refreshed_at: int | None = None
    last_attempt: int | None = None
    metadata_status: Literal["queued", "failed", "ready", "unavailable"] = "queued"
    next_refresh: int = Field(default=0, ge=-1)
    failure: str | None = None
    tag_sources: dict[str, Literal["agent", "owner"]] = {}


def snapshot(library):
    with library.connect() as db:
        db.execute("BEGIN")
        groups = {r["id"]: r["name"] for r in db.execute("SELECT * FROM topics")}
        result = {
            "version": VERSION,
            "groups": list(groups.values()),
            "rules": [dict(r) for r in db.execute("SELECT kind,value,preference FROM rules")],
            "items": [],
        }
        for row in db.execute("SELECT * FROM items ORDER BY id"):
            item = dict(row)
            key = item.pop("id")
            item.pop("revision")
            item.pop("kind")
            video = item.pop("youtube_id")
            if video:
                item["url"] = WATCH_PREFIX + video
            for field in ("corrections", "metadata"):
                item[field] = json.loads(item[field])
            item["groups"] = [
                groups[r[0]]
                for r in db.execute("SELECT group_id FROM memberships WHERE item_id=?", (key,))
            ]
            item["tag_sources"] = dict(
                db.execute("SELECT name,source FROM item_tags WHERE item_id=?", (key,))
            )
            item["tags"] = list(item["tag_sources"])
            result["items"].append(item)
        result["count"] = len(result["items"])
    return result


def csv_archive(data):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(HEADERS)
    writer.writerow(
        ["library", "", "", "", "", json.dumps({k: v for k, v in data.items() if k != "items"})]
    )
    for row in data["items"]:
        # Keep the full original text in JSON. Escape spreadsheet formulas in display columns.
        title = row["title"]
        if title.lstrip().startswith(("=", "+", "-", "@")):
            title = "'" + title
        writer.writerow(["item", row["url"], title, row["rating"], row["status"], json.dumps(row)])
    return output.getvalue()


def parse(body):
    text = body.text.lstrip("\ufeff")
    if body.format == "json":
        data = json.loads(text)
        if isinstance(data, dict) and data.get("version") == VERSION:
            return data
        rows = (
            data
            if isinstance(data, list)
            else data.get("items", [])
            if isinstance(data, dict)
            else []
        )
    else:
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)
        if reader.fieldnames == HEADERS and rows and rows[0]["record"] == "library":
            data = json.loads(rows[0]["data"])
            data["items"] = [json.loads(r["data"]) for r in rows[1:]]
            return data
    if body.mode == "restore":
        raise ValueError("Restoration requires an intact yt-recs archive.")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("Expected link records.")
        lower = {str(k).strip().lower(): v for k, v in row.items()}
        video = (
            lower.get("video id")
            or lower.get("videoid")
            or lower.get("video_id")
            or lower.get("youtube_id")
        )
        if isinstance(lower.get("contentdetails"), dict):
            video = lower["contentdetails"].get("videoId")
        if isinstance(lower.get("snippet"), dict):
            video = lower["snippet"].get("resourceId", {}).get("videoId") or video
        url = lower.get("url") or lower.get("titleurl") or (WATCH_PREFIX + video if video else "")
        tags = lower.get("tags") or []
        items.append(
            {
                "url": url,
                "title": lower.get("title") or "",
                "rating": lower.get("rating") or None,
                "tags": tags.split(",") if isinstance(tags, str) else tags,
                "user_comment": lower.get("user_comment") or lower.get("comment") or "",
                "status": lower.get("status") or "pending",
            }
        )
    return {"version": VERSION, "groups": [], "rules": [], "items": items}


def validate_fields(data):
    for k, v in data.items():
        if k in ("tags", "categories"):
            if not isinstance(v, list) or not all(isinstance(t, str) for t in v):
                raise ValueError("Invalid metadata labels.")
        elif k in ("duration_seconds", "view_count"):
            if v is not None and (type(v) not in (float, int) or v < 0):
                raise ValueError("Invalid number.")
        elif v is not None and not isinstance(v, str):
            raise ValueError("Invalid metadata value.")


def apply_archive(library, body):
    data = parse(body)
    if (
        not isinstance(data, dict)
        or data["version"] != VERSION
        or not isinstance(data["items"], list)
    ):
        raise ValueError("Invalid archive.")
    if body.mode == "restore" and data.get("count") != len(data["items"]):
        raise ValueError("Incomplete archive. The record count does not match.")
    if not isinstance(data["groups"], list) or not isinstance(data["rules"], list):
        raise TypeError("Invalid archive groups or rules.")
    if not data["items"] and body.mode != "restore":
        raise ValueError("No links found.")
    added = 0
    with library.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if body.mode == "restore":
            db.execute("UPDATE runtime SET epoch=epoch+1,active=NULL")
            for table in ("items", "topics", "rules"):
                db.execute(f"DELETE FROM {table}")

        def group_id(name):
            name = Group(name=name).name
            db.execute("INSERT OR IGNORE INTO topics(name) VALUES(?)", (name,))
            return db.execute("SELECT id FROM topics WHERE name=?", (name,)).fetchone()[0]

        for name in data["groups"]:
            group_id(name)
        for value in data["rules"] if body.mode == "restore" else []:
            rule = Rule.model_validate(value)
            db.execute(
                "INSERT OR IGNORE INTO rules(kind,value,preference) VALUES(?,?,?)",
                (rule.kind, rule.value, rule.preference),
            )
        for entry in data["items"]:
            record = Record.model_validate(entry)
            key, kind = normalize(record.url)
            if body.mode == "likes" and kind != "video":
                raise ValueError("A liked-video file must contain only YouTube links.")
            validate_fields(record.metadata)
            validate_fields(record.corrections)
            # Only an explicit restore can resume manual external requests.
            if record.next_refresh == -1:
                if record.metadata_status != "queued":
                    raise ValueError("A manual refresh must be queued.")
                if body.mode != "restore":
                    record.next_refresh = 0
            if record.created is not None:
                stamp = datetime.strptime(record.created, "%Y-%m-%d %H:%M:%S")
                if stamp.isoformat(sep=" ") != record.created:
                    raise ValueError(
                        "Expected a UTC creation timestamp in YYYY-MM-DD HH:MM:SS format."
                    )
            args = record.model_dump(exclude={"url", "tags", "groups", "tag_sources"})
            args.update(
                kind=kind,
                youtube_id=key if kind == "video" else None,
                url=key if kind == "page" else None,
            )
            for name in ("metadata", "corrections"):
                args[name] = json.dumps(args[name], allow_nan=False)
            if not args["created"]:
                args.pop("created")
            if body.mode == "likes":
                args["rating"] = "like"
            cursor = db.execute(
                f"INSERT INTO items({','.join(args)}) VALUES({','.join('?' for _ in args)}) ON CONFLICT DO NOTHING",
                tuple(args.values()),
            )
            if not cursor.rowcount:
                if body.mode == "restore":
                    raise ValueError("Duplicate entry in archive.")
                if body.mode == "likes":
                    db.execute("UPDATE items SET rating='like' WHERE youtube_id=?", (key,))
                continue
            added += 1
            for name in record.groups:
                db.execute(
                    "INSERT INTO memberships VALUES(?,?)", (cursor.lastrowid, group_id(name))
                )
            for tag in record.tags:
                name = tag_name(tag)
                db.execute(
                    "INSERT OR IGNORE INTO item_tags VALUES(?,?,?,?)",
                    (cursor.lastrowid, name.casefold(), name, record.tag_sources.get(tag, "owner")),
                )
    return {"added": added, "existing": len(data["items"]) - added}


def playlist_entries(url):
    parsed = urlsplit(url)
    key = parse_qs(parsed.query).get("list", [""])[0]
    if parsed.hostname not in {
        "youtube.com",
        "www.youtube.com",
        "music.youtube.com",
        "m.youtube.com",
    } or not re.fullmatch(r"[\w-]{2,150}", key, re.ASCII):
        raise ValueError("Use a YouTube playlist link with a list ID.")
    result = run_bounded(
        [
            sys.executable,
            "-I",
            "-m",
            "yt_dlp",
            "--ignore-config",
            "--no-plugin-dirs",
            "--js-runtimes",
            "node",
            "--flat-playlist",
            "--skip-download",
            "--dump-json",
            "--playlist-end",
            "5001",
            "--",
            "https://www.youtube.com/playlist?list=" + key,
        ],
        timeout=120,
    )
    if result.returncode:
        raise ValueError(failure(ValueError(result.stderr)))
    entries = []
    for line in result.stdout.splitlines():
        row = json.loads(line)
        entries.append((WATCH_PREFIX + row["id"], (row.get("title") or "")[:250], ""))
    if not 1 <= len(entries) <= 5000:
        raise ValueError("Choose a public playlist containing 1–5,000 videos.")
    return entries


def routes(app, library):
    @app.get("/export/{fmt}")
    def export(fmt: Literal["json", "csv"]):
        data = snapshot(library)
        return Response(csv_archive(data), media_type="text/csv") if fmt == "csv" else data

    @app.post("/import")
    def load(body: Transfer):
        try:
            return apply_archive(library, body)
        except (KeyError, TypeError, AttributeError, csv.Error, OverflowError, IndexError) as exc:
            raise ValueError("Invalid file structure. No changes saved.") from exc

    @app.post("/playlist")
    def playlist(body: Playlist):
        entries = playlist_entries(body.url)
        return library.insert(entries, source="owner", group_id=body.group_id, skip_known=True)

    @app.post("/items/{item_id}/transcript")
    def transcript(item_id: int, language: str = "en"):
        if not re.fullmatch("[A-Za-z-]{2,20}", language):
            raise ValueError("Enter a language code.")
        with library.connect() as db:
            row = db.execute("SELECT youtube_id FROM items WHERE id=?", (item_id,)).fetchone()
        if not row or not row[0]:
            raise ValueError("Select a video.")
        result = run_bounded([sys.executable, __file__, row[0], language], timeout=40)
        if result.returncode or not result.stdout.strip():
            raise ValueError(
                "Transcript unavailable. Check the selected language and caption availability."
            )
        library.owner_change(
            "UPDATE items SET transcript=? WHERE id=? AND youtube_id=?",
            (result.stdout.strip(), item_id, row[0]),
        )

    @app.get("/items/{item_id}/transcript")
    def read(item_id: int):
        with library.connect() as db:
            row = db.execute("SELECT transcript FROM items WHERE id=?", (item_id,)).fetchone()
        return {"text": row[0] if row else None}


if __name__ == "__main__":
    from youtube_transcript_api import YouTubeTranscriptApi

    segments = YouTubeTranscriptApi().fetch(sys.argv[1], languages=[sys.argv[2]])
    print("\n".join(segment.text for segment in segments))

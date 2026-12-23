"""Portable owner archives, Takeout imports and explicit YouTube requests."""

import csv
import io
import json
import math
import re
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlsplit

from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints

import media
import work_identity as works
from catalog import Rule, transcript_or_none, validate_corrections
from library import (
    WATCH_PREFIX,
    Group,
    Library,
    add_membership,
    bind_imdb,
    claimed_item,
    ensure_group,
    existing_item_id,
    insert_tags,
    normalize,
    tag_name,
    upsert_rule,
)
from metadata import failure, run_bounded
from sessions import SessionImport
from taste import Profile, Reasons, profile_state, write_profile

VERSION = "yt-recs/1"
HEADERS = ["record", "url", "title", "rating", "status", "data"]
WEB_LIMIT = 50_000_000
FILE_LIMIT = 128 * 1024 * 1024
csv.field_size_limit(FILE_LIMIT)


class Transfer(BaseModel):
    format: Literal["csv", "json"]
    text: str = Field(max_length=WEB_LIMIT)
    mode: Literal["merge", "restore", "likes"] = "merge"


class Playlist(BaseModel):
    url: str = Field(max_length=2083)
    group_id: int | None = None


class Record(media.OwnerMedia):
    url: str | None
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=250)] = ""
    rating: Literal["like", "dislike", "neutral"] | None = None
    status: media.ReviewStatus = "pending"
    finished: date | None = None
    progress: media.WorkProgress | None = None
    source: Literal["owner", "agent"] = "owner"
    favorite: bool = Field(default=False, strict=True)
    feedback: Reasons = Field(default_factory=list)
    user_comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    reason: str = Field(default="", max_length=600)
    tags: list[str] = []
    groups: list[str] = []
    metadata: dict = {}
    corrections: dict = {}
    agent: str | None = None
    session_id: int | None = Field(default=None, strict=True, gt=0)
    created: str | None = None
    channel_hint: str | None = None
    channel_id_hint: str | None = None
    transcript: str | None = None
    refreshed_at: int | None = None
    last_attempt: int | None = None
    metadata_status: Literal["queued", "failed", "ready", "unavailable", "manual"] = "queued"
    next_refresh: int = Field(default=0, ge=-1)
    failure: str | None = None
    tag_sources: dict[str, Literal["agent", "owner"]] = {}


def snapshot(library):
    with library.transaction(write=False) as db:
        groups = {r["id"]: r["name"] for r in db.execute("SELECT * FROM topics")}
        result = {
            "version": VERSION,
            "profile": profile_state(db)["profile"],
            "sessions": [
                dict(r) for r in db.execute("SELECT * FROM recommendation_sessions ORDER BY id")
            ],
            "groups": list(groups.values()),
            "rules": [dict(r) for r in db.execute("SELECT kind,value,preference FROM rules")],
            "items": [],
        }
        for row in db.execute("SELECT * FROM items ORDER BY id"):
            item = dict(row)
            item["favorite"] = bool(item["favorite"])
            key = item.pop("id")
            item.pop("revision")
            item.pop("edit_version")
            item.pop("kind")
            item.pop("work_key")
            video = item.pop("youtube_id")
            if video:
                item["url"] = WATCH_PREFIX + video
            for field in ("corrections", "metadata", "feedback", "screen", "progress", "identity"):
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


def external_video(lower):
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
    return video


def external_url(lower):
    video = external_video(lower)
    return lower.get("url") or lower.get("titleurl") or (WATCH_PREFIX + video if video else "")


def external_tags(value):
    """Parse external cells only. Portable archives already contain tag lists."""
    if isinstance(value, str):
        if value.lstrip().startswith("["):
            try:
                value = json.loads(value)
            except (ValueError, RecursionError) as exc:
                # A closed label such as [Old] Classics can start a plain tag list.
                if not re.match(r"""\[[^\[\],"'{}]+\]""", value.lstrip()):
                    raise ValueError("Check the JSON array in Tags.") from exc
        if isinstance(value, str):
            value = [tag.strip() for tag in value.split(",") if tag.strip()]
    if not isinstance(value, list) or not all(isinstance(tag, str) for tag in value):
        raise ValueError("Use a JSON array of strings for Tags.")
    if len(value) > 25:
        raise ValueError("Choose up to 25 tags.")
    return value


def parse(text, fmt, mode):
    text = text.lstrip("\ufeff")
    if fmt == "json":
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
    if mode == "restore":
        raise ValueError("Restoration requires an intact library archive.")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("Expected link records.")
        lower = {str(k).strip().lower(): v for k, v in row.items()}
        url = external_url(lower)
        tags = lower.get("tags")
        items.append(
            {
                "url": url or (None if lower.get("media_type") else ""),
                "media_type": lower.get("media_type") or None,
                "creator": lower.get("creator") or "",
                "release_year": lower.get("release_year") or None,
                "title": lower.get("title") or "",
                "rating": lower.get("rating") or None,
                "tags": external_tags(tags) if tags is not None else [],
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
        elif k in (
            "duration_seconds",
            "view_count",
            "like_count",
            "comment_count",
            "channel_follower_count",
        ):
            if v is not None and (
                type(v) not in (float, int)
                or v < 0
                or (isinstance(v, float) and not math.isfinite(v))
            ):
                raise ValueError("Invalid number.")
        elif v is not None and not isinstance(v, str):
            raise ValueError("Invalid metadata value.")


def apply_archive(library, body):
    try:
        return apply_records(library, parse(body.text, body.format, body.mode), body.mode)
    except (KeyError, TypeError, AttributeError, csv.Error, OverflowError, IndexError) as exc:
        raise ValueError("Invalid file structure. No changes saved.") from exc


def restore_file(library, path):
    """Allow larger trusted portable archives without increasing the HTTP limit."""
    fmt = path.suffix.lower().lstrip(".")
    if fmt not in ("csv", "json"):
        raise ValueError("Select a JSON or CSV archive.")
    with path.open("rb") as stream:
        raw = stream.read(FILE_LIMIT + 1)
    if len(raw) > FILE_LIMIT:
        raise ValueError("Use a SQLite backup for data larger than 128 MiB.")
    data = parse(raw.decode("utf-8"), fmt, "restore")
    return apply_records(library, data, "restore")


def prepare_record(entry, mode, batches):
    """Normalize and validate a row without mutating the library."""
    record = Record.model_validate(entry)
    if record.url is None:
        if record.source != "owner" or record.next_refresh == -1:
            raise ValueError("Only owner entries may omit a link. They cannot request metadata.")
        key, kind = None, "work"
        record.metadata_status = "manual"
    else:
        key, kind = normalize(record.url)
        if kind == "page":
            bind_imdb(record.screen, key)
    record.media_type = media.classify(record.media_type, kind, key)
    record.identity = works.prepare(
        record.identity, record.media_type, key if kind == "page" else None, record.screen
    )
    if record.finished and record.status != "watched":
        raise ValueError("Only completed items have a finished date.")
    if record.progress:
        record.progress.check_type(record.media_type)
    if mode == "likes" and kind != "video":
        raise ValueError("A liked-video file must contain only YouTube links.")
    record.transcript = transcript_or_none(record.transcript)
    validate_fields(record.metadata)
    validate_corrections(record.corrections)
    # Only an explicit restore can resume manual external requests.
    if record.next_refresh == -1:
        if record.metadata_status != "queued":
            raise ValueError("A manual refresh must be queued.")
        if mode != "restore":
            record.next_refresh = 0
    # Catalog links and agent pages have no automatic source lookup.
    if (
        kind == "page"
        and (record.source == "agent" or works.manual_page(key))
        and record.next_refresh != -1
        and record.metadata_status == "queued"
    ):
        record.metadata_status = "ready" if record.metadata else "manual"
    if record.created is not None:
        stamp = datetime.strptime(record.created, "%Y-%m-%d %H:%M:%S")
        if stamp.isoformat(sep=" ") != record.created:
            raise ValueError("Expected a UTC creation timestamp in YYYY-MM-DD HH:MM:SS format.")
    for name in record.groups:
        Group(name=name)
    for tag in record.tags:
        tag_name(tag)
    work_key = (
        media.work_key(
            record.media_type,
            record.title,
            record.creator,
            record.release_year,
            record.screen,
            record.identity,
        )
        if kind == "work"
        else None
    )
    batches.validate(record, kind)
    return record, kind, key, work_key


def apply_records(library, data, mode):
    if (
        not isinstance(data, dict)
        or data["version"] != VERSION
        or not isinstance(data["items"], list)
    ):
        raise ValueError("Invalid archive.")
    if mode == "restore" and data.get("count") != len(data["items"]):
        raise ValueError("Incomplete archive. The record count does not match.")
    if not isinstance(data["groups"], list) or not isinstance(data["rules"], list):
        raise TypeError("Invalid archive groups or rules.")
    if not data["items"] and mode != "restore":
        raise ValueError("No links found.")
    batches = SessionImport(data.get("sessions", []))
    added = 0
    with library.transaction() as db:
        if mode == "restore":
            write_profile(db, Profile.model_validate(data.get("profile", {})))
            db.execute("UPDATE runtime SET epoch=epoch+1,active=NULL")
            import semantics

            semantics.clear(db)
            for table in ("recycle", "saved_views", "items", "topics", "rules"):
                db.execute(f"DELETE FROM {table}")

        def group_id(name):
            name = Group(name=name).name
            return ensure_group(db, name)["id"]

        for name in data["groups"]:
            group_id(name)
        for value in data["rules"] if mode == "restore" else []:
            upsert_rule(db, Rule.model_validate(value))
        for entry in data["items"]:
            record, kind, key, work_key = prepare_record(entry, mode, batches)
            args = record.model_dump(exclude={"url", "tags", "groups", "tag_sources", "session_id"})
            args.update(
                kind=kind,
                work_key=work_key,
                youtube_id=key if kind == "video" else None,
                url=key if kind == "page" else None,
            )
            args["identity"] = record.identity.stored()
            args["finished"] = record.finished and record.finished.isoformat()
            if claimed_item(db, kind, args["work_key"] or key, record.identity, record.screen):
                if mode == "restore":
                    raise ValueError("Duplicate entry in archive.")
                if mode == "likes":
                    db.execute("UPDATE items SET rating='like' WHERE youtube_id=?", (key,))
                continue
            for name in ("metadata", "corrections", "feedback", "screen", "progress"):
                args[name] = json.dumps(args[name], allow_nan=False)
            if not args["created"]:
                args.pop("created")
            if mode == "likes":
                args["rating"] = "like"
            cursor = db.execute(
                f"INSERT INTO items({','.join(args)}) VALUES({','.join('?' for _ in args)}) ON CONFLICT DO NOTHING",
                tuple(args.values()),
            )
            if not cursor.rowcount:
                if mode == "restore":
                    raise ValueError("Duplicate entry in archive.")
                if mode == "merge":
                    known = existing_item_id(db, kind, args["work_key"] or key, record.screen)
                    works.validate_duplicate(db, known, record.identity)
                if mode == "likes":
                    db.execute("UPDATE items SET rating='like' WHERE youtube_id=?", (key,))
                continue
            added += 1
            if record.session_id is not None:
                batches.members[record.session_id].append(cursor.lastrowid)
            for name in record.groups:
                add_membership(db, cursor.lastrowid, group_id(name))
            for tag in record.tags:
                insert_tags(db, cursor.lastrowid, [tag], record.tag_sources.get(tag, "owner"))
        batches.save(db)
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


def save_transcript(library, item_id, language):
    # Check the bounded tag shape, not registry membership. Keep the provider's spelling.
    pattern = (
        r"(?:[a-z]{2,8}(?:-[a-z0-9]{2,8})*"
        r"(?:-[0-9a-wy-z](?:-[a-z0-9]{2,8})+)*"
        r"(?:-x(?:-[a-z0-9]{1,8})+)?"
        r"|x(?:-[a-z0-9]{1,8})+"
        r"|i-(?:ami|bnn|default|enochian|hak|klingon|lux|mingo|navajo|pwn|tao|tay|tsu))"
    )
    if len(language) > 20 or not re.fullmatch(pattern, language, flags=re.ASCII | re.IGNORECASE):
        raise ValueError("Enter a language code.")
    with library.connect() as db:
        row = db.execute(
            "SELECT youtube_id,edit_version FROM items WHERE id=?", (item_id,)
        ).fetchone()
    if not row or not row[0]:
        raise ValueError("Select a video.")
    result = run_bounded([sys.executable, __file__, row[0], language], timeout=40)
    if result.returncode or not result.stdout.strip():
        raise ValueError(
            "Transcript unavailable. Check the selected language and caption availability."
        )
    library.owner_change(
        "UPDATE items SET transcript=? WHERE id=? AND youtube_id=? AND edit_version=?",
        (result.stdout.strip(), item_id, row[0], row[1]),
    )


def routes(app, library):
    @app.get("/export/{fmt}")
    def export(fmt: Literal["json", "csv"]):
        data = snapshot(library)
        return Response(csv_archive(data), media_type="text/csv") if fmt == "csv" else data

    @app.post("/import/preview")
    def preview(body: Transfer):
        if body.mode != "restore":
            raise ValueError("Select a portable restore archive.")
        with tempfile.TemporaryDirectory() as folder:
            temporary = Library(Path(folder) / "preview.sqlite3")
            result = apply_archive(temporary, body)
            return dict(format=body.format.upper(), version=VERSION, items=result["added"])

    @app.post("/import")
    def load(body: Transfer):
        return apply_archive(library, body)

    @app.post("/playlist")
    def playlist(body: Playlist):
        entries = playlist_entries(body.url)
        return library.insert(entries, source="owner", group_id=body.group_id, skip_known=True)

    @app.post("/items/{item_id}/transcript")
    def transcript(item_id: int, language: str = "en"):
        save_transcript(library, item_id, language)

    @app.get("/items/{item_id}/transcript")
    def read(item_id: int):
        with library.connect() as db:
            row = db.execute("SELECT transcript FROM items WHERE id=?", (item_id,)).fetchone()
        return {"text": transcript_or_none(row[0]) if row else None}


if __name__ == "__main__":
    from youtube_transcript_api import YouTubeTranscriptApi

    segments = YouTubeTranscriptApi().fetch(sys.argv[1], languages=[sys.argv[2]])
    print("\n".join(segment.text for segment in segments))

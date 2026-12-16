"""Stateless import sources. Keep portable records intact and map only external data."""

import csv
import io
import json
import re
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import library
import media
import transfer
from sessions import SessionImport

LIMIT = 5000
IDS = ("unit", "edition", "isbn", "doi", "openlibrary_work", "openlibrary_edition")
FIELDS = (
    "url",
    "youtube_id",
    "title",
    "creator",
    "release_year",
    "media_type",
    "rating",
    "status",
    "tags",
    "user_comment",
    *IDS,
)
ALIASES = {
    "youtube_id": ("video id", "videoid", "video_id", "youtube_id"),
    "title": ("title", "name"),
    "url": ("url", "link", "titleurl", "address"),
    "creator": ("creator", "author", "artist", "director"),
    "release_year": ("release_year", "year", "published"),
    "media_type": ("media_type", "type", "format"),
    "status": ("status", "completion", "read"),
    "user_comment": ("user_comment", "comment", "notes"),
    "rating": ("rating", "stars"),
    "tags": ("tags", "labels"),
}
OPTIONS = {
    "media_type": get_args(media.MediaType),
    "rating": ("like", "neutral", "dislike", "unrated"),
    "status": get_args(media.ReviewStatus),
}


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["csv", "json", "links"]
    text: str = Field(min_length=1, max_length=transfer.WEB_LIMIT)
    mode: Literal["merge", "likes"] = "merge"
    columns: dict[str, str] = Field(default_factory=dict, max_length=len(FIELDS))
    scales: dict[str, dict[str, str]] = Field(default_factory=dict, max_length=3)
    edits: dict[int, dict[str, str]] = Field(default_factory=dict, max_length=LIMIT)
    excluded: list[int] = Field(default_factory=list, max_length=LIMIT)
    group_id: int | None = Field(default=None, gt=0, lt=2**63)
    media_type: media.MediaType | None = None
    rating: Literal["like", "neutral", "dislike"] | None = None
    tags: list[str] = Field(default_factory=list, max_length=25)

    def validate_options(self, count):
        if any(n < 1 or n > count for n in [*self.edits, *self.excluded]):
            raise ValueError("Invalid row number.")
        for edit in self.edits.values():
            if edit.keys() - set(FIELDS) or any(len(value) > 4096 for value in edit.values()):
                raise ValueError("Invalid row correction.")
        for field, values in self.scales.items():
            if (
                field not in OPTIONS
                or len(values) > 100
                or any(v not in OPTIONS[field] or len(k) > 128 for k, v in values.items())
            ):
                raise ValueError("Check the rating, status and type scales.")


def read(source):
    text = source.text.lstrip("\ufeff")
    headers = []
    archive = None
    if source.format == "links":
        rows = []
        # Iterate over splitlines() boundaries without allocating every line.
        for match in re.finditer(r"[^\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+", text):
            url = match[0].strip()
            if not url:
                continue
            if len(rows) == 200:
                raise ValueError("Paste at most 200 links.")
            rows.append(
                dict(url=url, media_type=source.media_type, rating=source.rating, tags=source.tags)
            )
    elif source.format == "csv":
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        headers = next(reader, [])
        if (
            not 1 <= len(headers) <= 100
            or any(not h.strip() or len(h) > 160 for h in headers)
            or len({h.strip().casefold() for h in headers}) != len(headers)
        ):
            raise ValueError("Provide 1–100 distinct, nonempty CSV headers.")
        rows = []
        for values in reader:
            if not values:
                continue
            if len(rows) >= LIMIT + (headers == transfer.HEADERS):
                raise ValueError("Import at most 5,000 rows at a time.")
            if len(values) != len(headers):
                rows.append(None)
            else:
                rows.append(dict(zip(headers, values, strict=True)))
        if headers == transfer.HEADERS and rows and rows[0] and rows[0]["record"] == "library":
            if any(row is None for row in rows):
                raise ValueError("Check the column count in this archive.")
            archive = transfer.parse(text, "csv", "merge")
            if archive["version"] != transfer.VERSION:
                raise ValueError("Unknown archive version.")
            rows = archive["items"]
            headers = []
    else:
        data = json.loads(text, parse_constant=reject_number)
        if isinstance(data, dict) and "version" in data:
            if data["version"] != transfer.VERSION:
                raise ValueError("Unknown archive version.")
            archive = data
        rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not 1 <= len(rows) <= LIMIT:
        raise ValueError("Provide 1–5,000 rows.")
    source.validate_options(len(rows))
    if archive and (source.edits or source.scales or source.columns):
        raise ValueError("Select intact archive rows without remapping their contents.")
    lookup = {h.strip().casefold(): h for h in headers}
    columns = (
        {
            field: next((lookup[k] for k in ALIASES.get(field, (field,)) if k in lookup), "")
            for field in FIELDS
        }
        if headers
        else {}
    )
    if source.columns.keys() - columns.keys() or any(
        v and v not in headers for v in source.columns.values()
    ):
        raise ValueError("Choose a column from this file.")
    columns.update(source.columns)
    return rows, columns, headers, archive


def reject_number(value):
    raise ValueError("Use finite JSON numbers.")


def external(row, columns):
    lower = {k.strip().casefold(): v for k, v in row.items() if v is not None}
    if columns:
        fields = {field: row[col] for field, col in columns.items() if col}
    else:
        fields = {name: lower[name] for name in FIELDS if name in lower}
        fields["url"] = lower.get("url") or lower.get("titleurl")
        fields["youtube_id"] = transfer.external_video(lower)
        fields.setdefault("user_comment", lower.get("comment", ""))
        fields.setdefault("media_type", lower.get("type"))
        fields.setdefault("release_year", lower.get("year"))
        if "identity" in lower:
            fields["identity"] = lower["identity"]
    return fields


def editable(entry):
    values = {k: v for k, v in entry.items() if k in FIELDS and v is not None}
    identity = entry.get("identity")
    if isinstance(identity, dict):
        values.update({k: v for k, v in identity.items() if k in IDS})
    if isinstance(values.get("tags"), list):
        values["tags"] = ", ".join(str(t) for t in values["tags"])
    return {k: str(v)[:4096] for k, v in values.items()}


def convert(source, entry, index, raw):
    edit = source.edits.get(index, {})
    for key in OPTIONS:
        value = entry.get(key)
        if value is not None and str(value).strip():
            value = str(value).strip()
            if len(value) <= 128:
                raw[key] = value
            entry[key] = source.scales.get(key, {}).get(value, value.lower())
        else:
            entry[key] = None
    entry.update(edit)
    for key in ("url", "media_type", "release_year", "rating"):
        entry[key] = entry.get(key) or None
    if entry["rating"] == "unrated":
        entry["rating"] = None
    if source.mode == "likes":
        entry["rating"] = "like"
    entry["status"] = entry.get("status") or "pending"
    if isinstance(entry.get("tags"), str):
        entry["tags"] = [s.strip() for s in entry["tags"].split(",") if s.strip()]
    identity = entry.setdefault("identity", {})
    for key in IDS:
        if key in entry:
            identity[key] = entry.pop(key) or ("work" if key == "unit" else "")


def reason(error):
    if isinstance(error, ValidationError):
        first = error.errors(include_input=False, include_url=False)[0]
        return ".".join(map(str, first["loc"])) + " · " + first["msg"]
    return str(error)[:350]


def parse(source):
    try:
        rows, columns, headers, archive = read(source)
        sessions = SessionImport(archive.get("sessions", []) if archive else [])
    except (KeyError, AttributeError, TypeError, OverflowError, RecursionError, csv.Error) as exc:
        raise ValueError("Invalid file structure. Check CSV quoting and JSON records.") from exc
    output = []
    for n, row in enumerate(rows, 1):
        info = dict(number=n, fields={}, raw={})
        prepared = None
        try:
            if not isinstance(row, dict):  # A replacement can supply a complete row.
                if archive or not source.edits.get(n):
                    raise ValueError("Expected a record with one value per column.")
                row = dict.fromkeys(headers, "")
            entry = row if archive else external(row, columns)
            if not archive:
                convert(source, entry, n, info["raw"])
            info["fields"] = editable(entry)
            video = entry.pop("youtube_id", None) if not archive else None
            if video:
                video = video.strip()
                entry["url"] = entry["url"] or library.WATCH_PREFIX + video
                if library.normalize(entry["url"]) != (video, "video"):
                    raise ValueError("Check the YouTube ID and URL. They must match.")
            if not archive and len(entry.get("tags", [])) > 25:
                raise ValueError("Choose up to 25 tags.")
            if not entry.get("url") and not entry.get("title"):
                raise ValueError("Supply a URL or a title and media type.")
            record, kind, key, manual = transfer.prepare_record(entry, source.mode, sessions)
            if record.url and len(record.url) > 2083:
                raise ValueError("URL exceeds 2,083 characters.")
            info["fields"] = editable(record.model_dump())
            if video:
                info["fields"]["youtube_id"] = video
            if source.mode == "likes":
                info["fields"]["rating"] = "like"
            prepared = (record, kind, key, manual)
        except ValueError as exc:
            info.update(state="invalid", message=reason(exc))
        except (TypeError, AttributeError, OverflowError):
            info.update(state="invalid", message="Check the field types for this row.")
        output.append((info, prepared))
    return output, headers, columns, sessions, archive is not None

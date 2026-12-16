"""Optional owner searches and typed MusicBrainz matches."""

import re
import time
from typing import Annotated, Literal

import httpx
from fastapi import HTTPException
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from provider_http import CatalogClient

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def lower_id(value):
    return value.lower() if isinstance(value, str) else value


MBID = Annotated[str, Field(pattern=f"^{UUID}$"), BeforeValidator(lower_id)]
UNITS = {"recording": "track", "track": "track", "release": "release", "release-group": "album"}
KEY = rf"(recording|track|release|release-group)/{UUID}"
MusicKey = Annotated[str, Field(pattern=rf"^({KEY})?$"), BeforeValidator(lower_id)]


class ArtistCredit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    mbid: MBID


class MusicMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["MusicBrainz"]
    entity: Literal["recording", "release-group", "release", "track"]
    mbid: MBID
    title: str = Field(min_length=1, max_length=500)
    artists: list[ArtistCredit] = Field(min_length=1, max_length=32)
    year: int | None = Field(default=None, ge=1, le=9999, strict=True)
    note: str = Field(default="", max_length=500)
    length_ms: int | None = Field(default=None, gt=0, le=604800000, strict=True)
    country: str = Field(default="", max_length=12)
    format: str = Field(default="", max_length=100)
    barcode: str = Field(default="", max_length=40)
    release_group_id: MBID | None = None
    release_id: MBID | None = None
    recording_id: MBID | None = None
    album: str = Field(default="", max_length=500)
    disc: int | None = Field(default=None, gt=0, le=9999, strict=True)
    number: str = Field(default="", max_length=32)

    @model_validator(mode="after")
    def check_entity(self):
        track = (self.release_id, self.recording_id, self.album, self.disc, self.number)
        if self.entity == "track":
            if not all(track):
                raise ValueError(
                    "A release track needs its release, recording, album, disc and number."
                )
        elif any(track):
            raise ValueError("Only release tracks have track coordinates.")
        if self.entity not in ("track", "release") and (
            self.release_group_id or self.country or self.barcode or self.format
        ):
            raise ValueError("Select a release for edition details.")
        if self.entity not in ("recording", "track") and self.length_ms is not None:
            raise ValueError("Length describes a recording or track.")
        return self

    @property
    def key(self):
        return f"{self.entity}/{self.mbid}"


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    entity: Literal["recording", "release-group", "release"]
    title: str = Field(default="", max_length=250)
    artist: str = Field(default="", max_length=200)
    page: int = Field(default=1, ge=1, le=100, strict=True)

    @model_validator(mode="after")
    def terms(self):
        if not self.title and not self.artist:
            raise ValueError("Enter a title or an artist.")
        return self


class Tracks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    release_id: MBID


def phrase(value):
    # Keep owner input inside one literal Lucene phrase.
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def credits(row):
    if not isinstance(row["artist-credit"], list) or len(row["artist-credit"]) > 32:
        raise ValueError("Unsupported artist credits.")
    return [
        ArtistCredit(name=c.get("name") or c["artist"]["name"], mbid=c["artist"]["id"])
        for c in row["artist-credit"]
    ]


def release_fields(row, medium):
    group = row.get("release-group") or {}
    formats = dict.fromkeys(
        m["format"] for m in ([medium] if medium else row.get("media", [])) if m.get("format")
    )
    return dict(
        release_group_id=group.get("id"),
        country=row.get("country") or "",
        barcode=row.get("barcode") or "",
        format=", ".join(formats)[:100],
    )


def parse(row, entity, *, release=None, medium=None):
    try:
        origin = release or row
        date = origin.get("date") or origin.get("first-release-date") or ""
        year = int(date[:4]) if re.fullmatch(r"[1-9][0-9]{3}(?:-[0-9]{2}){0,2}", date) else None
        extra = release_fields(origin, medium) if entity in ("release", "track") else {}
        if entity == "track":
            extra.update(
                recording_id=row["recording"]["id"],
                release_id=release["id"],
                disc=medium["position"],
                number=row["number"],
                album=release["title"],
            )
        return MusicMatch(
            provider="MusicBrainz",
            entity=entity,
            mbid=row["id"],
            title=row["title"],
            artists=credits(row if row.get("artist-credit") else row["recording"]),
            year=year,
            note=origin.get("disambiguation") or "",
            length_ms=(row.get("length") or None) if entity in ("track", "recording") else None,
            **extra,
        )
    except (TypeError, AttributeError, KeyError, ValueError):
        return None


PAGE = 10


class MusicBrainz(CatalogClient):
    pause_until = 0

    async def fetch(self, client, body):
        if time.monotonic() < self.pause_until:
            raise HTTPException(429, "MusicBrainz is busy. Wait a minute before retrying.")
        try:
            if isinstance(body, Tracks):
                data = await self.get(
                    client,
                    "/release/" + body.release_id,
                    inc="recordings artist-credits release-groups",
                    fmt="json",
                )
                if data.get("id") != body.release_id or not isinstance(data.get("media"), list):
                    raise ValueError("Invalid release.")
                matches = []
                for medium in data["media"]:
                    for row in medium["tracks"]:
                        if track := parse(row, "track", release=data, medium=medium):
                            matches.append(track)
                            if len(matches) == 100:
                                return dict(matches=matches, limited=True)
                return dict(matches=matches)

            field = body.entity.replace("-", "")
            terms = [(field, body.title), ("artist", body.artist)]
            query = " AND ".join(f"{key}:{phrase(value)}" for key, value in terms if value)
            data = await self.get(
                client,
                "/" + body.entity,
                fmt="json",
                query=query,
                limit=PAGE,
                offset=(body.page - 1) * PAGE,
            )
            rows = data[body.entity + "s"]
            if not isinstance(rows, list):
                raise ValueError("Invalid search results.")
            return dict(
                matches=[m for row in rows[:PAGE] if (m := parse(row, body.entity))],
                more=body.page < 100 and data.get("count", 0) > body.page * PAGE,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return dict(matches=[])
            if exc.response.status_code != 503:
                raise
        except HTTPException as exc:
            if exc.status_code != 429:
                raise
        self.pause_until = time.monotonic() + 60
        raise HTTPException(429, "MusicBrainz is busy. Wait a minute or enter details manually.")


def routes(app):
    catalog = MusicBrainz("https://musicbrainz.org/ws/2")

    @app.post("/music/search")
    async def search(body: Search):
        return await catalog.lookup(body)

    @app.post("/music/tracks")
    async def tracks(body: Tracks):
        return await catalog.lookup(body)

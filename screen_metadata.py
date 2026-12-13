"""Owner-initiated lookups. Search results are drafts, never automatic edits."""

import asyncio
import json
import re
from html import unescape
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from media import ScreenDetails

WIKIDATA = "https://www.wikidata.org/w/api.php"
TVMAZE = "https://api.tvmaze.com/search/shows"


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    media_type: Literal["film", "documentary", "tv_show"]
    title: str = Field(min_length=1, max_length=250)


async def read(client, url, **params):
    async with client.stream("GET", url, params=params) as response:
        if response.status_code == 429:
            raise HTTPException(429, "Metadata provider is busy. Try again later.")
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes(65536):
            body.extend(chunk)
            if len(body) > 6_000_000:
                raise ValueError("Oversized response")
    data = json.loads(body)
    if isinstance(data, dict) and "error" in data:
        raise ValueError("Provider error")
    return data


def year(value):
    match = re.match(r"^\+?([1-9][0-9]{3})-", value or "")
    return int(match[1]) if match else None


async def shows(client, title):
    rows = await read(client, TVMAZE, q=title)
    results = []
    for row in rows[:10]:
        show = row["show"]
        station = show.get("network") or show.get("webChannel") or {}
        summary = unescape(re.sub(r"<[^>]+>", " ", show.get("summary") or ""))
        results.append(
            ScreenDetails(
                provider="TVmaze",
                source_id=str(show["id"]),
                title=show["name"],
                year=year(show.get("premiered")),
                language=show.get("language") or "",
                genres=", ".join(show.get("genres") or []),
                country=(station.get("country") or {}).get("name") or "",
                network=station.get("name") or "",
                series_status=show.get("status") or "",
                runtime_minutes=show.get("averageRuntime") or show.get("runtime") or None,
                overview=" ".join(summary.split())[:4000],
            )
        )
    return results


def claim_values(entity, prop):
    for claim in entity.get("claims", {}).get(prop, []):
        if claim.get("rank") == "deprecated":
            continue
        yield claim["mainsnak"].get("datavalue", {}).get("value")


def values(entity, prop):
    for value in claim_values(entity, prop):
        if isinstance(value, dict):
            yield value


def language_code(entity):
    # Prefer ISO 639-1, then ISO 639-3 or 639-2 for languages without a two-letter code.
    for prop, size in (("P218", 2), ("P220", 3), ("P219", 3)):
        for value in claim_values(entity, prop):
            if (
                isinstance(value, str)
                and len(value) == size
                and value.isascii()
                and value.isalpha()
            ):
                return value.lower()


def runtime(entity):
    for duration in values(entity, "P2047"):
        factor = {"Q7727": 1, "Q11574": 1 / 60, "Q25235": 60}.get(duration["unit"].split("/")[-1])
        if factor:
            minutes = round(float(duration["amount"]) * factor)
            if 0 < minutes <= 100000:
                return minutes


async def films(client, title):
    search = await read(
        client,
        WIKIDATA,
        action="wbsearchentities",
        format="json",
        search=title,
        language="en",
        type="item",
        limit=15,
    )
    hits = [
        hit
        for hit in search["search"]
        if re.search(r"\b(film|movie|documentary)\b", hit.get("description", ""), re.I)
        and hit.get("label")
    ][:6]
    if not hits:
        return []

    async def entities(ids, props):
        data = await read(
            client,
            WIKIDATA,
            action="wbgetentities",
            format="json",
            ids="|".join(ids),
            props=props,
            languages="en",
        )
        return data["entities"]

    records = await entities([r["id"] for r in hits], "claims")
    # Resolve credits in bounded label batches, preserving result order.
    candidates = []
    ids = {}
    language_ids = {}
    for hit in hits:
        record = records.get(hit["id"], {})
        types = {v["id"] for v in values(record, "P31")}
        if not (
            types & {"Q11424", "Q93204", "Q24862", "Q202866", "Q506240"}
            or list(values(record, "P57"))
        ):
            continue
        credits = {}
        for field, prop in (
            ("director", "P57"),
            ("genres", "P136"),
            ("country", "P495"),
            ("language", "P364"),
        ):
            limit = 10 if field == "language" else 2
            credits[field] = [v["id"] for v in values(record, prop)][:limit]
            target = language_ids if field == "language" else ids
            target.update(dict.fromkeys(credits[field]))
        candidates.append((hit, record, credits))

    def english_label(entity):
        return entity.get("labels", {}).get("en", {}).get("value")

    labels = {}
    keys = [key for key in ids if key not in language_ids]
    for start in range(0, len(keys), 50):
        batch = await entities(keys[start : start + 50], "labels")
        labels.update({key: english_label(entity) for key, entity in batch.items()})

    # Fetch claims only for languages. Other linked entities can have very large records.
    codes = {}
    keys = list(language_ids)
    for start in range(0, len(keys), 10):
        batch = await entities(keys[start : start + 10], "labels|claims")
        for key, entity in batch.items():
            if code := language_code(entity):
                codes[key] = code
            labels[key] = english_label(entity) or codes.get(key)

    def names(keys):
        return ", ".join(name for key in keys if (name := labels.get(key)))

    results = []
    for hit, record, credits in candidates:
        release = next(
            (v["time"] for v in values(record, "P577") if v.get("precision", 0) >= 9), None
        )
        results.append(
            ScreenDetails(
                provider="Wikidata",
                source_id=hit["id"],
                title=hit["label"],
                year=year(release),
                overview=hit["description"],
                runtime_minutes=runtime(record),
                language_codes=list(
                    dict.fromkeys(codes[k] for k in credits["language"] if k in codes)
                ),
                **{key: names(keys) for key, keys in credits.items()},
            )
        )
    return results


async def lookup(body: Search):
    try:
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(
                timeout=6,
                follow_redirects=False,
                trust_env=False,
                headers={"User-Agent": "media-recs/1.0 (https://github.com/Fooftilly/media-recs)"},
            ) as client,
        ):
            search = shows if body.media_type == "tv_show" else films
            return await search(client, body.title)
    except (
        TimeoutError,
        httpx.HTTPError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
    ) as exc:
        raise HTTPException(
            502, "Could not read the metadata provider. Try again or enter details manually."
        ) from exc

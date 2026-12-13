"""Owner-initiated lookups. Search results are drafts, never automatic edits."""

import re
from html import unescape
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import tmdb
import tunnel_keys
from media import COMMONS_FILE, IMDB_ID, LOCALE, TVMAZE_POSTER, ScreenDetails
from provider_http import provider_client, read, year

WIKIDATA = "https://www.wikidata.org/w/api.php"
TVMAZE = "https://api.tvmaze.com/search/shows"


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    media_type: Literal["film", "documentary", "tv_show"]
    title: str = Field(min_length=1, max_length=250)
    provider: Literal["TMDB", "Wikidata", "TVmaze"] | None = None
    locale: str = Field(default="en-US", pattern=LOCALE)


def tvmaze_poster(show):
    image = (show.get("image") or {}).get("medium") or ""
    host = "https://static.tvmaze.com"
    if image.startswith(host) and re.fullmatch(TVMAZE_POSTER, image[len(host) :]):
        return image[len(host) :]


def external_id(value):
    if isinstance(value, str) and re.fullmatch(IMDB_ID, value):
        return value


async def shows(client, title):
    rows = await read(client, TVMAZE, q=title)
    return tvmaze_results(rows)


class ShowRequest(BaseModel):
    source_id: str = Field(pattern=r"^[1-9][0-9]{0,23}$")


async def tvmaze_details(body: ShowRequest):
    async with provider_client() as client:
        show = await read(client, f"https://api.tvmaze.com/shows/{body.source_id}", embed="seasons")
        if str(show["id"]) != body.source_id:
            raise ValueError("Unexpected title")
        return tvmaze_results([{"show": show}])[0]


def tvmaze_results(rows):
    results = []
    for row in rows[:10]:
        show = row["show"]
        station = show.get("network") or show.get("webChannel") or {}
        summary = unescape(re.sub(r"<[^>]+>", " ", show.get("summary") or ""))
        results.append(
            ScreenDetails(
                provider="TVmaze",
                source_id=str(show["id"]),
                imdb_id=external_id((show.get("externals") or {}).get("imdb")),
                tvmaze_poster=tvmaze_poster(show),
                seasons=[
                    dict(
                        number=s["number"],
                        count=s.get("episodeOrder") or 0,
                        name=(s.get("name") or "")[:150],
                    )
                    for s in (show.get("_embedded") or {}).get("seasons", [])[:500]
                ],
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

    return await wikidata_records(client, hits)


async def wikidata_records(client, hits, *, supplement=False):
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
        if not supplement and not (
            types & {"Q11424", "Q93204", "Q24862", "Q202866", "Q506240"}
            or list(values(record, "P57"))
        ):
            continue
        credits = {}
        for field, prop in (
            ("director", "P57"),
            ("genres", "P136"),
            ("country", "P495"),
            ("cast", "P161"),
            ("production_companies", "P272"),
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

    limits = {
        "language": 1000,
        "director": 400,
        "genres": 400,
        "country": 200,
        "cast": 600,
        "production_companies": 600,
    }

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
                imdb_id=next(
                    (external_id(v) for v in claim_values(record, "P345") if external_id(v)), None
                ),
                commons_file=next(
                    (
                        v
                        for v in claim_values(record, "P18")
                        if isinstance(v, str) and re.fullmatch(COMMONS_FILE, v)
                    ),
                    None,
                ),
                year=year(release),
                overview=hit["description"],
                runtime_minutes=runtime(record),
                language_codes=list(
                    dict.fromkeys(codes[k] for k in credits["language"] if k in codes)
                ),
                **{key: names(keys)[: limits[key]] for key, keys in credits.items()},
            )
        )
    return results


def providers():
    return {"tmdb": tunnel_keys.tmdb_configured()}


async def lookup(body: Search):
    async with provider_client() as client:
        if body.provider == "TMDB":
            return await tmdb.search(client, body.media_type, body.title, body.locale)
        tv = body.media_type == "tv_show"
        if body.provider and body.provider != ("TVmaze" if tv else "Wikidata"):
            raise HTTPException(422, "Choose a provider for this media type.")
        return await (shows if tv else films)(client, body.title)


class Supplement(BaseModel):
    wikidata_id: str = Field(pattern=r"^Q[1-9][0-9]{0,18}$")


async def supplement(body: Supplement):
    async with provider_client() as client:
        [record] = await wikidata_records(
            client,
            [dict(id=body.wikidata_id, label=body.wikidata_id, description="")],
            supplement=True,
        )
        return record.model_dump(
            include={
                "year",
                "genres",
                "country",
                "language",
                "language_codes",
                "director",
                "cast",
                "production_companies",
                "imdb_id",
                "runtime_minutes",
                "commons_file",
            },
            exclude_defaults=True,
        )

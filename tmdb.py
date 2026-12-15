"""Explicit TMDB searches, followed by one selected title or season."""

import asyncio
import re
from typing import Literal

from babel import Locale
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import tunnel_keys
from media import IMDB_ID, LOCALE, POSTER_PATH, ScreenDetails, Season, SeasonNumber
from provider_http import provider_client, read, year
from tmdb_setup import valid_token

API = "https://api.themoviedb.org/3"


async def fetch(client, path, locale, **params):
    token = await asyncio.to_thread(tunnel_keys.lookup, tunnel_keys.TMDB)
    if not valid_token(token):
        raise HTTPException(
            503,
            "Unlock the keyring or run ./start.py --configure-tmdb. You can also select another provider.",
        )
    # Each provider operation gets a fresh client. No credentials on artwork requests.
    client.headers["Authorization"] = f"Bearer {token}"
    return await read(client, API + path, language=locale, **params)


def names(rows, limit, key="name"):
    return ", ".join(dict.fromkeys(row[key] for row in rows if row.get(key)))[:limit]


def match(data, kind, locale):
    tv = kind == "tv"
    label = "name" if tv else "title"
    original = data.get("original_" + label) or ""
    poster = data.get("poster_path") or ""
    return dict(
        provider="TMDB",
        source_id=str(data["id"]),
        tmdb_type=kind,
        locale=locale,
        title=(data.get(label) or original)[:250],
        original_title=original[:250],
        year=year(data.get("first_air_date" if tv else "release_date")),
        overview=(data.get("overview") or "")[:4000],
        poster_path=poster if re.fullmatch(POSTER_PATH, poster) else None,
    )


async def search(client, media_type, title, locale):
    kind = "tv" if media_type == "tv_show" else "movie"
    if re.fullmatch(IMDB_ID, title):
        data = await fetch(client, f"/find/{title}", locale, external_source="imdb_id")
        results = data[kind + "_results"]
    else:
        data = await fetch(client, f"/search/{kind}", locale, query=title, include_adult="false")
        results = data["results"]
    return [ScreenDetails(**match(row, kind, locale)) for row in results[:10]]


class Title(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^[1-9][0-9]{0,23}$")
    locale: str = Field(default="en-US", pattern=LOCALE)
    tmdb_type: Literal["movie", "tv"]


async def details(body: Title):
    kind = body.tmdb_type
    tv = kind == "tv"
    credits_key = "aggregate_credits" if tv else "credits"
    async with provider_client() as client:
        data = await fetch(
            client,
            f"/{kind}/{body.source_id}",
            body.locale,
            append_to_response=credits_key + ",external_ids",
        )
        if str(data["id"]) != body.source_id:
            raise ValueError("Unexpected title")
        credits = data.get(credits_key) or {}
        ids = data.get("external_ids") or {}
        imdb = ids.get("imdb_id") or data.get("imdb_id") or ""
        wiki = ids.get("wikidata_id") or ""
        directors = [
            person
            for person in credits.get("crew", [])
            if person.get("job") == "Director"
            or any(j.get("job") == "Director" for j in person.get("jobs", []))
        ]
        spoken = data.get("spoken_languages") or []
        codes = list(
            dict.fromkeys(
                c
                for c in [data.get("original_language"), *(s.get("iso_639_1") for s in spoken)]
                if c and re.fullmatch("[a-z]{2,3}", c)
            )
        )[:10]
        runtime = data.get("runtime")
        if tv:
            runtime = next(iter(data.get("episode_run_time") or []), None) or (
                data.get("last_episode_to_air") or {}
            ).get("runtime")
        return ScreenDetails(
            **match(data, kind, body.locale),
            imdb_id=imdb if re.fullmatch(IMDB_ID, imdb) else None,
            wikidata_id=wiki if re.fullmatch(r"Q[1-9][0-9]{0,18}", wiki) else None,
            genres=names(data.get("genres") or [], 400),
            language_codes=codes,
            language=", ".join(Locale("en").languages.get(c, c) for c in codes),
            country=names(data.get("production_countries") or [], 200)
            or ", ".join(data.get("origin_country") or [])[:200],
            cast=names(credits.get("cast", [])[:12], 600),
            director=names(directors, 400),
            created_by=names(data.get("created_by") or [], 400) if tv else "",
            production_companies=names(data.get("production_companies") or [], 600),
            network=names(data.get("networks") or [], 200),
            runtime_minutes=runtime or None,
            series_status=(data.get("status") or "")[:100] if tv else "",
            seasons=[
                Season(
                    number=s["season_number"],
                    name=(s.get("name") or "")[:150],
                    count=s.get("episode_count") or 0,
                )
                for s in (data.get("seasons") or [])[:500]
            ]
            if tv
            else [],
        )


class SeasonRequest(Title):
    tmdb_type: Literal["tv"]
    season: SeasonNumber


async def episodes(body: SeasonRequest):
    async with provider_client() as client:
        data = await fetch(client, f"/tv/{body.source_id}/season/{body.season}", body.locale)
        if type(data["season_number"]) is not int or data["season_number"] != body.season:
            raise ValueError("Unexpected season")
        # A repeated number beyond the display limit still makes the first listing ambiguous.
        overflow = {row.get("episode_number") for row in data["episodes"][1000:]}
        for row in data["episodes"][:1000]:
            if ("season_number" in row and row["season_number"] != body.season) or (
                "show_id" in row and str(row["show_id"]) != body.source_id
            ):
                raise ValueError("Unexpected episode identity")
        return [
            dict(
                number=e["episode_number"],
                name=(e.get("name") or "")[:200],
                air_date=e.get("air_date")
                if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", e.get("air_date") or "")
                else "",
            )
            for e in data["episodes"][:1000]
            if type(e.get("episode_number")) is int
            and 1 <= e["episode_number"] <= 99999
            and e["episode_number"] not in overflow
        ]

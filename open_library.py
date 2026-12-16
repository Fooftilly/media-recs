"""Owner-initiated, low-volume Open Library catalog lookups."""

import asyncio
import re
import time
from collections import OrderedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator

from provider_http import provider_client, read
from work_identity import BookMatch, isbn13

ROOT = "https://openlibrary.org"
PAGE = 10
INTERVAL = 1.05


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(default="", max_length=250)
    author: str = Field(default="", max_length=160)
    isbn: str = Field(default="", max_length=32)

    @model_validator(mode="after")
    def choose_query(self):
        if bool(self.isbn) == bool(self.title or self.author):
            raise ValueError("Search by ISBN or by title and author.")
        if self.isbn:
            self.isbn = isbn13(self.isbn)
        return self


class Editions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    work: BookMatch
    page: int = Field(default=1, ge=1, le=100)


def strings(values, size, limit):
    if not isinstance(values, list):
        return []
    return [v.strip()[:size] for v in values[:limit] if isinstance(v, str) and v.strip()]


def year(value):
    if match := re.search(r"\b([1-9][0-9]{3})\b", str(value)):
        return int(match[1])


def cover(ids):
    if isinstance(ids, list):
        return next((v for v in ids if type(v) is int and 0 < v <= 2147483647), None)


def description(row):
    value = row.get("description")
    if isinstance(value, dict):
        value = value.get("value")
    return value.strip()[:2500] if isinstance(value, str) else ""


def identifier(value, path, suffix):
    if isinstance(value, str):
        code = value.removeprefix(f"/{path}/")
        if re.fullmatch(r"OL[1-9][0-9]{0,17}" + suffix, code):
            return code


def edition(work, row, expected=""):
    key = identifier(row.get("key"), "books", "M")
    if not key or not isinstance(row.get("title"), str) or not row["title"].strip():
        return None
    if row.get("works") and not any(w.get("key") == "/works/" + work.work_id for w in row["works"]):
        return None
    codes = set()
    for field in ("isbn_13", "isbn_10"):
        for value in strings(row.get(field), 64, 16):
            try:
                codes.add(isbn13(value))
            except ValueError:
                continue
    if expected and expected not in codes:
        return None
    languages = []
    for lang in row.get("languages") or []:
        if isinstance(lang, dict) and re.fullmatch(r"/languages/[a-z]{2,3}", lang.get("key", "")):
            languages.append(lang["key"].split("/")[-1])
    return BookMatch(
        provider="Open Library",
        work_id=work.work_id,
        edition_id=key,
        title=row["title"].strip()[:250],
        authors=work.authors,
        year=year(row.get("publish_date")),
        languages=languages[:16],
        publisher=", ".join(strings(row.get("publishers"), 100, 2))[:200],
        isbn=expected or (next(iter(codes)) if len(codes) == 1 else ""),
        description=description(row) or work.description,
        cover_id=cover(row.get("covers")),
    )


class Catalog:
    """One queue and bounded result cache per owner application."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.next_request = 0
        self.cache = OrderedDict()

    async def get(self, client, path, **params):
        await asyncio.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + INTERVAL
        data = await read(client, ROOT + path, **params)
        if not isinstance(data, dict):
            raise ValueError("Invalid catalog response.")
        return data

    async def lookup(self, body):
        key = (type(body), body.model_dump_json())
        async with provider_client() as client, self.lock:
            cached = self.cache.get(key)
            if cached and cached[0] > time.monotonic():
                self.cache.move_to_end(key)
                return cached[1]
            if isinstance(body, Search):
                result = await self.search(client, body)
            else:
                result = await self.editions(client, body)
            self.cache[key] = (time.monotonic() + 600, result)
            if len(self.cache) > 32:
                self.cache.popitem(last=False)
            return result

    async def search(self, client, body):
        fields = "key,title,author_name,first_publish_year,cover_i"
        if body.isbn:
            fields += ",editions,editions.key"
        data = await self.get(
            client,
            "/search.json",
            fields=fields,
            limit=3 if body.isbn else 10,
            **body.model_dump(exclude_defaults=True),
        )
        results = []
        if not isinstance(data["docs"], list):
            raise ValueError("Invalid search response.")
        for row in data["docs"][: 3 if body.isbn else 10]:
            code = identifier(row.get("key"), "works", "W")
            if not code or not isinstance(row.get("title"), str) or not row["title"].strip():
                continue
            work = BookMatch(
                provider="Open Library",
                work_id=code,
                title=row["title"].strip()[:250],
                authors=strings(row.get("author_name"), 160, 12),
                year=year(row.get("first_publish_year")),
                cover_id=cover([row.get("cover_i")]),
            )
            if not body.isbn:
                results.append(work)
                continue
            # Work-wide ISBN lists combine different editions. Check the specific record.
            for hit in row.get("editions", {}).get("docs", [])[:1]:
                if key := identifier(hit.get("key"), "books", "M"):
                    details = await self.get(client, f"/books/{key}.json")
                    match = edition(work, details, body.isbn)
                    if match and match.edition_id == key and details.get("works"):
                        if not match.description:
                            path = "/works/" + code
                            work_data = await self.get(client, path + ".json")
                            if work_data.get("key") == path:
                                match.description = description(work_data)
                        results.append(match)
        return dict(matches=results)

    async def editions(self, client, body):
        work = body.work
        if work.edition_id:
            raise ValueError("Select a work first.")
        path = "/works/" + work.work_id
        data = await self.get(client, path + ".json")
        if data.get("key") != path:
            raise ValueError("Work identifier mismatch.")
        work.description = description(data)
        work.cover_id = cover(data.get("covers")) or work.cover_id
        page = await self.get(
            client, path + "/editions.json", limit=PAGE, offset=(body.page - 1) * PAGE
        )
        rows = page["entries"]
        if not isinstance(rows, list):
            raise ValueError("Invalid editions.")
        return dict(
            work=work,
            matches=[m for row in rows[:PAGE] if (m := edition(work, row))],
            more=body.page < 100 and page.get("size", 0) > PAGE * body.page,
        )


def routes(app):
    catalog = Catalog()

    @app.post("/books/search")
    async def search(body: Search):
        return await catalog.lookup(body)

    @app.post("/books/editions")
    async def editions(body: Editions):
        return await catalog.lookup(body)

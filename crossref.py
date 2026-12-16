"""Owner-requested bibliographic metadata. Never follow a result or fetch full text."""

import re
import time
from datetime import date
from html.parser import HTMLParser
from urllib.parse import quote

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from provider_http import CatalogClient
from work_identity import PaperMatch, Source, doi_key

ROOT = "https://api.crossref.org"


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    doi: str = Field(default="", max_length=512)
    title: str = Field(default="", max_length=250)
    author: str = Field(default="", max_length=160)
    abstract_permitted: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_terms(self):
        if self.doi:
            if self.title or self.author:
                raise ValueError("Look up a DOI separately from a title or author.")
            self.doi = doi_key(self.doi)
        elif not (self.title or self.author) or self.abstract_permitted:
            raise ValueError("Enter a title or author. Abstract requests require a specific DOI.")
        return self


class PlainText(HTMLParser):
    """Convert JATS to plain text. No external documents or resources."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_endtag(self, tag):
        if tag.split(":")[-1] in ("title", "p", "sec", "list-item"):
            self.parts.append(" ")


def plain(value, limit):
    if not isinstance(value, str):
        return ""
    parser = PlainText()
    try:
        parser.feed(value[: limit * 6])
        parser.close()
    except (AssertionError, ValueError):
        return ""
    return " ".join("".join(parser.parts).split())[:limit]


def first(row, key, limit):
    values = row.get(key)
    return plain(values[0], limit) if isinstance(values, list) and values else ""


def published(row):
    for field in ("published", "issued", "published-online", "published-print"):
        value = row.get(field)
        parts = value.get("date-parts") if isinstance(value, dict) else None
        if not isinstance(parts, list) or not parts or not isinstance(parts[0], list):
            continue
        stamp = parts[0]
        if not 1 <= len(stamp) <= 3 or any(type(n) is not int for n in stamp):
            continue
        try:
            return date(*stamp, *([1] * (3 - len(stamp)))).isoformat()[: len(stamp) * 3 + 1]
        except (ValueError, OverflowError):
            continue
    return ""


def author_names(values):
    if not isinstance(values, list):
        return []
    names = []
    for author in values[:50]:
        if not isinstance(author, dict):
            continue
        name = (
            plain(author.get("name"), 160)
            or " ".join(
                plain(author.get(field), 160) for field in ("given", "family", "suffix")
            ).strip()
        )
        if name:
            names.append(name[:160])
    return names


def match(row, request):
    if not isinstance(row, dict) or not isinstance(row.get("DOI"), str):
        return None
    language = row.get("language")
    article_type = row.get("type")
    try:
        paper = PaperMatch(
            provider="Crossref",
            doi=row["DOI"],
            title=first(row, "title", 500),
            authors=author_names(row.get("author")),
            publication=first(row, "container-title", 300),
            publisher=plain(row.get("publisher"), 200),
            published=published(row),
            article_type=article_type if isinstance(article_type, str) else "",
            language=language.lower()
            if isinstance(language, str)
            and re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?", language)
            else "",
            abstract=plain(row.get("abstract"), 6000) if request.abstract_permitted else "",
        )
    except ValidationError:
        return None
    if request.doi and paper.doi != request.doi:
        return None
    # Only the deposited landing page is offered. Ignore license and download links.
    source = None
    resource = row.get("resource")
    primary = resource.get("primary") if isinstance(resource, dict) else None
    if isinstance(primary, dict) and primary.get("URL"):
        try:
            source = Source(url=primary["URL"], role="publisher")
        except ValidationError:
            pass
    return dict(paper=paper, source=source)


class Crossref(CatalogClient):
    pause_until = 0

    async def fetch(self, client, body):
        if time.monotonic() < self.pause_until:
            raise HTTPException(429, "Crossref is busy. Wait a minute before searching again.")
        try:
            if body.doi:
                prefix, suffix = body.doi.split("/", 1)
                data = await self.get(client, f"/works/{prefix}/" + quote(suffix, safe=""))
            else:
                terms = {"query.bibliographic": body.title, "query.author": body.author}
                data = await self.get(
                    client, "/works", rows=8, **{k: v for k, v in terms.items() if v}
                )
        except httpx.HTTPStatusError as exc:
            if body.doi and exc.response.status_code == 404:
                return []
            raise
        except HTTPException as exc:
            if exc.status_code == 429:
                self.pause_until = time.monotonic() + 60
            raise
        if data.get("status") != "ok" or not isinstance(data.get("message"), dict):
            raise ValueError("Invalid Crossref response.")
        message = data["message"]
        rows = [message] if body.doi else message.get("items")
        if not isinstance(rows, list):
            raise ValueError("Invalid Crossref result list.")
        return [item for row in rows[:8] if (item := match(row, body))]


def routes(app):
    catalog = Crossref(ROOT)

    @app.post("/papers/search")
    async def search(body: Search):
        return await catalog.lookup(body)

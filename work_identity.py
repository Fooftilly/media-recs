"""Explicit work qualifiers and typed links. No provider lookups."""

import json
import re
import unicodedata
from datetime import date
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from babel.core import get_global
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from musicbrainz import KEY, UNITS, MusicKey, MusicMatch


def music_key(parts):
    if provider_host(parts) == "musicbrainz.org":
        path = parts.path.removeprefix("/").removesuffix("/").lower()
        if re.fullmatch(KEY, path):
            return path
    return ""


def provider_host(parts):
    return (parts.hostname or "").lower().rstrip(".").removeprefix("www.")


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: Literal["catalog", "publisher", "full_text", "trailer", "other"]
    url: str = Field(min_length=1, max_length=2083)
    primary: bool = Field(default=False, strict=True)

    @field_validator("url")
    @classmethod
    def direct_page(cls, value):
        from library import normalize

        url, kind = normalize(value)
        if kind == "video":
            raise ValueError(
                "Save a YouTube video as its own item to preserve playback and channel rules."
            )
        if len(url) > 2083:
            raise ValueError("Normalized link too long.")
        return url


def isbn13(raw):
    value = re.sub(r"[ -]", "", raw).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", value):
        if sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(value)) % 11:
            raise ValueError("Check the ISBN-10 check digit.")
        stem = "978" + value[:9]
    elif re.fullmatch(r"97[89][0-9]{10}", value):
        stem = value[:12]
    else:
        raise ValueError("Enter an ISBN-10 or ISBN-13.")
    digit = str(-sum(int(c) * (1 + 2 * (i % 2)) for i, c in enumerate(stem)) % 10)
    if len(value) == 13 and value[-1] != digit:
        raise ValueError("Check the ISBN-13 check digit.")
    return stem + digit


def is_music_link(url):
    return bool(url and "musicbrainz.org" in url.lower() and music_key(urlsplit(url)))


def manual_page(url):
    return is_doi_link(url) or is_music_link(url)


def is_doi_link(url):
    if not url or "doi.org" not in url.lower():
        return False
    parts = urlsplit(url)
    return provider_host(parts) in ("doi.org", "dx.doi.org") and parts.path.startswith("/10.")


def doi_key(raw):
    value = re.sub(r"^doi:\s*", "", raw, flags=re.I)
    if re.match(r"^https?://(?:(?:dx|www)\.)?doi\.org\.?/", value, re.I):
        path = urlsplit(value).path[1:]
        if re.search(r"%(?![0-9a-fA-F]{2})", path):
            raise ValueError("Malformed DOI URL encoding.")
        value = unquote(path, errors="strict")
    if not re.fullmatch(r"10\.[0-9]{4,9}/[^\s\x00-\x1f\x7f]+", value):
        raise ValueError("Enter a DOI or a doi.org link.")
    if any(part in (".", "..") for part in value.split("/")) or len(value.lower()) > 512:
        raise ValueError("Check the DOI suffix and length.")
    return value.lower()


class PaperMatch(BaseModel):
    """Bibliographic snapshot for a single DOI. Links remain in Identity.sources."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["Crossref"]
    doi: str = Field(min_length=1, max_length=512)
    title: str = Field(min_length=1, max_length=500)
    authors: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=50
    )
    publication: str = Field(default="", max_length=300)
    publisher: str = Field(default="", max_length=200)
    article_type: str = Field(default="", pattern=r"^([a-z][a-z0-9-]{0,63})?$")
    published: str = Field(default="", pattern=r"^([0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?)?$")
    year: int | None = Field(default=None, strict=True, ge=1, le=9999)
    language: str = Field(default="", pattern=r"^([a-z]{2,3}(-[a-z0-9]{2,8})?)?$")
    abstract: str = Field(default="", max_length=6000)

    @model_validator(mode="after")
    def validate_record(self):
        self.doi = doi_key(self.doi)
        if self.published:
            # Check the calendar without assigning a precision the source did not give.
            stamp = date.fromisoformat(self.published + "-01" * (2 - self.published.count("-")))
            if self.year and self.year != stamp.year:
                raise ValueError("Publication date and year disagree.")
            self.year = stamp.year
        elif self.year:
            self.published = f"{self.year:04d}"
        return self


class BookMatch(BaseModel):
    """A catalog snapshot. The structured identifiers also belong to the work."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["Open Library"]
    work_id: str = Field(pattern=r"^OL[1-9][0-9]{0,17}W$")
    edition_id: str = Field(default="", pattern=r"^(OL[1-9][0-9]{0,17}M)?$")
    isbn: str = Field(default="", max_length=32)
    title: str = Field(min_length=1, max_length=250)
    authors: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=12
    )
    year: int | None = Field(default=None, strict=True, ge=1, le=9999)
    languages: list[Annotated[str, Field(pattern=r"^[a-z]{2,3}$")]] = Field(
        default_factory=list, max_length=16
    )
    publisher: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=2500)
    cover_id: int | None = Field(default=None, gt=0, le=2147483647, strict=True)

    @field_validator("languages")
    @classmethod
    def canonical(cls, values):
        aliases = get_global("language_aliases")
        return list(dict.fromkeys(aliases.get(code, code).split("_")[0] for code in values))

    @model_validator(mode="after")
    def validate_edition(self):
        if not self.edition_id and (self.isbn or self.publisher or self.languages):
            raise ValueError("An ISBN, publisher or language needs a specific edition.")
        if self.isbn:
            self.isbn = isbn13(self.isbn)
        return self


class Identity(BaseModel):
    book: BookMatch | None = None
    paper: PaperMatch | None = None
    music: MusicMatch | None = None
    musicbrainz: MusicKey = ""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    unit: Literal[
        "work", "edition", "version", "release", "album", "track", "series", "episode", "module"
    ] = "work"
    edition: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")
    isbn: str = Field(default="", max_length=32)
    openlibrary_work: str = Field(default="", pattern="^(OL[1-9][0-9]{0,17}W)?$")
    openlibrary_edition: str = Field(default="", pattern="^(OL[1-9][0-9]{0,17}M)?$")
    doi: str = Field(default="", max_length=512)
    sources: list[Source] = Field(default_factory=list, max_length=8)

    @field_validator("isbn")
    @classmethod
    def isbn_key(cls, value):
        return isbn13(value) if value else ""

    @field_validator("doi")
    @classmethod
    def normalize_doi(cls, value):
        return doi_key(value) if value else ""

    @model_validator(mode="after")
    def unique_sources(self):
        if len({s.url for s in self.sources}) != len(self.sources):
            raise ValueError("Use each source only once.")
        if sum(s.primary for s in self.sources) > 1:
            raise ValueError("Choose one primary link.")
        return self

    def stored(self):
        return self.model_dump_json(exclude_defaults=True)

    def qualifier(self):
        parts = self.model_dump(
            exclude={"sources", "book", "paper", "music"}, exclude_defaults=True
        )
        if self.edition:
            parts["edition"] = " ".join(
                unicodedata.normalize("NFC", self.edition).casefold().split()
            )
        return parts

    def keys(self):
        result = ["url:" + s.url for s in self.sources]
        for name in ("isbn", "doi", "openlibrary_edition", "musicbrainz"):
            if value := getattr(self, name):
                result.append(name + ":" + value)
        if self.openlibrary_work and not (
            self.edition or self.isbn or self.openlibrary_edition or self.unit != "work"
        ):
            result.append("openlibrary_work:" + self.openlibrary_work)
        return result

    def validate_for(self, media_type, url, screen):
        from library import imdb_title

        allowed = {
            "album": {"music"},
            "track": {"music"},
            "series": {"podcast", "tv_show"},
            "episode": {"tv_show", "podcast"},
            "module": {"course"},
        }
        if self.music:
            self.bind("musicbrainz", self.music.key)
        if self.musicbrainz and media_type != "music":
            raise ValueError("MusicBrainz identifiers require the music media type.")
        if self.paper:
            if media_type != "paper":
                raise ValueError("Crossref matches require the paper media type.")
            self.bind("doi", self.paper.doi)
        if self.book:
            if media_type != "book":
                raise ValueError("Open Library matches require the book media type.")
            self.bind("openlibrary_work", self.book.work_id)
            if self.book.edition_id:
                self.bind("openlibrary_edition", self.book.edition_id)
            if self.book.isbn:
                self.bind("isbn", self.book.isbn)
        if self.unit in allowed and media_type not in allowed[self.unit]:
            raise ValueError("Choose a unit that matches this media type.")
        if self.unit == "episode" and screen:
            raise ValueError("A series match belongs on the series, not a single episode.")
        if (
            self.isbn or self.openlibrary_edition or self.openlibrary_work
        ) and media_type != "book":
            raise ValueError("ISBN and Open Library identifiers require a book.")
        if self.doi and media_type != "paper":
            raise ValueError("A paper DOI requires the paper media type.")
        if url and any(s.url == url for s in self.sources):
            raise ValueError("The original source is already attached.")
        imdb = screen.imdb_id if screen else None
        for link in [url, *(s.url for s in self.sources)]:
            if not link:
                continue
            if title := imdb_title(link):
                if imdb and title != imdb:
                    raise ValueError("The IMDb IDs conflict. Review the work.")
                imdb = title
            parts = urlsplit(link)
            host = provider_host(parts)
            if media_type == "music" and (key := music_key(parts)):
                self.bind("musicbrainz", key)
            if media_type == "paper" and is_doi_link(link):
                self.bind("doi", doi_key("https://doi.org" + parts.path))
            if media_type == "book" and host == "openlibrary.org":
                if match := re.fullmatch(
                    r"/(books|works)/(OL[1-9][0-9]{0,17}[MW])(?:/.*)?", parts.path
                ):
                    self.bind(
                        "openlibrary_edition" if match[1] == "books" else "openlibrary_work",
                        match[2],
                    )
                if match := re.fullmatch(r"/isbn/([0-9Xx-]+)/?", parts.path):
                    self.bind("isbn", isbn13(match[1]))
        if self.musicbrainz:
            unit = UNITS[self.musicbrainz.split("/")[0]]
            if self.unit != unit and (self.music or self.unit != "work"):
                raise ValueError(f"Select the {unit} unit for this MusicBrainz identifier.")
        if self.book and not self.book.edition_id and (self.openlibrary_edition or self.isbn):
            raise ValueError("Select the matching edition for these identifiers.")
        if screen and imdb:
            screen.imdb_id = imdb

    def bind(self, field, value):
        if getattr(self, field) and getattr(self, field) != value:
            raise ValueError("Source identifiers conflict. Review the work.")
        setattr(self, field, value)

    def check_agent(self, previous=None):
        if previous is not None and previous.unit != self.unit:
            raise ValueError("Only the owner can change the work unit.")
        old = previous or Identity()
        if old.music:
            if not self.music:
                raise ValueError("Only the owner can remove the music match.")
            if [a.mbid for a in old.music.artists] != [a.mbid for a in self.music.artists]:
                raise ValueError("Only the owner can replace artist identifiers.")
            for field in ("recording_id", "release_id", "release_group_id"):
                if getattr(old.music, field) and getattr(old.music, field) != getattr(
                    self.music, field
                ):
                    raise ValueError("Only the owner can replace music identifiers.")
        if old.paper and not self.paper:
            raise ValueError("Only the owner can remove the Crossref match.")
        if self.paper and self.paper.abstract != (old.paper.abstract if old.paper else ""):
            raise ValueError("Only the owner can change an abstract.")
        if old.book and not self.book:
            raise ValueError("Only the owner can remove the book match.")
        if self.sources[: len(old.sources)] != old.sources or any(
            s.primary and s not in old.sources for s in self.sources
        ):
            raise ValueError("Only the owner can remove or choose a primary source.")
        if any(self.qualifier().get(k) != v for k, v in old.qualifier().items()):
            raise ValueError("Only the owner can replace work identifiers.")


def prepare(identity, media_type, url, screen):
    result = identity.model_copy(deep=True)
    result.validate_for(media_type, url, screen)
    return Identity.model_validate(result.model_dump())


def claims_json(raw, url):
    keys = Identity.model_validate_json(raw).keys()
    if url:
        keys.append("url:" + url)
    return json.dumps(keys)


def install(db):
    # Derived rows are regenerated on every insert, including recycle restores.
    db.execute("""CREATE TABLE work_claims(
        claim TEXT PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items ON DELETE CASCADE
    ) WITHOUT ROWID""")
    db.execute("CREATE INDEX claims_by_item ON work_claims(item_id)")
    for event in ("INSERT", "UPDATE OF identity,url"):
        db.execute(f"""CREATE TRIGGER claim_{event.split()[0]} AFTER {event} ON items
        BEGIN
            DELETE FROM work_claims WHERE item_id=NEW.id;
            INSERT INTO work_claims SELECT value,NEW.id FROM json_each(work_claims_json(NEW.identity,NEW.url));
        END""")


class AmbiguousMatch(ValueError):
    """These claims span multiple saved items and require owner review."""


def find(db, keys, exclude_id=0):
    if not keys:
        return None
    ids = db.execute(
        """SELECT DISTINCT item_id FROM work_claims
       WHERE claim IN (SELECT value FROM json_each(?)) AND item_id!=? LIMIT 2""",
        (json.dumps(keys), exclude_id),
    ).fetchall()
    if len(ids) > 1:
        raise AmbiguousMatch(
            "Sources or identifiers belong to different items. Review before merging."
        )
    return ids[0] if ids else None


def urls(identity, url):
    return (["url:" + url] if url else []) + identity.keys()


def url_owner(db, url):
    row = find(db, ["url:" + url])
    if row:
        return row
    if key := music_key(urlsplit(url)):
        return find(db, ["musicbrainz:" + key])
    host = provider_host(urlsplit(url))
    if host in ("doi.org", "dx.doi.org", "openlibrary.org"):
        media_type = "book" if "openlibrary" in host else "paper"
        return find(db, prepare(Identity(), media_type, url, None).keys())


def validate_duplicate(db, item_id, identity):
    saved = Identity.model_validate_json(
        db.execute("SELECT identity FROM items WHERE id=?", (item_id,)).fetchone()[0]
    )
    if any(saved.qualifier().get(k) != v for k, v in identity.qualifier().items()):
        raise ValueError(f"Review the different edition or identifiers on item #{item_id} first.")


def source_block(policy, identity):
    import catalog

    return catalog.source_exclusion(policy, [s.model_dump() for s in identity.sources])

"""Media classification is independent of the link used to access a work."""

import json
import unicodedata
from functools import cache
from typing import Annotated, Literal

from babel import Locale
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from work_identity import Identity, is_doi_link, is_music_link

MediaType = Literal[
    "video",
    "film",
    "documentary",
    "tv_show",
    "book",
    "paper",
    "article",
    "online_text",
    "music",
    "course",
    "podcast",
    "web",
    "other",
]
ReviewStatus = Literal["pending", "in_progress", "watched", "dismissed"]
MediaFilter = MediaType | Literal["reading"]
READING = ("book", "paper", "article", "online_text")


class WorkProgress(BaseModel):
    """A manual checkpoint on one saved reading item or course."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    unit: Literal["page", "lesson", "module", "percent"]
    position: int = Field(strict=True, ge=0, le=1_000_000)
    total: int | None = Field(default=None, strict=True, ge=1, le=1_000_000)
    edition: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")

    @model_validator(mode="after")
    def bounds(self):
        if self.unit == "percent":
            if self.total is not None or self.position > 100:
                raise ValueError("Enter a percentage from 0 to 100 without a separate total.")
        elif self.total is not None and self.position > self.total:
            raise ValueError("Progress cannot exceed the total.")
        return self

    def check_type(self, media_type):
        if media_type in READING and self.unit in ("page", "percent"):
            return
        if media_type == "course" and self.unit in ("lesson", "module", "percent"):
            return
        raise ValueError(
            "Choose pages or percent for reading, lessons, modules or percent for courses."
        )


class MediaFields(BaseModel):
    media_type: MediaType | None = None
    creator: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    release_year: int | None = Field(default=None, ge=1, le=9999)


@cache
def _language_codes():
    # Both providers supply English names. Keep the labels for display and search.
    codes = {
        name.casefold(): code.replace("_", "-").lower()
        for code, name in Locale("en").languages.items()
    }
    codes.update(
        {
            "mandarin chinese": "zh",
            "standard chinese": "zh",
            "modern standard arabic": "ar",
            "modern greek": "el",
        }
    )
    return codes


def screen_language_matches(labels, query):
    codes = _language_codes()

    def normalize(label):
        name = label.strip().casefold().removesuffix(" language")
        return codes.get(name, name.replace("_", "-")) + "-"

    prefix = normalize(query)
    return any(
        normalize(label).startswith(prefix) for label in (labels or "").split(",") if label.strip()
    )


POSTER_PATH = r"^/[a-zA-Z0-9_-]{1,100}\.jpg$"
TVMAZE_POSTER = r"^/uploads/images/medium_portrait/[0-9]{1,9}/[0-9]{1,12}\.jpg$"
COMMONS_FILE = r"(?i)^[^/\\:#?<>|{}\[\]\x00-\x1f]{1,220}\.(?:jpg|jpeg|png)$"
IMDB_ID = r"^tt[0-9]{7,12}$"
LOCALE = r"^[a-z]{2}(-[A-Z]{2})?$"
SeasonNumber = Annotated[int, Field(strict=True, ge=0, le=9999)]
EpisodeNumber = Annotated[int, Field(strict=True, ge=1, le=99999)]


class Season(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: SeasonNumber
    count: int = Field(strict=True, ge=0, le=99999)
    name: str = Field(default="", max_length=150)


class ScreenMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["Wikidata", "TVmaze", "TMDB"]
    tmdb_type: Literal["movie", "tv"] | None = None
    imdb_id: str | None = Field(default=None, pattern=IMDB_ID)
    wikidata_id: str | None = Field(default=None, pattern=r"^Q[1-9][0-9]{0,18}$")
    poster_path: str | None = Field(default=None, pattern=POSTER_PATH)
    tvmaze_poster: str | None = Field(default=None, pattern=TVMAZE_POSTER)
    commons_file: str | None = Field(default=None, pattern=COMMONS_FILE)
    locale: str | None = Field(default=None, pattern=LOCALE)
    original_title: str = Field(default="", max_length=250)
    cast: str = Field(default="", max_length=600)
    created_by: str = Field(default="", max_length=400)
    production_companies: str = Field(default="", max_length=600)
    seasons: list[Season] = Field(default_factory=list, max_length=500)
    source_id: str = Field(max_length=24)
    title: str = Field(min_length=1, max_length=250)
    year: int | None = Field(default=None, ge=1, le=9999)
    overview: str = Field(default="", max_length=4000)
    genres: str = Field(default="", max_length=400)
    language: str = Field(default="", max_length=1000)
    language_codes: list[
        Annotated[str, StringConstraints(to_lower=True, pattern=r"^[a-zA-Z]{2,3}$")]
    ] = Field(default_factory=list, max_length=10)
    country: str = Field(default="", max_length=200)
    director: str = Field(default="", max_length=400)
    network: str = Field(default="", max_length=200)
    series_status: str = Field(default="", max_length=100)
    runtime_minutes: int | None = Field(default=None, ge=1, le=100000)

    @model_validator(mode="after")
    def check_id(self):
        import re

        pattern = r"Q[1-9][0-9]*" if self.provider == "Wikidata" else r"[1-9][0-9]*"
        if not re.fullmatch(pattern, self.source_id):
            raise ValueError("Invalid provider ID.")
        if (self.provider == "TMDB") != bool(self.tmdb_type):
            raise ValueError("Specify the TMDB namespace only for TMDB matches.")
        if (self.tvmaze_poster and self.provider != "TVmaze") or (
            self.commons_file and self.provider != "Wikidata" and not self.wikidata_id
        ):
            raise ValueError("Cover does not match its provider.")
        if (self.poster_path or self.locale or self.wikidata_id) and self.provider != "TMDB":
            raise ValueError("Invalid TMDB fields.")
        if (self.seasons or self.created_by) and not self.is_tv:
            raise ValueError("Episode data and series creators require a TV show.")
        if len({s.number for s in self.seasons}) != len(self.seasons):
            raise ValueError("Duplicate season.")
        return self

    @property
    def is_tv(self):
        return self.provider == "TVmaze" or self.tmdb_type == "tv"

    @property
    def wikidata_key(self):
        return self.source_id if self.provider == "Wikidata" else self.wikidata_id

    @property
    def identity(self):
        return (self.provider, self.tmdb_type, self.source_id)


class ScreenDetails(ScreenMatch):
    watched_episodes: list[tuple[SeasonNumber, EpisodeNumber]] = Field(
        default_factory=list, max_length=20000
    )

    @model_validator(mode="after")
    def check_progress(self):
        if self.watched_episodes and not self.is_tv:
            raise ValueError("Episode progress requires a TV show.")
        if len(set(self.watched_episodes)) != len(self.watched_episodes):
            raise ValueError("Duplicate watched episode.")
        return self


class MatchedMedia(MediaFields):
    identity: Identity = Field(default_factory=Identity)
    screen: ScreenMatch | None = None

    @model_validator(mode="after")
    def check_screen(self):
        if self.screen:
            allowed = ("tv_show",) if self.screen.is_tv else ("film", "documentary")
            if self.media_type not in allowed:
                raise ValueError("Metadata provider does not match the media type.")
        return self


class OwnerMedia(MatchedMedia):
    screen: ScreenDetails | None = None


def classify(value, kind, url=None):
    if value:
        return value
    if kind == "work":
        raise ValueError("Choose a media type for an item without a link.")
    if kind == "page" and is_music_link(url):
        return "music"
    if kind == "page" and is_doi_link(url):
        return "paper"
    return "video" if kind == "video" else "web"


def work_key(
    media_type,
    title,
    creator,
    year,
    screen: ScreenMatch | None = None,
    identity: Identity | None = None,
):
    """Match complete bibliographic identities without merging unrelated URLs."""

    def fold(value):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())

    if not fold(title):
        raise ValueError("Enter a title for an item without a link.")
    if screen:
        if media_type in ("film", "documentary") and not fold(creator):
            creator = screen.director
        if media_type == "tv_show" and not fold(creator):
            creator = screen.created_by
        if year is None:
            year = screen.year
    parts = [media_type, fold(title), fold(creator), year]
    if identity and identity.qualifier():
        parts.append(identity.qualifier())
    return json.dumps(parts)

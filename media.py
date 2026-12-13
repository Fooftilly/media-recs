"""Media classification is independent of the link used to access a work."""

import json
import unicodedata
from functools import cache
from typing import Annotated, Literal

from babel import Locale
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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


class ScreenDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Literal["Wikidata", "TVmaze"]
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
        return self


class OwnerMedia(MediaFields):
    screen: ScreenDetails | None = None

    @model_validator(mode="after")
    def check_screen(self):
        if self.screen:
            allowed = ("tv_show",) if self.screen.provider == "TVmaze" else ("film", "documentary")
            if self.media_type not in allowed:
                raise ValueError("Metadata provider does not match the media type.")
        return self


def classify(value, kind):
    if value:
        return value
    if kind == "work":
        raise ValueError("Choose a media type for an item without a link.")
    return "video" if kind == "video" else "web"


def work_key(media_type, title, creator, year, screen: ScreenDetails | None = None):
    """Match complete bibliographic identities without merging unrelated URLs."""

    def fold(value):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())

    if not fold(title):
        raise ValueError("Enter a title for an item without a link.")
    if screen:
        if media_type in ("film", "documentary") and not fold(creator):
            creator = screen.director
        if year is None:
            year = screen.year
    return json.dumps([media_type, fold(title), fold(creator), year])

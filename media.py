"""Media classification is independent of the link used to access a work."""

import json
import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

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
MediaFilter = MediaType | Literal["reading"]
READING = ("book", "paper", "article", "online_text")


class MediaFields(BaseModel):
    media_type: MediaType | None = None
    creator: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    release_year: int | None = Field(default=None, ge=1, le=9999)


def classify(value, kind):
    if value:
        return value
    if kind == "work":
        raise ValueError("Choose a media type for an item without a link.")
    return "video" if kind == "video" else "web"


def work_key(media_type, title, creator, year):
    """Match complete bibliographic identities without merging unrelated URLs."""

    def fold(value):
        return " ".join(unicodedata.normalize("NFC", value).casefold().split())

    if not fold(title):
        raise ValueError("Enter a title for an item without a link.")
    return json.dumps([media_type, fold(title), fold(creator), year])

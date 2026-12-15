"""Owner-supplied preferences. Keep guidance separate from permanent rules."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from media import READING, MediaType

REASONS = {
    "What worked": [
        "Practical examples",
        "Clear explanation",
        "Technical depth",
        "Well researched",
        "Good pacing",
        "Interesting topic",
    ],
    "What missed": [
        "Too basic",
        "Too advanced",
        "Too theoretical",
        "Too long",
        "Repetitive",
        "Clickbait",
        "Wrong topic",
        "Dislike creator",
        "Poor presentation",
    ],
    "Other context": ["Already familiar", "Not right now"],
}
SCREEN = {
    "What worked": [
        "Strong story",
        "Compelling characters",
        "Strong acting",
        "Immersive atmosphere",
    ],
    "What missed": [
        "Weak story",
        "Unappealing characters",
        "Weak acting",
        "Poor pacing",
        "Off-putting atmosphere",
    ],
}
TEXT = {
    "What worked": [
        "Strong argument",
        "Clear writing",
        "Engaging prose",
        "In-depth analysis",
        "Strong evidence",
    ],
    "What missed": [
        "Weak argument",
        "Unclear explanation",
        "Poor writing",
        "Lacks depth",
        "Weak evidence",
    ],
}
LEARNING = {
    "What worked": ["Good teaching", "Clear prerequisites", "Right difficulty"],
    "What missed": ["Poor teaching", "Missing prerequisites", "Too few practical examples"],
}
MEDIA_REASONS = {
    **{kind: SCREEN for kind in ("film", "tv_show", "documentary")},
    **{kind: TEXT for kind in READING},
    "music": {
        "What worked": [
            "Strong composition",
            "Great performance",
            "Great vocals",
            "Right mood",
            "Strong production",
        ],
        "What missed": [
            "Weak composition",
            "Weak performance",
            "Weak vocals",
            "Wrong mood",
            "Poor production",
        ],
    },
    "course": LEARNING,
    "video": LEARNING,
}
CHOICES = {
    label
    for options in [REASONS, *MEDIA_REASONS.values()]
    for group in options.values()
    for label in group
}
NEGATIVE = {
    label for options in [REASONS, *MEDIA_REASONS.values()] for label in options["What missed"]
}


def validate_reasons(values):
    if not CHOICES.issuperset(values) or len(set(values)) != len(values):
        raise ValueError("Choose distinct feedback options from the list.")
    return values


Reasons = Annotated[list[str], Field(max_length=len(CHOICES)), AfterValidator(validate_reasons)]


Level = Literal["any", "beginner", "intermediate", "advanced"]
Discovery = Literal["balanced", "familiar", "explore"]


class Override(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    media_type: MediaType | None = None
    topic: str = Field(default="", max_length=60)
    level: Level | None = None
    discovery: Discovery | None = None
    languages: str = Field(default="", max_length=120)
    formats: str = Field(default="", max_length=300)
    avoid: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def validate_scope(self):
        from library import tag_name

        if self.topic:
            self.topic = tag_name(self.topic)
        if not self.topic and not self.media_type:
            raise ValueError("Choose a media type or topic for each override.")
        if not any((self.level, self.discovery, self.languages, self.formats, self.avoid)):
            raise ValueError("Set at least one preference for each override.")
        return self


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    interests: str = Field(default="", max_length=500)
    formats: str = Field(default="", max_length=300)
    avoid: str = Field(default="", max_length=300)
    languages: str = Field(default="", max_length=120)
    level: Level = "any"
    discovery: Discovery = "balanced"
    min_minutes: int | None = Field(default=None, ge=1, le=1440)
    max_minutes: int | None = Field(default=None, ge=1, le=1440)

    overrides: list[Override] = Field(default_factory=list, max_length=25)

    @model_validator(mode="after")
    def check_range(self):
        if len({(o.media_type, o.topic.casefold()) for o in self.overrides}) != len(self.overrides):
            raise ValueError("Use only one override per media type and topic combination.")

        if self.min_minutes and self.max_minutes and self.min_minutes > self.max_minutes:
            raise ValueError("Minimum duration cannot exceed maximum duration.")
        return self


def effective_profile(db, media_type, topics):
    """Layer media, then topic, then combined scopes. Later equal matches win by field."""
    from library import tag_name

    keys = {tag_name(t).casefold() for t in topics}
    profile = profile_state(db)["profile"]
    matches = []
    for rule in profile["overrides"]:
        if rule["media_type"] and rule["media_type"] != media_type:
            continue
        if rule["topic"] and rule["topic"].casefold() not in keys:
            continue
        matches.append(rule)
    matches.sort(key=lambda r: (bool(r["topic"]), bool(r["media_type"])))
    for rule in matches:
        profile.update({k: v for k, v in rule.items() if k not in ("topic", "media_type") and v})
    profile["overrides"] = matches
    return profile


class ProfileEdit(BaseModel):
    revision: int = Field(ge=0, strict=True)
    profile: Profile


def profile_state(db):
    revision, data = db.execute("SELECT revision, data FROM taste WHERE id=1").fetchone()
    return {"revision": revision, "profile": Profile.model_validate_json(data).model_dump()}


def write_profile(db, profile, revision=None):
    return db.execute(
        """UPDATE taste SET data=?, revision=revision+1
           WHERE id=1 AND (? IS NULL OR revision=?)""",
        (profile.model_dump_json(), revision, revision),
    ).rowcount

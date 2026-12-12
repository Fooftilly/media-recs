"""Owner-supplied preferences. Keep guidance separate from permanent rules."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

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
CHOICES = {label for group in REASONS.values() for label in group}


def validate_reasons(values):
    if not CHOICES.issuperset(values) or len(set(values)) != len(values):
        raise ValueError("Choose distinct feedback options from the list.")
    return values


Reasons = Annotated[list[str], Field(max_length=len(CHOICES)), AfterValidator(validate_reasons)]


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    interests: str = Field(default="", max_length=500)
    formats: str = Field(default="", max_length=300)
    avoid: str = Field(default="", max_length=300)
    languages: str = Field(default="", max_length=120)
    level: Literal["any", "beginner", "intermediate", "advanced"] = "any"
    discovery: Literal["balanced", "familiar", "explore"] = "balanced"
    min_minutes: int | None = Field(default=None, ge=1, le=1440)
    max_minutes: int | None = Field(default=None, ge=1, le=1440)

    @model_validator(mode="after")
    def check_range(self):
        if self.min_minutes and self.max_minutes and self.min_minutes > self.max_minutes:
            raise ValueError("Minimum duration cannot exceed maximum duration.")
        return self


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

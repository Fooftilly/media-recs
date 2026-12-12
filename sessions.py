"""One saved recommendation batch, with live outcomes from the linked picks."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SessionDetails(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    brief: str = Field(default="", max_length=300)
    mode: Literal[
        "for_you",
        "discover",
        "deep_dive",
        "fresh",
        "hidden_gems",
        "similar",
        "new_creators",
        "surprise",
        "continue_learning",
    ] = "for_you"
    signals: str = Field(default="", max_length=500)
    model: str = Field(default="", max_length=100)


class ArchivedSession(SessionDetails):
    id: int = Field(strict=True, gt=0)
    created: str

    @field_validator("created")
    @classmethod
    def timestamp(cls, value):
        if datetime.strptime(value, "%Y-%m-%d %H:%M:%S").isoformat(sep=" ") != value:
            raise ValueError("Invalid session timestamp.")
        return value


def save_batch(db, picks, details):
    """Only link newly inserted items. Caller owns the write transaction."""
    if not picks:
        return
    session_id = db.execute(
        """INSERT INTO recommendation_sessions(brief,mode,signals,model,created)
           VALUES(?,?,?,?,coalesce(?,CURRENT_TIMESTAMP))""",
        (
            details.brief,
            details.mode,
            details.signals,
            details.model,
            details.created if isinstance(details, ArchivedSession) else None,
        ),
    ).lastrowid
    db.executemany(
        "UPDATE items SET session_id=? WHERE id=?", [(session_id, pick) for pick in picks]
    )
    return session_id


def history(library, before=None, limit=20):
    """Use a keyset cursor and aggregate only the requested page."""
    with library.connect() as db:
        rows = [
            dict(r)
            for r in db.execute(
                """WITH recent AS (
               SELECT * FROM recommendation_sessions WHERE id <= ? ORDER BY id DESC LIMIT ?
               )
               SELECT recent.*, min(items.agent) AS agent, count(*) AS picks,
                 count(rating) AS rated, count(*) FILTER (WHERE rating='like') AS liked,
                 sum(status='watched') AS watched, sum(status='dismissed') AS dismissed
               FROM recent JOIN items ON items.session_id=recent.id
               GROUP BY recent.id ORDER BY recent.id DESC""",
                (before - 1 if before is not None else 2**63 - 1, limit + 1),
            )
        ]
    return {
        "sessions": rows[:limit],
        "next_before": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


class SessionImport:
    """Remap archive IDs after inserts. Known URLs never change batches on merge."""

    def __init__(self, entries):
        if not isinstance(entries, list):
            raise ValueError("Invalid session list.")
        self.headers = {}
        self.members = {}
        self.agents = {}
        self.sizes = {}
        for entry in entries:
            header = ArchivedSession.model_validate(entry)
            if header.id in self.headers:
                raise ValueError("Duplicate session.")
            self.headers[header.id] = header
            self.members[header.id] = []

    def validate(self, record, kind):
        key = record.session_id
        if key is None:
            return
        if key not in self.headers or kind != "video" or record.source != "agent":
            raise ValueError("Invalid recommendation session link.")
        self.sizes[key] = self.sizes.get(key, 0) + 1
        if self.sizes[key] > 25 or self.agents.setdefault(key, record.agent) != record.agent:
            raise ValueError("Invalid recommendation batch.")

    def save(self, db):
        for key, details in sorted(self.headers.items()):
            if key not in self.sizes:
                raise ValueError("Session without picks.")
            save_batch(db, self.members[key], details)

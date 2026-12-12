"""Local YouTube companion. A browser key can only add an unrated video."""

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

import access
from library import WATCH_PREFIX, Group

SAVE_PATH = "/companion/videos"


class Video(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    title: str = Field(default="", max_length=250)


def authenticate(library, header):
    with library.connect() as db:
        return access.companion_name(db, header)


def routes(app, library):
    @app.post("/companion/keys")
    def issue(body: Group):
        return access.issue(library, body.name, companion=True)

    @app.delete("/companion/keys/{key_id}")
    def revoke(key_id: int):
        access.revoke(library, key_id, companion=True)

    @app.post(SAVE_PATH)
    def save(request: Request, body: Video):
        # Check the key under the same write lock as the insert and audit record.
        header = request.headers.get("authorization", "")
        with library.transaction() as db:
            name = access.companion_name(db, header)
            if not name or name != access.identity.get():
                raise HTTPException(401, "Connect the YouTube companion in Library tools.")
            (row,) = library.insert(
                [(WATCH_PREFIX + body.video_id, body.title.strip(), "")],
                source="owner",
                skip_known=True,
            )
            access.record(db, "save_video", "added" if row["inserted"] else "existing")
            return {"inserted": row["inserted"]}

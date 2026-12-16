"""Explicit active-tab saves. No browsing history, remote lookups or owner edits."""

import io
import re
import zipfile
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

import access
import catalog
import media
import work_identity as works
from library import Group, normalize, screen_claims, screen_item, tag_name

PAGE_PATH = "/capture/page"
FILES = ("manifest.json", "popup.html", "popup.css", "popup.js")


def extension_origin(origin):
    return re.fullmatch(
        r"chrome-extension://[a-p]{32}|moz-extension://[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
        origin,
    )


def authenticate(library, header):
    with library.connect() as db:
        return access.companion_name(db, header, kind="capture")


class Page(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["preview", "save"]
    url: str = Field(min_length=1, max_length=2083)
    title: str = Field(min_length=1, max_length=250)
    media_type: media.MediaType
    tags: list[str] = Field(default_factory=list, max_length=25)
    status: media.ReviewStatus = "pending"
    separate_from: list[int] = Field(default_factory=list, max_length=3)


def tmdb_title(url):
    if url:
        parts = urlsplit(url)
        if works.provider_host(parts) == "themoviedb.org":
            match = re.fullmatch(r"/(tv|movie)/([1-9][0-9]{0,23})(?:-[^/]*)?/?", parts.path)
            if match:
                return "/".join(match.groups())


def known(db, url):
    owner = works.url_owner(db, url)
    if owner:
        return owner[0]
    claims = screen_claims(None, url)
    tmdb = tmdb_title(url)
    if tmdb:
        claims["provider"] = ("TMDB", *tmdb.split("/"))
    row = screen_item(db, claims)
    if row:
        return row[0]
    if tmdb:
        # A saved catalog page can lack structured metadata. Preserve its URL
        # while comparing only direct movie or series pages in the same namespace.
        db.create_function("tmdb_title", 1, tmdb_title, deterministic=True)
        row = db.execute(
            """SELECT id FROM items WHERE
            (url LIKE '%themoviedb.org/%' AND tmdb_title(url)=?)
            OR EXISTS(SELECT 1 FROM json_each(identity,'$.sources')
                WHERE tmdb_title(json_extract(value,'$.url'))=?) LIMIT 1""",
            (tmdb, tmdb),
        ).fetchone()
        if row:
            return row[0]


def apply(library, db, body):
    url, kind = normalize(body.url)
    if kind == "video" or catalog.site_matches(catalog.source_site(False, url), "youtube.com"):
        raise ValueError("Use the YouTube companion on YouTube.")
    tags = [tag_name(t) for t in body.tags]
    work = works.prepare(works.Identity(), body.media_type, url, None)
    if item := known(db, url):
        return dict(result="existing", id=item)
    # Titles can suggest an edition, never prove it. Recheck inside the save
    # transaction, including when an earlier response was lost.
    possible = [
        r[0]
        for r in db.execute(
            """SELECT id FROM items WHERE media_type=? AND
        fold(coalesce(nullif(trim(title),''),json_extract(corrections,'$.title'),
            json_extract(metadata,'$.title'),json_extract(screen,'$.title')))=fold(?)
        ORDER BY id LIMIT 3""",
            (body.media_type, body.title),
        )
    ]
    if possible and (body.action == "preview" or possible != body.separate_from):
        return dict(result="possible", matches=possible)
    if body.action == "preview":
        return dict(result="new")
    fields = media.OwnerMedia(media_type=body.media_type, identity=work)
    [row] = library.insert(
        [(url, body.title, "")], fields=fields, source="owner", tags=tags, skip_known=True
    )
    if row["inserted"] and body.status != "pending":
        db.execute("UPDATE items SET status=? WHERE id=?", (body.status, row["id"]))
    return dict(result="saved" if row["inserted"] else "existing", id=row["id"])


def routes(app, library, dist):
    @app.get("/assets/media-capture.zip")
    def package():
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in FILES:
                archive.write(dist / "assets" / "capture" / name, name)
        return Response(
            data.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="media-capture.zip"'},
        )

    @app.post("/capture/keys")
    def issue(body: Group):
        return access.issue(library, body.name, kind="capture")

    @app.delete("/capture/keys/{key_id}")
    def revoke(key_id: int):
        access.revoke(library, key_id, kind="capture")

    @app.post(PAGE_PATH)
    def page(request: Request, body: Page):
        header = request.headers.get("authorization", "")
        with library.transaction() as db:
            name = access.companion_name(db, header, kind="capture")
            if not name or name != access.identity.get():
                raise HTTPException(401, "Pair the browser again.")
            result = apply(library, db, body)
            access.record(db, "capture_" + body.action, result["result"])
            return result

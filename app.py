"""Local owner UI and optional, separately authenticated MCP listener."""

import os
import secrets
import sqlite3
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Literal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

import access
import management
import transfer
from access import MCP_PORT, OWNER_PORT, REMOTE_PORT
from agents import build_mcp
from library import Group, Library, tag_name
from manage import diagnostics
from metadata import worker

ROOT = Path(__file__).resolve().parent
VUE = ROOT / "node_modules/vue/dist/vue.global.prod.js"
Rating = Literal["like", "neutral", "dislike"]


class ImportLinks(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=200)
    rating: Rating
    group_id: int | None = None
    title: str = Field(default="", max_length=250)
    tags: list[str] = Field(default_factory=list, max_length=25)


class Comment(BaseModel):
    user_comment: str = Field(max_length=2000)


class Tags(BaseModel):
    tags: list[str] = Field(min_length=1, max_length=25)


class Feedback(BaseModel):
    rating: Rating | None


def protect(app, key, port, public_ui=False, library=None):
    if (not key and public_ui) or (key and not key.isascii()):
        raise ValueError("A non-empty ASCII key is required.")

    async def authorize(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
            return JSONResponse({"detail": "Invalid origin"}, 403)
        public = (
            public_ui
            and request.method == "GET"
            and (request.url.path in {"/", "/vue.js"} or request.url.path.startswith("/web/"))
        )
        header = request.headers.get("authorization", "")
        actor = None
        if not public:
            if key and secrets.compare_digest(header.encode(), f"Bearer {key}".encode()):
                actor = "local"
            elif library is not None:
                actor = access.authenticate(library, header)
            if not actor:
                return JSONResponse({"detail": "Check your access key."}, 401)
        token = access.identity.set(actor)
        try:
            response = await call_next(request)
        finally:
            access.identity.reset(token)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=authorize)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    return app


def owner_app(db, key):
    @asynccontextmanager
    async def lifespan(app):
        stop = Event()
        thread = Thread(target=worker, args=(db, stop), daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    app = FastAPI(openapi_url=None, lifespan=lifespan)

    management.routes(app, db)
    transfer.routes(app, db)

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(request, exc):
        return JSONResponse(
            {"detail": "Duplicate name, invalid value or missing group. No changes saved."}, 409
        )

    @app.exception_handler(subprocess.TimeoutExpired)
    async def timeout(request, exc):
        return JSONResponse({"detail": "The external lookup timed out. Try again later."}, 504)

    @app.get("/health")
    def health():
        return diagnostics(db)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, 400)

    @app.get("/")
    def index():
        return FileResponse(ROOT / "web/index.html")

    @app.get("/vue.js")
    def vue():
        return FileResponse(VUE, media_type="text/javascript")

    app.mount("/web", StaticFiles(directory=ROOT / "web"))

    @app.get("/library")
    def library():
        return {"groups": db.groups(), "items": db.items(full=False), **management.dashboard(db)}

    @app.post("/items")
    def add(body: ImportLinks):
        title = body.title.strip() if len(body.urls) == 1 else ""
        return db.insert(
            [(url, title, "") for url in body.urls],
            source="owner",
            rating=body.rating,
            group_id=body.group_id,
            tags=body.tags,
        )

    @app.post("/items/{item_id}/refresh", status_code=202)
    def refresh_metadata(item_id: int):
        db.owner_change(f"UPDATE items SET {management.QUEUE} WHERE id=?", (item_id,))

    @app.put("/items/{item_id}/comment")
    def set_comment(item_id: int, body: Comment):
        db.owner_change(
            "UPDATE items SET user_comment=? WHERE id=?", (body.user_comment.strip(), item_id)
        )

    @app.post("/items/{item_id}/tags")
    def add_tags(item_id: int, body: Tags):
        return db.add_tags(item_id, body.tags, source="owner")

    @app.delete("/items/{item_id}/tags")
    def remove_tag(item_id: int, tag: str):
        db.owner_change(
            "DELETE FROM item_tags WHERE item_id=? AND tag_key=?",
            (item_id, tag_name(tag).casefold()),
        )

    @app.patch("/items/{item_id}")
    def rate(item_id: int, body: Feedback):
        db.owner_change("UPDATE items SET rating=? WHERE id=?", (body.rating, item_id))

    @app.delete("/items/{item_id}")
    def remove(item_id: int):
        db.owner_change("DELETE FROM items WHERE id=?", (item_id,))

    @app.post("/groups")
    def create(body: Group):
        return db.create_group(body)

    @app.delete("/groups/{group_id}")
    def remove_group(group_id: int):
        db.owner_change("DELETE FROM topics WHERE id=?", (group_id,))

    @app.post("/groups/{group_id}/{item_id}")
    def attach(group_id: int, item_id: int):
        return db.attach(item_id, group_id)

    @app.delete("/groups/{group_id}/{item_id}")
    def detach(group_id: int, item_id: int):
        db.owner_change(
            "DELETE FROM memberships WHERE group_id=? AND item_id=?", (group_id, item_id)
        )

    return protect(app, key, OWNER_PORT, public_ui=True)


def agent_app(db, key=None):
    port = REMOTE_PORT if key is None else MCP_PORT
    return protect(build_mcp(db, port).streamable_http_app(), key, port, library=db)


if __name__ == "__main__":
    if sys.argv[1:] == ["remote"]:
        # This named-key-only listener is the sole target of the optional tunnel.
        uvicorn.run(agent_app(Library()), host="127.0.0.1", port=REMOTE_PORT, proxy_headers=False)
    elif sys.argv[1:] == ["mcp"]:
        key = os.getenv("YT_RECS_AGENT_KEY") or secrets.token_urlsafe(32)
        print("MCP bearer key:", key, flush=True)
        uvicorn.run(agent_app(Library(), key), host="127.0.0.1", port=MCP_PORT)
    elif len(sys.argv) == 1:
        if not VUE.is_file():
            sys.exit("Install Vue first with npm ci --ignore-scripts")
        key = secrets.token_urlsafe(32)
        print(f"Open http://127.0.0.1:{OWNER_PORT}\nOwner key:", key, flush=True)
        uvicorn.run(owner_app(Library(), key), host="127.0.0.1", port=OWNER_PORT)
    else:
        sys.exit("Usage: python app.py [mcp|remote]")

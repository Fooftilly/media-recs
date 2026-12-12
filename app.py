"""Local owner UI and optional, separately authenticated MCP listener."""
import os
import secrets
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

from agents import build_mcp
from metadata import worker
from library import Group, Library

OWNER_PORT = 8793
ROOT = Path(__file__).resolve().parent
VUE = ROOT / "node_modules/vue/dist/vue.global.prod.js"
Rating = Literal["like", "neutral", "dislike"]


class ImportLinks(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=200)
    rating: Rating
    group_id: int | None = None
    title: str = Field(default="", max_length=250)


class Feedback(BaseModel):
    rating: Rating | None


def protect(app, key, port, public_ui=False):
    if not key or not key.isascii():
        raise ValueError("A non-empty ASCII key is required.")

    async def authorize(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
            return JSONResponse({"detail": "Invalid origin"}, 403)
        public = public_ui and request.method == "GET" and (
            request.url.path in {"/", "/vue.js"} or request.url.path.startswith("/web/"))
        if not public and not secrets.compare_digest(
            request.headers.get("authorization", "").encode(), f"Bearer {key}".encode()
        ):
            return JSONResponse({"detail": "Check your access key."}, 401)
        response = await call_next(request)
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
            thread.join(timeout=1)

    app = FastAPI(openapi_url=None, lifespan=lifespan)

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
        return {"groups": db.groups(), "items": db.items()}

    @app.post("/items")
    def add(body: ImportLinks):
        title = body.title.strip() if len(body.urls) == 1 else ""
        return db.insert([(url, title, "") for url in body.urls], source="owner",
                         rating=body.rating, group_id=body.group_id)

    @app.post("/items/{item_id}/refresh", status_code=202)
    def refresh_metadata(item_id: int):
        db.owner_change("UPDATE items SET metadata_status='queued', next_refresh=-1 WHERE id=?",
                        (item_id,))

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
        db.owner_change("DELETE FROM memberships WHERE group_id=? AND item_id=?",
                        (group_id, item_id))

    return protect(app, key, OWNER_PORT, public_ui=True)


def agent_app(db, key):
    return protect(build_mcp(db).streamable_http_app(), key, 8792)


if __name__ == "__main__":
    if sys.argv[1:] == ["mcp"]:
        key = os.getenv("YT_RECS_AGENT_KEY") or secrets.token_urlsafe(32)
        print("MCP bearer key:", key, flush=True)
        uvicorn.run(agent_app(Library(), key), host="127.0.0.1", port=8792)
    elif len(sys.argv) == 1:
        if not VUE.is_file():
            sys.exit("Install Vue first with npm ci --ignore-scripts")
        key = secrets.token_urlsafe(32)
        print(f"Open http://127.0.0.1:{OWNER_PORT}\nOwner key:", key, flush=True)
        uvicorn.run(owner_app(Library(), key), host="127.0.0.1", port=OWNER_PORT)
    else:
        sys.exit("Usage: python app.py [mcp]")

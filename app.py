"""Local owner UI and optional, separately authenticated MCP listener."""

import os
import secrets
import sqlite3
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Thread

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

import access
import capture
import companion
import import_review
import management
import owner_backups
import owner_routes
import semantics
import transfer
from access import MCP_PORT, OWNER_PORT, REMOTE_PORT
from agents import build_mcp
from library import Library
from manage import diagnostics
from metadata import worker
from thumbnails import Thumbnails

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"


def protect(app, key, port, public_ui=False, library=None, pairing=None):
    if (not key and public_ui) or (key and not key.isascii()):
        raise ValueError("A non-empty ASCII key is required.")

    origins = {access.local_origin(port, host) for host in ("127.0.0.1", "localhost")}

    async def authorize(request: Request, call_next):
        if public_ui and pairing and request.method == "POST" and request.url.path == "/pair":
            return pairing.exchange(request, key)
        origin = request.headers.get("origin")
        browser_save = (
            public_ui
            and request.method == "POST"
            and request.url.path in (companion.SAVE_PATH, companion.ACTION_PATH)
        )
        page_capture = (
            public_ui and request.method == "POST" and request.url.path == capture.PAGE_PATH
        )
        if page_capture and origin is not None and not capture.extension_origin(origin):
            return JSONResponse({"detail": "Open the capture extension."}, 403)
        installer = (
            public_ui and request.method == "GET" and request.url.path == "/assets/yt-recs.user.js"
        )
        if (
            not installer
            and not browser_save
            and not page_capture
            and origin
            and origin not in origins
        ):
            return JSONResponse({"detail": "Invalid origin"}, 403)
        public = (
            public_ui
            and request.method == "GET"
            and (request.url.path == "/" or request.url.path.startswith("/assets/"))
        )
        header = request.headers.get("authorization", "")
        actor = browser = None
        if not public:
            if page_capture:
                actor = await run_in_threadpool(capture.authenticate, library, header)
            elif browser_save:
                actor = await run_in_threadpool(companion.authenticate, library, header)
            elif key and secrets.compare_digest(header.encode(), f"Bearer {key}".encode()):
                actor = "local"
            elif public_ui:
                try:
                    browser = await run_in_threadpool(access.remembered_browser, library, header)
                except sqlite3.OperationalError:
                    # A busy database must not look like a revoked key.
                    return JSONResponse({"detail": "Database unavailable. Try again."}, 503)
                actor = "local" if browser is not None else None
                if not actor and header.startswith(f"Bearer {access.BROWSER_TOKENS['owner']}."):
                    return JSONResponse(
                        {
                            "detail": "This browser is no longer remembered. "
                            "Sign in with the owner key again."
                        },
                        401,
                    )
            elif not public_ui and library is not None:
                actor = access.authenticate(library, header)
            if not actor:
                return JSONResponse({"detail": "Check your access key."}, 401)
        credential = access.credential.set(
            access.digest(header[7:]) if not public_ui and library and actor != "local" else None
        )
        token = access.identity.set(actor)
        remembered = access.owner_browser.set(browser)
        try:
            response = await call_next(request)
        finally:
            access.identity.reset(token)
            access.owner_browser.reset(remembered)
            access.credential.reset(credential)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=authorize)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    return app


def owner_app(db, key, *, pairing=None):
    thumbnails = Thumbnails(db)

    @asynccontextmanager
    async def lifespan(app):
        stop = Event()
        thread = Thread(target=worker, args=(db, stop), daemon=True)
        indexing = Thread(target=semantics.worker, args=(db, stop), daemon=True)
        thread.start()
        indexing.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            indexing.join()
            await thumbnails.client.aclose()

    app = FastAPI(openapi_url=None, lifespan=lifespan)

    owner_routes.routes(app, db, thumbnails)
    owner_backups.routes(app, db)
    companion.routes(app, db)
    capture.routes(app, db, DIST)
    transfer.routes(app, db)
    import_review.routes(app, db)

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

    @app.exception_handler(RequestValidationError)
    async def rejected(request, exc):
        # Pydantic labels messages that our own validators already wrote for the owner.
        errors = [
            {
                "type": e["type"],
                "loc": e["loc"],
                "msg": e["msg"].removeprefix("Value error, "),
            }
            for e in exc.errors()
        ]
        return JSONResponse({"detail": errors}, 422)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, 400)

    @app.get("/")
    def index():
        return FileResponse(DIST / "index.html")

    app.mount("/assets", StaticFiles(directory=DIST / "assets", check_dir=False))

    @app.exception_handler(management.StaleEdit)
    async def stale(request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(sqlite3.OperationalError)
    async def unavailable(request, exc):
        return JSONResponse({"detail": "Database unavailable. Refresh before retrying."}, 503)

    return protect(app, key, OWNER_PORT, public_ui=True, library=db, pairing=pairing)


def agent_app(db, key=None):
    port = REMOTE_PORT if key is None else MCP_PORT
    app = build_mcp(db).streamable_http_app(
        host="127.0.0.1", stateless_http=True, json_response=True
    )
    return protect(app, key, port, library=db)


if __name__ == "__main__":
    if sys.argv[1:] == ["remote"]:
        # This named-key-only listener is the sole target of the optional tunnel.
        uvicorn.run(agent_app(Library()), host="127.0.0.1", port=REMOTE_PORT, proxy_headers=False)
    elif sys.argv[1:] == ["mcp"]:
        key = os.getenv("YT_RECS_AGENT_KEY") or secrets.token_urlsafe(32)
        print("MCP bearer key:", key, flush=True)
        uvicorn.run(agent_app(Library(), key), host="127.0.0.1", port=MCP_PORT)
    elif sys.argv[1:] == ["desktop"]:
        from pairing import DesktopServer, Pairing

        if not sys.stdout.isatty():
            sys.exit("Start desktop pairing from an interactive terminal.")
        if not (DIST / "index.html").is_file():
            sys.exit("Run ./start.py --prepare first.")
        challenge = Pairing()
        server = DesktopServer(
            owner_app(Library(), secrets.token_urlsafe(32), pairing=challenge), challenge
        )
        server.run()
        if not server.started:
            sys.exit("Could not start desktop pairing.")
    elif len(sys.argv) == 1:
        if not (DIST / "index.html").is_file():
            sys.exit("Build the UI first with npm ci --ignore-scripts && npm run build")
        key = secrets.token_urlsafe(32)
        print(f"Open http://127.0.0.1:{OWNER_PORT}\nOwner key:", key, flush=True)
        uvicorn.run(owner_app(Library(), key), host="127.0.0.1", port=OWNER_PORT)
    else:
        sys.exit("Usage: python app.py [mcp|remote|desktop]")

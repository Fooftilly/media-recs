"""One terminal challenge per desktop owner process."""

import secrets
import time
from threading import Lock, Thread

import uvicorn
from fastapi.responses import JSONResponse

from access import OWNER_PORT
from desktop import open_browser

ORIGIN = "http://127.0.0.1" + (f":{OWNER_PORT}" if OWNER_PORT != 80 else "")
URL = ORIGIN + "/#/pair"


class Pairing:
    def __init__(self):
        self.lock = Lock()
        self.code = None
        self.remaining = 0
        self.expires = 0

    def issue(self):
        with self.lock:
            self.code = f"{secrets.randbelow(10**10):010d}"
            self.remaining = 5
            self.expires = time.monotonic() + 120
            return self.code

    def exchange(self, request, key):
        if (
            not request.client
            or request.client.host != "127.0.0.1"
            or request.headers.getlist("origin") != [ORIGIN]
            or request.headers.getlist("host") != [ORIGIN.removeprefix("http://")]
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        ):
            return JSONResponse({"detail": "Open the local address shown in the terminal."}, 403)
        header = request.headers.get("authorization", "")
        with self.lock:
            if self.code and time.monotonic() < self.expires:
                self.remaining -= 1
                if secrets.compare_digest(header.encode(), f"Bearer {self.code}".encode()):
                    self.code = None
                    return JSONResponse({"key": key}, headers={"Cache-Control": "no-store"})
                if self.remaining:
                    return JSONResponse(
                        {"detail": "Incorrect code. Check the desktop terminal."}, 401
                    )
            self.code = None
        return JSONResponse(
            {"detail": "Pairing ended. Stop media-recs with Ctrl+C and launch it again."}, 401
        )


class DesktopServer(uvicorn.Server):
    def __init__(self, app, pairing):
        super().__init__(
            uvicorn.Config(app, host="127.0.0.1", port=OWNER_PORT, proxy_headers=False)
        )
        self.pairing = pairing

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            print(
                f"Open {URL}\nOne-time code (2 minutes): {self.pairing.issue()}\nStop with Ctrl+C.",
                flush=True,
            )
            Thread(target=open_browser, args=(URL,), daemon=True).start()

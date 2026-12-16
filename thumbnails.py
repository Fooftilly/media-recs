"""Owner-only, bounded thumbnail requests to fixed provider image hosts."""

import asyncio
import hashlib
import json
import re
import time
from collections import OrderedDict
from urllib.parse import quote

import httpx

from media import ScreenMatch

MAX_CONCURRENT = 4
DEADLINE = 5.0
MAX_BYTES = 512 * 1024


class ThumbnailUnavailable(Exception):
    """A later attempt may succeed."""


def poster_url(screen):
    if screen.poster_path:
        return "https://image.tmdb.org/t/p/w342" + screen.poster_path
    if screen.tvmaze_poster:
        return "https://static.tvmaze.com" + screen.tvmaze_poster
    if screen.commons_file:
        name = screen.commons_file.replace(" ", "_")
        digest = hashlib.md5(name.encode(), usedforsecurity=False).hexdigest()
        file = quote(name, safe="")
        return f"https://upload.wikimedia.org/wikipedia/commons/thumb/{digest[0]}/{digest[:2]}/{file}/330px-{file}"


def eligible_image(library, item_id):
    with library.connect() as db:
        row = db.execute(
            """SELECT youtube_id,screen,json_extract(identity,'$.book.cover_id') FROM items WHERE id=?
               AND (SELECT automatic FROM settings WHERE id=1)""",
            (item_id,),
        ).fetchone()
    if row:
        if type(row[2]) is int and 0 < row[2] <= 2147483647:
            return f"https://covers.openlibrary.org/b/id/{row[2]}-M.jpg?default=false"
        if saved := json.loads(row["screen"]):
            saved.pop("watched_episodes", None)
            if url := poster_url(ScreenMatch.model_validate(saved)):
                return url
        if re.fullmatch(r"[a-zA-Z0-9_-]{11}", row[0] or ""):
            return f"https://i.ytimg.com/vi/{row[0]}/mqdefault.jpg"
    return None


class Thumbnails:
    def __init__(self, library):
        self.library = library
        self.covers = OrderedDict()
        self.slots = asyncio.Semaphore(MAX_CONCURRENT)
        self.client = httpx.AsyncClient(
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "media-recs/1.0 (https://github.com/Fooftilly/media-recs)",
            },
            follow_redirects=False,
            trust_env=False,
        )

    async def get(self, item_id):
        try:
            # Include the queue, DNS, headers and the entire streamed body in one budget.
            async with asyncio.timeout(DEADLINE), self.slots:
                # A pause while this request was queued must prevent external I/O.
                url = await asyncio.to_thread(eligible_image, self.library, item_id)
                if not url:
                    return None
                if not url.startswith("https://covers.openlibrary.org/"):
                    return await self._download(url)
                cached = self.covers.get(url)
                if cached and cached[0] > time.monotonic():
                    self.covers.move_to_end(url)
                    return cached[1]
                result = await self._download(url)
                self.covers[url] = (time.monotonic() + 600, result)
                if len(self.covers) > 32:
                    self.covers.popitem(last=False)
                return result
        except (TimeoutError, httpx.HTTPError, OSError) as exc:
            raise ThumbnailUnavailable from exc

    async def _download(self, url):
        async with self.client.stream("GET", url) as response:
            if response.status_code in (408, 429) or response.status_code >= 500:
                raise ThumbnailUnavailable
            if (
                response.status_code != 200
                or (
                    response.headers.get("content-type") != "image/jpeg"
                    and not (
                        url.startswith("https://upload.wikimedia.org/")
                        and response.headers.get("content-type") == "image/png"
                    )
                )
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                return None
            data = bytearray()
            async for chunk in response.aiter_raw():
                if len(data) + len(chunk) > MAX_BYTES:
                    return None
                data.extend(chunk)
            return (response.headers["content-type"], bytes(data)) if data else None

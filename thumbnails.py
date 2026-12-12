"""Owner-only, bounded thumbnail requests to the fixed YouTube image host."""

import asyncio
import re

import httpx

MAX_CONCURRENT = 4
DEADLINE = 5.0
MAX_BYTES = 512 * 1024


class ThumbnailUnavailable(Exception):
    """A later attempt may succeed."""


def eligible_video(library, item_id):
    with library.connect() as db:
        row = db.execute(
            """SELECT youtube_id FROM items WHERE id=? AND kind='video'
               AND (SELECT automatic FROM settings WHERE id=1)""",
            (item_id,),
        ).fetchone()
    if row and re.fullmatch(r"[a-zA-Z0-9_-]{11}", row[0]):
        return row[0]
    return None


class Thumbnails:
    def __init__(self, library):
        self.library = library
        self.slots = asyncio.Semaphore(MAX_CONCURRENT)
        self.client = httpx.AsyncClient(
            base_url="https://i.ytimg.com",
            headers={"Accept-Encoding": "identity"},
            follow_redirects=False,
            trust_env=False,
        )

    async def get(self, item_id):
        try:
            # Include the queue, DNS, headers and the entire streamed body in one budget.
            async with asyncio.timeout(DEADLINE), self.slots:
                # A pause while this request was queued must prevent external I/O.
                video = await asyncio.to_thread(eligible_video, self.library, item_id)
                if not video:
                    return None
                return await self._download(video)
        except (TimeoutError, httpx.HTTPError, OSError) as exc:
            raise ThumbnailUnavailable from exc

    async def _download(self, video):
        async with self.client.stream("GET", f"/vi/{video}/mqdefault.jpg") as response:
            if response.status_code in (408, 429) or response.status_code >= 500:
                raise ThumbnailUnavailable
            if (
                response.status_code != 200
                or response.headers.get("content-type") != "image/jpeg"
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                return None
            data = bytearray()
            async for chunk in response.aiter_raw():
                if len(data) + len(chunk) > MAX_BYTES:
                    return None
                data.extend(chunk)
            return bytes(data) or None

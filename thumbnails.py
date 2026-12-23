"""Owner-only, bounded thumbnail requests to provider image hosts and saved page previews."""

import asyncio
import hashlib
import json
import re
import socket
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from urllib.parse import quote, urljoin, urlsplit

import httpx

from library import normalize
from media import ScreenMatch
from metadata import check_port, check_public
from musicbrainz import UUID, MusicMatch

MAX_CONCURRENT = 4
MAX_PREVIEWS = 3
DEADLINE = 5.0
RETRY_SITE = 60
MAX_BYTES = 512 * 1024
# Never add SVG. Page previews come from arbitrary sites.
PREVIEW_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}


class ThumbnailUnavailable(Exception):
    """A later attempt may succeed."""


class PagePreview(str):
    """An address chosen by a saved page or an imported archive, not by this app."""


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


ARCHIVE_IMAGE = re.compile(
    rf"https?://(?:archive\.org/download/|s3\.us\.archive\.org/|"
    rf"(?:ia|dn)[0-9]+\.(?:us|ca)\.archive\.org/[0-9]+/items/)"
    rf"mbid-({UUID})/mbid-\1-[0-9]+-250\.jpg"
)


def music_cover(raw):
    record = MusicMatch.model_validate_json(raw)
    if record.entity == "recording":
        return None
    kind = "release-group" if record.entity == "release-group" else "release"
    return f"https://coverartarchive.org/{kind}/{record.release_id or record.mbid}/front-250"


def eligible_image(library, item_id):
    with library.connect() as db:
        row = db.execute(
            """SELECT youtube_id,screen,json_extract(identity,'$.book.cover_id'),
                      json_extract(identity,'$.music'),url,
                      json_extract(metadata,'$.thumbnail') FROM items WHERE id=?
               AND (SELECT automatic FROM settings WHERE id=1)""",
            (item_id,),
        ).fetchone()
    if row:
        if row[3] and (cover := music_cover(row[3])):
            return cover
        if type(row[2]) is int and 0 < row[2] <= 2147483647:
            return f"https://covers.openlibrary.org/b/id/{row[2]}-M.jpg?default=false"
        if saved := json.loads(row["screen"]):
            saved.pop("watched_episodes", None)
            if url := poster_url(ScreenMatch.model_validate(saved)):
                return url
        if re.fullmatch(r"[a-zA-Z0-9_-]{11}", row[0] or ""):
            return f"https://i.ytimg.com/vi/{row[0]}/mqdefault.jpg"
        if row[4] and isinstance(row[5], str):
            return PagePreview(row[5])
    return None


def provider_types(url):
    if url.startswith("https://upload.wikimedia.org/"):
        return {"image/jpeg", "image/png"}
    return {"image/jpeg"}


class Thumbnails:
    def __init__(self, library):
        self.library = library
        self.covers = OrderedDict()
        self.artwork = asyncio.Lock()
        self.artwork_pause = 0
        self.slots = asyncio.Semaphore(MAX_CONCURRENT)
        # Any site can host a preview. Keep dead ones from delaying the provider covers.
        self.previews = asyncio.Semaphore(MAX_PREVIEWS)
        self.unreachable = OrderedDict()
        # A name lookup cannot be cancelled, so it must not hold a thread that others need.
        self.lookups = ThreadPoolExecutor(16, "preview-dns")
        self.tls = httpx.create_ssl_context()
        self.client = httpx.AsyncClient(
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "media-recs/1.0 (https://github.com/Fooftilly/media-recs)",
            },
            follow_redirects=False,
            trust_env=False,
        )

    async def aclose(self):
        self.lookups.shutdown(wait=False, cancel_futures=True)
        await self.client.aclose()

    async def get(self, item_id):
        try:
            # Include the queue, DNS, headers and the entire streamed body in one budget.
            async with asyncio.timeout(DEADLINE):
                queued = await asyncio.to_thread(eligible_image, self.library, item_id)
                if not queued:
                    return None
                async with self.previews if isinstance(queued, PagePreview) else self.slots:
                    # A pause while this request was queued must prevent external I/O.
                    url = await asyncio.to_thread(eligible_image, self.library, item_id)
                    if not url:
                        return None
                    if type(url) is not type(queued):
                        raise ThumbnailUnavailable
                    return await self._fetch(item_id, url)
        except (TimeoutError, httpx.HTTPError, OSError) as exc:
            raise ThumbnailUnavailable from exc

    async def _fetch(self, item_id, url):
        if url.startswith("https://coverartarchive.org/"):
            async with self.artwork:
                if url != await asyncio.to_thread(eligible_image, self.library, item_id):
                    return None
                return await self._cover(url, item_id)
        if url.startswith("https://covers.openlibrary.org/"):
            return await self._cover(url)
        if isinstance(url, PagePreview):
            return await self._cover(url, item_id)
        return await self._download(url)

    async def _cover(self, url, item_id=None):
        cached = self.covers.get(url)
        if cached and cached[0] > time.monotonic():
            self.covers.move_to_end(url)
            return cached[1]
        if item_id is None:
            result = await self._download(url)
        elif isinstance(url, PagePreview):
            result = await self._reachable(item_id, url)
        else:
            if time.monotonic() < self.artwork_pause:
                raise ThumbnailUnavailable
            result = await self._artwork(item_id, url)
        self.covers[url] = (time.monotonic() + 600, result)
        if len(self.covers) > 32:
            self.covers.popitem(last=False)
        return result

    async def _artwork(self, item_id, original):
        # Only follow a documented small cover on Internet Archive image hosts.
        url = original
        release = original.split("/")[4] if "/release/" in original else None
        for _ in range(4):
            async with self.client.stream("GET", url) as response:
                if response.status_code in (429, 503):
                    self.artwork_pause = time.monotonic() + 60
                if not response.is_redirect:
                    return await self._image(response, provider_types(url))
                target = response.headers.get("location", "")
            match = ARCHIVE_IMAGE.fullmatch(target)
            if not match or (release and match[1] != release):
                return None
            release = match[1]
            if original != await asyncio.to_thread(eligible_image, self.library, item_id):
                raise ThumbnailUnavailable
            url = target.replace("http://", "https://", 1)
        return None

    async def _reachable(self, item_id, url):
        """Do not wait for the same dead site each time the owner opens a page."""
        site = "/".join(url.split("/")[:3])
        started = time.monotonic()
        if self.unreachable.get(site, 0) > started:
            raise ThumbnailUnavailable
        try:
            return await self._preview(item_id, url)
        except (httpx.TransportError, OSError, asyncio.CancelledError) as exc:
            # The deadline includes the queue. Only blame a site that had time to answer.
            if (
                not isinstance(exc, asyncio.CancelledError)
                or time.monotonic() - started > DEADLINE / 2
            ):
                self.unreachable[site] = time.monotonic() + RETRY_SITE
                self.unreachable.move_to_end(site)
                if len(self.unreachable) > 256:
                    self.unreachable.popitem(last=False)
            raise

    async def _preview(self, item_id, original):
        """Apply the page lookup checks to every hop and connect to the checked address."""
        url = str(original)
        # A client of its own keeps cookies and connections from outliving one image.
        async with httpx.AsyncClient(
            headers={"Accept-Encoding": "identity", "User-Agent": "media-recs/1"},
            follow_redirects=False,
            trust_env=False,
            verify=self.tls,
            limits=httpx.Limits(max_keepalive_connections=0),
        ) as client:
            for _ in range(4):
                try:
                    url, kind = normalize(url)
                    parts = urlsplit(url)
                    check_port(parts)
                    if kind != "page":
                        return None
                    addresses = await asyncio.get_running_loop().run_in_executor(
                        self.lookups,
                        partial(
                            socket.getaddrinfo,
                            parts.hostname,
                            443 if parts.scheme == "https" else 80,
                            type=socket.SOCK_STREAM,
                        ),
                    )
                    check_public(addresses)
                except ValueError:
                    return None
                # Pause or a changed item can arrive while DNS or a redirect is pending.
                if original != await asyncio.to_thread(eligible_image, self.library, item_id):
                    raise ThumbnailUnavailable
                async with self._open(client, parts, addresses) as response:
                    if not response.is_redirect:
                        return await self._image(response, PREVIEW_TYPES)
                    url = urljoin(url, response.headers.get("location", ""))
        return None

    @asynccontextmanager
    async def _open(self, client, parts, addresses):
        failed = None
        for address in dict.fromkeys(entry[4][0] for entry in addresses):
            try:
                # Pin the checked address. Keep the hostname for Host and the TLS certificate.
                response = await client.send(
                    client.build_request(
                        "GET",
                        httpx.URL(parts.geturl()).copy_with(host=address),
                        headers={"Host": parts.netloc},
                        extensions={"sni_hostname": parts.hostname},
                    ),
                    stream=True,
                )
            except httpx.ConnectError as exc:
                failed = exc
                continue
            try:
                yield response
            finally:
                await response.aclose()
            return
        raise failed or ThumbnailUnavailable

    async def _download(self, url):
        async with self.client.stream("GET", url) as response:
            return await self._image(response, provider_types(url))

    async def _image(self, response, types):
        if response.status_code in (408, 429) or response.status_code >= 500:
            raise ThumbnailUnavailable
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if (
            response.status_code != 200
            or kind not in types
            or response.headers.get("content-encoding", "identity") != "identity"
        ):
            return None
        data = bytearray()
        async for chunk in response.aiter_raw():
            if len(data) + len(chunk) > MAX_BYTES:
                return None
            data.extend(chunk)
        return (kind, bytes(data)) if data else None

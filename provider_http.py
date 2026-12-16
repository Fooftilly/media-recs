"""Common limits for interactive metadata lookups."""

import asyncio
import json
import re
import time
from collections import OrderedDict
from contextlib import asynccontextmanager

import httpx
from fastapi import HTTPException


async def read(client, url, **params):
    async with client.stream("GET", url, params=params) as response:
        if response.status_code in (401, 403) and response.request.url.host == "api.themoviedb.org":
            raise HTTPException(
                502,
                "TMDB rejected access. Check your token with ./start.py --configure-tmdb or choose another provider.",
            )
        if response.status_code == 429:
            raise HTTPException(429, "Metadata provider is busy. Try again later.")
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes(65536):
            body.extend(chunk)
            if len(body) > 6_000_000:
                raise ValueError("Oversized response")
    data = json.loads(body)
    if isinstance(data, dict) and "error" in data:
        raise ValueError("Provider error")
    return data


def year(value):
    match = re.match(r"^\+?([1-9][0-9]{3})-", value or "")
    return int(match[1]) if match else None


@asynccontextmanager
async def provider_client():
    try:
        async with (
            asyncio.timeout(15),
            httpx.AsyncClient(
                timeout=6,
                follow_redirects=False,
                trust_env=False,
                headers={"User-Agent": "media-recs/1.0 (https://github.com/Fooftilly/media-recs)"},
            ) as client,
        ):
            yield client
    except (
        TimeoutError,
        httpx.HTTPError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
    ) as exc:
        raise HTTPException(
            502, "Could not read the metadata provider. Try again or enter details manually."
        ) from exc


INTERVAL = 1.05


class CatalogClient:
    """One queue and bounded result cache per owner application."""

    def __init__(self, root):
        self.root = root
        self.lock = asyncio.Lock()
        self.next_request = 0
        self.cache = OrderedDict()

    async def get(self, client, path, **params):
        await asyncio.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + INTERVAL
        data = await read(client, self.root + path, **params)
        if not isinstance(data, dict):
            raise ValueError("Invalid catalog response.")
        return data

    async def lookup(self, body):
        key = (type(body), body.model_dump_json())
        async with provider_client() as client, self.lock:
            cached = self.cache.get(key)
            if cached and cached[0] > time.monotonic():
                self.cache.move_to_end(key)
                return cached[1]
            result = await self.fetch(client, body)
            self.cache[key] = (time.monotonic() + 600, result)
            if len(self.cache) > 32:
                self.cache.popitem(last=False)
            return result

import asyncio
from unittest.mock import patch

import httpx

import thumbnails
from tests.support import PICK, LibraryCase

PATH = "/items/1/thumbnail"


def jpeg(data=b"jpeg"):
    return httpx.Response(
        200, headers={"Content-Type": "image/jpeg"}, stream=httpx.ByteStream(data)
    )


class ThumbnailTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.call("recommend_videos", videos=[PICK])
        self.send = self.enterContext(patch("httpx.AsyncHTTPTransport.handle_async_request"))

    def test_idle_tab_thumbnail_checks_saved_setting(self):
        with self.db.connect() as db:
            db.execute("UPDATE items SET next_refresh=unixepoch()+3600,metadata_status='ready'")
        tab = self.owner.get("/library").json()
        self.assertTrue(tab["settings"]["automatic"])
        self.assertFalse(tab["due"] or tab["manual"] or tab["active"])
        self.assertEqual(
            self.owner.get(PATH, headers={"Authorization": "Bearer agent"}).status_code, 401
        )
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        self.assertEqual(self.owner.get(PATH).status_code, 204)
        self.send.assert_not_called()
        self.owner.patch("/settings", json={"automatic": True}).raise_for_status()
        self.send.return_value = jpeg()
        self.assertEqual(self.owner.get(PATH).content, b"jpeg")
        self.send.assert_awaited_once()
        request = self.send.await_args.args[0]
        self.assertEqual(request.method, "GET")
        self.assertEqual(str(request.url), "https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg")
        self.assertNotIn("Authorization", request.headers)

    def test_thumbnail_transient_failure_is_distinct_from_ineligible(self):
        for status in (429, 503):
            self.send.return_value = httpx.Response(status)
            self.assertEqual(self.owner.get(PATH).status_code, 503)
        self.send.return_value = httpx.Response(404)
        self.assertEqual(self.owner.get(PATH).status_code, 204)
        self.send.side_effect = TimeoutError
        self.assertEqual(self.owner.get(PATH).status_code, 503)
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        self.assertEqual(self.owner.get(PATH).status_code, 204)
        self.assertEqual(self.send.await_count, 4)

    def test_size_type_and_redirect_limits(self):
        self.send.return_value = jpeg(b"x" * thumbnails.MAX_BYTES)
        self.assertEqual(len(self.owner.get(PATH).content), thumbnails.MAX_BYTES)
        for response in [
            jpeg(b"x" * (thumbnails.MAX_BYTES + 1)),
            httpx.Response(200, headers={"Content-Type": "text/html"}),
            httpx.Response(302, headers={"Location": "https://example.org"}),
        ]:
            self.send.return_value = response
            self.assertEqual(self.owner.get(PATH).status_code, 204)
        self.assertEqual(self.send.await_count, 4)

    def test_deadline_cancels_slow_stream_and_releases_slot(self):
        class Trickle(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                for _ in range(100):
                    yield b"x"
                    await asyncio.sleep(0.01)

            async def aclose(self):
                self.closed = True

        stream = Trickle()
        self.send.return_value = httpx.Response(
            200, headers={"Content-Type": "image/jpeg"}, stream=stream
        )
        with patch("thumbnails.DEADLINE", 0.2):
            self.assertEqual(self.owner.get(PATH).status_code, 503)
        self.assertTrue(stream.closed)
        self.send.return_value = jpeg()
        self.assertEqual(self.owner.get(PATH).content, b"jpeg")

    def test_deadline_also_covers_wait_for_headers(self):
        async def stalled(request):
            await asyncio.sleep(1)
            return jpeg()

        self.send.side_effect = stalled
        with patch("thumbnails.DEADLINE", 0.2):
            self.assertEqual(self.owner.get(PATH).status_code, 503)

    def test_owner_can_rate_and_pause_while_thumbnails_are_blocked(self):
        async def exercise():
            full = asyncio.Event()
            release = asyncio.Event()
            active = 0

            async def blocked(request):
                nonlocal active
                active += 1
                if active == thumbnails.MAX_CONCURRENT:
                    full.set()
                await release.wait()
                return jpeg()

            self.send.side_effect = blocked
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.owner.app),
                base_url=str(self.owner.base_url),
                headers={"Authorization": "Bearer owner"},
            ) as client:
                requests = [asyncio.create_task(client.get(PATH)) for _ in range(48)]
                try:
                    async with asyncio.timeout(2):
                        await full.wait()
                        (await client.patch("/items/1", json={"rating": "like"})).raise_for_status()
                        (
                            await client.patch("/settings", json={"automatic": False})
                        ).raise_for_status()
                        self.assertEqual(self.db.items()[0]["rating"], "like")
                        self.assertEqual(active, thumbnails.MAX_CONCURRENT)
                finally:
                    release.set()
                    responses = await asyncio.gather(*requests)
                statuses = [r.status_code for r in responses]
                self.assertEqual(statuses.count(200), thumbnails.MAX_CONCURRENT)
                self.assertEqual(statuses.count(204), 48 - thumbnails.MAX_CONCURRENT)
                self.assertEqual(self.send.await_count, thumbnails.MAX_CONCURRENT)

        asyncio.run(exercise())

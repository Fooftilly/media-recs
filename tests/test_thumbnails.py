import asyncio
import json
import socket
import time
from unittest.mock import patch

import httpx

import thumbnails
from tests.support import PAGE, PICK, LibraryCase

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


class PagePreviewTests(LibraryCase):
    IMAGE = "https://images.example.org/cover.jpg"

    def setUp(self):
        super().setUp()
        self.owner.post("/items", json={"urls": [PAGE]}).raise_for_status()
        self.preview(self.IMAGE)
        self.send = self.enterContext(patch("httpx.AsyncHTTPTransport.handle_async_request"))
        self.send.return_value = jpeg()
        self.addresses = {}
        self.enterContext(patch("thumbnails.socket.getaddrinfo", side_effect=self.resolve))

    def preview(self, url):
        with self.db.connect() as db:
            db.execute("UPDATE items SET metadata=? WHERE id=1", (json.dumps({"thumbnail": url}),))

    def resolve(self, host, port, *args, **kwargs):
        found = self.addresses.get(host, ["93.184.215.14"])
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in found]

    def redirect(self, location):
        return httpx.Response(302, headers={"Location": location, "Set-Cookie": "id=1"})

    def test_preview_uses_the_checked_address_and_allowed_types(self):
        response = self.owner.get(PATH)
        self.assertEqual((response.status_code, response.content), (200, b"jpeg"))
        request = self.send.await_args.args[0]
        self.assertEqual(str(request.url), "https://93.184.215.14/cover.jpg")
        self.assertEqual(request.headers["Host"], "images.example.org")
        self.assertEqual(request.extensions["sni_hostname"], "images.example.org")
        for name in ("Authorization", "Referer", "Cookie"):
            self.assertNotIn(name, request.headers)
        # The same image is not requested again, unless requests were paused.
        self.assertEqual(self.owner.get(PATH).status_code, 200)
        self.send.assert_awaited_once()
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        self.assertEqual(self.owner.get(PATH).status_code, 204)
        self.owner.patch("/settings", json={"automatic": True}).raise_for_status()
        for number, (kind, status) in enumerate(
            {
                "image/webp": 200,
                "image/png; charset=binary": 200,
                "image/svg+xml": 204,
                "text/html": 204,
            }.items()
        ):
            self.preview(f"{self.IMAGE}?{number}")
            self.send.return_value = httpx.Response(
                200, headers={"Content-Type": kind}, stream=httpx.ByteStream(b"data")
            )
            response = self.owner.get(PATH)
            self.assertEqual(response.status_code, status, kind)
            if status == 200:
                self.assertEqual(response.headers["content-type"], kind.split(";")[0])
        self.preview(self.IMAGE + "?large")
        self.send.return_value = jpeg(b"x" * (thumbnails.MAX_BYTES + 1))
        self.assertEqual(self.owner.get(PATH).status_code, 204)

    def test_preview_refuses_local_and_unusual_addresses_after_redirects(self):
        self.addresses = {
            "local.example.org": ["127.0.0.1"],
            "mixed.example.org": ["93.184.215.14", "10.0.0.5"],
            "127.0.0.1": ["127.0.0.1"],
            "169.254.169.254": ["169.254.169.254"],
        }
        refused = (
            "https://local.example.org/a.jpg",
            "https://mixed.example.org/a.jpg",
            "http://127.0.0.1/a.jpg",
            "http://169.254.169.254/latest",
            "https://images.example.org:8443/a.jpg",
            "file:///etc/passwd",
        )
        for url in refused:
            self.preview(url)
            self.assertEqual(self.owner.get(PATH).status_code, 204, url)
        self.send.assert_not_called()
        for number, url in enumerate(refused):
            self.preview(f"{self.IMAGE}?{number}")
            self.send.reset_mock()
            self.send.side_effect = [self.redirect(url), jpeg()]
            self.assertEqual(self.owner.get(PATH).status_code, 204, url)
            self.send.assert_awaited_once()

    def test_preview_follows_three_redirects_and_a_working_address(self):
        self.addresses["images.example.org"] = ["93.184.215.14", "93.184.215.15"]
        self.send.side_effect = [
            httpx.ConnectError("down"),
            self.redirect("/moved.jpg"),
            httpx.ConnectError("down"),
            self.redirect("https://cdn.example.net/moved.jpg"),
            self.redirect("/final.jpg"),
            jpeg(),
        ]
        self.assertEqual(self.owner.get(PATH).content, b"jpeg")
        self.assertEqual(
            [str(call.args[0].url) for call in self.send.await_args_list],
            [
                "https://93.184.215.14/cover.jpg",
                "https://93.184.215.15/cover.jpg",
                "https://93.184.215.14/moved.jpg",
                "https://93.184.215.15/moved.jpg",
                "https://93.184.215.14/moved.jpg",
                "https://93.184.215.14/final.jpg",
            ],
        )
        self.preview(self.IMAGE + "?loop")
        self.send.reset_mock()
        self.send.side_effect = lambda request: self.redirect("/again")
        self.addresses.clear()
        self.assertEqual(self.owner.get(PATH).status_code, 204)
        self.assertEqual(self.send.await_count, 4)

    def test_pausing_stops_a_preview_between_redirects(self):
        def pause(request):
            self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
            return self.redirect("/moved.jpg")

        self.send.side_effect = pause
        self.assertEqual(self.owner.get(PATH).status_code, 503)
        self.send.assert_awaited_once()

    def test_dead_sites_do_not_delay_provider_covers(self):
        pages = [f"https://example.org/{number}" for number in range(6)]
        self.owner.post("/items", json={"urls": pages}).raise_for_status()
        self.call("recommend_videos", videos=[PICK])
        with self.db.connect() as db:
            db.execute(
                """UPDATE items SET metadata=json_object('thumbnail','https://dead'||id||'.example/a.jpg')
                WHERE youtube_id IS NULL"""
            )
            video = db.execute("SELECT id FROM items WHERE youtube_id IS NOT NULL").fetchone()[0]
            previews = [
                row[0] for row in db.execute("SELECT id FROM items WHERE youtube_id IS NULL")
            ]

        async def exercise():
            waiting = asyncio.Event()
            blocked = 0

            async def answer(request):
                nonlocal blocked
                if request.url.host == "i.ytimg.com":
                    return jpeg()
                blocked += 1
                if blocked == thumbnails.MAX_PREVIEWS:
                    waiting.set()
                await asyncio.Event().wait()

            self.send.side_effect = answer
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.owner.app),
                base_url=str(self.owner.base_url),
                headers={"Authorization": "Bearer owner"},
            ) as client:

                def image(item):
                    return client.get(f"/items/{item}/thumbnail")

                requests = [asyncio.create_task(image(item)) for item in previews]
                async with asyncio.timeout(2):
                    await waiting.wait()
                    self.assertEqual((await image(video)).status_code, 200)
                self.assertFalse(any(request.done() for request in requests))
                self.assertEqual(blocked, thumbnails.MAX_PREVIEWS)
                responses = await asyncio.gather(*requests)
                self.assertEqual({response.status_code for response in responses}, {503})

        with patch("thumbnails.DEADLINE", 1):
            asyncio.run(exercise())

    def test_a_site_that_does_not_answer_is_left_alone_for_a_minute(self):
        async def hang(request):
            await asyncio.Event().wait()

        for name, failure in {"refuses": httpx.ConnectError("down"), "hangs": hang}.items():
            site = f"https://{name}.example.org"
            self.preview(site + "/a.jpg")
            self.send.reset_mock()
            self.send.side_effect = failure
            with patch("thumbnails.DEADLINE", 0.2):
                self.assertEqual(self.owner.get(PATH).status_code, 503)
            self.send.assert_awaited_once()
            self.send.side_effect = lambda request: jpeg()
            # Other images of the site wait too, but other sites do not.
            self.preview(site + "/b.jpg")
            self.assertEqual(self.owner.get(PATH).status_code, 503)
            self.send.assert_awaited_once()
            self.preview(f"https://not-{name}.example.org/a.jpg")
            self.assertEqual(self.owner.get(PATH).status_code, 200)
            self.preview(site + "/a.jpg")
            with patch("thumbnails.time.monotonic", return_value=time.monotonic() + 61):
                self.assertEqual(self.owner.get(PATH).status_code, 200)

    def test_items_without_a_preview_keep_their_tile(self):
        for value in (None, "", 5, "not a link"):
            self.preview(value)
            self.assertEqual(self.owner.get(PATH).status_code, 204)
        self.send.assert_not_called()

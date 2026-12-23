from unittest.mock import patch

import httpx

import metadata
import open_library
from tests.support import PAGE, LibraryCase
from tests.test_thumbnails import jpeg

WORK = dict(
    provider="Open Library", work_id="OL10W", title="Networks", authors=["Jane East"], year=1998
)
BOOK = dict(
    WORK,
    edition_id="OL20M",
    isbn="0306406152",
    languages=["eng"],
    publisher="Paper Press",
    description="Routing diagrams",
    cover_id=42,
)
ENTRY = dict(
    key="/books/OL20M",
    title="Networks",
    works=[dict(key="/works/OL10W")],
    isbn_10=["0306406152"],
    publish_date="March 2002",
    publishers=["Paper Press"],
    languages=[dict(key="/languages/eng")],
    covers=[-1, 42],
)
DOC = dict(
    key="/works/OL10W",
    title="Networks",
    first_publish_year=1998,
    author_name=["Jane East"],
    editions=dict(docs=[dict(key="/books/OL20M")]),
)
PICK = dict(
    url=PAGE,
    title="Local label",
    reason="Network studies",
    media_type="book",
    identity=dict(book=BOOK),
)


class BookTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.send = self.enterContext(patch("httpx.AsyncHTTPTransport.handle_async_request"))
        self.enterContext(patch("provider_http.INTERVAL", 0))

    def search(self, **query):
        return self.owner.post("/books/search", json=query).raise_for_status().json()["matches"]

    def add(self, book=BOOK, **extra):
        return self.owner.post(
            "/items",
            json=dict(title="Custom", media_type="book", urls=[], identity=dict(book=book)) | extra,
        ).raise_for_status()

    def test_explicit_search_editions_and_cache(self):
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        self.add(None)
        self.send.assert_not_called()
        self.send.side_effect = [
            httpx.Response(
                200, json=dict(docs=[DOC, dict(DOC, key="OL11W", author_name=["Other"])])
            ),
            httpx.Response(
                200, json=dict(key="/works/OL10W", description={"value": "Overview"}, covers=[123])
            ),
            httpx.Response(
                200,
                json=dict(
                    size=12,
                    entries=[
                        ENTRY,
                        dict(
                            key="/books/OL21M",
                            title="Réseaux",
                            languages=[dict(key="/languages/fre")],
                        ),
                    ],
                ),
            ),
        ]
        result = self.search(title="Networks", author="East")
        self.assertEqual(result, self.search(title="Networks", author="East"))
        self.assertEqual([m["work_id"] for m in result], ["OL10W", "OL11W"])
        response = (
            self.owner.post("/books/editions", json=dict(work=result[0])).raise_for_status().json()
        )
        self.assertTrue(response["more"])
        self.assertEqual(response["work"]["cover_id"], 123)
        first, second = response["matches"]
        self.assertEqual(
            (first["description"], first["cover_id"], first["isbn"], first["year"]),
            ("Overview", 42, "9780306406157", 2002),
        )
        self.assertEqual(
            (second["languages"], second["cover_id"], second["isbn"]), (["fr"], None, "")
        )
        requests = [c.args[0] for c in self.send.await_args_list]
        self.assertEqual(
            [r.url.path for r in requests],
            ["/search.json", "/works/OL10W.json", "/works/OL10W/editions.json"],
        )
        self.assertTrue(
            all(
                r.url.host == "openlibrary.org" and "Authorization" not in r.headers
                for r in requests
            )
        )
        self.assertEqual(len(self.db.items()), 1)
        self.assertEqual(self.agent.post("/books/search", json=dict(title="x")).status_code, 404)

    def test_catalog_dates_keep_their_publication_year(self):
        for value, expected in {
            "c1985": 1985,
            "[c1985]": 1985,
            "c1985.": 1985,
            "p1999": 1999,
            "©1985": 1985,
            "cop. 1998": 1998,
            "March 1985": 1985,
            "1985-03-01": 1985,
            1985: 1985,
            "12345": None,
            "c12345": None,
            "0985": None,
            "undated": None,
            None: None,
        }.items():
            with self.subTest(value=value):
                self.assertEqual(open_library.year(value), expected)

    def test_isbn_lookup_verifies_edition_membership_and_identifier(self):
        self.send.side_effect = [
            httpx.Response(200, json=dict(docs=[DOC])),
            httpx.Response(200, json=ENTRY),
            httpx.Response(200, json=dict(docs=[DOC])),
            httpx.Response(200, json=ENTRY),
            httpx.Response(200, json=dict(key="/works/OL10W", description="Work description")),
        ]
        self.assertEqual(self.search(isbn="9780140328721"), [])
        [match] = self.search(isbn="0-306-40615-2")
        self.assertEqual(match["isbn"], "9780306406157")
        self.assertEqual(match["edition_id"], "OL20M")
        self.assertEqual(match["description"], "Work description")
        self.assertEqual(self.send.await_args_list[2].args[0].url.params["isbn"], "9780306406157")
        self.assertEqual(self.owner.post("/books/search", json=dict(isbn="bad")).status_code, 422)
        self.assertEqual(self.send.await_count, 5)

    def test_errors_and_no_results_leave_manual_save_available(self):
        self.send.side_effect = [
            httpx.Response(429),
            httpx.Response(302, headers={"Location": PAGE}),
            httpx.Response(200, json={"docs": None}),
            TimeoutError(),
            httpx.Response(200, json={"docs": []}),
        ]
        for status in (429, 502, 502, 502):
            self.assertEqual(
                self.owner.post("/books/search", json=dict(title="X")).status_code, status
            )
        self.assertEqual(self.search(title="X"), [])
        self.add(None)
        self.assertEqual(self.db.items()[0]["identity"], {})

    def test_edition_identity_feedback_archive_corrections_and_removal(self):
        self.add(rating="like", creator="My author", urls=[PAGE])
        self.add(WORK)
        self.add(dict(WORK, edition_id="OL21M", languages=["fr"]))
        conflict = dict(BOOK, edition_id="OL22M")
        self.assertEqual(
            self.owner.post(
                "/items",
                json=dict(
                    urls=[],
                    media_type="book",
                    title="Other",
                    rating="dislike",
                    identity=dict(book=conflict),
                ),
            ).status_code,
            400,
        )
        self.assertEqual(len(self.db.items()), 3)

        def saved():
            return self.db.items(url=PAGE)[0]

        item = saved()
        self.assertEqual(item["rating"], "like")
        self.assertEqual(item["identity"]["openlibrary_edition"], "OL20M")
        self.assertEqual(item["identity"]["isbn"], "9780306406157")
        self.assertEqual(item["work_credit"], "My author")
        self.owner.put(
            "/items/1/details",
            json=dict(
                edit_version=item["edit_version"],
                title="Customized",
                corrections=dict(description="Personal description"),
            ),
        ).raise_for_status()
        with patch(
            "metadata.fetch", return_value=dict(description="Page text", language="de")
        ) as fetch:
            self.assertTrue(metadata.process_one(self.db))
            fetch.assert_called_once()
        for fmt in ("json", "csv"):
            archive = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(text=archive, format=fmt, mode="restore")
            ).raise_for_status()
            self.assertEqual(saved()["identity"], item["identity"])
            self.assertEqual(saved()["metadata"]["description"], "Personal description")
        self.assertEqual(self.owner.get("/page", params=dict(language="en")).json()["total"], 1)
        self.assertEqual(self.owner.get("/page", params=dict(language="de")).json()["total"], 0)
        row = saved()
        identity = row["identity"]
        identity.pop("book")
        self.owner.put(
            f"/items/{row['id']}/details",
            json=dict(
                edit_version=row["edit_version"],
                title=row["title"],
                corrections=row["corrections"],
                identity=identity,
            ),
        ).raise_for_status()
        self.assertEqual(saved()["identity"], identity)
        self.assertEqual(
            (
                saved()["rating"],
                saved()["title"],
                saved()["creator"],
                saved()["metadata"]["description"],
            ),
            ("like", "Customized", "My author", "Personal description"),
        )

    def test_agent_contract_preview_commit_and_edit(self):
        other = dict(PICK, url="https://openlibrary.org/books/OL20M")
        self.assertEqual(
            [
                v["status"]
                for v in self.call("check_media_candidates", items=[PICK, other])["result"]
            ],
            ["eligible", "repeated"],
        )
        self.assertEqual(
            [v["inserted"] for v in self.call("recommend_media", items=[PICK, other])["result"]],
            [True, False],
        )
        item = self.call("get_item", item_id=1)
        self.assertEqual(item["work_credit"], "Jane East")
        self.assertIsNone(item["rating"])
        self.assertEqual(
            self.call("search_library", query="diagrams")["result"][0]["identity"]["book"][
                "edition_id"
            ],
            "OL20M",
        )
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        item = self.call("get_item", item_id=1)
        self.assertEqual(
            self.call("get_recommendation_context", source_media="book")["examples"][0]["identity"][
                "book"
            ]["cover_id"],
            42,
        )
        identity = item["identity"]
        identity["book"]["description"] = "New description"
        self.call(
            "edit_media",
            item_id=1,
            edit_version=item["edit_version"],
            changes=dict(identity=identity),
        )
        self.assertEqual(self.db.items()[0]["identity"]["book"]["description"], "New description")
        for bad in [
            dict(PICK, media_type="film"),
            dict(PICK, identity=dict(book=BOOK, isbn="9780140328721")),
            dict(PICK, identity=dict(book=dict(BOOK, cover_id="url"))),
            dict(PICK, identity=dict(book=dict(BOOK, rating="like"))),
        ]:
            for op in ["recommend_media", "check_media_candidates"]:
                self.assertTrue(
                    self.rpc("tools/call", name=op, arguments=dict(items=[bad]))["isError"]
                )
        self.send.assert_not_called()

    def test_cover_pause_cache_and_safe_fetch(self):
        self.add()
        self.add(WORK)
        url = "/items/1/thumbnail"
        self.assertEqual(self.owner.get("/items/2/thumbnail").status_code, 204)
        self.owner.patch("/settings", json=dict(automatic=False)).raise_for_status()
        self.assertEqual(self.owner.get(url).status_code, 204)
        self.send.assert_not_called()
        self.owner.patch("/settings", json=dict(automatic=True)).raise_for_status()
        self.send.side_effect = [jpeg()]
        self.assertEqual(self.owner.get(url).content, b"jpeg")
        self.assertEqual(self.owner.get(url).content, b"jpeg")
        self.send.assert_awaited_once()
        self.assertEqual(
            str(self.send.await_args.args[0].url),
            "https://covers.openlibrary.org/b/id/42-M.jpg?default=false",
        )
        self.owner.patch("/settings", json=dict(automatic=False)).raise_for_status()
        self.assertEqual(self.owner.get(url).status_code, 204)
        with patch("metadata.public_connection") as fetch, self.assertRaises(metadata.Unavailable):
            metadata.page_metadata("https://openlibrary.org/books/OL20M")
        fetch.assert_not_called()

    def test_untrusted_catalog_ids_and_mismatched_editions_are_not_used(self):
        bad = dict(DOC, key="https://example.org/works/OL10W")
        self.send.side_effect = [
            httpx.Response(200, json=dict(docs=[bad, DOC])),
            httpx.Response(200, json=dict(ENTRY, works=[dict(key="/works/OL11W")])),
        ]
        self.assertEqual(self.search(isbn="0306406152"), [])
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual(
            self.owner.post(
                "/books/editions", json={"work": dict(WORK, work_id="../books")}
            ).status_code,
            422,
        )
        self.assertEqual(self.send.await_count, 2)

    def test_cache_and_throttle_are_shared_between_queries(self):
        self.send.side_effect = lambda request: httpx.Response(200, json=dict(docs=[DOC]))
        with (
            patch("provider_http.INTERVAL", 1.05),
            patch("provider_http.time") as clock,
            patch("provider_http.asyncio.sleep") as sleep,
        ):
            clock.monotonic.return_value = 20
            self.search(title="One")
            self.search(title="One")
            self.search(author="Two")
            self.assertEqual(self.send.await_count, 2)
            self.assertAlmostEqual(sleep.await_args.args[0], 1.05)
            clock.monotonic.return_value = 621
            self.search(title="One")
            self.assertEqual(self.send.await_count, 3)

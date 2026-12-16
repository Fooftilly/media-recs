from unittest.mock import patch

import httpx

import metadata
from tests.support import PAGE, LibraryCase

DOI = "10.1234/lab.42"
LINK = "https://dx.doi.org/10.1234/LAB.42?ref=ignored"
PUBLISHER = "https://press.example.org/article"
PDF = "https://example.org/lab.pdf"
PATH = "/papers/search"
ROW = {
    "DOI": "10.1234/Lab.42",
    "title": ["A <i>local</i> network"],
    "author": [{"given": "Jo", "family": "East"}, {"name": "Lab"}],
    "container-title": ["Network Journal"],
    "publisher": "Press",
    "type": "journal-article",
    "language": "EN",
    "published": {"date-parts": [[2022, 2]]},
    "issued": {"date-parts": [[2021]]},
    "resource": {"primary": {"URL": PUBLISHER}},
    "link": [{"URL": PDF}],
    "abstract": "<jats:p>Data &amp; experiments.</jats:p><jats:p>Second paragraph.</jats:p>",
}
PAPER = dict(
    provider="Crossref",
    doi=DOI,
    title="A local network",
    authors=["Jo East", "Lab"],
    published="2022-02",
    language="en",
    publication="Network Journal",
    article_type="journal-article",
)
PICK = dict(url=PAGE, title="Paper", reason="Topic", media_type="paper", identity=dict(paper=PAPER))


def reply(message):
    return httpx.Response(200, json={"status": "ok", "message": message})


class CrossrefTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.send = self.enterContext(patch("httpx.AsyncHTTPTransport.handle_async_request"))
        self.enterContext(patch("provider_http.INTERVAL", 0))

    def search(self, **query):
        return self.owner.post(PATH, json=query).raise_for_status().json()

    def test_explicit_doi_normalization_paused_access_and_abstract_consent(self):
        self.owner.patch("/settings", json=dict(automatic=False)).raise_for_status()
        self.send.side_effect = [reply(ROW), reply(ROW)]
        [result] = self.search(doi=LINK)
        self.assertEqual(self.search(doi="doi: 10.1234/LAB.42"), [result])
        self.assertEqual(self.search(doi="https://www.doi.org/10.1234%2Flab.42"), [result])
        self.assertEqual(result["paper"], dict(PAPER, year=2022, publisher="Press", abstract=""))
        self.assertEqual(result["source"], dict(url=PUBLISHER, role="publisher", primary=False))
        [allowed] = self.search(doi=DOI, abstract_permitted=True)
        self.assertEqual(allowed["paper"]["abstract"], "Data & experiments. Second paragraph.")
        self.assertEqual(self.search(doi=DOI), [result])
        self.assertEqual(self.send.await_count, 2)
        for call in self.send.await_args_list:
            req = call.args[0]
            self.assertEqual(str(req.url), "https://api.crossref.org/works/" + DOI)
            self.assertNotIn("Authorization", req.headers)
        self.assertEqual(self.db.items(), [])
        self.assertEqual(self.agent.post(PATH, json=dict(doi=DOI)).status_code, 404)

    def test_distinct_results_and_untrusted_fields(self):
        preprint = dict(
            ROW,
            DOI="10.1234/pre",
            type="posted-content",
            resource={"primary": {"URL": "file:///tmp/example"}},
            published=None,
        )
        self.send.side_effect = [
            reply({"items": [ROW, preprint, {}, dict(ROW, DOI="n/a")]}),
            reply(preprint),
            reply(dict(ROW, abstract=None)),
        ]
        results = self.search(title="Networks", author="East")
        self.assertEqual([r["paper"]["doi"] for r in results], [DOI, "10.1234/pre"])
        self.assertEqual(results[1]["paper"]["published"], "2021")
        self.assertIsNone(results[1]["source"])
        req = self.send.await_args.args[0]
        self.assertEqual(req.url.path, "/works")
        self.assertEqual(
            dict(req.url.params),
            {"rows": "8", "query.bibliographic": "Networks", "query.author": "East"},
        )
        self.assertEqual(self.search(doi=DOI), [])
        self.assertEqual(self.search(doi=DOI, abstract_permitted=True)[0]["paper"]["abstract"], "")

    def test_bad_queries_404_corrupt_responses_backoff_manual_fallback(self):
        for value in (
            "10.123/no",
            "10.1234/",
            "10.1234/bad line",
            "https://doi.org/10.1234/%zz",
            "https://example.org/10.1234/id",
            "10.1234/..",
            "10.1234/first/../second",
        ):
            self.assertEqual(self.owner.post(PATH, json=dict(doi=value)).status_code, 422)
        for query in ({}, dict(doi=DOI, title="Title"), dict(author="Me", abstract_permitted=True)):
            self.assertEqual(self.owner.post(PATH, json=query).status_code, 422)
        self.send.assert_not_called()
        self.send.side_effect = [
            httpx.Response(404),
            httpx.Response(302, headers={"Location": PDF}),
            httpx.Response(200, json=[]),
            TimeoutError(),
            httpx.Response(429),
        ]
        self.assertEqual(self.search(doi="10.1234/noncrossref"), [])
        for n, status in enumerate([502, 502, 502, 429, 429]):
            self.assertEqual(self.owner.post(PATH, json=dict(title=str(n))).status_code, status)
        self.owner.post(
            "/items", json=dict(urls=[], title="Offline", media_type="paper")
        ).raise_for_status()
        self.assertEqual(self.db.items()[0]["identity"], {})
        self.assertEqual(self.send.await_count, 5)

    def test_auto_classification_manual_queue_and_pasted_aliases(self):
        self.owner.post("/items", json=dict(urls=[LINK])).raise_for_status()
        [row] = self.db.items()
        self.assertEqual(
            (row["media_type"], row["identity"], row["metadata_status"]),
            ("paper", dict(doi=DOI), "manual"),
        )
        with patch("metadata.fetch") as fetch:
            self.assertFalse(metadata.process_one(self.db))
            fetch.assert_not_called()
            self.owner.post("/items/1/refresh").raise_for_status()
            fetch.return_value = dict(title="Publisher page")
            self.assertTrue(metadata.process_one(self.db))
            fetch.assert_called_once()
        self.assertEqual(self.db.items()[0]["identity"], dict(doi=DOI))
        review = (
            self.owner.post(
                "/import/review",
                json=dict(
                    format="links", text="https://doi.org/" + DOI + "\nhttps://doi.org/10.1234/pre"
                ),
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(review["counts"], dict(known=1, new=1))
        self.assertEqual(review["rows"][1]["fields"]["media_type"], "paper")
        self.send.assert_not_called()

    def test_owner_feedback_source_refresh_filters_restore_and_detach(self):
        identity = dict(
            paper=dict(PAPER, abstract="Routing studies"),
            sources=[dict(url=PUBLISHER, role="publisher"), dict(url=PDF, role="full_text")],
        )
        self.owner.post(
            "/items",
            json=dict(
                urls=[PAGE], media_type="paper", title="My title", rating="like", identity=identity
            ),
        ).raise_for_status()
        self.owner.put("/items/1/comment", json=dict(user_comment="Keep")).raise_for_status()
        self.owner.put(
            "/items/1/details",
            json=dict(
                title="My title",
                creator="Local author",
                edit_version=self.db.items()[0]["edit_version"],
                corrections={"description": "My summary"},
            ),
        ).raise_for_status()
        with patch(
            "metadata.fetch",
            return_value=dict(published="2010-01-01", language="de", description="Page summary"),
        ):
            self.assertTrue(metadata.process_one(self.db))
        for fmt in ["csv", "json"]:
            body = dict(format=fmt, mode="restore", text=self.owner.get("/export/" + fmt).text)
            self.owner.post("/import", json=body).raise_for_status()
            [saved] = self.db.items()
            self.assertEqual(
                saved["identity"]["paper"], dict(PAPER, year=2022, abstract="Routing studies")
            )
            self.assertEqual(saved["identity"]["sources"], identity["sources"])
            self.assertEqual(saved["metadata"]["description"], "My summary")
            self.assertEqual(
                (saved["title"], saved["work_credit"], saved["user_comment"], saved["rating"]),
                ("My title", "Local author", "Keep", "like"),
            )

        def count(**args):
            return (
                self.owner.get(
                    "/page", params=dict(date_field="published", sort="Published", **args)
                )
                .raise_for_status()
                .json()["total"]
            )

        self.assertEqual(
            count(language="en", since="2022-02-22", until="2022-02-25", query="Network Journal"), 1
        )
        self.assertEqual(count(until="2022-01-31"), 0)
        self.assertEqual(count(since="2022-03-01"), 0)
        self.assertEqual(count(language="de"), 0)
        self.assertEqual(self.call("lookup", url=LINK)["result"][0]["id"], saved["id"])
        identity = saved["identity"]
        identity.pop("paper")
        self.owner.put(
            f"/items/{saved['id']}/details",
            json=dict(
                title=saved["title"],
                edit_version=saved["edit_version"],
                identity=identity,
                corrections=saved["corrections"],
            ),
        ).raise_for_status()
        self.assertEqual(self.db.items()[0]["identity"], identity)
        self.assertEqual(self.db.items()[0]["rating"], "like")
        self.send.assert_not_called()

    def test_agent_preview_commit_versions_and_edits(self):
        preprint = dict(
            PICK,
            url="https://example.org/pre",
            identity=dict(paper=dict(PAPER, doi="10.1234/pre", article_type="posted-content")),
        )
        batch = [PICK, dict(PICK, url=LINK), preprint]
        self.assertEqual(
            [r["status"] for r in self.call("check_media_candidates", items=batch)["result"]],
            ["eligible", "repeated", "eligible"],
        )
        self.assertEqual(
            [r["inserted"] for r in self.call("recommend_media", items=batch)["result"]],
            [True, False, True],
        )
        self.owner.patch("/items/1", json=dict(rating="neutral")).raise_for_status()
        row = self.call("get_item", item_id=1)
        self.assertEqual(row["work_credit"], "Jo East")
        self.assertEqual(
            self.call("get_recommendation_context", source_media="paper")["examples"][0][
                "identity"
            ]["paper"]["doi"],
            DOI,
        )
        identity = row["identity"]
        identity["paper"]["publication"] = "Revised journal"
        self.call(
            "edit_media",
            item_id=1,
            edit_version=row["edit_version"],
            changes=dict(identity=identity),
        )
        item = self.call("get_item", item_id=1)
        self.assertEqual(item["identity"]["paper"]["publication"], "Revised journal")
        for bad in (
            dict(paper=dict(PAPER, published="2023-02-29")),
            dict(paper=PAPER, doi="10.1234/wrong"),
            dict(paper=dict(PAPER, abstract="Unapproved")),
            dict(paper=dict(PAPER, doi="bad")),
            dict(paper=dict(PAPER, rating="like")),
        ):
            for op in ("recommend_media", "check_media_candidates"):
                self.assertTrue(
                    self.rpc(
                        "tools/call", name=op, arguments=dict(items=[dict(PICK, identity=bad)])
                    )["isError"]
                )
            self.assertTrue(
                self.rpc(
                    "tools/call",
                    name="edit_media",
                    arguments=dict(
                        item_id=1, edit_version=item["edit_version"], changes=dict(identity=bad)
                    ),
                )["isError"]
            )
        self.assertEqual(self.call("get_item", item_id=1), item)
        self.assertEqual(item["rating"], "neutral")
        self.send.assert_not_called()

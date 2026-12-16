import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import manage
from library import Library, MediaRecommendation
from tests.support import PAGE, VIDEO, WATCH, LibraryCase

ALT = "https://press.example.org/novel"
BOOK = dict(title="Collected essays", media_type="book", creator="T. East")
ID = dict(
    isbn="0-306-40615-2",
    openlibrary_work="OL10W",
    openlibrary_edition="OL19M",
    sources=[dict(role="publisher", url=ALT, primary=True)],
)
PICK = dict(BOOK, url=PAGE, reason="On topic")


class WorkTests(LibraryCase):
    def add(self, **change):
        return (
            self.owner.post("/items", json=dict(BOOK, urls=[]) | change)
            .raise_for_status()
            .json()[0]["id"]
        )

    def item(self, item=1):
        return self.call("get_item", item_id=item)

    def review(self, other=2):
        return self.owner.get(f"/items/1/merge/{other}").raise_for_status().json()

    def test_sources_search_agent_duplicate_and_backups(self):
        self.add(identity=ID, rating="like")
        aliases = [
            ALT,
            "https://openlibrary.org/isbn/9780306406157",
            "https://openlibrary.org/books/OL19M",
        ]
        results = self.call("lookup_many", urls=aliases)["result"]
        self.assertEqual([r["repeated"] for r in results], [False, True, True])
        for row in results:
            self.assertEqual(row["id"], 1)
        self.assertEqual(self.call("lookup", url=ALT)["result"][0]["rating"], "like")
        self.assertEqual(self.owner.get("/page?query=press.example").json()["total"], 1)
        self.assertEqual(self.call("search_library", query="OL19M")["result"][0]["id"], 1)
        saved = self.item()
        self.assertEqual(saved["primary_url"], ALT)
        self.assertEqual(saved["identity"]["isbn"], "9780306406157")
        incoming = [dict(PICK, url=ALT), dict(PICK, identity=dict(isbn="9780306406157"))]
        preview = self.call("check_media_candidates", items=incoming)["result"]
        self.assertEqual([r["status"] for r in preview], ["known", "known"])
        self.assertFalse(
            any(r["inserted"] for r in self.call("recommend_media", items=incoming)["result"])
        )
        self.assertEqual(self.item(), saved)
        for fmt in ("json", "csv"):
            text = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(mode="restore", text=text, format=fmt)
            ).raise_for_status()
            [restored] = self.db.items(url=ALT)
            self.assertEqual(restored["identity"], saved["identity"])
            self.assertEqual(restored["rating"], "like")
        snapshot = self.db.path.with_name("snapshot.sqlite")
        manage.backup(self.db, snapshot)
        self.assertEqual(Library(snapshot).items(url=ALT)[0]["identity"], saved["identity"])

    def test_edition_and_unit_separation_and_incompatible_links(self):
        self.add(identity=ID)
        self.add(identity=dict(openlibrary_work="OL10W", openlibrary_edition="OL20M"))
        self.add(identity=dict(edition="German translation"))
        self.add(media_type="music", identity=dict(unit="track"))
        self.add(media_type="music", identity=dict(unit="album"))
        self.assertEqual(len(self.db.items()), 5)
        for invalid in (
            dict(isbn="0306406153"),
            dict(doi="10.1234/a"),
            dict(sources=[dict(role="other", url=VIDEO)]),
            dict(ID, sources=[dict(role="catalog", url="https://openlibrary.org/books/OL21M")]),
        ):
            self.assertGreaterEqual(
                self.owner.post("/items", json=dict(BOOK, urls=[], identity=invalid)).status_code,
                400,
            )
        self.assertNotIn("review", self.review())

    def test_doi_normalization_batch_competition_and_recycled_aliases(self):
        paper = dict(
            PICK,
            media_type="paper",
            identity=dict(doi="doi:10.1234/TesT", sources=[dict(role="full_text", url=ALT)]),
        )
        alias = dict(PICK, media_type="paper", url="https://doi.org/10.1234/test")
        picks = [paper, alias, dict(PICK, url=ALT)]
        self.assertEqual(
            [r["status"] for r in self.call("check_media_candidates", items=picks)["result"]],
            ["eligible", "repeated", "repeated"],
        )
        barrier = Barrier(2)

        def save(i):
            pick = MediaRecommendation.model_validate(dict(paper, url=PAGE + str(i)))
            barrier.wait()
            return self.db.insert(
                [(pick.url, pick.title, pick.reason)],
                source="agent",
                agent="test",
                candidates=[pick],
            )[0]["inserted"]

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(save, [1, 2])), 1)
        self.assertEqual(self.item()["identity"]["doi"], "10.1234/test")
        self.assertEqual(self.call("lookup_many", urls=[alias["url"]])["result"][0]["id"], 1)
        self.call("recycle_media", item_id=1, edit_version=0)
        for r in self.call("check_media_candidates", items=picks)["result"]:
            self.assertEqual(r["blocked"], "In recycle bin")
        [record] = self.owner.get("/recycle").json()
        self.owner.post("/recycle/" + str(record["id"])).raise_for_status()
        self.assertEqual(self.db.items(url=ALT)[0]["id"], 1)

    def test_agent_additive_edit_undo_and_owner_only_preference(self):
        self.add(urls=[VIDEO], media_type="video")
        source = dict(role="publisher", url=ALT)
        self.call(
            "edit_media", item_id=1, edit_version=0, changes=dict(identity=dict(sources=[source]))
        )
        self.assertEqual(self.item()["primary_url"], WATCH.split("&")[0])
        for change in ({}, dict(sources=[dict(source, primary=True)])):
            result = self.rpc(
                "tools/call",
                name="edit_media",
                arguments=dict(item_id=1, edit_version=1, changes=dict(identity=change)),
            )
            self.assertTrue(result["isError"])
        [record] = self.owner.get("/recycle").json()
        self.owner.post("/recycle/" + str(record["id"])).raise_for_status()
        self.assertEqual(self.db.items(url=ALT), [])
        self.assertEqual(self.agent.get("/items/1/merge/2").status_code, 404)
        self.owner.post(
            "/rules", json=dict(kind="site", value="press.example.org")
        ).raise_for_status()
        self.assertEqual(
            self.call(
                "check_media_candidates", items=[dict(PICK, identity=dict(sources=[source]))]
            )["result"][0]["blocked"],
            "Excluded site",
        )

    def test_merge_review_detects_changes_and_undo_restores_queue_and_feedback(self):
        self.add(tags=["Alpha"])
        group = self.owner.post("/groups", json=dict(name="Study")).json()["id"]
        self.add(urls=[PAGE], tags=["Beta"], rating="like", group_id=group)
        self.owner.put(
            "/items/2/progress",
            json=dict(edit_version=0, media_type="book", progress=dict(unit="page", position=24)),
        ).raise_for_status()
        path = "/items/1/merge/2"
        before = self.review()
        for i in (2, 1):
            self.owner.post(f"/later/{i}", json={"action": "add"}).raise_for_status()
        self.assertEqual(self.owner.post(path, json=dict(review=before["review"])).status_code, 409)
        key = (
            self.owner.post(path, json=dict(review=self.review()["review"]))
            .raise_for_status()
            .json()["undo_id"]
        )
        [item] = self.db.items(url=PAGE)
        self.assertEqual(
            (item["id"], item["rating"], item["tags"], item["groups"]),
            (1, "like", ["Alpha", "Beta"], [group]),
        )
        self.assertEqual(item["progress"]["position"], 24)
        self.assertEqual(self.owner.get("/page?later=true").json()["items"][0]["id"], 1)
        self.owner.post(f"/recycle/{key}").raise_for_status()
        self.assertEqual(
            [r["id"] for r in self.owner.get("/page?later=true").json()["items"]], [2, 1]
        )
        self.assertIsNone(self.item()["rating"])
        self.assertEqual(self.item(2)["progress"]["position"], 24)
        self.assertEqual(self.item()["tags"], ["Alpha"])
        self.assertEqual(self.db.items(url=PAGE)[0]["id"], 2)

    def test_conflicts_and_duplicate_archive_leave_original_unchanged(self):
        self.add(urls=[PAGE], rating="like", identity=ID)
        self.add(urls=[PAGE + "2"], rating="dislike")
        self.assertIn("rating", self.review()["conflict"])
        data = self.owner.get("/export/json").json()
        data["items"][1]["identity"] = ID
        self.assertEqual(
            self.owner.post(
                "/import", json=dict(format="json", mode="restore", text=json.dumps(data))
            ).status_code,
            400,
        )
        self.assertEqual(self.item()["rating"], "like")
        self.assertEqual(self.item(2)["rating"], "dislike")
        self.assertEqual(
            self.owner.put(
                "/items/2/details", json=dict(BOOK, identity=ID, edit_version=0, corrections={})
            ).status_code,
            400,
        )
        self.assertEqual(self.db.items(url=ALT)[0]["id"], 1)

    def test_primary_is_independent_of_source_metadata_and_detach_invalidates_claim(self):
        self.add(urls=[PAGE], identity=ID)
        self.owner.put(
            "/items/1/details",
            json=dict(BOOK, corrections=dict(description="Owner note"), edit_version=0),
        ).raise_for_status()
        self.owner.delete("/items/1/original?edit_version=1").raise_for_status()
        self.assertFalse(self.db.items(url=PAGE))
        self.assertEqual(self.item()["metadata"]["description"], "Owner note")
        self.assertEqual(self.item()["primary_url"], ALT)
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT revision FROM items").fetchone()[0], 1)
        self.assertEqual(self.item()["kind"], "work")

    def test_screen_alternates_check_provider_and_preserve_episode_boundary(self):
        link = dict(role="catalog", url="https://www.imdb.com/title/tt1234567/")
        series = dict(unit="series", sources=[link])
        show = dict(provider="TMDB", tmdb_type="tv", source_id="24", title="Signals")
        self.add(media_type="tv_show", screen=show, identity=series)
        self.assertEqual(self.item()["screen"]["imdb_id"], "tt1234567")
        pick = dict(PICK, media_type="tv_show", url="https://m.imdb.com/title/tt1234567?ref_=abc")
        self.assertEqual(
            self.call("check_media_candidates", items=[pick])["result"][0]["status"], "known"
        )
        for identity in (
            dict(unit="episode"),
            dict(sources=[dict(role="other", url="https://www.imdb.com/title/tt2345678/")]),
        ):
            body = dict(
                BOOK,
                media_type="tv_show",
                screen=dict(show, imdb_id="tt1234567"),
                identity=identity,
                edit_version=0,
                corrections={},
            )
            self.assertEqual(self.owner.put("/items/1/details", json=body).status_code, 400)
        self.add(
            media_type="film", screen=dict(show, tmdb_type="movie"), identity=dict(unit="release")
        )
        self.assertIn("same media type", self.review()["conflict"])

    def test_merge_cannot_drop_provenance_or_undo_over_new_feedback(self):
        self.add(urls=[ALT], tags=["Both"])
        self.call("recommend_media", items=[dict(PICK, topics=["Both"])])
        self.assertIn("recommended", self.review()["conflict"])
        path = "/items/2/merge/1"
        review = self.owner.get(path).raise_for_status().json()["review"]
        key = self.owner.post(path, json=dict(review=review)).raise_for_status().json()["undo_id"]
        self.assertEqual(self.item(2)["source"], "agent")
        self.assertEqual(self.item(2)["tags"], ["Both"])
        self.owner.patch("/items/2", json=dict(rating="dislike")).raise_for_status()
        self.assertEqual(self.owner.post(f"/recycle/{key}").status_code, 400)
        self.assertEqual(self.item(2)["rating"], "dislike")
        [rating, merge] = self.owner.get("/recycle").json()
        self.assertEqual(merge["id"], key)
        self.owner.post(f"/recycle/{rating['id']}").raise_for_status()
        self.owner.post(f"/recycle/{key}").raise_for_status()
        self.assertEqual(self.item(1)["tags"], ["Both"])

    def test_stable_manual_key_and_no_reordering_or_progress_rebinding(self):
        isbn_url = "https://openlibrary.org/isbn/0306406152"
        sources = [dict(role="catalog", url=isbn_url), dict(role="publisher", url=ALT)]
        self.add(identity=dict(sources=sources))
        self.assertEqual(self.item()["identity"]["isbn"], "9780306406157")
        self.assertEqual(self.item()["primary_url"], isbn_url)
        patch = dict(self.item()["identity"], sources=sources[::-1])
        self.assertTrue(
            self.rpc(
                "tools/call",
                name="edit_media",
                arguments=dict(item_id=1, edit_version=0, changes=dict(identity=patch)),
            )["isError"]
        )
        self.assertEqual(self.add(identity=dict(isbn="0306406152")), 1)
        with self.db.connect() as db:
            self.assertEqual(
                json.loads(db.execute("SELECT work_key FROM items").fetchone()[0])[-1]["isbn"],
                "9780306406157",
            )
        other = self.add(urls=[PAGE])
        self.owner.put(
            f"/items/{other}/progress",
            json=dict(edit_version=0, media_type="book", progress=dict(unit="page", position=24)),
        ).raise_for_status()
        self.assertIn("progress", self.review(other)["conflict"])

    def test_owner_feedback_via_alternate_and_merged_url(self):
        self.add(urls=[PAGE], identity=ID)
        group = self.owner.post("/groups", json=dict(name="Also read")).json()["id"]
        self.assertEqual(self.add(urls=[ALT], rating="like", tags=["Notes"], group_id=group), 1)
        [saved] = self.db.items(url=PAGE)
        self.assertEqual(
            (saved["rating"], saved["tags"], saved["groups"]), ("like", ["Notes"], [group])
        )
        other = self.add(urls=[PAGE + "2"])
        self.owner.post(
            f"/items/1/merge/{other}", json=dict(review=self.review(other)["review"])
        ).raise_for_status()
        self.assertEqual(self.add(urls=[PAGE + "2"], rating="neutral"), 1)
        self.assertEqual(self.item()["rating"], "neutral")
        self.assertEqual(self.item()["primary_url"], ALT)
        self.assertEqual(len(self.db.items()), 1)

    def test_agent_cannot_change_implicit_unit_on_edit(self):
        self.add(media_type="music", rating="like")
        result = self.rpc(
            "tools/call",
            name="edit_media",
            arguments=dict(item_id=1, edit_version=0, changes=dict(identity=dict(unit="track"))),
        )
        self.assertTrue(result.get("isError"))
        self.assertEqual(self.item()["identity"], {})
        pick = dict(PICK, media_type="music", identity=dict(unit="track"))
        self.assertTrue(self.call("recommend_media", items=[pick])["result"][0]["inserted"])

    def test_liked_video_import_with_alternate(self):
        self.add(
            media_type="video", urls=[VIDEO], identity=dict(sources=[dict(role="other", url=ALT)])
        )
        text = self.owner.get("/export/json").text
        self.owner.post(
            "/import", json=dict(mode="likes", text=text, format="json")
        ).raise_for_status()
        [item] = self.db.items()
        self.assertEqual(item["rating"], "like")
        conflict = self.owner.post(
            "/items",
            json=dict(
                media_type="video",
                urls=["https://youtu.be/ABCDEFGHIJK"],
                rating="dislike",
                identity=item["identity"],
            ),
        )
        self.assertEqual(conflict.status_code, 400)
        self.assertEqual(self.item()["rating"], "like")

    def test_lookup_normalizes_provider_hosts_like_candidate_checks(self):
        self.add(media_type="paper", identity=dict(doi="10.1234/example"))
        self.add(identity=dict(isbn="0306406152"))
        urls = [
            "https://www.doi.org/10.1234/Example",
            "https://dx.doi.org./10.1234/example",
            "https://www.openlibrary.org./isbn/0306406152",
        ]
        results = self.call("lookup_many", urls=urls)["result"]
        self.assertEqual([r["id"] for r in results], [1, 1, 2])

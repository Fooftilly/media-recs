import json
from unittest.mock import patch

import metadata
from tests.support import VIDEO, LibraryCase

BOOK = dict(
    urls=[],
    title="Inside the Grid",
    creator="M. North",
    release_year=2012,
    media_type="book",
    tags=["power networks"],
    rating="like",
)
FILM = dict(
    url="https://example.org/documentary",
    title="Long Lines",
    media_type="documentary",
    creator="R. Bell",
    release_year=2021,
    topics=["power networks"],
    inspired_by=[1],
    reason="The film follows the engineers behind the grid you read about.",
)


class MediaTests(LibraryCase):
    def add(self, **fields):
        result = self.owner.post("/items", json=BOOK | fields)
        result.raise_for_status()
        return result.json()[0]

    def test_cross_media_recommendations_and_evidence(self):
        self.add()
        self.add(urls=[VIDEO], title="Circuits", media_type="video", creator="Grid school")
        mixed = self.call("get_recommendation_context", target_media="film")
        self.assertEqual({r["media_type"] for r in mixed["examples"]}, {"book", "video"})
        source = self.call(
            "get_recommendation_context", source_media="reading", target_media="documentary"
        )
        self.assertEqual([r["title"] for r in source["examples"]], [BOOK["title"]])
        self.assertEqual(source["target_media"], "documentary")
        self.assertEqual(set(mixed["topic_connections"][0]["sources"]), {"book", "video"})
        self.assertEqual(source["topic_connections"][0]["example_id"], 1)
        self.assertFalse(source["topic_connections"][0]["already_in_target"])
        self.assertEqual(
            self.call("get_channel_profile", creator="M. North")["media_types"], {"book": 1}
        )
        picks = [
            FILM,
            dict(
                FILM,
                media_type="book",
                url="https://example.org/reading",
                title="Energy",
                inspired_by=[2],
            ),
        ]
        preview = self.call("check_media_candidates", items=picks + picks)["result"]
        self.assertEqual([r["status"] for r in preview], ["eligible"] * 2 + ["repeated"] * 2)
        saved = self.call("recommend_media", items=picks)["result"]
        self.assertEqual(saved[0]["session_id"], saved[1]["session_id"])
        after = self.call(
            "get_recommendation_context",
            query="grid",
            source_media="reading",
            target_media="documentary",
        )
        self.assertTrue(after["topic_connections"][0]["already_in_target"])
        self.assertTrue(all(row["inserted"] for row in saved))
        self.assertFalse(self.call("recommend_media", items=picks)["result"][0]["inserted"])
        self.assertEqual(
            self.call("get_recommendation_stats", filters={"breakdown": "media"})["totals"][
                "picks"
            ],
            2,
        )
        rows = self.call("list_items", filters={"media_type": "documentary"})["items"]
        self.assertEqual(rows[0]["evidence"]["likes"][0]["title"], BOOK["title"])
        self.assertIsNone(rows[0]["rating"])
        self.assertEqual(
            self.call("get_library_summary")["media_types"],
            {"book": 2, "video": 1, "documentary": 1},
        )
        self.assertEqual(self.call("search_library", query="north")["result"][0]["id"], 1)
        self.assertEqual(self.owner.get("/page?query=north&media_type=reading").json()["total"], 1)
        self.assertEqual(self.owner.get("/page?media_type=reading").json()["total"], 2)

    def test_context_balances_formats_and_keeps_requested_source_on_fallback(self):
        self.add()
        for i in range(8):
            self.add(
                urls=[f"https://example.org/lecture/{i}"], media_type="course", title=f"Session {i}"
            )
        result = self.call("get_recommendation_context", target_media="music", limit=2)
        self.assertEqual({r["media_type"] for r in result["examples"]}, {"course", "book"})
        self.assertEqual(result["topic_connections"][0]["likes"], 9)
        scoped = self.call("get_recommendation_context", source_media="book", query="unmatchedword")
        self.assertEqual(scoped["sample_scope"], "source_fallback")
        self.assertEqual(scoped["topic_connections"][0]["likes"], 1)
        self.assertEqual([r["media_type"] for r in scoped["examples"]], ["book"])

    def test_previous_export_and_typed_csv(self):
        legacy = {
            "version": "yt-recs/1",
            "count": 2,
            "groups": [],
            "rules": [],
            "items": [{"url": VIDEO, "rating": "like"}, {"url": FILM["url"]}],
        }
        self.owner.post(
            "/import", json=dict(mode="restore", format="json", text=json.dumps(legacy))
        ).raise_for_status()
        text = "media_type,title,creator,release_year,rating\nbook,Grid,M. North,2012,like\n"
        self.owner.post(
            "/import", json=dict(mode="merge", format="csv", text=text)
        ).raise_for_status()
        self.assertEqual(
            self.call("get_library_summary")["media_types"], {"book": 1, "video": 1, "web": 1}
        )

    def test_manual_works_and_mixed_session_round_trip(self):
        self.add()
        self.assertFalse(self.add(title=" Inside   the GRID ")["inserted"])
        for kind in (
            "film",
            "tv_show",
            "paper",
            "article",
            "online_text",
            "music",
            "course",
            "podcast",
        ):
            self.add(media_type=kind)
        self.assertEqual(self.owner.get("/page?media_type=reading").json()["total"], 4)
        for fmt in ("json", "csv"):
            if fmt == "json":
                self.call("recommend_media", items=[FILM])
            data = self.owner.get("/export/" + fmt).text
            result = self.owner.post("/import", json=dict(mode="restore", format=fmt, text=data))
            result.raise_for_status()
            rows = self.db.items()
            self.assertEqual(len(rows), 10)
            self.assertIsNone(rows[-1]["url"])
            self.assertEqual(rows[-1]["creator"], BOOK["creator"])
            self.assertEqual(rows[0]["media_type"], "documentary")
            self.assertIsNotNone(rows[0]["session_id"])
            self.assertEqual(rows[0]["release_year"], 2021)

    def test_manual_and_agent_pages_never_trigger_automatic_requests(self):
        self.add()
        self.call("recommend_media", items=[FILM])
        self.owner.patch("/settings", json={"automatic": True}).raise_for_status()
        with patch("metadata.fetch", return_value={"title": "Reviewed"}) as fetch:
            self.assertFalse(metadata.process_one(self.db))
            fetch.assert_not_called()
            self.owner.post("/items/2/refresh").raise_for_status()
            self.assertTrue(metadata.process_one(self.db))
            fetch.assert_called_once()
        self.assertEqual(self.owner.get("/queue").json()["due"], 0)

    def test_merge_clears_pending_agent_page_requests_but_restore_keeps_them(self):
        def load(text, mode):
            self.owner.post(
                "/import", json=dict(mode=mode, format="json", text=text)
            ).raise_for_status()

        empty = self.owner.get("/export/json").text
        self.add()
        other = dict(FILM, url="https://example.org/second-film", title="New Lines")
        self.call("recommend_media", items=[FILM, other])
        self.owner.post("/items/2/refresh").raise_for_status()
        with patch("metadata.fetch", return_value={"title": "Fetched title"}):
            self.assertTrue(metadata.process_one(self.db))
        for item_id in (2, 3):
            self.owner.post(f"/items/{item_id}/refresh").raise_for_status()
        archive = self.owner.get("/export/json").text

        load(empty, "restore")
        load(archive, "merge")
        self.owner.patch("/settings", json={"automatic": True}).raise_for_status()
        state = self.owner.get("/queue").json()
        self.assertEqual(state["queue"], {"manual": 2, "ready": 1})
        self.assertEqual((state["due"], state["manual"]), (0, 0))
        pages = {row["url"]: row for row in self.owner.get("/page?kind=page").json()["items"]}
        self.assertEqual(pages[FILM["url"]]["metadata_status"], "ready")
        self.assertEqual(pages[FILM["url"]]["metadata"]["title"], "Fetched title")
        self.assertEqual(pages[other["url"]]["metadata_status"], "manual")
        with patch("metadata.fetch") as fetch:
            self.assertFalse(metadata.process_one(self.db))
            fetch.assert_not_called()

        load(archive, "restore")
        state = self.owner.get("/queue").json()
        self.assertEqual(state["queue"], {"manual": 1, "queued": 2})
        self.assertEqual((state["due"], state["manual"]), (2, 2))
        with patch("metadata.fetch", return_value={"title": "Rechecked"}) as fetch:
            self.assertTrue(metadata.process_one(self.db))
            fetch.assert_called_once()

    def test_mixed_media_policy_and_atomicity(self):
        self.add()
        known = dict(
            FILM, media_type="book", title=BOOK["title"], creator=BOOK["creator"], release_year=2012
        )
        self.assertEqual(
            self.call("check_media_candidates", items=[known])["result"][0]["status"], "known"
        )
        self.assertFalse(self.call("recommend_media", items=[known])["result"][0]["inserted"])
        for invalid in [
            dict(FILM, url="not a link"),
            dict(FILM, rating="like"),
            dict(FILM, media_type="unknown"),
        ]:
            result = self.rpc(
                "tools/call", name="recommend_media", arguments={"items": [FILM, invalid]}
            )
            self.assertTrue(result["isError"])
            self.assertEqual(len(self.db.items()), 1)
        self.owner.post(
            "/rules", json={"kind": "topic", "value": "power networks"}
        ).raise_for_status()
        self.assertEqual(
            self.call("recommend_media", items=[FILM])["result"][0]["blocked"], "Excluded topic"
        )
        self.assertEqual(self.db.items()[0]["rating"], "like")

    def test_reclassification_search_and_edit_conflict(self):
        self.add()
        edit = dict(
            title="Book",
            creator="A. Winter",
            media_type="paper",
            release_year=2014,
            corrections={},
            edit_version=0,
        )
        self.owner.put("/items/1/details", json=edit).raise_for_status()
        self.assertEqual(self.owner.put("/items/1/details", json=edit).status_code, 409)
        self.assertEqual(
            self.call("search_library", query="winter paper")["result"][0]["release_year"], 2014
        )
        self.assertEqual(self.call("search_library", query="north")["result"], [])
        self.assertEqual(self.call("get_taste_analysis")["patterns"]["media"][0]["label"], "paper")
        self.assertEqual(
            self.owner.post("/items", json=dict(urls=[], rating="like")).status_code, 400
        )

    def test_video_creator_credits_preserve_stable_channel_ids(self):
        first, second = ("UC" + c * 22 for c in "AB")
        for i, (identity, credit, rating) in enumerate(
            [(first, "Lab", "like"), (second, "Lab", "dislike"), (first, "", "like")], 1
        ):
            self.add(
                urls=[f"https://youtu.be/{i:011d}"],
                media_type="video",
                creator=credit,
                rating=rating,
            )
            with self.db.connect() as db:
                db.execute(
                    "UPDATE items SET channel_hint='Lab',channel_id_hint=? WHERE id=?",
                    (identity, i),
                )
        creators = self.call("get_taste_analysis")["patterns"]["creators"]
        self.assertEqual(
            {r["creator"]: (r["likes"], r["dislikes"]) for r in creators},
            {"id:" + first: (2, 0), "id:" + second: (0, 1)},
        )
        for key, count in [(first, 2), (second, 1)]:
            profile = self.call("get_channel_profile", creator="id:" + key)
            self.assertEqual(len(profile["history"]), count)
            self.assertEqual(
                self.owner.get("/page", params={"creator": "id:" + key}).json()["total"], count
            )

    def test_blank_imported_credit_keeps_author_reports_and_exclusions(self):
        text = "url,title,creator,rating\nhttps://example.org/grid,Grid,   ,like\n"
        self.owner.post(
            "/import", json=dict(mode="merge", format="csv", text=text)
        ).raise_for_status()
        self.assertEqual(self.db.items()[0]["creator"], "")
        self.owner.post("/items/1/refresh").raise_for_status()
        with patch("metadata.fetch", return_value={"author": "Blocked author"}):
            self.assertTrue(metadata.process_one(self.db))
        self.owner.post(
            "/rules", json={"kind": "channel", "value": "Blocked author"}
        ).raise_for_status()

        def check():
            profile = self.call("get_channel_profile", creator="Blocked author")
            self.assertEqual(profile["creator"], "name:blocked author")
            self.assertEqual(self.db.items()[0]["excluded"], "Excluded channel")
            self.assertEqual(self.owner.get("/path?topic=grid").json(), [])

        check()
        archive = self.owner.get("/export/json").json()
        archive["items"][0]["creator"] = "\t\u00a0 "
        self.owner.post(
            "/import", json=dict(mode="restore", format="json", text=json.dumps(archive))
        ).raise_for_status()
        self.assertEqual(self.db.items()[0]["creator"], "")
        check()
        # Effective credits also ignore a blank value already in storage.
        with self.db.connect() as db:
            db.execute("UPDATE items SET creator=?", (" \t\u00a0",))
        check()

    def test_restored_page_author_in_reports_and_filters(self):
        legacy = dict(
            version="yt-recs/1",
            count=1,
            groups=[],
            rules=[],
            items=[
                dict(url=FILM["url"], rating="like", source="agent", metadata={"author": "Alice"})
            ],
        )
        self.owner.post(
            "/import", json=dict(mode="restore", format="json", text=json.dumps(legacy))
        ).raise_for_status()

        def check(name):
            key = "name:" + name.casefold()
            self.assertEqual(self.call("get_channel_profile", creator=name)["creator"], key)
            self.assertEqual(self.owner.get("/page", params={"creator": key}).json()["total"], 1)
            self.assertEqual(self.owner.get("/page", params={"channel": name}).json()["total"], 1)
            self.assertEqual(
                self.call("get_taste_analysis")["patterns"]["creators"][0]["creator"], key
            )
            self.assertEqual(
                self.call("get_recommendation_stats", filters={"channel": name})["rows"][0][
                    "label"
                ],
                name,
            )

        check("Alice")
        with self.db.connect() as db:
            db.execute("UPDATE items SET corrections=json_object('author','Jo')")
        check("Jo")
        with self.db.connect() as db:
            db.execute("UPDATE items SET creator='Lee',channel_id_hint='publisher'")
        check("Lee")

    def test_creator_exclusions_cover_every_submitted_channel_hint(self):
        self.add()
        blocked_id = "UC" + "x" * 22
        for value in ("Blocked publisher", blocked_id):
            self.owner.post("/rules", json={"kind": "channel", "value": value}).raise_for_status()
        for fields, reason in [
            ({"channel": "Blocked publisher"}, "Excluded channel"),
            ({"channel_id": blocked_id}, "Excluded channel"),
            ({"creator": "", "channel": "Publisher"}, "Supply creator to check exclusions"),
        ]:
            for tool in ("check_media_candidates", "recommend_media"):
                result = self.call(tool, items=[FILM | fields])["result"][0]
                self.assertEqual(result.get("blocked"), reason)
            self.assertEqual(len(self.db.items()), 1)
        allowed = FILM | {"channel": "Publisher", "channel_id": "UC" + "a" * 22}
        self.assertEqual(
            self.call("check_media_candidates", items=[allowed])["result"][0]["status"], "eligible"
        )
        self.assertTrue(self.call("recommend_media", items=[allowed])["result"][0]["inserted"])
        self.assertIsNone(self.db.items()[0]["excluded"])

    def test_failed_agent_page_requires_owner_retry(self):
        self.add()
        self.call("recommend_media", items=[FILM])
        self.owner.patch("/settings", json={"automatic": True}).raise_for_status()
        self.owner.post("/items/2/refresh").raise_for_status()
        with patch("metadata.fetch", side_effect=OSError("offline")) as fetch:
            self.assertTrue(metadata.process_one(self.db))
            self.assertFalse(metadata.process_one(self.db))
            fetch.assert_called_once()
        with self.db.connect() as db:
            self.assertEqual(
                db.execute("SELECT next_refresh FROM items WHERE id=2").fetchone()[0], 0
            )
        state = self.owner.get("/page").json()
        self.assertEqual(state["due"], 0)
        self.assertEqual(state["items"][0]["metadata_status"], "failed")
        self.assertFalse(state["items"][0]["automatic_metadata"])
        self.owner.post("/retry").raise_for_status()
        with patch("metadata.fetch", return_value={"title": "Reviewed"}):
            self.assertTrue(metadata.process_one(self.db))
        self.assertEqual(self.db.items()[0]["metadata_status"], "ready")

    def test_learning_path_preserves_media_and_checks_creator_before_stage_limit(self):
        self.add(title="Power basics")
        self.add(title="Advanced power", media_type="course")
        for i in range(6):
            self.add(title=f"Power basics {i}", creator="Blocked author")
        self.owner.post(
            "/rules", json={"kind": "channel", "value": "Blocked author"}
        ).raise_for_status()
        path = self.owner.get("/path?topic=power").json()
        self.assertEqual(
            [(r["id"], r["media_type"], r["stage"]) for r in path],
            [(1, "book", "Introductory"), (2, "course", "Advanced")],
        )

    def test_page_exclusions_use_effective_author_for_cards_and_paths(self):
        self.add(urls=[FILM["url"]], creator="")
        self.owner.post(
            "/rules", json={"kind": "channel", "value": "Blocked author"}
        ).raise_for_status()

        def check(author, corrections, creator, excluded):
            with self.db.connect() as db:
                db.execute(
                    "UPDATE items SET metadata=json_object('author',?),corrections=?,creator=?",
                    (author, json.dumps(corrections), creator),
                )
            path = self.owner.get("/path?topic=grid").json()
            self.assertEqual([r["id"] for r in path], [] if excluded else [1])
            self.assertEqual(
                self.db.items()[0]["excluded"], "Excluded channel" if excluded else None
            )

        check("Blocked author", {}, "", True)
        check("Blocked author", {"author": "Other"}, "", False)
        check("Other", {"author": "Blocked author"}, "", True)
        check("Blocked author", {}, "Other", False)

    def test_channel_controls_use_the_link_kind_for_mixed_media(self):
        self.add()
        self.owner.put("/discovery?revision=0", json={"channel_limit": 1}).raise_for_status()
        picks = [
            dict(FILM, url=VIDEO, channel="Grid Media"),
            dict(FILM, creator="", channel_id="UC" + "a" * 22),
            FILM,
            dict(FILM, url="https://example.org/talk", creator="", channel="Grid Media"),
        ]
        for tool in ("check_media_candidates", "recommend_media"):
            rows = self.call(tool, items=picks)["result"]
            self.assertEqual(
                [r.get("blocked") for r in rows],
                [
                    "Supply channel and a valid channel_id for diversity checks",
                    "Supply a creator or publisher for diversity checks",
                    None,
                    None,
                ],
            )
        self.assertEqual([r["inserted"] for r in rows], [False, False, True, True])

    def test_publisher_limits_and_cooldowns_match_across_media(self):
        self.add()
        self.owner.put(
            "/discovery?revision=0", json={"channel_limit": 1, "channel_days": 1}
        ).raise_for_status()
        publisher_id = "UC" + "a" * 22
        first = dict(FILM, channel="Grid Media", channel_id=publisher_id)
        others = [
            dict(
                FILM,
                url=VIDEO,
                media_type="video",
                creator="B",
                channel="Lab",
                channel_id=publisher_id,
            ),
            dict(
                FILM,
                url="https://example.org/paper",
                media_type="paper",
                creator="C",
                channel="grid media",
            ),
            dict(FILM, url="https://example.org/talk", media_type="course", channel="Other"),
        ]
        for tool in ("check_media_candidates", "recommend_media"):
            batch = self.call(tool, items=[first, *others])["result"]
            self.assertFalse(batch[0].get("blocked"))
            self.assertEqual([r["blocked"] for r in batch[1:]], ["Channel batch limit"] * 3)
        for tool in ("check_media_candidates", "recommend_media"):
            result = self.call(tool, items=others)["result"]
            self.assertEqual([r["blocked"] for r in result], ["Channel cooldown"] * 3)
        self.assertEqual(
            self.call("get_channel_profile", creator="R. Bell")["creator"], "name:r. bell"
        )

    def test_feedback_formats_follow_media_type_for_links_and_manual_works(self):
        for urls in ([VIDEO], ["https://example.org/video"]):
            self.add(urls=urls, title="Routing tutorial", media_type="video")
        for kind in ("web", "article", "film"):
            self.add(title="Field notes", media_type=kind)
        patterns = self.call("get_taste_analysis")["patterns"]
        expected = {"Tutorial": 2, "Web": 1, "Article": 1, "Film": 1}
        self.assertEqual({r["label"]: r["likes"] for r in patterns["formats"]}, expected)
        self.assertEqual(
            {r["label"]: r["likes"] for r in patterns["combinations"]},
            {"power networks · " + label: n for label, n in expected.items()},
        )

    def test_creator_change_invalidates_index_but_unchanged_credit_does_not(self):
        self.add()
        self.add(title="The power grid")
        self.owner.post("/similarity").raise_for_status()
        with self.db.connect() as db:
            db.execute("UPDATE items SET creator=creator")
            self.assertIsNotNone(db.execute("SELECT indexed FROM discovery").fetchone()[0])
            db.execute("UPDATE items SET creator='Other author' WHERE id=1")
            self.assertIsNone(db.execute("SELECT indexed FROM discovery").fetchone()[0])

    def test_topic_exclusions_cover_creator_in_preview_cards_and_learning_paths(self):
        self.add(title="Routing basics", creator="Crypto Academy")
        self.owner.post("/rules", json={"kind": "topic", "value": "crypto"}).raise_for_status()
        candidate = dict(FILM, creator="Crypto Academy")
        for tool in ("check_media_candidates", "recommend_media"):
            self.assertEqual(
                self.call(tool, items=[candidate])["result"][0]["blocked"], "Excluded topic"
            )
        self.assertEqual(self.owner.get("/page").json()["items"][0]["excluded"], "Excluded topic")
        self.assertEqual(self.owner.get("/path?topic=routing").json(), [])
        self.owner.put(
            "/items/1/details",
            json={"title": "Routing basics", "creator": "Network Academy", "corrections": {}},
        ).raise_for_status()
        self.assertIsNone(self.owner.get("/page").json()["items"][0]["excluded"])
        self.assertEqual([r["id"] for r in self.owner.get("/path?topic=routing").json()], [1])

    def test_health_matches_media_destinations_and_keeps_agent_totals_global(self):
        self.add(tags=[])
        self.add(media_type="paper", title="Power paper", tags=[])
        self.add(media_type="film", title="Power film")
        channel = "UC" + "q" * 22
        hidden = self.add(urls=[VIDEO], media_type="film", title="Hidden film", tags=[])
        self.owner.put(
            f"/items/{hidden['id']}/details",
            json=dict(title="Hidden film", corrections={"channel_id": channel}),
        ).raise_for_status()
        self.owner.post("/rules", json=dict(kind="channel", value=channel)).raise_for_status()
        for scope, untagged in (("film", 0), ("book", 1), ("reading", 2)):
            report = self.owner.get("/organize", params=dict(kind="health", media_type=scope))
            report.raise_for_status()
            counts = report.json()["health"]
            self.assertEqual(counts["untagged"], untagged)
            for key, count in counts.items():
                page = self.owner.get("/page", params=dict(health=key, media_type=scope))
                self.assertEqual(page.json()["total"], count, (scope, key))
        global_counts = self.owner.get("/organize?kind=health").json()["health"]
        self.assertEqual(global_counts["untagged"], 2)
        self.assertEqual(self.call("get_library_health"), global_counts)
        self.assertEqual(
            self.owner.get("/organize?kind=health&media_type=invalid").status_code, 422
        )

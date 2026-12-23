from tests.support import PAGE, PICK, LibraryCase


class OrganizerTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.call("recommend_videos", videos=[dict(PICK, channel="Lab", topics=["Art", "Demo"])])
        self.owner.post(
            "/items", json={"urls": [PAGE], "rating": "like", "title": "Example", "tags": ["Art"]}
        ).raise_for_status()
        self.owner.post("/groups", json={"name": "Art"}).raise_for_status()
        self.owner.post("/groups/1/1").raise_for_status()

    def revert(self):
        change = self.owner.get("/recycle").json()[0]
        return self.owner.post("/recycle/" + str(change["id"]))

    def test_cursor_health_and_context(self):
        page = self.call("list_items", limit=1)
        self.assertEqual(page["items"][0]["id"], 2)
        self.owner.post(
            "/items", json={"urls": ["https://example.org/new"], "rating": "neutral"}
        ).raise_for_status()
        self.assertEqual(
            [i["id"] for i in self.call("list_items", before=page["next_before"])["items"]], [1]
        )
        self.assertEqual(self.call("get_library_summary")["ungrouped"], 2)
        self.assertEqual(self.call("get_library_health")["duplicates"], 2)
        self.assertEqual(self.call("get_channel_profile", creator="Lab")["history"][0]["id"], 1)
        self.assertEqual(
            self.call("suggest_organization")["proposals"][-1]["groups"][0]["name"], "Art"
        )
        with self.db.connect() as db:
            db.execute("UPDATE items SET transcript=? WHERE id=1", ("t" * 200 + "End",))
        self.assertIn(
            "End", self.call("get_transcript_excerpt", item_id=1, query="end", length=100)["text"]
        )
        self.assertEqual(
            self.call("list_items", filters={"tags_all": "art,demo"})["items"][0]["id"], 1
        )
        self.assertEqual(self.owner.get("/page?tags_any=art,lab&tags_none=demo").json()["total"], 1)

    def test_undo_and_queue(self):
        for i in (1, 2):
            self.owner.post(f"/later/{i}", json={"action": "add"}).raise_for_status()
        self.owner.post("/later/2", json={"action": "before", "target": 1}).raise_for_status()
        self.assertEqual(
            [r["id"] for r in self.owner.get("/page?later=true").json()["items"]], [2, 1]
        )
        self.owner.delete("/items/1").raise_for_status()
        self.assertFalse(self.call("list_recommendation_sessions")["sessions"])
        self.revert().raise_for_status()
        self.assertEqual(self.call("list_recommendation_sessions")["sessions"][0]["picks"], 1)
        self.assertEqual(self.owner.get("/page?later=true").json()["total"], 2)
        self.owner.delete("/groups/1").raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["groups"], [1])
        self.owner.post(
            "/bulk", json={"action": "rate", "value": "neutral", "ids": [1, 2]}
        ).raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual([r["rating"] for r in self.db.items()], ["like", None])
        self.owner.delete("/tags?tag=Art").raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(self.owner.get("/page?tag=art").json()["total"], 2)

    def test_delete_receipt_targets_exact_committed_change(self):
        self.owner.post(
            "/items", json={"urls": [PAGE + "/a", PAGE + "/b"], "rating": "neutral"}
        ).raise_for_status()
        before = self.db.items(item_id=1)[0]
        single = self.owner.delete("/items/1").raise_for_status().json()["undo_id"]
        bulk = (
            self.owner.post("/bulk", json={"ids": [3, 4], "action": "delete"})
            .raise_for_status()
            .json()["undo_id"]
        )
        self.assertNotEqual(single, bulk)
        self.assertEqual(self.owner.get("/recycle").json()[0]["id"], bulk)
        self.owner.post(f"/recycle/{single}").raise_for_status()
        restored = self.db.items(item_id=1)[0]
        for field in ("rating", "groups", "tags", "source", "reason", "status"):
            self.assertEqual(restored[field], before[field])
        self.assertEqual({r["id"] for r in self.db.items()}, {1, 2})
        self.owner.post(f"/recycle/{bulk}").raise_for_status()
        self.assertEqual({r["id"] for r in self.db.items()}, {1, 2, 3, 4})
        self.assertEqual(self.owner.post(f"/recycle/{single}").status_code, 400)

    def test_batch_undo_conflict_rolls_back_and_retains_receipt(self):
        change = (
            self.owner.post("/bulk", json={"ids": [1, 2], "action": "delete"})
            .raise_for_status()
            .json()["undo_id"]
        )
        self.owner.post("/items", json={"urls": [PAGE]}).raise_for_status()
        self.assertEqual(self.owner.post(f"/recycle/{change}").status_code, 409)
        self.assertEqual([r["id"] for r in self.db.items()], [3])
        self.assertIn(change, [r["id"] for r in self.owner.get("/recycle").json()])

    def test_rating_and_status_changes_return_their_undo_record(self):
        def item():
            row = self.owner.get("/items/1").json()
            return row["rating"], row["status"], row["edit_version"]

        def undo(change):
            return self.owner.post(f"/recycle/{change}").status_code

        before = item()[0]
        rated = self.owner.patch("/items/1", json={"rating": "dislike"}).json()["undo_id"]
        self.assertEqual(item()[0], "dislike")
        self.assertLess(undo(rated), 300)
        self.assertEqual(item()[0], before)
        body = {"action": "status", "ids": [1], "value": "dismissed"}
        dismissed = self.owner.post("/bulk", json=body).json()["undo_id"]
        # Repeating the same choice changes nothing, so there is nothing to undo.
        self.assertIsNone(self.owner.post("/bulk", json=body).json())
        self.owner.post("/bulk", json=body | {"value": "watched"}).raise_for_status()
        self.assertEqual(undo(dismissed), 400)
        self.assertEqual(item()[1], "watched")

    def test_stale_undo_and_view(self):
        for value in ("like", "neutral"):
            self.owner.patch("/items/1", json={"rating": value}).raise_for_status()
        change = self.owner.get("/recycle").json()[1]
        self.assertEqual(change["action"], "rate")
        self.assertEqual(self.owner.post(f"/recycle/{change['id']}").status_code, 400)
        spec = {"group_id": "ungrouped", "tags_any": "Art,Lab"}
        self.owner.post(
            "/views", json={"name": "My view", "kind": "smart", "spec": spec}
        ).raise_for_status()
        self.assertEqual(self.owner.get("/views/1").json(), spec)
        self.assertEqual(self.agent.get("/recycle").status_code, 404)

    def test_exact_channel_id_and_refresh_history(self):
        with self.db.connect() as db:
            db.execute(
                "UPDATE items SET channel_id_hint='UCabc',metadata_status='failed',failure='offline',next_refresh=83 WHERE id=1"
            )
        self.assertEqual(
            [r["id"] for r in self.call("list_items", filters={"channel": "UCabc"})["items"]], [1]
        )
        for _ in range(2):
            self.owner.post("/items/1/refresh").raise_for_status()
        self.revert().raise_for_status()
        with self.db.connect() as db:
            self.assertEqual(
                tuple(
                    db.execute(
                        "SELECT metadata_status,failure,next_refresh FROM items WHERE id=1"
                    ).fetchone()
                ),
                ("failed", "offline", 83),
            )

    def test_incomplete_schema_is_never_upgraded(self):
        from library import Library

        with self.db.connect() as db:
            db.execute("DROP TABLE saved_views")
        with self.assertRaisesRegex(ValueError, "schema"):
            Library(self.db.path)
        with self.db.connect() as db:
            self.assertFalse(
                db.execute("SELECT 1 FROM sqlite_schema WHERE name='saved_views'").fetchone()
            )

    def test_undo_batch_preserves_queue_and_detach_is_reversible(self):
        self.owner.post(
            "/items", json={"urls": [PAGE + str(i) for i in range(3)], "rating": "neutral"}
        ).raise_for_status()
        order = [5, 2, 3, 4, 1]
        for item in order:
            self.owner.post(f"/later/{item}", json={"action": "add"}).raise_for_status()
        self.owner.post("/bulk", json={"action": "delete", "ids": [5, 3]}).raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(
            [r["id"] for r in self.owner.get("/page?later=true").json()["items"]], order
        )
        self.owner.delete("/groups/1/1").raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["groups"], [])
        self.revert().raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["groups"], [1])

    def test_channel_counts_profile_and_browse_include_attributed_pages(self):
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        self.owner.put(
            "/items/2/details", json={"title": "Article", "corrections": {"channel": "Lab"}}
        ).raise_for_status()

        def check_channel(ids, ratings):
            [row] = self.owner.get("/organize?kind=channels").json()
            self.assertEqual(row["creator"], "name:lab")
            self.assertEqual((row["links"], row["rated"], row["liked"]), (len(ids), len(ids), 1))
            profile = self.call("get_channel_profile", creator="lab")
            self.assertEqual(profile["ratings"], ratings)
            self.assertEqual([item["id"] for item in profile["history"]], ids)
            self.assertEqual(self.call("get_channel_profile", creator=row["creator"]), profile)
            page = self.owner.get("/page", params={"creator": row["creator"]}).json()
            self.assertEqual([item["id"] for item in page["items"]], ids)

        check_channel([2, 1], {"like": 1, "dislike": 1})
        self.owner.delete("/items/1").raise_for_status()
        check_channel([2], {"like": 1})

    def test_channel_search_matches_all_names_without_splitting_counts(self):
        channel_id = "UC" + "A" * 22
        # Page publisher IDs do not identify authors. Use two YouTube links for this ID.
        response = self.owner.post(
            "/items", json={"urls": ["https://youtu.be/aliasTest01"], "rating": "like"}
        )
        response.raise_for_status()
        second = response.json()[0]["id"]
        for item_id, name in ((1, "Alpha Lab"), (second, "Zeta Lab")):
            self.owner.put(
                f"/items/{item_id}/details",
                json={
                    "title": "Example",
                    "corrections": {"channel": name, "channel_id": channel_id},
                },
            ).raise_for_status()

        def search(query):
            return self.owner.get("/organize", params={"kind": "channels", "q": query}).json()

        [row] = search("")
        self.assertEqual(row["creator"], "id:" + channel_id)
        self.assertEqual(
            (row["links"], row["rated"], row["liked"], row["recommended"]), (2, 1, 1, 1)
        )
        for query in ("alp", "ZETA", channel_id):
            with self.subTest(query=query):
                self.assertEqual(search(query), [row])
        self.assertEqual(search("unrelated"), [])
        profile = self.call("get_channel_profile", creator="Zeta Lab")
        self.assertEqual(profile["creator"], row["creator"])
        self.assertEqual([item["id"] for item in profile["history"]], [second, 1])

    def test_exact_profile_is_not_lost_in_substring_results(self):
        with self.db.connect() as db:
            db.executemany(
                """INSERT INTO items(youtube_id,kind,title,reason,source,channel_hint)
              VALUES(?,'video','Course','','owner',?)""",
                [(f"{i:011d}", f"Lab {i // 2}") for i in range(210)],
            )
        self.assertEqual(self.call("get_channel_profile", creator="  lab ")["history"][0]["id"], 1)
        self.assertEqual(self.call("get_channel_profile", creator="Lab")["history"][0]["id"], 1)

    def test_tag_merge_updates_saved_views_and_undo(self):
        specs = [
            {"tag": "Art"},
            {"tags_all": "Art,Demo"},
            {"tags_any": "Art,Arts"},
            {"tags_none": "Art"},
        ]
        for i, spec in enumerate(specs, 1):
            self.owner.post(
                "/views", json={"name": f"View {i}", "kind": "smart", "spec": spec}
            ).raise_for_status()
        self.owner.post("/tags/merge", json={"old": "Art", "new": "Arts"}).raise_for_status()
        expected = [
            {"tag": "Arts"},
            {"tags_all": "Arts,Demo"},
            {"tags_any": "Arts"},
            {"tags_none": "Arts"},
        ]
        for i, spec in enumerate(expected, 1):
            self.assertEqual(self.owner.get(f"/views/{i}").json(), spec)
        self.assertEqual(self.owner.get("/page?tag=Arts").json()["total"], 2)
        self.revert().raise_for_status()
        self.assertEqual(self.owner.get("/views/1").json(), {"tag": "Art"})
        self.assertEqual(self.owner.get("/views/3").json(), {"tags_any": "Art,Arts"})
        self.assertEqual(self.owner.get("/page?tag=Art").json()["total"], 2)

    def test_tag_undo_checks_saved_search_before_reverting_items(self):
        self.owner.post(
            "/views", json={"name": "Search", "kind": "search", "spec": {"tags_all": "Art"}}
        ).raise_for_status()
        self.owner.post("/tags/merge", json={"old": "Art", "new": "Demo"}).raise_for_status()
        spec = self.owner.get("/views/1").json()
        self.assertEqual(spec, {"tags_all": "Demo"})
        self.assertEqual(self.owner.get("/page", params=spec).json()["total"], 2)
        with self.db.connect() as db:
            db.execute("""UPDATE saved_views SET spec='{"tags_all":"Science"}' WHERE id=1""")
        self.assertEqual(self.revert().status_code, 400)
        self.assertEqual(self.owner.get("/page?tag=Demo").json()["total"], 2)
        self.owner.delete("/views/1").raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(self.owner.get("/page?tag=Art").json()["total"], 2)
        self.assertEqual(self.owner.get("/page?tag=Demo").json()["total"], 1)
        self.assertEqual(self.owner.get("/library").json()["views"], [])

    def test_undo_preserves_later_additive_edits(self):
        self.owner.delete("/items/1/tags?tag=Art").raise_for_status()
        self.owner.post("/items/1/tags", json={"tags": ["Science"]}).raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(self.owner.get("/page?tags_all=Art,Science,Demo").json()["total"], 1)
        self.owner.post("/groups", json={"name": "Science"}).raise_for_status()
        self.owner.delete("/groups/1/1").raise_for_status()
        self.call("add_to_group", item_id=1, group_id=2)
        self.revert().raise_for_status()
        self.assertCountEqual(self.db.items(item_id=1)[0]["groups"], [1, 2])

    def test_undo_rejects_conflict_on_removed_key_without_partial_changes(self):
        self.owner.delete("/tags?tag=Art").raise_for_status()
        self.owner.post("/items/1/tags", json={"tags": ["ART"]}).raise_for_status()
        self.assertEqual(self.revert().status_code, 400)
        self.assertEqual(self.owner.get("/page?tag=Art").json()["total"], 1)

    def test_queue_count_and_neighbors_follow_the_media_page(self):
        for kind in ("book", "film", "paper", "tv_show"):
            self.owner.post(
                "/items", json=dict(urls=[], media_type=kind, title=kind, rating=None)
            ).raise_for_status()
        for item in range(1, 7):
            self.owner.post(f"/later/{item}", json={"action": "add"}).raise_for_status()
        page = self.owner.get("/library?later=true&media_type=reading").json()
        self.assertEqual(page["later"], 2)
        first, last = page["items"]
        self.assertFalse(first["later_previous"])
        self.assertFalse(last["later_next"])
        self.assertTrue(first["later_next"])
        self.assertTrue(last["later_previous"])
        self.owner.post(
            "/later/3", json=dict(action="down", media_type="reading")
        ).raise_for_status()
        queue = self.owner.get("/library?later=true").json()
        self.assertEqual(queue["later"], 6)
        self.assertEqual([row["id"] for row in queue["items"]], [1, 2, 5, 4, 3, 6])
        self.assertEqual(
            self.owner.post("/later/3", json=dict(action="up", media_type="film")).status_code, 400
        )

    def test_queue_keyboard_move_across_pages(self):
        self.owner.post(
            "/items", json={"urls": [PAGE + str(i) for i in range(9)], "rating": "neutral"}
        ).raise_for_status()
        for i in range(1, 12):
            self.owner.post(f"/later/{i}", json={"action": "add"}).raise_for_status()
        last = self.owner.get("/page?later=true&size=10").json()["items"][-1]
        self.assertEqual(last["id"], 10)
        self.assertTrue(last["later_next"])
        self.owner.post("/later/10", json={"action": "down"}).raise_for_status()
        first = self.owner.get("/page?later=true&size=10&page=2").json()["items"][0]
        self.assertEqual(first["id"], 10)
        self.assertTrue(first["later_previous"])
        self.owner.post("/later/10", json={"action": "up"}).raise_for_status()
        self.assertEqual(self.owner.get("/page?later=true&size=10").json()["items"][-1]["id"], 10)

    def test_tag_combination_accepts_expanding_casefold(self):
        tag = "Straße " + "x" * 53
        self.owner.post(
            "/items", json={"urls": [PAGE + "/fold"], "tags": [tag], "rating": "like"}
        ).raise_for_status()
        for field in ("tags_all", "tags_any"):
            self.assertEqual(self.owner.get("/page", params={field: tag}).json()["total"], 1)
        self.assertEqual(self.owner.get("/page", params={"tags_none": tag}).json()["total"], 2)

    def test_similar_tags_return_valid_display_names_for_merge(self):
        prefix = "Straße " + "x" * 52
        first, second = prefix + "a", prefix + "B"
        for item, name in enumerate((first, second), 1):
            self.owner.post(f"/items/{item}/tags", json={"tags": [name]}).raise_for_status()
        rows = self.owner.get("/organize", params={"kind": "tags", "q": prefix}).json()
        self.assertEqual(rows[0]["similar"], [second])
        self.owner.post(
            "/tags/merge", json={"old": first, "new": rows[0]["similar"][0]}
        ).raise_for_status()
        self.assertEqual(self.owner.get("/page", params={"tag": second}).json()["total"], 2)

    def test_portable_replacement_removes_private_organizer_records(self):
        for fmt in ("json", "csv"):
            with self.subTest(fmt=fmt):
                item = self.db.items()[0]["id"]
                for kind in ("search", "smart"):
                    self.owner.post(
                        "/views", json={"name": kind, "kind": kind, "spec": {"tag": "Art"}}
                    ).raise_for_status()
                self.owner.post(f"/later/{item}", json={"action": "add"}).raise_for_status()
                self.owner.patch(
                    f"/items/{item}", json={"rating": "dislike" if fmt == "json" else "like"}
                ).raise_for_status()
                before = self.owner.get("/library").json()
                self.assertEqual((len(before["views"]), before["later"]), (2, 1))
                self.assertTrue(self.owner.get("/recycle").json())
                archive = self.owner.get(f"/export/{fmt}").text
                self.owner.post(
                    "/import", json={"mode": "restore", "format": fmt, "text": archive}
                ).raise_for_status()
                after = self.owner.get("/library").json()
                self.assertEqual(after["total"], before["total"])
                self.assertEqual((after["views"], after["later"]), ([], 0))
                self.assertEqual(self.owner.get("/recycle").json(), [])

    def test_long_creator_keys_round_trip_through_profiles_browse_and_views(self):
        for field, value, expected in [
            ("channel", "A" * 246, "name:" + "a" * 246),
            ("channel", "ﬃ" * 5000, "name:" + "ffi" * 5000),
            ("channel_id", "Q" * 5000, "id:" + "Q" * 5000),
        ]:
            with self.subTest(field=field, size=len(value)):
                self.owner.put(
                    "/items/1/details", json={"title": "Lab", "corrections": {field: value}}
                ).raise_for_status()
                [row] = self.owner.get("/organize?kind=channels").json()
                key = row["creator"]
                self.assertEqual(key, expected)
                for path in ("/library", "/page"):
                    page = self.owner.get(path, params={"creator": key})
                    self.assertEqual(page.status_code, 200)
                    self.assertEqual([i["id"] for i in page.json()["items"]], [1])
                profile = self.owner.get("/organize", params={"kind": "creator", "q": key})
                self.assertEqual(profile.status_code, 200)
                self.assertEqual(profile.json(), self.call("get_channel_profile", creator=key))
                self.assertEqual([i["id"] for i in profile.json()["history"]], [1])
                self.owner.post(
                    "/views",
                    json={"kind": "smart", "name": str(len(key)), "spec": {"creator": key}},
                ).raise_for_status()

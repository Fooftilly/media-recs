import json
from unittest.mock import patch

from tests.support import LibraryCase

SHOW = dict(
    provider="TVmaze",
    source_id="20",
    title="Signals",
    created_by="Jo North",
    year=2017,
    network="Telecast",
    tvmaze_poster="/uploads/images/medium_portrait/12/12345.jpg",
)
PICK = dict(
    url="https://www.imdb.com/title/tt1234567/",
    title="Signals",
    media_type="tv_show",
    screen=SHOW,
    reason="Topic match",
)


class ScreenAgentTests(LibraryCase):
    def reject(self, name, **args):
        result = self.rpc("tools/call", name=name, arguments=args)
        self.assertTrue(result.get("isError"), result)

    def test_structured_metadata_on_preview_and_save(self):
        tools = {t["name"]: t for t in self.rpc("tools/list")["tools"]}
        for name in ("check_media_candidates", "recommend_media"):
            self.assertIn("IMDb", tools[name]["description"])
            self.assertIn(
                "screen", tools[name]["inputSchema"]["$defs"]["MediaRecommendation"]["properties"]
            )
        other = dict(
            PICK,
            url="https://example.com/signals",
            screen=dict(SHOW, source_id="21", imdb_id="tt1234567"),
        )
        same = dict(PICK, url="https://example.com/series")
        mobile = dict(PICK, url="https://m.imdb.com/title/tt1234567?ref_=abc", screen=None)
        batch = [PICK, other, same, mobile]
        with (
            patch("tunnel_keys.lookup") as token,
            patch("httpx.AsyncHTTPTransport.handle_async_request") as send,
        ):
            preview = self.call("check_media_candidates", items=batch)["result"]
            self.assertEqual(
                [r["status"] for r in preview], ["eligible", "repeated", "repeated", "repeated"]
            )
            rows = self.call("recommend_media", items=batch)["result"]
            self.assertEqual([r["inserted"] for r in rows], [True, False, False, False])
            item = self.call("get_item", item_id=1)
            self.assertEqual(item["screen"]["imdb_id"], "tt1234567")
            self.assertEqual(item["screen"]["tvmaze_poster"], SHOW["tvmaze_poster"])
            self.assertEqual(item["metadata_status"], "manual")
            self.assertEqual(self.owner.get("/page?query=Telecast").json()["total"], 1)
            token.assert_not_called()
            send.assert_not_called()
        for bad in [
            dict(PICK, media_type="film"),
            dict(PICK, screen=dict(SHOW, imdb_id="tt2345678")),
            dict(PICK, screen=dict(SHOW, watched_episodes=[[1, 1]])),
        ]:
            for name in ("recommend_media", "check_media_candidates"):
                self.reject(name, items=[bad])

    def test_owner_and_archive_bind_imdb_link_before_writing(self):
        bad = dict(SHOW, imdb_id="tt7654321")
        data = dict(
            urls=["https://m.imdb.com/title/tt1234567?ref_=abc"],
            title="Signals",
            rating="like",
            media_type="tv_show",
        )
        self.assertEqual(self.owner.post("/items", json=dict(data, screen=bad)).status_code, 400)
        self.assertFalse(self.db.items())
        self.owner.post("/items", json=dict(data, screen=SHOW)).raise_for_status()
        [saved] = self.db.items()
        self.assertEqual(saved["screen"]["imdb_id"], "tt1234567")
        edit = dict(
            media_type="tv_show",
            title="Edited",
            corrections={},
            screen=bad,
            edit_version=saved["edit_version"],
        )
        self.assertEqual(self.owner.put("/items/1/details", json=edit).status_code, 400)
        self.assertEqual(self.db.items()[0]["title"], "Signals")
        for fmt in ("json", "csv"):
            original = self.owner.get("/export/" + fmt).text
            # Preserve the metadata but change the URL in the incoming archive.
            inconsistent = original.replace("/title/tt1234567", "/title/tt7654321")
            self.assertNotEqual(original, inconsistent)
            for mode in ("restore", "merge"):
                response = self.owner.post(
                    "/import", json=dict(format=fmt, mode=mode, text=inconsistent)
                )
                self.assertEqual(response.status_code, 400, response.text)
                self.assertEqual(self.db.items(), [saved])
        pick = dict(PICK, screen=None, url="https://www.imdb.com/title/tt7654321/")
        self.assertEqual(
            self.call("check_media_candidates", items=[pick])["result"][0]["status"], "eligible"
        )

    def test_saved_screen_topics_are_excluded_before_path_ranking(self):
        def add(number, **fields):
            screen = dict(
                provider="TMDB", tmdb_type="movie", source_id=str(number), title="Signals"
            )
            screen.update(fields)
            self.owner.post(
                "/items",
                json=dict(
                    urls=[],
                    title=f"Network basics {number}",
                    media_type="film",
                    creator="Jo North",
                    rating="like",
                    screen=screen,
                ),
            ).raise_for_status()
            return screen

        # The older eligible title must still fill a slot after five newer matches drop out.
        add(1, overview="Science fiction", genres="Science Fictional")
        for number in range(2, 7):
            match = add(number, genres="Drama, Science Fiction")
        self.assertEqual(len(self.owner.get("/path?topic=network").json()), 5)
        self.owner.post(
            "/rules", json=dict(kind="topic", value="science fiction")
        ).raise_for_status()
        candidate = dict(PICK, media_type="film", screen=match, title="Network basics 6")
        for tool in ("check_media_candidates", "recommend_media"):
            self.assertEqual(
                self.call(tool, items=[candidate])["result"][0]["blocked"], "Excluded topic"
            )
        with self.subTest("saved cards"):
            items = self.owner.get("/page").json()["items"]
            self.assertEqual([row["excluded"] for row in items], ["Excluded topic"] * 5 + [None])
        with self.subTest("learning path"):
            self.assertEqual(
                [row["id"] for row in self.owner.get("/path?topic=network").json()], [1]
            )

    def test_screen_topic_rules_follow_owner_and_agent_edits(self):
        self.call("recommend_media", items=[dict(PICK, screen=None)])
        self.owner.post("/rules", json=dict(kind="topic", value="lost city")).raise_for_status()

        def check(excluded):
            item = self.call("get_item", item_id=1)
            self.assertEqual(item["excluded"], excluded)
            self.assertEqual(item["metadata"].get("title"), "Linked source")
            self.assertEqual(
                [r["id"] for r in self.owner.get("/path?topic=signals").json()],
                [] if excluded else [1],
            )
            return item["edit_version"]

        self.owner.put(
            "/items/1/details",
            json=dict(
                title=PICK["title"],
                media_type="tv_show",
                screen=dict(SHOW, original_title="The Lost City"),
                corrections={"title": "Linked source"},
            ),
        ).raise_for_status()
        version = check("Excluded topic")
        for screen, expected in [
            (SHOW, None),
            (dict(SHOW, title="Lost City"), "Excluded topic"),
            (None, None),
        ]:
            self.call("edit_media", item_id=1, edit_version=version, changes=dict(screen=screen))
            version = check(expected)

    def test_shared_wikidata_id_across_providers_and_localized_titles(self):
        def pair(number):
            qid = f"Q{number}"
            wiki = dict(
                url=f"https://www.wikidata.org/wiki/{qid}",
                media_type="film",
                title=f"A French film {number}",
                reason="Cinema",
                screen=dict(provider="Wikidata", source_id=qid, title=f"A French film {number}"),
            )
            tmdb = dict(
                wiki,
                url=f"https://www.themoviedb.org/movie/{number}",
                title=f"Un film {number}",
                screen=dict(
                    provider="TMDB",
                    tmdb_type="movie",
                    source_id=str(number),
                    title=f"Un film {number}",
                    wikidata_id=qid,
                ),
            )
            return wiki, tmdb

        wiki, tmdb = pair(12345)
        self.owner.post(
            "/items",
            json=dict(
                urls=[],
                media_type="film",
                title=wiki["title"],
                screen=wiki["screen"],
                rating="like",
            ),
        ).raise_for_status()
        # An existing Wikidata record can predate both IMDb and linked Wikidata fields.
        with self.db.transaction() as db:
            db.execute(
                "UPDATE items SET screen=json_remove(screen,'$.wikidata_id','$.imdb_id') WHERE id=1"
            )
        self.assertEqual(
            self.call("check_media_candidates", items=[tmdb])["result"][0]["existing_id"], 1
        )
        self.assertFalse(self.call("recommend_media", items=[tmdb])["result"][0]["inserted"])
        for batch in (pair(12346), pair(12347)[::-1]):
            preview = self.call("check_media_candidates", items=list(batch))["result"]
            self.assertEqual([r["status"] for r in preview], ["eligible", "repeated"])
            saved = self.call("recommend_media", items=list(batch))["result"]
            self.assertEqual([r["inserted"] for r in saved], [True, False])
            self.assertEqual(saved[0]["id"], saved[1]["id"])
        show = dict(
            PICK,
            url="https://www.themoviedb.org/tv/12347",
            screen=dict(provider="TMDB", tmdb_type="tv", source_id="12347", title="Signals"),
        )
        self.assertEqual(
            self.call("check_media_candidates", items=[show])["result"][0]["status"], "eligible"
        )
        self.assertEqual(self.db.items(item_id=1)[0]["rating"], "like")

    def test_undo_agent_edits_preserves_episode_progress_and_unrelated_owner_changes(self):
        self.owner.post(
            "/items",
            json=dict(urls=[], title="Signals", media_type="tv_show", screen=SHOW, rating="like"),
        ).raise_for_status()

        def watch(number):
            self.owner.put(
                "/items/1/episodes",
                json=dict(
                    edit_version=self.db.items()[0]["edit_version"],
                    season=1,
                    episode=number,
                    watched=True,
                ),
            ).raise_for_status()

        watch(1)
        for change in [
            dict(title="Edited title"),
            dict(screen=dict(SHOW, network="Another network")),
        ]:
            self.call(
                "edit_media",
                item_id=1,
                edit_version=self.db.items()[0]["edit_version"],
                changes=change,
            )
        watch(2)
        item = self.db.items()[0]
        self.owner.put(
            "/items/1/details",
            json=dict(
                title=item["title"],
                media_type="tv_show",
                creator="New creator",
                screen=dict(item["screen"], country="France"),
                corrections={},
            ),
        ).raise_for_status()
        records = self.owner.get("/recycle").json()
        self.assertEqual(len(records), 2)
        for record in records:
            self.owner.post(f"/recycle/{record['id']}").raise_for_status()
        [restored] = self.db.items()
        self.assertEqual((restored["title"], restored["creator"]), ("Signals", "New creator"))
        self.assertEqual(restored["screen"]["watched_episodes"], [[1, 1], [1, 2]])
        self.assertEqual(restored["screen"]["network"], SHOW["network"])
        self.assertEqual(restored["screen"]["country"], "France")
        duplicate = self.owner.post(
            "/items",
            json=dict(
                urls=[],
                title="Signals",
                media_type="tv_show",
                creator="New creator",
                screen=SHOW,
                rating=None,
            ),
        )
        self.assertFalse(duplicate.json()[0]["inserted"])

    def test_undo_refuses_conflicting_title_or_loss_of_new_progress(self):
        self.call("recommend_media", items=[dict(PICK, screen=None)])
        self.call("edit_media", item_id=1, edit_version=0, changes=dict(screen=SHOW))
        self.call("edit_media", item_id=1, edit_version=1, changes=dict(title="Edited title"))
        self.owner.put(
            "/items/1/episodes", json=dict(edit_version=2, season=2, episode=3, watched=True)
        ).raise_for_status()
        self.owner.put(
            "/items/1/details", json=dict(title="Owner title", corrections={})
        ).raise_for_status()
        records = self.owner.get("/recycle").json()
        for record in records:
            self.assertEqual(self.owner.post(f"/recycle/{record['id']}").status_code, 400)
        self.assertEqual(self.owner.get("/recycle").json(), records)
        [item] = self.db.items()
        self.assertEqual(item["title"], "Owner title")
        self.assertEqual(item["screen"]["watched_episodes"], [[2, 3]])

    def test_duplicate_provider_id_does_not_override_conflicting_external_ids(self):
        screen = dict(SHOW, imdb_id="tt1234567")
        data = dict(
            urls=["https://example.org/show"],
            media_type="tv_show",
            title="Signals",
            rating="like",
            screen=screen,
        )
        self.owner.post("/items", json=data).raise_for_status()
        bad = dict(screen, imdb_id="tt7654321")
        self.assertEqual(
            self.owner.post("/items", json=dict(data, rating="dislike", screen=bad)).status_code,
            400,
        )
        archive = self.owner.get("/export/json").json()
        archive["items"][0]["screen"] = bad
        response = self.owner.post(
            "/import", json=dict(format="json", mode="merge", text=json.dumps(archive))
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.db.items()[0]["rating"], "like")
        for match in (screen, SHOW):
            self.owner.post("/items", json=dict(data, screen=match)).raise_for_status()

    def test_undo_allows_shared_screen_ids_and_restores_unclaimed_ids(self):
        match = dict(
            provider="TMDB",
            tmdb_type="movie",
            source_id="51",
            title="First",
            imdb_id="tt1234567",
            overview="Original synopsis",
        )
        for path, screen in (("one", dict(match, wikidata_id="Q51")), ("two", match)):
            self.owner.post(
                "/items",
                json=dict(
                    urls=[f"https://example.org/{path}"],
                    media_type="film",
                    screen=screen,
                    title="First",
                    rating="like",
                ),
            ).raise_for_status()
        original = self.db.items(item_id=1)[0]["screen"]
        for change in (dict(overview="New synopsis"), dict(wikidata_id="Q52")):
            version = self.db.items(item_id=1)[0]["edit_version"]
            self.call(
                "edit_media",
                item_id=1,
                edit_version=version,
                changes=dict(screen=dict(match, wikidata_id="Q51") | change),
            )
            [record] = self.owner.get("/recycle").json()
            self.owner.post(f"/recycle/{record['id']}").raise_for_status()
            restored = self.db.items(item_id=1)[0]
            self.assertEqual(restored["screen"], original)
            self.assertEqual(restored["rating"], "like")
            self.assertEqual(len(self.db.items()), 2)

    def test_undo_rejects_a_new_imdb_conflict_even_when_provider_is_unchanged(self):
        self.call(
            "recommend_media",
            items=[
                dict(PICK, url="https://example.org/show", screen=dict(SHOW, imdb_id="tt1234567"))
            ],
        )
        self.call("edit_media", item_id=1, edit_version=0, changes=dict(screen=SHOW))
        self.owner.post(
            "/items",
            json=dict(urls=[PICK["url"]], media_type="tv_show", title="Other", rating=None),
        ).raise_for_status()
        [record] = self.owner.get("/recycle").json()
        self.assertEqual(self.owner.post(f"/recycle/{record['id']}").status_code, 400)
        self.assertIsNone(self.db.items(item_id=1)[0]["screen"]["imdb_id"])
        self.assertEqual(self.owner.get("/recycle").json(), [record])

    def test_undo_rejects_a_screen_identity_claimed_by_another_work(self):
        match = dict(provider="TMDB", tmdb_type="movie", source_id="51", title="First")
        film = dict(
            url="https://example.org/first",
            title="First",
            reason="Topic",
            media_type="film",
            screen=match,
        )
        self.call("recommend_media", items=[film])
        self.call(
            "edit_media",
            item_id=1,
            edit_version=0,
            changes=dict(screen=dict(match, source_id="52")),
        )
        self.call("recommend_media", items=[dict(film, url="https://example.org/another")])
        [record] = self.owner.get("/recycle").json()
        self.assertEqual(self.owner.post(f"/recycle/{record['id']}").status_code, 400)
        self.assertEqual([item["screen"]["source_id"] for item in self.db.items()], ["51", "52"])
        self.assertEqual(self.owner.get("/recycle").json(), [record])

    def test_creator_exclusion_and_title_only_duplicate(self):
        self.owner.post(
            "/items",
            json=dict(
                urls=[],
                media_type="tv_show",
                title="Signals",
                creator="Jo North",
                release_year=2017,
                rating="like",
            ),
        ).raise_for_status()
        self.assertEqual(
            self.call("check_media_candidates", items=[PICK])["result"][0]["status"], "known"
        )
        self.owner.post("/rules", json=dict(kind="channel", value="Jo North")).raise_for_status()
        for name in ("check_media_candidates", "recommend_media"):
            self.assertEqual(
                self.call(name, items=[PICK])["result"][0]["blocked"], "Excluded channel"
            )

    def test_edit_existing_unmatched_entry_then_undo(self):
        self.call("recommend_media", items=[dict(PICK, screen=None)])
        item = self.call("get_item", item_id=1)
        args = dict(item_id=1, edit_version=item["edit_version"])
        for invalid in [
            dict(rating="like"),
            dict(status="watched"),
            dict(user_comment="new"),
            dict(screen=dict(SHOW, imdb_id="tt1111111")),
            dict(screen=dict(SHOW, watched_episodes=[[1, 1]])),
        ]:
            self.reject("edit_media", **args, changes=invalid)
        result = self.call("edit_media", **args, changes=dict(screen=SHOW))
        self.assertGreater(result["edit_version"], args["edit_version"])
        self.reject("edit_media", **args, changes=dict(title="Stale"))
        self.reject("recycle_media", **args)
        updated = self.call("get_item", item_id=1)
        self.assertEqual(updated["screen"]["imdb_id"], "tt1234567")
        self.assertEqual(updated["url"], PICK["url"])
        self.assertEqual(updated["title"], PICK["title"])
        [record] = self.owner.get("/recycle").json()
        self.assertEqual(record["action"], "agent edit")
        self.owner.post(f"/recycle/{record['id']}").raise_for_status()
        self.assertIsNone(self.db.items()[0]["screen"])

    def test_recycled_screen_aliases_stay_blocked_until_owner_decides(self):
        match = dict(provider="TMDB", tmdb_type="movie", source_id="51", title="First")
        film = dict(title="First", media_type="film", reason="Cinema")
        self.owner.post(
            "/items",
            json=dict(
                urls=[PICK["url"]],
                title="First",
                media_type="film",
                rating="like",
                screen=dict(match, wikidata_id="Q51"),
            ),
        ).raise_for_status()
        aliases = [
            dict(film, url="https://m.imdb.com/title/tt1234567?ref_=abc"),
            dict(film, url="https://example.org/movie", screen=match),
            dict(
                film,
                url="https://example.org/wiki",
                screen=dict(provider="Wikidata", source_id="Q51", title="First"),
            ),
            dict(
                film,
                url="https://example.org/imdb",
                screen=dict(match, source_id="52", imdb_id="tt1234567"),
            ),
        ]
        distinct = [
            dict(film, url="https://example.org/unrelated"),
            dict(
                film,
                url="https://example.org/series",
                media_type="tv_show",
                screen=dict(match, tmdb_type="tv"),
            ),
        ]

        def preview(items):
            return [
                row["status"] for row in self.call("check_media_candidates", items=items)["result"]
            ]

        self.assertEqual(preview(aliases), ["known"] * len(aliases))
        self.call("recycle_media", item_id=1, edit_version=0)
        self.assertEqual(preview(aliases + distinct), ["blocked"] * len(aliases) + ["eligible"] * 2)
        rows = self.call("recommend_media", items=aliases)["result"]
        self.assertTrue(all(not r["inserted"] and r["blocked"] == "In recycle bin" for r in rows))
        self.assertFalse(self.db.items())
        [record] = self.owner.get("/recycle").json()
        self.owner.post(f"/recycle/{record['id']}").raise_for_status()
        [restored] = self.db.items()
        self.assertEqual(restored["rating"], "like")
        self.assertEqual(preview(aliases), ["known"] * len(aliases))
        self.call("recycle_media", item_id=1, edit_version=restored["edit_version"])
        [record] = self.owner.get("/recycle").json()
        self.owner.delete(f"/recycle/{record['id']}").raise_for_status()
        for alias in aliases:
            self.assertEqual(preview([alias]), ["eligible"])
        self.assertTrue(self.call("recommend_media", items=aliases[:1])["result"][0]["inserted"])

    def test_recycled_direct_imdb_and_title_only_work_keep_their_identities(self):
        self.owner.post(
            "/items",
            json=dict(urls=[PICK["url"]], media_type="tv_show", title="Signals", rating=None),
        ).raise_for_status()
        self.owner.post(
            "/items",
            json=dict(
                urls=[],
                media_type="book",
                title="The Book",
                creator="A Writer",
                release_year=2000,
                rating=None,
            ),
        ).raise_for_status()
        for item_id in (1, 2):
            self.call("recycle_media", item_id=item_id, edit_version=0)
        book = dict(
            url="https://example.org/book",
            media_type="book",
            title="THE  BOOK",
            creator="a writer",
            release_year=2000,
            reason="Reading",
        )
        items = [
            dict(PICK, url="https://example.org/show", screen=dict(SHOW, imdb_id="tt1234567")),
            book,
            dict(book, release_year=2001, url="https://example.org/other"),
        ]
        preview = self.call("check_media_candidates", items=items)["result"]
        self.assertEqual([r["status"] for r in preview], ["blocked", "blocked", "eligible"])
        saved = self.call("recommend_media", items=items)["result"]
        self.assertEqual([r["inserted"] for r in saved], [False, False, True])

    def test_recycled_youtube_link_remains_blocked_by_video_id(self):
        video = dict(url="https://youtu.be/abcdefghijk", title="Lecture", reason="Topic")
        self.call("recommend_videos", videos=[video])
        self.call("recycle_media", item_id=1, edit_version=0)
        alias = dict(video, url="https://www.youtube.com/watch?v=abcdefghijk&t=30")
        for tool in ("check_candidates", "recommend_videos"):
            [result] = self.call(tool, videos=[alias])["result"]
            self.assertEqual(result["blocked"], "In recycle bin")
        self.assertFalse(self.db.items())

    def test_recycle_survives_history_rotation_and_is_owner_only(self):
        self.call("recommend_media", items=[PICK])
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        self.owner.post("/items/1/tags", json={"tags": ["special"]}).raise_for_status()
        self.owner.post("/later/1", json={"action": "add"}).raise_for_status()
        original = self.call("get_item", item_id=1)
        args = dict(item_id=1, edit_version=original["edit_version"])
        self.assertTrue(self.call("recycle_media", **args)["recycled"])
        self.assertEqual(self.db.items(), [])
        self.reject("get_item", item_id=1)
        for method in ("check_media_candidates", "recommend_media"):
            self.assertEqual(
                self.call(method, items=[PICK])["result"][0]["blocked"], "In recycle bin"
            )
        self.reject("recycle_media", **args)
        with self.db.transaction() as db:
            from organizer import remember

            for n in range(60):
                remember(db, "tag", str(n), {})
        [record] = self.owner.get("/recycle?offset=50").json()
        self.assertEqual(record["action"], "agent delete")
        path = f"/recycle/{record['id']}"
        self.assertEqual(self.agent.delete(path).status_code, 404)
        self.owner.post(path).raise_for_status()
        [restored] = self.owner.get("/page?later=true").json()["items"]
        for field in ["screen", "session_id", "rating", "tags", "url"]:
            self.assertEqual(restored[field], original[field])
        self.reject("recycle_media", **args)
        self.call("recycle_media", item_id=1, edit_version=restored["edit_version"])
        key = self.owner.get("/recycle").json()[0]["id"]
        self.owner.delete(f"/recycle/{key}").raise_for_status()
        self.assertEqual(self.owner.post(f"/recycle/{key}").status_code, 400)
        self.assertFalse(self.db.items())

    def test_restore_after_group_is_permanently_removed(self):
        group = self.owner.post("/groups", json={"name": "Temporary"}).json()
        self.call("recommend_media", items=[PICK], group_id=group["id"])
        self.call("recycle_media", item_id=1, edit_version=0)
        self.owner.delete(f"/groups/{group['id']}").raise_for_status()
        group_record, item_record = self.owner.get("/recycle").json()
        self.owner.delete(f"/recycle/{group_record['id']}").raise_for_status()
        self.owner.post(f"/recycle/{item_record['id']}").raise_for_status()
        self.assertEqual(self.db.items()[0]["groups"], [])

    def test_failed_audit_rolls_back_edits_and_recycling(self):
        self.call("recommend_media", items=[PICK])
        with self.db.transaction() as db:
            db.execute(
                "CREATE TRIGGER stop BEFORE INSERT ON history BEGIN SELECT RAISE(ABORT,'failed'); END"
            )
        self.reject("edit_media", item_id=1, edit_version=0, changes=dict(title="Changed"))
        self.reject("recycle_media", item_id=1, edit_version=0)
        self.assertEqual(self.db.items()[0]["title"], "Signals")
        self.assertFalse(self.owner.get("/recycle").json())

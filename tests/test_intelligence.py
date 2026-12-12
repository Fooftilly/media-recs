import sqlite3
from unittest.mock import patch

import discovery
import metadata
import semantics
from tests.support import PAGE, PICK, LibraryCase


def pick(i, channel, topic, title="Example", **options):
    return dict(
        PICK,
        url=f"https://youtu.be/{i:011d}",
        channel=channel,
        topics=[topic],
        title=title,
        **options,
    )


class DiscoveryTests(LibraryCase):
    def test_limits_and_cooldown(self):
        picks = [
            pick(1, "Lab", "Art", channel_id="UC" + "a" * 22),
            pick(2, "lab", "Nature", channel_id="UC" + "a" * 22),
            pick(3, "Else", "art", channel_id="UC" + "b" * 22),
            pick(4, "Else", "Nature", channel_id="UC" + "b" * 22),
        ]
        opts = dict(channel_limit=1, topic_limit=1, channel_days=1, topic_days=1)
        self.owner.put("/discovery?revision=0", json=opts).raise_for_status()
        self.assertEqual(self.owner.put("/discovery?revision=0", json={}).status_code, 400)
        self.assertEqual(
            [r["blocked"] for r in self.call("check_candidates", videos=picks)["result"]],
            [None, "Channel batch limit", "Topic batch limit", None],
        )
        self.assertEqual(
            [r["inserted"] for r in self.call("recommend_videos", videos=picks)["result"]],
            [True, False, False, True],
        )
        more = [
            pick(5, "lab", "Other", channel_id="UC" + "a" * 22),
            pick(6, "Other", "Art", channel_id="UC" + "c" * 22),
        ]
        self.assertEqual(
            [r["blocked"] for r in self.call("recommend_videos", videos=more)["result"]],
            ["Channel cooldown", "Topic cooldown"],
        )
        with self.db.connect() as db:
            db.execute("UPDATE items SET created=datetime('now','-2 days')")
        self.assertTrue(
            all(r["inserted"] for r in self.call("recommend_videos", videos=more)["result"])
        )

    def test_channel_limit_rejects_partial_identities_before_counting(self):
        self.owner.put("/discovery?revision=0", json={"channel_limit": 1}).raise_for_status()
        channel_id = "UC" + "a" * 22
        picks = [
            pick(1, "Lab", "Art"),
            pick(2, None, "Art", channel_id=channel_id),
            pick(3, "Lab", "Art", channel_id="@Lab"),
            pick(4, "Lab", "Art", channel_id=channel_id),
            pick(5, "Renamed", "Art", channel_id=channel_id),
        ]
        for tool in ("check_candidates", "recommend_videos"):
            rows = self.call(tool, videos=picks)["result"]
            self.assertEqual(
                [r.get("blocked") for r in rows],
                ["Supply channel and a valid channel_id for diversity checks"] * 3
                + [None, "Channel batch limit"],
            )
        self.assertEqual(
            [r["url"] for r in self.db.items()], ["https://www.youtube.com/watch?v=00000000004"]
        )

    def test_channel_cooldown_for_partial_history_and_new_picks(self):
        channel_id = "UC" + "a" * 22
        # Without channel controls, a name-only record is valid history.
        self.assertTrue(
            self.call("recommend_videos", videos=[pick(1, "Lab", "Art")])["result"][0]["inserted"]
        )
        self.owner.put("/discovery?revision=0", json={"channel_days": 1}).raise_for_status()
        picks = [
            pick(2, None, "Art", channel_id=channel_id),
            pick(3, "Lab", "Art", channel_id=channel_id),
        ]
        for tool in ("check_candidates", "recommend_videos"):
            rows = self.call(tool, videos=picks)["result"]
            self.assertEqual(
                [r.get("blocked") for r in rows],
                ["Supply channel and a valid channel_id for diversity checks", "Channel cooldown"],
            )
        with self.db.connect() as db:
            db.execute("UPDATE items SET created=datetime('now','-2 days')")
        for tool in ("check_candidates", "recommend_videos"):
            rows = self.call(tool, videos=picks)["result"]
            self.assertEqual(
                [r.get("blocked") for r in rows],
                ["Supply channel and a valid channel_id for diversity checks", None],
            )

    def test_patterns_evidence_paths_and_minimum_feedback(self):
        self.owner.post(
            "/items", json=dict(urls=[PAGE], title="Blueprint", rating="like")
        ).raise_for_status()
        picks = [
            pick(i, "Lab", "Art", name, inspired_by=[1], preferences_used=["discovery"])
            for i, name in enumerate(["Advanced art", "Art", "Art basics", "Tutorial"], 1)
        ]
        self.call("recommend_videos", videos=picks, strategy="Topic first")
        self.assertEqual(
            self.call("get_item", item_id=2)["evidence"]["likes"][0]["title"], "Blueprint"
        )
        self.assertEqual(
            [r["stage"] for r in self.owner.get("/path?topic=art").json()],
            ["Introductory", "Practice", "Practice", "Advanced"],
        )
        self.assertIsNone(
            self.owner.get("/discovery").json()["evaluation"]["strategy"][0]["percent"]
        )
        self.owner.post(
            "/bulk", json=dict(ids=[2, 3, 4], action="rate", value="like")
        ).raise_for_status()
        self.assertEqual(
            self.owner.get("/discovery").json()["evaluation"]["strategy"][0]["percent"], 100
        )
        with self.db.connect() as db:
            db.execute(
                """UPDATE items SET rating='dislike',feedback='["Poor presentation"]' WHERE id=5"""
            )
        result = self.call("get_taste_analysis")
        self.assertEqual(result["patterns"]["topics"][0]["dislikes"], 0)
        self.assertEqual(
            next(r for r in result["patterns"]["formats"] if r["label"] == "Tutorial")["dislikes"],
            1,
        )
        self.assertFalse(
            self.call("recommend_videos", videos=[pick(7, "Lab", "Art", inspired_by=[5])])[
                "result"
            ][0]["inserted"]
        )

    def test_local_only_cross_vocabulary(self):
        for i, title in enumerate(["automobile", "car", "automobile car", "cheese"]):
            self.owner.post(
                "/items", json=dict(urls=[PAGE + str(i)], rating="like", title=title)
            ).raise_for_status()
        self.assertFalse(self.call("find_similar", item_id=1)["items"])
        self.owner.post("/similarity").raise_for_status()
        self.assertEqual([r["id"] for r in self.call("find_similar", item_id=1)["items"]], [3, 2])
        self.owner.post("/items/1/tags", json={"tags": ["new"]}).raise_for_status()
        self.assertFalse(self.call("find_similar", item_id=1)["items"])
        other = self.call("find_similar", item_id=2)
        self.assertTrue(other["index"]["stale"])
        self.assertEqual(other["items"], [])
        self.owner.delete("/similarity").raise_for_status()
        self.assertFalse(self.owner.get("/discovery").json()["index"]["vectors"])

    def test_corrected_metadata_for_index_and_path(self):
        self.call("recommend_videos", videos=[pick(1, "X", "Art"), pick(2, "Y", "Lab")])
        with self.db.connect() as db:
            db.execute(
                """UPDATE items SET title='',metadata=json_object('title','old'||id),corrections='{"title":"Automobile"}'"""
            )
        self.owner.post("/similarity").raise_for_status()
        self.assertEqual([r["id"] for r in self.call("find_similar", item_id=1)["items"]], [2])
        self.assertEqual(len(self.owner.get("/path?topic=automobile").json()), 2)
        self.assertEqual(self.owner.get("/path?topic=old").json(), [])

    def test_path_keeps_older_likes_in_a_full_stage(self):
        self.call(
            "recommend_videos", videos=[pick(i, "Lab", "Science", f"Lesson {i}") for i in range(6)]
        )
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        self.assertEqual(
            [r["title"] for r in self.owner.get("/path?topic=science").json()],
            ["Lesson 0", "Lesson 5", "Lesson 4", "Lesson 3", "Lesson 2"],
        )

    def test_patterns_keep_creator_identities_and_negative_feedback(self):
        one, two, three = ["UC" + letter * 22 for letter in "abc"]
        with self.db.connect() as db:
            for i, (key, name, rating) in enumerate(
                [
                    (one, "Old name", "like"),
                    (one, "Lab", "like"),
                    (two, "Lab", "dislike"),
                    (three, None, "like"),
                    (None, "My Lab", "like"),
                    (None, " my   LAB ", "like"),
                ]
            ):
                db.execute(
                    """INSERT INTO items(youtube_id,kind,title,reason,source,channel_id_hint,channel_hint,rating,feedback)
                    VALUES(?,'video','A tutorial','','owner',?,?,?,'["Practical examples"]')""",
                    (f"{i:011}", key, name, rating),
                )
        result = self.call("get_taste_analysis")["patterns"]
        self.assertEqual(sorted(r["likes"] for r in result["creators"]), [0, 1, 2, 2])
        self.assertEqual(result["formats"][0]["dislikes"], 1)
        creators = {row["creator"]: row for row in result["creators"]}
        self.assertEqual(len(creators), 4)
        self.assertEqual(creators["id:" + one]["likes"], 2)
        self.assertEqual(creators["id:" + two]["dislikes"], 1)
        self.assertEqual(creators["id:" + three]["likes"], 1)
        self.assertEqual(creators["name:my lab"]["likes"], 2)

    def test_cooldown_uses_corrected_creator_in_preview_and_save(self):
        old, new = "UC" + "a" * 22, "UC" + "b" * 22
        self.call("recommend_videos", videos=[pick(1, "Wrong", "Science", channel_id=old)])
        self.owner.put("/discovery?revision=0", json={"channel_days": 2}).raise_for_status()
        with self.db.connect() as db:
            db.execute(
                "UPDATE items SET corrections=json_object('channel','Actual','channel_id',?)",
                (new,),
            )
        candidates = [
            pick(2, "Wrong", "Art", channel_id=old),
            pick(3, "Actual", "Science", channel_id=new),
        ]
        self.assertEqual(
            [r["status"] for r in self.call("check_candidates", videos=candidates)["result"]],
            ["eligible", "blocked"],
        )
        self.assertEqual(
            [r["inserted"] for r in self.call("recommend_videos", videos=candidates)["result"]],
            [True, False],
        )

    def test_context_feedback_is_not_broad_dislike(self):
        with self.db.connect() as db:
            for i, reasons in enumerate(
                ['["Not right now"]', '["Already familiar"]', '["Not right now","Too long"]']
            ):
                db.execute(
                    """INSERT INTO items(youtube_id,kind,title,reason,source,rating,feedback,
                    channel_hint,metadata) VALUES(?,'video','Tutorial','','owner','dislike',?,
                    'Lab','{"duration_seconds":1200}')""",
                    (f"{i:011d}", reasons),
                )
                db.execute(
                    "INSERT INTO item_tags VALUES(?, 'routing', 'Routing', 'owner')", (i + 1,)
                )
        patterns = self.call("get_taste_analysis")["patterns"]
        for group in ("topics", "creators", "formats", "combinations"):
            self.assertEqual(patterns[group][0]["dislikes"], 0)
            self.assertEqual(patterns[group][0]["other_reason"], 3)
        self.assertEqual(patterns["lengths"][0]["dislikes"], 1)

    def test_learning_path_fills_underrepresented_stages(self):
        with self.db.connect() as db:
            db.executemany(
                """INSERT INTO items(youtube_id,kind,title,reason,source,rating)
                VALUES(?,'video',?,'','owner','like')""",
                [
                    (f"{i:011d}", title)
                    for i, title in enumerate(
                        ["Routing basics", "Advanced routing"] + ["Routing lesson"] * 100
                    )
                ],
            )
        result = self.owner.get("/path?topic=routing").json()
        self.assertEqual(
            [r["stage"] for r in result],
            ["Introductory"] + ["Practice"] * 5 + ["Advanced"],
        )

    def test_corpus_changes_invalidate_surviving_vectors(self):
        for i, title in enumerate(["automobile", "car", "automobile car"]):
            self.owner.post(
                "/items", json=dict(urls=[PAGE + str(i)], title=title, rating="neutral")
            ).raise_for_status()
        self.owner.post("/similarity").raise_for_status()
        self.assertEqual([r["id"] for r in self.call("find_similar", item_id=1)["items"]], [3, 2])
        self.owner.delete("/items/3").raise_for_status()
        result = self.call("find_similar", item_id=1)
        self.assertTrue(result["index"]["stale"])
        self.assertEqual(result["index"]["vectors"], result["index"]["total"])
        self.assertEqual(result["items"], [])
        self.assertEqual(self.owner.get("/similarity/1").json()["items"], [])
        self.owner.post("/similarity").raise_for_status()
        self.assertFalse(self.call("find_similar", item_id=1)["index"]["stale"])
        self.assertEqual(self.call("find_similar", item_id=1)["items"], [])

    def test_large_path_hydrates_only_final_stage_picks(self):
        with self.db.connect() as db:
            db.executemany(
                """INSERT INTO items(youtube_id,kind,title,reason,source)
                VALUES(?,'video',?,'','owner')""",
                [(f"{i:011d}", f"Routing lesson L{i}") for i in range(1000)]
                + [(f"{i:011d}", "Blocked routing basics") for i in range(1000, 1100)],
            )
        self.owner.post("/rules", json={"kind": "topic", "value": "blocked"}).raise_for_status()
        with patch.object(self.db, "items", wraps=self.db.items) as hydrate:
            result = self.owner.get("/path?topic=routing").json()
        self.assertEqual(
            [r["title"] for r in result], [f"Routing lesson L{i}" for i in range(999, 994, -1)]
        )
        self.assertLessEqual(hydrate.call_count, 1)
        self.assertEqual(sum(len(c.kwargs["ids"]) for c in hydrate.call_args_list), 5)

    def test_feedback_analysis_returns_only_top_aggregates_from_sql(self):
        with self.db.connect() as db:
            db.executemany(
                """INSERT INTO items(youtube_id,kind,title,reason,source,channel_hint,rating,metadata)
                VALUES(?,'video','Tutorial','','owner',?,'like',
                       json_object('duration_seconds',720,'description',?))""",
                [(f"{i:011d}", f"Lab {i}", "x" * 4096) for i in range(500)],
            )
            db.execute("INSERT INTO item_tags SELECT id,'tag'||id,'tag'||id,'owner' FROM items")
            db.execute("UPDATE items SET channel_hint='Lab 1' WHERE id=500")
            db.execute(
                """UPDATE items SET rating=NULL, feedback='["Clear explanation"]' WHERE id=499"""
            )
            fetched = []

            def count_rows(cursor, data):
                fetched.append(len(str(data)))
                return sqlite3.Row(cursor, data)

            db.row_factory = count_rows
            result = discovery.analysis(db)
        self.assertEqual(result["reviewed"], 500)
        self.assertEqual(result["feedback"], {"Clear explanation": 1})
        self.assertEqual(result["patterns"]["creators"][0]["likes"], 2)
        self.assertEqual(result["patterns"]["lengths"][0]["likes"], 499)
        for group in ("creators", "topics", "combinations"):
            self.assertEqual(len(result["patterns"][group]), 15)
        self.assertLessEqual(len(fetched), 6 * 15 + 3)
        self.assertLess(max(fetched), 1024)

    def test_similarity_reads_only_ranked_matches(self):
        with self.db.connect() as db:
            db.executemany(
                """INSERT INTO items(youtube_id,kind,title,reason,source)
                VALUES(?,'video',?,'','owner')""",
                [
                    (f"{i:011d}", "Network basics" if i < 15 else f"Unrelated{i}")
                    for i in range(500)
                ],
            )
        self.owner.post("/similarity").raise_for_status()
        with self.db.transaction(write=False) as db:
            reads = []

            def count_rows(cursor, data):
                reads.append(1)
                return sqlite3.Row(cursor, data)

            db.row_factory = count_rows
            with patch.object(self.db, "items", wraps=self.db.items) as hydrate:
                matches = semantics.find(self.db, db, 1, 3)["items"]
        self.assertEqual([r["id"] for r in matches], [15, 14, 13])
        self.assertTrue(all(r["similarity"] == 1 for r in matches))
        self.assertEqual(hydrate.call_count, 1)
        self.assertEqual(len(hydrate.call_args.kwargs["ids"]), 3)
        self.assertLess(len(reads), 25)
        self.owner.delete("/similarity").raise_for_status()
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM embedding_weights").fetchone()[0], 0)

    def test_similarity_tracks_only_effective_index_inputs(self):
        self.call("recommend_videos", videos=[pick(1, "A", "Art"), pick(2, "B", "Art")])
        original = {"title": "Library", "description": "a" * 1600, "view_count": 2}

        def refresh(payload):
            self.owner.post("/items/1/refresh").raise_for_status()
            with patch("metadata.fetch", side_effect=[payload]) as fetch:
                self.assertTrue(metadata.process_one(self.db))
                self.assertEqual(fetch.call_args.args[0]["id"], 1)

        def state():
            with self.db.connect() as db:
                return db.execute("SELECT generation FROM discovery").fetchone()[
                    0
                ], semantics.status(db)

        refresh(original)
        semantics.build(self.db)
        baseline = state()
        for payload in (
            OSError("offline"),
            original,
            dict(original, view_count=3),
            dict(original, description="a" * 1600 + "tail"),
        ):
            refresh(payload)
            self.assertEqual(state(), baseline)
        self.owner.post("/tags/merge", json={"old": "Art", "new": "ART"}).raise_for_status()
        self.assertEqual(state(), baseline)
        self.assertTrue(self.call("find_similar", item_id=1)["items"])
        refresh(dict(original, title="Changed"))
        self.assertTrue(state()[1]["stale"])
        with self.db.connect() as db:
            db.execute("""UPDATE items SET corrections='{"title":"Override"}' WHERE id=1""")
        semantics.build(self.db)
        baseline = state()
        refresh(original)
        self.assertEqual(state(), baseline)
        refresh(dict(original, description="Changed"))
        self.assertTrue(state()[1]["stale"])
        semantics.build(self.db)
        self.owner.post("/tags/merge", json={"old": "ART", "new": "Painting"}).raise_for_status()
        self.assertIsNone(state()[1]["indexed"])

    def test_undo_display_only_tag_rename_keeps_published_similarity(self):
        self.call("recommend_videos", videos=[pick(1, "A", "Routing"), pick(2, "B", "Routing")])
        semantics.build(self.db)

        def snapshot():
            with self.db.connect() as db:
                generation = db.execute("SELECT generation FROM discovery").fetchone()[0]
                matches = semantics.find(self.db, db, 1, 5)
                return (
                    generation,
                    matches["index"],
                    [(r["id"], r["similarity"]) for r in matches["items"]],
                )

        baseline = snapshot()
        self.assertEqual(baseline[1]["vectors"], 2)
        self.assertEqual(baseline[2], [(2, 1.0)])
        self.owner.post("/tags/merge", json={"old": "Routing", "new": "ROUTING"}).raise_for_status()
        self.assertEqual(snapshot(), baseline)
        self.assertEqual(self.db.items()[0]["tags"], ["ROUTING"])
        change = self.owner.get("/recycle").json()[0]
        self.owner.post(f"/recycle/{change['id']}").raise_for_status()
        self.assertEqual(self.db.items()[0]["tags"], ["Routing"])
        self.assertEqual(snapshot(), baseline)

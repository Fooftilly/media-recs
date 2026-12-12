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
            pick(1, "Lab", "Art"),
            pick(2, "lab", "Nature"),
            pick(3, "Else", "art"),
            pick(4, "Else", "Nature"),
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
        more = [pick(5, "lab", "Other"), pick(6, "Other", "Art")]
        self.assertEqual(
            [r["blocked"] for r in self.call("recommend_videos", videos=more)["result"]],
            ["Channel cooldown", "Topic cooldown"],
        )
        with self.db.connect() as db:
            db.execute("UPDATE items SET created=datetime('now','-2 days')")
        self.assertTrue(
            all(r["inserted"] for r in self.call("recommend_videos", videos=more)["result"])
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

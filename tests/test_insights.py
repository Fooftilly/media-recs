from tests.support import PAGE, PICK, VIDEO, LibraryCase


class InsightTests(LibraryCase):
    def test_report_uses_agent_ratings_and_status_independently(self):
        self.owner.post("/items", json={"urls": [PAGE, VIDEO], "rating": "like"}).raise_for_status()
        empty = self.call("get_recommendation_stats")
        self.assertEqual(empty["totals"]["picks"], 0)
        self.assertIsNone(empty["totals"]["like_pct"])
        self.assertEqual(empty["rows"], [])
        group = self.call("create_group", name="Learning")
        picks = [
            dict(
                PICK,
                url=f"https://youtu.be/{i:011d}",
                channel="Lab",
                channel_id="UC" + "A" * 22,
                topics=["Lab", "Demo"],
            )
            for i in range(5)
        ]
        self.call("recommend_videos", videos=picks, group_id=group["id"])
        for i, rating in enumerate(["like", "neutral", "dislike"], 3):
            self.owner.patch(f"/items/{i}", json={"rating": rating}).raise_for_status()
        for i, status in [(3, "watched"), (6, "dismissed")]:
            self.owner.post(
                "/bulk", json={"ids": [i], "action": "status", "value": status}
            ).raise_for_status()
        report = self.owner.get("/insights").json()
        self.assertEqual(report, self.call("get_recommendation_stats"))
        self.assertEqual(len(report["rows"]), 1)
        stats = report["totals"]
        self.assertEqual(
            [
                stats[k]
                for k in ["picks", "rated", "liked", "watched", "dismissed", "awaiting_rating"]
            ],
            [5, 3, 1, 1, 1, 1],
        )
        self.assertEqual(
            [
                stats[k]
                for k in ["like_pct", "rating_pct", "watch_pct", "dismissal_pct", "acceptance_pct"]
            ],
            [33.3, 60, 20, 20, 20],
        )
        self.assertTrue(stats["oldest_pending"])
        tags = self.call(
            "get_recommendation_stats",
            filters={"breakdown": "tag", "group_id": group["id"], "tag": "lab", "channel": "Lab"},
        )
        self.assertEqual(tags["totals"], stats)
        self.assertEqual(
            [(r["label"], r["picks"]) for r in tags["rows"]], [("Demo", 5), ("Lab", 5)]
        )
        self.assertEqual(self.owner.get("/insights?group_id=500").json()["totals"]["picks"], 0)
        self.assertEqual(self.agent.get("/insights").status_code, 404)

    def test_stable_channel_id_months_and_limits(self):
        self.call(
            "recommend_videos",
            videos=[
                dict(
                    PICK, url=f"https://youtu.be/{i * 11}", channel="Name", channel_id="UC" + i * 22
                )
                for i in ["a", "A"]
            ],
        )
        with self.db.connect() as db:
            db.execute("UPDATE items SET created='2002-01-01 12:30:00' WHERE id=1")
        for report in (self.owner.get("/insights").json(), self.call("get_recommendation_stats")):
            self.assertCountEqual(
                [(row["label"], row["channel_id"]) for row in report["rows"]],
                [("Name", "UC" + char * 22) for char in ("a", "A")],
            )
        self.assertEqual(self.owner.get("/insights?days=30").json()["totals"]["picks"], 1)
        report = self.owner.get("/insights?breakdown=month&limit=1").json()
        self.assertEqual(len(report["rows"]), 1)
        self.assertNotEqual(report["rows"][0]["label"], "2002-01")
        self.assertEqual(report["totals"]["picks"], 2)
        self.assertIsNone(report["totals"]["like_pct"])
        for bad in ["days=0", "limit=31", "breakdown=title"]:
            self.assertEqual(self.owner.get("/insights?" + bad).status_code, 422)

    def test_channel_names_without_ids_use_library_normalization(self):
        self.call(
            "recommend_videos",
            videos=[
                dict(PICK, url=f"https://youtu.be/{i:011d}", channel=name)
                for i, name in enumerate(["Café Lab", "Cafe\u0301  LAB"])
            ],
        )
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        self.owner.patch("/items/2", json={"rating": "dislike"}).raise_for_status()
        for report in (self.owner.get("/insights").json(), self.call("get_recommendation_stats")):
            self.assertEqual(len(report["rows"]), 1)
            self.assertEqual(report["rows"][0]["like_pct"], 50.0)

    def test_empty_channel_correction_overrides_hint(self):
        self.call(
            "recommend_videos", videos=[dict(PICK, channel="Hint", channel_id="UC" + "A" * 22)]
        )
        self.owner.put(
            "/items/1/details",
            json={"title": "Example", "corrections": {"channel": "Corrected", "channel_id": ""}},
        ).raise_for_status()
        (row,) = self.owner.get("/insights").json()["rows"]
        self.assertEqual((row["bucket"], row["label"]), ("name:corrected", "Corrected"))
        self.assertIsNone(row["channel_id"])
        self.owner.put(
            "/items/1/details",
            json={"title": "Example", "corrections": {"channel": "", "channel_id": ""}},
        ).raise_for_status()
        (row,) = self.owner.get("/insights").json()["rows"]
        self.assertEqual(row["label"], "Unknown channel")

    def test_long_effective_channel_names_can_filter_reports(self):
        self.call("recommend_videos", videos=[PICK])
        corrected = "Corrected " + "A" * 240
        self.owner.put(
            "/items/1/details",
            json={"title": "Example", "corrections": {"channel": corrected, "channel_id": ""}},
        ).raise_for_status()
        director = "Director " + "B" * 240
        self.call(
            "recommend_media",
            items=[
                {
                    "url": "https://example.org/long-credit-film",
                    "title": "Long Credit Film",
                    "media_type": "film",
                    "reason": "Topic match",
                    "screen": {
                        "provider": "Wikidata",
                        "source_id": "Q182",
                        "title": "Long Credit Film",
                        "director": director,
                        "year": 2020,
                    },
                }
            ],
        )
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        self.owner.patch("/items/2", json={"rating": "dislike"}).raise_for_status()
        report = self.owner.get("/insights").json()
        self.assertCountEqual([row["label"] for row in report["rows"]], [corrected, director])
        for name, liked, disliked in ((corrected, 1, 0), (director, 0, 1)):
            with self.subTest(name=name):
                response = self.owner.get("/insights", params={"channel": name})
                response.raise_for_status()
                filtered = response.json()
                self.assertEqual(
                    filtered, self.call("get_recommendation_stats", filters={"channel": name})
                )
                self.assertEqual(
                    [filtered["totals"][key] for key in ("picks", "liked", "disliked")],
                    [1, liked, disliked],
                )
                self.assertEqual([row["label"] for row in filtered["rows"]], [name])

    def test_period_boundary_uses_one_timestamp(self):
        from insights import Report, recommendation_stats

        self.call("recommend_videos", videos=[PICK])
        with self.db.transaction() as db:
            db.execute("UPDATE items SET created='2026-01-01 00:00:00'")
            clock = iter(["2026-01-01 00:00:00", "2026-01-01 00:00:01"])
            db.create_function("datetime", 2, lambda now, delta: next(clock))
            result = recommendation_stats(db, Report(days=30))
            expired = recommendation_stats(db, Report(days=30))
        self.assertEqual(result["totals"]["picks"], 1)
        self.assertEqual([r["picks"] for r in result["rows"]], [1])
        self.assertEqual(expired["totals"]["picks"], 0)
        self.assertEqual(expired["rows"], [])

    def test_library_statistics_cover_owner_items_and_agent_picks(self):
        group = self.call("create_group", name="Shelf")["id"]
        for title, creator, rating, tags in (
            ("One", "Ivo", "like", ["Novel", "Balkan"]),
            ("Two", "Ivo", "like", ["Novel"]),
            ("Three", "Ana", "dislike", ["Essay"]),
        ):
            body = dict(urls=[], media_type="book", title=title, creator=creator)
            body |= dict(rating=rating, tags=tags, group_id=group if title == "One" else None)
            self.owner.post("/items", json=body).raise_for_status()
        self.call("recommend_videos", videos=[PICK])
        self.owner.post(
            "/bulk", json={"ids": [1], "action": "status", "value": "watched"}
        ).raise_for_status()
        with self.db.connect() as db:
            db.execute("UPDATE items SET created='2020-02-03 04:05:06' WHERE id=3")

        def report(**params):
            return self.owner.get("/insights/library", params=params).raise_for_status().json()

        def brief(rows, key="items"):
            return [(row["label"], row[key]) for row in rows]

        full = report()
        totals = full["totals"]
        self.assertEqual((totals["items"], totals["added_by_owner"]), (4, 3))
        self.assertEqual((totals["liked"], totals["disliked"], totals["unrated"]), (2, 1, 1))
        self.assertEqual((totals["completed"], totals["pending"]), (1, 3))
        self.assertEqual(brief(full["media"]), [("book", 3), ("video", 1)])
        self.assertEqual(full["months"][-1]["label"], "2020-02")
        self.assertEqual(brief(full["creators"], "liked"), [("Ivo", 2)])
        self.assertEqual(brief(full["tags"], "liked"), [("Novel", 2), ("Balkan", 1)])
        # The agent report still counts picks only.
        self.assertEqual(self.owner.get("/insights").json()["totals"]["picks"], 1)
        self.assertEqual(report(days=30)["totals"]["items"], 3)
        self.assertEqual(report(group_id=group)["totals"]["items"], 1)
        self.assertEqual(brief(report(group_id=group)["tags"]), [("Balkan", 1), ("Novel", 1)])
        self.assertEqual(report(group_id=500)["media"], [])
        self.assertEqual(self.owner.get("/insights/library?days=0").status_code, 422)
        self.assertEqual(self.agent.get("/insights/library").status_code, 404)

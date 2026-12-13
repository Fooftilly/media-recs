import json

from tests.support import PAGE, PICK, VIDEO, LibraryCase


class SourceBlockTests(LibraryCase):
    def block(self, value):
        self.owner.post("/rules", json={"kind": "site", "value": value}).raise_for_status()

    def test_site_preview_and_save_check_the_actual_host(self):
        picks = [
            dict(PICK, media_type="article", url=url)
            for url in (
                PAGE,
                "http://News.Example.org.:8000/story",
                "https://notexample.org/article",
                "https://example.org.other.com/?source=example.org",
            )
        ]
        preview = self.call("check_media_candidates", items=picks)["result"]
        self.assertEqual([r["status"] for r in preview], ["eligible"] * 4)
        self.block("https://WWW.Example.org:443/path?private=1#article")
        self.block("EXAMPLE.ORG.")
        [rule] = self.call("get_recommendation_context")["rules"]
        self.assertEqual(rule["value"], "example.org")
        preview = self.call("check_media_candidates", items=picks)["result"]
        self.assertEqual([r["status"] for r in preview], ["blocked"] * 2 + ["eligible"] * 2)
        saved = self.call("recommend_media", items=picks)["result"]
        self.assertEqual([r["inserted"] for r in saved], [False, False, True, True])
        self.assertEqual([r["blocked"] for r in saved[:2]], ["Excluded site"] * 2)
        self.assertEqual(len(self.db.items()), 2)
        self.owner.delete(f"/rules/{rule['id']}").raise_for_status()
        self.assertTrue(self.call("recommend_media", items=picks[:1])["result"][0]["inserted"])

    def test_site_applies_to_saved_items_and_paths_after_restore(self):
        self.owner.post(
            "/items", json={"urls": [PAGE, VIDEO], "tags": ["Routing"], "rating": "like"}
        ).raise_for_status()
        self.assertEqual(len(self.owner.get("/path?topic=routing").json()), 2)
        self.block("example.org")
        archive = self.owner.get("/export/json").json()
        self.owner.post(
            "/import", json={"mode": "restore", "format": "json", "text": json.dumps(archive)}
        ).raise_for_status()
        rows = self.owner.get("/page").json()["items"]
        self.assertEqual(
            {r["kind"]: r["excluded"] for r in rows}, {"video": None, "page": "Excluded site"}
        )
        self.assertEqual(
            [r["id"] for r in self.owner.get("/path?topic=routing").json()],
            [next(r["id"] for r in rows if r["kind"] == "video")],
        )

    def test_youtube_site_covers_video_aliases(self):
        self.block("youtu.be")
        for url in (
            VIDEO,
            "https://www.youtube.com/shorts/abcdefghijk",
            "https://www.youtube-nocookie.com/embed/abcdefghijk",
        ):
            for tool in ("check_candidates", "recommend_videos"):
                row = self.call(tool, videos=[dict(PICK, url=url)])["result"][0]
                self.assertEqual(row["blocked"], "Excluded site")
        self.assertFalse(self.db.items())

    def test_site_validation_and_international_domains(self):
        for value in (
            "*.example.org",
            "com",
            "https://user@example.org/path",
            "ftp://example.org",
            "not a domain",
            "example..org",
            "https:///example.org",
        ):
            with self.subTest(value=value):
                self.assertIn(
                    self.owner.post("/rules", json={"kind": "site", "value": value}).status_code,
                    (400, 422),
                )
        self.assertEqual(
            self.owner.post(
                "/rules", json={"kind": "site", "value": "example.org", "preference": "prefer"}
            ).status_code,
            400,
        )
        self.assertFalse(self.call("preferences")["result"])
        self.block("BÜCHER.example")
        self.block("xn--bcher-kva.example")
        self.assertEqual(len(self.call("preferences")["result"]), 1)
        candidate = dict(PICK, url="https://news.bücher.example/read", media_type="article")
        self.assertEqual(
            self.call("recommend_media", items=[candidate])["result"][0]["blocked"], "Excluded site"
        )

    def test_channel_block_tracks_id_across_renames_and_distinguishes_namesakes(self):
        channel_id = "UC" + "A" * 22
        self.owner.post("/rules", json={"kind": "channel", "value": channel_id}).raise_for_status()
        blocked = dict(PICK, channel="New name", channel_id=channel_id)
        other = dict(
            PICK,
            channel="New name",
            channel_id=channel_id[:-1] + "a",
            url="https://youtu.be/abcdefghijL",
        )
        for tool in ("check_candidates", "recommend_videos"):
            results = self.call(
                tool, videos=[blocked, PICK, dict(PICK, channel_id="invalid"), other]
            )["result"]
            self.assertEqual(results[0]["blocked"], "Excluded channel")
            for row in results[1:3]:
                self.assertIn("valid YouTube channel ID", row["blocked"])
            self.assertFalse(results[3].get("blocked"))
        [saved] = self.db.items()
        self.assertEqual(saved["metadata"]["channel_id"], other["channel_id"])
        self.assertIsNone(saved["excluded"])
        # An ID rule alone does not require a YouTube identity on a web article.
        article = dict(PICK, url=PAGE, media_type="article")
        self.assertTrue(self.call("recommend_media", items=[article])["result"][0]["inserted"])

    def test_padded_channel_ids_on_corrected_and_restored_items(self):
        channel_id = "UC" + "B" * 22
        self.owner.post("/rules", json={"kind": "channel", "value": channel_id}).raise_for_status()
        self.owner.post(
            "/items",
            json={"urls": [VIDEO, VIDEO[:-1] + "L"], "tags": ["routing"], "rating": "like"},
        ).raise_for_status()
        self.owner.put(
            "/items/1/details",
            json={"title": "Routing", "corrections": {"channel_id": " " + channel_id + " "}},
        ).raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["excluded"], "Excluded channel")
        archive = self.owner.get("/export/json").json()
        archive["items"][1]["metadata"] = {"channel_id": "\t" + channel_id + " "}
        self.owner.post(
            "/import", json={"mode": "restore", "format": "json", "text": json.dumps(archive)}
        ).raise_for_status()
        self.assertEqual(
            [r["excluded"] for r in self.owner.get("/page").json()["items"]],
            ["Excluded channel"] * 2,
        )
        self.assertEqual(self.owner.get("/path?topic=routing").json(), [])

    def test_only_supported_site_hosts_offer_shortcuts(self):
        urls = ["https://nas/media", "https://media_server.example.org/a"]
        self.owner.post("/items", json={"urls": urls, "rating": "like"}).raise_for_status()
        self.assertEqual([r["site"] for r in self.owner.get("/page").json()["items"]], [None, None])
        self.block("example.org")
        row = self.db.items(url=urls[1])[0]
        self.assertEqual(row["excluded"], "Excluded site")
        self.assertTrue(row["site_blocked"])
        self.assertIsNone(row["site"])

    def test_youtube_alias_rules_cover_descendants_at_domain_boundaries(self):
        for alias in ("youtube-nocookie.com", "youtu.be"):
            with self.subTest(alias=alias):
                self.block(alias)
                urls = [
                    f"https://news.media.{alias}/article",
                    f"https://not{alias}/article",
                    f"https://{alias}.example/article",
                ]
                picks = [dict(PICK, media_type="article", url=url) for url in urls]
                rows = self.call("check_media_candidates", items=picks)["result"]
                self.assertEqual([r["status"] for r in rows], ["blocked", "eligible", "eligible"])
                self.assertEqual(
                    self.call("recommend_media", items=picks[:1])["result"][0]["blocked"],
                    "Excluded site",
                )
                added = self.owner.post(
                    "/items", json={"urls": urls, "tags": [alias], "rating": "like"}
                )
                added.raise_for_status()
                self.assertEqual(self.db.items(url=urls[0])[0]["excluded"], "Excluded site")
                self.assertEqual(
                    [self.db.items(url=url)[0]["site_blocked"] for url in urls],
                    [True, False, False],
                )
                self.assertEqual(
                    {r["url"] for r in self.owner.get("/path", params={"topic": alias}).json()},
                    set(urls[1:]),
                )

    def test_specific_alias_subdomain_does_not_block_other_youtube_hosts(self):
        self.block("news.youtu.be")
        urls = ["https://media.news.youtu.be/article", "https://news.youtube.com/article", VIDEO]
        rows = self.call(
            "check_media_candidates",
            items=[dict(PICK, media_type="video", url=url) for url in urls],
        )["result"]
        self.assertEqual([r["status"] for r in rows], ["blocked", "eligible", "eligible"])

import json

from fastapi.testclient import TestClient

from tests.support import PICK, VIDEO, LibraryCase


class AccessTests(LibraryCase):
    def test_separate_authority(self):
        for path, method in [
            ("/library", "GET"),
            ("/items/1", "DELETE"),
            ("/groups/1", "DELETE"),
            ("/items/1", "PATCH"),
        ]:
            self.assertEqual(
                self.owner.request(
                    method, path, headers={"Authorization": "Bearer agent"}
                ).status_code,
                401,
            )
        self.assertEqual(self.agent.post("/mcp", headers={"Authorization": ""}).status_code, 401)
        self.assertEqual(
            self.owner.get("/library", headers={"Origin": "https://example.org"}).status_code, 403
        )
        self.assertEqual(
            {tool["name"] for tool in self.rpc("tools/list")["tools"]},
            {
                "lookup",
                "lookup_many",
                "get_capabilities",
                "get_recommendation_context",
                "sample_preferences",
                "create_group",
                "list_groups",
                "list_recommendation_sessions",
                "recommend_videos",
                "recommend_media",
                "check_media_candidates",
                "add_to_group",
                "list_tags",
                "check_candidates",
                "add_tags",
                "search_library",
                "preferences",
                "get_recommendation_stats",
                "get_item",
                "edit_media",
                "recycle_media",
                "list_items",
                "list_saved",
                "get_library_summary",
                "get_library_health",
                "get_taste_analysis",
                "find_similar",
                "get_channel_profile",
                "suggest_organization",
                "get_transcript_excerpt",
            },
        )

    def test_history_failure_rolls_back_mutations_and_preserves_read_results(self):
        self.call("create_group", name="Existing")
        with self.db.connect() as db:
            db.execute("""CREATE TRIGGER reject_history BEFORE INSERT ON history
                          BEGIN SELECT RAISE(ABORT, 'history unavailable'); END""")
        for name, args in [
            ("recommend_videos", {"videos": [PICK]}),
            ("create_group", {"name": "New"}),
        ]:
            result = self.rpc("tools/call", name=name, arguments=args)
            self.assertTrue(result["isError"])
        self.assertEqual(self.db.items(), [])
        self.assertEqual(self.owner.get("/export/json").json()["sessions"], [])
        self.assertEqual(self.call("list_groups")["result"], [{"id": 1, "name": "Existing"}])
        error = self.rpc("tools/call", name="get_item", arguments={"item_id": 123})
        self.assertIn("Unknown item", error["content"][0]["text"])

    def test_rules_and_named_access(self):
        from access import REMOTE_PORT
        from app import agent_app

        remote = self.enterContext(
            TestClient(agent_app(self.db), base_url=f"http://127.0.0.1:{REMOTE_PORT}")
        )
        credential = self.owner.post("/agents", json={"name": "Research"}).json()
        remote.headers.update(
            {
                "Authorization": "Bearer " + credential["token"],
                "Accept": "application/json, text/event-stream",
            }
        )
        self.assertEqual(remote.get("/library").status_code, 404)
        self.assertEqual(
            self.owner.delete(
                "/items/1", headers={"Authorization": remote.headers["Authorization"]}
            ).status_code,
            401,
        )
        self.agent = remote
        for kind, value, pref in [
            ("video", VIDEO, "exclude"),
            ("channel", "Avoid", "exclude"),
            ("topic", "politics", "exclude"),
            ("channel", "Good", "prefer"),
        ]:
            self.owner.post(
                "/rules", json={"kind": kind, "value": value, "preference": pref}
            ).raise_for_status()
        self.assertEqual(len(self.call("preferences")["result"]), 4)
        other = dict(PICK, url="https://youtu.be/abcdefghijK", channel="Good", channel_id="UCabc")
        for candidate in [
            PICK,
            dict(other, channel="Avoid"),
            dict(other, title="Politics today"),
            dict(other, topics=["politics"]),
        ]:
            self.assertIn("blocked", self.call("recommend_videos", videos=[candidate])["result"][0])
        self.assertTrue(self.call("recommend_videos", videos=[other])["result"][0]["inserted"])
        data = self.owner.get("/library").json()
        self.assertEqual(data["items"][0]["agent"], "Research")
        self.assertEqual(data["history"][0]["operation"], "recommend_videos")
        self.assertNotIn(credential["token"], json.dumps(data))
        self.owner.delete("/agents/1").raise_for_status()
        self.assertEqual(remote.post("/mcp", json={}).status_code, 401)

    def test_owner_writes_accept_the_browser_origin_for_the_port(self):
        from unittest.mock import patch

        from app import owner_app

        for port, suffix, rejected in ((80, "", ":8793"), (8793, ":8793", "")):
            with patch("app.OWNER_PORT", port):
                owner = TestClient(
                    owner_app(self.db, "owner"),
                    base_url="http://127.0.0.1" + suffix,
                    headers={"Authorization": "Bearer owner"},
                )
            for origin, status in (
                ("http://127.0.0.1" + suffix, 200),
                ("http://localhost" + suffix, 200),
                ("http://127.0.0.1" + rejected, 403),
                ("https://127.0.0.1" + suffix, 403),
                ("http://example.org" + suffix, 403),
                ("null", 403),
            ):
                with self.subTest(port=port, origin=origin):
                    result = owner.post(
                        "/groups", json={"name": f"{port} {origin}"}, headers={"Origin": origin}
                    )
                    self.assertEqual(result.status_code, status, result.text)

    def test_revocation_between_authorization_and_tool_call(self):
        from unittest.mock import patch

        import access

        issued = self.owner.post("/agents", json={"name": "Remote"}).json()
        self.agent.headers["Authorization"] = "Bearer " + issued["token"]
        authenticate = access.authenticate

        def revoke(library, header):
            name = authenticate(library, header)
            self.owner.delete("/agents/1").raise_for_status()
            self.owner.post("/agents", json={"name": "Remote"}).raise_for_status()
            return name

        with patch("access.authenticate", side_effect=revoke):
            result = self.rpc("tools/call", name="create_group", arguments={"name": "Too late"})
        self.assertTrue(result["isError"])
        self.assertEqual(self.db.groups(), [])

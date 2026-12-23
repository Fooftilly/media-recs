import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import access
import manage
from app import OWNER_PORT, owner_app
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


class RememberedBrowserTests(LibraryCase):
    FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:146.0) Gecko/20100101 Firefox/146.0"

    def remember(self, agent=FIREFOX):
        response = self.owner.post("/browsers", headers={"User-Agent": agent}).raise_for_status()
        return response.json()["token"]

    def request(self, token, method="GET", path="/library", client=None, **kwargs):
        client = client or self.owner
        return client.request(
            method,
            path,
            headers={"Authorization": f"Bearer {token}"} | kwargs.pop("headers", {}),
            **kwargs,
        )

    def test_key_survives_a_restart_and_only_its_digest_is_stored(self):
        token = self.remember()
        self.assertTrue(token.startswith(f"media-owner.{OWNER_PORT}."))
        restarted = TestClient(
            owner_app(self.db, "another startup key"), base_url=f"http://127.0.0.1:{OWNER_PORT}"
        )
        self.assertEqual(self.request("owner", client=restarted).status_code, 401)
        data = self.request(token, client=restarted).raise_for_status().json()
        [browser] = data["browsers"]
        self.assertEqual((browser["name"], browser["current"]), ("Firefox on Linux", True))
        self.assertFalse(self.owner.get("/library").json()["browsers"][0]["current"])
        self.assertEqual((data["agents"], data["companions"], data["captures"]), ([], [], []))
        # Writes work like those of any owner session and name no key in the history.
        self.request(
            token, "POST", "/items", client=restarted, json={"urls": [VIDEO]}
        ).raise_for_status()
        secret = token.rsplit(".", 1)[1]
        with self.db.connect() as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn(secret, dump)
        self.assertIn(access.digest(token), dump)
        for kind in ("json", "csv"):
            exported = self.owner.get(f"/export/{kind}").raise_for_status().text
            self.assertNotIn(secret, exported)
            self.assertNotIn(access.digest(token), exported)

    def test_remembered_and_other_keys_stay_separate(self):
        token = self.remember()
        capture = self.owner.post("/capture/keys", json={"name": "Capture"}).json()["token"]
        companion = self.owner.post(
            "/companion/keys", json={"name": "Companion", "scopes": []}
        ).json()["token"]
        agent = self.owner.post("/agents", json={"name": "Agent"}).json()["token"]
        for other in (capture, companion, agent, token + "x", "media-owner.", ""):
            self.assertEqual(self.request(other).status_code, 401, other)
            self.assertEqual(self.request(other, "POST", "/browsers").status_code, 401)
        self.assertEqual(self.request(token, "POST", "/mcp", self.agent).status_code, 401)
        page = dict(action="preview", url="https://example.org/a", title="A", media_type="article")
        self.assertEqual(self.request(token, "POST", "/capture/page", json=page).status_code, 401)
        video = dict(video_id="abcdefghijk", title="A")
        self.assertEqual(
            self.request(token, "POST", "/companion/videos", json=video).status_code, 401
        )
        # Origin and Host checks come first.
        for headers in ({"Origin": "https://example.org"}, {"Host": "example.org"}):
            self.assertIn(self.request(token, headers=headers).status_code, (400, 403))

    def test_only_a_startup_key_session_can_remember_a_browser(self):
        token = self.remember()
        response = self.request(token, "POST", "/browsers")
        self.assertEqual(response.status_code, 403)
        self.assertIn("owner key", response.json()["detail"])
        self.assertEqual(len(self.owner.get("/library").json()["browsers"]), 1)

    def test_revoked_and_expired_keys_are_rejected_at_once(self):
        token = self.remember()
        [browser] = self.owner.get("/library").json()["browsers"]
        # Routes for other kinds of keys cannot revoke it, and it cannot revoke theirs.
        for path in ("/agents/", "/capture/keys/", "/companion/keys/"):
            self.assertEqual(self.owner.delete(f"{path}{browser['id']}").status_code, 400)
        self.owner.post("/agents", json={"name": "Agent"}).raise_for_status()
        agent = self.owner.get("/library").json()["agents"][0]["id"]
        self.assertEqual(self.owner.delete(f"/browsers/{agent}").status_code, 400)
        self.owner.delete(f"/browsers/{browser['id']}").raise_for_status()
        response = self.request(token)
        self.assertEqual(response.status_code, 401)
        self.assertIn("no longer remembered", response.json()["detail"])

        token = self.remember()
        for age, status in (("-89 days", 200), ("-90 days", 401)):
            with self.db.connect() as db:
                db.execute(
                    "UPDATE credentials SET created=datetime('now',?) WHERE digest LIKE 'owner:%'",
                    (age,),
                )
            self.assertEqual(self.request(token).status_code, status)
        self.assertEqual(self.owner.get("/library").json()["browsers"], [])
        self.remember()
        with self.db.connect() as db:
            count = db.execute("SELECT count(*) FROM credentials WHERE digest LIKE 'owner:%'")
            self.assertEqual(count.fetchone()[0], 1)

    def test_lock_revokes_the_current_browser_only(self):
        first, second = self.remember(), self.remember()
        names = {b["name"] for b in self.owner.get("/library").json()["browsers"]}
        self.assertEqual(names, {"Firefox on Linux", "Firefox on Linux 2"})
        self.request(first, "DELETE", "/browsers/current").raise_for_status()
        self.assertEqual(self.request(first).status_code, 401)
        self.assertEqual(self.request(second).status_code, 200)
        self.assertEqual(self.owner.delete("/browsers/current").status_code, 409)

    def test_a_busy_database_does_not_look_like_a_revoked_key(self):
        token = self.remember()
        with patch("access.remembered_browser", side_effect=sqlite3.OperationalError("locked")):
            self.assertEqual(self.request(token).status_code, 503)
        self.assertEqual(self.request(token).status_code, 200)

    def test_browser_names_use_fixed_labels(self):
        chrome = "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0"
        for agent, name in (
            (self.FIREFOX, "Firefox on Linux"),
            (f"Mozilla/5.0 (Windows NT 10.0) {chrome} Safari/537.36", "Chrome on Windows"),
            (f"Mozilla/5.0 (Windows NT 10.0) {chrome} Safari/537.36 Edg/143.0", "Edge on Windows"),
            (
                f"Mozilla/5.0 (Linux; Android 10; K) {chrome} Mobile Safari/537.36",
                "Chrome on Android",
            ),
            (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15) Version/26.0 Safari/605",
                "Safari on macOS",
            ),
            ("<script>secret</script>", "Browser"),
            ("", "Browser"),
        ):
            self.assertEqual(access.browser_name(agent), name)

    def test_full_restore_forgets_browsers_and_archive_replacement_keeps_them(self):
        token = self.remember()
        archive = self.owner.get("/export/json").raise_for_status().text
        body = {"text": archive, "format": "json", "mode": "restore"}
        self.owner.post("/import", json=body).raise_for_status()
        self.assertEqual(self.request(token).status_code, 200)
        with tempfile.TemporaryDirectory() as folder:
            backup, target = Path(folder) / "backup.sqlite3", Path(folder) / "new.sqlite3"
            with closing(sqlite3.connect(backup)) as copy, self.db.connect() as db:
                db.backup(copy)
            backup.chmod(0o600)
            with manage.staged_restore(target, backup) as staged:
                count = staged.execute("SELECT count(*) FROM credentials").fetchone()[0]
            self.assertEqual(count, 0)

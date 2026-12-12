import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import OWNER_PORT, Library, agent_app, owner_app

VIDEO = "https://youtu.be/abcdefghijk"
WATCH = "https://www.youtube.com/watch?v=abcdefghijk&t=30"
PAGE = "https://example.org/article"
PICK = {"url": VIDEO, "title": "Example", "reason": "Topic match"}


class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Library(Path(tmp.name) / "test.sqlite3")
        self.owner = TestClient(owner_app(self.db, "owner"), base_url=f"http://127.0.0.1:{OWNER_PORT}",
                                headers={"Authorization": "Bearer owner"})
        self.agent = self.enterContext(TestClient(
            agent_app(self.db, "agent"), base_url="http://127.0.0.1:8792",
            headers={"Authorization": "Bearer agent", "Accept": "application/json, text/event-stream"}
        ))

    def rpc(self, method, **params):
        result = self.agent.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                              "method": method, "params": params})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["result"]

    def call(self, tool, **args):
        result = self.rpc("tools/call", name=tool, arguments=args)
        self.assertFalse(result.get("isError"), result)
        return result["structuredContent"]

    def test_separate_authority(self):
        for path, method in [("/library", "GET"), ("/items/1", "DELETE"),
                             ("/groups/1", "DELETE"), ("/items/1", "PATCH")]:
            self.assertEqual(self.owner.request(method, path, headers={
                "Authorization": "Bearer agent"}).status_code, 401)
        self.assertEqual(self.agent.post("/mcp", headers={"Authorization": ""}).status_code, 401)
        self.assertEqual(self.owner.get("/library", headers={"Origin": "https://example.org"}).status_code, 403)
        self.assertEqual({tool["name"] for tool in self.rpc("tools/list")["tools"]},
                         {"lookup", "sample_preferences", "create_group", "list_groups",
                          "recommend_videos", "add_to_group"})

    def test_pending_and_duplicate(self):
        self.call("recommend_videos", videos=[PICK])
        self.assertEqual(self.call("sample_preferences")["result"], [])
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        result = self.call("recommend_videos", videos=[dict(PICK, url=WATCH, title="Change")])
        self.assertFalse(result["result"][0]["inserted"])
        row, = self.call("lookup", url=VIDEO)["result"]
        self.assertEqual((row["title"], row["rating"]), ("Example", "dislike"))
        self.assertEqual(self.call("sample_preferences")["result"], [row])

    def test_groups(self):
        group = self.call("create_group", name="Music")
        self.assertEqual(self.call("create_group", name="music"), group)
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        self.call("add_to_group", group_id=group["id"], item_id=1)
        self.assertEqual(self.call("sample_preferences", group_id=1)["result"][0]["url"], PAGE)
        self.owner.delete("/groups/1").raise_for_status()
        self.assertEqual(self.db.items()[0]["groups"], [])
        self.owner.delete("/items/1").raise_for_status()
        self.assertEqual(self.db.items(), [])

    def test_atomic_import(self):
        for invalid in ["javascript:alert(1)", "https://youtube.com/watch?v=bad", "not a URL"]:
            response = self.owner.post("/items", json={"urls": [PAGE, invalid], "rating": "like"})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.db.items(), [])
        for invalid in [dict(PICK, url=PAGE), dict(PICK, rating="like")]:
            result = self.rpc("tools/call", name="recommend_videos", arguments={"videos": [PICK, invalid]})
            self.assertTrue(result["isError"])
            self.assertEqual(self.db.items(), [])

    def test_balanced_sample(self):
        for rating, urls in [("like", [VIDEO, WATCH, PAGE]), ("neutral", [PAGE+"2"]),
                             ("dislike", [PAGE+"3"])]:
            self.owner.post("/items", json={"urls": urls, "rating": rating}).raise_for_status()
        self.assertEqual(len(self.db.items()), 4)
        rows = self.call("sample_preferences", limit=3)["result"]
        self.assertEqual({r["rating"] for r in rows}, {"like", "neutral", "dislike"})

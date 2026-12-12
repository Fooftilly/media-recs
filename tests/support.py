import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import OWNER_PORT, agent_app, owner_app
from library import Library

VIDEO = "https://youtu.be/abcdefghijk"
WATCH = "https://www.youtube.com/watch?v=abcdefghijk&t=30"
PAGE = "https://example.org/article"
PICK = {"url": VIDEO, "title": "Example", "reason": "Topic match"}


class LibraryCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Library(Path(tmp.name) / "test.sqlite3")
        self.owner = TestClient(
            owner_app(self.db, "owner"),
            base_url=f"http://127.0.0.1:{OWNER_PORT}",
            headers={"Authorization": "Bearer owner"},
        )
        self.agent = self.enterContext(
            TestClient(
                agent_app(self.db, "agent"),
                base_url="http://127.0.0.1:8792",
                headers={
                    "Authorization": "Bearer agent",
                    "Accept": "application/json, text/event-stream",
                },
            )
        )

    def rpc(self, method, **params):
        result = self.agent.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["result"]

    def call(self, tool, **args):
        result = self.rpc("tools/call", name=tool, arguments=args)
        self.assertFalse(result.get("isError"), result)
        return result["structuredContent"]

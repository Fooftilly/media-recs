import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, stdio_client

from library import Library
from tests.support import VIDEO


class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_agent_samples_owner_feedback_over_stdio(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(directory) / "library.sqlite3"
        Library(path).insert(
            [(VIDEO, "Making steel", "")], source="owner", rating="like", tags=["Steelmaking"]
        )
        server = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).resolve().parents[1] / "agents.py")],
            env={"YT_RECS_DB": str(path)},
        )
        async with (
            asyncio.timeout(15),
            stdio_client(server) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            reply = await client.call_tool("sample_preferences", {"tag": "Steelmaking"})
            self.assertFalse(reply.is_error, reply.content)
            rows = reply.structured_content["result"]
            self.assertEqual([(row["kind"], row["rating"]) for row in rows], [("video", "like")])

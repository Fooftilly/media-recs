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
            info = await client.initialize()
            self.assertIn("get_capabilities", info.instructions)
            capabilities = await client.call_tool("get_capabilities", {})
            self.assertFalse(capabilities.is_error, capabilities.content)
            self.assertEqual(capabilities.structured_content["build"], info.server_info.version)
            self.assertEqual(capabilities.structured_content["application"], info.server_info.name)
            reply = await client.call_tool("sample_preferences", {"tag": "Steelmaking"})
            self.assertFalse(reply.is_error, reply.content)
            rows = reply.structured_content["result"]
            self.assertEqual([(row["kind"], row["rating"]) for row in rows], [("video", "like")])
            context = await client.call_tool("get_recommendation_context", {"query": "steel"})
            self.assertFalse(context.is_error, context.content)
            self.assertEqual(context.structured_content["examples"], rows)
            batch = await client.call_tool("lookup_many", {"urls": [VIDEO]})
            self.assertFalse(batch.is_error, batch.content)
            self.assertTrue(batch.structured_content["result"][0]["known"])

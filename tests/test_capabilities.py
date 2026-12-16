import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import tunnel_keys
from tests.support import LibraryCase


class CapabilityTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("tunnel_keys.available", return_value=False))

    def read(self):
        return self.call("get_capabilities")

    def test_running_contract_matches_advertised_schemas(self):
        tools = {t["name"]: t for t in self.rpc("tools/list")["tools"]}
        with (
            patch.object(Path, "read_text", side_effect=AssertionError("checkout changed")),
            patch.object(Path, "read_bytes", side_effect=AssertionError("checkout changed")),
        ):
            info = self.read()
        self.assertEqual(info["application"], "media-recs")
        self.assertEqual(info["schema_version"], Path("schema.version").read_text().strip())
        self.assertRegex(info["build"], r"^dev-[0-9a-f]{16}$")
        self.assertEqual(info["api_version"], 4)
        self.assertEqual(set(info["operations"]), set(tools))
        writes = {
            "recommend_media",
            "recommend_videos",
            "edit_media",
            "recycle_media",
            "add_tags",
            "create_group",
            "add_to_group",
        }
        for name, tool in tools.items():
            operation = info["operations"][name]
            self.assertEqual(operation["read_only"], name not in writes)
            self.assertEqual(operation["read_only"], tool["annotations"]["readOnlyHint"])
            self.assertEqual(operation["arguments"], list(tool["inputSchema"]["properties"]))
        for tool, model, field in (
            ("recommend_media", "MediaRecommendation", "recommend_media"),
            ("check_media_candidates", "MediaRecommendation", "recommend_media"),
            ("recommend_videos", "Recommendation", "recommend_videos"),
            ("edit_media", "AgentChanges", "edit_media"),
            ("recommend_media", "ScreenMatch", "screen"),
            ("recommend_media", "PaperMatch", "paper"),
            ("check_media_candidates", "PaperMatch", "paper"),
            ("edit_media", "PaperMatch", "paper"),
            ("recommend_media", "MusicMatch", "music"),
            ("check_media_candidates", "MusicMatch", "music"),
            ("edit_media", "MusicMatch", "music"),
            ("recommend_media", "BookMatch", "book"),
            ("check_media_candidates", "BookMatch", "book"),
            ("edit_media", "BookMatch", "book"),
            ("edit_media", "ScreenMatch", "screen"),
            ("recommend_media", "Season", "season"),
            ("recommend_media", "SessionDetails", "session"),
        ):
            definition = tools[tool]["inputSchema"]["$defs"][model]
            self.assertEqual(info["fields"][field], list(definition["properties"]))
        schema = tools["recommend_media"]["inputSchema"]["$defs"]
        self.assertEqual(
            info["media_types"], schema["MediaRecommendation"]["properties"]["media_type"]["enum"]
        )
        self.assertEqual(
            set(info["providers"]),
            set(schema["ScreenMatch"]["properties"]["provider"]["enum"])
            | {
                schema[provider]["properties"]["provider"]["const"]
                for provider in ("BookMatch", "PaperMatch", "MusicMatch")
            },
        )
        self.assertNotIn("watched_episodes", info["fields"]["screen"])
        self.assertIn("permanent_delete", info["permissions"]["owner_only"])
        self.assertIn("progress", info["permissions"]["owner_only"])
        self.assertEqual(
            info["permissions"]["requires_owner_request_and_edit_version"],
            ["edit_media", "recycle_media"],
        )

    def test_tmdb_reports_configuration_without_unlocking_or_testing_connectivity(self):
        with (
            patch("tunnel_keys.available", return_value=True),
            patch("tunnel_keys.subprocess.run") as run,
            patch("tunnel_keys.lookup") as lookup,
        ):
            for groups, expected in (
                ([[], []], "not_configured"),
                ([["/private"], []], "configured"),
                ([[], ["/locked"]], "configured"),
                ([["/one"], ["/two"]], "ambiguous"),
            ):
                run.return_value = subprocess.CompletedProcess(
                    [], 0, json.dumps(dict(type="aoao", data=groups)).encode()
                )
                providers = self.read()["providers"]
                self.assertEqual(providers["TMDB"]["configuration"], expected)
                self.assertEqual(providers["TVmaze"]["configuration"], "not_required")
                self.assertEqual(providers["Wikidata"]["configuration"], "not_required")
                self.assertTrue(
                    all(p["connectivity"] == "not_verified" for p in providers.values())
                )
            run.side_effect = subprocess.TimeoutExpired("private command", 1)
            self.assertEqual(self.read()["providers"]["TMDB"]["configuration"], "unavailable")
            self.assertEqual(run.call_count, 5)
            for call in run.call_args_list:
                command = call.args[0]
                self.assertEqual(command[0], tunnel_keys.BUSCTL)
                self.assertIn("SearchItems", command)
                self.assertEqual(command[-1], "tmdb")
                self.assertEqual(call.kwargs["timeout"], 1)
            lookup.assert_not_called()

    def test_offline_bounded_audited_and_no_owner_data(self):
        issued = self.owner.post("/agents", json={"name": "PrivateReader"}).json()
        self.agent.headers["Authorization"] = "Bearer " + issued["token"]
        self.owner.post(
            "/items",
            json=dict(urls=[], media_type="book", title="PrivateTitle", creator="PrivateAuthor"),
        ).raise_for_status()
        before = self.owner.get("/export/json").json()
        with (
            patch("socket.socket.connect", side_effect=AssertionError("network")),
            patch.dict(os.environ, {"YT_RECS_DB": "/private/owner.sqlite3"}),
            patch("tunnel_keys._matches", return_value=["/private/service"]),
        ):
            reply = self.rpc("tools/call", name="get_capabilities", arguments={})
        self.assertFalse(reply.get("isError"), reply)
        self.assertEqual(json.loads(reply["content"][0]["text"]), reply["structuredContent"])
        data = json.dumps(reply)
        self.assertLess(len(data), 12000)
        for private in (
            issued["token"],
            "PrivateReader",
            "PrivateTitle",
            "PrivateAuthor",
            "/private",
            str(self.db.path),
            str(Path.cwd()),
        ):
            self.assertNotIn(private, data)
        self.assertEqual(self.owner.get("/export/json").json(), before)
        with self.db.connect() as db:
            self.assertEqual(
                [tuple(row) for row in db.execute("SELECT agent,operation,outcome FROM history")],
                [("PrivateReader", "get_capabilities", "ok")],
            )

    def test_live_settings_and_similarity_without_building(self):
        initial = self.read()
        self.assertEqual(initial["providers"]["TMDB"]["configuration"], "unavailable")
        self.assertEqual(initial["similarity"], "disabled")
        self.assertEqual(initial["automatic_metadata"], "enabled")
        self.owner.patch("/settings", json=dict(automatic=False)).raise_for_status()
        self.owner.post("/similarity").raise_for_status()
        empty = self.read()
        self.assertEqual(empty["automatic_metadata"], "disabled")
        self.assertEqual(empty["similarity"], "empty")
        self.assertEqual(empty["build"], initial["build"])

        def add(title):
            self.owner.post(
                "/items", json=dict(urls=[], title=title, media_type="book")
            ).raise_for_status()

        add("Networking fundamentals")
        add("Networking technologies")
        self.owner.post("/similarity").raise_for_status()
        self.assertEqual(self.read()["similarity"], "ready")
        add("Networking Essentials")
        with patch("semantics.build", side_effect=AssertionError("unexpected rebuild")):
            self.assertEqual(self.read()["similarity"], "stale")
            self.assertTrue(self.call("find_similar", item_id=1)["index"]["stale"])
            self.owner.delete("/similarity").raise_for_status()
            self.assertEqual(self.read()["similarity"], "disabled")

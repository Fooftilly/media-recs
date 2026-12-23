import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import capture
from tests.support import PAGE, VIDEO, LibraryCase

PATH = "/capture/page"
KEYS = "/capture/keys"
PAGE_DATA = dict(url=PAGE, title="A reading", media_type="article")
ORIGIN = "moz-extension://1b4cca70-0069-4f94-837a-08367cb61ff1"


class CaptureTests(LibraryCase):
    def issue(self):
        return (
            self.owner.post(KEYS, json=dict(name="My Firefox")).raise_for_status().json()["token"]
        )

    def setUp(self):
        super().setUp()
        self.token = self.issue()
        self.headers = {"Authorization": "Bearer " + self.token, "Origin": ORIGIN}

    def post(self, action="save", **data):
        return self.owner.post(
            PATH, headers=self.headers, json=PAGE_DATA | dict(action=action) | data
        )

    def test_captures_are_not_reported_as_mcp_calls(self):
        def last():
            return self.owner.get("/connection").json()["last_operation"]

        self.post("preview").raise_for_status()
        self.post().raise_for_status()
        self.assertIsNone(last())
        self.call("list_groups")
        self.post(url=PAGE + "/next", title="Another reading").raise_for_status()
        self.assertEqual(last()["operation"], "list_groups")
        # The same prefixes must never hide a real tool.
        for tool in self.rpc("tools/list")["tools"]:
            self.assertFalse(tool["name"].startswith(("browser_", "capture_")), tool["name"])

    def test_capture_key_scope_origins_and_revocation(self):
        for origin in (
            "https://example.org",
            "null",
            "moz-extension://fake.example.org",
            "chrome-extension://" + 32 * "a" + ".example.org",
        ):
            self.assertEqual(
                self.owner.post(
                    PATH,
                    headers=self.headers | {"Origin": origin},
                    json=dict(PAGE_DATA, action="preview"),
                ).status_code,
                403,
            )
        for path, name in (("/companion/keys", "YT"), ("/agents", "AI")):
            token = self.owner.post(path, json=dict(name=name)).json()["token"]
            self.assertEqual(
                self.owner.post(
                    PATH,
                    headers={"Authorization": "Bearer " + token},
                    json=dict(PAGE_DATA, action="save"),
                ).status_code,
                401,
            )
        self.assertEqual(
            self.owner.post(PATH, json=dict(PAGE_DATA, action="save")).status_code, 401
        )
        auth = {"Authorization": self.headers["Authorization"]}
        self.assertEqual(self.owner.get("/library", headers=auth).status_code, 401)
        self.assertEqual(self.agent.post("/mcp", headers=auth).status_code, 401)
        for path in ("/items", "/companion/videos", "/companion/action", KEYS):
            self.assertEqual(self.owner.post(path, headers=auth, json={}).status_code, 401)
        summary = self.owner.get("/library").json()
        [key] = summary["captures"]
        self.assertEqual([r["name"] for r in summary["agents"]], ["AI"])
        self.assertEqual([r["name"] for r in summary["companions"]], ["YT"])
        self.assertNotIn(self.token, str(summary))
        self.assertNotIn(self.token, self.owner.get("/export/json").text)
        self.assertEqual(
            self.owner.delete(KEYS + "/" + str(key["id"]), headers={"Origin": ORIGIN}).status_code,
            403,
        )
        self.owner.delete(KEYS + "/" + str(key["id"])).raise_for_status()
        self.assertEqual(self.post().status_code, 401)
        self.assertFalse(self.db.items())

    def test_recheck_after_revoke_and_reissue(self):
        original = capture.authenticate

        def revoked(library, header):
            name = original(library, header)
            self.owner.delete(KEYS + "/1").raise_for_status()
            self.issue()
            return name

        with patch("capture.authenticate", side_effect=revoked):
            self.assertEqual(self.post().status_code, 401)
        self.assertFalse(self.db.items())

    def test_preview_retry_and_defaults(self):
        self.assertEqual(self.post("preview").json(), {"result": "new"})
        self.assertFalse(self.db.items())
        self.headers["Origin"] = "chrome-extension://" + "a" * 32
        saved = self.post().raise_for_status()
        self.assertNotIn("access-control-allow-origin", saved.headers)
        self.assertEqual(saved.json(), dict(result="saved", id=1))
        [item] = self.db.items()
        self.assertEqual(
            (item["source"], item["status"], item["rating"]), ("owner", "pending", None)
        )
        self.assertEqual(item["metadata_status"], "queued")
        self.assertEqual(
            self.post(tags=["Extra"], status="watched").json(), dict(result="existing", id=1)
        )
        self.assertEqual(self.db.items(), [item])
        self.assertNotIn(PAGE, str(self.owner.get("/library").json()["history"]))

    def test_preserves_agent_feedback_and_aliases(self):
        pick = dict(
            PAGE_DATA,
            reason="A match",
            identity=dict(sources=[dict(role="publisher", url=PAGE + "2")]),
        )
        self.call("recommend_media", items=[pick])
        self.owner.patch("/items/1", json=dict(rating="like")).raise_for_status()
        before = self.db.items()
        for action in ("preview", "save"):
            result = self.post(
                action, url=PAGE + "2", title="Replacement", tags=["Wrong"], status="watched"
            )
            self.assertEqual(result.json(), dict(result="existing", id=1))
        self.assertEqual(self.db.items(), before)

    def test_probable_title_only_match_requires_explicit_choice(self):
        self.assertEqual(self.post("preview").json(), {"result": "new"})
        self.owner.post(
            "/items",
            json=dict(title="A READING", urls=[], media_type="article", creator="A. Author"),
        ).raise_for_status()
        for action in ("preview", "save"):
            self.assertEqual(self.post(action).json(), dict(result="possible", matches=[1]))
        self.assertEqual(len(self.db.items()), 1)
        self.assertEqual(
            self.post(separate_from=[1], tags=["Topic"], status="in_progress").json(),
            dict(result="saved", id=2),
        )
        [item] = self.db.items(url=PAGE)
        self.assertEqual((item["status"], item["tags"]), ("in_progress", ["Topic"]))

    def test_provider_matches_and_disambiguation(self):
        screen = dict(
            provider="TMDB", source_id="24", tmdb_type="tv", title="Example", imdb_id="tt1234567"
        )
        self.owner.post(
            "/items", json=dict(urls=[], media_type="tv_show", title="Example", screen=screen)
        ).raise_for_status()
        self.owner.post(
            "/items",
            json=dict(urls=[], media_type="book", title="A book", identity=dict(isbn="0306406152")),
        ).raise_for_status()
        for url, typ, expected in [
            ("https://www.imdb.com/title/tt1234567/?ref_=abc", "film", 1),
            ("https://www.themoviedb.org/tv/24-example?language=fr", "tv_show", 1),
            ("https://openlibrary.org/isbn/9780306406157", "book", 2),
        ]:
            self.assertEqual(
                self.post(url=url, media_type=typ).json(), dict(result="existing", id=expected)
            )
        movie = "https://www.themoviedb.org/movie/24"
        self.assertEqual(self.post(url=movie, media_type="film").json()["result"], "saved")
        self.assertEqual(
            self.post(url=movie + "-slug", media_type="film").json()["result"], "existing"
        )
        self.assertEqual(
            self.post(url=movie + "/videos", media_type="film").json()["result"], "possible"
        )
        self.assertEqual(len(self.db.items()), 3)

    def test_concurrent_saves_and_atomic_failure(self):
        barrier = Barrier(2)

        def save(url):
            barrier.wait()
            return self.post(url=url, media_type="paper").json()["result"]

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(
                pool.map(save, ["https://doi.org/10.1234/ABC", "https://dx.doi.org/10.1234/abc"]),
                ["existing", "saved"],
            )
        self.assertEqual(len(self.db.items()), 1)
        with self.db.connect() as db:
            db.execute(
                "CREATE TRIGGER fail_audit BEFORE INSERT ON history BEGIN SELECT RAISE(ABORT,'no audit'); END"
            )
        self.assertEqual(self.post(title="Other").status_code, 409)
        self.assertEqual(len(self.db.items()), 1)

    def test_reject_non_page_and_extra_fields(self):
        for url in (
            VIDEO,
            "https://m.youtube.com/",
            "https://studio.youtube.com/channel/abc",
            "file:///tmp/image",
            "https://user:pass@example.org/",
        ):
            self.assertIn(self.post(url=url).status_code, (400, 422))
        for change in (
            dict(rating="like"),
            dict(source="agent"),
            dict(screen={}),
            dict(tags=["bad,tag"]),
            dict(title=" "),
            dict(status="x"),
        ):
            self.assertIn(self.post(**change).status_code, (400, 422))
        self.assertFalse(self.db.items())

    def test_installable_archive_contains_no_key_or_background_access(self):
        result = self.owner.get(
            "/assets/media-capture.zip", headers={"Authorization": ""}
        ).raise_for_status()
        with zipfile.ZipFile(io.BytesIO(result.content)) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["manifest_version"], 3)
            self.assertEqual(set(manifest["permissions"]), {"activeTab", "storage"})
            self.assertEqual(manifest["host_permissions"], ["http://127.0.0.1/*"])
            self.assertFalse(
                {"background", "content_scripts", "optional_host_permissions"} & manifest.keys()
            )
            self.assertIn(manifest["action"]["default_popup"], z.namelist())
            for name in z.namelist():
                self.assertNotIn(self.token.encode(), z.read(name))

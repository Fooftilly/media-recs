from unittest.mock import patch

from fastapi.testclient import TestClient

import access
import companion
import manage
from app import owner_app
from library import Library
from tests.support import PICK, VIDEO, LibraryCase

SAVE = "/companion/videos"
KEYS = "/companion/keys"
BODY = {"video_id": "abcdefghijk", "title": "Practical networking"}


class CompanionTests(LibraryCase):
    def setUp(self):
        super().setUp()
        result = self.owner.post(KEYS, json={"name": "Firefox"})
        result.raise_for_status()
        self.key = result.json()["token"]
        self.headers = {"Authorization": "Bearer " + self.key}

    def test_owner_save_persists_across_restarts_and_respects_pause(self):
        self.assertTrue(self.key.startswith(f"yt-recs.{access.OWNER_PORT}."))
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        restarted = TestClient(
            owner_app(Library(self.db.path), "new-owner"), base_url=str(self.owner.base_url)
        )
        saved = restarted.post(
            SAVE, headers={**self.headers, "Origin": "https://www.youtube.com"}, json=BODY
        )
        self.assertEqual(saved.json(), {"inserted": True})
        self.assertNotIn("access-control-allow-origin", saved.headers)
        self.assertEqual(saved.headers["cache-control"], "no-store")
        (item,) = self.db.items(url=VIDEO)
        self.assertEqual(
            (item["source"], item["rating"], item["status"]), ("owner", None, "pending")
        )
        self.assertEqual((item["title"], item["metadata_status"]), (BODY["title"], "queued"))
        self.assertEqual(self.owner.get("/queue").json()["manual"], 0)
        self.assertEqual(
            self.call("search_library", query="practical")["result"][0]["id"], item["id"]
        )
        data = self.owner.get("/library").json()
        self.assertEqual([k["name"] for k in data["companions"]], ["Firefox"])
        self.assertEqual(data["agents"], [])
        self.assertNotIn(self.key, str(data))
        self.assertNotIn(self.key, self.owner.get("/export/json").text)

    def test_duplicate_keeps_owner_feedback_and_recommendation(self):
        self.call("recommend_videos", videos=[PICK])
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        self.owner.put("/items/1/comment", json={"user_comment": "Keep this"}).raise_for_status()
        self.owner.post(
            "/bulk", json={"action": "status", "value": "dismissed", "ids": [1]}
        ).raise_for_status()
        before = self.db.items()
        self.assertEqual(
            self.owner.post(SAVE, json=BODY, headers=self.headers).json(), {"inserted": False}
        )
        self.assertEqual(before, self.db.items())
        event = self.owner.get("/library").json()["history"][0]
        self.assertEqual(
            (event["agent"], event["operation"], event["outcome"]),
            ("Firefox", "save_video", "existing"),
        )

    def test_browser_keys_only_allow_one_operation_and_can_be_revoked(self):
        mcp = self.owner.post("/agents", json={"name": "Reader"}).json()["token"]
        mcp_headers = {"Authorization": "Bearer " + mcp}
        self.assertEqual(self.owner.get("/library", headers=mcp_headers).status_code, 401)
        for method, path in [
            ("GET", "/library"),
            ("POST", KEYS),
            ("POST", "/items"),
            ("DELETE", KEYS + "/1"),
        ]:
            self.assertEqual(
                self.owner.request(method, path, headers=self.headers).status_code, 401
            )
        self.assertEqual(self.agent.post("/mcp", headers=self.headers).status_code, 401)
        self.assertEqual(self.agent.post(SAVE, json=BODY).status_code, 404)
        for token in ["", "owner", mcp, "yt-recs.invalid"]:
            self.assertEqual(
                self.owner.post(
                    SAVE, json=BODY, headers={"Authorization": "Bearer " + token}
                ).status_code,
                401,
            )
        self.assertEqual(
            self.owner.post(
                KEYS, headers={"Origin": "https://www.youtube.com"}, json={"name": "Bad"}
            ).status_code,
            403,
        )
        overview = self.owner.get("/library").json()
        (browser,) = overview["companions"]
        (agent,) = overview["agents"]
        self.assertEqual(self.owner.delete(f"/agents/{browser['id']}").status_code, 400)
        self.assertEqual(self.owner.delete(f"{KEYS}/{agent['id']}").status_code, 400)
        self.owner.delete(f"{KEYS}/{browser['id']}").raise_for_status()
        self.assertEqual(self.owner.post(SAVE, headers=self.headers, json=BODY).status_code, 401)
        self.assertEqual(self.db.items(), [])

    def test_validate_video_and_rollback_on_failed_history(self):
        for change in [
            dict(video_id=VIDEO),
            dict(video_id="bad"),
            dict(video_id="abcdefghijk\n"),
            dict(title="x" * 251),
            dict(rating="like"),
            dict(status="watched"),
        ]:
            self.assertEqual(
                self.owner.post(SAVE, headers=self.headers, json={**BODY, **change}).status_code,
                422,
            )
        with self.db.connect() as db:
            db.execute("""CREATE TRIGGER fail_history BEFORE INSERT ON history
                BEGIN SELECT RAISE(ABORT,'failed'); END""")
        self.assertEqual(self.owner.post(SAVE, headers=self.headers, json=BODY).status_code, 409)
        self.assertEqual(self.db.items(), [])

    def test_revoked_before_insert_is_rechecked_in_the_write_transaction(self):
        check = companion.authenticate

        def revoke(library, header):
            name = check(library, header)
            access.revoke(library, 1, companion=True)
            access.issue(library, name, companion=True)
            return name

        with patch("companion.authenticate", side_effect=revoke):
            self.assertEqual(
                self.owner.post(SAVE, headers=self.headers, json=BODY).status_code, 401
            )
        self.assertEqual(self.db.items(), [])

    def test_backup_restore_removes_browser_credentials(self):
        path = self.db.path.with_suffix(".backup")
        manage.backup(self.db, path)
        manage.restore(self.db, path)
        self.assertEqual(self.owner.get("/library").json()["companions"], [])
        self.assertEqual(self.owner.post(SAVE, headers=self.headers, json=BODY).status_code, 401)

    def test_separate_grants_and_saved_only_updates(self):
        def issue(*scopes):
            token = self.owner.post(KEYS, json=dict(name="-".join(scopes), scopes=scopes)).json()[
                "token"
            ]
            return {"Authorization": "Bearer " + token}

        def act(headers, action, **values):
            return self.owner.post(
                "/companion/action",
                headers=headers,
                json=dict(video_id=BODY["video_id"], action=action, **values),
            )

        reader = issue("status")
        self.assertEqual(act(reader, "status").json(), {"saved": False, "rated": False})
        self.assertEqual(act(self.headers, "status").status_code, 403)
        self.assertEqual(act(reader, "details").status_code, 403)
        writer = issue("rate", "tag", "group")
        self.assertEqual(act(writer, "rate", rating="like").status_code, 404)
        self.owner.post(SAVE, headers=self.headers, json=BODY).raise_for_status()
        self.assertEqual(act(reader, "status").json(), {"saved": True, "rated": False})
        self.owner.post("/groups", json={"name": "Demo"}).raise_for_status()
        self.owner.put(
            "/items/1/comment", json={"user_comment": "Useful", "edit_version": 0}
        ).raise_for_status()
        act(writer, "rate", rating="like").raise_for_status()
        act(writer, "tag", tags=["Study"]).raise_for_status()
        act(writer, "group", group="Demo").raise_for_status()
        self.assertEqual(act(writer, "details").status_code, 403)
        self.assertEqual(act(writer, "watched").status_code, 403)
        self.assertEqual(
            act(issue("details"), "details").json(), {"rating": "like", "comment": "Useful"}
        )
        progress = issue("progress")
        self.assertEqual(
            act(progress, "resume").json(), {"seconds": 0, "revision": 0, "item_id": 1}
        )
        self.assertEqual(act(progress, "progress", item_id=1, seconds=91).status_code, 409)
        act(progress, "progress", item_id=1, seconds=91, revision=0).raise_for_status()
        self.assertEqual(
            act(progress, "progress", item_id=1, seconds=83, revision=0).status_code, 409
        )
        self.assertEqual(
            act(progress, "progress", item_id=1, seconds=0, revision=0).status_code, 409
        )
        self.assertEqual(act(progress, "progress", item_id=1, seconds=0).status_code, 409)
        self.assertEqual(
            act(progress, "resume").json(), {"seconds": 91, "revision": 1, "item_id": 1}
        )
        self.assertEqual(act(reader, "resume").status_code, 403)
        act(issue("watched"), "watched").raise_for_status()
        row = self.db.items()[0]
        self.assertEqual((row["status"], row["tags"], row["groups"]), ("watched", ["Study"], [1]))
        self.assertEqual(self.owner.get("/connection").json()["last_operation"], None)
        self.owner.delete("/items/1").raise_for_status()
        self.owner.post(
            "/recycle/" + str(self.owner.get("/recycle").json()[0]["id"])
        ).raise_for_status()
        self.assertEqual(
            act(progress, "resume").json(), {"seconds": 91, "revision": 2, "item_id": 1}
        )
        path = self.db.path.with_suffix(".backup")
        manage.backup(self.db, path)
        manage.restore(self.db, path)
        self.assertEqual(act(progress, "resume").status_code, 401)
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM browser_grants").fetchone()[0], 0)

    def test_quick_rating_requires_permission_and_preserves_existing_links(self):
        def act(headers, **body):
            return self.owner.post("/companion/action", headers=headers, json=body)

        def grant(name, scopes):
            key = self.owner.post(KEYS, json={"name": name, "scopes": scopes}).json()["token"]
            return {"Authorization": "Bearer " + key}

        writer = grant("ratings", ["rate", "tag"])
        status = grant("visibility", ["status"])
        search = grant("labels", ["tag_suggestions"])
        rate = dict(BODY, action="save_rate", rating="neutral")
        self.assertEqual(act(self.headers, **rate).status_code, 403)
        self.assertEqual(act(status, **rate).status_code, 403)
        self.assertEqual(self.db.items(), [])
        act(writer, **rate).raise_for_status()
        target = dict(video_id=BODY["video_id"])
        self.assertEqual(
            act(status, action="status", **target).json(), {"saved": True, "rated": True}
        )
        self.assertEqual(self.db.items()[0]["rating"], "neutral")
        act(writer, action="tag", tags=["Routing", "DNS"], **target).raise_for_status()
        act(writer, **dict(rate, title="Replacement", rating="dislike")).raise_for_status()
        (item,) = self.db.items()
        self.assertEqual(
            (item["title"], item["rating"], item["tags"]),
            (BODY["title"], "dislike", ["DNS", "Routing"]),
        )
        self.assertEqual(act(writer, action="tag_suggestions", prefix="ro").status_code, 403)
        self.assertEqual(
            act(search, action="tag_suggestions", prefix="RO").json(), {"tags": ["Routing"]}
        )
        self.assertEqual(act(search, action="tag_suggestions", prefix=" ").status_code, 422)
        self.assertEqual(act(search, action="tag", tags=["Hidden"], **target).status_code, 403)
        with self.db.connect() as db:
            db.execute(
                """CREATE TRIGGER no_rating BEFORE INSERT ON history WHEN NEW.operation='browser_save_rate' BEGIN SELECT RAISE(ABORT,'offline'); END"""
            )
        self.assertEqual(act(writer, **dict(rate, video_id="12345678901")).status_code, 409)
        self.assertEqual(len(self.db.items()), 1)

    def test_progress_is_bound_to_video_lifetime_including_recycle_and_portable_restore(self):
        token = self.owner.post(KEYS, json={"name": "Tracking", "scopes": ["progress"]}).json()[
            "token"
        ]
        headers = {"Authorization": "Bearer " + token}

        def action(op, **fields):
            return self.owner.post(
                "/companion/action",
                headers=headers,
                json=dict(video_id=BODY["video_id"], action=op, **fields),
            )

        def resume():
            return action("resume").json()

        def write(position, seconds):
            return action(
                "progress",
                item_id=position["item_id"],
                revision=position["revision"],
                seconds=seconds,
            )

        self.owner.post(SAVE, headers=self.headers, json=BODY).raise_for_status()
        initial = resume()
        self.owner.delete("/items/1").raise_for_status()
        change = self.owner.get("/recycle").json()[0]
        self.owner.post(f"/recycle/{change['id']}").raise_for_status()
        self.assertEqual(write(initial, 930).status_code, 409)
        write(resume(), 900).raise_for_status()
        old = resume()
        self.owner.delete("/items/1").raise_for_status()
        self.owner.post(SAVE, headers=self.headers, json=BODY).raise_for_status()
        write(resume(), 5).raise_for_status()
        write(resume(), 10).raise_for_status()
        new = resume()
        self.assertEqual(new["revision"], old["revision"])
        self.assertNotEqual(new["item_id"], old["item_id"])
        self.assertEqual(write(old, 930).status_code, 409)
        self.assertEqual(write(old, 0).status_code, 409)
        self.assertEqual(resume(), new)
        archive = self.owner.get("/export/json").text
        self.owner.post(
            "/import", json=dict(mode="restore", format="json", text=archive)
        ).raise_for_status()
        restored = resume()
        self.assertNotEqual(restored["item_id"], new["item_id"])
        self.assertEqual(write(new, 930).status_code, 409)
        self.assertEqual(resume(), restored)

    def test_deferred_completion_cannot_follow_recycled_or_replaced_video(self):
        def key(scope):
            token = self.owner.post(KEYS, json={"name": scope, "scopes": [scope]}).json()["token"]
            return {"Authorization": "Bearer " + token}

        watched, progress = key("watched"), key("progress")

        def action(headers, op, **fields):
            return self.owner.post(
                "/companion/action",
                headers=headers,
                json=dict(video_id=BODY["video_id"], action=op, **fields),
            )

        def target():
            response = action(watched, "watch_target")
            response.raise_for_status()
            self.assertEqual(set(response.json()), {"item_id", "revision"})
            return response.json()

        def stale(previous):
            self.assertEqual(action(watched, "complete", **previous).status_code, 409)
            self.assertEqual(self.db.items()[0]["status"], "pending")

        self.owner.post(SAVE, headers=self.headers, json=BODY).raise_for_status()
        self.assertEqual(action(watched, "resume").status_code, 403)
        self.assertEqual(action(progress, "watch_target").status_code, 403)
        self.assertEqual(action(watched, "complete").status_code, 422)
        before = target()
        self.assertEqual(action(progress, "complete", **before).status_code, 403)
        self.owner.delete("/items/1").raise_for_status()
        change = self.owner.get("/recycle").json()[0]
        self.owner.post(f"/recycle/{change['id']}").raise_for_status()
        stale(before)
        after_undo = target()
        self.assertEqual(before["item_id"], after_undo["item_id"])
        self.assertNotEqual(before["revision"], after_undo["revision"])

        # The reset succeeds, but the item changes before status is written.
        reset = action(progress, "progress", seconds=0, **after_undo).json()
        old = {k: reset[k] for k in ("item_id", "revision")}
        self.owner.delete("/items/1").raise_for_status()
        self.owner.post(SAVE, headers=self.headers, json=BODY).raise_for_status()
        for seconds in (5, 10):
            action(progress, "progress", seconds=seconds, **target()).raise_for_status()
        replacement = target()
        self.assertEqual(old["revision"], replacement["revision"])
        self.assertNotEqual(old["item_id"], replacement["item_id"])
        stale(old)
        self.assertEqual(action(progress, "resume").json()["seconds"], 10)

        archive = self.owner.get("/export/json").text
        self.owner.post(
            "/import", json=dict(mode="restore", format="json", text=archive)
        ).raise_for_status()
        stale(replacement)
        action(watched, "complete", **target()).raise_for_status()
        self.assertEqual(self.db.items()[0]["status"], "watched")

    def test_completion_clears_position_and_invalidates_delayed_progress_atomically(self):
        def key(scope):
            token = self.owner.post(KEYS, json={"name": scope, "scopes": [scope]}).json()["token"]
            return {"Authorization": "Bearer " + token}

        def act(headers, action, **fields):
            return self.owner.post(
                "/companion/action",
                headers=headers,
                json=dict(video_id=BODY["video_id"], action=action, **fields),
            )

        watched, progress = key("watched"), key("progress")
        self.owner.post(SAVE, headers=self.headers, json=BODY).raise_for_status()
        initial = act(watched, "watch_target").json()
        act(progress, "progress", seconds=900, **initial).raise_for_status()
        target = act(watched, "watch_target").json()
        with self.db.connect() as db:
            db.execute("""CREATE TRIGGER fail_status BEFORE UPDATE OF status ON items
                BEGIN SELECT RAISE(ABORT,'failed'); END""")
        self.assertEqual(act(watched, "complete", **target).status_code, 409)
        self.assertEqual(act(progress, "resume").json(), dict(target, seconds=900))
        self.assertEqual(self.db.items()[0]["status"], "pending")
        with self.db.connect() as db:
            db.execute("DROP TRIGGER fail_status")
        act(watched, "complete", **target).raise_for_status()
        after = dict(target, revision=target["revision"] + 1, seconds=0)
        self.assertEqual(act(progress, "resume").json(), after)
        self.assertEqual(self.db.items()[0]["status"], "watched")
        self.assertEqual(act(progress, "progress", seconds=915, **target).status_code, 409)
        self.assertEqual(act(watched, "complete", **target).status_code, 409)
        self.assertEqual(act(progress, "resume").json(), after)

        # A manual status change is independent of playback.
        replay = act(watched, "watch_target").json()
        act(progress, "progress", seconds=30, **replay).raise_for_status()
        act(watched, "watched").raise_for_status()
        self.assertEqual(act(progress, "resume").json()["seconds"], 30)

    def test_repeated_rating_keeps_the_open_comment_version(self):
        token = self.owner.post(KEYS, json={"name": "Ratings", "scopes": ["rate"]}).json()["token"]

        def rate(action, rating):
            self.owner.post(
                "/companion/action",
                headers={"Authorization": "Bearer " + token},
                json=dict(video_id=BODY["video_id"], action=action, rating=rating),
            ).raise_for_status()

        def comment(version):
            return self.owner.put(
                "/items/1/comment", json={"user_comment": "Draft", "edit_version": version}
            )

        rate("save_rate", "like")
        version = self.db.items()[0]["edit_version"]
        rate("rate", "like")
        rate("save_rate", "like")
        self.assertEqual(self.db.items()[0]["edit_version"], version)
        comment(version).raise_for_status()
        version = self.db.items()[0]["edit_version"]
        rate("rate", "neutral")
        self.assertEqual(comment(version).status_code, 409)

    def test_browser_permission_editor_checks_previous_grants_and_key_type(self):
        def action(**payload):
            return self.owner.post("/companion/action", headers=self.headers, json=payload)

        path = KEYS + "/1/permissions"
        update = dict(previous=[], scopes=["rate", "block_channel"])
        self.assertEqual(action(action="permissions").json(), {"name": "Firefox", "scopes": []})
        self.assertEqual(self.owner.put(path, headers=self.headers, json=update).status_code, 401)
        self.owner.post("/agents", json={"name": "Reader"}).raise_for_status()
        self.assertEqual(self.owner.put(KEYS + "/2/permissions", json=update).status_code, 404)
        block = dict(action="block_channel", channel_id="UC" + "a" * 22)
        self.assertEqual(action(**block).status_code, 403)
        version = self.owner.get("/queue").json()["overview_version"]
        self.owner.put(path, json=update).raise_for_status()
        self.assertGreater(self.owner.get("/queue").json()["overview_version"], version)
        self.assertEqual(self.owner.put(path, json=update).status_code, 409)
        self.assertEqual(action(action="permissions").json()["scopes"], ["block_channel", "rate"])
        self.assertEqual(action(action="block_channel", channel_id="By name").status_code, 422)
        action(**block).raise_for_status()
        action(**block).raise_for_status()
        self.assertEqual(self.db.items(), [])
        [rule] = self.owner.get("/library").json()["rules"]
        self.assertEqual(
            (rule["kind"], rule["value"], rule["preference"]),
            ("channel", block["channel_id"], "exclude"),
        )
        rate = dict(action="save_rate", video_id=BODY["video_id"], rating="like")
        action(**rate).raise_for_status()
        self.owner.put(path, json=dict(previous=update["scopes"], scopes=[])).raise_for_status()
        self.assertEqual(action(**rate).status_code, 403)
        self.assertEqual(action(**block).status_code, 403)
        self.owner.post(SAVE, headers=self.headers, json=BODY).raise_for_status()

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import manage
from tests.support import PAGE, LibraryCase

BOOK = dict(unit="page", position=18, total=340, edition="Second edition")
COURSE = dict(unit="lesson", position=4, total=None, edition="Winter 2026")


class WorkProgressTests(LibraryCase):
    def setUp(self):
        super().setUp()
        for record in (
            dict(urls=[], media_type="book", title="Networks", release_year=2024, rating="like"),
            dict(urls=[PAGE], media_type="course", title="Routing"),
        ):
            self.owner.post("/items", json=record).raise_for_status()

    def put(self, value, version=0, item=1, kind=None):
        return self.owner.put(
            f"/items/{item}/progress",
            json=dict(
                edit_version=version,
                media_type=kind or ("book" if item == 1 else "course"),
                progress=value,
            ),
        )

    def undo(self, response):
        return self.owner.post(f"/recycle/{response.json()['undo_id']}")

    def test_continue_and_agent_read_only(self):
        for i, value in enumerate((BOOK, COURSE), 1):
            self.put(value, item=i).raise_for_status()
            self.assertEqual(self.call("get_item", item_id=i)["progress"], value)
            self.assertTrue(
                self.rpc(
                    "tools/call",
                    name="edit_media",
                    arguments=dict(item_id=i, edit_version=1, changes=dict(progress=None)),
                )["isError"]
            )
            self.assertEqual(self.agent.put(f"/items/{i}/progress", json={}).status_code, 404)
        for rows in (
            self.owner.get("/page?continue_view=next").json()["items"],
            self.call("list_saved", view="next")["items"],
        ):
            self.assertEqual(
                [(i["id"], i["progress"], i["status"]) for i in rows],
                [(2, COURSE, "in_progress"), (1, BOOK, "in_progress")],
            )
        self.assertEqual(self.db.items(item_id=1)[0]["rating"], "like")
        self.assertIsNone(self.db.items(item_id=2)[0]["rating"])

    def test_validation_and_no_partial_archive_write(self):
        for changes in (
            dict(position=-1),
            dict(position=True),
            dict(position=341),
            dict(total=0),
            dict(total=1_000_001),
            dict(unit="percent"),
            dict(unit="percent", total=None, position=101),
            dict(position=1.1),
            dict(edition="a" * 121),
            dict(unknown=1),
        ):
            self.assertEqual(self.put(dict(BOOK, **changes)).status_code, 422)
        self.assertEqual(self.put(COURSE).status_code, 400)
        self.assertEqual(self.put(BOOK, item=2).status_code, 400)
        self.assertEqual(self.put(BOOK, kind="paper").status_code, 409)
        self.put(BOOK).raise_for_status()
        baseline = self.db.items()
        for progress in (dict(BOOK, position=350), BOOK):
            data = self.owner.get("/export/json").json()
            data["items"][-1]["progress"] = progress
            for mode in ("restore", "merge"):
                self.assertEqual(
                    self.owner.post(
                        "/import", json=dict(text=json.dumps(data), format="json", mode=mode)
                    ).status_code,
                    400,
                )
                self.assertEqual(self.db.items(), baseline)

    def test_correction_reset_and_undo_preserve_later_feedback(self):
        original = self.put(BOOK)
        edit = self.put(dict(BOOK, position=11), 1)
        edit.raise_for_status()
        self.assertEqual(self.undo(original).status_code, 400)
        self.assertEqual(self.put(None, 1).status_code, 409)
        clear = self.put(None, 2)
        clear.raise_for_status()
        self.assertIsNone(self.db.items(item_id=1)[0]["progress"])
        self.owner.patch("/items/1", json=dict(rating="neutral")).raise_for_status()
        self.undo(clear).raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["progress"]["position"], 11)
        self.undo(edit).raise_for_status()
        self.undo(original).raise_for_status()
        [row] = self.db.items(item_id=1)
        self.assertEqual(
            (row["progress"], row["status"], row["rating"]), (None, "pending", "neutral")
        )

    def test_completion_manual_and_stale_undo(self):
        self.put(dict(unit="percent", position=0), item=2).raise_for_status()
        self.assertEqual(self.db.items(item_id=2)[0]["status"], "pending")
        done = self.put(dict(unit="percent", position=100), 1, 2)
        self.assertEqual(self.db.items(item_id=2)[0]["status"], "in_progress")
        self.owner.post(
            "/bulk", json=dict(ids=[2], action="status", value="watched")
        ).raise_for_status()
        self.assertEqual(self.undo(done).status_code, 400)
        self.put(dict(unit="module", position=5, total=6), 3, 2).raise_for_status()
        self.assertEqual(self.db.items(item_id=2)[0]["status"], "watched")

    def test_edition_and_course_changes_require_reset(self):
        for item, value, changes in [
            (1, BOOK, dict(release_year=2025)),
            (2, COURSE, dict(title="New course")),
        ]:
            self.put(value, item=item).raise_for_status()
            self.assertEqual(self.put(dict(value, edition="New"), 1, item).status_code, 400)
            self.assertTrue(
                self.rpc(
                    "tools/call",
                    name="edit_media",
                    arguments=dict(item_id=item, edit_version=1, changes=changes),
                )["isError"]
            )
            body = dict(title="Networks", corrections={}, edit_version=1)
            body.update(changes)
            path = f"/items/{item}/details"
            self.assertEqual(self.owner.put(path, json=body).status_code, 400)
            cleared = self.put(None, 1, item)
            self.owner.put(path, json=dict(body, edit_version=2)).raise_for_status()
            self.assertEqual(self.undo(cleared).status_code, 400)
            self.assertIsNone(self.db.items(item_id=item)[0]["progress"])

    def test_two_writers_cannot_overwrite_one_another(self):
        barrier = Barrier(2)

        def save(position):
            barrier.wait()
            return self.put(dict(BOOK, position=position))

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(save, [17, 19]))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        winner = next(i for i, r in enumerate(responses) if r.status_code == 200)
        self.assertEqual(self.db.items(item_id=1)[0]["progress"]["position"], [17, 19][winner])

    def test_backups_archives_and_recycling(self):
        self.put(BOOK).raise_for_status()
        saved = self.put(COURSE, item=2)
        saved.raise_for_status()
        file = Path(self.owner.post("/backups").json()["path"])
        self.call("recycle_media", item_id=2, edit_version=1)
        self.assertEqual(len(self.db.items()), 1)
        manage.restore(self.db, file)
        self.assertEqual(self.db.items(item_id=2)[0]["progress"], COURSE)
        self.undo(saved).raise_for_status()
        self.put(COURSE, self.db.items(item_id=2)[0]["edit_version"], 2).raise_for_status()
        for fmt in ("json", "csv"):
            archive = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(mode="restore", format=fmt, text=archive)
            ).raise_for_status()
            self.assertEqual(
                {r["media_type"]: r["progress"] for r in self.db.items()},
                {"book": BOOK, "course": COURSE},
            )

import json
import sqlite3
from datetime import date, timedelta

from library import Library
from tests.support import PICK, LibraryCase

TODAY = date.today().isoformat()


class FinishedTests(LibraryCase):
    def add(self, title, **fields):
        body = {"urls": [], "media_type": "book", "title": title, **fields}
        [row] = self.owner.post("/items", json=body).raise_for_status().json()
        return row["id"]

    def item(self, key):
        return self.owner.get(f"/items/{key}").raise_for_status().json()

    def state(self, key):
        item = self.item(key)
        return item["status"], item["finished"]

    def status(self, value, *ids):
        body = {"ids": list(ids), "action": "status", "value": value}
        return self.owner.post("/bulk", json=body).raise_for_status().json()

    def set_date(self, key, value, version=None):
        version = self.item(key)["edit_version"] if version is None else version
        return self.owner.put(
            f"/items/{key}/finished", json={"edit_version": version, "finished": value}
        )

    def undo(self, receipt):
        return self.owner.post(f"/recycle/{receipt['undo_id']}")

    def unknown(self, key):
        """Match an item that was completed before dates were recorded."""
        with self.db.connect() as db:
            db.execute("UPDATE items SET status='watched',finished=NULL WHERE id=?", (key,))

    def test_completion_records_a_date_and_undo_restores_it(self):
        first, second = self.add("First"), self.add("Second")
        self.assertEqual(self.state(first), ("pending", None))
        receipt = self.status("watched", first, second)
        self.assertEqual(self.state(first), ("watched", TODAY))
        self.undo(receipt).raise_for_status()
        self.assertEqual(self.state(second), ("pending", None))

        self.status("watched", first)
        self.set_date(first, "2020-02-29").raise_for_status()
        # Completing it again keeps the date. Leaving the status removes it until Undo.
        self.status("watched", first, second)
        self.assertEqual(self.state(first), ("watched", "2020-02-29"))
        receipt = self.status("in_progress", first)
        self.assertEqual(self.state(first), ("in_progress", None))
        self.undo(receipt).raise_for_status()
        self.assertEqual(self.state(first), ("watched", "2020-02-29"))

    def test_undo_never_invents_a_date(self):
        item = self.add("Old")
        self.unknown(item)
        self.status("watched", item)
        self.assertEqual(self.state(item), ("watched", None))
        receipt = self.status("pending", item)
        self.undo(receipt).raise_for_status()
        self.assertEqual(self.state(item), ("watched", None))

    def test_owner_corrects_and_clears_a_date(self):
        item = self.add("Book")
        self.assertEqual(self.set_date(item, TODAY).status_code, 400)
        self.status("watched", item)
        version = self.item(item)["edit_version"]
        receipt = self.set_date(item, "2021-03-04").raise_for_status().json()
        self.assertEqual(self.set_date(item, "2021-03-05", version).status_code, 409)
        self.undo(receipt).raise_for_status()
        self.assertEqual(self.state(item), ("watched", TODAY))
        self.set_date(item, None).raise_for_status()
        self.assertEqual(self.state(item), ("watched", None))
        # A later change to the date blocks Undo of an earlier one.
        older = self.set_date(item, "2021-03-04").raise_for_status().json()
        self.set_date(item, "2022-03-04").raise_for_status()
        self.assertEqual(self.undo(older).status_code, 400)
        tomorrow = (date.today() + timedelta(1)).isoformat()
        for value, code in ((tomorrow, 400), ("2021-02-30", 422), ("soon", 422)):
            self.assertEqual(self.set_date(item, value).status_code, code, value)
        self.assertEqual(self.set_date(500, TODAY, 0).status_code, 400)

    def test_database_rejects_impossible_dates(self):
        item = self.add("Book")
        with self.assertRaises(sqlite3.IntegrityError), self.db.connect() as db:
            db.execute("UPDATE items SET finished=? WHERE id=?", (TODAY, item))
        self.status("watched", item)
        for value in ("2021-02-30", "yesterday", "2021-03"):
            with self.assertRaises(sqlite3.IntegrityError), self.db.connect() as db:
                db.execute("UPDATE items SET finished=? WHERE id=?", (value, item))

    def test_companion_and_capture_record_dates(self):
        self.call("recommend_videos", videos=[PICK])
        scopes = ["watched", "status"]
        key = self.owner.post("/companion/keys", json={"name": "YouTube", "scopes": scopes})
        headers = {"Authorization": "Bearer " + key.raise_for_status().json()["token"]}
        body = {"action": "watched", "video_id": "abcdefghijk"}
        self.owner.post("/companion/action", headers=headers, json=body).raise_for_status()
        self.assertEqual(self.state(1), ("watched", TODAY))
        self.unknown(1)
        self.owner.post("/companion/action", headers=headers, json=body).raise_for_status()
        self.assertEqual(self.state(1), ("watched", None))
        key = self.owner.post("/capture/keys", json={"name": "Capture"}).json()["token"]
        for status, expected in (("watched", TODAY), ("in_progress", None)):
            page = dict(action="save", title=status, media_type="article", status=status)
            page["url"] = "https://example.org/" + status
            saved = self.owner.post(
                "/capture/page", headers={"Authorization": "Bearer " + key}, json=page
            )
            item = saved.raise_for_status().json()["id"]
            self.assertEqual(self.state(item), (status, expected))

    def test_sort_and_filter(self):
        ids = [self.add(name) for name in ("Early", "Late", "Unknown", "Pending")]
        early, late, unknown, pending = ids
        self.status("watched", early, late)
        self.set_date(early, "2024-05-06").raise_for_status()
        self.set_date(late, "2025-01-02").raise_for_status()
        self.unknown(unknown)

        def found(**params):
            page = self.owner.get("/page", params=params).raise_for_status().json()
            return [item["id"] for item in page["items"]]

        self.assertEqual(found(sort="Finished"), [late, early, pending, unknown])
        self.assertEqual(found(date_field="finished", since="2025-01-02"), [late])
        self.assertEqual(found(date_field="finished", until="2025-01-01"), [early])
        year = {"date_field": "finished", "since": "2024-01-01", "until": "2024-12-31"}
        self.assertEqual(found(**year), [early])
        [row] = self.call("search_library", query="early", filters=year)["result"]
        self.assertEqual(row["finished"], "2024-05-06")

        def months(**params):
            data = self.owner.get("/insights/library", params=params).raise_for_status().json()
            return [(row["label"], row["items"]) for row in data["finished"]]

        self.assertEqual(months(), [("2025-01", 1), ("2024-05", 1)])
        self.assertEqual(months(days=30), [])
        self.set_date(early, TODAY).raise_for_status()
        # The period follows the finished date, even for a work that was added long ago.
        with self.db.connect() as db:
            db.execute("UPDATE items SET created='2020-01-01 00:00:00'")
        self.assertEqual(months(days=30), [(TODAY[:7], 1)])

    def test_archives_keep_dates_and_validate_them(self):
        known, unknown = self.add("Known"), self.add("Unknown")
        self.status("watched", known)
        self.set_date(known, "2023-04-05").raise_for_status()
        self.unknown(unknown)

        def restore(text, kind="json", mode="restore"):
            return self.owner.post("/import", json={"text": text, "format": kind, "mode": mode})

        for kind in ("json", "csv"):
            archive = self.owner.get(f"/export/{kind}").raise_for_status().text
            restore(archive, kind).raise_for_status()
            with self.db.connect() as db:
                rows = [
                    tuple(r) for r in db.execute("SELECT title,finished FROM items ORDER BY id")
                ]
            self.assertEqual(rows, [("Known", "2023-04-05"), ("Unknown", None)])
        data = json.loads(self.owner.get("/export/json").text)
        for change in ({"status": "pending"}, {"finished": "2023-02-30"}, {"finished": 7.5}):
            broken = json.loads(json.dumps(data))
            broken["items"][0].update(change)
            self.assertIn(restore(json.dumps(broken)).status_code, (400, 422), change)
        # Archives from earlier versions have no dates.
        for item in data["items"]:
            del item["finished"]
        restore(json.dumps(data)).raise_for_status()
        with self.db.connect() as db:
            rows = db.execute("SELECT status,finished FROM items").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("watched", None)] * 2)

    def test_merge_keeps_the_latest_date(self):
        url = "https://example.org/book"
        [page] = self.owner.post("/items", json={"urls": [url]}).raise_for_status().json()
        page, work = page["id"], self.add("Book")
        details = {"title": "Book", "media_type": "book", "corrections": {}}
        self.owner.put(f"/items/{page}/details", json=details).raise_for_status()
        self.status("watched", page, work)
        self.set_date(work, "2023-04-05").raise_for_status()
        self.set_date(page, "2022-04-05").raise_for_status()
        path = f"/items/{page}/merge/{work}"
        review = self.owner.get(path).raise_for_status().json()["review"]
        self.owner.post(path, json={"review": review}).raise_for_status()
        self.assertEqual(self.state(page), ("watched", "2023-04-05"))
        entry = self.owner.get("/recycle").json()[0]["id"]
        self.owner.post(f"/recycle/{entry}").raise_for_status()
        self.assertEqual(self.state(page), ("watched", "2022-04-05"))
        self.assertEqual(self.state(work), ("watched", "2023-04-05"))

    def test_earlier_databases_are_refused_without_changes(self):
        path = self.db.path.with_name("old.sqlite3")
        Library(path)
        with sqlite3.connect(path) as db:
            db.execute("PRAGMA writable_schema=ON")
            db.execute("UPDATE sqlite_schema SET sql=replace(sql,'finished','earlier')")
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "current schema"):
            Library(path)
        self.assertEqual(path.read_bytes(), before)

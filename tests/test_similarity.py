from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import semantics
from library import Library
from tests.support import LibraryCase


class SimilarityTests(LibraryCase):
    def add(self, title, kind="book", **fields):
        self.owner.post(
            "/items", json=dict(urls=[], media_type=kind, title=title, **fields)
        ).raise_for_status()

    def state(self):
        return self.call("get_capabilities")["similarity"]

    def matches(self, item=1, limit=10):
        return [r["id"] for r in self.call("find_similar", item_id=item, limit=limit)["items"]]

    def enable(self):
        self.owner.post("/similarity?background=true").raise_for_status()

    def refresh(self):
        return semantics.refresh(self.db)

    def finish_quiet_period(self):
        with self.db.connect() as db:
            db.execute("UPDATE discovery SET wake_at=0 WHERE maintenance='stale'")

    def test_catalog_coauthors_drive_matches_and_invalidation(self):
        book = dict(
            provider="Open Library", work_id="OL10W", title="Polar", authors=["Glacier", "Quasar"]
        )
        paper = dict(
            provider="Crossref", doi="10.1234/example", title="Orbit", authors=["Solar", "Quasar"]
        )
        self.add("Polar", identity={"book": book})
        self.add("Orbit", "paper", identity={"paper": paper})
        self.add("Other")
        self.owner.put("/items/3/comment", json={"user_comment": "Quasar"}).raise_for_status()

        def check(expected):
            self.owner.post("/similarity").raise_for_status()
            self.assertEqual(self.matches(), expected)
            result = self.owner.get("/similarity/1").raise_for_status().json()
            self.assertEqual([i["id"] for i in result["items"]], expected)

        def authors(item_id, kind, names):
            row = self.call("get_item", item_id=item_id)
            identity = row["identity"]
            identity[kind]["authors"] = names
            self.owner.put(
                f"/items/{item_id}/details",
                json=dict(
                    title=row["title"],
                    corrections={},
                    identity=identity,
                    edit_version=row["edit_version"],
                ),
            ).raise_for_status()
            self.assertEqual(self.state(), "stale")
            self.assertEqual(self.matches(), [])

        check([2])
        for name, count in (("Glacier", 1), ("Solar", 1), ("Quasar", 0)):
            self.assertEqual(
                self.owner.get("/page", params=dict(channel=name)).json()["total"], count
            )
        authors(1, "book", ["Glacier"])
        check([])
        authors(1, "book", ["Glacier", "Nebula"])
        check([])
        authors(2, "paper", ["Solar", "Nebula"])
        check([2])
        authors(2, "paper", ["Solar"])
        check([])

    def test_author_list_shares_one_field_budget(self):
        paper = dict(
            provider="Crossref",
            doi="10.1234/limited",
            title="First",
            authors=["alpha beta gamma delta"] * 39 + ["alpha beta gamma Visible", "Beyond"],
        )
        self.add("First", "paper", identity={"paper": paper})
        self.add("Visible")
        self.add("Beyond")
        semantics.build(self.db)
        self.assertEqual(self.matches(), [2])

    def test_new_projection_invalidates_persisted_index_once(self):
        self.add("Polar")
        semantics.build(self.db)
        with self.db.connect() as db:
            db.execute("DROP TRIGGER embed_items_UPDATE")
            db.execute(
                "CREATE TRIGGER embed_items_UPDATE AFTER UPDATE ON items BEGIN SELECT 1; END"
            )
        reopened = Library(self.db.path)
        self.assertEqual(self.state(), "stale")
        self.finish_quiet_period()
        self.assertEqual(semantics.refresh(reopened)["state"], "ready")
        Library(self.db.path)
        self.assertEqual(self.state(), "ready")

    def test_edit_bursts_defer_work_and_preserve_error_retry(self):
        self.add("Original")
        semantics.build(self.db)
        with self.db.transaction() as db:
            now = 100
            db.create_function("unixepoch", 0, lambda: now)

            def change(title):
                db.execute("UPDATE items SET title=?", (title,))
                return db.execute("SELECT wake_at FROM discovery").fetchone()[0]

            self.assertEqual(change("First"), 102)
            now = 101
            self.assertEqual(change("Second"), 103)
            now = 102
            self.assertIsNone(self.refresh())
            now = 103
            self.assertTrue(db.execute(f"SELECT {semantics.DUE} FROM discovery").fetchone()[0])
            db.execute("UPDATE discovery SET maintenance='error',wake_at=133")
            self.assertEqual(change("Third"), 133)
            now = 108
            self.assertEqual(change("Fourth"), 133)
            self.assertIsNone(self.refresh())
            self.assertEqual(semantics.readiness(db), "error")
        self.enable()
        self.assertEqual(self.refresh()["state"], "ready")

    def test_opt_in_coalesces_catalog_writes_and_survives_empty_index_and_restart(self):
        self.add("X")
        self.assertIsNone(self.refresh())
        self.assertEqual(self.state(), "disabled")
        self.enable()
        self.assertEqual(self.refresh()["state"], "empty")
        self.call("add_tags", item_id=1, tags=["Diving"])
        self.add("Diving basics", "course")
        self.add("Diving handbook")
        self.assertTrue(self.owner.get("/queue").json()["index_pending"])
        self.assertEqual(self.state(), "stale")
        self.finish_quiet_period()
        reopened = Library(self.db.path)
        with patch("semantics.rebuild", wraps=semantics.rebuild) as rebuild:
            semantics.refresh(reopened)
            self.assertIsNone(self.refresh())
            self.assertEqual(rebuild.call_count, 1)
        self.assertEqual(set(self.matches()), {2, 3})
        self.owner.delete("/items/3").raise_for_status()
        self.assertEqual(self.matches(), [])
        self.finish_quiet_period()
        self.refresh()
        self.assertEqual(self.matches(), [2])
        self.assertFalse(self.owner.get("/queue").json()["index_pending"])
        self.owner.delete("/items/2").raise_for_status()
        self.owner.delete("/items/1").raise_for_status()
        self.assertEqual(self.state(), "stale")
        self.finish_quiet_period()
        self.assertEqual(self.refresh()["state"], "empty")

    def test_cross_media_relevance_corrections_and_live_exclusions(self):
        self.add(
            "Undercurrent",
            "film",
            screen=dict(
                provider="Wikidata",
                source_id="Q110",
                title="Undercurrent",
                genres="Oceanography",
                overview="Bathymetry coral reefs",
                director="Tessera",
            ),
        )
        self.add("Soundings", "paper")
        self.add("Seascapes", tags=["OCEANOGRAPHY"])
        self.add("Portrait", creator="Tessera")
        self.add("Other")
        with self.db.connect() as db:
            db.execute("""UPDATE items SET metadata='{"description":"Other"}',
                       corrections='{"description":"Bathymetry coral reefs"}' WHERE id=2""")
            db.execute("""UPDATE items SET reason='Oceanography',user_comment='Bathymetry',
                       transcript='Tessera',metadata='{"private":"coral reefs"}' WHERE id=5""")
        self.enable()
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            self.refresh()
        self.assertEqual(self.matches(limit=1), [2])
        self.assertEqual(set(self.matches()), {2, 3, 4})
        self.owner.post("/rules", json=dict(kind="topic", value="Soundings")).raise_for_status()
        self.assertEqual(self.state(), "ready")
        self.assertIn(self.matches(limit=1)[0], (3, 4))
        self.assertEqual(set(self.matches()), {3, 4})
        with self.db.connect() as db:
            db.execute("""UPDATE items SET screen=json_set(screen,'$.year',2001) WHERE id=1""")
        self.assertEqual(self.state(), "ready")
        for field, expected in (("genres", [4]), ("director", []), ("overview", [])):
            with self.db.connect() as db:
                db.execute(
                    "UPDATE items SET screen=json_set(screen,?,'') WHERE id=1", ("$." + field,)
                )
            self.assertEqual(self.state(), "stale")
            self.finish_quiet_period()
            self.refresh()
            self.assertEqual(self.matches(), expected)

    def test_failure_backoff_and_abandoned_claim_recovery(self):
        self.add("Diving")
        self.enable()
        with patch("semantics.encode", side_effect=RuntimeError("bad data")):
            with self.assertRaises(RuntimeError):
                self.refresh()
        self.assertEqual(self.state(), "error")
        self.assertIsNone(self.refresh())
        with self.db.connect() as db:
            db.execute("UPDATE discovery SET wake_at=0")
        self.assertEqual(self.refresh()["state"], "ready")
        self.add("Diving school")
        with self.db.connect() as db:
            db.execute("UPDATE discovery SET maintenance='building', wake_at=unixepoch()+60")
        self.assertIsNone(self.refresh())
        with self.db.connect() as db:
            db.execute("UPDATE discovery SET wake_at=unixepoch()-1")
        self.assertEqual(semantics.refresh(Library(self.db.path))["state"], "ready")
        self.assertEqual(self.matches(), [2])

    def test_superseded_batch_cannot_publish_after_edit_rebuild_erase_or_restore(self):
        self.add("Original coral")
        self.add("Coral reef")
        original = semantics.encode
        archive = self.owner.get("/export/json").text
        for action in ("edit", "rebuild", "erase", "restore"):
            with self.subTest(action=action), ThreadPoolExecutor(1) as executor:
                self.enable()
                paused, resume = Event(), Event()

                def pause(terms, index, count, paused=paused, resume=resume):
                    if "reef" in terms and not paused.is_set():
                        paused.set()
                        if not resume.wait(10):
                            raise AssertionError("Blocked while writing during encode")
                    return original(terms, index, count)

                with patch("semantics.BATCH", 1), patch("semantics.encode", side_effect=pause):
                    pending = executor.submit(self.refresh)
                    try:
                        self.assertTrue(paused.wait(10))
                        self.assertEqual(self.state(), "building")
                        self.assertEqual(self.matches(), [])
                        self.assertIsNone(self.refresh())
                        if action == "edit":
                            self.call("add_tags", item_id=1, tags=["Reef"])
                        elif action == "rebuild":
                            semantics.build(self.db)
                        elif action == "erase":
                            self.owner.delete("/similarity").raise_for_status()
                        else:
                            self.owner.post(
                                "/import", json=dict(mode="restore", format="json", text=archive)
                            ).raise_for_status()
                    finally:
                        resume.set()
                    self.assertIsNone(pending.result())
                if action == "edit":
                    self.assertEqual(self.state(), "stale")
                    self.finish_quiet_period()
                    self.refresh()
                if action in ("edit", "rebuild"):
                    self.assertEqual(self.state(), "ready")
                    self.assertEqual(self.matches(), [2])
                else:
                    self.assertEqual(self.state(), "disabled")
                    self.assertIsNone(self.refresh())
                    with self.db.connect() as db:
                        for table in ("embeddings", "embedding_weights"):
                            self.assertEqual(
                                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0
                            )

    def test_bounded_vectors_and_interrupted_build_resume(self):
        with self.db.connect() as db:
            db.executemany(
                """INSERT INTO items(youtube_id,kind,title,reason,source)
                VALUES(?,'video',?,'','owner')""",
                [(f"{i:011d}", f"Common subject{i // 2} unique{i}") for i in range(130)],
            )
        self.enable()
        stop = Event()
        encode = semantics.encode

        def interrupt(*args):
            stop.set()
            return encode(*args)

        with patch("semantics.encode", side_effect=interrupt) as work:
            self.assertEqual(semantics.refresh(self.db, stop=stop)["state"], "stale")
            self.assertEqual(work.call_count, semantics.BATCH)
        self.assertEqual(self.matches(), [])
        self.assertEqual(self.refresh()["vectors"], 130)
        self.assertEqual(self.matches(), [2])
        with self.db.connect() as db:
            largest = db.execute(
                "SELECT max(n) FROM (SELECT count(*) n FROM embedding_weights GROUP BY item_id)"
            ).fetchone()[0]
            self.assertLessEqual(largest, 96)

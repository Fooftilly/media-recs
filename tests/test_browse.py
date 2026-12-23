import json
from unittest.mock import patch

import metadata
from tests.support import PICK, VIDEO, LibraryCase


class BrowseTests(LibraryCase):
    def test_owner_item_detail_is_independent_of_the_page(self):
        self.owner.post("/items", json={"urls": [VIDEO], "tags": ["Saved"]}).raise_for_status()
        self.owner.post("/later/1", json={"action": "add"}).raise_for_status()
        self.assertEqual(self.owner.get("/page?query=unrelated").json()["items"], [])
        row = self.owner.get("/items/1").json()
        self.assertEqual(row["id"], 1)
        self.assertEqual(row["tags"], ["Saved"])
        self.assertTrue(row["later"])
        self.assertNotIn("transcript", row)
        for missing in (0, 2, 2**64):
            self.assertEqual(self.owner.get(f"/items/{missing}").status_code, 404)

    def test_filtered_pages_and_selection(self):
        links = [f"https://example.org/lab/{i}" for i in range(21)]
        self.owner.post("/groups", json={"name": "Demo"}).raise_for_status()
        self.owner.post(
            "/items", json={"urls": links, "tags": ["LAB"], "rating": "like", "group_id": 1}
        ).raise_for_status()
        self.owner.post(
            "/bulk", json={"action": "status", "value": "watched", "ids": list(range(1, 22, 2))}
        ).raise_for_status()
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "neutral"}).raise_for_status()
        params = dict(
            size=10,
            tag="lab",
            status="watched",
            group_id=1,
            rating="like",
            since="2000-01-01",
            until="2100-01-01",
            sort="Oldest",
            query="example.org/lab",
            kind="page",
            source="owner",
            metadata_status="queued",
        )
        first = self.owner.get("/library", params=params).json()
        self.assertEqual(
            (first["total"], first["counts"]["all"], first["stats"]["total"]), (11, 21, 22)
        )
        self.assertEqual([i["id"] for i in first["items"]], list(range(1, 20, 2)))
        last = self.owner.get("/page", params={**params, "page": 3}).json()
        self.assertEqual(last["page"], 2)
        self.assertNotIn("history", last)
        self.assertEqual([i["id"] for i in last["items"]], [21])
        ids = [first["items"][0]["id"], last["items"][0]["id"]]
        self.owner.post(
            "/bulk", json={"action": "rate", "value": "neutral", "ids": ids}
        ).raise_for_status()
        self.assertEqual(self.owner.get("/library", params=params).json()["total"], 9)
        self.assertEqual(
            self.owner.get("/library", params={"query": "watch?v=abc"}).json()["total"], 1
        )
        for bad in [{"size": 101}, {"page": 0}, {"sort": "Unknown"}]:
            self.assertEqual(self.owner.get("/library", params=bad).status_code, 422)

    def test_sort_ties_channel_and_corrections(self):
        with self.db.transaction() as db:
            for n in (1, 2, 3):
                self.db.insert(
                    [(f"https://example.org/{n}", "", "")], source="owner", rating="like"
                )
            db.execute("UPDATE items SET created='2026-01-01 00:00:00'")
            db.execute("UPDATE items SET created='2025-12-31 23:59:59' WHERE id=3")
        for n, value in enumerate(["Zoo", "Alpha", "École"], 1):
            self.owner.put(
                f"/items/{n}/details",
                json={
                    "title": value,
                    "corrections": {"channel": value, "published": f"2026-01-0{n}"},
                },
            ).raise_for_status()
        for order, expected in {
            "Oldest": [3, 1, 2],
            "Newest": [2, 1, 3],
            "Published": [3, 2, 1],
            "Title": [2, 1, 3],
            "Channel": [2, 1, 3],
        }.items():
            data = self.owner.get("/page", params={"sort": order}).json()
            self.assertEqual([r["id"] for r in data["items"]], expected)
        self.assertEqual(self.owner.get("/page?channel=éco").json()["total"], 1)

    def test_queue_projection_and_worker_claim(self):
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        before = self.owner.get("/queue").json()
        self.assertNotIn("items", before)
        self.assertEqual(before["due"], 1)

        def fetch(item):
            self.assertFalse(metadata.process_one(self.db))
            self.owner.put(
                "/items/1/comment", json={"user_comment": "concurrent"}
            ).raise_for_status()
            return {"title": "updated"}

        with patch("metadata.fetch", side_effect=fetch):
            self.assertTrue(metadata.process_one(self.db))
        after = self.owner.get("/queue").json()
        self.assertGreater(after["metadata_version"], before["metadata_version"])
        self.assertEqual(after["due"], 0)
        self.assertEqual(self.db.items()[0]["user_comment"], "concurrent")

    def test_overview_revision_tracks_agent_changes_but_not_metadata_only_updates(self):
        initial = self.owner.get("/library").json()
        self.assertEqual(initial["stats"]["total"], 0)
        version = initial["overview_version"]

        def changed():
            nonlocal version
            state = self.owner.get("/queue").json()
            self.assertGreater(state["overview_version"], version)
            version = state["overview_version"]
            self.assertNotIn("items", state)

        group = self.call("create_group", name="Agent group")
        changed()
        for batch in range(2):
            videos = [
                dict(PICK, url=f"https://youtu.be/{i:011d}", title="Network lab")
                for i in range(batch * 15, (batch + 1) * 15)
            ]
            self.call("recommend_videos", videos=videos)
            changed()
        self.call("add_to_group", item_id=1, group_id=group["id"])
        changed()
        self.call("add_tags", item_id=1, tags=["Agent tag"])
        changed()
        page = self.owner.get("/page", params={"query": "Network lab"}).json()
        overview = self.owner.get("/library", params={"query": "Network lab"}).json()
        self.assertEqual(page["overview_version"], version)
        self.assertEqual(overview["overview_version"], version)
        self.assertEqual((page["total"], len(page["items"])), (30, 25))
        self.assertEqual(overview["stats"]["total"], 30)
        self.assertEqual(overview["groups"], [group])
        self.assertEqual(overview["tags"], ["Agent tag"])
        self.assertNotIn("stats", page)

        with patch("metadata.fetch", return_value={"title": "Updated metadata"}):
            self.assertTrue(metadata.process_one(self.db))
        after = self.owner.get("/queue").json()
        self.assertEqual(after["overview_version"], version)
        self.assertGreater(after["metadata_version"], page["metadata_version"])

        with self.assertRaises(RuntimeError), self.db.transaction() as db:
            db.execute("UPDATE items SET rating='like' WHERE id=1")
            raise RuntimeError("Abort")
        self.assertEqual(self.owner.get("/queue").json()["overview_version"], version)

    def test_publication_sort_uses_utc_and_places_unknown_dates_last(self):
        links = [
            "https://example.org/older",
            "https://example.org/newer",
            VIDEO,
            "https://example.org/tied",
            "https://example.org/unknown",
            "https://example.org/missing",
        ]
        self.owner.post("/items", json={"urls": links, "rating": "like"}).raise_for_status()
        dates = [
            "2026-01-01T00:30:00+02:00",
            "2025-12-31T23:00:00Z",
            "2026-01-01",
            "2026-01-01T01:00:00+01:00",
            "Unknown",
            None,
        ]
        with self.db.transaction() as db:
            for item, value in enumerate(dates, 1):
                db.execute(
                    "UPDATE items SET metadata=? WHERE id=?",
                    (json.dumps({"published": value}), item),
                )

        def sorted_ids(**params):
            response = self.owner.get("/page", params={"sort": "Published", **params})
            response.raise_for_status()
            return [row["id"] for row in response.json()["items"]]

        self.assertEqual(sorted_ids(), [4, 3, 2, 1, 6, 5])
        self.owner.put(
            "/items/1/details",
            json={"title": "", "corrections": {"published": "2026-01-01T00:01:00Z"}},
        ).raise_for_status()
        self.assertEqual(sorted_ids(), [1, 4, 3, 2, 6, 5])
        self.assertEqual(sorted_ids(date_field="published", since="2026-01-01"), [1, 4, 3])

    def test_scroll_window_is_bounded_and_clamps_after_shrink(self):
        urls = [f"https://example.org/scroll/{index}" for index in range(99)]
        self.owner.post("/items", json={"urls": urls, "rating": "like"}).raise_for_status()
        for path in ("/page", "/library"):
            for params in [dict(size=50, span=3), dict(span=4), dict(span=0)]:
                self.assertEqual(self.owner.get(path, params=params).status_code, 422)
            response = self.owner.get(
                path, params=dict(size=24, page=2, span=3, sort="Oldest")
            ).json()
            self.assertEqual([i["url"] for i in response["items"]], urls[24:96])
        self.owner.post(
            "/bulk", json={"ids": list(range(1, 42)), "action": "delete"}
        ).raise_for_status()
        response = self.owner.get("/page?size=24&span=3&page=3&sort=Oldest").json()
        self.assertEqual(response["page"], 1)
        self.assertEqual([i["url"] for i in response["items"]], urls[41:])

    def saved(self, **fields):
        return self.owner.post("/items", json=dict(urls=[]) | fields).raise_for_status().json()[0]

    def found(self, query, **params):
        page = self.owner.get("/page", params=dict(query=query) | params).raise_for_status().json()
        return [row["id"] for row in page["items"]]

    def test_search_ignores_diacritics_and_combines_fields(self):
        works = [
            ("film", "Pulp Fiction", "Quentin Tarantino", ["Crime"]),
            ("film", "Ko to tamo peva", "Slobodan Šijan", ["Komedija"]),
            ("film", "Le Fabuleux Destin d'Amélie Poulain", "Jean-Pierre Jeunet", []),
            ("book", "Na Drini ćuprija", "Ivo Andrić", ["Žuta"]),
            ("music", "D-2", "Đorđe Balašević", []),
            ("course", "C++ basics (2nd part)", "", ["Tutorial"]),
        ]
        ids = [
            self.saved(media_type=kind, title=title, creator=creator, tags=tags)["id"]
            for kind, title, creator, tags in works
        ]
        self.saved(media_type="other", title="Pulp and paper", creator="Clara")
        for query, position in {
            "zuta": 3,
            "ŽUTA": 3,
            "Amelie": 2,
            "ame\u0301lie": 2,
            "sijan": 1,
            "pulp tarantino": 0,
            "Tarantino, Pulp": 0,
            "crime “fiction”": 0,
            "Andrić ćuprija": 3,
            "andric cuprija": 3,
            "djordje": None,
            "dorde balasevic": 4,
            "c++": 5,
            "c++ tutorial": 5,
            "basics (2nd": 5,
            "ulp fict": 0,
        }.items():
            with self.subTest(query=query):
                expected = [] if position is None else [ids[position]]
                self.assertEqual(self.found(query), expected)
        # Extra words must begin a word. A single term still matches inside one.
        self.assertEqual(self.found("fiction rantino"), [])
        self.assertEqual(self.found("rantino"), [ids[0]])
        for punctuation in ("?!", "...", '"', "'", "* OR", "\u0301"):
            self.assertEqual(self.found(punctuation + " zzz"), [])
            self.owner.get("/page", params={"query": punctuation}).raise_for_status()
        # The assistant's list of saved items uses the same rules.
        listed = self.call("list_saved", view="library", query="cuprija andric")
        self.assertEqual([row["id"] for row in listed["items"]], [ids[3]])

    def test_search_covers_links_but_not_saved_captions(self):
        self.owner.post(
            "/items", json={"urls": [VIDEO, "https://example.org/lab?page=2"]}
        ).raise_for_status()
        with self.db.connect() as db:
            db.execute("UPDATE items SET transcript='spoken words only' WHERE id=1")
        self.assertEqual(self.found("watch?v=abcdefghijk"), [1])
        self.assertEqual(self.found("example.org/lab?page=2"), [2])
        self.assertEqual(self.found("spoken words"), [])
        self.assertEqual(self.found("only spoken"), [])
        self.assertEqual(self.found("", transcript_text="spoken words"), [1])

    def test_dismissed_items_leave_unrated_only_for_the_owner(self):
        for n in range(3):
            self.saved(media_type="book", title=f"Book {n}")
        self.owner.post(
            "/bulk", json={"action": "status", "value": "dismissed", "ids": [1]}
        ).raise_for_status()
        view = self.owner.get("/library", params={"rating": "unrated"}).json()
        self.assertEqual([row["id"] for row in view["items"]], [3, 2])
        self.assertEqual((view["total"], view["counts"]["pending"]), (2, 2))
        self.assertEqual(view["counts"]["all"], 3)
        self.assertNotIn("dismissed", view["counts"])
        hidden = self.owner.post("/items/hidden?rating=unrated", json=[1, 2]).json()
        self.assertEqual(hidden, [1])
        for params in ({"status": "dismissed"}, {"status": "dismissed", "rating": "unrated"}):
            self.assertEqual(self.found("", **params), [1])
        listed = self.call("list_saved", view="library", filters={"rating": "unrated"})
        self.assertEqual(listed["total"], 3)

    def test_single_addition_reports_items_with_the_same_title(self):
        film = dict(media_type="film", title="Pulp Fiction")
        first = self.saved(**film, creator="Quentin Tarantino")["id"]
        link = dict(urls=["https://example.org/pulp"], media_type="film", title=" pulp  FICTION ")
        warned = self.saved(**link, separate_from=[], rating="like", tags=["New"])
        self.assertFalse(warned["inserted"])
        self.assertEqual(
            [(row["id"], row["title"], row["credit"]) for row in warned["possible"]],
            [(first, "Pulp Fiction", "Quentin Tarantino")],
        )
        self.assertEqual(self.found(""), [first])
        self.assertNotIn("New", self.owner.get("/library").json()["tags"])
        # A list that no longer matches the library needs another look.
        self.assertIn("possible", self.saved(**link, separate_from=[first + 5]))
        self.assertTrue(self.saved(**link, separate_from=[first])["inserted"])
        # Known links, other types and items without a title need no question.
        self.assertNotIn("possible", self.saved(**link, separate_from=[]))
        self.assertTrue(self.saved(**film | {"media_type": "book"}, separate_from=[])["inserted"])
        self.assertTrue(self.saved(urls=[VIDEO], separate_from=[])["inserted"])
        batch = dict(urls=[PICK["url"], "https://example.org/x"], separate_from=[])
        self.assertEqual(self.owner.post("/items", json=batch).status_code, 400)

    def test_rating_duration_and_random_order(self):
        def add(title, minutes=None, rating=None):
            item = self.saved(media_type="other", title=title, rating=rating)["id"]
            if minutes:
                self.owner.put(
                    f"/items/{item}/details",
                    json={"title": title, "corrections": {"duration_seconds": minutes * 60}},
                ).raise_for_status()
            return item

        long, plain, short, liked = (
            add("Long", 90, "dislike"),
            add("Plain"),
            add("Short", 5, "neutral"),
            add("Liked", 30, "like"),
        )

        def order(sort, size=2, **params):
            pages = [self.found("", sort=sort, size=size, page=n, **params) for n in (1, 2)]
            return pages[0] + pages[1]

        self.assertEqual(order("Rating"), [liked, short, long, plain])
        self.assertEqual(order("Shortest"), [short, liked, long, plain])
        self.assertEqual(order("Longest"), [long, liked, short, plain])
        orders = {tuple(order("Random", seed=seed)) for seed in range(12)}
        self.assertGreater(len(orders), 4)
        for found in orders:
            self.assertEqual(sorted(found), [long, plain, short, liked])
        self.assertEqual(order("Random", seed=7), order("Random", size=4, seed=7)[:4])
        for seed in (-1, 2**31, "x"):
            response = self.owner.get("/page", params={"sort": "Random", "seed": seed})
            self.assertEqual(response.status_code, 422)
        spec = {"sort": "Random", "seed": 7}
        self.owner.post(
            "/views", json={"name": "Mix", "kind": "search", "spec": spec}
        ).raise_for_status()
        view = self.owner.get("/library").json()["views"][0]["id"]
        saved = self.owner.get(f"/views/{view}").json()
        self.assertEqual((saved["sort"], saved["seed"]), ("Random", 7))

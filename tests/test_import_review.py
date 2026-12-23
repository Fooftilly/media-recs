import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import library
from tests.support import PAGE, PICK, VIDEO, WATCH, LibraryCase

CSV = """Address,Name,Author,Published,Format,Stars,Read,Labels,Code
,An edition,A. Author,2001,Books,5,yes,"History,Books",0306406152
bad,Repair this,,,article,,no,,
https://example.org/one,An article,,,article,,no,,
"""
MAPPING = dict(
    url="Address",
    title="Name",
    creator="Author",
    release_year="Published",
    media_type="Format",
    rating="Stars",
    status="Read",
    tags="Labels",
    isbn="Code",
)
SOURCE = dict(
    format="csv",
    text=CSV,
    columns=MAPPING,
    scales=dict(
        media_type={"Books": "book"},
        rating={"5": "like"},
        status={"yes": "watched", "no": "pending"},
    ),
)


class ImportReviewTests(LibraryCase):
    def review(self, source):
        return self.owner.post("/import/review", json=source).raise_for_status().json()

    def commit(self, source, report, selected):
        return self.owner.post(
            "/import/commit", json=dict(source=source, review=report["review"], selected=selected)
        )

    def test_csv_tag_arrays_review_commit_and_repair(self):
        for header, columns in (("tags", {}), ("Subjects", {"tags": "Subjects"})):
            with self.subTest(header=header):
                out = io.StringIO()
                writer = csv.writer(out)
                writer.writerow(["url", header])
                base = f"https://example.org/{header}/"
                for i, tags in enumerate(
                    (
                        ' ["Books","History"] ',
                        "[]",
                        "A, B",
                        '["Bad",3]',
                        '["A,B"]',
                        "[broken",
                        json.dumps(["X"] * 26),
                        '[""]',
                    )
                ):
                    writer.writerow([base + str(i), tags])
                source = dict(format="csv", text=out.getvalue(), columns=columns)
                report = self.review(source)
                self.assertEqual(
                    [row["state"] for row in report["rows"]], ["new"] * 3 + ["invalid"] * 5
                )
                self.assertEqual(report["rows"][0]["fields"]["tags"], "Books, History")
                self.assertEqual(report["rows"][3]["fields"]["url"], base + "3")
                self.assertEqual(report["rows"][5]["fields"]["tags"], "[broken")
                self.assertEqual(self.commit(source, report, [1, 4]).status_code, 400)
                fixed = dict(source, edits={"4": {"tags": '["Fixed"]'}})
                self.commit(fixed, self.review(fixed), [1, 2, 3, 4]).raise_for_status()
                for i, tags in enumerate((["Books", "History"], [], ["A", "B"], ["Fixed"])):
                    self.assertEqual(self.db.items(url=base + str(i))[0]["tags"], tags)

    def test_imported_titles_are_trimmed_and_stay_editable_with_progress(self):
        text = 'url,title,type,comment\nhttps://example.org/novel," A Novel ",book," Good "\n'
        rows = [
            dict(url="https://example.org/json", title="\tA Novel\n", media_type="book"),
            dict(url="https://example.org/blank", title="   "),
        ]
        source = dict(format="csv", text=text)
        self.commit(source, self.review(source), [1]).raise_for_status()
        self.owner.post("/import", json=dict(format="json", text=json.dumps(rows)))
        [reviewed] = self.db.items(url="https://example.org/novel")
        self.assertEqual((reviewed["title"], reviewed["user_comment"]), ("A Novel", "Good"))
        [direct] = self.db.items(url="https://example.org/json")
        self.assertEqual(direct["title"], "A Novel")
        self.assertEqual(self.db.items(url="https://example.org/blank")[0]["title"], "")

        # Libraries saved before titles were trimmed can hold padded values.
        with self.db.transaction() as db:
            db.execute("UPDATE items SET title=' A Novel ' WHERE id=?", (direct["id"],))

        def version(item):
            return self.db.items(item_id=item)[0]["edit_version"]

        for item in (reviewed["id"], direct["id"]):
            with self.subTest(item=item):
                self.owner.put(
                    f"/items/{item}/progress",
                    json=dict(
                        edit_version=version(item),
                        media_type="book",
                        progress=dict(unit="page", position=5, total=90),
                    ),
                ).raise_for_status()
                sources = [dict(role="publisher", url=f"https://publisher.example/{item}")]
                self.call(
                    "edit_media",
                    item_id=item,
                    edit_version=version(item),
                    changes=dict(identity=dict(sources=sources)),
                )
                details = dict(title="A Novel", media_type="book", corrections={})
                self.owner.put(f"/items/{item}/details", json=details).raise_for_status()
                [saved] = self.db.items(item_id=item)
                self.assertEqual(saved["title"], "A Novel")
                self.assertEqual(saved["progress"]["position"], 5)
                for change in (
                    dict(title="Another"),
                    dict(media_type="article"),
                    dict(creator="Someone"),
                    dict(release_year=1999),
                ):
                    result = self.owner.put(f"/items/{item}/details", json=details | change)
                    self.assertEqual(result.status_code, 400, change)
                    self.assertIn("Reset reading", result.json()["detail"])

    def test_differently_written_catalog_links_repeat_within_one_file(self):
        cases = {
            "https://www.imdb.com/title/tt0111161/?ref_=nv_sr_1": (
                "https://WWW.IMDb.com/title/tt0111161/",
                " https://m.imdb.com/title/tt0111161/",
                "HTTPS://imdb.com/title/tt0111161",
            ),
            "https://www.themoviedb.org/movie/278": (
                " https://WWW.TheMovieDB.org/movie/278-the-shawshank-redemption",
            ),
        }
        for first, variants in cases.items():
            for second in variants:
                for urls in ((first, second), (second, first)):
                    with self.subTest(urls=urls):
                        with self.db.transaction() as db:
                            db.execute("DELETE FROM items")
                        rows = [
                            dict(url=url, title=f"Title {n}", media_type="film")
                            for n, url in enumerate(urls)
                        ]
                        source = dict(format="json", text=json.dumps(rows))
                        report = self.review(source)
                        self.assertEqual([r["state"] for r in report["rows"]], ["new", "known"])
                        self.assertIn("Repeats row 1", report["rows"][1]["message"])
                        self.commit(source, report, [1]).raise_for_status()
                        self.assertEqual(len(self.db.items()), 1)
                        alone = dict(format="json", text=json.dumps(rows[1:]))
                        self.assertEqual(self.review(alone)["rows"][0]["state"], "known")

    def test_literal_bracket_tags_still_split_without_accepting_broken_arrays(self):
        source = dict(
            format="csv",
            text=(
                "url,tags\n"
                'https://example.org/books,"[Old] Classics, Sci-Fi"\n'
                "https://example.org/new,[New]\n"
                'https://example.org/bad,"[""Books"",]"\n'
                "https://example.org/unclosed,[broken\n"
            ),
        )
        report = self.review(source)
        self.assertEqual(
            [row["state"] for row in report["rows"]], ["new", "new", "invalid", "invalid"]
        )
        self.commit(source, report, [1, 2]).raise_for_status()
        new, old = self.db.items()
        self.assertEqual(new["tags"], ["[New]"])
        self.assertCountEqual(old["tags"], ["[Old] Classics", "Sci-Fi"])

    def test_encoded_page_url_boundaries_and_archive_roundtrip(self):
        urls = ["https://example.org/" + suffix + "界" * 229 for suffix in ("xx", "?q")]
        for url in urls:
            self.assertEqual(len(library.normalize(url)[0]), 2083)
            oversized = url + "x"
            result = self.owner.post("/items", json=dict(urls=[PAGE, oversized]))
            self.assertEqual(result.status_code, 400)
            self.assertIn("2,083", result.json()["detail"])
            self.assertFalse(self.db.items(url=PAGE))
            source = dict(format="links", text=PAGE + "\n" + oversized)
            report = self.review(source)
            self.assertEqual(report["rows"][1]["state"], "invalid")
            self.assertIn("2,083", report["rows"][1]["message"])
            self.assertEqual(self.commit(source, report, [1, 2]).status_code, 400)
            self.assertFalse(self.db.items(url=PAGE))
        self.owner.post("/items", json=dict(urls=urls[:1], rating="like")).raise_for_status()
        source = dict(format="links", text=urls[1], rating="neutral")
        self.commit(source, self.review(source), [1]).raise_for_status()
        expected = self.owner.get("/export/json").json()["items"]
        self.assertEqual([i["rating"] for i in expected], ["like", "neutral"])
        self.assertEqual([i["url"] for i in expected], [library.normalize(url)[0] for url in urls])
        for fmt in ("json", "csv"):
            body = dict(mode="restore", format=fmt, text=self.owner.get("/export/" + fmt).text)
            self.assertEqual(
                self.owner.post("/import/preview", json=body).raise_for_status().json()["items"], 2
            )
            self.owner.post("/import", json=body).raise_for_status()
            self.assertEqual(self.owner.get("/export/json").json()["items"], expected)

    def test_mapped_csv_corrections_and_selected_commit(self):
        check = self.review(SOURCE)
        self.assertEqual([r["state"] for r in check["rows"]], ["new", "invalid", "new"])
        self.assertIn("URL", check["rows"][1]["message"])
        self.assertEqual(check["rows"][0]["fields"]["rating"], "like")
        self.assertEqual(check["rows"][0]["fields"]["isbn"], "9780306406157")
        self.assertEqual(self.db.items(), [])
        self.assertEqual(self.commit(SOURCE, check, [1, 2]).status_code, 400)
        self.assertEqual(self.db.items(), [])
        fixed = dict(SOURCE, edits={"2": {"url": PAGE}})
        self.assertEqual(self.commit(fixed, check, [1, 2]).status_code, 409)
        self.commit(fixed, self.review(fixed), [1, 2]).raise_for_status()
        [article, book] = self.db.items()
        self.assertEqual(
            (book["creator"], book["release_year"], book["status"], book["rating"]),
            ("A. Author", 2001, "watched", "like"),
        )
        self.assertEqual(book["tags"], ["Books", "History"])
        self.assertEqual((article["url"], article["rating"]), (PAGE, None))

    def test_unknown_scale_is_not_a_like_and_known_feedback_stays_intact(self):
        source = dict(SOURCE, scales=SOURCE["scales"] | {"rating": {}})
        result = self.review(source)
        self.assertEqual(result["rows"][0]["state"], "invalid")
        self.assertIn("rating", result["rows"][0]["message"])
        self.owner.post(
            "/items", json=dict(urls=[PAGE], rating="dislike", tags=["Old"])
        ).raise_for_status()
        self.owner.put("/items/1/comment", json=dict(user_comment="Keep this")).raise_for_status()
        before = self.db.items()
        links = dict(
            format="links", text=PAGE + "\n" + VIDEO + "\n" + WATCH, rating="like", tags=["New"]
        )
        preview = self.review(links)
        self.assertEqual([r["state"] for r in preview["rows"]], ["known", "new", "known"])
        self.assertEqual(self.commit(links, preview, [1, 2]).status_code, 400)
        self.commit(links, preview, [2]).raise_for_status()
        self.assertEqual(self.db.items(url=PAGE), before)
        self.assertEqual(self.db.items(url=VIDEO)[0]["tags"], ["New"])

    def test_aliases_conflicts_ambiguous_titles_and_batch_repeats(self):
        book = dict(
            title="A book",
            media_type="book",
            identity=dict(isbn="0306406152", sources=[dict(url=PAGE, role="other")]),
        )
        self.owner.post("/items", json=dict(book, urls=[])).raise_for_status()
        entries = [
            dict(url=PAGE),
            dict(url=PAGE, media_type="book", isbn="9780140328721"),
            dict(book, identity=dict(edition="New edition")),
            dict(url=VIDEO),
            dict(url=WATCH),
        ]
        source = dict(format="json", text=json.dumps(entries))
        report = self.review(source)
        self.assertEqual(
            [r["state"] for r in report["rows"]], ["known", "conflict", "possible", "new", "known"]
        )
        self.assertFalse(report["rows"][2]["checked"])
        self.commit(source, report, [3, 4]).raise_for_status()
        self.assertEqual(len(self.db.items()), 3)

    def test_likes_is_explicit_and_stale_ratings_are_not_overwritten(self):
        self.owner.post("/items", json=dict(urls=[VIDEO], rating="neutral")).raise_for_status()
        source = dict(
            format="csv",
            mode="likes",
            text="Video ID,Time Added\nabcdefghijk,2026\n12345678901,2025",
        )
        report = self.review(source)
        self.assertIn("neutral", report["rows"][0]["message"])
        self.assertFalse(report["rows"][0]["checked"])
        self.owner.patch("/items/1", json=dict(rating="dislike")).raise_for_status()
        self.assertEqual(self.commit(source, report, [1, 2]).status_code, 409)
        self.assertEqual(len(self.db.items()), 1)
        self.assertEqual(self.db.items()[0]["rating"], "dislike")
        self.commit(source, self.review(source), [1, 2]).raise_for_status()
        self.assertEqual([i["rating"] for i in self.db.items()], ["like", "like"])

    def test_racing_commits_recheck_whole_selection(self):
        source = dict(format="links", text=PAGE + "\n" + VIDEO)
        plan = self.review(source)
        barrier = Barrier(2)

        def submit(_):
            barrier.wait()
            return self.commit(source, plan, [1, 2]).status_code

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(submit, range(2)), [200, 409])
        self.assertEqual(len(self.db.items()), 2)

    def test_playlist_preview_fetches_once_and_pins_group(self):
        group = self.owner.post("/groups", json=dict(name="Study")).json()["id"]
        with patch("transfer.playlist_entries", return_value=[(VIDEO, "Video", "")]) as fetch:
            data = (
                self.owner.post(
                    "/playlist/preview",
                    json=dict(url="https://www.youtube.com/playlist?list=PLabc", group_id=group),
                )
                .raise_for_status()
                .json()
            )
            self.assertFalse(self.db.items())
            plan = self.review(data)
            self.commit(data, plan, [1]).raise_for_status()
            fetch.assert_called_once()
        [saved] = self.db.items()
        self.assertEqual(saved["groups"], [group])
        self.assertIsNone(saved["rating"])

    def test_bad_input_limits_and_authority(self):
        for fmt, text in (
            ("csv", "title,title\na,b"),
            ("csv", 'url\n"broken'),
            ("json", "{}"),
            ("json", "[0,"),
            ("json", json.dumps([{}] * 5001)),
            ("links", (PAGE + "\n") * 201),
        ):
            response = self.owner.post("/import/review", json=dict(format=fmt, text=text))
            self.assertIn(response.status_code, (400, 422), response.text[:80])
        self.assertEqual(
            self.owner.post("/import/review", json=dict(SOURCE, mode="restore")).status_code, 422
        )
        self.assertEqual(self.agent.post("/import/commit", json={}).status_code, 404)
        self.assertEqual(self.db.items(), [])

    def test_invalid_width_video_id_mapping_and_repeat_likes(self):
        self.owner.post("/items", json=dict(urls=[VIDEO])).raise_for_status()
        source = dict(
            format="csv",
            text="Clip,Link\nabcdefghijk,\nabcdefghijk,\n12345678901," + VIDEO + "\nmissing",
            columns=dict(youtube_id="Clip", url="Link"),
            mode="likes",
        )
        report = self.review(source)
        self.assertEqual(report["counts"], dict(invalid=2, known=2))
        self.assertEqual([r["allowed"] for r in report["rows"]], [True, False, False, False])
        repaired = dict(
            source, excluded=[1], edits={"3": {"url": ""}, "4": {"youtube_id": "C0123456789"}}
        )
        report = self.review(repaired)
        self.assertEqual([r["checked"] for r in report["rows"]], [False, True, True, True])
        self.commit(repaired, report, [2, 3, 4]).raise_for_status()
        self.assertEqual([i["rating"] for i in self.db.items()], ["like"] * 3)

    def test_conflicting_editions_can_be_resolved_by_excluding_first_row(self):
        source = dict(
            format="csv", text=f"url,type,isbn\n{PAGE},book,0306406152\n{PAGE},book,9780140328721"
        )
        self.assertEqual(self.review(source)["counts"], dict(new=1, conflict=1))
        changed = dict(source, excluded=[1])
        report = self.review(changed)
        self.assertEqual(self.commit(changed, report, [1]).status_code, 400)
        self.commit(changed, report, [2]).raise_for_status()
        self.assertEqual(self.db.items()[0]["identity"]["isbn"], "9780140328721")

    def test_archive_selection_remaps_only_selected_picks(self):
        self.call(
            "recommend_videos",
            videos=[PICK, dict(PICK, url="https://youtu.be/B0123456789")],
            session={"brief": "Test picks"},
        )
        self.owner.put("/items/1/comment", json=dict(user_comment="Preserve me")).raise_for_status()
        for fmt in ("csv", "json"):
            source = dict(format=fmt, text=self.owner.get("/export/" + fmt).text)
            first = self.owner.get("/export/json").json()["items"][0]
            self.owner.delete(
                "/items/" + str(min(i["id"] for i in self.db.items()))
            ).raise_for_status()
            report = self.review(source)
            self.assertTrue(report["archive"])
            self.assertEqual(report["counts"], dict(possible=1, known=1))
            self.commit(source, report, [1]).raise_for_status()
            saved = self.owner.get("/export/json").json()["items"][-1]
            self.assertNotEqual(saved.pop("session_id"), first.pop("session_id"))
            self.assertEqual(saved, first)
            self.assertEqual(
                [s["picks"] for s in self.owner.get("/sessions").json()["sessions"]], [1, 1]
            )

    def test_write_failure_rolls_back_entire_set(self):
        links = dict(format="links", text=PAGE + "\n" + VIDEO, tags=["New"])
        preview = self.review(links)
        with patch("transfer.insert_tags", side_effect=[None, ValueError("Failed second insert")]):
            self.assertEqual(self.commit(links, preview, [1, 2]).status_code, 400)
        self.assertEqual(self.db.items(), [])

    def test_catalog_alias_cannot_hide_a_conflicting_saved_item(self):
        self.owner.post(
            "/items", json=dict(urls=[PAGE, "https://www.imdb.com/title/tt1234567/"])
        ).raise_for_status()
        alias = dict(
            sources=[dict(url="https://imdb.com/title/tt1234567?ref=external", role="other")]
        )
        source = dict(
            format="json",
            text=json.dumps(
                [
                    dict(url=PAGE, identity=alias),
                    dict(url="https://example.org/alt", identity=alias),
                ]
            ),
        )
        report = self.review(source)
        self.assertEqual([r["state"] for r in report["rows"]], ["conflict", "known"])
        self.assertEqual(self.commit(source, report, [2]).status_code, 400)
        self.assertEqual(len(self.db.items()), 2)

    def test_null_optional_json_fields_preserve_defaults_and_corrections(self):
        values = dict(title=None, creator=None, comment=None, tags=None)
        source = dict(
            format="json",
            text=json.dumps([dict(url=PAGE, **values), dict(url=VIDEO, **values)]),
            edits={"2": {"tags": "Mapped, Study", "title": "Video"}},
        )
        report = self.review(source)
        self.assertEqual(report["counts"], dict(new=2))
        self.commit(source, report, [1, 2]).raise_for_status()
        corrected, empty = self.db.items()
        self.assertEqual(
            (empty["title"], empty["creator"], empty["user_comment"], empty["tags"]),
            ("", "", "", []),
        )
        self.assertEqual((corrected["title"], corrected["tags"]), ("Video", ["Mapped", "Study"]))

    def test_paste_limit_counts_nonempty_lines_across_line_endings(self):
        links = " \n\r\n".join(f"https://example.org/{n}" for n in range(199))
        source = dict(format="links", text=links + "\u2028" + VIDEO + "\n\n")
        self.assertEqual(self.review(source)["counts"], dict(new=200))
        source["text"] += (PAGE + "\n") * 10000
        result = self.owner.post("/import/review", json=source)
        self.assertEqual(result.status_code, 400)
        self.assertIn("200 links", result.json()["detail"])

    def test_commit_reports_new_ids_and_views_that_hide_them(self):
        self.owner.post("/items", json=dict(urls=[PAGE], title="Known")).raise_for_status()
        text = PAGE + "\nhttps://example.org/a\nhttps://example.org/b"
        source = dict(format="links", text=text, tags=["Fresh"])
        result = self.commit(source, self.review(source), [2, 3]).raise_for_status().json()
        self.assertEqual((result["added"], result["ids"]), (2, [2, 3]))

        def hidden(ids=(1, 2, 3), **params):
            response = self.owner.post("/items/hidden", params=params, json=list(ids))
            return response.raise_for_status().json()

        self.assertEqual(hidden(), [])
        self.assertEqual(hidden(status="watched"), [1, 2, 3])
        self.assertEqual(hidden(tag="fresh"), [1])
        self.assertEqual(hidden(query="example.org/b"), [1, 2])
        # Another page of the same view still shows the item.
        self.assertEqual(hidden(size=1, page=1), [])
        self.assertEqual(hidden(ids=[99]), [])
        self.assertEqual(self.owner.post("/items/hidden", json=[2**63]).status_code, 422)
        self.assertEqual(self.agent.post("/items/hidden", json=[1]).status_code, 404)

    def test_validation_messages_have_no_library_prefix(self):
        response = self.owner.get("/page", params=dict(min_minutes=20, max_minutes=6))
        self.assertEqual(response.status_code, 422)
        [error] = response.json()["detail"]
        self.assertEqual(error["msg"], "Minimum duration cannot exceed maximum duration.")
        rows = [dict(url=PAGE, identity=dict(isbn="123"), media_type="book")]
        [row] = self.review(dict(format="json", text=json.dumps(rows)))["rows"]
        self.assertEqual(row["state"], "invalid")
        self.assertNotIn("Value error", row["message"])
        self.assertIn("ISBN", row["message"])

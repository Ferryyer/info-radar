"""History is a local, read-only view of previously accepted URLs."""

import datetime as dt
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import radar


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "资料 #1 50%"
        self.root.mkdir()
        self.path = self.root / "config.json"
        self.db = self.root / "state" / "radar.sqlite3"
        self.now = dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc)
        self.config = {
            "sections": {"Tools": {"all": True, "max_items": 1, "no_excerpt": True},
                         "中文": {"all": True}},
            "sources": [{"name": "Reader", "url": "https://example.org/feed", "section": "Tools"},
                        {"name": "更新", "url": "https://example.org/rss", "section": "中文"}],
        }
        self.path.write_text(json.dumps(self.config), encoding="utf-8")

    def import_items(self, extra=False):
        def fetch(url):
            titles = (["First", "Straße 100%_off", "第三篇"] if url.endswith("feed")
                      else ["第三篇", "第四篇", "Café"])
            if extra:
                titles = ["New"]
            return [{"url": f"https://example.org/story/{title.replace(' ', '-')}",
                     "title": title, "summary": "summary-marker", "published": None}
                    for title in titles]

        return radar.run(self.path, now=self.now, fetch=fetch)

    def command(self, *args, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(radar, "run") as collect, patch("urllib.request.urlopen") as network, \
             redirect_stdout(out), redirect_stderr(err):
            try:
                result = radar.main(["--config", str(self.path), *map(str, args)])
            except SystemExit as exc:
                result = exc.code
            collect.assert_not_called()
            network.assert_not_called()
        self.assertEqual(result, expected, err.getvalue())
        self.assertNotIn("summary-marker", out.getvalue() + err.getvalue())
        if expected:
            self.assertEqual(out.getvalue(), "")
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def snapshot(self):
        return {p.relative_to(self.root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*")}

    def test_overflow_is_retrievable_even_after_a_second_digest(self):
        report, count, _ = self.import_items()
        self.assertEqual(count, 5)
        first = report.read_text(encoding="utf-8")
        self.assertIn("另有 2 条", first)
        self.assertIn("--history", first)
        self.assertNotIn("Straße", first)
        self.assertEqual(self.import_items()[1], 0)
        before = self.snapshot()
        result = self.command("--history", "--section", "Tools")
        self.assertTrue(result["available"])
        self.assertIsNone(result["next_before"])
        self.assertEqual([r["title"] for r in result["items"]], ["第三篇", "Straße 100%_off", "First"])
        for item in result["items"]:
            self.assertEqual(set(item), {"url", "title", "source", "section", "published", "score", "seen_at"})
            self.assertEqual(item["seen_at"], self.now.isoformat())
            self.assertEqual(item["section"], "Tools")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.import_items()[1], 0)

    def test_section_and_literal_title_search_use_stored_values(self):
        self.import_items()
        # Older entries stay findable even after the source has been removed.
        self.path.write_text("{}", encoding="utf-8")
        for query in ("strasse", "%_", "100%", "_off"):
            with self.subTest(query=query):
                matches = self.command("--history", "--title", query)["items"]
                self.assertEqual([m["title"] for m in matches], ["Straße 100%_off"])
        self.assertEqual(self.command("--history", "--title", "CAFE\u0301")["items"][0]["title"], "Café")
        self.assertEqual(self.command("--history", "--title", "第三篇", "--section", "中文")["items"], [])
        self.assertEqual(len(self.command("--history", "--title", "篇", "--section", "中文")["items"]), 1)
        self.assertEqual(self.command("--history", "--title", "summary-marker")["items"], [])
        for section in ("tools", "Tools' OR 1=1 --", "Too%"):
            self.assertEqual(self.command("--history", "--section", section)["items"], [])

    def test_pages_remain_stable_if_new_rows_arrive_between_reads(self):
        self.import_items()
        all_rows = self.command("--history")["items"]
        result = self.command("--history", "--limit", 2)
        seen = list(result["items"])
        self.assertIsNotNone(result["next_before"])
        self.import_items(extra=True)
        for _ in range(2):
            result = self.command("--history", "--limit", 2, "--before", result["next_before"])
            seen.extend(result["items"])
        self.assertIsNone(result["next_before"])
        self.assertEqual(seen, all_rows)
        self.assertEqual(self.command("--history", "--limit", 1)["items"][0]["title"], "New")
        self.assertEqual(self.command("--history", "--before", 1)["items"], [])

    def test_filtered_page_only_advances_when_more_matches_exist(self):
        self.import_items()
        result = self.command("--history", "--limit", 1, "--section", "中文")
        self.assertEqual(result["items"][0]["title"], "Café")
        result = self.command("--history", "--limit", 1, "--section", "中文",
                              "--before", result["next_before"])
        self.assertEqual(result["items"][0]["title"], "第四篇")
        self.assertIsNone(result["next_before"])

    def test_failed_refresh_can_still_read_history_without_logging_http_details(self):
        self.import_items()
        before = self.snapshot()
        errors = [radar.urllib.error.HTTPError("https://example.org/", 404, "feed-marker", {}, io.BytesIO())
                  for _ in self.config["sources"]]
        for error in errors:
            self.addCleanup(error.close)
        with patch("urllib.request.urlopen", side_effect=errors), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(radar.main(["--config", str(self.path)]), 1)
        self.assertTrue(all(error.closed for error in errors))
        self.assertIn("HTTP 404", err.getvalue())
        self.assertIn("--history", err.getvalue())
        self.assertNotIn("feed-marker", err.getvalue())
        self.assertEqual(len(self.command("--history")["items"]), 5)
        self.assertEqual(before, self.snapshot())

    def test_json_can_round_trip_through_an_ascii_pipe(self):
        self.import_items()
        with io.TextIOWrapper(io.BytesIO(), encoding="ascii") as stdout, redirect_stdout(stdout):
            self.assertEqual(radar.main(["--config", str(self.path), "--history", "--section", "中文"]), 0)
            stdout.flush()
            items = json.loads(stdout.buffer.getvalue())["items"]
        self.assertEqual([r["title"] for r in items], ["Café", "第四篇"])

    def test_no_database_is_distinct_from_no_match_and_creates_nothing(self):
        before = self.snapshot()
        result = self.command("--history")
        self.assertEqual(result, {"items": [], "next_before": None, "available": False})
        self.assertEqual(before, self.snapshot())
        self.import_items()
        empty = self.command("--history", "--title", "not here")
        self.assertEqual(empty, {"items": [], "next_before": None, "available": True})

    def test_invalid_or_mixed_arguments_cannot_start_a_digest_or_import(self):
        before = self.snapshot()
        for args in (("--limit", 4), ("--title", "x"), ("--section", "x"), ("--before", 3),
                     ("--history", "--import-opml", "x"), ("--history", "--output", "unused"),
                     ("--history", "--limit", 0), ("--history", "--limit", 101),
                     ("--history", "--before", -1), ("--history", "--before", 2**63),
                     ("--history", "--title", "  "), ("--history", "--section", "")):
            with self.subTest(args=args):
                self.command(*args, expected=2)
        self.assertEqual(before, self.snapshot())

    def test_corrupt_or_incompatible_files_are_never_reinitialized(self):
        self.db.parent.mkdir()
        for data in (b"summary-marker", b""):
            with self.subTest(length=len(data)):
                self.db.write_bytes(data)
                before = self.snapshot()
                error = self.command("--history", expected=1)
                self.assertIn("history", error)
                self.assertEqual(before, self.snapshot())

    def test_existing_schema_is_read_only_even_with_a_pending_writer(self):
        self.import_items()
        connect = sqlite3.connect
        with closing(connect(self.db)) as writer:
            writer.execute("UPDATE items SET title='uncommitted'")
            with patch("sqlite3.connect", wraps=connect) as opened:
                result = self.command("--history")
            writer.rollback()
        self.assertEqual(len(result["items"]), 5)
        self.assertNotIn("uncommitted", str(result))
        opened.assert_called_once()
        self.assertEqual(opened.call_args.args[0], self.db.resolve().as_uri() + "?mode=ro")
        self.assertTrue(opened.call_args.kwargs["uri"])

    def test_old_invalid_urls_are_not_republished_and_summary_is_not_selected(self):
        self.import_items()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE items SET url='file:///invalid' WHERE title='First'")
            db.execute("UPDATE items SET summary=CAST(X'FF' AS TEXT)")
        result = self.command("--history", "--title", "First")
        self.assertIsNone(result["items"][0]["url"])
        self.assertEqual(len(self.command("--history")["items"]), 5)


if __name__ == "__main__":
    unittest.main()

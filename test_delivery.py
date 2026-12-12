"""Offline delivery checks with a separate SQLite database per test."""

import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import radar


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "config.json"
        self.now = dt.datetime(2026, 9, 15, 12, tzinfo=dt.timezone.utc)
        self.reports = self.root / "reports"
        self.archive = self.reports / "2026-09-15_120000.md"
        self.config = {
            "sections": {"Books": {"terms": ["fiction"]}, "Tools": {"terms": ["reader"]}},
            "sources": [
                {"name": "Bookshelf", "section": "Books", "url": "https://example.org/books"},
                {"name": "Software", "section": "Tools", "url": "https://example.org/tools"},
            ],
        }
        self.write_config()

    def write_config(self):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")

    @staticmethod
    def fetch(url):
        return [{
            "title": "Reader update", "summary": "", "published": None,
            "url": "https://example.org/story?utm_source=" + url.rsplit("/", 1)[-1],
        }]

    def collect(self):
        return radar.run(self.path, now=self.now, fetch=self.fetch)

    def test_an_earlier_unmatched_source_does_not_claim_the_url(self):
        report, count, errors = self.collect()
        self.assertEqual((count, errors), (1, []))
        self.assertIn("Software", report.read_text(encoding="utf-8"))
        with closing(sqlite3.connect(self.root / "state" / "radar.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT url, section, score FROM items").fetchall(),
                             [("https://example.org/story", "Tools", 3)])
        self.assertEqual(self.collect()[1], 0)

    def test_unmatched_urls_can_qualify_after_a_config_change(self):
        self.config["sources"] = self.config["sources"][:1]
        self.write_config()
        self.assertEqual(self.collect()[1], 0)
        self.config["sections"]["Books"]["all"] = True
        self.write_config()
        self.assertEqual(self.collect()[1], 1)

    def test_below_threshold_and_excluded_copies_leave_the_url_available(self):
        self.config["sections"]["Books"].update(terms=["reader"], min_score=4)
        self.config["sections"]["Hidden"] = {"all": True, "exclude_titles": ["Update"]}
        self.config["sources"].insert(1, {
            "name": "Hidden copy", "section": "Hidden", "url": "https://example.org/other",
        })
        self.write_config()
        report, count, _ = self.collect()
        self.assertEqual(count, 1)
        self.assertIn("Software", report.read_text(encoding="utf-8"))

    def test_first_eligible_source_wins_and_same_second_archives_are_unique(self):
        self.config["sections"]["Books"]["all"] = True
        self.write_config()
        first, count, _ = self.collect()
        original = first.read_bytes()
        self.assertEqual(first, self.archive)
        self.assertEqual(count, 1)
        self.assertIn(b"Bookshelf", original)
        self.assertNotIn(b"Software", original)
        second, count, _ = self.collect()
        self.assertEqual(count, 0)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual((self.reports / "latest.md").read_bytes(), second.read_bytes())

    def test_output_failure_keeps_the_previous_digest_and_allows_retry(self):
        self.config["sources"] = self.config["sources"][1:]
        self.write_config()
        self.reports.mkdir()
        latest = self.reports / "latest.md"
        latest.write_bytes(b"previous")
        with patch.object(Path, "replace", side_effect=OSError("write failed")):
            with self.assertRaisesRegex(OSError, "write failed"):
                self.collect()
        self.assertEqual(latest.read_bytes(), b"previous")
        self.assertEqual(list(self.reports.iterdir()), [latest])
        self.assertEqual(self.collect()[1], 1)

    def test_two_collectors_never_clobber_an_archive_or_double_count(self):
        self.config["sources"] = self.config["sources"][1:]
        self.write_config()
        self.reports.mkdir()
        self.archive.write_bytes(b"pre-existing archive")
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: self.collect(), range(2)))
        self.assertEqual(self.archive.read_bytes(), b"pre-existing archive")
        self.assertEqual(sorted(row[1] for row in results), [0, 1])
        texts = [report.read_bytes() for report, _, _ in results]
        self.assertEqual(len(set(texts)), 2)
        self.assertIn((self.reports / "latest.md").read_bytes(), texts)

    def test_total_failure_does_not_publish_or_replace_existing_reports(self):
        self.reports.mkdir()
        latest = self.reports / "latest.md"
        latest.write_bytes(b"previous")
        def offline(url):
            raise TimeoutError("unavailable")

        with self.assertRaisesRegex(RuntimeError, "all feeds failed"):
            radar.run(self.path, now=self.now, fetch=offline)
        self.assertEqual(latest.read_bytes(), b"previous")
        self.assertFalse(self.archive.exists())

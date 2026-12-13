"""Publication timestamps and collection limits with only synthetic feeds."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import radar


class PublicationTests(unittest.TestCase):
    def test_same_instant_in_rss_and_atom(self):
        expected = dt.datetime(2026, 1, 1, 16, 30, tzinfo=dt.timezone.utc)
        for stamp in (
            "Fri, 02 Jan 2026 00:30:00 +0800", "2 Jan 2026 00:30 +08:00",
            "Fri, 02 Jan 2026 00:30:00+0800 (local)",
            "Thu, 01 Jan 2026 11:30:00 EST", "Thu, 01 Jan 2026 16:30:00 GMT",
            "Thu, 01 Jan 2026 16:30:00 UTC", "1 Jan 2026 16:30 -0000",
            "2026-01-02T00:30:00+08:00", "2026-01-02T00:30:00+0800",
            "2026-01-01T16:30:00Z", "2026-01-01 16:30:00", "2026-01-01T16:30:00.0Z",
            "20260102T003000+08", "20260101T1630Z", "Thu Jan  1 16:30:00 2026",
            "Thursday, 01-Jan-26 16:30:00 GMT",
        ):
            with self.subTest(stamp=stamp):
                self.assertEqual(radar.published_at(stamp), expected)

    def test_invalid_offsets_are_not_normalized_into_a_different_time(self):
        for zone in ("+00:60", "-0160", "+1361", "-2399", "+2460", "+24:00",
                     "+080", "+01:5", "JST", "XYZ", "+0800 GMT"):
            for prefix in ("2 Jan 2026 00:30:00 ", "2026-01-02T00:30:00"):
                with self.subTest(stamp=prefix + zone):
                    self.assertIsNone(radar.published_at(prefix + zone))

    def test_fractions_date_only_and_impossible_values(self):
        self.assertEqual(radar.published_at("2024-02-29"),
                         dt.datetime(2024, 2, 29, tzinfo=dt.timezone.utc))
        self.assertEqual(radar.published_at("2026-01-02T00:00:00.1234567+05:45"),
                         dt.datetime(2026, 1, 1, 18, 15, 0, 123456, tzinfo=dt.timezone.utc))
        for value in ("2025-02-29", "1 Jan 2026 25:00 GMT", "2026-01-01T10:60:00Z",
                      "2026-01-01T12:34.567Z", "2026-01-01T12:34:56+24",
                      "9999-12-31T23:59:59-05:00", None, ""):
            with self.subTest(value=value):
                self.assertIsNone(radar.published_at(value))


class WindowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.json"
        self.config = {
            "lookback_days": 0.5,
            "sections": {"Demo": {"all": True}},
            "sources": [{"name": "Example", "section": "Demo", "url": "https://example.org/feed"}],
        }
        self.now = dt.datetime(2026, 1, 2, 4, 30, tzinfo=dt.timezone.utc)

    def run_feed(self, fetch):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")
        return radar.run(self.path, self.now, fetch)

    def test_inclusive_cutoff_and_undated_article_survive_without_old_items(self):
        data = b"""<rss><channel>
          <item><title>Before</title><link>https://example.org/old</link>
          <pubDate>2 Jan 2026 00:29:59 +08:00</pubDate></item>
          <item><title>Boundary</title><link>https://example.org/at</link>
          <pubDate>2 Jan 2026 00:30:00 +0800</pubDate></item>
          <item><title>Undated</title><link>https://example.org/unknown</link>
          <pubDate>1 Jan 2025 00:00:00 +0060</pubDate></item>
        </channel></rss>"""
        report, count, errors = self.run_feed(lambda url: radar.parse_feed(data))
        self.assertEqual((count, errors), (2, []))
        text = report.read_text(encoding="utf-8")
        self.assertNotIn("Before", text)
        self.assertIn("Boundary", text)
        self.assertIn("Undated", text)
        self.assertIn("日期：未提供", text)
        records = {row["title"]: row["published"] for row in radar.history(self.path)["items"]}
        self.assertEqual(records, {"Boundary": "2026-01-01T16:30:00+00:00", "Undated": ""})

    def test_invalid_lookback_fails_before_a_request_or_any_output(self):
        fetch = Mock(return_value=[])
        for days in (True, -1, 1e-14, 10**20, float("inf"), float("nan"), "21", None):
            with self.subTest(days=days):
                self.config["lookback_days"] = days
                with self.assertRaisesRegex(ValueError, "lookback_days"):
                    self.run_feed(fetch)
        fetch.assert_not_called()
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_bad_display_and_score_limits_fail_before_any_feed_is_read(self):
        fetch = Mock(return_value=[])
        for name, values in (
            ("max_items", (-1, 0.5, True, "5", None)),
            ("min_score", (-1, True, "2", None, float("inf"), float("nan"))),
        ):
            for value in values:
                with self.subTest(name=name, value=value):
                    self.config["sections"]["Other"] = {name: value}
                    with self.assertRaisesRegex(ValueError, name):
                        self.run_feed(fetch)
        fetch.assert_not_called()
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_zero_limit_still_saves_matching_history(self):
        self.config["lookback_days"] = 0
        self.config["sections"]["Demo"]["max_items"] = 0
        entry = {"title": "Example story", "url": "https://example.org/story",
                 "summary": "", "published": self.now}
        report, count, errors = self.run_feed(lambda url: [entry])
        self.assertEqual((count, errors), (1, []))
        self.assertNotIn(entry["title"], report.read_text(encoding="utf-8"))
        self.assertIn("另有 1 条", report.read_text(encoding="utf-8"))
        self.assertEqual(radar.history(self.path)["items"][0]["title"], entry["title"])

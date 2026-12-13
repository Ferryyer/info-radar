"""Offline checks for feed text at the Markdown boundary."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import radar


class BriefingTests(unittest.TestCase):
    now = dt.datetime(2026, 9, 14, 17, 30, tzinfo=dt.timezone.utc)

    def render(self, **changes):
        entry = {
            "title": "News", "url": "https://example.org/story(1)?a=3&b=5",
            "section": "Reading / Tools", "source": "Reader",
            "summary": "", "score": 1, "published": self.now.isoformat(),
        }
        entry.update(changes)
        return radar.digest([entry], [], self.now, {entry["section"]: {}})

    def test_literal_feed_text_and_explicit_article_link(self):
        text = self.render(
            title="![figure](plot.png) and **notes**",
            summary="[chapter](next) &copy; <em>text</em>",
            source="Series\n## Extra", section="Reading / [Tools]",
        )
        self.assertIn(r"## Reading / \[Tools\]", text)
        self.assertIn(r"\!\[figure\]", text)
        self.assertIn(r"\*\*notes\*\*", text)
        self.assertIn(r"\[chapter\]", text)
        self.assertIn(r"\&copy;", text)
        self.assertNotIn("<em>", text)
        self.assertNotIn("\n## Extra", text)
        self.assertIn("原文：<https://example.org/story(1)?a=3&b=5>", text)

    def test_section_names_failed_sources_and_control_characters(self):
        text = radar.digest([], [("![Reader](image)", "bad\n# text")], self.now,
                            {"A\u202eB\x00\nC 👩‍💻": {}})
        self.assertIn("## A B C 👩‍💻", text)
        self.assertIn(r"\!\[Reader\]", text)
        self.assertNotIn("\n# text", text)
        self.assertNotIn("\u202e", text)
        self.assertNotIn("\x00", text)

    def test_url_delimiters_and_unusable_destinations(self):
        self.assertIn("<https://example.org/a%3Eb%3Cc>", self.render(url="https://example.org/a>b<c"))
        self.assertIn("<https://example.org/a&%63opy;?x=1&y=2>",
                      self.render(url="https://example.org/a&copy;?x=1&y=2"))
        self.assertIn("<https://faß.example:443/news>", self.render(url="https://faß.example:443/news"))
        for value in ("file:///notes", "https://invalid>host/path", "plain text", "", None):
            with self.subTest(value=value):
                self.assertIn("原文：未提供", self.render(url=value))

    def test_address_like_text_is_literal_even_with_backticks(self):
        text = self.render(title="Contact reader@example.org or `editor`@example.org",
                           summary="https://example.org/notes www.example.org")
        self.assertIn("` reader@example.org `", text)
        self.assertIn("`` `editor`@example.org ``", text)
        self.assertIn(r"https\://example\.org/notes www\.example\.org", text)

    def test_publication_and_header_share_the_same_day_boundary(self):
        self.assertIn("2026-09-15 01:30 北京时间", self.render())
        for value, day in (
            ("2026-09-14T15:59:59+00:00", "2026-09-14"),
            ("2026-09-14T16:00:00+00:00", "2026-09-15"),
            ("2026-09-15T01:00:00+10:00", "2026-09-14"),
            ("2026-12-31T21:00:00Z", "2027-01-01"),
            ("9999-12-31T23:59:59+00:00", "9999-12-31 UTC"),
            ("", "未提供"),
        ):
            with self.subTest(value=value):
                self.assertIn("日期：" + day + "；", self.render(published=value))

    def test_rendering_does_not_change_saved_titles_links_or_times(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / "config.json"
            config.write_text(json.dumps({
                "sections": {"Reading": {"all": True}},
                "sources": [{"name": "[Editor]", "section": "Reading", "url": "https://example.org/feed"}],
            }), encoding="utf-8")

            def fetch(url):
                return radar.parse_feed(b"""<rss><channel><item>
                <title>[First] *issue*</title>
                <description>&amp;lt;em&amp;gt;Sample&amp;lt;/em&amp;gt;</description>
                <link>https://example.org/one?utm_source=sample&amp;page=2</link>
                <pubDate>Mon, 14 Sep 2026 17:30:00 GMT</pubDate>
                </item></channel></rss>""")

            report, count, _ = radar.run(config, self.now, fetch)
            self.assertEqual(count, 1)
            text = report.read_text(encoding="utf-8")
            self.assertIn(r"\[First\]", text)
            self.assertNotIn("<em>", text)
            self.assertIn("日期：2026-09-15", text)
            self.assertEqual(radar.run(config, self.now, fetch)[1], 0)
            row, = radar.history(config, title="[first]")["items"]
            self.assertEqual(row["title"], "[First] *issue*")
            self.assertEqual(row["source"], "[Editor]")
            self.assertEqual(row["published"], self.now.isoformat())
            self.assertEqual(row["url"], "https://example.org/one?page=2")

"""Offline URL resolution and isolation of damaged feed entries."""

import datetime as dt
import io
import json
import sqlite3
import tempfile
import unittest
import urllib.error
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import radar


class FeedResponse(io.BytesIO):
    def geturl(self):
        return "https://example.org/nested/feed.xml?private_parameter=1"


ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Relative</title><link href="../news/one?topic=a&amp;topic=b&amp;utm_source=mail"/></entry>
<entry><title>Other site</title><link href="//example.net/story"/></entry>
<entry><title>Invalid</title><link href="https://["/></entry>
<entry><title>Empty</title><link href="?"/></entry>
<entry><title>Fragment</title><link href="#top"/></entry>
</feed>"""


class FeedLinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.json"
        self.config = {
            "sections": {"Tools": {"all": True}},
            "sources": [{"name": name, "section": "Tools", "url": f"https://example.org/{name}"}
                        for name in ("one", "two")],
        }
        self.path.write_text(json.dumps(self.config), encoding="utf-8")

    def test_uses_final_feed_location_and_makes_no_article_requests(self):
        with patch.object(radar.urllib.request, "urlopen", return_value=FeedResponse(ATOM)) as fetch:
            entries = radar.fetch_feed("https://example.net/original")
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.kwargs["timeout"], 15)
        self.assertEqual([row["url"] for row in entries], [
            "https://example.org/news/one?topic=a&topic=b&utm_source=mail", "https://example.net/story",
        ])
        self.assertEqual(radar.parse_feed(ATOM), [])

    def test_nested_xml_base_and_alternate_fallbacks(self):
        entries = radar.parse_feed(b"""<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://example.org/news/">
        <entry xml:base="2026/"><title>One</title>
         <link rel="self" href="/not-an-article"/><link href="https://["/>
         <link rel="alternate" xml:base="../articles/" href="one"/></entry>
        <entry><title>Two</title><link href="two"/></entry>
        <entry><title>ID</title><id>https://example.org/three</id></entry>
        <entry><title>Opaque</title><id>relative-id</id></entry>
        <entry xml:base="https://["><title>Broken</title><link href="bad"/></entry>
        <entry xml:base="file:///"><title>Absolute</title><link href="https://example.org/four"/></entry>
        </feed>""")
        self.assertEqual([e["url"] for e in entries], [
            "https://example.org/news/articles/one", "https://example.org/news/two",
            "https://example.org/three", "https://example.org/four",
        ])

    def test_rss_channel_item_and_link_bases_and_rdf(self):
        rss = b"""<rss xml:base="/root/"><channel xml:base="news/">
        <item xml:base="more/"><title>One</title><link xml:base="nested/"> ../one </link></item>
        <item><title>Missing</title></item>
        <item><title>Two</title><link>/two</link></item>
        </channel></rss>"""
        rdf = b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
                xmlns="http://purl.org/rss/1.0/" xml:base="https://example.org/issues/">
        <item><title>Three</title><link>three</link></item></rdf:RDF>"""
        self.assertEqual([e["url"] for e in radar.parse_feed(rss, "https://example.org/a/b")],
                         ["https://example.org/root/news/more/one", "https://example.org/two"])
        self.assertEqual(radar.parse_feed(rdf)[0]["url"], "https://example.org/issues/three")

    def test_unusable_references_do_not_inherit_private_feed_queries(self):
        for value in ("", "?", "?#foo", "#top", "https:bad", "https://", "http://[",
                      "//", "https://example.org:99999/post", "//@example.net/item",
                      "file:///article", "mailto:reader", r"bad\name", "bad\nname"):
            with self.subTest(value=value):
                self.assertEqual(radar.article_url(value, "https://example.org/feed?private_parameter=1"), "")
        self.assertEqual(radar.article_url("?post=3", "https://example.org/feed?private_parameter=1"),
                         "https://example.org/feed?post=3")

    def test_relative_and_absolute_copies_share_an_archive_key(self):
        def fetch(url):
            if url.endswith("one"):
                return radar.parse_feed(ATOM, "https://example.org/nested/feed.xml")
            return radar.parse_feed(b"""<rss><channel>
                <item><title>Same</title><link>https://EXAMPLE.org/news/one?topic=a&amp;topic=b#top</link></item>
                </channel></rss>""")

        report, count, errors = radar.run(self.path, fetch=fetch)
        self.assertEqual((count, errors), (2, []))
        self.assertNotIn("utm_source", report.read_text(encoding="utf-8"))
        with closing(sqlite3.connect(self.path.parent / "state" / "radar.sqlite3")) as db:
            rows = db.execute("SELECT url, source FROM items ORDER BY title").fetchall()
            self.assertEqual(rows, [("https://example.net/story", "one"),
                                    ("https://example.org/news/one?topic=a&topic=b", "one")])
        self.assertEqual(radar.run(self.path, fetch=fetch)[1], 0)

    def test_bad_link_from_a_custom_fetcher_does_not_block_another_source(self):
        def fetch(url):
            link = "https://[" if url.endswith("one") else "https://example.org/story"
            return [{"title": "Title", "url": link, "summary": "", "published": None}]

        report, count, _ = radar.run(self.path, fetch=fetch)
        self.assertEqual(count, 1)
        self.assertIn("https://example.org/story", report.read_text(encoding="utf-8"))

    def test_out_of_range_utc_conversion_keeps_the_article_undated(self):
        self.assertIsNone(radar.published_at("0001-01-01T00:00:00+01:00"))
        self.assertEqual(radar.published_at("2026-09-15T01:00:00+08:00"),
                         dt.datetime(2026, 9, 14, 17, tzinfo=dt.timezone.utc))

    def test_feed_failures_keep_useful_details_without_copying_subscription_parameters(self):
        private = "https://example.org/feed?private_parameter=1"

        def fetch(url):
            if url.endswith("one"):
                raise urllib.error.HTTPError(private, 404, private, {}, None)
            return radar.parse_feed(ATOM, private)

        report, _, errors = radar.run(self.path, fetch=fetch)
        self.assertEqual(errors, [("one", "HTTP 404")])
        self.assertNotIn("private_parameter", report.read_text(encoding="utf-8"))
        with patch.object(radar.urllib.request, "urlopen", side_effect=urllib.error.URLError(private)):
            with self.assertRaisesRegex(RuntimeError, "all feeds failed") as error:
                radar.run(self.path)
        self.assertNotIn("private_parameter", str(error.exception))

    def test_unreadable_xml_reports_positions_when_available(self):
        with self.assertRaises(radar.ET.ParseError) as error:
            radar.parse_feed(b"<rss>")
        self.assertIn("invalid XML at line 1", radar.feed_error(error.exception))
        self.assertEqual(radar.feed_error(radar.ET.ParseError("details")), "invalid XML")

    def test_non_http_final_location_is_not_used_as_a_base(self):
        response = FeedResponse(ATOM)
        with patch.object(response, "geturl", return_value="file:///feed"), \
             patch.object(radar.urllib.request, "urlopen", return_value=response):
            with self.assertRaisesRegex(ValueError, "final feed URL"):
                radar.fetch_feed("https://example.org/feed")

    def test_payload_limit_and_scheme_still_apply(self):
        with patch.object(radar.urllib.request, "urlopen", return_value=FeedResponse(ATOM)) as fetch:
            with self.assertRaisesRegex(ValueError, "HTTP"):
                radar.fetch_feed("file:///feed")
            fetch.assert_not_called()
            with patch.object(radar, "MAX_FEED_BYTES", len(ATOM) - 1):
                with self.assertRaisesRegex(ValueError, "2 MB"):
                    radar.fetch_feed("https://example.org/feed")


if __name__ == "__main__":
    unittest.main()

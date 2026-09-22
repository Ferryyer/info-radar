import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import radar


RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><item><title>Biomedical sensor advances</title>
<link>https://example.org/paper?utm_source=mail</link>
<description>A new biosensor for imaging.</description>
<pubDate>Tue, 15 Sep 2026 08:00:00 GMT</pubDate></item></channel></rss>"""
ATOM = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom"><entry>
<title>Agent skills in research</title><link rel="alternate" href="https://example.org/agent"/>
<summary>Reusable tool use workflows</summary><updated>2026-09-15T08:00:00Z</updated>
</entry></feed>"""
RDF = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
 xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<item><title>Biomedical Engineering in Practice</title>
<link>https://example.org/nature</link><description>A study</description>
<dc:date>2026-09-15T08:00:00Z</dc:date></item></rdf:RDF>"""


class RadarTests(unittest.TestCase):
    def test_rss_and_atom(self):
        rss = radar.parse_feed(RSS)[0]
        atom = radar.parse_feed(ATOM)[0]
        rdf = radar.parse_feed(RDF)[0]
        self.assertEqual(rss["title"], "Biomedical sensor advances")
        self.assertEqual(atom["url"], "https://example.org/agent")
        self.assertEqual(radar.canonical_url(rss["url"]), "https://example.org/paper")
        self.assertEqual(atom["published"].tzinfo, dt.timezone.utc)
        self.assertEqual(rdf["title"], "Biomedical Engineering in Practice")

    def test_title_weight_and_word_boundaries(self):
        entry = {"title": "Agent skills", "summary": "Reagent kit and tool use"}
        section = {"terms": ["agent", "skills", "tool use"]}
        self.assertEqual(radar.match(entry, section, {}), 7)
        self.assertEqual(radar.match({"title": "Reagent kit", "summary": ""},
                                     {"terms": ["agent"]}, {}), 0)
        self.assertEqual(radar.match({"title": "Publisher Correction: Agent skills", "summary": ""},
                                     {"exclude_titles": ["Publisher Correction"]}, {"all": True}), 0)

    def test_digest_caps_each_section(self):
        now = dt.datetime(2026, 9, 15, 12, tzinfo=dt.timezone.utc)
        items = [{"title": "Poem " + str(i), "url": "https://example.org/" + str(i),
                  "summary": "Poem excerpt", "source": "journal", "section": "Poetry", "published": "", "score": 1}
                 for i in range(3)]
        report = radar.digest(items, [], now, {"Poetry": {"max_items": 1, "no_excerpt": True}})
        self.assertEqual(report.count("  - 原文："), 1)
        self.assertIn("另有 2 条", report)
        self.assertNotIn("Poem excerpt", report)
        self.assertIn("北京时间", report)

    def test_run_deduplicates_and_keeps_reports(self):
        with tempfile.TemporaryDirectory() as location:
            path = Path(location) / "config.json"
            path.write_text(json.dumps({
                "sections": {"BME": {"terms": ["biosensor"]}, "Literature": {"all": True}},
                "sources": [
                    {"name": "journal", "section": "BME", "url": "https://example.org/rss"},
                    {"name": "poetry", "section": "Literature", "url": "https://example.org/atom"},
                ],
            }), encoding="utf-8")
            now = dt.datetime(2026, 9, 15, 12, tzinfo=dt.timezone.utc)
            def fetch(url):
                return radar.parse_feed(RSS if url.endswith("rss") else ATOM)
            first, count, errors = radar.run(path, now=now, fetch=fetch)
            self.assertEqual((count, errors), (2, []))
            self.assertIn("## Literature", first.read_text(encoding="utf-8"))
            second, count, errors = radar.run(path, now=now + dt.timedelta(seconds=1), fetch=fetch)
            self.assertEqual((count, errors), (0, []))
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())

    def test_partial_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as location:
            path = Path(location) / "config.json"
            path.write_text(json.dumps({
                "sections": {"BME": {"min_score": 2, "terms": ["unmatched"]}},
                "sources": [
                    {"name": "bad", "section": "BME", "url": "https://example.org/bad"},
                    {"name": "good", "section": "BME", "all": True, "url": "https://example.org/good"},
                ],
            }), encoding="utf-8")
            def fetch(url):
                if url.endswith("bad"):
                    raise TimeoutError("source unreachable")
                return radar.parse_feed(RSS)
            report, count, errors = radar.run(path, now=dt.datetime(2026, 9, 15, 12,
                                                               tzinfo=dt.timezone.utc), fetch=fetch)
            self.assertEqual(count, 1)
            self.assertEqual(len(errors), 1)
            self.assertIn("抓取失败", report.read_text())


if __name__ == "__main__":
    unittest.main()

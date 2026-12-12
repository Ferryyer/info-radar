import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import radar

SAMPLE = Path(__file__).with_name("examples") / "subscriptions.opml"


class OpmlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "feeds.opml"
        self.input.write_bytes(SAMPLE.read_bytes())
        self.output = self.root / "local" / "config.json"

    def invoke(self, *extra, expected=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("urllib.request.urlopen") as request, patch("sqlite3.connect") as db:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = radar.main(["--import-opml", str(self.input), *map(str, extra)])
            request.assert_not_called()
            db.assert_not_called()
        self.assertEqual(code, expected, stderr.getvalue())
        if expected:
            self.assertEqual(stdout.getvalue(), "")
            self.assertIn("radar failed", stderr.getvalue())
            return stderr.getvalue()
        self.assertEqual(stderr.getvalue(), "")
        return json.loads(stdout.getvalue())

    def test_preview_only_counts_feeds_and_never_touches_runtime_state(self):
        self.assertEqual(self.invoke(), {"added": 3, "duplicates": 1, "skipped": 1, "new_sections": 3})
        self.assertEqual(list(self.root.iterdir()), [self.input])
        self.assertEqual(self.input.read_bytes(), SAMPLE.read_bytes())

    def test_version_matches_the_plugin_manifest(self):
        manifest = SAMPLE.parents[1] / ".claude-plugin" / "plugin.json"
        version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as exit_info:
            radar.main(["--version"])
        self.assertEqual(exit_info.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"Info Radar {version}")

    def test_import_preserves_folder_order_and_distinct_queries(self):
        self.invoke("--output", self.output)
        config = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(list(config["sections"]), ["Reading", "Reading / Tools", "Imported"])
        self.assertEqual([s["name"] for s in config["sources"]], ["Notes", "Tools weekly", "诗歌"])
        self.assertEqual(config["sources"][2]["url"], "https://example.org/news?topic=poetry")
        self.assertTrue(all(section["all"] for section in config["sections"].values()))
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])
        if os.name == "posix":
            self.assertEqual(self.output.stat().st_mode & 0o077, 0)

        def fetch(url):
            return [{"title": "Example", "url": url, "summary": "", "published": None}]

        report, count, errors = radar.run(self.output, fetch=fetch)
        self.assertEqual((count, errors), (3, []))
        self.assertIn("## Reading / Tools", report.read_text(encoding="utf-8"))

    def test_merge_keeps_existing_rules_and_repeated_import_is_stable(self):
        base = self.root / "base.json"
        existing = {
            "lookback_days": 7,
            "sections": {"Reading": {"terms": ["libraries"], "max_items": 4}},
            "sources": [{"name": "Get tools", "url": "https://EXAMPLE.ORG/news?topic=tools",
                         "section": "Reading"}],
        }
        base.write_text(json.dumps(existing), encoding="utf-8")
        first = self.invoke("--config", base, "--output", self.output)
        self.assertEqual(first, {"added": 2, "duplicates": 2, "skipped": 1, "new_sections": 1})
        merged = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(merged["sections"]["Reading"], existing["sections"]["Reading"])
        self.assertEqual(merged["sources"][0], existing["sources"][0])
        self.assertEqual(merged["lookback_days"], 7)
        self.assertEqual(base.read_text(encoding="utf-8"), json.dumps(existing))
        another = self.output.with_name("another.json")
        second = self.invoke("--config", self.output, "--output", another)
        self.assertEqual(second, {"added": 0, "duplicates": 4, "skipped": 1, "new_sections": 0})
        self.assertEqual(another.read_bytes(), self.output.read_bytes())

    def test_existing_output_and_input_are_never_overwritten(self):
        self.output.parent.mkdir()
        self.output.write_bytes(b"keep")
        for path in (self.input, self.output):
            original = path.read_bytes()
            self.invoke("--output", path, expected=1)
            self.assertEqual(path.read_bytes(), original)

    def test_namespaced_opml_bom_unnamed_feeds_and_comments(self):
        self.input.write_text(
            '<opml xmlns="urn:example"><body>'
            '<outline isComment="true"><outline xmlUrl="https://example.org/hidden"/></outline>'
            '<outline xmlurl="HTTP://EXAMPLE.ORG:80"/>'
            '<outline text="Site" xmlUrl="https://example.org/"/>'
            '<outline title="Area" xmlUrl="https://example.org/news?a=1&amp;b=%2F"/>'
            '<outline type="include" url="https://example.org/another.opml"/>'
            '</body></opml>', encoding="utf-8-sig",
        )
        config, stats = radar.import_opml(self.input)
        self.assertEqual(stats["added"], 3)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(config["sources"][0], {
            "name": "example.org", "section": "Imported", "url": "http://example.org/",
        })
        self.assertTrue(config["sources"][2]["url"].endswith("?a=1&b=%2F"))

    def test_invalid_urls_are_skipped_without_echoing_them(self):
        invalid = [
            "mailto:invalid", "file:document", "http://", "https://example.org:bad/test",
            "https://reader@example.org/private", "https://invalid address", "https://[",
        ]
        self.input.write_text("<opml><body>" + "".join(
            f'<outline xmlUrl="{url}"/>' for url in invalid
        ) + "</body></opml>", encoding="utf-8")
        error = self.invoke("--output", self.output, expected=1)
        self.assertIn(f"{len(invalid)} skipped", error)
        self.assertNotIn("example.org", error)
        self.assertFalse(self.output.exists())

    def test_international_names_and_escaped_queries_remain_usable(self):
        url = radar.subscription_url("https://例子.example/新闻?q=诗&next=%2F&b=1&b=2")
        self.assertEqual(url, "https://xn--fsqu00a.example/%E6%96%B0%E9%97%BB?q=%E8%AF%97&next=%2F&b=1&b=2")
        self.assertEqual(radar.subscription_url(url), url)

    def test_invalid_base_never_creates_a_partial_config(self):
        base = self.root / "base.json"
        for config in (
            {}, {"sources": [], "sections": {"Bad": None}},
            {"sources": [{"url": "https://example.org", "section": "Missing", "name": "A"}],
             "sections": {}},
        ):
            base.write_text(json.dumps(config), encoding="utf-8")
            self.invoke("--config", base, "--output", self.output, expected=1)
            self.assertFalse(self.output.exists())

    def test_invalid_documents_fail_before_creating_output(self):
        for data in (
            b"<opml>", b"<rss><body/></rss>", b"<opml/>",
            b'<!DOCTYPE opml><opml><body><outline xmlUrl="https://example.org"/></body></opml>',
            b"x" * (radar.MAX_OPML_BYTES + 1),
            b'<opml><body><outline text="' + b"a" * 513 +
            b'"><outline xmlUrl="https://example.org/"/></outline></body></opml>',
        ):
            with self.subTest(prefix=data[:16]):
                self.input.write_bytes(data)
                self.invoke("--output", self.output, expected=1)
                self.assertFalse(self.output.parent.exists())

    def test_output_without_import_cannot_trigger_a_normal_run(self):
        with patch.object(radar, "run") as run, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                radar.main(["--output", str(self.output)])
        self.assertEqual(error.exception.code, 2)
        run.assert_not_called()

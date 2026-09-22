#!/usr/bin/env python3
"""Small RSS/Atom radar: collect, filter, deduplicate, and write a digest."""

import argparse
import datetime as dt
import email.utils
import html
import json
import re
import sqlite3
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ATOM = "{http://www.w3.org/2005/Atom}"
RSS1 = "{http://purl.org/rss/1.0/}"
DC = "{http://purl.org/dc/elements/1.1/}"
MAX_FEED_BYTES = 2_000_000


def clean(value):
    value = re.sub(r"<[^>]*>", " ", value or "")
    return " ".join(html.unescape(value).split())


def canonical_url(value):
    parts = urlsplit(value)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                       urlencode(query), ""))


def published_at(value):
    if not value:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def parse_feed(payload):
    root = ET.fromstring(payload)
    entries = []
    if root.tag == ATOM + "feed":
        for node in root.findall(ATOM + "entry"):
            links = node.findall(ATOM + "link")
            link = next((n.get("href", "") for n in links
                         if n.get("rel", "alternate") == "alternate"), "")
            entries.append({
                "title": clean(node.findtext(ATOM + "title")),
                "url": link or clean(node.findtext(ATOM + "id")),
                "summary": clean(node.findtext(ATOM + "summary") or node.findtext(ATOM + "content")),
                "published": published_at(node.findtext(ATOM + "published")
                                          or node.findtext(ATOM + "updated")),
            })
    elif root.tag == "rss" or root.tag.endswith("}RDF"):
        is_rdf = root.tag.endswith("}RDF")
        nodes = root.findall(RSS1 + "item") if is_rdf else root.findall("./channel/item")
        tag = RSS1 if is_rdf else ""
        for node in nodes:
            entries.append({
                "title": clean(node.findtext(tag + "title")),
                "url": clean(node.findtext(tag + "link")),
                "summary": clean(node.findtext(tag + "description")),
                "published": published_at(node.findtext("pubDate") or node.findtext(DC + "date")),
            })
    else:
        raise ValueError("unsupported feed format")
    return [entry for entry in entries if entry["title"] and entry["url"].startswith(("http://", "https://"))]


def fetch_feed(url):
    if not url.startswith(("https://", "http://")):
        raise ValueError("feed URL must be HTTP(S)")
    request = urllib.request.Request(url, headers={"User-Agent": "PersonalInfoRadar/1.0 (+RSS reader)"})
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = response.read(MAX_FEED_BYTES + 1)
    if len(payload) > MAX_FEED_BYTES:
        raise ValueError("feed exceeds 2 MB")
    return parse_feed(payload)


def match(entry, section, source):
    title = entry["title"].casefold()
    if any(term.casefold() in title for term in section.get("exclude_titles", [])):
        return 0
    if source.get("all", False) or section.get("all", False):
        return 1
    def present(term, value):
        term = term.casefold()
        value = value.casefold()
        if re.search(r"[a-z]", term):
            return bool(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", value))
        return term in value
    return sum(3 if present(term, entry["title"]) else 1 if present(term, entry["summary"]) else 0
               for term in section.get("terms", []))


def digest(items, errors, now, sections):
    local_time = now.astimezone(dt.timezone(dt.timedelta(hours=8)))
    lines = ["# 信息雷达 · " + local_time.strftime("%Y-%m-%d %H:%M 北京时间"),
             "", "新收录匹配项：{}。以下按匹配度展示；匹配分不是质量评判。摘要来自 RSS/Atom，未经 AI 事实核查。".format(len(items)), ""]
    for section, settings in sections.items():
        lines.extend(["## " + section, ""])
        group = [entry for entry in items if entry["section"] == section]
        if not group:
            lines.extend(["本次无新匹配项。", ""])
            continue
        ordered = sorted(group, key=lambda e: (e["score"], e["published"] or ""), reverse=True)
        limit = settings.get("max_items", 10)
        for entry in ordered[:limit]:
            lines.extend(["- " + entry["title"],
                          "  - 来源：{}；日期：{}；匹配分：{}".format(
                              entry["source"], entry["published"][:10] if entry["published"] else "未提供", entry["score"]),
                          "  - 原文：" + entry["url"]])
            if entry["summary"] and not settings.get("no_excerpt", False):
                preview = " ".join(entry["summary"].split()[:20])[:160]
                lines.append("  - 摘要：" + preview)
        lines.append("")
        if len(ordered) > limit:
            lines.extend(["另有 {} 条匹配项已保存在本地数据库，可继续调整关键词筛选。".format(len(ordered) - limit), ""])
    if errors:
        lines.extend(["## 抓取失败", ""])
        lines.extend("- {}：{}".format(name, reason) for name, reason in errors)
        lines.append("")
    return "\n".join(lines) + "\n"


def run(config_path, now=None, fetch=fetch_feed):
    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    sources = config["sources"]
    sections = config["sections"]
    if not sources or not sections:
        raise ValueError("configure at least one source and section")
    state_dir = config_path.parent / "state"
    report_dir = config_path.parent / "reports"
    state_dir.mkdir(exist_ok=True)
    report_dir.mkdir(exist_ok=True)
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(days=config.get("lookback_days", 21))
    fresh, errors, successes = [], [], 0
    with sqlite3.connect(str(state_dir / "radar.sqlite3")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS items (url TEXT PRIMARY KEY, title TEXT, source TEXT, "
                   "section TEXT, summary TEXT, published TEXT, score INTEGER, seen_at TEXT)")
        for source in sources:
            name, section_name = source["name"], source["section"]
            if section_name not in sections:
                raise ValueError("unknown section: " + section_name)
            try:
                entries = fetch(source["url"])
                successes += 1
            except Exception as exc:
                errors.append((name, "{}: {}".format(type(exc).__name__, exc)))
                continue
            for entry in entries:
                if entry["published"] and entry["published"] < cutoff:
                    continue
                score = match(entry, sections[section_name], source)
                url = canonical_url(entry["url"])
                if not url:
                    continue
                published = entry["published"].isoformat() if entry["published"] else ""
                cursor = db.execute("INSERT OR IGNORE INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                    (url, entry["title"], name, section_name,
                                     entry["summary"], published, score, now.isoformat()))
                selected = score and (source.get("all", False) or sections[section_name].get("all", False)
                                      or score >= sections[section_name].get("min_score", 1))
                if cursor.rowcount and selected:
                    fresh.append({**entry, "url": url, "source": name, "section": section_name,
                                  "published": published, "score": score})
        db.commit()
    if successes == 0:
        raise RuntimeError("all feeds failed: " + "; ".join("{}: {}".format(*error) for error in errors))
    text = digest(fresh, errors, now, sections)
    report = report_dir / (now.strftime("%Y-%m-%d_%H%M%S") + ".md")
    report.write_text(text, encoding="utf-8")
    (report_dir / "latest.md").write_text(text, encoding="utf-8")
    return report, len(fresh), errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(Path(__file__).with_name("config.json")))
    args = parser.parse_args()
    try:
        report, count, errors = run(args.config)
    except (OSError, ValueError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
        print("radar failed: " + str(exc), file=sys.stderr)
        return 1
    print("{} new items; {} feed errors; report: {}".format(count, len(errors), report))
    return 0


if __name__ == "__main__":
    sys.exit(main())

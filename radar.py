#!/usr/bin/env python3
"""Build RSS/Atom digests, read local history or import OPML subscriptions offline."""

import argparse
import datetime as dt
import email.utils
import html
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import closing, suppress
from itertools import count
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

VERSION = "1.2.1"
ATOM = "{http://www.w3.org/2005/Atom}"
RSS1 = "{http://purl.org/rss/1.0/}"
DC = "{http://purl.org/dc/elements/1.1/}"
XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
MAX_FEED_BYTES = 2_000_000
MAX_OPML_BYTES = 2_000_000
BEIJING = dt.timezone(dt.timedelta(hours=8))
OFFSET_HOURS = r"[+-](?:[01][0-9]|2[0-3])"
OFFSET = OFFSET_HOURS + r":?[0-5][0-9]"
ISO_DATE = re.compile(
    r"(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8})"
    r"(?:[Tt ](?P<clock>[0-9]{2}:[0-9]{2}(?::[0-9]{2})?|[0-9]{4}(?:[0-9]{2})?)"
    r"(?:[.,](?P<fraction>[0-9]+))?"
    rf"(?P<zone>[Zz]|{OFFSET}|{OFFSET_HOURS})?)?"
)
ASCTIME_DATE = re.compile(r"[A-Za-z]{3} [A-Za-z]{3} [0-9]{1,2} [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}")
RSS_DATE = re.compile(
    r"(?P<stamp>[^:]+:[0-9]{2}(?::[0-9]{2})?)"
    rf"(?: *(?P<zone>[A-Za-z]+|{OFFSET}))?(?: *\([^()]*\))*"
)
DISPLAY_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
MARKDOWN_ESCAPES = str.maketrans({c: "\\" + c for c in r"\`*_[]()<>#&!~|.+-=$:^"})


def clean(value):
    value = re.sub(r"<[^>]*>", " ", value or "")
    return " ".join(html.unescape(value).split())


class SubscriptionTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("OPML document type declarations are not supported")


def subscription_url(value, *, preserve_authority=False):
    """Normalize the host and fragment without rewriting feed query parameters."""
    value = value.strip()
    if not value.isprintable() or any(c.isspace() for c in value) or "\\" in value:
        return None
    try:
        parts = urlsplit(value)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or parts.netloc.endswith(":")):
            return None
        port = parts.port
        host = parts.hostname.encode("idna").decode("ascii")
    except ValueError:
        return None
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != (443 if parts.scheme == "https" else 80):
        host += f":{port}"
    if preserve_authority:
        # A report must not silently change a Unicode hostname via legacy IDNA.
        host = parts.netloc
    safe = "/:@!$&'()*+,;=%-._~"
    return urlunsplit((parts.scheme, host, quote(parts.path or "/", safe=safe),
                       quote(parts.query, safe=safe + "?"), ""))


def import_opml(path, config_path=None):
    """Build a new radar configuration locally. Never follow links or OPML includes."""
    with Path(path).open("rb") as handle:
        payload = handle.read(MAX_OPML_BYTES + 1)
    if len(payload) > MAX_OPML_BYTES:
        raise ValueError("OPML exceeds 2 MB")
    try:
        root = ET.fromstring(payload, parser=ET.XMLParser(target=SubscriptionTree()))
    except (ET.ParseError, LookupError) as exc:
        raise ValueError("invalid OPML XML") from exc
    body = root.find("{*}body")
    if root.tag.split("}")[-1] != "opml" or body is None:
        raise ValueError("expected an OPML document with a body")

    config = {"sections": {}, "sources": []}
    if config_path is not None:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    if (not isinstance(config, dict) or not isinstance(config.get("sources"), list)
            or not isinstance(config.get("sections"), dict)):
        raise ValueError("base config needs a sources list and sections object")
    sources, sections = config["sources"], config["sections"]
    if not all(isinstance(settings, dict) for settings in sections.values()):
        raise ValueError("base config sections must contain settings objects")
    seen = set()
    for source in sources:
        if (not isinstance(source, dict)
                or not all(isinstance(source.get(k), str) and source[k] for k in ("name", "section", "url"))
                or source["section"] not in sections):
            raise ValueError("invalid source in base config")
        url = subscription_url(source["url"])
        if not url:
            raise ValueError("invalid subscription URL in base config")
        seen.add(url)

    stats = {"added": 0, "duplicates": 0, "skipped": 0, "new_sections": 0}
    pending = [(node, "") for node in reversed(body.findall("{*}outline"))]
    while pending:
        node, group = pending.pop()
        attrs = {key.lower(): value for key, value in node.attrib.items()}
        if attrs.get("iscomment", "").lower() == "true":
            continue
        children = node.findall("{*}outline")
        name = clean(attrs.get("text")) or clean(attrs.get("title"))
        if "xmlurl" not in attrs and children:
            section = " / ".join(part for part in (group, name) if part)
            if len(section) > 512:
                raise ValueError("OPML folder path is too long")
            pending.extend((child, section) for child in reversed(children))
            continue
        pending.extend((child, group) for child in reversed(children))
        url = subscription_url(attrs.get("xmlurl", ""))
        if not url:
            stats["skipped"] += 1
            continue
        if url in seen:
            stats["duplicates"] += 1
            continue
        seen.add(url)
        section = group or "Imported"
        if section not in sections:
            sections[section] = {"all": True}
            stats["new_sections"] += 1
        sources.append({"name": name or urlsplit(url).hostname, "section": section, "url": url})
        stats["added"] += 1
    if not stats["added"] and not stats["duplicates"]:
        raise ValueError(f"no usable HTTP(S) feeds in OPML ({stats['skipped']} skipped)")
    return config, stats


def save_new_config(path, config):
    """Create a private configuration without replacing any existing file."""
    text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600))
    try:
        with handle:
            handle.write(text)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def canonical_url(value):
    if not subscription_url(value):
        return ""
    parts = urlsplit(value)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path,
                       urlencode(query), ""))


def _iso_timestamp(match):
    # Normalize compact dates and fractional seconds the same way on Python 3.10+.
    day = match["date"].replace("-", "")
    clock = (match["clock"] or "000000").replace(":", "")
    if match["fraction"] and len(clock) != 6:
        return None
    clock = clock.ljust(6, "0")
    micros = (match["fraction"] or "")[:6].ljust(6, "0")
    zone = (match["zone"] or "Z").replace(":", "")
    zone = "+0000" if zone.upper() == "Z" else zone.ljust(5, "0")
    return dt.datetime.fromisoformat(
        f"{day[:4]}-{day[4:6]}-{day[6:]}T{clock[:2]}:{clock[2:4]}:{clock[4:]}.{micros}"
        f"{zone[:3]}:{zone[3:]}"
    )


def published_at(value):
    """Return UTC or leave the article undated if the time cannot be resolved."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = " ".join(value.split())
    try:
        # Both standard parsers can normalize an impossible offset such as
        # +0060. Check its components before handing over a timestamp.
        iso = ISO_DATE.fullmatch(value)
        if iso:
            parsed = _iso_timestamp(iso)
        elif ASCTIME_DATE.fullmatch(value):
            parsed = email.utils.parsedate_to_datetime(value + " +0000")
        else:
            rss = RSS_DATE.fullmatch(value)
            if not rss:
                return None
            zone = (rss["zone"] or "UTC").upper().replace(":", "")
            if zone in {"UTC", "Z", "-0000"}:
                zone = "+0000"
            parsed = email.utils.parsedate_to_datetime(rss["stamp"] + " " + zone)
        # An unrecognized zone name can produce a naive datetime.
        if parsed is None or parsed.tzinfo is None:
            return None
        return parsed.astimezone(dt.timezone.utc)
    except (ValueError, OverflowError):
        return None


def article_url(value, base=""):
    """Resolve a feed reference locally. Keep the existing absolute URL deduplication keys."""
    value = (value or "").strip()
    if not value or value.startswith("#") or not value.isprintable():
        return ""
    try:
        parts = urlsplit(value)
        if not (parts.netloc or parts.path or parts.query):
            return ""
        if (parts.scheme or value.startswith("//")) and not parts.netloc:
            return ""
        resolved = value if parts.scheme else urljoin(base, value)
    except ValueError:
        return ""
    return resolved if subscription_url(resolved) else ""


def element_base(node, parent):
    """Only inherit the enclosing base when there is no local override."""
    override = node.get(XML_BASE)
    return article_url(override, parent) if override else parent


def atom_article(node, base):
    for link in node.findall(ATOM + "link"):
        if link.get("rel", "alternate") == "alternate":
            url = article_url(link.get("href"), element_base(link, base))
            if url:
                return url
    # An Atom id is an absolute identifier, never a relative article path.
    return article_url(node.findtext(ATOM + "id"))


def parse_feed(payload, base_url=""):
    root = ET.fromstring(payload)
    base = element_base(root, base_url)
    entries = []
    if root.tag == ATOM + "feed":
        for node in root.findall(ATOM + "entry"):
            entries.append({
                "title": clean(node.findtext(ATOM + "title")),
                "url": atom_article(node, element_base(node, base)),
                "summary": clean(node.findtext(ATOM + "summary") or node.findtext(ATOM + "content")),
                "published": published_at(node.findtext(ATOM + "published")
                                          or node.findtext(ATOM + "updated")),
            })
    elif root.tag == "rss" or root.tag.endswith("}RDF"):
        is_rdf = root.tag.endswith("}RDF")
        tag = RSS1 if is_rdf else ""
        for channel in ([root] if is_rdf else root.findall("channel")):
            channel_base = base if is_rdf else element_base(channel, base)
            for node in channel.findall(tag + "item"):
                link = node.find(tag + "link")
                if link is None:
                    continue
                link_base = element_base(link, element_base(node, channel_base))
                entries.append({
                    "title": clean(node.findtext(tag + "title")),
                    "url": article_url(link.text, link_base),
                    "summary": clean(node.findtext(tag + "description")),
                    "published": published_at(node.findtext("pubDate") or node.findtext(DC + "date")),
                })
    else:
        raise ValueError("unsupported feed format")
    return [entry for entry in entries if entry["title"] and entry["url"]]


def fetch_feed(url):
    if not subscription_url(url):
        raise ValueError("feed URL must be HTTP(S)")
    request = urllib.request.Request(url, headers={"User-Agent": f"PersonalInfoRadar/{VERSION} (+RSS reader)"})
    with urllib.request.urlopen(request, timeout=15) as response:
        final_url = response.geturl()
        if not subscription_url(final_url):
            raise ValueError("invalid final feed URL")
        payload = response.read(MAX_FEED_BYTES + 1)
    if len(payload) > MAX_FEED_BYTES:
        raise ValueError("feed exceeds 2 MB")
    return parse_feed(payload, base_url=final_url)


def feed_error(exc):
    """Describe a failed request without echoing subscription URLs into reports or logs."""
    if isinstance(exc, urllib.error.HTTPError):
        # The response owns a stream. An implicit close can log the server's reason.
        with suppress(OSError):
            exc.close()
        return f"HTTP {exc.code}"
    if isinstance(exc, ET.ParseError):
        position = getattr(exc, "position", None)
        return f"invalid XML at line {position[0]}, column {position[1]}" if position else "invalid XML"
    if isinstance(exc, ValueError) and str(exc) in {
        "unsupported feed format", "feed exceeds 2 MB", "feed URL must be HTTP(S)", "invalid final feed URL",
    }:
        return str(exc)
    if isinstance(exc, urllib.error.URLError):
        return f"URLError ({type(exc.reason).__name__})"
    return type(exc).__name__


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


def markdown_text(value):
    """Render a single line without changing the stored feed text."""
    words = []
    for word in DISPLAY_CONTROLS.sub(" ", value).split():
        if "@" in word:
            # GFM may turn even an escaped email address into a link.
            width = max((len(run) for run in re.findall(r"`+", word)), default=0) + 1
            fence = "`" * width
            words.append(f"{fence} {word} {fence}")
        else:
            words.append(word.translate(MARKDOWN_ESCAPES))
    return " ".join(words)


def article_link(value):
    """Keep the validated destination separate from feed-supplied labels."""
    url = subscription_url(value, preserve_authority=True) if isinstance(value, str) else None
    if not url or "<" in url or ">" in url:
        return "未提供"
    # Renderers disagree on decoding &copy; inside links. Encode the first
    # unreserved letter (RFC 3986 §2.3), leaving URL delimiters untouched.
    url = re.sub(r"&([A-Za-z])(?=[A-Za-z0-9]*;)", lambda m: f"&%{ord(m[1]):02X}", url)
    return f"<{url}>"


def publication_date(value):
    published = published_at(value)
    if not published:
        return "未提供"
    try:
        return published.astimezone(BEIJING).date().isoformat()
    except OverflowError:
        return published.date().isoformat() + " UTC"


def digest(items, errors, now, sections):
    local_time = now.astimezone(BEIJING)
    lines = ["# 信息雷达 · " + local_time.strftime("%Y-%m-%d %H:%M 北京时间"),
             "", "新收录匹配项：{}。以下按匹配度展示；匹配分不是质量评判。摘要来自 RSS/Atom，未经 AI 事实核查。".format(len(items)), ""]
    for section, settings in sections.items():
        lines.extend(["## " + markdown_text(section), ""])
        group = [entry for entry in items if entry["section"] == section]
        if not group:
            lines.extend(["本次无新匹配项。", ""])
            continue
        ordered = sorted(group, key=lambda e: (e["score"], e["published"] or ""), reverse=True)
        limit = settings.get("max_items", 10)
        for entry in ordered[:limit]:
            lines.extend(["- " + markdown_text(entry["title"]),
                          "  - 来源：{}；日期：{}；匹配分：{}".format(
                              markdown_text(entry["source"]), publication_date(entry["published"]), entry["score"]),
                          "  - 原文：" + article_link(entry["url"])])
            if entry["summary"] and not settings.get("no_excerpt", False):
                preview = " ".join(entry["summary"].split()[:20])[:160]
                lines.append("  - 摘要：" + markdown_text(preview))
        lines.append("")
        if len(ordered) > limit:
            lines.extend(["另有 {} 条匹配项已保存在本地数据库。用同一配置和 `--history` 查看。".format(len(ordered) - limit), ""])
    if errors:
        lines.extend(["## 抓取失败", ""])
        lines.extend("- {}：{}".format(markdown_text(name), markdown_text(reason)) for name, reason in errors)
        lines.append("")
    return "\n".join(lines) + "\n"


def publish_reports(directory, now, text):
    """Reserve an archive name exclusively and replace latest.md in one step."""
    stem = now.strftime("%Y-%m-%d_%H%M%S")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix=".latest-", mode="w", encoding="utf-8", delete=False
        ) as staging:
            temporary = Path(staging.name)
            staging.write(text)
        for index in count(1):
            report = directory / (stem + ("" if index == 1 else f"-{index}") + ".md")
            try:
                archive = report.open("x", encoding="utf-8")
            except FileExistsError:
                continue
            try:
                with archive:
                    archive.write(text)
                temporary.replace(directory / "latest.md")
            except BaseException:
                report.unlink(missing_ok=True)
                raise
            return report
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def collection_cutoff(now, days):
    message = "lookback_days must be a nonnegative number within the supported date range"
    if type(days) not in (int, float) or not 0 <= days < math.inf:
        raise ValueError(message)
    try:
        span = dt.timedelta(days=days)
        cutoff = now - span
    except (ValueError, OverflowError):
        raise ValueError(message) from None
    if days and not span:
        raise ValueError("positive lookback_days must not round to zero microseconds")
    return cutoff


def validate_limits(sections):
    if not isinstance(sections, dict):
        raise ValueError("sections must be an object")
    for settings in sections.values():
        if not isinstance(settings, dict):
            raise ValueError("each section must contain a settings object")
        limit = settings.get("max_items", 10)
        score = settings.get("min_score", 1)
        if type(limit) is not int or limit < 0:
            raise ValueError("max_items must be a nonnegative integer")
        if type(score) not in (int, float) or not 0 <= score < math.inf:
            raise ValueError("min_score must be a finite nonnegative number")


def run(config_path, now=None, fetch=fetch_feed):
    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    sources = config["sources"]
    sections = config["sections"]
    if not sources or not sections:
        raise ValueError("configure at least one source and section")
    validate_limits(sections)
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = collection_cutoff(now, config.get("lookback_days", 21))
    candidates, errors = {}, []
    for source in sources:
        name, section_name = source["name"], source["section"]
        if section_name not in sections:
            raise ValueError("unknown section: " + section_name)
        section = sections[section_name]
        try:
            entries = fetch(source["url"])
        except Exception as exc:
            errors.append((name, feed_error(exc)))
            continue
        for entry in entries:
            if entry["published"] and entry["published"] < cutoff:
                continue
            score = match(entry, section, source)
            if not score or not (source.get("all") or section.get("all")
                                 or score >= section.get("min_score", 1)):
                continue
            url = canonical_url(entry["url"])
            if url and url not in candidates:
                candidates[url] = {
                    **entry, "url": url, "source": name, "section": section_name, "score": score,
                    "published": entry["published"].isoformat() if entry["published"] else "",
                }
    if len(errors) == len(sources):
        failures = "; ".join("{}: {}".format(*error) for error in errors)
        raise RuntimeError(f"all feeds failed: {failures}. Use --history with the same config to read saved items.")

    state_dir = config_path.parent / "state"
    report_dir = config_path.parent / "reports"
    state_dir.mkdir(exist_ok=True)
    report_dir.mkdir(exist_ok=True)
    fresh = []
    # Do network I/O before taking the write lock. A report error rolls back
    # the new URLs so that the next run can deliver them.
    with closing(sqlite3.connect(state_dir / "radar.sqlite3")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS items (url TEXT PRIMARY KEY, title TEXT, source TEXT, "
                   "section TEXT, summary TEXT, published TEXT, score INTEGER, seen_at TEXT)")
        for item in candidates.values():
            cursor = db.execute(
                "INSERT OR IGNORE INTO items (url, title, source, section, summary, published, score, seen_at) "
                "VALUES (:url, :title, :source, :section, :summary, :published, :score, :seen_at)",
                {**item, "seen_at": now.isoformat()},
            )
            if cursor.rowcount:
                fresh.append(item)
        report = publish_reports(report_dir, now, digest(fresh, errors, now, sections))
    return report, len(fresh), errors


def _fold_title(value):
    return unicodedata.normalize("NFC", value.casefold())


class HistoryOptionError(ValueError):
    """Invalid history filters should stop before opening a database or fetching feeds."""


def history(config_path, *, section=None, title=None, limit=20, before=None):
    """Read one page in reverse insertion order without querying summaries or feeds."""
    if any(v is not None and not v.strip() for v in (section, title)):
        raise HistoryOptionError("--section and --title cannot be blank")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise HistoryOptionError("--limit must be between 1 and 100")
    if before is not None and (type(before) is not int or not 1 <= before < 2**63):
        raise HistoryOptionError("--before must be a positive SQLite row ID")
    path = Path(config_path).resolve().parent / "state" / "radar.sqlite3"
    try:
        path.stat()
    except FileNotFoundError:
        return {"available": False, "items": [], "next_before": None}

    clauses, params = [], []
    if before is not None:
        clauses.append("rowid < ?")
        params.append(before)
    if section is not None:
        clauses.append("section = ?")
        params.append(section)
    if title is not None:
        clauses.append("instr(fold_title(title), ?) > 0")
        params.append(_fold_title(title))
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    # Fetch one extra match to tell if there is another page. Later inserts
    # stay above the row ID cursor and cannot repeat items on the next page.
    sql = ("SELECT rowid AS position, url, title, source, section, published, score, seen_at "
           "FROM items" + where + " ORDER BY rowid DESC LIMIT ?")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.create_function("fold_title", 1, lambda s: _fold_title(s) if isinstance(s, str) else "")
        rows = db.execute(sql, [*params, limit + 1]).fetchall()

    items = []
    for row in rows[:limit]:
        item = dict(row)
        del item["position"]
        # Older databases may contain URLs that the current feed parser rejects.
        url = item["url"]
        item["url"] = (canonical_url(url) or None) if isinstance(url, str) else None
        items.append(item)
    cursor = rows[limit - 1]["position"] if len(rows) > limit else None
    return {"available": True, "items": items, "next_before": cursor}


def _print_history(page):
    text = json.dumps(page, ensure_ascii=False, allow_nan=False, indent=2)
    try:
        print(text)
    except UnicodeEncodeError:
        print(json.dumps(page, ensure_ascii=True, allow_nan=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"Info Radar {VERSION}")
    parser.add_argument("--config", type=Path, help="digest config, history location or optional base config for OPML import")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--import-opml", type=Path, metavar="FILE", help="preview a local OPML file offline")
    action.add_argument("--history", action="store_true", help="read saved article metadata as JSON offline")
    parser.add_argument("--output", type=Path, help="save imported subscriptions to a new JSON file")
    filters = parser.add_argument_group("history filters (require --history)")
    filters.add_argument("--section", help="exact stored section name")
    filters.add_argument("--title", metavar="TEXT", help="literal, case-insensitive title substring")
    filters.add_argument("--limit", type=int, help="maximum results per page, 1–100 (default 20)")
    filters.add_argument("--before", type=int, help="next_before cursor from the preceding page")
    args = parser.parse_args(argv)
    if args.output and not args.import_opml:
        parser.error("--output requires --import-opml")
    if not args.history and any(v is not None for v in (args.section, args.title, args.limit, args.before)):
        parser.error("--section, --title, --limit and --before require --history")
    config_path = args.config or Path(__file__).with_name("config.json")
    if args.history:
        try:
            page = history(config_path, section=args.section, title=args.title,
                           limit=args.limit if args.limit is not None else 20, before=args.before)
            _print_history(page)
        except HistoryOptionError as exc:
            parser.error(str(exc))
        except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError):
            print("radar failed: cannot read history, check the database and schema", file=sys.stderr)
            return 1
        return 0
    try:
        if args.import_opml:
            config, stats = import_opml(args.import_opml, args.config)
            if args.output:
                save_new_config(args.output, config)
            print(json.dumps(stats))
            return 0
        report, count, errors = run(config_path)
    except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error) as exc:
        print("radar failed: " + str(exc), file=sys.stderr)
        return 1
    print("{} new items; {} feed errors; report: {}".format(count, len(errors), report))
    return 0


if __name__ == "__main__":
    sys.exit(main())

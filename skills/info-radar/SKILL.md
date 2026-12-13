---
name: info-radar
description: >-
  Fetch, filter, keyword-score, and deduplicate public RSS 2.0, RSS 1.0/RDF, and Atom feeds into structured Markdown daily briefings using zero paid APIs, pure Python 3.10+ standard library, and local SQLite state tracking.
  Use when the user wants to search locally saved article titles, preview or merge OPML subscriptions offline, build a zero-cost RSS/Atom news or arXiv literature radar, monitor public feeds without API keys, deduplicate article URLs, generate Markdown digests, or deploy a scheduled RSS briefing via systemd timer.
  触发词：零付费 API 个人信息雷达、纯 Python 标准库 RSS/Atom/arXiv 订阅聚合、URL 去重与关键词打分、每日 Markdown 简报定时生成。
  Do NOT treat keyword match scores as factual verification or full-text article scraping.
compatibility: Requires Python 3.10+ standard library only (zero third-party pip dependencies)
---

# Info Radar

Collect public RSS 2.0, RSS 1.0/RDF, and Atom feeds with pure Python standard library (`radar.py`), strip tracking parameters (`utm_*`, `fbclid`, `gclid`), deduplicate seen items in SQLite, score entries per topic section, and emit clean Markdown digests.

## Offline OPML import · 离线导入订阅

Run `python3 radar.py --import-opml feeds.opml` to preview counts without fetching feeds or writing files. Add `--output local/config.json` to create a new configuration. Adding `--config config.json` during import retains existing sources and section rules. New folders default to `all: true`. Do not echo or commit private feed URLs. Run a digest only when requested, after reviewing the new sources.

## Read history offline · 离线查询已收录条目

Use `python3 radar.py --history` for previously collected articles, including entries above the briefing cap. Use the same `--config` path as the digest. Filter with `--section NAME` (exact) and `--title TEXT` (literal, case-insensitive). The JSON response omits summaries. `available: false` means no database exists. Use `--limit 5` for a short page, then repeat the filters with `--before` and the returned `next_before` value until it is null. This does not refresh feeds or update read state. Keep article links, titles and source names local unless the user asks to share them.

## Quick Run

```sh
python3 radar.py
# Or with a custom config file:
python3 radar.py --config /path/to/config.json
```

Outputs (git-ignored by default):
- `reports/latest.md` — Markdown briefing with Beijing dates (UTC+8). Feed text is escaped for display. Use the original title with `--history` and follow the separate article link.
- `reports/YYYY-MM-DD_HHMMSS.md` — UTC archive from the CLI. A second report at the same timestamp gets a `-2.md` suffix.
- `state/radar.sqlite3` — Deduplication by canonical URL. The first eligible source in configuration order wins. Failed report writes roll back new entries.

## Configuring `config.json`

Edit `config.json` to customize feed sources and topic rules:
- `lookback_days`: Nonnegative days of history, inclusive of the cutoff. Missing time zones default to UTC. Invalid offsets and unsupported time zones leave the article undated and eligible for collection.
- `sources`: List of `{ "name", "section", "url", "all" }` public HTTP(S) feed definitions (e.g., `https://rss.arxiv.org/rss/cs.AI`).
- `sections`: Per-section rules:
  - `terms`: Keyword list (each term scores 3 if found in the title, otherwise 1 if found only in the summary; whole-word boundary matching for ASCII terms, substring matching for CJK).
  - `exclude_titles`: Case-insensitive title blocklist.
  - `min_score`: Minimum score threshold when `all` is false.
  - `max_items`: Nonnegative integer cap per section. Zero still saves matches to history.
  - `all: true`: Include every new item without keyword filtering.
  - `no_excerpt: true`: Omit feed summaries from Markdown output.

## Verification & Deployment

- **Offline unit tests**: `python3 -m unittest discover -s . -p 'test_*.py' -v`
- **Systemd timer**: Inspect `info-radar.service` and `info-radar.timer` for hardened daily execution (`08:00` Asia/Shanghai).

## Boundaries

- Keep the script dependency-free (Python 3.10+ stdlib only) and enforce the 2 MB feed payload cap (`MAX_FEED_BYTES`).
- Never commit personal `state/` databases or generated `reports/` digests.
- Keyword score reflects lexical overlap only, never content quality or fact-checking.

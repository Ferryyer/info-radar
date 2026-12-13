# Info Radar · 个人信息雷达

[![skills.sh](https://skills.sh/b/Ferryyer/info-radar?style=flat-square)](https://skills.sh/Ferryyer/info-radar)

一个零付费 API、仅使用 Python 标准库的 RSS/Atom 信息雷达。它会抓取公开订阅源，按栏目筛选和去重，将新条目写成 Markdown 简报，并支持离线查找已收录的文章。

Info Radar turns public RSS and Atom feeds into a filtered Markdown briefing. Search saved titles offline, import OPML or start with the included configuration. It uses Python 3.10+ and the standard library, with SQLite for deduplication.

## 30 秒离线预览 · Try it offline

在仓库根目录运行。示例只读取本地文件，不联网、不写配置，也不创建数据库或简报。

```sh
python3 radar.py --import-opml examples/subscriptions.opml
```

```json
{"added": 3, "duplicates": 1, "skipped": 1, "new_sections": 3}
```

This example reads a local fixture with nested folders, one duplicate and a bookmark. It prints counts only. The example addresses are placeholders. Use your own OPML file when creating a live configuration.

## 查回简报中没显示的文章 · Search saved titles offline

一次收录 15 条、简报只显示 10 条时，剩余 5 条也已去重。用 `--history` 查看全部已收录条目，包括超出 `max_items` 的部分。它不会抓取订阅、生成简报、重置去重状态或重算匹配分。

```sh
python3 radar.py --history
python3 radar.py --history --section "人工智能与 Agent Skills" --title "agent" --limit 5
python3 radar.py --config local/config.json --history --title "诗"
```

The command prints JSON in reverse insertion order. This includes entries omitted from a short briefing. It reads the SQLite database beside the selected config under `state/radar.sqlite3` in read-only mode. Configs in the same directory share history. The query uses stored metadata even after you edit the configuration. It does not contact feeds, change deduplication or write reports.

| 参数 | 使用方式 / Behavior |
| --- | --- |
| `--section NAME` | 按入库时的完整栏目名精确匹配。Exact stored name, including case. |
| `--title TEXT` | 标题包含指定文本，忽略大小写。Unicode substring search. `%` and `_` are literal characters. |
| `--limit N` | 每页 1–100 条，默认 20。Page size defaults to 20. |
| `--before ID` | 续查更早的条目。Repeat the filters with the previous page's `next_before` until it is `null`. |

例如上一页给出 `"next_before": 42`，继续查询时使用 `python3 radar.py --history --before 42` 并保留原先的筛选参数。翻页期间新收录的条目在首页可见。游标仅适用于当前数据库，重建数据库后请从第一页开始。

首次抓取前返回 `{"available": false, "items": [], "next_before": null}`，不创建数据库。已有库但无匹配时 `available` 为 `true`。数据库无法读取或结构不兼容时返回 1。历史查询只显示元数据，不读取或搜索摘要。`no_excerpt` 只控制简报里的摘要显示，数据库本身仍可能保存订阅源给出的摘要。

A missing database yields `available: false`. No matches in an existing database yields `available: true` with an empty list. An unreadable or incompatible database exits 1. History never selects or searches stored summaries. Old links that fail current HTTP(S) checks appear as `null`. Titles, source names and article URLs can still identify subscriptions. Review results before sharing.

## 导入订阅 · Import subscriptions

将 `feeds.opml` 换成订阅阅读器导出的文件。先预览，再写入新文件。已有文件不会被覆盖。

```sh
python3 radar.py --import-opml feeds.opml
python3 radar.py --import-opml feeds.opml --output local/config.json
```

已有筛选规则时，加入 `--config` 合并到新文件。下例保留 `config.json` 的来源和同名栏目设置。

```sh
python3 radar.py --import-opml feeds.opml --config config.json --output local/merged.json
```

检查新文件中的来源和规则后，运行 `python3 radar.py --config local/config.json` 才会访问订阅源。若使用合并的配置，请改为 `local/merged.json`。同一目录中的配置共用去重数据库和简报目录。订阅链接可能含有私人参数，请勿公开这些文件。

Add `--output` to create a new JSON file. Supply `--config` during import only to merge an existing list. Review the generated feeds before running a digest with `--config`. Keep private subscription URLs out of version control. Use separate directories for independent histories.

| 导入规则 | Import behavior |
| --- | --- |
| 嵌套目录 | Folders become sections such as `Reading / Tools`. Ungrouped feeds use `Imported`. New sections default to `all: true`. |
| 重复来源 | The first feed wins. Scheme and query differences are preserved. Host case, default ports and fragments do not create duplicates. |
| 跳过项 | Only HTTP(S) `xmlUrl` feeds without embedded login details are imported. Bookmarks and invalid addresses are skipped. Commented outlines are ignored. No includes are fetched. |
| 文件限制 | OPML is limited to 2,000,000 bytes and folder paths to 512 characters. Document type declarations are rejected. |

## 安装 Agent Skill（Claude Code / Codex / Cursor / Antigravity）

```sh
npx skills add Ferryyer/info-radar
```

默认配置包含三个栏目：

- 生物医学工程；
- 人工智能与 Agent Skills；
- 诗与文学。

项目只保存来源提供的标题、简短摘要和原文链接，不下载完整文章或诗歌。匹配分表示关键词命中程度，不代表内容质量，也不构成事实核查。

## 特性

- 支持 RSS 2.0、RSS 1.0/RDF 和 Atom；
- 自动移除常见跟踪参数并按规范化 URL 去重；
- 支持栏目关键词、标题排除词、最低分数和每栏条数限制；
- 单个来源失败时继续生成简报，所有来源失败时返回非零状态；
- 生成 Markdown 历史简报和 `latest.md`；
- 无第三方 Python 依赖。

## 快速开始

需要 Python 3.10 或更高版本。可下载[最新版 ZIP 与 SHA256SUMS](https://github.com/Ferryyer/info-radar/releases/latest) 核对后解压，或用 Git 获取源码。

```sh
git clone https://github.com/Ferryyer/info-radar.git
cd info-radar
python3 radar.py
```

首次运行会扫描 `config.json` 设置的近期条目。之后再次运行时，只会把未收录过的匹配项列为新条目。

同一篇文章出现在多个来源时，按配置顺序归入第一个满足条件的栏目。未命中、低于最低分或被标题规则排除的条目不会新增去重记录。升级前已写入数据库的网址仍保留原状态。简报写入失败时，本轮新增记录会回滚，可以重试。

The first matching source in configuration order gets the article. An earlier non-match leaves the URL available to other sections or a later run. Existing database entries keep their previous status. If writing a report fails, the new URLs remain eligible for retry.

RSS、RDF 和 Atom 的相对文章链接按重定向后的订阅地址和嵌套的 `xml:base` 解析。只保留有效的 HTTP(S) 地址。找不到可用链接的条目会跳过，日期无效时按日期缺失处理。订阅抓取失败时只记录来源名称、错误类型或 HTTP 状态等诊断信息。来源名称和文章地址仍会出现在简报中，请在分享前检查。

Relative article links resolve against the final feed URL and any enclosing `xml:base`. Resolving a link makes no extra request. For example, a link to `../articles/one` in `https://example.org/feeds/news.xml` becomes `https://example.org/articles/one`. Invalid article links are skipped. Keep source names and article URLs private when they identify your subscriptions.

### 读简报 · Reading a briefing

简报标题和文章日期都按北京时间（UTC+8）显示。例如，UTC 的 9 月 14 日 17:30 在简报里是 9 月 15 日。命令行生成的归档文件名和入库时间仍用 UTC。日期缺失时会标为「未提供」。

栏目、来源、标题和摘要按普通文字显示。原文链接单独列出。历史检索仍使用原始标题，查询时无需加 Markdown 转义符。旧简报不会自动重写，分享前请先检查原文链接和订阅内容。

Briefing headings and article dates use Beijing time (UTC+8). The CLI keeps UTC archive names and stored timestamps. A missing publication date appears as **未提供**. The report escapes Markdown in feed text and lists the article link separately. Search with the original title. Existing reports stay unchanged.

### 运行产物

- `reports/latest.md`：最近一次简报；
- `reports/YYYY-MM-DD_HHMMSS.md`：历史简报，同秒重跑会依次使用 `-2.md`、`-3.md` 等后缀；
- `state/radar.sqlite3`：去重状态数据库。

这些目录已被 `.gitignore` 排除，不会提交到仓库。

## 配置

编辑 `config.json` 即可增删来源、栏目和关键词：

- `lookback_days`：回溯天数，默认 21，可用小数。保留恰好在分界时刻发布的文章和没有日期的文章；
- `sources`：订阅源名称、栏目和 URL；
- `terms`：栏目关键词；
- `exclude_titles`：标题排除词；
- `min_score`：关键词模式下的最低匹配分，须为非负有限数；
- `max_items`：每栏最多展示几篇，须为非负整数。设为 0 仍会保存匹配的历史记录；
- `all: true`：不做关键词筛选，收录该来源或栏目的所有新条目；
- `no_excerpt: true`：不在简报中写入来源摘要。

时间偏移量可写成 `+0800` 或 `+08:00`。无时区时按 UTC 处理，无法识别的时区名或无效偏移量按日期缺失处理。回溯天数须为非负有限数，起始时刻须在支持的日期范围内。正数不能小到舍入后等于零。设为 0 时只保留日期缺失或发布时间不早于本次运行时刻的文章。

The lookback window includes the cutoff. Numeric offsets such as `+0800` and `+08:00` have the same meaning. A missing zone defaults to UTC. Unknown zone names and invalid offsets leave articles undated, so they remain eligible. Use a finite, nonnegative `lookback_days` or `min_score` and a nonnegative integer `max_items`. A zero display limit keeps matching articles available in history.

使用其他配置文件：

```sh
python3 radar.py --config /path/to/config.json
```

如果当前网络可以访问 arXiv RSS，可在 `sources` 中加入：

```json
{
  "name": "arXiv · Artificial Intelligence",
  "section": "人工智能与 Agent Skills",
  "url": "https://rss.arxiv.org/rss/cs.AI"
}
```

## 测试

测试使用内置样例，不访问网络：

```sh
python3 -m unittest discover -s . -p 'test_*.py' -v
```

## 使用 systemd 定时运行

仓库提供了 `info-radar.service` 和 `info-radar.timer` 示例，默认安装路径为 `/opt/info-radar`，每天北京时间约 08:00 运行。

```sh
sudo useradd --system --home-dir /nonexistent --shell /usr/sbin/nologin info-radar
sudo cp -R . /opt/info-radar
sudo install -d -o info-radar -g info-radar /opt/info-radar/state /opt/info-radar/reports
sudo cp info-radar.service info-radar.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now info-radar.timer
```

检查定时器和最近一次运行：

```sh
systemctl list-timers info-radar.timer
systemctl status info-radar.service
journalctl -u info-radar.service -n 50 --no-pager
```

若使用其他安装路径，请同步修改 service 文件中的 `WorkingDirectory`、`ExecStart` 和 `ReadWritePaths`。

## 隐私与安全

- 配置文件只需要公开 RSS/Atom URL，不需要 API 密钥；
- `state/` 和 `reports/` 可能反映个人阅读兴趣，默认不会被 Git 跟踪；
- systemd 示例启用了只读系统、独立临时目录和禁止提权等限制；
- RSS 内容来自外部网站，打开链接前仍应自行判断来源可信度。

## 许可证

本项目采用 [PolyForm Noncommercial License 1.0.0](LICENSE)，允许非商业用途使用、修改和分发；商业授权需另行取得许可。


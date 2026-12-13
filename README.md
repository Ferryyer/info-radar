# Info Radar · 个人信息雷达

[![skills.sh](https://skills.sh/b/Ferryyer/info-radar?style=flat-square)](https://skills.sh/Ferryyer/info-radar)

一个零付费 API、仅使用 Python 标准库的 RSS/Atom 信息雷达。它会抓取公开订阅源，按栏目筛选和去重，将新条目写成 Markdown 简报，并用 SQLite 记录已经看过的链接。

Info Radar turns public RSS and Atom feeds into a filtered Markdown briefing. Import an OPML subscription list offline or start with the included configuration. It uses Python 3.10+ and the standard library, with SQLite for deduplication.

## 30 秒离线预览 · Try it offline

在仓库根目录运行。示例只读取本地文件，不联网、不写配置，也不创建数据库或简报。

```sh
python3 radar.py --import-opml examples/subscriptions.opml
```

```json
{"added": 3, "duplicates": 1, "skipped": 1, "new_sections": 3}
```

This example reads a local fixture with nested folders, one duplicate and a bookmark. It prints counts only. The example addresses are placeholders. Use your own OPML file when creating a live configuration.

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

需要 Python 3.10 或更高版本。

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

运行产物：

- `reports/latest.md`：最近一次简报；
- `reports/YYYY-MM-DD_HHMMSS.md`：历史简报，同秒重跑会依次使用 `-2.md`、`-3.md` 等后缀；
- `state/radar.sqlite3`：去重状态数据库。

这些目录已被 `.gitignore` 排除，不会提交到仓库。

## 配置

编辑 `config.json` 即可增删来源、栏目和关键词：

- `lookback_days`：只处理最近多少天的条目；
- `sources`：订阅源名称、栏目和 URL；
- `terms`：栏目关键词；
- `exclude_titles`：标题排除词；
- `min_score`：关键词模式下的最低匹配分；
- `max_items`：每栏在简报中展示的最大条数；
- `all: true`：不做关键词筛选，收录该来源或栏目的所有新条目；
- `no_excerpt: true`：不在简报中写入来源摘要。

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


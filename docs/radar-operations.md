# 外部热度信号榜运行说明

## 交付内容

新增 `/memes/<lang>/rankings/live/` 全网热榜。它读取单独保存的信号采集，不改写 `/rankings/global/` 及任何已冻结的周榜 URL 和数值。按日期访问 `/rankings/live/YYYY-MM-DD/` 可查看对应采集窗口；有效榜单的当前页与历史日期页允许索引，少于两条可比记录时不索引。

新表 `radar_signal_snapshots` 保存来源、查询别名、原始量、精确窗口、采集时间与结果状态。模块由 `radar.install()` 在数据库建表前导入。部署前须先将该表加入生产数据库 schema，再启用 collector 的周期任务。

## 观测来源与口径

所有来源使用采集前最近七个完整 UTC 日，窗口为左闭右开。例如采集日为 2026-12-12 UTC，窗口是 `[2026-12-05 00:00, 2026-12-12 00:00)`，最后完整观测日为 12 月 11 日。页面同时显示最后观测日、UTC 和采集时刻；`window_end` 是排除上界。

| 来源家族 | 公共接口 | 纳入指标 |
|---|---|---|
| Google News | `https://news.google.com/rss/search` | 英文美国、繁体中文台湾、日文日本、西班牙文西班牙四个 RSS 版的返回项数；按 `pubDate` 精确筛入同一窗口，并在标题/摘要本地核对别名。RSS 可能截断，计数只是返回样本，不代表 Google News 或全网总量。四个语言版先分别计算馆藏内百分位，再在 Google News 家族内等权平均。 |
| Hacker News | `https://hn.algolia.com/api/v1/search_by_date` | `tags=story`，Algolia 创建时间过滤；本地再次核验精确别名。只代表 Algolia 可检索的 Hacker News 故事。 |
| Wikimedia EN | `https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/` | 英语 Wikipedia `all-access/user` 完整七日逐日阅读量之和；若未配置英语文章标题或 API 未返回七条有效日记录，则是缺测。 |

三个平台各算一个独立来源家族。某家族在本批所有有效观测都为零时，不进入综合分。个别条目的真实零结果仍保留为 0。至少两个有区分度的家族对某条目可比，该条目才排名；可用家族在馆藏内各自转换为百分位后等权合成。缺测不会填零。页面和接口区分 `observed`、`empty`、`error`、`no-alias`、`not-collected` 与 `stale`。榜单只覆盖当前公开跟踪馆藏，不代表全网总体人气。

别名优先取 `Entry.details.signal_aliases`（按 `en`、`zh`、`ja`、`es` 或 `hn` 指定），其次取 `article_titles`、`names`；可用 `signal_exclusions` 标注误匹配排除词。新增角色应给出已审核的短别名和 `article_titles.en`，以便三类来源均能纳入。词语宽泛或歧义高时应使用 `signal_aliases` 指定更精确形式，并将错误语境放入 `signal_exclusions`。

`coverage_stats` 中 `fresh`、`empty`、`stale`、`failed`、`unavailable` 是互斥的条目状态，合计当前公开跟踪条目数；单个来源的空结果/无别名状态可在条目 `signals` 下分别查看，因此不能把来源状态数与条目状态数相加。

## 周期与调用

现有 `collector.py` 每小时调用 `radar.run_maintenance()`。该入口会在每周一 UTC 12 时到期后第一次运行时自动调用一次 `capture_external_signals()`；同周重复执行只读返回已采集批次，不重复请求。首页和索引按同一周切换点判断过期，周一中午之前沿用上一期。完整新 IP 批次若在本周首次采集后才写入，应在新档案入库后调用 `capture_external_signals(force=True)` 追加同窗观测。所有批次追加保存，不覆盖旧快照。

手动执行：

```sh
flask --app wsgi.py signals-capture
flask --app wsgi.py signals-capture --force --max-entries 40
```

`--force` 会对当前最近七个完整 UTC 日再抓一批；原采集行保留。每轮最多取 40 条公开馆藏档案，先取未采集的新条目，再按最久未采集的顺序轮换，未取到的档案明确留在无排名区。`signal_capture` 使用独立 250 次/UTC 周免费请求预算，不扣图源巡检的 48 次/UTC 日预算；调用会记录在 `radar_calls`，费用为 0。

## Python 接口

采集入口可在 Flask app context 中由 collector 或新 IP 入库流程调用：

```python
from museum.signals import capture_external_signals

result = capture_external_signals(force=True, max_entries=40)
```

只读榜单接口供首页组件读取：

```python
from museum.signals import live_entry_cards

cards = live_entry_cards(limit=5, lang="zh")
```

返回结构：

```json
{
  "captured_at": "采集时刻（UTC ISO 8601）",
  "window_start": "包含的 UTC 起点",
  "window_end": "不包含的 UTC 上界",
  "freshness": "current 或 stale",
  "coverage": "当前覆盖说明",
  "coverage_stats": {},
  "source_families": ["google-news", "hacker-news", "wikimedia-en"],
  "rows": [
    {
      "slug": "档案永久标识",
      "name": "请求语言的展示名",
      "kind": "角色或模板类型",
      "summary": "请求语言的摘要",
      "url": "/memes/zh/wiki/<slug>/",
      "rank": 1,
      "value": 87.5,
      "display_value": "87.5 / 100",
      "signals": {},
      "independent_families": ["google-news", "wikimedia-en"],
      "sources": [],
      "state": "ranked"
    }
  ]
}
```

`rows` 仅含当前有至少两个有效来源家族、可排名的馆藏条目。尚未采集或来源不足的条目可通过 `live_ranking()` 的 `unranked_rows` 查看；首页如需展示候选覆盖状态，可读取该接口。新一期尚未采集时，首页可能拿到上一期的 `freshness="stale"`，应保留其窗口和采集时刻，不标成当前期。

## 实测记录

2026-12-13 的临时 VPS SQLite 影子库实测覆盖 35 条馆藏：188 次公共 HTTP 请求、210 条来源观测，用时 106 秒。Google News 四版中 30 条为非空、110 条为空；HN 35 条全空；Wikimedia 英语版 13 条返回完整逐日观测，22 条无英语页面映射。全空 HN 家族不会贡献综合分；排名由其他至少两个有区分度的家族决定。该结果仅证明当次影子库与当时 VPS 出网路径可用，不代表未来可用率或所有新 IP 都能在 HN/维基找到对应页面。

## 验证命令

```sh
python -m py_compile museum/radar.py museum/signals.py
pytest -q tests/test_signals.py tests/test_radar.py
flask --app wsgi.py signals-capture --help
```

`tests/test_signals.py` 使用本地 SQLite 与模拟 HTTP 响应，不触发公网请求；需要验证公网时只运行 `signals-capture`，不要在部署前对生产数据库执行采集或写入。

## 中文社交热榜

访问 /memes/zh/rankings/china/。采集器逐小时检查过去七个北京时间自然日的 DataXAPI 公开日榜存档。按抖音话题、抖音热搜、微博、B站、快手、小红书和知乎逐日保存标题、名次、平台热度、响应摘要及采集时间。在持久数据目录保存 social-days.json，已成功日期不再请求。缺页最多尝试五次，等待时间依次为 2、4、8、16 小时。使用公开 Markdown 页，不调用付费接口。

每条标题按中文馆藏名从长到短匹配，结果只反映标题提及，可能存在同名。每条分值为 100 × (榜长 + 1 − 名次) ÷ 榜长 ÷ 同题命中角色数。同平台同日每个角色只保留最高贡献，抖音两榜视为同一平台。相同分数并列。页面另算整榜完全相同仅保留首次时的名次。榜单快照无法推断传播次数、表情发送量或新闻真实性。站内信息、旧阅读榜和广告都不加分。

运行 flask --app wsgi social-status 查看排名及未匹配的表情包、二创、吉祥物线索。线索仅供身份和来源审核，不自动公开。跨平台周榜的失败观测每隔至少六小时按原窗口补采，含首次最多三批。补采保留原始批次，沿用成功观测并按原周预算记账。Google 新闻限流后至少暂停六小时。

# Meme Charts 刊期与分享

在 `/memes/en/` 或其他语言的榜单入口点选周榜或本月至今。短地址 `/memes/en/rankings/weekly/` 和 `/memes/en/rankings/monthly/` 跳到最新可见刊期。引用时使用带截止日期的永久地址，例如 `/memes/zh/rankings/weekly/2026-12-29/`。点右侧数字可分享单个名次，二维码直接指向这期的对应行。

## 读数

每次统计覆盖当时已经公开的角色和命名模板。只对照社交日榜标题，包含与角色同名的作品。每个角色在同一来源日期、同一平台最多记一次。X 的不同地区、抖音的不同榜单和 TikTok 的不同栏目各自合并。同一标题有多个角色时，各自判断出现情况。并列名次相同，随后跳过已占的位置。榜单没采到的那天保留缺失。

周榜含截止日及前六天。月榜从当月一日开始，未到月末时明示「本月至今」。每期分母按本期配置的榜单数乘以天数计算。同题在不同日期再次出现也计入当日，不能据此推断具体有多少人看到，或把排名变化直接解释为增长。

- 本刊只回答角色名在样本中多常出现。已有中文榜、英文榜、四平台原帖榜及维基阅读周榜各自保留原口径。
- 仅收录有完整名次和日期的日榜或核验过的当日存档。排除小时快照、标明推广、已标记广告和缺作品语境的歧义命中。平台联动的自然讨论可出现，标题匹配无法识别未披露的推广。
- 展开某行的平台名称可核对日期与原文。每期的 `data.csv` 包含全部命中，同一档案按 `counted` 求和即可复算。`sources.csv` 记录实际纳入的来源、日期、表长和源文件摘要。GitHub 存档的行号仅供定位。外部页面可能滚动下线。
- 已撤展的角色会让引用它的整期暂时停止展示，避免旧图和导出文件泄露内容或临时改变名次。

## 编辑制刊

用项目环境在独立的审核目录中操作。默认读取本馆公开档案。可传入 `--entries` 指定逐行 JSON 的公开档案导出，仅需 `slug`、`names`、`details.creator_evidence`。每日输入为当前采集器生成的 `social-days.json` 与 `english-days.json`，只添加审核过的同结构历史日档。文件以榜单名和 ISO 日期作键。来源名、日期、排名及散列应保留，不能用当前页面代替历史日榜。对月刊先确认输入覆盖了整段日期。

```bash
python -m tools.chart_issue weekly 2026-12-29 --daily /path/to/snapshots --out /path/to/review
python -m tools.chart_issue monthly 2026-12-29 --daily /path/to/snapshots --out /path/to/review
```

核对匹配到的每个标题、同名歧义、广告和分母，尤其关注缺榜及多平台共用的内容。若发现误匹配，应改匹配规则并在新的目录重算。不得手动填名次。复核后的 JSON 文件才可随代码放入 `museum/data/charts/`，保留已发布的旧刊。以下命令仅在装有 Playwright 与 Chrome 的制图机上运行。把地址替换为本站的 `PUBLIC_ORIGIN`。

```bash
python -m tools.chart_art --origin https://trends-world.com
python -m pytest -q tests/test_chart_issues.py
```

预览图文件名对应站点、语言和刊期数据。本站域名不同时需重新生成预览，原站二维码不会被其他域名引用。图片路径受公开状态校验。网页分享卡使用浏览器生成，按需加载本地二维码模块。更改 `frontend/qr.js` 后可在 `frontend` 运行 `npm ci` 与 `npm run build` 重建。许可证见 `museum/static/museum-qr.js.LICENSE.txt`。

## 发布和衡量

1. 用手机打开带截止日的刊期，展开榜单前几名，核对来源与样本范围。
2. 选择「分享榜图」保存 PNG。选择「写 X 帖子」可用 [X Web Intent](https://docs.x.com/x-for-websites/post-button/guides/web-intent) 打开可编辑的草稿。页面会带入文字和当期链接。需要原生图片时手动附上 PNG。核对当前账号、日期和文案后再决定是否发帖。
3. 正文用一句有依据的发现引出榜单，并保留日期、覆盖分母和引用链接。图文署名用 Meme Charts by Meme Museum。不要称为某个平台官方排名。不要自动提及作者账号。
4. Wiki 和作品分享卡将原作者或来源与本站分开显示。真人模板只能引用档案。本地核验允许转载的插图保持原比例，其他档案只分享文字。工厂导出的网站标记可关闭，原作要求的署名独立保留。

同意匿名统计的访客按周、动作、对象和访客去重。DNT 或 GPC 开启时不采集。馆员可查看 `/memes/en/api/v1/engagement` 的周汇总。起草、下载、原生分享和回访分别记为 `x_intent`、`card_download`、`card_share`、`visit_card` 与 `visit_x`。这些计数既不证明实际发布或曝光，也不能跨用户配对为转化率。二维码和 X 链接只带固定渠道值，复制引用保留无参数的永久链接。

# 每周发现、找图和建档

采集服务按 UTC 周一分期，启动时和每小时检查一次。已完成的周次只读库。缺数据时每隔六小时补试，每周最多运行三轮。维基百科热门页面经 Wikidata 核对后走原有 weekly 角色流程。weekly-scout 额外读取 Imgflip 模板快照和已登记角色的上个完整周英文阅读量。[Imgflip 排序](https://imgflip.com/api)是抓取时的平台热度顺序，不能拿来当作过去七天的使用量。跨平台排名单独计算，见[热榜口径](radar-operations.md)。

## 发布边界

- 预核验条目保存在 museum/data/signal-collection.json。登记时先核定角色、作品版本、授权边界、图片署名和来源，另用 Gemini 看原件。运行时需再次命中平台真实信号，核对标识及回源字节。已存在的记录不覆盖，重名冲突退出。
- 新模板候选按首次出现和平台名次排序，每期最多处理 12 条。先通过 Google AI Studio 的 Gemini 搜索原作及用法，再开独立会话，关闭搜索并核对实际图片。优先低分辨率，疑难图再升级。每批记录实际模型、输入、输出和思考用量。只用公开素材，禁止上传草稿、凭据或用户资料。网页无用量则记未知。
- 同时打开原站、独立出处和实际图像，核对主体、构图、版本、署名和来源。用 Chrome 从站点上下文确认图片可显示，核对 naturalWidth、naturalHeight 和文件哈希。只凭状态码、文件名或模型推断不予通过。禁止用代理绕过图站限制。真人、暴力血腥、歧视、来源含混和授权不明的创作均不得放行。证据不足留待核验。
- 核图回执由受信任的运营端提交。服务端重新下载白名单原图并检查哈希、尺寸、格式和本期摘要，不能替代人工判断模型返回的语义。通过后只发布基础档案，默认禁止改编、AI 和续写。完整内容仍须 AI 初审和人工复核。模板只核对平面构图，单张角色图不推断背面。

## 命令与回执

在已配置数据库和持久目录的服务环境中执行。查询状态不会发起采集。

```sh
flask --app wsgi weekly-scout
flask --app wsgi weekly-scout --status
flask --app wsgi weekly-scout --apply < receipt.json
flask --app wsgi weekly-scout --status
```

每份回执为单个 JSON 对象。逐条从当前 review 复制 id 和 digest，填入实际 Gemini 模型名 model、8 至 400 字核验说明 note 和结论 decision。hold 表示暂缓，excluded 表示排除，verified 表示可以公开基础档案。通过还须提交以下字段。

| 字段 | 依据 |
| --- | --- |
| source | 核验过的 Know Your Meme 具体模板页，路径为 /memes/英文短名 |
| sha256 | 本次所见公开原图原始字节的 SHA-256 |
| searched、visual_match、safe、fictional、established | 分别确认已搜索、视觉吻合、安全、虚构和具有固定用法，均为布尔真值 |
| real_person | 必须为布尔假值 |
| zh | 可选中文名，2 至 24 个汉字或间隔号 |

过期、已处理和哈希不符的回执会被拒绝。状态中只把 outcome 为 new 的条目计为新增，其他条目按原因分列。回读七语页面、原图和来源链接，确认没有误开创作权限。

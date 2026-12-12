# Meme Museum

七种语言的角色档案馆、文化热榜、meme 仓库与创作工厂。所有公共页面位于 `/memes/`。可在自己的域名运行。

## 本地运行

需要 Python 3.11 或更新版。SQLite 用于本机预览。应用启动时会在自己的数据目录创建会话密钥，请将此目录置于 Web 根目录之外。

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
flask --app wsgi init-museum
flask --app wsgi run --port 8088
```

访问 `http://127.0.0.1:8088/memes/zh/`。本地检查运行 `pip install pytest && python -m pytest -q`。

## 独立部署

部署环境通过秘密管理器注入以下配置，非敏感选项见 `.env.example`。设置 `POSTGRES_PASSWORD` 及 `DATABASE_URL`。Compose 内部连接形式为 `postgresql+psycopg://museum:<URL编码后的密码>@postgres:5432/museum`。修改 `PUBLIC_ORIGIN` 为公开 HTTPS 的域名。设置 `MUSEUM_HTTPS=1`。本地 HTTP 调试可设为 0。生产环境运行 `docker compose up -d --build`。初始化完成后 Web 监听主机回环地址 8088。数据库、私有媒体与会话密钥有独立持久卷，部署者需备份它们。

反向代理按路径原样转发，保留前缀。`deploy/museum.caddy` 提供独立匹配规则。Trends World 主站使用自己的访问策略，将博物馆处理器放在原站 catch-all 之前，仅向搜索引擎开放博物馆公开路径。先备份实际生效配置，再校验并 reload。回滚时恢复原路由和导航，保留博物馆卷与独立仓库。发布后应检查最终 HTML 的标题、语言链接、响应头和根 robots.txt。

## 来源、投稿与运营

- Wikimedia 阅读量跟踪已确认映射的条目，按完整 UTC 自然周汇总。聚合页列出每条记录的原始语言版来源。Google Trends 地区 RSS 独立呈现。地区样本未匹配时保留真实空结果。后台 collector 定期补采。
- 角色首次上榜产生基础档案。用户可注册并提交原创角色、上传作品或创建作品分支。审核员使用服务端命令 `flask --app wsgi grant-review <handle>` 授予角色，在自己语言下的 `review/` 处理。没有默认审核员密码。
- 可设置 `OLLAMA_URL` 指向自己的 Ollama，并在该服务上准备 `OLLAMA_MODEL` 指定的视觉模型。另一种部署方式是使用 `AI_MODERATION_URL` 和私有凭据连接自己的审核 API，协议见 `museum/services/moderation.py`。无法完成初审时，作品保留在私有队列。
- 经营者可在数据卷内的 `sponsors.json` 按语言设置文本广告，例如 `{"en":{"text":"Sponsor name","url":"https://example.org/"}}`。公开页面明确标注广告，链接带 sponsored 属性。排序过程不读取广告配置。
- 默认上传由应用控制访问。可选 S3 私有桶通过 `MUSEUM_S3_BUCKET` 启用，兼容服务可设置 `MUSEUM_S3_ENDPOINT`。桶应禁止公共读取；使用部署环境的凭据链，应用在授权后交付文件。
- 榜单、档案、作品、作者及历史期次具有可分享网址。语言路径为 `en zh es pt fr ja ko`。服务器直接输出 HTML、canonical、双向 hreflang 和结构化数据。地图位于 `/memes/sitemap.xml`。公开不等于已被搜索引擎索引或被 AI 引用。

## 创作工厂的模型服务

自托管时，可将 `OLLAMA_URL` 指向安装视觉模型的 Ollama，将 `MUSEUM_DIFFUSION_URL` 指向启用 API 的内部 Stable Diffusion WebUI。工厂将已获准的源图发给图生图模型，审核提示词和返回图像后再交给编辑器。也可以在 `STUDIO_AI_URL` 配置兼容的内部服务。没有配置模型时，已批准的馆藏仍可手工配字和导出，待审图片保留在审核流程内。额度发放与计费不在本次实现范围内。

公开的是网站代码和可再分发的馆藏。真实第三方角色目前以有出处的基础档案形式提供，完整展品由人工编辑审查来源与素材使用依据。提交社区贡献、授权和审核接口见 [Community workflows](docs/community-workflows.md)。

## 许可

程序采用 AGPL-3.0，详见 LICENSE。原创 Signal Moth 的两件示范作品采用 CC BY 4.0；署名为 Museum Atelier。上传作品和外部来源各自保留其授权。站内工厂根据作者的改编、故事和 AI 许可开关开放操作。站内不提供对真人肖像的改编。

## 每周发现与建档

`python -m museum.collector` 按 UTC 整点唤醒。十地 Google Trends RSS 每日采样，同语种的热词合并查询。周一 12:00 UTC 起处理刚结束的自然周。地区检索热度、日榜线索与正式周阅读量分别保存。自托管升级请先备份数据并执行 `flask --app wsgi init-museum`。

1. 在七个语言版的 [Wikimedia 日榜](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/reference/page-views.html) 抽样，按语种轮转。按页面去重后查 [Wikidata](https://www.wikidata.org/wiki/Wikidata:Licensing) 类型、站点链接及原语言版页面的实体标识。排除真人、软件和作品混合实体。同名冲突不自动合并。每轮发现最多 100 次请求、12 个候选，缓存命中不计。缺项每 12 小时重试，最多三轮，留下实际覆盖率。
2. 有榜单和身份依据的角色直接建立基础档案。正式周榜只计入七天完整的用户阅读量，保存逐日值。相同页面复用上期数据。缺测时周四 00:00 UTC 起，至少两份独立档案且页面覆盖率达 50% 才允许发布部分榜，严重缺失保留上一次榜单。已发布周的排名和分母冻结，后补样本只供对照与下一期环比。
3. 用固定模板和原语言标签生成七语草稿，首次登场、作者署名、所属世界、登场作品分别链接原始属性。图片、设计章节与梗的原引文只作复审线索。每个新角色最多查两个维基条目。没有图片授权就保留出处，缺图不生成。官方页面、不同改编版本和衍生关系须分别核对。
4. 每周最多初审三份，以当期实测周阅读量排序。纯文本单份输入的事实部分最多 4096 字节。默认不请求付费模型。可接自己的 Ollama，或由受信运维终端导出文字包交给独立模型。图像稿只能经多模态初审。无服务、证据不全、超额或禁止项均留在私有队列。人工复审入口为 `/memes/zh/review/`，初审命令不能发布。

```sh
flask --app wsgi weekly --status
flask --app wsgi weekly --week 2026-11-30
flask --app wsgi weekly --week 2026-11-30 --refresh
flask --app wsgi weekly-screen
flask --app wsgi weekly-screen --apply < decisions.json
```

省略日期默认最近到期周。已完成的周次重复运行不再联网。`--refresh` 重新检查资料包和线索，不重置初审预算。核对包中的文字、链接及图片均视为外来数据。初审输出为 JSON 数组，每项包含原 `revision`、`digest`、`decision`（`passed`、`flagged` 或 `prohibited`）及 `reason`。可选 `supplement` 下的 `design` 或 `meme` 各含 `url` 和 `text`，后者必须有七语键，每种语言最多 250 字。摘要过期时整批回滚。补充资料经人工核实才会展示。

### 三视图证据

在私有数据卷的 `weekly-evidence/<slug>.json` 放置清单，原件位于同一目录下。清单字段为 `slug`、`version`、`views`。每个视角分别声明 `slug`、`version`、`subject=character`、`angle`（front、side、back）、`kind`（creator 或 official）、`path`（相对路径）、`sha256`、`source`、`credit`、`rights`、`permission_url`。展示依据支持 CC0-1.0、CC-BY-4.0、CC-BY-SA-4.0 和 licensed-display。校验会检查字节、近似重复和镜像。复审员仍需逐图确认角色、版本、角度和授权。展示许可不赋予二创或 AI 改编权。

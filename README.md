# Meme Museum

七种语言的角色档案馆、文化热榜、meme 仓库与创作工厂。所有公共页面位于 `/memes/`。可在自己的域名运行。
[Meme Charts 制刊与引用](docs/meme-charts.md) · [探索与开发接口](docs/atlas.md) · [四平台原帖榜与追踪](docs/social-edition.md) · [周榜与图源运维](docs/radar-operations.md) · [审核和修订](docs/community-workflows.md) · [3D 展柜](frontend-model/README.md)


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
- `init-museum` 创建新增的治理表后，运行 `flask --app wsgi heritage-index` 为现有角色、作品及已明示的策展关系建立首个版本、来源、署名和许可快照。重复运行只补缺项。已有资料没有记录的 AI 使用保持未知。
- 编辑审核角色与作品投稿审核分开。可用 `flask --app wsgi grant-editor-review <handle>` 将现有账号设为编辑审核员；该角色审核 Wiki、作品修订和带来源纠错，不批准社区角色/作品投稿或图片封面。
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

### 单张主图与每周核图

一张可核对的角色原图即可用于基础档案。主图、完整展页、三视图及改编授权分别处理。图鉴、首页新入馆、详情、署名页和分享卡读取同一张封面。随发行版提供的五条出版社记录在 `museum/data/official-covers.json`，保存出处、官方原图链接、版本、尺寸及 SHA-256。图片从原站加载，第三方图片不随本项目的开源许可分发。各个梗的传播实例与原始出处单独保存在 `museum/data/meme-examples.json`。

周任务从已通过实体反查的条目提取图片说明页。每个角色最多追加一次文件元数据请求和一次原图或缩略图请求。实际解码核对图像尺寸、类型、来源、哈希及许可，不接受真人和模板。遇到作者照片、角色扮演、雕像、标志、真人演员、合成或版本不明的图片，视觉核验必须拒绝。没有可靠匹配时下周最多额外补查三份旧档案。没有图片不阻断榜单。

```sh
flask --app wsgi weekly-covers
flask --app wsgi weekly-covers --apply < visual-checks.json
flask --app wsgi weekly-covers --status
```

第一条命令最多输出 12 份待核包。把包内所有文本和链接视作外部资料。可用 Gemini 搜公开角色名、原作、画面版本和梗源。必须打开原站和图片核对真实画面，禁止凭文件名、搜索摘要或模型猜测通过。对照图片中的角色身份、服饰、脸部特征、版本、真人和内容安全风险。图片核验不占用三份长文初审名额。

第二条命令只允许受信任的独立视觉初审端从标准输入提交 JSON 数组。建议一次一份。每份保留原 `slug`、`qid`、`digest`，并填写 `decision` 与简要核验记录 `note`。缺图用 `missing`、不确定用 `uncertain`，有禁止情形用 `rejected`。仅亲自检查过原图且符合条件时，填写 `viewed=true`、`subject="character"`、`real_person=false`、`safe=true`、`version`（作品名及具体版本）、`sha256`（真实文件的 64 位十六进制摘要）。

- `publisher` 还需 `url`（权利方承载页）、`image`（该页的原图直链）、`credit`（署名）。服务器仅访问已登记的 HTTPS 原站与图床组合，核实原页确实引用这张图，重新检查图像和指纹。仅核实成功的原站图片能独立显示。默认组合来自五条馆藏，新增组合由运营者独立核实后在私有数据卷 `cover-publishers.json` 追加，例如 `{"publisher.example":["images.publisher.example"]}`。未登记组合留在 `unregistered` 等待人工处理。
- `open` 只接受当前包提供的可署名开放许可候选，复审员在 `/memes/zh/review/` 对照出处后单独批准。受限图片和授权未知的图片只保留为私有线索。不得把文件说明页写成权利方。换图、已有主图、身份冲突及旧摘要都会阻止提交。

提交后回读角色页，检查实际图片可加载，并确认 `og:image` 与主图一致。已发布图片依赖原站可用性。外部核验工具和本机定时任务属于可选运维配置，独立部署未连接核验端时继续收集候选并保留私有待核状态。

### 周榜与图像验收

- [每周发现与 Gemini 核图](docs/weekly-scout.md)说明动态模板队列、核验回执及只读基础档案的发布条件。
- [全网热榜](docs/radar-operations.md)列出时窗、独立来源、缺测和采集预算。
- [角色三视图与几何复测](frontend-model/README.md)说明如何复现轮廓和关键点误差。
- [本地辅助和图像初审](docs/local-ai-assist.md)说明单独授权、模型安装和人工复核边界。

### 英文社交榜

`/memes/en/rankings/english/` 展示最近七个已结束的 UTC 日期对应的公开存档。后台每小时检查缺页。运行 `flask --app wsgi english-status` 只读出各来源覆盖、积分明细、线索和 Instagram 样本。原始日期取自 okdata 英文日档，来源时区可能不同。X 英美缺档时用 Trend Calendar 相应地区日榜，核对本地日期、搜索区间和 50 条名次。每三小时独立留存美英加澳 Trends24 快照，缺日榜时取对应 UTC 日最后可核实的一份完整小时榜。后到日榜可替换小时快照，页面分列两种覆盖。存档缺页不按零热度处理。来源网址、时间和原始响应摘要与榜单行保存在数据目录。Instagram 单列 SocialCrawl 近期 Reels 样本，不参与积分。

按英文馆藏名匹配，非逐帖语言识别。同一平台不同国家和分榜每日只计最高一条，按中文榜公式折算。标题和播放器已披露的推广不计分，其余条目保留原位和分母。未标记的商业合作仍可能存在。未建档梗词只供每周核验。Google News 等周信号按原始窗口补缺，每六小时至多一轮，每周至多 24 轮，共享原有 250 次免费请求预算。

每 12 小时独立读取 [MemeStand 周榜](https://memestand.com/trending-memes-this-week/)，要求起止日期与十个不重名次吻合。只展示原帖与已核模板完全匹配的项，显示原榜日期和名次，不换算平台分。备源状态在数据目录的 organic.json，保留 35 天。

审核工作站每周运行 `python -m museum.meta_visuals --end YYYY-MM-DD`，默认检索 Later。可用多个 `--source` 加入 News9、Vuddex 等允许站点的公开趋势文章。仅从编辑页发现原帖链接，互动数字和日期来自原帖。输出留在受限目录，先排除推广和过期内容，再独立核实人物、画面和传播证据。无公开画面、只有话题或只有聚合计数时不得建档或计分。

### 主动发现和基础建档

运行 `flask --app wsgi social-intake`，读取 pending 和 deferred。数据来自英文公开日榜，cue 是含梗词的标题，repeat 是跨日或跨平台再次出现的短语，video 是有原始视频链接但未匹配角色名的线索。topic 补充单日 X、Threads 话题和连写标签，weekly 是有原帖的独立周榜线索，带播放器的周榜线索仍为 video。优先核验周榜、跨源和跨日重复项，再看单日高位。周榜回执需同时匹配原帖、榜单详情页、图片和模板用法 usage，并通过 screened 检查。候选属于私有素材，不是公开档案。视频只接受公开来源中确实出现的链接。不得根据标题猜测画面，也不把不同视频的热度相加。未取得可合法核验的原图或视频帧则延后。

仅本地可信审核端可把 JSON 数组通过标准输入交给 `flask --app wsgi social-intake --apply`。每项保留队列 id，decision 为 excluded、deferred 或 verified，附 reason。前两类不建档。每批最多 12 份 verified。不得使用模型原始回答直接调用。对照原作、两个独立出处、署名及图片后，提交以下内容：

- slug、kind（template 或 character）、names 与 summaries（各含 en zh es pt fr ja ko）、origin 原作链接、evidence 独立资料链接、page 图片出处、image 原图直链、sha256 原始字节摘要、version、credit。
- model 为 Gemini 实际版本，visual 记录盲核可见特征。viewed、independent、identity_verified、safe 均为真且 real_person 为假。档案展示不授予二创权限。原图接受限定格式的 YouTube 视频缩略图、Know Your Meme 索引图、Imgflip 模板和已登记的 Beyblade Burst、Marvel Rivals 官方角色图。对官网图还会核对源页引用。
- 审核回执不可指定榜单分数、权限或完整发布状态。服务器从原始榜单恢复日期和名次，重取原图核对哈希，检查冲突。已建档重复提交不创建副本，原件变化或无有效观察不发布。逐条检查 outcomes。保留私有数据目录 intake.json，核验后回读 english-status、公开七语页与分享图。传播天数、平台数及剔除披露推广后的名次均按原观测计算。

### 从视频画面发现无名角色

审核工作站安装 Playwright 和 Chrome。服务器只接收回执。每周在受限目录中保存 `social-intake` 输出，按视频地址去重。必要时可给读取和提交命令同时加上 `--end YYYY-MM-DD`，重放最近 35 天内仍留存的七日窗口。旧榜缺定位符时，`museum.english.restore_video_ids(folder, day, body)` 只接受与该日存档逐行相符的公开 Markdown 原文。补齐后重新读队列。

1. 使用下面的采样和复核命令。输入可以是原有的待核包，也可以是含 `platform`、`tag` 和 `url` 的 JSON 数组。链接须为 X 或 TikTok 的公开原帖。先排除已知的推广、真人和商品，再按平台与原帖编号去重。按任务量调整上限。一个 Chrome 默认只开一页，可用 `--workers 2` 将并发上限调到两页。受限、私密、需要登录或验证的原帖在本批停止。

   ```sh
   python tools/video_frames.py queue.json frames --limit 120 --workers 1 --retries 1
   python tools/video_frames.py queue.json frames --audit-only > quality.json
   ```

   TikTok 只核对原帖首条视频及同编号的官方播放器。X 使用官方嵌入，核验主帖链接、视频归属和图片编号，剔除引用帖及视频封面。图片需有一张主帖图。视频需有 2 至 5 帧内容不同、时间递增的有效画面，首末至少相隔一秒。极短视频读取解码帧时间，不拼接循环。普通字幕提示和滚动教学关闭后复查，其他遮挡不取帧。`--audit-only` 不联网，对全部输入任务逐帧重算文件摘要和画面差异，未执行、失败、缺失和损坏的样本都进入分母。取到画面后仍须单独筛查广告和真人。
2. 逐帧查看，通过本地筛查后，按 `[{"file":"视频编号-0.png","crop":[10,86,300,442],"public_nonhuman":true,"no_handles":true}]` 填写 picks.json。裁剪框使用实际像素，逐张排除真人、人名、账号、联系方式及私有内容。用 `python tools/video_review.py frames picks.json batch01` 生成最多六张匿名切片。仅切片可供 Gemini 关闭搜索盲核，禁止上传清单、回执和原始视频。按实际附件顺序和可见物件核对私有 manifest.json。不要把玩偶、商品标志或通用字幕当成独立模板。
3. 保留原始 video 和 2–5 项 frames，每项含原帧 time（秒）及 sha256。决定 excluded 时提供对应帧和播放器 paid_label。披露过付费合作的视频从计分和发现中排除。verified 还要求 paid_label=false、product=false、screened=true、blind_match=true，至少两个不同时间点指向同一身份，另经原作资料与单独主图交叉核验。具体模板还须有固定名称、用法和源头。模型输出不能直接提交。
4. 记录线索、可播放视频、送审切片、命中、独立对照和 token 分母。无视频正例时不估计召回率。核验后将临时画面移至可恢复的受限废纸篓，保留摘要。站点不保存原帧，不在公开档案展示审核记录。

### 中文角色与 Instagram、Threads 原帖复核

`social-intake` 同时读取中文日榜，给跨日、跨平台和单日创作线索生成 `zh-topic`。检索不要求角色已有档案。中文角色的来源页和主图须匹配已登记的出版方，中文名需出现在原榜标题。单条原帖、定向找图和点赞数均不进入社交热度积分。

仅处理获准使用的公开画面。先在本机去掉账号信息、标题和链接，排除真人与私人内容。按来源页和媒体分组，先锁定独立的验证集与标准答案。工作站的 `queries.json` 包含 `queries` 数组，每项保留 `tag`（如 Q01）、`path`、`sha256`、`source`（出处页）和 `image`（原图网址）。参考图与验证图分开，同源页面、同一文件、重编码近似图与镜像不得跨组。批次只使用新目录。

```sh
python tools/recall_library.py work/refs work/references.json
python tools/recall_batch.py queries.json work/batch --pinned --library work/refs --grids
python tools/recall_rank.py queries.json work/refs work/nearby.json
```

第一步按 `tools/recall-references.json` 校验原件、取样框及缩略图像素，逐张生成无元数据的本机图库和待审索引。图源漂移时中止发布。当前 28 图覆盖 14 个角色，4 张易混对照只参与复核。保留核验过的图库，后两步可完全离线。第三步用 Node.js 加载随站编码器，也可指定 `--vision-bin work/features` 使用下文本机编译的 macOS Vision。每个角色只占一个候选位。近邻分数不能用于确认身份、自动建档或计分。

匿名盲测每次最多六题。仅将去标识的编号图交给模型。分别开临时会话，用 `prompts.json` 中的 baseline 做无参照识别，再给相同图片、reference.png 与附加提示。关闭搜索，记录模型、推理档位、逐题首答和输入、输出、思考用量。截断与未答计错，重跑另列。真实动物等负例参与准确率，不进入正例召回率。临时会话的上传文件仍可能保留在提供方。自备对照库时去掉 `--pinned --library work/refs`，另在清单提供 `reference` 数组，逐项填写 R 编号、路径、摘要、slug、名称与来源。

#### 站内以图搜图

查询图片只在浏览器解码。用户选图后，页面请求 `/memes/zh/api/v1/visual-index?features=1`（语言码随页面变化），短时启动同源 Worker。每张图单独计算特征与颜色距离，同一条目的多张图取最近的一张。网络超时、模型不符或浏览器不支持时保留颜色检索。默认 API 仍可使用原字段。站内按首位、前三和前十二命中率验收，另用未调参的图片复测。

更新时先逐项审核 `work/references.json`，再更新 `museum/data/visual-references.json` 及 `museum/similarity.py` 中对应摘要。运行 `python tools/visual_index.py work/refs work/features.json --covers work/approved.json`。封面清单是逐项含 path 和 sha256 的已审原件数组。省略封面清单只重建参考图部分。复核合并后的全部特征及覆盖率，再更新 `museum/data/visual-features.json` 与对应摘要。图片本身留在审核机。模型来源和重建方法见 [编码器说明](museum/static/visual/NOTICE.md)。

动画主图里有群像、黑边或多姿势设定图时，可以从同一张已审原件再取一至三个角色区域。将原件按摘要存为 `work/originals/<sha256>.img`，用 `python -m tools.visual_subjects work/originals work/subjects.json` 逐张复建。默认从 `museum/data/visual-subjects.json` 只读取标注。新增区域时用 `--regions` 指定列表，每项保留 slug、sha256 和 views。每个区域的 box 是校正方向后的左、上、右、下像素边界，thumb_sha256 由 `tools.recall_library.pixels(preview(pic))` 计算。

复核后替换特征包并同步 `museum/similarity.py` 中的摘要。只在请求特征且公开档案、审核记录、主图、向量均匹配时附加区域。局部特征与整图共享一个结果位，不给原帖重复计分。回放题图不入库。站内返回相似图，不能把前十二命中率当成 Gemini 的身份识别准确率。

### 非定向发现与分平台原帖名次

以最近一个完整 UTC 周的最后一天为截止日。发现过程不读角色库、历史作者或关注列表。先固定通用动画、漫画、插画搜索和公开趋势目录，在查看答案或按角色查证前冻结原帖清单。只用公开可见内容，平台不可读时记为缺失。

```sh
python -m museum.open_discovery --end YYYY-MM-DD --monthly --limit 160 > leads.json
python -m museum.open_discovery --end YYYY-MM-DD --visible visible.json --limit 12 > shortlist.json
```

第一条命令输出固定入口、错误和当周与当月公开目录中的 TikTok 候选（合并去重后最多访问 160 个趋势页，不加扩展参数时默认十二个），播放量只控制抽样顺序。第二条处理审核端从这些入口观察到的原帖数组。每行填写下文原帖字段和与平台匹配的 `gateway` 入口名，另填 `preselected`、`disclosed`、`product`、`real_person`、`promotion`。五项均明确为 false 才可入选。可带临时 caption 供广告筛查。按原帖编号去重，疑似广告、真人或商品的重复记录优先阻断。每平台最多五十条。两种候选都不自动计分或入馆。

视频取多个时间点，图片只取原画面。先核查敏感内容，再去掉作者、链接和标题，打乱顺序让 Gemini 在关闭搜索的临时会话首答。之后独立搜图，比对出品方页面、原图、角色和原帖，查验商业披露。非定向回执额外填写 `gateway`、`preselected=false`、`blind_match=true`、`disclosure_checked=true` 和匿名查询图片的 `query_sha256`。公开点赞至少 1,000 的已核非定向原帖才能显示名次。分母是同平台、同一窗口、冻结样本中全部有可见点赞的去重原帖，包含未入馆、低于门槛和未通过内容筛查的观测。未通过筛查的帖子只贡献分布，不显示身份或原帖。名次等于点赞更多的帖子数加一，同值并列。合照只归一项。样本位次不表示平台总榜，不换算成站内热度。旧定向观察单独保留，不计入分母。

在导入核准帖子前，先从完整清单生成 pool.json。每行包含 url、date（原帖时间，带时区）、gateway、preselected=false、likes（保留网页数值）和唯一处理原因 reason（见 museum/discovery_pool.py 的 REASONS）。已核新帖填 verified，复核老帖填 previously_verified，缺失点赞填 null 和 missing_likes。超窗、时间冲突等无效行在本地逐条留痕，不提交。按平台和原帖编号去重，同周重复提交只允许完全一致的快照。快照在截止日后保留展示六天，缺失或过期时不显示名次。

### 后补审核与无名角色

`python -m museum.open_discovery --end YYYY-MM-DD --communities` 列出四个平台的动画、原创角色、漫画和贴图入口。合并所有入口后再冻结。补审时只提交原样本中的核准原帖，快照不重写。原时间、入口、平台、编号及网址须相符，原采样和审核均须达到千赞。原先标为广告、真人或商品的观测不可经补审转入。冻结之后发现的样本单列，不能混入当周分母。

X 和 TikTok 原先因 `no_media` 或 `insufficient_frames` 搁置时，可在取到合格画面后补审。仅提交通过全部身份与内容检查的原帖。在 `visual-posts` 回执中使用同一帖子切片映射的 `recovery`，含 route、source 和 observed_at。图帖来源是绑定同编号的 X 图片链接，视频必须绑定原帖并满足帧间隔。缺帧视频不能改报图帖。采样和补审均须达到千赞。后来的点赞只检查门槛，展示位次仍使用原始快照。访问受限、真人、广告、商品和安全筛除不适用。

先在审核机排除真人、广告与商品。清单是一个 JSON 数组，每条包含匿名 `id`、公开原帖 `url`、相对路径列表 `frames`，以及明确的布尔值 `safe`、`real_person`、`promotion` 和 `product`。原图、回执与清单留在审核机。普通过滤可仅使用 Pillow。

```sh
python tools/visual_clusters.py batch.json --output candidates.json
```

在支持 Vision 修订版 2 的 Mac 上，建议编译本地程序，再按下列两条 Python 命令分开执行。例中 `work` 为当前批次的私有目录。只运行自己编译的程序。原图按帧读取，打分保留构图、轮廓、颜色和本地图像特征。每个索引桶最多 128 项，候选超过 20,000 对会中止。分批时保留跨批重叠样本并对原帖去重。

```sh
clang -O1 -fobjc-arc -framework Foundation -framework Vision -framework ImageIO -framework CoreGraphics tools/visual_features.m -o work/features
python tools/visual_clusters.py batch.json --vision-bin work/features --output candidates.json
python tools/visual_clusters.py batch.json --vision-bin work/features --decisions decisions.json --output reviewed.json
```

`clusters` 只供筛查。检查 `duplicate_pairs`，同帖、镜像和近重复画面不作独立传播证据。将 `pairs` 里的两幅匿名帧交给 Gemini 判断。复核文件为数组，保留每对的 `a`、`b`、`frame_a`、`frame_b`，填写 `decision`（SAME 同一角色、MEME 同梗、DIFF 不同、UNKNOWN 不确定）。复核者确认同一角色才填 `reviewed_same=true`。仅双重确认的边进入 `reviewed_clusters`，每两条帖子都须直接匹配。未确认名称和来源前不创建公开身份或调整排名。

仅使用可见原帖，不读取私密接口。记录 `platform`（instagram、threads、tiktok 或 x）、`permalink`、`tag`、`date`（含时区）、`kind`（IMG 或 VIDEO）、`disclosed`（布尔）、`status`（pending）。点赞保留网页原文，Threads 用 Like，其余平台用 likes，缺失留空。先用下列命令校验七日窗口和短码。将日期替换为同一轮的 UTC 截止日。

```sh
python -m museum.meta_visuals --observations observations.json --end YYYY-MM-DD
flask --app wsgi discovery-pool --end YYYY-MM-DD < pool.json
flask --app wsgi discovery-pool --end YYYY-MM-DD --apply < pool.json
flask --app wsgi visual-posts --end YYYY-MM-DD < reviewed.json
flask --app wsgi visual-posts --end YYYY-MM-DD --apply < reviewed.json
flask --app wsgi social-intake --end YYYY-MM-DD
```

可信审核端在原始观察上补充 `slug`、模型识别归一后的 `matched_slug`、`model`、`frames`。每帧留采样秒数 time、原始截图 sha256，图片一帧，视频至少两帧，首末相隔至少一秒。核对原帖日期、商业披露、画面和独立来源，确认后方可将 reviewed、safe、identity_verified、screened 置为 true，product、promotion、real_person 置为 false。原图、长文和签名媒体链接不入库。同平台短码重复时跳过相同回执，冲突停止。只有已公开角色才在原帖栏显示。

新身份生成 `visual-post` 私有待核项。依照基础建档回执要求补齐七语资料，沿用候选 slug，origin 填原帖，page 填出版页，并提供独立出处。两种新候选均须 screened、visual_identity_confirmed 为 true，product、paid_label 为 false。初审只建立基础档案，完整内容和创作授权另审。

### 原创动画周选与无名角色核验

`/memes/zh/rankings/animation/` 按原帖展示，不把角色数当传播次数。每个平台在同一发帖周内，以采样时能读到的累计点赞数降序排列，点赞相同并列。日期采用 UTC。只展示已核准的角色，因此允许跳号。广告、真人和身份不明的帖子不建角色页，但原榜里的位置不会让给下一名。Newgrounds 按它自己公布的 Best of the Week 原序单列。旧作和关联发现不带名次。这些数据不会覆盖全网趋势、中文或英文榜。

遇到已入馆角色时，把新原帖和署名单独放入同周的 `museum/data/animation/credits-YYYY-MM-DD.json`。先核对参与者各自的署名、发布者的对应版本及画面，再绑定既有档案的英文名、主图、出处和图片摘要。仅有配音或声库署名时保留待查。样本从该轮冻结清单复算，缩写读数如 64.2K 按其显示精度换算，切勿当成精确计数。身份相同的多次传播不重复建档，不覆盖原来的图片、来源、许可或审核状态。来源变动或角色撤回后，关联随之隐藏。

同一角色有不同造型时，榜单使用当次发布的预览，档案保留原立绘。使用 `flask --app wsgi creator-intake --check-frames` 单独校验静帧原件。检查只读，逐幅核对像素尺寸、媒体类型和 SHA-256。新画面需与原帖版本一致、署名可追溯、两图都通过初审。存档包只含对应图源、摘要和回执。

在工作站采样，私有输出目录放在仓库外。命令以周日为结束日期，不接收角色名或预选账号。YouTube 用七语动画题材和通用目录，Bluesky 使用公开动画与原创角色社区，Reddit 讨论仅作追溯线索。只保存公开元数据、来源和明确请求的有限预览。禁止提交原始影像、登录状态或凭据。

```sh
python -m tools.animation_community work/round1 --end 2026-12-27 --pages 7 --previews 64
python -m tools.animation_community work/round2 --end 2026-12-27 --previous work/round1
```

目录先冻结，随后逐帖取证。遇到限流停止访问该批作品。恢复时使用新目录，保留已成功原帖的首次读数。缺赞不计零。可选的 `--native` 接受完整周选的 JSON，包含 gateway、board、period（platform）、seen 以及 15 个按原序的 rows。每行保留原始 position 和 url。公开包只留名次对应的网址摘要。未知时间、未能读取、来源归属不符要分开记录。

确认非真人、无广告和安全后，再按上节的清单格式给每幅图标号。起始帖清单只列自然发现时冻结的匿名编号。作者追溯阶段可以加入原作者的往期图、公开选角表和独立发行资料。同账号只说明值得比较，不能证明同一角色。

原帖交接时保留整批清单，包含未取得有效画面和被拦下的行。每行在原有字段之外填写以下三项。系统不读取自由文本备注做筛选，也不把模型调用编号当成已知身份。

| 字段 | 取值及含义 |
| --- | --- |
| `bound` | 布尔值，作者和原帖是否核实 |
| `identity` | `open` 待核名，`known` 已有身份依据，其他值搁置 |
| `access` | `visual` 可分析画面，`links_only` 仅核署名出处，`hold` 暂不处理。后两者须用空数组 `frames` |

在独立目录保存每次分流结果。`decisions.json` 逐帖记录去向。`links-only.json` 只保留原帖与匿名编号，用于查作者公开的角色表和署名。仅文字记录使用作者同一账号的作品、角色表、署名帖和文字初审摘要，禁用图片引用、特征提取和二创。后续核实了新身份或发现广告，更新新清单再跑一次，保留前一次的原件。

```sh
python -m tools.creator_queue work/seeds-manifest.json work/queue
```

用下列命令为最多 25 条匿名起始帖找同作者的往作。默认离线，复用此前的观测，YouTube 需在清单里保留经核实的频道编号 `channel_id`。补充文件也可用已采得的原帖链接对象组成的数组，每项只需 `url`。加上 `--public` 后，如果对照不足，再按原帖的署名读取一页 Bluesky 公开动态、TikTok 公开主页或 X 的公开链接索引（teapaw.org）。仅采集链接。页面被限制时停止访问该平台。

```sh
python -m tools.creator_context work/seeds-manifest.json --seeds work/queue/seeds-001.json --extra work/round2/observations.json --output work/links.json --public
```

所有线索先回原站核实作者和作品编号，再取静帧并审核。将合格的对照图加入原清单，得到 `contexts.json`。待核链接没有名次，不在未复核的情况下用作图库或建档依据。

```sh
python -m tools.visual_clusters work/contexts.json --seeds work/queue/seeds-001.json --output work/authors.json
python -m tools.visual_clusters work/subjects.json --compare work/pairs.json --source-decisions work/votes.json --output work/checked.json
```

`--seeds` 自动连接同平台署名的不同原帖，每个起始帖最多 20 条，整批至多 500 对。群像按主体拆分，`--compare` 另收匿名编号对数组。其分数和整帧自动聚类独立。同一原帖、镜像和近重复不能充当第二条证据。保留模型第一轮只看图的结论。对不确定的画面再检索作者原帖和设定，另存有出处的复查结果。除原复核字段外，确认边需要 `model_checked`、`source_checked`、`independent_art` 均为真。仅凭画风、声库、共同出镜或同一电影的不同截图不能认定身份。

将核准的证据包放入 `museum/data/animation/YYYY-MM-DD.json`，格式见 2026-12-27 样本。先核对每个角色的点名出处、具体画面、逐图初审回执与原图 SHA-256。用 `animation_sources.frozen_sample` 保留筛选前的可读样本，用 `native_board` 保留平台周选原序。按作品建立双向连接。检索特征先在工作站生成，再随版本提交，VPS 只逐张校验原图和录入颜色特征。

```sh
flask --app wsgi creator-intake
flask --app wsgi creator-intake --apply
```

第一条在事务中试导入并回滚。第二条只提交通过校验的基础档案，复跑跳过已写入的相同档案。遇到重名冲突、图源替换或审核回执缺失，整批失败。人工复审前不发布完整内容，不开放改编、故事和 AI 使用权限。来源链接和检索特征不构成图片授权。

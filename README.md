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

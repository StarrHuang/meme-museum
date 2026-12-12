# 从一张表情找到作品、角色和作者

打开 [中文馆](https://trends-world.com/memes/zh/)，选一张榜单图片进入角色馆。奶蛙有三视图、设计资料、关联档案、作品和创作入口。奶龙的「版本」可以同时查看两套造型。「档案修订」记录资料和贡献者的变更，造型与编辑历史分开维护。

## 可独立部署的组成

保留 Flask、PostgreSQL 和普通链接。SQLite 可用于本地验收。公开页面在服务器渲染，同时生成 canonical、语言链接和结构化数据。关系图增强组件用 React 和 TypeScript 打包。关闭脚本时，图谱下方仍有关系、作品及出处的链接。3D 展柜用 Three.js 读取站内 GLB，模型加载失败时保留平面资料。仅为有核实依据的版本开通相应展柜。

[安装说明](../README.md)中的基础初始化完成后，按顺序运行下列命令。旧实例先备份数据库及私有媒体。无需重置主键、重写旧链接或导入测试数据。

```sh
flask --app wsgi init-museum
flask --app wsgi heritage-index
flask --app wsgi radar-publish
flask --app wsgi visual-index
python -m pytest -q
```

生产运行已提交的浏览器资源。修改前端时从空依赖目录构建。

```sh
npm ci --prefix frontend
npm run build --prefix frontend
npm ci --prefix frontend-model
npm run build --prefix frontend-model
python3 frontend-model/verify_model.py
```

## 公开路径

下表的路径相对 `/memes/{lang}/`，语言可选 en、zh、es、pt、fr、ja、ko。

| 地址 | 作用 |
| --- | --- |
| `rankings/global/`、`rankings/rising/`、`rankings/memes/`、`rankings/classic/` | 查看综合、增长、模板与累计榜，含出处、覆盖及期次 |
| `explore/?q=加班` | 查场景、情绪、角色名、原作标题或台词 |
| `collections/`、`templates/`、`creators/` | 从专题、模板或创作者发现作品 |
| `universe/milky-frog/` | 沿有向关系查来源，切换中心角色 |
| `wiki/milk-dragon/versions/`、`wiki/signal-moth/model/` | 选两张发行方造型对照，或查看授权模型 |
| `api/v1/search?q=milk&limit=12&offset=0` | 获取公开结果，type 可选 all、wiki、works、templates、remix、gif。每页最多 60 条 |
| `api/v1/records/milky-frog` | 获取角色别名、摘要、来源与可见关系。reference_only 标记真人模板 |
| `api/v1/visual-index` | 获取公开图片的缩略特征。在浏览器中完成相似度计算 |

场景由编辑维护跨语言词表，图像检索比较缩小到 12 × 12 的 RGB 色块和相邻色差。两者都不调用收费模型。相似度只能用作线索。首次回源会核对已审 SHA-256。周巡检直接复用核图字节建立索引，指纹不符时交给人工检查。未经许可的原件不会打包进开源仓库。原站下线或更换图源会影响外链显示。

收藏只保存在当前浏览器。每周使用统计默认关闭，开启后对同一访客、本周、同一对象和同一操作去重。DNT 或 GPC 优先，`api/v1/engagement` 只向授权管理人员提供按周统计。它不能推算全站访客数量。

## MCP 只读查询

用安装依赖的 Python 在仓库根目录运行 `python -m museum.mcp`。客户端使用 [stdio 传输](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)，可发现两个[只读工具](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。`museum_search` 的参数是 q 和可选 lang，`museum_record` 的参数是 slug 和可选 lang。默认访问 trends-world.com，部署者可将环境变量 `MUSEUM_API_BASE` 设为自己的 HTTPS 根路径，末尾带 /memes。本地调试也支持 http://127.0.0.1:8088/memes。

服务拒绝工具指定外部 URL、重定向或身份凭据，不提供任何写操作。调用方应将返回的第三方说明和链接视为外部数据。图片许可与代码许可分开，展示图片、引用元数据、改编作品和 AI 辅助改编分别核对。

[周榜与图源运维](radar-operations.md) · [社区审核与版本](community-workflows.md) · [模型构建与验证](../frontend-model/README.md)

# 本地 AI 配字与排版

## 实际技术路径

工作室随站提供 museum/static/atelier-ai/model.json，浏览器从本项目同源静态目录读取。studio.js 按页面语言把提示拆成词项，对示例语料和用户输入计算 TF-IDF 余弦相似度，再选择最接近的意图类别。内置的七类场景从馆方撰写的固定文案中给出选择，并附带一个可应用到文字图层的坐标、字号和对齐方式。

这是本地意图分类与模板选择，不是通用语言模型，也不生成新图像。提示词不会放入授权核验请求、服务器日志或第三方服务。授权请求只发送作品 slug、权利确认和 AI 同意状态；服务端从当前公开作品与角色记录复核许可。

## 授权边界

Orbit Wisp 是程序绘制的原创非人几何素材。作品本身标为 CC0-1.0；馆方另外通过 Museum Atelier Local AI Assistance Grant v1 明确授予这件作品的本地 AI 配字与排版辅助权限。两项授权分别存于作品许可字段和角色档案的 ai_assistance_license / allow_ai 字段。

Signal Moth、像素奶蛙以及其他作品的既有授权不因新增示范素材而改变。AI 辅助入口在每次使用时要求用户确认来源权利、单独勾选 AI 同意，并由服务端复核当前许可。现有图像上传预审与图像生成接口仍需要内部审核模型通过；本地配字功能不绕过这些审核路径。

审核器未配置、依赖缺失、模型权重缺失或校验失败时，图片预审会返回 503 并阻止素材进入画布；这表示系统无法确认，不表示图片已被识别为安全或危险。审核器就绪后，只有明确安全的审核结果返回 approved=true 和合法清洁栅格图时才放行；风险候选、不确定或异常均阻断。AI 图像生成仍需要审核提示词和生成结果。本地 TF-IDF 仅处理文字意图，不判断上传图片是否有风险。未通过预审的素材仍须走社区投稿审核，由人工审核流程决定是否公开。

## 发布种子

seed_exhibit 只创建 Signal Moth 及其两件作品；Orbit Wisp 使用独立且幂等的 seed_ai_assist_exhibit，避免改变原函数的既有种子契约。生产初始化流程应在 bootstrap.initialize_database 中显式调用该函数；若只需补入这项示范素材，也可在应用上下文中运行：

    from museum.assist import seed_ai_assist_exhibit
    from museum.models import Entry, User, Work, db

    seed_ai_assist_exhibit(db, Entry, Work, User)

## 本地验证

    .venv/bin/python -m pytest -q tests/test_studio_assist.py tests/test_studio_contracts.py
    node --check museum/static/studio.js

## 可选图像预审器

图像预审器位于 museum/services/local_screen.py，使用 [Xenova/clip-vit-base-patch32](https://huggingface.co/Xenova/clip-vit-base-patch32) 的 INT8 vision_model 与 text_model ONNX 文件。模型卡标注 MIT 许可；所选 vision 权重约 88.6 MB，text 权重约 64.1 MB。模型由 tools/download_local_screen_model.py 按固定 commit d15189d7028b43f1d3e65039190477f6af591c2a 下载；每个文件在原子落盘前校验 SHA-256。权重不入 Git，默认缓存目录是 ~/.cache/museum-ai-screen/clip-vit-base-patch32。

在已安装主项目依赖的环境中单独安装 requirements-screen.txt，再下载模型：

    pip install -r requirements-screen.txt
    python tools/download_local_screen_model.py --model-dir /var/lib/museum/models/clip-vit-base-patch32

服务提供 screen_canvas(image_data_url, prompt, phase) 适配入口。图像分数是固定英文风险描述与安全描述的 CLIP 余弦相似度，不是校准过的安全概率。只有安全标签分数过阈且领先风险标签达到 margin 才放入编辑预览；风险最高或无法明确区分时均阻断画布并标记需人工复核。返回值始终 publish_allowed=false。现有社区投稿仍需人工审核，不会因预审自动公开。

自由文本提示仅精确放行馆方固定安全文案；其他文本以及命中高风险词的内容都标记人工审核。屏幕筛查只提供粗粒度提示，可能漏判或误判；模型标签命中不能代替人工判断，也没有通过真实风险样本集的召回率验证。该模块可单独运行和测试；应用接线与服务启动配置由应用工厂显式完成，模型本身不会自动接入投稿审核或自动公开作品。

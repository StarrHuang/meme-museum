# Signal Moth 3D 模型流程

`generate_model.py` 会生成馆方制作的 Signal Moth 可旋转 GLB：包含独立的身体、翅膀、触角与足部网格，11 根骨骼、PBR 材质，以及振翅和触角摆动动作。馆藏官方三视图仍是角色设计的一手来源。

模型展厅通过 Vite 将 Three.js、`GLTFLoader` 和 `OrbitControls` 打包到 `museum/static/dimension-viewer.js`，运行时不依赖 CDN。WebGL 或 GLB 无法加载时，页面保留 Canvas 2D 示意图作为回退。

```sh
python3 frontend-model/generate_model.py
python3 frontend-model/verify_model.py
cd frontend-model && npm ci && npm run build
```

装有 Blender 时，可额外运行导入核对：

```sh
blender --background --python verify_in_blender.py -- ../museum/static/models/signal-moth-studio.glb
```

角色示意模型采用 CC BY 4.0。查看器使用 Three.js，其 MIT 许可文本保存在 `museum/static/models/THREEJS-MIT-LICENSE.txt`。

## 三视图几何复核

`geometry_accuracy.py` 对照馆方原创设定稿，测量正面、侧面和背面轮廓 IoU，以及已登记关键点的平均偏差。它读取 GLB 静止姿态网格，输出 JSON 数字和重叠图；此指标是馆内复核结果，不是官方准确率。

```sh
python3 frontend-model/geometry_accuracy.py \
  --baseline /path/to/signal-moth-baseline.glb \
  --evidence-dir /path/to/geometry-evidence
```

脚本在 `museum/static/models/` 更新页面使用的 JSON 与 PNG；在证据目录另存当前模型、基线、报告和重叠图。输入设定稿、模型文件及报告均记录 SHA-256。复核使用 macOS `sips` 栅格化 SVG，Python Pillow 生成三角面投影和轮廓掩模。相机固定为正面 `(x,y)`、侧面 `(z,y)`、背面 `(-x,y)`；设定稿按固定面板裁切，模型与参考都只做等比缩放至 320 px 高并水平居中。关键点坐标及其网格提取规则写在 `geometry_accuracy.py` 的 `LANDMARKS` 中。测量不对角度做旋转搜索、逐视图平移或非等比缩放。

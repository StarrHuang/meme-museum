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

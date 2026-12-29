# 浏览器本地视觉编码器

`encoder-v1.bin` 由 Ross Wightman 的 [timm/mobilenetv3_small_050.lamb_in1k](https://huggingface.co/timm/mobilenetv3_small_050.lamb_in1k/tree/5188129022623c1fd7e36401459eda145a81d7e9) 权重转换而来。原权重采用 [Apache License 2.0](APACHE-2.0.txt)。模型许可范围不包含图库中各角色的图片或二创授权。

Meme Museum 修改了推理格式。移除分类头，融合批归一化，按输出通道量化为 8 位，空间卷积保留 16 位。输入为 160 × 160 白底图，输出为全局平均池化后归一化的 288 维向量。浏览器和审核工作站使用同一份 JavaScript 实现。浏览器只在本地处理查询图，计算完成后释放线程。

从上述固定版本下载 `model.safetensors` 到仓库外的工作目录。在仓库根目录执行下列命令，输出文件须不存在。

```sh
python tools/visual_model.py work/model.safetensors work/encoder-v1.bin
cmp work/encoder-v1.bin museum/static/visual/encoder-v1.bin
```

| 文件 | SHA-256 |
| --- | --- |
| model.safetensors | `2e3f6937afd4b3704450518a2710168775d6c70ebfb7a0e9aaf06200c6fbe0c4` |
| encoder-v1.bin | `94502b8b941c685ef4c77a903782c578b06635895b6dc440b5777c7ad1fb698f` |

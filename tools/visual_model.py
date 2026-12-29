"""从指定的公开 MobileNetV3 权重生成本机以图搜图的量化特征提取器。只需标准库。"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import struct

REVISION = '5188129022623c1fd7e36401459eda145a81d7e9'
WEIGHT_SHA = '2e3f6937afd4b3704450518a2710168775d6c70ebfb7a0e9aaf06200c6fbe0c4'


def weights(path):
    """仅解析摘要相符的 safetensors 数值，不反序列化可执行对象。"""
    if path.stat().st_size != 6420754:
        raise ValueError('源文件大小错误')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != WEIGHT_SHA:
        raise ValueError('源模型摘要错误')
    start = 8 + struct.unpack_from('<Q', raw)[0]
    header = json.loads(raw[8:start])

    def read(key):
        """一次仅展开一层的浮点参数。"""
        row = header[key]
        offset, end = row['data_offsets']
        if row['dtype'] != 'F32' or end-offset != math.prod(row['shape'])*4:
            raise ValueError('参数格式')
        return struct.unpack_from(f'<{(end-offset)//4}f', raw, start+offset)

    return header, read


def quantize(path):
    """去掉分类头，合并批归一化。保留空间卷积的 16 位精度，其他卷积按通道取 8 位。"""
    header, read = weights(path)
    data = bytearray(b'MMV1')

    def layer(op, key, norm='', stride=1, act=0):
        """写入操作类型、尺寸、步长、激活函数和每个通道的比例、偏置与卷积核。"""
        shape = header[key+'.weight']['shape']
        outputs, channels, height, width = shape
        coeff = read(key+'.weight')
        if height != width or len(coeff) != math.prod(shape):
            raise ValueError('不支持的卷积层')
        count = channels*height*width
        wide = op in (1, 3)
        data.extend(struct.pack('<HHBBBB', channels, outputs, height, stride, op, act+(16 if wide else 0)))
        if norm:
            gamma, beta, mean, var = (read(norm+'.'+name) for name in
                                      ('weight', 'bias', 'running_mean', 'running_var'))
        else:
            beta = read(key+'.bias')
        for i in range(outputs):
            factor = gamma[i]/math.sqrt(var[i]+1e-5) if norm else 1
            offset = beta[i]-mean[i]*factor if norm else beta[i]
            values = [x*factor for x in coeff[i*count:(i+1)*count]]
            scale = max(map(abs, values))/(32767 if wide else 127) or 1
            data.extend(struct.pack('<ff', scale, offset))
            data.extend(struct.pack(f'<{count}'+('h' if wide else 'b'), *(round(value/scale) for value in values)))

    # 代码 1 至 8 的顺序与浏览器编码器中各类操作对应。激活函数 0 线性、1 ReLU、2 Hardswish。
    layer(1, 'conv_stem', 'bn1', 2, 2)
    for stage, blocks in enumerate((1, 2, 3, 2, 3)):
        for block in range(blocks):
            prefix = f'blocks.{stage}.{block}.'
            stride = 2 if not block and stage != 3 else 1
            act = 1 if stage < 2 else 2
            if stage:
                layer(2, prefix+'conv_pw', prefix+'bn1', act=act)
            layer(3, prefix+'conv_dw', prefix+('bn2' if stage else 'bn1'), stride, act)
            if stage != 1:
                layer(4, prefix+'se.conv_reduce', act=1)
                layer(5, prefix+'se.conv_expand')
            final = prefix+('conv_pwl' if stage else 'conv_pw')
            skip = stride == 1 and header[final+'.weight']['shape'][0] == header[prefix+'conv_pw.weight']['shape'][1]
            layer(7 if skip else 6, final, prefix+('bn3' if stage else 'bn2'))
    layer(8, 'blocks.5.0.conv', 'blocks.5.0.bn1', act=2)
    return bytes(data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('weights', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    payload = quantize(args.weights)
    with args.output.open('xb') as stream:
        stream.write(payload)
    print(len(payload), sha256(payload).hexdigest())

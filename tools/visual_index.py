"""逐图生成检索特征。输入是工作站核过的封面与独立参考库，不访问用户文件或网络。"""
import argparse
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from PIL import Image, ImageOps

if __package__:
    from .recall_library import checked_tile, decoded, records, pixels, preview, signature
else:
    from recall_library import checked_tile, decoded, records, pixels, preview, signature

ROOT = Path(__file__).resolve().parents[1]


def samples(library, covers):
    """按来源签名去重。对照项永不进入站内搜索，封面只接受锁定原件或已审核的缓存。"""
    approved = {r['tag']: r for r in records() if not r.get('control')}
    index = json.loads((ROOT/'museum/data/visual-references.json').read_text())
    if [r['tag'] for r in index['references']] != list(approved):
        raise ValueError('参考清单与线上索引不一致')
    for item in index['references']:
        source = approved[item['tag']]
        if any(item[k] != source[k] for k in ('slug', 'sha256', 'image', 'source')):
            raise ValueError('来源元数据变化')
        yield item['vector'], checked_tile(source, library)
    if covers:
        if covers.stat().st_size > 8_000_000:
            raise ValueError('封面清单过大')
        for row in json.loads(covers.read_text()):
            if 'thumb_sha256' in row:
                tile = decoded(row)
                if max(tile.size) > 288 or pixels(tile) != row['thumb_sha256']:
                    raise ValueError('封面缓存失效')
                yield row['vector'], tile
            else:
                image = decoded(row)
                yield signature(image), preview(image)


def encode_tile(proc, tile):
    """将审核后的单张缩略图发给本机编码器，最多读一行固定长度结果。"""
    pic = ImageOps.pad(tile, (160, 160), color='white', method=Image.Resampling.BICUBIC)
    proc.stdin.write(pic.tobytes())
    proc.stdin.flush()
    feature = proc.stdout.readline(386).decode('ascii').strip()
    if not re.fullmatch('[a-zA-Z0-9+/]{384}', feature):
        raise ValueError('离线特征错误')
    return feature


def build(library, covers, output):
    """启动单个本机进程，输出只含特征与签名摘要。任何一张图片失败都不写目标文件。"""
    tool = ROOT/'tools/visual_encode.cjs'
    vectors = {}
    if output.exists() or output.is_symlink():
        raise ValueError('请使用新文件')
    with subprocess.Popen(['node', str(tool)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            for vector, tile in samples(library, covers):
                if len(base64.b64decode(vector, validate=True)) != 432:
                    raise ValueError('封面特征长度')
                key = sha256(vector.encode('ascii')).hexdigest()
                if key in vectors:
                    continue
                if len(vectors) >= 3000:
                    raise ValueError('封面数量过大')
                vectors[key] = encode_tile(proc, tile)
        finally:
            proc.stdin.close()
        if proc.wait():
            raise ValueError('编码器异常退出')
    payload = json.dumps(vectors, sort_keys=True, indent=1)+'\n'
    with output.open('x') as f:
        f.write(payload)
    print(len(vectors), sha256(payload.encode()).hexdigest())


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--covers', type=Path, help='审核后封面清单，含原图路径与原始文件摘要')
    args = parser.parse_args()
    build(args.library, args.covers, args.output)

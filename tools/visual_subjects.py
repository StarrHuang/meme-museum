"""从核准的原始主图重建角色局部特征。离线执行，不接收查询图片。"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

from museum.creator_intake import catalogue
from .recall_library import decoded, pixels, preview, signature
from .visual_index import ROOT, encode_tile

PACK = ROOT/'museum/data/visual-subjects.json'
MAX_BYTES = 256 * 1024


def regions(path):
    """只接受能对上入馆证据的图片。丢弃输入文件中已有的特征，按原图复建。"""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('标注文件过大或路径不正确')
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        raise ValueError('角色数量')
    seen = set()
    result = []
    for row in rows:
        slug = row['slug']
        if slug in seen or slug not in catalogue():
            raise ValueError('未知或重复角色')
        seen.add(slug)
        art = catalogue()[slug]['card']['art']
        if not art or row['sha256'] != art['sha256']:
            raise ValueError('主图与审核记录不一致')
        width, height = art['size']
        views = []
        for region in row['views']:
            box, digest = region['box'], region['thumb_sha256']
            if (not isinstance(box, list) or len(box) != 4 or not all(type(n) is int for n in box)
                    or not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height)
                    or not re.fullmatch('[0-9a-f]{64}', digest)
                    or any(v['box'] == box or v['thumb_sha256'] == digest for v in views)):
                raise ValueError('取样范围或像素摘要不正确')
            views.append(dict(box=box, thumb_sha256=digest))
        if not 1 <= len(views) <= 3:
            raise ValueError('每张图限一至三个区域')
        result.append(dict(slug=slug, sha256=art['sha256'], views=views))
    return result


def build(directory, output, manifest=PACK):
    """用单个本地编码器逐处取样。原件和缩略像素均吻合才允许生成新文件。"""
    if output.exists() or output.is_symlink():
        raise ValueError('请指定新文件')
    rows = regions(manifest)
    cmd = ['node', '--max-old-space-size=128', str(ROOT/'tools/visual_encode.cjs')]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            for row in rows:
                path = directory/(row['sha256'] + '.img')
                for view in row['views']:
                    source = dict(path=path, sha256=row['sha256'], box=view['box'])
                    with decoded(source) as pic, preview(pic) as tile:
                        if pixels(tile) != view['thumb_sha256']:
                            raise ValueError('局部像素变化')
                        view.update(vector=signature(pic), feature=encode_tile(proc, tile))
        finally:
            proc.stdin.close()
        if proc.wait():
            raise ValueError('编码器异常退出')
    raw = (json.dumps(rows, sort_keys=True, indent=1)+'\n').encode('ascii')
    if len(raw) > MAX_BYTES:
        raise ValueError('局部特征库过大')
    with output.open('xb') as dst:
        dst.write(raw)
    print(len(rows), sum(len(row['views']) for row in rows), sha256(raw).hexdigest())


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('originals', type=Path, help='已核准的原件目录，文件名为 SHA256.img')
    parser.add_argument('output', type=Path)
    parser.add_argument('--regions', type=Path, default=PACK, help='原图坐标及缩略像素摘要')
    args = parser.parse_args()
    build(args.originals, args.output, args.regions)

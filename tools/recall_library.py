"""从已核准的外部原件复建中文角色参考库。只保留本机无元数据缩略图与公开检索签名。"""
import argparse
import base64
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import requests
from PIL import Image, ImageOps

MANIFEST = Path(__file__).with_name('recall-references.json')
LIMIT = 8_000_000
MAX_PIXELS = 18_000_000
THUMB = 288
HOSTS = frozenset((
    'capybara.cn', 'cdn.kyodonewsprwire.jp', 'naiwahub.com', 'pic.kts.g.mi.com',
    'static.milkyfrog.com', 'trends-world.com', 'works.cohub.live', 'www.nailoong.com',
    *(f'i{n}.letvimg.com' for n in range(4)), *(f'wx{n}.sinaimg.cn' for n in range(1, 5)),
))


def records():
    """网络地址只来自仓库清单。限制出处、编号、摘要、角色和取样范围。"""
    rows = json.loads(MANIFEST.read_text(encoding='utf8'))
    if not isinstance(rows, list) or not 1 <= len(rows) <= 36:
        raise ValueError('参考库规模')
    for field in ('tag', 'sha256', 'image'):
        if len(set(r[field] for r in rows)) != len(rows):
            raise ValueError('重复参考')
    for i, row in enumerate(rows, 1):
        asset = urlsplit(row['image'])
        if (asset.scheme != 'https' or asset.netloc not in HOSTS or asset.query or asset.fragment
                or not row['source'].startswith('https://') or row['tag'] != 'R'+str(i)
                or not re.fullmatch(r'[a-z0-9-]{2,60}', row['slug'])
                or not re.fullmatch(r'[\w .·-]{1,48}', row['name'])
                or not all(re.fullmatch(r'[0-9a-f]{64}', row[k]) for k in ('sha256', 'thumb_sha256'))
                or type(row.get('control', False)) is not bool
                or not row['credit'] or not row['variant']):
            raise ValueError(f'参考清单第 {i} 项')
    return rows


def original(row):
    """按条读取来源并核对原始字节。拒绝重定向、内容漂移和过大的文件。"""
    # 两件已有署名的馆藏文件跟随开源代码分发，自行部署时不需要连接原部署站。
    local = {
        'https://trends-world.com/memes/static/frog/milk-egg.webp': 'frog/milk-egg.webp',
        'https://trends-world.com/memes/static/gba/dongguan-duo.webp': 'gba/dongguan-duo.webp',
    }.get(row['image'])
    if local:
        src = MANIFEST.parents[1]/'museum/static'/local
        if src.is_symlink() or src.stat().st_size > LIMIT:
            raise ValueError('馆藏原图异常')
        raw = src.read_bytes()
        if sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('馆藏原图摘要变化')
        return raw
    with requests.get(row['image'], stream=True, allow_redirects=False, timeout=(5, 15)) as res:
        if res.status_code != 200 or not res.headers.get('Content-Type', '').startswith('image/'):
            raise ValueError('来源不可用')
        raw = bytearray()
        for chunk in res.iter_content(65536):
            if len(raw) + len(chunk) > LIMIT:
                raise ValueError('图片过大')
            raw.extend(chunk)
        if sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('原图摘要变化')
    return raw


def decoded(entry):
    """在解码前限制文件和像素，校正方向后按已审核的原图坐标取样。"""
    raw = entry.get('raw')
    if raw is None:
        path = Path(entry['path'])
        if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
            raise ValueError('源文件大小或路径')
        raw = path.read_bytes()
    if len(raw) > LIMIT or sha256(raw).hexdigest() != entry['sha256']:
        raise ValueError('源图变化')
    with Image.open(BytesIO(raw), formats=['PNG', 'JPEG', 'WEBP', 'GIF']) as im:
        if im.width*im.height > MAX_PIXELS:
            raise ValueError('尺寸过大')
        ImageOps.exif_transpose(im, in_place=True)
        if 'box' in entry:
            box = entry['box']
            if (not isinstance(box, list) or len(box) != 4 or not all(type(t) is int for t in box)
                    or not (0 <= box[0] < box[2] <= im.width and 0 <= box[1] < box[3] <= im.height)):
                raise ValueError('取样坐标')
            im = im.crop(box)
        if im.mode == 'RGB' and 'transparency' not in im.info:
            return im.copy()
        rgba = im.convert('RGBA')
        pic = Image.new('RGB', rgba.size, 'white')
        pic.paste(rgba, mask=rgba.getchannel('A'))
        return pic


def preview(pic):
    """统一白底并剥离元数据，限制图库常驻的单张尺寸。"""
    tile = ImageOps.contain(pic, (THUMB, THUMB), method=Image.Resampling.LANCZOS) if max(pic.size) > THUMB else pic.copy()
    tile.info.clear()
    return tile


def pixels(pic):
    """将尺寸和像素一并纳入核验，独立于容器及 PNG 编码器。"""
    return sha256(f'{pic.width}x{pic.height}:'.encode() + pic.tobytes()).hexdigest()


def checked_tile(row, library=None):
    """离线复用时核验小图，在线运行时只读取已锁定原件。"""
    if library is None:
        tile = preview(decoded(dict(row, raw=original(row))))
        if pixels(tile) != row['thumb_sha256']:
            raise ValueError('参考像素变化')
        return tile
    path = Path(library)/(row['tag']+'.png')
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 320000:
        raise ValueError('缺少已核准的离线参考')
    with Image.open(path, formats=['PNG']) as im:
        if im.mode != 'RGB' or max(im.size) > THUMB or pixels(im) != row['thumb_sha256']:
            raise ValueError('离线库像素变化')
        return im.copy()


def signature(pic):
    """保持与线上以图搜图使用的白底 RGB 网格完全一致。"""
    return base64.b64encode(pic.resize((12, 12), Image.Resampling.BOX).tobytes()).decode()


def build(library, index):
    """逐张核验原图及对照小图。任一条失败时不发布新索引，凭已有正确缩略图可离线工作。"""
    rows = records()
    library = Path(library)
    index = Path(index)
    if index.exists() or index.is_symlink() or library.exists() or library.is_symlink():
        raise ValueError('请使用新的输出路径')
    library.mkdir(mode=0o700, parents=True)
    public, failures = [], []
    for row in rows:
        try:
            pic = decoded(dict(row, raw=original(row)))
            tile = preview(pic)
            if pixels(tile) != row['thumb_sha256']:
                raise ValueError('缩略图与核准版本不符')
            if not row.get('control'):
                item = {k: row[k] for k in ('tag', 'slug', 'source', 'image', 'sha256')}
                item['vector'] = signature(pic)
                public.append(item)
            tile.save(library/(row['tag']+'.png'))
            pic.close()
            print(row['tag'], 'verified', flush=True)
        except (ValueError, OSError, Image.DecompressionBombError, requests.RequestException) as exc:
            failures.append(row['tag'])
            print(row['tag'], str(exc) if type(exc) is ValueError else type(exc).__name__, flush=True)
    if failures:
        raise ValueError('未生成索引，待核对 '+','.join(failures))
    data = dict(revision=2, manifest_sha256=sha256(MANIFEST.read_bytes()).hexdigest(), references=public)
    with index.open('x', encoding='utf8') as f:
        f.write(json.dumps(data, indent=2, ensure_ascii=False)+'\n')
    print('verified', len(rows), 'public', len(public), 'index', sha256(index.read_bytes()).hexdigest())


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path, help='私有缩略图库新目录')
    parser.add_argument('index', type=Path, help='待审公开索引的新文件')
    args = parser.parse_args()
    build(args.library, args.index)

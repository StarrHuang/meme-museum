"""从已审核的历史画面检索本期同形线索。单进程逐图编码，不把名字、账号或排名交给比较器。"""
import argparse
from array import array
import base64
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess

from tools.post_media import post_jobs, reusable, stem
from tools.recall_library import decoded, preview
from tools.social_receipts import receipt
from tools.social_run import run
from tools.social_scan import post_code
from tools.visual_index import encode_tile


def _digest(s):
    """约束摘要格式，避免清单影响文件路径。"""
    if not isinstance(s, str) or not re.fullmatch('[0-9a-f]{64}', s):
        raise ValueError('image_digest')
    return s


def _reviewed(item):
    """不默认接受任何未通过人工或编辑初筛的素材。"""
    if (item.get('review') != 'virtual_only' or item.get('allowed') is not True
            or any(item.get(k) for k in ('real_person', 'sensitive', 'promo', 'product', 'no_ai'))):
        raise ValueError('review_required')


def _images(row, root, supplement):
    """只信任本轮核过的回执，补取图集逐张核对同一帖子，不借引用、头像或作者名补图。"""
    known = {}
    for digest, name in zip(row['hashes'], row['files'], strict=True):
        src = root / name
        if (src.parent.parent != root or src.parent.is_symlink()
                or src.parent.name not in {'frames','retry','cards','cards2','motion','motion2','native'}):
            raise ValueError('frame_path')
        known[_digest(digest)] = src
    if supplement is not None and row['platform'] == 'x' and row['visual'] == 'photo':
        if supplement.is_symlink():
            raise ValueError('supplement_path')
        job = post_jobs([row])[0]
        key = stem(job)
        path = supplement / (key+'.json')
        data = receipt(supplement, key)
        if data and (data.get('paid_label') or data.get('error') in
                     {'private_post', 'region_restricted', 'verification_required', 'login_required', 'not_public'}):
            raise ValueError('supplement_restricted')
        if data.get('status') == 'sampled':
            if (data.get('kind') != 'IMG' or data.get('paid_label') is not False or not reusable(path, job)):
                raise ValueError('gallery_conflict')
            for f in data['frames']:
                known.setdefault(_digest(f['sha256']), supplement / f['file'])
    return known


def prepare(replay, review, root, reference_dir, supplement=None):
    """把逐帧放行的图片映射为本地文件。拒绝旧周错配、重复选择和同一原帖进入对照。"""
    if (review.get('end') != replay['end'] or root.is_symlink() or reference_dir.is_symlink()
            or not 1 <= len(review['references']) <= 32 or not 1 <= len(review['scenes']) <= 5000):
        raise ValueError('review_scope')
    lookup = {r['tag']: r for r in replay['posts']}
    groups, scenes, origins, digests = {}, {}, set(), set()
    for ref in review['references']:
        _reviewed(ref)
        watch, post, digest = ref['watch'], ref['post'], _digest(ref['sha256'])
        anchors = replay['followups'].get(watch, {}).get('anchors', [])
        found = next((a for a in anchors if a['url'] == post), None)
        if (not found or digest in digests
                or (found.get('hashes') and digest not in found['hashes'])):
            raise ValueError('unknown_reference')
        groups.setdefault(watch, []).append((digest, reference_dir/(digest+'.img')))
        origins.add(post)
        digests.add(digest)
    for selected in review['scenes']:
        _reviewed(selected)
        tag = selected['tag']
        row = lookup.get(tag)
        if (not row or tag in scenes or row['promo'] or not row['hashes']
                or row['visual'] not in ('motion','photo','body_photo')
                or row['canonical'] != selected.get('post') or row['canonical'] in origins):
            raise ValueError('unverified_scene')
        # 改名后同帖号仍然是同一条，不能充当跨帖检索命中。
        for url in origins:
            try:
                prior = post_code(row['platform'], url)
            except ValueError:
                continue
            if prior == post_code(row['platform'], row['canonical']):
                raise ValueError('same_post')
        chosen = selected['hashes']
        if (not isinstance(chosen, list) or not 1 <= len(chosen) <= 18
                or len(set(chosen)) != len(chosen) or digests.intersection(row['hashes'])
                or digests.intersection(chosen)):
            raise ValueError('reused_or_empty')
        allowed = _images(row, root, supplement)
        if (not set(chosen) <= allowed.keys() or not set(chosen).intersection(row['hashes'])
                or chosen != [k for k in allowed if k in chosen]):
            raise ValueError('unbound_or_reordered')
        scenes[tag] = [(digest,allowed[digest]) for digest in chosen]
    return groups, scenes


@contextmanager
def encoder():
    """每次只启动一个受限的本地编码进程。图像和向量不会发送给外部服务。"""
    tool = Path(__file__).with_name('visual_encode.cjs')
    with subprocess.Popen(['node','--max-old-space-size=128',str(tool)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            yield proc
        finally:
            proc.stdin.close()
        if proc.wait():
            raise ValueError('encoder_exit')


def describe(proc, entry):
    """保留整图与按阅读顺序排列的四格，适配二乘二漫画。整图压到 288 像素再分格。"""
    digest, path = entry
    with decoded(dict(path=path, sha256=digest)) as full:
        image = preview(full)
    vectors = []
    with image:
        w, h = image.size
        if min(w,h) < 64:
            raise ValueError('tiny_picture')
        boxes = [(0,0,w,h)] + [(i*w//2,j*h//2,(i+1)*w//2,(j+1)*h//2)
                               for j in range(2) for i in range(2)]
        for box in boxes:
            with image.crop(box) as pic:
                data = array('b',base64.b64decode(encode_tile(proc,pic), validate=True))
            norm = math.hypot(*data)
            if norm == 0:
                raise ValueError('empty_feature')
            vectors.append(array('f',(a/norm for a in data)))
    return tuple(vectors)


def compare(a, b):
    """输入只有视觉向量。返回整图余弦和保留四格布局的加权相似度。"""
    whole, *panels = [math.fsum(x*y for x,y in zip(left,right,strict=True))
                      for left,right in zip(a,b,strict=True)]
    if len(panels) != 4:
        raise ValueError('wrong_panels')
    return round(whole,6), round(.65*whole + .35*sum(panels)/4,6)


def rank(groups, scenes):
    """按原帖聚合最高分，保留单图基准，给复核者返回命中的两张图摘要。相似度不是身份概率。"""
    results = {name:{k:[] for k in ('first','all','panels')} for name in groups}
    with encoder() as proc:
        refs = {k:[(r[0],describe(proc,r)) for r in src] for k,src in groups.items()}
        for tag, images in scenes.items():
            best = {k:{} for k in refs}
            for i, image in enumerate(images):
                feats = describe(proc,image)
                for k,prior in refs.items():
                    for digest,reference in prior:
                        whole,panels = compare(reference,feats)
                        methods = {'all':whole, 'panels':panels}
                        if i == 0:
                            methods['first'] = whole
                        for mode,score in methods.items():
                            if mode not in best[k] or score > best[k][mode]['score']:
                                best[k][mode] = dict(tag=tag,score=score,image=image[0],reference=digest)
            for k, methods in best.items():
                for method,match in methods.items():
                    results[k][method].append(match)
    for group in results.values():
        for ranking in group.values():
            ranking.sort(key=lambda x:(-x['score'], x['image']))
            for i,row in enumerate(ranking):
                row['position'] = ranking[i-1]['position'] if i and row['score']==ranking[i-1]['score'] else i+1
    return dict(review_only=True,encoder='mobilenet-v3-local-1',posts=len(scenes),
                pictures=sum(map(len,scenes.values())),results=results)


def main():
    """复算输入，按审核清单执行离线检索。不会改动公开档案、排名或已保存的结果。"""
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('references', type=Path)
    parser.add_argument('review', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--gallery', type=Path)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    if (args.output.exists() or args.output.is_symlink() or args.review.is_symlink()
            or args.review.stat().st_size > 12_000_000):
        parser.error('请核验清单并指定新的输出路径')
    raw = args.review.read_bytes()
    replay = run(args.root, args.end)
    groups, scenes = prepare(replay,json.loads(raw),args.root,args.references,args.gallery)
    result = rank(groups,scenes)
    result.update(end=str(args.end),review_sha256=sha256(raw).hexdigest())
    with args.output.open('x') as file:
        json.dump(result,file,ensure_ascii=False)
    print(result['posts'],result['pictures'],result['review_sha256'])


if __name__ == '__main__':
    main()

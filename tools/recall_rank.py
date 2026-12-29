"""在审核工作站生成待核角色候选。全程本地，不把近邻当成模型首答或角色身份。"""
import argparse
from array import array
import base64
import json
import math
import os
from pathlib import Path
import subprocess

if __package__:
    from .recall_batch import checked_samples, pinned_references
    from .visual_index import encode_tile
    from .visual_clusters import _vector
else:
    from recall_batch import checked_samples, pinned_references
    from visual_index import encode_tile
    from visual_clusters import _vector


def neighbors(features, query, count=3):
    """每个角色只选最接近的一种姿态，包括易混的对照角色。分数为余弦相似度。"""
    choices = {}
    for role, vector in features:
        score = round(sum(a*b for a, b in zip(vector, query, strict=True)), 5)
        if role['slug'] not in choices or score > choices[role['slug']]['cosine']:
            choices[role['slug']] = dict(slug=role['slug'], name=role['name'], ref=role['tag'],
                                         control=role.get('control', False), cosine=score)
    return sorted(choices.values(), key=lambda c: (-c['cosine'], c['slug']))[:count]


def rank(queries, library, vision_bin=None):
    """每次只读一张图。默认使用站内编码器，可选已在本机编译的 macOS Vision。"""
    refs = pinned_references()
    if vision_bin and any('box' in row for row in queries):
        raise ValueError('使用 Vision 前请先输出已审核的独立裁剪图并更新摘要')
    tool = Path(__file__).with_name('visual_encode.cjs')
    command = [str(vision_bin.resolve())] if vision_bin else ['node', str(tool)]
    by_tag = {row['tag']: row for row in refs+queries}
    known, results = [], []
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            for tag, pic in checked_samples(refs, queries, True, library):
                if vision_bin:
                    src = library/(tag+'.png') if tag.startswith('R') else Path(by_tag[tag]['path'])
                    desc = _vector(proc, src)
                else:
                    raw = array('b', base64.b64decode(encode_tile(proc, pic), validate=True))
                    norm = math.hypot(*raw)
                    if not norm:
                        raise ValueError('空白特征')
                    desc = array('f', (x/norm for x in raw))
                if tag.startswith('R'):
                    known.append((by_tag[tag], desc))
                else:
                    results.append(dict(tag=tag, candidates=neighbors(known, desc)))
        finally:
            proc.stdin.close()
        if proc.wait():
            raise ValueError('本机特征处理失败')
    return dict(encoder='vision-revision-2' if vision_bin else 'mobilenet-v3-local-1',
                status='review_only', results=results)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('library', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--vision-bin', type=Path, help='可选，仅使用自行编译的 tools/visual_features.m')
    args = parser.parse_args()
    rows = rank(json.loads(args.manifest.read_text())['queries'], args.library, args.vision_bin)
    with args.output.open('x', encoding='utf8') as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

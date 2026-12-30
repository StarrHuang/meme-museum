"""将已签收的原图写入新的本地检索特征候选文件。逐图解码，不上传图片或变更旧特征。"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from museum.similarity import signature, _FEATURE_INDEX_SHA256
from museum.social_edition import catalogue
from tools.recall_library import decoded, preview, signature as signature_for_tile
from tools.visual_index import ROOT, encode_tile


def extend(output, cache):
    """只读取摘要与清单一致的已签收主图。用一个常驻的受限编码进程顺序输出特征。"""
    if output.exists() or output.is_symlink():
        raise ValueError('请指定新的结果路径')
    raw = (ROOT/'museum/data/visual-features.json').read_bytes()
    if sha256(raw).hexdigest() != _FEATURE_INDEX_SHA256:
        raise ValueError('现有特征表不匹配')
    features = json.loads(raw)
    before = len(features)
    tool = ROOT/'tools/visual_encode.cjs'
    with subprocess.Popen(['node','--max-old-space-size=128',str(tool)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            for slug, rec in catalogue().items():
                art = rec['card']['art']
                path = cache/(art['sha256']+'.img')
                if path.is_symlink() or path.stat().st_size != art['bytes']:
                    raise ValueError('art_size:'+slug)
                raw = path.read_bytes()
                image = decoded(dict(raw=raw,sha256=art['sha256']))
                try:
                    vector = signature_for_tile(image)
                    if signature(raw) != vector or list(image.size) != art['size']:
                        raise ValueError('signature:'+slug)
                    key = sha256(vector.encode('ascii')).hexdigest()
                    candidate = encode_tile(proc,preview(image))
                    if features.setdefault(key, candidate) != candidate:
                        raise ValueError('feature_conflict:'+slug)
                finally:
                    image.close()
                    del raw
        finally:
            proc.stdin.close()
        if proc.wait():
            raise ValueError('encoder')
    content = (json.dumps(features,sort_keys=True,indent=1)+'\n').encode()
    with output.open('xb') as result:
        result.write(content)
    return dict(before=before,added=len(features)-before,after=len(features),sha256=sha256(content).hexdigest())


def main():
    """输入使用按 SHA-256 命名的只读目录，输出需经复核才进入发行。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(json.dumps(extend(args.output,args.cache)))


if __name__ == '__main__':
    main()

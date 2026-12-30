"""把全量原帖的结构化审核结果分成视觉追溯、仅核来源、已有身份和搁置四类。"""
import argparse
from pathlib import Path

from tools.animation_community import write_once
from tools.visual_clusters import _post_key, author_key, read_manifest


def disposition(row):
    """只接受明确的机器字段。备注、作者昵称、点赞和上次是否问过模型都不参与分流。"""
    if row.get('safe') is not True or any(row.get(k) is not False for k in
                                           ('product', 'promotion', 'real_person')):
        return 'hold', 'safety'
    if row.get('bound') is not True:
        return 'hold', 'unbound'
    if row.get('identity') == 'known':
        return 'known', 'previously_identified'
    if row.get('identity') != 'open':
        return 'hold', 'identity_not_reviewed'
    if not author_key(row):
        return 'hold', 'no_author'
    if row.get('access') == 'links_only':
        return 'links_only', 'author_evidence_only'
    if row.get('access') != 'visual' or not row.get('frames'):
        return 'hold', 'no_cleared_frame'
    return 'visual', 'needs_comparison'


def route(rows):
    """按原帖一次分流。重复 URL 的审核状态可能冲突，整批停止并保留原清单。"""
    seen, decisions = set(), []
    for row in rows:
        key = _post_key(row['url'])
        if key in seen:
            raise ValueError('duplicate_post')
        seen.add(key)
        lane, reason = disposition(row)
        decisions.append(dict(id=row['id'], url=row['url'], lane=lane, reason=reason))
    return decisions


def prepare(manifest, dest):
    """每批最多 25 个匿名编号，兼容作者追溯和视觉聚类。限制作品的输出只有原帖链接。"""
    decisions = route(read_manifest(manifest))
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_once(dest / 'decisions.json', decisions)
    write_once(dest / 'links-only.json', [d for d in decisions if d['lane'] == 'links_only'])
    seeds = [d['id'] for d in decisions if d['lane'] == 'visual']
    for start in range(0, len(seeds), 25):
        write_once(dest / f'seeds-{start//25+1:03}.json', seeds[start:start+25])
    return decisions


def main():
    """读取冻结的私有清单，写入新目录，不采集图片、不请求网络、不计榜。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    decisions = prepare(args.manifest, args.output)
    for lane in ('visual', 'links_only', 'known', 'hold'):
        print(lane, sum(d['lane'] == lane for d in decisions))


if __name__ == '__main__':
    main()

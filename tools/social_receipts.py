"""把原帖、图卡和媒体回执逐条校验后汇入同一台账。缺赞、文字帖、封面及受限访问分别保留。"""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re

from museum.open_discovery import PROMO
from tools.community_cards import verify_picture
from tools.community_motion import valid_motion
from tools.post_media import post_jobs, reusable, stem
from tools.social_scan import freeze, positions, post_code, CODE
from tools.thread_photos import valid_photo
from tools.video_frames import TERMINAL

# Meta 的独立复采有时要等到主帖播放器出现。第一轮误选回复不能贡献任何帧。
META_RETRY = frozenset(('wrong_player', 'clock_reset', 'no_distinct_motion', 'no_video', 'timeout'))
TRANSIENT = frozenset(('SSLError', 'ConnectionError', 'ReadTimeout'))


def stopped(card):
    """遇到访问限制、跳转或作者不符立即停止，无论随后是否有本地残留的媒体。"""
    error = card.get('error', '')
    return error in TERMINAL or error.startswith('http_') or error in {'wrong_author', 'post_date_conflict'}


def receipt(folder, key):
    """读取按编号存档的单条结果，缺失时不编造状态或用零替代。"""
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', key):
        raise ValueError('key')
    file = folder/(key+'.json')
    if not file.exists():
        return {}
    if file.is_symlink() or file.stat().st_size > 256_000:
        raise ValueError('receipt_path')
    return json.loads(file.read_text(encoding='utf-8'))


def _card_picture(card, folder):
    """校验分享图像字节。传入卡片无图时不从其他原帖借图。"""
    digest = card.get('sha256', '')
    if not re.fullmatch('[a-f0-9]{64}', digest) or card.get('error'):
        return None
    image = folder/(digest+'.img')
    if image.is_symlink() or not image.is_file() or image.stat().st_size > 3_000_000:
        return None
    try:
        verified = verify_picture(image.read_bytes())
    except (OSError, ValueError):
        return None
    if verified['sha256'] == digest and list(verified['size']) == card['size']:
        return image
    return None


def _meta(item, root):
    """先查实际多帧，再判定已绑定静图。文字帖的头像和短视频封面都不顶替有效画面。"""
    folder, tag = root/'cards', item['tag']
    card = receipt(folder, tag)
    if card.get('error') in TRANSIENT and receipt(root/'cards2',tag):
        folder, card = root/'cards2', receipt(root/'cards2',tag)
    if card.get('url') != item['url']:
        raise ValueError('different_card:'+tag)
    if stopped(card):
        return 'missing', card['error'], []
    if card.get('canonical'):
        if post_code(item['platform'], card['canonical']) != post_code(item['platform'], item['url']):
            raise ValueError('card_key:'+tag)
        old = item['url'].rstrip('/').split('/')
        new = card['canonical'].rstrip('/').split('/')
        if len(old) == 6 and (len(new) != 6 or old[3].casefold() != new[3].casefold()):
            raise ValueError('card_author:'+tag)
        item['canonical'] = card['canonical']
        item['promo'] |= bool(card.get('promo')) or bool(PROMO.search(card.get('caption','')))
        if item['platform'] == 'instagram' and card.get('date'):
            item['likes'] = card['likes']
            item['observed'] = card['observed']
    if item.get('kind') == 'text':
        return 'text', 'text_only', []
    if card.get('preview'):
        for attempt in ('motion','motion2'):
            folder2 = root/attempt
            rec = receipt(folder2, tag)
            if not rec:
                continue
            if valid_motion(rec, card, folder2):
                return 'motion', '', [folder2/f['file'] for f in rec['frames']]
            item['attempts'].append(rec.get('error', 'invalid_motion'))
            if rec.get('error') not in META_RETRY:
                break
    if not any(e in TERMINAL for e in item['attempts']):
        native = receipt(root/'native', tag)
        if native and valid_photo(item, native, root/'native'):
            return 'body_photo', '', [root/'native'/(native['sha256']+'.png')]
        if native:
            item['attempts'].append(native.get('error','invalid_photo'))
    photo = _card_picture(card, folder)
    if photo:
        if card.get('preview') or item.get('kind') in ('Reel','video'):
            return 'preview', (item['attempts'] or ['preview_only'])[-1], []
        return 'photo', '', [photo]
    return 'missing', card.get('error') or 'no_bound_photo', []


def _video(item, root):
    """X 控件与 TikTok 原帖校验分离。点赞取首次绑定成功的记录，访问受限即停止。"""
    if item['platform']=='tiktok' and item['kind']=='photo':
        return 'missing', 'photo_unverified', []
    job = post_jobs([item])[0]
    key = stem(job)
    best = None
    for attempt in ('frames','retry'):
        folder = root/attempt
        rec = receipt(folder, key)
        if not rec:
            continue
        if any(rec.get(k) != job[k] for k in ('post', 'platform', 'video', 'ids')):
            raise ValueError('different_post:'+item['tag'])
        item['promo'] |= bool(rec.get('paid_label'))
        item['attempts'].append(rec.get('error', 'sampled'))
        if rec.get('error') in TERMINAL or any(t.get('result') in TERMINAL for t in rec.get('attempts', [])):
            break
        if (item['platform']=='tiktok' and item.get('likes') is None and rec.get('bound') is True
                and rec['route']=='tt_post' and rec.get('likes') is not None):
            item['likes'] = rec['likes']
            item['observed'] = rec['observed_at']
        if reusable(folder/(key+'.json'), job):
            mode = 'motion' if rec['kind']=='VIDEO' else 'photo'
            if best is None:
                best = (mode, '', [])
            if best[0] != mode:
                raise ValueError('media_conflict:'+item['tag'])
            # 复采可能在不同秒数展示了新角色。只合并已绑定帧，不增加帖数或改写首次赞数。
            existing = {path.name for path in best[2]}
            best[2].extend(folder/f['file'] for f in rec['frames'] if f['file'] not in existing)
    if best:
        return best
    return 'missing', (item['attempts'] or ['missing_receipt'])[-1], []


def audit(source, root):
    """不以是否已入馆选择样本。索引只保留小型回执和文件名，读取每张图片后即释放。"""
    measured = []
    for raw in source['posts']:
        item = dict(raw, canonical=raw['url'], attempts=[])
        if raw['platform'] in ('x','threads'):
            item['observed'] = next(r['captured'] for r in source['routes'] if r['key']==item['source'])
        status, reason, paths = (_meta if raw['platform'] in ('instagram','threads') else _video)(item,root)
        hashes = [sha256(f.read_bytes()).hexdigest() for f in paths]
        measured.append(dict(item, visual=status, reason=reason, hashes=hashes,
                             files=[str(f.relative_to(root)) for f in paths]))
    ordered = positions(measured)
    for item in measured:
        result = ordered[item['tag']]
        item.update(rank=result['position'], total=result['size'], value=result['likes'])
    return measured


def statistics(measured):
    """以所有在窗独立原帖为分母，文字帖也列入。场景重叠以每帖最多一个合格回执计数。"""
    output = {}
    for platform in CODE:
        rows = [r for r in measured if r['platform']==platform]
        counts = Counter(r['visual'] for r in rows)
        output[platform] = dict(sample=len(rows), ranked=sum(r.get('value') is not None for r in rows),
                                popular=sum((r.get('value') or 0)>=1000 for r in rows),
                                valid=sum(counts[i] for i in ('motion','photo','body_photo')),
                                status=dict(counts))
    return output


def main():
    """沿用只增不改的来源文件进行离线复算，结果不触发发布。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    source = freeze(args.directory, args.end)
    measured = audit(source, args.directory)
    report = dict(source, posts=measured, statistics=statistics(measured))
    with args.output.open('x',encoding='utf-8') as file:
        json.dump(report, file, ensure_ascii=False)
    print(json.dumps(report['statistics']))


if __name__=='__main__':
    main()

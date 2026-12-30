"""按周采集非定向动画线索。锁定目录后才读作品，只导出私有待审记录。"""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import time

import requests
from io import BytesIO
from PIL import Image

from museum import animation_feeds as sky
from museum import animation_sources as animation


def write_once(dest, obj):
    """写入单次采样的证据，已有摘要禁止覆盖。"""
    content = json.dumps(obj, ensure_ascii=False, indent=2).encode()
    with dest.open('xb') as out:
        out.write(content)
    dest.chmod(0o600)
    return hashlib.sha256(content).hexdigest()


def observe(frozen, prior, *, fetch=animation.document, delay=16, save=None):
    """恢复中断批次时按原始顺序补缺。旧读数与失败均保留，遇到访问限制后暂停。"""
    day = date.fromisoformat(frozen['end'])
    result, waiting = [], False
    for i, record in enumerate(frozen['rows'], 1):
        code, link = f'C{i:03}', record['url']
        old = prior.get(code)
        if old and old['url'] != link:
            raise ValueError('snapshot_changed')
        if not link.startswith(animation.YT+'/'):
            result.append(dict(id=code, url=link, status='discussion_only'))
            continue
        if old and not old.get('error'):
            result.append(old)
            continue
        if waiting:
            result.append(old or dict(id=code, url=link, error='deferred', status='deferred'))
            continue
        try:
            row = dict(animation.inspect_post(record, day, fetch), id=code)
        except (ValueError, requests.RequestException, KeyError, TypeError, AttributeError) as exc:
            error = sky._error(exc)
            row = dict(id=code, url=link, status=error, error=error, seen=datetime.now(timezone.utc).isoformat())
            waiting = error in ('http_302', 'http_303', 'http_403', 'http_429', 'http_503')
        if old:
            row['prior_failure'] = old.get('error')
        if save:
            save(row)
        result.append(row)
        if not waiting:
            time.sleep(delay)
    return result


def approved_preview(row, sky_read=sky.preview_bytes, cover_read=None):
    """只访问同一作品明确给出的公开预览。封面不能当成额外的传播帖子。"""
    if row['status'] == 'visual_review':
        blob = sky_read(row)
        link = row['preview']
    elif (row['status'] in ('review_week', 'review_archive_separate')
          and row.get('still_on_page') is True and row.get('disclosure') is False
          and row.get('url') == animation.watch(row.get('code'))):
        if cover_read is None:
            from museum.reference_leads import _bounded_get
            cover_read = _bounded_get
        link = animation.still(row['code'])
        blob, mime = cover_read(link, 1800000)
        if mime != 'image/jpeg':
            raise ValueError('image_type')
    else:
        raise ValueError('preview_unbound')
    if not blob or len(blob) > 2500000:
        raise ValueError('preview_size')
    with Image.open(BytesIO(blob)) as im:
        if (im.format not in ('JPEG', 'PNG', 'WEBP') or im.width * im.height > 4000000
                or min(im.size) < 100 or getattr(im, 'is_animated', False)):
            raise ValueError('preview_malformed')
        if row['status'] != 'visual_review' and (im.size != (480, 360) or im.format != 'JPEG'):
            raise ValueError('wrong_still')
        im.verify()
    return blob, link


def save_previews(directory, youtube, bsky, *, limit=75):
    """串行写入按原帖绑定的匿名图像线索，未过人像与广告审核前不能直接纳入聚类。"""
    ready = []
    for prefix, rows in (('C', youtube), ('B', bsky['rows'])):
        for i, row in enumerate(rows, 1):
            if row['status'] in ('review_week','visual_review','review_archive_separate'):
                ready.append((row['status'] == 'review_archive_separate', prefix+f'{i:03}', row))
    result = []
    for archive, code, row in sorted(ready, key=lambda r: (r[0], -r[2]['likes'], r[1])):
        item = dict(id=code, url=row['url'], archive=archive, status='over_budget')
        if len(result) < limit:
            try:
                blob, src = approved_preview(row)
                filename = code+'.img'
                with (directory/filename).open('xb') as out:
                    out.write(blob)
                item.update(status='pending_screen', file=filename, source=src, sha256=hashlib.sha256(blob).hexdigest())
                del blob
            except (requests.RequestException, OSError, ValueError, Image.DecompressionBombError) as exc:
                item.update(status=sky._error(exc))
            time.sleep(.6)
        result.append(item)
    write_once(directory/'previews.json', result)


def load_locked(file):
    """限制回放材料体积，禁止跟随软链。"""
    if file.is_symlink() or not file.is_file() or file.stat().st_size > 16000000:
        raise ValueError('snapshot_file')
    return json.loads(file.read_bytes())


def run(directory, day, *, per_feed=12, pages=5, previous=None, previews=0, native=None):
    """按日期和入口冻结两个目录，生成可逐项核对的原帖与讨论线索。"""
    directory.mkdir(parents=True, mode=0o700, exist_ok=False)
    if previous:
        data = load_locked(previous/'snapshot.json')
        if data['end'] != day.isoformat() or len(data['rows']) > 1360:
            raise ValueError('snapshot_date')
        saved = load_locked(previous/'observations.json')
        prior = {r['id']:r for r in saved}
        if len(prior) != len(data['rows']) or len(prior) != len(saved):
            raise ValueError('snapshot_length')
        feeds, bsky = load_locked(previous/'feeds.json'), load_locked(previous/'sky.json')
        if bsky['end'] != data['end']:
            raise ValueError('snapshot_date')
    else:
        prior = {}
        feeds = sky.find_feeds()
        data = animation.snapshot(day, per_feed=per_feed)
    write_once(directory/'feeds.json', feeds)
    fingerprint = write_once(directory/'snapshot.json', data)
    print('snapshot', fingerprint, len(data['rows']), flush=True)
    if not previous:
        bsky = sky.collect(day, feeds['feeds'], pages=pages)
        write_once(directory/'sky-first.json', bsky)
        try:
            bsky = sky.recheck(bsky)
        except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError) as exc:
            write_once(directory/'sky-recheck.json', {'error': sky._error(exc)})
    write_once(directory/'sky.json', bsky)
    if native:
        write_once(directory/'native.json', animation.native_board(load_locked(native)))
    elif previous and (previous/'native.json').exists():
        write_once(directory/'native.json', load_locked(previous/'native.json'))
    rows = observe(data, prior, save=lambda row: write_once(directory/(row['id']+'.json'), row))
    write_once(directory/'observations.json', rows)
    write_once(directory/'sample-ranks.json', {
        'youtube': animation.ranks(rows),
        'bluesky': animation.ranks([dict(r, week=True) for r in bsky['rows']]),
    })
    if previews:
        save_previews(directory, rows, bsky, limit=previews)


def main():
    """只接收周末日期和输出目录，命令行不接受角色、账号或人工名次。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--per-feed', type=int, choices=range(1, 41), default=12)
    parser.add_argument('--pages', type=int, choices=range(1, 11), default=5)
    parser.add_argument('--previous', type=Path, help='只补查同一冻结目录读数缺失的作品')
    parser.add_argument('--native', type=Path, help='Newgrounds 完整周选的有序原帖清单')
    parser.add_argument('--previews', type=int, default=0, metavar='N', help='最多串行核取 N 张公开预览')
    args = parser.parse_args()
    if not 0 <= args.previews <= 300:
        parser.error('预览上限必须在 0 到 300 之间')
    run(args.directory, args.end, per_feed=args.per_feed, pages=args.pages, previous=args.previous,
        previews=args.previews, native=args.native)


if __name__ == '__main__':
    main()

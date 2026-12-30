"""本机公开原帖采样的来源约束、画质判断和断点核验。无网络请求，无排名写入。"""
import hashlib
import io
import json
import math
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

PLAYER = re.compile(r'https://www\.tiktok\.com/embed/v2/([0-9]{15,24})')
TIKTOK = re.compile(r'https://www\.tiktok\.com/@[a-zA-Z0-9._]{1,36}/video/([0-9]{15,24})')
X_POST = re.compile(r'https://x\.com/[a-zA-Z0-9_]{1,15}/status/([0-9]{15,24})')
X_PHOTO = re.compile(X_POST.pattern+r'/photo/[1-9][0-9]?')
PATTERNS = {'x': X_POST, 'tiktok': TIKTOK}
VERSION = 2
FRACTIONS = (.07, .27, .50, .73, .93)
EXCLUDED = ('disclosed', 'paid_label', 'promotion', 'real_person', 'product')


def post_jobs(rows):
    """限定公开永久链接，按平台和帖子编号去重，拒绝冲突来源和猜测地址。"""
    jobs = {}
    blocked = set()
    for item in rows:
        platform = str(item.get('platform', '')).lower()
        url = item.get('permalink') or item.get('url')
        match = PATTERNS[platform].fullmatch(url) if platform in PATTERNS and isinstance(url, str) else None
        if not match:
            raise ValueError('只接受不带参数的 X 或 TikTok 公开原帖')
        ident = match[1]
        key = platform, ident
        if any(item.get(k) for k in EXCLUDED):
            blocked.add(key)
        if key in jobs and jobs[key]['post'] != url:
            raise ValueError('同一帖子编号存在冲突链接')
        tag = item.get('tag') or str(item.get('id', ident))
        if not isinstance(tag, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', tag):
            raise ValueError('原帖编号')
        video = 'https://www.tiktok.com/embed/v2/' + ident if platform == 'tiktok' else url
        job = jobs.setdefault(key, dict(post=url, video=video, platform=platform, ids=[]))
        if tag not in job['ids']:
            job['ids'].append(tag)
    return [job for key, job in jobs.items() if key not in blocked]


def packet_jobs(data):
    """兼容待核包和跨平台初筛清单。原帖仅在与播放器编号一致时使用。"""
    jobs, blocked, posts = {}, set(), []
    for packet in data['pending']:
        if not packet.get('events') and packet.get('platform') in PATTERNS:
            posts.append(packet)
        for event in packet.get('events', []):
            url = event.get('video') or ''
            match = PLAYER.fullmatch(url)
            if not match:
                direct = event.get('post') or ''
                if X_POST.fullmatch(direct) and not url:
                    restricted = any(row.get(k) for row in (packet, event) for k in EXCLUDED)
                    posts.append(dict(event, platform='x', permalink=direct, tag=packet['id'],
                                      disclosed=restricted))
                continue
            if any(row.get(k) for row in (packet, event) for k in EXCLUDED):
                blocked.add(url)
                continue
            job = jobs.setdefault(url, dict(video=url, post='', platform='tiktok', ids=set()))
            job['ids'].add(packet['id'])
            for source in (event, packet):
                for field in ('post', 'permalink', 'url'):
                    direct = source.get(field) or ''
                    parsed = TIKTOK.fullmatch(direct)
                    if parsed and parsed[1] == match[1]:
                        if job['post'] and job['post'] != direct:
                            raise ValueError('原帖存在相互冲突的链接')
                        job['post'] = direct
    for item in posts:
        if any(item.get(k) for k in EXCLUDED):
            target = item.get('permalink') or item.get('url') or ''
            if TIKTOK.fullmatch(target):
                blocked.add('https://www.tiktok.com/embed/v2/'+TIKTOK.fullmatch(target)[1])
    for task in post_jobs(posts):
        job = jobs.setdefault(task['video'], dict(task, ids=set()))
        if job['post'] and job['post'] != task['post']:
            raise ValueError('原帖存在相互冲突的链接')
        job['post'] = task['post']
        job['ids'].update(task['ids'])
    return [dict(job, ids=sorted(job['ids'])) for url, job in jobs.items() if url not in blocked]


def stem(job):
    """把两平台的编号分隔，保持旧 TikTok 文件名兼容。"""
    if job['platform'] == 'x':
        return 'x-' + X_POST.fullmatch(job['post'])[1]
    return PLAYER.fullmatch(job['video'])[1]


def own_photo(post, link):
    """同一编号可在更名后用新账号显示，禁止用转帖或其他编号的图片补位。"""
    image = X_PHOTO.fullmatch(link) if isinstance(link, str) else None
    source = X_POST.fullmatch(post) if isinstance(post, str) else None
    return bool(source and image and source[1] == image[1])


def fingerprint(raw):
    """忽略播放器边缘，拦截小图、纯色、黑屏及中心几乎没有内容的帧。"""
    with Image.open(io.BytesIO(raw), formats=['PNG']) as pic:
        w, h = pic.size
        if min(w, h) < 96 or w*h > 3_000_000:
            raise ValueError('bad_size')
        crop = pic.crop((w//10, h//10, w-w//10, h-h//10)).convert('RGB')
        thumb = crop.resize((32, 32), Image.Resampling.BOX)
    if max(ImageStat.Stat(thumb).stddev) < 5:
        raise ValueError('blank')
    return thumb


def different(left, right):
    """用去边后的缩略图比较时间点，不把按钮、进度条变化当成新画面。"""
    change = ImageStat.Stat(ImageChops.difference(left, right))
    return sum(change.mean)/3 >= 2.5 and max(change.rms) >= 6


def qualified(kind, frames):
    """图集逐图核对静图序号，视频仍须取不同时间戳且至少跨一秒。"""
    if not isinstance(frames, list) or not all(isinstance(f, dict) for f in frames):
        return False
    times = [f.get('time') for f in frames]
    hashes = [f.get('sha256') for f in frames]
    if (not all(type(t) in (float, int) and 0 <= t <= 3600 for t in times)
            or not all(isinstance(h, str) and re.fullmatch('[0-9a-f]{64}', h) for h in hashes)
            or len(set(hashes)) != len(frames)):
        return False
    if kind == 'IMG':
        if len(frames) == 1 and 'photo' not in frames[0]:
            return times == [0]  # 兼容已签收的单图回执
        links = [f.get('photo') for f in frames]
        return (1 <= len(frames) <= 8 and not any(times)
                and all(isinstance(link, str) and X_PHOTO.fullmatch(link) for link in links)
                and len({link.rsplit('/', 1)[1] for link in links}) == len(links))
    return (kind == 'VIDEO' and all('photo' not in f for f in frames)
            and 2 <= len(times) <= 5 and times == sorted(set(times))
            and times[-1]-times[0] >= 1)


def targets(duration, widget=False):
    """短片在结尾控件出现前采样，分段流先拿相邻两秒，再覆盖中后段。"""
    if duration < 1.5:
        fractions = (0, .23, .47, .69, .86)
    elif widget and duration > 9:
        fractions = (.07, .07+1.65/duration, .5, .73, .93)
    else:
        fractions = FRACTIONS
    return [duration*x for x in fractions]


def bound_media(row):
    """离线重验来源、媒体类型和帧时间，拒绝跨平台、更换原帖或把缩略图当成原图。"""
    if (row.get('version') != VERSION or row.get('status') != 'sampled' or row.get('bound') is not True
            or not qualified(row.get('kind'), row.get('frames'))):
        return False
    post, url = row.get('post'), row.get('video')
    if not isinstance(post, str) or not isinstance(url, str):
        return False
    if row.get('platform') == 'x':
        if row.get('route') != 'x_widget' or not X_POST.fullmatch(post) or url != post:
            return False
        if row['kind'] == 'IMG':
            first = row.get('image_source')
            return (own_photo(post, first) and row['frames'][0].get('photo', first) == first
                    and all(own_photo(post, f.get('photo', first)) for f in row['frames']))
    elif row.get('platform') == 'tiktok':
        player, direct = PLAYER.fullmatch(url), TIKTOK.fullmatch(post)
        if (not player or row.get('route') not in ('tt_post', 'tt_player')
                or (row['route'] == 'tt_post' and row.get('guide_checked') is not True)
                or (post or row['route'] == 'tt_post') and (not direct or player[1] != direct[1])):
            return False
    else:
        return False
    length = row.get('duration')
    return (row['kind'] == 'VIDEO' and type(length) in (int, float) and 1 <= length <= 3600
            and row['frames'][-1]['time'] <= length)


def store_frame(folder, row, raw, stamp, thumbs, *, photo=None):
    """每次只保留一张原始屏幕切片和几张微型特征，按内容摘要命名。"""
    thumb = fingerprint(raw)
    if not math.isfinite(stamp) or not 0 <= stamp <= 3600:
        raise ValueError('invalid_time')
    stamp = round(stamp, 3)
    if photo is not None:
        if (row.get('kind') != 'IMG' or row.get('platform') != 'x' or stamp != 0
                or not own_photo(row.get('post'), photo) or len(row['frames']) >= 8):
            raise ValueError('wrong_photo')
        if any(f.get('photo','').rsplit('/',1)[-1] == photo.rsplit('/',1)[-1] for f in row['frames']):
            raise ValueError('duplicate_content')
    elif row['frames'] and row['frames'][-1]['time'] >= stamp:
        raise ValueError('clock_reset')
    same = [i for i, other in enumerate(thumbs) if not different(other, thumb)]
    # 短片末尾常有定格。相邻两帧相似时只留较晚的一张，不能替换首帧或重复计数。
    extend = (len(thumbs) >= 2 and same == [len(thumbs)-1]
              and row['frames'][-1]['time']-row['frames'][0]['time'] < 1 <= stamp-row['frames'][0]['time'])
    if same and not extend:
        raise ValueError('duplicate_content')
    digest = hashlib.sha256(raw).hexdigest()
    name = f"{stem(row)}-{digest[:20]}.png"
    path = folder/name
    if path.is_symlink():
        raise ValueError('path')
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('file_changed')
    else:
        with path.open('xb') as output:
            output.write(raw)
    record = dict(time=stamp, file=name, sha256=digest)
    if photo is not None:
        record['photo'] = photo
    if extend:
        row['frames'][-1], thumbs[-1] = record, thumb
        row['later_keyframe'] = True
    else:
        row['frames'].append(record)
        thumbs.append(thumb)


def reusable(dest: Path, job):
    """复跑前逐张重验文件、内容、编号、时间和绑定，旧预览不能当成命中。"""
    if not dest.is_file() or dest.is_symlink() or dest.stat().st_size > 262144:
        return False
    try:
        row = json.loads(dest.read_text())
        if (not isinstance(row, dict) or not bound_media(row) or dest.stem != stem(job)
                or any(row.get(k) != job[k] for k in ('video', 'post', 'platform', 'ids'))):
            return False
        thumbs = []
        for frame in row['frames']:
            if frame['file'] != f"{stem(job)}-{frame['sha256'][:20]}.png":
                return False
            src = dest.parent/frame['file']
            if src.is_symlink() or not src.is_file() or src.stat().st_size > 12_000_000:
                return False
            raw = src.read_bytes()
            if hashlib.sha256(raw).hexdigest() != frame['sha256']:
                return False
            thumb = fingerprint(raw)
            if not all(different(t, thumb) for t in thumbs):
                return False
            thumbs.append(thumb)
        return True
    except (ValueError, AttributeError, TypeError, KeyError, OSError, Image.DecompressionBombError):
        return False


def audit(jobs, folder):
    """离线逐条核验。缺失、损坏、短片和受限帖都保留在分母里。"""
    results, platforms = [], {}
    for job in jobs:
        platform = job['platform']
        stats = platforms.setdefault(platform, dict(posts=0, usable=0, frames=0, images=0, videos=0))
        stats['posts'] += 1
        path = folder/(stem(job)+'.json')
        item = dict(platform=platform, ids=job['ids'], post=job['post'], result='missing')
        results.append(item)
        if not path.exists():
            continue
        item['result'] = 'invalid_receipt'
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 262144:
            continue
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(row, dict) or any(row.get(k) != job[k] for k in ('post', 'platform', 'video', 'ids')):
            continue
        if row.get('status') in ('unavailable', 'insufficient'):
            error = row.get('error')
            item['result'] = (error if isinstance(error, str) and error != 'usable'
                              and re.fullmatch('[a-z_]{2,42}', error) else row['status'])
        elif reusable(path, job):
            stats['usable'] += 1
            stats['images' if row['kind'] == 'IMG' else 'videos'] += 1
            stats['frames'] += len(row['frames'])
            item.update(result='usable', kind=row['kind'], frames=len(row['frames']),
                        paid_label=row.get('paid_label'), image_source=row.get('image_source'))
            if row['kind'] == 'IMG':
                item['image_sources'] = [f.get('photo', row['image_source']) for f in row['frames']]
    return dict(quality_only=True, platforms=platforms, results=results)

"""只读核验 Meta 原帖的公开图卡，视频封面、未绑定图像和直接原图分别记账。"""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import re
from urllib.parse import urlsplit

from PIL import Image, ImageStat
import requests

from museum.meta_visuals import _observation_permalink, PAID_MARKERS
from museum.open_discovery import PROMO


class PublicCard(HTMLParser):
    """仅提取公开分享卡字段，同名冲突时拒绝串帖。"""

    def __init__(self):
        """建空记录，禁止把网页中的其他状态作为公开字段。"""
        super().__init__()
        self.data = {}

    def handle_starttag(self, tag, attrs):
        """解析带单引号、HTML 实体和截断说明的图卡。"""
        if tag != 'meta':
            return
        attrs = dict(attrs)
        key = attrs.get('property') or attrs.get('name')
        value = attrs.get('content')
        if key in ('og:url', 'og:description', 'og:image', 'og:type', 'og:video') and value:
            if self.data.setdefault(key, value) != value:
                raise ValueError('conflicting_meta')


def meta_time(code):
    """按短码估算 UTC，核对跨天边界。单有此值不证明帖子公开或有互动。"""
    if not isinstance(code, str) or not re.fullmatch('[a-zA-Z0-9_-]{11}', code):
        raise ValueError('shortcode')
    number = 0
    for ch in code:
        number = 64 * number + 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'.index(ch)
    return datetime.fromtimestamp(((number >> 23) + 1314220021721) / 1000, timezone.utc)


def read_limited(url, limit, session=requests):
    """拒绝跳转，限制响应解压后字节；不把网络错误中的签名和链接写入回执。"""
    with session.get(url, headers={'User-Agent': 'MemeMuseum/1.0 (public post attribution)',
                                   'Accept-Language': 'en-US,en'}, stream=True, allow_redirects=False,
                     timeout=(6, 13)) as response:
        if response.status_code != 200:
            raise ValueError('http_' + str(response.status_code))
        content = response.raw.read(limit + 1, decode_content=True)
        if len(content) > limit:
            raise ValueError('too_large')
        return content


def inspect_card(url, document, kind=None):
    """要求原帖、官方分享地址和媒体类型对应，Threads 不从正文猜赞数。"""
    expected = _observation_permalink(url)
    if not expected or expected[0] not in ('instagram', 'threads') or urlsplit(url).query:
        raise ValueError('post_url')
    card = PublicCard()
    card.feed(document.split('</head>', 1)[0])
    meta = card.data
    stored = _observation_permalink(meta.get('og:url'))
    if not stored or expected[:2] != stored[:2]:
        raise ValueError('missing_or_wrong_card')
    platform, code, linked = stored
    source = urlsplit(url).path.strip('/').split('/')
    names = urlsplit(linked).path.strip('/').split('/')
    if len(source) == 3 and (len(names) != 3 or source[0].lower() != names[0].lower()):
        raise ValueError('wrong_author')
    dt = meta_time(code)
    desc = meta.get('og:description', '')
    result = dict(canonical=linked, estimated_utc=dt.isoformat(), platform=platform,
                  promo=bool(PAID_MARKERS.search(desc) or PROMO.search(desc)), likes=None, date=None)
    if platform == 'instagram':
        found = re.match(r'(?P<prefix>.{0,130}?)\s+on\s+([A-Z][a-z]+ \d{1,2}, \d{4}):', desc, re.S)
        if found:
            day = datetime.strptime(found[2], '%B %d, %Y').date()
            if abs((dt.date() - day).days) > 1:
                raise ValueError('post_date_conflict')
            result['date'] = day.isoformat()
            likes = re.match(r'([\d,.]+\s*[KMB]?)\s+likes?\b', found['prefix'], re.I)
            if likes:
                result['likes'] = likes[1].strip()
            desc = desc[found.end():]
    result['caption'] = re.sub(r'(?:https?://|www\.)\S+|\S+[?&]\w+=\S+', '', desc)[:380]
    result['preview'] = bool(meta.get('og:video') or '/reel/' in linked or
                             kind in ('Reel', 'Video', 'video') or meta.get('og:type', '').startswith('video'))
    return result, meta.get('og:image')


def verify_picture(raw):
    """剔除占位、头像尺寸和纯色图，不保存过大的原件。"""
    with Image.open(BytesIO(raw), formats=['PNG', 'JPEG', 'WEBP']) as im:
        if min(im.size) < 144 or im.width * im.height > 6_000_000:
            raise ValueError('picture_size')
        size = im.size
        im.thumbnail((64, 64))
        if max(ImageStat.Stat(im.convert('RGB')).stddev) < 6:
            raise ValueError('blank')
    return dict(sha256=sha256(raw).hexdigest(), size=size)


def check(row, dest, fetch=read_limited):
    """逐帖回写公开元数据及审核图摘要，临时地址仅用于本次读取，原帖缺失时不推断。"""
    url = row['url']
    record = dict(url=url, observed=datetime.now(timezone.utc).isoformat())
    try:
        parsed = _observation_permalink(url)
        if not parsed or parsed[0] not in ('instagram', 'threads') or urlsplit(url).query:
            raise ValueError('post_url')
        data, media = inspect_card(url, fetch(url, 3_000_000).decode('utf-8', 'replace'), row.get('kind'))
        record.update(data)
        if parsed[0] == 'threads' and (row.get('kind') == 'text' or row.get('media') is False):
            raise ValueError('text_only')
        if not media:
            raise ValueError('no_card_image')
        parts = urlsplit(media)
        if (parts.scheme != 'https' or not re.fullmatch(r'[a-z0-9.-]+\.(?:cdninstagram\.com|fbcdn\.net)', parts.netloc)
                or parts.fragment or not parts.path.startswith('/')):
            raise ValueError('untrusted_image')
        raw = fetch(media, 3_000_000)
        verified = verify_picture(raw)
        target = dest / (verified['sha256'] + '.img')
        if not target.exists():
            with target.open('xb') as fp:
                fp.write(raw)
        if target.is_symlink() or sha256(target.read_bytes()).hexdigest() != verified['sha256']:
            raise ValueError('image_changed')
        record.update(verified)
    except (ValueError, OSError, requests.RequestException, Image.DecompressionBombError) as exc:
        record['error'] = (str(exc) if type(exc) is ValueError and re.fullmatch(r'[a-z0-9_]{1,38}', str(exc))
                           else type(exc).__name__)
    return record

"""从公开编辑页发现 Instagram 与 Threads 原帖，输出待核线索，不自动评榜。"""
from datetime import date, datetime, timedelta, timezone
from html import unescape
import hashlib
import json
import math
import re
from urllib.parse import urljoin, urlparse
import requests

INSTAGRAM_HOSTS = {'instagram.com', 'www.instagram.com'}
THREADS_HOSTS = {'threads.com', 'www.threads.com', 'threads.net', 'www.threads.net'}
POST_PATH = re.compile(r'^/(reel|p)/([A-Za-z0-9_-]{5,20})(?:/embed(?:/captioned)?)?/?$')
THREAD_PATH = re.compile(r'^/@([A-Za-z0-9_.]+)/post/([A-Za-z0-9_-]{5,30})(?:/embed)?/?$')
IG_HANDLE_PATH = re.compile(r'^/(?:(?P<handle>[A-Za-z0-9._]+)/)?(?P<kind>p|reel)/(?P<shortcode>[A-Za-z0-9_-]{5,20})/?$')
SAFE_TAG = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$')
COUNT_TEXT = re.compile(r'^[0-9][0-9,.]*(?:\s*[KMB])?$', re.I)
OG_DESCRIPTION = re.compile(r'<meta\b(?=[^>]*\b(?:property|name)=["\']og:description["\'])(?=[^>]*\bcontent=["\']([^"\']*)["\'])[^>]*>', re.I)
PAID_MARKERS = re.compile(r'\b(?:paid partnership|sponsored|sponsorship|affiliate|promo code|discount code|use code|shop now|check it out|discover [a-z0-9_.-]+|ad)\b|#(?:[a-z0-9_]*partner|ad|sponsored|paidpartnership|affiliate)\b', re.I)


def canonical_permalink(url):
    """仅接受 Instagram 或 Threads 原帖，丢弃查询串和媒体 URL。"""
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https'}:
        return None
    if parsed.hostname in INSTAGRAM_HOSTS:
        match = POST_PATH.fullmatch(parsed.path)
        if match:
            kind, shortcode = match.groups()
            return f'https://www.instagram.com/{kind}/{shortcode}/'
    if parsed.hostname in THREADS_HOSTS:
        match = THREAD_PATH.fullmatch(parsed.path)
        if match:
            username, shortcode = match.groups()
            return f'https://www.threads.com/@{username}/post/{shortcode}/'
    return None


def _observation_permalink(url):
    """校验四个平台的原帖定位符，仅保留规范化的公开地址。"""
    if not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url)
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port or parsed.fragment:
            return None
        if parsed.hostname in ('x.com','www.x.com','twitter.com','www.twitter.com'):
            match=re.fullmatch(r'/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{17,19})/?',parsed.path)
            if match:
                user,code=match.groups()
                return 'x',code,f'https://x.com/{user}/status/{code}'
        if parsed.hostname in ('tiktok.com','www.tiktok.com'):
            match=re.fullmatch(r'/@([A-Za-z0-9_.]{1,30})/video/([1-9][0-9]{17,19})/?',parsed.path)
            if match:
                user,code=match.groups()
                return 'tiktok',code,f'https://www.tiktok.com/@{user}/video/{code}'
        if parsed.hostname in INSTAGRAM_HOSTS:
            match = IG_HANDLE_PATH.fullmatch(parsed.path)
            if not match:
                return None
            groups = match.groupdict()
            handle, kind, shortcode = groups['handle'], groups['kind'], groups['shortcode']
            path = f'/{handle}/' if handle else '/'
            return 'instagram', shortcode, f'https://www.instagram.com{path}{kind}/{shortcode}/'
        if parsed.hostname in THREADS_HOSTS:
            match = THREAD_PATH.fullmatch(parsed.path)
            if not match:
                return None
            handle, shortcode = match.groups()
            return 'threads', shortcode, f'https://www.threads.com/@{handle}/post/{shortcode}/'
    except ValueError:
        return None
    return None


def normalize_observations(records, end_date):
    """将 Chrome 审核观察值收敛为安全、待人工审核的七日原帖清单。"""
    errors = []
    normalized = []
    seen = set()
    try:
        end = end_date if isinstance(end_date, date) else date.fromisoformat(str(end_date))
    except (TypeError, ValueError):
        return {'records': [], 'errors': [{'error': 'invalid_end_date'}], 'ranking': None}
    if isinstance(end, datetime):
        end = end.date()
    if not isinstance(records, list):
        return {'records': [], 'errors': [{'error': 'records_must_be_list'}], 'ranking': None}
    start = end - timedelta(days=6)
    for index, source in enumerate(records):
        if not isinstance(source, dict):
            errors.append({'index': index, 'error': 'record_must_be_object'})
            continue
        permalink = _observation_permalink(source.get('permalink'))
        if not permalink:
            errors.append({'index': index, 'error': 'invalid_permalink'})
            continue
        platform, shortcode, canonical = permalink
        if source.get('platform') != platform:
            errors.append({'index': index, 'error': 'platform_mismatch'})
            continue
        tag = source.get('tag')
        if not isinstance(tag, str) or not SAFE_TAG.fullmatch(tag):
            errors.append({'index': index, 'error': 'invalid_tag'})
            continue
        raw_date = source.get('date')
        try:
            stamp = datetime.fromisoformat(raw_date.replace('Z', '+00:00')) if isinstance(raw_date, str) else None
            if not stamp or stamp.tzinfo is None:
                raise ValueError
            posted = stamp.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            errors.append({'index': index, 'error': 'invalid_date'})
            continue
        if not start <= posted.date() <= end:
            errors.append({'index': index, 'error': 'outside_seven_day_window'})
            continue
        if platform in ('tiktok','x'):
            from .open_discovery import stamp as decoded_time
            try:
                drift=abs((decoded_time(platform,shortcode)-posted).total_seconds())
            except (OverflowError,ValueError,OSError):
                drift=121
            if drift>120 or (platform=='tiktok' and source.get('kind')!='VIDEO'):
                errors.append({'index':index,'error':'post_time_or_type_mismatch'})
                continue
        key = (platform, shortcode)
        if key in seen:
            errors.append({'index': index, 'error': 'duplicate_post'})
            continue
        seen.add(key)
        metrics = {}
        metric_names = {'x': {'likes':'likes','views':'views','reposts':'reposts'},
                        'tiktok': {'likes':'likes','views':'views','shares':'shares'},
                        'instagram': {'likes': 'likes', 'comments': 'comments', 'shares': 'shares'},
                        'threads': {'Like': 'likes', 'Reply': 'replies', 'Repost': 'reposts', 'Share': 'shares', 'views': 'views'}}[platform]
        bad_metric = False
        for input_name, output_name in metric_names.items():
            if input_name not in source:
                continue
            value = source[input_name]
            if value is None:
                metrics[output_name] = None
            elif isinstance(value, (str, int, float)) and not isinstance(value, bool) and COUNT_TEXT.fullmatch(str(value)):
                metrics[output_name] = str(value)
            else:
                bad_metric = True
                break
        if bad_metric:
            errors.append({'index': index, 'error': 'invalid_metric'})
            seen.discard(key)
            continue
        disclosed = source.get('disclosed')
        if not isinstance(disclosed, bool):
            errors.append({'index': index, 'error': 'invalid_disclosure_flag'})
            seen.discard(key)
            continue
        raw_status = source.get('status')
        known_pending = raw_status == 'pending'
        known_ad = raw_status in {'excluded_promotion_disclosure', 'advertising', 'ad'}
        if disclosed or known_ad:
            status = 'excluded_promotion_disclosure'
        elif known_pending:
            status = 'pending_manual_review'
        else:
            status = 'pending_unknown_status_review'
        kind = source.get('kind')
        kind = kind if kind in {'IMG', 'VIDEO', 'CAROUSEL'} else 'unknown'
        observation = {
            'platform': platform,
            'shortcode': shortcode,
            'permalink': canonical,
            'tag': tag,
            'posted_at_utc': posted.isoformat().replace('+00:00', 'Z'),
            'metrics': metrics,
            'kind': kind,
            'status': status,
            'ranking': None,
        }
        duration = source.get('time')
        if isinstance(duration, (int, float)) and not isinstance(duration, bool) and math.isfinite(duration) and duration >= 0:
            observation['duration_seconds'] = duration
        normalized.append(observation)
    normalized.sort(key=lambda row: (row['posted_at_utc'], row['platform'], row['shortcode']), reverse=True)
    return {'records': normalized, 'errors': errors, 'ranking': None}


def discover_permalinks(editorial_html, editorial_url):
    """从公开编辑页链接中提取、规范化并去重双平台原帖地址。"""
    found = []
    seen = set()
    links = re.findall(r'\b(?:href|src)\s*=\s*["\']([^"\']+)["\']', editorial_html, re.I)
    for link in links:
        absolute = urljoin(editorial_url, unescape(link))
        canonical = canonical_permalink(absolute)
        if canonical and canonical not in seen:
            seen.add(canonical)
            found.append(canonical)
    return found


def _meta_content(html, key):
    """按 HTML 属性顺序读取公开 meta 标签内容。"""
    for tag in re.findall(r'<meta\b[^>]*>', html, re.I):
        attrs = dict((name.lower(), unescape(value)) for name, value in re.findall(r'([\w:-]+)\s*=\s*["\']([^"\']*)["\']', tag))
        if attrs.get('property', '').lower() == key or attrs.get('name', '').lower() == key:
            return attrs.get('content')
    return None


def _public_media_reference(html):
    """只保留无查询串、无片段的公开 OG 媒体 URL，避免签名链接入库。"""
    raw = _meta_content(html, 'og:video') or _meta_content(html, 'og:image')
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    if not (parsed.hostname in INSTAGRAM_HOSTS or parsed.hostname in THREADS_HOSTS or parsed.hostname.endswith('.cdninstagram.com') or parsed.hostname.endswith('.fbcdn.net') or parsed.hostname.endswith('.threads.net')):
        return None
    return raw


def parse_original_post(post_html, permalink, editorial_url, checked_on=None):
    """读取原帖公开日期、互动计数和媒体引用，视觉及自然流量仍待人工审核。"""
    canonical = canonical_permalink(permalink)
    if not canonical:
        raise ValueError('permalink')
    description = _meta_content(post_html, 'og:description')
    if not description:
        raise ValueError('og_description_missing')
    description = unescape(description).strip()
    date_match = re.search(r'\bon\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4}):\s*', description)
    if not date_match:
        raise ValueError('post_date_missing')
    posted_on = datetime.strptime(date_match.group(1), '%B %d, %Y').date()
    prefix = description[:date_match.start()].strip()
    caption = description[date_match.end():].strip()
    quote_pairs = {'"': '"', '“': '”', '‘': '’'}
    opening = caption[:1]
    if opening in quote_pairs:
        closing = quote_pairs[opening]
        tail = caption.rstrip()
        if tail.endswith(closing + '.'):
            caption = tail[1:-2].strip()
        elif tail.endswith(closing):
            caption = tail[1:-1].strip()
    likes = re.search(r'(?<![\w])([\d,.]+\s*[KMB]?)\s+likes?\b', prefix, re.I)
    comments = re.search(r'(?<![\w])([\d,.]+\s*[KMB]?)\s+(comments?|replies?)\b', prefix, re.I)
    paid = bool(PAID_MARKERS.search(description))
    media_reference = _public_media_reference(post_html)
    return {
        'permalink': canonical,
        'editorial_source_url': editorial_url,
        'posted_on': str(posted_on),
        'checked_on': str(checked_on or datetime.now(timezone.utc).date()),
        'caption': caption[:1200],
        'likes_text': likes.group(1).strip() if likes else None,
        'comments_text': comments.group(1).strip() if comments and comments.group(2).lower().startswith('comment') else None,
        'replies_text': comments.group(1).strip() if comments and comments.group(2).lower().startswith('repl') else None,
        'native_metrics': {'likes': likes.group(1).strip() if likes else None, 'comments_or_replies': comments.group(1).strip() if comments else None},
        'promotion_disclosure_seen': paid,
        'status': 'excluded_promotion_disclosure' if paid else 'pending_visual_and_organic_review',
        'media_reference': media_reference,
        'media_evidence': 'public_og_reference' if media_reference else 'not_exposed_in_public_html',
        'visual_evidence': 'pending_human_review' if media_reference else 'not_fetched',
        'human_presence_review': 'pending',
        'ranking': None,
    }


def collect_from_editorial_pages(editorial_urls, session=None, checked_on=None, timeout=(5, 15), max_posts=30, start_date=None, end_date=None):
    """匿名读取公开编辑页与双平台原帖，返回待核清单及抓取错误。"""
    checked_on = checked_on or datetime.now(timezone.utc).date()
    client = session or requests.Session()
    headers = {'User-Agent': 'Mozilla/5.0 (compatible; MemeMuseumPublicResearch/1.0)'}
    records, errors, seen = [], [], set()
    for editorial_url in editorial_urls:
        try:
            editorial_response = client.get(editorial_url, headers=headers, timeout=timeout, allow_redirects=False)
            if editorial_response.status_code != 200:
                errors.append({'url': editorial_url, 'stage': 'editorial', 'error': f'http_{editorial_response.status_code}'})
                continue
            permalinks = discover_permalinks(editorial_response.text, editorial_url)[:max_posts]
            for permalink in permalinks:
                if permalink in seen:
                    continue
                seen.add(permalink)
                try:
                    post_response = client.get(permalink, headers=headers, timeout=timeout, allow_redirects=False)
                    if post_response.status_code != 200:
                        errors.append({'url': permalink, 'stage': 'instagram', 'error': f'http_{post_response.status_code}'})
                        continue
                    record = parse_original_post(post_response.text, permalink, editorial_url, checked_on)
                    record['response_sha256'] = hashlib.sha256(post_response.content).hexdigest()
                    outside_window = bool(start_date and record['posted_on'] < str(start_date) or end_date and record['posted_on'] > str(end_date))
                    record['in_requested_window'] = not outside_window
                    if outside_window:
                        record['status'] = 'outside_requested_window'
                    if record['promotion_disclosure_seen']:
                        record['status'] = 'excluded_promotion_disclosure'
                    records.append(record)
                except requests.RequestException as exc:
                    errors.append({'url': permalink, 'stage': 'instagram', 'error': type(exc).__name__})
                except ValueError as exc:
                    errors.append({'url': permalink, 'stage': 'instagram', 'error': str(exc)})
        except requests.RequestException as exc:
            errors.append({'url': editorial_url, 'stage': 'editorial', 'error': type(exc).__name__})
    records.sort(key=lambda row: (row['posted_on'], row['permalink']), reverse=True)
    return {'checked_on': str(checked_on), 'records': records, 'errors': errors, 'ranking': None}


def editorial_source(url):
    """只允许已知编辑站点的 HTTPS 文章，拒绝凭据、跟踪参数和任意主机。"""
    if not re.fullmatch(r'https://(?:later\.com/blog|www\.news9live\.com/viral-news|vuddex\.com/blog)/[a-z0-9-]+/?',url):
        raise ValueError('editorial source')
    return url


def main():
    """每周在审核工作站输出公开原帖线索，私有回执由审核端保存。"""
    import argparse
    import json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',action='append',type=editorial_source,default=[])
    parser.add_argument('--end',type=date.fromisoformat,default=datetime.now(timezone.utc).date()-timedelta(days=1))
    parser.add_argument('--observations', help='Chrome 公开原帖审核观察 JSON 文件')
    args=parser.parse_args()
    if args.observations:
        try:
            with open(args.observations, encoding='utf-8') as handle:
                observations = json.load(handle)
            result = normalize_observations(observations, args.end)
        except (OSError, json.JSONDecodeError) as exc:
            result = {'records': [], 'errors': [{'error': 'observations_file_unreadable', 'detail': type(exc).__name__}], 'ranking': None}
        print(json.dumps(result,ensure_ascii=False))
        return
    sources=list(dict.fromkeys(['https://later.com/blog/instagram-reels-trends/',*args.source]))
    if len(sources)>5:
        parser.error('最多五个编辑来源')
    result=collect_from_editorial_pages(sources,max_posts=12,start_date=args.end-timedelta(days=6),end_date=args.end)
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()

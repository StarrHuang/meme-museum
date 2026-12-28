"""从公开编辑页发现 Instagram 原帖，输出待核线索，不自动评榜。"""
from datetime import date, datetime, timedelta, timezone
from html import unescape
import hashlib
import re
from urllib.parse import urljoin, urlparse
import requests

INSTAGRAM_HOSTS = {'instagram.com', 'www.instagram.com'}
POST_PATH = re.compile(r'^/(reel|p)/([A-Za-z0-9_-]{5,20})(?:/embed(?:/captioned)?)?/?$')
OG_DESCRIPTION = re.compile(r'<meta\b(?=[^>]*\bproperty=["\']og:description["\'])(?=[^>]*\bcontent=["\']([^"\']*)["\'])[^>]*>', re.I)
PAID_MARKERS = re.compile(r'\b(?:paid partnership|sponsored|sponsorship|affiliate|promo code|discount code|use code|shop now|check it out|discover [a-z0-9_.-]+|ad)\b|#(?:[a-z0-9_]*partner|ad|sponsored|paidpartnership|affiliate)\b', re.I)


def canonical_permalink(url):
    """仅接受 Instagram Reel 或帖子短码，丢弃查询串和媒体 URL。"""
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https'} or parsed.hostname not in INSTAGRAM_HOSTS:
        return None
    match = POST_PATH.fullmatch(parsed.path)
    if not match:
        return None
    kind, shortcode = match.groups()
    return f'https://www.instagram.com/{kind}/{shortcode}/'


def discover_permalinks(editorial_html, editorial_url):
    """从公开编辑页链接中提取、规范化并去重 Instagram 原帖地址。"""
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


def parse_original_post(post_html, permalink, editorial_url, checked_on=None):
    """读取 Instagram 原生 OG 摘要的日期、caption 与 like/comment 文本。"""
    canonical = canonical_permalink(permalink)
    if not canonical:
        raise ValueError('permalink')
    match = OG_DESCRIPTION.search(post_html)
    if not match:
        raise ValueError('og_description_missing')
    description = unescape(match.group(1)).strip()
    date_match = re.search(r'\bon\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4}):\s*', description)
    if not date_match:
        raise ValueError('post_date_missing')
    posted_on = datetime.strptime(date_match.group(1), '%B %d, %Y').date()
    prefix = description[:date_match.start()].strip()
    caption = description[date_match.end():].strip()
    caption = re.sub(r'^\s*["“]|["”]\.?\s*$', '', caption).strip()
    likes = re.search(r'(?<![\w])([\d,.]+\s*[KMB]?)\s+likes?\b', prefix, re.I)
    comments = re.search(r'(?<![\w])([\d,.]+\s*[KMB]?)\s+comments?\b', prefix, re.I)
    paid = bool(PAID_MARKERS.search(description))
    return {
        'permalink': canonical,
        'editorial_source_url': editorial_url,
        'posted_on': str(posted_on),
        'checked_on': str(checked_on or datetime.now(timezone.utc).date()),
        'caption': caption[:1200],
        'likes_text': likes.group(1).strip() if likes else None,
        'comments_text': comments.group(1).strip() if comments else None,
        'promotion_disclosure_seen': paid,
        'status': 'excluded_promotion_disclosure' if paid else 'pending_visual_and_organic_review',
        'visual_evidence': 'not_fetched',
    }


def collect_from_editorial_pages(editorial_urls, session=None, checked_on=None, timeout=(5, 15), max_posts=30, start_date=None, end_date=None):
    """匿名读取公开编辑页与其 Instagram 原帖，返回待核清单及抓取错误。"""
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
    args=parser.parse_args()
    sources=list(dict.fromkeys(['https://later.com/blog/instagram-reels-trends/',*args.source]))
    if len(sources)>5:
        parser.error('最多五个编辑来源')
    result=collect_from_editorial_pages(sources,max_posts=12,start_date=args.end-timedelta(days=6),end_date=args.end)
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()

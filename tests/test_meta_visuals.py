"""Instagram 原帖发现接口的 URL、计数与推广披露契约。"""
from datetime import date
from museum.meta_visuals import canonical_permalink, discover_permalinks, normalize_observations, parse_original_post


def test_canonical_permalink_discards_tracking_and_embed_suffix():
    """只保留真实帖子定位符，不保存查询参数或媒体地址。"""
    assert canonical_permalink('https://www.instagram.com/reel/DhAK9jYzGWI/embed/?x=1') == 'https://www.instagram.com/reel/DhAK9jYzGWI/'
    assert canonical_permalink('https://instagram.com/p/Abcdef12345/?igsh=secret') == 'https://www.instagram.com/p/Abcdef12345/'
    assert canonical_permalink('https://scontent.cdninstagram.com/image.jpg?sig=secret') is None
    assert canonical_permalink('https://www.instagram.com/accounts/login/') is None
    assert canonical_permalink('https://www.threads.net/@maker/post/DWabc_123?x=1') == 'https://www.threads.com/@maker/post/DWabc_123/'
    assert canonical_permalink('https://threads.com/@maker/post/DWabc_123/embed/') == 'https://www.threads.com/@maker/post/DWabc_123/'
    assert canonical_permalink('https://threads.com/login/') is None


def test_discovery_deduplicates_editorial_embeds():
    """从公开文章中规范化 IG embed，并排除其他站点。"""
    body = ('<a href="https://www.instagram.com/reel/DhAK9jYzGWI/embed/">one</a>'
            '<iframe src="https://instagram.com/reel/DhAK9jYzGWI/?x=1"></iframe>'
            '<a href="https://tiktok.com/@x/video/123">other</a>')
    body += '<a href="https://threads.com/@maker/post/DWabc_123?x=1">thread</a>'
    assert discover_permalinks(body, 'https://editor.example/post') == ['https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://www.threads.com/@maker/post/DWabc_123/']


def test_reads_native_post_metadata_and_filters_paid():
    """保留原生日期和互动计数，推广披露只进入排除状态。"""
    html = '<meta property="og:description" content="2M likes, 8,887 comments - silkwaylex on December 16, 2026: &quot;2027: a new me!! 🛋️&quot;">'
    row = parse_original_post(html, 'https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://editor.example/trend', date(2026, 12, 28))
    assert row['posted_on'] == '2026-12-16'
    assert row['likes_text'] == '2M' and row['comments_text'] == '8,887'
    assert row['caption'] == '2027: a new me!! 🛋️'
    assert row['status'] == 'pending_visual_and_organic_review'
    assert row['visual_evidence'] == 'not_fetched'
    assert row['ranking'] is None and row['human_presence_review'] == 'pending'
    paid = parse_original_post(html.replace('2027: a new me!!', 'Made with @higgsfield.ai #higgsfieldpartner'), 'https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://editor.example/trend', date(2026, 12, 28))
    assert paid['status'] == 'excluded_promotion_disclosure'


def test_public_media_reference_is_captured_without_signed_url():
    """仅记录公开无签名 OG 媒体引用，保留人工视觉审核状态。"""
    base = '<meta property="og:description" content="12 likes, 3 comments - maker on December 25, 2026: &quot;toon&quot;">'
    public = base + '<meta content="https://scontent.cdninstagram.com/v/t51.2885/clip.jpg" property="og:image">'
    row = parse_original_post(public, 'https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://editor.example/trend', date(2026, 12, 28))
    assert row['media_reference'] == 'https://scontent.cdninstagram.com/v/t51.2885/clip.jpg'
    assert row['media_evidence'] == 'public_og_reference'
    assert row['visual_evidence'] == 'pending_human_review'
    signed = public.replace('clip.jpg"', 'clip.jpg?token=private"')
    row = parse_original_post(signed, 'https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://editor.example/trend', date(2026, 12, 28))
    assert row['media_reference'] is None
    assert 'token=private' not in str(row)


def test_threads_native_replies_are_preserved_as_replies():
    """Threads 原帖回复数按平台原生语义保存，不改名为评论数。"""
    html = '<meta content="123 likes, 7 replies - maker on December 25, 2026: &quot;toon&quot;" name="og:description">'
    row = parse_original_post(html, 'https://www.threads.com/@maker/post/DWabc_123/', 'https://editor.example/trend', date(2026, 12, 28))
    assert row['likes_text'] == '123'
    assert row['replies_text'] == '7'
    assert row['comments_text'] is None
    assert row['native_metrics']['comments_or_replies'] == '7'


def test_normalizes_observations_platform_urls_metrics_and_safe_fields():
    """导入双平台观察值，规范链接、保留缺失和零计数，并丢弃未审文本。"""
    rows = [
        {'platform': 'instagram', 'permalink': 'https://instagram.com/nailoong_official/reel/DhaFuemnD3g/?utm=secret',
         'tag': 'I1', 'date': '2026-12-26T10:00:56.000Z', 'disclosed': False, 'likes': '0', 'comments': None,
         'shares': '238', 'kind': 'VIDEO', 'status': 'pending', 'caption': 'do not pass through'},
        {'platform': 'threads', 'permalink': 'https://www.threads.com/@emonailong/post/DhdpPi9nxPm',
         'tag': 'T1', 'date': '2026-12-27T19:09:04.000Z', 'disclosed': False, 'Like': '28', 'Reply': '1',
         'Repost': '3', 'Share': '2', 'views': '225', 'kind': 'IMG', 'status': 'pending'},
    ]
    result = normalize_observations(rows, date(2026, 12, 27))
    by_platform = {row['platform']: row for row in result['records']}
    ig = by_platform['instagram']
    assert ig['permalink'] == 'https://www.instagram.com/nailoong_official/reel/DhaFuemnD3g/'
    assert ig['metrics'] == {'likes': '0', 'comments': None, 'shares': '238'}
    assert 'caption' not in ig and 'utm=' not in str(result)
    assert by_platform['threads']['metrics']['replies'] == '1'
    assert result['ranking'] is None and all(row['ranking'] is None for row in result['records'])
    shorthand = normalize_observations([
        {'platform': 'instagram', 'permalink': 'https://instagram.com/reel/DhaFuemnD3g/', 'tag': 'I2',
         'date': '2026-12-26T10:00:56+00:00', 'disclosed': False, 'status': 'pending'}
    ], date(2026, 12, 27))
    assert shorthand['records'][0]['permalink'] == 'https://www.instagram.com/reel/DhaFuemnD3g/'


def test_observation_dedup_window_ads_and_unknown_status_never_auto_pass():
    """按平台加短码去重、按 UTC 日期限七天，广告排除且其他状态待核。"""
    base = {'platform': 'threads', 'permalink': 'https://threads.net/@maker/post/Abcde12345', 'tag': 'T2',
            'date': '2026-12-21T23:30:00-02:00', 'disclosed': False, 'Like': '2.3K', 'status': 'pending'}
    ad = {**base, 'permalink': 'https://www.threads.com/@maker/post/Fghij67890', 'tag': 'T3', 'disclosed': True}
    unknown = {**base, 'permalink': 'https://www.threads.com/@maker/post/Klmno24680', 'tag': 'T4', 'status': 'approved'}
    outside = {**base, 'permalink': 'https://www.threads.com/@maker/post/Pqrst13579', 'tag': 'T5', 'date': '2026-12-20T23:59:00Z'}
    duplicate = {**base, 'permalink': 'https://www.threads.com/@maker/post/Abcde12345/', 'tag': 'T6'}
    result = normalize_observations([base, ad, unknown, outside, duplicate], '2026-12-27')
    statuses = {row['tag']: row['status'] for row in result['records']}
    assert statuses == {'T2': 'pending_manual_review', 'T3': 'excluded_promotion_disclosure', 'T4': 'pending_unknown_status_review'}
    assert result['records'][0]['metrics']['likes'] == '2.3K'
    assert [err['error'] for err in result['errors']] == ['outside_seven_day_window', 'duplicate_post']


def test_observation_rejects_unsafe_inputs_and_og_caption_quotes():
    """拒绝危险 URL/文件名标签与无效字段；OG 外层英文引号不吞内层引号。"""
    invalid = [
        {'platform': 'instagram', 'permalink': 'http://instagram.com/u/p/Abcde12345/', 'tag': 'I1', 'date': '2026-12-25', 'disclosed': False, 'status': 'pending'},
        {'platform': 'instagram', 'permalink': 'https://instagram.com/u/p/Abcde12345/?token=x', 'tag': '../I1', 'date': '2026-12-25', 'disclosed': False, 'status': 'pending'},
        {'platform': 'instagram', 'permalink': 'https://instagram.com/u/p/Abcde12345/', 'tag': 'I3', 'date': '2026-12-25T00:00:00Z', 'disclosed': False, 'status': 'pending', 'likes': '123 sponsored'},
        {'platform': 'instagram', 'permalink': 'https://instagram.com/u/reel/Fghij67890/', 'tag': 'I4', 'date': '2026-12-25T12:00:00', 'disclosed': False, 'status': 'pending'},
    ]
    result = normalize_observations(invalid, date(2026, 12, 27))
    assert not result['records']
    assert [item['error'] for item in result['errors']] == ['invalid_permalink', 'invalid_tag', 'invalid_metric', 'invalid_date']
    html = '<meta property="og:description" content="1 like, 0 comments - maker on December 25, 2026: &quot;He said &quot;yes&quot;.&quot;">'
    row = parse_original_post(html, 'https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://editor.example/trend', date(2026, 12, 28))
    assert row['caption'] == 'He said "yes".'

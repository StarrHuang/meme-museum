"""Instagram 原帖发现接口的 URL、计数与推广披露契约。"""
from datetime import date
from museum.meta_visuals import canonical_permalink, discover_permalinks, parse_original_post


def test_canonical_permalink_discards_tracking_and_embed_suffix():
    """只保留真实帖子定位符，不保存查询参数或媒体地址。"""
    assert canonical_permalink('https://www.instagram.com/reel/DhAK9jYzGWI/embed/?x=1') == 'https://www.instagram.com/reel/DhAK9jYzGWI/'
    assert canonical_permalink('https://instagram.com/p/Abcdef12345/?igsh=secret') == 'https://www.instagram.com/p/Abcdef12345/'
    assert canonical_permalink('https://scontent.cdninstagram.com/image.jpg?sig=secret') is None
    assert canonical_permalink('https://www.instagram.com/accounts/login/') is None


def test_discovery_deduplicates_editorial_embeds():
    """从公开文章中规范化 IG embed，并排除其他站点。"""
    body = ('<a href="https://www.instagram.com/reel/DhAK9jYzGWI/embed/">one</a>'
            '<iframe src="https://instagram.com/reel/DhAK9jYzGWI/?x=1"></iframe>'
            '<a href="https://tiktok.com/@x/video/123">other</a>')
    assert discover_permalinks(body, 'https://editor.example/post') == ['https://www.instagram.com/reel/DhAK9jYzGWI/']


def test_reads_native_post_metadata_and_filters_paid():
    """保留原生日期和互动计数，推广披露只进入排除状态。"""
    html = '<meta property="og:description" content="2M likes, 8,887 comments - silkwaylex on December 16, 2026: &quot;2027: a new me!! 🛋️&quot;">'
    row = parse_original_post(html, 'https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://editor.example/trend', date(2026, 12, 28))
    assert row['posted_on'] == '2026-12-16'
    assert row['likes_text'] == '2M' and row['comments_text'] == '8,887'
    assert row['caption'] == '2027: a new me!! 🛋️'
    assert row['status'] == 'pending_visual_and_organic_review'
    assert row['visual_evidence'] == 'not_fetched'
    paid = parse_original_post(html.replace('2027: a new me!!', 'Made with @higgsfield.ai #higgsfieldpartner'), 'https://www.instagram.com/reel/DhAK9jYzGWI/', 'https://editor.example/trend', date(2026, 12, 28))
    assert paid['status'] == 'excluded_promotion_disclosure'

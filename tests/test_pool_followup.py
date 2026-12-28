"""补审只改变可展示名次，不改变冻结样本。"""
from datetime import date, timedelta
import json

import pytest

from museum.discovery_pool import import_pool, latest_pool


END = date(2026, 12, 27)


def sample(code, likes, reason, posted='2026-12-24T01:02:03Z'):
    """构造一条冻结样本记录。"""
    return dict(url=f'https://www.instagram.com/p/{code}/', preselected=False,
                date=posted, likes=likes, reason=reason,
                gateway='instagram-fanart')


def receipt(code, likes='2K', **changes):
    """构造 visual-posts 中已核原帖的最小身份回执。"""
    row = dict(url=f'https://www.instagram.com/p/{code}/', platform='instagram',
               shortcode=code, timestamp='2026-12-24T01:02:03+00:00',
               gateway='instagram-fanart', likes=likes, slug='example', model='gemini-4-hydrogen',
               query_sha256='a'*64, frames=[dict(time=0,sha256='b'*64)])
    row.update(changes)
    return row


def put_posts(folder, rows):
    """生成已核原帖的本地数据。"""
    path = folder / 'visual-posts.json'
    path.write_text(json.dumps({f"instagram/{r['shortcode']}": r for r in rows}))
    return path


def test_followup_uses_frozen_sample_and_leaves_snapshot_unchanged(tmp_path):
    """验证不改写快照，且已剔除的内容不能复活。"""
    rows = [sample('Review1', '2K', 'review_limit'),
            sample('Promo01', '9K', 'promotion'),
            sample('Person1', '8K', 'person'),
            sample('Product1', '7K', 'product'),
            sample('Keep01', '3K', 'verified')]
    import_pool(tmp_path, END, rows, True)
    pool_path = tmp_path / 'discovery-pools.json'
    before = pool_path.read_bytes()
    put_posts(tmp_path, [receipt('Review1', '2K'), receipt('Promo01', '9K'),
                         receipt('Person1', '8K'), receipt('Product1', '7K')])

    ranks, stats = latest_pool(tmp_path, END)

    assert set(ranks) == {'instagram/Review1', 'instagram/Keep01'}
    assert ranks['instagram/Review1'] == {'position': 5, 'sample_size': 5, 'likes': '2K'}
    assert stats['coverage']['Instagram'] == {'observed': 5, 'measured': 5}
    assert pool_path.read_bytes() == before
    stored = json.loads(before)[str(END)]
    assert stored['instagram/Review1']['reason'] == 'review_limit'


@pytest.mark.parametrize('changes', [
    {'gateway': 'instagram-animation'},
    {'url': 'https://www.instagram.com/p/Other01/'},
    {'timestamp': '2026-12-28T00:00:00+00:00'},
    {'likes': '999'},
    {'timestamp': '2026-12-24T02:02:03+00:00'},
    {'platform': 'x'},
    {'frames': []}, {'query_sha256': ''}, {'model': ''}, {'slug': ''},
])
def test_followup_rejects_mismatched_or_under_threshold_receipts(tmp_path, changes):
    """时间、账号、来源与采样记录必须一致。"""
    import_pool(tmp_path, END, [sample('Review1', '2K', 'review_limit')], True)
    put_posts(tmp_path, [receipt('Review1', **changes)])
    assert latest_pool(tmp_path, END)[0] == {}


def test_pending_followup_does_not_extend_snapshot_display_window(tmp_path):
    """后补原帖不能延长周榜窗口。"""
    import_pool(tmp_path, END - timedelta(days=7),
                [sample('Review1', '2K', 'review_limit', '2026-12-17T01:02:03Z')], True)
    put_posts(tmp_path, [receipt('Review1')])
    assert latest_pool(tmp_path, END) == ({}, {})

def test_followup_requires_original_threshold(tmp_path):
    """后续增长不能越过本周采样时的门槛。"""
    import_pool(tmp_path, END, [sample('Review1', '950', 'review_limit')], True)
    put_posts(tmp_path, [receipt('Review1')])
    assert latest_pool(tmp_path, END)[0] == {}

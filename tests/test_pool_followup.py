"""补审只改变可展示名次，不改变冻结样本。"""
from datetime import date, datetime, timedelta, timezone
import json

import pytest

from museum.discovery_pool import import_pool, latest_pool
from museum.observations import publish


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


def recovered_sample(platform='x', kind='IMG'):
    """生成已重新取画面、复核身份且赞数有变化的合成回执。"""
    when = datetime(2026, 12, 25, tzinfo=timezone.utc)
    seconds = int(when.timestamp())
    if platform == 'x':
        url = f'https://x.com/pens/status/{(seconds*1000-1288834974657)<<22}'
    else:
        url = f'https://www.tiktok.com/@pens/video/{seconds<<32}'
    base = dict(gateway='x-comics' if platform == 'x' else 'tiktok-clips', preselected=False,
                date=when.isoformat())
    row = dict(base, url=url, reason='no_media', likes='1.5K')
    proof = dict(route='x_widget' if platform == 'x' else 'tt_post', observed_at='2026-12-29T10:00:00Z',
                 source=url+'/photo/1' if kind == 'IMG' else url)
    frames = [dict(time=0, sha256='1'*64)]
    if kind == 'VIDEO':
        frames.append(dict(time=1.06, sha256='2'*64))
    post = dict(base, platform=platform, permalink=url, kind=kind, model='gemini-test', tag='P01',
                safe=True, screened=True, disclosed=False, real_person=False, product=False,
                promotion=False, blind_match=True, identity_verified=True, disclosure_checked=True,
                reviewed=True, slug='sample', matched_slug='sample', status='pending', likes='8K',
                recovery=proof, frames=frames, query_sha256='3'*64)
    return row, post


@pytest.mark.parametrize('platform,kind', [('x', 'IMG'), ('x', 'VIDEO'), ('tiktok', 'VIDEO')])
def test_recovered_original_does_not_rescore(tmp_path, platform, kind):
    """原链、点赞和来源一致后才回显已冻结的位次，不能使用第二次读取的赞数。"""
    item, post = recovered_sample(platform, kind)
    control = dict(item, url=item['url'][:-1]+str((int(item['url'][-1])+1) % 10),
                   likes='4K', reason='person')
    if kind == 'VIDEO':
        item['reason'] = 'insufficient_frames'
    import_pool(tmp_path, END, [item, control], True)
    before = (tmp_path/'discovery-pools.json').read_bytes()
    assert not latest_pool(tmp_path, END)[0]
    publish(tmp_path, [post], END, True)
    assert list(latest_pool(tmp_path, END)[0].values()) == [dict(position=2, sample_size=2, likes='1.5K')]
    assert (tmp_path/'discovery-pools.json').read_bytes() == before


@pytest.mark.parametrize('reason', ['promotion', 'person', 'product', 'unavailable', 'unsafe',
                                    'insufficient_frames', 'unrelated', 'unverified_source'])
def test_recovery_cannot_reopen_blocked_posts_or_turn_video_into_photo(tmp_path, reason):
    """取到图片不能推翻内容筛除，也不能把视频缺帧当成图帖。"""
    row, post = recovered_sample()
    import_pool(tmp_path, END, [dict(row, reason=reason)], True)
    publish(tmp_path, [post], END, True)
    assert not latest_pool(tmp_path, END)[0]


def test_recovery_requires_correct_proof(tmp_path):
    """拒绝引用图、缺少来源、错误采集时间与跨平台的回执。"""
    row, post = recovered_sample()
    import_pool(tmp_path, END, [row], True)
    for change in [dict(route='tt_player'), dict(source=row['url']+'1/photo/1'),
                   dict(observed_at='2025-01-01T12:00:00Z'), dict(observed_at=None),
                   dict(source=row['url']+'/photo/1?x=y')]:
        with pytest.raises(ValueError):
            publish(tmp_path, [dict(post, recovery=dict(post['recovery'], **change))], END, True)
    post.pop('recovery')
    publish(tmp_path, [post], END, True)
    assert not latest_pool(tmp_path, END)[0]

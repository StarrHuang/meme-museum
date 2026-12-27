"""英文视频日榜恢复与推广过滤的专门回归测试。"""
import json
from datetime import date
from types import SimpleNamespace

import pytest

from museum.english import restore_video_ids
from museum.social import mark_paid_videos, ranking


DAY = '2026-12-22'
URL_A = 'https://www.tiktok.com/embed/v2/1234567890123456789'
URL_B = 'https://www.tiktok.com/embed/v2/9876543210987654321'


def body(day=DAY):
    """构造结构完整的两条公开来源日榜。"""
    return (f'# TikTok US videos on December 22, 2026 (all 2)\n'
            f'Canonical page: https://okdata.online/tools/hot-search/tiktok/videos-us/{day}/\n'
            '| Rank | Entry | Views |\n|---|---|---|\n'
            f'| 1 | [unknown]({URL_A}) | 100 |\n| 2 | [known]({URL_B}) | 50 |\n')


def test_restore_requires_exact_saved_page_and_is_idempotent(tmp_path):
    """只按日榜逐行补定位符，重复执行结果不变。"""
    rows = [[1, 'unknown', 100], [2, 'known', 50]]
    path = tmp_path / 'english-days.json'
    path.write_text(json.dumps({f'tiktok/videos-us/{DAY}': dict(board='tiktok/videos-us', day=DAY, rows=rows)}))
    expected = {'1': URL_A, '2': URL_B}
    assert restore_video_ids(tmp_path, DAY, body()) == expected
    assert restore_video_ids(tmp_path, DAY, body()) == expected
    assert json.loads(path.read_text())[f'tiktok/videos-us/{DAY}']['videos'] == expected
    with pytest.raises(ValueError):
        restore_video_ids(tmp_path, DAY, body().replace('unknown', 'other'))


def test_paid_video_has_no_title_or_visual_heat_and_url_is_day_specific(tmp_path):
    """推广视频不产生标题或视觉热度，跨日视觉证据按视频地址精确绑定。"""
    entries = [SimpleNamespace(slug='meme', names={'en': 'Known Meme'}, details={'visual_match': {'video': URL_A}})]
    data = {
        f'tiktok/videos-us/{DAY}': dict(board='tiktok/videos-us', day=DAY,
            rows=[[1, 'Known Meme', 100]], videos={'1': URL_A}),
        'tiktok/videos-us/2026-12-21': dict(board='tiktok/videos-us', day='2026-12-21',
            rows=[[1, 'unknown', 99]], videos={'1': URL_B}),
    }
    path = tmp_path / 'english-days.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        mark_paid_videos(tmp_path, ['https://www.tiktok.com/embed/v2/0000000000000000000'])
    assert mark_paid_videos(tmp_path, [URL_A]) == [URL_A]
    paid = json.loads(path.read_text())
    assert paid[f'tiktok/videos-us/{DAY}']['paid_videos'] == [URL_A]
    result = ranking(entries, paid, date(2026, 12, 22), boards={'tiktok/videos-us': 'TikTok'},
                     build=lambda _: [], find=lambda title, names: ['meme'] if title == 'Known Meme' else [], source=lambda k, p: k)
    assert result['rows'] == []

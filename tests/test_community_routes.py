"""新增社区入口不接受角色和账号种子，沿用原始榜单筛查。"""
from datetime import date
from urllib.parse import parse_qs, urlsplit

from museum.open_discovery import community_gateways, gateways


def test_community_routes_are_generic_and_time_bounded():
    """逐个核对平台、通用入口和跨年七日窗。"""
    end = date(2027, 1, 4)
    sources = community_gateways(end)
    assert len(set(sources.values())) == len(sources) >= 20
    assert sources.items() <= gateways(end).items()
    assert set(k.split('-')[0] for k in sources) == {'x','threads','instagram','tiktok'}
    for key, url in sources.items():
        parts = urlsplit(url)
        assert parts.scheme == 'https'
        assert parts.hostname.removeprefix('www.') == key.split('-')[0]+'.com'
        query = parse_qs(parts.query)['q'][0]
        assert '@' not in query and 'from:' not in query
        if key.startswith('x-'):
            assert 'since:2026-12-29 until:2027-01-05' in query

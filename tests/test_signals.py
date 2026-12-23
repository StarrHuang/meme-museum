"""测试外部热度信号的精确时间窗、空值区分和可复算排名。"""

from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from museum import create_app
from museum.models import Entry, db
from museum import signals
from museum.signals import RadarSignalSnapshot


START = datetime(2026, 12, 5, tzinfo=timezone.utc)
END = datetime(2026, 12, 12, tzinfo=timezone.utc)
AS_OF = datetime(2026, 12, 12, 17, 25, tzinfo=timezone.utc)


@pytest.fixture
def app(tmp_path):
    """建立与生产数据隔离的本地馆藏数据库。"""
    site = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "test-only",
        "SQLALCHEMY_DATABASE_URI": "sqlite://", "PUBLIC_ORIGIN": "https://museum.example"})
    with site.app_context():
        db.create_all()
        for slug, value in (("alpha", "Alpha Creature"), ("beta", "Beta Creature"),
                            ("gamma", "Gamma Creature")):
            db.session.add(Entry(slug=slug, kind="character", status="basic",
                names={"en": value, "zh": f"{value} 中文"}, summaries={"en": f"{value} summary"},
                details={"article_titles": {"en": f"{value} page"},
                         "signal_aliases": {"en": [value]}}))
        db.session.commit()
        yield site


class _Response:
    """提供 requests 返回对象的最小测试替身。"""

    status_code = 200

    def __init__(self, body=None, payload=None):
        """设置 XML 正文或 JSON 对象。"""
        self.content = body or b""
        self._payload = payload or {}

    def raise_for_status(self):
        """模拟成功 HTTP 状态。"""

    def json(self):
        """返回预设的 JSON 对象。"""
        return self._payload


def test_google_news_uses_exact_pubdate_window_and_exact_alias(monkeypatch):
    """Google RSS 按发布时刻筛入七日窗，并排除误匹配与窗外文章。"""
    signals._google_paused = False
    signals._google_next_request = 0
    xml = b'''<?xml version="1.0"?><rss><channel>
      <item><title>Doge meme returns</title><link>https://news.google.com/rss/articles/1</link><pubDate>Sat, 06 Dec 2026 12:00:00 GMT</pubDate></item>
      <item><title>Dogecoin rises</title><link>https://news.google.com/rss/articles/2</link><pubDate>Sat, 06 Dec 2026 13:00:00 GMT</pubDate></item>
      <item><title>Doge feature</title><link>https://news.google.com/rss/articles/3</link><pubDate>Sat, 13 Dec 2026 00:00:00 GMT</pubDate></item>
    </channel></rss>'''
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _Response(body=xml)

    monkeypatch.setattr(signals.requests, "get", fake_get)
    result = signals.fetch_google_news(["Doge"], "en-US", "US", "en", START, END)
    assert result["state"] == "observed"
    assert result["metric_value"] == 1
    assert result["detail"]["exact_window_items"] == 1
    assert len(calls) == 1
    assert "after:2026-12-04" in parse_qs(urlsplit(calls[0]).query)["q"][0]


def test_hn_algolia_filters_story_time_and_rechecks_phrase(monkeypatch):
    """HN Algolia 的时间过滤后仍逐条核对名称，避免 Dogecoin 模糊命中。"""
    stamp = int(datetime(2026, 12, 6, 12, tzinfo=timezone.utc).timestamp())
    outside = int(datetime(2026, 12, 13, tzinfo=timezone.utc).timestamp())
    payload = {"nbHits": 3, "nbPages": 1, "hits": [
        {"objectID": "1", "created_at_i": stamp, "title": "Doge meme returns", "url": "https://example.org/1"},
        {"objectID": "2", "created_at_i": stamp, "title": "Dogecoin rises", "url": "https://example.org/2"},
        {"objectID": "3", "created_at_i": outside, "title": "Doge feature", "url": "https://example.org/3"}]}
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _Response(payload=payload)

    monkeypatch.setattr(signals.requests, "get", fake_get)
    result = signals.fetch_hacker_news(["Doge"], START, END)
    query = parse_qs(urlsplit(calls[0]).query)
    assert result["state"] == "observed" and result["metric_value"] == 1
    assert query["tags"] == ["story"]
    assert query["numericFilters"] == [f"created_at_i>={int(START.timestamp())},created_at_i<{int(END.timestamp())}"]


def _fake_news(alias, locale, country, feed_language, start, end, exclusions=()):
    """返回固定量级的多语言 RSS 信号。"""
    value = {"Alpha Creature": 20, "Beta Creature": 10, "Gamma Creature": 0}[alias[0].removesuffix(" 中文")]
    return {"state": "observed" if value else "empty", "metric_value": value,
        "metric_label": "RSS sample count", "source_url": f"https://news.google.com/rss/search?q={alias[0]}",
        "aliases": alias, "detail": {"rss_items_returned": value}}


def _fake_hn(alias, start, end, exclusions=(), *, max_pages=signals.HN_MAX_PAGES):
    """返回真实空的 HN 样本，确保空家族不参与综合分。"""
    return {"state": "empty", "metric_value": 0, "metric_label": "HN stories",
        "source_url": "https://hn.algolia.com/api/v1/search_by_date?query=sample",
        "aliases": alias, "detail": {"pages_fetched": 1, "exact_window_items": 0}}


def _fake_wiki(title, start, end):
    """返回英语维基百科七日用户浏览量。"""
    value = {"Alpha Creature page": 100, "Beta Creature page": 50, "Gamma Creature page": 0}[title]
    return {"state": "observed" if value else "empty", "metric_value": value,
        "metric_label": "English Wikipedia pageviews", "source_url": f"https://wikimedia.org/{title}",
        "aliases": [title], "detail": {"complete_daily_series": True}}


def test_capture_and_rank_uses_two_active_families_and_preserves_zero_state(app, monkeypatch):
    """同窗采样三平台；全空 HN 家族不计分而真零条目仍可比较。"""
    with app.app_context():
        monkeypatch.setattr(signals, "fetch_google_news", _fake_news)
        monkeypatch.setattr(signals, "fetch_hacker_news", _fake_hn)
        monkeypatch.setattr(signals, "fetch_wikimedia_en", _fake_wiki)
        result = signals.capture_external_signals(as_of=AS_OF, force=True)
        assert result["status"] == "captured"
        assert result["window_start"] == START.isoformat()
        assert result["window_end"] == END.isoformat()
        assert result["window_days"] == 7
        assert result["tracked_entries"] == 3
        assert result["http_calls"] == 18
        assert RadarSignalSnapshot.query.count() == 18
        assert signals.capture_external_signals(as_of=AS_OF)["status"] == "already-captured-this-week"

        data = signals.live_ranking(START.date(), at=AS_OF)
        assert len(data["rows"]) == 3
        assert [row["slug"] for row in data["rows"]] == ["alpha", "beta", "gamma"]
        assert data["rows"][0]["independent_families"] == ["google-news", "wikimedia-en"]
        assert data["coverage_stats"]["empty_families"] == ["hacker-news"]
        assert data["rows"][2]["signals"]["google-news"]["values"]["en-US"] == 0
        assert data["indexable"] is True
        assert data["coverage_stats"]["fresh"] == 2
        assert data["coverage_stats"]["empty"] == 1

        utc = signals._utc
        monkeypatch.setattr(signals, "_utc", lambda value: utc(AS_OF if value is None else value))
        page = app.test_client().get("/memes/zh/rankings/live/")
        assert page.status_code == 200
        assert "全网热榜" in page.text
        assert "最近七个完整 UTC 日" in page.text
        assert "Google News" in page.text and "Wikimedia EN" in page.text
        english = app.test_client().get("/memes/en/rankings/live/")
        assert english.status_code == 200
        assert "Scope: entries currently tracked" in english.text
        assert "范围：当前公开馆藏" not in english.text

        historical = signals.live_ranking(START.date(), at=AS_OF + timedelta(days=2))
        assert historical["freshness"] == "historical"
        assert len(historical["rows"]) == 3
        due = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
        before = due - timedelta(minutes=1)
        assert signals.capture_external_signals(as_of=before)["status"] == "waiting-for-weekly-data"
        assert signals.live_ranking(at=before)["indexable"]
        assert signals.live_ranking(at=due)["freshness"] == "stale"
        current = signals.live_ranking(at=AS_OF + timedelta(days=2))
        assert current["freshness"] == "stale"
        assert len(current["rows"]) == 3


def test_two_all_zero_external_families_do_not_rank_even_if_wikimedia_has_views(app, monkeypatch):
    """Google News 和 HN 全零时，单独的维基来源不能生成多源名次。"""
    with app.app_context():
        monkeypatch.setattr(signals, "fetch_google_news", lambda *args, **kwargs: {
            "state": "empty", "metric_value": 0, "metric_label": "rss", "source_url": "https://news.google.com/rss",
            "aliases": args[0], "detail": {}})
        monkeypatch.setattr(signals, "fetch_hacker_news", _fake_hn)
        monkeypatch.setattr(signals, "fetch_wikimedia_en", _fake_wiki)
        signals.capture_external_signals(as_of=AS_OF, force=True)
        data = signals.live_ranking(START.date(), at=AS_OF)
        assert data["rows"] == []
        assert len(data["unranked_rows"]) == 3
        assert "google-news" in data["coverage_stats"]["empty_families"]
        assert "hacker-news" in data["coverage_stats"]["empty_families"]
        assert data["coverage_stats"]["empty"] == 1
        assert data["indexable"] is False


def test_live_entry_cards_contract_and_cli_registration(app, monkeypatch):
    """首页读取接口返回来源行、UTC 上界和多源状态，CLI 可单独调用。"""
    with app.app_context():
        monkeypatch.setattr(signals, "fetch_google_news", _fake_news)
        monkeypatch.setattr(signals, "fetch_hacker_news", _fake_hn)
        monkeypatch.setattr(signals, "fetch_wikimedia_en", _fake_wiki)
        signals.capture_external_signals(as_of=AS_OF, force=True)
        utc = signals._utc
        monkeypatch.setattr(signals, "_utc", lambda value: utc(AS_OF if value is None else value))
        cards = signals.live_entry_cards(limit=2)
        assert cards["window_end"] == END.isoformat()
        assert cards["freshness"] == "current"
        assert [row["slug"] for row in cards["rows"]] == ["alpha", "beta"]
        assert cards["rows"][0]["name"] == "Alpha Creature"
        assert set(cards["rows"][0]["independent_families"]) == {"google-news", "wikimedia-en"}
        assert "signals-capture" in app.cli.commands


def test_limited_sampling_rotates_entries(app, monkeypatch):
    """缩小名额后，连续三期应分别选到三条馆藏。"""
    monkeypatch.setattr(signals, "fetch_google_news", _fake_news)
    monkeypatch.setattr(signals, "fetch_hacker_news", _fake_hn)
    monkeypatch.setattr(signals, "fetch_wikimedia_en", _fake_wiki)
    for week in range(3):
        signals.capture_external_signals(as_of=AS_OF + timedelta(weeks=week), max_entries=1)
    assert {s.slug for s in RadarSignalSnapshot.query.all()} == {"alpha", "beta", "gamma"}


def test_retry_is_same_window_and_only_missing_cells(app,monkeypatch):
    '''失败后重试沿用原始时窗，不能重复消耗已成功来源的额度。'''
    monkeypatch.setattr(signals, "fetch_google_news", _fake_news)
    monkeypatch.setattr(signals, "fetch_hacker_news", _fake_hn)
    monkeypatch.setattr(signals, "fetch_wikimedia_en", lambda *args:dict(state='error',metric_value=None,metric_label='error',source_url='https://example.org'))
    first=signals.capture_external_signals(as_of=AS_OF)
    monkeypatch.setattr(signals, "fetch_wikimedia_en", _fake_wiki)
    result=signals.capture_external_signals(as_of=AS_OF+timedelta(hours=9))
    assert first["window_start"]==result["window_start"]
    assert result["http_calls"]==3
    assert RadarSignalSnapshot.query.count()==36

"""覆盖正常采集入口，而不只检查导入历史快照。"""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from museum import create_app
from museum.models import Entry, db
from museum.trends import (Trend, WeeklyBaseline, WeeklyBatch, _api_url, available_weeks,
                           ingest_snapshot, ingest_weekly, supplement, weekly_rankings)

WEEK = date(2026, 1, 5)
END = date(2026, 1, 11)
MONDAY = datetime(2026, 1, 12, 12, tzinfo=timezone.utc)
THURSDAY = datetime(2026, 1, 15, tzinfo=timezone.utc)


def _week_values(start, views):
    """按日构造整周观测，允许真实的零浏览量。"""
    return [{"date": (start + timedelta(days=i)).strftime("%Y%m%d"), "views": views} for i in range(7)]


@pytest.fixture
def archive(tmp_path, monkeypatch):
    """隔离数据库及固定页面映射，替代访问真实网站。"""
    app = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "test",
                      "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    monkeypatch.setattr("museum.trends.catalog_by_slug", dict)
    with app.app_context():
        db.create_all()
        for slug in ("alpha", "beta", "gamma", "delta"):
            db.session.add(Entry(slug=slug, status="basic", details={"article_titles": {"en": slug}}))
        db.session.commit()
        yield app


def _reader(monkeypatch, titles):
    """按给定标题集合返回数据，记录实际请求以复核缓存命中。"""
    requests = []

    def daily(locale, title, start, end):
        """模拟完整日序列、缺失和基期零值。"""
        requests.append((locale, title, start))
        value = 0 if title == "alpha" else 10
        return _week_values(start, value) if title in titles else None, "https://example.test/metric"

    monkeypatch.setattr("museum.trends._fetch_daily", daily)
    return requests


def test_live_collector_uses_nested_article_mapping_and_freezes_release(tmp_path,monkeypatch):
    """实际目录结构应能触发采集，同一期次不能因后来读数改变排名。"""
    app=create_app({"TESTING":True,"DATA_DIR":str(tmp_path),"SECRET_KEY":"test","SQLALCHEMY_DATABASE_URI":"sqlite://"})
    def daily(locale,title,start,end):
        """生成隔离的日期样本检查控制流。"""
        return _week_values(start,11),"https://example.test/metric"
    monkeypatch.setattr("museum.trends._fetch_daily",daily)
    with app.app_context():
        db.create_all()
        week=date(2026,1,5)
        end=date(2026,1,11)
        assert ingest_weekly(week,end,locales=["en"])["inserted"]>0
        count=Trend.query.count()
        assert ingest_weekly(week,end,locales=["en"])["inserted"]==0
        assert Trend.query.count()==count


def test_only_missing_pairs_retried_and_new_mappings_join_before_publication(archive, monkeypatch):
    """临时缺测不能冻结一周。新目录、改名页面与既有暂存记录在同一批次合并。"""
    available = {"alpha", "beta"}
    calls = _reader(monkeypatch, available)
    first = ingest_weekly(WEEK, END, now=MONDAY)
    assert (first["status"], first["observed"], first["tracked"]) == ("pending", 2, 4)
    assert Trend.query.count() == 0 and available_weeks() == []
    assert len(db.session.get(WeeklyBatch, WEEK).staged) == 2
    db.session.remove()
    db.session.get(Entry, "beta").details = {"article_titles": {"en": "fixed"}}
    db.session.add(Entry(slug="new", status="basic", details={"article_titles": {"zh": "新角色"}}))
    db.session.commit()
    available.update({"fixed", "gamma", "delta", "新角色"})
    calls.clear()
    second = ingest_weekly(WEEK, END, now=MONDAY + timedelta(hours=12))
    assert (second["status"], second["fetched"], second["inserted"]) == ("published", 4, 5)
    assert not any(title in {"alpha", "beta"} for _, title, _ in calls)
    assert Trend.query.filter_by(slug="beta").one().page_title == "fixed"
    assert db.session.get(WeeklyBatch, WEEK).staged == []
    calls.clear()
    db.session.add(Entry(slug="later", status="basic", details={"article_titles": {"zh": "后来"}}))
    db.session.commit()
    assert ingest_weekly(WEEK, END, now=THURSDAY)["observed"] == 5 and not calls
    assert weekly_rankings()["coverage"]["tracked"] == 5
    assert weekly_rankings(locale="zh")["coverage"]["tracked"] == 1


def test_partial_deadline_and_snapshot_denominator(archive, monkeypatch, tmp_path):
    """半数页面有效也须等到周四，导出的快照保留当期分母。"""
    path = tmp_path / "partial.json"
    _reader(monkeypatch, {"alpha", "beta"})
    early = ingest_weekly(WEEK, END, now=THURSDAY - timedelta(seconds=1), snapshot_path=path)
    assert early["status"] == "pending" and not path.exists()
    result = ingest_weekly(WEEK, END, now=THURSDAY, snapshot_path=path)
    assert (result["status"], result["inserted"], result["partial"]) == ("published", 2, True)
    assert weekly_rankings()["coverage"]["partial"]
    other = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "test",
                        "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    with other.app_context():
        db.create_all()
        for slug in ("alpha", "beta"):
            db.session.add(Entry(slug=slug, status="basic"))
        db.session.commit()
        assert ingest_snapshot(path)["inserted"] == 2
        assert weekly_rankings()["coverage"]["tracked"] == 4


def test_one_entity_does_not_freeze_a_failed_week(archive, monkeypatch):
    """单一条目多种语言有值也不能代替其他条目。严重缺测跨周后明确过期。"""
    db.session.get(Entry, "alpha").details = {"article_titles": {"en": "alpha", "zh": "甲", "ja": "一"}}
    db.session.commit()
    _reader(monkeypatch, {"alpha", "甲", "一"})
    partial = ingest_weekly(WEEK, END, now=THURSDAY)
    assert (partial["status"], partial["observed"], partial["tracked"]) == ("pending", 3, 6)
    assert ingest_weekly(WEEK, END, now=MONDAY + timedelta(days=7))["status"] == "expired"
    assert available_weeks() == []


def test_reuse_previous_zero_and_avoid_duplicate_or_hidden_page(archive, monkeypatch):
    """次周省去全部基期请求。同名重档与已下架条目不能重复记账。"""
    db.session.add(Entry(slug="same", status="basic", details={"article_titles": {"en": "alpha"}}))
    db.session.get(Entry, "gamma").status = "pending"
    db.session.commit()
    calls = _reader(monkeypatch, {"alpha", "beta", "delta"})
    assert ingest_weekly(WEEK, END, now=MONDAY)["inserted"] == 3
    assert len(calls) == 6
    calls.clear()
    following = WEEK + timedelta(days=7)
    assert ingest_weekly(following, END + timedelta(days=7), now=MONDAY + timedelta(days=7))["inserted"] == 3
    assert len(calls) == 3 and all(start == following for _, _, start in calls)
    zero = Trend.query.filter_by(slug="alpha", week_start=following).one()
    assert zero.previous_views == 0 and zero.change_pct is None


def test_supplement_reuses_file_and_only_retries_missing_pages(archive, monkeypatch, tmp_path):
    """补录只读已冻结榜。单个语言缺失时不算总量，核验过的文件数据供下周直接使用。"""
    titles = {"alpha", "beta", "gamma", "delta"}
    calls = _reader(monkeypatch, titles)
    alpha = db.session.get(Entry, "alpha")
    assert supplement(WEEK, [alpha]) == {} and not calls
    ingest_weekly(WEEK, END, now=MONDAY)
    old = weekly_rankings()
    fresh = Entry(slug="q8", status="basic", details={"qid": "Q8", "article_titles": {"en": "Example", "zh": "实例"}})
    db.session.add(fresh)
    db.session.commit()
    path = tmp_path / "weekly-baselines" / f"{WEEK.isoformat()}.json"
    path.parent.mkdir()
    row = dict(qid="Q8", slug="q8", region="global", locale="en", page_title="Example",
               week_start=str(WEEK), week_end=str(END), daily_views=_week_values(WEEK, 5), views=35,
               source_url=_api_url("en", "Example", WEEK, END), observed_at=MONDAY.isoformat())
    path.write_text(json.dumps(dict(week_start=str(WEEK), week_end=str(END), agent="user", access="all-access",
                                    granularity="daily", records=[row])))
    calls.clear()
    assert supplement(WEEK, [alpha, fresh]) == {}
    assert calls == [("zh", "实例", WEEK)] and WeeklyBaseline.query.count() == 1
    titles.update({"实例", "Example"})
    calls.clear()
    assert supplement(WEEK, [fresh]) == {"q8": 105}
    assert supplement(WEEK, [fresh]) == {"q8": 105}
    assert calls == [("zh", "实例", WEEK)] and WeeklyBaseline.query.count() == 2
    assert weekly_rankings() == old
    calls.clear()
    following = WEEK + timedelta(days=7)
    ingest_weekly(following, END + timedelta(days=7), now=MONDAY + timedelta(days=7))
    assert len(calls) == 6 and all(start == following for _, _, start in calls)
    assert Trend.query.filter_by(slug="q8", locale="en", week_start=following).one().previous_views == 35
    assert weekly_rankings(week_start=WEEK) == old


@pytest.mark.parametrize("invalid", [{"source_url": "https://example.test"}, {"views": 0}, {"qid": "Q42"},
                                     {"daily_views": _week_values(END, 5)}, {"page_title": "Wrong"}])
def test_invalid_baseline_refetches_only_required_target(archive, monkeypatch, tmp_path, invalid):
    """拒绝错周、错页、错实体、链接不匹配或总数不符的缓存。"""
    calls = _reader(monkeypatch, {"alpha", "beta", "gamma", "delta", "Example"})
    ingest_weekly(WEEK, END, now=MONDAY)
    fresh = Entry(slug="q8", status="basic", details={"qid": "Q8", "article_titles": {"en": "Example"}})
    db.session.add(fresh)
    db.session.commit()
    path = tmp_path / "weekly-baselines" / f"{WEEK.isoformat()}.json"
    path.parent.mkdir()
    row = dict(qid="Q8", slug="q8", region="global", locale="en", page_title="Example",
               week_start=str(WEEK), week_end=str(END), daily_views=_week_values(WEEK, 5), views=35,
               source_url=_api_url("en", "Example", WEEK, END), observed_at=MONDAY.isoformat())
    path.write_text(json.dumps(dict(week_start=str(WEEK), week_end=str(END), agent="user", access="all-access",
                                    granularity="daily", records=[{**row, **invalid}])))
    calls.clear()
    assert supplement(WEEK, [fresh]) == {"q8": 70}
    assert calls == [("en", "Example", WEEK)]

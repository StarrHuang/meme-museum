"""验证自动建档、独立审核、缺测重试与成本上限。"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json

from PIL import Image
import pytest

from museum import create_app, LOCALES, weekly, regions
from museum.community import WikiRevision
from museum.discovery import TOP
from museum.models import Entry, db, User
from museum.trends import Trend
from museum.weekly_drafts import private_root

START = date(2026, 11, 30)
NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)


def candidate(n):
    """构造带明确主键和同名页面证据的候选。"""
    return dict(qid=f"Q{n}", names={"en": f"Kite {n}"}, titles={"en": f"Kite {n}"}, kind="character",
                claims={"P31": ["Q95074"], "P170": ["Q42"]}, claim_labels={"Q42": {"en": "Artist"}},
                evidence=[dict(date=str(START), lang="en", url=TOP + "/en.wikipedia/all-access/2026/11/30",
                               rank=n, views=1000 - n)])


def sample(*rows):
    """构造完整发现结果，按正式周数据重新排优先顺序。"""
    return {"candidates": list(rows), "requests": 93,
            "coverage": dict(observed_days=49, expected_days=49, skipped=0, errors={})}


@pytest.fixture
def app(tmp_path, monkeypatch):
    """使用临时数据库和隔离目录，不访问外部服务。"""
    app = create_app(dict(TESTING=True, DATA_DIR=str(tmp_path), SQLALCHEMY_DATABASE_URI="sqlite://",
                          SECRET_KEY="testing"))
    with app.app_context():
        db.create_all()
        monkeypatch.setattr("museum.trends.catalog_by_slug", lambda: {})
        db.session.add_all([User(handle="museum-collections", role="archive", password_hash="!"),
                            User(handle="reviewer", role="moderator", password_hash="!")])
        db.session.commit()
        monkeypatch.setattr(weekly, "discover_week", lambda *a, **kw: sample(*(candidate(n) for n in range(1, 6))))
        monkeypatch.setattr("museum.reference_leads.find_leads",
                            lambda c: [dict(role="art", title="Inspect only", url="https://example.org/uncertain")])
        monkeypatch.setattr("museum.trends._fetch_daily",
                            lambda locale, title, start, end: ([{"date": (start + timedelta(days=n)).strftime("%Y%m%d"),
                            "views": int(title[-1])} for n in range(7)], "https://example.org/api"))
        yield app


def reviewer(app):
    """使用与档案作者独立的已登录复审员。"""
    client = app.test_client()
    with client.session_transaction() as state:
        state.update(uid=User.query.filter_by(role="moderator").one().id, csrf="valid")
    return client


def approve(client, row):
    """模拟人工确认。"""
    return client.post(f"/memes/zh/review/revisions/{row.id}/", data={"csrf_token": "valid", "action": "approve"})


def test_new_records_are_basic_only_and_idempotent(app, monkeypatch):
    """五份草稿、三次初审。重复执行与变更预算均受限。"""
    calls = []
    app.config["AI_MODERATION_ADAPTER"] = lambda data, paths: calls.append(data) or True
    result = weekly.run_week(START, now=NOW)
    assert result["done"] and result["screens"] == 3 and result["metrics"]["observed"] == 5
    assert [p["qid"] for p in calls] == ["Q5", "Q4", "Q3"]
    assert len(result["drafts"]) == Entry.query.filter_by(status="basic").count() == 5
    assert WikiRevision.query.filter_by(status="pending").count() == 3
    assert weekly.run_week(START, now=NOW)["reused"]
    weekly.run_week(START, now=NOW, refresh=True)
    assert len(calls) == 3 and WikiRevision.query.count() == 5
    assert Trend.query.count() == 5
    page = app.test_client().get("/memes/zh/wiki/q4/").text
    assert "Artist" not in page and "Inspect only" not in page
    assert "Wikidata" in page and "基础档案" in page
    client = reviewer(app)
    queue = client.get("/memes/zh/review/")
    assert queue.status_code == 200 and "缺少" in queue.text and "Inspect only" in queue.text
    blocked = WikiRevision.query.filter_by(entry_slug="q1").one()
    assert approve(client, blocked).status_code == 404
    row = WikiRevision.query.filter_by(entry_slug="q4").one()
    assert approve(client, row).status_code == 302
    assert "Artist" in client.get("/memes/zh/wiki/q4/").text
    assert "Inspect only" not in client.get("/memes/zh/revision-history/q4/").text


def test_private_cli_verifies_fingerprint_and_cannot_publish(app):
    """过期摘要整批回滚，受信终端仅能转交人工。"""
    weekly.run_week(START, now=NOW)
    cli = app.test_cli_runner()
    args = ["weekly-screen", "--week", str(START)]
    packets = json.loads(cli.invoke(args=args).output)["packets"]
    assert len(packets) == 3 and all(len(p["missing"]) == 3 for p in packets)
    data = [dict(revision=p["revision"], digest=p["digest"], decision="flagged", reason="Check version",
                 supplement={"design": {"url": "https://example.org/kit", "text": {k: "Original" for k in LOCALES}}})
            for p in packets]
    bad = data[:2] + [dict(data[-1], digest="wrong")]
    assert cli.invoke(args=args + ["--apply"], input=json.dumps(bad)).exit_code
    assert WikiRevision.query.filter_by(status="pending").count() == 0
    assert not cli.invoke(args=args + ["--apply"], input=json.dumps(data)).exit_code
    assert not json.loads(cli.invoke(args=args).output)["packets"]
    assert cli.invoke(args=args + ["--apply"], input=json.dumps(data)).exit_code
    assert Entry.query.filter_by(status="published").count() == 0
    row = db.session.get(WikiRevision, data[0]["revision"])
    assert row.status == "pending" and row.ai_status == "flagged"
    assert approve(reviewer(app), row).status_code == 302
    page = app.test_client().get("/memes/en/wiki/q5/").text
    assert "Original" in page and "https://example.org/kit" in page


def test_reject_ambiguous_hidden_mixed_and_human(app, monkeypatch):
    """不按同名猜测，不公开私有实体，不重复建档。"""
    db.session.add(Entry(slug="other", names={"zh": "Kite 1"}, status="published"))
    db.session.add(Entry(slug="q2", names={"en": "Hidden"}, status="pending"))
    db.session.add(Entry(slug="original", names={"en": "Alias"}, status="basic", details={"article_titles": {"en": "Kite 6"}}))
    items = [candidate(n) for n in range(1, 7)]
    items[2]["claims"]["P31"].append("Q5")
    items[3]["claims"]["P31"].append("Q1897589")
    items[4]["evidence"][0]["date"] = "2026-12-07"
    rows, outcomes = weekly._intake(START, sample(*items))
    assert not rows and [r["status"] for r in outcomes] == ["ambiguous", "conflict", "excluded", "excluded", "known"]
    assert Entry.query.count() == 3 and db.session.get(Entry, "q2").status == "pending"
    assert db.session.get(Entry, "original").details["qid"] == "Q6"


def test_retry_before_publication_and_boundaries(app, monkeypatch):
    """日榜缺失时暂缓正式采集，时钟到点才重试。"""
    partial = sample(candidate(1))
    partial["coverage"]["observed_days"] = 48
    monkeypatch.setattr(weekly, "discover_week", lambda *a, **kw: partial)
    assert weekly.last_week(NOW) == START
    assert weekly.last_week(NOW - timedelta(seconds=1)) == START - timedelta(days=7)
    assert not weekly.run_week(START, now=NOW)["discovered"]
    assert weekly.run_week(START, scheduled=True, now=NOW)["status"] == "waiting"
    assert not Entry.query.count()
    weekly.run_week(START, scheduled=True, now=NOW + timedelta(hours=12))
    assert weekly.run_week(START, scheduled=True, now=NOW + timedelta(days=1))["partial_discovery"]
    assert Entry.query.count() == 1


def test_daily_regional_batch_exact_match_and_replay(app, monkeypatch):
    """两地同语只核一次身份，两种热度指标分开保存。"""
    calls = []
    monkeypatch.setattr(regions, "REGIONS", {"GB": "United Kingdom", "US": "United States"})
    monkeypatch.setattr(regions, "read_region", lambda r: [("Kite 1", "200+", None)])
    monkeypatch.setattr(regions, "lookup_titles", lambda lang, terms: calls.append((lang, terms)) or {"Kite 1": candidate(1)})
    regions.collect_regions()
    regions.collect_regions()
    assert calls == [("en", ["Kite 1"])]
    assert regions.RegionDay.query.count() == 2 and Entry.query.count() == 1 and not Trend.query.count()
    assert db.session.get(Entry, "q1").details["article_titles"] == {"en": "Kite 1"}


def test_three_view_publication_and_tampering(app):
    """图库不在公开静态目录，逐角人工审核、文件复验后才展示。"""
    paths = []
    app.config["AI_MODERATION_ADAPTER"] = lambda payload, assets: paths.append(assets) or True
    root = private_root()
    root.mkdir()
    views = []
    for angle, color in zip(("front", "side", "back"), ("red", "green", "blue")):
        file = root / f"{angle}.png"
        Image.new("RGB", (128, 128), color).save(file)
        views.append(dict(angle=angle, path=file.name, kind="creator", version="v1", slug="q5",
                          sha256=sha256(file.read_bytes()).hexdigest(), subject="character", credit="Kite",
                          source="https://example.org/art", rights="CC0-1.0", permission_url="https://example.org/cc"))
    (root / "q5.json").write_text(json.dumps(dict(slug="q5", version="v1", views=views)))
    weekly.run_week(START, now=NOW)
    assert len(paths[0]) == 3
    row = WikiRevision.query.filter_by(entry_slug="q5").one()
    url = "/memes/zh/plates/q5/front/" + views[0]["sha256"] + "/"
    client, anon = reviewer(app), app.test_client()
    assert anon.get(url).status_code == 404
    assert client.get(url + "?revision=" + str(row.id)).status_code == 200
    original = (root / "front.png").read_bytes()
    (root / "front.png").write_bytes(b"wrong")
    assert approve(client, row).status_code == 409
    (root / "front.png").write_bytes(original)
    assert approve(client, row).status_code == 302
    assert anon.get(url).data == original
    assert "三视图" in anon.get("/memes/zh/wiki/q5/").text
    (root / "front.png").write_bytes(b"changed")
    assert anon.get(url).status_code == 404


def test_backlog_can_use_next_budget_and_published_chart_is_unchanged(app, monkeypatch):
    """上周未获额度的两个条目可续审，已通过的草稿不二次花费。"""
    app.config["AI_MODERATION_ADAPTER"] = lambda data, paths: True
    assert weekly.run_week(START, now=NOW)["screens"] == 3
    monkeypatch.setattr(weekly, "discover_week", lambda *a, **kw: sample())
    later = weekly.run_week(START + timedelta(days=7), now=NOW + timedelta(days=7))
    assert later["screens"] == 2
    assert [d["slug"] for d in later["drafts"]] == ["q2", "q1"]
    assert WikiRevision.query.count() == 5 and Trend.query.count() == 10
    page = app.test_client().get("/memes/zh/wiki/q2/").text
    assert "维基百科阅读量" in page and page.count("<time datetime=") == 7

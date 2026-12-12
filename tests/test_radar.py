"""核对多源榜、冻结期次、外部证据、图源巡检与审核留痕。"""

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256

import pytest

from museum import create_app
from museum.models import Entry, User, db
from museum.regions import RegionDay
from museum.trends import Trend
from museum import radar

WEEK_1 = date(2026, 6, 1)
WEEK_2 = date(2026, 6, 8)
STAMP = datetime(2026, 6, 15, 12, tzinfo=timezone.utc)


@pytest.fixture
def app(tmp_path):
    """建立隔离馆藏、两期 Wiki 数据和一个多语地区榜样本。"""
    site = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "test",
                       "SQLALCHEMY_DATABASE_URI": "sqlite://", "PUBLIC_ORIGIN": "https://museum.example"})
    with site.app_context():
        db.create_all()
        moderator = User(handle="radar-reviewer", role="moderator", password_hash="!")
        db.session.add(moderator)
        for index, slug in enumerate(("alpha", "beta", "template")):
            kind = "template" if slug == "template" else "character"
            db.session.add(Entry(slug=slug, kind=kind, status="basic",
                names={"en": slug.title(), "zh": ("甲" if index == 0 else "乙" if index == 1 else "模板")},
                summaries={}, sources=[], details={"qid": f"Q{index + 1}",
                    "article_titles": {"en": slug.title(), "zh": f"条目{index + 1}"}}))
        db.session.flush()
        values = {"alpha": (100, 400), "beta": (200, 300), "template": (100, 200)}
        for slug, (prior, current) in values.items():
            for locale in ("en", "zh"):
                for week, views, previous in ((WEEK_1, prior, None), (WEEK_2, current, prior)):
                    start = week.strftime("%Y%m%d")
                    end = (week + timedelta(days=6)).strftime("%Y%m%d")
                    db.session.add(Trend(region="global", locale=locale, slug=slug,
                        page_title=slug.title(), week_start=week, week_end=week + timedelta(days=6),
                        views=views, daily_views=[{"date": start, "views": views}],
                        previous_views=previous,
                        change_pct=((views - previous) / previous * 100) if previous else None,
                        source_url=f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{locale}.wikipedia/all-access/user/{slug}/daily/{start}/{end}",
                        observed_at=STAMP))
        db.session.add(RegionDay(region="US", day=WEEK_2 + timedelta(days=1), observed=STAMP,
            checked=3, items=[{"slug": "alpha", "position": 1}, {"slug": "beta", "position": 2},
                              {"slug": "template", "position": 3}]))
        db.session.commit()
        yield site


def _login(client, user_id):
    """设置仅供本地测试使用的审核会话与 CSRF 令牌。"""
    with client.session_transaction() as session:
        session.update(uid=user_id, csrf="test-csrf")


def test_all_board_routes_render_server_images_and_keep_legacy_chart(app):
    """四种新榜均服务端渲染，既有周榜仍可访问。"""
    client = app.test_client()
    for board in ("global", "rising", "memes", "classic"):
        response = client.get(f"/memes/zh/rankings/{board}/")
        assert response.status_code == 200
        assert "/memes/static/rankings/board.svg" in response.text
        assert "<img" in response.text
    assert client.get("/memes/zh/").status_code == 200
    global_page = client.get("/memes/zh/rankings/global/").text
    assert "Google Trends" in global_page
    assert "已冻结周榜" not in global_page
    assert client.get("/memes/static/rankings/board.svg").status_code == 200


def test_six_dimension_composite_requires_two_independent_families(app):
    """Wiki 衍生维度不虚增独立源；搜索 RSS 可作为第二个来源家族。"""
    with app.app_context():
        result = radar._ranking_data("global")
        assert result["fallback"] is False
        assert len(result["rows"]) == 3
        row = next(item for item in result["rows"] if item["slug"] == "alpha")
        assert set(row["signals"]) == {"encyclopedia", "search", "growth", "cross_cultural"}
        assert set(row["independent_families"]) == {"google-trends", "wikimedia"}
        assert row["score_weight_total"] == 65
        assert row["signals"]["cross_cultural"]["raw"]["proxy_only"] is True


def test_non_wiki_evidence_is_moderated_and_published_ranks_freeze(app):
    """公开补证进入审核后才参与新快照，已发布周的原分数不会变。"""
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf"] = "test-csrf"
    form = {"csrf_token": "test-csrf", "slug": "alpha", "source_kind": "public-dissemination",
            "source_title": "Public weekly ranking", "source_url": "https://signals.example/public/alpha",
            "metric_label": "weekly posts", "scope": "global", "observed_on": "2026-06-09",
            "metric_value": "91", "note": "Public source sample"}
    response = client.post("/memes/zh/rankings/evidence/", data=form)
    assert response.status_code == 302
    row = radar.RadarEvidence.query.one()
    assert row.status == "pending" and row.source_host == "signals.example"
    assert client.get("/memes/zh/review/radar-evidence/").status_code == 403
    assert radar.publish_weekly_rankings() == 8
    frozen_before_supplement = [(item["slug"], item["value"]) for item in
                                radar._published_ranking_data("global", WEEK_2.isoformat())["rows"]]
    reviewer_id = User.query.filter_by(handle="radar-reviewer").one().id
    _login(client, reviewer_id)
    queue = client.get("/memes/zh/review/radar-evidence/")
    assert queue.status_code == 200 and "Public weekly ranking" in queue.text
    assert client.post("/memes/zh/review/radar-evidence/", data={"csrf_token": "test-csrf",
        "evidence_id": row.id, "action": "approve", "review_note": "Checked original page"}).status_code == 302
    db.session.refresh(row)
    assert row.status == "approved" and row.reviewed_by == reviewer_id and row.reviewed_at is not None

    # 同来源在同一日期覆盖另外两条档案，构成可比较的公开传播维度。
    for slug, value in (("beta", 64), ("template", 35)):
        digest = sha256(f"{slug}-public-signal".encode()).hexdigest()
        db.session.add(radar.RadarEvidence(slug=slug, source_kind="public-dissemination",
            source_host="signals.example", source_title="Public weekly ranking",
            source_url=f"https://signals.example/public/{slug}", metric_label="weekly posts", scope="global",
            observed_on=date(2026, 6, 9), metric_value=value, digest=digest, status="approved",
            reviewed_by=reviewer_id, reviewed_at=STAMP))
    db.session.commit()
    before = radar._ranking_data("global", WEEK_2.isoformat())
    assert before["fallback"] is False
    assert all("public_dissemination" in item["signals"] for item in before["rows"])
    snapshot = radar._published_ranking_data("global", WEEK_2.isoformat())
    frozen = [(item["slug"], item["value"]) for item in snapshot["rows"]]
    assert snapshot["published"] is True
    assert frozen == frozen_before_supplement
    assert [(item["slug"], item["value"]) for item in before["rows"]] != frozen
    assert radar.publish_weekly_rankings() == 0
    assert [(item["slug"], item["value"]) for item in
            radar._published_ranking_data("global", WEEK_2.isoformat())["rows"]] == frozen

    # 隐藏/撤展档案不再从冻结快照泄露，也不会破坏公开页面。
    db.session.get(Entry, "alpha").status = "pending"
    db.session.commit()
    hidden = radar._published_ranking_data("global", WEEK_2.isoformat())
    assert "alpha" not in {item["slug"] for item in hidden["rows"]}
    page = client.get(f"/memes/zh/rankings/global/{WEEK_2.isoformat()}/")
    assert page.status_code == 200 and "Alpha" not in page.text


class _Response:
    """提供小型本地 HTTP 响应替身。"""

    def __init__(self, body, content_type):
        """设置响应状态、内容类型及字节正文。"""
        self.status_code = 200
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body))}
        self.body = body

    def iter_content(self, chunk_size):
        """按单块返回本测试响应。"""
        yield self.body

    def close(self):
        """兼容生产客户端的连接关闭。"""


def test_weekly_image_audit_checks_fingerprint_og_and_zero_cost_budget(app, monkeypatch):
    """自动巡检核对真实字节和公网 OG，并将两次免费调用入账。"""
    image = b"verified-image-bytes"
    image_url = "https://www.nailoong.com/_ipx/q_85/img/business/nl_base_3d.png"
    with app.app_context():
        entry = Entry(slug="cover-test", kind="character", status="basic", names={"en": "Cover Test"},
            details={"qid": "Q99", "catalog_hero": {"src": image_url, "reviewed_media_sha256": sha256(image).hexdigest()}})
        db.session.add(entry)
        db.session.commit()
        assert radar.ensure_weekly_image_jobs(date(2026, 12, 7)) == 1
        expected_page = "https://museum.example/memes/en/wiki/cover-test/"
        html = f'<html><meta property="og:image" content="{image_url}"></html>'.encode()
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            return _Response(image, "image/png") if url == image_url else _Response(html, "text/html")

        monkeypatch.setattr(radar.requests, "get", fake_get)
        result = radar.run_due_jobs(max_jobs=5, http_budget=2)
        audit = radar.RadarImageAudit.query.filter_by(slug="cover-test").one()
        job = radar.RadarJob.query.filter_by(dedupe_key=f"image-audit:2026-12-07:cover-test").one()
        ledger = radar.RadarCall.query.filter_by(job_id=job.id).all()
        assert calls == [image_url, expected_page]
        assert (audit.source_state, audit.public_state, audit.actual_sha256) == ("ok", "match", sha256(image).hexdigest())
        assert job.status == "done" and len(ledger) == 2 and sum(item.units for item in ledger) == 2
        assert sum(item.cost_usd for item in ledger) == 0
        assert result["http_calls"] == 2


def test_image_audit_failure_creates_human_backfill_and_visual_review_identity(app):
    """坏指纹进入补图队列；CLI 视觉判断保留审核人及时间。"""
    from museum.cover_queue import CoverReview, _apply

    with app.app_context():
        entry = db.session.get(Entry, "alpha")
        entry.details = {"qid": "Q1", "discovery": {"title": "source"}}
        row = CoverReview(slug="alpha", qid="Q1", week=WEEK_2, state="inspect",
                          candidate={"image": "https://example.org/unverified.png"})
        db.session.add(row)
        db.session.commit()
        digest = row.digest()
        _apply(row, entry, {"qid": "Q1", "digest": digest, "note": "No usable image yet",
                            "decision": "missing", "reviewer": "visual-reviewer"})
        db.session.commit()
        audit = radar.VisualReviewAudit.query.filter_by(slug="alpha").one()
        assert audit.reviewer_identity == "visual-reviewer"
        assert audit.reviewed_at.tzinfo is not None or audit.reviewed_at is not None
        assert audit.decision == "missing"



def test_signal_calls_do_not_exhaust_image_queue(app):
    """同日热榜采集 188 次、核图 40 次后，巡检应能继续用完每日剩余 8 次。"""
    with app.app_context():
        db.session.add_all([
            radar.RadarCall(operation="signal_capture", provider="news", units=188, outcome="ok"),
            radar.RadarCall(operation="image_hash", provider="test", units=40, outcome="ok"),
        ])
        db.session.commit()
        status = radar._status_payload()
        assert status["calls_today"] == 40 and status["signal_calls_this_week"] == 188
        assert status["call_budget_remaining"] == radar.run_due_jobs()["http_budget_remaining"] == 8

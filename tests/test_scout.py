"""榜单抓取、身份校验、图片审批和周次重试的离线回归。"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json

from PIL import Image
import pytest

from museum import create_app, LOCALES, scout
from museum.models import db, Entry
from museum.visual_proof import apply_proof


@pytest.fixture
def app(tmp_path):
    """通过独立内存数据库隔离真实网络和凭据。"""
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "DATA_DIR": str(tmp_path),
                      "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    with app.app_context():
        db.create_all()
        yield app


STAMP = datetime(2026, 12, 12, 17, tzinfo=timezone.utc)


def stage(monkeypatch):
    """复用登记表构造模拟接口，不把测试数字写入馆藏。"""
    board = {r["external"]: dict(rank=i, name=r["names"]["en"], src=r["src"])
             for i,r in enumerate(scout.catalogue(),1) if r["kind"] == "template"}
    monkeypatch.setattr(scout, "template_chart", lambda: board)
    monkeypatch.setattr(scout, "character_signals", lambda items, week: {
        r["external"]: {"views": 50, "title": "Wikipedia (EN)", "url": "https://en.wikipedia.org/",
                        "date": "2026-12-06", "start": "2026-11-30"} for r in items})
    return board


def test_closed_permissions_and_public_seo(app, monkeypatch):
    """验证重复执行不产生第二份档案，六条七语标题、出典、OG 与图谱路径都可读。"""
    stage(monkeypatch)
    monkeypatch.setattr(scout, "verify_media", lambda record, **kwargs: True)
    assert scout.scout(STAMP)["complete"]
    assert scout.scout(STAMP)["reused"]
    assert Entry.query.count() == 6
    client = app.test_client()
    for entry in Entry.query:
        assert entry.status == "basic" and not entry.details["allow_ai"] and not entry.details["allow_remix"]
        for lang in LOCALES:
            page = client.get(f"/memes/{lang}/wiki/{entry.slug}/")
            html = page.get_data(as_text=True)
            assert page.status_code == 200 and entry.details["catalog_hero"]["src"] in html
            assert 'property="og:image" content="'+entry.details["catalog_hero"]["src"]+'"' in html
            assert entry.sources[0]["url"] in html and 'type="application/ld+json"' in html
    assert "/memes/zh/wiki/roronoa-zoro/" in client.get("/memes/zh/wiki/monkey-d-luffy/").get_data(as_text=True)


def test_conflict_drift_and_retries(app, monkeypatch):
    """任一来源异常时保留其他合格记录，错名、同名私稿和被替换图源禁止自动通过。"""
    board = stage(monkeypatch)
    db.session.add(Entry(slug="my-private-entry", names={"en":"Two Buttons"}, status="pending"))
    board["131940431"]["src"] = "https://example.org/image.jpg"
    monkeypatch.setattr(scout, "verify_media", lambda record, **kwargs: record["slug"] != "this-is-fine")
    monkeypatch.setattr(scout, "character_signals", lambda items, week: {})
    result = scout.scout(STAMP)
    assert result["outcomes"]["two-buttons"]["state"] == "conflict"
    assert result["outcomes"]["grus-plan"]["state"] == "source-changed"
    assert result["outcomes"]["this-is-fine"]["state"] == "image-mismatch"
    assert result["outcomes"]["mocking-spongebob"]["state"] == "new"
    assert not result["complete"] and scout.scout(STAMP+timedelta(hours=2))["reused"]
    assert scout.scout(STAMP+timedelta(hours=6))["attempts"] == 2
    assert scout.scout(STAMP+timedelta(hours=12))["attempts"] == 3
    assert scout.scout(STAMP+timedelta(hours=18))["reused"]


def test_unregistered_images_and_identity(app, monkeypatch):
    """只有已核对模型、原图、时间与虚构身份的模板才可创建基础页，拒绝重复回执。"""
    image = BytesIO()
    Image.new("RGB", (160, 160), "blue").save(image, format="JPEG")
    raw = image.getvalue()
    monkeypatch.setattr(scout, "template_chart", lambda: {"191": {"rank":1, "name":"Moon Post",
                                                                  "src":"https://i.imgflip.com/moon1.jpg"}})
    monkeypatch.setattr(scout, "character_signals", lambda records, week: {})
    monkeypatch.setattr(scout, "_bounded_get", lambda *a: (raw,"image/jpeg"))
    item = scout.scout(STAMP)["review"][0]
    receipt = {**item, "source":"https://knowyourmeme.com/memes/moon-post", "decision":"verified",
               "note":"虚构图示测试用例，非真实来源", "sha256":sha256(raw).hexdigest(), "model":"gemini-test",
               "visual_match":True, "searched":True, "fictional":True, "safe":True, "established":True, "real_person":False}
    row = scout.ScoutRun.query.one()
    for bad in ({"digest":"bad"}, {"sha256":"different"}, {"real_person":True}, {"visual_match":False},
                {"safe":False}, {"source":"http://127.0.0.1/"}, {"model":"other"}):
        with pytest.raises(ValueError):
            scout.assess(row,{**receipt, **bad})
    assert Entry.query.count() == 0
    assert scout.assess(row,receipt)["outcome"] == "new"
    assert Entry.query.one().status == "basic"
    with pytest.raises(ValueError):
        scout.assess(row,receipt)


def test_original_hash_preserves_editor_change(app):
    """旧物件与编辑修改隔离，只有精确匹配才登记基线。"""
    for rec in json.loads((scout.DATA/"original-baselines.json").read_text()):
        source = "/memes/static/other.png" if rec["slug"]=="wolffy" else rec["src"]
        db.session.add(Entry(slug=rec["slug"],status="basic",details={"catalog_hero":{"src":source}}))
    db.session.commit()
    assert len(apply_proof()) == 8 and apply_proof() == {}
    assert "reviewed_media_sha256" not in db.session.get(Entry,"wolffy").details["catalog_hero"]

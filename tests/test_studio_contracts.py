"""覆盖创作工厂的权限快照、可恢复工程、导出事件与 GIF 输入边界。"""

import base64
import io
from pathlib import Path

import pytest

from museum import create_app
from museum.models import Entry, User, Work, db
from museum.studio import seed_exhibit


@pytest.fixture()
def app(tmp_path):
    """建立隔离的工作室数据库与馆方原创起始作品。"""
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "studio-contract-test-secret",
        "DATA_DIR": str(tmp_path),
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'studio-contract.sqlite'}",
        "PUBLIC_ORIGIN": "https://museum.test",
    })
    with application.app_context():
        db.create_all()
        seed_exhibit(db, Entry, Work, User)
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


def _csrf_client(app):
    """建立带有有效请求令牌的测试客户端。"""
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf"] = "studio-token"
    return client, {"X-CSRF-Token": "studio-token"}


def _png_data_url():
    """生成无需外部文件的微型 PNG 预审样本。"""
    pytest.importorskip("PIL")
    from PIL import Image
    output = io.BytesIO()
    Image.new("RGB", (20, 20), "#9ddfc5").save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def test_studio_exposes_recovery_timeline_and_explicit_rights_snapshot(app):
    """工厂页面显示本地恢复、时间轴和独立授权状态。"""
    page = app.test_client().get("/memes/zh/studio/?work=signal-moth-lost-frequency").get_data(as_text=True)
    assert 'id="save-project"' in page
    assert 'id="restore-project"' in page
    assert 'id="project-input"' in page
    assert 'id="timeline-track"' in page
    assert 'id="allow-ai" disabled' in page
    assert 'data-source-remix="true"' in page
    assert 'data-source-ai="false"' in page


def test_studio_submits_source_permission_and_emits_successful_export_event():
    """导出事件携带源作品永久标识，投稿草稿保留授权快照。"""
    root = Path(__file__).resolve().parents[1]
    script = (root / "museum/static/studio.js").read_text()
    assert "new CustomEvent('museum:export', { detail: root.dataset.selected })" in script
    assert "emitExport(); status(labels.gif_saved)" in script
    assert "sessionStorage.setItem('museum:studio-work'" in script
    assert "source_allow_remix: root.dataset.sourceRemix === 'true'" in script
    assert "source_allow_ai: root.dataset.sourceAi === 'true'" in script
    assert "source_allow_story: root.dataset.sourceStory === 'true'" in script


def test_real_person_entry_cannot_become_a_studio_source_even_if_database_flags_are_loose(app):
    """真人档案不会因作品或旧记录放宽改编字段而进入画布。"""
    with app.app_context():
        owner = User.query.filter_by(handle="museum-ateliers").one()
        person = Entry(slug="distracted-boyfriend", kind="character", status="published",
                       names={"en": "Real-person template"}, summaries={},
                       details={"allow_remix": True, "allow_ai": True, "depicts_real_people": True}, sources=[])
        db.session.add(person)
        db.session.flush()
        db.session.add(Work(slug="real-person-remix", entry_slug=person.slug, title="Loose old permission",
                            body="Must not enter the editor.", language="en", author_id=owner.id,
                            media_path="/memes/static/exhibits/signal-moth-lost-frequency.png",
                            license="CC-BY-4.0", allow_remix=True, allow_ai=True, allow_story=True,
                            status="published", kind="image"))
        db.session.commit()
    assert app.test_client().get("/memes/en/studio/?work=real-person-remix").status_code == 404


def test_ai_permission_is_rechecked_against_current_entry_snapshot(app):
    """即使浏览器勾选 AI，服务端也只按角色当前授权快照执行。"""
    client, headers = _csrf_client(app)
    source = _png_data_url()
    app.config["STUDIO_AI_CREATOR"] = lambda **_kwargs: source
    app.config["STUDIO_AI_PREFLIGHT"] = lambda **_kwargs: {"approved": True, "image": source}
    with app.app_context():
        owner = User.query.filter_by(handle="museum-ateliers").one()
        db.session.add(Work(slug="signal-moth-ai-candidate", entry_slug="signal-moth", title="AI candidate",
                            body="Approved raster source.", language="en", author_id=owner.id,
                            media_path="/memes/static/exhibits/signal-moth-lost-frequency.png",
                            license="CC-BY-4.0", allow_remix=True, allow_ai=True, allow_story=True,
                            status="published", kind="image"))
        db.session.commit()
    payload = {"source_slug": "signal-moth-ai-candidate", "source_permission": True,
               "allow_ai": True, "prompt": "A gentle lamp variation"}
    denied = client.post("/memes/api/studio/ai", json=payload, headers=headers)
    assert denied.status_code == 403
    with app.app_context():
        entry = db.session.get(Entry, "signal-moth")
        entry.details = {**entry.details, "allow_ai": True}
        db.session.commit()
    allowed = client.post("/memes/api/studio/ai", json=payload, headers=headers)
    assert allowed.status_code == 200
    assert allowed.json["image"] == source


def test_upload_preflight_requires_source_permission_before_review(app):
    """未确认来源权利时，图片不会进入预审或编辑画布。"""
    client, headers = _csrf_client(app)
    response = client.post("/memes/api/studio/preflight-image",
                           json={"image": _png_data_url(), "source_permission": False}, headers=headers)
    assert response.status_code == 403


def test_gif_export_rejects_bad_frame_payload_and_excess_frame_count(app):
    """GIF 接口拒绝无效帧与超出时间轴上限的帧数。"""
    pytest.importorskip("PIL")
    client, headers = _csrf_client(app)
    invalid = client.post("/memes/api/studio/gif", json={"frames": ["data:image/png;base64,!!!!"] * 2}, headers=headers)
    too_many = client.post("/memes/api/studio/gif", json={"frames": ["data:image/png;base64,AA=="] * 13}, headers=headers)
    assert invalid.status_code == 400
    assert too_many.status_code == 400

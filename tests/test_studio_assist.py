"""覆盖本地 AI 辅助的单独授权、角色简介和浏览器模型入口。"""

from pathlib import Path

import pytest

from museum import create_app
from museum.models import Entry, User, Work, db
from museum.frog import cover_for
from museum.assist import seed_ai_assist_exhibit
from museum.studio import seed_exhibit


@pytest.fixture()
def app(tmp_path):
    """建立隔离数据库并种入馆方原创 AI 示范素材。"""
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "studio-assist-contract-test-secret",
        "DATA_DIR": str(tmp_path),
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'studio-assist.sqlite'}",
        "PUBLIC_ORIGIN": "https://museum.test",
    })
    with application.app_context():
        db.create_all()
        seed_exhibit(db, Entry, Work, User)
        seed_ai_assist_exhibit(db, Entry, Work, User)
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


def _client(app):
    """建立带有有效请求令牌的测试客户端。"""
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf"] = "studio-assist-token"
    return client, {"X-CSRF-Token": "studio-assist-token"}


def test_ai_demo_is_local_explicitly_licensed_and_seven_language(app):
    """原创非人素材拥有独立 AI 授权，既有 Signal Moth 权限不被放宽。"""
    with app.app_context():
        demo = db.session.get(Entry, "orbit-wisp")
        signal = db.session.get(Entry, "signal-moth")
        assert set(demo.summaries) == {"en", "zh", "es", "pt", "fr", "ja", "ko"}
        assert demo.details["license"] == "CC0-1.0"
        assert demo.details["media_path"] == "/memes/static/atelier-ai/orbit-wisp.svg"
        assert cover_for(demo) == demo.details["media_path"]
        assert demo.details["ai_assistance_license"] == "Museum Atelier Local AI Assistance Grant v1"
        assert demo.details["allow_ai"] is True
        assert demo.sources[0]["title"]
        assert "label" not in demo.sources[0]
        assert signal.details["allow_ai"] is False

    client = app.test_client()
    page = client.get("/memes/zh/studio/?work=orbit-wisp-local-ai").get_data(as_text=True)
    assert 'data-ai-allowed="true"' in page
    assert 'data-assist-model-url="/memes/static/atelier-ai/model.json"' in page
    assert "馆方另行明确授权" in page
    assert 'id="ai-assist"' in page
    assert 'id="assist-clear">清空</button>' in page
    for lang in ("en", "zh", "es", "pt", "fr", "ko", "ja"):
        localized = client.get(f"/memes/{lang}/studio/?work=orbit-wisp-local-ai")
        assert localized.status_code == 200
        assert b"built-in method" not in localized.data
        assert b'id="assist-rights"' in localized.data
    assert client.get("/memes/static/atelier-ai/model.json").status_code == 200

    signal_page = client.get("/memes/zh/studio/?work=signal-moth-lost-frequency").get_data(as_text=True)
    assert 'data-source-ai="false"' in signal_page
    assert 'id="allow-ai" disabled' in signal_page


def test_local_assist_authorization_requires_explicit_consent_and_live_license(app):
    """服务端按当前公开记录复核来源、AI 授权和用户单独同意。"""
    client, headers = _client(app)
    base = {"source_slug": "orbit-wisp-local-ai", "source_permission": True, "allow_ai": True, "consent": True}
    assert client.post("/memes/api/studio/assist-authorize", json={**base, "consent": False}, headers=headers).status_code == 403
    assert client.post("/memes/api/studio/assist-authorize", json={**base, "source_slug": "signal-moth-lost-frequency"}, headers=headers).status_code == 403
    allowed = client.post("/memes/api/studio/assist-authorize", json=base, headers=headers)
    assert allowed.status_code == 200
    assert allowed.json == {"allowed": True, "engine": "browser-local-tfidf-v1", "image_generation": False}

    with app.app_context():
        demo = db.session.get(Entry, "orbit-wisp")
        demo.details = {**demo.details, "allow_ai": False}
        db.session.commit()
    assert client.post("/memes/api/studio/assist-authorize", json=base, headers=headers).status_code == 403


def test_local_model_has_no_remote_provider_or_image_generation_claim():
    """模型文件描述本地意图匹配和安全固定文案，不宣称图像生成。"""
    root = Path(__file__).resolve().parents[1]
    model = (root / "museum/static/atelier-ai/model.json").read_text()
    script = (root / "museum/static/studio.js").read_text()
    assert '"engine": "local-tfidf-intent-v1"' in model
    assert 'does not generate an image' in model
    assert "source_slug: sourceSlug, source_permission: true, allow_ai: true, consent: true" in script
    assert "prompt remains in this browser" in script

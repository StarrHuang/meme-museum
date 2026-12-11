"""创作工厂、导出端点及原创馆藏的回归覆盖。"""

import base64
import io

import pytest

from museum import create_app
from museum.models import db, Entry, User, Work
from museum.studio import seed_exhibit


@pytest.fixture()
def app(tmp_path):
    """建立隔离的 SQLite 博物馆应用。"""
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "studio-test-secret",
        "DATA_DIR": str(tmp_path),
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'studio.sqlite'}",
        "PUBLIC_ORIGIN": "https://museum.test",
    })
    with application.app_context():
        db.create_all()
        seed_exhibit(db, Entry, Work, User)
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()


def test_studio_page_supports_all_seven_languages_and_work_selection(app):
    client = app.test_client()
    for lang in ("en", "zh", "es", "pt", "fr", "ja", "ko"):
        response = client.get(f"/memes/{lang}/studio/?work=signal-moth-night-post")
        assert response.status_code == 200
        assert b"studio-canvas" in response.data
        assert b"signal-moth-model-sheet.svg" in response.data


def test_seed_is_repeatable_and_exposes_original_remix_permissions(app):
    with app.app_context():
        seed_exhibit(db, Entry, Work, User)
        assert Entry.query.count() == 1
        assert Work.query.count() == 2
        character = db.session.get(Entry, "signal-moth")
        assert character.details["allow_remix"] is True
        assert character.details["allow_story"] is True
        assert character.details["allow_ai"] is False
        assert "model-sheet.svg" in character.details["en"]
        assert User.query.filter_by(handle="museum-ateliers").one().role == "museum"


def test_gif_export_validates_frames_and_returns_animation(app):
    pytest.importorskip("PIL")
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), "#e89068").save(buffer, format="PNG")
    frame = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    buffer_two = io.BytesIO()
    Image.new("RGB", (16, 16), "#85d4bd").save(buffer_two, format="PNG")
    frame_two = "data:image/png;base64," + base64.b64encode(buffer_two.getvalue()).decode("ascii")
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf"] = "token"
    assert client.post("/memes/api/studio/gif", json={"frames": [frame]}, headers={"X-CSRF-Token": "token"}).status_code == 400
    response = client.post("/memes/api/studio/gif", json={"frames": [frame, frame_two]}, headers={"X-CSRF-Token": "token"})
    assert response.status_code == 200
    assert response.mimetype == "image/gif"
    assert response.data.startswith(b"GIF89a")
    assert Image.open(io.BytesIO(response.data)).n_frames == 2
    oversized = "data:image/png;base64," + "A" * 2_800_001
    limited = client.post("/memes/api/studio/gif", json={"frames": [oversized, oversized]}, headers={"X-CSRF-Token": "token"})
    assert limited.status_code == 413


def test_ai_creation_requires_server_config_and_explicit_permissions(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf"] = "token"
    headers = {"X-CSRF-Token": "token"}
    response = client.post("/memes/api/studio/ai", json={"image": "data:image/png;base64,AAAA", "source_permission": True, "allow_ai": True}, headers=headers)
    assert response.status_code == 503
    app.config["STUDIO_AI_CREATOR"] = lambda **kwargs: kwargs["image_data_url"]
    denied = client.post("/memes/api/studio/ai", json={"image": "data:image/png;base64,AAAA", "source_permission": True, "allow_ai": False}, headers=headers)
    assert denied.status_code == 403
    published_denied = client.post("/memes/api/studio/ai", json={"image": "data:image/png;base64,AAAA", "source_slug": "signal-moth-lost-frequency", "source_permission": True, "allow_ai": True}, headers=headers)
    assert published_denied.status_code == 403


def test_uploaded_image_fails_closed_until_internal_review_returns_clean_raster(app):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (18, 18), "#82d3b5").save(buffer, format="PNG")
    image = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf"] = "token"
    headers = {"X-CSRF-Token": "token"}
    payload = {"image": image, "source_permission": True}
    assert client.post("/memes/api/studio/preflight-image", json=payload, headers=headers).status_code == 503
    app.config["STUDIO_AI_PREFLIGHT"] = lambda **_kwargs: {"approved": False}
    assert client.post("/memes/api/studio/preflight-image", json=payload, headers=headers).status_code == 422
    app.config["STUDIO_AI_PREFLIGHT"] = lambda image_data_url, **_kwargs: {"approved": True, "image": image_data_url}
    response = client.post("/memes/api/studio/preflight-image", json=payload, headers=headers)
    assert response.status_code == 200
    assert response.json["image"] == image


def test_seeded_entry_and_works_are_public_and_have_direct_art_urls(app):
    client = app.test_client()
    character = client.get("/memes/en/wiki/signal-moth/")
    artwork = client.get("/memes/en/works/signal-moth-lost-frequency/")
    model_sheet = client.get("/memes/static/exhibits/signal-moth-model-sheet.svg")
    assert character.status_code == artwork.status_code == model_sheet.status_code == 200
    assert b"/memes/static/exhibits/signal-moth-model-sheet.svg" in character.data
    assert b"/memes/static/exhibits/signal-moth-lost-frequency.svg" in artwork.data
    assert b"FRONT / LISTENER" in model_sheet.data


def test_published_user_work_is_available_as_a_remix_starting_point(app):
    with app.app_context():
        owner = User.query.filter_by(handle="museum-ateliers").one()
        db.session.add(Work(slug="community-moth-note", entry_slug="signal-moth", title="Community Moth Note",
                            body="A community remix.", language="en", author_id=owner.id,
                            media_path="/memes/en/media/sample-asset/", license="CC-BY-4.0",
                            allow_remix=True, allow_ai=False, allow_story=True, status="published", kind="image"))
        db.session.commit()
    response = app.test_client().get("/memes/en/studio/?work=community-moth-note")
    assert response.status_code == 200
    assert b"data-work=\"community-moth-note\"" in response.data
    assert b"Community Moth Note" in response.data


def test_all_public_remixable_character_works_are_listed(app):
    with app.app_context():
        owner = User.query.filter_by(handle="museum-ateliers").one()
        db.session.add(Entry(slug="blue-comet", kind="character", status="published", names={"en": "Blue Comet"},
                             summaries={}, details={"license": "CC-BY-4.0", "allow_remix": True, "allow_ai": False, "allow_story": True}, sources=[]))
        db.session.flush()
        db.session.add(Work(slug="blue-comet-wave", entry_slug="blue-comet", title="A New Wave", body="A community asset.",
                            language="en", author_id=owner.id, media_path="/memes/en/media/00000000-0000-0000-0000-000000000001/",
                            license="CC-BY-4.0", allow_remix=True, allow_ai=False, allow_story=True, status="published", kind="image"))
        db.session.commit()
    page = app.test_client().get("/memes/en/studio/")
    detail = app.test_client().get("/memes/en/studio/?work=blue-comet-wave")
    assert b"blue-comet-wave" in page.data
    assert detail.status_code == 200
    assert b"data-entry-slug=\"blue-comet\"" in detail.data


def test_http_ai_provider_receives_only_server_loaded_permitted_work(app, monkeypatch, tmp_path):
    from museum import studio as studio_module
    from museum.community import CommunityAsset, CommunitySubmission
    from PIL import Image

    output = io.BytesIO()
    Image.new("RGB", (20, 20), "#a9e9d4").save(output, format="PNG")
    output_url = "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    captured = {}

    class FakeResponse:
        def __init__(self, mode):
            self.mode = mode
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def read(self, _limit):
            result = {"image": output_url} if self.mode == "generate" else {"approved": True, "image": output_url}
            return __import__("json").dumps(result).encode()

    def fake_urlopen(req, timeout):
        body = __import__("json").loads(req.data)
        captured.setdefault("calls", []).append(body["mode"])
        captured.setdefault("bodies", {})[body["mode"]] = body
        captured.update({"url": req.full_url, "authorization": req.headers.get("Authorization"), "body": body, "timeout": timeout})
        return FakeResponse(body["mode"])

    source = io.BytesIO()
    Image.new("RGB", (24, 24), "#f0ca77").save(source, format="PNG")
    source_bytes = source.getvalue()
    source_path = tmp_path / "community" / "quarantine" / "source.png"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_bytes)
    asset_id = "00000000-0000-0000-0000-000000000123"
    with app.app_context():
        entry = db.session.get(Entry, "signal-moth")
        entry.details = {**entry.details, "allow_ai": True}
        owner = User.query.filter_by(handle="museum-ateliers").one()
        submission = CommunitySubmission(submitter_id=owner.id, submission_type="work", payload={})
        db.session.add(submission)
        db.session.flush()
        db.session.add(CommunityAsset(id=asset_id, submission_id=submission.id, stored_name="source.png", mime_type="image/png", role="media", approved=True))
        db.session.add(Work(slug="signal-moth-approved-png", entry_slug="signal-moth", title="Approved PNG", body="Approved source.",
                            language="en", author_id=owner.id, media_path=f"/memes/en/media/{asset_id}/", license="CC-BY-4.0",
                            allow_remix=True, allow_ai=True, allow_story=True, status="published", kind="image"))
        db.session.commit()
    app.config.update(STUDIO_AI_URL="https://internal-ai.test/generate", STUDIO_AI_TOKEN="server-only")
    monkeypatch.setattr(studio_module, "urlopen", fake_urlopen)
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf"] = "token"
    response = client.post("/memes/api/studio/ai", json={"source_slug": "signal-moth-approved-png", "source_permission": True, "allow_ai": True, "prompt": "Make a lantern variation"}, headers={"X-CSRF-Token": "token"})
    assert response.status_code == 200
    assert response.json["image"] == output_url
    assert captured["url"] == "https://internal-ai.test/generate"
    assert captured["authorization"] == "Bearer server-only"
    assert captured["calls"] == ["screen_prompt", "generate", "screen_generated_image"]
    assert captured["body"]["prompt"] == "Make a lantern variation"
    assert captured["bodies"]["generate"]["image"] == "data:image/png;base64," + base64.b64encode(source_bytes).decode("ascii")

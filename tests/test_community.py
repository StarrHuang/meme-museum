"""社区提交、权限链路与媒体隔离测试。"""
from museum import create_app
from museum.community import CommunityAsset, CommunitySubmission
from museum.models import db, Entry, User


def _app(tmp_path, adapter=None):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-only-key",
        "DATA_DIR": str(tmp_path),
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path}/test.db",
        "AI_MODERATION_ADAPTER": adapter,
    })
    with app.app_context():
        db.create_all()
    return app


def _session(client, uid):
    with client.session_transaction() as state:
        state["uid"] = uid
        state["csrf"] = "csrf-test"


def _post_form():
    return {"csrf_token": "csrf-test", "submission_type": "character", "title": "Night Kite",
            "body": "A fictional kite character.", "license": "CC-BY-4.0", "fictional_confirmation": "yes"}


def test_submission_stays_pending_and_requires_human_review(tmp_path):
    app = _app(tmp_path, adapter=lambda payload, image: True)
    with app.app_context():
        user = User(handle="creator", password_hash="unused", role="member")
        db.session.add(user)
        db.session.commit()
        uid = user.id
    client = app.test_client()
    _session(client, uid)
    response = client.post("/memes/en/submit/", data=_post_form())
    assert response.status_code == 302
    with app.app_context():
        item = CommunitySubmission.query.one()
        assert item.status == "pending"
        assert item.ai_status == "passed"
        assert Entry.query.filter_by(slug="night-kite").first() is None


def test_unconfigured_ai_is_fail_closed_and_only_moderator_can_review(tmp_path):
    app = _app(tmp_path)
    with app.app_context():
        user = User(handle="creator", password_hash="unused", role="member")
        db.session.add(user)
        db.session.commit()
        uid = user.id
    client = app.test_client()
    _session(client, uid)
    client.post("/memes/en/submit/", data=_post_form())
    response = client.get("/memes/en/review/")
    assert response.status_code == 403
    with app.app_context():
        item = CommunitySubmission.query.one()
        assert item.status == "ai_blocked"
        assert item.ai_status == "unavailable"
        assert not Entry.query.filter_by(slug="night-kite").first()


def test_only_approved_assets_are_public(tmp_path):
    app = _app(tmp_path)
    with app.app_context():
        user = User(handle="creator", password_hash="unused", role="member")
        db.session.add(user)
        db.session.flush()
        item = CommunitySubmission(submitter_id=user.id, submission_type="character", payload={"title": "x"})
        db.session.add(item)
        db.session.flush()
        asset = CommunityAsset(id="asset-test", submission_id=item.id, stored_name="missing.png", mime_type="image/png")
        db.session.add(asset)
        db.session.commit()
    response = app.test_client().get("/memes/en/media/asset-test/")
    assert response.status_code == 404


def test_owner_wiki_change_is_versioned_after_moderation(tmp_path):
    app = _app(tmp_path, adapter=lambda payload, image: True)
    with app.app_context():
        owner = User(handle="owner", password_hash="unused", role="member")
        moderator = User(handle="mod", password_hash="unused", role="moderator")
        db.session.add_all([owner, moderator])
        db.session.flush()
        entry = Entry(slug="old-kite", kind="character", status="published", names={"en": "Old Kite"},
                      summaries={"en": "An old summary."}, sources=[], owner_id=owner.id, details={})
        db.session.add(entry)
        db.session.commit()
        owner_id, moderator_id = owner.id, moderator.id
    client = app.test_client()
    _session(client, owner_id)
    response = client.post("/memes/en/revisions/old-kite/", data={
        "csrf_token": "csrf-test", "record_mode": "canon", "summary": "A corrected summary."})
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(Entry, "old-kite").summaries["en"] == "An old summary."
    _session(client, moderator_id)
    with app.app_context():
        from museum.community import WikiRevision
        revision_id = WikiRevision.query.one().id
    response = client.post(f"/memes/en/review/revisions/{revision_id}/", data={
        "csrf_token": "csrf-test", "action": "approve", "language": "en"})
    assert response.status_code == 302
    with app.app_context():
        from museum.community import WikiRevision
        revision = db.session.get(WikiRevision, revision_id)
        assert revision.status == "approved"
        assert revision.version == 1
        assert db.session.get(Entry, "old-kite").summaries["en"] == "A corrected summary."

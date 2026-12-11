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


def test_low_risk_work_auto_publishes_with_parent_permissions(tmp_path):
    app = _app(tmp_path, adapter=lambda payload, images: {"decision": "low_risk"})
    with app.app_context():
        user = User(handle="maker", password_hash="unused", role="member")
        db.session.add(user)
        db.session.flush()
        entry = Entry(slug="signal-moth", kind="character", status="published", names={"en": "Signal Moth"},
                      summaries={"en": "A moth."}, sources=[], owner_id=user.id,
                      details={"license": "CC-BY-4.0", "allow_remix": True,
                               "allow_ai": False, "allow_story": True})
        db.session.add(entry)
        db.session.commit()
        uid = user.id
    client = app.test_client()
    _session(client, uid)
    data = {"csrf_token": "csrf-test", "submission_type": "work", "title": "A lantern",
            "body": "An original illustration.", "license": "CC-BY-4.0", "character_slug": "signal-moth",
            "allow_remix": "yes", "source_permission_confirm": "yes", "fictional_confirmation": "yes"}
    response = client.post("/memes/ja/submit/?type=work", data=data)
    assert response.status_code == 302
    with app.app_context():
        from museum.models import Work
        work = Work.query.one()
        item = CommunitySubmission.query.one()
        assert work.status == "published"
        assert work.kind == "work"
        assert work.entry_slug == "signal-moth"
        assert item.status == "approved"


def test_parent_character_and_work_links_are_checked(tmp_path):
    app = _app(tmp_path, adapter=lambda payload, images: True)
    with app.app_context():
        user = User(handle="maker", password_hash="unused", role="member")
        owner = User(handle="owner", password_hash="unused", role="member")
        db.session.add_all([user, owner])
        db.session.flush()
        first = Entry(slug="signal-moth", kind="character", status="published", names={"en": "Moth"},
                      summaries={}, sources=[], owner_id=owner.id,
                      details={"license": "CC-BY-4.0", "allow_remix": True})
        second = Entry(slug="other", kind="character", status="published", names={"en": "Other"},
                       summaries={}, sources=[], owner_id=owner.id,
                       details={"license": "CC-BY-4.0", "allow_remix": True})
        db.session.add_all([first, second])
        db.session.flush()
        from museum.models import Work
        parent = Work(slug="moth-source", entry_slug="signal-moth", title="Source", body="",
                      language="en", author_id=owner.id, license="CC-BY-4.0", allow_remix=True,
                      allow_story=True, status="published", kind="artwork")
        db.session.add(parent)
        db.session.commit()
        uid = user.id
    client = app.test_client()
    _session(client, uid)
    data = {"csrf_token": "csrf-test", "submission_type": "work", "title": "Wrong child",
            "body": "text", "license": "CC-BY-4.0", "character_slug": "other",
            "parent_slug": "moth-source", "source_permission_confirm": "yes", "fictional_confirmation": "yes"}
    response = client.post("/memes/en/submit/", data=data)
    assert response.status_code == 200
    with app.app_context():
        assert CommunitySubmission.query.count() == 0


def test_source_backed_community_history_and_relation_are_versioned(tmp_path):
    app = _app(tmp_path, adapter=lambda payload, images: {"decision": "low_risk"})
    with app.app_context():
        author = User(handle="community", password_hash="unused", role="member")
        moderator = User(handle="moderator", password_hash="unused", role="moderator")
        db.session.add_all([author, moderator])
        db.session.flush()
        entry = Entry(slug="basic-entry", kind="character", status="basic", names={"en": "Basic"},
                      summaries={}, sources=[], owner_id=None, details={})
        related = Entry(slug="related-entry", kind="character", status="published", names={"en": "Related"},
                        summaries={}, sources=[], owner_id=None, details={})
        db.session.add_all([entry, related])
        db.session.commit()
        author_id, moderator_id = author.id, moderator.id
    client = app.test_client()
    _session(client, author_id)
    response = client.post("/memes/fr/revisions/basic-entry/", data={
        "csrf_token": "csrf-test", "record_mode": "history", "summary": "Observed in France.",
        "relation_slug": "related-entry", "relation_label": "appeared alongside",
        "source_title": "Museum catalogue", "source_url": "https://example.org/catalogue"})
    assert response.status_code == 302
    with app.app_context():
        from museum.community import WikiRevision
        proposal = WikiRevision.query.one()
        assert proposal.language == "fr"
        assert proposal.status == "pending"
        assert db.session.get(Entry, "basic-entry").status == "basic"
    _session(client, moderator_id)
    response = client.post(f"/memes/en/review/revisions/{proposal.id}/", data={
        "csrf_token": "csrf-test", "action": "approve"})
    assert response.status_code == 302
    with app.app_context():
        proposal = db.session.get(WikiRevision, proposal.id)
        entry = db.session.get(Entry, "basic-entry")
        assert proposal.version == 1
        assert entry.status == "published"
        assert "fr" not in (entry.summaries or {})
        assert entry.details["community_history"][0]["language"] == "fr"
        assert entry.details["relations"][0]["entry_slug"] == "related-entry"


def test_locale_routes_render_and_user_can_retry_blocked_ai(tmp_path):
    app = _app(tmp_path)
    client = app.test_client()
    for lang in ("en", "zh", "es", "pt", "fr", "ja", "ko"):
        assert client.get(f"/memes/{lang}/join/").status_code == 200
    protected = client.get("/memes/en/submit/?type=work")
    assert protected.status_code == 302
    assert "type%3Dwork" in protected.location or "type=work" in protected.location
    with app.app_context():
        user = User(handle="retry-user", password_hash="unused", role="member")
        db.session.add(user)
        db.session.commit()
        uid = user.id
    _session(client, uid)
    client.post("/memes/en/submit/", data=_post_form())
    with app.app_context():
        item = CommunitySubmission.query.one()
        assert item.status == "ai_blocked"
        item_id = item.id
    app.config["AI_MODERATION_ADAPTER"] = lambda payload, images: {"decision": "low_risk"}
    response = client.post(f"/memes/en/submissions/{item_id}/retry/", data={"csrf_token": "csrf-test"})
    assert response.status_code == 302
    with app.app_context():
        item = db.session.get(CommunitySubmission, item_id)
        assert item.status == "pending"
        assert item.ai_status == "passed"


def test_character_media_and_three_view_proof_stay_private_until_review_and_strip_metadata(tmp_path):
    from io import BytesIO
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    app = _app(tmp_path, adapter=lambda payload, images: {"decision": "low_risk"})
    with app.app_context():
        author = User(handle="artist", password_hash="unused", role="member")
        moderator = User(handle="reviewer", password_hash="unused", role="moderator")
        db.session.add_all([author, moderator])
        db.session.commit()
        author_id, moderator_id = author.id, moderator.id
    main = Image.new("RGB", (12, 12), "white")
    main_data = BytesIO()
    metadata = PngInfo()
    metadata.add_text("gps-secret", "should not survive")
    main.save(main_data, format="PNG", pnginfo=metadata)
    proof_data = BytesIO()
    Image.new("RGB", (10, 10), "blue").save(proof_data, format="PNG")
    data = _post_form()
    data.update({"media": (BytesIO(main_data.getvalue()), "front.png"),
                 "proofs": [(BytesIO(proof_data.getvalue()), "three-view.png")]})
    client = app.test_client()
    _session(client, author_id)
    client.post("/memes/en/submit/", data=data, content_type="multipart/form-data")
    with app.app_context():
        item = CommunitySubmission.query.one()
        assets = CommunityAsset.query.filter_by(submission_id=item.id).all()
        assert len(assets) == 2
        assert item.status == "pending"  # New characters always require a human.
        asset_ids = {asset.role: asset.id for asset in assets}
    assert client.get(f"/memes/en/media/{asset_ids['media']}/").status_code == 404
    _session(client, moderator_id)
    client.post(f"/memes/en/review/submissions/{item.id}/", data={
        "csrf_token": "csrf-test", "action": "approve", "slug": "safe-kite"})
    media_response = client.get(f"/memes/en/media/{asset_ids['media']}/")
    proof_response = client.get(f"/memes/en/media/{asset_ids['proof']}/")
    assert media_response.status_code == 200
    assert proof_response.status_code == 200
    clean = Image.open(BytesIO(media_response.data))
    assert "gps-secret" not in clean.info
    with app.app_context():
        entry = db.session.get(Entry, "safe-kite")
        assert entry.details["proof_media"] == [f"/memes/en/media/{asset_ids['proof']}/"]


def test_animated_work_requires_human_even_when_ai_marks_low_risk(tmp_path):
    from io import BytesIO
    from PIL import Image
    app = _app(tmp_path, adapter=lambda payload, images: {"decision": "low_risk"})
    with app.app_context():
        author = User(handle="animator", password_hash="unused", role="member")
        owner = User(handle="owner", password_hash="unused", role="member")
        db.session.add_all([author, owner])
        db.session.flush()
        entry = Entry(slug="moth", kind="character", status="published", names={"en": "Moth"},
                      summaries={}, sources=[], owner_id=owner.id,
                      details={"license": "CC-BY-4.0", "allow_remix": True})
        db.session.add(entry)
        db.session.commit()
        author_id = author.id
    frames = [Image.new("RGB", (8, 8), color) for color in ("red", "blue")]
    animation = BytesIO()
    frames[0].save(animation, format="GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
    data = {"csrf_token": "csrf-test", "submission_type": "work", "title": "Moving moth",
            "body": "A small loop.", "license": "CC-BY-4.0", "character_slug": "moth",
            "allow_remix": "yes", "source_permission_confirm": "yes", "fictional_confirmation": "yes",
            "media": (BytesIO(animation.getvalue()), "loop.gif")}
    client = app.test_client()
    _session(client, author_id)
    client.post("/memes/en/submit/", data=data, content_type="multipart/form-data")
    with app.app_context():
        item = CommunitySubmission.query.one()
        asset = CommunityAsset.query.one()
        assert asset.requires_human
        assert asset.mime_type == "image/gif"
        assert asset.stored_name.endswith(".gif")
        from PIL import Image
        assert Image.open(tmp_path / "community" / "quarantine" / asset.stored_name).n_frames == 2
        assert item.status == "pending"
        from museum.models import Work
        assert Work.query.count() == 0


def test_join_login_logout_and_password_hashing(tmp_path):
    app = _app(tmp_path)
    client = app.test_client()
    page = client.get("/memes/zh/join/")
    assert page.status_code == 200
    import re
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.get_data(as_text=True)).group(1)
    response = client.post("/memes/zh/join/", data={
        "csrf_token": token, "handle": "starr-creator", "password": "a-long-test-password"})
    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(handle="starr-creator").one()
        assert user.password_hash != "a-long-test-password"
        assert user.role == "member"
        uid = user.id
    submit_page = client.get("/memes/zh/submit/")
    token = re.search(r'name="csrf_token" value="([^"]+)"', submit_page.get_data(as_text=True)).group(1)
    client.post("/memes/zh/logout/", data={"csrf_token": token})
    login_page = client.get("/memes/zh/login/")
    token = re.search(r'name="csrf_token" value="([^"]+)"', login_page.get_data(as_text=True)).group(1)
    response = client.post("/memes/zh/login/", data={
        "csrf_token": token, "handle": "starr-creator", "password": "a-long-test-password"})
    assert response.status_code == 302
    assert client.get("/memes/zh/submit/").status_code == 200


def test_wiki_proposal_is_private_when_ai_is_unavailable(tmp_path):
    app = _app(tmp_path)
    with app.app_context():
        author = User(handle="contributor", password_hash="unused", role="member")
        moderator = User(handle="moderator", password_hash="unused", role="moderator")
        db.session.add_all([author, moderator])
        db.session.flush()
        entry = Entry(slug="source-entry", kind="character", status="basic", names={"en": "Entry"},
                      summaries={}, sources=[], owner_id=None, details={})
        db.session.add(entry)
        db.session.commit()
        author_id, moderator_id = author.id, moderator.id
    client = app.test_client()
    _session(client, author_id)
    response = client.post("/memes/pt/revisions/source-entry/", data={
        "csrf_token": "csrf-test", "record_mode": "history", "summary": "Seen in Brazil.",
        "source_title": "Local record", "source_url": "https://example.org/record"})
    assert response.status_code == 302
    with app.app_context():
        from museum.community import WikiRevision
        revision = WikiRevision.query.one()
        assert revision.status == "ai_blocked"
        assert revision.language == "pt"
        revision_id = revision.id
        assert db.session.get(Entry, "source-entry").status == "basic"
    _session(client, moderator_id)
    response = client.post(f"/memes/en/review/revisions/{revision_id}/", data={
        "csrf_token": "csrf-test", "action": "approve"})
    assert response.status_code == 404

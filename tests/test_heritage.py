"""验证新增馆藏版本、来源、关系与独立审核流程。"""
from museum import create_app
from museum.community import CommunitySubmission
from museum.heritage import index_existing
from museum.models import (AIUsageDeclaration, ContributionCredit, Entry, EntryVersion,
                           HeritageCase, HeritageFact, RelationEdge, SourceEvidence, User,
                           Work, WorkUpstream, WorkVersion, db)


def _app(tmp_path, adapter=None):
    """创建隔离的社区与馆藏测试应用。"""
    app = create_app({"TESTING": True, "SECRET_KEY": "test-only-key", "DATA_DIR": str(tmp_path),
                      "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path}/heritage.db",
                      "AI_MODERATION_ADAPTER": adapter})
    with app.app_context():
        db.create_all()
    return app


def _session(client, user_id):
    """为测试请求建立受 CSRF 保护的登录会话。"""
    with client.session_transaction() as state:
        state["uid"] = user_id
        state["csrf"] = "csrf-heritage"


def test_story_waits_for_human_and_published_work_has_traceable_version(tmp_path):
    """低风险故事仍待人工审核，批准后记录许可、署名和上游快照。"""
    app = _app(tmp_path, adapter=lambda payload, images: {"decision": "low_risk"})
    with app.app_context():
        author = User(handle="writer", role="member", password_hash="unused")
        editor = User(handle="editor", role="editor", password_hash="unused")
        db.session.add_all([author, editor])
        db.session.flush()
        entry = Entry(slug="moth", kind="character", status="published", names={"en": "Moth"},
                      summaries={}, owner_id=author.id,
                      details={"license": "CC-BY-4.0", "allow_remix": True,
                               "allow_ai": False, "allow_story": True})
        db.session.add(entry)
        db.session.commit()
        author_id, editor_id = author.id, editor.id
    client = app.test_client()
    _session(client, author_id)
    response = client.post("/memes/en/submit/", data={
        "csrf_token": "csrf-heritage", "submission_type": "story", "title": "Moth at dusk",
        "body": "A short fictional story.", "license": "CC-BY-4.0", "character_slug": "moth",
        "allow_remix": "yes", "source_permission_confirm": "yes", "fictional_confirmation": "yes",
        "ai_used": "no"})
    assert response.status_code == 302
    with app.app_context():
        item = CommunitySubmission.query.one()
        assert item.status == "pending"
        assert Work.query.count() == 0
        item_id = item.id
    _session(client, editor_id)
    response = client.post(f"/memes/en/review/submissions/{item_id}/", data={
        "csrf_token": "csrf-heritage", "action": "approve", "slug": "moth-at-dusk"})
    assert response.status_code == 403
    with app.app_context():
        moderator = User(handle="moderator", role="moderator", password_hash="unused")
        db.session.add(moderator)
        db.session.commit()
        moderator_id = moderator.id
    _session(client, moderator_id)
    response = client.post(f"/memes/en/review/submissions/{item_id}/", data={
        "csrf_token": "csrf-heritage", "action": "approve", "slug": "moth-at-dusk"})
    assert response.status_code == 302
    with app.app_context():
        work = db.session.get(Work, "moth-at-dusk")
        assert work and work.kind == "story" and work.status == "published"
        assert WorkVersion.query.filter_by(work_slug=work.slug).one().license_snapshot["license"] == "CC-BY-4.0"
        assert WorkUpstream.query.filter_by(work_slug=work.slug, upstream_slug="moth").count() == 1
        assert ContributionCredit.query.filter_by(target_type="work", target_slug=work.slug).count() == 1
        ai = AIUsageDeclaration.query.filter_by(target_type="work", target_slug=work.slug).one()
        assert ai.used is False
    assert client.get("/memes/en/works/moth-at-dusk/history/").status_code == 200


def test_sourced_correction_updates_entry_and_records_reviewed_fact(tmp_path):
    """纠错通过后同步记录来源事实、审核者和新的角色版本。"""
    app = _app(tmp_path, adapter=lambda payload, images: {"decision": "low_risk"})
    with app.app_context():
        author = User(handle="researcher", role="member", password_hash="unused")
        editor = User(handle="editor", role="editor", password_hash="unused")
        db.session.add_all([author, editor])
        db.session.flush()
        entry = Entry(slug="archive-bird", kind="character", status="published", names={"en": "Bird"},
                      summaries={"en": "Old name."}, owner_id=author.id, details={})
        db.session.add(entry)
        db.session.commit()
        author_id, editor_id = author.id, editor.id
    client = app.test_client()
    _session(client, author_id)
    response = client.post("/memes/zh/corrections/entry/archive-bird/", data={
        "csrf_token": "csrf-heritage", "field": "summary", "value": "更正后的摘要。",
        "statement": "The source uses this description.", "source_title": "Catalogue",
        "source_url": "https://example.org/catalogue"})
    assert response.status_code == 302
    with app.app_context():
        case = HeritageCase.query.one()
        case_id = case.id
    _session(client, editor_id)
    response = client.post(f"/memes/zh/review/heritage/{case_id}/", data={
        "csrf_token": "csrf-heritage", "action": "approve", "note": "Verified against the source."})
    assert response.status_code == 302
    with app.app_context():
        entry = db.session.get(Entry, "archive-bird")
        assert entry.summaries["zh"] == "更正后的摘要。"
        assert EntryVersion.query.filter_by(entry_slug=entry.slug).count() == 1
        fact = HeritageFact.query.one()
        assert fact.value == "更正后的摘要。" and fact.status == "approved"
        assert SourceEvidence.query.one().url == "https://example.org/catalogue"
        assert db.session.query(RelationEdge).count() == 0
    assert client.get("/memes/en/entry-history/archive-bird/").status_code == 200


def test_heritage_index_is_idempotent_and_imports_only_explicit_relations(tmp_path):
    """旧馆藏索引只导入显式来源关系，重复运行不复制记录。"""
    app = _app(tmp_path)
    with app.app_context():
        curator = User(handle="curator", role="archive", password_hash="unused")
        db.session.add(curator)
        db.session.flush()
        first = Entry(slug="source-entry", status="published", kind="character",
                      names={"en": "Source"}, summaries={"en": "Source summary."},
                      sources=[{"title": "Source page", "url": "https://example.org/source"}],
                      owner_id=curator.id,
                      details={"relations": [{"slug": "target-entry", "source_urls": ["https://example.org/relation"]}]})
        target = Entry(slug="target-entry", status="published", kind="template",
                       names={"en": "Target"}, summaries={}, sources=[], owner_id=None, details={})
        db.session.add_all([first, target])
        db.session.commit()
        one = index_existing()
        edge_count = RelationEdge.query.count()
        second = index_existing()
        assert one["relations"] == 1
        assert edge_count == 1
        assert second["relations"] == 0
        assert RelationEdge.query.one().object_slug == "target-entry"
        assert EntryVersion.query.filter_by(entry_slug="source-entry").count() == 1


def test_heritage_index_imports_curated_exhibit_and_milk_frog_relations(tmp_path):
    """馆编展览和奶蛙专辑只按 JSON 明示目标与来源入边。"""
    import json
    from pathlib import Path
    from museum.exhibitions import EXHIBITS

    app = _app(tmp_path)
    with app.app_context():
        curator = User(handle="archive-curator", role="archive", password_hash="unused")
        db.session.add(curator)
        db.session.flush()
        slugs = set(EXHIBITS) | {"milky-frog", "nai-wa-codex-pet", "milk-dragon", "milk-egg",
                                "distracted-girlfriend", "grogu"}
        for source in EXHIBITS:
            data = json.loads((Path("museum/data/exhibits") / f"{source}.json").read_text())
            slugs.update(row["target"] for row in data.get("relations", []) if row.get("target"))
        entry_rows = []
        for slug in sorted(slugs):
            details = {}
            if slug == "nai-wa-codex-pet":
                details["relations"] = [{"slug": "milky-frog", "source_urls": [
                    "https://github.com/Maple498/nai-wa-codex-pet"]}]
            if slug == "milk-egg":
                details["relations"] = [{"slug": "milky-frog", "source_urls": [
                    "https://works.cohub.live/milk-frog-wiki"]}]
            entry_rows.append(Entry(slug=slug, kind="character", status="published",
                                    names={"en": slug}, summaries={}, sources=[],
                                    owner_id=curator.id if slug in EXHIBITS else None,
                                    details=details))
        db.session.add_all(entry_rows)
        db.session.commit()
        first = index_existing()
        edges = RelationEdge.query.filter_by(subject_type="entry").all()
        actual = {(edge.subject_slug, edge.object_slug, edge.relation_type) for edge in edges}
        expected = {("darth-vader", "yoda", "narrative_connection"),
                    ("yoda", "darth-vader", "narrative_connection"),
                    ("yoda", "grogu", "same_species"),
                    ("distracted-boyfriend", "distracted-girlfriend", "related_stock_photo"),
                    ("milky-frog", "milk-dragon", "reported_origin_hypothesis"),
                    ("milky-frog", "milk-egg", "catalogued_variant"),
                    ("nai-wa-codex-pet", "milky-frog", "pixel_adaptation"),
                    ("milk-egg", "milky-frog", "variant_of")}
        assert expected <= actual
        assert first["relations"] >= 8
        assert all(edge.evidence_id and edge.status == "catalogued" for edge in edges)
        assert all(db.session.get(SourceEvidence,edge.evidence_id) for edge in edges)
        second = index_existing()
        assert second["relations"] == 0
        assert RelationEdge.query.count() == len(edges)

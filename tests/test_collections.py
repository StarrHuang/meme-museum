"""验证新馆藏的真实入口、逐段证据、展图和审核状态。"""
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from museum import LOCALES, create_app
from museum.bootstrap import initialize_database
from museum.collections import FEATURED, records, seed_collections
from museum.community import WikiRevision
from museum.models import Entry, User, db


@pytest.fixture()
def app(tmp_path):
    """使用独立数据库模拟自部署后的首次初始化。"""
    site = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SQLALCHEMY_DATABASE_URI": "sqlite://",
                       "SECRET_KEY": "test-collections-only"})
    with site.app_context():
        initialize_database()
    return site


def test_assets_relations_and_public_sources(app):
    """确认图片确实随站提供，图谱指向公开实体，各段有来源。"""
    client = app.test_client()
    with app.app_context():
        for slug, record in records().items():
            entry = db.session.get(Entry, slug)
            assert entry.status == "basic"
            assert all(record["names"].get(lang) and record["intro"].get(lang) for lang in LOCALES)
            doc = client.get(f"/memes/zh/wiki/{slug}/").get_data(as_text=True)
            assert "collection-hero" in doc and record["intro"]["zh"] in doc
            assert 'class="collection-essays"' not in doc
            proposal = WikiRevision.query.filter_by(entry_slug=slug, record_mode="exhibit").one()
            assert proposal.changes["sections"] == record["sections"] and proposal.status == "pending"
            asset = client.get(record["hero"]["src"])
            assert asset.status_code == 200 and asset.content_type.startswith("image/")
            assert (Path(app.static_folder) / record["hero"]["src"].removeprefix("/memes/static/")).is_file()
            assert len(record["sections"]) >= 2
            for section in record["sections"]:
                assert section["text"]["zh"] and section["title"]["zh"]
                assert urlsplit(section["url"]).scheme in {"http", "https"}
            for relation in record["relations"]:
                assert db.session.get(Entry, relation["target"]).status in {"basic", "published"}
                assert f'/memes/zh/wiki/{relation["target"]}/' in doc


def test_visibility_and_alias_search(app):
    """档案可由别名和首页发现，重新初始化尊重后续撤展决定。"""
    client = app.test_client()
    home = client.get("/memes/zh/").get_data(as_text=True)
    for slug in FEATURED:
        assert f'/memes/zh/wiki/{slug}/' in home.split('class="new-acquisitions"')[1].split("</section>")[0]
    alias = records()["party-parrot"]["aliases"][1]
    matches = client.get("/memes/zh/wiki/", query_string={"q": alias}).get_data(as_text=True)
    assert "/memes/zh/wiki/party-parrot/" in matches
    with app.app_context():
        obj = db.session.get(Entry, "party-parrot")
        obj.status = "pending"
        db.session.commit()
        seed_collections()
        assert db.session.get(Entry, "party-parrot").status == "pending"
    assert client.get("/memes/zh/wiki/party-parrot/").status_code == 404
    assert "party-parrot" not in client.get("/memes/sitemap.xml").get_data(as_text=True)


def test_human_review_publishes_the_exact_exhibit(app):
    """完整展签只在另一名有权限的审核员批准这份材料后出现。"""
    client = app.test_client()
    with app.app_context():
        proposal = WikiRevision.query.filter_by(entry_slug="capylulu", record_mode="exhibit").one()
        reviewer = User(handle="test-collections-reviewer", password_hash="unused", role="moderator")
        db.session.add(reviewer)
        db.session.commit()
        review_id, reviewer_id = proposal.id, reviewer.id
    assert client.get("/memes/zh/review/").status_code == 403
    with client.session_transaction() as session:
        session["uid"] = reviewer_id
        session["csrf"] = "test-only"
    response = client.post(f"/memes/zh/review/revisions/{review_id}/",
                           data={"csrf_token": "test-only", "action": "approve"})
    assert response.status_code == 302
    with app.app_context():
        entry = db.session.get(Entry, "capylulu")
        assert entry.status == "published"
        assert entry.details["catalog_sections"] == records()["capylulu"]["sections"]
    doc = client.get("/memes/zh/wiki/capylulu/").get_data(as_text=True)
    assert 'class="collection-essays"' in doc and records()["capylulu"]["sections"][0]["text"]["zh"] in doc

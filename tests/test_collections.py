"""验证新馆藏的真实入口、逐段证据、展图和审核状态。"""
import hashlib
import json
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from museum import LOCALES, collections, create_app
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
            src = record["hero"]["src"]
            if collections.youtube_cover_id(src):
                assert len(record["hero"]["reviewed_media_sha256"]) == 64
                assert f'property="og:image" content="{src}"' in doc
                assert f'"image": "{src}"' in doc
            else:
                asset = client.get(src)
                assert asset.status_code == 200 and asset.content_type.startswith("image/")
                assert (Path(app.static_folder) / src.removeprefix("/memes/static/")).is_file()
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

def test_official_cover_upgrade_preserves_moderation_and_edits(app, tmp_path, monkeypatch):
    """升级旧站时保留人工修订和审核状态，首页及索引均展示展商原图。"""
    updated = deepcopy(records()["capylulu"])
    src = "https://i.ytimg.com/vi/y0P8Ew3d6NI/hqdefault.jpg"
    new_hero = {"src": src, "url": "https://www.youtube.com/watch?v=y0P8Ew3d6NI", "video_id": "y0P8Ew3d6NI",
                "alt": {"zh": "水豚噜噜"}, "credit": "Tieguan", "reviewed_media_sha256": "ab"*32}
    updated["hero"] = new_hero
    material = json.dumps(updated, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assessment = {"cover_cleared": True, "decision": "passed", "reason": "已核对展商原图",
                  "digest": hashlib.sha256(material+b"\0"+bytes.fromhex("ab"*32)).hexdigest()}
    (tmp_path / "collection-screening.json").write_text(json.dumps({"capylulu": assessment}))
    monkeypatch.setattr(collections, "DATA", tmp_path)
    monkeypatch.setattr(collections, "records", lambda: {"capylulu": updated})
    with app.app_context():
        entry = db.session.get(Entry, "capylulu")
        old = {"src": "/memes/static/identifiers/capylulu.webp",
               "url": "https://trends-world.com/memes/static/identifiers/ATTRIBUTION.md",
               "credit": "Meme Museum", "alt": {"zh": "物件图解"}}
        keep = {"url": "https://example.org", "title": "社区考证"}
        entry.details = {**entry.details, "catalog_hero": old, "media_path": old["src"],
                         "catalog_sections": [{"title": {"zh": "已复审的展签"}, "text": {"zh": "保留"}}]}
        entry.sources = [keep, {"url": old["url"], "title": old["credit"]}]
        proposal = WikiRevision.query.filter_by(entry_slug=entry.slug, record_mode="exhibit").one()
        proposal.sources = list(entry.sources)
        proposal.ai_reason = "旧物件图的初审"
        entry.summaries = {**entry.summaries, "zh": "读者修正的简介"}
        entry.status = "published"
        db.session.commit()
        seed_collections()
        seed_collections()
        assert entry.status == "published" and entry.summaries["zh"] == "读者修正的简介"
        assert entry.details["catalog_sections"][0]["text"]["zh"] == "保留"
        assert entry.details["catalog_hero"] == new_hero and entry.details["media_path"] == src
        assert entry.sources == [keep, {"url": new_hero["url"], "title": "Tieguan"}]
        assert proposal.sources == entry.sources
        assert proposal.status == "pending" and proposal.ai_reason == assessment["reason"]
        assert WikiRevision.query.filter_by(entry_slug="capylulu", record_mode="exhibit").count() == 1
    client = app.test_client()
    for path in ("/memes/zh/", "/memes/zh/wiki/", "/memes/zh/wiki/capylulu/"):
        doc = client.get(path).get_data(as_text=True)
        assert f'src="{src}"' in doc
        assert old["src"] not in doc
    assert f'property="og:image" content="{src}"' in doc and f'"image": "{src}"' in doc
    assert "https://trends-world.comhttps://" not in doc
    assert f'class="collection-film" href="{new_hero["url"]}" data-video-id="y0P8Ew3d6NI"' in doc
    assert "collection-film.js" in doc and "<iframe" not in doc and "youtube-nocookie.com" not in doc
    with app.app_context():
        entry = db.session.get(Entry, "capylulu")
        entry.details = {**entry.details, "catalog_hero": old, "media_path": old["src"]}
        entry.status = "pending"
        db.session.commit()
        seed_collections()
        assert entry.details["catalog_hero"] == old


def test_external_cover_requires_curated_source_and_screened_image():
    """未知站点、图像指纹不明或筛查失效时，不导入远程封面。"""
    assessment = {"cover_cleared": True, "decision": "passed", "digest": "aa"*32}
    for src in ("https://example.org/image.png", "//i.ytimg.com/vi/y0P8Ew3d6NI/hqdefault.jpg",
                "https://img.tjpa-china.org/uploads/product/20250827/ca8cd840a3ea00a37c8e65898b483d39.png",
                "https://i.ytimg.com/vi/../hqdefault.jpg", "/outside/file"):
        assert not collections.youtube_cover_id(src)
        assert not collections.screened_record({"hero": {"src": src}}, assessment)
    trusted = "https://i.ytimg.com/vi/y0P8Ew3d6NI/hqdefault.jpg"
    assert collections.youtube_cover_id(trusted) == "y0P8Ew3d6NI"
    assert not collections.screened_record({"hero": {"src": trusted}}, assessment)
    assert not collections.screened_record({"hero": {"src": trusted, "reviewed_media_sha256": "ab"*32}}, assessment)
    for video_id, url in (("abc123ZK_3-", "https://www.youtube.com/watch?v=abc123ZK_3-"),
                          ("y0P8Ew3d6NI", "https://example.com/watch?v=y0P8Ew3d6NI")):
        rec = {"hero": {"src": trusted, "video_id": video_id, "url": url, "reviewed_media_sha256": "ab"*32}}
        material = json.dumps(rec, sort_keys=True, separators=(",", ":")).encode()
        assessment["digest"] = hashlib.sha256(material+b"\0"+bytes.fromhex("ab"*32)).hexdigest()
        assert not collections.screened_record(rec, assessment)

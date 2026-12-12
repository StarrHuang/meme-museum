"""验证单张主图先行展示的各个入口，隔离完整展页、作者和改编权。"""
import re
from html import unescape

import pytest

from museum import LOCALES, create_app
from museum.bootstrap import initialize_database
from museum.community import WikiRevision
from museum.covers import editions, examples, seed_official_covers
from museum.frog import cover_for
from museum.models import db, Entry


@pytest.fixture
def app(tmp_path):
    """建立空白自托管实例。"""
    site = create_app(dict(DATA_DIR=str(tmp_path), TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite://"))
    with site.app_context():
        initialize_database()
        yield site


def test_verified_covers_appear_across_site(app):
    """每个发布图都可追溯，公开基础页无需等待三视图和正文审核。"""
    client = app.test_client()
    assert len(editions()) == len(examples()) == 5
    home = unescape(client.get("/memes/zh/").text)
    listing = unescape(client.get("/memes/zh/wiki/").text)
    for qid, item in editions().items():
        hero = item["hero"]
        slug = qid.lower()
        entry = db.session.get(Entry, slug)
        src = hero["src"]
        assert re.fullmatch(r"[a-f0-9]{64}", hero["reviewed_media_sha256"])
        assert entry.status == "basic" and cover_for(entry) == src
        assert not entry.details.get("allow_ai") and not entry.details.get("allow_remix")
        assert 'src="' + src + '"' in home and 'src="' + src + '"' in listing
        for lang in LOCALES:
            result = client.get(f"/memes/{lang}/wiki/{slug}/")
            html = unescape(result.text)
            assert result.status_code == 200 and f'src="{src}"' in html
            assert f'property="og:image" content="{src}"' in html
            assert hero["version"][lang] in html and hero["url"] in html
            assert examples()[qid]["title"][lang] in html and examples()[qid]["url"] in html
            assert 'class="collection-essays"' not in html and 'class="sheet"' not in html
            assert "weekly-discovery" not in html
    for name, slug in (("格林奇", "q719748"), ("水野亚美", "q429403"), ("索伦", "q2281")):
        assert slug in client.get("/memes/zh/wiki/", query_string={"q": name}).text


def test_seed_preserves_edits_withdrawals_and_proposals(app):
    """重复部署不能代替人审，亦不能覆盖新版本或重新公开已撤下档案。"""
    entry = db.session.get(Entry, "q430178")
    entry.details = {**entry.details, "catalog_hero": {"src": "/memes/static/controlled.png"}}
    other = db.session.get(Entry, "q2281")
    other.status = "pending"
    other.details = {**other.details, "catalog_hero": None}
    db.session.commit()
    count = WikiRevision.query.count()
    seed_official_covers()
    assert cover_for(entry) == "/memes/static/controlled.png"
    assert other.status == "pending" and not cover_for(other)
    assert WikiRevision.query.count() == count

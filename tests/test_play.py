"""验证搜索入口、创作授权、公开口径和匿名回流。所有数据使用隔离测试库。"""
from datetime import timedelta
from html import unescape
import json
import os
import re
from types import SimpleNamespace

import pytest
from flask import g

from museum import LOCALES, chart_issues, create_app, meanings, play
from museum.bootstrap import initialize_database
from museum.engagement import Engagement, monday
from museum.models import db, Entry, User, Work


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """用已有的可改编作品和刊期建立独立测试馆，不导入线上用户。"""
    app = create_app(dict(TESTING=True, SECRET_KEY=os.urandom(32), PUBLIC_ORIGIN="https://gallery.example",
                          DATA_DIR=str(tmp_path_factory.mktemp("play")), SQLALCHEMY_DATABASE_URI="sqlite://"))
    with app.app_context():
        initialize_database()
        known = {e.slug for e in Entry.query.all()}
        hits = {hit[0] for issue in chart_issues.catalogue().values() for hit in issue["hits"]}
        for slug in hits.difference(known):
            db.session.add(Entry(slug=slug, names={"en": slug}, status="basic", summaries={"en": "Demo"}))
        db.session.add(User(handle="play-review", password_hash="!", role="moderator"))
        db.session.commit()
    return app


def packet(content):
    """只解码会交给浏览器的公开分享数据。"""
    return json.loads(re.search(r'id="press-packet">(.*?)</script>', content)[1])


@pytest.mark.parametrize("lang", LOCALES)
def test_guide_and_shelves(app, lang):
    """七种语言的首屏、站点地图和释义档案使用同一组公开地址。"""
    client = app.test_client()
    base = f"/memes/{lang}/"
    index = client.get("/memes/sitemap.xml").text
    home = client.get(base).text
    for path in ["templates/", "meme-meaning/"]:
        assert base+path in home and base+path in index
    shelf = client.get(base+"templates/").text
    assert shelf.count('class="play-item"') == 4 and "distracted-boyfriend" in shelf
    assert "?work=distracted-boyfriend" not in shelf
    for section, items in [("work", 4), ("reaction", 4), ("animated", 1)]:
        path = base+"templates/"+section+"/"
        assert path in shelf and path in index
        page = client.get(path)
        assert page.status_code == 200 and page.text.count('class="play-item"') == items
        assert "https://gallery.example"+path in page.text and "noindex" not in page.text
        assert "noindex" in client.get(path+"?via=test").text
    assert client.get(base+"templates/bogus/").status_code == 404
    guide = client.get(base+"meme-meaning/")
    assert guide.status_code == 200 and 'class="meaning-visual"' in guide.text
    for slug in ("milky-frog", "distracted-boyfriend"):
        data = meanings.definitions()[slug]
        url = base+"wiki/"+slug+"/"
        assert url+"#meaning" in guide.text
        doc = client.get(url).text
        assert data["meaning"][lang] in unescape(doc) and data["example"][lang] in unescape(doc)
        assert data["source"] in doc and "DefinedTerm" in doc and doc.count('id="meaning"') == 1
    assert "data-remix-link" not in doc and not packet(doc).get("remix")
    assert client.get(base+"studio/?work=distracted-boyfriend").status_code == 404


def test_scoped_definitions_and_presets(app):
    """同名投稿或错误出处不能继承馆编说明，例句编号仅匹配指定作品。"""
    with app.test_request_context("/memes/en/"):
        g.lang = "en"
        for lang in LOCALES:
            g.lang = lang
            for slug, data in meanings.definitions().items():
                record = SimpleNamespace(slug=slug, status="published", owner_id=None, sources=[dict(url=data["source"])])
                assert meanings.guide(record)["meaning"] and meanings.guide(record)["example"]
                record.owner_id = 1
                assert not meanings.guide(record)
                record.owner_id, record.status = None, "pending"
                assert not meanings.guide(record)
                if slug != "distracted-boyfriend":
                    record.status, record.sources = "published", []
                    assert not meanings.guide(record)
            for key, (_, _, group) in play.collections().items():
                for slug, options in group:
                    assert set(options) <= play.suggestions(slug, play.PARENTS[slug]).keys(), key
                    assert not play.suggestions(slug, "distracted-boyfriend")
    client = app.test_client()
    base = "/memes/en/studio/?work="+play.PIXEL_WORK
    regular = client.get(base+"&reply=serious")
    assert 'data-example="serious"' in regular.text and 'noindex' in regular.text
    assert 'data-credit-url="gallery.example/memes"' in regular.text
    forged = client.get(base+"&reply=private-test-no-echo")
    assert 'data-example=""' in forged.text and "private-test-no-echo" not in forged.text


def test_permission_changes_and_new_works(app):
    """取消任意一层授权应同时移除编辑页、分享按钮和模板。新作品无需预制例句。"""
    base = "/memes/zh/"
    slug = play.PIXEL_WORK
    client = app.test_client()
    with app.app_context():
        work = db.session.get(Work, slug)
        parent = db.session.get(Entry, work.entry_slug)
        initial = parent.details
        try:
            for layer in ("work", "parent"):
                work.allow_remix = layer != "work"
                parent.details = dict(initial, allow_remix=layer != "parent")
                db.session.flush()
                assert client.get(base+"templates/animated/").status_code == 404
                assert "/templates/animated/" not in client.get("/memes/sitemap.xml").text
                assert "data-remix-link" not in client.get(base+"works/"+slug+"/").text
                assert client.get(base+"studio/?work="+slug).status_code == 404
            parent.details = initial
            new = Work(slug="play-demo", entry_slug=parent.slug, title="Demo", status="published",
                       author_id=work.author_id, media_path=work.media_path, allow_remix=True)
            db.session.add(new)
            db.session.flush()
            page = client.get(base+"works/play-demo/").text
            assert packet(page)["remix"] == base+"studio/?work=play-demo" and "data-remix-link" in page
            assert "data-caption" not in page
            new.entry_slug = "distracted-boyfriend"
            human = db.session.get(Entry, new.entry_slug)
            human.details = dict(human.details or {}, allow_remix=True)
            db.session.flush()
            assert client.get(base+"studio/?work=play-demo").status_code == 404
            assert not packet(client.get(base+"works/play-demo/").text).get("remix")
        finally:
            db.session.rollback()


def test_daily_anchors_and_ties(app):
    """按平台日去重、同分同名次。区分有样本未命中、缺样本、无刊期。"""
    issue = dict(kind="weekly", end="2026-12-29", pages={"p/2026-12-29": [], "p/2026-12-28": []})
    events = [dict(day=issue["end"], platform=p) for p in ["one", "two"]]
    rows = [dict(slug=k, events=events[:n]) for k, n in [("b", 2), ("c", 1), ("a", 2)]]
    days = play.day_rows(issue, rows)
    assert len(days) == 7 and [r["rank"] for r in days[0]["rows"]] == [1, 1, 3]
    assert not days[1]["rows"] and days[1]["observed"] == 1
    assert not days[2]["rows"] and days[2]["observed"] == 0
    assert play.day_rows(dict(issue, kind="monthly"), rows) == []
    client = app.test_client()
    prefix = "/memes/en/rankings/"
    url = prefix+"weekly/2026-12-29/"
    day = "2026-12-26"
    assert client.get(prefix+"daily/"+day+"/").location == url+"#day-"+day
    assert client.get(prefix+"daily/20261226/").status_code == 404
    assert client.get(prefix+"daily/2026-02-30/").status_code == 404
    daily = client.get(url).text
    assert daily.count('<details id="day-') == 7 and 'id="day-'+day+'"' in daily
    assert "chart-mentions" in client.get("/memes/en/wiki/capylulu/").text
    assert '<details id="day-' not in client.get(prefix+"monthly/2026-12-29/").text


def test_weekly_pairs_respect_consent_and_work(app):
    """同意后按周和作品去重，其他作品或其他周的导出不会补计回流。"""
    client = app.test_client()
    base = "/memes/zh/"
    client.get(base+"saved/")
    with client.session_transaction(path="/memes/") as info:
        csrf = {"X-CSRF-Token": info["csrf"]}

    def record(action, path, headers=None, consent=True):
        """模拟一次只含公开路径的使用动作。"""
        payload = dict(action=action, id=path, optIn=consent)
        return client.post(base+"activity/", json=payload, headers={**csrf, **(headers or {})}).status_code

    a, b, c = ("works/"+k for k in (play.PIXEL_WORK, play.NIGHT, play.SIGNAL))
    assert record("visit_remix", a, consent=False) == 400
    assert record("remix_export", "wiki/milky-frog") == 400
    assert record("remix_copy", "works/unknown-hidden") == 404
    for header in ["DNT", "Sec-GPC"]:
        assert record("visit_remix", a, {header: "1"}) == 204
    with app.app_context():
        assert Engagement.query.count() == 0
        moderator = User.query.filter_by(handle="play-review").one().id
    for key in ("visit_remix", "visit_remix", "remix_export", "image_copy", "caption_copy", "export_marked"):
        assert record(key, a) == 204
    assert record("visit_remix", b) == 204 and record("remix_export", c) == 204
    assert record("visit_embed", "rankings/weekly/2026-12-29") == 204
    with app.app_context():
        viewer = Engagement.query.filter_by(item=a, action="visit_remix").one().visitor
        db.session.add(Engagement(week=monday()-timedelta(days=7), visitor=viewer, action="remix_export", item=b))
        db.session.commit()
    url = base+"api/v1/engagement"
    assert client.get(url).status_code == 403
    with client.session_transaction(path="/memes/") as info:
        info["uid"] = moderator
    report = client.get(url).json
    assert report["remix"] == {"visit_pairs": 2, "export_pairs": 1, "rate": 0.5}
    assert report["by_action"]["visit_remix"] == 1 and report["opt_in_unique"] == 1
    assert viewer not in str(report)

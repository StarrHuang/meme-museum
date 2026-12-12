"""验证封面从真实候选、视觉初审到公开展示的整个过程。"""
from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
import json

from PIL import Image
import pytest

from museum import create_app
from museum import cover_queue as cq
from museum.covers import editions
from museum.models import db, Entry, User
from museum.frog import cover_for

WEEK = date(2026, 11, 30)
IMAGE = "https://media.wizards.com/2023/ltr/illustration.png"
PAGE = "https://magic.wizards.com/en/news/character"
SUBJECT = dict(qid="Q100", names={"en": "Kite"}, kind="character", titles={"en": "Kite"})


@pytest.fixture
def env(tmp_path, monkeypatch):
    """在隔离的馆藏和允许的测试图床中模拟原站响应。"""
    app = create_app(dict(TESTING=True, SECRET_KEY="test", SQLALCHEMY_DATABASE_URI="sqlite://", DATA_DIR=str(tmp_path)))
    buf = BytesIO()
    Image.new("RGB", (180, 190), color="green").save(buf, format="PNG")
    data = buf.getvalue()
    links = {PAGE: (f'<img src="{IMAGE}">'.encode(), "text/html"), IMAGE: (data, "image/png")}
    monkeypatch.setattr(cq, "_bounded_get", lambda url, limit: links[url])
    with app.app_context():
        db.create_all()
        entry = Entry(slug="q100", status="basic", kind="character", names=SUBJECT["names"],
                      details={"qid": "Q100", "discovery": {"title": "Wikimedia"}, "article_titles": SUBJECT["titles"]})
        db.session.add_all([entry, User(handle="curator", password_hash="!", role="moderator")])
        db.session.commit()
        yield app, entry, links


def submit(app, decisions=None):
    """经 CLI 取得或提交待核清单。"""
    return app.test_cli_runner().invoke(args=["weekly-covers"] + (["--apply"] if decisions else []),
                                        input=json.dumps(decisions) if decisions else None)


def decision(app, links):
    """将视觉判断绑定本次返回的角色和图片摘要。"""
    item, = json.loads(submit(app).output)
    return dict(slug=item["slug"], qid=item["qid"], digest=item["digest"], viewed=True, safe=True, real_person=False,
                subject="character", decision="publisher", url=PAGE, image=IMAGE, credit="Studio", version="Edition 1",
                note="角色及配色与原站一致", sha256=sha256(links[IMAGE][0]).hexdigest())


def test_weekly_publisher_independent_of_model_and_text(env, monkeypatch):
    """找图按周去重，官方来源可单独显示，不暗中发布展页。"""
    app, entry, links = env
    calls = []
    monkeypatch.setattr(cq, "find_art", lambda c, leads: calls.append(c) or [])
    for _ in range(2):
        assert cq.collect_cover(entry, SUBJECT, [], WEEK) == "missing"
    db.session.commit()
    assert len(calls) == 1
    proof = decision(app, links)
    assert submit(app, [proof]).exit_code == 0
    assert cover_for(entry) == IMAGE and entry.status == "basic"
    assert not entry.details.get("allow_ai") and not entry.details.get("approved_model")
    page = app.test_client().get("/memes/zh/wiki/q100/").text
    assert f'property="og:image" content="{IMAGE}"' in page and f'src="{IMAGE}"' in page
    assert submit(app, [proof]).exit_code != 0
    assert json.loads(submit(app).output) == []


@pytest.mark.parametrize("bad", [{"qid": "Q9"}, {"viewed": False}, {"real_person": True},
                                 {"digest": "stale"}, {"safe": False}, {"subject": "actor"},
                                 {"sha256": "a" * 64}, {"decision": "open"}, {"url": "javascript:bad()"}])
def test_cannot_accept_incomplete_unverified_or_changed_art(env, bad):
    """拦住未看原图、真人、错绑实体、越权以及陈旧指纹。"""
    app, entry, links = env
    cq.collect_cover(entry, SUBJECT, [], WEEK)
    db.session.commit()
    assert submit(app, [dict(decision(app, links), **bad)]).exit_code
    assert not cover_for(entry)


def test_no_fetch_outside_trusted_pair_or_page(env, monkeypatch):
    """不回源到任意网址，官网没这张图也不接入。"""
    app, entry, links = env
    cq.collect_cover(entry, SUBJECT, [], WEEK)
    db.session.commit()
    proof = decision(app, links)
    links[PAGE] = (b'<p>not this image</p>', "text/html")
    assert submit(app, [proof]).exit_code
    monkeypatch.setattr(cq, "_bounded_get", lambda *a: pytest.fail("unexpected URL"))
    result = submit(app, [dict(proof, image="https://unknown.example.org/cover.jpg")])
    assert result.exit_code == 0 and "unregistered" in result.output
    assert not cover_for(entry)


def test_wiki_picture_requires_ai_and_human_and_checks_hash_twice(env, monkeypatch):
    """有开放许可也必须复核实际画面。独立复审时重新读图，禁止换图。"""
    app, entry, links = env
    src = "https://upload.wikimedia.org/wikipedia/commons/a/a0/Kite.png"
    links[src] = links[IMAGE]
    art = dict(credit="Artist", image=src, url="https://commons.wikimedia.org/wiki/File:Kite.png", qid="Q100",
               license="CC0", license_url="https://creativecommons.org/publicdomain/zero/1.0/",
               rights_status="open_candidate", sha256=sha256(links[src][0]).hexdigest())
    monkeypatch.setattr(cq, "find_art", lambda c, leads: [art])
    assert cq.collect_cover(entry, SUBJECT, [], WEEK) == "inspect"
    db.session.commit()
    assert submit(app, [dict(decision(app, links), decision="open")]).exit_code == 0
    row = db.session.get(cq.CoverReview, entry.slug)
    assert row.state == "pending" and cover_for(entry) is None
    client = app.test_client()
    with client.session_transaction() as state:
        state.update(uid=User.query.filter_by(role="moderator").one().id, csrf="valid")
    url = "/memes/zh/review/covers/q100/"
    assert src in client.get("/memes/zh/review/").text
    form = dict(action="approve", digest=row.digest(), csrf_token="valid")
    assert client.post(url, data=form).status_code == 400
    form["verified"] = "yes"
    links[src] = (b"new image", "image/png")
    assert client.post(url, data=form).status_code == 409
    links[src] = links[IMAGE]
    assert client.post(url, data=form).status_code == 302
    assert cover_for(entry) == src and entry.status == "basic"
    assert client.post(url, data=form).status_code == 404


def test_retry_when_text_already_complete(env, monkeypatch):
    """已完成文字审核的档案也能单独补采主图。"""
    app, entry, links = env
    cq.collect_cover(entry, SUBJECT, [], WEEK)
    db.session.commit()
    partial = dict(decision(app, links), decision="missing")
    assert submit(app, [partial]).exit_code == 0
    entry.status = "published"
    monkeypatch.setattr("museum.reference_leads.find_leads", lambda item: [])
    assert cq.retry_covers(WEEK + timedelta(days=7), set()) == [entry.slug]
    assert db.session.get(cq.CoverReview, entry.slug).state == "missing"
    assert entry.status == "published"

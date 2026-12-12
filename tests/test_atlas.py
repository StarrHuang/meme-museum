"""联合验证多语言馆藏、个人设置、视觉搜索以及公开接口的可见性。"""
import pytest
from museum import create_app, LOCALES
from museum.bootstrap import initialize_database
from museum.editions import VisualEdition
from museum.models import db, Entry
from museum.mcp import reply
from museum.engagement import Engagement


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """两次创建同一座测试馆，验证公开资料幂等。"""
    path=tmp_path_factory.mktemp("atlas")
    app=create_app({"TESTING":True,"DATA_DIR":str(path),"SQLALCHEMY_DATABASE_URI":"sqlite://"})
    with app.app_context():
        initialize_database()
        initialize_database()
        db.session.add(Entry(slug="unseen",kind="character",status="pending",names={"en":"unseen"},summaries={}))
        db.session.commit()
        assert VisualEdition.query.filter_by(entry_slug="milk-dragon").count()==4
    return app


def test_find_references_and_visual_data(app):
    """查文字或本地图片均不能绕过真人规则和待审边界。"""
    c=app.test_client()
    root="/memes/zh/api/v1/"
    results=c.get(root+"search",query_string={"q":"老板又让我加班"}).json["results"]
    assert any(r["slug"]=="milk-frog-side-eye" for r in results)
    assert c.get(root+"search?q=unseen").json["total"]==0
    assert c.get(root+"records/unseen").status_code==404
    assert c.get(root+"records/distracted-boyfriend").json["reference_only"]
    assert all(r["remix"] and r["parent"]!="distracted-boyfriend" for r in c.get(root+"search?type=remix").json["results"])
    assert c.get(root+"records/milky-frog").json["relations"]
    vectors=c.get(root+"visual-index").json["items"]
    assert any(o["slug"]=="milk-frog-side-eye" and len(o["vector"])==576 for o in vectors)
    assert not any(o["slug"]=="unseen" for o in vectors)
    assert c.post(root+"visual-index").status_code in (400,405)


def test_seven_languages_and_versions(app):
    """四套视觉设定有独立来源，原 URL、事实描述及语言链接保留。"""
    c=app.test_client()
    for lang in LOCALES:
        root=f"/memes/{lang}/"
        content=c.get(root+"wiki/milk-dragon/versions/").data
        assert content.count(b"data-compare")==2 and content.count(b"data-version=")==8
        assert b"nailoong.com" in content
        page=c.get(root+"wiki/milk-dragon/").data
        assert (root+"wiki/milk-dragon/versions/").encode() in page
        assert b"Know Your Meme" in page and "本档案不收录".encode() not in page
        assert c.get(root+"wiki/shrek/versions/").status_code==404
        assert c.get(root+"universe/unseen/").status_code==404
        assert b"noindex" in c.get(root+"explore/?q=people").data
        assert b"noindex" in c.get(root+"saved/").data


def test_consent_and_weekly_uniqueness(app):
    """参加统计需主动同意，隐私请求优先，报告只面向审核员。"""
    c=app.test_client()
    c.get("/memes/zh/saved/")
    with c.session_transaction(path="/memes/") as session:
        headers={"X-CSRF-Token":session["csrf"]}
    endpoint="/memes/zh/activity/"
    data={"id":"wiki/milky-frog","action":"save"}
    assert c.post(endpoint,json=data,headers=headers).status_code==400
    data["optIn"]=True
    assert c.post(endpoint,json=data,headers={**headers,"Sec-GPC":"1"}).status_code==204
    with app.app_context():
        assert Engagement.query.count()==0
    for _ in range(2):
        assert c.post(endpoint,json=data,headers=headers).status_code==204
    with app.app_context():
        assert Engagement.query.count()==1
    assert c.get("/memes/zh/api/v1/engagement").status_code==403


def test_mcp_arguments():
    """外部模型只能给只读接口传合法请求。"""
    message={"jsonrpc":"2.0","method":"tools/call","id":9,"params":{"name":"museum_record","arguments":{"slug":"../admin"}}}
    assert reply(message)["result"]["isError"]
    assert len(reply({**message,"method":"tools/list"})["result"]["tools"])==2


def test_audit_bytes_need_reviewed_identity(app):
    """复用图源巡检的字节，篡改内容、错配角色均不能加入公开索引。"""
    from pathlib import Path
    from hashlib import sha256
    from museum.similarity import enroll_verified, ImageSample
    with app.app_context():
        raw=(Path(app.static_folder)/"frog"/"side-eye.webp").read_bytes()
        digest=sha256(raw).hexdigest()
        link="https://example.org/official.webp"
        entry=db.session.get(Entry,"milk-dragon")
        entry.details={"catalog_hero":{"src":link,"reviewed_media_sha256":digest}}
        assert not enroll_verified("unseen",link,digest,raw)
        assert not enroll_verified(entry.slug,link+"x",digest,raw)
        assert not enroll_verified(entry.slug,link,digest,raw+b"x")
        assert enroll_verified(entry.slug,link,digest,raw)
        db.session.flush()
        assert db.session.get(ImageSample,digest).src==link
        assert not enroll_verified(entry.slug,link,digest,raw)
        db.session.rollback()


def test_studio_public_application_and_withdrawn_works(app):
    """每个工厂首页都有本地化应用元数据，隐藏作品不再出现于工厂或带参数链接。"""
    import json
    import re
    from museum.models import Work
    c=app.test_client()
    for lang in LOCALES:
        path=f"/memes/{lang}/studio/"
        html=c.get(path).get_data(as_text=True)
        block=re.search(r'<script type="application/ld\+json">(.*?)</script>',html,re.S)
        schema=json.loads(block.group(1))
        assert schema["@type"]=="WebApplication" and schema["inLanguage"]==lang
        assert schema["url"].endswith(path) and schema["name"] in html
        assert html.count("<main ")==1
        assert b'noindex' in c.get(path+'?work=signal-moth-night-post').data
    with app.app_context():
        old=db.session.get(Work,"signal-moth-lost-frequency")
        old.allow_remix=False
        db.session.flush()
        assert c.get("/memes/en/studio/?work="+old.slug).status_code==404
        page=c.get("/memes/en/studio/")
        assert page.status_code==200 and b"signal-moth-lost-frequency" not in page.data
        db.session.rollback()

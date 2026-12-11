"""验证访问权限、多语言链接和索引信号。"""
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urlsplit
import pytest
from museum import create_app, LOCALES
from museum.bootstrap import initialize_database
from museum.models import Entry, db

class Links(HTMLParser):
    """记录页面的规范链接、语言链接和资源。"""
    def __init__(self):
        """建空列表。"""
        super().__init__()
        self.tags=[]
    def handle_starttag(self,tag,attrs):
        """只保留属性，避免脚本文本影响判断。"""
        self.tags.append((tag,dict(attrs)))

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    """构建一次性馆藏。"""
    data=tmp_path_factory.mktemp("public")
    app=create_app({"TESTING":True,"DATA_DIR":str(data),"SQLALCHEMY_DATABASE_URI":"sqlite://","SECRET_KEY":"testing-only"})
    with app.app_context():
        initialize_database()
        db.session.add(Entry(slug="private-draft",kind="character",status="pending",names={"en":"Private"},summaries={}))
        db.session.commit()
    return app

def test_every_sitemap_url_is_public_and_self_canonical(app):
    """逐个回读站点地图中所有 URL 并检查双向语言注解。"""
    client=app.test_client()
    root=ET.fromstring(client.get("/memes/sitemap.xml").data)
    urls=[el.text for el in root.iter() if el.tag.endswith("}loc")]
    assert len(urls)==len(set(urls)) and len(urls)>50
    for url in urls:
        result=client.get(urlsplit(url).path)
        assert result.status_code==200,url
        parser=Links()
        parser.feed(result.get_data(as_text=True))
        assert ("link",{"rel":"canonical","href":url}) in parser.tags,url
        alternates={attr.get("hreflang") for tag,attr in parser.tags if tag=="link" and attr.get("rel")=="alternate"}
        assert alternates==set(LOCALES)|{"x-default"},url
        assert not any(t=="meta" and "noindex" in a.get("content","") for t,a in parser.tags),url

def test_private_absent_and_search_not_indexed(app):
    """确认草稿不公开，检索页不收录，未知日期不伪装成功。"""
    c=app.test_client()
    for path in ("/memes/zh/wiki/private-draft/","/memes/en/charts/all/2020-01-06/","/memes/xx/wiki/"):
        assert c.get(path).status_code==404
    assert b"private-draft" not in c.get("/memes/sitemap.xml").data
    assert b"noindex" in c.get("/memes/en/wiki/?q=signal").data
    assert c.get("/memes/").location.endswith("/en/")

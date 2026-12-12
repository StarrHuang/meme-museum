"""验证榜单进入角色馆、模板只读与已有数据库升级。"""
from pathlib import Path

from museum import LOCALES, create_app
from museum.bootstrap import initialize_database
from museum.community import CommunitySubmission
from museum.exhibitions import EXHIBITS, exhibition
from museum.models import Entry, User, Work, db


def test_ranked_archives_and_source_permissions(tmp_path):
    """检验馆藏双向导航、七语正文及真人模板的后端限制。"""
    app = create_app({"TESTING": True, "DATA_DIR": str(tmp_path),
                      "SQLALCHEMY_DATABASE_URI": "sqlite://", "SECRET_KEY": "test-only"})
    client = app.test_client()
    with app.app_context():
        initialize_database()
        count = Work.query.count()
        initialize_database()
        assert count == Work.query.count()
        for slug in EXHIBITS:
            data = exhibition(slug)
            assert Path(app.static_folder, data["hero"]["src"].removeprefix("/memes/static/")).is_file()
            for code in LOCALES:
                url = f"/memes/{code}/wiki/{slug}/"
                page = client.get(url)
                assert page.status_code == 200
                text = page.get_data(as_text=True)
                assert data["hero"]["src"] in text and data["hero"]["url"].split("#")[0] in text
                for row in data["memes"]:
                    assert row["title"][code] and row["text"][code]
                    work_url = f"/memes/{code}/works/{row['slug']}/"
                    assert work_url in text
                    record = client.get(work_url).get_data(as_text=True)
                    assert url in record
                    if slug == "distracted-boyfriend":
                        assert "/studio/?work=" not in record
        entry = db.session.get(Entry,"distracted-boyfriend")
        work = Work.query.filter_by(entry_slug=entry.slug).first()
        work.allow_remix = work.allow_story = work.allow_ai = True
        entry.details = dict(entry.details, allow_remix=True, allow_story=True, allow_ai=True, license="CC-BY-4.0")
        work.license = "CC-BY-4.0"
        viewer = User(handle="reader-test",password_hash="disabled",role="member")
        db.session.add(viewer)
        db.session.commit()
        assert client.get(f"/memes/zh/studio/?work={work.slug}").status_code == 404
        with client.session_transaction() as state:
            state["uid"], state["csrf"] = viewer.id, "test"
        payload = dict(csrf_token="test",submission_type="work",title="Example",body="Test note",
                       character_slug=entry.slug,parent_slug=work.slug,license="CC-BY-4.0",
                       fictional_confirmation="yes",source_permission_confirm="yes")
        response = client.post("/memes/zh/submit/",data=payload)
        assert "真人模板仅供建档" in response.get_data(as_text=True)
        assert CommunitySubmission.query.count() == 0

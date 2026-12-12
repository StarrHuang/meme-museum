"""检查奶蛙馆的出处、收录与改编权限不会在升级中混淆。"""
from museum import create_app
from museum.bootstrap import initialize_database
from museum.frog import PIXEL_WORK, gallery
from museum.models import Work, db


def test_frog_routes_respect_work_permissions(tmp_path):
    """同一馆内，转载图只展示，署名开放的像素重绘允许进入创作。"""
    app = create_app({"TESTING":True,"DATA_DIR":str(tmp_path),"SQLALCHEMY_DATABASE_URI":"sqlite://","SECRET_KEY":"test"})
    with app.app_context():
        initialize_database()
        original_count = Work.query.count()
        initialize_database()
        assert Work.query.count() == original_count
        client = app.test_client()
        page = client.get("/memes/zh/wiki/milky-frog/").get_data(as_text=True)
        for name in ("hero","turnaround"):
            assert gallery()[name]["src"] in page
        for artifact in gallery()["works"]:
            assert artifact["source_url"] in page
            assert f'/memes/zh/works/{artifact["slug"]}/' in page
            assert client.get(f'/memes/zh/studio/?work={artifact["slug"]}').status_code == 404
        remix = client.get(f"/memes/zh/studio/?work={PIXEL_WORK}")
        assert remix.status_code == 200
        assert b'CC BY 4.0' in remix.data
        record = db.session.get(Work, PIXEL_WORK)
        record.status = "pending"
        db.session.commit()
        assert client.get(f"/memes/zh/studio/?work={PIXEL_WORK}").status_code == 404
        assert PIXEL_WORK not in client.get("/memes/zh/wiki/milky-frog/").get_data(as_text=True)

"""已发布作品改文的审核与版本保护。"""
from museum import create_app
from museum.models import db,User,Entry,Work
from museum.work_edits import WorkEdit

def test_changes_require_author_and_review(tmp_path):
    """原作品继续展示，AI 初审通过后仍由非作者编辑审核员发布修订。"""
    app=create_app({"TESTING":True,"DATA_DIR":str(tmp_path),"SECRET_KEY":"test","SQLALCHEMY_DATABASE_URI":"sqlite://"})
    with app.app_context():
        db.create_all()
        author=User(handle="writer",role="member",password_hash="disabled")
        editor=User(handle="editor",role="editor",password_hash="disabled")
        entry=Entry(slug="test",status="published",kind="character",names={"en":"Test"})
        db.session.add_all([author,editor,entry]);db.session.flush()
        db.session.add(Work(slug="story",author_id=author.id,entry_slug="test",title="First",body="Old",status="published"))
        db.session.commit()
        uid,eid=author.id,editor.id
    c=app.test_client()
    assert c.get("/memes/en/works/story/edit/").status_code==403
    with c.session_transaction() as session:
        session["uid"]=uid
        session["csrf"]="token"
    assert c.post("/memes/en/works/story/edit/",data={"title":"Second","body":"Updated","permissions":"yes","ai_used":"no","csrf_token":"token"}).status_code==303
    with app.app_context():
        row=WorkEdit.query.one()
        assert row.status=="ai_blocked" and db.session.get(Work,"story").title=="First"
        ident=row.id
    app.config["AI_MODERATION_ADAPTER"]=lambda payload,path:{"decision":"low_risk"}
    assert c.post(f"/memes/en/work-edits/{ident}/retry/",data={"csrf_token":"token"}).status_code==303
    with app.app_context():
        assert db.session.get(Work,"story").title=="First"
        assert db.session.get(WorkEdit,ident).status=="pending"
    with c.session_transaction() as session:
        session["uid"]=eid
        session["csrf"]="token"
    assert c.post("/memes/en/review/work-edits/",data={"id":ident,"decision":"approve","csrf_token":"token"}).status_code==303
    with app.app_context():
        assert db.session.get(Work,"story").title=="Second"
        assert db.session.get(WorkEdit,ident).old["title"]=="First"

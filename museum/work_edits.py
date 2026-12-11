"""已发布作品的可审核修订，保留旧版本与永久网址。"""
import hashlib
import json
from uuid import uuid4
from flask import Blueprint,abort,g,redirect,render_template,request,send_file,url_for
from sqlalchemy import update
from .models import Work,Entry,db,now
from .storage import hydrate
from .community import _ai_moderate,_data_root,_save_upload,_moderator

bp=Blueprint("work_edits",__name__)

class WorkEdit(db.Model):
    """保存每次替换请求和编辑前的可追溯记录。"""
    id=db.Column(db.String(32),primary_key=True)
    slug=db.Column(db.String(160),db.ForeignKey("work.slug"),nullable=False,index=True)
    owner=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
    old=db.Column(db.JSON,nullable=False)
    title=db.Column(db.String(250),nullable=False)
    body=db.Column(db.Text,nullable=False)
    file=db.Column(db.Text)
    mime=db.Column(db.String(40))
    animated=db.Column(db.Boolean,default=False)
    status=db.Column(db.String(24),nullable=False,index=True)
    reviewed_by=db.Column(db.Integer,db.ForeignKey("user.id"))
    created=db.Column(db.DateTime(timezone=True),default=now,nullable=False)

def _work(slug):
    """只允许操作仍处于展示状态的作品。"""
    return Work.query.join(Entry,Entry.slug==Work.entry_slug).filter(Work.slug==slug,Work.status=="published",Entry.status=="published").first_or_404()

def _apply(row,lang):
    """仅在原版本仍是当前版本时原子发布，避免覆盖其他修订。"""
    old=row.old
    w=_work(row.slug)
    conditions=[Work.slug==row.slug,Work.title==old["title"],Work.body==old["body"],Work.media_path==old["media_path"],Work.author_id==row.owner,Work.status=="published"]
    path=url_for("work_edits.media",lang=lang,ident=row.id) if row.file else old["media_path"]
    count=db.session.execute(update(Work).where(*conditions).values(title=row.title,body=row.body,media_path=path)).rowcount
    row.status="approved" if count==1 else "conflict"

def _screen(row,lang):
    """重新审核文本及替换图；未检视的动图帧必须人工复核。"""
    path=str(hydrate(_data_root()/row.file)) if row.file else None
    decision,_=_ai_moderate({"kind":"work-edit","title":row.title,"body":row.body},[path] if path else None)
    if decision=="passed" and not row.animated:
        _apply(row,lang)
    else:
        row.status={"passed":"pending","flagged":"pending","prohibited":"rejected"}.get(decision,"ai_blocked")

@bp.route("/<lang>/works/<slug>/edit/",methods=["GET","POST"])
def edit(lang,slug):
    """作者可提交新文字或图片，当前版本保持可见。"""
    w=_work(slug)
    if not g.user or g.user.id!=w.author_id:
        abort(403)
    if request.method=="POST":
        title=request.form.get("title","").strip()
        body=request.form.get("body","").strip()
        if not 1<=len(title)<=250 or len(body)>12000 or request.form.get("permissions")!="yes":
            abort(400)
        try:
            image=_save_upload(request.files.get("media"))
        except ValueError:
            abort(400)
        row=WorkEdit(id=uuid4().hex,slug=slug,owner=g.user.id,title=title,body=body,file=image[0] if image else None,mime=image[1] if image else None,animated=image[3] if image else False,status="screening",old={"title":w.title,"body":w.body,"media_path":w.media_path})
        db.session.add(row)
        _screen(row,lang)
        db.session.commit()
        return redirect(request.path,303)
    rows=WorkEdit.query.filter_by(slug=slug,owner=g.user.id).order_by(WorkEdit.created.desc()).limit(50).all()
    return render_template("work_edits.html",item=w,rows=rows)

@bp.post("/<lang>/work-edits/<ident>/retry/")
def retry(lang,ident):
    """审核服务恢复后允许作者重新送审。"""
    row=db.get_or_404(WorkEdit,ident)
    if not g.user or g.user.id!=row.owner or row.status!="ai_blocked":
        abort(404)
    _screen(row,lang)
    db.session.commit()
    return redirect(url_for("work_edits.edit",lang=lang,slug=row.slug),303)

@bp.route("/<lang>/review/work-edits/",methods=["GET","POST"])
def queue(lang):
    """人工只能裁决已完成初审且并非自己提交的修订。"""
    reviewer=_moderator()
    if request.method=="POST":
        row=WorkEdit.query.filter_by(id=request.form.get("id"),status="pending").with_for_update().first_or_404()
        if row.owner==reviewer.id:
            abort(403)
        if request.form.get("decision")=="approve":
            _apply(row,lang)
        elif request.form.get("decision")=="reject":
            row.status="rejected"
        else:
            abort(400)
        row.reviewed_by=reviewer.id
        db.session.commit()
        return redirect(request.path,303)
    rows=WorkEdit.query.filter_by(status="pending").filter(WorkEdit.owner!=reviewer.id).all()
    return render_template("work_edits.html",rows=rows,review=True)

@bp.get("/<lang>/work-edits/<ident>/media/")
def media(lang,ident):
    """公开已批准的替换图；私有图片仅开放给人工审核员。"""
    row=db.get_or_404(WorkEdit,ident)
    if not row.file:
        abort(404)
    if row.status!="approved":
        _moderator()
    else:
        _work(row.slug)
    response=send_file(hydrate(_data_root()/row.file),mimetype=row.mime)
    response.headers["Cache-Control"]="private, no-store"
    return response

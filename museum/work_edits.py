"""已发布作品的可审核修订，保留旧版本与永久网址。"""
import hashlib
import json
from uuid import uuid4
from flask import Blueprint,abort,g,redirect,render_template,request,send_file,url_for
from sqlalchemy import update
from .models import Work,Entry,WorkVersion,db,now
from .storage import hydrate
from .community import _ai_moderate,_data_root,_save_upload,_editorial_reviewer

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
    from .exhibitions import depicts_real_people
    work=Work.query.join(Entry,Entry.slug==Work.entry_slug).filter(Work.slug==slug,Work.status=="published",Entry.status=="published").first_or_404()
    if depicts_real_people(db.session.get(Entry,work.entry_slug)):
        abort(404)
    return work

def _apply(row,lang,reviewer_id):
    """仅由非作者审核者在原版本仍有效时原子发布修订。"""
    old=row.old
    w=_work(row.slug)
    conditions=[Work.slug==row.slug,Work.title==old["title"],Work.body==old["body"],Work.media_path==old["media_path"],Work.author_id==row.owner,Work.status=="published"]
    path=url_for("work_edits.media",lang=lang,ident=row.id) if row.file else old["media_path"]
    count=db.session.execute(update(Work).where(*conditions).values(title=row.title,body=row.body,media_path=path)).rowcount
    row.status="approved" if count==1 else "conflict"
    if count==1:
        from .heritage import capture_work_version,_review_event
        updated=db.session.get(Work,row.slug)
        previous=(db.session.query(WorkVersion).filter_by(work_slug=row.slug)
                  .order_by(WorkVersion.version.desc()).first())
        declaration=row.old.get("revision_declaration",{})
        capture_work_version(updated,contributor_id=row.owner,reviewer_id=reviewer_id,
                             change_type="edit",ai_used=declaration.get("ai_used",False),
                             ai_known=declaration.get("known", False),
                             ai_tool=declaration.get("ai_tool"),
                             ai_method=declaration.get("ai_method"),
                             license_snapshot=previous.license_snapshot if previous else {
                                 "license":updated.license,"allow_remix":updated.allow_remix,
                                 "allow_ai":updated.allow_ai,"allow_story":updated.allow_story})
        from .heritage import record_asset_evidence
        if row.file:
            asset_path=str(hydrate(_data_root()/row.file))
            record_asset_evidence("work",row.slug,row.id,asset_path,row.owner,
                                  declaration.get("asset_evidence"),
                                  declaration.get("ai_used",False),
                                  public_path=url_for("work_edits.media",lang=lang,ident=row.id),
                                  ai_known=declaration.get("known",False))
        _review_event("work-edit",row.id,reviewer_id,"approve")
    else:
        from .heritage import _review_event
        _review_event("work-edit",row.id,reviewer_id,"conflict","The published work changed after this edit was submitted.")

def _screen(row,lang):
    """重新审核文本及替换图；未检视的动图帧必须人工复核。"""
    path=str(hydrate(_data_root()/row.file)) if row.file else None
    decision,_=_ai_moderate({"kind":"work-edit","title":row.title,"body":row.body},[path] if path else None)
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
        ai_declaration=request.form.get("ai_used","")
        if not 1<=len(title)<=250 or len(body)>12000 or request.form.get("permissions")!="yes" or ai_declaration not in {"yes","no"}:
            abort(400)
        source_url=request.form.get("asset_source_url","").strip()
        if source_url and not source_url.startswith("https://"):
            abort(400)
        try:
            image=_save_upload(request.files.get("media"))
        except ValueError:
            abort(400)
        declaration={"known":True,"ai_used":ai_declaration=="yes","ai_tool":request.form.get("ai_tool","").strip()[:160],"ai_method":request.form.get("ai_method","").strip()[:250],"asset_evidence":{"source_url":request.form.get("asset_source_url","").strip()[:1000],"source_title":request.form.get("asset_source_title","").strip()[:250],"credit":request.form.get("asset_credit","").strip()[:250],"rights":request.form.get("asset_rights","").strip()[:250],"ai_tool":request.form.get("ai_tool","").strip()[:160]}}
        row=WorkEdit(id=uuid4().hex,slug=slug,owner=g.user.id,title=title,body=body,file=image[0] if image else None,mime=image[1] if image else None,animated=image[3] if image else False,status="screening",old={"title":w.title,"body":w.body,"media_path":w.media_path,"license":w.license,"allow_remix":w.allow_remix,"allow_ai":w.allow_ai,"allow_story":w.allow_story,"parent_slug":w.parent_slug,"kind":w.kind,"author_id":w.author_id,"revision_declaration":declaration})
        from .heritage import capture_work_version
        if not WorkVersion.query.filter_by(work_slug=w.slug).first():
            capture_work_version(w,contributor_id=w.author_id,change_type="legacy-baseline",ai_known=False)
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
    """编辑审核员只能裁决已完成初审且并非自己提交的修订。"""
    reviewer=_editorial_reviewer()
    if request.method=="POST":
        row=WorkEdit.query.filter_by(id=request.form.get("id"),status="pending").with_for_update().first_or_404()
        if row.owner==reviewer.id:
            abort(403)
        if request.form.get("decision")=="approve":
            _apply(row,lang,reviewer.id)
        elif request.form.get("decision")=="reject":
            row.status="rejected"
            from .heritage import _review_event
            _review_event("work-edit",row.id,reviewer.id,"reject",request.form.get("note",""))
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
        reviewer=_editorial_reviewer()
        if reviewer.id==row.owner:
            abort(403)
    else:
        _work(row.slug)
    response=send_file(hydrate(_data_root()/row.file),mimetype=row.mime)
    response.headers["Cache-Control"]="private, no-store"
    return response

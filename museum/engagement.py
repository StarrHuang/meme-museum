"""仅在同意统计的会话内记录有效行为，按周去重。作品及照片内容不进入统计。"""
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import hmac
import secrets
from flask import request, session, current_app, g, abort, jsonify
from sqlalchemy import func
from .models import db, Entry, Work
from .public import public_entries, public_works, public_issues
from .atlas import bp


class Engagement(db.Model):
    """周内匿名归并。一次行动只能记入一次，用于衡量有效发现。"""
    __tablename__="museum_engagement"
    week=db.Column(db.Date,primary_key=True)
    visitor=db.Column(db.String(64),primary_key=True)
    action=db.Column(db.String(20),primary_key=True)
    item=db.Column(db.String(180),primary_key=True)


def monday():
    """每周按 UTC 周一起算。"""
    day=datetime.now(timezone.utc).date()
    return day-timedelta(days=day.weekday())


@bp.post("/<lang>/activity/")
def activity(lang):
    """仅接受已经存在的馆藏标识。拒绝任意输入串和第三方标识。"""
    if request.headers.get("DNT")=="1" or request.headers.get("Sec-GPC")=="1":
        return "",204
    data=request.get_json(silent=True)
    if not isinstance(data,dict) or data.get("optIn") is not True:
        abort(400)
    action=data.get("action")
    path=data.get("id")
    cite = ("card_open", "cite_copy", "card_download", "card_share", "x_intent", "visit_card", "visit_x")
    if action not in ("save","share","export","discover", *cite) or not isinstance(path,str) or len(path)>170:
        abort(400)
    kind,_,slug=path.partition("/")
    if kind=="wiki":
        public_entries().filter(Entry.slug==slug).first_or_404()
    elif kind=="works":
        public_works().filter(Work.slug==slug).first_or_404()
    elif kind == "rankings" and action in cite:
        series, sep, end = slug.partition("/")
        if not sep or (series, end) not in public_issues():
            abort(404)
    else:
        abort(400)
    from sqlalchemy.dialects.postgresql import insert as pg
    from sqlalchemy.dialects.sqlite import insert as lite
    week=monday()
    visitor="account-"+str(g.user.id) if g.get("user") else session.setdefault("visitor_key",secrets.token_hex(16))
    visitor=hmac.new(str(current_app.secret_key).encode(),(str(week)+visitor).encode(),sha256).hexdigest()
    insert=pg if db.engine.dialect.name=="postgresql" else lite
    db.session.execute(insert(Engagement).values(week=week,visitor=visitor,action=action,item=path).on_conflict_do_nothing())
    db.session.commit()
    return "",204


@bp.get("/<lang>/api/v1/engagement")
def report(lang):
    """运营端仅展示已同意采样的去重人数，不对外公开浏览记录。"""
    if not g.get("user") or g.user.role not in ("admin","moderator"):
        abort(403)
    q=Engagement.query.filter_by(week=monday())
    sampled=q.with_entities(func.count(func.distinct(Engagement.visitor))).scalar()
    actions=dict(q.with_entities(Engagement.action,func.count(func.distinct(Engagement.visitor))).group_by(Engagement.action))
    return jsonify(week=monday().isoformat(),opt_in_unique=sampled,by_action=actions)

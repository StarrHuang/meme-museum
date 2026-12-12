"""限制匿名高成本请求，同一计数可跨服务进程使用。"""
import hashlib
import hmac
import time
from flask import abort, current_app, request
from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .models import db

class TrafficWindow(db.Model):
    """仅保留当前窗口，使用不可逆摘要代替明文地址。"""
    key=db.Column(db.String(64),primary_key=True)
    window=db.Column(db.BigInteger,nullable=False)
    hits=db.Column(db.Integer,nullable=False)

LIMITS={"atlas.activity":(90,600),"studio.preflight_image":(20,600),"work_edits.edit":(30,600),"community.join":(12,3600),"community.login":(40,900),"studio.create_ai_variation":(12,600),"studio.export_gif":(50,300),"community.submit":(50,600)}

def check_traffic():
    """用一次原子写入处理同一操作及来源的并发请求。"""
    rule=LIMITS.get(request.endpoint)
    if not rule or request.method!="POST":
        return
    capacity,seconds=rule
    interval=int(time.time())//seconds
    salt=str(current_app.secret_key).encode()
    value=(str(request.remote_addr)+"/"+request.endpoint).encode()
    digest=hmac.new(salt,value,hashlib.sha256).hexdigest()
    insert=pg_insert if db.engine.dialect.name=="postgresql" else sqlite_insert
    table=TrafficWindow.__table__
    stmt=insert(table).values(key=digest,window=interval,hits=1)
    stmt=stmt.on_conflict_do_update(index_elements=[table.c.key],set_={"window":interval,"hits":case((table.c.window==interval,table.c.hits+1),else_=1)}).returning(table.c.hits)
    with db.engine.begin() as conn:
        hits=conn.execute(stmt).scalar_one()
    if hits>capacity:
        abort(429)

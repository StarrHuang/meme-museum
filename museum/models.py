"""角色馆的数据结构与稳定标识。"""
from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

def now():
    """以 UTC 记录修订与发布时间。"""
    return datetime.now(timezone.utc)

class User(db.Model):
    """记录作者账户，角色档案独立于真人身份。"""
    id = db.Column(db.Integer, primary_key=True)
    handle = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.Text, nullable=False)
    role = db.Column(db.String(20), nullable=False, default="member")

class Entry(db.Model):
    """保存跨语言共享的稳定档案与展示依据。"""
    slug = db.Column(db.String(160), primary_key=True)
    kind = db.Column(db.String(20), nullable=False, default="character")
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    names = db.Column(db.JSON, default=dict, nullable=False)
    summaries = db.Column(db.JSON, default=dict, nullable=False)
    sources = db.Column(db.JSON, default=list, nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    details = db.Column(db.JSON, default=dict, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)

class Work(db.Model):
    """作品保留作者、所属角色、上游作品和授权。"""
    slug = db.Column(db.String(160), primary_key=True)
    entry_slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), nullable=False, index=True)
    title = db.Column(db.String(250), nullable=False)
    body = db.Column(db.Text, default="", nullable=False)
    language = db.Column(db.String(10), default="en", nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    parent_slug = db.Column(db.String(160), db.ForeignKey("work.slug"), index=True)
    media_path = db.Column(db.Text)
    license = db.Column(db.String(120), nullable=False, default="all-rights-reserved")
    allow_remix = db.Column(db.Boolean, default=False, nullable=False)
    allow_ai = db.Column(db.Boolean, default=False, nullable=False)
    allow_story = db.Column(db.Boolean, default=False, nullable=False)
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    kind = db.Column(db.String(24), default="image", nullable=False)

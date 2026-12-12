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


class EntryVersion(db.Model):
    """追加保存角色档案的公开版本快照，不改变既有档案表结构。"""
    __tablename__ = "heritage_entry_versions"
    __table_args__ = (db.UniqueConstraint("entry_slug", "version", name="uq_heritage_entry_version"),)
    id = db.Column(db.Integer, primary_key=True)
    entry_slug = db.Column(db.String(160), db.ForeignKey("entry.slug"), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    snapshot = db.Column(db.JSON, nullable=False)
    contributor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewer_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    revision_id = db.Column(db.Integer)
    change_type = db.Column(db.String(32), nullable=False, default="publication")
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class SourceEvidence(db.Model):
    """记录事实、素材或关系边所依据的来源及其贡献者。"""
    __tablename__ = "heritage_source_evidence"
    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(24), nullable=False, index=True)
    target_slug = db.Column(db.String(160), nullable=False, index=True)
    field_name = db.Column(db.String(80), nullable=False, default="general")
    title = db.Column(db.String(250), nullable=False)
    url = db.Column(db.Text, nullable=False)
    excerpt = db.Column(db.Text)
    credit = db.Column(db.String(250))
    accessed_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)


class AssetEvidence(db.Model):
    """记录馆藏资产的指纹、来源、署名、许可和实际 AI 使用声明。"""
    __tablename__ = "heritage_asset_evidence"
    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(24), nullable=False, index=True)
    target_slug = db.Column(db.String(160), nullable=False, index=True)
    asset_id = db.Column(db.String(36), index=True)
    asset_path = db.Column(db.Text)
    sha256 = db.Column(db.String(64), nullable=False)
    source_url = db.Column(db.Text)
    credit = db.Column(db.String(250))
    rights = db.Column(db.String(250))
    ai_generated = db.Column(db.Boolean, nullable=False, default=False)
    ai_tool = db.Column(db.String(160))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class RelationEdge(db.Model):
    """保存角色、作品与模板之间可带来源追溯的类型化关系。"""
    __tablename__ = "heritage_relation_edges"
    id = db.Column(db.Integer, primary_key=True)
    subject_type = db.Column(db.String(24), nullable=False, index=True)
    subject_slug = db.Column(db.String(160), nullable=False, index=True)
    relation_type = db.Column(db.String(40), nullable=False)
    object_type = db.Column(db.String(24), nullable=False)
    object_slug = db.Column(db.String(160), nullable=False, index=True)
    evidence_id = db.Column(db.Integer, db.ForeignKey("heritage_source_evidence.id"))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    status = db.Column(db.String(24), nullable=False, default="approved", index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class HeritageFact(db.Model):
    """保存带来源和审核状态的角色或作品事实字段。"""
    __tablename__ = "heritage_facts"
    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(24), nullable=False, index=True)
    target_slug = db.Column(db.String(160), nullable=False, index=True)
    key = db.Column(db.String(100), nullable=False)
    language = db.Column(db.String(10), nullable=False, default="en")
    value = db.Column(db.Text, nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    evidence_id = db.Column(db.Integer, db.ForeignKey("heritage_source_evidence.id"))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class ContributionCredit(db.Model):
    """保存馆藏对象的作者、整理者及其他经审核署名。"""
    __tablename__ = "heritage_contribution_credits"
    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(24), nullable=False, index=True)
    target_slug = db.Column(db.String(160), nullable=False, index=True)
    contributor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    handle_snapshot = db.Column(db.String(80), nullable=False)
    credit_role = db.Column(db.String(40), nullable=False, default="creator")
    version = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class WorkVersion(db.Model):
    """记录作品的逐版内容、许可、上游和实际 AI 使用快照。"""
    __tablename__ = "heritage_work_versions"
    __table_args__ = (db.UniqueConstraint("work_slug", "version", name="uq_heritage_work_version"),)
    id = db.Column(db.Integer, primary_key=True)
    work_slug = db.Column(db.String(160), db.ForeignKey("work.slug"), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    snapshot = db.Column(db.JSON, nullable=False)
    license_snapshot = db.Column(db.JSON, nullable=False, default=dict)
    ai_used = db.Column(db.Boolean, nullable=False, default=False)
    ai_tool = db.Column(db.String(160))
    ai_method = db.Column(db.String(250))
    change_type = db.Column(db.String(32), nullable=False, default="publication")
    contributor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class WorkUpstream(db.Model):
    """逐作品记录多个上游对象及提交时核对过的权利快照。"""
    __tablename__ = "heritage_work_upstreams"
    id = db.Column(db.Integer, primary_key=True)
    work_slug = db.Column(db.String(160), db.ForeignKey("work.slug"), nullable=False, index=True)
    upstream_type = db.Column(db.String(24), nullable=False)
    upstream_slug = db.Column(db.String(160), nullable=False, index=True)
    relation_type = db.Column(db.String(40), nullable=False, default="derived_from")
    license_snapshot = db.Column(db.String(120), nullable=False)
    permissions_snapshot = db.Column(db.JSON, nullable=False, default=dict)
    version = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class AIUsageDeclaration(db.Model):
    """将实际 AI 使用标记与既有内容表解耦，并保留未声明状态。"""
    __tablename__ = "heritage_ai_usage_declarations"
    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(24), nullable=False, index=True)
    target_slug = db.Column(db.String(200), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False, default=1)
    asset_id = db.Column(db.String(36))
    used = db.Column(db.Boolean)
    tool = db.Column(db.String(160))
    method = db.Column(db.String(250))
    declared_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)


class HeritageCase(db.Model):
    """保存纠错、申诉和复核裁决的可追溯案件记录。"""
    __tablename__ = "heritage_cases"
    id = db.Column(db.Integer, primary_key=True)
    case_type = db.Column(db.String(24), nullable=False, index=True)
    target_type = db.Column(db.String(24), nullable=False, index=True)
    target_slug = db.Column(db.String(160), nullable=False, index=True)
    target_id = db.Column(db.String(80))
    parent_case_id = db.Column(db.Integer, db.ForeignKey("heritage_cases.id"))
    proposed = db.Column(db.JSON, nullable=False, default=dict)
    statement = db.Column(db.Text, nullable=False)
    source_title = db.Column(db.String(250))
    source_url = db.Column(db.Text)
    status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    review_note = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    reviewed_at = db.Column(db.DateTime(timezone=True))


class HeritageReviewEvent(db.Model):
    """追加保存社区和编辑审核的裁决者、动作、对象与备注。"""
    __tablename__ = "heritage_review_events"
    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(32), nullable=False, index=True)
    target_id = db.Column(db.String(80), nullable=False, index=True)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    action = db.Column(db.String(24), nullable=False)
    note = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)

"""建立可单独托管的博物馆服务。"""
import fcntl
import hmac
import os
import secrets
from pathlib import Path
from .sponsors import placement
from .traffic import check_traffic
from werkzeug.middleware.proxy_fix import ProxyFix
from flask import Flask, abort, g, request, session
from .models import db, User

LOCALES = {"en":"English", "zh":"中文", "es":"Español", "pt":"Português", "fr":"Français", "ja":"日本語", "ko":"한국어"}

def translate(en, zh, es, pt, fr, ja, ko):
    """按照当前访问者选择的页面语言呈现界面。"""
    return dict(zip(LOCALES, (en, zh, es, pt, fr, ja, ko))).get(getattr(g,"lang","en"), en)

def create_app(config=None):
    """配置数据库、签名密钥、请求保护以及四个展馆入口。"""
    app = Flask(__name__, static_url_path="/memes/static")
    data = Path(os.getenv("MUSEUM_DATA_DIR", Path(app.instance_path) / "data"))
    app.config.from_mapping(DATA_DIR=str(data), SQLALCHEMY_DATABASE_URI=os.getenv("DATABASE_URL",f"sqlite:///{data}/museum.db"),
        SECRET_KEY=os.getenv("MUSEUM_SECRET_KEY"), PUBLIC_ORIGIN=os.getenv("PUBLIC_ORIGIN","https://trends-world.com").rstrip("/"),
        SESSION_COOKIE_NAME="museum_session", SESSION_COOKIE_PATH="/memes/", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",SESSION_COOKIE_SECURE=os.getenv("MUSEUM_HTTPS","0")=="1",
        MAX_CONTENT_LENGTH=18*1024*1024, SQLALCHEMY_TRACK_MODIFICATIONS=False)
    if os.getenv("MUSEUM_TRUST_PROXY")=="1":
        app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1)
    if os.getenv("OLLAMA_URL"):
        from .services.ollama import OllamaReviewer
        reviewer=OllamaReviewer(os.environ["OLLAMA_URL"],os.getenv("OLLAMA_MODEL","gemma3:4b"))
        app.config.update(AI_MODERATION_ADAPTER=reviewer,STUDIO_AI_PREFLIGHT=reviewer.screen_canvas)
    if os.getenv("MUSEUM_DIFFUSION_URL"):
        from .services.generation import ImageToImage
        app.config["STUDIO_AI_CREATOR"]=ImageToImage(os.environ["MUSEUM_DIFFUSION_URL"])
    if config:
        app.config.update(config)
    data = Path(app.config["DATA_DIR"])
    data.mkdir(parents=True,exist_ok=True)
    if not app.config["SECRET_KEY"]:
        key = data / "session-key"
        with os.fdopen(os.open(key,os.O_CREAT|os.O_RDWR,0o600),"r+") as out:
            fcntl.flock(out,fcntl.LOCK_EX)
            value=out.read().strip()
            if not value:
                value=secrets.token_hex(48)
                out.seek(0)
                out.write(value)
                out.flush()
                os.fsync(out.fileno())
            app.config["SECRET_KEY"]=value
    db.init_app(app)
    from . import public, community, studio, trends, work_edits
    from . import atlas, similarity, engagement, dimension, heritage, radar
    for module in (public,community,studio,work_edits,atlas,dimension,heritage,radar):
        app.register_blueprint(module.bp,url_prefix="/memes")
    atlas.install(app)
    similarity.install(app)
    dimension.install(app)
    heritage.install(app)
    radar.install(app)
    @app.before_request
    def protect():
        """保护所有写入并限制语言路径。"""
        lang=(request.view_args or {}).get("lang","en")
        if lang not in LOCALES:
            abort(404)
        g.lang=lang
        g.user=db.session.get(User,session["uid"]) if session.get("uid") else None
        if request.method in {"POST","PUT","PATCH","DELETE"}:
            expected=session.get("csrf","")
            supplied=request.form.get("csrf_token") or request.form.get("_csrf") or request.headers.get("X-CSRF-Token","")
            if not expected or not supplied.isascii() or not hmac.compare_digest(expected,supplied):
                abort(400)
            check_traffic()
    @app.context_processor
    def globals_for_page():
        """向所有页面提供语言、永久地址和会话保护。"""
        def token():
            """创建当前会话的防伪令牌。"""
            if "csrf" not in session:
                session["csrf"]=secrets.token_urlsafe(32)
            return session["csrf"]
        meta={}
        if request.endpoint=="studio.studio" and request.method=="GET" and not request.args:
            origin=app.config["PUBLIC_ORIGIN"]
            meta={"indexable":True,"canonical":origin+request.path,"alternates":{code:f"{origin}/memes/{code}/studio/" for code in LOCALES},"description":translate("Make captions, collages and animated remixes.","制作配字、拼图和动态表情。","Crea collages, textos y animaciones.","Crie colagens, textos e animações.","Créez des collages, légendes et animations.","文字入り画像、コラージュやアニメを作成。","자막, 콜라주, 애니메이션 만들기.")}
        return dict(**meta,lang=g.lang,L=translate,locales=LOCALES,csrf_token=token,origin=app.config["PUBLIC_ORIGIN"],viewer=g.user,sponsor=placement(g.lang))
    @app.after_request
    def headers(response):
        """隔离私有响应并防止浏览器推断上传文件类型。"""
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"]="SAMEORIGIN"
        if request.endpoint and (request.endpoint.startswith("community.") or request.endpoint.startswith("studio.")) or g.get("user"):
            response.headers["Cache-Control"]="private, no-store"
        return response
    from .ops import grant_review
    from .weekly import weekly_command, screen_command
    from .cover_queue import cover_command
    app.cli.add_command(cover_command)
    app.cli.add_command(screen_command)
    app.cli.add_command(weekly_command)
    app.cli.add_command(grant_review)
    @app.cli.command("init-museum")
    def initialize():
        """初始化数据库与可复现的馆藏。"""
        from .bootstrap import initialize_database
        initialize_database()
    return app

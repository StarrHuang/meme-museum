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
    if os.getenv("MUSEUM_LOCAL_SCREEN_MODEL_DIR"):
        from .services.local_screen import screen_canvas
        from .services.intake_screen import moderate
        app.config["STUDIO_AI_PREFLIGHT"] = screen_canvas
        if not os.getenv("AI_MODERATION_URL"):
            app.config["AI_MODERATION_ADAPTER"] = moderate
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
        # 只有这两份版本固定的公开文件与登录态无关。更新内容时须一起变更版本号。
        if (request.endpoint == 'static' and request.method in ('GET', 'HEAD')
                and ((request.view_args['filename'] == 'visual/encoder-v1.bin' and not request.query_string)
                     or (request.view_args['filename'] == 'visual/encoder.js' and request.query_string == b'v=1'))):
            g.user = None
            g.visual_asset = True
            return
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
        return dict(lang=g.lang,L=translate,locales=LOCALES,csrf_token=token,origin=app.config["PUBLIC_ORIGIN"],viewer=g.user,sponsor=placement(g.lang))
    @app.after_request
    def headers(response):
        """隔离私有响应并防止浏览器推断上传文件类型。"""
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"]="SAMEORIGIN"
        if g.get("visual_asset") and response.status_code in (200, 304):
            response.headers["Cache-Control"]="private, max-age=604800, immutable"
        elif request.endpoint and (request.endpoint.startswith("community.") or request.endpoint.startswith("studio.")) or g.get("user"):
            response.headers["Cache-Control"]="private, no-store"
        return response
    from .ops import grant_review
    from .visual_proof import proof_command
    app.cli.add_command(proof_command)
    from .intake import intake_command
    app.cli.add_command(intake_command)
    from .creator_intake import creator_intake_command
    app.cli.add_command(creator_intake_command)
    from .social_edition import social_edition_command
    app.cli.add_command(social_edition_command)
    from .observations import visual_posts_command
    app.cli.add_command(visual_posts_command)
    from .discovery_pool import discovery_pool_command
    app.cli.add_command(discovery_pool_command)
    from .scout import scout_command
    app.cli.add_command(scout_command)

    @app.cli.command("english-status")
    def english_status():
        """读取英文命中、待核线索和覆盖率，不发起采集。"""
        import json
        from .english import current
        from .public import public_entries
        print(json.dumps(current(public_entries().all()),default=str,ensure_ascii=False))

    @app.cli.command("social-status")
    def social_status():
        """输出中文榜单的未建档线索及可复核名次。"""
        from .social import report
        import json
        print(json.dumps(report(),ensure_ascii=False))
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

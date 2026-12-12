"""建立可复现的基础档案与真实趋势快照。"""
from .editions import register_editions
from .collections import seed_collections
from .covers import seed_official_covers
from .exhibitions import seed_exhibitions
from .frog import seed_frog
from .models import db, Entry, Work, User
from .trends import seed_portable_data
from .studio import seed_exhibit
from .assist import seed_ai_assist_exhibit
from .regions import import_regions

def initialize_database():
    """幂等初始化馆藏和已公布观测。"""
    db.create_all()
    seed_portable_data()
    import_regions()
    seed_exhibit(db, Entry, Work, User)
    seed_ai_assist_exhibit(db, Entry, Work, User)
    seed_frog()
    seed_exhibitions()
    seed_collections()
    seed_official_covers()
    register_editions()
    from .visual_proof import apply_proof
    apply_proof()

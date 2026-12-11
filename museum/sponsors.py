"""读取运营者配置的赞助位，链接和广告素材均与排名隔离。"""
import json
from pathlib import Path
from urllib.parse import urlsplit
from flask import current_app

def placement(lang):
    """只显示运营者显式配置且仍有效的纯文本广告。"""
    path=Path(current_app.config["DATA_DIR"])/"sponsors.json"
    if not path.is_file():
        return None
    try:
        obj=json.loads(path.read_text()).get(lang,{})
        if not isinstance(obj.get("text"),str) or urlsplit(obj.get("url","")).scheme!="https":
            return None
        return obj
    except (ValueError,TypeError,OSError,AttributeError):
        return None

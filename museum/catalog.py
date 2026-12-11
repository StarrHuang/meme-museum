"""可审核的基础档案目录及数据库初始化。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from museum.models import Entry, db


DATA_DIR = Path(__file__).parent / "data"
CATALOG_PATH = DATA_DIR / "catalog.json"


def load_catalog() -> list[dict[str, Any]]:
    """读取随应用打包的来源标注档案，不依赖运行时网络。"""
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def init_catalog(session=None) -> int:
    """幂等导入基础档案；现有记录不覆盖，所有候选保持待人工审核状态。"""
    session = session or db.session
    inserted = 0
    for item in load_catalog():
        if session.get(Entry, item["slug"]) is not None:
            continue
        entry = Entry(
            slug=item["slug"],
            kind=item["kind"],
            status="basic",
            names=item["names"],
            summaries=item["summaries"],
            sources=item["sources"],
            owner_id=None,
            details=item.get("details", {}),
        )
        session.add(entry)
        inserted += 1
    if inserted:
        session.commit()
    return inserted


def catalog_by_slug() -> dict[str, dict[str, Any]]:
    """返回目录 slug 到档案内容的映射，供趋势首次上榜时建档。"""
    return {item["slug"]: item for item in load_catalog()}

"""验证锁定角色参考特征的来源边界和公开索引行为。"""
import json
from pathlib import Path

from museum import create_app
from museum.bootstrap import initialize_database


def test_visual_reference_manifest_is_bounded_and_traceable():
    """清单只包含锁定的四条独立参考，并保留来源与 SHA。"""
    path=Path(__file__).parents[1]/"museum"/"data"/"visual-references.json"
    rows=json.loads(path.read_text(encoding="utf-8"))["references"]
    expected={
        "capylulu":{
            "https://www.sina.cn/news/detail/5288738588201796.html":{
                "5f1feda7cd03babb9bf270ad99956e9e9341d0115aa21051319aedcf6dac4885",
                "664883bb5faf772bcd19dabc2d1c108cfccb07a1f56ecb181e8228642e1e101a",
            }
        },
        "milky-frog":{
            "https://works.cohub.live/w/0d0f026e-322c-4d1b-bd87-3d67c2ba7454/milk-frog-wiki/839b74847078/content/index.html":{
                "4247d355fae1df84de902fe55ddd8b9fe25d5c6415b93de320b75b965e3dc5a4",
                "d1789a8d3924954e65353115b463a785fee2fc6c6ece8478e2f52e0d2ce722cd",
            }
        },
    }
    assert len(rows)==4
    assert {(row["slug"],row["source"],row["sha256"]) for row in rows}=={
        (slug,source,digest)
        for slug,sources in expected.items()
        for source,digests in sources.items()
        for digest in digests
    }
    assert all(len(__import__("base64").b64decode(row["vector"],validate=True))==432 for row in rows)


def test_public_visual_index_exposes_only_valid_public_role_references(tmp_path):
    """参考向量仅附在对应的公开角色条目，原索引字段继续可用。"""
    app=create_app({"TESTING":True,"DATA_DIR":str(tmp_path),"SQLALCHEMY_DATABASE_URI":"sqlite://"})
    with app.app_context():
        initialize_database()
    items=app.test_client().get("/memes/zh/api/v1/visual-index").json["items"]
    by_slug={}
    for item in items:
        assert len(item["vector"])>0
        by_slug.setdefault(item["slug"],[]).append(item)
    for slug in ("capylulu","milky-frog"):
        matching=[item for item in by_slug[slug] if item.get("references")]
        assert matching
        assert all(len(item["references"])==2 for item in matching)
        assert all(item["id"].startswith("wiki/") for item in matching)
    assert not any(item.get("references") for slug,entries in by_slug.items() if slug not in {"capylulu","milky-frog"} for item in entries)

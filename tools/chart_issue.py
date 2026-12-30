"""从已验证日档生成待核对的周、月刊。此命令不改数据库，不联网，也不对外发帖。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

from museum.chart_issues import build, coverage, score


def load_public(path):
    """读取公开档案导出文件，或沿用站内的公开筛选规则。"""
    if path:
        return [SimpleNamespace(**json.loads(s)) for s in path.read_text().splitlines() if s.strip()]
    from museum import create_app
    from museum.public import public_entries
    app = create_app()
    with app.app_context():
        return [SimpleNamespace(slug=r.slug, names=r.names, details=r.details) for r in public_entries()]


def main():
    """输出带日期的新文件和完整计数。复核后随版本发布，拒绝覆盖同一期。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("weekly", "monthly"))
    parser.add_argument("end", help="YYYY-MM-DD")
    parser.add_argument("--daily", type=Path, required=True)
    parser.add_argument("--entries", type=Path, help="公开档案 JSON Lines，省略时读站内数据库")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.end >= datetime.now(timezone.utc).date().isoformat():
        parser.error("只能使用已结束的日期")
    raw = {}
    for name in ("social", "english"):
        data = json.loads((args.daily / f"{name}-days.json").read_text())
        if raw.keys() & data.keys():
            parser.error("重复榜单")
        raw.update(data)
    issue = build(load_public(args.entries), raw, args.kind, args.end)
    args.out.mkdir(exist_ok=True, parents=True)
    file = args.out / f"{args.kind}-{args.end}.json"
    with file.open("x", encoding="utf-8") as stream:
        json.dump(issue, stream, ensure_ascii=False, indent=1, sort_keys=True)
        stream.write("\n")
    print(file.name, coverage(issue), issue["rejected"])
    for row in score(issue):
        print(row["rank"], row["slug"], row["count"])


if __name__ == "__main__":
    main()

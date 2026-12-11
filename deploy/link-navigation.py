"""向已核对的 Trends World 侧栏加入博物馆入口，并保留可恢复副本。"""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil

def main():
    """按当前宿主侧栏结构添加一条链接，未知结构停止。"""
    parser=argparse.ArgumentParser()
    parser.add_argument("app_js",type=Path)
    parser.add_argument("backup_dir",type=Path)
    args=parser.parse_args()
    old=args.app_js.read_text()
    if 'href="/memes/"' in old:
        return
    marker="""'<div class="sidebar-bottom">"""
    if old.count(marker)!=1:
        raise SystemExit("Sidebar changed; inspect live navigation before editing")
    backup=args.backup_dir/datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")/args.app_js.resolve().relative_to("/")
    backup.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(args.app_js,backup)
    args.app_js.write_text(old.replace(marker,"""'<a class="nav-item" href="/memes/">Meme Museum ↗</a>' +\n        """+marker))
    print(backup)
if __name__=="__main__":
    main()

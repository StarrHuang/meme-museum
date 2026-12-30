"""编辑端生成多语言榜图。仅打开本地脚本，线上服务不安装浏览器。"""
import argparse
from base64 import b64decode
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, g
from playwright.sync_api import sync_playwright

from museum import LOCALES, chart_issues as charts, press
from museum.public import display_name
from tools.chart_issue import load_public


def packets(entries, origin, selected=None):
    """依次交付每一期、每个语言的制图参数，顺序处理限制峰值内存。"""
    app = Flask(__name__)
    app.config["PUBLIC_ORIGIN"] = origin
    public = {e.slug: e for e in entries}
    with app.app_context():
        for (kind, end), issue in charts.visible(public).items():
            if selected and selected != f"{kind}-{end}":
                continue
            rows = charts.score(issue)
            for lang in LOCALES:
                g.lang = lang
                names = {row["slug"]: display_name(public[row["slug"]]) for row in rows}
                data = press.issue_packet(issue, rows, names)
                yield press.graphic_path(data), data


def render(items, directory):
    """使用与分享面板相同的画布。禁止页面访问外网和覆盖已发布图片。"""
    static = Path(__file__).resolve().parents[1] / "museum" / "static"
    root = "http://localhost/"
    def local(route):
        """只加载经过指定的项目脚本。"""
        url = route.request.url.split("?")[0]
        if url == root:
            route.fulfill(content_type="text/html", body='<meta charset=utf-8><canvas></canvas>')
        elif url in {root + file for file in ("press-art.js", "museum-qr.js")}:
            route.fulfill(content_type="text/javascript", path=static / url[len(root):])
        else:
            route.abort()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.route("**/*", local)
        page.goto(root)
        directory.mkdir(exist_ok=True, parents=True)
        for file, packet in items:
            output = directory / file.name
            if output.exists():
                continue
            png = page.evaluate("""async data => {
               const {paint}=await import('./press-art.js')
               const canvas=document.querySelector('canvas')
               await paint(canvas, data)
               return canvas.toDataURL().split(',')[1]
            }""", packet)
            with output.open("xb") as stream:
                stream.write(b64decode(png, validate=True))
            print(output.name)
        browser.close()


def main():
    """仅为已发布且引用对象可见的刊期生成本域名预览。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entries", type=Path)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--only", help="weekly-YYYY-MM-DD 或 monthly-YYYY-MM-DD")
    parser.add_argument("--out", type=Path, default=charts.ROOT / "images")
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.query or url.fragment or url.path not in ("", "/")):
        parser.error("请输入公开 HTTPS 站点地址")
    selected = list(packets(load_public(args.entries), args.origin.rstrip("/"), args.only))
    if not selected:
        parser.error("没有与当前馆藏匹配的刊期")
    render(selected, args.out)


if __name__ == "__main__":
    main()

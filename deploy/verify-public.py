"""从未登录访客视角验证模块发布状态及抓取隔离。"""
import argparse
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree as ET
import requests

class Head(HTMLParser):
    """收集可索引页面的基础标注。"""
    def __init__(self):
        """初始化观测到的链接与抓取指令。"""
        super().__init__()
        self.canonical=None
        self.languages=set()
        self.noindex=False
    def handle_starttag(self,tag,attributes):
        """解析 canonical、hreflang 与 meta robots。"""
        attr=dict(attributes)
        if tag=="link" and attr.get("rel")=="canonical":
            self.canonical=attr.get("href")
        if tag=="link" and attr.get("rel")=="alternate":
            self.languages.add(attr.get("hreflang"))
        if tag=="meta" and attr.get("name")=="robots":
            self.noindex="noindex" in attr.get("content","")

def main():
    """验证 HTML 与路径归属，防止把主站兜底的 HTTP 200 视作部署成功。"""
    parser=argparse.ArgumentParser()
    parser.add_argument("origin")
    parser.add_argument("--canonical-origin")
    args=parser.parse_args()
    origin=args.origin.rstrip("/")
    canonical=(args.canonical_origin or origin).rstrip("/")
    s=requests.Session()
    robots=s.get(origin+"/robots.txt",timeout=12)
    robots.raise_for_status()
    rb=RobotFileParser()
    rb.parse(robots.text.splitlines())
    if not rb.can_fetch("Googlebot",origin+"/memes/en/") or rb.can_fetch("Googlebot",origin+"/cockpit/"):
        raise SystemExit("Host robots rules do not isolate the museum")
    response=s.get(origin+"/memes/sitemap.xml",timeout=12)
    response.raise_for_status()
    tree=ET.fromstring(response.content)
    urls=[n.text for n in tree.iter() if n.tag.endswith("}loc")]
    if tree.tag.endswith("}sitemapindex"):
        parts=urls
        urls=[]
        for part in parts:
            result=s.get(origin+urlsplit(part).path,timeout=12)
            result.raise_for_status()
            urls.extend(n.text for n in ET.fromstring(result.content).iter() if n.tag.endswith("}loc"))
    if not urls:
        raise SystemExit("Empty sitemap")
    for url in urls:
        if not url.startswith(canonical+"/memes/"):
            raise SystemExit("Unexpected canonical origin or path")
        r=s.get(origin+urlsplit(url).path,timeout=12)
        r.raise_for_status()
        meta=Head()
        meta.feed(r.text)
        if meta.canonical!=url or meta.languages!={"en","zh","es","pt","fr","ja","ko","x-default"} or meta.noindex or "noindex" in r.headers.get("X-Robots-Tag",""):
            raise SystemExit("Public metadata mismatch: "+url)
    print(f"Verified {len(urls)} public URLs and host robots isolation.")

if __name__=="__main__":
    main()

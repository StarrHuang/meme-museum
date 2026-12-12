"""验证资料线索逐页核对角色、不猜出处、每个候选请求不超过两次。"""
from hashlib import sha1, sha256
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import pytest
import requests

from museum.reference_leads import find_art, find_leads


def _candidate():
    """构造包含跨语种浏览量和一条误指原作者照片的候选。"""
    return dict(qid="Q123", titles={"en": "Blue Cat", "zh": "蓝猫", "ja": "青猫"},
                claims={"P18": ["Author.jpg"]}, evidence=[{"lang": "ja", "views": 200}])


def _response(body, qid="Q123", code=200):
    """模拟原条目中的页面身份配置和正文。"""
    config = '<script>mw.config.set({"wgWikibaseItemId":"' + qid + '"})</script>'
    return SimpleNamespace(status_code=code, content=(config + body).encode())


@patch("museum.reference_leads.requests.get")
def test_real_targets_only_and_stop_early(get):
    """文件页、实际原文锚点和匹配角色的引文都命中时，不再请求第二语种。"""
    get.return_value = _response("""
        <h2 id="Before_creation">Before the world's creation</h2>
        <h2 id="Appearance">Appearance</h2>
        <a class="mw-file-description" href="/wiki/File:Author.jpg"></a>
        <a class="mw-file-description" href="/wiki/File:Blue_Cat_cosplay.jpg"></a>
        <a class="mw-file-description" href="/wiki/File:Blue_Cat.png"></a>
        <a class="external text" href="https://example.org/dog">Brown Dog meme</a>
        <a class="external text" href="https://example.org/news">Why <i>Blue Cat</i> is a meme</a>""")
    rows = find_leads(_candidate())
    assert {row["role"]: row["url"] for row in rows} == {
        "art": "https://en.wikipedia.org/wiki/File:Blue_Cat.png",
        "design": "https://en.wikipedia.org/wiki/Blue_Cat#Appearance",
        "meme": "https://example.org/news",
    }
    assert all(set(row) == {"role", "title", "url"} for row in rows)
    assert get.call_count == 1 and get.call_args.kwargs["allow_redirects"] is False


@patch("museum.reference_leads.requests.get")
def test_different_qid_and_secondary_language(get):
    """同名不同编号排除，流量最高的备选语种可通过图注确认文件页线索。"""
    get.side_effect = [_response('<h2 id="Creation">Creation</h2>', "Q124"), _response("""
        <td class="infobox-image">
          <a class="mw-file-description" href="/wiki/ファイル:Nyanko.png"></a>
          <div class="infobox-caption">青猫</div>
        </td>
        <h2 id="Sketch">デザイン</h2>""")]
    rows = find_leads(_candidate())
    assert [row["role"] for row in rows] == ["art", "design"]
    assert all(row["url"].startswith("https://ja.wikipedia.org/wiki/") for row in rows)
    assert rows[1]["url"].endswith("#Sketch") and get.call_count == 2


@patch("museum.reference_leads.requests.get")
def test_no_guessed_sources_or_external_image_hosts(get):
    """过滤正文伪造编号、非 HTTPS 引文、图片直链和带凭据的地址。"""
    get.side_effect = [SimpleNamespace(status_code=200, content=b'{"wgWikibaseItemId":"Q123"}'
                                      b'<h2 id="x">Design</h2>'), _response("""
        <a class="external" href="http://example.org/unsafe">Blue Cat meme</a>
        <a class="external" href="https://x@example.org/unsafe">Blue Cat meme</a>
        <a class="mw-file-description" href="https://x.org/wiki/File:Blue_Cat.jpg"></a>
        <img src="https://x.org/art.jpg">
        <h2>Creation</h2>""")]
    assert find_leads(_candidate()) == []
    assert get.call_count == 2


@patch("museum.reference_leads.requests.get")
def test_skip_bad_candidate_or_unavailable_page(get):
    """无效编号不发请求，限流与超时不重试或拖垮周任务。"""
    assert find_leads({"qid": "wrong", "titles": {"en": "Blue Cat"}}) == []
    get.assert_not_called()
    get.side_effect = [requests.Timeout(), _response('<h2 id="Creation">Creation</h2>', code=429)]
    assert find_leads(_candidate()) == [] and get.call_count == 2


@pytest.mark.parametrize("lang,heading", [
    ("zh", "外貌与设计"), ("es", "Diseño"), ("pt", "Aparência"), ("fr", "Création"),
    ("ko", "디자인"), ("en", "Development"), ("ja", "制作背景"),
])
def test_supported_languages(lang, heading):
    """各语言只取原文存在的锚点，忽略非馆藏语种。"""
    candidate = {"qid": "Q123", "titles": {lang: "Cat", "other": "Cat"}}
    with patch("museum.reference_leads.requests.get", return_value=_response(f'<h2 id="Bio">{heading}</h2>')) as get:
        assert find_leads(candidate) == [
            dict(role="design", title=f"Cat · {heading}", url=f"https://{lang}.wikipedia.org/wiki/Cat#Bio")]
        assert get.call_count == 1


class _Stream:
    """仿真受内存上限约束的响应，不读网络。"""

    def __init__(self, body, mime="application/json", status=200):
        """提供类型、长度和内容。"""
        self.raw = body
        self.headers = {"Content-Type": mime, "Content-Length": str(len(body))}
        self.status_code = status

    def __enter__(self):
        """模拟 requests 的上下文管理器。"""
        return self

    def __exit__(self, *args):
        """不屏蔽解析异常。"""
        return False

    def iter_content(self, size):
        """按块输出，支持测试伪造文件大小。"""
        for i in range(0, len(self.raw), size):
            yield self.raw[i:i+size]


@pytest.fixture
def image_data():
    """用内存图片模拟开放授权的原件及文件说明。"""
    output = BytesIO()
    Image.new("RGB", (96, 128), "blue").save(output, "JPEG")
    content = output.getvalue()
    image = "https://upload.wikimedia.org/wikipedia/commons/b/be/Blue_Cat.jpg"
    lead = dict(role="art", title="Blue Cat", url="https://en.wikipedia.org/wiki/File:Blue_Cat.jpg")
    info = dict(sha1=sha1(content).hexdigest(), url=image, width=96, height=128, mime="image/jpeg",
                size=len(content), extmetadata={"Artist": {"value": "<b>Cat &amp; Co</b>"},
                                               "LicenseShortName": {"value": "CC0"},
                                               "LicenseUrl": {"value": "http://creativecommons.org/publicdomain/zero/1.0/"}})
    return lead, info, content


def _metadata_reply(info, name="File:Blue Cat.jpg"):
    """共享文件在本地维基中可标记 missing，实际文件记录来自共享仓库。"""
    page = {"ns": 6, "title": name, "imagerepository": "shared", "missing": True, "imageinfo": [info]}
    return _Stream(json.dumps({"query": {"pages": [page]}}).encode())


@patch("museum.reference_leads.requests.get")
def test_art_check_with_open_license_still_requires_review(get, image_data):
    """开放协议也不能自动通过角色身份审核。"""
    lead, info, content = image_data
    get.side_effect = [_metadata_reply(info), _Stream(content, "image/jpeg")]
    result, = find_art(_candidate(), [lead])
    assert result == dict(**lead, image=info["url"], qid="Q123", credit="Cat & Co", width=96, height=128,
                          mime="image/jpeg", sha256=sha256(content).hexdigest(), license="CC0",
                          license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                          rights_status="open_candidate", state="needs_review", preview=False)
    assert get.call_count == 2 and all(not c.kwargs["allow_redirects"] and c.kwargs["stream"]
                                       for c in get.call_args_list)


@pytest.mark.parametrize("license_name,status", [("Fair use", "restricted"), ("CC BY-NC 4.0", "restricted"),
                                                  ("", "unknown"), ("CC BY-SA 3.0", "unknown")])
@patch("museum.reference_leads.requests.get")
def test_unknown_license_is_not_granted(get, image_data, license_name, status):
    """未知条款或许可名与链接不符，一律按待核处理。"""
    lead, info, content = image_data
    info["extmetadata"]["LicenseShortName"]["value"] = license_name
    get.side_effect = [_metadata_reply(info), _Stream(content, "image/jpeg")]
    result, = find_art(_candidate(), [lead])
    assert result["rights_status"] == status and result["state"] == "needs_review"


@patch("museum.reference_leads.requests.get")
def test_art_check_only_requests_bounded_thumbnail(get, image_data):
    """大图使用接口明确提供的缩略图，哈希与实际展示尺寸来自缩略图。"""
    lead, info, content = image_data
    thumb = "https://thumb.wikimedia.org/wikipedia/commons/thumb/b/be/Blue_Cat.jpg/96px-Blue_Cat.jpg"
    info.update(thumburl=thumb, size=8_000_000, width=3000, height=4000, sha1="not-a-thumbnail-digest")
    get.side_effect = [_metadata_reply(info), _Stream(content, "image/jpeg")]
    result, = find_art(_candidate(), [lead])
    assert result["image"] == thumb and result["preview"] and get.call_args.args[0] == thumb
    assert result["width"] == 96 and result["height"] == 128 and result["sha256"] == sha256(content).hexdigest()


@patch("museum.reference_leads.requests.get")
def test_art_disallows_untrusted_leads_or_human(get, image_data):
    """在请求之前排除同名作者、扮演者、任意域名和模板。"""
    lead, _, _ = image_data
    for url in ("https://example.org/wiki/File:Blue_Cat.jpg", "https://localhost/wiki/File:Blue_Cat.jpg",
                "https://en.wikipedia.org/wiki/File:Blue_Cat.jpg?foo", "https://en.wikipedia.org/wiki/File:Actor.jpg",
                "https://en.wikipedia.org/wiki/File:Blue_Cat%7CFile:Other.jpg"):
        assert not find_art(_candidate(), [{**lead, "url": url}])
    assert not find_art(_candidate(), [dict(lead, title="Blue Cat cosplay")])
    assert not find_art(dict(_candidate(), claims={"P31": ["Q5"]}), [lead])
    assert not find_art(dict(_candidate(), kind="template"), [lead])
    assert not find_art(dict(_candidate(), qid="?"), [lead])
    get.assert_not_called()


@pytest.mark.parametrize("bad", [{"width": 156}, {"sha1": "changed"}, {"mime": "image/png"}, {"size": 0},
                                  {"url": "https://untrusted.example/Blue_Cat.jpg"},
                                  {"url": "https://upload.wikimedia.org/wikipedia/en/b/be/Other.jpg"}])
@patch("museum.reference_leads.requests.get")
def test_wrong_dimensions_hash_host_or_type_ignored(get, image_data, bad):
    """从来源到文件字节任何一处不一致都放弃候选。"""
    lead, info, content = image_data
    get.side_effect = [_metadata_reply(dict(info, **bad)), _Stream(content, "image/jpeg")]
    assert find_art(_candidate(), [lead]) == []
    assert get.call_count == (1 if "url" in bad else 2)


@patch("museum.reference_leads.requests.get")
def test_unavailable_redirect_oversize_and_truncated_never_accepted(get, image_data):
    """失败、重定向或宣称小文件却超预算时不追随也不重试。"""
    lead, info, content = image_data
    oversized = _Stream(content + bytes(2_000_001), "image/jpeg")
    oversized.headers["Content-Length"] = "10"
    for reply in (_Stream(content, "image/jpeg", 302), _Stream(b"not an image"), requests.Timeout(), oversized):
        get.side_effect = [_metadata_reply(info), reply]
        assert not find_art(_candidate(), [lead])
    get.side_effect = [_metadata_reply(info, "File:Not a cat.jpg")]
    assert not find_art(_candidate(), [lead])

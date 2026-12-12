"""验证资料线索逐页核对角色、不猜出处、每个候选请求不超过两次。"""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from museum.reference_leads import find_leads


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

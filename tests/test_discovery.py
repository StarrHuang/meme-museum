"""检验周榜抓取、精确消歧、证据留存与免请求回放。"""

from datetime import date, timedelta
import json

import pytest

from museum import discovery as source


WEEK = date(2026, 1, 5)


class _Response:
    """在离线测试中模拟公开端点。"""

    def __init__(self, body, status=200):
        """保留数据与 HTTP 状态以检查错误处理。"""
        self.body, self.status_code = body, status

    def json(self):
        """返回已准备的服务端载荷。"""
        return self.body


def _claim(value, rank="normal"):
    """构造带等级的实体、日期或图像声明。"""
    return {"rank": rank, "mainsnak": {"snaktype": "value", "datavalue": {"value": value}}}


def _item(qid, title, *classes, description="fictional character"):
    """模拟标题、名称与类型不一定一致的同名条目。"""
    return dict(id=qid, labels={"en": {"value": title}},
                descriptions={"en": {"value": description}},
                sitelinks={"enwiki": {"title": title}},
                claims={"P31": [_claim({"id": cls}) for cls in classes]})


def _day(url, titles=("Hero_(character)", "Person")):
    """根据请求构造每天观测，保留页面原始下划线。"""
    project, access, year, month, day = url.split("/")[-5:]
    articles = [dict(article=title, views=100 - i, rank=i + 1) for i, title in enumerate(titles)]
    return {"items": [dict(project=project, access=access, year=year, month=month, day=day, articles=articles)]}


def _mock(monkeypatch, response):
    """模拟一次性连接并关闭测试中的真实等待。"""
    monkeypatch.setattr(source.requests.Session, "get", response)
    monkeypatch.setattr(source.time, "sleep", lambda _: None)


def test_merge_by_exact_sitelink_and_replay_without_network(tmp_path, monkeypatch):
    """跨版同一实体只出一份，不能丢失任一天、任何版本或第一手属性。"""
    hero = _item("Q111", "Hero (character)", "Q15773347")
    hero["sitelinks"]["jawiki"] = {"title": "主人公"}
    hero["claims"].update(P4584=[_claim({"id": "Q222"})], P18=[_claim("Hero.svg")],
                          P571=[_claim({"time": "+1987-00-00T00:00:00Z", "precision": 9})],
                          P170=[_claim({"id": "Q555"}, "deprecated")])
    actor = _item("Q101", "Person", "Q5", "Q15773347")
    calls = []

    def respond(session, url, params, **options):
        """让两语种都发现同一个 QID，同时填入错误的真人类型作为反例。"""
        calls.append(url)
        assert options["allow_redirects"] is False
        if url.startswith(source.TOP):
            return _Response(_day(url, ("主人公",)) if "ja.wikipedia" in url else _day(url))
        if params.get("prop") == "pageprops":
            return _Response({"query": {"pages": [dict(ns=0, title=params["titles"],
                                                       pageprops={"wikibase_item": "Q111"})]}})
        assert url == source.WIKIDATA
        if params["props"] == "labels":
            return _Response({"entities": {"Q222": {"labels": {"en": {"value": "First book"}}}}})
        if "sites" in params:
            assert params["titles"] in ("Hero (character)|Person", "主人公")
        else:
            assert set(params["ids"].split("|")) == {"Q111", "Q101"}
        return _Response({"entities": {"Q111": hero, "Q101": actor}})

    _mock(monkeypatch, respond)
    result = source.discover_week(WEEK, languages=["en", "ja", "ja"], cache_dir=tmp_path)
    assert result["requests"] == len(calls) == 20
    assert result["coverage"]["observed_days"] == result["coverage"]["expected_days"] == 14
    assert result["coverage"]["pages_checked"] == 3
    assert result["coverage"]["titles_expected"] == result["coverage"]["titles_verified"] == 2
    assert result["coverage"]["title_gaps"] == []
    item, = result["candidates"]
    assert item["kind"] == "character" and item["qid"] == "Q111"
    assert item["claims"] == {"P31": ["Q15773347"], "P18": ["Hero.svg"], "P571": ["1987"], "P4584": ["Q222"]}
    assert item["claim_labels"] == {"Q222": {"en": "First book"}}
    assert len(item["evidence"]) == 14
    assert item["evidence"][0] == dict(url=source.TOP + "/en.wikipedia/all-access/2026/01/05",
                                      title="Hero (character)", date="2026-01-05", rank=1, lang="en", views=100)
    assert item["evidence"][-1]["title"] == "主人公"
    replay = source.discover_week(WEEK, languages=["en", "ja"], request_budget=0, cache_dir=tmp_path)
    assert replay["requests"] == 0 and replay["coverage"]["cache_hits"] == len(calls)
    assert replay["candidates"] == result["candidates"]
    assert json.loads(json.dumps(replay)) == replay


def test_template_and_character_types_ignore_conflicting_or_deprecated_claims(monkeypatch):
    """照片模板可建档，泛网络模因、混合实体、人物或错误同名页不能入榜。"""
    entities = [_item("Q1", "Photo meme", "Q2927074", "Q125191", description="Internet meme"),
                _item("Q2", "Comic hero", "Q1114461", "Q2927074"),
                _item("Q3", "Brand", "Q431289", "Q2927074"),
                _item("Q4", "Phrase", "Q2927074", description="Internet meme"),
                _item("Q6", "Retired", "Q123"),
                _item("Q7", "Stage name", "Q5", "Q95074"),
                _item("Q8", "Collective", "Q14514600", "Q95074"),
                _item("Q9", "Movie", "Q11424", "Q15773347"),
                _item("Q10", "Index", "Q4167410", "Q95074"),
                _item("Q11", "Software", "Q1897589", "Q15632617"),
                _item("Q12", "Hero (character)", "Q95074"),
                _item("Q13", "Name", "Q95074")]
    entities[4]["claims"]["P31"].append(_claim({"id": "Q95074"}, "deprecated"))
    calls = []

    def respond(session, url, params, **options):
        """改动第二次查询中的站点链接，模拟同名条目发生漂移。"""
        calls.append(params["props"])
        if "ids" in params:
            assert "Q12" not in params["ids"]
            entities[-1]["sitelinks"]["enwiki"]["title"] = "Different title"
        return _Response({"entities": {row["id"]: row for row in entities}})

    _mock(monkeypatch, respond)
    titles = [row["labels"]["en"]["value"] for row in entities[:-2]] + ["Hero", "Name", "Photo_meme"]
    result = source.lookup_titles("en", titles)
    assert set(result) == {"Photo meme", "Photo_meme", "Comic hero"}
    assert result["Photo meme"]["kind"] == "template" and result["Comic hero"]["kind"] == "character"
    assert len(calls) == 2


def test_missing_day_budget_and_recoverable_cache(tmp_path, monkeypatch):
    """错误日期不落缓存，缺榜不填零，重跑只补缺失的请求。"""
    calls = []

    def respond(session, url, params, **options):
        """首次响应给错日期，其余请求正常。"""
        calls.append(url)
        if url == source.WIKIDATA:
            return _Response({"entities": {}})
        data = _day(url)
        if len(calls) == 1:
            data["items"][0]["year"] = "1999"
        return _Response(data)

    _mock(monkeypatch, respond)
    partial = source.discover_week(WEEK, languages=["en"], cache_dir=tmp_path, request_budget=7)
    assert partial["requests"] == 7 and partial["coverage"]["observed_days"] == 6
    assert partial["coverage"]["errors"] and partial["coverage"]["skipped"]
    assert partial["candidates"] == []
    full = source.discover_week(WEEK, languages=["en"], cache_dir=tmp_path, request_budget=3)
    assert full["requests"] == 2 and full["coverage"]["observed_days"] == 7
    assert full["coverage"]["cache_hits"] == 6 and not full["coverage"]["errors"]


def test_rate_limit_and_fallback(monkeypatch):
    """触发限流后不继续打同一主机。标题查询失败时仍以最终实体为准。"""
    def respond(session, url, params, **options):
        """先模拟限流，再测试降级路径。"""
        if url.startswith(source.TOP):
            return _Response({}, 429)
        if "sites" in params:
            return _Response({}, 503)
        if "en.wikipedia.org" in url:
            return _Response({"query": {"pages": [dict(title="Yoda", pageprops={"wikibase_item": "Q51730"},
                                                       description="fictional character")]}})
        return _Response({"entities": {"Q51730": _item("Q51730", "Yoda", "Q15773347")}})

    _mock(monkeypatch, respond)
    results = source.discover_week(WEEK, languages=["en", "ja"])
    assert results["requests"] == 1 and results["coverage"]["observed_days"] == 0
    assert results["coverage"]["skipped"] == 13 and results["coverage"]["errors"] == {"wikimedia.org:429": 1}
    assert source.lookup_titles("en", ["Yoda"])["Yoda"]["qid"] == "Q51730"


def test_reject_invalid_inputs():
    """拒绝非周一、尚未结束的自然周及不存在的版本。"""
    for day in (WEEK + timedelta(days=1), date(2100, 1, 4)):
        with pytest.raises(ValueError):
            source.discover_week(day)
    with pytest.raises(ValueError):
        source.discover_week(WEEK, languages=["unknown"])


def test_shared_admission_rules():
    """发现与入馆使用一套规则，避免将真实动物、软件或普通流行语当作角色或模板。"""
    assert source.classify(["Q27303706"], {"en": "fictional character by Sanrio"}) == "character"
    assert source.classify(["Q27303706"]) is None
    assert source.classify(["Q15632617", "Q1897589"]) is None
    assert source.classify(["Q2927074"]) is None
    assert source.classify(["Q2927074", "Q125191"]) == "template"
    assert source.classify(["Q2927074", "Q125191", "Q5"]) is None


def test_pageprops_drops_conflicts_and_unusable_pages(monkeypatch, tmp_path):
    """跨语链接错绑、页面消歧、缺失或接口失败不得落入可用页。缺失全部上榜证据的角色淘汰。"""
    hero = _item("Q111", "Hero (character)", "Q15773347")
    hero["sitelinks"].update(jawiki={"title": "主人公"}, frwiki={"title": "Héros"},
                              eswiki={"title": "Héroe"}, zhwiki={"title": "主角"})
    other = _item("Q222", "Person", "Q95074")
    other["sitelinks"].update(frwiki={"title": "Autre"})

    def respond(session, url, params, **options):
        """英文同时核两个角色，法文含未上榜页，日文故意给错编号。"""
        if url.startswith(source.TOP):
            return _Response(_day(url, ("主人公",)) if "ja.wikipedia" in url else _day(url))
        if url == source.WIKIDATA:
            return _Response({"entities": {"Q111": hero, "Q222": other}})
        assert params["prop"] == "pageprops" and "redirects" not in params
        if "zh.wikipedia" in url:
            return _Response({}, 503)
        if "en.wikipedia" in url:
            assert params["titles"] == "Hero (character)|Person"
            rows = [dict(ns=0, title="Hero (character)", pageprops={"wikibase_item": "Q111"}),
                    dict(ns=0, title="Person", pageprops={"wikibase_item": "Q5"})]
        elif "fr.wikipedia" in url:
            rows = [dict(ns=0, title="Autre", pageprops={"wikibase_item": "Q222"}),
                    dict(ns=0, title="Héros", pageprops={"wikibase_item": "Q111", "disambiguation": ""})]
        elif "es.wikipedia" in url:
            rows = [dict(ns=0, title="Héroe", missing=True)]
        else:
            rows = [dict(ns=0, title="主人公", pageprops={"wikibase_item": "Q333"})]
        return _Response({"query": {"pages": rows}})

    _mock(monkeypatch, respond)
    result = source.discover_week(WEEK, languages=["en", "ja"], cache_dir=tmp_path)
    item, = result["candidates"]
    assert item["titles"] == {"en": "Hero (character)"}
    assert len(item["evidence"]) == 7 and all(r["lang"] == "en" for r in item["evidence"])
    coverage = result["coverage"]
    assert coverage["titles_expected"] == 7 and coverage["titles_verified"] == 2
    assert {gap["lang"]: gap["reason"] for gap in coverage["title_gaps"]} == {
        "ja": "qid_mismatch", "en": "qid_mismatch", "fr": "unverified", "es": "unverified", "zh": "unavailable"}
    assert coverage["errors"] == {"zh.wikipedia.org:503": 1}
    replay = source.discover_week(WEEK, languages=["en", "ja"], cache_dir=tmp_path, request_budget=0)
    assert replay["requests"] == 0 and replay["candidates"] == result["candidates"]
    assert replay["coverage"]["title_gaps"] == coverage["title_gaps"]

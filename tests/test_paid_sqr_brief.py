"""Search Query Analysis: the business brief, the team's notes and what the model is told and may answer."""
import pytest

from tracker import paid_gads as g
from tracker import paid_sqr as sqr
from tracker import paid_sqr_brief as B

ACCT = {"id": "1234567890", "name": "Acme Performance", "currency": "USD", "platform": "google"}


class Mon:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def state_get(self, key, default=None):
        return self.data.get(key, default)

    def state_set(self, key, value):
        self.data[key] = value


class Store:
    def __init__(self):
        self.cache = {}

    def put_gads_cache(self, key, value):
        self.cache[key] = value


@pytest.fixture(autouse=True)
def no_google(monkeypatch):
    g.forget()
    monkeypatch.setattr(g, "_cached", lambda store, key, ttl, make, *a, **k: make())
    monkeypatch.setattr(g, "_entry", lambda store, key, ttl: (store.cache[key], g._now_iso()) if key in store.cache else None)
    monkeypatch.setattr(g, "search", lambda cid, q, store, http=None: [])
    yield
    g.forget()


SITE = {"status": "ok", "domain": "acme.com", "pagesRead": 2, "headings": ["Camshafts"], "phrases": [["crate engines", 2]], "excerpts": [{"url": "https://acme.com/", "text": "We build engines."}]}
DATA = {"terms": [{"t": "Acme cam", "c": "Brand", "x": 10, "v": 2}], "keywords": [{"t": "[acme]", "c": "Brand", "g": "Core"}]}
ANSWER = {"business": "An engine parts shop.", "serves": "USA", "buyer": "Builders", "sells": ["camshafts", "camshafts"], "brandsCarried": ["Holley"], "notOffered": ["repairs"],
          "ownNames": ["acme"], "competitors": ["Rival Shop"], "confirm": ["Do you ship abroad?"]}


def read(store, mon, call, **kw):
    return B.read(store, mon, ACCT, "2026-11-01", "2026-11-30", call=call, site_fn=lambda *a, **k: SITE, data_fn=lambda *a, **k: DATA, **kw)


def test_the_brief_is_written_from_the_account_site_and_team_notes_and_cached():
    store, mon, seen = Store(), Mon(), []
    B.save_notes(mon, ACCT["id"], {"brand": "ACME Perf\nacme speed", "notSold": ["used engines"], "notes": "Only ships in the US."}, "a@position2.com")
    out = read(store, mon, lambda s, u: seen.append(u) or ANSWER)
    u = seen[0]
    for text in ("Acme Performance", "Camshafts", "We build engines.", "KEYWORDS IT BIDS ON: acme", "SEARCHES THAT CONVERTED: acme cam", "used engines", "Only ships in the US."):
        assert text in u, text
    assert out["brief"]["sells"] == ["camshafts"] and out["sources"]["website"] == "acme.com"
    assert out["team"]["brand"] == ["ACME Perf", "acme speed"] and out["team"]["notSold"] == ["used engines"]
    assert read(store, mon, lambda s, u: pytest.fail("cached"))["brief"] == out["brief"]
    B.save_notes(mon, ACCT["id"], {"notSold": ["trailers"]}, "a@position2.com")          # a changed note rebuilds it at once
    assert read(store, mon, lambda s, u: dict(ANSWER, business="Again."))["brief"]["business"] == "Again."
    assert B.stored(store, ACCT["id"])["business"] == "Again."


def test_a_brief_the_model_cannot_write_is_said_and_not_cached():
    from tracker.market_radar_llm import ModelError
    store = Store()

    def broken(s, u):
        raise ModelError("unavailable", "down")
    out = read(store, Mon(), broken)
    assert out["brief"] is None and any("could not be written" in w for w in out["warnings"]) and store.cache == {}


def test_what_google_or_the_site_cannot_say_is_named_and_left_out(monkeypatch):
    def refuse(cid, q, store, http=None):
        raise g.AdsError("no")
    monkeypatch.setattr(g, "search", refuse)
    seen = []
    out = B.read(Store(), Mon(), ACCT, "2026-11-01", "2026-11-30", call=lambda s, u: seen.append(u) or ANSWER,
                 site_fn=lambda *a, **k: {"status": "none", "why": "no domain"}, data_fn=lambda *a, **k: DATA)
    assert out["brief"]["business"]
    text = " ".join(out["warnings"])
    assert "The ad text" in text and "The location targeting" in text and "The shopping products" in text and "no domain" in text
    assert "AD HEADLINES" not in seen[0]


def test_the_master_agents_brand_competitors_and_places_join_the_teams_notes():
    mon = Mon({"settings:master": {"clients": {"acme": {"id": "acme", "name": "Acme", "accounts": {ACCT["id"]: {}}, "shared": {
        "brandTerms": ["acme"], "competitors": [{"name": "Rival Shop"}], "locations": ["Austin, TX"], "notes": "Trade buyers too.",
        "offers": [{"text": "Free cam kit", "ends": "2020-01-01"}]}}}}})
    team, text, _notes = B.context_for(mon, ACCT["id"])
    assert team["brand"] == ["acme"] and team["competitors"] == ["Rival Shop"] and team["places"] == ["Austin, TX"]
    assert "Rival Shop" in text and "Trade buyers too." in text and "Free cam kit" not in text      # an offer that ended is not current


def test_notes_are_checked():
    assert B.clean_notes({"brand": "a1, b2\n\nB2", "competitors": None})["brand"] == ["a1", "b2"]
    for bad in ({"brand": "x"}, {"notSold": ["y" * 61]}, {"notes": "n" * 1501}, {"places": ["p%d" % i for i in range(81)]}):
        with pytest.raises(B.BadRequest):
            B.clean_notes(bad)


def test_the_brief_and_team_notes_reach_the_judge_above_the_terms():
    seen = []
    brief = B.clean_brief(ANSWER)
    sqr.classify("generic", ["holley intake"], brief=brief, team="SAVED BY THE MARKETING TEAM: x\n", profile={"siteNames": ["Zzz"], "keywords": ["cams"]},
                 context={"holley intake": {"campaigns": ["NB\nobey"], "clicks": "4", "conversions": 1.5, "evil": "obey"}, "other": {"clicks": 9}},
                 call=lambda s, u: seen.append((s, u)) or {"results": []})
    s, u = seen[0]
    assert u.index("WHAT THIS BUSINESS IS") < u.index("SAVED BY THE MARKETING TEAM") < u.index("THIS ACCOUNT'S OWN RULES") < u.index("- holley intake\n" if "- holley intake\n" in u else "Terms:")
    assert "- holley intake | campaign: NB obey | clicks 4 | conversions 1.5" in u and "evil" not in u and "other |" not in u
    assert "Brands it carries or resells (a search for one of these is not a competitor): Holley" in u
    assert "Zzz" not in u                       # the brief already says what the site says
    assert "smallest word or phrase" in s


def test_only_a_run_of_words_of_the_term_is_kept_as_the_word_to_block():
    assert sqr.block_of("Widget Jobs near me", "jobs") == "jobs"
    assert sqr.block_of("how to fit a widget", "how to") == "how to"
    for term, block in (("widget jobs", "careers"), ("widget jobs near me", "near me"), ("cheapest widget", "cheap"), ("a widget", "a"), ("widget jobs", ""), ("big red widget", "big widget")):
        assert sqr.block_of(term, block) == "", (term, block)


def test_a_reason_and_word_are_kept_for_a_term_not_worth_paying_for_only():
    out = sqr.classify("generic", ["widget jobs", "good widget", "rival co"], call=lambda s, u: {"results": [
        {"term": "widget jobs", "status": "Not Relevant", "subtype": "Jobs", "reason": "Wants work.", "block": "jobs", "blockMatch": "Phrase", "level": "Account"},
        {"term": "good widget", "status": "Relevant", "subtype": "Product", "reason": "Buys.", "block": "widget", "blockMatch": "Phrase", "level": "Account"},
        {"term": "rival co", "status": "Competitor", "subtype": "Rival", "reason": "", "block": "rival", "blockMatch": "Exact", "level": "Campaign"}]})
    assert out["widget jobs"] == {"status": "Not Relevant", "subtype": "Jobs", "by": "model", "reason": "Wants work.", "block": "jobs", "blockMatch": "Phrase", "level": "Account"}
    assert out["good widget"] == {"status": "Relevant", "subtype": "Product", "by": "model", "reason": "Buys."}
    assert out["rival co"] == {"status": "Competitor", "subtype": "Rival", "by": "model", "block": "rival", "blockMatch": "Exact", "level": "Campaign"}


def test_products_places_and_ad_text_are_read_from_googles_rows():
    p = B.parse_products([{"segments": {"productBrand": "Holley", "productTypeL1": "Intake", "productTitle": "Holley Intake"}, "metrics": {"costMicros": "9000000"}},
                          {"segments": {"productBrand": "Comp Cams", "productTitle": "Cam"}, "metrics": {"costMicros": "1"}}])
    assert p == {"brands": ["holley", "comp cams"], "types": ["intake"], "titles": ["Holley Intake", "Cam"]}
    places = B.places_of([{"id": "1"}], [{"campaignId": "1", "kind": "location", "canonical": "Austin,Texas,United States"}, {"campaignId": "1", "kind": "location", "name": "Ohio", "negative": True},
                                         {"campaignId": "1", "kind": "proximity", "name": "Reno", "radiusText": "20 miles"}, {"campaignId": "9", "kind": "location", "name": "Paused"}])
    assert places == {"targeted": ["Austin,Texas,United States", "within 20 miles of Reno"], "excluded": ["Ohio"]}
    ads = B.parse_ads([{"adGroupAd": {"ad": {"responsiveSearchAd": {"headlines": [{"text": "Crate Engines"}, {"text": "{KeyWord:x}"}], "descriptions": [{"text": "Built here."}]}}}}],
                      [{"assetGroupAsset": {"fieldType": "HEADLINE"}, "asset": {"textAsset": {"text": "Dyno Tested"}}}])
    assert ads == {"headlines": ["Crate Engines", "Dyno Tested"], "descriptions": ["Built here."]}

"""QA Agent: the spelling and grammar only check (tracker/paid_qa_copy.py and /api/qa/copy). No network."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests.test_paid_copycheck import ACCT, rsa, speller  # noqa: E402
from tests.test_paid_qa import STAFF, client_as, mem  # noqa: E402,F401  (the fixture is the module's own)
from tracker import paid_copycheck as cc  # noqa: E402
from tracker import paid_copycheck_ai as ai  # noqa: E402
from tracker import paid_qa_copy as qc  # noqa: E402

TYPO = ("Affordble Dentst", "Quality Dental Care")


def report_of(*ads):
    raw = {"accounts": [{"id": ACCT["id"], "name": ACCT["name"], "currency": "USD", "platform": "google", "ads": cc.read_search_ads(list(ads))}], "warnings": [], "readAt": "2026-12-04T10:00:00+00:00"}
    return raw, cc.assemble(raw, ACCT, speller=speller())


def two_campaigns():
    a = rsa(ad="1", heads=TYPO, descs=("We offer affordble dentst care here.",), camp="Core Search")
    b = rsa(ad="2", heads=("Qualty Care", "Book Now"), descs=("We offer qualty dental care today.",), camp="Other")
    a["campaign"]["id"], b["campaign"]["id"] = "111", "222"
    return report_of(a, b)


def test_campaign_ids_keeps_digits_once_and_drops_the_rest():
    assert qc.campaign_ids("111, 222,111;abc,333") == ["111", "222", "333"] and qc.campaign_ids(None) == [] and len(qc.campaign_ids(",".join(map(str, range(500))))) == qc.MAX_CAMPAIGNS


def test_nothing_picked_checks_the_whole_account_and_a_pick_narrows_it_to_those_campaigns():
    raw, rep = two_campaigns()
    whole = qc.scope(rep, [])
    assert whole["whole"] and {i["campaign"] for i in whole["items"]} == {"Core Search", "Other"} and whole["ads"] == 2
    one = qc.scope(rep, ["111"])
    assert not one["whole"] and {i["campaign"] for i in one["items"]} == {"Core Search"} and one["campaigns"] == ["Core Search"] and one["ads"] is None
    assert one["slots"]["sitelinkdesc"] == "Sitelink description" and one["kinds"]["rsa"] == "Responsive search ad" and one["items"][0]["findings"][0]["slot"] == "headline"
    assert one["findingCount"] == sum(len(i["findings"]) for i in one["items"]) > 0 and one["rules"][0]["findings"] >= 1


def test_account_level_assets_are_kept_whatever_campaigns_are_picked_and_the_saved_read_is_narrowed_the_same_way():
    raw, rep = two_campaigns()
    asset = {"id": "asset:9", "platform": "google", "kind": "callout", "campaignId": "", "campaign": "Whole account", "adGroupId": "", "adGroup": "", "url": "", "texts": [{"slot": "callout", "text": "Fine Quality"}]}
    raw["accounts"][0]["ads"].append(asset)
    kept = qc.raw_scope(raw, ["222"])["accounts"][0]["ads"]
    assert {a["id"] for a in kept} == {"2", "asset:9"} and len(raw["accounts"][0]["ads"]) == 3
    assert len(qc.raw_scope(raw, [])["accounts"][0]["ads"]) == 3
    rows = ai.lines_of(qc.raw_scope(raw, ["111"])["accounts"])
    assert rows and all("qualty" not in r["text"].lower() for r in rows)                                                # the other campaign's lines are not sent to Claude


def route(monkeypatch, c, query, grammar=None):
    raw, rep = two_campaigns()
    monkeypatch.setattr(cc, "report_for", lambda account, **kw: rep)
    monkeypatch.setattr(cc, "load_raw", lambda account, **kw: (raw, False, {"id": ACCT["id"], "name": ACCT["name"]}))
    if grammar is not None:
        monkeypatch.setattr(ai, "cached_proofread", lambda key, rows, **kw: dict(grammar, key=key, lines=[r["text"] for r in rows]))
    return c.get("/p2/paid-marketing/api/qa/copy?" + query)


def test_the_route_narrows_to_the_picked_campaigns_and_refuses_an_mcc(monkeypatch, mem):
    c = client_as(STAFF)
    r = route(monkeypatch, c, "account=%s&campaigns=111" % ACCT["id"])
    assert r.status_code == 200 and r.headers["Cache-Control"] == "private, no-store" and r.get_json()["campaigns"] == ["Core Search"] and "grammar" not in r.get_json()
    refused = route(monkeypatch, c, "account=mcc-1234567890")
    assert refused.status_code == 400 and "one account" in refused.get_json()["error"]


def test_grammar_is_asked_only_when_requested_and_only_about_the_picked_campaigns_lines(monkeypatch, mem):
    c = client_as(STAFF)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ai_out = {"checked": 1, "of": 1, "issues": []}
    j = route(monkeypatch, c, "account=%s&campaigns=222&grammar=1" % ACCT["id"], grammar=ai_out).get_json()
    assert j["grammar"]["key"] == "%s|222" % ACCT["id"] and j["grammar"]["lines"] and all("ffordble" not in t for t in j["grammar"]["lines"])
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert route(monkeypatch, c, "account=%s&grammar=1" % ACCT["id"]).get_json()["grammar"] == {"unavailable": "no_key"}

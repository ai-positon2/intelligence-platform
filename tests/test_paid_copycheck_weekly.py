"""Ad Copy Checker: the weekly spelling and grammar digest for #adcopyqc (tracker/paid_copycheck_weekly.py, app.py). No network."""
import datetime as dt
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app as app_module  # noqa: E402
from monitor_fakes import Deliver, MemStore  # noqa: E402
from tests import test_paid_copycheck as T  # noqa: E402
from tracker import paid_am  # noqa: E402
from tracker import paid_copycheck as cc  # noqa: E402
from tracker import paid_copycheck_weekly as w  # noqa: E402
from tracker import paid_gads_segments as gads  # noqa: E402

LINK = "https://p.example/p2/paid-marketing/ad-copy-checker"
A = {"id": "1234567890", "name": "Acme Dental", "platform": "google"}
B = {"id": "2222222222", "name": "Beta Clinic", "platform": "google"}
C = {"id": "3333333333", "name": "Clean Co", "platform": "google"}
MONDAY = dt.datetime(2026, 12, 7, 5, 0, tzinfo=dt.timezone.utc)

GOOD = T.rsa(ad="1")
TYPO = T.rsa(ad="2", heads=("Affordble Dentst", "Quality Dental Care"), descs=("We offer implants.",))


class World:
    def __init__(self, rows=None):
        self.rows = rows or {A["id"]: [TYPO], B["id"]: [GOOD], C["id"]: [GOOD]}
        self.fail, self.quota = set(), False

    def read(self, a):
        def search(cid, q):
            if self.quota and cid != "act":
                raise gads.GadsError("quota", "The daily limit is used up.")
            return T.searcher(self.rows, fail=self.fail)(cid, q)
        return cc.google_raw({"id": a["id"], "name": a["name"], "currency": "USD"}, search_fn=search)


def check(store, world, deliver, accounts=(A, B, C), proofread=None, now=MONDAY, **kw):
    return w.run(store, deliver, accounts=list(accounts), read_fn=world.read, speller=T.speller(), proofread_fn=proofread, link=LINK, now=now, workers=1, **kw)


def grammar(*issues):
    return lambda rows: {"checked": len(rows), "of": len(rows), "issues": list(issues)}


def text_of(d):
    return json.dumps([s["blocks"] for s in d.slacks])


def test_the_digest_is_due_on_monday_morning_once_a_week():
    s = MemStore()
    assert w.due(s, MONDAY) and not w.due(s, MONDAY.replace(hour=4, minute=10)) and not w.due(s, MONDAY.replace(hour=12))
    assert not w.due(s, MONDAY + dt.timedelta(days=1))
    s.state_set(w.KEY, {"week": w.week_of(MONDAY)})
    assert not w.due(s, MONDAY) and w.due(s, MONDAY + dt.timedelta(days=7))


def test_one_message_in_the_channel_lists_each_account_with_errors_and_names_the_clean_ones():
    s, d = MemStore(), Deliver()
    rec = check(s, World(), d)
    assert len(d.slacks) == 1 and d.slacks[0]["channel"] == w.DEFAULT_CHANNEL == "C0B322RN6SG" and rec["posted"] and rec["withErrors"] == 1
    body = text_of(d)
    assert "*Acme Dental*" in body and "Affordble" in body and "to fix" in body                  # the bold name is what tags the account manager
    assert "Beta Clinic" in body and "Clean Co" in body and "Clean this week" in body and "*Beta Clinic*" not in body
    assert "1 account" not in d.slacks[0]["text"] or "1 account with" in d.slacks[0]["text"]
    assert "3 accounts checked" in body and "*1 with errors*" in body


def test_claudes_grammar_findings_are_listed_beside_the_spelling_ones_with_the_fix():
    s, d = MemStore(), Deliver()
    one = {"text": "Fine a dealer nearby today", "slots": ["headline"], "ads": 3, "where": ["P2_Brand"], "excerpt": "Fine a dealer", "fix": "Find a dealer", "why": "Fine is a different word"}
    world = World({A["id"]: [GOOD], B["id"]: [GOOD], C["id"]: [TYPO]})
    rec = check(s, world, d, proofread=grammar(one))
    body = text_of(d)
    assert "Fine a dealer" in body and "Find a dealer" in body and "Affordble" in body and rec["errors"] >= 2
    assert rec["problems"] == []


def test_an_account_whose_grammar_read_did_not_run_is_never_called_clean():
    s, d = MemStore(), Deliver()
    rec = check(s, World(), d, proofread=lambda rows: {"unavailable": "no_key"})
    body = text_of(d)
    assert "grammar read did not run" in body and "Beta Clinic" in body and "Clean this week" not in body
    assert any("Beta Clinic" in p for p in rec["problems"])


def test_an_account_that_cannot_be_read_is_named_and_the_others_still_go():
    s, d = MemStore(), Deliver()
    world = World()
    world.fail = {B["id"]}
    rec = check(s, world, d)
    body = text_of(d)
    assert "Could not be read" in body and "Beta Clinic" in body and "Acme Dental" in body and rec["withErrors"] == 1 and len(rec["unread"]) == 1


def test_it_goes_once_a_week_a_refused_post_is_not_remembered_and_force_sends_again():
    s = MemStore()
    bad = Deliver(fail=["slack"])
    rec = check(s, World(), bad)
    assert not rec["posted"] and s.state_get(w.KEY) is None and any(p.startswith("Slack:") for p in rec["problems"])
    ok = Deliver()
    assert check(s, World(), ok)["posted"] and len(ok.slacks) == 1
    again = Deliver()
    rec = check(s, World(), again)
    assert rec["skipped"] and again.slacks == []
    assert check(s, World(), again, force=True)["posted"] and len(again.slacks) == 1
    assert len(s.state_get(w.RUNS_KEY)) == 3                                                     # the skipped call is not a run


def test_an_error_still_there_next_monday_is_listed_again_with_how_long_it_has_been_there():
    s, d1, d2 = MemStore(), Deliver(), Deliver()
    check(s, World(), d1)
    assert "(listed " not in text_of(d1)
    check(s, World(), d2, now=MONDAY + dt.timedelta(days=14))
    assert "listed 3 weeks" in text_of(d2)


def test_a_spent_google_allowance_still_lets_a_meta_account_through():
    s, d = MemStore(), Deliver()
    world = World()
    world.quota = True
    meta = {"id": "act_999", "name": "Meta Co", "platform": "meta"}

    def read(a):
        if a["platform"] == "meta":
            return cc.meta_raw("act_999", pages_fn=lambda path, params: [], account_fn=lambda act: {"name": "Meta Co", "currency": "USD"})
        return world.read(a)
    rec = w.run(s, d, accounts=[A, B, meta], read_fn=read, speller=T.speller(), link=LINK, now=MONDAY, workers=1)
    body = text_of(d)
    assert rec["posted"] and "Acme Dental" in body and "daily read budget" in body and len(rec["unread"]) == 2


def test_many_accounts_split_into_several_messages_and_the_bold_names_tag_the_account_managers():
    many = [{"id": str(1000000000 + i), "name": "Acct %02d" % i, "platform": "google"} for i in range(25)]
    s, d = MemStore(), Deliver()
    world = World({a["id"]: [TYPO] for a in many})
    check(s, world, d, accounts=many)
    assert len(d.slacks) == 2 and all(m["blocks"][0]["type"] == "header" for m in d.slacks)
    own = paid_am.owners([{"account": "Acct 03", "client": "Acme", "am": "Ana"}])
    text, blocks = paid_am.tag(d.slacks[0]["text"], d.slacks[0]["blocks"], own, {"Ana": "U0ANA00001"})
    assert "<@U0ANA00001>" in text and any("Account managers" in json.dumps(b) for b in blocks)


@pytest.fixture
def store(monkeypatch):
    s = MemStore()
    s.StoreUnavailable = type("StoreUnavailable", (Exception,), {})
    monkeypatch.setattr(app_module, "_mon_store", lambda: s)
    return s


def test_the_scheduled_address_needs_the_secret_and_only_starts_a_due_run(monkeypatch, store):
    monkeypatch.setenv("MONITOR_ALERT_SECRET", "s3cret")
    c = app_module.app.test_client()
    url = "/p2/paid-marketing/api/copycheck/weekly/scheduled"
    assert c.post(url).status_code == 403 and c.post(url, headers={"X-Monitor-Secret": "nope"}).status_code == 403
    ran = []
    monkeypatch.setattr(app_module, "_mon_spawn", lambda fn: fn())
    monkeypatch.setattr(app_module, "_ccw_run", lambda trigger, base, force=False: ran.append((trigger, force)))
    monkeypatch.setattr(w, "due", lambda s, now: False)
    assert c.post(url, headers={"X-Monitor-Secret": "s3cret"}, json={}).get_json()["started"] is False and ran == []
    r = c.post(url, headers={"X-Monitor-Secret": "s3cret"}, json={"force": True})
    assert r.status_code == 202 and ran == [("schedule", True)]
    monkeypatch.setattr(w, "due", lambda s, now: True)
    assert c.post(url, headers={"X-Monitor-Secret": "s3cret"}, json={}).status_code == 202 and ran[-1] == ("schedule", False)


def test_a_run_reads_the_inventory_checks_and_posts_to_the_weekly_channel(monkeypatch, store):
    seen = {}
    monkeypatch.setattr(app_module, "_mon_inventory", lambda: ([A], [], []))
    monkeypatch.setattr(app_module, "_mon_deliver", lambda: "deliver")
    monkeypatch.setattr(gads, "list_accounts", lambda: [dict(A, currency="USD")])
    monkeypatch.setattr(w, "run", lambda st, deliver, **k: seen.update(k, deliver=deliver))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("COPYCHECK_WEEKLY_CHANNEL", "C0TEST")
    app_module._ccw_run("platform timer", "https://p.example")
    assert seen["deliver"] == "deliver" and seen["channel"] == "C0TEST" and seen["proofread_fn"] is None and seen["link"].endswith("/ad-copy-checker") and seen["accounts"] == [A]
    assert w.LOCK_KEY not in store.locks


def test_each_listed_error_says_which_field_of_the_ad_it_is_in():
    s, d = MemStore(), Deliver()
    check(s, World({A["id"]: [TYPO], B["id"]: [GOOD], C["id"]: [GOOD]}), d)
    body = text_of(d)
    assert "Headline 1" in body and w.field_name("sitelinkdesc") == "Sitelink description" and w.field_name("headline", 3) == "Headline 3"
    one = {"text": "Fine a dealer nearby today", "slots": ["headline", "description"], "ads": 3, "where": ["P2_Brand"], "excerpt": "Fine", "fix": "Find", "why": "Fine is a different word"}
    assert w.ai_errors({"issues": [one]})[0]["field"] == "Headline / Description"


def test_a_slip_names_its_headline_or_description_and_every_campaign_in_full_and_nothing_is_cut():
    long_a, long_b = "P2_ODC_Brand_Phrase_Exact_Alabama_Huntsville", "P2_ODC_Mammogram_Broad_Alabama_Huntsville"
    e = {"kind": "grammar", "rule": "Grammar or wrong word", "field": w.fields_name([["description", 1], ["description", 2], ["headline", 4]]), "text": "t", "excerpt": "Is Committed To Provide Exceptional Care With Latest Technology",
         "fix": "Is Committed To Providing Exceptional Care With The Latest Technology", "why": "w", "where": long_a + ", " + long_b, "campaigns": 6, "key": "k"}
    line = w._error_line(e, 1)
    assert "Description 1, 2 / Headline 4" in line and long_a in line and long_b in line and "and 4 more campaigns" in line and "…" not in line
    assert "Is Committed To Provide Exceptional Care With Latest Technology" in line and "With The Latest Technology*" in line
    assert w.fields_name([["headline", 1], ["headline", 2], ["headline", 3], ["headline", 4], ["headline", 5]]) == "Headline 1, 2, 3, 4..." and w.fields_name([["sitelink", None]]) == "Sitelink text"
    assert w.fields_name([], ["headline", "description"]) == "Headline / Description"


def test_a_section_too_long_for_slack_drops_whole_errors_and_says_how_many_are_left_instead_of_cutting_one():
    errs = [{"kind": "grammar", "rule": "Grammar or wrong word", "field": "Headline 1", "text": "t", "excerpt": "word %d " % i + "x" * 130, "fix": "y" * 140, "why": "w", "where": ", ".join("Campaign_%d_%s" % (j, "z" * 30) for j in range(5)),
             "campaigns": 5, "key": "k%d" % i} for i in range(6)]
    res = [{"account": {"id": "1", "name": "Acme", "platform": "google"}, "errors": errs, "small": 0, "ads": 9, "grammar": "ok"}]
    block = [b for b in w.messages(res, [], dt.datetime(2026, 11, 2, 5, tzinfo=dt.timezone.utc), "https://p/x")[0][1] if b["type"] == "section" and "to fix" in b["text"]["text"]][0]["text"]["text"]
    assert len(block) <= 2990 and block.count("•") < 6 and "more on the Ad Copy Checker page" in block and block.rstrip().endswith("_") and "…" not in block.split("\n")[-2]


def test_the_alert_reads_live_ads_only_so_paused_ones_are_never_checked(monkeypatch, store):
    from tracker import paid_copycheck as cc
    seen = {}
    raw = {"accounts": [{"id": A["id"], "ads": [{"id": "1", "status": "active", "texts": []}, {"id": "2", "status": "paused", "texts": []}]}]}
    monkeypatch.setattr(app_module, "_mon_inventory", lambda: ([A], [], []))
    monkeypatch.setattr(app_module, "_mon_deliver", lambda: "deliver")
    monkeypatch.setattr(gads, "list_accounts", lambda: [dict(A, currency="USD")])
    monkeypatch.setattr(cc, "google_raw", lambda *a, **k: raw)
    monkeypatch.setattr(w, "run", lambda st, deliver, **k: seen.update(k))
    app_module._ccw_run("platform timer", "https://p.example")
    assert [x["id"] for x in seen["read_fn"](A)["accounts"][0]["ads"]] == ["1"]


def test_the_referee_drops_a_real_trade_word_and_keeps_a_real_typo():
    s, d = MemStore(), Deliver()
    world = World({A["id"]: [TYPO], B["id"]: [GOOD], C["id"]: [GOOD]})

    def referee(items, context):
        assert "Acme Dental" in context and all(i["rule"] in w.REFEREED for i in items)
        return {n for n, i in enumerate(items) if i["excerpt"] == "Affordble"}
    check(s, world, d, referee_fn=referee)
    body = text_of(d)
    assert "Affordble" not in body and "Dentst" in body


def test_when_the_referee_cannot_run_every_rule_finding_stays():
    s, d = MemStore(), Deliver()

    def broken(items, context):
        raise RuntimeError("down")
    check(s, World({A["id"]: [TYPO], B["id"]: [GOOD], C["id"]: [GOOD]}), d, referee_fn=broken)
    assert "Affordble" in text_of(d) and "Dentst" in text_of(d)

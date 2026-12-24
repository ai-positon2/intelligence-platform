"""Goals vs Actual: reading the goals doc, matching goals to accounts, goal against the month so far, the check on the 1st and its Slack reminder."""
import datetime as dt

import pytest

from tests.monitor_fakes import Deliver, MemStore
from tracker import paid_goals as pg

TODAY = dt.date(2027, 1, 11)                 # ten finished days of 31
NOW = dt.datetime(2027, 1, 1, 5, 0, tzinfo=dt.timezone.utc)                     # 10:30 IST on the 1st
ACCOUNTS = [
    {"id": "1111111111", "name": "OIA - Nashville", "platform": "google", "group": "Outpatient Imaging Affiliates"},
    {"id": "2222222222", "name": "OIA - Tampa", "platform": "google", "group": "Outpatient Imaging Affiliates"},
    {"id": "act_33333", "name": "Beta Bionics Meta", "platform": "meta", "group": ""},
    {"id": "4444444444", "name": "Beta Bionics", "platform": "google", "group": ""},
    {"id": "5555555555", "name": "Sequoia Dental", "platform": "google", "group": ""},
    {"id": "6666666666", "name": "McHale Landscape Design", "platform": "google", "group": ""},
]


def para(text, style="NORMAL_TEXT"):
    return {"paragraph": {"paragraphStyle": {"namedStyleType": style}, "elements": [{"textRun": {"content": text + "\n"}}]}}


def table(*rows):
    return {"table": {"tableRows": [{"tableCells": [{"content": [para(c)]} for c in r]} for r in rows]}}


def doc(**tabs):
    return {"tabs": [{"tabProperties": {"title": t.replace("_", " ")}, "documentTab": {"body": {"content": body}}} for t, body in tabs.items()]}


def goals(*body, tab="OIA"):
    return pg.parse(pg.blocks_of(doc(**{tab: list(body)})), TODAY)["goals"]


def one(*body, tab="OIA"):
    got = goals(*body, tab=tab)
    assert len(got) == 1, got
    return got[0]


# ── parsing ─────────────────────────────────────────────────────────────────

def test_the_template_the_page_shows_is_understood():
    got = goals(*[para(x) for x in pg.TEMPLATE.split("\n")])
    assert [(g["account"], g["month"], g["metrics"]) for g in got] == [
        ("", "2027-01", {"cpl": 45, "leads": 120, "spend": 10000}), ("Nashville", "2027-01", {"cpl": 60, "leads": 40})]


@pytest.mark.parametrize("line,want", [
    ("CPL goal is $45", {"cpl": 45}), ("Target CPA: 52.50", {"cpl": 52.5}), ("CPL/CPA $40-45", {"cpl": 45}), ("Leads: 1,200", {"leads": 1200}),
    ("Monthly budget - $12k", {"spend": 12000}), ("ROAS >= 3.5", {"roas": 3.5}), ("Cost per lead under $80", {"cpl": 80}),
])
def test_a_line_with_a_goal(line, want):
    g = one(para(line))
    assert g["metrics"] == want and g["account"] == "" and g["month"] is None


@pytest.mark.parametrize("line", ["Each account for OIA the CPL/CPA", "CPL should go down 10%", "Last month CPL was $60", "We met the client on 12 January 2027", ""])
def test_a_line_without_a_goal_is_not_one(line):
    assert goals(para(line)) == []


def test_an_account_table_with_channels():
    got = goals(para("January 2027", "HEADING_1"), table(["Account", "Channel", "Target CPL", "Leads", "Budget"], ["Nashville", "Google", "$60", "40", "$2,400"], ["Total", "", "$50", "", ""]))
    assert [(g["account"], g["channel"], g["month"], g["metrics"]) for g in got] == [
        ("Nashville", "Google", "2027-01", {"cpl": 60, "leads": 40, "spend": 2400}), ("", "", "2027-01", {"cpl": 50})]


def test_a_month_column_and_a_metric_table():
    got = goals(table(["Month", "CPL", "Leads"], ["December 2026", "$50", "90"], ["January 2027", "$45", "100"]))
    assert {g["month"]: g["metrics"] for g in got} == {"2026-12": {"cpl": 50, "leads": 90}, "2027-01": {"cpl": 45, "leads": 100}}
    assert one(table(["Metric", "Goal"], ["CPL", "$45"], ["Leads", "120"]))["metrics"] == {"cpl": 45, "leads": 120}


def test_an_actual_column_is_never_a_goal():
    assert one(table(["Account", "Target CPL", "Actual CPL"], ["Tampa", "$45", "$70"]))["metrics"] == {"cpl": 45}


def test_headings_name_the_account_and_the_channel_of_what_follows():
    got = goals(para("Nashville", "HEADING_2"), para("CPL: $60"), para("Tampa", "HEADING_2"), para("CPL: $40"))
    assert [(g["account"], g["metrics"]["cpl"]) for g in got] == [("Nashville", 60), ("Tampa", 40)]
    got = goals(para("Google Ads", "HEADING_2"), para("CPL: $60"), para("Meta", "HEADING_2"), para("CPL: $40"), tab="Beta_Bionics")
    assert [(g["account"], g["channel"]) for g in got] == [("", "Google"), ("", "Meta")]


def test_what_was_not_understood_is_kept_to_show():
    out = pg.parse(pg.blocks_of(doc(OIA=[para("Each account for OIA the CPL/CPA")])), TODAY)
    assert out["goals"] == [] and out["notes"] == [{"tab": "OIA", "text": "Each account for OIA the CPL/CPA"}]


def test_the_month_used_is_this_one_then_undated_then_the_newest_before():
    g = lambda m, v: {"tab": "OIA", "account": "", "channel": "", "month": m, "metrics": {"cpl": v}}  # noqa: E731
    f = lambda *x: [(p["metrics"]["cpl"], p["basis"]) for p in pg.pick(list(x), "2027-01")]  # noqa: E731
    assert f(g("2026-12", 1), g("2027-01", 2), g(None, 3)) == [(2, "month")]
    assert f(g("2026-12", 1), g(None, 3)) == [(3, "undated")]
    assert f(g("2026-11", 1), g("2026-12", 2), g("2027-02", 9)) == [(2, "carried")]


# ── the way the team writes it ──────────────────────────────────────────────

REAL = dict(
    General=[], Beta_Bionics=[],
    OIA=[para("Each account for OIA, the CPL/CPA should be under $10."), para("Also, the modalities like Mammogram, MRI, CT Scan, ultrasound, etc. should be under $10.")],
    Tealium=[para("Tealium", "TITLE"), para("Goals", "HEADING_1"), para("Secondary Goals: Form fills, MQLs, SALs, etc. No specific targets are set."),
             para("Notification Thresholds", "HEADING_1"), table(["Metric", "Notification Condition"], ["Form Fills", "Notify if below 8 in any week"])],
    Soteri=[para("Soteri Skin", "TITLE"), para("Performance Target", "HEADING_1"), para("Combined Ad ROAS: Maintain a combined Ad ROAS of 1.0 across both platforms (Meta and Google Ads)."),
            para("Seasonal Relevance: Flag seasonal mismatches (e.g., Black Friday messaging running after November).")])


def test_sentences_are_understood():
    out = pg.parse(pg.blocks_of(doc(**REAL)), TODAY)
    assert [(g["tab"], g["account"], g["each"], g["month"], g["metrics"]) for g in out["goals"]] == [("OIA", "", True, None, {"cpl": 10}), ("Soteri", "", False, None, {"roas": 1.0})]
    assert {"tab": "Tealium", "text": "Form Fills: Notify if below 8 in any week"} in out["notes"] and any("modalities" in n["text"] for n in out["notes"])


def test_a_goal_for_each_account_is_one_row_per_account():
    rows = pg.report(the_book(doc(**REAL)), ACCOUNTS, today=TODAY, read=read)["rows"]
    assert [(r["account"], r["metrics"]["cpl"]["goal"], r["metrics"]["cpl"]["actual"]) for r in rows if r["client"] == "OIA"] == [("OIA - Nashville", 10, 90.0), ("OIA - Tampa", 10, 30.0)]


def test_a_tab_that_says_no_targets_are_set_is_not_missing_but_is_confirmed_monthly():
    store = MemStore()
    assert send(store, doc(**REAL))[0]["clients"] == ["Beta Bionics"]
    assert send(store, doc(**REAL), NOW.replace(month=2))[0]["clients"] == ["Beta Bionics", "OIA", "Tealium", "Soteri"]
    ok = dict(REAL, Tealium=[para("Month: March 2027")] + REAL["Tealium"])
    assert "Tealium" not in send(store, doc(**ok), NOW.replace(month=3))[0]["clients"]


# ── accounts ────────────────────────────────────────────────────────────────

def goal(tab, account="", channel="", **m):
    return {"tab": tab, "account": account, "channel": channel, "month": "2027-01", "metrics": m or {"cpl": 45.0}, "basis": "month", "source": "doc"}


def test_a_goal_finds_its_accounts_and_never_a_name_that_only_contains_the_letters():
    r = lambda *a: pg.resolve(goal(*a), ACCOUNTS)  # noqa: E731
    assert r("OIA") == ["1111111111", "2222222222"]                                 # not Sequoia
    assert r("OIA", "Nashville") == ["1111111111"]
    assert r("Beta Bionics") == ["4444444444", "act_33333"] and r("Beta Bionics", "", "Meta") == ["act_33333"]
    assert r("McHale") == ["6666666666"] and r("Nobody") == [] and r("OIA", "Nowhere") == []
    assert r("OIA", "222-222-2222") == ["2222222222"]


# ── goal against actual ─────────────────────────────────────────────────────

def test_compare_judges_each_metric_its_own_way():
    t = {"cost": 1000.0, "conv": 20.0, "value": 3000.0}
    c = lambda m, g: pg.compare(m, g, t, 10, 31)["status"]  # noqa: E731
    assert (c("cpl", 50), c("cpl", 47), c("cpl", 40)) == ("good", "close", "off")
    assert pg.compare("leads", 62, t, 10, 31)["expected"] == 20 and c("leads", 62) == "good" and c("leads", 100) == "off"
    assert c("spend", 3100) == "good" and c("spend", 2000) == "off" and c("spend", 5000) == "off"
    assert c("roas", 3) == "good" and c("roas", 4) == "off"
    none = pg.compare("cpl", 50, {"cost": 500.0, "conv": 0.0, "value": 0.0}, 10, 31)
    assert none["actual"] is None and none["status"] == "off"
    assert pg.compare("cpl", 50, {"cost": 20.0, "conv": 0.0, "value": 0.0}, 10, 31)["status"] == "none"


def the_book(body, allocations=(), store=None):
    return pg.book(store or MemStore(), accounts=ACCOUNTS, groups=[], allocations=list(allocations), today=TODAY, fetch=lambda: body)


READS = {"1111111111": (900, 10), "2222222222": (300, 10), "act_33333": (500, 25), "4444444444": (600, 10)}


def read(a, first, last):
    if a["id"] not in READS:
        raise RuntimeError("no access")
    assert (first, last) == ("2027-01-01", "2027-01-10")
    return {"cost": float(READS[a["id"]][0]), "conv": float(READS[a["id"]][1]), "value": 0.0}


def test_the_report_adds_up_the_accounts_a_goal_covers():
    bk = the_book(doc(General=[], OIA=[para("Month: January 2027"), para("CPL: $50"), para("Nashville - CPL: $60")], Nobody=[para("CPL: $9")]))
    out = pg.report(bk, ACCOUNTS, today=TODAY, read=read)
    assert [(r["account"], r["metrics"]["cpl"]["actual"], r["metrics"]["cpl"]["status"]) for r in out["rows"]] == [("", 60.0, "off"), ("Nashville", 90.0, "off")]
    assert out["unmatched"] == [{"client": "Nobody", "account": "", "channel": ""}] and out["daysDone"] == 10


def test_an_account_that_cannot_be_read_gives_no_half_total():
    row = pg.report(the_book(doc(McHale=[para("CPL: $50")])), ACCOUNTS, today=TODAY, read=read)["rows"][0]
    assert row["unread"] == ["McHale Landscape Design"] and row["metrics"]["cpl"]["actual"] is None and row["metrics"]["cpl"]["status"] == "none"


def test_the_pacing_desk_fills_what_the_doc_leaves_out():
    alloc = [{"client": "OIA", "account": "OIA - Nashville", "allocated": 3000.0, "targetCpa": 70.0, "channel": "Google"},
             {"client": "OIA", "account": "OIA - Tampa", "allocated": 1000.0, "targetCpa": 4.0, "channel": "Google"}]                    # 4 is a ROAS
    bk = the_book(doc(OIA=[para("Nashville - CPL: $60")]), alloc)
    assert [(g["account"], g["source"], g["metrics"]) for g in bk["goals"]] == [
        ("Nashville", "doc", {"cpl": 60}), ("OIA - Nashville", "pacing", {"spend": 3000.0}), ("OIA - Tampa", "pacing", {"spend": 1000.0})]


def test_a_pacing_target_far_under_the_cpl_is_not_a_cpl():
    alloc = [{"client": "OIA", "account": "OIA - Nashville", "allocated": 3000.0, "targetCpa": 12.0, "channel": "Google"}]                # actual is 90
    bk = the_book(doc(OIA=[]), alloc)
    assert set(pg.report(bk, ACCOUNTS, today=TODAY, read=read)["rows"][0]["metrics"]) == {"spend"}
    assert set(pg.for_account(bk, "1111111111", ACCOUNTS, today=TODAY, read=read)["metrics"]) == {"spend"}


def test_the_strip_uses_the_goal_closest_to_the_open_account():
    bk = the_book(doc(OIA=[para("CPL: $50, Leads: 100"), para("Nashville - CPL: $60")], Beta_Bionics=[para("CPL: $30"), para("Meta - CPL: $18")]))
    f = lambda a: pg.for_account(bk, a, ACCOUNTS, today=TODAY, read=read)["metrics"]  # noqa: E731
    n = f("1111111111")
    assert (n["cpl"]["goal"], n["cpl"]["actual"], n["cpl"]["scope"]) == (60, 90.0, "")
    assert (n["leads"]["actual"], n["leads"]["scope"]) == (20, "all 2 OIA accounts")
    t = f("2222222222")["cpl"]
    assert (t["goal"], t["actual"]) == (50, 30.0)                                   # the client's goal, this account's own CPL
    assert f("4444444444+act_33333")["cpl"]["goal"] == 30 and f("act_33333")["cpl"]["goal"] == 18
    assert f("5555555555") == {}


def test_on_the_first_of_the_month_there_is_nothing_to_judge_yet():
    bk = pg.book(MemStore(), accounts=ACCOUNTS, groups=[], allocations=[], today=dt.date(2027, 1, 1), fetch=lambda: doc(OIA=[para("CPL: $50")]))
    out = pg.report(bk, ACCOUNTS, today=dt.date(2027, 1, 1), read=lambda *a: pytest.fail("nothing to read"))
    assert out["last"] is None and out["rows"][0]["metrics"]["cpl"]["status"] == "none"


# ── the doc's own failures ──────────────────────────────────────────────────

def test_the_last_good_copy_is_used_when_google_does_not_answer():
    store = MemStore()

    def down():
        raise pg.GoalsError("not shared")
    assert pg.load(store, today=TODAY, fetch=down)["problem"] == "not shared"
    assert pg.load(store, today=TODAY, fetch=lambda: doc(OIA=[para("CPL: $50")]))["problem"] == ""
    again = pg.load(store, today=TODAY, force=True, fetch=down)
    assert len(again["goals"]) == 1 and "last copy" in again["problem"]


# ── the 1st ─────────────────────────────────────────────────────────────────

LINK = "https://x.test/p2/paid-marketing/goals"


def send(store, body, now=NOW, deliver=None, **kw):
    d = deliver or Deliver()
    return pg.remind(store, d, now, link=LINK, fetch=lambda: body, **kw), d


def test_it_is_due_once_a_month_from_ten_on_the_first():
    s = MemStore()
    at = lambda d, h: dt.datetime(2027, 1, d, h, 0, tzinfo=dt.timezone.utc)  # noqa: E731
    assert not pg.due(s, at(1, 4)) and pg.due(s, at(1, 5)) and pg.due(s, at(3, 5)) and not pg.due(s, at(4, 5))
    s.state_set(pg.KEY_CHECK, {"month": "2027-01"})
    assert not pg.due(s, at(1, 6))


def test_the_reminder_names_only_the_clients_that_are_not_updated():
    out, d = send(MemStore(), doc(General=[], OIA=[para("Month: January 2027"), para("CPL: $50")], McHale=[para("Month: December 2026"), para("CPL: $50")], Beta_Bionics=[]))
    assert out == {"status": "reminded", "clients": ["McHale", "Beta Bionics"]}
    channel, text, blocks = (d.slacks[0][k] for k in ("channel", "text", "blocks"))
    body = blocks[0]["text"]["text"]
    assert channel == pg.CHANNEL and len(d.slacks) == 1 and "January 2027" in text
    assert "*McHale*: goals are still for December 2026" in body and "*Beta Bionics*: no goals written yet" in body and "OIA" not in body and "General" not in body


def test_nothing_is_sent_when_every_client_is_updated_or_it_already_ran():
    store, body = MemStore(), doc(OIA=[para("Month: January 2027"), para("CPL: $50")])
    out, d = send(store, body)
    assert out["status"] == "all updated" and d.slacks == []
    assert send(store, doc(OIA=[]))[0]["status"] == "not due"


def test_undated_goals_must_change_or_be_confirmed_month_over_month():
    store, body = MemStore(), doc(OIA=[para("CPL: $50")])
    assert send(store, body)[0]["status"] == "all updated"                          # the first time there is nothing to hold them against
    feb, mar = NOW.replace(month=2), NOW.replace(month=3)
    assert send(store, body, feb)[0]["clients"] == ["OIA"]
    assert send(store, body, mar)[0]["clients"] == ["OIA"]                          # still the same: still reminded
    assert send(store, doc(OIA=[para("CPL: $48")]), NOW.replace(month=4))[0]["status"] == "all updated"


def test_a_failed_read_or_post_is_tried_again_and_not_counted_as_done():
    store = MemStore()

    def down():
        raise pg.GoalsError("not shared")
    d = Deliver()
    assert pg.remind(store, d, NOW, link=LINK, fetch=down)["status"] == "failed" and d.slacks == []
    assert not pg.due(store, NOW + dt.timedelta(minutes=30)) and pg.due(store, NOW + dt.timedelta(minutes=61))

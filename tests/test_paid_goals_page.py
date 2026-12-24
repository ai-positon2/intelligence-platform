"""Goals vs Actual on the platform: the routes and who may call them, the strip every agent carries (static/js/pm_goals.js, its plain functions in Node), the goals in the AI prompts,
and "using since" on Agent Usage. No network."""
import json
import os
import shutil
import subprocess

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

import app as appmod  # noqa: E402
from tests.monitor_fakes import Deliver, MemStore  # noqa: E402
from tests.test_paid_goals import ACCOUNTS, doc, para  # noqa: E402
from tracker import master_chat, paid_feedback, paid_goals, vimi_agent  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "/p2/paid-marketing/api/goals/"


@pytest.fixture
def store(monkeypatch):
    s = MemStore()
    monkeypatch.setattr(appmod, "_mon_store", lambda: s)
    monkeypatch.setattr(appmod, "_mon_inventory", lambda: (ACCOUNTS, [{"id": "mcc-77", "name": "OIA", "accountIds": ["1111111111", "2222222222"]}], []))
    monkeypatch.setattr(appmod, "_goals_allocations", lambda month: [])
    monkeypatch.setattr(paid_goals, "fetch_doc", lambda: doc(OIA=[para("CPL: $50"), para("Nashville - CPL: $60")], McHale=[]))
    monkeypatch.setattr(paid_goals, "read_actual", lambda a, first, last, store=None: {"cost": 600.0, "conv": 10.0, "value": 0.0})
    paid_goals._ACT.clear()
    appmod._GOALS_CACHE.update(at=0.0, book=None, accounts=[])
    yield s
    appmod._GOALS_CACHE.update(at=0.0, book=None, accounts=[])


def client(email="someone@position2.com"):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as s:
            s["google_user"] = {"email": email, "name": "T"}
    return c


def test_the_page_and_the_report(store):
    c = client()
    page = c.get("/p2/paid-marketing/goals")
    assert page.status_code == 200 and b"js/goals.js" in page.data and b"Month: January 2027" in page.data
    d = c.get(API + "report").get_json()
    assert [(r["client"], r["account"], r["metrics"]["cpl"]["goal"]) for r in d["rows"]] == [("OIA", "", 50), ("OIA", "Nashville", 60)]
    assert {r["client"]: r["state"] for r in d["review"]} == {"OIA": "ok", "McHale": "missing"} and "groups" not in d


def test_a_month_nobody_saved_uses_the_allocations_of_the_last_pacing_run(monkeypatch):
    from tracker import paid_pacing_budget_store as bstore, paid_refresh
    monkeypatch.setattr(bstore, "list_month", lambda m: [])
    monkeypatch.setattr(bstore, "months", lambda: [])
    clients = [{"name": "OIA", "accounts": [{"name": "OIA - Tampa", "allocated": 3000, "targetCpa": 40}]}]
    monkeypatch.setattr(paid_refresh, "latest_run", lambda store: ("2026-12-24", clients))
    rows = appmod._goals_allocations("2026-12")
    assert [(r["client"], r["account"], r["allocated"], r["targetCpa"]) for r in rows] == [("OIA", "OIA - Tampa", 3000, 40)]


def test_the_strip_answers_for_an_account_a_group_and_both(store):
    c = client()
    f = lambda a: c.get(API + "account", query_string={"account": a}).get_json()  # noqa: E731
    assert f("1111111111")["metrics"]["cpl"]["goal"] == 60 and f("mcc-77")["metrics"]["cpl"]["goal"] == 50
    assert f("6666666666") ["metrics"] == {} and f("9999999999")["known"] is False
    assert c.get(API + "account?account=x'").status_code == 400


def test_nobody_signed_out_reads_them(store):
    for path in ("report", "account?account=1111111111"):
        assert client(None).get(API + path).status_code in (302, 401, 403)
        assert client("a@example.com").get(API + path).status_code in (302, 401, 403)


def test_the_check_on_the_first_needs_the_secret(store, monkeypatch):
    ran = []
    monkeypatch.setattr(appmod, "_mon_spawn", lambda fn: ran.append(fn))
    c = client(None)
    monkeypatch.delenv("MONITOR_ALERT_SECRET", raising=False)
    assert c.post(API + "scheduled", headers={"X-Monitor-Secret": ""}).status_code == 403
    monkeypatch.setenv("MONITOR_ALERT_SECRET", "s3")
    assert c.post(API + "scheduled", headers={"X-Monitor-Secret": "no"}).status_code == 403 and ran == []
    assert c.post(API + "scheduled", headers={"X-Monitor-Secret": "s3"}).status_code == 202 and len(ran) == 1


def test_the_reminder_goes_to_the_account_managers_channel(store, monkeypatch):
    d = Deliver()
    monkeypatch.setattr(appmod, "_mon_deliver", lambda: d)
    monkeypatch.delenv("GOALS_CHANNEL", raising=False)
    out = appmod._goals_remind("https://x.test", force=True)
    assert out["clients"] == ["McHale"] and d.slacks[0]["channel"] == "C05SWCJHMDF"
    assert "https://x.test/p2/paid-marketing/goals" in json.dumps(d.slacks[0]["blocks"])


def test_every_agent_page_carries_the_strip():
    c = client()
    for p in ("kpi-monitoring", "performance-summarizer", "pacing-desk", "cross-channel"):
        assert b"js/pm_goals.js" in c.get("/p2/paid-marketing/" + p).data, p


# ── the agents that write ───────────────────────────────────────────────────

def test_the_agents_that_write_know_the_goals_and_the_rule(store):
    block = paid_goals.prompt_block()
    assert paid_goals.RULE in block and "OIA / Nashville: CPL goal $60 (goals doc)" in block
    assert block in master_chat.instructions(roster="r", goals=block) and block in vimi_agent.instructions(roster="r", goals=block)
    assert paid_goals.RULE in paid_feedback.instructions()
    assert paid_goals.current_text("nashville") == "OIA / Nashville: CPL goal $60 (goals doc)"


def test_goals_that_cannot_be_read_leave_the_rule(monkeypatch):
    def broken():
        raise RuntimeError("down")
    monkeypatch.setattr(paid_goals, "SOURCE", broken)
    assert paid_goals.prompt_block() == "GOALS AND TARGETS\n" + paid_goals.RULE


# ── the strip's plain functions ─────────────────────────────────────────────

def node(expr):
    code = "const X=require(%s);console.log(JSON.stringify(%s));" % (json.dumps(os.path.join(ROOT, "static", "js", "pm_goals.js")), expr)
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


@needs_node
def test_the_account_is_read_from_either_kind_of_address():
    assert node("[X.accountIn('?account=1111111111',''),X.accountIn('','#pf=google&a=1111111111%2Bact_33333&r=30'),X.accountIn('?tab=sweep&account=mcc-77',''),"
                "X.accountIn('?account=<x>','#ac=1111111111'),X.accountIn('','')]") == ["1111111111", "1111111111+act_33333", "mcc-77", "", ""]


@needs_node
def test_only_a_label_that_is_a_cost_per_lead_gets_the_target():
    yes = ["CPL", " CPA ", "Cost / conv.", "Cost per conversion", "cost per lead", "Avg. CPA", "Cost/conv", "CPL/CPA"]
    no = ["CPC", "Target CPA", "CPA is up", "CPM", "Conversions", "", "Cost"]
    assert node("%s.map(X.isCplLabel)" % json.dumps(yes + no)) == [True] * len(yes) + [False] * len(no)


@needs_node
def test_the_strip_shows_target_and_current_and_escapes():
    d = {"monthLabel": "January 2027", "last": "2027-01-10", "docUrl": "https://d", "metrics": {
        "cpl": {"goal": 45, "actual": 52.4, "expected": 45, "status": "off", "source": "doc", "basis": "month", "scope": "<b>"}}}
    html = node("X.strip(%s)" % json.dumps(d))
    assert "$52.40" in html and "target $45" in html and "&lt;b&gt;" in html
    assert "No goal is set" in node("X.strip(%s)" % json.dumps(dict(d, metrics={})))


# ── Agent Usage: since when ─────────────────────────────────────────────────

def test_agent_usage_says_since_when():
    from tests.test_admin_agent_usage import _pv
    a = "a@position2.com"
    pages = [appmod._PV_HEADER, _pv(a, "/p2/paid-marketing/pacing-desk", 60, ts="2026-09-03 10:00:00 IST"), _pv(a, "/p2/paid-marketing/pacing-desk", 60, ts="2026-08-21 09:00:00 IST"),
             _pv(a, "/p2/paid-marketing/kpi-monitoring", 60, ts="2026-10-01 09:00:00 IST"), _pv(a, "/p2/paid-marketing/kpi-monitoring", 60, ts="")]
    d = appmod._agent_usage_from_rows(pages, [appmod._AR_HEADER], [], {}, {})
    u = d["users"][0]
    assert (u["first"], u["last"]) == ("2026-08-21 09:00:00", "2026-10-01 09:00:00")
    assert {x["slug"]: x["first"][:10] for x in u["agents"]} == {"pacing-desk": "2026-08-21", "kpi-monitoring": "2026-10-01"}
    assert {x["slug"]: x["first"][:10] for x in d["agents"]} == {"pacing-desk": "2026-08-21", "kpi-monitoring": "2026-10-01"}


def test_since_is_for_admins_only_and_names_the_person_asking(monkeypatch):
    monkeypatch.setattr(appmod, "_fetch_agent_usage", lambda force=False: {"users": [], "agents": []})
    assert client().get("/p2/admin/agent-usage/data").status_code == 403
    assert client("divith.k@position2.com").get("/p2/admin/agent-usage/data").get_json()["me"] == "divith.k@position2.com"

"""The admin AI Spend page: admins only, the data route, the menu link, and the page script run in Node against a report."""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402
from tracker import ai_spend  # noqa: E402

ADMIN = sorted(appmod.ADMIN_EMAILS)[0]
STAFF = "not-an-admin@position2.com"


def client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as s:
            s["google_user"] = {"email": email, "name": "T"}
    return c


def test_the_page_and_its_data_are_admins_only():
    assert client().get("/p2/admin/ai-spend").status_code == 302
    assert client(STAFF).get("/p2/admin/ai-spend").status_code == 403
    assert client(STAFF).get("/p2/admin/ai-spend/data").status_code == 403
    assert client("someone@gmail.com").get("/p2/admin/ai-spend/data").status_code == 302
    r = client(ADMIN).get("/p2/admin/ai-spend")
    assert r.status_code == 200 and b"AI <em>spend</em>" in r.data


def test_the_data_route_reads_the_report_for_the_asked_range(monkeypatch):
    asked = []
    monkeypatch.setattr(ai_spend, "report", lambda days=30: asked.append(days) or {"configured": True, "days": days})
    assert client(ADMIN).get("/p2/admin/ai-spend/data?days=7").get_json()["days"] == 7
    client(ADMIN).get("/p2/admin/ai-spend/data?days=abc")
    client(ADMIN).get("/p2/admin/ai-spend/data?days=-5")
    client(ADMIN).get("/p2/admin/ai-spend/data?days=99999")
    assert asked == [7, 30, 0, 3650]


def test_a_store_failure_is_said_not_crashed(monkeypatch):
    def boom(days=30):
        raise RuntimeError("db down")
    monkeypatch.setattr(ai_spend, "report", boom)
    r = client(ADMIN).get("/p2/admin/ai-spend/data")
    assert r.status_code == 503 and "could not be read" in r.get_json()["error"]


def test_no_database_says_so(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert client(ADMIN).get("/p2/admin/ai-spend/data").get_json() == {"configured": False}


def test_the_menu_links_it_for_admins_only():
    assert b'href="/p2/admin/ai-spend"' in client(ADMIN).get("/p2/admin/agent-usage").data
    assert b'href="/p2/admin/ai-spend"' not in client(STAFF).get("/p2/docs").data


def test_the_page_copy_has_no_dashes_as_punctuation():
    html = client(ADMIN).get("/p2/admin/ai-spend").get_data(as_text=True)
    text = re.sub(r"<(script|style)[\s\S]*?</\1>", "", html)
    assert "—" not in text and "–" not in text


# ── The page script, run for real ──────────────────────────────────────────────
HARNESS = r"""
const vm = require("vm");
const [src, report] = [process.argv[1], JSON.parse(process.argv[2])];
const els = {}, fetched = [];
function el(id) {
  if (!els[id]) els[id] = { id, innerHTML: "", textContent: "", style: {}, value: "", handlers: {},
    classList: { s: new Set(), add(c) { this.s.add(c); }, remove(c) { this.s.delete(c); }, contains(c) { return this.s.has(c); } },
    addEventListener(ev, fn) { this.handlers[ev] = fn; }, getAttribute(a) { return this.attrs ? this.attrs[a] : null; } };
  return els[id];
}
const buttons = ["1", "7", "30", "90", "0"].map(d => Object.assign(el("btn" + d), { attrs: { "data-d": d } }));
const doc = {
  getElementById: el,
  querySelector: s => el(s),
  querySelectorAll: s => {
    if (s === "#filters .fbtn") return buttons;
    const m = s.match(/^#(agents|people) tr\[data-(agent|email)\]$/);
    if (m) {
      const html = el("#" + m[1] + " tbody").innerHTML, re = new RegExp('data-' + m[2] + '="([^"]*)"', "g"), out = [];
      let x; while ((x = re.exec(html))) { const v = x[1]; out.push({ getAttribute: () => v.replace(/&amp;/g, "&"), set onclick(f) { this._f = f; els["row:" + m[2] + ":" + v] = this; } }); }
      return out;
    }
    return [];
  },
  addEventListener() {},
};
const ctx = { document: doc, window: {}, console, Date, Math, JSON, Object, Array, String, Number, Promise, setTimeout,
  fetch: url => { fetched.push(url); return Promise.resolve({ json: () => Promise.resolve(report) }); } };
vm.createContext(ctx);
vm.runInContext(src, ctx);
const tick = () => new Promise(r => setImmediate(r));
(async () => {
  for (let i = 0; i < 5; i++) await tick();
  const out = { fetched, kpis: el("kpis").innerHTML, agents: el("#agents tbody").innerHTML, people: el("#people tbody").innerHTML,
    pa: el("#pa tbody").innerHTML, recent: el("#recent tbody").innerHTML, models: el("#models tbody").innerHTML,
    days: el("days").innerHTML, note: el("emptyNote").textContent, price: el("priceDate").textContent };
  const row = els["row:agent:Master Agent"];
  if (row) { row._f(); out.drawer = el("drawerTline").innerHTML; out.drawerHead = el("drawerHead").innerHTML; }
  el("q").handlers.input({ target: { value: "vimi" } });
  out.searched = el("#agents tbody").innerHTML;
  buttons[1].onclick(); for (let i = 0; i < 5; i++) await tick();
  out.fetched = fetched;
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


def page_script():
    html = client(ADMIN).get("/p2/admin/ai-spend").get_data(as_text=True)
    scripts = re.findall(r"<script>([\s\S]*?)</script>", html)
    return next(s for s in scripts if "function load()" in s)


def run_page(report):
    r = subprocess.run(["node", "-e", HARNESS, page_script(), json.dumps(report)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def pa(email, agent, usd, calls, last="2026-12-18T10:00:00+00:00", unpriced=0):
    return {"email": email, "agent": agent, "usd": usd, "calls": calls, "input_tokens": calls * 1000,
            "output_tokens": calls * 100, "web_searches": 0, "unpriced": unpriced, "last": last}


REPORT = {
    "configured": True, "days": 30, "pricing_checked": "2026-12-18", "since": "2026-12-18T09:00:00+00:00",
    "by_person_agent": [pa("ann@position2.com", "Master Agent", 4.5, 9), pa("bob@position2.com", "Master Agent", 0.5, 1),
                        pa("bob@position2.com", "Vimi", 0.004, 2), pa("Scheduled", "Market Radar", 6.0, 5, unpriced=1)],
    "by_model": [{"model": "claude-opus-5-5", "usd": 5.0, "calls": 10, "input_tokens": 1, "output_tokens": 1, "unpriced": 0},
                 {"model": "claude-mystery", "usd": 0, "calls": 1, "input_tokens": 1, "output_tokens": 1, "unpriced": 1}],
    "by_day": [{"day": "2026-12-17", "usd": 2.0, "calls": 3}, {"day": "2026-12-18", "usd": 4.254, "calls": 14}],
    "recent": [{"at": "2026-12-18T10:00:00+00:00", "email": "ann@position2.com", "agent": "Master Agent <x>", "model": "claude-opus-5-5",
                "input_tokens": 1200, "output_tokens": 300, "web_searches": 1, "usd": 0.0228, "path": "/x"},
               {"at": "2026-12-18T10:01:00+00:00", "email": "Scheduled", "agent": "Market Radar", "model": "claude-mystery",
                "input_tokens": 1, "output_tokens": 1, "web_searches": 0, "usd": None, "path": None}],
}

need_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


@need_node
def test_the_page_draws_spend_by_agent_and_by_person():
    out = run_page(REPORT)
    assert out["fetched"][0] == "/p2/admin/ai-spend/data?days=30"
    assert "$11.00" in out["kpis"] and "Total spend" in out["kpis"]           # 4.5 + 0.5 + 0.004 + 6 = 11.004
    assert "17" in out["kpis"] and "Claude calls" in out["kpis"]
    assert "ann@position2.com" in out["kpis"] and "$4.50" in out["kpis"]       # the top spender is a person, even when Scheduled spent more
    rows = re.findall(r'data-agent="([^"]+)"', out["agents"])
    assert rows == ["Market Radar", "Master Agent", "Vimi"]                      # most spent first
    assert "$5.00" in out["agents"] and "$0.0040" in out["agents"]
    people = re.findall(r'data-email="([^"]+)"', out["people"])
    assert people == ["Scheduled", "ann@position2.com", "bob@position2.com"]
    assert '<span class="tag">Scheduled</span>' in out["people"]
    assert "Counting started" in out["note"] and out["price"] == "2026-12-18"
    assert "not priced" in out["recent"] and "Master Agent &lt;x&gt;" in out["recent"] and "<x>" not in out["recent"]
    assert "1 not priced" in out["models"]
    assert out["days"].count('class="d"') == 2


@need_node
def test_clicking_an_agent_shows_who_spent_it_and_search_and_range_work():
    out = run_page(REPORT)
    assert "ann@position2.com" in out["drawer"] and "bob@position2.com" in out["drawer"] and "$4.50" in out["drawer"]
    assert out["drawer"].index("ann@") < out["drawer"].index("bob@") and "2 people" in out["drawerHead"]
    assert re.findall(r'data-agent="([^"]+)"', out["searched"]) == ["Vimi"]
    assert out["fetched"][-1] == "/p2/admin/ai-spend/data?days=7"


@need_node
def test_an_empty_store_and_a_missing_database_read_plainly():
    empty = run_page({"configured": True, "pricing_checked": "2026-12-18", "since": None, "by_person_agent": [], "by_model": [], "by_day": [], "recent": []})
    assert "No Claude calls recorded yet" in empty["note"] and "No Claude calls in this range" in empty["agents"]
    none = run_page({"configured": False})
    assert "DATABASE_URL is missing" in none["note"]


# ── Wiring: each request is tagged with its person and agent, and nested in-process reads keep the asker ─────────────
@pytest.fixture
def probe(monkeypatch):
    """Swap the views behind two real agent routes for ones that report what ai_spend sees (and can read the other in-process)."""
    from flask import jsonify, request as rq

    def outer():
        seen = dict(ai_spend.current() or {})
        inner = None
        if rq.args.get("nest"):
            c = appmod.app.test_client()
            with c.session_transaction() as s:
                s["google_user"] = {"email": "other@position2.com", "name": "O"}
            inner = c.get("/p2/paid-marketing/api/strategy/options").get_json()
        return jsonify(seen=seen, inner=inner, after=dict(ai_spend.current() or {}))
    monkeypatch.setitem(appmod.app.view_functions, "paid_qa_checklist", outer)
    monkeypatch.setitem(appmod.app.view_functions, "paid_strategy_options", lambda: jsonify(dict(ai_spend.current() or {})))


def test_a_request_is_tagged_with_the_person_and_the_agent_and_untagged_after(probe):
    out = client(STAFF).get("/p2/paid-marketing/api/qa/checklist").get_json()
    assert out["seen"]["email"] == STAFF and out["seen"]["agent"] == "QA Agent" and out["seen"]["source"] == "web"
    assert ai_spend.current() is None                         # nothing left behind for the next request on this thread


def test_an_in_process_read_keeps_the_asker_and_their_agent(probe):
    out = client(STAFF).get("/p2/paid-marketing/api/qa/checklist?nest=1").get_json()
    assert out["inner"]["email"] == STAFF and out["inner"]["agent"] == "QA Agent"
    assert out["after"]["email"] == STAFF and out["after"]["agent"] == "QA Agent"
    assert ai_spend.current() is None


def test_a_page_path_names_its_agent_through_the_hub_list():
    assert ai_spend.agent_for_path("/p2/strategic-agents/company-people-intelligence/chat") == "Contact Finder"
    assert ai_spend.agent_for_path("/p2/strategic-agents/thought-leader-pr/runs/3/collect") == "Thought Leader Intelligence"
    assert ai_spend.agent_for_path("/p2/strategic-agents/event-conference-intelligence/profiles/draft") == "Event & Conference Intelligence"


def test_a_resumed_master_turn_is_the_owners(monkeypatch):
    from tracker import master_chat, master_store, vimi_catalog
    seen = []
    monkeypatch.setattr(master_store, "claim_dead", lambda tid, after: {"id": tid, "createdBy": "owner@position2.com"})
    monkeypatch.setattr(appmod, "_master_tools_factory", lambda email, user: (None, set(), False, user))
    monkeypatch.setattr(vimi_catalog, "roster", lambda hidden: [])
    monkeypatch.setattr(master_chat, "resume", lambda **k: seen.append(dict(ai_spend.current() or {})))
    tok = ai_spend.set_context("visitor@position2.com", "Master Agent")
    try:
        assert appmod._master_resume({"id": "t1", "status": "running"}) is True
    finally:
        ai_spend._CTX.reset(tok)
    assert seen[0]["email"] == "owner@position2.com" and seen[0]["agent"] == "Master Agent" and seen[0]["source"] == "resumed"


def test_the_event_worker_runs_a_job_as_its_submitter(monkeypatch):
    from tracker import event_intel_jobs as J, event_intel_pipeline as pipeline, event_intel_store as store
    import contextlib
    seen = []

    class Cur:
        def execute(self, *a): pass
        def fetchall(self): return []
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class Conn:
        def cursor(self): return Cur()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(J, "claim", lambda: {"run_id": 7, "email": "sub@position2.com", "token": "x",
                                             "payload": {"mode": "m", "query": "q", "kwargs": {}, "code_version": J.code_version(),
                                                         "runtime_versions": J.runtime_versions()}})
    monkeypatch.setattr(J, "db", lambda: Conn())
    monkeypatch.setattr(J, "_renew_loop", lambda job, stop: stop.wait(5))
    monkeypatch.setattr(store, "update_run", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "run_job", lambda *a, **k: seen.append(dict(ai_spend.current() or {})))
    for name in ("finish", "complete", "_finish"):
        if hasattr(J, name):
            monkeypatch.setattr(J, name, lambda *a, **k: None)
    with contextlib.suppress(Exception):
        J.run_once()
    assert seen and seen[0]["email"] == "sub@position2.com" and seen[0]["agent"] == "Event & Conference Intelligence"
    assert ai_spend.current() is None


def test_an_untagged_inner_read_is_its_own_agent(probe):
    out = client(STAFF).get("/p2/paid-marketing/api/strategy/options").get_json()
    assert out["email"] == STAFF and out["agent"] == "Strategy & Campaign Book"

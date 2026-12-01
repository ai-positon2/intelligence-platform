"""Agent Usage: which pages count as using an agent, and how time, sessions,
runs and run titles add up per person and per agent. Made-up rows only."""

import os
import sys

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402

CLIENT = next(iter(appmod.CLIENTS))


def _pv(email, url, secs, ts="2026-11-01 10:00:00 IST", title=""):
    r = [""] * len(appmod._PV_HEADER)
    for k, v in (("Timestamp (IST)", ts), ("Email", email), ("Page URL", url), ("Seconds", str(secs)), ("Page Title", title)):
        r[appmod._PV_HEADER.index(k)] = v
    return r


def test_only_pages_where_an_agent_is_used_count():
    page = appmod._agent_usage_page
    assert page("/app/keyword-finder/use") == ("keyword-finder", "Public app")
    assert page("/app/keyword-compass/use") == ("keyword-finder", "Public app")          # old slug folded forward
    assert page("/p2/strategic-agents/linkedin-intelligence") == ("linkedin-intelligence", "Internal")
    assert page("/ppc/anonymous-visitors?x=1") == ("anonymous-visitors", "Internal")
    assert page("/p2/abm-signal-tracker/accounts") == ("abm-signal-tracker", "Internal")
    assert page("/%s/agents/signal-tracker/dashboard" % CLIENT) == ("signal-tracker", appmod.CLIENTS[CLIENT]["name"])
    for not_use in ("/app/keyword-finder", "/app", "/p2/hub", "/p2/strategic-agents", "/p2/admin/internal-usage", "/app/history"):
        assert page(not_use) is None, not_use


def test_time_sessions_runs_and_titles_add_up():
    staff, ext = "a@position2.com", "b@example.com"
    pages = [appmod._PV_HEADER,
             _pv(staff, "/p2/strategic-agents/linkedin-intelligence", 600, title="LinkedIn Intelligence · Intelligence by Position2"),
             _pv(staff, "/p2/strategic-agents/linkedin-intelligence", 60),
             _pv(ext, "/app/keyword-finder/use", 300, ts="2026-11-02 09:00:00 IST"),
             _pv(ext, "/app/keyword-finder", 900),                       # description page: not use
             _pv("", "/app/keyword-finder/use", 50)]                     # no email: skipped
    runs = [appmod._AR_HEADER,
            ["2026-11-02 09:01:00 IST", "2026-11-02", ext, "B", "keyword-finder", "Keyword Finder"],
            ["2026-11-02 09:03:00 IST", "2026-11-02", ext, "B", "keyword-compass", "Keyword Compass"]]
    titles = [{"email": ext, "slug": "keyword-finder", "title": "running shoes", "at": "2026-11-02 09:01:30"},
              {"email": ext, "slug": "keyword-finder", "title": "trail shoes", "at": "2026-11-02 09:03:30"}]
    d = appmod._agent_usage_from_rows(pages, runs, titles, {"keyword-finder": "Keyword Finder"}, {staff: "Asha Rao"})
    us = {u["email"]: u for u in d["users"]}
    assert (us[staff]["name"], us[ext]["name"]) == ("Asha Rao", "B")      # sign-in log name, else the run log's
    assert us[staff]["staff"] and not us[ext]["staff"]
    li = us[staff]["agents"][0]
    assert (li["name"], li["secs"], li["views"], li["runs"], li["where"]) == ("LinkedIn Intelligence", 660, 2, 0, ["Internal"])
    kf = us[ext]["agents"][0]
    assert (kf["secs"], kf["views"], kf["runs"], kf["last"]) == (300, 1, 2, "2026-11-02 09:03:00")
    assert [r["title"] for r in kf["ran"]] == ["trail shoes", "running shoes"]                # newest first
    assert [u["email"] for u in d["users"]] == [ext, staff]                                    # most recent first
    assert {a["slug"]: (a["users"], a["secs"]) for a in d["agents"]} == {"linkedin-intelligence": (1, 660), "keyword-finder": (1, 300)}


def test_page_is_admin_only():
    c = appmod.app.test_client()
    with c.session_transaction() as s:
        s["google_user"] = {"email": "not-an-admin@position2.com", "name": "T"}
    assert c.get("/p2/admin/agent-usage").status_code == 403
    with c.session_transaction() as s:
        s["google_user"] = {"email": "divith.k@position2.com", "name": "T"}
    r = c.get("/p2/admin/agent-usage")
    assert r.status_code == 200 and b"Agent <em>usage</em>" in r.data and b'href="/p2/admin/agent-usage"' in r.data


def test_master_agent_questions_are_runs_with_what_was_asked():
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    rows = [  # newest first, as master_store.usage_questions() returns them
        {"email": "A@position2.com", "at": now - timedelta(minutes=5), "finishedAt": None, "status": "running", "question": "LSA leads in October?"},
        {"email": "a@position2.com", "at": now - timedelta(hours=1), "finishedAt": None, "status": "running", "question": "stuck one"},
        {"email": "a@position2.com", "at": now - timedelta(hours=2), "finishedAt": now - timedelta(hours=2) + timedelta(seconds=35),
         "status": "done", "question": " Paid search clicks in Marietta on 7/23/26 ", "rating": "up"},
        {"email": "b@example.com", "at": now - timedelta(hours=3), "finishedAt": now - timedelta(hours=3), "status": "failed", "question": "q", "error": "Stopped."},
        {"email": "b@example.com", "at": now - timedelta(hours=4), "finishedAt": now - timedelta(hours=4), "status": "failed", "question": "q2", "error": "Google refused"},
        {"email": "", "at": now, "finishedAt": None, "status": "running", "question": "nobody"},
    ]
    qs = appmod._master_usage_questions(rows, now=now)
    assert [q["result"] for q in qs] == ["Running", "Did not finish", "Answered", "Stopped", "Failed", "Running"]
    assert qs[2]["at"] == "2026-12-01 13:30:00" and qs[2]["seconds"] == 35 and qs[2]["question"].startswith("Paid search")
    assert qs[2]["rating"] == "up" and qs[0]["seconds"] is None and qs[0]["email"] == "a@position2.com"

    pages = [appmod._PV_HEADER, _pv("a@position2.com", "/p2/paid-marketing/master-agent", 120, ts="2026-12-01 12:00:00 IST")]
    d = appmod._agent_usage_from_rows(pages, [appmod._AR_HEADER], [], {"master-agent": "Master Agent"}, {}, asked=qs)
    us = {u["email"]: u for u in d["users"]}
    ma = us["a@position2.com"]["agents"][0]
    assert (ma["slug"], ma["views"], ma["secs"], ma["runs"]) == ("master-agent", 1, 120, 3)
    assert ma["last"] == "2026-12-01 15:25:00"                                               # the newest question, not the page view
    assert [r["title"] for r in ma["ran"]] == ["LSA leads in October?", "stuck one", "Paid search clicks in Marietta on 7/23/26"]
    assert [r["result"] for r in ma["ran"]] == ["Running", "Did not finish", "Answered"]
    eb = us["b@example.com"]["agents"][0]                                                    # asked without a recorded page view: still counted
    assert (eb["views"], eb["runs"], [r["title"] for r in eb["ran"]]) == (0, 2, ["q", "q2"])
    assert "" not in us
    assert {a["slug"]: (a["users"], a["runs"]) for a in d["agents"]} == {"master-agent": (2, 5)}

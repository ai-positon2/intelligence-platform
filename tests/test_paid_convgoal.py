"""Conversion Goal Alert: the week-on-week judgement, the read, the monitor run and its own Slack channel. No network."""
import datetime as dt
import json

import pytest

import app as appmod
from tracker import paid_alerthub as hub
from tracker import paid_convgoal_monitor as cg
from tracker import paid_monitor as mon
from tracker import paid_monitors as pm

STAFF = "ppc@position2.com"
TODAY = dt.date(2026, 11, 30)                       # a Monday: the weeks are 23 to 29 Nov and 16 to 22 Nov
NOW = dt.datetime(2026, 11, 30, 6, 0, tzinfo=dt.timezone.utc)
ACCT = {"id": "111", "name": "Gentle Dental", "platform": "google", "currency": "USD"}


def days(last=0.0, prev=0.0, before=0.0):
    """Daily conversions: `last` spread over 23 to 29 Nov, `prev` over 16 to 22 Nov, `before` over 2 to 15 Nov."""
    out = {}
    for n in range(1, 8):
        out[(TODAY - dt.timedelta(days=n)).isoformat()] = last / 7
    for n in range(8, 15):
        out[(TODAY - dt.timedelta(days=n)).isoformat()] = prev / 7
    for n in range(15, 29):
        out[(TODAY - dt.timedelta(days=n)).isoformat()] = before / 14
    return out


def goal(gid, name, **kw):
    return {"id": gid, "name": name, "type": "WEBPAGE", "primary": kw.pop("primary", True), "days": days(**kw)}


def read(goals, cost_last=700.0, cost_prev=700.0):
    return {"today": TODAY, "goals": goals, "cost": days(cost_last, cost_prev)}


def issues(goals, **kw):
    return cg.judge_account(read(goals, **kw), ACCT)


# ── the judgement ───────────────────────────────────────────────────────────

def test_the_weeks_are_the_ones_in_the_example():
    assert cg._range(TODAY, 1, 7) == "23 to 29 Nov" and cg._range(TODAY, 8, 14) == "16 to 22 Nov"
    assert cg._range(dt.date(2026, 12, 3), 1, 7) == "26 Nov to 2 Dec"
    last, prev, before = cg.week_sums(goal("1", "g", last=14, prev=21, before=28)["days"], TODAY)
    assert (round(last), round(prev), round(before)) == (14, 21, 28)


def test_a_goal_with_no_conversions_this_week_after_some_last_week_is_stopped():
    [i] = issues([goal("1", "Form submit", last=0, prev=14)])
    assert i["kind"] == "stopped" and i["level"] == "high" and i["fingerprint"] == "convgoal:111:1"
    assert i["title"] == "Form submit: no conversions in the last 7 days"
    assert "23 to 29 Nov" in i["detail"] and "16 to 22 Nov" in i["detail"] and "14" in i["detail"]


def test_a_stopped_goal_that_only_had_a_few_before_is_medium():
    [i] = issues([goal("1", "Rare", last=0, prev=3)])
    assert i["kind"] == "stopped" and i["level"] == "medium"


def test_a_goal_silent_for_two_weeks_after_converting_before_is_medium():
    [i] = issues([goal("1", "Old", last=0, prev=0, before=20)])
    assert i["kind"] == "silent" and i["level"] == "medium"
    assert issues([goal("1", "Never", last=0, prev=0, before=0)]) == []


def test_a_drop_of_half_is_medium_and_of_four_fifths_is_high():
    [m] = issues([goal("1", "Calls", last=20, prev=40)])
    assert m["kind"] == "dropped" and m["level"] == "medium" and m["title"] == "Calls: conversions down 50%"
    [h] = issues([goal("1", "Calls", last=6, prev=40)])
    assert h["level"] == "high" and "down 85%" in h["title"]


def test_a_smaller_fall_or_a_thin_earlier_week_is_left_alone():
    assert issues([goal("1", "g", last=25, prev=40)]) == []              # down 37 percent
    assert issues([goal("1", "g", last=1, prev=9)]) == []                # the earlier week under 10: noise
    assert issues([goal("1", "g", last=50, prev=40)]) == []              # up


def test_a_paused_account_is_not_a_tracking_problem():
    assert issues([goal("1", "g", last=0, prev=14)], cost_last=0, cost_prev=700) == []
    assert issues([goal("1", "g", last=0, prev=0, before=9)], cost_last=0, cost_prev=0) == []


def test_a_drop_with_spend_cut_in_half_is_not_blamed_on_the_goal():
    assert issues([goal("1", "g", last=10, prev=40)], cost_last=200, cost_prev=700) == []
    assert len(issues([goal("1", "g", last=10, prev=40)], cost_last=560, cost_prev=700)) == 1     # 80 percent of the spend held


def test_every_goal_stopping_at_once_is_one_issue_for_the_account():
    got = issues([goal("1", "Form", last=0, prev=10), goal("2", "Call", last=0, prev=8), goal("3", "Chat", last=2, prev=2)])
    assert [i["kind"] for i in got] == ["stopped", "stopped"]            # a third goal still records, so they are told one by one
    got = issues([goal("1", "Form", last=0, prev=10), goal("2", "Call", last=0, prev=8), goal("3", "Unused", last=0, prev=0)])
    assert len(got) == 1 and got[0]["kind"] == "all" and got[0]["level"] == "high" and got[0]["fingerprint"] == "convgoal:111:all"
    assert "all 2 goals" in got[0]["detail"] and "Form" in got[0]["detail"] and "$700" in got[0]["detail"]


def test_the_worst_come_first_and_a_long_list_is_cut_with_a_count():
    gs = [goal(str(n), "G%02d" % n, last=0, prev=3) for n in range(30)] + [goal("x", "Big", last=0, prev=50)]
    got = issues(gs + [goal("keep", "Keeps", last=9, prev=9)])
    assert got[0]["title"].startswith("Big") and len(got) == cg.MAX_PER_ACCOUNT + 1
    assert got[-1]["kind"] == "more" and got[-1]["title"] == "6 more conversion goals need a look"


# ── the read ────────────────────────────────────────────────────────────────

def goal_rows(*ids):
    return [{"conversionAction": {"id": i, "name": "Goal " + i, "type": "WEBPAGE", "primaryForGoal": i == "1"}} for i in ids]


def day_rows():
    out = []
    for n in range(1, 29):
        d = (TODAY - dt.timedelta(days=n)).isoformat()
        out.append({"segments": {"conversionAction": "customers/111/conversionActions/1", "date": d}, "metrics": {"allConversions": 2.0 if n > 7 else 0}})
        out.append({"segments": {"conversionAction": "customers/111/conversionActions/2", "date": d}, "metrics": {"allConversions": 1.0}})
    return out


def search(query_log=None):
    def run(account_id, query):
        if query_log is not None:
            query_log.append(query)
        if "FROM conversion_action" in query:
            return goal_rows("1", "2")
        if "all_conversions" in query:
            return day_rows()
        rows = []
        for n in range(1, 29):
            rows.append({"customer": {"timeZone": "America/New_York"}, "segments": {"date": (TODAY - dt.timedelta(days=n)).isoformat()}, "metrics": {"costMicros": 100000000, "conversions": 1}})
        return rows
    return run


def test_the_read_uses_all_conversions_and_the_accounts_own_day():
    log = []
    r = cg.read_account("111", search(log), NOW)
    assert r["today"] == TODAY and sorted(g["id"] for g in r["goals"]) == ["1", "2"]
    assert any("metrics.all_conversions" in q for q in log) and any("status = ENABLED" in q for q in log)
    g1 = next(g for g in r["goals"] if g["id"] == "1")
    assert g1["primary"] and sum(g1["days"].values()) == 42.0 and r["cost"][(TODAY - dt.timedelta(days=1)).isoformat()] == 100.0


# ── the monitor ─────────────────────────────────────────────────────────────

def spec(accounts_search=None, **kw):
    return cg.make_spec(search_fn=accounts_search or search(), list_fn=lambda: [{"id": "111", "currency": "USD"}], now_fn=lambda: NOW, **kw)


def test_the_monitor_reads_google_accounts_judges_them_and_names_the_unreadable():
    def flaky(account_id, query):
        if account_id == "222":
            raise cg.gads.GadsError("no access")
        return search()(account_id, query)
    got = spec(flaky)["collect"]([{"id": "111", "name": "A", "platform": "google"}, {"id": "222", "name": "B", "platform": "google"}, {"id": "act_9", "name": "M", "platform": "meta"}], {})
    assert got["okIds"] == {"111"} and [u["accountId"] for u in got["unreadable"]] == ["222"] and got["hold"] == {}
    assert [(i["fingerprint"], i["kind"]) for i in got["issues"]] == [("convgoal:111:1", "stopped")]


class Store:
    def __init__(self):
        self.kv, self.rows, self.snaps = {}, {}, {}

    def state_get(self, k): return self.kv.get(k)
    def state_set(self, k, v): self.kv[k] = v
    def claim(self, k, s): return True
    def release(self, k): pass
    def issues_all(self, agent): return [r for r in self.rows.values() if r["agent"] == agent]
    def issues_put(self, rows): self.rows.update({(r["agent"], r["fingerprint"]): r for r in rows} if isinstance(rows, list) else rows)
    def snaps_put(self, *a): pass
    def snaps_prune(self, *a): pass


def test_the_agent_is_registered_with_its_own_channel():
    assert pm.AGENTS["convgoal"]["channel"] == "C0B322RN6SG" == cg.CHANNEL
    assert pm.AGENTS["convgoal"]["page"] == cg.PAGE and pm.spec_for("convgoal", Store(), now_fn=lambda: NOW, search_fn=search(), list_fn=lambda: [])["agent"] == "convgoal"


# ── the Alert Hub sends it to its own channel ──────────────────────────────

def pending(agent, account, level="high", event="new"):
    issue = mon.make_issue(agent, "%s:%s:1" % (agent, account), {"id": account, "name": "Acct " + account, "platform": "google"}, "stopped", level, "Form: no conversions in the last 7 days", "detail", "next")
    return dict(issue, event=event)


def test_the_hub_sends_this_agents_alerts_to_its_channel_and_the_others_to_the_default():
    entries = [{"agent": "convgoal", "label": "Conversion Goal Alert", "pending": [pending("convgoal", "111")], "resolved": [{"accountId": "111"}], "run": {}},
               {"agent": "kpi", "label": "KPI Monitoring", "pending": [pending("kpi", "222")], "resolved": [], "run": {}}]
    default = {"slackChannel": "C_DEFAULT", "emails": ["a@x.com"]}
    out = hub.plan(entries, [], {"clients": {}}, {"routes": {}}, default, pm.AGENTS)["routes"]
    assert set(out) == {"default", "channel:C0B322RN6SG"}
    own = out["channel:C0B322RN6SG"]
    assert own["route"]["slack"] == "C0B322RN6SG" and own["route"]["emails"] == ["a@x.com"] and own["name"] == "Conversion Goal Alert"
    assert [i["accountId"] for i in own["items"]] == ["111"] and own["resolved"] == 1
    assert [i["accountId"] for i in out["default"]["items"]] == ["222"] and out["default"]["resolved"] == 0


def test_this_agents_alerts_are_emailed_to_the_default_list_as_well_as_posted_in_its_channel():
    entries = [{"agent": "convgoal", "label": "Conversion Goal Alert", "pending": [pending("convgoal", "111")], "resolved": [], "run": {}}]
    out = hub.plan(entries, [], {"clients": {}}, {"routes": {}}, {"slackChannel": "C_DEFAULT", "emails": ["a@x.com", "b@x.com"]}, pm.AGENTS)["routes"]
    r = out["channel:C0B322RN6SG"]["route"]
    assert r["slack"] == "C0B322RN6SG" and r["emails"] == ["a@x.com", "b@x.com"]
    assert hub._destination(r) == {"emails": ["a@x.com", "b@x.com"], "slackChannel": "C0B322RN6SG"}


def test_a_client_channel_does_not_take_this_agents_alerts():
    master = {"clients": {"c1": {"name": "Gentle", "accounts": {"111": {}}}}}
    routes = {"c1": {"slackChannel": "C_CLIENT", "floor": "P1"}}
    entries = [{"agent": "convgoal", "label": "Conversion Goal Alert", "pending": [pending("convgoal", "111", level="medium")], "resolved": [], "run": {}}]
    out = hub.plan(entries, [], master, {"routes": routes}, {"slackChannel": "C_DEFAULT", "emails": []}, pm.AGENTS)["routes"]
    assert list(out) == ["channel:C0B322RN6SG"] and len(out["channel:C0B322RN6SG"]["items"]) == 1 and out["channel:C0B322RN6SG"]["skipped"] == []


class Deliver:
    def __init__(self):
        self.sent = []

    def ready(self): return {"email": False, "slack": True}
    def attempt(self, fn):
        try:
            fn()
            return {"status": "sent"}
        except Exception as e:                                       # noqa: BLE001
            return {"status": "failed", "error": str(e)}
    def send_slack(self, channel, text, blocks): self.sent.append((channel, text))
    def send_email(self, *a, **k): self.sent.append(("email",))


def test_flush_posts_to_the_channel_and_marks_the_alert_sent():
    store = Store()
    marked = []
    entry = {"agent": "convgoal", "label": "Conversion Goal Alert", "pending": [pending("convgoal", "111")], "resolved": [], "run": {"alerted": 0}}
    d = Deliver()
    orig_mark, orig_open = hub._mark, hub._open_rows
    hub._mark = lambda st, items, status, now: marked.append(items)
    hub._open_rows = lambda st, agents: []
    try:
        res = hub.flush(store, [entry], base_link="https://x", deliver=d, now=NOW, trigger="schedule", agents=pm.AGENTS)
    finally:
        hub._mark, hub._open_rows = orig_mark, orig_open
    assert [c for c, _t in d.sent] == ["C0B322RN6SG"] and "Conversion Goal Alert" in d.sent[0][1]
    assert res["sends"][0]["channel"] == "C0B322RN6SG" and res["sends"][0]["sent"] and marked and entry["run"]["alerted"] == 1


# ── routes and cards ────────────────────────────────────────────────────────

def client_as(email):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T"}
    return c


def test_the_page_needs_a_login_and_names_the_channel():
    assert client_as(None).get("/p2/paid-marketing/conversion-goal-alert").status_code == 302
    html = client_as(STAFF).get("/p2/paid-marketing/conversion-goal-alert").get_data(as_text=True)
    assert "Conversion Goal Alert" in html and 'data-channel="C0B322RN6SG"' in html and "js/conversion_goal_alert.js" in html


def test_the_card_is_on_the_paid_marketing_page_and_the_agent_is_known_to_the_state_route():
    html = client_as(STAFF).get("/p2/paid-marketing").get_data(as_text=True)
    assert 'href="/p2/paid-marketing/conversion-goal-alert" class="dash-card active c-cga"' in html
    assert client_as(None).get("/p2/paid-marketing/api/monitors/convgoal/state").status_code == 302


def test_the_test_message_goes_to_the_agents_channel(monkeypatch):
    d = Deliver()
    monkeypatch.setattr(appmod, "_mon_deliver", lambda: d)
    r = client_as(STAFF).post("/p2/paid-marketing/api/convgoal/test", data="{}", content_type="application/json", headers={"Origin": "http://localhost"})
    assert r.status_code == 200 and r.get_json()["sent"] is True and d.sent[0][0] == "C0B322RN6SG" and "test" in d.sent[0][1]
    assert client_as(None).post("/p2/paid-marketing/api/convgoal/test", data="{}", content_type="application/json").status_code == 302


def test_the_page_script_runs_in_node_syntax():
    import subprocess
    assert subprocess.run(["node", "--check", "static/js/conversion_goal_alert.js"], capture_output=True).returncode == 0

"""The QC agent (tracker/agent_qc.py and its routes in app.py): what each check says, the Excel sheet, the email, when it runs and who can use it. No network."""
import datetime as dt
import io
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import app as app_module  # noqa: E402
from monitor_fakes import Deliver, MemStore  # noqa: E402
from tracker import agent_qc as qc  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 23, 5, 0, tzinfo=UTC)                  # a Wednesday, after 09:00 IST
W, A, F, S = qc.WORKING, qc.ATTENTION, qc.FAILING, qc.SKIPPED


def iso(hours_ago):
    return (NOW - dt.timedelta(hours=hours_ago)).isoformat()


# ── pages and data routes ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("code,where,want", [
    (200, "", W), (302, "/p2/hub", W), (308, "/p2/seo-aeo/gsc-agent", W),
    (302, "/login?next=/p2/x", A), (403, "", A), (404, "", F), (500, "", F), (502, "", F), (418, "", A)])
def test_a_page_is_judged_by_what_it_answers(code, where, want):
    assert qc.page_row("Agent", "/p2/x", lambda p: (code, where))["status"] == want


def test_an_admin_only_page_that_refuses_the_check_is_working():
    assert qc.page_row("Competitor Analysis", "/p2/paid-marketing/competitor-analysis", lambda p: (403, ""), admin_only=True)["status"] == W


def test_a_page_withdrawn_on_purpose_is_working_when_it_says_so():
    assert qc.page_row("Sentiment Pulse", "/p2/s", lambda p: (404, ""), expect=404)["status"] == W


def test_a_page_that_crashes_is_not_working_and_says_why():
    def boom(path):
        raise KeyError("agents")
    r = qc.page_row("Agent", "/p2/x", boom)
    assert r["status"] == F and "KeyError" in r["comment"]


def test_a_data_read_with_an_error_in_it_is_not_working():
    assert qc.data_row("A", "Data read", "/d", lambda p: (200, {"error": "sheet not shared"}), NOW)["status"] == F
    assert qc.data_row("A", "Data read", "/d", lambda p: (500, {}), NOW)["status"] == F
    assert qc.data_row("A", "Data read", "/d", lambda p: (200, {"events": []}), NOW)["status"] == W


def test_a_data_read_that_answers_but_is_stale_needs_attention():
    stale = qc.data_row("Job Change Alert", "Data read", "/d", lambda p: (200, {"last_synced": iso(130)}), NOW, lambda b: b["last_synced"], 96, "last sync")
    fresh = qc.data_row("Job Change Alert", "Data read", "/d", lambda p: (200, {"last_synced": iso(10)}), NOW, lambda b: b["last_synced"], 96, "last sync")
    assert stale["status"] == A and fresh["status"] == W and fresh["comment"].startswith("The read answers.")


# ── freshness ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_freshness_has_three_bands():
    assert qc.freshness("A", "c", iso(5), NOW, 26, "last run")["status"] == W
    assert qc.freshness("A", "c", iso(40), NOW, 26, "last run")["status"] == A
    assert qc.freshness("A", "c", iso(80), NOW, 26, "last run")["status"] == F
    assert qc.freshness("A", "c", None, NOW, 26, "last run")["status"] == A


def test_timestamps_in_the_shapes_the_platform_saves():
    assert qc.parse_ts("2026-12-23T04:00:00+00:00") == dt.datetime(2026, 12, 23, 4, tzinfo=UTC)
    assert qc.parse_ts("2026-12-23T04:00:00Z") == dt.datetime(2026, 12, 23, 4, tzinfo=UTC)
    assert qc.parse_ts("2026-12-23 04:00") == dt.datetime(2026, 12, 23, 4, tzinfo=UTC)
    assert qc.parse_ts("2026-12-23T04:00:00") == dt.datetime(2026, 12, 23, 4, tzinfo=UTC)
    assert qc.parse_ts("") is None and qc.parse_ts("soon") is None and qc.parse_ts(None) is None


# ── connections ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_missing_key_is_named_and_a_set_one_is_working_and_no_value_is_printed():
    env = {x: "SECRET-VALUE-123" for _a, _c, names, _x in qc.CONNECTIONS for n in names for x in n.split("|")}
    del env["APOLLO_API_KEY"]
    rows = qc.connection_rows(env)
    apollo = next(r for r in rows if r["agent"] == "Contact Finder")
    assert apollo["status"] == A and "APOLLO_API_KEY" in apollo["comment"]
    assert sum(r["status"] == W for r in rows) == len(rows) - 1
    assert all("SECRET-VALUE-123" not in r["comment"] for r in rows)


def test_either_of_two_names_will_do_and_a_missing_pair_is_named_with_or():
    base = {"GOOGLE_CLIENT_ID": "x", "SECRET_KEY": "x", "WHATCONVERTS_API_SECRET": "x", "HATCONVERTS_API_TOKEN": "x"}
    rows = {r["check"]: r for r in qc.connection_rows(base)}
    assert rows["Sign-in with Google"]["status"] == W                                  # SECRET_KEY, not FLASK_SECRET_KEY
    assert rows["McHale lead sources (WhatConverts)"]["status"] == W                   # the older spelling of the token name
    none = {r["check"]: r for r in qc.connection_rows({"GOOGLE_CLIENT_ID": "x"})}
    assert "SECRET_KEY or FLASK_SECRET_KEY" in none["Sign-in with Google"]["comment"]


def test_a_stale_read_can_be_capped_at_needs_attention():
    stale = {"last_synced": iso(24 * 131)}
    capped = qc.data_row("Job Change Alert", "Data read", "/d", lambda p: (200, stale), NOW, lambda b: b["last_synced"], 96, "last sync", 10 ** 6)
    uncapped = qc.data_row("Job Change Alert", "Data read", "/d", lambda p: (200, stale), NOW, lambda b: b["last_synced"], 96, "last sync")
    assert capped["status"] == A and uncapped["status"] == F


def test_a_credential_check_that_knows_more_overrides_set():
    env = {x: "x" for _a, _c, names, _x in qc.CONNECTIONS for n in names for x in n.split("|")}
    rows = qc.connection_rows(env, {"Meta Ads token": lambda: "the token has expired"})
    meta = next(r for r in rows if r["check"] == "Meta Ads token")
    assert meta["status"] == A and "expired" in meta["comment"]
    rows = qc.connection_rows(env, {"Meta Ads token": lambda: 1 / 0})
    assert next(r for r in rows if r["check"] == "Meta Ads token")["status"] == A


def test_the_database_row():
    assert qc.database_row(lambda: None)["status"] == W

    def down():
        raise RuntimeError("Postgres connection failed")
    assert qc.database_row(down)["status"] == F


# ── scheduled jobs ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_monitors_daily_weekly_failed_and_never_run():
    state = {"runs:brandspend": [{"status": "done", "finishedAt": iso(5)}],
             "runs:disapproved": [{"status": "done", "finishedAt": iso(60)}],
             "runs:copycheck": [{"status": "done", "finishedAt": iso(5 * 24)}],
             "runs:geoconf": [{"status": "failed", "finishedAt": iso(2), "error": "quota used up"}]}
    agents = {"brandspend": {"label": "Brand Spend Alert"}, "disapproved": {"label": "Disapproved Ads Tracker"}, "copycheck": {"label": "Ad Copy Checker", "weekdays": (0,)},
              "geoconf": {"label": "Location Conflicts"}, "kpi": {"label": "KPI Monitoring"}}
    by = {r["agent"]: r for r in qc.monitor_rows(state.get, agents, NOW)}
    assert by["Brand Spend Alert"]["status"] == W
    assert by["Disapproved Ads Tracker"]["status"] == F                      # 60 hours against a daily job
    assert by["Ad Copy Checker"]["status"] == W                              # weekly: five days is fine
    assert by["Location Conflicts"]["status"] == F and "quota used up" in by["Location Conflicts"]["comment"]
    assert by["KPI Monitoring"]["status"] == A and "No run" in by["KPI Monitoring"]["comment"]


def test_the_daily_todo_list_is_not_expected_at_weekends():
    state = {"dailytodo:runs": [{"at": iso(70)}], "runs:changes": [{"at": iso(1)}], "copycheck:weekly": {"at": iso(3 * 24)}}
    monday = dt.datetime(2026, 12, 21, 5, 0, tzinfo=UTC)
    friday_run = (monday - dt.timedelta(hours=65)).isoformat()
    rows = qc.job_rows({"dailytodo:runs": [{"at": friday_run}], "runs:changes": [{"at": (monday - dt.timedelta(hours=1)).isoformat()}],
                        "copycheck:weekly": {"at": (monday - dt.timedelta(days=7)).isoformat()}}.get, monday)
    assert {r["agent"]: r["status"] for r in rows} == {"Change History": W, "Ad Copy Checker (weekly digest)": W, "Daily To-Do List": W}
    midweek = {r["agent"]: r["status"] for r in qc.job_rows(state.get, NOW)}
    assert midweek["Daily To-Do List"] == F                                  # 70 hours old on a Wednesday
    assert midweek["Change History"] == W


def test_change_history_that_reports_an_error_needs_attention():
    rows = qc.job_rows({"runs:changes": [{"at": iso(1), "error": "Google Ads quota"}]}.get, NOW)
    assert rows[0]["status"] == A and "quota" in rows[0]["comment"]


def test_the_event_worker_heartbeat():
    assert qc.worker_row(iso(0.01), NOW)["status"] == W
    assert qc.worker_row(iso(0.1), NOW)["status"] == A
    assert qc.worker_row(iso(3), NOW)["status"] == F
    assert qc.worker_row(None, NOW)["status"] == A


# ── Ad Previews ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def page_with(built):
    return '<script>const DATA={"builtAt":"%s","ads":[]}</script>' % built


def test_ad_previews_per_client():
    built = lambda h: (NOW - dt.timedelta(hours=h)).strftime("%Y-%m-%d %H:%M")                       # noqa: E731
    answers = {"https://x/a/": (200, page_with(built(1))), "https://x/b/": (200, page_with(built(10))), "https://x/c/": (200, page_with(built(60))),
               "https://x/d/": (401, ""), "https://x/e/": (500, ""), "https://x/f/": (200, "<html>no date</html>")}

    def fetch(url):
        if url == "https://x/g/":
            raise TimeoutError("timed out")
        return answers[url]
    rows = qc.ad_preview_rows([("A", "https://x/a/"), ("B", "https://x/b/"), ("C", "https://x/c/"), ("D", "https://x/d/"), ("E", "https://x/e/"), ("F", "https://x/f/"), ("G", "https://x/g/")], fetch, NOW)
    by = {r["agent"]: r["status"] for r in rows}
    assert by == {"Ad Previews · A": W, "Ad Previews · B": A, "Ad Previews · C": F, "Ad Previews · D": A, "Ad Previews · E": F, "Ad Previews · F": A, "Ad Previews · G": F}
    assert "password" in next(r for r in rows if r["agent"].endswith("D"))["comment"]


# ── a run ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_group_of_checks_that_crashes_is_one_not_checked_row():
    def boom():
        raise RuntimeError("the sheet library is missing")
        yield
    rows = qc.guard("Agent data", "Data read", boom)
    assert len(rows) == 1 and rows[0]["status"] == S and "sheet library" in rows[0]["comment"]


def test_counts_order_and_headline():
    rows = [qc.row("B", "c", W), qc.row("A", "c", F, "x"), qc.row("C", "c", A), qc.row("D", "c", S), qc.row("A", "b", W)]
    assert qc.counts(rows) == {F: 1, A: 1, S: 1, W: 2}
    assert [r["status"] for r in qc.ordered(rows)] == [F, A, S, W, W]
    assert qc.headline(rows) == "2 of 5 checks need a look: 1 not working, 1 need attention."
    assert qc.headline([qc.row("A", "c", W)]) == "All 1 checks passed."


# ── when it runs ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_it_runs_every_other_day_from_nine_ist():
    store = MemStore()
    assert qc.due(store, NOW)                                                                   # never run
    assert not qc.due(store, NOW.replace(hour=2, minute=0))                                     # before 09:00 IST
    assert not qc.due(store, NOW.replace(hour=13))                                              # after the window
    qc.save(store, [qc.row("A", "c", W)], NOW)
    assert not qc.due(store, NOW + dt.timedelta(days=1))                                        # the next day: no
    assert qc.due(store, NOW + dt.timedelta(days=2, minutes=-5))                                # two days later, a little earlier in the morning: yes (47 hours)
    assert not qc.due(store, NOW + dt.timedelta(hours=30))


def test_save_keeps_the_last_run_and_the_history():
    store = MemStore()
    for i in range(qc.RUNS_KEPT + 3):
        qc.save(store, [qc.row("A", "c", F if i % 2 else W)], NOW + dt.timedelta(days=2 * i))
    assert len(store.state_get(qc.RUNS_KEY)) == qc.RUNS_KEPT
    last = store.state_get(qc.KEY)
    assert last["rows"] and last["counts"][W] + last["counts"][F] == 1 and last["headline"]


def test_recipients_saved_beat_the_environment():
    store = MemStore()
    assert qc.recipients(store, {"QC_AGENT_RECIPIENTS": "a@position2.com, b@position2.com"}) == ["a@position2.com", "b@position2.com"]
    store.state_set(qc.SETTINGS_KEY, {"emails": ["c@position2.com"]})
    assert qc.recipients(store, {"QC_AGENT_RECIPIENTS": "a@position2.com"}) == ["c@position2.com"]
    assert qc.recipients(MemStore(), {}) == []


# ── the sheet and the email ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_sheet_has_the_four_columns_worst_first_and_no_formulas():
    from openpyxl import load_workbook
    rows = [qc.row("Good", "Page opens", W, "ok"), qc.row("Bad", "Page opens", F, "=HYPERLINK(\"http://evil\")"), qc.row("Meh", "Keys", A, "late")]
    wb = load_workbook(io.BytesIO(qc.build_xlsx(rows, NOW)))
    ws = wb["Agent status"]
    assert [c.value for c in ws[1]] == ["Agent Name", "Check", "Status", "Comment"]
    assert [ws.cell(row=i, column=3).value for i in (2, 3, 4)] == [F, A, W]
    assert ws.cell(row=2, column=4).value.startswith("'=")                                      # shown as text, never run as a formula
    assert wb["Summary"]["B2"].value == qc.headline(rows)


def test_the_email_lists_what_needs_a_look_and_attaches_the_sheet():
    d = Deliver()
    rows = [qc.row("Good", "Page opens", W), qc.row("Bad <b>", "Page opens", F, "500 & more")]
    out = qc.send_report(d, ["a@position2.com"], rows, NOW, "https://p/p2/admin/qc-agent")
    mail = d.emails[0]
    assert out == "Emailed to 1 person." and mail["to"] == ["a@position2.com"]
    assert "1 of 2 checks need a look" in mail["subject"] and "Bad <b>" in mail["text"]
    assert "Bad &lt;b&gt;" in mail["html"] and "500 &amp; more" in mail["html"] and "<b>Bad" not in mail["html"]
    name, data, mime = mail["attachments"][0]
    assert name == "agent-qc-2026-12-23.xlsx" and data[:2] == b"PK" and mime.endswith("spreadsheetml.sheet")


def test_no_recipients_or_no_email_set_up_sends_nothing_and_says_so():
    d = Deliver()
    assert "No recipients" in qc.send_report(d, [], [qc.row("A", "c", W)], NOW)
    d.ready = lambda: {"email": False, "slack": False}
    assert "not set up" in qc.send_report(d, ["a@position2.com"], [qc.row("A", "c", W)], NOW)
    assert d.emails == []


# ── the platform side ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────

class World:
    def __init__(self):
        self.store, self.spawned = MemStore(), []
        self.store.StoreUnavailable = MemStore.StoreUnavailable


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(app_module, "_mon_store", lambda: w.store)
    monkeypatch.setattr(app_module, "_mon_spawn", lambda fn: w.spawned.append(fn))
    monkeypatch.setattr(app_module, "_mon_base", lambda: "https://p.example")
    return w


def client_as(email):
    c = app_module.app.test_client()
    if email:
        with c.session_transaction() as s:
            s["google_user"] = {"email": email, "name": "T"}
    return c


ADMIN = sorted(app_module.ADMIN_EMAILS)[0]


def test_only_admins_reach_the_page_its_data_and_the_sheet(world):
    for path in ("/p2/admin/qc-agent", "/p2/admin/qc-agent/data", "/p2/admin/qc-agent/export"):
        assert client_as(None).get(path).status_code == 302
        assert client_as("someone@position2.com").get(path).status_code in (302, 403)
        assert client_as("outsider@gmail.com").get(path).status_code in (302, 403)
    assert client_as(ADMIN).get("/p2/admin/qc-agent").status_code == 200
    assert client_as("someone@position2.com").post("/p2/admin/qc-agent/run", json={}).status_code in (302, 403)


def test_the_scheduled_call_needs_the_secret(world, monkeypatch):
    c = app_module.app.test_client()
    monkeypatch.delenv("MONITOR_ALERT_SECRET", raising=False)
    assert c.post("/api/qc-agent/scheduled", json={}).status_code == 403
    monkeypatch.setenv("MONITOR_ALERT_SECRET", "s3cret")
    assert c.post("/api/qc-agent/scheduled", json={}).status_code == 403
    assert c.post("/api/qc-agent/scheduled", json={}, headers={"X-Monitor-Secret": "wrong"}).status_code == 403
    assert world.spawned == []


def test_the_scheduled_call_starts_a_run_only_when_due_or_forced(world, monkeypatch):
    monkeypatch.setenv("MONITOR_ALERT_SECRET", "s3cret")
    c, h = app_module.app.test_client(), {"X-Monitor-Secret": "s3cret"}
    monkeypatch.setattr(qc, "due", lambda store, now: False)
    r = c.post("/api/qc-agent/scheduled", json={}, headers=h)
    assert r.status_code == 200 and r.get_json()["started"] is False and world.spawned == []
    assert c.post("/api/qc-agent/scheduled", json={"force": True}, headers=h).status_code == 202 and len(world.spawned) == 1
    monkeypatch.setattr(qc, "due", lambda store, now: True)
    assert c.post("/api/qc-agent/scheduled", json={}, headers=h).status_code == 202 and len(world.spawned) == 2


def test_recipients_are_saved_checked_and_shown(world):
    c = client_as(ADMIN)
    r = c.post("/p2/admin/qc-agent/settings", json={"emails": "A@Position2.com; b@position2.com, a@position2.com"})
    assert r.status_code == 200 and r.get_json()["emails"] == ["a@position2.com", "b@position2.com"]
    assert c.get("/p2/admin/qc-agent/data").get_json()["emails"] == ["a@position2.com", "b@position2.com"]
    assert c.post("/p2/admin/qc-agent/settings", json={"emails": "not an address"}).status_code == 400
    assert c.post("/p2/admin/qc-agent/settings", json={"emails": [f"p{i}@position2.com" for i in range(21)]}).status_code == 400
    assert c.post("/p2/admin/qc-agent/settings", data="emails=x").status_code == 400                      # not JSON: a form from another site cannot save


def test_run_now_needs_json_and_starts_a_background_run(world):
    c = client_as(ADMIN)
    assert c.post("/p2/admin/qc-agent/run", data="x=1").status_code == 400 and world.spawned == []
    assert c.post("/p2/admin/qc-agent/run", json={}).status_code == 202 and len(world.spawned) == 1


def test_the_sheet_download_is_404_until_a_run_exists_then_an_xlsx(world):
    c = client_as(ADMIN)
    assert c.get("/p2/admin/qc-agent/export").status_code == 404
    qc.save(world.store, [qc.row("A", "c", W, "ok"), qc.row("B", "c", F, "down")], NOW)
    r = c.get("/p2/admin/qc-agent/export")
    assert r.status_code == 200 and r.data[:2] == b"PK" and "agent-qc-2026-12-23.xlsx" in r.headers["Content-Disposition"]
    data = c.get("/p2/admin/qc-agent/data").get_json()
    assert data["columns"] == ["Agent Name", "Check", "Status", "Comment"] and data["rows"][0]["status"] == F and "rows" not in data["last"]


def test_a_whole_run_checks_the_real_pages_saves_and_emails(world, monkeypatch):
    """The page list comes from the app's own routes; the network and the database-only parts are replaced."""
    d = Deliver()
    import tracker.market_radar_deliver as real
    monkeypatch.setattr(real, "send_email", d.send_email)
    monkeypatch.setattr(real, "ready", d.ready)
    monkeypatch.setattr(app_module, "_qc_fetch_factory", lambda: (lambda url, env="": (200, page_with(NOW.strftime("%Y-%m-%d %H:%M")))))
    world.store.state_set(qc.SETTINGS_KEY, {"emails": ["ops@position2.com"]})
    summary = app_module._qc_run("test", "https://p.example")
    assert summary and summary["checks"] > 40
    last = world.store.state_get(qc.KEY)
    agents = {r["agent"] for r in last["rows"]}
    assert "Platform" in agents and any(a.startswith("Paid Marketing") or a == "Brand Spend Alert" for a in agents)
    assert any(a.startswith("Client portal") for a in agents) and any(a.startswith("Ad Previews") for a in agents)
    assert [r for r in last["rows"] if r["check"] == "Page opens" and r["status"] == F] == []         # no agent page errors in the app as shipped
    assert d.emails and d.emails[0]["to"] == ["ops@position2.com"] and d.emails[0]["attachments"][0][1][:2] == b"PK"
    assert world.store.locks == set()                                                                  # released
    assert last["email"] == "Emailed to 1 person." and last["trigger"] == "test"


def test_a_second_run_at_the_same_time_does_nothing(world):
    world.store.locks.add(qc.LOCK_KEY)
    assert app_module._qc_run("test", "https://p.example") is None
    assert world.store.state_get(qc.KEY) is None


def test_the_workflow_back_up_calls_the_secret_guarded_address():
    text = open(os.path.join(ROOT, ".github", "workflows", "agent-qc.yml"), encoding="utf-8").read()
    assert "/api/qc-agent/scheduled" in text and "X-Monitor-Secret: $SECRET" in text and "secrets.MONITOR_ALERT_SECRET" in text
    code = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    assert 'threading.Thread(target=_qc_timer' in code

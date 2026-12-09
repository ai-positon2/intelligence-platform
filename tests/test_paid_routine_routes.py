"""Routine Checks: the routes and the pages (app.py, templates, static/js)."""
import os
import shutil
import subprocess

import pytest

import app as app_module
from tracker import paid_routine

STAFF = "ana@position2.com"
API = "/p2/paid-marketing/api"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def client_as(email):
    c = app_module.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T"}
    return c


@pytest.mark.parametrize("path", ["/p2/paid-marketing/routine-checks", API + "/routine/catalog",
                                  API + "/routine/sweep?account=1"])
def test_signed_out_and_outside_staff_are_turned_away(path):
    assert client_as(None).get(path).status_code == 302 and client_as("someone@gmail.com").get(path).status_code == 302


def test_the_pages_load_and_are_on_the_paid_marketing_page():
    c = client_as(STAFF)
    rc = c.get("/p2/paid-marketing/routine-checks").get_data(as_text=True)
    assert "Routine Checks" in rc and 'id="acctPick"' in rc and "js/routine_checks.js" in rc and "select option{background:#fff;color:#000}" in rc
    paid = c.get("/p2/paid-marketing").get_data(as_text=True)
    assert 'href="/p2/paid-marketing/routine-checks"' in paid and "u:'/p2/paid-marketing/routine-checks'" in paid
    assert "auction-insights" not in paid


def test_the_catalog_route_filters():
    c = client_as(STAFF)
    j = c.get(API + "/routine/catalog").get_json()
    assert len(j["checks"]) >= 25 and j["summary"]["total"] == len(j["checks"]) and len(j["cadences"]) == 3 and "quarterly" not in {c["cadence"] for c in j["checks"]}
    daily = c.get(API + "/routine/catalog?cadence=daily").get_json()["checks"]
    assert daily and all(x["cadence"] == "daily" for x in daily)
    assert c.get(API + "/routine/catalog?q=zzzz").get_json()["checks"] == []


def test_the_sweep_route(monkeypatch):
    seen = {}

    def fake(account, **kw):
        seen.update(account=account, **kw)
        if account == "bad":
            raise paid_routine.BadRequest("Run the sweep on one account at a time: pick an account, not an MCC.")
        return {"account": {"id": account, "name": "A", "currency": "USD"}, "sections": [], "summary": {"high": 0, "medium": 0, "failed": []}}
    monkeypatch.setattr(paid_routine, "sweep_for", fake)
    c = client_as(STAFF)
    r = c.get(API + "/routine/sweep?account=1234567890&start=2026-11-01&end=2026-11-30&home=US&sections=country,terms&refresh=1")
    assert r.status_code == 200 and seen["home"] == "US" and seen["only"] == ["country", "terms"] and seen["force"] is True
    r = c.get(API + "/routine/sweep?account=bad")
    assert r.status_code == 400 and "one account at a time" in r.get_json()["error"]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("name", ["routine_checks.js"])
def test_the_scripts_parse(name):
    r = subprocess.run(["node", "--check", os.path.join(ROOT, "static", "js", name)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


class FakeStore:
    def __init__(self):
        self.v = {}

    def state_get(self, key, default=None):
        return self.v.get(key, default)

    def state_set(self, key, value):
        self.v[key] = value


def test_ticking_a_check_and_the_catalog_showing_it(monkeypatch):
    from tracker import paid_monitor_store, paid_routine_ticks as ticks
    st = FakeStore()
    monkeypatch.setattr(paid_monitor_store, "state_get", st.state_get)
    monkeypatch.setattr(paid_monitor_store, "state_set", st.state_set)
    c = client_as(STAFF)
    before = c.get(API + "/routine/catalog").get_json()
    assert before["ran"]["pacing"]["ran"] is False and before["ranSummary"]["daily"]["ran"] == 0
    r = c.post(API + "/routine/tick", json={"id": "pacing", "ran": True})
    assert r.status_code == 200 and r.get_json()["ran"] is True and r.get_json()["by"] == STAFF
    after = c.get(API + "/routine/catalog").get_json()
    assert after["ran"]["pacing"]["ran"] is True and after["ranSummary"]["daily"]["ran"] == 1 and after["ran"]["pacing"]["at"]
    assert c.post(API + "/routine/tick", json={"id": "pacing", "ran": False}).get_json()["ran"] is False
    assert c.post(API + "/routine/tick", json={"id": "nope", "ran": True}).status_code == 400
    assert client_as(None).post(API + "/routine/tick", json={"id": "pacing", "ran": True}).status_code == 302
    assert ticks.KEY in st.v


def test_a_sweep_ticks_the_checks_it_read(monkeypatch):
    from tracker import paid_monitor_store
    st = FakeStore()
    monkeypatch.setattr(paid_monitor_store, "state_get", st.state_get)
    monkeypatch.setattr(paid_monitor_store, "state_set", st.state_set)
    monkeypatch.setattr(paid_routine, "sweep_for", lambda account, **kw: {"account": {"id": account, "name": "A", "currency": "USD"}, "summary": {"high": 0, "medium": 0, "failed": []},
        "sections": [{"key": "country", "checkId": "country"}, {"key": "terms", "checkId": "sqr", "error": "boom"}]})
    c = client_as(STAFF)
    assert c.get(API + "/routine/sweep?account=1234567890").status_code == 200
    ran = c.get(API + "/routine/catalog?account=1234567890").get_json()["ran"]
    assert ran["country"]["ran"] is True and ran["country"]["source"] == "sweep" and ran["sqr"]["ran"] is False

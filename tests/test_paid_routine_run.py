"""Routine Checks: running one check for one account (tracker/paid_routine_run.py and the routes)."""
import importlib

import pytest

import app as app_module
from tracker import paid_gads_segments as gads
from tracker import paid_routine_catalog as cat
from tracker import paid_routine_run as run

ACCT = {"id": "1234567890", "name": "Acme", "currency": "USD"}
STAFF = "ana@position2.com"
API = "/p2/paid-marketing/api/routine"


def test_every_runner_is_a_check_in_the_catalog_and_every_module_has_report_for():
    ids = set(cat.by_id())
    assert set(run.runnable()) <= ids and len(run.runnable()) == 15
    for check, mod in run.MONITOR.items():
        assert hasattr(importlib.import_module("tracker." + mod), "report_for"), mod
    assert {c["section"] for c in cat.CATALOG if c["section"]} == set(run.SWEEP.values())


def test_a_monitor_check_lists_the_findings_worst_first():
    class Mod:
        @staticmethod
        def report_for(account_id):
            return {"warnings": ["partial"], "accounts": [{"name": "Acme", "findings": [
                {"level": "low", "title": "Small", "detail": "d1", "nextStep": "n1"}, {"level": "high", "title": "Big", "detail": "d2"}]}]}
    out = run.run_check("brand-is", "1234567890", module_fn=lambda name: Mod, accounts_fn=lambda: [ACCT], groups_fn=lambda: [])
    assert out["kind"] == "findings" and [f["title"] for f in out["findings"]] == ["Big", "Small"] and out["findings"][1]["next"] == "n1"
    assert out["warnings"] == ["partial"] and out["account"]["name"] == "Acme" and out["total"] == 2


def test_a_sweep_check_returns_its_section():
    sec = {"key": "terms", "title": "Search terms", "rows": [{"label": "x"}], "findings": [{"level": "high", "text": "waste"}]}
    out = run.run_check("sqr", "1234567890", sweep_fn=lambda acct, **kw: {"account": ACCT, "range": {"from": "a", "to": "b", "days": 1}, "sections": [dict(sec)]})
    assert out["kind"] == "section" and out["section"]["key"] == "terms" and out["findings"][0]["text"] == "waste"
    with pytest.raises(gads.GadsError):
        run.run_check("sqr", "1234567890", sweep_fn=lambda acct, **kw: {"account": ACCT, "sections": [{"key": "terms", "error": "nope", "rows": [], "findings": []}]})


def test_a_check_without_a_runner_and_an_mcc_are_refused():
    with pytest.raises(KeyError):
        run.run_check("pacing", "1234567890")
    with pytest.raises(run.BadRequest):
        run.run_check("kpi", "mcc-1", module_fn=lambda n: None, accounts_fn=lambda: [ACCT],
                      groups_fn=lambda: [{"id": "mcc-1", "name": "M", "currency": "USD", "accountIds": ["1234567890"]}])


class Store:
    def __init__(self):
        self.v = {}

    def state_get(self, key, default=None):
        return self.v.get(key, default)

    def state_set(self, key, value):
        self.v[key] = value


def client_as(email):
    c = app_module.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T"}
    return c


def fake_store(monkeypatch):
    from tracker import paid_monitor_store
    st = Store()
    monkeypatch.setattr(paid_monitor_store, "state_get", st.state_get)
    monkeypatch.setattr(paid_monitor_store, "state_set", st.state_set)
    return st


def test_the_run_route_ticks_the_check_for_that_account_only(monkeypatch):
    fake_store(monkeypatch)
    monkeypatch.setattr(run, "run_check", lambda cid, account, **kw: {"check": cid, "kind": "findings", "account": dict(ACCT, id=account), "findings": [], "warnings": [], "ranAt": "x"})
    c = client_as(STAFF)
    r = c.get(API + "/run?check=kpi&account=1234567890")
    assert r.status_code == 200 and r.get_json()["ran"]["ran"] is True and r.get_json()["ran"]["source"] == "run"
    mine = c.get(API + "/catalog?account=1234567890").get_json()
    other = c.get(API + "/catalog?account=9999999999").get_json()
    team = c.get(API + "/catalog").get_json()
    assert mine["ran"]["kpi"]["ran"] is True and other["ran"]["kpi"]["ran"] is False and team["ran"]["kpi"]["ran"] is False
    assert "kpi" in mine["runnable"] and "pacing" not in mine["runnable"]
    assert c.get(API + "/catalog?account=abc").status_code == 400


def test_the_run_route_errors(monkeypatch):
    fake_store(monkeypatch)
    c = client_as(STAFF)
    assert c.get(API + "/run?check=pacing&account=1234567890").status_code == 400

    def boom(*a, **k):
        raise gads.GadsError("quota", "slow down")
    monkeypatch.setattr(run, "run_check", boom)
    r = c.get(API + "/run?check=kpi&account=1234567890")
    assert r.status_code == 429 and r.get_json()["error"] == "slow down"
    assert client_as(None).get(API + "/run?check=kpi&account=1").status_code == 302


def test_ticks_by_account(monkeypatch):
    fake_store(monkeypatch)
    c = client_as(STAFF)
    assert c.post(API + "/tick", json={"id": "pacing", "ran": True, "account": "1234567890"}).status_code == 200
    assert c.post(API + "/tick", json={"id": "pacing", "ran": True, "account": "12"}).status_code == 400
    assert c.get(API + "/catalog?account=1234567890").get_json()["ran"]["pacing"]["ran"] is True
    assert c.get(API + "/catalog").get_json()["ran"]["pacing"]["ran"] is False

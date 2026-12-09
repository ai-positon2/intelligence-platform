"""Routine Checks and Auction Insights: the routes and the pages (app.py, templates, static/js)."""
import base64
import os
import shutil
import subprocess

import pytest

import app as app_module
from tests.test_paid_auction import CSV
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


@pytest.mark.parametrize("path", ["/p2/paid-marketing/routine-checks", "/p2/paid-marketing/auction-insights", API + "/routine/catalog",
                                  API + "/routine/sweep?account=1", API + "/auction/filters"])
def test_signed_out_and_outside_staff_are_turned_away(path):
    assert client_as(None).get(path).status_code == 302 and client_as("someone@gmail.com").get(path).status_code == 302


def test_the_pages_load_and_are_on_the_paid_marketing_page():
    c = client_as(STAFF)
    rc = c.get("/p2/paid-marketing/routine-checks").get_data(as_text=True)
    assert "Routine Checks" in rc and 'id="acctPick"' in rc and "js/routine_checks.js" in rc and "select option{background:#fff;color:#000}" in rc
    ai = c.get("/p2/paid-marketing/auction-insights").get_data(as_text=True)
    assert "Auction Insights" in ai and 'id="fileCur"' in ai and "js/auction_insights.js" in ai and "select option{background:#fff;color:#000}" in ai
    paid = c.get("/p2/paid-marketing").get_data(as_text=True)
    for slug in ("routine-checks", "auction-insights"):
        assert 'href="/p2/paid-marketing/%s"' % slug in paid and "u:'/p2/paid-marketing/%s'" % slug in paid


def test_the_catalog_route_filters():
    c = client_as(STAFF)
    j = c.get(API + "/routine/catalog").get_json()
    assert len(j["checks"]) >= 25 and j["summary"]["total"] == len(j["checks"]) and len(j["cadences"]) == 4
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


def enc(raw, name):
    return {"name": name, "data": base64.b64encode(raw).decode()}


def post(c, filters=None, cur=CSV, prior=None, **extra):
    body = {"file": enc(cur, "a.csv"), "filters": filters or {}}
    if prior:
        body["prior"] = enc(prior, "b.csv")
    body.update(extra)
    return c.post(API + "/auction/analyse", json=body)


def test_the_auction_routes():
    c = client_as(STAFF)
    spec = c.get(API + "/auction/filters").get_json()
    assert len(spec["filters"]) >= 20 and {g["key"] for g in spec["groups"]} >= {"domain", "campaign", "device"}
    r = post(c, {"minOverlap": 20, "you": True})
    j = r.get_json()
    assert r.status_code == 200 and [x["domain"] for x in j["rows"]] == ["rival.com", "mid.com"] and j["you"]["imprShare"] == 0.452
    assert j["file"]["name"] == "a.csv" and j["file"]["rows"] == 4
    r2 = post(c, {}, prior=CSV.replace(b"mid.com", b"old.com"))
    assert r2.get_json()["hasPrior"] is True and r2.get_json()["prior"]["name"] == "b.csv"


def test_the_auction_route_refuses_bad_input():
    c = client_as(STAFF)
    assert c.post(API + "/auction/analyse", json={}).status_code == 400
    assert post(c, cur=b"nothing useful here\n").status_code == 400
    assert post(c, filters=[1]).status_code == 400
    assert c.post(API + "/auction/analyse", json={"file": {"name": "a.csv", "data": "***"}}).status_code == 400
    assert c.post(API + "/auction/analyse", data="x", content_type="multipart/form-data").status_code == 415      # the paid marketing JSON-only rule
    assert client_as(None).post(API + "/auction/analyse", json={}).status_code == 302


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("name", ["routine_checks.js", "auction_insights.js"])
def test_the_scripts_parse(name):
    r = subprocess.run(["node", "--check", os.path.join(ROOT, "static", "js", name)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr

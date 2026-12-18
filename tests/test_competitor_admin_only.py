"""Competitor Analysis (Paid Marketing) is open to admins only (ADMIN_ONLY_PAID_AGENTS in app.py, 2026-12-18).

The wall is one before_request over the agent's whole path family, so these tests sweep the URL map for every rule in it rather than listing the
routes by hand: a route added to the agent later is covered the day it lands. Views are never run for a refused user (the wall answers first).
"""

import os
import sys

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402

_ADMIN = "divith.k@position2.com"
_STAFF = "not-an-admin@position2.com"
_EXTERNAL = "someone@example.com"
_PAGE = "/p2/paid-marketing/competitor-analysis"
_HUB = "/p2/paid-marketing"


def _client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T"}
    return c


def _agent_rules():
    roots = [r for roots in appmod.ADMIN_ONLY_PAID_AGENTS.values() for r in roots]
    rules = [r for r in appmod.app.url_map.iter_rules() if any(r.rule == x or r.rule.startswith(x.rstrip("/") + "/") for x in roots)]
    assert len(rules) >= 9, "found too few Competitor Analysis routes, so this sweep proves nothing: %s" % [r.rule for r in rules]
    return rules


def _open(client, rule):
    method = "GET" if "GET" in rule.methods else sorted(rule.methods - {"HEAD", "OPTIONS"})[0]
    return client.open(rule.rule, method=method, json={} if method != "GET" else None)


def test_the_agent_is_listed_as_admin_only():
    assert "competitor-analysis" in appmod.ADMIN_ONLY_PAID_AGENTS
    assert any(r.rule == _PAGE for r in _agent_rules())


def test_every_route_of_the_agent_refuses_a_non_admin_staff_user():
    c = _client(_STAFF)
    for rule in _agent_rules():
        r = _open(c, rule)
        assert r.status_code == 403, "%s %s answered %s to a non-admin" % (sorted(rule.methods), rule.rule, r.status_code)


def test_the_page_says_admins_only_and_links_back():
    r = _client(_STAFF).get(_PAGE)
    body = r.get_data(as_text=True)
    assert r.status_code == 403
    assert "admins only" in body and 'href="/p2/paid-marketing"' in body


def test_an_api_refusal_is_json_and_says_why():
    r = _client(_STAFF).get("/p2/paid-marketing/api/compete/report?account=1")
    assert r.status_code == 403
    assert r.get_json()["kind"] == "admin-only"
    p = _client(_STAFF).post("/p2/paid-marketing/api/compete/refresh", json={})
    assert p.status_code == 403 and p.get_json()["kind"] == "admin-only"


def test_an_admin_gets_through_the_wall():
    c = _client(_ADMIN)
    r = c.get(_PAGE)
    assert r.status_code == 200
    assert "Competitor" in r.get_data(as_text=True)
    # the wall itself lets every admin request through, for every route of the agent
    for rule in _agent_rules():
        with appmod.app.test_request_context(rule.rule):
            appmod.session["google_user"] = {"email": _ADMIN}
            assert appmod._admin_only_paid_wall() is None


def test_signed_out_and_outside_users_are_sent_on_not_shown_the_wall():
    assert _client().get(_PAGE).status_code == 302                    # to sign in
    r = _client(_EXTERNAL).get(_PAGE)
    assert r.status_code == 302 and r.headers["Location"].endswith("/app")


def test_other_paid_marketing_pages_stay_open_to_staff():
    assert _client(_STAFF).get(_HUB).status_code == 200
    assert _client(_STAFF).get("/p2/paid-marketing/pacing-desk").status_code == 200


def test_a_lookalike_path_is_not_caught_by_the_wall():
    assert appmod._admin_only_paid_hit("/p2/paid-marketing/competitor-analysis-x") is None
    assert appmod._admin_only_paid_hit("/p2/paid-marketing/api/competitors") is None
    assert appmod._admin_only_paid_hit(_PAGE) == "competitor-analysis"
    assert appmod._admin_only_paid_hit("/p2/paid-marketing/api/compete/ads") == "competitor-analysis"


def test_the_card_is_locked_for_non_admins_and_a_link_for_admins():
    staff = _client(_STAFF).get(_HUB).get_data(as_text=True)
    assert "ca-locked" in staff and "Admins only" in staff
    assert 'href="/p2/paid-marketing/competitor-analysis"' not in staff
    assert "u:'/p2/paid-marketing/competitor-analysis'" not in staff          # gone from the search palette too
    admin = _client(_ADMIN).get(_HUB).get_data(as_text=True)
    assert 'href="/p2/paid-marketing/competitor-analysis" class="dash-card active c-ca"' in admin
    assert "ca-locked\"" not in admin and "u:'/p2/paid-marketing/competitor-analysis'" in admin


def test_the_master_agent_does_not_offer_it_to_a_non_admin():
    from tracker import vimi_catalog
    hidden = appmod._master_tools_factory(_STAFF, user={"email": _STAFF})[1]
    assert "competitor-analysis" in hidden
    assert "competitor-analysis" not in vimi_catalog.roster(hidden)
    assert "competitor-analysis" not in appmod._master_tools_factory(_ADMIN, user={"email": _ADMIN})[1]


def test_emptying_the_switch_opens_it_again(monkeypatch):
    monkeypatch.setattr(appmod, "ADMIN_ONLY_PAID_AGENTS", {})
    assert _client(_STAFF).get(_PAGE).status_code == 200

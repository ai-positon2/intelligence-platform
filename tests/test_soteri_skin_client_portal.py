"""/soteriskin -- Soteri Skin's own client portal: Creative Analysis and Ad Previews.

Modeled on /42northdental. Pinned here: only @soteriskin.com and @position2.com get in, the two agents stay off
the public /app catalog, Creative Analysis reads only Soteri's own two ad accounts through the client-gated route,
and Ad Previews passes the Railway dashboard through the portal (its secret-protected admin routes stay closed).
"""
import os
import sys

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402
from tracker import paid_creative_roas as ca  # noqa: E402

HOME = "/soteriskin"
CA_DASH = HOME + "/agents/creative-analysis/dashboard"
CA_DATA = CA_DASH + "/data"
AP = HOME + "/agents/ad-previews"
AP_DASH = AP + "/dashboard/"
META, GOOGLE = "act_261215873024315", "9557969390"


def _client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T", "given_name": "T"}
    return c


def test_signed_out_is_bounced_to_login():
    assert _client().get(HOME, follow_redirects=False).status_code in (302, 401, 403)


def test_an_unrelated_domain_is_denied_everywhere_under_the_slug():
    c = _client("someone@gmail.com")
    for path in (HOME, HOME + "/agents/creative-analysis", CA_DASH, CA_DATA + "?account=" + META, AP + "/use", AP_DASH, AP_DASH + "api/summary"):
        assert c.get(path).status_code == 403, path
    assert b"This workspace is private" in c.get(HOME).data


def test_only_soteriskin_and_position2_are_let_in_and_it_is_not_open_to_all():
    assert _client("a.b@soteriskin.com").get(HOME).status_code == 200
    assert _client("team@position2.com").get(HOME).status_code == 200
    assert _client("a.b@soteriskin.com.evil.com").get(HOME).status_code == 403
    assert _client("a.b@notsoteriskin.com").get(HOME).status_code == 403
    assert not appmod.CLIENTS["soteriskin"].get("open_to_all")
    assert appmod.CLIENTS["soteriskin"]["domains"] == ["soteriskin.com"]


def test_the_portal_lists_both_agents_as_live_dashboards_and_they_stay_off_the_public_catalog():
    html = _client("a@soteriskin.com").get(HOME).data.decode()
    assert "Creative Analysis" in html and "Ad Previews" in html and html.count("Open dashboard") == 2
    assert "creative-analysis" not in appmod.APP_AGENTS_BY_SLUG or appmod.APP_AGENTS_BY_SLUG["creative-analysis"] is None
    assert "ad-previews" not in appmod.APP_AGENTS_BY_SLUG


def test_the_agent_pages_open_the_dashboards_in_the_portal_frame():
    c = _client("a@soteriskin.com")
    use = c.get(HOME + "/agents/creative-analysis/use").data.decode()
    assert 'src="%s"' % CA_DASH in use
    assert 'src="%s"' % (AP + "/dashboard") in c.get(AP + "/use").data.decode()


def test_creative_analysis_page_is_the_client_version_with_only_soteris_accounts():
    html = _client("a@soteriskin.com").get(CA_DASH).data.decode()
    assert "CA_CLIENT" in html and META in html and GOOGLE in html
    assert 'id="acctPick"' in html and "Internal use only" not in html and "userMenu" not in html
    assert HOME + "/agents/creative-analysis/dashboard/data" in html


def test_creative_analysis_reads_only_the_clients_own_accounts(monkeypatch):
    seen = []
    monkeypatch.setattr(ca, "report_or_loading", lambda account, **kw: seen.append((account, kw)) or {"account": {"id": account}})
    c = _client("a@soteriskin.com")
    assert c.get(CA_DATA + "?account=" + META).status_code == 200
    assert c.get(CA_DATA + "?account=" + GOOGLE + "&refresh=1").status_code == 200
    assert seen == [(META, {}), (GOOGLE, {"force": True})]
    for other in ("act_999", "1234567890", "", "mcc-1"):
        r = c.get(CA_DATA + "?account=" + other)
        assert r.status_code == 403, other
    assert len(seen) == 2                                              # nothing else was read


def test_creative_analysis_keeps_the_loading_answer(monkeypatch):
    monkeypatch.setattr(ca, "report_or_loading", lambda account, **kw: {"loading": True, "started": "x"})
    assert _client("a@soteriskin.com").get(CA_DATA + "?account=" + META).status_code == 202


class _Up:
    def __init__(self, status=200, body=b"<html>ads</html>", headers=None):
        import io
        self.status_code, self.headers = status, headers or {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(body))}
        self.raw = type("R", (), {"stream": lambda s, n, decode_content=False: iter([body])})()

    def close(self):
        pass


def test_ad_previews_pass_through_the_railway_dashboard_and_add_its_password(monkeypatch):
    calls = []

    def fake(method, url, **kw):
        calls.append((method, url, kw))
        return _Up()
    monkeypatch.setattr(appmod.requests, "request", fake)
    monkeypatch.setenv("SOTERI_ADS_DASH_PASSWORD", "s3cret")
    c = _client("a@soteriskin.com")
    r = c.get(AP_DASH)
    assert r.status_code == 200 and b"ads" in r.data and r.headers["Content-Type"].startswith("text/html")
    method, url, kw = calls[0]
    assert method == "GET" and url == "https://adsdashboard.up.railway.app/soteri/"
    assert kw["headers"]["Authorization"].startswith("Basic ") and b"s3cret" not in r.data     # added server side, never sent to the page
    assert c.get(AP + "/dashboard", follow_redirects=False).status_code in (200, 301, 302, 308)
    assert c.get(AP_DASH + "assets/abc.jpg").status_code == 200
    assert calls[-1][1] == "https://adsdashboard.up.railway.app/soteri/assets/abc.jpg"


def test_ad_previews_comments_can_be_posted_through_the_portal(monkeypatch):
    calls = []
    monkeypatch.setattr(appmod.requests, "request", lambda method, url, **kw: calls.append((method, url, kw)) or _Up(body=b"{}", headers={"Content-Type": "application/json"}))
    r = _client("a@soteriskin.com").post(AP_DASH + "api/comments", data=b'{"ad":"1"}', content_type="application/json")
    assert r.status_code == 200 and calls[0][0] == "POST" and calls[0][1].endswith("/soteri/api/comments") and calls[0][2]["data"] == b'{"ad":"1"}'


def test_ad_previews_admin_and_unknown_paths_stay_closed(monkeypatch):
    monkeypatch.setattr(appmod.requests, "request", lambda *a, **k: pytest.fail("must not reach the dashboard"))
    c = _client("a@soteriskin.com")
    for sub in ("api/comments/new", "api/comments/delete", "healthz", "../x", "api/other", "assets/a/b.jpg"):
        assert c.get(AP_DASH + sub).status_code == 404, sub
    # a different agent's dashboard is never a pass-through
    assert c.get(HOME + "/agents/creative-analysis/dashboard/index.html").status_code == 404


def test_ad_previews_say_so_when_the_dashboard_is_down_or_locked(monkeypatch):
    c = _client("a@soteriskin.com")

    def boom(*a, **k):
        raise appmod.requests.ConnectionError("x")
    monkeypatch.setattr(appmod.requests, "request", boom)
    assert c.get(AP_DASH).status_code == 502
    monkeypatch.setattr(appmod.requests, "request", lambda *a, **k: _Up(status=401))
    r = c.get(AP_DASH)
    assert r.status_code == 502 and b"password" in r.data


def test_the_internal_creative_analysis_page_is_unchanged_and_staff_only(monkeypatch):
    assert _client("a@soteriskin.com").get("/p2/paid-marketing/creative-analysis", follow_redirects=False).status_code in (302, 401, 403)
    html = _client("team@position2.com").get("/p2/paid-marketing/creative-analysis").data.decode()
    assert "Internal use only" in html and "CA_CLIENT" not in html and "Paid Marketing · Creative" in html

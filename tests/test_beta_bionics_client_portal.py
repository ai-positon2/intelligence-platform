"""/betabionics -- Beta Bionics' own client portal: Ad Previews (Google and Meta) only.

Modeled on /soteriskin. Pinned here: @betabionics.com, @external.betabionics.com and @position2.com get in, nobody else,
and the Railway ad preview dashboard is passed through the portal with its password added server side.
"""
import os
import sys

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402

HOME = "/betabionics"
AP = HOME + "/agents/ad-previews"
AP_DASH = AP + "/dashboard/"


def _client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T", "given_name": "T"}
    return c


class _Up:
    def __init__(self, status=200, body=b"<html>ads</html>", headers=None):
        self.status_code, self.headers = status, headers or {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(body))}
        self.raw = type("R", (), {"stream": lambda s, n, decode_content=False: iter([body])})()

    def close(self):
        pass


def test_signed_out_is_bounced_to_login():
    assert _client().get(HOME, follow_redirects=False).status_code in (302, 401, 403)


def test_position2_and_both_beta_bionics_domains_get_in_nobody_else():
    for ok in ("a.b@betabionics.com", "a.b@external.betabionics.com", "team@position2.com"):
        assert _client(ok).get(HOME).status_code == 200, ok
    for no in ("x@gmail.com", "a@betabionics.com.evil.com", "a@notbetabionics.com", "a@other.betabionics.com", "a@evil-external.betabionics.com"):
        assert _client(no).get(HOME).status_code == 403, no
    assert not appmod.CLIENTS["betabionics"].get("open_to_all")


def test_the_portal_lists_only_ad_previews_and_it_opens_in_the_portal_frame():
    c = _client("a@external.betabionics.com")
    html = c.get(HOME).data.decode()
    assert "Ad Previews" in html and html.count("Open dashboard") == 1 and "Creative Analysis" not in html
    assert 'src="%s"' % (AP + "/dashboard") in c.get(AP + "/use").data.decode()


def test_an_outsider_is_denied_the_dashboard_and_its_data():
    c = _client("someone@gmail.com")
    for path in (AP + "/use", AP_DASH, AP_DASH + "api/summary"):
        assert c.get(path).status_code == 403, path


def test_ad_previews_pass_through_the_railway_dashboard_and_add_its_password(monkeypatch):
    calls = []
    monkeypatch.setattr(appmod.requests, "request", lambda method, url, **kw: calls.append((method, url, kw)) or _Up())
    monkeypatch.setenv("BETABIONICS_ADS_DASH_PASSWORD", "s3cret")
    r = _client("a@betabionics.com").get(AP_DASH)
    assert r.status_code == 200 and b"s3cret" not in r.data
    assert calls[0][1] == "https://adsdashboard.up.railway.app/betabionics/" and calls[0][2]["headers"]["Authorization"].startswith("Basic ")


def test_ad_previews_admin_paths_stay_closed(monkeypatch):
    monkeypatch.setattr(appmod.requests, "request", lambda *a, **k: pytest.fail("must not reach the dashboard"))
    c = _client("a@betabionics.com")
    for sub in ("api/comments/new", "api/comments/delete", "healthz", "../x"):
        assert c.get(AP_DASH + sub).status_code == 404, sub

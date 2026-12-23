"""Every Ad Dashboard client has a signed-in portal page at /<name>/ that passes its ad previews through."""
import os

os.environ.setdefault("GOOGLE_CLIENT_ID", "x")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "x")
os.environ.setdefault("FLASK_SECRET_KEY", "x")
os.environ.setdefault("SECRET_KEY", "x")

import pytest

import app as appmod

PORTALS = {"tealium": "/tealium/", "oia": "/oia/", "burnoutbrands": "/burnout/", "42northdental": "/42north/"}


def _client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as s:
            s["user"] = {"email": email, "name": "T"}
    return c


@pytest.mark.parametrize("slug,tail", sorted(PORTALS.items()))
def test_each_portal_passes_ad_previews_through_the_right_dashboard(slug, tail):
    cl = appmod.CLIENTS[slug]
    assert "ad-previews" in cl["agents"]
    assert cl["ad_preview_url"] == "https://adsdashboard.up.railway.app" + tail
    assert cl["ad_preview_password_env"].endswith("_ADS_DASH_PASSWORD")


@pytest.mark.parametrize("slug", sorted(PORTALS))
def test_signed_out_people_are_sent_to_sign_in_and_outsiders_are_refused(slug):
    assert _client().get("/%s/agents/ad-previews/dashboard/" % slug).status_code in (301, 302)
    assert appmod._client_allowed(appmod.CLIENTS[slug], "someone@position2.com")
    assert not appmod._client_allowed(appmod.CLIENTS[slug], "someone@gmail.com")


def test_new_portals_are_position2_only_until_a_domain_is_added():
    for slug in ("tealium", "oia", "burnoutbrands"):
        cl = appmod.CLIENTS[slug]
        assert cl["domains"] == [] and not cl.get("emails") and not cl.get("open_to_all")
        assert not appmod._client_allowed(cl, "a@" + slug + ".com")


def test_42_north_keeps_slot_checker_and_gains_ad_previews():
    assert appmod.CLIENTS["42northdental"]["agents"] == ["slot-checker", "ad-previews"]


def test_the_excel_download_passes_through_but_other_files_do_not():
    ok = appmod._AD_PREVIEW_PATHS.match
    assert ok("ads.xlsx") and ok("index.html") and ok("assets/logo.png")
    assert not ok("main.py") and not ok("../ads.xlsx") and not ok("other.xlsx") and not ok("api/comments/new")

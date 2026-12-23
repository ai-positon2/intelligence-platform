"""Every Ad Dashboard client has a signed-in portal page at /<name>/ that passes its ad previews through."""
import os
import re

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


def _portal_bar(slug, agent, **over):
    from flask import render_template
    client = appmod.CLIENTS[slug]
    ctx = dict(client=client, agent=appmod._client_agent_view(agent, client), embed_url="", serp_origin="https://x.test",
               user={"name": "Tess Tester", "given_name": "Tess", "email": "t@example.com"}, is_dashboard=True,
               dashboard_url="/d", runs_used=3, run_cap=10, limit_reached=False)
    with appmod.app.test_request_context("/%s/agents/%s/use" % (slug, agent)):
        html = render_template("client_embed.html", **dict(ctx, **over))
    return html[html.index('<div class="p2bar">'):html.index("<script>")]


@pytest.mark.parametrize("slug", sorted(PORTALS))
def test_the_top_bar_matches_the_internal_one_without_internal_links(slug):
    bar = _portal_bar(slug, "ad-previews")
    for part in ("/static/logo-lockup.svg", appmod.CLIENTS[slug]["name"], "Ad Previews", "Tess", 'href="/%s"' % slug, 'href="/logout"'):
        assert part in bar, part
    assert "/p2" not in bar  # clients open this page


def test_agents_with_a_run_limit_still_show_the_count():
    bar = _portal_bar("tealium", "ad-previews", is_dashboard=False)
    assert 'id="eRunsBadge">3 / 10 used' in bar
    assert "Run limit reached" in _portal_bar("tealium", "ad-previews", is_dashboard=False, limit_reached=True)


def _signed_in():
    c = appmod.app.test_client()
    with c.session_transaction() as s:
        s["google_user"] = {"email": "a@position2.com", "name": "T"}
    return c


def _use_page(slug, agent):
    return _signed_in().get("/%s/agents/%s/use" % (slug, agent)).data.decode()


@pytest.mark.parametrize("slug,agent", [("tealium", "ad-previews"), ("mchale", "performance"), ("42northdental", "slot-checker")])
def test_the_menu_has_the_light_and_dark_switch(slug, agent):
    html = _use_page(slug, agent)
    assert "P2toggleTheme(event)" in html and "/static/js/theme.js" in html
    # only the ad previews follow the computer until somebody chooses; the others start dark, as before
    assert ("P2_THEME_DEFAULT" in html) == (agent == "ad-previews")


def test_a_dashboard_with_a_dark_look_only_gets_no_switch():
    html = _use_page("northstaranesthesia", "signal-tracker")
    assert '<div class="p2bar">' in html and "P2toggleTheme" not in html and "theme.js" not in html


@pytest.mark.parametrize("slug,agent", [("mchale", "performance"), ("42northdental", "slot-checker")])
def test_the_framed_dashboard_follows_the_same_choice(slug, agent):
    html = _signed_in().get("/%s/agents/%s/dashboard" % (slug, agent)).data.decode()
    assert "/static/js/theme.js?v=2" in html
    js = open(os.path.join(os.path.dirname(appmod.__file__), "static", "js", "theme.js"), encoding="utf-8").read()
    assert "addEventListener('storage'" in js  # how the frame hears of a switch made outside it


@pytest.mark.parametrize("path", ["/tealium", "/tealium/agents/ad-previews", "/northstaranesthesia", "/northstaranesthesia/agents/keyword-finder"])
def test_the_welcome_and_about_pages_have_the_switch(path):
    html = _signed_in().get(path).data.decode()
    assert 'class="appshell"' in html
    assert "P2toggleTheme(event)" in html and 'id="p2ThemeLabel"' in html and "/static/js/theme.js" in html
    assert "/p2/" not in html and 'href="/p2' not in html


def test_our_own_pages_in_the_frame_view_have_the_switch_and_a_dark_only_tool_does_not():
    tool = _portal_bar("northstaranesthesia", "keyword-finder", embed_url="https://tool.example/x", themed=False)
    setup = _portal_bar("northstaranesthesia", "keyword-finder", embed_url="", themed=True)
    assert "P2toggleTheme" not in tool and "P2toggleTheme" in setup


def test_the_tool_page_is_dark_and_its_limit_page_follows_the_choice(monkeypatch):
    monkeypatch.setattr(appmod, "_app_embed_url", lambda a: "https://tool.example/x")
    path = "/northstaranesthesia/agents/keyword-finder/use"
    monkeypatch.setattr(appmod, "_agent_run_counts", lambda e: {})
    assert "P2toggleTheme" not in _signed_in().get(path).data.decode()
    monkeypatch.setattr(appmod, "_agent_run_counts", lambda e: {"keyword-finder": 10 ** 6})
    limit = _signed_in().get(path).data.decode()
    assert "Run limit reached" in limit and "P2toggleTheme" in limit


def test_every_portal_page_loads_the_same_styles():
    root = os.path.join(os.path.dirname(appmod.__file__), "templates")
    seen = {re.search(r"client-portal\.css\?v=(\d+)", open(os.path.join(root, f), encoding="utf-8").read()).group(1)
            for f in ("client_base.html", "client_embed.html", "client_denied.html")}
    assert len(seen) == 1

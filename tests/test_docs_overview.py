"""/p2/docs is a plain-English guide for every Position2 employee, written by hand in tracker/docs_overview.py.

Two jobs for these tests. First, the guide cannot drift: every agent card on the hub pages must have a line here, and every line
must point at something that exists. Second, it must stay plain: no code, file names, setting names or jargon, and no dashes
used as punctuation, because the point of the page is that anyone can read it."""
import os
import re
import subprocess
import sys

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from markupsafe import escape  # noqa: E402

import app as appmod  # noqa: E402
from tracker import docs_overview as O  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN = sorted(appmod.ADMIN_EMAILS)[0]
STAFF = "not-an-admin@position2.com"


def client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as s:
            s["google_user"] = {"email": email, "name": "T"}
    return c


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def hrefs():
    return {it["href"] for _, _, it in O.all_items()}


def card_hrefs(template, prefix):
    s = re.sub(r"<!--.*?-->", "", read("templates", template), flags=re.S)
    return {m.group(1) for m in re.finditer(r'<a href="(%s[^"]*)" class="[^"]*dash-card' % re.escape(prefix), s)}


# ── it cannot drift from the hub pages ─────────────────────────────────────

def test_every_paid_agent_on_the_hub_has_a_line_in_the_guide():
    cards = card_hrefs("paid_marketing.html", "/p2/paid-marketing/")
    assert len(cards) > 30
    missing = sorted(cards - hrefs())
    assert not missing, "add a plain-English line in tracker/docs_overview.py for: %s" % missing


def test_every_strategic_agent_on_the_hub_has_a_line_in_the_guide():
    cards = card_hrefs("b2b_agents.html", "/p2/")
    assert len(cards) >= 11
    missing = sorted(cards - hrefs())
    assert not missing, "add a plain-English line in tracker/docs_overview.py for: %s" % missing


def test_every_seo_tool_has_a_line_in_the_guide():
    slugs = {t["slug"] for t in appmod._SEO_TOOLS_FALLBACK} | {appmod._GSC_TOOL["slug"], appmod._GA4_TOOL["slug"]}
    have = {h.rsplit("/", 1)[1] for h in hrefs() if h.startswith("/p2/seo-aeo/")}
    assert slugs == have, (sorted(slugs - have), sorted(have - slugs))


def test_every_line_points_at_a_page_that_exists_and_none_is_listed_twice():
    adapter = appmod.app.url_map.bind("localhost")
    seen = set()
    for area, _, it in O.all_items():
        assert it["href"] not in seen, it["href"]
        seen.add(it["href"])
        adapter.match(it["href"])                                  # raises NotFound for a dead link
    for it in O.ASSISTANTS:
        adapter.match(it["href"])
    for a in O.AREAS:
        adapter.match(a["href"])


def test_the_portals_come_from_the_live_registry():
    cards = O.portals(appmod.CLIENTS, appmod.APP_AGENTS)
    assert [c["href"] for c in cards] == ["/" + s for s in appmod.CLIENTS]
    assert all(c["features"] and c["who"] for c in cards)
    adapter = appmod.app.url_map.bind("localhost")
    for c in cards:
        adapter.match(c["href"])
    synthetic = {"acme": {"name": "Acme", "agents": ["ad-previews", "mystery-tool"], "domains": []},
                 "open": {"name": "Open", "agents": [], "open_to_all": True},
                 "theirs": {"name": "Theirs", "agents": [], "domains": ["theirs.com"]}}
    out = {c["name"]: c for c in O.portals(synthetic)}
    assert out["Acme"]["who"] == "Position2 team only for now" and out["Acme"]["features"] == ["Ad previews", "Mystery tool"]
    assert out["Open"]["who"] == "Open to anyone who signs in" and out["Theirs"]["who"] == "Open to the client's team"


# ── it stays plain ─────────────────────────────────────────────────────────

def all_copy():
    out = []
    for a in O.AREAS:
        out += [a["name"], a["tag"], a["who"], a["intro"]]
        for g in a["groups"]:
            out.append(g["title"])
            for it in g["items"]:
                out += [it["name"], it["line"]]
    for s in O.STEPS:
        out += [s["t"], s["d"]]
    for g in O.GOOD_TO_KNOW:
        out += [g["t"], g["d"]]
    for it in O.ASSISTANTS:
        out += [it["name"], it["line"]]
    out += list(O.PORTAL_FEATURE_NAMES.values())
    return out


def infra_copy():
    out = []
    for lst in (O.DOORS, O.SIGN_IN, O.BUILT, O.SMART, O.PORTAL_HOW, O.NEXT):
        for it in lst:
            out += [v for v in it.values()]
    for g in O.SERVICES:
        out += [g["t"]] + list(g["items"])
    for u in O.UPDATES:
        out += [u["when"], u["d"]]
    return out


# the tour names the real products (Railway, GitHub, PostgreSQL) but never code, files, settings or secrets
INFRA_JARGON = ["api", "endpoint", "env var", "environment variable", "oauth", "token", "cron", "sql", "gaql", "json", "regex",
                "webhook", "iframe", "sso", "admin roster", "gradient", "kubernetes", "dsn"]


def test_the_website_and_build_sections_stay_readable():
    texts = infra_copy()
    assert len(texts) > 60
    for t in texts:
        assert isinstance(t, str) and t.strip(), t
        assert not re.search(r"[`{}<>_]|\.py\b|\.js\b|\.html\b|\.db\b|/api/|/p2/|https?://", t), t
        assert not re.search(r"\b[A-Z]{3,}_[A-Z_]{3,}\b", t), t
        assert "—" not in t and "–" not in t and " - " not in t, t
        low = " " + re.sub(r"[^a-z ]", " ", t.lower()) + " "
        for w in INFRA_JARGON:
            assert " %s " % w not in low and " %ss " % w not in low, (w, t)
    for lst in (O.SIGN_IN, O.BUILT, O.SMART, O.PORTAL_HOW, O.NEXT):
        for it in lst:
            assert 3 <= len(it["t"]) <= 60 and it["d"].endswith("."), it["t"]
            assert 40 <= len(it["d"]) <= 330, (it["t"], len(it["d"]))
    for u in O.UPDATES:
        assert u["d"].endswith(".") and 30 <= len(u["d"]) <= 260, u["when"]
    assert len(O.DOORS) == 4


def test_the_new_sections_are_on_the_page_for_every_employee():
    for who in (ADMIN, STAFF):
        h = client(who).get("/p2/docs").get_data(as_text=True)
        for sid in ("site", "built", "behind", "portals", "good", "next"):
            assert 'id="%s"' % sid in h and 'href="#%s"' % sid in h, sid
        for lst in (O.DOORS, O.SIGN_IN, O.BUILT, O.SMART, O.PORTAL_HOW, O.NEXT):
            for it in lst:
                for v in it.values():
                    assert str(escape(v)) in h, v
        for g in O.SERVICES:
            for i in g["items"]:
                assert str(escape(i)) in h, i
        for u in O.UPDATES:
            assert str(escape(u["d"])) in h
        assert h.count("<details>") == len(O.SMART)


def test_the_page_matches_what_the_platform_really_does():
    """The tour states facts that live in code. If one changes, this fails and the sentence must be re-checked."""
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    assert "def position2_required" in src and "def admin_required" in src
    assert "ADMIN_EMAILS" in src
    assert any(c.get("open_to_all") for c in appmod.CLIENTS.values())       # the "open to anyone who signs in" portal
    assert all(c.get("agents") is not None for c in appmod.CLIENTS.values())
    for step in O.BUILT + O.SIGN_IN:
        assert step["t"] and step["d"]
    assert "Railway" in " ".join(b["d"] for b in O.BUILT)


JARGON = ["api", "endpoint", "env var", "environment variable", "postgres", "database", "flask", "railway", "oauth", "token", "cron",
          "sql", "gaql", "json", "csv", "regex", "deploy", "repo", "commit", "github", "webhook", "backend", "frontend",
          "llm", "prompt", "script", "iframe", "sso", "admin roster"]


def test_the_copy_has_no_code_no_file_names_and_no_jargon():
    for t in all_copy():
        assert not re.search(r"[`{}<>_]|\.py\b|\.js\b|\.html\b|/api/|https?://", t), t
        assert not re.search(r"\b[A-Z]{3,}_[A-Z_]{3,}\b", t), t
        low = " " + re.sub(r"[^a-z ]", " ", t.lower()) + " "
        for w in JARGON:
            if w == "csv":
                continue                                           # "Excel or CSV" is how the reports are named on the page
            assert " %s " % w not in low and " %ss " % w not in low, (w, t)


def test_the_copy_is_short_and_uses_no_dashes_as_punctuation():
    for t in all_copy():
        assert "—" not in t and "–" not in t and " - " not in t, t
    for a in O.AREAS:
        for g in a["groups"]:
            for it in g["items"]:
                assert 25 <= len(it["line"]) <= 140, (it["name"], len(it["line"]))
                assert it["line"].endswith("."), it["name"]
                assert 3 <= len(it["name"]) <= 40, it["name"]
    page = read("templates", "docs.html")
    assert "—" not in page and "–" not in page


def test_the_guide_never_promises_what_the_data_does_not_say():
    n = O.counts(appmod.CLIENTS)
    assert n["total"] == sum(1 for _ in O.all_items()) == n["strategic"] + n["paid"] + n["seo"]
    assert n["portals"] == len(appmod.CLIENTS)
    assert not any("never shows or keeps" in it["line"] for _, _, it in O.all_items() if it["name"] != "Call Transcript Analyzer")
    assert any(it["name"] == "Call Transcript Analyzer" and "never shows or keeps what was said" in it["line"] for _, _, it in O.all_items())


# ── the page ───────────────────────────────────────────────────────────────

def test_every_employee_sees_the_guide_and_outsiders_do_not():
    for who in (ADMIN, STAFF):
        r = client(who).get("/p2/docs")
        assert r.status_code == 200, who
        h = r.get_data(as_text=True)
        assert "Intelligence, explained simply" in h and 'id="find"' in h
        assert "no-store" in r.headers["Cache-Control"] and 'content="noindex' in h
        for a in O.AREAS:
            assert a["name"] in h and 'id="%s"' % a["id"] in h
            for g in a["groups"]:
                for it in g["items"]:
                    assert 'href="%s"' % it["href"] in h and str(escape(it["line"])) in h, it["name"]
        for c in O.portals(appmod.CLIENTS):
            assert 'href="%s"' % c["href"] in h
    assert client("someone@example.com").get("/p2/docs").status_code in (302, 303)
    assert client().get("/p2/docs").status_code in (302, 303)


def test_the_guide_shows_the_real_counts_and_only_admins_get_the_technical_link():
    n = O.counts(appmod.CLIENTS)
    admin_page = client(ADMIN).get("/p2/docs").get_data(as_text=True)
    staff_page = client(STAFF).get("/p2/docs").get_data(as_text=True)
    assert "<b>%d</b> agents and tools" % n["total"] in admin_page and "<b>%d</b> client portals" % n["portals"] in admin_page
    assert "/p2/docs/technical" in admin_page and "/p2/docs/technical" not in staff_page
    for page in (admin_page, staff_page):
        assert "CONTEXT_FOR_NEW_CHAT" not in page and "ADMIN_EMAILS" not in page and "Krishna" not in page


def test_the_menu_links_the_guide_for_every_employee():
    def menu(is_admin):
        with appmod.app.test_request_context("/"):
            return appmod.render_template("_admin_menu.html", is_admin=is_admin)
    assert 'href="/p2/docs"' in menu(True) and 'href="/p2/docs"' in menu(False) and "Platform Docs" in menu(False)


def test_the_script_parses_and_every_element_it_uses_exists():
    js = os.path.join(ROOT, "static", "js", "docs_guide.js")
    r = subprocess.run(["node", "--check", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    page = read("templates", "docs.html")
    for el in sorted(set(re.findall(r'getElementById\("([A-Za-z]+)"\)', read("static", "js", "docs_guide.js")))):
        assert 'id="%s"' % el in page, el
    for sel in ("data-group", "data-area", "gd-agent", "data-q"):
        assert sel in page, sel
    css = read("static", "css", "docs_guide.css")
    assert "gradient(" not in css and "—" not in css
    assert "docs_guide.css" in page and "docs_guide.js" in page

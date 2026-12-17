"""/p2/docs draws the newest docs/CONTEXT_FOR_NEW_CHAT_V<n>.md in full.

The point of the page is that nothing in the file goes missing, so the main test compares the words of the file with the words
of the page. The rest: the newest version is the one served, raw HTML in the file can never run, the page is admins only, and the
script that adds search and the contents rail parses."""
import html as htmllib
import os
import re
import subprocess
import sys
from collections import Counter

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402
from tracker import docs_page as D  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN = sorted(appmod.ADMIN_EMAILS)[0]
STAFF = "not-an-admin@position2.com"


def client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as s:
            s["google_user"] = {"email": email, "name": "T"}
    return c


def words(text):
    return Counter(re.findall(r"[A-Za-z0-9]+", text))


def page_text(h):
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", h))


def source():
    path, _ = D.find_doc()
    with open(path, encoding="utf-8") as f:
        return f.read()


# ── nothing in the file goes missing ───────────────────────────────────────

def test_every_word_of_the_file_is_on_the_page():
    src = source()
    doc = D.render(src)
    title_words = words(doc["title"])
    body = re.sub(r"\]\([^)]*\)", "]", src)                    # a link's address is not text on the page
    body = re.sub(r"(?m)^(\s*)\d+\. ", r"\1", body)              # nor is the number of a numbered list item
    body = re.sub(r"(?m)^```\w+", "```", body)                     # nor is the language name after a code fence's backticks
    want = words(body) - title_words                           # the file's first heading is the page title, drawn by the template
    got = words(page_text(doc["html"]))
    missing = {w: n - got[w] for w, n in want.items() if got[w] < n}
    assert not missing, "words in the file that the page does not show: %s" % dict(list(missing.items())[:15])
    assert re.search(r"[A-Za-z]", doc["title"]) and doc["title"] in src.splitlines()[0]


def test_every_heading_table_row_and_code_block_is_drawn():
    src = source()
    doc = D.render(src)
    h = doc["html"]
    lines, fenced = src.splitlines(), False
    heads = {1: 0, 2: 0, 3: 0}
    rows = 0
    for ln in lines:
        if ln.startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        m = re.match(r"^(#{1,3}) ", ln)
        if m:
            heads[len(m.group(1))] += 1
        if ln.startswith("|") and not re.match(r"^\|[\s:|-]+\|?\s*$", ln):
            rows += 1
    assert heads[1] == 1                                       # the title only; it is drawn by the page, not in the body
    assert h.count("<h2") == heads[2] and h.count("<h3") == heads[3]
    assert h.count("<tr") == rows
    assert h.count("<pre") == len(re.findall(r"^```", src, re.M)) // 2
    assert h.count("<hr") == len(re.findall(r"^---\s*$", src, re.M))
    ids = re.findall(r'<h[234] id="([^"]+)"', h)
    assert len(ids) == len(set(ids))                           # every link target is unique
    assert sum(1 + len(s["children"]) for s in doc["toc"]) == heads[2] + heads[3]
    for s in doc["toc"]:
        assert 'id="%s"' % s["id"] in h and s["short"]
        for c in s["children"]:
            assert 'id="%s"' % c["id"] in h


# ── which file, and how it is drawn ────────────────────────────────────────

def test_the_newest_version_is_the_one_served(tmp_path):
    for n in (9, 32, 100):
        (tmp_path / ("CONTEXT_FOR_NEW_CHAT_V%d.md" % n)).write_text("# T v%d\n\nbody %d\n" % (n, n), encoding="utf-8")
    (tmp_path / "CONTEXT_FOR_NEW_CHAT_V999.txt").write_text("not it")
    (tmp_path / "other.md").write_text("not it")
    path, version = D.find_doc(str(tmp_path))
    assert version == 100 and path.endswith("V100.md")
    doc = D.load(str(tmp_path))
    assert doc["version"] == 100 and "body 100" in doc["html"] and doc["title"] == "T v100"
    assert D.find_doc(str(tmp_path / "missing")) is None and D.load(str(tmp_path / "missing")) is None


def test_the_cache_follows_the_file(tmp_path):
    f = tmp_path / "CONTEXT_FOR_NEW_CHAT_V1.md"
    f.write_text("# A\n\n## One\n\nfirst\n", encoding="utf-8")
    assert "first" in D.load(str(tmp_path))["html"]
    f.write_text("# A\n\n## One\n\nsecond text here\n", encoding="utf-8")
    assert "second text here" in D.load(str(tmp_path))["html"]


def test_raw_html_in_the_file_is_shown_as_text_and_never_runs():
    out = D.render("# T\n\n## S\n\n<script>alert(1)</script> <img src=x onerror=alert(2)> <b>x</b>\n\n[bad](javascript:alert(3)) [ok](https://example.com/a)\n")["html"]
    assert "<script" not in out and "<img" not in out and "<b>" not in out
    assert "&lt;script&gt;" in out and 'href="javascript' not in out
    assert 'href="https://example.com/a"' in out and 'rel="noopener noreferrer"' in out and 'target="_blank"' in out


def test_duplicate_headings_get_their_own_ids_and_tables_scroll_inside_the_page():
    out = D.render("# T\n\n## Same\n\n## Same\n\n### Same\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
    assert re.findall(r'<h[23] id="([^"]+)"', out["html"]) == ["same", "same-2", "same-3"]
    assert '<div class="tbl-wrap"' in out["html"] and len(re.findall(r"</table>\s*</div>", out["html"])) == 1
    assert D.short_label("WHAT IT IS (the long aside that the list leaves out)") == "WHAT IT IS"
    assert len(D.short_label("x" * 30 + " " + "y" * 60)) <= 70


# ── the routes ─────────────────────────────────────────────────────────────

def test_every_position2_employee_gets_the_whole_document_and_outsiders_do_not():
    doc = D.load()
    r = client(ADMIN).get("/p2/docs")
    assert r.status_code == 200
    h = r.get_data(as_text=True)
    assert doc["title"] in h and 'id="doc"' in h and "Copy as Markdown" in h and "/p2/docs/raw" in h
    for s in doc["toc"]:
        assert 'href="#%s"' % s["id"] in h
    assert "no-store" in r.headers["Cache-Control"] and "noindex" in r.headers["X-Robots-Tag"] and 'content="noindex' in h
    assert client(STAFF).get("/p2/docs").status_code == 200            # any Position2 employee, admin or not
    assert 'id="doc"' in client(STAFF).get("/p2/docs").get_data(as_text=True)
    assert client("someone@example.com").get("/p2/docs").status_code in (302, 303)
    assert client().get("/p2/docs").status_code in (302, 303)                     # signed out: sent to sign in, nothing drawn


def test_the_raw_file_is_served_to_staff_only_and_is_the_file_exactly():
    r = client(ADMIN).get("/p2/docs/raw")
    assert r.status_code == 200 and r.headers["Content-Type"].startswith("text/plain") and "utf-8" in r.headers["Content-Type"]
    assert r.get_data(as_text=True) == source()
    assert client(STAFF).get("/p2/docs/raw").get_data(as_text=True) == source()
    assert client("someone@example.com").get("/p2/docs/raw").status_code in (302, 303)
    assert client().get("/p2/docs/raw").status_code in (302, 303)


def test_the_menu_links_the_docs_for_every_employee():
    def menu(is_admin):
        with appmod.app.test_request_context("/"):
            return appmod.render_template("_admin_menu.html", is_admin=is_admin)
    assert 'href="/p2/docs"' in menu(True) and "Platform Docs" in menu(True)
    assert 'href="/p2/docs"' in menu(False) and "Platform Docs" in menu(False)


# ── the script and the stylesheet ──────────────────────────────────────────

def test_the_page_script_parses_and_the_page_loads_what_it_needs():
    js = os.path.join(ROOT, "static", "js", "docs.js")
    r = subprocess.run(["node", "--check", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    page = open(os.path.join(ROOT, "templates", "docs.html"), encoding="utf-8").read()
    for el in sorted(set(re.findall(r'getElementById\("([A-Za-z]+)"\)', open(js, encoding="utf-8").read()))):
        assert 'id="%s"' % el in page, el
    assert "js/docs.js" in page and "css/docs.css" in page and "—" not in page and "—" not in open(js, encoding="utf-8").read()
    css = open(os.path.join(ROOT, "static", "css", "docs.css"), encoding="utf-8").read()
    assert "—" not in css and 'html[data-theme="light"]' in css
    # overflow hidden on html or body makes the page a scroll container, which silently breaks the sticky topbar and contents rail
    for sel in ("html{", "body.dx-page{"):
        block = css.split(sel, 1)[1].split("}", 1)[0]
        assert "overflow-x:hidden" not in block.replace(" ", ""), sel


def test_the_markdown_library_is_a_declared_requirement():
    reqs = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read().lower()
    assert "markdown-it-py" in reqs

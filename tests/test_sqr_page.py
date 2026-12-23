"""Search Query Analysis: the page script checked against its template and the rest of the wiring.

The rules and the arithmetic are in sqr_core.js (tests/test_sqr_core_js.py runs them); the page script only wires controls and draws. It is
syntax-checked, every element it reaches for must exist in the template, the scripts load in the order they depend on, the page needs no
export to start (Google Ads is read), and none of the copy has an em dash in it.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
JS = os.path.join(ROOT, "static", "js")
PAGE, CORE = os.path.join(JS, "sqr_agent.js"), os.path.join(JS, "sqr_core.js")
TEMPLATE = os.path.join(ROOT, "templates", "sqr_agent.html")
FILES = [PAGE, CORE, TEMPLATE, os.path.join(ROOT, "tracker", "paid_sqr_data.py"), os.path.join(ROOT, "tracker", "paid_sqr.py")]


def read(p):
    return open(p, encoding="utf-8").read()


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
@pytest.mark.parametrize("path", [PAGE, CORE])
def test_the_scripts_parse(path):
    r = subprocess.run(["node", "--check", path], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


def test_every_element_the_page_reaches_for_is_in_the_template():
    html, js = read(TEMPLATE), read(PAGE)
    ids = set(re.findall(r'\$id\("([A-Za-z0-9_\-]+)"\)', js)) | set(re.findall(r'getElementById\("([A-Za-z0-9_\-]+)"\)', js))
    ids |= {"file-" + k for k in ("terms", "keywords", "negs")} | {"drop-" + k for k in ("terms", "keywords", "negs")} | {"file-" + k + "-name" for k in ("terms", "keywords", "negs")}
    made_by_the_page = {"sqToast", "pane-negs", "pane-check", "pane-kws", "pane-review", "pane-all", "panes"}
    missing = sorted(i for i in ids if i not in made_by_the_page and 'id="%s"' % i not in html)
    assert missing == []


def test_the_scripts_load_in_the_order_they_depend_on():
    html = read(TEMPLATE)
    order = [html.index(n) for n in ("pm_picker.js", "pm_platform.js", "ps_data.js", "sqr_core.js", "sqr_agent.js")]
    assert order == sorted(order)
    assert "?v=" in html[html.index("sqr_core.js"):html.index("sqr_core.js") + 80]


def test_the_page_reads_google_ads_and_keeps_the_csv_as_a_fallback():
    html, js = read(TEMPLATE), read(PAGE)
    assert 'id="acctPick"' in html and "/sqr/data?account=" in js and "PL.googleOnly(" in js
    assert 'BASE + "/segments/accounts"' in js and '"All of " + g.name' in js          # Google Ads accounts only, and each MCC to read all its accounts at once
    assert 'id="csvFallback"' in html and "Can't read Google Ads?" in html
    assert 'class="req">Required</span>' in html          # the search terms CSV is required only inside the fallback
    assert ".get(\"account\")" in js                        # an old link names a ruleset, a new one a Google Ads account


def test_the_page_never_asks_the_model_anything_but_the_ruleset_account_profile_terms_and_website_words():
    js = read(PAGE)
    assert "JSON.stringify(Object.assign({ ruleset: rulesetId, account: account, terms: batch, profile: profile || undefined, site: site ? site(batch) : undefined }, extra ? extra(batch) : {}))" in js
    assert "return by;" in js and "({ accountId: accountId, context:" in js      # beside them, only the account's id and what each term did
    # per batch, only each term's words the website never uses, a few of them
    assert "Core.siteCheck(ix, t).missing; if (m.length) missing[t] = m.slice(0, 6);" in js


def test_the_website_is_read_beside_the_data_and_the_run_waits_for_it():
    js = read(PAGE)
    assert 'BASE + "/sqr/site?account="' in js and "loadSite(acct, force, seq);" in js
    assert "inp.site = await siteForRun();" in js and "site: inp.site, classify, team," in js
    assert "if (acct.isGroup)" in js                                   # an MCC covers many sites: none is read


def test_the_page_opens_for_staff_and_the_scripts_are_served():
    import app as appmod
    c = appmod.app.test_client()
    with c.session_transaction() as sess:
        sess["google_user"] = {"email": "someone@position2.com", "name": "T"}
    page = c.get("/p2/paid-marketing/search-query-analysis")
    assert page.status_code == 200 and b"sqr_core.js" in page.data and b"sqr_agent.js" in page.data
    assert c.get("/static/js/sqr_core.js").status_code == 200


def test_the_open_account_list_stacks_above_the_panels_under_it():
    # The account list opens inside .ps-cmd. The rules bar below it (.sq-bar) is z-index 5 and later in the page, so an equal z-index
    # painted the bar over the open list. .ps-cmd must be higher on this page, and the CSS the template loads is the one that says so.
    css = read(os.path.join(ROOT, "static", "css", "paid_marketing.css"))
    ps = read(os.path.join(ROOT, "static", "css", "performance_summarizer.css"))
    cmd = re.search(r"\.pm-sqr \.ps-cmd\{[^}]*z-index:(\d+)", css)
    bar = re.search(r"\.sq-bar\{[^}]*z-index:(\d+)", css)
    assert cmd and bar, "the stacking rules are missing"
    assert int(cmd.group(1)) > int(bar.group(1))
    assert re.search(r"\.ps-cmd\{[^}]*z-index:\d+", ps), "the base panel no longer sets a z-index the page override is raising"
    base = read(os.path.join(ROOT, "templates", "_paid_base.html"))
    assert re.search(r"paid_marketing\.css'\) \}\}\?v=(\d+)", base), "the stylesheet is loaded without a version"


def test_there_is_no_em_dash_in_any_of_it():
    for p in FILES:
        assert "—" not in read(p), p


def test_the_rules_list_says_it_is_not_a_list_of_accounts_and_nothing_is_called_partial():
    html, js = read(TEMPLATE), read(PAGE)
    assert "The rules are not a list of accounts" in html and "Automatic</b> works for every Google Ads account" in html
    assert "Partial" not in js and "Model only" not in js and "placeholder" not in js.lower()
    assert 'Automatic</span>' in js and 'Client rulebook</span>' in js


def test_automatic_sends_the_account_profile_and_an_empty_range_offers_a_longer_one():
    js = read(PAGE)
    assert "Core.autoRuleset({ name: inp.account, keywords: inp.keywords })" in js and "const profile = accountProfile(inp);" in js
    assert "0.32 + 0.6 * d / n), profile, siteOf, extraOf);" in js                  # and it is what the batches are sent with
    assert 'id="tryLonger"' in js and 'S.preset = "last90"' in js


def test_every_ruleset_gets_the_profile_and_the_account_name_for_its_brand():
    js = read(PAGE)
    assert "accountName: inp.account" in js and "const profile = accountProfile(inp);" in js


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_keyword_tables_show_what_each_term_spent():
    """Run the page's own drawing code for the Priority keywords tab: Cost sits next to Conv and Cost / conv, and holds each term's spend."""
    js = read(PAGE)

    def grab(name):
        m = re.search(r"^(?:function " + name + r"\b[^\n]*\}$|function " + name + r"\b.*?^\}|const " + name + r" = [^\n]*;$)", js, re.S | re.M)
        assert m, name + " not found in the page script"
        return m.group(0)

    src = "\n".join(grab(n) for n in ("esc", "money", "num", "convRate", "none", "hint", "tbl", "planHtml", "paneKws"))
    harness = (
        "const Plan = require(" + json.dumps(os.path.join(JS, "sqr_plan.js")) + "); const S = { currency: 'USD' }; const fmtConv = v => String(v); const PRIORITY_N = 1; const Core = {};\n" + src + "\n"
        "const k = { term: 'beta bionic ilet pump', assetType: 'Keyword', matchType: 'Exact Match', whereToAdd: 'Brand / Branded', conversions: 5, cost: 73.7, cpa: 14.74, ctr: 0.336, clicks: 43, tier: 1 };\n"
        "const k2 = { term: 'ilet pump cost', assetType: 'Keyword', matchType: 'Exact Match', whereToAdd: 'X / Y', conversions: 2, cost: 1234.5, cpa: 617.25, ctr: 0.1, clicks: 9, tier: 2 };\n"
        "process.stdout.write(paneKws({ priorityKeywords: [k, k2], allKeywords: [k, k2] }));"
    )
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    html = out.stdout
    heads = re.findall(r"<th(?: [^>]*)?>(.*?)</th>", html)
    assert heads[:10] == ["Term", "Type", "Match", "Where to add", "Conv", "Cost", "Cost / conv", "CTR", "Clicks", "Conv rate"], heads
    assert heads[10] == "Tier" and heads[11:] == ["Term", "Type", "Conv", "Cost", "Conv rate"], heads
    first = re.findall(r"<td[^>]*>(.*?)</td>", html.split("<tbody>")[1].split("</tbody>")[0])
    assert first[4:7] == ["5", "$73.70", "$14.74"], first                     # Conv, Cost, Cost / conv
    assert first[9] == "11.6%" and first[10].startswith("<span"), first        # 5 conversions from 43 clicks
    assert "$1,234.50" in html and "$617.25" in html
    assert re.findall(r"<td[^>]*>(.*?)</td>", html.split("<tbody>")[2])[:5] == ["ilet pump cost", "Keyword", "2", "$1,234.50", "22.2%"]   # the list past the priority rows


def test_the_workbook_keeps_cost_on_both_keyword_sheets():
    js = read(PAGE)
    assert '"Clicks", "Cost", "Conv Rate"], ...r.allKeywords.map(' in js and "k.clicks, k.cost.toFixed(2), convRate(k.conversions, k.clicks)])" in js


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_negative_tables_show_total_cost_next_to_the_wasted_part():
    """Run the page's own drawing code for the Priority negatives tab: Cost (all spend on the terms) sits before Wasted (the part that never converted)."""
    js = read(PAGE)

    def grab(name):
        m = re.search(r"^(?:function " + name + r"\b[^\n]*\}$|function " + name + r"\b.*?^\}|const " + name + r" = [^\n]*;$)", js, re.S | re.M)
        assert m, name + " not found in the page script"
        return m.group(0)

    src = "\n".join(grab(n) for n in ("esc", "money", "num", "none", "hint", "tbl", "planHtml", "whyOf", "negRow", "paneNegs"))
    harness = (
        "const Plan = require(" + json.dumps(os.path.join(JS, "sqr_plan.js")) + "); const S = { currency: 'USD' }; const fmtConv = v => String(v); const where = n => 'Account'; const source = n => 'rule';\n" + src + "\n"
        "const n1 = { text: 'free trial', matchType: 'Phrase', reason: 'freebie', examples: ['free trial pump'], cost: 120.5, wasted: 80.25, clicks: 30, terms: 4, conversions: 3, risks: [], level: 'Account' };\n"
        "const n2 = { text: 'heat pump', matchType: 'Phrase', reason: 'other', examples: [], cost: 9.5, wasted: 9.5, clicks: 2, terms: 1, conversions: 0, risks: ['x'], level: 'Account' };\n"
        "process.stdout.write(paneNegs({ priorityNegatives: [n1], allNegatives: [n1, n2] }));"
    )
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    html = out.stdout
    heads = re.findall(r"<th(?: [^>]*)?>(.*?)</th>", html)
    assert heads == ["Negative", "Match", "Where", "Why", "Cost", "Wasted", "Clicks", "Conv", "Terms", "Negative", "Match", "Where", "Cost", "Wasted", "Conv", "Check"], heads
    first = re.findall(r"<td[^>]*>(.*?)</td>", html.split("<tbody>")[1].split("</tbody>")[0])
    assert first[4:9] == ["$121", "$80.25", "30", "3", "4"], first             # the priority table rounds 100 and over, like Wasted did
    assert re.findall(r"<td[^>]*>(.*?)</td>", html.split("<tbody>")[2])[3:6] == ["$120.50", "$80.25", "3"]


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_every_table_calls_the_money_column_cost():
    """Check before blocking and Client review used to say Spend while every other table said Cost; run their drawing code and read the headers."""
    js = read(PAGE)

    def grab(name):
        m = re.search(r"^(?:function " + name + r"\b[^\n]*\}$|function " + name + r"\b.*?^\}|const " + name + r" = [^\n]*;$)", js, re.S | re.M)
        assert m, name + " not found in the page script"
        return m.group(0)

    src = "\n".join(grab(n) for n in ("esc", "money", "num", "none", "hint", "tbl", "planHtml", "whyOf", "paneCheck", "paneReview"))
    harness = (
        "const Plan = require(" + json.dumps(os.path.join(JS, "sqr_plan.js")) + "); const S = { currency: 'USD' }; const fmtConv = v => String(v); const where = n => 'Account';\n" + src + "\n"
        "const n = { text: 'free trial', matchType: 'Phrase', reason: 'r', risks: ['converted'], collateral: { n: 0, ex: [] }, conflicts: [], cost: 42.5, conversions: 2 };\n"
        "const c = { subtype: 'Medicaid', count: 3, cost: 99.25, conversions: 1, examples: ['a'] };\n"
        "process.stdout.write(paneCheck({ reviewNegatives: [n] }) + '|||' + paneReview({ clientReview: [c] }));"
    )
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    check, review = out.stdout.split("|||")
    heads = lambda h: re.findall(r"<th(?: [^>]*)?>(.*?)</th>", h)
    assert heads(check) == ["Negative", "Match", "Where", "Why", "Check", "Cost", "Conv"], heads(check)
    assert heads(review) == ["Issue", "Rows", "Cost", "Conv", "Costliest examples"], heads(review)
    assert "$42.50" in check and "$99.25" in review
    assert '"Issue Type", "Rows", "Cost", "Conversions"' in js                     # and the workbook sheet says the same
    assert not re.search(r'\["Spend"|"Spend"', js)


def test_conversion_rate_is_conversions_per_click_and_a_dash_without_clicks():
    js = read(PAGE)
    assert "const convRate = (conv, clicks) => clicks > 0 ? (Number(conv) / clicks * 100).toFixed(1)" in js
    assert '"Cost", "Conv Rate"], ...r.allKeywords' in js and 'k.cost.toFixed(2), convRate(k.conversions, k.clicks)])' in js   # both workbook sheets carry it
    assert js.count("convRate(k.conversions, k.clicks)") == 4                   # the two page tables and the two sheets


def test_picking_an_mcc_says_the_pull_is_limited_with_the_real_limits():
    """The note under the account picker quotes the limits the server and the model step actually use, so it cannot drift from them."""
    import re as _re
    from tracker import paid_segments, paid_sqr_data
    html, js = read(TEMPLATE), read(PAGE)
    core = read(os.path.join(os.path.dirname(PAGE), "sqr_core.js"))
    assert 'id="mccNote"' in html and "hidden" in html.split('id="mccNote"')[1].split(">")[0]
    assert "const MCC_TERM_ROWS = %d, MCC_MAX_ACCOUNTS = %d," % (paid_sqr_data.MAX_TERM_ROWS, paid_segments.MAX_MEMBERS) in js
    assert "num(Core.MODEL_CAP)" in js and _re.search(r"MODEL_CAP = \d+", core)
    assert "so the pull is limited" in js and "paintMccNote(a);" in js and "—" not in js


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_website_comparison_is_drawn_where_a_site_was_read_and_nowhere_else():
    """Run the page's own drawing code: the website panel, the held negative's reason and the Every term column, with a site and without."""
    js = read(PAGE)

    def grab(name):
        m = re.search(r"^(?:function " + name + r"\b[^\n]*\}$|function " + name + r"\b.*?^\}|const " + name + r" = [^\n]*;$)", js, re.S | re.M)
        assert m, name + " not found in the page script"
        return m.group(0)

    src = "\n".join(grab(n) for n in ("esc", "money", "num", "plural", "none", "hint", "tbl", "planHtml", "where", "pillClass", "rowClass", "siteHtml", "whyOf", "paneCheck", "paneAll"))
    harness = (
        "const Plan = require(" + json.dumps(os.path.join(JS, "sqr_plan.js")) + "); const S = { currency: 'USD' }; const fmtConv = v => String(v);"
        "const BY = { rule: 'rule', model: 'model' };\n" + src + "\n"
        "const held = { text: 'pediatric', matchType: 'Phrase', level: 'Account', reason: 'Kids', risks: ['the website names it'], siteName: 'Pediatric <Dentistry>', collateral: { n: 0, ex: [] }, conflicts: [], cost: 40, conversions: 0 };\n"
        "const row = { term: 'veneers in faraway', campaign: 'C1', cost: 30, conversions: 0, _det: { status: 'Not Relevant', subtype: 'x', by: 'model' }, site: { missing: ['veneers', 'faraway'] } };\n"
        "const site = { domain: 'smile.com', pagesRead: 3, words: 9, missingSpend: 70, missingTerms: 1067, top: [{ word: 'veneers', terms: 1, cost: 30, clicks: 3, conversions: 0 }] };\n"
        "const r = { reviewNegatives: [held], rows: [row], summary: { site } }, bare = { reviewNegatives: [], rows: [Object.assign({}, row, { site: undefined })], summary: { site: null } };\n"
        "process.stdout.write(JSON.stringify([siteHtml(r), paneCheck(r), paneAll(r), siteHtml(bare), paneAll(bare)]));"
    )
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    panel, check, every, bare_panel, bare_every = json.loads(out.stdout)
    assert "smile.com" in panel and "3 pages read" in panel and "$70" in panel and "1,067 searches" in panel and "1 negative held back" in panel
    assert re.findall(r"<td[^>]*>(.*?)</td>", panel)[:3] == ["veneers", "1", "$30.00"]
    assert "the website says “Pediatric &lt;Dentistry&gt;”" in check and "the website names it" in check
    assert "<th>Not on the website</th>" in every and "<td>veneers, faraway</td>" in every
    assert bare_panel == "" and "Not on the website" not in bare_every


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_business_brief_is_drawn_with_everything_escaped_and_the_notes_as_saved():
    js = read(PAGE)

    def grab(name):
        m = re.search(r"^(?:function " + name + r"\b[^\n]*\}$|function " + name + r"\b.*?^\}|const " + name + r" = [^\n]*;$)", js, re.S | re.M)
        assert m, name + " not found in the page script"
        return m.group(0)

    src = "\n".join(grab(n) for n in ("esc", "plural", "hint", "ago", "NOTE_FIELDS", "briefList", "paintBrief"))
    harness = (
        "const box = {}; const $id = () => box; const S = { acct: { isGroup: false } };\n" + src + "\n"
        "const bad = '<img src=x onerror=1>';\n"
        "S.brief = { brief: { business: bad, serves: bad, sells: [bad], brandsCarried: [], notOffered: [bad], competitors: [bad], confirm: [bad] }, sources: { website: bad, adLines: 2 },\n"
        "  warnings: [bad], notes: { competitors: ['</textarea>' + bad], notes: bad, by: bad, at: '2026-01-01T00:00:00Z' } };\n"
        "paintBrief(); const full = box.innerHTML; S.brief = { brief: null, warnings: ['why not'] }; paintBrief(); const none = box.innerHTML;\n"
        "S.acct = { isGroup: true }; paintBrief();\n"
        "process.stdout.write(JSON.stringify([full, none, box.hidden, box.innerHTML]));"
    )
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    full, none, hidden, group = json.loads(out.stdout)
    assert "<img" not in full and full.count("&lt;img src=x onerror=1&gt;") >= 9
    assert full.count("</textarea>") == 6                                    # one per field: a saved entry cannot close its box
    assert "Brands it carries" not in full                                   # an empty list is not headed
    assert "No brief yet" in none and "why not" in none and 'data-note="neverBlock"' in none
    assert hidden is True and group == ""


def test_the_workbook_says_what_to_do_with_every_row_and_why():
    js = read(PAGE)
    for head in ('"Keyword Status"', '"Why"', '"Flag"', '"Negative Recommendation"', '"Positive Recommendation"', '"Where To Add"', '"Client Review Terms"', '"What the business is"'):
        assert head in js, head


def test_the_run_takes_the_teams_lists_and_says_when_they_did_not_arrive():
    js = read(PAGE)
    assert "const known = await briefForRun();" in js and "classify, team, status: setStatus" in js
    assert "your lists were not applied as rules in this run" in js and ".concat(unapplied)" in js

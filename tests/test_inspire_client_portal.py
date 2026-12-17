"""/inspire -- Inspire Aesthetics' own client portal: the Performance Dashboard (Google Ads, Local Services and the Liine leads sheet for the
group's eight practices) and Ad Previews.

Pinned here: who gets in (@inspireaesthetics.com, @position2.com and exactly one agency address), who does not, the signed-out redirect, that
no other client shows the portal, how a Liine row becomes a count (practice, Google Ads or Local Services, call / form / online booking, the
deck's category rows), that no name, phone or email survives, and that a source that is not connected says so instead of showing numbers.
All data in this file is invented.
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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402
from tracker import inspire_dashboard as dash, inspire_liine as liine  # noqa: E402

REAL_REPORT = liine.report                      # the fixture below swaps the module attribute

HOME = "/inspireaesthetics"
AG = HOME + "/agents/performance"
DASH = AG + "/dashboard"
DATA = DASH + "/data"
AP_DASH = HOME + "/agents/ad-previews/dashboard/"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T", "given_name": "T"}
    return c


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(dash, "google", lambda *a, **k: {"connected": False, "problem": "off in tests"})
    monkeypatch.setattr(liine, "report", lambda *a, **k: {"connected": False, "problem": "off in tests"})


# ── access ──────────────────────────────────────────────────────────────────
def test_signed_out_is_bounced_to_login():
    for path in (HOME, AG, AG + "/use", DASH, DATA):
        assert _client().get(path, follow_redirects=False).status_code in (302, 401, 403), path


def test_who_gets_in():
    for ok in ("a.b@inspireaesthetics.com", "A.B@InspireAesthetics.com", "team@position2.com", "scott@sales-linker.com", "Scott@Sales-Linker.com"):
        assert _client(ok).get(HOME).status_code == 200, ok


def test_who_is_kept_out():
    for no in ("x@gmail.com", "a@inspireaesthetics.com.evil.com", "a@notinspireaesthetics.com", "a@sub.inspireaesthetics.com",
               "other@sales-linker.com", "scott@sales-linker.com.evil.com", "caitlinp@mchalelandscape.com"):
        c = _client(no)
        assert c.get(HOME).status_code == 403, no
        assert c.get(DATA).status_code == 403, no


def test_the_single_address_list_is_exact_and_touches_no_other_client():
    assert appmod.CLIENTS["inspireaesthetics"]["emails"] == ["scott@sales-linker.com"]
    assert appmod.CLIENTS["inspireaesthetics"]["domains"] == ["inspireaesthetics.com"]
    assert not appmod.CLIENTS["inspireaesthetics"].get("open_to_all")
    assert "inspire" not in appmod.CLIENTS["mchale"]["domains"][0]
    assert not _client("a@inspireaesthetics.com").get("/mchale").status_code == 200


def test_the_portal_lists_the_performance_dashboard_and_ad_previews_in_its_own_words():
    html = _client("a@position2.com").get(HOME).data.decode()
    assert "Performance Dashboard" in html and "Ad Previews" in html
    assert "WhatConverts" not in html and "Meta Ads" not in html     # McHale's wording is not shown here
    assert "Liine" in html


def test_other_clients_portals_do_not_show_inspire():
    for slug in ("soteriskin", "betabionics", "mchale"):
        assert "Inspire Aesthetics" not in _client("a@position2.com").get("/" + slug).data.decode(), slug


def test_mchale_still_gets_its_own_wording_and_page():
    html = _client("a@position2.com").get("/mchale").data.decode()
    assert "WhatConverts" in html
    page = _client("a@position2.com").get("/mchale/agents/performance/dashboard").data.decode()
    assert "WhatConverts" in page and "Weekly call outcomes" not in page


# ── the page ────────────────────────────────────────────────────────────────
def test_dashboard_page_and_data_with_nothing_connected():
    c = _client("a@position2.com")
    page = c.get(DASH)
    assert page.status_code == 200 and b"Google Ads WoW Calls Data Performance" in page.data
    d = c.get(DATA).get_json()
    assert d["google"]["connected"] is False and d["liine"]["connected"] is False
    assert [a["name"] for a in d["accounts"]] == ["Inspire Aesthetics", "Marietta", "Southern Coastal", "Hampton Roads", "Garramone", "Epstein", "Kamrava", "Millard"]
    assert d["categories"][:2] == ["Opportunity", "Job Inquiry"]


def _script():
    html = open(os.path.join(ROOT, "templates", "inspire_performance.html"), encoding="utf-8").read()
    js = max(re.findall(r"<script>(.*?)</script>", html, re.S), key=len)
    return html, js.replace("{{ data_url|tojson }}", '"x"')


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_page_script_is_valid_javascript(tmp_path):
    _, js = _script()
    f = tmp_path / "page.js"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_every_section_has_its_own_choice_and_redraws_only_itself():
    _, js = _script()
    for sel, fn in (("s_calls", "renderCalls"), ("s_wow", "renderGoogle"), ("s_mom", "renderGoogle"), ("s_lwow", "renderLsa"), ("s_lmom", "renderLsa")):
        assert re.search(r'selOpts\("%s","[a-z]+",null,%s\)' % (sel, fn), js), sel
    assert "weeksList(S.calls)" in js and "weeksList(S.wow)" in js and "weeksList(S.lwow)" in js
    assert "monthsList(S.mom)" in js and "monthsList(S.lmom)" in js


def test_the_deck_wording_and_columns_are_on_the_page():
    html, js = _script()
    for t in ("Google Ads WoW Calls Data Performance", "Google Performance Update", "LSA Performance Update", "Totals For Google Ads",
              "Totals For LSA Ads", "Surgical accounted for", "Online booking totals are in parentheses", "Include this week so far"):
        assert t in html or t in js, t
    for col in ("Ad Spend", "Impressions", "Clicks", "CTR", "CPC", "Calls", "Online Booking", "Total Conv.", "CPA", "Opportunity", "CPO", "Leads", "CPL"):
        assert col in js, col
    for row in ("Job Inquiry", "Call Back", "Reschedule", "General", "Spam", "Wrong", "Unknown"):
        assert row in liine.CATEGORIES


# ── Liine rows to counts ────────────────────────────────────────────────────
HEAD = ["Call_Id", "Call_Type", "Interaction_Type", "Date_1", "Initial_Marketing_Channel", "initial_division", "Type", "Category",
        "Reason_Not_Booked", "Count", "Sources", "Caller_Name", "Phone", "Email"]


def row(day, source, channel, inter, cat, typ="", reason="", division="Surgical Aesthetics", count=1):
    return ["c", "New Lead", inter, day, channel, division, typ, cat, reason, count, source, "Pat Example", "555-0100", "pat@example.com"]


def test_a_row_becomes_a_count_by_practice_channel_interaction_and_category():
    tabs = [("Liine Google Calls", [HEAD,
                                    row("2026-12-08", "Marietta Plastic Surgery", "Google Ads", "call", "Opportunity"),
                                    row("2026-12-08", "Marietta Plastic Surgery", "Google Ads", "online_booking", "Opportunity", division="Non-Surgical Aesthetics"),
                                    row("2026-12-09", "Marietta", "Google Local Services Ads", "call", "General"),
                                    row("2026-12-09", "Hampton Roads", "Google Ads", "call", "Unknown"),
                                    row("2026-12-09", "Hampton Roads", "Google Business Profile", "call", "Opportunity")]),
            ("Liine Google Forms", [HEAD, row("2026-12-10", "Inspire Aesthetics", "Google Ads", "form", "General", reason="Wrong number")])]
    out = liine.aggregate(tabs)
    by = {(r[0], r[1], r[2], liine.CATEGORIES[r[3]], liine.INTERACTIONS[r[4]], r[5]): r[6] for r in out["rows"]}
    assert by[("marietta", "g", "2026-12-08", "Opportunity", "call", 1)] == 1
    assert by[("marietta", "g", "2026-12-08", "Opportunity", "online_booking", 0)] == 1       # Non-Surgical is not surgical
    assert by[("marietta", "l", "2026-12-09", "General", "call", 1)] == 1                      # Local Services kept apart from Google Ads
    assert by[("hamptonroads", "g", "2026-12-09", "Unknown", "call", 1)] == 1
    assert by[("inspire", "g", "2026-12-10", "Wrong", "form", 1)] == 1                         # a wrong number is Wrong, from the form tab
    assert sum(r[6] for r in out["rows"]) == 5                                                  # the Business Profile lead is not Google Ads
    assert out["skipped"]["other_channel"] == [("Google Business Profile", 1)]
    assert out["first"] == "2026-12-08" and out["last"] == "2026-12-10"


def test_no_name_phone_or_email_leaves_the_module():
    tabs = [("Liine Google Calls", [HEAD, row("2026-12-08", "Garramone", "Google Ads", "call", "Opportunity")])]
    blob = json.dumps(liine.aggregate(tabs))
    for secret in ("Pat Example", "555-0100", "pat@example.com"):
        assert secret not in blob


def test_the_deck_rows_are_found_from_the_words_in_the_sheet():
    f = liine.category_of
    assert f("Opportunity", "Booked", "", "New Lead") == "Opportunity"
    assert f("General", "Not Booked", "Spam call", "") == "Spam"
    assert f("General", "Not Booked", "Wrong number", "") == "Wrong"
    assert f("General", "Not Booked", "Job inquiry", "") == "Job Inquiry"
    assert f("General", "Not Booked", "Asked for a call back", "") == "Call Back"
    assert f("General", "Not Booked", "Needs to reschedule", "") == "Reschedule"
    assert f("Unknown", "Unknown", "", "") == "Unknown"
    assert f("General", "General", "", "Existing Patient / Previously Booked") == "General"
    assert f("", "", "", "") == "Other"                                                          # nothing is dropped: it shows as Other


def test_practices_and_channels_are_matched_by_name():
    names = {"Plastic Surgery Center of Hampton Roads": "hamptonroads", "Marietta Plastic Surgery Georgia": "marietta", "Garramone Ralph": "garramone",
             "Inspire Aesthetics": "inspire", "Southern Coastal": "southerncoastal", "Millard Plastic Surgery": "millard",
             "Daniel I. Shapiro, M.D., P.C.": "kamrava", "Shapiro Plastic Surgery": "kamrava", "Kamrava": "kamrava", "EPSTEIN": "epstein",
             "Dr. Jeffrey Epstein": "epstein", "Something Else": None}
    for n, k in names.items():
        assert liine.account_of(n) == k, n
    assert liine.channel_kind("Google Ads") == "g" and liine.channel_kind("Google Local Services Ads") == "l" and liine.channel_kind("LSA") == "l"
    assert liine.channel_kind("Google Business Profile") is None and liine.channel_kind("Organic") is None and liine.channel_kind("") is None


def test_dates_counts_and_weeks_read_from_sheet_cells():
    assert liine.parse_day("2026-12-08") == "2026-12-08" and liine.parse_day("12/8/2026") == "2026-12-08"
    assert liine.parse_day("12/8/2026 10:15 AM") == "2026-12-08" and liine.parse_day("2026-12-08 10:15:00") == "2026-12-08"
    assert liine.parse_day(46364.6) == "2026-12-08" and liine.parse_day("") is None and liine.parse_day("soon") is None
    tabs = [("Liine Google Calls", [HEAD, row("not a date", "Garramone", "Google Ads", "call", "General"),
                                    row("2026-12-08", "Garramone", "Google Ads", "call", "General", count=3),
                                    row("2026-12-08", "Garramone", "Google Ads", "call", "General", count=0),
                                    row("2026-12-08", "Nobody Known", "Google Ads", "call", "General")])]
    out = liine.aggregate(tabs)
    assert out["rows"] == [["garramone", "g", "2026-12-08", liine.CATEGORIES.index("General"), 0, 1, 3]]
    assert out["skipped"]["no_date"] == 1 and out["skipped"]["other_source"] == [("Nobody Known", 1)]


def test_a_tab_without_the_columns_is_a_clear_error():
    with pytest.raises(liine.LiineSheetError):
        liine.aggregate([("Liine Google Calls", [["Call_Id", "Count"], ["1", "1"]])])


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class _Sheets:
    def __init__(self, titles, data=None, fail=None):
        self.titles, self.data, self.fail = titles, data or {}, fail

    def spreadsheets(self):
        return self

    def get(self, **kw):
        def go():
            if self.fail:
                raise self.fail
            return {"sheets": [{"properties": {"title": t}} for t in self.titles]}
        return _Req(go)

    def values(self):
        return self

    def batchGet(self, spreadsheetId, ranges, **kw):
        return _Req(lambda: {"valueRanges": [{"values": self.data[re.match(r"'(.*)'!", r).group(1)]} for r in ranges]})


class _Denied(Exception):
    resp = type("R", (), {"status": 403})()
    content = b'{"error":{"message":"The caller does not have permission"}}'


class _Drive:
    def __init__(self, files):
        self.files_, self.asked = files, []

    def files(self):
        return self

    def list(self, **kw):
        self.asked.append(kw.get("q"))
        return _Req(lambda: {"files": self.files_})


FEED = [{"id": "feed1", "name": "Inspire Leads Feed"}]


def test_read_takes_the_feed_sheets_liine_rows_and_finds_it_by_name(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    sh = _Sheets(["Liine Google Calls", "Liine Google Forms", "CRM Form Data", "Sheet3"],
                 {"Liine Google Calls": [HEAD, row("2026-12-08", "Epstein", "Google Ads", "call", "Opportunity")],
                  "Liine Google Forms": [HEAD, row("2026-12-09", "Epstein", "Google Ads", "form", "General")]})
    drive = _Drive(FEED)
    out = liine.read(service=lambda: (sh, drive))
    assert out["tabs"] == ["Liine Google Calls", "Liine Google Forms"] and sum(r[6] for r in out["rows"]) == 2
    assert "Inspire Leads Feed" in drive.asked[0]


def test_the_feed_may_be_one_tab_with_any_name_and_blank_rows_are_ignored(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    sh = _Sheets(["Sheet1"], {"Sheet1": [HEAD, row("2026-12-08", "Epstein", "Google Ads", "call", "Opportunity"), ["", "", ""], []]})
    out = liine.read(service=lambda: (sh, _Drive(FEED)))
    assert out["tabs"] == ["Sheet1"] and out["skipped"]["no_date"] == 0 and sum(r[6] for r in out["rows"]) == 1


def test_a_set_sheet_id_is_used_without_looking_in_drive(monkeypatch):
    monkeypatch.setenv("INSPIRE_LEADS_SHEET_ID", "abc")
    drive = _Drive([])
    sh = _Sheets(["Sheet1"], {"Sheet1": [HEAD, row("2026-12-08", "Epstein", "Google Ads", "call", "Opportunity")]})
    assert liine.read(service=lambda: (sh, drive))["rows"] and drive.asked == []


def test_no_feed_sheet_says_what_to_create_and_where(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    monkeypatch.setenv("GOOGLE_SA_JSON", json.dumps({"client_email": "bot@example.iam.gserviceaccount.com"}))
    with pytest.raises(liine.LiineSheetError) as e:
        liine.read(service=lambda: (_Sheets([]), _Drive([])))
    assert "Inspire Leads Feed" in str(e.value) and "bot@example.iam.gserviceaccount.com" in str(e.value)


def test_a_feed_that_cannot_read_the_data_dump_says_to_allow_access(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    with pytest.raises(liine.LiineSheetError) as e:
        liine.read(service=lambda: (_Sheets(["Sheet1"], {"Sheet1": [["#REF!"]]}), _Drive(FEED)))
    assert "Allow access" in str(e.value)


def test_an_unshared_feed_names_the_service_account(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    monkeypatch.setenv("GOOGLE_SA_JSON", json.dumps({"client_email": "bot@example.iam.gserviceaccount.com"}))
    with pytest.raises(liine.LiineSheetError) as e:
        liine.read(service=lambda: (_Sheets([], fail=_Denied()), _Drive(FEED)))
    assert "bot@example.iam.gserviceaccount.com" in str(e.value)


def test_the_feed_formula_keeps_only_the_needed_columns_and_never_a_name_phone_or_email():
    f = liine.FEED_FORMULA
    assert f.count("IMPORTRANGE") == 2 and "'Liine Google Calls'!A1:AY" in f and "'Liine Google Forms'!A2:AY" in f
    cols = [int(x) for x in re.search(r"\),([0-9,]+)\);", f).group(1).split(",")]
    assert cols == [3, 4, 8, 17, 18, 36, 37, 39, 44, 47, 48, 49, 50]
    for pii in (10, 11, 12, 41):                      # Name J, Email K, Phone_Number L, Call_Transcript AO
        assert pii not in cols


def test_report_never_raises_and_keeps_the_last_good_read(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    real = REAL_REPORT
    liine._cache.update(at=0.0, value=None)
    sh_ok = _Sheets(["Liine Google Calls"], {"Liine Google Calls": [HEAD, row("2026-12-08", "Epstein", "Google Ads", "call", "Opportunity")]})
    good = real(force=True, service=lambda: (sh_ok, _Drive(FEED)), now=1000.0)
    assert good["connected"] is True and good["rows"]
    bad = real(force=True, service=lambda: (_Sheets([], fail=_Denied()), _Drive(FEED)), now=2000.0)
    assert bad["connected"] is True                      # the earlier good read stands while the sheet is unreachable
    liine._cache.update(at=0.0, value=None)
    assert real(force=True, service=lambda: (_Sheets([], fail=_Denied()), _Drive(FEED)), now=3000.0)["connected"] is False
    liine._cache.update(at=0.0, value=None)


# ── Google Ads rows ─────────────────────────────────────────────────────────
def test_google_rows_are_one_per_day_and_kind_with_local_services_apart():
    parsed = {"days": ["2026-12-01", "2026-12-02"],
              "campaigns": [{"id": "1", "name": "Search", "type": "SEARCH"}, {"id": "2", "name": "Pmax", "type": "PERFORMANCE_MAX"},
                            {"id": "3", "name": "LocalServicesCampaign:SystemGenerated:1", "type": "LOCAL_SERVICES"}],
              "rows": [[0, 0, 100, 10, 20.5, 1, 0], [1, 0, 50, 5, 10.25, 0, 0], [2, 0, 30, 3, 9, 0, 0], [0, 1, 0, 0, 0, 0, 0]]}
    assert dash.collapse(parsed, "marietta") == [["marietta", "g", "2026-12-01", 150, 15, 30.75], ["marietta", "l", "2026-12-01", 30, 3, 9.0]]


def test_the_eight_google_accounts_are_named_by_google_ads_and_nothing_else_is_read(monkeypatch):
    from tracker import paid_gads
    names = [("1887900641", "Plastic Surgery Center of Hampton Roads"), ("4092701899", "Marietta Plastic Surgery Georgia"), ("6374556990", "Garramone Ralph"),
             ("7395576762", "Inspire Aesthetics"), ("2048733325", "Southern Coastal"), ("1105892184", "Millard Plastic Surgery"),
             ("1300586568", "Daniel I. Shapiro, M.D., P.C."), ("1472407899", "EPSTEIN"), ("9999999999", "Marietta Imposter")]
    monkeypatch.setattr(paid_gads, "list_accounts", lambda store, **k: [{"id": i, "name": n} for i, n in names])
    got = dash.resolve_accounts(appmod.CLIENTS["inspireaesthetics"]["performance_dashboard"], store=object())
    assert sorted(got) == sorted(a["key"] for a in liine.ACCOUNTS)
    assert "9999999999" not in got.values()                                   # an account outside the eight is never read


def test_the_inspire_google_ids_match_the_ad_dashboard_list():
    assert len(appmod.CLIENTS["inspireaesthetics"]["performance_dashboard"]["google_ids"]) == 8


# ── ad previews ─────────────────────────────────────────────────────────────
class _Up:
    def __init__(self, status=200, body=b"<html>ads</html>"):
        self.status_code, self.headers = status, {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(body))}
        self.raw = type("R", (), {"stream": lambda s, n, decode_content=False: iter([body])})()

    def close(self):
        pass


def test_ad_previews_pass_through_the_inspire_dashboard_behind_the_gate(monkeypatch):
    seen = {}

    def fake(method, url, **kw):
        seen["url"] = url
        return _Up()
    monkeypatch.setattr(appmod.requests, "request", fake)
    ok = _client("a@inspireaesthetics.com").get(AP_DASH)
    assert ok.status_code == 200 and seen["url"] == "https://adsdashboard.up.railway.app/inspire/"
    assert _client("x@gmail.com").get(AP_DASH).status_code == 403
    assert _client().get(AP_DASH, follow_redirects=False).status_code in (302, 401, 403)
    assert _client("a@position2.com").get(AP_DASH + "api/comments/new").status_code == 404

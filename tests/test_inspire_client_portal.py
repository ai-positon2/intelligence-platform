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


HEAD2 = ["Call_Type", "Interaction_Type", "Date", "Initial_Marketing_Channel", "Last_Touch_Marketing_Channel", "initial_division", "last_touch_division",
         "Reason_Not_Booked", "Date_1", "Type", "Category", "Count", "Sources"]


def feed(day, source, initial, last, inter, cat, typ="Booked", reason="", div_i="Surgical Aesthetics", div_l="Non-Surgical Aesthetics", count=1):
    return ["New Lead", inter, day, initial, last, div_i, div_l, reason, day, typ, cat, count, source]


def test_the_feed_sheets_own_columns_are_read_by_initial_and_by_last_touch_channel():
    rows = [HEAD2,
            feed("6/11/2026", "Hampton Roads", "Google Ads", "Google Business Profile", "call", "Opportunity"),
            feed("6/11/2026", "Hampton Roads", "Google Business Profile", "Google Ads", "online_booking", "General", typ="General"),
            feed("6/12/2026", "Hampton Roads", "Direct", "Google Local Services Ads", "call", "Call Back", typ="Call Back"),
            feed("6/12/2026", "Hampton Roads", "Organic Social Media", "Direct", "call", "Opportunity")]
    out = liine.aggregate([("Sheet1", rows)])
    assert sorted(r[:3] for r in out["rows"]) == [["hamptonroads", "", "g"], ["hamptonroads", "", "l"], ["hamptonroads", "g", ""]]
    assert sum(r[-1] for r in out["rows"]) == 3 and out["skipped"]["other_channel"] == [("Organic Social Media", 1)]
    first = [r for r in out["rows"] if r[1] == "g"][0]
    assert first[3] == "2026-06-11" and first[6] == 1 and first[7] == 0       # surgical by initial division, not by last touch's


def test_the_category_column_gives_the_deck_rows_and_the_free_text_reason_is_never_read():
    f = liine.category_of
    for cat in ("Opportunity", "Call Back", "Reschedule", "General", "Unknown", "Job Inquiry", "Spam", "Wrong"):
        assert f(cat, "x", "", "") == cat
    assert f("General", "General", "Asked to reschedule, wrong number, call back", "") == "General"
    assert f("Opportunity", "Booked Later", "Caller Procrastination", "") == "Opportunity"
    assert f("", "Booked Later", "", "") == "Opportunity" and f("", "Not Booked", "", "") == "Other"


def test_no_name_phone_or_email_leaves_the_module():
    tabs = [("Liine Google Calls", [HEAD, row("2026-12-08", "Garramone", "Google Ads", "call", "Opportunity")])]
    blob = json.dumps(liine.aggregate(tabs))
    for secret in ("Pat Example", "555-0100", "pat@example.com"):
        assert secret not in blob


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
    assert out["rows"] == [["garramone", "g", "g", "2026-12-08", liine.CATEGORIES.index("General"), 0, 1, 1, 3]]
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

    def get(self, spreadsheetId=None, **kw):
        def go():
            if spreadsheetId == liine.DATA_DUMP_ID:
                raise _Denied()                              # the Data Dump is not shared with the service account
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
    sh = _Sheets(["Liine Google Calls", "Liine Google Forms", "Sheet3"],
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


def test_nothing_shared_says_once_what_to_share_and_with_whom(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    monkeypatch.setenv("GOOGLE_SA_JSON", json.dumps({"client_email": "bot@example.iam.gserviceaccount.com"}))
    with pytest.raises(liine.LiineSheetError) as e:
        liine.read(service=lambda: (_Sheets([]), _Drive([])))
    assert "Data Dump" in str(e.value) and "bot@example.iam.gserviceaccount.com" in str(e.value) and "viewer" in str(e.value)


class _Dump:
    """The Data Dump as the Sheets API shows it: a header row per tab, then columns on request. Records what was asked for."""
    def __init__(self, tabs):
        self.tabs, self.asked = tabs, []

    def spreadsheets(self):
        return self

    def get(self, spreadsheetId=None, **kw):
        return _Req(lambda: {"sheets": [{"properties": {"title": t}} for t in self.tabs]})

    def values(self):
        return self

    def batchGet(self, spreadsheetId, ranges, majorDimension="ROWS", **kw):
        self.asked += list(ranges)

        def one(r):
            tab, a = re.match(r"'(.*)'!(.*)", r).groups()
            rows = self.tabs[tab]
            if a == "1:1":
                return {"values": [rows[0]]}
            col = ord(a.split(":")[0][-1]) - 65 + (26 if len(a.split(":")[0]) == 2 else 0)
            return {"values": [[(row[col] if col < len(row) else "") for row in rows]]}
        return _Req(lambda: {"valueRanges": [one(r) for r in ranges]})


PII = ["Name", "Email", "Phone_Number", "Call_Transcript"]


def _wide(head, *rows):
    """A Data Dump tab: the dashboard's columns plus the personal ones, all filled in."""
    return [list(head) + PII] + [list(r) + ["Jane Doe", "jane@example.com", "555-0100", "hello"] for r in rows]


def test_the_data_dump_is_read_directly_and_only_the_needed_columns_are_asked_for(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    dump = _Dump({"Liine Google Calls": _wide(HEAD2, feed("2026-12-08", "Epstein", "Google Ads", "Google Ads", "call", "Opportunity")),
                  "Liine Google Forms": _wide(HEAD2, feed("2026-12-09", "Epstein", "Google Ads", "Google Ads", "form", "General")),
                  "Sheet3": [["x"]]})
    drive = _Drive([])
    out = liine.read(service=lambda: (dump, drive))
    assert out["source"] == "data dump" and out["tabs"] == ["Liine Google Calls", "Liine Google Forms"] and sum(r[-1] for r in out["rows"]) == 2
    assert drive.asked == []                                 # no hunting for a feed sheet
    cols = {r.split("!")[1] for r in dump.asked if r.split("!")[1] != "1:1"}
    first_pii = len(HEAD2)
    pii_letters = {chr(65 + first_pii + i) + ":" + chr(65 + first_pii + i) for i in range(len(PII))}
    assert len(cols) == len(HEAD2) and not (cols & pii_letters)    # the name, email, phone and transcript columns are never fetched


def test_a_shared_data_dump_wins_over_a_feed_and_an_unshared_one_falls_back_to_the_feed(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    sh = _Sheets(["Sheet1"], {"Sheet1": [HEAD, row("2026-12-08", "Epstein", "Google Ads", "call", "Opportunity")]})
    out = liine.read(service=lambda: (sh, _Drive(FEED)))     # _Sheets refuses the Data Dump: the feed is used
    assert out["tabs"] == ["Sheet1"] and "source" not in out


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


# ── the CRM Form Data tab ───────────────────────────────────────────────────
CRM_HEAD = ["Source", "Opportunity", "Lead Status", "Lead Type", "Type", "Date", "Count", "Sources"]


def crm(source, lead_type, typ, day="2026-12-08", practice="Inspire Aesthetics", count=1):
    return [source, "open Surgery: Lead 2 Patient Pipeline Lead", "Lead", lead_type, typ, day, count, practice]


def test_crm_form_leads_count_by_their_type_lead_type_and_google_ads_source():
    rows = [CRM_HEAD, crm("Google Ads: Liposuction", "Surgical", "Opportunity"), crm("Google Ads: Botox", "Non-Surgical", "General"),
            crm("Google Ads: Tummy Tuck", "Surgical", "Unknown", practice="Marietta"), crm("Facebook Ads", "Surgical", "Opportunity"),
            crm("Google Ads: Botox", "Surgical", "Opportunity", practice="Somebody Else"), crm("Google Ads: X", "Surgical", "Opportunity", day="")]
    out = liine.aggregate([("CRM Form Data", rows)])
    by = {(r[0], r[1], liine.CATEGORIES[r[4]], liine.INTERACTIONS[r[5]], r[6]): r[8] for r in out["rows"]}
    assert by == {("inspire", "g", "Opportunity", "crm_form", 1): 1, ("inspire", "g", "General", "crm_form", 0): 1, ("marietta", "g", "Unknown", "crm_form", 1): 1}
    assert out["skipped"]["other_channel"] == [("Facebook Ads", 1)] and out["skipped"]["other_source"] == [("Somebody Else", 1)] and out["skipped"]["no_date"] == 1


def test_the_crm_tab_is_read_with_the_liine_rows_and_is_noted(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    sh = _Sheets(["Sheet1", "CRM Form Data"], {"Sheet1": [HEAD2, feed("6/11/2026", "Hampton Roads", "Google Ads", "Google Ads", "call", "Opportunity")],
                                               "CRM Form Data": [CRM_HEAD, crm("Google Ads: Botox", "Surgical", "Opportunity")]})
    out = liine.read(service=lambda: (sh, _Drive(FEED)))
    assert out["tabs"] == ["Sheet1", "CRM Form Data"] and out["crm"] is True and sum(r[8] for r in out["rows"]) == 2
    only = liine.read(service=lambda: (_Sheets(["Sheet1"], {"Sheet1": [HEAD2, feed("6/11/2026", "Hampton Roads", "Google Ads", "Google Ads", "call", "Opportunity")]}), _Drive(FEED)))
    assert only["crm"] is False


def test_a_crm_tab_that_cannot_read_the_data_dump_says_to_allow_access(monkeypatch):
    monkeypatch.delenv("INSPIRE_LEADS_SHEET_ID", raising=False)
    sh = _Sheets(["Sheet1", "CRM Form Data"], {"Sheet1": [HEAD2, feed("6/11/2026", "Hampton Roads", "Google Ads", "Google Ads", "call", "Opportunity")], "CRM Form Data": [["#REF!"]]})
    with pytest.raises(liine.LiineSheetError) as e:
        liine.read(service=lambda: (sh, _Drive(FEED)))
    assert "CRM Form Data" in str(e.value) and "Allow access" in str(e.value)


def test_the_crm_formula_keeps_no_name_phone_or_email():
    f = liine.CRM_FORMULA
    assert f.count("IMPORTRANGE") == 4 and all(c in f for c in ("!H:H", "!M:O", "!R:S", "!V:W"))
    for pii in ("!A:", "!B:", "!C:", "!D:", "!E:", "!F:", "!G:", "!L:", "!P:", "!Q:"):   # Contact Id, names, business, phone, email, tags, extra emails, extra phones
        assert pii not in f


def test_form_leads_come_from_one_source_on_the_page():
    _, js = _script()
    assert "x[5]===2&&S.forms!==\"liine\"" in js.replace(" ", "") or 'S.forms!=="liine"' in js
    assert 'S.forms!=="crm"' in js and "never both" in js

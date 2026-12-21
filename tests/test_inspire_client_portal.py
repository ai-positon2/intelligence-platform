"""/inspire -- Inspire Aesthetics' own client portal: the Performance Dashboard (Google Ads, Local Services and the Liine leads sheet for the
group's eight practices) and Ad Previews.

Pinned here: who gets in (@inspireaesthetics.com, @position2.com and exactly one agency address), who does not, the signed-out redirect, that
no other client shows the portal, how a Liine row becomes a count (practice, Google Ads or Local Services, call / form / online booking, the
deck's category rows), that no name, phone or email survives, and that a source that is not connected says so instead of showing numbers.
All data in this file is invented.
"""
import datetime as dt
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


def test_one_date_range_drives_every_section_and_the_old_choices_are_gone():
    html, js = _script()
    assert 'id="from"' in html and 'id="to"' in html and 'id="presets"' in html
    for fn in ("renderCalls", "renderGoogle", "renderLsa", "renderKpis"):
        assert fn in js
    assert js.count("weeksList(") >= 5 and js.count("monthsList()") >= 2                 # every table takes its weeks and months from the range
    for gone in ('id="basis"', 'id="forms"', 'id="partial"', "Leads counted by", "Form leads from", "Include this week so far", "Last touch channel</option>",
                 "s_calls", "s_wow", "s_lwow"):
        assert gone not in html and gone not in js, gone
    assert 'S.basis="last"' not in js and 'basis:"either"' in js and "S.forms" not in js    # first or last touch (the deck's rule) is fixed, not a choice; forms are the Liine tab plus the CRM tab


def test_the_deck_wording_and_columns_are_on_the_page():
    html, js = _script()
    for t in ("Google Ads WoW Calls Data Performance", "Google Performance Update", "LSA Performance Update", "Totals For Google Ads",
              "Totals For LSA Ads", "Surgical accounted for", "online bookings are in parentheses"):
        assert t in html or t in js, t
    for col in ("Ad Spend", "Impressions", "Clicks", "CTR", "CPC", "Calls", "Online Booking", "Total Conv.", "CPA", "Opportunity", "CPO", "Leads", "CPL"):
        assert col in js, col
    assert 'L_HEAD=["Ad Spend","Impressions","Leads","CPL","Opportunity","CPO"]' in js           # the deck's LSA columns: opportunities are the leads whose Lead Status says so
    assert "text-align:center" in html and "th:first-child,td:first-child{text-align:left}" in html                        # the numbers are centred, the first column stays left
    flat = js.replace(" ", "")
    assert "ob=l?(bookingStyle()?l.ob+l.forms:l.forms)" in flat                            # Inspire and Marietta: Online Booking is the forms plus the online bookings
    assert "calls=l?(bookingStyle()?l.calls:l.calls+l.ob)" in flat and 'bookingStyle()?"OnlineBooking":"Forms"' in flat   # the other practices: Calls include the bookings, Forms is its own column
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
             "Daniel I. Shapiro, M.D., P.C.": None, "Shapiro Plastic Surgery": None, "Kamrava": "kamrava", "Kamrava Plastic Surgery": "kamrava", "EPSTEIN": "epstein",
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


def _col(a1):
    n = 0
    for ch in a1:
        n = n * 26 + ord(ch) - 64
    return n - 1


class _Sheets:
    """A fake Sheets service: data[title] is the whole tab (header first). Records every range asked for."""
    def __init__(self, data, fail=None):
        self.data, self.fail, self.asked = data, fail, []

    def spreadsheets(self):
        return self

    def get(self, **kw):
        if "range" in kw:                                                             # values().get(range="'tab'!1:1"): the header row
            return _Req(lambda: {"values": [self.data[self._title(kw["range"])][0]]})

        def go():
            if self.fail:
                raise self.fail
            return {"sheets": [{"properties": {"title": t}} for t in self.data]}
        return _Req(go)

    def values(self):
        return self

    def _title(self, r):
        return re.match(r"'(.*)'!", r).group(1)

    def batchGet(self, spreadsheetId, ranges, **kw):
        self.asked += list(ranges)

        def one(r):
            col = _col(re.search(r"!([A-Z]+):", r).group(1))
            return {"values": [[row[col] if col < len(row) else "" for row in self.data[self._title(r)]]]}
        return _Req(lambda: {"valueRanges": [one(r) for r in ranges]})



class _Denied(Exception):
    resp = type("R", (), {"status": 403})()
    content = b'{"error":{"message":"The caller does not have permission"}}'


class _Broken(Exception):
    resp = type("R", (), {"status": 500})()
    content = b'{"error":{"message":"Backend Error"}}'


class _Factory:
    """service=: called with the credential's subject (None for the service account itself); `fails` lists the subjects Google refuses."""
    def __init__(self, sheets, deny=(), error=None):
        self.sheets, self.deny, self.error, self.subjects = sheets, set(deny), error, []

    def __call__(self, subject=None):
        self.subjects.append(subject)
        if subject in self.deny:
            return _Sheets({}, fail=_Denied())
        if self.error:
            return _Sheets({}, fail=self.error)
        return self.sheets


OWNER = liine.DEFAULT_OWNER
LSA_HEAD = ["Customer", "Job type", "Search intent", "Location", "Lead type", "Charge status", "Lead received", "Last activity", "Phone Number", "Lead Status",
            "Date_1", "WeekDay", "Month", "Vlookup", "Count", "Account Name"]
SPEND_HEAD = ["Date", "Account", "Campaign name", "Year", "Campaign status", "Quarter", "Month", "Impressions", "Clicks", "Cost", "CTR", "CPC", "Conversions",
              "Weekday", "Month", "Date", "Account Name", "Type", "Category"]


def lsa_lead(day, practice, status="-", count=1):
    return ["(757) 555-0100", "", "Categorical", "Portsmouth", "Phone call", "Charged", "Jul 27 2026", "Jul 28 2026", "7575550100", status,
            day, day, "Jul-26", "#N/A", count, practice]


def lsa_spend(day, practice, camp, impr, clicks, cost, account="Some Google Ads Account"):
    return [day, account, camp, "2026", "enabled", "2026 Q4", "12", impr, clicks, cost, "1", "1", "1", "Dec-7", "Dec-26", day, practice, "LSA"]


def _dump():
    return {"Liine Google Calls": [HEAD, row("2026-12-08", "Epstein", "Google Ads", "call", "Opportunity")],
            "Liine Google Forms": [HEAD, row("2026-12-09", "Epstein", "Google Ads", "online_booking", "General")],
            "CRM Form Data": [CRM_HEAD, crm("Google Ads: Botox", "Surgical", "Opportunity")],
            "LSA": [LSA_HEAD, lsa_lead("12/8/2026", "Hampton Roads"), lsa_lead("12/8/2026", "Hampton Roads", status="Opportunity", count=2),
                    lsa_lead("12/9/2026", "Marietta Plastic Surgery")],
            "LSA Spends": [SPEND_HEAD, lsa_spend("2026-12-08", "Hampton Roads", "LocalServicesCampaign:SystemGenerated:aaa", 100, 10, "12.5"),
                           lsa_spend("2026-12-08", "Kamrava Plastic Surgery", "LocalServicesCampaign:SystemGenerated:bbb", 40, 4, "7")]}


def test_read_takes_every_tab_of_the_data_dump_and_asks_only_for_the_columns_it_counts(monkeypatch):
    monkeypatch.delenv("INSPIRE_DATA_DUMP_ID", raising=False)
    sh = _Sheets(_dump())
    out = liine.read(service=_Factory(sh))
    assert out["tabs"] == ["Liine Google Calls", "Liine Google Forms", "CRM Form Data", "LSA", "LSA Spends"] and out["crm"] is True
    assert sum(r[8] for r in out["rows"]) == 3                                              # a call, an online booking, a CRM form
    assert out["lsa"] == [["hamptonroads", "2026-12-08", 3, 2], ["marietta", "2026-12-09", 1, 0]]  # every row a lead; the Opportunity status rows are opportunities as well
    assert out["lsa_opp_read"] is True
    assert out["lsa_spend"] == [["hamptonroads", "2026-12-08", 100, 10, 12.5], ["kamrava", "2026-12-08", 40, 4, 7.0]] and out["lsa_spend_read"] is True
    assert out["lsa_campaigns"] == ["LocalServicesCampaign:SystemGenerated:aaa", "LocalServicesCampaign:SystemGenerated:bbb"]
    asked = {(re.match(r"'(.*)'!", r).group(1), re.search(r"!([A-Z]+):", r).group(1)) for r in sh.asked}
    pii = {("Liine Google Calls", "L"), ("Liine Google Calls", "M"), ("Liine Google Calls", "N")}       # Caller_Name, Phone, Email in HEAD
    assert not (asked & pii) and ("LSA", "A") not in asked and ("LSA", "I") not in asked and ("LSA", "J") in asked      # Customer and Phone Number are never asked for; Lead Status (J) is
    assert ("LSA", "O") in asked and ("LSA", "K") in asked and ("LSA", "P") in asked


def test_the_service_account_is_tried_first_then_the_sheets_owner_through_the_delegation(monkeypatch):
    monkeypatch.delenv("INSPIRE_DATA_DUMP_ID", raising=False)
    monkeypatch.delenv("INSPIRE_SHEET_OWNER", raising=False)
    f = _Factory(_Sheets(_dump()), deny=[None])
    out = liine.read(service=f)
    assert f.subjects == [None, OWNER] and out["rows"]
    ok = _Factory(_Sheets(_dump()))
    liine.read(service=ok)
    assert ok.subjects == [None]                                  # shared directly: no delegation needed


class _FeedStore:
    def __init__(self):
        self.d = {}

    def state_get(self, k, default=None):
        return self.d.get(k, default)

    def state_set(self, k, v):
        self.d[k] = v


def _push_tabs():
    """What the Apps Script sends: the tabs of _dump(), with columns it should never send (a mistake there must not get through)."""
    tabs = [{"title": title, "rows": [list(r) for r in rows]} for title, rows in _dump().items()]
    tabs.append({"title": "Notes", "rows": [["Caller_Name"], ["Pat Example"]]})                # not a Liine, CRM or LSA tab
    return tabs


def test_a_push_from_the_apps_script_keeps_only_counts_and_is_what_the_page_reads_afterwards():
    st = _FeedStore()
    got = liine.ingest(_push_tabs(), store=st, now=dt.datetime(2026, 12, 21, 1, 30, tzinfo=dt.timezone.utc))
    assert got["tabs"] == ["Liine Google Calls", "Liine Google Forms", "CRM Form Data", "LSA", "LSA Spends"] and got["read_at"] == "2026-12-21 01:30 UTC"
    kept = st.d[liine.FEED_STATE]
    blob = json.dumps(kept)
    for secret in ("Pat Example", "555-0100", "pat@example.com", "7575550100", "Portsmouth"):
        assert secret not in blob                                       # the extra columns were dropped on arrival, and only counts are stored
    assert kept["lsa"] == [["hamptonroads", "2026-12-08", 3, 2], ["marietta", "2026-12-09", 1, 0]]
    out = liine.read(service=_Factory(_Sheets({}), deny=(None, OWNER)), stored=kept)               # Google refuses both credentials: the push is what the page reads
    assert out["read_at"] == "2026-12-21 01:30 UTC" and out["lsa_campaigns"] and sum(r[8] for r in out["rows"]) == 3


def test_the_sheet_is_read_live_when_the_service_account_is_let_in_even_if_a_push_is_held(monkeypatch):
    monkeypatch.delenv("INSPIRE_DATA_DUMP_ID", raising=False)
    old_push = {"rows": [], "read_at": "2026-12-01 07:00 UTC", "lsa": [], "lsa_read": True}
    fac = _Factory(_Sheets(_dump()))
    out = liine.read(service=fac, stored=old_push)
    assert fac.subjects == [None] and sum(r[8] for r in out["rows"]) == 3 and "read_at" not in out          # asked as the service account itself, and the held push was not used


def test_a_push_without_the_liine_tabs_is_refused_and_nothing_is_stored():
    st = _FeedStore()
    with pytest.raises(liine.LiineSheetError):
        liine.ingest([{"title": "LSA", "rows": [LSA_HEAD, lsa_lead("12/8/2026", "Hampton Roads")]}], store=st)
    with pytest.raises(liine.LiineSheetError):
        liine.ingest("not a list", store=st)
    assert st.d == {}


def test_the_push_route_needs_the_key_and_stores_the_counts(monkeypatch):
    st = _FeedStore()
    monkeypatch.setattr("tracker.paid_monitor_store.state_get", st.state_get)
    monkeypatch.setattr("tracker.paid_monitor_store.state_set", st.state_set)
    url, c = "/p2/paid-marketing/api/inspire-feed", appmod.app.test_client()
    monkeypatch.delenv("INSPIRE_FEED_KEY", raising=False)
    assert c.post(url, json={"tabs": _push_tabs()}, headers={"X-Inspire-Key": ""}).status_code == 403          # no key set on the server: everything is refused
    monkeypatch.setenv("INSPIRE_FEED_KEY", "k3y")
    assert c.post(url, json={"tabs": _push_tabs()}).status_code == 403
    assert c.post(url, json={"tabs": _push_tabs()}, headers={"X-Inspire-Key": "wrong"}).status_code == 403
    assert st.d == {}
    ok = c.post(url, json={"tabs": _push_tabs()}, headers={"X-Inspire-Key": "k3y"})
    assert ok.status_code == 200 and ok.get_json()["ok"] is True and liine.FEED_STATE in st.d
    assert c.post(url, json={"tabs": []}, headers={"X-Inspire-Key": "k3y"}).status_code == 400


def test_the_script_file_sends_only_the_columns_the_platform_counts():
    src = open("docs/inspire_feed_push.gs", encoding="utf-8").read()
    for kind, cols in liine.WANTED.items():
        listed = re.search(r"\b" + kind + r": \[(.*?)\]", src, re.S).group(1)
        assert sorted(re.findall(r"'([a-z0-9]+)'", listed)) == sorted(cols), kind
    for pii in ("name", "phone", "email", "transcript", "customer"):
        assert not re.search(r"'[a-z0-9]*%s[a-z0-9]*'" % pii, src.replace("'accountname'", "").replace("'campaignname'", ""), re.I), pii
    assert "X-Inspire-Key" in src and "/p2/paid-marketing/api/inspire-feed" in src


def test_a_refused_delegation_says_what_the_workspace_admin_adds_and_never_the_old_feed_instructions(monkeypatch):
    monkeypatch.delenv("INSPIRE_SHEET_OWNER", raising=False)
    monkeypatch.setenv("GOOGLE_SA_JSON", json.dumps({"client_email": "bot@example.iam.gserviceaccount.com", "client_id": "1234567890"}))
    with pytest.raises(liine.LiineSheetError) as e:
        liine.read(service=_Factory(_Sheets(_dump()), deny=[None, OWNER]))
    msg = str(e.value)
    assert OWNER in msg and liine.SHEETS_SCOPE in msg and "1234567890" in msg and "Domain-wide delegation" in msg
    assert "Inspire Leads Feed" not in msg and "folder" not in msg.lower() and "Allow access" not in msg


def test_any_other_google_error_is_not_mistaken_for_a_refusal(monkeypatch):
    f = _Factory(_Sheets(_dump()), error=_Broken())
    with pytest.raises(liine.LiineSheetError) as e:
        liine.read(service=f)
    assert "could not be read right now" in str(e.value) and f.subjects == [None]            # one try: nothing to gain from another credential


def test_a_dump_without_the_liine_tabs_is_a_clear_error():
    with pytest.raises(liine.LiineSheetError):
        liine.read(service=_Factory(_Sheets({"LSA": [LSA_HEAD, lsa_lead("12/8/2026", "Hampton Roads")]})))


def test_no_lsa_tabs_means_no_lsa_numbers_not_zeros():
    d = _dump()
    del d["LSA"], d["LSA Spends"]
    out = liine.read(service=_Factory(_Sheets(d)))
    assert out["lsa_read"] is False and out["lsa_spend_read"] is False and out["lsa"] == [] and out["lsa_campaigns"] == []


def test_the_lsa_tab_counts_every_row_as_a_lead_and_reads_no_customer():
    out = liine.aggregate([("LSA", [LSA_HEAD, lsa_lead("7/27/2026", "Hampton Roads", status="Opportunity", count=4), lsa_lead("not a date", "Hampton Roads"),
                                    lsa_lead("7/27/2026", "Nobody Known")])])
    assert out["lsa"] == [["hamptonroads", "2026-07-27", 4, 4]] and out["skipped"]["no_date"] == 1 and out["skipped"]["other_source"] == [("Nobody Known", 1)]
    assert "7575550100" not in json.dumps(out) and "555-0100" not in json.dumps(out)


def test_a_sheet_without_the_lead_status_column_says_so_instead_of_showing_zero_opportunities():
    head = [h for h in LSA_HEAD if h != "Lead Status"]
    out = liine.aggregate([("LSA", [head, ["", "", "", "", "", "", "", "", "", "12/8/2026", "", "", "", "", 2, "Hampton Roads"][:len(head)]])])
    assert out["lsa_read"] is True and out["lsa_opp_read"] is False


def test_the_calendar_starts_its_weeks_on_monday_and_takes_only_complete_weeks():
    html, js = _script()
    j = js.replace(" ", "")
    assert 'type="date"' not in html and 'type=date' not in html and 'id="cal"' in html                                    # not the browser's own (Sunday-first) date picker
    assert 'WD=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]' in j and "getUTCDay()+6)%7" in j                              # the grid starts on Monday
    assert "functionokDay(d){returnd>=monday(D.start)&&d<=lastSunday();}" in j                                               # no day outside the complete weeks can be picked
    assert 'if(w==="from")setRange(s,S.to);elsesetRange(S.from,s);' in j and "Weeksthe" not in j


def test_a_lead_counts_as_google_ads_by_its_first_touch_even_when_it_came_back_another_way():
    """The weekly deck counts a call whose Initial_Marketing_Channel is Google Ads, whatever the last touch was (Direct, Google Business Profile...)."""
    head = ["Date_1", "Sources", "Interaction_Type", "Initial_Marketing_Channel", "Last_Touch_Marketing_Channel", "Category", "Count"]
    rows = [head,
            ["12/8/2026", "Inspire Aesthetics", "call", "Google Ads", "Direct", "Opportunity", 1],
            ["12/8/2026", "Inspire Aesthetics", "call", "Google Ads", "Google Business Profile", "General", 1],
            ["12/8/2026", "Inspire Aesthetics", "call", "Direct", "Google Ads", "General", 1]]
    out = liine.aggregate([("Liine Google Calls", rows)])
    first_touch_google = sum(r[8] for r in out["rows"] if r[1] == "g")
    last_touch_google = sum(r[8] for r in out["rows"] if r[2] == "g")
    assert first_touch_google == 2 and last_touch_google == 1                       # both are in the rows; the page counts a lead when either one is Google Ads
    _, js = _script()
    assert 'basis:"either"' in js and "(x[1]!==kind&&x[2]!==kind)" in js.replace(" ", "")   # Google Ads by the first touch OR the last touch channel
    assert "if(x[7])o.surg+=c" in js.replace(" ", "")                                     # surgical by the last touch division (3 of 13 for the Dec 14 week)


def test_the_page_shows_whole_monday_weeks_four_by_default_and_three_months():
    html, js = _script()
    j = js.replace(" ", "")
    assert "WEEKS_SHOWN=4" in j and "MONTHS_SHOWN=3" in j and "lastWeeks(1),sn=snap" in j                                  # the dates open on the last complete week, like the cards
    assert "min=addDays(end,-7*((least||WEEKS_SHOWN)-1))" in j and "functionwrange(w){return[w,addDays(w,6)];}" in j      # the tables list at least four whole weeks up to it
    assert "CALL_WEEKS=6" in j and "ws=weeksList(CALL_WEEKS)" in j                                                        # the calls table lists six, as the deck does
    assert "functionsnap(from,to)" in j and "monday(clampDate(from))" in j and "addDays(monday(clampDate(to)),6)" in j        # the dates snap to a Monday and a Sunday
    assert "functionlastSunday()" in j and "This month" not in js                                                           # only complete weeks; no partial-month shortcut
    assert 'm+"-01",e>S.to?S.to:e' in j                                                                                     # the last month is counted up to the last chosen day
    assert "LSAO(r)" in js and "lsa_opp_read" in js and "x[3]" in js


def test_the_lsa_spends_tab_gives_traffic_by_practice_and_day_and_names_its_campaigns():
    rows = [SPEND_HEAD, lsa_spend("2026-12-08", "Hampton Roads", "LocalServicesCampaign:SystemGenerated:aaa", 100, 10, "12.5"),
            lsa_spend("2026-12-08", "Hampton Roads", "LocalServicesCampaign:SystemGenerated:ccc", 1, 1, "$1,000.00"),
            lsa_spend("2026-12-08", "", "LocalServicesCampaign:SystemGenerated:ddd", 5, 1, "2", account="Kamrava Plastic Surgery"),
            lsa_spend("2026-12-08", "", "LocalServicesCampaign:SystemGenerated:eee", 7, 1, "3", account="Daniel I. Shapiro, M.D., P.C.")]   # Shapiro is another practice: never Kamrava
    out = liine.aggregate([("LSA Spends", rows)])
    assert out["lsa_spend"] == [["hamptonroads", "2026-12-08", 101, 11, 1012.5], ["kamrava", "2026-12-08", 5, 1, 2.0]]
    assert out["lsa_campaigns"] == ["LocalServicesCampaign:SystemGenerated:aaa", "LocalServicesCampaign:SystemGenerated:ccc", "LocalServicesCampaign:SystemGenerated:ddd",
                                    "LocalServicesCampaign:SystemGenerated:eee"]      # every campaign the tab names stays out of the Google Ads numbers, whoever it belongs to
    assert liine.tab_kind("LSA") == "lsa" and liine.tab_kind("LSA Spends") == "lsaspend" and liine.tab_kind("CRM Form Data") == "crm" and liine.tab_kind("Liine Google Calls") == "liine"


def test_report_never_raises_and_keeps_the_last_good_read(monkeypatch):
    monkeypatch.delenv("INSPIRE_DATA_DUMP_ID", raising=False)
    monkeypatch.setenv("GOOGLE_SA_JSON", json.dumps({"client_email": "bot@example.iam.gserviceaccount.com"}))
    real = REAL_REPORT
    liine._cache.update(at=0.0, value=None)
    good = real(force=True, service=_Factory(_Sheets(_dump())), now=1000.0)
    assert good["connected"] is True and good["rows"]
    bad = real(force=True, service=_Factory(_Sheets(_dump()), deny=[None, OWNER]), now=2000.0)
    assert bad["connected"] is True                      # the earlier good read stands while the sheet is unreachable
    liine._cache.update(at=0.0, value=None)
    assert real(force=True, service=_Factory(_Sheets(_dump()), deny=[None, OWNER]), now=3000.0)["connected"] is False
    liine._cache.update(at=0.0, value=None)


# ── Google Ads rows ─────────────────────────────────────────────────────────
def test_google_rows_are_one_per_day_and_kind_with_local_services_apart():
    parsed = {"days": ["2026-12-01", "2026-12-02"],
              "campaigns": [{"id": "1", "name": "Search", "type": "SEARCH"}, {"id": "2", "name": "Pmax", "type": "PERFORMANCE_MAX"},
                            {"id": "3", "name": "LocalServicesCampaign:SystemGenerated:1", "type": "LOCAL_SERVICES"}],
              "rows": [[0, 0, 100, 10, 20.5, 1, 0], [1, 0, 50, 5, 10.25, 0, 0], [2, 0, 30, 3, 9, 0, 0], [0, 1, 0, 0, 0, 0, 0]]}
    assert dash.collapse(parsed, "marietta") == [["marietta", "g", "2026-12-01", 150, 15, 30.75], ["marietta", "l", "2026-12-01", 30, 3, 9.0]]


def test_a_campaign_the_lsa_spends_tab_lists_is_left_out_of_the_google_ads_numbers_and_never_counted_twice():
    parsed = {"days": ["2026-12-01"],
              "campaigns": [{"id": "1", "name": "Search", "type": "SEARCH"},
                            {"id": "2", "name": "LocalServicesCampaign:SystemGenerated:AAA", "type": "SEARCH"},       # listed in the tab, and not typed Local Services by Google
                            {"id": "3", "name": "LocalServicesCampaign:SystemGenerated:zzz", "type": "LOCAL_SERVICES"}],  # Local Services, not listed
              "rows": [[0, 0, 100, 10, 20.5, 1, 0], [1, 0, 50, 5, 10.0, 0, 0], [2, 0, 30, 3, 9, 0, 0]]}
    assert dash.collapse(parsed, "marietta", ["LocalServicesCampaign:SystemGenerated:aaa"]) == [["marietta", "g", "2026-12-01", 100, 10, 20.5]]
    assert dash.collapse(parsed, "marietta", ["localservicescampaign:systemgenerated:AAA "]) == [["marietta", "g", "2026-12-01", 100, 10, 20.5]]   # names match without regard to case or spacing
    assert dash.collapse(parsed, "marietta", []) == [["marietta", "g", "2026-12-01", 150, 15, 30.5]]       # the tab is there: Google's own Local Services rows are no longer used
    assert dash.collapse(parsed, "marietta") == [["marietta", "g", "2026-12-01", 150, 15, 30.5], ["marietta", "l", "2026-12-01", 30, 3, 9.0]]   # no tab: as before


def test_the_payload_hands_the_tabs_campaign_names_to_the_google_read_only_when_the_tab_was_read(monkeypatch):
    seen = []
    monkeypatch.setattr(dash, "google", lambda cfg, start, end, force=False, store=None, lsa_campaigns=None: seen.append(lsa_campaigns) or {"connected": False, "problem": "x"})
    monkeypatch.setattr(liine, "report", lambda *a, **k: {"connected": True, "lsa_spend_read": True, "lsa_campaigns": ["c1"], "rows": [], "lsa": [], "lsa_spend": []})
    dash.payload({})
    monkeypatch.setattr(liine, "report", lambda *a, **k: {"connected": True, "lsa_spend_read": False, "lsa_campaigns": [], "rows": []})
    dash.payload({})
    monkeypatch.setattr(liine, "report", lambda *a, **k: {"connected": False, "problem": "x"})
    dash.payload({})
    assert seen == [["c1"], None, None]


def test_the_eight_google_accounts_are_named_by_google_ads_and_nothing_else_is_read(monkeypatch):
    from tracker import paid_gads
    names = [("1887900641", "Plastic Surgery Center of Hampton Roads"), ("4092701899", "Marietta Plastic Surgery Georgia"), ("6374556990", "Garramone Ralph"),
             ("7395576762", "Inspire Aesthetics"), ("2048733325", "Southern Coastal"), ("1105892184", "Millard Plastic Surgery"),
             ("1300586568", "Daniel I. Shapiro, M.D., P.C."), ("1472407899", "EPSTEIN"), ("8820013762", "Kamrava Plastic Surgery"),
             ("9999999999", "Marietta Imposter")]
    monkeypatch.setattr(paid_gads, "list_accounts", lambda store, **k: [{"id": i, "name": n} for i, n in names])
    got = dash.resolve_accounts(appmod.CLIENTS["inspireaesthetics"]["performance_dashboard"], store=object())
    assert sorted(got) == sorted(a["key"] for a in liine.ACCOUNTS)
    assert "9999999999" not in got.values()                                   # an account outside the list is never read
    assert got["kamrava"] == "8820013762" and "1300586568" not in got.values()   # Kamrava is its own account; Daniel I. Shapiro's is not read as Kamrava


def test_the_inspire_google_ids_are_the_ad_dashboard_list_and_kamravas_account():
    ids = appmod.CLIENTS["inspireaesthetics"]["performance_dashboard"]["google_ids"]
    assert len(ids) == 9 and "8820013762" in ids                              # Kamrava's account (882-001-3762) is not in the ad dashboard's list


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
            crm("Google Ads: Tummy Tuck", "Surgical", "Unknown", practice="Marietta"), crm("Facebook Ads", "Surgical", "Opportunity"), crm("Website Form: Body Contouring", "Non-Surgical", "Unknown"),
            crm("Google Ads: Botox", "Surgical", "Opportunity", practice="Somebody Else"), crm("Google Ads: X", "Surgical", "Opportunity", day="")]
    out = liine.aggregate([("CRM Form Data", rows)])
    by = {(r[0], r[1], liine.CATEGORIES[r[4]], liine.INTERACTIONS[r[5]], r[6]): r[8] for r in out["rows"]}
    assert by == {("inspire", "g", "Opportunity", "crm_form", 1): 1, ("inspire", "g", "General", "crm_form", 0): 1, ("marietta", "g", "Unknown", "crm_form", 1): 1,
                  ("inspire", "g", "Unknown", "crm_form", 0): 1}                       # "Website Form: ..." is a practice's own form lead and counts with Google Ads
    assert out["skipped"]["other_channel"] == [("Facebook Ads", 1)] and out["skipped"]["other_source"] == [("Somebody Else", 1)] and out["skipped"]["no_date"] == 1


def test_the_crm_tab_is_noted_and_the_liine_forms_tab_stands_in_without_it():
    out = liine.read(service=_Factory(_Sheets(_dump())))
    assert out["crm"] is True
    d = _dump()
    del d["CRM Form Data"]
    assert liine.read(service=_Factory(_Sheets(d)))["crm"] is False


def test_form_leads_are_the_liine_forms_tab_plus_the_crm_tab_on_the_page():
    _, js = _script()
    assert "S.forms" not in js and "never both" not in js                      # neither form source is switched off: the deck adds them (Hampton Roads)

"""/mchale -- McHale Landscaping's own client portal: the Performance Dashboard (Google Ads, Meta Ads, WhatConverts).

Pinned here: who gets in (@mchalelandscape.com, @position2.com, and exactly sgreenberg@hh-cp.com), who does not (look-alike domains, other
addresses on the allowed single address's domain, other clients' users), the signed-out redirect, that no other client shows in the portal,
the "WhatConverts not connected" state with no made-up numbers, and that no lead name, phone or email ever leaves tracker/mchale_whatconverts.
"""
import json
import os
import sys

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod  # noqa: E402
from tracker import mchale_dashboard, mchale_whatconverts as wc  # noqa: E402

HOME = "/mchale"
AG = HOME + "/agents/performance"
DASH = AG + "/dashboard"
DATA = DASH + "/data"
AP = HOME + "/agents/ad-previews"
AP_DASH = AP + "/dashboard/"


def _client(email=None):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T", "given_name": "T"}
    return c


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    for k in ("WHATCONVERTS_API_TOKEN", "HATCONVERTS_API_TOKEN", "HUBSPOT_ACCESS_TOKEN", "HUBSPOT_PRIVATE_APP_TOKEN", "HUBSPOT_API_KEY", "HUBSPOT_TOKEN", "WHATCONVERTS_API_SECRET", "WHATCONVERTS_PROFILE_ID", "WHATCONVERTS_ACCOUNT_ID"):
        monkeypatch.delenv(k, raising=False)
    off = lambda *a, **k: {"connected": False, "problem": "off in tests"}   # noqa: E731
    monkeypatch.setattr(mchale_dashboard, "google", off)
    monkeypatch.setattr(mchale_dashboard, "meta", off)
    monkeypatch.setattr(mchale_dashboard, "google_lines", off)
    monkeypatch.setattr(mchale_dashboard, "google_mql", off)


def test_signed_out_is_bounced_to_login():
    for path in (HOME, AG, AG + "/use", DASH, DATA):
        assert _client().get(path, follow_redirects=False).status_code in (302, 401, 403), path


def test_who_gets_in():
    for ok in ("a.b@mchalelandscape.com", "A.B@McHaleLandscape.com", "team@position2.com", "sgreenberg@hh-cp.com", "SGreenberg@HH-CP.com", "anyone@hh-cp.com", "Anyone@HH-CP.com", "caitlinp@mchalelandscape.com", "scott@sales-linker.com", "Scott@Sales-Linker.com"):
        assert _client(ok).get(HOME).status_code == 200, ok


def test_who_is_kept_out():
    for no in ("x@gmail.com", "a@mchalelandscape.com.evil.com", "a@notmchalelandscape.com", "a@sub.mchalelandscape.com",
               "a@evilmchalelandscape.com", "sgreenberg@hh-cp.com.evil.com", "a@sub.hh-cp.com", "a@nothh-cp.com",
               "a@hh-cp.co", "other@sales-linker.com", "scott@sales-linker.com.evil.com", "xscott@sales-linker.com", "a@position.com", "a@soteriskin.com", "a@betabionics.com"):
        c = _client(no)
        for path in (HOME, AG + "/use", DASH, DATA):
            assert c.get(path).status_code == 403, (no, path)
    assert not appmod.CLIENTS["mchale"].get("open_to_all")


def test_the_single_address_list_is_exact_and_touches_no_other_client():
    allowed = appmod._client_allowed
    mc = appmod.CLIENTS["mchale"]
    assert allowed(mc, "sgreenberg@hh-cp.com") and allowed(mc, "someone@hh-cp.com") and not allowed(mc, "")
    assert not allowed(mc, None)
    for slug, c in appmod.CLIENTS.items():
        if slug not in ("mchale", "inspireaesthetics"):          # inspire has an agency address of its own (tests/test_inspire_client_portal.py)
            assert not c.get("emails"), slug
            assert not allowed(c, "sgreenberg@hh-cp.com") or c.get("open_to_all"), slug


def test_the_portal_lists_only_the_performance_dashboard_and_ad_previews():
    html = _client("a@mchalelandscape.com").get(HOME).data.decode()
    assert "Performance Dashboard" in html and "Ad Previews" in html and html.count("Open dashboard") == 2
    for other in ("Soteri", "Beta Bionics", "42 North", "NorthStar", "Creative Analysis", "Slot Checker"):
        assert other not in html, other
    assert 'src="%s"' % DASH in _client("a@mchalelandscape.com").get(AG + "/use").data.decode()


def test_another_clients_agents_are_not_reachable_here():
    c = _client("a@mchalelandscape.com")
    assert c.get(HOME + "/agents/creative-analysis/dashboard/data?account=9557969390").status_code in (302, 404)
    assert c.get(HOME + "/agents/slot-checker/dashboard/data").status_code in (302, 404)


def test_dashboard_page_and_data_without_whatconverts_keys():
    c = _client("sgreenberg@hh-cp.com")
    page = c.get(DASH)
    assert page.status_code == 200 and b"McHale Landscaping performance" in page.data and b"Beta Bionics" not in page.data
    r = c.get(DATA)
    assert r.status_code == 200
    j = r.get_json()
    assert j["whatconverts"]["connected"] is False and "not connected" in j["whatconverts"]["problem"].lower()
    assert "rows" not in j["whatconverts"]                      # no numbers at all
    assert "WHATCONVERTS_API_TOKEN" in j["whatconverts"]["problem"]


def test_missing_whatconverts_never_calls_the_api():
    out = wc.report("2026-12-01", "2026-12-10", http=lambda *a, **k: pytest.fail("must not call WhatConverts"))
    assert out["connected"] is False


LEAD = {"lead_id": 991, "lead_type": "Phone_Call", "lead_status": "unique", "date_created": "2026-12-03T14:22:00Z", "quotable": "yes",
        "quote_value": "1500.50", "sales_value": "0", "lead_source": "Google", "lead_medium": "CPC", "lead_campaign": "Lawn care",
        "lead_keyword": "Lawn Care Near Me", "landing_url": "https://mchalelandscape.com/lawn?gclid=ABC123&email=jane@leak.com",
        "contact_name": "Jane Roe", "caller_name": "Jane Roe", "caller_number": "+15551230001", "phone_number": "+15551230001",
        "email_address": "jane@leak.com", "contact_email_address": "jane@leak.com", "ip_address": "10.9.8.7", "city": "Springfield",
        "notes": "wants a quote for 12 Elm St", "call_transcription": "hi this is Jane", "recording": "https://x/rec.mp3", "gclid": "ABC123",
        "spam": False, "duplicate": False}
PII = ["Jane", "Roe", "5551230001", "leak.com", "10.9.8.7", "Springfield", "Elm St", "rec.mp3", "ABC123", "gclid"]


def test_no_lead_name_phone_or_email_survives():
    c = wc.clean(LEAD)
    assert set(c) == {"day", "type", "status", "quotable", "quote", "sales", "source", "medium", "campaign", "keyword", "page", "spam", "duplicate"}
    blob = json.dumps(c) + json.dumps(wc.aggregate([c]))
    for p in PII:
        assert p not in blob, p
    assert c["page"] == "/lawn" and c["type"] == "phone_call" and c["day"] == "2026-12-03"


def test_aggregate_counts_and_leaves_out_spam_and_duplicates():
    good = wc.clean(LEAD)
    spam = wc.clean(dict(LEAD, spam=True))
    dup = wc.clean(dict(LEAD, duplicate="true"))
    form = wc.clean(dict(LEAD, lead_type="web_form", quotable="no", quote_value="0"))
    agg = wc.aggregate([good, good, spam, dup, form])
    assert agg["spam"] == 1 and agg["duplicates"] == 1
    assert sum(r[7] for r in agg["rows"]) == 3
    calls = [r for r in agg["rows"] if r[1] == "phone_call"][0]
    assert calls[7] == 2 and calls[8] == 2 and calls[9] == 3001.0


def test_report_uses_basic_auth_pages_and_hides_secrets(monkeypatch):
    monkeypatch.setenv("WHATCONVERTS_API_TOKEN", "tok-123")
    monkeypatch.setenv("WHATCONVERTS_API_SECRET", "sec-456")
    calls = []

    class R:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    def http(url, params=None, auth=None, **kw):
        calls.append((url, dict(params), auth))
        return R({"total_pages": 2, "leads": [LEAD]})

    wc._cache.clear()
    out = wc.report("2026-12-01", "2026-12-10", force=True, http=http)
    assert out["connected"] is True and sum(r[7] for r in out["rows"]) == 2
    assert [c[1]["page_number"] for c in calls] == [1, 2]
    assert calls[0][0] == "https://app.whatconverts.com/api/v1/leads" and calls[0][2] == ("tok-123", "sec-456")
    blob = json.dumps(out)
    assert "tok-123" not in blob and "sec-456" not in blob
    for p in PII:
        assert p not in blob, p


def test_a_refused_key_is_a_notice_not_numbers(monkeypatch):
    monkeypatch.setenv("WHATCONVERTS_API_TOKEN", "t")
    monkeypatch.setenv("WHATCONVERTS_API_SECRET", "s")

    class R:
        status_code = 401

    wc._cache.clear()
    out = wc.report("2026-12-01", "2026-12-10", force=True, http=lambda *a, **k: R())
    assert out["connected"] is False and "refused" in out["problem"] and "rows" not in out


def test_other_clients_portals_do_not_show_mchale():
    for slug in ("soteriskin", "betabionics"):
        c = _client("a@position2.com")
        assert "McHale" not in c.get("/" + slug).data.decode(), slug


class _Up:
    def __init__(self, status=200, body=b"<html>ads</html>"):
        self.status_code, self.headers = status, {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(body))}
        self.raw = type("R", (), {"stream": lambda s, n, decode_content=False: iter([body])})()

    def close(self):
        pass


def test_ad_previews_pass_through_the_mchale_dashboard_behind_the_gate(monkeypatch):
    calls = []
    monkeypatch.setattr(appmod.requests, "request", lambda method, url, **kw: calls.append((method, url, kw)) or _Up())
    monkeypatch.setenv("MCHALE_ADS_DASH_PASSWORD", "s3cret")
    r = _client("a@mchalelandscape.com").get(AP_DASH)
    assert r.status_code == 200 and b"s3cret" not in r.data
    assert calls[0][1] == "https://adsdashboard.up.railway.app/mchale/" and calls[0][2]["headers"]["Authorization"].startswith("Basic ")
    assert 'src="%s"' % (AP + "/dashboard") in _client("sgreenberg@hh-cp.com").get(AP + "/use").data.decode()


def test_ad_previews_are_closed_to_outsiders_and_admin_paths_stay_closed(monkeypatch):
    monkeypatch.setattr(appmod.requests, "request", lambda *a, **k: pytest.fail("must not reach the dashboard"))
    assert _client().get(AP_DASH, follow_redirects=False).status_code in (302, 401, 403)
    for no in ("x@gmail.com", "a@mchalelandscape.com.evil.com", "other@hh-cp.com.evil.com"):
        assert _client(no).get(AP_DASH).status_code == 403, no
    c = _client("a@mchalelandscape.com")
    for sub in ("api/comments/new", "api/comments/delete", "healthz", "../x"):
        assert c.get(AP_DASH + sub).status_code == 404, sub


def test_the_misspelt_railway_token_name_is_read_too(monkeypatch):
    monkeypatch.setenv("WHATCONVERTS_API_SECRET", "s")
    assert wc.config_problem()
    monkeypatch.setenv("HATCONVERTS_API_TOKEN", "t")
    assert wc.config_problem() is None


def test_campaign_types_and_service_lines_are_read_from_the_names():
    d = mchale_dashboard
    assert d.campaign_type("McHale | Non-Brand | Search", "SEARCH") == "Non-Brand"
    assert d.campaign_type("McHale Brand", "SEARCH") == "Brand"
    assert d.campaign_type("PMax - Design", "PERFORMANCE_MAX") == "Performance Max"
    assert d.service_line("Hardscape and patios") == "Design & Build" and d.service_line("Lawn maintenance") == "Landscaping"
    assert d.service_line("Misc") == "Other"


def test_service_rows_keep_only_non_brand_and_performance_max():
    raw = [{"campaign": {"name": "McHale Non-Brand", "advertisingChannelType": "SEARCH"}, "adGroup": {"name": "Patio design"}, "segments": {"date": "2026-12-01"},
            "metrics": {"impressions": "10", "clicks": "2", "costMicros": "5000000", "conversions": "1"}},
           {"campaign": {"name": "McHale Brand", "advertisingChannelType": "SEARCH"}, "adGroup": {"name": "Brand"}, "segments": {"date": "2026-12-01"},
            "metrics": {"impressions": "99", "clicks": "9", "costMicros": "9000000", "conversions": "9"}}]
    assert mchale_dashboard.service_rows(raw, "adGroup") == [["2026-12-01", "Design & Build", 10, 2, 5.0, 1.0]]


def test_hubspot_counts_mqls_by_day_from_the_date_property_only(monkeypatch):
    from tracker import mchale_hubspot as hs
    assert hs.report("2026-12-01", "2026-12-07")["connected"] is False
    monkeypatch.setenv("HUBSPOT_TOKEN", "x")
    sent = []

    class R:
        status_code = 200

        def json(self):
            return {"results": [{"properties": {hs.DEFAULT_PROP: "2026-12-02T10:00:00Z"}}, {"properties": {hs.DEFAULT_PROP: "2026-12-02T11:00:00Z"}},
                                {"properties": {hs.DEFAULT_PROP: "2026-12-03T01:00:00Z"}}]}
    out = hs.counts_by_day("2026-12-01", "2026-12-07", http=lambda url, **kw: sent.append(kw) or R())
    assert out == {"2026-12-02": 2, "2026-12-03": 1}
    assert sent[0]["json"]["properties"] == [hs.DEFAULT_PROP]                      # no name, email or phone is ever requested


def test_reddit_report_reads_spend_in_micros_and_shows_errors():
    from tracker import mchale_reddit as rd

    class R:
        def __init__(self, code, js): self.status_code, self._j, self.text = code, js, ""
        def json(self): return self._j

    class H:
        def post(self, url, **kw):
            if "access_token" in url:
                return R(200, {"access_token": "t"})
            return R(200, {"data": {"metrics": [{"date": "2026-12-01", "impressions": 100, "clicks": 5, "spend": 12500000}]}})
        def get(self, url, **kw):
            return R(200, {"data": [{"id": "a2_x"}]})

    import os
    for k in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN"):
        os.environ[k] = "x"
    try:
        assert rd.daily("2026-12-01", "2026-12-02", H())[0] == [["2026-12-01", 100, 5, 12.5, 0]]
        class Bad(H):
            def post(self, url, **kw):
                return R(401, {"message": "no"})
        out = rd.report("2026-12-01", "2026-12-02", force=True, http=Bad())
        assert out["connected"] is False and "401" in out["problem"]
    finally:
        for k in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN"):
            os.environ.pop(k, None)


def test_reddit_report_asks_again_when_a_call_comes_back_cut_off_at_fifty_rows():
    import datetime as dt
    from tracker import mchale_reddit as rd

    class R:
        def __init__(self, code, js): self.status_code, self._j, self.text = code, js, ""
        def json(self): return self._j

    start = dt.date(2026, 11, 11)
    everything = [{"date": (start + dt.timedelta(days=i)).isoformat(), "campaign_id": c, "impressions": 100, "clicks": 2, "spend": 10000000}
                  for c in ("a", "b", "c") for i in range(41)]                          # 123 rows over 41 days, grouped by campaign
    calls = []

    class H:
        def post(self, url, **kw):
            if "access_token" in url:
                return R(200, {"access_token": "t"})
            d = kw["json"]["data"]
            a, b = d["starts_at"][:10], d["ends_at"][:10]
            calls.append((a, b))
            inside = [r for r in everything if a <= r["date"] < b]
            return R(200, {"data": {"metrics": inside[:50]}})                           # Reddit stops after 50 rows
        def get(self, url, **kw):
            return R(200, {"data": [{"id": "a2_x"}]})

    import os
    for k in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN"):
        os.environ[k] = "x"
    try:
        days, camps = rd.daily("2026-11-11", "2026-12-21", H())
    finally:
        for k in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN"):
            os.environ.pop(k, None)
    assert len(camps) == 123 and len(days) == 41                                         # nothing lost, the last day is there
    assert days[-1][0] == "2026-12-21" and days[-1][1] == 300 and days[-1][3] == 30.0    # three campaigns on the last day
    assert len(calls) > 1


def test_mql_rows_use_the_conversion_action_named_mql():
    raw = [{"campaign": {"name": "P2_PMax_Design", "status": "ENABLED", "advertisingChannelType": "PERFORMANCE_MAX"}, "adGroup": {"name": "x"},
            "segments": {"date": "2026-12-01", "conversionActionName": "MQL"}, "metrics": {"conversions": 2}},
           {"campaign": {"name": "P2_PMax_Design", "status": "ENABLED", "advertisingChannelType": "PERFORMANCE_MAX"},
            "segments": {"date": "2026-12-01", "conversionActionName": "Phone call"}, "metrics": {"conversions": 9}}]
    assert mchale_dashboard.mql_rows(raw) == [["2026-12-01", "P2_PMax_Design", "ENABLED", "PERFORMANCE_MAX", 2.0]]


def test_openai_ads_daily_rows_and_errors_shown(monkeypatch):
    from tracker import mchale_openai as oa
    monkeypatch.setenv("OPENAI_ADS_API_KEY", "k")

    class R:
        def __init__(self, code, js): self.status_code, self._j, self.text = code, js, ""
        def json(self): return self._j

    class H:
        def get(self, url, params=None, **kw):
            assert ("aggregation_level", "campaign") in params
            return R(200, {"data": [{"readable_time": "2026-12-01", "impressions": 10, "clicks": 2, "spend": 4.5}]})

    assert oa.daily("2026-12-01", "2026-12-02", H())[0] == [["2026-12-01", 10, 2, 4.5, 0.0]]
    assert oa.daily("2026-12-01", "2026-12-02", H())[1][0][1:] == ["Campaign", 10, 2, 4.5, 0.0]
    class Bad:
        def get(self, *a, **k): return R(403, {"error": "no"})
    out = oa.report("2026-12-01", "2026-12-02", force=True, http=Bad())
    assert out["connected"] is False and "403" in out["problem"]
    monkeypatch.delenv("OPENAI_ADS_API_KEY")
    assert oa.report("2026-12-01", "2026-12-02", force=True)["connected"] is False


def test_the_campaign_type_sets_are_named_and_a_date_change_redraws_only_that_set():
    from pathlib import Path
    html = Path(__file__).resolve().parents[1].joinpath("templates", "mchale_performance.html").read_text(encoding="utf-8")
    assert 'SET_NAMES={A:"Market Mapper A zip code",B:"Market Mapper B zip code",C:"Baltimore"}' in html
    assert "Set A" not in html and "Set B" not in html and "Set C" not in html
    # a half-edited range follows the date being typed (it never swaps into another set's dates) and only that set's card is redrawn
    assert "SETS[k][1-i]=v" in html and 'innerHTML=typeCard(k)' in html
    assert "SETS[k]=[SETS[k][1],SETS[k][0]]" not in html


def test_all_three_sets_start_on_the_current_month():
    from pathlib import Path
    html = Path(__file__).resolve().parents[1].joinpath("templates", "mchale_performance.html").read_text(encoding="utf-8")
    assert 'D.end.slice(0,8)+"01"' in html and "last month, and the month before" not in html


def test_each_campaign_type_set_holds_only_the_campaigns_named_for_it():
    from pathlib import Path
    html = Path(__file__).resolve().parents[1].joinpath("templates", "mchale_performance.html").read_text(encoding="utf-8")
    assert "function setOf(name)" in html and "setOf(r.c.name)!==k" in html and "setOf(r[1])===k" in html   # tables and MQLs both

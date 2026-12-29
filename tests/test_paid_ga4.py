"""Google Analytics Agent: the grant, the tools over a fake API, the chat loop it shares with the Search Console Agent, and the routes. No network."""
import io
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

import app as appmod
from tracker import paid_feedback as pf
from tracker import paid_ga4 as g
from tracker import paid_store as store

STAFF, ADMIN = "ppc@position2.com", "boss@position2.com"
SAME = {"Origin": "http://localhost"}
PAGE = "/p2/seo-aeo/ga4-agent"
API = "/p2/paid-marketing/api/ga4"
PROPS = [{"id": "111", "name": "Gentle Dental - GA4", "account": "42 North Dental"}, {"id": "222", "name": "McHale Landscaping", "account": "McHale"},
         {"id": "333", "name": "Gentle Dental Staging", "account": "42 North Dental"}]
TYPES = {"sessions": "TYPE_INTEGER", "totalUsers": "TYPE_INTEGER", "engagementRate": "TYPE_FLOAT", "averageSessionDuration": "TYPE_SECONDS",
         "purchaseRevenue": "TYPE_CURRENCY", "keyEvents": "TYPE_FLOAT", "engagedSessions": "TYPE_INTEGER", "eventCount": "TYPE_INTEGER"}


def reply(status=200, data=None):
    body = json.dumps(data if data is not None else {})
    return SimpleNamespace(status_code=status, content=body.encode(), json=lambda: json.loads(body))


class Api:
    """A fake Google Analytics. `rows` maps (dimensions, start date) to [(keys, {metric: value})]."""

    def __init__(self, rows=None, status=200, meta=None, count=None, props=PROPS):
        self.rows, self.status, self.meta, self.count, self.props, self.calls = rows or {}, status, meta or {}, count, props, []

    def __call__(self, method, url, json=None, params=None, headers=None, timeout=None):
        self.calls.append((method, url, json, params))
        assert headers["Authorization"] == "Bearer tok"
        if self.status != 200:
            return reply(self.status, {"error": {"message": "User does not have sufficient permissions for this property."}})
        if url.endswith("/accountSummaries"):                      # one property a page, to prove the pages are followed
            i = int((params or {}).get("pageToken") or 0)
            out = {"accountSummaries": [{"displayName": p["account"], "propertySummaries": [{"property": "properties/" + p["id"], "displayName": p["name"]}]} for p in self.props[i:i + 1]]}
            if i + 1 < len(self.props):
                out["nextPageToken"] = str(i + 1)
            return reply(200, out)
        if url.endswith("/metadata"):
            return reply(200, {"dimensions": [{"apiName": "customEvent:office", "uiName": "Office", "description": "The office picked", "category": "Custom"}, {"apiName": "city", "uiName": "City"}],
                               "metrics": [{"apiName": "keyEvents:book_visit", "uiName": "Key events for book_visit"}]})
        dims, mets = [d["name"] for d in json.get("dimensions") or []], [m["name"] for m in json["metrics"]]
        rows = self.rows.get((tuple(dims), json["dateRanges"][0]["startDate"]), self.rows.get(tuple(dims), []))
        return reply(200, {"dimensionHeaders": [{"name": d} for d in dims], "metricHeaders": [{"name": m, "type": TYPES.get(m, "TYPE_FLOAT")} for m in mets],
                           "rows": [{"dimensionValues": [{"value": k} for k in keys], "metricValues": [{"value": str(v.get(m, 0))} for m in mets]} for keys, v in rows],
                           "rowCount": self.count if dims and self.count else len(rows), "metadata": dict({"currencyCode": "USD", "timeZone": "America/New_York"}, **self.meta)})

    def bodies(self):
        return [c[2] for c in self.calls if c[1].endswith(":runReport")]


def tools(api, **kw):
    return g.Tools(token=lambda: "tok", request=api, **kw)


NOV = {"property": "mchale", "start_date": "2026-11-01", "end_date": "2026-11-28"}


# ── the grant ────────────────────────────────────────────────────────────────

@pytest.fixture
def client_env(monkeypatch):
    monkeypatch.setenv("FEEDBACK_GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("FEEDBACK_GOOGLE_CLIENT_SECRET", "sec")


def test_the_sign_in_asks_for_analytics_read_only_and_nothing_else(client_env):
    q = parse_qs(urlsplit(g.authorize_url("https://x/cb", "st")).query)
    assert q["scope"] == ["https://www.googleapis.com/auth/analytics.readonly"] and q["access_type"] == ["offline"] and q["state"] == ["st"]
    assert "include_granted_scopes" not in q


def test_the_code_becomes_its_own_stored_grant(client_env, monkeypatch):
    saved = []
    monkeypatch.setattr(store, "set_token", lambda provider, **k: saved.append((provider, k)))
    ok = {"access_token": "a", "refresh_token": "r", "expires_in": 3600, "scope": g.SCOPE}
    g.exchange_code("c", "https://x/cb", by=ADMIN, post=lambda *a, **k: reply(200, ok))
    assert saved[0][0] == "google_analytics" and saved[0][1]["refresh_token"] == "r" and saved[0][1]["by"] == ADMIN
    for bad, why in ((dict(ok, scope="openid"), "box ticked"), (dict(ok, refresh_token=""), "refresh token")):
        with pytest.raises(pf.OAuthFailed, match=why):
            g.exchange_code("c", "https://x/cb", by=ADMIN, post=lambda *a, **k: reply(200, bad))
    with pytest.raises(pf.OAuthFailed, match="bad code"):
        g.exchange_code("c", "https://x/cb", by=ADMIN, post=lambda *a, **k: reply(400, {"error_description": "bad code"}))
    assert len(saved) == 1


def test_a_live_token_is_reused_an_old_one_refreshed_and_none_says_connect(client_env, monkeypatch):
    now = datetime.now(timezone.utc)
    row = {"access_token": "old", "refresh_token": "r", "expires_at": now + timedelta(hours=1)}
    saved, never = [], lambda *a, **k: pytest.fail("no refresh was needed")
    monkeypatch.setattr(store, "get_token", lambda p: row if p == "google_analytics" else pytest.fail(p))
    monkeypatch.setattr(store, "set_token", lambda p, **k: saved.append((p, k)))
    assert g.access_token(never) == "old"
    row["expires_at"] = now - timedelta(seconds=1)
    assert g.access_token(lambda *a, **k: reply(200, {"access_token": "new", "expires_in": 3600})) == "new"
    assert saved[0][0] == "google_analytics" and saved[0][1]["access_token"] == "new" and "refresh_token" not in saved[0][1]
    with pytest.raises(g.AnalyticsError, match="connect Google Analytics again"):
        g.access_token(lambda *a, **k: reply(400, {"error": "invalid_grant"}))
    monkeypatch.setattr(store, "get_token", lambda p: None)
    with pytest.raises(g.AnalyticsError, match="not connected"):
        g.access_token(never)


# ── properties ───────────────────────────────────────────────────────────────

def test_every_page_of_properties_is_read_once_per_question():
    api = Api()
    t = tools(api)
    out = t.list_properties({})
    assert out.startswith("3 of 3 properties:") and "McHale Landscaping (property 222, account McHale)" in out
    assert t.list_properties({"search": "42 north"}).startswith("2 of 3") and t.list_properties({"search": "zzz"}).startswith("No property matches")
    assert len(api.calls) == 3


@pytest.mark.parametrize("words,pid", [("222", "222"), ("properties/222", "222"), ("mchale", "222"), ("Gentle Dental - GA4", "111"), ("gentledental ga4", "111"), ("staging", "333")])
def test_words_pick_the_one_property_they_name(words, pid):
    assert g.pick_property(PROPS, words)["id"] == pid


@pytest.mark.parametrize("have,words,why", [(PROPS, "gentle dental", "2 properties match"), (PROPS, "", "Which property"), (PROPS, "acme", "No property matches"),
                                            (PROPS, "--", "No property matches"), ([], "x", "Viewer role")])
def test_unclear_words_are_refused_with_the_choices(have, words, why):
    with pytest.raises(g.AnalyticsError, match=why):
        g.pick_property(have, words)


def test_one_property_needs_no_name():
    assert g.pick_property(PROPS[:1], "") == PROPS[0]


# ── requests ─────────────────────────────────────────────────────────────────

def body(**kw):
    a = dict(start="2026-11-01", end="2026-11-28", dimensions=(), metrics=("sessions",), filters=(), limit=25, order_by=None)
    a.update(kw)
    return g._body(a["start"], a["end"], a["dimensions"], a["metrics"], a["filters"], a["limit"], a["order_by"])


@pytest.mark.parametrize("kw,why", [
    (dict(start="2026-11-29"), "end_date is before"), (dict(start="nope"), "must be a date"), (dict(metrics=()), "at least one metric"),
    (dict(dimensions=["bad name"]), "not a dimension name"), (dict(metrics=["m%d" % i for i in range(11)]), "at most 10 metrics"),
    (dict(dimensions=["city"], order_by="country"), "order_by must be"), (dict(filters=[{"dimension": "city"}]), "A filter needs"),
    (dict(filters=[{"dimension": "city", "operator": "equals", "value": ["a", "b"]}]), "Only the operators in and notIn"),
])
def test_a_bad_request_is_explained_before_it_is_sent(kw, why):
    with pytest.raises(g.gsc.GscError, match=why):
        body(**kw)


def test_filters_and_order_become_the_apis_own_shapes():
    b = body(dimensions=["landingPage"], filters=[{"dimension": "sessionSource", "operator": "regex", "value": "chatgpt|perplexity"},
                                                  {"dimension": "country", "operator": "notIn", "value": ["India", "Canada"]}])
    assert b["dimensionFilter"] == {"andGroup": {"expressions": [
        {"filter": {"fieldName": "sessionSource", "stringFilter": {"matchType": "PARTIAL_REGEXP", "value": "chatgpt|perplexity"}}},
        {"notExpression": {"filter": {"fieldName": "country", "inListFilter": {"values": ["India", "Canada"]}}}}]}}
    assert b["orderBys"] == [{"metric": {"metricName": "sessions"}, "desc": True}] and b["limit"] == "25"
    one = body(filters=[{"dimension": "pagePath", "operator": "notBeginsWith", "value": "/blog"}])
    assert one["dimensionFilter"] == {"notExpression": {"filter": {"fieldName": "pagePath", "stringFilter": {"matchType": "BEGINS_WITH", "value": "/blog"}}}}
    assert "limit" not in one and "orderBys" not in one
    assert body(dimensions=["date"])["orderBys"] == [{"dimension": {"dimensionName": "date"}}]
    assert g._names(["customEvent:office_name", "sessionCustomChannelGroup:123"], "dimension", 9)


# ── tools ────────────────────────────────────────────────────────────────────

def test_a_report_takes_its_total_from_google_not_from_the_rows():
    api = Api(rows={(): [((), {"sessions": 1500, "totalUsers": 900, "engagementRate": 0.6123, "averageSessionDuration": 83.4, "purchaseRevenue": 1234.5})],
                    ("date",): [(("20261101",), {"sessions": 70, "totalUsers": 65}), (("20261102",), {"sessions": 80, "totalUsers": 75})]}, count=28)
    out = tools(api).run_report(dict(NOV, dimensions=["date"], metrics=["sessions", "totalUsers", "engagementRate", "averageSessionDuration", "purchaseRevenue"]))
    assert "TOTAL for the range: sessions 1,500, totalUsers 900, engagementRate 61.23%, averageSessionDuration 1m 23s, purchaseRevenue USD 1,234.50." in out
    assert "2026-11-01 | 70 | 65" in out and "(2 of 28 rows shown; the TOTAL covers every row)" in out
    assert [b.get("limit") for b in api.bodies()] == [None, "400"] and all("/properties/222:runReport" in c[1] for c in api.calls if c[0] == "POST")


def test_an_empty_range_reads_as_zero_and_googles_caveats_are_passed_on():
    api = Api(meta={"dataLossFromOtherRow": True, "samplingMetadatas": [{}], "subjectToThresholding": True, "schemaRestrictionResponse": {"activeMetricRestrictions": [{}]}})
    out = tools(api).run_report(dict(NOV, metrics=["sessions"]))
    assert "sessions 0." in out and all(w in out for w in ("(other)", "sampled", "privacy", "not allowed"))


def test_the_overview_gives_the_newest_day_and_the_key_events():
    api = Api(rows={("date",): [(("20261227",), {"sessions": 40}), (("20261228",), {"sessions": 9}), (("20261229",), {"sessions": 0})],
                    ("eventName",): [(("form_submit",), {"keyEvents": 12}), (("page_view",), {"keyEvents": 0})]})
    out = tools(api).property_overview({"property": "mchale"})
    assert "newest day with data is 2026-12-28" in out and "form_submit (12)." in out and "page_view" not in out and "America/New_York" in out
    assert "No sessions in the last 30 days" in tools(Api()).property_overview({"property": "mchale"})


def test_compare_joins_two_ranges_and_orders_by_the_change():
    row = lambda k, s, e: ((k,), {"sessions": s, "engagementRate": e})
    api = Api(rows={((), "2026-11-15"): [((), {"sessions": 100, "engagementRate": 0.5})], ((), "2026-11-01"): [((), {"sessions": 400, "engagementRate": 0.55})],
                    (("landingPage",), "2026-11-15"): [row("/new", 30, .5), row("/same", 60, .5)],
                    (("landingPage",), "2026-11-01"): [row("/gone", 200, .5), row("/same", 62, .4)]})
    out = tools(api).compare_periods({"property": "mchale", "dimension": "landingPage", "metrics": ["sessions", "engagementRate"],
                                      "start_a": "2026-11-15", "end_a": "2026-11-28", "start_b": "2026-11-01", "end_b": "2026-11-14"})
    assert "sessions -300 (-75.0%), engagementRate -5.00 points" in out
    assert [l.split(" | ")[0] for l in out.split("\n") if l.startswith("/")] == ["/gone", "/new", "/same"]
    assert "/gone | 0 | 200 | -200 (-100.0%)" in out and "/new | 30 | 0 | +30 |" in out
    with pytest.raises(g.AnalyticsError, match="other than date"):
        tools(api).compare_periods({"property": "mchale", "dimension": "date"})


def test_fields_are_found_by_word_custom_ones_included():
    t = tools(Api())
    assert "dimension customEvent:office: Office. The office picked" in t.find_fields({"property": "mchale", "search": "office"})
    assert "metric keyEvents:book_visit" in t.find_fields({"property": "mchale", "search": "book visit"})
    assert t.find_fields({"property": "mchale", "search": "zzz"}).startswith("No dimension or metric")


def test_a_permission_error_comes_back_as_googles_own_words():
    with pytest.raises(g.AnalyticsError, match="sufficient permissions"):
        tools(Api(status=403)).list_properties({})


def test_the_excel_and_csv_reports():
    from openpyxl import load_workbook
    api = Api(rows={(): [((), {"sessions": 1500, "engagementRate": 0.6})], ("landingPage",): [(("=cmd()",), {"sessions": 70, "engagementRate": 0.5})]}, count=900)
    saved = []
    t = tools(api, by=STAFF, save=lambda *a: saved.append(a) or "c" * 32)
    ask = dict(NOV, title="Landing pages Nov", dimensions=["landingPage"], metrics=["sessions", "engagementRate"], row_limit=10 ** 9,
               filters=[{"dimension": "sessionDefaultChannelGroup", "operator": "in", "value": ["Organic Search", "Direct"]}])
    out = t.export_report(ask)
    url = "/p2/paid-marketing/api/gsc/reports/" + "c" * 32
    assert "[Download Landing-pages-Nov.xlsx](%s)" % url in out and "1 of 900 rows" in out and t.reports == [("Landing-pages-Nov.xlsx", url)]
    assert saved[0][:3] == (STAFF, "Landing-pages-Nov.xlsx", g.gsc.XLSX_MIME) and api.bodies()[-1]["limit"] == str(g.REPORT_MAX_ROWS)
    wb = load_workbook(io.BytesIO(saved[0][3]))
    assert [[c.value for c in r] for r in wb["Report"].iter_rows()] == [["landingPage", "sessions", "engagementRate"], ["'=cmd()", 70, 0.5]]
    assert wb["Report"]["B2"].number_format == "#,##0" and wb["Report"]["C2"].number_format == "0.00%"
    s = {r[0].value: r[1].value for r in wb["Summary"].iter_rows()}
    assert s["Total sessions for the range"] == 1500 and s["Rows in Google Analytics"] == 900 and s["Filters"] == "sessionDefaultChannelGroup in Organic Search, Direct"
    t.export_report(dict(ask, format="csv"))
    assert saved[1][3].decode("utf-8-sig").splitlines() == ["landingPage,sessions,engagementRate", "'=cmd(),70,0.5"]
    with pytest.raises(g.AnalyticsError, match="xlsx or csv"):
        t.export_report(dict(ask, format="pdf"))


# ── the chat loop ────────────────────────────────────────────────────────────

class Client:
    def __init__(self, replies):
        self.replies, self.calls, self.messages = list(replies), [], self

    def create(self, **kw):
        self.calls.append(dict(kw, messages=json.loads(json.dumps(kw["messages"], default=str))))
        content, stop = self.replies.pop(0)
        return SimpleNamespace(content=content, stop_reason=stop)


def use(i, name, **inp):
    return SimpleNamespace(type="tool_use", id="t%d" % i, name=name, input=inp)


SAY = SimpleNamespace(type="text", text="**1,500** sessions.")


def test_the_loop_runs_this_agents_tools_and_instructions():
    api = Api(rows={(): [((), {"sessions": 1500})]})
    client, steps = Client([([use(1, "run_report", **dict(NOV, metrics=["sessions"])), use(2, "run_report", property="acme"), use(3, "search_analytics")], "tool_use"), ([SAY], "end_turn")]), []
    answer, used = g.run_loop([{"role": "user", "content": "q"}], client=client, tools=tools(api), on_step=steps.append)
    results = {r["tool_use_id"]: r["content"] for r in client.calls[1]["messages"][-1]["content"]}
    assert answer == "**1,500** sessions." and "sessions 1,500" in results["t1"] and "No property matches 'acme'" in results["t2"] and results["t3"] == "Unknown tool search_analytics"
    assert steps[0]["label"] == "Reading Google Analytics: 2026-11-01 to 2026-11-28" and [s["kind"] for s in steps].count("warn") == 2
    assert client.calls[0]["tools"] is g.TOOL_SPECS and client.calls[0]["system"].startswith("You are the Google Analytics Agent")


def test_when_the_reads_run_out_the_prompt_stays_the_same_and_an_answer_still_comes():
    client = Client([([use(i, "list_properties")], "tool_use") for i in range(g.MAX_TOOL_ROUNDS)] + [([SAY], "end_turn")])
    answer, _ = g.run_loop([{"role": "user", "content": "q"}], client=client, tools=tools(Api()))
    last = client.calls[-1]
    assert answer == "**1,500** sessions." and last["tool_choice"] == {"type": "none"} and last["system"] == client.calls[0]["system"]
    assert "tool budget is used up" in last["messages"][-1]["content"][-1]["text"]


def test_a_question_is_a_job_with_this_agents_loop(monkeypatch):
    done = []
    monkeypatch.setattr(store, "create_job", lambda q, by: "j" * 32)
    monkeypatch.setattr(store, "add_step", lambda *a: None)
    monkeypatch.setattr(store, "finish_job", lambda job, **k: done.append(k))
    client = Client([([use(1, "list_properties")], "tool_use"), ([SAY], "end_turn")])
    assert g.start("q", [], STAFF, client_factory=lambda: client, tools=tools(Api()), spawn=False) == "j" * 32
    assert done == [{"answer": "**1,500** sessions.", "tools": ["list_properties"]}] and client.calls[0]["tools"] is g.TOOL_SPECS


def test_every_tool_the_model_is_given_exists_and_the_rules_are_in_the_prompt():
    assert all(callable(getattr(g.Tools, s["name"])) and s["name"] != g.step_label(s["name"], {}) for s in g.TOOL_SPECS)
    p = g.instructions("2026-12-29")
    assert "Today is 2026-12-29" in p and "chatgpt" in p and "key event" in p and "\u2014" not in p and "\u2013" not in p


# ── routes ───────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def one_admin(monkeypatch):
    monkeypatch.setattr(appmod, "ADMIN_EMAILS", {ADMIN})


def client_as(email):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T"}
    return c


def post(c, path, body):
    return c.post(API + path, data=json.dumps(body), content_type="application/json", headers=SAME)


def test_the_page_and_api_need_a_position2_login():
    anon = client_as(None)
    for path in (PAGE, API + "/status", API + "/connect", API + "/jobs/" + "a" * 32):
        assert anon.get(path).status_code == 302, path
    assert post(anon, "/chat", {}).status_code == 302


def test_the_page_renders_under_the_seo_hub_and_loads_its_settings_before_the_chat():
    html = client_as(STAFF).get(PAGE).get_data(as_text=True)
    assert "Google Analytics Agent" in html and 'href="/p2/seo-aeo" class="bc-link">SEO + AEO</a>' in html
    assert 0 < html.index("js/ga4_agent.js") < html.index("js/gsc_agent.js")


@pytest.mark.parametrize("manifest", [None, [{"slug": "gsc-agent", "name": "x", "path": "/x"}, {"slug": "ga4-agent", "name": "y", "path": "/y"}]])
def test_the_card_is_in_the_seo_hub_once(monkeypatch, manifest):
    def get(*a, **k):
        if manifest is None:
            raise RuntimeError("offline")
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"tools": manifest})
    monkeypatch.setitem(appmod._SEO_MANIFEST, "tools", None)
    monkeypatch.setattr(appmod.requests, "get", get)
    html = client_as(STAFF).get("/p2/seo-aeo").get_data(as_text=True)
    assert html.count('href="%s"' % PAGE) == 1 and html.count('href="/p2/seo-aeo/gsc-agent"') == 1
    monkeypatch.setitem(appmod._SEO_MANIFEST, "tools", None)


def test_chat_needs_a_question_and_a_connection_then_starts_a_job(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    started = []
    monkeypatch.setattr(store, "token_status", lambda p: None)
    monkeypatch.setattr(store, "job_counts", lambda e, s: (0, 0))
    monkeypatch.setattr(g, "start", lambda q, h, by: started.append((q, by)) or "b" * 32)
    c = client_as(STAFF)
    assert post(c, "/chat", {"message": " "}).status_code == 400 and post(c, "/chat", {"message": "x" * (g.MAX_QUESTION_CHARS + 1)}).status_code == 400
    r = post(c, "/chat", {"message": "sessions?"})
    assert r.status_code == 503 and "not connected" in r.get_json()["error"] and not started
    monkeypatch.setattr(store, "token_status", lambda p: {"connected_by": ADMIN})
    r = post(c, "/chat", {"message": " sessions? "})
    assert r.status_code == 202 and r.get_json() == {"job_id": "b" * 32} and started == [("sessions?", STAFF)]
    for counts in ((1, 0), (0, appmod.FEEDBACK_DAILY_CAP)):
        monkeypatch.setattr(store, "job_counts", lambda e, s: counts)
        assert post(c, "/chat", {"message": "q"}).status_code == 429
    assert c.post(API + "/chat", data="{}", content_type="application/json", headers={"Origin": "https://evil.test"}).status_code == 403


def test_a_job_is_only_for_who_asked(monkeypatch):
    monkeypatch.setattr(g.gsc, "read_job", lambda j: {"createdBy": STAFF, "status": "done", "answer": "ok"})
    path = API + "/jobs/" + "b" * 32
    assert client_as(STAFF).get(path).get_json()["answer"] == "ok" and client_as("other@position2.com").get(path).status_code == 404


def test_status_says_what_is_missing_and_lists_the_properties(client_env, monkeypatch):
    monkeypatch.setattr(store, "token_status", lambda p: None)
    s = client_as(STAFF).get(API + "/status").get_json()
    assert s["state"] == "not_connected" and s["isAdmin"] is False
    monkeypatch.setattr(store, "token_status", lambda p: {"connected_by": ADMIN})
    assert [p["id"] for p in g.status(lambda: PROPS, lambda: None)["properties"]] == ["111", "333", "222"]
    assert g.status(lambda: [])["state"] == "no_properties"

    def refused():
        raise g.AnalyticsError("Google Analytics said: API disabled")
    assert g.status(refused)["state"] == "error" and "API disabled" in g.status(refused)["detail"]
    listed = g.status(lambda: PROPS, refused)                     # the list reads but reports are refused: not "connected"
    assert listed["state"] == "error" and "API disabled" in listed["detail"]


def test_the_data_api_check_reads_no_property():
    api = Api()
    g.check_data_api(token=lambda: "tok", request=api)
    assert [c[:2] for c in api.calls] == [("GET", "https://analyticsdata.googleapis.com/v1beta/properties/0/metadata")]
    with pytest.raises(g.AnalyticsError):
        g.check_data_api(token=lambda: "tok", request=Api(status=403))


def test_only_an_admin_connects_or_disconnects(client_env, monkeypatch):
    c = client_as(STAFF)
    monkeypatch.setattr(store, "delete_token", lambda p: pytest.fail("not an admin"))
    assert c.get(API + "/connect").status_code == 403 and post(c, "/disconnect", {}).status_code == 403


def test_the_sign_in_comes_back_through_the_shared_callback_to_its_own_page(client_env, monkeypatch):
    monkeypatch.setattr(pf, "exchange_code", lambda *a, **k: pytest.fail("the Client Feedback Agent's grant must not change"))
    got, gone = [], []
    monkeypatch.setattr(g, "exchange_code", lambda code, uri, by: got.append((code, uri, by)))
    monkeypatch.setattr(store, "delete_token", gone.append)
    c, back = client_as(ADMIN), "/p2/paid-marketing/auth/google/callback"
    loc = c.get(API + "/connect").headers["Location"]
    q = parse_qs(urlsplit(loc).query)
    assert loc.startswith("https://accounts.google.com/") and q["redirect_uri"] == ["https://localhost" + back]
    r = c.get(back + "?code=abc&state=" + q["state"][0])
    assert r.headers["Location"] == PAGE + "?connected=google" and got == [("abc", "https://localhost" + back, ADMIN)]
    assert "/client-feedback-agent?error=" in c.get(back + "?code=abc&state=" + q["state"][0]).headers["Location"] and len(got) == 1       # a state works once
    c.get(API + "/connect")
    assert c.get(back + "?code=abc&state=forged").headers["Location"].startswith(PAGE + "?error=") and len(got) == 1
    assert c.post(API + "/disconnect", data="{}", content_type="application/json", headers={"Origin": "https://evil.test"}).status_code == 403 and not gone
    assert post(c, "/disconnect", {}).status_code == 200 and gone == ["google_analytics"]

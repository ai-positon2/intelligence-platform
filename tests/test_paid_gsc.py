"""Google Search Console Agent: the credentials, the four tools over a fake API, the chat loop and the routes. No network."""
import json
from types import SimpleNamespace

import pytest

import app as appmod
from tracker import paid_gsc as g
from tracker import paid_store as store

STAFF = "ppc@position2.com"
SITE = "https://www.gentledental.com/"
SAME = {"Origin": "http://localhost"}


def reply(status=200, data=None):
    body = json.dumps(data if data is not None else {})
    return SimpleNamespace(status_code=status, content=body.encode(), json=lambda: json.loads(body))


class Api:
    """A fake Search Console: records every call and answers from `rows` by the dimensions asked."""

    def __init__(self, rows=None, sites=None, status=200):
        self.calls, self.status = [], status
        self.rows = rows or {}
        self.sites = sites if sites is not None else [{"siteUrl": SITE, "permissionLevel": "siteFullUser"}]

    def __call__(self, method, url, json=None, headers=None, timeout=None):
        self.calls.append((method, url, json))
        assert headers["Authorization"] == "Bearer tok"
        if self.status != 200:
            return reply(self.status, {"error": {"message": "User does not have sufficient permission for site"}})
        if url.endswith("/sites"):
            return reply(200, {"siteEntry": self.sites})
        key = (tuple(json.get("dimensions") or ()), json["startDate"])
        return reply(200, {"rows": self.rows.get(key, [])})


@pytest.fixture(autouse=True)
def creds(monkeypatch):
    for k in ("GSC_CLIENT_ID", "GSC_CLIENT_SECRET", "GSC_REFRESH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GOOGLE_ADS_CLIENT_ID", "id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_ADS_CLIENT_SECRET", "secret")
    monkeypatch.setenv("GSC_REFRESH_TOKEN", '\\"1//abc-DEF_9\\"')
    g._tok.update(value="tok", exp=9e12)
    yield
    g._tok.update(value=None, exp=0.0)


def tools(api):
    return g.Tools(request=api)


# ── credentials ──────────────────────────────────────────────────────────────

def test_a_token_pasted_with_quotes_and_backslashes_is_cleaned():
    assert g.credentials() == {"client_id": "id.apps.googleusercontent.com", "client_secret": "secret", "refresh_token": "1//abc-DEF_9"}


def test_the_gsc_client_wins_over_the_google_ads_client(monkeypatch):
    monkeypatch.setenv("GSC_CLIENT_ID", "mine")
    assert g.credentials()["client_id"] == "mine" and g.credentials()["client_secret"] == "secret"


def test_without_a_refresh_token_it_is_not_configured(monkeypatch):
    monkeypatch.delenv("GSC_REFRESH_TOKEN")
    assert g.configured()["searchConsole"] is False
    assert g.status()["state"] == "not_configured"


def test_the_token_is_refreshed_once_and_reused():
    g._tok.update(value=None, exp=0.0)
    seen = []

    def post(url, data=None, timeout=None):
        seen.append(data)
        return reply(200, {"access_token": "fresh", "expires_in": 3600})

    assert g.access_token(post) == "fresh" and g.access_token(post) == "fresh"
    assert len(seen) == 1 and seen[0]["grant_type"] == "refresh_token" and seen[0]["refresh_token"] == "1//abc-DEF_9"


def test_a_refused_refresh_says_what_to_fix():
    g._tok.update(value=None, exp=0.0)
    with pytest.raises(g.GscError, match="webmasters.readonly"):
        g.access_token(lambda *a, **k: reply(400, {"error": "invalid_grant"}))


# ── properties and queries ──────────────────────────────────────────────────

def test_a_word_resolves_to_the_one_property_it_names(monkeypatch):
    two = [{"siteUrl": SITE, "permissionLevel": "siteFullUser"}, {"siteUrl": "sc-domain:other.com", "permissionLevel": "siteOwner"},
           {"siteUrl": "https://hidden.com/", "permissionLevel": "siteUnverifiedUser"}]
    monkeypatch.setattr(g, "_call", lambda *a, **k: {"siteEntry": two})
    assert g.resolve_site("gentledental") == SITE and g.resolve_site("other.com") == "sc-domain:other.com"
    with pytest.raises(g.GscError, match="Which property"):
        g.resolve_site("")
    with pytest.raises(g.GscError, match="No single property matches 'hidden'"):
        g.resolve_site("hidden")


def test_a_property_the_account_cannot_see_is_refused_with_the_list(monkeypatch):
    monkeypatch.setattr(g, "_call", lambda *a, **k: {"siteEntry": [{"siteUrl": SITE, "permissionLevel": "siteFullUser"}]})
    assert g.resolve_site("") == SITE and g.resolve_site("gentledental.com") == SITE
    with pytest.raises(g.GscError, match="No single property matches 'zzz'"):
        g.resolve_site("zzz")


def test_an_account_with_no_properties_is_told_how_to_get_access(monkeypatch):
    monkeypatch.setattr(g, "_call", lambda *a, **k: {"siteEntry": []})
    with pytest.raises(g.GscError, match="Users and permissions"):
        g.resolve_site("")


@pytest.mark.parametrize("kw,msg", [
    (dict(start="2026-11-30", end="2026-11-01"), "end_date is before"),
    (dict(start="nope", end="2026-11-01"), "start_date must be a date"),
    (dict(start="2026-11-01", end="2026-11-02", dimensions=["browser"]), "Unknown dimension"),
    (dict(start="2026-11-01", end="2026-11-02", search_type="tv"), "Unknown search type"),
    (dict(start="2026-11-01", end="2026-11-02", filters=[{"dimension": "page"}]), "A filter needs"),
])
def test_a_bad_query_is_explained_before_it_is_sent(kw, msg):
    args = dict(dimensions=[], search_type="web", filters=[], row_limit=25)
    args.update(kw)
    with pytest.raises(g.GscError, match=msg):
        g._body(args.pop("start"), args.pop("end"), args["dimensions"], args["search_type"], args["filters"], args["row_limit"])


def test_the_request_carries_dates_type_filters_and_a_capped_row_limit():
    b = g._body("2026-11-02", "2026-11-29", ["date"], "web", [{"dimension": "query", "operator": "contains", "expression": "dentist"}], 99999)
    assert b["startDate"] == "2026-11-02" and b["endDate"] == "2026-11-29" and b["type"] == "web" and b["rowLimit"] == 25000
    assert b["dimensionFilterGroups"] == [{"groupType": "and", "filters": [{"dimension": "query", "operator": "contains", "expression": "dentist"}]}]
    assert "dimensions" not in g._body("2026-11-02", "2026-11-29", [], "web", [], 25)


def test_search_analytics_gives_the_api_total_and_a_table():
    api = Api(rows={((), "2026-11-02"): [{"clicks": 16746, "impressions": 2538589, "ctr": 0.0066, "position": 8.4}],
                    (("date",), "2026-11-02"): [{"keys": ["2026-11-02"], "clicks": 1045, "impressions": 131560, "ctr": 0.0079, "position": 8.1}]})
    out = tools(api).search_analytics({"start_date": "2026-11-02", "end_date": "2026-11-29", "dimensions": ["date"]})
    assert "TOTAL for the range: 16,746 clicks, 2,538,589 impressions, CTR 0.66%, average position 8.4" in out
    assert "date | clicks | impressions | CTR | position" in out and "2026-11-02 | 1,045 | 131,560 | 0.79% | 8.1" in out
    sent = [c[2] for c in api.calls if c[1].endswith("/query")]
    assert sent[0]["rowLimit"] == 500 and "dimensions" not in sent[1]          # a date series asks for 500 rows, the total asks for none
    assert "gentledental" in api.calls[1][1] or "%2F" in api.calls[1][1]


def test_totals_only_when_no_dimension_is_asked():
    api = Api(rows={((), "2026-11-02"): [{"clicks": 5, "impressions": 100, "ctr": 0.05, "position": 3.0}]})
    out = tools(api).search_analytics({"start_date": "2026-11-02", "end_date": "2026-11-03"})
    assert out.endswith("5 clicks, 100 impressions, CTR 5.00%, average position 3.0.") and len([c for c in api.calls if c[1].endswith("/query")]) == 1


def test_the_query_table_says_when_anonymized_queries_are_missing():
    api = Api(rows={((), "2026-11-02"): [{"clicks": 1000, "impressions": 9, "ctr": 0.1, "position": 2}],
                    (("query",), "2026-11-02"): [{"keys": ["a"], "clicks": 100, "impressions": 5, "ctr": 0.2, "position": 1}]})
    assert "anonymized" in tools(api).search_analytics({"start_date": "2026-11-02", "end_date": "2026-11-03", "dimensions": ["query"]})


def test_compare_joins_two_ranges_and_orders_by_the_click_change():
    def row(k, c, p=5.0):
        return {"keys": [k], "clicks": c, "impressions": c * 10, "ctr": 0.1, "position": p}
    api = Api(rows={((), "2026-11-16"): [{"clicks": 100, "impressions": 1000, "ctr": 0.1, "position": 5}],
                    ((), "2026-11-02"): [{"clicks": 400, "impressions": 4000, "ctr": 0.1, "position": 4}],
                    (("query",), "2026-11-16"): [row("new", 30), row("same", 60)],
                    (("query",), "2026-11-02"): [row("gone", 200), row("same", 62), row("fell", 138)]})
    out = tools(api).compare_periods({"dimension": "query", "start_a": "2026-11-16", "end_a": "2026-11-29", "start_b": "2026-11-02", "end_b": "2026-11-15"})
    lines = out.split("\n")
    assert "Total clicks change A vs B: -300 (-75.0%)." in out
    body = [l for l in lines if l.count("|") == 7 and not l.startswith("query")]
    assert [b.split(" | ")[0] for b in body] == ["gone", "fell", "new", "same"]
    assert body[0].startswith("gone | 0 | 200 | -200") and body[0].endswith("none | 5.0")


def test_a_permission_error_comes_back_as_the_apis_own_words():
    with pytest.raises(g.GscError, match="sufficient permission"):
        tools(Api(status=403)).list_properties({})


def test_an_expired_token_is_dropped_so_the_next_call_refreshes(monkeypatch):
    api = Api(status=401)
    with pytest.raises(g.GscError):
        tools(api).list_properties({})
    assert g._tok["value"] is None


# ── the chat loop ────────────────────────────────────────────────────────────

class Client:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        content, stop = self.replies.pop(0)
        return SimpleNamespace(content=content, stop_reason=stop)


def use(i, name, **inp):
    return SimpleNamespace(type="tool_use", id="t%d" % i, name=name, input=inp)


def say(t):
    return SimpleNamespace(type="text", text=t)


class FakeTools:
    def data_freshness(self, inp):
        return "Newest day 2026-11-29."

    def search_analytics(self, inp):
        raise g.GscError("Search Console said: nope")

    def compare_periods(self, inp):
        raise RuntimeError("boom")


def test_the_loop_runs_tools_reports_failures_and_answers():
    client = Client([([use(1, "data_freshness"), use(2, "search_analytics", start_date="a", end_date="b", dimensions=["date"]),
                       use(3, "compare_periods"), use(4, "rm_rf")], "tool_use"),
                     ([say("16,746 clicks, 2 to 29 Nov \u2014 down.")], "end_turn")])
    steps = []
    answer, used = g.run_loop([{"role": "user", "content": "q"}], client=client, tools=FakeTools(), on_step=steps.append)
    assert answer == "16,746 clicks, 2 to 29 Nov, down."
    results = {r["tool_use_id"]: r["content"] for r in client.calls[1]["messages"][-1]["content"]}
    assert results["t1"] == "Newest day 2026-11-29." and results["t2"] == "Search Console said: nope"
    assert results["t3"].startswith("Error: boom") and results["t4"] == "Unknown tool rm_rf"
    assert [s["kind"] for s in steps].count("warn") == 3
    assert steps[1]["label"] == "Reading Search Console: a to b by date"
    assert client.calls[0]["tools"] is g.TOOL_SPECS and "Never use an em dash" in client.calls[0]["system"]


def test_a_spent_tool_budget_still_gets_an_answer():
    replies = [([use(i, "data_freshness")], "tool_use") for i in range(g.MAX_TOOL_ROUNDS)] + [([say("Best I can say.")], "end_turn")]
    client = Client(replies)
    answer, _ = g.run_loop([{"role": "user", "content": "q"}], client=client, tools=FakeTools())
    assert answer == "Best I can say." and client.calls[-1]["tool_choice"] == {"type": "none"}


def test_the_prompt_tells_the_model_the_date_and_the_rules():
    p = g.instructions("2026-11-30")
    assert "Today is 2026-11-30" in p and "data_freshness" in p and "anonymized" in p and "hypothesis" in p


# ── routes ───────────────────────────────────────────────────────────────────

def client_as(email):
    c = appmod.app.test_client()
    if email:
        with c.session_transaction() as sess:
            sess["google_user"] = {"email": email, "name": "T"}
    return c


def test_the_page_and_api_need_a_position2_login():
    anon = client_as(None)
    for path in ("/p2/seo-aeo/gsc-agent", "/p2/paid-marketing/gsc-agent", "/p2/paid-marketing/api/gsc/status"):
        assert anon.get(path).status_code == 302, path
    assert anon.post("/p2/paid-marketing/api/gsc/chat", data="{}", content_type="application/json", headers=SAME).status_code == 302
    assert anon.get("/p2/paid-marketing/api/gsc/jobs/" + "a" * 32).status_code == 302


def test_the_page_renders_for_staff_under_the_seo_hub():
    html = client_as(STAFF).get("/p2/seo-aeo/gsc-agent").get_data(as_text=True)
    assert "Google Search Console Agent" in html and "js/gsc_agent.js" in html
    assert 'href="/p2/seo-aeo" class="bc-link">SEO + AEO</a>' in html and 'class="bc-link">Paid Marketing Agents</a>' not in html and "SEO + AEO · Organic search" in html


def test_the_old_paid_marketing_address_goes_to_the_new_one():
    r = client_as(STAFF).get("/p2/paid-marketing/gsc-agent")
    assert r.status_code == 301 and r.headers["Location"].endswith("/p2/seo-aeo/gsc-agent")


def test_the_card_is_in_the_seo_hub_and_no_longer_in_the_paid_marketing_hub(monkeypatch):
    monkeypatch.setitem(appmod._SEO_MANIFEST, "tools", None)
    monkeypatch.setattr(appmod.requests, "get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    seo = client_as(STAFF).get("/p2/seo-aeo").get_data(as_text=True)
    assert 'href="/p2/seo-aeo/gsc-agent"' in seo and "Google Search Console Agent" in seo
    paid = client_as(STAFF).get("/p2/paid-marketing").get_data(as_text=True)
    assert "gsc-agent" not in paid and "Google Search Console Agent" not in paid


def test_a_manifest_that_already_has_the_tool_does_not_get_it_twice(monkeypatch):
    class R:
        def raise_for_status(self): pass
        def json(self): return {"tools": [{"slug": "gsc-agent", "name": "x", "path": "/x"}, {"slug": "other", "name": "o", "path": "/o"}]}
    monkeypatch.setitem(appmod._SEO_MANIFEST, "tools", None)
    monkeypatch.setattr(appmod.requests, "get", lambda *a, **k: R())
    assert [t["slug"] for t in appmod._seo_tools()].count("gsc-agent") == 1


def post(c, body):
    return c.post("/p2/paid-marketing/api/gsc/chat", data=json.dumps(body), content_type="application/json", headers=SAME)


def test_chat_refuses_an_empty_question_and_a_server_without_the_token(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    c = client_as(STAFF)
    assert post(c, {"message": "  "}).status_code == 400
    assert post(c, {"message": "x" * (g.MAX_QUESTION_CHARS + 1)}).status_code == 400
    monkeypatch.delenv("GSC_REFRESH_TOKEN")
    r = post(c, {"message": "clicks?"})
    assert r.status_code == 503 and "GSC_REFRESH_TOKEN" in r.get_json()["error"]


def test_chat_starts_a_job_and_the_job_is_only_for_who_asked(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    started = []
    monkeypatch.setattr(store, "job_counts", lambda email, stale: (0, 0))
    monkeypatch.setattr(g, "start", lambda q, h, by, **k: started.append((q, by)) or "b" * 32)
    r = post(client_as(STAFF), {"message": "clicks last 28 days?", "history": []})
    assert r.status_code == 202 and r.get_json() == {"job_id": "b" * 32} and started == [("clicks last 28 days?", STAFF)]
    monkeypatch.setattr(g, "read_job", lambda j: {"createdBy": STAFF, "status": "done", "answer": "ok"})
    assert client_as(STAFF).get("/p2/paid-marketing/api/gsc/jobs/" + "b" * 32).get_json()["answer"] == "ok"
    assert client_as("other@position2.com").get("/p2/paid-marketing/api/gsc/jobs/" + "b" * 32).status_code == 404
    assert client_as(STAFF).get("/p2/paid-marketing/api/gsc/jobs/not-an-id").status_code == 404


def test_chat_is_refused_while_a_question_is_running_or_the_day_is_used(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(store, "job_counts", lambda email, stale: (1, 0))
    assert post(client_as(STAFF), {"message": "q"}).status_code == 429
    monkeypatch.setattr(store, "job_counts", lambda email, stale: (0, appmod.FEEDBACK_DAILY_CAP))
    assert post(client_as(STAFF), {"message": "q"}).status_code == 429


def test_status_lists_the_properties(monkeypatch):
    monkeypatch.setattr(g, "sites", lambda: [{"siteUrl": SITE, "permissionLevel": "siteFullUser"}])
    s = client_as(STAFF).get("/p2/paid-marketing/api/gsc/status").get_json()
    assert s["state"] == "connected" and s["sites"] == [{"siteUrl": SITE, "permissionLevel": "siteFullUser"}]
    monkeypatch.setattr(g, "sites", lambda: [])
    assert client_as(STAFF).get("/p2/paid-marketing/api/gsc/status").get_json()["state"] == "no_properties"


# ── downloadable reports ─────────────────────────────────────────────────────

ROWS = [{"keys": ["gentle dental", "usa"], "clicks": 120, "impressions": 900, "ctr": 0.1333, "position": 1.24},
        {"keys": ["=HYPERLINK(\"http://evil\")", "usa"], "clicks": 3, "impressions": 90, "ctr": 0.0333, "position": 12.0}]
TOT = {"clicks": 16746, "impressions": 2538589, "ctr": 0.0066, "position": 8.4}


def build(fmt="xlsx", rows=ROWS):
    return g.build_report(title="Top queries Nov 2026", site=SITE, search_type="web", start="2026-11-02", end="2026-11-29", dims=["query", "country"],
                          filters=[{"dimension": "page", "operator": "contains", "expression": "/locations/"}], rows=rows, tot=TOT, fmt=fmt)


def test_the_excel_report_has_the_rows_and_a_summary_with_the_api_totals():
    import io
    from openpyxl import load_workbook
    name, mime, data = build()
    assert name == "Top-queries-Nov-2026.xlsx" and mime == g.XLSX_MIME
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Report"]
    assert [c.value for c in ws[1]] == ["query", "country", "Clicks", "Impressions", "CTR", "Position"]
    assert [c.value for c in ws[2]] == ["gentle dental", "usa", 120, 900, 0.1333, 1.2] and ws["E2"].number_format == "0.00%"
    summary = {r[0].value: r[1].value for r in wb["Summary"].iter_rows()}
    assert summary["Property"] == SITE and summary["From"] == "2026-11-02" and summary["To"] == "2026-11-29"
    assert summary["Total clicks for the range"] == 16746 and summary["Filters"] == "page contains /locations/" and summary["Rows in this file"] == 2


def test_a_query_that_looks_like_a_formula_is_stored_as_text():
    import io
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(build()[2]))["Report"]
    assert ws["A3"].value.startswith("'=HYPERLINK") and ws["A3"].data_type == "s"
    assert "'=HYPERLINK" in build("csv")[2].decode("utf-8-sig")


def test_the_csv_report_opens_in_excel_and_holds_only_the_rows():
    name, mime, data = build("csv")
    assert name.endswith(".csv") and mime.startswith("text/csv") and data.startswith(b"\xef\xbb\xbf")
    lines = data.decode("utf-8-sig").splitlines()
    assert lines[0] == "query,country,Clicks,Impressions,CTR,Position" and lines[1] == "gentle dental,usa,120,900,0.1333,1.2"


def test_a_file_name_is_made_safe():
    assert g.report_filename("../../etc/passwd; rm -rf", "csv") == "etc-passwd-rm--rf.csv" and g.report_filename("", "xlsx") == "search-console-report.xlsx"


def test_export_report_saves_the_file_and_returns_the_download_link():
    api = Api(rows={((), "2026-11-02"): [{"clicks": 10, "impressions": 100, "ctr": 0.1, "position": 2.0}],
                    (("query",), "2026-11-02"): [{"keys": ["a"], "clicks": 10, "impressions": 100, "ctr": 0.1, "position": 2.0}]})
    saved = []
    t = g.Tools(request=api, by=STAFF, save=lambda by, name, mime, data: saved.append((by, name, mime, len(data))) or "c" * 32)
    out = t.export_report({"title": "Top queries", "start_date": "2026-11-02", "end_date": "2026-11-29", "dimensions": ["query"], "row_limit": 99999})
    assert saved == [(STAFF, "Top-queries.xlsx", g.XLSX_MIME, saved[0][3])] and saved[0][3] > 1000
    assert "[Download Top-queries.xlsx](/p2/paid-marketing/api/gsc/reports/%s)" % ("c" * 32) in out
    assert [c[2]["rowLimit"] for c in api.calls if c[1].endswith("/query") and c[2].get("dimensions")] == [25000]
    assert t.reports == [("Top-queries.xlsx", g.REPORT_URL + "c" * 32)]
    with pytest.raises(g.GscError, match="xlsx or csv"):
        t.export_report({"title": "x", "start_date": "2026-11-02", "end_date": "2026-11-03", "format": "pdf"})


def test_a_link_the_model_left_out_is_added_to_the_answer():
    tools = SimpleNamespace(reports=[("r.xlsx", g.REPORT_URL + "d" * 32)])
    client = Client([([say("Here is the report.")], "end_turn")])
    answer, _ = g.run_loop([{"role": "user", "content": "q"}], client=client, tools=tools)
    assert answer.endswith("[Download r.xlsx](%s)" % (g.REPORT_URL + "d" * 32))
    kept = Client([([say("Get it: [Download r.xlsx](%s)" % (g.REPORT_URL + "d" * 32))], "end_turn")])
    assert g.run_loop([{"role": "user", "content": "q"}], client=kept, tools=tools)[0].count("Download r.xlsx") == 1


def test_only_who_asked_for_a_report_can_download_it(monkeypatch):
    rid = "e" * 32
    monkeypatch.setattr(store, "get_report", lambda r: {"createdBy": STAFF, "filename": "a b.xlsx", "mime": g.XLSX_MIME, "data": b"PK-bytes"} if r == rid else None)
    r = client_as(STAFF).get(g.REPORT_URL + rid)
    assert r.status_code == 200 and r.data == b"PK-bytes" and r.headers["Content-Type"] == g.XLSX_MIME
    assert r.headers["Content-Disposition"] == 'attachment; filename="a_b.xlsx"' and "no-store" in r.headers["Cache-Control"]
    assert client_as("other@position2.com").get(g.REPORT_URL + rid).status_code == 404
    assert client_as(STAFF).get(g.REPORT_URL + "f" * 32).status_code == 404
    assert client_as(STAFF).get(g.REPORT_URL + "../x").status_code == 404
    assert client_as(None).get(g.REPORT_URL + rid).status_code == 302


def test_the_page_script_links_only_this_agents_reports():
    js = open("static/js/gsc_agent.js", encoding="utf-8").read()
    assert r"\/p2\/paid-marketing\/api\/gsc\/reports\/[0-9a-f]{32}" in js and " download>" in js

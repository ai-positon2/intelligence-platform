"""Reddit Ads API client and the Master Agent's reddit_ads tool (tracker/paid_reddit.py, tracker/master_tools.py). No network: the HTTP calls are replaced."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tracker import master_tools as T  # noqa: E402
from tracker import paid_reddit as rd  # noqa: E402


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._b, self.headers = status, body if body is not None else {}, headers or {}

    def json(self):
        return self._b


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("REDDIT_CLIENT_ID", "cid")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "sec")
    monkeypatch.setenv("REDDIT_REFRESH_TOKEN", "ref")
    rd._TOKEN.update(value="", until=0.0)
    T.cache_clear()


def test_the_refresh_token_is_traded_for_an_access_token_once_and_kept_until_it_is_about_to_end():
    calls = []

    def post(url, **kw):
        calls.append((url, kw))
        return Resp(200, {"access_token": "AT1", "expires_in": 3600})
    assert rd.access_token(http=post, now=1000.0) == "AT1" and rd.access_token(http=post, now=2000.0) == "AT1" and len(calls) == 1
    assert calls[0][0] == rd.TOKEN_URL and calls[0][1]["auth"] == ("cid", "sec") and calls[0][1]["data"] == {"grant_type": "refresh_token", "refresh_token": "ref"}
    assert calls[0][1]["headers"]["User-Agent"]
    assert rd.access_token(http=post, now=4500.0) == "AT1" and len(calls) == 2                        # within two minutes of the end: renewed


def test_missing_credentials_and_a_refused_sign_in_say_so(monkeypatch):
    with pytest.raises(rd.RedditError) as e:
        rd.access_token(http=lambda *a, **k: Resp(400, {"error": "invalid_grant"}))
    assert "refused" in str(e.value) and "invalid_grant" in str(e.value)
    monkeypatch.delenv("REDDIT_REFRESH_TOKEN")
    with pytest.raises(rd.NotConfigured):
        rd.access_token(http=lambda *a, **k: Resp(200, {}), force=True)


def test_a_call_is_a_bearer_request_a_rejected_token_is_renewed_once_and_reddits_message_is_kept(monkeypatch):
    monkeypatch.setattr(rd, "access_token", lambda force=False, **k: "NEW" if force else "OLD")
    seen = []

    def http(method, url, **kw):
        seen.append((method, url, kw["headers"]["Authorization"]))
        return Resp(401) if len(seen) == 1 else Resp(200, {"data": [{"id": "a2_x"}]})
    assert rd.request("GET", "ad_accounts/a2_x/campaigns", http=http) == {"data": [{"id": "a2_x"}]}
    assert seen[0] == ("GET", rd.BASE + "/ad_accounts/a2_x/campaigns", "Bearer OLD") and len(seen) == 2
    with pytest.raises(rd.RedditError) as e:
        rd.request("POST", "ad_accounts/a2_x/reports", body={"x": 1}, http=lambda *a, **k: Resp(400, {"error": {"message": "fields is required"}}))
    assert "400" in str(e.value) and "fields is required" in str(e.value)


def test_a_rate_limit_is_retried_once_and_a_list_follows_its_next_page_link(monkeypatch):
    monkeypatch.setattr(rd, "access_token", lambda **k: "T")
    n = []

    def http(method, url, **kw):
        n.append(url)
        if len(n) == 1:
            return Resp(429, {}, {"Retry-After": "1"})
        return Resp(200, {"data": [{"id": "1"}], "pagination": {"next_url": "https://ads-api.reddit.com/api/v3/p2"}}) if url.endswith("/campaigns") else Resp(200, {"data": [{"id": "2"}]})
    out = rd.get("ad_accounts/a2_x/campaigns", paged=True, http=http, sleep=lambda s: None)
    assert out == {"data": [{"id": "1"}, {"id": "2"}]} and len(n) == 3


class Ads:
    def __init__(self, out=None, fail=None):
        self.out, self.fail, self.calls = out if out is not None else {"data": [{"id": "c1", "name": "Brand"}]}, fail, []

    def reddit(self, method, path, params, body, paged):
        self.calls.append((method, path, params, body, paged))
        if self.fail:
            raise self.fail
        return self.out


def tools(ads):
    return T.Tools(route=lambda p, q: (200, {}), accounts=lambda: [], ads=ads)


def test_reddit_ads_reads_only_the_allowed_paths_and_only_a_report_is_a_post():
    ads = Ads()
    t = tools(ads)
    out = json.loads(t.reddit_ads({"path": "ad_accounts/a2_abc123/campaigns", "params": {"page_size": 100}}))
    assert out["rowCount"] == 1 and ads.calls[0] == ("GET", "ad_accounts/a2_abc123/campaigns", {"page_size": "100"}, None, True)
    ads.out = {"data": {"metrics": [{"impressions": 5}]}}
    out = json.loads(t.reddit_ads({"path": "ad_accounts/a2_abc123/reports", "body": {"data": {"fields": ["IMPRESSIONS"]}}}))
    assert out["data"]["data"]["metrics"] and ads.calls[-1][0] == "POST" and ads.calls[-1][3] == {"data": {"fields": ["IMPRESSIONS"]}}
    ads.out = {"data": {"id": "u"}}
    assert json.loads(t.reddit_ads({"path": "me/businesses"}))["data"] and ads.calls[-1][0] == "GET"
    n = len(ads.calls)
    for bad in ({"path": "ad_accounts/a2_abc123/campaigns", "body": {"name": "x"}}, {"path": "ad_accounts/a2_abc123/reports"}, {"path": "ad_accounts/a2_abc123/delete"},
                {"path": "ad_accounts/a2_abc123/campaigns/9"}, {"path": "https://evil.example/x"}, {"path": "../me"}, {"path": "ad_accounts/a2_abc123/campaigns", "params": {"access_token": "x"}},
                {"path": "ad_accounts/a2_abc123/campaigns", "params": {"a b": "x"}}):
        assert "error" in json.loads(t.reddit_ads(bad)), bad
    assert len(ads.calls) == n


def test_reddit_ads_hands_back_reddits_own_error_and_says_when_it_is_not_available():
    class Boom(Exception):
        detail = "fields: unknown value FOO"
    t = tools(Ads(fail=Boom("Reddit answered 400.")))
    out = json.loads(t.reddit_ads({"path": "ad_accounts/a2_abc123/reports", "body": {"a": 1}}))
    assert "400" in out["error"] and "unknown value FOO" in out["error"] and t.sources[-1]["failed"]
    assert "not available" in json.loads(tools(None).reddit_ads({"path": "me"}))["error"]


def test_the_model_is_given_the_tool_and_a_readable_step_label():
    assert "reddit_ads" in T.CODE_TOOL_NAMES and "reddit_ads" in T.TOOL_NAMES
    spec = next(s for s in T.tool_specs() if s["name"] == "reddit_ads")
    assert spec["allowed_callers"] == [T.CODE_CALLER] and spec["input_schema"]["required"] == ["path"]
    assert T.step_label("reddit_ads", {"path": "ad_accounts/a2_abc123/campaigns"}) == "Querying Reddit Ads (ad_accounts/account/campaigns)"
    from tracker import master_chat as mc
    text = mc.instructions(roster="r", today="2026-12-07")
    assert "reddit_ads" in text and "Reddit Ads" in text

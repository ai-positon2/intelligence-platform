"""Reddit Ads, read only, for McHale's weekly report (impressions, clicks and spend by day). Conversions are not asked for, so the answer says
leads_tracked: False and the page shows "Not tracked", never a zero that was not measured.

Credentials (set on the server, never in code): REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET, REDDIT_REFRESH_TOKEN. The refresh token must have been
granted the ads read scope. REDDIT_AD_ACCOUNT_ID (or MCHALE_REDDIT_ACCOUNT_ID) names the ad account; without it the first account the token can see is used.
Built against the v3 Ads API from memory (the docs could not be opened from here), so any error from Reddit is shown on the page as it is.
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time

import requests

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API = "https://ads-api.reddit.com/api/v3"
UA = "position2-mchale-dashboard/1.0"
TTL_S = 600
NOT_CONNECTED = "Reddit Ads is not connected yet: REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET and REDDIT_REFRESH_TOKEN are not all set on the server."

_cache, _lock = {}, threading.Lock()


class RedditError(RuntimeError):
    pass


def _env(*names):
    for n in names:
        v = (os.environ.get(n) or "").strip()
        if v:
            return v
    return ""


def config_problem():
    return None if all(_env(n) for n in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN")) else NOT_CONNECTED


def _fail(r, what):
    try:
        msg = str(r.json())[:200]
    except Exception:
        msg = (r.text or "")[:200]
    raise RedditError("Reddit refused %s (%s): %s" % (what, r.status_code, msg))


def _access(http):
    try:
        r = http.post(TOKEN_URL, auth=(_env("REDDIT_CLIENT_ID"), _env("REDDIT_CLIENT_SECRET")),
                      data={"grant_type": "refresh_token", "refresh_token": _env("REDDIT_REFRESH_TOKEN")},
                      headers={"User-Agent": UA}, timeout=30)
    except requests.RequestException:
        raise RedditError("Reddit could not be reached. Try again in a minute.")
    if r.status_code >= 400:
        _fail(r, "the sign-in")
    tok = (r.json() or {}).get("access_token")
    if not tok:
        raise RedditError("Reddit did not give an access token: %s" % str(r.json())[:200])
    return tok


def _get(http, tok, path):
    try:
        r = http.get(API + path, headers={"Authorization": "Bearer " + tok, "User-Agent": UA}, timeout=30)
    except requests.RequestException:
        raise RedditError("Reddit could not be reached. Try again in a minute.")
    return r


def _account(http, tok):
    acct = _env("REDDIT_AD_ACCOUNT_ID", "MCHALE_REDDIT_ACCOUNT_ID")
    if acct:
        return acct
    r = _get(http, tok, "/me/ad_accounts")
    if r.status_code == 404:                      # some versions list accounts under businesses
        b = _get(http, tok, "/me/businesses")
        if b.status_code >= 400:
            _fail(b, "the business list")
        for biz in (b.json() or {}).get("data") or []:
            r = _get(http, tok, "/businesses/%s/ad_accounts" % biz.get("id"))
            if r.status_code < 400 and (r.json() or {}).get("data"):
                break
    if r.status_code >= 400:
        _fail(r, "the ad account list")
    data = (r.json() or {}).get("data") or []
    if not data:
        raise RedditError("The Reddit token can see no ad account. Set REDDIT_AD_ACCOUNT_ID, or check the token has the ads read scope.")
    return data[0].get("id")


PAGE_CAP = 50        # one report call hands back at most this many rows (the live page got exactly 50 and nothing after 15 Dec)


def _day(m):
    return str(m.get("date") or m.get("day") or "")[:10]


def _metrics(http, tok, acct, start, end):
    """Every report row for start..end. A call that comes back full may have been cut off, so that range is split in two and asked again.
    Reddit also sends the day `ends_at` falls on, so rows outside start..end are dropped: kept, the first day after a split counted twice."""
    body = {"data": {"starts_at": start + "T00:00:00Z", "ends_at": (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat() + "T00:00:00Z",
                     "fields": ["IMPRESSIONS", "CLICKS", "SPEND"], "breakdowns": ["DATE", "CAMPAIGN_ID"]}}
    try:
        r = http.post("%s/ad_accounts/%s/reports" % (API, acct), json=body,
                      headers={"Authorization": "Bearer " + tok, "User-Agent": UA}, timeout=60)
    except requests.RequestException:
        raise RedditError("Reddit could not be reached. Try again in a minute.")
    if r.status_code >= 400:
        _fail(r, "the report")
    rows = ((r.json() or {}).get("data") or {}).get("metrics") or []
    if len(rows) >= PAGE_CAP and start < end:
        a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        mid = a + (b - a) // 2
        return (_metrics(http, tok, acct, start, mid.isoformat()) +
                _metrics(http, tok, acct, (mid + dt.timedelta(days=1)).isoformat(), end))
    return [m for m in rows if start <= _day(m) <= end]


def daily(start, end, http=None):
    """([[day, impressions, clicks, spend, conversions], ...], [[day, campaign, impressions, clicks, spend, conversions], ...])"""
    http = http or requests
    tok = _access(http)
    acct = _account(http, tok)
    metrics = _metrics(http, tok, acct, start, end)
    names = {}
    c = _get(http, tok, "/ad_accounts/%s/campaigns" % acct)
    if c.status_code < 400:
        for x in (c.json() or {}).get("data") or []:
            names[str(x.get("id"))] = x.get("name")
    out, camps = {}, []
    for m in metrics:
        day = _day(m)
        o = out.setdefault(day, [day, 0, 0, 0.0, 0])
        o[1] += int(float(m.get("impressions") or 0))
        o[2] += int(float(m.get("clicks") or 0))
        sp = float(m.get("spend") or 0) / 1e6                 # Reddit reports spend in micros
        o[3] += sp
        cid = str(m.get("campaign_id") or "")
        camps.append([day, names.get(cid) or cid or "Campaign", int(float(m.get("impressions") or 0)), int(float(m.get("clicks") or 0)), round(sp, 2), 0])
    return [[d, i, c, round(s, 2), v] for d, i, c, s, v in sorted(out.values())], camps


def report(start, end, force=False, http=None):
    problem = config_problem()
    if problem:
        return {"connected": False, "problem": problem, "rows": [], "campaigns": []}
    key = (start, end)
    with _lock:
        hit = _cache.get(key)
        if hit and not force and time.time() - hit[0] < TTL_S:
            return hit[1]
    try:
        rows, camps = daily(start, end, http)
        res = {"connected": True, "problem": None, "rows": rows, "campaigns": camps, "leads_tracked": False}
    except RedditError as e:
        return {"connected": False, "problem": str(e), "rows": []}
    except Exception:
        return {"connected": False, "problem": "Reddit Ads could not be read right now.", "rows": []}
    with _lock:
        _cache[key] = (time.time(), res)
    return res

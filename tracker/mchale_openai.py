"""OpenAI (ChatGPT) Ads, read only, for McHale's weekly report: impressions, clicks, spend and conversions by day.

Key (set on the server, never in code): OPENAI_ADS_API_KEY. An Ads API key belongs to one ad account, so no account id is needed.
Built from developers.openai.com/ads (account level insights, daily). Any error from OpenAI is shown on the page as it is.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time

import requests

URL = "https://api.ads.openai.com/v1/ad_account/insights"
TTL_S = 600
CHUNK_DAYS = 31
ROW_CAP = 100                      # rows asked for in one call
NOT_CONNECTED = "OpenAI Ads is not connected yet: OPENAI_ADS_API_KEY is not set on the server."

_cache, _lock = {}, threading.Lock()


class OpenAIAdsError(RuntimeError):
    pass


def _key():
    return (os.environ.get("OPENAI_ADS_API_KEY") or "").strip()


def config_problem():
    return None if _key() else NOT_CONNECTED


def _chunks(start, end):
    a, b = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    while a <= b:
        z = min(a + dt.timedelta(days=CHUNK_DAYS - 1), b)
        yield a.isoformat(), z.isoformat()
        a = z + dt.timedelta(days=1)


def _fetch(a, b, fields, http):
    """Every row for a..b. A full answer may have been cut off, so that range is split in two and asked again."""
    params = [("aggregation_level", "campaign"), ("time_granularity", "daily"), ("limit", str(ROW_CAP)),
              ("time_ranges[]", json.dumps({"type": "date_range", "since": a, "until": b, "timezone": "America/New_York"}))]
    params += [("fields[]", f) for f in fields]
    try:
        r = http.get(URL, params=params, headers={"Authorization": "Bearer " + _key()}, timeout=45)
    except requests.RequestException:
        raise OpenAIAdsError("OpenAI Ads could not be reached. Try again in a minute.")
    if r.status_code >= 400:
        try:
            why = str(r.json())[:220]
        except Exception:
            why = (r.text or "")[:220]
        raise OpenAIAdsError("OpenAI Ads answered with an error (%s): %s" % (r.status_code, why))
    data = (r.json() or {}).get("data") or []
    if len(data) >= ROW_CAP and a < b:
        d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        mid = d0 + (d1 - d0) // 2
        return _fetch(a, mid.isoformat(), fields, http) + _fetch((mid + dt.timedelta(days=1)).isoformat(), b, fields, http)
    return data


def daily(start, end, http=None):
    """([[day, impressions, clicks, spend, conversions], ...], [[day, campaign, impressions, clicks, spend, conversions], ...])"""
    http = http or requests
    out, camps = {}, []
    for a, b in _chunks(start, end):
        try:
            data = _fetch(a, b, ["readable_time", "campaign_id", "campaign_name", "impressions", "clicks", "spend", "conversions"], http)
        except OpenAIAdsError as e:
            if "conversions" not in str(e).lower():
                raise
            data = _fetch(a, b, ["readable_time", "campaign_id", "campaign_name", "impressions", "clicks", "spend"], http)   # an account without conversion tracking
        for m in data:
            day = str(m.get("readable_time") or "")[:10]
            if not day:
                continue
            o = out.setdefault(day, [day, 0, 0, 0.0, 0.0])
            o[1] += int(float(m.get("impressions") or 0))
            o[2] += int(float(m.get("clicks") or 0))
            o[3] += float(m.get("spend") or 0)             # major currency units, not micros
            o[4] += float(m.get("conversions") or 0)
            camps.append([day, str(m.get("campaign_name") or m.get("campaign_id") or "Campaign"), int(float(m.get("impressions") or 0)),
                          int(float(m.get("clicks") or 0)), round(float(m.get("spend") or 0), 2), round(float(m.get("conversions") or 0), 2)])
    return [[d, i, c, round(s, 2), round(v, 2)] for d, i, c, s, v in sorted(out.values())], camps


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
        res = {"connected": True, "problem": None, "rows": rows, "campaigns": camps}
    except OpenAIAdsError as e:
        return {"connected": False, "problem": str(e), "rows": []}
    except Exception:
        return {"connected": False, "problem": "OpenAI Ads could not be read right now.", "rows": []}
    with _lock:
        _cache[key] = (time.time(), res)
    return res

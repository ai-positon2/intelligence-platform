"""HubSpot, read only, for McHale's MQL counts (marketing qualified leads by the day they became one).

Token (set on the server, never in code): the first one present of HUBSPOT_ACCESS_TOKEN, HUBSPOT_PRIVATE_APP_TOKEN, HUBSPOT_API_KEY,
HUBSPOT_TOKEN. Optional HUBSPOT_MQL_PROPERTY (default hs_lifecyclestage_marketingqualifiedlead_date).

Privacy: contacts are searched for that one date property only (no name, email or phone is requested), and only a count per day is kept.
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time

import requests

URL = "https://api.hubapi.com/crm/v3/objects/contacts/search"
TOKEN_NAMES = ("HUBSPOT_ACCESS_TOKEN", "HUBSPOT_PRIVATE_APP_TOKEN", "HUBSPOT_API_KEY", "HUBSPOT_TOKEN")
DEFAULT_PROP = "hs_lifecyclestage_marketingqualifiedlead_date"
PAGE = 100
MAX_PAGES = 100                    # HubSpot search returns at most 10,000 contacts
TTL_S = 600
NOT_CONNECTED = "HubSpot is not connected yet: no HubSpot token is set on the server. No MQL numbers are shown until it is."

_cache, _lock = {}, threading.Lock()


class HubSpotError(RuntimeError):
    pass


def _token():
    for n in TOKEN_NAMES:
        v = (os.environ.get(n) or "").strip()
        if v:
            return v
    return ""


def _prop():
    return (os.environ.get("HUBSPOT_MQL_PROPERTY") or DEFAULT_PROP).strip()


def config_problem():
    return None if _token() else NOT_CONNECTED


def _ms(day, end=False):
    d = dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    if end:
        d += dt.timedelta(days=1) - dt.timedelta(milliseconds=1)
    return str(int(d.timestamp() * 1000))


def counts_by_day(start, end, http=None):
    """{day: MQLs that became one that day}, from the date property only."""
    http = http or requests.post
    prop = _prop()
    body = {"filterGroups": [{"filters": [{"propertyName": prop, "operator": "GTE", "value": _ms(start)},
                                          {"propertyName": prop, "operator": "LTE", "value": _ms(end, True)}]}],
            "properties": [prop], "limit": PAGE}
    out, after = {}, None
    for _ in range(MAX_PAGES):
        if after:
            body["after"] = after
        try:
            r = http(URL, json=body, headers={"Authorization": "Bearer " + _token(), "Content-Type": "application/json"}, timeout=45)
        except requests.RequestException:
            raise HubSpotError("HubSpot could not be reached. Try again in a minute.")
        if r.status_code in (401, 403):
            raise HubSpotError("HubSpot refused the token (it needs the crm.objects.contacts.read scope).")
        if r.status_code == 429:
            raise HubSpotError("HubSpot is limiting requests right now. Try again in a few minutes.")
        if r.status_code >= 400:
            try:
                why = str((r.json() or {}).get("message") or "")[:220]
            except Exception:
                why = ""
            raise HubSpotError("HubSpot answered with an error (%s)%s" % (r.status_code, ": " + why if why else "."))
        j = r.json()
        for c in j.get("results") or []:
            v = str(((c.get("properties") or {}).get(prop)) or "")[:10]
            if v:
                out[v] = out.get(v, 0) + 1
        after = (((j.get("paging") or {}).get("next")) or {}).get("after")
        if not after:
            break
    return out


def report(start, end, force=False, http=None, now=None):
    """{connected, problem, days: {day: count}}. Never raises."""
    problem = config_problem()
    if problem:
        return {"connected": False, "problem": problem}
    now = now or time.time()
    with _lock:
        hit = _cache.get((start, end))
        if hit and not force and now - hit[0] < TTL_S:
            return hit[1]
    try:
        out = {"connected": True, "problem": None, "days": counts_by_day(start, end, http)}
    except HubSpotError as e:
        return {"connected": False, "problem": str(e)}
    with _lock:
        _cache[(start, end)] = (now, out)
    return out

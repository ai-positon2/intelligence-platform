"""Inspire Aesthetics performance dashboard: Google Ads (spend, impressions, clicks) and the Liine leads sheet (calls, forms, online
bookings, opportunities), for the group's eight practices. Read only; counts only.

One payload, summed in the browser by week and by month (the deck's slides 3, 4 and 5 for every practice):

  accounts: [{key, name}]            the practices, in the deck's order
  google:   {connected, problem, notes: {key: why}, rows: [[account key, kind, day, impressions, clicks, cost], ...]}
            kind "g" = every campaign except Local Services, "l" = Local Services (LSA) campaigns
  liine:    tracker/inspire_liine.report(): rows (calls, forms, online bookings) and lsa (the Local Services leads), counts only

A source that is not connected or fails comes back as {"connected": False, "problem": "..."}; no number is ever made up.
"""
from __future__ import annotations

import datetime as dt
import logging
import re

from . import inspire_liine as liine

log = logging.getLogger(__name__)

WINDOW_DAYS = 365                  # how far back the page's date range can reach
GOOGLE_NOT_CONNECTED = "Google Ads is not connected for Inspire Aesthetics."


def window(today=None, days=WINDOW_DAYS):
    end = today or dt.date.today()
    return (end - dt.timedelta(days=days - 1)).isoformat(), end.isoformat()


def _same(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().lower()


def collapse(parsed, key, lsa_campaigns=None):
    """Campaign-by-day rows to one row per day and kind: [key, kind, day, impressions, clicks, cost].

    lsa_campaigns: the campaign names the Data Dump's "LSA Spends" tab lists (None when that tab is not there). The same campaign read
    from Google Ads is left out altogether, and so is every Local Services campaign: the tab is where Local Services traffic and cost come
    from, so Google Ads must neither count them in the search numbers nor count them a second time as Local Services."""
    camps, days = parsed["campaigns"], parsed["days"]
    own = {_same(n) for n in (lsa_campaigns or [])}
    agg = {}
    for r in parsed["rows"]:
        is_lsa = str(camps[r[0]].get("type") or "").upper() == "LOCAL_SERVICES"
        if lsa_campaigns is not None and (is_lsa or _same(camps[r[0]].get("name")) in own):
            continue
        kind = "l" if is_lsa else "g"
        a = agg.setdefault((kind, days[r[1]]), [0, 0, 0.0])
        a[0] += int(r[2] or 0)
        a[1] += int(r[3] or 0)
        a[2] += float(r[4] or 0)
    return [[key, k, d, v[0], v[1], round(v[2], 2)] for (k, d), v in sorted(agg.items(), key=lambda kv: (kv[0][1], kv[0][0])) if v[0] or v[1] or v[2]]


def resolve_accounts(cfg, store=None):
    """{practice key: Google Ads customer id}: the configured ids (the group's eight accounts), named by Google Ads itself."""
    from . import paid_gads as g, paid_store
    allowed = {re.sub(r"\D", "", str(i)) for i in cfg.get("google_ids", [])}
    named = {}
    for a in g.list_accounts(store or paid_store):
        if a["id"] in allowed:
            key = liine.account_of(a["name"])
            if key and key not in named:
                named[key] = a["id"]
    return named


def google(cfg, start, end, force=False, store=None, lsa_campaigns=None):
    from . import paid_gads as g, paid_store
    store = store or paid_store
    problem = g.config_problem()
    if problem:
        return {"connected": False, "problem": problem}
    try:
        ids = resolve_accounts(cfg, store)
    except Exception as e:                               # the platform's own errors carry a message fit for the page
        log.warning("inspire: google accounts not listed (%s)", e)
        return {"connected": False, "problem": str(e) if isinstance(e, g.AdsError) else "Google Ads could not be read right now. Try again in a minute."}
    notes, rows = {}, []

    def one(a):
        cid = ids.get(a["key"])
        if not cid:
            notes[a["key"]] = "No Google Ads account named %s was found." % a["name"]
            return []
        try:
            return collapse(g.campaign_days(store, cid, start, end, force=force), a["key"], lsa_campaigns)
        except Exception as e:
            log.warning("inspire: google read failed for %s (%s)", a["key"], e)
            notes[a["key"]] = str(e) if isinstance(e, g.AdsError) else "Google Ads could not be read for this practice right now."
            return []

    for part in g._par([lambda a=a: one(a) for a in liine.ACCOUNTS]):
        rows += part
    if len(notes) == len(liine.ACCOUNTS):
        return {"connected": False, "problem": next(iter(notes.values()))}
    return {"connected": True, "problem": None, "notes": notes, "rows": rows}


def payload(cfg, force=False, today=None):
    start, end = window(today)
    sheet = liine.report(force=force)                       # first: it names the Local Services campaigns Google Ads must not count again
    names = sheet.get("lsa_campaigns") if sheet.get("connected") and sheet.get("lsa_spend_read") else None
    return {"start": start, "end": end,
            "accounts": [{"key": a["key"], "name": a["name"]} for a in liine.ACCOUNTS],
            "categories": liine.CATEGORIES,
            "google": google(cfg, start, end, force, lsa_campaigns=names),
            "liine": sheet}

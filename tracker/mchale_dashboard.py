"""McHale Landscaping performance dashboard: one payload from Google Ads, Meta Ads and WhatConverts (all read only).

Each source answers on its own. One that is not connected or fails comes back as {"connected": False, "problem": "..."} and the page
says so; no number is ever made up. The browser filters the dates, platform and campaign itself, so the payload carries daily rows:

  google / meta: {campaigns: [{id, name, status, type}], days: [...], rows: [[campaign index, day index, impressions, clicks, cost,
                  conversions, conversion value], ...]}   (conversions on Meta are its lead results)
  whatconverts : tracker/mchale_whatconverts.report(): counts only, never a lead's name, phone or email.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re

from . import mchale_reddit as reddit
from . import mchale_whatconverts as wc

log = logging.getLogger(__name__)

WINDOW_DAYS = 180
GOOGLE_NOT_CONNECTED = "Google Ads is not connected for McHale."
META_NONE = "No Meta ad account is set up for McHale yet."


def window(today=None, days=WINDOW_DAYS):
    end = today or dt.date.today()
    return (end - dt.timedelta(days=days - 1)).isoformat(), end.isoformat()


def _slim(parsed):
    """Keep what the page draws: campaign names, days and the first five numbers of every row."""
    return {"connected": True, "problem": None,
            "campaigns": [{"id": c["id"], "name": c["name"], "status": c.get("status", ""), "type": c.get("type", "")} for c in parsed["campaigns"]],
            "days": parsed["days"], "rows": [r[:7] for r in parsed["rows"]]}


def _off(problem):
    return {"connected": False, "problem": problem}


def google(cfg, start, end, force=False, store=None):
    from . import paid_gads as g, paid_store
    cid = re.sub(r"\D", "", str(cfg.get("google") or ""))
    if not cid:
        return _off(GOOGLE_NOT_CONNECTED)
    problem = g.config_problem()
    if problem:
        return _off(problem)
    try:
        return _slim(g.campaign_days(store or paid_store, cid, start, end, force=force))
    except Exception as e:                       # the platform's own errors carry a message fit for the page
        log.warning("mchale: google read failed (%s)", e)
        return _off(str(e) if isinstance(e, g.AdsError) else "Google Ads could not be read right now. Try again in a minute.")


def meta_account(cfg, store=None):
    """The Meta ad account: MCHALE_META_ACCOUNT_ID when set, else the one account whose name says McHale. None when neither."""
    from . import paid_meta as m, paid_store
    fixed = m.norm_id(os.environ.get(cfg.get("meta_env") or "MCHALE_META_ACCOUNT_ID") or cfg.get("meta") or "")
    accounts = m.list_accounts(store or paid_store)
    if fixed:
        return next((a for a in accounts if a["id"] == fixed), {"id": fixed, "currency": "USD"})
    hits = [a for a in accounts if (cfg.get("meta_name") or "mchale") in a["name"].lower()]
    return hits[0] if len(hits) == 1 else None


def meta(cfg, start, end, force=False, store=None):
    from . import paid_meta as m, paid_store
    problem = m.config_problem()
    if problem:
        return _off(problem)
    try:
        acct = meta_account(cfg, store)
        if not acct:
            return _off(META_NONE)
        return _slim(m.campaign_days(store or paid_store, acct["id"], start, end, currency=acct.get("currency") or "USD", force=force))
    except Exception as e:
        log.warning("mchale: meta read failed (%s)", e)
        return _off(str(e) if isinstance(e, m.AdsError) else "Meta Ads could not be read right now. Try again in a minute.")


# ── Design & Build and Landscaping, from the ad groups and asset groups of the Non-Brand and Performance Max campaigns ─────────────
def campaign_type(name, channel):
    n, c = (name or "").lower(), str(channel or "").upper()
    if re.search(r"non[\s_-]?brand", n):
        return "Non-Brand"
    if "brand" in n:
        return "Brand"
    if "PERFORMANCE_MAX" in c or re.search(r"pmax|performance max", n):
        return "Performance Max"
    if "DEMAND_GEN" in c or re.search(r"demand ?gen", n):
        return "Demand Gen"
    return "Search" if "SEARCH" in c else "Other"


def service_line(name):
    n = (name or "").lower()
    if re.search(r"design|build|hardscape|patio|outdoor living|pool", n):
        return "Design & Build"
    if re.search(r"landscap|lawn|maintenance|garden|tree|irrigation", n):
        return "Landscaping"
    return "Other"


GAQL_AD_GROUPS = ("SELECT campaign.name, campaign.advertising_channel_type, ad_group.name, segments.date, metrics.impressions, metrics.clicks, "
                  "metrics.cost_micros, metrics.conversions FROM ad_group WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.impressions > 0")
GAQL_ASSET_GROUPS = ("SELECT campaign.name, campaign.advertising_channel_type, asset_group.name, segments.date, metrics.impressions, metrics.clicks, "
                     "metrics.cost_micros, metrics.conversions FROM asset_group WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.impressions > 0")


def service_rows(raw, group_key):
    """[[day, service line, impressions, clicks, cost, conversions], ...], only Non-Brand and Performance Max campaigns."""
    out = []
    for r in raw:
        c, g, m = r.get("campaign") or {}, r.get(group_key) or {}, r.get("metrics") or {}
        if campaign_type(c.get("name"), c.get("advertisingChannelType")) not in ("Non-Brand", "Performance Max"):
            continue
        line = service_line(g.get("name")) if service_line(g.get("name")) != "Other" else service_line(c.get("name"))
        out.append([(r.get("segments") or {}).get("date"), line, int(float(m.get("impressions") or 0)), int(float(m.get("clicks") or 0)),
                    round(float(m.get("costMicros") or 0) / 1e6, 2), round(float(m.get("conversions") or 0), 2)])
    return out


def google_lines(cfg, start, end, store=None, search=None):
    from . import paid_gads as g, paid_store
    cid = re.sub(r"\D", "", str(cfg.get("google") or ""))
    problem = g.config_problem() if not search else None
    if not cid or problem:
        return _off(problem or GOOGLE_NOT_CONNECTED)
    search = search or (lambda q: g.search(cid, q, store or paid_store))
    rows = []
    try:
        rows += service_rows(search(GAQL_AD_GROUPS % (start, end)), "adGroup")
    except Exception as e:
        log.warning("mchale: ad group read failed (%s)", e)
        return _off(str(e) if isinstance(e, g.AdsError) else "Google Ads ad groups could not be read right now.")
    try:
        rows += service_rows(search(GAQL_ASSET_GROUPS % (start, end)), "assetGroup")
    except Exception as e:                        # an account with no Performance Max has no asset groups: the ad groups still stand
        log.info("mchale: asset groups not read (%s)", e)
    return {"connected": True, "problem": None, "rows": rows}


GAQL_MQL_CAMPAIGNS = ("SELECT campaign.name, campaign.status, campaign.advertising_channel_type, segments.date, segments.conversion_action_name, metrics.conversions "
                      "FROM campaign WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.conversions > 0")
GAQL_MQL_AD_GROUPS = ("SELECT campaign.name, campaign.advertising_channel_type, ad_group.name, segments.date, segments.conversion_action_name, metrics.conversions "
                      "FROM ad_group WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.conversions > 0")
GAQL_MQL_ASSET_GROUPS = ("SELECT campaign.name, campaign.advertising_channel_type, asset_group.name, segments.date, segments.conversion_action_name, metrics.conversions "
                         "FROM asset_group WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.conversions > 0")


def _is_mql(raw):
    return bool(re.search(r"\bmqls?\b|marketing qualified", str((raw.get("segments") or {}).get("conversionActionName") or ""), re.I))


def mql_rows(raw, group_key=None):
    """Campaign level: [day, campaign name, status, channel, MQLs]. With a group key: [day, service line, MQLs] for Non-Brand and Performance Max."""
    out = []
    for r in raw:
        if not _is_mql(r):
            continue
        c, m = r.get("campaign") or {}, r.get("metrics") or {}
        day, n = (r.get("segments") or {}).get("date"), round(float(m.get("conversions") or 0), 2)
        if group_key is None:
            out.append([day, c.get("name"), c.get("status"), c.get("advertisingChannelType"), n])
            continue
        if campaign_type(c.get("name"), c.get("advertisingChannelType")) not in ("Non-Brand", "Performance Max"):
            continue
        g = (r.get(group_key) or {}).get("name")
        out.append([day, service_line(g) if service_line(g) != "Other" else service_line(c.get("name")), n])
    return out


def google_mql(cfg, start, end, store=None, search=None):
    """MQLs from Google's own conversion action named MQL (a custom conversion column), by day, campaign and service line."""
    from . import paid_gads as g, paid_store
    cid = re.sub(r"\D", "", str(cfg.get("google") or ""))
    problem = g.config_problem() if not search else None
    if not cid or problem:
        return _off(problem or GOOGLE_NOT_CONNECTED)
    search = search or (lambda q: g.search(cid, q, store or paid_store))
    try:
        camp = mql_rows(search(GAQL_MQL_CAMPAIGNS % (start, end)))
    except Exception as e:
        log.warning("mchale: mql read failed (%s)", e)
        return _off(str(e) if isinstance(e, g.AdsError) else "Google Ads MQLs could not be read right now.")
    lines = []
    for q, k in ((GAQL_MQL_AD_GROUPS, "adGroup"), (GAQL_MQL_ASSET_GROUPS, "assetGroup")):
        try:
            lines += mql_rows(search(q % (start, end)), k)
        except Exception as e:
            log.info("mchale: mql lines not read (%s)", e)
    return {"connected": True, "problem": None, "campaigns": camp, "lines": lines}


def payload(cfg, force=False, today=None):
    start, end = window(today)
    return {"start": start, "end": end, "google": google(cfg, start, end, force), "meta": meta(cfg, start, end, force),
            "google_lines": google_lines(cfg, start, end), "whatconverts": wc.report(start, end, force=force),
            "google_mql": google_mql(cfg, start, end),
            "reddit": reddit.report(start, end, force=force),
            "openai": _off("OpenAI Ads is not connected: the only OpenAI variable on the server is the model key (OPENAI_API_KEY), which cannot read ad reporting. An OpenAI ads account key is needed.")}

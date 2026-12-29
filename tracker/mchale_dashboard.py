"""McHale Landscaping performance dashboard: one payload from Google Ads, Meta Ads and WhatConverts (all read only).

Each source answers on its own. One that is not connected or fails comes back as {"connected": False, "problem": "..."} and the page
says so; no number is ever made up. The browser filters the dates, platform and campaign itself, so the payload carries daily rows:

  google / meta: {campaigns: [{id, name, status, type}], days: [...], rows: [[campaign index, day index, impressions, clicks, cost,
                  conversions, conversion value], ...]}   (conversions are leads: on Meta its own lead events only, on Google without the
                  MQLs and later sales stages, which are the same people counted again; google_leads_only says whether that could be done)
  whatconverts : tracker/mchale_whatconverts.report(): counts only, never a lead's name, phone or email.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor

from . import mchale_openai as openai_ads
from . import mchale_reddit as reddit
from . import mchale_whatconverts as wc

log = logging.getLogger(__name__)

WINDOW_DAYS = 180
GOOGLE_NOT_CONNECTED = "Google Ads is not connected for McHale."
META_NONE = "No Meta ad account is set up for McHale yet."


def window(today=None, days=WINDOW_DAYS):
    end = today or dt.datetime.now(wc.TZ).date()          # the accounts' own day: in UTC a new day (and week) would start on the evening before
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
        return _slim(m.campaign_days(store or paid_store, acct["id"], start, end, currency=acct.get("currency") or "USD", force=force, strict_leads=True))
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
    if "evergreen" in n:                          # campaigns for the whole company, not one service
        return "Evergreen"
    return "Other"


GAQL_AD_GROUPS = ("SELECT campaign.name, campaign.advertising_channel_type, ad_group.name, segments.date, metrics.impressions, metrics.clicks, "
                  "metrics.cost_micros, metrics.conversions FROM ad_group WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.impressions > 0")
GAQL_ASSET_GROUPS = ("SELECT campaign.name, campaign.advertising_channel_type, asset_group.name, segments.date, metrics.impressions, metrics.clicks, "
                     "metrics.cost_micros, metrics.conversions FROM asset_group WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.impressions > 0")


def _line(group, campaign):
    """The service line of an ad group or asset group: a real service in its own name first, else what its campaign's name says."""
    own = service_line(group)
    return own if own not in ("Other", "Evergreen") else service_line(campaign) if service_line(campaign) != "Other" else own


def service_rows(raw, group_key):
    """[[day, service line, impressions, clicks, cost, conversions], ...], only Non-Brand and Performance Max campaigns."""
    out = []
    for r in raw:
        c, g, m = r.get("campaign") or {}, r.get(group_key) or {}, r.get("metrics") or {}
        if campaign_type(c.get("name"), c.get("advertisingChannelType")) not in ("Non-Brand", "Performance Max"):
            continue
        out.append([(r.get("segments") or {}).get("date"), _line(g.get("name"), c.get("name")), int(float(m.get("impressions") or 0)), int(float(m.get("clicks") or 0)),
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


MQL = re.compile(r"\bmqls?\b|marketing qualified", re.I)
# A lead's later steps, which Google counts as conversions of their own (HubSpot sends them back): the person is already in the leads.
STAGES = re.compile(MQL.pattern + r"|\bsqls?\b|sales qualified|\bopportunit(?:y|ies)\b|\bhubspot\b.*\bcustomers?\b", re.I)


def _action(raw):
    return str((raw.get("segments") or {}).get("conversionActionName") or "")


def mql_rows(raw, group_key=None, match=MQL):
    """Campaign level: [day, campaign name, status, channel, MQLs]. With a group key: [day, service line, MQLs] for Non-Brand and Performance Max.
    `match` picks the conversion actions by name."""
    out = []
    for r in raw:
        if not match.search(_action(r)):
            continue
        c, m = r.get("campaign") or {}, r.get("metrics") or {}
        day, n = (r.get("segments") or {}).get("date"), round(float(m.get("conversions") or 0), 2)
        if group_key is None:
            out.append([day, c.get("name"), c.get("status"), c.get("advertisingChannelType"), n])
            continue
        if campaign_type(c.get("name"), c.get("advertisingChannelType")) not in ("Non-Brand", "Performance Max"):
            continue
        g = (r.get(group_key) or {}).get("name")
        out.append([day, _line(g, c.get("name")), n])
    return out


def take_out(rows, stages, key, col):
    """Subtract stage conversions ([key, count] pairs) from the conversions in column `col` of the rows with the same key, never below zero."""
    left = {}
    for k, n in stages:
        left[k] = left.get(k, 0) + n
    for r in rows:
        k = key(r)
        if left.get(k) and r[col]:
            off = min(r[col], left[k])
            r[col], left[k] = round(r[col] - off, 2), left[k] - off


def leads_only(google_part, lines_part, mql_part):
    """Take the MQLs and later stages out of the Google conversions, in place, so a person counts once. True when it could be done everywhere."""
    st = mql_part.pop("stages", None)
    if not st:
        return False
    if google_part.get("connected"):
        c, d = google_part["campaigns"], google_part["days"]
        take_out(google_part["rows"], [((r[0], r[1]), r[4]) for r in st["campaigns"]], lambda r: (d[r[1]], c[r[0]]["name"]), 5)
    if lines_part.get("connected"):
        take_out(lines_part["rows"], [((r[0], r[1]), r[2]) for r in st["lines"]], lambda r: (r[0], r[1]), 5)
    return st["complete"]


def google_mql(cfg, start, end, store=None, search=None):
    """MQLs from Google's own conversion action named MQL (a custom conversion column), by day, campaign and service line."""
    from . import paid_gads as g, paid_store
    cid = re.sub(r"\D", "", str(cfg.get("google") or ""))
    problem = g.config_problem() if not search else None
    if not cid or problem:
        return _off(problem or GOOGLE_NOT_CONNECTED)
    search = search or (lambda q: g.search(cid, q, store or paid_store))
    try:
        raw = search(GAQL_MQL_CAMPAIGNS % (start, end))
        camp = mql_rows(raw)
        stages = {"campaigns": mql_rows(raw, match=STAGES), "lines": [], "complete": True}
    except Exception as e:
        log.warning("mchale: mql read failed (%s)", e)
        return _off(str(e) if isinstance(e, g.AdsError) else "Google Ads MQLs could not be read right now.")
    lines = []
    for q, k in ((GAQL_MQL_AD_GROUPS, "adGroup"), (GAQL_MQL_ASSET_GROUPS, "assetGroup")):
        try:
            raw = search(q % (start, end))
            lines += mql_rows(raw, k)
            stages["lines"] += mql_rows(raw, k, STAGES)
        except Exception as e:
            stages["complete"] = False
            log.info("mchale: mql lines not read (%s)", e)
    return {"connected": True, "problem": None, "campaigns": camp, "lines": lines, "stages": stages}


def payload(cfg, force=False, today=None):
    start, end = window(today)
    jobs = {"google": lambda: google(cfg, start, end, force), "meta": lambda: meta(cfg, start, end, force),
            "google_lines": lambda: google_lines(cfg, start, end), "whatconverts": lambda: wc.report(start, end, force=force),
            "google_mql": lambda: google_mql(cfg, start, end), "reddit": lambda: reddit.report(start, end, force=force),
            "openai": lambda: openai_ads.report(start, end, force=force)}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:          # each source answers on its own, so they are asked together
        asked = {k: pool.submit(f) for k, f in jobs.items()}
        out = {k: f.result() for k, f in asked.items()}
    out["google_leads_only"] = leads_only(out["google"], out["google_lines"], out["google_mql"])
    return dict(out, start=start, end=end)

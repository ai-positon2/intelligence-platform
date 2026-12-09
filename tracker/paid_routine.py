"""Paid Marketing Agents: Routine Checks, the canned sweep for one Google Ads account.

One click runs the standard distribution-and-return reports the catalog (tracker/paid_routine_catalog.py) promises, each with its flags:

    country      spend and conversions by country (Geo Performance's read), against the home country when one is given
    state        by state or region
    ctype        by campaign type (Brand, Non Brand, Performance Max, ...)
    campaign     every campaign with spend
    placements   where Performance Max ran, by share of impressions
    terms        search terms that cost money and did not convert (for negatives; cost and conversions only)

A section that cannot be read says why and never stops the others. Nothing is changed in the account. The arithmetic is here, the page only draws.
"""
from __future__ import annotations

import datetime as dt

from . import paid_geo
from . import paid_gads_segments as gads
from . import paid_segments as seg

BadRequest = seg.BadRequest

SECTIONS = [("country", "Country"), ("state", "State or region"), ("ctype", "Campaign type"), ("campaign", "Campaign"),
            ("placements", "Performance Max placements"), ("terms", "Search terms")]

# the thresholds the catalog publishes
HOME_OUTSIDE = 0.20
COUNTRY_NO_CONV = 0.10
STATE_NO_CONV = 0.05
TYPE_NO_CONV = 0.15
CAMPAIGN_NO_CONV, CAMPAIGN_NO_CONV_HIGH = 0.05, 0.10
CPA_TYPE = 2.0
CPA_CAMPAIGN = 2.5
APP_SHARE, ONE_PLACEMENT = 0.25, 0.20
TERMS_WASTE, TERMS_WASTE_HIGH = 0.15, 0.30
TERM_ROWS = 25

_ALIAS = {"us": "united states", "usa": "united states", "uk": "united kingdom", "gb": "united kingdom", "ca": "canada", "au": "australia",
          "in": "india", "nz": "new zealand", "ie": "ireland", "de": "germany", "fr": "france", "ae": "united arab emirates"}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _div(a, b):
    return None if not b else a / b


def _pct(v):
    return "n/a" if v is None else "%d%%" % round(v * 100)


def _money(v, cur):
    return "%s%s" % ("$" if cur == "USD" else cur + " ", format(round(v), ","))


def finding(level, text):
    return {"level": level, "text": text}


def _row(label, m, total_cost, total_conv, extra=None):
    cost, conv = _num(m.get("cost")), _num(m.get("conversions", m.get("conv")))
    out = {"label": label, "cost": round(cost, 2), "conversions": round(conv, 2),
           "pctCost": _div(cost, total_cost), "pctConv": _div(conv, total_conv),
           "cpa": None if conv <= 0 else round(cost / conv, 2)}
    out.update(extra or {})
    return out


def _wanted_home(home):
    h = str(home or "").strip().lower()
    return _ALIAS.get(h, h)


# ── The six reads → sections ────────────────────────────────────────────────

def _geo_rows(report):
    view = (report.get("views") or {}).get(paid_geo.ALL) or {}
    return view.get("rows") or [], (view.get("total") or {})


def country_section(report, home, cur):
    rows, total = _geo_rows(report)
    cost, conv = _num(total.get("cost")), _num(total.get("conversions"))
    out = [_row(r["label"], r, cost, conv) for r in rows]
    f = []
    if len(out) >= 2 and cost > 0:
        top = out[0]
        want = _wanted_home(home)
        if want:
            homes = [r for r in out if r["label"].lower() == want]
            outside = sum(r["cost"] for r in out if r["label"].lower() != want) / cost
            if not homes:
                f.append(finding("high", "No spend was recorded in %s, the home country, while %d other countries took spend." % (home, len(out))))
            elif top["label"].lower() != want:
                f.append(finding("high", "%s is the biggest spender with %s of the spend, ahead of %s (%s). Home country is %s." % (
                    top["label"], _pct(top["pctCost"]), homes[0]["label"], _pct(homes[0]["pctCost"]), home)))
            if homes and outside >= HOME_OUTSIDE:
                f.append(finding("high" if outside >= 0.5 else "medium", "%s of the spend (%s) is outside %s." % (_pct(outside), _money(outside * cost, cur), home)))
        else:
            best = max(out, key=lambda r: r["conversions"])
            if best["label"] != top["label"] and best["conversions"] > 0:
                f.append(finding("medium", "%s spends the most (%s) but %s converts the most (%s of conversions). Give a home country to check this against it." % (
                    top["label"], _pct(top["pctCost"]), best["label"], _pct(best["pctConv"]))))
        for r in out:
            if (r["pctCost"] or 0) >= COUNTRY_NO_CONV and r["conversions"] <= 0:
                f.append(finding("high", "%s took %s of the spend (%s) with no conversions." % (r["label"], _pct(r["pctCost"]), _money(r["cost"], cur))))
    elif len(out) == 1:
        f.append(finding("info", "All the spend is in %s." % out[0]["label"]))
    return {"rows": out, "findings": f, "totals": {"cost": cost, "conversions": conv}, "coverage": (report.get("views") or {}).get(paid_geo.ALL, {}).get("coverage")}


def state_section(report, cur):
    rows, total = _geo_rows(report)
    cost, conv = _num(total.get("cost")), _num(total.get("conversions"))
    out = [_row(r["label"], r, cost, conv) for r in rows]
    f = []
    avg = _div(cost, conv)
    for r in out:
        if (r["pctCost"] or 0) >= STATE_NO_CONV and r["conversions"] <= 0:
            f.append(finding("medium", "%s took %s of the spend (%s) with no conversions." % (r["label"], _pct(r["pctCost"]), _money(r["cost"], cur))))
        elif avg and r["cpa"] and (r["pctCost"] or 0) >= STATE_NO_CONV and r["cpa"] >= CPA_TYPE * avg:
            f.append(finding("medium", "%s costs %s a conversion, %.1f times the account's %s." % (r["label"], _money(r["cpa"], cur), r["cpa"] / avg, _money(avg, cur))))
    if not out:
        f.append(finding("info", "Google reported no state or region spend for these dates."))
    return {"rows": out, "findings": f, "totals": {"cost": cost, "conversions": conv}}


_CAMP_GAQL = ("SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type, metrics.impressions, metrics.clicks, "
              "metrics.cost_micros, metrics.conversions, metrics.conversions_value FROM campaign WHERE segments.date BETWEEN '%s' AND '%s'")


def read_campaigns(rows):
    out = {}
    for r in rows:
        c, m = r.get("campaign") or {}, r.get("metrics") or {}
        cost = _num(m.get("costMicros")) / 1e6
        conv = _num(m.get("conversions"))
        if cost <= 0 and conv <= 0:
            continue
        cid = str(c.get("id") or c.get("name") or "")
        d = out.setdefault(cid, {"name": c.get("name") or cid, "status": c.get("status") or "", "type": seg.campaign_type(c.get("name"), c.get("advertisingChannelType")),
                                 "cost": 0.0, "conversions": 0.0})
        d["cost"] += cost
        d["conversions"] += conv
    return list(out.values())


def ctype_section(camps, cur):
    by = {}
    for c in camps:
        t = by.setdefault(c["type"], {"cost": 0.0, "conversions": 0.0})
        t["cost"] += c["cost"]
        t["conversions"] += c["conversions"]
    cost, conv = sum(t["cost"] for t in by.values()), sum(t["conversions"] for t in by.values())
    out = sorted((_row(k, v, cost, conv) for k, v in by.items()), key=lambda r: -r["cost"])
    avg = _div(cost, conv)
    f = []
    for r in out:
        if (r["pctCost"] or 0) >= TYPE_NO_CONV and r["conversions"] <= 0:
            f.append(finding("high", "%s took %s of the spend (%s) with no conversions." % (r["label"], _pct(r["pctCost"]), _money(r["cost"], cur))))
        elif avg and r["cpa"] and (r["pctCost"] or 0) >= 0.05 and r["cpa"] >= CPA_TYPE * avg:
            f.append(finding("medium", "%s costs %s a conversion, %.1f times the account's %s." % (r["label"], _money(r["cpa"], cur), r["cpa"] / avg, _money(avg, cur))))
    return {"rows": out, "findings": f, "totals": {"cost": cost, "conversions": conv}}


def campaign_section(camps, cur):
    cost, conv = sum(c["cost"] for c in camps), sum(c["conversions"] for c in camps)
    out = sorted((_row(c["name"], c, cost, conv, {"type": c["type"], "status": c["status"].title() if c["status"] else ""}) for c in camps), key=lambda r: -r["cost"])
    avg = _div(cost, conv)
    f = []
    for r in out:
        share = r["pctCost"] or 0
        if share >= CAMPAIGN_NO_CONV and r["conversions"] <= 0:
            f.append(finding("high" if share >= CAMPAIGN_NO_CONV_HIGH else "medium", "%s took %s of the spend (%s) with no conversions." % (r["label"], _pct(share), _money(r["cost"], cur))))
        elif avg and r["cpa"] and share >= CAMPAIGN_NO_CONV and r["cpa"] >= CPA_CAMPAIGN * avg:
            f.append(finding("medium", "%s costs %s a conversion, %.1f times the account's %s." % (r["label"], _money(r["cpa"], cur), r["cpa"] / avg, _money(avg, cur))))
    return {"rows": out, "findings": f, "totals": {"cost": cost, "conversions": conv}}


_PLACE_GAQL = ("SELECT performance_max_placement_view.display_name, performance_max_placement_view.placement, "
               "performance_max_placement_view.placement_type, campaign.name, metrics.impressions FROM performance_max_placement_view "
               "WHERE segments.date BETWEEN '%s' AND '%s'")
_PLACE_TYPE = {"WEBSITE": "Website", "MOBILE_APPLICATION": "Mobile app", "YOUTUBE_VIDEO": "YouTube video", "YOUTUBE_CHANNEL": "YouTube channel",
               "GOOGLE_PRODUCTS": "Google products"}


def placements_section(api_rows):
    by, kinds = {}, {}
    for r in api_rows:
        v, m = r.get("performanceMaxPlacementView") or {}, r.get("metrics") or {}
        imp = _num(m.get("impressions"))
        if imp <= 0:
            continue
        name = v.get("displayName") or v.get("placement") or "Unknown"
        kind = _PLACE_TYPE.get(str(v.get("placementType") or ""), str(v.get("placementType") or "Other").replace("_", " ").title())
        d = by.setdefault((name, kind), 0.0)
        by[(name, kind)] = d + imp
        kinds[kind] = kinds.get(kind, 0.0) + imp
    total = sum(by.values())
    rows = [{"label": n, "kind": k, "impressions": int(i), "pctImpressions": _div(i, total)} for (n, k), i in sorted(by.items(), key=lambda p: -p[1])[:50]]
    f = []
    apps = kinds.get("Mobile app", 0.0)
    if total and apps / total >= APP_SHARE:
        f.append(finding("medium", "Mobile apps hold %s of the Performance Max impressions." % _pct(apps / total)))
    if rows and (rows[0]["pctImpressions"] or 0) >= ONE_PLACEMENT:
        f.append(finding("medium", "%s alone holds %s of the impressions." % (rows[0]["label"], _pct(rows[0]["pctImpressions"]))))
    if not rows:
        f.append(finding("info", "No Performance Max placement impressions for these dates (the account may not run Performance Max)."))
    return {"rows": rows, "findings": f, "totals": {"impressions": int(total)}, "kinds": [{"label": k, "pctImpressions": _div(v, total)} for k, v in sorted(kinds.items(), key=lambda p: -p[1])]}


_TERMS_GAQL = ("SELECT campaign.name, search_term_view.search_term, metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions "
               "FROM search_term_view WHERE segments.date BETWEEN '%s' AND '%s' AND metrics.cost_micros > 0 ORDER BY metrics.cost_micros DESC LIMIT 1000")


def terms_section(api_rows, cur):
    terms = {}
    for r in api_rows:
        m = r.get("metrics") or {}
        t = (r.get("searchTermView") or {}).get("searchTerm") or ""
        if not t:
            continue
        d = terms.setdefault(t.lower(), {"label": t, "cost": 0.0, "clicks": 0.0, "conversions": 0.0, "campaign": (r.get("campaign") or {}).get("name") or ""})
        d["cost"] += _num(m.get("costMicros")) / 1e6
        d["clicks"] += _num(m.get("clicks"))
        d["conversions"] += _num(m.get("conversions"))
    cost = sum(t["cost"] for t in terms.values())
    wasted = [t for t in terms.values() if t["conversions"] <= 0]
    waste = sum(t["cost"] for t in wasted)
    wasted.sort(key=lambda t: -t["cost"])
    rows = [{"label": t["label"], "campaign": t["campaign"], "cost": round(t["cost"], 2), "clicks": int(t["clicks"]), "conversions": 0.0,
             "pctCost": _div(t["cost"], cost)} for t in wasted[:TERM_ROWS]]
    share = _div(waste, cost)
    f = []
    if share is not None and share >= TERMS_WASTE:
        f.append(finding("high" if share >= TERMS_WASTE_HIGH else "medium", "Search terms with no conversions took %s of the search term spend (%s of %s). The top ones are candidates for negatives." % (
            _pct(share), _money(waste, cur), _money(cost, cur))))
    if not terms:
        f.append(finding("info", "No search term spend for these dates."))
    capped = len(api_rows) >= 1000
    return {"rows": rows, "findings": f, "totals": {"cost": cost, "wasted": waste, "wastedShare": share, "terms": len(terms)},
            "note": "Cost and conversions only, no return per term. The 1,000 most expensive terms were read; terms below that are not counted." if capped else
                    "Cost and conversions only, no return per term. Shows the %d most expensive terms with no conversions." % TERM_ROWS}


# ── The sweep ───────────────────────────────────────────────────────────────

def _guard(fn):
    """A section's {error} instead of a raised error, so one failed read leaves the others."""
    try:
        return fn()
    except (gads.GadsError, BadRequest) as e:
        return {"error": str(getattr(e, "detail", e)), "rows": [], "findings": []}


def sweep_for(account_id, *, start=None, end=None, home=None, only=None, accounts_fn=None, groups_fn=None, search_fn=None, geo_fn=None,
              store=None, now=None, force=False, today=None):
    """The sweep for one Google Ads account over a range (default the last 30 complete days). `only` is a list of section keys."""
    from . import paid_store
    store = store or paid_store
    if not start or not end:
        day = today or dt.date.today()
        end = (day - dt.timedelta(days=1)).isoformat()
        start = (day - dt.timedelta(days=30)).isoformat()
    s, e = seg.parse_range(start, end)
    account = seg.resolve_target(account_id, accounts_fn=accounts_fn, groups_fn=groups_fn)
    if account.get("members"):
        raise BadRequest("Run the sweep on one account at a time: pick an account, not an MCC.")
    cur = account.get("currency") or "USD"
    keys = [k for k, _l in SECTIONS if not only or k in only]
    search = search_fn or gads.search
    kw = dict(accounts_fn=accounts_fn, groups_fn=groups_fn, search_fn=search_fn, geo_fn=geo_fn, store=store, now=now, force=force)
    out = {}

    def geo(level):
        return paid_geo.report_for(account["id"], level, s.isoformat(), e.isoformat(), **kw)
    if "country" in keys:
        out["country"] = _guard(lambda: country_section(geo("country"), home, cur))
    if "state" in keys:
        out["state"] = _guard(lambda: state_section(geo("region"), cur))
    if "ctype" in keys or "campaign" in keys:
        try:
            camps = read_campaigns(search(account["id"], _CAMP_GAQL % (s.isoformat(), e.isoformat())))
            err = None
        except gads.GadsError as ex:
            camps, err = [], {"error": str(ex.detail), "rows": [], "findings": []}
        if "ctype" in keys:
            out["ctype"] = err or ctype_section(camps, cur)
        if "campaign" in keys:
            out["campaign"] = err or campaign_section(camps, cur)
    if "placements" in keys:
        out["placements"] = _guard(lambda: placements_section(search(account["id"], _PLACE_GAQL % (s.isoformat(), e.isoformat()))))
    if "terms" in keys:
        out["terms"] = _guard(lambda: terms_section(search(account["id"], _TERMS_GAQL % (s.isoformat(), e.isoformat())), cur))
    from . import paid_routine_catalog as cat
    by_section = {c["section"]: c for c in cat.CATALOG if c.get("section")}
    sections = []
    for k, label in SECTIONS:
        if k not in out:
            continue
        c = by_section.get(k) or {}
        sections.append(dict(out[k], key=k, title=label, cadence=c.get("cadence"), rule=c.get("rule"), checkId=c.get("id")))
    flags = [f for sec in sections for f in sec.get("findings", [])]
    return {"account": {"id": account["id"], "name": account["name"], "currency": cur}, "home": home or "",
            "range": {"from": s.isoformat(), "to": e.isoformat(), "days": (e - s).days + 1},
            "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "sections": sections,
            "summary": {"high": sum(1 for f in flags if f["level"] == "high"), "medium": sum(1 for f in flags if f["level"] == "medium"),
                        "failed": [sec["title"] for sec in sections if sec.get("error")]}}

"""Paid Marketing Agents: Routine Checks, the published list of what is checked on every account and how often.

This is the standard everyone can read: one row per check, with the cadence it is meant to be run on, the cut of the data it looks at, the rule that
raises a flag, and where it is run today. It is data, not code, so the page, the CSV and the Master Agent all show the same list.

`where` says how the check is run today, honestly:
    sweep   a canned report on the Routine Checks page ("Run a sweep"), one click for one account
    agent   its own agent page (`page`), run on demand
    manual  a checklist item done by the account manager in the platform, nothing in this app reads it yet
The cadences are the proposed standard (daily, weekly or monthly); nothing here schedules a run by itself. Who ran each check, and when, is tracker/paid_routine_ticks.py.
"""
from __future__ import annotations

CADENCES = [("daily", "Daily"), ("weekly", "Weekly"), ("monthly", "Monthly")]
WHERE = {"sweep": "Routine Checks sweep", "agent": "Its own agent", "manual": "Manual checklist"}
AREAS = ["Spend and pacing", "Where the money goes", "Search queries", "Tracking and conversions", "Ads and creative", "Brand", "Account hygiene"]
PLATFORMS = ["google", "meta", "both"]

P = "/p2/paid-marketing/"


def _c(id, area, name, what, cut, cadence, where, rule, platform="google", page=None, section=None):
    return {"id": id, "area": area, "name": name, "what": what, "cut": cut, "cadence": cadence, "where": where, "rule": rule,
            "platform": platform, "page": page, "section": section}


CATALOG = [
    # ── Spend and pacing ──
    _c("pacing", "Spend and pacing", "Spend against budget", "Month to date spend against the monthly budget and the pace needed to land on it.",
       "Account", "daily", "agent", "Over or under pace by 10% or more.", "both", P + "pacing-desk"),
    _c("anomaly", "Spend and pacing", "Spend anomaly", "Yesterday's spend against the usual for that day of the week.",
       "Account", "daily", "agent", "Spend up or down sharply against the usual.", "both", P + "spend-anomaly"),
    _c("kpi", "Spend and pacing", "KPI watch", "Conversions, cost per result and the client's own targets against their range.",
       "Account", "weekly", "agent", "A KPI outside the target range for the week.", "both", P + "kpi-monitoring"),
    # ── Where the money goes (distribution and return) ──
    _c("country", "Where the money goes", "Spend and return by country", "Share of spend and of conversions in each country, where a campaign reaches more than one.",
       "Country", "weekly", "sweep", "The country with the most spend is not the home country, spend outside the home country is 20% or more, "
       "or a country holds 10% of spend with no conversions.", "both", P + "geo-performance", "country"),
    _c("state", "Where the money goes", "Spend and return by state", "Share of spend, conversions and cost per conversion in each state, for any client that is not national.",
       "State or region", "weekly", "sweep", "A state with 5% of spend and no conversions, or a cost per conversion twice the account's.", "both", P + "geo-performance", "state"),
    _c("metro", "Where the money goes", "Spend and return by metro, city and postal code", "The same cut one level down, for local clients (dental, clinics).",
       "Metro, city, postal code", "monthly", "agent", "Spend in places the client does not serve.", "both", P + "geo-performance"),
    _c("location-conflicts", "Where the money goes", "Location targeting and exclusions", "Targeted and excluded places that cancel each other out, and unnamed places.",
       "Campaign", "weekly", "agent", "Any conflict between a targeted and an excluded place.", "google", P + "location-conflicts"),
    _c("ctype", "Where the money goes", "Spend and return by campaign type", "Brand, Non Brand, Performance Max, Display, Video, Demand Gen: the share of spend and of conversions each holds.",
       "Campaign type", "weekly", "sweep", "A type with 15% of spend and no conversions, or a cost per conversion twice the account's.", "google", P + "segment-analysis", "ctype"),
    _c("campaign", "Where the money goes", "Spend and return by campaign", "Every campaign with spend: its share of spend, conversions and cost per conversion.",
       "Campaign", "weekly", "sweep", "A campaign with 5% of spend and no conversions (10% is high), or a cost per conversion two and a half times the account's.", "google", P + "segment-analysis", "campaign"),
    _c("pmax-placements", "Where the money goes", "Performance Max placements", "Where Performance Max ads were shown: websites, apps, YouTube, by share of impressions.",
       "PMax placement", "monthly", "sweep", "Mobile apps hold 25% or more of the impressions, or one placement holds 20% or more.", "google", None, "placements"),
    _c("device-network", "Where the money goes", "Spend and return by device and network", "Mobile, desktop, tablet and the search partners network.",
       "Device, network", "monthly", "agent", "A device or network with real spend and no conversions.", "google", P + "segment-analysis"),
    _c("audiences-meta", "Where the money goes", "Meta placements, age and gender", "Spend and results by placement, age and gender.",
       "Placement, age, gender", "monthly", "agent", "A placement or age group with spend and no results.", "meta", P + "segment-analysis"),
    # ── Search queries ──
    _c("sqr", "Search queries", "Search terms for negatives", "Search terms that cost money and did not convert; the list the negatives are picked from. Cost and conversions only, no return per term.",
       "Search term", "weekly", "sweep", "Zero-conversion terms hold 15% or more of search spend (30% is high).", "google", P + "search-query-analysis", "terms"),
    _c("sqr-new", "Search queries", "New converting terms", "Search terms that converted and are not yet keywords.",
       "Search term", "monthly", "agent", "A converting term that is not a keyword.", "google", P + "search-query-analysis"),
    _c("kw-visibility", "Search queries", "Keyword visibility", "Impression share and lost share on the keywords that matter.",
       "Keyword", "weekly", "agent", "Share lost to rank or budget on a priority keyword.", "google", P + "keyword-visibility"),
    # ── Tracking and conversions ──
    _c("conv-goals", "Tracking and conversions", "Conversion goals", "Conversion actions that stopped recording, changed or were added.",
       "Conversion action", "daily", "agent", "A conversion action with no conversions for the days it usually has some.", "both", P + "conversion-goal-alert"),
    _c("tracking", "Tracking and conversions", "Tracking and data health", "Tags, offline conversion imports, call tracking and attribution that are broken or stale.",
       "Account", "weekly", "agent", "Any tracking problem raised.", "both", P + "tracking-health"),
    _c("calls", "Tracking and conversions", "Call tracking firing", "Calls recorded by the call tracking tool against calls reported as conversions.",
       "Account", "weekly", "agent", "Calls recorded but not reported, or the reverse.", "google", P + "call-transcript-analyzer"),
    # ── Ads and creative ──
    _c("disapproved", "Ads and creative", "Disapproved ads", "Ads and assets that were disapproved or limited.",
       "Ad", "daily", "agent", "Any new disapproval.", "both", P + "disapproved-ads"),
    _c("copy-qc", "Ads and creative", "Ad copy quality", "Ad copy against the account's rules (claims, character limits, brand terms).",
       "Ad", "weekly", "agent", "Any ad that breaks a rule.", "google", P + "ad-copy-checker"),
    _c("ad-strength", "Ads and creative", "Ad strength and asset coverage", "Responsive ads rated poor, and missing asset types.",
       "Ad", "monthly", "agent", "Poor ad strength, or missing assets.", "google", P + "ad-strength"),
    _c("creative-fatigue", "Ads and creative", "Creative health", "Frequency and results by creative, to catch fatigue.",
       "Creative", "weekly", "agent", "A creative whose results fall while frequency rises.", "meta", P + "creative-health"),
    # ── Brand ──
    _c("brand-is", "Brand", "Brand impression share", "Whether the brand is shown when it is searched for, and whether budget or rank costs the searches.",
       "Brand campaign", "weekly", "agent", "Brand impression share under 90%.", "google", P + "brand-is"),
    _c("brand-spend", "Brand", "Brand spend", "Brand campaign spend against the usual week and the client's range.",
       "Brand campaign", "weekly", "agent", "Brand spend outside the usual range.", "google", P + "brand-spend"),
    _c("auction", "Brand", "Auction insights", "Who is showing on the same searches and outranking us.",
       "Competitor", "monthly", "manual", "A competitor with 20% overlap that is above us half the time. Read in Google Ads (Auction insights tab); the API does not give us these metrics.", "google"),
    # ── Account hygiene ──
    _c("changes", "Account hygiene", "Change history", "Changes made in the account by someone other than the account managers.",
       "Account", "daily", "agent", "Any change by a non-account manager.", "both", P + "change-history"),
    _c("experiments", "Account hygiene", "Tests and experiments", "Running experiments and ad tests, and the ones that need a decision.",
       "Experiment", "monthly", "agent", "A test past its end date or with a verdict.", "both", P + "experiment-tracker"),
    _c("audit", "Account hygiene", "Full account audit", "The complete structure, settings and tracking audit.",
       "Account", "monthly", "agent", "Any failed check.", "both", P + "account-audit"),
    _c("domains", "Account hygiene", "Unknown domains and broken links", "Ads that send people to a domain nobody approved, and links that break.",
       "Ad", "weekly", "agent", "An unapproved domain, or a broken link.", "both", P + "unknown-domains"),
]


def by_id():
    return {c["id"]: c for c in CATALOG}


def filtered(cadence=None, area=None, where=None, platform=None, q=None):
    """The checks that match the filters (each optional)."""
    out = []
    q = str(q or "").strip().lower()
    for c in CATALOG:
        if cadence and c["cadence"] != cadence:
            continue
        if area and c["area"] != area:
            continue
        if where and c["where"] != where:
            continue
        if platform and c["platform"] not in (platform, "both"):
            continue
        if q and q not in " ".join(str(c[k]) for k in ("name", "what", "cut", "rule", "area")).lower():
            continue
        out.append(c)
    return out


def summary():
    """Counts the page header shows."""
    out = {"total": len(CATALOG), "cadence": {k: 0 for k, _l in CADENCES}, "where": {k: 0 for k in WHERE}}
    for c in CATALOG:
        out["cadence"][c["cadence"]] += 1
        out["where"][c["where"]] += 1
    return out


def catalog_payload():
    return {"checks": CATALOG, "cadences": [{"key": k, "label": l} for k, l in CADENCES],
            "where": [{"key": k, "label": l} for k, l in WHERE.items()], "areas": AREAS, "summary": summary()}

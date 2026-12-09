"""Paid Marketing Agents: Routine Checks, running one check for one account from the Routine Checks page.

A check is runnable here when something already built can answer it for a single Google Ads account:

    sweep    one section of the canned sweep (tracker/paid_routine.py): country, state, campaign type, campaign, PMax placements, search terms
    monitor  an agent's own report (its report_for), whose findings are listed: brand IS, brand spend, location conflicts, KPI, spend anomaly,
             ad copy, tracking and data health, keyword visibility, creative health

Every other check has no runner yet and its Run button stays off. Running one reads, it never changes anything in the account. A successful run
is what ticks the check for that account (tracker/paid_routine_ticks.py).
"""
from __future__ import annotations

import datetime as dt
import importlib

from . import paid_gads_segments as gads
from . import paid_routine
from . import paid_segments as seg

BadRequest = seg.BadRequest

SWEEP = {"country": "country", "state": "state", "ctype": "ctype", "campaign": "campaign", "pmax-placements": "placements", "sqr": "terms"}
MONITOR = {"brand-is": "paid_brandis", "brand-spend": "paid_brandspend", "location-conflicts": "paid_geoconf", "kpi": "paid_kpi", "anomaly": "paid_anomaly",
           "copy-qc": "paid_copycheck", "tracking": "paid_track", "kw-visibility": "paid_kvis", "creative-fatigue": "paid_creative"}
MAX_FINDINGS = 60
_LEVELS = {"high", "medium", "low", "info"}


def runnable():
    """The ids of the checks that have a runner."""
    return sorted(set(SWEEP) | set(MONITOR))


def _level(v):
    v = str(v or "info").lower()
    return v if v in _LEVELS else "info"


def monitor_findings(report):
    """[{level, title, text, next, account}] from a monitor's report: the findings of every account it read."""
    out = []
    for a in report.get("accounts") or []:
        for f in a.get("findings") or []:
            out.append({"level": _level(f.get("level")), "title": str(f.get("title") or f.get("rule") or "Finding"), "text": str(f.get("detail") or ""),
                        "next": str(f.get("nextStep") or ""), "account": a.get("name") or ""})
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    out.sort(key=lambda f: order[f["level"]])
    return out


def run_check(check_id, account_id, *, home=None, start=None, end=None, module_fn=None, sweep_fn=None, accounts_fn=None, groups_fn=None, now=None):
    """The result of one check for one account: {check, account, ranAt, kind, findings, warnings[, section]}. Raises KeyError for a check with no
    runner, BadRequest for a bad account, and gads.GadsError when Google cannot be read."""
    if check_id not in SWEEP and check_id not in MONITOR:
        raise KeyError(check_id)
    now = now or dt.datetime.now(dt.timezone.utc)
    if check_id in SWEEP:
        out = (sweep_fn or paid_routine.sweep_for)(account_id, start=start, end=end, home=home, only=[SWEEP[check_id]])
        sec = out["sections"][0]
        if sec.get("error"):
            raise gads.GadsError("api", sec["error"])
        return {"check": check_id, "kind": "section", "account": out["account"], "range": out["range"], "ranAt": now.isoformat(timespec="seconds"),
                "section": sec, "findings": [dict(level=_level(f["level"]), title="", text=f["text"], next="", account="") for f in sec.get("findings", [])],
                "warnings": []}
    mod = module_fn(MONITOR[check_id]) if module_fn else importlib.import_module("tracker." + MONITOR[check_id])
    account = seg.resolve_target(account_id, accounts_fn=accounts_fn, groups_fn=groups_fn)
    if account.get("members"):
        raise BadRequest("Run a check for one account at a time: pick an account, not an MCC.")
    report = mod.report_for(account["id"])
    found = monitor_findings(report)
    return {"check": check_id, "kind": "findings", "account": {"id": account["id"], "name": account["name"], "currency": account.get("currency") or "USD"},
            "ranAt": now.isoformat(timespec="seconds"), "findings": found[:MAX_FINDINGS], "total": len(found),
            "warnings": [str(w) for w in (report.get("warnings") or [])][:5]}

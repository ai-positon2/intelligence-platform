"""Paid Marketing Agents: the monitors together (the Brand Spend Alert, the Disapproved Ads Tracker, the Ad Copy Checker, Location Conflicts, KPI Monitoring, the Keyword Visibility Tracker, Tracking & Data Health, Account Watch and the Spend Anomaly Alert), what the routes and the scheduled run use (no network of its own).

  spec_for      the spec the engine (tracker/paid_monitor.py) runs for one monitor, built with what the team saved
  run_agent     one monitor over the accounts it is given
  run_scheduled the daily run: every monitor except the "frequent" ones (the Ad Copy Checker on Mondays only, the Keyword Visibility Tracker on Tuesdays only), then on Mondays the weekly summary (one per
                destination, once a day at most, and only when a channel took it); or, when `only` names monitors, just those and no summaries (the Spend Anomaly Alert has its own run every two hours).
                Every alert goes through the Alert Hub (tracker/paid_alerthub.py): severity, de-duplication across monitors and one message per client channel
  state_for     what an alert panel on a monitor's page shows: the recipients, the senders that are set up, the baseline, the last runs, the open issues and the ones fixed lately
"""
from __future__ import annotations

import datetime as dt

from . import paid_monitor as mon

AGENTS = {
    "brandspend": {"label": "Brand Spend Alert", "page": "/p2/paid-marketing/brand-spend"},
    "disapproved": {"label": "Disapproved Ads Tracker", "page": "/p2/paid-marketing/disapproved-ads"},
    "copycheck": {"label": "Ad Copy Checker", "page": "/p2/paid-marketing/ad-copy-checker", "weekdays": (0,)},          # Mondays only: ad text changes slowly and the read is five queries an account
    "geoconf": {"label": "Location Conflicts", "page": "/p2/paid-marketing/location-conflicts"},
    "kpi": {"label": "KPI Monitoring", "page": "/p2/paid-marketing/kpi-monitoring"},
    "kvis": {"label": "Keyword Visibility Tracker", "page": "/p2/paid-marketing/keyword-visibility", "weekdays": (1,)},       # Tuesdays: whole weeks end on Sunday, and Google's last hours of it are in by then
    "track": {"label": "Tracking & Data Health", "page": "/p2/paid-marketing/tracking-health"},
    "watch": {"label": "Account Watch", "page": "/p2/paid-marketing/account-watch"},
    "creative": {"label": "Creative & Asset Health", "page": "/p2/paid-marketing/creative-health"},
    "convgoal": {"label": "Conversion Goal Alert", "page": "/p2/paid-marketing/conversion-goal-alert", "channel": "C0B322RN6SG"},         # its alerts go to a Slack channel of their own, not the default one
    "spend": {"label": "Spend Anomaly Alert", "page": "/p2/paid-marketing/spend-anomaly", "frequent": True},               # its own run every two hours: a spike is worth an alert the hour it starts
}
SHOWN_OPEN = 40
SHOWN_FIXED = 10


class BadRequest(ValueError):
    pass


def agent_of(name):
    if name not in AGENTS:
        raise BadRequest("The monitor must be one of: %s." % ", ".join(sorted(AGENTS)))
    return name


def link_for(agent, base):
    return base.rstrip("/") + AGENTS[agent]["page"]


def _meta_reads(pages_fn, account_fn):
    """The Meta reads a monitor uses when none is handed in (a real run hands none in): every page of a Graph list, and the ad account's name and currency (an account whose details cannot be
    read is read in USD under its id)."""
    from . import paid_meta, paid_store
    if pages_fn is None:
        def pages_fn(path, params):
            return paid_meta._pages(path, params, paid_store)
    if account_fn is None:
        def account_fn(act):
            try:
                return paid_meta.account_by_id(paid_store, act) or {}
            except Exception:                                                        # noqa: BLE001 (a name and a currency are not worth skipping the account for)
                return {}
    return pages_fn, account_fn


def spec_for(agent, store, *, today=None, search_fn=None, list_fn=None, meta_pages_fn=None, meta_account_fn=None, now_fn=None):
    agent_of(agent)
    meta_pages_fn, meta_account_fn = _meta_reads(meta_pages_fn, meta_account_fn)
    day = today or (now_fn() if now_fn else dt.datetime.now(dt.timezone.utc)).date()
    if agent == "brandspend":
        from . import paid_brandspend_monitor as bm
        from . import paid_brandspend_settings as st
        return bm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, settings=st.load_for_read(store), mon_store=store)
    if agent == "copycheck":
        from . import paid_copycheck_monitor as cm
        return cm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "geoconf":
        from . import paid_geoconf_monitor as gm
        return gm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "kpi":
        from . import paid_kpi_monitor as km
        return km.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "kvis":
        from . import paid_kvis_monitor as vm
        return vm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "watch":
        from . import paid_watch_monitor as wm
        return wm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "creative":
        from . import paid_creative_monitor as xm
        return xm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "track":
        from . import paid_track_monitor as tm
        return tm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "convgoal":
        from . import paid_convgoal_monitor as cg
        return cg.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    if agent == "spend":
        from . import paid_anomaly_monitor as am
        return am.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)
    from . import paid_disapproved_monitor as dm
    return dm.make_spec(today=day, search_fn=search_fn, list_fn=list_fn, mon_store=store, meta_pages_fn=meta_pages_fn, meta_account_fn=meta_account_fn, now_fn=now_fn)


def run_agent(agent, store, *, trigger, base_link, deliver, accounts, groups, problems=(), now_fn=None, outbox=None, **inject):
    """One run of one monitor. `inject` hands the reads (search_fn, list_fn, meta_pages_fn, meta_account_fn) in for tests. What is to be alerted goes through the Alert Hub
    (tracker/paid_alerthub.py): into `outbox` when one is handed in (the caller flushes it), else it is flushed here, so a monitor run by hand sends its own message."""
    from . import paid_alerthub as hub
    now_fn = now_fn or (lambda: dt.datetime.now(dt.timezone.utc))
    spec = spec_for(agent, store, now_fn=now_fn, **inject)
    box = [] if outbox is None else outbox
    run = mon.run_monitor(store, spec, trigger=trigger, link=link_for(agent, base_link), deliver=deliver, accounts=accounts, groups=groups, problems=problems, now_fn=now_fn, outbox=box)
    if outbox is None:
        hub.flush(store, box, base_link=base_link, deliver=deliver, now=now_fn(), trigger=trigger, agents=AGENTS)
    return run


def run_scheduled(store, *, base_link, deliver, inventory_fn, now_fn=None, only=None, **inject):
    """The monitors over every account. With no `only` (the daily run) every monitor that is not "frequent" runs, and on a Monday the one weekly summary per destination;
    with `only` (a list of monitor names) just those run and no summary is sent. The alerts of all the monitors in the run go through the Alert Hub together: one message per destination.
    {agent: run record, "hub": what was sent, "weekly": {destination: {...}}}."""
    from . import paid_alerthub as hub
    now_fn = now_fn or (lambda: dt.datetime.now(dt.timezone.utc))
    names = [agent_of(a) for a in only] if only else None
    accounts, groups, problems = inventory_fn()
    out, box = {}, []
    for agent in AGENTS:
        if names is not None and agent not in names:
            continue
        if names is None and AGENTS[agent].get("frequent"):
            continue
        days = AGENTS[agent].get("weekdays")
        if names is None and days and now_fn().weekday() not in days:
            continue
        out[agent] = run_agent(agent, store, trigger="schedule", base_link=base_link, deliver=deliver, accounts=accounts, groups=groups, problems=problems, now_fn=now_fn, outbox=box, **inject)
    try:
        out["hub"] = hub.flush(store, box, base_link=base_link, deliver=deliver, now=now_fn(), trigger="schedule", agents=AGENTS)
    except Exception as e:                                                          # noqa: BLE001 (the issues stay unmarked, so the next run alerts them; the weekly summary still goes)
        out["hub"] = {"error": ("%s: %s" % (type(e).__name__, e))[:300]}
    if names is None and now_fn().weekday() == 0:
        out["weekly"] = hub.weekly(store, base_link=base_link, deliver=deliver, now=now_fn(), agents=AGENTS)
    return out


def state_for(store, agent, deliver, now=None):
    """What the alert panel of a monitor's page shows."""
    agent_of(agent)
    now = now or dt.datetime.now(dt.timezone.utc)
    issues = store.issues_all(agent)
    opened = sorted([i for i in issues if i["status"] == "open"], key=lambda i: (-mon.rank(i["level"]), i["accountName"].lower(), i["title"]))
    fixed = sorted([i for i in issues if i["status"] == "resolved"], key=lambda i: i.get("resolvedAt") or "", reverse=True)

    def row(i):
        until = mon._parse(i["resolvedAt"]) if i["status"] == "resolved" and i.get("resolvedAt") else now                  # how long it was open: to the day it was fixed, or to now
        return {"fingerprint": i["fingerprint"], "accountId": i["accountId"], "accountName": i["accountName"], "platform": i["platform"], "kind": i["kind"], "level": i["level"], "title": i["title"],
                "detail": i["detail"], "nextStep": i["nextStep"], "firstSeen": i["firstSeen"], "ageDays": mon.age_days(i["firstSeen"], until), "reopened": i.get("reopened") or 0,
                "alertedAt": i.get("alertedAt"), "resolvedAt": i.get("resolvedAt")}
    return {"agent": agent, "label": AGENTS[agent]["label"], "alerts": mon.alert_settings(store), "senders": deliver.ready(), "baseline": mon.baseline(store, agent),
            "runs": (store.state_get("runs:" + agent) or [])[:10], "counts": {lv: sum(1 for i in opened if i["level"] == lv) for lv in ("high", "medium", "low")},
            "open": [row(i) for i in opened[:SHOWN_OPEN]], "openTotal": len(opened), "fixed": [row(i) for i in fixed[:SHOWN_FIXED]],
            "digest": (store.state_get("digest:hub") or {}).get("day"), "running": bool((store.state_get("lock:" + agent) or {}).get("locked"))}

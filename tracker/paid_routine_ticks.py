"""Paid Marketing Agents: Routine Checks, who ran which check and when.

Each check in the catalog (tracker/paid_routine_catalog.py) has one tick: the time it was last run and by whom. A check counts as run (green) when
its last run falls inside the current period of its cadence (today for daily, this week from Monday for weekly, this month for monthly) and as not
run (red) otherwise. People tick a check by hand when they have done it; running a check or a sweep ticks what it read by itself. Days and weeks are
UTC. One shared team list (no account) and one list per Google Ads account, kept in pm_mon_state under KEY and KEY:<account id>.
"""
from __future__ import annotations

import datetime as dt
import re

from . import paid_routine_catalog as cat

KEY = "routine_checks_ticks"


def period_start(cadence, now):
    """The start (UTC) of the period `now` falls in, for a cadence."""
    day = now.astimezone(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if cadence == "weekly":
        day -= dt.timedelta(days=day.weekday())
    elif cadence == "monthly":
        day = day.replace(day=1)
    return day


def _parse(v):
    try:
        return dt.datetime.fromisoformat(str(v))
    except ValueError:
        return None


def _store(store):
    if store is not None:
        return store
    from . import paid_monitor_store
    return paid_monitor_store


def key_for(account=""):
    """The shared team list when no account is given, else that Google Ads account's own list."""
    account = str(account or "")
    if not account:
        return KEY
    if not re.fullmatch(r"\d{10}", account):
        raise ValueError("That is not a Google Ads customer id.")
    return KEY + ":" + account


def load(store=None, account=""):
    got = _store(store).state_get(key_for(account), {}) or {}
    return got if isinstance(got, dict) else {}


def status_of(check, tick, now):
    """{ran, at, by, source, since}: ran is True when the last run is inside the current period."""
    at = _parse((tick or {}).get("at"))
    since = period_start(check["cadence"], now)
    return {"ran": bool(at and at >= since), "at": at.isoformat() if at else None, "by": (tick or {}).get("by") or "",
            "source": (tick or {}).get("source") or "", "since": since.isoformat()}


def statuses(store=None, now=None, account=""):
    now = now or dt.datetime.now(dt.timezone.utc)
    ticks = load(store, account)
    return {c["id"]: status_of(c, ticks.get(c["id"]), now) for c in cat.CATALOG}


def set_tick(check_id, ran, by, store=None, now=None, source="manual", account=""):
    """Tick (stamp now) or untick a check. Returns its status. An unknown check raises KeyError."""
    check = cat.by_id()[check_id]
    now = now or dt.datetime.now(dt.timezone.utc)
    s = _store(store)
    ticks = load(s, account)
    if ran:
        ticks[check_id] = {"at": now.isoformat(timespec="seconds"), "by": str(by or "")[:120], "source": source}
    else:
        ticks.pop(check_id, None)
    s.state_set(key_for(account), ticks)
    return status_of(check, ticks.get(check_id), now)


def tick_many(check_ids, by, store=None, now=None, source="sweep", account=""):
    """Stamp several checks run now in one write (a sweep covers six). Unknown ids are skipped."""
    now = now or dt.datetime.now(dt.timezone.utc)
    s = _store(store)
    ticks = load(s, account)
    ok = [i for i in check_ids if i in cat.by_id()]
    for i in ok:
        ticks[i] = {"at": now.isoformat(timespec="seconds"), "by": str(by or "")[:120], "source": source}
    if ok:
        s.state_set(key_for(account), ticks)
    return ok


def summary(stat):
    out = {}
    for c in cat.CATALOG:
        d = out.setdefault(c["cadence"], {"ran": 0, "total": 0})
        d["total"] += 1
        d["ran"] += 1 if stat[c["id"]]["ran"] else 0
    return out

"""Paid Marketing Agents: Conversion Goal Alert, the daily run over every Google Ads account (no network of its own: the reads are passed in).

Is a conversion goal still capturing conversions? Every enabled conversion action (a "goal": a form, a call, a purchase, a page view) of every Google Ads account is held week against week:
the last 7 whole days (in the account's own time zone, ending yesterday) against the 7 before. On Monday 30 Nov that is 23 to 29 Nov against 16 to 22 Nov. Run daily, the window rolls, so a goal
that breaks on a Wednesday is caught on the next day's run instead of the next Monday's.

  stopped   no conversions in the last 7 days, some in the 7 before. High when the earlier week had 5 or more, else medium. The account must still have spent in the last 7 days:
            a paused account stops converting for a good reason and is not a tracking problem.
  silent    none in either week, but some in the 14 days before those: it stopped a while ago and nobody has been told. Medium. Same spend condition.
  dropped   the last week is at least half under the one before (at least 80 percent under is high), the earlier week having 10 or more, and the spend going on (at least 70 percent of the
            earlier week's): a goal that lost most of its conversions while the account did not slow down.
  all       every goal of an account that had conversions stopped at once (two or more goals): one high issue for the account instead of one per goal, since the cause is shared (a tag
            manager, a thank-you page, a site change).

One issue per goal (fingerprint convgoal:<account>:<goal id>), so a goal that was "dropped" and then "stopped" is the same issue getting worse, and one that recovers is resolved. An account
that cannot be read is listed as unreadable so nothing open is resolved by a read that could not see. Conversions are Google's `all_conversions` (every goal, primary or not, counts there: the
`conversions` column leaves out the goals not used for bidding, which would read as stopped all the time). The alerts go to the Slack channel in CHANNEL (tracker/paid_monitors.py gives the
agent its own channel; tracker/paid_alerthub.py routes by it). Two accounts have their own rule instead of the goal check, on their total conversions (tracker/paid_convgoal_rules.py): Tealium (the last 7 days against the average of the 2 weeks before, 30% either way, and the same for each campaign) and Soteri Skin (yesterday against the average of the 3 days before, 40% either way). Meta is not read: it has pixels, not goals. Nothing is changed in an ad account.
"""
from __future__ import annotations

import datetime as dt
import os
from concurrent.futures import ThreadPoolExecutor

from . import paid_gads_segments as gads
from . import paid_monitor as mon
from . import paid_convgoal_rules as rules
from . import paid_track as t

AGENT = "convgoal"
LABEL = "Conversion Goal Alert"
PAGE = "/p2/paid-marketing/conversion-goal-alert"
CHANNEL = (os.environ.get("CONVGOAL_CHANNEL") or "C0B322RN6SG").strip()        # the Slack channel its alerts go to
WORKERS = 4
MAX_PER_ACCOUNT = 25
WINDOW = 7                      # days in a week
READ_DAYS = 30                  # days read before today: four weeks and two spare for a time zone ahead of the server's
HIGH_PREV = 5                   # conversions in the earlier week from which a goal that stopped is high
MIN_PREV_DROP = 10              # conversions the earlier week needs before a drop is judged (fewer is noise)
DROP_MEDIUM = 0.5               # a fall of this share or more is a drop
DROP_HIGH = 0.8                 # and of this share or more is high
SPEND_KEPT = 0.7                # a drop counts when the last week's spend is at least this share of the earlier week's

GAQL_GOALS = "SELECT conversion_action.id, conversion_action.name, conversion_action.status, conversion_action.type, conversion_action.primary_for_goal FROM conversion_action WHERE conversion_action.status = ENABLED"
GAQL_GOAL_DAYS = "SELECT segments.conversion_action, segments.date, metrics.all_conversions FROM customer WHERE segments.date BETWEEN '%s' AND '%s'"

LEVEL_RANK = {"high": 3, "medium": 2, "low": 1}


def fingerprint(account_id, key):
    return "convgoal:%s:%s" % (account_id, key)


# ── the read ────────────────────────────────────────────────────────────────

def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def read_goals(goal_rows, day_rows):
    """[{id, name, type, primary, days: {date: conversions}}]: the enabled goals with what each recorded by day."""
    by = {}
    for r in day_rows:
        gid = str(((r.get("segments") or {}).get("conversionAction")) or "").rsplit("/", 1)[-1]
        day = str(((r.get("segments") or {}).get("date")) or "")
        if gid and day:
            by.setdefault(gid, {})[day] = by.get(gid, {}).get(day, 0.0) + _num((r.get("metrics") or {}).get("allConversions"))
    out = []
    for r in goal_rows:
        c = r.get("conversionAction") or {}
        gid = str(c.get("id") or "")
        if gid:
            out.append({"id": gid, "name": c.get("name") or gid, "type": c.get("type") or "", "primary": bool(c.get("primaryForGoal")), "days": by.get(gid, {})})
    return out


def read_account(account_id, search, now):
    """{today, goals, cost: {date: cost}}: one Google Ads account. Any failure is raised (an account half read is not judged)."""
    utc_today = now.date()
    first, last = (utc_today - dt.timedelta(days=READ_DAYS)).isoformat(), utc_today.isoformat()
    days, tz = t.read_days(search(account_id, t.GAQL_DAYS % (first, last)))
    goal_rows = search(account_id, GAQL_GOALS)
    day_rows = search(account_id, GAQL_GOAL_DAYS % (first, last))
    return {"today": t.local_day(tz, now), "goals": read_goals(goal_rows, day_rows), "cost": {d["date"]: d["cost"] for d in days}}


# ── the judgement ───────────────────────────────────────────────────────────

def week_sums(by_day, today):
    """(last, earlier, before): conversions (or cost) in the 7 whole days before `today`, in the 7 before those, and in the 14 before those."""
    def span(a, b):
        return sum(by_day.get((today - dt.timedelta(days=n)).isoformat(), 0.0) for n in range(a, b + 1))
    return span(1, WINDOW), span(WINDOW + 1, 2 * WINDOW), span(2 * WINDOW + 1, 4 * WINDOW)


def _range(today, a, b):
    """'23 to 29 Nov' for the days a..b before today (a month name on both ends when the range crosses one)."""
    s, e = today - dt.timedelta(days=b), today - dt.timedelta(days=a)
    if s.month == e.month:
        return "%d to %d %s" % (s.day, e.day, e.strftime("%b"))
    return "%d %s to %d %s" % (s.day, s.strftime("%b"), e.day, e.strftime("%b"))


def judge_goal(goal, today, spending, kept):
    """One goal's finding, or None. `spending` is True when the account spent in the last 7 days; `kept` when that spend is at least SPEND_KEPT of the earlier week's."""
    last, prev, before = week_sums(goal["days"], today)
    if last == 0 and prev > 0 and spending:
        rule, level = "stopped", "high" if prev >= HIGH_PREV else "medium"
    elif last == 0 and prev == 0 and before > 0 and spending:
        rule, level = "silent", "medium"
    elif prev >= MIN_PREV_DROP and last > 0 and last <= prev * (1 - DROP_MEDIUM) and kept:
        rule, level = "dropped", "high" if last <= prev * (1 - DROP_HIGH) else "medium"
    else:
        return None
    return {"rule": rule, "level": level, "last": round(last, 1), "prev": round(prev, 1), "before": round(before, 1), "change": None if not prev else round(100.0 * (last - prev) / prev)}


def _money(v, currency):
    return "%s%s" % ("$" if (currency or "USD") == "USD" else (currency or "") + " ", format(round(v), ","))


def _n(v):
    return ("%d" % round(v)) if abs(v - round(v)) < 0.05 else ("%.1f" % v)


def judge_account(read, account):
    """[issue] for one read account (see the module's docstring)."""
    today, goals = read["today"], read["goals"]
    cost_last, cost_prev, _b = week_sums(read["cost"], today)
    spending = cost_last > 0
    kept = cost_prev == 0 or cost_last >= SPEND_KEPT * cost_prev
    found = []
    for g in goals:
        f = judge_goal(g, today, spending, kept)
        if f:
            found.append((g, f))
    this_w, last_w = _range(today, 1, WINDOW), _range(today, WINDOW + 1, 2 * WINDOW)
    out = []
    # every goal that had conversions stopped: one issue for the account
    active = [g for g in goals if week_sums(g["days"], today)[1] > 0]
    stopped = [(g, f) for g, f in found if f["rule"] == "stopped"]
    if len(active) >= 2 and len(stopped) == len(active):
        names = ", ".join(g["name"] for g, _f in stopped[:6]) + ("..." if len(stopped) > 6 else "")
        total_prev = sum(f["prev"] for _g, f in stopped)
        out.append(mon.make_issue(AGENT, fingerprint(account["id"], "all"), account, "all", "high", "No conversion goal recorded a conversion in the last 7 days",
                                  "%s: 0 conversions across all %d goals (%s: %s). Ad spend carried on (%s). Goals: %s." % (this_w, len(stopped), last_w, _n(total_prev), _money(cost_last, account.get("currency")), names),
                                  "Start with: Check the tag or tag manager, the thank-you page and any site or form change since %s. Goals can be tested in Google Ads under Goals, Conversions." % last_w.split(" to ")[0],
                                  {"goals": len(stopped), "last": 0, "prev": round(total_prev, 1), "spend": round(cost_last, 2)}))
        found = [(g, f) for g, f in found if f["rule"] != "stopped"]
    found.sort(key=lambda gf: (-LEVEL_RANK[gf[1]["level"]], -gf[1]["prev"], gf[0]["name"].lower()))
    for g, f in found[:MAX_PER_ACCOUNT]:
        kind = "primary" if g["primary"] else "secondary"
        if f["rule"] == "stopped":
            title, detail = "%s: no conversions in the last 7 days" % g["name"], "%s: 0 (%s: %s, down 100%%). A %s goal; the account kept spending." % (this_w, last_w, _n(f["prev"]), kind)
        elif f["rule"] == "silent":
            title, detail = "%s: still recording nothing" % g["name"], "None in %s or %s; it had %s in the 14 days before. A %s goal; the account kept spending." % (this_w, last_w, _n(f["before"]), kind)
        else:
            title, detail = "%s: conversions down %d%%" % (g["name"], -f["change"]), "%s: %s against %s in %s. A %s goal; spend held at %d%% of the week before." % (
                this_w, _n(f["last"]), _n(f["prev"]), last_w, kind, round(100 * cost_last / cost_prev) if cost_prev else 100)
        out.append(mon.make_issue(AGENT, fingerprint(account["id"], g["id"]), account, f["rule"], f["level"], title, detail,
                                  "Start with: Open the goal in Google Ads (Goals, Conversions, %s) and check its status and the tag or event that fires it; then check the page it fires on." % g["name"],
                                  {"goal": g["id"], "name": g["name"], "primary": g["primary"], "last": f["last"], "prev": f["prev"], "change": f["change"]}))
    if len(found) > MAX_PER_ACCOUNT:
        n = len(found) - MAX_PER_ACCOUNT
        out.append(mon.make_issue(AGENT, fingerprint(account["id"], "more"), account, "more", "medium", "%d more conversion goals need a look" % n,
                                  "Only the %d worst are followed one by one." % MAX_PER_ACCOUNT, "Start with: Open the account's Goals in Google Ads.", {"goals": n}))
    return out


# ── the monitor ─────────────────────────────────────────────────────────────

def make_spec(*, today=None, search_fn=None, list_fn=None, mon_store=None, meta_pages_fn=None, meta_account_fn=None, now_fn=None, workers=WORKERS):
    """The spec run_monitor wants. Only the Google Ads accounts are read; the other arguments are accepted like the other monitors'."""
    now_fn = now_fn or (lambda: dt.datetime.now(dt.timezone.utc))

    def collect(accounts, groups):
        listed = {a["id"]: a for a in (list_fn or gads.list_accounts)()}
        quota = {"hit": False}

        def one(a):
            if quota["hit"]:
                return a, None, "The Google Ads daily read budget was used up earlier in this run."
            try:
                acct = {"id": a["id"], "name": a["name"], "platform": "google", "currency": (listed.get(a["id"]) or {}).get("currency") or "USD"}
                rule = rules.rule_for(a["name"])
                if rule:                                                             # Tealium and Soteri Skin: their own rule on total conversions (tracker/paid_convgoal_rules.py)
                    return a, rules.judge_account(rules.read_account(a["id"], search_fn or gads.search, now_fn(), rule), acct, rule), None
                read = read_account(a["id"], search_fn or gads.search, now_fn())
                return a, judge_account(read, acct), None
            except gads.GadsError as e:
                if getattr(e, "kind", "") == "quota":
                    quota["hit"] = True
                return a, None, str(e)[:240] or type(e).__name__
            except Exception as e:                                                   # noqa: BLE001 (one account failing never stops the rest)
                return a, None, ("%s: %s" % (type(e).__name__, e))[:240]
        issues, ok, unreadable = [], set(), []
        google = [a for a in accounts if a.get("platform") != "meta"]
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for a, found, err in pool.map(one, google):
                if found is None:
                    unreadable.append({"accountId": a["id"], "name": a["name"], "platform": "google", "error": err})
                    continue
                ok.add(a["id"])
                issues += found
        return {"issues": issues, "snaps": {}, "okIds": ok, "unreadable": unreadable, "hold": {}}
    return {"agent": AGENT, "label": LABEL, "collect": collect}

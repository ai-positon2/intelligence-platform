"""Paid Marketing Agents: Conversion Goal Alert, the account rules that replace the goal-by-goal check for named accounts.

Two accounts are watched on their total conversions instead of goal by goal (tracker/paid_convgoal_monitor.py hands them here):

    Tealium      the last 7 whole days against the average of the two 7-day weeks before them. A rise or a fall of 30% or more is an alert, for the account and
                 again for every campaign on its own (the campaign level)
    Soteri Skin  the last whole day (yesterday) against the average of the 3 days before it. A rise or a fall of 40% or more is an alert, for the account

Days are the account's own (its time zone), ending yesterday, like the goal check. Conversions are Google's `conversions` column, the one the client sees. A level is
high when the change is twice the threshold or more, else medium. A rise is reported as well as a fall (a sudden rise is a tracking problem as often as good news).
Too few conversions to judge (the larger of the two figures under MIN_VOLUME) is left alone, since two or three conversions swing by more than a third by chance. One issue
per account and one per campaign (fingerprints convrule:<account>:account and convrule:<account>:c:<campaign id>): a recovered one is resolved by the engine as usual.
"""
from __future__ import annotations

import datetime as dt

from . import paid_monitor as mon
from . import paid_track as t

AGENT = "convgoal"
MIN_VOLUME = 5.0
MAX_CAMPAIGNS = 20

RULES = [
    {"id": "tealium", "match": "tealium", "mode": "weeks", "threshold": 0.30, "campaigns": True, "label": "Tealium"},
    {"id": "soteri", "match": "soteri skin", "mode": "days", "days": 3, "threshold": 0.40, "campaigns": False, "label": "Soteri Skin"},
]

GAQL_CAMPAIGN_DAYS = ("SELECT campaign.id, campaign.name, segments.date, metrics.conversions FROM campaign "
                      "WHERE segments.date BETWEEN '%s' AND '%s'")
READ_DAYS = 30


def rule_for(account_name):
    name = str(account_name or "").lower()
    return next((r for r in RULES if r["match"] in name), None)


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def read_campaign_days(rows):
    """{campaign id: {name, days: {date: conversions}}} from the campaign-by-day rows."""
    out = {}
    for r in rows:
        c, day = r.get("campaign") or {}, str((r.get("segments") or {}).get("date") or "")
        cid = str(c.get("id") or "")
        if not cid or not day:
            continue
        d = out.setdefault(cid, {"name": c.get("name") or cid, "days": {}})
        d["days"][day] = d["days"].get(day, 0.0) + _num((r.get("metrics") or {}).get("conversions"))
    return out


def read_account(account_id, search, now, rule):
    """{today, account: {date: conversions}, campaigns}: one account. Any failure is raised (an account half read is not judged)."""
    utc_today = now.date()
    first, last = (utc_today - dt.timedelta(days=READ_DAYS)).isoformat(), utc_today.isoformat()
    days, tz = t.read_days(search(account_id, t.GAQL_DAYS % (first, last)))
    campaigns = read_campaign_days(search(account_id, GAQL_CAMPAIGN_DAYS % (first, last))) if rule["campaigns"] else {}
    return {"today": t.local_day(tz, now), "account": {d["date"]: d["conv"] for d in days}, "campaigns": campaigns}


def windows(rule, today):
    """(current, baseline, wording): the day ranges (a, b) = days a..b before today, and how the issue words them."""
    if rule["mode"] == "weeks":
        return (1, 7), [(8, 14), (15, 21)], ("the last 7 days", "the average of the 2 weeks before")
    n = rule["days"]
    return (1, 1), [(2, 1 + n)], ("yesterday", "the average of the %d days before" % n)


def _sum(by_day, today, a, b):
    return sum(by_day.get((today - dt.timedelta(days=n)).isoformat(), 0.0) for n in range(a, b + 1))


def compare(by_day, today, rule):
    """{cur, base, change} for one series; `change` is None when the baseline is 0."""
    cur_w, base_ws, _w = windows(rule, today)
    cur = _sum(by_day, today, *cur_w)
    base = sum(_sum(by_day, today, a, b) for a, b in base_ws)
    days_in_base = sum(b - a + 1 for a, b in base_ws)
    # the average per window of the baseline, in the same unit as `cur` (a week, or a day)
    unit = cur_w[1] - cur_w[0] + 1
    base = base / (days_in_base / unit)
    return {"cur": cur, "base": base, "change": None if base <= 0 else (cur - base) / base}


def _breach(c, rule):
    """'up', 'down' or None."""
    if max(c["cur"], c["base"]) < MIN_VOLUME:
        return None
    if c["base"] <= 0:
        return "up" if c["cur"] >= MIN_VOLUME else None
    th = rule["threshold"]
    if c["change"] >= th:
        return "up"
    if c["change"] <= -th:
        return "down"
    return None


def _n(v):
    return ("%d" % round(v)) if abs(v - round(v)) < 0.05 else ("%.1f" % v)


def _pct(c):
    return "up from none" if c["change"] is None else "%s %d%%" % ("up" if c["change"] > 0 else "down", round(abs(c["change"]) * 100))


def _level(c, rule):
    return "high" if c["change"] is None or abs(c["change"]) >= 2 * rule["threshold"] else "medium"


def judge_account(read, account, rule):
    """[issue] for one account read by read_account."""
    today = read["today"]
    _cur, _base, (cur_t, base_t) = windows(rule, today)
    th = int(round(rule["threshold"] * 100))
    out = []

    def issue(key, who, c, kind_scope):
        direction = _breach(c, rule)
        if not direction:
            return None
        title = "%s: conversions %s on %s" % (who, _pct(c), base_t)
        detail = "%s: %s conversions against %s a %s on average in %s. The alert fires at %d%% or more either way." % (
            cur_t.capitalize(), _n(c["cur"]), _n(c["base"]), "week" if rule["mode"] == "weeks" else "day", base_t, th)
        nxt = ("Start with: Check the tag, the conversion actions and any site change in that window; a sudden %s is as often tracking as it is the campaign. %s" % (
            "rise" if direction == "up" else "fall", "Open the campaign in Google Ads and compare its days." if kind_scope == "campaign" else
            "The campaign split below shows where it moved." if rule["campaigns"] else ""))
        return mon.make_issue(AGENT, "convrule:%s:%s" % (account["id"], key), account, direction, _level(c, rule), title, detail, nxt.strip(),
                              {"rule": rule["id"], "scope": kind_scope, "cur": round(c["cur"], 1), "base": round(c["base"], 1),
                               "change": None if c["change"] is None else round(c["change"] * 100)})
    acc = compare(read["account"], today, rule)
    first = issue("account", account["name"], acc, "account")
    if first:
        out.append(first)
    if rule["campaigns"]:
        found = []
        for cid, c in read["campaigns"].items():
            cmp_ = compare(c["days"], today, rule)
            found.append((cid, c["name"], cmp_))
        found = [f for f in found if _breach(f[2], rule)]
        found.sort(key=lambda f: -abs(f[2]["cur"] - f[2]["base"]))
        for cid, name, cmp_ in found[:MAX_CAMPAIGNS]:
            i = issue("c:%s" % cid, "%s (campaign)" % name, cmp_, "campaign")
            if i:
                i["data"]["campaign"] = name
                out.append(i)
    return out

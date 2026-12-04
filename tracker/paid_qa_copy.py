"""Paid Marketing Agents: QA Agent, the copy-only check (no network, no clock).

Someone who only wants the spelling and grammar of the ads, assets and text of a campaign does not need the whole launch checklist. This narrows the Ad Copy Checker's report
(tracker/paid_copycheck.py) to the campaigns picked on the QA Agent page and shapes it for that page:

  scope(report, campaign_ids)      the ads, assets and text of those campaigns with what is wrong in each, worst first (nothing picked means the whole account)
  raw_scope(raw, campaign_ids)     the same narrowing for the saved read, so Claude's grammar read is asked about only those campaigns' lines

Account-level assets (sitelinks, callouts and snippets attached to the account, not to a campaign) are kept whatever campaigns are picked, because they show with every campaign.
"""
from __future__ import annotations

import re
from collections import Counter

from . import paid_copycheck_rules as rules

MAX_CAMPAIGNS = 50
LEVELS = ("high", "medium", "low")


def campaign_ids(value):
    """The digits-only campaign ids in a comma separated string, in order, without repeats (anything else is dropped)."""
    out = []
    for i in re.findall(r"\d+", str(value or "")):
        if i not in out:
            out.append(i)
    return out[:MAX_CAMPAIGNS]


def _keep(ad, ids):
    cid = str(ad.get("campaignId") or "")
    return not ids or not cid or cid in ids


def raw_scope(raw, ids):
    """`raw` (the saved read: {accounts: [{ads: [...]}]}) with only the ads of the campaigns picked and the account's own assets."""
    ids = set(ids or [])
    return dict(raw, accounts=[dict(a, ads=[ad for ad in a["ads"] if _keep(ad, ids)]) for a in raw.get("accounts") or []])


def scope(report, ids):
    """The copy-only answer for one account's report: {account, whole, campaigns, counts, findingCount, items, rules, warnings, readAt, stale}. `items` keep their findings and are not cut."""
    ids = set(ids or [])
    items, names = [], []
    for acct in report.get("accounts") or []:
        for it in acct.get("items") or []:
            if _keep(it, ids):
                items.append(it)
    for acct in report.get("accounts") or []:
        for it in acct.get("items") or []:
            if it.get("campaignId") in ids and it.get("campaign") and it["campaign"] not in names:
                names.append(it["campaign"])
    counts = Counter(it["level"] for it in items)
    by_rule = Counter(f["rule"] for it in items for f in it["findings"])
    labels = {r["rule"]: r["label"] for r in report.get("rules") or []}
    return {
        "account": report.get("account") or {},
        "whole": not ids,
        "campaigns": sorted(names),
        "ads": sum(a.get("ads", 0) for a in report.get("accounts") or []) if not ids else None,          # how many were read is only known for the whole account
        "counts": {lv: counts[lv] for lv in LEVELS},
        "findingCount": sum(len(it["findings"]) for it in items),
        "items": items,
        "slots": rules.SLOT_LABELS,
        "kinds": rules.KIND_LABELS,
        "rules": [{"rule": k, "label": labels.get(k, k), "findings": n} for k, n in by_rule.most_common()],
        "warnings": report.get("warnings") or [],
        "readAt": report.get("readAt"),
        "stale": bool(report.get("stale")),
    }

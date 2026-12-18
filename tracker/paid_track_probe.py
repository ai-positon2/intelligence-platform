"""Paid Marketing Agents: what Meta's API says about a pixel's Diagnostics (an admin's read-only probe; one ad account, a few reads).

Events Manager shows warnings on a dataset's Diagnostics tab ("Your event is blocked because of how your data sources are categorised"). Meta documents an edge for a pixel, `ads_signal_diagnostic_issues`
(GET /{pixel}/ads_signal_diagnostic_issues?ad_account_id=...), but not the fields of what it returns, and the pixel's own fields (`is_restricted_use`, `data_use_setting`) are dataset-level flags, not an event's
status. So this asks the real API and returns exactly what came back (and the field list of the node, by `metadata=1`), for each of the account's pixels, so the alert can be written from what Meta answers
and not from what the docs imply. It reads and changes nothing. Every part is soft: a refusal is returned as the answer, not raised.
"""
from __future__ import annotations

PIXEL_FIELDS = "id,name,last_fired_time,is_unavailable,is_restricted_use,data_use_setting"
MAX_PIXELS = 5
MAX_ISSUES = 25


def _soft(fn):
    try:
        return {"ok": True, "value": fn()}
    except Exception as e:                                                           # noqa: BLE001 (the refusal is the answer)
        return {"ok": False, "error": ("%s: %s" % (type(e).__name__, e))[:600]}


def probe(act, get):
    """{account, pixels: [{id, name, fields, issues, issueNode}]}: `get(path, params)` is one Graph GET returning the decoded answer. `act` is the act_ id."""
    numeric = str(act).replace("act_", "")
    listed = _soft(lambda: get("/%s/adspixels" % act, {"fields": PIXEL_FIELDS, "limit": 25}))
    if not listed["ok"]:
        return {"account": act, "pixelsRead": listed, "pixels": []}
    out = []
    for px in (listed["value"].get("data") or [])[:MAX_PIXELS]:
        pid = str(px.get("id"))
        issues = _soft(lambda pid=pid: get("/%s/ads_signal_diagnostic_issues" % pid, {"ad_account_id": numeric, "limit": MAX_ISSUES}))
        row = {"id": pid, "name": px.get("name"), "fields": {k: v for k, v in px.items() if k not in ("id", "name")}, "issues": issues}
        first = ((issues.get("value") or {}).get("data") or [None])[0] if issues["ok"] else None
        if isinstance(first, dict) and first.get("id"):
            row["issueNode"] = _soft(lambda i=first["id"]: get("/%s" % i, {"metadata": 1}))
        out.append(row)
    return {"account": act, "pixelsRead": {"ok": True}, "pixels": out}

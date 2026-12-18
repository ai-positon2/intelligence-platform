"""Local Services Ads: what the Google Ads API says about one customer id (an admin's read-only probe, a handful of reads).

Google exposes Local Services through the Google Ads API in two places: campaigns of type LOCAL_SERVICES (cost, impressions, clicks like any
campaign) and the `local_services_lead` resource (a row per lead: type, status, charged, created). Before the Inspire performance view is
wired to an LSA account, this asks the real API what that customer id is (a client account, a manager?), what campaigns it holds, how many
LSA leads it has by month, type and status, and what it spent. Counts only: the lead's contact details, note and credit details are never
selected, so nothing about a person can come back. It changes nothing. Every part is soft: a refusal is returned as the answer, not raised.
"""
from __future__ import annotations

import datetime as dt
import re

MAX_ROWS_OUT = 200


def _soft(fn):
    try:
        return {"ok": True, "value": fn()}
    except Exception as e:                                                           # noqa: BLE001 (the refusal is the answer)
        return {"ok": False, "error": ("%s: %s" % (type(e).__name__, e))[:700]}


def _g(row, *path):
    for p in path:
        row = (row or {}).get(p) if isinstance(row, dict) else None
    return row


def q_children(cid):
    return ("SELECT customer_client.id, customer_client.descriptive_name, customer_client.manager, customer_client.status, customer_client.level "
            "FROM customer_client WHERE customer_client.level = 1")


def q_campaigns():
    return ("SELECT campaign.id, campaign.name, campaign.advertising_channel_type, campaign.status FROM campaign "
            "WHERE campaign.status != 'REMOVED'")


def q_campaign_months(start, end):
    return ("SELECT campaign.id, campaign.name, segments.month, metrics.cost_micros, metrics.impressions, metrics.clicks, metrics.conversions "
            "FROM campaign WHERE campaign.advertising_channel_type = 'LOCAL_SERVICES' AND segments.date BETWEEN '%s' AND '%s'" % (start, end))


def q_leads(since):
    return ("SELECT local_services_lead.id, local_services_lead.lead_type, local_services_lead.lead_status, local_services_lead.category_id, "
            "local_services_lead.service_id, local_services_lead.creation_date_time, local_services_lead.lead_charged "
            "FROM local_services_lead WHERE local_services_lead.creation_date_time >= '%s 00:00:00'" % since)


def _clients(rows):
    out = []
    for r in rows:
        c = r.get("customerClient") or {}
        out.append({"id": c.get("id"), "name": c.get("descriptiveName"), "manager": bool(c.get("manager")), "status": c.get("status"),
                    "level": c.get("level"), "currency": c.get("currencyCode"), "tz": c.get("timeZone")})
    return out[:MAX_ROWS_OUT]


def _campaigns(rows):
    return [{"id": _g(r, "campaign", "id"), "name": _g(r, "campaign", "name"), "type": _g(r, "campaign", "advertisingChannelType"),
             "status": _g(r, "campaign", "status")} for r in rows][:MAX_ROWS_OUT]


def _months(rows):
    agg = {}
    for r in rows:
        key = (str(_g(r, "campaign", "id")), str(_g(r, "campaign", "name")), str(_g(r, "segments", "month")))
        m = r.get("metrics") or {}
        a = agg.setdefault(key, [0.0, 0, 0, 0.0])
        a[0] += float(m.get("costMicros") or 0) / 1e6
        a[1] += int(m.get("impressions") or 0)
        a[2] += int(m.get("clicks") or 0)
        a[3] += float(m.get("conversions") or 0)
    return [{"campaign": k[1], "month": k[2], "cost": round(v[0], 2), "impressions": v[1], "clicks": v[2], "conversions": round(v[3], 2)}
            for k, v in sorted(agg.items(), key=lambda kv: (kv[0][2], kv[0][1]))][:MAX_ROWS_OUT]


def _leads(rows):
    """Counts by month, lead type and status; the ids are counted, never returned."""
    agg, charged, newest = {}, 0, ""
    for r in rows:
        l = r.get("localServicesLead") or {}
        created = str(l.get("creationDateTime") or "")
        key = (created[:7], str(l.get("leadType") or ""), str(l.get("leadStatus") or ""))
        agg[key] = agg.get(key, 0) + 1
        charged += 1 if l.get("leadCharged") else 0
        newest = max(newest, created)
    return {"total": len(rows), "charged": charged, "newest": newest[:10],
            "byMonthTypeStatus": [{"month": k[0], "type": k[1], "status": k[2], "leads": n} for k, n in sorted(agg.items())][:MAX_ROWS_OUT]}


def probe(account, search, today=None):
    """`search(customer_id, gaql)` is one Google Ads query returning its rows. `account` is the 10 digit customer id (dashes allowed)."""
    cid = re.sub(r"\D", "", str(account))
    end = today or dt.date.today()
    start = (end - dt.timedelta(days=365)).isoformat()
    out = {"account": cid}
    out["customer"] = _soft(lambda: _clients(search(cid, "SELECT customer_client.id, customer_client.descriptive_name, customer_client.manager, "
                                                      "customer_client.status, customer_client.level, customer_client.currency_code, customer_client.time_zone "
                                                      "FROM customer_client WHERE customer_client.level = 0")))
    out["children"] = _soft(lambda: _clients(search(cid, q_children(cid))))
    out["campaigns"] = _soft(lambda: _campaigns(search(cid, q_campaigns())))
    out["lsaCampaignMonths"] = _soft(lambda: _months(search(cid, q_campaign_months(start, end.isoformat()))))
    out["lsaLeads"] = _soft(lambda: _leads(search(cid, q_leads(start))))
    return out

"""The admin probe of Local Services Ads through the Google Ads API (tracker/paid_gads_lsa_probe.py). No network."""
import datetime as dt
import os
import sys

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tracker import paid_gads_lsa_probe as pr  # noqa: E402


def fake(rows):
    asked = []

    def search(cid, gaql):
        asked.append((cid, gaql))
        for needle, out in rows.items():
            if needle in gaql:
                if isinstance(out, Exception):
                    raise out
                return out
        return []
    return search, asked


def test_it_reads_the_account_its_campaigns_lsa_spend_by_month_and_lead_counts_and_never_asks_for_a_persons_details():
    search, asked = fake({
        "FROM campaign WHERE campaign.status": [{"campaign": {"id": "5", "name": "LSA Cherry Hill", "advertisingChannelType": "LOCAL_SERVICES", "status": "ENABLED"}}],
        "segments.month": [{"campaign": {"id": "5", "name": "LSA Cherry Hill"}, "segments": {"month": "2026-11-01"},
                            "metrics": {"costMicros": "2500000", "impressions": "100", "clicks": "9", "conversions": 4}}],
        "FROM local_services_lead": [{"localServicesLead": {"leadType": "PHONE_CALL", "leadStatus": "BOOKED", "creationDateTime": "2026-11-03 10:00:00", "leadCharged": True}},
                                     {"localServicesLead": {"leadType": "MESSAGE", "leadStatus": "NEW", "creationDateTime": "2026-11-20 09:00:00"}}],
        "customer_client.level = 0": [{"customerClient": {"id": "9234050749", "descriptiveName": "Inspire LSA", "manager": False, "status": "ENABLED"}}],
    })
    out = pr.probe("923-405-0749", search, today=dt.date(2026, 12, 18))
    assert out["account"] == "9234050749" and {c for c, _ in asked} == {"9234050749"}
    assert out["customer"]["value"][0]["name"] == "Inspire LSA"
    assert out["campaigns"]["value"][0]["type"] == "LOCAL_SERVICES"
    assert out["lsaCampaignMonths"]["value"] == [{"campaign": "LSA Cherry Hill", "month": "2026-11-01", "cost": 2.5, "impressions": 100, "clicks": 9, "conversions": 4.0}]
    leads = out["lsaLeads"]["value"]
    assert leads["total"] == 2 and leads["charged"] == 1 and leads["newest"] == "2026-11-20"
    assert {"month": "2026-11", "type": "PHONE_CALL", "status": "BOOKED", "leads": 1} in leads["byMonthTypeStatus"]
    text = " ".join(g for _, g in asked).lower()
    assert "contact_details" not in text and "note" not in text and "credit_details" not in text


def test_a_refusal_is_the_answer_not_an_error():
    search, _ = fake({"FROM local_services_lead": RuntimeError("Google Ads answered 403: not allowed")})
    out = pr.probe("9234050749", search, today=dt.date(2026, 12, 18))
    assert out["lsaLeads"]["ok"] is False and "403" in out["lsaLeads"]["error"] and out["campaigns"]["ok"]


def _client(email):
    import app as appmod
    c = appmod.app.test_client()
    with c.session_transaction() as sess:
        sess["google_user"] = {"email": email, "name": "T"}
    return c


def test_the_route_is_admin_only_and_wants_a_ten_digit_id():
    assert _client("not-an-admin@position2.com").get("/p2/paid-marketing/api/gads-lsa-probe?account=9234050749").status_code in (302, 401, 403)
    assert _client("divith.k@position2.com").get("/p2/paid-marketing/api/gads-lsa-probe?account=12").status_code == 400

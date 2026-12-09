"""Routine Checks: the catalog and the sweep (tracker/paid_routine*.py)."""
import datetime as dt

import pytest

from tracker import paid_gads_segments as gads
from tracker import paid_routine as r
from tracker import paid_routine_catalog as cat

ACCT = {"id": "1234567890", "name": "Acme", "currency": "USD"}


def test_the_catalog_is_complete_and_consistent():
    ids = [c["id"] for c in cat.CATALOG]
    assert len(ids) == len(set(ids)) >= 25
    for c in cat.CATALOG:
        assert c["cadence"] in dict(cat.CADENCES) and c["where"] in cat.WHERE and c["area"] in cat.AREAS and c["rule"] and c["what"] and c["cut"]
        assert c["where"] != "agent" or c["page"], c["id"]
    sections = {c["section"] for c in cat.CATALOG if c["section"]}
    assert sections == {k for k, _l in r.SECTIONS}
    s = cat.summary()
    assert s["total"] == len(ids) and sum(s["cadence"].values()) == len(ids) and sum(s["where"].values()) == len(ids)


def test_catalog_filters():
    assert {c["id"] for c in cat.filtered(cadence="daily")} >= {"pacing", "disapproved", "changes"}
    assert all(c["platform"] in ("meta", "both") for c in cat.filtered(platform="meta"))
    assert [c["id"] for c in cat.filtered(q="postal")] == ["metro"]
    assert all(c["where"] == "sweep" for c in cat.filtered(where="sweep"))


def geo_rows(*pairs):
    total_cost = sum(p[1] for p in pairs)
    total_conv = sum(p[2] for p in pairs)
    rows = [{"label": n, "cost": c, "conversions": v, "pctCost": c / total_cost, "pctConv": (v / total_conv) if total_conv else None} for n, c, v in pairs]
    return {"views": {"All": {"rows": rows, "total": {"cost": total_cost, "conversions": total_conv}}}}


def test_canada_outspending_the_us_is_caught():
    rep = geo_rows(("Canada", 6000.0, 30.0), ("United States", 4000.0, 60.0))
    out = r.country_section(rep, "US", "USD")
    levels = [(f["level"], f["text"]) for f in out["findings"]]
    assert any(l == "high" and "Canada is the biggest spender" in t and "United States" in t for l, t in levels)
    assert any("60% of the spend" in t and "outside US" in t for _l, t in levels)
    assert out["rows"][0]["label"] == "Canada" and out["rows"][0]["cpa"] == 200.0


def test_country_without_a_home_compares_spend_with_conversions_and_flags_dead_spend():
    out = r.country_section(geo_rows(("Canada", 5000.0, 10.0), ("United States", 4000.0, 50.0), ("Mexico", 1000.0, 0.0)), "", "USD")
    texts = " ".join(f["text"] for f in out["findings"])
    assert "Canada spends the most" in texts and "United States converts the most" in texts and "Mexico took 10% of the spend" in texts
    assert r.country_section(geo_rows(("United States", 100.0, 4.0)), "US", "USD")["findings"][0]["level"] == "info"
    clean = r.country_section(geo_rows(("United States", 9000.0, 60.0), ("Canada", 500.0, 5.0)), "us", "USD")
    assert clean["findings"] == []


def test_state_type_and_campaign_flags():
    st = r.state_section(geo_rows(("Texas", 100.0, 10.0), ("Ohio", 50.0, 0.0), ("Utah", 850.0, 40.0)), "USD")
    assert any("Ohio took 5%" in f["text"] for f in st["findings"])
    camps = r.read_campaigns([
        {"campaign": {"id": "1", "name": "Brand | Acme", "advertisingChannelType": "SEARCH", "status": "ENABLED"}, "metrics": {"costMicros": "1000000000", "conversions": 50}},
        {"campaign": {"id": "2", "name": "Generic leads", "advertisingChannelType": "SEARCH", "status": "ENABLED"}, "metrics": {"costMicros": "1000000000", "conversions": 0}},
        {"campaign": {"id": "3", "name": "PMax", "advertisingChannelType": "PERFORMANCE_MAX", "status": "ENABLED"}, "metrics": {"costMicros": "0", "conversions": 0}},
    ])
    assert len(camps) == 2
    ct = r.ctype_section(camps, "USD")
    assert {x["label"] for x in ct["rows"]} == {"Brand", "Non Brand"} and any(f["level"] == "high" and "Non Brand" in f["text"] for f in ct["findings"])
    cp = r.campaign_section(camps, "USD")
    assert any("Generic leads took 50%" in f["text"] and f["level"] == "high" for f in cp["findings"])


def test_placements_and_terms():
    def pl(name, kind, imp):
        return {"performanceMaxPlacementView": {"displayName": name, "placementType": kind}, "metrics": {"impressions": imp}}
    out = r.placements_section([pl("Game A", "MOBILE_APPLICATION", 300), pl("site.com", "WEBSITE", 700)])
    assert any("Mobile apps hold 30%" in f["text"] for f in out["findings"]) and any("site.com alone holds 70%" in f["text"] for f in out["findings"])
    assert r.placements_section([])["findings"][0]["level"] == "info"

    def term(t, cost, conv):
        return {"campaign": {"name": "C"}, "searchTermView": {"searchTerm": t}, "metrics": {"costMicros": str(int(cost * 1e6)), "clicks": 5, "conversions": conv}}
    t = r.terms_section([term("buy shoes", 700, 9), term("free shoes", 200, 0), term("shoe jobs", 100, 0)], "USD")
    assert [x["label"] for x in t["rows"]] == ["free shoes", "shoe jobs"] and t["totals"]["wasted"] == 300
    assert t["findings"][0]["level"] == "high" and "30%" in t["findings"][0]["text"]


def test_sweep_runs_every_section_and_a_failed_read_leaves_the_others(monkeypatch):
    calls = []

    def search(cid, q):
        calls.append(q.split(" FROM ")[1].split(" ")[0])
        if "performance_max_placement_view" in q:
            raise gads.GadsError("api", "Google Ads answered 500: nope")
        if "FROM campaign" in q:
            return [{"campaign": {"id": "1", "name": "Generic", "advertisingChannelType": "SEARCH", "status": "ENABLED"}, "metrics": {"costMicros": "5000000", "conversions": 1}}]
        return []
    monkeypatch.setattr(r.paid_geo, "report_for", lambda acct, level, s, e, **kw: geo_rows(("United States", 100.0, 4.0)))
    out = r.sweep_for("1234567890", start="2026-11-01", end="2026-11-30", home="US", accounts_fn=lambda: [ACCT], groups_fn=lambda: [], search_fn=search, store=object())
    assert [s["key"] for s in out["sections"]] == ["country", "state", "ctype", "campaign", "placements", "terms"]
    by = {s["key"]: s for s in out["sections"]}
    assert "nope" in by["placements"]["error"] and out["summary"]["failed"] == ["Performance Max placements"]
    assert by["country"]["cadence"] == "weekly" and by["terms"]["cadence"] == "weekly" and by["placements"]["cadence"] == "monthly"
    assert out["range"]["days"] == 30 and out["account"]["name"] == "Acme"
    assert calls.count("campaign") == 1


def test_the_default_range_is_the_last_30_complete_days(monkeypatch):
    seen = {}
    monkeypatch.setattr(r.paid_geo, "report_for", lambda acct, level, s, e, **kw: seen.update(s=s, e=e) or geo_rows(("United States", 1.0, 1.0)))
    r.sweep_for("1234567890", only=["country"], accounts_fn=lambda: [ACCT], groups_fn=lambda: [], search_fn=lambda *a: [], store=object(), today=dt.date(2026, 12, 9))
    assert (seen["s"], seen["e"]) == ("2026-11-09", "2026-12-08")


def test_an_mcc_is_refused():
    with pytest.raises(r.BadRequest):
        r.sweep_for("mcc-1", start="2026-11-01", end="2026-11-30", accounts_fn=lambda: [ACCT],
                    groups_fn=lambda: [{"id": "mcc-1", "name": "M", "currency": "USD", "accountIds": ["1234567890"]}], search_fn=lambda *a: [], store=object())

"""Conversion Goal Alert: the Tealium and Soteri Skin account rules (tracker/paid_convgoal_rules.py). No network."""
import datetime as dt

from tracker import paid_convgoal_monitor as cg
from tracker import paid_convgoal_rules as r

TODAY = dt.date(2026, 12, 9)
NOW = dt.datetime(2026, 12, 9, 6, 0, tzinfo=dt.timezone.utc)
TEAL = {"id": "111", "name": "Tealium - Search", "platform": "google", "currency": "USD"}
SOTERI = {"id": "222", "name": "Soteri Skin", "platform": "google", "currency": "USD"}


def series(**spans):
    """{date: conversions} where each keyword is days a..b before today, e.g. w1=70 spreads 70 over the last 7 days."""
    out = {}
    plan = {"w1": (1, 7), "w2": (8, 14), "w3": (15, 21), "d1": (1, 1), "d2_4": (2, 4)}
    for k, total in spans.items():
        a, b = plan[k]
        for n in range(a, b + 1):
            out[(TODAY - dt.timedelta(days=n)).isoformat()] = total / (b - a + 1)
    return out


def read(account, campaigns=None):
    return {"today": TODAY, "account": account, "campaigns": {k: {"name": n, "days": d} for k, (n, d) in (campaigns or {}).items()}}


def test_the_rules_are_found_by_account_name():
    assert r.rule_for("Tealium - Search")["id"] == "tealium" and r.rule_for("SOTERI SKIN (US)")["id"] == "soteri"
    assert r.rule_for("Gentle Dental") is None and r.rule_for("") is None


def test_tealium_a_fall_of_30_percent_against_the_average_of_the_two_weeks_before():
    rule = r.rule_for("tealium")
    inside = r.judge_account(read(series(w1=71, w2=100, w3=100)), TEAL, rule)                  # down 29%: quiet
    assert inside == []
    out = r.judge_account(read(series(w1=70, w2=100, w3=100)), TEAL, rule)                     # down 30%
    (i,) = out
    assert i["kind"] == "down" and i["level"] == "medium" and i["fingerprint"] == "convrule:111:account"
    assert "down 30%" in i["title"] and "the average of the 2 weeks before" in i["title"] and "70 conversions against 100 a week" in i["detail"]
    assert i["data"]["change"] == -30 and i["data"]["scope"] == "account"


def test_tealium_the_baseline_is_the_average_of_both_earlier_weeks():
    rule = r.rule_for("tealium")
    (i,) = r.judge_account(read(series(w1=130, w2=60, w3=140)), TEAL, rule)                    # an average of 100, so 130 is up 30%
    assert i["kind"] == "up" and i["data"]["base"] == 100.0 and i["data"]["change"] == 30


def test_a_big_move_is_high_and_a_small_volume_is_left_alone():
    rule = r.rule_for("tealium")
    (i,) = r.judge_account(read(series(w1=40, w2=100, w3=100)), TEAL, rule)                    # down 60% = twice the threshold
    assert i["level"] == "high"
    assert r.judge_account(read(series(w1=1, w2=4, w3=4)), TEAL, rule) == []                  # four a week down to one: too few to judge
    (z,) = r.judge_account(read(series(w1=20)), TEAL, rule)                                    # nothing before, 20 now
    assert z["kind"] == "up" and z["level"] == "high" and "up from none" in z["title"]


def test_tealium_is_split_by_campaign():
    rule = r.rule_for("tealium")
    camps = {"1": ("Brand", series(w1=6, w2=20, w3=20)), "2": ("Generic", series(w1=50, w2=50, w3=50)), "3": ("Tiny", series(w1=0, w2=2, w3=2))}
    out = r.judge_account(read(series(w1=62, w2=72, w3=72), camps), TEAL, rule)
    by = {i["fingerprint"]: i for i in out}
    assert set(by) == {"convrule:111:c:1"}                                                      # the account moved 17% (quiet); only Brand moved 70%
    b = by["convrule:111:c:1"]
    assert b["title"].startswith("Brand (campaign): conversions down 70%") and b["data"]["campaign"] == "Brand" and b["level"] == "high" and b["data"]["scope"] == "campaign"
    both = r.judge_account(read(series(w1=30, w2=100, w3=100), camps), TEAL, rule)
    assert [i["fingerprint"] for i in both][0] == "convrule:111:account" and len(both) == 2


def test_soteri_yesterday_against_the_average_of_the_three_days_before():
    rule = r.rule_for("soteri skin")
    # d2_4 is spread over 3 days, so 30 is an average of 10 a day
    out = r.judge_account(read(series(d1=14, d2_4=30)), SOTERI, rule)                         # up 40%
    (i,) = out
    assert i["kind"] == "up" and i["data"]["change"] == 40 and "yesterday: 14 conversions against 10 a day" in i["detail"].lower()
    assert "the average of the 3 days before" in i["title"]
    assert r.judge_account(read(series(d1=13, d2_4=30)), SOTERI, rule) == []                  # up 30%
    (d,) = r.judge_account(read(series(d1=5, d2_4=30)), SOTERI, rule)                          # down 50%
    assert d["kind"] == "down" and d["level"] == "medium"
    (h,) = r.judge_account(read(series(d1=2, d2_4=30)), SOTERI, rule)                          # down 80%: twice the threshold
    assert h["level"] == "high"


def test_soteri_has_no_campaign_split():
    rule = r.rule_for("soteri skin")
    camps = {"1": ("Brand", series(d1=0, d2_4=30))}
    out = r.judge_account(read(series(d1=5, d2_4=30), camps), SOTERI, rule)
    assert [i["fingerprint"] for i in out] == ["convrule:222:account"]


def test_the_monitor_uses_the_rule_for_these_accounts_and_the_goal_check_for_the_rest():
    calls = []

    def search(cid, q):
        calls.append((cid, q.split(" FROM ")[1].split(" ")[0]))
        if "FROM customer" in q and "time_zone" in q:
            return [{"customer": {"timeZone": "UTC"}, "segments": {"date": d}, "metrics": {"conversions": v, "costMicros": "1000000"}}
                    for d, v in series(w1=70, w2=100, w3=100).items()]
        if "FROM campaign" in q:
            return [{"campaign": {"id": "1", "name": "Brand"}, "segments": {"date": d}, "metrics": {"conversions": v}} for d, v in series(w1=10, w2=20, w3=20).items()]
        return []
    spec = cg.make_spec(search_fn=search, list_fn=lambda: [dict(TEAL), {"id": "333", "name": "Gentle Dental", "currency": "USD"}], now_fn=lambda: NOW)
    got = spec["collect"]([{"id": "111", "name": "Tealium - Search", "platform": "google"}, {"id": "333", "name": "Gentle Dental", "platform": "google"}], [])
    fps = sorted(i["fingerprint"] for i in got["issues"])
    assert fps == ["convrule:111:account", "convrule:111:c:1"] and got["okIds"] == {"111", "333"}
    assert ("111", "campaign") in calls and ("333", "conversion_action") in calls and ("333", "campaign") not in calls

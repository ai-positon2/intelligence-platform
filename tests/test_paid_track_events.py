"""Tracking & Data Health: the pixel's events one by one (Meta) and a conversion action that drops or stops sooner (Google). Written after Soteri Skin's pixel showed a blocked Purchase event
and a quiet Add to cart while the pixel itself kept firing, which nothing alerted. No network, no clock."""
import datetime as dt
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tracker import paid_track as t  # noqa: E402
from tracker import paid_track_math as m  # noqa: E402
from tests.test_paid_track_math import NOW, TODAY, acct, action, days, rules, run  # noqa: E402


def series(per_day, recent=None, recent_days=0):
    """30 whole days before TODAY of an event's count: `per_day` a day, `recent` a day for the last `recent_days` days."""
    return [{"date": (TODAY - dt.timedelta(days=b)).isoformat(), "conv": (recent if recent is not None and b <= recent_days else per_day)} for b in range(30, 0, -1)]


def meta(events, **kw):
    return run(acct(pixels=[{"id": "1", "name": "Pixel", "lastFired": "2026-10-20T11:30:00+0000", "unavailable": False}], events=events, **kw), platform="meta")


def test_the_pixel_fires_and_the_purchase_event_went_quiet_is_a_high_finding_naming_the_event():
    r = meta({"PageView": series(1500), "Purchase": series(9, recent=0, recent_days=3), "ViewContent": series(700)})
    [f] = [f for f in r["findings"] if f["rule"] == "event_stopped"]
    assert f["level"] == "high" and f["key"] == "event:Purchase" and '"Purchase"' in f["title"] and "3 days" in f["title"] and "pixel is alive" in f["detail"]
    assert "Diagnostics" in f["fix"] and r["status"] == "fix"
    assert next(c for c in r["checks"] if c["key"] == "events")["state"] == "problem"


def test_a_quiet_but_not_key_event_is_medium_and_a_slow_event_is_judged_over_seven_days():
    r = meta({"PageView": series(1500), "Search": series(9, recent=0, recent_days=3)})
    assert [(f["key"], f["level"]) for f in r["findings"] if f["rule"] == "event_stopped"] == [("event:Search", "medium")]
    slow = meta({"PageView": series(1500), "Lead": series(1.0, recent=0, recent_days=3)})                         # 3 expected in 3 days: not enough to call a stop
    assert [f for f in slow["findings"] if f["rule"] == "event_stopped"] == []
    week = meta({"PageView": series(1500), "Lead": series(1.0, recent=0, recent_days=7)})
    assert [f["title"] for f in week["findings"] if f["rule"] == "event_stopped"] == ['The pixel event "Lead" stopped arriving: nothing in 7 days']


def test_an_event_that_fell_by_four_fifths_is_a_drop_and_one_that_halved_is_left_alone():
    r = meta({"PageView": series(1500), "AddToCart": series(10, recent=1.5, recent_days=7)})
    [f] = [f for f in r["findings"] if f["rule"] == "event_drop"]
    assert f["key"] == "eventdrop:AddToCart" and f["level"] == "medium" and "fell 85 percent" in f["title"]
    assert [f for f in meta({"PageView": series(1500), "AddToCart": series(10, recent=5, recent_days=7)})["findings"] if f["rule"].startswith("event")] == []


def test_when_the_whole_pixel_is_silent_the_events_are_not_each_reported_the_pixel_check_owns_it():
    r = meta({"PageView": series(1500, recent=0, recent_days=7), "Purchase": series(9, recent=0, recent_days=7)})
    assert [f for f in r["findings"] if f["rule"].startswith("event")] == []
    assert "pixel itself being silent" in next(c for c in r["checks"] if c["key"] == "events")["note"]


def test_an_event_nobody_pays_for_is_not_judged_without_spend_and_unread_events_are_unknown():
    nospend = meta({"PageView": series(1500), "Purchase": series(9, recent=0, recent_days=3)}, days=days(3, cost=0.0))
    assert [f for f in nospend["findings"] if f["rule"].startswith("event")] == []
    unread = meta(None)
    assert next(c for c in unread["checks"] if c["key"] == "events")["state"] == "unknown" and [f for f in unread["findings"] if f["rule"].startswith("event")] == []


def test_a_healthy_pixel_is_clean_and_the_check_counts_the_events_it_judged():
    r = meta({"PageView": series(1500), "Purchase": series(9), "Add to cart": series(0.2)})
    c = next(c for c in r["checks"] if c["key"] == "events")
    assert c["state"] == "ok" and "2 events checked, 1 too quiet to judge" in c["note"] and [f for f in r["findings"] if f["rule"].startswith("event")] == []


def test_a_google_conversion_action_that_fell_while_the_others_held_is_a_drop_and_a_stop_is_seen_in_three_days():
    drop = run(acct(actions=[action("1", "Form fill", 2.0, recent=0.2), action("2", "Phone call", 1.0)]))
    [f] = [f for f in drop["findings"] if f["rule"] == "action_drop"]
    assert f["key"] == "actiondrop:1" and "fell 90 percent" in f["title"] and f["level"] == "high"            # it carried two thirds of the conversions
    fast = run(acct(actions=[{"id": "1", "name": "Chat", "status": "ENABLED", "type": "WEBPAGE", "primary": True, "days": series(2.0, recent=0, recent_days=3)}, action("2", "Phone call", 1.0)]))
    assert [(f["rule"], f["title"]) for f in fast["findings"]] == [("action_stopped", 'The conversion action "Chat" recorded nothing in 3 days')]


def test_a_single_action_account_is_left_to_the_account_rules_not_reported_twice():
    only = run(acct(days=days(3, recent_conv=0, recent_days=3), actions=[action("1", "Form fill", 3.0, recent=0)]))
    assert rules(only) == ["no_conv"]


def test_the_stats_rows_are_added_up_by_day_across_pixels_and_events_are_ordered():
    rows = [{"start_time": "2026-10-19T00:00:00+0000", "data": [{"value": "PageView", "count": "10"}, {"value": "Purchase", "count": 2}]},
            {"start_time": "2026-10-19T01:00:00+0000", "data": [{"value": "PageView", "count": 5}]}, {"start_time": "", "data": [{"value": "X", "count": 1}]},
            {"start_time": "2026-10-20T00:00:00+0000", "data": [{"value": "Purchase", "count": "1"}, {"value": "", "count": 9}]}]
    one = t.parse_event_days(rows)
    assert one == {"PageView": {"2026-10-19": 15.0}, "Purchase": {"2026-10-19": 2.0, "2026-10-20": 1.0}}
    both = t.events_of([one, {"Purchase": {"2026-10-19": 3.0}}])
    assert both["Purchase"] == [{"date": "2026-10-19", "conv": 5.0}, {"date": "2026-10-20", "conv": 1.0}] and both["PageView"] == [{"date": "2026-10-19", "conv": 15.0}]


def test_the_meta_read_asks_each_pixel_for_its_events_and_a_refusal_leaves_the_events_unread_not_the_account():
    asked = []

    def pages(path, params):
        asked.append((path, params.get("aggregation")))
        if path.endswith("/adspixels"):
            return [{"id": "77", "name": "Site", "last_fired_time": "2026-10-20T10:00:00+0000"}]
        if path.endswith("/stats"):
            return [{"start_time": "2026-10-19T00:00:00+0000", "data": [{"value": "Purchase", "count": 4}]}]
        return []
    got = t.read_meta_account("act_1", pages, NOW)
    assert ("/77/stats", "event") in asked and got["events"] == {"Purchase": [{"date": "2026-10-19", "conv": 4.0}]} and got["warnings"] == []

    def refusing(path, params):
        if path.endswith("/stats"):
            raise RuntimeError("Meta says no")
        return pages(path, params)
    bad = t.read_meta_account("act_1", refusing, NOW)
    assert bad["events"] is None and bad["pixels"] and any("events the pixels received could not be read" in w for w in bad["warnings"])


def test_an_issue_is_opened_for_the_stopped_event_with_its_own_fingerprint():
    from tracker import paid_track_monitor as tm
    r = meta({"PageView": series(1500), "Purchase": series(9, recent=0, recent_days=3)})
    [i] = [i for i in tm.issues_of({"id": "act_1", "name": "Soteri", "platform": "meta"}, r) if i["kind"] == "event_stopped"]
    assert i["fingerprint"] == "track:act_1:event:Purchase" and i["level"] == "high" and "Purchase" in i["title"]

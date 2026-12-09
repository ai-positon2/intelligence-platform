"""Routine Checks: who ran what and when (tracker/paid_routine_ticks.py)."""
import datetime as dt

from tracker import paid_routine_ticks as t

UTC = dt.timezone.utc
WED = dt.datetime(2026, 12, 9, 10, 30, tzinfo=UTC)


class Store:
    def __init__(self):
        self.v = {}

    def state_get(self, key, default=None):
        return self.v.get(key, default)

    def state_set(self, key, value):
        self.v[key] = value


def test_period_starts():
    assert t.period_start("daily", WED) == dt.datetime(2026, 12, 9, tzinfo=UTC)
    assert t.period_start("weekly", WED) == dt.datetime(2026, 12, 7, tzinfo=UTC)          # the Monday
    assert t.period_start("monthly", WED) == dt.datetime(2026, 12, 1, tzinfo=UTC)


def test_green_inside_the_period_red_after_it():
    s = Store()
    st = t.set_tick("pacing", True, "ana@position2.com", s, now=WED)                       # daily
    assert st["ran"] and st["by"] == "ana@position2.com" and st["at"].startswith("2026-12-09T10:30")
    assert t.statuses(s, now=WED.replace(hour=23))["pacing"]["ran"] is True
    nxt = t.statuses(s, now=WED + dt.timedelta(days=1))["pacing"]
    assert nxt["ran"] is False and nxt["at"].startswith("2026-12-09")                       # red, with the last run still shown
    t.set_tick("kpi", True, "a", s, now=WED)                                               # weekly
    assert t.statuses(s, now=dt.datetime(2026, 12, 13, 23, tzinfo=UTC))["kpi"]["ran"] is True
    assert t.statuses(s, now=dt.datetime(2026, 12, 14, 1, tzinfo=UTC))["kpi"]["ran"] is False
    t.set_tick("audit", True, "a", s, now=WED)                                             # monthly
    assert t.statuses(s, now=dt.datetime(2026, 12, 31, tzinfo=UTC))["audit"]["ran"] is True
    assert t.statuses(s, now=dt.datetime(2027, 1, 1, tzinfo=UTC))["audit"]["ran"] is False


def test_unticking_clears_and_unknown_checks_are_refused():
    s = Store()
    t.set_tick("pacing", True, "a", s, now=WED)
    assert t.set_tick("pacing", False, "a", s, now=WED)["ran"] is False and "pacing" not in t.load(s)
    try:
        t.set_tick("nope", True, "a", s)
        assert False
    except KeyError:
        pass


def test_tick_many_and_the_summary():
    s = Store()
    assert t.tick_many(["country", "state", "bogus"], "a", s, now=WED) == ["country", "state"]
    stat = t.statuses(s, now=WED)
    assert stat["country"]["source"] == "sweep" and t.summary(stat)["weekly"]["ran"] == 2
    assert set(t.summary(stat)) == {"daily", "weekly", "monthly"}

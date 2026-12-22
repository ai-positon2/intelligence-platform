"""Everything that runs on a timer asks Claude Haiku 5.5, cheaply and inside a daily limit; a person waiting still gets Sonnet 5.5."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal

import pytest

import app as appmod
from tracker import ai_spend, market_radar_llm as llm, market_radar_monitor as mon, paid_feedback as pf, scheduled_ai

HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-5"
_REAL_SPENT_SINCE = ai_spend.spent_since                      # before the fixture replaces it


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    ai_spend.install()
    ai_spend.clear()
    monkeypatch.delenv("SCHEDULED_AI_DAILY_USD", raising=False)
    monkeypatch.setattr(ai_spend, "spent_since", lambda *a, **k: None)
    yield
    ai_spend.clear()


def _spent(monkeypatch, usd):
    monkeypatch.setattr(ai_spend, "spent_since", lambda source, hours=24, connect=None: Decimal(usd) if source == "schedule" else Decimal(0))


# ── the mark ──

def test_the_mark_reaches_new_threads_and_pools_and_ends_with_the_block():
    seen = []
    with scheduled_ai.run("Client Feedback Agent"):
        t = threading.Thread(target=lambda: seen.append(scheduled_ai.model(SONNET)))
        t.start()
        t.join()
        with ThreadPoolExecutor(max_workers=2) as ex:
            seen += list(ex.map(lambda _: scheduled_ai.model(SONNET), range(2)))
        assert ai_spend.current() == {"email": None, "agent": "Client Feedback Agent", "path": None, "source": "schedule"}
    assert seen == [HAIKU] * 3
    assert scheduled_ai.model(SONNET) == SONNET and not scheduled_ai.active()


def test_a_persons_request_is_not_a_scheduled_run():
    token = ai_spend.set_context("p@position2.com", "QA Agent", "/p2/x", "web")
    try:
        assert scheduled_ai.model(SONNET) == SONNET
    finally:
        ai_spend._CTX.reset(token)


# ── the shared call helpers ──

class _Json:
    """A fake client for call_json: records each request."""

    def __init__(self):
        self.seen = []
        outer = self

        class Messages:
            def create(self, **kw):
                outer.seen.append(("plain", kw))
                return outer.reply(kw)

        class Beta:
            class messages:
                @staticmethod
                def create(**kw):
                    outer.seen.append(("beta", kw))
                    return outer.reply(kw)

        self.messages, self.beta = Messages(), Beta()

    @staticmethod
    def reply(kw):
        block = type("B", (), {"type": "text", "text": "{}"})()
        return type("R", (), {"stop_reason": "end_turn", "model": kw["model"], "content": [block], "usage": None})()


def _ask(client):
    llm.call_json("s", "u", {"type": "object"}, model=SONNET, max_tokens=1200, stage="t", client=client)
    return client.seen[-1]


def test_call_json_is_haiku_on_a_timer_with_no_fallback_and_room_to_think():
    with scheduled_ai.run("Ad Copy Checker"):
        kind, kw = _ask(_Json())
    assert kind == "plain" and "fallbacks" not in kw
    assert kw["model"] == HAIKU and kw["max_tokens"] == llm.SCHEDULED_MIN_TOKENS


def test_call_json_is_unchanged_for_a_person():
    kind, kw = _ask(_Json())
    assert kind == "beta" and kw["fallbacks"] == "default" and kw["model"] == SONNET and kw["max_tokens"] == 1200


# ── the to-do list's tool loop ──

class _Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _Loop:
    """Asks for a tool every time until tool_choice says none. Keeps a copy of each request as it was sent."""

    def __init__(self):
        self.seen = []
        outer = self

        class Messages:
            def create(self, **kw):
                outer.seen.append(json.loads(json.dumps(kw, default=lambda o: o.__dict__)))
                if kw.get("tool_choice"):
                    return _Block(stop_reason="end_turn", content=[_Block(type="text", text="done")])
                call = _Block(type="tool_use", id="t%d" % len(outer.seen), name="search_slack", input={"query": "x"})
                return _Block(stop_reason="tool_use", content=[call])

        self.messages = Messages()


class _Tools:
    def __init__(self, size):
        self.size = size

    def search_slack(self, _args):
        return "r" * self.size


def _loop(size=100):
    client = _Loop()
    answer, _used = pf.run_loop([{"role": "user", "content": "q"}], client=client, tools=_Tools(size))
    assert answer == "done"
    return client.seen


def _marks(kw):
    return [b for m in kw["messages"] if isinstance(m["content"], list) for b in m["content"] if "cache_control" in b]


def test_a_scheduled_loop_is_haiku_with_fewer_rounds_and_a_cached_transcript():
    with scheduled_ai.run("Client Feedback Agent"):
        seen = _loop()
    assert len(seen) == pf.SCHEDULED_TOOL_ROUNDS + 1 and pf.SCHEDULED_TOOL_ROUNDS < pf.MAX_TOOL_ROUNDS
    assert {kw["model"] for kw in seen} == {HAIKU}
    assert all(kw["output_config"] == {"effort": "medium"} for kw in seen)
    assert all(kw["system"][0]["cache_control"] == {"type": "ephemeral"} for kw in seen)
    assert _marks(seen[0]) == []
    for n, kw in enumerate(seen[1:], 1):                     # one breakpoint, always on the newest result
        assert [b.get("tool_use_id") for b in _marks(kw)] == ["t%d" % n]


def test_a_scheduled_loop_stops_reading_at_its_cap():
    with scheduled_ai.run("Client Feedback Agent"):
        seen = _loop(size=pf.SCHEDULED_READ_CHARS // 2)
    assert len(seen) == 3 and seen[-1]["tool_choice"] == {"type": "none"}


def test_the_loop_for_a_person_is_sonnet_and_unchanged():
    seen = _loop(size=pf.SCHEDULED_READ_CHARS)
    assert len(seen) == pf.MAX_TOOL_ROUNDS + 1
    assert {kw["model"] for kw in seen} == {SONNET}
    assert all(isinstance(kw["system"], str) and "output_config" not in kw for kw in seen)
    assert _marks(seen[-1]) == []


def test_the_last_round_never_rewrites_the_system_prompt():
    seen = _loop()
    assert len({kw["system"] for kw in seen}) == 1
    assert "tool budget is used up" in seen[-1]["messages"][-1]["content"][-1]["text"]


# ── the daily limit ──

@pytest.mark.parametrize("raw,limit", [("", "2"), ("0.5", "0.5"), ("0", "0"), ("abc", "2"), ("-3", "2"), ("NaN", "2")])
def test_the_daily_limit(monkeypatch, raw, limit):
    monkeypatch.setenv("SCHEDULED_AI_DAILY_USD", raw)
    assert scheduled_ai.daily_limit() == Decimal(limit)


def test_the_limit_stops_a_job_once_spent_and_not_before(monkeypatch):
    _spent(monkeypatch, "1.99")
    assert scheduled_ai.allowed("x")
    _spent(monkeypatch, "2.00")
    assert not scheduled_ai.allowed("x")


def test_with_no_spend_log_jobs_still_run():
    assert scheduled_ai.remaining() is None and scheduled_ai.allowed("x")


def test_one_runs_own_limit_is_cut_to_what_is_left(monkeypatch):
    _spent(monkeypatch, "1.50")
    assert scheduled_ai.run_limit(25.0) == 25.0              # a person's run keeps its own limit
    with scheduled_ai.run("Liine Call Log"):
        assert scheduled_ai.run_limit(25.0) == 0.5
        assert scheduled_ai.run_limit(0.1) == 0.1


def test_recent_spend_is_read_for_the_source_and_window_asked():
    asked = []

    class Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, args=None):
            asked.append((sql, args))

        def fetchone(self):
            return (Decimal("0.42"),)

    class Conn:
        def cursor(self):
            return Cur()

        def commit(self):
            pass

        def close(self):
            pass

    assert _REAL_SPENT_SINCE("schedule", hours=24, connect=Conn) == Decimal("0.42")
    sql, args = asked[-1]
    assert "source = %s" in sql and args == ("schedule", "24")


# ── the four jobs ──

def test_the_daily_to_do_runs_marked_and_the_limit_stops_it(monkeypatch):
    from tracker import paid_dailytodo_canvas as dtc
    seen = []

    class Store:
        def claim(self, *a):
            return True

        def release(self, *a):
            pass

    monkeypatch.setattr(appmod, "_mon_store", lambda: Store())
    monkeypatch.setattr(dtc, "next_run", lambda store, now: "hourly")

    def rows():
        seen.append((scheduled_ai.active(), ai_spend.current()["agent"]))
        raise RuntimeError("stop here")
    monkeypatch.setattr(appmod, "_am_rows", rows)
    appmod._todo_run("schedule")
    assert seen == [(True, "Client Feedback Agent")]
    _spent(monkeypatch, "5")
    appmod._todo_run("schedule")
    assert len(seen) == 1
    assert not scheduled_ai.active()


def test_the_weekly_copy_check_runs_marked_and_drops_claude_over_the_limit(monkeypatch):
    from tracker import paid_copycheck_weekly as ccw
    seen = []

    class Store:
        def claim(self, *a):
            return True

        def release(self, *a):
            pass

    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(appmod, "_mon_store", lambda: Store())
    monkeypatch.setattr(appmod, "_mon_inventory", lambda: ([], {}, []))
    monkeypatch.setattr(appmod, "_mon_deliver", lambda: None)
    monkeypatch.setattr(ccw, "run", lambda *a, **k: seen.append((scheduled_ai.active(), k["proofread_fn"] is not None, k["referee_fn"] is not None)))
    appmod._ccw_run("schedule", "https://x")
    _spent(monkeypatch, "5")
    appmod._ccw_run("schedule", "https://x")
    assert seen == [(True, True, True), (True, False, False)]


def test_the_hourly_call_log_reads_marked(monkeypatch):
    from tracker import liine_calls as lc, liine_calls_job as job, liine_calls_store as store
    seen = []
    monkeypatch.setattr(lc, "BRANDS", [{"key": "a", "sheet": "s"}])
    monkeypatch.setattr(store, "get_sync", lambda *a: None)
    monkeypatch.setattr(job, "sheet_modified", lambda *a: None)
    monkeypatch.setattr(job, "due", lambda *a: "new")
    monkeypatch.setattr(job, "sync", lambda *a, **k: seen.append((scheduled_ai.active(), ai_spend.current()["agent"])))
    assert job.scheduled(drive=object()) == {"a": "new"}
    assert seen == [(True, "Liine Call Log")]


def test_the_weekly_radar_update_starts_marked_and_waits_over_the_limit(monkeypatch):
    seen, state = [], []

    class Store:
        def advisory_lock(self, key):
            import contextlib
            return contextlib.nullcontext(True)

        def running_collections(self):
            return False

        def monitored_clients(self):
            return [{"client_id": 1, "owner_email": "o@position2.com", "settings": {"monitor": {"enabled": True}}}]

        def set_monitor_state(self, cid, s):
            state.append(s)

    def start(cid, owner):
        seen.append(scheduled_ai.active())
        return 7

    now = datetime(2026, 12, 21, 8, tzinfo=timezone.utc)
    _spent(monkeypatch, "5")
    assert "skipped" in mon.tick(store=Store(), now=now, start=start)
    assert seen == [] and state == []                        # not marked as done: it starts once there is room
    _spent(monkeypatch, "0")
    assert mon.tick(store=Store(), now=now, start=start)["run_id"] == 7
    assert seen == [True]


def test_a_web_search_on_a_timer_is_haiku(monkeypatch):
    from tracker import claude_websearch as cw
    seen = []

    class Client:
        class messages:
            @staticmethod
            def stream(**kw):
                seen.append(kw["model"])
                raise RuntimeError("enough")

    monkeypatch.setattr(cw, "_client", lambda timeout: Client())
    with scheduled_ai.run("Market Radar"):
        cw.ask("s", "u")
    timed = list(seen)
    cw.ask("s", "u")
    assert timed and set(timed) == {HAIKU} and set(seen[len(timed):]) == {SONNET}

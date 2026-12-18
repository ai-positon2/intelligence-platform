"""AI spend: pricing, who and which agent, the SDK hook, thread carry."""
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from tracker import ai_spend as S


def U(**k):
    base = dict(input_tokens=0, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0)
    base.update(k)
    return base


def test_model_family_wins_longest_match():
    assert S.model_key("claude-sonnet-5-5") == "claude-sonnet-5-5"
    assert S.model_key("claude-sonnet-5-5-20261001") == "claude-sonnet-5-5"
    assert S.model_key("claude-sonnet-5") == "claude-sonnet-5"
    assert S.model_key("claude-opus-5-5") == "claude-opus-5-5"
    assert S.model_key("gpt-5") is None


def test_model_family_match_does_not_depend_on_order(monkeypatch):
    monkeypatch.setattr(S, "MODEL_RATES", dict(reversed(list(S.MODEL_RATES.items()))))
    assert S.model_key("claude-sonnet-5-5-20261001") == "claude-sonnet-5-5"
    assert S.model_key("claude-sonnet-5-20261001") == "claude-sonnet-5"
    assert S.model_key("") is None


def test_prices_match_the_list():
    n = S.usage_numbers(U(input_tokens=1_000_000, output_tokens=1_000_000))
    assert S.cost_usd("claude-opus-5-5", n) == Decimal("24")
    assert S.cost_usd("claude-sonnet-5-5", n) == Decimal("12")
    assert S.cost_usd("claude-sonnet-5", n) == Decimal("12")
    assert S.cost_usd("claude-haiku-5-5", S.usage_numbers(U(input_tokens=50_000, output_tokens=1_000_000))) == Decimal("0.505")
    assert S.cost_usd("claude-fable-5-2", n) == Decimal("48")


def test_cache_reads_writes_and_searches():
    n = S.usage_numbers(dict(input_tokens=0, output_tokens=0, cache_read_input_tokens=1_000_000,
                             cache_creation_input_tokens=2_000_000,
                             cache_creation={"ephemeral_5m_input_tokens": 1_000_000, "ephemeral_1h_input_tokens": 1_000_000},
                             server_tool_use={"web_search_requests": 3}))
    # sonnet 5.5: read 0.10 + 5m write 2.50 + 1h write 4 + 3 searches 0.03
    assert S.cost_usd("claude-sonnet-5-5", n) == Decimal("6.63")
    # no breakdown: the whole write is 5-minute
    n2 = S.usage_numbers(U(cache_creation_input_tokens=1_000_000))
    assert S.cost_usd("claude-sonnet-5-5", n2) == Decimal("2.5")


def test_haiku_long_prompt_tier_and_batch_and_fast():
    n = S.usage_numbers(U(input_tokens=150_000))
    assert S.cost_usd("claude-haiku-5-5", n) == Decimal("0.075")       # 150k x 0.50, not x 0.10
    nb = S.usage_numbers(dict(U(input_tokens=1_000_000), service_tier="batch"))
    assert S.cost_usd("claude-opus-5-5", nb) == Decimal("2")
    nf = S.usage_numbers(dict(U(input_tokens=1_000_000), speed="fast"))
    assert S.cost_usd("claude-opus-5-5", nf) is None


def test_unknown_model_is_unpriced_not_guessed():
    rows = []
    S._sink = rows.append
    try:
        S.record({"model": "claude-mystery-9", "usage": U(input_tokens=10, output_tokens=5)})
    finally:
        S._sink = None
    assert rows[0]["usd"] is None and rows[0]["priced"] is False and rows[0]["input_tokens"] == 10


def test_paths_name_their_agent(monkeypatch):
    monkeypatch.setattr(S, "_PAGE_AGENTS", list(S._PAGE_AGENTS))   # put the app's registration back afterwards
    S.page_agents([("/p2/paid-marketing/master-agent", "Master Agent"),
                   ("/p2/strategic-agents/company-people-intelligence", "Contact Finder")])
    assert S.agent_for_path("/p2/paid-marketing/api/strategy/build") == "Strategy & Campaign Book"
    assert S.agent_for_path("/p2/paid-marketing/api/liine/calls/agent") == "Liine Call Log"
    assert S.agent_for_path("/p2/paid-marketing/api/liine/report") == "Liine Lead Analysis"
    assert S.agent_for_path("/p2/strategic-agents/company-people-intelligence/chat") == "Contact Finder"
    assert S.agent_for_path("/p2/strategic-agents/company-people-intelligenceX") is None
    assert S.agent_for_path("/p2/admin/market-radar/api/run") == "Market Radar"
    assert S.agent_for_path("/api/vimi/ask") == "Vimi"
    assert S.agent_for_path("/p2/hub") is None


def test_context_person_and_agent_on_the_row():
    rows = []
    S._sink = rows.append
    try:
        tok = S.set_context("Someone@Position2.com", "QA Agent", "/p2/paid-marketing/api/qa/run", "web")
        S.record({"model": "claude-sonnet-5-5", "usage": U(input_tokens=1000, output_tokens=100)})
        S._CTX.reset(tok)
        S.record({"model": "claude-sonnet-5-5", "usage": U(input_tokens=1, output_tokens=1)})
    finally:
        S._sink = None
    assert rows[0]["email"] == "someone@position2.com" and rows[0]["agent"] == "QA Agent"
    assert rows[0]["usd"] == Decimal("0.003")
    assert rows[1]["email"] == S.SCHEDULED and rows[1]["agent"] == S.UNATTRIBUTED


def test_attributed_overrides_and_restores():
    rows = []
    S._sink = rows.append
    try:
        tok = S.set_context("a@position2.com", "Vimi")
        with S.attributed("b@position2.com", "Master Agent", "resumed"):
            S.record({"model": "claude-opus-5-5", "usage": U(output_tokens=1)})
        S.record({"model": "claude-opus-5-5", "usage": U(output_tokens=1)})
        S._CTX.reset(tok)
    finally:
        S._sink = None
    assert (rows[0]["email"], rows[0]["agent"], rows[0]["source"]) == ("b@position2.com", "Master Agent", "resumed")
    assert (rows[1]["email"], rows[1]["agent"]) == ("a@position2.com", "Vimi")


def test_stack_names_the_agent_when_nothing_set():
    rows = []
    S._sink = rows.append
    try:
        g = {"__name__": "tracker.sci_identify", "S": S, "U": U}
        exec("def call():\n    S.record({'model': 'claude-sonnet-5', 'usage': U(output_tokens=1)})\n", g)
        g["call"]()
        g2 = {"__name__": "app", "S": S, "U": U}
        exec("def _ccw_run():\n    S.record({'model': 'claude-sonnet-5', 'usage': U(output_tokens=1)})\n", g2)
        g2["_ccw_run"]()
    finally:
        S._sink = None
    assert rows[0]["agent"] == "Social Media Intelligence"
    assert rows[1]["agent"] == "Ad Copy Checker"


def test_a_message_with_no_usage_is_skipped():
    rows = []
    S._sink = rows.append
    try:
        S.record({"model": "claude-opus-5-5"})
        S.record(None)
    finally:
        S._sink = None
    assert rows == []


# ── The hook on the real SDK classes, with the network call faked ─────────────
@pytest.fixture
def hooked(monkeypatch):
    S.install()
    rows = []
    monkeypatch.setattr(S, "_sink", rows.append)
    return rows


def test_install_is_idempotent_and_hooks_create_and_streams():
    S.install()
    from anthropic.resources.messages import messages as m
    from anthropic.resources.beta.messages import messages as bm
    from anthropic.lib.streaming import _messages as sm, _beta_messages as sbm
    assert getattr(m.Messages.create, "_ai_spend", False)
    assert getattr(bm.Messages.create, "_ai_spend", False)
    assert getattr(sm.MessageStream.get_final_message, "_ai_spend", False)
    assert getattr(sbm.BetaMessageStream.get_final_message, "_ai_spend", False)
    assert S.install() == []          # second call patches nothing again


def test_create_is_recorded_once_and_returns_the_message(hooked, monkeypatch):
    import anthropic
    from anthropic.types import Message, Usage
    msg = Message(id="m", type="message", role="assistant", model="claude-sonnet-5-5", content=[],
                  stop_reason="end_turn", stop_sequence=None, usage=Usage(input_tokens=2000, output_tokens=300))
    client = anthropic.Anthropic(api_key="x")
    monkeypatch.setattr(client.messages, "_post", lambda *a, **k: msg)
    tok = S.set_context("p@position2.com", "QA Agent")
    try:
        got = client.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[{"role": "user", "content": "hi"}])
    finally:
        S._CTX.reset(tok)
    assert got is msg
    assert len(hooked) == 1 and hooked[0]["usd"] == Decimal("0.007") and hooked[0]["agent"] == "QA Agent"


def test_a_failing_call_still_raises_and_records_nothing(hooked, monkeypatch):
    import anthropic
    client = anthropic.Anthropic(api_key="x")

    def boom(*a, **k):
        raise RuntimeError("api down")
    monkeypatch.setattr(client.messages, "_post", boom)
    with pytest.raises(RuntimeError):
        client.messages.create(model="claude-sonnet-5-5", max_tokens=10, messages=[])
    assert hooked == []


def test_a_broken_recorder_never_breaks_the_call(monkeypatch):
    import anthropic
    from anthropic.types import Message, Usage
    S.install()
    msg = Message(id="m", type="message", role="assistant", model="claude-sonnet-5-5", content=[],
                  stop_reason="end_turn", stop_sequence=None, usage=Usage(input_tokens=1, output_tokens=1))
    client = anthropic.Anthropic(api_key="x")
    monkeypatch.setattr(client.messages, "_post", lambda *a, **k: msg)

    def bad(row):
        raise ValueError("db gone")
    monkeypatch.setattr(S, "_sink", bad)
    assert client.messages.create(model="claude-sonnet-5-5", max_tokens=1, messages=[]) is msg


def test_stream_final_message_recorded_once(hooked):
    from anthropic.types import Message, Usage
    msg = Message(id="m", type="message", role="assistant", model="claude-opus-5-5", content=[],
                  stop_reason="end_turn", stop_sequence=None,
                  usage=Usage(input_tokens=1000, output_tokens=1000, server_tool_use={"web_search_requests": 2, "web_fetch_requests": 0}))

    class Fake:
        def get_final_message(self):
            return msg
    Fake.get_final_message = S._wrap_final(Fake.get_final_message)
    f = Fake()
    assert f.get_final_message() is msg
    assert f.get_final_message() is msg          # asked twice, counted once
    assert len(hooked) == 1 and hooked[0]["usd"] == Decimal("0.044")    # 0.004 + 0.02 + 2 searches x 0.01


def test_stream_closed_without_final_message_still_recorded(hooked):
    from anthropic.types import Message, Usage
    msg = Message(id="m", type="message", role="assistant", model="claude-opus-5-5", content=[],
                  stop_reason="end_turn", stop_sequence=None, usage=Usage(input_tokens=0, output_tokens=50))

    class Fake:
        def _current_snapshot_or_none(self):
            return msg

        def close(self):
            return "closed"
    Fake.close = S._wrap_close(Fake.close)
    f = Fake()
    assert f.close() == "closed"
    f.close()
    assert len(hooked) == 1 and hooked[0]["output_tokens"] == 50


def test_threads_and_pools_carry_only_our_context(hooked):
    S.install()
    other = __import__("contextvars").ContextVar("other", default="unset")
    seen = {}
    tok = S.set_context("t@position2.com", "Business Research")
    tok2 = other.set("set-in-request")
    try:
        def job(key):
            seen[key] = (S.current() or {}).get("email"), other.get()
        t = threading.Thread(target=job, args=("thread",))
        t.start()
        t.join()
        with ThreadPoolExecutor(2) as ex:
            ex.submit(job, "pool").result()
    finally:
        other.reset(tok2)
        S._CTX.reset(tok)
    assert seen["thread"] == ("t@position2.com", "unset")
    assert seen["pool"] == ("t@position2.com", "unset")
    # nothing set: a thread starts with nothing
    t = threading.Thread(target=job, args=("bare",))
    t.start()
    t.join()
    assert seen["bare"][0] is None


def test_write_rows_without_a_database_is_a_no_op():
    assert S.write_rows([{"email": "x"}], connect=lambda: None) == 0
    assert S.report(connect=lambda: None) == {"configured": False}


def test_a_pool_made_in_one_request_does_not_leak_that_person_to_later_tasks():
    S.install()
    seen = []
    tok = S.set_context("first@position2.com", "QA Agent")
    ex = ThreadPoolExecutor(1)
    try:
        ex.submit(lambda: seen.append((S.current() or {}).get("email"))).result()
    finally:
        S._CTX.reset(tok)
    ex.submit(lambda: seen.append((S.current() or {}).get("email"))).result()
    tok = S.set_context("second@position2.com", "Vimi")
    try:
        ex.submit(lambda: seen.append((S.current() or {}).get("email"))).result()
    finally:
        S._CTX.reset(tok)
    ex.shutdown()
    assert seen == ["first@position2.com", None, "second@position2.com"]

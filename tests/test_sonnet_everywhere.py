"""Every Claude call a person is waiting for uses Claude Sonnet 5.5; everything that runs on a timer uses Claude
Haiku 5.5 (tracker/scheduled_ai.py, and the hourly call log; see test_scheduled_haiku.py).

A model id anywhere else in the code would be a call on another model; the only
other ids allowed are in price tables and capability lists, which describe
models rather than call them. No environment variable may swap the model back
(Railway once set ANTHROPIC_MODEL=claude-sonnet-5)."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = "claude-sonnet-5-5"
SCHEDULED = "claude-haiku-5-5"
HAIKU_FILES = {"tracker/scheduled_ai.py", "tracker/liine_calls_job.py"}       # the only places the timer model is named
ID = re.compile(r"claude-(?:opus|sonnet|haiku|fable|mythos)[-0-9a-z]*")
DESCRIBE_ONLY = {                      # price tables and capability lists: they name models, they never pick one for a call
    "tracker/ai_spend.py", "tracker/market_radar_costs.py", "tracker/event_intel_costs.py",
    "tracker/claude_websearch.py",     # the models that still accept `temperature`
}


def _code_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [f for f in out if not f.startswith(("tests/", "docs/", "scripts/legacy/")) and f.endswith((".py", ".js", ".html"))]


def test_no_other_claude_model_is_named():
    bad = []
    for f in _code_files():
        if f in DESCRIBE_ONLY:
            continue
        for n, line in enumerate((ROOT / f).read_text(errors="ignore").splitlines(), 1):
            for m in ID.findall(line):
                if m != (SCHEDULED if f in HAIKU_FILES else MODEL) and not (f == "tracker/master_chat.py" and line.startswith("FAST_MODELS")):
                    bad.append("%s:%d %s" % (f, n, m))
    assert not bad, "Claude calls must use %s:\n%s" % (MODEL, "\n".join(bad))


def test_no_environment_variable_picks_the_claude_model():
    env = re.compile(r"""os\.(?:environ\.get|getenv|environ\[)\(?\s*['"]([A-Z_]*MODEL[A-Z_]*)['"]""")
    bad = []
    for f in _code_files():
        if not f.endswith(".py"):
            continue
        for n, line in enumerate((ROOT / f).read_text(errors="ignore").splitlines(), 1):
            for name in env.findall(line):
                if not name.startswith("OPENAI"):
                    bad.append("%s:%d %s" % (f, n, name))
    assert not bad, "\n".join(bad)


def test_the_named_model_settings_are_sonnet_except_the_call_log():
    from tracker import (master_chat, vimi_agent, paid_feedback, paid_ga4, paid_gsc, paid_compete_brief, paid_compete_search,
                         liine_calls_job, market_radar_pulse, market_radar_report, market_radar_rivals,
                         market_radar_signals, market_radar_profile, market_radar_digest)
    assert master_chat.MODEL == MODEL and vimi_agent.MODELS == (MODEL,)
    assert paid_feedback.MODEL == paid_feedback.SCREEN_MODEL == paid_gsc.MODEL == paid_ga4.MODEL == MODEL
    assert paid_compete_brief.MODEL == paid_compete_search._MODEL == MODEL
    assert liine_calls_job.MODELS == [SCHEDULED] and liine_calls_job.DEFAULT_MODEL == SCHEDULED
    for v in (market_radar_pulse.PLAN_MODEL, market_radar_pulse.THEME_MODEL, market_radar_report.WRITER_MODEL,
              market_radar_report.CHECK_MODEL, market_radar_rivals.PLAN_MODEL, market_radar_rivals.VERIFY_MODEL,
              market_radar_rivals.RANK_MODEL, market_radar_signals.MODEL, market_radar_profile.MODEL,
              market_radar_digest.WRITER_MODEL):
        assert v == MODEL


def test_a_brand_saved_on_sonnet_or_opus_reads_with_haiku():
    from tracker import liine_calls_job as j
    assert j.model_for("b", {"agentModel": "claude-sonnet-5-5"}) == SCHEDULED
    assert j.model_for("b", {"agentModel": "claude-opus-5-5"}) == SCHEDULED
    assert j.model_for("b", {"agentModel": ""}) == ""          # switched off stays off
    assert j.model_for("b", {}) == SCHEDULED


class _Stream:
    def __init__(self, kw, seen):
        seen.append(kw)
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def __iter__(self):
        return iter(())
    def get_final_message(self):
        return "msg"


def test_master_never_asks_sonnet_for_fast_mode(monkeypatch):
    from tracker import master_chat as mc
    seen = []

    class C:
        class beta:
            class messages:
                @staticmethod
                def stream(**kw):
                    return _Stream(kw, seen)
    monkeypatch.setitem(mc._FLAGS, "no_fast", 0.0)
    msg, _ = mc.call_model(C, system="s", messages=[{"role": "user", "content": "hi"}], tools=[], speed="fast")
    assert msg == "msg" and seen[0]["model"] == MODEL and "speed" not in seen[0]


def test_the_feedback_screen_has_room_to_answer():
    from tracker import paid_feedback as pf
    seen = []

    class R:
        content = [type("B", (), {"type": "text", "text": "ALLOW"})()]

    class C:
        class messages:
            @staticmethod
            def create(**kw):
                seen.append(kw)
                return R
    assert pf.screen_with_model("how is account X doing?", [], C) is True
    assert seen[0]["model"] == MODEL and seen[0]["max_tokens"] >= 256 and seen[0]["output_config"] == {"effort": "low"}

"""AI spend: what every Claude call cost, which agent made it and who asked.

One hook for the whole platform. install() wraps the Anthropic SDK's
messages.create (plain and beta) and its message streams, so every Claude call
any agent makes is measured from the usage the API sends back, with no change
to the agents themselves. Each call is written to Postgres (ai_spend_log) and
shown on the admin page /p2/admin/ai-spend.

Who and which agent:

* a web request sets them before the route runs (app.py, before_request):
  the signed-in person's email, and the agent the URL belongs to;
* a thread started while they are set carries them along (install() wraps
  threading.Thread.start and ThreadPoolExecutor.submit; only this module's
  own variable is carried, no other context);
* a job that runs as someone else (a Master Agent turn resumed after a
  restart, an Event Intelligence job in the worker) sets them itself with
  attributed();
* a call with no agent set is named from the code that made it (AGENT_BY_CODE),
  and with no person set is filed under "Scheduled".

Rules this module keeps:

* it never raises into an agent and never slows a call down: every step is
  guarded, and the row is written on a background thread;
* a model it has no price for is stored with usd NULL and priced false,
  never guessed (the page lists those);
* prices are the Claude API list prices, checked on PRICING_CHECKED. Discounts,
  tax and negotiated rates are not modelled.
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import os
import queue
import sys
import threading
from decimal import Decimal

log = logging.getLogger(__name__)

PRICING_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICING_CHECKED = "2026-12-18"
M = Decimal(1_000_000)

# USD per million tokens: (input, 5-minute cache write, 1-hour cache write, cache read, output).
MODEL_RATES = {
    "claude-fable-5-2": (Decimal("8"), Decimal("10"), Decimal("16"), Decimal("0.20"), Decimal("40")),
    "claude-opus-5-5": (Decimal("4"), Decimal("5"), Decimal("8"), Decimal("0.20"), Decimal("20")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("2.50"), Decimal("4"), Decimal("0.10"), Decimal("10")),
    "claude-sonnet-5": (Decimal("2"), Decimal("2.50"), Decimal("4"), Decimal("0.20"), Decimal("10")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.125"), Decimal("0.20"), Decimal("0.01"), Decimal("0.50")),
}
# Haiku 5.5 alone is priced by prompt length: a prompt over 100,000 tokens pays these rates for the whole request.
HAIKU_LONG_PROMPT_TOKENS = 100_000
HAIKU_LONG_RATES = (Decimal("0.50"), Decimal("0.625"), Decimal("1"), Decimal("0.05"), Decimal("2.50"))
BATCH_MULTIPLIER = Decimal("0.5")
USD_PER_WEB_SEARCH = Decimal("0.01")      # the web_search tool: $10 per 1,000 searches

SCHEDULED = "Scheduled"
UNATTRIBUTED = "Unattributed"


# ── Pricing ─────────────────────────────────────────────────────────────────
def model_key(model):
    """The MODEL_RATES key a model id belongs to, or None. A dated id
    (claude-sonnet-5-5-20261001) is priced as its family; the longest matching
    family wins, so claude-sonnet-5-5 is never read as claude-sonnet-5."""
    m = str(model or "").strip().lower()
    best = None
    for key in MODEL_RATES:
        if m == key or m.startswith(key + "-"):
            if best is None or len(key) > len(best):
                best = key
    return best


def _get(obj, name):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _n(v):
    try:
        return max(int(v or 0), 0)
    except (TypeError, ValueError):
        return 0


def usage_numbers(usage):
    """Token counts from an SDK Usage (or a plain dict): input, output, the two cache writes, cache read, searches."""
    write_total = _n(_get(usage, "cache_creation_input_tokens"))
    cc = _get(usage, "cache_creation")
    w1h = _n(_get(cc, "ephemeral_1h_input_tokens"))
    w5m = _n(_get(cc, "ephemeral_5m_input_tokens"))
    if cc is None or (w1h + w5m) != write_total:
        w5m, w1h = write_total - min(w1h, write_total), min(w1h, write_total)   # no breakdown: all of it is 5-minute
    stu = _get(usage, "server_tool_use")
    return {
        "input": _n(_get(usage, "input_tokens")),
        "output": _n(_get(usage, "output_tokens")),
        "cache_write_5m": w5m,
        "cache_write_1h": w1h,
        "cache_read": _n(_get(usage, "cache_read_input_tokens")),
        "web_searches": _n(_get(stu, "web_search_requests")),
        "batch": _get(usage, "service_tier") == "batch",
        "fast": _get(usage, "speed") == "fast",
    }


def cost_usd(model, nums):
    """USD for one call, or None when the price is unknown (an unlisted model, or fast mode, whose premium is not modelled)."""
    key = model_key(model)
    if key is None or nums.get("fast"):
        return None
    rates = MODEL_RATES[key]
    prompt = nums["input"] + nums["cache_write_5m"] + nums["cache_write_1h"] + nums["cache_read"]
    if key == "claude-haiku-5-5" and prompt > HAIKU_LONG_PROMPT_TOKENS:
        rates = HAIKU_LONG_RATES
    r_in, r_w5, r_w1, r_read, r_out = rates
    tokens = (nums["input"] * r_in + nums["cache_write_5m"] * r_w5 + nums["cache_write_1h"] * r_w1
              + nums["cache_read"] * r_read + nums["output"] * r_out) / M
    if nums.get("batch"):
        tokens *= BATCH_MULTIPLIER
    return tokens + nums["web_searches"] * USD_PER_WEB_SEARCH


# ── Who and which agent ─────────────────────────────────────────────────────
_CTX = contextvars.ContextVar("ai_spend_ctx", default=None)


def set_context(email=None, agent=None, path=None, source=None):
    """Set who and which agent for the calls that follow in this thread (and the threads it starts). Returns a token for reset()."""
    return _CTX.set({"email": (email or "").strip().lower() or None, "agent": agent or None,
                     "path": path or None, "source": source or None})


def clear():
    _CTX.set(None)


def current():
    return _CTX.get()


@contextlib.contextmanager
def attributed(email=None, agent=None, source=None):
    """Run a block as a given person and agent: a job running on someone's behalf away from their request."""
    old = _CTX.get() or {}
    token = _CTX.set({"email": (email or "").strip().lower() or None, "agent": agent or old.get("agent"),
                      "path": old.get("path"), "source": source or old.get("source")})
    try:
        yield
    finally:
        _CTX.reset(token)


# Paid Marketing API roots (/p2/paid-marketing/api/<root>/...) and the agent each belongs to.
PAID_API_AGENTS = {
    "adcopy": "Ad Copy & Creative Generator", "adstrength": "Ad Strength Analysis", "alerthub": "Alert Hub",
    "anomaly": "Spend Anomaly Alert", "assets": "Asset Coverage Audit", "audiences": "Audience Segment Analysis",
    "audit": "Account Audit", "brandis": "Brand IS Monitor", "brandspend": "Brand Spend Alert",
    "business": "Business Research", "calls": "Call Transcript Analyzer", "changes": "Change History", "goals": "Goals vs Actual",
    "compete": "Competitor Analysis", "convgoal": "Conversion Goal Alert", "copycheck": "Ad Copy Checker",
    "creative": "Creative & Asset Health", "creative-analysis": "Creative Analysis",
    "dailytodo": "Client Feedback Agent", "disapproved": "Disapproved Ads Tracker", "domains": "Unknown Domains Alert",
    "exp": "Test & Experiment Tracker", "feedback": "Client Feedback Agent", "ga4": "Google Analytics", "geo": "Geo Performance",
    "geoconf": "Location Conflicts", "gsc": "Search Console", "keywords": "Keyword Research", "kpi": "KPI Monitoring",
    "kvis": "Keyword Visibility Tracker", "liine": "Liine Lead Analysis", "lp": "Landing Page & Relevancy Check",
    "master": "Master Agent", "monitors": "Alert monitors", "pacing": "Pacing Desk", "qa": "QA Agent",
    "routine": "Routine Checks", "segments": "Segment Analysis", "sqr": "Search Query Analysis",
    "strategy": "Strategy & Campaign Book", "watch": "Account Watch", "xchannel": "Cross-Channel & Attribution Analysis",
}
# Longer, more particular paths first: they win over their root.
PATH_AGENTS = [
    ("/p2/paid-marketing/api/liine/calls", "Liine Call Log"),
    ("/p2/strategic-agents/gentle-dental-slot-checker", "42 North Dental Slot Checker"),
    ("/p2/admin/market-radar", "Market Radar"),
    ("/p2/admin/external-usage/sci-", "Social Media Intelligence (admin self-test)"),
    ("/p2/admin/external-usage/", "Admin self-tests"),
    ("/api/vimi", "Vimi"),
    ("/api/ppc-chat", "Vimi"),
]
# Every hub page (tracker/docs_overview.py) adds its own href -> name at import; see page_agents().
_PAGE_AGENTS = []


def page_agents(pairs):
    """Register the hub's agent pages (href, name): a path under a page belongs to that agent."""
    global _PAGE_AGENTS
    _PAGE_AGENTS = sorted({(h.rstrip("/"), n) for h, n in pairs if h and n}, key=lambda p: -len(p[0]))


def agent_for_path(path):
    """The agent a URL belongs to, or None."""
    p = str(path or "")
    for prefix, name in PATH_AGENTS:
        if p.startswith(prefix):
            return name
    if p.startswith("/p2/paid-marketing/api/"):
        root = p[len("/p2/paid-marketing/api/"):].split("/", 1)[0]
        return PAID_API_AGENTS.get(root)
    for href, name in _PAGE_AGENTS:
        if p == href or p.startswith(href + "/"):
            return name
    return None


# When nothing set the agent (a timer, a worker), the code that made the call names it: module or function prefixes.
AGENT_BY_CODE = [
    ("tracker.market_radar", "Market Radar"),
    ("tracker.event_intel", "Event & Conference Intelligence"),
    ("tracker.sci_", "Social Media Intelligence"),
    ("tracker.tlpr_", "Thought Leader Intelligence"),
    ("tracker.thought_leader", "Thought Leader Intelligence"),
    ("tracker.liine_calls", "Liine Call Log"),
    ("tracker.paid_copycheck", "Ad Copy Checker"),
    ("tracker.paid_dailytodo", "Client Feedback Agent"),
    ("tracker.paid_feedback", "Client Feedback Agent"),
    ("tracker.master_", "Master Agent"),
    ("tracker.vimi", "Vimi"),
    ("tracker.lps_", "LinkedIn Strategy Researcher"),
    ("tracker.slot_checker", "42 North Dental Slot Checker"),
    ("tracker.paid_strategy", "Strategy & Campaign Book"),
    ("tracker.paid_compete", "Competitor Analysis"),
    ("tracker.paid_gsc", "Search Console"),
    ("tracker.paid_ga4", "Google Analytics"),
    ("app:_ccw_", "Ad Copy Checker"),
    ("app:_cpi_", "Contact Finder"),
    ("app:_master_", "Master Agent"),
    ("app:_todo_", "Client Feedback Agent"),
]


def agent_from_stack(frame=None):
    """The agent named by the code on the call stack, or None."""
    f = frame or sys._getframe(1)
    depth = 0
    while f is not None and depth < 80:
        mod = f.f_globals.get("__name__", "") or ""
        if mod in ("app", "__main__"):
            fn = "app:" + f.f_code.co_name
            for prefix, name in AGENT_BY_CODE:
                if prefix.startswith("app:") and fn.startswith(prefix):
                    return name
        else:
            for prefix, name in AGENT_BY_CODE:
                if not prefix.startswith("app:") and mod.startswith(prefix):
                    return name
        f = f.f_back
        depth += 1
    return None


# ── Recording ───────────────────────────────────────────────────────────────
_QUEUE: "queue.Queue" = queue.Queue(maxsize=5000)
_WRITER = {"started": False}
_WRITER_LOCK = threading.Lock()
_sink = None          # tests replace this with a list.append; None means Postgres


def row_for(message, frame=None):
    """The row to store for one finished Message, or None if it carries no usage."""
    usage = _get(message, "usage")
    if usage is None:
        return None
    model = str(_get(message, "model") or "")
    nums = usage_numbers(usage)
    usd = cost_usd(model, nums)
    ctx = _CTX.get() or {}
    agent = ctx.get("agent") or agent_from_stack(frame) or UNATTRIBUTED
    return {
        "email": ctx.get("email") or SCHEDULED, "agent": agent[:120], "path": (ctx.get("path") or "")[:300] or None,
        "source": (ctx.get("source") or "")[:40] or None, "model": model[:80],
        "input_tokens": nums["input"], "output_tokens": nums["output"],
        "cache_write_tokens": nums["cache_write_5m"] + nums["cache_write_1h"], "cache_read_tokens": nums["cache_read"],
        "web_searches": nums["web_searches"], "usd": usd, "priced": usd is not None,
    }


def record(message, frame=None):
    """Measure one finished Message and queue it to be stored. Never raises."""
    try:
        row = row_for(message, frame or sys._getframe(1))
        if row is None:
            return
        if _sink is not None:
            _sink(row)
            return
        _start_writer()
        _QUEUE.put_nowait(row)
    except Exception as e:                                                      # noqa: BLE001 (never break an agent)
        log.debug("ai_spend: not recorded: %s", e)


_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS ai_spend_log (
  id BIGSERIAL PRIMARY KEY,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  email TEXT NOT NULL,
  agent TEXT NOT NULL,
  path TEXT,
  source TEXT,
  model TEXT NOT NULL,
  input_tokens BIGINT NOT NULL DEFAULT 0,
  output_tokens BIGINT NOT NULL DEFAULT 0,
  cache_write_tokens BIGINT NOT NULL DEFAULT 0,
  cache_read_tokens BIGINT NOT NULL DEFAULT 0,
  web_searches INT NOT NULL DEFAULT 0,
  usd NUMERIC(14,6),
  priced BOOLEAN NOT NULL DEFAULT true
);
CREATE INDEX IF NOT EXISTS ai_spend_log_created ON ai_spend_log (created_at);
"""
_COLS = ("email", "agent", "path", "source", "model", "input_tokens", "output_tokens", "cache_write_tokens",
         "cache_read_tokens", "web_searches", "usd", "priced")


def _connect():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        return None
    import psycopg2
    return psycopg2.connect(url, connect_timeout=8)


_READY = {"table": False}


def ensure_table(conn):
    if _READY["table"]:
        return
    with conn.cursor() as cur:
        cur.execute(_TABLE_SQL)
    conn.commit()
    _READY["table"] = True


def write_rows(rows, connect=None):
    """Insert rows; returns how many were written (0 without a database)."""
    if not rows:
        return 0
    conn = (connect or _connect)()
    if conn is None:
        return 0
    try:
        ensure_table(conn)
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO ai_spend_log (%s) VALUES (%s)" % (",".join(_COLS), ",".join(["%s"] * len(_COLS))),
                            [tuple(r.get(c) for c in _COLS) for r in rows])
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def _writer():
    while True:
        rows = [_QUEUE.get()]
        try:
            while len(rows) < 200:
                rows.append(_QUEUE.get_nowait())
        except queue.Empty:
            pass
        try:
            write_rows(rows)
        except Exception as e:                                                  # noqa: BLE001 (keep writing later rows)
            log.warning("ai_spend: %d rows not stored: %s", len(rows), e)


def _start_writer():
    if _WRITER["started"]:
        return
    with _WRITER_LOCK:
        if _WRITER["started"]:
            return
        _WRITER["started"] = True
        t = threading.Thread(target=_writer, name="ai-spend-writer", daemon=True)
        t._ai_spend_plain = True
        _ORIG["thread_start"](t) if "thread_start" in _ORIG else t.start()


def spent_since(source, hours=24, connect=None):
    """USD recorded for calls with this `source` in the last `hours`, or None when it cannot be told."""
    try:
        conn = (connect or _connect)()
        if conn is None:
            return None
        try:
            ensure_table(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT COALESCE(SUM(usd), 0) FROM ai_spend_log WHERE source = %s "
                            "AND created_at >= now() - (%s || ' hours')::interval", (source, str(int(hours))))
                return Decimal(str(cur.fetchone()[0]))
        finally:
            conn.close()
    except Exception as e:                                                      # noqa: BLE001 (never break a job)
        log.warning("ai_spend: recent spend not read: %s", e)
        return None


def flush(timeout=5.0):
    """Write what is queued now (used by the event worker before it exits, and by tests)."""
    rows = []
    try:
        while True:
            rows.append(_QUEUE.get_nowait())
    except queue.Empty:
        pass
    if rows:
        write_rows(rows)
    return len(rows)


# ── The hook ────────────────────────────────────────────────────────────────
_ORIG: dict = {}


def _wrap_create(orig):
    def create(self, *args, **kwargs):
        caller = sys._getframe(1)
        result = orig(self, *args, **kwargs)
        try:
            if not kwargs.get("stream"):
                record(result, caller)
        except Exception:                                                       # noqa: BLE001
            pass
        return result
    create._ai_spend = True
    create.__wrapped__ = orig
    return create


def _wrap_final(orig):
    def get_final_message(self, *args, **kwargs):
        msg = orig(self, *args, **kwargs)
        try:
            if not getattr(self, "_ai_spend_done", False):
                self._ai_spend_done = True
                record(msg, sys._getframe(1))
        except Exception:                                                       # noqa: BLE001
            pass
        return msg
    get_final_message._ai_spend = True
    get_final_message.__wrapped__ = orig
    return get_final_message


def _wrap_close(orig):
    """A stream read to the end but never asked for its final message is still measured when it closes."""
    def close(self, *args, **kwargs):
        try:
            if not getattr(self, "_ai_spend_done", False):
                snap = self._current_snapshot_or_none() if hasattr(self, "_current_snapshot_or_none") else None
                if snap is not None and _get(_get(snap, "usage"), "output_tokens"):
                    self._ai_spend_done = True
                    record(snap, sys._getframe(1))
        except Exception:                                                       # noqa: BLE001
            pass
        return orig(self, *args, **kwargs)
    close._ai_spend = True
    close.__wrapped__ = orig
    return close


def _patch(cls, name, wrapper):
    fn = getattr(cls, name, None)
    if fn is None or getattr(fn, "_ai_spend", False):
        return False
    setattr(cls, name, wrapper(fn))
    return True


def _thread_start(self, *args, **kwargs):
    try:
        if not getattr(self, "_ai_spend_plain", False):
            ctx = _CTX.get()
            if ctx is not None:
                run = self.run

                def run_with_ctx():
                    _CTX.set(ctx)
                    return run()
                self.run = run_with_ctx
    except Exception:                                                           # noqa: BLE001
        pass
    return _ORIG["thread_start"](self, *args, **kwargs)


def _executor_submit(self, fn, /, *args, **kwargs):
    # Always set, even to nothing: a pool's worker threads outlive the request that first made them, so a task must
    # never see whoever was set when its worker thread happened to start.
    ctx = _CTX.get()

    def call_with_ctx(*a, **k):
        token = _CTX.set(ctx)
        try:
            return fn(*a, **k)
        finally:
            _CTX.reset(token)
    return _ORIG["executor_submit"](self, call_with_ctx, *args, **kwargs)


def install():
    """Hook the Anthropic SDK and thread starts. Safe to call more than once; never raises."""
    patched = []
    try:
        from anthropic.resources.messages import messages as m
        if _patch(m.Messages, "create", _wrap_create):
            patched.append("messages.create")
    except Exception as e:                                                      # noqa: BLE001
        log.warning("ai_spend: messages.create not hooked: %s", e)
    try:
        from anthropic.resources.beta.messages import messages as bm
        if _patch(bm.Messages, "create", _wrap_create):
            patched.append("beta.messages.create")
    except Exception as e:                                                      # noqa: BLE001
        log.warning("ai_spend: beta.messages.create not hooked: %s", e)
    for modname, clsname in (("anthropic.lib.streaming._messages", "MessageStream"),
                             ("anthropic.lib.streaming._beta_messages", "BetaMessageStream")):
        try:
            mod = __import__(modname, fromlist=[clsname])
            cls = getattr(mod, clsname)
            if _patch(cls, "get_final_message", _wrap_final):
                patched.append(clsname + ".get_final_message")
            _patch(cls, "close", _wrap_close)
        except Exception as e:                                                  # noqa: BLE001
            log.warning("ai_spend: %s not hooked: %s", clsname, e)
    try:
        if "thread_start" not in _ORIG:
            _ORIG["thread_start"] = threading.Thread.start
            threading.Thread.start = _thread_start
            from concurrent.futures import ThreadPoolExecutor
            _ORIG["executor_submit"] = ThreadPoolExecutor.submit
            ThreadPoolExecutor.submit = _executor_submit
            patched.append("threads")
    except Exception as e:                                                      # noqa: BLE001
        log.warning("ai_spend: thread carry not installed: %s", e)
    return patched


# ── Reading it back for the admin page ──────────────────────────────────────
def report(days=30, connect=None):
    """Totals for the last `days` days (0 = all time): by agent, by person, person x agent, by model, by day, recent calls."""
    conn = (connect or _connect)()
    if conn is None:
        return {"configured": False}
    try:
        ensure_table(conn)
        where, args = ("", [])
        if days and int(days) > 0:
            where, args = ("WHERE created_at >= now() - (%s || ' days')::interval", [str(int(days))])
        out = {"configured": True, "days": int(days or 0), "pricing_checked": PRICING_CHECKED,
               "pricing_source": PRICING_SOURCE}
        with conn.cursor() as cur:
            def q(sql):
                cur.execute(sql.replace("{W}", where), args)
                return cur.fetchall()
            sums = ("COUNT(*), COALESCE(SUM(usd),0), SUM(input_tokens+cache_write_tokens+cache_read_tokens), "
                    "SUM(output_tokens), SUM(web_searches), SUM(CASE WHEN priced THEN 0 ELSE 1 END), MAX(created_at)")

            def pack(r, keys):
                d = dict(zip(keys, r[:len(keys)]))
                calls, usd, tin, tout, ws, unpriced, last = r[len(keys):]
                d.update(calls=int(calls or 0), usd=float(usd or 0), input_tokens=int(tin or 0),
                         output_tokens=int(tout or 0), web_searches=int(ws or 0), unpriced=int(unpriced or 0),
                         last=last.isoformat() if last else None)
                return d
            cur.execute("SELECT MIN(created_at) FROM ai_spend_log")
            first = cur.fetchone()[0]
            out["since"] = first.isoformat() if first else None
            tot = q("SELECT " + sums + " FROM ai_spend_log {W}")[0]
            out["total"] = pack(tot, [])
            out["total"]["people"] = q("SELECT COUNT(DISTINCT email) FROM ai_spend_log {W}")[0][0]
            out["by_agent"] = [pack(r, ["agent"]) for r in q(
                "SELECT agent, " + sums + " FROM ai_spend_log {W} GROUP BY agent ORDER BY 3 DESC, 2 DESC")]
            out["by_person"] = [pack(r, ["email"]) for r in q(
                "SELECT email, " + sums + " FROM ai_spend_log {W} GROUP BY email ORDER BY 3 DESC, 2 DESC")]
            out["by_person_agent"] = [pack(r, ["email", "agent"]) for r in q(
                "SELECT email, agent, " + sums + " FROM ai_spend_log {W} GROUP BY email, agent ORDER BY 4 DESC")]
            out["by_model"] = [pack(r, ["model"]) for r in q(
                "SELECT model, " + sums + " FROM ai_spend_log {W} GROUP BY model ORDER BY 3 DESC")]
            out["by_day"] = [{"day": d.isoformat(), "usd": float(u or 0), "calls": int(c or 0)} for d, u, c in q(
                "SELECT (created_at AT TIME ZONE 'UTC')::date, COALESCE(SUM(usd),0), COUNT(*) FROM ai_spend_log {W} "
                "GROUP BY 1 ORDER BY 1")]
            out["recent"] = [{"at": a.isoformat(), "email": e, "agent": g, "model": mo, "input_tokens": int(i or 0),
                              "output_tokens": int(o or 0), "web_searches": int(w or 0),
                              "usd": (float(u) if u is not None else None), "path": p}
                             for a, e, g, mo, i, o, w, u, p in q(
                "SELECT created_at, email, agent, model, input_tokens+cache_write_tokens+cache_read_tokens, "
                "output_tokens, web_searches, usd, path FROM ai_spend_log {W} ORDER BY created_at DESC LIMIT 200")]
        return out
    finally:
        conn.close()

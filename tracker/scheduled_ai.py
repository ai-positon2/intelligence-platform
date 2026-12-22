"""Claude on a timer: which model, and how much a day.

What the platform does on its own (the daily to-do list, the hourly call log, the Monday ad copy check, the weekly Market Radar
update) runs inside `with scheduled_ai.run(agent):`. Inside it, and in every thread it starts:

* model(default) is Claude Haiku 5.5, whatever the code would use for a person who is waiting. The shared call helpers ask
  (market_radar_llm.call_json, paid_feedback.run_loop, claude_websearch), so a job cannot pick another model by accident;
* the calls are filed under "Scheduled" on the AI spend page with the source "schedule";
* what those calls cost in the last 24 hours is held to a daily limit (SCHEDULED_AI_DAILY_USD, 2 dollars unless set), so a job
  that goes wrong and keeps running cannot keep spending.

The mark travels in ai_spend's context, which ai_spend.install() already carries into new threads and thread pools.
"""
from __future__ import annotations

import contextlib
import logging
import os
from decimal import Decimal, InvalidOperation

from . import ai_spend

log = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"
SOURCE = "schedule"
DEFAULT_DAILY_USD = Decimal("2")


@contextlib.contextmanager
def run(agent):
    """The work in this block was started by a timer, for `agent`."""
    token = ai_spend.set_context(None, agent, None, SOURCE)
    try:
        yield
    finally:
        ai_spend._CTX.reset(token)


def active():
    return (ai_spend.current() or {}).get("source") == SOURCE


def model(default):
    """The model to ask: `default`, or Haiku inside a scheduled run."""
    return MODEL if active() else default


def daily_limit():
    raw = os.environ.get("SCHEDULED_AI_DAILY_USD", "").strip()
    try:
        v = Decimal(raw) if raw else DEFAULT_DAILY_USD
    except InvalidOperation:
        return DEFAULT_DAILY_USD
    return v if v.is_finite() and v >= 0 else DEFAULT_DAILY_USD


def remaining():
    """Dollars left of today's limit, or None when the spend log cannot be read (no database): the limit cannot be applied then."""
    spent = ai_spend.spent_since(SOURCE, hours=24)
    return None if spent is None else max(daily_limit() - spent, Decimal(0))


def allowed(job):
    """Whether a scheduled job may ask Claude now."""
    left = remaining()
    if left is not None and left <= 0:
        log.warning("scheduled AI: %s not run: scheduled jobs have spent their $%s for the last 24 hours", job, daily_limit())
        return False
    return True


def run_limit(per_run):
    """A job's own dollar limit for one run, made no larger than what is left of the daily limit when it is a scheduled run."""
    if not active():
        return per_run
    left = remaining()
    return min(per_run, float(daily_limit() if left is None else left))

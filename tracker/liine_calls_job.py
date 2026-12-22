"""Liine Call Log: the job that reads a brand's sheet and has the agent read the calls.

  sync(brand)   1. read the brand's "Liine Calls" and "Liine Forms" tabs (every column, in blocks of rows), each tab's lookup
                   table, which Types the team typed by hand (the Type column read as formulas) and the team's prompt (tab
                   "Prompt", B1), with the platform's service account (read only)
                2. store every row in the brand's own column order, keeping the agent's earlier summary of a call whose
                   transcript and outcome have not changed
                3. if the agent is on for the brand, read every call with a transcript it has not read yet, newest first: a 3 to
                   4 line summary and the Type, several calls at a time
                4. write its work into the brand's sheet (write_back): the Summary and Type of each call it read on or after the
                   brand's "write from" day, and the sheet's own formulas on a row that has none yet; never a cell the team typed

  scheduled()   what runs every hour with no one on the page (.github/workflows/liine-call-log.yml): each connected brand is
                read again when its sheet changed since the last read (Drive's modifiedTime), when a read stopped or calls are
                still waiting, or every six hours; brands one after another

One job per brand at a time, across workers. The job owns the brand by a run id (liine_calls_store.claim) and beats every 20
seconds; a job whose heartbeat goes quiet for STALE_S is taken over by the next one, and the old one stops at its next beat
instead of running beside it. Every summary is saved as soon as it is written, so a job that is stopped loses nothing.

What it may spend: one call per transcript, read again only when the transcript, Liine's outcome or the prompt changes (a prompt
that cannot be read keeps the last one, so a passing error never makes every call be read again); a call the model fails on
three times is left alone; a job stops at MAX_USD_PER_RUN; switching the agent Off stops a running job within 20 seconds.

  evaluate(brand, models, n)   reads n calls the team typed by hand with each model, saves nothing but the score: how often
                               the model's Type matches the team's, what it cost, and where they differ

The sheet is written only in step 4, with a Sheets scope of its own (the reads stay read only), and only once the sheet is
shared with the service account as Editor; until then step 4 says so and the rest runs as before. Nothing is written to Liine.
"""
from __future__ import annotations

import concurrent.futures as cf
import logging
import os
import re
import threading
import time
from decimal import Decimal

from . import liine_calls as lc
from . import liine_calls_store as store
from . import scheduled_ai

log = logging.getLogger(__name__)

STALE_S = 180
BEAT_S = 20
CONCURRENCY = int(os.environ.get("LIINE_CALLS_CONCURRENCY", "6"))
MAX_USD_PER_RUN = float(os.environ.get("LIINE_CALLS_MAX_USD_PER_RUN", "25"))
ROWS_PER_READ = 1000
MODELS = ["claude-haiku-5-5"]                          # the agent runs on a timer, so it reads with Haiku (tracker/scheduled_ai.py)
MAX_TOKENS = 3000                                      # room for Haiku to think before it answers
GIVE_UP_AFTER = 25                                    # failures in a row before the job stops (the API is down or out of credit)
EVAL_STALE_S = 20 * 60
SERVICE_ACCOUNT = "signal-tracker@signal-tracker-496308.iam.gserviceaccount.com"
DEFAULT_MODEL = "claude-haiku-5-5"                     # a brand no admin has set reads its calls with this (an admin can pick Off)
WRITES_PER_REQUEST = 200                              # cells per batchUpdate
AUTO_SYNC_S = 6 * 3600


class SheetError(Exception):
    """Something the page can show as it is."""


class LostOwnership(Exception):
    """Another job took the brand over: this one stops."""


def _sheets():
    from . import paid_liine
    try:
        return paid_liine._services()[1]
    except paid_liine.LiineError as e:
        raise SheetError(str(e))


def _why(e):
    from .paid_liine import why
    return why(e)


def _client():
    """The model client for reading calls: a call is short, so it is given 90 seconds (not the default four minutes), which keeps
    the job's heartbeat well inside STALE_S."""
    from .market_radar_llm import ModelError
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise ModelError("not_configured", "ANTHROPIC_API_KEY is not set")
    from anthropic import Anthropic
    return Anthropic(api_key=key, timeout=90, max_retries=2)


# ── reading the sheet ──────────────────────────────────────────────────────────────────────────────────────────────

def sheet_tabs(sheets, sid):
    """{tab title: its properties}. Raises SheetError, saying who to share the sheet with when Google refuses."""
    try:
        meta = sheets.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties(title,gridProperties)").execute()
    except Exception as e:  # noqa: BLE001
        status = getattr(getattr(e, "resp", None), "status", None)
        if status in (403, 404):
            raise SheetError("The platform cannot open this brand's sheet yet. Share it as Viewer with %s (the owner, or anyone who "
                             "can share it, can do this), then press Refresh. (%s)" % (SERVICE_ACCOUNT, _why(e)))
        raise SheetError("Could not open the brand's sheet (%s)." % _why(e))
    return {s.get("properties", {}).get("title"): s.get("properties", {}) for s in meta.get("sheets", [])}


def _q(title):
    return "'%s'" % title.replace("'", "''")


def read_tab(sheets, sid, title, props=None, on_block=None):
    """(header, rows) of one tab, every column, read in blocks of ROWS_PER_READ rows (a whole tab with its transcripts is
    tens of megabytes, too much for one reply). None when the sheet has no such tab. `on_block` is called after each block (the
    job's heartbeat)."""
    if props is None:
        props = sheet_tabs(sheets, sid).get(title)
    if props is None:
        return None
    grid = props.get("gridProperties", {})
    n_rows, n_cols = int(grid.get("rowCount", 0)), int(grid.get("columnCount", 0))
    last = lc.letter(max(n_cols, 60) - 1)
    rows = []
    start = 1
    while start <= max(n_rows, 1):
        end = start + ROWS_PER_READ - 1
        try:
            got = sheets.spreadsheets().values().get(spreadsheetId=sid, range="%s!A%d:%s%d" % (_q(title), start, last, end)).execute()
        except Exception as e:  # noqa: BLE001
            raise SheetError("Could not read rows %d to %d of %s: %s" % (start, end, title, _why(e)))
        block = got.get("values", [])
        if end < n_rows:                                  # Google leaves out empty rows at the end of a block: keep the rows
            block = block + [[]] * (ROWS_PER_READ - len(block))  # after it at their own row numbers
        rows.extend(block)
        start = end + 1
        if on_block:
            on_block()
    while rows and not any(str(c).strip() for c in rows[-1]):
        rows.pop()
    if not rows:
        return [], []
    return rows[0], rows[1:]


def read_typed(sheets, sid, title, head, n):
    """For each of the n data rows, whether the team typed its Type by hand (True) or it is still the sheet's formula (False).
    Read as formulas, one column. Every row counts as typed when the tab has no Type column or the column cannot be read."""
    j = head.team_index("type")
    if j is None or n == 0:
        return [True] * n
    col = lc.letter(head.end + 1 + j)
    try:
        got = sheets.spreadsheets().values().get(spreadsheetId=sid, range="%s!%s2:%s%d" % (_q(title), col, col, n + 1),
                                                 valueRenderOption="FORMULA").execute()
    except Exception:  # noqa: BLE001
        return [True] * n
    vals = got.get("values", [])
    out = []
    for i in range(n):
        v = str(vals[i][0]) if i < len(vals) and vals[i] else ""
        out.append(bool(v.strip()) and not v.lstrip().startswith("="))
    return out


def read_prompt(sheets, sid):
    """The team's prompt (tab "Prompt", B1): its text, "" when the cell is empty, or None when it could not be read (the caller
    then keeps the last one it read)."""
    try:
        got = sheets.spreadsheets().values().get(spreadsheetId=sid, range="'Prompt'!B1").execute()
    except Exception:  # noqa: BLE001
        return None
    v = got.get("values", [[""]])
    return (v[0][0] if v and v[0] else "").strip()


def lookup_of(head, raw_rows, tab):
    """The tab's own lookup table ("Lead Status look" -> "Type of the Call"; a blank Type of the Call is kept, as VLOOKUP would
    return it), or the copy in liine_calls."""
    keys, vals = head.column(raw_rows, "Lead Status look"), head.column(raw_rows, "Type of the Call")
    pairs = [(k, v) for k, v in zip(keys, vals) if k]
    return pairs or list(lc.DEFAULT_LOOKUP[tab])


def emails_of(head, raw_rows):
    """The team's Email list on a forms tab (what Vlookup looks the lead's email up in): {lower case: the list's own entry}."""
    out = {}
    for e in head.column(raw_rows, "Email"):
        if e:
            out.setdefault(e.lower(), e)
    return out


def search_text(cells, summary=""):
    parts = [cells[lc.C_ID], cells[lc.C_LEAD], cells[lc.C_NAME], cells[lc.C_EMAIL], cells[lc.C_PHONE], cells[20], cells[22],
             cells[27], cells[29], cells[lc.C_OUTCOME], cells[lc.C_RNB], cells[lc.C_CTYPE], summary or ""]
    return re.sub(r"\s+", " ", " ".join(p for p in parts if p)).lower()


def stored_cells(lay, full, transcript):
    """The cells as kept: the transcript is kept once, in its own column, so its cell is left empty here."""
    out = list(full)
    tp = lay.pos("transcript")
    if transcript and tp is not None:
        out[tp] = ""
    return out, (tp if tp is not None else -1)


def build_rows(brand, tab, head_row, raw_rows, lookup_table, prompt, ai_map, typed=None):
    """(the rows to store for one tab, as dicts with liine_calls_store.ROW_COLS keys, the tab's Layout). `typed[i]` says whether
    data row i's Type was typed by hand."""
    head = lc.SheetHead(head_row)
    lay = lc.Layout(tab, head.team)
    emails = emails_of(head, raw_rows) if tab == "forms" else {}
    split = []
    for i, raw in enumerate(raw_rows):
        cells, team, liine_text = head.split(raw)
        if lc.is_blank(cells):
            continue
        split.append((i + 2, cells, team, liine_text, typed[i] if typed is not None and i < len(typed) else True))
    keys = lc.row_keys([s[1] for s in split])
    out = []
    for key, (pos, cells, team, liine_text, hand) in zip(keys, split):
        pasted = lc.team_value(lay.sheet_team, team, "transcript")
        transcript = lc.transcript_of(cells, pasted, liine_text) if tab == "calls" else ""
        ih = lc.input_hash(cells, transcript, prompt) if transcript else ""
        prev = ai_map.get(key) or {}
        ai = {"summary": prev["summary"], "type": prev["type"]} if transcript and prev.get("hash") and prev["hash"] == ih else None
        failed = bool(transcript and not ai and prev.get("attempts") and prev.get("failHash") == ih)
        full, info = lc.derive(lay, cells, team, transcript, lookup_table, emails, ai)
        stored, tpos = stored_cells(lay, full, transcript)
        keep = ["" if j < len(lay.sheet_team) and lay.sheet_team[j].lower() == "transcript" else t
                for j, t in enumerate(team[:len(lay.sheet_team)])]
        d = lc.parse_date(cells[lc.C_DATE])
        out.append({
            "brand": brand, "tab": tab, "row_key": key, "pos": pos,
            "src": {"cells": cells, "team": keep},
            "transcript": transcript, "in_hash": ih, "cells": stored, "tpos": tpos, "d": d,
            "ts": "%s %s" % (d.isoformat() if d else "", lc.sort_time(cells[lc.C_TIME])), "month": info["month"],
            "type": info["type"], "category": info["category"], "itype": cells[lc.C_ITYPE],
            "team_type": lc.team_value(lay.sheet_team, team, "type").strip(),
            # a Type the agent wrote itself is not the team's (it would count as agreeing with itself)
            "team_typed": bool(hand) and not (prev.get("sheetType") and lc.team_value(lay.sheet_team, team, "type").strip() == prev["sheetType"]),
            "search": search_text(cells, info["summary"]),
            "ai_hash": prev.get("hash") if ai else None, "summary": prev.get("summary") if ai else None,
            "ai_type": prev.get("type") if ai else None, "ai_model": prev.get("model") if ai else None,
            "ai_at": prev.get("at") if ai else None,
            "fail_hash": ih if failed else None, "ai_attempts": prev.get("attempts", 0) if failed else 0,
            "ai_error": prev.get("error") if failed else None,
            "sheet_type": prev.get("sheetType"), "sheet_sum": prev.get("sheetSum"), "sheet_at": prev.get("sheetAt"),
        })
    return out, lay


def read_call(cells, transcript, prompt, model, client=None):
    """(summary, type, meta) for one call. Raises market_radar_llm.ModelError."""
    from .market_radar_llm import call_json
    parsed, meta = call_json(lc.system_prompt(prompt), lc.user_prompt(cells, transcript), lc.SCHEMA, model=model,
                             max_tokens=MAX_TOKENS, stage="liine-call", client=client)
    return lc.clean_summary(parsed.get("summary")), lc.check_type(parsed.get("type")), meta


class Usage:
    """Tokens and dollars across the calls of one job (thread safe)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.d = {"calls": 0, "inputTokens": 0, "outputTokens": 0, "usd": 0.0}

    def add(self, meta):
        from . import market_radar_costs as costs
        u = meta.get("usage") or {}
        try:
            usd, _ = costs.model_cost(meta.get("model_served") or meta.get("model_requested"), u)
        except Exception:  # noqa: BLE001
            usd = Decimal(0)
        with self.lock:
            self.d["calls"] += 1
            self.d["inputTokens"] += int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
            self.d["outputTokens"] += int(u.get("output_tokens") or 0)
            self.d["usd"] = round(self.d["usd"] + float(usd), 4)

    def snapshot(self):
        with self.lock:
            return dict(self.d)


def _apply(brand, item, summary, typ, model, lookups, lay):
    src = item["src"]
    cells, team = src["cells"], src.get("team") or []
    full, info = lc.derive(lay, cells, team, item["transcript"], [tuple(p) for p in lookups], {}, {"summary": summary, "type": typ})
    stored, _tp = stored_cells(lay, full, item["transcript"])
    store.save_ai(brand, item["row_key"], item["in_hash"], summary, typ, model, stored, info["category"], search_text(cells, summary))


def summarise(brand, prompt, lookups, model, usage, client=None, lay=None, run=None):
    """Read every call the agent has not read, newest first. Returns (done, failed, total, why it stopped or None). With a run id
    it beats every BEAT_S seconds and stops when it no longer owns the brand, when the agent's model is changed or switched off,
    or when the run has spent MAX_USD_PER_RUN; it also stops after GIVE_UP_AFTER failures in a row."""
    from .market_radar_llm import ModelError
    lay = lay or lc.Layout("calls")
    items = store.pending(brand)
    total = len(items)
    state = {"done": 0, "failed": 0, "streak": 0, "stop": None}
    lock = threading.Lock()
    finished = threading.Event()

    def counts():
        return {"toRead": total, "read": state["done"], "failed": state["failed"], "model": model}

    def watch():                                           # the heartbeat, and the checks that can stop the run
        while not finished.wait(BEAT_S):
            try:
                if run and not store.beat(brand, run, "summarising", counts(), usage.snapshot()):
                    state["stop"] = state["stop"] or "Another read of this brand took over."
                elif run and model_for(brand) != model:
                    state["stop"] = state["stop"] or "The agent's model was changed or switched off, so this run stopped."
            except Exception:  # noqa: BLE001  (a database blip: try again at the next beat)
                pass

    if run:
        store.beat(brand, run, "summarising", counts(), usage.snapshot())
        threading.Thread(target=watch, name="liine-calls-beat", daemon=True).start()
    client = client or (_client() if total else None)
    limit = scheduled_ai.run_limit(MAX_USD_PER_RUN) if total else MAX_USD_PER_RUN

    def one(item):
        if state["stop"]:
            return
        if usage.snapshot()["usd"] >= limit:
            state["stop"] = state["stop"] or ("This run reached its spending limit of $%.2f; the rest are read on a later run." % limit)
            return
        try:
            summary, typ, meta = read_call(item["src"]["cells"], item["transcript"], prompt, model, client)
            usage.add(meta)
            _apply(brand, item, summary, typ, model, lookups, lay)
            with lock:
                state["done"] += 1
                state["streak"] = 0
        except ModelError as e:
            store.save_ai_error(brand, item["row_key"], e, item["in_hash"])
            with lock:
                state["failed"] += 1
                state["streak"] += 1
                if e.kind in ("not_configured", "budget") or state["streak"] >= GIVE_UP_AFTER:
                    state["stop"] = state["stop"] or "The agent stopped: %s" % e
        except Exception as e:  # noqa: BLE001
            store.save_ai_error(brand, item["row_key"], "%s: %s" % (type(e).__name__, str(e)[:200]), item["in_hash"])
            with lock:
                state["failed"] += 1
                state["streak"] += 1
                if state["streak"] >= GIVE_UP_AFTER:
                    state["stop"] = state["stop"] or "The agent stopped after %d failures in a row (last: %s)" % (state["streak"], e)

    try:
        with cf.ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
            list(ex.map(one, items))
    finally:
        finished.set()
    return state["done"], state["failed"], total, state["stop"]


# ── writing into the sheet ─────────────────────────────────────────────────────────────────────────────────────────────

def _writer():
    """A Sheets client that may write (the reads keep their read-only one)."""
    import json as _json
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    raw = os.environ.get("GOOGLE_SA_JSON", "")
    if not raw:
        raise SheetError("GOOGLE_SA_JSON is not set on this server.")
    creds = service_account.Credentials.from_service_account_info(_json.loads(raw), scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return build("sheets", "v4", credentials=creds, cache_discovery=False, static_discovery=True)


def _drive():
    from . import paid_liine
    try:
        return paid_liine._services()[0]
    except paid_liine.LiineError:
        return None


def sheet_modified(drive, sid):
    """When the sheet last changed (Drive's modifiedTime, an ISO string), or None when it cannot be told."""
    if drive is None:
        return None
    try:
        return drive.files().get(fileId=sid, fields="modifiedTime", supportsAllDrives=True).execute().get("modifiedTime")
    except Exception:  # noqa: BLE001
        return None


def settings(brand_key):
    """The brand's agent settings: {"agentModel", "sheetWrite", "writeFrom", "sheetSeen"} (kept with the model check's result)."""
    ev = (store.get_sync(brand_key) or {}).get("eval") or {}
    return {"agentModel": model_for(brand_key, ev), "sheetWrite": ev.get("sheetWrite", True) is not False,
            "writeFrom": ev.get("writeFrom") or "", "sheetSeen": ev.get("sheetSeen") or ""}


def set_sheet_write(brand_key, on, write_from=None):
    fields = {"sheetWrite": bool(on)}
    if write_from:
        fields["writeFrom"] = write_from
    store.update_eval(brand_key, **fields)


def default_write_from(today=None):
    """The Monday of last week: the calls whose transcripts the team is pasting now. Earlier weeks are the team's finished work."""
    import datetime as dt
    today = today or dt.datetime.utcnow().date()
    return (lc.week_start(today) - dt.timedelta(days=7)).isoformat()


def read_col(sheets, sid, title, col, n, formulas=False):
    """One column of a tab's data rows (row 2 to n + 1) as strings, as formulas when asked."""
    if col is None or n <= 0:
        return []
    c = lc.letter(col)
    kw = {"valueRenderOption": "FORMULA"} if formulas else {}
    try:
        got = sheets.spreadsheets().values().get(spreadsheetId=sid, range="%s!%s2:%s%d" % (_q(title), c, c, n + 1), **kw).execute()
    except Exception as e:  # noqa: BLE001
        raise SheetError("Could not read column %s of %s: %s" % (c, title, _why(e)))
    vals = got.get("values", [])
    return [str(vals[i][0]) if i < len(vals) and vals[i] else "" for i in range(n)]


def write_back(brand_key, sid, title="Liine Calls", sheets=None, writer=None, alive=None):
    """Write the agent's Summary and Type (and any missing formulas) into the brand's calls tab. Reads the columns it needs just
    before writing, so a row that moved or a cell the team typed meanwhile is respected. Returns what it did."""
    import datetime as dt
    sheets = sheets or _sheets()
    st = settings(brand_key)
    since = st["writeFrom"]
    if not since:
        since = default_write_from()
        store.update_eval(brand_key, writeFrom=since)
    props = sheet_tabs(sheets, sid).get(title)
    if props is None:
        return {"from": since, "written": 0, "note": "The sheet has no %s tab." % title}
    n = max(0, int(props.get("gridProperties", {}).get("rowCount", 0)) - 1)
    last = lc.letter(max(int(props.get("gridProperties", {}).get("columnCount", 0)), 60) - 1)
    try:
        head_row = (sheets.spreadsheets().values().get(spreadsheetId=sid, range="%s!A1:%s1" % (_q(title), last)).execute()
                    .get("values") or [[]])[0]
    except Exception as e:  # noqa: BLE001
        raise SheetError("Could not read the header row of %s: %s" % (title, _why(e)))
    head = lc.SheetHead(head_row)

    def team_col(name):
        j = head.team_index(name)
        return None if j is None else head.end + 1 + j

    if team_col("type") is None:
        return {"from": since, "written": 0, "note": "%s has no Type column to write into." % title}
    cols = {"call_id": read_col(sheets, sid, title, head.liine.get("call_id"), n),
            "lead_id": read_col(sheets, sid, title, head.liine.get("lead_id"), n)}
    for name in ("type", "summary") + lc.FILL_DOWN:
        cols[name] = read_col(sheets, sid, title, team_col(name), n, formulas=True)
        if alive:
            alive("writing to the sheet")
    items = store.to_write(brand_key, dt.date.fromisoformat(since))
    plan = lc.plan_sheet_writes(head_row, cols, items)
    writer = writer or _writer()
    before = {it["key"]: (it.get("sheetType"), it.get("sheetSum")) for it in items}
    marks = {k: (t, h) for k, t, h in plan["marks"]}
    key_of_row = plan["rowKey"]
    done = {"text": 0, "formulas": 0}

    def send(cells, option):
        for i in range(0, len(cells), WRITES_PER_REQUEST):
            chunk = cells[i:i + WRITES_PER_REQUEST]
            data = [{"range": "%s!%s%d" % (_q(title), lc.letter(c), row), "values": [[v]]} for row, c, v in chunk]
            try:
                writer.spreadsheets().values().batchUpdate(spreadsheetId=sid, body={"valueInputOption": option, "data": data}).execute()
            except Exception as e:  # noqa: BLE001
                status = getattr(getattr(e, "resp", None), "status", None)
                if status == 403:
                    raise SheetError("The agent cannot write into this sheet yet. Share it as Editor with %s (the owner, or anyone "
                                     "who can share it, can do this). The summaries and Types are on this page meanwhile. (%s)"
                                     % (SERVICE_ACCOUNT, _why(e)))
                raise SheetError("Could not write into %s: %s" % (title, _why(e)))
            if alive:
                alive("writing to the sheet")
            yield chunk

    # Text first (RAW: a summary is never read as a formula). After every request the calls it touched are remembered as the
    # agent's, so a write that stops half way never leaves an agent's Type looking like one the team typed. (A call's Type is
    # sent before its Summary, so a remembered summary that did not get there is still a formula and is written next time.)
    unchanged = [(k, t, h) for k, (t, h) in marks.items() if before.get(k) != (t, h) and k not in set(key_of_row.values())]
    store.mark_written(brand_key, unchanged)
    in_sheet = 0
    for chunk in send(plan["text"], "RAW"):
        done["text"] += len(chunk)
        keys = {key_of_row[row] for row, _c, _v in chunk}
        store.mark_written(brand_key, [(k,) + marks[k] for k in keys])
        in_sheet += len(keys)
    for chunk in send(plan["formulas"], "USER_ENTERED"):
        done["formulas"] += len(chunk)
    return {"from": since, "calls": len(items), "written": in_sheet, "cells": done["text"], "formulas": done["formulas"],
            "typed": plan["typed"], "missing": plan["missing"]}


# ── the job ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def sync(brand_key, by="", summarise_calls=True, sheets=None, client=None, run=None, writer=None, drive=None):
    """Run one job now (in the calling thread), as `run` when the caller already claimed the brand. False when a job for the
    brand is already running."""
    b = lc.brand(brand_key)
    if not b or not b.get("sheet"):
        raise SheetError("This brand has no sheet connected yet.")
    run = run or store.claim(brand_key, by, STALE_S)
    if not run:
        return False
    usage = Usage()

    def alive(phase=None):
        if not store.beat(brand_key, run, phase, None, usage.snapshot()):
            raise LostOwnership()

    try:
        sheets = sheets or _sheets()
        drive = _drive() if drive is None else drive
        seen = sheet_modified(drive, b["sheet"])         # before the read: a change made while it reads is caught next time
        before = store.get_sync(brand_key) or {}
        tabs = sheet_tabs(sheets, b["sheet"])
        prompt = read_prompt(sheets, b["sheet"]) if "Prompt" in tabs else ""
        if prompt is None:                                # it could not be read: keep the last one, so no call is read again
            prompt = before.get("prompt") or ""
        counts, lay_calls, look_calls = {}, None, None
        for tab, title in lc.TABS.items():
            alive("reading %s" % title)
            if title not in tabs:
                if not store.clear_tab(brand_key, tab, run):
                    raise LostOwnership()
                counts[tab] = {"missing": True}
                continue
            head_row, raw = read_tab(sheets, b["sheet"], title, tabs[title], on_block=lambda t=title: alive("reading %s" % t))
            head = lc.SheetHead(head_row)
            if not head.has_liine():
                raise SheetError("%s does not start with Liine's columns (Call_Id, Lead_Id, ...)." % title)
            typed = read_typed(sheets, b["sheet"], title, head, len(raw))
            look = lookup_of(head, raw, tab)
            rows, lay = build_rows(brand_key, tab, head_row, raw, look, prompt, store.ai_of(brand_key, tab), typed)
            if not store.replace_rows(brand_key, tab, rows, run, lay.sheet_team, look):
                raise LostOwnership()
            counts[tab] = {"rows": len(rows)}
            if tab == "calls":
                lay_calls, look_calls = lay, look
        # The team's export of the Local Services Ads leads (Google's API gives none for healthcare categories).
        alive("reading %s" % lc.LSA_TAB)
        if lc.LSA_TAB in tabs:
            got = read_tab(sheets, b["sheet"], lc.LSA_TAB, tabs[lc.LSA_TAB], on_block=lambda: alive("reading %s" % lc.LSA_TAB))
            lsa = lc.lsa_rows(got[0], got[1]) if got else []
        else:
            lsa = None
        if not store.replace_lsa(brand_key, lsa, run):
            raise LostOwnership()
        counts["lsa"] = {"leads": len(lsa)} if lsa is not None else {"missing": True}
        store.save_meta(brand_key, run, prompt)
        model = model_for(brand_key)
        stop = None
        if summarise_calls and model and lay_calls is not None:
            done, failed, total, stop = summarise(brand_key, prompt, look_calls, model, usage, client, lay_calls, run)
            counts["agent"] = {"toRead": total, "read": done, "failed": failed, "model": model}
        if summarise_calls and lay_calls is not None and settings(brand_key)["sheetWrite"]:
            alive("writing to the sheet")
            try:
                counts["sheet"] = write_back(brand_key, b["sheet"], lc.TABS["calls"], sheets, writer, alive)
                if counts["sheet"].get("cells") or counts["sheet"].get("formulas"):
                    seen = sheet_modified(drive, b["sheet"]) or seen    # its own writes are not a change to read again for
            except SheetError as e:
                counts["sheet"] = {"error": str(e)}
        if seen:
            store.update_eval(brand_key, sheetSeen=seen)
        quiet = stop and stop.startswith("The agent's model was changed")    # someone switched it: not a failure
        store.finish(brand_key, run, "failed" if stop and not quiet else "done", stop, counts, usage.snapshot())
        return True
    except LostOwnership:
        log.info("liine calls: run %s of %s was taken over and stopped", run, brand_key)
        return True
    except SheetError as e:
        store.finish(brand_key, run, "failed", str(e), None, usage.snapshot())
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("liine calls: sync of %s failed", brand_key)
        store.finish(brand_key, run, "failed", "%s: %s" % (type(e).__name__, str(e)[:300]), None, usage.snapshot())
        return True


def start(brand_key, by="", summarise_calls=True):
    """Claim the brand now and run the job in the background. False when a job is already running for it (no thread is
    started). Because the claim happens here, the page sees the job as running as soon as this returns."""
    run = store.claim(brand_key, by, STALE_S)
    if not run:
        return False
    threading.Thread(target=sync, args=(brand_key, by, summarise_calls), kwargs={"run": run},
                     name="liine-calls-%s" % brand_key, daemon=True).start()
    return True


def model_for(brand_key, ev=None):
    """The model the agent reads a brand's calls with, or "" when an admin switched it off for the brand (rows are still read and
    shown). A brand no admin has set uses DEFAULT_MODEL: once the team pastes a transcript, the rest is the agent's."""
    if ev is None:
        ev = (store.get_sync(brand_key) or {}).get("eval") or {}
    if "agentModel" not in ev:
        return DEFAULT_MODEL
    model = (ev.get("agentModel") or "").strip()
    return (model if model in MODELS else DEFAULT_MODEL) if model else ""     # a model saved before (Sonnet, Opus) reads with the current one


def set_model(brand_key, model):
    store.update_eval(brand_key, agentModel=model if model in MODELS else "")


# ── the hourly run ────────────────────────────────────────────────────────────────────────────────────────────────────

_SCHEDULED = threading.Lock()


def due(st, modified, now=None):
    """Why a brand's sheet should be read now, or None. `st` is its saved state (store.get_sync), `modified` the sheet's Drive
    modifiedTime (None when it cannot be told)."""
    import datetime as dt
    if not st or not st.get("readAt"):
        return "not read yet"
    if st.get("status") == "running":
        return None
    if st.get("status") == "stalled":
        return "the last read stopped"
    ev = st.get("eval") or {}
    if modified and modified != ev.get("sheetSeen"):
        return "the sheet changed"
    now = now or dt.datetime.now(dt.timezone.utc)
    if (now - dt.datetime.fromisoformat(st["readAt"])).total_seconds() > AUTO_SYNC_S:
        return "six hours since the last read"
    agent = (st.get("counts") or {}).get("agent") or {}
    if model_for("", ev) and agent and agent.get("toRead", 0) > agent.get("read", 0) + agent.get("failed", 0):
        return "calls still waiting for the agent"
    return None


def scheduled(by="schedule", drive=None):
    """Read every connected brand whose sheet is due, one after another (in the calling thread). Returns {brand: why or None}.
    Two never run at once in one worker; the per-brand claim keeps two workers apart."""
    if not _SCHEDULED.acquire(blocking=False):
        return {"skipped": "a scheduled run is already going"}
    out = {}
    try:
        drive = _drive() if drive is None else drive
        for b in lc.BRANDS:
            if not b.get("sheet"):
                continue
            try:
                why = due(store.get_sync(b["key"], STALE_S), sheet_modified(drive, b["sheet"]))
                out[b["key"]] = why
                if why:
                    with scheduled_ai.run("Liine Call Log"):
                        sync(b["key"], by, drive=drive)
            except Exception as e:  # noqa: BLE001  (one brand failing never stops the others)
                log.exception("liine calls: scheduled read of %s failed", b["key"])
                out[b["key"]] = "failed: %s" % str(e)[:160]
    finally:
        _SCHEDULED.release()
    return out


def start_scheduled(by="schedule"):
    threading.Thread(target=scheduled, args=(by,), name="liine-calls-scheduled", daemon=True).start()


# ── checking a model against the team ──────────────────────────────────────────────────────────────────────────────────

def eval_running(brand_key):
    """True while a check for the brand is running and has not gone quiet for EVAL_STALE_S."""
    ev = (store.get_sync(brand_key) or {}).get("eval") or {}
    if ev.get("status") != "running":
        return False
    try:
        started = time.mktime(time.strptime(ev.get("startedAt", ""), "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    except ValueError:
        return False
    return time.time() - started < EVAL_STALE_S


def evaluate(brand_key, models, n=60, client=None):
    """Read `n` calls the team typed by hand with each model and score the Type against the team's. Saves the result, never the
    summaries, and never changes the agent's model."""
    st = store.get_sync(brand_key) or {}
    prompt = st.get("prompt") or ""
    results = {}
    models = [m for m in models if m in MODELS] or [DEFAULT_MODEL]
    store.update_eval(brand_key, status="running", startedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), results={}, error=None)
    try:
        sample = store.sample_for_eval(brand_key, n)
        store.update_eval(brand_key, n=len(sample))
        client = client or _client()
        for model in models:
            usage = Usage()
            res = {"same": 0, "n": 0, "failed": 0, "differ": [], "confusion": {}}
            lock = threading.Lock()

            def one(item, model=model, usage=usage, res=res):
                try:
                    summary, typ, meta = read_call(item["src"]["cells"], item["transcript"], prompt, model, client)
                    usage.add(meta)
                except Exception as e:  # noqa: BLE001
                    with lock:
                        res["failed"] += 1
                        res.setdefault("errors", []).append(str(e)[:160])
                    return
                team = item["team_type"]
                with lock:
                    res["n"] += 1
                    res["same"] += int(team.lower() == typ.lower())
                    res["confusion"].setdefault(team, {}).setdefault(typ, 0)
                    res["confusion"][team][typ] += 1
                    if team.lower() != typ.lower() and len(res["differ"]) < 25:
                        res["differ"].append({"key": item["row_key"], "team": team, "agent": typ, "summary": summary[:400]})

            with cf.ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
                list(ex.map(one, sample))
            res["usage"] = usage.snapshot()
            res["perCallUsd"] = round(res["usage"]["usd"] / max(1, res["usage"]["calls"]), 5)
            results[model] = res
            store.update_eval(brand_key, results=results)
        store.update_eval(brand_key, status="done", finishedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    except Exception as e:  # noqa: BLE001
        log.exception("liine calls: check of %s failed", brand_key)
        store.update_eval(brand_key, status="failed", error=str(e)[:300], finishedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return (store.get_sync(brand_key) or {}).get("eval")


def start_eval(brand_key, models, n=60):
    """Start a check in the background. False when one is already running for the brand."""
    if eval_running(brand_key):
        return False
    threading.Thread(target=evaluate, args=(brand_key, models, n), name="liine-calls-eval", daemon=True).start()
    return True

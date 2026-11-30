"""Liine Call Log: the job that reads a brand's sheet and has the agent read the calls.

  sync(brand)   1. read the brand's "Liine Calls" and "Liine Forms" tabs (every column, in blocks of rows), the AZ:BA lookup
                   tables and the team's prompt (tab "Prompt", B1), with the platform's service account (read only)
                2. store every row as the table shows it, keeping the agent's earlier summary of a call whose transcript and
                   outcome have not changed
                3. if the agent is on for the brand, read every call with a transcript it has not read yet: a 3 to 4 line
                   summary (AX) and the Type (AU), several calls at a time

One job per brand at a time, across workers: the job's state is in Postgres, with a heartbeat, so a job a deploy stopped is
picked up by the next one and goes on from the first call not yet read (every summary is saved as soon as it is written).

  evaluate(brand, models, n)   reads n calls the team typed in the sheet with each model, saves nothing but the score:
                               how often the model's Type matches the team's, what it cost, and where they differ

Nothing is written to the sheet or to Liine.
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

log = logging.getLogger(__name__)

STALE_S = 180
CONCURRENCY = int(os.environ.get("LIINE_CALLS_CONCURRENCY", "6"))
ROWS_PER_READ = 1000
MODELS = ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"]
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_TOKENS = 1200
GIVE_UP_AFTER = 25                                    # failures in a row before the job stops (the API is down or out of credit)


SERVICE_ACCOUNT = "signal-tracker@signal-tracker-496308.iam.gserviceaccount.com"


class SheetError(Exception):
    """Something the page can show as it is."""


def _sheets():
    from . import paid_liine
    try:
        return paid_liine._services()[1]
    except paid_liine.LiineError as e:
        raise SheetError(str(e))


def _why(e):
    from .paid_liine import why
    return why(e)


def read_tab(sheets, sid, title):
    """(header, rows) of one tab, every column, read in blocks of ROWS_PER_READ rows (a whole tab with its transcripts is
    tens of megabytes, too much for one reply). None when the sheet has no such tab."""
    try:
        meta = sheets.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties(title,gridProperties)").execute()
    except Exception as e:  # noqa: BLE001
        status = getattr(getattr(e, "resp", None), "status", None)
        if status in (403, 404):
            raise SheetError("The platform cannot open this brand's sheet yet. Share it as Viewer with %s (the owner, or anyone who "
                             "can share it, can do this), then press Read the sheet again. (%s)" % (SERVICE_ACCOUNT, _why(e)))
        raise SheetError("Could not open the brand's sheet (%s)." % _why(e))
    props = None
    for s in meta.get("sheets", []):
        p = s.get("properties", {})
        if p.get("title") == title:
            props = p
    if props is None:
        return None
    grid = props.get("gridProperties", {})
    n_rows, n_cols = int(grid.get("rowCount", 0)), int(grid.get("columnCount", 0))
    last = lc.letter(max(n_cols, 60) - 1)
    q = "'%s'" % title.replace("'", "''")
    rows = []
    start = 1
    while start <= max(n_rows, 1):
        end = start + ROWS_PER_READ - 1
        try:
            got = sheets.spreadsheets().values().get(spreadsheetId=sid, range="%s!A%d:%s%d" % (q, start, last, end)).execute()
        except Exception as e:  # noqa: BLE001
            raise SheetError("Could not read rows %d to %d of %s: %s" % (start, end, title, _why(e)))
        block = got.get("values", [])
        if end < n_rows:                                  # Google leaves out empty rows at the end of a block: keep the rows
            block = block + [[]] * (ROWS_PER_READ - len(block))  # after it at their own row numbers
        rows.extend(block)
        start = end + 1
    while rows and not any(str(c).strip() for c in rows[-1]):
        rows.pop()
    if not rows:
        return [], []
    return rows[0], rows[1:]


def read_prompt(sheets, sid):
    try:
        got = sheets.spreadsheets().values().get(spreadsheetId=sid, range="'Prompt'!B1").execute()
        v = got.get("values", [[""]])
        return (v[0][0] if v and v[0] else "").strip()
    except Exception:  # noqa: BLE001  (no Prompt tab: the built-in copy is used)
        return ""


def lookup_of(head, raw_rows, tab):
    """The tab's own lookup table ("Lead Status look" -> "Type of the Call"), or the copy in liine_calls."""
    keys, vals = head.column(raw_rows, "Lead Status look"), head.column(raw_rows, "Type of the Call")
    pairs = [(k, v) for k, v in zip(keys, vals) if k and v]
    return pairs or list(lc.DEFAULT_LOOKUP[tab])


def emails_of(head, raw_rows):
    """The team's Email list on a forms tab (what Vlookup looks the lead's email up in)."""
    return frozenset(e.lower() for e in head.column(raw_rows, "Email") if e)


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


def build_rows(brand, tab, head_row, raw_rows, lookup_table, prompt, ai_map):
    """(the rows to store for one tab, as dicts with liine_calls_store.ROW_COLS keys, the tab's Layout)."""
    head = lc.SheetHead(head_row)
    lay = lc.Layout(tab, head.team)
    emails = emails_of(head, raw_rows) if tab == "forms" else frozenset()
    split = []
    for pos, raw in enumerate(raw_rows, start=2):                                   # the sheet's row number
        cells, team, liine_text = head.split(raw)
        if lc.is_blank(cells):
            continue
        split.append((pos, cells, team, liine_text))
    keys = lc.row_keys([s[1] for s in split])
    out = []
    for key, (pos, cells, team, liine_text) in zip(keys, split):
        pasted = lc.team_value(lay.sheet_team, team, "transcript")
        transcript = lc.transcript_of(cells, pasted, liine_text) if tab == "calls" else ""
        ih = lc.input_hash(cells, transcript, prompt) if transcript else ""
        prev = ai_map.get(key)
        ai = {"summary": prev["summary"], "type": prev["type"]} if prev and transcript and prev["hash"] == ih else None
        full, info = lc.derive(lay, cells, team, transcript, lookup_table, emails, ai)
        stored, tpos = stored_cells(lay, full, transcript)
        keep = [t if lay.sheet_team[j].lower() not in ("transcript",) else "" for j, t in enumerate(team[:len(lay.sheet_team)])]
        d = lc.parse_date(cells[lc.C_DATE])
        out.append({
            "brand": brand, "tab": tab, "row_key": key, "pos": pos,
            "src": {"cells": cells, "team": keep},
            "transcript": transcript, "in_hash": ih, "cells": stored, "tpos": tpos, "d": d,
            "ts": "%s %s" % (d.isoformat() if d else "", cells[lc.C_TIME]), "month": info["month"], "type": info["type"],
            "category": info["category"], "itype": cells[lc.C_ITYPE],
            "team_type": lc.team_value(lay.sheet_team, team, "type").strip(),
            "search": search_text(cells, info["summary"] if (ai or not transcript) else ""),
            "ai_hash": prev["hash"] if ai else None, "summary": prev["summary"] if ai else None,
            "ai_type": prev["type"] if ai else None, "ai_model": prev["model"] if ai else None, "ai_at": prev["at"] if ai else None,
        })
    return out, lay


# ── the model ──────────────────────────────────────────────────────────────────────────────────────────────────────────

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
    full, info = lc.derive(lay, cells, team, item["transcript"], [tuple(p) for p in lookups], frozenset(),
                           {"summary": summary, "type": typ})
    stored, _tp = stored_cells(lay, full, item["transcript"])
    store.save_ai(brand, item["row_key"], item["in_hash"], summary, typ, model, stored, info["category"], search_text(cells, summary))


def summarise(brand, prompt, lookups, model, usage, client=None, lay=None):
    """Read every call the agent has not read. Returns (done, failed). Stops early when GIVE_UP_AFTER calls fail in a row."""
    from .market_radar_llm import ModelError
    items = store.pending(brand)
    total = len(items)
    state = {"done": 0, "failed": 0, "streak": 0, "stop": None, "last": 0.0}
    lock = threading.Lock()

    def one(item):
        if state["stop"]:
            return
        try:
            summary, typ, meta = read_call(item["src"]["cells"], item["transcript"], prompt, model, client)
            usage.add(meta)
            _apply(brand, item, summary, typ, model, lookups, lay or lc.Layout("calls"))
            with lock:
                state["done"] += 1
                state["streak"] = 0
        except ModelError as e:
            store.save_ai_error(brand, item["row_key"], e)
            with lock:
                state["failed"] += 1
                state["streak"] += 1
                if e.kind in ("not_configured", "budget") or state["streak"] >= GIVE_UP_AFTER:
                    state["stop"] = "The agent stopped: %s" % e
        except Exception as e:  # noqa: BLE001
            store.save_ai_error(brand, item["row_key"], "%s: %s" % (type(e).__name__, str(e)[:200]))
            with lock:
                state["failed"] += 1
                state["streak"] += 1
                if state["streak"] >= GIVE_UP_AFTER:
                    state["stop"] = "The agent stopped after %d failures in a row (last: %s)" % (state["streak"], e)
        now = time.monotonic()
        if now - state["last"] > 5:
            state["last"] = now
            store.beat(brand, "summarising", {"toRead": total, "read": state["done"], "failed": state["failed"]}, usage.snapshot())

    store.beat(brand, "summarising", {"toRead": total, "read": 0, "failed": 0})
    with cf.ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        list(ex.map(one, items))
    return state["done"], state["failed"], total, state["stop"]


# ── the job ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def sync(brand_key, by="", summarise_calls=True, sheets=None, client=None):
    """Run one job now (in the calling thread). Returns False when a job for the brand is already running."""
    b = lc.brand(brand_key)
    if not b or not b.get("sheet"):
        raise SheetError("This brand has no sheet connected yet.")
    if not store.claim(brand_key, by, STALE_S):
        return False
    usage = Usage()
    try:
        sheets = sheets or _sheets()
        lookups, counts, layouts = {}, {}, {}
        prompt = read_prompt(sheets, b["sheet"])
        for tab, title in lc.TABS.items():
            store.beat(brand_key, "reading %s" % title)
            got = read_tab(sheets, b["sheet"], title)
            if got is None:
                counts[tab] = {"missing": True}
                continue
            head_row, raw = got
            head = lc.SheetHead(head_row)
            if not head.has_liine():
                raise SheetError("%s does not start with Liine's columns (Call_Id, Lead_Id, ...)." % title)
            lookups[tab] = lookup_of(head, raw, tab)
            rows, layouts[tab] = build_rows(brand_key, tab, head_row, raw, lookups[tab], prompt, store.ai_of(brand_key, tab))
            store.replace_rows(brand_key, tab, rows)
            counts[tab] = {"rows": len(rows)}
        store.save_meta(brand_key, {k: [list(p) for p in v] for k, v in lookups.items()}, prompt,
                        {k: v.to_json() for k, v in layouts.items()})
        model = model_for(brand_key)
        stop = None
        if summarise_calls and model:
            done, failed, total, stop = summarise(brand_key, prompt, lookups.get("calls") or lc.DEFAULT_LOOKUP["calls"], model,
                                                  usage, client, layouts.get("calls"))
            counts["agent"] = {"toRead": total, "read": done, "failed": failed, "model": model}
        store.finish(brand_key, "failed" if stop else "done", stop, counts, usage.snapshot())
        return True
    except SheetError as e:
        store.finish(brand_key, "failed", str(e), None, usage.snapshot())
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("liine calls: sync of %s failed", brand_key)
        store.finish(brand_key, "failed", "%s: %s" % (type(e).__name__, str(e)[:300]), None, usage.snapshot())
        return True


def start(brand_key, by="", summarise_calls=True):
    """Run a job in the background. Returns False when one is already running for the brand (no thread is started)."""
    st = store.get_sync(brand_key, STALE_S)
    if st and st["status"] == "running":
        return False
    threading.Thread(target=sync, args=(brand_key, by, summarise_calls), name="liine-calls-%s" % brand_key, daemon=True).start()
    return True


def model_for(brand_key):
    """The model the agent reads a brand's calls with, or "" when the agent is off for it (rows are still read and shown)."""
    st = store.get_sync(brand_key) or {}
    return ((st.get("eval") or {}).get("agentModel") or "").strip()


def set_model(brand_key, model):
    st = store.get_sync(brand_key) or {}
    ev = dict(st.get("eval") or {})
    ev["agentModel"] = model if model in MODELS else ""
    store.save_eval(brand_key, ev)


# ── checking a model against the team ──────────────────────────────────────────────────────────────────────────────────

def evaluate(brand_key, models, n=60, client=None):
    """Read `n` calls the team typed with each model and score the Type against the team's. Saves the result (and keeps the
    agent's model setting)."""
    st = store.get_sync(brand_key) or {}
    ev = dict(st.get("eval") or {})
    prompt = st.get("prompt") or ""
    sample = store.sample_for_eval(brand_key, n)
    ev.update({"status": "running", "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "n": len(sample),
               "results": {}})
    store.save_eval(brand_key, ev)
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
        ev["results"][model] = res
        ev["agentModel"] = model_for(brand_key)                 # someone may have changed it while this ran
        store.save_eval(brand_key, ev)
    ev["status"] = "done"
    ev["finishedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    ev["agentModel"] = model_for(brand_key)
    store.save_eval(brand_key, ev)
    return ev


def start_eval(brand_key, models, n=60):
    threading.Thread(target=evaluate, args=(brand_key, models, n), name="liine-calls-eval", daemon=True).start()

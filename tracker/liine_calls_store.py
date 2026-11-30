"""Liine Call Log: where the rows and the agent's summaries are kept (Postgres, the same database as the rest of Paid Marketing).

  pm_liine_calls       one row of a brand's Liine Calls or Liine Forms tab: Liine's cells (A..AQ), what the team typed after
                       them, the transcript (and where its column is), the cells in the brand's own column order, and the agent's summary and Type with the
                       hash of what they were written from (so a call is only read again when its transcript or outcome changes)
  pm_liine_call_sync   one per brand: the last read of the sheet, the job's state (one job at a time, with a heartbeat so a job
                       a deploy killed is taken over), the sheet's lookup tables, team headers and prompt, the agent's model and
                       the last accuracy check

The transcripts are patient calls: every route that reads this is behind the Position2 login, and nothing here leaves it.
"""
from __future__ import annotations

import json
import threading

from . import paid_store
from .paid_store import StoreUnavailable  # noqa: F401  (callers catch it from here)

SCHEMA = """
CREATE TABLE IF NOT EXISTS pm_liine_calls (
    brand         TEXT NOT NULL,
    tab           TEXT NOT NULL,
    row_key       TEXT NOT NULL,
    pos           INTEGER NOT NULL,
    src           JSONB NOT NULL,
    transcript    TEXT NOT NULL DEFAULT '',
    in_hash       TEXT NOT NULL DEFAULT '',
    cells         JSONB NOT NULL,
    d             DATE,
    ts            TEXT NOT NULL DEFAULT '',
    month         TEXT NOT NULL DEFAULT '',
    type          TEXT NOT NULL DEFAULT '',
    category      TEXT NOT NULL DEFAULT '',
    itype         TEXT NOT NULL DEFAULT '',
    team_type     TEXT NOT NULL DEFAULT '',
    search        TEXT NOT NULL DEFAULT '',
    ai_hash       TEXT,
    summary       TEXT,
    ai_type       TEXT,
    ai_model      TEXT,
    ai_at         TIMESTAMPTZ,
    ai_error      TEXT,
    PRIMARY KEY (brand, tab, row_key)
);
ALTER TABLE pm_liine_calls ADD COLUMN IF NOT EXISTS tpos INTEGER NOT NULL DEFAULT 48;
CREATE INDEX IF NOT EXISTS pm_liine_calls_list ON pm_liine_calls (brand, tab, d DESC, ts DESC);
CREATE INDEX IF NOT EXISTS pm_liine_calls_pos ON pm_liine_calls (brand, tab, pos);
CREATE TABLE IF NOT EXISTS pm_liine_call_sync (
    brand         TEXT PRIMARY KEY,
    status        TEXT NOT NULL DEFAULT 'idle',
    phase         TEXT NOT NULL DEFAULT '',
    started_at    TIMESTAMPTZ,
    beat_at       TIMESTAMPTZ,
    finished_at   TIMESTAMPTZ,
    read_at       TIMESTAMPTZ,
    started_by    TEXT NOT NULL DEFAULT '',
    counts        JSONB NOT NULL DEFAULT '{}'::jsonb,
    error         TEXT,
    lookups       JSONB NOT NULL DEFAULT '{}'::jsonb,
    prompt        TEXT NOT NULL DEFAULT '',
    usage         JSONB NOT NULL DEFAULT '{}'::jsonb,
    eval          JSONB NOT NULL DEFAULT '{}'::jsonb
);
ALTER TABLE pm_liine_call_sync ADD COLUMN IF NOT EXISTS headers JSONB NOT NULL DEFAULT '{}'::jsonb;
"""

_READY = False
_LOCK = threading.Lock()


def ensure():
    global _READY
    if _READY:
        return
    with _LOCK:
        if _READY:
            return
        conn = paid_store._connect()
        try:
            with conn.cursor() as cur:
                cur.execute(SCHEMA)
            conn.commit()
        finally:
            conn.close()
        _READY = True


def _tx():
    ensure()
    return paid_store._tx()


def _iso(v):
    return v.isoformat() if v else None


# ── the job's state ──────────────────────────────────────────────────────────────────────────────────────────────────

def claim(brand, by, stale_s):
    """Start a job for `brand` unless one is already running (a running job with no heartbeat for `stale_s` seconds is
    taken over). True when this caller got it."""
    with _tx() as cur:
        cur.execute("INSERT INTO pm_liine_call_sync (brand) VALUES (%s) ON CONFLICT (brand) DO NOTHING", (brand,))
        cur.execute(
            "UPDATE pm_liine_call_sync SET status='running', phase='reading', started_at=now(), beat_at=now(), finished_at=NULL,"
            " error=NULL, started_by=%s, counts='{}'::jsonb, usage='{}'::jsonb"
            " WHERE brand=%s AND (status<>'running' OR beat_at < now() - make_interval(secs => %s)) RETURNING brand",
            (by or "", brand, int(stale_s)))
        return cur.fetchone() is not None


def beat(brand, phase=None, counts=None, usage=None):
    with _tx() as cur:
        cur.execute(
            "UPDATE pm_liine_call_sync SET beat_at=now(), phase=COALESCE(%s, phase),"
            " counts=COALESCE(%s::jsonb, counts), usage=COALESCE(%s::jsonb, usage) WHERE brand=%s",
            (phase, json.dumps(counts) if counts is not None else None, json.dumps(usage) if usage is not None else None, brand))


def finish(brand, status, error=None, counts=None, usage=None):
    with _tx() as cur:
        cur.execute(
            "UPDATE pm_liine_call_sync SET status=%s, phase='', finished_at=now(), beat_at=now(), error=%s,"
            " counts=COALESCE(%s::jsonb, counts), usage=COALESCE(%s::jsonb, usage) WHERE brand=%s",
            (status, (error or None) and str(error)[:600], json.dumps(counts) if counts is not None else None,
             json.dumps(usage) if usage is not None else None, brand))


def save_meta(brand, lookups, prompt, headers=None):
    """What the last read found: each tab's lookup table, the team's prompt and each tab's team headers (its column layout)."""
    with _tx() as cur:
        cur.execute("UPDATE pm_liine_call_sync SET lookups=%s::jsonb, prompt=%s, headers=%s::jsonb, read_at=now() WHERE brand=%s",
                    (json.dumps(lookups), prompt or "", json.dumps(headers or {}), brand))


def save_eval(brand, result):
    with _tx() as cur:
        cur.execute("INSERT INTO pm_liine_call_sync (brand) VALUES (%s) ON CONFLICT (brand) DO NOTHING", (brand,))
        cur.execute("UPDATE pm_liine_call_sync SET eval=%s::jsonb WHERE brand=%s", (json.dumps(result), brand))


def get_sync(brand, stale_s=180):
    with _tx() as cur:
        cur.execute(
            "SELECT status, phase, started_at, beat_at, finished_at, read_at, started_by, counts, error, lookups, prompt, usage,"
            " eval, (status='running' AND beat_at < now() - make_interval(secs => %s)), headers FROM pm_liine_call_sync WHERE brand=%s",
            (int(stale_s), brand))
        r = cur.fetchone()
    if not r:
        return None
    return {"status": "stalled" if r[13] else r[0], "phase": r[1], "startedAt": _iso(r[2]), "beatAt": _iso(r[3]),
            "finishedAt": _iso(r[4]), "readAt": _iso(r[5]), "startedBy": r[6], "counts": r[7] or {}, "error": r[8],
            "lookups": r[9] or {}, "prompt": r[10] or "", "usage": r[11] or {}, "eval": r[12] or {}, "headers": r[14] or {}}


# ── the rows ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def ai_of(brand, tab):
    """{row_key: {"hash", "summary", "type", "model", "at"}} for every row the agent has read."""
    with _tx() as cur:
        cur.execute("SELECT row_key, ai_hash, summary, ai_type, ai_model, ai_at FROM pm_liine_calls"
                    " WHERE brand=%s AND tab=%s AND ai_hash IS NOT NULL", (brand, tab))
        return {r[0]: {"hash": r[1], "summary": r[2], "type": r[3], "model": r[4], "at": r[5]} for r in cur.fetchall()}


ROW_COLS = ("brand", "tab", "row_key", "pos", "src", "transcript", "in_hash", "cells", "tpos", "d", "ts", "month", "type",
            "category", "itype", "team_type", "search", "ai_hash", "summary", "ai_type", "ai_model", "ai_at")


def replace_rows(brand, tab, rows):
    """Make the stored rows of a brand's tab exactly `rows` (dicts with ROW_COLS keys, brand and tab included), in one
    transaction: rows the sheet no longer has go, the rest are written as read."""
    from psycopg2.extras import execute_values
    with _tx() as cur:
        cur.execute("DELETE FROM pm_liine_calls WHERE brand=%s AND tab=%s", (brand, tab))
        vals = []
        for r in rows:
            vals.append(tuple(json.dumps(r[c]) if c in ("src", "cells") else r.get(c) for c in ROW_COLS))
        for i in range(0, len(vals), 400):
            execute_values(cur, "INSERT INTO pm_liine_calls (%s) VALUES %%s" % ", ".join(ROW_COLS), vals[i:i + 400],
                           template="(" + ", ".join("%s::jsonb" if c in ("src", "cells") else "%s" for c in ROW_COLS) + ")")


def pending(brand, limit=100000):
    """Calls with a transcript the agent has not read (or whose transcript or outcome changed since), oldest first."""
    with _tx() as cur:
        cur.execute(
            "SELECT row_key, src, transcript, in_hash FROM pm_liine_calls WHERE brand=%s AND tab='calls' AND transcript<>''"
            " AND (ai_hash IS NULL OR ai_hash<>in_hash) ORDER BY pos LIMIT %s", (brand, int(limit)))
        return [{"row_key": r[0], "src": r[1], "transcript": r[2], "in_hash": r[3]} for r in cur.fetchall()]


def save_ai(brand, row_key, in_hash, summary, typ, model, cells, category, search):
    """The agent's read of one call. Written only if the row still has the transcript it was written from."""
    with _tx() as cur:
        cur.execute(
            "UPDATE pm_liine_calls SET ai_hash=%s, summary=%s, ai_type=%s, ai_model=%s, ai_at=now(), ai_error=NULL,"
            " cells=%s::jsonb, type=%s, category=%s, search=%s WHERE brand=%s AND tab='calls' AND row_key=%s AND in_hash=%s",
            (in_hash, summary, typ, model, json.dumps(cells), typ, category, search, brand, row_key, in_hash))
        return cur.rowcount


def save_ai_error(brand, row_key, error):
    with _tx() as cur:
        cur.execute("UPDATE pm_liine_calls SET ai_error=%s WHERE brand=%s AND tab='calls' AND row_key=%s",
                    (str(error)[:400], brand, row_key))


def counts(brand):
    """How many rows each tab has, how many calls have a transcript, how many the agent has read, how many wait, how many failed."""
    with _tx() as cur:
        cur.execute(
            "SELECT tab, count(*), count(*) FILTER (WHERE transcript<>''),"
            " count(*) FILTER (WHERE transcript<>'' AND ai_hash=in_hash),"
            " count(*) FILTER (WHERE transcript<>'' AND (ai_hash IS NULL OR ai_hash<>in_hash)),"
            " count(*) FILTER (WHERE transcript<>'' AND ai_error IS NOT NULL AND (ai_hash IS NULL OR ai_hash<>in_hash)),"
            " max(d) FROM pm_liine_calls WHERE brand=%s GROUP BY tab", (brand,))
        out = {}
        for r in cur.fetchall():
            out[r[0]] = {"rows": r[1], "withTranscript": r[2], "summarised": r[3], "waiting": r[4], "failed": r[5],
                         "newest": r[6].isoformat() if r[6] else None}
        return out


# ── reading for the page ─────────────────────────────────────────────────────────────────────────────────────────────

SORTS = {"newest": "d DESC NULLS LAST, ts DESC, pos DESC", "oldest": "d ASC NULLS LAST, ts ASC, pos ASC", "sheet": "pos ASC"}


def _where(brand, tab, f):
    sql = ["brand=%s", "tab=%s"]
    args = [brand, tab]
    if f.get("month"):
        sql.append("month=%s")
        args.append(f["month"])
    if f.get("type"):
        sql.append("lower(type)=lower(%s)")
        args.append(f["type"])
    if f.get("category"):
        sql.append("category=%s")
        args.append(f["category"])
    if f.get("itype"):
        sql.append("itype=%s")
        args.append(f["itype"])
    if f.get("from"):
        sql.append("d >= %s")
        args.append(f["from"])
    if f.get("to"):
        sql.append("d <= %s")
        args.append(f["to"])
    if f.get("q"):
        sql.append("search LIKE %s")
        args.append("%" + f["q"].lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if f.get("state") == "waiting":
        sql.append("transcript<>'' AND (ai_hash IS NULL OR ai_hash<>in_hash)")
    elif f.get("state") == "summarised":
        sql.append("transcript<>'' AND ai_hash=in_hash")
    elif f.get("state") == "differs":
        sql.append("transcript<>'' AND ai_hash=in_hash AND team_type<>'' AND lower(team_type)<>lower(ai_type)")
    return " AND ".join(sql), args


def _full(cells, transcript, tpos):
    """The stored cells with the transcript put back in its column (it is kept once, in its own database column)."""
    if transcript and tpos is not None and 0 <= tpos < len(cells):
        cells = list(cells)
        cells[tpos] = transcript
    return cells


def query(brand, tab, f, page=1, size=50, sort="newest"):
    """One page of rows for the table: {total, rows: [{key, cells, transcriptChars, waiting, error, teamType, aiModel}]}. The
    transcript itself is not sent with the page (it is long): a row's full text comes from `row`."""
    where, args = _where(brand, tab, f)
    order = SORTS.get(sort, SORTS["newest"])
    with _tx() as cur:
        cur.execute("SELECT count(*) FROM pm_liine_calls WHERE " + where, args)
        total = cur.fetchone()[0]
        cur.execute(
            "SELECT row_key, cells, length(transcript), (transcript<>'' AND (ai_hash IS NULL OR ai_hash<>in_hash)), ai_error,"
            " team_type, ai_model FROM pm_liine_calls WHERE " + where + " ORDER BY " + order + " LIMIT %s OFFSET %s",
            args + [int(size), int(max(0, page - 1) * size)])
        rows = [{"key": r[0], "cells": r[1], "transcriptChars": r[2], "waiting": bool(r[3]), "error": r[4] if r[3] else None,
                 "teamType": r[5], "aiModel": r[6]} for r in cur.fetchall()]
    return {"total": total, "rows": rows}


def facets(brand, tab):
    """The values the filters offer, with counts: months (newest first), types, categories, interaction types."""
    out = {}
    with _tx() as cur:
        cur.execute("SELECT month, min(d), count(*) FROM pm_liine_calls WHERE brand=%s AND tab=%s AND month<>''"
                    " GROUP BY month ORDER BY min(d) DESC", (brand, tab))
        out["months"] = [{"value": r[0], "n": r[2]} for r in cur.fetchall()]
        for col, name in (("type", "types"), ("category", "categories"), ("itype", "itypes")):
            cur.execute("SELECT " + col + ", count(*) FROM pm_liine_calls WHERE brand=%s AND tab=%s GROUP BY 1 ORDER BY 2 DESC",
                        (brand, tab))
            out[name] = [{"value": r[0], "n": r[1]} for r in cur.fetchall()]
    return out


def row(brand, tab, key):
    with _tx() as cur:
        cur.execute("SELECT cells, transcript, ai_model, ai_at, ai_error, team_type, (transcript<>'' AND (ai_hash IS NULL OR"
                    " ai_hash<>in_hash)), tpos FROM pm_liine_calls WHERE brand=%s AND tab=%s AND row_key=%s", (brand, tab, key))
        r = cur.fetchone()
    if not r:
        return None
    return {"key": key, "cells": _full(r[0], r[1], r[7]), "aiModel": r[2], "aiAt": _iso(r[3]), "error": r[4], "teamType": r[5],
            "waiting": bool(r[6])}


def export_rows(brand, tab, f, sort="sheet", limit=200000):
    """Every row matching the filters, full (transcript included), in the brand's column order, in sheet order by default."""
    where, args = _where(brand, tab, f)
    with _tx() as cur:
        cur.execute("SELECT cells, transcript, tpos FROM pm_liine_calls WHERE " + where + " ORDER BY " + SORTS.get(sort, SORTS["sheet"]) +
                    " LIMIT %s", args + [int(limit)])
        return [_full(r[0], r[1], r[2]) for r in cur.fetchall()]


def agreement(brand):
    """How often the agent's Type matches what the team has in the sheet, over the calls the agent has read and the team typed:
    {n, same, byTeam: {team type: {agent type: n}}}."""
    with _tx() as cur:
        cur.execute("SELECT team_type, ai_type, count(*) FROM pm_liine_calls WHERE brand=%s AND tab='calls' AND transcript<>''"
                    " AND ai_hash=in_hash AND team_type<>'' GROUP BY 1, 2", (brand,))
        n = same = 0
        by = {}
        for team, ai, k in cur.fetchall():
            n += k
            if (team or "").lower() == (ai or "").lower():
                same += k
            by.setdefault(team, {})[ai] = k
    return {"n": n, "same": same, "byTeam": by}


def sample_for_eval(brand, n):
    """`n` random calls with a transcript and a Type in the sheet, for checking a model against the team."""
    with _tx() as cur:
        cur.execute("SELECT row_key, src, transcript, team_type FROM pm_liine_calls WHERE brand=%s AND tab='calls'"
                    " AND transcript<>'' AND team_type<>'' ORDER BY md5(row_key || 'eval') LIMIT %s", (brand, int(n)))
        return [{"row_key": r[0], "src": r[1], "transcript": r[2], "team_type": r[3]} for r in cur.fetchall()]

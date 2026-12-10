"""Master Agent chat: where conversations, turns and files are kept (Postgres, the same database as the rest of Paid Marketing).

  pm_master_convos    one conversation: who owns it, its title, and the code sandbox (container) it keeps between turns
  pm_master_turns     one question and its answer: the question, the files that came with it, the live steps while it runs,
                      the answer, the files it made, the sources it read, and the status (running, done, failed)
  pm_master_files     the bytes of every file: uploads ("in") and files the agent made ("out"), owned by one conversation

A turn outlasts a web request and the platform runs more than one worker, so the page polls the turn and whichever worker answers
reads it from here (the same shape as Vimi's jobs). Only the owner of a conversation (or an admin) can read it or its files.
"""
from __future__ import annotations

import json
import threading
import uuid

from . import paid_store
from .paid_store import StoreUnavailable  # noqa: F401  (callers catch it from here)

SCHEMA = """
CREATE TABLE IF NOT EXISTS pm_master_convos (
    id            TEXT PRIMARY KEY,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    title         TEXT NOT NULL DEFAULT '',
    container_id  TEXT,
    archived      BOOLEAN NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS pm_master_convos_by ON pm_master_convos (created_by, updated_at);
CREATE TABLE IF NOT EXISTS pm_master_turns (
    id            TEXT PRIMARY KEY,
    convo_id      TEXT NOT NULL,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ,
    status        TEXT NOT NULL,
    question      TEXT NOT NULL DEFAULT '',
    files_in      JSONB NOT NULL DEFAULT '[]'::jsonb,
    steps         JSONB NOT NULL DEFAULT '[]'::jsonb,
    answer        TEXT,
    files_out     JSONB NOT NULL DEFAULT '[]'::jsonb,
    sources       JSONB NOT NULL DEFAULT '[]'::jsonb,
    usage         JSONB NOT NULL DEFAULT '{}'::jsonb,
    error         TEXT
);
ALTER TABLE pm_master_turns ADD COLUMN IF NOT EXISTS draft TEXT;
ALTER TABLE pm_master_turns ADD COLUMN IF NOT EXISTS beat_at TIMESTAMPTZ;
ALTER TABLE pm_master_turns ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE pm_master_turns ADD COLUMN IF NOT EXISTS rating TEXT;
ALTER TABLE pm_master_turns ADD COLUMN IF NOT EXISTS rating_note TEXT;
ALTER TABLE pm_master_turns ADD COLUMN IF NOT EXISTS phase TEXT;
CREATE TABLE IF NOT EXISTS pm_master_notes (
    id            TEXT PRIMARY KEY,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    client        TEXT NOT NULL DEFAULT '',
    note          TEXT NOT NULL,
    archived      BOOLEAN NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS pm_master_turns_convo ON pm_master_turns (convo_id, created_at);
CREATE INDEX IF NOT EXISTS pm_master_turns_by ON pm_master_turns (created_by, created_at);
CREATE TABLE IF NOT EXISTS pm_master_files (
    id            TEXT PRIMARY KEY,
    convo_id      TEXT NOT NULL,
    created_by    TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    direction     TEXT NOT NULL,
    name          TEXT NOT NULL,
    mime          TEXT NOT NULL DEFAULT 'application/octet-stream',
    size          INTEGER NOT NULL DEFAULT 0,
    data          BYTEA,
    anthropic_id  TEXT
);
CREATE INDEX IF NOT EXISTS pm_master_files_convo ON pm_master_files (convo_id, created_at);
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


# ── conversations ──────────────────────────────────────────────────────────

def create_convo(by, title=""):
    cid = uuid.uuid4().hex
    with _tx() as cur:
        cur.execute("INSERT INTO pm_master_convos (id, created_by, title) VALUES (%s, %s, %s)", (cid, by, (title or "")[:140]))
    return cid


def _convo_row(r):
    return {"id": r[0], "createdBy": r[1], "createdAt": _iso(r[2]), "updatedAt": _iso(r[3]), "title": r[4], "containerId": r[5], "archived": r[6]}


def get_convo(cid):
    with _tx() as cur:
        cur.execute("SELECT id, created_by, created_at, updated_at, title, container_id, archived FROM pm_master_convos WHERE id = %s", (cid,))
        r = cur.fetchone()
    return _convo_row(r) if r else None


def list_convos(by, limit=60, stale_s=150):
    """A person's chats, newest first; `running` is true for a chat with a question still being answered (its worker has beaten within stale_s)."""
    with _tx() as cur:
        cur.execute("SELECT c.id, c.created_by, c.created_at, c.updated_at, c.title, c.container_id, c.archived, "
                    "EXISTS (SELECT 1 FROM pm_master_turns t WHERE t.convo_id = c.id AND t.status = 'running' "
                    "AND coalesce(t.beat_at, t.created_at) > now() - %s * interval '1 second') "
                    "FROM pm_master_convos c WHERE c.created_by = %s AND NOT c.archived ORDER BY c.updated_at DESC LIMIT %s", (stale_s, by, int(limit)))
        return [dict(_convo_row(r), running=bool(r[7])) for r in cur.fetchall()]


def rename_convo(cid, title):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_convos SET title = %s WHERE id = %s", ((title or "")[:140], cid))


def archive_convo(cid):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_convos SET archived = true WHERE id = %s", (cid,))


def set_container(cid, container_id):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_convos SET container_id = %s, updated_at = now() WHERE id = %s", (container_id, cid))


def touch_convo(cid):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_convos SET updated_at = now() WHERE id = %s", (cid,))


# ── turns ──────────────────────────────────────────────────────────────────

TURN_COLS = "id, convo_id, created_by, created_at, finished_at, status, question, files_in, steps, answer, files_out, sources, usage, error, draft, beat_at, rating, rating_note, phase"


def _turn_row(r):
    return {"id": r[0], "convoId": r[1], "createdBy": r[2], "createdAt": _iso(r[3]), "finishedAt": _iso(r[4]), "status": r[5], "question": r[6],
            "filesIn": r[7] or [], "steps": r[8] or [], "answer": r[9], "filesOut": r[10] or [], "sources": r[11] or [], "usage": r[12] or {}, "error": r[13],
            "draft": r[14] if len(r) > 14 else None, "beatAt": _iso(r[15]) if len(r) > 15 else None,
            "rating": r[16] if len(r) > 16 else None, "ratingNote": r[17] if len(r) > 17 else None, "phase": r[18] if len(r) > 18 else None}


def create_turn(cid, by, question, files_in):
    tid = uuid.uuid4().hex
    with _tx() as cur:
        cur.execute("INSERT INTO pm_master_turns (id, convo_id, created_by, status, question, files_in, beat_at) VALUES (%s, %s, %s, 'running', %s, %s, now())",
                    (tid, cid, by, (question or "")[:20000], json.dumps(files_in or [])))
        cur.execute("UPDATE pm_master_convos SET updated_at = now() WHERE id = %s", (cid,))
    return tid


def add_step(tid, step):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_turns SET steps = steps || %s::jsonb, beat_at = now() WHERE id = %s", (json.dumps([step], default=str), tid))


def set_draft(tid, text):
    """The answer as it is being written, for the page to show while the turn runs."""
    with _tx() as cur:
        cur.execute("UPDATE pm_master_turns SET draft = %s, beat_at = now() WHERE id = %s AND status = 'running'", ((text or "")[:60000], tid))


def set_phase(tid, phase):
    """What the running turn is doing with the answer on screen: 'checking' while its figures are checked against the data (None: working)."""
    with _tx() as cur:
        cur.execute("UPDATE pm_master_turns SET phase = %s, beat_at = now() WHERE id = %s AND status = 'running'", (phase, tid))


def beat(tid):
    """The worker is alive: said every few seconds while a turn runs, so a turn whose worker died (a deploy, a restart) is told apart from one still working."""
    with _tx() as cur:
        cur.execute("UPDATE pm_master_turns SET beat_at = now() WHERE id = %s AND status = 'running'", (tid,))


def claim_dead(tid, stale_s):
    """Take over one turn whose worker is gone (no beat for stale_s seconds), once: it goes back to the start with a fresh beat. Returns the turn, or None when
    it is not dead, was already taken (another worker was quicker) or has been taken before. Safe to call from every worker at once."""
    with _tx() as cur:
        cur.execute("UPDATE pm_master_turns SET beat_at = now(), attempts = attempts + 1, steps = '[]'::jsonb, draft = NULL, phase = NULL "
                    "WHERE id = %s AND status = 'running' AND attempts < 1 AND created_at > now() - interval '2 hours' AND coalesce(beat_at, created_at) < now() - %s * interval '1 second'", (tid, stale_s))
        got = cur.rowcount > 0
    return get_turn(tid) if got else None


def dead_turn_ids(stale_s, limit=20):
    with _tx() as cur:
        cur.execute("SELECT id FROM pm_master_turns WHERE status = 'running' AND attempts < 1 AND coalesce(beat_at, created_at) < now() - %s * interval '1 second' "
                    "AND created_at > now() - interval '2 hours' ORDER BY created_at LIMIT %s", (stale_s, int(limit)))
        return [r[0] for r in cur.fetchall()]


def set_rating(tid, rating, note=None):
    with _tx() as cur:
        if note is None:
            cur.execute("UPDATE pm_master_turns SET rating = %s WHERE id = %s", (rating, tid))
        else:
            cur.execute("UPDATE pm_master_turns SET rating = coalesce(%s, rating), rating_note = %s WHERE id = %s", (rating, (note or "")[:600], tid))


# ── what the team has told the agent to remember ───────────────────────────

MAX_NOTES = 80


def list_notes(limit=MAX_NOTES):
    with _tx() as cur:
        cur.execute("SELECT id, created_by, created_at, client, note FROM pm_master_notes WHERE NOT archived ORDER BY created_at DESC LIMIT %s", (int(limit),))
        return [{"id": r[0], "by": r[1], "at": _iso(r[2]), "client": r[3], "note": r[4]} for r in cur.fetchall()]


def add_note(by, note, client=""):
    nid = uuid.uuid4().hex[:8]
    with _tx() as cur:
        cur.execute("INSERT INTO pm_master_notes (id, created_by, client, note) VALUES (%s, %s, %s, %s)", (nid, by, (client or "")[:120], (note or "")[:600]))
    return nid


def archive_note(nid):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_notes SET archived = true WHERE id = %s AND NOT archived", (nid,))
        return cur.rowcount > 0


def recent_turns(limit=60):
    """The latest turns of everyone, for an admin looking for what is failing (question cut short, no answer text)."""
    with _tx() as cur:
        cur.execute("SELECT id, created_by, created_at, finished_at, status, left(question, 160), error, usage, rating, rating_note FROM pm_master_turns ORDER BY created_at DESC LIMIT %s", (int(limit),))
        return [{"id": r[0], "by": r[1], "at": _iso(r[2]), "finishedAt": _iso(r[3]), "status": r[4], "question": r[5], "error": r[6],
                 "seconds": round((r[3] - r[2]).total_seconds()) if r[3] and r[2] else None, "cost": (r[7] or {}).get("cost_usd"),
                 "flagged": ((r[7] or {}).get("verify") or {}).get("flagged"), "rating": r[8], "ratingNote": r[9]} for r in cur.fetchall()]


def usage_questions(limit=1000):
    """Everyone's questions, newest first, for the admin Agent Usage dashboard: who asked, when, how it ended and how it was
    rated. The question is cut at 500 characters and no answer, step or file is read."""
    with _tx() as cur:
        cur.execute("SELECT created_by, created_at, finished_at, status, left(question, 500), error, rating FROM pm_master_turns "
                    "ORDER BY created_at DESC LIMIT %s", (int(limit),))
        return [{"email": r[0], "at": r[1], "finishedAt": r[2], "status": r[3], "question": r[4], "error": r[5], "rating": r[6]}
                for r in cur.fetchall()]


def finish_turn(tid, *, answer=None, files_out=None, sources=None, usage=None, error=None):
    """Close a running turn. A turn the person stopped is already closed and is left as it is."""
    with _tx() as cur:
        cur.execute("UPDATE pm_master_turns SET status = %s, answer = %s, files_out = %s, sources = %s, usage = %s, error = %s, draft = NULL, phase = NULL, finished_at = now() "
                    "WHERE id = %s AND status = 'running'",
                    ("failed" if error else "done", answer, json.dumps(files_out or []), json.dumps(sources or [], default=str), json.dumps(usage or {}), error, tid))
        return cur.rowcount > 0


def cancel_turn(tid):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_turns SET status = 'failed', error = 'Stopped.', finished_at = now() WHERE id = %s AND status = 'running'", (tid,))
        return cur.rowcount > 0


def _cols(steps):
    """The turn columns; without `steps` the working steps (code and output of every sandbox run: hundreds of KB on a long turn, read only by admins) are not fetched."""
    return TURN_COLS if steps else TURN_COLS.replace(" steps,", " '[]'::jsonb,")


def get_turn(tid, steps=True):
    with _tx() as cur:
        cur.execute("SELECT %s FROM pm_master_turns WHERE id = %%s" % _cols(steps), (tid,))
        r = cur.fetchone()
    return _turn_row(r) if r else None


def list_turns(cid, limit=200, steps=True):
    with _tx() as cur:
        cur.execute("SELECT %s FROM pm_master_turns WHERE convo_id = %%s ORDER BY created_at ASC LIMIT %%s" % _cols(steps), (cid, int(limit)))
        return [_turn_row(r) for r in cur.fetchall()]


def turn_counts(by, stale_s):
    """(turns still running, turns started in the last 24 hours) for one person; a turn older than stale_s is not running: its worker is gone."""
    with _tx() as cur:
        cur.execute("SELECT count(*) FILTER (WHERE status = 'running' AND coalesce(beat_at, created_at) > now() - %s * interval '1 second'), "
                    "count(*) FILTER (WHERE created_at > now() - interval '1 day') FROM pm_master_turns WHERE created_by = %s", (stale_s, by))
        running, today = cur.fetchone()
    return int(running or 0), int(today or 0)


def running_counts(by, cid, stale_s):
    """(questions this person has running in all chats, of them how many in chat `cid`). A turn with no beat for stale_s seconds lost its worker and is not counted."""
    with _tx() as cur:
        cur.execute("SELECT count(*), count(*) FILTER (WHERE convo_id = %s) FROM pm_master_turns "
                    "WHERE created_by = %s AND status = 'running' AND coalesce(beat_at, created_at) > now() - %s * interval '1 second'", (cid, by, stale_s))
        total, here = cur.fetchone()
    return int(total or 0), int(here or 0)


# ── files ──────────────────────────────────────────────────────────────────

def save_file(cid, by, direction, name, mime, data, anthropic_id=None):
    fid = uuid.uuid4().hex
    with _tx() as cur:
        cur.execute("INSERT INTO pm_master_files (id, convo_id, created_by, direction, name, mime, size, data, anthropic_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (fid, cid, by, direction, name[:200], mime[:120], len(data or b""), paid_store_binary(data), anthropic_id))
    return fid


def paid_store_binary(data):
    import psycopg2
    return psycopg2.Binary(data or b"")


def set_anthropic_id(fid, anthropic_id):
    with _tx() as cur:
        cur.execute("UPDATE pm_master_files SET anthropic_id = %s WHERE id = %s", (anthropic_id, fid))


def get_file(fid, with_data=True):
    cols = "id, convo_id, created_by, created_at, direction, name, mime, size, anthropic_id" + (", data" if with_data else "")
    with _tx() as cur:
        cur.execute("SELECT %s FROM pm_master_files WHERE id = %%s" % cols, (fid,))
        r = cur.fetchone()
    if not r:
        return None
    out = {"id": r[0], "convoId": r[1], "createdBy": r[2], "createdAt": _iso(r[3]), "direction": r[4], "name": r[5], "mime": r[6], "size": r[7], "anthropicId": r[8]}
    if with_data:
        out["data"] = bytes(r[9]) if r[9] is not None else b""
    return out


def list_files(cid, direction=None):
    with _tx() as cur:
        if direction:
            cur.execute("SELECT id, name, mime, size, anthropic_id, direction FROM pm_master_files WHERE convo_id = %s AND direction = %s ORDER BY created_at", (cid, direction))
        else:
            cur.execute("SELECT id, name, mime, size, anthropic_id, direction FROM pm_master_files WHERE convo_id = %s ORDER BY created_at", (cid,))
        return [{"id": r[0], "name": r[1], "mime": r[2], "size": r[3], "anthropicId": r[4], "direction": r[5]} for r in cur.fetchall()]

"""Paid Marketing Agents: the daily to-do list written into a Slack canvas, refreshed every two hours on weekdays.

The canvas (#ppc-account-managers, "Account Managers Task List") is owned by this module: every run reads it, takes the ticks people made, and writes it again.

  * one block per day, the newest on top, a divider line between days; in a block a name per account manager and a check list (a ticked box is struck out by Slack and stays);
  * an item lives in ONE block, the last day it was listed: an open item moves up into today's block each morning, a done item stays where it was ticked, so nothing is shown twice;
  * the morning run (09:00 IST) asks what each manager has to do and carries every open item; the hourly runs (to 18:30 IST) ask only what is new in the last few hours and add it
    to today's block with the time it was added;
  * a tick is read from the canvas before it is rewritten (a rewrite that did not would untick it). When the canvas cannot be read the run stops and writes nothing.

State is the daily to-do's (tracker/paid_dailytodo.py): items {am, text, status, firstOn, ...} plus `lastOn` (the day last listed) and `addedAt` (set on an item the hourly run found).
No network here beyond `Canvas`: the agent's answers and the clock are passed in.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import os
import re

import requests

from . import paid_dailytodo as dtd

DEFAULT_CANVAS = "F0CT6B5FN64"
TITLE = "Account Managers Task List"
KEY_STATE = "dailytodo:canvas"
DAYS_SHOWN = 14                       # days of history kept in the canvas (an open item is always shown)
IST = dt.timedelta(hours=5, minutes=30)
HOURLY_FROM = (4, 30)                 # 10:00 IST
HOURLY_UNTIL = (13, 0)                # 18:30 IST
HOURLY_GAP_MIN = 115
DAILY_TRIES = 3                       # a morning run that keeps failing is tried this many times in a day, then left alone until the next weekday
DAILY_RETRY_GAP_MIN = 20              # and not again sooner than this after the last try (the timer looks every minute)
KEY_CHAT = "dailytodo:chat-day"       # the day the list was last posted in the channel instead of the canvas: once a day, never more
WINDOW_HOURLY = "the last three hours"
NOTE = "Kept up to date by the daily to-do agent: new tasks are added every two hours on weekdays. Tick a task when it is done: it is struck out and stays here for later days. Add your own ad hoc requests by typing them under your name (as a check item or plain text): the agent keeps them and lists them with the rest."


class CanvasError(RuntimeError):
    pass


class Canvas:
    """Reads and rewrites one Slack canvas with the platform's bot (SLACK_BOT_TOKEN: scopes canvases:read, canvases:write, files:read)."""

    def __init__(self, canvas_id=None, token=None):
        self.id = canvas_id or os.environ.get("TODO_CANVAS_ID", "").strip() or DEFAULT_CANVAS
        self.token = token or os.environ.get("SLACK_BOT_TOKEN", "")

    def _api(self, method, payload, form=False):
        """form=True sends form fields: Slack read methods such as files.info do not accept a JSON body."""
        if not self.token:
            raise CanvasError("SLACK_BOT_TOKEN is not set")
        head = {"Authorization": "Bearer " + self.token}
        if form:
            r = requests.post("https://slack.com/api/" + method, data=payload, headers=head, timeout=30)
        else:
            r = requests.post("https://slack.com/api/" + method, json=payload, headers=head, timeout=30)
        d = r.json()
        if not d.get("ok"):
            raise CanvasError("%s: %s" % (method, d.get("error") or r.status_code))
        return d

    def read(self):
        """The canvas as text (HTML or markdown, whatever Slack serves): see `parse_checks`."""
        info = self._api("files.info", {"file": self.id}, form=True).get("file") or {}
        url = info.get("url_private_download") or info.get("url_private")
        if not url:
            raise CanvasError("files.info gave no address for the canvas")
        r = requests.get(url, headers={"Authorization": "Bearer " + self.token}, timeout=30)
        if r.status_code != 200:
            raise CanvasError("reading the canvas: HTTP %d" % r.status_code)
        return r.text

    def write(self, markdown):
        self._api("canvases.edit", {"canvas_id": self.id, "changes": [{"operation": "replace", "document_content": {"type": "markdown", "markdown": markdown}}]})


# ── Reading ticks ───────────────────────────────────────────────────────────

_STAMP = re.compile(r"\s·\s(?:assigned|added|done)\b.*$", re.S)
_MD_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.+?)\s*$", re.M)
_LI = re.compile(r"<li\b([^>]*)>(.*?)</li>", re.S | re.I)


def _plain(raw):
    """An item's words as shown, without the date stamp, the tags or the escapes."""
    return " ".join(_STAMP.sub("", html.unescape(re.sub(r"<[^>]+>", " ", raw)).replace("\\", "")).split())


def _item_text(raw):
    return dtd.norm(_plain(raw))


def parse_checks(content):
    """{normalised item text: True when ticked} for every check box item in the canvas text. Understands markdown ("- [x] text") and the HTML Slack serves
    (a list item marked checked in its class, a data or aria attribute, or a checked input). {} when the text holds no check list."""
    out = {}
    text = str(content or "")
    for m in _MD_ITEM.finditer(text):
        out[_item_text(m.group(2))] = m.group(1).lower() == "x"
    for m in _LI.finditer(text):
        attrs, inner = m.group(1), m.group(2)
        box = re.search(r'type=["\']?checkbox', inner, re.I) or re.search(r"check", attrs, re.I)
        if not box:
            continue
        ticked = bool(re.search(r'(?<![a-z-])checked(?!=["\']?(?:false|0))|data-checked=["\']?true|aria-checked=["\']?true|class=["\'][^"\']*\bchecked\b', attrs + " " + inner, re.I)) and not re.search(r'(?:data|aria)-checked=["\']?false', attrs + inner, re.I)
        out[_item_text(inner)] = ticked
    out.pop("", None)
    return out


def apply_checks(items, checks, now):
    """Copies the ticks found in the canvas into `items`. Returns how many items changed."""
    by = {}
    for k, v in items.items():
        if _listed_on(v) and v.get("status") in ("open", "done"):
            by.setdefault(dtd.norm(v["text"]), []).append(k)
    changed = 0
    for text, ticked in checks.items():
        for k in by.get(text, []):
            want = "done" if ticked else "open"
            if items[k]["status"] != want:
                items[k].update(status=want, doneBy="canvas" if ticked else "", doneAt=now.isoformat() if ticked else "")
                changed += 1
    return changed


_BLOCK = re.compile(r"<li\b([^>]*)>(.*?)</li>|<(p|h[1-6]|b|strong)\b[^>]*>(.*?)</\3>", re.S | re.I)
MAX_MANUAL = 20                       # more new check items than this at once means the canvas was misread, not typed in


def _who(text, names, people):
    """The manager a heading line names (a Slack mention counts), or None."""
    t = str(text or "")
    m = re.search(r"!\[\]\(@([A-Z0-9]+)\)", t)
    if m and people:
        for am, sid in people.items():
            if sid == m.group(1) and am in names:
                return am
    c = dtd.norm(html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"!\[\]\(@[A-Z0-9]+\)", " ", t))))
    if not c or len(c) > 40:
        return None
    return next((am for am in names if dtd.norm(am) == c or dtd.norm(am).startswith(c + " ")), None)


_NOISE = re.compile(r"^(?:#|---|_|kept up to date by the daily|\d+ items?\b)", re.I)


def _loose(raw, names, people):
    """The words of a plain line typed under a manager (not a heading, the note, a day line or a check item), else ''."""
    line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", str(raw or "").strip())
    if re.match(r"^[*_]+[^*_]", line) and re.search(r"[^*_][*_]+$", line):         # an italic or bold line: the note, a day's count, a heading
        line = line.strip("*_ ")
    if not line or _NOISE.match(line) or _who(line, names, people):
        return ""
    t = _plain(line)
    if len(t) < 3 or len(t) > 400 or dtd.norm(t) == dtd.norm(TITLE) or re.match(r"^\d+ items?\b", t, re.I) or re.match(r"^(?:mon|tue|wed|thu|fri|sat|sun) \d", t, re.I):
        return ""
    return t


def parse_manual(content, known, names, people=None):
    """[(manager, text, ticked)] for the check items in the canvas that the agent did not write: typed in by a person. `known` is every normalised item text
    the agent has stored (any status); `names` the managers. The manager is the heading above the item; an item under no known manager is skipped."""
    text = str(content or "")
    seq = []                                                                        # ("h", line) or ("i", text, ticked) in document order
    if _LI.search(text) or re.search(r"<(?:p|h[1-6])\b", text, re.I):
        for m in _BLOCK.finditer(text):
            if m.group(2) is not None:
                attrs, inner = m.group(1), m.group(2)
                one = parse_checks("<li%s>%s</li>" % (attrs, inner))
                for k, v in one.items():
                    seq.append(("i", _plain(inner), v))
                if not one and not re.search(r"</?(?:i|em)\b", inner, re.I):
                    seq.append(("l", inner))
            elif m.group(3).lower() == "p" and not re.search(r"</?(?:i|em)\b", m.group(4), re.I):
                seq.append(("hp", m.group(4)))
            else:
                seq.append(("h", m.group(4)))
    else:
        for line in text.split("\n"):
            mm = _MD_ITEM.match(line)
            if mm:
                seq.append(("i", _plain(mm.group(2)), mm.group(1).lower() == "x"))
            elif line.strip():
                seq.append(("hp", line))
    out, am = [], None
    for e in seq:
        if e[0] in ("h", "hp", "l"):
            who = _who(e[1], names, people)
            if who:
                am = who
            elif e[0] != "h" and am:                                                # plain text typed under a manager is an ad hoc request
                t = _loose(e[1], names, people)
                if t and dtd.norm(t) not in known:
                    out.append((am, t, False))
        elif e[1] and dtd.norm(e[1]) not in known and am:
            out.append((am, e[1], e[2]))
    return out


# ── Writing ─────────────────────────────────────────────────────────────────

def _esc(t):
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", str(t or ""))


def _clock(iso):
    """The time of day in IST ("2:05 pm") of a UTC time."""
    try:
        t = dt.datetime.fromisoformat(iso) + IST
    except ValueError:
        return ""
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "am" if t.hour < 12 else "pm")


def _listed_on(v):
    return v.get("lastOn") or (v.get("doneAt") or "")[:10] or v.get("firstOn") or ""


def _line(v, today):
    box = "[x]" if v["status"] == "done" else "[ ]"
    if v["status"] == "done":
        stamp = " · done %s" % _day(v.get("doneAt", "")[:10]) if v.get("doneAt") else ""
    elif v.get("addedAt") and v.get("firstOn") == today:
        stamp = " · added %s" % _clock(v["addedAt"])
    else:
        stamp = " · " + dtd._assigned(v.get("firstOn", ""), today) if v.get("firstOn") else ""
    return "- %s %s%s" % (box, _esc(v["text"]), stamp)


def _day(iso):
    try:
        d = dt.date.fromisoformat(iso)
    except ValueError:
        return ""
    return "%d %s" % (d.day, d.strftime("%b"))


def _heading(am, people):
    """The manager's name as a Slack mention (a canvas shows it as @name and notifies them) when their Slack id is known, else in bold."""
    people = people or {}
    sid = people.get(am) or next((v for k, v in people.items() if k.lower() == am.lower()), "")
    return "![](@%s)" % sid if sid and re.match(r"^[UW][A-Z0-9]{6,20}$", sid) else "**%s**" % _esc(am)


def render(items, now, people=None):
    """The canvas as markdown: the title, a note, then one block per day, newest first, with a divider line above each."""
    today = now.date().isoformat()
    try:
        cutoff = (now.date() - dt.timedelta(days=DAYS_SHOWN)).isoformat()
    except OverflowError:
        cutoff = ""
    days = {}
    for k, v in items.items():
        if v.get("status") not in ("open", "done"):
            continue
        day = _listed_on(v)
        if not day or (v["status"] == "done" and day < cutoff):
            continue
        days.setdefault(day, {}).setdefault(v["am"], []).append(v)
    out = ["# " + TITLE, "", "_" + NOTE + "_"]
    for day in sorted(days, reverse=True):
        try:
            label = dt.date.fromisoformat(day).strftime("%a %d %b %Y")
        except ValueError:
            label = day
        mine = days[day]
        n = sum(len(x) for x in mine.values())
        done = sum(1 for x in mine.values() for v in x if v["status"] == "done")
        bits = ["%d item%s" % (n, "" if n == 1 else "s"), "%d done" % done]
        if day == today:
            bits.append("updated %s IST" % _clock(now.isoformat()))
        out += ["", "---", "", "## " + label, "", "_" + " · ".join(bits) + "_"]
        for am in sorted(mine, key=str.lower):
            rows = sorted(mine[am], key=lambda v: (dtd.is_review(v["text"]), v.get("firstOn", ""), v["text"]))
            out += ["", _heading(am, people), ""] + [_line(v, today) for v in rows]
    return "\n".join(out) + "\n"


# ── The runs ────────────────────────────────────────────────────────────────

def next_run(store, now):
    """"daily" when the morning run is due, "hourly" when an hourly refresh is, else None. Weekdays only. A record without a kind is a morning run."""
    if now.weekday() > 4:
        return None
    today = now.date().isoformat()
    runs = [r for r in (store.state_get(dtd.KEY_RUNS) or []) if str(r.get("at") or "")[:10] == today]
    if not any(r.get("kind", "daily") == "daily" and not r.get("errors") for r in runs) and (now.hour, now.minute) >= dtd.SEND_FROM and now.hour < dtd.SEND_UNTIL_HOUR:
        failed = [r for r in runs if r.get("kind", "daily") == "daily"]
        if len(failed) >= DAILY_TRIES:
            return None
        try:
            if failed and (now - dt.datetime.fromisoformat(max(r["at"] for r in failed))).total_seconds() < DAILY_RETRY_GAP_MIN * 60:
                return None
        except ValueError:
            pass
        return "daily"
    if not (HOURLY_FROM <= (now.hour, now.minute) < HOURLY_UNTIL):
        return None
    if not any(r.get("kind", "daily") == "daily" and not r.get("errors") for r in runs):
        return None
    last = max((r["at"] for r in runs), default="")
    try:
        if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < HOURLY_GAP_MIN * 60:
            return None
    except ValueError:
        pass
    return "hourly"


def plan_new(items, am, fresh, today):
    """Only the new items of an hourly run: the ids added (the same task in other words, or one done or listed already, is not new)."""
    before = set(items)
    dtd.plan(items, am, fresh, today)
    return [k for k in items if k not in before and items[k]["am"] == am]


def run(store, canvas, *, groups, ask, now=None, skip=None, owner=None, kind="daily", people=None):
    """One run. `ask(am, accounts, done_texts, listed_texts, kind)` returns the agent's answer text. Returns the run record {at, kind, managers, items, posted, errors}."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date().isoformat()
    skip = skip or (lambda text: False)
    owner = owner or (lambda text, am=None: None)
    record = {"at": now.isoformat(), "kind": kind, "managers": len(groups), "items": 0, "posted": False, "errors": []}
    items = dtd._items(store)
    try:
        text = canvas.read()
    except Exception as e:                                                          # noqa: BLE001
        record["errors"].append("Canvas read: %s" % str(e)[:200])
        if kind != "daily":                                                         # an hourly rewrite could undo ticks made since the morning: write nothing
            return _finish(store, record)
        text = ""                                                                   # the morning list still goes into the canvas (ticks cannot be read, so the stored state is used)
    checks = parse_checks(text)
    known = {dtd.norm(v["text"]) for v in items.values()}
    names = list(dict.fromkeys(list(groups) + [v["am"] for v in items.values()]))
    typed = [t for t in parse_manual(text, known, names, people)
             if not any(v["am"] == t[0] and dtd.same_task(v["text"], t[1]) for v in items.values())]
    if len(typed) > MAX_MANUAL:
        record["errors"].append("Canvas read: %d unknown items found, so none were kept as typed in by a person." % len(typed))
        typed = []
    for am, t, ticked in typed:                                                     # a task a person typed into the canvas stays, under the same manager
        items[dtd.item_id(am, t)] = {"am": am, "text": t, "status": "done" if ticked else "open", "firstOn": today, "lastOn": today, "manual": True,
                                     "doneBy": "canvas" if ticked else "", "doneAt": now.isoformat() if ticked else ""}
    shown = [v for v in items.values() if v.get("lastOn") and v.get("status") in ("open", "done")]   # only what an earlier canvas run wrote
    if shown and not checks and len(text) > 200:
        record["errors"].append("Canvas read: the check list could not be found in what Slack returned, so nothing was written.")
        return _finish(store, record)
    apply_checks(items, checks, now)
    for v in items.values():
        if v["status"] == "open" and not v.get("manual") and skip(v["text"]):
            v["status"] = "removed"
    for k, v in list(items.items()):                                                # an open item moves to the manager its account belongs to
        who = owner(v["text"], v["am"]) if v["status"] == "open" and not v.get("manual") else None
        if who and who != v["am"]:
            del items[k]
            items.setdefault(dtd.item_id(who, v["text"]), dict(v, am=who))
    listed = {am: [v["text"] for v in items.values() if v["am"] == am and v["status"] == "open"] for am in groups}

    def one(am):
        try:
            done = dtd.done_texts(items, am)
            return am, [t for t in dtd.parse_items(ask(am, groups[am], done, listed.get(am, []), kind)) if not skip(t)], None
        except Exception as e:                                                      # noqa: BLE001 (one manager's failure never stops the rest)
            return am, [], "%s: %s" % (am, str(e)[:160])
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=dtd.WORKERS) as ex:
        answers = list(ex.map(one, list(groups)))
    fresh_by = {am: [] for am in groups}
    for am, fresh, err in answers:
        if err:
            record["errors"].append(err)
        for t in fresh:
            fresh_by.setdefault(owner(t, am) or am, []).append(t)
    if kind == "daily":
        for v in items.values():
            if v["status"] == "open":
                fresh_by.setdefault(v["am"], [])
    new = 0
    for am, fresh in fresh_by.items():
        if kind == "daily":
            before = set(items)
            ids = dtd.plan(items, am, fresh, today)
            new += len(set(ids) - before)
        else:
            ids = plan_new(items, am, fresh, today)
            new += len(ids)
            for k in ids:
                items[k]["addedAt"] = now.isoformat()
        for k in ids:
            items[k]["lastOn"] = today
    record["items"] = new
    md = render(items, now, people)
    digest = hashlib.sha1(re.sub(r"updated [^_]*", "", md).encode("utf-8")).hexdigest()
    prev = store.state_get(KEY_STATE) or {}
    if digest != prev.get("digest") or kind == "daily":
        try:
            canvas.write(md)
        except Exception as e:                                                      # noqa: BLE001 (nothing is remembered, so the next run lists them again)
            record["errors"].append("Canvas write: %s" % str(e)[:200])
            return _finish(store, record)
        record["posted"] = True
        store.state_set(KEY_STATE, {"digest": digest, "at": now.isoformat()})
    store.state_set(dtd.KEY_ITEMS, items)
    return _finish(store, record)


def _finish(store, record):
    runs = [record] + list(store.state_get(dtd.KEY_RUNS) or [])
    store.state_set(dtd.KEY_RUNS, runs[:60])
    return record


def chat_fallback_due(store, now):
    """The channel gets the list in place of the canvas at most once a day, however often the canvas run is retried."""
    return store.state_get(KEY_CHAT) != now.date().isoformat()


def chat_fallback_done(store, now):
    store.state_set(KEY_CHAT, now.date().isoformat())

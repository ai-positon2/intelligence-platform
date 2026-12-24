"""Paid Marketing Agents: Goals vs Actual, each account's monthly goals against where the month stands.

The goals are the team's own Google Doc ("Master Doc for all accounts", DOC_ID below, or GOALS_DOC_ID), one tab per client, read through the Docs API by the platform's service account.
The plain-text export of a doc drops the tabs' names, so it cannot be used. Read only: nothing is ever written to the doc.

What a tab may say (any mix; TEMPLATE below is what the page and the Slack reminder show):

  Month: January 2027                      the month the goals under it are for (a tab can keep older months)
  CPL: $45, Leads: 120, Budget: $10,000    goals of the whole client
  Nashville - CPL: $60                     goals of one account
  a table with an Account column and CPL / Leads / Budget / ROAS columns (Channel and Month columns are optional), or a Metric | Goal table

  blocks_of, parse     the doc's tabs as text and tables, then as goals {tab, account, channel, month, metrics}
  pick                 the goals a month uses: that month's, else undated ones, else the newest earlier month's (said so)
  pacing_goals         the Pacing Desk's target CPA and allocation, used for whatever the doc does not say
  resolve              which ad accounts a goal is about
  report, for_account  goal against actual, month to date up to yesterday
  review, due, remind  on the 1st: which clients' goals are not updated for the month, and the Slack reminder

Actuals are Google Ads' Conversions column and Meta's results, the numbers every other agent shows; they are not CRM leads.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import paid_pacing_budgets as pb

log = logging.getLogger(__name__)

DOC_ID = "1XmwQyuPypYtazn1zRziLrvN_C4D5s_dR6daTJpDWnAI"
CHANNEL = "C05SWCJHMDF"                    # #ppc-account-managers
PAGE = "/p2/paid-marketing/goals"
KEY_DOC, KEY_CHECK, LOCK = "goals:doc", "goals:check", "lock:goals"
DOC_TTL_S = 300
ACTUAL_TTL_S = 3600
NEAR = 0.10                                # within this share of a goal is "close", past it is "off"
WORKERS = 4
GENERAL = "general"
METRICS = ("cpl", "leads", "spend", "roas")
LABEL = {"cpl": "CPL", "leads": "Leads", "spend": "Budget", "roas": "ROAS"}
ALIASES = {"oia": ("outpatient imaging affiliates", "oiarad")}
IST = dt.timedelta(hours=5, minutes=30)
TEMPLATE = "Month: January 2027\nCPL: $45, Leads: 120, Budget: $10,000\nNashville - CPL: $60, Leads: 40"


class GoalsError(RuntimeError):
    """The doc cannot be read; the message says what to do."""


def doc_id():
    return os.environ.get("GOALS_DOC_ID", "").strip() or DOC_ID


def doc_url():
    return "https://docs.google.com/document/d/%s/edit" % doc_id()


# ── Reading the doc ─────────────────────────────────────────────────────────

def fetch_doc():
    """The doc's JSON with every tab, or GoalsError in plain words."""
    raw = os.environ.get("GOOGLE_SA_JSON", "")
    if not raw:
        raise GoalsError("GOOGLE_SA_JSON is not set on this server, so the goals doc cannot be read.")
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    info = json.loads(raw)
    creds = service_account.Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/documents.readonly"])
    r = AuthorizedSession(creds).get("https://docs.googleapis.com/v1/documents/" + doc_id(), timeout=20,
                                     params={"includeTabsContent": "true", "suggestionsViewMode": "PREVIEW_WITHOUT_SUGGESTIONS"})
    if r.status_code == 200:
        return r.json()
    try:
        why = r.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        why = "HTTP %s" % r.status_code
    if r.status_code == 403 and re.search(r"has not been used|is disabled", why):
        raise GoalsError("The Google Docs API is switched off in the platform's Google Cloud project (%s). Enable it there once and the goals will be read." % (info.get("project_id") or "unknown"))
    if r.status_code in (403, 404):
        raise GoalsError("The goals doc is not shared with the platform. Share it with %s (Viewer)." % (info.get("client_email") or "its service account"))
    raise GoalsError("Google did not return the goals doc: %s" % re.sub(r"\s+", " ", why)[:200])


def _para(p):
    out = []
    for e in p.get("elements") or []:
        out.append((e.get("textRun") or {}).get("content") or ((e.get("richLink") or {}).get("richLinkProperties") or {}).get("title")
                   or ((e.get("dateElement") or {}).get("dateElementProperties") or {}).get("displayText") or "")
    return re.sub(r"[ \t\xa0]+", " ", "".join(out)).strip()


def _blocks(content):
    out = []
    for c in content or []:
        if "paragraph" in c:
            style = ((c["paragraph"].get("paragraphStyle") or {}).get("namedStyleType") or "")
            for line in _para(c["paragraph"]).split("\x0b"):              # a soft line break is a line
                if line.strip():
                    out.append({"kind": "title" if style == "TITLE" else "head" if style.startswith("HEADING") or style == "SUBTITLE" else "text", "text": line.strip()})
        elif "table" in c:
            out.append({"kind": "table", "rows": [[" ".join(b["text"] for b in _blocks(cell.get("content")) if "text" in b) for cell in r.get("tableCells") or []]
                                                  for r in c["table"].get("tableRows") or []]})
    return out


def blocks_of(doc):
    """[{"tab", "blocks"}] for every tab and sub-tab, in order. An older single-tab answer (no tabs) is one tab named after the doc."""
    out = []

    def walk(tabs):
        for t in tabs or []:
            out.append({"tab": ((t.get("tabProperties") or {}).get("title") or "Untitled").strip(),
                        "blocks": _blocks(((t.get("documentTab") or {}).get("body") or {}).get("content"))})
            walk(t.get("childTabs"))
    walk(doc.get("tabs"))
    if not out and doc.get("body"):
        out.append({"tab": doc.get("title") or "Untitled", "blocks": _blocks(doc["body"].get("content"))})
    return out


# ── Parsing ─────────────────────────────────────────────────────────────────

_MON = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH_WORD = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_MONTH_YEAR = re.compile(r"\b" + _MONTH_WORD + r"\.?(?:\s+\d{1,2},)?[\s,'\-]+(20\d\d)\b", re.I)
_MONTH_NUM = re.compile(r"\b(20\d\d)-(0[1-9]|1[0-2])\b(?!-?\d{3})")
_MONTH_ALONE = re.compile(r"^(?:month\s*[:\-]?\s*)?" + _MONTH_WORD + r"\.?(?:\s+goals?)?\s*:?$", re.I)
_NUM = r"[$€£₹]?\s*(\d[\d,]*(?:\.\d+)?)\s*([kK]\b)?"
_METRIC = re.compile(r"\b(?P<m>cost\s+per\s+(?:lead|conversion|acquisition|booking)|cp[la]\s*/\s*cp[la]|cp[la]|roas|leads?|conversions?|budget|spend)\b"
                     r"(?:\s+(?:goals?|targets?))?\s*(?:[:=\-–—]|(?:should|must|needs?\s+to|has\s+to|to)\s+(?:be|stay)|is|of|at|under|below|less\s+than|up\s+to|at\s+least|max(?:imum)?|min(?:imum)?|<=?|>=?|≤|≥|\s)*\s*"
                     + _NUM + r"(?:\s*(?:-|–|to)\s*" + _NUM + r")?(?!\s*%|[\d.,]*\d)", re.I)
_CHANNEL = re.compile(r"\b(google(?:\s+ads)?|adwords|meta(?:\s+ads)?|facebook(?:\s+ads)?|fb|instagram)\b", re.I)
_FILLER = re.compile(r"\b((?:each|every|all)\s+(?:the\s+)?accounts?|month(?:ly)?|goals?|targets?|kpis?|our|the|for|total|overall)\b", re.I)
_EACH = re.compile(r"\b(?:each|every|per)\s+(?:the\s+)?account\b", re.I)
_SECTION = re.compile(r"\b(performance|monitor\w*|report\w*|requirements?|notifications?|thresholds?|tracking|set\s?up|guidelines?|creatives?|copy|notes?|overview|summary|budgets?|alerts?|objectives?)\b", re.I)
_SENTENCE = re.compile(r":|\b(maintain|keep|should|must|achieve|reach|combined|also|report|notify|ensure|across)\b", re.I)
_PAST = re.compile(r"\b(actual|current|last|previous|prior|achieved|so far|mtd)\b", re.I)


def month_in(text, today):
    """'YYYY-MM' named in `text`, or None. A month with no year counts only when it is all the line says, and means the nearest one."""
    m = _MONTH_YEAR.search(text)
    if m:
        return "%s-%02d" % (m.group(2), _MON.index(m.group(1)[:3].lower()) + 1)
    m = _MONTH_NUM.search(text)
    if m:
        return "%s-%s" % m.groups()
    m = _MONTH_ALONE.match(text.strip())
    if m:
        n = _MON.index(m.group(1)[:3].lower()) + 1
        y = min((today.year - 1, today.year, today.year + 1), key=lambda y: abs((y - today.year) * 12 + n - today.month))
        return "%04d-%02d" % (y, n)
    return None


def month_label(month):
    return dt.date(int(month[:4]), int(month[5:7]), 1).strftime("%B %Y")


def metric_of(text):
    """The metric a heading or a first cell names, or None ("Actual CPL" is not a goal)."""
    t = str(text or "").lower()
    if _PAST.search(t):
        return None
    if re.search(r"\bcp[la]\b|cost\s*(?:per|/)", t):
        return "cpl"
    if "roas" in t or "return on ad" in t:
        return "roas"
    if re.search(r"\b(leads?|conversions?|conv)\b", t):
        return "leads"
    if re.search(r"\b(budget|spend)\b", t):
        return "spend"
    return None


def _figure(num, k):
    v = float(num.replace(",", "")) * (1000 if k else 1)
    return v if 0 < v < 1e9 else None


def number(cell, metric):
    """The goal in a table cell ("$45", "1.2k", "$40-45"), or None. Of a range, the most a CPL or budget may be and the least leads or ROAS may be."""
    if "%" in str(cell):
        return None
    got = [v for v in (_figure(a, k) for a, k in re.findall(_NUM, str(cell or ""))) if v]
    if not got or len(got) > 2:
        return None
    return max(got) if metric in ("cpl", "spend") else min(got)


def channel_in(text):
    m = _CHANNEL.search(text or "")
    if not m or len({pb.channel_of(x.group(1)) for x in _CHANNEL.finditer(text)}) > 1:              # both named: no channel
        return ""
    return pb.channel_of(m.group(1)) or ""


def _name(text):
    """The account a line's opening words name, without the channel, the month and the filler."""
    t = _MONTH_YEAR.sub(" ", _CHANNEL.sub(" ", text or ""))
    t = _FILLER.sub(" ", re.sub(r"^\s*account(?:\s+name)?\s*[:\-]", " ", t, flags=re.I))
    t = re.sub(r"\s+", " ", t).strip(" \t:-–—|,;•*()/.")
    return "" if _MONTH_ALONE.match(t) else t


def _who(text, tab):
    """The account the words before a goal name; "" when they name the client itself or are part of a sentence."""
    who = _name(text)
    return "" if match_name(who, tab) or _SENTENCE.search(who) or metric_of(who) else who


def _table(rows, ctx, add, today):
    """Reads one table; True when it held at least one goal."""
    rows = [[re.sub(r"\s+", " ", c or "").strip() for c in r] for r in rows if any((c or "").strip() for c in r)]
    if len(rows) < 2:
        return False
    head, found = rows[0], 0
    cols = {i: metric_of(h) for i, h in enumerate(head)}
    names = [i for i, h in enumerate(head) if re.search(r"\b(account|location|practice|market|cent(?:er|re)|client)s?\b", h, re.I) and not cols[i]]
    chan = next((i for i, h in enumerate(head) if re.search(r"\b(channel|platform)\b", h, re.I)), None)
    mon = next((i for i, h in enumerate(head) if re.fullmatch(r"(month|date)", h, re.I)), None)
    if any(cols.values()):
        first = names[-1] if names else (0 if not cols[0] and 0 not in (chan, mon) else None)          # "Client | Account": the account column names it
        for r in rows[1:]:
            cell = lambda i: r[i] if i is not None and i < len(r) else ""  # noqa: E731,B023
            got = {m: number(cell(i), m) for i, m in cols.items() if m}
            got = {m: v for m, v in got.items() if v}
            if got:
                label = cell(first)
                who = "" if re.fullmatch(r"(all|total|overall|all accounts)", label, re.I) else _name(label)
                add(who or ctx["account"], channel_in(cell(chan)) or channel_in(label) or ctx["channel"], month_in(cell(mon), today) or pb.cell_month(cell(mon)) or ctx["month"], got)
                found += 1
        return bool(found)
    goal = [i for i, h in enumerate(head) if i and (month_in(h, today) or re.search(r"\b(goal|target)s?\b", h, re.I)) and not _PAST.search(h)]
    body = rows[1:]
    if not goal and len(head) == 2 and metric_of(head[0]):                                             # Metric | value with no header row
        goal, body = [1], rows
    for r in body:
        m = metric_of(r[0])
        for i in goal if m else []:
            v = number(r[i], m) if i < len(r) else None
            if v:
                add(ctx["account"], channel_in(r[0]) or ctx["channel"], (month_in(head[i], today) if body is not rows else None) or ctx["month"], {m: v})
                found += 1
    return bool(found)


def parse(tabs, today):
    """{"goals": [{tab, account, each, channel, month, metrics}], "notes": [{tab, text}], "months": {tab: [months it names]}, "tabs": [names]}. `each` is a goal every account of the
    client has on its own. `notes` are the lines and table rows with no goal in them: the page shows them beside the goals."""
    goals, notes, months = {}, [], {}
    for t in tabs:
        ctx = {"account": "", "channel": "", "month": None}

        def add(account, channel, month, metrics, each=False, tab=t["tab"]):
            if month:
                months.setdefault(tab, set()).add(month)
            g = goals.setdefault((tab, account.lower(), each, channel, month), {"tab": tab, "account": account, "each": each, "channel": channel, "month": month, "metrics": {}})
            g["metrics"].update(metrics)
        for b in t["blocks"]:
            if b["kind"] == "table":
                if not _table(b["rows"], ctx, add, today):
                    notes += [{"tab": t["tab"], "text": ": ".join(c for c in r if c)[:300]} for r in b["rows"][1:] if any(r)]
                continue
            line = b["text"]
            if b["kind"] == "title":                                                                 # the tab's own title: the client again
                ctx.update(account="", channel="")
                continue
            hits = [] if _PAST.search(line) else list(_METRIC.finditer(line))
            month = (month_in(line, today) if hits or b["kind"] == "head" or len(line) <= 40 else None) or (month_in(line[:hits[0].start()].strip(" :-–—,"), today) if hits else None)
            if month:
                ctx["month"] = month
                months.setdefault(t["tab"], set()).add(month)
            if hits:
                got = {}
                for h in hits:
                    m = metric_of(h.group("m"))
                    vals = [v for v in (_figure(h.group(i), h.group(i + 1)) for i in (2, 4) if h.group(i)) if v]
                    if m and vals:
                        got[m] = max(vals) if m in ("cpl", "spend") else min(vals)
                lead = line[:hits[0].start()]
                who, each = _who(lead, t["tab"]), bool(_EACH.search(line))
                if len(who) > 60:                                                                   # a sentence, not an account's name
                    notes.append({"tab": t["tab"], "text": line[:300]})
                elif got:
                    add(who or ("" if each else ctx["account"]), channel_in(lead) or ctx["channel"], ctx["month"], got, each and not who)
                continue
            named = re.match(r"^\s*account(?:\s+name)?\s*[:\-]\s*(.+)$", line, re.I)
            if b["kind"] == "head" or named:                                                         # a heading (or "Account: X") names what follows it
                who = _name(named.group(1) if named else line)
                if channel_in(line) and not who:
                    ctx["channel"] = channel_in(line)
                elif who and not month:
                    ctx.update(account="" if match_name(who, t["tab"]) or (not named and _SECTION.search(who)) else who, channel=channel_in(line))
                elif month and who:
                    ctx.update(account="" if match_name(who, t["tab"]) or (not named and _SECTION.search(who)) else who)
                continue
            if not month:
                notes.append({"tab": t["tab"], "text": line[:300]})
    return {"goals": list(goals.values()), "notes": notes, "months": {k: sorted(v) for k, v in months.items()}, "tabs": [t["tab"] for t in tabs]}


def load(store, *, today=None, force=False, fetch=None):
    """The parsed doc with {"readAt", "stale"}. A read is kept for five minutes; when the doc cannot be read the last good one is used and `stale` says why."""
    today = today or dt.date.today()
    saved = store.state_get(KEY_DOC) or {}
    now = time.time()
    if not (saved.get("tabs") is not None and not force and now - (saved.get("at") or 0) < DOC_TTL_S):
        try:
            tabs = blocks_of((fetch or fetch_doc)())
            saved = {"tabs": tabs, "at": now}
            store.state_set(KEY_DOC, saved)
        except Exception as e:                                                                       # noqa: BLE001 (the last good read stands in)
            why = str(e) if isinstance(e, GoalsError) else "The goals doc could not be read (%s)." % type(e).__name__
            log.warning("goals doc: %s", e)
            if saved.get("tabs") is None:
                return {"goals": [], "notes": [], "months": {}, "tabs": [], "readAt": None, "problem": why}
            return dict(parse(saved["tabs"], today), readAt=_iso(saved["at"]), problem=why + " The last copy read is used.")
    return dict(parse(saved["tabs"], today), readAt=_iso(saved["at"]), problem="")


def _iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat()


def pick(goals, month):
    """The goals `month` uses, one per tab, account and channel, each with "basis": "month", "undated", or "carried" (from an earlier month)."""
    by = {}
    for g in goals:
        by.setdefault((g["tab"], g["account"].lower(), bool(g.get("each")), g["channel"]), []).append(g)
    out = []
    for rows in by.values():
        now = next((g for g in rows if g["month"] == month), None)
        undated = next((g for g in rows if g["month"] is None), None)
        old = sorted((g for g in rows if g["month"] and g["month"] < month), key=lambda g: g["month"])
        g = now or undated or (old[-1] if old else None)
        if g:
            out.append(dict(g, basis="month" if g is now else "undated" if g is undated else "carried", source="doc"))
    return out


def pacing_goals(rows, month):
    """The Pacing Desk's allocations as goals (its month's budget and target CPA). The Budget Tracker's one target column also holds ROAS and CPM figures: a target under 10 is
    not taken for a CPL."""
    out = []
    for r in rows or []:
        m = {}
        if r.get("targetCpa") and r["targetCpa"] >= 10:
            m["cpl"] = float(r["targetCpa"])
        if r.get("allocated"):
            m["spend"] = float(r["allocated"])
        if m and str(r.get("status") or "").lower() != "paused":
            out.append({"tab": r["client"], "account": r["account"], "channel": r.get("channel") or "Google", "month": month, "metrics": m, "basis": "month", "source": "pacing"})
    return out


# ── Which accounts a goal is about ──────────────────────────────────────────

def tokens(name):
    return re.findall(r"[a-z0-9]+", str(name or "").lower().replace("&", " and "))


def match_name(needle, hay):
    """Whether the words of `needle` stand together in `hay` ("OIA" is not in "Sequoia")."""
    n, h = tokens(needle), tokens(hay)
    return bool(n) and any(h[i:i + len(n)] == n for i in range(len(h) - len(n) + 1))


def _client_ids(tab, accounts, groups, allocations):
    names = (tab,) + tuple(ALIASES.get(" ".join(tokens(tab)), ()))
    hit = lambda text: any(match_name(n, text) for n in names)  # noqa: E731
    ids = {a["id"] for a in accounts if hit(a["name"]) or hit(a.get("group") or "")}
    for g in groups or []:
        if hit(g["name"]):
            ids |= set(g.get("accountIds") or [])
    mine = {" ".join(tokens(r["account"])) for r in allocations or [] if hit(r["client"])}
    return ids | {a["id"] for a in accounts if " ".join(tokens(a["name"])) in mine}


def resolve(goal, accounts, groups=(), allocations=()):
    """The ids of the ad accounts `goal` is about: the client's accounts (by name, MCC or allocation), narrowed to the account it names and its channel. [] when none is found."""
    want = {"Google": "google", "Meta": "meta"}.get(goal["channel"])
    pool = [a for a in accounts if not want or a["platform"] == want]
    client = _client_ids(goal["tab"], accounts, groups, allocations) if goal["tab"].lower() != GENERAL else set()
    who = goal["account"]
    if not who:
        return sorted(a["id"] for a in pool if a["id"] in client)
    digits = re.sub(r"\D", "", who)
    if len(digits) >= 8 and any(re.sub(r"\D", "", a["id"]) == digits for a in pool):
        return [a["id"] for a in pool if re.sub(r"\D", "", a["id"]) == digits]

    def among(rows):
        out = []
        for plat in ("google", "meta"):
            mine = [a for a in rows if a["platform"] == plat]
            exact = [a["id"] for a in mine if tokens(a["name"]) == tokens(who)]
            out += exact or [a["id"] for a in mine if match_name(who, a["name"])]
        return out
    return sorted(among([a for a in pool if a["id"] in client]) or among(pool))


# ── Actuals and the comparison ──────────────────────────────────────────────

_ACT, _ACT_LOCK = {}, threading.Lock()


def span(month, today):
    """(first day, last finished day or None, days finished, days in the month)."""
    first = dt.date(int(month[:4]), int(month[5:7]), 1)
    nxt = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    last = min(today - dt.timedelta(days=1), nxt - dt.timedelta(days=1))
    done = max(0, (last - first).days + 1)
    return first.isoformat(), last.isoformat() if done else None, done, (nxt - first).days


def read_actual(account, first, last, store=None):
    """{cost, conv, value} of one account over first..last, from the days the other agents already keep."""
    from . import paid_store, paid_xchannel, paid_xchannel_math as m
    shape = paid_xchannel._shape(dict(account, currency=account.get("currency") or "USD"), first, last, store=store or paid_store, force=False, notes=[], stamps=[])
    t = m.totals(shape, first, last, "primary", account["platform"])["all"]
    return {k: t[k] for k in ("cost", "conv", "value")}


def actuals(accounts, first, last, *, read=None, now=None):
    """({id: {cost, conv, value}}, {id: why not}). A read is kept for an hour."""
    now = now or time.time()
    out, bad, todo = {}, {}, []
    for a in accounts:
        hit = _ACT.get((a["id"], first, last))
        if read is None and hit and now - hit[0] < ACTUAL_TTL_S:
            out[a["id"]] = hit[1]
        else:
            todo.append(a)

    def one(a):
        try:
            return a["id"], (read or read_actual)(a, first, last), ""
        except Exception as e:                                                                       # noqa: BLE001 (one account that cannot be read is named, the others stand)
            log.warning("goals: %s could not be read: %s", a["id"], e)
            return a["id"], None, str(e)[:200]
    if todo:
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(todo))) as ex:
            for aid, got, why in ex.map(one, todo):
                if got is None:
                    bad[aid] = why
                    continue
                out[aid] = got
                if read is None:
                    with _ACT_LOCK:
                        if len(_ACT) > 2000:
                            _ACT.clear()
                        _ACT[(aid, first, last)] = (now, got)
    return out, bad


def compare(metric, goal, total, done, days):
    """{goal, actual, expected, diffPct, status}. CPL and ROAS are held against the goal itself; leads and budget against the share of the month that is over.
    status: good, close, off, or none (nothing to judge yet)."""
    cost, conv, value = total["cost"], total["conv"], total["value"]
    actual = {"cpl": cost / conv if conv else None, "leads": conv, "spend": cost, "roas": value / cost if cost and value else None}[metric]
    expected = goal * done / days if metric in ("leads", "spend") else goal
    out = {"goal": round(goal, 2), "actual": None if actual is None else round(actual, 2), "expected": round(expected, 2), "diffPct": None, "status": "none"}
    if metric == "cpl" and actual is None and cost > goal:                                           # more than one lead's cost spent and no lead
        out["status"] = "off"
    if actual is None or not expected:
        return out
    d = actual / expected - 1
    out["diffPct"] = round(d * 100, 1)
    miss = {"cpl": d, "leads": -d, "roas": -d, "spend": abs(d)}[metric]
    out["status"] = "off" if miss > NEAR + 1e-9 else "close" if miss > 1e-9 and metric != "spend" else "good"
    return out


def _sum(ids, got):
    rows = [got[i] for i in ids if i in got]
    return {k: sum(r[k] for r in rows) for k in ("cost", "conv", "value")} if rows else None


def _each(goals, accounts):
    """A goal every account has on its own ("each account's CPL under $10") as one goal per account."""
    names = {a["id"]: a["name"] for a in accounts}
    out = []
    for g in goals:
        out += [dict(g, account=names.get(i, i), ids=[i]) for i in g["ids"]] if g.get("each") and g["ids"] else [g]
    return out


def _merge(doc_goals, pacing):
    """The doc's goals, then the Pacing Desk's for what the doc leaves out about the same accounts."""
    out = [g for g in doc_goals if g["ids"]]
    for p in pacing:
        if not p["ids"]:
            continue
        said = {m for g in out if g["source"] == "doc" and set(p["ids"]) <= set(g["ids"]) for m in g["metrics"]}
        left = {m: v for m, v in p["metrics"].items() if m not in said}
        if left:
            out.append(dict(p, metrics=left))
    return out


def book(store, *, accounts, groups, allocations, today=None, force=False, fetch=None):
    """{month, goals (resolved), unmatched, notes, tabs, problem, readAt} for today's month."""
    today = today or dt.date.today()
    month = pb.month_of(today)
    doc = load(store, today=today, force=force, fetch=fetch)
    mine = [dict(g, ids=resolve(g, accounts, groups, allocations)) for g in pick(doc["goals"], month)]
    pace = [dict(g, ids=resolve(g, accounts, groups, allocations)) for g in pacing_goals(allocations, month)]
    return {"month": month, "monthLabel": month_label(month), "goals": _merge(_each(mine, accounts), pace), "unmatched": [g for g in mine if not g["ids"]], "notes": doc["notes"],
            "tabs": doc["tabs"], "groups": {g["id"]: g.get("accountIds") or [] for g in groups or []}, "problem": doc["problem"], "readAt": doc["readAt"], "docUrl": doc_url(), "review": review(doc, month, store.state_get(KEY_CHECK) or {})}


def _not_a_cpl(goal, metric, c):
    """The Budget Tracker's target column also holds ROAS and CPM figures: a Pacing Desk "CPL" the account is more than five times over is one of those (the Pacing Desk's own rule)."""
    return goal["source"] == "pacing" and metric == "cpl" and c["actual"] is not None and c["actual"] > 5 * c["goal"]


def _names(ids, by_id):
    return [{"id": i, "name": by_id[i]["name"], "platform": by_id[i]["platform"]} for i in ids if i in by_id]


def report(bk, accounts, *, today=None, read=None):
    """Every goal against the month so far."""
    today = today or dt.date.today()
    first, last, done, days = span(bk["month"], today)
    by_id = {a["id"]: a for a in accounts}
    need = sorted({i for g in bk["goals"] for i in g["ids"] if i in by_id})
    got, bad = actuals([by_id[i] for i in need], first, last, read=read) if last else ({}, {})
    rows = []
    for g in bk["goals"]:
        total = _sum(g["ids"], got) or {"cost": 0.0, "conv": 0.0, "value": 0.0}
        missing = [by_id[i]["name"] for i in g["ids"] if i in bad]
        mets = {m: dict(compare(m, v, total, done, days), **({"status": "none", "actual": None, "diffPct": None} if missing or not last else {})) for m, v in g["metrics"].items()}
        mets = {m: c for m, c in mets.items() if not _not_a_cpl(g, m, c)}
        if not mets:
            continue
        rows.append({"client": g["tab"], "account": g["account"], "channel": g["channel"], "source": g["source"], "basis": g["basis"], "month": g["month"],
                     "monthLabel": month_label(g["month"]) if g["month"] else "", "accounts": _names(g["ids"], by_id), "unread": missing, "metrics": mets})
    rows.sort(key=lambda r: (r["client"].lower(), r["source"] != "doc", bool(r["account"]), r["account"].lower(), r["channel"]))
    out = {k: v for k, v in bk.items() if k not in ("goals", "unmatched", "groups")}
    out.update(rows=rows, first=first, last=last, daysDone=done, days=days, unmatched=[{"client": g["tab"], "account": g["account"], "channel": g["channel"]} for g in bk["unmatched"]])
    return out


def for_account(bk, account, accounts, *, today=None, read=None):
    """The goals that cover the account a page has open ("<google id>", "act_..." or both joined by +), for the strip above every agent. For each metric the goal closest to that account
    is used. A CPL or ROAS goal is held against the page's own account(s); leads and budget goals against everything the goal covers, and `scope` says so when that is more than the page's."""
    today = today or dt.date.today()
    first, last, done, days = span(bk["month"], today)
    by_id = {a["id"]: a for a in accounts}
    ids = [i for part in str(account or "").split("+") for i in bk["groups"].get(part, [part]) if i in by_id]
    best = {}
    for g in bk["goals"]:
        gs, mine = set(g["ids"]), set(ids)
        if not gs & mine:
            continue
        rank = (0 if gs == mine else 1 if gs < mine else 2, g["source"] != "doc", len(gs))
        for m in g["metrics"]:
            if m not in best or rank < best[m][0]:
                best[m] = (rank, g)
    use = {m: (sorted(set(ids) & set(g["ids"])) if m in ("cpl", "roas") else g["ids"]) for m, (_r, g) in best.items()}
    need = sorted({i for v in use.values() for i in v if i in by_id})
    got, bad = actuals([by_id[i] for i in need], first, last, read=read) if last and need else ({}, {})
    metrics = {}
    for m in METRICS:
        if m not in best:
            continue
        g, over = best[m][1], use[m]
        total = _sum(over, got)
        c = compare(m, g["metrics"][m], total or {"cost": 0.0, "conv": 0.0, "value": 0.0}, done, days)
        if total is None or any(i in bad for i in over):
            c.update(actual=None, diffPct=None, status="none")
        if _not_a_cpl(g, m, c):
            continue
        only = sorted({by_id[i]["platform"] for i in g["ids"] if i in by_id})
        c.update(source=g["source"], basis=g["basis"], monthLabel=month_label(g["month"]) if g["month"] else "",
                 scope="" if set(over) == set(ids) else "%s only" % {"google": "Google", "meta": "Meta"}[only[0]] if set(over) < set(ids) and len(only) == 1
                 else "all %d %s accounts" % (len(over), g["tab"]) if len(over) > len(ids) else "")
        metrics[m] = c
    return {"month": bk["month"], "monthLabel": bk["monthLabel"], "last": last, "metrics": metrics, "docUrl": bk["docUrl"], "problem": bk["problem"], "known": bool(ids)}


# ── In words, for the agents that write ─────────────────────────────────────

RULE = ("Whenever you mention a CPL, CPA or cost per conversion, give the target beside the current value (\"CPL $52 vs $45 target\"). If no target is on record, say \"no target set\"; "
        "never guess one.")


def _money(v):
    return "$%s" % (format(v, ",.0f") if v >= 100 or v == int(v) else format(v, ",.2f"))


def fmt(metric, v):
    return "none yet" if v is None else _money(v) if metric in ("cpl", "spend") else "%.2fx" % v if metric == "roas" else format(v, ",.0f")


def text_of(goals, client=""):
    """The goals as lines a prompt can hold, the ones whose client or account contains `client`."""
    q = client.strip().lower()
    out = []
    for g in goals:
        if q and q not in g["tab"].lower() and q not in g["account"].lower():
            continue
        out.append("%s%s%s: %s (%s)" % (g["tab"], " / " + g["account"] if g["account"] else "", " " + g["channel"] if g["channel"] else "",
                                        ", ".join("%s goal %s" % (LABEL[m], fmt(m, g["metrics"][m])) for m in METRICS if m in g["metrics"]),
                                        "goals doc" + (", carried over from %s" % month_label(g["month"]) if g["basis"] == "carried" else "") if g["source"] == "doc" else "Pacing Desk"))
    return "\n".join(out)


SOURCE = None                              # set by app.py: a function returning the month's resolved goals


def current_text(client="", limit=6000):
    """The month's goals as lines, "" when they cannot be read (an answer never waits on, or fails for, its goals)."""
    try:
        return text_of(SOURCE(), client)[:limit] if SOURCE else ""
    except Exception as e:                                                                           # noqa: BLE001
        log.warning("goals: not read for a prompt: %s", e)
        return ""


def prompt_block():
    """For a system prompt: the rule, and the goals on record."""
    text = current_text()
    return "GOALS AND TARGETS\n" + RULE + ("\nThe goals on record for this month:\n" + text if text else "")


# ── The check on the 1st, and the reminder ──────────────────────────────────

def _print(doc, tab):
    """What a tab says with no month on it, as a short fingerprint."""
    goals = sorted([g["account"].lower(), bool(g.get("each")), g["channel"], sorted(g["metrics"].items())] for g in doc["goals"] if g["tab"] == tab and g["month"] is None)
    return hashlib.sha256(json.dumps([goals, [n["text"] for n in doc["notes"] if n["tab"] == tab]]).encode()).hexdigest()[:16]


def review(doc, month, last):
    """[{client, state, month}] for each client tab: "ok", "missing" (an empty tab), "old" (the newest month it names is an earlier one) or "same" (no month written, and nothing
    changed since the check of an earlier month). A tab that only says things in words ("no specific targets are set") is not missing."""
    out = []
    seen = last.get("prints") or {}
    for tab in dict.fromkeys(doc["tabs"]):
        if tab.lower() == GENERAL:
            continue
        mine = [g for g in doc["goals"] if g["tab"] == tab]
        state, frm = "ok", None
        said = doc["months"].get(tab) or []
        if not mine and not any(n["tab"] == tab for n in doc["notes"]):
            state = "missing"
        elif month not in said:
            if not said or any(g["month"] is None for g in mine):
                was = seen.get(tab) or {}
                state = "same" if was.get("month", month) < month and was.get("print") == _print(doc, tab) else "ok"
            else:
                frm = max((m for m in said if m < month), default=None)
                state = "old" if frm else "missing"
        out.append({"client": tab, "state": state, "month": frm})
    return out


def due(store, now):
    """Whether this month's check should run: the 1st from 10:00 IST (up to the 3rd if the platform was down), once a month, an hour after a try that failed."""
    ist = now + IST
    if ist.day > 3 or (ist.day == 1 and ist.hour < 10):
        return False
    last = store.state_get(KEY_CHECK) or {}
    if last.get("month") == "%04d-%02d" % (ist.year, ist.month):
        return False
    return not last.get("triedAt") or now.timestamp() - last["triedAt"] >= 3600


def message(rows, month, link):
    """(text, blocks) of the reminder. The clients are in bold, which is what tags their account managers (tracker/paid_am.py)."""
    label = month_label(month)
    why = {"missing": "no goals written yet", "same": "same goals as last month"}
    lines = ["•  *%s*: %s" % (r["client"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
                              why.get(r["state"]) or "goals are still for %s" % month_label(r["month"])) for r in rows]
    text = "Goals for %s are not updated for %d client%s" % (label, len(rows), "" if len(rows) == 1 else "s")
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "\U0001F3AF %s:\n%s" % (text, "\n".join(lines))[:2900]}},
              {"type": "section", "text": {"type": "mrkdwn", "text": "Please update each client's tab in the <%s|goals doc>. If a goal stays the same, just write `Month: %s` above it so it counts as confirmed." % (doc_url(), label)}},
              {"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Open the goals doc"}, "url": doc_url()},
                                               {"type": "button", "text": {"type": "plain_text", "text": "Goals vs Actual"}, "url": link}]}]
    return text, blocks


def remind(store, deliver, now, *, link, channel=CHANNEL, fetch=None, force=False):
    """Checks the doc for the month and posts one reminder naming the clients whose goals are not updated; nothing is posted when they all are. Returns what happened."""
    if not store.claim(LOCK, 600):
        return {"status": "busy"}
    try:
        if not force and not due(store, now):
            return {"status": "not due"}
        ist = now + IST
        month = "%04d-%02d" % (ist.year, ist.month)
        last = store.state_get(KEY_CHECK) or {}
        store.state_set(KEY_CHECK, dict(last, triedAt=now.timestamp()))
        doc = load(store, today=ist.date(), force=True, fetch=fetch)
        if doc["problem"]:
            store.state_set(KEY_CHECK, dict(last, triedAt=now.timestamp(), error=doc["problem"]))
            return {"status": "failed", "error": doc["problem"]}
        rows = [r for r in review(doc, month, last) if r["state"] != "ok"]
        if rows:
            text, blocks = message(rows, month, link)
            sent = deliver.attempt(lambda: deliver.send_slack(channel, text, blocks))
            if sent.get("status") != "sent":
                store.state_set(KEY_CHECK, dict(last, triedAt=now.timestamp(), error=sent.get("error") or "Slack refused the message"))
                return {"status": "failed", "error": sent.get("error")}
        same = {r["client"] for r in rows if r["state"] == "same"}                                   # keeps its old print, so it is still "same" until somebody changes it
        prints = {tab: last["prints"][tab] if tab in same else {"month": month, "print": _print(doc, tab)} for tab in doc["tabs"]}
        store.state_set(KEY_CHECK, {"month": month, "at": now.isoformat(), "prints": prints, "reminded": [r["client"] for r in rows], "triedAt": now.timestamp()})
        return {"status": "reminded" if rows else "all updated", "clients": [r["client"] for r in rows]}
    finally:
        store.release(LOCK)

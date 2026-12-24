"""The QC agent: checks, every other day, that every agent on the platform is working, and writes the result as an Excel sheet.

One row per check: Agent Name, Check, Status, Comment. Status is one of

    Working          the check passed
    Needs attention  it works but something is late, missing or odd (a stale read, a key that is not set)
    Not working      it failed (a page that errors, a scheduled job that has not run, a service that does not answer)
    Not checked      the check could not run, and the comment says why

What it looks at (all read-only: it never starts a run, spends API credits or posts anywhere except its own email):
    pages        every agent page, opened in-process as a signed-in staff member would (app.py hands in the caller)
    data         the agents whose page reads a Google Sheet or the database: does the read answer
    connections  the keys and credentials each agent needs are set, and the database answers
    schedules    each scheduled job's last run, from what the jobs saved, against how often it should run
    dashboards   the Ad Previews service of each client: does it answer and how old is the page it serves

This module has no network, database or Flask of its own: app.py passes in the callers, so every check is tested with fakes.
"""
from __future__ import annotations

import datetime as dt
import io
import re

WORKING, ATTENTION, FAILING, SKIPPED = "Working", "Needs attention", "Not working", "Not checked"
STATUSES = (FAILING, ATTENTION, SKIPPED, WORKING)                 # worst first: the order the sheet and the email list them in
COLUMNS = ("Agent Name", "Check", "Status", "Comment")
EVERY_HOURS = 47                                                  # every other day, with room for the run to start a little later each time
WINDOW_FROM = (3, 30)                                             # UTC: from 09:00 IST
WINDOW_UNTIL_HOUR = 12
KEY = "qc:last"                                                   # the last run: {at, rows, counts}
RUNS_KEY = "qc:runs"                                              # the summaries of the last runs, newest first
SETTINGS_KEY = "qc:settings"                                      # {emails: [...]}
LOCK_KEY = "lock:qc"
RUNS_KEPT = 30


def row(agent, check, status, comment=""):
    return {"agent": str(agent), "check": str(check), "status": status, "comment": str(comment or "")}


def parse_ts(v):
    """A UTC datetime from an ISO string (a naive one is taken as UTC), a datetime, or None."""
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    s = str(v or "").strip()
    if not s:
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T", 1) if re.match(r"\d{4}-\d\d-\d\d \d", s) else s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def ago(hours):
    if hours < 1:
        return "%d minutes" % max(1, round(hours * 60))
    if hours < 48:
        return "%d hours" % round(hours)
    return "%d days" % round(hours / 24)


def freshness(agent, check, stamp, now, ok_hours, what, fail_hours=None):
    """Working while `stamp` is no older than ok_hours, Needs attention up to fail_hours (twice ok_hours when not given), Not working beyond."""
    t = parse_ts(stamp)
    if t is None:
        return row(agent, check, ATTENTION, "No %s on record yet." % what)
    age = (now - t).total_seconds() / 3600.0
    fail_hours = fail_hours or ok_hours * 2
    when = t.strftime("%d %b %H:%M UTC")
    if age <= ok_hours:
        return row(agent, check, WORKING, "%s %s ago (%s)." % (what[:1].upper() + what[1:], ago(max(age, 0)), when))
    state = ATTENTION if age <= fail_hours else FAILING
    return row(agent, check, state, "%s was %s ago (%s); expected within %s." % (what[:1].upper() + what[1:], ago(age), when, ago(ok_hours)))


# ── pages and data routes ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def page_row(agent, path, call, expect=None, admin_only=False):
    """Open one page in-process. call(path) -> (status code, redirect target or "").
    200 and an answer that is a redirect to another page of the platform both mean the page is there; a 5xx or an error is not."""
    check = "Page opens"
    try:
        code, where = call(path)
    except Exception as e:                                                                      # noqa: BLE001 (the page crashed: that is the finding)
        return row(agent, check, FAILING, "%s raised %s: %s" % (path, type(e).__name__, str(e)[:160]))
    if expect and code == expect:
        return row(agent, check, WORKING, "%s answers %d, as it should." % (path, code))
    if code == 200:
        return row(agent, check, WORKING, "%s opens." % path)
    if code in (301, 302, 303, 307, 308):
        if "/login" in (where or ""):
            return row(agent, check, ATTENTION, "%s sent the QC check to the sign-in page, so it could not be opened." % path)
        return row(agent, check, WORKING, "%s redirects to %s." % (path, where or "another page"))
    if code in (401, 403):
        if admin_only:
            return row(agent, check, WORKING, "%s is admin-only and answers %d to the QC check." % (path, code))
        return row(agent, check, ATTENTION, "%s answered %d: the QC check is not allowed in, so this page was not verified." % (path, code))
    if code == 404:
        return row(agent, check, FAILING, "%s was not found (404)." % path)
    return row(agent, check, FAILING if code >= 500 else ATTENTION, "%s answered %d." % (path, code))


def data_row(agent, label, path, call, now, stamp_of=None, ok_hours=None, what="data", fail_hours=None):
    """A data route that reads a Google Sheet or the database: it answers with JSON that carries no error; and, when stamp_of is given, the data is not stale."""
    check = label
    try:
        code, body = call(path)
    except Exception as e:                                                                      # noqa: BLE001
        return row(agent, check, FAILING, "%s raised %s: %s" % (path, type(e).__name__, str(e)[:160]))
    if code != 200:
        msg = body.get("error") if isinstance(body, dict) else ""
        return row(agent, check, FAILING, "%s answered %d%s." % (path, code, (": " + str(msg)[:160]) if msg else ""))
    if isinstance(body, dict) and body.get("error"):
        return row(agent, check, FAILING, "The read answered with an error: %s" % str(body["error"])[:200])
    if stamp_of and ok_hours:
        stamp = stamp_of(body)
        r = freshness(agent, check, stamp, now, ok_hours, what, fail_hours)
        if r["status"] == WORKING:
            r["comment"] = "The read answers. " + r["comment"]
        return r
    return row(agent, check, WORKING, "The read answers.")


# ── connections ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

# (agent, check, the environment variables that must be set, what stops working without them). "A|B" means either name will do (the code reads both).
CONNECTIONS = (
    ("Platform", "Sign-in with Google", ("GOOGLE_CLIENT_ID", "SECRET_KEY|FLASK_SECRET_KEY"), "nobody can sign in"),
    ("Platform", "Google service account (Sheets, Drive, email)", ("GOOGLE_SA_JSON",), "every agent that reads a Google Sheet stops reading"),
    ("Platform", "Claude (Anthropic) key", ("ANTHROPIC_API_KEY",), "every agent that writes with Claude stops"),
    ("Platform", "Slack bot", ("SLACK_BOT_TOKEN",), "alerts and digests are not posted"),
    ("Contact Finder", "Apollo key", ("APOLLO_API_KEY",), "contact search and enrichment stop"),
    ("Event & Conference Intelligence", "Worker keys (Claude, Apify, Unipile)", ("ANTHROPIC_API_KEY", "APIFY_API_TOKEN", "UNIPILE_API_KEY", "UNIPILE_DSN"), "the worker cannot run a job"),
    ("Social Media Intelligence", "Apify token", ("APIFY_API_TOKEN",), "the platforms cannot be read"),
    ("Paid Marketing (Google Ads agents)", "Google Ads credentials", ("GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET", "GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_REFRESH_TOKEN"), "no Google Ads agent can read an account"),
    ("Paid Marketing (Meta agents)", "Meta Ads token", ("META_ADS_ACCESS_TOKEN",), "no Meta agent can read an account"),
    ("Client Dashboards", "McHale lead sources (WhatConverts)", ("WHATCONVERTS_API_TOKEN|HATCONVERTS_API_TOKEN", "WHATCONVERTS_API_SECRET"), "the McHale Performance Dashboard shows no leads"),
    ("Monitors", "Scheduled-run secret", ("MONITOR_ALERT_SECRET",), "the GitHub back-up runs are refused"),
)


def connection_rows(env, problems=None):
    """problems: {check label: a function returning None or a sentence}, for the checks that can say more than "set" (Google Ads, Meta)."""
    out = []
    for agent, check, names, consequence in CONNECTIONS:
        missing = [n.replace("|", " or ") for n in names if not any(str(env.get(x) or "").strip() for x in n.split("|"))]
        if missing:
            out.append(row(agent, check, ATTENTION, "Not set: %s. Without it %s." % (", ".join(missing), consequence)))
            continue
        extra = (problems or {}).get(check)
        problem = None
        if extra:
            try:
                problem = extra()
            except Exception as e:                                                              # noqa: BLE001
                problem = "could not be tested (%s)" % str(e)[:120]
        out.append(row(agent, check, ATTENTION, str(problem)[:300]) if problem else row(agent, check, WORKING, "Set."))
    return out


def database_row(ping):
    try:
        ping()
    except Exception as e:                                                                      # noqa: BLE001
        return row("Platform", "Database (Postgres)", FAILING, "Does not answer: %s" % str(e)[:200])
    return row("Platform", "Database (Postgres)", WORKING, "Answers.")


# ── scheduled jobs ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _run_of(runs):
    return runs[0] if isinstance(runs, list) and runs and isinstance(runs[0], dict) else None


def monitor_rows(state_get, agents, now):
    """Each monitor saves its runs under runs:<id>, newest first, {status, finishedAt, error}. A weekly one is due every 8 days, the others every day."""
    out = []
    for aid, spec in agents.items():
        agent = spec.get("label") or aid
        check = "Last scheduled run"
        run = _run_of(state_get("runs:" + aid))
        if run is None:
            out.append(row(agent, check, ATTENTION, "No run on record yet."))
            continue
        weekly = bool(spec.get("weekdays"))
        hours = 8 * 24 if weekly else 26
        r = freshness(agent, check, run.get("finishedAt") or run.get("startedAt"), now, hours, "last run")
        if str(run.get("status") or "").lower() == "failed":
            r = row(agent, check, FAILING, "The last run failed: %s" % (str(run.get("error") or "no reason saved")[:200]))
        out.append(r)
    return out


def job_rows(state_get, now):
    """The jobs that save their own last run."""
    out = []
    run = _run_of(state_get("runs:changes"))
    out.append(freshness("Change History", "Last scheduled run", (run or {}).get("at"), now, 3, "last check"))
    if run and run.get("error"):
        out[-1] = row("Change History", "Last scheduled run", ATTENTION, "The last check reported: %s" % str(run["error"])[:200])
    weekly = state_get("copycheck:weekly") or {}
    out.append(freshness("Ad Copy Checker (weekly digest)", "Last scheduled run", weekly.get("at"), now, 8 * 24, "last digest"))
    todo = _run_of(state_get("dailytodo:runs"))
    limit = 74 if now.weekday() in (5, 6, 0) else 30                                            # nothing goes out at weekends: Monday's list follows Friday's
    out.append(freshness("Daily To-Do List", "Last scheduled run", (todo or {}).get("at"), now, limit, "last list"))
    return out


def worker_row(seen_at, now):
    """The Event & Conference Intelligence worker saves a heartbeat every few seconds."""
    agent, check = "Event & Conference Intelligence", "Worker running"
    t = parse_ts(seen_at)
    if t is None:
        return row(agent, check, ATTENTION, "The worker has never reported in, so a run started here would wait for it.")
    age = (now - t).total_seconds()
    if age <= 120:
        return row(agent, check, WORKING, "Reported in %d seconds ago." % max(age, 0))
    if age <= 600:
        return row(agent, check, ATTENTION, "Last reported in %s ago." % ago(age / 3600))
    return row(agent, check, FAILING, "Silent for %s: the worker is not running, so runs of this agent will not start." % ago(age / 3600))


# ── client dashboards ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────

_BUILT = re.compile(r'"builtAt"\s*:\s*"([^"]+)"')


def ad_preview_rows(clients, fetch, now, ok_hours=6, fail_hours=24):
    """clients: [(client name, address of its Ad Previews service)]. fetch(url) -> (status code, text). The page says when it was built; the service rebuilds hourly."""
    out = []
    for name, url in clients:
        agent = "Ad Previews · %s" % name
        try:
            code, text = fetch(url)
        except Exception as e:                                                                  # noqa: BLE001
            out.append(row(agent, "Service answers", FAILING, "Did not answer: %s" % str(e)[:160]))
            continue
        if code != 200:
            out.append(row(agent, "Service answers", FAILING if code >= 500 or code == 404 else ATTENTION,
                           "Answered %d%s." % (code, " (the portal's password for it is refused)" if code == 401 else "")))
            continue
        m = _BUILT.search(text or "")
        if not m:
            out.append(row(agent, "Page is fresh", ATTENTION, "The page opens but does not say when it was built."))
            continue
        out.append(freshness(agent, "Page is fresh", m.group(1), now, ok_hours, "page built", fail_hours))
    return out


# ── the whole run ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def guard(agent, check, fn):
    """Run one group of checks; a group that crashes is one row saying so, never the end of the run."""
    try:
        return list(fn())
    except Exception as e:                                                                      # noqa: BLE001
        return [row(agent, check, SKIPPED, "This check could not run: %s: %s" % (type(e).__name__, str(e)[:160]))]


def counts(rows):
    n = {s: 0 for s in STATUSES}
    for r in rows:
        n[r["status"]] = n.get(r["status"], 0) + 1
    return n


def ordered(rows):
    rank = {s: i for i, s in enumerate(STATUSES)}
    return sorted(rows, key=lambda r: (rank.get(r["status"], 9), r["agent"].lower(), r["check"].lower()))


def headline(rows):
    n = counts(rows)
    bad = n[FAILING] + n[ATTENTION]
    if not bad:
        return "All %d checks passed." % len(rows)
    return "%d of %d checks need a look: %d not working, %d need attention." % (bad, len(rows), n[FAILING], n[ATTENTION])


# ── when it runs ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def due(store, now):
    """Every other day, from 09:00 IST: when the last run is at least 47 hours old (or there was none). The GitHub back-up calls daily; this keeps it to every other day."""
    if (now.hour, now.minute) < WINDOW_FROM or now.hour >= WINDOW_UNTIL_HOUR:
        return False
    last = parse_ts((store.state_get(KEY) or {}).get("at"))
    return last is None or (now - last).total_seconds() >= EVERY_HOURS * 3600


def save(store, rows, now):
    summary = {"at": now.isoformat(), "counts": counts(rows), "headline": headline(rows), "checks": len(rows)}
    store.state_set(KEY, dict(summary, rows=rows))
    store.state_set(RUNS_KEY, [summary] + (store.state_get(RUNS_KEY) or [])[:RUNS_KEPT - 1])
    return summary


def recipients(store, env=None):
    saved = (store.state_get(SETTINGS_KEY) or {}).get("emails") or []
    if saved:
        return saved
    return [e.strip() for e in str((env or {}).get("QC_AGENT_RECIPIENTS") or "").split(",") if e.strip()]


# ── the Excel sheet and the email ───────────────────────────────────────────────────────────────────────────────────────────────────────

_FILL = {WORKING: "D9F2E3", ATTENTION: "FFF1C2", FAILING: "FAD4D4", SKIPPED: "E4E7EF"}


def _safe(v):
    """A cell never starts a formula: the comment carries text from errors."""
    s = str(v if v is not None else "")
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def build_xlsx(rows, at=None):
    """The status sheet: Agent Name, Check, Status, Comment (worst first), and a second sheet with the totals."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Agent status"
    ws.append(list(COLUMNS))
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="151B2E")
        c.alignment = Alignment(vertical="center")
    for r in ordered(rows):
        ws.append([_safe(r["agent"]), _safe(r["check"]), r["status"], _safe(r["comment"])])
        cell = ws.cell(row=ws.max_row, column=3)
        cell.fill = PatternFill("solid", fgColor=_FILL.get(r["status"], "FFFFFF"))
        cell.font = Font(bold=True)
        ws.cell(row=ws.max_row, column=4).alignment = Alignment(wrap_text=True, vertical="top")
    for col, width in zip("ABCD", (38, 38, 18, 96)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = "A1:D%d" % max(ws.max_row, 2)
    info = wb.create_sheet("Summary")
    info.append(["QC run", at.strftime("%Y-%m-%d %H:%M UTC") if isinstance(at, dt.datetime) else str(at or "")])
    info.append(["Result", headline(rows)])
    n = counts(rows)
    for s in (FAILING, ATTENTION, SKIPPED, WORKING):
        info.append([s, n[s]])
    info.column_dimensions["A"].width = 20
    info.column_dimensions["B"].width = 80
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def email_parts(rows, at, link=""):
    """(subject, text, html) for the report: the headline, then every check that is not working."""
    n = counts(rows)
    day = at.strftime("%d %b %Y")
    subject = "Agent QC %s: %s" % (day, headline(rows))
    bad = [r for r in ordered(rows) if r["status"] in (FAILING, ATTENTION)]
    lines = ["%s" % headline(rows), "", "Not working: %d   Needs attention: %d   Not checked: %d   Working: %d" % (n[FAILING], n[ATTENTION], n[SKIPPED], n[WORKING]), ""]
    lines += ["- %s · %s · %s: %s" % (r["status"], r["agent"], r["check"], r["comment"]) for r in bad[:40]]
    if len(bad) > 40:
        lines.append("... and %d more in the sheet." % (len(bad) - 40))
    lines += ["", "The full sheet is attached." + ((" Latest run on the platform: " + link) if link else "")]
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")                 # noqa: E731
    body = "".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (esc(r["status"]), esc(r["agent"]), esc(r["check"]), esc(r["comment"])) for r in bad[:40])
    html = ("<p><b>%s</b></p><p>Not working: %d · Needs attention: %d · Not checked: %d · Working: %d</p>" % (esc(headline(rows)), n[FAILING], n[ATTENTION], n[SKIPPED], n[WORKING])
            + ("<table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;font-size:13px'><tr><th>Status</th><th>Agent</th><th>Check</th><th>Comment</th></tr>%s</table>" % body if bad else "")
            + "<p>The full sheet is attached.%s</p>" % ((" <a href='%s'>Latest run on the platform</a>" % esc(link)) if link else ""))
    return subject, "\n".join(lines), html


def send_report(deliver, to, rows, at, link=""):
    """Email the sheet to `to`. Returns what happened, in words."""
    if not to:
        return "No recipients saved, so nothing was emailed."
    ready = getattr(deliver, "ready", None)
    if ready and not (ready() or {}).get("email"):
        return "Email is not set up on the platform, so nothing was emailed."
    subject, text, html = email_parts(rows, at, link)
    name = "agent-qc-%s.xlsx" % at.strftime("%Y-%m-%d")
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    deliver.send_email(subject, text, html, list(to), attachments=[(name, build_xlsx(rows, at), mime)])
    return "Emailed to %d %s." % (len(to), "person" if len(to) == 1 else "people")

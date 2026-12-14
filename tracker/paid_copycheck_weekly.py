"""Paid Marketing Agents: Ad Copy Checker, the weekly spelling and grammar alert for #adcopyqc (no network of its own: the reads are passed in).

Every Monday morning (India time) every Google Ads and Meta ad account is read once and its live ad text is checked twice:

  * by the Ad Copy Checker's rules (tracker/paid_copycheck_rules.py): misspellings, repeated words, spacing and punctuation, capitals, placeholders, damaged characters and the other
    high and medium findings of the page;
  * by Claude (tracker/paid_copycheck_ai.py), which reads the lines for what a dictionary cannot see: a wrong real word ("Fine a dealer" for "Find a dealer", "customer" for "custom"),
    a missing word, bad agreement. What it returns is kept only when the words it quotes are in the line.

The result is one Slack digest in the channel (#adcopyqc): every account with something to fix and its worst examples with the fix, the accounts that are clean on one line, the accounts
that could not be read named. The account managers are tagged by the same step as every other paid alert (the bold account name above each section is what that step looks for).

Rules it keeps:
  * once a week: the week is remembered only once Slack took the message, so a refused message goes again at the next check, and a run started by hand with `force` goes again;
  * the whole list, not only what is new: it is a weekly checklist, and an error still there next Monday is listed again, with the weeks it has been there;
  * an account that cannot be read, or whose grammar read could not run, is said so and never counted as clean;
  * one account failing never stops the others, and a spent Google Ads daily allowance still lets the Meta accounts through.

Read only: nothing is changed in an ad account.
"""
from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor

from . import paid_copycheck as cc
from . import paid_copycheck_ai as ai
from . import paid_copycheck_rules as rules
from . import paid_gads_segments as gads

AGENT = "copycheck-weekly"
LABEL = "Ad copy QC"
PAGE = "/p2/paid-marketing/ad-copy-checker"
KEY = "copycheck:weekly"            # {week, at, channel, posted}: the last week a digest went out
HISTORY_KEY = "copycheck:weekly:seen"   # {account id: {fingerprint: first week it was listed}}: how long an error has been listed
RUNS_KEY = "runs:copycheck-weekly"
LOCK_KEY = "lock:copycheck-weekly"
DEFAULT_CHANNEL = "C0B322RN6SG"     # #adcopyqc
SEND_WEEKDAY = 0                    # Monday
SEND_FROM = (4, 30)                 # 04:30 UTC = 10:00 IST
SEND_UNTIL_HOUR = 12                # a digest that could not go out by 12:00 UTC (17:30 IST) waits for next Monday
SHOWN_PER_ACCOUNT = 6
SECTIONS_PER_MESSAGE = 20
RUNS_KEPT = 30
WORKERS = 4
LEVELS = ("high", "medium")
RULE_GRAMMAR = {"repeat", "gap", "punct", "lower_start"}      # the rules of the page that are about grammar and punctuation, the rest of the findings are spelling and other copy errors


def week_of(now):
    iso = now.isocalendar()
    return "%d-W%02d" % (iso[0], iso[1])


def due(store, now):
    """Whether this check is due: a Monday from 04:30 to 12:00 UTC when this week's digest has not gone out."""
    if now.weekday() != SEND_WEEKDAY or not ((now.hour, now.minute) >= SEND_FROM and now.hour < SEND_UNTIL_HOUR):
        return False
    return (store.state_get(KEY) or {}).get("week") != week_of(now)


def _mk(s):
    return re.sub(r"([&<>])", lambda m: {"&": "&amp;", "<": "&lt;", ">": "&gt;"}[m.group(1)], str(s or ""))


def _clip(s, n):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def field_name(slot, n=None):
    """What the text is: "Headline 3", "Sitelink description", "Callout"."""
    name = rules.SLOT_LABELS.get(slot) or str(slot or "Text").capitalize()
    return "%s %d" % (name, n) if n else name


def fields_name(fields, slots=None):
    """"Headline 3, 4 / Description 1" from [[slot, n]]: which headline or description of the ad(s) a line is, the numbers of one kind together (at most four, then "..."). A line whose position
    is not known is named by its slots."""
    by = {}
    for slot, n in fields or []:
        by.setdefault(slot, [])
        if n and n not in by[slot]:
            by[slot].append(n)
    if not by:
        return " / ".join(dict.fromkeys(field_name(x) for x in slots or [])) or "Text"
    out = []
    for slot, ns in by.items():
        name = rules.SLOT_LABELS.get(slot) or str(slot or "Text").capitalize()
        ns = sorted(ns)
        out.append(name + ((" " + ", ".join(str(n) for n in ns[:4]) + ("..." if len(ns) > 4 else "")) if ns else ""))
    return " / ".join(dict.fromkeys(out))


def rule_errors(analysed):
    """[error] from one analysed account: every high or medium finding of its ads as {kind, text, excerpt, fix, why, where, key}. `kind` is spelling, grammar (the grammar and punctuation rules) or copy
    (the other rules). Low findings (capitals, mixed styles, unknown words used often) are counted by the caller and never listed."""
    out = []
    for item in analysed["items"]:
        for f in item["findings"]:
            if f["level"] not in LEVELS:
                continue
            kind = "spelling" if f["rule"] in ("spelling", "brand") else "grammar" if f["rule"] in RULE_GRAMMAR else "copy"
            where = item["campaign"] or "the account"
            out.append({"kind": kind, "rule": rules.RULES[f["rule"]]["label"], "field": field_name(f.get("slot"), f.get("n")), "text": f["text"], "excerpt": f["excerpt"], "fix": f.get("suggestion") or "",
                        "why": f["message"], "where": where, "key": "%s:%s:%s:%s" % (item["id"], f["rule"], f["excerpt"], f["start"])})
    return out


def ai_errors(result):
    """[error] from Claude's answer (paid_copycheck_ai.proofread): its checked errors, as the same rows."""
    out = []
    for i in result.get("issues") or []:
        out.append({"kind": "grammar", "rule": "Grammar or wrong word", "field": fields_name(i.get("fields"), i.get("slots")), "text": i["text"], "excerpt": i["excerpt"], "fix": i["fix"], "why": i["why"],
                    "where": ", ".join(i.get("where") or []) or "the account", "campaigns": max(i.get("campaigns") or 0, len(i.get("where") or [])), "key": "ai:%s:%s" % (i["text"], i["excerpt"])})
    return out


def check_account(a, *, read_fn, settings, brand_terms, speller, proofread_fn, now, referee_fn=None):
    """{account, errors, small, ads, grammar} for one account: its rule findings and Claude's. `read_fn(a)` returns the raw read of the account's ads (paid_copycheck.google_raw / meta_raw).
    `grammar` is "ok", "off" (no model was asked) or the reason Claude could not run, in which case only the rules' findings are here."""
    raw = read_fn(a)
    res = cc.assemble(raw, {"id": a["id"], "name": a["name"]}, settings=settings, brand_terms=brand_terms, speller=speller, now=now)["accounts"][0]
    errors = rule_errors(res)
    grammar = "off"
    if proofread_fn is not None:
        try:
            rows = ai.lines_of(raw["accounts"])
            out = proofread_fn(rows, context=ai.about(a, raw["accounts"], rows)) if referee_fn is not None else proofread_fn(rows)
        except Exception as e:                                                       # noqa: BLE001 (the rules' findings stand on their own)
            out = {"unavailable": ("%s" % e)[:120] or type(e).__name__}
        if out.get("unavailable"):
            grammar = "unavailable (%s)" % out["unavailable"]
        else:
            grammar = "ok"
            seen = {(e["text"], e["excerpt"].lower()) for e in errors}
            errors += [e for e in ai_errors(out) if (e["text"], e["excerpt"].lower()) not in seen]      # a slip both found is listed once
    if referee_fn is not None and errors:
        errors = _refereed(errors, a, raw, referee_fn)
    return {"account": {"id": a["id"], "name": a["name"], "platform": a.get("platform") or "google"}, "errors": errors, "small": res["counts"]["low"], "ads": res["ads"], "grammar": grammar}


REFEREED = ("Possible misspelling", "Grammar or wrong word")      # the judgement calls: a phone number or a placeholder is a fact and is never put to the referee


def _refereed(errors, a, raw, referee_fn):
    """The errors with the ones a second read, knowing whose ads they are, says are fine (a trade's own word, a make, a product) taken out. If it cannot run, all stay."""
    try:
        judged = [e for e in errors if e["rule"] in REFEREED]
        if not judged:
            return errors
        drop = referee_fn(judged, ai.about(a, raw["accounts"], ai.lines_of(raw["accounts"])))
    except Exception:                                                                # noqa: BLE001 (the rules' findings stand on their own)
        return errors
    gone = {id(judged[i]) for i in drop if 0 <= i < len(judged)}
    return [e for e in errors if id(e) not in gone]


def _order(e):
    return ({"spelling": 0, "grammar": 1, "copy": 2}[e["kind"]], e["where"].lower(), e["excerpt"].lower())


def _error_line(e, weeks):
    """Two lines: the words and the fix, then what kind of slip, which headline or description it is and every campaign it is in, by its full name."""
    fix = (" → *%s*" % _mk(_clip(e["fix"], 140))) if e["fix"] else ""
    age = " (listed %d weeks)" % weeks if weeks > 1 else ""
    names = e["where"].split(", ") if e.get("where") else []
    more = max(0, (e.get("campaigns") or 0) - len(names))
    where = _mk(e["where"]) + (" and %d more campaign%s" % (more, "" if more == 1 else "s") if more else "")
    return "•  \"%s\"%s%s\n      _%s · %s · %s_" % (_mk(_clip(e["excerpt"], 140)), fix, age, _mk(_clip(e["rule"], 40)), _mk(_clip(e.get("field") or "Text", 60)), where)


def messages(results, unread, now, link, weeks_of=None):
    """[(text, blocks)]: the digest, split into several Slack messages when there are many accounts. `results` are check_account's, `unread` is [{name, error}]. `weeks_of(account id, key)`
    is how many weeks an error has been listed."""
    weeks_of = weeks_of or (lambda aid, key: 1)
    bad = sorted((r for r in results if r["errors"]), key=lambda r: (-len(r["errors"]), r["account"]["name"].lower()))
    clean = [r for r in results if not r["errors"]]
    total = sum(len(r["errors"]) for r in bad)
    spelling = sum(1 for r in bad for e in r["errors"] if e["kind"] == "spelling")
    grammar = sum(1 for r in bad for e in r["errors"] if e["kind"] == "grammar")
    unsure = [r for r in clean if r["grammar"] not in ("ok", "off")]
    chunks = [bad[i:i + SECTIONS_PER_MESSAGE] for i in range(0, len(bad), SECTIONS_PER_MESSAGE)] or [[]]
    out = []
    for n, chunk in enumerate(chunks):
        suffix = " (%d of %d)" % (n + 1, len(chunks)) if len(chunks) > 1 else ""
        blocks = [{"type": "header", "text": {"type": "plain_text", "text": "Ad copy QC: weekly spelling and grammar check" + suffix}}]
        if n == 0:
            line = "%d account%s checked  ·  *%d with errors* (%d spelling, %d grammar, %d other)  ·  %d clean" % (
                len(results), "" if len(results) == 1 else "s", len(bad), spelling, grammar, total - spelling - grammar, len(clean) - len(unsure))
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": line}})
            blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "Live ads of every Google Ads and Meta account, read %s UTC. Everything listed is still in the account today." % now.strftime("%d %b %H:%M")}]})
        for r in chunk:
            a = r["account"]
            shown = sorted(r["errors"], key=_order)[:SHOWN_PER_ACCOUNT]
            rows = [_error_line(e, weeks_of(a["id"], e["key"])) for e in shown]
            more = len(r["errors"]) - len(shown)
            head = "*%s*%s: %d to fix" % (_mk(a["name"]), " (Meta)" if a["platform"] == "meta" else "", len(r["errors"]))
            tail = ("\n_...and %d more on the Ad Copy Checker page._" % more) if more > 0 else ""
            grammar_note = "\n_Grammar read did not run (%s): only the spelling and punctuation checks are shown._" % r["grammar"].split("(", 1)[-1].rstrip(")") if r["grammar"] not in ("ok", "off") else ""
            while len(rows) > 1 and len(head + "\n" + "\n".join(rows) + tail + grammar_note) > 2900:         # Slack allows 3000 characters in a section: fewer errors rather than a cut-off one
                rows.pop()
                more += 1
                tail = "\n_...and %d more on the Ad Copy Checker page._" % more
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": (head + "\n" + "\n".join(rows) + tail + grammar_note)[:2990]}})
        if n == len(chunks) - 1:
            if clean:
                names = [r["account"]["name"] for r in clean if r["grammar"] in ("ok", "off")]
                if names:
                    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _clip("Clean this week: " + ", ".join(_mk(x) for x in names), 2900)}]})
            if unsure:
                blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _clip("No spelling or punctuation errors, but the grammar read did not run: " + ", ".join(_mk(r["account"]["name"]) for r in unsure), 2900)}]})
            if unread:
                blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _clip("Could not be read, so not checked: " + "; ".join("%s (%s)" % (_mk(u["name"]), _mk(_clip(u["error"], 80))) for u in unread), 2900)}]})
            blocks.append({"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Open the Ad Copy Checker"}, "url": link}]})
        text = "Ad copy QC: %d account%s with spelling or grammar errors (%d errors)%s" % (len(bad), "" if len(bad) == 1 else "s", total, suffix)
        out.append((text, blocks))
    return out


def run(store, deliver, *, accounts, read_fn, settings=None, brand_terms=None, speller=None, proofread_fn=None, referee_fn=None, channel=DEFAULT_CHANNEL, link="", now=None, force=False, workers=WORKERS):
    """One weekly check over `accounts` ([{id, name, platform}]), posted to `channel`. Returns the run record {at, week, accounts, withErrors, errors, posted, unread, skipped?}. Sends nothing, and
    says so on the record, when this week's digest has gone out and `force` is not set."""
    from . import paid_copycheck_settings as st
    now = now or dt.datetime.now(dt.timezone.utc)
    week = week_of(now)
    record = {"at": now.isoformat(timespec="seconds"), "week": week, "accounts": len(accounts), "withErrors": 0, "errors": 0, "posted": False, "unread": [], "problems": []}
    if not force and (store.state_get(KEY) or {}).get("week") == week:
        record["skipped"] = "this week's digest has gone out"
        return record
    settings = settings or st.empty()
    speller = speller or rules.shared_speller()
    quota = {"hit": False}

    def one(a):
        if quota["hit"] and a.get("platform") != "meta":
            return a, None, "The Google Ads daily read budget was used up earlier in this run."
        try:
            return a, check_account(a, read_fn=read_fn, settings=settings, brand_terms=brand_terms or {}, speller=speller, proofread_fn=proofread_fn, now=now, referee_fn=referee_fn), None
        except gads.GadsError as e:
            if getattr(e, "kind", "") == "quota":
                quota["hit"] = True
            return a, None, str(e)[:240] or type(e).__name__
        except Exception as e:                                                       # noqa: BLE001 (one account failing never stops the rest)
            return a, None, ("%s: %s" % (type(e).__name__, e))[:240]
    results, unread = [], []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for a, res, err in pool.map(one, list(accounts)):
            if res is None:
                unread.append({"id": a["id"], "name": a["name"], "error": err})
            else:
                results.append(res)
    history = store.state_get(HISTORY_KEY) or {}
    first = {}
    for r in results:
        aid, kept = r["account"]["id"], history.get(r["account"]["id"]) or {}
        first[aid] = {e["key"]: kept.get(e["key"], week) for e in r["errors"]}              # an error keeps the week it was first listed

    def weeks_of(aid, key):
        start = (first.get(aid) or {}).get(key, week)
        try:
            y0, w0 = int(start[:4]), int(start[6:])
            y1, w1 = int(week[:4]), int(week[6:])
            return max(1, (dt.date.fromisocalendar(y1, w1, 1) - dt.date.fromisocalendar(y0, w0, 1)).days // 7 + 1)
        except ValueError:
            return 1
    record.update(withErrors=sum(1 for r in results if r["errors"]), errors=sum(len(r["errors"]) for r in results), unread=unread)
    record["problems"] = [r["account"]["name"] + ": " + r["grammar"] for r in results if r["grammar"] not in ("ok", "off")]
    if results or unread:
        sent = 0
        for text, blocks in messages(results, unread, now, link, weeks_of):
            try:
                deliver.send_slack(channel, text, blocks)
                sent += 1
            except Exception as e:                                                   # noqa: BLE001 (nothing is remembered, so the next check lists them again)
                record["problems"].append("Slack: %s" % str(e)[:200])
                break
        else:
            record["posted"] = True
            store.state_set(KEY, {"week": week, "at": record["at"], "channel": channel, "posted": sent})
            merged = dict(history)
            for r in results:
                merged[r["account"]["id"]] = first[r["account"]["id"]]
            store.state_set(HISTORY_KEY, merged)
    runs = [record] + list(store.state_get(RUNS_KEY) or [])
    store.state_set(RUNS_KEY, runs[:RUNS_KEPT])
    return record

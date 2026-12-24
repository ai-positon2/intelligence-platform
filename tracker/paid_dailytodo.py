"""Paid Marketing Agents: the daily to-do list for the account managers, posted to one Slack channel with a check box on every item.

Each weekday morning (.github/workflows/paid-daily-todo.yml) the Client Feedback Agent is asked, per account manager, what needs doing today on
their accounts. The answers go into ONE message in the channel: a section per manager, a check box per item. Ticking a box (Slack's
interactivity, the address in app.py) marks the item done; a done item is never put in a later list. An item nobody has ticked is carried into
the next day's list, so nothing is dropped by being ignored. Unticking a box puts the item back.

  KEY_ITEMS     {item id: {am, text, status "open"|"done", firstOn, doneBy, doneAt}}  (the id is made from the manager and the item's words)
  KEY_MESSAGES  {message ts: {channel, date, sections: [{am, ids}]}}                    (what each posted message shows, so a tick can rebuild it)

No network here: the agent's answers, the Slack calls and the clock are passed in.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from difflib import SequenceMatcher

DEFAULT_CHANNEL = "C05SWCJHMDF"
KEY_ITEMS = "dailytodo:items"
KEY_MESSAGES = "dailytodo:messages"
KEY_RUNS = "dailytodo:runs"
MAX_PER_AM = 8                     # Slack allows ten options in one check box group
MAX_ITEM = 150                     # an option shows 75 characters as its text and 75 more as its description
MESSAGES_KEPT = 60
RUNS_KEPT = 30
WORKERS = 4
SIGNATURE_AGE = 300


def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def item_id(am, text):
    return hashlib.sha1((norm(am) + "|" + norm(text)).encode("utf-8")).hexdigest()[:16]


def clean_item(text):
    t = re.sub(r"\s+", " ", str(text or "")).strip().lstrip("-*• ").strip()
    return (t[:MAX_ITEM - 1].rstrip() + "…") if len(t) > MAX_ITEM else t


def parse_items(answer):
    """The items in the agent's answer: a JSON object {"items": [...]} (found anywhere in the text), or a bulleted list as a fallback."""
    text = str(answer or "")
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            raw = json.loads(m.group(0)).get("items") or []
            return [t for t in (clean_item(x) for x in raw if isinstance(x, str)) if t]
        except (ValueError, AttributeError):
            pass
    return [t for t in (clean_item(x) for x in re.findall(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$", text, re.M)) if t]


def groups_from_rows(rows):
    """{account manager: [account names]} from the allocation rows (newest first; an account belongs to the first manager listed for it)."""
    seen, out = set(), {}
    for r in rows:
        am = " ".join(str(r.get("am") or "").split())
        acct = " ".join(str(r.get("account") or "").split())
        if not am or not acct or norm(acct) in seen:
            continue
        seen.add(norm(acct))
        out.setdefault(am, []).append(acct)
    return {am: sorted(a, key=str.lower) for am, a in sorted(out.items(), key=lambda kv: kv[0].lower())}


def prompt_for(am, accounts, done_texts, today, *, window="the last three days", listed=None):
    on_list = ("\n\nThese are already on the list, do not list them again or anything meaning the same:\n- " + "\n- ".join(listed[:60])) if listed else ""
    done = ("\n\nThese were already done, do not list them again or anything meaning the same:\n- " + "\n- ".join(done_texts[:40])) if done_texts else ""
    return (
        "Today is %s. You are preparing the daily to-do list for the account manager %s, who manages these accounts: %s.\n\n"
        "Search Slack, the meeting notes, email and the budget snapshot for %s and list the things this person needs to DO today "
        "on those accounts: follow-ups promised on calls, client requests waiting for an answer, changes agreed but not made yet, budget or pacing "
        "problems that need action. Only include something a source actually says; never invent or pad. Fewer than %d items is fine, and an empty "
        "list is right when nothing needs doing.\n\n"
        "A task goes in the list only when it is directed at %s: they were asked to do it, promised it, or it is theirs because they manage the account. "
        "Do not list work that someone else (a teammate, the client, a vendor) has to do. When a teammate or anyone else changed or did something on "
        "these accounts that %s should know about, list it as a review instead, starting the sentence after the account name with \"Review:\" and "
        "naming who did it, for example \"Monster Transmission: Review: Todd changed the daily budget, please check it\". "
        "Put the tasks first and the reviews after them, and never use a review for work this person must do themselves.\n\n"
        "Each item is ONE short sentence of at most 110 characters that starts with the account name, then a colon, and says what to do; "
        "when it mentions a CPL or CPA, give the current value and the target (\"CPL $52 vs $45 target\"); "
        "leave out the dates, amounts and background unless they are the point, and never end a sentence with an ellipsis. Reply with ONLY this JSON and nothing else: "
        '{"items": ["...", "..."]}%s' % (today, am, "; ".join(accounts), window, MAX_PER_AM + 1, am, am, done + on_list)
    )


# ── State ───────────────────────────────────────────────────────────────────

def _items(store):
    return dict(store.state_get(KEY_ITEMS) or {})


KEY_LOCK = "dailytodo:items-lock"


@contextmanager
def _locked(store, wait=3.0):
    """Holds a short lock while the items are read, changed and saved, so a tick and the daily run (or two ticks) cannot write over each other. The items
    are one stored value, so without this the later write silently undoes the earlier one. Waits up to `wait` seconds, then goes ahead anyway: a tick that
    is applied is better than one that is dropped."""
    end, got = time.monotonic() + wait, False
    while True:
        got = store.claim(KEY_LOCK, 15)
        if got or time.monotonic() >= end:
            break
        time.sleep(0.1)
    try:
        yield
    finally:
        if got:
            store.release(KEY_LOCK)


def _absorb_ticks(store, items, snapshot):
    """Copies into `items` any status that was changed in the store (a tick, an untick) since `snapshot` was taken. A run holds its own copy of the items
    for as long as the agent takes, and writes it back at the end; without this it would write the old statuses over ticks made in the meantime."""
    for k, v in _items(store).items():
        if k in items and k in snapshot and v.get("status") != snapshot[k]:
            items[k].update(status=v.get("status"), doneBy=v.get("doneBy", ""), doneAt=v.get("doneAt", ""))
            snapshot[k] = v.get("status")


def done_texts(items, am):
    return [v["text"] for v in items.values() if v["am"] == am and v["status"] == "done"][-40:]


def is_review(text):
    """Whether an item is a review ("Account: Review: Todd changed the budget, please check it") and not a task."""
    return bool(re.match(r"^[^:]{1,80}:\s*review\s*:", str(text or ""), re.I))


SAME_RATIO = 0.8                   # two item texts this alike (or one inside the other) are the same task worded twice
DONE_WINDOW_DAYS = 45


def same_task(a, b):
    """Whether two item texts say the same thing: the agent words an open task a little differently from one day to the next, and a new wording is a new id."""
    a, b = norm(a), norm(b)
    if not a or not b or sorted(re.findall(r"\d+", a)) != sorted(re.findall(r"\d+", b)):
        return False                                                                # different numbers (invoice 1234, item 2) are different tasks
    if a == b or (min(len(a), len(b)) >= 25 and (a in b or b in a)):
        return True
    return SequenceMatcher(None, a, b).ratio() >= SAME_RATIO


def _recent(v, today):
    day = (v.get("doneAt") or v.get("firstOn") or "")[:10]
    try:
        return (dt.date.fromisoformat(today) - dt.date.fromisoformat(day)).days <= DONE_WINDOW_DAYS
    except ValueError:
        return True


def plan(items, am, fresh, today):
    """The ids that go in `am`'s list today: items still open (oldest first), then the new ones that were never done or listed. Adds the new ones
    to `items`. Returns the ids, at most MAX_PER_AM."""
    keep = [k for k, v in items.items() if v["am"] == am and v["status"] == "open"]
    for text in fresh:
        k = item_id(am, text)
        if k in items:
            continue                                                                # done already, or already open (and in `keep`)
        if any(v["am"] == am and v["status"] in ("open", "done") and (v["status"] == "open" or _recent(v, today)) and same_task(v["text"], text)
               for v in items.values()):
            continue                                                                # the same task in other words: done already, or already listed
        items[k] = {"am": am, "text": text, "status": "open", "firstOn": today, "doneBy": "", "doneAt": ""}
        keep.append(k)
    keep.sort(key=lambda k: (is_review(items[k]["text"]), items[k]["firstOn"]))                  # the tasks first, the reviews after them
    return keep[:MAX_PER_AM]


# ── The message ─────────────────────────────────────────────────────────────

def _assigned(first_on, today):
    """"assigned 17 Nov" with how long ago it was ("today", "yesterday", "3 days ago"), so an overdue item can be spotted."""
    try:
        d = dt.date.fromisoformat(first_on)
        n = (dt.date.fromisoformat(today) - d).days if today else 0
    except ValueError:
        return ""
    ago = "today" if n <= 0 else "yesterday" if n == 1 else "%d days ago" % n
    return "assigned %d %s (%s)" % (d.day, d.strftime("%b"), ago)


def _option(items, k, today=None):
    """A check box option: the item's words on the first line, and on the second the rest of a long item (split between words, never inside one)
    and the date it was first assigned."""
    t = items[k]["text"]
    stamp = _assigned(items[k].get("firstOn", ""), today)
    if len(t) <= 75:
        head, rest = t, ""
    else:
        cut = t.rfind(" ", 0, 76)
        cut = cut if cut > 30 else 75
        head, rest = t[:cut].rstrip(), t[cut:].strip()
    room = 75 - (len(stamp) + 3 if stamp else 0)
    if len(rest) > room:
        rest = rest[:max(room - 1, 1)].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    line = " · ".join(x for x in (rest, stamp) if x)
    o = {"text": {"type": "mrkdwn", "text": head}, "value": k}
    if line:
        o["description"] = {"type": "mrkdwn", "text": line}
    return o


def _mention(am, people):
    sid = people.get(am) or next((v for k, v in people.items() if k.lower() == am.lower()), "")
    return "<@%s>" % sid if sid and re.match(r"^[UW][A-Z0-9]{6,20}$", sid) else "*%s*" % am


def build_blocks(sections, items, people, date_label, today=None):
    """Slack blocks for a message's sections ([{am, ids}]): a header, then per manager a name line and a check box group (done items ticked)."""
    n = sum(len(s["ids"]) for s in sections)
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": "Today's to-do list"}},
              {"type": "context", "elements": [{"type": "mrkdwn", "text": "%s · %d item%s · tick an item when it is done and it will not be listed again" % (
                  date_label, n, "" if n == 1 else "s")}]}]
    for i, s in enumerate(sections):
        ids = [k for k in s["ids"] if k in items]
        if not ids:
            continue
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": _mention(s["am"], people)}})
        box = {"type": "checkboxes", "action_id": "todo_check", "options": [_option(items, k, today) for k in ids]}
        ticked = [_option(items, k, today) for k in ids if items[k]["status"] == "done"]
        if ticked:
            box["initial_options"] = ticked
        blocks.append({"type": "actions", "block_id": "todo_%d" % i, "elements": [box]})
    return blocks


def summary_text(sections):
    return "Today's to-do list: %d item%s" % (sum(len(s["ids"]) for s in sections), "" if sum(len(s["ids"]) for s in sections) == 1 else "s")


# ── The daily run ───────────────────────────────────────────────────────────

SEND_FROM = (3, 30)                # 03:30 UTC = 09:00 IST
SEND_UNTIL_HOUR = 12               # a list that could not go out by 12:00 UTC (17:30 IST) waits for the next weekday


def due(store, now):
    """Whether today's list should go out now: a weekday, from 09:00 IST to 12:00 UTC, and no run recorded yet today. `now` is a UTC datetime."""
    if now.weekday() > 4 or (now.hour, now.minute) < SEND_FROM or now.hour >= SEND_UNTIL_HOUR:
        return False
    today = now.date().isoformat()
    return not any(str(r.get("at") or "")[:10] == today for r in (store.state_get(KEY_RUNS) or []))


def run(store, deliver, *, groups, people, ask, channel=DEFAULT_CHANNEL, now=None, skip=None, owner=None, note=None):
    """Ask for each manager's items, post one message. `ask(am, accounts, done_texts)` returns the agent's answer text. `skip(text)` says an item is about
    an account that is not managed any more: such an item is never listed, and one still open from an earlier day is retired. `owner(text)` names the manager
    an item belongs to when its account is fixed to one (or None): the item goes to that manager's list, and one still open under someone else moves to them.
    Returns the run record."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date().isoformat()
    items = _items(store)
    skip = skip or (lambda text: False)
    retired = [v for v in items.values() if v["status"] == "open" and skip(v["text"])]
    for v in retired:
        v["status"] = "removed"
    owner = owner or (lambda text, am=None: None)
    moved = False
    for k, v in list(items.items()):                                                # an open item moves to the manager its account belongs to
        who = owner(v["text"], v["am"]) if v["status"] == "open" else None
        if who and who != v["am"]:
            del items[k]
            items.setdefault(item_id(who, v["text"]), dict(v, am=who))
            moved = True
    if retired or moved:
        with _locked(store):
            store.state_set(KEY_ITEMS, items)
    snapshot = {k: v["status"] for k, v in items.items()}                          # to tell, at the end, which statuses someone changed while the agent worked
    record = {"at": now.isoformat(), "managers": len(groups), "items": 0, "posted": False, "errors": []}

    def one(am):
        try:
            return am, [t for t in parse_items(ask(am, groups[am], done_texts(items, am))) if not skip(t)], None
        except Exception as e:                                                      # noqa: BLE001 (one manager's failure never stops the rest)
            return am, [], "%s: %s" % (am, str(e)[:160])
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        answers = list(ex.map(one, list(groups)))
    _absorb_ticks(store, items, snapshot)                                           # ticks made during the agent's minutes: those items are done, do not list them
    sections = []
    fresh_by = {am: [] for am in groups}
    for am, fresh, err in answers:
        if err:
            record["errors"].append(err)
        for text in fresh:
            fresh_by.setdefault(owner(text, am) or am, []).append(text)                 # an item about an account that is someone else's goes to them
    for v in items.values():
        if v["status"] == "open":
            fresh_by.setdefault(v["am"], [])                                        # a manager with only carried-over items still gets a list
    for am, fresh in fresh_by.items():
        ids = plan(items, am, fresh, today)
        if ids:
            sections.append({"am": am, "ids": ids})
    record["items"] = sum(len(s["ids"]) for s in sections)
    if sections:
        label = now.strftime("%a %d %b %Y")
        try:
            blocks = build_blocks(sections, items, people, label, today)
            if note:                                                                # why this list is here and not in the canvas
                blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": str(note)[:300]}]})
            ts = deliver.post_message(channel, summary_text(sections), blocks)
        except Exception as e:                                                      # noqa: BLE001 (nothing is remembered, so the next run lists them again)
            record["errors"].append("Slack: %s" % str(e)[:200])
        else:
            record["posted"] = True
            with _locked(store):
                _absorb_ticks(store, items, snapshot)                               # and any made while the message was being posted
                store.state_set(KEY_ITEMS, items)
            msgs = dict(store.state_get(KEY_MESSAGES) or {})
            msgs[ts] = {"channel": channel, "date": today, "label": label, "sections": sections}
            store.state_set(KEY_MESSAGES, dict(sorted(msgs.items())[-MESSAGES_KEPT:]))
    runs = [record] + list(store.state_get(KEY_RUNS) or [])
    store.state_set(KEY_RUNS, runs[:RUNS_KEPT])
    return record


# ── A tick in Slack ─────────────────────────────────────────────────────────

class BadSignature(ValueError):
    pass


def verify_signature(secret, timestamp, body, signature, now=None):
    """Slack's request signature (v0), or BadSignature. `body` is the raw request body."""
    if not secret:
        raise BadSignature("SLACK_SIGNING_SECRET is not set.")
    try:
        age = abs((now if now is not None else time.time()) - int(timestamp))
    except (TypeError, ValueError):
        raise BadSignature("No timestamp.")
    if age > SIGNATURE_AGE:
        raise BadSignature("Stale request.")
    want = "v0=" + hmac.new(secret.encode("utf-8"), ("v0:%s:" % timestamp).encode("utf-8") + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, str(signature or "")):
        raise BadSignature("Bad signature.")


def _shown_ticked(payload, block_id):
    """The item ids that were ticked in this check box group when the person clicked: Slack sends the message as it holds it with the click. None when
    the click does not carry the message."""
    blocks = (payload.get("message") or {}).get("blocks")
    if not isinstance(blocks, list):
        return None
    for b in blocks:
        if b.get("block_id") == block_id:
            return {o.get("value") for e in b.get("elements") or [] if e.get("action_id") == "todo_check" for o in e.get("initial_options") or []}
    return None


def handle_action(store, deliver, payload, people, now=None):
    """Apply a check box tick or untick from Slack's interactivity payload and redraw the message. Returns the number of items changed.

    Only what the click changed is applied: the boxes that differ between how the group looked before the click and which boxes it holds now. The same open
    item is listed in every day's message until it is done, so an older message can show an item empty that was ticked in a newer one; a click on any other
    box there sends a selection without it, and reading that as "untick it" put finished items back in the list. When the click does not carry the message
    (so what the person saw is unknown), a tick is applied and an untick is not."""
    now = now or dt.datetime.now(dt.timezone.utc)
    act = next((a for a in payload.get("actions") or [] if a.get("action_id") == "todo_check"), None)
    ts = (payload.get("message") or {}).get("ts") or (payload.get("container") or {}).get("message_ts")
    msgs = store.state_get(KEY_MESSAGES) or {}
    msg = msgs.get(ts)
    if not act or not msg:
        return 0
    try:
        index = int(str(act.get("block_id") or "").split("_")[-1])
        shown = msg["sections"][index]["ids"]
    except (ValueError, IndexError):
        return 0
    ticked = {o.get("value") for o in act.get("selected_options") or []}
    before = _shown_ticked(payload, act.get("block_id"))
    who = (payload.get("user") or {}).get("id") or ""
    changed, touched = 0, set()
    with _locked(store):
        items = _items(store)
        for k in shown:
            if k not in items:
                continue
            if k in ticked and (before is None or k not in before):
                want = "done"
            elif k not in ticked and before is not None and k in before:
                want = "open"
            else:
                continue                                                            # this click did not touch the box
            if items[k]["status"] != want:
                items[k].update(status=want, doneBy=who if want == "done" else "", doneAt=now.isoformat() if want == "done" else "")
                changed += 1
                touched.add(k)
        if changed:
            store.state_set(KEY_ITEMS, items)
    if changed:
        deliver.update_message(msg["channel"], ts, summary_text(msg["sections"]), build_blocks(msg["sections"], items, people, msg["label"], msg.get("date")))
        for other, m in msgs.items():                                               # every other message that lists the item shows it ticked too, not only this one
            if other != ts and any(k in touched for sec in m.get("sections") or [] for k in sec.get("ids") or []):
                try:
                    deliver.update_message(m["channel"], other, summary_text(m["sections"]), build_blocks(m["sections"], items, people, m["label"], m.get("date")))
                except Exception:                                                   # noqa: BLE001 (an old message that cannot be redrawn must not fail the tick)
                    pass
    return changed

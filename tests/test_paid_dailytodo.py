"""The daily to-do list: items, the message, a tick in Slack, the routes. No network."""
import datetime as dt
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

import app as app_module
from tracker import paid_dailytodo as t

NOW = dt.datetime(2026, 11, 18, 3, 30, tzinfo=dt.timezone.utc)


class Store:
    def __init__(self):
        self.d = {}

    def state_get(self, k):                                                            # like the real store (JSON in Postgres): every read is its own copy
        return json.loads(self.d[k]) if k in self.d else None

    def state_set(self, k, v):
        self.d[k] = json.dumps(v)

    def claim(self, k, s):
        return True

    def release(self, k):
        pass


class Deliver:
    n = 0

    def __init__(self, fail=False):
        self.posted, self.updated, self.fail = [], [], fail

    def post_message(self, channel, text, blocks):
        if self.fail:
            raise RuntimeError("not_in_channel")
        self.posted.append((channel, text, blocks))
        Deliver.n += 1
        return "1700000000.%06d" % Deliver.n

    def update_message(self, channel, ts, text, blocks):
        self.updated.append((channel, ts, text, blocks))


GROUPS = {"Siddesh": ["Monster Transmission", "D&J"], "Divith": ["OIA"]}
PEOPLE = {"Siddesh": "U0SIDDESH1"}
TWO = '{"items": ["D&J: reply to the invoice", "Monster: add stock feed"]}'


def asker(answers):
    return lambda am, accounts, done: answers.get(am, '{"items": []}')


def tick(ts, values, block="todo_0", blocks=None):
    """A Slack click payload. Real ones carry the message as Slack holds it (`blocks`), which is what the box looked like to the person."""
    message = {"ts": ts} if blocks is None else {"ts": ts, "blocks": blocks}
    return {"actions": [{"action_id": "todo_check", "block_id": block, "selected_options": [{"value": v} for v in values]}], "message": message, "user": {"id": "U0SIDDESH1"}}


def test_items_are_read_from_the_agents_json_or_a_bullet_list():
    assert t.parse_items('Here you go: {"items": ["OIA: send the report", " ", 5]}') == ["OIA: send the report"]
    assert t.parse_items("- OIA: send the report\n2. D&J: call back") == ["OIA: send the report", "D&J: call back"]
    assert t.parse_items("nothing") == []


def test_the_managers_come_from_the_allocations_newest_row_first():
    rows = [{"account": "OIA", "am": "Divith"}, {"account": "oia", "am": "Old"}, {"account": "D&J", "am": " Siddesh "}, {"account": "", "am": "x"}]
    assert t.groups_from_rows(rows) == {"Divith": ["OIA"], "Siddesh": ["D&J"]}


def test_one_message_with_a_check_box_per_item_and_a_name_line_per_manager():
    s, d = Store(), Deliver()
    rec = t.run(s, d, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": TWO}), now=NOW)
    assert rec["posted"] and rec["items"] == 2 and rec["errors"] == [] and len(d.posted) == 1
    channel, text, blocks = d.posted[0]
    assert channel == t.DEFAULT_CHANNEL == "C05SWCJHMDF" and text == "Today's to-do list: 2 items"
    assert blocks[2]["text"]["text"] == "<@U0SIDDESH1>" and blocks[3]["elements"][0]["type"] == "checkboxes" and len(blocks[3]["elements"][0]["options"]) == 2
    assert "initial_options" not in blocks[3]["elements"][0] and len(blocks) == 4          # Divith has nothing today, so no section for them


def test_a_ticked_item_is_done_redrawn_ticked_and_never_listed_again_while_an_open_one_is_carried_over():
    s, d = Store(), Deliver()
    t.run(s, d, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": TWO}), now=NOW)
    ts = next(iter(s.state_get(t.KEY_MESSAGES)))
    opts = d.posted[0][2][3]["elements"][0]["options"]
    first = opts[0]["value"]
    assert t.handle_action(s, d, tick(ts, [first]), PEOPLE, now=NOW) == 1
    redrawn = d.updated[0][3][3]["elements"][0]
    assert [o["value"] for o in redrawn["initial_options"]] == [first]
    assert s.state_get(t.KEY_ITEMS)[first]["status"] == "done" and s.state_get(t.KEY_ITEMS)[first]["doneBy"] == "U0SIDDESH1"
    assert t.handle_action(s, d, tick(ts, [first]), PEOPLE, now=NOW) == 0                    # the same tick again changes nothing
    d2 = Deliver()
    again = '{"items": ["D&J: reply to the invoice", "D&J: send the weekly report"]}'
    t.run(s, d2, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": again}), now=NOW + dt.timedelta(days=1))
    texts = [o["text"]["text"] for o in d2.posted[0][2][3]["elements"][0]["options"]]
    assert texts == ["Monster: add stock feed", "D&J: send the weekly report"]                # the done one is gone, the open one carried, the new one added
    notes = [o["description"]["text"] for o in d2.posted[0][2][3]["elements"][0]["options"]]
    assert notes == ["assigned 18 Nov (yesterday)", "assigned 19 Nov (today)"]                   # the carried item shows when it was first assigned
    assert t.handle_action(s, d, tick(ts, [], blocks=d.updated[0][3]), PEOPLE, now=NOW) == 1 and s.state_get(t.KEY_ITEMS)[first]["status"] == "open"   # unticking puts it back


def _two_days(ask_second=None):
    """Day one lists two items; day two (nothing new) lists the same two again, carried over. Returns the store, both Delivers, both message ids and the item ids."""
    s, d1, d2 = Store(), Deliver(), Deliver()
    t.run(s, d1, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": TWO}), now=NOW)
    ts1 = next(iter(s.state_get(t.KEY_MESSAGES)))
    a, b = [o["value"] for o in d1.posted[0][2][3]["elements"][0]["options"]]
    return s, d1, d2, ts1, a, b


def test_a_tick_in_an_old_message_does_not_undo_an_item_ticked_in_a_newer_one():
    s, d1, d2, ts1, a, b = _two_days()
    t.run(s, d2, groups=GROUPS, people=PEOPLE, ask=asker({}), now=NOW + dt.timedelta(days=1))              # the same two items, carried over
    ts2 = next(k for k in s.state_get(t.KEY_MESSAGES) if k != ts1)
    later = NOW + dt.timedelta(days=1, hours=1)
    assert t.handle_action(s, d2, tick(ts2, [a], blocks=d2.posted[0][2]), PEOPLE, now=later) == 1          # a is ticked in today's message
    # yesterday's message still shows a as empty; ticking b there sends only [b]
    assert t.handle_action(s, d1, tick(ts1, [b], blocks=d1.posted[0][2]), PEOPLE, now=later) == 1
    items = s.state_get(t.KEY_ITEMS)
    assert items[a]["status"] == "done" and items[b]["status"] == "done"                                   # a stays done
    assert len(d1.updated[-1][3][3]["elements"][0]["initial_options"]) == 2                                  # the redraw shows both ticked now
    assert t.handle_action(s, d1, tick(ts1, [a], blocks=d1.updated[-1][3]), PEOPLE, now=later) == 1          # unticking b there still works
    assert s.state_get(t.KEY_ITEMS)[a]["status"] == "done" and s.state_get(t.KEY_ITEMS)[b]["status"] == "open"


def test_a_click_without_the_message_attached_only_ticks_and_never_unticks():
    s, d1, d2, ts1, a, b = _two_days()
    assert t.handle_action(s, d1, tick(ts1, [a]), PEOPLE, now=NOW) == 1
    assert t.handle_action(s, d1, tick(ts1, [b]), PEOPLE, now=NOW) == 1                                      # a is not in this click, but it is not undone
    assert [s.state_get(t.KEY_ITEMS)[k]["status"] for k in (a, b)] == ["done", "done"]


def test_a_tick_made_while_the_next_list_is_being_prepared_is_not_lost():
    s, d1, d2, ts1, a, b = _two_days()

    def ask(am, accounts, done):                                                       # the agent takes minutes; someone ticks yesterday's item meanwhile
        if am == "Siddesh":
            t.handle_action(s, d1, tick(ts1, [a], blocks=d1.posted[0][2]), PEOPLE, now=NOW)
        return '{"items": []}'
    t.run(s, d2, groups=GROUPS, people=PEOPLE, ask=ask, now=NOW + dt.timedelta(days=1))
    assert s.state_get(t.KEY_ITEMS)[a]["status"] == "done"                                      # the run did not write its older copy over the tick
    assert [o["value"] for o in d2.posted[0][2][3]["elements"][0]["options"]] == [b]            # and today's list does not show it


def test_a_failed_post_is_not_remembered_and_one_managers_failure_does_not_stop_the_rest():
    s, d = Store(), Deliver(fail=True)
    rec = t.run(s, d, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": '{"items": ["D&J: x"]}'}), now=NOW)
    assert not rec["posted"] and rec["errors"][0].startswith("Slack: not_in_channel") and s.state_get(t.KEY_ITEMS) is None

    def ask(am, accounts, done):
        if am == "Divith":
            raise RuntimeError("model down")
        return '{"items": ["D&J: x"]}'
    rec = t.run(Store(), Deliver(), groups=GROUPS, people=PEOPLE, ask=ask, now=NOW)
    assert rec["posted"] and rec["items"] == 1 and rec["errors"] == ["Divith: model down"]


def test_long_items_use_the_description_and_a_manager_gets_at_most_eight():
    s, d = Store(), Deliver()
    long = "OIA: " + "word " * 40
    many = json.dumps({"items": ["OIA: item %d" % i for i in range(12)]})
    t.run(s, d, groups={"Divith": ["OIA"]}, people={}, ask=asker({"Divith": many}), now=NOW)
    assert len(d.posted[0][2][3]["elements"][0]["options"]) == 8 and d.posted[0][2][2]["text"]["text"] == "*Divith*"
    items = {}
    ids = t.plan(items, "Divith", [t.clean_item(long)], "2026-11-18")
    o = t._option(items, ids[0])
    assert o["text"]["text"].endswith("word") and len(o["text"]["text"]) <= 75 and len(o["description"]["text"]) <= 75 and len(items[ids[0]]["text"]) <= t.MAX_ITEM
    words = ("McHale Landscaping: Add the new ad text from last week into the search campaigns before today's weekly client call, as promised")
    split = t._option({"x": {"text": words}}, "x")
    assert (split["text"]["text"] + " " + split["description"]["text"]).startswith(words[:len(split["text"]["text"])]) and len(split["description"]["text"]) <= 75


def test_slacks_signature_is_checked():
    body, ts = b"payload=%7B%7D", str(int(time.time()))
    sig = "v0=" + hmac.new(b"sek", ("v0:%s:" % ts).encode() + body, hashlib.sha256).hexdigest()
    t.verify_signature("sek", ts, body, sig)
    for args in (("sek", ts, body, "v0=bad"), ("", ts, body, sig), ("sek", str(int(ts) - 4000), body, sig), ("sek", "x", body, sig)):
        with pytest.raises(t.BadSignature):
            t.verify_signature(*args)


@pytest.fixture
def store(monkeypatch):
    s = Store()
    monkeypatch.setattr(app_module, "_mon_store", lambda: s)
    return s


def test_the_slack_address_refuses_an_unsigned_call_and_applies_a_signed_tick(monkeypatch, store):
    from tracker import market_radar_deliver as real
    d = Deliver()
    monkeypatch.setattr(real, "update_message", d.update_message)
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "sek")
    monkeypatch.setattr(app_module, "_am_people", lambda: PEOPLE)
    c = app_module.app.test_client()
    assert c.post("/p2/paid-marketing/api/dailytodo/slack", data={"payload": "{}"}).status_code == 403
    t.run(store, Deliver(), groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": '{"items": ["D&J: reply"]}'}), now=NOW)
    k = next(iter(store.state_get(t.KEY_ITEMS)))
    body = urlencode({"payload": json.dumps(tick(next(iter(store.state_get(t.KEY_MESSAGES))), [k]))}).encode()
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(b"sek", ("v0:%s:" % ts).encode() + body, hashlib.sha256).hexdigest()
    r = c.post("/p2/paid-marketing/api/dailytodo/slack", data=body, content_type="application/x-www-form-urlencoded",
               headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig})
    assert r.status_code == 200 and store.state_get(t.KEY_ITEMS)[k]["status"] == "done" and len(d.updated) == 1


def test_the_scheduled_address_needs_the_monitors_secret(monkeypatch, store):
    ran = []
    monkeypatch.setattr(app_module, "_mon_spawn", lambda fn: ran.append(fn))
    monkeypatch.setenv("MONITOR_ALERT_SECRET", "shh")
    c = app_module.app.test_client()
    assert c.post("/p2/paid-marketing/api/dailytodo/scheduled").status_code == 403 and ran == []
    assert c.post("/p2/paid-marketing/api/dailytodo/scheduled", headers={"X-Monitor-Secret": "shh"}).status_code == 202 and len(ran) == 1


def test_the_list_is_due_on_weekdays_from_nine_ist_until_noon_utc_and_only_once_a_day():
    s = Store()
    at = lambda d, h, m: dt.datetime(2026, 11, d, h, m, tzinfo=dt.timezone.utc)      # noqa: E731 (18 Nov 2026 is a Wednesday)
    assert t.due(s, at(18, 3, 30)) and t.due(s, at(18, 11, 59))
    assert not t.due(s, at(18, 3, 29)) and not t.due(s, at(18, 12, 0))               # too early, too late
    assert not t.due(s, at(21, 5, 0)) and not t.due(s, at(22, 5, 0))                 # Saturday, Sunday
    s.state_set(t.KEY_RUNS, [{"at": at(18, 3, 31).isoformat()}])
    assert not t.due(s, at(18, 5, 0)) and t.due(s, at(19, 3, 30))                    # sent today, due again tomorrow


def test_a_run_started_twice_in_a_day_sends_once_unless_forced(monkeypatch, store):
    ran = []
    monkeypatch.setenv("TODO_USE_CANVAS", "0")                                       # this is the chat list; the canvas has its own tests
    monkeypatch.setattr(t, "due", lambda s, now: not ran)
    monkeypatch.setattr(app_module, "_am_rows", lambda: ([], "", ""))
    monkeypatch.setattr(t, "run", lambda *a, **k: ran.append(1))
    monkeypatch.setattr("tracker.paid_feedback.default_client", lambda: None)
    app_module._todo_run("platform timer")
    app_module._todo_run("platform timer")
    assert len(ran) == 1
    app_module._todo_run("schedule", True)
    assert len(ran) == 2


def test_nothing_about_riccobene_is_listed_and_an_open_item_from_before_is_retired():
    from tracker import paid_am
    s, d = Store(), Deliver()
    old = "Myrtle Beach (de novo): Check pacing"
    s.state_set(t.KEY_ITEMS, {t.item_id("Siddesh", old): {"am": "Siddesh", "text": old, "status": "open", "firstOn": "2026-11-18", "doneBy": "", "doneAt": ""}})
    skip = lambda x: paid_am.mentions_dropped(x, ["Benson Dental"])                  # noqa: E731
    ans = '{"items": ["D&J: reply to the invoice", "Riccobene: fix the budget", "Benson Dental: call", "Monster Transmission: add the feed"]}'
    t.run(s, d, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": ans}), now=NOW, skip=skip)
    text = json.dumps(d.posted[0][2])
    assert "Myrtle" not in text and "Riccobene" not in text and "Benson" not in text and "D&amp;J" in text or "D&J" in text
    assert s.state_get(t.KEY_ITEMS)[t.item_id("Siddesh", old)]["status"] == "removed"
    assert paid_am.dropped_names([{"account": "Hampstead", "client": "Riccobene"}, {"account": "OIA", "client": "OIA"}]) == ["Hampstead", "Riccobene"]


def test_accounts_no_longer_managed_are_dropped_and_two_clients_go_to_ebin():
    from tracker import paid_am
    rows = [{"account": "Riccobene", "client": "Riccobene", "am": "Divith"}, {"account": "Great Lakes Dental", "client": "x", "am": "A"},
            {"account": "Daniel I. Shapiro, M.D.", "client": "y", "am": "A"}, {"account": "Dental Care Associates", "client": "z", "am": "A"},
            {"account": "Eventgroove 1", "client": "Eventgroove", "am": "Siddesh"}, {"account": "Burn Out Brands", "client": "Burn Out", "am": "Siddesh"},
            {"account": "OIA", "client": "OIA", "am": "Divith"}]
    assert t.groups_from_rows(paid_am.adjust(rows)) == {"Divith": ["OIA"], "Ebin V Edison": ["Burn Out Brands", "Eventgroove 1"]}


def test_the_prompt_asks_for_tasks_directed_at_the_manager_and_other_peoples_work_as_reviews():
    text = t.prompt_for("Siddesh", ["D&J"], [], "2026-11-19")
    assert "directed at Siddesh" in text and "Review:" in text and "Todd changed" in text
    assert "%s" not in text and "%d" not in text


def test_reviews_are_told_apart_and_listed_after_the_tasks():
    assert t.is_review("D&J: Review: Todd changed the budget, please check it") and t.is_review("D&J: review : x")
    assert not t.is_review("D&J: reply to the invoice") and not t.is_review("D&J: Check the review of the ads")
    items = {}
    ids = t.plan(items, "Siddesh", ["D&J: Review: Todd changed the budget", "D&J: reply to the invoice"], "2026-11-18")
    items[ids[0]]["firstOn"] = "2026-11-10"                                          # even an older review comes after a newer task
    assert [items[k]["text"] for k in t.plan(items, "Siddesh", [], "2026-11-19")][0] == "D&J: reply to the invoice"


def test_eventgroove_and_burn_out_items_go_to_ebin_even_when_they_were_open_under_siddesh_or_found_for_him():
    from tracker import paid_am
    s, d = Store(), Deliver()
    old = "Eventgroove: Review pacing on the US account"
    s.state_set(t.KEY_ITEMS, {t.item_id("Siddesh", old): {"am": "Siddesh", "text": old, "status": "open", "firstOn": "2026-11-18", "doneBy": "", "doneAt": ""}})
    ans = '{"items": ["D&J: reply to the invoice", "Burn Out: send the new creative", "Monster: add stock feed"]}'
    t.run(s, d, groups={"Siddesh": ["D&J"], "Ebin V Edison": ["Eventgroove"]}, people=PEOPLE, ask=asker({"Siddesh": ans}), now=NOW, owner=paid_am.owner_of)
    items = s.state_get(t.KEY_ITEMS)
    mine = {v["text"]: v["am"] for v in items.values()}
    assert mine[old] == "Ebin V Edison" and mine["Burn Out: send the new creative"] == "Ebin V Edison"
    assert mine["D&J: reply to the invoice"] == "Ebin V Edison" and mine["Monster: add stock feed"] == "Ebin V Edison"   # everything under Siddesh is Ebin's
    assert not any(v["am"] == "Siddesh" and v["status"] == "open" for v in items.values())
    assert old in json.dumps(d.posted[0][2]) and items[t.item_id("Ebin V Edison", old)]["firstOn"] == "2026-11-18"   # keeps the day it was first assigned
    assert paid_am.owner_of("Monster Transmission: x") is None and paid_am.owner_of("Monster Transmission: x", "Siddesh SB") == "Ebin V Edison" and paid_am.owner_of("Burnout: x") == "Ebin V Edison"


def test_siddesh_accounts_and_open_items_all_move_to_ebin():
    from tracker import paid_am
    rows = [{"account": "D&J", "client": "BD", "am": "Siddesh SB"}, {"account": "OIA", "am": "Divith"}]
    assert t.groups_from_rows(paid_am.adjust(rows)) == {"Ebin V Edison": ["D&J"], "Divith": ["OIA"]}
    s, d = Store(), Deliver()
    old = "BD Diesel: Take the already-built YouTube remarketing campaign live."
    s.state_set(t.KEY_ITEMS, {t.item_id("Siddesh SB", old): {"am": "Siddesh SB", "text": old, "status": "open", "firstOn": "2026-11-18", "doneBy": "", "doneAt": ""}})
    t.run(s, d, groups={"Ebin V Edison": ["D&J"]}, people=PEOPLE, ask=asker({"Ebin V Edison": '{"items": []}'}), now=NOW, owner=paid_am.owner_of)
    items = s.state_get(t.KEY_ITEMS)
    assert items[t.item_id("Ebin V Edison", old)]["am"] == "Ebin V Edison" and t.item_id("Siddesh SB", old) not in items


def test_a_task_the_agent_words_differently_is_not_listed_again_when_it_is_done_or_already_open():
    s, d1, d2, ts1, a, b = _two_days()
    items = s.state_get(t.KEY_ITEMS)
    open_text, done_text = items[a]["text"], items[b]["text"]
    t.handle_action(s, d1, tick(ts1, [b], blocks=d1.posted[0][2]), PEOPLE, now=NOW)                         # b is done
    again = json.dumps({"items": [done_text.replace("send", "please send") + ".", open_text + " today", "Monster: a task that is really new"]})
    t.run(s, d2, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": again}), now=NOW + dt.timedelta(days=1))
    texts = [o["text"]["text"] for o in d2.posted[0][2][3]["elements"][0]["options"]]
    assert texts == [open_text, "Monster: a task that is really new"]                                      # no second b, no second a, the new one is added


def test_a_tick_redraws_every_message_that_lists_the_item_not_only_the_one_clicked():
    s, d1, d2, ts1, a, b = _two_days()
    t.run(s, d2, groups=GROUPS, people=PEOPLE, ask=asker({}), now=NOW + dt.timedelta(days=1))
    ts2 = next(k for k in s.state_get(t.KEY_MESSAGES) if k != ts1)
    later = NOW + dt.timedelta(days=1, hours=1)
    assert t.handle_action(s, d2, tick(ts2, [a], blocks=d2.posted[0][2]), PEOPLE, now=later) == 1
    redrawn = {u[1]: u[3] for u in d2.updated}
    assert set(redrawn) == {ts1, ts2}                                                                       # yesterday's message was redrawn as well
    assert [o["value"] for o in redrawn[ts1][3]["elements"][0]["initial_options"]] == [a]


def test_a_note_says_why_the_list_is_in_the_channel():
    s, d = Store(), Deliver()
    t.run(s, d, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": TWO}), now=NOW, note="The canvas was not updated (Canvas read: files.info: missing_scope). Posting here instead.")
    last = d.posted[0][2][-1]
    assert last["type"] == "context" and "missing_scope" in last["elements"][0]["text"]
    s2, d2 = Store(), Deliver()
    t.run(s2, d2, groups=GROUPS, people=PEOPLE, ask=asker({"Siddesh": TWO}), now=NOW)
    assert "canvas" not in json.dumps(d2.posted[0][2]).lower()

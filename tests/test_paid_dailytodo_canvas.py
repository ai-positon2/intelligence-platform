"""The daily to-do written into a Slack canvas, refreshed every two hours (tracker/paid_dailytodo_canvas.py). No network."""
import datetime as dt
import json

import app as app_module
from tracker import paid_dailytodo as dtd
from tracker import paid_dailytodo_canvas as c

MON = dt.datetime(2026, 12, 14, 3, 30, tzinfo=dt.timezone.utc)          # 09:00 IST
TUE = MON + dt.timedelta(days=1)


class Store:
    def __init__(self):
        self.d = {}

    def state_get(self, k):
        return json.loads(self.d[k]) if k in self.d else None

    def state_set(self, k, v):
        self.d[k] = json.dumps(v)

    def claim(self, k, s):
        return True

    def release(self, k):
        pass


class FakeCanvas:
    """A canvas that keeps what was written and lets a test tick boxes the way a person does."""
    def __init__(self, text="# Account Managers Task List"):
        self.text, self.writes, self.fail_read, self.fail_write = text, 0, False, False

    def read(self):
        if self.fail_read:
            raise c.CanvasError("files.info: missing_scope")
        return self.text

    def write(self, md):
        if self.fail_write:
            raise c.CanvasError("canvases.edit: not_allowed")
        self.text, self.writes = md, self.writes + 1

    def tick(self, words):
        self.text = "\n".join(l.replace("- [ ]", "- [x]", 1) if words in l else l for l in self.text.split("\n"))


GROUPS = {"Siddesh": ["Monster Transmission", "D&J"], "Divith": ["OIA"]}


def asker(by_kind):
    seen = []

    def ask(am, accounts, done, listed, kind):
        seen.append((am, kind, list(done), list(listed)))
        return by_kind.get(kind, {}).get(am, '{"items": []}')
    ask.seen = seen
    return ask


MORNING = {"daily": {"Siddesh": '{"items": ["D&J: reply to the invoice", "Monster: add stock feed"]}', "Divith": '{"items": ["OIA: check the pacing"]}'}}


def test_the_morning_run_writes_the_title_a_dated_block_and_a_check_list_per_manager():
    s, cv = Store(), FakeCanvas()
    rec = c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    assert rec["posted"] and rec["items"] == 3 and not rec["errors"]
    t = cv.text
    assert t.startswith("# Account Managers Task List") and "## Mon 14 Dec 2026" in t and "3 items · 0 done" in t
    assert "**Divith**" in t and "**Siddesh**" in t and t.index("**Divith**") < t.index("**Siddesh**")
    assert "- [ ] D&J: reply to the invoice · assigned 14 Dec (today)" in t


def test_a_ticked_item_stays_struck_out_and_is_not_listed_again_but_an_open_one_moves_up():
    s, cv = Store(), FakeCanvas()
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    cv.tick("reply to the invoice")
    ask = asker({"daily": {"Siddesh": '{"items": ["D&J: reply to the invoice", "D&J: new thing"]}'}})
    c.run(s, cv, groups=GROUPS, ask=ask, now=TUE)
    t = cv.text
    assert t.index("## Tue 15 Dec 2026") < t.index("## Mon 14 Dec 2026") and "\n---\n" in t
    mon = t[t.index("## Mon 14 Dec 2026"):]
    assert "- [x] D&J: reply to the invoice · done 15 Dec" in mon and "invoice" not in t[:t.index("## Mon 14 Dec 2026")]
    tue = t[t.index("## Tue 15 Dec 2026"):t.index("## Mon 14 Dec 2026")]
    assert "- [ ] Monster: add stock feed · assigned 14 Dec (yesterday)" in tue and "- [ ] D&J: new thing" in tue and "Monster: add stock feed" not in mon
    assert ("Siddesh", "daily", ["D&J: reply to the invoice"], ["Monster: add stock feed"]) in [x for x in ask.seen if x[0] == "Siddesh"]


def test_the_hourly_run_adds_only_new_items_with_the_time_and_keeps_the_ticks():
    s, cv = Store(), FakeCanvas()
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    cv.tick("check the pacing")
    noon = MON.replace(hour=7, minute=5)                                              # 12:35 IST
    ask = asker({"hourly": {"Divith": '{"items": ["OIA: check the pacing", "Beta: client wants a call back"]}'}})
    rec = c.run(s, cv, groups=GROUPS, ask=ask, now=noon, kind="hourly")
    t = cv.text
    assert rec["items"] == 1 and rec["kind"] == "hourly" and "- [x] OIA: check the pacing" in t and "- [ ] Beta: client wants a call back · added 12:35 pm" in t
    assert "4 items · 1 done" in t and "updated 12:35 pm IST" in t
    seen = [x for x in ask.seen if x[0] == "Divith"][0]
    assert seen[1] == "hourly" and seen[3] == []                                      # the ticked one is "done", so it is not offered as already listed
    assert "OIA: check the pacing" in seen[2]


def test_an_hourly_run_with_nothing_new_writes_nothing():
    s, cv = Store(), FakeCanvas()
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    writes = cv.writes
    rec = c.run(s, cv, groups=GROUPS, ask=asker({}), now=MON.replace(hour=5), kind="hourly")
    assert rec["items"] == 0 and cv.writes == writes and not rec["posted"]


def test_when_the_canvas_cannot_be_read_nothing_is_written_and_nothing_is_lost():
    s, cv = Store(), FakeCanvas()
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    cv.fail_read, before = True, cv.text
    rec = c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=TUE, kind="hourly")
    assert rec["errors"][0].startswith("Canvas read") and cv.text == before
    cv.fail_read, cv.text = False, "<p>" + "no check list here " * 30 + "</p>"
    rec = c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=TUE)
    assert "check list could not be found" in rec["errors"][0] and "no check list" in cv.text


def test_the_morning_list_still_goes_into_the_canvas_when_the_ticks_cannot_be_read():
    s, cv = Store(), FakeCanvas()
    cv.fail_read = True
    rec = c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    assert rec["posted"] and cv.writes == 1 and "D&J: reply to the invoice" in cv.text and rec["errors"][0].startswith("Canvas read")


def test_each_manager_is_mentioned_in_the_canvas_when_their_slack_id_is_known():
    s, cv = Store(), FakeCanvas()
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON, people={"Siddesh": "U0ABC12345"})
    assert "![](@U0ABC12345)" in cv.text and "**Divith**" in cv.text and "**Siddesh**" not in cv.text


def _type_into(cv, manager, line):
    """A person adds a check item under a manager's heading, as they would in Slack."""
    out, done = [], False
    for l in cv.text.split("\n"):
        out.append(l)
        if not done and manager in l and l.startswith(("**", "![](@")):
            out += ["", line]
            done = True
    cv.text = "\n".join(out)


def test_a_task_typed_into_the_canvas_is_kept_under_the_same_manager_on_every_run():
    s, cv = Store(), FakeCanvas()
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    _type_into(cv, "Divith", "- [ ] Tealium QBR: update the deck")
    rec = c.run(s, cv, groups=GROUPS, ask=asker({}), now=MON.replace(hour=7), kind="hourly")
    assert "- [ ] Tealium QBR: update the deck" in cv.text and rec["posted"]
    k = dtd.item_id("Divith", "Tealium QBR: update the deck")
    assert s.state_get(dtd.KEY_ITEMS)[k]["manual"] and s.state_get(dtd.KEY_ITEMS)[k]["am"] == "Divith"
    cv.tick("Tealium QBR")
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=TUE)                          # the next morning: still listed, now struck out
    assert "- [x] Tealium QBR: update the deck" in cv.text and cv.text.count("Tealium QBR") == 1


def test_a_typed_task_under_no_manager_or_too_many_unknown_items_are_not_taken_in():
    s, cv = Store(), FakeCanvas()
    c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    cv.text = "- [ ] stray line at the top\n" + cv.text
    c.run(s, cv, groups=GROUPS, ask=asker({}), now=MON.replace(hour=7), kind="hourly")
    assert not any(v.get("manual") for v in s.state_get(dtd.KEY_ITEMS).values())
    for i in range(25):
        _type_into(cv, "Divith", "- [ ] Typed task number %d about something" % (i * 7 + 1000))
    rec = c.run(s, cv, groups=GROUPS, ask=asker({}), now=MON.replace(hour=9), kind="hourly")
    assert any("unknown items" in e for e in rec["errors"]) and not any(v.get("manual") for v in s.state_get(dtd.KEY_ITEMS).values())


def test_a_typed_task_is_found_in_the_html_slack_serves():
    html = ('<h2>Wed 16 Dec 2026</h2><p><b>Mohit</b></p><ul class="checklist"><li class="checked">Soteri: done thing</li><li class="unchecked">Tealium QBR: update deck</li></ul>')
    got = c.parse_manual(html, {dtd.norm("Soteri: done thing")}, ["Mohit", "Divith"])
    assert got == [("Mohit", "Tealium QBR: update deck", False)]
    assert c.parse_manual("**Mohit**\n\n- [ ] A typed one here\n", set(), ["Mohit"]) == [("Mohit", "A typed one here", False)]


def test_a_failed_write_is_not_remembered_so_the_next_run_lists_the_items_again():
    s, cv = Store(), FakeCanvas()
    cv.fail_write = True
    rec = c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)
    assert rec["errors"][0].startswith("Canvas write") and not (s.state_get(dtd.KEY_ITEMS) or {})
    cv.fail_write = False
    assert c.run(s, cv, groups=GROUPS, ask=asker(MORNING), now=MON)["items"] == 3


def test_ticks_are_read_from_markdown_and_from_the_html_slack_serves():
    md = "- [x] D&J: reply \\_now\\_ · assigned 14 Dec (today)\n- [ ] Other: thing\n"
    assert c.parse_checks(md) == {dtd.norm("D&J: reply now"): True, dtd.norm("Other: thing"): False}
    html = ('<ul class="checklist"><li class="checked">D&amp;J: reply now <span>· done 15 Dec</span></li><li class="unchecked">Other: thing</li></ul>'
            '<ul><li>a plain bullet</li></ul><ul><li data-checked="true">Third: item</li></ul><ul><li><input type="checkbox" checked> Fourth: item</li></ul>')
    got = c.parse_checks(html)
    assert got[dtd.norm("D&J: reply now")] is True and got[dtd.norm("Other: thing")] is False and got[dtd.norm("Third: item")] is True and got[dtd.norm("Fourth: item")] is True
    assert dtd.norm("a plain bullet") not in got and c.parse_checks("nothing here") == {}


def test_when_each_run_is_due():
    s = Store()
    assert c.next_run(s, MON) == "daily" and c.next_run(s, MON.replace(hour=3, minute=29)) is None and c.next_run(s, MON + dt.timedelta(days=5)) is None
    s.state_set(dtd.KEY_RUNS, [{"at": MON.isoformat(), "kind": "daily", "errors": []}])
    assert c.next_run(s, MON.replace(hour=3, minute=40)) is None                      # the morning one has just run
    assert c.next_run(s, MON.replace(hour=5, minute=24)) is None and c.next_run(s, MON.replace(hour=5, minute=25)) == "hourly"      # two hours after the morning run
    assert c.next_run(s, MON.replace(hour=12, minute=59)) == "hourly" and c.next_run(s, MON.replace(hour=13)) is None
    s.state_set(dtd.KEY_RUNS, [{"at": MON.replace(hour=5).isoformat(), "kind": "hourly", "errors": []}, {"at": MON.isoformat(), "kind": "daily", "errors": []}])
    assert c.next_run(s, MON.replace(hour=6, minute=40)) is None and c.next_run(s, MON.replace(hour=7)) == "hourly"
    s.state_set(dtd.KEY_RUNS, [{"at": MON.isoformat(), "kind": "daily", "errors": ["Canvas read: x"]}])
    assert c.next_run(s, MON.replace(hour=4, minute=40)) == "daily"                   # a morning run that failed is tried again


def test_a_failing_morning_run_is_tried_a_few_times_with_a_wait_and_then_left_alone():
    s = Store()
    fail = lambda m: {"at": (MON + dt.timedelta(minutes=m)).isoformat(), "kind": "daily", "errors": ["Divith: x"]}
    s.state_set(dtd.KEY_RUNS, [fail(0)])
    assert c.next_run(s, MON + dt.timedelta(minutes=1)) is None and c.next_run(s, MON + dt.timedelta(minutes=19)) is None      # the timer looks every minute: not every minute
    assert c.next_run(s, MON + dt.timedelta(minutes=20)) == "daily"
    s.state_set(dtd.KEY_RUNS, [fail(40), fail(20), fail(0)])
    assert c.next_run(s, MON + dt.timedelta(minutes=90)) is None and c.next_run(s, MON + dt.timedelta(hours=4)) is None        # three tries, then no more today
    assert c.next_run(s, MON + dt.timedelta(days=1)) == "daily"                                                            # the next weekday starts fresh


def test_the_channel_gets_the_list_instead_of_the_canvas_once_a_day(monkeypatch):
    s, ran, now = Store(), [], [MON]
    monkeypatch.delenv("TODO_USE_CANVAS", raising=False)
    monkeypatch.setattr(app_module, "_mon_store", lambda: s)
    monkeypatch.setattr(app_module, "_am_rows", lambda: ([], "", ""))
    monkeypatch.setattr(app_module, "_am_rows_raw", lambda: ([], "", ""))
    monkeypatch.setattr("tracker.paid_feedback.default_client", lambda: None)
    monkeypatch.setattr(c, "Canvas", lambda *a, **k: type("X", (), {"read": lambda self: "", "write": lambda self, md: (_ for _ in ()).throw(c.CanvasError("canvases.edit: ratelimited"))})())
    monkeypatch.setattr(dtd, "run", lambda *a, **k: ran.append("chat"))
    monkeypatch.setattr(dtd, "groups_from_rows", lambda rows: {})
    monkeypatch.setattr(app_module, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: now[0])}))
    app_module._todo_run("platform timer")
    now[0] = MON + dt.timedelta(minutes=21)
    app_module._todo_run("platform timer")
    now[0] = MON + dt.timedelta(minutes=42)
    app_module._todo_run("schedule", True)                                              # even a forced run or a later try does not post a second list the same day
    assert ran == ["chat"]
    now[0] = MON + dt.timedelta(days=1)
    app_module._todo_run("platform timer")
    assert ran == ["chat", "chat"]


def test_the_hourly_prompt_asks_for_the_last_hours_and_names_what_is_on_the_list():
    p = dtd.prompt_for("Siddesh", ["D&J"], [], "2026-12-14", window=c.WINDOW_HOURLY, listed=["D&J: reply to the invoice"])
    assert "for the last three hours and list" in p and "already on the list" in p and "D&J: reply to the invoice" in p
    assert "for the last three days and list" in dtd.prompt_for("Siddesh", ["D&J"], [], "2026-12-14")


def test_the_app_falls_back_to_the_channel_when_the_canvas_cannot_be_read(monkeypatch):
    s, ran = Store(), []
    monkeypatch.delenv("TODO_USE_CANVAS", raising=False)
    monkeypatch.setattr(app_module, "_mon_store", lambda: s)
    monkeypatch.setattr(app_module, "_am_rows", lambda: ([], "", ""))
    monkeypatch.setattr(app_module, "_am_rows_raw", lambda: ([], "", ""))
    monkeypatch.setattr("tracker.paid_feedback.default_client", lambda: None)
    monkeypatch.setattr(c, "Canvas", lambda *a, **k: type("X", (), {"read": lambda self: (_ for _ in ()).throw(c.CanvasError("files.info: missing_scope"))})())
    monkeypatch.setattr(dtd, "run", lambda *a, **k: ran.append("chat"))
    monkeypatch.setattr(dtd, "groups_from_rows", lambda rows: {"Siddesh": ["D&J"]})
    monkeypatch.setattr(app_module, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: MON)}))
    app_module._todo_run("platform timer")
    assert ran == ["chat"]


def test_the_canvas_lookup_is_sent_as_form_fields_not_json(monkeypatch):
    seen = []

    class R:
        status_code = 200
        text = "- [ ] a task"

        def json(self):
            return {"ok": True, "file": {"url_private_download": "https://files.slack.com/x"}}

    monkeypatch.setattr(c.requests, "post", lambda url, **kw: seen.append((url, kw)) or R())
    monkeypatch.setattr(c.requests, "get", lambda url, **kw: R())
    assert c.Canvas("F1", "xoxb-t").read() == "- [ ] a task"
    assert "files.info" in seen[0][0] and "data" in seen[0][1] and "json" not in seen[0][1]


def test_plain_text_typed_under_a_manager_is_an_ad_hoc_task_but_the_agents_own_lines_are_not():
    md = ("# Account Managers Task List\n\n*" + c.NOTE + "*\n\n---\n\n## Wed 16 Dec 2026\n\n*3 items · 1 done · updated 2:05 pm IST*\n\n**Mohit**\n\n"
          "* [ ] Known task here\n\nCall Vinay about the DSP audiences before Friday\n\n* Ask the client for the new logo\n")
    got = c.parse_manual(md, {dtd.norm("Known task here")}, ["Mohit"])
    assert got == [("Mohit", "Call Vinay about the DSP audiences before Friday", False), ("Mohit", "Ask the client for the new logo", False)]
    html = '<h1>Account Managers Task List</h1><p><i>Kept up to date</i></p><h2>Wed 16 Dec 2026</h2><p><b>Mohit</b></p><p>Send Tealium the QBR deck</p>'
    assert c.parse_manual(html, set(), ["Mohit"]) == [("Mohit", "Send Tealium the QBR deck", False)]


def test_the_note_invites_people_to_type_in_the_canvas():
    assert "do not type" not in c.NOTE.lower() and "typing" in c.NOTE.lower()

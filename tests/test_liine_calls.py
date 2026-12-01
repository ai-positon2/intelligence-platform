"""Liine Call Log (under Liine Lead Analysis).

Pinned here: the formula columns match the sheet's formulas (Date_1, the Monday of the week, MMM-YY, IF(AL="","Unknown",AL),
a VLOOKUP that is exact but not case-sensitive and says #N/A); Liine's columns are found by name, so a column Liine adds does not
shift anything, and a transcript column Liine adds is used first; the transcript the team pasted is used until then and
"No Transcript" (any case) is none; a call is read again only when its transcript, outcome or the prompt changes; the agent's
summary and Type fill AX and AU, and with no transcript the sheet's own Type stays; the reader keeps rows at their own row
numbers when Google leaves out empty rows at the end of a block; the agent stops after too many failures in a row and never
writes a summary for a transcript that changed while it read; the Excel file has the sheet's 53 headers in order, the lookup
table in AZ:BA, real dates, and text that a spreadsheet will never run as a formula; the routes are staff only and the model
setting and the accuracy check are admin only. All data here is invented: no real patient call is kept in the repo.
"""
import datetime as dt
import io
import json
import os
import re
import sys
import threading
from types import SimpleNamespace as NS

import pytest

os.environ.setdefault("GOOGLE_CLIENT_ID", "test")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test")
os.environ.setdefault("FLASK_SECRET_KEY", "test")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app as appmod  # noqa: E402
from tracker import liine_calls as lc  # noqa: E402
from tracker import liine_calls_export as xl  # noqa: E402
from tracker import liine_calls_job as job  # noqa: E402
from tracker import liine_calls_store as store  # noqa: E402

LOOK = lc.DEFAULT_LOOKUP["calls"]


def liine(**kw):
    """43 Liine cells, with the named ones set."""
    cells = [""] * 43
    names = {c.lower(): i for i, c in enumerate(lc.LIINE_COLS)}
    for k, v in kw.items():
        cells[names[k.lower()]] = v
    return cells


def col_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def sheet_row(tab, cells, type_="", aw="", ax="", az="", ba=""):
    """A row of a tab in PSCHR's layout (an empty spacer column before the lookup table)."""
    return list(cells) + ["", "", "", type_, "", aw, ax, "", az, ba]


TRANSCRIPT = "30:03-30:20Agent:Thank you for calling, how can I help?\r\n30:20-30:40Client:I would like a consultation for a facelift."
CALLS, FORMS = lc.Layout("calls"), lc.Layout("forms")                        # PSCHR's layout
AT = {n: CALLS.pos(n) for n in ("date_1", "weekday", "month", "type", "category", "transcript", "summary")}
FAT = {n: FORMS.pos(n) for n in ("type", "category", "vlookup", "email")}
# Marietta's calls tab and three of the form tabs, as their sheets have them on 2026-11-30.
MARIETTA_CALLS = ["Date_1", "WeekDay", "Month", "Type", "Category", "Transcript", "Summary", "Lead Status look", "Type of the Call"]
GARRAMONE_FORMS = ["Date_1", "WeekDay", "Month", "Type", "Category", "", "", "Lead Status look", "Type of the Call"]
INSPIRE_FORMS = ["Date_1", "WeekDay", "Month", "Type", "Category", "Vlookup", "", "Email", "Lead Status look", "Type of the Call"]


def derive(tab, cells, team=None, transcript="", table=None, emails=frozenset(), ai=None, lay=None):
    """lc.derive in PSCHR's layout, with the team's cells given by name."""
    lay = lay or lc.Layout(tab)
    team = team or {}
    vals = [team.get(h.lower(), "") for h in lay.sheet_team]
    return lc.derive(lay, cells, vals, transcript, table or lc.DEFAULT_LOOKUP[tab], emails, ai)[0]


# ── the formula columns ───────────────────────────────────────────────────────────────────────────────────────────

def test_the_default_headers_are_pschrs_53_in_order():
    for tab in lc.TABS:
        h = lc.header(tab)
        assert len(h) == 53 and h[0] == "Call_Id" and h[42] == "Session_Guid" and h[43] == "Date_1" and h[52] == "Type of the Call"
    assert lc.header("calls")[48:50] == ["Transcript", "Summary"] and lc.header("forms")[48:50] == ["Vlookup", "Email"]
    assert [lc.letter(i) for i in (0, 25, 26, 40, 48, 52)] == ["A", "Z", "AA", "AO", "AW", "BA"]


@pytest.mark.parametrize("raw,ar,as_,at", [
    ("05/30/2025", "5/30/2025", "5/26/2025", "May-25"),          # a Friday
    ("6/1/2025", "6/1/2025", "5/26/2025", "Jun-25"),             # a Sunday belongs to the week that began on Monday
    ("12/1/2025", "12/1/2025", "12/1/2025", "Dec-25"),           # a Monday is its own week
    ("2026-01-03", "1/3/2026", "12/29/2025", "Jan-26"),
    ("45807", "5/30/2025", "5/26/2025", "May-25"),               # a sheet serial number
    ("", "", "", ""),
    ("not a date", "", "", ""),
])
def test_date_week_and_month_match_the_sheets_formulas(raw, ar, as_, at):
    out = derive("calls", liine(Date=raw))
    assert (out[AT["date_1"]], out[AT["weekday"]], out[AT["month"]]) == (ar, as_, at)


def test_type_is_the_outcome_or_unknown_and_category_is_an_exact_case_blind_lookup():
    assert lc.formula_type("") == "Unknown" and lc.formula_type(" Booked ") == "Booked"
    assert lc.lookup(LOOK, "reschedule") == "Reschedule" and lc.lookup(LOOK, "Not Booked") == "General"
    assert lc.lookup(LOOK, "Resched") == "#N/A" and lc.lookup(LOOK, "") == "#N/A"
    assert lc.lookup(lc.DEFAULT_LOOKUP["forms"], "Not Booked") == "Unknown"       # the two tabs map Not Booked differently


# ── the sheet's layout ────────────────────────────────────────────────────────────────────────────────────────────

def test_liine_columns_are_found_by_name_so_an_added_column_shifts_nothing():
    head = lc.header("calls")
    head = head[:40] + ["Transcript_Text"] + head[40:]                         # Liine adds a column before the link
    sh = lc.SheetHead(head)
    raw = liine(Call_Id="c1", Outcome="Booked", Call_Transcript="https://app.liine.com/dashboard/call_details/c1")
    raw = raw[:40] + [TRANSCRIPT] + raw[40:] + ["", "", "", "General", "", "pasted by the team", "", "", "", ""]
    cells, team, ltext = sh.split(raw)
    assert cells[lc.C_ID] == "c1" and cells[lc.C_OUTCOME] == "Booked" and cells[lc.C_LINK].startswith("https://")
    assert sh.team == lc.TEAM_COLS["calls"] and lc.team_value(sh.team, team, "Type") == "General"
    assert lc.team_value(sh.team, team, "transcript") == "pasted by the team"
    assert ltext == TRANSCRIPT and lc.transcript_of(cells, "pasted by the team", ltext) == TRANSCRIPT     # Liine's own text wins


def test_each_brand_keeps_its_own_columns_found_by_header():
    """Marietta's calls tab has no spacer column, so Summary is AX and the lookup table AY:AZ."""
    lay = lc.Layout("calls", MARIETTA_CALLS)
    assert lay.width == 52 and lay.header[-2:] == ["Lead Status look", "Type of the Call"]
    assert lay.pos("summary") == 49 and lay.pos("transcript") == 48 and lay.pos("lead status look") == 50
    out, info = lc.derive(lay, liine(Outcome="Not Booked", Date="11/2/2026"), ["", "", "", "General", "", TRANSCRIPT, "old summary", "Booked", "Opportunity"],
                          TRANSCRIPT, LOOK, ai={"summary": "New summary.", "type": "Opportunity"})
    assert len(out) == 52 and out[49] == "New summary." and out[46] == "Opportunity" and out[47] == "Opportunity"
    assert out[48] == TRANSCRIPT and out[50:] == ["", ""] and out[43] == "11/2/2026" and info["category"] == "Opportunity"


def test_a_tab_without_transcript_or_summary_columns_gets_them_and_other_columns_are_copied():
    lay = lc.Layout("calls", ["Date_1", "Type", "Notes"])
    assert lay.team == ["Date_1", "Type", "Notes", "Transcript", "Summary"] and lay.sheet_team == ["Date_1", "Type", "Notes"]
    out, _ = lc.derive(lay, liine(Outcome="Booked"), ["x", "Booked", "a note the team keeps"], "", LOOK)
    assert out[45] == "a note the team keeps" and out[46] == "No Transcript" and out[47] == lc.NO_TRANSCRIPT_SUMMARY
    garr = lc.Layout("forms", GARRAMONE_FORMS)                               # no Vlookup, no Email: those columns are copied
    out, _ = lc.derive(garr, liine(Email="a@example.com"), ["", "", "", "", "", "left", "as is", "Booked", "Opportunity"], "",
                       lc.DEFAULT_LOOKUP["forms"], frozenset({"a@example.com"}))
    assert out[48:50] == ["left", "as is"] and out[50:] == ["", ""] and out[46] == "Unknown"
    insp = lc.Layout("forms", INSPIRE_FORMS)                                 # Vlookup, a spacer, then Email
    out, _ = lc.derive(insp, liine(Email="A@example.com"), ["", "", "", "", "", "", "", "b@example.com"], "",
                       lc.DEFAULT_LOOKUP["forms"], frozenset({"a@example.com"}))
    assert out[48] == "A@example.com" and out[49] == "" and out[50] == "b@example.com"


def test_the_transcript_is_the_pasted_one_until_liine_sends_it_and_no_transcript_is_none():
    cells = liine(Call_Transcript="https://app.liine.com/dashboard/call_details/x")
    assert lc.transcript_of(cells, TRANSCRIPT) == TRANSCRIPT
    for none in ("No Transcript", "no Transcript", "NO TRANSCRIPT", "", "  ", "ok"):
        assert lc.transcript_of(cells, none) == ""
    assert lc.transcript_of(liine(Call_Transcript=TRANSCRIPT), "") == TRANSCRIPT    # the text in the link column instead of a link


def test_row_keys_are_the_call_id_with_a_count_for_repeats_and_never_blank():
    rows = [liine(Call_Id="a"), liine(Call_Id="a"), liine(Lead_Id="L9"), liine(), liine(Call_Id="a")]
    assert lc.row_keys(rows) == ["a", "a#2", "lead:L9", "row:3", "a#3"]


# ── one row ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_call_the_agent_read_has_its_summary_and_type():
    out = derive("calls", liine(Outcome="Not Booked"), {"type": "General"}, TRANSCRIPT,
                 ai={"summary": "New patient asked about a facelift.", "type": "Opportunity"})
    assert out[AT["transcript"]] == TRANSCRIPT and out[AT["summary"]] == "New patient asked about a facelift."
    assert out[AT["type"]] == "Opportunity" and out[AT["category"]] == "Opportunity" and len(out) == 53


def test_a_call_waiting_for_the_agent_keeps_the_sheets_type_and_no_summary():
    out = derive("calls", liine(Outcome="Not Booked"), {"type": "Call Back"}, TRANSCRIPT)
    assert out[AT["summary"]] == "" and out[AT["type"]] == "Call Back" and out[AT["category"]] == "Call Back"
    assert derive("calls", liine(Outcome=""), {}, TRANSCRIPT)[AT["type"]] == "Unknown"


def test_a_call_with_no_transcript_says_so_and_keeps_the_sheets_type():
    out = derive("calls", liine(Outcome="Booked"), {}, "", ai={"summary": "x", "type": "Wrong"})
    assert out[AT["transcript"]] == "No Transcript" and out[AT["summary"]] == lc.NO_TRANSCRIPT_SUMMARY
    assert out[AT["type"]] == "Booked" and out[AT["category"]] == "Opportunity"
    assert derive("calls", liine(Outcome="Booked"), {"type": "General"})[AT["type"]] == "General"


def test_a_form_looks_its_email_up_in_the_email_list_like_vlookup():
    emails = frozenset({"a@example.com"})
    hit = derive("forms", liine(Email="A@Example.com", Outcome=""), {"email": "b@example.com"}, emails=emails)
    assert hit[FAT["vlookup"]] == "A@Example.com" and hit[FAT["email"]] == "b@example.com"
    assert hit[FAT["type"]] == "Unknown" and hit[FAT["category"]] == "Unknown"
    miss = derive("forms", liine(Email="z@example.com", Outcome="Not Booked"), {"type": "Responded"}, emails=emails)
    assert miss[FAT["vlookup"]] == "#N/A" and miss[FAT["type"]] == "Responded" and miss[FAT["category"]] == "Opportunity"


def test_a_call_is_read_again_only_when_what_it_depends_on_changes():
    c = liine(Call_Type="New Lead", Outcome="Not Booked", Duration="60")
    h = lc.input_hash(c, TRANSCRIPT)
    assert h == lc.input_hash(list(c), TRANSCRIPT) and h == lc.input_hash(c, TRANSCRIPT, "")
    assert h != lc.input_hash(c, TRANSCRIPT + ".")
    assert h != lc.input_hash(liine(Call_Type="New Lead", Outcome="Booked", Duration="60"), TRANSCRIPT)
    assert h != lc.input_hash(c, TRANSCRIPT, "a different prompt")
    c2 = list(c)
    c2[lc.C_NAME] = "Someone"                                                   # the name is not something the summary depends on
    assert lc.input_hash(c2, TRANSCRIPT) == h


def test_the_prompt_is_the_teams_with_every_type_and_the_call_carries_liines_outcome():
    sp = lc.system_prompt("Summarise in 3 lines.")
    assert "Summarise in 3 lines." in sp and lc.DEFAULT_PROMPT[:40] not in sp
    assert lc.DEFAULT_PROMPT[:40] in lc.system_prompt("")
    for t in lc.CALL_TYPES:
        assert t in lc.TYPE_RULES, t
    for outcome in ('"Booked Later"', '"Booked"', '"Not Booked"', "no outcome"):          # Liine's outcome decides first
        assert outcome in sp, outcome
    assert "Do not use Booked, Booked Later or Not Booked here" in sp
    up = lc.user_prompt(liine(Outcome="Not Booked", Reason_Not_Booked="Price Objection"), "x" * (lc.MAX_TRANSCRIPT_CHARS + 50))
    assert "Liine outcome: Not Booked" in up and "Price Objection" in up and up.endswith("[transcript cut here]")
    assert lc.SCHEMA["properties"]["type"]["enum"] == lc.CALL_TYPES and "Responded" not in lc.CALL_TYPES


def test_summary_and_type_are_cleaned():
    assert lc.clean_summary("A call " + chr(0x2014) + " booked.\n\n\n\nDone.") == "A call, booked.\n\nDone."
    assert lc.check_type("call back") == "Call Back" and lc.check_type("Maybe") == "Unknown"


# ── reading the sheet ─────────────────────────────────────────────────────────────────────────────────────────────

class FakeSheets:
    """Serves tabs as a list of rows; like Google it leaves out empty rows at the end of a range."""

    def __init__(self, tabs, prompt="", grid_extra=10):
        self.tabs, self.prompt, self.grid_extra, self.ranges, self.formulas = tabs, prompt, grid_extra, [], {}
        self.cells, self.writes = {}, []        # cells: {"'Tab'!AU4": "=formula"} (read as formulas); writes: every batchUpdate body

    def batchUpdate(self, spreadsheetId=None, body=None):
        """Like Google: RAW keeps text as it is; USER_ENTERED makes "=..." a formula."""
        self.writes.append(body)
        for d in body["data"]:
            m = re.match(r"^'((?:[^']|'')+)'!([A-Z]+)(\d+)$", d["range"])
            title, ci, row, v = m.group(1).replace("''", "'"), col_index(m.group(2)), int(m.group(3)), d["values"][0][0]
            rows = self.tabs[title]
            while len(rows) < row:
                rows.append([])
            rows[row - 1] = list(rows[row - 1]) + [""] * max(0, ci + 1 - len(rows[row - 1]))
            if body["valueInputOption"] == "USER_ENTERED" and str(v).startswith("="):
                self.cells[d["range"]] = v
                rows[row - 1][ci] = "(calculated)"
            else:
                self.cells.pop(d["range"], None)
                rows[row - 1][ci] = v
        return NS(execute=lambda: {})

    def spreadsheets(self):
        return self

    def get(self, spreadsheetId=None, fields=None, range=None, valueRenderOption=None):
        if range is not None:
            return self._values(range, valueRenderOption)
        return NS(execute=lambda: {"sheets": [{"properties": {"title": t, "gridProperties": {"rowCount": len(r) + self.grid_extra, "columnCount": 53}}}
                                             for t, r in self.tabs.items()] +
                                            ([{"properties": {"title": "Prompt", "gridProperties": {"rowCount": 5, "columnCount": 5}}}] if self.prompt is not None else [])})

    def values(self):
        return self

    def _values(self, rng, render=None):
        self.ranges.append(rng)
        m = re.match(r"^'((?:[^']|'')+)'!([A-Z]+)(\d+)(?::[A-Z]+(\d+))?$", rng)
        title = m.group(1).replace("''", "'")
        if render == "FORMULA":
            if rng in self.formulas:
                return NS(execute=lambda: {"values": [[v] for v in self.formulas.get(rng, [])]})
            ci, rows = col_index(m.group(2)), self.tabs[title]
            out = []
            for r in range(int(m.group(3)), int(m.group(4) or m.group(3)) + 1):
                f = self.cells.get("%s!%s%d" % (rng.split("!")[0], m.group(2), r))
                v = rows[r - 1][ci] if r - 1 < len(rows) and ci < len(rows[r - 1]) else ""
                out.append([f if f is not None else v])
            while out and not str(out[-1][0]).strip():
                out.pop()
            return NS(execute=lambda: {"values": out})
        if title == "Prompt":
            return NS(execute=lambda: {"values": [[self.prompt]]} if self.prompt else {})
        rows = self.tabs[title]
        a, b = int(m.group(3)), int(m.group(4) or m.group(3))
        block = [list(r) for r in rows[a - 1:b]]
        while block and not any(str(c).strip() for c in block[-1]):
            block.pop()
        return NS(execute=lambda: {"values": block} if block else {})


def test_read_tab_keeps_rows_at_their_own_numbers_when_a_block_ends_in_empty_rows(monkeypatch):
    monkeypatch.setattr(job, "ROWS_PER_READ", 3)
    rows = [lc.header("calls"), sheet_row("calls", liine(Call_Id="r2")), [""] * 53, [""] * 53,
            sheet_row("calls", liine(Call_Id="r5")), sheet_row("calls", liine(Call_Id="r6"))]
    head, got = job.read_tab(FakeSheets({"Liine Calls": rows}), "sid", "Liine Calls")
    assert head == lc.header("calls") and [r[0] if r else "" for r in got] == ["r2", "", "", "r5", "r6"]
    assert job.read_tab(FakeSheets({"Liine Calls": rows}), "sid", "Other") is None


def test_a_sheet_not_shared_says_who_to_share_it_with():
    class Refused(Exception):
        resp = NS(status=403)
        content = json.dumps({"error": {"message": "The caller does not have permission"}}).encode()

    class Sheets(FakeSheets):
        def get(self, spreadsheetId=None, fields=None, range=None):
            raise Refused()
    with pytest.raises(job.SheetError) as e:
        job.read_tab(Sheets({}), "sid", "Liine Calls")
    assert job.SERVICE_ACCOUNT in str(e.value) and "Read the sheet again" in str(e.value) and "403" in str(e.value)


def test_build_rows_keeps_an_earlier_summary_only_while_the_input_is_the_same():
    head = lc.header("calls")
    raw = [sheet_row("calls", liine(Call_Id="a", Date="11/27/2026", Time="10:00:00", Outcome="Not Booked", Name="Pat"), "General", TRANSCRIPT),
           sheet_row("calls", liine(Call_Id="b", Date="11/27/2026", Outcome="Booked"), "", "No Transcript")]
    (a, b), lay = job.build_rows("x", "calls", head, raw, LOOK, "", {})
    assert lay.header == head and a["tpos"] == AT["transcript"] and TRANSCRIPT not in json.dumps(a["src"])   # kept once
    assert a["transcript"] == TRANSCRIPT and a["cells"][AT["transcript"]] == "" and a["ai_hash"] is None and a["type"] == "General"
    assert a["pos"] == 2 and a["month"] == "Nov-26" and a["ts"].startswith("2026-11-27") and "pat" in a["search"]
    assert b["transcript"] == "" and b["in_hash"] == "" and b["cells"][AT["transcript"]] == "No Transcript" and b["type"] == "Booked"
    done = {"a": {"hash": a["in_hash"], "summary": "Asked about a facelift.", "type": "Opportunity", "model": "m", "at": None}}
    again = job.build_rows("x", "calls", head, raw, LOOK, "", done)[0][0]
    assert again["ai_hash"] == a["in_hash"] and again["cells"][AT["summary"]] == "Asked about a facelift." and again["type"] == "Opportunity"
    raw[0][lc.C_OUTCOME] = "Booked"                                                         # Liine changed the outcome
    changed = job.build_rows("x", "calls", head, raw, LOOK, "", done)[0][0]
    assert changed["ai_hash"] is None and changed["cells"][AT["summary"]] == "" and changed["in_hash"] != a["in_hash"]


def test_build_rows_follows_a_brand_without_the_spacer_column():
    head = lc.LIINE_COLS + MARIETTA_CALLS
    raw = [liine(Call_Id="m1", Date="11/2/2026", Outcome="Booked") + ["", "", "", "Booked", "", TRANSCRIPT, "", "Booked", "Opportunity"]]
    (r,), lay = job.build_rows("marietta", "calls", head, raw, job.lookup_of(lc.SheetHead(head), raw, "calls"), "", {})
    assert lay.width == 52 and r["tpos"] == 48 and r["transcript"] == TRANSCRIPT and r["category"] == "Opportunity"
    assert len(r["cells"]) == 52 and r["cells"][50:] == ["", ""]


def test_the_lookup_table_and_email_list_come_from_the_tab_itself():
    head = lc.header("forms")
    raw = [sheet_row("forms", liine(Call_Id="f1"), ax="one@example.com", az="Booked", ba="Booked!"),
           sheet_row("forms", liine(Call_Id="f2"), ax="Two@example.com")]
    sh = lc.SheetHead(head)
    assert job.lookup_of(sh, raw, "forms") == [("Booked", "Booked!")]
    assert job.emails_of(sh, raw) == {"one@example.com": "one@example.com", "two@example.com": "Two@example.com"}
    assert job.lookup_of(lc.SheetHead(head[:43]), raw, "forms") == lc.DEFAULT_LOOKUP["forms"]


# ── the agent ─────────────────────────────────────────────────────────────────────────────────────────────────────

def fake_store(monkeypatch, items):
    saved, errors, beats = [], [], []
    monkeypatch.setattr(store, "pending", lambda brand, limit=100000: list(items))
    monkeypatch.setattr(store, "save_ai", lambda *a: saved.append(a) or 1)
    monkeypatch.setattr(store, "save_ai_error", lambda brand, key, e, h=None: errors.append((key, str(e))))
    monkeypatch.setattr(store, "beat", lambda *a, **k: beats.append(a))
    return saved, errors


def item(key, outcome="Not Booked"):
    cells = liine(Call_Id=key, Outcome=outcome)
    team = [""] * len(CALLS.sheet_team)
    team[CALLS.sheet_team.index("Type")] = "General"
    return {"row_key": key, "src": {"cells": cells, "team": team}, "transcript": TRANSCRIPT,
            "in_hash": lc.input_hash(cells, TRANSCRIPT)}


def test_the_agent_writes_summary_and_type_into_the_row(monkeypatch):
    saved, errors = fake_store(monkeypatch, [item("a"), item("b", "Booked")])
    monkeypatch.setattr(job, "read_call", lambda cells, t, p, m, c=None: ("Summary of %s." % cells[0], "Booked" if cells[lc.C_OUTCOME] == "Booked" else "Opportunity",
                                                                          {"usage": {"input_tokens": 100, "output_tokens": 10}, "model_served": "claude-haiku-5-5"}))
    usage = job.Usage()
    done, failed, total, stop = job.summarise("x", "", LOOK, "claude-haiku-5-5", usage, client=object())
    assert (done, failed, total, stop) == (2, 0, 2, None) and not errors
    by = {s[1]: s for s in saved}
    _brand, key, ih, summary, typ, model, cells, category, search = by["b"]
    assert summary == "Summary of b." and typ == "Booked" and category == "Opportunity" and model == "claude-haiku-5-5"
    assert cells[AT["summary"]] == "Summary of b." and cells[AT["type"]] == "Booked" and cells[AT["transcript"]] == "" and "summary of b." in search
    assert usage.snapshot()["calls"] == 2 and usage.snapshot()["inputTokens"] == 200
    lay = lc.Layout("calls", MARIETTA_CALLS)                                  # in a brand's own layout
    saved.clear()
    job.summarise("x", "", LOOK, "m", job.Usage(), client=object(), lay=lay)
    assert all(len(s[6]) == 52 and s[6][49].startswith("Summary of") for s in saved)


def test_the_agent_stops_after_too_many_failures_in_a_row_and_at_once_without_a_key(monkeypatch):
    from tracker.market_radar_llm import ModelError
    fake_store(monkeypatch, [item(str(i)) for i in range(60)])
    calls = {"n": 0}
    lock = threading.Lock()

    def bad(*a, **k):
        with lock:
            calls["n"] += 1
        raise ModelError("api_error", "overloaded")
    monkeypatch.setattr(job, "read_call", bad)
    monkeypatch.setattr(job, "CONCURRENCY", 1)
    done, failed, total, stop = job.summarise("x", "", LOOK, "m", job.Usage(), client=object())
    assert done == 0 and failed == job.GIVE_UP_AFTER and calls["n"] == job.GIVE_UP_AFTER and "stopped" in stop

    def nokey(*a, **k):
        raise ModelError("not_configured", "ANTHROPIC_API_KEY is not set")
    monkeypatch.setattr(job, "read_call", nokey)
    done, failed, total, stop = job.summarise("x", "", LOOK, "m", job.Usage(), client=object())
    assert failed == 1 and "ANTHROPIC_API_KEY" in stop


def test_read_call_asks_for_json_with_the_type_list_and_cleans_the_answer():
    seen = {}

    class Msgs:
        def create(self, **kw):
            seen.update(kw)
            return NS(content=[NS(type="text", text=json.dumps({"summary": "One — two.", "type": "call back"}))], stop_reason="end_turn",
                      model=kw["model"], usage=NS(model_dump=lambda: {"input_tokens": 5, "output_tokens": 5}))
    client = NS(messages=Msgs(), beta=NS(messages=Msgs()))
    summary, typ, meta = job.read_call(liine(Outcome="Booked"), TRANSCRIPT, "", "claude-haiku-5-5", client)
    assert summary == "One, two." and typ == "Call Back"
    assert seen["output_config"]["format"]["schema"]["properties"]["type"]["enum"] == lc.CALL_TYPES and "tools" not in seen


# ── the Excel file ────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_workbook_has_the_sheets_columns_lookup_table_dates_and_no_formulas():
    import openpyxl
    row = derive("calls", liine(Call_Id="=HYPERLINK(\"http://evil\")", Date="05/30/2025", Duration="87", Pending_Liine_Review="FALSE",
                                Name="+1 Pat", Outcome="Booked"), {}, "@" + TRANSCRIPT + "x" * 40000)
    data = xl.workbook({"key": "pschr", "short": "PSCHR"}, [("calls", lc.header("calls"), [row], LOOK),
                                                            ("forms", lc.header("forms"), [], lc.DEFAULT_LOOKUP["forms"])])
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Liine Calls", "Liine Forms"]
    ws = wb["Liine Calls"]
    assert [c.value or "" for c in ws[1]] == lc.header("calls")
    r = [c for c in ws[2]]
    assert r[0].value.startswith("=HYPERLINK") and r[0].data_type == "s" and r[lc.C_NAME].value == "+1 Pat" and r[lc.C_NAME].data_type == "s"
    assert isinstance(r[lc.C_DATE].value, dt.datetime) and r[lc.C_DATE].number_format == "mm/dd/yyyy"
    assert isinstance(r[AT["date_1"]].value, dt.datetime) and r[AT["weekday"]].value == dt.datetime(2025, 5, 26)
    assert r[lc.C_DURATION].value == 87 and r[6].value is False and r[AT["month"]].value == "May-25"
    assert len(r[AT["transcript"]].value) <= xl.XLSX_MAX and r[AT["transcript"]].value.endswith("too long for one Excel cell]")
    assert (r[51].value, r[52].value) == LOOK[0]
    assert [(ws.cell(i, 52).value, ws.cell(i, 53).value) for i in range(2, 2 + len(LOOK))] == LOOK   # the table is there in full
    assert not any(c.data_type == "f" for rr in ws.iter_rows() for c in rr)
    assert [c.value or "" for c in wb["Liine Forms"][1]] == lc.header("forms")
    assert xl.file_name({"key": "pschr", "short": "PSCHR"}) == "PSCHR-Liine-Calls-and-Forms.xlsx"
    assert xl.file_name({"key": "pschr", "short": "PSCHR"}, "forms") == "PSCHR-Liine-Forms.xlsx"


def test_the_workbook_follows_each_brands_own_columns():
    import openpyxl
    lay = lc.Layout("calls", MARIETTA_CALLS)
    row, _ = lc.derive(lay, liine(Call_Id="m1", Date="11/2/2026", Outcome="Booked"), [""] * 9, TRANSCRIPT, LOOK,
                       ai={"summary": "S.", "type": "Booked"})
    ws = openpyxl.load_workbook(io.BytesIO(xl.workbook({"key": "marietta", "short": "Marietta"},
                                                       [("calls", lay.header, [row], LOOK)])))["Liine Calls"]
    assert [c.value or "" for c in ws[1]] == lay.header and ws.max_column == 52
    r = [c.value for c in ws[2]]
    assert r[49] == "S." and (r[50], r[51]) == LOOK[0] and isinstance(r[43], dt.datetime) and isinstance(r[44], dt.datetime)
    assert [(ws.cell(i, 51).value, ws.cell(i, 52).value) for i in range(2, 2 + len(LOOK))] == LOOK


# ── the routes ────────────────────────────────────────────────────────────────────────────────────────────────────

def client_as(email):
    c = appmod.app.test_client()
    with c.session_transaction() as sess:
        sess["google_user"] = {"email": email, "name": "T"}
    return c


STAFF = "someone@position2.com"
ADMIN = sorted(appmod.ADMIN_EMAILS)[0]


def test_every_route_is_for_staff_and_the_model_and_the_check_for_admins(monkeypatch):
    monkeypatch.setattr(job, "start", lambda *a, **k: True)
    monkeypatch.setattr(job, "set_model", lambda *a: None)
    monkeypatch.setattr(job, "start_eval", lambda *a, **k: True)
    gets = ["/p2/paid-marketing/liine-lead-analysis/calls", "/p2/paid-marketing/api/liine/calls/status",
            "/p2/paid-marketing/api/liine/calls/rows?brand=pschr", "/p2/paid-marketing/api/liine/calls/row?brand=pschr&key=a",
            "/p2/paid-marketing/api/liine/calls/export?brand=pschr"]
    for path in gets:
        assert client_as("someone@gmail.com").get(path).status_code in (301, 302, 403), path
    assert client_as(STAFF).get(gets[0]).status_code == 200
    body = {"brand": "pschr", "model": "claude-haiku-5-5", "models": ["claude-haiku-5-5"], "n": 20}
    for path in ("/p2/paid-marketing/api/liine/calls/agent", "/p2/paid-marketing/api/liine/calls/eval"):
        assert client_as(STAFF).post(path, json=body).status_code == 403, path
        assert client_as(ADMIN).post(path, json=body).status_code in (200, 202), path
    assert client_as(ADMIN).post("/p2/paid-marketing/api/liine/calls/agent", json={"brand": "pschr", "model": "gpt-5"}).status_code == 400
    # the two admin routes run the same-site JSON check themselves, after the admin check
    assert client_as(ADMIN).post("/p2/paid-marketing/api/liine/calls/agent", data="brand=pschr").status_code == 415
    assert client_as(ADMIN).post("/p2/paid-marketing/api/liine/calls/eval", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client_as(STAFF).post("/p2/paid-marketing/api/liine/calls/sync", data="brand=pschr").status_code == 415
    assert client_as(STAFF).post("/p2/paid-marketing/api/liine/calls/sync", json={"brand": "pschr"}).status_code == 202
    assert client_as(STAFF).post("/p2/paid-marketing/api/liine/calls/sync", json={"brand": "millard"}).status_code == 400


def test_status_lists_the_brands_and_says_when_a_brand_has_no_sheet():
    c = client_as(STAFF)
    d = c.get("/p2/paid-marketing/api/liine/calls/status").get_json()
    assert [b["key"] for b in d["brands"]][0] == "pschr" and len(d["brands"]) == len(lc.BRANDS) and d["isAdmin"] is False
    assert d["headers"]["calls"] == lc.header("calls")
    assert c.get("/p2/paid-marketing/api/liine/calls/status?brand=kamrava").get_json()["notConnected"] is True
    assert "brand" not in c.get("/p2/paid-marketing/api/liine/calls/status?brand=../../x").get_json()


def test_status_picks_up_a_stopped_job_at_once_but_not_a_fresh_finished_one(monkeypatch):
    started = []
    monkeypatch.setattr(job, "start", lambda *a, **k: started.append(a) or True)
    for name in ("counts", "agreement"):
        monkeypatch.setattr(store, name, lambda *a, **k: {})
    monkeypatch.setattr(store, "facets", lambda *a, **k: {})
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    state = {"status": "stalled", "readAt": now, "finishedAt": None, "eval": {}}
    monkeypatch.setattr(store, "get_sync", lambda *a, **k: dict(state))
    c = client_as(STAFF)
    c.get("/p2/paid-marketing/api/liine/calls/status?brand=pschr")
    assert len(started) == 1
    state.update(status="done", finishedAt=now)
    c.get("/p2/paid-marketing/api/liine/calls/status?brand=pschr")
    assert len(started) == 1
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=7)).isoformat()
    state.update(readAt=old, finishedAt=old)
    c.get("/p2/paid-marketing/api/liine/calls/status?brand=pschr")
    assert len(started) == 2


def test_rows_pass_only_known_filters_and_export_is_an_xlsx(monkeypatch):
    seen = {}

    def query(brand, tab, f, page, size, sort):
        seen.update(brand=brand, tab=tab, f=f, page=page, size=size, sort=sort)
        return {"total": 0, "rows": []}
    monkeypatch.setattr(store, "query", query)
    c = client_as(STAFF)
    out = c.get("/p2/paid-marketing/api/liine/calls/rows?brand=pschr&tab=forms&month=May-25&type=Booked&evil=1&from=2026-01-01&to=bad&page=3&size=9999")
    assert out.status_code == 200 and seen["tab"] == "forms" and seen["f"] == {"month": "May-25", "type": "Booked", "from": "2026-01-01"}
    assert seen["page"] == 3 and seen["size"] == 200
    monkeypatch.setattr(store, "get_sync", lambda *a, **k: {"lookups": {}})
    monkeypatch.setattr(store, "export_rows", lambda brand, tab, f, sort="sheet": [derive(tab, liine(Call_Id="r1", Date="1/2/2026"))])
    x = c.get("/p2/paid-marketing/api/liine/calls/export?brand=pschr&scope=both")
    assert x.status_code == 200 and x.headers["Content-Type"].startswith("application/vnd.openxmlformats")
    assert 'filename="PSCHR-Liine-Calls-and-Forms.xlsx"' in x.headers["Content-Disposition"] and x.data[:2] == b"PK"


# ── wiring ────────────────────────────────────────────────────────────────────────────────────────────────────────

def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def test_both_liine_pages_link_each_other_and_load_the_same_stylesheet_version():
    a, b = read("templates/liine_analysis.html"), read("templates/liine_calls.html")
    assert "/p2/paid-marketing/liine-lead-analysis/calls" in a and 'href="/p2/paid-marketing/liine-lead-analysis"' in b
    va = re.search(r"liine\.css'\) }}\?v=(\d+)", a).group(1)
    vb = re.search(r"liine\.css'\) }}\?v=(\d+)", b).group(1)
    assert va == vb and "js/liine_calls.js" in b


def test_no_em_dash_and_every_value_the_page_draws_is_escaped():
    for path in ("templates/liine_calls.html", "static/js/liine_calls.js", "tracker/liine_calls.py", "tracker/liine_calls_job.py",
                 "tracker/liine_calls_store.py", "tracker/liine_calls_export.py"):
        assert "—" not in read(path), path
    js = read("static/js/liine_calls.js")
    for needle in ("esc(v)", "esc(head[i])", 'esc(at("transcript"))', 'esc(at("summary"))', "esc(b.name)", "esc(r.key)", "esc(hd[i])"):
        assert needle in js, needle
    assert "eval(" not in js


# ── against a real Postgres (set LIINE_TEST_DATABASE_URL to run) ────────────────────────────────────────────────────

@pytest.mark.skipif(not os.environ.get("LIINE_TEST_DATABASE_URL"), reason="no test database")
def test_a_full_sync_against_postgres(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["LIINE_TEST_DATABASE_URL"])
    brand = "pschr"
    with store._tx() as cur:
        cur.execute("DELETE FROM pm_liine_calls WHERE brand=%s; DELETE FROM pm_liine_call_sync WHERE brand=%s", (brand, brand))
    calls = [lc.header("calls"),
             sheet_row("calls", liine(Call_Id="a", Date="11/27/2026", Time="10:00:00", Outcome="Not Booked", Name="Pat Doe"), "General", TRANSCRIPT, az="Not Booked", ba="General"),
             sheet_row("calls", liine(Call_Id="b", Date="10/2/2026", Outcome="Booked"), "", "No Transcript", az="Booked", ba="Opportunity")]
    forms = [lc.header("forms"), sheet_row("forms", liine(Call_Id="f", Date="11/1/2026", Email="x@example.com"), ax="x@example.com")]
    sheets = FakeSheets({"Liine Calls": calls, "Liine Forms": forms}, prompt="Write 3 lines.")
    sheets.formulas["'Liine Calls'!AU2:AU3"] = ["General", '=IF(AL3="", "Unknown",AL3)']     # a typed by hand, b still the formula

    class Msgs:
        n = 0

        def create(self, **kw):
            Msgs.n += 1
            return NS(content=[NS(type="text", text=json.dumps({"summary": "Asked about a facelift.", "type": "Opportunity"}))], stop_reason="end_turn",
                      model=kw["model"], usage=NS(model_dump=lambda: {"input_tokens": 1000, "output_tokens": 50}))
    client = NS(messages=Msgs(), beta=NS(messages=Msgs()))
    assert job.model_for(brand) == job.DEFAULT_MODEL                             # on by default: no admin has to pick a model
    job.set_model(brand, "")                                                      # an admin switched it off
    assert job.sync(brand, "t", True, sheets, client, writer=sheets) and Msgs.n == 0
    job.set_model(brand, "claude-haiku-5-5")
    assert job.sync(brand, "t", True, sheets, client, writer=sheets) and Msgs.n == 1
    # "a" (27 Nov) was typed by hand by the team: the agent writes nothing into its row
    assert store.get_sync(brand)["counts"]["sheet"]["typed"] == 1 and sheets.writes == []
    st = store.get_sync(brand)
    assert st["status"] == "done" and st["prompt"] == "Write 3 lines." and st["lookups"]["calls"][0] == ["Not Booked", "General"]
    c = store.counts(brand)
    assert c["calls"]["rows"] == 2 and c["calls"]["summarised"] == 1 and c["forms"]["rows"] == 1
    page = store.query(brand, "calls", {}, 1, 10, "newest")
    assert page["total"] == 2 and page["rows"][0]["key"] == "a" and page["rows"][0]["cells"][AT["summary"]] == "Asked about a facelift."
    assert store.query(brand, "calls", {"q": "pat doe"}, 1, 10)["total"] == 1 and store.query(brand, "calls", {"q": "100%_"}, 1, 10)["total"] == 0
    assert store.query(brand, "calls", {"state": "differs"}, 1, 10)["total"] == 1
    assert store.row(brand, "calls", "a")["cells"][AT["transcript"]] == TRANSCRIPT
    assert store.get_sync(brand)["headers"]["calls"] == lc.TEAM_COLS["calls"]
    assert store.agreement(brand) == {"n": 1, "same": 0, "byTeam": {"General": {"Opportunity": 1}}}
    assert job.sync(brand, "t", True, sheets, client, writer=sheets) and Msgs.n == 1    # nothing new: nothing read again
    assert store.export_rows(brand, "forms", {})[0][FAT["vlookup"]] == "x@example.com"

    # The team pastes a transcript for a new call ("c", row 4): its Type and Summary are still the sheet's formulas and its
    # Date_1 has no formula yet. The agent reads it, writes the Type and Summary as text and fills Date_1 down from row 3.
    calls.append(sheet_row("calls", liine(Call_Id="c", Date="11/28/2026", Outcome="Not Booked"), "", TRANSCRIPT + " Second call.", az="Wrong", ba="Wrong"))
    sheets.formulas.clear()
    sheets.cells.update({"'Liine Calls'!AU2": "", "'Liine Calls'!AU3": '=IF(AL3="", "Unknown",AL3)', "'Liine Calls'!AU4": '=IF(AL4="", "Unknown",AL4)',
                         "'Liine Calls'!AX4": "=ai(Prompt!$B$1,AW4)", "'Liine Calls'!AR2": "=int(H2)", "'Liine Calls'!AR3": "=int(H3)"})
    del sheets.cells["'Liine Calls'!AU2"]
    calls[1][AT["type"]] = "General"                                              # a: the team's own value
    job.set_sheet_write(brand, True, "2026-11-01")
    assert job.sync(brand, "t", True, sheets, client, writer=sheets) and Msgs.n == 2
    sent = [(w["valueInputOption"], d["range"], d["values"][0][0]) for w in sheets.writes for d in w["data"]]
    assert sent == [("RAW", "'Liine Calls'!AU4", "Opportunity"), ("RAW", "'Liine Calls'!AX4", "Asked about a facelift."),
                    ("USER_ENTERED", "'Liine Calls'!AR4", "=int(H4)")], sent
    assert calls[1][AT["type"]] == "General"                                      # the team's Type is never touched
    sh = store.get_sync(brand)["counts"]["sheet"]
    assert (sh["written"], sh["cells"], sh["formulas"], sh["typed"], sh["from"]) == (1, 2, 1, 1, "2026-11-01")
    assert store.counts(brand)["calls"]["inSheet"] == 1
    # The agent's own Type is not the team's: it does not count towards the agreement score
    assert job.sync(brand, "t", True, sheets, client, writer=sheets) and Msgs.n == 2 and len(sheets.writes) == 2
    assert store.agreement(brand)["n"] == 1
    assert [r for r in store.export_rows(brand, "calls", {}) if r[0] == "c"]
    # The team corrects the Type the agent wrote: from then on the call is theirs and the agent leaves it alone
    calls[3][AT["type"]] = "Wrong"
    calls[3][AT["transcript"]] = TRANSCRIPT + " Second call, edited."             # even when the transcript changes and it is read again
    assert job.sync(brand, "t", True, sheets, client, writer=sheets) and Msgs.n == 3 and len(sheets.writes) == 2
    assert calls[3][AT["type"]] == "Wrong" and store.get_sync(brand)["counts"]["sheet"]["typed"] == 2
    # Switched off: nothing is written
    job.set_sheet_write(brand, False)
    assert job.settings(brand)["sheetWrite"] is False
    run = store.claim(brand, "t", 180)
    assert run and store.finish(brand, run, "done")


# ── what the independent review found (2026-11-30) ──────────────────────────────────────────────────────────────────

def test_a_call_the_agent_has_not_read_keeps_the_sheets_own_summary():
    out = derive("calls", liine(Outcome="Booked"), {"summary": "The team's summary."}, TRANSCRIPT)
    assert out[AT["summary"]] == "The team's summary."
    out = derive("calls", liine(Outcome="Booked"), {"summary": "The team's summary."}, TRANSCRIPT, ai={"summary": "Agent.", "type": "Booked"})
    assert out[AT["summary"]] == "Agent."


def test_vlookup_answers_with_the_lists_own_entry_and_a_blank_category_is_kept():
    out = derive("forms", liine(Email="pat@example.com"), {}, emails={"pat@example.com": "Pat@Example.com"})
    assert out[FAT["vlookup"]] == "Pat@Example.com"
    sh = lc.SheetHead(lc.header("forms"))
    raw = [sheet_row("forms", liine(Call_Id="f"), az="Odd", ba="")]
    assert job.lookup_of(sh, raw, "forms") == [("Odd", "")] and lc.lookup([("Odd", "")], "odd") == ""


def test_only_a_real_transcript_column_counts_and_a_link_is_never_a_transcript():
    head = lc.LIINE_COLS[:40] + ["Transcript_Url"] + lc.LIINE_COLS[40:] + lc.TEAM_COLS["calls"]
    assert lc.SheetHead(head).text_col is None
    head = lc.LIINE_COLS[:40] + ["Transcript_Text"] + lc.LIINE_COLS[40:] + lc.TEAM_COLS["calls"]
    assert lc.SheetHead(head).text_col == 40
    assert lc.transcript_of(liine(), "", "https://app.liine.com/dashboard/call_details/a-long-id-here") == ""


def test_times_sort_as_a_clock_whatever_way_liine_writes_them():
    assert [lc.sort_time(t) for t in ("14:25:30", "9:05:00", "2:25:30 PM", "9:05 AM", "")] == ["14:25:30", "09:05:00", "14:25:30", "09:05:00", ""]


def test_typed_by_hand_is_read_from_the_type_columns_formulas():
    head = lc.header("calls")
    sheets = FakeSheets({"Liine Calls": [head]})
    sheets.formulas["'Liine Calls'!AU2:AU4"] = ["General", '=IF(AL3="", "Unknown",AL3)', ""]
    assert job.read_typed(sheets, "sid", "Liine Calls", lc.SheetHead(head), 3) == [True, False, False]
    assert job.read_typed(sheets, "sid", "Liine Calls", lc.SheetHead(head[:43]), 2) == [True, True]     # no Type column


def test_a_prompt_that_cannot_be_read_is_none_so_the_last_one_is_kept():
    class Broken(FakeSheets):
        def _values(self, rng, render=None):
            if rng.startswith("'Prompt'"):
                raise RuntimeError("429 quota")
            return super()._values(rng, render)
    assert job.read_prompt(Broken({}, prompt="x"), "sid") is None
    assert job.read_prompt(FakeSheets({}, prompt="Write 3 lines."), "sid") == "Write 3 lines."


def test_the_run_stops_when_the_agent_is_switched_off_or_the_spending_limit_is_reached(monkeypatch):
    saved, _errors = fake_store(monkeypatch, [item(str(i)) for i in range(40)])
    monkeypatch.setattr(store, "beat", lambda *a, **k: True)
    monkeypatch.setattr(job, "BEAT_S", 0.01)
    monkeypatch.setattr(job, "CONCURRENCY", 1)
    model = {"now": "m"}
    monkeypatch.setattr(job, "model_for", lambda brand: model["now"])
    import time as _t

    def slow(cells, t, p, m, c=None):
        _t.sleep(0.02)
        if len(saved) == 3:
            model["now"] = ""                                             # an admin switches the agent off
        return "S.", "Booked", {"usage": {"input_tokens": 10, "output_tokens": 1}, "model_served": "claude-haiku-5-5"}
    monkeypatch.setattr(job, "read_call", slow)
    done, failed, total, stop = job.summarise("x", "", LOOK, "m", job.Usage(), client=object(), run="r1")
    assert total == 40 and done < 15 and "switched off" in stop
    saved.clear()
    model["now"] = "m"
    monkeypatch.setattr(job, "MAX_USD_PER_RUN", 0.0)
    done, failed, total, stop = job.summarise("x", "", LOOK, "m", job.Usage(), client=object(), run="r1")
    assert done == 0 and "spending limit" in stop


def test_the_run_stops_when_another_job_took_the_brand_over(monkeypatch):
    fake_store(monkeypatch, [item(str(i)) for i in range(40)])
    monkeypatch.setattr(store, "beat", lambda *a, **k: False)
    monkeypatch.setattr(job, "BEAT_S", 0.01)
    monkeypatch.setattr(job, "CONCURRENCY", 1)
    monkeypatch.setattr(job, "model_for", lambda brand: "m")
    import time as _t
    monkeypatch.setattr(job, "read_call", lambda *a, **k: (_t.sleep(0.02), ("S.", "Booked", {"usage": {}}))[1])
    done, failed, total, stop = job.summarise("x", "", LOOK, "m", job.Usage(), client=object(), run="r1")
    assert done < 40 and "took over" in stop


def test_start_claims_the_brand_before_it_returns(monkeypatch):
    claimed, threads = [], []
    monkeypatch.setattr(store, "claim", lambda brand, by, stale: claimed.append(brand) or "run1")
    monkeypatch.setattr(job.threading, "Thread", lambda **kw: threads.append(kw) or NS(start=lambda: None))
    assert job.start("pschr", "me") is True and claimed == ["pschr"] and threads[0]["kwargs"] == {"run": "run1"}
    monkeypatch.setattr(store, "claim", lambda *a: None)
    threads.clear()
    assert job.start("pschr", "me") is False and threads == []


def test_a_check_that_fails_says_so_and_a_second_check_is_refused(monkeypatch):
    saved = {}
    monkeypatch.setattr(store, "get_sync", lambda *a, **k: {"prompt": "", "eval": dict(saved)})
    monkeypatch.setattr(store, "update_eval", lambda brand, **f: saved.update(f))

    def boom(*a):
        raise RuntimeError("database went away")
    monkeypatch.setattr(store, "sample_for_eval", boom)
    job.evaluate("pschr", ["m"], 10, client=object())
    assert saved["status"] == "failed" and "database went away" in saved["error"]
    saved.update(status="running", startedAt=time_now())
    assert job.eval_running("pschr") and job.start_eval("pschr", ["m"]) is False
    saved.update(startedAt="2020-01-01T00:00:00Z")
    assert not job.eval_running("pschr")                                  # a check a deploy stopped can be started again


def time_now():
    import time as _t
    return _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime())


@pytest.mark.skipif(not os.environ.get("LIINE_TEST_DATABASE_URL"), reason="no test database")
def test_ownership_failures_and_a_missing_tab_against_postgres(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["LIINE_TEST_DATABASE_URL"])
    brand = "pschr"
    with store._tx() as cur:
        cur.execute("DELETE FROM pm_liine_calls WHERE brand=%s; DELETE FROM pm_liine_call_sync WHERE brand=%s", (brand, brand))
    a = store.claim(brand, "t", 180)
    assert a and store.claim(brand, "t", 180) is None                     # one job at a time
    with store._tx() as cur:
        cur.execute("UPDATE pm_liine_call_sync SET beat_at = now() - interval '10 minutes' WHERE brand=%s", (brand,))
    b = store.claim(brand, "t", 180)
    assert b and b != a                                                   # a quiet job is taken over
    assert store.beat(brand, a) is False and store.replace_rows(brand, "calls", [], a) is False   # and the old one finds out
    assert store.finish(brand, a, "done") is False and store.get_sync(brand)["status"] == "running"
    calls = [lc.header("calls"), sheet_row("calls", liine(Call_Id="a", Date="11/27/2026", Outcome="Booked"), "General", TRANSCRIPT)]
    rows, lay = job.build_rows(brand, "calls", calls[0], calls[1:], LOOK, "", {})
    assert store.replace_rows(brand, "calls", rows, b, lay.sheet_team, LOOK)
    assert store.get_sync(brand)["headers"]["calls"] == lc.TEAM_COLS["calls"]
    for i in range(store.MAX_ATTEMPTS):                                   # a call the model keeps failing on is left alone
        assert [p["row_key"] for p in store.pending(brand)] == ["a"]
        store.save_ai_error(brand, "a", "truncated", rows[0]["in_hash"])
    assert store.pending(brand) == [] and store.counts(brand)["calls"]["failed"] == 1
    again, _ = job.build_rows(brand, "calls", calls[0], calls[1:], LOOK, "", store.ai_of(brand, "calls"))
    assert again[0]["ai_attempts"] == store.MAX_ATTEMPTS                  # and stays left alone after the next read
    assert store.clear_tab(brand, "calls", b) and store.counts(brand) == {} and "calls" not in store.get_sync(brand)["headers"]
    assert store.finish(brand, b, "done")


# ── Local Services Ads leads (the "LSA" tab) ──────────────────────────────────────────────────────────────────────

LSA_HEAD = ["Customer", "Job type", "Search intent", "Location", "Lead type", "Charge status", "Lead received", "Last activity", "Phone Number",
            "Lead Status", "Date_1", "WeekDay", "Month", "Vlookup", "Count"]
LSA_RAW = [["(555) 010-0001", "Botox", "Categorical", "Portsmouth", "Phone call", "Charged", "Jul 27 2026", "Jul 28 2026", "5550100001", "-"],
           ["Pat Example", "", "Brand", "Norfolk", "Message", "Not charged", "Aug 3 2026", "Aug 4 2026", "5550100002", "opportunity"],
           ["", "", "", "", "Phone call", "Charged", "", "", "", ""]]


def test_lsa_leads_keep_what_the_lead_was_and_never_the_customer_or_phone():
    rows = lc.lsa_rows(LSA_HEAD, LSA_RAW)
    assert len(rows) == 2                                                     # a row with no received date is not a lead
    a, b = rows
    assert a["received"] == dt.date(2026, 7, 27) and a["last_activity"] == dt.date(2026, 7, 28) and a["lead_type"] == "Phone call"
    assert a["charge_status"] == "Charged" and a["lead_status"] == "" and a["location"] == "Portsmouth" and a["pos"] == 2
    assert b["lead_status"] == "Opportunity" and b["search_intent"] == "Brand"
    blob = json.dumps(rows, default=str)
    for secret in ("555", "Pat Example", "(555)"):
        assert secret not in blob
    assert set(a) == {"pos", "received", "last_activity", "lead_type", "charge_status", "lead_status", "job_type", "search_intent", "location"}
    assert lc.parse_lsa_date("Sep 1 2026") == dt.date(2026, 9, 1) and lc.parse_lsa_date("9/1/2026") == dt.date(2026, 9, 1)


def test_a_practice_is_found_by_its_google_ads_id():
    assert lc.brand_for_account("6374556990")["key"] == "marietta" and lc.brand_for_account("637-455-6990")["key"] == "marietta"
    assert lc.brand_for_account("1105892184")["key"] == "pschr" and lc.brand_for_account("1") is None and lc.brand_for_account("") is None


def test_the_lsa_route_is_staff_only_finds_a_practice_and_checks_dates(monkeypatch):
    import app as appmod2
    monkeypatch.setattr(appmod2, "_liine_calls_autosync", lambda b, email: {"lsaReadAt": "2026-12-01T10:00:00+00:00", "status": "done"})
    seen = {}

    def summary(brand, start, end):
        seen.update(brand=brand, start=start, end=end)
        return {"leads": 2, "charged": 1, "tabCovers": {"first": "2026-07-27", "last": "2026-11-26", "leads": 674}}
    monkeypatch.setattr(store, "lsa_summary", summary)
    assert client_as("someone@gmail.com").get("/p2/paid-marketing/api/liine/lsa?brand=marietta").status_code in (301, 302, 403)
    c = client_as(STAFF)
    d = c.get("/p2/paid-marketing/api/liine/lsa?account=6374556990&start=2026-07-01&end=2026-07-31").get_json()
    assert seen == {"brand": "marietta", "start": "2026-07-01", "end": "2026-07-31"} and d["leads"] == 2 and "healthcare" in d["source"]
    assert "only starts on 2026-07-27" in d["note"]                          # days before the tab starts are unknown, not zero
    assert c.get("/p2/paid-marketing/api/liine/lsa?brand=marietta&start=July").status_code == 400
    assert c.get("/p2/paid-marketing/api/liine/lsa?brand=nobody").status_code == 400
    assert "not connected" in c.get("/p2/paid-marketing/api/liine/lsa?brand=kamrava").get_json()["note"]


def test_the_master_agent_is_told_where_lsa_leads_come_from():
    from tracker import master_chat as mc, vimi_catalog as vc
    s = mc.instructions(roster="r")
    assert "view lsa_leads" in s and "returns NO Local Services lead records for healthcare categories" in s and "local_services_lead_conversation" in s
    reads = {r["view"]: r for a in vc.PAID_AGENTS if a["id"] == "liine-lead-analysis" for r in a["reads"]}
    assert reads["lsa_leads"]["path"].endswith("/liine/lsa") and set(reads["lsa_leads"]["params"]) == {"brand", "account", "start", "end"}
    assert "637-455-6990" in reads["lsa_leads"]["about"]


@pytest.mark.skipif(not os.environ.get("LIINE_TEST_DATABASE_URL"), reason="no test database")
def test_lsa_leads_are_read_with_the_sheet_and_summarised_against_postgres(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["LIINE_TEST_DATABASE_URL"])
    brand = "pschr"
    with store._tx() as cur:
        cur.execute("DELETE FROM pm_liine_calls WHERE brand=%s; DELETE FROM pm_liine_call_sync WHERE brand=%s; DELETE FROM pm_liine_lsa WHERE brand=%s",
                    (brand, brand, brand))
    sheets = FakeSheets({"Liine Calls": [lc.header("calls")], "Liine Forms": [lc.header("forms")], "LSA": [LSA_HEAD] + LSA_RAW}, prompt="p")
    assert job.sync(brand, "t", False, sheets)
    st = store.get_sync(brand)
    assert st["status"] == "done" and st["lsaReadAt"] and st["counts"]["lsa"] == {"leads": 2}
    s = store.lsa_summary(brand, "2026-07-01", "2026-07-31")
    assert (s["leads"], s["charged"], s["first"]) == (1, 1, "2026-07-27") and s["byType"] == [{"value": "Phone call", "leads": 1, "charged": 1}]
    assert s["byDay"] == [{"date": "2026-07-27", "leads": 1, "charged": 1, "calls": 1, "messages": 0}] and s["tabCovers"]["leads"] == 2
    with store._tx() as cur:
        cur.execute("SELECT * FROM pm_liine_lsa WHERE brand=%s", (brand,))
        assert "5550100001" not in json.dumps(cur.fetchall(), default=str)
    del sheets.tabs["LSA"]                                                     # the tab goes: so do its leads
    assert job.sync(brand, "t", False, sheets) and store.lsa_summary(brand)["leads"] == 0 and store.get_sync(brand)["lsaReadAt"] is None
    assert store.replace_lsa(brand, [], "not-the-owner") is False


def test_the_lsa_route_waits_for_a_read_it_started_and_never_says_busy_in_a_cached_answer(monkeypatch):
    import app as appmod2
    states = [{"status": "running"}, {"status": "running"}, {"status": "failed", "error": "The platform cannot open this brand's sheet yet."}]
    monkeypatch.setattr(appmod2, "_liine_calls_autosync", lambda b, email: states[0])
    monkeypatch.setattr(store, "get_sync", lambda *a, **k: states.pop(1) if len(states) > 1 else states[-1])
    monkeypatch.setattr(appmod2.time, "sleep", lambda s: None)
    c = client_as(STAFF)
    d = c.get("/p2/paid-marketing/api/liine/lsa?brand=marietta")
    assert d.status_code == 200 and "cannot open this brand's sheet" in d.get_json()["note"]   # the failure, not "running"
    monkeypatch.setattr(appmod2, "_liine_calls_autosync", lambda b, email: {"status": "running"})
    monkeypatch.setattr(store, "get_sync", lambda *a, **k: {"status": "running"})
    monkeypatch.setattr(appmod2, "LIINE_LSA_WAIT_S", 0)
    busy = c.get("/p2/paid-marketing/api/liine/lsa?brand=marietta")
    assert busy.status_code == 409 and "still running" in busy.get_json()["error"]              # an error is never cached by the agent


# ── writing the agent's work into the sheet (2026-12-01) ────────────────────────────────────────────────────────────

def plan(rows, items):
    """lc.plan_sheet_writes over rows given as {"id", "type", "summary", "date_1"} (formulas as the sheet would read them)."""
    cols = {"call_id": [r.get("id", "") for r in rows], "lead_id": [r.get("lead", "") for r in rows]}
    for name in ("type", "summary") + lc.FILL_DOWN:
        cols[name] = [r.get(name, "") for r in rows]
    return lc.plan_sheet_writes(lc.header("calls"), cols, items)


def it(key, typ="Booked", summary="Booked a consult.", sheet_type=None, sheet_sum=None):
    return {"key": key, "type": typ, "summary": summary, "sheetType": sheet_type, "sheetSum": sheet_sum}


def test_the_agent_writes_only_where_the_team_has_not():
    rows = [{"id": "a", "type": "Opportunity", "summary": "Team's pasted summary."},              # typed by hand: left alone
            {"id": "b", "type": '=IF(AL3="", "Unknown",AL3)', "summary": "Team's pasted summary."},  # formula Type, team's summary
            {"id": "c", "type": "", "summary": "#ERROR!"},                                       # empty Type, a summary error
            {"id": "d", "type": "Booked", "summary": "Booked a consult."},                      # the agent's own, unchanged
            {"id": "e", "type": "Booked", "summary": "Old agent text."}]                        # the agent's own, read again
    p = plan(rows, [it("a"), it("b"), it("c"), it("d", sheet_type="Booked", sheet_sum=lc.text_hash("Booked a consult.")),
                    it("e", "Call Back", "New text.", sheet_type="Booked", sheet_sum=lc.text_hash("Old agent text.")), it("gone")])
    AU, AX = AT["type"], AT["summary"]
    assert p["text"] == [(3, AU, "Booked"), (4, AU, "Booked"), (4, AX, "Booked a consult."), (6, AU, "Call Back"), (6, AX, "New text.")]
    assert p["typed"] == 1 and p["missing"] == 1
    assert {k: (t, h is not None) for k, t, h in p["marks"]} == {"b": ("Booked", False), "c": ("Booked", True), "d": ("Booked", True),
                                                                   "e": ("Call Back", True)}
    assert p["rowKey"] == {3: "b", 4: "c", 6: "e"}


def test_rows_are_found_by_their_call_id_so_a_sorted_or_moved_sheet_is_written_in_the_right_place():
    rows = [{"id": "z"}, {}, {"id": "a"}, {"id": "a"}, {"lead": "L9"}]                            # a repeated Call_Id, a lead-only row
    p = plan(rows, [it("a#2"), it("lead:L9"), it("a")])
    assert [(r, v) for r, c, v in p["text"] if c == AT["type"]] == [(5, "Booked"), (6, "Booked"), (4, "Booked")]


def test_missing_formulas_are_filled_down_from_the_nearest_row_above_and_never_over_a_value():
    rows = [{"id": "x", "date_1": "=int(H2)", "category": "=VLOOKUP(AU2,AZ:BA,2,0)", "month": '=TEXT(AR2,"MMM-YY")'},
            {"id": "y"},
            {"id": "z", "month": "Nov-26"}]
    p = plan(rows, [it("z")])
    assert sorted(p["formulas"]) == sorted([(4, AT["date_1"], "=int(H4)"), (4, AT["category"], "=VLOOKUP(AU4,AZ:BA,2,0)")])


def test_filling_down_moves_relative_rows_only():
    assert lc.shift_formula('=IF(AL7238="", "Unknown",AL7238)', 4) == '=IF(AL7242="", "Unknown",AL7242)'
    assert lc.shift_formula("=ai(Prompt!$B$1,AW10)+$C2+D$3+'Tab 2'!E5", 1) == "=ai(Prompt!$B$1,AW11)+$C3+D$3+'Tab 2'!E6"
    assert lc.shift_formula('=TEXT(AR2,"AB12")+LOG10(A1)', 2) == '=TEXT(AR4,"AB12")+LOG10(A3)'


def test_a_sheet_not_shared_as_editor_says_so_and_nothing_is_remembered_as_written(monkeypatch):
    head = lc.header("calls")
    sheets = FakeSheets({"Liine Calls": [head, sheet_row("calls", liine(Call_Id="a"))]})

    class Refused(FakeSheets):
        def batchUpdate(self, spreadsheetId=None, body=None):
            raise type("HttpError", (Exception,), {"resp": NS(status=403)})("The caller does not have permission")
    marked = []
    monkeypatch.setattr(store, "to_write", lambda brand, since: [it("a")])
    monkeypatch.setattr(store, "mark_written", lambda brand, marks: marked.extend(marks))
    monkeypatch.setattr(job, "settings", lambda b: {"writeFrom": "2026-11-01", "sheetWrite": True})
    with pytest.raises(job.SheetError) as e:
        job.write_back("pschr", "sid", "Liine Calls", sheets, Refused({}))
    assert "Editor" in str(e.value) and job.SERVICE_ACCOUNT in str(e.value) and marked == []


def test_a_brand_is_read_by_the_hourly_run_when_its_sheet_changed_or_it_is_due():
    now = dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc)
    fresh = (now - dt.timedelta(hours=1)).isoformat()
    st = {"status": "done", "readAt": fresh, "eval": {"sheetSeen": "2026-12-01T10:00:00Z"}, "counts": {}}
    assert job.due(None, None, now) == "not read yet"
    assert job.due(st, "2026-12-01T10:00:00Z", now) is None
    assert job.due(st, "2026-12-01T11:30:00Z", now) == "the sheet changed"
    assert job.due(dict(st, status="running"), "2026-12-01T11:30:00Z", now) is None
    assert job.due(dict(st, status="stalled"), None, now) == "the last read stopped"
    assert job.due(dict(st, readAt=(now - dt.timedelta(hours=7)).isoformat()), None, now) == "six hours since the last read"
    waiting = dict(st, counts={"agent": {"toRead": 50, "read": 20, "failed": 0}})
    assert job.due(waiting, None, now) == "calls still waiting for the agent"
    assert job.due(dict(waiting, eval={"agentModel": ""}), None, now) is None                  # switched off: nothing to wait for


def test_the_hourly_run_reads_due_brands_one_after_another_and_one_failure_stops_nothing(monkeypatch):
    ran = []
    monkeypatch.setattr(store, "get_sync", lambda brand, s=180: None if brand in ("pschr", "epstein") else {"status": "done", "readAt": dt.datetime.now(dt.timezone.utc).isoformat(), "eval": {}, "counts": {}})

    def sync(brand, by="", **kw):
        ran.append(brand)
        if brand == "pschr":
            raise RuntimeError("boom")
    monkeypatch.setattr(job, "sync", sync)
    out = job.scheduled(drive=NS(files=lambda: (_ for _ in ()).throw(RuntimeError("no drive"))))
    assert ran == ["pschr", "epstein"] and out["pschr"].startswith("failed") and out["epstein"] == "not read yet" and out["garramone"] is None
    assert "millard" not in out                                                                   # no sheet


def test_sheet_writing_is_admin_only_and_the_hourly_run_needs_the_secret(monkeypatch):
    monkeypatch.setattr(job, "start", lambda *a, **k: True)
    calls = []
    monkeypatch.setattr(job, "set_sheet_write", lambda *a: calls.append(a))
    monkeypatch.setattr(job, "start_scheduled", lambda *a: calls.append("scheduled"))
    path = "/p2/paid-marketing/api/liine/calls/sheet-write"
    assert client_as(STAFF).post(path, json={"brand": "pschr", "on": True}).status_code == 403
    assert client_as(ADMIN).post(path, json={"brand": "pschr", "on": "yes"}).status_code == 400
    assert client_as(ADMIN).post(path, json={"brand": "pschr", "on": True, "from": "1 Nov"}).status_code == 400
    assert client_as(ADMIN).post(path, data="brand=pschr").status_code == 415
    assert client_as(ADMIN).post(path, json={"brand": "pschr", "on": True, "from": "2026-11-23"}).status_code == 200
    assert calls == [("pschr", True, "2026-11-23")]
    sched = "/p2/paid-marketing/api/liine/calls/scheduled"
    monkeypatch.delenv("MONITOR_ALERT_SECRET", raising=False)
    assert appmod.app.test_client().post(sched, headers={"X-Monitor-Secret": ""}).status_code == 403
    monkeypatch.setenv("MONITOR_ALERT_SECRET", "s3cret")
    assert appmod.app.test_client().post(sched, headers={"X-Monitor-Secret": "wrong"}).status_code == 403
    assert appmod.app.test_client().post(sched, headers={"X-Monitor-Secret": "s3cret"}, json={}).status_code == 202
    assert calls[-1] == "scheduled"


def test_last_weeks_monday_is_where_writing_starts_by_default():
    assert job.default_write_from(dt.date(2026, 12, 1)) == "2026-11-23"
    assert job.default_write_from(dt.date(2026, 11, 30)) == "2026-11-23"

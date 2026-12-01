"""Liine Call Log: every call, online booking and form fill Liine sends to a brand's weekly Google Sheet, as one table.

Each brand has a Google Sheet ("PSCHR - Weekly data", "Marietta - Weekly data", ...) with two tabs the team keeps:

  Liine Calls   calls and online bookings
  Liine Forms   form fills

Columns A to AQ (Call_Id ... Session_Guid) are written there by Liine. The columns after them are the team's own work, which this
agent now does. They are found by their header, because the brands' sheets do not put them in the same place (PSCHR has an empty
column before the lookup table, Marietta has none, Garramone's form tab has no Vlookup or Email column):

  Date_1            =INT(H)                         the day
  WeekDay           =Date_1-WEEKDAY(Date_1,2)+1     the Monday of that week
  Month             =TEXT(Date_1,"MMM-YY")
  Type              Calls: read from the summary (the team set it by hand); with no transcript, =IF(Outcome="","Unknown",Outcome)
                    Forms: =IF(Outcome="","Unknown",Outcome), or what the team typed over it
  Category          =VLOOKUP(Type, the "Lead Status look" -> "Type of the Call" table, 2, 0)
  Transcript        Calls: the call's transcript ("No Transcript" when there is none)
  Summary           Calls: a 3 to 4 line summary of the transcript, written by Claude with the team's own prompt (tab "Prompt", B1)
  Vlookup           Forms: =VLOOKUP(Email, the Email column, 1, 0), the lead's email when it is in the team's list, else #N/A
  Lead Status look, Type of the Call    the lookup table (in the rows at the top, as the sheet has it)
  any other column  copied as it is (the forms' Email list, an empty spacer column)

The transcript: the Call_Transcript link opens the call in Liine, which needs a Liine login the platform does not have. Until Liine
puts the transcript text in its own export, the transcript is the one the team pastes into the Transcript column. When Liine adds a
transcript column to A:AQ, it is used first and nothing else has to change (see `transcript_of`).

This module is pure: no network, no database. tracker/liine_calls_job.py reads the sheet and runs the model;
tracker/liine_calls_store.py keeps the rows.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re

# ── the columns ───────────────────────────────────────────────────────────────────────────────────────────────────────

LIINE_COLS = [
    "Call_Id", "Lead_Id", "Call_Type", "Interaction_Type", "Status", "Direction", "Pending_Liine_Review", "Date", "Time", "Name",
    "Email", "Phone_Number", "start_time", "Initial_Location", "Last_Touch_Location", "Duration", "Initial_Marketing_Channel",
    "Last_Touch_Marketing_Channel", "Last_Touch_Landing_Url", "Last_Touch_Referrer_Url", "Last_Touch_Campaign",
    "Last_Touch_Content", "Last_Touch_Keyword", "Last_Touch_Medium", "Last_Touch_Source", "Initial_Landing_Url",
    "Initial_Referrer_Url", "Initial_Campaign", "Initial_Content", "Initial_Keyword", "Initial_Medium", "Initial_Source",
    "First_Time_Interaction", "Tracking_Number", "Agent", "initial_division", "last_touch_division", "Outcome",
    "Reason_Not_Booked", "Intent_Level", "Call_Transcript", "Helper_Cell", "Session_Guid",
]                                                                       # A .. AQ (43)
N_LIINE = len(LIINE_COLS)
# The team's columns when a tab has no header row to read them from (PSCHR's layout on 2026-11-30).
TEAM_COLS = {
    "calls": ["Date_1", "WeekDay", "Month", "Type", "Category", "Transcript", "Summary", "", "Lead Status look", "Type of the Call"],
    "forms": ["Date_1", "WeekDay", "Month", "Type", "Category", "Vlookup", "Email", "", "Lead Status look", "Type of the Call"],
}
TABS = {"calls": "Liine Calls", "forms": "Liine Forms"}
LOOKUP_COLS = ("lead status look", "type of the call")
# Headers that would be Liine's own transcript TEXT (not the Call_Transcript link), if Liine adds one to its export.
TRANSCRIPT_TEXT_COLS = ("transcript", "transcript_text", "call_transcript_text", "transcription", "call_transcription")


def letter(i):
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


class Layout:
    """A tab's columns: Liine's 43, then the team's as the brand's sheet has them. A calls tab always gets a Transcript and a
    Summary column (added at the end when the sheet has none), so the agent's work has somewhere to go."""

    def __init__(self, tab, team_head=None):
        self.tab = tab
        team = [str(h if h is not None else "").strip() for h in (TEAM_COLS[tab] if team_head is None else team_head)]
        while team and not team[-1]:
            team.pop()
        names = [t.lower() for t in team]
        self.sheet_team = list(team)                                     # as the sheet has it, for copying its cells
        if tab == "calls":
            for need in ("Transcript", "Summary"):
                if need.lower() not in names:
                    team.append(need)
                    names.append(need.lower())
        self.team = team
        self.header = LIINE_COLS + team
        self.width = len(self.header)
        self._pos = {}
        for i, n in enumerate(names):
            if n:
                self._pos.setdefault(n, N_LIINE + i)

    def pos(self, name):
        """The 0-based position of a team column by its header (any case), or None."""
        return self._pos.get((name or "").lower())

    def to_json(self):
        return list(self.team)


def header(tab):
    """The headers of a tab in the default (PSCHR) layout."""
    return Layout(tab).header


# Positions (0-based) of Liine's columns this agent uses. They are fixed: Liine's columns are put in this order whatever order the
# sheet has them in.
C_ID, C_LEAD, C_CTYPE, C_ITYPE = 0, 1, 2, 3
C_DATE, C_TIME, C_NAME, C_EMAIL, C_PHONE, C_DURATION = 7, 8, 9, 10, 11, 15
C_OUTCOME, C_RNB, C_LINK = 37, 38, 40

# The lookup tables as the PSCHR sheet had them on 2026-11-30. A tab's own table is read on every sync and wins; these are only
# used when a tab has none.
DEFAULT_LOOKUP = {
    "calls": [("Not Booked", "General"), ("General", "General"), ("Opportunity", "Opportunity"), ("Responded", "Opportunity"),
              ("Unknown", "Unknown"), ("Booked", "Opportunity"), ("Booked Later", "Opportunity"), ("Wrong", "Wrong"),
              ("Call Back", "Call Back"), ("Reschedule", "Reschedule"), ("Job Inquiry", "Job Inquiry")],
    "forms": [("General", "General"), ("Responded", "Opportunity"), ("Unknown", "Unknown"), ("Wrong", "Wrong"),
              ("Call Back", "Call Back"), ("Not Booked", "Unknown"), ("Opportunity", "Opportunity"), ("Reschedule", "Reschedule"),
              ("Job Inquiry", "Job Inquiry"), ("Booked Later", "Opportunity"), ("Booked", "Opportunity")],
}

# What the agent may set Type to on a call. "Responded" is a form status and is left out.
CALL_TYPES = ["Booked Later", "Booked", "Reschedule", "Not Booked", "Opportunity", "Call Back", "General", "Wrong", "Job Inquiry",
              "Unknown"]

NO_TRANSCRIPT = "No Transcript"
NO_TRANSCRIPT_SUMMARY = "No transcript is available for this call record, so the caller, the reason for the call and its outcome cannot be determined from it."
NA = "#N/A"

# ── the brands ───────────────────────────────────────────────────────────────────────────────────────────────────────────

# The brands (Google Ads account names and ids as the team listed them; Liine's practice id). Only a brand with a sheet can be
# read; the others are shown as waiting for their sheet. Adding one is one line: its sheet id. Every sheet below is owned by
# sajjan@ and named "<Brand> - Weekly data".
BRANDS = [
    {"key": "pschr", "name": "Plastic Surgery Center of Hampton Roads", "short": "PSCHR", "liine": 895,
     "googleAds": ["110-589-2184"], "sheet": "10xpjTDOdiSET9LOfgCHsMyBho1eO-AOhiAUOSOJ1Q0I"},
    {"key": "epstein", "name": "Epstein & Bared", "short": "Epstein", "liine": 1005, "googleAds": ["130-058-6568"],
     "sheet": "1pBQ1MgHCKEWTHbLTiIcIIIbh2VEruH4erjFrjTGhK80"},
    {"key": "garramone", "name": "Garramone Plastic Surgery", "short": "Garramone", "liine": 1207,
     "googleAds": ["590-575-3505", "147-240-7899"], "sheet": "1kVP5A0itC_KIK5bl79cxMr54q9JRXMopLeGwxE_44Hs"},
    {"key": "inspire", "name": "Inspire Aesthetics", "short": "Inspire", "liine": 945,
     "googleAds": ["188-790-0641", "768-055-9090", "602-278-4848"], "sheet": "1pAFa0fYpJpuwPg2lcPw-jc6pv3FaZb636OFFyBgcugQ"},
    {"key": "marietta", "name": "Marietta Plastic Surgery Georgia", "short": "Marietta", "liine": 921,
     "googleAds": ["637-455-6990"], "sheet": "1mBnEeWUzVRJGPJzsFX-KRx-N5WZZ5xTNqlhd4Jm3p_s"},
    {"key": "southern", "name": "Southern Coastal", "short": "Southern Coastal", "liine": 960, "googleAds": ["204-873-3325"],
     "sheet": "1ssV8LRH6nUDEMX4-5WTbuCZBbqXrDMxv5ZKCZcJ0hpM"},
    {"key": "shapiro", "name": "Shapiro Aesthetic Plastic Surgery", "short": "Shapiro", "liine": 959, "googleAds": [],
     "sheet": "1CAnGytZF8xJaY5igRhL1eGNIe8P5c1tBQfS7M44RaKQ"},
    {"key": "millard", "name": "Millard Plastic Surgery", "short": "Millard", "liine": 1354,
     "googleAds": ["409-270-1899", "181-292-1547"], "sheet": ""},
    {"key": "kamrava", "name": "Kamrava", "short": "Kamrava", "liine": None, "googleAds": ["882-001-3762"], "sheet": ""},
]
BRAND_KEY = re.compile(r"^[a-z0-9_-]{1,32}$")


def brand(key):
    for b in BRANDS:
        if b["key"] == key:
            return b
    return None


# ── reading the sheet's rows ─────────────────────────────────────────────────────────────────────────────────────────────

def _s(v):
    return "" if v is None else str(v)


class SheetHead:
    """A tab's header row: where Liine's columns are (by name, so a column Liine adds or moves shifts nothing), and the team's
    columns, which are the ones after Session_Guid (the last Liine column)."""

    def __init__(self, head):
        head = [_s(h).strip() for h in head]
        self.end = head.index("Session_Guid") if "Session_Guid" in head else N_LIINE - 1
        self.liine = {}
        for i, h in enumerate(head[:self.end + 1]):
            self.liine.setdefault(h.lower(), i)
        self.team = head[self.end + 1:]
        self.text_col = None                                    # a transcript TEXT column in Liine's part (the link does not count)
        for name in TRANSCRIPT_TEXT_COLS:
            if name in self.liine:
                self.text_col = self.liine[name]
                break

    def has_liine(self):
        return "call_id" in self.liine

    def team_index(self, name):
        n = (name or "").lower()
        for j, h in enumerate(self.team):
            if h.lower() == n:
                return j
        return None

    def split(self, raw):
        """One sheet row as (the 43 Liine cells in A..AQ order, the team's cells in the sheet's order, Liine's transcript text)."""
        raw = [_s(v) for v in raw]
        get = lambda i: raw[i] if i is not None and i < len(raw) else ""  # noqa: E731
        cells = [get(self.liine.get(c.lower())) for c in LIINE_COLS]
        team = [get(self.end + 1 + j) for j in range(len(self.team))]
        return cells, team, get(self.text_col)

    def column(self, raw_rows, name):
        """Every row's value in a team column, by header."""
        j = self.team_index(name)
        if j is None:
            return []
        i = self.end + 1 + j
        return [_s(r[i]).strip() if i < len(r) else "" for r in raw_rows]


def team_value(head_team, team, name):
    """A team cell by its header in the sheet's own team columns."""
    n = (name or "").lower()
    for j, h in enumerate(head_team):
        if h.lower() == n:
            return (team[j] if j < len(team) else "") or ""
    return ""


def transcript_of(cells, pasted="", liine_text=""):
    """The call's transcript, or "" when there is none.

    1. A transcript text column in Liine's export (once Liine adds it).
    2. The Call_Transcript cell itself, if Liine ever puts the text there instead of a link.
    3. The transcript the team pasted ("No Transcript", in any case, means none).
    """
    for t in (liine_text, cells[C_LINK], pasted):
        t = (t or "").strip()
        if t and t.lower() != NO_TRANSCRIPT.lower() and len(t) > 20 and not re.match(r"^https?://\S*$", t):
            return t
    return ""


def is_blank(cells):
    return not any((c or "").strip() for c in cells)


def row_keys(rows):
    """A stable key per row: the Call_Id, with #2, #3 ... for a Call_Id that appears again, or the Lead_Id / position when the
    row has none."""
    seen = {}
    out = []
    for i, cells in enumerate(rows):
        base = (cells[C_ID] or "").strip() or ("lead:" + cells[C_LEAD].strip() if (cells[C_LEAD] or "").strip() else "row:%d" % i)
        seen[base] = seen.get(base, 0) + 1
        out.append(base if seen[base] == 1 else "%s#%d" % (base, seen[base]))
    return out


# ── the formula columns ──────────────────────────────────────────────────────────────────────────────────────────────────

def parse_date(s):
    """The Date column (H): 05/30/2025, 5/30/2025, 2025-05-30 or a sheet serial number. None when it is not a date."""
    s = (s or "").strip()
    if not s:
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
        try:
            return dt.datetime.strptime(s.split(" ")[0].split("T")[0], fmt).date()
        except ValueError:
            pass
    if re.match(r"^\d{5}(\.\d+)?$", s):                                   # a serial: days since 1899-12-30
        return dt.date(1899, 12, 30) + dt.timedelta(days=int(float(s)))
    return None


def week_start(d):
    """=Date_1-WEEKDAY(Date_1,2)+1: the Monday of the week."""
    return d - dt.timedelta(days=d.weekday()) if d else None


def month_label(d):
    """=TEXT(Date_1,"MMM-YY"): May-25."""
    return d.strftime("%b-%y") if d else ""


def sheet_date(d):
    """A date as the sheet shows it in Date_1 and WeekDay: 5/30/2025."""
    return "%d/%d/%d" % (d.month, d.day, d.year) if d else ""


def sort_time(t):
    """Liine's Time as a sortable 24-hour HH:MM:SS (it is 14:25:30 today; 2:25:30 PM and 9:05 are read too)."""
    t = (t or "").strip()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            return dt.datetime.strptime(t, fmt).strftime("%H:%M:%S")
        except ValueError:
            pass
    return t


def formula_type(outcome):
    """=IF(Outcome="","Unknown",Outcome)."""
    return (outcome or "").strip() or "Unknown"


def lookup(table, value):
    """=VLOOKUP(value, table, 2, 0): exact but not case-sensitive, like Sheets; #N/A when it is not in the table."""
    v = (value or "").strip().lower()
    for k, cat in table:
        if (k or "").strip().lower() == v:
            return cat
    return NA


def derive(lay, cells, team, transcript, lookup_table, emails=frozenset(), ai=None):
    """(the row's cells in the layout's order, {type, category, month, summary}).

    `team` is the row's team cells in the sheet's order (lay.sheet_team). `ai` is {"summary", "type"} once the agent has read
    the call's transcript; until then (or with no transcript) the Type is what the team's sheet has, or the formula's answer.
    """
    d = parse_date(cells[C_DATE])
    team_type = team_value(lay.sheet_team, team, "type").strip()
    summary = None
    if lay.tab == "calls":
        if transcript and ai and ai.get("summary"):
            summary, typ = ai["summary"], ai.get("type") or team_type or formula_type(cells[C_OUTCOME])
        elif transcript:                                         # the agent has not read it: the sheet's own summary meanwhile
            summary, typ = team_value(lay.sheet_team, team, "summary"), team_type or formula_type(cells[C_OUTCOME])
        else:
            summary, typ = NO_TRANSCRIPT_SUMMARY, team_type or formula_type(cells[C_OUTCOME])
    else:
        typ = team_type or formula_type(cells[C_OUTCOME])
    cat = lookup(lookup_table, typ)
    email = (cells[C_EMAIL] or "").strip()
    computed = {"date_1": sheet_date(d), "weekday": sheet_date(week_start(d)), "month": month_label(d), "type": typ,
                "category": cat}
    if lay.tab == "calls":
        computed.update({"transcript": transcript or NO_TRANSCRIPT, "summary": summary})
    else:
        # VLOOKUP(Email, the Email list, 1, 0) answers with the list's own entry (its case), not the lead's.
        hit = emails.get(email.lower()) if isinstance(emails, dict) else (email if email.lower() in emails else None)
        computed["vlookup"] = hit if email and hit else NA
    out = list(cells)
    for j, h in enumerate(lay.team):
        n = h.lower()
        if n in computed:
            out.append(computed[n])
        elif n in LOOKUP_COLS:
            out.append("")                                       # the table is written once, at the top (see the export)
        else:
            out.append(team[j] if j < len(team) and j < len(lay.sheet_team) else "")   # copied as it is
    return out, {"type": typ, "category": cat, "month": computed["month"], "summary": summary}


# ── writing the agent's work back into the sheet ─────────────────────────────────────────────────────────────────────────
#
# Once the team has pasted a call's transcript, everything after it is the agent's: it writes the call's Summary and Type into
# the brand's own sheet (the Category column is the sheet's VLOOKUP and follows the Type) and fills down the sheet's own formulas
# (Date_1, WeekDay, Month, Category) on a row that has none yet. What the team typed is never overwritten:
#
#   Type      written when the cell is empty, still the sheet's formula, or holds what the agent wrote there before
#   Summary   written on such a row when the cell is empty, a formula (the =ai() one), an error, or the agent's own earlier text;
#             a summary the team pasted in is kept
#   formulas  copied from the nearest row above that has one, into an EMPTY cell only
#
# Only calls on or after the brand's "write from" day are written (the weeks before it are the team's finished work).

FILL_DOWN = ("date_1", "weekday", "month", "category")
_REF = re.compile(r'"[^"]*"|\'[^\']*\'!|(?<![A-Za-z0-9_.$])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\d(A-Za-z_])')


def shift_formula(f, delta):
    """A formula moved `delta` rows down, as Sheets does when it is filled down: every relative row number in a cell reference
    moves (Prompt!B1 too); absolute ones ($2), text in double quotes and a quoted sheet name ('Sheet 2'!) do not."""
    def one(m):
        if m.group(4) is None:                                          # a quoted text or sheet name
            return m.group(0)
        if m.group(3):
            return m.group(0)
        return "%s%s%s" % (m.group(1), m.group(2), int(m.group(4)) + delta)
    return _REF.sub(one, f)


def text_hash(s):
    return hashlib.sha1((s or "").strip().encode("utf-8")).hexdigest()[:16]


def _agent_may_fill(raw, ours, is_summary=False):
    v = (raw or "").strip()
    if not v or v.startswith("="):
        return True
    if is_summary and (v.startswith("#") or v.lower().startswith("loading")):
        return True                                                    # an error or a formula still working: no one wrote it
    return bool(ours) and (text_hash(v) == ours if is_summary else v == ours)


def plan_sheet_writes(head_row, cols, items):
    """What to write into one calls tab.

    `cols` holds the tab's data rows (row 2 down) as read just now, one list per column: "call_id" and "lead_id" (values) and
    "type", "summary" and the FILL_DOWN columns (as formulas, so a formula reads "=..."). `items` are the calls the agent has
    read: {"key", "type", "summary", "sheetType", "sheetSum"} (sheetType / sheetSum: what the agent wrote before, or None).

    Returns {"text": [(row, col, value)], "formulas": [(row, col, formula)], "marks": [(key, type or None, summary hash or None)],
    "rowKey": {row: key} for the rows with text to write,
    "typed": calls left alone because the team typed their Type, "missing": calls no longer in the sheet}. Rows are sheet row
    numbers (1 = the header), columns 0-based.
    """
    head = SheetHead(head_row)

    def col_of(name):
        j = head.team_index(name)
        return None if j is None else head.end + 1 + j

    c_type, c_sum = col_of("type"), col_of("summary")
    out = {"text": [], "formulas": [], "marks": [], "rowKey": {}, "typed": 0, "missing": 0}
    if c_type is None:
        return out
    ids, leads = cols.get("call_id") or [], cols.get("lead_id") or []
    n = max(len(ids), len(leads))
    synth = []
    for i in range(n):
        cells = [""] * N_LIINE
        cells[C_ID] = ids[i] if i < len(ids) else ""
        cells[C_LEAD] = leads[i] if i < len(leads) else ""
        synth.append(cells)
    where = {}
    for i, k in enumerate(row_keys(synth)):
        if not k.startswith("row:") and (synth[i][C_ID].strip() or synth[i][C_LEAD].strip()):
            where[k] = i

    def cell(name, i):
        v = cols.get(name) or []
        return str(v[i]) if i < len(v) and v[i] is not None else ""

    for it in items:
        i = where.get(it["key"])
        if i is None:
            out["missing"] += 1
            continue
        row = i + 2
        typ, summary = (it.get("type") or "").strip(), (it.get("summary") or "").strip()
        if not typ or not _agent_may_fill(cell("type", i), it.get("sheetType")):
            out["typed"] += 1
            continue
        mark_t = mark_s = None
        if cell("type", i).strip() != typ:
            out["text"].append((row, c_type, typ))
            out["rowKey"][row] = it["key"]
        mark_t = typ
        if c_sum is not None and summary and _agent_may_fill(cell("summary", i), it.get("sheetSum"), True):
            if cell("summary", i).strip() != summary:
                out["text"].append((row, c_sum, summary))
                out["rowKey"][row] = it["key"]
            mark_s = text_hash(summary)
        out["marks"].append((it["key"], mark_t, mark_s))
        for name in FILL_DOWN:
            c = col_of(name)
            if c is None or cell(name, i).strip():
                continue
            for up in range(i - 1, -1, -1):                            # the nearest formula above, moved down to this row
                f = cell(name, up).strip()
                if f.startswith("="):
                    out["formulas"].append((row, c, shift_formula(f, i - up)))
                    break
    return out


# ── the model ────────────────────────────────────────────────────────────────────────────────────────────────────────────

# The team's prompt from the sheet's "Prompt" tab (B1), as it was on 2026-11-30. The prompt in the sheet is read on every sync
# and used when it is there, so the team can still change it there.
DEFAULT_PROMPT = """Analyze the following call transcript from a plastic surgery / skin clinic and generate a concise but comprehensive summary in strictly 3-4 lines (not more).

The summary must accurately identify and include, where applicable:

Call Classification

Call type: New enquiry, existing enquiry, appointment booking, appointment confirmation, reschedule, cancellation, post-procedure concern, pricing enquiry, referral, general information, voicemail/IVR, wrong number, sales/vendor call, or internal/admin call

Patient & Enquiry Details

Patient status: New patient or existing patient

Service / procedure discussed (e.g., consult, filler, laser, surgery, post-op concern, pricing, referral)

Any relevant medical or procedural context mentioned (age, prior surgery, condition, urgency, insurance mention, etc.)

Action & Outcome

What action was taken (appointment booked/confirmed/rescheduled/cancelled, referred out, information provided, callback requested, no action)

Final call outcome (resolved, pending follow-up, referred elsewhere, no booking made, voicemail, dropped call)

Important Rules

Cover all key details even if the call is short

If the call is IVR, voicemail, wrong number, or incomplete, clearly state that

Do not invent or assume missing information

Maintain a neutral, professional, HIPAA-safe tone

Output must be 3-4 lines only, no bullet points, no headings, no extra commentary"""

# How the team sets Type, written from the PSCHR sheet (2026-11-30): what the team typed on 7,241 calls against Liine's own
# outcome and call type. Liine's outcome decides first (on the calls Liine marked Booked the team keeps Booked; on Not Booked it
# mostly says Opportunity; with no outcome it almost never says Booked or Opportunity), then what the caller wanted.
TYPE_RULES = """Then choose the call's Type: exactly one label. Liine has already decided whether the call was a booking opportunity: its outcome is given with the transcript. Start from it.

A. Liine's outcome is "Booked Later": the Type is Booked Later.

B. Liine's outcome is "Booked": the Type is Booked, unless the transcript shows the call was plainly not about booking (a wrong number, a sales call, a job enquiry: then that label).

C. Liine's outcome is "Not Booked" (Liine saw a chance to book and nothing was booked):
   - Opportunity: the usual answer. The caller wanted a service, consultation, treatment or price and nothing was booked: still deciding, checking dates, needs records or a clearance first, the transfer was not answered, a message was taken, the call dropped.
   - Call Back: the caller is mainly waiting to be called back about an existing matter (a question for a nurse or doctor, a result, a form), not asking for a new service.
   - Reschedule: the caller wanted to move an existing appointment.
   - Not Booked: the caller was told plainly it cannot happen and accepted that: the treatment is not offered, they are not a candidate, their insurance is not accepted.
   - General: the call was not really about booking anything new: an existing patient's question, billing, records, a post-op concern.

D. Liine gave no outcome (Liine did not see a booking opportunity). Do not use Booked, Booked Later or Not Booked here:
   - Reschedule: the caller wanted to move an existing appointment to another day or time, or said they cannot make it (even when a new time was set on the call, or they left a voicemail about it).
   - Call Back: the caller left a message or asked to be called back about an existing matter and is waiting for that call.
   - Opportunity: only a voicemail or message from someone asking for a NEW appointment, consultation or treatment.
   - General: everything else with a real purpose, mostly existing patients: questions, post-op or medical concerns, prescriptions, billing, records, directions, hours, confirming an appointment, cancelling without rebooking, booking a routine follow-up.
   - Wrong: a wrong number, a sales or vendor call, spam or a scam, another business, or a caller who never meant to reach this practice.
   - Job Inquiry: about a job, an application, employment verification or a reference.
   - Unknown: what the caller wanted cannot be told: IVR or voicemail with no message, silence, a dropped or cut-off call, a transcript too short or garbled to understand.

Wrong, Job Inquiry and Unknown apply under B and C too when the transcript plainly shows them."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "The 3 to 4 line summary."},
        "type": {"type": "string", "enum": CALL_TYPES},
    },
    "required": ["summary", "type"],
    "additionalProperties": False,
}
MAX_TRANSCRIPT_CHARS = 40000


def system_prompt(team_prompt=None):
    p = (team_prompt or "").strip() or DEFAULT_PROMPT
    return ("You read phone call transcripts for a plastic surgery practice and do two things.\n\n"
            "First, write the summary, following these instructions exactly:\n\n" + p + "\n\n" + TYPE_RULES +
            "\n\nReply with JSON only: the summary and the type.")


def user_prompt(cells, transcript):
    t = transcript if len(transcript) <= MAX_TRANSCRIPT_CHARS else transcript[:MAX_TRANSCRIPT_CHARS] + "\n[transcript cut here]"
    meta = [("Liine call type", cells[C_CTYPE]), ("Liine outcome", cells[C_OUTCOME] or "(none)"),
            ("Liine reason not booked", cells[C_RNB] or "(none)"), ("Interaction", cells[C_ITYPE]),
            ("Call length (seconds)", cells[C_DURATION])]
    return "\n".join("%s: %s" % kv for kv in meta) + "\n\nTranscript:\n" + t


def input_hash(cells, transcript, team_prompt=None):
    """What the summary and Type depend on. When any of it changes the call is read again."""
    h = hashlib.sha256()
    for part in (transcript, cells[C_CTYPE], cells[C_OUTCOME], cells[C_RNB], cells[C_ITYPE], cells[C_DURATION],
                 (team_prompt or "").strip() or DEFAULT_PROMPT, TYPE_RULES):
        h.update((part or "").encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:32]


EM_DASH, EN_DASH = chr(0x2014), chr(0x2013)


def clean_summary(s):
    """The model's summary: no em dashes (the team's house rule), no surrounding blank lines."""
    s = re.sub(r"\s*" + EM_DASH + r"\s*", ", ", s or "").replace(EN_DASH, "-").strip()
    return re.sub(r"\n{3,}", "\n\n", s)


def check_type(t):
    t = (t or "").strip()
    for c in CALL_TYPES:
        if c.lower() == t.lower():
            return c
    return "Unknown"


# ── Local Services Ads leads (the "LSA" tab) ─────────────────────────────────────────────────────────────────────────────
#
# The team exports each brand's Local Services Ads leads from Google's Local Services dashboard into an "LSA" tab of the same
# weekly sheet: one row per lead. Google's API gives no lead records for healthcare categories (its documentation: "Data from
# leads where the category_id is part of a healthcare category are not available"), so for these practices this tab is the
# only lead-level source. The customer and the phone number are never kept: only what the lead was, when, and whether it was
# charged.

LSA_TAB = "LSA"
LSA_KEEP = {"job type": "job_type", "search intent": "search_intent", "location": "location", "lead type": "lead_type",
            "charge status": "charge_status", "lead received": "received", "last activity": "last_activity", "lead status": "lead_status"}
LSA_DROP = ("customer", "phone number")                                  # personal details: read past, never stored


def parse_lsa_date(s):
    """The LSA dashboard's dates: 'Jul 27 2026' (also 7/27/2026 or 2026-07-27)."""
    s = re.sub(r"\s+", " ", (s or "").strip())
    for fmt in ("%b %d %Y", "%B %d %Y", "%b %d, %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return parse_date(s)


def lsa_rows(head, raw_rows):
    """The leads of an LSA tab as dicts (job_type, search_intent, location, lead_type, charge_status, received, last_activity,
    lead_status, pos), without the customer or phone number. Rows with no received date are left out."""
    head = [_s(h).strip().lower() for h in head]
    at = {name: head.index(h) for h, name in LSA_KEEP.items() if h in head}
    out = []
    for i, r in enumerate(raw_rows):
        get = lambda name: (_s(r[at[name]]).strip() if name in at and at[name] < len(r) else "")  # noqa: E731
        received = parse_lsa_date(get("received"))
        if not received:
            continue
        status = get("lead_status")
        out.append({"pos": i + 2, "received": received, "last_activity": parse_lsa_date(get("last_activity")),
                    "lead_type": get("lead_type"), "charge_status": get("charge_status"),
                    "lead_status": "" if status in ("-", "_") else status.capitalize() if status.islower() else status,
                    "job_type": get("job_type"), "search_intent": get("search_intent"), "location": get("location")})
    return out


def brand_for_account(account):
    """The brand a Google Ads customer id belongs to (any formatting), or None."""
    digits = re.sub(r"\D", "", str(account or ""))
    for b in BRANDS:
        if any(re.sub(r"\D", "", g) == digits for g in b["googleAds"]) and digits:
            return b
    return None

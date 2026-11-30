"""Liine Call Log: every call, online booking and form fill Liine sends to a brand's weekly Google Sheet, as one table.

Each brand has a Google Sheet (for PSCHR: "PSCHR - Weekly data") with two tabs the team keeps:

  Liine Calls   calls and online bookings
  Liine Forms   form fills

Columns A to AQ (Call_Id ... Session_Guid) are written there by Liine. Everything after AQ is the team's own work, which this
agent now does:

  AR Date_1     =INT(H)                          the day
  AS WeekDay    =AR-WEEKDAY(AR,2)+1              the Monday of that week
  AT Month      =TEXT(AR,"MMM-YY")
  AU Type       Calls: read from the summary (the team set it by hand); with no transcript, =IF(AL="","Unknown",AL)
                Forms: =IF(AL="","Unknown",AL), or what the team typed over it
  AV Category   =VLOOKUP(AU,AZ:BA,2,0)           the "Lead Status look" -> "Type of the Call" table in AZ:BA
  AW            Calls: the call's transcript ("No Transcript" when there is none)
                Forms: "Vlookup" =VLOOKUP(K,AX:AX,1,0), the lead's email when it is in the list in AX, else #N/A
  AX            Calls: a 3 to 4 line summary of the transcript, written by Claude with the team's own prompt (tab "Prompt", B1)
                Forms: "Email", a list the team keeps (copied as it is)
  AY            empty
  AZ:BA         the lookup table (copied as it is)

The transcript: the AO link opens the call in Liine, which needs a Liine login the platform does not have. Until Liine puts the
transcript text in its own export, the transcript is the one the team pastes into AW. When Liine adds a transcript column to
A:AQ, it is used first and nothing else has to change (see `transcript_of`).

This module is pure: no network, no database. tracker/liine_calls_job.py reads the sheet and runs the model;
tracker/liine_calls_store.py keeps the rows.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re

# ── the columns, exactly as the sheet has them ────────────────────────────────────────────────────────────────────────────

LIINE_COLS = [
    "Call_Id", "Lead_Id", "Call_Type", "Interaction_Type", "Status", "Direction", "Pending_Liine_Review", "Date", "Time", "Name",
    "Email", "Phone_Number", "start_time", "Initial_Location", "Last_Touch_Location", "Duration", "Initial_Marketing_Channel",
    "Last_Touch_Marketing_Channel", "Last_Touch_Landing_Url", "Last_Touch_Referrer_Url", "Last_Touch_Campaign",
    "Last_Touch_Content", "Last_Touch_Keyword", "Last_Touch_Medium", "Last_Touch_Source", "Initial_Landing_Url",
    "Initial_Referrer_Url", "Initial_Campaign", "Initial_Content", "Initial_Keyword", "Initial_Medium", "Initial_Source",
    "First_Time_Interaction", "Tracking_Number", "Agent", "initial_division", "last_touch_division", "Outcome",
    "Reason_Not_Booked", "Intent_Level", "Call_Transcript", "Helper_Cell", "Session_Guid",
]                                                                       # A .. AQ (43)
TEAM_COLS = {
    "calls": ["Date_1", "WeekDay", "Month", "Type", "Category", "Transcript", "Summary", "", "Lead Status look", "Type of the Call"],
    "forms": ["Date_1", "WeekDay", "Month", "Type", "Category", "Vlookup", "Email", "", "Lead Status look", "Type of the Call"],
}                                                                       # AR .. BA (10)
TABS = {"calls": "Liine Calls", "forms": "Liine Forms"}


def header(tab):
    """The 53 headers A..BA of a tab, as the sheet has them."""
    return LIINE_COLS + TEAM_COLS[tab]


def letter(i):
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# Positions (0-based) of the columns this agent uses.
C_ID, C_LEAD, C_CTYPE, C_ITYPE = 0, 1, 2, 3
C_DATE, C_TIME, C_NAME, C_EMAIL, C_PHONE, C_DURATION = 7, 8, 9, 10, 11, 15
C_OUTCOME, C_RNB, C_LINK = 37, 38, 40
C_AR, C_AS, C_AT, C_AU, C_AV, C_AW, C_AX, C_AY, C_AZ, C_BA = range(43, 53)
WIDTH = 53

# The AZ:BA tables as the sheet had them on 2026-11-30. The sheet's own table is read on every sync and wins; these are only
# used when a tab has none.
DEFAULT_LOOKUP = {
    "calls": [("Not Booked", "General"), ("General", "General"), ("Opportunity", "Opportunity"), ("Responded", "Opportunity"),
              ("Unknown", "Unknown"), ("Booked", "Opportunity"), ("Booked Later", "Opportunity"), ("Wrong", "Wrong"),
              ("Call Back", "Call Back"), ("Reschedule", "Reschedule"), ("Job Inquiry", "Job Inquiry")],
    "forms": [("General", "General"), ("Responded", "Opportunity"), ("Unknown", "Unknown"), ("Wrong", "Wrong"),
              ("Call Back", "Call Back"), ("Not Booked", "Unknown"), ("Opportunity", "Opportunity"), ("Reschedule", "Reschedule"),
              ("Job Inquiry", "Job Inquiry"), ("Booked Later", "Opportunity"), ("Booked", "Opportunity")],
}

# What the agent may set AU to on a call. "Responded" is a form status and is left out.
CALL_TYPES = ["Booked Later", "Booked", "Reschedule", "Not Booked", "Opportunity", "Call Back", "General", "Wrong", "Job Inquiry",
              "Unknown"]

NO_TRANSCRIPT = "No Transcript"
NO_TRANSCRIPT_SUMMARY = "No transcript is available for this call record, so the caller, the reason for the call and its outcome cannot be determined from it."
NA = "#N/A"

# ── the brands ───────────────────────────────────────────────────────────────────────────────────────────────────────────

# The eight brands (Google Ads account names and ids as the team listed them). Only a brand with a sheet can be read; the
# others are shown as waiting for their sheet. Adding one is one line: its sheet id.
BRANDS = [
    {"key": "pschr", "name": "Plastic Surgery Center of Hampton Roads", "short": "PSCHR", "liine": 895,
     "googleAds": ["110-589-2184"], "sheet": "10xpjTDOdiSET9LOfgCHsMyBho1eO-AOhiAUOSOJ1Q0I"},
    {"key": "epstein", "name": "Epstein & Bared", "short": "Epstein", "liine": 1005, "googleAds": ["130-058-6568"], "sheet": ""},
    {"key": "garramone", "name": "Garramone Plastic Surgery", "short": "Garramone", "liine": 1207,
     "googleAds": ["590-575-3505", "147-240-7899"], "sheet": ""},
    {"key": "inspire", "name": "Inspire Aesthetics", "short": "Inspire", "liine": 945,
     "googleAds": ["188-790-0641", "768-055-9090", "602-278-4848"], "sheet": ""},
    {"key": "kamrava", "name": "Kamrava", "short": "Kamrava", "liine": None, "googleAds": ["882-001-3762"], "sheet": ""},
    {"key": "marietta", "name": "Marietta Plastic Surgery Georgia", "short": "Marietta", "liine": 921,
     "googleAds": ["637-455-6990"], "sheet": ""},
    {"key": "millard", "name": "Millard Plastic Surgery", "short": "Millard", "liine": 1354,
     "googleAds": ["409-270-1899", "181-292-1547"], "sheet": ""},
    {"key": "southern", "name": "Southern Coastal", "short": "Southern Coastal", "liine": 960, "googleAds": ["204-873-3325"],
     "sheet": ""},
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


def layout(head):
    """Where each known column is in a tab's header row: {name: index}. Liine's columns are found by name, so a column Liine
    adds or moves does not shift the rest. The team's columns are the ones after Session_Guid (the last Liine column)."""
    head = [_s(h).strip() for h in head]
    where = {}
    end = head.index("Session_Guid") if "Session_Guid" in head else len(LIINE_COLS) - 1
    for i, h in enumerate(head[:end + 1]):
        where.setdefault(("liine", h.lower()), i)
    for i, h in enumerate(head[end + 1:], start=end + 1):
        where.setdefault(("team", h.lower()), i)
    where[("_", "end")] = end
    return where


def liine_transcript_col(where):
    """A transcript TEXT column in Liine's own part of the sheet (the AO link does not count), or None."""
    for (part, name), i in where.items():
        if part == "liine" and "transcript" in name and name != "call_transcript":
            return i
    return None


def split_row(where, raw):
    """One sheet row as (the 43 Liine cells in A..AQ order, the team's cells {name: value}, Liine's transcript text or "")."""
    raw = [_s(v) for v in raw]
    get = lambda i: raw[i] if i is not None and i < len(raw) else ""  # noqa: E731
    cells = [get(where.get(("liine", c.lower()))) for c in LIINE_COLS]
    team = {name: get(i) for (part, name), i in where.items() if part == "team"}
    tcol = liine_transcript_col(where)
    return cells, team, get(tcol) if tcol is not None else ""


def transcript_of(cells, team, liine_text=""):
    """The call's transcript, or "" when there is none.

    1. A transcript text column in Liine's export (once Liine adds it).
    2. The AO cell itself, if Liine ever puts the text there instead of a link.
    3. The transcript the team pasted into AW ("No Transcript" means none).
    """
    for t in (liine_text, cells[C_LINK] if not re.match(r"^\s*https?://", cells[C_LINK] or "") else "", team.get("transcript", "")):
        t = (t or "").strip()
        if t and t.lower() != NO_TRANSCRIPT.lower() and len(t) > 20:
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
    """=AR-WEEKDAY(AR,2)+1: the Monday of the week."""
    return d - dt.timedelta(days=d.weekday()) if d else None


def month_label(d):
    """=TEXT(AR,"MMM-YY"): May-25."""
    return d.strftime("%b-%y") if d else ""


def sheet_date(d):
    """A date as the sheet shows it in AR and AS: 5/30/2025."""
    return "%d/%d/%d" % (d.month, d.day, d.year) if d else ""


def formula_type(outcome):
    """=IF(AL="","Unknown",AL)."""
    return (outcome or "").strip() or "Unknown"


def lookup(table, value):
    """=VLOOKUP(value, AZ:BA, 2, 0): exact but not case-sensitive, like Sheets; #N/A when it is not in the table."""
    v = (value or "").strip().lower()
    for k, cat in table:
        if (k or "").strip().lower() == v:
            return cat
    return NA


def derive(tab, cells, team, transcript, lookup_table, emails=frozenset(), ai=None):
    """The 53 cells A..BA of one row.

    `ai` is {"summary", "type"} once the agent has read the call's transcript; until then (or with no transcript) the Type is
    what the team's sheet has, or the formula's answer.
    """
    d = parse_date(cells[C_DATE])
    out = list(cells) + [""] * 10
    out[C_AR] = sheet_date(d)
    out[C_AS] = sheet_date(week_start(d))
    out[C_AT] = month_label(d)
    team_type = (team.get("type") or "").strip()
    if tab == "calls":
        out[C_AW] = transcript or NO_TRANSCRIPT
        if transcript and ai and ai.get("summary"):
            out[C_AX] = ai["summary"]
            out[C_AU] = ai.get("type") or team_type or formula_type(cells[C_OUTCOME])
        elif transcript:
            out[C_AX] = ""                                                  # waiting for the agent
            out[C_AU] = team_type or formula_type(cells[C_OUTCOME])
        else:
            out[C_AX] = NO_TRANSCRIPT_SUMMARY
            out[C_AU] = team_type or formula_type(cells[C_OUTCOME])
    else:
        email = (cells[C_EMAIL] or "").strip()
        out[C_AW] = email if email and email.lower() in emails else NA
        out[C_AX] = team.get("email", "")
        out[C_AU] = team_type or formula_type(cells[C_OUTCOME])
    out[C_AV] = lookup(lookup_table, out[C_AU])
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

# How the team sets Type (AU), written from 3,400 calls they typed by hand in the PSCHR sheet and tightened after checking the
# model against them (2026-11-30): the team types a call by what the caller WANTED, not by how the call ended, so a voicemail
# asking for a Botox appointment is an Opportunity and one asking to move an appointment is a Reschedule.
TYPE_RULES = """Then choose the call's Type: exactly one label. Decide by what the caller wanted, not by how the call ended (a voicemail, an unanswered transfer or a promised callback does not change what the caller wanted). Go down this list and take the FIRST that fits:

1. Booked Later: Liine's outcome is "Booked Later". Always use it then.
2. Booked: an appointment (consultation, procedure, treatment, injectables, follow-up visit) was booked or confirmed on this call.
3. Reschedule: the caller wanted to move an existing appointment, or said they cannot keep one (also when they left a voicemail or asked to be called back about it).
4. Not Booked: the caller wanted a service but it cannot happen for a reason that ends it: the treatment is not offered, their insurance is not accepted, they are not a candidate, the practice is too far, or they turned down the price.
5. Opportunity: the caller (new or existing) wanted a new appointment, consultation, treatment or price for a service and nothing was booked yet: still deciding, checking dates, deposit not paid, left a voicemail asking for an appointment, the transfer was not answered, or a callback was promised.
6. Call Back: the caller needs the practice to call back about something that is not a new booking or a reschedule: a question for a doctor or nurse, a follow-up on a clearance, a form or a result, or a message taken for staff.
7. General: an existing patient or other caller whose need was met or was only information or admin: post-op or medical questions answered, records, billing, prescriptions, products, directions, hours, confirming or cancelling an appointment without rebooking, a referral office checking on a patient.
8. Wrong: a wrong number, a sales or vendor call, spam or a scam, another business, or a caller who never meant to reach this practice.
9. Job Inquiry: about a job, an application, employment verification or a reference.
10. Unknown: what the caller wanted cannot be told: IVR or voicemail with no message, silence, a dropped or cut-off call, or a transcript too short or garbled to understand.

Liine's outcome and reason not booked (given with the transcript) are strong evidence, but the transcript decides, except for Booked Later."""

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

"""Inspire Aesthetics: the Liine leads sheet ("Inspire Leads Data Dump"), read only, counts only.

The sheet is filled by Liine every day. Its tabs "Liine Google Calls" and "Liine Google Forms" hold one row per call, form or online
booking, with the practice (Sources), the marketing channel, the interaction type (call, form, online_booking), the lead category and
the date. This module reads those tabs with the platform's service account and keeps NOTHING but counts:

  rows: [[account key, kind by initial touch, kind by last touch, day, category index, interaction index, surgical by initial division,
          surgical by last-touch division, count], ...]     kind: "g" Google Ads, "l" Local Services, "" neither

A caller's name, phone or email is never copied: only the columns named below are looked at, and only their counts leave this module.

Connection (set on the server, never in code):
  GOOGLE_SA_JSON            the platform's service account (already used by the other Sheets reads)
  INSPIRE_LEADS_SHEET_ID    optional: a sheet id to read in full instead (a feed sheet, see below).

The source is the Inspire Leads Data Dump itself (DATA_DUMP_ID), once it is shared with the service account as a viewer. It is read
column by column: the header row is read first, only the columns this module needs are fetched (see DUMP_COLUMNS), so a name, email,
phone or transcript column is never requested. If the Data Dump is not shared (Position2's sharing policy may forbid it), a small sheet
named "Inspire Leads Feed" in a Drive folder the service account already reads can stand in for it: it pulls the same columns with
IMPORTRANGE, see FEED_FORMULA. The Data Dump is tried first, then the feed.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time

log = logging.getLogger(__name__)

DATA_DUMP_ID = "1mYWR_j3qrRDXBG8QSrJEdEBy_3Sx5p9eGZDPpOQHWmI"
FEED_TITLE = "Inspire Leads Feed"
# Paste this into cell A1 of an empty sheet named FEED_TITLE, then click "Allow access" once. Columns kept (Data Dump letters): Call_Type C,
# Interaction_Type D, Date H, Initial and Last_Touch_Marketing_Channel Q and R, initial and last_touch_division AJ and AK, Reason_Not_Booked AM,
# Date_1 AR, Type AU, Category AV, Count AW, Sources AX. Left out: Name, Email, Phone_Number, Call_Transcript and every other column.
FEED_FORMULA = ('={CHOOSECOLS(IMPORTRANGE("%(id)s","\'Liine Google Calls\'!A1:AY"),3,4,8,17,18,36,37,39,44,47,48,49,50);'
                'CHOOSECOLS(IMPORTRANGE("%(id)s","\'Liine Google Forms\'!A2:AY"),3,4,8,17,18,36,37,39,44,47,48,49,50)}' % {"id": DATA_DUMP_ID})
TTL_S = 1800
# The header names (normalised) of the only columns read from the Data Dump. Anything else, above all Name, Email, Phone_Number and
# Call_Transcript, is never fetched.
DUMP_COLUMNS = {"calls": {"calltype", "interactiontype", "date", "date1", "initialmarketingchannel", "lasttouchmarketingchannel",
                          "initialdivision", "lasttouchdivision", "reasonnotbooked", "type", "category", "count", "sources"},
                "crm": {"source", "opportunity", "leadstatus", "leadtype", "type", "date", "count", "sources"}}

# The rows of the deck's "Google Ads WoW Calls Data Performance" table, in its order. "Other" is only shown when something lands there.
CATEGORIES = ["Opportunity", "Job Inquiry", "Call Back", "Reschedule", "General", "Spam", "Wrong", "Unknown", "Other"]
# 0 call, 1 online booking (Liine calls tab), 2 form from the Liine forms tab (no outcome there: its category is always Unknown),
# 3 form from the CRM tab (its Type column holds the outcome: Opportunity, General or Unknown)
INTERACTIONS = ["call", "online_booking", "form", "crm_form"]

# The practices, by what their name in the sheet (Sources) or in Google Ads says. Order matters: the specific names come first and
# "Inspire Aesthetics" (the group's own account) last, so "Inspire ... Marietta" would still be Marietta.
# The CRM Form Data tab of the feed (cell A1 of a tab named "CRM Form Data"): Source H, Opportunity M, Lead Status N, Lead Type O, Type R,
# Date S, Count V, Sources W. Left out: contact, business and company names, phones, emails, tags.
CRM_FORMULA = "=" + ",".join('IMPORTRANGE("%s","\'CRM Form Data\'!%s")' % (DATA_DUMP_ID, r) for r in ("H:H", "M:O", "R:S", "V:W")).join(("{", "}"))

ACCOUNTS = [
    {"key": "inspire", "name": "Inspire Aesthetics", "match": ["inspire"]},
    {"key": "marietta", "name": "Marietta", "match": ["marietta"]},
    {"key": "southerncoastal", "name": "Southern Coastal", "match": ["southern coastal", "southerncoastal"]},
    {"key": "hamptonroads", "name": "Hampton Roads", "match": ["hampton"]},
    {"key": "garramone", "name": "Garramone", "match": ["garramone"]},
    {"key": "epstein", "name": "Epstein", "match": ["epstein"]},
    {"key": "kamrava", "name": "Kamrava", "match": ["kamrava", "shapiro"]},
    {"key": "millard", "name": "Millard", "match": ["millard"]},
]
_SPECIFIC_FIRST = [a for a in ACCOUNTS if a["key"] != "inspire"] + [a for a in ACCOUNTS if a["key"] == "inspire"]

_cache = {"at": 0.0, "value": None}
_lock = threading.Lock()


class LiineSheetError(Exception):
    """Something the page can show as it is."""


def norm(h):
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def account_of(text):
    """The practice key a Sources or Google Ads name belongs to, or None."""
    t = re.sub(r"\s+", " ", str(text or "").lower()).strip()
    for a in _SPECIFIC_FIRST:
        if any(m in t for m in a["match"]):
            return a["key"]
    return None


def channel_kind(text):
    """"l" for Local Services (LSA), "g" for Google Ads, None for any other channel (Google Business Profile, organic, referral...)."""
    t = str(text or "").lower()
    if "local service" in t or re.search(r"\blsa\b", t):
        return "l"
    if "google ads" in t or "adwords" in t or re.search(r"\bgoogle\b.*\b(ppc|paid|cpc)\b", t) or re.search(r"\b(ppc|paid)\b.*\bgoogle\b", t):
        return "g"
    return None


def interaction_of(text, tab_default):
    t = str(text or "").lower()
    if "book" in t:
        return 1
    if "form" in t:
        return 2
    if "call" in t:
        return 0
    return tab_default


_RULES = [("Spam", r"spam"), ("Wrong", r"wrong"), ("Job Inquiry", r"\bjob|employment|hiring|career"),
          ("Call Back", r"call ?-?back|callback"), ("Reschedule", r"re-?schedul")]


def category_of(category, typ, reason, call_type):
    """One of CATEGORIES. The sheet's Category column holds the deck's rows (Opportunity, Call Back, Reschedule, General, Unknown, and
    Job Inquiry, Spam or Wrong when Liine has them), so it is read first. Only when it says something else are the words in Type and
    Category searched for spam, wrong number, job inquiry, call back or reschedule, then General or Unknown. Never the free-text reason."""
    cat = re.sub(r"[^a-z]", "", str(category or "").lower())
    for label in CATEGORIES[:-1]:
        if cat == re.sub(r"[^a-z]", "", label.lower()):
            return label
    if "opportunit" in cat:
        return "Opportunity"
    blob = " ".join(str(x or "") for x in (typ, category)).lower()
    for label, pat in _RULES:
        if re.search(pat, blob):
            return label
    if "booked" in str(typ or "").lower() and "not" not in str(typ or "").lower():
        return "Opportunity"
    if "unknown" in blob:
        return "Unknown"
    if "general" in blob:
        return "General"
    return "Other"


_DATE_FORMS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d-%b-%Y", "%b %d, %Y", "%Y/%m/%d")


def parse_day(v):
    """A sheet date (text, or a Sheets serial number) as YYYY-MM-DD, or None."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)) and 20000 < float(v) < 80000:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(v))).isoformat()
    s = str(v).strip()
    if re.fullmatch(r"\d{5}(\.\d+)?", s) and 20000 < float(s) < 80000:
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(s)))).isoformat()
    m = re.match(r"^(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})[ T]", s)
    if m:
        s = m.group(1)
    for f in _DATE_FORMS:
        try:
            return dt.datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return None


def _num(v, default=1):
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default


def _find(head, *names):
    for n in names:
        if n in head:
            return head[n]
    return None


def _crm_rows(values, head, agg, skipped, cats):
    """The CRM Form Data tab: one row per form lead, its Type (Opportunity, General or Unknown) is the outcome, Lead Type says Surgical or
    Non-Surgical and Source says where it came from ("Google Ads: Liposuction"). Returns (rows read, first day, last day)."""
    c_src, c_from = _find(head, "sources"), _find(head, "source")
    c_date, c_typ, c_lt, c_cnt = _find(head, "date"), _find(head, "type"), _find(head, "leadtype"), _find(head, "count")
    if c_src is None or c_date is None or c_typ is None:
        raise LiineSheetError("The CRM Form Data tab does not have the columns the dashboard reads (Sources, Date and Type).")
    seen, first, last = 0, None, None

    def cell(row, i):
        return row[i] if i is not None and i < len(row) else ""

    for row in values[1:]:
        if not row or not any(str(c).strip() for c in row):
            continue
        seen += 1
        day = parse_day(cell(row, c_date))
        if not day:
            skipped["no_date"] += 1
            continue
        acct = account_of(cell(row, c_src))
        if not acct:
            k = str(cell(row, c_src)).strip()[:40] or "(blank)"
            skipped["other_source"][k] = skipped["other_source"].get(k, 0) + 1
            continue
        kind = channel_kind(cell(row, c_from))
        if kind is None:
            k = (str(cell(row, c_from)).strip() or "(blank)")[:40]
            skipped["other_channel"][k] = skipped["other_channel"].get(k, 0) + 1
            continue
        n = _num(cell(row, c_cnt), 1) if c_cnt is not None else 1
        if n <= 0:
            continue
        lt = str(cell(row, c_lt)).lower()
        surg = 1 if ("surgical" in lt and "non" not in lt) else 0
        key = (acct, kind, kind, day, cats[category_of(cell(row, c_typ), "", "", "")], 3, surg, surg)
        agg[key] = agg.get(key, 0) + n
        first = day if first is None or day < first else first
        last = day if last is None or day > last else last
    return seen, first, last


def aggregate(tabs):
    """tabs: [(tab title, values (a list of rows)), ...]. Returns {"rows", "accounts_seen", "skipped", "days", "first", "last", "other"}.

    Counts only. A row with no usable date, or whose Sources is no Inspire practice, or whose channel is neither Google Ads nor Local
    Services, is left out and counted in `skipped` so the page can say how many."""
    cats = {c: i for i, c in enumerate(CATEGORIES)}
    agg = {}
    skipped = {"no_date": 0, "other_source": {}, "other_channel": {}}
    seen_rows = 0
    first = last = None
    for title, values in tabs:
        if not values:
            continue
        head = {}
        for i, h in enumerate(values[0]):
            head.setdefault(norm(h), i)
        if "leadtype" in head and "leadstatus" in head:                       # the CRM tab has its own shape
            n, f, l = _crm_rows(values, head, agg, skipped, cats)
            seen_rows += n
            first = f if f and (first is None or f < first) else first
            last = l if l and (last is None or l > last) else last
            continue
        c_date = [head[k] for k in ("date1", "date", "calldate", "createddate") if k in head]
        c_src = _find(head, "sources", "source")
        c_init = _find(head, "initialmarketingchannel", "initialtouchmarketingchannel")
        c_last = _find(head, "lasttouchmarketingchannel", "lastmarketingchannel")
        c_ch = [i for i in (c_init, c_last) if i is not None] or [head[k] for k in ("marketingchannel", "channel") if k in head]
        c_int = _find(head, "interactiontype", "interaction")
        c_cat, c_typ = _find(head, "category"), _find(head, "type")
        c_rsn, c_ct = _find(head, "reasonnotbooked"), _find(head, "calltype")
        c_cnt = _find(head, "count")
        c_div_i, c_div_l = _find(head, "initialdivision"), _find(head, "lasttouchdivision")
        if c_src is None or not c_ch or not c_date:
            raise LiineSheetError("The tab '%s' does not have the columns the dashboard reads (Sources, a marketing channel and a date)." % title)
        tab_default = 2 if "form" in title.lower() else 0

        def cell(row, i):
            return row[i] if i is not None and i < len(row) else ""

        for row in values[1:]:
            if not row or not any(str(c).strip() for c in row):
                continue
            seen_rows += 1
            day = next((d for d in (parse_day(cell(row, i)) for i in c_date) if d), None)
            if not day:
                skipped["no_date"] += 1
                continue
            acct = account_of(cell(row, c_src))
            if not acct:
                k = str(cell(row, c_src)).strip()[:40] or "(blank)"
                skipped["other_source"][k] = skipped["other_source"].get(k, 0) + 1
                continue
            k_init = channel_kind(cell(row, c_init)) if c_init is not None else channel_kind(cell(row, c_ch[0]))
            k_last = channel_kind(cell(row, c_last)) if c_last is not None else k_init
            if k_init is None and k_last is None:
                k = (str(cell(row, c_init if c_init is not None else c_ch[0])).strip() or "(blank)")[:40]
                skipped["other_channel"][k] = skipped["other_channel"].get(k, 0) + 1
                continue
            n = _num(cell(row, c_cnt), 1) if c_cnt is not None else 1
            if n <= 0:
                continue
            cat = category_of(cell(row, c_cat), cell(row, c_typ), cell(row, c_rsn), cell(row, c_ct))
            inter = interaction_of(cell(row, c_int), tab_default)
            div_i = str(cell(row, c_div_i)).lower() if c_div_i is not None else ""
            div_l = str(cell(row, c_div_l)).lower() if c_div_l is not None else div_i
            surg_i = 1 if ("surgical" in div_i and "non" not in div_i) else 0
            surg_l = 1 if ("surgical" in div_l and "non" not in div_l) else 0
            key = (acct, k_init or "", k_last or "", day, cats[cat], inter, surg_i, surg_l)
            agg[key] = agg.get(key, 0) + n
            first = day if first is None or day < first else first
            last = day if last is None or day > last else last
    rows = [list(k) + [v] for k, v in sorted(agg.items())]
    top = lambda d: sorted(d.items(), key=lambda kv: -kv[1])[:8]   # noqa: E731
    return {"rows": rows, "read_rows": seen_rows, "first": first, "last": last,
            "skipped": {"no_date": skipped["no_date"], "other_source": top(skipped["other_source"]), "other_channel": top(skipped["other_channel"])}}


def _sa_email():
    try:
        return json.loads(os.environ.get("GOOGLE_SA_JSON", "")).get("client_email", "")
    except Exception:  # noqa: BLE001
        return ""


def _services():
    """(sheets, drive) for the service account, read only. Module level so a test can replace it."""
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    raw = os.environ.get("GOOGLE_SA_JSON", "")
    if not raw:
        raise LiineSheetError("GOOGLE_SA_JSON is not set on this server, so the Liine sheet cannot be read.")
    creds = service_account.Credentials.from_service_account_info(json.loads(raw), scopes=[
        "https://www.googleapis.com/auth/spreadsheets.readonly", "https://www.googleapis.com/auth/drive.readonly"])
    return (build("sheets", "v4", credentials=creds, cache_discovery=False, static_discovery=True),
            build("drive", "v3", credentials=creds, cache_discovery=False, static_discovery=True))


def _feed_id(drive):
    """The id of the feed sheet: INSPIRE_LEADS_SHEET_ID, else the newest sheet named FEED_TITLE that the service account can see."""
    fixed = (os.environ.get("INSPIRE_LEADS_SHEET_ID") or "").strip()
    if fixed:
        return fixed
    try:
        got = drive.files().list(q="name = '%s' and mimeType = 'application/vnd.google-apps.spreadsheet' and trashed = false" % FEED_TITLE,
                                 orderBy="modifiedTime desc", pageSize=5, fields="files(id,name)").execute()
    except Exception as e:  # noqa: BLE001
        raise LiineSheetError("The platform could not look for the '%s' sheet (%s)." % (FEED_TITLE, _why(e)))
    files = got.get("files", [])
    if not files:
        raise LiineSheetError("The platform cannot open the Inspire Leads Data Dump yet. Share that sheet as a viewer with %s and this fills in by "
                              "itself. Only the columns the dashboard counts are read, never a name, phone, email or transcript."
                              % (_sa_email() or "the platform's service account"))
    return files[0]["id"]


def _why(e):
    status = getattr(getattr(e, "resp", None), "status", None)
    try:
        msg = json.loads(e.content.decode("utf-8"))["error"]["message"]
    except Exception:  # noqa: BLE001
        msg = str(e)
    return ("%s " % status if status else "") + re.sub(r"\s+", " ", re.sub(r"https?://\S+", "", msg)).strip()[:240]


class _Unshared(Exception):
    """The Data Dump cannot be opened by the service account (not shared with it)."""


def _col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _q(title):
    return "'%s'" % title.replace("'", "''")


def _read_dump(svc, sid):
    """Tabs read straight from the Data Dump, header names kept, only the DUMP_COLUMNS columns. Raises _Unshared when it cannot be opened."""
    try:
        meta = svc.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties.title").execute()
    except Exception as e:  # noqa: BLE001
        if getattr(getattr(e, "resp", None), "status", None) in (403, 404):
            raise _Unshared()
        raise LiineSheetError("The Inspire Leads Data Dump could not be read right now (%s)." % _why(e))
    titles = [t["properties"]["title"] for t in meta.get("sheets", [])]
    crm = [t for t in titles if re.match(r"^crm\b", t.strip(), re.I)][:1]
    liine_tabs = [t for t in titles if re.match(r"^liine\b", t.strip(), re.I)]
    wanted = liine_tabs + crm
    if not liine_tabs:
        raise LiineSheetError("The Inspire Leads Data Dump has no 'Liine' tabs.")
    try:
        heads = svc.spreadsheets().values().batchGet(spreadsheetId=sid, ranges=["%s!1:1" % _q(t) for t in wanted], majorDimension="ROWS").execute()
        picks = []                                       # (tab, [(column index, header), ...])
        for t, vr in zip(wanted, heads.get("valueRanges", [])):
            row = (vr.get("values") or [[]])[0]
            ok = DUMP_COLUMNS["crm" if t in crm else "calls"]
            seen, cols = set(), []
            for i, h in enumerate(row):
                n = norm(h)
                if n in ok and n not in seen:
                    seen.add(n)
                    cols.append((i, h))
            picks.append((t, cols))
        ranges = ["%s!%s:%s" % (_q(t), _col_letter(i), _col_letter(i)) for t, cols in picks for i, _ in cols]
        got = svc.spreadsheets().values().batchGet(spreadsheetId=sid, ranges=ranges, majorDimension="COLUMNS", valueRenderOption="UNFORMATTED_VALUE",
                                                  dateTimeRenderOption="SERIAL_NUMBER").execute() if ranges else {"valueRanges": []}
    except Exception as e:  # noqa: BLE001
        if getattr(getattr(e, "resp", None), "status", None) in (403, 404):
            raise _Unshared()
        raise LiineSheetError("The Inspire Leads Data Dump could not be read (%s)." % _why(e))
    vrs = iter(got.get("valueRanges", []))
    tabs = []
    for t, cols in picks:
        data = [((next(vrs, {}).get("values") or [[]])[0]) for _ in cols]
        n = max([len(c) for c in data] or [0])
        rows = [[(c[r] if r < len(c) else "") for c in data] for r in range(n)]
        if rows:
            rows[0] = [h for _, h in cols]               # the header names, exactly as in the sheet
        tabs.append((t, rows))
    return tabs, wanted, bool(crm)


def read(service=None):
    """The counts from the Data Dump's Liine rows (or, failing that, the feed sheet's). Raises LiineSheetError with words the page can show."""
    svc, drive = (service or _services)()
    if not (os.environ.get("INSPIRE_LEADS_SHEET_ID") or "").strip():
        try:
            tabs, wanted, has_crm = _read_dump(svc, DATA_DUMP_ID)
        except _Unshared:
            tabs = None
        if tabs is not None:
            if not any(len(v) > 1 for t, v in tabs if not re.match(r"^crm\b", t.strip(), re.I)):
                raise LiineSheetError("The Inspire Leads Data Dump has no Liine rows to read.")
            out = aggregate(tabs)
            out["tabs"], out["crm"], out["source"] = wanted, has_crm, "data dump"
            return out
    sid = _feed_id(drive)
    try:
        meta = svc.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties.title").execute()
    except Exception as e:  # noqa: BLE001
        if getattr(getattr(e, "resp", None), "status", None) in (403, 404):
            raise LiineSheetError("The platform cannot open the '%s' sheet. It must be in a folder shared with %s." % (FEED_TITLE, _sa_email() or "its service account"))
        raise LiineSheetError("The '%s' sheet could not be read right now (%s)." % (FEED_TITLE, _why(e)))
    titles = [s["properties"]["title"] for s in meta.get("sheets", [])]
    crm = [t for t in titles if re.match(r"^crm\b", t.strip(), re.I)]
    rest = [t for t in titles if t not in crm]
    wanted = [t for t in rest if re.match(r"^liine\b", t.strip(), re.I)] or rest[:1]
    wanted += crm[:1]
    if not wanted:
        raise LiineSheetError("The '%s' sheet has no tabs." % FEED_TITLE)
    try:
        got = svc.spreadsheets().values().batchGet(spreadsheetId=sid, ranges=["'%s'!A:BZ" % t.replace("'", "''") for t in wanted],
                                                  majorDimension="ROWS", valueRenderOption="UNFORMATTED_VALUE", dateTimeRenderOption="SERIAL_NUMBER").execute()
    except Exception as e:  # noqa: BLE001
        raise LiineSheetError("The '%s' sheet could not be read (%s)." % (FEED_TITLE, _why(e)))
    tabs = [(t, vr.get("values", [])) for t, vr in zip(wanted, got.get("valueRanges", []))]
    if not any(len(v) > 1 for t, v in tabs if t not in crm[:1]):
        raise LiineSheetError("The '%s' sheet is empty. If cell A1 shows #REF!, click it and choose 'Allow access' so it can read the Data Dump." % FEED_TITLE)
    for t, v in tabs:
        if t in crm[:1] and (len(v) < 2 or "leadtype" not in {norm(h) for h in v[0]}):
            raise LiineSheetError("The CRM Form Data tab of '%s' is empty. If its cell A1 shows #REF!, click it and choose 'Allow access'." % FEED_TITLE)
    out = aggregate(tabs)
    out["tabs"] = wanted
    out["crm"] = bool(crm)
    return out


def report(force=False, service=None, now=None):
    """{"connected", "problem", "rows", ...}, cached for 30 minutes (the sheet changes once a day). Never raises."""
    t = now if now is not None else time.time()
    with _lock:
        if not force and _cache["value"] is not None and t - _cache["at"] < TTL_S:
            return _cache["value"]
    try:
        v = dict(read(service), connected=True, problem=None, read_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
    except LiineSheetError as e:
        v = {"connected": False, "problem": str(e)}
    except Exception as e:  # noqa: BLE001
        log.warning("inspire: liine sheet read failed (%s)", e)
        v = {"connected": False, "problem": "The Liine sheet could not be read right now. Try again in a minute."}
    with _lock:
        if v["connected"] or _cache["value"] is None:
            _cache["value"], _cache["at"] = v, t
        elif _cache["value"].get("connected"):
            return _cache["value"]          # keep the last good read when a refresh fails
    return v

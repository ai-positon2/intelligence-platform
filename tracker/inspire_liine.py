"""Inspire Aesthetics: the "Inspire Leads Data Dump" sheet, read only, counts only.

The sheet is filled every day. Its tabs "Liine Google Calls" and "Liine Google Forms" hold one row per call, form or online booking, with
the practice (Sources), the marketing channel, the interaction type (call, form, online_booking), the lead category and the date; "CRM Form
Data" holds the form leads and their outcome; "LSA" holds the Local Services leads (Count is the number of leads in a row, Account Name the
practice, Date_1 the day). This module reads those tabs and keeps NOTHING but counts:

  rows: [[account key, kind by initial touch, kind by last touch, day, category index, interaction index, surgical by initial division,
          surgical by last-touch division, count], ...]     kind: "g" Google Ads, "l" Local Services, "" neither
  lsa:  [[account key, day, leads, opportunities], ...]       every row of the LSA tab is a lead; those whose Lead Status is Opportunity are also opportunities
  lsa_spend: [[account key, day, impressions, clicks, cost], ...]   the "LSA Spends" tab: Local Services traffic and cost, by day
  lsa_campaigns: [campaign name, ...]                         the campaigns that tab lists; the same campaign read from Google Ads is
                                                              left out of the Google Ads (search) numbers, so nothing is counted twice

A caller's name, phone or email is never read: only the columns named in WANTED are requested from Google at all, so no other column
leaves the sheet.

Connection (set on the server, never in code):
  GOOGLE_SA_JSON            the platform's service account (already used by the other Sheets reads)
  INSPIRE_DATA_DUMP_ID      optional: another sheet id; by default the Data Dump (DATA_DUMP_ID)
  INSPIRE_FEED_KEY          optional: the key of the daily push from the Apps Script bound to the Data Dump (docs/inspire_feed_push.gs). The script runs
                            as the sheet's owner inside Google, sends only the WANTED columns to POST /p2/paid-marketing/api/inspire-feed, and the platform
                            keeps the counts. Needs no sharing of the sheet and no Workspace-admin step. The push is the fallback: it is read only when Google refuses the live read.
  The read goes first as the service account itself (the sheet is shared with it as a viewer), then, if Google refuses, as the sheet's owner
  through the Workspace's domain-wide delegation (INSPIRE_SHEET_OWNER, default DEFAULT_OWNER; it needs the read-only Sheets scope on the
  delegation, see the message the page shows when it is missing).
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
DEFAULT_OWNER = "divith.k@position2.com"
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
TTL_S = 1800

# The rows of the deck's "Google Ads WoW Calls Data Performance" table, in its order. "Other" is only shown when something lands there.
CATEGORIES = ["Opportunity", "Job Inquiry", "Call Back", "Reschedule", "General", "Spam", "Wrong", "Unknown", "Other"]
# 0 call, 1 online booking (Liine calls tab), 2 form from the Liine forms tab (no outcome there: its category is always Unknown),
# 3 form from the CRM tab (its Type column holds the outcome: Opportunity, General or Unknown)
INTERACTIONS = ["call", "online_booking", "form", "crm_form"]

# The practices, by what their name in the sheet (Sources) or in Google Ads says. Order matters: the specific names come first and
# "Inspire Aesthetics" (the group's own account) last, so "Inspire ... Marietta" would still be Marietta.
# The columns read from each kind of tab, by their normalised header (norm()). Nothing else is requested, so no name, phone, email,
# transcript, contact or business name is ever read.
WANTED = {
    "liine": ("sources", "source", "date1", "date", "calldate", "createddate", "initialmarketingchannel", "initialtouchmarketingchannel",
              "lasttouchmarketingchannel", "lastmarketingchannel", "marketingchannel", "channel", "interactiontype", "interaction",
              "category", "type", "calltype", "count", "initialdivision", "lasttouchdivision"),
    "crm": ("sources", "source", "date", "type", "leadtype", "count"),
    "lsa": ("date1", "leadreceived", "count", "accountname", "leadstatus"),
    "lsaspend": ("date", "account", "accountname", "campaignname", "impressions", "clicks", "cost"),
}

ACCOUNTS = [
    {"key": "inspire", "name": "Inspire Aesthetics", "match": ["inspire"]},
    {"key": "marietta", "name": "Marietta", "match": ["marietta"]},
    {"key": "southerncoastal", "name": "Southern Coastal", "match": ["southern coastal", "southerncoastal"]},
    {"key": "hamptonroads", "name": "Hampton Roads", "match": ["hampton"]},
    {"key": "garramone", "name": "Garramone", "match": ["garramone"]},
    {"key": "epstein", "name": "Epstein", "match": ["epstein"]},
    {"key": "kamrava", "name": "Kamrava", "match": ["kamrava"]},     # not Shapiro: Daniel I. Shapiro is another practice, with its own Google Ads account and leads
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
        if kind is None and re.match(r"\s*website form\b", str(cell(row, c_from)).lower()):
            kind = "g"                                  # a practice's own website form lead: the deck counts it with Google Ads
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


def tab_kind(title):
    """"crm" for the CRM Form Data tab, "lsa" for the Local Services leads tab, "lsaspend" for the "LSA Spends" tab (traffic and cost),
    "liine" for the Liine call and form tabs."""
    t = str(title or "").strip().lower()
    if re.match(r"^crm\b", t):
        return "crm"
    if (re.match(r"^lsa\b", t) or "local services" in t) and re.search(r"spend|traffic|cost", t):
        return "lsaspend"
    if re.match(r"^lsa\b", t) or "local services" in t:
        return "lsa"
    return "liine"


def _lsa_rows(values, lsa, skipped):
    """The LSA tab: every row is a lead (Count says how many); a row whose Lead Status says Opportunity is also counted as an opportunity (it stays a
    lead: opportunities are a subset of the leads). Job type, Location and the customer are not read. Returns (rows read, first day, last day)."""
    head = {}
    for i, h in enumerate(values[0]):
        head.setdefault(norm(h), i)
    c_date = [head[k] for k in ("date1", "leadreceived") if k in head]
    c_acct, c_cnt, c_stat = _find(head, "accountname", "account"), _find(head, "count"), _find(head, "leadstatus", "status")
    if not c_date or c_acct is None:
        raise LiineSheetError("The LSA tab does not have the columns the dashboard reads (Account Name and a date).")
    seen, first, last = 0, None, None
    skipped["lsa_status"] = skipped.get("lsa_status", False) or c_stat is not None          # whether the sheet sent the Lead Status column at all
    for row in values[1:]:
        if not row or not any(str(c).strip() for c in row):
            continue
        seen += 1
        day = next((d for d in (parse_day(row[i] if i < len(row) else "") for i in c_date) if d), None)
        if not day:
            skipped["no_date"] += 1
            continue
        acct = account_of(row[c_acct] if c_acct < len(row) else "")
        if not acct:
            k = str(row[c_acct] if c_acct < len(row) else "").strip()[:40] or "(blank)"
            skipped["other_source"][k] = skipped["other_source"].get(k, 0) + 1
            continue
        n = _num(row[c_cnt] if c_cnt is not None and c_cnt < len(row) else "", 1)
        if n <= 0:
            continue
        opp = n if c_stat is not None and c_stat < len(row) and norm(row[c_stat]) == "opportunity" else 0
        cur = lsa.setdefault((acct, day), [0, 0])
        cur[0] += n
        cur[1] += opp
        first = day if first is None or day < first else first
        last = day if last is None or day > last else last
    return seen, first, last


def _money(v):
    try:
        return float(str(v).replace("$", "").replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def _lsa_spend_rows(values, spend, camps, skipped):
    """The "LSA Spends" tab: one row per campaign and day (impressions, clicks, cost). Adds to spend[(practice, day)] = [impr, clicks, cost] and
    collects the campaign names. The practice is the Account Name column, or the Google Ads account's own name when that is blank."""
    head = {}
    for i, h in enumerate(values[0]):
        head.setdefault(norm(h), i)
    c_date, c_camp = _find(head, "date"), _find(head, "campaignname", "campaign")
    c_name, c_acct = _find(head, "accountname"), _find(head, "account")
    c_imp, c_clk, c_cost = _find(head, "impressions"), _find(head, "clicks"), _find(head, "cost")
    if c_date is None or (c_name is None and c_acct is None) or c_cost is None:
        raise LiineSheetError("The LSA Spends tab does not have the columns the dashboard reads (Date, Account Name and Cost).")

    def cell(row, i):
        return row[i] if i is not None and i < len(row) else ""

    seen = 0
    for row in values[1:]:
        if not row or not any(str(c).strip() for c in row):
            continue
        seen += 1
        name = str(cell(row, c_camp)).strip()
        if name:
            camps.add(name)
        day = parse_day(cell(row, c_date))
        if not day:
            skipped["no_date"] += 1
            continue
        acct = account_of(cell(row, c_name)) or account_of(cell(row, c_acct))
        if not acct:
            k = (str(cell(row, c_name)).strip() or str(cell(row, c_acct)).strip() or "(blank)")[:40]
            skipped["other_source"][k] = skipped["other_source"].get(k, 0) + 1
            continue
        a = spend.setdefault((acct, day), [0, 0, 0.0])
        a[0] += _num(cell(row, c_imp), 0)
        a[1] += _num(cell(row, c_clk), 0)
        a[2] += _money(cell(row, c_cost))
    return seen


def aggregate(tabs):
    """tabs: [(tab title, values (a list of rows)), ...]. Returns {"rows", "lsa", "lsa_read", "read_rows", "first", "last", "skipped"}.

    Counts only. A row with no usable date, or whose Sources is no Inspire practice, or whose channel is neither Google Ads nor Local
    Services, is left out and counted in `skipped` so the page can say how many."""
    cats = {c: i for i, c in enumerate(CATEGORIES)}
    agg, lsa, spend, camps = {}, {}, {}, set()
    skipped = {"no_date": 0, "other_source": {}, "other_channel": {}}
    seen_rows = 0
    first = last = None
    lsa_read = spend_read = False
    for title, values in tabs:
        if not values:
            continue
        kind = tab_kind(title)
        if kind == "lsaspend":
            spend_read = True
            seen_rows += _lsa_spend_rows(values, spend, camps, skipped)
            continue
        if kind == "lsa":
            lsa_read = True
            n, f, l = _lsa_rows(values, lsa, skipped)
            seen_rows += n
            first = f if f and (first is None or f < first) else first
            last = l if l and (last is None or l > last) else last
            continue
        head = {}
        for i, h in enumerate(values[0]):
            head.setdefault(norm(h), i)
        if kind == "crm":                                                       # the CRM tab has its own shape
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
    return {"rows": rows, "lsa": [[a, d, n[0], n[1]] for (a, d), n in sorted(lsa.items())], "lsa_read": lsa_read, "lsa_opp_read": bool(skipped.get("lsa_status")),
            "lsa_spend": [[a, d, v[0], v[1], round(v[2], 2)] for (a, d), v in sorted(spend.items())], "lsa_spend_read": spend_read,
            "lsa_campaigns": sorted(camps),
            "read_rows": seen_rows, "first": first, "last": last,
            "skipped": {"no_date": skipped["no_date"], "other_source": top(skipped["other_source"]), "other_channel": top(skipped["other_channel"])}}


def _sa_info():
    try:
        return json.loads(os.environ.get("GOOGLE_SA_JSON", ""))
    except Exception:  # noqa: BLE001
        return {}


def _sa_email():
    return _sa_info().get("client_email", "")


def _services(subject=None):
    """The Sheets service, read only: as the service account itself, or (subject) as that Workspace user through domain-wide delegation.
    Module level so a test can replace it."""
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    raw = os.environ.get("GOOGLE_SA_JSON", "")
    if not raw:
        raise LiineSheetError("GOOGLE_SA_JSON is not set on this server, so the Inspire Leads Data Dump cannot be read.")
    creds = service_account.Credentials.from_service_account_info(json.loads(raw), scopes=[SHEETS_SCOPE])
    if subject:
        creds = creds.with_subject(subject)
    return build("sheets", "v4", credentials=creds, cache_discovery=False, static_discovery=True)


def _why(e):
    status = getattr(getattr(e, "resp", None), "status", None)
    try:
        msg = json.loads(e.content.decode("utf-8"))["error"]["message"]
    except Exception:  # noqa: BLE001
        msg = str(e)
    return ("%s " % status if status else "") + re.sub(r"\s+", " ", re.sub(r"https?://\S+", "", msg)).strip()[:240]


def _denied(e):
    """True when Google refused the credential (not the sheet's contents): a 403 or 404 on the sheet, or a refused delegation."""
    if getattr(getattr(e, "resp", None), "status", None) in (401, 403, 404):
        return True
    return type(e).__name__ == "RefreshError" or "unauthorized_client" in str(e) or "invalid_grant" in str(e)


def col_letter(i):
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _q(title):
    return "'%s'" % str(title).replace("'", "''")


def _open(sid, service):
    """(sheets service, tab titles) from the first credential that is let in: the service account itself, then the sheet's owner through
    the Workspace delegation. Raises LiineSheetError in words the page can show."""
    owner = (os.environ.get("INSPIRE_SHEET_OWNER") or DEFAULT_OWNER).strip()
    last = None
    for subject in (None, owner):
        try:
            svc = (service or _services)(subject)
            meta = svc.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties.title").execute()
            return svc, [s["properties"]["title"] for s in meta.get("sheets", [])]
        except LiineSheetError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
            if not _denied(e):
                raise LiineSheetError("The Inspire Leads Data Dump could not be read right now (%s)." % _why(e))
    client_id = _sa_info().get("client_id", "")
    raise LiineSheetError(
        "The platform cannot open the Inspire Leads Data Dump (%s). It reads the sheet as its owner, %s, through the Workspace delegation of its service "
        "account, and Google refused it. A Google Workspace admin adds the scope %s for client ID %s under Admin console > Security > API controls > "
        "Domain-wide delegation, and the numbers appear by themselves (or the Apps Script in docs/inspire_feed_push.gs is installed in the sheet and INSPIRE_FEED_KEY is set on the server, which needs no admin)."
        % (_why(last), owner, SHEETS_SCOPE, client_id or "(the service account's client ID)"))


def _slim(svc, sid, title, kind):
    """One tab as [header] + rows, holding only the WANTED columns: the header row is read first, then each wanted column on its own."""
    got = svc.spreadsheets().values().get(spreadsheetId=sid, range="%s!1:1" % _q(title), valueRenderOption="FORMATTED_VALUE").execute()
    header = (got.get("values") or [[]])[0]
    picked, seen = [], set()
    for i, h in enumerate(header):
        n = norm(h)
        if n in WANTED[kind] and n not in seen:
            seen.add(n)
            picked.append((i, h))
    if not picked:
        return []
    cols = svc.spreadsheets().values().batchGet(
        spreadsheetId=sid, ranges=["%s!%s:%s" % (_q(title), col_letter(i), col_letter(i)) for i, _ in picked],
        majorDimension="COLUMNS", valueRenderOption="UNFORMATTED_VALUE", dateTimeRenderOption="SERIAL_NUMBER").execute().get("valueRanges", [])
    cells = [((vr.get("values") or [[]])[0]) for vr in cols]
    n = max([len(c) for c in cells] + [1])
    return [[(c[r] if r < len(c) else "") for c in cells] for r in range(n)]


def _wanted_tab(title):
    return tab_kind(title) != "liine" or bool(re.match(r"^liine\b", str(title).strip(), re.I))


def _keep(rows, kind):
    """A tab's rows cut to the WANTED columns (header row first). Whatever else a sender includes is dropped here, so a name, phone or email
    column can never get past this point."""
    if not rows or not isinstance(rows[0], list):
        return []
    idx, seen = [], set()
    for i, h in enumerate(rows[0]):
        n = norm(h)
        if n in WANTED[kind] and n not in seen:
            seen.add(n)
            idx.append(i)
    return [[(r[i] if isinstance(r, list) and i < len(r) else "") for i in idx] for r in rows if isinstance(r, list)] if idx else []


FEED_STATE = "inspire:feed"


def _stored_feed():
    try:
        from . import paid_monitor_store as store
        return store.state_get(FEED_STATE)
    except Exception as e:  # noqa: BLE001
        log.warning("inspire: stored feed unavailable (%s)", e)
        return None


def ingest(raw_tabs, store=None, now=None):
    """The Apps Script's push: [{"title", "rows"}] cut to the WANTED columns, counted, and only the counts kept. Returns a short summary.
    Raises LiineSheetError when the push holds no Liine tab."""
    tabs = []
    for t in raw_tabs if isinstance(raw_tabs, list) else []:
        title = str((t or {}).get("title") or "") if isinstance(t, dict) else ""
        if title and _wanted_tab(title):
            tabs.append((title, _keep(t.get("rows") or [], tab_kind(title))))
    out = _counted(tabs)
    if store is None:
        from . import paid_monitor_store as store
    at = (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    store.state_set(FEED_STATE, dict(out, read_at=at))
    with _lock:
        _cache.update(at=0.0, value=None)
    return {"tabs": out["tabs"], "rows": len(out["rows"]), "read_at": at}


def _counted(tabs):
    if not any(tab_kind(t) == "liine" for t, v in tabs):
        raise LiineSheetError("The Inspire Leads Data Dump has no 'Liine Google Calls' or 'Liine Google Forms' tab.")
    if not any(len(v) > 1 for t, v in tabs if tab_kind(t) == "liine"):
        raise LiineSheetError("The Liine tabs of the Inspire Leads Data Dump are empty.")
    out = aggregate(tabs)
    out["tabs"] = [t for t, v in tabs if v]
    out["crm"] = any(tab_kind(t) == "crm" and len(v) > 1 for t, v in tabs)
    return out


def read(service=None, stored=None):
    """The counts from the Data Dump: the sheet read live through Google when the platform's service account (or the owner's delegation) is let in, else
    the Apps Script's last push. Raises LiineSheetError with words the page can show when neither is available."""
    try:
        return _read_sheet(service)
    except LiineSheetError:
        pushed = stored if stored is not None else _stored_feed()
        if pushed and pushed.get("rows") is not None:
            return dict(pushed)
        raise


def _read_sheet(service=None):
    sid = (os.environ.get("INSPIRE_DATA_DUMP_ID") or "").strip() or DATA_DUMP_ID
    svc, titles = _open(sid, service)
    wanted = [t for t in titles if _wanted_tab(t)]
    if not any(tab_kind(t) == "liine" for t in wanted):
        raise LiineSheetError("The Inspire Leads Data Dump has no 'Liine Google Calls' or 'Liine Google Forms' tab.")
    tabs = []
    try:
        for t in wanted:
            tabs.append((t, _slim(svc, sid, t, tab_kind(t))))
    except Exception as e:  # noqa: BLE001
        raise LiineSheetError("The Inspire Leads Data Dump could not be read (%s)." % _why(e))
    return _counted(tabs)


def report(force=False, service=None, now=None):
    """{"connected", "problem", "rows", ...}, cached for 30 minutes (the sheet changes once a day). Never raises."""
    t = now if now is not None else time.time()
    with _lock:
        if not force and _cache["value"] is not None and t - _cache["at"] < TTL_S:
            return _cache["value"]
    try:
        v = dict(read(service), connected=True, problem=None)
        v.setdefault("read_at", dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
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

"""WhatConverts, read only, for the McHale Landscaping dashboard (/mchale/agents/performance).

Connection (set on the server, never in code):
  WHATCONVERTS_API_TOKEN    the API token (HTTP Basic user name)
  WHATCONVERTS_API_SECRET   the API secret (HTTP Basic password)
  WHATCONVERTS_PROFILE_ID   optional: McHale's profile, needed only with an agency (master account) key
  WHATCONVERTS_ACCOUNT_ID   optional: the same, for the account

Privacy: a WhatConverts lead carries the caller's name, phone, email, address, IP, recordings and transcripts. None of that is ever kept.
`clean()` copies a fixed list of non-personal fields out of each lead and drops the rest, and the dashboard only ever receives the
counts and sums built by `aggregate()`. Nothing here goes to an AI tool.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

BASE = "https://app.whatconverts.com/api/v1"
PER_PAGE = 2500                    # the API maximum
MAX_PAGES = 40
MAX_DAYS = 400                     # the API's range limit
TTL_S = 600
NOT_CONNECTED = ("WhatConverts is not connected yet: WHATCONVERTS_API_TOKEN and WHATCONVERTS_API_SECRET are not set on the server. "
                 "No lead numbers are shown until they are.")

# The only lead fields that are ever read from a response. Everything else (names, phones, emails, addresses, IP, notes, messages,
# recordings, transcripts, click ids) is dropped on arrival.
SAFE = ("lead_type", "lead_status", "date_created", "quotable", "quote_value", "sales_value", "lead_source", "lead_medium",
        "lead_campaign", "lead_keyword", "landing_url", "spam", "duplicate")

# McHale's crews send their fuel logs and vehicle checks (DVIR) through forms on the same website, and WhatConverts records each one as a web
# form lead. A form sent from one of these pages, or from the "log submitted" page that follows, is staff work, not a lead.
STAFF_PAGE = re.compile(r"^/(?:[a-z]+-)?(?:gas|diesel|dvir)(?:-[a-z]+)?/?$|^/confirmation[dg]\d*/?$", re.I)
TZ = ZoneInfo("America/New_York")  # McHale's own day, the one Google Ads and Meta report in

_cache = {}
_lock = threading.Lock()


class WhatConvertsError(RuntimeError):
    pass


def _env(name):
    return (os.environ.get(name) or "").strip()


def _token():
    """The API token. Railway holds it today under the misspelt name HATCONVERTS_API_TOKEN, so that one is read too."""
    return _env("WHATCONVERTS_API_TOKEN") or _env("HATCONVERTS_API_TOKEN")


def config_problem():
    if not (_token() and _env("WHATCONVERTS_API_SECRET")):
        return NOT_CONNECTED
    return None


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _truthy(v):
    return v is True or str(v).strip().lower() in ("true", "1", "yes")


def _path(url):
    """A landing page as its path only: the query string can carry anything, so it is cut off."""
    try:
        return urlsplit(str(url or "")).path or "/"
    except ValueError:
        return ""


def _day(v):
    """The US Eastern day of a WhatConverts time (sent in UTC); a value with no time in it is taken as the day it says."""
    s = str(v or "").strip()
    if len(s) <= 10:
        return s
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return s[:10]
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).astimezone(TZ).date().isoformat()


def is_staff_form(c):
    return c["type"] == "web_form" and bool(STAFF_PAGE.match(c["page"]))


def clean(lead):
    """One lead reduced to non-personal fields, with the day it came in (US Eastern)."""
    lead = lead or {}
    return {
        "day": _day(lead.get("date_created")),
        "type": re.sub(r"[\s-]+", "_", str(lead.get("lead_type") or "").strip().lower()) or "other",      # sent as "Phone Call", "Web Form"
        "status": str(lead.get("lead_status") or "").strip().lower(),
        "quotable": str(lead.get("quotable") or "").strip().lower(),
        "quote": _num(lead.get("quote_value")),
        "sales": _num(lead.get("sales_value")),
        "source": str(lead.get("lead_source") or "").strip().lower() or "(not set)",
        "medium": str(lead.get("lead_medium") or "").strip().lower() or "(not set)",
        "campaign": str(lead.get("lead_campaign") or "").strip() or "(not set)",
        "keyword": str(lead.get("lead_keyword") or "").strip().lower(),
        "page": _path(lead.get("landing_url")),
        "spam": _truthy(lead.get("spam")),
        "duplicate": _truthy(lead.get("duplicate")),
    }


def _get(params, http=None):
    http = http or requests.get
    try:
        r = http(BASE + "/leads", params=params, auth=(_token(), _env("WHATCONVERTS_API_SECRET")),
                 timeout=45, headers={"Accept": "application/json", "User-Agent": "Position2 client portal"})
    except requests.RequestException:
        raise WhatConvertsError("WhatConverts could not be reached. Try again in a minute.")
    if r.status_code in (401, 403):
        raise WhatConvertsError("WhatConverts refused the API token and secret. Check WHATCONVERTS_API_TOKEN and WHATCONVERTS_API_SECRET.")
    if r.status_code == 429:
        raise WhatConvertsError("WhatConverts is limiting requests right now. Try again in a few minutes.")
    if r.status_code >= 400:
        raise WhatConvertsError("WhatConverts answered with an error (%s)." % r.status_code)
    try:
        return r.json()
    except ValueError:
        raise WhatConvertsError("WhatConverts sent an answer that could not be read.")


def fetch_clean(start, end, http=None):
    """Every lead from start to end (ISO dates), as clean() rows. Raises WhatConvertsError."""
    d0, d1 = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    if (d1 - d0).days > MAX_DAYS:
        d0 = d1 - dt.timedelta(days=MAX_DAYS)
    params = {"start_date": d0.isoformat(), "end_date": (d1 + dt.timedelta(days=1)).isoformat(),
              "leads_per_page": PER_PAGE, "order": "asc"}
    if _env("WHATCONVERTS_PROFILE_ID"):
        params["profile_id"] = _env("WHATCONVERTS_PROFILE_ID")
    if _env("WHATCONVERTS_ACCOUNT_ID"):
        params["account_id"] = _env("WHATCONVERTS_ACCOUNT_ID")
    out, page, pages = [], 1, 1
    while page <= pages and page <= MAX_PAGES:
        body = _get(dict(params, page_number=page), http)
        pages = int(_num(body.get("total_pages")) or 1)
        out.extend(clean(x) for x in (body.get("leads") or []))
        page += 1
    return [c for c in out if d0.isoformat() <= c["day"] <= d1.isoformat()]


def aggregate(clean_leads):
    """The counts the page draws from: a cube of (day, type, source, medium, campaign, keyword) with how many leads, how many were
    marked quotable and the quote and sales values. Spam, duplicates and McHale's staff forms are counted apart and left out of everything else."""
    cube, spam, dup, staff = {}, 0, 0, 0
    for c in clean_leads:
        if c["spam"]:
            spam += 1
            continue
        if c["duplicate"]:
            dup += 1
            continue
        if is_staff_form(c):
            staff += 1
            continue
        if not c["day"]:
            continue
        k = (c["day"], c["type"], c["source"], c["medium"], c["campaign"], c["keyword"], c["page"])
        row = cube.setdefault(k, [0, 0, 0.0, 0.0])
        row[0] += 1
        row[1] += 1 if c["quotable"] == "yes" else 0
        row[2] += c["quote"]
        row[3] += c["sales"]
    rows = [list(k) + [v[0], v[1], round(v[2], 2), round(v[3], 2)] for k, v in sorted(cube.items())]
    return {"cols": ["day", "type", "source", "medium", "campaign", "keyword", "page", "leads", "quotable", "quote", "sales"],
            "rows": rows, "spam": spam, "duplicates": dup, "staff_forms": staff}


def report(start, end, force=False, http=None, now=None):
    """{connected, problem, ...aggregate}. Never raises: a failure comes back as `problem`, never as numbers."""
    problem = config_problem()
    if problem:
        return {"connected": False, "problem": problem}
    key = (start, end)
    now = now or time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and not force and now - hit[0] < TTL_S:
            return hit[1]
    try:
        out = dict(aggregate(fetch_clean(start, end, http)), connected=True, problem=None)
    except WhatConvertsError as e:
        return {"connected": False, "problem": str(e)}
    with _lock:
        _cache[key] = (now, out)
    return out

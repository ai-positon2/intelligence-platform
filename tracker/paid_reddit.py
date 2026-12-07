"""Reddit Ads API (v3): the read-only client the Master Agent's reddit_ads tool uses.

Three environment variables, the ones the platform already holds for the Reddit app: REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET and REDDIT_REFRESH_TOKEN (a permanent token granted
with the `adsread` scope). The access token it trades for lasts about an hour and is kept in this process until shortly before it ends. Nothing here writes: `get` reads a path,
`post` is only used for a report (Reddit runs reports as a POST), and master_tools allows no other path. Errors carry Reddit's own message so the model can correct a request.
"""
from __future__ import annotations

import threading
import time

BASE = "https://ads-api.reddit.com/api/v3"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
USER_AGENT = "position2-intelligence-platform/1.0 (read-only ads reporting)"
TIMEOUT_S = 90
MAX_PAGES = 40
_TOKEN = {"value": "", "until": 0.0}
_LOCK = threading.Lock()


class RedditError(Exception):
    def __init__(self, message, status=None, detail=""):
        super().__init__(message)
        self.status, self.detail = status, detail


class NotConfigured(RedditError):
    pass


def _env():
    import os
    cid, secret, refresh = (os.environ.get(k, "").strip() for k in ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN"))
    if not (cid and secret and refresh):
        raise NotConfigured("Reddit Ads is not connected on this server (REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET and REDDIT_REFRESH_TOKEN are all needed).")
    return cid, secret, refresh


def access_token(*, http=None, now=None, force=False):
    """A valid access token, refreshed with the refresh token when there is none or it is about to end."""
    import requests
    http = http or requests.post
    now = now if now is not None else time.time()
    with _LOCK:
        if _TOKEN["value"] and _TOKEN["until"] - 120 > now and not force:
            return _TOKEN["value"]
        cid, secret, refresh = _env()
        try:
            r = http(TOKEN_URL, auth=(cid, secret), data={"grant_type": "refresh_token", "refresh_token": refresh}, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_S)
        except Exception as e:                                                   # noqa: BLE001
            raise RedditError("Could not reach Reddit to sign in (%s)." % type(e).__name__) from e
        body = _json(r)
        if r.status_code != 200 or not isinstance(body, dict) or not body.get("access_token"):
            raise RedditError("Reddit refused the sign-in (%s%s). The refresh token may be revoked or missing the adsread scope." % (r.status_code, (": " + str(body.get("error"))) if isinstance(body, dict) and body.get("error") else ""),
                              status=r.status_code)
        _TOKEN["value"], _TOKEN["until"] = body["access_token"], now + float(body.get("expires_in") or 3600)
        return _TOKEN["value"]


def _json(r):
    try:
        return r.json()
    except Exception:                                                            # noqa: BLE001
        return {}


def _message(body):
    if isinstance(body, dict):
        err = body.get("error") if isinstance(body.get("error"), dict) else body
        return str(err.get("message") or err.get("detail") or err.get("error") or "")[:600]
    return ""


def request(method, path, params=None, body=None, *, http=None, sleep=time.sleep):
    """One call. A rejected token is renewed once; a rate limit (429) or a server hiccup (5xx) is retried once."""
    import requests
    http = http or requests.request
    url = path if path.startswith("http") else BASE + "/" + path.lstrip("/")
    renewed = retried = False
    while True:
        headers = {"Authorization": "Bearer " + access_token(),"User-Agent": USER_AGENT, "Accept": "application/json"}
        try:
            r = http(method, url, headers=headers, params=params or None, json=body if body is not None else None, timeout=TIMEOUT_S)
        except Exception as e:                                                   # noqa: BLE001
            raise RedditError("Could not reach Reddit (%s)." % type(e).__name__) from e
        if r.status_code == 200:
            return _json(r)
        if r.status_code == 401 and not renewed:
            renewed = True
            access_token(force=True)
            continue
        if (r.status_code == 429 or r.status_code >= 500) and not retried:
            retried = True
            try:
                wait = min(float(r.headers.get("Retry-After") or 3), 10.0)
            except (TypeError, ValueError):
                wait = 3.0
            sleep(wait)
            continue
        msg = _message(_json(r))
        if r.status_code in (401, 403):
            raise RedditError("Reddit says this token cannot read that (%s). It needs the adsread scope and access to the ad account%s" % (r.status_code, (": " + msg) if msg else "."),
                              status=r.status_code, detail=msg)
        raise RedditError("Reddit answered %s%s" % (r.status_code, (": " + msg) if msg else "."), status=r.status_code, detail=msg)


def get(path, params=None, *, paged=False, **kw):
    """The JSON of one GET, or with `paged` every page of a list put together (the next-page link of `pagination.next_url`, when Reddit gives one)."""
    first = request("GET", path, params, **kw)
    if not paged or not isinstance(first, dict) or not isinstance(first.get("data"), list):
        return first
    rows, page, pages = list(first["data"]), first, 1
    while pages < MAX_PAGES:
        nxt = ((page.get("pagination") or {}).get("next_url")) if isinstance(page.get("pagination"), dict) else None
        if not nxt:
            break
        page = request("GET", nxt, None, **kw)
        pages += 1
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            break
        rows.extend(page["data"])
    return {"data": rows}


def post_report(path, body, **kw):
    """A report is a POST that only reads."""
    return request("POST", path, None, body, **kw)

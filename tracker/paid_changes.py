"""Paid Marketing Agents: Change History, a Slack line for every Google Ads change made by someone who is not one of the account managers.

Every run reads each Google Ads account's change history (Google's change_event: who changed what, when and through which tool) for the last
two days and keeps only what it has not seen before. A change made by an address on the allowed list (the account managers, saved on the page,
never in this repository) is left alone; any other change is flagged: a person not on the list, a Google Ads script or automated rule run by
someone else, a recommendation Google applied on its own, a change with no address at all. Each account with flagged changes gets one line per
person in a single Slack message: "jane@agency.com (Google Ads Editor): paused 3 keywords, raised the P2_Brand budget from $50 to $70 a day".

  read_changes   Google's rows -> [change]
  summarize      [change] of one person -> the one-line summary
  new_since      which changes were not seen at the last run, and what to remember now
  run            one run over every Google account (the reads and the sender are handed in)

Google's change history has no rows for users given or losing access, manager (MCC) links or conversion actions, so each run also reads those
as they are now and flags what differs from the last run's snapshot (access_changes); Google does not say who made those changes.

Rules it keeps:
  * the first run sets the baseline: what it finds is marked seen and nothing is sent, and the same for an account read for the first time;
  * what was seen is remembered only once Slack took the message, so a message Slack refused is sent again at the next run;
  * an account that could not be read is named on the run and remembered as it was.

An account named in the saved settings' canvas mapping (saved on the page, never in this repository, like the allowed addresses) never goes
in the shared message: its flagged changes are appended instead to that account's own Slack Canvas (titled CANVAS_TITLE) in its own channel,
created the first time there is something to write. The canvas id is remembered under CANVAS_KEY so later runs append to the same one.

An account named in the saved settings' watch mapping (same place, same privacy) also flags changes by the addresses listed for it, even
though those addresses are on the allowed list for every other account: an account manager watched for just that one account.

Read only: nothing is changed in an ad account.
"""
from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor

AGENT = "changes"
LABEL = "Change History"
PAGE = "/p2/paid-marketing/change-history"
KEY = "settings:change-history"
SEEN_KEY = "changes:seen"
RECENT_KEY = "changes:recent"
RUNS_KEY = "runs:changes"
LOCK_KEY = "lock:changes"
ACCESS_KEY = "changes:access"      # the last snapshot of each account's access, manager links and conversion actions
CANVAS_KEY = "changes:canvas"      # {account name: canvas id}, the per-account canvases settings()["canvas"] writes to instead of the shared channel
DEFAULT_CHANNEL = "C0B322RN6SG"      # #adcopyqc
CANVAS_TITLE = "Change History"
READ_DAYS = 2                        # more than the time between two runs, and Google's time zones either way
LAG_HOURS = 6                        # Google can list a change a little after its time: a change this much older than the newest one seen is still looked at
LIMIT = 1000
RECENT_KEPT = 300
RUNS_KEPT = 30
MAX_ALLOW = 200
SECTIONS_PER_MESSAGE = 40
PHRASES = 6
WORKERS = 4
_EMAIL = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
_CHANNEL = re.compile(r"^[#@]?[A-Za-z0-9._-]{1,80}$")
_DOMAIN = re.compile(r"^@[^@\s,;<>]+\.[^@\s,;<>]+$")

_FIELDS = ("change_event.resource_name, change_event.change_date_time, change_event.user_email, change_event.client_type, change_event.change_resource_type, "
           "change_event.resource_change_operation, change_event.changed_fields, change_event.old_resource, change_event.new_resource, change_event.campaign, "
           "change_event.change_resource_name")
# Only change_event's own fields: selecting campaign.name or ad_group.name joins on them, and Google then leaves out every change that has no
# campaign or no ad group (campaign settings, asset groups, account assets...). The campaigns' names are read apart (campaign_names).
GAQL = ("SELECT " + _FIELDS + " FROM change_event WHERE change_event.change_date_time >= '%s' AND change_event.change_date_time <= '%s' "
        "ORDER BY change_event.change_date_time DESC LIMIT " + str(LIMIT))
GAQL_CAMPAIGNS = "SELECT campaign.resource_name, campaign.name FROM campaign WHERE campaign.resource_name IN (%s)"

CLIENTS = {"GOOGLE_ADS_WEB_CLIENT": "Google Ads", "GOOGLE_ADS_AUTOMATED_RULE": "an automated rule", "GOOGLE_ADS_SCRIPTS": "a script", "GOOGLE_ADS_BULK_UPLOAD": "a bulk upload",
           "GOOGLE_ADS_EDITOR": "Google Ads Editor", "GOOGLE_ADS_MOBILE_APP": "the Google Ads app", "GOOGLE_ADS_RECOMMENDATIONS": "a recommendation applied",
           "GOOGLE_ADS_API": "the API", "GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION": "a recommendation Google applied automatically", "SEARCH_ADS_360_SYNC": "Search Ads 360",
           "SEARCH_ADS_360_POST": "Search Ads 360", "INTERNAL_TOOL": "a Google tool", "OTHER": "another tool",
           "SNAPSHOT": "someone (Google does not say who)", "STATUS": "someone (Google does not say who)"}

# Google's resource type -> (one, many, the key of the resource in old_resource / new_resource)
NOUNS = {"AD": ("ad", "ads", "ad"), "AD_GROUP_AD": ("ad", "ads", "adGroupAd"), "AD_GROUP": ("ad group", "ad groups", "adGroup"),
         "AD_GROUP_CRITERION": ("keyword", "keywords", "adGroupCriterion"), "CAMPAIGN": ("campaign", "campaigns", "campaign"),
         "CAMPAIGN_BUDGET": ("budget", "budgets", "campaignBudget"), "AD_GROUP_BID_MODIFIER": ("bid adjustment", "bid adjustments", "adGroupBidModifier"),
         "CAMPAIGN_CRITERION": ("campaign targeting setting", "campaign targeting settings", "campaignCriterion"), "FEED": ("feed", "feeds", "feed"),
         "FEED_ITEM": ("feed item", "feed items", "feedItem"), "CAMPAIGN_FEED": ("campaign feed", "campaign feeds", "campaignFeed"),
         "AD_GROUP_FEED": ("ad group feed", "ad group feeds", "adGroupFeed"), "ASSET": ("asset", "assets", "asset"),
         "CUSTOMER_ASSET": ("account asset", "account assets", "customerAsset"), "CAMPAIGN_ASSET": ("campaign asset", "campaign assets", "campaignAsset"),
         "AD_GROUP_ASSET": ("ad group asset", "ad group assets", "adGroupAsset"), "ASSET_SET": ("asset set", "asset sets", "assetSet"),
         "ASSET_SET_ASSET": ("asset set item", "asset set items", "assetSetAsset"), "CAMPAIGN_ASSET_SET": ("campaign asset set", "campaign asset sets", "campaignAssetSet")}
_CRIT_NOUNS = {"KEYWORD": ("keyword", "keywords"), "LOCATION": ("location", "locations"), "PROXIMITY": ("location radius", "location radii"),
               "AD_SCHEDULE": ("ad schedule", "ad schedules"), "DEVICE": ("device setting", "device settings"), "LANGUAGE": ("language", "languages"),
               "AGE_RANGE": ("age range", "age ranges"), "GENDER": ("gender", "genders"), "USER_LIST": ("audience", "audiences"), "PLACEMENT": ("placement", "placements"),
               "KEYWORD_THEME": ("keyword theme", "keyword themes"), "WEBPAGE": ("page target", "page targets"), "USER_INTEREST": ("audience", "audiences"),
               "AUDIENCE": ("audience", "audiences"), "TOPIC": ("topic", "topics"), "INCOME_RANGE": ("income range", "income ranges"), "PARENTAL_STATUS": ("parental status", "parental statuses")}
# change_status types (what changed, without who) -> (one, many, the change_status field holding the resource's name)
STATUS_TYPES = {"AD_GROUP": ("ad group", "ad groups", "adGroup"), "AD_GROUP_AD": ("ad", "ads", "adGroupAd"),
                "AD_GROUP_CRITERION": ("ad group keyword or targeting item", "ad group keywords or targeting items", "adGroupCriterion"),
                "CAMPAIGN": ("campaign setting", "campaign settings", "campaign"),
                "CAMPAIGN_CRITERION": ("campaign targeting item", "campaign targeting items", "campaignCriterion"),
                "AD_GROUP_BID_MODIFIER": ("bid adjustment", "bid adjustments", "adGroupBidModifier"), "ASSET": ("asset", "assets", "asset"),
                "CUSTOMER_ASSET": ("account asset", "account assets", "customerAsset"), "CAMPAIGN_ASSET": ("campaign asset", "campaign assets", "campaignAsset"),
                "AD_GROUP_ASSET": ("ad group asset", "ad group assets", "adGroupAsset"), "ASSET_GROUP": ("asset group", "asset groups", "assetGroup"),
                "SHARED_SET": ("shared list", "shared lists", "sharedSet"), "CAMPAIGN_SHARED_SET": ("campaign shared list", "campaign shared lists", "campaignSharedSet"),
                "FEED": ("feed", "feeds", "feed"), "FEED_ITEM": ("feed item", "feed items", "feedItem"),
                "COMBINED_AUDIENCE": ("audience", "audiences", "combinedAudience"), "UNKNOWN": ("item of another kind", "items of other kinds", "")}
_STATUS_OP = {"ADDED": "CREATE", "REMOVED": "REMOVE", "CHANGED": "UPDATE"}
_STATUS_VERB = {"ENABLED": "enabled", "PAUSED": "paused", "REMOVED": "removed"}
_BID_FIELDS = {"bidding_strategy_type", "target_cpa", "target_roas", "maximize_conversions", "maximize_conversion_value", "manual_cpc", "target_spend", "bidding_strategy",
               "target_impression_share", "manual_cpm", "percent_cpc"}
_URL_FIELDS = {"final_urls", "final_mobile_urls", "tracking_url_template", "final_url_suffix", "url_custom_parameters"}


class BadRequest(ValueError):
    pass


def _get(row, *path, default=None):
    for p in path:
        if not isinstance(row, dict):
            return default
        row = row.get(p)
    return default if row is None else row


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def _snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _fields(raw):
    """The changed fields as snake_case leaves ("campaign.status" -> "status", "keyword.text" -> "keyword.text")."""
    out = set()
    for f in str(raw or "").replace(",", " ").split():
        f = ".".join(_snake(p) for p in f.strip().split("."))
        if f:
            out.add(f)
            out.add(f.split(".")[-1])
            out.add(f.split(".")[0])
    return out


def _time(v):
    try:
        return dt.datetime.fromisoformat(str(v)[:19])
    except ValueError:
        return None


# ── Settings (who is allowed, where it goes) ─────────────────────────────────

_CANVAS_LINE = re.compile(r"^(.+?)\s*(?:->|=>|=|:)\s*([#@]?[A-Za-z0-9._-]{1,80})$")
_WATCH_LINE = re.compile(r"^(.+?)\s*(?:->|=>|=|:)\s*(.+)$")
MAX_CANVAS = 20
MAX_WATCH = 20


def clean_settings(data):
    """{allow: [email or @domain], channel, canvas: {account name: channel}, watch: {account name: [email]}} from what the page sent, or
    BadRequest."""
    if not isinstance(data, dict):
        raise BadRequest("Send the allowed addresses and the channel.")
    raw = data.get("allow")
    if isinstance(raw, str):
        raw = re.split(r"[,;\s]+", raw)
    allow = []
    for e in raw or []:
        e = str(e).strip().lower()
        if not e:
            continue
        if not (_EMAIL.match(e) or _DOMAIN.match(e)):
            raise BadRequest("%s is not an email address (or a whole domain written as @domain.com)." % e[:80])
        if e not in allow:
            allow.append(e)
    if len(allow) > MAX_ALLOW:
        raise BadRequest("At most %d allowed addresses." % MAX_ALLOW)
    channel = str(data.get("channel") or "").strip() or DEFAULT_CHANNEL
    if not _CHANNEL.match(channel):
        raise BadRequest("The Slack channel must be a channel id (C0...) or a #name.")
    return {"allow": allow, "channel": channel, "canvas": _clean_canvas(data.get("canvas")), "watch": _clean_watch(data.get("watch"))}


def _clean_canvas(raw):
    """{account name: channel}: the accounts whose flagged changes go only to their own Slack Canvas (CANVAS_TITLE) in that channel, never to
    the shared one. Saved on the page like the allowed addresses, never written to this repository. Takes a dict, or textarea lines written
    "Account name -> channel"."""
    if raw is None:
        return {}
    if isinstance(raw, str):
        pairs = {}
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            m = _CANVAS_LINE.match(line)
            if not m:
                raise BadRequest('"%s" should be written "Account name -> Slack channel".' % line[:80])
            pairs[m.group(1).strip()] = m.group(2)
        raw = pairs
    if not isinstance(raw, dict):
        raise BadRequest("The canvas accounts must be an account name and a Slack channel, one per line.")
    out = {}
    for name, channel in raw.items():
        name, channel = str(name or "").strip(), str(channel or "").strip()
        if not name or not channel:
            continue
        if not _CHANNEL.match(channel):
            raise BadRequest("The Slack channel for %s must be a channel id (C0...) or a #name." % name[:80])
        out[name] = channel
    if len(out) > MAX_CANVAS:
        raise BadRequest("At most %d canvas accounts." % MAX_CANVAS)
    return out


def _clean_watch(raw):
    """{account name: [email]}: for that account only, flag changes by these addresses too, even though they are on the allowed list
    (an account manager who should be watched for just one account). Saved on the page like the allowed addresses, never written to this
    repository. Takes a dict, or textarea lines written "Account name -> email, email"."""
    if raw is None:
        return {}
    if isinstance(raw, str):
        pairs = {}
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            m = _WATCH_LINE.match(line)
            if not m:
                raise BadRequest('"%s" should be written "Account name -> email address".' % line[:80])
            pairs[m.group(1).strip()] = m.group(2)
        raw = pairs
    if not isinstance(raw, dict):
        raise BadRequest("The watched addresses must be an account name and email addresses, one per line.")
    out = {}
    for name, emails in raw.items():
        name = str(name or "").strip()
        if not name:
            continue
        if isinstance(emails, str):
            emails = re.split(r"[,;\s]+", emails)
        clean = []
        for e in emails or []:
            e = str(e).strip().lower()
            if not e:
                continue
            if not _EMAIL.match(e):
                raise BadRequest("%s is not an email address." % e[:80])
            if e not in clean:
                clean.append(e)
        if clean:
            out[name] = clean
    if len(out) > MAX_WATCH:
        raise BadRequest("At most %d accounts with watched addresses." % MAX_WATCH)
    return out


def settings(store):
    saved = store.state_get(KEY) or {}
    return {"allow": list(saved.get("allow") or []), "channel": saved.get("channel") or DEFAULT_CHANNEL, "canvas": dict(saved.get("canvas") or {}),
            "watch": {k: list(v) for k, v in (saved.get("watch") or {}).items()}, "savedBy": saved.get("savedBy") or "", "savedAt": saved.get("savedAt") or ""}


def save_settings(store, data, who, now=None):
    clean = clean_settings(data)
    clean.update(savedBy=str(who or ""), savedAt=(now or dt.datetime.now(dt.timezone.utc)).isoformat())
    store.state_set(KEY, clean)
    return settings(store)


def _name_is(name, email):
    """Whether a person's name as Meta writes it ("Ebin V Edison") is the owner of an address (ebin.edison@...): every word before the @ is in the name."""
    words = {w for w in re.split(r"[^a-z]+", str(name or "").lower()) if w}
    mine = [w for w in re.split(r"[^a-z]+", str(email or "").split("@")[0].lower()) if w]
    return bool(mine) and all(w in words for w in mine)


def allowed(email, allow):
    """Whether an address is on the allowed list. Meta gives a name, not an address, so a name (no @) is allowed when it is the owner of an allowed
    address (_name_is)."""
    e = str(email or "").strip().lower()
    if not e:
        return False
    if "@" not in e:
        return any(not a.startswith("@") and _name_is(e, a) for a in allow)
    return any(e == a or (a.startswith("@") and e.endswith(a)) for a in allow)


# ── Google's rows ────────────────────────────────────────────────────────────

def read_changes(rows, names=None):
    """[{id, at, user, client, type, op, fields, campaign, adGroup, old, new}] from Google's change_event rows (newest first, as Google gives them)."""
    out = []
    for r in rows or []:
        e = r.get("changeEvent") or {}
        at = str(e.get("changeDateTime") or "")[:26]
        rid = str(e.get("resourceName") or "")
        if not at:
            continue
        out.append({"id": rid or at, "at": at, "user": str(e.get("userEmail") or "").strip().lower(), "client": str(e.get("clientType") or ""),
                    "type": str(e.get("changeResourceType") or ""), "op": str(e.get("resourceChangeOperation") or ""), "fields": sorted(_fields(e.get("changedFields"))),
                    "campaign": str((names or {}).get(e.get("campaign")) or _get(r, "campaign", "name", default="") or ""), "adGroup": str(_get(r, "adGroup", "name", default="") or ""),
                    "old": e.get("oldResource") or {}, "new": e.get("newResource") or {}})
    return out


def who(change):
    """Who made a change, as the line names them: the address, else the tool."""
    return change["user"] or CLIENTS.get(change["client"]) or "an unknown source"


def via(change):
    """The tool a person used, when it says something ("" for the Google Ads website)."""
    if not change["user"] or change["client"] in ("GOOGLE_ADS_WEB_CLIENT", "SNAPSHOT", ""):
        return ""
    return CLIENTS.get(change["client"], "")


def _noun(change):
    if change["client"] == "STATUS":
        one, many, _k = STATUS_TYPES.get(change["type"], (change["type"].lower().replace("_", " ") or "item", (change["type"].lower().replace("_", " ") or "item") + "s", ""))
        return one, many, {}
    one, many, key = NOUNS.get(change["type"], (change["type"].lower().replace("_", " ") or "setting", (change["type"].lower().replace("_", " ") or "setting") + "s", ""))
    res = _get(change["new"], key) or _get(change["old"], key) or {}
    if change["type"] in ("AD_GROUP_CRITERION", "CAMPAIGN_CRITERION"):
        kind = str(res.get("type") or "")
        if not kind:
            kind = _snake(next((k for k in ("keyword", "location", "proximity", "adSchedule", "device", "language", "ageRange", "gender", "userList", "placement") if k in res), "")).upper()
        if kind in _CRIT_NOUNS:
            one, many = _CRIT_NOUNS[kind]
        elif kind and change["type"] == "AD_GROUP_CRITERION":
            one, many = "ad group targeting setting", "ad group targeting settings"
        if res.get("negative"):
            one, many = "negative " + one, "negative " + many
    return one, many, res


def _verb(change, res):
    """What was done: added, removed, enabled, paused, or a word for what was edited."""
    op, f = change["op"], set(change["fields"])
    if op == "CREATE":
        return "added"
    if op == "REMOVE":
        return "removed"
    status = str(res.get("status") or "")
    if "status" in f and status in _STATUS_VERB:
        return _STATUS_VERB[status]
    if change["type"] == "CAMPAIGN" and f & _BID_FIELDS:
        return "changed the bidding of"
    if f & {"cpc_bid_micros", "cpm_bid_micros", "cpv_bid_micros", "bid_modifier", "target_cpa_micros", "target_roas"}:
        return "changed the bids of"
    if f & _URL_FIELDS:
        return "changed the URLs of"
    if change["type"] == "CAMPAIGN" and f & {"start_date", "end_date"}:
        return "changed the dates of"
    if f & {"name"} and len(f - {"name", "campaign", "ad_group", "ad_group_ad", "resource_name"}) <= 1:
        return "renamed"
    return "edited"


def _budget_phrase(change, currency, money):
    was = _num(_get(change["old"], "campaignBudget", "amountMicros"))
    now = _num(_get(change["new"], "campaignBudget", "amountMicros"))
    if change["op"] != "UPDATE" or was is None or now is None or was == now:
        return None
    name = change["campaign"] or str(_get(change["new"], "campaignBudget", "name", default="") or "")
    return "%s %sbudget from %s to %s a day" % ("raised the" if now > was else "lowered the", (name + " ") if name else "", money(was / 1e6, currency), money(now / 1e6, currency))


def _plain_money(v, currency):
    return ("$%s" if currency == "USD" else "%s " % currency + "%s") % ("{:,.0f}".format(v) if v == int(v) else "{:,.2f}".format(v))


def summarize(changes, currency="USD", money=None):
    """The one-line summary of what one person did in one account: the actions counted ("paused 3 keywords"), a budget with its amounts, the
    campaigns named when few, the oldest to the newest, at most PHRASES actions and "and N more"."""
    money = money or _plain_money
    counts, order, extra, camps = {}, [], [], []
    for c in sorted(changes, key=lambda c: c["at"]):
        if c.get("phrase"):
            if c["phrase"] not in extra:
                extra.append(c["phrase"])
            continue
        if c["campaign"] and c["campaign"] not in camps:
            camps.append(c["campaign"])
        if c["type"] == "CAMPAIGN_BUDGET":
            b = _budget_phrase(c, currency, money)
            if b:
                if b not in extra:
                    extra.append(b)
                continue
        one, many, res = _noun(c)
        verb = _verb(c, res)
        if c["type"] == "CAMPAIGN" and c["campaign"] and verb in ("enabled", "paused", "removed", "added", "changed the bidding of", "changed the dates of", "renamed"):
            p = "%s the campaign %s" % (verb, c["campaign"]) if verb != "renamed" else "renamed a campaign to %s" % c["campaign"]
            if p not in extra:
                extra.append(p)
            continue
        k = (verb, one, many)
        if k not in counts:
            order.append(k)
            counts[k] = {"n": 0, "text": set()}
        counts[k]["n"] += 1
        text = _get(res, "keyword", "text")
        if text:
            counts[k]["text"].add(str(text))
    phrases = list(extra)
    for k in order:
        verb, one, many = k
        n, texts = counts[k]["n"], counts[k]["text"]
        if n == 1 and len(texts) == 1:
            phrases.append('%s the %s "%s"' % (verb, one, next(iter(texts))))
        else:
            phrases.append("%s %s" % (verb, ("a" + ("n" if one[:1] in "aeiou" else "") + " " + one) if n == 1 else "%d %s" % (n, many)))
    more = len(phrases) - PHRASES
    line = ", ".join(phrases[:PHRASES]) + (", and %d more" % more if more > 0 else "")
    rest = [c for c in camps if c not in line]
    if rest:
        line += " (in %s)" % (", ".join(rest[:3]) + (" +%d" % (len(rest) - 3) if len(rest) > 3 else ""))
    total = len(changes)
    line = line[:1].upper() + line[1:]
    return "%s. %s." % (line, "1 change" if total == 1 else "%d changes" % total) if line else ("%d changes" % total)


# ── What is new since the last run ───────────────────────────────────────────

def new_since(changes, seen):
    """(the changes not seen before, what to remember now). `seen` is {last, ids} from the last run, or None for an account read the first time
    (then nothing is new). Remembered: the newest change's time and the ids of the changes within LAG_HOURS of it."""
    newest = max((c["at"] for c in changes), default=(seen or {}).get("last") or "")
    t = _time(newest)
    floor = (t - dt.timedelta(hours=LAG_HOURS)).isoformat(sep=" ") if t else ""
    keep = {"last": newest, "ids": sorted({c["id"] for c in changes if c["at"] >= floor})[:3000]}
    if seen is None:
        return [], keep
    old_ids = set(seen.get("ids") or [])
    last = _time(seen.get("last"))
    cut = (last - dt.timedelta(hours=LAG_HOURS)).isoformat(sep=" ") if last else ""
    fresh = [c for c in changes if c["id"] not in old_ids and c["at"] >= cut]
    return fresh, keep


def flagged(changes, allow, watch=None):
    """The changes to flag: anyone not on the allowed list, plus anyone in `watch` (addresses watched for this one account even though
    they are on the allowed list elsewhere)."""
    watch = watch or ()
    return [c for c in changes if c["user"] in watch or (c.get("meta") and any(_name_is(c["user"], w) for w in watch)) or not allowed(c["user"], allow)]


def by_person(changes):
    """[(who, via, [change])] the people (or tools) in the order of their first change."""
    groups, order = {}, []
    for c in sorted(changes, key=lambda c: c["at"]):
        k = (who(c), via(c))
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(c)
    return [(k[0], k[1], groups[k]) for k in order]


# ── The Slack message ────────────────────────────────────────────────────────

def _mk(v):
    return str(v or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("*", "∗")


def lines_for(account, changes, currency="USD", money=None):
    """[{who, via, line, count, first, last}] for one account's flagged changes, one per person."""
    out = []
    for name, tool, cs in by_person(changes):
        out.append({"who": name, "via": tool, "line": summarize(cs, currency, money), "count": len(cs), "first": cs[0]["at"][:16], "last": cs[-1]["at"][:16],
                    "accountId": account["id"], "accountName": account["name"], "platform": account.get("platform") or "google"})
    return out


def _platforms(found):
    """The platforms of the accounts in a message, for its heading: Google Ads, Meta or both."""
    metas = {bool((f["account"] or {}).get("platform") == "meta") for f in found}
    return "Google Ads and Meta" if metas == {True, False} else ("Meta" if metas == {True} else "Google Ads")


def messages(found, link, now):
    """[(text, blocks)] for the accounts with flagged changes ([{account, lines}]): one section per account, its bold name first (the account
    manager's line is added on the way to Slack), split into several messages when there are many."""
    total = sum(x["count"] for f in found for x in f["lines"])
    out = []
    chunks = [found[i:i + SECTIONS_PER_MESSAGE] for i in range(0, len(found), SECTIONS_PER_MESSAGE)] or []
    for n, chunk in enumerate(chunks):
        blocks = [{"type": "header", "text": {"type": "plain_text", "text": "Change History" + (" (%d of %d)" % (n + 1, len(chunks)) if len(chunks) > 1 else "")}},
                  {"type": "context", "elements": [{"type": "mrkdwn", "text": "%s changes by someone other than the account managers: %d in %d account%s, read %s UTC" % (
                      _platforms(found), total, len(found), "" if len(found) == 1 else "s", now.strftime("%d %b %H:%M"))}]}]
        for f in chunk:
            rows = ["•  %s%s: %s" % (_mk(x["who"]), (" (%s)" % _mk(x["via"])) if x["via"] else "", _mk(x["line"])) for x in f["lines"]]
            label = f["account"]["name"] + (" (Meta)" if f["account"].get("platform") == "meta" else "")
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": ("*%s*\n" % _mk(label) + "\n".join(rows))[:2900]}})
        blocks.append({"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Open Change History"}, "url": link}]})
        text = "Change History: %d change%s by someone other than the account managers in %s" % (
            total, "" if total == 1 else "s", ", ".join(f["account"]["name"] for f in chunk[:5]) + (" +%d" % (len(chunk) - 5) if len(chunk) > 5 else ""))
        out.append((text, blocks))
    return out


# ── An account's own canvas (settings()["canvas"]): a running log in its own channel instead of the shared message ──────────

CANVAS_ROWS_KEY = "changes:canvas_rows"   # {account name: [row, newest first]}, what each account's canvas table shows (the canvas is rewritten from it)
MAX_CANVAS_ROWS = 200


def _cell(v):
    return re.sub(r"\s+", " ", str(v or "")).replace("|", "/").strip()


def canvas_rows(item, now):
    """The table rows one run adds to an account's canvas ([{who, via, line, count}] -> [{at, who, line, count}]), read time in UTC."""
    return [{"at": now.strftime("%d %b %H:%M"), "who": x["who"] + (" (%s)" % x["via"] if x["via"] else "") + (" · Meta" if x.get("platform") == "meta" else ""),
             "line": x["line"], "count": x["count"]} for x in item["lines"]]


def canvas_doc(name, rows, now):
    """The whole canvas for one account: heading, a note, then a table of the flagged changes, newest first."""
    nl = chr(10)
    table = "".join("|%s|%s|%s|%s|" % (_cell(r["at"]), _cell(r["who"]), _cell(r["line"]), _cell(r["count"])) + nl for r in rows)
    note = ("Every change the Change History alert has flagged for %s: it tracks all account changes made by someone other than the account managers, "
            "not only ad copy edits. Newest first." % name)
    head = nl.join(["# %s AD Copy Changes" % name, "", "::: {.callout}", note, ":::", "", "|Read (UTC)|Who|What changed|Changes|", "|  ---  |  ---  |  ---  |  ---  |"])
    return head + nl + table + nl + "*Source: the Change History alert, last read %s UTC.*" % now.strftime("%Y-%m-%d %H:%M") + nl


def canvas_id_for(store, deliver, name, channel, now=None):
    """The canvas id this account writes to, creating it (named CANVAS_TITLE, in `channel`) the first time."""
    ids = store.state_get(CANVAS_KEY) or {}
    cid = ids.get(name)
    if cid:
        return cid
    cid = deliver.canvas_create(CANVAS_TITLE, channel, canvas_doc(name, [], now or dt.datetime.now(dt.timezone.utc)))
    store.state_set(CANVAS_KEY, dict(ids, **{name: cid}))
    return cid


def canvas_write(store, deliver, name, channel, new_rows, now, keep=True):
    """Puts `new_rows` at the top of the account's canvas table and rewrites the canvas. With keep=False (a test) they are shown but not remembered."""
    cid = canvas_id_for(store, deliver, name, channel, now)
    saved = (store.state_get(CANVAS_ROWS_KEY) or {}).get(name) or []
    rows = (list(new_rows) + list(saved))[:MAX_CANVAS_ROWS]
    deliver.canvas_replace(cid, canvas_doc(name, rows, now))
    if keep:
        store.state_set(CANVAS_ROWS_KEY, dict(store.state_get(CANVAS_ROWS_KEY) or {}, **{name: rows}))


def test_canvas(store, deliver):
    """A made-up entry through the real canvas of every saved canvas account, to prove the wiring. {results: {account name: {ok, error}}}."""
    now = dt.datetime.now(dt.timezone.utc)
    out = {}
    for name, channel in settings(store)["canvas"].items():
        try:
            row = {"at": now.strftime("%d %b %H:%M"), "who": "Test", "line": "This row only proves the canvas wiring works; it is not a real change and goes at the next run.", "count": 0}
            canvas_write(store, deliver, name, channel, [row], now, keep=False)
            out[name] = {"ok": True, "error": ""}
        except Exception as e:                                                      # noqa: BLE001 (one account's failure never stops the rest)
            out[name] = {"ok": False, "error": ("%s" % e)[:300]}
    return {"results": out}


# ── What change history leaves out: access, manager links, conversion actions ──
# Google's change_event has no row for a user given or losing access, a manager (MCC) account linked or unlinked, or a conversion action
# added or edited. Each run reads these as they are now and compares them with the last run's snapshot; what differs is a change. Google does
# not say who made it (except the inviter of a new user), so it is flagged unless the inviter is on the allowed list.

GAQL_MANAGERS = "SELECT customer_manager_link.manager_customer, customer_manager_link.status FROM customer_manager_link"
GAQL_USERS = ("SELECT customer_user_access.email_address, customer_user_access.access_role, customer_user_access.inviter_user_email_address "
              "FROM customer_user_access")
GAQL_CONVERSIONS = ("SELECT conversion_action.id, conversion_action.name, conversion_action.status, conversion_action.primary_for_goal, "
                    "conversion_action.counting_type FROM conversion_action")
_LINK_WORD = {"ACTIVE": "linked", "PENDING": "invited", "INACTIVE": "unlinked", "REFUSED": "refused", "CANCELED": "canceled"}
_ROLE_WORD = {"ADMIN": "admin", "STANDARD": "standard", "READ_ONLY": "read-only", "EMAIL_ONLY": "email-only"}
_COUNT_WORD = {"ONE_PER_CLICK": "one per click", "MANY_PER_CLICK": "every conversion"}
_CONV_STATUS = {"ENABLED": "enabled it", "HIDDEN": "hid it"}


def _cid(resource):
    d = re.sub(r"\D", "", str(resource or "").rsplit("/", 1)[-1])
    return "%s-%s-%s" % (d[:3], d[3:6], d[6:]) if len(d) == 10 else d


def _word(table, v):
    return table.get(v) or str(v or "").lower().replace("_", " ")


def read_access(account_id, search):
    """{managers: {id: status}, users: {email: {role, inviter}}, conversions: {id: {name, status, primary, counting}}} as they are now. A part
    Google refuses (no permission, say) is None and is not compared; a quota refusal stops the read."""
    def part(query, fn):
        try:
            return fn(search(account_id, query) or [])
        except Exception as e:                                                      # noqa: BLE001
            if getattr(e, "kind", "") == "quota":
                raise
            return None

    def managers(rows):
        return {_cid(_get(r, "customerManagerLink", "managerCustomer")): str(_get(r, "customerManagerLink", "status", default=""))
                for r in rows if _get(r, "customerManagerLink", "managerCustomer")}

    def users(rows):
        return {str(_get(r, "customerUserAccess", "emailAddress")).strip().lower(): {
            "role": str(_get(r, "customerUserAccess", "accessRole", default="")),
            "inviter": str(_get(r, "customerUserAccess", "inviterUserEmailAddress", default="")).strip().lower()}
            for r in rows if _get(r, "customerUserAccess", "emailAddress")}

    def conversions(rows):
        return {str(_get(r, "conversionAction", "id")): {
            "name": str(_get(r, "conversionAction", "name", default="")), "status": str(_get(r, "conversionAction", "status", default="")),
            "primary": bool(_get(r, "conversionAction", "primaryForGoal", default=False)),
            "counting": str(_get(r, "conversionAction", "countingType", default=""))}
            for r in rows if _get(r, "conversionAction", "id")}
    return {"managers": part(GAQL_MANAGERS, managers), "users": part(GAQL_USERS, users), "conversions": part(GAQL_CONVERSIONS, conversions)}


def _snap_change(at, key, phrase, user=""):
    return {"id": "snapshot:" + key, "at": at, "user": user, "client": "SNAPSHOT", "type": "SNAPSHOT", "op": "", "fields": [], "campaign": "", "adGroup": "",
            "old": {}, "new": {}, "phrase": phrase}


def access_changes(old, new, at):
    """[change] for what differs between two snapshots (read_access). A part missing from either one is not compared."""
    old, new, out = old or {}, new or {}, []
    a, b = old.get("managers"), new.get("managers")
    if a is not None and b is not None:
        for m in sorted(set(a) | set(b)):
            was, now = a.get(m), b.get(m)
            if was == now:
                continue
            if was is None:
                p = "%s the manager account %s" % ({"PENDING": "invited", "ACTIVE": "linked"}[now], m) if now in ("PENDING", "ACTIVE") \
                    else "added a link to the manager account %s (%s)" % (m, _word(_LINK_WORD, now))
            elif now is None:
                p = "removed the link to the manager account %s" % m
            else:
                p = "changed the link to the manager account %s from %s to %s" % (m, _word(_LINK_WORD, was), _word(_LINK_WORD, now))
            out.append(_snap_change(at, "manager:%s:%s:%s" % (m, was, now), p))
    a, b = old.get("users"), new.get("users")
    if a is not None and b is not None:
        for e in sorted(set(a) | set(b)):
            was, now = a.get(e), b.get(e)
            if was is None:
                out.append(_snap_change(at, "user:%s:+%s" % (e, now["role"]), "gave %s %s access" % (e, _word(_ROLE_WORD, now["role"])), now.get("inviter", "")))
            elif now is None:
                out.append(_snap_change(at, "user:%s:-" % e, "removed %s's access" % e))
            elif was["role"] != now["role"]:
                out.append(_snap_change(at, "user:%s:%s>%s" % (e, was["role"], now["role"]), "changed %s's access from %s to %s" % (
                    e, _word(_ROLE_WORD, was["role"]), _word(_ROLE_WORD, now["role"]))))
    a, b = old.get("conversions"), new.get("conversions")
    if a is not None and b is not None:
        for cid in sorted(set(a) | set(b)):
            was, now = a.get(cid), b.get(cid)
            if was == now:
                continue
            name = '"%s"' % (now or was)["name"]
            if was is None:
                p = "added the conversion action %s" % name
            elif now is None or (now["status"] == "REMOVED" and was["status"] != "REMOVED"):
                p = "removed the conversion action %s" % name
            else:
                bits = []
                if was["name"] != now["name"]:
                    bits.append('renamed it from "%s"' % was["name"])
                if was["status"] != now["status"]:
                    bits.append(_CONV_STATUS.get(now["status"], "set its status to " + _word({}, now["status"])))
                if was["primary"] != now["primary"]:
                    bits.append("made it %s" % ("primary" if now["primary"] else "secondary"))
                if was["counting"] != now["counting"]:
                    bits.append("set it to count %s" % _word(_COUNT_WORD, now["counting"]))
                if not bits:
                    continue
                p = "changed the conversion action %s (%s)" % (name, ", ".join(bits))
            out.append(_snap_change(at, "conversion:%s:%s" % (cid, p), p))
    return out


def _merge_access(old, new):
    """The snapshot to keep: each part as read now, or as it was when it could not be read."""
    old, new = old or {}, new or {}
    return {k: (new.get(k) if new.get(k) is not None else old.get(k)) for k in ("managers", "users", "conversions")}


# ── One run ──────────────────────────────────────────────────────────────────

def campaign_names(account_id, search, ids):
    """{campaign resource name: name} for these campaigns; {} when Google refuses (the lines then go without them)."""
    ids = sorted(set(ids) - {""})
    out = {}
    for k in range(0, len(ids), 200):
        try:
            got = search(account_id, GAQL_CAMPAIGNS % ", ".join("'%s'" % x for x in ids[k:k + 200] if "'" not in x))
        except Exception as e:                                                      # noqa: BLE001
            if getattr(e, "kind", "") == "quota":
                raise
            return out
        for r in got or []:
            c = r.get("campaign") or {}
            if c.get("resourceName"):
                out[c["resourceName"]] = str(c.get("name") or "")
    return out


# change_status: Google's list of what changed (one row per item, its last change), without who. change_event leaves some changes out
# (a big Google Ads Editor upload, for one), so an item change_status lists that no change_event row explains is a change too, by someone
# Google does not name.
_STATUS_FIELDS = ["change_status.resource_name", "change_status.resource_type", "change_status.resource_status", "change_status.last_change_date_time",
                  "change_status.campaign"]
_STATUS_KEYS = ["change_status.ad_group", "change_status.ad_group_ad", "change_status.ad_group_criterion", "change_status.campaign_criterion",
                "change_status.ad_group_bid_modifier", "change_status.asset", "change_status.customer_asset", "change_status.campaign_asset",
                "change_status.ad_group_asset", "change_status.asset_group", "change_status.shared_set", "change_status.campaign_shared_set",
                "change_status.feed", "change_status.feed_item", "change_status.combined_audience"]
GAQL_STATUS = ("SELECT %s FROM change_status WHERE change_status.last_change_date_time >= '%s' AND change_status.last_change_date_time <= '%s' "
               "ORDER BY change_status.last_change_date_time DESC LIMIT 10000")


def _ad_id(resource):
    """The ad's id in customers/1/ads/9 or customers/1/adGroupAds/5~9, so an AD change_event row explains an AD_GROUP_AD change_status row."""
    tail = str(resource or "").rsplit("/", 1)[-1]
    return tail.rsplit("~", 1)[-1] if ("/ads/" in str(resource) or "/adGroupAds/" in str(resource)) else ""


def status_changes(account_id, search, since, until, explained):
    """[change] for the items change_status lists between two times that no change_event row explains (`explained`: the resource names
    change_event named). None when Google refuses change_status."""
    rows = None
    for fields in (_STATUS_FIELDS + _STATUS_KEYS, _STATUS_FIELDS):
        try:
            rows = search(account_id, GAQL_STATUS % (", ".join(fields), since, until)) or []
            break
        except Exception as e:                                                      # noqa: BLE001 (read again with fewer fields)
            if getattr(e, "kind", "") == "quota":
                raise
    if rows is None:
        return None
    ads = {_ad_id(x) for x in explained} - {""}
    out = []
    for r in rows:
        st = r.get("changeStatus") or {}
        rtype = str(st.get("resourceType") or "UNKNOWN")
        key = STATUS_TYPES.get(rtype, ("", "", ""))[2]
        res = str(st.get(key) or "") if key else ""
        at = str(st.get("lastChangeDateTime") or "")[:26]
        if not at or (res and (res in explained or (rtype == "AD_GROUP_AD" and _ad_id(res) in ads))):
            continue
        rid = res or str(st.get("resourceName") or "")
        out.append({"id": "status:%s@%s" % (rid, at), "at": at, "user": "", "client": "STATUS", "type": rtype,
                    "op": _STATUS_OP.get(str(st.get("resourceStatus") or ""), "UPDATE"), "fields": [], "campaign": str(st.get("campaign") or ""),
                    "adGroup": "", "old": {}, "new": {}})
    return out


def read_between(account_id, search, since, until, with_status=False):
    """[change] of one account between two times (the account's time zone, 'YYYY-MM-DD HH:MM:SS'), with the campaigns named: what
    change_event says, and with `with_status` also what change_status lists that change_event does not explain. change_status counts
    Google's own automatic updates too (policy reviews, asset ratings...), a hundred or more a day in a quiet account, so it is shown on the
    page as activity Google does not name, never flagged or sent."""
    rows = search(account_id, GAQL % (since, until)) or []
    explained = {str(_get(r, "changeEvent", "changeResourceName", default="")) for r in rows} - {""}
    extra = (status_changes(account_id, search, since, until, explained) or []) if with_status else []
    names = campaign_names(account_id, search, [str(_get(r, "changeEvent", "campaign", default="")) for r in rows] + [c["campaign"] for c in extra])
    out = read_changes(rows, names)
    for c in extra:
        c["campaign"] = names.get(c["campaign"], "")
    return out + extra


# ── Meta's activity log (the ad account's "activities": who changed what, by name) ───────────────────────────────────────────
META_FIELDS = "event_time,event_type,translated_event_type,actor_id,actor_name,object_id,object_name,object_type,extra_data"
META_LIMIT = 500


def _meta_at(v):
    """Meta's time ("2026-11-17T08:27:10+0000") as a UTC "YYYY-MM-DD HH:MM:SS"."""
    try:
        t = dt.datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(v)))
    except ValueError:
        return ""
    return (t.astimezone(dt.timezone.utc) if t.tzinfo else t).strftime("%Y-%m-%d %H:%M:%S")


def _meta_phrase(row):
    """What one Meta activity says: 'Ad set budget updated "Retargeting" (50.00 to 35.00)'."""
    import json
    kind = re.sub(r"\s+", " ", str(row.get("translated_event_type") or str(row.get("event_type") or "changed").replace("_", " "))).strip()
    name = str(row.get("object_name") or "").strip()
    extra = row.get("extra_data")
    try:
        extra = json.loads(extra) if isinstance(extra, str) else (extra or {})
    except ValueError:
        extra = {}
    old, new = (extra.get("old_value"), extra.get("new_value")) if isinstance(extra, dict) else (None, None)
    if "budget" in str(row.get("event_type") or "") and old is not None and new is not None:
        try:
            old, new = "%.2f" % (float(old) / 100), "%.2f" % (float(new) / 100)      # Meta writes a budget in the currency's smallest unit
        except (TypeError, ValueError):
            pass
    both = old not in (None, "") and new not in (None, "") and len(str(old)) < 60 and len(str(new)) < 60
    shown = (" (%s to %s)" % (old, new)) if both else ""
    return (kind[:1].upper() + kind[1:]) + (' "%s"' % name[:80] if name else "") + shown


SYSTEM_ACTORS = ("meta", "facebook", "instagram")            # Meta's own name on what it does itself: delivery, billing, audience syncs


def read_meta_changes(rows):
    """[change] from Meta's activity rows, shaped like Google's (user is the person's name) with the sentence in `phrase`. An activity with no
    person behind it (Meta's own "Ad delivered", "Account billed", an audience that refreshed itself) is not a change anyone made and is left out."""
    out = []
    for r in rows or []:
        at = _meta_at(r.get("event_time"))
        if not at:
            continue
        name = str(r.get("actor_name") or "").strip()
        if not name or name.lower() in SYSTEM_ACTORS:
            continue
        out.append({"id": "meta:%s:%s:%s:%s" % (r.get("object_id") or "", r.get("event_type") or "", r.get("event_time") or "", r.get("actor_id") or ""), "at": at,
                    "user": name, "client": "META" if name else "", "type": str(r.get("object_type") or ""), "op": "UPDATE", "fields": [], "campaign": "",
                    "adGroup": "", "old": {}, "new": {}, "phrase": _meta_phrase(r), "meta": True})
    return sorted(out, key=lambda c: c["at"], reverse=True)


def read_meta_account(account_id, pages, now):
    """[change] of one Meta ad account for the last READ_DAYS days. `pages(path, params)` returns every row of a Graph list."""
    since = int((now - dt.timedelta(days=READ_DAYS)).timestamp())
    until = int((now + dt.timedelta(days=1)).timestamp())
    return read_meta_changes(pages("%s/activities" % account_id, {"fields": META_FIELDS, "since": since, "until": until, "limit": META_LIMIT}))


def canvas_key(name, canvas_of):
    """The saved canvas account a name belongs to: the same name, or a Meta account written "<name> Facebook" and the like, else ''."""
    n = re.sub(r"[^a-z0-9]+", "", str(name or "").lower())
    for k in canvas_of:
        kn = re.sub(r"[^a-z0-9]+", "", k.lower())
        if kn and (n == kn or n.startswith(kn)):
            return k
    return ""


def read_account(account_id, search, now):
    """[change] of one account for the last READ_DAYS days."""
    since = (now - dt.timedelta(days=READ_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    until = (now + dt.timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    return read_between(account_id, search, since, until)


def run(store, *, accounts, deliver, search_fn, link, trigger, now=None, currency_of=None, money=None, workers=WORKERS, meta_pages=None):
    """One run over the Google accounts in `accounts` ([{id, name, platform}]), and the Meta ones too when `meta_pages` (a Graph list reader) is given.
    Returns the run record (kept under RUNS_KEY)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    conf = settings(store)
    seen_all = store.state_get(SEEN_KEY) or {}
    access_all = store.state_get(ACCESS_KEY) or {}
    baseline = not seen_all
    google = [a for a in accounts if (a.get("platform") or "google") == "google" or (meta_pages and a.get("platform") == "meta")]
    currency_of = currency_of or (lambda aid: "USD")

    def one(a):
        try:
            if a.get("platform") == "meta":
                return a, read_meta_account(a["id"], meta_pages, now), None, None
            return a, read_account(a["id"], search_fn, now), read_access(a["id"], search_fn), None
        except Exception as e:                                                      # noqa: BLE001 (one account failing never stops the rest)
            return a, None, None, ("%s" % e)[:240] or type(e).__name__
    unread, found, keep, access_keep = [], [], {}, {}
    at = now.strftime("%Y-%m-%d %H:%M:%S")
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        done = list(pool.map(one, google))
    for a, changes, access, err in done:
        if changes is None:
            unread.append({"accountId": a["id"], "name": a["name"], "error": err})
            continue
        fresh, keep[a["id"]] = new_since(changes, None if baseline else seen_all.get(a["id"]))
        if access is not None:                                                      # Meta has no access snapshot
            before = access_all.get(a["id"])
            if before is not None and not baseline:                                 # an account's first snapshot is its baseline
                fresh = fresh + access_changes(before, access, at)
            access_keep[a["id"]] = _merge_access(before, access)
        bad = flagged(fresh, conf["allow"], conf["watch"].get(a["name"]))
        if bad:
            found.append({"account": a, "lines": lines_for(a, bad, currency_of(a["id"]), money)})
    found.sort(key=lambda f: f["account"]["name"].lower())
    canvas_of = conf["canvas"]
    chat_found = [f for f in found if not canvas_key(f["account"]["name"], canvas_of)]       # a canvas account goes only to its own canvas, never here too
    canvas_found = [f for f in found if canvas_key(f["account"]["name"], canvas_of)]
    record = {"at": now.isoformat(), "trigger": trigger, "accounts": len(google), "read": len(google) - len(unread), "unread": unread[:30], "baseline": baseline,
              "flagged": sum(x["count"] for f in found for x in f["lines"]), "accountsFlagged": len(found), "sent": 0, "error": ""}
    remember = True
    if baseline:
        record["flagged"] = record["accountsFlagged"] = 0                          # the baseline: everything found is marked seen, nothing is sent
    elif found and not conf["allow"]:
        record["error"] = "No allowed addresses are saved yet, so nothing was sent (every change would be flagged). Save the account managers' addresses first."
        remember = False                                                            # kept unseen, so they are judged once the list is saved
    else:
        if chat_found:
            for text, blocks in messages(chat_found, link, now):
                try:
                    deliver.send_slack(conf["channel"], text, blocks)
                    record["sent"] += 1
                except Exception as e:                                              # noqa: BLE001 (nothing is remembered, so the next run sends it again)
                    remember = False
                    record["error"] = ("Slack: %s" % e)[:300]
                    break
        if remember:
            for f in canvas_found:
                name = canvas_key(f["account"]["name"], canvas_of)
                try:
                    canvas_write(store, deliver, name, canvas_of[name], canvas_rows(f, now), now)
                    record["sent"] += 1
                except Exception as e:                                              # noqa: BLE001 (nothing is remembered, so the next run sends it again)
                    remember = False
                    record["error"] = ("Slack canvas (%s): %s" % (name, e))[:300]
                    break
    if remember:
        merged = dict(seen_all)
        merged.update(keep)
        store.state_set(SEEN_KEY, merged)
        snaps = dict(access_all)
        snaps.update(access_keep)
        store.state_set(ACCESS_KEY, snaps)
        if found and not baseline:
            recent = [dict(x, at=now.isoformat()) for f in found for x in f["lines"]] + list(store.state_get(RECENT_KEY) or [])
            store.state_set(RECENT_KEY, recent[:RECENT_KEPT])
    runs = [record] + list(store.state_get(RUNS_KEY) or [])
    store.state_set(RUNS_KEY, runs[:RUNS_KEPT])
    return record


def due(store, now, every_min):
    """Whether the last run (any trigger) started at least `every_min` minutes ago, or there has been none. `now` is a UTC datetime."""
    runs = store.state_get(RUNS_KEY) or []
    last = _time(runs[0].get("at")) if runs else None
    return last is None or (now.replace(tzinfo=None) - last).total_seconds() >= every_min * 60


HISTORY_DAYS = 29                    # Google keeps 30 days of change history


def clean_day(day, today):
    """The date asked for (a date), or BadRequest: one of the last HISTORY_DAYS days, today included."""
    try:
        d = dt.date.fromisoformat(str(day or "").strip())
    except ValueError:
        raise BadRequest("Pick a date (YYYY-MM-DD).")
    if d > today or d < today - dt.timedelta(days=HISTORY_DAYS):
        raise BadRequest("Pick a date in the last %d days: Google keeps 30 days of change history." % (HISTORY_DAYS + 1))
    return d


def day_report(store, *, accounts, search_fn, day, account=None, everyone=False, currency_of=None, money=None, workers=WORKERS):
    """What a run would flag for one day ({date, accounts: [{id, name, total, allowed, lines}], unread, read}), read for the page only: nothing is sent,
    nothing is remembered. `account` keeps one account id; `everyone` lists the allowed people's changes too (each line says whether it is allowed)."""
    conf = settings(store)
    allow, watch_of = conf["allow"], conf["watch"]
    currency_of = currency_of or (lambda aid: "USD")
    google = [a for a in accounts if (a.get("platform") or "google") == "google" and (not account or a["id"] == account)]
    if account and not google:
        raise BadRequest("That is not one of the Google Ads accounts the platform reads.")
    since, until = "%s 00:00:00" % day.isoformat(), "%s 23:59:59" % day.isoformat()

    def one(a):
        try:
            return a, read_between(a["id"], search_fn, since, until, with_status=True), None
        except Exception as e:                                                      # noqa: BLE001
            return a, None, ("%s" % e)[:240] or type(e).__name__
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        done = list(pool.map(one, google))
    out, unread = [], []
    for a, changes, err in done:
        if changes is None:
            unread.append({"accountId": a["id"], "name": a["name"], "error": err})
            continue
        unnamed = [c for c in changes if c["client"] == "STATUS"]
        changes = [c for c in changes if c["client"] != "STATUS"]
        other = None
        if unnamed:
            x = lines_for(a, unnamed, currency_of(a["id"]), money)[0]
            other = {"count": len(unnamed), "line": x["line"], "first": x["first"], "last": x["last"]}
        watch = watch_of.get(a["name"])
        bad = flagged(changes, allow, watch)
        shown = changes if everyone else bad
        lines = lines_for(a, shown, currency_of(a["id"]), money)
        for x in lines:
            x["allowed"] = allowed(x["who"], allow) and x["who"] not in (watch or ())
        if lines or account or other:
            out.append({"id": a["id"], "name": a["name"], "total": len(changes), "allowed": len(changes) - len(bad), "flagged": len(bad), "lines": lines,
                        "unnamed": other})
    out.sort(key=lambda r: (-r["flagged"], r["name"].lower()))
    return {"date": day.isoformat(), "accounts": out, "unread": unread, "read": len(google) - len(unread), "of": len(google), "noAllowList": not allow,
            "flagged": sum(r["flagged"] for r in out)}


def state_for(store):
    """What the page shows: the settings, the last runs and the changes flagged lately."""
    return {"settings": settings(store), "runs": (store.state_get(RUNS_KEY) or [])[:10], "recent": (store.state_get(RECENT_KEY) or [])[:RECENT_KEPT],
            "baseline": bool(store.state_get(SEEN_KEY)), "running": bool((store.state_get(LOCK_KEY) or {}).get("locked")), "channel": DEFAULT_CHANNEL}


def raw_check(account_id, search, day):
    """An admin's look at what Google answers for one account and day, read a few ways, counts only (no change is sent or remembered):
    the run's query, the same without ORDER BY, a window a day wider each side, and change_status (what changed, without who)."""
    d0, d1 = "%s 00:00:00" % day.isoformat(), "%s 23:59:59" % day.isoformat()
    w0 = "%s 00:00:00" % (day - dt.timedelta(days=1)).isoformat()
    w1 = "%s 23:59:59" % (day + dt.timedelta(days=1)).isoformat()
    plain = "SELECT " + _FIELDS + " FROM change_event WHERE change_event.change_date_time >= '%s' AND change_event.change_date_time <= '%s' LIMIT " + str(LIMIT)
    variants = [("run", GAQL % (d0, d1)), ("noOrder", plain % (d0, d1)), ("wide", GAQL % (w0, w1))]
    out = {"date": day.isoformat()}
    for name, q in variants:
        try:
            cs = read_changes(search(account_id, q) or [])
        except Exception as e:                                                      # noqa: BLE001
            out[name] = {"error": ("%s" % e)[:400]}
            continue
        groups = {}
        for c in cs:
            k = "%s | %s | %s | %s" % (c["at"][:10], c["user"] or "-", c["client"] or "-", c["type"] or "-")
            groups[k] = groups.get(k, 0) + 1
        out[name] = {"rows": len(cs), "first": min((c["at"] for c in cs), default=""), "last": max((c["at"] for c in cs), default=""),
                     "groups": dict(sorted(groups.items()))}
    try:
        rows = search(account_id, "SELECT change_status.resource_type, change_status.last_change_date_time, change_status.resource_status FROM change_status "
                                  "WHERE change_status.last_change_date_time >= '%s' AND change_status.last_change_date_time <= '%s' LIMIT 10000" % (d0, d1)) or []
        groups = {}
        for r in rows:
            k = "%s | %s" % (_get(r, "changeStatus", "resourceType", default="-"), _get(r, "changeStatus", "resourceStatus", default="-"))
            groups[k] = groups.get(k, 0) + 1
        out["changeStatus"] = {"rows": len(rows), "groups": dict(sorted(groups.items()))}
    except Exception as e:                                                          # noqa: BLE001
        out["changeStatus"] = {"error": ("%s" % e)[:400]}
    return out

"""Paid Marketing Agents: Auction Insights, who shows on the same searches and who outranks us.

Google's Auction Insights columns are not open to our Google Ads API access (Google answers 403 "the developer doesn't have access to metrics
auction_insight_*"), so the agent reads the report the way an account manager already gets it: the CSV or TSV downloaded from Google Ads
(Campaigns, Ad groups or Keywords, Auction insights tab, Download). One file, or two to compare a period with an earlier one. If Google opens the
metrics for the token, only `parse_export` needs a second source; `analyse` and the filters stay as they are.

The export holds, per competitor domain (and per campaign, ad group, device, day... when the report was segmented): impression share, overlap
rate, position above rate, top of page rate, absolute top of page rate and outranking share. Google writes "< 10%" for a small value and "--"
for nothing; "< 10%" is read as 5% and marked approximate. Everything here is arithmetic on those columns; nothing is invented.
"""
from __future__ import annotations

import csv
import io
import re

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 100000

METRICS = [("imprShare", "Impression share"), ("overlap", "Overlap rate"), ("positionAbove", "Position above rate"),
           ("topPage", "Top of page rate"), ("absTop", "Abs. top of page rate"), ("outranking", "Outranking share")]
_METRIC_KEYS = [k for k, _l in METRICS]
_MATCH = [("imprShare", re.compile(r"impr\.?\s*share|impression share")), ("overlap", re.compile(r"overlap")),
          ("positionAbove", re.compile(r"position above")), ("absTop", re.compile(r"abs\.?\s*top|absolute top")),
          ("topPage", re.compile(r"top of page|top impr")), ("outranking", re.compile(r"outranking"))]
_DOMAIN = re.compile(r"domain|competitor|display url")
_DIM_NAMES = {"campaign": "campaign", "ad group": "adGroup", "keyword": "keyword", "day": "period", "week": "period", "month": "period", "quarter": "period",
              "year": "period", "device": "device", "network": "network", "network (with search partners)": "network"}
GROUPS = [("domain", "Competitor"), ("campaign", "Campaign"), ("adGroup", "Ad group"), ("device", "Device"), ("network", "Network"), ("period", "Period")]
SORTS = [("overlap", "Overlap rate"), ("imprShare", "Impression share"), ("positionAbove", "Position above rate"), ("outranking", "Outranking share"),
         ("topPage", "Top of page rate"), ("absTop", "Abs. top of page rate"), ("domain", "Name"), ("change", "Change on the earlier file")]

# The full list of filters the page offers. `kind`: text (comma separated; a domain or name contains the text), pick (one of the values found in
# the file), percent (a number 0 to 100), bool, choice.
FILTERS = [
    {"key": "domains", "label": "Competitor domains", "kind": "text", "help": "Only these competitors, comma separated. A part of a name is enough (\"smile\")."},
    {"key": "exclude", "label": "Leave out domains", "kind": "text", "help": "Drop these (your own sites, partners, marketplaces), comma separated."},
    {"key": "you", "label": "Show our own row", "kind": "bool", "help": "Adds \"You\", the account's own share, to the table."},
    {"key": "campaign", "label": "Campaign", "kind": "text", "help": "Only campaigns whose name contains this, comma separated. Needs a file segmented by campaign."},
    {"key": "adGroup", "label": "Ad group", "kind": "text", "help": "Only ad groups whose name contains this. Needs a file segmented by ad group."},
    {"key": "keyword", "label": "Keyword", "kind": "text", "help": "Only keywords containing this. Needs a file from the Keywords tab."},
    {"key": "device", "label": "Device", "kind": "pick", "help": "Mobile, desktop or tablet. Needs a file segmented by device."},
    {"key": "network", "label": "Network", "kind": "pick", "help": "Google search or search partners. Needs a file segmented by network."},
    {"key": "periodFrom", "label": "Period from", "kind": "text", "help": "First day (YYYY-MM-DD) of a file segmented by day, week or month."},
    {"key": "periodTo", "label": "Period to", "kind": "text", "help": "Last day (YYYY-MM-DD) of a file segmented by day, week or month."},
    {"key": "minOverlap", "label": "Overlap at least", "kind": "percent", "help": "How often they showed when we did. 20 drops the minor players."},
    {"key": "maxOverlap", "label": "Overlap at most", "kind": "percent", "help": ""},
    {"key": "minImprShare", "label": "Their impression share at least", "kind": "percent", "help": "Share of the searches they were eligible for that they showed on."},
    {"key": "minPositionAbove", "label": "Above us at least", "kind": "percent", "help": "How often their ad ranked above ours when both showed. 50 finds the ones that outrank us."},
    {"key": "maxOutranking", "label": "We outrank them at most", "kind": "percent", "help": "Our outranking share against them, at most. 50 finds the ones we do not beat."},
    {"key": "minTopPage", "label": "Top of page rate at least", "kind": "percent", "help": ""},
    {"key": "minAbsTop", "label": "Abs. top of page rate at least", "kind": "percent", "help": ""},
    {"key": "outrankingUs", "label": "Only those outranking us", "kind": "bool", "help": "Above us 50% of the time or more, with 20% overlap or more."},
    {"key": "newOnly", "label": "Only new competitors", "kind": "bool", "help": "Not in the earlier file. Needs an earlier file."},
    {"key": "groupBy", "label": "Group by", "kind": "choice", "help": "One row per competitor, or per campaign, ad group, device, network or period and competitor."},
    {"key": "sort", "label": "Sort by", "kind": "choice", "help": ""},
    {"key": "direction", "label": "Order", "kind": "choice", "help": "Highest first or lowest first."},
    {"key": "limit", "label": "Show the top", "kind": "choice", "help": "10, 25, 50, 100 or all rows."},
]

OUTRANK_ABOVE, OUTRANK_OVERLAP = 0.5, 0.2
LIMITS = (10, 25, 50, 100, 0)


class BadFile(ValueError):
    pass


# ── Reading the export ──────────────────────────────────────────────────────

def _decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _value(cell):
    """(fraction or None, approximate) from "45.2%", "< 10%", "--", " --" or a plain 0.452."""
    s = str(cell or "").strip().replace(",", "")
    if not s or s in ("--", "—", "-", "n/a", "N/A"):
        return None, False
    approx = bool(re.match(r"^(<|&lt;)", s))
    s = re.sub(r"^(<|&lt;)\s*", "", s)
    pct = s.endswith("%")
    try:
        v = float(s.rstrip("%"))
    except ValueError:
        return None, False
    v = v / 100.0 if pct else v
    if approx:
        v = v / 2.0
    return max(0.0, min(1.0, v)), approx


def parse_export(raw, filename=""):
    """{rows, dims, periods, title, columns} from the bytes of a Google Ads Auction insights download."""
    if len(raw) > MAX_BYTES:
        raise BadFile("That file is over %d MB. Download one report at a time." % (MAX_BYTES // 1024 // 1024))
    text = _decode(raw)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise BadFile("The file is empty.")
    delim = "\t" if sum(ln.count("\t") for ln in lines[:8]) > sum(ln.count(",") for ln in lines[:8]) else ","
    table = list(csv.reader(lines, delimiter=delim))
    head_i = next((i for i, r in enumerate(table) if any(_DOMAIN.search(c.lower()) for c in r) and sum(1 for c in r if c.strip()) >= 3), None)
    if head_i is None:
        raise BadFile("This does not look like a Google Ads Auction insights download: no \"Display URL domain\" column was found.")
    header = [c.strip() for c in table[head_i]]
    col_metric, col_dim, domain_col = {}, {}, None
    for i, name in enumerate(header):
        low = name.lower()
        if domain_col is None and _DOMAIN.search(low) and low not in _DIM_NAMES:
            domain_col = i
            continue
        key = next((k for k, rx in _MATCH if rx.search(low)), None)
        if key and key not in col_metric.values():
            col_metric[i] = key
        elif low in _DIM_NAMES:
            col_dim[i] = (_DIM_NAMES[low], name)
    if domain_col is None or not col_metric:
        raise BadFile("The columns were not recognised. Expected a domain column and Auction insights columns such as Impr. share and Overlap rate.")
    rows, title = [], " ".join(" ".join(r).strip() for r in table[:head_i])[:160]
    for r in table[head_i + 1:]:
        if len(r) <= domain_col or not r[domain_col].strip():
            continue
        dom = r[domain_col].strip()
        if re.match(r"^(total|--)", dom.lower()):
            continue
        row = {"domain": "You" if dom.lower() in ("you", "your") else dom, "isYou": dom.lower() in ("you", "your"), "approx": False}
        for i, k in col_metric.items():
            v, ap = _value(r[i]) if i < len(r) else (None, False)
            row[k] = v
            row["approx"] = row["approx"] or ap
        for k in _METRIC_KEYS:
            row.setdefault(k, None)
        for i, (k, _n) in col_dim.items():
            row[k] = (r[i].strip() if i < len(r) else "") or ""
        rows.append(row)
        if len(rows) > MAX_ROWS:
            raise BadFile("That file has more than %d rows." % MAX_ROWS)
    if not rows:
        raise BadFile("The file has the right columns but no rows.")
    dims = sorted({k for k, _n in col_dim.values()})
    return {"rows": rows, "dims": dims, "title": title, "filename": filename, "metrics": [k for k in _METRIC_KEYS if k in col_metric.values()],
            "options": options_of(rows, dims)}


def options_of(rows, dims):
    """The values the pick filters can offer, from what the file holds."""
    out = {}
    for d in ("device", "network", "campaign", "adGroup", "period"):
        if d in dims:
            out[d] = sorted({r.get(d) for r in rows if r.get(d)})[:500]
    out["domains"] = sorted({r["domain"] for r in rows if not r["isYou"]})[:2000]
    return out


# ── Filters and the table ───────────────────────────────────────────────────

def _list(v):
    return [p.strip().lower() for p in re.split(r"[,\n;]", str(v or "")) if p.strip()]


def _frac(v):
    try:
        f = float(v) / 100.0
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, f))


def _contains(value, needles):
    v = str(value or "").lower()
    return any(n in v for n in needles)


def clean_filters(raw):
    """The filters as the analysis reads them, from what the page sent. Unknown keys are dropped; a bad number is ignored."""
    raw = raw or {}
    f = {}
    for k in ("domains", "exclude", "campaign", "adGroup", "keyword", "periodFrom", "periodTo"):
        if str(raw.get(k) or "").strip():
            f[k] = str(raw[k]).strip()
    for k in ("device", "network"):
        v = raw.get(k)
        vals = v if isinstance(v, list) else ([v] if v else [])
        vals = [str(x) for x in vals if str(x).strip()]
        if vals:
            f[k] = vals
    for k in ("minOverlap", "maxOverlap", "minImprShare", "minPositionAbove", "maxOutranking", "minTopPage", "minAbsTop"):
        v = _frac(raw.get(k)) if str(raw.get(k, "")).strip() != "" else None
        if v is not None:
            f[k] = v
    for k in ("you", "outrankingUs", "newOnly"):
        f[k] = str(raw.get(k)).lower() in ("1", "true", "yes", "on")
    g = str(raw.get("groupBy") or "domain")
    f["groupBy"] = g if g in dict(GROUPS) else "domain"
    s = str(raw.get("sort") or "overlap")
    f["sort"] = s if s in dict(SORTS) else "overlap"
    f["direction"] = "asc" if str(raw.get("direction")) == "asc" else "desc"
    try:
        n = int(raw.get("limit", 25))
    except (TypeError, ValueError):
        n = 25
    f["limit"] = n if n in LIMITS else 25
    return f


def _row_ok(r, f):
    if r["isYou"]:
        return True
    if f.get("domains") and not _contains(r["domain"], _list(f["domains"])):
        return False
    if f.get("exclude") and _contains(r["domain"], _list(f["exclude"])):
        return False
    for key, col in (("campaign", "campaign"), ("adGroup", "adGroup"), ("keyword", "keyword")):
        if f.get(key) and not _contains(r.get(col), _list(f[key])):
            return False
    return True


def _seg_ok(r, f):
    """The segment filters, which apply to our own row too, so \"You\" moves with the same cut."""
    for key in ("device", "network"):
        if f.get(key) and r.get(key) not in f[key]:
            return False
    for key, sign in (("periodFrom", 1), ("periodTo", -1)):
        if f.get(key) and r.get("period"):
            p = _period_start(r["period"])
            if p and (p < f[key] if sign == 1 else p > f[key]):
                return False
    for key in ("campaign", "adGroup", "keyword"):
        if r["isYou"] and f.get(key) and not _contains(r.get(key), _list(f[key])):
            return False
    return True


def _period_start(text):
    m = re.search(r"(\d{4}-\d{2}-\d{2})", str(text))
    return m.group(1) if m else ""


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return None if not vals else sum(vals) / len(vals)


def _aggregate(rows, group_by):
    """{(group, domain): metrics} as the mean of the rows in each, `n` rows behind it."""
    buckets = {}
    for r in rows:
        g = "" if group_by == "domain" else (r.get(group_by) or "(not segmented)")
        buckets.setdefault((g, r["domain"]), []).append(r)
    out = {}
    for key, rs in buckets.items():
        d = {k: _mean([r[k] for r in rs]) for k in _METRIC_KEYS}
        d.update(group=key[0], domain=key[1], isYou=rs[0]["isYou"], n=len(rs), approx=any(r["approx"] for r in rs))
        out[key] = d
    return out


def _flags(d):
    out = []
    if not d["isYou"]:
        if (d["positionAbove"] or 0) >= OUTRANK_ABOVE and (d["overlap"] or 0) >= OUTRANK_OVERLAP:
            out.append("outranks us")
        elif d["outranking"] is not None and d["outranking"] >= 0.7:
            out.append("we beat them")
    return out


def analyse(rows, filters=None, prior_rows=None):
    """The table, the headline numbers and the plain-language findings for a parsed file (and an earlier one to compare)."""
    f = clean_filters(filters)
    cut = [r for r in rows if _seg_ok(r, f) and _row_ok(r, f)]
    agg = _aggregate(cut, f["groupBy"])
    prior = _aggregate([r for r in (prior_rows or []) if _seg_ok(r, f) and _row_ok(r, f)], f["groupBy"]) if prior_rows else None
    table = []
    for key, d in agg.items():
        if d["isYou"]:
            continue
        keep = True
        for k, col, op in (("minOverlap", "overlap", ">="), ("maxOverlap", "overlap", "<="), ("minImprShare", "imprShare", ">="),
                           ("minPositionAbove", "positionAbove", ">="), ("maxOutranking", "outranking", "<="), ("minTopPage", "topPage", ">="),
                           ("minAbsTop", "absTop", ">=")):
            if k in f:
                v = d[col]
                if v is None or (v < f[k] if op == ">=" else v > f[k]):
                    keep = False
        d["flags"] = _flags(d)
        if f["outrankingUs"] and "outranks us" not in d["flags"]:
            keep = False
        if prior is not None:
            p = prior.get(key)
            d["isNew"] = p is None
            d["change"] = None if p is None or p["overlap"] is None or d["overlap"] is None else round(d["overlap"] - p["overlap"], 4)
            d["priorOverlap"] = None if p is None else p["overlap"]
            if f["newOnly"] and p is not None:
                keep = False
        if keep:
            table.append(d)
    sk = f["sort"]

    def sort_val(d):
        return d["domain"].lower() if sk == "domain" else d.get(sk)
    present = sorted((d for d in table if sort_val(d) is not None), key=sort_val, reverse=f["direction"] == "desc")
    table = present + [d for d in table if sort_val(d) is None]
    total_matching = len(table)
    if f["limit"]:
        table = table[:f["limit"]]
    you_row = _aggregate([r for r in cut if r["isYou"]], "domain").get(("", "You"))
    findings = _findings(table_all=[d for d in agg.values() if not d["isYou"]], you=you_row, prior=prior)
    return {"filters": f, "rows": table, "matching": total_matching, "you": you_row if f["you"] else None, "ours": you_row, "findings": findings,
            "hasPrior": prior is not None, "rowsRead": len(cut), "groupBy": f["groupBy"]}


def _pct(v):
    return "n/a" if v is None else "%d%%" % round(v * 100)


def _findings(table_all, you, prior):
    out = []
    comp = {}
    for d in table_all:                                           # across groups, a competitor once
        c = comp.setdefault(d["domain"], {"domain": d["domain"], "overlap": [], "positionAbove": [], "imprShare": []})
        for k in ("overlap", "positionAbove", "imprShare"):
            if d[k] is not None:
                c[k].append(d[k])
    ranked = []
    for c in comp.values():
        ranked.append({"domain": c["domain"], "overlap": _mean(c["overlap"]), "positionAbove": _mean(c["positionAbove"]), "imprShare": _mean(c["imprShare"])})
    outranking = sorted((c for c in ranked if (c["positionAbove"] or 0) >= OUTRANK_ABOVE and (c["overlap"] or 0) >= OUTRANK_OVERLAP),
                        key=lambda c: -(c["overlap"] or 0))
    if outranking:
        out.append({"level": "high", "text": "%d competitor%s outrank%s us on the searches we share: %s." % (
            len(outranking), "" if len(outranking) == 1 else "s", "s" if len(outranking) == 1 else "",
            ", ".join("%s (above us %s, overlap %s)" % (c["domain"], _pct(c["positionAbove"]), _pct(c["overlap"])) for c in outranking[:5]))})
    top = sorted((c for c in ranked if c["overlap"] is not None), key=lambda c: -c["overlap"])[:3]
    if top:
        out.append({"level": "info", "text": "Most often alongside us: %s." % ", ".join("%s (%s)" % (c["domain"], _pct(c["overlap"])) for c in top)})
    if you and you["imprShare"] is not None:
        out.append({"level": "info", "text": "Our impression share on this cut is %s." % _pct(you["imprShare"])})
    if prior is not None:
        new = [d for d in table_all if d.get("isNew")]
        names = sorted({d["domain"] for d in new})
        if names:
            out.append({"level": "medium", "text": "%d competitor%s not in the earlier file: %s." % (len(names), "" if len(names) == 1 else "s", ", ".join(names[:8]))})
        grew = sorted((d for d in table_all if (d.get("change") or 0) >= 0.05), key=lambda d: -d["change"])[:3]
        if grew:
            out.append({"level": "medium", "text": "Overlap grew most for %s." % ", ".join("%s (+%d points)" % (d["domain"], round(d["change"] * 100)) for d in grew)})
    return out


def filter_spec():
    """What the page needs to draw the filter bar."""
    return {"filters": FILTERS, "groups": [{"key": k, "label": l} for k, l in GROUPS], "sorts": [{"key": k, "label": l} for k, l in SORTS],
            "metrics": [{"key": k, "label": l} for k, l in METRICS], "limits": list(LIMITS)}

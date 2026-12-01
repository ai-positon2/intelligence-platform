"""Liine Call Log: the page script, run.

The script is executed in Node against a stand-in page (every element it looks up, a fetch that answers like the server) so a
script that does not parse, or that draws the wrong columns, fails here rather than on the live page (a missing quote once left
the page stuck on "Loading..."). Pinned: the table draws the brand's own columns found by header (PSCHR's spacer column and
Marietta's layout without it), Key columns shows the chosen ones, the transcript is a button and the summary is the agent's, a
waiting call says so, the Type cell names the sheet's Type when the agent differs, the drawer shows the summary and the
transcript, the forms tab shows its Vlookup, markup in a cell is text, and a brand without a sheet says how to connect it.
All data here is invented.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tracker import liine_calls as lc  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

HARNESS = r"""
const fs = require('fs');
const SRC = fs.readFileSync(process.argv[1], 'utf8');
const DATA = JSON.parse(process.argv[2]);
const els = {};
function el(id){
  if(!els[id]) els[id] = {id, innerHTML:'', textContent:'', value:'', hidden:false, disabled:false, options:[], _h:{},
    classList:{_s:new Set(), add(c){this._s.add(c)}, remove(c){this._s.delete(c)}, toggle(c,on){ on?this._s.add(c):this._s.delete(c) }, contains(c){return this._s.has(c)}},
    attrs:{}, setAttribute(k,v){this.attrs[k]=v}, getAttribute(k){return this.attrs[k]},
    addEventListener(t,f){(this._h[t]=this._h[t]||[]).push(f)}, dispatchEvent(e){(this._h[e.type]||[]).forEach(f=>f.call(this,e))},
    focus(){}, scrollIntoView(){}, closest(){return null}};
  if(id==='#brandSel'){ Object.defineProperty(els[id],'innerHTML',{set(v){ this._ih=v; this.options=(v.match(/<option/g)||[]); }, get(){return this._ih||''}}); }
  return els[id];
}
const segs = ['calls','forms'].map(t => { const b = el('seg-'+t); b.attrs['data-tab']=t; return b; });
const docHandlers = {};
global.document = {
  querySelector: s => el(s), querySelectorAll: s => s === '.lc-seg button' ? segs : [],
  addEventListener: (t,f) => { (docHandlers[t]=docHandlers[t]||[]).push(f); },
  body: {classList: {add(){}, remove(){}}}, documentElement: {}
};
global.window = global; global.location = {search: DATA.search || '', href: ''}; global.history = {replaceState(){}};
global.localStorage = {getItem(){return DATA.cols||null}, setItem(){}};
global.Event = function(t){ this.type = t; };
global.URLSearchParams = URLSearchParams;
const timers = []; global.setTimeout = (f) => { timers.push(f); return timers.length; }; global.clearTimeout = () => {};
const seen = [];
global.fetch = (url, opt) => { seen.push(url); const key = Object.keys(DATA.routes).find(k => url.indexOf(k) >= 0);
  const body = key ? DATA.routes[key] : {error: 'no route ' + url};
  return Promise.resolve({ok: !!key, status: key ? 200 : 404, json: () => Promise.resolve(body)}); };
eval(SRC);
(docHandlers['DOMContentLoaded'] || []).forEach(f => f());
const tick = () => new Promise(r => setImmediate(r));
(async () => {
  for (let i = 0; i < 20; i++) await tick();
  const out = {live: el('#liveText').textContent, notice: el('#notice').innerHTML, table: el('#tableWrap').innerHTML,
               dashHidden: el('#dash').hidden, brands: el('#brandSel').options.length, seen,
               kpis: el('#kpis').innerHTML, admin: el('#admin').innerHTML, adminHidden: el('#admin').hidden, how: el('#how').innerHTML};
  if (DATA.action === 'cols') { el('#fCols').value = 'key'; el('#fCols').dispatchEvent(new Event('change')); for (let i=0;i<5;i++) await tick(); out.keyTable = el('#tableWrap').innerHTML; }
  if (DATA.action === 'open') {
    const btn = {closest: s => s === '.lc-open' ? {getAttribute: () => DATA.openKey} : null};
    el('#tableWrap').dispatchEvent({type: 'click', target: btn}); for (let i=0;i<10;i++) await tick();
    out.drawer = {hidden: el('#drawer').hidden, title: el('#drawerTitle').textContent, body: el('#drawerBody').innerHTML};
  }
  if (DATA.action === 'refresh') { el('#syncBtn').dispatchEvent({type: 'click'}); for (let i=0;i<5;i++) await tick(); out.during = el('#liveText').textContent;
    timers.splice(0).forEach(f => f()); for (let i=0;i<10;i++) await tick(); out.after = el('#notice').innerHTML; out.seen = seen; }
  if (DATA.action === 'forms') { segs[1].dispatchEvent({type: 'click'}); for (let i=0;i<10;i++) await tick(); out.formsTable = el('#tableWrap').innerHTML; out.seen = seen; }
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({error: String(e && e.stack || e)})); });
"""


def liine(**kw):
    cells = [""] * 43
    names = {c.lower(): i for i, c in enumerate(lc.LIINE_COLS)}
    for k, v in kw.items():
        cells[names[k.lower()]] = v
    return cells


def status(headers, brand="pschr", not_connected=False):
    out = {"brands": [{"key": b["key"], "name": b["name"], "short": b["short"], "connected": bool(b["sheet"]), "googleAds": []} for b in lc.BRANDS],
           "isAdmin": False, "models": [], "headers": headers, "brand": brand}
    if not_connected:
        out["notConnected"] = True
        return out
    out.update({"sync": {"status": "done", "readAt": "2026-11-30T10:00:00+00:00", "counts": {}, "lookups": {"calls": [["Booked", "Opportunity"]]}},
                "counts": {"calls": {"rows": 2, "withTranscript": 1, "summarised": 1, "waiting": 0, "failed": 0, "newest": "2026-11-28"},
                           "forms": {"rows": 1}}, "agreement": {"n": 1, "same": 0},
                "facets": {"calls": {"months": [{"value": "Nov-26", "n": 2}], "types": [], "categories": [], "itypes": []}, "forms": {}},
                "agentModel": "claude-haiku-5-5", "promptFromSheet": True})
    return out


def run(data):
    r = subprocess.run(["node", "-e", HARNESS, os.path.join(ROOT, "static/js/liine_calls.js"), json.dumps(data)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "error" not in out, out.get("error")
    return out


def rows_for(lay, summary="She booked a facelift consult.", typ="Opportunity", team="General"):
    a, _ = lc.derive(lay, liine(Call_Id="c1", Name="<b>Pat</b>", Date="11/27/2026", Outcome="Not Booked"), [], "T", [("Opportunity", "Opportunity")],
                     ai={"summary": summary, "type": typ})
    a[lay.pos("transcript")] = ""
    b, _ = lc.derive(lay, liine(Call_Id="c2", Name="Lee", Date="11/26/2026"), [], "T", [])
    b[lay.pos("transcript")] = ""
    return {"total": 2, "page": 1, "size": 50, "tab": "calls",
            "rows": [{"key": "c1", "cells": a, "transcriptChars": 1200, "waiting": False, "error": None, "teamType": team, "aiModel": "claude-haiku-5-5"},
                     {"key": "c2", "cells": b, "transcriptChars": 900, "waiting": True, "error": None, "teamType": "", "aiModel": None}]}


def test_the_page_draws_pschrs_columns_with_the_agents_summary_and_type():
    lay = lc.Layout("calls")
    out = run({"search": "?brand=pschr", "routes": {"/calls/status": status({"calls": lay.header, "forms": lc.header("forms")}),
                                                    "/calls/rows": rows_for(lay)}})
    t = out["table"]
    assert out["live"].startswith("Sheet read") and not out["dashHidden"] and out["brands"] == len(lc.BRANDS)
    heads = t.split("</thead>")[0]
    assert heads.count("<th>") == lay.width - 2                        # every column but the lookup table, the spacer included
    assert ">AX<" in heads and ">AY<" in heads and "Lead Status look" not in heads
    assert "She booked a facelift consult." in t and "Read (1,200 chars)" in t and "Waiting for the agent" in t
    assert "sheet: General" in t and "&lt;b&gt;Pat&lt;/b&gt;" in t and "<b>Pat</b>" not in t


def test_marietta_without_the_spacer_column_and_the_key_columns_view():
    lay = lc.Layout("calls", ["Date_1", "WeekDay", "Month", "Type", "Category", "Transcript", "Summary", "Lead Status look", "Type of the Call"])
    out = run({"search": "?brand=marietta", "action": "cols", "routes": {"/calls/status": status({"calls": lay.header, "forms": lc.header("forms")}, "marietta"),
                                                                         "/calls/rows": rows_for(lay)}})
    heads = out["table"].split("</thead>")[0]
    assert heads.count("<th>") == 50 and ">AX<" in heads and ">AY<" not in heads and "She booked a facelift consult." in out["table"]
    key = out["keyTable"].split("</thead>")[0]
    assert key.count("<th>") == 13 + 7 and ">Summary<" in key and ">Initial_Landing_Url<" not in key


def test_the_drawer_shows_the_summary_and_the_transcript():
    lay = lc.Layout("calls")
    full, _ = lc.derive(lay, liine(Call_Id="c1", Name="Pat", Date="11/27/2026", Time="10:00:00"), [], "Agent: hello <script>", [],
                        ai={"summary": "A summary.", "type": "Booked"})
    out = run({"search": "?brand=pschr", "action": "open", "openKey": "c1",
               "routes": {"/calls/status": status({"calls": lay.header, "forms": lc.header("forms")}), "/calls/rows": rows_for(lay),
                          "/calls/row": {"key": "c1", "cells": full, "aiModel": "claude-haiku-5-5", "aiAt": None, "error": None,
                                         "teamType": "General", "waiting": False}}})
    d = out["drawer"]
    assert d["hidden"] is False and d["title"].startswith("Pat") and "A summary." in d["body"] and "Agent: hello &lt;script&gt;" in d["body"]
    assert "The sheet has this call as <b>General</b>" in d["body"]


def test_the_forms_tab_and_a_brand_without_a_sheet():
    lay = lc.Layout("calls")
    flay = lc.Layout("forms")
    frow, _ = lc.derive(flay, liine(Call_Id="f1", Email="a@example.com"), [], "", [], frozenset({"a@example.com"}))
    out = run({"search": "?brand=pschr", "action": "forms",
               "routes": {"/calls/status": status({"calls": lay.header, "forms": flay.header}),
                          "tab=forms": {"total": 1, "page": 1, "size": 50, "tab": "forms", "rows": [{"key": "f1", "cells": frow, "transcriptChars": 0, "waiting": False}]},
                          "/calls/rows": rows_for(lay)}})
    assert ">Vlookup<" in out["formsTable"] and "a@example.com" in out["formsTable"] and any("tab=forms" in u for u in out["seen"])
    none = run({"search": "?brand=millard", "routes": {"/calls/status": status({"calls": lay.header, "forms": flay.header}, "millard", True)}})
    assert none["dashHidden"] is True and "signal-tracker@" in none["notice"] and "Millard" in none["notice"]


def test_an_unknown_brand_in_the_address_falls_back_to_a_connected_one_without_looping():
    lay = lc.Layout("calls")
    st = status({"calls": lay.header, "forms": lc.header("forms")})
    bare = {k: v for k, v in st.items() if k in ("brands", "isAdmin", "models", "headers")}        # what the server says for an unknown brand
    out = run({"search": "?brand=nope", "routes": {"brand=nope": bare, "/calls/status": st, "/calls/rows": rows_for(lay)}})
    statuses = [u for u in out["seen"] if "/calls/status" in u]
    assert len(statuses) <= 3 and any("brand=pschr" in u for u in statuses) and "She booked" in out["table"]


def test_a_waiting_call_shows_the_sheets_summary_and_says_it_is_waiting():
    lay = lc.Layout("calls")
    data = rows_for(lay)
    data["rows"][1]["cells"][lay.pos("summary")] = "Summary from the sheet."
    out = run({"search": "?brand=pschr", "routes": {"/calls/status": status({"calls": lay.header, "forms": lc.header("forms")}), "/calls/rows": data}})
    assert "Summary from the sheet." in out["table"] and "The sheet's summary." in out["table"] and "Waiting for the agent" in out["table"]


def test_the_page_says_what_was_written_into_the_sheet_and_why_it_could_not_be():
    lay = lc.Layout("calls")
    st = status({"calls": lay.header, "forms": lc.header("forms")})
    st["counts"]["calls"].update(inSheet=12, sheetAt="2026-12-01T09:00:00+00:00")
    st.update(isAdmin=True, models=["claude-haiku-5-5"],
              sheetWrite={"on": True, "from": "2026-11-23", "serviceAccount": "signal-tracker@x.iam.gserviceaccount.com",
                          "last": {"error": "The agent cannot write into this sheet yet. Share it as Editor with signal-tracker@x."}})
    out = run({"search": "?brand=pschr", "routes": {"/calls/status": st, "/calls/rows": rows_for(lay)}})
    assert "Written to the sheet" in out["kpis"] and ">12<" in out["kpis"] and "Calls from 2026-11-23" in out["kpis"]
    assert "could not write into the sheet" in out["notice"] and "Editor" in out["notice"]
    assert out["adminHidden"] is False and 'id="swFrom" value="2026-11-23"' in out["admin"] and "signal-tracker@x" in out["admin"]
    assert "never written over" in out["how"] and "Nothing is ever written to the sheet" not in out["how"]
    st["sheetWrite"] = {"on": True, "from": "2026-11-23", "last": {"calls": 5, "written": 4, "formulas": 2, "typed": 1}}
    out = run({"search": "?brand=pschr", "routes": {"/calls/status": st, "/calls/rows": rows_for(lay)}})
    assert "could not write" not in out["notice"] and "4 calls written, 2 formulas filled, 1 left to the team" in out["admin"]
    st["sheetWrite"] = {"on": False, "from": "2026-11-23", "last": {"error": "old"}}
    out = run({"search": "?brand=pschr", "routes": {"/calls/status": st, "/calls/rows": rows_for(lay)}})
    assert "switched off" in out["kpis"] and "could not write" not in out["notice"]


def test_refresh_runs_every_step_and_says_what_it_did():
    lay = lc.Layout("calls")
    st = status({"calls": lay.header, "forms": lc.header("forms")})
    st["sync"]["counts"] = {"agent": {"toRead": 3, "read": 3, "failed": 0}, "sheet": {"calls": 9, "written": 3, "formulas": 2, "typed": 6}}
    out = run({"search": "?brand=pschr", "action": "refresh",
               "routes": {"/calls/sync": {"started": True}, "/calls/status": st, "/calls/rows": rows_for(lay)}})
    assert any("/calls/sync" in u for u in out["seen"]) and out["during"].startswith("Step 1 of 3")
    assert "Refreshed." in out["after"] and "Refreshed.</b> 3 new transcripts read" in out["after"] and "3 calls written into the sheet, 2 formulas filled" in out["after"]
    st["sync"]["counts"] = {"agent": {"toRead": 0, "read": 0, "failed": 0}, "sheet": {"error": "Share it as Editor with signal-tracker@x."}}
    out = run({"search": "?brand=pschr", "action": "refresh",
               "routes": {"/calls/sync": {"started": True}, "/calls/status": st, "/calls/rows": rows_for(lay)}})
    assert "Refreshed.</b> No new transcripts to read" in out["after"] and "could not write into the sheet" in out["after"] and "Editor" in out["after"]

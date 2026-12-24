/* Target against current on every Paid Marketing agent (loaded by templates/_paid_base.html, goals from tracker/paid_goals.py).
 *
 * The account a page has open is read from its address (?account= or #a=), and for a page that keeps none there, from the account= of its own requests. A strip under the page's title
 * shows that account's CPL, leads, spend and ROAS this month against the goal, and every label that reads CPL, CPA or cost per conversion gets a small "target $45" beside it.
 * The label's extra text is drawn by CSS from data-goal, so nothing a page reads back from its own table (sorting, copying, exports) changes.
 */
(function (root) {
  "use strict";
  var LABEL = { cpl: "CPL", leads: "Leads", spend: "Spend", roas: "ROAS" };
  var ACCOUNT = /^(?:\d{10}|mcc-\d+(?:-[A-Z]{3})?|act_\d{4,20})(?:\+act_\d{4,20})?$/;
  var IS_CPL = /^(?:avg\.?\s+|blended\s+|average\s+)?(?:cpl|cpa|cpl\s*\/\s*cpa|cpa\s*\/\s*cpl|cost\s*(?:per|\/)\s*(?:conv\.?|conversion|lead|acquisition))$/i;

  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function fmt(m, v) {
    if (v == null) return "–";
    if (m === "roas") return v.toFixed(2) + "x";
    if (m === "leads") return Math.round(v).toLocaleString("en-US");
    return "$" + (v >= 100 || v === Math.round(v) ? Math.round(v).toLocaleString("en-US") : v.toFixed(2));
  }
  function valid(v) { return ACCOUNT.test(v || "") ? v : ""; }
  /* The account in an address: ?account=... or #...a=... */
  function accountIn(search, hash) {
    var get = function (text, key) {
      var m = new RegExp("(?:^|[?#&])" + key + "=([^&#]*)").exec(text || "");
      try { return m ? decodeURIComponent(m[1]) : ""; } catch (e) { return ""; }
    };
    return valid(get(search, "account")) || valid(get(hash, "a"));
  }
  function isCplLabel(text) { var t = String(text || "").trim(); return t.length < 24 && IS_CPL.test(t); }
  /* The strip's inside: one part per metric with a goal. */
  function strip(d) {
    var keys = Object.keys(LABEL).filter(function (m) { return d.metrics[m]; });
    if (!keys.length) return '<span class="pmg-none">No goal is set for this account for ' + esc(d.monthLabel) + '.</span><a href="' + esc(d.docUrl) + '" target="_blank" rel="noopener">Add it to the goals doc</a>';
    return '<span class="pmg-h">' + esc(d.monthLabel) + "</span>" + keys.map(function (m) {
      var c = d.metrics[m], pace = m === "leads" || m === "spend";
      return '<span class="pmg-m ' + c.status + '" title="' + esc((d.last ? "This month up to " + d.last : "The month has no finished day yet") + (c.source === "pacing" ? ". Goal from the Pacing Desk" : ". Goal from the goals doc") +
        (c.basis === "carried" ? ", carried over from " + c.monthLabel : "") + (pace && d.last ? ". Should be at " + fmt(m, c.expected) + " by now" : "")) + '"><i></i><b>' + LABEL[m] + "</b> " + fmt(m, c.actual) +
        ' <em>' + (pace ? "goal " : "target ") + fmt(m, c.goal) + "</em>" + (c.scope ? "<small>" + esc(c.scope) + "</small>" : "") + "</span>";
    }).join("") + '<a href="/p2/paid-marketing/goals">All goals</a>';
  }
  var api = { esc: esc, fmt: fmt, accountIn: accountIn, isCplLabel: isCplLabel, strip: strip };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  root.PMGoals = api;
  var doc = root.document, here = "", asked = "", goal = "", bar = null, timer = 0;
  if (location.pathname === "/p2/paid-marketing/goals") return;

  function mark() {
    timer = 0;
    var main = doc.querySelector(".main");
    if (!main) return;
    if (!goal) { main.querySelectorAll("[data-goal]").forEach(function (el) { el.removeAttribute("data-goal"); }); return; }
    var w = doc.createTreeWalker(main, NodeFilter.SHOW_TEXT), n, el;
    while ((n = w.nextNode())) {
      if (n.nodeValue.length > 40 || !isCplLabel(n.nodeValue)) continue;
      el = n.parentElement;
      if (!el || el.closest("[data-nogoal],.pmg,svg,select,textarea,script,style")) continue;
      var btn = el.closest("button,label,a");
      if (btn) { el = btn.closest("th"); if (!el) continue; }                    // a sort button inside a heading: the heading carries it; any other control is left alone
      if (el.getAttribute("data-goal") !== goal) el.setAttribute("data-goal", goal);
    }
  }
  function later() { if (!timer) timer = root.setTimeout(mark, 250); }

  function show(d) {
    if (!bar) {
      bar = doc.createElement("div"); bar.className = "pmg"; bar.setAttribute("role", "status"); bar.setAttribute("aria-label", "This month against the goal");
      var hero = doc.querySelector(".main .pm-hero"), main = doc.querySelector(".main");
      if (hero && hero.parentNode) hero.parentNode.insertBefore(bar, hero.nextSibling); else if (main) main.insertBefore(bar, main.firstChild);
    }
    bar.hidden = !d;
    if (d) bar.innerHTML = strip(d);
    var c = d && d.metrics.cpl;
    goal = c ? "target " + fmt("cpl", c.goal) : "";
    later();
  }
  function look(fallback) {
    var a = accountIn(location.search, location.hash);
    if (!a && fallback) a = valid(fallback);
    if (!a || a === here) return;
    here = asked = a;
    api.raw("/p2/paid-marketing/api/goals/account?account=" + encodeURIComponent(a), { credentials: "same-origin" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (asked === a) show(d && d.known ? d : null);
    }).catch(function () { if (asked === a) show(null); });
  }
  api.raw = root.fetch.bind(root);
  root.fetch = function (input) {
    var url = String(input && input.url || input || "");
    if (url.indexOf("/p2/paid-marketing/api/") >= 0) {
      var a = accountIn(url.slice(url.indexOf("?") < 0 ? url.length : url.indexOf("?")), "");
      root.setTimeout(function () { look(a); }, 0);
    }
    return api.raw.apply(null, arguments);
  };
  ["pushState", "replaceState"].forEach(function (k) {
    var was = history[k];
    history[k] = function () { var out = was.apply(this, arguments); root.setTimeout(look, 0); return out; };
  });
  root.addEventListener("hashchange", function () { look(); });
  root.addEventListener("popstate", function () { look(); });
  function begin() {
    var main = doc.querySelector(".main");
    if (main) new MutationObserver(function () { if (goal) later(); }).observe(main, { childList: true, subtree: true, characterData: true });
    look();
  }
  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", begin); else begin();
})(typeof window !== "undefined" ? window : this);

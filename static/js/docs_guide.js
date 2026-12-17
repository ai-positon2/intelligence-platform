/* Platform Docs guide (/p2/docs): find-an-agent filter, section pills that follow the scroll, back to top.
   Nothing here builds HTML from text. It only hides and shows what the server already drew. */
(function () {
  "use strict";
  var body = document.body;
  var find = document.getElementById("find"), clear = document.getElementById("findClear"), none = document.getElementById("noMatch");
  var toTop = document.getElementById("toTop");
  function all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  /* ── find an agent ── */
  var agents = all(".gd-area-sec .gd-agent"), timer = 0;
  function run() {
    var q = (find.value || "").trim().toLowerCase();
    clear.hidden = !q;
    var words = q.split(/\s+/).filter(Boolean), shown = 0;
    agents.forEach(function (a) {
      var hay = a.getAttribute("data-q") || "";
      var ok = words.every(function (w) { return hay.indexOf(w) >= 0; });
      a.hidden = !ok;
      if (ok) shown++;
    });
    all("[data-group]").forEach(function (g) { g.hidden = !g.querySelector(".gd-agent:not([hidden])"); });
    all("[data-area]").forEach(function (s) { s.hidden = !s.querySelector(".gd-agent:not([hidden])"); });
    body.classList.toggle("gd-searching", !!q);
    none.hidden = !q || shown > 0;
  }
  find.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(run, 120); });
  find.addEventListener("keydown", function (e) { if (e.key === "Escape") { find.value = ""; run(); find.blur(); } });
  clear.addEventListener("click", function () { find.value = ""; run(); find.focus(); });
  document.addEventListener("keydown", function (e) {
    var t = e.target, typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
    if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); find.focus(); find.select(); }
  });

  /* ── pills follow the scroll ── */
  var links = all("#gdNav a"), secs = links.map(function (a) { return document.querySelector(a.getAttribute("href")); });
  var ticking = false;
  function spy() {
    ticking = false;
    var cur = -1;
    for (var i = 0; i < secs.length; i++) { if (secs[i] && secs[i].getBoundingClientRect().top <= 140) cur = i; }
    links.forEach(function (a, i) { a.classList.toggle("on", i === cur); });
    if (cur >= 0) {                                         // keep the lit pill in view inside the bar, without moving the page
      var bar = links[cur].parentNode, l = links[cur];
      if (l.offsetLeft < bar.scrollLeft || l.offsetLeft + l.offsetWidth > bar.scrollLeft + bar.clientWidth) bar.scrollLeft = l.offsetLeft - 24;
    }
    toTop.hidden = window.scrollY < 900;
  }
  window.addEventListener("scroll", function () { if (!ticking) { ticking = true; requestAnimationFrame(spy); } }, { passive: true });
  window.addEventListener("resize", spy);
  spy();
  toTop.addEventListener("click", function () { window.scrollTo({ top: 0, behavior: "auto" }); });
})();

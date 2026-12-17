/* Platform Docs (/p2/docs): contents rail with scroll-spy, search with highlights, copy buttons.
   The document itself is rendered on the server; this file only adds behaviour and never inserts text from the document as HTML. */
(function () {
  "use strict";
  var doc = document.getElementById("doc");
  if (!doc) return;
  var side = document.getElementById("toc"), nav = document.getElementById("nav");
  var q = document.getElementById("q"), qinfo = document.getElementById("qinfo"), qclear = document.getElementById("qclear"), qbox = q.parentNode;
  var toTop = document.getElementById("toTop"), toast = document.getElementById("toast");
  var MAX_HITS = 800;

  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  /* ── headings and the contents links that go with them ── */
  var heads = $all("h2[id],h3[id]", doc);
  var links = {};
  $all("a.dx-h2,a.dx-h3", nav).forEach(function (a) { links[a.getAttribute("href").slice(1)] = a; });
  var secs = {};
  $all(".dx-sec", nav).forEach(function (li) { secs[li.getAttribute("data-id")] = li; });
  var sectionOf = {};                                     // heading id -> the h2 id it sits under
  (function () {
    var cur = "";
    heads.forEach(function (h) { if (h.tagName === "H2") cur = h.id; sectionOf[h.id] = cur || h.id; });
  })();

  /* ── toast ── */
  var toastTimer = 0;
  function say(text) {
    toast.textContent = text; toast.classList.add("show");
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { toast.classList.remove("show"); }, 2200);
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function (ok, no) {
      var t = document.createElement("textarea"); t.value = text; t.setAttribute("readonly", ""); t.style.cssText = "position:fixed;top:-1000px;opacity:0";
      document.body.appendChild(t); t.select();
      try { document.execCommand("copy") ? ok() : no(new Error("copy refused")); } catch (e) { no(e); }
      document.body.removeChild(t);
    });
  }

  /* ── copy buttons on code blocks ── */
  $all("pre", doc).forEach(function (pre) {
    var b = document.createElement("button");
    b.type = "button"; b.className = "dx-copy"; b.textContent = "Copy";
    b.addEventListener("click", function () {
      var code = pre.querySelector("code");
      copyText(code ? code.textContent : pre.textContent).then(function () { b.textContent = "Copied"; setTimeout(function () { b.textContent = "Copy"; }, 1500); },
        function () { say("Could not copy"); });
    });
    pre.appendChild(b);
  });

  /* ── copy the whole file as Markdown ── */
  var copyAll = document.getElementById("copyAll");
  if (copyAll) copyAll.addEventListener("click", function () {
    var label = copyAll.querySelector("span"), old = label.textContent;
    copyAll.disabled = true; label.textContent = "Copying...";
    fetch("/p2/docs/technical/raw", { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.text(); })
      .then(function (t) { return copyText(t).then(function () { say("Copied " + Math.round(t.length / 1024) + " KB of Markdown"); }); })
      .catch(function () { say("Could not copy the file"); })
      .then(function () { copyAll.disabled = false; label.textContent = old; });
  });

  /* ── scroll-spy: the section being read is lit in the contents ── */
  var activeId = "", ticking = false;
  function setActive(id) {
    if (id === activeId) return;
    activeId = id;
    $all(".dx-h2.on,.dx-h3.on", nav).forEach(function (a) { a.classList.remove("on"); });
    $all(".dx-sec.open", nav).forEach(function (li) { li.classList.remove("open"); });
    if (!id) return;
    var a = links[id], sec = secs[sectionOf[id]];
    if (a) a.classList.add("on");
    if (sec) { sec.classList.add("open"); var h2 = links[sectionOf[id]]; if (h2 && h2 !== a) h2.classList.add("on"); }
    if (a) {                                              // keep the lit link in view inside the rail, without moving the page
      var r = a.getBoundingClientRect(), s = side.getBoundingClientRect();
      if (r.top < s.top + 70 || r.bottom > s.bottom - 40) side.scrollTop += r.top - s.top - s.height / 3;
    }
  }
  function spy() {
    ticking = false;
    var cur = "";
    for (var i = 0; i < heads.length; i++) {
      if (heads[i].getBoundingClientRect().top <= 110) cur = heads[i].id; else break;
    }
    setActive(cur);
    toTop.hidden = window.scrollY < 1200;
  }
  window.addEventListener("scroll", function () { if (!ticking) { ticking = true; requestAnimationFrame(spy); } }, { passive: true });
  spy();

  /* ── search: highlights in the text, hit counts in the contents ── */
  var hits = [], cur = -1, timer = 0;
  function clearMarks() {
    $all("mark.hit", doc).forEach(function (m) {
      var p = m.parentNode; p.replaceChild(document.createTextNode(m.textContent), m); p.normalize();
    });
    hits = []; cur = -1;
  }
  function resetNav() {
    nav.classList.remove("dx-searching");
    $all(".dx-sec.hit,li.hit", nav).forEach(function (li) { li.classList.remove("hit"); });
    $all(".dx-count", nav).forEach(function (c) { c.textContent = ""; c.classList.remove("some"); });
    var keep = activeId; activeId = "~"; setActive(keep);
  }
  function precedingHead(node, tag) {                      // the last h2 (or h3) that comes before this node in the document
    var list = tag === "H2" ? h2s : h3s;
    for (var i = list.length - 1; i >= 0; i--) {
      if (list[i].compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING) return list[i];
    }
    return null;
  }
  var h2s = heads.filter(function (h) { return h.tagName === "H2"; }), h3s = heads.filter(function (h) { return h.tagName === "H3"; });

  function mark(term) {
    var lc = term.toLowerCase(), nodes = [], capped = false;
    var walker = document.createTreeWalker(doc, NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) {
        if (!n.nodeValue || n.nodeValue.toLowerCase().indexOf(lc) < 0) return NodeFilter.FILTER_REJECT;
        var p = n.parentNode;
        return p && p.closest && p.closest("a.anchor,button,mark") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      }
    });
    while (walker.nextNode()) nodes.push(walker.currentNode);
    var made = 0;
    nodes.forEach(function (n) {
      if (made >= MAX_HITS) { capped = true; return; }
      var text = n.nodeValue, low = text.toLowerCase(), at = 0, i, frag = document.createDocumentFragment();
      while ((i = low.indexOf(lc, at)) >= 0 && made < MAX_HITS) {
        if (i > at) frag.appendChild(document.createTextNode(text.slice(at, i)));
        var m = document.createElement("mark"); m.className = "hit"; m.textContent = text.slice(i, i + term.length);
        frag.appendChild(m); hits.push(m); made++; at = i + term.length;
      }
      if (at < text.length) frag.appendChild(document.createTextNode(text.slice(at)));
      n.parentNode.replaceChild(frag, n);
    });
    return capped;
  }

  function search(raw) {
    var term = (raw || "").trim();
    clearMarks();
    qbox.classList.toggle("has", !!raw); qclear.hidden = !raw;
    if (term.length < 2) { resetNav(); qinfo.textContent = term.length ? "Type at least 2 letters" : ""; return; }
    var capped = mark(term);
    resetNav();
    if (!hits.length) { qinfo.textContent = "No matches"; return; }
    nav.classList.add("dx-searching");
    var perSec = {}, perSub = {};
    hits.forEach(function (m) {
      var h2 = precedingHead(m, "H2"), h3 = precedingHead(m, "H3");
      var sid = h2 ? h2.id : "";
      if (sid) perSec[sid] = (perSec[sid] || 0) + 1;
      if (h3 && h2 && sectionOf[h3.id] === sid) perSub[h3.id] = (perSub[h3.id] || 0) + 1;
    });
    Object.keys(perSec).forEach(function (id) {
      var li = secs[id]; if (!li) return;
      li.classList.add("hit");
      var c = li.querySelector(".dx-h2 .dx-count"); if (c) { c.textContent = perSec[id]; c.classList.add("some"); }
    });
    Object.keys(perSub).forEach(function (id) {
      var a = links[id]; if (!a) return;
      a.parentNode.classList.add("hit");
      var c = a.querySelector(".dx-count"); if (c) { c.textContent = perSub[id]; c.classList.add("some"); }
    });
    cur = -1; go(1);
    note(capped);
  }
  function note(capped) {
    qinfo.innerHTML = "";
    var b = document.createElement("b"); b.textContent = (cur + 1) + " / " + hits.length + (capped ? "+" : "");
    qinfo.appendChild(b);
    qinfo.appendChild(document.createTextNode(" matches. Enter for next, Shift+Enter for previous."));
  }
  function go(step) {
    if (!hits.length) return;
    if (cur >= 0 && hits[cur]) hits[cur].classList.remove("cur");
    cur = (cur + step + hits.length) % hits.length;
    var m = hits[cur]; m.classList.add("cur");
    window.scrollTo({ top: window.scrollY + m.getBoundingClientRect().top - window.innerHeight / 3, behavior: "auto" });
    if (qinfo.firstChild && qinfo.firstChild.tagName === "B") qinfo.firstChild.textContent = (cur + 1) + " / " + hits.length + (hits.length >= MAX_HITS ? "+" : "");
  }

  q.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(function () { search(q.value); }, 160); });
  q.addEventListener("keydown", function (e) {
    if (e.key === "Enter") { e.preventDefault(); clearTimeout(timer); if (!hits.length && q.value.trim().length > 1) search(q.value); else go(e.shiftKey ? -1 : 1); }
    else if (e.key === "Escape") { q.value = ""; search(""); q.blur(); }
  });
  qclear.addEventListener("click", function () { q.value = ""; search(""); q.focus(); });
  document.addEventListener("keydown", function (e) {
    var t = e.target, typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
    if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); document.body.classList.add("toc-open"); q.focus(); q.select(); }
    else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); document.body.classList.add("toc-open"); q.focus(); q.select(); }
    else if (e.key === "Escape") closeDrawer();
  });

  /* ── mobile drawer, back to top ── */
  var tocBtn = document.getElementById("tocBtn"), scrim = document.getElementById("scrim");
  function closeDrawer() { document.body.classList.remove("toc-open"); if (tocBtn) tocBtn.setAttribute("aria-expanded", "false"); }
  if (tocBtn) tocBtn.addEventListener("click", function () {
    var open = document.body.classList.toggle("toc-open"); tocBtn.setAttribute("aria-expanded", open ? "true" : "false");
  });
  if (scrim) scrim.addEventListener("click", closeDrawer);
  nav.addEventListener("click", function (e) { if (e.target.closest && e.target.closest("a")) closeDrawer(); });
  toTop.addEventListener("click", function () { window.scrollTo({ top: 0, behavior: "auto" }); });
})();

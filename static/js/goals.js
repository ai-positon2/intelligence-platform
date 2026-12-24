/* Goals vs Actual: every goal of the month against the month so far (/p2/paid-marketing/api/goals/report, tracker/paid_goals.py). */
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); }, F = window.PMGoals, D = null;
  var esc = F.esc;
  var STATE = { ok: ["good", "Up to date"], missing: ["off", "No goals written"], old: ["off", "Not updated"], same: ["close", "Unchanged since last month"] };

  function cell(m, c) {
    if (!c) return '<td class="r dim">–</td>';
    var sub = m === "leads" || m === "spend" ? "goal " + F.fmt(m, c.goal) + (c.actual == null ? "" : ", " + F.fmt(m, c.expected) + " by now") : "target " + F.fmt(m, c.goal);
    return '<td class="r"><span class="gl-v ' + c.status + '">' + F.fmt(m, c.actual) + "</span><small>" + sub + "</small></td>";
  }
  function name(r) {
    var tags = (r.channel ? '<span class="gl-tag">' + esc(r.channel) + "</span>" : "") + (r.source === "pacing" ? '<span class="gl-tag">Pacing Desk</span>' : "") +
      (r.basis === "carried" ? '<span class="gl-tag warn">from ' + esc(r.monthLabel) + "</span>" : "");
    var names = r.accounts.map(function (a) { return a.name; });
    return "<td><b>" + esc(r.account || (names.length === 1 ? names[0] : "All " + names.length + " accounts")) + "</b>" + tags +
      (r.unread.length ? "<small>Not read: " + esc(r.unread.join(", ")) + "</small>" : "") + "</td>";
  }
  function paint() {
    var q = $("q").value.trim().toLowerCase(), by = {}, order = [];
    D.rows.forEach(function (r) {
      if (q && (r.client + " " + r.account + " " + r.accounts.map(function (a) { return a.name; }).join(" ")).toLowerCase().indexOf(q) < 0) return;
      if (!by[r.client]) { by[r.client] = []; order.push(r.client); }
      by[r.client].push(r);
    });
    $("rows").innerHTML = !order.length ? '<p class="pm-panel-s">' + (q ? "Nothing matches." : "No goals to show yet. Add them to the goals doc as shown below.") + "</p>" :
      '<div class="bi-tbl"><table class="gl-t"><thead><tr><th>Account</th><th class="r">CPL</th><th class="r">Leads</th><th class="r">Spend</th><th class="r">ROAS</th></tr></thead><tbody>' +
      order.map(function (c) {
        return '<tr class="gl-c"><td colspan="5">' + esc(c) + "</td></tr>" + by[c].map(function (r) {
          return "<tr>" + name(r) + ["cpl", "leads", "spend", "roas"].map(function (m) { return cell(m, r.metrics[m]); }).join("") + "</tr>";
        }).join("");
      }).join("") + "</tbody></table></div>";
  }
  function load(again) {
    $("again").disabled = true;
    fetch("/p2/paid-marketing/api/goals/report" + (again ? "?refresh=1" : ""), { credentials: "same-origin" }).then(function (r) {
      return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || "HTTP " + r.status); return j; });
    }).then(function (d) {
      D = d;
      $("mon").textContent = d.monthLabel;
      $("asof").textContent = d.last ? d.daysDone + " of " + d.days + " days, up to " + d.last : "The first day of the month is not over yet";
      var notes = [];
      if (d.problem) notes.push(d.problem);
      (d.problems || []).forEach(function (p) { notes.push(p); });
      d.unmatched.forEach(function (u) { notes.push("No ad account matches " + [u.client, u.account, u.channel].filter(Boolean).join(", ") + " in the goals doc."); });
      $("msg").innerHTML = notes.length ? '<div class="pm-err">' + notes.map(esc).join("<br>") + "</div>" : "";
      $("review").innerHTML = d.review.length ? d.review.map(function (r) {
        var s = STATE[r.state];
        return '<span class="gl-rev"><i class="gl-dot ' + s[0] + '"></i><b>' + esc(r.client) + "</b> " + s[1] + "</span>";
      }).join("") : '<p class="pm-panel-s">The doc has not been read yet.</p>';
      var said = {}, tabs = [];
      d.notes.forEach(function (n) { if (!said[n.tab]) { said[n.tab] = []; tabs.push(n.tab); } said[n.tab].push(n.text); });
      $("said").innerHTML = tabs.map(function (t) { return '<p class="gl-said"><b>' + esc(t) + "</b></p><ul class=\"gl-said\">" + said[t].map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>"; }).join("");
      $("saidBox").hidden = !tabs.length;
      paint();
    }).catch(function (e) { $("msg").innerHTML = '<div class="pm-err">' + esc(e.message) + "</div>"; $("rows").innerHTML = ""; })
      .then(function () { $("again").disabled = false; });
  }
  $("q").addEventListener("input", function () { if (D) paint(); });
  $("again").addEventListener("click", function () { load(true); });
  load(false);
})();

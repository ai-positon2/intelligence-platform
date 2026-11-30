/* Conversion Goal Alert (Paid Marketing Agents).
 *
 * The monitor runs on the platform every day with the other monitors (tracker/paid_convgoal_monitor.py); this page shows its state from the shared monitor routes
 * (/api/monitors/convgoal/state), starts a run, and sends a test message to the agent's own Slack channel.
 */
(function(){
"use strict";
var root = document.getElementById("cga");
var BASE = "/p2/paid-marketing/api";
function $(id){return document.getElementById(id);}
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})}
function plural(n,one,many){return n+" "+(n===1?one:(many||one+"s"));}
function when(iso){return iso?String(iso).slice(0,16).replace("T"," ")+" UTC":"";}
var TONE={high:"bad",medium:"warn",low:"wait"};

$("chan").textContent = root.dataset.channel;

function api(path, opts){
  return fetch(BASE+path, Object.assign({credentials:"same-origin"}, opts||{})).then(function(r){
    return r.json().catch(function(){return {};}).then(function(j){
      if(!r.ok) throw new Error(j.error || ("The server answered "+r.status));
      return j;
    });
  });
}

function issueRow(i){
  return '<div class="cga-issue"><span class="pm-pill '+(TONE[i.level]||"wait")+'">'+esc(i.level)+'</span>'+
    '<div><b>'+esc(i.accountName)+'</b> · '+esc(i.title)+
    '<p>'+esc(i.detail)+'</p>'+(i.nextStep?'<p class="pm-panel-s">'+esc(i.nextStep)+'</p>':'')+
    '<p class="pm-panel-s">Open '+plural(i.ageDays||0,"day")+(i.alertedAt?' · alerted '+esc(String(i.alertedAt).slice(0,10)):' · not alerted yet')+(i.reopened?' · came back '+plural(i.reopened,"time"):'')+'</p></div></div>';
}

function paint(s){
  var c = s.counts || {};
  var base = s.baseline && s.baseline.at;
  $("kpis").innerHTML = [
    ["High", c.high||0], ["Medium", c.medium||0], ["Open in all", s.openTotal||0],
    ["Baseline", base ? String(base).slice(0,10) : "not set"]
  ].map(function(k){return '<div class="pd-kpi"><span class="pd-kpi-v">'+esc(k[1])+'</span><span class="pd-kpi-l">'+esc(k[0])+'</span></div>';}).join("");
  var last = (s.runs||[])[0];
  $("runNote").textContent = s.running ? "A run is going now…" : (last ? "Last run "+when(last.finishedAt||last.startedAt)+" · "+(last.status==="done" ? plural(last.read,"account")+" read" : last.status) : "Not run yet. Press Run now to set the baseline.");
  $("openNote").textContent = s.openTotal ? plural(s.openTotal,"goal")+" need a look" : "";
  $("open").innerHTML = (s.open||[]).length ? s.open.map(issueRow).join("") : '<p class="pm-panel-s">'+(base ? "Every goal that had conversions is still recording." : "Nothing yet: the first run sets the baseline and alerts nothing.")+'</p>';
  $("fixed").innerHTML = (s.fixed||[]).length ? s.fixed.map(function(i){
    return '<div class="cga-issue"><span class="pm-pill ok">fixed</span><div><b>'+esc(i.accountName)+'</b> · '+esc(i.title)+'<p class="pm-panel-s">Fixed '+esc(String(i.resolvedAt||"").slice(0,10))+' after '+plural(i.ageDays||0,"day")+'</p></div></div>';
  }).join("") : '<p class="pm-panel-s">Nothing fixed yet.</p>';
  $("runs").innerHTML = (s.runs||[]).length ? '<table class="cga-runs"><tr><th>When</th><th>Trigger</th><th>Accounts read</th><th>Issues</th><th>New</th><th>Alerted</th></tr>'+s.runs.map(function(r){
    return '<tr><td>'+esc(when(r.finishedAt||r.startedAt))+'</td><td>'+esc(r.trigger||"")+'</td><td>'+(r.status==="done"?esc(r.read)+" of "+esc(r.accounts)+(r.unreadableCount?" ("+esc(r.unreadableCount)+" unreadable)":""):esc(r.status)+(r.error?": "+esc(r.error):""))+'</td><td>'+esc(r.issues==null?"":r.issues)+'</td><td>'+esc(r.new==null?"":r.new)+'</td><td>'+esc(r.alerted==null?"":r.alerted)+(r.firstRead&&!r.alerted?" (baseline)":"")+'</td></tr>';
  }).join("")+'</table>' : '<p class="pm-panel-s">No runs yet.</p>';
}

function load(){
  return api("/monitors/convgoal/state").then(function(s){paint(s); return s;}).catch(function(e){
    $("runNote").textContent = "Could not load: "+e.message;
  });
}

$("runBtn").addEventListener("click", function(){
  var b=this; b.disabled=true; $("actionNote").textContent="Starting…";
  api("/monitors/convgoal/run",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}).then(function(){
    $("actionNote").textContent="Running. Reading every Google Ads account takes a few minutes; this page refreshes by itself.";
    var n=0, t=setInterval(function(){ load().then(function(s){ if((s&&!s.running)||++n>40){clearInterval(t); b.disabled=false; $("actionNote").textContent="";} }); }, 8000);
  }).catch(function(e){ b.disabled=false; $("actionNote").textContent=e.message; });
});
$("testBtn").addEventListener("click", function(){
  var b=this; b.disabled=true; $("actionNote").textContent="Sending…";
  api("/convgoal/test",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}).then(function(j){
    $("actionNote").textContent = j.sent ? "Test message sent to "+j.channel+"." : "Slack did not take it: "+((j.slack&&j.slack.error)||(j.slack&&j.slack.status)||"unknown reason")+". The bot has to be added to the channel.";
  }).catch(function(e){ $("actionNote").textContent=e.message; }).then(function(){ b.disabled=false; });
});

load();
})();

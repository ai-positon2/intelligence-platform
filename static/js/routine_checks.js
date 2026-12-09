/* Routine Checks (Paid Marketing Agents).
 *
 * Tab 1 draws the published list of routine checks (tracker/paid_routine_catalog.py) with filters and a CSV. Tab 2 runs the canned sweep for one Google Ads
 * account (tracker/paid_routine.py) and draws its sections and flags. The server decides every figure and every flag; this page only draws them.
 */
(function(){
"use strict";
var API = "/p2/paid-marketing/api/routine";
var $ = function(s){return document.querySelector(s)};
var esc = function(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})};
function hueOf(n){var h=0;for(var i=0;i<n.length;i++)h=(h*31+n.charCodeAt(i))%360;return h;}
function inits(n){return n.replace(/\(.*?\)/g,"").split(/[\s&.,-]+/).filter(function(w){return /^[A-Za-z0-9]/.test(w)}).slice(0,2).map(function(w){return w[0]}).join("").toUpperCase()||"·";}
function dashed(id){return id.length===10?id.slice(0,3)+"-"+id.slice(3,6)+"-"+id.slice(6):id;}
function pct(v){return v==null?"–":Math.round(v*100)+"%";}
function num(v){return v==null?"–":Number(v).toLocaleString("en-US",{maximumFractionDigits:0});}
function money(v,cur){return v==null?"–":(cur==="USD"?"$":cur+" ")+Number(v).toLocaleString("en-US",{maximumFractionDigits:0});}
function getJson(url){return fetch(url,{credentials:"same-origin"}).then(function(r){return r.json().catch(function(){return {};}).then(function(j){return {ok:r.ok,status:r.status,j:j};});});}
function setMsg(t,kind){$("#msg").innerHTML=t?'<div class="'+(kind||"pm-err")+'">'+esc(t)+'</div>':"";}

var C = {data:null, checks:[], ran:{}, runnable:[], results:{}, busy:{}};
var PLAT = {google:"Google Ads", meta:"Meta Ads", both:"Google and Meta"};

/* ── Tabs ── */
function tab(which){
  var cat = which==="cat";
  $("#catPane").hidden=!cat; $("#sweepPane").hidden=cat;
  $("#tabCat").setAttribute("aria-selected",cat); $("#tabSweep").setAttribute("aria-selected",!cat);
  try{history.replaceState(null,"",location.pathname+(cat?"":"?tab=sweep"+(S.account?"&account="+encodeURIComponent(S.account):"")));}catch(e){}
  setMsg("");
}
$("#tabCat").onclick=function(){tab("cat");};
$("#tabSweep").onclick=function(){tab("sweep");};

/* ── Catalog ── */
function fill(sel,opts,all){$(sel).innerHTML='<option value="">'+all+'</option>'+opts.map(function(o){return '<option value="'+esc(o[0])+'">'+esc(o[1])+'</option>';}).join("");}
function catQuery(){
  var q=new URLSearchParams();
  [["cadence","#fCad"],["area","#fArea"],["platform","#fPlat"],["q","#fQ"]].forEach(function(p){var v=$(p[1]).value.trim();if(v)q.set(p[0],v);});
  if(S.account) q.set("account",S.account);
  return q.toString();
}
function loadCat(first){
  getJson(API+"/catalog?"+catQuery()).then(function(r){
    if(!r.ok){setMsg((r.j&&r.j.error)||"The list could not be read.");return;}
    C.data=r.j; C.checks=r.j.checks; C.ran=r.j.ran||{}; C.runnable=r.j.runnable||[];
    if(r.j.ranError) setMsg(r.j.ranError,"pm-note");
    if(first){
      fill("#fCad",r.j.cadences.map(function(c){return [c.key,c.label];}),"Any");
      fill("#fArea",r.j.areas.map(function(a){return [a,a];}),"Any");
    }
    paintCat();
  }).catch(function(){setMsg("The server could not be reached. Try again.");});
}
function runHtml(c){
  if(C.runnable.indexOf(c.id)<0){
    if(c.page&&/^\/p2\/paid-marketing\//.test(c.page)) return '<a class="pm-btn rc-open" href="'+esc(c.page)+'" target="_blank" rel="noopener" title="This check is run in its own agent">Open agent ↗</a>';
    return '<span class="rc-note" title="This check is done by hand">Manual</span>';
  }
  var busy=C.busy[c.id], off=!S.account||busy;
  return '<button type="button" class="pm-btn rc-run" data-run="'+esc(c.id)+'"'+(off?" disabled":"")+(S.account?"":' title="Pick an account at the top first"')+'>'+(busy?"Running…":C.results[c.id]?"Run again":"Run")+'</button>';
}
function resultHtml(c){
  var r=C.results[c.id]; if(!r||r.account.id!==S.account) return "";
  var cur=r.account.currency, h='<tr class="rc-res"><td colspan="8"><p class="pd-fresh"><span class="live"></span><b>'+esc(c.name)+'</b> for <b>'+esc(r.account.name)+'</b> · ran '+esc(when(r.ranAt))+
    (r.range?' · '+esc(r.range.from)+' to '+esc(r.range.to):"")+'</p>';
  (r.warnings||[]).forEach(function(w){h+='<div class="rc-f medium">'+esc(w)+'</div>';});
  if(r.kind==="section"){
    var sec=r.section, flagged=sec.findings.some(function(f){return f.level==="high"||f.level==="medium";});
    h+=sec.findings.map(function(f){return '<div class="rc-f '+esc(f.level)+'">'+esc(f.text)+'</div>';}).join("");
    if(!flagged) h+='<p class="rc-ok">Nothing to flag on this cut.</p>';
    var cols=COLS[sec.key]||[];
    if(sec.rows.length) h+='<div class="rc-tbl"><table><thead><tr>'+cols.map(function(k,i){return '<th'+(i&&k[2]?' class="r"':"")+'>'+esc(k[1])+'</th>';}).join("")+'</tr></thead><tbody>'+
      sec.rows.slice(0,25).map(function(row){return '<tr>'+cols.map(function(k){return cell(row,k,cur);}).join("")+'</tr>';}).join("")+'</tbody></table></div>'+
      (sec.rows.length>25?'<p class="rc-note">Showing the top 25 of '+sec.rows.length+'. Run the sweep tab for 50.</p>':"");
    if(sec.note) h+='<p class="rc-note">'+esc(sec.note)+'</p>';
  }else{
    if(!r.findings.length) h+='<p class="rc-ok">Nothing to flag: this agent raised no findings for the account.</p>';
    h+=r.findings.map(function(f){return '<div class="rc-f '+esc(f.level)+'"><b>'+esc(f.title)+'</b>'+(f.text?'<br>'+esc(f.text):"")+(f.next?'<br><span class="rc-note">Next: '+esc(f.next)+'</span>':"")+'</div>';}).join("");
    if(r.total>r.findings.length) h+='<p class="rc-note">Showing '+r.findings.length+' of '+r.total+' findings.</p>';
  }
  return h+'</td></tr>';
}
$("#catList").addEventListener("click",function(e){
  var b=e.target.closest("[data-run]"); if(!b||b.disabled||!S.account) return;
  var id=b.getAttribute("data-run"), q=new URLSearchParams({check:id,account:S.account}), days=parseInt($("#sRange").value,10), end=new Date(); end.setDate(end.getDate()-1);
  var start=new Date(end); start.setDate(start.getDate()-days+1); q.set("start",dayStr(start)); q.set("end",dayStr(end));
  var home=$("#sHome").value.trim(); if(home) q.set("home",home);
  C.busy[id]=true; setMsg(""); paintCat();
  getJson(API+"/run?"+q.toString()).then(function(r){
    delete C.busy[id];
    if(!r.ok){paintCat(); setMsg((r.j&&r.j.error)||("The check could not be run (HTTP "+r.status+")."));return;}
    C.results[id]=r.j; loadCat(false);
  }).catch(function(){delete C.busy[id]; paintCat(); setMsg("The server could not be reached. Try again.");});
});
var PERIOD = {daily:"today", weekly:"this week", monthly:"this month"};
function when(iso){
  var d=new Date(iso); if(isNaN(d.getTime())) return "";
  return d.toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
}
function tickHtml(c){
  var t=C.ran[c.id]||{ran:false,at:null}, who=t.by?" by "+esc(t.by.split("@")[0]):"";
  var note=t.ran?'<b>Ran '+esc(when(t.at))+'</b>'+who+(t.source==="sweep"?" (sweep)":""):
    'Not run '+PERIOD[c.cadence]+(t.at?'<br>Last run '+esc(when(t.at))+who:"");
  return '<div class="rc-tick"><button type="button" class="rc-box '+(t.ran?"yes":"no")+'" data-tick="'+esc(c.id)+'" data-ran="'+(t.ran?1:0)+'" aria-pressed="'+(t.ran?"true":"false")+
    '" aria-label="'+esc(c.name)+': '+(t.ran?"run, click to clear":"not run, click to mark as run")+'">'+(t.ran?"✓":"✗")+'</button><span class="rc-when">'+note+'</span></div>';
}
$("#catList").addEventListener("click",function(e){
  var b=e.target.closest("[data-tick]"); if(!b||b.disabled) return;
  var id=b.getAttribute("data-tick"), mark=b.getAttribute("data-ran")!=="1";
  b.disabled=true;
  fetch(API+"/tick",{method:"POST",headers:{"Content-Type":"application/json"},credentials:"same-origin",body:JSON.stringify({id:id,ran:mark,account:S.account})}).then(function(r){
    return r.json().catch(function(){return {};}).then(function(j){return {ok:r.ok,j:j};});
  }).then(function(r){
    if(!r.ok){b.disabled=false; setMsg((r.j&&r.j.error)||"The tick could not be saved.");return;}
    setMsg(""); loadCat(false);
  }).catch(function(){b.disabled=false; setMsg("The server could not be reached. Try again.");});
});
function paintCat(){
  var s=C.data.summary, rs=C.data.ranSummary||{};
  var tiles=[["Checks",s.total,"published"]].concat(C.data.cadences.map(function(c){
    var r=rs[c.key]; return [c.label,r?r.ran+" of "+r.total+" run":s.cadence[c.key],r?(r.ran===r.total?"all done this period":"to run this period"):"checks"];}));
  $("#catKpis").innerHTML=tiles.map(function(t){return '<div class="pd-kpi"><div class="k">'+esc(t[0])+'</div><div class="v">'+esc(t[1])+'</div><div class="s">'+esc(t[2])+'</div></div>';}).join("");
  var h="";
  C.data.cadences.forEach(function(cd){
    var rows=C.checks.filter(function(c){return c.cadence===cd.key;});
    if(!rows.length) return;
    h+='<h3 class="rc-grp"><span class="rc-pill '+cd.key+'">'+esc(cd.label)+'</span><span>'+rows.length+' check'+(rows.length===1?"":"s")+'</span></h3><div class="rc-tbl"><table><thead><tr>'+
      '<th>Check</th><th>What it looks at</th><th>Cut by</th><th>Flag when</th><th>Platform</th><th>Ran</th><th>Run</th></tr></thead><tbody>'+
      rows.map(function(c){
        return '<tr><td><b>'+esc(c.name)+'</b><br><span class="rc-note">'+esc(c.area)+'</span></td><td>'+esc(c.what)+'</td><td>'+esc(c.cut)+'</td><td>'+esc(c.rule)+'</td><td>'+esc(PLAT[c.platform]||c.platform)+'</td><td>'+tickHtml(c)+'</td><td>'+runHtml(c)+'</td></tr>'+resultHtml(c);
      }).join("")+'</tbody></table></div>';
  });
  $("#catList").innerHTML=h||'<p class="rc-note">No check matches these filters.</p>';
}
["#fCad","#fArea","#fPlat"].forEach(function(s){$(s).onchange=function(){loadCat(false);};});
var qt=null; $("#fQ").oninput=function(){clearTimeout(qt);qt=setTimeout(function(){loadCat(false);},250);};
function csvCell(v){v=String(v==null?"":v);return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;}
function download(name,rows){
  var blob=new Blob(["﻿"+rows.map(function(r){return r.map(csvCell).join(",");}).join("\r\n")],{type:"text/csv"});
  var a=document.createElement("a"); a.href=URL.createObjectURL(blob); a.download=name; document.body.appendChild(a); a.click(); a.remove();
}
$("#csvBtn").onclick=function(){
  download("routine-checks.csv",[["Cadence","Area","Check","What it looks at","Cut by","Flag when","Platform","Ran this period","Last run","By"]].concat(C.checks.map(function(c){
    var t=C.ran[c.id]||{}; return [c.cadence,c.area,c.name,c.what,c.cut,c.rule,PLAT[c.platform],t.ran?"yes":"no",t.at||"",t.by||""];})));
};

/* ── Sweep ── */
var S = {account:"", seq:0, out:null};
var picker = window.PMPicker($("#acctPick"),{label:"Account",search:true,onChange:function(v){
  S.account=v; C.results={}; loadCat(false);
  $("#acctNote").textContent=v?"Showing which checks have been run for this account, and Run works on it.":"Pick an account to see which checks have been run for it and to run them here. With no account chosen the list is the team checklist.";
}});
function setAccounts(list){
  var items=[{value:"",label:"No account (team checklist)",sub:list.length+" accounts",avatar:"?",hue:200}].concat(list.map(function(a){
    return {value:a.id,label:a.name,avatar:inits(a.name),hue:hueOf(a.name),sub:dashed(a.id)};}));
  picker.set(items,S.account);
}
function dayStr(d){return d.getFullYear()+"-"+("0"+(d.getMonth()+1)).slice(-2)+"-"+("0"+d.getDate()).slice(-2);}
function sweepQuery(refresh){
  var days=parseInt($("#sRange").value,10), end=new Date(); end.setDate(end.getDate()-1);
  var start=new Date(end); start.setDate(start.getDate()-days+1);
  var q=new URLSearchParams({account:S.account,start:dayStr(start),end:dayStr(end)});
  var home=$("#sHome").value.trim(); if(home) q.set("home",home);
  if(refresh) q.set("refresh","1");
  return q.toString();
}
function run(refresh){
  if(!S.account){setMsg("Choose a Google Ads account first.","pm-note");return;}
  var seq=++S.seq; setMsg(""); $("#skel").hidden=false; $("#sweepOut").innerHTML=""; $("#runBtn").disabled=true;
  try{history.replaceState(null,"",location.pathname+"?tab=sweep&account="+encodeURIComponent(S.account));}catch(e){}
  getJson(API+"/sweep?"+sweepQuery(refresh===true)).then(function(r){
    if(seq!==S.seq) return;
    $("#skel").hidden=true; $("#runBtn").disabled=false;
    if(!r.ok){
      if(r.j&&r.j.kind==="cooldown"){setMsg(r.j.error,"pm-note");return;}
      setMsg((r.j&&r.j.error)||("The sweep could not be run (HTTP "+r.status+")."));return;
    }
    S.out=r.j; $("#refreshBtn").hidden=false; paintSweep(); loadCat(false);
  }).catch(function(){if(seq!==S.seq)return; $("#skel").hidden=true; $("#runBtn").disabled=false; setMsg("The server could not be reached. Try again.");});
}
$("#runBtn").onclick=function(){run(false);};
$("#refreshBtn").onclick=function(){run(true);};

var COLS = {
  country:[["label","Country"],["cost","Spend","money"],["pctCost","Share of spend","pct"],["conversions","Conversions","num"],["pctConv","Share of conversions","pct"],["cpa","Cost / conv.","money"]],
  state:[["label","State or region"],["cost","Spend","money"],["pctCost","Share of spend","pct"],["conversions","Conversions","num"],["pctConv","Share of conversions","pct"],["cpa","Cost / conv.","money"]],
  ctype:[["label","Campaign type"],["cost","Spend","money"],["pctCost","Share of spend","pct"],["conversions","Conversions","num"],["pctConv","Share of conversions","pct"],["cpa","Cost / conv.","money"]],
  campaign:[["label","Campaign"],["type","Type"],["cost","Spend","money"],["pctCost","Share of spend","pct"],["conversions","Conversions","num"],["cpa","Cost / conv.","money"]],
  placements:[["label","Placement"],["kind","Kind"],["impressions","Impressions","num"],["pctImpressions","Share of impressions","pct"]],
  terms:[["label","Search term"],["campaign","Campaign"],["cost","Spend","money"],["clicks","Clicks","num"],["pctCost","Share of term spend","pct"]]
};
function cell(row,col,cur){
  var v=row[col[0]], k=col[2];
  if(k==="money") return '<td class="r">'+money(v,cur)+'</td>';
  if(k==="pct") return '<td class="r">'+pct(v)+'</td>';
  if(k==="num") return '<td class="r">'+num(v)+'</td>';
  return '<td>'+esc(v)+'</td>';
}
function paintSweep(){
  var o=S.out, cur=o.account.currency, sm=o.summary;
  var h='<p class="pd-fresh"><span class="live"></span><b>'+esc(o.account.name)+'</b> · '+esc(o.range.from)+' to '+esc(o.range.to)+' ('+o.range.days+' days)'+(o.home?' · home country '+esc(o.home):"")+
    ' · <b>'+sm.high+'</b> high, <b>'+sm.medium+'</b> medium'+(sm.failed.length?' · could not read: '+esc(sm.failed.join(", ")):"")+'</p>';
  o.sections.forEach(function(sec){
    h+='<section class="pm-panel rc-sec"><h3>'+esc(sec.title)+(sec.cadence?' <span class="rc-pill '+esc(sec.cadence)+'">checked '+esc(sec.cadence)+'</span>':"")+'</h3>'+
      (sec.rule?'<p class="rc-rule">Flag when: '+esc(sec.rule)+'</p>':"");
    if(sec.error){h+='<div class="pm-err">'+esc(sec.error)+'</div></section>';return;}
    if(sec.findings&&sec.findings.length){h+=sec.findings.map(function(f){return '<div class="rc-f '+esc(f.level)+'">'+esc(f.text)+'</div>';}).join("");}
    if(!sec.findings.some(function(f){return f.level==="high"||f.level==="medium";})) h+='<p class="rc-ok">Nothing to flag on this cut.</p>';
    var cols=COLS[sec.key]||[];
    if(sec.rows.length){
      h+='<div class="rc-tbl"><table><thead><tr>'+cols.map(function(c,i){return '<th'+(i&&c[2]?' class="r"':"")+'>'+esc(c[1])+'</th>';}).join("")+'</tr></thead><tbody>'+
        sec.rows.slice(0,50).map(function(r){return '<tr>'+cols.map(function(c){return cell(r,c,cur);}).join("")+'</tr>';}).join("")+'</tbody></table></div>';
      if(sec.rows.length>50) h+='<p class="rc-note">Showing the top 50 of '+sec.rows.length+'.</p>';
    }
    if(sec.note) h+='<p class="rc-note">'+esc(sec.note)+'</p>';
    h+='</section>';
  });
  $("#sweepOut").innerHTML=h;
}

/* ── Start ── */
var want=new URLSearchParams(location.search);
S.account=/^\d{10}$/.test(want.get("account")||"")?want.get("account"):"";
loadCat(true);
if(want.get("tab")==="sweep") tab("sweep");
picker.set([{value:"",label:"Loading accounts…",sub:"",avatar:"…",hue:200}],"",true);
getJson("/p2/paid-marketing/api/segments/accounts").then(function(r){
  if(!r.ok){picker.set([{value:"",label:"Accounts unavailable",sub:"",avatar:"!",hue:0}],"",true);return;}
  setAccounts(r.j.accounts||[]);
  if(S.account&&!(r.j.accounts||[]).some(function(a){return a.id===S.account;})){S.account=""; loadCat(false);}
}).catch(function(){});
})();

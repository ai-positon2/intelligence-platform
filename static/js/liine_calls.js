/* Liine Call Log (Paid Marketing Agents, under Liine Lead Analysis).
 *
 * A brand's Liine Calls and Liine Forms tabs as one table with the sheet's columns (A..AX shown, A..BA in the Excel file). The
 * server reads the sheet, works out the formula columns and has Claude summarise and type each call
 * (tracker/liine_calls*.py); this file only draws, filters, pages and downloads.
 */
(function(){
"use strict";

var API = "/p2/paid-marketing/api/liine/calls";
var $ = function(s,r){return (r||document).querySelector(s);};
var esc = function(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){
  return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});};
// Liine's columns are always A..AQ in this order. The team's columns after them differ by brand, so they are found by header
// (team()); the lookup table ("Lead Status look", "Type of the Call") is in the Excel file and in "How this works", not the table.
var NLIINE = 43;
var C = {id:0,ctype:2,itype:3,date:7,time:8,name:9,email:10,phone:11,outcome:37,rnb:38,link:40};
var LOOKUP = {"lead status look":1,"type of the call":1};
var WIDE = {18:1,19:1,25:1,26:1};      // landing and referrer URLs
// The columns a person reads first: Date, Time, Name, Phone, Call_Type, Interaction_Type, Duration, channel, campaign, keyword,
// Outcome, Reason_Not_Booked, the link, then AR..AX. The Excel file always has every column.
var KEY_LIINE = [7,8,9,11,2,3,15,16,20,22,37,38,40];
var KEY_TEAM = ["date_1","weekday","month","type","category","transcript","summary","vlookup","email"];
var S = {stSeq:0, st:null, brand:"", tab:"calls", page:1, size:50, data:null, poll:null, qTimer:null, seq:0, cols:"all"};
function head(){ return ((S.st&&S.st.headers)||{})[S.tab]||[]; }
function team(name){ var h=head(); for(var i=NLIINE;i<h.length;i++){ if(String(h[i]).toLowerCase()===name) return i; } return -1; }
function shown(){
  var h=head(), a=[];
  if(S.cols==="key"){ a=KEY_LIINE.slice(); KEY_TEAM.forEach(function(n){ var i=team(n); if(i>=0) a.push(i); }); return a; }
  for(var i=0;i<h.length;i++){ if(!LOOKUP[String(h[i]).toLowerCase()]) a.push(i); }
  return a;
}

function n(v){return v==null?"–":Number(v).toLocaleString("en-US");}
function pct(a,b){return b?Math.round(a/b*100)+"%":"–";}
function letter(i){var s="";i++;while(i){var r=(i-1)%26;s=String.fromCharCode(65+r)+s;i=Math.floor((i-1)/26);}return s;}
function when(iso){
  if(!iso) return "never";
  var d=new Date(iso), m=Math.round((Date.now()-d)/60000);
  if(m<1) return "just now"; if(m<60) return m+" min ago"; if(m<48*60) return Math.round(m/60)+" h ago";
  return d.toLocaleDateString("en-US",{month:"short",day:"numeric"});
}
function getJSON(url,opt){
  return fetch(url,Object.assign({credentials:"same-origin",headers:{"Content-Type":"application/json"}},opt||{})).then(function(r){
    return r.json().catch(function(){return {};}).then(function(j){ if(!r.ok) throw new Error(j.error||("The server answered "+r.status)); return j; });
  });
}
function notice(html,kind){ $("#notice").innerHTML=html?'<div class="pm-panel lc-note '+(kind||"")+'">'+html+'</div>':""; }
function live(t,busy){ $("#liveText").textContent=t; $("#live").classList.toggle("busy",!!busy); }

function params(extra){
  var p=new URLSearchParams({brand:S.brand,tab:S.tab});
  var f={month:"#fMonth",type:"#fType",category:"#fCat",itype:"#fItype",state:"#fState",q:"#fQ"};
  Object.keys(f).forEach(function(k){ var el=$(f[k]); if(el&&el.value&&!(S.tab==="forms"&&(k==="state"||k==="itype"))) p.set(k,el.value.trim()); });
  Object.keys(extra||{}).forEach(function(k){p.set(k,extra[k]);});
  return p;
}

// ── status ────────────────────────────────────────────────────────────────────────────────────────────────

function loadStatus(first){
  var my=++S.stSeq, asked=S.brand;
  return getJSON(API+"/status?"+new URLSearchParams({brand:S.brand}).toString()).then(function(st){
    if(my!==S.stSeq||asked!==S.brand) return;     // an answer for a brand the person has since left
    S.st=st;
    if(first) drawBrands();
    if(!S.brand){ return; }
    if(st.notConnected){
      $("#dash").hidden=true; live("No sheet yet");
      var b=st.brands.filter(function(x){return x.key===S.brand;})[0]||{};
      notice("<b>"+esc(b.name)+"</b> has no sheet connected yet. Share the brand's weekly sheet (with its Liine Calls and Liine Forms tabs) "+
        "as Viewer with <code>signal-tracker@signal-tracker-496308.iam.gserviceaccount.com</code> and send its link to the platform team: "+
        "it works the same way as PSCHR from then on.");
      return;
    }
    drawStatus(); drawFacets(); drawAdmin(); drawHow();
    $("#dash").hidden=false;
    var running=!!(st.sync&&st.sync.status==="running");
    clearTimeout(S.poll);
    if(running||(st.eval&&st.eval.status==="running")) S.poll=setTimeout(function(){ loadStatus(false); },4000);
    // Rows change when a read ends, and while the agent reads (every 20 s, so a summary appears without a reload).
    var now=Date.now();
    if(first||!S.data||(S.wasRunning&&!running)||(running&&now-(S.rowsAt||0)>20000&&$("#drawer").hidden)){ S.rowsAt=now; loadRows(); }
    S.wasRunning=running;
  }).catch(function(e){ live("Could not load"); notice(esc(e.message),"bad"); });
}

function drawBrands(){
  var st=S.st, sel=$("#brandSel");
  sel.innerHTML=st.brands.map(function(b){
    return '<option value="'+esc(b.key)+'">'+esc(b.name)+(b.connected?"":" (sheet not connected)")+'</option>';
  }).join("");
  var known=st.brands.some(function(b){return b.key===S.brand;});
  if(!S.brand||!known){ var first=st.brands.filter(function(b){return b.connected;})[0]; S.brand=(first||st.brands[0]).key; }
  sel.value=S.brand;
  if(!st.brand) loadStatus(true);
}

function drawStatus(){
  var st=S.st, s=st.sync||{}, c=st.counts||{}, calls=c.calls||{}, forms=c.forms||{}, ag=st.agreement||{};
  var running=s.status==="running", sc=s.counts||{}, agent=(sc.agent||{});
  if(running){
    var ph=s.phase==="summarising"?"Step 2 of 3: the agent is reading new transcripts, "+n(sc.read)+" of "+n(sc.toRead):
      (s.phase==="writing to the sheet"?"Step 3 of 3: writing the summaries and Types into the sheet":
      "Step 1 of 3: reading the sheet"+(/^reading ./.test(s.phase||"")?" ("+s.phase.replace(/^reading /,"")+")":""));
    live(ph+"…",true);
  } else if(s.status==="failed"){ live("Last read failed "+when(s.finishedAt)); }
  else live("Sheet read "+when(s.readAt));
  var err=s.status==="failed"&&s.error?'<b>The last refresh did not finish.</b> '+esc(s.error):"";
  if(S.refreshed&&!running) err=refreshResult(sc)+(err?"<br>"+err:"");
  var sw=st.sheetWrite||{}, last=sw.last||{};
  if(!running&&sw.on&&last.error&&!S.refreshed) err+=(err?"<br>":"")+"<b>The agent could not write into the sheet.</b> "+esc(last.error);
  if(!st.agentModel&&calls.withTranscript) err+=(err?"<br>":"")+"The agent is not switched on for this brand yet, so calls show the sheet's own Type and no new summary."+(st.isAdmin?" Choose a model below to switch it on.":" An admin can switch it on.");
  notice(err, s.status==="failed"?"bad":"");
  $("#syncBtn").disabled=running;
  $("#syncBtn").querySelector&&$("#syncBtn").querySelector("span")&&($("#syncBtn").querySelector("span").textContent=running?"Refreshing…":"Refresh");
  var kp=function(k,v,d,col){return '<div class="ps-kpi ps-kpi-static" style="--kc:'+col+'"><div class="ps-kpi-h"><span class="k">'+esc(k)+'</span></div><span class="v">'+v+'</span><span class="ps-kd">'+d+'</span><div class="ps-kpi-f"></div></div>';};
  $("#kpis").innerHTML=
    kp("Calls and bookings",n(calls.rows),"Newest "+esc(calls.newest||"–"),"#818cf8")+
    kp("Form fills",n(forms.rows),"Newest "+esc(forms.newest||"–"),"#38bdf8")+
    kp("Calls with a transcript",n(calls.withTranscript),pct(calls.withTranscript,calls.rows)+" of calls and bookings","#a78bfa")+
    kp("Read by the agent",n(calls.summarised),(calls.waiting?n(calls.waiting)+" waiting":"None waiting")+(calls.failed?", "+n(calls.failed)+" it could not read":""),"#34d399")+
    kp("Type agrees with the team",ag.n?pct(ag.same,ag.n):"–",ag.n?n(ag.same)+" of "+n(ag.n)+" calls the team typed by hand":"Shown once the agent has read calls the team typed by hand","#f59e0b")+
    kp("Written to the sheet",n(calls.inSheet||0),sw.on===false?"Writing to the sheet is switched off":"Calls from "+esc(sw.from||"–")+(calls.sheetAt?", last "+esc(when(calls.sheetAt)):""),"#f472b6");
  void agent;
}

// What a refresh the person started did, in one line (shown once it ends).
function refreshResult(sc){
  var a=sc.agent||{}, w=sc.sheet||{}, parts=[];
  if(a.toRead==null) parts.push("the agent is switched off for this brand, so no transcript was read");
  else parts.push(a.toRead?n(a.read)+" new transcript"+(a.read===1?"":"s")+" read"+(a.failed?" ("+n(a.failed)+" could not be read)":""):"no new transcripts to read");
  if(w.error) parts.push("nothing written into the sheet yet (see below)");
  else if(w.calls!=null) parts.push(w.written?n(w.written)+" call"+(w.written===1?"":"s")+" written into the sheet"+(w.formulas?", "+n(w.formulas)+" formulas filled":""):"the sheet was already up to date");
  var line=parts.join("; ");
  return "<b>Refreshed.</b> "+line.charAt(0).toUpperCase()+line.slice(1)+"."+(w.error?"<br><b>The agent could not write into the sheet.</b> "+esc(w.error):"");
}

function opt(sel,list,all,keep){
  var v=keep?sel.value:"";
  sel.innerHTML='<option value="">'+esc(all)+'</option>'+list.map(function(x){
    return '<option value="'+esc(x.value)+'">'+esc(x.value||"(blank)")+" ("+n(x.n)+")</option>";
  }).join("");
  sel.value=v; if(sel.value!==v) sel.value="";
}
function drawFacets(){
  if(!S.st) return;
  var f=(S.st.facets||{})[S.tab]||{};
  opt($("#fMonth"),f.months||[],"All months",true);
  opt($("#fType"),f.types||[],"All types",true);
  opt($("#fCat"),f.categories||[],"All categories",true);
  opt($("#fItype"),(f.itypes||[]),"Calls and bookings",true);
  $("#fItypeWrap").hidden=S.tab!=="calls"; $("#fStateWrap").hidden=S.tab!=="calls";
}

function drawAdmin(){
  var st=S.st, box=$("#admin");
  if(!st.isAdmin){ box.hidden=true; return; }
  box.hidden=false;
  var ev=st.eval||{}, res=ev.results||{}, sw=st.sheetWrite||{}, last=sw.last||{};
  var models=st.models||[];
  var rows=Object.keys(res).map(function(m){
    var r=res[m], u=r.usage||{};
    return '<tr><td>'+esc(m)+'</td><td class="num">'+pct(r.same,r.n)+'</td><td class="num">'+n(r.same)+" / "+n(r.n)+(r.failed?" ("+n(r.failed)+" failed)":"")+'</td>'+
      '<td class="num">$'+(r.perCallUsd||0).toFixed(4)+'</td><td class="num">$'+((u.usd||0)).toFixed(2)+'</td></tr>';
  }).join("");
  box.innerHTML='<div class="lc-admin-h"><h3>Agent (admins only)</h3><span class="ps-hint">Which Claude model reads this brand\'s calls. Off: the table still shows every row with the sheet\'s own Type.</span></div>'+
    '<div class="lc-admin-row"><label><span>Model</span><select class="ps-sel" id="agentSel"><option value="">Off</option>'+
    models.map(function(m){return '<option value="'+esc(m)+'"'+(st.agentModel===m?" selected":"")+'>'+esc(m)+'</option>';}).join("")+
    '</select></label><button type="button" class="pm-btn-ghost" id="agentSave">Save</button>'+
    '<span class="lc-sep"></span><label><span>Check</span><select class="ps-sel" id="evalModels"><option value="claude-sonnet-5-5,claude-haiku-5-5">Sonnet and Haiku</option>'+
    models.map(function(m){return '<option value="'+esc(m)+'">'+esc(m)+'</option>';}).join("")+'</select></label>'+
    '<label><span>Calls</span><select class="ps-sel" id="evalN"><option>30</option><option selected>60</option><option>100</option></select></label>'+
    '<button type="button" class="pm-btn-ghost" id="evalBtn"'+(ev.status==="running"?" disabled":"")+'>'+(ev.status==="running"?"Checking…":"Check against the team's Type")+'</button></div>'+
    '<div class="lc-admin-row"><label><span>Write into the sheet</span><select class="ps-sel" id="swOn"><option value="1"'+(sw.on!==false?" selected":"")+'>On</option><option value="0"'+(sw.on===false?" selected":"")+'>Off</option></select></label>'+
    '<label><span>For calls from</span><input type="date" class="ps-sel" id="swFrom" value="'+esc(sw.from||"")+'"></label><button type="button" class="pm-btn-ghost" id="swSave">Save</button></div>'+
    '<p class="ps-hint">The agent writes each call\'s Summary and Type into the sheet (Category follows by the sheet\'s own VLOOKUP) and fills down the sheet\'s formulas on a new row. '+
    'It never writes over a Type or a summary the team typed: a call the team typed is theirs. Needs the sheet shared as <b>Editor</b> with '+esc(sw.serviceAccount||"the platform\'s service account")+'.'+
    (last.error?'':(last.calls!=null?' Last write: '+n(last.written)+' calls written, '+n(last.formulas)+' formulas filled, '+n(last.typed)+' left to the team.':''))+'</p>'+
    (ev.status==="failed"||ev.status==="stalled"?'<p class="ps-hint lc-err">The last check did not finish'+(ev.error?": "+esc(ev.error):"")+'.</p>':"")+
    (rows?'<div class="ps-tscroll"><table class="ps-table sa-table lc-evt"><thead><tr><th>Model</th><th class="num">Same Type as the team</th><th class="num">Calls</th><th class="num">Per call</th><th class="num">This check</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
      '<p class="ps-hint">'+(ev.status==="running"?"Running…":"Checked "+when(ev.finishedAt))+'. The same random calls for every model, compared with the Type the team set in the sheet. Nothing is saved but this score.</p>':"");
  $("#agentSave").onclick=function(){
    var m=$("#agentSel").value, btn=this; btn.disabled=true;
    getJSON(API+"/agent",{method:"POST",body:JSON.stringify({brand:S.brand,model:m})}).then(function(){ loadStatus(false); })
      .catch(function(e){ notice(esc(e.message),"bad"); }).then(function(){btn.disabled=false;});
  };
  $("#swSave").onclick=function(){
    var btn=this; btn.disabled=true;
    getJSON(API+"/sheet-write",{method:"POST",body:JSON.stringify({brand:S.brand,on:$("#swOn").value==="1",from:$("#swFrom").value})}).then(function(){ loadStatus(false); })
      .catch(function(e){ notice(esc(e.message),"bad"); }).then(function(){btn.disabled=false;});
  };
  $("#evalBtn").onclick=function(){
    var btn=this; btn.disabled=true;
    getJSON(API+"/eval",{method:"POST",body:JSON.stringify({brand:S.brand,models:$("#evalModels").value.split(","),n:+$("#evalN").value})})
      .then(function(){ setTimeout(function(){loadStatus(false);},1500); }).catch(function(e){ notice(esc(e.message),"bad"); btn.disabled=false; });
  };
}

function drawHow(){
  if(!S.st) return;
  var st=S.st, lk=((st.sync||{}).lookups||{})[S.tab]||[];
  $("#how").innerHTML='<h3>How this works</h3>'+
    '<p>Columns A to AQ are Liine\'s, read from the brand\'s weekly sheet. The rest are worked out here the way the sheet does: '+
    '<b>Date_1</b> is the day, <b>WeekDay</b> the Monday of its week, <b>Month</b> as May-25, and <b>Category</b> looks the Type up in the table below.</p>'+
    (S.tab==="calls"?
      '<p><b>Transcript</b> is the call\'s transcript. Liine only shows it behind a login, so for now it is the one pasted into the sheet\'s Transcript column; '+
      'once Liine adds the transcript to its own export it is taken from there. <b>Summary</b> is written by Claude from the transcript with the team\'s prompt '+
      '('+(st.promptFromSheet?"read from the sheet's Prompt tab":"the copy saved on 30 Nov 2026")+'), and <b>Type</b> is set by Claude from it, the way the team set it by hand. '+
      'A call with no transcript keeps the sheet\'s Type (or Liine\'s outcome, Unknown when there is none). A call is read again only when its transcript or outcome changes.</p>':
      '<p>Form fills have no transcript. <b>Type</b> is Liine\'s outcome (Unknown when there is none) unless the team typed another one in the sheet; '+
      '<b>Vlookup</b> is the lead\'s email when it is in the sheet\'s Email list, #N/A otherwise.</p>')+
    '<p>Once the team pastes a transcript, the rest is the agent\'s: every hour it reads each brand\'s sheet again if it changed, reads the new calls and '+
    'writes their <b>Summary</b> and <b>Type</b> back into the sheet (Category follows from the sheet\'s own formula, and a new row gets the sheet\'s formulas filled down). '+
    'A Type or summary the team typed is never written over, and a call the team re-types becomes theirs. <b>Refresh</b> does it all now. Nothing is written to Liine. '+
    'The Excel file has every column A to BA with the sheet\'s headers, the lookup table in AZ:BA, and the full transcript.</p>'+
    (lk.length?'<div class="lc-lk">'+lk.map(function(p){return '<span><b>'+esc(p[0])+'</b> → '+esc(p[1])+'</span>';}).join("")+'</div>':"");
}

// ── the table ─────────────────────────────────────────────────────────────────────────────────────────────────

function loadRows(){
  if(!S.brand||!S.st||S.st.notConnected) return;
  var my=++S.seq;
  $("#tableWrap").classList.add("loading");
  getJSON(API+"/rows?"+params({page:S.page,size:S.size,sort:$("#fSort").value}).toString()).then(function(d){
    if(my!==S.seq) return;
    S.data=d; drawTable();
  }).catch(function(e){ if(my===S.seq) $("#tableWrap").innerHTML='<p class="lc-empty">'+esc(e.message)+'</p>'; })
    .then(function(){ if(my===S.seq) $("#tableWrap").classList.remove("loading"); });
}

function typeCls(t){ return "t-"+String(t||"").toLowerCase().replace(/[^a-z]+/g,"-"); }

function cell(i,v,r){
  v=v==null?"":String(v);
  if(i===team("transcript")&&S.tab==="calls"){
    if(r.transcriptChars) return '<td class="lc-tx"><button type="button" class="lc-open" data-key="'+esc(r.key)+'">Read ('+n(r.transcriptChars)+' chars)</button></td>';
    return '<td class="lc-dim">'+esc(v)+'</td>';
  }
  if(i===team("summary")&&S.tab==="calls"){
    if(r.waiting){
      var note=r.error?'<span class="lc-err" title="'+esc(r.error)+'">The agent could not read this call</span>':'<span class="lc-tag">Waiting for the agent</span>';
      return '<td class="lc-sum">'+(v?'<div>'+esc(v)+'</div><span class="lc-was">The sheet\'s summary. </span>':"")+note+'</td>';
    }
    return '<td class="lc-sum"><div>'+esc(v)+'</div></td>';
  }
  if(i===team("type")) return '<td><span class="lc-type '+typeCls(v)+'">'+esc(v)+'</span>'+(S.tab==="calls"&&r.teamType&&r.teamType.toLowerCase()!==v.toLowerCase()&&!r.waiting?'<span class="lc-was" title="The Type in the sheet">sheet: '+esc(r.teamType)+'</span>':"")+'</td>';
  if(i===C.link&&/^https?:\/\//.test(v)) return '<td><a href="'+esc(v)+'" target="_blank" rel="noopener noreferrer" title="Opens the call in Liine (needs a Liine login)">Open in Liine</a></td>';
  return '<td'+(WIDE[i]?' class="lc-wide"':"")+(v.length>28?' title="'+esc(v.slice(0,500))+'"':"")+'>'+esc(v)+'</td>';
}

function drawTable(){
  var d=S.data, head=(S.st.headers||{})[S.tab]||[];
  var from=d.total?(d.page-1)*d.size+1:0, to=Math.min(d.total,d.page*d.size), pages=Math.max(1,Math.ceil(d.total/d.size));
  $("#rowsNote").textContent=d.total?("Rows "+n(from)+" to "+n(to)+" of "+n(d.total)):"No rows match";
  $("#pageNote").textContent="Page "+n(d.page)+" of "+n(pages);
  $("#prevBtn").disabled=d.page<=1; $("#nextBtn").disabled=d.page>=pages;
  if(!d.rows.length){ $("#tableWrap").innerHTML='<p class="lc-empty">No rows match these filters.</p>'; return; }
  var th1="", th2="", cols=shown();
  cols.forEach(function(i){ th1+='<th class="lc-l">'+letter(i)+'</th>'; th2+='<th>'+esc(head[i])+'</th>'; });
  $("#tableWrap").innerHTML='<table class="lc-table"><thead><tr>'+th1+'</tr><tr>'+th2+'</tr></thead><tbody>'+
    d.rows.map(function(r){
      var tds=""; cols.forEach(function(i){ tds+=cell(i,r.cells[i],r); });
      return '<tr data-key="'+esc(r.key)+'">'+tds+'</tr>';
    }).join("")+'</tbody></table>';
}

function openRow(key){
  getJSON(API+"/row?"+new URLSearchParams({brand:S.brand,tab:S.tab,key:key}).toString()).then(function(r){
    var c=r.cells, hd=head(), at=function(n){ var i=team(n); return i>=0?c[i]:""; };
    $("#drawerTitle").textContent=(c[C.name]||c[C.phone]||c[C.id])+" · "+c[C.date]+" "+c[C.time];
    var meta=[[C.ctype],[C.itype],[C.outcome],[C.rnb],[15],[17],[20],[22],[34]].map(function(x){
      var i=x[0]; return c[i]?'<div><span>'+esc(hd[i])+'</span><b>'+esc(c[i])+'</b></div>':"";
    }).join("");
    var body='<div class="lc-dmeta"><div><span>Type</span><b><span class="lc-type '+typeCls(at("type"))+'">'+esc(at("type"))+'</span></b></div><div><span>Category</span><b>'+esc(at("category"))+'</b></div>'+meta+'</div>';
    if(S.tab==="calls"){
      body+='<h4>Summary'+(r.aiModel?' <small>by '+esc(r.aiModel)+(r.aiAt?", "+when(r.aiAt):"")+'</small>':"")+'</h4>'+
        (r.waiting?(at("summary")?'<p class="lc-sumfull">'+esc(at("summary"))+'</p><p class="lc-dim">This is the summary in the sheet.</p>':"")+
          '<p class="lc-dim">'+(r.error?"The agent could not read this call: "+esc(r.error):"Waiting for the agent.")+'</p>':'<p class="lc-sumfull">'+esc(at("summary"))+'</p>')+
        (r.teamType&&r.teamType.toLowerCase()!==String(at("type")).toLowerCase()&&!r.waiting?'<p class="lc-dim">The sheet has this call as <b>'+esc(r.teamType)+'</b>.</p>':"")+
        '<h4>Transcript</h4><pre class="lc-pre">'+esc(at("transcript"))+'</pre>';
    } else {
      if(team("vlookup")>=0) body+='<h4>Vlookup</h4><p>'+esc(at("vlookup"))+'</p>';
    }
    if(/^https?:\/\//.test(c[C.link]||"")) body+='<p><a href="'+esc(c[C.link])+'" target="_blank" rel="noopener noreferrer">Open this call in Liine</a> (needs a Liine login)</p>';
    $("#drawerBody").innerHTML=body;
    // The site's top bar sits above this page's layer: start the drawer just below it.
    var bar=document.querySelector(".topbar"), top=bar&&bar.getBoundingClientRect?Math.max(0,Math.round(bar.getBoundingClientRect().bottom)):0;
    var panel=document.querySelector(".lc-drawer-p"); if(panel&&panel.style) panel.style.top=top+"px";
    $("#drawer").hidden=false; document.body.classList.add("lc-noscroll");
    $("#drawer [data-close]").focus();
  }).catch(function(e){ notice(esc(e.message),"bad"); });
}
function closeDrawer(){ $("#drawer").hidden=true; document.body.classList.remove("lc-noscroll"); }

// ── wiring ────────────────────────────────────────────────────────────────────────────────────────────────────

function refilter(){ S.page=1; loadRows(); }
function setTab(t){
  S.tab=t; S.page=1; S.data=null;
  Array.prototype.forEach.call(document.querySelectorAll(".lc-seg button"),function(b){
    var on=b.getAttribute("data-tab")===t; b.classList.toggle("on",on); b.setAttribute("aria-selected",on?"true":"false");
  });
  ["#fType","#fCat","#fMonth","#fItype","#fState"].forEach(function(s){ $(s).value=""; });
  drawFacets(); drawHow(); loadRows();
}

function init(){
  var q=new URLSearchParams(location.search);
  S.brand=(q.get("brand")||"").toLowerCase();
  if(q.get("tab")==="forms") S.tab="forms";
  $("#brandSel").addEventListener("change",function(){
    S.brand=this.value; S.page=1; S.data=null; S.refreshed=false; S.st&&(S.st.notConnected=false);
    history.replaceState(null,"","?brand="+encodeURIComponent(S.brand));
    $("#tableWrap").innerHTML=""; loadStatus(false);
  });
  Array.prototype.forEach.call(document.querySelectorAll(".lc-seg button"),function(b){
    b.addEventListener("click",function(){ setTab(b.getAttribute("data-tab")); });
  });
  ["#fMonth","#fType","#fCat","#fItype","#fState","#fSort"].forEach(function(s){ $(s).addEventListener("change",refilter); });
  try{ S.cols=localStorage.getItem("lcCols")==="key"?"key":"all"; }catch(e){}
  $("#fCols").value=S.cols;
  $("#fCols").addEventListener("change",function(){ S.cols=this.value; try{localStorage.setItem("lcCols",S.cols);}catch(e){} if(S.data) drawTable(); });
  $("#fQ").addEventListener("input",function(){ clearTimeout(S.qTimer); S.qTimer=setTimeout(refilter,350); });
  $("#prevBtn").addEventListener("click",function(){ if(S.page>1){S.page--;loadRows();} });
  $("#nextBtn").addEventListener("click",function(){ S.page++; loadRows(); });
  $("#syncBtn").addEventListener("click",function(){
    var btn=this; btn.disabled=true; S.refreshed=false;
    live("Step 1 of 3: reading the sheet…",true);
    getJSON(API+"/sync",{method:"POST",body:JSON.stringify({brand:S.brand})}).then(function(r){
      S.refreshed=true;                                   // a refresh already running (the hourly one) is followed the same way
      if(r.note) notice(esc(r.note)); setTimeout(function(){loadStatus(false);},800);
    }).catch(function(e){ notice(esc(e.message),"bad"); btn.disabled=false; });
  });
  var menu=$("#exportMenu"), eb=$("#exportBtn");
  eb.addEventListener("click",function(e){ e.stopPropagation(); menu.hidden=!menu.hidden; eb.setAttribute("aria-expanded",menu.hidden?"false":"true"); });
  document.addEventListener("click",function(){ menu.hidden=true; eb.setAttribute("aria-expanded","false"); });
  $("#exportView").addEventListener("click",function(e){ e.preventDefault(); location.href=API+"/export?"+params({sort:$("#fSort").value}).toString(); });
  $("#exportAll").addEventListener("click",function(e){ e.preventDefault(); location.href=API+"/export?"+new URLSearchParams({brand:S.brand,scope:"both"}).toString(); });
  $("#tableWrap").addEventListener("click",function(e){
    var b=e.target.closest(".lc-open"); if(b){ openRow(b.getAttribute("data-key")); return; }
    var sum=e.target.closest(".lc-sum"); if(sum){ var tr=sum.closest("tr"); if(tr) openRow(tr.getAttribute("data-key")); }
  });
  $("#drawer").addEventListener("click",function(e){ if(e.target.getAttribute("data-close")) closeDrawer(); });
  document.addEventListener("keydown",function(e){ if(e.key==="Escape"&&!$("#drawer").hidden) closeDrawer(); });
  if(S.tab==="forms") setTab("forms");
  loadStatus(true);
}
document.addEventListener("DOMContentLoaded",init);
})();

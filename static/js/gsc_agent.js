/* Google Search Console Agent and Google Analytics Agent (SEO + AEO hub).
 *
 * The same chat as the Client Feedback Agent (static/js/client_feedback_agent.js): a question starts a background job (POST .../chat),
 * this page polls the job and shows each read as the server records it, then the answer. There is no client or timeframe picker:
 * the question carries its own dates, and the agent finds the newest day with data itself.
 *
 * What differs for the Analytics page comes from window.CHAT_AGENT (static/js/ga4_agent.js, loaded first); without it this is the
 * Search Console page.
 */
(function(){
"use strict";

var CFG = window.CHAT_AGENT || {};
var API = CFG.api || "/p2/paid-marketing/api/gsc", NAME = CFG.name || "Google Search Console Agent";
var stream = document.getElementById("stream"), welcome = document.getElementById("welcome");
var input = document.getElementById("input"), sendBtn = document.getElementById("sendBtn");
var turns = [], busy = false;

function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})}

var STARTERS = CFG.starters || [
  "How many web clicks did the site get in the last 28 days?",
  "Show daily clicks for the last 28 days and point out any drop",
  "Which queries lost the most clicks in the last 14 days compared with the 14 before?",
  "Which pages bring the most clicks, and how much of it is mobile?",
  "Give me an Excel report of the top 500 queries for the last 28 days"
];
document.getElementById("starters").innerHTML = STARTERS.map(function(q,i){
  return '<button type="button" class="cf-starter" style="animation-delay:'+(i*60)+'ms"><span class="src"><span class="ico cf-sheet">⌕</span>'+esc(CFG.source||"Search Console")+'</span>'+
    '<span class="q">'+esc(q)+'</span><span class="go">Ask →</span></button>';
}).join("");
document.getElementById("starters").addEventListener("click",function(e){
  var b=e.target.closest(".cf-starter"); if(b) send(b.querySelector(".q").textContent);
});

/* Markdown subset: escape first, then **bold**, `code`, bullets, headings, and pipe tables. */
function md(text){
  var lines=esc(text).split("\n"), out=[], list=false, para=[], table=[];
  /* Only a link to one of this agent's own report files becomes a link; any other [text](url) stays plain text. */
  function inline(s){return s.replace(/\[([^\]]{1,120})\]\((\/p2\/paid-marketing\/api\/gsc\/reports\/[0-9a-f]{32})\)/g,'<a class="cf-dl" href="$2" download>&#8681; $1</a>')
    .replace(/\*\*(.+?)\*\*/g,"<strong>$1</strong>").replace(/`([^`]+)`/g,"<code>$1</code>")}
  function flush(){ if(para.length){out.push("<p>"+inline(para.join(" "))+"</p>");para=[];} }
  function flushTable(){
    if(!table.length) return;
    var rows=table.filter(function(r){return !/^[\s|:\-]+$/.test(r)});
    var html="<div class=\"cf-tablewrap\"><table>";
    rows.forEach(function(r,i){
      var cells=r.replace(/^\||\|$/g,"").split("|").map(function(c){return inline(c.trim())});
      html+="<tr>"+cells.map(function(c){return i===0?"<th>"+c+"</th>":"<td>"+c+"</td>"}).join("")+"</tr>";
    });
    out.push(html+"</table></div>"); table=[];
  }
  lines.forEach(function(l){
    var t=l.trim(), b=/^[-*•]\s+(.*)$/.exec(t), h=/^#{1,4}\s+(.*)$/.exec(t), n=/^\d+[.)]\s+(.*)$/.exec(t), isTable=/^\|.*\|$/.test(t);
    if(isTable){ flush(); if(list){out.push("</ul>");list=false;} table.push(t); return; }
    flushTable();
    if(b||n){ flush(); if(!list){out.push("<ul>");list=true;} out.push("<li>"+inline((b||n)[1])+"</li>"); return; }
    if(list){out.push("</ul>");list=false;}
    if(h){ flush(); out.push("<h4>"+inline(h[1])+"</h4>"); return; }
    if(!t){ flush(); return; }
    para.push(t);
  });
  flush(); flushTable(); if(list) out.push("</ul>");
  return out.join("");
}

function scrollEnd(){ stream.scrollTop = stream.scrollHeight; }

function addUser(text){
  welcome.style.display="none";
  var row=document.createElement("div"); row.className="cf-msg user";
  row.innerHTML='<div class="cf-ucol"><div class="cf-bubble"></div></div>';
  row.querySelector(".cf-bubble").textContent=text;
  stream.appendChild(row); scrollEnd();
}

function startTurn(){
  var wrap=document.createElement("div");
  wrap.innerHTML='<div class="cf-trace"></div><div class="cf-thinking"></div>';
  stream.appendChild(wrap); scrollEnd();
  var thinking=wrap.querySelector(".cf-thinking"), trace=wrap.querySelector(".cf-trace"), orb=null;
  thinking.innerHTML='<span class="pm-panel-s">Thinking…</span>';
  import("/static/js/thinking-orb.js").then(function(m){
    if(thinking.isConnected) orb=m.mountThinkingOrb(thinking,{state:"searching",size:20,layout:"row",
      labels:["Reading the question…","Deciding what to read…"]});
  }).catch(function(){});
  var shown=0;
  return {
    steps:function(steps){
      for(;shown<steps.length;shown++){
        var s=steps[shown], kind=s.kind==="warn"?"warn":(s.kind==="note"?"note":"sheet");
        var el=document.createElement("div"); el.className="cf-step "+kind;
        el.innerHTML='<span class="ico">'+(s.kind==="warn"?"!":"⌕")+'</span><span>'+esc(s.label)+'</span>';
        trace.appendChild(el);
        if(orb&&s.kind==="tool") orb.setState("searching", s.label+"…");
      }
      scrollEnd();
    },
    done:function(answer, tools, secs){
      if(orb){orb.destroy();orb=null;}
      thinking.remove();
      trace.querySelectorAll(".cf-step:not(.warn)").forEach(function(e){e.insertAdjacentHTML("beforeend",'<span class="tick">✓</span>')});
      var row=document.createElement("div"); row.className="cf-msg bot";
      row.innerHTML='<div class="cf-av">'+(CFG.avatar||"SC")+'</div><div class="cf-bubble">'+md(answer||"(No answer came back.)")+
        '<div class="cf-actions"><button type="button" class="cf-copy">Copy</button>'+(secs?'<span>Answered in '+secs+'s</span>':'')+'</div></div>';
      row.querySelector(".cf-copy").addEventListener("click",function(ev){
        var b=ev.currentTarget;
        (navigator.clipboard?navigator.clipboard.writeText(answer||""):Promise.reject()).then(function(){b.textContent="Copied";setTimeout(function(){b.textContent="Copy"},1400)}).catch(function(){});
      });
      wrap.appendChild(row);
      scrollEnd();
    },
    fail:function(msg){
      if(orb){orb.destroy();orb=null;}
      thinking.remove();
      var e=document.createElement("div"); e.className="cf-error"; e.textContent=msg;
      wrap.appendChild(e); scrollEnd();
    }
  };
}

function api(path, opts){
  return fetch(API+path, Object.assign({credentials:"same-origin"}, opts||{})).then(function(r){
    return r.json().catch(function(){return {}}).then(function(j){
      if(!r.ok) throw new Error(j.error || ("The server answered "+r.status));
      return j;
    });
  });
}

function send(text){
  text=(text||"").trim();
  if(!text||busy) return;
  busy=true; sendBtn.disabled=true;
  addUser(text);
  var history=turns.slice();
  input.value=""; grow();
  var turn=startTurn(), t0=Date.now();
  api("/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({message:text,history:history})})
  .then(function(j){
    return new Promise(function(resolve,reject){
      var delay=1200, fails=0;
      (function poll(){
        api("/jobs/"+j.job_id).then(function(job){
          fails=0;
          turn.steps(job.steps||[]);
          if(job.status==="running"){ setTimeout(poll, delay); delay=Math.min(2500,delay+200); return; }
          if(job.status==="failed") return reject(new Error(job.error||"The question failed."));
          resolve(job);
        }).catch(function(e){
          console.warn(NAME+": poll", e);
          if(++fails>=6) return reject(new Error("Lost touch with the server while the question was running. Reload the page and ask again."));
          setTimeout(poll, 4000);
        });
      })();
    });
  })
  .then(function(job){
    turns.push({role:"user",content:text},{role:"assistant",content:job.answer||""});
    turn.done(job.answer, job.tools, Math.round((Date.now()-t0)/1000));
  })
  .catch(function(e){ turn.fail(e.message||"Something went wrong answering that."); })
  .then(function(){ busy=false; sendBtn.disabled=false; input.focus(); });
}

function grow(){ input.style.height="auto"; input.style.height=Math.min(input.scrollHeight,160)+"px"; }
input.addEventListener("input",grow);
input.addEventListener("keydown",function(e){ if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();send(input.value);} });
sendBtn.addEventListener("click",function(){send(input.value)});

/* Source chip: whether Search Console is set up, and the properties it can read. */
var STATE=null;
function paintSources(st){
  STATE=st;
  var cls="off", label="Not set up";
  if(CFG.chip){ var c=CFG.chip(st); cls=c[0]; label=c[1]; }
  else if(st.state==="connected"){cls="on";label="Search Console";}
  else if(st.state==="no_properties"){cls="bad";label="No properties";}
  else if(st.state==="error"){cls="bad";label="Unavailable";}
  document.getElementById("sources").innerHTML='<button type="button" class="cf-src-chip '+cls+'" title="'+esc(label)+'"><span class="b"></span>'+esc(label)+'</button>';
  var pop=document.getElementById("srcPop"); if(!pop.hidden) paintPop();
}
function paintPop(){
  var s=STATE||{}, body;
  if(CFG.popover){ document.getElementById("srcPop").innerHTML=CFG.popover(s,esc); return; }
  if(s.state==="connected"){
    body='<div class="cf-src"><span class="lg google">G</span><span><span class="nm">Search Console</span><br><span class="st ok">Connected</span><br>'+
      (s.sites||[]).map(function(x){return '<span class="st">'+esc(x.siteUrl)+' · '+esc(x.permissionLevel.replace("site","").replace("User"," user"))+'</span>'}).join("<br>")+'</span></div>';
  } else if(s.state==="no_properties"){
    body='<p class="cf-pop-note">The connected Google account sees no Search Console properties. Add it under Settings, Users and permissions in Search Console.</p>';
  } else if(s.state==="error"){
    body='<p class="cf-pop-note">'+esc(s.detail||"Search Console could not be read.")+'</p>';
  } else {
    body='<p class="cf-pop-note">Not set up on the server yet: it needs GSC_REFRESH_TOKEN, issued with the webmasters.readonly scope.</p>';
  }
  if(s.configured&&!s.configured.anthropic) body+='<p class="cf-pop-note">The model key is missing on the server.</p>';
  document.getElementById("srcPop").innerHTML=body+'<p class="cf-pop-note">One shared read-only Google account, set on the server. Up to 10 rounds of reading per question.</p>';
}
document.getElementById("sources").addEventListener("click",function(e){
  if(!e.target.closest(".cf-src-chip")||!STATE) return;
  var pop=document.getElementById("srcPop"); pop.hidden=!pop.hidden; if(!pop.hidden) paintPop();
});
document.addEventListener("click",function(e){
  var pop=document.getElementById("srcPop");
  if(!pop.hidden&&!e.target.closest(".cf-srcs-wrap")) pop.hidden=true;
});
api("/status").then(paintSources).catch(function(e){
  document.getElementById("sources").innerHTML='<span class="cf-src-chip bad"><span class="b"></span>Could not check: '+esc(e.message)+'</span>';
});

import("/static/js/thinking-orb.js").then(function(m){
  var h=document.getElementById("helloOrb"); if(h&&welcome.style.display!=="none") m.mountThinkingOrb(h,{state:"breathing",size:64,layout:"column"});
}).catch(function(){});
})();

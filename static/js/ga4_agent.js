/* Google Analytics Agent (SEO + AEO hub): what is its own on the shared chat page script (static/js/gsc_agent.js, loaded after this).
 * An admin connects one Google account from the "Reads from" box; everyone's questions read with it.
 */
(function(){
"use strict";
var API="/p2/paid-marketing/api/ga4";
var LINE={
  not_connected:["off","Not connected"], connected:["on","Google Analytics"], no_properties:["bad","No properties"], error:["bad","Unavailable"]
};
window.CHAT_AGENT={
  api:API, name:"Google Analytics Agent", source:"Google Analytics", avatar:"GA",
  starters:[
    "How many sessions and key events did we get in the last 28 days, by channel?",
    "Which landing pages lost the most organic sessions compared with the 28 days before?",
    "How much traffic do ChatGPT, Perplexity and other AI assistants send us?",
    "Show daily organic sessions for the last 28 days and point out any drop",
    "Give me an Excel report of the top 500 landing pages with sessions and key events for the last 28 days"
  ],
  chip:function(s){return LINE[s.state]||["off","Not set up"]},
  popover:function(s,esc){
    var props=s.properties||[], line, act="", list="";
    if(s.state==="connected"){
      line='<span class="st ok">Connected · '+props.length+(props.length===1?" property":" properties")+(s.connectedBy?' · by '+esc(s.connectedBy.split("@")[0]):'')+'</span>';
      list='<div class="cf-src-list">'+props.map(function(p){return '<div class="st">'+esc(p.name)+' · '+esc(p.id)+'</div>'}).join("")+'</div>';
    }
    else if(s.state==="not_connected") line='<span class="st">Not connected yet'+(s.isAdmin?'':'. Ask an admin to connect it.')+'</span>';
    else if(s.state==="no_properties") line='<span class="st">The connected account sees no Analytics properties. Give it the Viewer role under Admin, Property access management.</span>';
    else if(s.state==="error"){
      /* Google's message for an API that is switched off carries the address of the page that switches it on: shown as a link. */
      var on=/https:\/\/console\.(?:developers|cloud)\.google\.com\/[^\s"'<>]+/.exec(s.detail||"");
      line='<span class="st">'+esc(s.detail||"Google Analytics could not be read.")+'</span>'+
        (on?'<br><a class="cf-src-fix" href="'+esc(on[0])+'" target="_blank" rel="noopener">Open the page that switches it on</a>':'');
    }
    else line='<span class="st">The Google sign-in client is not set on the server yet.</span>';
    if(s.isAdmin&&s.state&&s.state!=="not_configured"){
      act='<a class="pm-btn-ghost" href="'+API+'/connect">'+(s.state==="not_connected"?"Connect":"Reconnect")+'</a>';
      if(s.connectedBy) act+=' <button class="pm-btn-ghost" type="button" data-ga4-off>Disconnect</button>';
    }
    return '<div class="cf-src"><span class="lg google">GA</span><span><span class="nm">Google Analytics</span><br>'+line+'</span></div>'+
      (act?'<div class="cf-src-acts">'+act+'</div>':'')+list+
      (s.configured&&!s.configured.anthropic?'<p class="cf-pop-note">The model key is missing on the server.</p>':'')+
      '<p class="cf-pop-note">One shared Google account, read only, connected by an admin. Everyone at Position2 can ask about every property it sees.</p>';
  }
};
document.getElementById("srcPop").addEventListener("click",function(e){
  if(!e.target.closest("[data-ga4-off]")) return;
  if(!confirm("Disconnect Google Analytics? Nobody can ask this agent anything until an admin connects it again.")) return;
  fetch(API+"/disconnect",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:"{}"}).then(function(r){
    if(!r.ok) throw new Error("the server answered "+r.status);
    location.href=location.pathname;
  }).catch(function(err){alert("Could not disconnect: "+err.message)});
});
/* Back from Google's sign-in with a problem: ?error=... */
var why=new URLSearchParams(location.search).get("error");
if(why){ var b=document.getElementById("connectError"); b.textContent=why; b.hidden=false; }
if(location.search) history.replaceState(null,"",location.pathname);
})();

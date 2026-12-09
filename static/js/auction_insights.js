/* Auction Insights (Paid Marketing Agents).
 *
 * Upload the Auction insights download from Google Ads (and optionally an earlier one). Every change of a filter sends the file(s) and the filters to
 * /api/auction/analyse (tracker/paid_auction.py), which reads the file, applies the filters and works out the flags and findings. This page only draws.
 */
(function(){
"use strict";
var API = "/p2/paid-marketing/api/auction";
var $ = function(s){return document.querySelector(s)};
var esc = function(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})};
function pct(v,approx){return v==null?"–":(approx?"~":"")+Math.round(v*100)+"%";}
function setMsg(t,kind){$("#msg").innerHTML=t?'<div class="'+(kind||"pm-err")+'">'+esc(t)+'</div>':"";}

var S = {spec:null, vals:{}, out:null, seq:0, timer:null, built:false};
var DEFAULTS = {groupBy:"domain", sort:"overlap", direction:"desc", limit:25, you:true};
var PICKS = {device:1, network:1};

fetch(API+"/filters",{credentials:"same-origin"}).then(function(r){return r.json();}).then(function(j){S.spec=j; S.vals=Object.assign({},DEFAULTS);}).catch(function(){setMsg("The filter list could not be read. Reload the page.");});

/* ── Filter bar, built once from the server's list and the values the file holds ── */
function buildFilters(options){
  var spec=S.spec, h="";
  spec.filters.forEach(function(f){
    var id="f_"+f.key, v=S.vals[f.key], help=f.help?'<span class="h">'+esc(f.help)+'</span>':"";
    if(f.kind==="bool") h+='<label class="chk"><input type="checkbox" id="'+id+'"'+(v?" checked":"")+'><span>'+esc(f.label)+'</span></label>';
    else if(f.kind==="percent") h+='<label>'+esc(f.label)+' (%)<input type="number" id="'+id+'" min="0" max="100" step="1" value="'+esc(v==null?"":v)+'">'+help+'</label>';
    else if(f.kind==="pick"){
      var vals=options[f.key]||[];
      h+='<label>'+esc(f.label)+'<select id="'+id+'"><option value="">'+(vals.length?"Any":"Not in this file")+'</option>'+vals.map(function(x){return '<option>'+esc(x)+'</option>';}).join("")+'</select>'+help+'</label>';
    }else if(f.kind==="choice"){
      var opts=f.key==="groupBy"?spec.groups.map(function(g){return [g.key,g.label];}):f.key==="sort"?spec.sorts.map(function(g){return [g.key,g.label];}):
        f.key==="direction"?[["desc","Highest first"],["asc","Lowest first"]]:spec.limits.map(function(n){return [n,n?"Top "+n:"All rows"];});
      h+='<label>'+esc(f.label)+'<select id="'+id+'">'+opts.map(function(o){return '<option value="'+esc(o[0])+'"'+(String(v)===String(o[0])?" selected":"")+'>'+esc(o[1])+'</option>';}).join("")+'</select>'+help+'</label>';
    }else h+='<label>'+esc(f.label)+'<input type="text" id="'+id+'" value="'+esc(v||"")+'" autocomplete="off">'+help+'</label>';
  });
  $("#filters").innerHTML=h; S.built=true;
  spec.filters.forEach(function(f){
    var el=$("#f_"+f.key); if(!el) return;
    var ev=f.kind==="bool"||f.kind==="choice"||f.kind==="pick"?"onchange":"oninput";
    el[ev]=function(){
      S.vals[f.key]=f.kind==="bool"?el.checked:el.value;
      schedule(f.kind==="bool"||f.kind==="choice"||f.kind==="pick"?0:350);
    };
  });
}
$("#resetBtn").onclick=function(){S.vals=Object.assign({},DEFAULTS); S.built=false; run();};

/* ── Run ── */
function filtersPayload(){
  var o={}; Object.keys(S.vals).forEach(function(k){var v=S.vals[k]; if(v===""||v==null||v===false) return; o[k]=(PICKS[k]?[v]:v);}); o.you=!!S.vals.you; return o;
}
function schedule(ms){clearTimeout(S.timer); S.timer=setTimeout(run,ms);}
function readB64(file){
  return new Promise(function(res,rej){
    var fr=new FileReader();
    fr.onload=function(){var b=new Uint8Array(fr.result),s="",i;for(i=0;i<b.length;i+=8192) s+=String.fromCharCode.apply(null,b.subarray(i,i+8192)); res({name:file.name,data:btoa(s)});};
    fr.onerror=function(){rej(new Error("read"));};
    fr.readAsArrayBuffer(file);
  });
}
var cache={key:"",body:null};
function bodyFor(cur,pr){
  var key=[cur.name,cur.size,cur.lastModified,pr?pr.name+pr.size+pr.lastModified:""].join("|");
  if(cache.key===key) return Promise.resolve(cache.body);
  return Promise.all([readB64(cur),pr?readB64(pr):Promise.resolve(null)]).then(function(r){cache={key:key,body:{file:r[0],prior:r[1]}};return cache.body;});
}
function run(){
  var cur=$("#fileCur").files[0];
  if(!cur){return;}
  var seq=++S.seq, pr=$("#filePrior").files[0];
  bodyFor(cur,pr).then(function(b){
    var payload={file:b.file,filters:filtersPayload()}; if(b.prior) payload.prior=b.prior;
    return fetch(API+"/analyse",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload),credentials:"same-origin"});
  }).then(function(r){
    return r.json().catch(function(){return {};}).then(function(j){return {ok:r.ok,j:j};});
  }).then(function(r){
    if(seq!==S.seq) return;
    if(!r.ok){setMsg((r.j&&r.j.error)||"The file could not be read."); return;}
    setMsg(""); S.out=r.j;
    if(!S.built&&S.spec){$("#filterCard").hidden=false; buildFilters(r.j.file.options||{});}
    paint();
  }).catch(function(){if(seq===S.seq) setMsg("The server could not be reached. Try again.");});
}
$("#fileCur").onchange=function(){S.built=false; S.vals=Object.assign({},DEFAULTS); run();};
$("#filePrior").onchange=function(){run();};

/* ── Draw ── */
function paint(){
  var o=S.out, g=o.groupBy, hasG=g!=="domain";
  $("#out").hidden=false;
  $("#fileNote").textContent=o.file.name+" · "+o.file.rows+" rows"+(o.file.title?" · "+o.file.title:"")+(o.prior?" · compared with "+o.prior.name:"")+(o.file.dims.length?" · segmented by "+o.file.dims.join(", "):"");
  var ours=o.ours||{}, top=o.rows[0];
  var tiles=[["Competitors shown",o.matching,"after the filters"],["Our impression share",pct(ours.imprShare),"on this cut"],
    ["Outranking us",o.rows.filter(function(r){return r.flags.indexOf("outranks us")>=0;}).length,"in the table"],
    ["Closest rival",top?top.domain:"–",top?"overlap "+pct(top.overlap):""]];
  if(o.hasPrior) tiles.push(["New competitors",o.rows.filter(function(r){return r.isNew;}).length,"not in the earlier file"]);
  $("#kpis").innerHTML=tiles.map(function(t){return '<div class="pd-kpi"><div class="k">'+esc(t[0])+'</div><div class="v">'+esc(t[1])+'</div><div class="s">'+esc(t[2])+'</div></div>';}).join("");
  $("#findings").innerHTML=o.findings.length?o.findings.map(function(f){return '<div class="ai-f '+esc(f.level)+'">'+esc(f.text)+'</div>';}).join(""):'<p class="ai-how">Nothing stands out on this cut.</p>';
  var metric=[["imprShare","Impr. share"],["overlap","Overlap"],["positionAbove","Above us"],["topPage","Top of page"],["absTop","Abs. top"],["outranking","We outrank"]];
  var head='<th>'+(hasG?esc(labelOf(g))+'</th><th>Competitor':"Competitor")+'</th>'+metric.map(function(m){return '<th class="r">'+esc(m[1])+'</th>';}).join("")+(o.hasPrior?'<th class="r">Overlap change</th>':"")+'<th class="r">Rows</th>';
  var rows="";
  if(o.you&&o.you.n!=null) rows+='<tr class="you">'+(hasG?"<td></td>":"")+'<td>You</td>'+metric.map(function(m){return '<td class="r">'+pct(o.you[m[0]],o.you.approx)+'</td>';}).join("")+(o.hasPrior?"<td></td>":"")+'<td class="r">'+o.you.n+'</td></tr>';
  rows+=o.rows.map(function(r){
    var flags=r.flags.map(function(f){return '<span class="ai-flag '+(f==="outranks us"?"bad":"good")+'">'+esc(f)+'</span>';}).join("")+(r.isNew?'<span class="ai-flag new">new</span>':"");
    var chg=r.change==null?"":'<span class="ai-chg '+(r.change>0?"up":"down")+'">'+(r.change>0?"+":"")+Math.round(r.change*100)+" pts</span>";
    return '<tr>'+(hasG?'<td>'+esc(r.group)+'</td>':"")+'<td>'+esc(r.domain)+flags+'</td>'+metric.map(function(m){return '<td class="r">'+pct(r[m[0]],r.approx)+'</td>';}).join("")+(o.hasPrior?'<td class="r">'+chg+'</td>':"")+'<td class="r">'+r.n+'</td></tr>';
  }).join("");
  $("#tbl").innerHTML='<table><thead><tr>'+head+'</tr></thead><tbody>'+(rows||'<tr><td colspan="9">No competitor matches these filters.</td></tr>')+'</tbody></table>';
  $("#tblTitle").textContent=hasG?"Competitors by "+labelOf(g).toLowerCase():"Competitors";
  $("#tblNote").textContent=o.matching>o.rows.length?"Showing "+o.rows.length+" of "+o.matching:o.matching+" shown";
}
function labelOf(k){var f=S.spec.groups.filter(function(g){return g.key===k;})[0]; return f?f.label:k;}
function csvCell(v){v=String(v==null?"":v);return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;}
$("#csvBtn").onclick=function(){
  var o=S.out; if(!o) return;
  var head=["Group","Competitor","Impression share","Overlap rate","Position above rate","Top of page rate","Abs. top of page rate","Outranking share","Flags","Rows"];
  var lines=[head].concat(o.rows.map(function(r){return [r.group||"",r.domain,r.imprShare,r.overlap,r.positionAbove,r.topPage,r.absTop,r.outranking,r.flags.join("; "),r.n];}));
  var blob=new Blob(["﻿"+lines.map(function(l){return l.map(csvCell).join(",");}).join("\r\n")],{type:"text/csv"});
  var a=document.createElement("a"); a.href=URL.createObjectURL(blob); a.download="auction-insights.csv"; document.body.appendChild(a); a.click(); a.remove();
};
})();

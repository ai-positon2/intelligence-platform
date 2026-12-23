/* Charts of the client performance dashboards in light mode. Their colours are written for the dark look,
   so P2Ink swaps each for its darker twin (any transparency kept), and P2OnTheme redraws on a switch. */
(function(){
  var INK={"#4ade80":"#16a34a","#5b9dff":"#2563eb","#fb923c":"#ea580c","#a78bfa":"#7c3aed","#facc15":"#ca8a04","#f87171":"#dc2626","#22d3ee":"#0891b2",
    "#f472b6":"#db2777","#94a3b8":"#64748b","#8d93b5":"#5a6488","#232846":"#dfe3ee","#1a1f3a":"#e6e9f2","#0d1020":"#ffffff"};
  function light(){return document.documentElement.getAttribute("data-theme")==="light";}
  function ink(v){
    if(typeof v==="string")return INK[v.slice(0,7).toLowerCase()]?INK[v.slice(0,7).toLowerCase()]+v.slice(7):v;
    if(Array.isArray(v))return v.map(ink);
    return v;
  }
  function walk(o){
    Object.keys(o).forEach(function(k){
      if(/color$/i.test(k))o[k]=ink(o[k]);
      else if(o[k]&&typeof o[k]==="object"&&k!=="data"&&k!=="labels")walk(o[k]);
    });
  }
  window.P2Ink=function(cfg){
    Chart.defaults.color=light()?"#5a6488":"#8d93b5";Chart.defaults.borderColor=light()?"#dfe3ee":"#232846";
    if(light()){(cfg.data.datasets||[]).forEach(walk);if(cfg.options)walk(cfg.options);}
    return cfg;
  };
  window.P2OnTheme=function(redraw){
    var was=light();
    new MutationObserver(function(){if(light()!==was){was=light();redraw();}}).observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]});
  };
})();

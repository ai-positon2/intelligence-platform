/* Charts of the client performance dashboards in light mode. Their colours are written for the dark look,
   so P2Ink swaps each for its darker twin (any transparency kept), and P2OnTheme redraws on a switch. */
(function(){
  /* INK: bars, slices and dots, clear and fresh on white. LINE: lines and their points, darker, so they show on top of the bars. */
  var INK={"#4ade80":"#27b26a","#5b9dff":"#5a93f5","#fb923c":"#f0843f","#a78bfa":"#9a7df0","#facc15":"#e6b325","#f87171":"#e25563","#22d3ee":"#2ab4cd",
    "#f472b6":"#e2639f","#94a3b8":"#b3bed0","#64748b":"#76839c","#8d93b5":"#5a6488","#232846":"#dfe3ee","#1a1f3a":"#e6e9f2","#0d1020":"#ffffff"};
  var LINE={"#4ade80":"#0f7a45","#5b9dff":"#1f5fd6","#fb923c":"#c2500f","#a78bfa":"#6d3fe0","#facc15":"#a16f06","#f87171":"#c02636","#22d3ee":"#0b7f97","#f472b6":"#bd2f74"};
  function light(){return document.documentElement.getAttribute("data-theme")==="light";}
  function ink(v,line){
    if(typeof v==="string"){var k=v.slice(0,7).toLowerCase(),c=(line&&LINE[k])||INK[k];return c?c+v.slice(7):v;}
    if(Array.isArray(v))return v.map(function(x){return ink(x,line);});
    return v;
  }
  function walk(o,line){
    Object.keys(o).forEach(function(k){
      if(/color$/i.test(k))o[k]=ink(o[k],line);
      else if(o[k]&&typeof o[k]==="object"&&k!=="data"&&k!=="labels")walk(o[k],line);
    });
  }
  window.P2Ink=function(cfg){
    Chart.defaults.color=light()?"#5a6488":"#8d93b5";Chart.defaults.borderColor=light()?"#dfe3ee":"#232846";
    if(light()){(cfg.data.datasets||[]).forEach(function(d){walk(d,(d.type||cfg.type)==="line");});if(cfg.options)walk(cfg.options);}
    return cfg;
  };
  window.P2OnTheme=function(redraw){
    var was=light();
    new MutationObserver(function(){if(light()!==was){was=light();redraw();}}).observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]});
  };
})();

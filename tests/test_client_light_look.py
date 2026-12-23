"""The light look of the client dashboards: the parts that can break without anyone seeing it in the dark one."""
import json
import os
import re
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_light_charts_keep_every_colour_apart_and_draw_lines_darker_than_bars():
    js = """
    global.window = {}; global.Chart = {defaults: {}};
    var theme = "light";
    global.document = {documentElement: {getAttribute: function(){ return theme; }}};
    eval(require("fs").readFileSync(process.argv[1], "utf8"));
    var DARK = ["#4ade80","#5b9dff","#a78bfa","#facc15","#fb923c","#22d3ee","#f472b6","#94a3b8","#64748b","#f87171"];
    function draw(){ return window.P2Ink({type: "bar", options: {}, data: {datasets: [{backgroundColor: DARK.slice()}, {type: "line", borderColor: "#4ade80", backgroundColor: "#4ade8033"}]}}).data.datasets; }
    var light = draw(); theme = "dark"; var dark = draw();
    console.log(JSON.stringify({DARK: DARK, light: light, dark: dark}));
    """
    out = json.loads(subprocess.check_output(["node", "-e", js, os.path.join(ROOT, "static", "js", "client-performance-theme.js")]))
    bars, line = out["light"][0]["backgroundColor"], out["light"][1]
    assert len(set(bars)) == len(bars), "two kinds of lead share a colour in light"        # General and Other were the same grey
    assert line["borderColor"] != bars[0] and line["backgroundColor"].endswith("33") and line["backgroundColor"][:7] == line["borderColor"]
    assert out["dark"][0]["backgroundColor"] == out["DARK"] and out["dark"][1]["borderColor"] == "#4ade80"


def test_creative_analysis_dots_follow_a_switch_of_look():
    """The dots took the colour's value when they were drawn, so they kept the dark look's colours after a switch to light."""
    body = re.search(r"function vcolor\(v\)\{(.*)", read("static", "js", "creative_analysis.js")).group(1)
    assert "getComputedStyle" not in body
    for name in ("scale", "keep", "cut", "early"):
        assert "var(--%s)" % name in body


def test_the_linkedin_page_darkens_every_section_colour_it_sets_itself():
    """linkedin.js and the page write --kc inline in neon tones; each needs its darker twin on white."""
    used = set(re.findall(r"--kc:(#[0-9a-f]{6})", read("static", "js", "linkedin.js") + read("templates", "linkedin_scraper.html"))) | set(
        re.findall(r"kc:'(#[0-9a-f]{6})'", read("static", "js", "linkedin.js")))
    css = read("static", "css", "linkedin.css")
    assert len(used) >= 5 and not [c for c in used if '[data-theme="light"] [style*="--kc:%s"]' % c not in css]

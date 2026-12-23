"""Search Query Analysis: static/js/sqr_core.js run in Node.

The rules and the ranking decide which search terms a client's account is told to block and which to bid on, so a wrong verdict costs real
money either way. The file is executed, not read. What is pinned here:

  * rule matching is on whole words: "student" is not "dent", "masculine" is not Uline, "duke" is not the UK, "normal mri results" is
    not a trip to Normal, IL; a measure ("64 slice ct") is not a street address; "dr near me" is not a practitioner;
  * a word list still matches what it should (the same checks the other way round);
  * negatives are ranked by money wasted on terms that never converted, a negative whose terms converted or that would also stop a relevant
    term or a keyword the account bids on is held back from the priority list, one that cannot stop the term that raised it is replaced by
    one that can, and what the account already blocks is not suggested again;
  * keywords are summed over ad groups, never a duplicate, never blocked, never for a campaign that takes none, and tiered on real response;
  * the model reads only terms that were clicked, costliest first, up to a limit, and every row count is counted in rows;
  * the CSV fallback reads the same things Google Ads would say.
"""
import json
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "static", "js", "sqr_core.js")
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

PRELUDE = r"""
const C = require(%s);
const R = (term, o) => Object.assign({term, campaign: "C1", adGroup: "A1", campaignType: "SEARCH", clicks: 0, impressions: 10, cost: 0, conversions: 0, status: ""}, o || {});
const STUB = {id: "t", label: "T", note: "", competitors: ["rival"], classifyDeterministic(t) {
  const l = t.toLowerCase();
  if (l.includes("brand")) return {status: "Relevant", subtype: "Brand"};
  if (l.includes("rival")) return {status: "Competitor", subtype: "Named competitor", negMatchType: "Exact", negLevel: "Account"};
  if (l.includes("jobs")) return {status: "Not Relevant", subtype: "Jobs", negMatchType: "Phrase", negText: "jobs", negLevel: "Account"};
  if (l.includes("faraway")) return {status: "Not Relevant", subtype: "Out of area", negMatchType: "Phrase", negLevel: "Campaign"};
  if (l.includes("elsewhere")) return {status: "Not Relevant", subtype: "Location Mismatch"};
  if (l.includes("coverage")) return {status: "Client Review", subtype: "Insurance"};
  if (l.includes("core")) return {status: "Relevant", subtype: "Core"};
  return null;
}};
const model = map => async terms => ({results: Object.fromEntries(terms.map(t => [t, map[t] || {status: "Not Relevant", subtype: "No Clear Intent", by: "model"}])), fallback: 0, failures: []});
const M = (status, subtype) => ({status, subtype: subtype || "x", by: "model"});
const neg = (text, match, level, campaigns) => ({text, match, level: level || "account", campaigns: campaigns || []});
""" % json.dumps(CORE)


def js(body):
    """Run `body` (the statements of an async function, ending in a return) in Node; the returned value comes back as JSON."""
    code = PRELUDE + "(async () => {" + body + "})().then(v => console.log(JSON.stringify(v === undefined ? null : v))).catch(e => { console.error(e.stack); process.exit(1); });"
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def verdict(ruleset, term, slug="x"):
    out = js("const v = C.RULESETS[%s].classifyDeterministic(%s, %s); return v ? [v.status, v.subtype] : null;" % (json.dumps(ruleset), json.dumps(term), json.dumps(slug)))
    return tuple(out) if out else None


# ── Rule matching ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("ruleset,term,slug,expected", [
    # the middle of a word is not the word
    ("riccobene", "carpet cleaning near me", "apex", None),                           # a core word in another trade: the model decides
    ("riccobene", "cleaning services near me", "apex", None),
    ("riccobene", "breast implants cost", "apex", None),
    ("riccobene", "student loan forgiveness", "apex", None),                          # "dent" is inside "student"
    ("riccobene", "moral values", "apex", None),                                      # "oral" is inside "moral"
    ("eventgroove", "masculine wristband", "x", ("Relevant", "Core product intent")),  # "uline" is inside "masculine"
    ("beta_bionics", "insulin pump duke endocrinology", "x", ("Relevant", "Core product intent")),   # "uk" is inside "duke"
    ("mchale", "nursery rhymes", "x", None),
    ("oia", "mrinal sen biography", "x", None),                                       # "mri" is the start of "mrinal"
    # "dr near me" is not a practitioner; a named one is
    ("riccobene", "dr near me", "apex", None),
    ("riccobene", "best dds near me", "apex", None),
    ("riccobene", "dr smith dentist", "apex", ("Competitor", "Named competitor / practitioner")),
    ("riccobene", "dentist on coliseum dr winston salem nc", "winstonsalem", ("Relevant", "Core dental intent")),   # Drive, not a doctor
    ("riccobene", "1590 westbrook plaza dr suite 202 winston salem nc 27103", "apex", ("Not Relevant", "Specific Address Query")),
    ("riccobene", "john kowalski dds", "apex", ("Competitor", "Named competitor / practitioner")),
    # a measure is not a street address
    ("oia", "64 slice ct scan near me", "heartland", ("Relevant", "Core imaging intent")),
    ("riccobene", "24 hour dentist near me", "apex", ("Relevant", "Core dental intent")),
    ("riccobene", "100 elm street dentist", "apex", ("Not Relevant", "Specific Address Query")),
    ("oia", "250 river rd imaging", "heartland", ("Not Relevant", "Specific Address Query")),
    # a place name that is also a word is another campaign's city only with its state
    ("oia", "normal mri results what to expect", "heartland", ("Relevant", "Core imaging intent")),
    ("oia", "mri normal il", "heartland", ("Not Relevant", "Location Mismatch")),
    ("oia", "mri normal il", "ftjesse", ("Relevant", "Core imaging intent")),
    ("riccobene", "dentist columbia", "apex", ("Relevant", "Core dental intent")),
    ("riccobene", "dentist columbia sc", "apex", ("Not Relevant", "Location Mismatch")),
    ("riccobene", "independence blue cross dental", "apex", ("Relevant", "Core dental intent")),
    ("riccobene", "dentist apex nc", "hampstead", ("Not Relevant", "Location Mismatch")),
    ("riccobene", "dentist six forks raleigh", "hampstead", ("Not Relevant", "Location Mismatch")),
    ("riccobene", "dentist wilmington", "hampstead", ("Relevant", "Core dental intent")),
    ("riccobene", "dentist raleigh", "brandcampaign", ("Relevant", "Core dental intent")),   # a campaign not in the map: never a mismatch
    # a service word does not settle a term that hints at a category the model is asked about
    ("riccobene", "dental hygienist jobs", "apex", None),
    ("riccobene", "how to whiten teeth at home", "apex", None),
    ("riccobene", "free dental clinic near me", "apex", None),
    ("riccobene", "affordable dentist near me", "apex", ("Relevant", "Core dental intent")),      # the skill's own examples of what is NOT price-seeking
    ("riccobene", "do dentists offer payment plans", "apex", ("Relevant", "Core dental intent")),
    ("beta_bionics", "insulin pump jobs", "x", ("Not Relevant", "Jobs/Recruitment")),
    ("mchale", "landscape design ideas", "x", None),
    # and the rules still fire on what they are for
    ("riccobene", "dentist near me", "apex", ("Relevant", "Core dental intent")),
    ("riccobene", "student dentist school", "apex", ("Not Relevant", "Education/Training")),
    ("riccobene", "riccobene dentist", "apex", ("Relevant", "Brand")),
    ("riccobene", "aspen dental near me", "apex", ("Competitor", "Named competitor / practitioner")),
    ("riccobene", "does riccobene take medicare", "apex", ("Relevant", "Brand")),
    ("riccobene", "dentist that takes medicare", "apex", ("Not Relevant", "Medicare Not Accepted")),
    ("riccobene", "delta dental insurance dentist", "apex", ("Client Review", "Insurance Network Brand")),
    ("riccobene", "dentist boston ma", "apex", ("Not Relevant", "Out-of-Area Location")),
    ("eventgroove", "uline lanyards", "x", ("Competitor", "Named competitor")),
    ("eventgroove", "custom lanyards", "x", ("Relevant", "Named product/service")),
    ("beta_bionics", "insulin pump in the uk", "x", ("Not Relevant", "Out of market (US only)")),
    ("beta_bionics", "omnipod 5 review", "x", ("Competitor", "Named insulin delivery competitor")),
    ("oia", "mri near me", "heartland", ("Relevant", "Core imaging intent")),
    ("oia", "ami kokomo", "x", ("Relevant", "Brand (AMI: Kokomo)")),
    ("oia", "free mri", "x", ("Not Relevant", "Free-Seeking")),
    ("mchale", "landscape design near me", "x", ("Relevant", "Core landscaping intent")),
    ("gentledental_42north", "gentle dental implants", "x", ("Relevant", "Brand")),
    ("generic", "anything at all", "x", None),
])
def test_each_rule_decides_on_words_not_letters(ruleset, term, slug, expected):
    assert verdict(ruleset, term, slug) == expected


def test_the_word_list_matchers():
    out = js("""
      const p = C.phraseRe(["Dr Smith", "uline", "amazon.com"]), s = C.signalRe(["dentis", "mri", "crown", "invisalign"]);
      return {
        phrase: ["dr smith", "buy from uline", "masculine", "dr smithfield", "amazon.com coupons", "amazon.company"].map(t => p.test(t)),
        signal: ["dentist", "dentistry near me", "student", "mri", "primrose", "mris", "crown", "crowne plaza", "crowns", "invisalign cost", "uninvisalign"].map(t => s.test(t)),
      };""")
    assert out["phrase"] == [True, True, False, False, True, False]
    assert out["signal"] == [True, True, False, True, False, True, True, False, True, True, False]


def test_a_campaign_is_matched_to_its_longest_territory_name():
    out = js("""
      const map = {cary: ["Cary"], carywest: ["Cary", "Apex"], concord: ["Concord"]};
      return [C.campaignServesCity("carywestbrand", map, "apex dentist", null), C.campaignServesCity("caryfamily", map, "apex dentist", null), C.campaignServesCity("nothing", map, "concord dentist", null)];""")
    assert out == [True, False, None]          # caryfamily is Cary's campaign: Apex belongs to the other one


def test_a_dr_is_a_doctor_only_when_a_name_follows_and_it_is_not_a_street():
    out = js("""return ['dr near me', 'dr appointment', 'dr jones', 'dr. patel office', 'top dmd', 'maria lopez dmd', 'dentist dr warren', 'my dr patel', 'dentist near dr smith',
        'dentist on coliseum dr winston salem nc', '100 debo dr myrtle beach sc 29579', '1590 westbrook plaza dr suite 202 winston salem nc', 'main dr dentist', '300 family dr smithfield nc', 'family dr smith'].map(t => C.individual({}, t));""")
    assert out == [False, False, True, True, False, True, True, True, True, False, False, False, False, False, True]


def test_addresses_and_measures():
    out = js("return ['100 elm street', '1234 main st raleigh', '64 slice ct scan', '3 tesla mri', '24 hour way dentist', '10 year warranty st', '500 oak ave'].map(t => C.isAddress(t));")
    assert out == [True, True, False, False, False, False, True]


# ── The pipeline ────────────────────────────────────────────────────────────

def test_only_clicked_terms_go_to_the_model_costliest_first_up_to_the_limit():
    out = js("""
      const asked = [];
      const rows = [R("a", {clicks: 5, cost: 10}), R("b", {clicks: 1, cost: 50}), R("c", {clicks: 0, cost: 0}), R("d", {clicks: 2, cost: 30}), R("e", {clicks: 0, cost: 0.5})];
      const r = await C.analyze(STUB, rows, {modelCap: 3, classify: async terms => { asked.push(terms); return model({})(terms); }});
      return {asked, by: Object.fromEntries(r.rows.map(x => [x.term, x._det.by + "/" + x._det.status + "/" + x._det.subtype])), s: r.summary};""")
    assert out["asked"] == [["b", "d", "a"]]                                    # costliest first; c never clicked, e fell outside the limit
    assert out["by"]["c"] == "skipped/Not reviewed/No clicks"
    assert out["by"]["e"] == "skipped/Not reviewed/Over the review limit"       # cost, so it deserves a look, but past the limit
    assert out["s"]["skipped"] == 2 and out["s"]["byModel"] == 3 and out["s"]["notReviewedSpend"] == 0.5
    assert out["s"]["overLimit"] == 1                                            # only the row that cost money and went unread is a warning


def test_a_run_reads_two_thousand_terms_unless_told_otherwise():
    out = js("""
      const rows = [];
      for (let i = 0; i < 2001; i++) rows.push(R("odd " + i, {clicks: 1, cost: 3000 - i}));
      let asked = 0;
      const r = await C.analyze(STUB, rows, {classify: async terms => { asked += terms.length; return model({})(terms); }});
      return {asked, over: r.summary.overLimit};""")
    assert out == {"asked": 2000, "over": 1}


def test_every_count_is_a_count_of_rows_even_when_a_term_repeats():
    out = js("""
      const rows = ["x1", "x1", "x1", "brand a", "x2"].map((t, i) => R(t, {clicks: 1, cost: 1, campaign: "C" + i}));
      const r = await C.analyze(STUB, rows, {classify: async terms => ({results: {"x1": {status: "Not Relevant", subtype: "No Clear Intent", by: "fallback"}, "x2": M("Relevant")}, fallback: 1, failures: ["boom"]})});
      return r.summary;""")
    assert (out["byRule"], out["byModel"], out["fallback"], out["totalRows"], out["uniqueTerms"]) == (1, 1, 3, 5, 3)
    assert out["byRule"] + out["byModel"] + out["fallback"] + out["skipped"] == out["totalRows"]


def test_a_model_answer_is_found_whatever_its_case_or_spacing():
    out = js("""
      const r = await C.analyze(STUB, [R("Some  Odd Term", {clicks: 1, cost: 2})], {classify: async terms => ({results: {"Some Odd Term": M("Relevant", "Model said")}, fallback: 0, failures: []})});
      return r.rows[0]._det;""")
    assert out["status"] == "Relevant" and out["by"] == "model"


def test_negatives_are_ranked_by_money_wasted_and_a_converting_term_is_never_a_priority():
    out = js("""
      const rows = [R("rival one", {clicks: 40, cost: 50, conversions: 6}), R("rival two", {clicks: 10, cost: 20}), R("rival three", {clicks: 20, cost: 30}), R("brand core", {clicks: 9, cost: 9, conversions: 2})];
      const r = await C.analyze(STUB, rows, {});
      return {pri: r.priorityNegatives.map(n => n.text), review: r.reviewNegatives.map(n => [n.text, n.risks]), all: r.allNegatives.map(n => n.text)};""")
    assert out["pri"] == ["rival three", "rival two"]
    assert out["review"] == [["rival one", ["converted"]]]
    assert out["all"] == ["rival three", "rival two", "rival one"]


def test_a_phrase_negative_that_cannot_stop_its_own_term_becomes_one_that_can():
    out = js("""
      const rs = Object.assign({}, STUB, {classifyDeterministic: t => ({status: "Not Relevant", subtype: "Education", negMatchType: "Phrase", negText: "dental school", negLevel: "Account"})});
      const rows = [R("school of dental hygiene", {clicks: 1, cost: 4}), R("dental school fees", {clicks: 1, cost: 3})];
      const r = await C.analyze(rs, rows, {});
      return r.allNegatives.map(n => [n.text, n.matchType]).sort();""")
    assert out == [["dental school", "Phrase"], ["school of dental hygiene", "Phrase"]]


def test_a_campaign_negative_is_one_per_campaign_performance_max_included():
    out = js("""
      const rows = [R("faraway city dentist", {campaign: "A", clicks: 1, cost: 5}), R("faraway city dentist", {campaign: "B", clicks: 1, cost: 4}),
                    R("faraway town dentist", {campaign: "P", campaignType: "PERFORMANCE_MAX", clicks: 1, cost: 3}), R("elsewhere dentist", {campaign: "P", campaignType: "PERFORMANCE_MAX", clicks: 1, cost: 3})];
      const r = await C.analyze(STUB, rows, {});
      return r.allNegatives.map(n => [n.text, n.level, n.campaign]).sort();""")
    # a place that is wrong for one campaign is not wrong everywhere, so no negative may be turned into an account-wide one
    assert out == [["elsewhere dentist", "Campaign", "P"], ["faraway city dentist", "Campaign", "A"], ["faraway city dentist", "Campaign", "B"], ["faraway town dentist", "Campaign", "P"]]


def test_a_term_that_spent_with_no_conversion_gets_an_exact_negative_whoever_judged_it():
    out = js("""
      const rows = [R("model said no", {clicks: 3, cost: 12}), R("elsewhere dentist", {clicks: 2, cost: 8}), R("cheap one", {clicks: 1, cost: 0.4}),
                    R("converted though", {clicks: 4, cost: 20, conversions: 1}), R("gone fallback", {clicks: 2, cost: 9}), R("no clicks term", {clicks: 0, cost: 0}),
                    R("already out", {clicks: 2, cost: 6, status: "EXCLUDED"})];
      const mm = {"model said no": M("Not Relevant", "Job posting"), "cheap one": M("Not Relevant"), "converted though": M("Not Relevant"), "already out": M("Not Relevant")};
      const r = await C.analyze(STUB, rows, {classify: async terms => { const x = await model(mm)(terms); x.results["gone fallback"] = {status: "Not Relevant", subtype: "No Clear Intent", by: "fallback"}; return x; }});
      return r.allNegatives.map(n => [n.text, n.matchType, n.level, n.campaign, n.implied, n.by, n.reason]);""")
    assert sorted(out) == [["elsewhere dentist", "Exact", "Campaign", "C1", True, "rule", "Not relevant, spent and never converted (Location Mismatch)"],
                           ["model said no", "Exact", "Campaign", "C1", True, "model", "Not relevant, spent and never converted (Job posting)"]]


def test_what_the_account_already_blocks_is_not_suggested_again():
    out = js("""
      const rows = [R("rival one", {clicks: 2, cost: 9}), R("rival two", {clicks: 2, cost: 8}), R("faraway x", {clicks: 2, cost: 7, campaign: "A"}), R("rival four", {clicks: 2, cost: 6}),
                    R("rival five", {clicks: 2, cost: 5, campaign: "A"}), R("jobs here", {clicks: 2, cost: 4, campaign: "A"})];
      const existing = [neg("rival", "PHRASE"), neg("rival two", "EXACT"), neg("faraway x", "PHRASE", "campaign", ["A"]), neg("rival four", "EXACT", "adgroup", ["C1"]),
                        neg("rival five", "EXACT", "list", ["B"]), neg("jobs", "EXACT")];
      const r = await C.analyze(STUB, rows, {negatives: existing});
      return {left: r.allNegatives.map(n => n.text).sort(), skipped: r.negativesSkipped};""")
    # "rival" phrase covers one/two/four/five; an exact "jobs" does not cover the phrase "jobs"; a list on campaign B does not reach campaign A
    assert out["left"] == ["jobs"] and out["skipped"] == 5


def test_a_wider_existing_negative_covers_a_narrower_suggestion_but_not_the_other_way():
    out = js("""
      const c = C.buildCover([neg("dentist jobs", "PHRASE"), neg("cheap", "BROAD"), neg("exact one", "EXACT")]);
      return [C.isCovered(c, "dentist jobs", "EXACT", "Account", []), C.isCovered(c, "jobs", "PHRASE", "Account", []), C.isCovered(c, "nyc dentist jobs", "PHRASE", "Account", []),
              C.isCovered(c, "very cheap dentist", "EXACT", "Account", []), C.isCovered(c, "exact one", "EXACT", "Account", []), C.isCovered(c, "exact one", "PHRASE", "Account", []),
              C.isCovered(c, "dentist jobs", "EXACT", "Campaign", ["A"])];""")
    assert out == [True, False, True, True, True, False, True]


def test_a_negative_that_would_stop_a_relevant_term_or_a_bid_keyword_is_held_back():
    out = js("""
      const rs = Object.assign({}, STUB, {classifyDeterministic: t => /brand/.test(t) ? {status: "Relevant", subtype: "Brand"}
        : /medicare/.test(t) ? {status: "Not Relevant", subtype: "Medicare", negMatchType: "Phrase", negText: "medicare", negLevel: "Account"} : null});
      const rows = [R("dentist medicare", {clicks: 5, cost: 30}), R("brand medicare", {clicks: 8, cost: 12, conversions: 2}), R("medicare supplement dentist", {clicks: 3, cost: 9})];
      const r = await C.analyze(rs, rows, {keywords: [{text: "medicare dentist plan", match: "PHRASE", campaign: "C1"}]});
      const n = r.allNegatives[0];
      return {pri: r.priorityNegatives.length, rev: r.reviewNegatives.map(x => x.text), risks: n.risks, ex: n.collateral.ex, conflicts: n.conflicts, wasted: n.wasted};""")
    assert out["pri"] == 0 and out["rev"] == ["medicare"]
    assert out["risks"] == ["blocks relevant terms", "blocks a keyword you bid on"]
    assert out["ex"] == ["brand medicare"] and out["conflicts"] == ["medicare dentist plan"] and out["wasted"] == 39


def test_keywords_are_summed_over_ad_groups_tiered_and_ranked():
    out = js("""
      const rows = [R("core a", {adGroup: "G1", clicks: 4, impressions: 40, cost: 20, conversions: 0.6}), R("core a", {adGroup: "G2", clicks: 6, impressions: 60, cost: 30, conversions: 0.7}),   // 1.3 together
                    R("core b", {clicks: 3, impressions: 40, cost: 9}),                       // 7.5% click rate: tier 2
                    R("core c", {clicks: 2, impressions: 20, cost: 9}),                        // too little
                    R("core d", {clicks: 3, impressions: 100, cost: 9}),                       // 3%: too little
                    R("core e", {clicks: 9, impressions: 90, cost: 9, conversions: 0.4}),     // a partial conversion: tier 2
                    R("brand core five word term", {clicks: 5, impressions: 60, cost: 5, conversions: 1, campaign: "P", campaignType: "PERFORMANCE_MAX", adGroup: ""})];
      const r = await C.analyze(STUB, rows, {});
      return {k: r.allKeywords.map(k => [k.term, k.tier, k.matchType, k.whereToAdd, Math.round(k.conversions * 10) / 10, k.clicks, k.cpa && Math.round(k.cpa * 100) / 100]), skipped: r.keywordsSkipped};""")
    assert out["k"] == [["core a", 1, "Phrase Match", "C1 / G2", 1.3, 10, 38.46],
                        ["brand core five word term", 1, "Search Theme", "P", 1, 5, 5],
                        ["core e", 2, "Phrase Match", "C1 / A1", 0.4, 9, 22.5],
                        ["core b", 2, "Phrase Match", "C1 / A1", 0, 3, None]]
    assert out["skipped"]["weak"] == 2


def test_a_keyword_is_never_suggested_twice_or_into_a_block_or_a_campaign_that_takes_none():
    out = js("""
      const rows = [R("core have", {clicks: 5, impressions: 50, cost: 5, conversions: 2}), R("core added", {clicks: 5, impressions: 50, cost: 5, conversions: 2, status: "ADDED"}),
                    R("core excluded", {clicks: 5, impressions: 50, cost: 5, conversions: 2, status: "EXCLUDED"}), R("core blocked", {clicks: 5, impressions: 50, cost: 5, conversions: 2}),
                    R("core shop", {clicks: 5, impressions: 50, cost: 5, conversions: 2, campaignType: "SHOPPING"}), R("core fine", {clicks: 5, impressions: 50, cost: 5, conversions: 2}),
                    R("core only a", {clicks: 5, impressions: 50, cost: 5, conversions: 2, campaign: "A"}), R("core only a", {clicks: 5, impressions: 50, cost: 5, conversions: 2, campaign: "B"})];
      const r = await C.analyze(STUB, rows, {keywords: [{text: "[Core Have]", match: "EXACT"}], negatives: [neg("blocked", "PHRASE"), neg("core only a", "EXACT", "campaign", ["A"])]});
      return {k: r.allKeywords.map(k => k.term), s: r.keywordsSkipped};""")
    assert sorted(out["k"]) == ["core fine", "core only a"]                      # a campaign's negative blocks the term in that campaign only
    assert out["s"] == {"existing": 3, "blocked": 2, "type": 1, "weak": 0, "long": 0}


def test_the_summary_says_where_the_money_went():
    out = js("""
      const rows = [R("brand core", {clicks: 10, cost: 100, conversions: 5}), R("elsewhere x", {clicks: 4, cost: 40}), R("elsewhere y", {clicks: 1, cost: 10, conversions: 1}),
                    R("rival z", {clicks: 2, cost: 25}), R("coverage q", {clicks: 2, cost: 15, conversions: 1}), R("coverage r", {clicks: 1, cost: 5})];
      const r = await C.analyze(STUB, rows, {});
      return {s: r.summary, review: r.clientReview};""")
    s = out["s"]
    assert (s["totalSpend"], s["totalConv"], s["wastedSpend"], s["competitorSpend"], s["relevantSpendPct"], s["relevantPct"]) == (195, 7, 40, 25, 51, 17)
    assert out["review"] == [{"subtype": "Insurance", "count": 2, "cost": 20, "conversions": 1, "examples": ["coverage q", "coverage r"]}]


def test_rows_that_are_not_search_terms_are_dropped_and_an_empty_range_says_so():
    out = js("""
      const rows = [R("Total: Search terms"), R("total: account"), R("Other search terms"), R("--"), R("  "), R("brand core", {clicks: 1, cost: 1})];
      const r = await C.analyze(STUB, rows, {});
      let err = ""; try { await C.analyze(STUB, [R("Total: x")], {}); } catch (e) { err = e.message; }
      return {n: r.summary.totalRows, err};""")
    assert out["n"] == 1 and out["err"] == "There are no search terms in that range."


# ── Rules and the page's account ruleset ids ────────────────────────────────

def test_the_real_rulesets_run_end_to_end_without_a_model():
    out = js("""
      const rows = [R("riccobene dentist", {clicks: 5, cost: 10, conversions: 2}), R("aspen dental near me", {clicks: 4, cost: 25}), R("dentist that takes medicare", {clicks: 6, cost: 31}),
                    R("dentist near me", {clicks: 20, impressions: 200, cost: 80, conversions: 3}), R("carpet cleaning near me", {clicks: 2, cost: 9})];
      const r = await C.analyze(C.RULESETS.riccobene, rows, {classify: async terms => ({results: Object.fromEntries(terms.map(t => [t, t === "dentist near me" ? M("Relevant") : M("Not Relevant", "Home service")])), fallback: 0, failures: []})});
      return {neg: r.priorityNegatives.map(n => [n.text, n.matchType, n.level, n.wasted]), kw: r.allKeywords.map(k => [k.term, k.tier]), cc: r.rows.find(x => x.term.includes("carpet"))._det.by};""")
    assert out["neg"] == [["medicare", "Phrase", "Account", 31], ["aspen dental near me", "Exact", "Account", 25], ["carpet cleaning near me", "Exact", "Campaign", 9]]
    assert [k[0] for k in out["kw"]] == ["dentist near me", "riccobene dentist"]       # three conversions beat two
    assert out["cc"] == "model"


# ── The CSV fallback ────────────────────────────────────────────────────────

def test_the_csv_fallback_reads_what_google_ads_would_say():
    out = js(r"""
      const terms = 'Search terms report\nSep 1 - Sep 30, 2026\nSearch term,Added/Excluded,Campaign,Ad group,Campaign type,Clicks,Impr.,Cost,Conversions\n' +
        'dentist near me,None,Brand,G1,Search,12,100,"€1,234.50",3.5\nroot canal,Added,Brand,G1,Search,2,10,$4.00,0\nTotal: Search terms,,,,,14,110,"€1,238.50",3.5\n';
      const t = C.rowsFromCsv(terms);
      const kw = C.keywordsFromCsv('Keyword,Match type,Campaign,Ad group\n"[root canal]",Exact match,Brand,G1\n');
      const ng = C.negativesFromCsv('Negative keyword,Level,Campaign,Match type\njobs,Campaign,Brand,Phrase match\nfree,Account,,Broad match\n');
      return {rows: t.rows.map(r => [r.term, r.status, r.cost, r.conversions, r.clicks]), kw, ng, bad: C.rowsFromCsv("a,b\n1,2").error};""")
    assert out["rows"][:2] == [["dentist near me", "", 1234.5, 3.5, 12], ["root canal", "ADDED", 4, 0, 2]]
    assert out["kw"] == [{"text": "root canal", "match": "EXACT", "campaign": "Brand", "adGroup": "G1"}]
    assert out["ng"] == [{"text": "jobs", "match": "PHRASE", "level": "campaign", "campaigns": ["Brand"]}, {"text": "free", "match": "BROAD", "level": "account", "campaigns": []}]
    assert out["bad"].startswith("Couldn't find a 'Search term' column")


def test_how_a_negative_blocks_each_match_type():
    out = js("""
      const b = (t, m, x) => C.blocks({text: t, match: m}, x);
      return {
        exact: [b("jobs", "EXACT", "jobs"), b("jobs", "EXACT", "dentist jobs")],
        phrase: [b("dentist jobs", "PHRASE", "nyc dentist jobs now"), b("jobs", "PHRASE", "dentistjobs"), b("job", "PHRASE", "dentist jobs"), b("dentist jobs", "PHRASE", "jobs for a dentist")],
        broad: [b("cheap dentist", "BROAD", "dentist that is cheap"), b("cheap dentist", "BROAD", "cheap hygienist")],
      };""")
    assert out == {"exact": [True, False], "phrase": [True, False, False, False], "broad": [True, False]}


def test_a_negative_of_unknown_match_type_covers_only_that_exact_query_and_a_campaign_one_never_the_account():
    out = js("""
      const unknown = C.buildCover([{text: "dentist jobs", match: "", level: "account", campaigns: []}]);
      const camp = C.buildCover([neg("dentist jobs", "PHRASE", "campaign", ["A"])]);
      return [C.isCovered(unknown, "dentist jobs", "EXACT", "Account", []), C.isCovered(unknown, "nyc dentist jobs", "EXACT", "Account", []),
              C.isCovered(camp, "dentist jobs", "EXACT", "Campaign", ["A"]), C.isCovered(camp, "dentist jobs", "EXACT", "Account", ["A"]), C.isCovered(camp, "dentist jobs", "EXACT", "Campaign", ["A", "B"])];""")
    assert out == [True, False, True, False, False]


def test_a_keyword_goes_where_the_term_converted_not_just_where_it_was_clicked_most():
    out = js("""
      const rows = [R("core x", {adGroup: "G1", clicks: 2, impressions: 20, cost: 10, conversions: 1}), R("core x", {adGroup: "G2", clicks: 9, impressions: 90, cost: 30})];
      const r = await C.analyze(STUB, rows, {});
      return r.allKeywords[0].whereToAdd;""")
    assert out == "C1 / G1"


def test_a_term_nobody_clicked_is_never_sent_to_the_model_however_large_the_limit():
    out = js("""
      const asked = [];
      await C.analyze(STUB, [R("a", {clicks: 2, cost: 3}), R("quiet", {clicks: 0, cost: 0})], {classify: async terms => { asked.push(...terms); return model({})(terms); }});
      return asked;""")
    assert out == ["a"]


def test_client_review_is_ordered_by_money_not_by_how_many_rows():
    out = js("""
      const rs = Object.assign({}, STUB, {classifyDeterministic: t => ({status: "Client Review", subtype: t.startsWith("big") ? "Big" : "Many"})});
      const rows = [R("big 1", {cost: 100}), R("many 1", {cost: 1}), R("many 2", {cost: 1}), R("many 3", {cost: 1})];
      return (await C.analyze(rs, rows, {})).clientReview.map(x => [x.subtype, x.count]);""")
    assert out == [["Big", 1], ["Many", 3]]


def test_a_competitor_the_account_bids_on_is_held_back_and_a_negative_without_waste_is_not_a_priority():
    out = js("""
      const rows = [R("rival pump price", {clicks: 4, cost: 20}), R("rival other", {clicks: 2, cost: 9, campaign: "C2"}), R("jobs board", {clicks: 0, cost: 0, impressions: 50}), R("faraway x", {clicks: 3, cost: 5})];
      const r = await C.analyze(STUB, rows, {keywords: [{text: "Rival Pump", match: "PHRASE", campaign: "C1"}]});
      return {pri: r.priorityNegatives.map(n => n.text), rev: r.reviewNegatives.map(n => [n.text, n.risks]), all: r.allNegatives.map(n => n.text)};""")
    assert out["rev"] == [["rival pump price", ["you bid on this competitor"]], ["rival other", ["you bid on this competitor"]]]   # the keyword names the competitor, so every one of its searches
    assert out["pri"] == ["faraway x"]                                       # "jobs" spent nothing: in the reference list, not a priority
    assert "jobs" in out["all"]


def test_a_competitor_is_matched_by_the_listed_name_not_by_a_longer_word():
    out = js("""
      return [C.competitorName(STUB, "rival pump"), C.competitorName(STUB, "arrival times"), C.competitorName(STUB, "nothing"), C.competitorName(C.RULESETS.beta_bionics, "Twiist insulin pump cost")];""")
    assert out == ["rival", "", "", "twiist"]


def test_an_account_with_a_competitor_campaign_keeps_its_account_wide_competitor_negatives_for_review():
    out = js("""
      const mk = camp => [R("rival x", {clicks: 4, cost: 20}), R("faraway y", {clicks: 3, cost: 5, campaign: camp})];
      const plain = await C.analyze(STUB, mk("Generic"), {});
      const conq = await C.analyze(STUB, mk("Generic"), {keywords: [{text: "something", campaign: "Competitor Campaign"}]});
      const conq2 = await C.analyze(STUB, [R("rival x", {clicks: 4, cost: 20, campaign: "Conquesting - US"})], {});
      const campaignWide = Object.assign({}, STUB, {classifyDeterministic: t => ({status: "Competitor", subtype: "x", negMatchType: "Exact", negLevel: "Campaign"})});
      const conq3 = await C.analyze(campaignWide, [R("rival z", {clicks: 4, cost: 20})], {keywords: [{text: "something", campaign: "Competitor Campaign"}]});
      return {plain: plain.priorityNegatives.map(n => n.text), conq: conq.reviewNegatives.map(n => [n.text, n.risks]), conqPri: conq.priorityNegatives.map(n => n.text),
              conq2: conq2.reviewNegatives.map(n => n.risks), conq3: conq3.priorityNegatives.map(n => [n.text, n.level])};""")
    assert out["plain"] == ["rival x", "faraway y"]
    assert out["conq"] == [["rival x", ["the account runs a competitor campaign"]]] and out["conqPri"] == ["faraway y"]     # a campaign-level negative is not held
    assert out["conq2"] == [["the account runs a competitor campaign"]]
    assert out["conq3"] == [["rival z", "Campaign"]]


# ── Beta Bionics: the client's own skill, priority by priority ──────────────

BB_VERDICTS = [
    # brand, and what beats it (the skill's checklist 2, 5, 6, 15)
    ("ilet pump", "Relevant", "Brand"), ("islet cell transplant", "Not Relevant", "Different medical topic"), ("toilet pump", None, None),
    ("beta bionics careers", "Not Relevant", "Jobs/Recruitment"), ("bbnx stock price", "Not Relevant", "Investor intent"), ("bbnx", "Not Relevant", "Investor intent"),
    ("ilet vs omnipod", "Relevant", "Brand: comparison"), ("switching from tandem to ilet", "Relevant", "Brand: comparison"),
    ("ilet not charging", "Relevant", "Brand: support intent"),
    # "bionic pancreas" is a generic, unbranded category term on this account (the team's call, Nov 2026): never brand, never a routing negative
    ("bionic pancreas", "Relevant", "Core product intent"), ("bionic pancreas insulin pump", "Relevant", "Core product intent"), ("ilet bionic pancreas", "Relevant", "Brand"),
    # a competitor with no brand word, and the partners that are not competitors (checklist 3)
    ("omnipod 5 review", "Competitor", "Named insulin delivery competitor"), ("medtronic 780g", "Competitor", "Named insulin delivery competitor"),
    ("freestyle libre 3 plus", "Not Relevant", "Partner product only"), ("dexcom g7 price", "Not Relevant", "Partner product only"),
    ("insulin pump compatible with dexcom g7", "Relevant", "Core product intent"),
    # free is a word, FreeStyle is a product; tube-free is a feature (checklist 3, P-04)
    ("free insulin pump", "Not Relevant", "Price-seeking (freebie)"), ("tube free insulin pump", "Relevant", "Core product intent"), ("cheapest insulin pump", "Not Relevant", "Price-seeking (freebie)"),
    # Medicare is covered, cost is the funnel (checklist 4, 9)
    ("medicare insulin pump", "Relevant", "Core product intent"), ("insulin pump cost", "Relevant", "Core product intent"), ("insulin pump copay", "Relevant", "Core product intent"),
    ("how much does an insulin pump cost", "Relevant", "Core product intent"),
    # the client decides (checklist 10, 17, 18, 19, 20, 23)
    ("type 2 diabetes insulin pump", "Client Review", "Off-label: type 2 (label expansion pending)"), ("medicaid insulin pump", "Client Review", "Medicaid: state coverage"),
    ("unitedhealthcare insulin pump", "Client Review", "Insurance network / formulary"), ("ilet duo", "Client Review", "Pipeline product (not yet available)"),
    ("mint insulin pump", "Client Review", "Pipeline product (not yet available)"), ("beta bionics mint", "Client Review", "Pipeline product (not yet available)"), ("mint tea", None, None),
    ("smartguard insulin pump", "Competitor", "Named insulin delivery competitor"), ("medtronic", "Competitor", "Named insulin delivery competitor"), ("mobi insulin pump", "Competitor", "Named insulin delivery competitor"), ("eversense sensor price", "Not Relevant", "Partner product only"),
    ("mint patch pump", "Client Review", "Pipeline product (not yet available)"), ("clinical trial insulin pump", "Client Review", "Clinical trial recruitment"),
    ("puerto rico insulin pump", "Client Review", "US territory: distribution unconfirmed"), ("bomba de insulina", "Client Review", "Bilingual: confirm Spanish support"),
    ("bomba de insulina gratis", "Not Relevant", "Price-seeking (freebie)"),
    # not patients
    ("heat pump installation", "Not Relevant", "Non-diabetes pump"), ("insulin pump for toddler", "Not Relevant", "Under minimum age (6+)"),
    ("insulin pump for 4 year old", "Not Relevant", "Under minimum age (6+)"), ("gestational diabetes insulin", "Not Relevant", "Not indicated (gestational)"),
    ("bionic arm cost", "Not Relevant", "Bionic prosthetics"), ("openaps loop", "Not Relevant", "DIY looping"), ("dog insulin pump", "Not Relevant", "Veterinary/Non-human"),
    ("used insulin pump", "Not Relevant", "Used/Resale"), ("insulin pump ebay", "Not Relevant", "Used/Resale"), ("insulin pump course", "Not Relevant", "Education/Training"),
    ("what is an insulin pump", "Not Relevant", "Informational/Research"), ("what is the best insulin pump on the market", None, None),   # comparison shopping: no longer an informational verdict, the model reads it, ("what is the newest insulin pump", None, None), ("what is the cost of an insulin pump", None, None), ("insulin pump nurse jobs", "Not Relevant", "Jobs/Recruitment"),
    # "used for" is a question, "in stock" is a shop, "apply" in a coverage search is not a job (departure from the skill, named in the note)
    ("what is an insulin pump used for", "Not Relevant", "Informational/Research"), ("insulin pump in stock", "Relevant", "Core product intent"),
    ("how to apply for insulin pump coverage", None, None), ("apply insulin pump job", "Not Relevant", "Jobs/Recruitment"),
    # US namesakes are not abroad (checklist 17, P-17); abroad is
    ("new mexico insulin pump", "Relevant", "Core product intent"), ("insulin pump in mexico", "Not Relevant", "Out of market (US only)"), ("insulin pump uk nhs", "Not Relevant", "Out of market (US only)"),
    # the skill's core signals, and what it leaves to judgement
    ("insulin pump without carb counting", "Relevant", "Core product intent"), ("type 1 diabetes technology", "Relevant", "Core product intent"),
    ("hybrid closed loop", "Relevant", "Core product intent"), ("type 1 diabetes recipes", None, None), ("tandem bike", None, None), ("twist pump", None, None), ("diabetes", None, None),
]


@pytest.mark.parametrize("term,status,subtype", BB_VERDICTS)
def test_the_beta_bionics_skill_priority_by_priority(term, status, subtype):
    assert verdict("beta_bionics", term) == ((status, subtype) if status else None)


def test_beta_bionics_negatives_name_the_word_that_fired_and_never_a_forbidden_one():
    out = js("""
      const rs = C.RULESETS.beta_bionics;
      const spec = t => { const v = rs.classifyDeterministic(t); return v ? [v.negText || "", v.negMatchType || "", v.noNeg || false] : null; };
      return {free: spec("free insulin pump"), baby: spec("baby insulin pump"), canada: spec("insulin pump in canada"), partner: spec("dexcom g7 price"), jobs: spec("insulin pump jobs"),
              forbid: rs.forbiddenNegatives};""")
    assert out["free"] == ["free insulin", "Phrase", False]                   # a scoped phrase, never a bare "free" (FreeStyle Libre)
    assert out["baby"] == ["", "", False]                                     # a bare "baby" is reviewed, not blocked wholesale
    assert out["canada"] == ["canada", "Phrase", False] and out["jobs"] == ["jobs", "Phrase", False]
    assert out["partner"] == ["", "", True]                                   # a partner brand is never a negative
    assert {"pump", "loop", "patch", "trial", "bionic", "insulin", "free", "dexcom", "libre", "freestyle", "cgm", "medicare", "cost", "price", "baby", "mexico"} <= set(out["forbid"])


def test_a_forbidden_word_is_never_the_negative_even_when_a_rule_asks_for_it():
    out = js("""
      const rs = Object.assign({}, STUB, {forbiddenNegatives: ["pump"], classifyDeterministic: t => ({status: "Not Relevant", subtype: "x", negMatchType: "Phrase", negText: "pump", negLevel: "Account"})});
      const r = await C.analyze(rs, [R("pump", {clicks: 3, cost: 10}), R("a pump for sale", {clicks: 3, cost: 9})], {});
      return r.allNegatives.map(n => [n.text, n.matchType]);""")
    assert out == [["a pump for sale", "Exact"]]                              # the whole search, as an exact negative; a lone forbidden word gets nothing


def test_brand_searches_in_a_nonbrand_campaign_get_a_routing_negative_and_nothing_else_does():
    out = js("""
      const rs = C.RULESETS.beta_bionics;
      const rows = [R("ilet pump", {campaign: "P2_NonBrand_Pumps", clicks: 4, cost: 20, conversions: 2}), R("ilet pump", {campaign: "P2_Brand", clicks: 9, cost: 30, conversions: 3}),
                    R("ilet vs omnipod", {campaign: "P2_NonBrand_Pumps", clicks: 2, cost: 8}), R("ilet pump", {campaign: "P2_NonBrand_Pmax", campaignType: "PERFORMANCE_MAX", clicks: 2, cost: 5}),
                    R("beta bionics", {campaign: "P2_NonBrand_Kids", clicks: 3, cost: 9}), R("insulin pump", {campaign: "P2_NonBrand_Pumps", clicks: 6, cost: 40})];
      const r = await C.analyze(rs, rows, {});
      const again = await C.analyze(rs, rows, {negatives: [{text: "ilet", match: "PHRASE", level: "campaign", campaigns: ["P2_NonBrand_Pumps"]}]});
      const bids = await C.analyze(rs, rows, {keywords: [{text: "ilet pump", match: "EXACT", campaign: "P2_NonBrand_Pumps"}]});
      return {bids: bids.priorityNegatives.map(n => [n.text, n.risks, n.conflicts]), all: r.allNegatives.map(n => [n.text, n.level, n.campaign, n.matchType, n.risks, n.routing, n.wasted]), pri: r.priorityNegatives.map(n => n.text), again: again.allNegatives.map(n => n.text)};""")
    assert sorted(out["all"]) == [["beta bionics", "Campaign", "P2_NonBrand_Kids", "Phrase", [], True, 9], ["ilet", "Campaign", "P2_NonBrand_Pumps", "Phrase", [], True, 20]]
    assert sorted(out["pri"]) == ["beta bionics", "ilet"]                    # even with conversions: stopping the brand here is the point
    assert out["again"] == ["beta bionics"]                                   # already blocked there
    assert sorted(b[0] for b in out["bids"]) == ["beta bionics", "ilet"] and all(b[1] == [] and b[2] == [] for b in out["bids"])   # a keyword of the same name does not hold it back


def test_a_partner_product_search_never_becomes_a_negative_even_after_spending():
    out = js("""
      const r = await C.analyze(C.RULESETS.beta_bionics, [R("dexcom g7 price", {clicks: 5, cost: 40}), R("freestyle libre 3", {clicks: 4, cost: 30})], {});
      return [r.allNegatives.length, r.rows.map(x => x._det.subtype)];""")
    assert out == [0, ["Partner product only", "Partner product only"]]


# ── Automatic: any account, from its own data ───────────────────────────────

@pytest.mark.parametrize("name,expected", [
    ("AU - Eventgroove Products", ["eventgroove"]),
    ("Position2-Digital-Ads", ["position2"]),
    ("Tealium - ENG - NAM", ["tealium"]),
    ("D&J Precision Machine LLC", ["dj precision machine", "djprecisionmachine", "dj precision", "djprecision"]),
    ("1369614 B.C. LTD. (BD Engine Brake)", ["bd engine brake", "bdenginebrake", "bd engine", "bdengine"]),
    ("Brian Tooley Racing", ["brian tooley racing", "briantooleyracing", "brian tooley", "briantooley"]),
    ("Dynamic Dental", ["dynamic dental", "dynamicdental"]),            # "dynamic" alone is an ordinary word: not a brand
    ("Centered Health for Women", ["centered health women", "centeredhealthwomen", "centered health", "centeredhealth"]),
    ("CPIC", []), ("AMI", []), ("", []),
])
def test_an_accounts_brand_words_come_from_its_name(name, expected):
    assert js("return C.brandPhrases(%s);" % json.dumps(name)) == expected


def test_the_automatic_rules_settle_only_the_brand_and_the_exact_keywords():
    out = js("""
      const rs = C.autoRuleset({name: "D&J Precision Machine LLC", keywords: [{text: "cnc machining"}, "Metal Fabrication"]});
      const v = t => { const x = rs.classifyDeterministic(t); return x ? [x.status, x.subtype] : null; };
      return {brand: v("d&j precision machine near me"), brand2: v("dj precision"), kw: v("cnc machining"), kw2: v("metal fabrication"), careers: v("dj precision careers"),
              generic: v("precision machine shop"), near: v("cnc machining near me"), label: rs.label, id: rs.id, shared: C.RULESETS.generic.classifyDeterministic("x")};""")
    assert out["brand"] == ["Relevant", "Brand"] and out["brand2"] == ["Relevant", "Brand"]
    assert out["kw"] == ["Relevant", "A keyword the account bids on"] and out["kw2"] == ["Relevant", "A keyword the account bids on"]
    assert out["careers"] is None and out["generic"] is None and out["near"] is None      # the model reads these
    assert out["label"] == "Automatic" and out["id"] == "generic" and out["shared"] is None


def test_automatic_asks_the_model_about_everything_the_brand_and_keywords_did_not_settle():
    out = js("""
      const rs = C.autoRuleset({name: "Acme Widgets Inc", keywords: ["blue widgets"]});
      const rows = [R("acme widgets reviews", {clicks: 3, cost: 9}), R("blue widgets", {clicks: 2, cost: 4}), R("widget jobs", {clicks: 4, cost: 12}), R("red gadgets", {clicks: 1, cost: 2})];
      const asked = [];
      const r = await C.analyze(rs, rows, {keywords: [{text: "blue widgets"}], classify: async terms => { asked.push(terms); return model({"widget jobs": M("Not Relevant", "Jobs"), "red gadgets": M("Not Relevant", "Other product")})(terms); }});
      return {asked: asked[0], by: r.rows.map(x => [x.term, x._det.by, x._det.status]), neg: r.allNegatives.map(n => n.text)};""")
    assert sorted(out["asked"]) == ["red gadgets", "widget jobs"]
    assert out["by"] == [["acme widgets reviews", "rule", "Relevant"], ["blue widgets", "rule", "Relevant"], ["widget jobs", "model", "Not Relevant"], ["red gadgets", "model", "Not Relevant"]]
    assert out["neg"] == ["widget jobs", "red gadgets"]


def test_every_ruleset_has_a_label_and_a_note_and_automatic_comes_first():
    out = js("return Object.values(C.RULESETS).map(r => [r.id, !!r.label, r.note.length > 80, typeof r.classifyDeterministic]);")
    assert [o[0] for o in out][0] == "generic" and len(out) == 7
    assert all(o[1] and o[2] and o[3] == "function" for o in out)


# ── The account's own brand, as it says it itself ───────────────────────────

def test_a_keyword_of_a_brand_campaign_makes_its_searches_brand_searches():
    out = js("""
      const kw = [{text: "acme widgets", campaign: "P2_Acme_Brand_E"}, {text: "acme", campaign: "P2_Acme_Brand_P"}, {text: "blue widgets", campaign: "P2_NonBrand_Widgets"},
                  {text: "rival widgets", campaign: "P2_Competitor_Brand"}, {text: "bid on me", campaign: "P2_NonBrand_X"}];
      const rows = ["acme widgets near me", "acme", "acme near me", "acme widgets careers", "acme widgets partners", "blue widgets near me", "rival widgets near me", "bid on me", "acme widgets reviews"].map(t => R(t, {clicks: 1, cost: 2}));
      const r = await C.analyze({id: "t", label: "T", note: "", classifyDeterministic: () => null}, rows, {keywords: kw, classify: model({})});
      return r.rows.map(x => [x.term, x._det.status, x._det.by, x._det.subtype]);""")
    by = {t: (s, b, sub) for t, s, b, sub in out}
    assert by["acme widgets near me"] == ("Relevant", "rule", "Brand (a keyword of the account's Brand campaign)")
    assert by["acme"] == ("Relevant", "rule", "A keyword the account bids on")              # a one-word brand keyword is trusted only as the whole search
    assert by["acme near me"][1] == "model"
    assert by["acme widgets careers"][1] == "model" and by["acme widgets partners"][1] == "model" and by["acme widgets reviews"][1] == "model"
    assert by["blue widgets near me"][1] == "model" and by["rival widgets near me"][1] == "model"      # a non-brand or competitor campaign's keyword is not the brand
    assert by["bid on me"] == ("Relevant", "rule", "A keyword the account bids on")


def test_a_rule_still_beats_the_brand_keywords_and_the_account_name_counts_when_it_is_more_than_one_word():
    out = js("""
      const rs = {id: "t", label: "T", note: "", classifyDeterministic: t => /jobs/.test(t) ? {status: "Not Relevant", subtype: "Jobs"} : null};
      const kw = [{text: "great hill dental", campaign: "Boston_Brand"}];
      const rows = ["great hill dental jobs", "great hill chelmsford", "great hill partners", "heartland dental"].map(t => R(t, {clicks: 1, cost: 2}));
      const named = await C.analyze(rs, rows, {keywords: kw, accountName: "Great Hill Dental", classify: model({})});
      const single = await C.analyze(rs, [R("heartland dental", {clicks: 1, cost: 2}), R("heartland imaging", {clicks: 1, cost: 2})], {accountName: "Heartland", classify: model({})});
      return {named: named.rows.map(x => [x.term, x._det.status, x._det.by, x._det.subtype]), single: single.rows.map(x => [x.term, x._det.by])};""")
    by = {t: (s, b, sub) for t, s, b, sub in out["named"]}
    assert by["great hill dental jobs"][0] == "Not Relevant" and by["great hill dental jobs"][2] == "Jobs"
    assert by["great hill chelmsford"] == ("Relevant", "rule", "Brand (the account's name)")
    assert by["great hill partners"][1] == "model" and by["heartland dental"][1] == "model"      # a firm, and another business
    assert out["single"] == [["heartland dental", "model"], ["heartland imaging", "model"]]       # "Heartland" is also other businesses' name


def test_keywords_are_ranked_by_tier_then_conversions_then_click_rate_as_the_written_logic_says():
    out = js("""
      const rows = [R("a many clicks", {clicks: 40, impressions: 400, cost: 20, conversions: 2}), R("b high rate", {clicks: 9, impressions: 20, cost: 9, conversions: 2}),
                    R("c one conversion", {clicks: 2, impressions: 100, cost: 3, conversions: 1}), R("d tier two", {clicks: 30, impressions: 300, cost: 10}), R("e tier two better rate", {clicks: 5, impressions: 20, cost: 4})];
      const r = await C.analyze({id: "t", label: "T", note: "", classifyDeterministic: () => ({status: "Relevant", subtype: "x"})}, rows, {});
      return r.allKeywords.map(k => [k.term, k.tier]);""")
    assert out == [["b high rate", 1], ["a many clicks", 1], ["c one conversion", 1], ["e tier two better rate", 2], ["d tier two", 2]]


def test_a_search_a_rulebook_would_send_to_the_model_stays_with_the_model_even_with_a_brand_keyword_in_it():
    out = js("""
      const rs = {id: "t", label: "T", note: "", modelHint: /\\bcheap\\b/i, classifyDeterministic: () => null};
      const kw = [{text: "acme widgets", campaign: "P2_Acme_Brand_E"}];
      const r = await C.analyze(rs, [R("acme widgets cheap", {clicks: 1, cost: 2}), R("acme widgets store", {clicks: 1, cost: 2})], {keywords: kw, classify: model({})});
      return r.rows.map(x => [x.term, x._det.by]);""")
    assert out == [["acme widgets cheap", "model"], ["acme widgets store", "rule"]]


def test_terms_a_failed_model_batch_never_judged_are_not_counted_as_wasted_spend():
    out = js("""
      const rows = [R("brand core", {clicks: 10, cost: 100, conversions: 5}), R("faraway town", {clicks: 4, cost: 40}), R("mystery one", {clicks: 30, cost: 300}),
                    R("mystery two", {clicks: 20, cost: 200})];
      const classify = async (terms) => { const o = {}; terms.forEach(t => { o[t] = {status: "Not Relevant", subtype: "No Clear Intent", by: "fallback"}; });
                                          return {results: o, fallback: terms.length, failures: ["classify answered 502"]}; };
      const r = await C.analyze(STUB, rows, {classify, status: () => {}});
      return {s: r.summary};""")
    s = out["s"]
    assert s["fallback"] == 2 and s["notJudgedSpend"] == 500
    assert s["wastedSpend"] == 40                                   # only the term a rule judged ("faraway") is waste


# ── The account's own website ───────────────────────────────────────────────

SITE = {"status": "ok", "domain": "smile.com", "pagesRead": 3,
        "words": {"dental": 3, "implants": 2, "crown": 1, "batteries": 1, "brushes": 1, "pediatric": 1, "dentistry": 2, "richmond": 1, "school": 1, "berry": 1, "box": 1},
        "phrases": [["dental implants", 2], ["same day crowns", 1]],
        "headings": ["Pediatric Dentistry", "Richmond Office", "School of Dentistry Partners", "Type 1 Diabetes", "Free Consultation",
                     "We do not offer orthodontics or veneers at any of our offices today"]}


def test_a_search_is_marked_with_the_words_the_website_never_uses():
    out = js("const ix = C.siteIndex(%s); return ['Dental Implant cost near me', 'veneers 2024 in Richmond', 'crowns', 'battery brush', 'smile.com’s veneers', 'berries boxes', 'boxs'].map(t => C.siteCheck(ix, t).missing);" % json.dumps(SITE))
    assert out == [[], ["veneers"], [], [], ["veneers"], [], []]       # plurals both ways, filler words and numbers are not looked for


def test_no_website_read_means_no_index():
    assert js("return [C.siteIndex(null), C.siteIndex({status: 'failed'}), C.siteIndex({status: 'ok', words: {}})];") == [None, None, None]


def test_what_the_website_names_is_found_in_its_page_names_and_phrases():
    out = js("const ix = C.siteIndex(%s); return ['pediatric', 'pediatric dentist', 'richmond', 'school dentistry', 'dental implants', 'implants dental', 'type 2', 'free', 'near me', 'crown', 'orthodontics', '1'].map(t => C.siteNamed(ix, t));" % json.dumps(SITE))
    assert out == ["Pediatric Dentistry", "", "Richmond Office", "School of Dentistry Partners", "dental implants", "", "", "", "", "", "", ""]   # a sentence or a bare number names nothing


def test_a_negative_that_blocks_what_the_website_names_is_held_back():
    out = js("""
      const rows = [R("pediatric dentist jobs", {cost: 40, clicks: 4}), R("veneers in faraway", {cost: 20, clicks: 2}), R("veneers in faraway", {cost: 10, clicks: 1, campaign: "C2"})];
      const RS = Object.assign({}, STUB, {classifyDeterministic(t){
        if (t.includes("pediatric")) return {status: "Not Relevant", subtype: "Kids", negMatchType: "Phrase", negText: "pediatric", negLevel: "Account"};
        return STUB.classifyDeterministic(t); }});
      const r = await C.analyze(RS, rows, {site: %s});
      const pick = n => [n.text, n.risks, n.siteName];
      return {priority: r.priorityNegatives.map(pick), review: r.reviewNegatives.map(pick), site: r.summary.site, rows: r.rows.map(x => x.site.missing)};
    """ % json.dumps(SITE))
    assert out["review"] == [["pediatric", ["the website names it"], "Pediatric Dentistry"]]
    assert [n[0] for n in out["priority"]] == ["veneers in faraway", "veneers in faraway"]          # one per campaign
    assert out["rows"] == [["dentist", "jobs"], ["veneers", "faraway"], ["veneers", "faraway"]]           # "dentistry" on the site is not "dentist"
    s = out["site"]
    assert s["domain"] == "smile.com" and s["pagesRead"] == 3 and s["missingSpend"] == 70 and s["missingTerms"] == 2
    assert [(e["word"], e["cost"], e["terms"]) for e in s["top"]] == [("dentist", 40, 1), ("jobs", 40, 1), ("faraway", 30, 1), ("veneers", 30, 1)]


def test_without_a_website_nothing_changes():
    out = js("""
      const RS = Object.assign({}, STUB, {classifyDeterministic(t){
        if (t.includes("pediatric")) return {status: "Not Relevant", subtype: "Kids", negMatchType: "Phrase", negText: "pediatric", negLevel: "Account"};
        return STUB.classifyDeterministic(t); }});
      const r = await C.analyze(RS, [R("pediatric dentist jobs", {cost: 40, clicks: 4})], {});
      return [r.summary.site, r.priorityNegatives.map(n => [n.text, n.risks, n.siteName]), r.rows[0].site || null];
    """)
    assert out == [None, [["pediatric", [], ""]], None]


def test_a_competitor_the_website_names_is_still_blocked():
    """A site names its rivals to compare itself with them: that does not make them its own (Beta Bionics' site names Omnipod 5)."""
    site = dict(SITE, headings=SITE["headings"] + ["iLet vs Rival"])
    out = js("""
      const r = await C.analyze(STUB, [R("rival", {cost: 12, clicks: 2})], {site: %s});
      return [r.priorityNegatives.map(n => [n.text, n.risks, n.siteName]), r.reviewNegatives.length];
    """ % json.dumps(site))
    assert out == [[["rival", [], ""]], 0]


def test_a_routing_negative_is_never_held_for_the_website():
    out = js("""
      const RS = Object.assign({}, STUB, {routeCampaignRe: /nonbrand/i, classifyDeterministic(t){ return {status: "Relevant", subtype: "Brand", routeNeg: "pediatric"}; }});
      const r = await C.analyze(RS, [R("pediatric dentistry", {cost: 9, clicks: 2, campaign: "NonBrand"})], {site: %s});
      return r.allNegatives.map(n => [n.text, n.routing, n.risks, n.siteName]);
    """ % json.dumps(SITE))
    assert out == [["pediatric", True, [], ""]]


def test_a_suggested_keyword_carries_its_words_the_website_never_uses():
    out = js("""
      const r = await C.analyze(STUB, [R("core veneers", {cost: 9, clicks: 4, conversions: 1}), R("core implants", {cost: 9, clicks: 4, conversions: 1})], {site: %s});
      return r.allKeywords.map(k => [k.term, k.siteMissing]);
    """ % json.dumps(SITE))
    assert sorted(out) == [["core implants", ["core"]], ["core veneers", ["core", "veneers"]]]


# ── What a service word alone cannot settle ─────────────────────────────────

WEAK = """
      const rs = Object.assign({}, STUB, {classifyDeterministic: t => /core/.test(t) ? {status: "Relevant", subtype: "Core intent", weak: true} : null});
      const rows = [R("core family practice", {clicks: 6, impressions: 60, cost: 40}), R("core near me", {clicks: 9, impressions: 90, cost: 20, conversions: 2}),
                    R("odd one", {clicks: 2, cost: 5}), R("core never seen", {impressions: 3})];
"""


def test_a_service_word_match_is_confirmed_by_the_model_and_its_answer_wins():
    out = js(WEAK + """
      const asked = [];
      const r = await C.analyze(rs, rows, {classify: async terms => { asked.push(...terms); return model({"core family practice": M("Competitor", "Another business"), "core near me": M("Relevant"), "odd one": M("Relevant")})(terms); }});
      return {asked: asked.sort(), v: r.rows.map(x => [x.term, x._det.status, x._det.by, !!x._det.confirmed, !!x._det.unchecked]), s: [r.summary.confirmed, r.summary.unchecked, r.summary.byRule, r.summary.byModel],
              kw: r.allKeywords.map(k => k.term), neg: r.allNegatives.map(n => [n.text, n.matchType, n.level])};""")
    assert out["asked"] == ["core family practice", "core near me", "odd one"]                # a term nobody saw is not worth a read
    assert out["v"][0] == ["core family practice", "Competitor", "model", False, False]
    assert out["v"][1] == ["core near me", "Relevant", "rule", True, False]
    assert out["s"] == [1, 0, 2, 2]
    assert "core family practice" not in out["kw"] and "core near me" in out["kw"]
    assert ["core family practice", "Exact", "Account"] in out["neg"]


def test_an_unconfirmed_match_keeps_the_rules_verdict_but_is_never_a_priority_keyword():
    out = js(WEAK + """
      const r = await C.analyze(rs, rows, {classify: async terms => ({results: Object.fromEntries(terms.map(t => [t, {status: "Not Relevant", subtype: "No Clear Intent", by: "fallback"}])), fallback: terms.length, failures: ["boom"]})});
      return {v: r.rows.map(x => [x._det.status, !!x._det.unchecked]), all: r.allKeywords.map(k => [k.term, k.unchecked]), pri: r.priorityKeywords.map(k => k.term), u: r.summary.unchecked};""")
    assert out["v"][0] == ["Relevant", True] and out["v"][1] == ["Relevant", True]
    assert out["all"] == [["core near me", True], ["core family practice", True]] and out["pri"] == [] and out["u"] == 2       # a term nobody clicked is not counted


def test_the_models_reads_are_shared_between_unsettled_terms_and_confirmations():
    out = js("""
      const rs = Object.assign({}, STUB, {classifyDeterministic: t => /core/.test(t) ? {status: "Relevant", subtype: "Core intent", weak: true} : null});
      const rows = [];
      for (let i = 0; i < 10; i++) rows.push(R("odd " + i, {clicks: 1, cost: 100 - i}), R("core " + i, {clicks: 1, cost: 100 - i, conversions: i === 9 ? 3 : 0}));
      const asked = [];
      await C.analyze(rs, rows, {modelCap: 10, classify: async terms => { asked.push(...terms); return model({})(terms); }});
      return asked;""")
    assert len(out) == 10
    assert [t for t in out if t.startswith("odd")] == ["odd %d" % i for i in range(7)]
    assert [t for t in out if t.startswith("core")] == ["core 9", "core 0", "core 1"]          # the converting one first


def test_a_part_number_is_never_negated_on_the_models_say_so():
    out = js("""
      const rows = [R("hl124 7", {clicks: 3, cost: 30}), R("d333m81 cs", {clicks: 2, cost: 20}), R("96587", {clicks: 2, cost: 10}), R("2011 ram crate engine", {clicks: 2, cost: 40}), R("24 hour vet", {clicks: 2, cost: 9})];
      const r = await C.analyze(STUB, rows, {classify: async terms => ({results: Object.fromEntries(terms.map(t => [t, M("Not Relevant", "No Clear Intent")])), fallback: 0, failures: []})});
      return {v: r.rows.map(x => x._det.status), neg: r.allNegatives.map(n => n.text).sort()};""")
    assert out["v"] == ["Client Review", "Client Review", "Client Review", "Not Relevant", "Not Relevant"]
    assert out["neg"] == ["2011 ram crate engine", "24 hour vet"]


def test_a_brand_search_is_suggested_for_the_brand_campaign_not_the_one_it_wandered_into():
    out = js("""
      const rs = Object.assign({}, STUB, {classifyDeterministic: () => ({status: "Relevant", subtype: "Brand"})});
      const kws = [{text: "acme", match: "EXACT", campaign: "Acme Brand - US", adGroup: "Brand Core"}, {text: "acme store", match: "PHRASE", campaign: "Acme Brand - US", adGroup: "Brand Core"},
                   {text: "widgets", match: "PHRASE", campaign: "NonBrand - Widgets", adGroup: "W"}];
      const rows = [R("acme widgets", {campaign: "NonBrand - Widgets", clicks: 5, impressions: 50, cost: 9, conversions: 2}),
                    R("acme coupons", {campaign: "PMax Shopping", campaignType: "PERFORMANCE_MAX", clicks: 5, impressions: 50, cost: 9, conversions: 1})];
      const r = await C.analyze(rs, rows, {keywords: kws});
      return r.allKeywords.map(k => [k.term, k.assetType, k.whereToAdd, k.movedFrom]);""")
    assert out == [["acme widgets", "Keyword", "Acme Brand - US / Brand Core", ["NonBrand - Widgets"]], ["acme coupons", "Keyword", "Acme Brand - US / Brand Core", ["PMax Shopping"]]]


def test_a_plural_of_a_keyword_is_not_new_and_google_limits_are_kept():
    out = js("""
      const long = "core one two three four five six seven eight nine ten";
      const rows = [R("core dentists", {clicks: 5, impressions: 50, cost: 9, conversions: 2}), R("core pumps!", {clicks: 5, impressions: 50, cost: 9, conversions: 2}),
                    R(long, {clicks: 5, impressions: 50, cost: 9, conversions: 2}), R("elsewhere " + long, {clicks: 2, cost: 9}), R("elsewhere (near me)?", {clicks: 2, cost: 8})];
      const r = await C.analyze(STUB, rows, {keywords: [{text: "core dentist", match: "PHRASE", campaign: "C1"}]});
      return {k: r.allKeywords.map(k => k.term), s: r.keywordsSkipped, n: r.allNegatives.map(n => n.text)};""")
    assert out["k"] == ["core pumps"]
    assert out["s"]["existing"] == 1 and out["s"]["long"] == 1
    assert out["n"] == ["elsewhere near me"]


def test_the_standard_flags_are_worked_out_on_a_terms_totals():
    out = js("""
      const rows = [R("elsewhere x", {adGroup: "G1", clicks: 4, cost: 30}), R("elsewhere x", {adGroup: "G2", clicks: 4, cost: 25}), R("rival y", {clicks: 2, cost: 9, conversions: 1}),
                    R("core z", {clicks: 9, cost: 9, conversions: 3}), R("core exact", {clicks: 9, cost: 9, conversions: 4}), R("core small", {clicks: 2, cost: 2, conversions: 1})];
      const r = await C.analyze(STUB, rows, {keywords: [{text: "core exact", match: "EXACT", campaign: "C1"}]});
      return {f: r.rows.map(x => x.flags.length), t: r.rows.map(x => x.flags.join("; ").split(":")[0]), s: r.summary.flags};""")
    assert out["f"] == [1, 1, 1, 1, 0, 0]
    assert out["t"] == ["High spend, no conversions", "High spend, no conversions", "Irrelevant but converted", "High performer", "", ""]
    assert out["s"] == {"irrelevantConverted": 1, "highSpend": 1, "highPerformer": 1}


# ── The word the model names, and what the team saved ───────────────────────

NAMED = """
      const N = (block, extra) => Object.assign({status: "Not Relevant", subtype: "Jobs", by: "model", reason: "A job hunter", block, blockMatch: "Phrase", level: "Account"}, extra || {});
"""


def test_the_word_the_model_names_is_the_negative_not_the_whole_search():
    out = js(NAMED + """
      const mm = {"widget vacancy near me": N("vacancy"), "widget vacancy leeds": N("vacancy"), "acme pumps": {status: "Competitor", subtype: "Rival", by: "model", block: "acme", blockMatch: "Exact"}};
      const rows = [R("widget vacancy near me", {clicks: 2, cost: 9}), R("widget vacancy leeds", {clicks: 1, cost: 4}), R("acme pumps", {clicks: 3, cost: 7})];
      const r = await C.analyze(STUB, rows, {classify: model(mm)});
      return r.allNegatives.map(n => [n.text, n.matchType, n.level, n.cost, n.why, n.wider, n.implied]);""")
    assert out == [["vacancy", "Phrase", "Account", 13, "A job hunter", "", False], ["acme pumps", "Exact", "Account", 7, "", "acme", False]]


def test_a_named_word_that_would_also_cost_a_good_search_is_held_and_the_searches_blocked_exactly():
    out = js(NAMED + """
      const mm = {"widget repair manual": N("repair", {subtype: "DIY"}), "core repair near me": {status: "Relevant", subtype: "Service", by: "model"}};
      const rows = [R("widget repair manual", {clicks: 2, cost: 9}), R("core repair near me", {clicks: 5, cost: 20, conversions: 2})];
      const r = await C.analyze(STUB, rows, {classify: model(mm)});
      return {pri: r.priorityNegatives.map(n => [n.text, n.matchType, n.level]), rev: r.reviewNegatives.map(n => [n.text, n.matchType, n.risks])};""")
    assert out["pri"] == [["widget repair manual", "Exact", "Campaign"]]
    assert out["rev"] == [["repair", "Phrase", ["blocks relevant terms"]]]


def test_a_named_word_holding_the_brand_or_on_the_never_block_list_is_not_suggested_alone():
    out = js(NAMED + """
      const mm = {"acme pumps careers": N("acme pumps"), "widget discount code": N("discount code")};
      const rows = [R("acme pumps careers", {clicks: 2, cost: 9}), R("widget discount code", {clicks: 2, cost: 5})];
      const r = await C.analyze(STUB, rows, {classify: model(mm), team: {brand: ["acme"], neverBlock: ["discount"]}});
      return {all: r.allNegatives.map(n => [n.text, n.matchType]), pri: r.priorityNegatives.map(n => n.text), rev: r.reviewNegatives.map(n => [n.text, n.risks])};""")
    assert ["acme pumps careers", "Exact"] in out["all"] and ["acme pumps", "Phrase"] not in out["all"]      # a phrase with the brand in it would block the brand
    assert "discount code" not in out["pri"] and "widget discount code" not in out["pri"]
    assert any(r[0] == "discount code" and "your team said never block it" in r[1] for r in out["rev"])


def test_the_teams_lists_beat_a_rules_guess_but_not_its_disqualifiers():
    out = js("""
      const rs = Object.assign({}, STUB, {classifyDeterministic: t => /jobs/.test(t) ? {status: "Not Relevant", subtype: "Jobs", negMatchType: "Phrase", negText: "jobs", negLevel: "Account"}
        : /core/.test(t) ? {status: "Relevant", subtype: "Core intent", weak: true} : null});
      const rows = [R("core smith brothers", {clicks: 1, cost: 2}), R("core boats", {clicks: 1, cost: 2}), R("acme co", {clicks: 1, cost: 2}), R("acme jobs", {clicks: 1, cost: 2}),
                    R("core smith brothers vs acme co", {clicks: 1, cost: 2})];
      const r = await C.analyze(rs, rows, {team: {competitors: ["Smith Brothers"], notSold: ["boats"], brand: ["acme co"]}});
      return {v: r.rows.map(x => [x._det.status, x._det.subtype]), neg: r.allNegatives.map(n => [n.text, n.matchType]).sort()};""")
    assert out["v"] == [["Competitor", "Competitor on your team's list"], ["Not Relevant", "Not sold (your team's list)"], ["Relevant", "Brand (your team's list)"],
                        ["Not Relevant", "Jobs"], ["Relevant", "Brand (your team's list)"]]
    assert out["neg"] == [["boats", "Phrase"], ["core smith brothers", "Exact"], ["jobs", "Phrase"]]


def test_a_search_that_is_a_competitor_campaigns_keyword_is_a_competitor_and_never_negated():
    out = js("""
      const kws = [{text: "rivalco", match: "PHRASE", campaign: "Competitor - Search"}, {text: "shared word", campaign: "Competitor - Search"}, {text: "shared word", campaign: "Generic"}];
      const rows = [R("rivalco", {clicks: 4, cost: 20}), R("shared word", {clicks: 4, cost: 20})];
      const rs = Object.assign({}, STUB, {classifyDeterministic: () => null});
      const r = await C.analyze(rs, rows, {keywords: kws});
      return {v: r.rows.map(x => x._det.status), neg: r.allNegatives.map(n => n.text)};""")
    assert out["v"] == ["Competitor", "Relevant"] and out["neg"] == []


def test_every_row_knows_which_negative_stops_it_a_safe_one_before_one_to_check():
    out = js("""
      const rows = [R("acme jobs", {cost: 5, clicks: 2}), R("core pump", {cost: 3, clicks: 1}), R("core service", {cost: 9, clicks: 4, conversions: 2}), R("widget service free", {cost: 4, clicks: 2})];
      const d = {"widget service free": {status: "Not Relevant", subtype: "Price", by: "model", block: "service", blockMatch: "Phrase", level: "Account"},
                 "core pump": M("Relevant"), "core service": M("Relevant")};
      const r = await C.analyze(STUB, rows, {classify: model(d), keywords: [], negatives: []});
      return r.rows.map(x => [x.term, x.neg ? x.neg.text : null, x.neg ? x.neg.risks.length : null]);
    """)
    got = {t: (n, k) for t, n, k in out}
    assert got["acme jobs"] == ("jobs", 0)
    assert got["core pump"] == (None, None) and got["core service"] == (None, None)
    assert got["widget service free"] == ("widget service free", 0)        # "service" would stop a good search, so the exact one is what the row is told

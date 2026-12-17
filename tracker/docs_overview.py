"""The plain-English guide to the platform at /p2/docs, written for everyone at Position2.

This is written copy, not a rendering of the technical context file (that one is admin only at /p2/docs/technical). Keep it that
way: short sentences, no file names, no setting names, no jargon. When an agent is added to a hub page, add one line for it here;
tests/test_docs_overview.py fails until you do, and fails if a line points at a page that no longer exists.
"""

# ── the three areas, in the order of the hub ─────────────────────────────────────────────

STRATEGIC = {
    "id": "strategic",
    "name": "Strategic Agents",
    "tag": "Sales and marketing strategy",
    "href": "/p2/strategic-agents",
    "who": "Built for sales, strategy and account teams.",
    "intro": ("These agents help you work out who to talk to, when to talk to them and what the market is doing. "
              "They watch companies, people, competitors and websites so you do not have to."),
    "groups": [
        {"title": "Know when to reach out", "items": [
            {"name": "ABM Signal Tracker", "href": "/p2/abm-signal-tracker/accounts",
             "line": "Watches target companies for buying signals such as funding, new leaders, launches and news."},
            {"name": "Job Change Alert", "href": "/p2/strategic-agents/job-change-alert",
             "line": "Tells you when a key contact moves to a new role, which is the best moment to get in touch."},
            {"name": "Anonymous Visitors", "href": "/p2/strategic-agents/anonymous-visitors",
             "line": "Shows which companies are visiting a website, even before anyone fills in a form."},
            {"name": "Event & Conference Intelligence", "href": "/p2/strategic-agents/event-conference-intelligence",
             "line": "Scores upcoming events against a client's ideal customer, drops the weak ones and helps with follow-up."},
        ]},
        {"title": "Find the right people", "items": [
            {"name": "Contact Finder", "href": "/p2/strategic-agents/company-people-intelligence",
             "line": "Finds the right person at any company. Ask in plain words, like who is the CMO of a given company."},
            {"name": "LinkedIn Intelligence", "href": "/p2/strategic-agents/linkedin-intelligence",
             "line": "Shows who engages with LinkedIn posts and helps build target lists from them."},
            {"name": "Thought Leader Intelligence", "href": "/p2/strategic-agents/thought-leader-pr",
             "line": "Name a thought leader and see what they post, how people react and what the press says about them."},
        ]},
        {"title": "Understand competitors and brands", "items": [
            {"name": "Ad Intelligence", "href": "/p2/strategic-agents/ad-intelligence",
             "line": "Shows the ads competitors run on Google, Meta and LinkedIn, their messages and roughly what they spend."},
            {"name": "Social Media Intelligence", "href": "/p2/strategic-agents/social-media-intelligence",
             "line": "Finds a company's social accounts and reads what they post, what works and the message behind it."},
            {"name": "LinkedIn Strategy Researcher", "href": "/p2/strategic-agents/linkedin-strategy-researcher",
             "line": "Studies a company's LinkedIn presence, or a competitor's, and turns it into a prioritized plan."},
        ]},
        {"title": "For a client", "items": [
            {"name": "42 North Dental Slot Checker", "href": "/p2/strategic-agents/42-north-dental-slot-checker",
             "line": "Shows which appointments a new patient would be offered at each 42 North Dental location."},
        ]},
    ],
}

PAID = {
    "id": "paid",
    "name": "Paid Marketing Agents",
    "tag": "Google Ads and Meta Ads",
    "href": "/p2/paid-marketing",
    "who": "Built for the PPC team.",
    "intro": ("These agents read live Google Ads and Meta Ads accounts. They answer questions, check the work, plan new campaigns "
              "and keep an eye on accounts around the clock, so problems are caught early."),
    "groups": [
        {"title": "Ask questions and explore", "items": [
            {"name": "Master Agent", "href": "/p2/paid-marketing/master-agent",
             "line": "Ask anything about your paid accounts in plain English and get a table, chart or file back."},
            {"name": "Client Feedback Agent", "href": "/p2/paid-marketing/client-feedback-agent",
             "line": "Ask about a client and get an answer drawn from Slack, email, meeting notes and budget plans."},
            {"name": "Performance Summarizer", "href": "/p2/paid-marketing/performance-summarizer",
             "line": "Live Google Ads numbers for any account, charted any way you like."},
            {"name": "Segment Analysis", "href": "/p2/paid-marketing/segment-analysis",
             "line": "Compare days, hours, ages, places and devices to see where to spend more or less."},
            {"name": "Geo Performance", "href": "/p2/paid-marketing/geo-performance",
             "line": "Shows which places earn their ad spend and which waste it, from country down to postcode."},
            {"name": "Audience Segment Analysis", "href": "/p2/paid-marketing/audience-segments",
             "line": "Shows which Google and Meta audiences beat the account average and which fall behind."},
            {"name": "Product Analysis", "href": "/p2/paid-marketing/product-analysis",
             "line": "For online shops: which products carry the account and which waste money."},
            {"name": "Seasonality Analysis", "href": "/p2/paid-marketing/seasonality-analysis",
             "line": "Shows the shape of the year, the strong and slow months and best days, with a three month budget plan."},
            {"name": "Cross-Channel & Attribution Analysis", "href": "/p2/paid-marketing/cross-channel",
             "line": "Puts Google and Meta side by side and shows what moved the blended cost per conversion."},
        ]},
        {"title": "Plan a new client or campaign", "items": [
            {"name": "Business Research", "href": "/p2/paid-marketing/business-research",
             "line": "Builds a clear picture of a new client first: what they sell, who buys and why."},
            {"name": "Strategy & Campaign Book", "href": "/p2/paid-marketing/campaign-book",
             "line": "Researches the client, then writes the strategy and a campaign book for each campaign."},
            {"name": "Keyword Research", "href": "/p2/paid-marketing/keyword-research",
             "line": "Finds the searches an account is not bidding on yet."},
            {"name": "Ad Copy & Creative Generator", "href": "/p2/paid-marketing/ad-copy",
             "line": "Writes ad copy and creative ideas from the client's website and the facts you confirm."},
            {"name": "Competitor Analysis", "href": "/p2/paid-marketing/competitor-analysis",
             "line": "Reads a competitor's ads and sets them against yours, message by message."},
            {"name": "QA Agent", "href": "/p2/paid-marketing/qa-agent",
             "line": "Checks a campaign against the team's launch checklist before it goes live."},
        ]},
        {"title": "Check and improve an account", "items": [
            {"name": "Account Audit", "href": "/p2/paid-marketing/account-audit",
             "line": "A full health check of a Google or Meta account, with what to fix first."},
            {"name": "Search Query Analysis", "href": "/p2/paid-marketing/search-query-analysis",
             "line": "Goes through the search terms an account paid for and says which to block and which to add."},
            {"name": "Landing Page & Relevancy Check", "href": "/p2/paid-marketing/landing-page-check",
             "line": "Checks that the ads and the landing pages say the same thing."},
            {"name": "Ad Strength Analysis", "href": "/p2/paid-marketing/ad-strength",
             "line": "Lists the ads Google rates below Good, with ideas to lift them."},
            {"name": "Asset Coverage Audit", "href": "/p2/paid-marketing/asset-coverage",
             "line": "Checks each live campaign has all the sitelinks, images, logos and videos it should."},
            {"name": "Ad Copy Checker", "href": "/p2/paid-marketing/ad-copy-checker",
             "line": "Proofreads live ads for spelling slips, leftover placeholders and similar mistakes."},
            {"name": "Test & Experiment Tracker", "href": "/p2/paid-marketing/experiment-tracker",
             "line": "Says whether each test has a real winner yet or needs more time."},
            {"name": "Creative Analysis", "href": "/p2/paid-marketing/creative-analysis",
             "line": "Shows which creatives to scale, keep running or cut."},
            {"name": "Creative & Asset Health", "href": "/p2/paid-marketing/creative-health",
             "line": "Spots tired creatives before they drag results down."},
            {"name": "Tracking & Data Health", "href": "/p2/paid-marketing/tracking-health",
             "line": "Catches conversion tracking that has stopped or dropped."},
            {"name": "Routine Checks", "href": "/p2/paid-marketing/routine-checks",
             "line": "The list of every routine check and how often it runs, plus a one click check of any account."},
        ]},
        {"title": "Watch accounts and send alerts", "items": [
            {"name": "Pacing Desk", "href": "/p2/paid-marketing/pacing-desk",
             "line": "Shows whether each client is on course to spend its monthly budget, and where to move money."},
            {"name": "Spend Anomaly Alert", "href": "/p2/paid-marketing/spend-anomaly",
             "line": "Flags days and hours when spend is far above or below normal."},
            {"name": "Brand Spend Alert", "href": "/p2/paid-marketing/brand-spend",
             "line": "Flags unusual spending on brand campaigns."},
            {"name": "Brand IS Monitor", "href": "/p2/paid-marketing/brand-is",
             "line": "Checks how often brand campaigns show when people search, against the target."},
            {"name": "Disapproved Ads Tracker", "href": "/p2/paid-marketing/disapproved-ads",
             "line": "Lists the ads Google has disapproved or limited, and which ad groups are left with nothing to show."},
            {"name": "Conversion Goal Alert", "href": "/p2/paid-marketing/conversion-goal-alert",
             "line": "Warns when a conversion goal stops recording or loses half its conversions."},
            {"name": "Unknown Domains Alert", "href": "/p2/paid-marketing/unknown-domains",
             "line": "Checks that every ad sends people only to approved websites."},
            {"name": "Location Conflicts", "href": "/p2/paid-marketing/location-conflicts",
             "line": "Catches campaigns whose targeting does not match the place named in them."},
            {"name": "KPI Monitoring", "href": "/p2/paid-marketing/kpi-monitoring",
             "line": "Compares each campaign with its targets and flags the ones drifting off."},
            {"name": "Keyword Visibility Tracker", "href": "/p2/paid-marketing/keyword-visibility",
             "line": "Follows how often top keywords show at the top of the page, week by week."},
            {"name": "Account Watch", "href": "/p2/paid-marketing/account-watch",
             "line": "Catches suspended accounts, spending limits nearly used and unexpected changes."},
            {"name": "Change History", "href": "/p2/paid-marketing/change-history",
             "line": "Posts to Slack the changes made by anyone other than the account managers."},
            {"name": "Alert Hub", "href": "/p2/paid-marketing/alert-hub",
             "line": "Where every alert lands, ranked by priority, so the same issue is not sent twice."},
        ]},
        {"title": "Leads and calls", "items": [
            {"name": "Call Transcript Analyzer", "href": "/p2/paid-marketing/call-transcript-analyzer",
             "line": "Shows tracked calls by source, campaign and place, and what callers were after. It never shows or keeps what was said."},
            {"name": "Liine Lead Analysis", "href": "/p2/paid-marketing/liine-lead-analysis",
             "line": "Follows new patient leads: how many booked, which were never called back and which campaigns brought them."},
            {"name": "Dental Capacity Demo", "href": "/p2/paid-marketing/capacity-demo",
             "line": "A sample appointment capacity dashboard for a dental group, with names removed so it can be shown to prospects."},
        ]},
    ],
}

SEO = {
    "id": "seo",
    "name": "SEO + AEO",
    "tag": "Organic search and AI answers",
    "href": "/p2/seo-aeo",
    "who": "Built for the SEO and content team.",
    "intro": ("These tools help sites show up in Google and in AI answers. They audit pages, research keywords, plan content "
              "and keep an eye on search health."),
    "groups": [
        {"title": "Research and plan content", "items": [
            {"name": "Keyword Research", "href": "/p2/seo-aeo/keyword-research",
             "line": "Shortlists the keywords worth chasing."},
            {"name": "Content Research", "href": "/p2/seo-aeo/content-research",
             "line": "Studies what competitors write and turns it into a content brief."},
            {"name": "Article Recommendation", "href": "/p2/seo-aeo/article-recommendation",
             "line": "Builds a structured content brief from what is ranking today."},
            {"name": "Competitor Analysis", "href": "/p2/seo-aeo/competitor-analysis",
             "line": "Compares traffic, keywords and backlinks against competitors."},
            {"name": "Knowledge Base", "href": "/p2/seo-aeo/knowledge-base",
             "line": "Keeps client and industry context in one place."},
        ]},
        {"title": "Improve what is already live", "items": [
            {"name": "Content Enhancement", "href": "/p2/seo-aeo/content-enhancement",
             "line": "Suggests structure and authority improvements for a page."},
            {"name": "Enhance Existing Article", "href": "/p2/seo-aeo/article-enhancement",
             "line": "Improves an existing article using what the top results do well."},
            {"name": "Hub & Spoke", "href": "/p2/seo-aeo/hub-spoke",
             "line": "Plans internal links between related pages."},
            {"name": "Image Alt Tag Audit", "href": "/p2/seo-aeo/image-alt-audit",
             "line": "Writes image descriptions in bulk for location pages."},
            {"name": "Location + Service Pages", "href": "/p2/seo-aeo/location-page-builder",
             "line": "Builds location and service pages that are ready for developers."},
        ]},
        {"title": "Audit and monitor", "items": [
            {"name": "On-Page SEO Audit", "href": "/p2/seo-aeo/on-page-audit",
             "line": "A detailed page-level SEO check, including page speed."},
            {"name": "SEO & GEO Audit", "href": "/p2/seo-aeo/seo-geo-audit",
             "line": "A scored audit for Google and AI search, with recommendations."},
            {"name": "Agent Readiness Audit", "href": "/p2/seo-aeo/agent-readiness-audit",
             "line": "Scores from 0 to 100 how ready a site is for AI assistants."},
            {"name": "Robots Monitor", "href": "/p2/seo-aeo/robots-monitor",
             "line": "Checks every day that important pages are not accidentally hidden from search."},
            {"name": "Google Search Console Agent", "href": "/p2/seo-aeo/gsc-agent",
             "line": "Ask about clicks, searches and pages, and get reports in Excel or CSV."},
            {"name": "GBP QC Agent", "href": "/p2/seo-aeo/gbp-qc-agent",
             "line": "Quality checks and content for Google Business Profiles."},
            {"name": "Team Insights", "href": "/p2/seo-aeo/team-insights",
             "line": "A live dashboard of the SEO team's projects."},
        ]},
    ],
}

AREAS = [STRATEGIC, PAID, SEO]

STEPS = [
    {"n": "1", "t": "Pick what to look at", "d": "Choose a company, a client account, a website or a date range."},
    {"n": "2", "t": "The agent reads live data", "d": "It gathers the facts from Google Ads, Meta, LinkedIn, Search Console, the web and our own records."},
    {"n": "3", "t": "You get something to act on", "d": "A clear answer, a report, a list of fixes or an alert, in minutes instead of hours."},
]

GOOD_TO_KNOW = [
    {"t": "Always live", "d": "Numbers come from the source when you ask, not from last week's export."},
    {"t": "A helper, not the decision maker", "d": "Agents point at what matters and suggest next steps. Look over anything before it reaches a client."},
    {"t": "Read only", "d": "Agents read from Google Ads and Meta. They never change an account on their own."},
    {"t": "Alerts come to you", "d": "The watching agents flag problems, such as a budget running away or an ad disapproved, so you hear about it early."},
    {"t": "Healthcare clients are protected", "d": "We never show or keep what callers said or who they were."},
    {"t": "Clients see only their own", "d": "Each client portal shows that client's agents and nothing from anyone else."},
]

ASSISTANTS = [
    {"name": "Master Agent", "href": "/p2/paid-marketing/master-agent",
     "line": "For the paid team: a chat that knows every paid agent and every account."},
    {"name": "GTM assistant", "href": "/p2/hub",
     "line": "For sales: an assistant inside the platform that helps you act on what the agents find."},
]

# Friendly names for what a client portal offers (the portal list itself is read from the live registry).
PORTAL_FEATURE_NAMES = {
    "ad-previews": "Ad previews",
    "performance": "Performance and leads dashboard",
    "slot-checker": "Appointment slot checker",
    "creative-analysis": "Creative analysis",
    "signal-tracker": "Buying signals",
    "linkedin-intelligence": "LinkedIn engagement",
    "linkedin-social-researcher": "LinkedIn research",
    "keyword-finder": "Keyword finder",
    "content-brief-generator": "Content briefs",
    "content-enhancer": "Content enhancer",
}


def portals(clients, app_agents=()):
    """The client portals as cards: name, link, what is offered and who can open it, read from the live registry so the list never goes stale."""
    names = dict(PORTAL_FEATURE_NAMES)
    for a in app_agents or ():
        names.setdefault(a.get("slug"), a.get("name"))
    out = []
    for slug, c in clients.items():
        feats = [names.get(s) or s.replace("-", " ").capitalize() for s in (c.get("agents") or [])]
        if c.get("open_to_all"):
            who = "Open to anyone who signs in"
        elif c.get("domains") or c.get("emails"):
            who = "Open to the client's team"
        else:
            who = "Position2 team only for now"
        out.append({"name": c.get("name") or slug, "href": "/" + slug, "features": feats, "who": who})
    return out


def counts(clients=None):
    """The headline numbers, counted from the lists above so they cannot drift from what is shown."""
    n = {a["id"]: sum(len(g["items"]) for g in a["groups"]) for a in AREAS}
    n["total"] = sum(n[a["id"]] for a in AREAS)
    n["portals"] = len(clients or {})
    return n


def all_items():
    for a in AREAS:
        for g in a["groups"]:
            for it in g["items"]:
                yield a, g, it

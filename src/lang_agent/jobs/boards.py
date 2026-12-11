"""Where the monitor looks for jobs: company job boards and MyCareersFuture searches.

Every source here has a public job feed meant to be read by programs:
- Greenhouse, Lever and Ashby are the hiring systems companies use; each company has its own
  board, named in its careers page address (e.g. jobs.lever.co/<board>).
- MyCareersFuture is Singapore's national job portal. Singapore employers post there, from
  SMEs to MNCs to government agencies, so it covers the local companies with no board below.

To add a company, find its board name in its careers page address and add it to the right list.
A board that stops existing is skipped with a note in the log; it never stops a run.
Boards were picked in December 2026 for having Singapore jobs at the time.
"""

# Greenhouse gives the company name itself, so these are just board names.
GREENHOUSE_BOARDS = [
    # Singapore government and local companies
    "govtech", "temus", "trustbank", "xendit", "thunes", "acommerce", "agoda", "workstream",
    # Trading firms
    "squarepointcapital", "wehrtyou", "towerresearchcapital", "jumptrading", "drweng", "janestreet",
    "point72", "virtu", "akunacapital", "gsrmarkets",
    # Crypto and fintech
    "okx", "binance", "coinbase", "ripple", "fireblocks", "flowdesk", "blockchain", "bitgo", "adyen",
    "robinhood",
    # Global tech with Singapore offices
    "stripe", "databricks", "datadog", "anthropic", "mongodb", "gitlab", "zscaler", "airbnb",
    "pinterest", "twilio", "elastic", "mixpanel", "okta", "klaviyo", "reddit", "dropbox", "asana",
    "cloudflare", "figma", "smartsheet", "sumologic", "riotgames", "roblox", "vercel",
]

# Lever and Ashby don't name the company in their feed, so each board maps to a display name.
LEVER_BOARDS = {
    "crypto": "Crypto.com",
    "lalamove": "Lalamove",
    "nium": "Nium",
    "ninjavan": "Ninja Van",
    "coins": "Coins",
    "ambergroup": "Amber Group",
    "anchorage": "Anchorage Digital",
    "wintermute-trading": "Wintermute",
    "palantir": "Palantir",
}

ASHBY_BOARDS = {
    "airwallex": "Airwallex",
    "reap": "Reap",
    "thoughtworks": "Thoughtworks",
    "skymavis": "Sky Mavis",
    "paxos": "Paxos",
    "openai": "OpenAI",
    "cohere": "Cohere",
    "harvey": "Harvey",
    "elevenlabs": "ElevenLabs",
    "uipath": "UiPath",
    "clickhouse": "ClickHouse",
    "snowflake": "Snowflake",
    "redis": "Redis",
    "notion": "Notion",
    "linear": "Linear",
    "amplitude": "Amplitude",
}

# MyCareersFuture searches, newest first. Each run reads the newest MCF_PAGES pages of each
# (100 jobs a page), which is far more than appear between runs. A job found by two searches
# is kept once.
MCF_SEARCHES = [
    "software engineer", "software developer", "backend engineer", "frontend engineer",
    "full stack developer", "machine learning engineer", "AI engineer", "C++ developer",
]
MCF_PAGES = 2

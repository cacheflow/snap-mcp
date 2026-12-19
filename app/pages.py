"""The HTML pages directory listings link to: /, /privacy, and /terms.

Self-contained (inline CSS, no external assets, no scripts, no cookies).
"""

import os
from html import escape

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse

MCP_URL = "https://ebtapi.com/mcp"
REPO_URL = "https://github.com/cacheflow/ebt-snap-api"
PRIVACY_EFFECTIVE_DATE = "December 19, 2026"
TERMS_EFFECTIVE_DATE = "December 19, 2026"

router = APIRouter(include_in_schema=False, default_response_class=HTMLResponse)

STYLE = """
:root {
  color-scheme: light dark;
  --bg: #fbfbf8; --text: #1d2520; --muted: #58635c; --line: #d9ded8;
  --accent: #17633d; --panel: #eef3ec;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #131714; --text: #e6ebe6; --muted: #9ba79f; --line: #2d352f;
    --accent: #7fcf9f; --panel: #1c231e;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font: 17px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
main { max-width: 42rem; margin: 0 auto; padding: 4rem 1.25rem 3rem; }
h1 { font-size: 2.25rem; line-height: 1.15; letter-spacing: -0.02em; margin: 0 0 1rem; }
h2 { font-size: 1.2rem; margin: 2.5rem 0 0.5rem; }
h3 { font-size: 1rem; margin: 1.5rem 0 0.25rem; }
p, ol, ul { margin: 0 0 1rem; }
ol, ul { padding-left: 1.4rem; }
li { margin-bottom: 0.35rem; }
a { color: var(--accent); text-underline-offset: 0.15em; }
code { font: 0.9em ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.url {
  display: block; padding: 0.9rem 1.1rem; background: var(--panel);
  border: 1px solid var(--line); border-radius: 8px;
  font-size: 1.1rem; overflow-wrap: anywhere; user-select: all;
}
.muted { color: var(--muted); font-size: 0.95rem; }
footer {
  margin-top: 3rem; padding-top: 1.25rem; border-top: 1px solid var(--line);
  color: var(--muted); font-size: 0.95rem;
}
footer a { margin-right: 1.25rem; }
"""


def _page(title: str, description: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{description}">
<style>{STYLE}</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""


HOME = _page(
    "SNAP API: find places that take EBT",
    "Look up EBT/SNAP retailers and Restaurant Meals Program locations from "
    "Claude, ChatGPT, or a REST API.",
    f"""
<h1>Find places that take EBT</h1>
<p>SNAP API looks up stores authorized to accept EBT/SNAP, and restaurants in the
Restaurant Meals Program, where eligible SNAP recipients can buy prepared meals.
It uses public USDA data. It is free and read-only, and needs no account.</p>

<h2>Connector URL</h2>
<code class="url">{MCP_URL}</code>

<h3>Add it to Claude</h3>
<ol>
<li>Open Settings → Connectors.</li>
<li>Choose Add custom connector and paste the URL.</li>
<li>Leave authentication empty and save.</li>
</ol>

<h3>Add it to ChatGPT</h3>
<ol>
<li>Turn on Developer mode in settings.</li>
<li>Add a connector and paste the URL.</li>
<li>Choose No authentication and save.</li>
</ol>

<h2>Then ask</h2>
<ul>
<li>“Which supermarkets in Glendale, CA take EBT?”</li>
<li>“Find restaurants in ZIP code 90012 where I can buy a hot meal with EBT.”</li>
<li>“Are there farmers markets in Fulton County, Georgia that accept SNAP?”</li>
</ul>

<p class="muted">Listings can be out of date, so check with a store or restaurant
before you go. SNAP API is an independent project and is not affiliated with or
endorsed by the USDA.</p>

<footer>
<a href="/docs">REST API docs</a>
<a href="/privacy">Privacy</a>
<a href="/terms">Terms</a>
<a href="{REPO_URL}">GitHub</a>
</footer>
""",
)


def _contact() -> str:
    """CONTACT_EMAIL if set, otherwise the repo's issue tracker."""
    email = escape(os.getenv("CONTACT_EMAIL", "").strip())
    if not email:
        return f'Open an issue at <a href="{REPO_URL}/issues">{REPO_URL}/issues</a>.'
    # email_off stops Cloudflare replacing the address with a script-decoded one.
    return (
        f'Email <!--email_off--><a href="mailto:{email}">{email}</a><!--/email_off-->.'
    )


def _privacy() -> str:
    return _page(
        "Privacy policy: SNAP API",
        "What SNAP API does and does not do with your data.",
        f"""
<h1>Privacy policy</h1>
<p class="muted">Effective {PRIVACY_EFFECTIVE_DATE}</p>

<p>This policy covers the SNAP API website, REST API, and MCP connector at
ebtapi.com.</p>

<h2>What we don’t do</h2>
<p>SNAP API has no accounts, sets no cookies, and does no analytics, advertising,
or tracking. We do not sell your data or share it for anyone else’s own use.</p>

<h2>What you send us</h2>
<p>When you or your AI assistant runs a search, we receive the search terms, such
as a city, county, ZIP code, or store name. We use them to look up matching
locations and return the results. The app does not store your searches or write
them to its logs. We do not receive the rest of your conversation, and we ask
that you leave personal information out of searches. Some assistants attach
technical details to a request, such as your language; the app ignores them.</p>

<p>The app also uses your IP address to limit how many requests one client can
make. It keeps the address in memory for a short time and does not write it to a
database.</p>

<h2>Services that process requests for us</h2>
<ul>
<li><strong>Cloudflare</strong> (network and security) and <strong>Railway</strong>
(hosting) keep standard request logs. These include IP addresses, times, and the
address requested. If you use the REST API, that address can contain your search
terms. Cloudflare may also set a cookie that it needs for security checks.</li>
<li><strong>The USDA</strong> hosts the retailer data on ArcGIS (Esri). The app
looks up each search there, so the USDA and Esri receive your search terms. They
do not receive your IP address from us.</li>
<li><strong>Supabase</strong> hosts a backup copy of the data. When the app is
switched to that copy, Supabase receives search terms as part of each lookup.</li>
</ul>
<p>Each service keeps its logs for as long as its own policies say. We have no
separate copy.</p>

<p>The <a href="/docs">API documentation page</a> loads its viewer from public
content networks, which will see your IP address if you open that page.</p>

<p>If you reach SNAP API through Claude, ChatGPT, or another assistant, that
provider’s privacy policy covers your conversation with it.</p>

<h2>Where the data comes from</h2>
<p>Results come from public USDA SNAP retailer data. They describe businesses, not
people who receive benefits. SNAP API is not affiliated with the USDA.</p>

<h2>Changes</h2>
<p>If this policy changes, we will update this page and its effective date.</p>

<h2>Contact</h2>
<p>{_contact()}</p>

<footer>
<a href="/">Home</a>
<a href="/docs">REST API docs</a>
<a href="/terms">Terms</a>
<a href="{REPO_URL}">GitHub</a>
</footer>
""",
    )


def _terms() -> str:
    return _page(
        "Terms of service: SNAP API",
        "Terms for using the SNAP API website, REST API, and MCP connector.",
        f"""
<h1>Terms of service</h1>
<p class="muted">Effective {TERMS_EFFECTIVE_DATE}</p>

<p>These terms govern your use of the SNAP API website, REST API, and MCP
connector at ebtapi.com. By using the service, you agree to these terms.</p>

<h2>What this service is</h2>
<p>SNAP API is an independent, read-only lookup tool over public USDA SNAP
retailer and Restaurant Meals Program (RMP) records. It is not affiliated with,
endorsed by, or operated by the USDA or any government agency.</p>

<h2>Accuracy and eligibility</h2>
<p>Retailer listings can be incomplete or out of date. Participation in SNAP and
the Restaurant Meals Program changes over time, and individual eligibility for
SNAP or RMP varies by state, county, and household. Always confirm acceptance
with the store or restaurant before you go. Nothing returned by SNAP API is
legal, financial, or benefits eligibility advice.</p>

<h2>Acceptable use</h2>
<p>You may use SNAP API for personal, civic, or commercial lookups within our
published rate limits. Do not attempt to disrupt the service, bypass rate
limits, probe for vulnerabilities, or send personal or sensitive benefit account
information in queries.</p>

<h2>Availability and warranty disclaimer</h2>
<p>SNAP API is provided free of charge on an “as is” and “as available” basis,
without warranties of any kind. We may change, rate-limit, or discontinue the
service at any time without notice. To the fullest extent permitted by law, we
are not liable for any damages arising from your use of or reliance on the
service or its data.</p>

<h2>Privacy</h2>
<p>See our <a href="/privacy">privacy policy</a> for what little information is
processed when you make a request.</p>

<h2>Changes</h2>
<p>If these terms change, we will update this page and its effective date.</p>

<h2>Contact</h2>
<p>{_contact()}</p>

<footer>
<a href="/">Home</a>
<a href="/docs">REST API docs</a>
<a href="/privacy">Privacy</a>
<a href="{REPO_URL}">GitHub</a>
</footer>
""",
    )


# HEAD too: uptime monitors and link checkers use it.
@router.api_route("/", methods=["GET", "HEAD"])
def home() -> str:
    return HOME


@router.api_route("/privacy", methods=["GET", "HEAD"])
def privacy() -> str:
    return _privacy()


@router.api_route("/terms", methods=["GET", "HEAD"])
def terms() -> str:
    return _terms()


@router.api_route(
    "/.well-known/openai-apps-challenge",
    methods=["GET", "HEAD"],
    response_class=PlainTextResponse,
)
def openai_apps_challenge() -> PlainTextResponse:
    token = os.getenv("OPENAI_APPS_CHALLENGE", "").strip()
    if not token:
        raise HTTPException(status_code=404, detail="Not found")
    return PlainTextResponse(token)

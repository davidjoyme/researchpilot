"""Step 2: research an account from its website and recent news, with citations.

Every signal the model returns must carry a verbatim quote from a numbered
source. `is_grounded` checks that quote against the source text in code, so a
hallucinated signal is caught and never reaches the opener.
"""
from __future__ import annotations

import json
import re
import string
from difflib import SequenceMatcher
from urllib.parse import quote_plus
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup

from .config import FIXTURES_DIR, Settings
from .llm import BaseLLM, parse_json
from .schemas import Research, Signal, Source

PAGES = ["", "about", "company", "careers", "blog", "news", "pricing", "customers"]
PAGE_CHARS = 3500
TOTAL_CHARS = 18000
MAX_SIGNALS_PER_SOURCE = 2
USER_AGENT = "ResearchPilot/0.1 (portfolio demo; respects robots.txt)"
DOMAIN_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})+$")


def normalize_domain(raw: str) -> str:
    d = raw.strip().lower()
    d = re.sub(r"^[a-z]+://", "", d).split("/")[0].split("?")[0]
    d = d.removeprefix("www.")
    if not DOMAIN_RE.match(d):
        raise ValueError(f"Not a valid domain: {raw!r}")
    return d


# ----------------------------------------------------------------- sources
def _page_text(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.string or "").strip() if soup.title else ""
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "svg", "form"]):
        tag.decompose()
    text = " ".join(soup.get_text(" ").split())
    return title, text


def robots_for(domain: str, client: httpx.Client) -> RobotFileParser:
    """Read the site's robots.txt so we skip pages it asks bots not to fetch."""
    rp = RobotFileParser()
    try:
        r = client.get(f"https://{domain}/robots.txt")
        rp.parse(r.text.splitlines() if r.status_code == 200 else [])
    except httpx.HTTPError:
        rp.parse([])
    return rp


def fetch_website(domain: str, client: httpx.Client) -> list[Source]:
    sources, seen = [], set()
    robots = robots_for(domain, client)
    for path in PAGES:
        url = f"https://{domain}/{path}".rstrip("/")
        if not robots.can_fetch(USER_AGENT, url):
            continue
        try:
            r = client.get(url)
        except httpx.HTTPError:
            continue
        if r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
            continue
        title, text = _page_text(r.text)
        key = text[:500]
        if len(text) < 200 or key in seen:  # skip empty pages and redirects to the homepage
            continue
        seen.add(key)
        sources.append(Source(id="", url=str(r.url), title=title or path or "Home", kind="website", text=text[:PAGE_CHARS]))
    return sources


def fetch_news(query: str, client: httpx.Client, limit: int = 8) -> list[Source]:
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    try:
        r = client.get(url)
        r.raise_for_status()
        root = ElementTree.fromstring(r.content)
    except (httpx.HTTPError, ElementTree.ParseError):
        return []
    out = []
    for item in root.iter("item"):
        title = item.findtext("title", "")
        desc = BeautifulSoup(item.findtext("description", ""), "html.parser").get_text(" ")
        date = item.findtext("pubDate", "")
        out.append(
            Source(id="", url=item.findtext("link", ""), title=title, kind="news", text=f"{title}. {date}. {desc}"[:800])
        )
        if len(out) >= limit:
            break
    return out


def load_fixture(domain: str) -> list[Source] | None:
    path = FIXTURES_DIR / f"{domain}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return [Source(id="", kind="fixture", **s) for s in data["sources"]]


def gather_sources(domain: str, settings: Settings) -> list[Source]:
    sources = load_fixture(domain)
    if sources is None:
        if settings.offline:
            raise ValueError(f"OFFLINE=true and no fixture for {domain}. Fixtures: data/fixtures/")
        with httpx.Client(timeout=10, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
            sources = fetch_website(domain, client)
            sources += fetch_news(f'"{domain}" OR "{domain.split(".")[0]}"', client)
    # Trim to the total budget and number the sources S1, S2, ...
    trimmed, used = [], 0
    for s in sources:
        if used >= TOTAL_CHARS:
            break
        s.text = s.text[: TOTAL_CHARS - used]
        used += len(s.text)
        trimmed.append(s)
    for i, s in enumerate(trimmed, 1):
        s.id = f"S{i}"
    return trimmed


# --------------------------------------------------------------- grounding
_PUNCT = str.maketrans({c: " " for c in string.punctuation + "“”‘’—–"})


def _norm(t: str) -> str:
    return " ".join(t.lower().translate(_PUNCT).split())


def is_grounded(quote: str, source_text: str, threshold: float = 0.9) -> bool:
    """True if the quote appears in the source (exactly, or as a near-verbatim span)."""
    q, s = _norm(quote), _norm(source_text)
    if len(q) < 12:
        return False
    if q in s:
        return True
    m = SequenceMatcher(None, s, q, autojunk=False).find_longest_match(0, len(s), 0, len(q))
    return m.size / len(q) >= threshold


# --------------------------------------------------------------- research
SYSTEM = """You are a B2B account researcher for a sales team.
Use ONLY the numbered SOURCES. Do not use outside knowledge.
A "signal" is a recent, specific, sales-relevant fact: hiring, funding, launches, expansion,
leadership changes, new partnerships, tech adoption, pain points stated publicly.
For every signal, copy a short verbatim quote (8-30 words) from the source that proves it.
If the sources do not support a field, write "unknown". Return JSON only."""

PROMPT = """Company domain: {domain}

SOURCES:
{sources}

Return JSON with this shape:
{{
  "company_name": str,
  "summary": "2-3 sentences: what they sell and to whom",
  "industry": str,
  "employee_estimate": str or null,
  "signals": [
    {{"title": "short headline", "detail": "1 sentence on why it matters for outreach",
      "source_id": "S#", "quote": "verbatim text from that source"}}
  ]
}}
List at most 5 signals, most useful first. Spread them across sources: use at most 2 signals
from the same source, and prefer the company's own pages and dated news."""


def format_sources(sources: list[Source]) -> str:
    return "\n\n".join(f"[{s.id}] {s.title} ({s.url})\n{s.text}" for s in sources)


def research_account(domain: str, llm: BaseLLM, settings: Settings) -> Research:
    domain = normalize_domain(domain)
    sources = gather_sources(domain, settings)
    if not sources:
        raise ValueError(f"Could not read any public pages for {domain}.")
    res = llm.complete(
        SYSTEM,
        PROMPT.format(domain=domain, sources=format_sources(sources)),
        task="research",
        meta={"domain": domain, "sources": [s.model_dump() for s in sources]},
        max_tokens=1800,
    )
    data = parse_json(res.text)
    by_id = {s.id: s for s in sources}
    signals, per_source = [], {}
    for raw in data.get("signals", []):
        if len(signals) == 5:
            break
        sig = Signal(**{k: str(raw.get(k, "")) for k in ("title", "detail", "source_id", "quote")})
        per_source[sig.source_id] = per_source.get(sig.source_id, 0) + 1
        if per_source[sig.source_id] > MAX_SIGNALS_PER_SOURCE:
            continue
        src = by_id.get(sig.source_id)
        sig.grounded = bool(src and is_grounded(sig.quote, src.text))
        signals.append(sig)
    return Research(
        domain=domain,
        company_name=data.get("company_name") or domain,
        summary=data.get("summary", ""),
        industry=data.get("industry", "unknown"),
        employee_estimate=data.get("employee_estimate"),
        signals=signals,
        sources=sources,
        model=res.model,
        cost_usd=res.cost_usd,
        latency_s=res.latency_s,
    )

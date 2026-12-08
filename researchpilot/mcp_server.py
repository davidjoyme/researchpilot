"""MCP server: exposes ResearchPilot to Claude Desktop, Cursor or any MCP client.

Run:  python -m researchpilot.mcp_server
Tools: research_account(domain), score_fit(domain), draft_opener(domain, contact_name, contact_title)
Results are cached, so calling score_fit after research_account costs nothing extra.
Sending and CRM writes are deliberately NOT exposed as tools.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer  # mcp 2.x (FastMCP was renamed)

from .schemas import Contact
from .personalize import draft_opener as _draft_opener
from .pipeline import run_account
from .llm import get_llm

mcp = MCPServer("researchpilot", instructions="Account research, ICP fit scoring and grounded cold-email openers.")


@mcp.tool()
def research_account(domain: str) -> dict:
    """Research a company by its domain (e.g. "hubspot.com"). Returns a summary and
    sales signals, each with a verbatim quote and the source URL it came from."""
    r = run_account(domain).research
    return {
        "company": r.company_name,
        "summary": r.summary,
        "industry": r.industry,
        "signals": [
            {"title": s.title, "detail": s.detail, "quote": s.quote, "verified": s.grounded,
             "source": (r.source(s.source_id).url if r.source(s.source_id) else None)}
            for s in r.signals
        ],
    }


@mcp.tool()
def score_fit(domain: str) -> dict:
    """Score how well a company fits the ideal customer profile (0-100, tier A/B/C),
    with reasoning for each criterion."""
    f = run_account(domain).fit
    return {
        "score": f.score,
        "tier": f.tier,
        "summary": f.summary,
        "criteria": [{"name": c.name, "weight": c.weight, "score": c.score, "reasoning": c.reasoning} for c in f.criteria],
    }


@mcp.tool()
def draft_opener(domain: str, contact_name: str, contact_title: str) -> dict:
    """Draft a one-sentence cold email opener for a named person at the company.
    The opener must reference a verified signal from the research."""
    run = run_account(domain)
    first, _, last = contact_name.strip().partition(" ")
    contact = Contact(first_name=first, last_name=last, title=contact_title, email=None,
                      company=run.research.company_name, domain=run.research.domain, synthetic=False)
    o = _draft_opener(contact, run.research, get_llm(run.model_key))
    return {"opener": o.text, "signal_used": o.signal_title, "verified": o.grounded, "issues": o.issues}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()

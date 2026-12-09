"""Step 4: find the right people and titles.

Demo mode (the default) makes up contacts on subdomains of example.com, a domain
reserved by IANA for documentation (RFC 2606) that accepts no mail. CRMs accept
the address format, but nothing downstream can ever reach a real inbox. With DEMO_MODE=false and an
Apollo master key, it uses Apollo's People API Search, which uses no credits
and returns no email addresses.
"""
from __future__ import annotations

import hashlib
import sys
import re

import httpx

from .config import Settings
from .schemas import Contact, Research

APOLLO_SEARCH_URL = "https://api.apollo.io/api/v1/mixed_people/api_search"

FIRST = ["Jordan", "Priya", "Marcus", "Elena", "Sam", "Aisha", "Daniel", "Mei", "Lucas", "Nora", "Omar", "Grace"]
LAST = ["Lee", "Patel", "Okafor", "Rossi", "Rivera", "Khan", "Novak", "Chen", "Silva", "Berg", "Haddad", "Walsh"]


def synthetic_contacts(research: Research, titles: list[str], limit: int = 3) -> list[Contact]:
    slug = re.sub(r"[^a-z0-9]", "", research.domain.split(".")[0]) or "company"
    seed = int(hashlib.sha256(research.domain.encode()).hexdigest(), 16)
    out = []
    for i, title in enumerate(titles[:limit]):
        first = FIRST[(seed + i * 5) % len(FIRST)]
        last = LAST[(seed // 7 + i * 11) % len(LAST)]
        out.append(
            Contact(
                first_name=first,
                last_name=last,
                title=title,
                email=f"{first}.{last}@{slug}.example.com".lower(),
                company=research.company_name,
                domain=research.domain,
                synthetic=True,
            )
        )
    return out


def apollo_contacts(research: Research, titles: list[str], api_key: str, limit: int = 3) -> list[Contact]:
    params = [("q_organization_domains_list[]", research.domain), ("per_page", str(limit)), ("page", "1")]
    params += [("person_titles[]", t) for t in titles]
    r = httpx.post(
        APOLLO_SEARCH_URL,
        params=params,
        headers={"X-Api-Key": api_key, "Accept": "application/json", "Cache-Control": "no-cache"},
        timeout=20,
    )
    if r.status_code >= 400:
        # Surface Apollo's own reason (e.g. API_INACCESSIBLE) instead of a bare status code.
        raise httpx.HTTPStatusError(f"Apollo {r.status_code}: {r.text[:200]}", request=r.request, response=r)
    out = []
    for p in r.json().get("people", [])[:limit]:
        out.append(
            Contact(
                first_name=p.get("first_name") or "",
                # Search results often obfuscate the last name; that is fine for a demo.
                last_name=p.get("last_name") or p.get("last_name_obfuscated") or "",
                title=p.get("title") or "",
                email=None,  # People API Search never returns emails, by design
                company=research.company_name,
                domain=research.domain,
                synthetic=False,
            )
        )
    return out


def find_contacts(research: Research, icp: dict, settings: Settings, limit: int = 3) -> tuple[list[Contact], str]:
    """Returns (contacts, where they came from)."""
    titles = icp.get("target_titles", [])
    if settings.demo_mode or not settings.apollo_api_key:
        return synthetic_contacts(research, titles, limit), "synthetic (demo mode)"
    try:
        found = apollo_contacts(research, titles, settings.apollo_api_key, limit)
    except httpx.HTTPError as exc:
        print(f"[apollo] falling back to synthetic contacts: {exc}", file=sys.stderr)  # stdout is reserved for MCP
        return synthetic_contacts(research, titles, limit), "synthetic (Apollo unavailable)"
    if not found:
        return synthetic_contacts(research, titles, limit), "synthetic (no Apollo matches)"
    return found, "apollo"
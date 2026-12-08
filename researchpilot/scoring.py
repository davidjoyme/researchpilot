"""Step 3: score fit against the ICP.

The model rates each criterion 0-1 with written reasoning; the weighted total
and the tier are computed in code, so the score is reproducible and auditable.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from .llm import BaseLLM, parse_json
from .schemas import CriterionScore, FitScore, Research


@lru_cache
def load_icp(path: str | Path) -> dict:
    with open(path) as fh:
        icp = yaml.safe_load(fh)
    total = sum(c["weight"] for c in icp["criteria"])
    if abs(total - 1.0) > 1e-6:
        raise ValueError(f"ICP weights must sum to 1.0 (got {total})")
    return icp


SYSTEM = """You score B2B accounts against an ideal customer profile (ICP).
Judge ONLY from the research provided. Missing evidence means a low score, not a guess.
Return JSON only."""

PROMPT = """ICP: {icp_name}

CRITERIA:
{criteria}

RESEARCH ON {company} ({domain}):
{research_text}

For each criterion return a score from 0 to 1 (0 = clearly no or no evidence, 0.5 = partial
or indirect evidence, 1 = clear evidence) and one sentence of reasoning that cites the evidence.
{{"criteria": [{{"name": str, "score": float, "reasoning": str}}], "summary": "one sentence verdict"}}"""


def research_text(r: Research) -> str:
    lines = [f"Summary: {r.summary}", f"Industry: {r.industry}", f"Employees: {r.employee_estimate or 'unknown'}"]
    lines += [f"Signal: {s.title}. {s.detail} (quote: \"{s.quote}\")" for s in r.signals if s.grounded]
    # Include raw source text too, so criteria like "outbound motion" can be judged from the site itself.
    lines += [f"[{s.id}] {s.text[:1200]}" for s in r.sources]
    return "\n".join(lines)


def tier_for(score: int, icp: dict) -> str:
    if score >= icp["tiers"]["A"]:
        return "A"
    if score >= icp["tiers"]["B"]:
        return "B"
    return "C"


def score_fit(r: Research, icp: dict, llm: BaseLLM) -> FitScore:
    criteria_txt = "\n".join(f"- {c['name']} (weight {c['weight']}): {c['description']}" for c in icp["criteria"])
    text = research_text(r)
    res = llm.complete(
        SYSTEM,
        PROMPT.format(icp_name=icp["name"], criteria=criteria_txt, company=r.company_name, domain=r.domain, research_text=text),
        task="score",
        meta={"icp": icp, "research_text": text},
        max_tokens=900,
    )
    data = parse_json(res.text)
    returned = {c.get("name"): c for c in data.get("criteria", [])}
    scored = []
    for c in icp["criteria"]:
        got = returned.get(c["name"], {})
        value = min(1.0, max(0.0, float(got.get("score", 0) or 0)))
        scored.append(
            CriterionScore(name=c["name"], weight=c["weight"], score=value, reasoning=got.get("reasoning", "Not scored by model."))
        )
    total = round(100 * sum(c.weight * c.score for c in scored))
    return FitScore(
        domain=r.domain,
        score=total,
        tier=tier_for(total, icp),
        criteria=scored,
        summary=data.get("summary", ""),
        model=res.model,
        cost_usd=res.cost_usd,
        latency_s=res.latency_s,
    )

"""Runs steps 2-5 for one account, with caching and the daily caps.

CRM sync, Clay, sending and replies are separate calls, so the app and the MCP
server only do them when asked.
"""
from __future__ import annotations

import time

from pydantic import BaseModel

from .config import Settings, load_settings
from .contacts import find_contacts
from .llm import get_llm
from .personalize import build_email, draft_opener
from .research import normalize_domain, research_account
from .schemas import Contact, Email, FitScore, Opener, Research
from .scoring import load_icp, score_fit
from .store import Store


class AccountRun(BaseModel):
    research: Research
    fit: FitScore
    contacts: list[Contact]
    contact_source: str
    openers: list[Opener]
    emails: list[Email | None]  # aligned with contacts; None when no opener could be written
    model_key: str
    total_cost_usd: float
    seconds: float
    cached: bool = False


def cache_key(model_key: str, domain: str) -> str:
    return f"run:{model_key}:{domain}"


def get_store(settings: Settings | None = None) -> Store:
    settings = settings or load_settings()
    return Store(settings.db_path)


def run_account(
    domain: str,
    model_key: str | None = None,
    *,
    settings: Settings | None = None,
    store: Store | None = None,
    use_cache: bool = True,
    enforce_caps: bool = True,
) -> AccountRun:
    settings = settings or load_settings()
    store = store or get_store(settings)
    model_key = model_key or settings.default_model
    domain = normalize_domain(domain)

    key = cache_key(model_key, domain)
    if use_cache:
        hit = store.cache_get(key, settings.cache_ttl_hours)
        if hit:
            return AccountRun(**{**hit, "cached": True})

    if enforce_caps:
        store.check_budget(settings.daily_run_cap, settings.daily_spend_limit_usd)

    start = time.perf_counter()
    llm = get_llm(model_key)
    icp = load_icp(str(settings.icp_path))
    research = research_account(domain, llm, settings)
    fit = score_fit(research, icp, llm)
    contacts, source = find_contacts(research, icp, settings)
    openers = [draft_opener(c, research, llm) for c in contacts]
    emails = [build_email(c, o, research) if o.text else None for c, o in zip(contacts, openers)]
    total = research.cost_usd + fit.cost_usd + sum(o.cost_usd for o in openers)

    run = AccountRun(
        research=research, fit=fit, contacts=contacts, contact_source=source, openers=openers, emails=emails,
        model_key=model_key, total_cost_usd=round(total, 6), seconds=round(time.perf_counter() - start, 2),
    )
    store.record_usage(total)
    store.cache_set(key, run.model_dump(exclude={"cached"}))
    return run


def cached_examples(store: Store, model_key: str | None = None) -> list[str]:
    """Domains with a cached run, for the app's instant examples."""
    prefix = f"run:{model_key}:" if model_key else "run:"
    return sorted({k.split(":", 2)[2] for k in store.cache_keys(prefix)})

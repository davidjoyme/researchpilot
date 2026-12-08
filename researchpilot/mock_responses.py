"""Deterministic responses for the offline MockLLM.

These are heuristics, not intelligence: they exist so tests, CI and the keyless
demo exercise the whole pipeline. Real numbers come from real models.
"""
from __future__ import annotations

import re

TRIGGER_WORDS = ("hiring", "raised", "series", "launch", "expan", "opened", "acquir", "partner", "new ")


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if 30 <= len(p.strip()) <= 260]


def research(meta: dict) -> dict:
    sources = meta["sources"]
    first = _sentences(sources[0]["text"]) if sources else []
    name = meta["domain"].split(".")[0].replace("-", " ").title()
    signals = []
    for src in sources:
        for sent in _sentences(src["text"]):
            if any(w in sent.lower() for w in TRIGGER_WORDS):
                signals.append(
                    {
                        "title": " ".join(sent.split()[:8]).rstrip(",.;:"),
                        "detail": sent,
                        "source_id": src["id"],
                        "quote": sent,
                    }
                )
                break
        if len(signals) == 4:
            break
    all_text = " ".join(s["text"] for s in sources).lower()
    industry = "B2B software" if any(k in all_text for k in ("saas", "platform", "software")) else "Other"
    return {
        "company_name": name,
        "summary": first[0] if first else f"{name} company.",
        "industry": industry,
        "employee_estimate": None,
        "signals": signals,
    }


def score(meta: dict) -> dict:
    text = meta["research_text"].lower()
    out = []
    for c in meta["icp"]["criteria"]:
        hits = [k for k in c.get("keywords", []) if k.lower() in text]
        value = min(1.0, len(hits) / 2)
        out.append(
            {
                "name": c["name"],
                "score": value,
                "reasoning": f"Matched {', '.join(hits)}." if hits else "No supporting evidence in research.",
            }
        )
    return {"criteria": out, "summary": "Keyword-based mock score."}


def opener(meta: dict) -> dict:
    sig = meta["signals"][0]
    first = meta["contact"]["first_name"]
    title = sig["title"].rstrip(".")
    return {
        "signal_index": sig["index"],
        "opener": f"{first}, saw the news that {title[0].lower() + title[1:]} and wondered how your team is handling the extra pipeline.",
    }


REPLY_TEMPLATES = {
    "interested": "Thanks {first}, timing is actually good. Can you send a couple of times next week?",
    "objection": "We already use a tool for this and budgets are locked until Q3. What makes yours different?",
    "referral": "I'm not the right person for this. You'll want to talk to Sam Rivera, who runs RevOps.",
    "out_of_office": "I'm out of the office until Monday with limited access to email.",
    "not_interested": "Not a priority for us right now, thanks.",
    "unsubscribe": "Please remove me from your list.",
}


def simulate_reply(meta: dict) -> dict:
    return {"reply": REPLY_TEMPLATES[meta["intent"]].format(first=meta.get("sender_first", "there"))}


def classify_reply(meta: dict) -> dict:
    t = meta["text"].lower()
    rules = [
        ("unsubscribe", ("remove me", "unsubscribe", "stop emailing")),
        ("out_of_office", ("out of the office", "out of office", "on leave", "limited access")),
        ("referral", ("not the right person", "talk to", "reach out to")),
        ("interested", ("send a couple of times", "let's talk", "book", "interested", "timing is")),
        ("objection", ("already use", "budget", "what makes", "too expensive")),
        ("not_interested", ("not a priority", "not interested", "no thanks")),
    ]
    for label, keys in rules:
        if any(k in t for k in keys):
            return {"label": label, "confidence": 0.8, "summary": meta["text"][:120]}
    return {"label": "not_interested", "confidence": 0.3, "summary": meta["text"][:120]}

"""Step 5: write a first line that refers to a real, verified signal.

Only grounded signals (quote found in the source) are offered to the model, and
the result is checked in code: it must point at one of those signals, stay
short, and avoid stock phrases.
"""
from __future__ import annotations

from .llm import BaseLLM, parse_json
from .schemas import Contact, Email, Opener, Research

MAX_WORDS = 35
BANNED = (
    "i hope this finds you well",
    "i hope this email finds you",
    "i came across your profile",
    "quick question",
    "touch base",
    "synergy",
    "i wanted to reach out",
)

SYSTEM = """You write the first line of a cold sales email.
Rules: one sentence, at most 30 words, refer to ONE specific signal from the list,
sound like a thoughtful person (no flattery, no hype, no exclamation marks),
connect the signal to a likely priority for this person's role. Return JSON only."""

PROMPT = """Prospect: {name}, {title} at {company}
What we sell: {pitch}

Verified signals about {company}:
{signals}

Return: {{"signal_index": <number of the signal you used>, "opener": "<the sentence>"}}"""

DEFAULT_PITCH = "a tool that researches accounts and drafts personalized outreach for sales teams"


def check_opener(text: str) -> list[str]:
    issues = []
    words = len(text.split())
    if words > MAX_WORDS:
        issues.append(f"too long ({words} words)")
    low = text.lower()
    issues += [f"stock phrase: '{b}'" for b in BANNED if b in low]
    if "!" in text:
        issues.append("exclamation mark")
    return issues


def draft_opener(contact: Contact, research: Research, llm: BaseLLM, pitch: str = DEFAULT_PITCH) -> Opener:
    grounded = [(i, s) for i, s in enumerate(research.signals, 1) if s.grounded]
    if not grounded:
        return Opener(
            contact_email=contact.email, text="", signal_index=0, signal_title="",
            grounded=False, issues=["no verified signals to reference"], model="", cost_usd=0,
        )
    signals_txt = "\n".join(f"{i}. {s.title}: {s.detail}" for i, s in grounded)
    res = llm.complete(
        SYSTEM,
        PROMPT.format(name=contact.full_name, title=contact.title, company=research.company_name, pitch=pitch, signals=signals_txt),
        task="opener",
        meta={
            "contact": contact.model_dump(),
            "signals": [{"index": i, **s.model_dump()} for i, s in grounded],
            "company": research.company_name,
        },
        max_tokens=300,
    )
    data = parse_json(res.text)
    text = " ".join(str(data.get("opener", "")).split())
    idx = int(data.get("signal_index", 0) or 0)
    valid = {i: s for i, s in grounded}
    issues = check_opener(text)
    if idx not in valid:
        issues.append("does not reference a verified signal")
    return Opener(
        contact_email=contact.email,
        text=text,
        signal_index=idx,
        signal_title=valid[idx].title if idx in valid else "",
        grounded=idx in valid,
        issues=issues,
        model=res.model,
        cost_usd=res.cost_usd,
    )


def build_email(contact: Contact, opener: Opener, research: Research, sender: str = "Alex") -> Email:
    body = (
        f"Hi {contact.first_name},\n\n"
        f"{opener.text}\n\n"
        f"We help teams like {research.company_name}'s research accounts in seconds instead of hours, "
        f"with every claim cited. Worth a 15-minute look?\n\n"
        f"{sender}\n\n"
        "---\nNot relevant? Reply 'unsubscribe' and you won't hear from me again."
    )
    return Email(to=contact.email or "", subject=f"{research.company_name} + faster account research", body=body)

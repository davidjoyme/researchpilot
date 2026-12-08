"""Step 7: reply handling, tested with simulated prospects.

`simulate_reply` has the model play the prospect with a chosen intent, so the
whole loop (classify -> suppress if needed -> alert Slack/n8n) runs without
emailing anyone. The same `handle_reply` would process a real reply.
"""
from __future__ import annotations

from .config import Settings
from .llm import BaseLLM, parse_json
from .notify import send_reply_alert
from .schemas import Contact, Email
from .store import Store

LABELS = ("interested", "objection", "referral", "out_of_office", "not_interested", "unsubscribe")

NEXT_STEP = {
    "interested": "Reply within the hour with two time slots.",
    "objection": "Answer the objection with one proof point; don't push for a meeting yet.",
    "referral": "Thank them and email the person they named, mentioning the referral.",
    "out_of_office": "Pause the sequence until they're back.",
    "not_interested": "Stop the sequence; revisit in 6 months if a new signal appears.",
    "unsubscribe": "Added to the suppression list. Never email again.",
}

SIM_SYSTEM = """You role-play a busy B2B buyer replying to a cold email. Write like a real person:
short, plain, sometimes terse. Return JSON only: {"reply": "..."}"""

SIM_PROMPT = """You are {name}, {title} at {company}. You received this email:

Subject: {subject}
{body}

Write your reply. Your intent: {intent}. ({hint})"""

INTENT_HINTS = {
    "interested": "you want to talk; suggest or ask for times",
    "objection": "raise one concrete objection: existing tool, budget, or timing",
    "referral": "say you're not the right person and name a colleague",
    "out_of_office": "an automatic out-of-office message",
    "not_interested": "a polite no",
    "unsubscribe": "ask to be removed from the list",
}

CLS_SYSTEM = """You classify replies to sales emails. Labels:
interested, objection, referral, out_of_office, not_interested, unsubscribe.
Any request to stop emailing is "unsubscribe". Return JSON only:
{"label": "...", "confidence": 0-1, "summary": "one line"}"""


def simulate_reply(contact: Contact, email: Email, intent: str, llm: BaseLLM) -> str:
    if intent not in LABELS:
        raise ValueError(f"intent must be one of {LABELS}")
    res = llm.complete(
        SIM_SYSTEM,
        SIM_PROMPT.format(name=contact.full_name, title=contact.title, company=contact.company,
                          subject=email.subject, body=email.body, intent=intent, hint=INTENT_HINTS[intent]),
        task="simulate_reply",
        meta={"intent": intent, "sender_first": "Alex"},
        max_tokens=250,
    )
    return str(parse_json(res.text).get("reply", "")).strip()


def classify_reply(text: str, llm: BaseLLM) -> dict:
    res = llm.complete(CLS_SYSTEM, f"Reply:\n{text}", task="classify_reply", meta={"text": text}, max_tokens=150)
    data = parse_json(res.text)
    label = data.get("label", "not_interested")
    if label not in LABELS:
        label = "not_interested"
    return {"label": label, "confidence": float(data.get("confidence", 0) or 0), "summary": data.get("summary", ""),
            "cost_usd": res.cost_usd}


def handle_reply(contact: Contact, reply: str, llm: BaseLLM, settings: Settings, store: Store, *, simulated: bool) -> dict:
    cls = classify_reply(reply, llm)
    if cls["label"] == "unsubscribe" and contact.email:
        store.suppress(contact.email, "replied unsubscribe")
    event = {
        "simulated": simulated,
        "contact": {"name": contact.full_name, "title": contact.title, "company": contact.company, "email": contact.email},
        "reply": reply,
        "classification": cls,
        "next_step": NEXT_STEP[cls["label"]],
    }
    event["alert"] = send_reply_alert(event, settings)
    store.log("reply", event)
    return event

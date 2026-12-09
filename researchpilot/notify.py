"""Outbound hand-offs: Slack alerts, the optional n8n webhook, and the Clay table webhook."""
from __future__ import annotations

import httpx

from .config import Settings
from .schemas import FitScore, Opener, Research

LABEL_EMOJI = {
    "interested": ":large_green_circle:",
    "referral": ":arrow_right:",
    "objection": ":large_yellow_circle:",
    "out_of_office": ":palm_tree:",
    "not_interested": ":white_circle:",
    "unsubscribe": ":no_entry:",
}


def _post(url: str, payload: dict, headers: dict | None = None) -> dict:
    try:
        r = httpx.post(url, json=payload, headers=headers, timeout=15)
        return {"ok": r.status_code < 400, "status": r.status_code}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": str(exc)}


def slack_message(event: dict) -> dict:
    c = event["contact"]
    label = event["classification"]["label"]
    return {
        "text": f"{LABEL_EMOJI.get(label, '')} {label.replace('_', ' ').title()} reply from {c['name']} ({c['title']}, {c['company']})",
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": (
                f"{LABEL_EMOJI.get(label, '')} *{label.replace('_', ' ').title()}* reply from "
                f"*{c['name']}*, {c['title']} at {c['company']}\n>{event['reply'][:500]}"
            )}},
            {"type": "context", "elements": [{"type": "mrkdwn", "text": (
                f"Suggested next step: {event['next_step']}"
                + ("  ·  _simulated reply (demo)_" if event.get("simulated") else "")
            )}]},
        ],
    }


def send_reply_alert(event: dict, settings: Settings) -> dict:
    """n8n gets the raw event (it builds its own Slack message); otherwise post to Slack directly."""
    if settings.n8n_webhook_url:
        return {"channel": "n8n", **_post(settings.n8n_webhook_url, event)}
    if settings.slack_webhook_url:
        return {"channel": "slack", **_post(settings.slack_webhook_url, slack_message(event))}
    return {"channel": "none", "ok": False, "preview": slack_message(event)}


def clay_row(r: Research, fit: FitScore, openers: list[Opener]) -> dict:
    top = r.grounded_signals[:3]
    return {
        "domain": r.domain,
        "company_name": r.company_name,
        "summary": r.summary,
        "industry": r.industry,
        "fit_score": fit.score,
        "fit_tier": fit.tier,
        "fit_summary": fit.summary,
        **{f"signal_{i}": s.title for i, s in enumerate(top, 1)},
        **{f"signal_{i}_source": (r.source(s.source_id).url if r.source(s.source_id) else "") for i, s in enumerate(top, 1)},
        "opener": next((o.text for o in openers if o.text), ""),
        "model": r.model,
    }


def push_to_clay(r: Research, fit: FitScore, openers: list[Opener], settings: Settings) -> dict:
    row = clay_row(r, fit, openers)
    if not settings.clay_webhook_url or settings.demo_mode:
        return {"ok": False, "skipped": "no CLAY_WEBHOOK_URL" if not settings.clay_webhook_url else "demo mode", "row": row}
    # Same domain again updates its existing row instead of adding a duplicate.
    headers = {"x-clay-webhook-idempotency-key": f"researchpilot-{r.domain}"}
    if settings.clay_webhook_token:
        headers["x-clay-webhook-auth"] = settings.clay_webhook_token
    return {**_post(settings.clay_webhook_url, row, headers), "row": row}
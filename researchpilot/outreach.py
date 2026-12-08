"""Sending, with the guardrails in code rather than in a README promise.

Modes:
  dry_run  (default) build the exact Instantly API payload and show it; send nothing
  sandbox  deliver to a local Mailpit inbox (SMTP on localhost:1025); nothing leaves your machine
  live     call Instantly; needs ALLOW_LIVE_SEND=true and an allowlisted recipient domain

Every mode refuses: missing emails, suppressed addresses, and (sandbox/live)
domains outside RECIPIENT_ALLOWLIST. DEMO_MODE forces dry_run.
"""
from __future__ import annotations

import smtplib
from dataclasses import dataclass
from email.message import EmailMessage

import httpx

from .config import Settings
from .schemas import Contact, Email
from .store import Store

INSTANTLY_LEADS_URL = "https://api.instantly.ai/api/v2/leads"


class SendBlocked(Exception):
    pass


@dataclass
class SendResult:
    mode: str
    sent: bool
    detail: str
    payload: dict


def instantly_payload(contact: Contact, email: Email, campaign_id: str | None) -> dict:
    return {
        "campaign": campaign_id or "<INSTANTLY_CAMPAIGN_ID>",
        "email": email.to,
        "first_name": contact.first_name,
        "last_name": contact.last_name,
        "company_name": contact.company,
        "website": contact.domain,
        "personalization": email.body.split("\n\n")[1] if "\n\n" in email.body else email.body,
        "custom_variables": {"title": contact.title, "subject": email.subject},
    }


def effective_mode(settings: Settings) -> str:
    return "dry_run" if settings.demo_mode else settings.send_mode


def allowed_domain(address: str, allowlist: tuple[str, ...]) -> bool:
    domain = address.rsplit("@", 1)[-1].lower()
    for entry in allowlist:
        entry = entry.lower()
        if entry.startswith("."):
            if domain.endswith(entry):
                return True
        elif domain == entry or domain.endswith("." + entry):
            return True
    return False


def check_guardrails(email: Email, settings: Settings, store: Store, mode: str) -> None:
    if not email.to:
        raise SendBlocked("No email address (Apollo search never returns emails, by design).")
    if store.is_suppressed(email.to):
        raise SendBlocked(f"{email.to} is on the suppression list.")
    if mode in ("sandbox", "live") and not allowed_domain(email.to, settings.recipient_allowlist):
        raise SendBlocked(f"{email.to} is not in RECIPIENT_ALLOWLIST {settings.recipient_allowlist}.")
    if mode == "live":
        if not settings.allow_live_send:
            raise SendBlocked("SEND_MODE=live but ALLOW_LIVE_SEND is not true.")
        if not (settings.instantly_api_key and settings.instantly_campaign_id):
            raise SendBlocked("Live sending needs INSTANTLY_API_KEY and INSTANTLY_CAMPAIGN_ID.")


def send(contact: Contact, email: Email, settings: Settings, store: Store) -> SendResult:
    mode = effective_mode(settings)
    payload = instantly_payload(contact, email, settings.instantly_campaign_id)
    try:
        check_guardrails(email, settings, store, mode)
    except SendBlocked as exc:
        store.log("send_blocked", {"to": email.to, "mode": mode, "reason": str(exc)})
        return SendResult(mode, False, f"Blocked: {exc}", payload)

    if mode == "dry_run":
        store.log("send_dry_run", {"to": email.to, "payload": payload})
        return SendResult(mode, False, "Dry run: this is the request that would go to Instantly.", payload)

    if mode == "sandbox":
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings.from_email, email.to, email.subject
        msg.set_content(email.body)
        try:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
                smtp.send_message(msg)
        except OSError as exc:
            return SendResult(mode, False, f"Mailpit not reachable at {settings.smtp_host}:{settings.smtp_port} ({exc}). Run: docker compose up -d mailpit", payload)
        store.log("send_sandbox", {"to": email.to})
        return SendResult(mode, True, f"Delivered to Mailpit. Open http://localhost:8025 to see it.", payload)

    r = httpx.post(
        INSTANTLY_LEADS_URL,
        json=payload,
        headers={"Authorization": f"Bearer {settings.instantly_api_key}"},
        timeout=20,
    )
    store.log("send_live", {"to": email.to, "status": r.status_code})
    return SendResult(mode, r.status_code < 400, f"Instantly responded {r.status_code}", payload)

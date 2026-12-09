"""Settings, read from environment variables (and a .env file if present).

Safety defaults: SEND_MODE=dry_run, DEMO_MODE=true. Nothing is ever sent to a
real inbox unless you change BOTH of those and add the domain to the allowlist.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
FIXTURES_DIR = DATA_DIR / "fixtures"

SEND_MODES = ("dry_run", "sandbox", "live")


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = re.split(r"\s+#", value, maxsplit=1)[0]  # drop inline comments
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# Load .env as soon as the package is imported, so every module (including the
# model clients) sees the keys no matter which function runs first.
_load_dotenv()


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(x.strip().lower() for x in raw.split(",") if x.strip())


@dataclass(frozen=True)
class Settings:
    # --- safety ---
    demo_mode: bool
    send_mode: str
    allow_live_send: bool
    recipient_allowlist: tuple[str, ...]
    daily_run_cap: int
    daily_spend_limit_usd: float
    # --- models ---
    default_model: str
    offline: bool
    # --- storage ---
    db_path: Path
    icp_path: Path
    cache_ttl_hours: int
    # --- integrations ---
    apollo_api_key: str | None
    hubspot_token: str | None
    sequencer: str  # instantly | smartlead
    instantly_api_key: str | None
    instantly_campaign_id: str | None
    smartlead_api_key: str | None
    smartlead_campaign_id: str | None
    smtp_host: str
    smtp_port: int
    from_email: str
    n8n_webhook_url: str | None
    slack_webhook_url: str | None
    clay_webhook_url: str | None
    clay_webhook_token: str | None
    # --- CRM ---
    crm: str  # none | hubspot | salesforce | both
    crm_dry_run: bool
    sf_domain: str | None
    sf_client_id: str | None
    sf_client_secret: str | None


def load_settings() -> Settings:
    _load_dotenv()
    send_mode = os.getenv("SEND_MODE", "dry_run").strip().lower()
    if send_mode not in SEND_MODES:
        raise ValueError(f"SEND_MODE must be one of {SEND_MODES}, got {send_mode!r}")
    return Settings(
        demo_mode=_bool("DEMO_MODE", True),
        send_mode=send_mode,
        allow_live_send=_bool("ALLOW_LIVE_SEND", False),
        # Domains we may email. example.com and .example are reserved (RFC 2606) and can
        # never reach a real person, so synthetic contacts can safely go to Mailpit.
        recipient_allowlist=_list("RECIPIENT_ALLOWLIST", "example.com,.example"),
        daily_run_cap=int(os.getenv("DAILY_RUN_CAP", "50")),
        daily_spend_limit_usd=float(os.getenv("DAILY_SPEND_LIMIT_USD", "2.00")),
        default_model=os.getenv("DEFAULT_MODEL", "qwen"),
        offline=_bool("OFFLINE", False),
        db_path=Path(os.getenv("DB_PATH", str(DATA_DIR / "researchpilot.db"))),
        icp_path=Path(os.getenv("ICP_PATH", str(ROOT / "icp.yaml"))),
        cache_ttl_hours=int(os.getenv("CACHE_TTL_HOURS", "168")),
        apollo_api_key=os.getenv("APOLLO_API_KEY") or None,
        hubspot_token=os.getenv("HUBSPOT_TOKEN") or None,
        sequencer=os.getenv("SEQUENCER", "instantly").strip().lower(),
        instantly_api_key=os.getenv("INSTANTLY_API_KEY") or None,
        instantly_campaign_id=os.getenv("INSTANTLY_CAMPAIGN_ID") or None,
        smartlead_api_key=os.getenv("SMARTLEAD_API_KEY") or None,
        smartlead_campaign_id=os.getenv("SMARTLEAD_CAMPAIGN_ID") or None,
        smtp_host=os.getenv("SMTP_HOST", "localhost"),
        smtp_port=int(os.getenv("SMTP_PORT", "1025")),
        from_email=os.getenv("FROM_EMAIL", "demo@researchpilot.example"),
        n8n_webhook_url=os.getenv("N8N_WEBHOOK_URL") or None,
        slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL") or None,
        clay_webhook_url=os.getenv("CLAY_WEBHOOK_URL") or None,
        clay_webhook_token=os.getenv("CLAY_WEBHOOK_TOKEN") or None,
        crm=os.getenv("CRM", "hubspot").strip().lower(),
        # Writes to the CRM only when this is false AND the CRM's keys are set.
        crm_dry_run=_bool("CRM_DRY_RUN", True),
        sf_domain=(os.getenv("SF_DOMAIN") or "").removeprefix("https://").strip("/") or None,
        sf_client_id=os.getenv("SF_CLIENT_ID") or None,
        sf_client_secret=os.getenv("SF_CLIENT_SECRET") or None,
    )
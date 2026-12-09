import pytest


@pytest.fixture(autouse=True)
def safe_env(monkeypatch, tmp_path):
    """Every test runs offline, in demo mode, with a throwaway database and no keys."""
    monkeypatch.setenv("OFFLINE", "true")
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("SEND_MODE", "dry_run")
    monkeypatch.setenv("CRM", "both")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    for key in ("HUBSPOT_TOKEN", "SF_CLIENT_ID", "SF_CLIENT_SECRET", "SF_DOMAIN", "SLACK_WEBHOOK_URL",
                "N8N_WEBHOOK_URL", "CLAY_WEBHOOK_URL", "APOLLO_API_KEY", "INSTANTLY_API_KEY",
                "INSTANTLY_CAMPAIGN_ID", "SMARTLEAD_API_KEY", "SMARTLEAD_CAMPAIGN_ID", "ALLOW_LIVE_SEND"):
        monkeypatch.setenv(key, "")
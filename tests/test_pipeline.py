import pytest

from researchpilot.config import load_settings
from researchpilot.crm import sync_all
from researchpilot.outreach import allowed_domain, send
from researchpilot.pipeline import run_account
from researchpilot.replies import LABELS, handle_reply, simulate_reply
from researchpilot.research import is_grounded, normalize_domain
from researchpilot.llm import get_llm, parse_json
from researchpilot.store import BudgetExceeded, Store


def run():
    s = load_settings()
    return s, Store(s.db_path), run_account("northwind.example", "mock", settings=s)


def test_full_run_offline():
    _, _, r = run()
    assert r.research.signals and all(sig.grounded for sig in r.research.signals)
    assert 0 <= r.fit.score <= 100 and r.fit.tier in "ABC"
    assert len(r.contacts) == 3 and all(c.email.endswith(".example.com") for c in r.contacts)
    assert all(o.grounded for o in r.openers)


def test_cache_hit():
    s, store, _ = run()
    again = run_account("northwind.example", "mock", settings=s, store=store)
    assert again.cached


def test_grounding_rejects_invented_quotes():
    src = "Northwind raised a $40 million Series B to expand into Europe."
    assert is_grounded("raised a $40 million Series B", src)
    assert not is_grounded("raised a $90 million Series C from Sequoia", src)


@pytest.mark.parametrize("raw,expected", [
    ("https://www.HubSpot.com/pricing", "hubspot.com"), ("stripe.com", "stripe.com")])
def test_normalize_domain(raw, expected):
    assert normalize_domain(raw) == expected


def test_bad_domain():
    with pytest.raises(ValueError):
        normalize_domain("not a domain")


def test_demo_mode_never_sends():
    s, store, r = run()
    res = send(r.contacts[0], r.emails[0], s, store)
    assert res.mode == "dry_run" and not res.sent
    assert res.payload["leads"][0]["email"].endswith(".example.com")


def test_live_blocked_without_explicit_permission(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("SEND_MODE", "live")
    s, store, r = run()
    res = send(r.contacts[0], r.emails[0], s, store)
    assert not res.sent and "Blocked" in res.detail


def test_allowlist():
    assert allowed_domain("a@acme.example", (".example",))
    assert allowed_domain("a@acme.example.com", ("example.com",))
    assert not allowed_domain("ceo@realcompany.com", (".example",))
    assert allowed_domain("me@mydomain.com", ("mydomain.com",))


def test_unsubscribe_suppresses_and_blocks_future_sends():
    s, store, r = run()
    c, e = r.contacts[0], r.emails[0]
    reply = simulate_reply(c, e, "unsubscribe", get_llm("mock"))
    event = handle_reply(c, reply, get_llm("mock"), s, store, simulated=True)
    assert event["classification"]["label"] == "unsubscribe"
    assert store.is_suppressed(c.email)
    assert "suppression" in send(c, e, s, store).detail


@pytest.mark.parametrize("intent", LABELS)
def test_mock_classifier_roundtrip(intent):
    s, store, r = run()
    reply = simulate_reply(r.contacts[0], r.emails[0], intent, get_llm("mock"))
    assert handle_reply(r.contacts[0], reply, get_llm("mock"), s, store, simulated=True)["classification"]["label"] == intent


def test_crm_dry_run_records_calls_without_secrets():
    s, _, r = run()
    results = sync_all(s, r.research, r.fit, r.contacts, r.openers)
    assert {x.crm for x in results} == {"hubspot", "salesforce"}
    for x in results:
        assert x.dry_run and x.error is None and x.actions
        assert "Authorization" not in str(x.actions)


def test_budget_cap(monkeypatch):
    monkeypatch.setenv("DAILY_RUN_CAP", "0")
    s = load_settings()
    with pytest.raises(BudgetExceeded):
        run_account("northwind.example", "mock", settings=s, use_cache=False)


def test_parse_json_handles_fences():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Sure! {"a": 2} hope that helps') == {"a": 2}


def test_instantly_payload_matches_bulk_add_api():
    s, _, r = run()
    from researchpilot.outreach import build_payload
    p = build_payload(r.contacts[0], r.emails[0], s)
    assert set(p) == {"campaign_id", "leads"} and p["leads"][0]["email"] == r.contacts[0].email


def test_smartlead_live_adds_lead_without_leaking_key(monkeypatch):
    import httpx
    from researchpilot import outreach
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("SEND_MODE", "live")
    monkeypatch.setenv("ALLOW_LIVE_SEND", "true")
    monkeypatch.setenv("SEQUENCER", "smartlead")
    monkeypatch.setenv("SMARTLEAD_API_KEY", "secret-test-key")
    monkeypatch.setenv("SMARTLEAD_CAMPAIGN_ID", "123")
    seen = {}

    def fake_post(url, params=None, json=None, headers=None, timeout=None):
        seen.update(url=url, params=params, json=json)
        return httpx.Response(200, json={"added_count": 1})

    monkeypatch.setattr(outreach.httpx, "post", fake_post)
    s, store, r = run()
    res = outreach.send(r.contacts[0], r.emails[0], s, store)
    assert res.sent and "Nothing is emailed" in res.detail
    assert seen["url"].endswith("/campaigns/123/leads") and seen["params"] == {"api_key": "secret-test-key"}
    assert "secret-test-key" not in str(res.payload) and "secret-test-key" not in str(store.events())
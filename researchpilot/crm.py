"""Step 6: sync to HubSpot and/or Salesforce.

Both connectors share one interface. In dry-run mode (CRM_DRY_RUN=true, the
default) every API call is recorded and returned instead of being sent, so the
demo can show exactly what would be written. Auth headers are never recorded.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from urllib.parse import urlencode

import httpx

from .config import Settings
from .schemas import Contact, FitScore, Opener, Research

SF_API_VERSION = "v62.0"


@dataclass
class SyncResult:
    crm: str
    dry_run: bool
    actions: list[dict] = field(default_factory=list)
    error: str | None = None


def summary_text(r: Research, fit: FitScore, openers: list[Opener]) -> str:
    lines = [
        f"ResearchPilot fit score: {fit.score}/100 (tier {fit.tier})",
        fit.summary,
        "",
        "Criteria:",
        *[f"- {c.name}: {c.score:.1f} ({c.reasoning})" for c in fit.criteria],
        "",
        "Verified signals:",
        *[f"- {s.title} [{(r.source(s.source_id) or r.sources[0]).url}]" for s in r.grounded_signals],
    ]
    if openers:
        lines += ["", "Suggested openers:", *[f"- {o.text}" for o in openers if o.text]]
    return "\n".join(lines)


def _json_or_explain(r: httpx.Response, what: str) -> dict:
    """Parse JSON, or explain what came back instead (usually a redirect or an HTML login page)."""
    if not r.content:
        if 300 <= r.status_code < 400:
            raise RuntimeError(
                f"{what}: got a {r.status_code} redirect to {r.headers.get('location', '?')}. "
                "For Salesforce this usually means SF_DOMAIN is wrong: use your My Domain, "
                "e.g. yourname-dev-ed.develop.my.salesforce.com (not a lightning.force.com address)."
            )
        return {}
    try:
        return r.json()
    except ValueError:
        raise RuntimeError(
            f"{what}: expected JSON but got {r.status_code} {r.headers.get('content-type', '?')} from {r.url.host}. "
            "For Salesforce, check SF_DOMAIN is your My Domain ending in .my.salesforce.com."
        ) from None


class _Base:
    name = "base"

    def __init__(self, dry_run: bool):
        self.dry_run = dry_run
        self.result = SyncResult(crm=self.name, dry_run=dry_run)
        self._fake_id = 0
        self.client = httpx.Client(timeout=20)

    def _req(self, method: str, url: str, body: dict | None = None, *, what: str) -> dict:
        self.result.actions.append({"action": what, "method": method, "url": url, "body": body})
        if self.dry_run:
            self._fake_id += 1
            return {"id": f"dry-run-{self._fake_id}", "records": [], "results": [], "totalSize": 0, "total": 0}
        r = self.client.request(method, url, json=body, headers=self._headers())
        if r.status_code >= 400:
            raise RuntimeError(f"{self.name} {what} failed ({r.status_code}): {r.text[:300]}")
        return _json_or_explain(r, f"{self.name} {what}")

    def _headers(self) -> dict:  # pragma: no cover
        raise NotImplementedError

    def sync(self, r: Research, fit: FitScore, contacts: list[Contact], openers: list[Opener]) -> SyncResult:
        try:
            self._sync(r, fit, contacts, openers)
        except Exception as exc:
            self.result.error = str(exc)
        return self.result

    def _sync(self, r, fit, contacts, openers):  # pragma: no cover
        raise NotImplementedError


class HubSpot(_Base):
    name = "hubspot"
    BASE = "https://api.hubapi.com"

    def __init__(self, token: str | None, dry_run: bool):
        token = (token or "").strip().strip('"').strip("'")
        if token.lower().startswith("bearer "):
            token = token[7:].strip()  # accept keys pasted with a "Bearer " prefix
        super().__init__(dry_run or not token)
        self.token = token

    def _headers(self):
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    def _find(self, obj: str, prop: str, value: str) -> str | None:
        body = {"filterGroups": [{"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}], "limit": 1}
        res = self._req("POST", f"{self.BASE}/crm/v3/objects/{obj}/search", body, what=f"find {'company' if obj == 'companies' else 'contact'} by {prop}")
        hits = res.get("results", [])
        return hits[0]["id"] if hits else None

    def _sync(self, r, fit, contacts, openers):
        props = {"name": r.company_name, "domain": r.domain, "description": r.summary[:1000]}
        company_id = self._find("companies", "domain", r.domain)
        if company_id:
            self._req("PATCH", f"{self.BASE}/crm/v3/objects/companies/{company_id}", {"properties": props}, what="update company")
        else:
            company_id = self._req("POST", f"{self.BASE}/crm/v3/objects/companies", {"properties": props}, what="create company")["id"]

        for c in contacts:
            cprops = {"firstname": c.first_name, "lastname": c.last_name, "jobtitle": c.title, "company": c.company}
            if c.email:
                cprops["email"] = c.email
            contact_id = self._find("contacts", "email", c.email) if c.email else None
            if not contact_id:
                contact_id = self._req("POST", f"{self.BASE}/crm/v3/objects/contacts", {"properties": cprops}, what="create contact")["id"]
            self._req(
                "PUT",
                f"{self.BASE}/crm/v4/objects/contact/{contact_id}/associations/default/company/{company_id}",
                None,
                what="link contact to company",
            )

        note = {
            "properties": {
                "hs_timestamp": datetime.now(timezone.utc).isoformat(),
                "hs_note_body": html.escape(summary_text(r, fit, openers)).replace("\n", "<br>"),
            },
            # 190 = note-to-company (HubSpot-defined association type)
            "associations": [{"to": {"id": company_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 190}]}],
        }
        self._req("POST", f"{self.BASE}/crm/v3/objects/notes", note, what="add research note")


class Salesforce(_Base):
    name = "salesforce"

    def __init__(self, domain: str | None, client_id: str | None, client_secret: str | None, dry_run: bool):
        super().__init__(dry_run or not (domain and client_id and client_secret))
        self.domain, self.client_id, self.client_secret = domain, client_id, client_secret
        self.instance = f"https://{domain}" if domain else "https://yourorg.my.salesforce.com"
        self.token: str | None = None

    def _auth(self):
        if self.dry_run or self.token:
            return
        r = self.client.post(
            f"https://{self.domain}/services/oauth2/token",
            data={"grant_type": "client_credentials", "client_id": self.client_id, "client_secret": self.client_secret},
        )
        if r.status_code >= 400:
            raise RuntimeError(f"Salesforce login failed ({r.status_code}): {r.text[:300]}")
        data = _json_or_explain(r, "Salesforce login")
        self.token, self.instance = data["access_token"], data.get("instance_url", self.instance)

    def _headers(self):
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}

    @property
    def api(self) -> str:
        return f"{self.instance}/services/data/{SF_API_VERSION}"

    def _query_one(self, soql: str, what: str) -> str | None:
        res = self._req("GET", f"{self.api}/query?{urlencode({'q': soql})}", None, what=what)
        recs = res.get("records", [])
        return recs[0]["Id"] if recs else None

    @staticmethod
    def _esc(v: str) -> str:
        return v.replace("\\", "\\\\").replace("'", "\\'")

    def _sync(self, r, fit, contacts, openers):
        self._auth()
        acct = {"Name": r.company_name, "Website": r.domain, "Description": r.summary[:1000]}
        account_id = self._query_one(
            f"SELECT Id FROM Account WHERE Website LIKE '%{self._esc(r.domain)}%' LIMIT 1", "find account by website"
        )
        if account_id:
            self._req("PATCH", f"{self.api}/sobjects/Account/{account_id}", acct, what="update account")
        else:
            account_id = self._req("POST", f"{self.api}/sobjects/Account", acct, what="create account")["id"]

        for c in contacts:
            existing = None
            if c.email:
                existing = self._query_one(
                    f"SELECT Id FROM Contact WHERE Email = '{self._esc(c.email)}' LIMIT 1", "find contact by email"
                )
            if not existing:
                body = {
                    "FirstName": c.first_name,
                    "LastName": c.last_name or "(unknown)",  # LastName is required in Salesforce
                    "Title": c.title,
                    "AccountId": account_id,
                }
                if c.email:
                    body["Email"] = c.email
                self._req("POST", f"{self.api}/sobjects/Contact", body, what="create contact")

        task = {
            "Subject": f"ResearchPilot: fit {fit.score}/100 (tier {fit.tier})",
            "Description": summary_text(r, fit, openers)[:32000],
            "WhatId": account_id,
            "Status": "Completed",
            "Priority": "Normal",
            "ActivityDate": date.today().isoformat(),
        }
        self._req("POST", f"{self.api}/sobjects/Task", task, what="log research task")


def connectors(settings: Settings) -> list[_Base]:
    out: list[_Base] = []
    # The public demo never writes to a CRM, whatever CRM_DRY_RUN says.
    dry = settings.crm_dry_run or settings.demo_mode
    if settings.crm in ("hubspot", "both"):
        out.append(HubSpot(settings.hubspot_token, dry))
    if settings.crm in ("salesforce", "both"):
        out.append(Salesforce(settings.sf_domain, settings.sf_client_id, settings.sf_client_secret, dry))
    return out


def sync_all(settings: Settings, r: Research, fit: FitScore, contacts: list[Contact], openers: list[Opener]) -> list[SyncResult]:
    return [c.sync(r, fit, contacts, openers) for c in connectors(settings)]
# ResearchPilot

AI account researcher for B2B sales: researches a company, scores it against your ideal customer profile, and drafts a first line that cites a **verified** signal. Syncs to HubSpot or Salesforce, pushes rows to Clay, and routes replies to Slack. Includes published accuracy and cost numbers.

> **Demo safety:** no email in this project can reach a real person. Sending defaults to a dry run, made-up contacts use the reserved `.example` domain, and Apollo search returns no email addresses. Replies are tested with an AI playing the prospect.

<!-- RESULTS:START -->
_Evaluation results will appear here._
<!-- RESULTS:END -->

## How it works

| Step | What happens | Where |
|---|---|---|
| 1. Input | A company domain | app, CLI, MCP |
| 2. Research | Reads the site (respecting robots.txt) and recent news. Each signal must quote its source verbatim, **and the code checks the quote is really there**. | `research.py` |
| 3. Score | The model scores each ICP criterion with reasoning; the weighted total is computed in code from `icp.yaml` | `scoring.py` |
| 4. Contacts | Made-up contacts in demo mode, or Apollo People Search (no credits, no emails) | `contacts.py` |
| 5. Personalize | One-sentence opener that must reference a verified signal; checked for length and stock phrases | `personalize.py` |
| 6. Sync | HubSpot (Service Key) and/or Salesforce (client credentials) + Clay webhook. Dry run shows every API call. | `crm.py`, `notify.py` |
| 6b. Send | `dry_run` → Instantly payload · `sandbox` → local Mailpit inbox · `live` → locked behind 3 switches | `outreach.py` |
| 7. Replies | Simulated prospect reply → classified → Slack alert (direct or via n8n); "unsubscribe" adds to the suppression list | `replies.py` |
| 8. Evaluate | Model comparison against hand-labeled accounts | `evals/` (next) |

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env                    # fill in keys; .env is git-ignored
pre-commit install                      # blocks commits that contain secrets

python -m researchpilot run hubspot.com
python -m researchpilot sync hubspot.com
python -m researchpilot reply hubspot.com --intent interested
streamlit run app.py
```

No keys? `OFFLINE=true DEFAULT_MODEL=mock python -m researchpilot run northwind.example` runs everything on a made-up company.

## Modes

| Setting | Public demo | Your machine (to test integrations) |
|---|---|---|
| `DEMO_MODE` | `true`: made-up contacts, no CRM or Clay writes, sending forced to dry run | `false` |
| `CRM_DRY_RUN` | `true` | `false` to write to your test HubSpot/Salesforce |
| `SEND_MODE` | `dry_run` | `sandbox` to see emails in Mailpit (`docker compose up -d mailpit`) |

Live sending needs `SEND_MODE=live`, `ALLOW_LIVE_SEND=true` **and** a recipient domain in `RECIPIENT_ALLOWLIST`. This project never uses it.

## MCP server

```bash
python -m researchpilot.mcp_server
```
Tools: `research_account(domain)`, `score_fit(domain)`, `draft_opener(domain, contact_name, contact_title)`. Sending and CRM writes are deliberately not exposed. Claude Desktop config:
```json
{ "mcpServers": { "researchpilot": { "command": "python", "args": ["-m", "researchpilot.mcp_server"], "cwd": "/path/to/researchpilot" } } }
```

## n8n (optional)

`docker compose --profile n8n up -d`, import `n8n/reply_alert.workflow.json`, paste your Slack webhook into the HTTP node, activate it, and set `N8N_WEBHOOK_URL=http://localhost:5678/webhook/researchpilot-reply`.

## Keeping API keys safe

- Keys live only in `.env` locally, or in the Secrets settings on Streamlit Cloud / HF Spaces. The app copies Secrets into environment variables and never displays them.
- `.env`, `.streamlit/secrets.toml` and key files are git-ignored; the gitleaks pre-commit hook rejects commits containing secrets.
- CRM dry runs record method, URL and body only, never auth headers.
- The public demo has a daily run cap and an LLM spending limit.

## Tests

```bash
pytest
```
Covers the offline pipeline, quote verification, send guardrails (demo mode, allowlist, live lock, suppression), reply classification, CRM dry runs (and that no auth header is recorded), and the budget cap.

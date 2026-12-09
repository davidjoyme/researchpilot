"""Command line.

  python -m researchpilot run hubspot.com              research + score + contacts + openers
  python -m researchpilot run hubspot.com --fresh      ignore the cache
  python -m researchpilot sync hubspot.com             CRM sync (dry run unless configured)
  python -m researchpilot clay hubspot.com             push the row to your Clay table
  python -m researchpilot reply hubspot.com --intent interested   simulate a reply + Slack alert
"""
from __future__ import annotations

import argparse
import json

from .config import load_settings
from .crm import sync_all
from .llm import get_llm
from .notify import push_to_clay
from .pipeline import get_store, run_account
from .replies import LABELS, handle_reply, simulate_reply


def main() -> None:
    ap = argparse.ArgumentParser(prog="researchpilot")
    ap.add_argument("command", choices=["run", "sync", "clay", "reply"])
    ap.add_argument("domain")
    ap.add_argument("--model", default=None)
    ap.add_argument("--fresh", action="store_true", help="skip the cache")
    ap.add_argument("--intent", choices=LABELS, default="interested")
    args = ap.parse_args()

    settings = load_settings()
    store = get_store(settings)
    run = run_account(args.domain, args.model, settings=settings, store=store, use_cache=not args.fresh)
    r, fit = run.research, run.fit

    if args.command == "run":
        print(f"\n{r.company_name} ({r.domain})  ·  fit {fit.score}/100, tier {fit.tier}  ·  "
              f"${run.total_cost_usd:.4f}  ·  {'cached' if run.cached else f'{run.seconds}s'}\n")
        print(r.summary, "\n")
        for s in r.signals:
            src = r.source(s.source_id)
            print(f"  {'✓' if s.grounded else '✗'} {s.title}  [{s.source_id}] {src.url if src else ''}")
        print("\nFit:")
        for c in fit.criteria:
            print(f"  {c.name:<20} {c.score:.1f}  {c.reasoning}")
        print(f"\nContacts ({run.contact_source}):")
        for c, o in zip(run.contacts, run.openers):
            print(f"  {c.full_name}, {c.title}\n    → {o.text or '(no opener: ' + '; '.join(o.issues) + ')'}")
    elif args.command == "sync":
        for res in sync_all(settings, r, fit, run.contacts, run.openers):
            status = "DRY RUN" if res.dry_run else ("FAILED" if res.error else "WRITTEN")
            print(f"\n{res.crm}: {status}" + (f"\n  ERROR: {res.error}" if res.error else ""))
            for a in res.actions:
                print(f"  {a['method']:<6} {a['action']}")
    elif args.command == "clay":
        print(json.dumps(push_to_clay(r, fit, run.openers, settings), indent=2))
    elif args.command == "reply":
        k = next((i for i, e in enumerate(run.emails) if e), None)
        if k is None:
            raise SystemExit("No email was drafted for this account.")
        llm = get_llm(run.model_key)
        reply = simulate_reply(run.contacts[k], run.emails[k], args.intent, llm)
        ev = handle_reply(run.contacts[k], reply, llm, settings, store, simulated=True)
        print(f"\nReply: {reply}\nLabel: {ev['classification']['label']}  ·  Next: {ev['next_step']}")
        print(f"Alert: {json.dumps({k: v for k, v in ev['alert'].items() if k != 'preview'})}")


if __name__ == "__main__":
    main()
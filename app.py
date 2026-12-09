"""ResearchPilot demo app.  Run:  streamlit run app.py"""
from __future__ import annotations

import json
import os

import streamlit as st

# On Streamlit Cloud / HF Spaces, keys live in the platform's Secrets. Copy them into
# the environment before importing the package. Values are never displayed.
try:
    for k, v in st.secrets.items():
        if isinstance(v, (str, int, float, bool)):
            os.environ.setdefault(k, str(v))
except Exception:
    pass

from researchpilot.config import load_settings  # noqa: E402
from researchpilot.crm import sync_all  # noqa: E402
from researchpilot.llm import available_models, get_llm  # noqa: E402
from researchpilot.notify import push_to_clay  # noqa: E402
from researchpilot.outreach import effective_mode, send  # noqa: E402
from researchpilot.pipeline import AccountRun, cached_examples, get_store, run_account  # noqa: E402
from researchpilot.replies import LABELS, handle_reply, simulate_reply  # noqa: E402
from researchpilot.store import BudgetExceeded  # noqa: E402

st.set_page_config(page_title="ResearchPilot", page_icon="🧭", layout="wide")
settings = load_settings()
store = get_store(settings)

# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("🧭 ResearchPilot")
    st.caption("Researches an account, scores ICP fit, and drafts an opener that cites a verified signal.")
    models = [m for m in available_models() if m != "mock"] or ["mock"]
    default = settings.default_model if settings.default_model in models else models[0]
    model_key = st.selectbox("Model", models, index=models.index(default))
    if model_key == "mock":
        st.info("No API key found, so the offline mock model is used. Try the example company.")

    st.divider()
    st.markdown("**Safety**")
    st.markdown(f"- Mode: `{'DEMO' if settings.demo_mode else 'LOCAL'}`")
    st.markdown(f"- Sending: `{effective_mode(settings)}`")
    st.markdown(f"- Contacts: `{'made-up (example.com)' if settings.demo_mode or not settings.apollo_api_key else 'Apollo (no emails)'}`")
    runs, spend = store.usage_today()
    st.markdown(f"- Today: {runs}/{settings.daily_run_cap} runs · ${spend:.3f}/${settings.daily_spend_limit_usd:.2f}")
    st.caption("No email in this demo can reach a real person.")

# ------------------------------------------------------------------ input
st.header("Research an account")
examples = cached_examples(store, model_key)
c1, c2 = st.columns([3, 2])
with c1:
    domain = st.text_input("Company domain", placeholder="e.g. hubspot.com")
with c2:
    pick = st.selectbox("…or an instant example", ["—"] + examples + (["northwind.example"] if "northwind.example" not in examples else []))

target = domain.strip() or (pick if pick != "—" else "")
go = st.button("Run research", type="primary", disabled=not target)

if go:
    with st.spinner(f"Reading {target} and asking {model_key}…"):
        try:
            st.session_state["run"] = run_account(target, model_key, settings=settings, store=store).model_dump()
            st.session_state.pop("reply_event", None)
        except BudgetExceeded as exc:
            st.warning(str(exc))
        except ValueError as exc:
            st.error(str(exc))
        except Exception as exc:  # show a clean message, not a traceback
            st.error(f"Something went wrong: {type(exc).__name__}: {str(exc)[:300]}")

if "run" not in st.session_state:
    st.stop()

run = AccountRun(**st.session_state["run"])
r, fit = run.research, run.fit

m1, m2, m3, m4 = st.columns(4)
m1.metric("Fit score", f"{fit.score}/100", f"Tier {fit.tier}", delta_color="off")
m2.metric("Verified signals", f"{len(r.grounded_signals)}/{len(r.signals)}")
m3.metric("Cost", f"${run.total_cost_usd:.4f}")
m4.metric("Time", "cached" if run.cached else f"{run.seconds:.1f}s")

tabs = st.tabs(["Research", "Fit score", "Contacts & openers", "Outreach (dry run)", "CRM & Clay", "Simulate a reply"])

with tabs[0]:
    st.subheader(r.company_name)
    st.write(r.summary)
    st.caption(f"Industry: {r.industry} · Employees: {r.employee_estimate or 'unknown'} · Model: {r.model}")
    for s in r.signals:
        src = r.source(s.source_id)
        badge = "✅ verified" if s.grounded else "⚠️ quote not found in source"
        with st.container(border=True):
            st.markdown(f"**{s.title}** · {badge}")
            st.write(s.detail)
            st.markdown(f"> {s.quote}")
            if src:
                st.caption(f"[{s.source_id}] [{src.title}]({src.url})")
    with st.expander(f"All {len(r.sources)} sources"):
        for src in r.sources:
            st.markdown(f"**[{src.id}]** [{src.title}]({src.url}) · {src.kind}")

with tabs[1]:
    st.write(fit.summary)
    for c in fit.criteria:
        st.markdown(f"**{c.name}** (weight {c.weight:.0%})")
        st.progress(c.score)
        st.caption(c.reasoning)
    st.caption("The model scores each criterion; the weighted total is computed in code from icp.yaml.")

with tabs[2]:
    st.caption(f"Contacts: {run.contact_source}")
    for c, o in zip(run.contacts, run.openers):
        with st.container(border=True):
            st.markdown(f"**{c.full_name}** · {c.title}" + (f" · `{c.email}`" if c.email else ""))
            if o.text:
                st.markdown(f"> {o.text}")
                st.caption(f"Based on: {o.signal_title}" + (f" · Issues: {', '.join(o.issues)}" if o.issues else " · Passed checks"))
            else:
                st.warning("; ".join(o.issues))

ready = [k for k, e in enumerate(run.emails) if e]

with tabs[3]:
    if not ready:
        st.info("No email drafted (no verified signals to reference).")
    else:
        i = st.selectbox("Email", ready, format_func=lambda k: run.emails[k].to or run.contacts[k].full_name)
        e = run.emails[i]
        st.text_input("To", e.to, disabled=True)
        st.text_input("Subject", e.subject, disabled=True)
        st.text_area("Body", e.body, height=230, disabled=True)
        if st.button(f"Send ({effective_mode(settings)})"):
            res = send(run.contacts[i], e, settings, store)
            (st.success if res.sent else st.info)(res.detail)
            st.caption(f"Request body for {settings.sequencer.title()}:")
            st.json(res.payload)

with tabs[4]:
    st.caption("Dry run shows the exact API calls. Writes happen only locally, with DEMO_MODE=false and CRM_DRY_RUN=false.")
    if st.button("Sync to CRM"):
        for res in sync_all(settings, r, fit, run.contacts, run.openers):
            st.markdown(f"**{res.crm.title()}** · {'dry run' if res.dry_run else 'written'}")
            if res.error:
                st.error(res.error)
            for a in res.actions:
                with st.expander(f"{a['method']} · {a['action']}"):
                    st.code(a["url"])
                    if a["body"]:
                        st.json(a["body"])
    if st.button("Push to Clay"):
        out = push_to_clay(r, fit, run.openers, settings)
        if out.get("ok"):
            st.success("Row sent to your Clay table.")
        else:
            st.info(f"Not sent: {out.get('skipped') or out.get('error') or out.get('status')}. Row preview:")
        st.json(out["row"])

with tabs[5]:
    if not ready:
        st.info("Draft an email first.")
    else:
        st.caption("The model plays the prospect. Then the reply is classified and an alert goes to Slack (or n8n).")
        intent = st.radio("Prospect's intent", LABELS, horizontal=True, format_func=lambda x: x.replace("_", " "))
        if st.button("Simulate reply"):
            llm = get_llm(model_key)
            k = ready[0]
            reply = simulate_reply(run.contacts[k], run.emails[k], intent, llm)
            st.session_state["reply_event"] = handle_reply(run.contacts[k], reply, llm, settings, store, simulated=True)
        ev = st.session_state.get("reply_event")
        if ev:
            st.markdown(f"> {ev['reply']}")
            cls = ev["classification"]
            st.markdown(f"**Classified as:** `{cls['label']}` ({cls['confidence']:.0%}) · **Next step:** {ev['next_step']}")
            alert = ev["alert"]
            if alert.get("ok"):
                st.success(f"Alert sent via {alert['channel']}.")
            else:
                st.info("No Slack webhook set. This is the message that would be posted:")
                st.json(alert.get("preview") or alert)

with st.expander("Raw JSON"):
    st.code(json.dumps(st.session_state["run"], indent=2, default=str)[:20000], language="json")
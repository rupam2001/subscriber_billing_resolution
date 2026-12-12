"""Billing Resolution Copilot UI: shows the agent's work step by step (TRD §6)."""
import random

import pandas as pd
import requests
import streamlit as st

import config

API = config.API_URL


def code(path: str, symbol: str = "", label: str = "code") -> str:
    """Markdown link that opens the file in the system map's Code tab, with `symbol` highlighted."""
    return f"[</> {label}]({config.VIEWER_PUBLIC_URL}/#code/{path}{'@' + symbol if symbol else ''})"
st.set_page_config(page_title="Billing Resolution Copilot", layout="wide")


@st.cache_data(ttl=300)
def samples() -> dict:
    try:
        return requests.get(f"{API}/samples", timeout=10).json()
    except Exception:  # noqa: BLE001
        return {"with_anomalies": [], "all": [], "examples": []}


s = samples()
role = st.sidebar.radio("Role", ["cx_agent", "supervisor"], horizontal=True,
                        help="Supervisors also see tokens, cost, the raw response and the trace link.")
st.sidebar.header("Ticket")
options = [f"{x['subscriber_id']}  ({x['anomalies']})" for x in s["with_anomalies"]]
if st.sidebar.button("🎲 Random subscriber") and s["all"]:
    st.session_state["sub"] = random.choice(s["all"])
pick = st.sidebar.selectbox("Subscriber with detected anomalies", options) if options else None
sub = st.sidebar.text_input("Subscriber ID", st.session_state.get("sub") or (pick.split()[0] if pick else "S0001"))
for i, ex in enumerate(s["examples"]):
    if st.sidebar.button(ex, key=f"ex{i}"):
        st.session_state["complaint"] = ex
complaint = st.sidebar.text_area("Complaint", key="complaint", height=140)

st.title("Billing Resolution Copilot")
if st.sidebar.button("Suggest resolution", type="primary", disabled=not complaint.strip()):
    with st.spinner("Screening, classifying, retrieving, checking the ledger…"):
        r = requests.post(f"{API}/suggest", json={"subscriber_id": sub.strip(), "complaint_text": complaint}, timeout=300)
    if r.status_code != 200:
        st.error(f"{r.status_code}: {r.text}")
    else:
        st.session_state["result"] = r.json()

res = st.session_state.get("result")
if not res:
    st.info("Pick a subscriber, type or pick a complaint, then press **Suggest resolution**.")
    st.stop()

sug = res["suggestion"]
c = res["classification"]
if res["flags"]["injection"]:
    st.warning("⚠️ The complaint contains instruction-like text (possible prompt injection). Forced human review.")
if res["outcome"] not in ("ok", "refused"):
    st.error(f"Outcome: {res['outcome']} — {', '.join(res['flags']['guardrail'])}")

with st.expander("1 · Classification", expanded=True):
    st.write(f"**{c['category']}** · source: {c['source']} · screen: {res['screen']['reason'] or 'in scope'}")
    st.caption(f"{code('app/classifier.py', 'classify')} · {code('app/guardrails.py', 'screen', 'screen')}")
    st.progress(float(c["confidence"]), text=f"confidence {c['confidence']:.2f}")

with st.expander(f"2 · Retrieved tickets ({len(res['retrieved_tickets'])})", expanded=False):
    st.caption(code("app/retrieval.py", "search"))
    if res["retrieved_tickets"]:
        st.dataframe(pd.DataFrame(res["retrieved_tickets"]), use_container_width=True, hide_index=True)

with st.expander(f"3 · Tool calls ({len(res['tool_calls'])})", expanded=True):
    st.caption(f"{code('app/agent.py', 'tool_loop', 'tool loop')} · {code('app/tool_schemas.py', label='tool schemas')}")
    for call in res["tool_calls"]:
        icon = "❌" if call["is_error"] else "🔧"
        st.markdown(f"{icon} **step {call['step']} · {call['name']}** `{call['arguments']}` · {call['latency_ms']} ms · "
                    f"{code('app/tools.py', call['name'])}")
        out = call["result"]
        if isinstance(out, list) and out and isinstance(out[0], dict):
            df = pd.DataFrame(out)
            if call["name"] == "get_billing_anomalies":
                st.dataframe(df.style.apply(lambda row: ["background-color: #fde2e1" if row["method"] == "rule" else ""] * len(row), axis=1),
                             use_container_width=True, hide_index=True)
            else:
                st.dataframe(df, use_container_width=True, hide_index=True, height=min(35 * (len(df) + 1), 300))
        else:
            st.code(str(out)[:1500])

with st.expander("4 · Suggested resolution", expanded=True):
    badge = "🟢" if sug["confidence"] >= 0.75 else "🟡" if sug["confidence"] >= 0.5 else "🔴"
    st.subheader(f"{sug['resolution_code']}  {badge} {sug['confidence']:.2f}")
    if sug["needs_human_review"]:
        st.warning("Needs human review")
    st.caption(f"{code('app/prompts/v1/system.md', label='prompt')} · {code('app/schemas.py', 'Suggestion', 'schema')} · "
               f"{code('app/guardrails.py', 'check_citations', 'citation checks')}")
    st.write(sug["summary"])
    for i, step in enumerate(sug["steps"], 1):
        st.write(f"{i}. {step}")
    if sug["citations"]:
        st.dataframe(pd.DataFrame(sug["citations"]), use_container_width=True, hide_index=True)
    if res["flags"]["guardrail"]:
        st.caption("Guardrails: " + "; ".join(res["flags"]["guardrail"]))

    a, e, rj = st.columns(3)
    def send(action, text=None):
        requests.post(f"{API}/feedback", json={"request_id": res["request_id"], "agent_action": action, "edited_text": text}, timeout=10)
        st.toast(f"Feedback saved: {action}")
    if a.button("✅ Accept"):
        send("accepted")
    if rj.button("⛔ Reject"):
        send("rejected")
    edited = e.text_area("Edit", value=sug["summary"], label_visibility="collapsed")
    if e.button("✏️ Save edit"):
        send("edited", edited)

if role == "supervisor":
    u = res["usage"]
    st.caption(f"Tokens in {u['input_tokens']} (cached {u['cached_tokens']}) · out {u['output_tokens']} · cost ${u['cost_usd']:.4f} · "
               f"{res['provider']} / {res['model']} · [trace]({config.LANGFUSE_PUBLIC_URL}/trace/{res['request_id']})")
    with st.expander("Raw response"):
        st.json(res)
steps = " · ".join(f"{k} {v} ms" for k, v in res["step_latency_ms"].items())
st.caption(f"⏱ {res['latency_ms']} ms total ({steps}) · prompt {res['prompt_version']} · request {res['request_id']}")

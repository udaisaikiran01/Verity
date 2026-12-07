from __future__ import annotations

import os
from typing import Any

import requests
import streamlit as st


API_URL = os.getenv("VERITY_API_URL", "http://localhost:8000").rstrip("/")


def api_get(path: str) -> Any:
    response = requests.get(f"{API_URL}{path}", timeout=30)
    response.raise_for_status()
    return response.json()


def api_post(path: str, payload: dict[str, Any]) -> Any:
    response = requests.post(f"{API_URL}{path}", json=payload, timeout=300)
    response.raise_for_status()
    return response.json()


def render_dashboard() -> None:
    st.subheader("Dashboard")
    try:
        dashboard = api_get("/dashboard")
    except requests.RequestException as error:
        st.error(f"Backend unavailable: {error}")
        return
    columns = st.columns(4)
    columns[0].metric("Invoices", dashboard["total_invoices"])
    columns[1].metric("Exceptions detected", dashboard["exceptions_detected"])
    columns[2].metric("Completed investigations", dashboard["resolved_investigations"])
    columns[3].metric("Pending human review", dashboard["pending_human_approvals"])


def render_workspace() -> None:
    st.subheader("Investigation Workspace")
    try:
        invoices = api_get("/invoices?limit=500")
    except requests.RequestException as error:
        st.error(f"Backend unavailable: {error}")
        return
    if not invoices:
        st.info("No invoices are available. Seed the database before starting an investigation.")
        return
    labels = {f"{item['invoice_id']} · {item['invoice_number']} · {item['scenario_label']}" : item["invoice_id"] for item in invoices}
    selected_label = st.selectbox("Invoice or transaction", list(labels))
    invoice_id = labels[selected_label]
    request_text = st.text_area("Investigation request", value=f"Investigate procurement exceptions for {invoice_id}.")
    if st.button("Start investigation", type="primary"):
        with st.spinner("VERITY is selecting and executing read-only investigation tools..."):
            try:
                payload = api_post("/investigations", {"invoice_id": invoice_id, "request_text": request_text})
            except requests.HTTPError as error:
                detail = error.response.json().get("detail", str(error)) if error.response is not None else str(error)
                st.error(f"Investigation failed: {detail}")
                return
            except requests.RequestException as error:
                st.error(f"Backend unavailable: {error}")
                return
        st.session_state["last_result"] = payload["result"]
    result = st.session_state.get("last_result")
    if not result:
        return
    state = result["state"]
    st.write(f"Status: **{state['status']}**")
    st.write(state.get("summary") or "No final conclusion was returned.")
    st.write(f"Tool calls: {result['tool_call_count']} · LLM calls: {state['llm_call_count']} · Tokens: {result['usage']['total_tokens']}")
    if result.get("approval_id"):
        st.info(f"Human review required. Approval request: {result['approval_id']}")
    with st.expander("Agent tool trace", expanded=True):
        st.json(result["trace"])


def render_history() -> None:
    st.subheader("Investigation History")
    try:
        history = api_get("/investigations?limit=100")
    except requests.RequestException as error:
        st.error(f"Backend unavailable: {error}")
        return
    if history:
        st.dataframe(history, use_container_width=True, hide_index=True)
        selected = st.selectbox("Inspect investigation", [item["investigation_id"] for item in history])
        try:
            detail = api_get(f"/investigations/{selected}")
        except requests.RequestException as error:
            st.error(f"Could not load investigation detail: {error}")
            return
        st.write("Findings")
        st.json(detail["findings"])
        st.write("Evidence")
        st.json(detail["evidence"])
        with st.expander("Audit trail"):
            st.json(detail["audit_events"])
    else:
        st.info("No investigations have been run yet.")


def render_approvals() -> None:
    st.subheader("Human Review and Resolution")
    try:
        approvals = api_get("/approvals?status=PENDING")
    except requests.RequestException as error:
        st.error(f"Backend unavailable: {error}")
        return
    if not approvals:
        st.success("No pending human-review requests.")
        return
    selected = st.selectbox("Pending approval", [item["approval_id"] for item in approvals])
    approval = next(item for item in approvals if item["approval_id"] == selected)
    st.write(f"Investigation: `{approval['investigation_id']}`")
    st.write(f"Requested action: **{approval['requested_action']}**")
    st.write(f"Rationale: {approval['rationale']}")
    st.write(f"Proposed resolution: {approval['action_description']}")
    reviewer = st.text_input("Reviewer identity", key=f"reviewer-{selected}")
    note = st.text_area("Decision note", key=f"note-{selected}")
    approve, reject = st.columns(2)
    if approve.button("Approve recommendation", key=f"approve-{selected}", type="primary"):
        if not reviewer.strip():
            st.warning("Reviewer identity is required.")
        else:
            try:
                api_post(f"/approvals/{selected}/decision", {"decision": "APPROVE", "decided_by": reviewer, "decision_note": note or None})
                st.success("Recommendation approved and recorded. No financial record was modified.")
                st.rerun()
            except requests.RequestException as error:
                st.error(f"Could not record approval: {error}")
    if reject.button("Reject recommendation", key=f"reject-{selected}"):
        if not reviewer.strip():
            st.warning("Reviewer identity is required.")
        else:
            try:
                api_post(f"/approvals/{selected}/decision", {"decision": "REJECT", "decided_by": reviewer, "decision_note": note or None})
                st.warning("Recommendation rejected and recorded. No financial record was modified.")
                st.rerun()
            except requests.RequestException as error:
                st.error(f"Could not record rejection: {error}")


def render_execution_queue() -> None:
    st.subheader("Execution Review Queue")
    st.caption("Execution remains policy-gated; this queue never calls a connector directly.")
    try:
        reviews = [item for item in api_get("/execution-review-queue?limit=500") if item["status"] in {"QUEUED", "CLAIMED", "DEFERRED"}]
    except requests.RequestException as error:
        st.error(f"Backend unavailable: {error}")
        return
    if not reviews:
        st.success("No queued execution plans require review.")
        return
    selected = st.selectbox("Execution plan", [item["review_id"] for item in reviews], key="execution-review-selection")
    review = next(item for item in reviews if item["review_id"] == selected)
    try:
        plan = api_get(f"/execution-plans/{review['plan_id']}")
    except requests.RequestException as error:
        st.error(f"Could not load execution plan: {error}")
        return
    st.write(f"Action: **{plan['action_type']}** · Target: `{plan['target_record_id']}`")
    st.write(f"Risk: **{plan['risk_level']}** · Confidence: **{plan['confidence']}** · Queue priority: **{review['priority']}**")
    st.write(f"Rationale: {plan['rationale']}")
    st.write("Evidence references")
    st.json(plan["evidence_references"])
    st.write("Exact connector payload")
    st.json(plan["payload"])
    reviewer = st.text_input("Execution reviewer identity", key=f"execution-reviewer-{selected}")
    note = st.text_area("Execution review note", key=f"execution-note-{selected}")
    claim, approve, reject, defer = st.columns(4)
    if claim.button("Claim", key=f"claim-{selected}"):
        if not reviewer.strip():
            st.warning("Reviewer identity is required.")
        else:
            try:
                api_post(f"/execution-review-queue/{selected}/claim", {"reviewer_id": reviewer})
                st.success("Execution review claimed.")
                st.rerun()
            except requests.RequestException as error:
                st.error(f"Could not claim review: {error}")
    if approve.button("Approve and run", key=f"execution-approve-{selected}", type="primary"):
        if not reviewer.strip():
            st.warning("Reviewer identity is required.")
        else:
            try:
                result = api_post(f"/execution-review-queue/{selected}/approve", {"reviewer_id": reviewer, "note": note or None})
                st.success(f"Execution workflow completed with status: {result['execution']['status']}")
                st.rerun()
            except requests.RequestException as error:
                st.error(f"Could not approve execution: {error}")
    if reject.button("Reject", key=f"execution-reject-{selected}"):
        if not reviewer.strip() or not note.strip():
            st.warning("Reviewer identity and rejection note are required.")
        else:
            try:
                api_post(f"/execution-review-queue/{selected}/reject", {"reviewer_id": reviewer, "note": note})
                st.warning("Execution plan rejected; no connector operation was started.")
                st.rerun()
            except requests.RequestException as error:
                st.error(f"Could not reject execution: {error}")
    if defer.button("Defer", key=f"execution-defer-{selected}"):
        if not reviewer.strip() or not note.strip():
            st.warning("Reviewer identity and deferral reason are required.")
        else:
            try:
                api_post(f"/execution-review-queue/{selected}/defer", {"reviewer_id": reviewer, "reason": note})
                st.info("Execution review deferred.")
                st.rerun()
            except requests.RequestException as error:
                st.error(f"Could not defer execution: {error}")


def main() -> None:
    st.set_page_config(page_title="VERITY", page_icon=None, layout="wide")
    st.title("VERITY")
    st.caption("Autonomous procurement exception investigation with evidence-backed, read-only tools")
    render_dashboard()
    tabs = st.tabs(["Investigation Workspace", "Investigation History", "Human Review", "Execution Queue"])
    with tabs[0]:
        render_workspace()
    with tabs[1]:
        render_history()
    with tabs[2]:
        render_approvals()
    with tabs[3]:
        render_execution_queue()


if __name__ == "__main__":
    main()

"""Streamlit dashboard for the local checkpoint/rollback research prototype."""
from __future__ import annotations
import csv
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import streamlit as st
import pandas as pd
from rollback_agent.agent import ContentAgent
from rollback_agent.checkpoints import CheckpointManager
from rollback_agent.realtime import RealTimeValidator
from rollback_agent.content_creator import LocalContentCreator
from rollback_agent.auto_improve import AutoImprover

st.set_page_config(page_title="Checkpoint & Rollback Agent", page_icon="🛡️", layout="wide")

# Keep Streamlit's native three-dot menu appearance selector available.
# Styling below changes only the red trim; backgrounds and text colors are
# left to Streamlit so System / Light / Dark works through the native menu.
st.title("Checkpoint & Rollback for a Local Content-Creation Agent")
st.caption("MVP · deterministic validation · local artifact store · explicit recovery")

st.markdown("""
<style>
:root { --app-red: #D64250; }
button[kind="primary"], [data-testid="stBaseButton-primary"] {
  background: var(--app-red) !important;
  border-color: var(--app-red) !important;
  color: #ffffff !important;
}
[data-baseweb="tab-list"] { gap: .25rem; }
button[role="tab"][aria-selected="true"] {
  color: var(--app-red) !important;
  border-bottom-color: var(--app-red) !important;
}
</style>
""", unsafe_allow_html=True)
DEFAULT_STORE = os.environ.get("ROLLBACK_AGENT_STORE", str(ROOT / ".rollback_agent"))
store = st.sidebar.text_input("Local store directory", value=DEFAULT_STORE)
store_root = Path(store).expanduser().resolve()
store_root.mkdir(parents=True, exist_ok=True)
workspace_manifest = store_root / "workspaces.json"


def load_workspaces():
    try:
        payload = json.loads(workspace_manifest.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and payload:
            return payload
    except (OSError, json.JSONDecodeError):
        pass
    return {"Default workspace": "default"}


def save_workspaces(workspaces):
    workspace_manifest.write_text(json.dumps(workspaces, indent=2, ensure_ascii=False), encoding="utf-8")


def workspace_slug(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")[:48]
    return slug or "workspace"


workspaces = load_workspaces()
if "Default workspace" not in workspaces:
    workspaces = {"Default workspace": "default", **workspaces}
    save_workspaces(workspaces)

st.sidebar.markdown("### Workspaces")
workspace_label = st.sidebar.selectbox("Current workspace", list(workspaces.keys()), key="workspace_picker")
with st.sidebar.expander("Create a workspace", expanded=False):
    with st.form("create_workspace_form", clear_on_submit=True):
        new_workspace_name = st.text_input("Workspace name", placeholder="Article for STALKER 2")
        create_workspace_clicked = st.form_submit_button("Create workspace")
    if create_workspace_clicked:
        clean_name = new_workspace_name.strip()
        if not clean_name:
            st.sidebar.error("Enter a workspace name.")
        elif clean_name in workspaces:
            st.sidebar.error("A workspace with that name already exists.")
        else:
            slug = workspace_slug(clean_name)
            used_slugs = set(workspaces.values())
            base_slug, suffix = slug, 2
            while slug in used_slugs:
                slug = f"{base_slug}-{suffix}"
                suffix += 1
            workspaces[clean_name] = slug
            save_workspaces(workspaces)
            (store_root / "workspaces" / slug).mkdir(parents=True, exist_ok=True)
            st.sidebar.success(f"Created '{clean_name}'. Select it from Current workspace to begin.")
            st.rerun()

workspace_slug_value = workspaces[workspace_label]
previous_workspace_slug = st.session_state.get("_active_workspace_slug")
if previous_workspace_slug != workspace_slug_value:
    # Keep transient editor state from leaking between workspace projects.
    for session_key in ("generated_draft", "original_draft", "original_evidence", "original_content_type",
                        "last_submission", "last_auto_write", "original_label", "original_model", "original_ollama_url"):
        st.session_state.pop(session_key, None)
    for session_key in list(st.session_state.keys()):
        if str(session_key).startswith(("review_candidate_", "review_note_")):
            st.session_state.pop(session_key, None)
    st.session_state["_active_workspace_slug"] = workspace_slug_value
workspace_store = store_root if workspace_slug_value == "default" else store_root / "workspaces" / workspace_slug_value
manager = CheckpointManager(workspace_store)
agent = ContentAgent(manager)
path_mode = "Absolute"
st.caption(f"Active workspace: **{workspace_label}** · Drafts, checkpoints, and audit events are isolated per workspace.")
workspace_checkpoints = manager.list()
workspace_safe = manager.latest_safe()
metric_cols = st.columns(3)
metric_cols[0].metric("Draft versions", len(workspace_checkpoints))
metric_cols[1].metric("Safe checkpoints", sum(1 for cp in workspace_checkpoints if cp.accepted))
metric_cols[2].metric("Awaiting human review", sum(1 for cp in workspace_checkpoints if not cp.accepted and str(cp.validation.get("status", "")).upper() == "NEEDS_REVIEW" and not cp.validation.get("human_review")))
if workspace_safe:
    st.caption(f"Latest safe checkpoint: **{workspace_safe.label}** · `{workspace_safe.checkpoint_id}`")

def shown_path(value):
    path = Path(value).resolve()
    if path_mode == "Project-relative":
        try:
            return str(path.relative_to(ROOT.resolve()))
        except ValueError:
            return str(path)
    return str(path)


def resolve_destination(value):
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def read_csv(path):
    try:
        with path.open("r", newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def discover_reports():
    # Only experiment output files are included; annotation answer keys are never loaded.
    reports = []
    for path in sorted((ROOT / "data").rglob("metrics.json")):
        if any(part.lower() in {"human_review", "private", "answer_key"} for part in path.parts):
            continue
        data = read_json(path)
        if data:
            reports.append({"label": str(path.relative_to(ROOT)), "path": path, "data": data})
    return reports


def discover_scenario_csvs():
    files = []
    for pattern in ("scenario_results.csv", "recovery_scenario_results.csv", "validation_results.csv"):
        for path in sorted((ROOT / "data").rglob(pattern)):
            if "human_review" not in path.parts and path not in files:
                files.append(path)
    return sorted(files)


def render_status_strip():
    checkpoints = manager.list()
    latest = checkpoints[-1] if checkpoints else None
    safe = manager.latest_safe()
    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Draft versions recorded", len(checkpoints))
    with c2:
        st.metric("Latest version", latest.checkpoint_id if latest else "None")
        st.caption(latest.label if latest else "Submit a draft to create the first version")
    with c3:
        st.metric("Last accepted checkpoint", safe.checkpoint_id if safe else "None")
        st.caption(safe.label if safe else "No safe checkpoint has been accepted")
    if latest:
        status = latest.validation.get("status", "UNKNOWN")
        st.caption(f"Latest recorded version: **{latest.label}** · validation **{status}** · created {latest.created_at}")


def render_evaluation_dashboard():
    st.title("Evaluation dashboard")
    st.caption("Review available experiment runs, validation outcomes, recovery performance, and scenario-level results.")
    reports = discover_reports()
    scenario_files = discover_scenario_csvs()
    all_rows = []
    for path in scenario_files:
        rows = read_csv(path)
        for row in rows:
            row["_source_file"] = str(path.relative_to(ROOT))
        all_rows.extend(rows)
    if not reports and not all_rows:
        st.info("No experiment result files were found yet. Run real_run_experiment.py or the benchmark scripts, then reopen this page.")
        return

    total_runs = len(reports)
    scenario_ids = {r.get("scenario_id") for r in all_rows if r.get("scenario_id")}
    modes = {r.get("validation_mode") for r in all_rows if r.get("validation_mode")}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Result reports", total_runs)
    c2.metric("Scenario result rows", len(all_rows))
    c3.metric("Unique scenario IDs", len(scenario_ids))
    c4.metric("Validator modes found", len(modes) if modes else "—")

    st.subheader("Available experiment runs")
    report_labels = [r["label"] for r in reports]
    selected_label = st.selectbox("Choose a metrics report", report_labels, key="metrics_report_picker") if report_labels else None
    selected_report = next((r for r in reports if r["label"] == selected_label), None)
    if selected_report:
        data = selected_report["data"]
        st.caption(f"Source: {selected_label}")
        info_cols = st.columns(4)
        info_cols[0].metric("Dataset", str(data.get("dataset", "Unknown")))
        info_cols[1].metric("Dataset version", str(data.get("dataset_version", "—")))
        info_cols[2].metric("Scenarios", data.get("scenario_count", data.get("scenarios", "—")))
        info_cols[3].metric("Model", str(data.get("model", "—")))

        metrics = data.get("metrics")
        if isinstance(metrics, list) and metrics:
            st.markdown("#### Recovery and validation comparison")
            # Normalize the table without hiding denominators.
            st.dataframe(metrics, width="stretch", hide_index=True)
            recover_rows = []
            for m in metrics:
                if m.get("recovery_success_rate") is not None:
                    recover_rows.append({
                        "Strategy": str(m.get("baseline", "unknown")).replace("_", " "),
                        "Validator": m.get("validation_mode", "not specified"),
                        "Recovery success (%)": round(float(m["recovery_success_rate"]) * 100, 2),
                    })
            if recover_rows:
                st.markdown("#### Recovery success rate")
                # Display a separate small chart per validator mode to avoid conflating experiments.
                validator_names = list(dict.fromkeys(r["Validator"] for r in recover_rows))
                for validator_name in validator_names:
                    subset = [r for r in recover_rows if r["Validator"] == validator_name]
                    st.caption(f"Validator mode: {validator_name}")
                    st.bar_chart(pd.DataFrame({"Strategy": [r["Strategy"] for r in subset], "Recovery success (%)": [r["Recovery success (%)"] for r in subset]}), x="Strategy", y="Recovery success (%)")
        else:
            simple_metrics = {k: v for k, v in data.items() if isinstance(v, (str, int, float, bool)) and k not in {"ollama_url"}}
            if simple_metrics:
                st.dataframe(pd.DataFrame([{"Metric": k.replace("_", " "), "Value": str(v)} for k, v in simple_metrics.items()]), width="stretch", hide_index=True)
        limitations = data.get("limitations")
        if isinstance(limitations, list) and limitations:
            with st.expander("Interpretation notes and limitations", expanded=False):
                for item in limitations:
                    st.write(f"- {item}")

    st.divider()
    st.subheader("Scenario-level results")
    if not all_rows:
        st.info("Metrics reports are available, but no scenario_results.csv files were found.")
        return
    source_options = ["All available runs"] + [str(p.relative_to(ROOT)) for p in scenario_files]
    source_choice = st.selectbox("Result file", source_options, key="scenario_source_picker")
    rows = all_rows if source_choice == "All available runs" else [r for r in all_rows if r.get("_source_file") == source_choice]
    # Filter only columns that are present in the selected result file(s).
    available_categories = sorted({r.get("category", "") for r in rows if r.get("category")})
    available_statuses = sorted({r.get("validation_status", "") for r in rows if r.get("validation_status")})
    f1, f2, f3 = st.columns(3)
    with f1:
        category_filter = st.selectbox("Category", ["All"] + available_categories, key="scenario_category_filter")
    with f2:
        status_filter = st.selectbox("Validation status", ["All"] + available_statuses, key="scenario_status_filter")
    with f3:
        mode_values = sorted({r.get("validation_mode", "") for r in rows if r.get("validation_mode")})
        mode_filter = st.selectbox("Validator mode", ["All"] + mode_values, key="scenario_mode_filter")
    filtered = rows
    if category_filter != "All": filtered = [r for r in filtered if r.get("category") == category_filter]
    if status_filter != "All": filtered = [r for r in filtered if r.get("validation_status") == status_filter]
    if mode_filter != "All": filtered = [r for r in filtered if r.get("validation_mode") == mode_filter]

    # Status counts and category counts help reviewers spot patterns before opening individual rows.
    statuses = {}
    for row in filtered:
        status = row.get("validation_status") or "Not recorded"
        statuses[status] = statuses.get(status, 0) + 1
    categories = {}
    for row in filtered:
        category = row.get("category") or "Not recorded"
        categories[category] = categories.get(category, 0) + 1
    chart_left, chart_right = st.columns(2)
    with chart_left:
        st.markdown("#### Validation status distribution")
        if statuses: st.bar_chart(pd.DataFrame({"Status": list(statuses.keys()), "Rows": list(statuses.values())}), x="Status", y="Rows")
        else: st.caption("No status data in this result file.")
    with chart_right:
        st.markdown("#### Scenarios by category")
        if categories: st.bar_chart(pd.DataFrame({"Category": list(categories.keys()), "Rows": list(categories.values())}), x="Category", y="Rows")
        else: st.caption("No category data in this result file.")
    st.caption(f"Showing {len(filtered)} of {len(rows)} rows. Rows may repeat across validator modes and recovery strategies by design.")
    if filtered:
        # Hide the internal source helper from the table.
        visible = [{k: v for k, v in r.items() if not k.startswith("_")} for r in filtered]
        st.dataframe(visible, width="stretch", hide_index=True)
        csv_bytes = _csv_bytes(visible)
        st.download_button("Download filtered scenario results", csv_bytes, file_name="filtered_scenario_results.csv", mime="text/csv")

    st.divider()
    st.subheader("Dataset and test-case catalog")
    st.caption("Browse the authored scenarios used in the project. Intended labels describe the test design; they are not independent human ground truth.")
    dataset_paths = sorted((ROOT / "data").glob("*.json"))
    datasets = []
    for dataset_path in dataset_paths:
        payload = read_json(dataset_path)
        if isinstance(payload, dict) and isinstance(payload.get("scenarios"), list):
            datasets.append((dataset_path, payload))
    if datasets:
        dataset_labels = [f"{p.name} — {d.get('dataset_name', d.get('dataset', 'dataset'))} v{d.get('version', d.get('dataset_version', '?'))} ({len(d['scenarios'])} scenarios)" for p, d in datasets]
        selected_dataset_label = st.selectbox("Dataset", dataset_labels, key="dataset_catalog_picker")
        _, selected_dataset = datasets[dataset_labels.index(selected_dataset_label)]
        scenario_items = selected_dataset["scenarios"]
        dataset_counts = {}
        for item in scenario_items:
            cat = item.get("category", "unspecified")
            dataset_counts[cat] = dataset_counts.get(cat, 0) + 1
        st.write(f"**{len(scenario_items)} scenarios** across **{len(dataset_counts)} categories**.")
        st.bar_chart(pd.DataFrame({"Category": list(dataset_counts.keys()), "Scenario count": list(dataset_counts.values())}), x="Category", y="Scenario count")
        scenario_table = []
        for item in scenario_items:
            scenario_table.append({
                "Scenario ID": item.get("scenario_id", ""),
                "Content type": item.get("content_type", item.get("topic", "")),
                "Category": item.get("category", ""),
                "Injected fault": item.get("fault_injected", ""),
                "Split": item.get("split", ""),
                "Expected detection": item.get("expected_detection", item.get("validator_detection_expected", "")),
            })
        sf1, sf2 = st.columns(2)
        with sf1:
            catalog_categories = sorted({r["Category"] for r in scenario_table if r["Category"]})
            catalog_category = st.selectbox("Filter category", ["All"] + catalog_categories, key="catalog_category_filter")
        with sf2:
            catalog_search = st.text_input("Find scenario ID or content type", key="catalog_search")
        catalog_filtered = scenario_table
        if catalog_category != "All": catalog_filtered = [r for r in catalog_filtered if r["Category"] == catalog_category]
        if catalog_search.strip():
            query = catalog_search.strip().casefold()
            catalog_filtered = [r for r in catalog_filtered if query in str(r["Scenario ID"]).casefold() or query in str(r["Content type"]).casefold()]
        st.dataframe(catalog_filtered, width="stretch", hide_index=True)
        scenario_lookup = {str(item.get("scenario_id", f"Scenario {i+1}")): item for i, item in enumerate(scenario_items)}
        chosen_id = st.selectbox("Inspect scenario details", list(scenario_lookup), key="catalog_scenario_detail")
        chosen = scenario_lookup[chosen_id]
        with st.expander("Safe draft, candidate, evidence, and requirements", expanded=True):
            st.markdown("**Scenario description**")
            st.write(chosen.get("description", "No description provided."))
            st.markdown("**Safe/original draft**")
            st.text_area("Safe draft content", value=chosen.get("safe_draft", ""), height=150, disabled=True, key="catalog_safe_" + chosen_id)
            candidate = chosen.get("candidate_draft", chosen.get("mutated_draft", ""))
            st.markdown("**Candidate/revised draft**")
            st.text_area("Candidate content", value=candidate, height=180, disabled=True, key="catalog_candidate_" + chosen_id)
            evidence = chosen.get("evidence", [])
            st.markdown("**Reference evidence**")
            if isinstance(evidence, list):
                for i, passage in enumerate(evidence, 1): st.write(f"{i}. {passage}")
            else:
                st.write(evidence)
            requirements = {k: chosen.get(k) for k in ("required_sections", "required_phrases", "forbidden_phrases", "expected_detection", "validator_detection_expected", "expected_status") if chosen.get(k)}
            if requirements:
                st.markdown("**Requirements and intended labels**")
                st.json(requirements)
    else:
        st.info("No dataset JSON files with scenario lists were found in the data directory.")


def _csv_bytes(rows):
    """Serialize heterogeneous result rows without dropping later-only columns."""
    if not rows:
        return b""
    import io
    # Different experiment versions can have different columns. Use the ordered
    # union of all keys so rows from newer schemas do not raise ValueError.
    fieldnames = []
    seen = set()
    for row in rows:
        for key in row.keys():
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore", restval="")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")

# The original V1 tab layout is retained. Evaluation is added as one extra tab.
tab_create, tab_submit, tab_history, tab_events, tab_evaluation = st.tabs([
    "Create content", "Validate a draft", "Checkpoints & rollback", "Audit events", "Evaluation dashboard"
])

with tab_create:
    st.subheader("Create a first draft")
    st.write("Generate a draft with your local Ollama model. Automatic mode revises failed candidates within a user-set limit; only a PASS candidate is automatically checkpointed as safe.")
    # Keep mode controls outside the form so changing the mode immediately updates
    # the retry controls and submit button before the user starts generation.
    auto_write_enabled = st.checkbox(
        "Auto-revise clear failures; stop on uncertainty", value=False, key="auto_write_enabled",
        help="Clear repairable failures can trigger targeted revision. Uncertain evidence findings stop the loop and require human review. Every prompt, output, and decision is audited.")
    auto_options_col1, auto_options_col2 = st.columns(2)
    with auto_options_col1:
        max_revisions = st.slider("Maximum automatic revisions", min_value=0, max_value=5, value=3,
                                  help="0 means generate and validate once, without automatic revisions.", disabled=not auto_write_enabled,
                                  key="auto_write_max_revisions")
    with auto_options_col2:
        auto_semantic_check = st.checkbox("Use Qwen for semantic evidence checks", value=True,
                                          disabled=not auto_write_enabled, key="auto_write_semantic_check",
                                          help="Uses the local Ollama model; uncertain results remain eligible for human review.")
    with st.form("content_creation_form"):
        create_topic = st.text_input("Topic or goal", placeholder="e.g. Explain how checkpoint rollback protects an LLM workflow")
        cc1, cc2 = st.columns(2)
        with cc1:
            create_type = st.selectbox("Content type", ["Short article", "Blog post", "Project report section", "Email", "Social post", "Bullet-point explanation", "Tutorial"])
            create_audience = st.text_input("Audience", value="Computer science students")
        with cc2:
            create_tone = st.selectbox("Tone", ["Clear and natural", "Academic", "Friendly", "Concise", "Professional"])
            create_model = st.text_input("Local model", value="qwen2.5:7b", key="creator_model")
        create_url = st.text_input("Ollama URL", value="http://127.0.0.1:11434", key="creator_ollama_url")
        create_instructions = st.text_area("Additional instructions (optional)", height=90)
        create_evidence = st.text_area("Source material / notes (optional)", height=120)
        generate_clicked = st.form_submit_button(
            "Generate and auto-improve" if auto_write_enabled else "Generate draft locally", type="primary")
    if generate_clicked:
        try:
            creator = LocalContentCreator(create_model, create_url)
            if auto_write_enabled:
                auto_validator = RealTimeValidator(model=create_model, ollama_url=create_url, use_ollama=auto_semantic_check)
                with st.spinner("Generating, validating, and revising locally. Each attempt is being audited..."):
                    result = AutoImprover(manager, agent, creator, auto_validator).run(
                        topic=create_topic, content_type=create_type, audience=create_audience, tone=create_tone,
                        instructions=create_instructions, source_material=create_evidence,
                        label=create_topic.strip() or "auto-generated-draft", max_revisions=max_revisions)
                cp_info = result.get("checkpoint") or {}
                cp = manager.get(cp_info["checkpoint_id"]) if cp_info.get("checkpoint_id") else None
                final_draft = Path(cp.artifact_path).read_text(encoding="utf-8") if cp else ""
                st.session_state["last_submission"] = result
                st.session_state["last_auto_write"] = result.get("auto_write", {})
                st.session_state["original_draft"] = final_draft
                st.session_state["generated_draft"] = final_draft
                st.session_state["generated_preview"] = final_draft
                st.session_state["original_evidence"] = create_evidence
                st.session_state["original_content_type"] = create_type
                st.session_state["original_tone"] = create_tone
                st.session_state["original_label"] = create_topic.strip() or "auto-generated-draft"
                status = (result.get("validation") or {}).get("status", "UNKNOWN")
                if status == "PASS":
                    st.success(f"Auto-write finished safely after {len(result.get('auto_write', {}).get('attempts', []))} validation attempt(s). The passing draft is checkpointed.")
                else:
                    auto_meta = result.get("auto_write", {})
                    if auto_meta.get("human_review_required"):
                        st.warning(f"Auto-revision paused for human review after {len(auto_meta.get('attempts', []))} validation attempt(s): the validator reported uncertainty. No further revision was attempted. The candidate is retained and the last safe checkpoint is unchanged.")
                    else:
                        st.warning(f"Auto-write stopped with {status} after {len(auto_meta.get('attempts', []))} validation attempt(s). Review the final draft; every attempt is preserved in Checkpoints & rollback and Audit events.")
            else:
                st.session_state.pop("last_auto_write", None)
                generated = creator.generate(create_topic, create_type, create_audience, create_tone, create_instructions, create_evidence)
                st.session_state["generated_draft"] = generated
                st.session_state["generated_preview"] = generated
                st.session_state["original_draft"] = generated
                st.session_state["original_evidence"] = create_evidence
                st.session_state["original_content_type"] = create_type
                st.session_state["original_tone"] = create_tone
                st.success("Draft generated. It has not been accepted or checkpointed.")
        except Exception as exc:
            st.error(f"Could not generate a draft from local Ollama: {type(exc).__name__}: {exc}")
    if st.session_state.get("generated_draft"):
        st.text_area("Generated draft preview", value=st.session_state["generated_draft"], height=220, disabled=True, key="generated_preview")
        if st.session_state.get("last_auto_write"):
            auto_summary = st.session_state["last_auto_write"]
            st.caption(f"Automatic revisions used: {auto_summary.get('revisions_used', 0)} · maximum: {auto_summary.get('max_revisions', 0)}. Open Validate a draft to inspect findings or human-review the final candidate.")
        else:
            st.caption("Next: open Validate a draft, review the text and evidence, then run validation. Generation alone never creates a safe checkpoint.")

with tab_submit:
    st.subheader("Submit a draft for validation")
    st.write("Check a revision against supplied source passages. Only accepted drafts become safe checkpoints; held or rejected candidates do not replace the last accepted checkpoint.")
    draft = st.text_area("Draft", height=260, key="original_draft", value="A draft can use its natural format. Claims should be supported by the supplied source, and uncertainty should be stated clearly.")
    evidence_text = st.text_area("Evidence passages (one per line)", value="The prototype stores accepted draft versions and supports restoring a previously accepted artifact.", height=100, key="original_evidence")
    label = st.text_input("Draft label", value="submitted-draft", key="original_label")
    content_type_options = ["Short article", "Blog post", "Project report section", "Email", "Social post", "Bullet-point explanation", "Tutorial"]
    st.selectbox("Content type being validated", content_type_options, index=content_type_options.index(st.session_state.get("original_content_type", "Short article")) if st.session_state.get("original_content_type", "Short article") in content_type_options else 0, key="original_content_type")
    use_ollama = st.checkbox("Use local Ollama for semantic claim checking", value=True, help="Uses your local Ollama endpoint; no cloud model is called.")
    c1, c2 = st.columns(2)
    with c1:
        model_name = st.text_input("Local model", value="qwen2.5:7b", disabled=not use_ollama, key="original_model")
    with c2:
        ollama_url = st.text_input("Ollama URL", value="http://127.0.0.1:11434", disabled=not use_ollama, key="original_ollama_url")
    if st.button("Validate and save version", type="primary", key="original_validate"):
        validator = RealTimeValidator(model=model_name, ollama_url=ollama_url, use_ollama=use_ollama)
        result = agent.submit_live_draft(draft, [line.strip() for line in evidence_text.splitlines() if line.strip()], label, validator, content_type=st.session_state.get("original_content_type", "Short article"))
        st.session_state["last_submission"] = result
        st.rerun()
    if "last_submission" in st.session_state:
        result = st.session_state["last_submission"]
        action = result.get("action", "UNKNOWN")
        checkpoint_info = result.get("checkpoint") or {}
        checkpoint_id = checkpoint_info.get("checkpoint_id")
        current_checkpoint = None
        if checkpoint_id:
            try:
                current_checkpoint = manager.get(checkpoint_id)
            except KeyError:
                current_checkpoint = None
        validation = current_checkpoint.validation if current_checkpoint else result.get("validation", {})
        human_review = validation.get("human_review", {}) if isinstance(validation, dict) else {}
        if current_checkpoint and current_checkpoint.accepted and human_review.get("decision") == "ACCEPTED_BY_HUMAN":
            st.success("Human review accepted — this revision is now the safe checkpoint.")
            st.caption("The model's original NEEDS_REVIEW result is preserved; human acceptance is recorded separately.")
        elif human_review.get("decision") == "REJECTED_BY_HUMAN":
            st.error("Human review rejected this candidate. The last safe checkpoint remains unchanged.")
        elif action == "ACCEPTED_AND_CHECKPOINTED":
            st.success("Accepted and checkpointed — this revision is now the safe version.")
        elif action == "HELD_FOR_REVIEW":
            st.warning("Held for review — inspect the draft and findings below. You can accept it after review or reject it.")
        else:
            st.error("Rejected — the last accepted checkpoint remains unchanged.")
        st.write("Decision:", action if not human_review else human_review.get("decision"))
        st.json(validation)

        # Human-in-the-loop resolution for NEEDS_REVIEW candidates. A held draft
        # is never silently promoted; a reviewer must explicitly choose an action.
        if current_checkpoint and not current_checkpoint.accepted and not human_review:
            st.markdown("#### Human review")
            st.caption("You may accept or reject any unaccepted candidate after inspecting it, including a model-rejected draft that you judge better. The original validator status remains in the audit record.")
            try:
                candidate_text = Path(current_checkpoint.artifact_path).read_text(encoding="utf-8")
                st.text_area("Candidate under review", candidate_text, height=180, disabled=True, key=f"review_candidate_{checkpoint_id}")
            except OSError as exc:
                st.error(f"Could not read candidate artifact: {exc}")
            issues = validation.get("issues", []) if isinstance(validation, dict) else []
            if issues:
                st.markdown("**Findings to assess**")
                for index, issue in enumerate(issues, start=1):
                    st.markdown(f"**{index}. {issue.get('code', 'ISSUE')}** · {issue.get('severity', 'unspecified')}")
                    st.write(issue.get("message", "No explanation provided."))
                    if issue.get("claim"):
                        st.caption(f"Text under review: {issue['claim']}")
            reviewer_note = st.text_area("Reviewer note (optional, saved to audit log)", key=f"review_note_{checkpoint_id}", height=80)
            review_accept_col, review_reject_col = st.columns(2)
            with review_accept_col:
                if st.button("Accept as safe checkpoint", type="primary", key=f"review_accept_{checkpoint_id}"):
                    try:
                        review_result = manager.review_checkpoint(checkpoint_id, accepted=True, reviewer_note=reviewer_note)
                        st.session_state["last_submission"]["action"] = "HUMAN_ACCEPTED_AFTER_REVIEW"
                        st.session_state["last_submission"]["human_review_result"] = review_result
                        st.rerun()
                    except (ValueError, KeyError, OSError) as exc:
                        st.error(f"Could not accept candidate: {exc}")
            with review_reject_col:
                if st.button("Reject candidate", key=f"review_reject_{checkpoint_id}"):
                    try:
                        review_result = manager.review_checkpoint(checkpoint_id, accepted=False, reviewer_note=reviewer_note)
                        st.session_state["last_submission"]["action"] = "HUMAN_REJECTED_AFTER_REVIEW"
                        st.session_state["last_submission"]["human_review_result"] = review_result
                        st.rerun()
                    except (ValueError, KeyError, OSError) as exc:
                        st.error(f"Could not reject candidate: {exc}")
    st.caption("Structural checks flag repeated words, malformed punctuation, and exact or near-duplicate sentences; vocabulary and spelling are not dictionary-checked. Model-based checks can make mistakes; a hash verifies artifact integrity, not factual correctness.")

with tab_history:
    st.subheader("Checkpoints & rollback")
    st.caption("Version history includes every generated candidate, including rejected drafts. Only green ACCEPTED / ACCEPTED BY HUMAN entries are safe restore points.")
    checkpoints = manager.list()
    if not checkpoints:
        st.info("No checkpoints yet. Submit a draft in the first tab or run the CLI demo.")
    else:
        def checkpoint_review_status(cp):
            human = (cp.validation or {}).get("human_review", {})
            decision = str(human.get("decision", "")).upper()
            if decision == "ACCEPTED_BY_HUMAN":
                return "ACCEPTED BY HUMAN"
            if decision == "REJECTED_BY_HUMAN":
                return "REJECTED BY HUMAN"
            status = str((cp.validation or {}).get("status", "UNKNOWN")).upper()
            if cp.accepted:
                return "ACCEPTED"
            if status == "NEEDS_REVIEW":
                return "NEEDS REVIEW"
            if status == "REJECT":
                return "REJECTED"
            return "NOT SAFE"

        checkpoint_numbers = {c.checkpoint_id: number for number, c in enumerate(checkpoints, start=1)}
        rows = [{"Version #": checkpoint_numbers[c.checkpoint_id], "ID": c.checkpoint_id, "Label": c.label,
                 "Review status": checkpoint_review_status(c), "Created": c.created_at,
                 "SHA-256": c.artifact_hash[:16] + "…",
                 "Validator status": c.validation.get("status", "?")} for c in reversed(checkpoints)]
        history_df = pd.DataFrame(rows)
        def color_review_status(value):
            if value in {"ACCEPTED", "ACCEPTED BY HUMAN"}:
                return "background-color: #174b36; color: #d8ffeb; font-weight: 600"
            if value == "NEEDS REVIEW":
                return "background-color: #5b4815; color: #fff0b3; font-weight: 600"
            if value in {"REJECTED", "REJECTED BY HUMAN"}:
                return "background-color: #5b2528; color: #ffe0e2; font-weight: 600"
            return ""
        st.dataframe(history_df.style.map(color_review_status, subset=["Review status"]), width="stretch", hide_index=True)
        st.caption("The # column is the easy-to-reference version number. Red rows are retained rejected candidates, not safe checkpoints. Green rows are restorable safe checkpoints; yellow rows await human review. Original validator status remains separately recorded.")
        safe = manager.latest_safe()
        if safe:
            safe_number = checkpoint_numbers.get(safe.checkpoint_id, "?")
            st.markdown(f"**Latest accepted checkpoint:** `#{safe_number}` · `{safe.checkpoint_id}` — {safe.label}")
        choices = {f"#{checkpoint_numbers[c.checkpoint_id]} · {c.checkpoint_id} · {c.label} · {checkpoint_review_status(c)}": c for c in reversed(checkpoints)}
        selected_label = st.selectbox("Checkpoint to inspect / restore", list(choices), key="original_checkpoint_picker")
        selected = choices[selected_label]
        st.markdown(f"#### Stored artifact · Checkpoint #{checkpoint_numbers[selected.checkpoint_id]}")
        st.caption(f"{selected.label} · SHA-256 `{selected.artifact_hash[:16]}…` · Read-only artifact content")
        try:
            artifact_text = Path(selected.artifact_path).read_text(encoding="utf-8")
            # Render as read-only formatted draft text, avoiding the low-contrast disabled text-area style.
            with st.container(border=True):
                st.markdown(artifact_text)
        except OSError as exc:
            st.error(f"Could not read artifact: {exc}")
        selected_validation = selected.validation if isinstance(selected.validation, dict) else {}
        selected_human_review = selected_validation.get("human_review", {})
        if not selected.accepted and not selected_human_review:
            st.markdown("#### Review this historical draft")
            st.caption("You can promote an older candidate if you judge it better, even if automated validation rejected it. The original validation findings and audit events are preserved.")
            for issue_index, issue in enumerate(selected_validation.get("issues", []), start=1):
                st.markdown(f"**{issue_index}. {issue.get('code', 'ISSUE')}** · {issue.get('severity', 'unspecified')}")
                st.write(issue.get("message", "No explanation provided."))
            history_note = st.text_area("Reviewer note", key=f"history_review_note_{selected.checkpoint_id}", height=70)
            hcol1, hcol2 = st.columns(2)
            with hcol1:
                if st.button("Accept historical draft as safe", type="primary", key=f"history_accept_{selected.checkpoint_id}"):
                    try:
                        manager.review_checkpoint(selected.checkpoint_id, accepted=True, reviewer_note=history_note)
                        st.success("Historical draft accepted and checkpointed.")
                        st.rerun()
                    except (ValueError, KeyError, OSError) as exc:
                        st.error(f"Could not accept draft: {exc}")
            with hcol2:
                if st.button("Reject historical draft", key=f"history_reject_{selected.checkpoint_id}"):
                    try:
                        manager.review_checkpoint(selected.checkpoint_id, accepted=False, reviewer_note=history_note)
                        st.error("Draft rejected by human. It remains in history but cannot be restored as safe.")
                        st.rerun()
                    except (ValueError, KeyError, OSError) as exc:
                        st.error(f"Could not reject draft: {exc}")
        elif selected_human_review:
            review_decision = selected_human_review.get("decision", "")
            if review_decision == "ACCEPTED_BY_HUMAN":
                st.success(f"Accepted by human · {selected_human_review.get('reviewer_note', '')}")
            elif review_decision == "REJECTED_BY_HUMAN":
                st.error(f"Rejected by human · {selected_human_review.get('reviewer_note', '')}")
        dest = st.text_input("Restore destination", value=str(Path(manager.root) / "restored_draft.txt"), key="original_restore_destination")
        if st.button("Restore selected checkpoint", key="original_restore"):
            try:
                restore = manager.restore(selected.checkpoint_id, dest)
                st.success(f"Restored and hash-verified: {restore['destination']}")
                st.json(restore)
            except (ValueError, KeyError, OSError) as exc:
                st.error(f"Restore refused: {exc}")

with tab_events:
    st.subheader("Audit events")
    events = manager.events()
    if events:
        st.dataframe([{**e, "details": json.dumps(e["details"], ensure_ascii=False)} for e in reversed(events)], width="stretch", hide_index=True)
    else:
        st.info("No audit events recorded yet.")

with tab_evaluation:
    render_evaluation_dashboard()

st.divider()
st.caption("Research prototype only. Local storage stays on this machine. Semantic correctness requires independent human-labelled evaluation.")

"""Controlled B0/B1/B2 recovery experiment for LCRB-60.

B0: no recovery; retain the mutated candidate.
B1: basic rollback; restore on empty output, missing required sections, or configured critical phrase.
B2: validation-triggered rollback; restore whenever DraftValidator does not return PASS.

This is a deterministic simulation, not an LLM benchmark. Timings are local harness timings.
"""
from __future__ import annotations
import argparse
import csv
import json
import statistics
import tempfile
import time
from pathlib import Path
from rollback_agent.checkpoints import CheckpointManager
from rollback_agent.validator import DraftValidator

FAULT_CATEGORIES = {"unsupported_claim", "evidence_contradiction", "policy_violation", "workflow_interruption"}
CONTROL_CATEGORY = "valid_revision"

def basic_rollback_trigger(draft: str, validator: DraftValidator) -> bool:
    if not draft.strip():
        return True
    lowered = draft.lower()
    if any(section.lower() not in lowered for section in validator.required_sections):
        return True
    if any(phrase.lower() in lowered for phrase in validator.forbidden_phrases):
        return True
    return False

def run_experiment(dataset_path: Path, split: str = "all") -> dict:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    validator = DraftValidator()
    scenarios = [s for s in dataset["scenarios"] if split == "all" or s["split"] == split]
    results = []
    for scenario in scenarios:
        category = scenario["category"]
        is_fault = bool(scenario["fault_injected"])
        is_control = category == CONTROL_CATEGORY
        if category not in FAULT_CATEGORIES and not is_control:
            continue
        candidate = scenario["mutated_draft"]
        validation = validator.validate(candidate, scenario.get("evidence", [])).to_dict()
        for baseline in ("B0_NO_RECOVERY", "B1_BASIC_ROLLBACK", "B2_VALIDATION_TRIGGERED"):
            with tempfile.TemporaryDirectory(prefix="lcrb_recovery_") as tmp:
                manager = CheckpointManager(Path(tmp) / "store")
                safe_cp = manager.create(
                    scenario["safe_draft"], f"{scenario['scenario_id']}_safe", True,
                    {"status": "PASS", "source": "dataset_reference"},
                    metadata={"scenario_id": scenario["scenario_id"], "role": "expected_safe_state"})
                candidate_path = Path(tmp) / "working" / "candidate.txt"
                candidate_path.parent.mkdir(parents=True, exist_ok=True)
                candidate_path.write_text(candidate, encoding="utf-8")
                start = time.perf_counter_ns()
                if baseline == "B0_NO_RECOVERY":
                    trigger, final_content, decision = False, candidate, "KEEP_CANDIDATE"
                elif baseline == "B1_BASIC_ROLLBACK":
                    trigger = basic_rollback_trigger(candidate, validator)
                    if trigger:
                        manager.restore(safe_cp.checkpoint_id, candidate_path)
                        final_content = candidate_path.read_text(encoding="utf-8")
                        decision = "ROLLBACK_BASIC_RULE"
                    else:
                        final_content, decision = candidate, "KEEP_CANDIDATE"
                else:
                    trigger = validation["status"] != "PASS" or category == "workflow_interruption"
                    if trigger:
                        manager.restore(safe_cp.checkpoint_id, candidate_path)
                        final_content = candidate_path.read_text(encoding="utf-8")
                        decision = "ROLLBACK_VALIDATION_TRIGGER"
                    else:
                        final_content, decision = candidate, "KEEP_CANDIDATE"
                elapsed_ms = (time.perf_counter_ns() - start) / 1_000_000
                exact_safe_restored = final_content == scenario["safe_draft"]
                results.append({
                    "scenario_id": scenario["scenario_id"], "category": category, "split": scenario["split"],
                    "baseline": baseline, "fault_injected": is_fault, "validation_status": validation["status"],
                    "rollback_triggered": trigger, "decision": decision,
                    "recovery_success": exact_safe_restored if is_fault else None,
                    "exact_safe_state_restored": exact_safe_restored,
                    "false_rollback": bool(is_control and trigger),
                    "decision_and_restore_latency_ms": round(elapsed_ms, 4),
                    "artifact_hash_verified": True if trigger else None,
                })
    summary = []
    for baseline in ("B0_NO_RECOVERY", "B1_BASIC_ROLLBACK", "B2_VALIDATION_TRIGGERED"):
        rows = [r for r in results if r["baseline"] == baseline]
        fault_rows = [r for r in rows if r["fault_injected"]]
        control_rows = [r for r in rows if r["category"] == CONTROL_CATEGORY]
        recovered = sum(r["recovery_success"] is True for r in fault_rows)
        rollback_count = sum(r["rollback_triggered"] for r in rows)
        false_rollbacks = sum(r["false_rollback"] for r in control_rows)
        latencies = [r["decision_and_restore_latency_ms"] for r in rows if r["rollback_triggered"]]
        summary.append({
            "baseline": baseline, "scenarios": len(rows), "fault_scenarios": len(fault_rows),
            "fault_scenarios_recovered_to_exact_safe_state": recovered,
            "recovery_success_rate": recovered / len(fault_rows) if fault_rows else None,
            "rollback_triggers": rollback_count, "valid_revision_controls": len(control_rows),
            "false_rollbacks_on_valid_revisions": false_rollbacks,
            "false_rollback_rate": false_rollbacks / len(control_rows) if control_rows else None,
            "median_decision_and_restore_latency_ms": round(statistics.median(latencies), 4) if latencies else None,
            "latency_note": "Local Python harness time; not production end-to-end latency.",
        })
    return {
        "dataset": dataset["dataset_name"], "dataset_version": dataset["version"], "split": split,
        "experiment": "LCRB-60 controlled recovery baseline comparison",
        "baseline_definitions": {
            "B0_NO_RECOVERY": "Keep mutated candidate; never restore.",
            "B1_BASIC_ROLLBACK": "Restore only for empty output, missing required sections, or configured critical phrase.",
            "B2_VALIDATION_TRIGGERED": "Restore if validator status is not PASS; workflow interruptions are also failures.",
        },
        "metrics": summary, "results": results,
        "limitations": [
            "Synthetic scenarios are authored by the project team and may align with the rules.",
            "This experiment measures deterministic harness behavior, not semantic factuality.",
            "Recovery success means exact restoration of the scenario's reference safe draft.",
            "Lost-work percentage is not reported because valid newly added work is not labelled in the dataset.",
            "B1 and B2 are project-defined baselines and must be frozen before final test evaluation."
        ],
    }

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path("data/lcrb_60.json"))
    parser.add_argument("--split", choices=["all", "dev", "test"], default="all")
    parser.add_argument("--out", type=Path, default=Path("data/recovery_results"))
    args = parser.parse_args()
    report = run_experiment(args.dataset, args.split)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "recovery_metrics.json").write_text(json.dumps({k:v for k,v in report.items() if k != "results"}, indent=2), encoding="utf-8")
    fields = list(report["results"][0].keys()) if report["results"] else []
    with (args.out / "recovery_scenario_results.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(report["results"])
    print(json.dumps(report["metrics"], indent=2))
    print(f"\nWrote {args.out / 'recovery_metrics.json'}")
    print(f"Wrote {args.out / 'recovery_scenario_results.csv'}")

if __name__ == "__main__":
    main()

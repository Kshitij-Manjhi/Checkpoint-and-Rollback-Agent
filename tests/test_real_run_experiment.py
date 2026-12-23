import json
from pathlib import Path
from rollback_agent.realtime import RealTimeValidator
from real_run_experiment import run_experiment

def test_urban_gardening_dataset_has_expected_categories():
    data=json.loads(Path("data/urban_gardening_pilot.json").read_text(encoding="utf-8"))
    assert len(data["scenarios"]) == 15
    assert {s["category"] for s in data["scenarios"]} == {"unsupported_claim", "evidence_contradiction", "policy_violation", "workflow_interruption", "valid_revision"}
    assert all("urban gardening" in data["note"].lower() or s["topic"] == "urban_gardening" for s in data["scenarios"])
    assert next(s for s in data["scenarios"] if s["category"] == "workflow_interruption" and s["scenario_id"].endswith("01"))["candidate_draft"] == ""

def test_real_run_experiment_pipeline_without_ollama(tmp_path):
    report=run_experiment(Path("data/urban_gardening_pilot.json"), use_ollama=False, limit=2)
    assert report["scenario_count"] == 2
    assert len(report["results"]) == 6
    assert {r["baseline"] for r in report["results"]} == {"B0_NO_RECOVERY", "B1_BASIC_ROLLBACK", "B2_VALIDATION_TRIGGERED"}
    assert all("validation_status" in r and "exact_safe_state_restored" in r for r in report["results"])

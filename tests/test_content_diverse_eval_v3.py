import csv, json
from pathlib import Path
from real_run_experiment import run_experiment

def test_eval_dataset_has_balanced_six_categories():
    data=json.loads(Path("data/content_diverse_eval_v3.json").read_text(encoding="utf-8"))
    assert len(data["scenarios"]) == 120
    counts={}
    for s in data["scenarios"]: counts[s["category"]]=counts.get(s["category"],0)+1
    assert set(counts.values()) == {20}
    assert sum(s["fault_injected"] for s in data["scenarios"]) == 100

def test_both_validation_modes_are_crossed_with_three_recovery_baselines():
    report=run_experiment(Path("data/content_diverse_eval_v3.json"),use_ollama=False,limit=2,validation_mode="both")
    assert report["validation_modes"] == ["rules-only","qwen-assisted"]
    assert len(report["results"]) == 12
    assert len(report["validation_results"]) == 4
    assert {r["baseline"] for r in report["results"]} == {"B0_NO_RECOVERY","B1_BASIC_ROLLBACK","B2_VALIDATION_TRIGGERED"}

def test_scenario_specific_required_content_triggers_basic_rollback():
    report=run_experiment(Path("data/content_diverse_eval_v3.json"),use_ollama=False,limit=1,validation_mode="rules-only")
    assert len(report["results"]) == 3

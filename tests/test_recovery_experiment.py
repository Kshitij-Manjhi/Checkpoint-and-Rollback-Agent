from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parents[1]))
from recovery_experiment import run_experiment

DATASET = Path(__file__).parents[1] / "data" / "lcrb_60.json"

def test_validation_triggered_recovers_fault_cases_in_synthetic_harness():
    report = run_experiment(DATASET, "all")
    metrics = {m["baseline"]: m for m in report["metrics"]}
    assert metrics["B0_NO_RECOVERY"]["recovery_success_rate"] == 0.0
    assert metrics["B1_BASIC_ROLLBACK"]["recovery_success_rate"] < 1.0
    assert metrics["B2_VALIDATION_TRIGGERED"]["recovery_success_rate"] == 1.0

def test_valid_revision_controls_are_not_rolled_back_in_current_synthetic_set():
    report = run_experiment(DATASET, "all")
    metrics = {m["baseline"]: m for m in report["metrics"]}
    for baseline in metrics.values():
        assert baseline["false_rollbacks_on_valid_revisions"] == 0

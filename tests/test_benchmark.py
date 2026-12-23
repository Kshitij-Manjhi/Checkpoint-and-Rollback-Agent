import json
from pathlib import Path
from rollback_agent.benchmark import run

def test_dataset_has_60_scenarios_and_expected_split():
    path = Path(__file__).parents[1] / "data" / "lcrb_60.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert len(raw["scenarios"]) == 60
    assert sum(s["split"] == "dev" for s in raw["scenarios"]) == 15
    assert sum(s["split"] == "test" for s in raw["scenarios"]) == 45

def test_baseline_runner_returns_metrics():
    path = Path(__file__).parents[1] / "data" / "lcrb_60.json"
    report = run(path, "all")
    assert report["metrics"]["scenario_count"] == 60
    assert report["metrics"]["content_fault_cases"] == 36
    assert report["metrics"]["valid_revision_controls"] == 12

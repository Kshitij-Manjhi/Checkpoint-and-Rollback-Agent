import json
from pathlib import Path

def test_stress_dataset_has_broad_coverage_and_blind_packet():
    data=json.loads(Path("data/content_quality_stress_test_v1.json").read_text(encoding="utf-8"))
    assert data["scenario_count"] == 170
    assert len(data["scenarios"]) == 170
    assert len(data["design"]["categories"]) >= 12
    assert len(data["design"]["content_types"]) >= 6
    assert len(data["design"]["tones"]) == 5
    assert all(s["human_label"] == "" for s in data["scenarios"])
    assert any("gummy bear" in s["candidate_draft"].lower() for s in data["scenarios"])

def test_runner_can_run_one_case_without_ollama(tmp_path):
    from content_quality_experiment import run
    result=run(Path("data/content_quality_stress_test_v1.json"),tmp_path,use_ollama=False,limit=1)
    assert result["scenario_count"] == 1
    assert list(tmp_path.glob("*.csv"))
    assert list(tmp_path.glob("*.json"))

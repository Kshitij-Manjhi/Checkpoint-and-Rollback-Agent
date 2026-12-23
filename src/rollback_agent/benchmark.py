"""Run the transparent baseline validator against the synthetic LCRB-60 dataset.

This measures only configured rule/lexical behavior. It is not semantic fact checking
and does not measure rollback success or workflow interruption recovery.
"""
from __future__ import annotations
import argparse, json, csv
from dataclasses import asdict
from pathlib import Path
from rollback_agent.validator import DraftValidator

CONTENT_CATEGORIES = {"unsupported_claim", "evidence_contradiction", "policy_violation"}

def run(dataset_path: Path, split: str = "all") -> dict:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    validator = DraftValidator()
    results = []
    for s in raw["scenarios"]:
        if split != "all" and s["split"] != split:
            continue
        if s["category"] == "workflow_interruption":
            result = {"status": "NOT_APPLICABLE", "issues": [], "detected": None}
        else:
            vr = validator.validate(s["mutated_draft"], s["evidence"])
            detected = vr.status != "PASS"
            result = {"status": vr.status, "issues": [asdict(i) for i in vr.issues], "detected": detected}
        results.append({"scenario_id": s["scenario_id"], "category": s["category"], "split": s["split"],
                        "fault_injected": s["fault_injected"], "expected_status": s["expected_status"], **result})
    scored = [r for r in results if r["category"] in CONTENT_CATEGORIES or r["category"] == "valid_revision"]
    positives = [r for r in scored if r["fault_injected"]]
    controls = [r for r in scored if not r["fault_injected"]]
    tp = sum(bool(r["detected"]) for r in positives)
    fn = len(positives) - tp
    fp = sum(bool(r["detected"]) for r in controls)
    tn = len(controls) - fp
    metrics = {
      "dataset": raw["dataset_name"], "dataset_version": raw["version"], "split": split,
      "scenario_count": len(results), "content_fault_cases": len(positives), "valid_revision_controls": len(controls),
      "true_positive": tp, "false_negative": fn, "false_positive": fp, "true_negative": tn,
      "detection_recall": tp / (tp + fn) if tp + fn else None,
      "false_positive_rate": fp / (fp + tn) if fp + tn else None,
      "workflow_interruption_cases_not_scored_for_content_detection": sum(r["category"] == "workflow_interruption" for r in results),
      "warning": "Synthetic preliminary baseline result only; lexical checks do not establish semantic factual correctness."
    }
    return {"metrics": metrics, "results": results}

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--dataset', type=Path, default=Path('data/lcrb_60.json'))
    p.add_argument('--split', choices=['all','dev','test'], default='all')
    p.add_argument('--out', type=Path, default=Path('data/benchmark_results'))
    args = p.parse_args()
    report = run(args.dataset, args.split)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out/'metrics.json').write_text(json.dumps(report['metrics'], indent=2), encoding='utf-8')
    with (args.out/'scenario_results.csv').open('w', newline='', encoding='utf-8') as f:
        fields = ['scenario_id','category','split','fault_injected','expected_status','status','detected','issues']
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for r in report['results']:
            row = dict(r); row['issues'] = json.dumps(row['issues']); w.writerow({k: row.get(k) for k in fields})
    print(json.dumps(report['metrics'], indent=2))
    print(f"\nWrote {args.out/'metrics.json'} and {args.out/'scenario_results.csv'}")
if __name__ == '__main__': main()

"""Run the content-quality stress dataset sequentially.

Default is deterministic-only (low resource). Use --ollama to invoke the local
model for semantic claim review. This is an exploratory harness, not a ground-truth scorer.
"""
from __future__ import annotations
import argparse, csv, json, time
from pathlib import Path
from rollback_agent.realtime import RealTimeValidator

ROOT = Path(__file__).resolve().parent
DEFAULT_DATASET = ROOT / "data" / "content_quality_stress_test_v1.json"
DEFAULT_OUT = ROOT / "data" / "content_quality_runs"

def run(dataset_path: Path, out_dir: Path, use_ollama: bool = False, limit: int | None = None,
        model: str = "qwen2.5:7b", ollama_url: str = "http://127.0.0.1:11434", timeout: float = 25) -> dict:
    payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    scenarios = payload["scenarios"][:limit] if limit else payload["scenarios"]
    validator = RealTimeValidator(use_ollama=use_ollama, model=model, ollama_url=ollama_url,
                                  timeout=timeout, max_claims_per_draft=8)
    rows=[]
    out_dir.mkdir(parents=True,exist_ok=True)
    stamp=time.strftime('%Y%m%d-%H%M%S')
    csv_path=out_dir/f"content_quality_results_{stamp}.csv"
    json_path=out_dir/f"content_quality_metrics_{stamp}.json"
    fields=["scenario_id","category","content_type","tone","fault_injected","expected_action","expected_findings","validation_status","checked_claims","model_used","elapsed_ms","issue_codes","issue_details","runtime_error","human_label","human_notes"]
    with csv_path.open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); f.flush()
        for index, scenario in enumerate(scenarios, 1):
            runtime_error = ""
            validation_started = time.perf_counter()
            try:
                result=validator.validate_revision(scenario["candidate_draft"], scenario.get("evidence", []),
                                                   previous_draft=scenario.get("safe_draft", ""),
                                                   required_sections=scenario.get("required_sections", []),
                                                   required_phrases=scenario.get("required_phrases", []),
                                                   forbidden_phrases=scenario.get("forbidden_phrases", []),
                                                   content_type=scenario.get("content_type", "General content"))
                actual=result.to_dict()
            except Exception as exc:
                # Preserve completed work and keep the experiment moving; errors are explicit, never counted as PASS.
                runtime_error=f"{type(exc).__name__}: {exc}"
                actual={"status":"ERROR", "checked_claims":0, "model_used":None,
                        "elapsed_ms":(time.perf_counter()-validation_started)*1000,
                        "issues":[{"code":"VALIDATOR_RUNTIME_ERROR", "severity":"error",
                                   "message":runtime_error, "source":"experiment-runner"}]}
            row={
              "scenario_id":scenario["scenario_id"], "category":scenario["category"],
              "content_type":scenario["content_type"], "tone":scenario["tone"],
              "fault_injected":scenario["fault_injected"], "expected_action":scenario["expected_action"],
              "expected_findings":";".join(scenario["expected_findings"]),
              "validation_status":actual["status"], "checked_claims":actual["checked_claims"],
              "model_used":actual["model_used"] or "", "elapsed_ms":actual["elapsed_ms"],
              "issue_codes":";".join(dict.fromkeys(i["code"] for i in actual["issues"])),
              "issue_details":json.dumps(actual["issues"],ensure_ascii=False), "runtime_error":runtime_error,
              "human_label":"", "human_notes":""
            }
            rows.append(row); writer.writerow(row); f.flush()
            print(f"[{index}/{len(scenarios)}] {scenario['scenario_id']} {scenario['category']} -> {actual['status']} ({actual['elapsed_ms']:.0f} ms)", flush=True)
    counts={}
    for row in rows: counts[row['validation_status']]=counts.get(row['validation_status'],0)+1
    category_counts={}
    for row in rows:
        key=(row['category'],row['validation_status']); category_counts[f"{key[0]}|{key[1]}"]=category_counts.get(f"{key[0]}|{key[1]}",0)+1
    metrics={"dataset":payload['dataset_name'],"dataset_version":payload['version'],"scenario_count":len(rows),
      "mode":"ollama-assisted" if use_ollama else "deterministic-only",
      "model":model if use_ollama else None,"status_counts":counts,"category_status_counts":category_counts,
      "median_latency_ms":sorted(r['elapsed_ms'] for r in rows)[len(rows)//2] if rows else None,
      "interpretation":"Exploratory results only. Expected labels are project-authored hypotheses, not independent gold labels. Human annotation is required. Deterministic-only mode intentionally sends relevant claims to review rather than asserting semantic support."}
    json_path.write_text(json.dumps({"metrics":metrics,"results":rows},indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps(metrics,indent=2)); print(f"\nSaved: {csv_path}\nSaved: {json_path}")
    return metrics

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset',type=Path,default=DEFAULT_DATASET)
    p.add_argument('--out',type=Path,default=DEFAULT_OUT)
    p.add_argument('--ollama',action='store_true',help='Enable local Ollama semantic review; slower and uses CPU/GPU.')
    p.add_argument('--limit',type=int,default=None,help='Run first N cases for a smoke test.')
    p.add_argument('--model',default='qwen2.5:7b')
    p.add_argument('--ollama-url',default='http://127.0.0.1:11434')
    p.add_argument('--timeout',type=float,default=25)
    args=p.parse_args()
    if args.limit is not None and args.limit < 1: p.error('--limit must be at least 1')
    run(args.dataset,args.out,args.ollama,args.limit,args.model,args.ollama_url,args.timeout)
if __name__=='__main__': main()

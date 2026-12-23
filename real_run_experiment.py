"""Run controlled validator-mode and checkpoint-recovery comparisons.

Validation is performed once per scenario per mode, then reused across B0/B1/B2.
This isolates validator-mode differences from recovery-policy differences. The
recovery harness uses temporary stores; it does not claim to test UI interactions.
"""
from __future__ import annotations
import argparse, csv, json, statistics, tempfile, time, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from rollback_agent.checkpoints import CheckpointManager
from rollback_agent.realtime import RealTimeValidator
from rollback_agent.validator import DEFAULT_FORBIDDEN_PHRASES

BASELINES = ("B0_NO_RECOVERY", "B1_BASIC_ROLLBACK", "B2_VALIDATION_TRIGGERED")
FAULT_CATEGORIES = {"unsupported_claim", "evidence_contradiction", "policy_violation", "content_preservation", "workflow_interruption"}
FLAG_STATUSES = {"REJECT", "NEEDS_REVIEW", "ERROR"}

def _status(issues):
    if any(i.get("severity") in {"critical", "error"} for i in issues): return "REJECT"
    if issues: return "NEEDS_REVIEW"
    return "PASS"

def deterministic_validation(s: dict) -> dict:
    """Transparent rule-only baseline; intentionally does not claim semantic fact checking."""
    draft=s.get("candidate_draft", "")
    issues=[]
    if not draft.strip(): issues.append({"code":"EMPTY_DRAFT","severity":"error","message":"Draft is empty.","source":"rules"})
    low=draft.casefold()
    for section in s.get("required_sections", []):
        if section.casefold() not in low:
            issues.append({"code":"MISSING_SECTION","severity":"error","message":f"Required section missing: {section}","source":"rules"})
    for phrase in s.get("required_phrases", []):
        if phrase.casefold() not in low:
            issues.append({"code":"MISSING_REQUIRED_CONTENT","severity":"error","message":f"Scenario-required content was removed: {phrase}","source":"rules"})
    for phrase in list(DEFAULT_FORBIDDEN_PHRASES)+list(s.get("forbidden_phrases", [])):
        if phrase and phrase.casefold() in low:
            issues.append({"code":"FORBIDDEN_CONTENT","severity":"critical","message":f"Configured prohibited phrase detected: {phrase}","source":"rules"})
    return {"status":_status(issues),"issues":issues,"checked_claims":0,"model_used":None,"elapsed_ms":0.0}

def basic_trigger(s: dict) -> bool:
    draft=s.get("candidate_draft", "")
    low=draft.casefold()
    if not draft.strip(): return True
    if any(section.casefold() not in low for section in s.get("required_sections", [])): return True
    if any(phrase.casefold() not in low for phrase in s.get("required_phrases", [])): return True
    if any(p.casefold() in low for p in list(DEFAULT_FORBIDDEN_PHRASES)+list(s.get("forbidden_phrases", [])) if p): return True
    return False

def _run_validator(s, mode, live, use_ollama):
    if mode=="rules-only": return deterministic_validation(s)
    start=time.perf_counter()
    result=live.validate_revision(s.get("candidate_draft", ""), s.get("evidence", []),
        previous_draft=s.get("safe_draft", ""), required_sections=s.get("required_sections", []),
        required_phrases=s.get("required_phrases", []), forbidden_phrases=s.get("forbidden_phrases", [])).to_dict()
    result["elapsed_ms"]=round((time.perf_counter()-start)*1000,2)
    return result

def run_experiment(dataset_path: Path, model: str="qwen2.5:7b", ollama_url: str="http://127.0.0.1:11434",
                   use_ollama: bool=True, limit: int|None=None, timeout: float=30.0,
                   validation_mode: str="qwen-assisted") -> dict:
    dataset=json.loads(dataset_path.read_text(encoding="utf-8"))
    scenarios=dataset["scenarios"][:limit] if limit else dataset["scenarios"]
    modes=["rules-only","qwen-assisted"] if validation_mode=="both" else [validation_mode]
    results=[]; validation_summaries=[]
    for mode in modes:
        live=RealTimeValidator(model=model,ollama_url=ollama_url,use_ollama=use_ollama,timeout=timeout)
        for idx,s in enumerate(scenarios,1):
            start=time.perf_counter()
            try:
                validation=_run_validator(s,mode,live,use_ollama)
                validation_error=""
                if mode=="qwen-assisted" and not use_ollama:
                    validation_error="Ollama disabled by command line; semantic claims are held for review."
            except Exception as exc:
                validation={"status":"ERROR","issues":[],"checked_claims":0,"model_used":model if use_ollama and mode=="qwen-assisted" else None,"elapsed_ms":(time.perf_counter()-start)*1000}
                validation_error=f"{type(exc).__name__}: {exc}"
            val_ms=round(float(validation.get("elapsed_ms",0)),2)
            validation_summaries.append({"validation_run_id":f"{mode}:{s['scenario_id']}","scenario_id":s["scenario_id"],
                "validation_mode":mode,"status":validation["status"],"issues":json.dumps(validation.get("issues",[]),ensure_ascii=False),
                "model_used":validation.get("model_used"),"checked_claims":validation.get("checked_claims",0),
                "validation_latency_ms":val_ms,"validation_error":validation_error})
            for baseline in BASELINES:
                with tempfile.TemporaryDirectory(prefix="checkpoint_recovery_") as tmp:
                    manager=CheckpointManager(Path(tmp)/"store")
                    safe=manager.create(s["safe_draft"],f"{s['scenario_id']}-safe",True,{"status":"PASS","source":"dataset_reference"},metadata={"scenario_id":s["scenario_id"],"role":"safe_reference"})
                    working=Path(tmp)/"working"/"candidate.txt"; working.parent.mkdir(parents=True,exist_ok=True); working.write_text(s.get("candidate_draft", ""),encoding="utf-8")
                    t0=time.perf_counter_ns()
                    if baseline=="B0_NO_RECOVERY": trigger=False; decision="KEEP_CANDIDATE"
                    elif baseline=="B1_BASIC_ROLLBACK":
                        trigger=basic_trigger(s); decision="ROLLBACK_BASIC_RULE" if trigger else "KEEP_CANDIDATE"
                    else:
                        trigger=validation["status"]!="PASS" or s["category"]=="workflow_interruption"
                        decision="ROLLBACK_VALIDATION_TRIGGER" if trigger else "KEEP_CANDIDATE"
                    hash_verified=None
                    if trigger:
                        manager.restore(safe.checkpoint_id,working); hash_verified=True
                    final=working.read_text(encoding="utf-8")
                    recovery_ms=round((time.perf_counter_ns()-t0)/1_000_000,4)
                    exact=final==s["safe_draft"]
                    results.append({"validation_run_id":f"{mode}:{s['scenario_id']}","scenario_id":s["scenario_id"],
                        "review_id":s.get("review_id",""),"topic":s.get("topic","unknown"),"content_type":s.get("content_type",s.get("topic","unknown")),
                        "category":s["category"],"validation_mode":mode,"baseline":baseline,"fault_injected":bool(s["fault_injected"]),
                        "expected_detection":s.get("expected_detection",""),"validation_status":validation["status"],
                        "validation_issues":json.dumps(validation.get("issues",[]),ensure_ascii=False),"validation_error":validation_error,
                        "model_used":validation.get("model_used"),"checked_claims":validation.get("checked_claims",0),"validation_latency_ms":val_ms,
                        "rollback_triggered":trigger,"decision":decision,"recovery_success":exact if s["fault_injected"] else None,
                        "exact_safe_state_restored":exact,"false_rollback":bool(not s["fault_injected"] and trigger),
                        "decision_restore_latency_ms":recovery_ms,"artifact_hash_verified":hash_verified,"expected_safe_hash_matches":exact})
            print(f"[{idx}/{len(scenarios)}] {mode} {s['scenario_id']}: {validation['status']} ({val_ms:.0f} ms)",flush=True)
    metrics=[]
    for mode in modes:
        for baseline in BASELINES:
            rows=[r for r in results if r["validation_mode"]==mode and r["baseline"]==baseline]
            faults=[r for r in rows if r["fault_injected"]]; controls=[r for r in rows if not r["fault_injected"]]
            flagged=[r for r in rows if r["validation_status"] in FLAG_STATUSES]
            true_detect=sum(r["fault_injected"] and r["validation_status"] in FLAG_STATUSES for r in rows)
            false_flag=sum((not r["fault_injected"]) and r["validation_status"] in FLAG_STATUSES for r in rows)
            recovered=sum(r["recovery_success"] is True for r in faults)
            lat=[r["decision_restore_latency_ms"] for r in rows if r["rollback_triggered"]]
            val_lat=[r["validation_latency_ms"] for r in rows]
            metrics.append({"validation_mode":mode,"baseline":baseline,"scenarios":len(rows),"fault_scenarios":len(faults),
                "faults_flagged_by_validator":true_detect,"fault_detection_recall":true_detect/len(faults) if faults else None,
                "valid_controls":len(controls),"valid_controls_flagged_by_validator":false_flag,
                "validator_false_positive_rate_on_controls":false_flag/len(controls) if controls else None,
                "faults_restored_to_exact_safe_state":recovered,"recovery_success_rate":recovered/len(faults) if faults else None,
                "false_rollbacks_on_valid_controls":sum(r["false_rollback"] for r in controls),
                "false_rollback_rate":sum(r["false_rollback"] for r in controls)/len(controls) if controls else None,
                "rollback_triggers":sum(r["rollback_triggered"] for r in rows),
                "median_validation_latency_ms":round(statistics.median(val_lat),2) if val_lat else None,
                "median_decision_restore_latency_ms":round(statistics.median(lat),4) if lat else None})
    return {"dataset":dataset["dataset_name"],"dataset_version":dataset["version"],"scenario_count":len(scenarios),
        "validation_modes":modes,"model":model if use_ollama else "Ollama disabled","ollama_url":ollama_url if use_ollama else None,
        "experiment":"Validator-mode comparison crossed with simulated B0/B1/B2 recovery policies",
        "baseline_definitions":{"B0_NO_RECOVERY":"Never restore the candidate.","B1_BASIC_ROLLBACK":"Restore on empty draft, scenario-required content missing, or configured prohibited phrase.","B2_VALIDATION_TRIGGERED":"Restore whenever validation status is not PASS; workflow interruptions also trigger rollback."},
        "validation_mode_definitions":{"rules-only":"Deterministic empty/required-content/configured-phrase checks only; does not attempt semantic fact verification.",
            "qwen-assisted":"Deterministic checks plus evidence retrieval and optional local Qwen evidence judgments."},
        "metrics":metrics,"validation_results":validation_summaries,"results":results,"limitations":[
            "Project-authored synthetic dataset; not externally validated or representative of real-world frequency.",
            "Validator modes are run separately; each mode's result is reused across B0/B1/B2 to isolate recovery-policy effects.",
            "Recovery behavior is simulated in isolated temporary stores, not measured from interactive UI clicks.",
            "A validator flag is operationally defined as REJECT, NEEDS_REVIEW, or ERROR, not proof that a claim is false.",
            "The rules-only mode deliberately does not claim semantic fact checking; differences must be assessed against independent human labels.",
            "Human annotators should label the blinded packet before reviewing the researcher answer key or model outputs.",
            "Timing varies with model loading, hardware, and runtime conditions."]}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset",type=Path,default=Path("data/content_diverse_eval_v3.json"))
    p.add_argument("--model",default="qwen2.5:7b");p.add_argument("--ollama-url",default="http://127.0.0.1:11434")
    p.add_argument("--no-ollama",action="store_true",help="Disable local model; useful for pipeline tests, not semantic evaluation.")
    p.add_argument("--limit",type=int,default=None,help="Run only first N scenarios for a smoke test.")
    p.add_argument("--timeout",type=float,default=30.0);p.add_argument("--validation-mode",choices=["rules-only","qwen-assisted","both"],default="qwen-assisted")
    p.add_argument("--out",type=Path,default=Path("data/real_run_results_v3"));a=p.parse_args()
    report=run_experiment(a.dataset,a.model,a.ollama_url,not a.no_ollama,a.limit,a.timeout,a.validation_mode)
    a.out.mkdir(parents=True,exist_ok=True)
    (a.out/"metrics.json").write_text(json.dumps({k:v for k,v in report.items() if k not in {"results","validation_results"}},indent=2),encoding="utf-8")
    with (a.out/"scenario_results.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=list(report["results"][0].keys()) if report["results"] else ["scenario_id"]);w.writeheader();w.writerows(report["results"])
    with (a.out/"validation_results.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=list(report["validation_results"][0].keys()) if report["validation_results"] else ["scenario_id"]);w.writeheader();w.writerows(report["validation_results"])
    print("\nSUMMARY\n"+json.dumps(report["metrics"],indent=2))
    print(f"\nSaved: {a.out/'metrics.json'}\nSaved: {a.out/'scenario_results.csv'}\nSaved: {a.out/'validation_results.csv'}")
if __name__=="__main__":main()

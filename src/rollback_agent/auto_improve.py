"""Bounded, fully audited local draft generation and revision loop."""
from __future__ import annotations
from pathlib import Path
from typing import Any
import re
import json

from .agent import ContentAgent
from .content_creator import LocalContentCreator
from .realtime import RealTimeValidator
from .writing_quality import remove_later_duplicate_sentence


def _normalized_draft(text: str) -> str:
    """Normalize whitespace/case so cosmetic-only revisions count as no progress."""
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


UNCERTAINTY_CODES = {
    "INSUFFICIENT_EVIDENCE", "NO_RELEVANT_EVIDENCE", "CLAIM_REQUIRES_REVIEW",
    "LOCAL_REVIEWER_UNAVAILABLE", "CLAIM_CHECK_LIMIT_REACHED", "NO_CHECKABLE_CLAIMS",
    "INSUFFICIENT_DRAFT_CONTENT",
}
DETERMINISTIC_REPAIR_CODES = {"DUPLICATE_SENTENCE", "REPEATED_WORD", "MALFORMED_PUNCTUATION"}


def _uncertainty_findings(validation: dict[str, Any]) -> list[dict[str, Any]]:
    """Return findings that require human judgment rather than another LLM rewrite."""
    issues = validation.get("issues", []) or []
    explicit = [issue for issue in issues if str(issue.get("code", "")).upper() in UNCERTAINTY_CODES]
    if explicit:
        return explicit
    # A generic NEEDS_REVIEW with no recognized deterministic repair path is
    # also held for a person instead of being blindly fed back into the model.
    status = str(validation.get("status", "")).upper()
    codes = {str(issue.get("code", "")).upper() for issue in issues}
    if status == "NEEDS_REVIEW" and not codes.intersection(DETERMINISTIC_REPAIR_CODES):
        return issues or [{"code": "NEEDS_REVIEW", "message": "Validator requested human review."}]
    return []


def _find_target_sentence(draft: str, claim: str) -> str | None:
    """Return the smallest sentence containing the flagged claim, if identifiable."""
    claim = (claim or "").strip().strip('"\'` ')
    if not claim:
        return None
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", draft) if part.strip()]
    claim_norm = _normalized_draft(claim).strip(" .!?\"'`")
    for sentence in sentences:
        sentence_norm = _normalized_draft(sentence).strip(" .!?\"'`")
        if claim_norm and (claim_norm in sentence_norm or sentence_norm in claim_norm):
            return sentence
    # Exact sentence matching after whitespace/case normalization handles punctuation-only differences.
    for sentence in sentences:
        if _normalized_draft(sentence) == _normalized_draft(claim):
            return sentence
    return None

def _parse_repair_response(raw: str) -> dict[str, str] | None:
    """Parse the strict JSON contract without accepting a whole-draft fallback."""
    text = (raw or "").strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            value = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
    if not isinstance(value, dict):
        return None
    action = str(value.get("action", "")).strip().upper()
    replacement = str(value.get("replacement", "")).strip()
    if action not in {"REPLACE", "REMOVE", "NO_SAFE_REPAIR"}:
        return None
    if action == "REPLACE" and not replacement:
        return None
    if action != "REPLACE":
        replacement = ""
    return {"action": action, "replacement": replacement, "explanation": str(value.get("explanation", ""))}


class AutoImprover:
    """Generate once, then revise on validator findings up to max_revisions times.

    Every candidate is checkpoint-recorded (only PASS or human-approved candidates
    are safe), and each generation prompt/output and validation outcome is audited.
    """
    def __init__(self, manager, agent: ContentAgent, creator: LocalContentCreator, validator: RealTimeValidator):
        self.manager = manager
        self.agent = agent
        self.creator = creator
        self.validator = validator

    def run(self, *, topic: str, content_type: str, audience: str, tone: str,
            instructions: str, source_material: str, label: str, max_revisions: int) -> dict[str, Any]:
        max_revisions = max(0, min(int(max_revisions), 10))
        evidence = [line.strip() for line in source_material.splitlines() if line.strip()]
        safe = self.manager.latest_safe()
        safe_draft = Path(safe.artifact_path).read_text(encoding="utf-8") if safe else ""
        brief = {"topic": topic, "content_type": content_type, "audience": audience, "tone": tone,
                 "instructions": instructions, "source_material": source_material,
                 "max_revisions": max_revisions, "model": self.creator.model}
        self.manager.log_event("AUTO_WRITE_STARTED", safe.checkpoint_id if safe else None,
                               {"brief": brief, "safe_checkpoint_draft": safe_draft})
        attempt_results = []
        current_draft = ""
        try:
            prompt = self.creator.build_initial_prompt(topic, content_type, audience, tone, instructions, source_material)
            current_draft = self.creator.complete_prompt(prompt)
            self.manager.log_event("CONTENT_GENERATED", safe.checkpoint_id if safe else None, {
                "stage": "initial_generation", "attempt": 0, "brief": brief, "prompt": prompt,
                "safe_checkpoint_draft": safe_draft, "generated_draft": current_draft,
                "model": self.creator.model,
            })
            for attempt in range(max_revisions + 1):
                # The safe checkpoint remains the reference until a candidate passes.
                result = self.agent.submit_live_draft(
                    current_draft, evidence, f"{label} · auto attempt {attempt + 1}",
                    self.validator, content_type=content_type)
                validation = result.get("validation", {})
                cp = result.get("checkpoint", {})
                attempt_record = {"attempt": attempt + 1, "revision_number": attempt,
                                  "checkpoint_id": cp.get("checkpoint_id"),
                                  "status": validation.get("status"), "action": result.get("action"),
                                  "issues": validation.get("issues", []),
                                  "elapsed_ms": validation.get("elapsed_ms"),
                                  "draft": current_draft}
                attempt_results.append(attempt_record)
                uncertainty_findings = _uncertainty_findings(validation)
                should_hold_for_review = bool(uncertainty_findings)
                self.manager.log_event("AUTO_WRITE_ATTEMPT_RESULT", cp.get("checkpoint_id"), {
                    "attempt": attempt + 1, "revision_number": attempt, "brief": brief,
                    "safe_checkpoint_draft": safe_draft, "candidate_draft": current_draft,
                    "validation": validation, "action": result.get("action"),
                    "will_retry": validation.get("status") != "PASS" and attempt < max_revisions and not should_hold_for_review,
                    "human_review_required": should_hold_for_review,
                })
                result["auto_write"] = {"enabled": True, "max_revisions": max_revisions,
                                        "revisions_used": attempt, "attempts": attempt_results,
                                        "finished": validation.get("status") == "PASS" or attempt >= max_revisions or should_hold_for_review,
                                        "human_review_required": should_hold_for_review}
                if validation.get("status") == "PASS":
                    self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                        "reason": "PASS", "attempts": len(attempt_results), "max_revisions": max_revisions})
                    return result
                if should_hold_for_review:
                    stop_reason = "uncertainty_requires_human_review"
                    result["auto_write"].update({"finished": True, "stop_reason": stop_reason,
                                                 "human_review_required": True,
                                                 "uncertainty_findings": uncertainty_findings})
                    self.manager.log_event("AUTO_WRITE_STOPPED_FOR_HUMAN_REVIEW", cp.get("checkpoint_id"), {
                        "attempt": attempt + 1, "reason": stop_reason,
                        "uncertainty_findings": uncertainty_findings,
                        "candidate_draft": current_draft,
                        "safe_checkpoint_id": (self.manager.latest_safe().checkpoint_id if self.manager.latest_safe() else None),
                    })
                    self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                        "reason": stop_reason, "final_status": validation.get("status"),
                        "attempts": len(attempt_results), "max_revisions": max_revisions})
                    return result
                if attempt >= max_revisions:
                    reason = "retry_limit_reached"
                    self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                        "reason": reason, "final_status": validation.get("status"),
                        "attempts": len(attempt_results), "max_revisions": max_revisions})
                    return result
                issues = validation.get("issues", []) or []
                claimed_issues = [item for item in issues if str(item.get("claim", "")).strip()]
                target_issue = None
                target_sentence = None
                duplicate_issue = next((item for item in issues if item.get("code") == "DUPLICATE_SENTENCE"), None)
                duplicate_removed = False
                if duplicate_issue:
                    revised_draft, duplicate_removed = remove_later_duplicate_sentence(
                        current_draft, str(duplicate_issue.get("claim", "")))
                    if duplicate_removed:
                        target_issue = duplicate_issue
                        target_sentence = str(duplicate_issue.get("claim", ""))
                        repair_mode = "deterministic_duplicate_removal"
                        revision_prompt = (
                            "Deterministic post-validation repair: removed only the later exact duplicate sentence; "
                            "the first occurrence was preserved. The full draft will be validated again.")
                        repair_metadata = {"repair_mode": repair_mode, "target_sentence": target_sentence,
                                           "target_issue": duplicate_issue, "repair": {
                                               "action": "REMOVE_LATER_DUPLICATE",
                                               "explanation": "Preserved first occurrence and removed later duplicate."}}
                    else:
                        stop_reason = "duplicate_sentence_could_not_be_safely_removed"
                        self.manager.log_event("AUTO_WRITE_TARGETED_REPAIR_FAILED", cp.get("checkpoint_id"), {
                            "attempt": attempt + 1, "reason": stop_reason, "target_issue": duplicate_issue,
                            "candidate_draft": current_draft, "repair_mode": "deterministic_duplicate_removal"})
                        result["auto_write"] = {"enabled": True, "max_revisions": max_revisions,
                            "revisions_used": attempt + 1, "attempts": attempt_results, "finished": True,
                            "stop_reason": stop_reason, "repair_mode": "deterministic_duplicate_removal"}
                        self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                            "reason": stop_reason, "final_status": validation.get("status"),
                            "attempts": len(attempt_results), "max_revisions": max_revisions})
                        return result
                if not duplicate_removed:
                    for possible_issue in claimed_issues:
                        possible_sentence = _find_target_sentence(current_draft, str(possible_issue.get("claim", "")))
                        if possible_sentence:
                            target_issue, target_sentence = possible_issue, possible_sentence
                            break
                    repair_mode = "targeted_sentence" if target_issue and hasattr(self.creator, "build_claim_repair_prompt") else ("targeted_sentence_unavailable" if claimed_issues else "legacy_full_draft")
                if duplicate_removed:
                    # Deterministic repair is safer than asking an LLM which copy to delete.
                    pass
                elif repair_mode == "targeted_sentence":
                    revision_prompt = self.creator.build_claim_repair_prompt(
                        topic=topic, content_type=content_type, audience=audience, tone=tone,
                        instructions=instructions, evidence=source_material, safe_checkpoint_draft=safe_draft,
                        current_draft=current_draft, target_sentence=target_sentence, issue=target_issue,
                        attempt_number=attempt + 1, max_revisions=max_revisions)
                    raw_repair = self.creator.complete_prompt(revision_prompt)
                    repair = _parse_repair_response(raw_repair)
                    if repair is None or repair["action"] == "NO_SAFE_REPAIR":
                        stop_reason = "repair_response_invalid_or_no_safe_repair"
                        self.manager.log_event("AUTO_WRITE_TARGETED_REPAIR_FAILED", cp.get("checkpoint_id"), {
                            "attempt": attempt + 1, "reason": stop_reason, "target_sentence": target_sentence,
                            "target_issue": target_issue, "raw_model_response": raw_repair, "repair_mode": repair_mode})
                        result["auto_write"] = {"enabled": True, "max_revisions": max_revisions,
                            "revisions_used": attempt + 1, "attempts": attempt_results, "finished": True,
                            "stop_reason": stop_reason, "repair_mode": repair_mode}
                        self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                            "reason": stop_reason, "final_status": validation.get("status"),
                            "attempts": len(attempt_results), "max_revisions": max_revisions})
                        return result
                    if repair["action"] == "REMOVE":
                        revised_draft = current_draft.replace(target_sentence, "", 1)
                        revised_draft = re.sub(r"[ \t]{2,}", " ", revised_draft)
                        revised_draft = re.sub(r"\n{3,}", "\n\n", revised_draft).strip()
                    else:
                        revised_draft = current_draft.replace(target_sentence, repair["replacement"], 1)
                    if revised_draft == current_draft:
                        stop_reason = "target_sentence_not_replaced"
                        self.manager.log_event("AUTO_WRITE_TARGETED_REPAIR_FAILED", cp.get("checkpoint_id"), {
                            "attempt": attempt + 1, "reason": stop_reason, "target_sentence": target_sentence,
                            "target_issue": target_issue, "repair": repair, "repair_mode": repair_mode})
                        result["auto_write"] = {"enabled": True, "max_revisions": max_revisions,
                            "revisions_used": attempt + 1, "attempts": attempt_results, "finished": True,
                            "stop_reason": stop_reason, "repair_mode": repair_mode}
                        self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                            "reason": stop_reason, "final_status": validation.get("status"),
                            "attempts": len(attempt_results), "max_revisions": max_revisions})
                        return result
                    repair_metadata = {"target_sentence": target_sentence, "target_issue": target_issue,
                                       "repair": repair, "repair_mode": repair_mode}
                elif claimed_issues:
                    # Never fall back to rewriting the whole draft when a claim-level
                    # finding cannot be mapped safely to one sentence.
                    stop_reason = "target_claim_sentence_unavailable"
                    self.manager.log_event("AUTO_WRITE_TARGETED_REPAIR_FAILED", cp.get("checkpoint_id"), {
                        "attempt": attempt + 1, "reason": stop_reason, "claimed_issues": claimed_issues,
                        "candidate_draft": current_draft, "repair_mode": repair_mode})
                    result["auto_write"] = {"enabled": True, "max_revisions": max_revisions,
                        "revisions_used": attempt + 1, "attempts": attempt_results, "finished": True,
                        "stop_reason": stop_reason, "repair_mode": repair_mode}
                    self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                        "reason": stop_reason, "final_status": validation.get("status"),
                        "attempts": len(attempt_results), "max_revisions": max_revisions})
                    return result
                else:
                    # Structural findings may not map to a single factual sentence.
                    # Retain the existing bounded revision path for those cases.
                    revision_prompt = self.creator.build_revision_prompt(
                        topic, content_type, audience, tone, instructions, source_material,
                        safe_draft, current_draft, validation, attempt + 1, max_revisions)
                    revised_draft = self.creator.complete_prompt(revision_prompt)
                    repair_metadata = {"repair_mode": repair_mode, "target_sentence": None}
                self.manager.log_event("CONTENT_REVISED", cp.get("checkpoint_id"), {
                    "stage": "automatic_revision", "attempt": attempt + 1,
                    "brief": brief, "prompt": revision_prompt,
                    "safe_checkpoint_draft": safe_draft, "current_draft": current_draft,
                    "error_flags": validation.get("issues", []), "revised_draft": revised_draft,
                    **repair_metadata, "model": self.creator.model,
                })
                if _normalized_draft(revised_draft) == _normalized_draft(current_draft):
                    # Do not re-validate and re-store identical content repeatedly.
                    stop_reason = "no_progress_same_draft"
                    result["auto_write"] = {
                        "enabled": True, "max_revisions": max_revisions,
                        "revisions_used": attempt + 1, "attempts": attempt_results,
                        "finished": True, "stop_reason": stop_reason,
                    }
                    self.manager.log_event("AUTO_WRITE_STOPPED_NO_PROGRESS", cp.get("checkpoint_id"), {
                        "attempt": attempt + 1, "reason": stop_reason,
                        "current_draft": current_draft, "returned_draft": revised_draft,
                        "sha256_identical_after_normalization": True,
                    })
                    self.manager.log_event("AUTO_WRITE_FINISHED", cp.get("checkpoint_id"), {
                        "reason": stop_reason, "final_status": validation.get("status"),
                        "attempts": len(attempt_results), "max_revisions": max_revisions,
                    })
                    return result
                current_draft = revised_draft
        except Exception as exc:
            self.manager.log_event("AUTO_WRITE_ERROR", None, {
                "brief": brief, "error_type": type(exc).__name__, "error": str(exc),
                "attempts_completed": len(attempt_results), "last_candidate": current_draft,
            })
            raise
        raise RuntimeError("Auto-write loop exited unexpectedly.")

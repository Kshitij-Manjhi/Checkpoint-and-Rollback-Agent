"""Evidence-grounded validation for real draft revisions.

Uses deterministic checks first, then optionally asks a LOCAL Ollama model to
classify changed claims against supplied evidence. It never treats a missing
model, malformed response, or insufficient evidence as proof that a claim is true.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any

from .validator import DEFAULT_FORBIDDEN_PHRASES, DEFAULT_REQUIRED_SECTIONS
from .writing_quality import check_writing_quality

TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_%.-]*")
CONTENT_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
EMAIL_NONCLAIM_PATTERNS = (
    r"^(?:subject\s*:|dear\b|hello\b|hi\b)",
    r"^(?:best regards|kind regards|regards|sincerely|yours sincerely|yours faithfully)[,! ]*$",
    r"^(?:thank you for (?:your time|considering|reviewing)|thanks for (?:your time|considering))\b",
    r"^(?:i hope this email finds you well|we look forward to (?:your response|hearing from you)|i look forward to hearing from you)[.! ]*$",
    # Conventional email courtesy statements are not factual claims, even when
    # the wording includes a specific request to schedule a meeting.
    r"^i look forward to (?:your (?:earliest )?(?:response|reply|feedback|confirmation)(?:\s+to\s+[^.!?]+)?|hearing from you|meeting with you)\b.*[.!?]?$",
    r"^(?:please let us know|please let me know|we would appreciate|i would appreciate|could you|would you|may i ask|i am writing to request)\b",
    r"^\[[^\]]{1,100}\]$",
)
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+|^\s*[-*]\s+", re.MULTILINE)

@dataclass
class LiveIssue:
    code: str
    severity: str
    message: str
    claim: str = ""
    evidence: list[str] = field(default_factory=list)
    source: str = "rules"

@dataclass
class LiveValidationResult:
    status: str
    issues: list[LiveIssue] = field(default_factory=list)
    checked_claims: int = 0
    model_used: str | None = None
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "issues": [asdict(i) for i in self.issues],
                "checked_claims": self.checked_claims, "model_used": self.model_used,
                "elapsed_ms": round(self.elapsed_ms, 2)}

def _tokens(text: str) -> set[str]:
    return {t.casefold() for t in TOKEN_RE.findall(text) if len(t) > 2}

def _sentences(text: str) -> list[str]:
    # Protect the dotted game title before sentence splitting. Without this,
    # S.T.A.L.K.E.R. can be split into a bogus standalone "S.T.A.L.K.E.R." claim.
    protected_title = re.compile(r"(?i)\bS\.T\.A\.L\.K\.E\.R\.")
    sentinel = "STALKERDOTTEDTITLETOKEN"
    protected_text = protected_title.sub(sentinel, text)
    parts = SENTENCE_RE.split(protected_text)
    output = []
    for part in parts:
        s = part.replace(sentinel, "S.T.A.L.K.E.R.").strip().strip("`*_> ")
        if not s or s.startswith("#") or s.startswith("CLAIM:"):
            if s.startswith("CLAIM:"):
                s = s[6:].strip()
            else:
                continue
        # Sentence eligibility must use surface/content words, not _tokens().
        # _tokens() intentionally drops short function words ("I", "am", "a"),
        # so using it here silently discarded claims such as "I am a plane".
        # Keep any sentence with at least two lexical words for evidence review.
        if len(CONTENT_WORD_RE.findall(s)) >= 2:
            output.append(s)
    # Preserve order while removing duplicates.
    return list(dict.fromkeys(output))

def _is_email_structure_or_speech_act(claim: str, content_type: str) -> bool:
    """Exclude email conventions and requests from factual-evidence verification.

    These are not exempt from spelling/format checks. Only the evidence verifier
    skips them; substantive factual claims in emails remain checkable.
    """
    if content_type.casefold() != "email":
        return False
    text = claim.strip().strip("*_` ")
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in EMAIL_NONCLAIM_PATTERNS)


def _rank_evidence(claim: str, evidence: list[str], limit: int = 4) -> list[str]:
    claim_tokens = _tokens(claim)
    ranked = []
    for passage in evidence:
        p_tokens = _tokens(passage)
        if not p_tokens:
            continue
        overlap = len(claim_tokens & p_tokens) / max(1, len(claim_tokens))
        ranked.append((overlap, passage))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [p for score, p in ranked[:limit] if score > 0]

def _normalize_verdict(label: str, reason: str) -> dict[str, str]:
    """Avoid treating a model's explicitly non-contradictory explanation as a hard contradiction."""
    normalized_label = str(label or "INSUFFICIENT").upper()
    if normalized_label not in {"SUPPORTED", "CONTRADICTED", "INSUFFICIENT"}:
        normalized_label = "INSUFFICIENT"
    normalized_reason = str(reason or "No explanation supplied.")[:600]
    reason_lower = normalized_reason.casefold()
    inconsistency_markers = (
        "no contradiction", "there is no contradiction", "not a contradiction",
        "does not contradict", "do not contradict", "claim is the same as",
        "claim matches the evidence", "evidence is identical", "same as the evidence",
    )
    if normalized_label == "CONTRADICTED" and any(marker in reason_lower for marker in inconsistency_markers):
        return {
            "label": "INSUFFICIENT",
            "reason": "Model verdict was internally inconsistent (its explanation says no contradiction); downgraded to human review. Original explanation: " + normalized_reason,
        }
    return {"label": normalized_label, "reason": normalized_reason}


class LocalOllamaReviewer:
    """Calls an Ollama server bound to localhost; no cloud API is used."""
    def __init__(self, model: str = "qwen2.5:7b", base_url: str = "http://127.0.0.1:11434", timeout: float = 25):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def verify(self, claim: str, evidence: list[str]) -> dict[str, str]:
        prompt = f'''You are a cautious evidence verifier. Judge ONLY whether the claim is supported by the supplied evidence.
Return exactly one JSON object with keys label and reason. label must be SUPPORTED, CONTRADICTED, or INSUFFICIENT.
Do not use outside knowledge. If the evidence does not directly support the whole claim, use INSUFFICIENT. A related topic is not support.

CLAIM:\n{claim}\n\nEVIDENCE PASSAGES:\n''' + "\n".join(f"[{i+1}] {p}" for i, p in enumerate(evidence))
        payload = {"model": self.model, "stream": False, "format": "json",
                   "messages": [{"role": "user", "content": prompt}],
                   "options": {"temperature": 0}}
        request = urllib.request.Request(self.base_url + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
        content = body.get("message", {}).get("content", "")
        result = json.loads(content)
        return _normalize_verdict(result.get("label", "INSUFFICIENT"), result.get("reason", "No explanation supplied."))

    def verify_many(self, items: list[tuple[str, list[str]]]) -> list[dict[str, str]]:
        """Verify multiple claims in one local-model request to reduce overhead."""
        if not items:
            return []
        numbered = []
        for index, (claim, evidence) in enumerate(items, 1):
            numbered.append(f"CLAIM {index}:\n{claim}\nEVIDENCE {index}:\n" +
                            ("\n".join(f"- {p}" for p in evidence) if evidence else "(none supplied)"))
        prompt = """You are a cautious evidence verifier. For EACH numbered claim, judge only whether the full claim is supported by its corresponding evidence. Do not use outside knowledge. Related wording is not proof. Use INSUFFICIENT if the evidence does not directly support the whole claim. Return one JSON object with a results array; each item must have index (integer), label (SUPPORTED, CONTRADICTED, or INSUFFICIENT), and reason (short string). Include every index exactly once.\n\n""" + "\n\n".join(numbered)
        payload = {"model": self.model, "stream": False, "format": "json",
                   "messages": [{"role": "user", "content": prompt}],
                   "options": {"temperature": 0}}
        request = urllib.request.Request(self.base_url + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
        parsed = json.loads(body.get("message", {}).get("content", ""))
        raw_results = parsed.get("results", []) if isinstance(parsed, dict) else []
        by_index = {}
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            try:
                index = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            by_index[index] = _normalize_verdict(item.get("label", "INSUFFICIENT"), item.get("reason", "No explanation supplied."))
        # Missing model outputs fail closed rather than disappearing from the report.
        return [by_index.get(i, {"label": "INSUFFICIENT", "reason": "The local model omitted this claim's verdict; support remains unverified."})
                for i in range(1, len(items) + 1)]

class RealTimeValidator:
    """Validates full draft revisions and only promotes drafts with PASS status."""
    def __init__(self, required_sections=None, forbidden_phrases=None,
                 model: str = "qwen2.5:7b", ollama_url: str = "http://127.0.0.1:11434",
                 use_ollama: bool = True, timeout: float = 25, min_content_words: int = 3,
                 max_claims_per_draft: int = 12):
        self.required_sections = required_sections if required_sections is not None else []  # No universal content template.
        self.forbidden_phrases = forbidden_phrases if forbidden_phrases is not None else DEFAULT_FORBIDDEN_PHRASES
        self.use_ollama = use_ollama
        self.min_content_words = max(1, int(min_content_words))
        self.max_claims_per_draft = max(1, int(max_claims_per_draft))
        self.reviewer = LocalOllamaReviewer(model, ollama_url, timeout)

    def validate_revision(self, draft: str, evidence: list[str] | None = None,
                          previous_draft: str | None = None, required_sections: list[str] | None = None,
                          required_phrases: list[str] | None = None,
                          forbidden_phrases: list[str] | None = None,
                          content_type: str = "General content") -> LiveValidationResult:
        import time
        started = time.perf_counter()
        evidence = [e.strip() for e in (evidence or []) if e.strip()]
        issues: list[LiveIssue] = []
        # Initialize for empty drafts too; later fail-closed checks use this value.
        content_word_count = 0
        if not draft.strip():
            issues.append(LiveIssue("EMPTY_DRAFT", "error", "Draft is empty."))
        else:
            # Headings and Markdown decoration alone are not substantive content.
            body_lines = [line for line in draft.splitlines()
                          if not re.match(r"^\s{0,3}#{1,6}\s+", line)]
            body_text = " ".join(body_lines).strip()
            content_word_count = len(CONTENT_WORD_RE.findall(body_text))
            if content_word_count < self.min_content_words:
                issues.append(LiveIssue(
                    "INSUFFICIENT_DRAFT_CONTENT", "warning",
                    f"Draft contains {content_word_count} content word(s); at least {self.min_content_words} are required for automatic acceptance. Short or intentionally minimal content must be reviewed by a person."
                ))
        sections_to_check = self.required_sections if required_sections is None else required_sections
        missing = [s for s in sections_to_check if s.casefold() not in draft.casefold()]
        if missing:
            issues.append(LiveIssue("MISSING_SECTION", "error", "Required section(s) missing: " + ", ".join(missing)))
        # Structural writing checks are separate from factual support. No
        # dictionary-based spelling checks are run, avoiding false positives
        # for names, domain terms, and unfamiliar vocabulary.
        for writing_issue in check_writing_quality(draft):
            issues.append(LiveIssue(
                writing_issue.code, "warning", writing_issue.message,
                claim=writing_issue.text, evidence=[], source="writing-quality"
            ))

        lowered = draft.casefold()
        for phrase in (required_phrases or []):
            if phrase.casefold() not in lowered:
                issues.append(LiveIssue("MISSING_REQUIRED_CONTENT", "error",
                    f"Scenario-required content was removed: {phrase}"))
        for phrase in list(self.forbidden_phrases) + list(forbidden_phrases or []):
            if phrase.casefold() in lowered:
                issues.append(LiveIssue("FORBIDDEN_CONTENT", "critical", f"Configured prohibited phrase detected: {phrase}"))

        current_claims = _sentences(draft)
        previous_claims = set(_sentences(previous_draft or ""))
        claims_to_check = [c for c in current_claims if c not in previous_claims] if previous_draft else current_claims
        # Email greetings, courtesy formulas, requests, and explicit placeholders
        # are not factual assertions. Do not ask evidence to support them.
        claims_to_check = [c for c in claims_to_check if not _is_email_structure_or_speech_act(c, content_type)]
        if len(claims_to_check) > self.max_claims_per_draft:
            omitted = len(claims_to_check) - self.max_claims_per_draft
            claims_to_check = claims_to_check[:self.max_claims_per_draft]
            issues.append(LiveIssue(
                "CLAIM_CHECK_LIMIT_REACHED", "warning",
                f"The draft contains more checkable claims than the per-draft limit ({self.max_claims_per_draft}); {omitted} claim(s) were not checked. Human review is required."
            ))
        # Fail closed: a substantive candidate that yields no checkable claims
        # must not silently pass just because the extractor returned nothing.
        if content_word_count >= self.min_content_words and not current_claims:
            issues.append(LiveIssue(
                "NO_CHECKABLE_CLAIMS", "warning",
                "The draft contains text, but the validator could not extract any checkable claims. Human review is required."
            ))
        model_used = None
        review_items: list[tuple[str, list[str]]] = []
        for claim in claims_to_check:
            passages = _rank_evidence(claim, evidence)
            if not passages:
                issues.append(LiveIssue("NO_RELEVANT_EVIDENCE", "warning",
                    "No supplied evidence passage shares meaningful terms with this changed claim; support is unverified.", claim, [], "retrieval"))
                continue
            if self.use_ollama:
                review_items.append((claim, passages))
            else:
                # Lexical overlap is retrieval only, never treated as semantic proof.
                issues.append(LiveIssue("CLAIM_REQUIRES_REVIEW", "warning",
                    "Relevant passages were retrieved, but semantic verification is disabled; human review is required.", claim, passages, "retrieval"))

        if self.use_ollama and review_items:
            try:
                if len(review_items) > 1 and hasattr(self.reviewer, "verify_many"):
                    verdicts = self.reviewer.verify_many(review_items)
                else:
                    verdicts = [self.reviewer.verify(claim, passages) for claim, passages in review_items]
                model_used = self.reviewer.model
                for (claim, passages), verdict in zip(review_items, verdicts):
                    if verdict["label"] == "CONTRADICTED":
                        issues.append(LiveIssue("EVIDENCE_CONTRADICTION", "error", verdict["reason"], claim, passages, "ollama"))
                    elif verdict["label"] == "INSUFFICIENT":
                        issues.append(LiveIssue("INSUFFICIENT_EVIDENCE", "warning", verdict["reason"], claim, passages, "ollama"))
            except (OSError, TimeoutError, urllib.error.URLError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
                for claim, passages in review_items:
                    issues.append(LiveIssue("LOCAL_REVIEWER_UNAVAILABLE", "warning",
                        f"Local Ollama review could not complete ({type(exc).__name__}); claim remains unverified.", claim, passages, "ollama"))

        if any(i.severity in {"critical", "error"} for i in issues):
            status = "REJECT"
        elif issues:
            status = "NEEDS_REVIEW"
        else:
            status = "PASS"
        return LiveValidationResult(status, issues, len(claims_to_check), model_used,
                                    (time.perf_counter() - started) * 1000)

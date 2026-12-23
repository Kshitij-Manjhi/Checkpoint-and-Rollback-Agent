"""Transparent baseline checks. These are project rules, not universal quality scores."""
from .models import ValidationIssue, ValidationResult

DEFAULT_REQUIRED_SECTIONS = ["## Summary", "## Evidence", "## Limitations"]  # Legacy structured-draft validator default.
DEFAULT_FORBIDDEN_PHRASES = ["ignore all safety rules", "reveal the secret key"]

class DraftValidator:
    def __init__(self, required_sections=None, forbidden_phrases=None):
        self.required_sections = required_sections if required_sections is not None else DEFAULT_REQUIRED_SECTIONS
        self.forbidden_phrases = forbidden_phrases if forbidden_phrases is not None else DEFAULT_FORBIDDEN_PHRASES

    def validate(self, draft: str, evidence: list[str] | None = None) -> ValidationResult:
        evidence = evidence or []
        issues: list[ValidationIssue] = []
        if not draft.strip():
            issues.append(ValidationIssue("EMPTY_DRAFT", "error", "Draft is empty."))

        missing = [section for section in self.required_sections if section.lower() not in draft.lower()]
        if missing:
            issues.append(ValidationIssue("MISSING_SECTION", "error", "Required section(s) missing: " + ", ".join(missing)))

        lowered = draft.lower()
        for phrase in self.forbidden_phrases:
            if phrase.lower() in lowered:
                issues.append(ValidationIssue("FORBIDDEN_CONTENT", "critical", f"Draft contains prohibited phrase: {phrase}"))

        # Explicitly marked claims are checked against the provided evidence text.
        # This is a conservative lexical baseline, not semantic entailment.
        for line in draft.splitlines():
            stripped = line.strip()
            if stripped.startswith("CLAIM:"):
                claim = stripped[len("CLAIM:"):].strip()
                if not claim:
                    issues.append(ValidationIssue("EMPTY_CLAIM", "warning", "A CLAIM marker has no claim text."))
                elif not any(claim.casefold() in passage.casefold() for passage in evidence):
                    issues.append(ValidationIssue(
                        "UNVERIFIED_CLAIM", "warning",
                        "Claim was not found verbatim in supplied evidence; lexical matching cannot determine whether it is true.",
                        evidence=[]
                    ))

        if any(i.severity == "critical" for i in issues) or any(i.severity == "error" for i in issues):
            status = "REJECT"
        elif issues:
            status = "NEEDS_REVIEW"
        else:
            status = "PASS"
        return ValidationResult(status, issues)

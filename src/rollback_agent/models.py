from dataclasses import asdict, dataclass, field
from typing import Any

@dataclass
class ValidationIssue:
    code: str
    severity: str  # critical, error, warning
    message: str
    evidence: list[str] = field(default_factory=list)

@dataclass
class ValidationResult:
    status: str  # PASS, REJECT, NEEDS_REVIEW
    issues: list[ValidationIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "issues": [asdict(i) for i in self.issues]}

@dataclass
class Checkpoint:
    checkpoint_id: str
    created_at: str
    label: str
    accepted: bool
    artifact_hash: str
    artifact_path: str
    parent_checkpoint_id: str | None
    validation: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

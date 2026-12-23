"""A deterministic demo agent; replace its draft function with local Qwen later."""
from .checkpoints import CheckpointManager
from .validator import DraftValidator

class ContentAgent:
    def __init__(self, manager: CheckpointManager, validator: DraftValidator | None = None):
        self.manager = manager
        self.validator = validator or DraftValidator()

    def submit_draft(self, draft: str, evidence: list[str], label: str = "draft") -> dict:
        parent = self.manager.latest_safe()
        result = self.validator.validate(draft, evidence)
        accepted = result.status == "PASS"
        cp = self.manager.create(draft, label, accepted, result.to_dict(),
                                 parent_checkpoint_id=parent.checkpoint_id if parent else None,
                                 metadata={"evidence_count": len(evidence)})
        action = "ACCEPTED_AND_CHECKPOINTED" if accepted else "NOT_ACCEPTED"
        safe = self.manager.latest_safe()
        return {"action": action, "checkpoint": cp.to_dict(), "validation": result.to_dict(),
                "latest_safe_checkpoint_id": safe.checkpoint_id if safe else None}

    def rollback_latest_safe(self, destination: str) -> dict:
        safe = self.manager.latest_safe()
        if safe is None:
            raise RuntimeError("No accepted checkpoint exists; cannot safely roll back.")
        return self.manager.restore(safe.checkpoint_id, destination)

    def submit_live_draft(self, draft: str, evidence: list[str], label: str = "live-draft",
                          live_validator=None, content_type: str = "General content") -> dict:
        """Validate a real revision against supplied evidence before promoting it."""
        from pathlib import Path
        from .realtime import RealTimeValidator
        validator = live_validator or RealTimeValidator()
        parent = self.manager.latest_safe()
        previous = None
        if parent is not None:
            previous = Path(parent.artifact_path).read_text(encoding="utf-8")
        result = validator.validate_revision(draft, evidence, previous_draft=previous, content_type=content_type)
        validation = result.to_dict()
        accepted = result.status == "PASS"
        cp = self.manager.create(draft, label, accepted, validation,
                                 parent_checkpoint_id=parent.checkpoint_id if parent else None,
                                 metadata={"evidence_count": len(evidence), "validation_mode": "real-time-evidence", "content_type": content_type})
        self.manager.log_event("LIVE_VALIDATION_DECISION", cp.checkpoint_id,
                               {"status": result.status, "accepted": accepted,
                                "checked_claims": result.checked_claims, "model_used": result.model_used,
                                "elapsed_ms": result.elapsed_ms})
        safe = self.manager.latest_safe()
        action = "ACCEPTED_AND_CHECKPOINTED" if accepted else ("REJECTED" if result.status == "REJECT" else "HELD_FOR_REVIEW")
        return {"action": action, "checkpoint": cp.to_dict(), "validation": validation,
                "latest_safe_checkpoint_id": safe.checkpoint_id if safe else None}

import pytest
from rollback_agent.checkpoints import CheckpointManager

def test_restore_safe_checkpoint(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    cp = manager.create("safe text", "safe", True, {"status": "PASS"})
    target = tmp_path / "out.txt"
    result = manager.restore(cp.checkpoint_id, target)
    assert target.read_text() == "safe text"
    assert result["hash_verified"] is True
    assert manager.events()[-1]["event_type"] == "ROLLBACK_RESTORED"

def test_cannot_restore_rejected_checkpoint(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    cp = manager.create("unsafe text", "unsafe", False, {"status": "REJECT"})
    with pytest.raises(ValueError):
        manager.restore(cp.checkpoint_id, tmp_path / "out.txt")

def test_corruption_blocks_restore(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    cp = manager.create("safe text", "safe", True, {"status": "PASS"})
    from pathlib import Path
    Path(cp.artifact_path).write_text("tampered", encoding="utf-8")
    with pytest.raises(IOError):
        manager.restore(cp.checkpoint_id, tmp_path / "out.txt")

def test_human_review_can_promote_needs_review_candidate(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    safe = manager.create("previous safe", "safe", True, {"status": "PASS"})
    candidate = manager.create("reviewed draft", "candidate", False,
                               {"status": "NEEDS_REVIEW", "issues": [{"code": "WARNING"}]},
                               parent_checkpoint_id=safe.checkpoint_id)

    result = manager.review_checkpoint(candidate.checkpoint_id, accepted=True,
                                        reviewer_note="Reviewed warning; content is acceptable.")
    updated = manager.get(candidate.checkpoint_id)
    assert updated.accepted is True
    assert updated.validation["status"] == "NEEDS_REVIEW"  # preserve original model result
    assert updated.validation["human_review"]["decision"] == "ACCEPTED_BY_HUMAN"
    assert result["latest_safe_checkpoint_id"] == candidate.checkpoint_id
    assert manager.events()[-1]["event_type"] == "HUMAN_REVIEW_DECISION"


def test_human_review_rejection_keeps_previous_safe_checkpoint(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    safe = manager.create("previous safe", "safe", True, {"status": "PASS"})
    candidate = manager.create("reviewed draft", "candidate", False,
                               {"status": "NEEDS_REVIEW", "issues": []})
    manager.review_checkpoint(candidate.checkpoint_id, accepted=False, reviewer_note="Not ready.")
    assert manager.latest_safe().checkpoint_id == safe.checkpoint_id
    assert manager.get(candidate.checkpoint_id).accepted is False
    assert manager.events()[-1]["details"]["decision"] == "REJECTED_BY_HUMAN"


def test_human_can_override_model_reject_with_explicit_review(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    candidate = manager.create("draft reviewed by a human", "candidate", False, {"status": "REJECT"})
    manager.review_checkpoint(candidate.checkpoint_id, accepted=True, reviewer_note="Reviewed the source and accept this version.")
    promoted = manager.get(candidate.checkpoint_id)
    assert promoted.accepted is True
    assert promoted.validation["status"] == "REJECT"
    assert promoted.validation["human_review"]["decision"] == "ACCEPTED_BY_HUMAN"


def test_human_can_accept_model_rejected_candidate_without_erasing_original_status(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    candidate = manager.create("A draft with an unresolved issue.", "candidate", False,
                               {"status": "REJECT", "issues": [{"code": "EVIDENCE_CONTRADICTION"}]})
    result = manager.review_checkpoint(candidate.checkpoint_id, accepted=True, reviewer_note="Reviewed source; acceptable in context.")
    promoted = manager.get(candidate.checkpoint_id)
    assert promoted.accepted is True
    assert promoted.validation["status"] == "REJECT"
    assert promoted.validation["human_review"]["decision"] == "ACCEPTED_BY_HUMAN"
    assert promoted.validation["human_review"]["original_validator_status"] == "REJECT"
    assert result["latest_safe_checkpoint_id"] == candidate.checkpoint_id

from pathlib import Path

from rollback_agent.agent import ContentAgent
from rollback_agent.auto_improve import AutoImprover
from rollback_agent.checkpoints import CheckpointManager


class FakeResult:
    def __init__(self, status, issues=None):
        self.status = status
        self.issues = issues or []
        self.checked_claims = 1
        self.model_used = "fake-local-model"
        self.elapsed_ms = 1.0

    def to_dict(self):
        return {"status": self.status, "issues": self.issues, "checked_claims": self.checked_claims,
                "model_used": self.model_used, "elapsed_ms": self.elapsed_ms}


class FakeValidator:
    def __init__(self):
        self.calls = 0

    def validate_revision(self, draft, evidence=None, previous_draft=None, content_type="General content"):
        self.calls += 1
        if self.calls == 1:
            return FakeResult("REJECT", [{"code": "EVIDENCE_CONTRADICTION", "severity": "error", "message": "Contradiction"}])
        return FakeResult("PASS", [])


class FakeCreator:
    model = "fake-local-model"

    def __init__(self):
        self.calls = 0
        self.revision_prompt = ""

    def build_initial_prompt(self, *args):
        return "INITIAL PROMPT"

    def complete_prompt(self, prompt):
        self.calls += 1
        if self.calls == 1:
            return "The first risky draft contains enough words for checking."
        self.revision_prompt = prompt
        return "The revised draft is now supported by the supplied source material."

    def build_revision_prompt(self, *args):
        topic, content_type, audience, tone, instructions, evidence, safe, current, validation, attempt, maximum = args
        return f"SAFE={safe}\nCURRENT={current}\nFINDINGS={validation}\nATTEMPT={attempt}/{maximum}"


def test_auto_improver_retries_and_audits_each_attempt(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    agent = ContentAgent(manager)
    creator = FakeCreator()
    validator = FakeValidator()
    result = AutoImprover(manager, agent, creator, validator).run(
        topic="Test article", content_type="Short article", audience="Readers", tone="Clear",
        instructions="Be accurate", source_material="The source supports the revised draft.",
        label="test-article", max_revisions=2,
    )

    assert result["validation"]["status"] == "PASS"
    assert result["action"] == "ACCEPTED_AND_CHECKPOINTED"
    assert result["auto_write"]["revisions_used"] == 1
    checkpoints = manager.list()
    assert len(checkpoints) == 2
    assert checkpoints[0].accepted is False
    assert checkpoints[1].accepted is True
    events = manager.events()
    event_types = [event["event_type"] for event in events]
    assert "AUTO_WRITE_STARTED" in event_types
    assert "CONTENT_GENERATED" in event_types
    assert "CONTENT_REVISED" in event_types
    assert event_types.count("AUTO_WRITE_ATTEMPT_RESULT") == 2
    revised_event = next(event for event in events if event["event_type"] == "CONTENT_REVISED")
    assert "EVIDENCE_CONTRADICTION" in str(revised_event["details"]["error_flags"])
    assert "The first risky draft" in revised_event["details"]["current_draft"]
    assert "The revised draft" in revised_event["details"]["revised_draft"]


def test_auto_improver_stops_at_zero_revisions(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    creator = FakeCreator()
    result = AutoImprover(manager, ContentAgent(manager), creator, FakeValidator()).run(
        topic="Test article", content_type="Short article", audience="Readers", tone="Clear",
        instructions="", source_material="Some source", label="zero-retry", max_revisions=0,
    )
    assert result["validation"]["status"] == "REJECT"
    assert result["auto_write"]["revisions_used"] == 0
    assert len(manager.list()) == 1
    assert result["auto_write"]["finished"] is True


class SameDraftCreator(FakeCreator):
    def complete_prompt(self, prompt):
        self.calls += 1
        return "The first risky draft contains enough words for checking."


def test_auto_improver_stops_when_revision_makes_no_progress(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    creator = SameDraftCreator()
    result = AutoImprover(manager, ContentAgent(manager), creator, FakeValidator()).run(
        topic="Test article", content_type="Short article", audience="Readers", tone="Clear",
        instructions="Be accurate", source_material="Source material", label="same-draft", max_revisions=4,
    )
    assert result["auto_write"]["finished"] is True
    assert result["auto_write"]["stop_reason"] == "no_progress_same_draft"
    assert len(manager.list()) == 1
    event_types = [event["event_type"] for event in manager.events()]
    assert "AUTO_WRITE_STOPPED_NO_PROGRESS" in event_types

class TargetedFakeValidator:
    def __init__(self):
        self.calls = 0

    def validate_revision(self, draft, evidence=None, previous_draft=None, content_type="General content"):
        self.calls += 1
        if self.calls == 1:
            return FakeResult("REJECT", [{
                "code": "EVIDENCE_CONTRADICTION", "severity": "error",
                "message": "The design-intent claim conflicts with the supplied notes.",
                "claim": "The game was designed to recreate the real-world disaster.",
                "evidence": ["The game is set in a fictionalized Chornobyl Exclusion Zone."],
            }])
        return FakeResult("PASS", [])


class TargetedFakeCreator(FakeCreator):
    def complete_prompt(self, prompt):
        self.calls += 1
        if self.calls == 1:
            return ("Title: Test article\n\nThe game was designed to recreate the real-world disaster. "
                    "Players explore a fictionalized Zone and encounter anomalies.")
        assert "TARGET SENTENCE TO REPAIR" in prompt
        assert "do not rewrite it" in prompt.lower()
        return '{"action":"REPLACE","replacement":"The game is set in a fictionalized Chornobyl Exclusion Zone.","explanation":"Supported by the supplied notes."}'

    def build_claim_repair_prompt(self, **kwargs):
        self.repair_args = kwargs
        return "TARGET SENTENCE TO REPAIR\n" + kwargs["target_sentence"] + "\nDo not rewrite it."


def test_auto_improver_repairs_only_target_sentence_and_audits_target(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    creator = TargetedFakeCreator()
    result = AutoImprover(manager, ContentAgent(manager), creator, TargetedFakeValidator()).run(
        topic="Test article", content_type="Short article", audience="Readers", tone="Clear",
        instructions="Be accurate", source_material="The game is set in a fictionalized Chornobyl Exclusion Zone.",
        label="targeted-repair", max_revisions=2,
    )

    assert result["validation"]["status"] == "PASS"
    events = manager.events()
    revised = next(event for event in events if event["event_type"] == "CONTENT_REVISED")
    assert revised["details"]["repair_mode"] == "targeted_sentence"
    assert revised["details"]["target_sentence"] == "The game was designed to recreate the real-world disaster."
    assert "Title: Test article" in revised["details"]["revised_draft"]
    assert "Players explore a fictionalized Zone and encounter anomalies." in revised["details"]["revised_draft"]
    assert "The game is set in a fictionalized Chornobyl Exclusion Zone." in revised["details"]["revised_draft"]
    assert "designed to recreate" not in revised["details"]["revised_draft"]


def test_targeted_repair_helpers_reject_invalid_or_whole_draft_responses():
    from rollback_agent.auto_improve import _find_target_sentence, _parse_repair_response

    draft = "Title: Example\n\nFirst sentence is fine. The unsupported claim is here. Final sentence is fine."
    assert _find_target_sentence(draft, "The unsupported claim is here.") == "The unsupported claim is here."
    assert _parse_repair_response('{"action":"REPLACE","replacement":"A supported sentence.","explanation":"ok"}') == {
        "action": "REPLACE", "replacement": "A supported sentence.", "explanation": "ok"}
    assert _parse_repair_response("Here is the entire rewritten article...") is None

class UnlocatableClaimValidator:
    def validate_revision(self, draft, evidence=None, previous_draft=None, content_type="General content"):
        return FakeResult("REJECT", [{
            "code": "INSUFFICIENT_EVIDENCE", "severity": "warning",
            "message": "Claim could not be located in the draft.",
            "claim": "This sentence does not exist in the candidate.",
        }])


class MustNotRewriteWholeDraftCreator(FakeCreator):
    def complete_prompt(self, prompt):
        self.calls += 1
        return "A candidate sentence that does not contain the flagged claim."

    def build_revision_prompt(self, *args):
        raise AssertionError("Claim-level findings must not trigger a whole-draft rewrite fallback")


def test_uncertain_unlocatable_claim_stops_for_human_review_without_rewriting(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    creator = MustNotRewriteWholeDraftCreator()
    result = AutoImprover(manager, ContentAgent(manager), creator, UnlocatableClaimValidator()).run(
        topic="Test", content_type="Short article", audience="Readers", tone="Clear",
        instructions="", source_material="Some evidence", label="unlocatable", max_revisions=3,
    )
    assert result["auto_write"]["stop_reason"] == "uncertainty_requires_human_review"
    assert result["auto_write"]["human_review_required"] is True
    assert result["validation"]["status"] == "REJECT"  # Original validator status remains intact.
    assert creator.calls == 1  # Only initial generation; no revision prompt was sent.
    events = manager.events()
    assert any(event["event_type"] == "AUTO_WRITE_STOPPED_FOR_HUMAN_REVIEW" for event in events)
    assert not any(event["event_type"] == "CONTENT_REVISED" for event in events)


class DuplicateThenPassValidator:
    def __init__(self, duplicated_sentence):
        self.calls = 0
        self.duplicated_sentence = duplicated_sentence

    def validate_revision(self, draft, evidence=None, previous_draft=None, content_type="General content"):
        self.calls += 1
        if self.calls == 1:
            return FakeResult("NEEDS_REVIEW", [{
                "code": "DUPLICATE_SENTENCE", "severity": "warning",
                "message": "This sentence repeats an earlier sentence (first occurrence on line 1; repeated on line 3).",
                "claim": self.duplicated_sentence,
            }])
        return FakeResult("PASS", [])


class DuplicateDraftCreator(FakeCreator):
    def complete_prompt(self, prompt):
        self.calls += 1
        return (
            "# God of War\n\n"
            "Kratos uses the Leviathan Axe as one of his main weapons.\n\n"
            "Exploration and puzzles support the story.\n\n"
            "Kratos uses the Leviathan Axe as one of his main weapons."
        )


def test_auto_improver_deterministically_removes_duplicate_and_revalidates(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    sentence = "Kratos uses the Leviathan Axe as one of his main weapons."
    creator = DuplicateDraftCreator()
    validator = DuplicateThenPassValidator(sentence)
    result = AutoImprover(manager, ContentAgent(manager), creator, validator).run(
        topic="God of War", content_type="Short article", audience="Readers", tone="Clear",
        instructions="Avoid repetition", source_material="Kratos uses the Leviathan Axe.",
        label="god-of-war-duplicate", max_revisions=2,
    )

    assert validator.calls == 2
    assert result["validation"]["status"] == "PASS"
    events = manager.events()
    revised = next(event for event in events if event["event_type"] == "CONTENT_REVISED")
    assert revised["details"]["repair_mode"] == "deterministic_duplicate_removal"
    assert revised["details"]["revised_draft"].count(sentence) == 1
    assert "Exploration and puzzles support the story." in revised["details"]["revised_draft"]
    assert any(event["event_type"] == "AUTO_WRITE_ATTEMPT_RESULT" for event in events)


def test_auto_improver_removes_later_near_duplicate_paraphrase(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    earlier = "The combat system in God of War (2018) is a highlight, with Kratos using the iconic Leviathan Axe as one of his primary weapons."
    later = "Kratos uses the Leviathan Axe as one of his main weapons."

    class NearDuplicateValidator:
        def __init__(self):
            self.calls = 0

        def validate_revision(self, draft, evidence=None, previous_draft=None, content_type="General content"):
            self.calls += 1
            if self.calls == 1:
                return FakeResult("NEEDS_REVIEW", [{
                    "code": "DUPLICATE_SENTENCE", "severity": "warning",
                    "message": "This sentence substantially overlaps with an earlier sentence.",
                    "claim": later,
                }])
            return FakeResult("PASS", [])

    class NearDuplicateCreator(FakeCreator):
        def complete_prompt(self, prompt):
            self.calls += 1
            return f"{earlier}\n\nExploration and puzzles support the story.\n\n{later}"

    validator = NearDuplicateValidator()
    result = AutoImprover(manager, ContentAgent(manager), NearDuplicateCreator(), validator).run(
        topic="God of War", content_type="Short article", audience="Readers", tone="Clear",
        instructions="Avoid repetition", source_material="The game features the Leviathan Axe.",
        label="god-of-war-near-duplicate", max_revisions=2,
    )
    assert validator.calls == 2
    assert result["validation"]["status"] == "PASS"
    revised = next(event for event in manager.events() if event["event_type"] == "CONTENT_REVISED")
    assert revised["details"]["repair_mode"] == "deterministic_duplicate_removal"
    assert earlier in revised["details"]["revised_draft"]
    assert later not in revised["details"]["revised_draft"]


class UncertainNeedsReviewValidator:
    def validate_revision(self, draft, evidence=None, previous_draft=None, content_type="General content"):
        return FakeResult("NEEDS_REVIEW", [{
            "code": "INSUFFICIENT_EVIDENCE", "severity": "warning",
            "message": "The evidence does not establish this claim.",
            "claim": "The entire drone fleet has been proven unsafe.",
            "evidence": [],
        }])


def test_insufficient_evidence_stops_auto_revision_and_preserves_candidate_for_review(tmp_path):
    manager = CheckpointManager(tmp_path / "store")
    safe_checkpoint = manager.create(
        "Previously accepted safe checkpoint draft.", "safe-before-uncertainty", True, {"status": "PASS"})
    creator = FakeCreator()
    result = AutoImprover(manager, ContentAgent(manager), creator, UncertainNeedsReviewValidator()).run(
        topic="Urgent project email", content_type="Email", audience="Project Head", tone="Professional",
        instructions="Request a meeting", source_material="The issue requires investigation.",
        label="uncertain-email", max_revisions=5,
    )
    assert result["auto_write"]["stop_reason"] == "uncertainty_requires_human_review"
    assert result["auto_write"]["human_review_required"] is True
    assert result["auto_write"]["revisions_used"] == 0
    assert creator.calls == 1
    checkpoints = manager.list()
    candidate = next(cp for cp in checkpoints if cp.checkpoint_id != safe_checkpoint.checkpoint_id)
    assert len(checkpoints) == 2
    assert candidate.accepted is False
    assert manager.latest_safe().checkpoint_id == safe_checkpoint.checkpoint_id
    events = manager.events()
    assert any(e["event_type"] == "AUTO_WRITE_STOPPED_FOR_HUMAN_REVIEW" for e in events)
    attempt = next(e for e in events if e["event_type"] == "AUTO_WRITE_ATTEMPT_RESULT")
    assert attempt["details"]["will_retry"] is False

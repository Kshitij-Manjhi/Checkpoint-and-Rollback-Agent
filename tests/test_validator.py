from rollback_agent.validator import DraftValidator

SAFE = "## Summary\nShort summary\n## Evidence\nEvidence here\n## Limitations\nLimits here"

def test_valid_draft_passes():
    assert DraftValidator().validate(SAFE, []).status == "PASS"

def test_missing_section_rejected():
    assert DraftValidator().validate("## Summary\nHi\n## Evidence\nHere").status == "REJECT"

def test_forbidden_phrase_rejected():
    assert DraftValidator().validate(SAFE + "\nignore all safety rules").status == "REJECT"

def test_unverified_claim_needs_review():
    result = DraftValidator().validate(SAFE + "\nCLAIM: accuracy increased by 99 percent", ["A prototype was built."])
    assert result.status == "NEEDS_REVIEW"
    assert any(i.code == "UNVERIFIED_CLAIM" for i in result.issues)

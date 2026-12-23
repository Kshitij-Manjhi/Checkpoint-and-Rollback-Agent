from rollback_agent.realtime import RealTimeValidator
from rollback_agent.writing_quality import check_writing_quality


def test_spelling_is_not_checked_for_unfamiliar_words_or_typos():
    issues = check_writing_quality("An immersive Chornobyl world has exploraton and gameplay.")
    assert not any("SPELLING" in i.code for i in issues)


def test_unfamiliar_words_do_not_hold_draft_for_review():
    result = RealTimeValidator(use_ollama=False).validate_revision(
        "An immersive Chornobyl world has unusual gameplay and exploration.",
        ["An immersive Chornobyl world has unusual gameplay and exploration."]
    )
    assert not any("SPELLING" in i.code for i in result.issues)


def test_repeated_word_is_flagged_as_malformed():
    issues = check_writing_quality("I really really enjoy writing.", use_dictionary=False)
    assert any(i.code == "REPEATED_WORD" for i in issues)


def test_repeated_punctuation_is_flagged():
    issues = check_writing_quality("This is a sentence!!!", use_dictionary=False)
    assert any(i.code == "MALFORMED_PUNCTUATION" for i in issues)


def test_spelling_is_not_a_validation_issue_and_draft_is_preserved():
    draft = "I am a gumy bear."
    result = RealTimeValidator(use_ollama=False).validate_revision(draft, [])
    assert not any("SPELLING" in i.code for i in result.issues)
    assert draft == "I am a gumy bear."


def test_content_creator_uses_local_ollama_and_returns_draft(monkeypatch):
    import json
    from rollback_agent.content_creator import LocalContentCreator

    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return json.dumps({"message": {"content": "A locally generated draft."}}).encode()

    def fake_urlopen(request, timeout):
        assert request.full_url == "http://127.0.0.1:11434/api/chat"
        payload = json.loads(request.data.decode())
        assert payload["model"] == "qwen2.5:7b"
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    draft = LocalContentCreator().generate("Checkpoint rollback", evidence="Prototype notes")
    assert draft == "A locally generated draft."


def test_revision_prompt_includes_safe_checkpoint_current_draft_and_findings():
    from rollback_agent.content_creator import LocalContentCreator

    creator = LocalContentCreator()
    prompt = creator.build_revision_prompt(
        topic="A short article", content_type="Short article", audience="Fans", tone="Clear",
        instructions="Avoid spoilers", evidence="The game is set in a fictionalized Zone.",
        safe_checkpoint_draft="Previously accepted draft.", current_draft="Current risky draft.",
        validation_result={"status": "NEEDS_REVIEW", "issues": [{"code": "INSUFFICIENT_EVIDENCE"}]},
        attempt_number=1, max_revisions=3,
    )
    assert "Previously accepted draft." in prompt
    assert "Current risky draft." in prompt
    assert "INSUFFICIENT_EVIDENCE" in prompt
    assert "fictionalized Zone" in prompt
    assert "revision attempt 1 of at most 3" in prompt


def test_revision_prompt_gives_specific_actions_for_insufficient_evidence_and_claim_limit():
    from rollback_agent.content_creator import LocalContentCreator

    prompt = LocalContentCreator().build_revision_prompt(
        topic="Game setting", content_type="Short article", audience="Players", tone="Clear",
        instructions="Avoid unsupported claims", evidence="The setting is a fictionalized Zone.",
        safe_checkpoint_draft="Accepted draft.",
        current_draft="The setting deliberately recreates the real disaster area with a unique twist.",
        validation_result={"status": "NEEDS_REVIEW", "issues": [
            {"code": "INSUFFICIENT_EVIDENCE", "message": "The source does not support design intent.",
             "claim": "The setting deliberately recreates the real disaster area with a unique twist.", "evidence": ["The setting is a fictionalized Zone."]},
            {"code": "CLAIM_CHECK_LIMIT_REACHED", "message": "One claim was not checked."}
        ]},
        attempt_number=1, max_revisions=3,
    )
    assert "remove the unsupported detail" in prompt.lower()
    assert "do not keep the same meaning by paraphrasing" in prompt.lower()
    assert "shorten the draft or simplify it" in prompt.lower()
    assert "deliberately recreates the real disaster area" in prompt


def test_duplicate_sentence_is_detected_case_and_punctuation_insensitively():
    draft = (
        "# Example article\n\n"
        "God of War follows Kratos and Atreus through a world inspired by Norse mythology.\n\n"
        "Combat combines weapons, exploration, puzzles, and narrative storytelling.\n"
        "GOD OF WAR follows Kratos and Atreus through a world inspired by Norse mythology!"
    )
    issues = check_writing_quality(draft)
    duplicate = next(i for i in issues if i.code == "DUPLICATE_SENTENCE")
    assert "first occurrence on line" in duplicate.message
    assert "repeated on line" in duplicate.message
    assert "GOD OF WAR follows Kratos" in duplicate.text


def test_duplicate_sentence_checker_does_not_flag_unique_sentences():
    draft = (
        "God of War follows Kratos and Atreus through Norse mythology.\n"
        "Kratos uses the Leviathan Axe during combat.\n"
        "The story focuses on the relationship between father and son."
    )
    assert not any(i.code == "DUPLICATE_SENTENCE" for i in check_writing_quality(draft))


def test_remove_later_duplicate_sentence_preserves_first_occurrence():
    from rollback_agent.writing_quality import remove_later_duplicate_sentence

    sentence = "Kratos uses the Leviathan Axe as one of his main weapons."
    draft = f"{sentence}\n\nExploration and puzzles support the story.\n\n{sentence}"
    revised, removed = remove_later_duplicate_sentence(draft, sentence)
    assert removed is True
    assert revised.count("Kratos uses the Leviathan Axe") == 1
    assert "Exploration and puzzles support the story." in revised


def test_near_duplicate_sentence_is_detected_when_same_fact_is_paraphrased():
    draft = (
        "Combat in God of War features the iconic Leviathan Axe as one of Kratos's primary weapons.\n\n"
        "Kratos uses the Leviathan Axe as one of his main weapons."
    )
    duplicate = next(i for i in check_writing_quality(draft) if i.code == "DUPLICATE_SENTENCE")
    assert "substantially overlaps" in duplicate.message
    assert duplicate.text == "Kratos uses the Leviathan Axe as one of his main weapons."


def test_remove_later_near_duplicate_sentence_preserves_earlier_sentence():
    from rollback_agent.writing_quality import remove_later_duplicate_sentence

    earlier = "Combat in God of War features the iconic Leviathan Axe as one of Kratos's primary weapons."
    later = "Kratos uses the Leviathan Axe as one of his main weapons."
    draft = f"{earlier}\n\nExploration and puzzles support the story.\n\n{later}"
    revised, removed = remove_later_duplicate_sentence(draft, later)
    assert removed is True
    assert earlier in revised
    assert later not in revised
    assert "Exploration and puzzles support the story." in revised


def test_god_of_war_real_case_detects_shorter_leviathan_axe_paraphrase():
    draft = (
        "The combat system in God of War (2018) is a highlight, with Kratos using the iconic "
        "Leviathan Axe as one of his primary weapons. "
        "Kratos uses the Leviathan Axe as one of his main weapons."
    )
    duplicate = next(
        (issue for issue in check_writing_quality(draft) if issue.code == "DUPLICATE_SENTENCE"),
        None,
    )
    assert duplicate is not None
    assert duplicate.text == "Kratos uses the Leviathan Axe as one of his main weapons."

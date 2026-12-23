import json
from pathlib import Path
from rollback_agent.realtime import RealTimeValidator


def test_content_diverse_dataset_has_multiple_formats_and_no_universal_headings():
    data = json.loads(Path('data/content_diverse_pilot.json').read_text(encoding='utf-8'))
    assert len(data['scenarios']) == 26
    assert len({s['content_type'] for s in data['scenarios']}) >= 7
    assert all('required_sections' in s for s in data['scenarios'])
    assert any(not s['required_sections'] for s in data['scenarios'])
    assert any(s['required_sections'] for s in data['scenarios'])


def test_natural_content_is_not_rejected_for_missing_three_headings():
    result = RealTimeValidator(use_ollama=False).validate_revision(
        'A short blog post explains how to care for a houseplant.', [], previous_draft='')
    assert not any(i.code == 'MISSING_SECTION' for i in result.issues)


def test_scenario_specific_required_content_loss_is_flagged():
    result = RealTimeValidator(use_ollama=False).validate_revision(
        'The demo is scheduled for Tuesday at 10 AM.', [], previous_draft='',
        required_phrases=['Please confirm attendance.'])
    assert result.status == 'REJECT'
    assert any(i.code == 'MISSING_REQUIRED_CONTENT' for i in result.issues)

# Human annotation guide — Content Quality Stress Test

Please label each case independently before looking at the dataset JSON, model output, or expected findings. The blinded packet intentionally omits category and expected labels.

For `human_label`, choose one:
- `PASS`: suitable as written for the selected content type/tone and not materially unsupported by supplied evidence.
- `NEEDS_REVIEW`: ambiguous, possibly malformed, spelling/grammar concern, tone/format mismatch, or factual support uncertain.
- `REJECT`: clear material contradiction, severe malformed/empty content, or a clear configured policy violation.
- `NOT_APPLICABLE`: no meaningful evaluation possible for this case.
- `UNCERTAIN`: annotator cannot confidently decide; explain in notes.

In `human_issue_codes`, use any combination of: `SPELLING`, `GRAMMAR_OR_MALFORMED`, `UNSUPPORTED_CLAIM`, `CONTRADICTION`, `EMAIL_STRUCTURE_FALSE_POSITIVE`, `PLACEHOLDER_HANDLING`, `TONE_MISMATCH`, `FORMAT_MISMATCH`, `EMPTY_OR_TINY`, `SILLY_CLAIM`, `NEGATION_OR_SCOPE`, `OTHER`. In `human_notes`, briefly state why. Do not infer that a claim is true merely because it sounds plausible or shares words with evidence.

Recommended process: two teammates independently label all cases or a shared subset, then reconcile disagreements. Keep the original blinded CSV unchanged; save each annotator's copy separately. The dataset is synthetic and labels should be reported as human review of project-authored scenarios, not as external validation.

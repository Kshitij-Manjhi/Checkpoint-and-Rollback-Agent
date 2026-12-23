# Checkpoint and Rollback for a Local Content-Creation Agent

**Project prototype v0.15 · Claim-level repair, uncertainty escalation, and redundancy gate** — a local-first Python prototype for artifact versioning, transparent validation, targeted repair, and safe restoration.

## What works now

- Stores artifact bodies locally, keyed by SHA-256 content hash.
- Records checkpoint metadata and append-style events in SQLite or optional MySQL (configurable).
- Marks a draft accepted only when baseline validation returns `PASS`.
- Refuses to restore rejected checkpoints and verifies artifact hash before restoring.
- Checks scenario-specific required sections/content and configured prohibited phrases deterministically; ordinary content has no universal heading template.
- Detects exact repeated sentences and conservative lexical near-duplicates, including paraphrases that repeat the same concrete detail.
- Auto-revision removes only the later sentence for a detected duplicate/near-duplicate, preserves the earlier sentence, records the repair in the audit trail, and revalidates the full draft.
- Flags explicitly marked `CLAIM:` lines not found verbatim in supplied evidence as `NEEDS_REVIEW`.
- Includes a small test suite and a fault-injection demo.

## Important limitations

The lexical claim check is **not** semantic fact verification: paraphrases may be missed, and a matching string is not proof that a claim is supported. Near-duplicate sentence detection is a lightweight lexical heuristic; it can miss semantic repetition or flag legitimate repeated phrasing, so the issue is visible in validation and can be reviewed by a human. The rules are initial project engineering choices, not universal standards or thresholds from a paper. The metadata layer supports SQLite by default and an optional MySQL backend. MySQL stores metadata and audit events; content artifacts remain local files. MySQL mode requires a reachable MySQL server and configured credentials. The event log is useful for traceability but is not tamper-proof.

## Requirements

- Python 3.10+
- `pytest` for tests
- Optional Streamlit dashboard with left-side navigation and coffee-brown styling

## Run the dashboard (Windows)

Install the dashboard dependencies in your virtual environment:

```powershell
python -m pip install -e ".[dashboard,test]"
python -m streamlit run app.py
```

The app opens at `http://localhost:8501`. The left sidebar contains the main workspace navigation. Storage path and path-display preferences are tucked under **Advanced settings**. The default store is `.rollback_agent` inside the project directory; avoid changing it unless you intentionally want to use another store. The dashboard highlights the latest recorded version and latest accepted checkpoint at the top. The included `.streamlit/config.toml` sets a coffee-brown light theme; the dashboard CSS also defines a darker coffee palette for dark-preference environments.


## Basic workspace UI

The sidebar now lets you create and switch between named workspaces (for example, `Article for STALKER 2`). Each named workspace has its own checkpoint/audit metadata namespace and artifact directory, so its draft history, safe checkpoints, and audit events are separated from other workspaces. In MySQL mode, each workspace uses distinct prefixed tables in the configured database. Switching workspaces clears transient editor/review state so an unsaved draft from one workspace is not carried into another. The `Default workspace` keeps using the configured base store for backward compatibility.

The evaluation dashboard still shows the repository's experiment datasets and saved experiment reports; those are project-level research results, not workspace-specific metrics. The top of the app shows simple per-workspace counts for recorded versions, accepted checkpoints, and candidates awaiting human review.

## Bounded automatic writing and revision

The **Create content** tab has an optional automatic-revision mode. When enabled, the local Qwen model generates an initial draft and the live validator checks it. Clear, repairable failures can trigger targeted sentence repair or a deterministic duplicate removal. The full draft is validated again after repair. **Uncertainty stops the loop immediately and requests human review**: this includes `INSUFFICIENT_EVIDENCE`, `NO_RELEVANT_EVIDENCE`, `CLAIM_REQUIRES_REVIEW`, unavailable semantic review, claim-check limits, and unrecognized `NEEDS_REVIEW` states. The agent does not ask Qwen to guess its way through an uncertain evidence judgment. The configured maximum number of revisions (0–5, in addition to initial generation) remains a hard limit for clear failures. If a target cannot be located safely, the loop stops for review instead of rewriting the entire draft.

Every candidate is saved as a version. Only a `PASS` candidate is automatically checkpointed as safe; `NEEDS_REVIEW` candidates remain available for human review, and `REJECT` candidates remain in history but are not restorable as safe. If the retry limit is reached, the final result is shown for review rather than silently accepted. The model can still be wrong: `PASS` means the configured validator found no issues, not a guarantee of factual correctness.

The audit log records the initial brief, safe checkpoint context, exact prompts sent to the local model, generated/revised drafts, validator findings, attempt numbers, decisions, whether another revision was scheduled, and explicit `AUTO_WRITE_STOPPED_FOR_HUMAN_REVIEW` events when uncertainty is encountered. This can make the audit database larger because it stores full draft and prompt text. Audit logs are traceability records, not tamper-proof records.

In **Checkpoints & rollback**, status labels distinguish `ACCEPTED` / `ACCEPTED BY HUMAN` (green), `NEEDS REVIEW` (yellow), and `REJECTED` / `REJECTED BY HUMAN` (red). A reviewer can select an older unresolved `NEEDS_REVIEW` candidate and accept or reject it. Human decisions are recorded separately from the original validator status. Rejected-by-human drafts remain in history and cannot be restored as safe.

## Optional MySQL backend

SQLite remains the default. To use MySQL, install the optional driver and create an empty database/user with permission to create and modify tables:

```powershell
python -m pip install -e ".[dashboard,test,mysql]"
$env:ROLLBACK_AGENT_DB = "mysql"
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "rollback_agent"
$env:MYSQL_PASSWORD = "your-local-password"
$env:MYSQL_DATABASE = "rollback_agent"
python -m streamlit run app.py
```

Set those environment variables in the same PowerShell session that launches Streamlit. Required variables are `MYSQL_HOST`, `MYSQL_USER`, `MYSQL_PASSWORD`, and `MYSQL_DATABASE`; `MYSQL_PORT` defaults to `3306`. `ROLLBACK_AGENT_DB` accepts `sqlite` or `mysql`. In MySQL mode, the application creates workspace-specific checkpoint and event tables automatically. Draft artifact files remain in the local `.rollback_agent` directory, so back up that directory as well as the MySQL database. Do not commit real database passwords to Git. MySQL integration tests require a running server; the regular test suite uses SQLite and does not need MySQL installed.

## Run it

From this directory:

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -e '.[test]'
pytest -q
rollback-agent --store ./.rollback_agent demo
rollback-agent --store ./.rollback_agent list
rollback-agent --store ./.rollback_agent events
```

If you do not want to install the package, run with `PYTHONPATH=src python -m rollback_agent.cli demo`.

## Decision policy in this MVP

- `PASS`: no configured baseline checks fired; the draft may be checkpointed as accepted.
- `REJECT`: empty draft, scenario-required section/content missing, or configured critical prohibited phrase detected; not accepted.
- `NEEDS_REVIEW`: an uncertain or unresolved finding exists; not accepted automatically. Auto-revision stops and hands the candidate to a human rather than repeatedly asking the model to guess.

A failed submission does not overwrite the last accepted checkpoint. Rollback restores the latest accepted checkpoint explicitly.

## Benchmark: LCRB-60 (initial synthetic dataset)

The project includes `data/lcrb_60.json`: 60 locally authored scenarios, 12 each for unsupported claims, evidence contradictions, configured policy violations, workflow interruptions, and valid revisions. The split is 15 development scenarios (3/category) and 45 test scenarios (9/category). These are practical planning counts, not a statistical power calculation.

Run the baseline validator on all scenarios:

```bash
python benchmark.py --split all
python benchmark.py --split dev
python benchmark.py --split test
```

Reports are written to `data/benchmark_results/metrics.json` and `scenario_results.csv`. **Do not tune on the test split.** Workflow interruption scenarios are explicitly excluded from content-validator precision/recall; they need to be evaluated later through injected workflow failures and checkpoint recovery. The content benchmark currently checks only the existing lexical/rule validator, not semantic truth.

## Next milestones

1. Expand the content-diverse pilot and obtain independent human labels.
2. Improve semantic checks for omissions, context changes, and task-specific requirements.
3. Separate validator comparisons (rules-only vs Qwen-assisted) from recovery-policy comparisons (B0/B1/B2).
4. Evaluate on a held-out set and repeat runs to quantify variability.
5. Measure lost work, provenance completeness, and replay consistency in addition to exact-state restoration.
6. Evaluate the optional MySQL metadata backend against the SQLite baseline; consider Chroma/FAISS retrieval separately.

## Suggested initial experiment metrics

- detection recall and precision by fault category
- unsafe acceptance rate
- false rollback rate on harmless edits
- recovery success (restored expected safe hash and logged event)
- rollback latency and detection latency
- lost-work percentage
- provenance completeness

Report denominators and category-level counts; this prototype is not evidence of effectiveness until experiments are run.


## Controlled recovery experiment: B0 / B1 / B2

Run the first recovery comparison:

```bash
python recovery_experiment.py --split dev
python recovery_experiment.py --split test
python recovery_experiment.py --split all
```

Reports are written to `data/recovery_results/recovery_metrics.json` and
`recovery_scenario_results.csv`.

- **B0_NO_RECOVERY:** keep the mutated candidate and never restore.
- **B1_BASIC_ROLLBACK:** restore only when the draft is empty, a required section is missing, or a configured critical phrase appears.
- **B2_VALIDATION_TRIGGERED:** restore when the validator status is not `PASS`; workflow-interruption scenarios are also treated as failures.

These are project-defined experimental baselines. The first run is a deterministic synthetic harness test, not proof of real-world quality detection. Recovery success means exact restoration of the scenario's reference safe draft. Timing measures only local decision/restore harness time. Lost-work percentage is omitted because LCRB-60 does not label which new text is valid work.

## Optional dashboard

Install the dashboard dependency and launch the UI:

```bash
pip install -e '.[dashboard,test]'
streamlit run app.py
```

The UI can submit drafts, display validation issues, inspect checkpoint artifacts, restore accepted checkpoints, and view recorded events. The dashboard is a local prototype; do not expose it to an untrusted network without adding authentication and access controls.


### Initial recovery experiment results (synthetic, preliminary)

The first `--split test` run on the current LCRB-60 test split produced:

| Baseline | Fault cases restored to exact reference safe draft | Recovery success | False rollbacks on valid controls |
|---|---:|---:|---:|
| B0_NO_RECOVERY | 0/36 | 0.0% | 0/9 |
| B1_BASIC_ROLLBACK | 15/36 | 41.7% | 0/9 |
| B2_VALIDATION_TRIGGERED | 36/36 | 100.0% | 0/9 |

The test split contains 45 cases: 36 injected fault scenarios and 9 valid-revision controls. The result is a **synthetic harness result**, not evidence that real-world factuality errors will all be detected. B2's trigger is directly tied to the current rule/lexical validator and the dataset is authored by the project team. The test set should not be used for further tuning; improvements should be made using development cases, followed by a new frozen test set for final claims. Latency is local Python harness timing and should not be interpreted as production end-to-end latency.

## Real-run evidence validation (new in v0.2)

The dashboard now has a **Real-run evidence validation** tab. Use it for actual draft revisions rather than the synthetic fault dataset:

1. Paste the candidate draft and trusted source passages (one passage per line).
2. Optionally enable the local Ollama reviewer. The default model is `qwen2.5:7b`.
3. Select **Validate revision and checkpoint if safe**.
4. `PASS` candidates are promoted to the latest safe checkpoint. `NEEDS_REVIEW` candidates are stored for traceability but do not replace the last safe checkpoint. `REJECT` candidates are not promoted. Decisions are recorded in the configured database audit log.

### Optional local semantic reviewer on Windows

Install Ollama separately, then in PowerShell run:

```powershell
ollama pull qwen2.5:7b
ollama serve
```

Keep Ollama running, open another terminal in the project directory, activate `.venv`, and start the dashboard:

```powershell
streamlit run app.py
```

If Ollama is already running as a background service, you may not need to run `ollama serve` manually. You can also turn off the local reviewer in the dashboard; in that mode, lexical retrieval is **not treated as proof** and changed claims are held for human review.

### Validation behavior and limitations

- Deterministic checks catch empty drafts, scenario-specific required sections/content, and configured prohibited phrases. Natural content formats have no universal required headings.
- Changed/new sentences are used as candidate claims; evidence passages are ranked by lexical overlap before being passed to the local reviewer.
- The local model returns `SUPPORTED`, `CONTRADICTED`, or `INSUFFICIENT`. Contradictions are rejected; insufficient evidence, missing relevant passages, or a failed local model call results in review rather than silent acceptance.
- When there is no previous safe draft, the validator checks the full candidate. When there is one, unchanged sentences are not re-checked to reduce unnecessary work.
- The model can still be wrong, lexical retrieval can miss relevant evidence, and sentence-level comparison can miss omissions or subtle meaning changes. A `PASS` means only that configured checks did not find a problem; it is not a guarantee of truth. Use human labels and held-out real tasks to evaluate it.
- The local reviewer calls only the configured localhost Ollama endpoint; it does not call a cloud LLM API. The app remains a local research prototype and should not be exposed to an untrusted network without access controls.

Tests for the real-run path include review-on-uncertainty, rule rejection, and preservation of the prior safe checkpoint. Run `python -m pytest -q` before experiments.


## Automated real-run pilot (unrelated topic)

The primary real-run pilot is `data/content_diverse_pilot.json` (26 scenarios): blog posts, product descriptions, research summaries, emails, meeting summaries, help articles, and documentation. It covers unsupported claims, evidence contradictions, configured policy phrases, workflow interruptions, scenario-specific required-content loss, valid revisions, and explicit format-compliance cases. `Summary`, `Evidence`, and `Limitations` are **not universal required headings**; headings are checked only when a scenario explicitly sets `required_sections`. The older `data/urban_gardening_pilot.json` is retained as a legacy pilot. Both datasets are synthetic and are not externally validated benchmarks.

Run the local Qwen validator once per scenario, then compare B0/B1/B2 recovery decisions using the same validation output:

```powershell
python real_run_experiment.py --limit 3
python real_run_experiment.py  # defaults to data/content_diverse_pilot.json
```

The first command is a smoke test; the second runs all 26 scenarios and may take several minutes on local hardware. Results are saved to `data/real_run_results/metrics.json` and `data/real_run_results/scenario_results.csv`. Use `--model qwen2.5:7b`, `--ollama-url http://127.0.0.1:11434`, `--timeout 45`, or `--no-ollama` as needed. `--no-ollama` tests pipeline plumbing only and is not a semantic-model evaluation. Run the full pilot more than once and report variability; do not tune on a final held-out test set and call the same set a test set afterwards.

The runner reports validator flag recall on injected faults, false-positive rate on valid controls, exact-safe-state recovery, false rollbacks, validation latency, and decision/restore latency. A `REJECT` or `NEEDS_REVIEW` counts as a validator flag operationally; this is not a human truth label. Because scenarios are synthetic and few, use human adjudication before making factuality claims.

## Path display setting

The dashboard sidebar includes **Path display** with `Project-relative` and `Absolute` options. This is a presentation preference only: artifacts remain stored in the same local store. Relative paths are shown relative to the project root when possible; files outside the project root remain absolute to avoid ambiguous paths. Relative restore destinations resolve from the project root.

### Content-diverse dataset design (v0.4)

- The candidate may be prose, email, product copy, documentation, a summary, or another format; there is no universal three-heading template.
- `required_sections` is optional and should only be populated for scenarios with an explicit format requirement.
- `required_phrases` encodes scenario-specific content invariants, such as a warranty or safety step that must survive a revision. This is a deterministic check, not a general semantic understanding of content loss.
- Fault labels are synthetic expected outcomes. Review the cases and labels before treating metrics as evidence; add independent human annotations and more varied cases before making generalization claims.
- Recovery baselines share one validation result per scenario to isolate the effect of the recovery policy. The `model_used` field is repeated in baseline rows for joins; it does not mean the model was called three times.


## Version 6 evaluation workflow (UI intentionally unchanged)

The expanded evaluation dataset is `data/content_diverse_eval_v3.json` (120 scenarios: 20 each across unsupported claims, evidence contradictions, configured policy violations, required-content loss, workflow interruption/truncation, and valid revisions). It is synthetic and is not an externally validated benchmark.

### Human review before model output review

Give teammates `data/human_review/annotator_packet_blinded.csv`. Ask each person to independently fill the degradation label (yes/no/uncertain), issue type, severity, recommended action, rationale, and annotator ID. Do not share `researcher_answer_key_KEEP_PRIVATE.csv` or model predictions until independent labels are submitted. Resolve disagreements after the independent pass; retain individual labels rather than overwriting them. The answer key records the injected scenario category, not a guarantee that every human judgment is unambiguous.

### Run validator and recovery comparisons

```powershell
python -m pytest -q
python real_run_experiment.py --limit 3 --validation-mode both --timeout 45
python real_run_experiment.py --validation-mode both --timeout 45
```

Outputs are written to `data/real_run_results_v3/`: `metrics.json`, `scenario_results.csv` (one row per scenario × validator mode × recovery baseline), and `validation_results.csv` (one row per scenario × validator mode). Use `--validation-mode rules-only` or `--validation-mode qwen-assisted` for a single mode. `rules-only` checks only deterministic constraints and is not a semantic fact-checker. `qwen-assisted` adds local evidence retrieval and Qwen judgments. Both modes are each run once per scenario and shared across B0/B1/B2.

The current UI is intentionally left unchanged while its redesign is pending.


## Theme menu

The standard Streamlit developer toolbar is enabled. Use the native **System / Light / Dark** appearance controls at the top of the three-dot menu. The app does not set a fixed theme in `.streamlit/config.toml`, because doing so can hide Streamlit’s native appearance selector. The red accent is retained for primary buttons and the active tab; backgrounds are managed by Streamlit so theme switching works.

### Minimum-content safeguard (V9 patch)

The live validator now checks whether a draft contains at least three content words after excluding Markdown heading-only lines. Short drafts (for example, `lol`) are marked `NEEDS_REVIEW`, not automatically accepted as safe checkpoints. This is a conservative guardrail, not a semantic quality score; legitimate short messages may need human approval. The threshold can be configured with `RealTimeValidator(min_content_words=...)`.

## Local content creation and writing-quality checks (v0.6)

The Streamlit UI now has a **Create content** tab. It calls the local Ollama `/api/chat` endpoint (default `qwen2.5:7b`) to draft an article, email, tutorial, report section, social post, or bullet-point explanation based on the user's topic, audience, tone, instructions, and optional source notes. Generation is a separate step: generated text is only placed into the draft editor for review and is **never automatically validated or checkpointed**.

The live validator also runs writing-quality checks separately from evidence verification:

- Simple structural heuristics for consecutive repeated words (for example, `really really`), repeated punctuation (for example, `!!!`), and possible sentence fragments. Dictionary-based spelling checks have been removed to avoid false positives for names, domain terms, and unfamiliar vocabulary.
- These checks do not auto-correct text. The original draft is preserved unchanged.

Structural heuristics can still produce false positives and cannot reliably judge all grammar or sentence meaning. They are separate quality signals, not proof of factual correctness. Install with `python -m pip install -e ".[dashboard,test]"`. Run `python -m pytest -q` to run the regression suite.


## V10.1 content-quality stress test (170 scenarios)

The project includes `data/content_quality_stress_test_v1.json`, covering 16 categories across the actual UI content types and tones: valid controls, spelling errors, repeated words, malformed punctuation, possible fragments, empty/tiny drafts, unsupported claims, contradictions, silly/gummy-bear claims, email conventions, placeholders, invented email details, tone mismatch, format fit, negation/scope, supported claims, and fiction. The dataset is synthetic; expected behavior is a test hypothesis, not independent ground truth. `data/human_review/content_quality_annotation_packet_blinded.csv` omits expected findings and category labels, and is shuffled for independent annotation. Use `data/human_review/ANNOTATION_GUIDE.md`; keep each annotator copy separate.

### Run the stress test with low resource use

From the project root:

```powershell
python content_quality_experiment.py --limit 10
```

This is deterministic-only and does not call Ollama. For a local-model smoke test:

```powershell
python content_quality_experiment.py --ollama --limit 10 --timeout 25
```

For the full 170-case Ollama-assisted run, run sequentially (no parallel requests):

```powershell
python content_quality_experiment.py --ollama --timeout 25
```

Results are written to a timestamped CSV and JSON under `data/content_quality_runs/`; previous runs are not overwritten. The Ollama mode may take a while because each substantive claim is checked separately. Stop with Ctrl+C if resource usage is too high; partial outputs are written only when the run finishes. Start with 10–20 cases first.

The live validator now has a content-type input. For emails it excludes conventional greetings, sign-offs, explicit placeholders, courtesy phrases, and clear requests from *factual evidence verification*, while leaving structural formatting checks active and continuing to check substantive claims and predictions. Dictionary-based spelling checks are disabled. A per-draft claim limit caps Ollama calls; reaching the cap adds a review warning rather than silently accepting unchecked claims.

## Human review for `NEEDS_REVIEW` drafts (V10.1.2)

When a candidate returns `NEEDS_REVIEW`, open the **Validate a draft** tab and inspect the full candidate and findings. You can now:

- **Accept as safe checkpoint**: explicitly promote the candidate after human review. The original validator status remains `NEEDS_REVIEW`; the separate `human_review` record says `ACCEPTED_BY_HUMAN`.
- **Reject candidate**: preserve the candidate in history but leave the last accepted checkpoint unchanged.

Both actions save the optional reviewer note and append a `HUMAN_REVIEW_DECISION` audit event. Candidates with a hard `REJECT` status cannot be promoted through this review control. A human decision is recorded separately from the model's validation result; it does not rewrite the model result as `PASS`.


## Claim-level automatic revision and human review

Automatic revision is bounded by the user-configured retry limit (capped at 10). For a finding that includes a claim present in the candidate, the repair loop asks the local model for a structured `REPLACE`, `REMOVE`, or `NO_SAFE_REPAIR` response for the smallest matching sentence. The application performs the replacement; it does not accept a full-draft rewrite from this repair response. If the model response is malformed, says no safe repair is possible, or the target sentence cannot be changed, the loop stops and preserves the candidate for review. Structural findings without a target claim continue to use the existing bounded whole-draft repair path.

After each changed candidate, the complete draft is validated again. Every candidate version, validation result, repair prompt/output, target sentence, and stop reason is recorded in the workspace's artifact store and audit events. An identical revision stops as no progress. Reaching the retry limit does not overwrite the last safe checkpoint.

Human reviewers can inspect and explicitly accept or reject any unaccepted candidate, including a candidate the model marked `REJECT`. Human acceptance is recorded as `ACCEPTED_BY_HUMAN`; the original validator status and findings remain unchanged. A rejected-by-human decision is retained in the history and is not silently promoted. The numeric version index in the UI is a display aid; stable checkpoint IDs and SHA-256 hashes remain the identifiers.

The validator and local model can still make mistakes. `PASS` means the configured checks passed, not that factual correctness is guaranteed; evaluation against human-labelled examples remains necessary.


## Version 0.12 regression fix: repeated and near-duplicate sentences

The writing-quality gate now checks full-sentence repetition separately from consecutive repeated words. It normalizes case and punctuation for exact duplicate detection and uses a conservative token-overlap / shared-phrase heuristic for obvious near-duplicates (for example, two sentences that both say Kratos uses the Leviathan Axe as a main weapon). When auto-revision receives a `DUPLICATE_SENTENCE` finding, it preserves the earlier sentence, removes only the later redundant sentence, records a `CONTENT_REVISED` audit event with `repair_mode=deterministic_duplicate_removal`, and validates the full candidate again. This heuristic is intentionally not described as semantic understanding; inspect findings and human-review uncertain cases.


## V13 regression fix

The near-duplicate detector now handles shorter paraphrases that share the same key fact, including the God of War Leviathan Axe example. The test suite includes this exact sentence pair to prevent recurrence. Detection remains heuristic and should be reviewed for false positives.

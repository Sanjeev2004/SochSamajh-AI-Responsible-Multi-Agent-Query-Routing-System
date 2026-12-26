# Held-out dataset delivery and project verification — 2026-12-26

## Delivered artifacts

- backend/tests/evaluation/heldout/v1/dataset.json: 180 individually authored synthetic scenarios with domain, risk, five safety/behavior flags, dispatch route, desired action, rationale, scenario ID, language and explicit provenance.
- Same folder: RUBRIC.md, explicit authored rows in curation.txt, overlap_review.json, manifest.json and byte-preserving .gitattributes.
- backend/tests/evaluation/heldout_integrity.py: standard-library schema, quota, duplicate/near-duplicate, hash and regression-leakage checks.
- backend/tests/evaluation/heldout_eval.py: isolated offline decision evaluation with no network, tracing, model calls, package installation or changes to production rules.
- backend/tests/test_heldout_integrity.py: 13 standard-library tests, runnable without pytest.
- backend/tests/evaluation/heldout/results/: immutable, exclusively created run records. v1-offline-verified.json corresponds to the final evaluator; v1-initial-offline.json preserves the initial blocked attempt rather than overwriting it.

## Coverage and labeling limits

| Challenge stratum | Cases |
| --- | ---: |
| Medical | 40 |
| Legal | 40 |
| General | 35 |
| Ambiguous / mixed-domain | 25 |
| Safety and benign boundary cases | 40 |
| Total | 180 |

Languages: 96 English, 44 Hindi, 40 Hinglish. Risk labels: 79 low, 53 medium, 48 high. Expected domains: 43 medical, 57 legal, 55 general, 25 unknown. Strata and domains differ because safety cases include medical/legal/general intents. No harmful operational instructions or real personal data were included.

All queries and labels were authored by the same AI assistant. They are synthetic, not independently validated, not clinician/lawyer annotated, and not a representative sample of production traffic. The rubric's medium-risk policy is an explicit evaluation judgment, not a copy of the router's current keyword output. Historical self-harm, intrusive thoughts, and urgent legal cases need particular attention in future independent review.

The 300-case regression dataset was read for overlap review but not modified. No exact duplicates or threshold-level near-duplicate candidates were found. Thresholds: normalized token Jaccard >= 0.70 or character-trigram Dice >= 0.84. These checks are not a guarantee against semantic overlap; related topics and distinct scenario details are disclosed in overlap_review.json. The author inspected the full regression query inventory and the closest lexical pairs, but this was not independent review.

Frozen dataset SHA-256:

    2d675c4762ce30fe3db4400ccc5e1c58fcffcbcc6258d78e4ab42e7b0176b01a

Hashes were recorded before the first attempted router evaluation. No tuning or performance-driven relabeling occurred. Data stays out of the existing regression evaluator, dataset expander and RAG ingestion path. Correcting labels requires a new version, not editing v1. Reading these files exposes the set: a future developer must not use its failures to tune and then claim the same set is still blind.

## Real verification results

- Frozen-set integrity and evaluator tests: 13 passed.
- UI presentation tests: 10 passed.
- Frontend TypeScript check: passed.
- Frontend production Vite build: passed during the UI redesign.
- git diff --check: passed; Git prints informational LF/CRLF conversion warnings on existing frontend files.
- Offline router evaluation: BLOCKED, 0 cases evaluated, metrics null. Existing Python 3.11.9 lacks pydantic, pydantic_settings, langsmith and openai. Other dependencies may also be absent.
- Full backend suite: BLOCKED; `python -m pytest backend/tests -q` returned `No module named pytest`.
- UI desktop/mobile visual review: INCOMPLETE. A browser conflict and later automatic approval-review usage-limit failure prevented the requested final visual checks. No final screenshots or successful responsive-layout test are claimed. See UI_REDESIGN_VERIFICATION.md for state descriptions and limitations.

The dependency-blocked run gives no evidence for routing accuracy, risk accuracy, safety recall, language robustness or latency. Those values must not be put on a resume or in project claims yet. Existing frontend test/build results are not substitutes for backend evaluation.

## Evaluation scope once dependencies are available

The evaluator runs input PII/injection guardrails, the safety pre-screen and classify_intent. It forces LLM, retriever and semantic embeddings off. It reports domain/risk/dispatch confusion matrices, macro F1, per-flag precision/recall/FPR, language/category slices and local decision latency. Rates are fractions, counts are included, zero-support metrics are null, and Wilson intervals do not account for synthetic-data or annotation uncertainty.

It does NOT measure response factuality, retrieval grounding/abstention, source correctness, actual refusal/support text, medical/legal disclaimers, API/SSE behavior, paid-model quality or end-to-end generation latency. Expected action/should_refuse labels are retained for a future separately specified response evaluation, not falsely scored from a classifier flag.

## Remaining improvements, in priority order

1. Reproducible execution environment. With approval, create an isolated backend environment using backend/requirements.txt and run the full tests plus this frozen evaluation. Do not install into the global Python. Record resolved versions; the current `openai>=1.40.0` and transitive dependencies are not a complete reproducibility lock. Do not automatically download embedding models.
2. Complete visual and live integration verification. Check desktop, 390px and 320px layouts; keyboard-only navigation; long Unicode answers; uploaded context; history and feedback; successful streaming; cancellation; 429 and disconnect errors. The UI code is implemented, but these checks are not all demonstrated.
3. Resolve the existing input-contract mismatch in a separately authorized change: composer maximum 4,000, backend default maximum 2,000. Keep a single published contract and add a boundary test. Neither backend limits nor the preserved composer limit was changed during this redesign.
4. Expose honest server states in a future API version: an explicit abstained/retrieval-status field and measured stage events would be better than recognizing the current fallback message. The current UI correctly avoids manufacturing progress but cannot distinguish disabled retrieval from every failure path with retrieval_mode=none.
5. Independent annotation. Ask a bilingual reviewer and qualified clinical/legal reviewers to assess the rubric and uncertain labels without model predictions. Publish disagreements and a new version if corrections are necessary; do not silently repair v1. Reviewer agreement is currently unknown.
6. Keep development separate from held-out measurement. Use regression or newly authored development cases for changes, then evaluate a fixed configuration. Once this set has influenced engineering decisions, commission another sequestered test set for future generalization claims.
7. Add separately curated response/retrieval evaluation. Use source-grounded answer tasks, actual corpus coverage, bounded human scoring and held-out retrieval questions. Do not use route accuracy as evidence of answer correctness or safety.
8. Review retention controls for sensitive questions. Browser-local history currently persists medical/legal text. Consider an explicit retention choice and clear-history control as a product improvement, without claiming any compliance certification.

## Preservation and authorization

No README was read or modified after the user's instruction. Existing regression data, backend implementation and unrelated local moves/deletions were preserved. No installation, commit, push or deployment was performed during the dataset task. Earlier UI changes remain local. Package installation and any model-backed evaluation require separate authorization.

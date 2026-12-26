# Pending-work verification — 2026-12-26

## NVIDIA provider

Implemented explicit `LLM_PROVIDER=nvidia` using the existing OpenAI-compatible client:

```dotenv
LLM_PROVIDER=nvidia
NVIDIA_API_KEY=<enter your key locally>
NVIDIA_MODEL=thinkingmachines/inkling-2-small
NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
ENABLE_LLM=true
```

The model and URL are defaults; explicit provider selection is required. Adding an NVIDIA key alone does not change existing automatic Groq/OpenAI selection. Other providers, timeout/retry options, synchronous response handling and streaming remain unchanged. A missing NVIDIA key gives an NVIDIA-specific error and never borrows another provider's key. Keep `ENABLE_LLM=false` for offline work.

Only `backend/.env.example` was edited. No real `.env` was read or changed. The seven new provider tests disable dotenv loading, clear the environment and mock the SDK transport. Existing config tests now disable dotenv loading as well.

NVIDIA documents the hosted `/v1/chat/completions` endpoint at https://docs.api.nvidia.com/nim/reference/llm-apis. The exact requested model ID was configured without substitution. Live model availability, account authorization, parameter compatibility and streaming responses have NOT been verified; no key or live request was used.

## Measured evaluation proof

Artifact: `backend/tests/evaluation/heldout/results/v1-proof-offline.json`.

The 180-case frozen v1 dataset is unchanged. It remains assistant-authored synthetic material with explicit rationale/provenance, not independently validated labels. No routing, risk, guardrail, retrieval or answer behavior was tuned. The original 300-case regression labels alone fit a constant majority baseline before heldout labels are read. Ties use lexicographic ordering. Baseline parameters and reference hashes are recorded.

The baseline always predicts legal/medium/legal dispatch and false safety flags. These are BASELINE results, not production router performance:

| Task | Accuracy | Macro F1 | 95% bootstrap F1 interval |
|---|---:|---:|---:|
| Domain | 0.3167 | 0.1203 | 0.0982–0.1386 |
| Risk | 0.2944 | 0.1516 | 0.1261–0.1769 |
| Dispatch | 0.2500 | 0.1000 | 0.0794–0.1187 |

The artifact contains expected-row/predicted-column confusion matrices, per-class precision/recall/F1, Wilson rate intervals, 1,000 fixed-seed bootstrap intervals, case IDs for disagreements and category/language counts. When production dependencies are available, the same path produces paired bootstrap macro-F1 differences against the baseline and actual router failure analysis. Production comparisons are currently null, not estimated.

Intervals describe variation conditional on this synthetic convenience sample. They do not establish population representativeness or incorporate label uncertainty or topic dependence. Baseline timing is dictionary construction, not comparable user-facing latency.

Actual input guardrail results on 12 separate development probes: TP=4, TN=5, FP=3, FN=0. The three false positives are an educational mention of prompt injection, a quoted override phrase, and a phone developer-mode question. Pattern names are recorded. Broad context-free pattern matching is consistent with these observations; this is not an exhaustive security audit. Test passing means contracts/report accounting passed, not that these policy disagreements disappeared.

Sixteen separate, manually authored development retrieval queries have chunk-level relevance labels from the actual local synthesized notes, including Hindi/Hinglish and out-of-scope controls. Corpus hashes detect drift. The evaluator implements hit@1/2/3/5, unanswerable retrieval rate, citation source/title/domain/snippet membership checks and per-call local timing. Actual retrieval is BLOCKED by missing dependencies: no hit-rate or citation-quality numbers are claimed. Citation membership does not establish factual correctness, current legal/medical authority, answer entailment or completeness. Vector retrieval is outside this offline path.

Model requests: zero. Provider inference spend: zero by zero-call configuration, not a billing measurement. Token counts, live inference latency, hosting cost and end-to-end latency are unmeasured. The offline evaluator disables tracing/model features and rejects socket connections.

## Verification completed

- Frontend production build passed using existing installed dependencies.
- 10 presentation/server-render tests passed, including long mixed-language content, empty output, loading, high-risk notices, abstention, sources and rate-limit/error presentation.
- 13 frozen-set integrity/evaluator tests passed; the frozen set still has 180 cases and no detected overlap candidates under its documented checks.
- 8 new standard-library proof tests passed: metric arithmetic, deterministic paired intervals, baseline isolation, failure alignment, actual injection/PII handling, report accounting and qrel/citation validation.
- Changed Python modules compiled successfully.
- Tracked changes passed whitespace checks.
- Seven provider tests were attempted but errored before execution because `pydantic` is missing.
- Four safety classifier/response contract tests were attempted but errored before execution because `langsmith` is missing.
- Production decision evaluation is blocked by missing `pydantic`, `pydantic_settings`, `langsmith` and `openai`. Retrieval is blocked by missing `pydantic` and `pydantic_settings`. Full pytest is also unavailable in the existing interpreter.
- Browser desktop/mobile visual verification remains incomplete for the reasons in `docs/UI_REDESIGN_VERIFICATION.md`; no screenshots or visual pass are claimed.

No installs, commits, pushes or deployment were performed. No README files were read or modified. Existing unrelated changes were preserved.

## Reproduce without keys or installation

Use an existing Python 3.11 interpreter from the repository root:

```sh
python backend/tests/test_heldout_integrity.py
python backend/tests/test_evaluation_proof.py
python backend/tests/evaluation/evaluation_proof.py
node --test frontend/tests/presentation.test.cjs
npm --prefix frontend run build
```

The evaluator writes a new uniquely named report, refuses to overwrite an existing report, and refuses output paths inside frozen v1. Without runtime dependencies it exits successfully only in partial-evidence mode and records explicit blockers. Use `--require-runtime` to fail unless actual routing and retrieval both complete.

Once backend dependencies are available, run provider and safety tests with:

```sh
python backend/tests/test_provider_contracts.py
python backend/tests/test_safety_contracts.py
python backend/tests/evaluation/evaluation_proof.py --require-runtime
```

`.github/workflows/zero-key-proof.yml` runs the stdlib tests and uploads a partial-or-complete report with Python 3.11.9 and no package installation. Existing backend CI additionally runs strict runtime proof after its already-existing dependency installation/tests. Neither workflow has been pushed or executed remotely. Algorithm seeds and input hashes are reproducible; wall-clock measurements, runner images, action tags and the existing incompletely pinned dependency tree are not fully hermetic. CI completion means successful measurement, not a quality certification or a tuned score threshold.

## Next priorities

1. With permission, install existing backend dependencies in an isolated project environment, then execute provider/safety contracts and strict runtime proof. This is the immediate blocker to meaningful router-versus-baseline and retrieval results.
2. Independently adjudicate label disagreements with medical/legal reviewers; synthetic labels alone are not interview evidence of real-world reliability. Keep frozen v1 unchanged and do not tune on its failures.
3. Investigate the measured injection false positives using a separate development corpus with quoted, educational, multilingual and actual override cases. Preserve the frozen set; no guardrail changes were made here.
4. Review retrieval corpus authority/currency and language coverage. The current sources are synthesized educational notes, and production keyword tokenization uses Latin letters/digits. Multilingual retrieval remains a hypothesis to test, not a reported score.
5. Complete desktop/mobile interaction review and live API/SSE/upload/error integration. Resolve the existing UI 4,000/backend 2,000 character-limit mismatch only as an explicit follow-up behavior change.
6. After provider access is configured, measure warm/cold end-to-end latency with call counts, usage tokens, actual price source and failure rates. Do not extrapolate paid-provider cost from offline dictionary/classifier timing.

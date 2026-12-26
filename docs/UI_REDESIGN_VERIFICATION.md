# UI redesign verification

Implemented a light, warm-neutral query console using the existing React/TypeScript/Vite and Lucide stack. No new dependency was installed for this redesign. No backend file or API transport function was changed by the redesign. Existing in-flight cancellation, history, feedback, request shapes and 4,000-character composer limit were preserved. Frontend types/state now retain existing server fields for injection blocking, PII redaction and retrieval.

## Implemented states

- Empty: composer, examples, no-response explanation, inspector with unassessed/unreported values.
- Loading: request/metadata/response indicators and a static skeleton; no fabricated per-stage timestamps. The stream does not expose live classification, guardrail and retrieval events separately.
- Answer: submitted question, plain-text paragraphs preserving line breaks and Unicode, returned sources and disclaimers; no HTML injection or invented links.
- High risk: explicit red safety notice with domain/risk details retained in the inspector.
- Abstained: amber insufficient-evidence notice only for the backend's known abstention response. `grounded=false` alone does not imply abstention.
- Blocked: safety refusal notice based on injection/illegal-intent flags. Self-harm support is not labeled as an illegal request.
- Error/rate-limit: accessible error notice, separate 429 heading, technical details disclosure, and preserved composer text.
- Mobile: CSS collapses left navigation into an in-flow toggle and the inspector into a native details disclosure below the response. Long strings wrap; reduced-motion settings are respected.

## Completed checks

- Production TypeScript/Vite build passed.
- 10 React server-render/presentation tests passed (no network/model calls).
- Whitespace/diff check passed.

## Limits of verification

Desktop and mobile visual inspection of this revision was NOT completed. The shared browser was being controlled by another workflow, the original preview became unreachable, and automatic approval review later blocked further browser actions due to an account usage limit. An isolated window and a fresh localhost preview were started, but that is not evidence of a rendered-layout pass. No final screenshots are claimed. Successful live backend response/upload/feedback integration was not retested; local service was unavailable during earlier checks.

The existing backend's default maximum query length is 2,000 while the existing composer allows 4,000. This pre-existing mismatch is recorded rather than changing the requested preserved UI limit or backend behavior.

Run the presentation checks with:

    node --test frontend/tests/presentation.test.cjs

Temporary synthetic visual fixtures can be rendered by setting UI_REVIEW=1 when running that command after a build. This writes dist/ui-review.html; it is NOT a production feature or live backend output. Remove that temporary page before deployment. A subsequent clean Vite build removes it.

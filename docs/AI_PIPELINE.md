# AI Pipeline

> Design document (Step 2). Describes message processing, extraction, classification, duplicate detection, and human review. Conventional code boundaries are explicit.

## 1. Where AI is used vs. conventional code

**AI (via a single `AIModelProvider` interface):**
- Noise filtering for ambiguous messages.
- Structured issue extraction from message text.
- Classification: new issue / existing issue / update / still-unresolved / resolved / noise.
- Duplicate judgment on uncertain candidate pairs.
- Multilingual understanding (the extraction prompt handles BN/EN/Hindi and code-mixed text).
- Issue-history summarization for the dashboard (cached).
- Recurring-pattern identification (Phase 2).

**Conventional code (no AI):**
- Database operations, idempotency, raw-message persistence.
- Status transitions (state machine) and permissions.
- Scheduling, retry/backoff, escalation rules, notification rate limits/cooldowns.
- Audit trails, job queue, webhook signature checks.

No autonomous agents, no multi-step AI tool loops in the MVP. Each call is one structured request.

## 2. Pipeline stages

> Implementation status (M2.1/M2.2): Stages 0-2 are live - deterministic preprocessing, the deterministic noise filter, and Groq-powered structured extraction (incl. intent classification) validated by Pydantic and persisted per message. Duplicate detection (Stage 4) is also live: a cheap lexical prefilter over open issues plus one structured judge call in the uncertain band, linking a report only on a single confident verdict (see section 3, 'Implemented (M2.2)'). A separate classification pass, issue-engine routing, and summarization arrive in later milestones.

For each inbound, non-noise message:

### Stage 0 — Preprocess (deterministic)
- Normalize text (trim, collapse whitespace), strip quoted/forwarded content, detect language.
- Attach channel + reporter context (from `channels`/`whatsapp_contacts`).

### Stage 1 — Noise filter
- Fast rules first (greetings, "thanks", single emoji/word, bot commands) → discard or mark.
- Ambiguous messages → small classifier call → `relevant` / `irrelevant` with confidence.
- `irrelevant` messages are stored (raw persistence) but not processed further.

### Stage 2 — Extraction (AI, structured output)
- M2.1 prompt returns a strict JSON object validated by the Pydantic `ExtractionResult` schema (see `backend/app/ai/schemas.py`):
  - `is_issue`, `issue_title`, `problem_description`, `category`, `location`, `urgency` (low/medium/high/critical/unknown), `intent` (new_issue/additional_information/unresolved/reported_resolved/unrelated/unclear), `confidence` (0..1), `missing_information`, `language`.
- Missing facts (e.g. `location`) must be `null`, never invented. `urgency` is the reporter's suggested urgency, not administrative priority; `intent` is an observation and never changes issue state by itself.
- Validation failure → the extraction is stored as `failed` and the message routed to review; it never silently produces an empty issue.

### Stage 3 — Classification (AI, structured output)
- M2.1 folds classification into Stage 2: `ExtractionResult.intent` (new_issue | additional_information | unresolved | reported_resolved | unrelated | unclear). A separate classifier pass may be reintroduced with duplicate detection (M2.2) when candidate context is needed.
- Original design classes were `new_issue` | `existing_issue` | `update_to_issue` | `still_unresolved` | `resolved` | `noise`.
- The classifier may receive a short candidate context (existing issue summaries) when duplicates were already detected in Stage 4; for the MVP the classifier runs with message + normalized fields, and duplicate detection runs next.

### Stage 4 — Duplicate detection (tiered, see §3)

### Stage 5 — Issue-engine application (deterministic)
- Routes the classified outcome to the issue engine (create issue / append report / mark as update / resolution signal / ignore).
- Resolution signals create an AI observation; status changes follow `ISSUE_LIFECYCLE.md` rules only.

### Stage 6 — Optional summarization
- On dashboard view (not in the pipeline): a cached LLM summary of issue history, keyed by issue + history version. Expensive calls are memoized.

## 3. Duplicate detection architecture

Deliberate, conservative design: **false merges are worse than duplicate records.**

| Tier | Method | Output |
|---|---|---|
| 1 | Structured SQL pre-filter | Candidate issues: same `entity` (or normalized tokens overlap), same channel or reporter in a recent window, same `issue_type`. Cheap and fast. |
| 2 | Similarity scoring | Embeddings (via AI provider) + lexical overlap on the candidate set → cosine/overlap score per candidate. |
| 3 | AI judgment (uncertain band) | Only when the top candidate score falls in a configurable uncertain band, the LLM compares the new report vs. candidate summaries and returns a judgment. |
| Decision | Thresholds + rules | Classify: **same issue** (very high confidence) / **related but separate** / **new issue** / **uncertain — review**. |

Rules:
- `same issue` (very high confidence) → the new report is added to the existing issue as a child report; original messages remain untouched.
- `related` → create an `issue_relationships` row (`related_to`); never merge.
- `uncertain` → push to the **duplicate review queue**; do nothing automatically.
- `new` → create a new issue.
- Thresholds are configuration, and review decisions are recorded so thresholds can be tuned later (Phase 2).

### Implemented (M2.2)

The live matcher (``backend/app/dedup``) is deliberately simpler than the design above and
still conservative:

- **Candidate stage (no AI).** Dice token overlap (``app/dedup/normalize.py``) between the
  report text and open issues (``new``/``assigned``/``in_progress``/``waiting``) ranks a
  candidate set (``DEDUP_MAX_CANDIDATES``, default 5). When nothing overlaps (different
  language scripts), the most recently updated open issues are used so cross-language
  duplicates are still judged. **Location is not used** in matching.
- **Exact-match shortcut (no AI).** A score >= ``DEDUP_EXACT_TITLE_MIN_SCORE`` (0.8) links
  immediately - calling the model would add cost for wording that barely differs.
- **Judge (one structured call).** Otherwise ``judge_duplicates`` (Groq) compares the report
  against the candidates and returns ``is_duplicate`` + ``confidence`` per issue. The report
  is linked only when **exactly one** verdict is ``true`` with confidence >=
  ``DEDUP_MIN_CONFIDENCE`` (0.8); zero, multiple, low-confidence, or failed judgments create
  a **new** issue (``find_duplicate_issue`` returns ``None``).
- **Status-aware.** Resolved/closed issues are excluded up front; a fresh report about the
  same problem after resolution normally creates a new issue.
- **Linking.** ``app/notifications/service.py#resolve_issue_link`` creates (or reuses) an
  ``issue_reports`` row for the new message (idempotent per message), never overwrites the
  existing issue, increments the issue's report count, and reuses the issue reference in the
  acknowledgement.

Human review of uncertain matches (duplicate review queue) remains a Phase 2 dashboard
feature - the matcher currently prefers creating a new issue over any uncertain merge.

## 4. Human review

- **Duplicate review queue** (dashboard): shows uncertain candidates with extracted fields, similarity scores, and AI reasoning. Reviewer actions: `confirm duplicate` (merge report), `mark related`, `create new issue`, `edit extracted fields`.
- **Extraction/classification failure queue**: messages where AI output failed validation or confidence was too low; reviewer can fix fields or discard.
- Every review action is written to `ai_decisions` (`human_review_status`, `reviewed_by`, `reviewed_at`, `resolution`) — this is the permanent record that makes the AI auditable and tunable.

## 5. Guardrails

- Raw message and AI input/output are always persisted; the pipeline is replayable.
- All AI output is validated against schemas; invalid → review queue, never corruption.
- Calls are idempotent per message; retries reuse stored results instead of re-calling when the input hash matches.
- Prompts carry a `prompt_version`; outputs store it for debugging and regression checks.
- Token usage is logged per stage (cost visibility).
- If the AI provider is down, the job fails with retry/backoff; the message is never lost (it stays queued).

## 6. Prompt versioning and evaluation

- Every prompt lives in a versioned module; fixtures (example messages + expected extraction/classification) live under `docs/` or `tests/` later.
- MVP starts with a small labeled evaluation set (20–50 messages) to catch regressions when prompts change (build during Phase 1).

## 7. What is NOT AI

- Status/lifecycle decisions, SLA and escalation math, scheduling, notifications, permissions, idempotency, and audit — all conventional code, as designed in `SYSTEM_ARCHITECTURE.md` and `ISSUE_LIFECYCLE.md`.
- Acknowledgement and resolution messages are static multilingual (Bangla/Banglish/English) templates selected by the extraction's language value — no model call, so replies add zero token cost.
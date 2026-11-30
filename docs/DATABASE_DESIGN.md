# Database Design

> Design document (Step 2). Proposes the MVP schema, relationships, key fields, and the data preservation strategy. No migrations or code are written yet.

> Implementation status (M0-M2.2). Live tables (created by Alembic migrations 0001-0004):
> `messages`, `message_extractions`, `issues`, `issue_status_events`, `outbound_messages`,
> `background_jobs`, and `issue_reports`. `issue_reports` links a `messages` row to an
> `issues` row (unique `message_id`, indexed `issue_id`) - the link that lets several
> reporters/updates belong to one issue while every original message stays preserved. The
> tables named in the design below that are not listed here (e.g. `reports`, `channels`,
> `assignments`, `ai_decisions`) are planned for later milestones; existing columns follow
> this design where they exist.

## 1. Principles

- **PostgreSQL 16**, accessed via SQLAlchemy 2 (async); Alembic is added when migrations begin.
- **Append-only core.** Messages, reports, AI decisions, status history, and audit logs are never updated in place — they are permanent records.
- **Derived vs. stored.** Fields that can be recomputed from history (e.g., current status, current assignee) are denormalized on `issues` for query speed, but history remains the source of truth.
- **External IDs are unique.** `external_id` (e.g., WhatsApp message ID) gets a unique constraint per provider for idempotency.
- **JSONB** for flexible payloads (raw webhook payloads, AI output, notification provider responses).

## 2. Entities

| Entity | Purpose | Key fields | Permanent |
|---|---|---|---|
| `channels` | WhatsApp private chats and monitored groups | `id`, `type` (`private`/`group`), `wa_channel_id` (unique), `title`, `is_monitored`, `metadata` (JSONB) | Yes |
| `whatsapp_contacts` | Reporters / participants | `id`, `wa_id` (unique), `name`, `display_name`, `language_hint`, `last_seen_at` | Yes |
| `messages` | Raw inbound/outbound messages (source of truth) | `id`, `channel_id`, `contact_id`, `external_id` (unique per provider), `direction`, `text`, `payload` (JSONB), `received_at` | Yes |
| `reports` | The extracted "issue report" per relevant message | `id`, `message_id` (unique), `issue_id` (nullable), `extracted` (JSONB), `classification`, `confidence`, `duplicate_decision` | Yes |
| `issues` | Persistent issue records | `id`, `title`, `description`, `status`, `priority`, `assignee_id` (nullable), `due_at`, `waiting_since`, `escalated_at`, `resolved_at`, `closed_at`, `created_at`, `updated_at` | Yes (aggregate) |
| `issue_reports` | Grouping of reports under an issue (preserves originals) | `issue_id`, `report_id`, `role` (`originating`/`update`/`resolution_signal`), `created_at` | Yes |
| `issue_relationships` | Duplicate/related links | `issue_id`, `related_issue_id`, `kind` (`duplicate_of`/`related_to`), `confidence`, `created_by` (`system`/`admin`/`ai`) | Yes |
| `users` | Dashboard accounts | `id`, `email` (unique), `password_hash`, `role` (`admin` for MVP), `is_active`, `created_at` | Yes |
| `assignments` | Assignment history | `id`, `issue_id`, `user_id`, `assigned_by`, `assigned_at`, `unassigned_at` (nullable) | Yes |
| `issue_status_history` | Append-only lifecycle log | `id`, `issue_id`, `from_status`, `to_status`, `actor_type`, `actor_id`, `source` (`system`/`admin`), `reason`, `created_at` | Yes |
| `admin_notes` | Private admin notes on issues | `id`, `issue_id`, `user_id`, `body`, `created_at` | Yes |
| `follow_ups` | Scheduled check-ins on issues | `id`, `issue_id`, `scheduled_for`, `kind`, `status` (`pending`/`sent`/`done`/`cancelled`), `result`, `created_at`, `completed_at` | Yes |
| `notifications` | Outbound message queue + audit | `id`, `issue_id` (nullable), `channel_id`, `contact_id`/`group_id`, `template`, `payload`, `status` (`queued`/`sent`/`failed`), `provider_message_id`, `attempts`, `queued_at`, `sent_at` | Yes |
| `background_jobs` | DB-backed job queue + retry | `id`, `kind`, `payload` (JSONB), `status` (`pending`/`running`/`done`/`failed`/`dead`), `attempts`, `max_attempts`, `last_error`, `next_run_at`, `locked_by`, `created_at`, `finished_at` | Yes |
| `ai_decisions` | Permanent AI audit + review state | `id`, `message_id`, `report_id` (nullable), `stage`, `prompt_version`, `input_hash`, `input` (JSONB), `output` (JSONB), `confidence`, `human_review_status` (`none`/`pending`/`confirmed`/`overridden`), `reviewed_by`, `reviewed_at`, `resolution` | Yes |
| `audit_logs` | Admin action trail | `id`, `user_id`, `action`, `entity_type`, `entity_id`, `before` (JSONB), `after` (JSONB), `created_at` | Yes |

## 3. Relationships

- `messages` → `channels` (many-to-one), `messages` → `whatsapp_contacts` (many-to-one, nullable).
- `reports` → `messages` (one-to-one), `reports` → `issues` (many-to-one, nullable until grouped).
- `issues` ↔ `reports` via `issue_reports` (many-to-many preserving role).
- `issues` ↔ `issues` via `issue_relationships` (self-referential many-to-many with kind).
- `issues` → `users` (assignee, nullable), `assignments` links `issues` → `users` over time.
- `issues` → `issue_status_history` (one-to-many), `issues` → `admin_notes` (one-to-many), `issues` → `follow_ups` (one-to-many).
- `notifications` → `channels`/`whatsapp_contacts`; `background_jobs` standalone.

## 4. Key design decisions

- **Messages are never deleted or edited.** A corrected classification creates a new `report`/`ai_decisions` row; anything human-corrected is recorded as an override, not a rewrite.
- **Issue fields are derived.** `status`, `assignee_id`, `escalated_at`, `resolved_at` are maintained by the engine and mirrored in `issue_status_history`/`assignments` — history is the audit truth.
- **AI is auditable.** Every AI call stores input hash + output + confidence + review status, so no AI result is invisible to a human reviewer.
- **Jobs double as an outbox.** `background_jobs` provides at-least-once semantics with `attempts`/`max_attempts` and `locked_by` for the (later) multi-instance case.
- **Notifications are queue records.** `notifications` persist the template, payload, and provider result so sends are retryable and measurable.

## 5. Data preservation and retention strategy

**Preserved permanently (append-only):**
`messages`, `reports`, `ai_decisions`, `issue_status_history`, `assignments`, `admin_notes`, `audit_logs`, `follow_ups`, `notifications`, `issue_relationships`.

**Derived / recomputable:**
- `issues.current_status` ← from `issue_status_history`
- `issues.current_assignee` ← from `assignments`
- overdue flag, waiting duration, escalation state ← computed from dates + status
- dashboard counts/analytics ← computed from the tables above

**Retention:** no automatic deletion in the MVP. If retention policies are needed later (e.g., privacy), exports/archival are designed as additive steps and never delete the audit trail.

## 6. Indexing notes (MVP)

- `messages(external_id)` unique, `messages(received_at)`.
- `issues(status)`, `issues(due_at)`, `issues(assignee_id)` where status is open.
- `reports(message_id)` unique, `reports(issue_id)`.
- `ai_decisions(human_review_status)` for the review queue.
- `follow_ups(status, scheduled_for)` for the scheduler.
- `issue_status_history(issue_id, created_at)`.

## 7. Future extensions

- `pgvector` column + index on embeddings for large-scale similarity search (Phase 2 — MVP uses SQL + in-app scoring).
- Partitioning of `messages`/`audit_logs` by time if volume grows.
- Backup strategy (nightly pg_dump to object storage) before production rollout.
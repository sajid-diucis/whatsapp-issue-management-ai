# MVP Roadmap

> Design document (Step 2). Defines what the MVP includes, a phased plan with milestones, and a suggested build order for a solo developer using Codex CLI.

## 1. Scope framing

MVP = **one working loop**: a WhatsApp message arrives → the system records an issue → an admin sees and manages it on a dashboard → the reporter receives updates → follow-ups keep unresolved issues visible.

Everything else is deferred. The architecture (see `SYSTEM_ARCHITECTURE.md`) is built so deferred items slot in without rework.

## 2. Phases

### MVP (Phase 1) — "First usable version"
- WhatsApp ingestion behind the adapter interface — **WAHA** (WhatsApp-Web gateway) for private chats + groups in the M1 prototype, with the official **Cloud API** adapter available for business-verified numbers (see §6).
- Idempotent raw-message persistence + DB-backed job retries.
- Pipeline: noise filter → AI extraction → classification → tiered duplicate detection → issue engine.
- Duplicate review queue + extraction-failure review queue.
- Issue lifecycle (NEW/ASSIGNED/IN_PROGRESS/WAITING/RESOLVED/CLOSED), assignment, status history.
- Minimal notifications: reply-to-reporter updates (created, resolved, follow-up) with rate limits/cooldowns.
- Follow-up scheduler + overdue scan.
- Dashboard (SPA): overview, issue list, issue detail, assignment, status updates, notes, duplicate review, follow-up queue.
- Auth: single admin (password + JWT).
- Structured logging + dead-letter visibility.
- Small labeled eval set (20–50 messages) to guard prompt changes.

### Phase 2 — "Scale and harden"
- **Production gateway decision:** run the official Cloud API adapter for a business-verified number and/or move WAHA into an isolated bridge service; harden WhatsApp-Web usage (media, reconnects, ban-watch) for monitored groups.
- Embedding-based duplicate search at scale (pgvector) and threshold tuning from review data.
- Multi-admin roles (RBAC) and reporter opt-in subscriptions.
- Escalation workflow UI + SLA configuration UI.
- Analytics dashboard (volume, resolution time, backlog by channel).
- Automated backups and retention/export tooling.
- Multi-instance job locking (move queue to Redis/Celery if needed).

### Future — "Not currently necessary"
- Multi-tenant organizations.
- Model fine-tuning or local LLM deployment (behind the same AI provider interface).
- Public status page, mobile app, Slack/email integrations.
- Recurring-pattern/root-cause analytics.
- Full group intelligence (topic clustering across groups).

## 3. Component dependency graph

```
messages (persistence)
   └─► pipeline (noise → extraction → classification)
          └─► duplicate detection
                 └─► issue engine
                        ├─► status history / audit
                        ├─► follow-up scheduler ──► notification engine ──► WhatsApp adapter
                        └─► dashboard API ──► SPA
```

Dashboard API depends on the domain; WhatsApp adapter depends on nothing internal (it sits at the edge).

## 4. Milestones

| Milestone | Exit criteria |
|---|---|
| **M0 — Backend skeleton** | FastAPI app boots, config via env, DB connection, migrations tool wired, health endpoint, project layout per `SYSTEM_ARCHITECTURE.md`. |
| **M1 — Ingestion** | Receives WAHA + Cloud API webhooks (HMAC / signature checks), idempotent `messages` persistence, jobs queue + retry, dead-letter visible in logs. |
| **M2 — Pipeline to issue** | A test message → noise filter → AI extraction → classification → issue created in DB; AI decisions persisted with confidence. |
| **M3 — Issue management** | Lifecycle transitions enforced, assignment, status history, duplicate review queue, resolution signal rules; admin can manage an issue from end to end. |
| **M4 — Dashboard** | SPA: overview, issue list/detail, assign/update status/notes, duplicate + follow-up queues, auth. |
| **M5 — Notifications + follow-ups** | Reply-to-reporter updates, follow-up scheduler, overdue scan; rate limits/cooldowns enforced; audit log complete. |
| **M6 — MVP hardening** | Eval set committed, dead-letter/error paths tested, README updated, deployed to a Codespaces dev environment end-to-end. |

## 5. Suggested build order

1. **M0**: backend skeleton + devcontainer PostgreSQL service (docker-compose or devcontainer feature) + env-based config.
2. **M1**: `WhatsAppProvider` interface + WAHA adapter + webhook endpoints + `messages` table + job table.
3. **M2**: pipeline modules (noise, extraction, classification) with the AI provider adapter + `ai_decisions` persistence.
4. **M3**: issue engine + state machine + duplicate detection tier 1–3 + review queue endpoints.
5. **M4**: dashboard SPA (React + Vite + shadcn/ui) wired to the API.
6. **M5**: notification engine + scheduler jobs (follow-ups, overdue).
7. **M6**: eval set, error-path tests, polish, end-to-end verification in Codespaces.

Each step is committed and verified before the next; this keeps Codex-assisted development incremental and reviewable.

## 6. WhatsApp provider decision (MVP)

**Decision: M1 prototypes with WAHA, and keeps the Cloud API adapter as the alternate.**

- **WAHA (WhatsApp-Web based, unofficial):** the M1 ingestion channel. It can observe **private chats and arbitrary groups** the linked number belongs to — exactly what group monitoring needs — with no business verification or Meta review. It is a self-hosted Docker service integrated behind the `WhatsAppProvider` interface; webhooks are signed with HMAC-SHA512.
- **Risks (documented, accepted for the prototype):** WAHA violates WhatsApp ToS → **account-ban risk** for the linked number, reliability/maintenance burden (protocol changes), and no SLA. Use a **separate test WhatsApp account**; keep WhatsApp-Web sessions in the dedicated `waha_sessions` volume.
- **Official Cloud API (alternate):** stable, supported, no account-ban risk, and first-class message history/templates — but group-message delivery only for groups the business number is part of, and it requires business verification. The `app/providers/meta` adapter is implemented and can be selected instead.
- **Group monitoring note:** for the MVP prototype, WAHA covers both private chats and groups; the production decision (WAHA isolated vs. Cloud API for a verified business number) is deferred to Phase 2 and depends on account verification status and ban-risk tolerance.

## 7. Definition of Done (MVP)

- A message in a monitored channel produces an issue (or a routed review) with a lasting record.
- Duplicates are suggested conservatively; nothing is merged automatically beyond clear high-confidence matches; uncertain cases go to review.
- An admin can track, assign, update, and resolve every issue from the dashboard; history is complete.
- Unresolved issues automatically surface for follow-up; nothing silently disappears.
- Reporter updates are sent with limits/cooldowns; sends are audited.
- No AI action can change administrative state by itself.
- The whole MVP runs in the Codespaces dev environment (backend + DB + frontend).

## 8. Non-goals for the MVP

- No public signup/multi-tenant; no PCI/payment; no mobile app; no complex analytics; no fine-tuning; no SLA engine beyond configurable durations; no production-grade WhatsApp-Web hardening (ban-watch, reconnect SLAs) beyond the M1 prototype.
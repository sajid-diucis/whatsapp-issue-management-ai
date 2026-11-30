# System Architecture

> Status: Design document (Step 2). No application code exists yet. This describes the target architecture for the MVP and how it can evolve.

## 1. System overview

This system is an **issue management platform driven by WhatsApp conversations** — it is not an AI chatbot. People report problems through private chats or monitored groups; the system ingests those messages, extracts structured issue data, groups related reports, and tracks every issue through a lifecycle until resolution. An admin web dashboard provides visibility, assignment, follow-up, and accountability.

Core characteristics:

- **Durability first** — every inbound message is persisted before any processing happens. Nothing is processed only in memory.
- **AI assists, humans decide** — AI performs extraction, classification, and duplicate judgment, but never mutates administrative state directly. Uncertain results go to a human review queue.
- **Modular monolith** — one backend application with clear internal boundaries and adapter interfaces, so providers (WhatsApp, AI, notifications) can be replaced without rewriting the issue-management domain.
- **Realistic for a solo developer** — no microservices, no message broker required for the MVP. Background work runs inside the same application process for now.

## 2. Guiding principles

1. **Preserve every original report.** Grouping is additive; it never deletes or overwrites a report.
2. **Messages are the source of truth.** Issues are derived, aggregated records built from reports.
3. **Every automated action is retryable and idempotent.** Duplicated webhook deliveries must be harmless.
4. **AI adds structure and understanding.** It does not own status transitions, permissions, scheduling, or escalation.
5. **Prefer boring, well-understood technology.** Add complexity only when an MVP need demands it.

## 3. High-level architecture

```
                    ┌───────────────────────────────────────────────────────┐
                    │                ADMIN DASHBOARD (SPA)                  │
                    │          React + TypeScript (Vite)                    │
                    └──────────────┬────────────────────────────────────────┘
                                   │ REST/JSON over HTTPS
                                   ▼
┌───────────────┐   webhooks  ┌────────────────────────────────────────────────┐
│   WhatsApp    │ ──────────► │               BACKEND (FastAPI, Python 3.12)     │
│  provider     │             │                                                │
│  Cloud API /  │   send      │  Ingestion ─► Pipeline ─► Issue Engine          │
│  Web gateway  │ ◄────────── │        └► Duplicate Detection                  │
│  (adapter)    │             │        └► Notification Engine                  │
└───────────────┘             │        └► Scheduler / Follow-up Jobs            │
                              │   Auth · Audit · Observability · Jobs           │
                              └──────────┬──────────────────────┬───────────────┘
                                         │                      │
                                         ▼                      ▼
                             ┌─────────────────────┐   ┌─────────────────────────┐
                             │     PostgreSQL      │   │  External services      │
                             │   (source of truth) │   │  • Groq API (AI)        │
                             └─────────────────────┘   │  • WhatsApp API         │
                                                       └─────────────────────────┘
```

## 4. Components, responsibilities, and communication

| Component | Responsibility | Communicates via |
|---|---|---|
| WhatsApp adapter layer | Normalizes inbound events and outbound sends behind one interface | HTTP webhooks (in) / provider API (out) |
| Ingestion service | Signature checks, idempotent persistence, fast webhook ack | Writes `messages` → enqueues a processing job |
| Message pipeline | Noise filter → extraction → classification → duplicate check → issue engine update | DB-backed jobs; calls AI provider adapter |
| Issue engine | Applies lifecycle transitions, grouping, assignments, notes, follow-up scheduling | DB transactions; publishes notification requests |
| Duplicate detection | Tiered candidate search + similarity + AI judgment on uncertain cases | DB queries + AI provider |
| Notification engine | Renders templates, rate-limits, dedupes, sends via WhatsApp adapter | DB `notifications` queue → WhatsApp adapter |
| Scheduler | Periodic jobs: follow-ups due, overdue scan, escalation scan, notification sweep | In-process loop inside the PostgreSQL-backed background worker (M4: SLA evaluation every 60 s) |
| Dashboard API | REST endpoints for the SPA; authz checks; audit logging | HTTP |
| Admin dashboard | SPA for overview, lists, detail, assignments, review queues | REST API |
| Auth | Login, sessions/JWT, roles (single admin for MVP) | Shared with Dashboard API |
| Observability | Structured logs, request IDs, job/error metrics, dead-letter alerting | JSON logs + simple metrics |

All components live in one deployable backend service; the boundaries are Python packages/modules with explicit interfaces, which keeps replacements possible.

## 5. Data flow (typical inbound message)

1. WhatsApp delivers a webhook event (or the gateway adapter forwards a normalized event).
2. Ingestion validates the payload, computes an idempotency key (provider + external message ID), and persists a raw `messages` row. Duplicate → ack and stop.
3. Ingestion responds `200 OK` immediately and enqueues a processing job.
4. The pipeline runs (see `AI_PIPELINE.md`): noise filter → extraction → classification → duplicate detection.
5. The issue engine applies the outcome: create issue, add report to an existing issue, add an update, flag resolution, or ignore noise.
6. Any resulting administrative changes (assign, escalate, resolve) are **suggestions** first; rule-based actions (e.g., follow-up scheduling, overdue flags) run as jobs.
7. The notification engine sends updates to reporters/admins, respecting rate limits and cooldowns.
8. The dashboard reflects everything; every admin action is written to the audit log.

## 6. Integration boundaries

- **WhatsApp provider** — `WhatsAppProvider` interface (receive events, send text/template, channel info). The M1 prototype has a **WAHA** adapter (WhatsApp-Web gateway) and the official **Cloud API** adapter; both emit the same normalized event shape, so swapping providers does not touch the pipeline or dashboard. WAHA is the prototype channel (private chats + groups now); the Cloud API adapter is the production-safe alternate for business-verified numbers. See `MVP_ROADMAP.md` §6.
- **AI provider** — `AIModelProvider` interface for structured extraction, classification, embeddings, and judgment. Groq is the MVP default (M2.1 adapter live); the interface keeps a local/other model a future option.
- **Notification delivery** — all sends go through the notification engine, never directly from pipeline code, so rate limits and audit stay in one place.
- **Dashboard ↔ backend** — thin REST API; no business logic in the frontend.

## 7. Reliability and accountability (summary)

- Idempotent ingestion (unique external message ID) — webhook redeliveries are safe.
- DB-backed job queue with attempts, max attempts, backoff, and a dead-letter state — failed processing is visible and retryable, never silently dropped.
- Raw messages and AI decisions are persisted permanently — the pipeline can be replayed.
- AI outputs are schema-validated; invalid output routes the message to a review queue instead of corrupting records.
- All state changes and admin actions are append-only (status history + audit log).
- Follow-ups and overdue scans run on a schedule so unresolved issues do not disappear from tracking.
- Notification spam is prevented by per-channel cooldowns, rate limits, and deduplication.
- Outbound notification dedup: at most one acknowledgement per message and one resolution per issue (partial unique indexes on `outbound_messages`); `fromMe` replies are ignored at ingestion, so outbound messages never re-enter the pipeline.

## 8. Technology choices (MVP)

| Area | Choice | Why |
|---|---|---|
| Backend | Python 3.12 + FastAPI + Pydantic v2 | Fast to build, excellent structured-output support for AI, ideal with Codex CLI |
| ORM | SQLAlchemy 2 (async) + Alembic (migrations later) | Mature, type-friendly, code-first |
| Database | PostgreSQL 16 | Reliable, JSONB, full-text, concurrency; runs in Codespaces via Docker |
| Background jobs | DB-backed job table + APScheduler (in-process) | No broker for MVP; swap path to Celery/arq documented |
| AI API | Groq (`qwen/qwen3.8-27b`-class for extraction) | Cheap, structured outputs, low latency for MVP |
| Embeddings | Via AI provider; pgvector added in Phase 2 | MVP candidate filtering is SQL-based |
| Frontend | React 18 + TypeScript + Vite | SPA for admin dashboard |
| UI components | shadcn/ui + Tailwind CSS | Copy-paste, accessible, no heavy dependency tree |
| Data fetching | TanStack Query | Simple, typed, cache/invalidation built in |
| Auth | Password (argon2) + JWT (single admin for MVP) | Self-contained, low cost; OAuth/SSO later |
| Observability | Structured JSON logs + simple counters | Enough to debug and alert on dead letters |
| Deployment (future) | Docker Compose → single VPS or PaaS (Fly/Railway) | Not part of this step |

## 9. Assumptions and open decisions

Assumptions:
- The deployment runs a single backend instance initially; if we later scale to multiple instances, the DB-backed job table needs instance lease/locking (reserved for Phase 2).
- The admin user is trusted; there is one role at MVP. Multi-role RBAC is Phase 2.
- WhatsApp provider credentials are provided via environment variables; no hardcoding.
- Reporter consent/opt-in: reporters must have contacted the business account (Cloud API rule); group monitoring requires the business number to be a member of monitored groups.

Open decisions (resolved later):
- Final production WhatsApp provider choice — M1 prototypes with WAHA (WhatsApp-Web; group monitoring with no business verification) and keeps the Cloud API adapter for business-verified numbers; the production decision depends on account verification status and ban-risk tolerance. See `MVP_ROADMAP.md` §6.
- Exact SLA durations for overdue/escalation rules.
- Whether resolution requires admin confirmation for all channels or only for noisier group channels.
# WhatsApp Issue Management AI

> **Status: M0 foundation + M1 ingestion + M2.1 AI extraction + M2.2 duplicate detection + M3 outbound replies + M3 admin dashboard + M4 SLA & follow-up + M5 reporter communication & evidence + M6 conversation window complete.**
> The backend receives authenticated WhatsApp webhooks (WAHA live; Meta Cloud API adapter
> available), persists messages and processing jobs durably and idempotently, runs real AI
> message understanding (noise filter + Groq structured extraction, schema-validated and
> audited), and can reply to reporters: automatic acknowledgements for genuine reports and
> admin-triggered resolution notifications, via short multilingual templates (no extra AI
> cost). New reports are matched to existing issues by a conservative two-stage duplicate
> detector (cheap lexical prefilter, AI judgment only in the uncertain band); a confident
> match links the report to the existing issue instead of creating a duplicate. A web admin
> dashboard (Next.js + TypeScript + Tailwind, session-auth with roles) provides overview
> metrics, issue search/filter/assign/status/resolve, internal notes, team management,
> analytics, and settings — all from real database data.

An AI-powered **issue management** system for WhatsApp — not a chatbot. People report problems
in private chats or monitored groups; the system ingests the messages, extracts structured issue
data, groups related reports, tracks each issue through resolution, and gives admins a web
dashboard for assignment, follow-up, and accountability.

## Why this is not "just a chatbot"

Ordinary WhatsApp chatbots answer questions. This system solves a different, bigger problem:
**turning scattered WhatsApp complaints into a tracked, accountable, and actually-fixed
operation.** Where a chatbot ends its job by replying, this system begins its job.

### The real-world problem

Every day, organizations (civic bodies, utilities, housing societies, universities, support
teams) receive dozens or hundreds of problem reports through WhatsApp groups and private
chats. Without a system, those reports:

- **get lost** — buried under greetings, memes, and normal conversation;
- **get duplicated** — ten people report the same broken pipe in ten different wordings;
- **have no owner** — nobody is accountable for responding or resolving;
- **have no memory** — nothing records when it was reported, when an admin acted, or when it
  was actually fixed;
- **have no visibility** — leadership cannot see how many problems are open, overdue, or
  repeated.

### What this system does about it

- **It separates signal from noise.** A noise filter drops greetings and casual chat before
  any AI cost, so only genuine reports reach the issue engine.
- **It understands the report.** AI extracts what is broken, how urgent it is, which category
  it belongs to, and what information is missing — in Bangla, Banglish, or English.
- **It de-duplicates automatically.** The same problem reported by different people, with
  different wording, is linked to one issue instead of creating duplicates.
- **It makes issues trackable and accountable.** Every issue has an owner, a status, an SLA
  clock, an activity timeline, and an audit trail. Nothing is silently forgotten.
- **It closes the loop with the reporter.** Genuine reports get an automatic acknowledgement;
  reporters are notified when their issue is resolved; admins can privately message them for
  missing details; images are kept as evidence.
- **It gives leadership real visibility.** A web dashboard shows live metrics — open, overdue,
  and resolved issues, categories, SLA compliance, admin workload — all from real data, never
  fabricated.

## Features

### 1. How this system helps you (plain language)

- **Report on WhatsApp, nothing else to install.** A resident reports a problem by simply
  typing it in a monitored group or a private chat with the system number — no app, no form,
  no training needed.
- **The system actually understands the problem.** It reads Bangla, Banglish, and English
  messages and works out what is broken, how urgent it is, and which category it belongs to —
  not just matching keywords.
- **The same problem is grouped automatically.** If three people report the same broken water
  pipe with different wording, the system recognizes they are the same issue and links them
  together instead of creating three confusing duplicates.
- **Nothing gets lost.** Every message is saved in the database before it is processed, so
  restarts, crashes, or replays can never silently drop a report.
- **Reporters get a reply.** A genuine report receives an automatic acknowledgement in the
  reporter's own language, quoting their original message; when an admin marks the issue
  resolved, the reporter is notified on WhatsApp.
- **Admins see everything in one dashboard.** A web dashboard lists every issue with its
  status, urgency, category, reporter (name + WhatsApp number), original group, attached
  images, and the full conversation — no need to read WhatsApp manually.
- **Admins can talk to the reporter privately.** From the issue page, an admin can send a
  personal WhatsApp message to the reporter to ask for missing details or clarify the problem.
- **No issue gets forgotten.** An SLA engine watches every open issue: if nobody responds in
  time, it reminds the responsible admin and escalates to higher levels according to urgency.
- **Images are kept as evidence.** Photos sent with a report are stored and shown on the
  issue page, so admins can see the actual damage before resolving.
- **Less noise for admins.** The conversation view opens focused on the last 10 minutes; a
  single click reveals the complete history when needed.

### 2. Technical capabilities (for engineers)

- **Provider-agnostic ingestion** — a `WhatsAppProvider` interface with the WAHA adapter
  active (private chats + groups) and the Meta Cloud API adapter available. Webhooks are
  authenticated (HMAC-SHA512 for WAHA, HMAC-SHA256 for Meta) and persisted idempotently via
  unique `(provider, provider_message_id)` constraints.
- **AI understanding pipeline** — a deterministic noise filter drops greetings/conversation
  before any paid call; genuine messages go to a Groq-backed `AIModelProvider` that returns
  strict JSON validated against a Pydantic `ExtractionResult` schema. `is_issue`,
  `issue_title`, `problem_description`, `category`, `location`, `urgency`, `intent`,
  `confidence`, `missing_information`, `language` are stored with the raw AI response for audit.
- **Conservative duplicate detection** — a two-stage matcher: cheap Dice token overlap
  prefilter, then AI judgment only in the uncertain band. Location is never a match parameter;
  resolved/closed issues are never reused; uncertain matches create a new issue rather than
  risking a false merge. `issue_reports` rows preserve every original report.
- **Reliable background jobs** — a PostgreSQL-backed queue (no Redis/Celery) using
  `FOR UPDATE SKIP LOCKED` claiming, exponential backoff, dead-lettering, and idempotent
  handlers. Messages and their jobs commit in a single transaction.
- **Outbound notifications** — an outbox pattern with `pending / sent / failed` states,
  quoted replies (`reply_to`), short multilingual templates (no extra Groq cost), partial
  unique indexes that prevent duplicate acknowledgements/resolutions, and `fromMe` filtering so
  replies never re-enter ingestion.
- **Web admin dashboard** — Next.js 14 + TypeScript + Tailwind + shadcn/ui + Recharts.
  httpOnly cookie session auth, backend-enforced roles (`super_admin` / `admin` / `viewer`),
  CSRF protection, issue search/filter/sort/pagination, assignment, lifecycle (NEW to ASSIGNED
  to IN_PROGRESS to WAITING to RESOLVED to CLOSED), internal notes, activity timeline, team
  management, analytics, and settings.
- **SLA & follow-up engine (M4)** — deterministic, rule-based (no AI). Separate response and
  resolution SLA clocks, per-urgency policies, a derived state machine (ON_TRACK / DUE_SOON /
  BREACHED / ESCALATED / PAUSED / COMPLETED), idempotent `followup_events` with unique
  (issue, rule, event type) keys, an escalation hierarchy (assigned admin to super admin to
  optional recipient), WAITING handling, and a notification center.
- **Reporter communication (M5)** — reporter identity stored by WhatsApp JID (primary) with
  LID to real `@c.us` phone resolution, persistent conversation contexts with explicit state
  (OPEN / WAITING_FOR_REPORTER / WAITING_FOR_ADMIN / COMPLETED / EXPIRED), context-aware reply
  handling that attaches replies to the correct issue, admin DMs through the existing outbox,
  and automated follow-up with configurable limits and cooldowns — all outbound disabled by
  default.
- **Issue evidence management (M5/M6)** — media detected from group/private messages is
  downloaded through the provider abstraction and stored on disk via a swappable storage
  interface (local `data/media` now, S3-compatible later). A time-window backfill
  (`EVIDENCE_WINDOW_MINUTES`, default 10) links media sent shortly before a genuine report to
  the issue, and the conversation API returns only the last 10 minutes by default
  (`window_minutes=0` for full history).
- **Data layer** — Python 3.12 + FastAPI, PostgreSQL 16, SQLAlchemy 2 (async), Alembic
  migrations; a modular monolith with no second database and no new infrastructure.

## Architecture (overview)

- **Ingestion** — WhatsApp events arrive through a replaceable provider adapter. The M1
  prototype uses **WAHA** (a self-hosted WhatsApp-Web gateway) so private chats **and** groups
  are observable now; the official Cloud API adapter (`app/providers/meta`) remains available
  for business-verified numbers. Events are persisted idempotently before processing.
- **Pipeline** — deterministic noise rules, then AI-based extraction and classification; AI
  outputs are schema-validated and audited, and it never changes administrative state on its own.
- **Duplicate detection** — conservative, tiered (SQL filter → similarity → AI judgment only in
  uncertain bands) with a human review queue. False merges are treated as worse than duplicates.
- **Issue engine** — a state machine (NEW → ASSIGNED → IN_PROGRESS → WAITING → RESOLVED → CLOSED)
  with assignment, escalation, overdue tracking, and append-only history.
- **Dashboard** — a Next.js admin app (TypeScript + Tailwind + shadcn/ui + Recharts) for
  overview metrics, issue list/detail, assignment, status transitions, resolution, internal
  notes, team and role management, analytics, and settings.
- **Reliability** — DB-backed job retries, idempotent webhooks, notification rate limits/cooldowns,
  scheduled follow-ups, and a full audit trail.

Technology: Python 3.12 + FastAPI, PostgreSQL 16, SQLAlchemy 2, Groq API (behind an adapter),
Next.js 14 + TypeScript + Tailwind (shadcn/ui + Recharts) for the dashboard. It is a
**modular monolith** — no microservices.

## Documentation

| Document | Contents |
|---|---|
| [INSTALL.md](INSTALL.md) | Step-by-step installation and setup (Docker + manual), WhatsApp connection, first admin, tests |
| [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) | Components, data flow, integration boundaries, tech choices |
| [docs/ISSUE_LIFECYCLE.md](docs/ISSUE_LIFECYCLE.md) | Statuses, transitions, assignment, escalation, resolution/reopening |
| [docs/AI_PIPELINE.md](docs/AI_PIPELINE.md) | Message processing, extraction, classification, duplicate detection, human review |
| [docs/DATABASE_DESIGN.md](docs/DATABASE_DESIGN.md) | Entities, relationships, key fields, preservation strategy |
| [docs/MVP_ROADMAP.md](docs/MVP_ROADMAP.md) | MVP scope, phases, milestones, suggested build order |

## Repository layout

```
backend/     Python service (FastAPI) — app/, alembic/, tests/
frontend/    Next.js admin dashboard (TypeScript, Tailwind, shadcn/ui)
docs/        Architecture and design documents
scripts/     Helper scripts (e.g., devcontainer setup)
.devcontainer/  Codespaces / Dev Containers configuration
compose.yaml Local development PostgreSQL
```

## Backend (local development)

Prerequisites: Python 3.12+, Docker (for PostgreSQL), Git.

```bash
# 1. Environment: copy placeholders and adjust if needed
cp .env.example .env

# 2. Start PostgreSQL (background; data persists in the pgdata volume)
docker compose up -d db

# 3. Python environment
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

# 4. Run migrations (creates alembic_version, messages, background_jobs, message_extractions)
alembic upgrade head

# 5. Run the API (http://127.0.0.1:8000, interactive docs at /docs)
uvicorn app.main:app --reload
```

Or start everything (db + WAHA + backend + worker) in one shot:

```bash
bash scripts/start-dev.sh
```

Endpoints:

- `GET /health` — liveness (always 200 when the process is up).
- `GET /ready` — readiness (200 when the database answers `SELECT 1`, otherwise 503).
- `GET /api/v1/webhooks/whatsapp` — Meta webhook verification challenge.
- `POST /api/v1/webhooks/whatsapp` — ingest authenticated Meta webhook events.
- `POST /api/v1/webhooks/waha` — ingest authenticated WAHA webhook events (HMAC-SHA512).
- `POST /api/v1/issues/{id}/resolve` — admin-only (X-Admin-Key): mark an issue `resolved` and notify the reporter.
- `GET /api/v1/issues/{id}` — admin-only: return one issue record (verification).
- `GET /docs` — OpenAPI interactive docs.
- `/api/v1/...` — versioned API namespace for upcoming business endpoints.

Stop PostgreSQL:

```bash
docker compose down        # keeps data volume
docker compose down -v     # deletes the data volume (irreversible)
```

## WhatsApp webhook setup (M1)

The backend accepts Meta Cloud API (WhatsApp Business Platform) webhooks. Configure these
placeholders in `.env`:

- `WEBHOOK_VERIFY_TOKEN` — your own secret token; returned as `hub.challenge` during verification.
- `META_APP_SECRET` — the app secret from your Meta app; used to verify `X-Hub-Signature-256`.

In the Meta App Dashboard, point the webhook at:

```text
https://<your-host>/api/v1/webhooks/whatsapp
```

and register the **messages** field. Meta will call `GET` with `hub.mode`,
`hub.verify_token`, and `hub.challenge`; the endpoint returns the challenge only when the
token matches. Every `POST` event is verified with an HMAC-SHA256 signature over the raw body
(`X-Hub-Signature-256`) before it is trusted. Unverified requests are rejected with 403.


## WAHA webhook setup (M1 prototype)

> **Provider status:** WAHA is the active M1 ingestion channel; the Meta Cloud API adapter
> (next section) remains implemented and can be switched back for business-verified numbers.

[WAHA](https://waha.devlike.pro/) is a self-hosted WhatsApp HTTP API (unofficial, WhatsApp-Web
based) that lets the prototype ingest **private-chat and group** messages. The provider is
implemented behind the same `WhatsAppProvider` interface as Meta, so swapping gateways later
does not touch ingestion, models, or jobs.

**Important:** WAHA is an unofficial integration. Automating a WhatsApp account violates
WhatsApp's Terms of Service and carries **account-ban risk** and reliability/maintenance burden
(protocol changes break things without notice). Use a **separate test WhatsApp account** for the
prototype, and keep WhatsApp-Web sessions only in the dedicated `waha_sessions` volume.

### Start WAHA + PostgreSQL

```bash
cp .env.example .env             # fill WAHA_API_KEY and WAHA_WEBHOOK_SECRET
docker compose up -d             # starts db + waha
```

- WAHA dashboard: http://127.0.0.1:3000 (bound to localhost only).
- Set `WAHA_API_KEY`; every WAHA API call then requires `X-Api-Key`.

### Connect a WhatsApp account (QR code)

1. Open the dashboard at http://127.0.0.1:3000 or the Swagger UI (http://127.0.0.1:3000/docs).
2. Start a session named `default` and request its QR code
   (`POST /api/sessions/default/start` then `GET /api/sessions/default/qr`).
3. On the test phone: WhatsApp ` Settings ` Linked devices ` Link a device ` scan the QR.
4. The session reaches `WORKING` status; WAHA then streams `message` events to
   `http://host.docker.internal:8000/api/v1/webhooks/waha`.

The backend must be running on the host: `cd backend && uvicorn app.main:app --reload`.

### Webhook security

WAHA signs every webhook POST with **HMAC-SHA512** over the raw body when an `hmac.key` is
configured. Compose wires `WHATSAPP_HOOK_HMAC_KEY` from `WAHA_WEBHOOK_SECRET`; the backend
verifies the `X-Webhook-Hmac` header and rejects unverifiable events with 403. No
hub-style GET verification exists for WAHA (that is Meta-only).

### Real-account test (manual)

Send a text message from the test phone to the linked number (private chat) and from inside a
group the number belongs to. Both should appear in `messages` with `channel_type`
`private`/`group` and queue a `process_message` job:

```sql
SELECT provider, channel_type, sender_id, channel_id, text, processing_status
FROM messages ORDER BY received_at DESC LIMIT 20;
```

### Known limitations

- `fromMe` (your own) messages, media without caption, reactions, acks and status events are
  ignored at ingestion (only `message` events with `fromMe: false` are stored).
- WAHA retries failed webhooks itself (HTTP-level); our job queue adds database-backed retries.
- Account bans, disconnects, and WhatsApp-Web breakage are outside our control - documented in
  `docs/SYSTEM_ARCHITECTURE.md` (integration boundaries) and `docs/MVP_ROADMAP.md`.
### Ingestion flow

1. `POST` arrives; a middleware refuses payloads larger than `MAX_WEBHOOK_BYTES` (413).
2. The signature is verified; body is parsed as JSON; malformed JSON → 400.
3. The provider adapter (`app/providers/meta`) parses the payload into normalized
   `InboundMessage` records; non-message events (status updates, receipts) are ignored safely.
4. The ingestion service (`app/ingestion/service.py`) inserts each message **and** its
   `process_message` job in a **single transaction** — a message is never committed without
   its job. Duplicate `(provider, provider_message_id)` deliveries are detected before insert
   and via a unique constraint; they never create duplicate messages or jobs.
5. The endpoint returns `{"status": "received", "created": N, "duplicates": N, "skipped": N}`.

The provider is isolated behind `app/providers/base.py` (`WhatsAppProvider` + `InboundMessage`),
so a different gateway can be added later without touching ingestion, models, or jobs.

### Job lifecycle and retries

`background_jobs` is a database-backed queue (no Redis/Celery). A placeholder worker
(`python -m app.jobs.worker`) claims jobs, but real pipeline stages arrive in later milestones.

- **Claim** — `FOR UPDATE SKIP LOCKED` on PostgreSQL; a job moves `queued → running` and its
  attempt count is incremented atomically. Concurrent workers claim distinct jobs.
- **Success** — `running → done`, `locked_at` cleared.
- **Retry** — on failure the job returns to `queued` with `available_at = now + backoff`,
  where `backoff = min(base * 2^(attempt-1), max)`. `JOB_BACKOFF_BASE_SECONDS` / `JOB_BACKOFF_MAX_SECONDS`
  control the schedule.
- **Dead-letter** — after `JOB_MAX_ATTEMPTS` attempts the job becomes `failed` and is never
  reclaimed.
- The worker refuses job types it does not understand (they fail safely instead of being
  processed incorrectly).

## AI message understanding (M2.1)

The worker pipeline understands each inbound message before any issue logic exists:

1. A `process_message` job is claimed (`FOR UPDATE SKIP LOCKED`).
2. The **noise filter** (`app/ai/noise_filter.py`) drops unambiguous conversation
   (greetings, thanks, single words, emoji - English and Bangla) before any paid AI call;
   those messages get a rule-based `unrelated` extraction and are marked processed.
3. Real messages go to the **AI provider** (`app/ai/`): the `AIModelProvider` interface is
   implemented by the `GroqProvider` adapter (Groq API, OpenAI-compatible). It requests
   strict JSON and validates every response against the Pydantic `ExtractionResult` schema.
4. The validated result is stored on `message_extractions` (one per message, `message_id`
   unique) with provider, model, schema version, and the raw AI response for audit.

Extraction fields: `is_issue`, `issue_title`, `problem_description`, `category`, `location`,
`urgency`, `intent`, `confidence` (0..1), `missing_information`, `language`.

Intents: `new_issue` | `additional_information` | `unresolved` | `reported_resolved` |
`unrelated` | `unclear`. Urgency: `low` | `medium` | `high` | `critical` | `unknown`.

AI safety: the extraction is an **observation only**. The AI never creates/closes issues,
changes status, assigns, escalates, or marks anything officially resolved; those are
administrative actions for later milestones.

Environment variables (`.env`):

- `GROQ_API_KEY` - your Groq API key (required; never commit it).
- `GROQ_MODEL` - model id (default `qwen/qwen3.8-27b`).
- `GROQ_TIMEOUT_SECONDS` (default 60), `GROQ_MAX_TOKENS` (default 1024), `GROQ_RETRIES` (default 2).

Run the worker:

```bash
cd backend
python -m app.jobs.worker
```

Verify AI extraction end-to-end (message - noise filter - Groq - persisted result):

```bash
# insert a real message + job
docker compose exec db psql -U app -d app -c "INSERT INTO messages (provider, provider_message_id, channel_type, message_type, text, raw_payload, processing_status) VALUES ('waha','wamid.verify1','private','text','Main gate light is not working', '{}', 'queued');"
docker compose exec db psql -U app -d app -c "INSERT INTO background_jobs (job_type, payload, status, attempts, max_attempts) VALUES ('process_message', json_build_object('message_id', (SELECT id FROM messages WHERE provider_message_id='wamid.verify1')), 'queued', 0, 3);"

# process it
cd backend && . .venv/bin/activate 2>/dev/null
python -c "import asyncio; from app.jobs.worker import run_once; asyncio.run(run_once())"

# inspect the stored extraction
SELECT m.id, m.text, e.intent, e.is_issue, e.issue_title, e.category, e.urgency, e.confidence
FROM messages m JOIN message_extractions e ON e.message_id = m.id
WHERE m.provider_message_id = 'wamid.verify1';
```


## Outbound notifications & admin resolution

The system can reply to reporters through the same WAHA channel that ingests messages
(outbound is disabled until explicitly enabled). Replies **never go through Groq** - they are
short, predefined templates in Bangla / Banglish / English selected by the extraction
language, so enabling replies adds no AI token cost.

### Acknowledgements (automatic)

When a genuine problem report is processed and `WHATSAPP_ACK_ENABLED=true`, the worker
enqueues an `ack` outbox row plus a `send_outbound` job. The job sends a **quoted reply**
(`reply_to` = the original message id) to the same chat the report came from: the private
chat for private reports, and the group for group reports (group members are never DMed
individually).

Only confident, issue-related reports (`new_issue`, `additional_information`, `unresolved`,
with `confidence >= ACK_CONFIDENCE_THRESHOLD`) are acknowledged. Greetings, unrelated or
unclear messages, failed extractions, and `reported_resolved` status reports are not
acknowledged. A `new_issue` report also creates a persistent `issues` record
(`ISS-xxxx`, linked to the original message) and its acknowledgement carries the issue
reference.

### Resolution notifications (admin-triggered only)

`POST /api/v1/issues/{id}/resolve` - authenticated with the `X-Admin-Key` header matching
`ADMIN_API_KEY` - is the only way to move an issue to `resolved`. It writes an
`issue_status_events` audit row and, when `WHATSAPP_RESOLUTION_NOTIFY_ENABLED=true`, queues a
`resolution` outbox message to the issue's original reporting channel.

The AI never resolves issues: a reporter's `reported_resolved` message is only an
observation and never triggers a resolution notification. A second resolve call is a no-op and
never sends a duplicate notification.

### Reliability & duplicate prevention

- Outbound rows live in `outbound_messages` with `pending / sent / failed` status.
- Partial unique indexes prevent a second `ack` per message and a second `resolution` per
  issue, so webhook replays, worker retries, and repeated resolve calls cannot double-send.
- Delivery is retried by the `send_outbound` job with the usual exponential backoff;
  permanent failures dead-letter the job and mark the outbound row `failed` with the error.
- Outbound messages (`fromMe`) are ignored by ingestion (`app/providers/waha/parser.py`), so
  replies never re-enter the pipeline as new reports.

### Enabling real replies

```bash
# .env
WHATSAPP_ACK_ENABLED=true
WHATSAPP_RESOLUTION_NOTIFY_ENABLED=true
ADMIN_API_KEY=<your-admin-key>   # any long random string
```

Restart the backend and the worker; outbound sends reuse the existing `WAHA_API_KEY`. Check
`outbound_messages` for status and delivery errors:

```sql
SELECT id, kind, status, reply_to, channel_id, text, error_info
FROM outbound_messages ORDER BY id DESC LIMIT 20;
```

## Duplicate detection (M2.2)

When a processed report has intent `new_issue`, `additional_information`, or `unresolved`
(see `app/dedup/rules.py`), the worker runs a conservative two-stage matcher
(`app/dedup/matcher.py`) before persisting the extraction:

1. **Cheap lexical stage** - Dice token overlap between the report text (extracted title +
   description) and open issues (status `new`/`assigned`/`in_progress`/`waiting`). A
   near-exact match (score >= `DEDUP_EXACT_TITLE_MIN_SCORE`, default 0.8) links the report
   immediately with no AI call.
2. **AI judgment** - otherwise the Groq provider judges the top candidate set in one
   structured call. The report is linked only when **exactly one** candidate is judged a
   duplicate with confidence >= `DEDUP_MIN_CONFIDENCE` (default 0.8). Zero, low, uncertain,
   or multiple confident matches all create a **new** issue instead.

Design rules:

- **Location is not a match parameter** - matching compares the meaning of the reported
  problem, never location-based logic.
- **Resolved/closed issues are never reused** - a new report about the same problem after
  resolution creates a new issue.
- **Originals are never merged away** - a linked report keeps its own message, extraction,
  and reporter; `issue_reports` rows track every report under an issue, preserving the
  original records untouched.
- **Bangla/Banglish/English** - when lexical overlap is zero (different scripts), the
  matcher still asks the judge over the most recently updated open issues.
- **False merges are worse than duplicates** - any uncertainty creates a new issue rather
  than risking an incorrect merge.

Configuration (placeholders in `.env.example`): `DEDUP_ENABLED`, `DEDUP_PREFILTER_MIN_SCORE`,
`DEDUP_EXACT_TITLE_MIN_SCORE`, `DEDUP_MAX_CANDIDATES`, `DEDUP_MIN_CONFIDENCE`.

## Web admin dashboard (M3)

A web dashboard for administrators to monitor, assign, track, and resolve issues reported
through WhatsApp. It is a separate Next.js app that talks only to the FastAPI admin API.

Pages: `/login`, `/dashboard` (metrics + charts + recent activity), `/issues` (search, filters,
sort, pagination), `/issues/[id]` (reports, timeline, assignment, status, resolve/reopen,
internal notes), `/team` (super admin), `/analytics`, `/settings`.

### Authentication & roles

- Login sets an **httpOnly session cookie** (`admin_session`, SHA-256 of an opaque token stored
  server-side; 12h by default, `ADMIN_SESSION_MAX_HOURS`).
- Passwords are stored as **bcrypt** hashes only; never plaintext.
- Roles, enforced server-side on every admin route: `super_admin` (everything), `admin`
  (manage issues: assign, status, resolve, note), `viewer` (read-only).
- Cross-site state changes are blocked by SameSite=Lax plus an Origin check on mutating routes.
- The legacy `X-Admin-Key` endpoints (`/api/v1/issues/...`) remain for scripted access; the
  dashboard never exposes `ADMIN_API_KEY` to the browser.

### Create the first administrator

```bash
cd backend
ADMIN_BOOTSTRAP_PASSWORD="<strong password>" python -m app.cli.create_admin \
  --email admin@example.com --role super_admin
# or: python -m app.cli.create_admin --email admin@example.com --password "<strong password>"
```

Add more admins from the dashboard Team page (super admin only).

### Run the dashboard (local dev)

The dashboard proxies `/api/*` to the backend server-side, so the browser only talks to
`http://localhost:3001` and the backend session cookie works with no CORS configuration.

```bash
# 1. backend (see "Backend (local development)")
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000   # or via scripts/start-dev.sh

# 2. dashboard
cd frontend
cp .env.example .env        # optional: BACKEND_INTERNAL_URL (default http://localhost:8000)
npm install
npm run dev                 # http://localhost:3001 -> /login
```

### Run the dashboard with Docker Compose

`docker compose up -d` still starts only PostgreSQL + WAHA (unchanged workflow). To also run the
backend and dashboard as containers:

```bash
docker compose --profile app up -d --build
# dashboard: http://127.0.0.1:3001   backend API: http://127.0.0.1:8000
```

With the containerized backend, point WAHA webhooks at the service:
`WAHA_WEBHOOK_URL=http://backend:8000/api/v1/webhooks/waha` in `.env`.

### Dashboard tests, lint, build

```bash
cd frontend
npm run lint
npm run build

cd ../backend
.venv/bin/python -m pytest tests/test_admin_auth.py tests/test_admin_permissions.py \
  tests/test_admin_issues.py tests/test_admin_analytics.py -q
```

## SLA & follow-up engine (M4)

A deterministic, rule-based engine (no AI) keeps reported issues from being forgotten.

### Response vs resolution SLA

- **Response SLA** starts when an issue is created and is fulfilled by the first
  qualifying admin action (assigning the issue or moving it to IN_PROGRESS).
  Once fulfilled it never restarts on reassignment.
- **Resolution SLA** starts when the issue is created and stays active until the
  issue is RESOLVED. Resolution timestamps are stored per cycle; reopening an
  issue preserves the previous cycle and starts a new one.

### Default per-urgency policies (minutes, seeded by migration 0006)

| Urgency | Response | Resolution | First reminder | First escalation | Repeat escalation |
|---|---|---|---|---|---|
| critical | 15 | 240 | 15 | 30 | 30 |
| high | 60 | 480 | 60 | 120 | 120 |
| medium | 360 | 2880 | 360 | 720 | 720 |
| low | 1440 | 10080 | 1440 | 2880 | 1440 |
| unknown | 360 | 2880 | 360 | 720 | 720 |

Timings are editable only by super admins in the dashboard
(`Settings -> SLA & follow-up`). The escalation hierarchy is:
Level 1 assigned admin -> Level 2 super admin -> Level 3 optional configured
recipient (`SLA_ESCALATION_RECIPIENT_EMAIL`); if level 3 is unconfigured the
attempt is recorded as `UNCONFIGURED` in the dashboard notification center.

### Follow-up worker

The existing background worker runs a periodic SLA evaluation pass
(`SLA_EVAL_INTERVAL_SECONDS`, default 60 s). The pass:

1. Loads active (`new`/`assigned`/`in_progress`/`waiting`) issues.
2. Derives each issue's SLA state (ON_TRACK / DUE_SOON / BREACHED / ESCALATED /
   PAUSED / COMPLETED) from stored timestamps - never from a stale status field.
3. Creates reminders and escalations when due (idempotent - `followup_events`
   carry a unique (issue_id, rule_id, event_type, escalated_at / due window)
   key, so repeated passes never duplicate notifications).
4. Records follow-up history and queues dashboard notifications.

WAITING issues get dedicated waiting reminders; escalation timers are paused
during WAITING (`SLA_PAUSE_ESCALATION_ON_WAITING=true`) while the resolution
clock keeps running.

### Dashboard

- `/sla` - SLA overview cards, filterable issue list with deadlines, remaining /
  overdue time and escalation level.
- `/notifications` - notification center (reminders, breaches, escalations,
  delivery failures, unconfigured recipients). Mark single or all as read.
- Issue details page shows an SLA card (state, deadlines, escalation, waiting
  reason, resolution cycle, follow-up event count).
- `/analytics` - average first response, SLA compliance, breaches, escalations,
  overdue by priority/category, admin workload, notification stats.
- `/settings` - SLA policy editor (super admin only).

### Environment variables

See `.env.example` for `SLA_*` placeholders. WhatsApp SLA notifications are
disabled by default (`SLA_WHATSAPP_NOTIFICATIONS_ENABLED=false`) and only ever
go to the configured escalation recipient - never to arbitrary chats.

## Testing

Run the suite with SQLite by default (no database needed):

```bash
cd backend
pytest
```

To run the full suite against PostgreSQL — including the `FOR UPDATE SKIP LOCKED` concurrency
test — start the db and set `TEST_DATABASE_URL`:

```bash
docker compose up -d db
cd backend
$env:TEST_DATABASE_URL = "postgresql+asyncpg://app:app@localhost:5432/app"   # PowerShell
# export TEST_DATABASE_URL=postgresql+asyncpg://app:app@localhost:5432/app   # bash
pytest
```

Migrations against the dev database:

```bash
cd backend
alembic upgrade head   # apply
alembic downgrade -1   # revert the latest revision
```

## Environment variables

Copy `.env.example` to `.env` and fill in the placeholders. Never commit real secrets or API
keys. Webhook/job settings are documented inline in `.env.example`.

## Getting started with GitHub Codespaces

1. Open this repository in Codespaces: `Code → Codespaces → Create codespace on main`.
2. The devcontainer provisions Python 3.12, Node.js LTS, Git, GitHub CLI, and Docker, then runs
   `scripts/setup-devcontainer.sh`.
3. Run `docker compose up -d db`, then
   `cd backend && pip install -r requirements.txt -r requirements-dev.txt && alembic upgrade head && uvicorn app.main:app --reload`.

## Agent guidance

`AGENTS.md` contains project-level instructions for Codex sessions and other coding agents.

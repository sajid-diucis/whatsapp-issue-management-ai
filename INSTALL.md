# Installation & Setup Guide

This guide explains how to install and run the **WhatsApp Issue Management AI** system on your
own machine. You can run it two ways:

- **Option A — Docker Compose (recommended, easiest):** one command starts PostgreSQL, WAHA,
  the FastAPI backend, and the admin dashboard in containers.
- **Option B — Manual / local development:** run the backend and dashboard directly on your
  machine for faster iteration.

Both options need the same prerequisites and configuration.

---

## 1. Prerequisites

| Tool | Version | Purpose |
|---|---|---|
| Git | any recent | clone the repository |
| Docker + Docker Compose | Docker 24+ / Compose v2 | run PostgreSQL, WAHA, and optional containers |
| Python | 3.12+ | backend (manual option) |
| Node.js | 20+ (LTS) | frontend dashboard (manual option) |
| A spare WhatsApp number | any | linked to WAHA via QR (see Section 5) |
| A Groq API key | free tier available | AI message understanding |

> **Important:** Automating a WhatsApp account via WAHA is an *unofficial* use of WhatsApp Web
> and violates WhatsApp's Terms of Service. Use a **separate test number**, never your personal
> or business-critical number, and accept the account-ban risk.

---

## 2. Clone and configure

```bash
git clone https://github.com/sajid-diucis/whatsapp-issue-management-ai.git
cd whatsapp-issue-management-ai

# Create your environment file from the template
cp .env.example .env
```

Open `.env` and fill in at least:

```dotenv
# Database (compose defaults match these; only change if you know what you are doing)
POSTGRES_USER=app
POSTGRES_PASSWORD=app
POSTGRES_DB=app

# Groq AI (required for message understanding)
GROQ_API_KEY=your-groq-api-key

# WAHA (WhatsApp gateway) - you will set these in Section 5
WAHA_API_KEY=your-random-long-api-key
WAHA_WEBHOOK_SECRET=your-random-webhook-secret
```

Generate the two secrets with any random string generator, e.g.:

```bash
openssl rand -hex 32   # run twice, use one for WAHA_API_KEY and one for WAHA_WEBHOOK_SECRET
```

Never commit the real `.env` file — it is git-ignored.

---

## 3. Option A — Docker Compose (recommended)

```bash
# Start everything: PostgreSQL + WAHA + backend + dashboard
docker compose --profile app up -d --build

# Check status
docker compose ps
```

Services and ports:

| Service | URL |
|---|---|
| Admin dashboard | http://127.0.0.1:3001 |
| Backend API (FastAPI) | http://127.0.0.1:8000 (docs at /docs) |
| WAHA dashboard | http://127.0.0.1:3000 |
| PostgreSQL | 127.0.0.1:5432 (no public exposure) |

Migrations run automatically inside the backend container on startup. To stop:

```bash
docker compose --profile app down      # keeps your data
docker compose --profile app down -v   # DELETES all data (irreversible)
```

> If you only need the backend plus a host-installed frontend, start just the data layer:
> `docker compose up -d` (PostgreSQL + WAHA), then follow Option B for the backend and frontend.

---

## 4. Option B — Manual / local development

### 4.1 Start the data layer (PostgreSQL + WAHA)

```bash
docker compose up -d
```

### 4.2 Backend

```bash
cd backend

# Create and activate a virtual environment
python -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows:
# .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt -r requirements-dev.txt

# Apply database migrations
alembic upgrade head

# Start the API
uvicorn app.main:app --reload        # http://127.0.0.1:8000
```

In a **second terminal**, start the background worker (this processes messages, AI
extraction, notifications, and SLA follow-ups):

```bash
cd backend
source .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m app.jobs.worker
```

### 4.3 Frontend dashboard

In a **third terminal**:

```bash
cd frontend
npm install

# Development server with hot reload
npm run dev                          # http://127.0.0.1:3001
```

For a production-style build instead of the dev server:

```bash
npm run build
npm run start -- -p 3001
```

Frontend configuration (defaults work for local dev):

```dotenv
# frontend/.env (optional)
BACKEND_INTERNAL_URL=http://localhost:8000
```

---

## 5. Connect a WhatsApp number (WAHA)

1. Open the WAHA dashboard: http://127.0.0.1:3000.
2. Create a session named `default` (this must match `WAHA_SESSION` in `.env`).
3. Start the session and display its QR code.
4. On the test phone: WhatsApp → Settings → Linked devices → Link a device → scan the QR.
5. Wait until the session reaches `WORKING` status.
6. WAHA now streams inbound messages to the backend webhook
   (`http://127.0.0.1:8000/api/v1/webhooks/waha`). Check the backend log to confirm
   `POST /api/v1/webhooks/waha 200`.

Sanity-check that messages are arriving:

```bash
docker compose exec db psql -U app -d app -c \
  "SELECT id, channel_type, sender_id, left(text,50) FROM messages ORDER BY id DESC LIMIT 5;"
```

---

## 6. Create the first administrator

The dashboard has no default credentials. Create the first admin (role `super_admin`) from the
backend directory:

```bash
cd backend
source .venv/bin/activate            # Windows: .venv\Scripts\activate

python -m app.cli.create_admin \
  --email you@example.com \
  --password 'a-strong-password-123' \
  --name "Your Name" \
  --role super_admin
```

The password is never logged. You can also set it via the `ADMIN_BOOTSTRAP_PASSWORD`
environment variable and omit `--password`.

Then log in at http://127.0.0.1:3001.

> A guest (read-only) login can be enabled with `GUEST_LOGIN_ENABLED=true` in `.env` — useful
> for demos, never for production.

---

## 7. Enable real WhatsApp replies (optional)

Outbound messaging is **disabled by default**. To turn on automatic acknowledgements and
resolution notifications:

```dotenv
# .env
WHATSAPP_ACK_ENABLED=true
WHATSAPP_RESOLUTION_NOTIFY_ENABLED=true
```

Restart the backend and worker. Replies use the same WAHA session and never go through the AI
model (short, predefined multilingual templates). Outbound rows and delivery errors are visible
in the `outbound_messages` table:

```bash
docker compose exec db psql -U app -d app -c \
  "SELECT id, kind, status, reply_to, left(text,50), error_info FROM outbound_messages ORDER BY id DESC LIMIT 10;"
```

---

## 8. Running tests

```bash
# Backend tests (SQLite by default, no external services needed)
cd backend
pytest -q

# Backend tests against PostgreSQL (optional, includes concurrency tests)
docker compose up -d db
# macOS / Linux:
# export TEST_DATABASE_URL=postgresql+asyncpg://app:app@localhost:5432/app
# PowerShell:
# $env:TEST_DATABASE_URL = "postgresql+asyncpg://app:app@localhost:5432/app"
pytest -q

# Frontend checks
cd ../frontend
npm run lint
npm run build
```

---

## 9. First-run checklist

- [ ] `.env` exists and contains `GROQ_API_KEY`, `WAHA_API_KEY`, `WAHA_WEBHOOK_SECRET`
- [ ] PostgreSQL is running (`docker compose ps`) and `alembic upgrade head` succeeded
- [ ] WAHA session `default` is `WORKING` (QR scanned with a test number)
- [ ] Backend responds: `curl http://127.0.0.1:8000/ready` → `200`
- [ ] Worker is running (`python -m app.jobs.worker`)
- [ ] Admin account created and dashboard login works
- [ ] Send a test message from the group/private chat → it appears in `messages`

---

## 10. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `/ready` returns 503 | PostgreSQL not reachable; check `docker compose ps` and `DATABASE_URL` |
| Webhook returns 403 | `WAHA_WEBHOOK_SECRET` mismatch between `.env` and the waha container; restart compose |
| No messages arrive | WAHA session not `WORKING`, or webhook URL/port wrong; verify QR + backend log |
| Dashboard login fails | Admin not created yet (Section 6), or account disabled |
| Groq extraction not running | `GROQ_API_KEY` missing/empty, or worker not running |
| Worker errors | check `backend/.run/worker.log` (Option B) or `docker compose logs worker` |
| Port already in use | change ports in `compose.yaml` / run commands |

For architecture details see `docs/SYSTEM_ARCHITECTURE.md`; for the full endpoint list see the
backend OpenAPI docs at http://127.0.0.1:8000/docs.
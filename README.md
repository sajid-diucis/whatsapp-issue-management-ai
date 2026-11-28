# WhatsApp Issue Management AI

> **Status: repository scaffold only.** This repository is prepared for GitHub Codespaces development. No application code or AI functionality exists yet.

An AI-powered issue management system for WhatsApp, planned as:

- `backend/` — Python service (WhatsApp integration + AI)
- `frontend/` — Web client (React)

## Repository layout

```
backend/    Python service (future)
frontend/   Web client (future)
docs/       Documentation (future)
scripts/    Helper scripts (e.g. devcontainer setup)
.devcontainer/  Codespaces / Dev Containers configuration
```

## Getting started with GitHub Codespaces

1. Open this repository in Codespaces: `Code` -> `Codespaces` -> `Create codespace on main`.
2. The devcontainer automatically provisions Python 3.12, Node.js LTS, Git, GitHub CLI, Docker, and the recommended VS Code extensions.
3. `bash scripts/setup-devcontainer.sh` runs automatically on creation and prints an environment summary.

## Local prerequisites

- Git
- Python 3.12+
- Node.js LTS
- GitHub CLI (`gh`)
- Docker (optional, for later container-based development)

## Environment variables

Copy `.env.example` to `.env` and fill in the placeholders. Never commit real secrets or API keys.

## Agent guidance

`AGENTS.md` contains project-level instructions for Codex sessions and other coding agents.
#!/usr/bin/env bash
# Dev container setup: verifies tooling and prepares the environment.
# Runs automatically on Codespaces creation (see .devcontainer/devcontainer.json).
set -u

echo "==> Preparing dev container environment"

echo "==> Upgrading pip (best effort)"
if command -v python3 >/dev/null 2>&1; then
  python3 -m pip install --upgrade pip || echo "(pip upgrade skipped)"
else
  echo "(python3 not found)"
fi

echo "==> Environment summary"
printf "Python : "; python3 --version 2>&1 || true
printf "pip    : "; python3 -m pip --version 2>&1 || true
printf "Node   : "; node --version 2>&1 || true
printf "npm    : "; npm --version 2>&1 || true
printf "Git    : "; git --version 2>&1 || true
printf "gh     : "; gh --version 2>&1 | head -n 1 || true
printf "Docker : "; docker --version 2>&1 || true

echo "==> Dev container ready."
#!/usr/bin/env bash
# Development container setup: verifies tooling and prepares the environment.
# Runs automatically on Codespaces creation (see .devcontainer/devcontainer.json).
set -euo pipefail

echo "==> Upgrading pip"
python3 -m pip install --upgrade pip

echo "==> Environment summary"
printf "Python : "; python3 --version
printf "pip    : "; python3 -m pip --version
printf "Node   : "; node --version
printf "npm    : "; npm --version
printf "Git    : "; git --version
printf "gh     : "; gh --version | head -n 1 || true
printf "Docker : "; docker --version || true

echo "==> Devcontainer ready."
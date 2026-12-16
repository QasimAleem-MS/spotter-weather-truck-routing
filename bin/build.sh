#!/usr/bin/env bash
# Build step for buildpack-style hosts (Heroku, Render native Python, etc.)
# that use the Procfile instead of the Dockerfile.
set -euo pipefail
cd "$(dirname "$0")/.."
pip install -r requirements.txt
(cd frontend && npm ci --no-audit --no-fund && npm run build)

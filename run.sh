#!/usr/bin/env bash
# ClinicBot — run locally (free tiers only).
set -e
cd "$(dirname "$0")"
[ -d venv ] || python3 -m venv venv
./venv/bin/pip install -q -r requirements.txt
cp -n .env.example .env 2>/dev/null || true
echo "Edit .env, then the server starts at http://localhost:8000"
./venv/bin/python -m app.seed
exec ./venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000

#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
echo "Iniciando N.A.N em http://127.0.0.1:8765"
exec uv run uvicorn backend.app:app --host 127.0.0.1 --port 8765

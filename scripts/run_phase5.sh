#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

case "${1:-api}" in
  api)
    exec uvicorn app.api.main:app --host "${VERITY_API_HOST:-127.0.0.1}" --port "${VERITY_API_PORT:-8000}"
    ;;
  ui)
    exec streamlit run app/web/streamlit_app.py --server.address "${VERITY_UI_HOST:-127.0.0.1}" --server.port "${VERITY_UI_PORT:-8501}"
    ;;
  *)
    echo "Usage: $0 [api|ui]" >&2
    exit 2
    ;;
esac

#!/usr/bin/env bash
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${BACKEND_DIR}/.venv/bin/python"
PORT="${PORT:-8000}"
FIXED_URL="https://fedora.tail655576.ts.net"

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Error: No se encontró el entorno virtual en $PYTHON_BIN"
  exit 1
fi

echo ""
echo "=================================================================="
echo "  Report Seeker Backend (Tailscale Funnel — URL Fija)"
echo "=================================================================="
echo "  URL para la App Móvil : ${FIXED_URL}/api/v1"
echo "  Portal Web            : ${FIXED_URL}/auth/portal/"
echo "  Django Admin          : ${FIXED_URL}/admin/"
echo "  Health Check          : ${FIXED_URL}/api/v1/health/"
echo "=================================================================="
echo "  Presiona Ctrl+C para detener el servidor."
echo ""

exec "$PYTHON_BIN" "${BACKEND_DIR}/manage.py" runserver "127.0.0.1:${PORT}"

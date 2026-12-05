#!/usr/bin/env bash
set -euo pipefail

PORT="${PORT:-8000}"
PID_FILE="/tmp/report_seeker_backend.pid"
OLLAMA_PID_FILE="/tmp/report_seeker_ollama.pid"

detect_mysql_service() {
  for svc in mysqld mysql mariadb; do
    if systemctl list-unit-files "${svc}.service" --no-legend 2>/dev/null | grep -q "^${svc}\.service"; then
      echo "$svc"
      return 0
    fi
  done
  return 1
}

echo "==> Apagando servicios de Report Seeker..."

# 1. Detener Backend Django
STOPPED_DJANGO=0
if [[ -f "$PID_FILE" ]]; then
  DJANGO_PID="$(cat "$PID_FILE")"
  if kill -0 "$DJANGO_PID" 2>/dev/null; then
    echo " -> Deteniendo servidor Django (PID ${DJANGO_PID})..."
    kill "$DJANGO_PID" 2>/dev/null || true
    for _ in {1..10}; do
      if ! kill -0 "$DJANGO_PID" 2>/dev/null; then
        break
      fi
      sleep 0.5
    done
    if kill -0 "$DJANGO_PID" 2>/dev/null; then
      kill -9 "$DJANGO_PID" 2>/dev/null || true
    fi
    STOPPED_DJANGO=1
  fi
  rm -f "$PID_FILE"
fi

if pkill -f "manage.py runserver.*:${PORT}" 2>/dev/null; then
  STOPPED_DJANGO=1
fi

if [[ "$STOPPED_DJANGO" -eq 1 ]]; then
  echo " -> Servidor Django detenido."
else
  echo " -> Servidor Django ya estaba detenido."
fi

# 2. Desactivar Tailscale Funnel y detener tailscaled
if command -v tailscale >/dev/null 2>&1; then
  if systemctl is-active --quiet tailscaled 2>/dev/null; then
    echo " -> Cerrando Tailscale Funnel..."
    sudo tailscale funnel reset >/dev/null 2>&1 || true
    echo " -> Deteniendo tailscaled..."
    sudo systemctl stop tailscaled
  else
    echo " -> tailscaled ya estaba detenido."
  fi
fi

# 3. Detener MySQL
if MYSQL_SVC="$(detect_mysql_service)"; then
  if systemctl is-active --quiet "$MYSQL_SVC" 2>/dev/null; then
    echo " -> Deteniendo ${MYSQL_SVC}..."
    sudo systemctl stop "$MYSQL_SVC"
  else
    echo " -> ${MYSQL_SVC} ya estaba detenido."
  fi
fi

# 4. Detener Ollama
if [[ -f "$OLLAMA_PID_FILE" ]]; then
  OLLAMA_PID="$(cat "$OLLAMA_PID_FILE")"
  if kill -0 "$OLLAMA_PID" 2>/dev/null; then
    echo " -> Deteniendo ollama serve (PID ${OLLAMA_PID})..."
    kill "$OLLAMA_PID" 2>/dev/null || true
  fi
  rm -f "$OLLAMA_PID_FILE"
elif systemctl list-unit-files "ollama.service" --no-legend 2>/dev/null | grep -q "^ollama\.service"; then
  if systemctl is-active --quiet ollama 2>/dev/null; then
    echo " -> Deteniendo servicio ollama..."
    sudo systemctl stop ollama
  else
    echo " -> ollama ya estaba detenido."
  fi
fi

echo ""
echo "=================================================================="
echo "  Todos los servicios han sido apagados."
echo "=================================================================="

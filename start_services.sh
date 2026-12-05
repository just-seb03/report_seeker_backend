#!/usr/bin/env bash
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${BACKEND_DIR}/.venv/bin/python"
PORT="${PORT:-8000}"
FIXED_URL="https://fedora.tail655576.ts.net"
PID_FILE="/tmp/report_seeker_backend.pid"
LOG_FILE="/tmp/report_seeker_backend.log"
OLLAMA_PID_FILE="/tmp/report_seeker_ollama.pid"
OLLAMA_LOG_FILE="/tmp/report_seeker_ollama.log"

detect_mysql_service() {
  for svc in mysqld mysql mariadb; do
    if systemctl list-unit-files "${svc}.service" --no-legend 2>/dev/null | grep -q "^${svc}\.service"; then
      echo "$svc"
      return 0
    fi
  done
  return 1
}

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Error: No se encontró el entorno virtual en $PYTHON_BIN"
  exit 1
fi

echo "==> Iniciando servicios de Report Seeker..."

# 1. Base de datos MySQL
if MYSQL_SVC="$(detect_mysql_service)"; then
  if systemctl is-active --quiet "$MYSQL_SVC" 2>/dev/null; then
    echo " -> ${MYSQL_SVC} ya está activo."
  else
    echo " -> Iniciando ${MYSQL_SVC}..."
    sudo systemctl start "$MYSQL_SVC"
  fi
else
  echo "Error: No se encontró el servicio mysqld/mysql/mariadb instalado."
  exit 1
fi

# Verificar conexión de Django a MySQL antes de levantar el servidor
if ! "$PYTHON_BIN" "${BACKEND_DIR}/manage.py" check --database default >/dev/null 2>&1; then
  echo "Error: Django no pudo conectarse a la base de datos configurada en .env."
  exit 1
fi

# 2. Tailscale y Tailscale Funnel
if ! command -v tailscale >/dev/null 2>&1; then
  echo "Error: Tailscale no está instalado."
  exit 1
fi

if systemctl is-active --quiet tailscaled 2>/dev/null; then
  echo " -> tailscaled ya está activo."
else
  echo " -> Iniciando tailscaled..."
  sudo systemctl start tailscaled
fi

TS_INFO="$("$PYTHON_BIN" - <<'PY'
import json, subprocess
try:
    raw = subprocess.check_output(["tailscale", "status", "--json"], text=True, stderr=subprocess.DEVNULL)
    data = json.loads(raw)
    self_node = data.get("Self") or {}
    state = data.get("BackendState", "")
    online = "1" if self_node.get("Online") else "0"
    dns = (self_node.get("DNSName") or "").rstrip(".")
    print(f"{state}|{online}|{dns}")
except Exception:
    print("Unknown|0|")
PY
)"

IFS='|' read -r TS_STATE TS_ONLINE TS_DNS <<<"$TS_INFO"

if [[ "$TS_STATE" != "Running" ]]; then
  echo " -> Tailscale no está autenticado (estado: ${TS_STATE}). Ejecutando 'sudo tailscale up'..."
  sudo tailscale up
elif [[ "$TS_ONLINE" != "1" ]]; then
  echo " -> ADVERTENCIA: Tailscale está en estado 'offline' (nodo no conectado al servidor de coordinación)."
  echo "    Si el enlace público no responde, ejecuta: sudo tailscale logout && sudo tailscale up"
fi

if [[ -n "$TS_DNS" ]]; then
  PUBLIC_URL="https://${TS_DNS}"
else
  PUBLIC_URL="$FIXED_URL"
fi

echo " -> Activando Tailscale Funnel en 127.0.0.1:${PORT}..."
if ! sudo tailscale funnel --bg "${PORT}"; then
  echo " -> ADVERTENCIA: No se pudo activar Tailscale Funnel automáticamente."
fi

# 3. Ollama (IA Multimodal local)
if command -v ollama >/dev/null 2>&1; then
  if curl -fsS "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
    echo " -> Ollama ya está activo en 127.0.0.1:11434."
  elif systemctl list-unit-files "ollama.service" --no-legend 2>/dev/null | grep -q "^ollama\.service"; then
    echo " -> Iniciando servicio ollama..."
    sudo systemctl start ollama
  else
    echo " -> Iniciando 'ollama serve' en segundo plano..."
    nohup ollama serve >"$OLLAMA_LOG_FILE" 2>&1 &
    echo "$!" >"$OLLAMA_PID_FILE"
  fi
else
  echo " -> ADVERTENCIA: Ollama no está instalado; el análisis IA no estará disponible."
fi

# 4. Backend Django
if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo " -> El servidor Django ya está corriendo (PID $(cat "$PID_FILE"))."
else
  rm -f "$PID_FILE"
  echo " -> Iniciando servidor Django en 127.0.0.1:${PORT}..."
  nohup "$PYTHON_BIN" "${BACKEND_DIR}/manage.py" runserver "127.0.0.1:${PORT}" \
    >"$LOG_FILE" 2>&1 &
  DJANGO_PID=$!
  echo "$DJANGO_PID" >"$PID_FILE"

  # Esperar a que Django escuche y responda el health check local
  READY=0
  for _ in {1..15}; do
    if ! kill -0 "$DJANGO_PID" 2>/dev/null; then
      break
    fi
    if curl -fsS "http://127.0.0.1:${PORT}/api/v1/health/" >/dev/null 2>&1; then
      READY=1
      break
    fi
    sleep 0.5
  done

  if [[ "$READY" -ne 1 ]]; then
    echo "Error: Django no respondió en http://127.0.0.1:${PORT}/api/v1/health/. Últimas líneas de ${LOG_FILE}:"
    tail -n 20 "$LOG_FILE" || true
    kill "$DJANGO_PID" 2>/dev/null || true
    rm -f "$PID_FILE"
    exit 1
  fi
fi

echo ""
echo "=================================================================="
echo "  Report Seeker Backend — Servicios Activos"
echo "=================================================================="
echo "  Base de Datos (MySQL) : ${MYSQL_SVC} (activo y conectado)"
echo "  Túnel Público         : Tailscale Funnel -> 127.0.0.1:${PORT}"
echo "  URL Local             : http://127.0.0.1:${PORT}/api/v1"
echo "  URL para la App Móvil : ${PUBLIC_URL}/api/v1"
echo "  Portal Web            : ${PUBLIC_URL}/auth/portal/"
echo "  Django Admin          : ${PUBLIC_URL}/admin/"
echo "  Health Check          : ${PUBLIC_URL}/api/v1/health/"
echo "  Logs de Django        : ${LOG_FILE}"
echo "=================================================================="
echo "  Para ver logs en vivo : tail -f ${LOG_FILE}"
echo "  Para apagar todo      : ./stop_services.sh"
echo ""

#!/usr/bin/env bash
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${BACKEND_DIR}/.venv/bin/python"

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Error: No se encontró el entorno virtual en $PYTHON_BIN"
  exit 1
fi

export DB_ENGINE="${DB_ENGINE:-sqlite3}"

SUITES=(
  "reports.tests"
  "test.test_inputs"
  "test.test_outputs"
  "test.test_errors"
  "test.test_permissions_and_security"
  "test.test_load_and_stress"
)

FAILED_SUITES=()
LOAD_LOG="/tmp/report_seeker_load_test.log"
: >"$LOAD_LOG"

echo "=================================================================="
echo "  Report Seeker Backend — Ejecución de Suites de Pruebas"
echo "=================================================================="

for suite in "${SUITES[@]}"; do
  echo ""
  echo "==> Ejecutando suite: ${suite}"
  if [[ "$suite" == "test.test_load_and_stress" ]]; then
    if "$PYTHON_BIN" "${BACKEND_DIR}/manage.py" test "$suite" -v 2 2>&1 | tee "$LOAD_LOG"; then
      echo " -> [OK] ${suite}"
    else
      echo " -> [FALLÓ] ${suite}"
      FAILED_SUITES+=("$suite")
    fi
  else
    if "$PYTHON_BIN" "${BACKEND_DIR}/manage.py" test "$suite" -v 1; then
      echo " -> [OK] ${suite}"
    else
      echo " -> [FALLÓ] ${suite}"
      FAILED_SUITES+=("$suite")
    fi
  fi
done

echo ""
echo "=================================================================="
echo "  Resultado de la Prueba de Carga (test.test_load_and_stress)"
echo "=================================================================="
grep "\[LOAD_RESULT\]" "$LOAD_LOG" || echo "  (No se encontraron métricas de carga)"
echo "------------------------------------------------------------------"
echo "  Límites configurados en config/settings.py:"
grep -E "'sync_pull'|'sync_push'" "${BACKEND_DIR}/config/settings.py" || true
echo "=================================================================="

if (( ${#FAILED_SUITES[@]} > 0 )); then
  echo "  RESUMEN: Fallaron ${#FAILED_SUITES[@]} suite(s): ${FAILED_SUITES[*]}"
  exit 1
fi

echo "  RESUMEN: Todas las suites (${#SUITES[@]}/${#SUITES[@]}) pasaron correctamente."

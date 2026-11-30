#!/usr/bin/env bash
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${BACKEND_DIR}/.venv/bin/python"

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Error: No se encontró el entorno virtual en $PYTHON_BIN"
  exit 1
fi

echo "==> 1. Instalando MySQL (o MariaDB si mysql-server no está disponible)..."
if ! command -v mysqld >/dev/null 2>&1 && ! command -v mariadbd >/dev/null 2>&1; then
  if ! sudo dnf install -y mysql-server; then
    echo " -> 'mysql-server' no disponible en los repos; instalando 'mariadb-server' (compatible con MySQL)..."
    sudo dnf install -y mariadb-server
  fi
fi

MYSQL_SVC=""
for svc in mysqld mysql mariadb; do
  if systemctl list-unit-files "${svc}.service" --no-legend 2>/dev/null | grep -q "^${svc}\.service"; then
    MYSQL_SVC="$svc"
    break
  fi
done

if [[ -z "$MYSQL_SVC" ]]; then
  echo "Error: No se encontró el servicio de base de datos tras la instalación."
  exit 1
fi

echo "==> 2. Iniciando ${MYSQL_SVC} y creando la base de datos 'report_seeker_db'..."
sudo systemctl start "$MYSQL_SVC"

sudo mysql <<'SQL'
CREATE DATABASE IF NOT EXISTS report_seeker_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

ALTER USER IF EXISTS 'root'@'localhost' IDENTIFIED BY '123456';
CREATE USER IF NOT EXISTS 'root'@'127.0.0.1' IDENTIFIED BY '123456';
GRANT ALL PRIVILEGES ON *.* TO 'root'@'127.0.0.1' WITH GRANT OPTION;
FLUSH PRIVILEGES;
SQL

echo "==> 3. Instalando y verificando Tailscale..."
if ! command -v tailscale >/dev/null 2>&1; then
  curl -fsSL https://tailscale.com/install.sh | sh
fi
sudo systemctl start tailscaled
if ! tailscale status >/dev/null 2>&1; then
  sudo tailscale up
fi

echo "==> 4. Aplicando migraciones y cargando datos iniciales (seed_data --with-admin)..."
"$PYTHON_BIN" "${BACKEND_DIR}/manage.py" migrate
"$PYTHON_BIN" "${BACKEND_DIR}/manage.py" seed_data --with-admin

echo ""
echo "=================================================================="
echo "  Configuración inicial completada."
echo "  Ahora puedes usar:"
echo "    ./start_services.sh   (para encender MySQL + Tailscale + Django)"
echo "    ./stop_services.sh    (para apagar todo al terminar la demo)"
echo "=================================================================="

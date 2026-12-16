#!/bin/bash

set -euo pipefail

PROYECTO="/home/savia/SAVIA2"
PYTHON="/home/savia/venv/bin/python"

# Evitar dos ejecuciones simultáneas
exec 9>/tmp/savia_vincular_cfdi.lock

if ! flock -n 9; then
    echo "Ya existe una vinculación en ejecución."
    exit 0
fi

cd "$PROYECTO"

echo "========================================="
echo "Inicio vinculación: $(date '+%Y-%m-%d %H:%M:%S')"

"$PYTHON" manage.py vincular_cfdi

echo "Fin vinculación: $(date '+%Y-%m-%d %H:%M:%S')"
echo "========================================="

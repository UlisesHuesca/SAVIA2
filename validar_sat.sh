#!/bin/bash

set -euo pipefail

# ============================================
# SAVIA - Validación de CFDI ante el SAT
# ============================================

PROYECTO="/home/savia/SAVIA2"
PYTHON="/home/savia/venv/bin/python"
LOCK="/tmp/savia_validar_sat.lock"

# Evitar ejecuciones simultáneas
exec 9>"$LOCK"

if ! flock -n 9; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] SAT: Ya existe una validación en ejecución."
    exit 0
fi

cd "$PROYECTO"

echo "=========================================="
echo "Inicio SAT: $(date '+%Y-%m-%d %H:%M:%S')"

# Ejecutar comando Django
"$PYTHON" manage.py validar_sat "$@"

echo "Fin SAT: $(date '+%Y-%m-%d %H:%M:%S')"
echo "=========================================="

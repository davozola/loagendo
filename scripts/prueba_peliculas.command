#!/bin/bash
# Doble clic: prueba de TMDB para las fichas de cine sin descripción (14-11-2026). No cambia nada. Tarda 1-2 minutos.
cd "$(dirname "$0")/.." || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p reports/completitud
python3 scripts/prueba_peliculas.py 2>&1 | tee reports/completitud/prueba-peliculas-ultima.txt
echo; read -n 1 -s -r -p "Pulsa cualquier tecla para cerrar…"

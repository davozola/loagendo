#!/bin/bash
# Doble clic: informe de completitud + prueba de «completar ficha» sobre 200 fichas (14-11-2026). No cambia nada:
# solo lee lo publicado y las páginas de los actos, y deja el resultado en reports/completitud/. Tarda unos 5-10 minutos.
cd "$(dirname "$0")/.." || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
python3 scripts/informe_completitud.py > reports/completitud/informe-ultimo.txt 2>&1; cat reports/completitud/informe-ultimo.txt | head -12
python3 scripts/prueba_completar.py 200 2>&1 | tee reports/completitud/prueba-completar-ultima.txt
echo; read -n 1 -s -r -p "Pulsa cualquier tecla para cerrar…"

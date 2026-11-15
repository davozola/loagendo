#!/bin/bash
# 15-11-2026: una sola pasada para lo pendiente de probar en vivo. No escribe en la base.
cd "$(dirname "$0")/.."
echo "== 1 de 2 · Webs que responden 403 (Goethe-Institut, 23 Robadors)"; python3 scripts/prueba_cabeceras.py
echo; echo "== 2 de 2 · Muestra con IA de las salas sin activar (tarda unos minutos)"
python3 scripts/muestra_agendas_ia.py teatre_goya la_villarroel teatre_romea teatre_condal pangoli akademia teatre_balmes conservatori_liceu 2>&1 | tee tmp/muestra-salas-pendientes.txt
open reports/muestra_agendas_ia.html
echo; read -n 1 -s -r -p "Pulsa una tecla para cerrar"

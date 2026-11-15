#!/bin/bash
# 15-11-2026: muestra con IA de las cuatro salas de referencia nuevas. No escribe en la base.
cd "$(dirname "$0")/.."
python3 scripts/muestra_agendas_ia.py tnc museu_picasso museu_ciencies museu_tapies 2>&1 | tee tmp/muestra-salas-referencia.txt
open reports/muestra_agendas_ia.html
echo; read -n 1 -s -r -p "Pulsa una tecla para cerrar"

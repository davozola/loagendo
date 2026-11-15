#!/bin/bash
# 15-11-2026: lee ya las agendas de sala (lectores nuevos y salas recién activadas) y después publica todo
# (pruebas, commit, push, avisos y web) con scripts/publicar_hoy.command.
cd "$(dirname "$0")/.." || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
echo "Muestra de las cuatro salas de referencia nuevas (no escribe en la base)…"
python3 scripts/muestra_agendas_ia.py tnc museu_picasso museu_ciencies museu_tapies 2>&1 | tail -8 | tee tmp/muestra-salas-referencia.txt
echo
echo "Lectura de las agendas de sala (unos minutos)…"
python3 run.py --run-job agendas-ia 2>&1 | tail -c 3000 | tee tmp/activar-todo-agendas.txt
echo; echo "Reintento de las páginas que no hayan respondido…"
sleep 60; python3 run.py --run-job agendas-ia-frenadas 2>&1 | tail -c 1500 | tee -a tmp/activar-todo-agendas.txt
python3 scripts/cobertura_agendas.py > tmp/cobertura-agendas.txt 2>&1
echo; exec bash scripts/publicar_hoy.command

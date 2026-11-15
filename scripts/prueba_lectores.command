#!/bin/bash
cd "$(dirname "$0")/.." && python3 scripts/prueba_lectores.py; echo; read -n 1 -s -r -p "Pulsa una tecla para cerrar"

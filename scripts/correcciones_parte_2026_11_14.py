"""Correcciones del 14-11-2026 (radar familiar del 12-11): pasada única, reversible (classification_overrides + registro).
Para deshacer: taxonomy.set_override(conn, fuente, id, channels_add=(), note='…')."""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import taxonomy  # noqa: E402

FIXES = [
    ('guiabcn', '99400782012', ('familia',),
     'Turó amunt! (14-11-2026): la ficha de GuiaBCN dice «Espai de 0 a 3 anys amb Rodamons.»; el párrafo era corto (33 caracteres) '
     'y no entraba en la descripción (mínimo 40, corregido en src/guia_detail.py CONTENT_MIN). La categoría se queda como está.'),
]

conn = sqlite3.connect(ROOT / 'reports' / 'loagendo_v12.sqlite3', timeout=60)
for source, rid, add, note in FIXES:
    if conn.execute('SELECT 1 FROM source_records WHERE source=? AND id=?', (source, rid)).fetchone():
        taxonomy.set_override(conn, source, rid, channels_add=add, note=note); print('corregido', source, rid, '+', ', '.join(add))
    else:
        print('no encontrado', source, rid)

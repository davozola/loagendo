"""¿Nos estamos dejando actos de alguna sala? (15-11-2026, David, a raíz de CaixaForum: se leían 8 actos de 62.)

Uso (en el Mac):  python3 scripts/cobertura_agendas.py
Abre la base en modo inmutable (se puede lanzar con el motor en marcha) y enseña el repaso de src/coverage_watch.py: agendas
sin activar, páginas que no se leen enteras, salas de las que otra fuente conoce más actos y salas de referencia sin fuente
propia. El mismo repaso sale los lunes en el parte diario. Ninguna señal es concluyente por sí sola: la agenda municipal
cuenta cada sesión con su título y los directorios repiten giras.
"""
import datetime as dt
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import coverage_watch  # noqa: E402

conn = sqlite3.connect(f"file:{ROOT / 'reports' / 'loagendo_v12.sqlite3'}?immutable=1", uri=True)
data = coverage_watch.report(conn, dt.date.today())
print('\n\n'.join(coverage_watch.lines(data, limit=40)) or 'Nada que señalar.')

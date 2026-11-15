"""Muestra de lo que el paso de completar fichas ha encontrado en cualquier fuente (src/organizer_text.py, 14-11-2026).

Uso (en el Mac):  python3 scripts/muestra_completar.py [N=50]
Abre la base en modo inmutable (se puede lanzar con el motor en marcha) y enseña:
  1) cuántas fichas ha completado ya el peldaño seguro (schema.org), por fuente, y cuántas marcó como texto del local;
  2) N textos al azar de los peldaños que AÚN NO se publican (texto para compartir y párrafos bajo el título), para
     revisarlos antes de abrirlos: título de la ficha, peldaño, dirección y el principio del texto.
"""
import random
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N = int(sys.argv[1]) if len(sys.argv) > 1 else 50
conn = sqlite3.connect(f"file:{ROOT / 'reports' / 'loagendo_v12.sqlite3'}?immutable=1", uri=True)
try: shadow = conn.execute("""SELECT s.source, r.title, s.rung, s.url, s.text FROM organizer_text_shadow s
                              JOIN source_records r ON r.source=s.source AND r.id=s.id""").fetchall()
except sqlite3.DatabaseError: sys.exit('Aún no hay nada: espera a la siguiente pasada de «textos-organizador» (cada 6 horas).')
done = conn.execute("""SELECT o.source, o.status, COUNT(*) FROM organizer_texts o WHERE o.source NOT LIKE 'venue_ia_%' AND o.source<>'guiabcn'
                       AND o.fetched_at>='2026-11-14T21:00' GROUP BY o.source, o.status""").fetchall()
print('Desde el 14-11 por la noche, fuentes que antes no se miraban:')
by = {}
for source, status, n in done: by.setdefault(source, Counter())[status] += n
for source, c in sorted(by.items(), key=lambda x: -x[1].get('ok', 0)): print(f"  {source:28} completadas {c.get('ok', 0):4} · texto del local {c.get('generico_del_sitio', 0):3} · sin datos estructurados {c.get('sin_schema', 0):4} · otros {sum(v for k, v in c.items() if k not in ('ok', 'generico_del_sitio', 'sin_schema')):4}")
print(f'\nAnotados sin publicar: {len(shadow)} ({dict(Counter(r[2] for r in shadow))}). Muestra de {min(N, len(shadow))}:\n')
random.seed(1411)
for source, title, rung, url, text in random.sample(shadow, min(N, len(shadow))):
    print(f'[{rung}] {title[:70]}  ({source})\n   {url}\n   {" ".join(text.split())[:260]}\n')

"""Resumen del estilo de música etiquetado por la IA en dos pasos (src/ai_style.py, 14-11-2026).

Uso (en el Mac):  python3 scripts/muestra_estilos.py [N]
Lee solo la tabla ai_suggestions (tareas «estilo» y «estilo2») con la base abierta en modo inmutable, así que se puede
lanzar con el motor en marcha (regla del 6-11-2026). Enseña el reparto por estilo y por paso, cuántas quedan sin
clasificar, las etiquetas rechazadas por no pasar la comprobación de cita y N ejemplos al azar por estilo (5 por defecto).
"""
import json
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import ai_style  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 5
conn = sqlite3.connect(f"file:{ROOT / 'reports' / 'loagendo_v12.sqlite3'}?immutable=1", uri=True)
rows = conn.execute("SELECT task,item,answer,confidence,reason,model FROM ai_suggestions WHERE task IN ('estilo','estilo2')").fetchall()
by_item = defaultdict(dict)
for task, item, answer, conf, reason, model in rows:
    try: by_item[item][task] = {**json.loads(answer), 'conf': conf, 'reason': reason, 'model': model}
    except ValueError: pass
final, step, rejected = Counter(), Counter(), []
examples = defaultdict(list)
for item, tasks in by_item.items():
    chosen, used = ai_style.NONE, 0
    for n, task in ((1, 'estilo'), (2, 'estilo2')):
        a = tasks.get(task)
        if not a: continue
        if a['reason']: rejected.append((item, task, a['reason']))
        if ai_style.accepted(a, a['conf']) or (a.get('estilo') == 'no_concierto' and a['conf'] >= ai_style.APPLY):
            chosen, used = a['estilo'], n; break
    final[chosen] += 1; step[used] += 1; examples[chosen].append((item, tasks))
total = len(by_item)
print(f'Fichas de música etiquetadas: {total}')
if not total: sys.exit('Aún no hay respuestas: espera a la siguiente pasada de «ia-asistente».')
print(f"Por paso: paso 1 (Haiku) {step[1]} · paso 2 (Opus) {step[2]} · sin estilo {step[0]} ({100 * step[0] / total:.1f} %)")
print(f"Han pasado por el paso 2: {sum(1 for t in by_item.values() if 'estilo2' in t)}")
for style, n in final.most_common(): print(f'  {ai_style.label(style):28} {n:5}  {100 * n / total:5.1f} %')
print(f'\nEtiquetas rechazadas por la comprobación ({len(rejected)}):')
for item, task, reason in rejected[:15]: print(f'  {task:8} {item}  {reason}')
random.seed(14)
for style, items in examples.items():
    print(f'\n{ai_style.label(style)}:')
    for item, tasks in random.sample(items, min(N, len(items))):
        a = tasks.get('estilo2') if style != ai_style.NONE and 'estilo2' in tasks and tasks['estilo2'].get('estilo') == style else tasks.get('estilo') or tasks.get('estilo2')
        print(f"  {item}  base: {a.get('base')} · cita: {a.get('cita')!r} · confianza {a['conf']:.2f}")

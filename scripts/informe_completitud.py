"""Informe de completitud de las fichas publicadas: descripción e imagen, por fuente y por categoría (14-11-2026).

Uso (en el Mac):  python3 scripts/informe_completitud.py [carpeta de la web, por defecto dist]
Lee solo lo que la web publica (dist/data/detail/*.json): no abre la base, así que se puede lanzar con el motor en marcha.
Guarda el resultado en reports/completitud/AAAA-MM-DD.json y lo compara con el informe anterior: avisa de las fuentes
que empeoran (más fichas pobres o sin imagen propia, en proporción) para verlo sin tener que encontrarlo ficha a ficha.

Qué cuenta (fichas vigentes: las que no han terminado):
  sin        sin descripción                       corta     entre 80 y 300 caracteres
  minima     menos de 80 caracteres                cortada   acaba en «…» (la fuente la recorta)
  noimg      sin ninguna imagen                    imgsala   solo la foto genérica de la sala
  enlace     descripción pobre (sin o mínima) pero con enlace propio al acto: lo que un paso de completar puede intentar
"""
import datetime as dt
import glob
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN, SHORT = 80, 300
COLS = ('n', 'sin', 'minima', 'corta', 'cortada', 'noimg', 'imgsala', 'enlace')
WORSE = 5      # puntos porcentuales de empeoramiento que disparan el aviso
MIN_ROWS = 15  # fuentes con menos fichas no avisan (una ficha mueve demasiado el porcentaje)


def own_link(e):
    return bool((e.get('official_page') or {}).get('url') or (e.get('url') and not e.get('url_generic')))


def measure(e):
    text = (e.get('description') or '').strip(); n = len(text); media = e.get('media') or []
    out = Counter(n=1)
    out['sin' if n == 0 else 'minima' if n < MIN else 'corta' if n < SHORT else 'normal'] = 1
    if re.search(r'(\.\.\.|…)\s*$', text): out['cortada'] = 1
    if not media: out['noimg'] = 1
    elif all(m.get('fallback') for m in media): out['imgsala'] = 1
    if n < MIN and own_link(e): out['enlace'] = 1
    return out


def build(dist, today):
    files = glob.glob(str(Path(dist) / 'data' / 'detail' / '*.json'))
    if not files: sys.exit(f'No hay fichas en {dist}/data/detail: puede que haya una publicación en marcha. Prueba en unos minutos.')
    total, by_source, by_cat = Counter(), defaultdict(Counter), defaultdict(Counter)
    for path in files:
        for e in json.loads(Path(path).read_text(encoding='utf-8')).values():
            if (e.get('end') or '') < today: continue
            m = measure(e); total.update(m); by_source[e.get('source') or '?'].update(m); by_cat[e.get('public_category') or '?'].update(m)
    return {'fecha': today, 'total': dict(total), 'fuentes': {k: dict(v) for k, v in by_source.items()}, 'categorias': {k: dict(v) for k, v in by_cat.items()}}


def poor(c): return c.get('sin', 0) + c.get('minima', 0) + c.get('cortada', 0)
def no_image(c): return c.get('noimg', 0) + c.get('imgsala', 0)
def pct(a, n): return 100 * a / n if n else 0.0


def table(title, rows):
    print(f"\n{title:32}" + ''.join(f'{c:>9}' for c in COLS))
    for name, c in sorted(rows.items(), key=lambda x: -(poor(x[1]) + no_image(x[1]))):
        if poor(c) + no_image(c): print(f'{name[:31]:32}' + ''.join(f'{c.get(k, 0):>9}' for k in COLS))


def compare(now, before):
    out = []
    for name, c in now['fuentes'].items():
        old = before['fuentes'].get(name)
        if not old or c['n'] < MIN_ROWS or old.get('n', 0) < MIN_ROWS: continue
        for label, f in (('descripción pobre', poor), ('sin imagen propia', no_image)):
            a, b = pct(f(old), old['n']), pct(f(c), c['n'])
            if b - a >= WORSE: out.append(f'  {name}: {label} pasa de {a:.0f} % a {b:.0f} % ({f(c)} de {c["n"]})')
    new = [f'  {n}: fuente nueva con {poor(c)} pobres y {no_image(c)} sin imagen propia de {c["n"]}' for n, c in now['fuentes'].items()
           if n not in before['fuentes'] and c['n'] >= MIN_ROWS and pct(poor(c) + no_image(c), 2 * c['n']) >= 50]
    return out + new


def main():
    dist = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'dist'
    today = dt.date.today().isoformat(); now = build(dist, today); t = now['total']; n = t['n']
    print(f'Fichas vigentes publicadas: {n}')
    for key, label in (('sin', 'Sin descripción'), ('minima', f'Descripción mínima (< {MIN})'), ('cortada', 'Cortada por la fuente'), ('noimg', 'Sin ninguna imagen'), ('imgsala', 'Solo foto de la sala'), ('enlace', 'Pobres con enlace propio')):
        print(f'  {label:30}{t.get(key, 0):6}  {pct(t.get(key, 0), n):5.1f} %')
    table('Fuente', now['fuentes']); table('Categoría', now['categorias'])
    folder = ROOT / 'reports' / 'completitud'; folder.mkdir(parents=True, exist_ok=True)
    previous = sorted(p for p in folder.glob('*.json') if p.stem < today)
    if previous:
        before = json.loads(previous[-1].read_text(encoding='utf-8')); alerts = compare(now, before)
        print(f'\nComparado con {before["fecha"]}: ' + ('sin empeoramientos.' if not alerts else f'{len(alerts)} avisos'))
        for a in alerts: print(a)
    else: print('\nPrimer informe: queda como referencia para los siguientes.')
    (folder / f'{today}.json').write_text(json.dumps(now, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()

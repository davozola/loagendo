"""Prueba de TMDB para las fichas de cine sin descripción (14-11-2026). NO cambia nada: ni la base ni la web.

Uso (en el Mac, con red):  python3 scripts/prueba_peliculas.py
Necesita TMDB_API_KEY en .env (cuenta gratuita en themoviedb.org → Ajustes → API; uso no comercial).
Lee las fichas publicadas de «Cine» con menos de 80 caracteres de descripción, limpia cada título, lo busca una vez por
película y dice cuántas encuentra con seguridad. Resultado en reports/completitud/prueba-peliculas-AAAA-MM-DD.json.
"""
import datetime as dt
import glob
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import film_info  # noqa: E402


def main():
    key = film_info.load_key()
    if not key: sys.exit('Falta TMDB_API_KEY en .env. Se pide gratis en https://www.themoviedb.org/settings/api (uso no comercial).')
    today = dt.date.today().isoformat(); by_source = {}
    for path in glob.glob(str(ROOT / 'dist' / 'data' / 'detail' / '*.json')):
        for k, e in json.loads(Path(path).read_text(encoding='utf-8')).items():
            if (e.get('end') or '') < today or e.get('public_category') != 'cine' or len((e.get('description') or '').strip()) >= 80: continue
            by_source.setdefault(k.split(':', 1)[0], []).append(e['title'])
    rows, done = [], {}
    for source, titles in sorted(by_source.items()):
        known = film_info.cycles(titles)
        for title in sorted(set(titles)):
            query, year = film_info.clean_title(title, known)
            if (query, year) not in done:
                try: done[(query, year)] = film_info.lookup(key, title, known)
                except Exception as error: done[(query, year)] = {'status': 'error: ' + type(error).__name__, 'query': query, 'year': year}
                time.sleep(0.3)
            rows.append({'source': source, 'ficha': title, 'fichas': titles.count(title), **done[(query, year)]})
    states = Counter(); fichas = Counter()
    for r in rows: states[r['status']] += 1; fichas[r['status']] += r['fichas']
    total = sum(fichas.values())
    print(f'Fichas de cine sin descripción: {total} ({len(rows)} títulos distintos, {len(by_source)} fuentes)')
    for s, n in states.most_common(): print(f'  {s:18}{n:4} títulos  {fichas[s]:4} fichas  ({100 * fichas[s] / total:.0f} %)')
    for status in ('ok', 'ambiguo', 'sin_coincidencia', 'sin_sinopsis', 'no_es_pelicula'):
        print(f'\n{status}:')
        for r in [r for r in rows if r['status'] == status][:40]:
            extra = f" → {r.get('title')} ({r.get('released')}) · {r.get('overview', '')[:70]}" if r.get('tmdb_id') else ''
            print(f"  {r['ficha'][:60]:60} | busca «{r['query']}»{extra}")
    out = ROOT / 'reports' / 'completitud'; out.mkdir(parents=True, exist_ok=True)
    (out / f'prueba-peliculas-{today}.json').write_text(json.dumps({'fecha': today, 'estados': dict(states), 'fichas': dict(fichas), 'filas': rows}, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()

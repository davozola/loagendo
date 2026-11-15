"""Sinopsis y cartel de una película desde TMDB, para fichas de cine sin descripción (14-11-2026, David).

Phenomena (y parte de la cartelera de Espai Texas) da solo el título y el formato de proyección: 122 fichas sin texto. La
sinopsis y el cartel se piden a The Movie Database (TMDB) por su API oficial. Condiciones de TMDB (comprobadas el 14-11-2026):
uso gratuito SOLO no comercial, con su logotipo y el aviso «This product uses the TMDB API but is not endorsed or certified
by TMDB». Si Ontoca pasa a tener ingresos hace falta un acuerdo comercial con TMDB: entonces, desactivar o pedir licencia.
No se usan FilmAffinity ni IMDb: sus condiciones no permiten reutilizar sus textos ni sus imágenes.

Clave: TMDB_API_KEY en .env (o variable de entorno). Sin clave, no hace nada.

Para no poner la sinopsis de otra película (regla del proyecto: no inventar descripciones):
  · el título se limpia de lo que no es título: «(Proyección en 35 mm y VOSE)», «PHANTASMA 2026:», «Ciclo: BLOODY WEEKENDS»;
  · solo vale una película cuyo título (en castellano o el original) es IGUAL al de la ficha, sin tildes ni signos;
  · si la ficha da el año («DUNE (1984)»), tiene que ser el de estreno;
  · si hay varias con ese título, solo vale cuando una es claramente la conocida (5 veces más votos que la siguiente);
    si no, queda «ambiguo» y la ficha sigue sin texto;
  · ciclos, sesiones dobles y fichas que no son una película no se buscan.

De momento este módulo solo busca y decide (scripts/prueba_peliculas.py mide el resultado). Llevarlo a las fichas —texto con
crédito «TMDB», cartel y el aviso en la web— es el paso siguiente, después de ver la medición.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = 'https://api.themoviedb.org/3/search/movie'
PAGE = 'https://www.themoviedb.org/movie/{id}'
POSTER = 'https://image.tmdb.org/t/p/w780{path}'
NOTICE = 'This product uses the TMDB API but is not endorsed or certified by TMDB.'
CLEAR_WINNER = 5      # veces más votos que la siguiente con el mismo título
MIN_OVERVIEW = 80
FORMAT = re.compile(r"proyecci[oó]n|projecci[oó]|vose|v\.?o\.?s|35\s?mm|70\s?mm|\b4k\b|dolby|atmos|dts|imax|doblada|versi[oó]n? original", re.I)
PREFIX = re.compile(r"^\s*(?:phantasma\s+20\d\d|sesi[oó]n\s+golfa|preestreno|estreno|estrena)\s*[:·-]\s*", re.I)
CYCLE = re.compile(r"^\s*(?:ciclo|cicle)\s*:\s*", re.I)
NOT_FILM = re.compile(r"^\s*(?:int|dir|con)\s*:|\bcinef[oò]rum\b|\bfestival\b|\bmarat[oó]n?\b|\bsesi[oó]n doble\b|\s[y+&]\s.*\(\s*4k\s*\)", re.I)


def load_key(env_path=None):
    if os.environ.get('TMDB_API_KEY'): return os.environ['TMDB_API_KEY'].strip()
    path = Path(env_path) if env_path else ROOT / '.env'
    if not path.exists(): return ''
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.strip().startswith('TMDB_API_KEY='): return line.split('=', 1)[1].strip().strip('"\'')
    return ''


def fold(text):
    text = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode().lower()
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', text).split())


def cycles(titles):
    """Nombres de ciclo de una cartelera: las fichas que son solo «Ciclo: NOMBRE» (sin película detrás)."""
    out = set()
    for t in titles:
        if CYCLE.match(t or '') and '(' not in t: out.add(' '.join(CYCLE.sub('', t).split()))
    return out


def clean_title(title, known_cycles=()):
    """(título para buscar, año o None), o ('', None) si la ficha no es una película suelta."""
    text = ' '.join(str(title or '').split()); year = None
    if NOT_FILM.search(text): return '', None
    if CYCLE.match(text):
        rest = CYCLE.sub('', text)
        hit = next((c for c in sorted(known_cycles, key=len, reverse=True) if rest.lower().startswith(c.lower() + ' ')), None)
        if not hit: return '', None            # solo el nombre del ciclo, o no sabemos dónde acaba
        text = rest[len(hit):].strip()
    text = PREFIX.sub('', text)
    def paren(m):
        nonlocal year
        inner = m.group(1).strip()
        if re.fullmatch(r'(?:19|20)\d\d', inner): year = int(inner); return ' '
        return ' ' if FORMAT.search(inner) else m.group(0)
    text = ' '.join(re.sub(r'\(([^()]*)\)', paren, text).split()).strip(' ·-–:')
    return (text, year) if len(fold(text)) >= 2 else ('', None)


def choose(results, query, year=None):
    """(película, estado). Estados: ok · sin_coincidencia · ambiguo · sin_sinopsis."""
    want = fold(query); alt = {want}
    # «LA LA LAND (LA CIUDAD DE LAS ESTRELLAS)»: vale el título con o sin el paréntesis.
    m = re.fullmatch(r'(.+?)\s*\(([^()]+)\)', query.strip())
    if m: alt |= {fold(m.group(1)), fold(m.group(2))}
    same = [r for r in results or [] if {fold(r.get('title')), fold(r.get('original_title'))} & alt]
    if year: same = [r for r in same if str(r.get('release_date') or '')[:4] == str(year)]
    if not same: return None, 'sin_coincidencia'
    same.sort(key=lambda r: -(r.get('vote_count') or 0))
    if len(same) > 1 and (same[0].get('vote_count') or 0) < CLEAR_WINNER * max(1, same[1].get('vote_count') or 0): return None, 'ambiguo'
    best = same[0]
    if len(' '.join(str(best.get('overview') or '').split())) < MIN_OVERVIEW: return best, 'sin_sinopsis'
    return best, 'ok'


def http_get(url, headers, timeout=15):
    from src.network import tls_context
    request = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'Ontoca/1.4 (+https://ontoca.com)', **headers})
    with urllib.request.urlopen(request, timeout=timeout, context=tls_context()) as response:  # nosec B310: API oficial de TMDB
        return json.loads(response.read(2_000_000).decode('utf-8'))


def search(key, query, year=None, language='es-ES', getter=http_get):
    params = {'query': query, 'language': language, 'region': 'ES', 'include_adult': 'false', 'page': 1}
    if year: params['primary_release_year'] = year
    headers = {}
    if key.startswith('eyJ'): headers['Authorization'] = 'Bearer ' + key     # token de lectura (v4)
    else: params['api_key'] = key                                             # clave de API (v3)
    return (getter(API + '?' + urllib.parse.urlencode(params), headers) or {}).get('results') or []


def lookup(key, title, known_cycles=(), getter=http_get):
    """Lo que se sabría de la película de esa ficha: {status, query, year, tmdb_id, title, overview, poster, url}."""
    query, year = clean_title(title, known_cycles)
    if not query: return {'status': 'no_es_pelicula', 'query': '', 'year': None}
    film, status = choose(search(key, query, year, getter=getter), query, year)
    out = {'status': status, 'query': query, 'year': year}
    if film:
        out.update(tmdb_id=film.get('id'), title=film.get('title') or '', overview=' '.join(str(film.get('overview') or '').split()),
                   released=str(film.get('release_date') or '')[:4], poster=POSTER.format(path=film['poster_path']) if film.get('poster_path') else '',
                   url=PAGE.format(id=film.get('id')))
    return out

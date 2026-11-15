"""Prueba de «completar ficha» sobre una muestra (14-11-2026): ¿cuánto texto e imagen se recupera leyendo la página del acto?

Uso (en el Mac, con red):  python3 scripts/prueba_completar.py [N=200]
NO cambia nada: no abre la base ni toca la web. Lee las fichas publicadas (dist/data/detail), elige N con descripción
pobre (menos de 80 caracteres), cortada («…») o sin imagen propia que tengan enlace al acto, lee esa página una vez y
anota qué habría encontrado. El resultado queda en reports/completitud/prueba-completar-AAAA-MM-DD.json y en pantalla.

Escalera, la misma para cualquier fuente (con las funciones que ya usa el motor):
  texto   0) la regla de la sala, si la tiene (src/venue_text.RULES)
          1) descripción del schema.org Event de la página cuyo nombre coincide con el título (organizer_text.jsonld_text)
          2) la que la web publica para compartir: og:description / meta description (organizer_text.page_text)
          3) los párrafos que siguen al encabezado con el título (organizer_text.body_text)
  imagen  og:image / twitter:image; si no, la primera foto del cuerpo del acto
Salvaguardas: robots.txt; ni portadas, ni listas, ni redes; el texto tiene que tener 80 caracteres o más, ser más largo
que el que ya hay, no acabar cortado y compartir palabras propias con el título (él o el título de su página); una
imagen que sale igual en 3 páginas distintas se cuenta como la genérica del sitio y no vale.
"""
import datetime as dt
import glob
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import official_images, organizer_text  # noqa: E402
from src.media import is_site_default  # noqa: E402

MIN = 80
PER_SOURCE = 30     # tope por fuente en la muestra, para que no sea todo GuiaBCN
SOCIAL = official_images.SKIP_HOSTS
CUT = re.compile(r'(\.\.\.|…)\s*$')


def needs(e):
    text = (e.get('description') or '').strip(); media = e.get('media') or []
    out = set()
    if len(text) < MIN: out.add('texto')
    elif CUT.search(text): out.add('cortada')
    if not media or all(m.get('fallback') for m in media): out.add('imagen')
    return out


def links(e):
    from mvp.catalog import listing_url
    return [u for u in official_images.candidates(e) if not listing_url(u)]


def find_text(page, title, current, source=''):
    """(texto, peldaño) o ('', motivo)."""
    from src import venue_text
    words = organizer_text._words(title); og, ptitle = organizer_text.page_text(page)
    tries = (('regla de sala', venue_text.extract(source, page), True),
             ('schema.org', organizer_text.jsonld_text(page, title), True),
             ('og:description', og, bool(words & (organizer_text._words(og) | organizer_text._words(ptitle)))),
             ('cuerpo', organizer_text.body_text(page, title, 1500)[0], True))
    why = 'sin_texto'
    for rung, text, about in tries:
        text = organizer_text.clean_text(text) if text else ''
        if not text: continue
        if len(text) < MIN: why = 'texto_corto'; continue
        if CUT.search(text): why = 'tambien_cortado'; continue
        if len(text) <= len(current) + 40: why = 'no_mejora'; continue
        if not about: why = 'no_es_del_acto'; continue
        return text, rung
    return '', why


def find_image(page, url, title):
    from src.venue_feeds import meta_tags
    tags = meta_tags(page)
    from src import ai_agenda
    image = tags.get('og:image') or tags.get('twitter:image') or tags.get('twitter:image:src') or ''
    if image and is_site_default(image): image = ''
    # sin imagen para compartir: las mismas reglas que el motor (src.ai_agenda._image) y, al final, la primera foto del cuerpo
    image = image or ai_agenda.content_image(page, title) or ai_agenda.header_image(page) or ai_agenda.hero_background(page) or organizer_text.body_text(page, title)[1]
    if not image: return ''
    image = urljoin(url, image)
    if not image.startswith('https://') or official_images.SKIP_IMAGE.search(image) or organizer_text.BAD_IMAGE.search(image) or is_site_default(image): return ''
    return image


def sample(n, today, dist):
    pool = defaultdict(list)
    for path in sorted(glob.glob(str(Path(dist) / 'data' / 'detail' / '*.json'))):
        for e in json.loads(Path(path).read_text(encoding='utf-8')).values():
            if (e.get('end') or '') < today: continue
            need = needs(e)
            if need and links(e): pool[e['source']].append(e)
    rng = random.Random(20261114); picked = []
    for source in sorted(pool):
        rng.shuffle(pool[source]); picked += pool[source][:PER_SOURCE]
    rng.shuffle(picked)
    return picked[:n], {s: len(v) for s, v in pool.items()}


def run(events, fetcher=None, robots=None, pause=1.0):
    from src.venue_feeds import fetch, robots_allows
    fetcher = fetcher or fetch; robots = robots or robots_allows
    pages, last, rows = {}, {}, []
    for e in events:
        need = needs(e); url = links(e)[0]; host = urlsplit(url).netloc
        row = {'key': e['key'], 'source': e['source'], 'title': e['title'], 'url': url, 'need': sorted(need), 'text': '', 'rung': '', 'image': '', 'status': ''}
        try:
            if url not in pages:
                if not robots(url): pages[url] = ('robots', '')
                else:
                    wait = pause - (time.monotonic() - last.get(host, 0))
                    if wait > 0: time.sleep(wait)
                    status, _final, page = fetcher(url, 15); last[host] = time.monotonic()
                    pages[url] = ('ok' if status == 200 else f'http_{status}', page if status == 200 else '')
            row['status'], page = pages[url]
        except Exception as exc:
            row['status'], page = f'error:{type(exc).__name__}', ''
        if page:
            if need & {'texto', 'cortada'}:
                row['text'], row['rung'] = find_text(page, e['title'], (e.get('description') or '').strip(), e['source'])
            if 'imagen' in need: row['image'] = find_image(page, url, e['title'])
        rows.append(row)
    # Texto del sitio (14-11-2026): una frase de 40 caracteres o más que sale igual en las páginas de dos actos distintos
    # no es de ninguno («Vols regalar cultura?», el texto de la app de Dice). Se quita; si lo que queda no llega, no vale.
    split = lambda t: [x.strip() for x in re.split(r'\n+|(?<=[.!?])\s+', t) if x.strip()]
    owners = defaultdict(set)
    for r in rows:
        for x in split(r['text']):
            if len(x) >= 40: owners[x[:60]].add(' '.join(r['title'].lower().split()))
    for r in rows:
        if not r['text']: continue
        kept = [x for x in split(r['text']) if len(x) < 40 or len(owners[x[:60]]) < 2]
        if len(kept) < len(split(r['text'])):
            text = ' '.join(kept)
            if len(text) < MIN: r['text'], r['rung'], r['site_text'] = '', 'texto_del_sitio', True
            else: r['text'] = text
    # La misma imagen en 3 páginas distintas es la genérica del sitio (official_images.GENERIC_PAGES).
    seen = defaultdict(set)
    for r in rows:
        if r['image']: seen[r['image']].add(r['url'])
    for r in rows:
        if r['image'] and len(seen[r['image']]) >= official_images.GENERIC_PAGES: r['image'], r['image_generic'] = '', True
    return rows


def summary(rows):
    tot = Counter(); by = defaultdict(Counter)
    for r in rows:
        want_text = bool(set(r['need']) & {'texto', 'cortada'}); want_img = 'imagen' in r['need']; got_text = bool(r['text'])
        for c in (tot, by[r['source']]):
            c['n'] += 1; c['leidas'] += r['status'] == 'ok'; c['pide_texto'] += want_text; c['texto'] += got_text; c['pide_imagen'] += want_img; c['imagen'] += bool(r['image'])
        tot['estado:' + r['status']] += 1
        if got_text: tot['peldaño:' + r['rung']] += 1
        elif want_text and r['status'] == 'ok': tot['sin texto:' + (r['rung'] or 'sin_texto')] += 1
    return tot, by


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    today = dt.date.today().isoformat(); events, pool = sample(n, today, ROOT / 'dist')
    if not events: sys.exit('No hay fichas en dist/data/detail (¿publicación en marcha?).')
    print(f'Candidatas con enlace: {sum(pool.values())} en {len(pool)} fuentes. Muestra: {len(events)} (tope de {PER_SOURCE} por fuente). Leyendo páginas…')
    rows = run(events); tot, by = summary(rows)
    pct = lambda a, b: f'{a} de {b} ({100 * a / b:.0f} %)' if b else '0 de 0'
    print(f"\nPáginas leídas: {pct(tot['leidas'], tot['n'])}")
    print(f"Texto recuperado: {pct(tot['texto'], tot['pide_texto'])}")
    print(f"Imagen recuperada: {pct(tot['imagen'], tot['pide_imagen'])}")
    for k in sorted(k for k in tot if ':' in k): print(f'  {k:38}{tot[k]:5}')
    print(f"\n{'Fuente':32}{'n':>5}{'leídas':>8}{'texto':>12}{'imagen':>12}")
    for s, c in sorted(by.items(), key=lambda x: -x[1]['n']):
        print(f"{s[:31]:32}{c['n']:>5}{c['leidas']:>8}{str(c['texto']) + '/' + str(c['pide_texto']):>12}{str(c['imagen']) + '/' + str(c['pide_imagen']):>12}")
    out = ROOT / 'reports' / 'completitud'; out.mkdir(parents=True, exist_ok=True)
    path = out / f'prueba-completar-{today}.json'
    path.write_text(json.dumps({'fecha': today, 'candidatas': pool, 'total': dict(tot), 'fuentes': {k: dict(v) for k, v in by.items()}, 'fichas': rows}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'\nDetalle ficha a ficha: {path.relative_to(ROOT)}')


if __name__ == '__main__':
    main()

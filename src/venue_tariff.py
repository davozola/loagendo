"""Tarifa general de la sala para las fichas sin precio por sesión (15-11-2026, David).

Filmoteca y Zumzeig no ponen el precio junto a cada sesión: publican una tarifa en una página aparte. Mostrarla no es
inventar un precio si se cumplen tres cosas, y este módulo las garantiza:
  · el texto es el de la sala, copiado en config/tarifas_sala.json;
  · en cada pasada se comprueba, sin IA, que cada texto y su importe siguen juntos en la página de la sala; si no, la tarifa
    deja de mostrarse y se abre un aviso (TARIFF_CHANGED);
  · la ficha la enseña como «Tarifa general de la sala», con enlace a esa página, y no cuenta como precio del acto (no entra
    en el filtro de precio ni en «gratis»).
Una comprobación con más de MAX_AGE_DAYS días tampoco vale: sin lectura reciente no se muestra nada."""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import sqlite3
import unicodedata
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / 'config' / 'tarifas_sala.json'
MAX_AGE_DAYS = 4
NEAR = 80   # caracteres como mucho entre el texto y su importe


def load(path=CONFIG):
    try: return json.loads(Path(path).read_text(encoding='utf-8')).get('tarifas') or []
    except (OSError, ValueError): return []


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS venue_tariffs (source TEXT PRIMARY KEY, label TEXT NOT NULL, url TEXT NOT NULL,
                    ok INTEGER NOT NULL, checked_at TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '')""")


def plain(page):
    """Texto de la página sin etiquetas, sin acentos, en minúsculas y con «4 €» y «4€» iguales."""
    text = re.sub(r"<(script|style)\b.*?</\1>", ' ', page or '', flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", ' ', text)).replace('\xa0', ' ')
    text = ''.join(c for c in unicodedata.normalize('NFD', text.lower()) if unicodedata.category(c) != 'Mn')
    return re.sub(r"\s+€", '€', ' '.join(text.split()))


def holds(page, pairs):
    """¿Cada par (texto, importe o al revés) sigue junto en la página? Devuelve el primero que falta, o ''."""
    text = plain(page)
    for pair in pairs or []:
        a, b = (plain(x) for x in pair)
        if not any(b in text[m.end():m.end() + NEAR] for m in re.finditer(re.escape(a), text)): return ' … '.join(pair)
    return ''


def verify(conn, fetcher=None, now=None, tariffs=None):
    """Comprueba cada tarifa contra la página de la sala. Si la página no responde, se deja lo que había (caduca sola)."""
    from src.venue_feeds import fetch, robots_allows
    real = fetcher is None; fetcher = fetcher or fetch
    now = now or dt.datetime.now(dt.timezone.utc); stamp = now.isoformat(timespec='seconds')
    initialize(conn); out = {}
    for t in load() if tariffs is None else tariffs:
        source = t['fuente']
        if real and not robots_allows(t['url']): out[source] = 'robots'; continue
        try: status, _, page = fetcher(t['url'], 20)
        except Exception: status, page = 0, ''
        if status != 200 or not page: out[source] = f'http_{status}'; continue
        missing = holds(page, t.get('comprobar'))
        with conn:
            conn.execute("""INSERT INTO venue_tariffs(source,label,url,ok,checked_at,detail) VALUES(?,?,?,?,?,?)
                ON CONFLICT(source) DO UPDATE SET label=excluded.label,url=excluded.url,ok=excluded.ok,checked_at=excluded.checked_at,detail=excluded.detail""",
                         (source, t['etiqueta'], t['url'], int(not missing), stamp, missing))
        out[source] = 'ok' if not missing else 'cambiada'
        try:
            from src import source_watch
            source_watch.initialize(conn); opened, resolved = [], []
            with conn:
                if missing: source_watch._raise(conn, source, 'TARIFF_CHANGED', 'La tarifa general ya no está en %s («%s»): ha dejado de mostrarse; revisar config/tarifas_sala.json.' % (t['url'], missing), stamp, opened)
                else: source_watch._clear(conn, source, 'TARIFF_CHANGED', stamp, resolved)
        except Exception: pass
    return out


def tariff_for(conn, sources, now=None):
    """Tarifa general comprobada hace poco para alguna de esas fuentes: {'label', 'url', 'date'} o None."""
    now = now or dt.datetime.now(dt.timezone.utc)
    limit = (now - dt.timedelta(days=MAX_AGE_DAYS)).isoformat(timespec='seconds')
    for source in sources:
        try: row = conn.execute('SELECT label,url,checked_at FROM venue_tariffs WHERE source=? AND ok=1 AND checked_at>=?', (source, limit)).fetchone()
        except sqlite3.DatabaseError: return None
        if row: return {'label': row[0], 'url': row[1], 'date': row[2][:10]}
    return None

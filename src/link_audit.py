"""Auditoría del contenido de los enlaces de las fichas (15-11-2026, David: «si los enlaces que salen son buenos»).

src/link_check.py mira si un enlace responde; esto mira si lleva a donde dice. Para cada ficha publicada se pide la página
de la fuente y la «Web del evento» (las que la ficha enseña como página del acto, src/link_check.link_usage) y se comprueba,
sin IA, que la página habla de ese acto:
  · el título: la mayoría de sus palabras con significado están en la página;
  · la fecha, en los actos de un día: si la página da fechas, la de la ficha está entre ellas.
Veredictos: ok · otro_acto (no nombra el acto: la portada, un listado o la página de otro) · otra_fecha (nombra el acto, da
fechas y ninguna es la de la ficha) · sin_texto (página que se pinta con JavaScript: no se puede saber) · robots · http_N.
Solo anota (tabla link_audit, con historial en link_audit_log); no cambia ninguna ficha. El parte diario y
scripts/auditoria_enlaces.py lo resumen por fuente. Respeta robots.txt, como mucho PER_HOST peticiones a la vez por web y
MAX_PAGES páginas por pasada; vuelve a mirar a los RECHECK días (antes si salió mal)."""
from __future__ import annotations

import datetime as dt
import html
import re
import sqlite3
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

LABELS = ('Página de la fuente', 'Web del evento')
MAX_PAGES = 500
TIME_BUDGET = 900
WORKERS = 6
PER_HOST = 2
RECHECK = {'ok': 7, 'sin_texto': 7, 'robots': 14}
RECHECK_BAD = 2
MIN_TEXT = 300
STOP = {'amb', 'con', 'para', 'per', 'les', 'los', 'las', 'del', 'dels', 'una', 'uno', 'the', 'and', 'from', 'with', 'presenta', 'presents',
        'concert', 'concierto', 'concerts', 'conciertos', 'taller', 'tallers', 'exposicio', 'exposicion', 'espectacle', 'espectaculo', 'cicle', 'ciclo',
        'sessio', 'sesion', 'visita', 'visites', 'xerrada', 'charla', 'conferencia', 'festival', 'barcelona', 'live', 'tour', 'gira', 'entrades', 'entradas'}
MONTHS = {1: ('gener', 'enero', 'january', 'jan', 'gen', 'ene'), 2: ('febrer', 'febrero', 'february', 'feb'), 3: ('marc', 'marzo', 'march', 'mar'),
          4: ('abril', 'april', 'abr', 'apr'), 5: ('maig', 'mayo', 'may'), 6: ('juny', 'junio', 'june', 'jun'), 7: ('juliol', 'julio', 'july', 'jul'),
          8: ('agost', 'agosto', 'august', 'ago', 'aug'), 9: ('setembre', 'septiembre', 'september', 'set', 'sep'), 10: ('octubre', 'october', 'oct'),
          11: ('novembre', 'noviembre', 'november', 'nov'), 12: ('desembre', 'diciembre', 'december', 'des', 'dic', 'dec')}


def fold(text):
    text = unicodedata.normalize('NFKD', str(text or '').lower()).encode('ascii', 'ignore').decode()
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', text).split())


def page_text(page):
    page = re.sub(r'<(script|style|noscript|svg|template)\b.*?</\1>', ' ', page or '', flags=re.S | re.I)
    title = ' '.join(re.findall(r'<title[^>]*>(.*?)</title>', page, re.S | re.I))
    metas = ' '.join(re.findall(r'<meta[^>]+(?:property|name)=["\'](?:og:title|og:description|description)["\'][^>]+content=["\']([^"\']*)', page, re.I))
    body = re.sub(r'<[^>]+>', ' ', page)
    return fold(html.unescape(title + ' ' + metas + ' ' + body))


def title_words(title):
    words = [w for w in fold(title).split() if len(w) >= 4 and w not in STOP and not w.isdigit()]
    return list(dict.fromkeys(words))[:8]


def title_found(title, text):
    words = title_words(title)
    if not words: return True   # títulos sin palabras propias («Jazz») no se pueden juzgar
    padded = f' {text} '
    hits = sum(1 for w in words if f' {w} ' in padded or (len(w) >= 7 and w[:-1] in padded))
    return hits >= max(1, round(len(words) * 0.6)) if len(words) > 1 else hits == 1


def dates_in(text, year):
    """Fechas (mes, día) que nombra la página: «17/11», «17-11-2026», «17 de novembre», «november 17», «2026-11-17»."""
    out = set()
    for d, m in re.findall(r'\b([0-3]?\d)[ ./-]([01]?\d)(?:[ ./-](?:20)?\d\d)?\b', text):
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31: out.add((int(m), int(d)))
    for y, m, d in re.findall(r'\b(20\d\d) ([01]\d) ([0-3]\d)\b', text): out.add((int(m), int(d)))
    names = {n: m for m, ns in MONTHS.items() for n in ns}
    alt = '|'.join(sorted(names, key=len, reverse=True))
    for d, n in re.findall(rf'\b([0-3]?\d) (?:de |d )?({alt})\b', text): out.add((names[n], int(d)))
    for n, d in re.findall(rf'\b({alt}) ([0-3]?\d)\b', text): out.add((names[n], int(d)))
    return out


def verdict(page, title, start, end):
    text = page_text(page)
    if len(text) < MIN_TEXT: return 'sin_texto', f'{len(text)} caracteres de texto'
    if not title_found(title, text): return 'otro_acto', 'no nombra: ' + ' '.join(title_words(title))[:120]
    if start and start == end:
        try: day = dt.date.fromisoformat(start[:10])
        except ValueError: return 'ok', ''
        found = dates_in(text, day.year)
        if found and (day.month, day.day) not in found: return 'otra_fecha', 'fechas de la página: ' + ', '.join(f'{d}/{m}' for m, d in sorted(found)[:8])
    return 'ok', ''


# Estado que la propia página del acto anuncia (15-11-2026, auditoría de exactitud: Lagos aplazado al 9-3-2027 y L0rna o
# Radio Free Alice agotados seguían en la web como si nada). Solo en fichas de un día y si el aviso está cerca del nombre
# del acto, para no tomar el «sold out» de otro concierto de la barra lateral.
STATE_RX = (
    ('cancelado', re.compile(r'\b(?:cancel lat|cancel lada|cancelat|cancelada|cancelado|cancelled|canceled|anul lat|anulat|anulada|anulado|suspes|suspesa|suspendido|suspendida)\b')),
    ('aplazado', re.compile(r'\b(?:ajornat|ajornada|aplazado|aplazada|postponed|rescheduled|nova data|nueva fecha|new date)\b')),
    # Agotado, solo con palabras de entrada (16-11-2026, revisión: «agotado» de un libro, «1st release entrades esgotades»,
    # «entradas agotadas en la modalidad…» y el «sold out» de otra conferencia daban falsos agotados).
    ('agotado', re.compile(r'(?<!release )(?<!tanda )\b(?:sold out|soldout|entrades exhaurides|entrades esgotades|entradas agotadas|localitats exhaurides|localidades agotadas|places exhaurides|plazas agotadas)\b(?! en la modalitat)(?! en la modalidad)')),
)
STATE_NEAR = 150


# Solo cancelado: «[NOVA DATA] Jah Khalib» encabeza la página de la fecha nueva, que ya es la de la ficha.
HEAD_STATE = re.compile(r'^\s*(?:\[\s*)?(cancel\w*|anul\w*|suspes\w*|suspend\w*)\b', re.I)


def head_state(page, title):
    """(estado, cita) si el encabezado del acto (<h1> o <title>) empieza por el aviso: «CANCELADO: La Rauxa» (Upload). Es lo único
    de la página que cambia la ficha (18-11-2026): el aviso pegado al nombre del acto, no cualquier frase de la página."""
    heads = [html.unescape(re.sub(r'<[^>]+>', ' ', h)) for h in re.findall(r'<h1[^>]*>(.*?)</h1>', page or '', re.S | re.I)[:2]]
    heads += [html.unescape(t) for t in re.findall(r'<title[^>]*>(.*?)</title>', page or '', re.S | re.I)[:1]]
    words = title_words(title)
    for h in heads:
        h = ' '.join(h.split()); m = HEAD_STATE.match(h)
        if not m or not words or not title_found(title, fold(h)): continue
        w = fold(m.group(1))
        return 'cancelado', h[:160]
    return None


def page_state(page, title):
    """(estado, cita) si la página del acto dice cancelado, aplazado o agotado cerca del nombre del acto; si no, None."""
    text = page_text(page); words = title_words(title)
    if not words: return None
    spots = [m.start() for w in words[:3] for m in re.finditer(rf'\b{re.escape(w)}\b', text)]
    if not spots: return None
    for state, rx in STATE_RX:
        for m in rx.finditer(text):
            if any(abs(m.start() - p) <= STATE_NEAR for p in spots):
                return state, text[max(0, m.start() - 60):m.end() + 60].strip()
    return None


TIME_RX = re.compile(r'(?<![\d.,:/])([01]?\d|2[0-3])(?::([0-5]\d)|[.]([0-5]\d)\s?h\b|\s?h(?:\s?([0-5]\d))?\b)(?![\d.,:/])(\s?[ap]\.?\s?m\.?\b)?', re.I)
# «de 17 a 19 h», «de 10.30 a 13 h», «17–19 h»: franja horaria; la hora del acto es la de inicio (22-11-2026, Museu Picasso:
# se tomaba «19 h» y la ficha de las 17:00 salía como hora que no cuadra).
TIME_RANGE_RX = re.compile(r'(?<![\d.,:/])(?:(?:de|des de les|desde las)\s+([01]?\d|2[0-3])(?:[.:]([0-5]\d))?\s*(?:h\s*)?(?:a|fins a les|hasta las|al?s)\s+|([01]?\d|2[0-3])(?:[.:]([0-5]\d))?\s*(?:h\s*)?[–-]\s*)(?:les\s+|las\s+)?(?:[01]?\d|2[0-3])(?:[.:][0-5]\d)?\s?h\b', re.I)
MAX_PAGE_TIMES = 3   # 16-11-2026: con más, son horarios de apertura o de otros actos (Casa Vicens, Casa SEAT)


def page_times(page):
    """Horas que da la página del acto («19:30», «20.00 h», «21 h»), si son pocas (una página con muchas es un listado)."""
    page = re.sub(r'<(script|style|noscript|svg|template)\b.*?</\1>', ' ', page or '', flags=re.S | re.I)
    text = html.unescape(re.sub(r'<[^>]+>', ' ', page))
    text = TIME_RANGE_RX.sub(lambda m: ' %02d:%s ' % (int(m.group(1) or m.group(3)), m.group(2) or m.group(4) or '00'), text)
    out = []
    for h, m1, m2, m3, ampm in TIME_RX.findall(text):
        if not m1 and not ampm and not 8 <= int(h) <= 23: continue   # «1 h 30», «2 h»: duraciones, no horas
        hour = int(h)
        if ampm:   # «8:00 PM» (DICE, Eventbrite)
            pm = 'p' in ampm.lower()
            if hour > 12: continue
            hour = (hour % 12) + (12 if pm else 0)
        t = f'{hour:02d}:{(m1 or m2 or m3 or "00")}'
        if t not in out: out.append(t)
    return out if 0 < len(out) <= MAX_PAGE_TIMES else []


# Precio que da la página del acto (15-11-2026, auditoría de calidad: Espai Texas, Apolo, Balañà, Paral·lel 62… no traían
# precio y su página sí). Solo importes en euros junto a palabras de entrada o precio, sin mesas ni VIP, y pocos (1-4).
PRICE_RX = re.compile(r'(?:€\s?(\d{1,3}(?:[.,]\d{1,2})?)(?![\d.,]*\d)|(?<![\d.,])(\d{1,3}(?:[.,]\d{1,2})?)\s?(?:€|eur\b|euros?\b))', re.I)
PRICE_WORDS = re.compile(r'\b(?:preu|preus|precio|precios|price|prices|entrada|entrades|entradas|tickets?|anticipada|anticipades|taquilla|general|redu[iï]da|reducida|des de|desde|from|venda|venta)\b', re.I)
PRICE_SKIP = re.compile(r'\b(?:vip|mesa|mesas|taula|lounge|botella|ampolla|bottle|consumici[oó]n?|consumici[oó]|save|ahorra|estalvia|descompte|descuento|discount|mensualitats?|mensualidad(?:es)?|parking|aparcament|guardarropa|guarda-roba|gastos de env[ií]o|socis?|socios?|abonament|abono|quota|cuota|matr[ií]cula)\b', re.I)


PRICE_RULE_SINCE = '2026-11-17T09:30:00+00:00'
RECHECK_SINCE = '2026-11-22T09:00:00+00:00'   # lo mirado antes se vuelve a leer en cuanto toque (aviso del encabezado, 18-11-2026; franjas «de 17 a 19 h», 22-11-2026)
STATE_RULE_SINCE = '2026-11-16T09:30:00+00:00'   # estados leídos con la regla anterior (demasiado amplia): no se usan   # precios leídos antes, con la regla anterior: no se usan y se vuelven a leer
PRICE_FEE = re.compile(r'^\s*(?:de\s+)?(?:comisi|gastos|despeses|fee|cargo|service|gesti|distribuci)', re.I)
PRICE_FREE = re.compile(r'\b(?:preu|precio|price|entrada|entrades|entradas)\s*:?\s*(?:gratu|gratis|free\b|lliure|libre)', re.I)
PRICE_LOW = re.compile(r'(\d{1,3}(?:[.,]\d{1,2})?)\s*(?:€|euros?)?\s*(?:a|al|-|–|to|y|i|fins a|hasta)\s*$', re.I)


def page_price(page):
    """«12 €» o «10 – 15 €» si la página del acto da precio de entrada de forma clara; si no, ''."""
    page = re.sub(r'<(script|style|noscript|svg|template|nav|footer|header)\b.*?</\1>', ' ', page or '', flags=re.S | re.I)
    text = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', page)).split())
    # «11’50€» (Tantarantana): el apóstrofo hace de coma decimal (17-11-2026: salía «24 – 50 €» en vez de «11,50 – 24 €»).
    text = re.sub(r"(?<=\d)['’](?=\d{2}\b)", ',', text)
    # La propia página dice que el acto es gratuito (16-11-2026: el MHC daba «Preu: Gratuït» y abajo las tarifas del museo).
    if PRICE_FREE.search(text): return ''
    amounts = set()
    for m in PRICE_RX.finditer(text):
        around = text[max(0, m.start() - 70):m.end() + 40]
        if not PRICE_WORDS.search(around) or PRICE_SKIP.search(text[max(0, m.start() - 35):m.end() + 3]): continue
        # Comisión de la venta («+0,45 € de comisión», City Hall), no la entrada.
        if text[max(0, m.start() - 3):m.start()].strip().endswith('+') or PRICE_FEE.search(text[m.end():m.end() + 25]): continue
        try: v = float((m.group(1) or m.group(2)).replace(',', '.'))
        except ValueError: continue
        if 0 < v <= 250: amounts.add(v)
        # «De 14 a 32 €» (Lliure): el primer importe del intervalo no lleva el signo.
        low = PRICE_LOW.search(text[max(0, m.start() - 20):m.start()])
        if low:
            try: lv = float(low.group(1).replace(',', '.'))
            except ValueError: lv = 0
            if 0 < lv < v: amounts.add(lv)
    if not 1 <= len(amounts) <= 4: return ''
    fmt = lambda v: (f"{v:.2f}".rstrip('0').rstrip('.').replace('.', ','))
    lo, hi = min(amounts), max(amounts)
    return f'{fmt(lo)} €' if lo == hi else f'{fmt(lo)} – {fmt(hi)} €'


def initialize(conn):
    conn.executescript('''
      CREATE TABLE IF NOT EXISTS link_audit(url TEXT NOT NULL, source TEXT NOT NULL, id TEXT NOT NULL, label TEXT, verdict TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '', checked_at TEXT NOT NULL, PRIMARY KEY(url, source, id));
      CREATE TABLE IF NOT EXISTS link_audit_log(url TEXT NOT NULL, source TEXT NOT NULL, id TEXT NOT NULL, verdict TEXT NOT NULL, detail TEXT NOT NULL,
        checked_at TEXT NOT NULL);
    ''')
    cols = {r[1] for r in conn.execute('PRAGMA table_info(link_audit)')}
    if 'state' not in cols: conn.execute("ALTER TABLE link_audit ADD COLUMN state TEXT NOT NULL DEFAULT ''")
    if 'state_text' not in cols: conn.execute("ALTER TABLE link_audit ADD COLUMN state_text TEXT NOT NULL DEFAULT ''")
    if 'page_times' not in cols: conn.execute("ALTER TABLE link_audit ADD COLUMN page_times TEXT NOT NULL DEFAULT ''")
    if 'page_price' not in cols: conn.execute("ALTER TABLE link_audit ADD COLUMN page_price TEXT NOT NULL DEFAULT ''")


def candidates(conn, today, now, limit):
    """(url, source, id, label, title, start, end) de los enlaces de página del acto publicados que tocan revisar."""
    since = (now - dt.timedelta(days=2)).isoformat(timespec='seconds')
    rows = conn.execute(f'''SELECT u.url, u.source, u.id, u.label, r.title, substr(r.start_date,1,10), substr(COALESCE(NULLIF(r.end_date,''),r.start_date),1,10),
            a.verdict, a.checked_at, a.page_price || a.state || a.page_times FROM link_usage u JOIN source_records r ON r.source=u.source AND r.id=u.id
            LEFT JOIN link_audit a ON a.url=u.url AND a.source=u.source AND a.id=u.id
            WHERE u.last_seen_at>=? AND u.label IN ({','.join('?' * len(LABELS))}) AND r.end_date>=? AND u.url LIKE 'http%' ''',
                        (since, *LABELS, today)).fetchall()
    due = []
    for url, source, rid, label, title, start, end, last, checked, price in rows:
        if checked and price and checked < RECHECK_SINCE: checked = None   # se vuelve a leer con las reglas de precio y estado nuevas
        if checked:
            try: age = (now - dt.datetime.fromisoformat(checked)).days
            except ValueError: age = 99
            if age < RECHECK.get(last, RECHECK_BAD): continue
        due.append((0 if last is None else 1, url, source, rid, label, title, start, end))
    due.sort(key=lambda x: x[0])
    # Una web tras otra, para que la pasada llegue a todas.
    by_host = {}
    for d in due: by_host.setdefault(urlsplit(d[1]).hostname or '', []).append(d[1:])
    out = []
    for i in range(max((len(v) for v in by_host.values()), default=0)): out += [v[i] for v in by_host.values() if i < len(v)]
    return out[:limit]


def run(conn, job=None, fetcher=None, today=None, now=None):
    """Trabajo «auditoria-enlaces»."""
    from src.venue_feeds import fetch, robots_allows
    job = job or {}; real = fetcher is None; fetcher = fetcher or fetch
    now = now or dt.datetime.now(dt.timezone.utc); today = today or now.date().isoformat()
    initialize(conn)
    try: todo = candidates(conn, today, now, int(job.get('max_paginas', MAX_PAGES)))
    except sqlite3.OperationalError as error: return {'status': 'skipped', 'reason': str(error)}
    pages, locks, guard, results = {}, {}, threading.Lock(), []
    deadline = time.monotonic() + int(job.get('segundos', TIME_BUDGET))

    def get(url):
        with guard:
            if url in pages: return pages[url]
        host = (urlsplit(url).hostname or '').lower()
        with guard: sem = locks.setdefault(host, threading.Semaphore(PER_HOST))
        with sem:
            if real and not robots_allows(url): res = ('robots', '')
            else:
                try: status, _, body = fetcher(url, 15)
                except Exception: status, body = 0, ''
                res = (status, body if status == 200 else '')
            if real: time.sleep(0.5)
        with guard: pages[url] = res
        return res

    def one(item):
        url, source, rid, label, title, start, end = item
        if time.monotonic() > deadline: return
        status, body = get(url)
        if status == 'robots': v, why = 'robots', ''
        elif status != 200: v, why = f'http_{status}', ''
        else: v, why = verdict(body, title, start, end)
        one_day = v == 'ok' and start and start == end
        st = (head_state(body, title) or page_state(body, title)) if one_day else None
        if st and head_state(body, title): st = (st[0], 'encabezado: ' + st[1])
        times = ','.join(page_times(body)) if one_day else ''
        price = page_price(body) if v == 'ok' else ''
        with guard: results.append((url, source, rid, label, v, why, st, times, price))

    with ThreadPoolExecutor(max_workers=WORKERS) as pool: list(pool.map(one, todo))
    stamp = now.isoformat(timespec='seconds'); counts = {}
    with conn:
        for url, source, rid, label, v, why, st, times, price in results:
            state, state_text = st or ('', '')
            prev = conn.execute('SELECT verdict, detail FROM link_audit WHERE url=? AND source=? AND id=?', (url, source, rid)).fetchone()
            conn.execute('''INSERT INTO link_audit(url,source,id,label,verdict,detail,checked_at,state,state_text,page_times,page_price) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(url,source,id) DO UPDATE SET label=excluded.label,verdict=excluded.verdict,detail=excluded.detail,checked_at=excluded.checked_at,
                state=excluded.state,state_text=excluded.state_text,page_times=excluded.page_times,page_price=excluded.page_price''',
                         (url, source, rid, label, v, why, stamp, state, state_text[:240], times, price))
            if prev != (v, why): conn.execute('INSERT INTO link_audit_log VALUES (?,?,?,?,?,?)', (url, source, rid, v, why, stamp))
            if state: counts['estado_' + state] = counts.get('estado_' + state, 0) + 1
            counts[v] = counts.get(v, 0) + 1
    return {'status': 'completed', 'revisados': len(results), 'pendientes': max(0, len(todo) - len(results)), 'veredictos': counts}


def summary(conn, today=None):
    """{fuente: {veredicto: n}} de los enlaces publicados revisados, y ejemplos de los que no llevan al acto."""
    today = today or dt.date.today().isoformat()
    try:
        rows = conn.execute('''SELECT a.source, a.verdict, COUNT(*) FROM link_audit a JOIN source_records r ON r.source=a.source AND r.id=a.id
                               WHERE r.end_date>=? GROUP BY 1, 2''', (today,)).fetchall()
        bad = conn.execute('''SELECT a.source, r.title, r.start_date, a.url, a.verdict, a.detail FROM link_audit a JOIN source_records r ON r.source=a.source AND r.id=a.id
                              WHERE r.end_date>=? AND a.verdict IN ('otro_acto','otra_fecha') ORDER BY a.source, r.start_date''', (today,)).fetchall()
    except sqlite3.OperationalError: return {}, []
    out = {}
    for source, v, n in rows: out.setdefault(source, {})[v] = n
    return out, bad


def _shared_urls(conn):
    """Enlaces que usan dos fichas o más: son listados o portadas, no la página de un acto (laut.es/concert, la cartelera del
    Victòria). Lo que dicen no se atribuye a ninguna ficha."""
    try: return {u for (u,) in conn.execute("SELECT url FROM link_usage GROUP BY url HAVING COUNT(DISTINCT source||':'||id)>=2")}
    except sqlite3.OperationalError: return set()


def page_states(conn, today, max_age_days=9):
    """[(source, id, estado, cita, url)] vigentes: lo que la página del acto anuncia, mirado hace menos de max_age_days."""
    since = (dt.datetime.fromisoformat(today) - dt.timedelta(days=max_age_days)).isoformat() if len(today) == 10 else today
    shared = _shared_urls(conn)
    try:
        rows = conn.execute('''SELECT a.source, a.id, a.state, a.state_text, a.url FROM link_audit a JOIN source_records r ON r.source=a.source AND r.id=a.id
            WHERE a.state<>'' AND a.verdict='ok' AND a.checked_at>=? AND a.checked_at>=? AND r.end_date>=?''', (since, STATE_RULE_SINCE, today)).fetchall()
    except sqlite3.OperationalError: return []
    # La letra pequeña de la venta («refund if this event is rescheduled or cancelled», DICE) no es un aviso.
    return [r for r in rows if r[4] not in shared and not re.search(r'refund|reembols|devoluci', r[3] or '')]


def times_by_record(conn, today, max_age_days=9):
    """{(source, id): (horas de la página del acto, url)} de las fichas de un día cuya página propia se miró hace poco."""
    since = (dt.datetime.fromisoformat(today) - dt.timedelta(days=max_age_days)).isoformat()
    try:
        rows = conn.execute('''SELECT a.source, a.id, a.page_times, a.url, a.label FROM link_audit a JOIN source_records r ON r.source=a.source AND r.id=a.id
            WHERE a.page_times<>'' AND a.verdict='ok' AND a.checked_at>=? AND a.checked_at>=? AND r.end_date>=?''', (since, STATE_RULE_SINCE, today)).fetchall()
    except sqlite3.OperationalError: return {}
    out = {}; shared = _shared_urls(conn)
    for source, rid, times, url, label in rows:
        if url in shared: continue
        if (source, rid) in out and label != 'Página de la fuente': continue
        out[(source, rid)] = (times.split(','), url)
    return out


def price_for(conn, keys, today, max_age_days=9):
    """(precio, url) que da la página del acto de alguna de las fichas (claves «fuente:id»), mirada hace poco; si no, None."""
    since = (dt.datetime.fromisoformat(today) - dt.timedelta(days=max_age_days)).isoformat()
    shared = _shared_urls(conn)
    for key in keys:
        if ':' not in str(key): continue
        src, rid = key.split(':', 1)
        try:
            row = conn.execute("SELECT page_price, url FROM link_audit WHERE source=? AND id=? AND verdict='ok' AND page_price<>'' AND checked_at>=? AND checked_at>=? ORDER BY label", (src, rid, since, PRICE_RULE_SINCE)).fetchone()
        except sqlite3.OperationalError: return None
        if row and row[1] not in shared: return row[0], row[1]
    return None

"""Texto de la web del organizador para fichas de GuiaBCN que no traen texto (20-10-2026).

Unas 600 fichas de GuiaBCN no tienen descripción ni en la página ni en la API del Ajuntament
(«texte» y «resum» vacíos), pero sí el enlace a la web oficial del acto. De esa página se toma la
descripción breve que la propia web publica para compartirla (og:description o meta description),
tal cual, y la ficha la muestra como «Texto de la web del organizador». Decisión de David, 20-10-2026.

Para no poner un texto que no es del acto:
  · no se usan portadas (URL sin ruta), redes sociales ni ticketeras;
  · el texto tiene que tener al menos 60 caracteres y compartir alguna palabra propia con el título
    del acto (en el texto, en el título de la página o en su URL);
  · un texto que la misma web repite para tres actos distintos es el genérico del sitio: no vale.
Se respeta robots.txt; cada enlace se lee una vez (se reintenta a los 30 días si falló).
"""
from __future__ import annotations

import datetime as dt
import json
import html
import re
import sqlite3
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urlsplit

MIN_TEXT = 60
MAX_TEXT = 700
SHORT = 80
# Lo leído antes de esta hora con resultado «corto» o «sin texto» se vuelve a leer en la siguiente pasada:
# el lector anterior cortaba en el primer apóstrofo y no leía el cuerpo de la página (24-10-2026).
REREAD_BEFORE = '2026-10-24T09:00:00+00:00'
# 3-11-2026 (La Violeta, «En Patufet»): las webs WordPress/Divi ponen el título del acto después del texto, y el lector
# del cuerpo, que empieza en el encabezado del título, no leía nada; se quedaba la frase corta de compartir y la IA no
# sabía si era un cuento o títeres. Ahora también lee el bloque de contenido de la entrada. Lo leído antes de esta hora
# con un texto corto se vuelve a leer una vez.
BODY_RULES_SINCE = '2026-11-03T07:00:00+00:00'
SHORT_OK = 300
POST_CONTENT = re.compile(r'<(?:div|section|article)\b[^>]*\b(?:class|id)="[^"]*(?:entry-content|post-content|post_content|gal-post-content)[^"]*"[^>]*>', re.I)
CREDIT = 'la web del organizador'
SKIP_HOSTS = re.compile(r"(?:^|\.)(?:barcelona\.cat|bcn\.cat|instagram\.com|facebook\.com|fb\.me|twitter\.com|x\.com|youtube\.com|youtu\.be|tiktok\.com|linkedin\.com|"
                        r"ticketmaster\.\w+|entradas\.com|eventbrite\.\w+|atrapalo\.com|fever\w*\.com|dice\.fm|wegow\.com|taquilla\.com|tickets\.\w+|"
                        r"oneboxtds\.com|ra\.co|codetickets\.com|entradium\.com|koobin\.com|google\.\w+|goo\.gl|wa\.me|whatsapp\.com|linktr\.ee|mailto)$")
STOP = {'concert', 'concierto', 'espectacle', 'espectaculo', 'exposicio', 'exposicion', 'taller', 'cicle', 'ciclo', 'festival', 'barcelona', 'visita',
        'xerrada', 'presentacio', 'activitat', 'teatre', 'teatro', 'musica', 'dansa', 'cinema', 'familiar', 'infantil', 'amb', 'con', 'per', 'para', 'del', 'dels',
        'les', 'els', 'las', 'los', 'una', 'que', 'the', 'and', 'dels', 'amb', 'sala', 'nova', 'nou', 'gran', 'edicio', 'edicion', 'tots', 'todos', 'tota', 'toda', 'aquest', 'esta', 'este', 'sobre', 'entre', 'més', 'mes', 'cada', 'dues', 'tres', 'partit', 'lliga', 'festa', 'major', 'fiesta', 'dates'}


def _words(text):
    t = unicodedata.normalize('NFKD', str(text or '').lower()).encode('ascii', 'ignore').decode()
    return {w for w in re.findall(r"[a-z0-9]+", t) if len(w) >= 4 and not w.isdigit() and w not in STOP}


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS organizer_texts (source TEXT NOT NULL, id TEXT NOT NULL, url TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
      page_title TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(source, id))""")
    # Lo que los peldaños que aún no se publican habrían encontrado (14-11-2026, ver safe_candidates): para revisarlo a mano.
    conn.execute("""CREATE TABLE IF NOT EXISTS organizer_text_shadow (source TEXT NOT NULL, id TEXT NOT NULL, url TEXT NOT NULL, rung TEXT NOT NULL,
      text TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(source, id))""")


def usable_link(url):
    parts = urlsplit(str(url or ''))
    if parts.scheme not in ('http', 'https') or not parts.netloc: return False
    if SKIP_HOSTS.search(parts.netloc.lower().split(':')[0]): return False
    if parts.path.strip('/') == '' and not parts.query: return False   # una portada describe el sitio, no el acto
    from mvp.catalog import listing_url
    return not listing_url(url)   # ni una lista («/concert», «?pag=cartelera»; auditoría del 3-11-2026, P4)


def page_text(page):
    """(descripción que la web publica para compartir, título de la página). Con src.venue_feeds.meta_tags:
    un apóstrofo («d'exploració») ya no corta el texto (24-10-2026)."""
    from src.venue_feeds import meta_tags
    tags = meta_tags(page)
    text = tags.get('og:description') or tags.get('description') or ''
    title = tags.get('og:title') or tags.get('<title>') or ''
    return ' '.join(text.split()), ' '.join(title.split())


# Texto y foto del cuerpo de la página del acto (24-10-2026), para webs de sala que no publican
# og:description ni og:image (Arts Santa Mònica) o publican una frase corta.
BOILER = re.compile(r"cookie|galetes|newsletter|butllet[ií]|bolet[ií]n|subscriu|suscr[ií]bete|uneix-te|privacitat|privacidad|avís legal|aviso legal|"
                    r"google analytics|tots els drets|todos los derechos|javascript|kit digital|next generation eu|financ?[çc]at per la uni[óo] europea|financiado por la uni[óo]n europea", re.I)
# Párrafo que solo da fecha y hora («Dimarts 03 de novembre de 2026 - 18:30 h - Dimarts 03 de novembre de 2026 - 20:30 h», Ateneu, auditoría
# 10-11-2026): no es descripción, y si es la de otra sesión o de otro acto contradice la ficha. Fecha y hora salen de los datos de la ficha.
_DATE_WORDS = re.compile(r"\b(?:dilluns|dimarts|dimecres|dijous|divendres|dissabte|diumenge|lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo|"
                         r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|gener|febrer|mar[çc]|abril|maig|juny|juliol|agost|setembre|octubre|"
                         r"novembre|desembre|enero|febrero|marzo|mayo|junio|julio|agosto|septiembre|noviembre|diciembre|january|february|march|april|"
                         r"may|june|july|august|september|october|november|december|de|del|d|i|y|and|a|al|les|las|h|hores|horas|hrs|from|to)\b|\d+", re.I)


def date_only(para):
    """¿El párrafo es solo fechas y horas? (lo que queda sin días, meses, números ni enlaces son como mucho 3 letras)."""
    return len(re.sub(r"[\W_]+", '', _DATE_WORDS.sub(' ', para))) <= 3


def clean_text(text):
    """Quita de un texto ya guardado los párrafos de pie de web y los que solo dan fechas (ver date_only y BOILER)."""
    paras = [p for p in re.split(r'\n\s*\n', text or '') if p.strip()]
    keep = [p for p in paras if not BOILER.search(p) and not date_only(p)]
    return '\n\n'.join(keep) if keep != paras else text
SKIP_TAGS = {'script', 'style', 'noscript', 'svg', 'template', 'nav', 'footer', 'header', 'aside', 'form', 'button', 'select'}
BAD_IMAGE = re.compile(r"logo|icon|sprite|avatar|placeholder|blank|pixel|banner-cookie|\.svg(?:\?|$)|\.gif(?:\?|$)", re.I)


# Aviso de cookies o de consentimiento (14-11-2026): sus párrafos van después del título y no son del acto (Jamboree:
# «Aquest lloc web utilitza Google Analytics…»). Se salta el bloque entero, contando solo contenedores (siempre se cierran).
COOKIE_BOX = re.compile(r'cookie|gdpr|consent|galetes', re.I)   # «cmp» no: es el prefijo de los componentes de AEM (Arts Santa Mònica)
_BOXES = {'div', 'section', 'aside', 'article', 'dialog'}


class _Body(HTMLParser):
    """Párrafos (<p>) y fotos (<img>) del contenido, a partir del encabezado que lleva el título del acto."""
    def __init__(self, title_words):
        super().__init__(convert_charrefs=True)
        self.words = title_words; self.skip = 0; self.heading = None; self.started = False
        self.para = None; self.paras = []; self.images = []; self.has_main = False; self.in_main = 0; self.cookie = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or '') for k, v in attrs if k}
        if self.cookie:
            if tag in _BOXES: self.cookie += 1
            return
        if tag in _BOXES and COOKIE_BOX.search(a.get('class', '') + ' ' + a.get('id', '')): self.cookie = 1; return
        if tag in SKIP_TAGS: self.skip += 1; return
        if self.skip: return
        if tag in ('main', 'article'): self.has_main = True; self.in_main += 1
        if tag in ('h1', 'h2'): self.heading = []
        elif tag == 'p': self.para = []
        elif tag == 'br' and self.para is not None: self.para.append(' ')
        elif tag == 'img' and self.started:
            src = a.get('src') or a.get('data-src') or ''
            if src and not src.startswith('data:') and not BAD_IMAGE.search(src): self.images.append(src)

    def handle_endtag(self, tag):
        if self.cookie:
            if tag in _BOXES: self.cookie -= 1
            return
        if tag in SKIP_TAGS:
            if self.skip: self.skip -= 1
            return
        if self.skip: return
        if tag in ('main', 'article') and self.in_main: self.in_main -= 1
        if tag in ('h1', 'h2') and self.heading is not None:
            if self.words & _words(''.join(self.heading)): self.started = True
            self.heading = None
        elif tag == 'p' and self.para is not None:
            if self.started: self.paras.append(' '.join(''.join(self.para).split()))
            self.para = None

    def handle_data(self, data):
        if self.skip or self.cookie: return
        if self.heading is not None: self.heading.append(data)
        if self.para is not None: self.para.append(data)


def body_text(page, title, limit=MAX_TEXT):
    """(texto, imagen) del cuerpo de la página del acto: los párrafos de 80 caracteres o más que siguen al
    encabezado con el título, tal cual y en su orden, hasta ``limit``; y su primera foto. Nada si la página
    no tiene un encabezado con palabras propias del título (entonces no sabemos qué parte es del acto)."""
    p = _Body(_words(title))
    try: p.feed(page or '')
    except Exception: pass
    paras = p.paras or post_content_paragraphs(page)
    out = []
    for para in paras:
        if len(para) < 80 or BOILER.search(para) or date_only(para) or para in out: continue
        if out and len('\n\n'.join(out + [para])) > limit: break
        out.append(para)
    return '\n\n'.join(out)[:limit], (p.images[0] if p.images else '')


def post_content_paragraphs(page):
    """Párrafos (<p>) del bloque de contenido de una entrada de WordPress (entry-content, post_content…), cuando la
    página no tiene el encabezado con el título antes del texto."""
    m = POST_CONTENT.search(page or '')
    if not m: return []
    chunk = page[m.end():m.end() + 30000]
    end = re.search(r'</article>|<footer\b', chunk, re.I)
    if end: chunk = chunk[:end.start()]
    out = []
    for raw in re.findall(r'<p\b[^>]*>(.*?)</p>', chunk, re.S | re.I):
        text = html.unescape(re.sub(r'<[^>]+>', ' ', re.sub(r'<br\s*/?>', ' ', raw, flags=re.I)))
        text = ' '.join(text.split())
        if text: out.append(text)
    return out


def jsonld_text(page, title):
    """Descripción del schema.org Event de la página que es este acto (suele ser más completa que og:description)."""
    from src.venue_feeds import jsonld_events
    import html as _h
    words = _words(title)
    for node in jsonld_events(page or ''):
        if words & _words(str(node.get('name') or '')):
            # Algunas webs guardan el HTML escapado («&lt;p&gt;», Jamboree) o códigos de WordPress sin interpretar
            # («[et_pb_section …]»): primero se desescapa, luego se quitan etiquetas y códigos (14-11-2026).
            text = re.sub(r'<[^>]+>', ' ', _h.unescape(str(node.get('description') or '')))
            text = re.sub(r'\[/?[a-z]+_[a-z0-9_]*[^\]]*\]', ' ', text)
            return ' '.join(_h.unescape(text).split())
    return ''


def candidates(conn, limit, today=None):
    today = (today or dt.date.today()).isoformat()
    retry = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat(timespec='seconds')
    out = []
    # Agendas de sala leídas con IA (23-10-2026): el listado no trae texto; la página propia del acto sí.
    try:
        own = conn.execute("""SELECT r.source, r.id, r.title, r.source_url FROM source_records r
            LEFT JOIN organizer_texts o ON o.source=r.source AND o.id=r.id
            WHERE r.source LIKE 'venue_ia_%' AND r.end_date>=? AND r.eligibility<>'exclude'
              AND COALESCE(json_extract(r.raw_json,'$.loagendo.description'),'')=''
              AND (o.id IS NULL OR (o.status<>'ok' AND (o.fetched_at<? OR (o.status IN ('corto','sin_texto') AND o.fetched_at<?)))
                   OR (o.status='ok' AND length(o.text)<? AND o.fetched_at<?))
            ORDER BY r.start_date LIMIT ?""", (today, retry, REREAD_BEFORE, SHORT_OK, BODY_RULES_SINCE, limit * 3)).fetchall()
    except sqlite3.DatabaseError: own = []
    # Agendas propias de sala que no son de IA (Palau, Sala VOL, Nau Bostik…) sin texto (26-10-2026).
    try:
        own += [r for r in conn.execute("""SELECT r.source, r.id, r.title, r.source_url FROM source_records r
            JOIN listing_projections l ON l.source=r.source AND l.id=r.id
            LEFT JOIN organizer_texts o ON o.source=r.source AND o.id=r.id
            WHERE r.source LIKE 'venue_%' AND r.source NOT LIKE 'venue_ia_%' AND r.end_date>=? AND r.eligibility<>'exclude'
              AND COALESCE(json_extract(l.projection_json,'$.has_description'),0)=0
              AND (o.id IS NULL OR (o.status<>'ok' AND o.fetched_at<?))
            ORDER BY r.start_date LIMIT ?""", (today, retry, limit * 3)) if _first_party(r[0])]
    except sqlite3.DatabaseError: pass
    for source, rid, title, url in own:
        # El enlace es la página del acto en la web de la propia sala: no hace falta que la URL lleve el título
        # (ID numéricos, 26-10-2026); que el texto sea del acto se comprueba al leerla (no_es_del_acto).
        if usable_link(url): out.append((source, rid, title, url))
        if len(out) >= limit: return out
    try:
        rows = conn.execute("""SELECT r.source, r.id, r.title, e.description, e.links_json FROM source_records r
            JOIN source_enrichments e ON e.source=r.source AND e.id=r.id
            LEFT JOIN organizer_texts o ON o.source=r.source AND o.id=r.id
            WHERE r.source='guiabcn' AND r.end_date>=? AND r.eligibility<>'exclude'
              AND NOT EXISTS (SELECT 1 FROM source_records t WHERE t.source='opendatabcn_agenda' AND t.id=r.id)
              AND length(trim(COALESCE(e.description,'')))<?
              AND (o.id IS NULL OR (o.status<>'ok' AND (o.fetched_at<? OR (o.status IN ('corto','sin_texto') AND o.fetched_at<?))))
            ORDER BY r.start_date LIMIT ?""", (today, SHORT, retry, REREAD_BEFORE, limit * 3)).fetchall()
    except sqlite3.DatabaseError: rows = []
    for source, rid, title, desc, links in rows:
        try: links = json.loads(links or '[]')
        except ValueError: links = []
        # Los enlaces oficiales de GuiaBCN son {label, url}; primero la web del acto, luego el resto.
        items = [(l.get('label', ''), l.get('url', '')) if isinstance(l, dict) else ('', l) for l in links if isinstance(l, (dict, str))]
        items.sort(key=lambda x: 0 if re.search(r'web', str(x[0]), re.I) else 1)
        url = next((u for _, u in items if usable_link(u)), '')
        if url: out.append((source, rid, title, url))
        if len(out) >= limit: break
    return out


# ---------- Completar fichas de cualquier fuente (14-11-2026, David) ----------
# Lo de arriba cubre las agendas de sala y GuiaBCN. Quedaban fuera las ticketeras y directorios (Dice, Eventbrite, Songkick,
# Conciertos.club…), las demás fuentes y, en todas, las descripciones que la fuente recorta («…»: 398 de las 453 de Dice).
# Para esas fichas se lee su propia página y, de momento, solo se publica el peldaño seguro: la descripción del schema.org
# Event cuyo nombre es el título de la ficha. Prueba sobre 200 fichas (docs del proyecto, completitud-fichas-2026-11-14):
# de ese peldaño solo se coló el texto del local en Dice, que se evita con la regla de repetición de run(). Lo que darían
# los otros peldaños (texto para compartir, párrafos bajo el título) se guarda en organizer_text_shadow SIN publicarlo,
# para que David revise una muestra antes de abrirlos.
SAFE_LIMIT = 150
SAFE_MIN = 80
SAFE_MAX = 2000
CUT = re.compile(r"(\.\.\.|…)\s*$")
_SOCIAL = re.compile(r"(?:^|\.)(?:instagram\.com|facebook\.com|fb\.me|twitter\.com|x\.com|youtube\.com|youtu\.be|tiktok\.com|linkedin\.com|wa\.me|bit\.ly)$", re.I)


def own_page(url):
    """La página del acto en su propia fuente (puede ser una ticketera: es SU ficha): ni portada, ni lista, ni red social."""
    parts = urlsplit(str(url or ''))
    if parts.scheme != 'https' or not parts.netloc or _SOCIAL.search(parts.netloc.lower().split(':')[0]): return False
    if parts.path.strip('/') == '' and not parts.query: return False
    from mvp.catalog import listing_url
    return not listing_url(url)


def safe_candidates(conn, limit=SAFE_LIMIT, today=None):
    """[(fuente, id, título, dirección, descripción actual)] de fichas vigentes sin descripción o con ella recortada, de las
    fuentes que candidates() no mira. Las ya miradas no se repiten hasta pasado un mes."""
    today = (today or dt.date.today()).isoformat()
    retry = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat(timespec='seconds')
    try:
        rows = conn.execute("""SELECT r.source, r.id, r.title, r.source_url, COALESCE(json_extract(r.raw_json,'$.loagendo.description'),'') FROM source_records r
            JOIN listing_projections l ON l.source=r.source AND l.id=r.id
            LEFT JOIN organizer_texts o ON o.source=r.source AND o.id=r.id
            WHERE r.source NOT LIKE 'venue_ia_%' AND r.source<>'guiabcn' AND r.end_date>=? AND r.eligibility<>'exclude' AND r.source_url LIKE 'https://%'
              AND (COALESCE(json_extract(l.projection_json,'$.has_description'),0)=0
                   OR COALESCE(json_extract(r.raw_json,'$.loagendo.description'),'') LIKE '%…' OR COALESCE(json_extract(r.raw_json,'$.loagendo.description'),'') LIKE '%...')
              AND (o.id IS NULL OR (o.status<>'ok' AND o.fetched_at<?))
            ORDER BY r.start_date LIMIT ?""", (today, retry, limit * 3)).fetchall()
    except sqlite3.DatabaseError: return []
    return [r for r in rows if own_page(r[3])][:limit]


def safe_text(page, title, current=''):
    """(texto, estado) del peldaño seguro. Estados: ok · sin_schema · cortado · no_mejora."""
    text = jsonld_text(page, title)
    if len(text) < SAFE_MIN: return '', 'sin_schema'
    if CUT.search(text): return '', 'cortado'
    if len(text) <= len((current or '').strip()) + 40: return '', 'no_mejora'
    if len(text) > SAFE_MAX:   # se corta en el final de la última frase que cabe, nunca a media frase
        cut = max(text.rfind('. ', 0, SAFE_MAX), text.rfind('! ', 0, SAFE_MAX), text.rfind('? ', 0, SAFE_MAX))
        text = text[:cut + 1] if cut > SAFE_MAX // 2 else text[:SAFE_MAX]
    return text, 'ok'


def shadow_text(page, title):
    """(peldaño, texto) que darían los peldaños que aún no se publican, o ('', '')."""
    og, ptitle = page_text(page)
    words = _words(title)
    if len(og) >= SAFE_MIN and not CUT.search(og) and words & (_words(og) | _words(ptitle)): return 'og:description', og[:SAFE_MAX]
    body = body_text(page, title, SAFE_MAX)[0]
    if len(body) >= SAFE_MIN: return 'cuerpo', body
    return '', ''


def _first_party(source):
    from src.dedupe import first_party
    return first_party(source)


# Información práctica de la página (cómo llegar, horario del museo, compra de entradas): no describe el acto.
PRACTICAL = re.compile(r"p[aà]rquing|parking|aparcament|aparcamiento|com arribar|c[oó]mo llegar|transport p[uú]blic|\bmetro\b|autob[uú]s|"
                       r"obert de|abierto de|horari d['’]obertura|horario de apertura|prepara la teva visita|prepara tu visita|"
                       r"comprar entrades|comprar entradas|\bhorari\b|\bhorario\b|\bpreu\b|\bprecio\b|iva incl|accessibilitat|accesibilidad", re.I)


def excerpt_paragraphs(excerpt, title):
    """Párrafos del acto en el texto ya leído de su página oficial (official_pages.excerpt, una línea por bloque):
    las líneas largas con frases, sin menús, avisos de cookies ni textos legales; tal cual, sin reescribir."""
    out = []
    for line in str(excerpt or '').split('\n'):
        line = ' '.join(line.split())
        if len(line) < 90 or len(line.split()) < 12 or BOILER.search(line) or PRACTICAL.search(line) or line.isupper(): continue
        if not re.search(r"[.!?…»)]$", line): continue
        out.append(line)
        if sum(len(x) for x in out) >= MAX_TEXT: break
    text = ' '.join(out)[:MAX_TEXT]
    head = str(excerpt or '').split('\n', 1)[0]
    return text if len(text) >= MIN_TEXT and _words(title) & (_words(text) | _words(head)) else ''


def from_official_pages(conn):
    """Sin red (26-10-2026): para las fichas sin texto aceptado, los párrafos del acto en la página oficial que
    official_dates ya leyó para la hora y el precio. Mismos filtros; el genérico del sitio se descarta en run()."""
    try:
        rows = conn.execute("""SELECT p.source, p.id, p.url, p.excerpt, r.title FROM official_pages p
            JOIN source_records r ON r.source=p.source AND r.id=p.id
            LEFT JOIN organizer_texts o ON o.source=p.source AND o.id=p.id
            WHERE p.status='ok' AND p.excerpt<>'' AND r.end_date>=date('now') AND (o.id IS NULL OR o.status<>'ok')""").fetchall()
    except sqlite3.DatabaseError: return 0
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'); n = 0
    with conn:
        for source, rid, url, excerpt, title in rows:
            text = excerpt_paragraphs(excerpt, title)
            if not text or not usable_link(url): continue
            conn.execute("""INSERT INTO organizer_texts(source,id,url,text,page_title,status,fetched_at) VALUES(?,?,?,?,?,'ok',?)
                ON CONFLICT(source,id) DO UPDATE SET url=excluded.url,text=excluded.text,page_title=excluded.page_title,status='ok',fetched_at=excluded.fetched_at""",
                         (source, rid, url, text, str(excerpt).split('\n', 1)[0][:300], now)); n += 1
    return n


def promote_body_shadow(conn):
    """Los párrafos del cuerpo anotados antes de abrir ese peldaño (14-11) pasan a publicarse con los mismos filtros, sin esperar
    a que la página se vuelva a leer. Solo donde la ficha aún no tiene texto aceptado."""
    rows = conn.execute("""SELECT s.source, s.id, s.url, s.text, r.title FROM organizer_text_shadow s JOIN source_records r ON r.source=s.source AND r.id=s.id
        LEFT JOIN organizer_texts o ON o.source=s.source AND o.id=s.id WHERE s.rung='cuerpo' AND COALESCE(o.status,'')<>'ok'""").fetchall()
    n = 0
    with conn:
        for source, rid, url, text, title in rows:
            if CUT.search(text) or PRACTICAL.search(text[:40]) or not (_words(title) & _words(text)): continue
            if conn.execute("SELECT COUNT(DISTINCT url) FROM organizer_text_shadow WHERE text=?", (text,)).fetchone()[0] >= 2: continue
            conn.execute("""INSERT INTO organizer_texts(source,id,url,text,page_title,status,fetched_at) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(source,id) DO UPDATE SET url=excluded.url,text=excluded.text,status=excluded.status,fetched_at=excluded.fetched_at""",
                         (source, rid, url, text, '', 'ok', dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'))); n += 1
    return n


def run(conn, limit=150, fetcher=None, timeout=15, today=None):
    from src.venue_feeds import fetch, robots_allows
    import time
    initialize(conn); fetcher = fetcher or fetch
    reused = from_official_pages(conn)
    promote_body_shadow(conn)
    found = ok = images = 0; pages = {}
    todo = [(s, i, t, u, None) for s, i, t, u in candidates(conn, limit, today)]
    seen = {(s, i) for s, i, *_ in todo}
    todo += [(s, i, t, u, cur or '') for s, i, t, u, cur in safe_candidates(conn, SAFE_LIMIT, today) if (s, i) not in seen]
    safe_ok = shadowed = 0; safe_texts = set(); now_iso = lambda: dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
    for source, rid, title, url, current in todo:
        status, text, ptitle = 'sin_texto', '', ''
        try:
            if fetcher is fetch and not robots_allows(url): status = 'robots'
            else:
                # Una obra con funciones diarias son varias fichas con la misma página: se lee una vez por pasada.
                if url not in pages: pages[url] = fetcher(url, timeout)
                st, final, page = pages[url]
                if st != 200: status = f'http_{st}'
                elif current is not None:   # cualquier fuente: solo el peldaño seguro; lo demás, anotado sin publicar
                    text, status = safe_text(page, title, current)
                    if status == 'ok': ok += 1; safe_ok += 1; safe_texts.add(text)
                    else:
                        rung, other = shadow_text(page, title)
                        # Segundo peldaño abierto (15-11-2026, auditoría de calidad, revisada la muestra): los párrafos del
                        # cuerpo de la página, si nombran el acto y no empiezan por datos prácticos. El texto para compartir
                        # (og:description) sigue sin publicarse: en GuiaBCN es «Quan… On… Tel.» y en Conciertos.club, un reclamo.
                        if rung == 'cuerpo' and other and len(other) > len(current.strip()) + 40 and not CUT.search(other) \
                                and not PRACTICAL.search(other[:40]) and _words(title) & _words(other):
                            text, status = other, 'ok'; ok += 1; safe_ok += 1; safe_texts.add(text)
                        elif other and len(other) > len(current.strip()) + 40:
                            with conn: conn.execute('INSERT OR REPLACE INTO organizer_text_shadow(source,id,url,rung,text,fetched_at) VALUES(?,?,?,?,?,?)', (source, rid, url, rung, other, now_iso()))
                            shadowed += 1
                else:
                    text, ptitle = page_text(page)
                    if source.startswith('venue_ia_'):
                        # La página propia del acto: su schema.org o, si no, sus párrafos, cuando dicen más.
                        longer = jsonld_text(page, title)
                        body, body_image = body_text(page, title)
                        for candidate in (longer, body):
                            if len(candidate) > len(text): text = candidate
                        # Imagen que la sala pone para compartir el acto, con su crédito, si la ficha no tiene; si la
                        # página no la declara (og:image), la primera foto del contenido del acto (24-10-2026).
                        from src.venue_feeds import og_meta
                        from urllib.parse import urljoin
                        image = og_meta(page).get('og:image', '') or (urljoin(final or url, body_image) if body_image else '')
                        if image.startswith(('https://', 'http://')) and not conn.execute('SELECT 1 FROM media_assets WHERE source=? AND id=?', (source, rid)).fetchone():
                            from src.media import register
                            venue = conn.execute('SELECT venue FROM source_venues WHERE source=? AND id=? ORDER BY seq LIMIT 1', (source, rid)).fetchone()
                            with conn: register(conn, source, rid, image, alt=title, credit=venue[0] if venue else '')
                            images += 1
                    if len(text) < MIN_TEXT: status = 'corto'
                    elif PRACTICAL.search(text[:40]): status = 'no_es_del_acto'  # «COMPRAR ENTRADES…», «Horari…» (26-10-2026)
                    elif not (_words(title) & (_words(text) | _words(ptitle) | _words(urlsplit(final or url).path.replace('-', ' ')))): status = 'no_es_del_acto'
                    else: status = 'ok'; ok += 1
            if fetcher is fetch and len(pages) and url == list(pages)[-1]: time.sleep(0.5)
        except Exception as error:
            status = 'error: ' + type(error).__name__
        found += 1
        with conn:
            conn.execute("""INSERT INTO organizer_texts(source,id,url,text,page_title,status,fetched_at) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(source,id) DO UPDATE SET url=excluded.url,text=excluded.text,page_title=excluded.page_title,status=excluded.status,fetched_at=excluded.fetched_at""",
                         (source, rid, url, text if current is not None else text[:MAX_TEXT], ptitle[:300], status, dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')))
    # Texto genérico del sitio: el mismo para tres actos distintos de la misma web.
    with conn:
        conn.execute("""UPDATE organizer_texts SET status='generico_del_sitio' WHERE status='ok' AND text IN (
            SELECT text FROM organizer_texts WHERE status='ok' GROUP BY text HAVING COUNT(DISTINCT url)>=3)""")
    # Peldaño seguro: el mismo texto en dos páginas distintas es el del local o el del ciclo, no el del acto (Dice: «In the
    # heart of Barcelona, Les Enfants Brillants…»). Con dos basta: aquí no hay comprobación de título sobre el texto.
    generic = 0
    for text in safe_texts:
        if conn.execute("SELECT COUNT(DISTINCT url) FROM organizer_texts WHERE status='ok' AND text=?", (text,)).fetchone()[0] >= 2:
            with conn: generic += conn.execute("UPDATE organizer_texts SET status='generico_del_sitio' WHERE status='ok' AND text=?", (text,)).rowcount
    return {'status': 'completed', 'attempted': found, 'with_text': ok, 'images': images, 'from_official_pages': reused,
            'cualquier_fuente': {'con_texto': safe_ok, 'genericos': generic, 'anotados_sin_publicar': shadowed}}


def texts(conn):
    """{(source, id): (texto, url)} aceptados, sin los que son de otro acto (ver foreign)."""
    try: rows = conn.execute("SELECT source,id,text,url FROM organizer_texts WHERE status='ok' AND text<>''").fetchall()
    except sqlite3.DatabaseError: return {}
    try: titles = conn.execute("SELECT source,id,title FROM source_records WHERE source IN (SELECT DISTINCT source FROM organizer_texts WHERE status='ok')").fetchall()
    except sqlite3.DatabaseError: titles = []
    bad = foreign(rows, titles)
    out = {}
    for s, i, t, u in rows:
        if (s, i) in bad: continue
        t = clean_text(t)   # textos leídos antes del 10-11-2026 con el pie de la web o una fecha suelta
        if len(t) >= MIN_TEXT: out[(s, i)] = (t, u)
    return out


def foreign(rows, titles):
    """{(source, id)} cuyo texto es el de OTRO acto de la misma fuente (27-10-2026).

    La página del acto puede traer, debajo, tarjetas de «También te puede interesar»: la ficha del Institut français
    «Le grand tour en Italie» de Ferrante Ferranti cogió el texto del «Atelier théâtre d'octobre à juin». La
    comprobación de siempre (palabras del título en el texto, el título de la página o la URL) pasaba por la URL.
    Ahora: si el texto no comparte ninguna palabra propia con su título y sí contiene todas las de otro acto de la
    misma fuente (al menos tres), es de ese otro acto y no se usa. Un texto que no nombra nada (una sinopsis) se queda."""
    by_source = {}
    for s, i, t in titles:
        w = _words(t)
        if len(w) >= 3: by_source.setdefault(s, []).append((i, w))   # con dos («Galder Varas») sale el nombre de alguien del reparto
    own = {(s, i): _words(t) for s, i, t in titles}
    out = set()
    for s, i, text, _ in rows:
        tw = _words(text)
        if own.get((s, i), set()) & tw: continue
        for other, w in by_source.get(s, []):
            if other != i and w <= tw and not (w <= own.get((s, i), set())): out.add((s, i)); break
    return out

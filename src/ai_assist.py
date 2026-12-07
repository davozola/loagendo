"""Ayuda de IA (Claude API) para los casos que las reglas no resuelven (20-10-2026).

Dos tareas, ambas con salida cerrada (nunca texto que acabe en la web):
  · categoria: fichas pendientes, ambiguas o solo «probables» → una de las 8 categorías,
    «excluida» o «pendiente», con confianza y motivo.
  · duplicado: pares candidatos que las reglas no fusionan → «mismo», «distinto» o «sesion».

Trazabilidad: cada respuesta se guarda en ``ai_suggestions`` con el modelo, la versión del prompt
y la huella de lo que se le enseñó; si la ficha cambia, la respuesta deja de valer. Prioridad:
corrección editorial > regla fuerte > IA (confianza alta) > regla débil. Decisión de David
(20-10-2026): aplicar automáticamente con confianza alta; sin tope de gasto (se vigila el uso,
que queda anotado por lote en ``ai_batches``).

Coste: modelo Haiku, API de lotes (mitad de precio), instrucciones en caché y 40 fichas por
petición. Clave: ANTHROPIC_API_KEY en .env (o variable de entorno). Sin clave, no hace nada.
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

from src.network import tls_context

ROOT = Path(__file__).resolve().parents[1]
API = 'https://api.anthropic.com/v1'
MODEL = 'claude-haiku-5-5'
PROMPT_VERSION = {'estructura': 2, 'categoria': 2, 'duplicado': 2, 'datos': 1, 'descripcion': 1, 'familia': 1, 'traduccion': 1, 'traduccion_en': 2, 'traduccion_es': 2, 'estilo': 1, 'estilo2': 1}   # 2 (1-11-2026): campo «translation»; las copias del original se repiden
APPLY_CATEGORY = 0.8      # confianza mínima para que la IA decida la categoría
APPLY_DUPLICATE = 0.85    # confianza mínima para fusionar dos fichas
ITEMS_PER_REQUEST = 40
MAX_REQUESTS_PER_BATCH = 150
# Textos largos (traducciones): grupos pequeños para que la respuesta no se corte, y más peticiones por lote.
CHUNK = {'traduccion': 8, 'traduccion_en': 8, 'traduccion_es': 8}
MAX_REQUESTS = {'traduccion_en': 400, 'traduccion_es': 400, 'estilo2': 5}   # estilo2: segundo paso con Opus, con tope (src/ai_style.MAX_REQUESTS_2)

CATEGORY_KEYS = ['musica', 'escena', 'cine', 'arte', 'charlas', 'talleres', 'fiestas', 'deporte', 'excluida', 'pendiente']

SYSTEM_CATEGORY = """Clasificas actividades de la agenda cultural de Barcelona (Brollant) en UNA categoría según su naturaleza.
Categorías:
- musica: conciertos, recitales, sesiones de DJ, clubbing, audiciones, coros, ópera en concierto.
- escena: teatro, danza, circo, títeres, magia, monólogos y comedia, musicales, cuentacuentos y narración oral.
- cine: proyecciones, ciclos de cine, cortometrajes, documentales.
- arte: exposiciones (todas: de arte, historia, ciencia, fotografía), inauguraciones, instalaciones, performance artística.
- charlas: conferencias, debates, presentaciones de libros, clubes de lectura, recitales de poesía, visitas guiadas, rutas e itinerarios.
- talleres: talleres, cursos, clases, actividades participativas, juegos y gincanas, catas y cocina, grupos comunitarios de barrio.
- fiestas: fiestas mayores y populares, castañadas, mercados, ferias, ferias de artesanía, correfocs, sardanas, bailes populares.
- deporte: competiciones y partidos, carreras populares, caminatas deportivas.
- excluida: no es un plan de agenda cultural: servicios (punto TIC, asesoramiento, orientación laboral o de estudios), campañas y recogidas solidarias, convocatorias y premios, grupos de apoyo (duelo, demencia, salud), ocio social o profesional (citas, intercambio de idiomas, pub crawls, networking, ferias de empleo, congresos), productos de ticketera.
- pendiente: no hay información suficiente para decidir.
Reglas: una visita o un taller dentro de una exposición es charlas o talleres, no arte. Una sesión dentro de un festival o ciclo se clasifica por la actividad, no por el festival. Usa solo lo que dicen los datos; no supongas. Confianza entre 0 y 1: por encima de 0.8 solo si el dato lo deja claro. El motivo, como máximo 12 palabras.
Recibes una lista JSON de fichas (n, título, sala, categoría de la fuente, tipo, extracto). Responde con la herramienta clasificar, una entrada por ficha."""

SYSTEM_DUPLICATE = """Comparas pares de fichas de una agenda cultural de Barcelona que vienen de fuentes distintas y decides si son el mismo acto.
- mismo: el mismo acto en la misma fecha y lugar (pueden diferir el título, la hora de puertas o el formato del nombre).
- distinto: actos diferentes (otra obra, otro artista, otra sesión u otro día).
- sesion: una ficha es el festival, ciclo o programa y la otra una sesión dentro de él.
Usa solo los datos. Confianza entre 0 y 1; por encima de 0.85 solo si es inequívoco. Motivo, como máximo 12 palabras.
Recibes una lista JSON de pares (n, a, b). Responde con la herramienta comparar, una entrada por par."""

TOOL_CATEGORY = {'name': 'clasificar', 'description': 'Devuelve la categoría de cada ficha.',
                 'input_schema': {'type': 'object', 'required': ['fichas'], 'properties': {'fichas': {'type': 'array', 'items': {
                     'type': 'object', 'required': ['n', 'categoria', 'confianza', 'motivo'],
                     'properties': {'n': {'type': 'integer'}, 'categoria': {'type': 'string', 'enum': CATEGORY_KEYS},
                                    'confianza': {'type': 'number'}, 'motivo': {'type': 'string'}}}}}}}
TOOL_DUPLICATE = {'name': 'comparar', 'description': 'Devuelve el veredicto de cada par.',
                  'input_schema': {'type': 'object', 'required': ['pares'], 'properties': {'pares': {'type': 'array', 'items': {
                      'type': 'object', 'required': ['n', 'veredicto', 'confianza', 'motivo'],
                      'properties': {'n': {'type': 'integer'}, 'veredicto': {'type': 'string', 'enum': ['mismo', 'distinto', 'sesion']},
                                     'confianza': {'type': 'number'}, 'motivo': {'type': 'string'}}}}}}}
def _parse_category(row, payload):
    if row.get('categoria') not in CATEGORY_KEYS: return None
    return row['categoria'], _conf(row), str(row.get('motivo') or '')[:300]


def _parse_duplicate(row, payload):
    if row.get('veredicto') not in ('mismo', 'distinto', 'sesion'): return None
    return row['veredicto'], _conf(row), str(row.get('motivo') or '')[:300]


def _parse_datos(row, payload):
    from src.ai_extract import verify
    start, end = (payload.get('fechas') or ['', ''])[:2]
    kept, dropped = verify(row, payload.get('texto') or '', start or '', end or start or '')
    return json.dumps(kept, ensure_ascii=False), 1.0, f'{len(dropped)} datos descartados por no pasar la comprobación de cita' if dropped else ''


def _conf(row):
    try: return max(0.0, min(1.0, float(row.get('confianza'))))
    except (TypeError, ValueError): return 0.0


def _tasks():
    from src import ai_extract, ai_describe, ai_family, ai_structure, ai_style, ai_translate
    return {'estilo': (ai_style.SYSTEM, ai_style.TOOL, 'fichas', ai_style.parse),     # estilo de música, paso 1 con Haiku (14-11-2026)
            'estilo2': (ai_style.SYSTEM, ai_style.TOOL, 'fichas', ai_style.parse),    # paso 2 con Opus: lo que el 1 deja sin clasificar
            'familia': (ai_family.SYSTEM, ai_family.TOOL, 'fichas', ai_family.parse),
            'estructura': (ai_structure.SYSTEM, ai_structure.TOOL, 'fichas', ai_structure.parse),   # fichas largas: formato, categoría y sesiones (2-11-2026)
            'categoria': (SYSTEM_CATEGORY, TOOL_CATEGORY, 'fichas', _parse_category),
            'duplicado': (SYSTEM_DUPLICATE, TOOL_DUPLICATE, 'pares', _parse_duplicate),
            'datos': (ai_extract.SYSTEM, ai_extract.TOOL, 'fichas', _parse_datos),
            'descripcion': (ai_describe.SYSTEM, ai_describe.TOOL, 'fichas', ai_describe.parse),
            'traduccion': (ai_translate.SYSTEM, ai_translate.TOOL, 'items', ai_translate.parse),  # la muestra (23-10-2026)
            **{f'traduccion_{lang}': (ai_translate.system_for(lang), ai_translate.tool_for(lang), 'items', ai_translate.parser_for(lang)) for lang in ai_translate.TARGETS}}


def load_key(env_path=None):
    if os.environ.get('ANTHROPIC_API_KEY'): return os.environ['ANTHROPIC_API_KEY'].strip()
    path = Path(env_path) if env_path else ROOT / '.env'
    try:
        for line in path.read_text(encoding='utf-8').splitlines():
            key, _, value = line.partition('=')
            if key.strip() == 'ANTHROPIC_API_KEY': return value.strip().strip('"').strip("'")
    except OSError:
        pass
    return ''


def initialize(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS ai_suggestions (
      task TEXT NOT NULL, item TEXT NOT NULL, input_hash TEXT NOT NULL, model TEXT NOT NULL, prompt_version INTEGER NOT NULL,
      answer TEXT NOT NULL, confidence REAL NOT NULL, reason TEXT NOT NULL DEFAULT '', batch_id TEXT, created_at TEXT NOT NULL,
      PRIMARY KEY(task,item));
    CREATE TABLE IF NOT EXISTS ai_suggestion_log (
      task TEXT NOT NULL, item TEXT NOT NULL, input_hash TEXT NOT NULL, model TEXT NOT NULL, prompt_version INTEGER NOT NULL,
      answer TEXT NOT NULL, confidence REAL NOT NULL, reason TEXT NOT NULL DEFAULT '', batch_id TEXT, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ai_batches (
      batch_id TEXT PRIMARY KEY, task TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL, items_json TEXT NOT NULL,
      created_at TEXT NOT NULL, ended_at TEXT, usage_json TEXT, error TEXT);
    -- Descripciones publicadas que se pueden traducir: las deja la exportación (src/publish_static.py) con
    -- la marca de la última; la traducción las recoge de aquí porque el listado no lleva el texto entero.
    CREATE TABLE IF NOT EXISTS ai_translation_texts (
      item TEXT PRIMARY KEY, text TEXT NOT NULL, seen_at TEXT NOT NULL);
    """)


def _now(): return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def _hash(payload): return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


def _input_hash(task, payload):
    """Huella de lo que vio la IA, con la que se sabe si su respuesta sigue valiendo. En la categoría no cuenta la sala
    (24-11-2026): las agendas leídas con IA a veces cambian el nombre del lugar de una lectura a otra («CCCB» y luego «Pensament
    crític per a adolescents», World Press Photo) y la respuesta dejaba de valer aunque título, tipo y extracto fueran los mismos:
    13 fichas con categoría de confianza alta seguían pendientes y fuera de la web. La sala se le sigue enseñando a la IA."""
    if task == 'categoria' and isinstance(payload, dict): payload = {k: v for k, v in payload.items() if k != 'sala'}
    return _hash(payload)


# ---------- lo que se le enseña ----------
def category_payload(ev):
    """Lo que la IA ve para decidir la categoría. El título es el de la fuente (27-10-2026): la clasificación se
    hace antes de arreglar el título para la web («MEMORIAL JOAQUIM SERRA» → «Memorial Joaquim Serra»), y con el
    título arreglado la respuesta nunca casaba con la ficha (68 de 80 pendientes sin aplicar). Sin resumen, el
    principio de la descripción (CCCB «Bivac 2026»: la IA decía «título sin extracto»)."""
    return {'titulo': (ev.get('source_title') or ev.get('title') or '')[:200], 'sala': (ev.get('source_venue') or (ev.get('venue_names') or [''])[0] or '')[:100],
            'categoria_fuente': ev.get('category') or '', 'tipo': ev.get('source_format') or ev.get('format') or ev.get('kind') or '',
            'extracto': (ev.get('summary') or ev.get('description') or '')[:300]}


def _legacy_category_payload(ev):
    """La forma anterior (hasta el 27-10-2026): las respuestas ya dadas con ella siguen valiendo mientras la ficha no cambie."""
    return {'titulo': (ev.get('title') or '')[:200], 'sala': (ev.get('source_venue') or (ev.get('venue_names') or [''])[0] or '')[:100],
            'categoria_fuente': ev.get('category') or '', 'tipo': ev.get('source_format') or ev.get('format') or ev.get('kind') or '',
            'extracto': (ev.get('summary') or '')[:300]}


def pair_payload(a, b):
    side = lambda e: {'fuente': e['source'], 'titulo': (e.get('title') or '')[:200], 'fechas': [e.get('start'), e.get('end')],
                      'hora': e.get('time') or '', 'sala': (e.get('source_venue') or (e.get('venue_names') or [''])[0] or '')[:100]}
    return {'a': side(a), 'b': side(b)}


_CACHE = {'stamp': None, 'map': {}}


def suggestions(conn):
    """{(task,item): {answer, confidence, reason, input_hash, model, prompt_version}} (recarga si cambia la tabla)."""
    try: stamp = conn.execute('SELECT COUNT(*), MAX(created_at) FROM ai_suggestions').fetchone()
    except sqlite3.DatabaseError: return {}
    if stamp != _CACHE['stamp']:
        rows = conn.execute('SELECT task,item,answer,confidence,reason,input_hash,model,prompt_version,created_at FROM ai_suggestions').fetchall()
        _CACHE.update(stamp=stamp, map={(t, i): {'answer': a, 'confidence': c, 'reason': r, 'input_hash': h, 'model': m, 'prompt_version': v, 'created_at': d}
                                        for t, i, a, c, r, h, m, v, d in rows})
    return _CACHE['map']


def category_for(conn, key, ev):
    """La sugerencia vigente de categoría para la ficha (o None si no hay o si la ficha cambió)."""
    s = suggestions(conn).get(('categoria', key))
    if not s or s['prompt_version'] != prompt_version('categoria'): return None
    accepted = {_hash(category_payload(ev)), _input_hash('categoria', category_payload(ev)), _hash(_legacy_category_payload(ev))}
    if s['input_hash'] not in accepted:
        # Respuestas dadas con el título ya arreglado para la web (hasta el 27-10-2026): se reconstruye ese título
        # con la categoría que respondió la IA, que es la que lo decidía.
        from src.titles import display_title
        shown = display_title(ev.get('title') or '', s['answer'] if s['answer'] in CATEGORY_KEYS else '')
        if s['input_hash'] != _hash(_legacy_category_payload({**ev, 'title': shown})): return None
    return s


# Niveles de un mismo curso (7-12-2026, muestra de fusiones del parte: «Costura amb màquina de cosir (Iniciació intermedi)» y
# «(Intermedi)» se fusionaron por IA; el Ajuntament los publica como cuatro talleres distintos, de Iniciació a Avançat).
_LEVEL_RX = re.compile(r"\b(?:iniciacio|iniciacion|inicial|intermedi[oa]?|avancat|avanzado|basic[oa]?|perfeccionament|perfeccionamiento|"
                       r"nivell?\s*\d+|nivel\s*\d+|[abc][12])\b")


def level_variants(a, b):
    """¿Dos títulos que solo se distinguen por el nivel (iniciació, intermedi, avançat, A1…)? Son actos distintos."""
    from src.ai_extract import fold
    fa, fb = fold(a or ''), fold(b or '')
    la, lb = set(_LEVEL_RX.findall(fa)), set(_LEVEL_RX.findall(fb))
    if la == lb: return False
    rest = lambda t: re.sub(r"[\W_]+", ' ', _LEVEL_RX.sub(' ', t)).split()
    return rest(fa) == rest(fb)


def _title(conn, key):
    src, _, rid = key.partition(':')
    try: row = conn.execute('SELECT title FROM source_records WHERE source=? AND id=?', (src, rid)).fetchone()
    except sqlite3.Error: row = None
    return row[0] if row else ''


def same_pairs(conn):
    """Pares que la IA da por el mismo acto con confianza alta (para la fusión de duplicados). Nunca dos niveles de un curso."""
    out = []
    for (task, item), s in suggestions(conn).items():
        if task == 'duplicado' and s['answer'] == 'mismo' and s['confidence'] >= APPLY_DUPLICATE and s['prompt_version'] == prompt_version('duplicado'):
            a, _, b = item.partition('|')
            if level_variants(_title(conn, a), _title(conn, b)): continue
            out.append((a, b))
    return out


# ---------- candidatos ----------
def category_candidates(conn, events, today):
    from src import taxonomy
    current = suggestions(conn); out = []
    for e in events:
        # Pendientes (la IA decide) y ambiguas (la IA solo señala discrepancias para revisión).
        # Y las que solo tienen la categoría del recinto en teatros, cines y salas de arte (27-10-2026): un teatro también
        # acoge conciertos y charlas (Christian Löffler o Victor Küppers en el Coliseum salían «Teatro»). Sin pregunta
        # no había sugerencia y la corrección con respaldo de classify() no podía actuar nunca. Las salas de música
        # (2.282 fichas, casi todas conciertos) siguen sin preguntarse.
        venue_only = e.get('category_method') == 'categoria_recinto' and e.get('public_category') in ('escena', 'cine', 'arte')
        if e.get('rule_status') != 'pendiente' and not e.get('rule_ambiguous') and not venue_only: continue
        if not taxonomy.eligible(e, today) or e.get('category_status') == 'editorial': continue
        payload = category_payload(e); s = current.get(('categoria', e['key']))
        if s and s['input_hash'] in (_hash(payload), _input_hash('categoria', payload)) and s['prompt_version'] == prompt_version('categoria'): continue
        out.append((e['key'], payload))
    return out


def data_candidates(conn, events, today):
    from src import ai_extract, taxonomy
    current = suggestions(conn); out = []
    for e in events:
        if not taxonomy.eligible(e, today) or not ai_extract.needs(e): continue
        payload = ai_extract.payload(e); s = current.get(('datos', e['key']))
        if s and s['input_hash'] == _hash(payload) and s['prompt_version'] == prompt_version('datos'): continue
        out.append((e['key'], payload))
    return out


def data_for(conn, key, ev):
    """Datos extraídos y comprobados vigentes para la ficha (dict) o None."""
    from src import ai_extract
    s = suggestions(conn).get(('datos', key))
    if not s or s['prompt_version'] != prompt_version('datos') or s['input_hash'] != _hash(ai_extract.payload(ev)): return None
    try: return json.loads(s['answer'])
    except ValueError: return None


def structure_candidates(conn, events, today):
    """Fichas largas que pueden ser una exposición o traer actos con fecha dentro (src/ai_structure.py)."""
    from src import ai_structure, taxonomy
    current = suggestions(conn); out = []
    for e in events:
        if not taxonomy.eligible(e, today) or not ai_structure.needs(e) or e.get('category_status') == 'editorial': continue
        payload = ai_structure.payload(e); s = current.get(('estructura', e['key']))
        if s and s['input_hash'] == _hash(payload) and s['prompt_version'] == prompt_version('estructura'): continue
        out.append((e['key'], payload))
    return out


def structure_for(conn, key, ev):
    """Respuesta comprobada vigente de la tarea «estructura» para la ficha (fila de suggestions) o None."""
    from src import ai_structure
    s = suggestions(conn).get(('estructura', key))
    if not s or s['prompt_version'] != prompt_version('estructura') or s['input_hash'] != _hash(ai_structure.payload(ev)): return None
    return s


def description_candidates(conn, events, today):
    from src import ai_describe, taxonomy
    current = suggestions(conn); out = []
    for e in events:
        if not taxonomy.eligible(e, today) or not ai_describe.needs(e): continue
        payload = ai_describe.payload(e); s = current.get(('descripcion', e['key']))
        if s and s['input_hash'] == _hash(payload) and s['prompt_version'] == prompt_version('descripcion'): continue
        out.append((e['key'], payload))
    return out


def description_for(conn, key, ev):
    """Descripción breve vigente y aceptada ({es, ca, model}) o None."""
    from src import ai_describe
    s = suggestions(conn).get(('descripcion', key))
    if not s or s['prompt_version'] != prompt_version('descripcion') or s['input_hash'] != _hash(ai_describe.payload(ev)): return None
    try: d = json.loads(s['answer'])
    except ValueError: return None
    # Se vuelve a comprobar con las reglas vigentes (así una mejora de la comprobación vale también
    # para lo ya generado, sin volver a llamar a la API).
    payload = ai_describe.payload(ev); es, ca = d.get('es', ''), d.get('ca', '')
    if not (es and ca) or ai_describe.check(es, payload) or ai_describe.check(ca, payload): return None
    return {'es': es, 'ca': ca, 'model': s['model']}


def queue_translations(conn, texts, stamp=None):
    """La exportación deja aquí {clave: descripción publicada}; todas con la misma marca."""
    initialize(conn); stamp = stamp or _now()
    with conn:
        conn.executemany('INSERT INTO ai_translation_texts(item,text,seen_at) VALUES(?,?,?) ON CONFLICT(item) DO UPDATE SET text=excluded.text, seen_at=excluded.seen_at',
                         [(k, v, stamp) for k, v in texts.items()])
    return len(texts)


def translation_candidates(conn, lang):
    """Descripciones de la última exportación sin traducción vigente a ``lang`` (las que ya están en ese
    idioma, a ojo, no se piden)."""
    from src import ai_translate, official_translations
    task = f'traduccion_{lang}'; current = suggestions(conn); out = []
    try: rows = conn.execute('SELECT item,text FROM ai_translation_texts WHERE seen_at=(SELECT MAX(seen_at) FROM ai_translation_texts) ORDER BY item').fetchall()
    except sqlite3.DatabaseError: return []
    for item, text in rows:
        if not ai_translate.needs(text) or ai_translate.guess_lang(text) == lang: continue
        if len(text.strip()) > ai_translate.MAX_TEXT: continue  # no se publica media traducción
        if official_translations.official_for(conn, item, lang): continue  # la sala ya la publica
        payload = {'text': text.strip()[:ai_translate.MAX_TEXT]}; s = current.get((task, item))
        if s and s['input_hash'] == _hash(payload) and s['prompt_version'] == prompt_version(task): continue
        out.append((item, payload))
    return out


def translation_for(conn, key, text, lang):
    """Traducción vigente y aceptada de la descripción ({text, model, date, source_lang}) o None. Se vuelve
    a comprobar con las reglas de hoy; si el original ya estaba en ``lang``, no hay traducción."""
    from src import ai_translate
    task = f'traduccion_{lang}'; s = suggestions(conn).get((task, key))
    if len((text or '').strip()) > ai_translate.MAX_TEXT: return None
    if not s or s['prompt_version'] != prompt_version(task) or s['input_hash'] != _hash({'text': (text or '').strip()[:ai_translate.MAX_TEXT]}): return None
    try: d = json.loads(s['answer'])
    except ValueError: return None
    out, src = str(d.get('text') or '').strip(), d.get('source_lang') or ''
    if not out or src == lang: return None
    ok, _ = ai_translate.check_target((text or '').strip()[:ai_translate.MAX_TEXT], out, lang)
    if not ok: return None
    return {'text': out, 'model': s['model'], 'date': (s.get('created_at') or '')[:10], 'source_lang': src}


def family_candidates(conn, events, today):
    from src import ai_family, taxonomy
    current = suggestions(conn); out = []
    for e in events:
        if not taxonomy.eligible(e, today) or not ai_family.needs(e): continue
        payload = ai_family.payload(e); s = current.get(('familia', e['key']))
        if s and s['input_hash'] == _hash(payload) and s['prompt_version'] == prompt_version('familia'): continue
        out.append((e['key'], payload))
    return out


def family_for(conn, key, ev):
    """Recomendación «en familia» vigente y aceptada ({es, ca, confidence, model}) o None."""
    from src import ai_family
    s = suggestions(conn).get(('familia', key))
    if not s or s['prompt_version'] != prompt_version('familia') or s['input_hash'] != _hash(ai_family.payload(ev)): return None
    try: d = json.loads(s['answer'])
    except ValueError: return None
    if not ai_family.accepted(d, s['confidence']): return None
    return {'es': d['es'], 'ca': d['ca'], 'confidence': s['confidence'], 'model': s['model']}


def _style_answer(conn, task, key, data):
    """Respuesta vigente de una tarea de estilo para esa ficha ({estilo, base, cita} + confianza y modelo) o None."""
    s = suggestions(conn).get((task, key))
    if not s or s['prompt_version'] != prompt_version(task) or s['input_hash'] != _hash(data): return None
    try: d = json.loads(s['answer'])
    except ValueError: return None
    return {**d, 'confidence': s['confidence'], 'model': s['model'], 'reason': s['reason']} if isinstance(d, dict) else None


def style_candidates(conn, events, today):
    """Paso 1 (Haiku): fichas de música vigentes sin respuesta válida."""
    from src import ai_style, taxonomy
    out = []
    for e in events:
        if not ai_style.needs(e) or not taxonomy.eligible(e, today): continue
        data = ai_style.payload(e)
        if _style_answer(conn, 'estilo', e['key'], data) is None: out.append((e['key'], data))
    return out


def style2_candidates(conn, events, today):
    """Paso 2 (Opus): las que el paso 1 ha dejado sin clasificar (o sin confianza) y aún no han pasado por el 2."""
    from src import ai_style, taxonomy
    out = []
    for e in events:
        if not ai_style.needs(e) or not taxonomy.eligible(e, today): continue
        data = ai_style.payload(e); first = _style_answer(conn, 'estilo', e['key'], data)
        if first is None or ai_style.accepted(first, first['confidence']) or first.get('estilo') == 'no_concierto': continue
        if _style_answer(conn, 'estilo2', e['key'], data) is None: out.append((e['key'], data))
    return out


def style_for(conn, key, ev):
    """Estilo vigente de una ficha de música: {style, base, quote, confidence, model, step} o None si no hay respuesta.
    Manda el paso 1 si es aceptable; si no, el paso 2; si ninguno, «sin_clasificar»."""
    from src import ai_style
    if not ai_style.needs(ev): return None
    data = ai_style.payload(ev); found = None
    for step, task in ((1, 'estilo'), (2, 'estilo2')):
        a = _style_answer(conn, task, key, data)
        if a is None: continue
        found = found or {'style': ai_style.NONE, 'base': 'ninguna', 'quote': '', 'confidence': a['confidence'], 'model': a['model'], 'step': step}
        if ai_style.accepted(a, a['confidence']) or (a.get('estilo') == 'no_concierto' and a['confidence'] >= ai_style.APPLY):
            return {'style': a['estilo'], 'base': a.get('base') or '', 'quote': a.get('cita') or '', 'confidence': a['confidence'], 'model': a['model'], 'step': step}
    return found


def duplicate_candidates(conn, events, today):
    from src import dedupe
    by_key = {e['key']: e for e in events}; current = suggestions(conn); out = []
    try: rows = conn.execute('SELECT a,b,score,reason FROM match_candidates').fetchall()
    except sqlite3.DatabaseError: return []
    groups = dedupe.canonical_groups(conn)
    for a, b, score, reason in rows:
        if dedupe._collapsible(score or 0, (reason or '').split(';')): continue
        ea, eb = by_key.get(a), by_key.get(b)
        if not ea or not eb or max(ea['end'], eb['end']) < today: continue
        if groups.get(a, a) == groups.get(b, b): continue  # las reglas ya los agrupan
        if level_variants(ea.get('title') or '', eb.get('title') or ''): continue  # niveles de un curso: distintos, no se pregunta
        payload = pair_payload(ea, eb); item = f'{a}|{b}'; s = current.get(('duplicado', item))
        if s and s['input_hash'] == _hash(payload) and s['prompt_version'] == prompt_version('duplicado'): continue
        out.append((item, payload))
    return out


# ---------- API ----------
# ---------- registro de uso (30-10-2026, David: auditar dónde se gastan los tokens) ----------
# Cada llamada a la API y cada lote recogido deja una línea en reports/ia_uso.jsonl: cuándo, tarea, detalle (día y alcance,
# sala, festival…), modelo y uso (tokens de entrada, salida, caché y búsquedas web). Resumen: python3 scripts/uso_ia.py.
USAGE_LOG = ROOT / 'reports' / 'ia_uso.jsonl'
_LABEL = contextvars.ContextVar('ia_label', default=('', ''))
TASK_BY_TOOL = {'seleccionar': 'seleccion', 'actos': 'agendas_ia'}


@contextlib.contextmanager
def usage_label(task, detail=''):
    """Etiqueta las llamadas que se hagan dentro (tarea y detalle) para el registro de uso."""
    token = _LABEL.set((task, str(detail)[:120]))
    try: yield
    finally: _LABEL.reset(token)


# Precios por millón de tokens (entrada, salida), comprobados el 14-11-2026 en platform.claude.com/docs/en/about-claude/pricing.
# Lotes: mitad de precio. Caché: escribir cuesta 1,25 veces la entrada y leer 0,1. Búsqueda web: 10 $ por 1.000 búsquedas.
# Es una estimación para el parte (src/daily_report.py), no la factura: si los precios cambian, se cambian aquí.
PRICES = {'haiku': (0.10, 0.50), 'sonnet': (2.0, 10.0), 'opus': (4.0, 20.0)}
WEB_SEARCH_PRICE = 0.01


def call_cost(row):
    """Coste estimado en dólares de una línea del registro de uso."""
    model = str(row.get('modelo') or '')
    pin, pout = next((p for name, p in PRICES.items() if name in model), PRICES['haiku'])
    n = lambda k: int(row.get(k) or 0)
    tokens = (n('input_tokens') * pin + n('cache_creation_input_tokens') * pin * 1.25 + n('cache_read_input_tokens') * pin * 0.1 + n('output_tokens') * pout) / 1e6
    if str(row.get('tarea') or '').startswith('lote_'): tokens *= 0.5
    return tokens + int((row.get('server_tool_use') or {}).get('web_search_requests') or 0) * WEB_SEARCH_PRICE


def spend(days=30, path=None, now=None):
    """Gasto estimado de la API en los últimos ``days`` días, por tarea: {total, by_task, days, monthly} o None sin registro.
    ``days`` es lo que cubre de verdad el registro (puede ser menos); ``monthly`` es el ritmo de los últimos 7 días llevado a 30."""
    now = now or dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(days=days)).isoformat(); week = (now - dt.timedelta(days=7)).isoformat()
    by_task, total, last7, first = {}, 0.0, 0.0, None
    try:
        with open(path or USAGE_LOG, encoding='utf-8') as f:
            for line in f:
                try: row = json.loads(line)
                except ValueError: continue
                at = str(row.get('at') or '')
                if at < since: continue
                cost = call_cost(row); total += cost; first = min(first or at, at)
                task = str(row.get('tarea') or '?'); task = task[5:] if task.startswith('lote_') else task
                by_task[task] = by_task.get(task, 0.0) + cost
                if at >= week: last7 += cost
    except OSError: return None
    if first is None: return None
    covered = max(1, (now - dt.datetime.fromisoformat(first)).days + 1)
    return {'total': round(total, 2), 'by_task': {k: round(v, 2) for k, v in sorted(by_task.items(), key=lambda x: -x[1])}, 'days': min(days, covered),
            'monthly': round(last7 * 30 / min(7, covered), 2)}


def log_usage(task, detail, model, usage, path=None):
    if not usage: return
    try:
        line = {'at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), 'tarea': task, 'detalle': detail, 'modelo': model,
                **{k: v for k, v in usage.items() if isinstance(v, (int, float, dict))}}
        with open(path or USAGE_LOG, 'a', encoding='utf-8') as f: f.write(json.dumps(line, ensure_ascii=False) + '\n')
    except OSError: pass   # el registro nunca para el motor


def for_model(body):
    """Cuerpo de una llamada con herramienta adaptado al modelo (15-11-2026). Haiku admite forzar la herramienta
    («tool_choice» de tipo «tool»); Sonnet 5.5 y Opus 5.5 razonan por defecto y entonces la API rechaza forzarla con
    un 400 (ya visto en src/ai_structure.py y src/weekly_audit.py). Para ellos: herramienta en «auto», sin razonar
    antes de responder («between_tools») y esfuerzo bajo. Las respuestas se leen igual: se busca el bloque tool_use."""
    if 'haiku' in str(body.get('model') or '') or (body.get('tool_choice') or {}).get('type') != 'tool': return body
    return {**body, 'tool_choice': {'type': 'auto'}, 'thinking': {'type': 'between_tools'}, 'output_config': {'effort': 'low'}}


def call_tool(key, body, requester=None, timeout=180):
    """Llamada directa con herramienta que no se cae por el modo de razonamiento: primero el cuerpo adaptado al modelo;
    si la API lo rechaza (400), razonamiento adaptativo con esfuerzo bajo y más margen de salida (como ai_structure.call)."""
    requester = requester or _request
    first = for_model(body)
    tries = [first] if first is body else [first, {**body, 'tool_choice': {'type': 'auto'}, 'output_config': {'effort': 'low'}, 'max_tokens': max(body.get('max_tokens') or 0, 16000)}]
    errors = []
    for attempt in tries:
        try: return requester('POST', f'{API}/messages', key, attempt, timeout=timeout)
        except urllib.error.HTTPError as err:
            detail = ''
            try: detail = err.read().decode('utf-8', 'replace')[:300]
            except Exception: pass
            errors.append(f'HTTP {err.code}: {detail}')
            if err.code != 400 or attempt is tries[-1]: raise urllib.error.HTTPError(err.url, err.code, '; '.join(errors), err.headers, None) from err
    raise RuntimeError('; '.join(errors))


def _request(method, url, key, body=None, timeout=60, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={'x-api-key': key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout, context=tls_context()) as response:  # nosec B310: API oficial
        payload = response.read()
    out = payload.decode('utf-8') if raw else json.loads(payload)
    if not raw and method == 'POST' and url.endswith('/messages') and isinstance(out, dict) and out.get('usage'):
        task, detail = _LABEL.get()
        tool = ((body or {}).get('tool_choice') or {}).get('name') or ''
        log_usage(task or TASK_BY_TOOL.get(tool, tool or 'texto'), detail, (body or {}).get('model', ''), out['usage'])
    return out


GUIDE_PATH = ROOT / 'config' / 'ia_instrucciones.md'


def guide():
    """Instrucciones editoriales editables (config/ia_instrucciones.md) para la categoría."""
    try: return GUIDE_PATH.read_text(encoding='utf-8').strip()
    except OSError: return ''


def prompt_version(task):
    """Versión del prompt: la fija del código más la huella de las instrucciones editables, para que
    editar el archivo invalide las respuestas anteriores."""
    base = PROMPT_VERSION[task]
    if task != 'categoria' or not guide(): return base
    return base * 1000 + int(hashlib.sha256(guide().encode()).hexdigest()[:5], 16) % 1000


def _params(task, chunk, model):
    system, tool, field, _ = _tasks()[task]
    if task == 'categoria' and guide(): system = system + '\n\n' + guide()  # en caché: apenas cuesta
    listing = [{'n': n, **payload} for n, (_, payload) in enumerate(chunk)]
    per_item = {'datos': 400, 'descripcion': 260, 'familia': 220}.get(task, 1100 if task.startswith('traduccion') else 150)  # tope de salida, no se cobra si no se usa
    return for_model({'model': model, 'max_tokens': min(32000, 200 + per_item * len(chunk)),
            'system': [{'type': 'text', 'text': system, 'cache_control': {'type': 'ephemeral', 'ttl': '1h'}}],
            'tools': [tool], 'tool_choice': {'type': 'tool', 'name': tool['name']},
            'messages': [{'role': 'user', 'content': json.dumps(listing, ensure_ascii=False)}]})   # estilo2 va con Opus (15-11-2026: 400 en cada petición)


def _answers(task, message, chunk):
    """[(n, answer, confidence, reason)] a partir de un mensaje con tool_use (ya validado por la tarea)."""
    _, tool, field, parse = _tasks()[task]
    for block in message.get('content') or []:
        if block.get('type') == 'tool_use' and block.get('name') == tool['name']:
            out = []
            for row in (block.get('input') or {}).get(field) or []:
                try: n = int(row['n'])
                except (KeyError, TypeError, ValueError): continue
                if not 0 <= n < len(chunk): continue
                parsed = parse(row, chunk[n][1])
                if parsed: out.append((n, *parsed))
            return out
    return []


def _store(conn, task, chunk, answers, model, batch_id):
    now = _now(); stored = 0
    with conn:
        for n, answer, confidence, reason in answers:
            item, payload = chunk[n]; row = (task, item, _input_hash(task, payload), model, prompt_version(task), answer, confidence, reason, batch_id, now)
            conn.execute("""INSERT INTO ai_suggestions(task,item,input_hash,model,prompt_version,answer,confidence,reason,batch_id,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(task,item) DO UPDATE SET input_hash=excluded.input_hash,model=excluded.model,
                prompt_version=excluded.prompt_version,answer=excluded.answer,confidence=excluded.confidence,reason=excluded.reason,
                batch_id=excluded.batch_id,created_at=excluded.created_at""", row)
            conn.execute('INSERT INTO ai_suggestion_log VALUES (?,?,?,?,?,?,?,?,?,?)', row); stored += 1
    return stored


def ask_now(task, items, key=None, model=MODEL, usage=None, requester=None, retries=2):
    """Llamada directa (sin lote), para evaluar: [(item, payload)] → {item: (answer, confidence, reason)}.
    Si una respuesta llega cortada o se salta fichas, las que faltan se reintentan en grupos más
    pequeños (hasta ``retries`` veces)."""
    key = key or load_key(); out = {}; requester = requester or _request
    usage = usage if usage is not None else {}
    pending, size = list(items), CHUNK.get(task, ITEMS_PER_REQUEST)  # textos largos: grupos pequeños
    for attempt in range(retries + 1):
        for start in range(0, len(pending), size):
            chunk = pending[start:start + size]
            message = requester('POST', f'{API}/messages', key, _params(task, chunk, model), timeout=180)
            for k, v in (message.get('usage') or {}).items():
                if isinstance(v, int): usage[k] = usage.get(k, 0) + v
            reason = message.get('stop_reason') or '?'
            usage.setdefault('stop_reasons', {}); usage['stop_reasons'][reason] = usage['stop_reasons'].get(reason, 0) + 1
            for n, answer, confidence, why in _answers(task, message, chunk):
                out[chunk[n][0]] = (answer, confidence, why)
        pending = [x for x in pending if x[0] not in out]
        if not pending: break
        size = 2 if task in CHUNK else 10
    usage['sin_respuesta'] = len(pending)
    return out


def collect(conn, key, requester=_request):
    """Recoge los lotes terminados y guarda las respuestas."""
    stored = 0; usage = {'input_tokens': 0, 'output_tokens': 0, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}
    for batch_id, task, model, items_json in conn.execute("SELECT batch_id,task,model,items_json FROM ai_batches WHERE status='in_progress'").fetchall():
        info = requester('GET', f'{API}/messages/batches/{batch_id}', key)
        if info.get('processing_status') != 'ended': continue
        chunks = json.loads(items_json); batch_usage = dict.fromkeys(usage, 0)
        text = requester('GET', info['results_url'], key, raw=True, timeout=300) if info.get('results_url') else ''
        for line in text.splitlines():
            if not line.strip(): continue
            row = json.loads(line); result = row.get('result') or {}
            chunk = [tuple(x) for x in chunks.get(row.get('custom_id'), [])]
            if result.get('type') != 'succeeded' or not chunk: continue
            message = result['message']
            for k in batch_usage: batch_usage[k] += int((message.get('usage') or {}).get(k) or 0)
            stored += _store(conn, task, chunk, _answers(task, message, chunk), model, batch_id)
        for k in usage: usage[k] += batch_usage[k]
        with conn:
            conn.execute("UPDATE ai_batches SET status='ended', ended_at=?, usage_json=? WHERE batch_id=?", (_now(), json.dumps(batch_usage), batch_id))
            if requester is _request: log_usage(f'lote_{task}', f'{batch_id} · {sum(len(c) for c in chunks)} fichas', model, batch_usage)   # solo llamadas reales, no pruebas
    return stored, usage


def submit(conn, key, task, items, model=MODEL, requester=_request):
    """Envía un lote con hasta MAX_REQUESTS_PER_BATCH peticiones de ITEMS_PER_REQUEST elementos
    (las traducciones, en grupos más pequeños: CHUNK y MAX_REQUESTS)."""
    if not items: return None
    pending = {tuple(x)[0] for (j,) in conn.execute("SELECT items_json FROM ai_batches WHERE status='in_progress' AND task=?", (task,))
               for chunk in json.loads(j).values() for x in chunk}
    size = CHUNK.get(task, ITEMS_PER_REQUEST)
    items = [x for x in items if x[0] not in pending][:size * MAX_REQUESTS.get(task, MAX_REQUESTS_PER_BATCH)]
    if not items: return None
    chunks = {f'{task[:3]}-{n}': items[start:start + size] for n, start in enumerate(range(0, len(items), size))}
    body = {'requests': [{'custom_id': cid, 'params': _params(task, chunk, model)} for cid, chunk in chunks.items()]}
    info = requester('POST', f'{API}/messages/batches', key, body, timeout=300)  # lotes grandes: subida de varios MB
    with conn:
        conn.execute('INSERT INTO ai_batches(batch_id,task,model,status,items_json,created_at) VALUES(?,?,?,?,?,?)',
                     (info['id'], task, model, 'in_progress', json.dumps(chunks, ensure_ascii=False), _now()))
    return {'batch_id': info['id'], 'items': len(items), 'requests': len(chunks)}


def run(conn, job=None, requester=_request, today=None):
    """Trabajo automático «ia-asistente»: recoge lo terminado y envía lo nuevo."""
    job = job or {}; key = load_key()
    if not key: return {'status': 'skipped', 'reason': 'Falta ANTHROPIC_API_KEY en .env'}
    initialize(conn); model = job.get('model') or MODEL
    from mvp import catalog
    today = today or catalog.today().isoformat()
    # Cada tarea por separado (15-11-2026, auditoría del motor): un error en una ya no deja sin hacer las demás. El trabajo queda
    # «partial», con qué tarea falló y el motivo que da la API, y la vigilancia avisa desde la primera pasada.
    errors = {}

    def attempt(name, fn, default=None):
        try: return fn()
        except urllib.error.HTTPError as err:
            try: detail = err.read().decode('utf-8', 'replace')[:300]
            except Exception: detail = str(getattr(err, 'msg', ''))[:300]
            errors[name] = f'API de Claude: HTTP {err.code} {detail}'.strip()
        except Exception as err: errors[name] = repr(err)[:300]
        return default

    stored, usage = attempt('recoger', lambda: collect(conn, key, requester), (0, {}))
    if stored: catalog.invalidate_cache()
    events = catalog.all_events(conn)
    sent = {}
    for task, finder in (('categoria', category_candidates), ('datos', data_candidates), ('descripcion', description_candidates), ('familia', family_candidates), ('duplicado', duplicate_candidates)):
        if job.get(task, True): sent[task] = attempt(task, lambda: submit(conn, key, task, finder(conn, events, today), model, requester))
    # Estilo de música en dos pasos (14-11-2026): Haiku para todo; Opus solo para lo que Haiku deja sin clasificar.
    from src import ai_style
    if job.get('estilo', True): sent['estilo'] = attempt('estilo', lambda: submit(conn, key, 'estilo', style_candidates(conn, events, today), model, requester))
    if job.get('estilo2', True): sent['estilo2'] = attempt('estilo2', lambda: submit(conn, key, 'estilo2', style2_candidates(conn, events, today), job.get('modelo_estilo2') or ai_style.MODEL_2, requester))
    if job.get('estructura', True):
        # Fichas largas con Sonnet, en directo (pocas al día): formato, categoría y sesiones (src/ai_structure.py).
        from src import ai_structure
        sent['estructura'] = attempt('estructura', lambda: ai_structure.run(conn, key, events, today, requester, model=job.get('modelo_estructura') or ai_structure.MODEL,
                                                                           limit=int(job.get('estructura_max') or ai_structure.MAX_PER_RUN)))
    from src import ai_translate
    for lang in ai_translate.TARGETS:  # descripciones de la última exportación (24-10-2026)
        task = f'traduccion_{lang}'
        if job.get(task, True): sent[task] = attempt(task, lambda: submit(conn, key, task, translation_candidates(conn, lang), model, requester))
    selection = None
    if job.get('seleccion', True):
        from src import ai_select
        selection = attempt('seleccion', lambda: ai_select.ensure_ahead(conn, key, model=job.get('modelo_seleccion') or ai_select.MODEL, requester=requester if requester is not _request else None))   # hoy y 7 días más
    out = {'status': 'partial' if errors else 'completed', 'stored': stored, 'usage': usage, 'submitted': sent, 'selection': selection}
    if errors: out['errors'] = errors; out['error'] = ' · '.join(f'{k}: {v}' for k, v in errors.items())[:500]
    return out

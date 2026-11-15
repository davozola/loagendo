"""Estilo de música de cada concierto, con IA en dos pasos (14-11-2026, David).

Para qué: poder filtrar los conciertos por estilo (clásica, indie, electrónica…) y que quien busca música a su gusto
la encuentre. Solo fichas de «Conciertos y música».

Dos pasos:
  1. ``estilo``: Haiku etiqueta todas las fichas de música con una lista cerrada. Si no hay base, «sin_clasificar».
  2. ``estilo2``: lo que Haiku deja sin clasificar pasa a un modelo mayor (Opus), con tope por pasada.

Garantías (las mismas reglas que el resto de la IA del proyecto):
  · lista cerrada (STYLES); nunca texto libre que acabe en la web;
  · no se adivina: sin base → «sin_clasificar», y así se queda si el segundo paso tampoco la tiene;
  · si la base es el texto, la IA tiene que citar las palabras que lo dicen y la cita se comprueba contra lo que se le
    enseñó (título, sala, cartel y texto de la fuente); una cita que no está, o un estilo «por artista» sin nombre de
    artista en la ficha, se guarda como «sin_clasificar» con el motivo;
  · trazabilidad: modelo, versión del prompt y huella de la entrada en ``ai_suggestions`` (src/ai_assist.py); si la
    ficha cambia, la respuesta deja de valer.

Medición previa (prueba sobre 100 fichas, docs del proyecto claude/estilos-musica-haiku-2026-11-14.md): Haiku etiqueta
81 de 100; con el segundo paso, 91. Publicación (14-11-2026): el estilo aceptado sale en el catálogo (clave «st», src/publish_static.music_styles) y la web lo
ofrece como filtro dentro de «Conciertos y música». Para medir: scripts/muestra_estilos.py.
"""
from __future__ import annotations

import json
import re
import unicodedata

MODEL_2 = 'claude-opus-5-5'     # segundo paso: solo lo que el primero deja sin clasificar
MAX_REQUESTS_2 = 5              # tope del segundo paso por pasada (× 40 fichas por petición)
APPLY = 0.7                     # confianza mínima para dar el estilo por bueno
NONE = 'sin_clasificar'

# clave → (castellano, catalán, inglés)
STYLES = {
    'clasica': ('Clásica y coral', 'Clàssica i coral', 'Classical and choral'),
    'indie': ('Indie y rock', 'Indie i rock', 'Indie and rock'),
    'electronica': ('Electrónica', 'Electrònica', 'Electronic'),
    'pop': ('Pop y cantautor', 'Pop i cançó d’autor', 'Pop and singer-songwriter'),
    'urbana': ('Urbana', 'Urbana', 'Hip hop and urban'),
    'jazz': ('Jazz y soul', 'Jazz i soul', 'Jazz and soul'),
    'flamenco': ('Flamenco', 'Flamenc', 'Flamenco'),
    'mundo': ('Músicas del mundo y latina', 'Músiques del món i llatina', 'World and Latin'),
    'tradicional': ('Tradicional', 'Tradicional', 'Traditional'),
    'tributos': ('Tributos y bandas sonoras', 'Tributs i bandes sonores', 'Tributes and soundtracks'),
    'no_concierto': ('No es un concierto', 'No és un concert', 'Not a concert'),
    NONE: ('Sin clasificar', 'Sense classificar', 'Unclassified'),
}
PUBLIC = tuple(k for k in STYLES if k not in ('no_concierto', NONE))   # los que la web enseña como filtro (static/public.js, STYLES)
BASES = ('texto', 'artista', 'ninguna')

SYSTEM = """Etiquetas el estilo de música de los conciertos de una agenda de Barcelona. Eliges UN estilo de una lista cerrada:
- clasica: sinfónica, cámara, ópera y zarzuela, coros y corales, bandas sinfónicas, música antigua, contemporánea de auditorio.
- indie: indie, rock, punk, metal, alternativo, post-punk, darkwave, garage.
- electronica: sesiones de DJ, house, techno, drum and bass, club, live coding.
- pop: pop, canción de autor y cantautores, canción melódica, pop-rock comercial, pop y rock en catalán de gran público.
- urbana: rap, hip hop, trap, reggaeton, dancehall.
- jazz: jazz, soul, funk, blues, góspel, jam sessions de esos estilos.
- flamenco: flamenco y sus fusiones.
- mundo: salsa, son, cumbia y música latina, brasileña, africana, reggae y ska, músicas del mundo.
- tradicional: cobla y sardanas, folk y música de raíz catalana o ibérica, habaneras.
- tributos: bandas tributo, conciertos «Candlelight», bandas sonoras y películas en concierto.
- no_concierto: no es un concierto (teatro, cine, charla, taller, visita, museo, meditación o bienestar, pódcast en directo).
- sin_clasificar: no hay base suficiente.
Reglas:
1. NO adivines. Si no conoces al artista y los datos no dicen el estilo, responde sin_clasificar. Un nombre que «suena a» un estilo no es base.
2. base "texto": el título, la sala, el cartel o el texto dicen el estilo o el tipo de concierto. Copia en "cita" las palabras EXACTAS de los datos que lo dicen (3 a 12 palabras seguidas, tal cual, sin cambiar nada).
3. base "artista": conoces con seguridad al artista o grupo y su estilo. Pon en "cita" su nombre tal como aparece en los datos.
4. base "ninguna": solo con sin_clasificar; "cita" vacía.
5. Una sala especializada (un club de jazz, un club de techno, un auditorio de clásica) es base "texto" solo si el título o el texto no apuntan a otra cosa; cita el nombre de la sala.
6. Un tributo es tributos aunque el grupo homenajeado sea de otro estilo.
Confianza entre 0 y 1: por encima de 0.8 solo si es inequívoco.
Recibes una lista JSON de fichas (n, titulo, sala, cartel, texto). Responde con la herramienta etiquetar_estilo, una entrada por ficha."""

TOOL = {'name': 'etiquetar_estilo', 'description': 'Devuelve el estilo de música de cada ficha.',
        'input_schema': {'type': 'object', 'required': ['fichas'], 'properties': {'fichas': {'type': 'array', 'items': {
            'type': 'object', 'required': ['n', 'estilo', 'base', 'cita', 'confianza'],
            'properties': {'n': {'type': 'integer'}, 'estilo': {'type': 'string', 'enum': list(STYLES)},
                           'base': {'type': 'string', 'enum': list(BASES)}, 'cita': {'type': 'string'},
                           'confianza': {'type': 'number'}}}}}}}


def payload(ev):
    """Lo que la IA ve: título y sala de la fuente, cartel y texto de la fuente (sin recortar más que el del resto de tareas)."""
    lineup = [str(x if isinstance(x, str) else (x or {}).get('name') or '').strip() for x in ev.get('lineup') or []]
    return {'titulo': (ev.get('source_title') or ev.get('title') or '')[:200],
            'sala': (ev.get('source_venue') or (ev.get('venue_names') or [''])[0] or '')[:100],
            'cartel': [n for n in lineup if n][:8],
            'texto': (ev.get('source_text') or ev.get('description') or ev.get('summary') or '')[:1500]}


def needs(ev):
    return (ev.get('public_category') or '') == 'musica'


def _norm(text):
    text = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', ' ', text).strip()


def _in_data(quote, data):
    q = _norm(quote)
    if len(q) < 3: return False
    hay = ' | '.join(_norm(x) for x in [data.get('titulo'), data.get('sala'), ' ; '.join(data.get('cartel') or []), data.get('texto')])
    return q in hay


def parse(row, data):
    """(respuesta JSON, confianza, motivo) o None si la fila no vale. Una etiqueta sin base comprobable se guarda
    como «sin_clasificar» con el motivo, para que conste y pueda pasar al segundo paso."""
    style, base = row.get('estilo'), row.get('base')
    if style not in STYLES or base not in BASES: return None
    try: conf = max(0.0, min(1.0, float(row.get('confianza'))))
    except (TypeError, ValueError): conf = 0.0
    quote = str(row.get('cita') or '').strip()[:200]
    reason = ''
    if style != NONE:
        if base == 'ninguna': reason = f'«{style}» sin base'
        elif not _in_data(quote, data): reason = f'«{style}» con una cita que no está en los datos: {quote[:80]}'
    if reason: style, base, quote = NONE, 'ninguna', ''
    if style == NONE: base, quote = 'ninguna', ''
    return json.dumps({'estilo': style, 'base': base, 'cita': quote}, ensure_ascii=False), conf, reason


def accepted(answer, confidence):
    return bool(answer) and answer.get('estilo') in STYLES and answer.get('estilo') != NONE and confidence >= APPLY


def label(style, lang='es'):
    return STYLES.get(style, STYLES[NONE])[{'es': 0, 'ca': 1, 'en': 2}.get(lang, 0)]

"""Agendas de sala leídas con IA y comprobadas contra el texto de la página (20-10-2026).

Para salas sin datos estructurados (ni JSON-LD, ni iCal, ni API): se descarga su página de agenda,
se limpia (fuera menú, pie y scripts) y Haiku devuelve los actos que la página anuncia, cada dato
con la frase exacta de donde sale. Nada pasa a la base sin esta comprobación, que no usa IA:

  · el título está literalmente en la página;
  · la fecha sale de su cita (el número del día; el mes, el año y el día de la semana si la cita
    los nombra) y la cita está cerca del título;
  · la hora está en su cita, cerca del título; el precio también;
  · el enlace es uno de los enlaces reales de la página; la sala (agendas de varias salas), una de
    las configuradas.

Un dato que no pasa se descarta; un acto sin fecha comprobada no entra. Ahorro: si el texto de la
página no ha cambiado desde la última lectura, no se llama a la IA. Las fichas quedan como fuente
``venue_ia_<sala>`` («Datos de la sala»), con la página, su huella, el modelo, la versión de las
instrucciones y las citas. Lo que desaparece de la página no se borra: deja de publicarse.
Imágenes: la que la propia sala pone para compartir la ficha del acto (og:image), con su crédito.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re
import sqlite3
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from src.ai_extract import fold, times_in

# Guiones tipográficos (5-11-2026, La Caldera «7–8 nov 2026»): fold los quitaba y la cita quedaba «78 nov 2026», así que ninguna
# de las dos fechas cuadraba. Para comprobar citas se cambian por un guion normal antes de plegar el texto (las claves de las
# fichas siguen usando fold tal cual, para no cambiarlas).
_DASHES = re.compile('[\u2010-\u2015\u2212]')


def vfold(text):
    return fold(_DASHES.sub('-', str(text or '')))

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / 'config' / 'agendas_ia.json'
PROMPT_VERSION = 3            # 2 (29-10-2026): cabecera de mes vigente en cada trozo; 3 (30-10-2026): precio general si hay de socio y general. Cambia la huella de las páginas, así que todas se releen una vez
LABEL = 'Datos de la sala'
CHUNK_CHARS = 8000           # ~2.500 tokens por petición: la respuesta (una entrada por acto) cabe entera
MAX_CHARS = 70000            # tope de texto por agenda y pasada
# Lectura guardada (5-11-2026, consumo): cuando cambia una página de una agenda se leen todas, y en las que siguen las fichas de
# cada acto (MNAC, 33 páginas) eso eran 32 llamadas al día por una sola página cambiada. Ahora, si el texto de una página es
# idéntico al de su última lectura (misma versión de las instrucciones, mismo modelo y misma configuración de la agenda) y
# esa lectura tiene menos de READ_CACHE_DAYS días, se reutiliza la respuesta de la IA. La comprobación de citas se hace
# igual sobre el texto de hoy. Las relecturas forzadas (retirada frenada, lectura incompleta) no usan lo guardado.
READ_CACHE_DAYS = 7
EMPTY_PAGE_MIN_ACTIVE = 3    # con menos actos vigentes, una página vacía puede ser simplemente que no hay programación
# Freno a las retiradas masivas (1-11-2026, Fundació Miró: su página de actividades dio 3 actos en vez de 25 y se
# retiraron 19 vigentes). Si una lectura dejaría de publicar más de la mitad de lo vigente (y al menos 5), no se retira
# nada: se avisa y la siguiente pasada vuelve a leer aunque la página no cambie. A la tercera lectura seguida igual, sí.
RETIRE_HOLD_MIN, RETIRE_HOLD_RATIO, RETIRE_HOLD_RUNS = 5, 0.5, 3
RETIRE_HELD_MARK = 'retirada frenada'
INCOMPLETE_MARK = 'lectura incompleta'   # 2-11-2026: la IA no vio actos que siguen en la página; se repite en unas horas
# Y acto a acto (1-11-2026, Espai Texas: la IA da 53, 5, 29, 31, 17, 47 y 40 actos en lecturas seguidas y cada una retiraba
# lo que esa vez no vio, «RITA» con funciones hasta diciembre entre ellos): un acto deja de publicarse cuando falta en
# RETIRE_MISSES lecturas seguidas; si vuelve a salir, la cuenta se pone a cero.
RETIRE_MISSES = 2
IMAGE_BUDGET = 40            # páginas de acto leídas por agenda y pasada para su imagen
NEAR_TIME, NEAR_PRICE, NEAR_DATE_AFTER, NEAR_DATE_BEFORE = 500, 900, 700, 5000

MONTHS = {1: ('gen', 'ene', 'jan'), 2: ('feb', 'febr'), 3: ('mar',), 4: ('abr', 'apr'), 5: ('mai', 'may'), 6: ('jun',),
          7: ('jul',), 8: ('ago', 'aug'), 9: ('set', 'sep'), 10: ('oct',), 11: ('nov',), 12: ('des', 'dic', 'dec')}
MONTH_RX = re.compile(r"\b(gener|febrer|marc|abril|maig|juny|juliol|agost|setembre|octubre|novembre|desembre|enero|febrero|marzo|mayo|junio|julio|agosto|"
                      r"septiembre|setiembre|noviembre|diciembre|january|february|march|april|june|july|august|september|october|november|december|"
                      r"gen|ene|febr|feb|mar|abr|apr|mai|may|jun|jul|ago|aug|set|sep|oct|nov|des|dic|dec)\.?\b")
WEEKDAYS = {0: ('dilluns', 'lunes', 'monday', 'dl', 'lun'), 1: ('dimarts', 'martes', 'tuesday', 'dt', 'mar'), 2: ('dimecres', 'miercoles', 'wednesday', 'dc', 'mie', 'mi'),
            3: ('dijous', 'jueves', 'thursday', 'dj', 'jue', 'ju'), 4: ('divendres', 'viernes', 'friday', 'dv', 'vie', 'vi'),
            5: ('dissabte', 'sabado', 'saturday', 'ds', 'sab', 'sa'), 6: ('diumenge', 'domingo', 'sunday', 'dg', 'dom', 'do')}
WEEKDAY_SHORT = {0: {'dl'}, 1: {'dt', 'dm'}, 2: {'dc', 'dx'}, 3: {'dj'}, 4: {'dv'}, 5: {'ds'}, 6: {'dg'}}
WEEKDAY_SHORT_RX = re.compile(r"\b(dl|dt|dm|dc|dx|dj|dv|ds|dg)\.?\s*(\d{1,2})(?!\d)")
# Cabecera de día de una cartelera por días («Dc 23 des. Dc 23 L'ESTIUEIG 20:00 Dj 24 …»): día de la semana abreviado o entero
# y el número. Sirve para saber de qué día es el bloque en el que cae una fecha (ver _own_day).
DAY_HEADER_RX = re.compile(r"\b(?:dl|dt|dm|dc|dx|dj|dv|ds|dg|lun|mar|mie|jue|vie|sab|dom|mon|tue|wed|thu|fri|sat|sun|dilluns|dimarts|dimecres|dijous|"
                           r"divendres|dissabte|diumenge|lunes|martes|miercoles|jueves|viernes|sabado|domingo|monday|tuesday|wednesday|thursday|"
                           r"friday|saturday|sunday)\.?,?\s*(\d{1,2})(?!\d)")
WEEKDAY_FULL = re.compile(r"\b(dilluns|dimarts|dimecres|dijous|divendres|dissabte|diumenge|lunes|martes|miercoles|jueves|viernes|sabado|domingo|"
                          r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b")
CANCELLED_RX = re.compile(r"\b(?:ajornat|ajornada|aplazad[oa]|cancel[.·]?lat|cancel[.·]?lada|cancelad[oa]|anul[.·]?lat|anul[.·]?lada|anulad[oa]|suspes|suspesa|suspendid[oa]|postponed|cancelled|canceled)\b")
MEMBERS_RX = re.compile(r"exclusiu per a soci|nomes per a soci|exclusivo para soci|solo para soci|members only")
# Ficha de un acto cuyo lugar es «en línea» (30-10-2026, MNAC: «Lugar: Actividad en línea»): no es en Barcelona.
ONLINE_RX = re.compile(r"\b(?:lugar|lloc|place|venue)\s*:\s*(?:actividad |activitat |activity )?(?:en linea|en linia|online)\b")
# Ficha cuyo lugar es otro municipio (30-10-2026, MNAC: «Lugar: Sant Joan Despí»; la IA no lo descartó): los del área
# metropolitana y las ciudades a las que más salen las visitas. Solo se mira el campo «Lugar/Lloc» de la ficha de un acto.
OTHER_TOWNS = ("badalona", "badia del valles", "barbera del valles", "begues", "castellbisbal", "castelldefels", "cerdanyola", "cervello",
               "corbera de llobregat", "cornella", "el papiol", "el prat", "esplugues", "gava", "l'hospitalet", "hospitalet de llobregat",
               "la palma de cervello", "molins de rei", "montcada", "montgat", "pallejà", "palleja", "ripollet", "sant adria", "sant andreu de la barca",
               "sant boi", "sant climent de llobregat", "sant cugat", "sant feliu de llobregat", "sant joan despi", "sant just desvern",
               "sant vicenc dels horts", "santa coloma de cervello", "santa coloma de gramenet", "tiana", "torrelles de llobregat", "viladecans",
               "sabadell", "terrassa", "mataro", "granollers", "sitges", "vilanova i la geltru", "girona", "tarragona", "lleida", "montserrat",
               "vic", "manresa", "figueres", "reus", "madrid", "valencia")
ELSEWHERE_RX = re.compile(r"\b(?:lugar|lloc|place|venue)\s*:\s*(?:" + "|".join(re.escape(x) for x in OTHER_TOWNS) + r")\b")
# Precio general cuando la ficha da también el de socio (30-10-2026, MNAC: «Precio Amics: 25 € Precio No Amics: 35 €»): la IA tomaba a veces
# el primero. Se toma con reglas el de «No Amics / no socios», con su cita literal.
GENERAL_PRICE_RX = re.compile(r"(?:precio|preu|price)\s+(?:no\s+amics|no\s+socios|no\s+socis|general|non[- ]members?)\s*:?\s*(\d+(?:[.,]\d+)?)\s*(?:€|euros?)", re.I)
RETRY_PAUSE = 5               # segundos antes de reintentar una página que no respondió (HTTP 0)
FREE_RX = re.compile(r"gratu|gratis|lliure|libre|free|sense cost|sin coste")

SYSTEM = """Lees la página de agenda de una sala o espacio cultural de Barcelona y devuelves los actos que anuncia, para la agenda Brollant.
Reglas estrictas:
- Devuelve TODOS los actos con fecha que aparecen en el texto, uno por uno, aunque sean muchos (50 o más) y aunque se repitan cada semana: no resumas, no agrupes, no te quedes con una muestra.
- Solo actos que la página anuncia explícitamente con fecha. Nada deducido, nada inventado. Si la agenda es de varias salas, indica en sala cuál de las salas_posibles.
- Solo actos en la ciudad de Barcelona: si el texto dice que es en otra ciudad (Madrid, online, etc.), no lo incluyas.
- Si otros_lugares es true y el texto dice que el acto es en otro lugar de Barcelona (otro cine, museo, sala…), pon en sala ese lugar tal como aparece escrito y en cita_sala la frase donde se lee. Si otros_lugares es false, no incluyas actos que el texto sitúa en otro lugar.
- titulo: tal como aparece en la página (cópialo literal, sin añadir ni traducir).
- sesiones: cada fecha (y hora, si la página la da) del acto. fecha en formato AAAA-MM-DD. Si la página no da el año o el mes junto al día, usa la fecha futura más próxima coherente con la página y con la fecha de hoy que te doy.
- cita_fecha y cita_hora: copia literal y corta (máx. 120 caracteres) del texto donde se lee el día y la hora; tiene que poder encontrarse tal cual en la página. cita_fecha nunca es solo un número: incluye el mes o el día de la semana que lo acompañan («20 octubre», «Dimarts 27», «21.10.26»). Si no hay hora escrita, hora y cita_hora vacías.
- Si la página da un periodo («del 15 d'octubre al 22 de novembre»), usa periodo {inicio, fin, cita} en lugar de una sesión por día.
- precio y cita_precio solo si la página lo escribe para ese acto. Si da varios precios (socios y no socios, Amics y No Amics, reducido y general), usa el general, el del público sin descuento, con su cita.
- enlace: la marca [Ln] que va justo con ese acto en el texto, si la hay (por ejemplo L12); si no, vacío.
- No incluyas actos ya pasados respecto a la fecha de hoy.
- Si la página agrupa los días bajo cabeceras de mes («Novembre 2026»), esa cabecera da el mes y el año de los días que hay debajo hasta la siguiente; la primera línea del texto puede repetir la cabecera vigente.
- En una noticia, la fecha de publicación no es la del acto: usa solo la fecha en que el acto ocurre, tal como la escribe el texto.
Responde con la herramienta actos."""

TOOL = {'name': 'actos', 'description': 'Actos que anuncia la página, con citas literales.',
        'input_schema': {'type': 'object', 'required': ['actos'], 'properties': {'actos': {'type': 'array', 'items': {
            'type': 'object', 'required': ['titulo'],
            'properties': {'titulo': {'type': 'string'}, 'sala': {'type': 'string'}, 'enlace': {'type': 'string'},
                           'sesiones': {'type': 'array', 'items': {'type': 'object', 'required': ['fecha', 'cita_fecha'], 'properties': {
                               'fecha': {'type': 'string'}, 'cita_fecha': {'type': 'string'}, 'hora': {'type': 'string'}, 'cita_hora': {'type': 'string'}}}},
                           'periodo': {'type': 'object', 'properties': {'inicio': {'type': 'string'}, 'fin': {'type': 'string'}, 'cita': {'type': 'string'}}},
                           'cita_sala': {'type': 'string'},
                           'precio': {'type': 'string'}, 'cita_precio': {'type': 'string'}}}}}}}


# ---------- configuración ----------
AUTO_PATH = ROOT / 'data' / 'agendas_auto.json'


def load_agendas(path=CONFIG_PATH, auto_path=AUTO_PATH):
    """Agendas configuradas y, detrás, las que el buscador de programas de festival pone solas (data/agendas_auto.json);
    si una está en las dos, manda la configurada."""
    try: out = json.loads(Path(path).read_text(encoding='utf-8')).get('agendas', [])
    except (OSError, ValueError): out = []
    if auto_path and path == CONFIG_PATH:
        have = {a.get('slug') for a in out}
        try: out += [a for a in json.loads(Path(auto_path).read_text(encoding='utf-8')).get('agendas', []) if a.get('slug') not in have]
        except (OSError, ValueError): pass
    return out


_BY_SOURCE = {}


def agenda_for_source(source):
    """Agenda de config/agendas_ia.json de una fuente venue_ia_<slug> (o {})."""
    if not _BY_SOURCE: _BY_SOURCE.update({'venue_ia_' + a['slug']: a for a in load_agendas() if a.get('slug')})
    return _BY_SOURCE.get(source, {})


def expand_urls(agenda, today):
    monday = today - dt.timedelta(days=today.weekday())
    # {hoy_unix} (30-10-2026, Paral·lel 62): segundos Unix de las 00:00 de hoy, para listados que piden «actos a partir de».
    midnight = int(dt.datetime.combine(today, dt.time(), tzinfo=dt.timezone.utc).timestamp())
    out = []
    for url in agenda.get('urls') or []:
        url = re.sub(r"\{lunes\+(\d+)\}", lambda m: (monday + dt.timedelta(days=int(m.group(1)))).isoformat(), url)
        # {año} y {año+1} (15-11-2026, calendario de La Lleialtat): la dirección solo cambia una vez al año.
        url = url.replace('{año+1}', str(today.year + 1)).replace('{año}', str(today.year))
        out.append(url.replace('{hoy_unix}', str(midnight)))
    return out


def unwrap_html(body):
    """Respuesta JSON que trae el HTML dentro (WordPress Ajax Load More: {"html": "...", "meta": {...}}; 30-10-2026,
    Paral·lel 62, cuya programación pinta 5 actos y carga el resto con un botón). Si no es eso, el cuerpo tal cual."""
    s = (body or '').lstrip()
    if not s.startswith('{'): return body
    try: data = json.loads(s)
    except ValueError: return body
    if isinstance(data, dict) and isinstance(data.get('html'), str): return data['html']
    return body


# ---------- limpieza de la página ----------
class _Cleaner(HTMLParser):
    # <header>, <form> y <button> no se saltan: muchas webs ponen dentro la cabecera de cada acto
    # (Antic Teatre: <article><header>fecha, título…</header>) o envuelven el listado en un filtro.
    SKIP = {'script', 'style', 'noscript', 'svg', 'nav', 'footer', 'iframe', 'template', 'select'}
    BLOCK = {'p', 'div', 'li', 'tr', 'br', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'article', 'dt', 'dd', 'td', 'th', 'time'}

    def __init__(self, base_url):
        super().__init__(convert_charrefs=True)
        self.base = base_url; self.parts = []; self.skip = 0; self.links = []; self.stack = []
        self.skipped = []   # etiquetas saltadas que siguen abiertas (15-11-2026, ver handle_endtag)
        self.opened = []; self.with_text = {}   # por enlace: si alguna de sus etiquetas <a> lleva texto (14-11-2026, block_link)

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP: self.skipped.append(tag); self.skip = len(self.skipped); return
        if self.skip: return
        if tag in self.BLOCK: self.parts.append('\n')
        if tag == 'a':
            href = dict(attrs).get('href') or ''
            url = urljoin(self.base, html.unescape(href)).split('#', 1)[0]
            if url.startswith(('http://', 'https://')):
                if url not in self.links: self.links.append(url)
                self.stack.append(self.links.index(url) + 1)
            else: self.stack.append(None)
            self.opened.append(len(self.parts))

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            # Un cierre cierra también lo que quedó abierto dentro (15-11-2026, TNC: un <svg> sin cerrar dentro de cada <nav>
            # dejaba la cuenta en positivo y se saltaba la página entera: 72 caracteres de 188.000). Un cierre sin apertura
            # no cuenta.
            if tag in self.skipped:
                while self.skipped and self.skipped.pop() != tag: pass
            self.skip = len(self.skipped); return
        if self.skip: return
        if tag == 'a' and self.stack:
            n = self.stack.pop(); start = self.opened.pop() if self.opened else len(self.parts)
            if n:
                self.with_text[n] = self.with_text.get(n, False) or any(p.strip() and not p.strip().startswith('[L') for p in self.parts[start:])
                self.parts.append(f' [L{n}] ')
        if tag in self.BLOCK: self.parts.append('\n')

    def handle_data(self, data):
        if not self.skip and data.strip():
            # Dos números de elementos distintos no se pegan (28-10-2026, Documenta: «02/11/2026» y «19:00 h» en dos
            # <span> daban «02/11/202619:00 h» y la hora no se podía leer). Solo entre cifra y cifra: una palabra
            # partida en dos etiquetas («<b>B</b>arcelona») sigue entera.
            prev = next((p for p in reversed(self.parts) if p), '')
            if prev and prev[-1:].isdigit() and data.lstrip()[:1].isdigit(): self.parts.append(' ')
            self.parts.append(data)


class Links(list):
    """La lista de enlaces de una página, con los que solo envuelven una imagen (sin texto): ``image_only`` (números Ln)."""
    image_only = frozenset()


# Enlace del bloque (14-11-2026, Phenomena): la ficha de cada película se enlaza solo desde su cartel (<a><img></a>) y su
# dirección es un número («index?pag=ficha&evento=2744»), así que ni la IA la señala ni la ruta dice de qué acto es. Vale
# la marca que va justo delante del título cuando ese enlace solo envuelve una imagen, sale una sola vez en la página y
# no hay nada entre los dos. Solo en las agendas con «enlace_del_cartel» en config/agendas_ia.json: en una web que ponga
# el cartel DEBAJO del título, la marca de delante sería la del acto anterior. (Zumzeig es lo contrario: el bloque entero es el enlace y su marca va detrás; ahí no aplica.)
BLOCK_LINK_GAP = 0   # pegados: otro título en medio («[L2] AKIRA … Krakatoa») sería el enlace de otro acto


def block_link(hay, tpos, links):
    only = getattr(links, 'image_only', None) or ()
    for p in tpos:
        seg = hay[max(0, p - 250):p]; marks = re.findall(r"\[l(\d+)\]", seg)
        if not marks: continue
        n = int(marks[-1]); mark = f"[l{n}]"
        if n not in only or not 1 <= n <= len(links) or hay.count(mark) != 1: continue
        if len(seg[seg.rfind(mark) + len(mark):].strip()) > BLOCK_LINK_GAP: continue
        parts = urlsplit(links[n - 1])
        if parts.path.strip('/') or parts.query: return links[n - 1]
    return ''


def clean(page, base_url):
    """(texto con marcas [Ln] tras cada enlace, lista de enlaces)."""
    parser = _Cleaner(base_url)
    try: parser.feed(page or ''); parser.close()
    except Exception: pass
    text = ''.join(parser.parts)
    lines = [' '.join(line.split()) for line in text.split('\n')]
    out, last = [], None
    for line in lines:
        if not line or line == last: continue
        out.append(line); last = line
    # Sin marcas de enlaces repetidas en la misma línea («[L3] [L3]»).
    joined = re.sub(r"(\[L\d+\])(?:\s*\1)+", r"\1", '\n'.join(out))
    links = Links(parser.links); links.image_only = {n for n, has in parser.with_text.items() if not has}
    return joined, links


MONTH_HEADING_RX = re.compile(r"(gener|febrer|marc|abril|maig|juny|juliol|agost|setembre|octubre|novembre|desembre|enero|febrero|marzo|mayo|junio|julio|"
                              r"agosto|septiembre|setiembre|octubre|noviembre|diciembre|january|february|march|april|may|june|july|august|september|"
                              r"october|november|december)(?: de)? (20\d\d)")


def chunks(text, size=CHUNK_CHARS):
    """Trozos de unas ``size`` letras por líneas enteras. Si la página ordena sus días bajo cabeceras de mes
    («Novembre 2026», «Dj. 12»…), cada trozo empieza con la cabecera vigente, que es una línea de la propia página
    (29-10-2026, Antic Teatre: sin ella, la IA daba a los días de un trozo sin mes el mes en curso)."""
    out, cur, heading, cur_has_heading = [], '', '', False
    for line in text.split('\n'):
        if len(cur) + len(line) + 1 > size and cur:
            out.append(cur); cur = ''; cur_has_heading = False
            if heading and not MONTH_HEADING_RX.fullmatch(fold(line)): cur = heading + '\n'
        if MONTH_HEADING_RX.fullmatch(fold(line)): heading = line
        cur += line + '\n'
    if cur.strip(): out.append(cur)
    return out


# ---------- comprobación ----------
def _positions(needle, hay):
    n = vfold(needle).strip(' .,;:"\'«»'); out = []
    if len(n) < 3: return out
    i = hay.find(n)
    while i >= 0: out.append(i); i = hay.find(n, i + 1)
    return out


def _date_from_quote(iso, quote, today, allow_past=False, far=400):
    """La fecha de la IA es coherente con su cita: el día está; el mes, el año y el día de la semana, si
    la cita los nombra, coinciden; sin mes en la cita, es la fecha futura más próxima con ese día."""
    try: d = dt.date.fromisoformat(str(iso)[:10])
    except ValueError: return None
    q = vfold(quote)
    if (d < today and not allow_past) or d < today - dt.timedelta(days=1200) or d > today + dt.timedelta(days=far): return None
    if not re.search(rf"(?<!\d)0?{d.day}(?!\d)", q): return None
    years = set(re.findall(r"\b(20\d\d)\b", q))
    if years and str(d.year) not in years: return None
    # «21/10», «21.10.26», «21-10-2026» (el guion solo con año: «22-26 octubre» es un intervalo de días).
    numeric = re.search(rf"(?<!\d)0?{d.day}\s*[/.]\s*(1[0-2]|0?[1-9])(?!\d)(?:\s*[/.]\s*(\d{{2,4}}))?|(?<!\d)0?{d.day}-(1[0-2]|0?[1-9])-(\d{{2,4}})", q)
    months = [m for m in MONTH_RX.findall(q)]
    if numeric:
        month, year = numeric.group(1) or numeric.group(3), numeric.group(2) or numeric.group(4)
        if int(month) != d.month: return None
        if year and int(year[-2:]) != d.year % 100: return None
    elif months:
        if not any(m[:3] in MONTHS[d.month] or m in MONTHS[d.month] for m in months): return None
    else:
        # Sin mes: tiene que ser la primera fecha futura con ese número de día.
        if allow_past: return None
        probe = today
        while probe.day != d.day: probe += dt.timedelta(days=1)
        if probe != d: return None
    wd = WEEKDAY_FULL.findall(q)
    if len(set(wd)) == 1 and wd[0] not in WEEKDAYS[d.weekday()]: return None
    # Abreviatura catalana pegada al día (29-10-2026, Antic Teatre: «Dv. 03» de julio publicado como martes 3 de
    # noviembre): si la cita la da, tiene que ser la de ese día de la semana.
    short = {a for a, n in WEEKDAY_SHORT_RX.findall(q) if int(n) == d.day}
    if short and not short & WEEKDAY_SHORT[d.weekday()]: return None
    return d


def _near(a_positions, b_positions, before, after):
    return any(-before <= b - a <= after for a in a_positions for b in b_positions)


def _own_day(hay, tpos, tlen, dpos, qlen, allowed):
    """¿Hay una aparición del título y una de la fecha cercanas sin la cabecera de otro día en medio? (5-11-2026, Espai Texas:
    en su cartelera por días, «RITA» sale hasta el 13 de diciembre y la IA le dio también las funciones de «L'ESTIUEIG» del 16
    al 23, que van unos días más abajo; la fecha estaba cerca de un «RITA», pero en el bloque de otros días.) Entre las dos solo
    pueden aparecer cabeceras del mismo día o de días que la IA da a este mismo acto (listas «Título · dv 20, ds 21, dg 22»)."""
    for t in tpos:
        for p in dpos:
            if not -NEAR_DATE_BEFORE <= p - t <= NEAR_DATE_AFTER: continue
            lo, hi = (p + qlen, t) if p < t else (t + tlen, p)
            if {int(n) for n in DAY_HEADER_RX.findall(hay[lo:hi])} <= allowed: return True
    return False


RANGE_RX = re.compile(r"(?<!\d)\d{1,2}[/.]\d{1,2}(?:[/.]\d{2,4})?\s*(?:-|–|al?)\s*\d{1,2}[/.]\d{1,2}(?:[/.]\d{2,4})?(?!\d)")


def _own_range(hay, tpos, tlen, ppos, qlen, near=1500):
    """El periodo es de este acto si entre su cita y el título no hay otro periodo (5-11-2026, Espai Texas: «RITA … 06/11/26 -
    13/12/26 BIOPIC … 18/09/26 - 29/01/27»: la IA le dio a RITA el periodo de BIOPIC, que también estaba a menos de 1.500
    caracteres)."""
    for t in tpos:
        for p in ppos:
            if not -near <= p - t <= near: continue
            lo, hi = (p + qlen, t) if p < t else (t + tlen, p)
            if not RANGE_RX.search(hay[lo:hi]): return True
    return False


def _same_place(a, b):
    a, b = fold(a), fold(b)
    return bool(a and b) and (a in b or b in a)


# «de 10 a 20 h», «de 17.30 a 19 h», «de les 10 a les 14 h»: franja; vale su hora de inicio (ver _glued en verify).
FRANJA_RX = re.compile(r"\b(?:de|des de)\s+(?:les\s+|las\s+)?([01]?\d|2[0-3])(?:[:.]([0-5]\d))?\s*(?:h\s*)?(?:a|fins a)\s+(?:les\s+|las\s+)?(?:[01]?\d|2[0-3]|24)(?:[:.][0-5]\d)?\s*h\b")


def verify(item, text, links, today, salas=None, other_places=False, own_name='', whole_page=False, poster_links=False, own_place=None):
    """(acto comprobado o None, motivos de descarte).

    ``whole_page`` (28-10-2026, In-Edit): la página es la ficha de un solo acto (enlazada desde la agenda con
    «seguir»: {«ficha»: true}); su título encabeza la página y las sesiones van después de la sinopsis, así que la
    cercanía al título no se exige. Las citas siguen teniendo que estar literalmente en la página."""
    hay = vfold(text); why = []
    _near_ = (lambda *a: True) if whole_page else _near
    title = ' '.join(str(item.get('titulo') or '').split())
    tpos = _positions(title, hay)
    if not title or not tpos: return None, ['título que no está en la página']
    # Actos que la propia página da por anulados o aplazados («[Acte ajornat]», «(ANULADO)»), o que no son para el
    # público («Exclusiu per a socis», justo después del título): no se publican (27-10-2026).
    if CANCELLED_RX.search(fold(title)): return None, ['acto anulado o aplazado según la página']
    if any(MEMBERS_RX.search(hay[p:p + len(title) + 300]) for p in tpos): return None, ['acto solo para socios']
    if whole_page and ONLINE_RX.search(hay): return None, ['acto en línea según su ficha']
    if whole_page and ELSEWHERE_RX.search(hay): return None, ['acto fuera de Barcelona según su ficha']
    out = {'titulo': title, 'sesiones': [], 'quotes': {}}
    # Sala (agendas de varias salas): una de las configuradas.
    if salas:
        sala = next((s for s in salas if fold(s['name']) == fold(item.get('sala'))), None)
        if not sala: return None, [f"sala no configurada: {item.get('sala')!r}"]
        out['sala'] = sala
    # «lugar» (23-11-2026, Cicle Mostra'T): la agenda es la página de un recinto (el centre cívic Parc Sandaru) y sus actos son ahí.
    # Un acto en ese recinto (su nombre o uno de sus «alias») lleva sus datos y no tiene que nombrarlo junto al título.
    elif own_place and str(item.get('sala') or '').strip() and any(_same_place(item['sala'], n) for n in [own_place.get('name', '')] + list(own_place.get('alias') or [])):
        out['sala'] = {'name': own_place['name'], 'address': own_place.get('address', '')}
    elif other_places and str(item.get('sala') or '').strip() and not _same_place(item['sala'], own_name):
        # Acto en otro lugar (Goethe-Institut en el Institut français, Casa Amèrica en Cinemes Girona):
        # el lugar tiene que estar escrito en la página, cerca del título.
        place = ' '.join(str(item['sala']).split())
        if not _near_(tpos, _positions(place, hay), 1500, 1500): return None, [f"lugar que no está junto al acto: {place!r}"]
        out['sala'] = {'name': place, 'address': ''}
    claimed = set()
    for s in item.get('sesiones') or []:
        try: claimed.add(dt.date.fromisoformat(str(s.get('fecha'))[:10]).day)
        except ValueError: pass
    for s in item.get('sesiones') or []:
        qd = str(s.get('cita_fecha') or ''); dpos = _positions(qd, hay)
        if not dpos: why.append(f"cita de fecha que no está en la página: {qd!r}"); continue
        # La fecha va delante (cabecera de día, hasta NEAR_DATE_BEFORE) o justo detrás del título.
        if not _near_(tpos, dpos, NEAR_DATE_BEFORE, NEAR_DATE_AFTER):
            why.append(f"fecha lejos del título: {qd!r}"); continue
        d = _date_from_quote(s.get('fecha'), qd, today)
        if not d: why.append(f"fecha que no cuadra con su cita: {s.get('fecha')} / {qd!r}"); continue
        if not whole_page and not _own_day(hay, tpos, len(vfold(title)), dpos, len(vfold(qd)), claimed | {d.day}):
            why.append(f"fecha del bloque de otro día en una cartelera por días: {s.get('fecha')} / {qd!r}"); continue
        hour = ''
        h, qh = str(s.get('hora') or '').strip(), str(s.get('cita_hora') or '')
        # Hora escrita justo detrás de la fecha (28-10-2026, Zumzeig «Ds 7.11.26 (19:00)», Documenta «02/11/2026 19:00 h»):
        # si la IA no da hora, se toma con reglas de la aparición de la fecha más cercana al título. Una sola hora,
        # pegada a esa fecha (como mucho 3 caracteres en medio); la cita es la fecha con su hora, tal cual en la página.
        def _glued():
            near = [p for p in dpos if any(-NEAR_DATE_BEFORE <= p - t <= NEAR_DATE_AFTER for t in tpos)] or ([] if not whole_page else dpos)
            # Primero la aparición que va detrás del título (listados «Título · fecha (hora)»); si no, la de delante.
            for p in sorted(near, key=lambda p: (not any(0 <= p - t <= NEAR_DATE_AFTER for t in tpos), min(abs(p - t) for t in tpos))):
                tail = hay[p + len(vfold(qd)):p + len(vfold(qd)) + 20]
                m = re.match(r"[\s(,·-]{0,3}([01]?\d|2[0-3])[:.]([0-5]\d)\s*h?\)?(?![\d:.]|\s*(?:-|–|a)\s*\d)", tail)
                if m: return f"{int(m.group(1)):02d}:{m.group(2)}", (qd + tail[:m.end()]).strip()
            # Una sola hora al final de una lista de fechas (14-11-2026, Fundació Miró: «14 i 28 de novembre, 12, 23 i 30 de desembre de
            # 2026, i 6 de gener de 2027, a les 11.30h»): vale si entre la fecha y «a les» solo hay más fechas.
            for p in near:
                tail = hay[p + len(vfold(qd)):p + len(vfold(qd)) + 220]
                m = re.search(r"\b(?:a les|a las|at|a la)\s+([01]?\d|2[0-3])(?:[:.]([0-5]\d))?\s*h\b", tail)
                if not m: continue
                between = MONTH_RX.sub(' ', tail[:m.start()])
                if len(re.sub(r"\b(?:de|del|d|i|y|and|of)\b|[\d\W_]+", '', between)) <= 3:
                    return f"{int(m.group(1)):02d}:{m.group(2) or '00'}", (qd + tail[:m.end()]).strip()
            # Franja horaria al final de la lista de fechas (7-12-2026, Disseny Market: «11, 12 i 13 de desembre, de 10 a 20 h»):
            # la hora del acto es la de inicio, como en la auditoría de enlaces (22-11-2026, Museu Picasso). Mismas condiciones:
            # entre la fecha y la franja solo hay más fechas. O la franja dentro de la propia cita de fecha (una sola).
            inside = list(FRANJA_RX.finditer(vfold(qd)))
            if len(inside) == 1: return f"{int(inside[0].group(1)):02d}:{inside[0].group(2) or '00'}", qd
            for p in near:
                tail = hay[p + len(vfold(qd)):p + len(vfold(qd)) + 220]
                m = FRANJA_RX.search(tail)
                if not m: continue
                between = MONTH_RX.sub(' ', tail[:m.start()])
                if len(re.sub(r"\b(?:de|del|d|i|y|and|of)\b|[\d\W_]+", '', between)) <= 3:
                    return f"{int(m.group(1)):02d}:{m.group(2) or '00'}", (qd + tail[:m.end()]).strip()
            return '', ''
        if not h or not re.fullmatch(r"\d{1,2}:\d{2}", h):
            gh, gq = _glued()
            if gh: h, qh = gh, gq
        if h:
            hpos = _positions(qh, hay)
            if re.fullmatch(r"\d{1,2}:\d{2}", h) and hpos and _near_(tpos, hpos, NEAR_TIME, NEAR_TIME) and f"{int(h[:-3]):02d}:{h[-2:]}" in times_in(qh):
                hour = f"{int(h[:-3]):02d}:{h[-2:]}"; out['quotes'].setdefault('time', qh)
            else: why.append(f"hora sin cita válida: {h} / {qh!r}")   # una hora de la IA que no cuadra no se sustituye: queda sin hora
        out['sesiones'].append((d.isoformat(), hour)); out['quotes'].setdefault('date', qd)
    p = item.get('periodo') or {}
    if p.get('inicio') and p.get('fin'):
        qp = str(p.get('cita') or ''); ppos = _positions(qp, hay)
        # El fin de un periodo puede estar lejos (14-11-2026: la colección «Joan Miró. Cercles», hasta el 12-3-2028).
        a, b = _date_from_quote(p['inicio'], qp, today, allow_past=True), _date_from_quote(p['fin'], qp, today, far=1200)
        if not a and b and str(p['inicio'])[:10] <= today.isoformat():
            # Obra en cartel desde antes de hoy («Del dv. 19.04.24 al dc. 30.12.26») que la IA recorta a
            # hoy: vale la primera fecha que da la cita, si es anterior a hoy.
            first = re.search(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?!\d)", fold(qp))
            if first:
                y = int(first.group(3)); y = y + 2000 if y < 100 else y
                try:
                    cand = dt.date(y, int(first.group(2)), int(first.group(1)))
                    if cand < today: a = cand
                except ValueError: pass
        if ppos and a and b and a <= b and _near_(tpos, ppos, 1500, 1500) and (whole_page or _own_range(hay, tpos, len(vfold(title)), ppos, len(vfold(qp)))):
            out['periodo'] = (a.isoformat(), b.isoformat()); out['quotes'].setdefault('date', qp)
        else: why.append(f"periodo sin cita válida: {p!r}")
    if not out['sesiones'] and not out.get('periodo'): return None, why or ['sin fecha comprobada']
    price, qpr = str(item.get('precio') or '').strip(), str(item.get('cita_precio') or '')
    if price:
        ppos = _positions(qpr, hay); digits = re.findall(r"\d+(?:[.,]\d+)?", price)
        ok = ppos and _near_(tpos, ppos, NEAR_PRICE, NEAR_PRICE) and (all(x in qpr for x in digits) if digits else FREE_RX.search(fold(qpr)))
        if ok: out['precio'] = price; out['quotes']['price'] = qpr
        else: why.append(f"precio sin cita válida: {price!r}")
    if whole_page:
        gp = GENERAL_PRICE_RX.search(' '.join(text.split()))
        if gp and gp.group(1) not in (out.get('precio') or ''):
            if out.get('precio'): why.append(f"precio de socio cambiado por el general: {out['precio']!r} → {gp.group(1)} €")
            out['precio'] = f"{gp.group(1)} €"; out['quotes']['price'] = gp.group(0)
    m = re.fullmatch(r"\[?L(\d+)\]?", str(item.get('enlace') or '').strip())
    if m and 1 <= int(m.group(1)) <= len(links):
        url = links[int(m.group(1)) - 1]
        if f"[l{m.group(1)}]" in hay: out['url'] = url
    # El enlace tiene que ser de ESTE acto (28-10-2026, Zumzeig: cada bloque entero es un enlace y su marca queda detrás,
    # así que la IA tomaba la del acto anterior: «Krakatoa» → /films/animals-bestials/). Si su ruta no comparte palabras
    # con el título y otro enlace de la página sí, se usa ese; si no hay ninguno, la página de la agenda.
    from src.official_dates import same_act
    if out.get('url') and urlsplit(out['url']).path.strip('/') and not same_act(title, urlsplit(out['url']).path):
        own = [l for l in links if urlsplit(l).netloc == urlsplit(out['url']).netloc and urlsplit(l).path.strip('/') and same_act(title, urlsplit(l).path)]
        if len(set(own)) == 1: why.append(f"enlace de otro acto ({out['url']}); vale {own[0]}"); out['url'] = own[0]
        else: why.append(f"enlace de otro acto descartado: {out['url']}"); out.pop('url')
    if poster_links and not out.get('url'):   # solo en las agendas que lo piden («enlace_del_cartel»): ver block_link
        own = block_link(hay, tpos, links)
        if own: out['url'] = own; out['enlace_de_bloque'] = True; why.append(f'enlace del cartel que va delante del título: {own}')
    return out, why


# Lista partida en páginas (15-11-2026, CaixaForum: se leían 8 actos de 62 porque el resto va tras «Carregar més resultats»).
# No se siguen las páginas: se avisa, para poner en la configuración la dirección que da la lista entera o un «seguir».
MORE_RX = re.compile(r"""id=["']loadMore["']|rel=["']next["']|class=["'][^"']*\b(?:load-?more|btn-viewmore|pagination|page-numbers)\b"""
                     r"""|>\s*(?:<[^>]+>\s*)*(?:Carregar m[eé]s|Cargar m[aá]s|Ver m[aá]s resultados|Veure m[eé]s resultats|Load more|Mostra'?n m[eé]s|P[aà]gina seg[uü]ent|Siguiente p[aá]gina)""", re.I)


def more_pages(body):
    return bool(MORE_RX.search(body or ''))


# ---------- IA ----------
def ask(agenda, text, page_url, today, key, requester=None, model=None, usage=None):
    from src import ai_assist
    requester = requester or ai_assist._request; model = model or ai_assist.MODEL
    found = []
    salas = [s['name'] for s in agenda.get('salas') or []]
    for part in chunks(text):
        context = {'sala': agenda['name'], 'salas_posibles': salas, 'otros_lugares': bool(agenda.get('otros_lugares')), 'pagina': page_url, 'hoy': today.isoformat(), 'texto': part}
        body = {'model': model, 'max_tokens': 16000,
                'system': [{'type': 'text', 'text': SYSTEM, 'cache_control': {'type': 'ephemeral'}}],
                'tools': [TOOL], 'tool_choice': {'type': 'tool', 'name': 'actos'},
                'messages': [{'role': 'user', 'content': json.dumps(context, ensure_ascii=False)}]}
        with ai_assist.usage_label('agendas_ia', f"{agenda['slug']} · {page_url}"):
            message = requester('POST', f'{ai_assist.API}/messages', key, body, timeout=180)
        if usage is not None:
            for k, v in (message.get('usage') or {}).items():
                if isinstance(v, int): usage[k] = usage.get(k, 0) + v
            usage.setdefault('stop_reasons', {}); reason = message.get('stop_reason') or '?'
            usage['stop_reasons'][reason] = usage['stop_reasons'].get(reason, 0) + 1
        for block in message.get('content') or []:
            if block.get('type') == 'tool_use' and block.get('name') == 'actos':
                found.extend(x for x in (block.get('input') or {}).get('actos') or [] if isinstance(x, dict))
    return found


# ---------- registros ----------
EXHIBITION_SEGMENTS = {'exposicions', 'exposicio', 'exposiciones', 'exposicion', 'exhibitions', 'exhibition', 'expos', 'expo'}


def venue_category(agenda, page_url='', act_url=''):
    """Categoría de la fuente para una ficha de la agenda (24-10-2026). Un museo o centro cultural
    (type «culture») programa de todo: talleres familiares, conciertos, visitas, charlas… Su tipo ya no
    hace que todo sea «Arte y exposiciones»: solo lo que está en su sección de exposiciones (un tramo de
    la ruta que es exactamente «exposicions», «exposiciones», «exhibitions»…; «exposicions-i-activitats»
    no cuenta). Manda la página del acto; la del listado, solo si el acto no tiene página propia.
    Lo demás se clasifica por título y texto, o lo decide la IA de pendientes.
    Las salas de música, teatro o cine siguen dando su categoría (None = la del tipo de sala)."""
    if agenda.get('type', 'culture') != 'culture': return None
    url = act_url if urlsplit(act_url or '').netloc else page_url
    segments = {seg.lower() for seg in urlsplit(url or '').path.split('/') if seg}
    return 'Arte y exposiciones' if segments & EXHIBITION_SEGMENTS else ''


# ---------- identidad y presencia de los actos (2-11-2026, autorreparación) ----------
# La IA no copia el título igual cada día («LUNES l DJ KHALI l SECRET ROOM l TECHNO…» → «DJ KHALI ALL NIGHT LONG | SECRET
# ROOM | SALA 2») y a veces cambia el enlace del acto: la clave de la ficha cambiaba, salía una ficha duplicada y la de
# ayer contaba como desaparecida (alertas de City Hall, Zumzeig y Espai Texas). Ahora el mismo acto se reconoce por día y
# palabras propias del título; lo que sigue escrito en la página no cuenta como desaparecido; lo que cae más allá del
# último día que enseña la página, tampoco.
_SHOW_NOISE = {'lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo', 'monday', 'tuesday', 'wednesday', 'wednesay',
               'thursday', 'friday', 'saturday', 'sunday', 'dilluns', 'dimarts', 'dimecres', 'dijous', 'divendres', 'dissabte', 'diumenge',
               'room', 'sala', 'salas', 'secret', 'main', 'all', 'night', 'long', 'pres', 'presents', 'presenta', 'guest', 'list', 'techno',
               'hard', 'house', 'tech', 'dark', 'melodic', 'indie', 'dance', 'city', 'hall', 'club', 'showcase', 'sessio', 'sesion', 'session',
               'nov', 'des', 'dic', 'oct', 'noviembre', 'novembre', 'diciembre', 'desembre'}


def show_words(title):
    """Palabras propias de un título (sin días, salas, géneros ni coletillas de club)."""
    return {w for w in _words(title, digits=True) if w not in _SHOW_NOISE}


def same_show(a, b):
    """¿Es el mismo acto? Igual sin acentos ni signos, o dos palabras propias en común (una sola si uno de los títulos no
    tiene más, y de 4 letras o más: «Naza», «DJ Khali»)."""
    fa, fb = ' '.join(re.findall(r'\w+', fold(a or '').lower())), ' '.join(re.findall(r'\w+', fold(b or '').lower()))
    if fa and fa == fb: return True
    wa, wb = show_words(a), show_words(b)
    common = _close(wa, wb)
    if len(common) >= 2: return True
    return bool(common) and min(len(wa), len(wb)) <= 1 and max(len(w) for w in common) >= 4


def norm_text(text):
    """Texto sin acentos, en minúsculas y con solo palabras separadas por un espacio (y un espacio a cada lado)."""
    return ' ' + ' '.join(re.findall(r'\w+', fold(text or '').lower())) + ' '


def page_mentions(page_text, title):
    """¿Sigue el título, tal cual (sin acentos ni signos), en el texto de la página (ya pasado por norm_text)? Solo
    títulos con alguna palabra propia: «Concert número 23» no se busca por «número»; se busca entero."""
    t = norm_text(title)
    return bool(t.strip()) and len(t.strip()) >= 4 and t in page_text


def page_horizon(accepted):
    """Último día que la página enseña con algún acto (sesiones o fin de periodo) en esta lectura."""
    days = [d for a in accepted for d, _ in a.get('sesiones') or []] + [a['periodo'][1] for a in accepted if a.get('periodo')]
    return max(days) if days else ''


def reuse_ids(conn, source, records, today):
    """A cada ficha nueva de esta lectura le pone la clave de la que ya había ese mismo día para el mismo acto (título o
    enlace distintos). Devuelve cuántas ha reconocido."""
    rows = conn.execute("SELECT id, title, substr(start_date,1,10) FROM source_records WHERE source=? AND end_date>=? AND eligibility<>'exclude'",
                        (source, today.isoformat())).fetchall()
    have = {rid for rid, _, _ in rows}
    taken = {r['id'] for r in records if r['id'] in have}
    by_day = {}
    for rid, title, day in rows: by_day.setdefault(day, []).append((rid, title))
    n = 0
    for r in records:
        if r['id'] in have: continue
        match = next((rid for rid, title in by_day.get(r['start'][:10], []) if rid not in taken and same_show(title, r['title'])), None)
        if match: r['id'] = match; taken.add(match); n += 1
    return n


def records_for(agenda, accepted, page_url, page_hash, model):
    """Fichas (forma de src.sync) de los actos comprobados: una por día con sus pases; un periodo, una ficha."""
    from src.venue_feeds import record_from_jsonld
    slug = 'ia_' + agenda['slug']
    out = []
    for act in accepted:
        sala = act.get('sala') or {'name': agenda['name'], 'address': agenda.get('address') or ''}
        venue = {'slug': slug, 'name': sala['name'], 'type': agenda.get('type', 'culture')}
        cat = venue_category(agenda, page_url, act.get('url') or '')
        if cat is not None: venue['category'] = cat
        address = {'@type': 'PostalAddress', 'streetAddress': sala.get('address') or '', 'addressLocality': 'Barcelona'}
        base = {'@type': 'Event', 'name': act['titulo'], 'url': act.get('url') or page_url,
                'location': {'@type': 'Place', 'name': sala['name'], 'address': address}}
        if act.get('precio'): base['offers'] = {'@type': 'Offer', 'price': act['precio']}
        if act.get('image'): base['image'] = act['image']
        days = {}
        for day, hour in act['sesiones']: days.setdefault(day, set()).add(hour)
        nodes = []
        # Festival leído como agenda (28-10-2026, In-Edit): cada sesión es un acto del festival (x_festival, src/festivals.py).
        if agenda.get('festival'): base['x_festival'] = agenda['festival']
        for day, hours in sorted(days.items()):
            times = sorted(h for h in hours if h)
            # x_time_verified: la hora sale de una cita comprobada en la página (una sesión de club a las 00:00 vale).
            nodes.append({**base, 'startDate': day + (('T' + times[0]) if times else ''), 'endDate': day, 'x_sessions': times, 'x_time_verified': bool(times)})
        if act.get('periodo') and not nodes:
            a, b = act['periodo']; nodes.append({**base, 'startDate': a, 'endDate': b})
        for node in nodes:
            record = record_from_jsonld(venue, node, page_url)
            if not record: continue
            if not act.get('url'):  # sin ficha propia: la clave lleva el título (varios actos en la misma página y día)
                record['id'] = hashlib.sha256(('\0'.join((slug, page_url, fold(act['titulo']), record['start']))).encode()).hexdigest()[:24]
            record['raw']['loagendo']['source_label'] = LABEL
            if agenda.get('familia'): record['raw']['loagendo']['family_audience'] = True   # festival o sala para público familiar (15-11-2026)
            record['raw']['ai_agenda'] = {'page': page_url, 'page_hash': page_hash, 'model': model, 'prompt_version': PROMPT_VERSION, 'quotes': act['quotes']}
            record['alerts'] = [a for a in record['alerts'] if a != 'VENUE_SCHEMA_ORG_EVENT'] + ['AI_EXTRACTED_VERIFIED']
            record['evidence_level'] = 'venue_page_ai_verified'; record['time_evidence_field'] = 'ia_cita'
            out.append(record)
    return out


def initialize(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS ai_agenda_pages (slug TEXT NOT NULL, url TEXT NOT NULL, text_hash TEXT NOT NULL, checked_at TEXT NOT NULL,
      changed_at TEXT, events INTEGER, PRIMARY KEY(slug, url));
    CREATE TABLE IF NOT EXISTS ai_agenda_reads (slug TEXT NOT NULL, url TEXT NOT NULL, text_hash TEXT NOT NULL, fingerprint TEXT NOT NULL,
      items_json TEXT NOT NULL, read_at TEXT NOT NULL, PRIMARY KEY(slug, url));
    CREATE TABLE IF NOT EXISTS ai_agenda_images (url TEXT PRIMARY KEY, image TEXT NOT NULL DEFAULT '', fetched_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS source_record_retirements (source TEXT NOT NULL, id TEXT NOT NULL, run_id INTEGER, retired_at TEXT NOT NULL,
      previous_eligibility TEXT, reason TEXT, restored_at TEXT);
    CREATE TABLE IF NOT EXISTS ai_agenda_misses (source TEXT NOT NULL, id TEXT NOT NULL, misses INTEGER NOT NULL, first_missing_at TEXT NOT NULL,
      last_run_id INTEGER, PRIMARY KEY(source, id));
    """)


# Imagen de la página propia del acto: la que la web ofrece para compartir (og:image); si no la ofrece (1-11-2026,
# Filmoteca: sus fichas de película no tienen og:image y la foto es la cabecera, con el título como texto alternativo),
# la primera imagen de contenido cuyo texto alternativo comparte palabras con el título del acto. Logos e iconos, nunca.
IMAGE_RULES_SINCE = '2026-11-01T16:00:00+00:00'   # lo que se buscó antes sin encontrar imagen se vuelve a mirar una vez
IMAGE_RETRY_DAYS = 7                              # y después, cada semana
_IMG_TAG = re.compile(r'<img\b[^>]*>', re.I | re.S)
_ATTR = re.compile(r'([a-zA-Z_:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.S)
_NOT_CONTENT = re.compile(r'logo|icon|sprite|favicon|avatar|placeholder|blank|pixel|banner-app|app_|badge|social|twitter|facebook|instagram|spotify|vimeo|youtube|ivoox', re.I)
_STOP = {'de', 'del', 'la', 'el', 'els', 'les', 'los', 'las', 'en', 'i', 'y', 'a', 'the', 'and', 'of', 'un', 'una', 'amb', 'con', 'per', 'por',
         # palabras de cartel que no distinguen un acto de otro
         'proyeccion', 'projeccio', 'vose', 'vos', 'dolby', 'atmos', 'sesion', 'sessio', 'concert', 'concierto', 'taller', 'tallers', 'visita',
         'visites', 'exposicio', 'exposicion', 'cinema', 'cine', 'teatre', 'teatro', 'festival', 'preestreno', 'estreno', 'estrena', 'banner',
         'banners', 'home', 'cartell', 'cartel', 'poster', 'header', 'imatge', 'imagen', 'foto', 'programa', 'agenda', 'jpg', 'jpeg', 'png', 'webp'}
_NEXT_TAG = re.compile(r'<(?:script|style)\b.*?</(?:script|style)>|<!--.*?-->|<[^>]+>', re.S | re.I)


def _words(text, digits=False):
    pattern = r'[^\W_]{3,}' if digits else r'[^\W\d_]{3,}'
    return {w for w in re.findall(pattern, fold(html.unescape(text or '')).lower()) if w not in _STOP and (not w.isdigit() or len(w) == 4)}


def _file_words(src):
    from urllib.parse import unquote, urlsplit as _split
    name = unquote(_split(src).path.rsplit('/', 1)[-1])
    return _words(re.sub(r'[_\-.()$+]+', ' ', name))


def _close(want, have):
    """Palabras del título que están en have, también recortadas («GODZILL» por «godzilla»)."""
    return {w for w in want if w in have or any(len(h) >= 5 and (w.startswith(h) or h.startswith(w)) for h in have)}


def content_image(page, title, listing=False):
    """Imagen del acto dentro de una página, sin og:image. En su propia página: la primera <img> de contenido cuyo alt o
    nombre de fichero comparte palabras con el título (dos, o la única si el título tiene una de 5 letras o más). En un
    listado (listing=True, el acto no tiene página propia: Phenomena): además, la imagen seguida de su título, es decir,
    con todas las palabras del título (año incluido) en el texto entre esa imagen y la siguiente. Logos e iconos, nunca."""
    want = _words(title, digits=listing)
    if not want or (len(want) == 1 and len(next(iter(want))) < 5): return ''
    need = min(2, len(want))
    tags = [(m.start(), m.end(), m.group(0)) for m in _IMG_TAG.finditer(page or '')]
    content = []
    for a, b, tag in tags:
        attrs = {k.lower(): (x if x is not None else y) for k, x, y in _ATTR.findall(tag)}
        src = attrs.get('src') or attrs.get('data-src') or ''
        if src and not src.startswith('data:') and not _NOT_CONTENT.search(src): content.append((a, b, src, attrs))
    for n, (a, b, src, attrs) in enumerate(content):
        named = _words(attrs.get('alt') or attrs.get('title') or '') | _file_words(src)
        if len(_close(want, named)) >= need: return html.unescape(src)
        if listing:
            stop = content[n + 1][0] if n + 1 < len(content) else len(page)
            block = _words(_NEXT_TAG.sub(' ', page[b:min(stop, b + 3000)]), digits=True)
            if _close(want, block) == want: return html.unescape(src)
    return ''


# Cabecera de la página del acto (1-11-2026, Filmoteca): la foto de la película va en la cabecera con el título
# internacional como texto alternativo («24 eyes» para «Nijushi no hitomi»), así que no coincide con el título.
# Solo en la página propia del acto y solo si la imagen usa un estilo de cabecera de Drupal/WordPress.
_HEADER_STYLE = re.compile(r'/styles/[^/]*(?:capcalera|cabecera|header|hero)[^/]*/', re.I)


def header_image(page):
    for m in _IMG_TAG.finditer(page or ''):
        attrs = {k.lower(): (x if x is not None else y) for k, x, y in _ATTR.findall(m.group(0))}
        src = attrs.get('src') or attrs.get('data-src') or ''
        if src and _HEADER_STYLE.search(src) and not _NOT_CONTENT.search(src): return html.unescape(src)
    return ''


# Foto de cabecera puesta como fondo (14-11-2026, Sala VOL): <div class="modal__hero" style="background-image: url(…)">.
# Solo en la página propia del acto, solo en un bloque cuya clase dice «hero» y nunca un logo o un icono.
_HERO_BG = re.compile(r'<[a-z0-9]+\b[^>]*\bclass="[^"]*hero[^"]*"[^>]*\bstyle="[^"]*background(?:-image)?\s*:\s*url\(\s*[\'"]?([^\'")\s]+)', re.I)


def hero_background(page):
    for m in _HERO_BG.finditer(page or ''):
        src = html.unescape(m.group(1))
        if not src.startswith('data:') and not _NOT_CONTENT.search(src): return src
    return ''


def _image(conn, url, fetcher, timeout, title=''):
    row = conn.execute('SELECT image, fetched_at FROM ai_agenda_images WHERE url=?', (url,)).fetchone()
    if row:
        from src.media import is_site_default
        stale = (row[0] and is_site_default(row[0])) or not row[0] and (row[1] < IMAGE_RULES_SINCE or row[1] < (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=IMAGE_RETRY_DAYS)).isoformat(timespec='seconds'))
        if not stale: return row[0], False
    from src.venue_feeds import og_meta, meta_tags
    status, final_url, page = fetcher(url, timeout)
    if status != 200: return (row[0] if row else ''), True   # sin respuesta: no se guarda, se vuelve a intentar
    tags = meta_tags(page)
    from src.media import is_site_default
    image = og_meta(page).get('og:image') or tags.get('twitter:image') or tags.get('twitter:image:src') or ''
    if image and is_site_default(image): image = ''   # la imagen por defecto de la web, no la del acto
    if not image: image = content_image(page, title) or header_image(page) or hero_background(page)
    if image: image = urljoin(final_url or url, image)
    with conn: conn.execute('INSERT OR REPLACE INTO ai_agenda_images(url,image,fetched_at) VALUES(?,?,?)', (url, image, dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')))
    return image, True


def _get(fetcher, url, timeout):
    """Una página; si no responde (HTTP 0: corte o tiempo agotado), un reintento tras RETRY_PAUSE (30-10-2026, MNAC)."""
    status, final_url, body = fetcher(url, timeout)
    if status == 0:
        import time; time.sleep(RETRY_PAUSE)
        status, final_url, body = fetcher(url, timeout)
    return status, final_url, body


def read_fingerprint(agenda, model=None):
    from src import ai_assist
    cfg = {'name': agenda.get('name'), 'salas': [s.get('name') for s in agenda.get('salas') or []], 'otros': bool(agenda.get('otros_lugares')), 'model': model or ai_assist.MODEL}
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def saved_read(conn, agenda, url, digest, today):
    """Respuesta de la IA guardada para este mismo texto, si vale (ver READ_CACHE_DAYS); si no, None."""
    if conn is None: return None
    try:
        row = conn.execute('SELECT text_hash, fingerprint, items_json, read_at FROM ai_agenda_reads WHERE slug=? AND url=?', (agenda['slug'], url)).fetchone()
    except Exception: return None
    if not row or row[0] != digest or row[1] != read_fingerprint(agenda): return None
    try: read_day = dt.date.fromisoformat(row[3][:10])
    except ValueError: return None
    if read_day.year != today.year or not 0 <= (today - read_day).days < READ_CACHE_DAYS: return None
    try: return json.loads(row[2])
    except ValueError: return None


def read_agenda(agenda, today, key, fetcher=None, requester=None, timeout=30, conn=None, force=False, usage=None):
    """Lee las páginas de una agenda: {'pages', 'accepted', 'rejected', 'unchanged'} (sin escribir fichas)."""
    from src.venue_feeds import fetch, fetch_full, robots_allows
    fetcher = fetcher or fetch
    result = {'pages': [], 'accepted': [], 'rejected': [], 'unchanged': True, 'text_chars': 0}
    fetched = []
    # 25-11-2026 (Antic Teatre): la huella de la página lleva el lector con reglas. Cambiar de lector (de IA a «cartelera_dias_semana»)
    # no cambiaba el texto de la página y la lectura nueva no llegaba a hacerse («página sin cambios»).
    reader_mark = f"reglas={agenda['reglas']}\0" if agenda.get('reglas') else ''
    # «seguir»: noticias o fichas enlazadas desde la página (el Zoo anuncia su Festa del Cor como noticia):
    # se leen también las primeras «max» cuyo enlace cumple «patron».
    follow = agenda.get('seguir') or {}
    queue, seen = list(expand_urls(agenda, today)), set()
    while queue:
        url = queue.pop(0)
        if url in seen: continue
        seen.add(url)
        if fetcher is fetch and not robots_allows(url): result['pages'].append({'url': url, 'error': 'robots.txt no lo permite'}); continue
        status, final_url, body = _get(fetch_full if fetcher is fetch and agenda.get('cabeceras_completas') else fetcher, url, timeout)
        body = unwrap_html(body)
        if status != 200: result['pages'].append({'url': url, 'error': f'HTTP {status}'}); continue
        text, links = clean(body, final_url or url)
        text = text[:MAX_CHARS]; digest = hashlib.sha256((f'{PROMPT_VERSION}\0' + ('horario_ficha2\0' if agenda.get('horario_ficha') else '') + reader_mark + text).encode()).hexdigest()[:20]
        # Página de datos (JSON) leída con reglas: la huella es la del cuerpo entero, no la de sus primeros 70.000 caracteres.
        if agenda.get('reglas') in RAW_RULES and (body or '').lstrip()[:1] in ('[', '{') or agenda.get('reglas') in RAW_RULES and re.match(r"\s*[\w$.]+\s*\(", body or ''):
            digest = hashlib.sha256(f'{PROMPT_VERSION}\0{body}'.encode()).hexdigest()[:20]; page_json = True
        else: page_json = False
        # Lector con reglas: la huella es la de lo que saca de la página (25-11-2026). La Puntual lleva su calendario en un script que
        # no está en el texto limpio; con la huella del texto, una función nueva no se habría leído.
        if not page_json and agenda.get('reglas') in RULE_READERS:
            try: got = RULE_READERS[agenda['reglas']](body, agenda, today, final_url or url)
            except Exception: got = None
            if got: digest = hashlib.sha256((f'{PROMPT_VERSION}\0' + reader_mark + json.dumps(got, ensure_ascii=False, sort_keys=True, default=str)).encode()).hexdigest()[:20]
        result['text_chars'] += len(text)
        page = {'url': url, 'hash': digest, 'chars': len(text), 'muestra': ' '.join(text.split())[:160]}
        if page_json: page['json'] = True
        if more_pages(body): page['mas'] = True   # la lista sigue en otra página que no se lee: se avisa (15-11-2026)
        if conn is not None and not force:
            row = conn.execute('SELECT text_hash FROM ai_agenda_pages WHERE slug=? AND url=?', (agenda['slug'], url)).fetchone()
            if not (row and row[0] == digest): result['unchanged'] = False
        else: result['unchanged'] = False
        fetched.append((page, text, links, final_url or url, body)); result['pages'].append(page)
        result.setdefault('bodies', {})[url] = body; result['bodies'][final_url or url] = body   # imágenes de los listados
        if follow.get('patron') and url in expand_urls(agenda, today):
            extra = [l for l in dict.fromkeys(links) if re.search(follow['patron'], l) and l not in seen][:int(follow.get('max', 8))]
            queue.extend(extra)
    # Sin cambios en ninguna página: no se llama a la IA. Si cambia una, se leen todas (las fichas de la
    # agenda se recalculan juntas y lo que falte deja de publicarse).
    if result['unchanged']: return result
    listing = set(expand_urls(agenda, today))
    for page, text, links, page_url, body in fetched:
        whole = bool(follow.get('ficha')) and page['url'] not in listing
        # «solo_fichas» (30-10-2026, MNAC): el listado solo sirve para encontrar las fichas; sus fechas, pegadas al acto
        # vecino, se atribuían mal. Los actos salen únicamente de la ficha de cada uno.
        if follow.get('solo_fichas') and page['url'] in listing: page['via'] = 'solo enlaces'; continue
        # Reglas antes que IA: si la página publica sus actos en schema.org, se toman de ahí (sin tokens).
        nodes = schema_nodes(body, agenda, today)
        if not nodes and agenda.get('reglas') in ('cartelera_por_dias', 'resum_agenda'):
            nodes = grid_nodes(text, agenda, today, page_url, links) if agenda['reglas'] == 'cartelera_por_dias' else resum_nodes(text, agenda, today, page_url)
            if nodes: page['via_note'] = 'cartelera por días leída con reglas'
        # schema.org incompleto (3-11-2026, auditoría M1, Teatre Apolo): un acto de pocos días con una sola fecha de inicio
        # («startDate» del sábado 19:30, «endDate» el domingo) cuando la página da más horas («SÁB 21 NOV 19:30 h · DOM 22
        # NOV 17:00 h»). Con reglas solo saldría la primera función: se lee con IA y la comprobación de citas de siempre.
        if not nodes and agenda.get('reglas') in RULE_READERS:
            nodes = RULE_READERS[agenda['reglas']](body, agenda, today, page_url)
            if nodes: page['via_note'] = 'leída con reglas'
            elif page.get('json'):   # datos que no tienen la forma esperada: fallo de la lectura, no texto para la IA
                page['error'] = 'datos de la agenda con una forma inesperada (%s)' % agenda['reglas']; page.pop('hash', None); continue
        if nodes and _schema_misses_sessions(nodes, text):
            page['via_note'] = 'schema.org con una sola función; leído con IA'; nodes = []
        # «solo_reglas» (14-11-2026, programas de festival con ficha estructurada por acto, elPetit): la ficha de un acto sin
        # sesiones en Barcelona (o ya pasadas) no se lee con IA; simplemente no da actos.
        if not nodes and follow.get('solo_reglas') and page['url'] not in listing:
            page['via'] = 'reglas (sin sesiones en Barcelona)'; page['events'] = 0; continue
        if nodes:
            result.setdefault('rules_nodes', []).extend((n, page_url, page['hash']) for n in nodes)
            page['events'] = len(nodes); page['via'] = 'reglas' if page.get('via_note') in ('cartelera por días leída con reglas', 'leída con reglas') else 'schema.org'
            continue
        items = None if force else saved_read(conn, agenda, page['url'], page['hash'], today)
        if items is not None: page['via'] = 'IA (lectura guardada)'
        else:
            page['via'] = 'IA'
            items = ask(agenda, text, page_url, today, key, requester=requester, usage=usage)
            result.setdefault('fresh_reads', {})[page['url']] = (page['hash'], items)
        result.setdefault('raw_items', 0); result['raw_items'] += len(items)
        for item in items:
            act, why = verify(item, text, links, today, agenda.get('salas'), bool(agenda.get('otros_lugares')), agenda['name'], whole_page=whole, poster_links=bool(agenda.get('enlace_del_cartel')), own_place=agenda.get('lugar'))
            if act:
                act['page'] = page_url; act['page_hash'] = page['hash']; act['why_partial'] = why
                if whole and not act.get('url'): act['url'] = page_url   # la ficha es la página propia del acto (imagen, enlace)
                result['accepted'].append(act)
            else: result['rejected'].append({'item': item, 'why': why, 'page': page_url})
        page['events'] = len(items)
    # Horario semanal de la página de cada acto de varios días sin hora (16-11-2026, David: «Rascacielos» de CaixaForum salía
    # «Varios días» y no aparecía en la agenda de cada sábado y domingo). «horario_ficha»: N lee como mucho N páginas de acto del
    # mismo sitio y toma, con reglas, el bloque «Horarios» (Sábados, de 11 a 14 h…). Sin bloque o sin forma reconocible, nada.
    budget_hf = int(agenda.get('horario_ficha') or 0)
    if budget_hf and result.get('rules_nodes'):
        hosts = {urlsplit(p['url']).netloc for p in result['pages'] if p.get('url')}
        getter = fetch_full if fetcher is fetch and agenda.get('cabeceras_completas') else fetcher
        # 22-11-2026: CaixaForum y CosmoCaixa responden 403 a muchas páginas de acto seguidas. El horario leído se guarda con
        # su página y su fecha de lectura; una lectura de menos de HORARIO_VIGENTE días se reutiliza sin volver a pedir la
        # página, y si la página no responde se mantiene el último leído (antes se perdía y la ficha volvía a «Varios días»).
        # Tras HORARIO_PARADA respuestas 403 o 429 seguidas no se piden más páginas de ese sitio; el resto, en la siguiente pasada.
        known = {}
        if conn is not None:
            try:
                for (raw,) in conn.execute("SELECT raw_json FROM source_records WHERE source=?", ('venue_ia_' + agenda['slug'],)):
                    a = (json.loads(raw).get('ai_agenda') or {}) if raw else {}
                    t = (a.get('quotes') or {}).get('horario')
                    if a.get('horario_de') and t: known[a['horario_de']] = (t, str(a.get('horario_leido') or ''))
            except (sqlite3.Error, ValueError, AttributeError): known = {}
        today_d = today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
        fresh_since = (today_d - dt.timedelta(days=HORARIO_VIGENTE)).isoformat()
        refused = 0
        for node, _, _ in result['rules_nodes']:
            u, start, end = str(node.get('url') or ''), str(node.get('startDate') or ''), str(node.get('endDate') or '')
            if not u or len(start) > 10 or not end or end[:10] == start[:10] or urlsplit(u).netloc not in hosts or node.get('x_schedule'): continue
            prev = known.get(u)
            keep = lambda: node.update({'x_schedule': prev[0], 'x_schedule_read': prev[1]}) if prev else None
            if prev and prev[1] >= fresh_since: keep(); continue
            if refused >= HORARIO_PARADA or budget_hf <= 0: keep(); continue
            budget_hf -= 1
            if fetcher is fetch and not robots_allows(u): keep(); continue
            try: status, _, page_body = _get(getter, u, timeout)
            except Exception: keep(); continue
            refused = refused + 1 if status in (403, 429) else 0
            if status != 200: keep(); continue
            found = page_schedule(page_body, start, end)
            if found: node['x_schedule'] = found; node['x_schedule_read'] = today_d.isoformat()
            if fetcher is fetch: import time as _t; _t.sleep(HORARIO_PAUSA)
    # Página propia de los actos que el listado da sin hora (28-10-2026, programas de festival): «seguir_actos»: N lee como
    # mucho N de esas páginas (mismo sitio, enlace del propio acto) y las comprueba como ficha de un acto (whole_page).
    budget = int(agenda.get('seguir_actos') or 0)
    if budget:
        hosts = {urlsplit(p['url']).netloc for p in result['pages'] if p.get('url')}
        for act in list(result['accepted']):
            if budget <= 0: break
            u = act.get('url') or ''
            # También el acto del que el listado solo da la primera y la última sesión (10-11-2026,
            # Disseny Hub «Club Llegim el Museu»: «28/10/2026 - 18:30 - 26/05/2027 - 19:30»; la página del acto da el programa
            # sesión a sesión). Su página manda si trae más sesiones que el listado.
            # La cita de fecha trae dos fechas («28/10/2026 - 18:30 - 26/05/2027 - 19:30») y el acto, como mucho dos sesiones: son el
            # principio y el fin del ciclo, no sus sesiones (pasado el 28-10 solo quedaba la del 26-5).
            bounds_only = len(act['sesiones']) <= 2 and len(re.findall(r'\d{1,2}/\d{1,2}/\d{2,4}', (act.get('quotes') or {}).get('date', ''))) >= 2
            if not u or (any(h for _, h in act['sesiones']) and not bounds_only) or urlsplit(u).netloc not in hosts or u in seen: continue
            seen.add(u); budget -= 1
            if fetcher is fetch and not robots_allows(u): continue
            status, final_url, body = _get(fetcher, u, timeout)
            if status != 200: continue
            text, links = clean(body, final_url or u); text = text[:MAX_CHARS]
            for item in ask(agenda, text, final_url or u, today, key, requester=requester, usage=usage):
                if fold(item.get('titulo') or '') != fold(act['titulo']) and fold(act['titulo']) not in fold(item.get('titulo') or ''): continue
                got, why = verify(item, text, links, today, agenda.get('salas'), bool(agenda.get('otros_lugares')), agenda['name'], whole_page=True, own_place=agenda.get('lugar'))
                if got and (any(h for _, h in got['sesiones']) and not bounds_only or bounds_only and len(got['sesiones']) > len(act['sesiones'])):
                    got['titulo'] = act['titulo']; got['page'] = final_url or u; got['page_hash'] = hashlib.sha256(text.encode()).hexdigest()[:20]; got['why_partial'] = why
                    got.setdefault('url', u); result['accepted'].append(got)
                    # La ficha del acto manda sobre la línea sin hora del listado: esa no se publica aparte (sin duplicados).
                    if act in result['accepted']: result['accepted'].remove(act)
    # Un mismo acto en dos páginas (semanas de la Filmoteca): una sola entrada por título y enlace.
    merged = {}
    for act in result['accepted']:
        k = (fold(act['titulo']), (act.get('sala') or {}).get('name', ''))  # noqa
        if k not in merged: merged[k] = act; continue
        m = merged[k]
        m['sesiones'] = sorted(set(m['sesiones']) | set(act['sesiones']))
        for field in ('url', 'precio', 'periodo'):
            if not m.get(field) and act.get(field): m[field] = act[field]
        m['quotes'] = {**act['quotes'], **m['quotes']}
    result['accepted'] = list(merged.values())
    return result


# Sesiones que no son para el público (14-11-2026, elPetit): en un centro penitenciario o en una escuela infantil. Y, en las
# agendas con «sin_escolares», las funciones de lunes a viernes antes de las 14:00 (funciones escolares de un festival infantil).
NOT_PUBLIC_PLACE = re.compile(r"penitenciari|penitenciario|\bpreso\b|\bprision\b|escola bressol|escuela infantil|\bebm\b|\bebi\b")


def public_session(node, agenda):
    loc = node.get('location') or {}
    if isinstance(loc, list): loc = loc[0] if loc else {}
    if NOT_PUBLIC_PLACE.search(fold((loc.get('name') or '') if isinstance(loc, dict) else '')): return False
    if agenda.get('sin_escolares'):
        start = str(node.get('startDate') or '')
        try: d = dt.datetime.fromisoformat(start[:19])
        except ValueError: return True
        if len(start) >= 16 and d.weekday() < 5 and d.hour < 14: return False
    return True


def schema_nodes(body, agenda, today):
    """Actos schema.org (Event…) de la página, en Barcelona y de hoy en adelante; en agendas de varias salas,
    solo los de una sala configurada (el nombre del lugar del acto la contiene)."""
    from src.venue_feeds import jsonld_events, _date
    out = []
    for node in jsonld_events(body or ''):
        end = _date(node.get('endDate')) or _date(node.get('startDate'))
        if not end or end < today.isoformat(): continue
        loc = node.get('location') or {}
        if isinstance(loc, list): loc = loc[0] if loc else {}
        addr = loc.get('address') if isinstance(loc, dict) else None
        town = fold(addr.get('addressLocality') or '') if isinstance(addr, dict) else ''
        if town and 'barcelona' not in town: continue
        if agenda.get('salas'):
            where = fold(loc.get('name') or '') if isinstance(loc, dict) else ''
            if not any(fold(s['name']) in where or where in fold(s['name']) for s in agenda['salas'] if where): continue
        if not public_session(node, agenda): continue
        # «Barcelona | Mercat de les Flors» (programas de varias ciudades, elPetit): el lugar es la sala, sin la ciudad delante.
        if isinstance(loc, dict) and re.match(r"(?i)\s*barcelona\s*[|·:-]\s*", loc.get('name') or ''):
            node = {**node, 'location': {**loc, 'name': re.sub(r"(?i)^\s*barcelona\s*[|·:-]\s*", '', loc['name'])}}
        out.append(node)
    from src.venue_feeds import merge_same_day
    return [n for _, n in merge_same_day([('', n) for n in out])]


# Cartelera por días leída con reglas, sin IA (10-11-2026, Espai Texas). Su página escribe cada día con funciones así:
# «Dt 10 nov. Dt 10 VIATGE AL PAÍS DELS BLANCS 16:00 BLUE HERON 16:15 … Dc 11 Dj 12 nov. Dj 12 …»: la cabecera del día con el mes,
# el día repetido y cada título con su hora; los días sin funciones salen solo como «Dc 11». La IA dejaba sin ver entre 170 y 190
# funciones por lectura. Se activa en config/agendas_ia.json con «reglas»: «cartelera_por_dias»; si una página no tiene esa forma
# (menos de GRID_MIN funciones), se lee con IA como siempre.
GRID_MIN = 5
_GRID_MONTHS = {'gen': 1, 'ene': 1, 'febr': 2, 'feb': 2, 'març': 3, 'marc': 3, 'mar': 3, 'abr': 4, 'maig': 5, 'may': 5, 'juny': 6, 'jun': 6,
                'jul': 7, 'ag': 8, 'ago': 8, 'set': 9, 'sep': 9, 'oct': 10, 'nov': 11, 'des': 12, 'dic': 12}
_GRID_DAY = r"D[ltmcxjvsg]"
_GRID_HEAD = re.compile(rf"\b({_GRID_DAY})\s?(\d{{1,2}})\s+(gen|ene|febr|feb|març|marc|mar|abr|maig|may|juny|jun|jul|ag|ago|set|sep|oct|nov|des|dic)\.?\s+\1\s?\2\b")
_GRID_STOP = re.compile(rf"\s(?:{_GRID_DAY})\s?\d{{1,2}}\b|\sDl\s+Dt\b")
_GRID_ITEM = re.compile(r"\s*(.+?)\s+([01]?\d|2[0-3])[:.]([0-5]\d)\b")


def own_links(text, links, page_url):
    """{título plegado: dirección} de los enlaces de la página cuyo texto es el título de un acto (14-11-2026, Espai Texas: la
    cartelera por días no enlaza cada función, pero la misma página lista las obras con su enlace «/espectacle/<obra>/»).
    Solo enlaces del mismo sitio con ruta propia, y solo si ese texto lleva siempre a la misma dirección."""
    host = urlsplit(page_url).netloc; here = page_url.rstrip('/'); found = {}
    for m in re.finditer(r"([^\[\]\n]+?)\s*\[L(\d+)\]", text or ''):
        n = int(m.group(2)); label = fold(' '.join(m.group(1).split())).strip(' ·-–|')
        if not label or len(label) > 120 or not 1 <= n <= len(links or []): continue
        url = links[n - 1]; parts = urlsplit(url)
        if parts.netloc != host or not parts.path.strip('/') or url.rstrip('/') == here: continue
        found.setdefault(label, set()).add(url)
    return {label: next(iter(urls)) for label, urls in found.items() if len(urls) == 1}


def grid_nodes(text, agenda, today, page_url, links=None):
    """Funciones de una cartelera por días como nodos tipo schema.org (uno por función), o [] si la página no tiene esa forma."""
    flat = ' '.join(re.sub(r"\s*\[L\d+\]", ' ', text or '').split())
    own = own_links(text, links, page_url) if links else {}
    out = []
    for m in _GRID_HEAD.finditer(flat):
        day, month = int(m.group(2)), _GRID_MONTHS[m.group(3)]
        year = today.year + (1 if month < today.month - 1 else 0)
        try: date = dt.date(year, month, day)
        except ValueError: continue
        wd = m.group(1).lower()
        if wd in {'dl', 'dt', 'dm', 'dc', 'dx', 'dj', 'dv', 'ds', 'dg'} and wd not in WEEKDAY_SHORT[date.weekday()]: continue   # día de la semana que no cuadra
        if date < today: continue
        body = flat[m.end():]
        stop = _GRID_STOP.search(' ' + body)
        body = body[:stop.start()] if stop else body[:400]
        items = [(t.strip(' ·-–|'), h, mi) for t, h, mi in _GRID_ITEM.findall(body)]
        # «CICLE ARTEC 19:00 SNOWPIERCER 19:00»: el ciclo y la película a la misma hora son una sola función, la de la película.
        items = [it for k, it in enumerate(items) if not (re.match(r'(?i)(?:cicle|ciclo|sessió|sesión)\b', it[0]) and k + 1 < len(items) and items[k + 1][1:] == it[1:])]
        for title, h, mi in items:
            if not title or len(title) > 120: continue
            out.append({'@type': 'Event', 'name': title, 'startDate': f'{date.isoformat()}T{int(h):02d}:{mi}:00', 'url': own.get(fold(title).strip(' ·-–|')) or page_url,
                        'location': {'@type': 'Place', 'name': agenda['name'], 'address': {'streetAddress': agenda.get('address') or '', 'addressLocality': 'Barcelona'}},
                        'x_quote': f"{m.group(0)} … {title} {h}:{mi}"})
    return out if len(out) >= GRID_MIN else []


# Resumen de agenda por días (14-11-2026, Casa Amèrica Catalunya): «Resum agenda Novembre», y para cada acto «13» · «DIVENDRES /
# 19:00 H» · (sección en mayúsculas) · título. La IA reescribía la fecha («13 de novembre») y la comprobación, con razón, la tiraba.
# Se activa con «reglas»: «resum_agenda».
_CA_MONTHS = {'gener': 1, 'febrer': 2, 'marc': 3, 'abril': 4, 'maig': 5, 'juny': 6, 'juliol': 7, 'agost': 8, 'setembre': 9, 'octubre': 10, 'novembre': 11, 'desembre': 12,
              'enero': 1, 'febrero': 2, 'marzo': 3, 'mayo': 5, 'junio': 6, 'julio': 7, 'agosto': 8, 'septiembre': 9, 'noviembre': 11, 'diciembre': 12}
_RESUM_DAY = re.compile(r"(dilluns|dimarts|dimecres|dijous|divendres|dissabte|diumenge|lunes|martes|miercoles|jueves|viernes|sabado|domingo)\s*/\s*([01]?\d|2[0-3])[:.]([0-5]\d)\s*h?$")
_CA_WD = {'dilluns': 0, 'dimarts': 1, 'dimecres': 2, 'dijous': 3, 'divendres': 4, 'dissabte': 5, 'diumenge': 6,
          'lunes': 0, 'martes': 1, 'miercoles': 2, 'jueves': 3, 'viernes': 4, 'sabado': 5, 'domingo': 6}


def resum_nodes(text, agenda, today, page_url):
    lines = [' '.join(re.sub(r"\[L\d+\]", ' ', l).split()) for l in (text or '').split('\n')]
    lines = [l for l in lines if l]
    month = None; out = []
    for i, line in enumerate(lines):
        m = re.match(r"(?i)resum (?:de l')?agenda\s+(\w+)", fold(line))
        if m and m.group(1) in _CA_MONTHS: month = _CA_MONTHS[m.group(1)]; continue
        if month is None or not re.fullmatch(r"\d{1,2}", line) or i + 2 >= len(lines): continue
        d = _RESUM_DAY.match(fold(lines[i + 1]))
        if not d: continue
        j = i + 2
        if lines[j].upper() == lines[j] and len(lines[j]) <= 40 and j + 1 < len(lines): j += 1   # sección («CINEMA», «LITERATURA I ESCENA»)
        title = lines[j]
        if re.fullmatch(r"\d{1,2}", title) or title.upper() == title: continue
        year = today.year + (1 if month < today.month - 1 else 0)
        try: date = dt.date(year, month, int(line))
        except ValueError: continue
        if date < today or date.weekday() != _CA_WD[d.group(1)]: continue   # día de la semana que no cuadra: no se toma
        out.append({'@type': 'Event', 'name': title, 'startDate': f"{date.isoformat()}T{int(d.group(2)):02d}:{d.group(3)}:00", 'url': page_url,
                    'location': {'@type': 'Place', 'name': agenda['name'], 'address': {'streetAddress': agenda.get('address') or '', 'addressLocality': 'Barcelona'}},
                    'x_quote': f"{line} {lines[i + 1]} … {title}"})
    return out if len(out) >= GRID_MIN else []


def _schema_misses_sessions(nodes, text):
    """La página de un acto (un solo nodo: en una cartelera con muchos no se toca nada) de 2 a 7 días, con una sola hora de
    inicio y sin lista de pases, cuando la página escribe más horas."""
    from src.venue_feeds import _date
    if len(nodes) != 1: return False
    hours = times_in(text or '')
    if len(hours) < 2: return False
    for n in nodes:
        a, b = _date(n.get('startDate')), _date(n.get('endDate'))
        try: span = (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days if a and b else 0
        except ValueError: span = 0
        if 1 <= span <= 7 and not n.get('x_sessions') and not n.get('subEvent') and not n.get('eventSchedule'): return True
    return False


def rules_records(agenda, nodes):
    """Fichas de los actos schema.org de la agenda (fuente venue_ia_<slug>, etiqueta «Datos de la sala»)."""
    from src.venue_feeds import record_from_jsonld
    venue = {'slug': 'ia_' + agenda['slug'], 'name': agenda['name'], 'type': agenda.get('type', 'culture'),
             'address': agenda.get('address') or ''}
    out = []
    for node, page_url, page_hash in nodes:
        cat = venue_category(agenda, page_url, str(node.get('url') or ''))
        record = record_from_jsonld({**venue, **({'category': cat} if cat is not None else {})}, node, page_url)
        if not record: continue
        record['raw'].setdefault('loagendo', {})['source_label'] = LABEL
        record['raw']['ai_agenda'] = {'page': page_url, 'page_hash': page_hash, 'model': ('reglas: ' + RULE_LABELS.get(agenda.get('reglas'), 'cartelera por días')) if node.get('x_quote') else 'reglas: schema.org',
                                      'prompt_version': PROMPT_VERSION, **({'quotes': {'date': node['x_quote']}} if node.get('x_quote') else {})}
        if node.get('x_family') or agenda.get('familia'): record['raw']['loagendo']['family_audience'] = True   # la sala lo lista en su sección de familia
        if node.get('x_schedule'):   # horario semanal de la página del acto (page_schedule), con su procedencia
            record['raw'].setdefault('normalized', {})['time_text'] = node['x_schedule']
            record['raw']['ai_agenda'].setdefault('quotes', {})['horario'] = node['x_schedule']
            record['raw']['ai_agenda']['horario_de'] = str(node.get('url') or '')
            if node.get('x_schedule_read'): record['raw']['ai_agenda']['horario_leido'] = node['x_schedule_read']
        record['evidence_level'] = 'venue_page_schema_org'
        out.append(record)
    return out


# ---------- datos que la web de la sala carga aparte o pinta en tarjetas, leídos con reglas (15-11-2026, David) ----------
# Tres salas cuya agenda completa no estaba en el texto que leía la IA, y que la publican ya ordenada:
#   «calendario_json» (La Lleialtat Santsenca): su calendario pide a «agenda2.lleialtat.cat/feed?callback=x&start=…&end=…» una
#       lista JSON(P) de {title, start, end, allDay, description}; la portada solo enseñaba 4 actos.
#   «agenda_nuxt» (Razzmatazz): la página enseña 12 días y el resto sale con «Load more» de «/agenda/_payload.json» (Nuxt),
#       con fecha, horas, sala, precios, estado (agotado, cancelado…), imagen y texto de cada acto.
#   «tarjetas» (CaixaForum): cada acto es una tarjeta con título, fecha o periodo, texto, imagen, precio y enlace; no hace
#       falta IA para leerlas (101 actos por pasada) y el botón de entrada da la hora de los de un día.
# Nada se deduce: lo que la fuente no da queda vacío. Una página JSON que no tiene la forma esperada es un fallo de la
# lectura (no se manda a la IA); una de tarjetas sin tarjetas se lee con IA como antes.
RAW_RULES = {'calendario_json', 'agenda_nuxt', 'tribe_rest'}
RULE_LABELS = {'resum_agenda': 'resumen de agenda', 'calendario_json': 'calendario de la sala', 'agenda_nuxt': 'datos de la agenda de la sala',
               'tarjetas': 'tarjetas del listado', 'calendario_simcal': 'calendario de la sala'}
_SOLD_TITLE = re.compile(r"\s*[\[(]\s*(?:places|entrades|localitats|entradas|plazas|localidades)\s+(?:exhaurides|esgotades|agotadas)\s*[\])]\s*", re.I)
_TAGS = re.compile(r"<[^>]+>")
_MORE_INFO = re.compile(r"\+?\s*(?:m[ée]s\s+)?informaci[óo]n?\s+aqu[íi]\.?\s*$", re.I)


def _plain(value):
    return ' '.join(html.unescape(_TAGS.sub(' ', str(value or ''))).split())


def _place(agenda, name=None):
    sala = next((s for s in agenda.get('salas') or [] if s.get('name') == name), None) if name else None
    return {'@type': 'Place', 'name': name or agenda['name'],
            'address': {'@type': 'PostalAddress', 'streetAddress': (sala or agenda).get('address') or '', 'addressLocality': 'Barcelona'}}


def _unjsonp(body):
    s = (body or '').strip()
    m = re.match(r"[\w$.]+\s*\(", s)
    if m:
        s = s[m.end():].rstrip().rstrip(';').rstrip()
        if s.endswith(')'): s = s[:-1]
    try: return json.loads(s)
    except ValueError: return None


def calendar_nodes(body, agenda, today, page_url):
    """Actos de un calendario que la web carga como lista JSON o JSONP ({title, start, end, allDay, description})."""
    items = _unjsonp(body)
    if not isinstance(items, list): return []
    link_page = agenda.get('enlace') or page_url
    out = []
    for it in items:
        if not isinstance(it, dict): continue
        title = ' '.join(html.unescape(str(it.get('title') or '')).split()); start = str(it.get('start') or ''); end = str(it.get('end') or '') or start
        if not title or not re.match(r"\d{4}-\d{2}-\d{2}", start): continue
        sold = bool(_SOLD_TITLE.search(title)); title = _SOLD_TITLE.sub(' ', title).strip()
        d0 = start[:10]; d1 = end[:10] if re.match(r"\d{4}-\d{2}-\d{2}", end) else d0
        try:
            if it.get('allDay') and d1 > d0: d1 = (dt.date.fromisoformat(d1) - dt.timedelta(days=1)).isoformat()   # el fin de un «todo el día» es el día siguiente al último
            dt.date.fromisoformat(d0)
        except ValueError: continue
        if d1 < today.isoformat(): continue
        raw_desc = str(it.get('description') or '')
        link = re.search(r"""href=["'](https?://[^"'\s>]+)""", raw_desc)
        node = {'@type': 'Event', 'name': title, 'url': link.group(1) if link else link_page, 'location': _place(agenda),
                'x_quote': f"{title} · {start[:16]}"}
        if it.get('allDay'): node.update(startDate=d0, endDate=d1)
        else:
            hour = start[11:16] if re.match(r"\d{2}:\d{2}", start[11:16]) else ''
            node.update(startDate=d0 + ('T' + hour if hour else ''), endDate=d1 + ('T' + end[11:16] if re.match(r"\d{2}:\d{2}", end[11:16]) else ''))
            if hour: node.update(x_sessions=[hour], x_time_verified=True)
        desc = _MORE_INFO.sub('', _plain(raw_desc)).strip()
        if desc: node['description'] = desc
        if sold: node['offers'] = {'@type': 'Offer', 'availability': 'https://schema.org/SoldOut'}
        out.append(node)
    return out


def _devalue(arr):
    """Lector del formato en que Nuxt guarda sus datos (devalue): una lista donde cada objeto y cada lista apuntan a sus
    valores por posición. Devuelve una función que reconstruye el valor de una posición (sin miniaturas ni reproductores)."""
    memo = {}; skip = {'metadata', 'embeds'}

    def get(i, depth=0):
        if isinstance(i, bool) or not isinstance(i, int) or i < 0 or i >= len(arr) or depth > 60: return None
        if i in memo: return memo[i]
        v = arr[i]
        if isinstance(v, dict):
            out = memo[i] = {}
            for k, j in v.items():
                if k not in skip: out[k] = get(j, depth + 1)
            return out
        if isinstance(v, list):
            if v and isinstance(v[0], str):   # valor con tipo: ["Reactive", posición], ["Date", "2026-…"]
                memo[i] = (v[1] if v[0] == 'Date' else get(v[1], depth + 1)) if len(v) == 2 else None
                return memo[i]
            out = memo[i] = []
            out.extend(get(j, depth + 1) for j in v)
            return out
        memo[i] = v
        return v
    return get


def _hhmm(value):
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(value or ''))
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m and int(m.group(1)) < 24 else ''


def _blocks_text(content):
    if isinstance(content, str): return _plain(content)
    if not isinstance(content, list): return ''
    paras = [''.join(str(c.get('text') or '') for c in (b.get('children') or []) if isinstance(c, dict)).strip() for b in content if isinstance(b, dict)]
    return '\n'.join(p for p in paras if p)


def _asset_url(image):
    asset = (image or {}).get('asset') if isinstance(image, dict) else None
    url = str((asset or {}).get('url') or '') if isinstance(asset, dict) else ''
    if not url.startswith('http') or url.lower().endswith('.svg'): return ''
    return url + '?w=1200&fit=max' if 'cdn.sanity.io/' in url and '?' not in url else url   # la misma imagen, a 1200 px de ancho


_STATUS = (('cancel', 'https://schema.org/EventCancelled'), ('aplaza', 'https://schema.org/EventPostponed'), ('ajorna', 'https://schema.org/EventPostponed'),
           ('cambio de recinto', 'https://ontoca.com/estado/VenueChanged'), ('canvi de recinte', 'https://ontoca.com/estado/VenueChanged'))


def nuxt_agenda_nodes(body, agenda, today, page_url):
    """Actos de la agenda de una web Nuxt (Razzmatazz) a partir de su «_payload.json»: conciertos («live») y, de cada noche
    de club («clubEvent»), una sesión por sala."""
    try: arr = json.loads(body or '')
    except ValueError: return []
    if not isinstance(arr, list) or not arr or not isinstance(arr[0], dict): return []
    raw = arr[0].get('data')
    for _ in range(4):
        raw = arr[raw] if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw < len(arr) else raw
        if isinstance(raw, list) and len(raw) == 2 and isinstance(raw[0], str): raw = raw[1]
    if not isinstance(raw, dict): return []
    key = next((k for k in raw if str(k).startswith('latestsAgendaEvents')), None)
    events = _devalue(arr)(raw[key]) if key else None
    if not isinstance(events, list): return []
    rooms = agenda.get('salas_reglas') or {}
    out = []

    def add(title, date, hour, slug, room, artists, prices, status, image, subtitle, content, tickets):
        names = [str(a.get('title') or '').strip() for a in artists or [] if isinstance(a, dict) and str(a.get('title') or '').strip()]
        title = ' '.join(str(title or '').split()) or ' + '.join(names)
        if not title or not slug or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(date or '')) or date < today.isoformat(): return
        node = {'@type': 'MusicEvent', 'name': title, 'url': urljoin(page_url, slug.strip('/') + '/'), 'startDate': date + ('T' + hour if hour else ''), 'endDate': date,
                'location': _place(agenda, rooms.get(room) or None), 'x_quote': f"{date} · {title}"}
        if hour: node.update(x_sessions=[hour], x_time_verified=True)
        texts = [str(subtitle or '').strip(), _blocks_text(content)] + [_blocks_text(a.get('content')) for a in artists or [] if isinstance(a, dict)]
        desc = '\n\n'.join(dict.fromkeys(t for t in texts if t))
        if desc: node['description'] = desc
        if names: node['performer'] = [{'@type': 'MusicGroup', 'name': n} for n in names]
        img = _asset_url(image) or next((u for u in (_asset_url(a.get('featuredImage')) for a in artists or [] if isinstance(a, dict)) if u), '')
        if img: node['image'] = img
        amounts = sorted({float(p['amount']) for p in prices or [] if isinstance(p, dict) and isinstance(p.get('amount'), (int, float)) and not isinstance(p.get('amount'), bool) and p['amount'] > 0})
        num = lambda x: str(int(x)) if x == int(x) else ('%.2f' % x).replace('.', ',')
        offer = {'@type': 'Offer'}
        if len(amounts) == 1: offer.update(price=num(amounts[0]), priceCurrency='€')
        elif amounts: offer.update(lowPrice=num(amounts[0]), highPrice=num(amounts[-1]), priceCurrency='€')
        if str(tickets or '').startswith('http'): offer['url'] = tickets
        state = fold(str((status or {}).get('title') or '')) if isinstance(status, dict) else ''
        if state.startswith('agotad') or state.startswith('exhaurid'): offer['availability'] = 'https://schema.org/SoldOut'
        mark = next((uri for word, uri in _STATUS if word in state), '')
        if mark: node['eventStatus'] = mark
        if len(offer) > 1: node['offers'] = offer
        out.append(node)

    for e in events:
        if not isinstance(e, dict): continue
        slug_of = lambda x: str(((x.get('slug') or {}) if isinstance(x.get('slug'), dict) else {}).get('current') or '')
        if e.get('_type') == 'clubEvent':
            for s in e.get('salas') or []:
                # «activeRoom»: false es una sala que esa noche no abre; la web no la enseña (prueba en vivo del 15-11-2026).
                if not isinstance(s, dict) or s.get('activeRoom') is False: continue
                sched = s.get('schedules') if isinstance(s.get('schedules'), dict) else {}
                add(s.get('title'), e.get('date'), _hhmm(sched.get('doorOpen')) or _hhmm(e.get('mainDoorOpen')), slug_of(s), None, s.get('artists'), e.get('prices'),
                    e.get('status'), s.get('artwork') or e.get('featuredImage'), s.get('subtitle'), s.get('content'), e.get('ticketUrl'))
        else:
            sched = e.get('schedules') if isinstance(e.get('schedules'), dict) else {}
            room = str((e.get('room') or {}).get('title') or '') if isinstance(e.get('room'), dict) else ''
            # Hora: la de apertura de puertas, como hasta ahora (es la que dan también Dice y Songkick); si no la da, la de inicio.
            add(e.get('title'), e.get('date'), _hhmm(sched.get('doorOpen')) or _hhmm(sched.get('eventStart')), slug_of(e), room, (e.get('artists') or []) + (e.get('secondaryArtists') or []),
                e.get('prices'), e.get('status'), e.get('featuredImage'), e.get('subtitle'), None, e.get('ticketUrl'))
    return out


_CARD_MONTHS = {'gener': 1, 'febrer': 2, 'marc': 3, 'abril': 4, 'maig': 5, 'juny': 6, 'juliol': 7, 'agost': 8, 'setembre': 9, 'octubre': 10, 'novembre': 11, 'desembre': 12,
                'enero': 1, 'febrero': 2, 'marzo': 3, 'mayo': 5, 'junio': 6, 'julio': 7, 'agosto': 8, 'septiembre': 9, 'setiembre': 9, 'noviembre': 11, 'diciembre': 12}
_CARD_DAY = re.compile(r"(?<!\d)(\d{1,2})(?!\d)(?:\s+(?:de\s+|d\s+)?(" + '|'.join(_CARD_MONTHS) + r")\b)?(?:\s+(?:de\s+|del\s+)?(\d{4})(?!\d))?")


def card_dates(text):
    """(inicio, fin) de «Dimarts 17 de novembre de 2026», «Del 7 al 29 de novembre de 2026», «Del 3 d’octubre de 2026 al 10 de
    gener de 2027», «Dissabte 28 i diumenge 29 de novembre de 2026»… o None si no es una fecha o un periodo completos."""
    flat = ' '.join(re.sub(r"['’`´]", ' ', fold(_DASHES.sub('-', text or ''))).split())
    parts = [(int(d), _CARD_MONTHS.get(m or ''), int(y) if y else None) for d, m, y in _CARD_DAY.findall(flat)]
    if not 1 <= len(parts) <= 2 or not parts[-1][1] or not parts[-1][2]: return None
    (d1, m1, y1), (d0, m0, y0) = parts[-1], parts[0]
    m0 = m0 or m1; y0 = y0 or (y1 if m0 <= m1 else y1 - 1)
    try: a, b = dt.date(y0, m0, d0), dt.date(y1, m1, d1)
    except ValueError: return None
    return (a.isoformat(), b.isoformat()) if a <= b else None


def card_days(text):
    """Fechas de una tarjeta como lista de (inicio, fin): un periodo («Del 7 al 29 de novembre de 2026») es una entrada; dos
    días sueltos («Dissabtes 21 de novembre i 5 de desembre de 2026», «Dissabte 28 i diumenge 29…») son dos (15-11-2026, CosmoCaixa)."""
    span = card_dates(text)
    if not span or span[0] == span[1]: return [span] if span else []
    flat = ' '.join(re.sub(r"['’`´]", ' ', fold(_DASHES.sub('-', text or ''))).split())
    found = list(_CARD_DAY.finditer(flat))
    if len(found) == 2 and re.fullmatch(r"\s+(?:i|y)\s+(?:[a-z]+\s+)?", flat[found[0].end():found[1].start()]): return [(span[0], span[0]), (span[1], span[1])]
    return [span]


# Tipo de acto que la sala pone sobre cada tarjeta («Taller», «Concert», «Projecció»…) → tipo schema.org, que da la categoría
# de la fuente (15-11-2026: sin esto, 37 de 53 fichas de CaixaForum quedaban «pendientes» de categoría y no se publicaban
# hasta que las clasificaba la IA). Lo que no está aquí se queda sin tipo y lo decide el título o la IA, como antes.
_CARD_KINDS = (('ExhibitionEvent', r"exposici"), ('ScreeningEvent', r"projecci|proyecci|cinef|cinema|\bcine\b|pel.?licul|documental|planetari"),
               ('MusicEvent', r"concert|concierto|recital"), ('EducationEvent', r"taller|laboratori|workshop"),
               ('TheaterEvent', r"espectacle|espectaculo|teatre|teatro|dansa|danza|titelles|titeres|circ\b|circo"),
               ('LiteraryEvent', r"conferencia|xerrada|charla|debat|dialeg|dialogo|trobada|encuentro|presentaci|col.?loqui|coloquio|curs\b|curso|seminari"))


def card_type(kind):
    text = fold(kind or '')
    return next((schema for schema, rx in _CARD_KINDS if re.search(rx, text)), '')


_CARD = re.compile(r"<article\b[^>]*\bclass=\"[^\"]*\bcard-txt\b[^\"]*\"[^>]*>(.*?)</article>", re.S | re.I)


def card_nodes(body, agenda, today, page_url):
    """Actos de un listado de tarjetas (CaixaForum): título, fecha o periodo, texto, imagen, precio, enlace propio y, si el
    botón de entrada la trae, la hora. Una tarjeta sin fecha («Activitat permanent») no da acto."""
    out = []
    first = lambda rx, s: (re.search(rx, s, re.S | re.I) or [None, ''])[1]
    exhibition = bool({seg.lower() for seg in urlsplit(page_url or '').path.split('/') if seg} & EXHIBITION_SEGMENTS)
    exhibition = exhibition or bool(agenda.get('exposiciones_en') and re.search(agenda['exposiciones_en'], page_url or ''))   # «/exposicions-ciencia-barcelona» (CosmoCaixa)
    family = bool(agenda.get('familia_en') and re.search(agenda['familia_en'], page_url or ''))
    for block in _CARD.findall(body or ''):
        title = _plain(first(r"<h[1-4][^>]*class=\"[^\"]*activity-title[^\"]*\"[^>]*>(.*?)</h[1-4]>", block))
        when = _plain(first(r"<time\b[^>]*>(.*?)</time>", block))
        href = html.unescape(first(r"<a\b[^>]*\bhref=\"([^\"]+)\"", block))
        if not title or not href: continue
        for a, b in card_days(when):
            if b < today.isoformat(): continue
            node = {'@type': 'ExhibitionEvent' if exhibition else 'Event', 'name': title, 'url': urljoin(page_url, href), 'startDate': a, 'endDate': b,
                    'location': _place(agenda), 'x_quote': f"{when} · {title}"}
            ticket = html.unescape(first(r"href=\"(https?://ticket\.[^\"]+)\"", block))
            day, hour = first(r"[?&]date=(\d{4}-\d{2}-\d{2})", ticket), _hhmm(first(r"[?&]time=(\d{1,2}:\d{2})", ticket))
            if a == b and day == a and hour: node.update(startDate=a + 'T' + hour, x_sessions=[hour], x_time_verified=True)
            desc = _plain(first(r"<div\b[^>]*class=\"[^\"]*primary-text[^\"]*\"[^>]*>(.*?)</div>", block))
            if desc: node['description'] = desc
            kind = _plain(first(r"<p\b[^>]*class=\"[^\"]*on-title[^\"]*\"[^>]*>(.*?)</p>", block))
            if kind: node['keywords'] = [kind]
            if kind and not exhibition and card_type(kind): node['@type'] = card_type(kind)
            img = html.unescape(first(r"<img\b[^>]*\bsrc=\"([^\"]+)\"", block))
            if img and not img.startswith('data:'): node['image'] = urljoin(page_url, img)
            price = first(r"data-is-price=\"(\d+(?:[.,]\d+)?)\"", block)
            offer = {'@type': 'Offer'}
            if price and float(price.replace(',', '.')) > 0: offer.update(price=price, priceCurrency='€')   # «0» puede ser «sin precio propio»: no se publica como gratis
            if ticket: offer['url'] = ticket
            buttons = fold(_plain(first(r"<div\b[^>]*class=\"[^\"]*card-block-btn[^\"]*\"[^>]*>(.*)$", block)))
            if re.search(r"\b(exhaurid|esgotad|agotad)", buttons): offer['availability'] = 'https://schema.org/SoldOut'
            if len(offer) > 1: node['offers'] = offer
            card_id = first(r'data-is-mater-id-explotacion="([^"]+)"', block)
            if card_id: node['x_id'] = card_id   # identificador de la sala, el mismo en todos los idiomas (traducciones oficiales)
            if family: node['x_family'] = True
            out.append(node)
    return out


_SIMCAL = re.compile(r"<li\b[^>]*\bclass=\"[^\"]*\bsimcal-event\b.*?</li>", re.S | re.I)


def simcal_nodes(body, agenda, today, page_url):
    """Funciones de un calendario del plugin Simple Calendar (15-11-2026, Sala Pangolí): cada acto del mes lleva su título y su
    «startDate» en microdatos. La limpieza de la página lo quitaba entero (va en capas ocultas) y la IA no veía nada. El enlace de
    «INFO I ENTRADES» solo se usa si nombra el acto (la sala a veces copia el de otra obra); si no, la página del calendario."""
    from urllib.parse import parse_qs
    out, seen = [], set()
    for block in _SIMCAL.findall(body or ''):
        title = _plain((re.search(r"itemprop=\"name\"[^>]*>(.*?)<", block, re.S) or re.search(r"simcal-event-title\"[^>]*>(.*?)<", block, re.S) or [None, ''])[1])
        start = (re.search(r"itemprop=\"startDate\"[^>]*\bcontent=\"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})", block) or [None, '', ''])
        day, hour = start[1], start[2]
        if not title or not day or day < today.isoformat() or (title, day, hour) in seen: continue
        seen.add((title, day, hour))
        href = html.unescape((re.search(r"<a\b[^>]*\bhref=\"([^\"]+)\"", block) or [None, ''])[1])
        if 'google.com/url' in href: href = (parse_qs(urlsplit(href).query).get('q') or [''])[0]
        words = [w for w in re.findall(r"[a-z0-9]{4,}", fold(title)) if w not in ('estrena',)]
        own = href if href.startswith('http') and urlsplit(href).netloc == urlsplit(page_url).netloc and any(w in fold(href) for w in words) else ''
        node = {'@type': 'TheaterEvent' if agenda.get('type') == 'theatre' else 'Event', 'name': title, 'url': own or page_url, 'startDate': f"{day}T{hour}", 'endDate': day,
                'location': _place(agenda), 'x_quote': f"{day} {hour} · {title}"}
        if hour != '00:00': node.update(x_sessions=[hour], x_time_verified=True)
        out.append(node)
    return out


_SCHEDULE_BLOCK = re.compile(r'<h2[^>]*class="[^"]*horarios-actividad[^"]*"[^>]*>.*?</h2>\s*<div[^>]*class="[^"]*activity-detail-block[^"]*"[^>]*>(.*?)</div>', re.S | re.I)
_DAY_LEAD = re.compile(r"^((?:(?:els?|les|los|las)\s+)?(?:dilluns|dimarts|dimecres|dijous|divendres|dissabtes?|diumenges?|lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?|festius|festivos|cada dia|todos los d[ií]as|de (?:dilluns|lunes|dimarts|martes)[^,:]{0,30})[^,:\d]{0,40}?),\s*(?=(?:de|d[’']|des de|desde|a les|a las|\d))", re.I)


_WEEKDAYS = ((0, r'dilluns|lunes'), (1, r'dimarts|martes'), (2, r'dimecres|mi[eé]rcoles'), (3, r'dijous|jueves'), (4, r'divendres|viernes'),
             (5, r'dissabtes?|s[aá]bados?'), (6, r'diumenges?|domingos?'))


def schedule_checks(text, start, end):
    """El horario leído cuadra con lo que dice el texto: los días que salen son de la semana que nombra (si nombra alguno) y tienen
    hora. 17-11-2026: «Del 13 d'octubre al 21 de desembre, els dilluns i els dimecres, a les 18 h» se leía como cada día."""
    from src.guia_schedule import weekly_rows, schedule_by_day
    rows = weekly_rows(text)
    if not rows or not start or not end: return False
    days = schedule_by_day(rows, start[:10], end[:10])
    if not days or not any(days.values()) or any(not v for v in days.values()): return False
    named = {n for n, rx in _WEEKDAYS if re.search(rf'\b(?:{rx})\b', text, re.I)}
    if named:
        got = {dt.date.fromisoformat(d).weekday() for d in days}
        festius = bool(re.search(r'festi(?:u|us|vo|vos)', text, re.I))
        if not got <= named and not (festius and got - named and len(got - named) <= 1 and len(days) <= 3 * len(named) + 10): return False
    return True


def page_schedule(body, start='', end=''):
    """«Sábados: de 11 a 14 h y de 17 a 20 h · Domingos y festivos: de 11 a 14 h» del bloque «Horarios» de la página del acto
    (CaixaForum, CosmoCaixa), o '' si no hay bloque, no tiene forma de horario semanal o lo leído no cuadra (schedule_checks)."""
    m = _SCHEDULE_BLOCK.search(body or '')
    if not m: return ''
    lines = [_plain(x) for x in re.findall(r'<p[^>]*>(.*?)</p>', m.group(1), re.S | re.I)] or [_plain(m.group(1))]
    lines = [_DAY_LEAD.sub(lambda g: g.group(1).strip() + ': ', x) for x in lines if x]
    text = ' · '.join(lines)
    if not text or len(text) > 300: return ''
    if start and end: return text if schedule_checks(text, start, end) else ''
    from src.guia_schedule import weekly_rows
    return text if weekly_rows(text) else ''


def card_texts(body):
    """{identificador de la sala: (título, texto, enlace)} de un listado de tarjetas, sin mirar fechas: para leer la misma lista
    en otro idioma (15-11-2026, CaixaForum publica cada acto en catalán y en castellano con el mismo identificador)."""
    out = {}
    first = lambda rx, s: (re.search(rx, s, re.S | re.I) or [None, ''])[1]
    for block in _CARD.findall(body or ''):
        card_id = first(r'data-is-mater-id-explotacion="([^"]+)"', block)
        title = _plain(first(r"<h[1-4][^>]*class=\"[^\"]*activity-title[^\"]*\"[^>]*>(.*?)</h[1-4]>", block))
        desc = _plain(first(r"<div\b[^>]*class=\"[^\"]*primary-text[^\"]*\"[^>]*>(.*?)</div>", block))
        href = html.unescape(first(r"<a\b[^>]*\bhref=\"([^\"]+)\"", block))
        if card_id and (title or desc): out.setdefault(card_id, (title, desc, href))
    return out


def tribe_nodes(body, agenda, today, page_url):
    """Webs WordPress con The Events Calendar (22-11-2026, Moog: su página de agenda unas noches da los 40 actos y otras
    solo el del día). Se lee su API pública (/wp-json/tribe/events/v1/events), con reglas y la misma conversión que
    src/venue_feeds.tribe_rest_nodes. Si la API dice que hay más de una página, no se toma nada: una lectura a medias
    retiraría actos que siguen en pie (hay que subir per_page en la URL de config/agendas_ia.json)."""
    from src.venue_feeds import tribe_rest_nodes
    try: data = json.loads(body)
    except ValueError: return []
    if not isinstance(data, dict) or not isinstance(data.get('events'), list): return []
    try:
        if int(data.get('total_pages') or 1) > 1: return []
    except (TypeError, ValueError): return []
    venue = {'name': agenda['name'], 'feed': {'url': page_url, 'lugar': agenda['name']}}
    day = today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
    nodes, _ = tribe_rest_nodes(venue, fetcher=lambda u, t: (200, u, body), today=day)
    return [n for _, n in nodes]


def events_theme_nodes(body, agenda, today, page_url):
    """Calendario de funciones que la web escribe en la página como «var events_theme_arr = [...]» (23-11-2026, La Puntual):
    una entrada por función con título, enlace de la obra, día («MM/DD/AAAA») y hora. Se lee con reglas, sin IA; las
    funciones del mismo día y obra van juntas en una ficha (venue_feeds.merge_same_day)."""
    from src.venue_feeds import merge_same_day
    m = re.search(r"events_theme_arr\s*=\s*(\[.*?\])\s*;", body or '', re.S)
    if not m: return []
    try: items = json.loads(m.group(1))
    except ValueError: return []
    place = {'@type': 'Place', 'name': agenda['name'], 'address': {'@type': 'PostalAddress', 'streetAddress': agenda.get('address') or '', 'addressLocality': 'Barcelona'}}
    day0 = (today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])).isoformat()
    out = []
    for it in items if isinstance(items, list) else []:
        title, url, hour = html.unescape(str(it.get('title') or '')).strip(), str(it.get('url') or ''), str(it.get('event_hour') or '').strip()
        if not title or not url.startswith('http'): continue
        if hour and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", hour): hour = ''
        for d in it.get('event_dates') or []:
            mm = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(d))
            if not mm: continue
            day = f"{mm.group(3)}-{mm.group(1)}-{mm.group(2)}"
            if day < day0: continue
            start = f"{day}T{hour.zfill(5)}:00" if hour else day
            out.append(('', {'@type': 'TheaterEvent', 'name': title, 'url': url, 'startDate': start, 'endDate': start, 'location': place}))
    return [n for _, n in merge_same_day(out)]


# Cartelera en lista con el día de la semana y el número del día, sin mes ni año (24-11-2026, Antic Teatre: su página de
# programación pone todas las funciones del año, «Dj. 26 · 20:00 · DVOYE», y la IA, con el texto cortado, dejó de dar horas).
_DOW = {'dl': 0, 'dm': 1, 'dt': 1, 'dx': 2, 'dc': 2, 'dj': 3, 'dv': 4, 'ds': 5, 'dg': 6}
_DIES_ITEM = re.compile(r'entry-day-week">\s*([A-Za-z]{2})\.?\s*</span>\s*<span class="entry-day-num">\s*(\d{1,2})\s*</span>(.*?)</article>', re.S)


def _dies_dates(items, today):
    """Fechas de una lista de (día de la semana, día del mes) en orden, sin mes: se prueba cada mes de inicio de los últimos
    14 y se avanza de mes cuando el día baja o el día de la semana no cuadra (meses sin funciones). Vale el inicio más
    reciente con el que cuadran todos; si ninguno cuadra, nada (no se adivina)."""
    def run(y, m):
        out, prev = [], 0
        for wd, d in items:
            if d < prev: m += 1
            for _ in range(4):
                y2, m2 = y + (m - 1) // 12, (m - 1) % 12 + 1
                try: day = dt.date(y2, m2, d)
                except ValueError: day = None
                if day and day.weekday() == wd: break
                m += 1
            else: return None
            out.append(day); prev = d
        return out
    for back in range(0, 15):
        y, m = today.year, today.month - back
        while m < 1: m += 12; y -= 1
        got = run(y, m)
        if got and got[0] <= today + dt.timedelta(days=31): return got
    return None


def dies_nodes(body, agenda, today, page_url):
    from src.venue_feeds import merge_same_day
    found = [(m.group(1).lower(), int(m.group(2)), m.group(3)) for m in _DIES_ITEM.finditer(body or '')]
    found = [f for f in found if f[0] in _DOW]
    if not found: return []
    day0 = today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
    dates = _dies_dates([(_DOW[w], d) for w, d, _ in found], day0)
    if not dates: return []
    place = {'@type': 'Place', 'name': agenda['name'], 'address': {'@type': 'PostalAddress', 'streetAddress': agenda.get('address') or '', 'addressLocality': 'Barcelona'}}
    out = []
    for (w, d, rest), day in zip(found, dates):
        if day < day0: continue
        url = re.search(r'class="entry-link"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*class="entry-link"', rest)
        title = re.search(r'<h3 class="entry-title"><span>(.*?)</span>', rest, re.S)
        if not url or not title: continue
        name = html.unescape(re.sub(r'<[^>]+>', ' ', title.group(1))).strip()
        hour = re.search(r'entry-time">\s*([01]?\d|2[0-3])[:.]([0-5]\d)', rest)
        node = {'@type': 'TheaterEvent', 'name': name, 'url': html.unescape(url.group(1) or url.group(2)),
                'startDate': f"{day.isoformat()}T{int(hour.group(1)):02d}:{hour.group(2)}:00" if hour else day.isoformat(), 'location': place}
        node['endDate'] = node['startDate']
        who = re.search(r'entry-author"><span>(.*?)</span>', rest, re.S)
        if who: node['performer'] = [{'@type': 'PerformingGroup', 'name': html.unescape(re.sub(r'<[^>]+>', ' ', who.group(1))).strip()}]
        tickets = re.search(r'entry-tickets">\s*<a href="([^"]+)"', rest)
        if tickets: node['offers'] = {'@type': 'Offer', 'url': html.unescape(tickets.group(1))}
        out.append(('', node))
    return [n for _, n in merge_same_day(out)]


# Calendario del CCCB (2-12-2026): «desembre 2026» como título de cada mes, cada día con su número y sus actos (enlace, título,
# rótulo y hora). Antes se leía con IA como «programa de la World Press Photo» y la IA ponía los actos en otros meses.
_CCCB_TOKEN = re.compile(r'<h2 class="[^"]*text-capitalize[^"]*">\s*([a-zç]+)\s+(20\d\d)\s*</h2>|agenda-card-date-num">\s*(\d{1,2})\s*<|<li class="agenda-card-item[^"]*">(.*?)</li>', re.S | re.I)
_CA_MONTHS = {'gener': 1, 'febrer': 2, 'març': 3, 'marc': 3, 'abril': 4, 'maig': 5, 'juny': 6, 'juliol': 7, 'agost': 8, 'setembre': 9, 'octubre': 10, 'novembre': 11, 'desembre': 12}
_MEMBERS_ONLY = re.compile(r'exclusiva per (?:als|a) (?:Amics|socis)', re.I)


def cccb_nodes(body, agenda, today, page_url):
    from src.venue_feeds import merge_same_day
    day0 = today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today)[:10])
    place = {'@type': 'Place', 'name': agenda['name'], 'address': {'@type': 'PostalAddress', 'streetAddress': agenda.get('address') or '', 'addressLocality': 'Barcelona'}}
    year = month = day = None; out = []
    for m in _CCCB_TOKEN.finditer(body or ''):
        if m.group(1):
            month, year, day = _CA_MONTHS.get(m.group(1).lower()), int(m.group(2)), None; continue
        if m.group(3):
            day = int(m.group(3)); continue
        item = m.group(4)
        if not (year and month and day) or _MEMBERS_ONLY.search(item): continue
        try: date = dt.date(year, month, day)
        except ValueError: continue
        if date < day0: continue
        url = re.search(r'<a href="([^"]+)"', item); title = re.search(r'agenda-card-title">(.*?)</p>', item, re.S)
        if not url or not title: continue
        name = html.unescape(re.sub(r'<[^>]+>', ' ', title.group(1))).strip()
        name = ' '.join(name.split())
        hour = re.search(r'agenda-card-date-time">\s*([01]?\d|2[0-3])[:.]([0-5]\d)', item)
        start = f"{date.isoformat()}T{int(hour.group(1)):02d}:{hour.group(2)}:00" if hour else date.isoformat()
        node = {'@type': 'Event', 'name': name, 'url': html.unescape(url.group(1)), 'startDate': start, 'endDate': start, 'location': place}
        text = re.search(r'agenda-card-text[^"]*">(.*?)</div>', item, re.S)
        if text: node['description'] = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', text.group(1))).split())[:300]
        img = re.search(r'<img [^>]*src="([^"]+)"', item)
        if img: node['image'] = urljoin(page_url, html.unescape(img.group(1)))
        kicker = re.search(r'agenda-card-pretitle hu-mobile">(.*?)</p>', item, re.S)
        if kicker: node['keywords'] = [k for k in (' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', kicker.group(1))).split()),) if k]
        out.append(('', node))
    return [n for _, n in merge_same_day(out)]


RULE_READERS = {'calendario_json': calendar_nodes, 'agenda_nuxt': nuxt_agenda_nodes, 'tarjetas': card_nodes, 'calendario_simcal': simcal_nodes, 'tribe_rest': tribe_nodes, 'calendario_funciones': events_theme_nodes, 'cartelera_dias_semana': dies_nodes, 'agenda_cccb': cccb_nodes}


INCOMPLETE_REREADS = 1   # 6-11-2026: relecturas seguidas por «lectura incompleta»; ver needs_reread


def needs_reread(conn, source):
    """¿Hay que volver a leer la agenda aunque la página no cambie? Siempre tras una retirada frenada. Tras una lectura
    incompleta, como mucho INCOMPLETE_REREADS veces seguidas (6-11-2026, Espai Texas: su cartelera por días sale incompleta
    lectura tras lectura, 174 a 186 funciones sin ver, y se releía cada pocas horas, 16 páginas por vez, hasta que su web
    empezó a cortar la conexión). Si la relectura también sale incompleta, la IA no da más de sí con esa página y se
    espera a que cambie."""
    rows = conn.execute("SELECT warning_json FROM sync_runs WHERE source=? AND status='completed' AND rows_received>0 ORDER BY id DESC LIMIT ?",
                        (source, INCOMPLETE_REREADS + 1)).fetchall()
    if not rows: return False
    last = rows[0][0] or ''
    if RETIRE_HELD_MARK in last: return True
    if INCOMPLETE_MARK not in last: return False
    return not (len(rows) > INCOMPLETE_REREADS and all(INCOMPLETE_MARK in (r[0] or '') for r in rows))


UNREAD_MARK = 'página sin leer'


def unread_pages(res):
    """Avisos de las páginas de la agenda que no respondieron en una lectura que sí leyó otras (15-11-2026, CaixaForum: su
    filtro deja pasar unas páginas y otras no). Lo ya publicado de esas páginas se queda; se reintenta en unas horas."""
    return [f"{UNREAD_MARK} · {p['url']} · {p['error']}" for p in res.get('pages') or [] if str(p.get('error') or '').startswith('HTTP ')]


def sync_agenda(conn, agenda, key, today=None, fetcher=None, requester=None, timeout=30, force=False):
    """Lee una agenda y guarda sus fichas (fuente venue_ia_<slug>)."""
    from src.media import register
    from src.sync import _upsert_record, initialize as init_sync, now_utc
    from src.venue_feeds import fetch
    from src import ai_assist
    from mvp.catalog import initialize as init_catalog
    today = today or dt.date.today(); fetcher = fetcher or fetch
    init_sync(conn); init_catalog(conn); initialize(conn)
    source = 'venue_ia_' + agenda['slug']; usage = {}
    with conn:
        run_id = conn.execute('INSERT INTO sync_runs(source,started_at,status,cursor) VALUES(?,?,?,?)', (source, now_utc(), 'running', '0')).lastrowid
    try:
        # Retirada frenada en la última lectura: se vuelve a leer aunque la página no cambie, para confirmarla o deshacerla.
        if needs_reread(conn, source): force = True
        res = read_agenda(agenda, today, key, fetcher=fetcher, requester=requester, timeout=timeout, conn=conn, usage=usage, force=force)
        errors = [p['error'] for p in res['pages'] if p.get('error')]
        if errors and len(errors) == len(res['pages']): raise RuntimeError('; '.join(errors))
        if res['unchanged']:
            now = now_utc()
            with conn:
                for p in res['pages']:
                    if p.get('hash'): conn.execute('UPDATE ai_agenda_pages SET checked_at=? WHERE slug=? AND url=?', (now, agenda['slug'], p['url']))
                conn.execute("UPDATE sync_runs SET finished_at=?,status='completed',http_status=200,pages=?,rows_received=0,rows_mutated=0,warning_json=? WHERE id=?",
                             (now, len(res['pages']), json.dumps(['página sin cambios: no se llama a la IA'] + unread_pages(res)), run_id))
            return {'source': source, 'status': 'completed', 'unchanged': True, 'rows_received': 0, 'rows_mutated': 0, 'usage': usage}
        images = 0
        bodies = res.get('bodies') or {}
        for act in res['accepted']:
            url = act.get('url') or ''
            # Sin página propia (el enlace es el listado, o no hay): la imagen del listado seguida de su título.
            where = act.get('page') or ''
            # También cuando el enlace es el del cartel del listado (Phenomena): su imagen es esa, la que va con su título.
            if where in bodies and (not url or url in bodies or act.get('enlace_de_bloque')):
                found = content_image(bodies[where], act.get('titulo') or '', listing=True)
                if found: act['image'] = urljoin(where, found); continue
            if url and urlsplit(url).netloc and images < IMAGE_BUDGET:
                try:
                    image, fetched = _image(conn, url, fetcher, timeout, act.get('titulo') or ''); images += fetched
                    if image: act['image'] = urljoin(url, image)
                except Exception: pass
        # Página cambiada que ya no trae ningún acto cuando la sala tenía programación (Filmoteca en mantenimiento,
        # 25-10-2026: «temporalment fora de servei»): es un fallo de la fuente, no un vacío de programación. Se marca
        # como fallida (la vigilancia avisa a la tercera) y no se deja de publicar nada.
        if not res['accepted'] and not res.get('rules_nodes'):
            active = conn.execute("SELECT COUNT(*) FROM source_records WHERE source=? AND end_date>=? AND eligibility<>'exclude'", (source, today.isoformat())).fetchone()[0]
            if active >= EMPTY_PAGE_MIN_ACTIVE:
                # Qué trae la página (1-11-2026, Laut): tamaño y primeras palabras, para ver si es mantenimiento, cookies o rediseño.
                seen_pages = '; '.join('%s: %d caracteres, «%s»' % (p['url'], p.get('chars', 0), p.get('muestra', '')) for p in res['pages'] if p.get('hash'))
                # Qué propuso la IA y por qué se descartó (2-11-2026, Laut): sin esto el parte no decía si la página venía vacía
                # o si la comprobación tiraba los actos.
                why = '; '.join(f"{str((r.get('item') or {}).get('titulo') or '')[:40]}: {', '.join(r.get('why') or [])[:80]}" for r in res['rejected'][:3])
                proposed = 'la IA no propuso ningún acto' if not res.get('raw_items') else f"la IA propuso {res['raw_items']} y se descartaron todos ({why})"
                # Parte de las páginas sin responder (6-12-2026, MNAC: las 4 primeras del listado fallaron y solo respondió la
                # última, vacía): no es una web rediseñada, es una lectura a medias. Se dice así; nada se retira.
                if errors:
                    raise RuntimeError('lectura a medias: %d de %d páginas no respondieron (%s) y las que respondieron no traen actos (tenía %d vigentes); nada se retira · %s'
                                       % (len(errors), len(res['pages']), errors[0], active, seen_pages))
                raise RuntimeError('la página ha cambiado y no trae ningún acto (tenía %d vigentes): web caída, rediseñada o sin programación publicada · %s · %s' % (active, proposed, seen_pages))
        model = ai_assist.MODEL
        page_hash = ','.join(sorted({p.get('hash', '') for p in res['pages'] if p.get('hash')}))
        records = []
        for act in res['accepted']: records += records_for(agenda, [act], act['page'], act['page_hash'], model)
        records += rules_records(agenda, res.get('rules_nodes') or [])
        recognised = reuse_ids(conn, source, records, today)   # el mismo acto con otro título o enlace: misma ficha (2-11-2026)
        seen = set(); records = [r for r in records if not (r['id'] in seen or seen.add(r['id']))]
        mutated = 0; now = now_utc()
        with conn:
            for record in records:
                mutated += int(_upsert_record(conn, run_id, record)[0])
                image = record['raw'].get('image') or ''
                if image.startswith(('https://', 'http://')):
                    register(conn, source, record['id'], image, alt=record['title'], credit=record['venues'][0]['name'])
            # Lo que ya no está en la página (y aún no ha pasado) deja de publicarse; no se borra y queda anotado.
            held = None; duplicates, still_there = [], 0
            if records and not errors:
                current_full = conn.execute("SELECT id, eligibility, title, substr(start_date,1,10), substr(end_date,1,10) FROM source_records WHERE source=? AND end_date>=? AND eligibility<>'exclude'",
                                            (source, today.isoformat())).fetchall()
                current_rows = [r[:4] for r in current_full]; ends = {r[0]: r[4] for r in current_full}
                current = [(rid, el) for rid, el, _, _ in current_rows]
                # Autorreparación (2-11-2026): antes de contar un acto como desaparecido,
                # 1) si es la misma sesión que otra ficha de esta lectura (título o enlace distintos), es un duplicado: se une
                #    a la buena (deja de publicarse, anotado y recuperable, sin borrar nada);
                # 2) si su título sigue escrito en la página, la IA no lo vio esta vez: no cuenta;
                # (Se probó también no contar lo que cae después del último día que enseña la página, pero una sala que quita
                # sus actos futuros los dejaría publicados: descartado.)
                by_day_seen = {}
                for r in records: by_day_seen.setdefault(r['start'][:10], []).append((r['id'], r['title']))
                page_text = norm_text(html.unescape(_NEXT_TAG.sub(' ', ' '.join(bodies.values())))) if bodies else ''
                missing, duplicates, still_there = [], [], 0
                for rid, el, title, day in current_rows:
                    if rid in seen: continue
                    twin = next((sid for sid, st in by_day_seen.get(day, []) if same_show(st, title)), None)
                    # Periodo sustituido por sus sesiones (14-11-2026, Club Llegim el Museu: «28/10/2026 - 26/05/2027» del listado y,
                    # desde la página del acto, cada sesión): el periodo es un duplicado de ellas y deja de publicarse.
                    if not twin and ends.get(rid, day) > day:
                        twin = next((r['id'] for r in records if r['start'][:10] == r.get('end', r['start'])[:10] and day <= r['start'][:10] <= ends[rid]
                                     and same_show(r['title'], title)), None)
                    if twin: duplicates.append((rid, el, twin)); continue
                    if page_text and page_mentions(page_text, title): still_there += 1; continue
                    missing.append((rid, el))
                for rid, el, twin in duplicates:
                    conn.execute("UPDATE source_records SET eligibility='exclude' WHERE source=? AND id=?", (source, rid))
                    conn.execute('DELETE FROM ai_agenda_misses WHERE source=? AND id=?', (source, rid))
                    conn.execute('INSERT INTO source_record_retirements(source,id,run_id,retired_at,previous_eligibility,reason) VALUES(?,?,?,?,?,?)',
                                 (source, rid, run_id, now, el, 'duplicado de %s: la misma sesión con otro título o enlace' % twin))
                kept = {rid for rid, _, _, _ in current_rows if rid not in seen and rid not in {d[0] for d in duplicates} and rid not in {m[0] for m in missing}}
                if kept: conn.execute('DELETE FROM ai_agenda_misses WHERE source=? AND id IN (%s)' % ','.join('?' * len(kept)), (source, *kept))
                current = [(rid, el) for rid, el in current if rid not in {d[0] for d in duplicates}]
                if len(missing) >= RETIRE_HOLD_MIN and len(missing) > len(current) * RETIRE_HOLD_RATIO:
                    prev = [w for (w,) in conn.execute("SELECT warning_json FROM sync_runs WHERE source=? AND id<? AND status='completed' AND rows_received>0 "
                                                       "ORDER BY id DESC LIMIT ?", (source, run_id, RETIRE_HOLD_RUNS - 1))]
                    streak = 1
                    for w in prev:
                        if RETIRE_HELD_MARK not in (w or ''): break
                        streak += 1
                    if streak < RETIRE_HOLD_RUNS:
                        held = '%s: %d de %d actos vigentes ya no salen en la página; siguen publicados (lectura %d de %d)' % (
                            RETIRE_HELD_MARK, len(missing), len(current), streak, RETIRE_HOLD_RUNS)
                conn.execute('DELETE FROM ai_agenda_misses WHERE source=? AND id IN (%s)' % ','.join('?' * len(seen)), (source, *seen)) if seen else None
                for rid, el in missing:
                    conn.execute('INSERT INTO ai_agenda_misses(source,id,misses,first_missing_at,last_run_id) VALUES(?,?,1,?,?) '
                                 'ON CONFLICT(source,id) DO UPDATE SET misses=misses+1,last_run_id=excluded.last_run_id', (source, rid, now, run_id))
                if not held:
                    mass = len(missing) >= RETIRE_HOLD_MIN and len(missing) > len(current) * RETIRE_HOLD_RATIO
                    reason = 'no sale en la página en %d lecturas seguidas' % (RETIRE_HOLD_RUNS if mass else RETIRE_MISSES)
                    for rid, el in missing:
                        misses = conn.execute('SELECT misses FROM ai_agenda_misses WHERE source=? AND id=?', (source, rid)).fetchone()[0]
                        if misses < RETIRE_MISSES: continue
                        conn.execute("UPDATE source_records SET eligibility='exclude' WHERE source=? AND id=?", (source, rid))
                        conn.execute('DELETE FROM ai_agenda_misses WHERE source=? AND id=?', (source, rid))
                        conn.execute('INSERT INTO source_record_retirements(source,id,run_id,retired_at,previous_eligibility,reason) VALUES(?,?,?,?,?,?)',
                                     (source, rid, run_id, now, el, reason))
            for p in res['pages']:
                if p.get('hash'):
                    conn.execute('INSERT INTO ai_agenda_pages(slug,url,text_hash,checked_at,changed_at,events) VALUES(?,?,?,?,?,?) '
                                 'ON CONFLICT(slug,url) DO UPDATE SET text_hash=excluded.text_hash,checked_at=excluded.checked_at,changed_at=excluded.changed_at,events=excluded.events',
                                 (agenda['slug'], p['url'], p['hash'], now, now, p.get('events', 0)))
            fp = read_fingerprint(agenda)
            for url, (digest, items) in (res.get('fresh_reads') or {}).items():
                conn.execute('INSERT INTO ai_agenda_reads(slug,url,text_hash,fingerprint,items_json,read_at) VALUES(?,?,?,?,?,?) '
                             'ON CONFLICT(slug,url) DO UPDATE SET text_hash=excluded.text_hash,fingerprint=excluded.fingerprint,items_json=excluded.items_json,read_at=excluded.read_at',
                             (agenda['slug'], url, digest, fp, json.dumps(items, ensure_ascii=False), today.isoformat()))   # el día de la lectura
            warn = [held] if held else []
            # Muchos actos que siguen en la página y la IA no vio (Zumzeig, 2-11-2026: 12 de 39): se vuelve a leer en unas horas.
            if records and not errors and still_there >= RETIRE_HOLD_MIN:
                warn.append(f"{INCOMPLETE_MARK}: {still_there} actos siguen en la página y la IA no los vio; se vuelve a leer en unas horas")
            if records and not errors and (recognised or duplicates or still_there):
                warn.append(f"autorreparación · {recognised} reconocidos con otro título o enlace · {len(duplicates)} duplicados unidos · "
                            f"{still_there} siguen en la página sin que la IA los viera")
            warn += [f"más resultados sin leer · {p['url']}" for p in res['pages'] if p.get('mas')]
            warn += unread_pages(res)
            warn += [f"{len(res['rejected'])} actos descartados por no pasar la comprobación"] if res['rejected'] else []
            # Motivos de cada descarte (28-10-2026): para revisar una agenda nueva sin volver a gastar IA.
            warn += [f"descartado · {str((r.get('item') or {}).get('titulo') or '')[:80]} · {'; '.join(r.get('why') or [])[:240]} · {r.get('page', '')}" for r in res['rejected'][:200]]
            warn += [f"parcial · {a['titulo'][:80]} · {'; '.join(a.get('why_partial') or [])[:240]} · {a.get('page', '')}" for a in res['accepted'] if a.get('why_partial')][:200]
            conn.execute("UPDATE sync_runs SET finished_at=?,status='completed',http_status=200,pages=?,rows_received=?,rows_mutated=?,warning_json=? WHERE id=?",
                         (now, len(res['pages']) + images, len(records), mutated, json.dumps(warn), run_id))
        return {'source': source, 'status': 'completed', 'via': sorted({p.get('via') for p in res['pages'] if p.get('via')}), 'rows_received': len(records), 'rows_mutated': mutated,
                'rejected': len(res['rejected']), 'images_fetched': images, 'usage': usage, **({'held': held} if held else {})}
    except Exception as error:
        with conn: conn.execute("UPDATE sync_runs SET finished_at=?,status='failed',warning_json=?,error=? WHERE id=?", (now_utc(), json.dumps([str(error)]), str(error)[:500], run_id))
        return {'source': source, 'status': 'failed', 'rows_received': 0, 'rows_mutated': 0, 'error': str(error), 'usage': usage}


HORARIO_VIGENTE = 7   # días que vale un horario leído de la página del acto antes de volver a pedirla (22-11-2026)
HORARIO_PARADA = 3    # respuestas 403/429 seguidas tras las que se deja de pedir páginas de acto en esa pasada (22-11-2026)
HORARIO_PAUSA = 4     # segundos entre páginas de acto del mismo sitio (22-11-2026; antes 0,5: ráfagas que acababan en 403)
HTTP_RETRIES = 5   # 15-11-2026 (CaixaForum, HTTP 403 un día sí y otro no): reintentos seguidos, uno cada 4 horas, antes de esperar al día siguiente


def needs_retry(conn, source):
    """¿La última lectura falló, entera o en alguna página, porque la web no respondió bien (HTTP 403, 5xx, sin conexión)? Se
    reintenta en la pasada de cada 4 horas, como mucho HTTP_RETRIES veces seguidas; después, solo la lectura diaria. No se
    cambia cómo se presenta el lector ni se insiste más deprisa."""
    try: rows = conn.execute("SELECT status, COALESCE(error,''), COALESCE(warning_json,'') FROM sync_runs WHERE source=? AND status<>'running' ORDER BY id DESC LIMIT ?",
                             (source, HTTP_RETRIES + 1)).fetchall()
    except sqlite3.OperationalError: return False

    def http_trouble(status, error, warnings):
        if status == 'failed': return bool(re.match(r"HTTP \d", error))
        try: return any(str(w).startswith(UNREAD_MARK) for w in json.loads(warnings or '[]'))
        except ValueError: return False
    if not rows or not http_trouble(*rows[0]): return False
    streak = 0
    for row in rows:
        if not http_trouble(*row): break
        streak += 1
    return streak <= HTTP_RETRIES


def withdraw_retired_agendas(conn, day):
    """Agendas desactivadas con «retirar_fichas» (2-12-2026, World Press Photo: el buscador de festivales leía como su programa
    el calendario entero del CCCB y publicaba sus actos como actividades del festival): sus fichas vigentes dejan de publicarse,
    con el motivo de la configuración y anotadas en source_record_retirements. Nada se borra; volver a activar la agenda y
    restaurarlas con scripts/restaurar_retirados.py las devuelve."""
    done = {}
    for a in load_agendas():
        if a.get('activa') or not a.get('retirar_fichas'): continue
        source = 'venue_ia_' + a['slug']
        rows = conn.execute("SELECT id, eligibility FROM source_records WHERE source=? AND eligibility<>'exclude' AND substr(COALESCE(NULLIF(end_date,''),start_date),1,10)>=?", (source, day)).fetchall()
        if not rows: continue
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
        reason = 'agenda desactivada: ' + str(a['retirar_fichas'] if isinstance(a['retirar_fichas'], str) else a.get('nota_desactivada') or '')[:300]
        with conn:
            for rid, el in rows:
                conn.execute("UPDATE source_records SET eligibility='exclude' WHERE source=? AND id=?", (source, rid))
                conn.execute('INSERT INTO source_record_retirements(source,id,run_id,retired_at,previous_eligibility,reason) VALUES(?,?,?,?,?,?)', (source, rid, None, now, el, reason))
        done[source] = len(rows)
    if done:
        from mvp import catalog; catalog.invalidate_cache()
    return done


BLOCKS_PATH = Path(__file__).resolve().parents[1] / 'reports' / 'bloqueos.json'


def probe_blocked(agendas, day, fetcher=None, path=None):
    """{slugs que ya responden} de las agendas en pausa con «vigilar_bloqueo». Una sola petición por agenda y pasada."""
    from src.venue_feeds import fetch, robots_allows
    fetcher = fetcher or fetch; path = Path(path or BLOCKS_PATH)
    try: log = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError): log = {}
    ok = set()
    for a in agendas:
        if not (a.get('activa') and a.get('vigilar_bloqueo') and a.get('pausa_hasta') and day <= a['pausa_hasta'] and a.get('urls')): continue
        url = a['urls'][0]
        if fetcher is fetch and not robots_allows(url): status, note = 0, 'robots.txt no lo permite'
        else:
            try: status, _, body = fetcher(url, 30); note = 'comprobación de Cloudflare' if status in (403, 503) and 'challenge' in (body or '').lower() else ''
            except Exception as error: status, note = 0, str(error)[:120]
        prev = log.get(a['slug']) or {}
        log[a['slug']] = {'name': a['name'], 'checked': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), 'status': status, 'note': note,
                          'blocked_since': prev.get('blocked_since') if status != 200 and prev.get('blocked_since') else (None if status == 200 else day),
                          'pausa_hasta': a['pausa_hasta']}
        if status == 200: ok.add(a['slug'])
    try:
        path.parent.mkdir(parents=True, exist_ok=True); path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')
    except OSError: pass
    return ok


def run(conn, job=None, requester=None, fetcher=None, today=None):
    """Trabajo «agendas-ia»: lee las agendas activas (las demás solo con la muestra)."""
    from src import ai_assist
    key = ai_assist.load_key()
    if not key: return {'status': 'skipped', 'reason': 'Falta ANTHROPIC_API_KEY en .env'}
    # «hasta» (28-10-2026): un festival leído como agenda (In-Edit) deja de leerse cuando acaba; lo publicado se queda.
    # «pausa_hasta» (28-10-2026, Tradicionàrius fuera de servicio): no se lee ni avisa hasta esa fecha; después, sola.
    day = (today or dt.date.today()).isoformat()
    all_agendas = load_agendas()
    # «vigilar_bloqueo» (2-12-2026, Fundació Miró tras Cloudflare): una agenda en pausa por bloqueo se prueba una vez por pasada
    # (su primera página, con el lector de siempre); si ya responde, se lee aunque la pausa no haya acabado. El resultado queda
    # en reports/bloqueos.json para el parte diario.
    unblocked = probe_blocked(all_agendas, day, fetcher) if not (job or {}).get('only_held') else set()
    agendas = [a for a in all_agendas if a.get('activa') and not a.get('descartada') and not (a.get('hasta') and day > a['hasta'])
               and (not (a.get('pausa_hasta') and day <= a['pausa_hasta']) or a['slug'] in unblocked)]
    # «only_held» (2-11-2026): relectura a las pocas horas de las agendas cuya última lectura frenó una retirada, para
    # confirmarla o deshacerla sin esperar al día siguiente (trabajo agendas-ia-frenadas).
    if (job or {}).get('only_held'):
        agendas = [a for a in agendas if needs_reread(conn, 'venue_ia_' + a['slug']) or needs_retry(conn, 'venue_ia_' + a['slug'])]
    results = [sync_agenda(conn, a, key, today=today, fetcher=fetcher, requester=requester, timeout=(job or {}).get('timeout_seconds', 30)) for a in agendas]
    withdrawn = withdraw_retired_agendas(conn, day)
    if any(r.get('rows_mutated') for r in results):
        from mvp import catalog; catalog.invalidate_cache()
    # Una agenda caída no tumba el trabajo: «partial» si fallan algunas, «failed» solo si fallan todas (26-10-2026).
    ok = sum(r['status'] == 'completed' for r in results)
    status = 'completed' if ok == len(results) else 'partial' if ok else 'failed'
    usage = {}
    for r in results:
        for k, v in (r.get('usage') or {}).items():
            if isinstance(v, int): usage[k] = usage.get(k, 0) + v
    return {'status': status, 'agendas': results, 'usage': usage, **({'retiradas_por_config': withdrawn} if withdrawn else {})}

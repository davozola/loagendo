"""Read-only projections of the v1.2 normalized data, with explicit uncertainty."""
from __future__ import annotations
import datetime as dt
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit
from src.media import is_event_image

SOURCES = {'opendatabcn_agenda':'Ajuntament de Barcelona · Open Data (agenda cultural)','generalitat':'Generalitat de Catalunya','diba_bibliotecas':'Biblioteques — Diputació', 'diba_turismo':'Turisme — Diputació','guiabcn':'GuiaBCN','web_macba':'MACBA · agenda directa','web_cccb':'CCCB · agenda directa','web_teatre_lliure':'Teatre Lliure · agenda directa','web_auditori':"L'Auditori · agenda directa",'web_centres_civics':'Centres Cívics · agenda directa','web_graf':'GRAF · agenda de creació contemporània','web_conciertos_club':'Conciertos.Club · descubrimiento'}
VENUES_PATH = Path(__file__).resolve().parents[1] / 'config' / 'venues.json'
try:
    _VENUES={v['slug']:v for v in json.loads(VENUES_PATH.read_text(encoding='utf-8')).get('venues',[]) if v.get('slug')}
except (OSError,json.JSONDecodeError,ValueError): _VENUES={}
try:   # festivales conectados solos (src/festival_finder.py): para saber su nombre al darles categoría (3-11-2026)
    _AUTO_FESTIVALS={v['slug']:v for v in json.loads((VENUES_PATH.parents[1]/'data'/'festivales_auto.json').read_text(encoding='utf-8')).get('venues',[]) if v.get('slug')}
except (OSError,json.JSONDecodeError,ValueError): _AUTO_FESTIVALS={}
VENUE_CATEGORY={'music':'Música y vida nocturna','festival':'Música y vida nocturna','theatre':'Artes escénicas','cinema':'Cine y audiovisual','culture':'Arte y exposiciones'}
for _slug,_v in _VENUES.items(): SOURCES['venue_'+_slug]=_v.get('name',_slug)+' · agenda del recinto'
KINDS = {'single':'Acto puntual','program':'Programa / ciclo','exhibition':'Exposición','course':'Curso','service':'Servicio'}
FORMATS = {
    'one_shot':'Actos puntuales', 'workshop':'Talleres', 'course':'Cursos',
    'program':'Ciclos y programas', 'festival':'Festivales', 'exhibition':'Exposiciones', 'ongoing':'Actividades continuadas',
}
CATEGORIES = [
 'Música y vida nocturna','Artes escénicas','Cine y audiovisual','Arte y exposiciones',
 'Literatura y palabra','Ciencia y divulgación','Talleres y experiencias',
 'Cultura popular y fiestas','Ferias y mercados','Gastronomía','Deporte','Patrimonio y rutas','Comunidad y encuentros'
]
DISTRICTS = ['Ciutat Vella','Eixample','Gràcia','Horta-Guinardó','Les Corts','Nou Barris', 'Sant Andreu','Sant Martí','Sants-Montjuïc','Sarrià-Sant Gervasi']
STATUS = ('pending', 'needs_evidence', 'reviewed', 'excluded')
PUBLIC_CATEGORIES = ('Exposiciones','Familia','Cine','Teatro','Conciertos','Música','Barrio','Deporte','Talleres')
PUBLIC_CATEGORY_MAP = {
    'Arte y exposiciones':'Exposiciones',
    'Cine y audiovisual':'Cine', 'Artes escénicas':'Teatro',
    'Deporte':'Deporte', 'Música y vida nocturna':'Música',
    'Talleres y experiencias':'Talleres',
}
# "Familia" is an audience, not an activity type: a family concert is still a
# concert. The public filter therefore matches `family_audience`.
FAMILY_TOKENS = ('familiar','infantil','infantils','per a families','para familias','nens i nenes','hora del conte','en familia','per a infants','per a families','petita infancia','bebes','nadons','contacontes')


TAXONOMY_PATH = Path(__file__).resolve().parents[1] / 'config' / 'guiabcn_taxonomy.json'


def clean(s):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', str(s or '').lower()) if not unicodedata.combining(c)).split())


ENDING_FAMILIES=(('er','ers','era','eres','ero','eros'),('or','ors','ora','ores'),('al','als','ales'),('io','ion','ions','iones'),('','a','as','e','es','o','os','s'))
ENDINGS=sorted({x for f in ENDING_FAMILIES for x in f if x},key=len,reverse=True)
_STEM_RE={}


def word_stem(w):
    """Raíz para buscar (24-10-2026): se quita la terminación si quedan 4 letras o más y se
    devuelve con las terminaciones de su misma familia. «castellers» → («castell», -er/-ers/-era…).
    Igual que wordStem en public.js."""
    for x in ENDINGS:
        if w.endswith(x) and len(w)-len(x)>=4:
            fam=next(f for f in ENDING_FAMILIES if x in f)
            # La familia nominal acepta también la de oficio: «castells» encuentra «castellera».
            return w[:-len(x)],(fam+ENDING_FAMILIES[0] if fam is ENDING_FAMILIES[4] else fam)
    return w,('','s','es')


def query_matches(text, query):
    """Cada palabra de la búsqueda (ya limpia) debe estar en el texto: tal cual (también
    dentro de otra palabra, como antes) o como palabra entera formada por su raíz y una
    terminación habitual. «castellers» encuentra «castellera», no «Castellví»."""
    for word in query.split():
        if word in text: continue
        if word not in _STEM_RE:
            st,fam=word_stem(word); st=re.sub(r'[^a-z0-9]','',st)
            _STEM_RE[word]=re.compile(r'(?:^|[^a-z0-9])'+st+'(?:'+'|'.join(fam)+r')(?![a-z0-9])') if len(st)>=4 else None
        if not (_STEM_RE[word] and _STEM_RE[word].search(text)): return False
    return True


def parse_date(v):
    try:return dt.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):return None


def today():
    return dt.date.today()


def load_taxonomy(path=TAXONOMY_PATH):
    """GuiaBCN activity-type codes → Loagendo category (see config file provenance)."""
    try: return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError): return {'activity_type_prefix':'0061901','priority':[],'codes':{}}


TAXONOMY = load_taxonomy()


def guiabcn_codes(raw):
    """Activity-type suffixes (e.g. '019') declared by GuiaBCN for a listing row."""
    item=(raw or {}).get('api_item') or {}
    prop=item.get('code_prop') or {}
    codes=prop.get('item') if isinstance(prop,dict) else prop
    if isinstance(codes,str): codes=[codes]
    prefix=TAXONOMY.get('activity_type_prefix','0061901')
    out=[]
    for code in codes or []:
        code=str(code)
        if code.startswith(prefix) and len(code)==len(prefix)+3 and code[len(prefix):] not in out:
            out.append(code[len(prefix):])
    return out


def guiabcn_taxonomy(raw):
    """Return (category or None, family_audience, exclude_reason or None) from source codes only."""
    codes=guiabcn_codes(raw); table=TAXONOMY.get('codes',{})
    category=next((table[c]['category'] for c in TAXONOMY.get('priority',[]) if c in codes and table.get(c,{}).get('category')),None)
    family=any(table.get(c,{}).get('audience')=='family' for c in codes)
    exclude=next((table[c]['exclude_reason'] for c in codes if table.get(c,{}).get('exclude_reason')),None)
    return category,family,exclude


def guiabcn_exclusion(raw, start='', end=''):
    """Reason to keep a GuiaBCN row out of the public agenda, or None.

    The search feed also lists metropolitan municipalities and year-long
    calendar notices (public holidays, clock changes). Nothing is deleted:
    the row stays archived with ``eligibility='exclude'`` and an explicit flag.
    """
    item=(raw or {}).get('api_item') or {}
    city=clean(item.get('city') or '')
    if city and not city.startswith('barcelona'): return 'OUTSIDE_BARCELONA_MUNICIPALITY'
    codes=guiabcn_codes(raw); table=TAXONOMY.get('codes',{})
    reasons=[table[c]['exclude_reason'] for c in codes if table.get(c,{}).get('exclude_reason')]
    span=(parse_date(end)-parse_date(start)).days if parse_date(start) and parse_date(end) else 0
    if reasons and len(reasons)==len(codes) and span>=180: return reasons[0]
    return None


ACTIVITY_LANGUAGES={'catala':'ca','castella':'es','angles':'en','frances':'fr','italia':'it','altres':'other'}


def activity_languages(raw,source):
    """Idioma en que se hace la actividad, cuando la fuente lo declara (Open Data BCN: languages_data).
    «Indiferent» no dice nada y se ignora. Devuelve códigos: ca, es, en, fr, it, other."""
    if source!='opendatabcn_agenda': return []
    out=[]
    for item in (raw or {}).get('languages_data') or []:
        code=ACTIVITY_LANGUAGES.get(clean(str((item or {}).get('language') or '')).replace(' ',''))
        if code and code not in out: out.append(code)
    return out


def opendata_normalized(raw):
    """Fields the Open Data BCN connector derived from its source record."""
    return (raw or {}).get('loagendo') or {}


CCCB_DISCIPLINE={'audiovisuales':'Cine y audiovisual','debates':'Ciencia y divulgación','visitas':'Patrimonio y rutas','escena':'Artes escénicas',
                 'exposicion':'Arte y exposiciones','musica':'Música y vida nocturna','cursos y talleres':'Talleres y experiencias','educacion':'Talleres y experiencias',
                 'literatura':'Literatura y palabra'}


# Tipo de acto que declara GRAF (graf.cat) → categoría interna.
GRAF_CATEGORY=((('exposici','inauguraci','finissage','performance','open studio','estudi obert','instal'),'Arte y exposiciones'),
               (('arts en viu',),'Artes escénicas'),
               (('screening','projecci','cinema','video'),'Cine y audiovisual'),
               (('xerrada','seminari','conferenci','presentaci','conversa','taula rodona','debat','jornad','simposi','lectura','visita'),'Literatura y palabra'),
               (('taller','curs','workshop','formaci','laboratori'),'Talleres y experiencias'),
               (('concert','sessio d\'escolta','escolta'),'Música y vida nocturna'))


def category_of(raw, source, kind):
    if kind == 'exhibition':return 'Arte y exposiciones'
    if source=='web_conciertos_club':return 'Música y vida nocturna'
    # Agendas propias de una sala: lo que programa L'Auditori es música; el Lliure, escena.
    if source=='web_auditori':return 'Música y vida nocturna'
    if source=='web_teatre_lliure':return 'Artes escénicas'
    if source=='web_graf':
        cat=clean(((raw or {}).get('item') or {}).get('graf_category') or '')
        for words,value in GRAF_CATEGORY:
            if any(cat.startswith(w) for w in words): return value
    if source=='web_cccb':
        discipline=clean(((raw or {}).get('item') or {}).get('discipline') or '')
        if discipline in CCCB_DISCIPLINE: return CCCB_DISCIPLINE[discipline]
    if source=='opendatabcn_agenda':
        declared=opendata_normalized(raw).get('category')
        if declared: return declared
    own_culture=False
    if source.startswith('venue_ia_'):
        # Museos y centros culturales leídos con IA (24-10-2026): el tipo de sala ya no hace que todo sea
        # exposición; solo lo que viene de su página de exposiciones (src.ai_agenda.venue_category).
        from src.ai_agenda import agenda_for_source,venue_category
        cat=venue_category(agenda_for_source(source),str((raw or {}).get('source_page') or ''),str(((raw or {}).get('item') or {}).get('url') or ''))
        if cat: return cat
        own_culture=cat==''
        if own_culture:
            from src.venue_feeds import TYPE_CATEGORY
            schema=next((TYPE_CATEGORY[t] for t in ((raw or {}).get('loagendo') or {}).get('schema_types') or [] if t in TYPE_CATEGORY and t!='Event'),None)
            if schema: return schema
    if source.startswith('venue_') and not own_culture:
        venue=_VENUES.get(source[6:]) or _AUTO_FESTIVALS.get(source[6:]) or {}
        declared=(raw.get('loagendo') or {}).get('category') or VENUE_CATEGORY.get(venue.get('type',''))
        if venue.get('type')=='festival' and 'category' not in venue:
            from src.venue_feeds import festival_category
            declared=festival_category(venue,((raw or {}).get('loagendo') or {}).get('schema_types') or [])
        if declared and kind!='exhibition': return declared
    if source=='guiabcn':
        declared,_,_=guiabcn_taxonomy(raw)
        if declared: return declared
    def string_of(x):
        if isinstance(x,dict):return ' '.join(str(y) for y in x.values() if isinstance(y,(str,int)))
        if isinstance(x,list):return ' '.join(map(str,x))
        return str(x or '')
    if source=='generalitat':
        b=(raw.get('localizaciones') or [{}])[0]
        txt=' '.join(map(string_of,(b.get('tags_categor_es'),b.get('tags_mbits'),b.get('denominaci'))))
    elif source=='guiabcn':
        txt=' '.join(map(string_of,(raw.get('type'),raw.get('title') or (raw.get('api_item') or {}).get('name'))))
    elif source=='opendatabcn_agenda':
        txt=' '.join(map(string_of,(raw.get('name'),[c.get('name') for c in raw.get('classifications_data') or []])))
    else:
        txt=' '.join(map(string_of,(raw.get('tipus'),raw.get('tags'),raw.get('titol'))))
    s=clean(txt)
    # Deliberately one conservative category. Source tags are not Loagendo taxonomy.
    rules=[
        ('Cine y audiovisual',('cinema','cinemat','pelicula','audiovisual','projeccio')),
        ('Ferias y mercados',('fira','fires','mercat','feria')),
        ('Deporte',('esport','esports','deporte','esportiu')),
        ('Gastronomía',('gastronomi','cuina','gastronomia','tast de')),
        ('Música y vida nocturna',('musica','concert','jazz','flamenc','dj ','discoteca')),
        ('Artes escénicas',('teatre','espectacle','dansa','circ','titelles','comedia','monoleg')),
        ('Literatura y palabra',('literatura','lectura','llibres','hora del conte','contes','escript')),
        ('Ciencia y divulgación',('ciencia','divulgac','conferencia','xerrada','astronomi')),
        ('Patrimonio y rutas',('visites','patrimoni','ruta','itinerari','arquitectura')),
        ('Cultura popular y fiestas',('festes','tradicional','nadal','castanyada','festa major')),
        ('Talleres y experiencias',('taller','workshop','biblio lab','bibliolab')),
        ('Comunidad y encuentros',('comunitat','trobada','associaci','club de lectura','participacio')),
        ('Arte y exposiciones',('arts visual','art','exposicio','exposicion','galeria')),
    ]
    for category, matches in rules:
        if any(t in s for t in matches):return category
    return 'Comunidad y encuentros'


def district_of(raw, source):
    if source=='opendatabcn_agenda':
        d=opendata_normalized(raw).get('district','')
        return d if d in DISTRICTS else None
    if source=='guiabcn':
        d=raw.get('district','')
        return d if d in DISTRICTS else None
    if (raw.get('item') or {}).get('x_district') in DISTRICTS: return raw['item']['x_district']
    if source.startswith('diba_'):
        location=(raw.get('grup_adreca') or {}).get('municipi_nom','')
        if location.startswith('Barcelona - '):
            d=location.split('Barcelona - ',1)[1].strip()
            return d if d in DISTRICTS else None
    return None


def source_description(raw,source):
    if source=='generalitat':
        loc=(raw.get('localizaciones') or [{}])[0]
        # The HTML version keeps the paragraphs the plain field flattens.
        from src.opendata_bcn import plain
        value=(plain(loc.get('descripcio_html')) if loc.get('descripcio_html') else '') or loc.get('descripcio') or ''
    # GuiaBCN's listing observation is itinerary metadata (often a compact
    # "Quan / On" string), not the event prose.  Prefer the archived official
    # detail-page description, which is both legible and auditable.
    elif source=='guiabcn':return ''
    elif source=='opendatabcn_agenda':
        from src.opendata_bcn import plain
        return plain(raw.get('body'))
    elif source.startswith('venue_'):
        text=str((raw.get('loagendo') or {}).get('description') or '')
        # Markdown de las ticketeras (DICE): «**negrita**», «\\+» → texto llano, mismas palabras.
        text=re.sub(r'\*\*(.+?)\*\*|__(.+?)__',lambda m:m.group(1) or m.group(2),text)
        return re.sub(r'\\([+*_#\-\[\]()!.])',r'\1',text)
    else:value=raw.get('descripcio') or ''
    # GuiaBCN sometimes exposes a link-object here. It is source metadata, not
    # editorial prose, and rendering its Python/JSON representation is useless.
    return value.strip() if isinstance(value,str) else ''


def _opendata_schedule(raw, start=None, end=None):
    from src.opendata_bcn import schedule_for
    return schedule_for(raw or {}, start, end)


def lineup_of(raw):
    """Cartel declarado por la fuente: artistas (schema.org performer de salas y
    ticketeras, cartel completo de DICE, attractions de Ticketmaster, lineup de
    Xceed) y, si la fuente lo publica, la hora de cada uno. Nunca se deduce del título."""
    meta=(raw or {}).get('loagendo') or {}
    names=list(meta.get('performers') or [])
    names+=list((meta.get('xceed') or {}).get('lineup') or [])
    names+=[a.get('name','') for a in (meta.get('ticketmaster') or {}).get('attractions') or [] if isinstance(a,dict)]
    times=[t for t in (meta.get('dice') or {}).get('lineup_times') or [] if isinstance(t,dict) and t.get('name') and t.get('time')]
    seen=set(); out=[]
    for name in names+[t['name'] for t in times]:
        name=' '.join(str(name or '').split())
        if name and clean(name) not in seen: seen.add(clean(name)); out.append(name)
    return out[:80], times[:80]


def source_time(raw,source):
    if source=='generalitat':return str((raw.get('localizaciones') or [{}])[0].get('horari') or '')
    if source=='guiabcn':return ''
    if source=='opendatabcn_agenda':
        # Se rehace desde la tabla archivada (filas emparejadas); el campo
        # guardado en la sincronización puede ser del formato anterior.
        if (raw or {}).get('timetable'): return _opendata_schedule(raw)['schedule_text']
        return str(opendata_normalized(raw).get('schedule_hours') or '')
    if source=='web_macba' and not (raw.get('normalized') or {}).get('time_text'):
        # El enlace «añadir al calendario» del MACBA lleva la hora: 20261027T180000/20261027T190000.
        dates=(((raw.get('item') or {}).get('calendar') or {}).get('dates') or [''])[0]
        m=re.fullmatch(r'(\d{8})T(\d{2})(\d{2})\d{2}/(\d{8})T(\d{2})(\d{2})\d{2}',str(dates))
        if m and m.group(1)==m.group(4) and m.group(2,3)!=('00','00'): return f'{m.group(2)}:{m.group(3)}–{m.group(5)}:{m.group(6)}'
    if source=='web_graf':
        # GRAF publica también la hora de fin (DTEND del iCal): en actos de un día, «18:00–21:00» (22-10-2026).
        norm=raw.get('normalized') or {}; at=str(norm.get('time_text') or ''); until=str((raw.get('item') or {}).get('time_end') or '')
        if norm.get('start') and norm.get('start')==norm.get('end') and re.fullmatch(r'\d{2}:\d{2}',at) and re.fullmatch(r'\d{2}:\d{2}',until) and until!=at:
            return f'{at}–{until}'
        return at
    if source.startswith(('web_','venue_')):return str((raw.get('normalized') or {}).get('time_text') or '')
    return str(raw.get('observacions_horari') or '')


def own_text_hours(text, start, end):
    """{fecha: horas} que dice el texto de horario de la ficha («Dissabte 7: 11 h · Diumenge 8: 11 h», «Dimecres…: a les
    20.00 h»), con los lectores de GuiaBCN. Para contrastar horas prestadas; no crea sesiones."""
    from src.guia_schedule import weekly_rows,schedule_by_day,lines_schedule
    text=str(text or '')
    if not text.strip(): return {}
    text=re.sub(r'(?i)\bdiumnege\b','Diumenge',text)  # errata frecuente de la fuente
    text=re.sub(r'(?i)\s*\b(?:durada|duraci[oó]n?|duration)\s+(?:aproximada\s*|aprox\.?\s*)?:?\s*\d+\s*(?:minuts|minutos|min\.?|minutes|h)\b\.?','',text).strip()
    out=lines_schedule(text,start,end) if '\n' in text else {}
    if not out:
        rows=weekly_rows(text); out=schedule_by_day(rows,start,end) if rows else {}
    if not out:
        # Sin días: las mismas horas cada día de función («a les 16.30 h i a les 19.00 h»). Solo pases, no rangos.
        from src.guia_schedule import parse_hours
        h=parse_hours(text)
        if h and h['sessions'] and not h['ranges']: out={'*':' · '.join(h['sessions'])}
    return out


def single_session(text):
    """«A las 19.30 h», «a les 20.00 h» → '19:30': el único pase de un texto de horario que no dice nada más.
    parse_hours ya rechaza lo que no es hora («portes», «aprox.», duración); aquí, además, nada de rangos
    (horario de apertura) ni de varios pases (sin saber qué día va cada uno)."""
    from src.guia_schedule import parse_hours
    if not text or '\n' in str(text): return ''
    h=parse_hours(text)
    return h['sessions'][0] if h and not h['ranges'] and len(h['sessions'])==1 else ''


def hours_range(text):
    """'de 10.00 h a 20.00 h', 'd'11 a 19.30 h', 'De 8.30 h a 22.30 h' → '10:00–20:00'.

    Opening hours of an exhibition or venue, as printed by the source. Only
    the first range is returned; the full text stays in the detail view.
    """
    match=re.search(r"(?:\bde\s+|\bd'|\bd’)(\d{1,2})(?:[.:](\d{2}))?\s*(?:h\s*)?a\s+(?:les\s+|las\s+)?(\d{1,2})(?:[.:](\d{2}))?\s*h\b",str(text or ''),re.I)
    if not match: return None
    h1,m1,h2,m2=int(match.group(1)),int(match.group(2) or 0),int(match.group(3)),int(match.group(4) or 0)
    if max(h1,h2)>23 or max(m1,m2)>59: return None
    return f'{h1:02d}:{m1:02d}–{h2:02d}:{m2:02d}'


def first_clock_time(text):
    """First explicit clock time printed by the source ('a les 19.30 h', '20 h', '18:30').

    Used only as a display fallback for one-day acts whose session was not
    materialised as a candidate; the text itself stays visible in the detail.
    """
    for match in re.finditer(r'\b(\d{1,2})(?:[.:](\d{2}))?\s*h(?:ores)?\b|\b([01]?\d|2[0-3]):([0-5]\d)\b',str(text or ''),re.I):
        hour=int(match.group(1) or match.group(3)); minute=int(match.group(2) or match.group(4) or 0)
        if hour<=23 and minute<=59: return f'{hour:02d}:{minute:02d}'
    return None


def source_price(raw,source):
    if source=='generalitat':
        a=(raw.get('localizaciones') or [{}])[0]
        return str(a.get('entrades') or ''),str(a.get('gratuita') or '')
    if source=='guiabcn':return '',''
    if source=='opendatabcn_agenda':
        meta=opendata_normalized(raw)
        return str(meta.get('price_text') or ''),('Entrada lliure' if meta.get('is_free') else '')
    if source.startswith(('web_','venue_')):
        price=re.sub(r'\s*\bEUR\b',' €',str((raw.get('normalized') or {}).get('price_text') or '')).strip()
        return price,('Gratis' if price=='Gratis' else '')
    return str(raw.get('preu') or ''),''


def source_notices(raw, source):
    """Avisos públicos de la fuente, tal cual (24-10-2026): «Entrades exhaurides», «Entrades exhaurides pel
    concert del 24 d'octubre», cambios de fecha. Solo los de tipo «public» de Open Data BCN y el aviso de
    GuiaBCN; los internos («revisar», «preus?») nunca."""
    out=[]
    if source=='opendatabcn_agenda':
        from src.opendata_bcn import plain
        out=[plain(w.get('text')) for w in (raw or {}).get('warnings') or [] if isinstance(w,dict) and w.get('type')=='public']
    elif source=='guiabcn':
        out=[str(((raw or {}).get('api_item') or {}).get('warning') or '')]
    return ['Aviso del Ajuntament: '+' '.join(x.split()) for x in out if x and x.strip()]


def family_audience(raw, source, title):
    """True only when the source declares a family/children audience or the title says so."""
    if source=='guiabcn' and guiabcn_taxonomy(raw)[1]: return True
    if (raw.get('loagendo') or {}).get('family_audience') is True: return True   # la sala lo lista en su sección de familia (15-11-2026, CaixaForum)
    if source=='opendatabcn_agenda' and opendata_normalized(raw).get('family_audience'): return True
    text=clean(title)
    if source.startswith('diba_'): text+=' '+clean(' '.join(map(str,raw.get('tipus') or [])))
    return any(token in text for token in FAMILY_TOKENS)


SUBTYPES_PATH = Path(__file__).resolve().parents[1] / 'config' / 'subtypes.json'


def _norm_path(value):
    return ' >> '.join(' '.join(part.split()) for part in str(value or '').split('>>') if part.strip())


def load_subtypes(path=SUBTYPES_PATH):
    """Second-level public classification (config/subtypes.json): per group,
    the ordered subtypes and the official Open Data BCN paths that map to
    them. Returns {public_category: {'group','labels','rules','unclassified'}}."""
    try: data=json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError,json.JSONDecodeError): return {}
    unclassified=data.get('unclassified_label','Sin clasificar'); out={}
    for group,spec in (data.get('groups') or {}).items():
        rules=[(st['label'],[_norm_path(m) for m in st.get('match',[])]) for st in spec.get('subtypes',[])]
        labels=[label for label,_ in rules]+[unclassified]
        for public in spec.get('applies_to',[]): out[public]={'group':group,'labels':labels,'rules':rules,'unclassified':unclassified}
    return out


SUBTYPES=load_subtypes()


def subtype_groups():
    """What the front end renders: {public_category: [labels...]} (unclassified last)."""
    return {public:spec['labels'] for public,spec in SUBTYPES.items()}


_BOILER={'stamp':None,'set':set()}
BOILER_POLICY=re.compile(r'^\s*(?:aplica una cuota|edades\b|los menores de|movilidad reducida|el acceso al recinto|no se permite)',re.I)
def boilerplate(conn):
    """Textos que no describen el evento: la presentación de la sala repetida en decenas de
    conciertos distintos («VOL és una sala de concerts…») o las condiciones de la ticketera
    («Aplica una cuota de servicio…»). Se dejan de mostrar como descripción; no se borran."""
    try:
        stamp=conn.execute('SELECT COUNT(*),MAX(rowid) FROM listing_projections').fetchone()
        if stamp!=_BOILER['stamp']:
            rows=conn.execute("""SELECT p.source, json_extract(p.projection_json,'$.summary') s FROM listing_projections p
                                 JOIN source_records r ON r.source=p.source AND r.id=p.id
                                 GROUP BY p.source,s HAVING COUNT(DISTINCT lower(r.title))>=12 AND length(s)>20""").fetchall()
            _BOILER.update(stamp=stamp,set={(r[0],r[1]) for r in rows})
    except sqlite3.DatabaseError: pass
    return _BOILER['set']


def is_boilerplate(conn,source,text):
    text=str(text or '').strip()
    return bool(text) and (BOILER_POLICY.match(text) is not None or (source,text) in boilerplate(conn))


_ASIA={}
def asia_code_paths():
    if not _ASIA:
        try: _ASIA.update(json.loads((Path(__file__).resolve().parents[1]/'data'/'asia_code_paths.json').read_text(encoding='utf-8')))
        except (OSError,ValueError): _ASIA['_']=''
    return _ASIA


def classification_paths(raw, source):
    """Official classification paths carried by the archived record (only the
    municipal Open Data feed publishes them); normalised, deduplicated."""
    if source=='guiabcn' and isinstance(raw,dict):
        # GuiaBCN da los códigos oficiales (code_prop) sin la ruta; la ruta sale de Open Data.
        codes=(((raw.get('api_item') or {}).get('code_prop') or {}).get('item')) or []
        codes=[codes] if isinstance(codes,str) else codes
        table=asia_code_paths()
        return list(dict.fromkeys(_norm_path(table[c]) for c in codes if c in table))
    if source!='opendatabcn_agenda' or not isinstance(raw,dict): return []
    paths=[]
    for item in list(raw.get('classifications_data') or [])+list(raw.get('secondary_filters_data') or []):
        path=_norm_path(item.get('full_path') or item.get('name')) if isinstance(item,dict) else ''
        if path and path not in paths: paths.append(path)
    return paths


def subtype_of(public, paths):
    """The first subtype (in config order) with a matching path; the
    unclassified label when the category has subtypes but no path matches;
    None when the category has no second level."""
    spec=SUBTYPES.get(public)
    if not spec: return None
    for label,patterns in spec['rules']:
        for path in paths:
            if any(path==pattern or path.startswith(pattern+' >> ') for pattern in patterns): return label
    return spec['unclassified']


def public_category(category, source='', title=''):
    # Concert listings deserve a direct route: otherwise an artist name such
    # as "Strawberry Guy" becomes a generic neighbourhood activity merely
    # because the title does not literally contain "concierto".
    title_text=clean(title)
    if source.startswith('venue_') and category=='Música y vida nocturna': return 'Conciertos'
    if source == 'web_conciertos_club' or (
        any(token in title_text for token in ('concert','concierto','recital','jam session'))
        and not any(token in title_text for token in ('taller','exposicio','exposicion','sessio informativa'))
    ):
        return 'Conciertos'
    if category=='Música y vida nocturna':
        return music_route(title_text)
    return PUBLIC_CATEGORY_MAP.get(category,'Barrio')


# «Música y vida nocturna» de las fuentes municipales mezcla de todo (18-10-2026:
# musicales, castanyades, talleres, contacontes…). Cada ficha va donde dice su
# título; lo que no encaja queda en Conciertos, con su subtipo musical.
MUSIC_ROUTES=(
    ('Talleres', re.compile(r'\b(?:taller|tallers|curs|cursos|curso|apren|aprende|classe|clase|masterclass|workshop)\b')),
    ('Teatro', re.compile(r'^(?:espectacle|espectaculo|musical|opera|sarsuela|zarzuela)\b|\bel musical\b|\bcabaret\b|\bteatre musical\b|\bteatro musical\b')),
    ('Barrio', re.compile(r'\b(?:castanyada|calaveritas|ball|balls|ballada|sarau|festa|fiesta|revetlla|cercavila|sardanes|sardana|aplec|contacontes|cuentacuentos|tarda ludica|mostra solidaria)\b')),)


def music_route(title_text):
    for public, pattern in MUSIC_ROUTES:
        if pattern.search(title_text): return public
    return 'Conciertos'


# Actividad que la fuente archiva en «exposicions» (Open Data BCN, Generalitat): el título la nombra
# como taller, visita, festival… («Taller 'Grup Costura'», «Visita dinamitzada…», «Festival FotoFest»).
ACTIVITY_TITLE=re.compile(r"^(?:taller|tallers|tastet|curs|curset|curso|visita|visites|visitamos|visitem|visitas|activitat|actividad|festival|festa|fiesta|fira|feria|setmana|semana|cloenda|"
                          r"presentacio|presentacion|contes?|cuentos?|xerrada|conferencia|halloween|dates de festa|jornada|jornades|"
                          r"inauguracio|inauguracion|inaugurem|inauguramos|simposi|simposio|concert|concierto|projeccio|proyeccion)\b")   # 28-10-2026: la inauguración de una exposición (MACBA, Aurèlia Muñoz) es un acto, no la exposición


def _activity_kind(title, start, end):
    text=re.sub(r"^[^a-z0-9]+","",clean(title))
    if not ACTIVITY_TITLE.match(text): return None
    span=(parse_date(end)-parse_date(start)).days if parse_date(start) and parse_date(end) else 0
    if re.match(r"(?:curs|curset|curso)\b",text): return 'course'
    if re.match(r"(?:festival|festa|fiesta|fira|feria|setmana|semana|jornades|dates de festa)\b",text) or span>2: return 'program'
    return 'single'


# Exposiciones que las agendas de sala publican como «programa» (27-10-2026, auditoría conjunta 2.1): la página del
# acto está en la sección de exposiciones de la propia sala (MHC «/exposicions/», Fundació Miró, Santa Mònica, CCCB
# «/exposiciones/»: un tramo de la ruta que es exactamente ese) o el título dice que lo es («Group Exhibition»).
EXHIBIT_PATH=re.compile(r'(?:^|/)(?:exposicions?|exposiciones|exposicio|exposicion|exhibitions?|exposicions_en_curs)(?:/|$)',re.I)
GALLERY_AGENDAS={'venue_poblenou_urban_district'}
EXHIBIT_TITLE=re.compile(r'\b(?:exposici[oó]n?s?|exposicions?|exhibitions?|mostra d.art)\b',re.I)


MULTI_SITE=re.compile(r"^(?:activitats a |actividades en )?(?:diferents|diversos|diverses|varis|varies|varios|varias|diferentes)\b|^barcelona$|^tota la ciutat\b|^arreu\b|^la ciutat$")
OFFICIAL_URL=re.compile(r'https?://[^\s"\'<>\\]+')


def _exhibit_evidence(source, raw, title, start, end):
    span=(parse_date(end)-parse_date(start)).days if parse_date(start) and parse_date(end) else 0
    if span<7 or _activity_kind(title,start,end): return False
    if re.match(r"\W*(?:visit|taller|curs|curso|conferenc|xerrad|charla|presentaci|inauguraci|concert|projecci|proyecci)",clean(title)): return False
    from urllib.parse import urlsplit
    if not str(source).startswith(('venue_','web_')):
        # Agendas generalistas (GuiaBCN, Generalitat, Diputació), 27-10-2026: solo si el enlace oficial del acto o uno de
        # su descripción está en la sección de exposiciones de la sala («dissenyhub.barcelona/ca/exposicio/mater…»,
        # «espai-imagina.com/exposicions/codi-gaudi…»). Ni «instal·lació» ni «mostra» bastan solas. Medido: 5 fichas.
        text=json.dumps(raw,ensure_ascii=False) if isinstance(raw,dict) else str(raw or '')
        return any(EXHIBIT_PATH.search(urlsplit(u).path) for u in OFFICIAL_URL.findall(text))
    url=str((raw.get('normalized') or {}).get('url') or (raw.get('item') or {}).get('url') or '') if isinstance(raw,dict) else ''
    if EXHIBIT_PATH.search(urlsplit(url).path): return True
    if EXHIBIT_TITLE.search(title or ''): return True
    # Agenda de barrio de galerías (Poblenou Urban District): «Galería: Artista – Título» («Piramidón: Teresa Camacho
    # – Punt i Coma», «La Plataforma: Matti Schulz – Unfunny Paintings»).
    if source in GALLERY_AGENDAS and re.match(r'^[^:]{2,40}:\s*\S.{1,60}?\s[–—-]\s\S',str(title or '')): return True
    from src.venue_prestige import art_space
    return ':' in str(title or '') and art_space([str(title).split(':',1)[0]])


def _record_kind(conn, key, prefetch=None):
    """Tipo guardado de una ficha (fuente:id), con caché en la precarga."""
    cache=getattr(prefetch,'_kinds',None) if prefetch is not None else None
    if cache is None:
        if prefetch is not None:
            cache={f'{s}:{i}':k for s,i,k in conn.execute("SELECT source,id,kind FROM source_records WHERE kind='exhibition'")}
            prefetch._kinds=cache
        else:
            s_,_,i_=key.partition(':'); row=conn.execute('SELECT kind FROM source_records WHERE source=? AND id=?',(s_,i_)).fetchone()
            return row[0] if row else None
    return cache.get(key)


def effective_kind(source, raw, stored_kind, title, start, end):
    """Repair legacy GuiaBCN rows whose feed type was the generic 'Agenda', and activities that a
    source files as exhibitions (20-10-2026)."""
    if stored_kind=='exhibition':
        return _activity_kind(title,start,end) or stored_kind
    if stored_kind in ('program','single') and _exhibit_evidence(source,raw,title,start,end): return 'exhibition'
    # CCCB: lo que su web archiva en «Cursos y talleres» (Institut d'Humanitats: «La Divina comedia», «Leviatán») es un
    # curso de inscripción, no una charla suelta de cada sesión (27-10-2026, auditoría conjunta 2.4).
    if source=='web_cccb' and stored_kind=='single' and re.search(r'cursos|cursos y talleres|cursos i tallers',str(((raw or {}).get('item') or {}).get('discipline') or ''),re.I): return 'course'
    if source!='guiabcn' or stored_kind!='Agenda': return stored_kind
    span=(parse_date(end)-parse_date(start)).days if parse_date(start) and parse_date(end) else 0
    text=clean(title)
    if 'exposic' in text:return 'exhibition'
    if re.search(r'\b(?:curs|cursos?|curset)\b',text):return 'course'
    if 'cicle' in text or 'festival' in text or span>2:return 'program'
    return 'single'


def has_sessions(occurrences, hours_by_day):
    """Sesiones confirmadas: un pase fechado con hora, o días con horas que no son un horario de apertura (≥ 4 h)."""
    if any(o.get('time') for o in occurrences or []): return True
    for value in (hours_by_day or {}).values():
        for part in str(value or '').split(' · '):
            m=re.fullmatch(r'(\d{2}):(\d{2})(?:–(\d{2}):(\d{2}))?',part.strip())
            if m and (not m.group(3) or (int(m.group(3))*60+int(m.group(4)))-(int(m.group(1))*60+int(m.group(2)))<240): return True
    return False


def format_of(kind, title, start, end):
    text=clean(title)
    if kind=='exhibition':return 'exhibition'
    # Palabras enteras (27-10-2026): «Concurshow» no es un curso ni «Destallerat» un taller.
    if re.search(r'\b(?:taller|tallers|talleres|workshops?)\b',text):return 'workshop'
    if kind=='course' or re.search(r'\b(?:curs|cursos?|curset|cursets)\b',text):return 'course'
    # A source interval does not necessarily mean a programme: theatres and
    # concert venues commonly publish one production or act with its whole
    # run. Keep those visible under the public "Actos y funciones" filter.
    # Actual cycles, festivals and season-wide programmes remain programmes.
    # A festival is its own thing, not a season cycle: a named multi-day
    # event (up to ten days) with "festival", "biennal" or "mostra" in the title.
    if is_festival({'title':title,'start':start,'end':end}):return 'festival'
    if any(token in text for token in ('cicle','ciclo','festival','temporada','programa')):return 'program'
    if any(token in text for token in (
        'concert','recital','espectacle','espectaculo','teatre','teatro',
        'musical','monoleg','monolog','dansa','danza','projeccio','proyeccion',
        'xerrada','conferencia','conferència','presentacio','presentació',
        'visita guiada','sessio','sessió','jam session',
    )):return 'one_shot'
    if kind=='program':return 'program'
    if start==end:return 'one_shot'
    return 'ongoing'


SHORT_SPAN_DAYS=4
FESTIVAL_WORDS=('festival','fest ','biennal','bienal','mostra ','muestra ')


def is_short_span(event):
    """A dated multi-day act (two to four days): a festival, a weekend cycle."""
    start,end=parse_date(event.get('start')),parse_date(event.get('end'))
    return bool(start and end and 0<(end-start).days<SHORT_SPAN_DAYS)


def is_festival(event):
    start,end=parse_date(event.get('start')),parse_date(event.get('end'))
    return bool(start and end and (end-start).days<=10) and any(word in clean(event.get('title',''))+' ' for word in FESTIVAL_WORDS)


def featured_score(event, day):
    """Explainable ranking for the public weekly selection."""
    score=0; reasons=[]
    if event['format']=='one_shot': score+=30; reasons.append('acto puntual')
    elif event['format']=='festival' or is_festival(event): score+=34; reasons.append('festival')  # a city festival is a headline, above a routine one-off
    elif event['format'] in ('exhibition','ongoing'): score-=14
    elif event['format']=='program': score-=10
    # Semana: cuenta un poco la cercanía (hoy +16, mañana +13…), pero manda la calidad.
    when=parse_date(event.get('featured_date') or event['start']); base=parse_date(day)
    if when and base and when>=base:
        ahead=(when-base).days; score+=max(0,8-ahead); reasons.append('hoy' if ahead==0 else f'en {ahead} días')
    if event.get('time'): score+=14; reasons.append('horario publicado')
    if event.get('has_candidate') or (is_festival(event) and event.get('time')): score+=8; reasons.append('sesión fechada')
    if any(not m.get('fallback') for m in event.get('media') or []): score+=8; reasons.append('imagen de la fuente')
    if event.get('has_description'): score+=6; reasons.append('descripción disponible')
    if event.get('venue_names'): score+=4; reasons.append('lugar identificado')
    if event.get('coordinates'): score+=2
    # Editorial weight of the venue (config/venue_prestige.json): a headline
    # hall lifts an otherwise equal record above a routine one.
    from src.venue_prestige import prestige
    points,label=prestige(event.get('venue_names'))
    if points: score+=points; reasons.append(f'{label.lower()} (+{points})')
    confirmations=int(event.get('confirmations') or 0)
    if confirmations>1: score+=min(10,5*(confirmations-1)); reasons.append(f'coincide en {confirmations} fuentes')
    return score,reasons


FEATURED_DAYS=7  # la selección cubre una semana desde el día que se mira


def set_featured_date(event, start, end):
    """Día de la semana en que se recomienda ir: la primera sesión fechada o
    el primer día con horario oficial dentro de la semana; si no hay ninguno,
    el primer día del evento dentro de la semana (y sin hora). Un evento con
    horario por día que no tiene actividad esa semana se queda sin fecha."""
    occ=sorted((o for o in event.get('occurrences') or [] if start<=o['date']<=end),key=lambda o:(o['date'],o.get('time') or ''))
    by_day=event.get('hours_by_day') or {}
    if occ:
        day=occ[0]['date']; time=next((o['time'] for o in occ if o['date']==day and o['time']),None)
    elif by_day and event['start']!=event['end']:
        days=sorted(d for d in by_day if start<=d<=end)
        if not days: event['featured_date']=None; return
        day=days[0]; time=first_clock_time(by_day[day]) if by_day[day] else None
        if by_day[day]: event['time_label']=by_day[day]
    else:
        # Ciclo o temporada de semanas sin fechas ni horas de sus sesiones: no se sabe qué día recomendar.
        import datetime as _dt,re as _re
        span=(_dt.date.fromisoformat(event['end'][:10])-_dt.date.fromisoformat(event['start'][:10])).days
        clock=_re.search(r'\b\d{1,2}:\d{2}\b',f"{event.get('time') or ''} {event.get('time_label') or ''}")
        open_format=event.get('kind') in ('exhibition','course') or event.get('format') in ('exhibition','ongoing','course','workshop')
        if span>7 and not clock and not open_format: event['featured_date']=None; return
        day=max(event['start'],start); time=event.get('time') if event['start']==event['end'] or is_short_span(event) else None
    event['featured_date']=day
    if time: event['time']=time


def spread_days(ranked, per_day=3, head=12):
    """Que la selección reparta la semana: como mucho ``per_day`` tarjetas del
    mismo día entre las ``head`` primeras; las demás bajan, no se pierden."""
    top, rest, count = [], [], {}
    for e in ranked:
        d = e.get('featured_date')
        if len(top) < head and count.get(d, 0) < per_day: top.append(e); count[d] = count.get(d, 0) + 1
        else: rest.append(e)
    return top + rest


def one_per_title(ranked):
    """Una sola tarjeta por obra: «Gran Gala Flamenc» cinco días seguidos no
    ocupa cinco huecos de la selección."""
    out=[]; seen=set()
    for e in ranked:
        k=clean(e['title'])
        if k in seen: continue
        seen.add(k); out.append(e)
    return out


def spread_venues(ranked, window=8):
    """Keep the order by score but let one venue take only one of the top
    places at a time: among the next ``window`` candidates the first whose
    venue is not yet shown goes first, so a hall with three events that day
    does not fill the whole selection."""
    from src.venue_directory import site_for
    def hall(e):
        name=(e.get('venue_names') or [''])[0]
        return (site_for(name) or {}).get('slug') or name.casefold()  # Sala 1 and Sala 2 are both L'Auditori
    out=[]; seen=set(); pool=list(ranked)
    while pool:
        pick=next((e for e in pool[:window] if hall(e) not in seen),pool[0])
        pool.remove(pick); out.append(pick); seen.add(hall(pick))
    return out


def featured_rotation(event, day):
    """Tie-breaker that changes every day: records with the same score take
    turns instead of the same one always winning on date and title."""
    import hashlib
    return hashlib.sha1(f"{day}|{event['source']}|{event['id']}".encode('utf-8')).hexdigest()


PRICE_NOTE=re.compile(r'^\s*(?:cal\s+inscripci|cal\s+reserva|inscripci[oó]\s+pr[eè]via|places\s+limitades|plazas\s+limitadas|aforament\s+limitat|aforo\s+limitado|cal\s+recollir|reserva\s+pr[eè]via)',re.I)


def split_price(text):
    """«Entrada general: 91.57 € · … · Cal inscripció prèvia · Places limitades» → (precio, notas).
    Las partes que son condiciones de acceso se separan del precio; nada se reescribe."""
    raw=[x.strip(' \ufeff\u200b') for x in re.sub(r'[\ufeff\u200b]','',str(text or '')).split(' · ')]
    parts=[]
    for x in raw:
        if not x: continue
        if parts and parts[-1].endswith(','): parts[-1]+=' '+x   # «… dels imports als cursos, · informeu-vos…»
        elif x not in parts: parts.append(x)
    notes=[x for x in parts if PRICE_NOTE.match(x)]
    return ' · '.join(x for x in parts if x not in notes), notes


def is_free(price, free_label):
    """True only when the source says so: a 'gratuita' flag set to yes, or a
    price text that literally says free. 'No' is not a free label."""
    label=clean(free_label)
    if label in ('si','s','yes','true','1'): return True
    # «Preus: des de 10 €. Els menors de 2 anys tenen entrada gratuïta»: si el texto da un importe,
    # no es gratis aunque mencione una gratuidad parcial (detectado al evaluar la extracción, 20-10-2026).
    if re.search(r'(?<![\d.,])(?:[1-9]\d*(?:[.,]\d+)?|0[.,]\d*[1-9]\d*)\s*(?:€|eur\b|euros?)',str(price or ''),re.I): return False
    if label in ('no','false','0','n'): return any(term in clean(price) for term in ('gratis','gratuit','gratuito','free'))
    return any(term in clean(price+' '+free_label) for term in ('gratis','gratuit','gratuito','free','entrada lliure'))


CSS_JUNK=re.compile(r'\s*(?:\.[\w-]+\s*)?\{[^{}]*\}')
PRICE_AMOUNT=re.compile(r'(?:(?<![\d%])\d+(?:[.,]\d+)?\s*(?:€|eur\b|euros?\b)|€\s*\d)',re.I)
FREE_WORDS=re.compile(r'\b(?:gratis|gratu[iï]t[ao]?|gratuito|free|entrada (?:libre|lliure)|accés lliure|acceso libre)\b',re.I)


def reliable_price(text):
    """El precio tal como se muestra, o None si no es un precio («10% DE DESCOMPTE», «Durant la presentació es poden
    adquirir…», restos de CSS del CCCB): entonces la ficha dice «Consultar precio» y enlaza a la fuente (27-10-2026).
    Un importe en euros o una gratuidad dicha; nada se deduce ni se corrige."""
    t=' '.join(CSS_JUNK.sub(' ',str(text or '')).split()).strip(' ·|')
    if not t: return None
    if PRICE_AMOUNT.search(t) or FREE_WORDS.search(t): return t
    return None


# ---------- Descripciones que no describen el acto (27-10-2026, auditoría conjunta 3.1) ----------
# Lo que se descarta no se borra: queda en la ficha como «description_discarded» con el motivo, y la de una ficha
# gemela puede ocupar su lugar (borrow_from_twins). Sin texto fiable, la ficha queda breve: no se rellena.
WEEKDAY_LINE=re.compile(r"^\W*(?:de\s+|del\s+|els\s+|los\s+)?(?:dilluns|dimarts|dimecres|dijous|divendres|dissabtes?|diumenges?|lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?|festius|festivos)\b.*\d",re.I)
PRACTICAL_LINE=re.compile(r"\b(?:tancat|cerrado|closed|autobusos|autobuses|autob[uú]s|bus tur[ií]stic|metro|parada|aparcaments?|aparcamientos?|parking|p[aà]rquings?|accessibilitat|accesibilidad|com arribar|c[oó]mo llegar|horari d.obertura|horario de apertura)\b",re.I)
MONTHS_RX=r"gener|febrer|mar[çc]|abril|maig|juny|juliol|agost|setembre|octubre|novembre|desembre|enero|febrero|marzo|mayo|junio|julio|agosto|septiembre|noviembre|diciembre|january|february|march|april|may|june|july|august|september|october|november|december"
LEAD_DATE=re.compile(r"^\s*\d{1,2}\s+(?:de\s+|d['’])?(?:"+MONTHS_RX+r"),?\s+\d{4}(?:\s+(?:to|a|al|fins al)\s+\d{1,2}\s+(?:de\s+|d['’])?(?:"+MONTHS_RX+r"),?\s+\d{4})?\.?\s*",re.I)


# Códigos de maquetadores de WordPress (Divi, WPBakery, Avada, Enfold…) que algunas webs dejan en el texto
# (auditoría del 3-11-2026, M2: «[et_pb_section fb_built="1"…» en la Mostra de Films de Dones). Se quitan; si no
# queda prosa, no hay descripción. No se reescribe nada.
SHORTCODE=re.compile(r"\[/?(?:(?:et_pb|vc|av|fusion|su|mk|cs|dt)_\w*|tatsu\w*|elementor\w*|caption|gallery|embed|video|audio|row|column|section)\b[^\[\]]{0,3000}(?:\]|$)",re.I)   # también uno cortado al final (el resumen se recorta a 220)


def clean_description(text):
    """HTML suelto (<br/>, etiquetas), códigos de maquetador ([et_pb_…]) y la fecha que algunas salas ponen delante
    («15 novembre, 2026.»)."""
    t=str(text or '')
    if '[' in t and SHORTCODE.search(t):
        t=SHORTCODE.sub(' ',t)
        if len(re.findall(r"[^\W\d_]{3,}",t))<6: return ''
    if '<' in t:
        t=re.sub(r'(?i)<br\s*/?>|</p>|</div>|</li>','\n',t); t=re.sub(r'<[^>]{1,200}>','',t)
    t=t.replace('&nbsp;',' ').replace('&amp;','&')
    t='\n'.join(' '.join(l.split()) for l in t.split('\n'))
    t=re.sub(r'\n{3,}','\n\n',t).strip()
    return LEAD_DATE.sub('',t,count=1).strip()


def _fold_words(text):
    return {w for w in re.findall(r'[a-z0-9]+',clean(text)) if len(w)>=3}


def description_skeleton(text, title):
    """La forma de una plantilla: sin las palabras del título, cifras ni meses («{} actuará en la Sala Upload el # de {}»).
    Todas las palabras del título, también las cortas («My New Band Believe»: antes «my» se quedaba y cada artista daba
    una forma distinta; 3-11-2026)."""
    words={w for w in re.findall(r'[a-z0-9]+',clean(title))}
    out=[('#' if w.isdigit() else '{}' if w in words or re.fullmatch(MONTHS_RX,w) else w) for w in re.findall(r'[a-z0-9]+',clean(text))]
    return re.sub(r'\{\}(?: \{\})+','{}',' '.join(out))[:180]   # un nombre de 2 o de 4 palabras da la misma forma


_TEMPLATES={'stamp':None,'set':set(),'generic':set(),'shared':set()}


def description_templates(conn):
    """(fuente, forma) de los textos que se repiten en 5 fichas o más con títulos distintos: la presentación de la sala
    (Ateneu), la frase de la ticketera (Apolo, Upload). Desde las descripciones guardadas (listado y web del organizador)."""
    try:
        stamp=conn.execute('SELECT COUNT(*),MAX(rowid) FROM listing_projections').fetchone()
        if stamp!=_TEMPLATES['stamp']:
            seen={}
            rows=list(conn.execute("""SELECT p.source, r.title, json_extract(p.projection_json,'$.summary') FROM listing_projections p
                                      JOIN source_records r ON r.source=p.source AND r.id=p.id WHERE r.end_date>=date('now','-30 day')"""))
            try: rows+=list(conn.execute("""SELECT o.source, r.title, o.text FROM organizer_texts o JOIN source_records r ON r.source=o.source AND r.id=o.id
                                            WHERE o.status IN ('ok','generico_del_sitio') AND r.end_date>=date('now','-30 day')"""))
            except sqlite3.DatabaseError: pass
            texts={}
            for src,title,text in rows:
                if not text or len(str(text))<25: continue
                k=(src,description_skeleton(text,title))
                seen.setdefault(k,set()).add(clean(title)); texts.setdefault(k,set()).add(' '.join(str(text).split())[:300])
            found={k for k,v in seen.items() if len(v)>=5 and len(k[1].replace('{}','').split())>=4}
            # El mismo texto, idéntico, en las sesiones de un ciclo («4X4 és un cicle de performance…», DICE): describe el
            # ciclo y se queda si nombra algo del título; una plantilla rellenada con cada artista (Upload) no.
            _TEMPLATES['shared']={k for k in found if len(texts.get(k,()))==1}
            # Lo que src/organizer_text.py ya marcó como texto genérico del sitio (la presentación del Ateneu): también.
            try: found|={(src,description_skeleton(text,title)) for src,title,text in conn.execute("""SELECT o.source, r.title, o.text FROM organizer_texts o
                         JOIN source_records r ON r.source=o.source AND r.id=o.id WHERE o.status='generico_del_sitio'""")}
            except sqlite3.DatabaseError: pass
            generic={(src,re.sub(r'\s+',' ',str(text or '')).strip()) for src,text in conn.execute("SELECT source,text FROM organizer_texts WHERE status='generico_del_sitio'")} if conn.execute("SELECT 1 FROM sqlite_master WHERE name='organizer_texts'").fetchone() else set()
            _TEMPLATES.update(stamp=stamp,set=found,generic=generic)
    except sqlite3.DatabaseError: pass
    return _TEMPLATES['set']


# Frases de ticketera o de sala que solo repiten artista, sala y fecha (auditoría del 3-11-2026, M2). Se reconocen
# por su forma aunque la fuente tenga pocas fichas (la detección por repetición pide 5 títulos distintos).
TEMPLATE_RX=[
    re.compile(r"^.{1,140}\bat\b.{1,90}\bat \d{4}-\d{2}-\d{2}\W*$",re.I),                      # Songkick: «X at Razzmatazz at 2026-12-11»
    re.compile(r"^.{1,140}\bactuar[aá] en\b.{1,120}\.\s*(?:entradas a la venta aqu[ií]|compra tus entradas.{0,30})\W*$",re.I),   # Upload
    re.compile(r"^(?:concierto|concert|show|espect[aá]culo) de .{1,140} en .{1,90}\bel \d{1,2} de (?:"+MONTHS_RX+r")(?: de)? \d{4}\W*$",re.I),   # Apolo
]


def description_problem(conn, source, text, title):
    """Motivo por el que el texto no sirve de descripción del acto, o ''."""
    t=clean_description(text)
    if not t: return 'codigo_de_maquetador' if str(text or '').strip() and SHORTCODE.search(str(text)) else ''
    if len(t)<320 and '\n' not in t.strip() and any(rx.match(t.strip()) for rx in TEMPLATE_RX): return 'plantilla'
    ft,ftitle=re.sub(r'[^a-z0-9]+',' ',clean(t)).strip(),re.sub(r'[^a-z0-9]+',' ',clean(title)).strip()
    if ft==ftitle or (len(t)<40 and _fold_words(t)<=_fold_words(title)): return 'igual_al_titulo'
    # Datos prácticos del recinto (horario de apertura, cierres, transporte, aparcamiento) y casi nada más. Un programa
    # con sus fechas («Dimarts, 8 de setembre a les 19.30 h: Dues grans sonates») o un punto de encuentro son del acto.
    lines=[l.strip() for l in t.split('\n') if l.strip()]
    opening=lambda l: WEEKDAY_LINE.match(l) and re.search(r'\bde\s+\d{1,2}(?:[.:]\d{2})?\s*h?\s*a\s+\d',l) and len(l)<220
    practical=[l for l in lines if (opening(l) or (PRACTICAL_LINE.search(l) and len(l)<220))]
    prose=[l for l in lines if l not in practical and len(l)>=60]
    if len(practical)>=2 and len(practical)/len(lines)>=0.6 and not prose: return 'datos_practicos'
    if conn is not None:
        key=(source,description_skeleton(t,title))
        if (source,' '.join(t.split())) in (description_templates(conn) and _TEMPLATES['generic']): return 'plantilla'
        if key in _TEMPLATES['set']:
            names={w for w in re.findall(r'[a-z0-9]+',clean(title)) if len(w)>=3 and not w.isdigit()}-{'amb','con','per','para','les','els','los','las','del','the','and','pres','presenta'}
            if key in _TEMPLATES['shared'] and names & set(re.findall(r'[a-z0-9]+',clean(t))): return ''
            return 'plantilla'
    return ''


WEEKLY_RX=re.compile(r"\b(?:tous les|chaque|tots els|cada|todos los|every)\s+(lundis?|mardis?|mercredis?|jeudis?|vendredis?|samedis?|dimanches?|dilluns|dimarts|dimecres|dijous|divendres|dissabtes?|diumenges?|lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?|mondays?|tuesdays?|wednesdays?|thursdays?|fridays?|saturdays?|sundays?)\b",re.I)
_WD={'lun':0,'mar':1,'mer':2,'jeu':3,'ven':4,'sam':5,'dim':6,'dil':0,'dmt':1,'dmc':2,'dij':3,'div':4,'dis':5,'diu':6,'mie':2,'jue':3,'vie':4,'sab':5,'dom':6,'mon':0,'tue':1,'wed':2,'thu':3,'fri':4,'sat':5,'sun':6}


WEEKDAY_NAMES=['dilluns|lunes|lundi|monday','dimarts|martes|mardi|tuesday','dimecres|miercoles|mercredi|wednesday','dijous|jueves|jeudi|thursday',
               'divendres|viernes|vendredi|friday','dissabte|sabado|samedi|saturday','diumenge|domingo|dimanche|sunday']


def weekly_day(text):
    """Día de la semana (0 = lunes) de «tous les mardis», «cada dimarts», «todos los martes», o None."""
    m=WEEKLY_RX.search(str(text or ''))
    if not m: return None
    w=clean(m.group(1))
    key={'dimarts':'dmt','dimecres':'dmc','dimanche':'dim','dimanches':'dim'}.get(w,w[:3])
    return _WD.get(key)


_OPEN_WD=r"(?:dilluns|dimarts|dimecres|dijous|divendres|dissabtes?|diumenges?)"


def opening_weekdays(text):
    """Días de la semana (0 = lunes) que abre un espacio según su horario publicado («Dimarts a divendres: 11 a 19 h ·
    altres hores amb cita prèvia», GRAF), y si atiende con cita previa. None si el texto no lo dice claro (horario por
    temporadas, sin días). Para saber si una exposición vigente está abierta el día consultado (27-10-2026, A8)."""
    from src.guia_schedule import weekly_rows,schedule_by_day
    t=str(text or '')
    if not t.strip() or re.search(r"\b(?:fins al mes|de (?:gener|febrer|mar[çc]|abril|maig|juny|juliol|agost|setembre|octubre|novembre|desembre) a)\b",t,re.I): return None
    lines=[]
    for l in t.split('\n'):
        l=' '.join(l.split()).strip(' –-:')
        l=re.sub(r"^(?:obertura al p[uú]blic:?\s*)","",l,flags=re.I)
        if not re.match(r"(?i)^(?:de\s+)?"+_OPEN_WD,l): continue
        if re.search(r"(?i)\b(?:tancat|cerrado|amb cita|con cita|cita pr[eè]via)\b",l): continue
        l=re.sub(r"(?i)^(?:de\s+)?("+_OPEN_WD+r")\s*(?:–|-|a)\s*("+_OPEN_WD+r")",r"De \1 a \2",l)
        lines.append(re.sub(r"(\d)\s*h\b",r"\1 h",l))
    found=set()
    for l in lines:   # cada línea por separado: si una no se entiende, no se afirma nada (mejor «no confirmado» que «cerrado»)
        rows=weekly_rows(l)
        days=schedule_by_day(rows,'2030-01-07','2030-01-13') if rows else {}   # una semana cualquiera, de lunes a domingo
        if not days: return None
        found|={parse_date(d).weekday() for d in days}
    if not found: return None
    return {'dias':sorted(found),'cita':bool(re.search(r"(?i)cita pr[eè]via|amb cita|con cita|by appointment",t))}


def public_fields(event, projection, requested_day='', schedule_time=''):
    source=event['source']
    # Sin día pedido, la hora de la ficha es la de la próxima sesión, no la de la primera de su historia (27-10-2026:
    # «Última planta» de Teatreneu se representa desde 2024; su página da las sesiones de 2024 a las 21:00 y las
    # actuales a las 19:30). Las sesiones pasadas se conservan; solo dejan de dar la hora de cabecera.
    pool=event['occurrences']
    if not requested_day:
        upcoming=[o for o in pool if o['date']>=today().isoformat()]
        if any(o['time'] for o in upcoming): pool=upcoming
    requested=[o['time'] for o in pool if (not requested_day or o['date']==requested_day) and o['time']]
    # Horario oficial por día (GuiaBCN): vale para el día pedido o, en un acto
    # de un solo día, para ese día. Si varía según el día y no se pide ninguno,
    # no se elige uno: la ficha muestra todas las filas.
    day_hours=(event.get('hours_by_day') or {}).get(requested_day or (event['start'] if event['start']==event['end'] else ''))
    if requested: time,time_source=requested[0],'candidate_occurrence'
    elif day_hours: time,time_source=first_clock_time(day_hours),'official_schedule_by_day'
    elif schedule_time: time,time_source=schedule_time,'official_detail_page'
    elif event['start']==event['end'] and projection.get('schedule_text_time'): time,time_source=projection['schedule_text_time'],'source_schedule_text'
    # A festival or short programme (up to SHORT_SPAN_DAYS) that prints its
    # hours happens every one of its days: it is listed with that start time
    # instead of a bare "Varios días".
    elif is_short_span(event) and projection.get('schedule_text_time'): time,time_source=projection['schedule_text_time'],'source_schedule_text'
    else: time,time_source=None,None
    # What the listing prints in the time column. A dated act shows its start
    # time; an exhibition or programme shows its opening hours when the
    # source prints them, otherwise the kind of interval it is.
    conflict=(event.get('time_conflicts') or {}).get(requested_day or event['start'])
    if conflict: time_label='Por confirmar · '+' / '.join(conflict)  # 27-10-2026: ninguna hora se da por segura
    elif day_hours and time_source=='official_schedule_by_day': time_label=day_hours  # «09:00–18:00»: abre y cierra
    # Acto de un día con hora de fin publicada («18:00–21:00»): se muestra el rango, no solo el inicio.
    elif time and event['start']==event['end'] and str(projection.get('schedule_range') or '').startswith(time+'–'): time_label=projection['schedule_range']
    # Dos o tres pases el mismo día (27-10-2026, «Cicle John Coltrane» a las 19:00 y a las 20:30): todos en la cabecera.
    elif time and len(same:=sorted({o['time'] for o in pool if o['time'] and o['date']==next(o2['date'] for o2 in pool if o2['time']==time and (not requested_day or o2['date']==requested_day))}))>=2 and len(same)<=3: time_label=' · '.join(same)
    elif time: time_label=time
    elif projection.get('hours_label'): time_label=projection['hours_label']
    elif event['start']!=event['end'] and event['kind']=='exhibition': time_label='Exposición'
    elif event['start']!=event['end']: time_label='Varios días'
    else: time_label='Hora no indicada'
    public=public_category(event['category'],source,event['title'])
    # Un taller o curso es un taller aunque la fuente lo archive como actividad de barrio («Taller monogràfic 'Cuina de Nadal'»).
    if public=='Barrio' and event.get('format') in ('workshop','course'): public='Talleres'
    public='Familia' if public=='Barrio' and event.get('family_audience') else public
    return {'price_label':projection['price_label'],'is_free':projection['is_free'],
            'time':time,'time_source':time_source,'time_label':time_label,
            'subtype':subtype_of(public,projection.get('classification_paths') or []),
            # A family activity with no stronger activity type is labelled
            # "Familia"; a family concert keeps "Conciertos" and is still found
            # by the Familia filter through `family_audience`.
            'public_category':public,
            'url':projection['url']}


CATEGORY_NOUN={'Música y vida nocturna':'Concierto','Artes escénicas':'Espectáculo','Cine y audiovisual':'Proyección','Arte y exposiciones':'Exposición',
    'Literatura y palabra':'Actividad literaria','Ciencia y divulgación':'Charla','Talleres y experiencias':'Taller','Cultura popular y fiestas':'Fiesta popular',
    'Ferias y mercados':'Feria','Gastronomía':'Actividad gastronómica','Deporte':'Actividad deportiva','Patrimonio y rutas':'Visita','Comunidad y encuentros':'Encuentro'}
WEEKDAYS_ES=['lunes','martes','miércoles','jueves','viernes','sábado','domingo']
MONTHS_ES=['enero','febrero','marzo','abril','mayo','junio','julio','agosto','septiembre','octubre','noviembre','diciembre']


def _date_words(value):
    d=parse_date(value)
    return f'{WEEKDAYS_ES[d.weekday()]} {d.day} de {MONTHS_ES[d.month-1]}' if d else str(value)


def _registration(facts, raw, source):
    """Inscripción: lo que dijo la ficha de detalle, revisado con la negación (27-10-2026: los datos ya guardados
    con «Sense inscripció prèvia» se leían como «Requiere inscripción»); Open Data, por su campo de entradas."""
    from src.guia_detail import registration_in
    stored=bool(facts.get('registration_required')) and (registration_in(facts.get('schedule_note','')) or registration_in(facts.get('price_text',''),r'reserva|inscripci')
                                                          or not (facts.get('schedule_note') or facts.get('price_text')))
    return bool(stored or (opendata_normalized(raw).get('registration_required') if source=='opendatabcn_agenda' else False))


def editorial_summary(event, price_text='', organizers=None, schedule_days='', registration=False):
    """One natural sentence from known fields, used only when the source
    gives no description. Nothing is asserted that the record does not state."""
    kind=event.get('kind'); category=event.get('category') or ''
    noun={'exhibition':'Exposición','course':'Curso','program':'Ciclo'}.get(kind) or CATEGORY_NOUN.get(category,'Actividad')
    venue=(event.get('venue_names') or [''])[0]; district=event.get('district')
    where=f' en {venue}' if venue else ''
    if district and district not in venue: where+=f' ({district})'
    start,end=event.get('start'),event.get('end')
    if start==end:
        when=f' el {_date_words(start)}'+(f' a las {event["time"]}' if event.get('time') else '')
    elif kind=='exhibition' or (parse_date(end) and parse_date(start) and (parse_date(end)-parse_date(start)).days>45):
        when=f', hasta el {_date_words(end)}'
        if schedule_days: when+=f' ({schedule_days.lower()})'
    else:
        when=f', del {_date_words(start)} al {_date_words(end)}'
    sentences=[f'{noun}{where}{when}.']
    if event.get('is_free'): sentences.append('Entrada gratuita.')
    elif price_text: sentences.append(f'Precio: {price_text}.')
    if registration: sentences.append('Requiere inscripción previa.')
    if organizers: sentences.append(f'Organiza {organizers[0]}.')
    return ' '.join(sentences)


def source_links(raw,source,url):
    links=[]
    if url:links.append({'label':'Página de la fuente','url':url,'verified':False})
    if source=='web_conciertos_club' and str((raw.get('item') or {}).get('ticket_url') or '').startswith('https://'):
        links.append({'label':'Entradas','url':raw['item']['ticket_url'],'verified':False})
    if source.startswith('venue_') and (raw.get('loagendo') or {}).get('tickets_url'):
        links.append({'label':'Entradas','url':raw['loagendo']['tickets_url'],'verified':False})
    if source=='opendatabcn_agenda':
        meta=opendata_normalized(raw)
        for label,key in (('Inscripciones','registration_url'),('Venta de entradas','tickets_url')):
            if meta.get(key): links.append({'label':label,'url':meta[key],'verified':False})
        for u in meta.get('links') or []: links.append({'label':'Web declarada por la fuente','url':u,'verified':False})
    if source=='generalitat':
        from html.parser import HTMLParser
        class AnchorParser(HTMLParser):
            def __init__(self):super().__init__();self.hrefs=[]
            def handle_starttag(self,tag,attrs):
                if tag=='a':
                    for name,val in attrs:
                        if name=='href':self.hrefs.append(val)
        p=AnchorParser()
        try:p.feed(str((raw.get('localizaciones') or [{}])[0].get('descripcio_html') or ''))
        except Exception:pass
        for u in p.hrefs[:6]:links.append({'label':'Enlace citado en la descripción','url':u,'verified':False})
    # Enlaces que la fuente trae en sus datos y antes no se guardaban (22-10-2026): la web propia
    # del acto, la de la sala u organizador, las entradas y las inscripciones. Solo lo que viene en
    # el registro; nada se deduce.
    item=raw.get('item') if isinstance(raw.get('item'),dict) else {}
    def add(label,u):
        if isinstance(u,str) and u.strip().startswith(('https://','http://')): links.append({'label':label,'url':u.strip(),'verified':False})
    if source=='web_graf': add('Web del evento',item.get('event_web'))
    if source=='generalitat':
        for group in ('organizadores','localizaciones'):
            for x in raw.get(group) or []:
                if isinstance(x,dict): add('Entradas',x.get('linkbotoentrades'))
        for x in raw.get('organizadores') or []:
            if isinstance(x,dict): add('Web del organizador',x.get('url_organitzador'))
        for x in raw.get('localizaciones') or []:
            if isinstance(x,dict): add('Web de la sala',x.get('url'))
    if source=='diba_bibliotecas': add('Inscripciones',raw.get('url_inscripcions'))
    if source=='diba_turismo': add('Web del evento',raw.get('url_general'))
    if source=='guiabcn': add('Web del evento',(raw.get('api_item') or {}).get('code_url') if isinstance(raw.get('api_item'),dict) else '')
    if source.startswith('venue_') and item:
        # schema.org de la sala: la página del acto (@id, url, la película de un cine) y la web del recinto.
        # Las páginas de agregadores y ticketeras (DICE, Songkick, Ticketmaster, Xceed, Eventbrite) no cuentan.
        agg=('dice.fm','songkick.com','ticketmaster.','xceed.me','eventbrite.','feverup.com')
        def own(u): return isinstance(u,str) and u.startswith(('https://','http://')) and not any(a in u for a in agg)
        for u in (item.get('@id'),item.get('url'),(item.get('workPresented') or {}).get('@id') if isinstance(item.get('workPresented'),dict) else ''):
            if own(u) and u.split('#')[0].rstrip('/')!=str(url or '').split('#')[0].rstrip('/'): add('Web del evento',u.split('#')[0])
        loc=item.get('location') if isinstance(item.get('location'),dict) else {}
        for u in (loc.get('sameAs'),loc.get('url')):
            if own(u): add('Web de la sala',u)
    out=[];seen=set()
    for link in links:
        u=link['url'].strip()
        try:valid=urlsplit(u).scheme in ('http','https') and bool(urlsplit(u).netloc)
        except ValueError:valid=False
        if valid and u not in seen:out.append({**link,'url':u});seen.add(u)
    return out


class Prefetch:
    """One round of bulk queries for every per-record relation used by the
    listing. Replaces the per-event N+1 pattern (six queries per record, which
    cost ~7 s per request on a 9.500-record catalogue)."""

    def __init__(self, conn):
        tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.occurrences={}; self.venues={}; self.media={}; self.publication={}; self.enrichment={}; self.facts={}
        from src.place_images import local_place_images
        self.place_media=local_place_images(conn)
        # Same municipal register id in the licensed Open Data feed and in the
        # scraped GuiaBCN feed: identity, not similarity.
        self.opendata_ids={r[0] for r in conn.execute("SELECT id FROM source_records WHERE source='opendatabcn_agenda'")}
        self.guiabcn_ids={r[0] for r in conn.execute("SELECT id FROM source_records WHERE source='guiabcn'")}
        from src.dedupe import canonical_groups
        try: self.collapsed=canonical_groups(conn)
        except sqlite3.DatabaseError: self.collapsed={}
        self.collapsed_members={}
        for member,canonical in self.collapsed.items(): self.collapsed_members.setdefault(canonical,[]).append(member)
        for s,i,d,t,f in conn.execute('SELECT source,id,local_date,local_time,evidence_field FROM candidate_occurrences ORDER BY source,id,local_date,local_time'):
            self.occurrences.setdefault((s,i),[]).append({'date':d,'time':t,'evidence_field':f,'verified':False})
        for s,i,v,a,lat,lon in conn.execute('SELECT source,id,venue,address,lat,lon FROM source_venues ORDER BY source,id,seq'):
            self.venues.setdefault((s,i),[]).append((v,a,lat,lon))
        from src.venue_places import known_places
        self.known_places=known_places(conn)
        from src.venue_rooms import rooms
        self.rooms=rooms(conn)
        if 'media_assets' in tables:
            # Local previews first; an authorised asset not yet on disk is still
            # listed, and /media/<id> fetches it on first use.
            for s,i,asset_id,alt,rights,url,ctype in conn.execute("SELECT source,id,asset_id,alt_text,rights_status,original_url,content_type FROM media_assets WHERE (local_path IS NOT NULL OR rights_status='authorized') AND download_failed_at IS NULL ORDER BY (local_path IS NULL), asset_id"):
                if is_event_image(url,alt,ctype or ''):
                    self.media.setdefault((s,i),[]).append({'asset_id':asset_id,'url':'/media/'+str(asset_id),'alt':alt,'rights_status':rights})
        if 'publication_decisions' in tables:
            self.publication=dict(((s,i),st) for s,i,st in conn.execute('SELECT source,id,status FROM publication_decisions'))
        if 'source_enrichments' in tables:
            columns={r[1] for r in conn.execute('PRAGMA table_info(source_enrichments)')}
            schedules='schedule_time,schedule_text,' if {'schedule_time','schedule_text'} <= columns else "'', '',"
            for s,i,desc,st,stx,links in conn.execute(f'SELECT source,id,description,{schedules}links_json FROM source_enrichments'):
                try: parsed=json.loads(links)
                except (TypeError,json.JSONDecodeError): parsed=[]
                self.enrichment[(s,i)]=(desc if usable_description(desc) else '',st or '',stx or '',parsed if isinstance(parsed,list) else [])
        from src.organizer_text import texts as _organizer_texts
        self.organizer=_organizer_texts(conn)
        from src.official_dates import official as _official_dates, pages as _official_pages
        self.official=_official_dates(conn); self.official_pages=_official_pages(conn)
        from src.event_status import statuses as _statuses, sold_out as _sold_out
        self.statuses=_statuses(conn); self.sold_out=_sold_out(conn)
        from src.link_audit import times_by_record as _page_hours
        self.page_hours=_page_hours(conn,dt.date.today().isoformat())
        from src.known_times import load as _known_times
        self.known_times=_known_times(conn)
        if 'source_detail_facts' in tables:
            for s,i,facts in conn.execute('SELECT source,id,facts_json FROM source_detail_facts'):
                try: self.facts[(s,i)]=json.loads(facts) or {}
                except (TypeError,json.JSONDecodeError): self.facts[(s,i)]={}


from src.guia_detail import usable_description  # noqa: E402


def enrichment(conn, source, record_id, prefetch=None):
    if prefetch is not None: return prefetch.enrichment.get((source,record_id),('','','',[]))
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_enrichments'").fetchone(): return ('','','',[])
    columns={r[1] for r in conn.execute('PRAGMA table_info(source_enrichments)')}
    schedules='schedule_time,schedule_text,' if {'schedule_time','schedule_text'} <= columns else "'', '',"
    row=conn.execute(f'SELECT description,{schedules}links_json FROM source_enrichments WHERE source=? AND id=?',(source,record_id)).fetchone()
    if not row:return ('','','',[])
    # links is always the final selected column; the schema fallback above also
    # permits opening a pre-migration database safely.
    try: links=json.loads(row[-1])
    except (TypeError,json.JSONDecodeError): links=[]
    return (row[0] if usable_description(row[0]) else '',row[1] or '',row[2] or '',links if isinstance(links,list) else [])


def organizer_description(conn, source, record_id, prefetch=None):
    """Texto de la web del organizador (src/organizer_text.py) o ''."""
    if prefetch is not None: return (getattr(prefetch,'organizer',{}) or {}).get((source,record_id),('',''))[0]
    try:
        row=conn.execute("SELECT text FROM organizer_texts WHERE source=? AND id=? AND status='ok'",(source,record_id)).fetchone()
    except sqlite3.DatabaseError: return ''
    if not row: return ''
    from src.organizer_text import clean_text, MIN_TEXT
    text=clean_text(row[0])   # sin pie de web ni párrafos de solo fecha (10-11-2026)
    return text if len(text)>=MIN_TEXT else ''


def detail_facts(conn, source, record_id, prefetch=None):
    if prefetch is not None: return prefetch.facts.get((source,record_id),{})
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_detail_facts'").fetchone(): return {}
    row=conn.execute('SELECT facts_json FROM source_detail_facts WHERE source=? AND id=?',(source,record_id)).fetchone()
    try: return json.loads(row[0]) if row else {}
    except (TypeError,json.JSONDecodeError): return {}


def _register_twin(conn, source, record_id, prefetch=None):
    if source=='guiabcn':
        other='opendatabcn_agenda'
        known=prefetch.opendata_ids if prefetch is not None else None
    elif source=='opendatabcn_agenda':
        other='guiabcn'
        known=prefetch.guiabcn_ids if prefetch is not None else None
    else: return None
    if known is None:
        known={record_id} if conn.execute('SELECT 1 FROM source_records WHERE source=? AND id=?',(other,record_id)).fetchone() else set()
    return other+':'+record_id if record_id in known else None


def _possible_duplicates(conn, source, record_id):
    from src.dedupe import duplicates_for
    try: return duplicates_for(conn,source,record_id)
    except sqlite3.DatabaseError: return []


PROJECTION_VERSION=41  # 41: horario del espacio de GRAF solo en exposiciones y sin «según GRAF» (4-11-2026); 40: la categoría de un festival sale de su nombre («Mostra de Films de Dones» es cine), no «música» para todos; los conectados solos sin género en el nombre quedan sin categoría de fuente (3-11-2026, auditoría M3); 39: inauguraciones, simposios y conciertos archivados como exposición pasan a acto (28-10-2026); 38: 38: festival declarado por la fuente (raw.item.x_festival) también en la lista, no solo en la ficha (28-10-2026, In-Edit); 37: exposiciones de GuiaBCN y Generalitat por el enlace oficial a la sección de exposiciones de la sala (27-10-2026); 36: días de apertura de las exposiciones de GRAF según el horario del espacio (27-10-2026); 35: exposiciones de sala por la sección de su página o su título (27-10-2026); 34: una sola noche cuando la fuente cierra de madrugada del día siguiente (single_night, 26-10-2026); 33: museos y centros culturales leídos con IA dejan de ser «Arte y exposiciones» por su tipo de sala (24-10-2026); 32: idioma de la actividad (Open Data BCN, languages_data; 23-10-2026); 31: hora de fin de GRAF en actos de un día (22-10-2026); 30: franjas de programa de festival (x_parts) y distrito del programa oficial; 29: (20-10: recinto delante de la sala, fuera de la proyección) 29: talleres, visitas y festivales que la fuente archiva como exposición dejan de serlo; 28: «per a famílies» / «para familias» en el título es público familiar; 27: horario del espacio según el directorio de GRAF; 26: horario de página de sala; 25: no es gratis si el precio da un importe; 24: texto de la fuente para la IA (ai_text); 23: categoría de agendas de sala (Auditori, Lliure, CCCB); 22: precio sin notas de acceso; 21: precio de salas y ticketeras; 20: descripciones sin markdown; 19: subtipos de GuiaBCN por sus códigos oficiales; 18: entradas y precio de conciertos.club, lugares con coordenadas de otras fuentes; 17: sesiones de centres cívics; 16: MACBA y centres cívics con sus días y horas; 15: periodo heredado, parte del día; 14: más formatos de horario (fechas sin mes, «1r dijous del mes», sin «:»); 13: actividad por día; 12: horario semanal en texto → hora por día (19-10-2026); 11: cartel
# 10: periodos y meses cerrados en el horario de Open Data (18-10-2026)
# 9: días sin actividad fuera del listado; periodo de fila (18-10-2026)
# 8: horario de Open Data BCN por filas y por día (18-10-2026)
# 7: place_id por nombre para diba_bibliotecas (17-10-2026)


def listed_dates(text):
    """Fechas sueltas en lista: «14, 15, 20, 21 i 22/10/2026», «30/10, 06, 13, 20 i 27/11/2026».
    Cada número toma el mes y el año del siguiente que los dice. Rangos («Del … al …») y
    «Fins a …» no son listas: devuelve []."""
    text=str(text or '').strip()
    if not text or re.match(r'(?i)\s*(del?|fins|des\s+de|a\s+partir)\b',text): return []
    tokens=re.findall(r'(\d{1,2})(?:/(\d{1,2})(?:/(\d{4}))?)?',text)
    if len(tokens)<2 or re.sub(r'[\d/,\s]|\bi\b|\by\b','',text).strip(): return []
    out=[]; month=year=None
    for day,m,y in reversed(tokens):
        if y: year=int(y)
        if m: month=int(m)
        if not (month and year): return []
        try: value=dt.date(year,month,int(day))
        except ValueError: return []
        if out and value.isoformat()>out[-1]:   # «20/12, 10/01/2027»: diciembre es del año anterior
            year-=1
            try: value=dt.date(year,month,int(day))
            except ValueError: return []
        out.append(value.isoformat())
    out=sorted(set(out))
    return out


def night_only(raw):
    """Una sola noche: la fuente da la hora de inicio y la de fin, y el fin es de madrugada del día siguiente
    (DICE «Milkshake: Halloween», 29-10 23:59 → 30-10 05:00). Solo con las dos horas publicadas (26-10-2026)."""
    item=(raw or {}).get('item') or {}
    a,b=str(item.get('startDate') or ''),str(item.get('endDate') or '')
    m1=re.match(r'(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})',a); m2=re.match(r'(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})',b)
    if not (m1 and m2): return False
    d1,d2=parse_date(m1.group(1)),parse_date(m2.group(1))
    if not (d1 and d2) or (d2-d1).days!=1: return False
    start_min,end_min=int(m1.group(2))*60+int(m1.group(3)),int(m2.group(2))*60+int(m2.group(3))
    return end_min<=8*60 and end_min<start_min


def project_raw(source, id, title, start, end, kind, url, raw):
    """Everything the listing needs from the archived raw JSON, computed once
    per raw hash and stored in ``listing_projections``. Parsing 110 MB of
    Open Data records on every request was the remaining cold-start cost."""
    kind=effective_kind(source,raw,kind,title,start,end)
    price,free_label=source_price(raw,source)
    links=source_links(raw,source,url)
    description=source_description(raw,source)
    hours_by_day={}; schedule_time=first_clock_time(source_time(raw,source)); hours_label=hours_range(source_time(raw,source))
    notes_by_day={}
    if source=='opendatabcn_agenda' and (raw or {}).get('timetable'):
        hours_by_day=_opendata_schedule(raw,start,end)['by_day']
        from src.opendata_bcn import timetable_rows
        from src.guia_schedule import notes_by_day as _notes
        notes_by_day=_notes(timetable_rows(raw),start,end)
        # Si el horario cambia según el día, no hay una hora que valga para todos.
        if len(set(hours_by_day.values()))>1: schedule_time=hours_label=None
    elif source=='web_centres_civics' and (raw.get('item') or {}).get('sessions'):
        # Sesiones leídas en la página de la actividad: «Julia Rodríguez · 30/10 – 19.30 h».
        s0,e0=str(start)[:10],str(end)[:10]
        hours_by_day={d:'' for d in listed_dates(raw['item'].get('when')) if s0<=d<=e0}   # días del listado sin sesión leída
        for x in raw['item']['sessions']:
            for year in ([x['year']] if x.get('year') else [int(s0[:4]),int(e0[:4])]):
                try: d=dt.date(year,x['month'],x['day']).isoformat()
                except (ValueError,TypeError,KeyError): continue
                if s0<=d<=e0:
                    hours_by_day[d]=' · '.join(sorted(set(filter(None,(hours_by_day.get(d,'').split(' · ')+[x.get('time','')])))))
                    if x.get('title'): notes_by_day[d]=' · '.join(dict.fromkeys(filter(None,(notes_by_day.get(d,'').split(' · ')+[x['title']]))))
                    break
        if len(set(hours_by_day.values()))>1: schedule_time=hours_label=None
    elif source=='web_centres_civics' and listed_dates((raw.get('item') or {}).get('when')):
        # «30/10, 06, 13, 20 i 27/11/2026»: solo esos días (sin hora en el listado).
        hours_by_day={d:'' for d in listed_dates(raw['item']['when']) if str(start)[:10]<=d<=str(end)[:10]}
    elif isinstance((raw.get('item') or {}).get('x_parts'),dict):
        # Programa de festival por franjas («sábado mañana», 48h Open House): parte del día de cada día.
        hours_by_day={d:v for d,v in raw['item']['x_parts'].items() if str(start)[:10]<=d<=str(end)[:10]}
    elif str(start)[:10]!=str(end)[:10]:
        # Horario semanal en texto («Dimarts: 20.30 h Dimecres i dijous: 20 h …», Generalitat y salas):
        # hora de cada día; los días sin función no salen en la agenda.
        from src.guia_schedule import weekly_rows,schedule_by_day
        rows=weekly_rows(source_time(raw,source))
        # Horario tomado de la página del acto (src/ai_agenda.page_schedule): solo si lo leído cuadra con el texto (17-11-2026).
        if rows and ((raw or {}).get('ai_agenda') or {}).get('horario_de'):
            from src.ai_agenda import schedule_checks
            if not schedule_checks(source_time(raw,source),str(start)[:10],str(end)[:10]): rows=[]
        if rows: hours_by_day=schedule_by_day(rows,start,end)
        if hours_by_day and len(set(hours_by_day.values()))>1: schedule_time=hours_label=None
    lineup,lineup_times=lineup_of(raw)
    languages=activity_languages(raw,source)
    single_night=night_only(raw)
    start_clock=bool(re.fullmatch(r'\d{1,2}:\d{2}',source_time(raw,source).strip()))   # «19:00» a secas: hora de inicio, no un horario
    opening=opening_weekdays(((raw.get('item') or {}).get('space_opening') or {}).get('opening')) if source=='web_graf' and kind=='exhibition' and isinstance(raw,dict) else None
    return {'v':PROJECTION_VERSION,'x_festival':((raw or {}).get('item') or {}).get('x_festival') if isinstance(((raw or {}).get('item') or {}).get('x_festival'),dict) else None,'opening_days':opening,'single_night':single_night,'start_clock':start_clock,'hours_by_day':hours_by_day,'notes_by_day':notes_by_day,'ticket_url':next((l['url'] for l in links if l.get('label')=='Entradas'),''),'lineup':lineup,'lineup_times':lineup_times,'languages':languages,'kind':kind,'category':category_of(raw,source,kind),'district':district_of(raw,source),
            'family_audience':family_audience(raw,source,title),'price_label':split_price(price)[0] or None,'is_free':is_free(price,free_label),
            'schedule_text_time':schedule_time,'hours_label':hours_label,'schedule_range':(lambda t:t if re.fullmatch(r'\d{2}:\d{2}–\d{2}:\d{2}',t) else '')(str(source_time(raw,source) or '').strip()),'url':links[0]['url'] if links else None,
            'has_description':bool(description.strip()),'summary':description.strip()[:220],
            # Texto de la fuente para la extracción con IA (src/ai_extract.py): descripción, horario y precio tal cual.
            'ai_text':'\n\n'.join(x for x in (description.strip()[:2500],('Horari: '+str(source_time(raw,source)).strip()) if str(source_time(raw,source) or '').strip() else '',('Preu: '+str(price).strip()) if str(price or '').strip() else '') if x),
            'source_label':(raw.get('loagendo') or {}).get('source_label') if source.startswith('venue_') else None,
            'part_of':((raw or {}).get('ia_estructura') or {}).get('parent') if isinstance(raw,dict) else None,   # sesión de una ficha larga (src/ai_structure.py)
            'classification_paths':classification_paths(raw,source),
            'place_id':(lambda place:place[0] if place else None)(__import__('src.place_images',fromlist=['place_of']).place_of(raw,source))}


def initialize_projections(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS listing_projections(
      source TEXT NOT NULL, id TEXT NOT NULL, raw_sha256 TEXT NOT NULL, projection_json TEXT NOT NULL,
      PRIMARY KEY(source,id))''')


_COLLAPSE_CACHE={'stamp':None,'groups':{}}


def _collapse_groups(conn):
    """canonical_groups for a detail call, cached until match_candidates changes."""
    try:
        stamp=conn.execute("SELECT COUNT(*),MAX(generated_at) FROM match_candidates").fetchone()
        if stamp!=_COLLAPSE_CACHE['stamp']:
            from src.dedupe import canonical_groups
            _COLLAPSE_CACHE.update(stamp=stamp,groups=canonical_groups(conn))
        return _COLLAPSE_CACHE['groups']
    except sqlite3.DatabaseError: return {}


_UNCONFIRMED_CACHE={'groups':None,'stamp':None,'keys':{}}


def venue_unconfirmed(conn, groups):
    """src.dedupe.unconfirmed_by_venue, recalculado cuando cambian los grupos o las agendas de sala."""
    try: stamp=conn.execute("SELECT COUNT(*),MAX(raw_sha256) FROM source_records WHERE source LIKE 'venue_%'").fetchone()
    except sqlite3.DatabaseError: return {}
    if _UNCONFIRMED_CACHE['groups'] is not groups or _UNCONFIRMED_CACHE['stamp']!=stamp:
        from src.dedupe import unconfirmed_by_venue
        _UNCONFIRMED_CACHE.update(groups=groups,stamp=stamp,keys=unconfirmed_by_venue(conn,groups))
    return _UNCONFIRMED_CACHE['keys']


def twin_category(conn, members):
    """(categoría, n, [fichas]) que comparten las gemelas confirmadas o probables; None si no hay o no coinciden."""
    votes={}
    for m in members[:20]:
        src,rid=m.split(':',1)
        try: row=conn.execute("SELECT category,status FROM event_classification WHERE source=? AND id=?",(src,rid)).fetchone()
        except sqlite3.DatabaseError: return None
        if not row or row[0] in ('pendiente','excluida',None) or row[1] not in ('confirmada','probable','editorial','ia'): continue
        votes.setdefault(row[0],[]).append(m)
    if not votes: return None
    best=sorted(votes.items(),key=lambda kv:-len(kv[1]))
    if len(best)>1 and len(best[0][1])==len(best[1][1]):
        # Empate: manda la confirmada.
        conf=[c for c,ms in best if any(conn.execute("SELECT 1 FROM event_classification WHERE source=? AND id=? AND status IN ('confirmada','editorial')",tuple(x.split(':',1))).fetchone() for x in ms)]
        if len(conf)!=1: return None
        return conf[0],len(votes[conf[0]]),votes[conf[0]]
    return best[0][0],len(best[0][1]),best[0][1]


def borrow_from_twins(conn, event):
    """Fill a canonical detail with what its collapsed twins (other sources
    describing the same act) carry and it lacks: description, hours, price,
    image, links. Each borrowed field names the record it came from."""
    borrowed={}
    for member in event.get('also_in') or []:
        ms,mi=member.split(':',1)
        row=conn.execute('''SELECT r.source,r.id,r.title,r.start_date,r.end_date,r.kind,r.eligibility,r.evidence_level,r.source_url,r.raw_json,e.status,e.note,e.updated_at
                            FROM source_records r LEFT JOIN editorial_reviews e ON e.source=r.source AND e.id=r.id WHERE r.source=? AND r.id=?''',(ms,mi)).fetchone()
        if not row: continue
        twin=row_to_event(conn,row,True,'')
        if twin.get('presentation')=='venue_link_only': continue
        # Texto de horario del gemelo que contradice las horas de esta ficha (27-10-2026, «¡Acojonado!»: la página de la
        # sala y GuiaBCN dicen 21:30, la Generalitat «19.30 h»): si la hora de la ficha es de primera mano (la fuente o
        # la página del acto), manda y el texto no se toma; si también es prestada, ese día queda «por confirmar».
        twin_text=twin.get('time_text') if not event.get('time_text') else ''
        if twin_text and any(o.get('time') for o in event.get('occurrences') or []):
            told=own_text_hours(twin_text,event.get('start'),event.get('end'))
            for date in sorted({o['date'] for o in event['occurrences'] if o.get('time')}):
                theirs={h for h in str(told.get(date) or told.get('*') or '').split(' · ') if re.fullmatch(r'\d{2}:\d{2}',h)}
                mine={o['time'] for o in event['occurrences'] if o['date']==date and o.get('time')}
                if not theirs or theirs<=mine: continue
                if all(o.get('evidence_field') in ('otra_fuente','ultima_hora_conocida') for o in event['occurrences'] if o['date']==date):
                    event.setdefault('time_conflicts',{})[date]=sorted(mine|theirs)
                twin=dict(twin,time_text=''); borrowed['time_text_contradice']=member
                break
        for field in ('description','time_text','price_text','schedule_days','schedule_note'):
            # Días y notas del gemelo solo si esta ficha no tiene horario propio: mezclar la tabla
            # de una fuente con la primera fila de otra da «Dilluns · … · Dissabte» sueltos.
            if field in ('schedule_days','schedule_note') and event.get('time_text'): continue
            if field=='description' and twin.get(field) and description_problem(conn,ms,twin[field],twin.get('title') or ''): continue
            if not event.get(field) and twin.get(field):
                event[field]=twin[field]; borrowed[field]=member
                if field=='description': event['description_credit']=twin['source_label']
        # La foto del recinto no es una imagen del acto (1-11-2026, auditoría del 6-11): si la gemela trae la suya (GRAF, la
        # Generalitat), manda esa, como ya hace el listado (Prefetch: propia, luego gemelas, y solo al final el recinto).
        own_only_venue=bool(event.get('media')) and all(m.get('fallback') for m in event['media'])
        twin_own=[m for m in twin.get('media') or [] if not m.get('fallback')]
        if (not event.get('media') or own_only_venue) and (twin_own or (not event.get('media') and twin.get('media'))):
            event['media']=[dict(m,borrowed_from=member) for m in (twin_own or twin['media'])]; borrowed['media']=member
        if not event.get('organizers') and twin.get('organizers'): event['organizers']=twin['organizers']; borrowed['organizers']=member
        seen={l['url'] for l in event.get('links',[])}
        for link in twin.get('links',[]):
            # La fuente por su nombre corto («GRAF», no «GRAF · agenda de creació contemporània»): readable_links lo convierte en «En GRAF».
            if link['url'] not in seen: event.setdefault('links',[]).append({**link,'label':('Enlace' if link.get('label')=='Página de la fuente' else link['label'])+' · '+short_source(twin['source_label'])}); seen.add(link['url'])
    if event.get('description') and borrowed.get('description'): event['description_source']=borrowed['description']
    event['borrowed']=borrowed
    return event


def place_media_item(place):
    """A venue photo standing in for a record without its own image: shown as
    such, never as a picture of the activity."""
    return {'asset_id':None,'place_id':place['place_id'],'url':'/media/place/'+str(place['place_id']),'alt':'Imagen del equipamiento: '+(place.get('name') or ''),
            'rights_status':'authorized','fallback':True,'credit':'Ajuntament de Barcelona'}


OPEN_ENROLLMENT=re.compile(r"inscripci(?:[oó]n|ó) (?:abierta|oberta) (?:todo el año|tot l'any|durant tot el curs|todo el curso|en qualsevol moment|en cualquier momento|permanent|permanente)"
    r"|matr[ií]cula (?:oberta|abierta) (?:todo el año|tot l'any|tot el curs|todo el curso|permanent|permanente)"
    r"|inscripcions? obertes? (?:tot l'any|durant tot el curs|en qualsevol moment)"
    r"|(?:pots|podeu|puedes|podéis|es pot|se puede) (?:incorporar-?(?:te|vos|se)?|incorporarte|incorporaros|incorporarse|apuntar-?(?:te|vos)?|apuntarte|inscriure['’]?(?:t|us)?|inscribirte) (?:\w+ )?(?:en )?(?:qualsevol|cualquier) moment"
    r"|incorporaci[oó]n? (?:en|a) (?:qualsevol|cualquier) moment"
    r"|sense inscripci[oó] pr[eè]via|sin inscripci[oó]n previa|no cal inscripci[oó]|no es necesaria (?:la )?inscripci[oó]n|no cal inscriure['’]?s",re.I)


def open_enrollment(title, text, price=''):
    """Cita de la fuente que dice que te puedes apuntar en cualquier momento
    (o que no hace falta inscribirse); vacío si no lo dice. Sin inventar: solo regla."""
    m=OPEN_ENROLLMENT.search(f'{title}\n{price}\n{text or ""}')
    if not m: return ''
    blob=f'{title}\n{price}\n{text or ""}'; a=max(0,m.start()-60); b=min(len(blob),m.end()+60)
    return ' '.join(blob[a:b].split())


# Sesiones sueltas (25-10-2026): cada sesión es una actividad completa a la que se va sin haber
# empezado con el grupo (juego familiar, cuentacuentos, espacio de descubrimiento). Solo si la fuente
# lo dice; la regla de «ya empezados» no las oculta. Las señales débiles (entrada o acceso libre) no
# valen si la misma fuente pide inscripción previa o matrícula.
DROP_IN=re.compile(r"reserva[^.\n]{0,80}?(?:el |l['’])?(?:mateix|mismo) d[ií]a"
    r"|(?:inscripci[oó]n?|entrades|entradas|tiquets?)[^.\n]{0,40}?(?:el |l['’])?(?:mateix|mismo) d[ií]a de l['’]?activitat"
    r"|sessions? (?:s[oó]n )?independents|sesiones (?:son )?independientes|cada sessi[oó] [eé]s independent|cada sesi[oó]n es independiente"
    r"|(?:no cal|sense|sin|no es necesaria la|no hace falta) reserva(?! pr[eè]via obligat)"
    r"|espai de joc lliure|espacio de juego libre",re.I)
DROP_IN_WEAK=re.compile(r"\b(?:entrada|acc[eé]s|acceso) (?:lliure|libre)\b|\blliure acc[eé]s\b|\blibre acceso\b",re.I)
SIGNUP=re.compile(r"inscripci[oó]n? pr[eè]via|cal inscriure|cal inscripci|imprescindible (?:la )?inscripci|matr[ií]cula|plazas limitadas con inscripci",re.I)


def drop_in(title, text, notes=''):
    """Cita de la fuente que dice que las sesiones son sueltas; vacío si no lo dice (solo regla)."""
    blob=f'{title}\n{notes}\n{text or ""}'
    m=DROP_IN.search(blob)
    if not m:
        m=DROP_IN_WEAK.search(blob)
        if not m or SIGNUP.search(blob): return ''
    a=max(0,m.start()-60); b=min(len(blob),m.end()+60)
    return ' '.join(blob[a:b].split())


def short_dated(e):
    """Ficha de hasta 7 días con algún pase fechado con hora: sus días son los de sus pases."""
    if e.get('kind')=='exhibition' or e.get('format')=='exhibition': return False   # una exposición abre todos sus días
    d0,d1=parse_date(e['start']),parse_date(e['end'])
    return bool(d0 and d1 and (d1-d0).days<=7 and any(o.get('time') for o in e.get('occurrences') or []))


def needs_signup(e):
    """Curso o taller por sesiones al que hay que apuntarse desde el principio: lo único que la
    regla de «ya empezados» oculta (25-10-2026). Temporadas, programas y funciones siguen saliendo
    los días que tienen actividad."""
    return (e.get('kind')=='course' or e.get('format') in ('workshop','course')) and not e.get('open_enrollment') and not e.get('drop_in')


def row_to_event(conn, row, detail=False, requested_day='', prefetch=None, projection=None):
    source,id,title,start,end,kind,eligibility,evidence_level,url,raw_text,status,note,updated = row
    if projection is None:
        raw=json.loads(raw_text)
        projection=project_raw(source,id,title,start,end,kind,url,raw)
    else:
        raw=None
    kind=projection['kind']
    if projection.get('single_night'): end=start   # una sola noche (night_only): el día siguiente es su madrugada
    else:
        # Las ticketeras alargan al día siguiente la sesión que pasa de medianoche (la misma regla que ya usa dedupe:
        # DICE «Irieix» 5 → 6-3, la sala el 5-3). Sin esto, la hora se repetía en un día sin sesión (26-10-2026).
        from src.dedupe import _end_of
        if _end_of(source,str(start)[:10],str(end)[:10])==str(start)[:10]: end=start
    event_format=format_of(kind,title,start,end)
    kind_reason=None   # por qué el tipo no es el de la fuente (1-11-2026: «programa_de_ciudad»)
    source_format=None   # el formato antes de juntar series o exposiciones duplicadas: con él pregunta la IA (27-10-2026)
    if prefetch is not None:
        occurrences=[dict(o) for o in prefetch.occurrences.get((source,id),[])]
        place=prefetch.venues.get((source,id),[])
        media=list(prefetch.media.get((source,id),[]))
        # A canonical record borrows what its collapsed twins carry and it
        # lacks: the municipal twin's image on a Generalitat card, and so on.
        for member in prefetch.collapsed_members.get(source+':'+id,[]):
            if media: break
            ms,mi=member.split(':',1); media=[dict(m,borrowed_from=member) for m in prefetch.media.get((ms,mi),[])]
        if not media and projection.get('place_id') in prefetch.place_media: media=[place_media_item(prefetch.place_media[projection['place_id']])]
        publication=prefetch.publication.get((source,id),'draft')
    else:
        occurrences=[{'date':x[0], 'time':x[1],'evidence_field':x[2],'verified':False} for x in conn.execute('SELECT local_date,local_time,evidence_field FROM candidate_occurrences WHERE source=? AND id=? ORDER BY local_date,local_time',(source,id))]
        place=conn.execute('SELECT venue,address,lat,lon FROM source_venues WHERE source=? AND id=? ORDER BY seq',(source,id)).fetchall()
        media=[]
        for asset_id, alt_text, rights_status, original_url, content_type in conn.execute(
            '''SELECT asset_id,alt_text,rights_status,original_url,content_type
               FROM media_assets WHERE source=? AND id=? AND (local_path IS NOT NULL OR rights_status='authorized') AND download_failed_at IS NULL
               ORDER BY (local_path IS NULL), asset_id''', (source,id)
        ):
            if is_event_image(original_url,alt_text,content_type or ''):
                media.append({'asset_id':asset_id,'url':'/media/'+str(asset_id),'alt':alt_text,'rights_status':rights_status})
        publication=(conn.execute('SELECT status FROM publication_decisions WHERE source=? AND id=?',(source,id)).fetchone() or ('draft',))[0]
        if not media and projection.get('place_id'):
            from src.place_images import local_place_images
            venue_photo=local_place_images(conn).get(projection['place_id'])
            if venue_photo: media=[place_media_item(venue_photo)]
    # Teatre Lliure (27-10-2026, auditoría conjunta A5): su web nombra la sala sin el teatro («GRÀCIA», «Montjuïc. Espai
    # Lliure») y sin dirección. Se usa el nombre y la dirección con que GuiaBCN publica cada sala; las coordenadas salen
    # de esas mismas fichas (venue_places). Lo mismo hace ya el conector para las lecturas nuevas.
    if source=='web_teatre_lliure' and place:
        from src.web_agendas import lliure_room
        place=[(lliure_room(v[0])[0],lliure_room(v[0])[1] or v[1],v[2],v[3]) for v in place]
    if place and not any(v[2] is not None and v[3] is not None for v in place):
        # Lugar sin coordenadas en esta fuente: las de otras fuentes que publican ese mismo lugar.
        from src.venue_places import cached_places,lookup
        places=prefetch.known_places if prefetch is not None else cached_places(conn)
        found=next((lookup(places,v[0]) for v in place if lookup(places,v[0])),None)
        if found:
            v=place[0]; generic=not v[1] or len(str(v[1]))<12 or str(v[1]).count('Barcelona')>=2
            place=[(v[0],found[0] if generic and found[0] else v[1],found[1],found[2])]+list(place[1:])
    archived_description,schedule_time,page_schedule_text,_=enrichment(conn,source,id,prefetch)
    facts=detail_facts(conn,source,id,prefetch) or {}
    hours_by_day=facts.get('hours_by_day') or {}
    notes_by_day=projection.get('notes_by_day') or {}
    if facts.get('schedule_rows'):
        # Se recalcula con el intérprete actual: las mejoras llegan sin volver a descargar la ficha.
        from src.guia_schedule import schedule_by_day,notes_by_day as _notes
        try:
            hours_by_day=schedule_by_day(facts['schedule_rows'],start,end) or hours_by_day
            notes_by_day=_notes(facts['schedule_rows'],start,end) or notes_by_day
            # El detalle fecha sesiones fuera del periodo del listado: manda el detalle.
            from src.guia_schedule import dated_outside
            extra={k:v for k,v in dated_outside(facts['schedule_rows'],start,end).items() if k>=today().isoformat()}
            if extra:
                hours_by_day={**hours_by_day,**extra}
                start=min(str(start)[:10],min(extra)); end=max(str(end)[:10],max(extra))
        except Exception: pass
    hours_by_day=hours_by_day or projection.get('hours_by_day') or {}
    # La API de la ticketera dice que el evento es otro día (trasladado): esta ficha con la fecha
    # vieja del listado no se publica; la de la fecha nueva sí (no se borra nada).
    moved_to=None
    if source=='venue_eventbrite' and facts.get('api_start_date'):
        # La API de Eventbrite manda sobre el listado: fecha, nombre, resumen y estado.
        if facts['api_start_date']!=str(start)[:10]:
            twin=conn.execute("SELECT 1 FROM source_records r JOIN source_detail_facts f ON f.source=r.source AND f.id=r.id WHERE r.source=? AND r.id<>? AND r.source_url LIKE ? AND substr(r.start_date,1,10)=? AND r.eligibility<>'exclude'",
                              (source,id,'%'+(re.search(r'(\d{9,})',url or '') or [None,'#'])[1]+'%',facts['api_start_date'])).fetchone()
            if twin: moved_to=facts['api_start_date']   # ya hay ficha en la fecha buena: esta no se publica
            else:
                start,end=facts['api_start_date'],facts.get('api_end_date') or facts['api_start_date']
                occurrences=[{**o,'date':start,'time':None} for o in occurrences[:1]]   # la fecha del listado ya no vale
        if facts.get('event_status') in ('canceled','cancelled'): moved_to='cancelled'
        if facts.get('api_name'): title=facts['api_name']
    elif facts.get('date_matches') is False and facts.get('api_start_date') and facts['api_start_date']!=str(start)[:10]:
        moved_to=facts['api_start_date']
    # Aplazado o cancelado según esta fuente u otra del mismo acto (src/event_status.py, 24-10-2026):
    # no se publica como vigente; la ficha y su evidencia se conservan.
    from src import event_status as _event_status
    status_map=getattr(prefetch,'statuses',None) if prefetch is not None else None
    act_status=(status_map if status_map is not None else _event_status.statuses(conn)).get((source,id))
    if act_status and not moved_to: moved_to=act_status['estado']
    # Entradas agotadas según la fuente o una gemela (todas las fechas o las que nombra el aviso).
    sold_map=getattr(prefetch,'sold_out',None) if prefetch is not None else None
    sold=(sold_map if sold_map is not None else _event_status.sold_out(conn)).get((source,id))
    # GuiaBCN's listing never carries prose: its description lives in the
    # archived official page, so the listing must look there too.
    # Sin texto en GuiaBCN: el de la web oficial del acto, con su crédito (src/organizer_text.py).
    if not projection['has_description'] and len((archived_description or '').strip())<80:
        organizer=organizer_description(conn,source,id,prefetch)
        if organizer: archived_description=organizer
    has_description=projection['has_description'] or len((archived_description or '').strip())>=40
    summary=projection['summary'] or (archived_description or '').strip()[:220]
    boiler=is_boilerplate(conn,source,projection.get('summary'))
    if boiler: has_description=False; summary=(archived_description or '').strip()[:220]
    elif has_description and summary and description_problem(conn,source,summary,title) in ('plantilla','igual_al_titulo','codigo_de_maquetador'):
        has_description=False; summary=''   # 27-10-2026; desde el 3-11 tampoco se muestra como resumen en la tarjeta (M2)
    if summary and '[' in summary: summary=clean_description(summary)[:220]
    if source=='venue_eventbrite' and facts.get('api_summary'):
        summary=summary or facts['api_summary'][:220]; has_description=has_description or len(facts['api_summary'])>=40
    # Curso semanal fechado con el día del listado (27-10-2026, Institut français «Atelier théâtre»: «tous les mardis», con
    # fecha el domingo 1-11 porque el listado decía «1 noviembre»). El texto y la fecha se contradicen: no se publica en
    # un día que el propio texto descarta; queda para revisar (nada se borra).
    if not moved_to and str(source).startswith('venue_ia_') and str(start)[:10]==str(end)[:10] and not any(o.get('time') for o in occurrences):
        wd=weekly_day(str(summary or '')+' '+(archived_description or '')[:600])
        d0=parse_date(start)
        named=[i for i,names in enumerate(WEEKDAY_NAMES) if re.search(r'\b(?:'+names+r')\b',clean(title))]
        if wd is not None and d0 and d0.weekday()!=wd and d0.weekday() not in named: moved_to='revision_fecha'
    twin=_register_twin(conn,source,id,prefetch)
    key=source+':'+id
    if prefetch is not None: collapsed_into=prefetch.collapsed.get(key); collapsed_members=prefetch.collapsed_members.get(key,[])
    else:
        groups=_collapse_groups(conn); collapsed_into=groups.get(key); collapsed_members=[m for m,c in groups.items() if c==key]
    # La ficha que queda de un grupo de duplicados es exposición si alguna de las fichas que absorbe lo es (27-10-2026:
    # «Casal Lambda» del MHC, «programa», absorbía las exposiciones de GuiaBCN, Open Data y la Generalitat, y dejaba de
    # salir en Expos). Solo sin pases con hora y de una semana o más: una visita o un taller siguen siendo lo que son.
    if kind in ('program','single') and collapsed_members and not any(o.get('time') for o in occurrences) and not _activity_kind(title,start,end):
        span=(parse_date(end)-parse_date(start)).days if parse_date(start) and parse_date(end) else 0
        if span>=7 and any(_record_kind(conn,m,prefetch)=='exhibition' for m in collapsed_members):
            source_format=source_format or event_format; kind='exhibition'; event_format='exhibition'
    # Una «exposición» en «diferents equipaments de la ciutat», «Barcelona» o «Diversos espais» sin decir que es una
    # exposición es un programa o una conmemoración de ciudad (1-11-2026, auditoría del 6-11: «Any Gaudí», «425 Aniversari
    # dels Gegants del Pi», «Barcelona Capital Europea del Comerç Local», «Setmana de la Ciència»; «Sala Beckett: GOLA» es
    # una obra de teatre). Pasa a programa: sale de Expos y se sigue encontrando. Reversible; nada se borra.
    # Las de la agenda de galerías del Poblenou («Disseny Hub: André Ricard – Disseny en ús») siguen siendo exposiciones
    # si lo de delante de «:» es un espacio de arte; «TNC: …» o «Sala Beckett: …» son obras de teatro.
    from src.venue_prestige import art_space as _art_space
    if kind=='exhibition' and place and all(MULTI_SITE.match(clean(v[0] or '')) for v in place) and not EXHIBIT_TITLE.search(title or '') \
            and not (':' in str(title or '') and _art_space([str(title).split(':',1)[0]])):
        source_format=source_format or event_format; kind='program'; event_format=format_of(kind,title,start,end); kind_reason='programa_de_ciudad'
    # Manda la web oficial: fechas leídas en la página del propio centro (src/official_dates.py), de esta
    # ficha o de cualquiera de sus gemelas. Las de la fuente se conservan en 'official_dates'.
    official_dates=None
    if kind=='exhibition':
        from src.official_dates import official as _official
        table=prefetch.official if prefetch is not None else _official(conn)
        found=[table[tuple(k.split(':',1))] for k in [key,twin or '']+list(collapsed_members) if k and tuple(k.split(':',1)) in table]
        if found:
            counts={}
            for f in found: counts[(f['start'],f['end'])]=counts.get((f['start'],f['end']),0)+1
            best=max(found,key=lambda f:counts[(f['start'],f['end'])])
            if (best['start'],best['end'])!=(str(start)[:10],str(end)[:10]):
                official_dates={**best,'host':re.sub(r'^www\.','',urlsplit(best['url']).netloc),'source_start':str(start)[:10],'source_end':str(end)[:10]}
                start,end=best['start'],best['end']
                occurrences=[o for o in occurrences if start<=o['date']<=end]
                # El horario por día tampoco va más allá (10-11-2026, auditoría M1: «Digues, cosa» de la Fundació Brossa acabó el
                # 16-4-2026 según su web y el horario seguía hasta el 27-6-2027, el fin que da la Generalitat).
                hours_by_day={d:v for d,v in (hours_by_day or {}).items() if start<=d<=end}
    # Página oficial del acto (actos que solo llegan por agregadores): su hora en schema.org manda sobre la
    # del agregador; su precio, más abajo; su texto se añade al de la ficha para la extracción con IA.
    official_page=None
    from src.dedupe import first_party as _first_party
    # También las agendas de sala leídas con IA: su listado no siempre da la hora y la página del acto sí (23-10-2026).
    own_page_fill=source.startswith('venue_ia_')
    if not _first_party(source) or own_page_fill:
        from src.official_dates import pages as _pages
        ptable=prefetch.official_pages if prefetch is not None else _pages(conn)
        for k in [key,twin or '']+list(collapsed_members):
            if k and tuple(k.split(':',1)) in ptable:
                found=ptable[tuple(k.split(':',1))]
                # Funciones de días ya pasados de la página (las «Dates anteriors» de Teatreneu, desde 2024): no dan días
                # ni horas a la ficha (27-10-2026). Siguen guardadas en official_pages.
                _now=today().isoformat()
                found={**found,'times':{d:h for d,h in (found.get('times') or {}).items() if d>=_now},'sessions':{d:h for d,h in (found.get('sessions') or {}).items() if d>=_now}}
                official_page={**found,'host':re.sub(r'^www\.','',urlsplit(found['url']).netloc),'applied':[]}; break
    # Temporada o programa de la sala sin días propios (Poliorama «Gran Gala Flamenco», del 19-10-2021 al
    # 30-12-2026): las funciones fechadas de la página del acto dicen qué días hay función. Solo esos días
    # salen en la agenda; los demás no se presentan como «temporada · confirma el pase» (24-10-2026).
    if own_page_fill and official_page and str(start)[:10]!=str(end)[:10] and not any((hours_by_day or {}).values()):
        page_days={d:h for d,h in (official_page.get('times') or {}).items() if str(start)[:10]<=d<=str(end)[:10]}
        if len(page_days)>=2: hours_by_day=page_days; official_page['applied'].append('funciones')
        # Sin funciones fechadas: el horario semanal que la página del acto escribe bajo «Data:», «Horari:»… («Diumenges,
        # 11.30 h», Disseny Hub, 27-10-2026). Solo la página propia del acto en la web de la sala.
        if not any((hours_by_day or {}).values()):
            from src.guia_schedule import labeled_schedule
            by_label=labeled_schedule(official_page.get('excerpt'),start,end)
            if by_label: hours_by_day=by_label; official_page['applied'].append('horario')
    if official_page and official_page['times']:
        for day,hour in official_page['times'].items():
            same=[o for o in occurrences if o['date']==day]
            if own_page_fill:
                # La sala: solo completa lo que falta (nunca corrige una hora que su listado ya da).
                if not any(o.get('time') for o in same) and str(start)[:10]<=day<=str(end)[:10]:
                    occurrences[:]=[o for o in occurrences if o['date']!=day]+[{'date':day,'time':hour,'evidence_field':'pagina_del_acto','verified':False}]
                    official_page['applied'].append('hora')
            elif len(same)==1 and same[0].get('time')!=hour:
                same[0]['time']=hour; same[0]['evidence_field']='web_oficial'; official_page['applied'].append('hora')
            elif not same and start<=day<=end and str(start)[:10]==str(end)[:10]:
                occurrences.append({'date':day,'time':hour,'evidence_field':'web_oficial','verified':False}); official_page['applied'].append('hora')
    # Pases que la página propia del acto enumera (24-10-2026, Arts Santa Mònica «Tres passis: 12-12.30h /
    # 16-16.30h / 17-17.30h»): si la ficha tiene ese día con una hora que está entre ellos, se añaden los demás.
    page_passes=[]
    if own_page_fill and official_page and official_page.get('sessions'):
        for day,hours in official_page['sessions'].items():
            same=[o for o in occurrences if o['date']==day]
            known={o.get('time') for o in same if o.get('time')}
            if same and known and known<=set(hours) and len(hours)>len(known):
                for hour in hours:
                    if hour not in known: occurrences.append({'date':day,'time':hour,'evidence_field':'pagina_del_acto','verified':False})
                occurrences.sort(key=lambda o:(o['date'],o.get('time') or ''))
                official_page['applied'].append('pases'); page_passes=hours
    # Última hora conocida (23-10-2026, decisión de David): un día que la lectura actual deja sin hora
    # toma la que dio una lectura anterior de esta misma ficha, marcada como tal (src/known_times.py).
    from src import known_times as _kt
    _kt.fill(occurrences, (getattr(prefetch, 'known_times', {}).get((source,id)) if prefetch is not None else _kt.for_record(conn,source,id)) or {}, start, end)
    # Orden de la hora (23-10-2026, David): 1) lo que da la fuente ahora, 2) la página del propio acto,
    # 3) la última hora que dio la fuente, 4) solo si la fuente nunca la dio, la de otra agenda del mismo acto
    # (municipal antes que ticketera o directorio). Marcada «otra_fuente»; en público no se nombra el agregador.
    series_dates=set()
    if collapsed_members:
        from src.dedupe import source_rank as _rank
        # El mismo acto de la misma fuente en una ficha por día (27-10-2026, auditoría conjunta 4.1; src/dedupe.series_pairs):
        # una sola ficha del primer al último día, con cada día y su hora. No se pierde ninguna fecha.
        if str(start)[:10]==str(end)[:10]:
            for member in collapsed_members:
                ms,mi=member.split(':',1)
                if ms!=source: continue
                row=conn.execute('SELECT substr(start_date,1,10),substr(end_date,1,10) FROM source_records WHERE source=? AND id=?',(ms,mi)).fetchone()
                if row and row[0]==row[1]: series_dates.add(row[0])
            if series_dates-{str(start)[:10]}:
                own_day=str(start)[:10]; series_dates.add(own_day)
                if projection.get('schedule_text_time') and not any(o['date']==own_day and o.get('time') for o in occurrences):
                    occurrences[:]=[o for o in occurrences if o['date']!=own_day]+[{'date':own_day,'time':projection['schedule_text_time'],'evidence_field':'horari','verified':False}]
                start,end=min(series_dates),max(series_dates)
                if kind=='single': kind='program'
                source_format=source_format or event_format; event_format=format_of(kind,title,start,end)
                have_days={o['date'] for o in occurrences}
                for d in sorted(series_dates-have_days): occurrences.append({'date':d,'time':None,'evidence_field':'misma_fuente','verified':False})
                occurrences.sort(key=lambda o:(o['date'],o.get('time') or ''))
        def _member_occ(ms,mi):
            if prefetch is not None: return prefetch.occurrences.get((ms,mi),[])
            return [{'date':d,'time':t} for d,t in conn.execute('SELECT local_date,local_time FROM candidate_occurrences WHERE source=? AND id=?',(ms,mi))]
        timed={o['date'] for o in occurrences if o.get('time')}
        days=[str(start)[:10]] if str(start)[:10]==str(end)[:10] else sorted({o['date'] for o in occurrences if not o.get('time')})
        # Temporada sin sesiones propias (obra en cartel, 23-10-2026): las funciones sueltas del mismo acto que otras
        # fuentes publican día a día (con hora) pasan a ser sus días; así sale solo los días que hay función.
        session_days=False; first=False
        if str(start)[:10]!=str(end)[:10] and not occurrences:
            singles=set()
            from src.dedupe import first_party as _first_party
            # La propia sala: sus agendas leídas (venue_*) y las webs propias que se leen aparte (L'Auditori, Lliure, MACBA, CCCB).
            _fp=_first_party  # incluye las webs propias (data_origin.OWN_WEB) desde el 26-10-2026
            for member in collapsed_members:
                ms,mi=member.split(':',1)
                if ms==source: continue
                occ=_member_occ(ms,mi); dates={o['date'] for o in occ}
                # Funciones sueltas y, desde el 24-10-2026, también fines de semana (Generalitat publica cada fin de
                # semana de «Concert per a nadons» con sus pases) y la sala con cada función (L'Auditori, Liceu).
                if 1<=len(dates)<=7 and (max(dates)>min(dates) or len(dates)==1):
                    got={o['date'] for o in occ if o.get('time') and str(start)[:10]<=o['date']<=str(end)[:10]}
                    singles|=got; first=first or (bool(got) and _fp(ms))
            if len(singles)>=3 or (singles and first): days=sorted(singles)
            # Qué días salen en la agenda (24-10-2026):
            #  · si la propia sala publica funciones (Liceu, L'Auditori, Palau, Antic Teatre…), manda la sala: solo los
            #    días con función fechada (de la sala y de las demás fuentes), aunque el agregador dé un periodo más largo
            #    («Miserable»: GuiaBCN del 6-11-2026 al 6-11-2027, el Borràs el 6-11);
            #  · si no, solo cuando las funciones abarcan la temporada (la primera y la última a menos de 3 días de su
            #    inicio y su fin); si no la abarcan, son solo las horas de esos días.
            if days and len(days)==len(singles):
                d0,d1=parse_date(start),parse_date(end); a,b=parse_date(days[0]),parse_date(days[-1])
                session_days=bool(first or (d0 and d1 and a and b and (a-d0).days<=3 and (d1-b).days<=3))
                if first and session_days: start,end=days[0],days[-1]
        for day in days:
            if day in timed: continue
            for member in sorted(collapsed_members, key=lambda m: _rank(m.split(':',1)[0])):
                ms,mi=member.split(':',1)
                if ms==source: continue
                ts=sorted({o['time'] for o in _member_occ(ms,mi) if o['date']==day and o.get('time')})
                # La hora del gemelo que solo está en su horario por días (GuiaBCN, ficha de detalle: «Un Mal Normal»,
                # Tantarantana, 19:30, 27-10-2026). Solo horas sueltas de ese día; un horario de apertura no es un pase.
                if not ts:
                    hb=str((detail_facts(conn,ms,mi,prefetch).get('hours_by_day') or {}).get(day) or '')
                    if re.fullmatch(r'\d{2}:\d{2}(?: · \d{2}:\d{2}){0,3}',hb): ts=hb.split(' · ')
                if ts:
                    occurrences[:]=[o for o in occurrences if o['date']!=day]+[{'date':day,'time':t,'evidence_field':'otra_fuente','verified':False} for t in ts]
                    break
        # Temporada sin funciones ni horario propio (Tantarantana «Evidències evidents de bruixeria», 27-10-2026): el
        # horario por días que publica otra agenda del mismo acto (GuiaBCN, tabla de su ficha), dentro de estas fechas.
        if str(start)[:10]!=str(end)[:10] and not occurrences and not any((hours_by_day or {}).values()) and not projection.get('schedule_text_time') and not schedule_time and not page_schedule_text:
            for member in sorted(collapsed_members, key=lambda m: _rank(m.split(':',1)[0])):
                ms,mi=member.split(':',1)
                if ms==source: continue
                hb={d:h for d,h in (detail_facts(conn,ms,mi,prefetch).get('hours_by_day') or {}).items() if str(start)[:10]<=d<=str(end)[:10]}
                if any(hb.values()): hours_by_day=hb; break
        # Pases de la misma sala en fichas aparte (26-10-2026, David): una película con pases a las 16:00, 18:15 y
        # 20:30 es una sola ficha ese día con todas sus horas; las de las otras fichas de la misma fuente (una página
        # por pase, Espai Texas en Koobin) se suman aquí. Solo días dentro de las fechas de la ficha.
        have={(o['date'],o.get('time')) for o in occurrences}
        for member in collapsed_members:
            ms,mi=member.split(':',1)
            if ms!=source: continue
            for o in _member_occ(ms,mi):
                if o.get('time') and str(start)[:10]<=o['date']<=str(end)[:10] and (o['date'],o['time']) not in have:
                    occurrences[:]=[x for x in occurrences if not (x['date']==o['date'] and not x.get('time'))]
                    occurrences.append({'date':o['date'],'time':o['time'],'evidence_field':'misma_fuente','verified':False}); have.add((o['date'],o['time']))
        occurrences.sort(key=lambda o:(o['date'],o.get('time') or ''))
        # Con funciones de la sala, sus horas mandan también sobre la tabla por días del agregador (Open Data daba
        # «16:00 · 17:15» también los domingos de «Concert per a nadons»; la sala y la Generalitat, 10:00, 11:15, 12:30).
        if session_days and (first or not any((hours_by_day or {}).values())):
            hours_by_day={d:' · '.join(sorted({o['time'] for o in occurrences if o['date']==d and o.get('time')})) for d in days}
    # Two directories often publish different times for the same concert
    # (doors vs. show, or a plain error). When the canonical record is itself a
    # directory, every published time is shown and the reader is told to
    # confirm with the hall; a hall's or the city's own time is never doubted.
    time_conflicts={}
    if prefetch is not None and collapsed_members:
        # Misma fuente, mismo título, mismo día y sala con otra hora (conciertos.club publica cada pase
        # de un Candlelight por separado): son pases de una sola ficha, no horas en conflicto.
        seen_occ={(o['date'],o['time']) for o in occurrences}
        for member in collapsed_members:
            ms,mi=member.split(':',1)
            if ms!=source: continue
            for o in prefetch.occurrences.get((ms,mi),[]):
                if (o['date'],o['time']) not in seen_occ: occurrences.append(dict(o)); seen_occ.add((o['date'],o['time']))
        occurrences.sort(key=lambda o:(o['date'],o['time'] or ''))
        from src.dedupe import source_rank, DIRECTORY_RANK, first_party
        if source_rank(source)>=DIRECTORY_RANK:
            # 28-10-2026 (David): manda la hora de inicio que da la sala u organizador; «23:59» y «00:00» son la misma
            # medianoche; si la discrepancia sigue entre fuentes secundarias, se conserva la incertidumbre (no se elige
            # la más temprana ni por mayoría).
            same=lambda t:'00:00' if t=='23:59' else t
            for date in sorted({o['date'] for o in occurrences}):
                times={same(o['time']) for o in occurrences if o['date']==date and o['time']}
                own=set(times); hall=set()
                for member in collapsed_members:
                    ms,mi=member.split(':',1)
                    if ms==source: continue
                    theirs={same(o['time']) for o in prefetch.occurrences.get((ms,mi),[]) if o['date']==date and o['time']}
                    times|=theirs
                    if first_party(ms): hall|=theirs
                if len(times)>1 and times!=own:
                    if len(hall)==1:
                        h=next(iter(hall))
                        for o in occurrences:
                            if o['date']==date: o['time']=h; o['evidence_field']='sala'
                        continue
                    time_conflicts[date]=sorted(times)
            _seen=set(); occurrences[:]=[o for o in occurrences if not ((o['date'],o['time']) in _seen or _seen.add((o['date'],o['time'])))]
    # La hora no está en la página del propio acto (15-11-2026, auditoría de exactitud: el Liceu daba 18:30 y su página dice
    # 19:30; Santa Mònica, 18:00 y 19:00): si esa página da horas y ninguna es la de la ficha, ese día queda «por confirmar»
    # con las dos. Solo en fichas de un día; la página se lee en src/link_audit.py (sin IA).
    page_hours=getattr(prefetch,'page_hours',{}).get((source,id)) if prefetch is not None else None
    if page_hours and start==end:
        same=lambda t:'00:00' if t=='23:59' else t
        page_set={same(t) for t in page_hours[0]}
        mine={same(o['time']) for o in occurrences if o['date']==str(start)[:10] and o.get('time')}
        _m=lambda t:int(t[:2])*60+int(t[3:5])
        # Puertas y concierto (19:00 / 19:30) no son una contradicción: solo cuenta si ninguna hora de la página está a menos de 45 min.
        near=any(abs(_m(a)-_m(b))<45 for a in mine for b in page_set if re.fullmatch(r'\d{2}:\d{2}',a) and re.fullmatch(r'\d{2}:\d{2}',b))
        if mine and not (mine & page_set) and not near and str(start)[:10] not in time_conflicts:
            time_conflicts[str(start)[:10]]=sorted(mine|set(sorted(page_set)[:3]))
    # Una exposición no tiene una función diaria (1-11-2026, auditoría del 6-11: «Gaudim pintant», Open Data con «19:00»
    # cada día durante 13 meses, salía en la Agenda a las 19:00 todos los días). Una hora suelta repetida más de dos
    # semanas en una exposición es la de la inauguración o un dato de la fuente, no un pase: se aparta (queda guardada).
    hours_dropped=None
    if kind=='exhibition' and isinstance(hours_by_day,dict) and len(hours_by_day)>14 and all(re.fullmatch(r'\d{2}:\d{2}',str(v or '')) for v in hours_by_day.values()):
        hours_dropped=hours_by_day; hours_by_day={}
    events={
        'source':source,'id':id,'key':source+':'+id, 'title':title,'hours_dropped':hours_dropped,
        'source_label':SOURCES.get(source) or projection.get('source_label') or source,'start':start,'end':end,
        'kind':kind,'kind_label':KINDS.get(kind,kind),'kind_reason':kind_reason,'format':event_format,'source_format':source_format,'format_label':FORMATS[event_format],'eligibility':eligibility,
        'category':projection['category'],'district':projection['district'],
        'family_audience':projection['family_audience'],'has_description':has_description,'summary':summary,
        'status':status or 'pending','review_note':note or '', 'review_updated_at':updated,
        'venue_names':[v[0] for v in place if v[0]],
        'coordinates':next(({'lat':v[2],'lon':v[3]} for v in place if v[2] is not None and v[3] is not None),None),
        'occurrences':occurrences,'has_candidate':bool(occurrences),
        'date_precision':'point' if start==end else 'range',
        'evidence_level':evidence_level,
        'published':publication=='approved',
        'media':media,
        # A GuiaBCN row whose register id also exists in the licensed Open
        # Data feed is superseded by it in public listings (same event, same
        # municipal id); the archived row and its history stay untouched.
        'time_conflicts':time_conflicts,
        'hours_by_day':hours_by_day if isinstance(hours_by_day,dict) else {},
        'opening_days':projection.get('opening_days'),
        'notes_by_day':notes_by_day if isinstance(notes_by_day,dict) else {},'moved_to':moved_to,'event_status':act_status,'sold_out':({'texto':sold['texto'],'dias':sold['dias'],'origen':sold['origen']} if sold else None),'ticket_url':projection.get('ticket_url',''),
        'lineup':list(projection.get('lineup') or []),'lineup_times':list(projection.get('lineup_times') or []),'languages':list(projection.get('languages') or []),
        'superseded_by':(twin if source=='guiabcn' else None) or collapsed_into,
        'also_in':([twin] if source=='opendatabcn_agenda' and twin else [])+[m for m in collapsed_members if m!=twin],
    }
    # A record whose source names no district (Generalitat, the halls' own feeds,
    # aggregators) takes the district the municipal feeds give the same venue, or
    # the district of its nearest labelled neighbours when it carries coordinates.
    # La ficha que manda (la web de la sala) a menudo no trae coordenadas: las de otra fuente del mismo acto, que
    # describe el mismo sitio; el distrito sale de ellas más abajo (26-10-2026).
    if not events['coordinates'] and collapsed_members:
        for member in collapsed_members:
            ms,mi=member.split(':',1)
            rows=prefetch.venues.get((ms,mi),[]) if prefetch is not None else conn.execute('SELECT venue,address,lat,lon FROM source_venues WHERE source=? AND id=? ORDER BY seq',(ms,mi)).fetchall()
            got=next(({'lat':v[2],'lon':v[3]} for v in rows if v[2] is not None and v[3] is not None),None)
            if got: events['coordinates']=got; events['coordinates_from']=member; break
    if not events['district'] or not events['coordinates']:
        from src.gazetteer import gazetteer
        district,coords,how=gazetteer(conn).resolve(events['venue_names'],events['coordinates'])
        if district and not events['district']: events['district']=district; events['district_evidence']=how
        if coords and not events['coordinates']: events['coordinates']=coords
    # Sala sin su recinto («Sala 1 Pau Casals»): se antepone el recinto que otras fichas de la misma
    # dirección escriben completo (src/venue_rooms.py). La fuente se conserva en 'venues'.
    # Nombre tal como lo da la fuente: las peticiones a la IA lo usan para que un cambio de
    # presentación (recinto delante de la sala) no invalide lo ya respondido.
    events['source_venue']=next((v[0] for v in place if v[0]),'')
    if place:
        from src.venue_rooms import rooms as _rooms
        room_map=prefetch.rooms if prefetch is not None and getattr(prefetch,'rooms',None) else _rooms(conn)
        events['venue_names']=[room_map.full_name(v[0],v[1]) for v in place if v[0]]
    # Texto de la fuente (para la IA) y lo extraído de él con cita comprobada (src/ai_extract.py).
    events['source_text']='\n\n'.join(x for x in ((projection.get('ai_text') or '').strip(),(archived_description or '').strip()) if x)[:3000]
    if official_page and official_page.get('excerpt'):  # cabe en lo que lee la IA (ai_extract.MAX_TEXT)
        events['source_text']=events['source_text'][:1500]+'\n\n[Web oficial del acto] '+official_page['excerpt'].strip()[:950]
    from src import ai_assist, ai_extract
    ai_data=ai_assist.data_for(conn,source+':'+id,events) or {}
    # Horario de la página de la sala: en líneas (Teatre Lliure: días, pases, días sin función y funciones sueltas)
    # o, desde el 26-10-2026, también en una sola línea con los mismos lectores: «De jueves a sábado a las 19.00 h»,
    # «Divendres 30: 22.30 h Dissabte 31: 21 h» (horario semanal) y «A las 19.30 h» (un único pase). Antes una
    # línea suelta no se leía y la ficha quedaba sin hora aunque la fuente la diera (auditoría 26-10-2026).
    if not any((events.get('hours_by_day') or {}).values()) and page_schedule_text:
        from src.guia_schedule import lines_schedule,weekly_rows,schedule_by_day
        by_line=lines_schedule(page_schedule_text,start,end) if '\n' in page_schedule_text else {}
        if not by_line and str(start)[:10]!=str(end)[:10]:
            rows=weekly_rows(page_schedule_text); by_line=schedule_by_day(rows,start,end) if rows else {}
        if by_line: events['hours_by_day']=by_line
    if not schedule_time and not any((events.get('hours_by_day') or {}).values()):
        schedule_time=single_session(page_schedule_text)
    own_time=any(o.get('time') for o in occurrences) or events.get('hours_by_day') or schedule_time or projection.get('schedule_text_time')
    ai_sessions=[x for x in ai_data.get('sessions') or [] if x.get('time')] if not own_time else []
    if ai_sessions:
        events['occurrences']=[{'date':x['date'],'time':x['time'],'evidence_field':'ia_texto','verified':False} for x in ai_sessions]
        events['has_candidate']=True
    events.update(public_fields(events,projection,requested_day=requested_day,schedule_time=schedule_time))
    if ai_sessions and events.get('time_source')=='candidate_occurrence': events['time_source']='ia_texto'
    # La fuente dice que la hora aún no está fijada: se dice así, no «por confirmar» (20-10-2026).
    if not events.get('time') and not any((events.get('hours_by_day') or {}).values()) and page_schedule_text:
        if re.search(r'\b(?:per determinar|por determinar|a determinar)\b',page_schedule_text,re.I): events['time_label']='Hora por determinar'
        elif re.search(r'\b(?:pr[oó]ximamente|properament)\b',page_schedule_text,re.I): events['time_label']='Horario próximamente'
    events['ai_quotes']={}
    if ai_sessions: events['ai_quotes']['time']=ai_sessions[0]['quote']
    price=ai_data.get('price')
    if price and not events.get('is_free') and not events.get('price_label'):
        events['price_label']=price['label']; events['is_free']=bool(price['free']); events['price_source']='ia_texto'; events['ai_quotes']['price']=price['quote']
    # «Gratis» de la página oficial no tapa un importe que ya da la ficha (24-10-2026).
    paid=bool(re.search(r'\d',str(events.get('price_label') or '')))
    if official_page and official_page.get('price') and not (official_page['free'] and paid):
        if official_page['price']!=events.get('price_label') or bool(official_page['free'])!=bool(events.get('is_free')):
            events['price_label']=None if official_page['free'] else official_page['price']; events['is_free']=bool(official_page['free'])
            events['price_source']='web_oficial'; official_page['applied'].append('precio')
    events['official_page']={'host':official_page['host'],'url':official_page['url'],'applied':sorted(set(official_page['applied']))} if official_page else None
    # De dónde salen los datos (src/data_origin.py): lo mejor entre esta ficha y sus gemelas.
    from src import data_origin
    origins=[data_origin.of_source(source,(events.get('venue_names') or [''])[0])]+[data_origin.of_source(m.split(':',1)[0],'') for m in collapsed_members]
    if official_dates or (official_page and official_page['applied']): origins.append('web_oficial')
    events['data_origin']=data_origin.best(origins)
    if ai_data.get('registration'): events['ai_quotes']['registration']=ai_data['registration']['quote']
    if ai_data.get('place'): events['ai_place']=ai_data['place']
    events['ai_summary']=ai_assist.description_for(conn,source+':'+id,events)  # descripción breve (src/ai_describe.py)
    # Inscripción abierta (te puedes apuntar con el curso empezado): solo si la fuente lo dice; se guarda la cita.
    events['open_enrollment']=open_enrollment(title,events['source_text'],events.get('price_label') or '')
    events['drop_in']=drop_in(title,events['source_text'],' · '.join(str(x) for x in (facts.get('schedule_note'),facts.get('price_text'),events.get('price_label')) if x))
    # Franja de edad: la regla (título o texto) primero; la IA solo si la regla no la ve.
    by_rule=ai_extract.ages_by_rule(title,events['source_text'])
    if by_rule: events.update(age_min=by_rule[0],age_max=by_rule[1],age_evidence=by_rule[2],age_source='fuente')
    elif ai_data.get('ages'): events.update(age_min=ai_data['ages']['min'],age_max=ai_data['ages']['max'],age_evidence=ai_data['ages']['quote'],age_source='ia')
    else: events.update(age_min=None,age_max=None,age_evidence='',age_source='')
    # Clasificación pública (8 categorías + 5 canales, src/taxonomy.py). La categoría anterior se
    # conserva como legacy_category (subtipos y compatibilidad); nada de lo importado se toca.
    from src import taxonomy
    override=taxonomy.overrides(conn).get((source,id))
    # Exposición sin marca familiar de la fuente: valoración automática (src/ai_family.py). Se guarda
    # siempre para el panel; cuenta para el canal solo cuando config/ia.json lo publica.
    from src import ai_family
    events['family_ai']=ai_assist.family_for(conn,source+':'+id,events) if events.get('format')=='exhibition' else None
    basis={**events,'classification_paths':projection.get('classification_paths') or [],'ai_family':ai_data.get('family'),'ai_outdoor':ai_data.get('outdoor'),
           'ai_family_rec':events['family_ai'] if ai_family.public_enabled() else None,
           'hint_format':facts.get('api_format',''),'hint_category':facts.get('api_category',''),'price_note':facts.get('price_text',''),
           'twin_titles':[r[0] for m in collapsed_members[:12] for r in conn.execute('SELECT title FROM source_records WHERE source=? AND id=?',tuple(m.split(':',1)))]}
    ai=ai_assist.category_for(conn,source+':'+id,basis)  # sugerencia de IA vigente (src/ai_assist.py), si la hay
    verdict=taxonomy.classify(basis,override,ai)
    # Ficha canónica sin categoría con gemelas que sí la tienen (15-11-2026, auditoría de completitud: el Festival
    # Culturista no salía porque su web propia, canónica del grupo, no da señales y ocultaba a las otras tres fuentes):
    # toma la categoría que las gemelas tienen confirmada o probable (la de su clasificación vigente), con la evidencia.
    if verdict['category']=='pendiente' and collapsed_members and not (override and override.get('category')):
        from_twins=twin_category(conn,collapsed_members)
        if from_twins:
            verdict={**verdict,'category':from_twins[0],'status':'probable','method':'categoria_gemela','ambiguous':False,
                     'evidence':f"Categoría de {from_twins[1]} ficha(s) gemela(s) del mismo acto: {', '.join(from_twins[2][:3])}. Antes: {verdict['evidence']}"}
    # Formato por la naturaleza del acto (26-10-2026), no por su duración: un acto de la fuente (kind single) que format_of
    # deja en «continuado» es una función si es teatro, música o cine, o si tiene sesiones confirmadas (pases fechados con
    # hora, una hora de inicio de la fuente o una tabla por días con horas que no son de apertura). Las exposiciones y lo
    # abierto sin hora (rutas, espacios) siguen como estaban.
    if event_format=='ongoing' and kind=='single' and verdict['category']!='arte' and (verdict['category'] in ('escena','musica','cine') or has_sessions(events.get('occurrences'),events.get('hours_by_day')) or bool(re.fullmatch(r'\d{2}:\d{2}',str(events.get('time') or '')))):
        events['format'],events['format_label']='one_shot',FORMATS['one_shot']
    # Hora de inicio a secas («19:00», Eventbrite, DICE, GRAF) en una ficha de varios días (26-10-2026): solo consta para
    # el primer día; los demás días van sin hora («por confirmar»), no con la misma hora repetida sin pruebas.
    if events.get('format')=='one_shot' and events.get('time') and str(start)[:10]!=str(end)[:10] and not events.get('occurrences') and not any((events.get('hours_by_day') or {}).values()) \
       and (projection.get('start_clock') or re.fullmatch(r'\d{1,2}:\d{2}(?:–\d{1,2}:\d{2})?',str(page_schedule_text or '').strip())):
        d0,d1=parse_date(str(start)[:10]),parse_date(str(end)[:10])
        if d0 and d1 and (d1-d0).days<=31:
            events['occurrences']=[{'date':(d0+dt.timedelta(days=n)).isoformat(),'time':events['time'] if n==0 else None,'evidence_field':'inicio_de_la_fuente','verified':False} for n in range((d1-d0).days+1)]
    # Fichas largas leídas con IA (src/ai_structure.py, 2-11-2026): formato y categoría de la ficha en su conjunto, solo
    # con sus reglas de aplicación (confianza alta, el título que nombra la actividad manda, la exposición con su cita);
    # lo demás queda como sugerencia para revisar. La corrección editorial manda siempre. Las sesiones con día y hora
    # son actos aparte (fuente venue_ia_sesiones), enlazados a esta ficha por part_of.
    from src import ai_structure
    events['part_of']=projection.get('part_of')
    events['structure_basis']={'format':events.get('format'),'category':verdict['category']}
    events['structure_suggestion']=None
    st=ai_assist.structure_for(conn,source+':'+id,events) if ai_structure.needs(events) else None
    if st:
        try: answer=json.loads(st['answer'])
        except ValueError: answer={}
        editorial=verdict['status']=='editorial' or bool(override and override.get('category'))
        decision=ai_structure.decide(answer,events,verdict.get('rule_status') or verdict['status'],editorial)
        if decision['format']:
            events['format'],events['format_label']=decision['format'],FORMATS[decision['format']]; events['format_evidence']=answer.get('format_quote') or ''
            # Una exposición lo es también en su tipo (filas, pestaña «Exposiciones», etiqueta de la hora).
            if decision['format']=='exhibition':
                events['kind'],events['kind_label']='exhibition',KINDS.get('exhibition','exhibition')
                if events.get('time_label') in ('Varios días','Hora no indicada'): events['time_label']='Exposición'
            elif events.get('kind')=='exhibition': events['kind'],events['kind_label']='program',KINDS.get('program','program')
        if decision['category']:
            verdict={**verdict,'category':decision['category'],'status':'ia','method':'ia_estructura','ambiguous':False,
                     'evidence':f"IA ({st['model']}, estructura, confianza {answer.get('confidence')}): {answer.get('reason','')} Cita: «{answer.get('format_quote','')}». Antes: {verdict['evidence']}"}
        if decision['suggested']:
            events['structure_suggestion']={**decision['suggested'],'confidence':answer.get('confidence'),'reason':answer.get('reason','')}
            if decision['suggested'].get('category') and not verdict.get('ai_disagrees'):
                verdict={**verdict,'ai_disagrees':f"{decision['suggested']['category']} (estructura, {answer.get('confidence')}): {answer.get('reason','')}"}
    events['legacy_category']=events.get('public_category')
    events.update({'public_category':verdict['category'],'category_status':verdict['status'],'category_method':verdict['method'],
                   'category_evidence':verdict['evidence'],'category_ambiguous':verdict['ambiguous'],
                   'rule_status':verdict['rule_status'],'rule_ambiguous':verdict['rule_ambiguous'],'ai_disagrees':verdict.get('ai_disagrees','')})
    # Título que se muestra, limpio (src/titles.py, 24-10-2026); el de la fuente queda en source_title.
    from src.titles import display_title
    events['source_title']=events['title']; events['title']=display_title(events['title'],verdict['category'])
    from src.titles import is_promo
    events['is_promo']=is_promo(events['source_title'])  # reclamo de venta en el título (28-10-2026): no se destaca
    chans=taxonomy.channels(basis,verdict['category'],override)
    events['channels']=sorted(chans); events['channel_evidence']=chans
    events['series']=taxonomy.series_of(events['title'])
    # Festival o evento paraguas (src/festivals.py): la ficha dice de cuál forma parte y, en la lista, las
    # actividades del mismo festival se agrupan como una serie.
    from src.festivals import for_conn as _festivals
    raw_fest=projection.get('x_festival')   # la lista no lee el JSON archivado: va en la proyección (28-10-2026)
    if not raw_fest and '"x_festival"' in (raw_text or ''):
        try: raw_fest=(json.loads(raw_text).get('item') or {}).get('x_festival')
        except ValueError: raw_fest=None
    fest=_festivals(conn).of(title,raw_fest,venue=(place[0][0] if place and place[0][0] else ''),start=str(start or '')[:10],end=str(end or '')[:10])
    events['festival']=fest
    # Filtro «Festivales y fiestas» (25-10-2026): el festival o fiesta y todos sus actos, con el criterio de
    # src/festivals.py; la palabra «festival» sola ya no basta (talleres «per a festes», «Budapest Festival Orchestra»…).
    chans=set(events.get('channels') or [])
    if fest: chans.add('festivales')
    elif 'festivales' in chans and not (events.get('format')=='festival' and str(start)[:10]!=str(end)[:10]): chans.discard('festivales')
    events['channels']=sorted(chans)
    # «Público familiar» igual que el canal «En familia» (3-11-2026, auditoría M3/P9): había fichas en el canal con
    # family_audience falso (taller de l'Institut français, Pica Pica) y al revés. La marca de la fuente queda aparte.
    fam='familia' in chans
    if bool(events.get('family_audience'))!=fam: events['family_audience_source']=bool(events.get('family_audience')); events['family_audience']=fam
    # Festival con abono: su programa (actos sin ficha propia) va en la ficha del festival y en lo que mira el buscador.
    events['program']=_festivals(conn).programs.get(fest['slug'],[]) if fest and fest.get('umbrella') else []
    # Hora puesta a mano (config/horarios_festivales.json): manda y no la toca ninguna actualización.
    from src.festivals import manual_hours as _manual
    events['manual_hours']=_manual().get(source+':'+id) or {}
    # Enlace al programa oficial que encontró el buscador de programas (src/festival_finder.py).
    if fest and fest.get('umbrella'):
        try:
            row=conn.execute('SELECT web,program_url FROM festival_programs WHERE slug=?',(fest['slug'],)).fetchone()
        except sqlite3.DatabaseError: row=None
        have={l.get('url') for l in events.get('links') or []}
        for label,url in (('Programa oficial',row[1]),('Web del festival',row[0])) if row else ():
            if url and url not in have: events.setdefault('links',[]).append({'label':label,'url':url}); have.add(url)
    # La ficha general del festival va en el mismo grupo que sus actividades (la primera del desplegable, 24-10-2026).
    if fest: events['series']='festival:'+fest['slug']
    # Inauguración o clausura de una exposición (src/milestones.py): por la dirección o el título, con su motivo.
    from src.milestones import milestone_of as _milestone
    events['milestone']=_milestone(title,url,verdict['category'],events.get('start'),events.get('end'))
    # Anuncio de una ticketera que la agenda propia de la sala no recoge (src/dedupe.unconfirmed_by_venue).
    events['official_dates']=official_dates
    events['venue_unconfirmed']=venue_unconfirmed(conn,prefetch.collapsed if prefetch is not None else _collapse_groups(conn)).get(source+':'+id,'')
    # Precio del detalle oficial (GuiaBCN «Entrada Gratuïta»): gratis solo si lo dice y no da ningún importe.
    detail_price=str(facts.get('price_text') or '')
    if not events.get('is_free') and detail_price and is_free(detail_price,'') and not re.search(r'\d\s*(?:€|eur)',detail_price,re.I):
        events['is_free']=True
    # El precio de la ficha de detalle de la propia fuente (1-11-2026, auditoría del 6-11: 62 de 99 fichas de la Agenda sin
    # precio lo tenían aquí, sobre todo GuiaBCN: «Entrada general: 19 € · Entrada reduïda: 16 €»). Tal cual lo publica la
    # fuente, sin las condiciones de acceso (split_price) y solo si da un importe (reliable_price); nada se calcula.
    if not events.get('price_label') and not events.get('is_free') and detail_price and PRICE_AMOUNT.search(detail_price):
        label=reliable_price(split_price(detail_price)[0])
        if label: events['price_label']=label; events['price_source']=events.get('price_source') or 'ficha_fuente'
    # How many independent sources carry this record (twins collapsed into it).
    events['confirmations']=1+len(events['also_in'])
    if source=='web_teatre_lliure' and events.get('organizers'):
        from src.web_agendas import lliure_room
        events['organizers']=list(dict.fromkeys('Teatre Lliure' if lliure_room(o)[1] else o for o in events['organizers']))
    if events.get('price_label') and not reliable_price(events['price_label']):
        events['price_unreliable']=events['price_label']; events['price_label']=None   # se guarda lo que decía la fuente
    elif events.get('price_label'): events['price_label']=reliable_price(events['price_label'])
    policy=presentation_of(source)
    if policy=='venue_link_only': apply_venue_link_policy(events)
    if detail:
        if raw is None: raw=json.loads(raw_text)
        price,free=source_price(raw,source)
        archived_description,schedule_time,schedule_text,archived_links=enrichment(conn,source,id,prefetch)
        organizer_credit=''
        if len((archived_description or '').strip())<80 and not source_description(raw,source):
            organizer=organizer_description(conn,source,id,prefetch)
            if organizer: archived_description,organizer_credit=organizer,('la web de la sala' if source.startswith('venue_ia_') else 'la web del organizador')
        # Descripción recortada por la fuente («…», Dice): la entera de su propia página, si se ha leído (src/organizer_text.py,
        # safe_candidates, 14-11-2026). Es de la misma fuente: no lleva otro crédito. La recortada queda en description_short.
        full_description=''; cut_description=source_description(raw,source) or ''
        if re.search(r'(\.\.\.|…)\s*$',cut_description):
            whole=organizer_description(conn,source,id,prefetch)
            if whole and len(whole)>len(cut_description.strip())+40: full_description=whole
        archived_facts=detail_facts(conn,source,id,prefetch)
        opendata_facts=(_opendata_schedule(raw)['facts'] if raw.get('timetable') else opendata_normalized(raw)) if source=='opendatabcn_agenda' else {}
        links=source_links(raw,source,url)
        if source=='guiabcn':  # menú del Ajuntament archivado antes del 18-10-2026
            archived_links=[l for l in archived_links if not (isinstance(l,str) and __import__('urllib.parse',fromlist=['urlsplit']).urlsplit(l).netloc.endswith('barcelona.cat'))]
        for link in archived_links:
            if isinstance(link,str): links.append({'label':'Enlace detectado en la fuente','url':link,'verified':False})
            elif isinstance(link,dict) and str(link.get('url','')).startswith(('https://','http://')):
                links.append({'label':str(link.get('label') or 'Web del evento'),'url':link['url'],'verified':False})
        seen=set(); links=[link for link in links if not (link['url'] in seen or seen.add(link['url']))]
        # Con la tabla de horario del dataset, manda ella (filas emparejadas); lo archivado de la
        # página antigua solo leía la primera fila.
        od_table=source=='opendatabcn_agenda' and bool(raw.get('timetable'))
        sched_days=opendata_facts.get('schedule_days','') if od_table else archived_facts.get('schedule_days') or (opendata_facts.get('schedule_days','') if source=='opendatabcn_agenda' else '')
        sched_note=opendata_facts.get('schedule_note','') if od_table else archived_facts.get('schedule_note') or (opendata_facts.get('schedule_note','') if source=='opendatabcn_agenda' else '')
        space=((raw.get('item') or {}).get('space_opening') or {}) if source=='web_graf' else {}
        # Horario del espacio solo para exposiciones (4-11-2026, David): en un simposio o un concierto confunde. Sin nombrar
        # a GRAF: la fuente no se cita en la ficha.
        if space.get('opening') and not sched_note and (events.get('kind') or kind)=='exhibition':
            sched_note='Horario del espacio: '+' · '.join(space['opening'].splitlines())
        events.update({
            'description':full_description or ('' if boiler else source_description(raw,source)) or archived_description,
            **({'description_short':cut_description} if full_description else {}),
            **({'description_credit':organizer_credit} if organizer_credit else {}),
            'editorial_summary':editorial_summary(events,price_text=price or archived_facts.get('price_text',''),organizers=[r[0] for r in conn.execute('SELECT name FROM source_organizers WHERE source=? AND id=? ORDER BY seq',(source,id))] or ([archived_facts['organizer']] if archived_facts.get('organizer') else []),schedule_days=sched_days,registration=_registration(archived_facts,raw,source)),
            'time_text':(' · '.join(page_passes) if page_passes else '') or (opendata_facts.get('schedule_hours') if od_table else '') or schedule_text or archived_facts.get('schedule_hours') or source_time(raw,source),
            'schedule_days':sched_days,
            # Las condiciones que venían pegadas al precio pasan a las notas del horario (sin repetir).
            'schedule_note':' · '.join(dict.fromkeys(source_notices(raw,source)+[x for x in sched_note.split(' · ') if x]+[n for n in split_price(price or archived_facts.get('price_text',''))[1] if n.rstrip('.').lower() not in sched_note.lower()])),
            'registration_required':_registration(archived_facts,raw,source),
            'price_text':split_price(price or archived_facts.get('price_text',''))[0],'source_free_label':free,
            'price_status':'unknown' if not (price or archived_facts.get('price_text') or free) else 'source_claim_unverified',
            'venues':[{'name':v[0], 'address':v[1], 'lat':v[2],'lon':v[3]} for v in place] or ([{'name':archived_facts.get('venue',''), 'address':archived_facts.get('address',''), **archived_facts.get('coordinates',{})}] if archived_facts.get('venue') else []),
            # La plataforma no es quien organiza («Eventbrite», «DICE»): fuera también aquí, no solo en la ficha pública.
            'organizers':[o for o in ([r[0] for r in conn.execute('SELECT name FROM source_organizers WHERE source=? AND id=? ORDER BY seq',(source,id))] or ([archived_facts['organizer']] if archived_facts.get('organizer') else [])) if clean(o) not in PLATFORMS],
            'alerts':[r[0] for r in conn.execute('SELECT issue FROM review_flags WHERE source=? AND id=? ORDER BY issue',(source,id))],
            'links':links,
            'raw_sha256':conn.execute('SELECT raw_sha256 FROM source_records WHERE source=? AND id=?',(source,id)).fetchone()[0],
            'evidence':{'level':evidence_level,'date_is_verified':False,'schedule_is_verified':False,'rights_for_media_verified':False},
            'verified_fields':[{'field':r[0],'value':json.loads(r[1]),'evidence_url':r[2],'checked_on':r[3],'note':r[4],'updated_at':r[5]} for r in conn.execute('SELECT field_name,value_json,evidence_url,checked_on,note,updated_at FROM field_verifications WHERE source=? AND id=? ORDER BY field_name',(source,id))],
            'publication_status':publication,
            'source_taxonomy':{'guiabcn_activity_codes':guiabcn_codes(raw)} if source=='guiabcn' else {},
            'possible_duplicates':_possible_duplicates(conn,source,id),
        })
        if source=='web_teatre_lliure' and events.get('organizers'):
            from src.web_agendas import lliure_room
            events['organizers']=list(dict.fromkeys('Teatre Lliure' if lliure_room(o)[1] else o for o in events['organizers']))
        if events.get('price_text'):
            ok=reliable_price(events['price_text'])
            if not ok: events['price_unreliable']=events['price_text']
            events['price_text']=ok or ''
        # Horas que no cuadran con el texto de horario de la ficha (27-10-2026, auditoría conjunta A2/B-P6b): «Trencanous-
        # jazz» (texto «Dissabte 7: 11 h», hora prestada 10:00), «Tadeo Jones» (pases 12:30 de la página, texto 16:30 y
        # 19:00), «¡Acojonado!» (21:30 frente a «19.30 h»). No se elige por mayoría ni se da por buena la hora
        # estructurada: ese día queda «por confirmar» con las horas publicadas y el enlace a la fuente. Solo horas que
        # no son de la propia fuente de la ficha (prestadas, de la página del acto o de una lectura anterior).
        second={o['date'] for o in events.get('occurrences') or [] if o.get('time') and o.get('evidence_field') in ('otra_fuente','pagina_del_acto','ultima_hora_conocida','web_oficial')}
        if second and events.get('time_text'):
            told=own_text_hours(events['time_text'],start,end)
            for date in sorted(second):
                mine={h for h in str(told.get(date) or told.get('*') or '').split(' · ') if re.fullmatch(r'\d{2}:\d{2}',h)}
                theirs={o['time'] for o in events['occurrences'] if o['date']==date and o.get('time')}
                if mine and not mine<=theirs: events.setdefault('time_conflicts',{})[date]=sorted(mine|theirs)
        # Texto completo de la página del acto en la web de la sala (src/venue_text.py, 25-10-2026): cuando es más
        # largo que lo que da la programación (una línea, una meta recortada). El de la fuente queda en el registro.
        from src.venue_text import text_for as _venue_text
        full=_venue_text(conn,source,id)
        if full and listing_url(full.get('url')): full=None   # leída de una lista o portada: no es del acto (3-11-2026, M2/P4)
        if full and len(full['text'])>len((events.get('description') or '').strip()):
            events['description_short']=events.get('description') or ''
            events['description']=full['text']; events['description_scope']='sala'; events['description_url']=full['url']
        if events.get('description'):
            events['description']=clean_description(events['description'])
            problem=description_problem(conn,source,events['description'],title)
            if problem:
                events['description_discarded']={'motivo':problem,'texto':events['description'][:400],'credito':events.get('description_credit') or ''}
                events['description']=''; events.pop('description_credit',None); events.pop('description_scope',None)
        if policy=='venue_link_only': apply_venue_link_policy(events,detail=True,source_url=url)
        else: borrow_from_twins(conn,events)
        # Enlace de la fuente que es una lista o la portada, no la página del acto (auditoría del 3-11-2026, P4): se
        # deja (es lo único que hay) pero se marca, y no se lee texto de él (src/venue_text.py, src/organizer_text.py).
        if policy!='venue_link_only' and listing_url(url): events['url_generic']=True
    return events


LISTING_SLUGS={'agenda','agenda-cultural','cartelera','cartellera','programacio','programacion','programa','programme','program','events','eventos',
               'esdeveniments','activitats','actividades','activities','calendari','calendario','calendar','concerts','concert','conciertos',
               'concierto','espectacles','espectaculos','shows','index','index.php','inici','inicio','home','es','ca','en','tickets','entradas'}


def listing_url(url):
    """True si el enlace es la portada o una página de lista («/concert», «index?pag=cartelera», «/agenda»), no la de un acto."""
    from urllib.parse import urlsplit,parse_qs
    try: parts=urlsplit(str(url or '').strip())
    except ValueError: return False
    if parts.scheme not in ('http','https') or not parts.netloc: return False
    segs=[x for x in parts.path.lower().split('/') if x]
    query=parse_qs(parts.query)
    if any(str(v[0]).lower() in LISTING_SLUGS for k,v in query.items() if k.lower() in ('pag','page','seccion','section','p')): return True
    if parts.query: return False   # «?p=123», «?occurrence=…»: la página de un acto
    return all(x in LISTING_SLUGS for x in segs)


def initialize(conn):
    conn.execute('PRAGMA foreign_keys=ON')
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS editorial_reviews (
       source TEXT NOT NULL, id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
       note TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
       PRIMARY KEY(source,id),FOREIGN KEY(source,id) REFERENCES source_records(source,id)
    );
    CREATE TABLE IF NOT EXISTS editorial_review_log (
       seq INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,id TEXT NOT NULL,
       old_status TEXT, new_status TEXT NOT NULL, old_note TEXT, new_note TEXT,
       changed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS field_verifications (
       source TEXT NOT NULL, id TEXT NOT NULL, field_name TEXT NOT NULL, value_json TEXT NOT NULL,
       evidence_url TEXT NOT NULL, checked_on TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
       PRIMARY KEY(source,id,field_name), FOREIGN KEY(source,id) REFERENCES source_records(source,id)
    );
    CREATE TABLE IF NOT EXISTS field_verification_log (
       seq INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, id TEXT NOT NULL, field_name TEXT NOT NULL,
       old_value_json TEXT, new_value_json TEXT NOT NULL, evidence_url TEXT NOT NULL, checked_on TEXT NOT NULL, changed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS publication_decisions (
       source TEXT NOT NULL, id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', note TEXT NOT NULL DEFAULT '', decided_at TEXT NOT NULL,
       PRIMARY KEY(source,id), FOREIGN KEY(source,id) REFERENCES source_records(source,id)
    );
    CREATE TABLE IF NOT EXISTS media_assets (
       asset_id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, id TEXT NOT NULL, original_url TEXT NOT NULL,
       alt_text TEXT NOT NULL DEFAULT '', credit TEXT NOT NULL DEFAULT '', rights_status TEXT NOT NULL DEFAULT 'unknown',
       sha256 TEXT, local_path TEXT, UNIQUE(source,id,original_url), FOREIGN KEY(source,id) REFERENCES source_records(source,id)
    );
    CREATE TABLE IF NOT EXISTS curated_picks (
       source TEXT NOT NULL, id TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0,
       week_start TEXT NOT NULL, created_at TEXT NOT NULL,
       PRIMARY KEY(source,id,week_start), FOREIGN KEY(source,id) REFERENCES source_records(source,id)
    );
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS match_candidates_b ON match_candidates(b)') if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='match_candidates'").fetchone() else None
    columns={r[1] for r in conn.execute('PRAGMA table_info(media_assets)')}
    if 'content_type' not in columns: conn.execute('ALTER TABLE media_assets ADD COLUMN content_type TEXT')
    if 'download_failed_at' not in columns: conn.execute('ALTER TABLE media_assets ADD COLUMN download_failed_at TEXT')
    if 'download_error' not in columns: conn.execute('ALTER TABLE media_assets ADD COLUMN download_error TEXT')


def connect(db):
    # A reader must never wait behind the engine's commits: WAL lets the web
    # server read while a sync writes, and busy_timeout covers the rest.
    conn=sqlite3.connect(str(db),timeout=10)
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA busy_timeout=10000')
    return conn


def _database_fingerprint(conn):
    """Cheap change detector: file path, size and mtime of the main database
    (and its WAL when present). Every commit from the engine or the local
    console touches the file, so the listing cache is invalidated safely."""
    parts=[]
    for _,name,path in conn.execute('PRAGMA database_list'):
        if name!='main' or not path: return None
        for candidate in (path,path+'-wal'):
            try:
                st=os.stat(candidate); parts.append((candidate,st.st_size,st.st_mtime_ns))
            except OSError: parts.append((candidate,0,0))
    return tuple(parts) or None


_LISTING_CACHE={'fingerprint':None,'events':[],'built_at':0.0}
_LISTING_LOCK=threading.Lock()
# The engine commits every few seconds while enriching; rebuilding the listing
# on each commit would make every click pay the full cost. A listing up to this
# many seconds old is served while the file keeps changing.
REBUILD_MIN_INTERVAL_SECONDS=20.0


def build_events(conn):
    prefetch=Prefetch(conn)
    initialize_projections(conn)
    rows=conn.execute('''SELECT r.source,r.id,r.title,r.start_date,r.end_date,r.kind,r.eligibility,
               r.evidence_level,r.source_url,r.raw_sha256, e.status,e.note,e.updated_at, p.raw_sha256, p.projection_json
               FROM source_records r LEFT JOIN editorial_reviews e ON e.source=r.source AND e.id=r.id
               LEFT JOIN listing_projections p ON p.source=r.source AND p.id=r.id''').fetchall()
    events=[]; fresh=[]
    for row in rows:
        source,id,title,start,end,kind,eligibility,evidence_level,url,raw_sha,status,note,updated,proj_sha,proj_json=row
        projection=None
        if proj_json and proj_sha==raw_sha:
            try: projection=json.loads(proj_json)
            except (TypeError,json.JSONDecodeError): projection=None
            if projection is not None and projection.get('v')!=PROJECTION_VERSION: projection=None
        if projection is None:
            raw_text=conn.execute('SELECT raw_json FROM source_records WHERE source=? AND id=?',(source,id)).fetchone()[0]
            try: raw=json.loads(raw_text)
            except (TypeError,json.JSONDecodeError): raw={}
            projection=project_raw(source,id,title,start,end,kind,url,raw)
            fresh.append((source,id,raw_sha or '',json.dumps(projection,ensure_ascii=False)))
        events.append(row_to_event(conn,(source,id,title,start,end,kind,eligibility,evidence_level,url,None,status,note,updated),prefetch=prefetch,projection=projection))
    merge_lineups(events)
    if fresh:
        # Persist in small batches so a concurrent engine run only delays, never
        # blocks, the write; what cannot be written is recomputed next time.
        try:
            conn.execute('PRAGMA busy_timeout=10000')
            for start in range(0,len(fresh),500):
                with conn:
                    conn.executemany('INSERT OR REPLACE INTO listing_projections(source,id,raw_sha256,projection_json) VALUES(?,?,?,?)',fresh[start:start+500])
        except sqlite3.OperationalError as err:
            print('Aviso: proyecciones del listado no guardadas (base ocupada):',err)
    return events


def merge_lineups(events):
    """El cartel de una ficha agrupada reúne el de todas las fuentes del mismo
    acto (p. ej. el festival en GuiaBCN + DICE): se busca y se enseña en la canónica."""
    index={e['key']:e for e in events}
    for e in events:
        target=index.get(e.get('superseded_by') or '')
        if not target or target is e or not (e.get('lineup') or e.get('lineup_times')): continue
        known={clean(n) for n in target.get('lineup') or []}
        target['lineup']=list(target.get('lineup') or [])+[n for n in e.get('lineup') or [] if clean(n) not in known]
        if e.get('lineup_times') and not target.get('lineup_times'): target['lineup_times']=list(e['lineup_times'])


def _database_path(conn):
    for _,name,path in conn.execute('PRAGMA database_list'):
        if name=='main': return path or None
    return None


_REBUILD_STATE={'running':False}


def _rebuild_in_background(path):
    """Stale-while-revalidate: a request never waits for a rebuild once a
    listing exists. The engine's commits only schedule a refresh."""
    def worker():
        try:
            conn=connect(path)
            try:
                fingerprint=_database_fingerprint(conn)
                events=build_events(conn)
                with _LISTING_LOCK:
                    _LISTING_CACHE.update(fingerprint=fingerprint,events=events,built_at=time.monotonic())
            finally: conn.close()
        except Exception as err:
            print('Aviso: no se pudo refrescar el listado en segundo plano:',repr(err))
        finally:
            with _LISTING_LOCK: _REBUILD_STATE['running']=False
    threading.Thread(target=worker,name='loagendo-listing-refresh',daemon=True).start()


def all_events(conn):
    """Listing projection of every record. Built in bulk and cached per
    database fingerprint; callers receive shallow copies so per-request
    adjustments (times for a day, featured scores) never leak between
    requests. When the file changed, the cached listing is served and a
    background refresh is scheduled (at most one at a time, and not more
    often than REBUILD_MIN_INTERVAL_SECONDS)."""
    fingerprint=_database_fingerprint(conn)
    now=time.monotonic()
    with _LISTING_LOCK:
        cached=_LISTING_CACHE['fingerprint'] is not None and fingerprint is not None
        if cached:
            events=_LISTING_CACHE['events']
            stale=_LISTING_CACHE['fingerprint']!=fingerprint and now-_LISTING_CACHE['built_at']>=REBUILD_MIN_INTERVAL_SECONDS
            path=_database_path(conn)
            if stale and not _REBUILD_STATE['running'] and path and path!=':memory:':
                _REBUILD_STATE['running']=True
                _rebuild_in_background(path)
        else:
            events=build_events(conn)
            if fingerprint is not None: _LISTING_CACHE.update(fingerprint=fingerprint,events=events,built_at=now)
    return [dict(e) for e in events]


def invalidate_cache():
    with _LISTING_LOCK: _LISTING_CACHE.update(fingerprint=None,events=[],built_at=0.0)


def _reverse_date(value):
    """Sort key that puts the most recent ISO date first."""
    return ''.join(chr(0x7f-ord(c)) for c in str(value))


def event_hours(value):
    """Return every whole-hour start found in a source schedule.

    Schedules can contain more than one session (for example, 10:00 and
    18:30). Keeping each time lets the public hour range include the event if
    at least one advertised session falls inside it.
    """
    return [int(hour) for hour in re.findall(r'\b([01]\d|2[0-3]):[0-5]\d\b', str(value or ''))]


MAX_RANGE_DAYS=365  # one year: the public horizon (7-12-2026, David; antes 183)
STARTED_GRACE_DAYS=7  # a course that began within a week is still listed as joinable


def hidden_public_sources(registry_path=Path(__file__).resolve().parents[1]/'docs'/'source_registry.json'):
    """Sources retired from the public site (``public_listing: false`` in the
    registry). Their archived rows, history and admin visibility stay intact."""
    try: registry=json.loads(Path(registry_path).read_text(encoding='utf-8'))
    except (OSError,json.JSONDecodeError): return frozenset()
    return frozenset(source for source,entry in registry.items() if isinstance(entry,dict) and entry.get('public_listing') is False)


HIDDEN_PUBLIC_SOURCES=hidden_public_sources()


def public_presentations(registry_path=Path(__file__).resolve().parents[1]/'docs'/'source_registry.json'):
    """Per-source presentation policy from the registry. ``venue_link_only``:
    the public card links to the hall's own website (config/venues.json) and
    to a ticket seller, never to the listing it was discovered on, and carries
    no third-party text or image. Provenance stays complete in the archive."""
    try: registry=json.loads(Path(registry_path).read_text(encoding='utf-8'))
    except (OSError,json.JSONDecodeError): return {}
    return {source:entry['public_presentation'] for source,entry in registry.items() if isinstance(entry,dict) and entry.get('public_presentation')}


PUBLIC_PRESENTATION=public_presentations()
VENUE_LINK_LABEL='Programación de salas'


def presentation_of(source):
    if source=='venue_ia_sesiones': return None   # sesión sacada del texto de su ficha madre (fuente pública): se presenta como ella
    if source in PUBLIC_PRESENTATION: return PUBLIC_PRESENTATION[source]
    if source.startswith('venue_'):
        from src.venue_directory import venue_type
        kind=venue_type(source[6:])
        return PUBLIC_PRESENTATION.get('aggregator_*' if kind=='aggregator' else 'ticketing_*' if kind=='ticketing' else 'venue_*')
    return None


def _host(url):
    try: return (urlsplit(url).netloc or '').lower().removeprefix('www.')
    except ValueError: return ''


def apply_venue_link_policy(event, detail=False, source_url=''):
    """Rewrite a discovered concert for the public: link to the hall, neutral
    source label, no third-party media, prose or links back to the listing."""
    from src.venue_directory import site_for
    site=next((s for s in (site_for(name) for name in event.get('venue_names',[])) if s),None)
    if not event.get('provenance_url'): event['provenance_url']=source_url or event.get('url') or ''
    # Sin web de la sala conocida: las entradas en la ticketera (nunca el directorio).
    ticket='' if site else next((l['url'] for l in event.get('links',[]) if l.get('label')=='Entradas' and _host(l.get('url',''))!=_host(event['provenance_url'])),'') or event.get('ticket_url','')
    event['url']=site['url'] if site else ticket
    event['link_label']='Web de la sala' if site else ('Entradas' if ticket else '')
    event['source_label']=VENUE_LINK_LABEL
    event['media']=[]
    event['presentation']='venue_link_only'
    if detail:
        listing_host=_host(event['provenance_url'])
        event['description']=''
        links=[l for l in event.get('links',[]) if l.get('label')!='Página de la fuente' and _host(l.get('url',''))!=listing_host and 'Enlace detectado' not in l.get('label','')]
        if site: links.insert(0,{'label':'Web de la sala','url':site['url'],'verified':False})
        event['links']=links
    return event


ONLINE_VENUE=re.compile(r'^\s*(?:on[- ]?line|en l[ií]nia|en l[ií]nea|virtual|internet|streaming)\s*$',re.I)


# Fuera de Barcelona (1-11-2026, auditoría del 6-11: «LA OBC en Madrid», de L'Auditori, en el «Auditorio Nacional de Música
# de Madrid»; Songkick en «Cafè del Teatre de l'Escorxador de Lleida»): el lugar nombra otra ciudad al final o sus
# coordenadas caen lejos de la ciudad. Las coordenadas absurdas (cerca de 0,0) no cuentan. Nada se borra.
OTHER_CITY=re.compile(r"\b(?:madrid|lleida|girona|tarragona|valencia|sevilla|bilbao|zaragoza|saragossa|reus|sabadell|terrassa|badalona|"
                      r"hospitalet(?: de llobregat)?|granollers|mataro|vic|manresa|figueres|sitges|vilanova i la geltru|cornella(?: de llobregat)?|"
                      r"sant cugat(?: del valles)?|paris|london|londres|lisboa|porto|palma|andorra)\s*$")


STREETISH=re.compile(r"\b(?:carrer|carrers|calle|placa|plaza|avinguda|avenida|passeig|paseo|superilla|cruilla|rambla|travessera|ronda)\b")


def outside_city(event):
    """Las coordenadas mandan: dentro de la ciudad, es Barcelona («Cinemes Girona», «Casa Figueres»). Sin coordenadas, el
    lugar es una ciudad («Granollers») o termina en «de <ciudad>» («Auditori de Girona»), y no es una calle («… de Saragossa»)."""
    c=event.get('coordinates') or {}
    try: lat,lon=float(c.get('lat')),float(c.get('lon'))
    except (TypeError,ValueError): lat=lon=None
    if lat is not None and 40.0<lat<43.5 and -1.0<lon<3.5: return not (41.30<lat<41.48 and 2.04<lon<2.25)
    for v in event.get('venue_names') or []:
        name=clean(v or '')
        if STREETISH.search(name): continue
        m=OTHER_CITY.search(name)
        if m and (m.start()==0 or name[:m.start()].endswith('de ')): return True
    return False


def is_public(event):
    """What the public site may show: not excluded by the source or the editors,
    not collapsed into a canonical twin, and not from a retired source."""
    # Una agenda de Barcelona: lo que solo pasa en línea («On-line») no se publica.
    online=bool(event.get('venue_names')) and all(ONLINE_VENUE.match(v or '') for v in event['venue_names'])
    # Sin categoría fiable (taxonomía de 8) el registro espera revisión editorial; los excluidos por
    # regla editorial (servicios, ocio social) tampoco salen. Ninguno se borra.
    pending=event.get('public_category') in ('pendiente','excluida')  # pendiente de revisión o fuera de la agenda
    return not (event['eligibility']=='exclude' or event['status']=='excluded' or event.get('superseded_by') or event.get('moved_to') or online or pending or event['source'] in HIDDEN_PUBLIC_SOURCES or outside_city(event))


MAX_PAGE_SIZE=500   # 28-10-2026: la publicación pide hasta 400 candidatos de la Selección de una vez (antes, cuatro páginas de 100: cuatro veces el trabajo)
def query_events(conn, *, query='', date='', day='', date_from='', date_to='', category='', public_category='', format='', free=False, district='', source='', status='', kind='', only_sessions=False,featured=False,featured_days=None,curated=False,hour_from=None,hour_to=None,page=1,page_size=24,public=False,include_started=True,subtype='',channel=''):
    """``public`` hides records the sources or the editors excluded (services,
    out-of-town rows, calendar notices, editorial exclusions). The admin console
    keeps seeing everything. ``date_from``/``date_to`` select a window (at most
    MAX_RANGE_DAYS) instead of one day: dated sessions inside the window come
    first, ordered by date, then one-day acts, then programmes and exhibitions."""
    date=day or date
    if date and not parse_date(date):raise ValueError('Fecha no válida')
    from src import taxonomy
    wanted_category,wanted_channel=taxonomy.legacy_filter(public_category,channel)
    window=None
    if date_from or date_to:
        if date: raise ValueError('Usa day o date_from/date_to, no ambos')
        start=parse_date(date_from) or today(); end=parse_date(date_to) or (start+dt.timedelta(days=MAX_RANGE_DAYS))
        if (date_from and not parse_date(date_from)) or (date_to and not parse_date(date_to)): raise ValueError('Fecha no válida')
        if end<start: raise ValueError('Rango de fechas no válido')
        if (end-start).days>MAX_RANGE_DAYS: raise ValueError('El rango máximo es de %d días' % MAX_RANGE_DAYS)
        window=(start.isoformat(),end.isoformat())
    if hour_from is not None and not 0<=hour_from<=23:raise ValueError('Hora inicial no válida')
    if hour_to is not None and not 0<=hour_to<=23:raise ValueError('Hora final no válida')
    if hour_from is not None and hour_to is not None and hour_from>hour_to:raise ValueError('Rango horario no válido')
    if page<1 or page>9999:raise ValueError('Página no válida')
    if page_size<1 or page_size>MAX_PAGE_SIZE:raise ValueError('Tamaño de página no válido')
    events=all_events(conn)
    # A candidate occurrence is date-specific, so make it the listing time
    # before applying the hour filter (rather than only after matching).
    if date:
        for event in events:
            times=[o['time'] for o in event['occurrences'] if o['date']==date and o['time']]
            day_hours=(event.get('hours_by_day') or {}).get(date)
            event['time']=times[0] if times else (first_clock_time(day_hours) if day_hours else event.get('time'))
            if not times and day_hours: event['time_label']=day_hours; event['time_source']='official_schedule_by_day'
    elif window:
        for event in events:
            inside=[o for o in event['occurrences'] if window[0]<=o['date']<=window[1]]
            event['occurrence_date']=inside[0]['date'] if inside else None
            if inside and inside[0]['time']: event['time']=inside[0]['time']
    match=[]; term=clean(query)
    # featured_days=1: la «Selección Ontoca» de hoy (25-10-2026); por defecto, la semana.
    week_end=((parse_date(date) or today())+dt.timedelta(days=(featured_days or FEATURED_DAYS)-1)).isoformat()
    started_cutoff=(today()-dt.timedelta(days=STARTED_GRACE_DAYS)).isoformat()
    earliest_hour=0 if hour_from is None else hour_from
    latest_hour=23 if hour_to is None else hour_to
    has_hour_filter=hour_from is not None or hour_to is not None
    for e in events:
        if term and not query_matches(clean(e['title']+' '+' '.join(e['venue_names'])+' '+' '.join(e.get('lineup') or [])+' '+' '.join(p['title'] for p in e.get('program') or [])),term):continue
        # La selección de la semana mira 7 días desde el día pedido, no solo ese día.
        if date and featured and not curated:
            if not (e['start']<=week_end and e['end']>=date):continue
        elif date and not (e['start']<=date<=e['end']):continue
        # Con horario por día (GuiaBCN, Open Data), un programa solo sale los días
        # en que hay actividad: «Dimecres» no aparece el jueves.
        if date and not featured and e['start']!=e['end'] and e.get('hours_by_day') and date not in e['hours_by_day']:continue
        # Sin pruebas para ese día (26-10-2026): una ficha de pocos días con pases fechados solo sale los días con pase
        # («Lectures compartides», Diba: 27-28 oct, un pase el 27 a las 17:30; el 28 no).
        if date and not featured and e['start']!=e['end'] and not e.get('hours_by_day') and short_dated(e) and date not in {o['date'] for o in e['occurrences']}:continue
        if window and not (e['start']<=window[1] and e['end']>=window[0]):continue
        if category and e['category']!=category:continue
        if public and not is_public(e):continue
        if wanted_channel and wanted_channel not in (e.get('channels') or []):continue
        if wanted_category and e['public_category']!=wanted_category:continue
        if subtype and e.get('subtype')!=subtype:continue
        if format and e['format']!=format:continue
        if free and not e['is_free']:continue
        if district and e['district']!=district:continue
        if source and e['source']!=source:continue
        if status and e['status']!=status:continue
        if kind and e['kind']!=kind:continue
        if has_hour_filter:
            hours=event_hours(e.get('time'))
            if not hours or not any(earliest_hour<=hour<=latest_hour for hour in hours):continue
        # A course or programme that began more than STARTED_GRACE_DAYS ago
        # usually cannot be joined any more; the public default hides it and a
        # switch brings it back. Exhibitions and one-day acts are unaffected.
        # Solo cursos y talleres por sesiones (needs_signup); programas, temporadas y sesiones
        # sueltas siguen saliendo (25-10-2026).
        if not include_started and needs_signup(e) and e['start']<started_cutoff:continue
        if only_sessions:
            if not e['occurrences']:
                continue
            if date and not any(occ['date']==date for occ in e['occurrences']):
                continue
        match.append(e)
    # Featured cards deliberately prioritize imminent records with a local image.
    if curated:
        week_start=(parse_date(date) or today()).isoformat()
        positions={(r[0],r[1]):r[2] for r in conn.execute('SELECT source,id,position FROM curated_picks WHERE week_start=?',(week_start,))}
        if positions:
            match=[e for e in match if (e['source'],e['id']) in positions]
            match.sort(key=lambda e:(positions[(e['source'],e['id'])],e['title'].casefold()))
            match=match[:5]
        else:
            featured=True
    if featured:
        baseline=(parse_date(date) or today()).isoformat()
        from src.selection_rules import excluded as _never_selected   # 2-11-2026, David: City Hall nunca es Selección
        match=[e for e in match if e['end']>=baseline and e['start']<=week_end and e['eligibility']!='exclude' and not _never_selected(e)]
        for event in match:
            set_featured_date(event,baseline,week_end)
            event['featured_score'],event['featured_reasons']=featured_score(event,baseline)
        match=[e for e in match if e.get('featured_date')]
        match.sort(key=lambda e:(-e['featured_score'],featured_rotation(e,baseline)))
        match=spread_days(spread_venues(one_per_title(match)))
    # Show useful upcoming items first. A long program spanning the selected
    # day is weaker evidence than an explicit dated candidate or a one-day act.
    elif window:
        def rank(e):
            if e.get('occurrence_date'):return 0
            if e['start']==e['end'] or (is_short_span(e) and e.get('time')):return 1
            if e['kind']=='program':return 2
            if e['kind']=='exhibition':return 3
            return 4
        def when(e): return e.get('occurrence_date') or max(e['start'],window[0])
        # Chronological by start (or session) date for everything that starts
        # inside the period; what was already running before it comes after,
        # newest first, so a 30-day view opens with what is about to happen.
        def running_before(e): return not e.get('occurrence_date') and e['start']<window[0]
        match.sort(key=lambda x:(1 if running_before(x) else 0,_reverse_date(x['start']) if running_before(x) else when(x),rank(x),x['title'].casefold()))
    elif date:
        def rank(e):
            has_time=any(o['date']==date for o in e['occurrences']) or (is_short_span(e) and bool(e.get('time')))
            if has_time:return 0
            if e['start']==e['end']==date:return 1
            if e['kind']=='exhibition':return 2
            if e['kind']=='program':return 3
            return 4
        # Timed sessions by time; among running items, the most recently
        # started first (what opened this week before what opened in spring).
        match.sort(key=lambda x:(rank(x),(x.get('time') or '99:99') if rank(x)==0 else '',_reverse_date(x['start']) if rank(x)>=2 else '',x['title'].casefold()))
    else:
        baseline=today().isoformat()
        def rank(e):
            if e['eligibility']=='exclude':return 4
            if e['kind']=='single':return 0
            if e['kind']=='exhibition':return 2
            return 3
        match.sort(key=lambda x:(max(x['start'],baseline),rank(x),x['title'].casefold()))
    start_idx=(page-1)*page_size
    return {'items':match[start_idx:start_idx+page_size], 'total':len(match),'page':page, 'page_size':page_size, 'pages':(len(match)+page_size-1)//page_size,'limitations':{'date_filter':'Los intervalos de programas y exposiciones no acreditan sesión en el día.','district_filter':'Solo distritos indicados explícitamente por la fuente, sin geocodificación inferida.','sources':'Datos recogidos automáticamente de fuentes públicas; confirma horarios y condiciones en la fuente.','public_filter':'Con public=1 se ocultan registros excluidos por la fuente o por la redacción.'}}


def districts(conn, day=''):
    start=parse_date(day) or today()
    until=(start+dt.timedelta(days=13)).isoformat(); counts={}
    for event in all_events(conn):
        if not is_public(event): continue
        if event['district'] and event['district']!='Varios distritos' and event['end']>=start.isoformat() and event['start']<=until:
            counts[event['district']]=counts.get(event['district'],0)+1
    return [{'name':name,'count':count} for name,count in sorted(counts.items(),key=lambda x:(-x[1],x[0]))]


def save_curated_pick(conn, source, record_id, position, week_start):
    if not isinstance(position,int) or not 0<=position<=99:raise ValueError('Posición de selección no válida')
    if not parse_date(week_start):raise ValueError('Inicio de semana no válido')
    if not conn.execute('SELECT 1 FROM source_records WHERE source=? AND id=?',(source,record_id)).fetchone():raise LookupError('Actividad no encontrada')
    now=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
    with conn:
        conn.execute('''INSERT INTO curated_picks(source,id,position,week_start,created_at) VALUES(?,?,?,?,?)
          ON CONFLICT(source,id,week_start) DO UPDATE SET position=excluded.position,created_at=excluded.created_at''',(source,record_id,position,week_start,now))
    invalidate_cache()
    return {'source':source,'id':record_id,'position':position,'week_start':week_start,'updated_at':now}


_VENUE_INDEX={'fingerprint':None,'by_hall':{}}


def _venue_index(conn):
    """{hall key: [events]} over the public listing, rebuilt only when the
    listing changes; exporting 9.000 details must not scan 15.000 records each."""
    from src.venue_directory import normalise, site_for
    events=all_events(conn); stamp=(_LISTING_CACHE['fingerprint'],_LISTING_CACHE['built_at'],len(events))
    if _VENUE_INDEX['fingerprint']!=stamp:
        by_hall={}
        for e in events:
            if not is_public(e): continue
            for n in e['venue_names']:
                key=(site_for(n) or {}).get('slug') or normalise(n)
                if key: by_hall.setdefault(key,[]).append(e)
        _VENUE_INDEX.update(fingerprint=stamp,by_hall=by_hall)
    return _VENUE_INDEX['by_hall']


def venue_upcoming(conn, event, limit=6):
    """Other public records at the same hall from today on, soonest first:
    what the detail sheet shows under "Próximamente en <sala>"."""
    from src.venue_directory import normalise, site_for
    hall=lambda n:(site_for(n) or {}).get('slug') or normalise(n)
    names={hall(n) for n in event.get('venue_names',[]) if normalise(n)}
    if not names: return []
    index=_venue_index(conn); baseline=today().isoformat(); out=[]; seen=set()
    for name in names:
        for other in index.get(name,[]):
            if other['key']==event['key'] or other['key'] in seen or other['end']<baseline: continue
            seen.add(other['key'])
            dated=[o['date'] for o in other['occurrences'] if o['date']>=baseline]
            when=min(dated) if dated else max(other['start'],baseline)
            out.append((when,0 if dated or other['start']==other['end'] else 1,other))
    out.sort(key=lambda x:(x[0],x[1],x[2]['title'].casefold()))
    return [{'key':o['key'],'source':o['source'],'id':o['id'],'title':o['title'],'date':when,'time':next((x['time'] for x in o['occurrences'] if x['date']==when and x['time']),None) or (o.get('time') if o['start']==o['end'] else None),
             'public_category':o['public_category'],'subtype':o.get('subtype'),'is_free':o['is_free'],'kind':o['kind'],'start':o['start'],'end':o['end']} for when,_,o in out[:limit]]


def event_detail(conn,source,id,day=''):
    row=conn.execute('''SELECT r.source,r.id,r.title,r.start_date,r.end_date,r.kind,r.eligibility,
               r.evidence_level,r.source_url,r.raw_json, e.status,e.note,e.updated_at
               FROM source_records r LEFT JOIN editorial_reviews e ON e.source=r.source AND e.id=r.id
               WHERE r.source=? AND r.id=?''',(source,id)).fetchone()
    if not row:return None
    if day and not parse_date(day): raise ValueError('Fecha no válida')
    event=row_to_event(conn,row,True,day)
    event['other_days']=other_days(conn,event)
    event['venue_upcoming']=venue_upcoming(conn,event)
    event['links']=readable_links(event.get('links') or [])
    event['organizers']=public_organizers(event)
    return event


ORGANIZER_PREFIX=re.compile(r'^\s*(?:organizado por|organitzat per|organitza|organiza|organi[sz]ed by|presentado por|presentat per|presented by)\s*:?\s*',re.I)


def public_organizers(event):
    """Organizadores que se enseñan en la ficha. La plataforma no es quien organiza («Eventbrite», «DICE»); sin coletillas
    («Organizado por …»); y el que es la propia sala no se repite debajo de «Dónde» (10-11-2026, auditoría M3: «Organiza Espai
    Texas» bajo «Espai Texas», «Organiza Sala B» bajo «Luz de Gas · Sala B»). El dato se queda en la base; solo no se enseña."""
    venues=[clean(v) for v in (event.get('venue_names') or [])+[x.get('name','') for x in event.get('venues') or [] if isinstance(x,dict)] if v]
    out=[]
    for o in event.get('organizers') or []:
        name=ORGANIZER_PREFIX.sub('',str(o or '')).strip()
        c=clean(name)
        if not c or c in PLATFORMS or any(c==v or (len(c)>=4 and c in v) for v in venues): continue
        if name not in out: out.append(name)
    return out


def other_days(conn, event):
    """{fecha: clave} de las otras fichas del mismo acto en otros días (24-10-2026): misma fuente, mismo
    título y misma página del acto, cada una de un solo día («Soc lluna, sol i estrella» de la Miró:
    25-10, 1-11 y 6-12). Así, al abrir la ficha desde la agenda de un día, se abre la de ese día."""
    url=str(event.get('url') or '')
    if event.get('start')!=event.get('end') or not url.startswith(('https://','http://')): return {}
    rows=conn.execute('''SELECT id,substr(start_date,1,10) FROM source_records WHERE source=? AND id<>? AND source_url=? AND title=?
        AND substr(start_date,1,10)=substr(end_date,1,10) AND eligibility<>'exclude' ''',(event['source'],event['id'],url,event.get('source_title') or event.get('title') or '')).fetchall()
    out={}
    for rid,day in sorted(rows,key=lambda r:r[1]):
        if day!=event.get('start'): out.setdefault(day,event['source']+':'+rid)
    return out


PLATFORMS={'eventbrite','dice','xceed','ticketmaster','songkick','fever','conciertos club','entradas com'}
SOCIAL={'facebook.com':'Facebook','instagram.com':'Instagram','x.com':'X','twitter.com':'X','youtube.com':'YouTube','tiktok.com':'TikTok','linkedin.com':'LinkedIn'}


def short_source(label):
    """Nombre corto de una fuente para un enlace: lo que va antes del primer « · »."""
    return str(label or '').split(' · ')[0].strip() or str(label or '')


def readable_links(links):
    """Enlaces con nombre: «Enlace detectado en la fuente» dice poco; se nombra por su sitio
    («Instagram», «Web: cotxeres-casinet.org»). Mismo destino, una sola vez."""
    out,seen=[],set()
    for link in links:
        url=str(link.get('url') or ''); host=_host(url)
        key=url.split('#')[0].rstrip('/').replace('http://','https://').replace('://www.','://')
        if not url or key in seen: continue
        seen.add(key); label=str(link.get('label') or '')
        suffix=' · GuiaBCN' if label.endswith(' · GuiaBCN') else ''
        base=label.removesuffix(' · GuiaBCN')
        if base in ('Enlace detectado en la fuente','Enlace citado en la descripción','Web declarada por la fuente','Enlace') and host:
            social=next((name for dom,name in SOCIAL.items() if host==dom or host.endswith('.'+dom)),None)
            if host.endswith('guia.barcelona.cat'): label='Ficha en GuiaBCN'
            else: label=social or f'Web: {host}'
        elif base=='Enlace' or label=='Enlace · GuiaBCN': label='Ficha en GuiaBCN'
        elif label.startswith('Enlace · '): label='En '+short_source(label.removeprefix('Enlace · '))  # página de otra fuente del mismo acto
        out.append({**link,'label':label})
    return out


def stats(conn):
    items=all_events(conn)
    def grouped(key):
        d={}
        for e in items:d[e[key]]=d.get(e[key],0)+1
        return d
    has_sync=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_runs'").fetchone()
    sync=[]
    if has_sync:
        sync=[{'source':r[0],'status':r[1],'finished_at':r[2],'rows_received':r[3],'rows_mutated':r[4]} for r in conn.execute('''SELECT source,status,finished_at,rows_received,rows_mutated FROM sync_runs
          WHERE id IN (SELECT MAX(id) FROM sync_runs GROUP BY source) ORDER BY source''')]
    return {'total':len(items),'candidate_occurrences':sum(len(x['occurrences']) for x in items),'published':sum(1 for x in items if x['published']),
            'sources':grouped('source'),'kinds':grouped('kind'),'statuses':grouped('status'),
            'district_known':sum(bool(x['district']) for x in items),'district_unknown':sum(not x['district'] for x in items),
            'by_category':grouped('category'),'source_date_start':min((x['start'] for x in items),default=None),'source_date_end':max((x['end'] for x in items),default=None),
            'excluded_by_source':sum(1 for x in items if x['eligibility']=='exclude'),'family_audience':sum(1 for x in items if x['family_audience']),
            'provisional_taxonomy':True,'sync_runs':sync}


def save_review(conn, source, id, status, note):
    if status not in STATUS:raise ValueError('Estado de revisión no permitido')
    note=note.strip()
    if len(note)>2000:raise ValueError('Nota demasiado larga (máx. 2.000 caracteres)')
    if status in ('reviewed','excluded') and len(note)<8:raise ValueError('Añade una nota explicando la decisión (mín. 8 caracteres)')
    if not conn.execute('SELECT 1 FROM source_records WHERE source=? AND id=?',(source,id)).fetchone():raise LookupError('Actividad no encontrada')
    old=conn.execute('SELECT status,note FROM editorial_reviews WHERE source=? AND id=?',(source,id)).fetchone()
    prev=old or ('pending','')
    now=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
    with conn:
        conn.execute('''INSERT INTO editorial_reviews(source,id,status,note,updated_at) VALUES(?,?,?,?,?)
            ON CONFLICT(source,id) DO UPDATE SET status=excluded.status,note=excluded.note,updated_at=excluded.updated_at''',(source,id,status,note,now))
        conn.execute('INSERT INTO editorial_review_log(source,id,old_status,new_status,old_note,new_note,changed_at) VALUES(?,?,?,?,?,?,?)',
            (source,id,prev[0],status,prev[1],note,now))
    invalidate_cache()
    return {'status':status,'note':note,'updated_at':now,'published':False}


def save_field_verification(conn, source, id, field_name, value, evidence_url, checked_on, note=''):
    allowed={'title','start','end','time_text','price_text','venue','organizer','category','district','neighborhood','occurrence'}
    if field_name not in allowed:raise ValueError('Campo verificable no permitido')
    if not isinstance(value,(str,int,float,bool,dict,list)) or value in ('',None):raise ValueError('Valor verificado requerido')
    if not isinstance(evidence_url,str) or not evidence_url.startswith('https://'):raise ValueError('URL HTTPS de evidencia requerida')
    if not parse_date(checked_on):raise ValueError('Fecha de comprobación no válida')
    note=note.strip()
    if len(note)>2000:raise ValueError('Nota demasiado larga (máx. 2.000 caracteres)')
    if not conn.execute('SELECT 1 FROM source_records WHERE source=? AND id=?',(source,id)).fetchone():raise LookupError('Actividad no encontrada')
    encoded=json.dumps(value,ensure_ascii=False,sort_keys=True);now=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
    old=conn.execute('SELECT value_json FROM field_verifications WHERE source=? AND id=? AND field_name=?',(source,id,field_name)).fetchone()
    with conn:
        conn.execute('''INSERT INTO field_verifications(source,id,field_name,value_json,evidence_url,checked_on,note,updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(source,id,field_name) DO UPDATE SET value_json=excluded.value_json,evidence_url=excluded.evidence_url,checked_on=excluded.checked_on,note=excluded.note,updated_at=excluded.updated_at''',(source,id,field_name,encoded,evidence_url,checked_on,note,now))
        conn.execute('INSERT INTO field_verification_log(source,id,field_name,old_value_json,new_value_json,evidence_url,checked_on,changed_at) VALUES(?,?,?,?,?,?,?,?)',(source,id,field_name,old[0] if old else None,encoded,evidence_url,checked_on,now))
    invalidate_cache()
    return {'field':field_name,'value':value,'evidence_url':evidence_url,'checked_on':checked_on,'updated_at':now}


def save_publication_decision(conn, source, id, status, note):
    if status not in ('draft','blocked','approved'):raise ValueError('Estado de publicación no permitido')
    if not conn.execute('SELECT 1 FROM source_records WHERE source=? AND id=?',(source,id)).fetchone():raise LookupError('Actividad no encontrada')
    now=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
    with conn:
        conn.execute('''INSERT INTO publication_decisions(source,id,status,note,decided_at) VALUES(?,?,?,?,?) ON CONFLICT(source,id) DO UPDATE SET status=excluded.status,note=excluded.note,decided_at=excluded.decided_at''',(source,id,status,note.strip(),now))
    # `published` is a local API flag. The HTTP server remains bound to 127.0.0.1.
    invalidate_cache()
    return {'status':status,'note':note.strip(),'updated_at':now,'published':status=='approved'}

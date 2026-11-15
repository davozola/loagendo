"""¿Nos estamos dejando actos? Repaso de cobertura de las agendas de sala (15-11-2026, David, tras la auditoría del motor).

Cuatro señales, ninguna concluyente por sí sola; salen los lunes en el parte diario y con scripts/cobertura_agendas.py:
  · sin_activar: agendas configuradas que no se leen (pendientes de muestra o descartadas), con su motivo. CosmoCaixa
    estuvo descartada 25 días por una dirección equivocada sin que nada avisara;
  · listas: páginas cuya lista sigue en otra página que no se lee («más resultados sin leer») o que no respondieron;
  · menos: salas de las que otra fuente conoce más actos vigentes que su propia agenda (CaixaForum: 8 de 62);
  · referencia: salas de config/salas_relevantes.json con actos vigentes que solo llegan por agregadores.
Solo lee la base; no cambia nada."""
from __future__ import annotations

import collections
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Fuentes que no son la propia sala: agendas públicas, directorios y ticketeras.
AGGREGATORS = {'guiabcn', 'opendatabcn_agenda', 'generalitat', 'diba_bibliotecas', 'diba_turismo', 'web_graf', 'web_conciertos_club', 'web_centres_civics',
               'venue_songkick', 'venue_dice', 'venue_eventbrite', 'venue_ticketmaster_es', 'venue_xceed'}
# Motivos por los que una agenda apagada no necesita repaso: no nos dejan leerla o ya llega por otra vía.
SETTLED = re.compile(r"robots\.txt|cubierta por|se cubre con|llegan por|no es el local|no dice en qu[eé] teatro", re.I)
MIN_DIFF = 5


def fold(text):
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode().lower()).split())


def report(conn, today, agendas=None, relevant_path=None):
    from src.ai_agenda import load_agendas
    day = today.isoformat() if hasattr(today, 'isoformat') else str(today)
    agendas = load_agendas() if agendas is None else agendas
    off = []
    for a in agendas:
        if a.get('activa') and not a.get('descartada'): continue
        if a.get('hasta') and day > a['hasta']: continue   # festival ya terminado
        why = str(a.get('descartada') or '')
        if SETTLED.search(why + ' ' + str(a.get('nota') or '')): continue
        off.append({'slug': a['slug'], 'name': a['name'], 'why': why or 'configurada y sin activar'})
    pages, seen = [], set()
    for source, warning in conn.execute("SELECT source, warning_json FROM sync_runs WHERE source LIKE 'venue_ia_%' AND status='completed' ORDER BY id DESC LIMIT 4000"):
        if source in seen: continue
        seen.add(source)
        try: lines = json.loads(warning or '[]')
        except ValueError: lines = []
        pages += [{'slug': source[9:], 'what': str(w)[:200]} for w in lines if str(w).startswith(('más resultados sin leer', 'página sin leer'))]
    rows = conn.execute("""SELECT r.source, v.venue, COUNT(DISTINCT r.title) FROM source_records r JOIN source_venues v ON v.source=r.source AND v.id=r.id
                           WHERE r.end_date>=? AND r.eligibility<>'exclude' GROUP BY r.source, v.venue""", (day,)).fetchall()
    by = collections.defaultdict(collections.Counter)
    for source, venue, count in rows: by[fold(venue)][source] += count
    fewer = []
    for a in agendas:
        if not a.get('activa') or a.get('descartada') or a.get('festival'): continue
        name, own = fold(a['name']), 'venue_ia_' + a['slug']
        mine = sum(c[own] for c in by.values()); others = collections.Counter()
        for venue, c in by.items():
            if len(venue) >= 6 and (name in venue or venue in name):
                for source, count in c.items():
                    if source != own and not source.startswith('venue_ia_'): others[source] += count
        best = max(others.values()) if others else 0
        if best - mine >= MIN_DIFF: fewer.append({'name': a['name'], 'own': mine, 'others': others.most_common(2)})
    fewer.sort(key=lambda x: x['own'] - x['others'][0][1])
    try: patterns = json.loads(Path(relevant_path or ROOT / 'config' / 'salas_relevantes.json').read_text(encoding='utf-8')).get('patrones') or []
    except (OSError, ValueError): patterns = []
    reference = []
    for pattern in patterns:
        try: rx = re.compile(pattern)
        except re.error: continue
        total, own = 0, 0
        names = collections.Counter()
        for venue, c in by.items():
            if not rx.search(venue): continue
            for source, count in c.items():
                total += count; names[venue] += count
                if source not in AGGREGATORS: own += count
        if total >= MIN_DIFF and not own: reference.append({'name': names.most_common(1)[0][0], 'acts': total})
    merged = {}
    for r in reference: merged[r['name']] = max(merged.get(r['name'], 0), r['acts'])   # dos patrones de la misma sala
    reference = sorted(({'name': n, 'acts': k} for n, k in merged.items()), key=lambda x: -x['acts'])
    return {'sin_activar': off, 'listas': pages, 'menos': fewer, 'referencia': reference}


def lines(data, limit=12):
    """El repaso en líneas de texto (parte diario y script)."""
    out = []
    if data.get('sin_activar'):
        out.append('Agendas configuradas que no se leen (%d): %s' % (len(data['sin_activar']), ' · '.join('%s (%s)' % (a['name'], a['why'][:70]) for a in data['sin_activar'][:limit])))
    if data.get('listas'):
        out.append('Páginas que no se leen enteras (%d): %s' % (len(data['listas']), ' · '.join('%s: %s' % (p['slug'], p['what'][:90]) for p in data['listas'][:limit])))
    if data.get('menos'):
        out.append('Salas de las que otra fuente conoce más actos que su propia agenda (%d): %s' % (len(data['menos']), ' · '.join(
            '%s (propia %d; %s)' % (m['name'], m['own'], ', '.join('%s %d' % o for o in m['others'])) for m in data['menos'][:limit])))
    if data.get('referencia'):
        out.append('Salas de referencia sin fuente propia (%d): %s' % (len(data['referencia']), ' · '.join('%s (%d actos)' % (r['name'], r['acts']) for r in data['referencia'][:limit])))
    return out

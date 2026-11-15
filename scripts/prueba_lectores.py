#!/usr/bin/env python3
"""Prueba en vivo de los lectores con reglas del 15-11-2026 (La Lleialtat, Razzmatazz, CaixaForum), sin IA y sin escribir
en la base: descarga las páginas reales, enseña qué actos saldrían y guarda el resumen en tmp/prueba-lectores-AAAA-MM-DD.txt.

    python3 scripts/prueba_lectores.py            # las tres
    python3 scripts/prueba_lectores.py caixaforum # solo una
"""
import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import ai_agenda  # noqa: E402


def no_ai(*a, **k): raise RuntimeError('esta prueba no llama a la IA')


def main():
    today = dt.date.today(); wanted = sys.argv[1:] or ['lleialtat', 'razzmatazz', 'caixaforum', 'cosmocaixa']
    agendas = {a['slug']: a for a in ai_agenda.load_agendas()}
    lines = []
    for slug in wanted:
        agenda = agendas.get(slug)
        if not agenda: lines.append(f'== {slug}: no está en config/agendas_ia.json'); continue
        lines.append(f"== {agenda['name']} · reglas: {agenda.get('reglas')}")
        try: res = ai_agenda.read_agenda(agenda, today, '', requester=no_ai, force=True)
        except Exception as error: lines.append(f'   FALLO: {error}'); continue
        for p in res['pages']:
            lines.append(f"   {p['url']} → {p.get('error') or p.get('via')} · {p.get('events', 0)} actos" + (' · MÁS RESULTADOS SIN LEER' if p.get('mas') else ''))
        nodes = [n for n, _, _ in res.get('rules_nodes') or []]
        seen = set(); nodes = [n for n in nodes if not (n['url'] + n['startDate'] + n['name'] in seen or seen.add(n['url'] + n['startDate'] + n['name']))]
        has = lambda f: sum(1 for n in nodes if f(n))
        lines.append(f"   {len(nodes)} actos · con hora {has(lambda n: 'T' in n['startDate'])} · con imagen {has(lambda n: n.get('image'))} · con texto {has(lambda n: n.get('description'))}"
                     f" · con precio {has(lambda n: (n.get('offers') or {}).get('price') or (n.get('offers') or {}).get('lowPrice'))}"
                     f" · agotados {has(lambda n: 'SoldOut' in str((n.get('offers') or {}).get('availability')))} · cancelados o movidos {has(lambda n: n.get('eventStatus'))}"
                     f" · familia {has(lambda n: n.get('x_family'))}")
        for n in sorted(nodes, key=lambda n: n['startDate'])[:12]:
            lines.append(f"     {n['startDate']:16} → {n.get('endDate', '')[:10]} | {n['name'][:60]} | {n['location']['name']} | {n['url'][:70]}")
        if nodes: lines.append(f"     … último: {max(n['startDate'] for n in nodes)[:10]}")
    text = '\n'.join(lines); print(text)
    out = ROOT / 'tmp' / f'prueba-lectores-{today.isoformat()}.txt'; out.parent.mkdir(exist_ok=True); out.write_text(text + '\n', encoding='utf-8')
    print('\nGuardado en', out)


if __name__ == '__main__':
    main()

"""Tablas de los anexos de la «Guía del motor de Ontoca» (22-11-2026): trabajos, agendas de sala y recintos con sus actos
vigentes, en markdown. Lee la configuración y la base (solo lectura, immutable=1). Uso: python3 scripts/anexos_guia_motor.py > tmp/anexos_guia.md"""
import datetime as dt, json, sqlite3, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
today = dt.date.today().isoformat()
jobs = json.loads((ROOT / 'config/automation.json').read_text())['jobs']
def freq(j):
    if j.get('at'): return 'diario %s' % j['at']
    m = j['every_minutes']
    return {15: '15 min', 60: '1 h', 120: '2 h', 180: '3 h', 240: '4 h', 360: '6 h', 720: '12 h', 1440: 'diario', 10080: 'semanal'}.get(m, '%d min' % m)
print('| Trabajo | Clase | Frecuencia | Activo |\n| --- | --- | --- | --- |')
for j in jobs: print('| `%s` | %s | %s | %s |' % (j['name'], j['kind'], freq(j), 'sí' if j.get('enabled', True) else 'no'))
lab = {'tarjetas': 'reglas (tarjetas)', 'resum_agenda': 'reglas (resumen)', 'agenda_nuxt': 'reglas (Nuxt)', 'tribe_rest': 'reglas (The Events Calendar)',
       'calendario_json': 'reglas (calendario JSON)', 'cartelera_por_dias': 'reglas (cartelera por días)', 'calendario_simcal': 'reglas (Simple Calendar)'}
c = sqlite3.connect('file:%s?immutable=1' % (ROOT / 'reports/loagendo_v12.sqlite3'), uri=True)
cnt = dict(c.execute("SELECT source,count(*) FROM source_records WHERE end_date>=? AND eligibility!='exclude' GROUP BY source", (today,)).fetchall())
ag = [a for a in json.loads((ROOT / 'config/agendas_ia.json').read_text())['agendas'] if a.get('activa') and not a.get('descartada')]
ag.sort(key=lambda a: -cnt.get('venue_ia_' + a['slug'], 0))
print('\n| Agenda de sala | Lector | Actos vigentes |\n| --- | --- | --- |')
for a in ag: print('| %s | %s | %d |' % (a['name'].replace('|', '/'), lab.get(a.get('reglas'), 'schema.org o IA comprobada'), cnt.get('venue_ia_' + a['slug'], 0)))
v = [x for x in json.loads((ROOT / 'config/venues.json').read_text())['venues'] if x.get('enabled')]
v.sort(key=lambda x: -cnt.get('venue_' + x['slug'], 0))
print('\n| Recinto con datos propios | Formato | Actos vigentes |\n| --- | --- | --- |')
for x in v: print('| %s | %s | %d |' % (x['name'].replace('|', '/'), (x.get('feed') or {}).get('kind', 'schema.org'), cnt.get('venue_' + x['slug'], 0)))

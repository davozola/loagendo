"""14-11-2026, elPetit: festival sin ficha general (solo actividades con su prefijo) y programa con una página por acto con
schema.org: el buscador lo encuentra y lo pone a leer por reglas; solo sesiones en Barcelona y abiertas al público."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from src import ai_agenda
from src import festival_finder as ff
from src import festivals

BASE = 'https://petit.example'
HOME = '<html><h1>Bressolet - festival</h1><a href="/ca/programacio.html">Programació</a></body></html>'
PROG = ('<html><h1>Programa Bressolet</h1>' + ''.join(f'<a href="/ca/programacio/c/{i}-acte.html">Acte {i}</a>' for i in range(1, 5))
        + '<a href="/ca/programacio.html?p=1">Veure més</a></html>')


def act(*sessions):
    nodes = [{'@context': 'https://schema.org', '@type': 'Event', 'name': 'Cantant pell amb pell', 'startDate': s,
              'location': {'@type': 'Place', 'name': place, 'address': {'@type': 'PostalAddress', 'addressLocality': town}}} for s, place, town in sessions]
    return '<html><script type="application/ld+json">%s</script><h1>Cantant pell amb pell</h1></html>' % json.dumps(nodes)


PAGES = {f'{BASE}/': HOME, f'{BASE}/ca/programacio.html': PROG, f'{BASE}/ca/programacio.html?p=1': PROG,
         f'{BASE}/ca/programacio/c/1-acte.html': act(('2026-11-17T17:30:00+01:00', 'Barcelona | Fabra i Coats', 'Barcelona'),
                                                    ('2026-11-16T17:30:00+01:00', 'Sabadell | Biblioteca del Nord', 'Sabadell'))}


class FestivalSinFichaGeneral(unittest.TestCase):
    def setUp(self): festivals._CACHE.update(key=None, obj=None)

    def test_se_busca_y_se_lee_por_reglas(self):
        from src.pipeline import connect
        with tempfile.TemporaryDirectory() as folder:
            conn = connect(Path(folder) / 't.sqlite3')
            for i, (t, d) in enumerate([('Festival Bressolet: Espectacle familiar "Allà"', '2026-11-14'), ('Festival Bressolet: Espectacle familiar "Amamá"', '2026-11-15')]):
                conn.execute("INSERT INTO source_records(source,id,title,start_date,end_date,raw_json,eligibility,source_url) VALUES(?,?,?,?,?,?,?,?)",
                             ('guiabcn', str(i), t, d, d, json.dumps({'item': {'web': BASE + '/'}}), 'review', ''))
            conn.commit()
            cands = {c['name']: c for c in ff.candidates(conn, dt.date(2026, 11, 10))}
            self.assertIn('Festival Bressolet', cands)
            fetch = lambda u, t: (200, u, PAGES[u]) if u in PAGES else (200, u, '<html></html>')
            agendas = Path(folder) / 'agendas.json'
            r = ff.run(conn, {'buscar_web': False, 'conectar': True, 'auto_path': Path(folder) / 'auto.json', 'agendas_path': agendas},
                       today=dt.date(2026, 11, 10), fetcher=fetch, robots=lambda u: True, key='', out=Path(folder) / 'informe')
            self.assertIn('Festival Bressolet', r['programas_con_ia'])
            ag = json.loads(agendas.read_text())['agendas'][0]
            self.assertTrue(ag['seguir']['solo_reglas']); self.assertIn('?p=1', ' '.join(ag['urls']))
            self.assertRegex(f'{BASE}/ca/programacio/c/1-acte.html', ag['seguir']['patron'])

    def test_solo_barcelona_y_publico(self):
        ag = {'slug': 'fest_elpetit', 'name': 'Festival elPetit', 'festival': {'slug': 'x'}, 'sin_escolares': True}
        page = act(('2026-11-17T17:30:00+01:00', 'Barcelona | Fabra i Coats', 'Barcelona'),
                   ('2026-11-16T17:30:00+01:00', 'Sabadell | Biblioteca del Nord', 'Sabadell'),
                   ('2026-11-18T10:30:00+01:00', 'Barcelona | Mercat de les Flors', 'Barcelona'),      # función escolar (laborable, mañana)
                   ('2026-11-21T12:00:00+01:00', 'Barcelona | Mercat de les Flors', 'Barcelona'),      # sábado: pública
                   ('2026-11-19T17:00:00+01:00', 'Barcelona | Centre Penitenciari de Dones Wad-Ras', 'Barcelona'))
        nodes = ai_agenda.schema_nodes(page, ag, dt.date(2026, 11, 14))
        self.assertEqual([(n['startDate'][:16], n['location']['name']) for n in nodes],
                         [('2026-11-17T17:30', 'Fabra i Coats'), ('2026-11-21T12:00', 'Mercat de les Flors')])


    def test_parte_avisa_de_festivales_a_medias(self):
        import sqlite3
        from src import daily_report
        conn = sqlite3.connect(':memory:'); ff.initialize(conn)
        conn.execute("INSERT INTO festival_programs(slug,name,start,end,web,program_url,checked_at,coverage,sessions) VALUES('a','Festival Bressolet','2026-11-14','2026-11-29','https://x','','t','parcial',3)")
        conn.execute("INSERT INTO festival_programs(slug,name,start,end,web,program_url,checked_at,coverage,sessions) VALUES('b','Festival Llunyà','2027-01-10','2027-01-12','','','t','sin_sesiones',0)")
        gaps = daily_report._festival_gaps(conn, dt.date(2026, 11, 14))
        self.assertEqual([(g['name'], g['sessions'], g['state']) for g in gaps], [('Festival Bressolet', 3, 'web sin programa')])


if __name__ == '__main__':
    unittest.main()

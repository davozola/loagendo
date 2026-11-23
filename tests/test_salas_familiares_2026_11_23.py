"""SAT! Sant Andreu Teatre y La Puntual (23-11-2026): agendas leídas con reglas."""
import datetime as dt
import json
import unittest
from src import ai_agenda

PUNTUAL = {'slug': 'la_puntual', 'name': 'La Puntual. Putxinel·lis de Barcelona', 'address': "Carrer d'Allada-Vermell 15", 'type': 'theatre',
           'urls': ['https://www.lapuntual.info/ca/programacio/'], 'reglas': 'calendario_funciones', 'familia': True}
ARR = [{'id': 1, 'type': 'espectacle', 'title': 'Clàssics', 'url': 'https://www.lapuntual.info/ca/espectacle/clasicos/', 'event_dates': ['11/28/2026'], 'event_hour': '12:00'},
       {'id': 2, 'type': 'espectacle', 'title': 'Clàssics', 'url': 'https://www.lapuntual.info/ca/espectacle/clasicos/', 'event_dates': ['11/28/2026'], 'event_hour': '18:00'},
       {'id': 3, 'type': 'espectacle', 'title': 'Patufet', 'url': 'https://www.lapuntual.info/ca/espectacle/patufet/', 'event_dates': ['05/22/2026'], 'event_hour': '18:00'}]
PAGE = '<html><body>' + 'Programació ' * 60 + '<script>var events_theme_arr = %s;</script></body></html>' % json.dumps(ARR)


class LaPuntual(unittest.TestCase):
    def test_funciones_del_calendario(self):
        res = ai_agenda.read_agenda(PUNTUAL, dt.date(2026, 11, 23), None, fetcher=lambda u, t: (200, u, PAGE), force=True)
        nodes = [n for n, _, _ in res['rules_nodes']]
        self.assertEqual([(n['name'], n['startDate'][:16], n.get('x_sessions')) for n in nodes], [('Clàssics', '2026-11-28T12:00', ['12:00', '18:00'])])
        rec = ai_agenda.rules_records(PUNTUAL, res['rules_nodes'])[0]
        self.assertEqual((rec['start'][:10], rec['time_text']), ('2026-11-28', '12:00 · 18:00'))


class SAT(unittest.TestCase):
    def test_sigue_las_obras_y_lee_sus_funciones(self):
        agenda = {'slug': 'sat_sant_andreu', 'name': 'SAT! Sant Andreu Teatre', 'address': 'Carrer de Neopàtria 54', 'type': 'theatre',
                  'urls': ['https://www.sat-teatre.cat/ca/programacio.html'],
                  'seguir': {'patron': r'^https://www\.sat-teatre\.cat/ca/p/c/\d+-[^/?#]+\.html$', 'max': 30, 'ficha': True, 'solo_fichas': True, 'solo_reglas': True}}
        act = 'https://www.sat-teatre.cat/ca/p/c/738-mac-mec-mic.html'
        ev = lambda s: '<script type="application/ld+json">%s</script>' % json.dumps({'@type': 'Event', 'name': 'MAC MEC MIC', 'url': act, 'startDate': s, 'endDate': s,
                     'location': {'@type': 'Place', 'name': 'SAT! Sant Andreu Teatre', 'address': {'addressLocality': 'Barcelona'}}, 'offers': {'price': 16, 'availability': 'https://schema.org/InStock'}})
        pages = {agenda['urls'][0]: '<html><body>' + 'Programació ' * 60 + '<a href="%s">MAC MEC MIC</a><a href="%s?goto=funcions">Funcions</a></body></html>' % (act, act),
                 act: '<html><body>MAC MEC MIC' + ev('2026-11-28T10:30:00+01:00') + ev('2026-11-28T12:30:00+01:00') + ev('2026-11-28T16:30:00+01:00') + '</body></html>'}
        calls = []
        def fetch(u, t): calls.append(u); return (200, u, pages.get(u, ''))
        res = ai_agenda.read_agenda(agenda, dt.date(2026, 11, 23), None, fetcher=fetch, force=True)
        nodes = [n for n, _, _ in res['rules_nodes']]
        self.assertEqual(len(nodes), 1); self.assertEqual(nodes[0]['x_sessions'], ['10:30', '12:30', '16:30'])
        self.assertNotIn(act + '?goto=funcions', calls)


if __name__ == '__main__':
    unittest.main()

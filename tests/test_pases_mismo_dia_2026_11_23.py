"""Varios pases del mismo acto el mismo día, cada uno con su schema.org/Event (23-11-2026, L'Autèntica, «El sol i la lluna»)."""
import datetime as dt
import json
import unittest
from src import ai_agenda
from src.venue_feeds import merge_same_day, record_from_jsonld

URL = 'https://www.lautenticateatro.com/ca/cartellera/c/464-el-sol-i-la-lluna.html'
def ev(start, sold=False):
    return {'@type': 'Event', 'name': 'El sol i la lluna', 'url': URL, 'startDate': start, 'endDate': start,
            'offers': {'@type': 'Offer', 'price': 13, 'availability': 'https://schema.org/' + ('SoldOut' if sold else 'InStock')}}
NODES = [ev('2026-11-27T18:00:00+01:00'), ev('2026-11-28T10:30:00+01:00'), ev('2026-11-28T12:00:00+01:00'),
         ev('2026-11-28T17:00:00+01:00', True), ev('2026-11-29T10:30:00+01:00', True)]


class PasesMismoDia(unittest.TestCase):
    def test_un_nodo_por_dia_con_todas_las_horas(self):
        out = [n for _, n in merge_same_day([('', n) for n in NODES])]
        self.assertEqual([n['startDate'][:16] for n in out], ['2026-11-27T18:00', '2026-11-28T10:30', '2026-11-29T10:30'])
        self.assertEqual(out[1]['x_sessions'], ['10:30', '12:00', '17:00'])
        self.assertNotIn('x_sessions', out[0])
        self.assertIn('InStock', out[1]['offers']['availability'])   # quedan pases: el día no está agotado
        self.assertIn('SoldOut', out[2]['offers']['availability'])

    def test_la_ficha_lleva_los_tres_pases(self):
        venue = {'slug': 'ia_lautentica', 'name': "L'Autèntica Teatre", 'type': 'theatre', 'address': 'Carrer de Martí 18'}
        node = [n for _, n in merge_same_day([('', n) for n in NODES])][1]
        rec = record_from_jsonld(venue, node, URL)
        self.assertEqual(rec['time_text'], '10:30 · 12:00 · 17:00')

    def test_agenda_con_schema(self):
        body = '<html><body>' + ''.join('<script type="application/ld+json">%s</script>' % json.dumps(n) for n in NODES) + '</body></html>'
        nodes = ai_agenda.schema_nodes(body, {'slug': 'lautentica', 'name': "L'Autèntica Teatre"}, dt.date(2026, 11, 23))
        self.assertEqual(len(nodes), 3)


if __name__ == '__main__':
    unittest.main()

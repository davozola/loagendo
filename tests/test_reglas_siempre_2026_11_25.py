"""Huella de las agendas con lector de reglas (25-11-2026, Antic Teatre y La Puntual)."""
import datetime as dt
import sqlite3
import unittest
from src import ai_agenda
from tests.test_cartelera_dias_semana_2026_11_24 import AGENDA, art


class ReglasSiempre(unittest.TestCase):
    def test_cambia_lo_leido_con_el_texto_igual(self):
        page = '<html><body>' + 'Programació ' * 60 + art('Dj', 26, '20:00', 'DVOYE', 'dvoye') + '</body></html>'
        conn = sqlite3.connect(':memory:'); ai_agenda.initialize(conn)
        first = ai_agenda.read_agenda(AGENDA, dt.date(2026, 11, 24), None, fetcher=lambda u, t: (200, u, page), force=True)
        page = page.replace('20:00', '21:00')
        conn.execute('INSERT INTO ai_agenda_pages(slug,url,text_hash,checked_at) VALUES(?,?,?,?)', (AGENDA['slug'], AGENDA['urls'][0], first['pages'][0]['hash'], '2026-11-24'))
        again = ai_agenda.read_agenda(AGENDA, dt.date(2026, 11, 24), None, fetcher=lambda u, t: (200, u, page), conn=conn)
        self.assertFalse(again['unchanged'])
        self.assertEqual(len(again['rules_nodes']), 1)

    def test_el_lector_cambia_la_huella(self):
        page = '<html><body>' + 'Programació ' * 60 + art('Dj', 26, '20:00', 'DVOYE', 'dvoye') + '</body></html>'
        a = ai_agenda.read_agenda(AGENDA, dt.date(2026, 11, 24), None, fetcher=lambda u, t: (200, u, page), force=True)['pages'][0]['hash']
        b = ai_agenda.read_agenda({k: v for k, v in AGENDA.items() if k != 'reglas'}, dt.date(2026, 11, 24), None, fetcher=lambda u, t: (200, u, page), force=True, requester=lambda *x, **k: {'content': []})['pages'][0]['hash']
        self.assertNotEqual(a, b)


if __name__ == '__main__':
    unittest.main()

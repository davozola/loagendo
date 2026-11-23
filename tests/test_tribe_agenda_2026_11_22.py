"""Agenda leída de la API de The Events Calendar (22-11-2026, Moog)."""
import datetime as dt
import json
import unittest
from src import ai_agenda

API = 'https://moogbarcelona.com/wp-json/tribe/events/v1/events?per_page=50'
EV = {'title': 'Uroz', 'start_date': '2026-11-23 23:59:00', 'end_date': '2026-11-24 06:00:00', 'url': 'https://moogbarcelona.com/esdeveniment/uroz-28/', 'cost': '8€',
      'venue': {'venue': 'Moog', 'address': "Carrer de l'Arc del Teatre 3", 'city': 'Barcelona'}}
AGENDA = {'slug': 'moog', 'name': 'Moog', 'address': "Carrer de l'Arc del Teatre 3, 08002 Barcelona", 'type': 'music', 'urls': [API], 'reglas': 'tribe_rest'}


class AgendaTribe(unittest.TestCase):
    def read(self, data):
        return ai_agenda.read_agenda(AGENDA, dt.date(2026, 11, 22), None, fetcher=lambda u, t: (200, u, json.dumps(data)), force=True)

    def test_actos_de_la_api(self):
        res = self.read({'events': [EV, {**EV, 'title': 'Pasado', 'start_date': '2026-11-01 23:59:00', 'end_date': '2026-11-02 06:00:00'}], 'total': 2, 'total_pages': 1})
        nodes = [n for n, _, _ in res['rules_nodes']]
        self.assertEqual([n['name'] for n in nodes], ['Uroz'])
        rec = ai_agenda.rules_records(AGENDA, res['rules_nodes'])[0]
        self.assertEqual((rec['title'], rec['start'][:10], rec['end'][:10], rec['time_text'], rec['url']), ('Uroz', '2026-11-23', '2026-11-23', '23:59', EV['url']))

    def test_mas_de_una_pagina_no_toma_nada(self):
        res = self.read({'events': [EV], 'total': 60, 'total_pages': 2})
        self.assertFalse(res.get('rules_nodes'))
        self.assertTrue(any(p.get('error') for p in res['pages']))


if __name__ == '__main__':
    unittest.main()

"""Horario de la página del acto guardado (22-11-2026): CaixaForum y CosmoCaixa responden 403 a muchas páginas de acto."""
import datetime as dt
import json
import sqlite3
import unittest
from src import ai_agenda
from tests.test_horario_ficha_2026_11_16 import PAGE, LIST, ACT

TEXT = 'Sábados: de 11 a 14 h y de 17 a 20 h · Domingos y festivos: de 11 a 14 h'
ACT2 = ACT.replace('rascacielos', 'otro-taller')


class HorarioGuardado(unittest.TestCase):
    def setUp(self):
        nodes = [{'@type': 'EducationEvent', 'name': n, 'startDate': '2026-09-19', 'endDate': '2026-12-13', 'url': u} for n, u in (('Rascacielos', ACT), ('Otro', ACT2))]
        old = ai_agenda.RULE_READERS.get('tarjetas')
        ai_agenda.RULE_READERS['tarjetas'] = lambda body, agenda, today, url: [dict(x) for x in nodes]
        self.addCleanup(lambda: ai_agenda.RULE_READERS.__setitem__('tarjetas', old))
        self.agenda = {'slug': 'caixaforum', 'name': 'CaixaForum Barcelona', 'reglas': 'tarjetas', 'urls': [LIST], 'horario_ficha': 5}
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('CREATE TABLE source_records(source TEXT, id TEXT, raw_json TEXT)')
        self.calls = []

    def store(self, read):
        raw = {'ai_agenda': {'horario_de': ACT, 'quotes': {'horario': TEXT}, **({'horario_leido': read} if read else {})}}
        self.conn.execute('INSERT INTO source_records VALUES(?,?,?)', ('venue_ia_caixaforum', 'x', json.dumps(raw)))

    def read(self, status):
        def fetcher(u, t):
            self.calls.append(u)
            return (200, u, '<html><body>' + 'lista ' * 50 + '</body></html>') if u == LIST else (status, u, PAGE if status == 200 else '')
        res = ai_agenda.read_agenda(self.agenda, dt.date(2026, 11, 22), None, fetcher=fetcher, conn=self.conn, force=True)
        return {n['url']: n for n, _, _ in res['rules_nodes']}

    def test_si_la_pagina_da_403_se_mantiene_el_ultimo(self):
        self.store('2026-11-01')
        nodes = self.read(403)
        self.assertEqual(nodes[ACT]['x_schedule'], TEXT)
        self.assertNotIn('x_schedule', nodes[ACT2])

    def test_tras_varios_403_seguidos_no_se_piden_mas(self):
        old = ai_agenda.HORARIO_PARADA; ai_agenda.HORARIO_PARADA = 1
        self.addCleanup(lambda: setattr(ai_agenda, 'HORARIO_PARADA', old))
        self.read(403)
        self.assertEqual(sum(u != LIST for u in self.calls), 1)

    def test_horario_reciente_sin_volver_a_pedir(self):
        self.store('2026-11-20')
        nodes = self.read(200)
        self.assertEqual(nodes[ACT]['x_schedule'], TEXT)
        self.assertNotIn(ACT, self.calls)
        self.assertEqual(nodes[ACT2]['x_schedule_read'], '2026-11-22')

    def test_la_ficha_guarda_la_fecha_de_lectura(self):
        agenda = {'slug': 'caixaforum', 'name': 'CaixaForum Barcelona', 'reglas': 'tarjetas'}
        node = {'@type': 'EducationEvent', 'name': 'Rascacielos', 'startDate': '2026-09-19', 'endDate': '2026-12-13', 'url': ACT,
                'location': {'@type': 'Place', 'name': 'CaixaForum Barcelona', 'address': {'addressLocality': 'Barcelona'}}, 'x_schedule': TEXT, 'x_schedule_read': '2026-11-22'}
        rec = ai_agenda.rules_records(agenda, [(node, LIST, 'h')])[0]
        self.assertEqual(rec['raw']['ai_agenda']['horario_leido'], '2026-11-22')


if __name__ == '__main__':
    unittest.main()

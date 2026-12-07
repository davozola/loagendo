"""Agenda en pausa por bloqueo: se prueba cada día y el parte dice si sigue (2-12-2026, Fundació Miró)."""
import json
import tempfile
import unittest
from pathlib import Path
from src import ai_agenda, daily_report

MIRO = {'slug': 'fundacio_miro', 'name': 'Fundació Joan Miró', 'activa': True, 'pausa_hasta': '2026-12-16', 'vigilar_bloqueo': True,
        'urls': ['https://www.fmirobcn.org/ca/totes-les-activitats/']}


class VigilarBloqueo(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / 'bloqueos.json'

    def test_sigue_bloqueada(self):
        got = ai_agenda.probe_blocked([MIRO], '2026-12-03', fetcher=lambda u, t: (403, u, '<title>Just a moment...</title> challenges.cloudflare.com'), path=self.path)
        self.assertEqual(got, set())
        log = json.loads(self.path.read_text())['fundacio_miro']
        self.assertEqual((log['status'], log['note'], log['blocked_since']), (403, 'comprobación de Cloudflare', '2026-12-03'))
        ai_agenda.probe_blocked([MIRO], '2026-12-04', fetcher=lambda u, t: (403, u, 'challenge'), path=self.path)
        self.assertEqual(json.loads(self.path.read_text())['fundacio_miro']['blocked_since'], '2026-12-03')

    def test_vuelve_a_responder(self):
        self.assertEqual(ai_agenda.probe_blocked([MIRO], '2026-12-05', fetcher=lambda u, t: (200, u, '<html>ok</html>'), path=self.path), {'fundacio_miro'})
        self.assertEqual(ai_agenda.probe_blocked([dict(MIRO, pausa_hasta='2026-12-01')], '2026-12-05', fetcher=lambda u, t: (200, u, ''), path=self.path), set())

    def test_en_el_parte(self):
        ai_agenda.probe_blocked([MIRO], '2026-12-03', fetcher=lambda u, t: (403, u, 'challenge'), path=self.path)
        old = ai_agenda.load_agendas; ai_agenda.load_agendas = lambda: [MIRO]
        self.addCleanup(lambda: setattr(ai_agenda, 'load_agendas', old))
        import datetime as dt
        blocks = daily_report._blocks(self.path, dt.date.today())
        self.assertEqual(blocks[0]['slug'], 'fundacio_miro')


if __name__ == '__main__':
    unittest.main()

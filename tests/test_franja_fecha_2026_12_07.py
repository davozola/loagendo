"""7-12-2026, Disseny Market: «11, 12 i 13 de desembre, de 10 a 20 h» daba el acto sin hora; vale la de inicio."""
import datetime as dt
import unittest

from src.ai_agenda import verify

TEXT = ("Disseny Market Barcelona\nPrimer cap de setmana:\n11, 12 i 13 de desembre, de 10 a 20 h.\n"
        "Segon cap de setmana:\n18, 19 i 20 de desembre, de 10.30 a 20 h.\nPreus: 1,5 €")
TODAY = dt.date(2026, 12, 7)


class FranjaTest(unittest.TestCase):
    def test_franja_detras_de_la_lista(self):
        item = {'titulo': 'Disseny Market Barcelona', 'sesiones': [{'fecha': '2026-12-11', 'cita_fecha': '11, 12 i 13 de desembre'},
                                                                  {'fecha': '2026-12-19', 'cita_fecha': '18, 19 i 20 de desembre'}]}
        act, _ = verify(item, TEXT, [], TODAY, whole_page=True)
        self.assertEqual(act['sesiones'], [('2026-12-11', '10:00'), ('2026-12-19', '10:30')])

    def test_franja_dentro_de_la_cita(self):
        item = {'titulo': 'Disseny Market Barcelona', 'sesiones': [{'fecha': '2026-12-12', 'cita_fecha': 'Primer cap de setmana:\n11, 12 i 13 de desembre, de 10 a 20 h.'}]}
        act, _ = verify(item, TEXT, [], TODAY, whole_page=True)
        self.assertEqual(act['sesiones'], [('2026-12-12', '10:00')])

    def test_sin_franja_sigue_sin_hora(self):
        text = "Club Llegim el Museu\n27 de gener, 24 de febrer\nInscripció prèvia"
        item = {'titulo': 'Club Llegim el Museu', 'sesiones': [{'fecha': '2027-01-27', 'cita_fecha': '27 de gener'}]}
        act, _ = verify(item, text, [], TODAY, whole_page=True)
        self.assertEqual(act['sesiones'], [('2027-01-27', '')])


if __name__ == '__main__':
    unittest.main()

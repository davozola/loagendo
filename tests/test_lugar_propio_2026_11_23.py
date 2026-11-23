"""Agenda que es la página de un recinto (23-11-2026, Cicle Mostra'T en el centre cívic Parc Sandaru)."""
import datetime as dt
import unittest
from src import ai_agenda

TEXT = ('CC Parc Sandaru. Agenda. ' + 'Altres activitats del centre. ' * 80 +
        'ESCÈNIC presenta: Berenguera de Maria Jover. Divendres 27 de novembre a les 19 h. Entrada lliure.')
ITEM = {'titulo': 'ESCÈNIC presenta: Berenguera de Maria Jover', 'sala': 'CC Parc Sandaru',
        'sesiones': [{'fecha': '2026-11-27', 'cita_fecha': 'Divendres 27 de novembre', 'hora': '19:00', 'cita_hora': 'a les 19 h'}]}
LUGAR = {'name': 'Centre Cívic Parc Sandaru', 'address': 'Buenaventura Muñoz amb Nàpols, Barcelona', 'alias': ['CC Parc Sandaru']}


class LugarPropio(unittest.TestCase):
    def test_sin_lugar_se_descarta(self):
        act, why = ai_agenda.verify(dict(ITEM), TEXT, [], dt.date(2026, 11, 23), other_places=True, own_name="Cicle 'Mostra'T")
        self.assertIsNone(act); self.assertIn('lugar que no está junto al acto', why[0])

    def test_con_lugar_entra_con_sus_datos(self):
        act, why = ai_agenda.verify(dict(ITEM), TEXT, [], dt.date(2026, 11, 23), other_places=True, own_name="Cicle 'Mostra'T", own_place=LUGAR)
        self.assertIsNotNone(act, why)
        self.assertEqual(act['sala'], {'name': 'Centre Cívic Parc Sandaru', 'address': 'Buenaventura Muñoz amb Nàpols, Barcelona'})

    def test_otro_lugar_sigue_igual(self):
        act, why = ai_agenda.verify({**ITEM, 'sala': 'Sala Beckett'}, TEXT, [], dt.date(2026, 11, 23), other_places=True, own_name="Cicle 'Mostra'T", own_place=LUGAR)
        self.assertIsNone(act)


if __name__ == '__main__':
    unittest.main()

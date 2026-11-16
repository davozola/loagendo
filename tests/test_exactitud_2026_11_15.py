"""Auditoría de exactitud (15-11-2026): estado y horas que da la página del acto; precio sin mesas VIP."""
import unittest
from src.link_audit import page_times, page_state
from src.official_dates import _price_of

FILL = ' texto' * 120


class HorasDeLaPagina(unittest.TestCase):
    def test_formatos(self):
        self.assertEqual(page_times('<p>19:00–20:30</p><p>a les 21 h</p>'), ['19:00', '20:30', '21:00'])
        self.assertEqual(page_times('<p>20.00 h</p>'), ['20:00'])
        self.assertEqual(page_times('<p>Doors 8:00 PM · Show 9:30 pm</p>'), ['20:00', '21:30'])

    def test_no_toma_fechas_ni_duraciones(self):
        self.assertEqual(page_times('<p>18.11.2026 · durada 1 h 30 · 2 h</p>'), [])

    def test_muchas_horas_es_un_listado(self):
        self.assertEqual(page_times(''.join(f'<li>{h}:00</li>' for h in range(10, 14))), [])


class EstadoDeLaPagina(unittest.TestCase):
    def test_aplazado_junto_al_titulo(self):
        self.assertEqual(page_state('<h1>Lagos</h1><p>Aplazado al 9 de marzo de 2027</p>', 'Lagos')[0], 'aplazado')

    def test_agotado(self):
        self.assertEqual(page_state('<h1>Radio Free Alice</h1><p>SOLD OUT</p>', 'Radio Free Alice')[0], 'agotado')

    def test_aviso_lejos_es_de_otro_acto(self):
        self.assertIsNone(page_state('<h1>Radio Free Alice</h1>' + FILL + '<p>Otro concierto: sold out</p>', 'Radio Free Alice'))


class PrecioSinReservados(unittest.TestCase):
    def test_aparta_vip(self):
        offers = [{'name': 'Entrada', 'price': '12'}, {'name': 'MESA VIP 5 PAX', 'price': '180'}, {'name': 'Lounge VIP', 'price': '300'}]
        self.assertEqual(_price_of(offers)[0], '12 €')

    def test_solo_vip_se_queda(self):
        self.assertEqual(_price_of([{'name': 'Mesa VIP', 'price': '180'}])[0], '180 €')


if __name__ == '__main__':
    unittest.main()

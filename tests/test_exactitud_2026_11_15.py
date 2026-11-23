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


class ICalOpenData(unittest.TestCase):
    def test_utc_a_hora_local(self):
        from src.opendata_bcn import wallclock_or_utc
        ics = "DTSTART:20261217T183000Z\r\nDTSTART:20270130T110000Z\r\n"
        self.assertEqual(wallclock_or_utc(ics, {'19:30', '12:00'}), [('2026-12-17', '19:30'), ('2027-01-30', '12:00')])
        self.assertEqual(wallclock_or_utc(ics, set()), [('2026-12-17', '19:30'), ('2027-01-30', '12:00')])

    def test_hora_local_antigua(self):
        from src.opendata_bcn import wallclock_or_utc
        self.assertEqual(wallclock_or_utc("DTSTART:20261123T190000Z", {'19:00'}), [('2026-11-23', '19:00')])


class AvisoEnElEncabezado(unittest.TestCase):
    def test_cancelado(self):
        from src.link_audit import head_state
        self.assertEqual(head_state('<h1>CANCELADO: La Rauxa</h1>', 'La Rauxa')[0], 'cancelado')
        self.assertIsNone(head_state('<h1>La Rauxa</h1><p>cancelado</p>', 'La Rauxa'))
        self.assertIsNone(head_state('<h1>[NOVA DATA] Jah Khalib</h1>', 'Jah Khalib'))


class LiceuDesfase(unittest.TestCase):
    def test_desfase_doble(self):
        import json, datetime as dt
        from src.venue_feeds import liceu_json_nodes
        ep = lambda s: int(dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp())
        data = {"productions": {"1": {"title": {"ca": "Celebrar el Lliure"}, "url": {"ca": "/ca/x"}, "sessions": [{"date": ep("2026-11-28T17:00")}, {"date": ep("2027-04-14T15:30")}]}}}
        nodes, _ = liceu_json_nodes({"name": "Liceu", "feed": {"url": "u", "desfase_doble": True}}, fetcher=lambda u, t: (200, u, json.dumps(data)), today=dt.date(2026, 11, 18))
        self.assertEqual([n['startDate'] for _, n in nodes], ['2026-11-28T19:00', '2027-04-14T19:30'])

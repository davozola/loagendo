"""Precio de las fichas que no lo traen por sesión (15-11-2026, David): el del pase en la ficha de la sala (Phenomena) y la
tarifa general comprobada (Filmoteca, Zumzeig)."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path

from src import publish_static, venue_tariff, venue_text

# Forma real de phenomena-experience.com/index?pag=ficha&evento=76 (15-11-2026)
FICHA = ('<h2>PASES Y ENTRADAS</h2><div class="lineas-sesiones"> <div class=" linea-sesion cont-ses no-ico-info " id-ses="13764"><div class="fch-format" lang="cookie" '
         'format="Dddd dd/MM/yyyy">16/11/2026</div><div class="svg-blanco"> <div class="cont-iconografia icos-sesion"><svg viewBox="0 0 343 202"><path d="M267.6,25.5"/></svg></div></div>'
         '<div class="grupo normal lan-null" aforo="419" dispo="331" ocup="21"><div>20:25h</div><div class="precio">12€</div></div></div>'
         '<div class=" linea-sesion cont-ses " id-ses="13765"><div class="fch-format">18/11/2026</div><div class="grupo"><div>17:00h</div><div class="precio">9€</div></div></div>'
         '<div class=" linea-sesion cont-ses " id-ses="13766"><div class="fch-format">18/11/2026</div><div class="grupo"><div>20:30h</div><div class="precio">12€</div></div></div></div>')
# Forma de filmoteca.cat/web/ca/informacio-practica y zumzeigcine.coop/mes-informacio/tarifes/
FILMO = '<h3>Projeccions</h3><table><tr><td>Entrada individual*</td><td>4&nbsp;€</td></tr><tr><td>Entrada reduïda</td><td>3 €</td></tr></table><h3>Altres esdeveniments</h3><table><tr><td>Entrada individual</td><td>10 €</td></tr></table>'
TARIFA = {'fuente': 'venue_ia_filmoteca', 'etiqueta': '4 € (entrada individual, projeccions) · 3 € (reduïda)', 'url': 'https://www.filmoteca.cat/web/ca/informacio-practica',
          'comprobar': [['Entrada individual', '4 €'], ['Entrada reduïda', '3 €']]}
NOW = dt.datetime(2026, 11, 15, 18, tzinfo=dt.timezone.utc)


class PrecioDelPase(unittest.TestCase):
    def test_precio_del_dia(self):
        self.assertEqual(venue_text.session_price(FICHA, '2026-11-16'), '12 €')
        self.assertEqual(venue_text.session_price(FICHA, '2026-11-18', '17:00'), '9 €')
        self.assertEqual(venue_text.session_price(FICHA, '2026-11-18'), '')   # dos pases con precios distintos y sin hora: ninguno
        self.assertEqual(venue_text.session_price(FICHA, '2026-11-20'), ''); self.assertEqual(venue_text.session_price('', '2026-11-16'), '')


class TarifaGeneral(unittest.TestCase):
    def setUp(self):
        from mvp import catalog
        from src.pipeline import connect
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / 't.sqlite3'); catalog.initialize(self.conn)
        self.page = FILMO

    def tearDown(self): self.conn.close(); self.tmp.cleanup()

    def fetch(self, url, timeout): return 200, url, self.page

    def test_la_tarifa_se_muestra_solo_si_sigue_en_la_pagina(self):
        self.assertEqual(venue_tariff.holds(FILMO, TARIFA['comprobar']), '')
        self.assertEqual(venue_tariff.verify(self.conn, self.fetch, NOW, [TARIFA]), {'venue_ia_filmoteca': 'ok'})
        got = venue_tariff.tariff_for(self.conn, ['guiabcn', 'venue_ia_filmoteca'], NOW)
        self.assertEqual((got['label'], got['url']), (TARIFA['etiqueta'], TARIFA['url']))
        # Caduca si no se ha podido comprobar hace poco.
        self.assertIsNone(venue_tariff.tariff_for(self.conn, ['venue_ia_filmoteca'], NOW + dt.timedelta(days=venue_tariff.MAX_AGE_DAYS + 1)))
        # La sala sube el precio: deja de mostrarse y se abre un aviso.
        self.page = FILMO.replace('4&nbsp;€', '5 €')
        self.assertEqual(venue_tariff.verify(self.conn, self.fetch, NOW, [TARIFA]), {'venue_ia_filmoteca': 'cambiada'})
        self.assertIsNone(venue_tariff.tariff_for(self.conn, ['venue_ia_filmoteca'], NOW))
        self.assertEqual(self.conn.execute("SELECT kind FROM source_alerts WHERE source='venue_ia_filmoteca' AND resolved_at IS NULL").fetchone()[0], 'TARIFF_CHANGED')
        # Una página que no responde no borra lo que había.
        self.page = FILMO; venue_tariff.verify(self.conn, self.fetch, NOW, [TARIFA])
        self.assertEqual(venue_tariff.verify(self.conn, lambda u, t: (403, u, ''), NOW, [TARIFA]), {'venue_ia_filmoteca': 'http_403'})
        self.assertIsNotNone(venue_tariff.tariff_for(self.conn, ['venue_ia_filmoteca'], NOW))

    def test_el_importe_de_otra_linea_no_vale(self):
        self.assertTrue(venue_tariff.holds('<p>Entrada individual</p>' + '<p>relleno</p>' * 30 + '<p>4 €</p>', [['Entrada individual', '4 €']]))
        self.assertEqual(venue_tariff.holds('<li>7,50€: entrada ordinària</li><li>5,50€: Dimecres no festius</li>', [['7,50€', 'entrada ordinària'], ['5,50 €', 'dimecres no festius']]), '')

    def test_en_la_ficha(self):
        # Comprobada ahora: la ficha usa la tarifa de los últimos días contados desde hoy (22-11-2026: con NOW fijo, la prueba caducaba).
        venue_text.initialize(self.conn); venue_tariff.verify(self.conn, self.fetch, dt.datetime.now(dt.timezone.utc), [TARIFA])
        venue_text._save(self.conn, 'venue_ia_phenomena', 'p1', 'precio', 'https://phenomena-experience.com/index?pag=ficha&evento=76', '12 €', 'ok', FICHA)
        film = {'is_free': False, 'price_label': None, 'price_text': ''}
        publish_static._price_from_venue(self.conn, {'key': 'venue_ia_phenomena:p1', 'also_in': []}, film)
        self.assertEqual((film['price_label'], film['price_source']), ('12 €', 'ficha_sala')); self.assertNotIn('tarifa', film)
        filmo = {'is_free': False, 'price_label': None, 'price_text': ''}
        publish_static._price_from_venue(self.conn, {'key': 'guiabcn:9', 'also_in': ['venue_ia_filmoteca:f1']}, filmo)
        self.assertEqual(filmo['tarifa']['label'], TARIFA['etiqueta']); self.assertIsNone(filmo['price_label'])   # no pasa por precio del acto
        with_price = {'is_free': False, 'price_label': '10 €', 'price_text': '10 €'}
        publish_static._price_from_venue(self.conn, {'key': 'venue_ia_filmoteca:f2', 'also_in': []}, with_price)
        self.assertNotIn('tarifa', with_price)
        free = {'is_free': True, 'price_label': None, 'price_text': ''}
        publish_static._price_from_venue(self.conn, {'key': 'venue_ia_filmoteca:f3', 'also_in': []}, free); self.assertNotIn('tarifa', free)

    def test_la_configuracion_real(self):
        tariffs = venue_tariff.load()
        self.assertEqual({t['fuente'] for t in tariffs}, {'venue_ia_filmoteca', 'venue_ia_zumzeig'})
        for t in tariffs: self.assertTrue(t['url'].startswith('https://') and t['comprobar'] and t['etiqueta'])


if __name__ == '__main__':
    unittest.main()

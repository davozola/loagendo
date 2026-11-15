"""SEO técnico (14-11-2026): páginas de un día con pocos actos fuera del índice y marcado Event de la ficha
(rango de precios, localidad por distrito, agotado). Auditoría: docs del proyecto, claude/seo-tecnico-2026-11-14.md."""
import datetime as dt
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from src import landings

ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 11, 14)


def _day(n):
    return {'items': [{'s': 'guiabcn', 'i': str(k), 't': f'Acto {k}', 'a': '2026-12-20', 'b': '2026-12-20', 'tm': '19:00', 'v': 'Sala', 'c': 'musica'} for k in range(n)]}


class PaginasDeDia(unittest.TestCase):
    def test_dia_con_pocos_actos_no_va_al_sitemap(self):
        self.assertNotIn('/dia/2026-12-20', landings.indexable_paths(TODAY, {'2026-12-20': _day(landings.DAY_MIN - 1)}))
        self.assertIn('/dia/2026-12-20', landings.indexable_paths(TODAY, {'2026-12-20': _day(landings.DAY_MIN)}))

    def test_las_paginas_fijas_siguen_con_un_acto(self):
        page = {'base': '/conciertos'}
        self.assertTrue(landings._enough(page, '<ul><li>x</li></ul>'))
        self.assertFalse(landings._enough(page, '<p>nada</p>'))
        self.assertFalse(landings._enough({'base': '/dia/2026-12-20'}, '<ul><li>x</li></ul>'))


@unittest.skipUnless(shutil.which('node'), 'sin node')
class MarcadoEvent(unittest.TestCase):
    def run_js(self, body):
        src = (ROOT / 'functions' / 'e' / '[[path]].js').read_text(encoding='utf-8').replace('export async function onRequest', 'async function onRequest')
        out = subprocess.run(['node', '--input-type=module', '-e', src + '\n' + body], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_rango_de_precios(self):
        got = self.run_js("console.log(JSON.stringify(['Entrada general de: 20 a 58 € (+ despeses de gestió)', 'Anticipades: 12-14 €', '2x1 a 10 €', 'A partir de 3 anys · 12 €'].map(euros)))")
        self.assertEqual(got, [[20, 58], [12, 14], [10], [12]])

    def test_localidad_y_agotado(self):
        got = self.run_js("const c = {t: 'X', a: '2027-04-23', b: '2027-04-23', tm: '20:30', v: 'Sala', ad: 'Rbla. dels Estudis, 115'};"
                          "console.log(JSON.stringify([eventLd(c, {district: 'Ciutat Vella', price_text: 'de 20 a 58 €', sold_out: {dias: []}}, 'u', 'https://ontoca.com', 'd'),"
                          " eventLd(c, {district: 'Sitges', price_text: '10 €', sold_out: {dias: ['2027-05-01']}}, 'u', 'https://ontoca.com', 'd')]))")
        self.assertEqual(got[0]['location']['address']['addressLocality'], 'Barcelona')
        self.assertEqual(got[0]['offers'], {'@type': 'AggregateOffer', 'lowPrice': 20, 'highPrice': 58, 'priceCurrency': 'EUR', 'availability': 'https://schema.org/SoldOut'})
        self.assertNotIn('addressLocality', got[1]['location']['address'])
        self.assertNotIn('availability', got[1]['offers'])


if __name__ == '__main__':
    unittest.main()

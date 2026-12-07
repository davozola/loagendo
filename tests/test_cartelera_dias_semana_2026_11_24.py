"""Cartelera con día de la semana y número del día, sin mes (24-11-2026, Antic Teatre)."""
import datetime as dt
import json
import unittest
from pathlib import Path
from src import ai_agenda

AGENDA = {'slug': 'antic_teatre', 'name': 'Antic Teatre', 'address': 'C Verdaguer i Callís 12, Barcelona', 'type': 'theatre',
          'urls': ['https://www.anticteatre.com/programacio/'], 'reglas': 'cartelera_dias_semana'}
def art(w, d, time, title, slug):
    return ('<article class="hcalendar event"><header class="entry-header"><div class="row"><div class="col col-1"><span class="entry-day-week"> %s. </span> '
            '<span class="entry-day-num"> %02d </span></div><div class="col col-2"><div class="entry-meta"><span class="entry-time">%s</span></div> '
            '<a href="https://www.anticteatre.com/events/event/%s" class="entry-link" title="%s"><div class="entry-author"><span>Cia</span></div> '
            '<h3 class="entry-title"><span>%s</span></h3></a></div><div class="col col-3"><div class="entry-tickets"> <a href="https://tickets.oneboxtds.com/x/1" target="_blank"> Entrades </a></div></div></div></header></article>') % (w, d, time, slug, title, title)


class Dates(unittest.TestCase):
    def test_lista_real_del_antic(self):
        items = [(ai_agenda._DOW[w.lower()], d) for w, d in json.loads(Path(__file__).with_name('datos_antic_2026_11_24.json').read_text())]
        got = ai_agenda._dies_dates(items, dt.date(2026, 11, 24))
        self.assertEqual((got[0], got[-1]), (dt.date(2026, 1, 15), dt.date(2026, 12, 20)))
        self.assertEqual(got[-20], dt.date(2026, 11, 21))

    def test_sin_cuadre_nada(self):
        self.assertIsNone(ai_agenda._dies_dates([(3, 26), (3, 27)], dt.date(2026, 11, 24)))


class Lectura(unittest.TestCase):
    def test_actos_con_hora(self):
        page = '<html><body>' + 'Programació ' * 60 + art('Dj', 26, '20:00', 'DVOYE', 'dvoye') + art('Dv', 27, '20:00', 'DVOYE', 'dvoye') \
               + art('Dm', 1, '20:00', 'PALLES GRATIS!', 'palles') + art('Dv', 4, '11:00', 'MOSTRA', 'mostra') + art('Dv', 4, '(((CircAntic))).', 'Estar en el aire', 'aire') + '</body></html>'
        res = ai_agenda.read_agenda(AGENDA, dt.date(2026, 11, 24), None, fetcher=lambda u, t: (200, u, page), force=True)
        nodes = [n for n, _, _ in res['rules_nodes']]
        self.assertEqual([(n['name'], n['startDate'][:16]) for n in nodes],
                         [('DVOYE', '2026-11-26T20:00'), ('DVOYE', '2026-11-27T20:00'), ('PALLES GRATIS!', '2026-12-01T20:00'), ('MOSTRA', '2026-12-04T11:00'), ('Estar en el aire', '2026-12-04')])


if __name__ == '__main__':
    unittest.main()

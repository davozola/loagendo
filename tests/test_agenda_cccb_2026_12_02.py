"""Calendario del CCCB leído con reglas (2-12-2026)."""
import datetime as dt
import unittest
from src import ai_agenda

AG = {'slug': 'cccb_calendari', 'name': 'CCCB', 'address': 'Carrer de Montalegre 5', 'type': 'culture', 'urls': ['https://www.cccb.org/ca/calendari'], 'reglas': 'agenda_cccb'}
def item(slug, title, time, kicker='Debats', text=''):
    return ('<li class="agenda-card-item js-agenda-item d-none"> <a href="https://www.cccb.org/ca/w/activitats/%s" title="%s"> <div class="agenda-card-item-container"> '
            '<div class="agenda-card-img"><picture><img alt="" src="/documents/%s.jpg" /></picture></div> <div class="agenda-card-description"> <div class="agenda-card-body"> '
            '<p class="agenda-card-pretitle hu-mobile"> <span>%s</span> </p> <p class="agenda-card-title">%s</p> <div class="agenda-card-text mp-formated-content"> %s </div> '
            '<span class="agenda-card-date-time">%s</span> </div> </div> </div> </a> </li>') % (slug, title, slug, kicker, title, text, time)
def day(n, *items):
    return '<div class="agenda-card-row"> <div class="agenda-card-date"> <span class="agenda-card-date-num">%02d</span> <span class="agenda-card-date-text">x</span> </div> <ul class="agenda-card-list">%s</ul></div>' % (n, ''.join(items))
PAGE = ('<html><body>' + 'Exposicions i Activitats ' * 30 + '<h2 class="mb-spacer-300 text-capitalize">desembre 2026</h2>'
        + day(1, item('vell', 'Acte passat', '18:00'))
        + day(2, item('picasso', 'Visita «Picasso i l’arquitectura»', '17:00', 'Amics CCCB', 'Activitat exclusiva per als Amics CCCB'), item('dubai', 'Dubai, el somni del segle XXI', '18:30'))
        + day(13, item('balla', 'Tot allò que balla', '11:00', 'Audiovisuals'), item('balla', 'Tot allò que balla', '17:00', 'Audiovisuals'))
        + '<h2 class="mb-spacer-300 text-capitalize">gener 2027</h2>' + day(18, item('xviii', 'El segle XVIII', '18:30', 'Cursos i tallers')) + '</body></html>')


class AgendaCCCB(unittest.TestCase):
    def test_actos(self):
        res = ai_agenda.read_agenda(AG, dt.date(2026, 12, 2), None, fetcher=lambda u, t: (200, u, PAGE), force=True)
        got = [(n['name'], n['startDate'][:16], n.get('x_sessions')) for n, _, _ in res['rules_nodes']]
        self.assertEqual(got, [('Dubai, el somni del segle XXI', '2026-12-02T18:30', None), ('Tot allò que balla', '2026-12-13T11:00', ['11:00', '17:00']),
                               ('El segle XVIII', '2027-01-18T18:30', None)])
        rec = ai_agenda.rules_records(AG, res['rules_nodes'])[0]
        self.assertEqual((rec['title'], rec['start'][:10], rec['time_text'], rec['url']), ('Dubai, el somni del segle XXI', '2026-12-02', '18:30', 'https://www.cccb.org/ca/w/activitats/dubai'))


if __name__ == '__main__':
    unittest.main()

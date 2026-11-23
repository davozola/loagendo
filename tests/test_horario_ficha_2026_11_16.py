"""Horario semanal de la página del acto (16-11-2026, «Rascacielos» de CaixaForum sin días ni horas)."""
import unittest
from src import ai_agenda
from src.guia_schedule import weekly_rows, schedule_by_day

PAGE = ('<h1>Rascacielos</h1><h2 class="horarios-actividad">Horarios</h2> <div class="activity-detail-block"> <p>Sábados, de 11 a 14 h y de 17 a 20 h</p>'
        ' <p>Domingos y festivos, de 11 a 14 h</p> </div><h2 class="duracion-actividad">Duración</h2><div class="activity-detail-block"><p>1 h</p></div>')
LIST = 'https://caixaforum.org/es/barcelona/familia'
ACT = 'https://caixaforum.org/es/barcelona/p/rascacielos-retos-de-altura-barcelona'


class BloqueHorarios(unittest.TestCase):
    def test_lee_el_bloque(self):
        text = ai_agenda.page_schedule(PAGE, '2026-09-19', '2026-12-13')
        self.assertEqual(text, 'Sábados: de 11 a 14 h y de 17 a 20 h · Domingos y festivos: de 11 a 14 h')
        self.assertEqual(schedule_by_day(weekly_rows(text), '2026-11-16', '2026-11-22'), {'2026-11-21': '11:00–14:00 · 17:00–20:00', '2026-11-22': '11:00–14:00'})

    def test_sin_forma_de_horario_nada(self):
        self.assertEqual(ai_agenda.page_schedule('<h2 class="horarios-actividad">Horarios</h2><div class="activity-detail-block"><p>Consulta las sesiones</p></div>'), '')
        self.assertEqual(ai_agenda.page_schedule('<p>Sábados, de 11 a 14 h</p>'), '')

    def test_la_ficha_lleva_el_horario(self):
        agenda = {'slug': 'caixaforum', 'name': 'CaixaForum Barcelona', 'address': 'Av. Francesc Ferrer i Guàrdia 6-8', 'reglas': 'tarjetas'}
        node = {'@type': 'EducationEvent', 'name': 'Rascacielos', 'startDate': '2026-09-19', 'endDate': '2026-12-13', 'url': ACT,
                'location': {'@type': 'Place', 'name': 'CaixaForum Barcelona', 'address': {'addressLocality': 'Barcelona'}}, 'x_schedule': ai_agenda.page_schedule(PAGE)}
        rec = ai_agenda.rules_records(agenda, [(node, LIST, 'h')])[0]
        self.assertEqual(rec['raw']['normalized']['time_text'], node['x_schedule'])
        self.assertEqual(rec['raw']['ai_agenda']['horario_de'], ACT)


if __name__ == '__main__':
    unittest.main()


class SigueLaPaginaDelActo(unittest.TestCase):
    def test_read_agenda(self):
        import datetime as dt
        node = {'@type': 'EducationEvent', 'name': 'Rascacielos', 'startDate': '2026-09-19', 'endDate': '2026-12-13', 'url': ACT}
        old = ai_agenda.RULE_READERS.get('tarjetas')
        ai_agenda.RULE_READERS['tarjetas'] = lambda body, agenda, today, url: [dict(node)]
        self.addCleanup(lambda: ai_agenda.RULE_READERS.__setitem__('tarjetas', old))
        pages = {LIST: '<html><body>' + 'lista ' * 50 + '</body></html>', ACT: PAGE}
        agenda = {'slug': 'caixaforum', 'name': 'CaixaForum Barcelona', 'reglas': 'tarjetas', 'urls': [LIST], 'horario_ficha': 5}
        res = ai_agenda.read_agenda(agenda, dt.date(2026, 11, 16), None, fetcher=lambda u, t: (200, u, pages[u]), force=True)
        self.assertEqual(res['rules_nodes'][0][0]['x_schedule'], 'Sábados: de 11 a 14 h y de 17 a 20 h · Domingos y festivos: de 11 a 14 h')


class HorarioQueNoCuadra(unittest.TestCase):
    def test_dias_de_la_semana(self):
        self.assertFalse(ai_agenda.schedule_checks("Del 13 d’octubre al 21 de desembre, els dilluns i els dimecres, a les 18 h", '2026-10-13', '2026-12-21'))
        self.assertTrue(ai_agenda.schedule_checks('Sábados: de 11 a 14 h y de 17 a 20 h · Domingos y festivos: de 11 a 14 h', '2026-09-19', '2026-12-13'))

    def test_sin_hora_no(self):
        self.assertFalse(ai_agenda.schedule_checks("Del 22 d’octubre al 21 de desembre, dissabtes, a les 16 h (cast.), i diumenges i festius, a les 16 h (cat.)", '2026-10-22', '2026-12-21'))

"""Medidas de la auditoría del motor (15-11-2026): tareas de IA aisladas, aviso al primer fallo y repaso de cobertura."""
import datetime as dt
import io
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from src import ai_assist, coverage_watch, source_watch

TODAY = dt.date(2026, 11, 16)   # lunes


class Base(unittest.TestCase):
    def setUp(self):
        from mvp import catalog
        from src.pipeline import connect
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / 't.sqlite3'); catalog.initialize(self.conn)
        from src.sync import initialize as init_sync
        from src.automation import initialize as init_auto
        init_sync(self.conn); init_auto(self.conn)

    def tearDown(self): self.conn.close(); self.tmp.cleanup()


class TareasAisladas(Base):
    def test_un_error_en_una_tarea_no_para_las_demas(self):
        calls = []

        def submit(conn, key, task, items, model, requester):
            calls.append(task)
            if task == 'estilo': raise urllib.error.HTTPError('https://api', 400, 'Bad Request', {}, io.BytesIO(b'{"error":{"message":"modelo desconocido"}}'))
            return None
        with mock.patch.object(ai_assist, 'load_key', lambda: 'k'), mock.patch.object(ai_assist, 'submit', submit), \
             mock.patch.object(ai_assist, 'collect', lambda *a, **k: (0, {})), mock.patch('mvp.catalog.all_events', lambda conn: []), \
             mock.patch('src.ai_select.ensure_ahead', lambda *a, **k: {'status': 'completed'}), mock.patch('src.ai_structure.run', lambda *a, **k: {'asked': 0}):
            out = ai_assist.run(self.conn, {'descripcion': False})
        self.assertEqual(out['status'], 'partial')
        self.assertIn('estilo', out['errors']); self.assertIn('HTTP 400', out['error']); self.assertIn('modelo desconocido', out['error'])
        self.assertIn('traduccion_en', calls); self.assertIn('estilo2', calls)   # lo que va después del error se hace igual
        self.assertEqual(out['selection'], {'status': 'completed'})


class AvisoAlPrimerFallo(Base):
    def runs(self, job, *statuses):
        from src.automation import initialize
        initialize(self.conn)
        for i, s in enumerate(statuses):
            self.conn.execute("INSERT INTO automation_runs(job_name,kind,started_at,finished_at,status,error) VALUES(?,?,?,?,?,?)", (job, 'ai', f'2026-11-15T0{i}:00:00+00:00', f'2026-11-15T0{i}:10:00+00:00', s, 'HTTP 400'))
        self.conn.commit()

    def alerts(self, config):
        source_watch.initialize(self.conn); opened, resolved = [], []
        source_watch.check_jobs(self.conn, config, dt.datetime(2026, 11, 15, 9, tzinfo=dt.timezone.utc), opened, resolved)
        return [r[0] for r in self.conn.execute("SELECT source FROM source_alerts WHERE kind='JOB_FAILING' AND resolved_at IS NULL")]

    def test_un_fallo_basta_si_el_trabajo_lo_pide(self):
        self.runs('ia-asistente', 'completed', 'partial'); self.runs('otro', 'completed', 'failed')
        config = {'jobs': [{'name': 'ia-asistente', 'kind': 'ai', 'fallos_para_avisar': 1}, {'name': 'otro', 'kind': 'x'}]}
        self.assertEqual(self.alerts(config), ['ia-asistente'])
        self.runs('ia-asistente', 'completed')
        self.assertEqual(self.alerts(config), [])


class Cobertura(Base):
    def test_agendas_sin_activar(self):
        agendas = [{'slug': 'a', 'name': 'Sala A', 'activa': True}, {'slug': 'b', 'name': 'Sala B', 'activa': False, 'nota': 'Pendiente de revisar la muestra'},
                   {'slug': 'c', 'name': 'Sala C', 'activa': False, 'descartada': 'Su robots.txt no permite leer la web'},
                   {'slug': 'd', 'name': 'Sala D', 'activa': False, 'descartada': 'La portada no da actos con fecha'},
                   {'slug': 'e', 'name': 'Festival E', 'activa': True, 'hasta': '2026-11-01', 'descartada': 'x'}]
        from src import ai_agenda
        ai_agenda.initialize(self.conn)
        data = coverage_watch.report(self.conn, TODAY, agendas=agendas)
        self.assertEqual([a['slug'] for a in data['sin_activar']], ['b', 'd'])
        text = ' '.join(coverage_watch.lines(data))
        self.assertIn('Sala D (La portada no da actos con fecha)', text); self.assertNotIn('Sala C', text)

    def test_solo_los_lunes_en_el_parte(self):
        from src import daily_report
        monday = daily_report.collect(self.conn, today=TODAY, matomo={})
        self.assertIsInstance(monday['cobertura'], list)
        self.assertIsNone(daily_report.collect(self.conn, today=TODAY + dt.timedelta(days=1), matomo={})['cobertura'])
        monday['cobertura'] = ['Agendas configuradas que no se leen (1): Sala D']
        self.assertIn('Repaso de cobertura', daily_report.render(monday)[1])


class LimpiezaConEtiquetasSinCerrar(unittest.TestCase):
    def test_un_svg_sin_cerrar_no_esconde_la_pagina(self):
        # Forma de tnc.cat/ca/temporada-2026-2027 (15-11-2026): un <svg> sin cerrar dentro de cada <nav>.
        from src import ai_agenda
        page = ('<html><body><nav><a href="/a">Menú</a><svg viewBox="0 0 1 1"><path d="M0"></nav>'
                '<article><h2><a href="/ca/tenet">Tenet</a></h2><p>Sala Tallers</p><p>19/11/2026 al 06/12/2026</p></article>'
                '<nav><svg><path d="M0"></nav><article><h2>La ràbia</h2><p>09/01/2027 al 31/01/2027</p></article></svg><footer>Avís legal</footer></body></html>')
        text, links = ai_agenda.clean(page, 'https://www.tnc.cat/ca/temporada-2026-2027')
        self.assertIn('Tenet', text); self.assertIn('19/11/2026 al 06/12/2026', text); self.assertIn('La ràbia', text)
        self.assertNotIn('Menú', text); self.assertNotIn('Avís legal', text)
        self.assertIn('https://www.tnc.cat/ca/tenet', links)


if __name__ == '__main__':
    unittest.main()

"""Estilo de música con IA en dos pasos (src/ai_style.py, 14-11-2026)."""
import json
import sqlite3
import unittest
from unittest import mock

from src import ai_assist, ai_style

DATA = {'titulo': 'Papa Orbe & Los Científicos Del Sabor', 'sala': 'Marula Café', 'cartel': [],
        'texto': 'Marula Café vuelve a convertirse en territorio de Son Cubano, Mambo, Boogaloo y Descarga.'}
EV = {'key': 'sala_marula:1', 'public_category': 'musica', 'title': DATA['titulo'], 'venue_names': ['Marula Café'], 'source_text': DATA['texto'],
      'lineup': [], 'end': '2026-12-01'}


def row(**kw):
    return {'n': 0, 'estilo': 'mundo', 'base': 'texto', 'cita': 'territorio de Son Cubano, Mambo', 'confianza': 0.9, **kw}


class ParseTests(unittest.TestCase):
    def test_estilo_con_cita_que_esta_en_los_datos(self):
        answer, conf, reason = ai_style.parse(row(), DATA)
        self.assertEqual(json.loads(answer), {'estilo': 'mundo', 'base': 'texto', 'cita': 'territorio de Son Cubano, Mambo'})
        self.assertEqual((conf, reason), (0.9, ''))
        self.assertTrue(ai_style.accepted(json.loads(answer), conf))

    def test_cita_inventada_o_sin_base_queda_sin_clasificar(self):
        answer, _, reason = ai_style.parse(row(estilo='tradicional', cita='música de raíz catalana'), DATA)
        self.assertEqual(json.loads(answer)['estilo'], ai_style.NONE); self.assertIn('cita', reason)
        answer, _, reason = ai_style.parse(row(base='ninguna', cita=''), DATA)
        self.assertEqual(json.loads(answer)['estilo'], ai_style.NONE); self.assertIn('sin base', reason)

    def test_por_artista_exige_el_nombre_en_la_ficha(self):
        data = {'titulo': 'Mishima', 'sala': 'Sala Apolo', 'cartel': ['Mishima'], 'texto': ''}
        ok = ai_style.parse(row(estilo='indie', base='artista', cita='Mishima'), data)
        self.assertEqual(json.loads(ok[0])['estilo'], 'indie')
        bad = ai_style.parse(row(estilo='indie', base='artista', cita='Love of Lesbian'), data)
        self.assertEqual(json.loads(bad[0])['estilo'], ai_style.NONE)

    def test_valores_fuera_de_la_lista_se_descartan_y_baja_confianza_no_se_acepta(self):
        self.assertIsNone(ai_style.parse(row(estilo='reggaeton'), DATA))
        self.assertIsNone(ai_style.parse(row(base='intuición'), DATA))
        answer, conf, _ = ai_style.parse(row(confianza=0.5), DATA)
        self.assertFalse(ai_style.accepted(json.loads(answer), conf))

    def test_solo_musica_y_registrada_como_tarea(self):
        self.assertTrue(ai_style.needs({'public_category': 'musica'})); self.assertFalse(ai_style.needs({'public_category': 'escena'}))
        for task in ('estilo', 'estilo2'):
            self.assertEqual(ai_assist._tasks()[task][1]['name'], 'etiquetar_estilo')
            self.assertEqual(ai_assist._params(task, [('k', DATA)], ai_assist.MODEL)['tool_choice']['name'], 'etiquetar_estilo')
        self.assertEqual(ai_assist.MAX_REQUESTS['estilo2'], ai_style.MAX_REQUESTS_2)


class DosPasosTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:'); ai_assist.initialize(self.conn)
        ai_assist._CACHE.update(stamp=None, map={})     # la caché es del proceso: cada prueba empieza con su base vacía
        self.patch = mock.patch('src.taxonomy.eligible', return_value=True); self.patch.start()
        self.data = ai_style.payload(EV)

    def tearDown(self):
        self.patch.stop(); self.conn.close()

    def store(self, task, model, **kw):
        ai_assist._store(self.conn, task, [(EV['key'], self.data)], [(0, *ai_style.parse(row(**kw), self.data))], model, 'b1')

    def test_paso_1_luego_paso_2_solo_si_hace_falta(self):
        events = [EV, {**EV, 'key': 'x:2', 'public_category': 'escena'}]
        self.assertEqual([k for k, _ in ai_assist.style_candidates(self.conn, events, '2026-11-14')], [EV['key']])
        self.assertEqual(ai_assist.style2_candidates(self.conn, events, '2026-11-14'), [])       # sin paso 1 no hay paso 2
        self.assertIsNone(ai_assist.style_for(self.conn, EV['key'], EV))
        self.store('estilo', ai_assist.MODEL, estilo=ai_style.NONE, base='ninguna', cita='', confianza=0.9)
        self.assertEqual(ai_assist.style_candidates(self.conn, events, '2026-11-14'), [])
        self.assertEqual([k for k, _ in ai_assist.style2_candidates(self.conn, events, '2026-11-14')], [EV['key']])
        self.assertEqual(ai_assist.style_for(self.conn, EV['key'], EV)['style'], ai_style.NONE)
        self.store('estilo2', ai_style.MODEL_2)
        self.assertEqual(ai_assist.style2_candidates(self.conn, events, '2026-11-14'), [])
        got = ai_assist.style_for(self.conn, EV['key'], EV)
        self.assertEqual((got['style'], got['step'], got['model']), ('mundo', 2, ai_style.MODEL_2))

    def test_paso_1_aceptado_no_va_al_paso_2_y_un_cambio_en_la_ficha_lo_invalida(self):
        self.store('estilo', ai_assist.MODEL)
        self.assertEqual(ai_assist.style2_candidates(self.conn, [EV], '2026-11-14'), [])
        self.assertEqual(ai_assist.style_for(self.conn, EV['key'], EV)['step'], 1)
        changed = {**EV, 'source_text': 'Otro texto'}
        self.assertIsNone(ai_assist.style_for(self.conn, EV['key'], changed))
        self.assertEqual(len(ai_assist.style_candidates(self.conn, [changed], '2026-11-14')), 1)


if __name__ == '__main__':
    unittest.main()


class PublicacionTests(unittest.TestCase):
    """El estilo aceptado sale en el catálogo (clave «st») y la web lo ofrece como filtro (14-11-2026)."""
    def setUp(self):
        self.conn = sqlite3.connect(':memory:'); ai_assist.initialize(self.conn); ai_assist._CACHE.update(stamp=None, map={})

    def tearDown(self):
        self.conn.close()

    def test_solo_sale_el_estilo_aceptado_de_los_conciertos(self):
        from src import publish_static
        data = ai_style.payload(EV)
        ai_assist._store(self.conn, 'estilo', [(EV['key'], data)], [(0, *ai_style.parse(row(), data))], ai_assist.MODEL, 'b1')
        dudosa = {**EV, 'key': 'x:2'}; teatro = {**EV, 'key': 'x:3', 'public_category': 'escena'}; charla = {**EV, 'key': 'x:4'}; nueva = {**EV, 'key': 'x:5'}
        ai_assist._store(self.conn, 'estilo', [('x:2', data)], [(0, *ai_style.parse(row(confianza=0.4), data))], ai_assist.MODEL, 'b2')
        ai_assist._store(self.conn, 'estilo', [('x:3', data)], [(0, *ai_style.parse(row(), data))], ai_assist.MODEL, 'b3')
        ai_assist._store(self.conn, 'estilo', [('x:4', data)], [(0, *ai_style.parse(row(estilo='no_concierto', cita='Marula Café'), data))], ai_assist.MODEL, 'b4')
        ai_assist._CACHE.update(stamp=None, map={})
        self.assertEqual(publish_static.music_styles(self.conn, [EV, dudosa, teatro, charla, nueva]), {EV['key']: 'mundo'})

    def test_la_web_usa_las_mismas_claves_que_el_motor(self):
        import re
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / 'static' / 'public.js').read_text(encoding='utf-8')
        block = js[js.index('const STYLES = {'):js.index('const styleMatch')]
        self.assertEqual(tuple(re.findall(r"(\w+): \['", block)), ai_style.PUBLIC)
        for key in ai_style.PUBLIC: self.assertIn(f"{key}: ['{ai_style.STYLES[key][0]}', '{ai_style.STYLES[key][1]}', '{ai_style.STYLES[key][2]}']", block)
        self.assertIn("out['st'] = st", (Path(__file__).resolve().parents[1] / 'src' / 'publish_static.py').read_text(encoding='utf-8'))

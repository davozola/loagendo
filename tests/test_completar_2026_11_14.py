"""Leer mejor la página del acto (14-11-2026): Sala VOL, avisos de cookies, schema.org escapado y foto de cabecera de fondo."""
import json
import unittest

from src import ai_agenda, organizer_text, venue_text

VOL = ('<div class="modalSlider"><div class="modalSlider__slide" data-band="Tropics">'
       '<div class="modal__hero modal__hero--schedule" style="background-image: url(https://salavol.com/wp-content/uploads/2026/10/Tropics.jpg)"></div>'
       '<div class="modalContent__col modalContent__col--description"><div class="mobileArtistHeading__container"> </div><p>' + 'Tropics torna amb un disc nou. ' * 6 +
       '</p><ul class="modalLinkList"><li><a href="#">Escolta\'ls</a></li></ul></div></div>'
       '<div class="modalSlider__slide" data-band="Aleksandir"><div class="modalContent__col modalContent__col--description"><p>' + 'Aleksandir fa house emocional. ' * 5 + '</p></div></div></div>')


class LeerPaginaTests(unittest.TestCase):
    def test_sala_vol_un_parrafo_por_grupo_y_sin_el_enlace(self):
        text = venue_text.extract('venue_sala_vol', VOL)
        self.assertIn('Tropics torna', text); self.assertIn('Aleksandir fa house', text); self.assertNotIn('Escolta', text)
        self.assertGreaterEqual(len(text), venue_text.MIN_TEXT)

    def test_las_demas_reglas_siguen_parando_en_el_primer_bloque_y_leyendo_listas(self):
        page = '<div class="elementor-widget-theme-post-content"><p>primer</p><ul><li>punt de llista</li></ul></div><div class="elementor-widget-theme-post-content"><p>segon</p></div>'
        self.assertEqual(venue_text.extract('venue_jamboree', page), 'primer\n\npunt de llista')

    def test_foto_de_cabecera_de_fondo_pero_nunca_un_logo(self):
        self.assertEqual(ai_agenda.hero_background(VOL), 'https://salavol.com/wp-content/uploads/2026/10/Tropics.jpg')
        self.assertEqual(ai_agenda.hero_background('<div class="hero" style="background-image:url(/img/logo-sala.png)"></div>'), '')
        self.assertEqual(ai_agenda.hero_background('<div class="card" style="background-image:url(/img/foto.jpg)"></div>'), '')

    def test_el_aviso_de_cookies_no_es_texto_del_acto(self):
        real = 'Sessió de hip-hop i dance hall amb DJ Muuz a la sala gran del club. ' * 2
        page = ('<h1>Tuesday Night: DJ Muuz</h1><div class="main-modal-content"><div class="moove-gdpr-tab-main"><div><p>Aquest lloc web utilitza Google Analytics '
                'per recopilar informació anònima com el nombre de visitants del lloc i les pàgines més visitades.</p></div></div></div><p>' + real + '</p>')
        self.assertEqual(organizer_text.body_text(page, 'Tuesday Night: DJ Muuz')[0], real.strip())
        self.assertEqual(organizer_text.body_text(page.replace('<p>' + real + '</p>', ''), 'Tuesday Night: DJ Muuz')[0], '')

    def test_schema_org_con_html_escapado_y_codigos_de_wordpress(self):
        node = [{'@context': 'http://schema.org', '@type': 'Event', 'name': 'Anna Bananahanack', 'startDate': '2026-11-14T20:00',
                 'description': '&lt;p&gt;Anna Bananahanack veu [et_pb_section fb_built="1"] principal&lt;/p&gt; [sic]'}]
        page = '<script type="application/ld+json">' + json.dumps(node) + '</script>'
        self.assertEqual(organizer_text.jsonld_text(page, 'Anna Bananahanack'), 'Anna Bananahanack veu principal [sic]')


if __name__ == '__main__':
    unittest.main()


class EnlacePorActoTests(unittest.TestCase):
    """Cartelera por días (Espai Texas): cada función enlaza a la página de su obra si la página la lista con ese título."""
    PAGE = ('<div class="espectacle"><h2><a href="https://espaitexas.cat/espectacle/rita/">RITA</a></h2><a href="https://espaitexas.cat/espectacle/rita/">+ info</a></div>'
            '<div><h2><a href="/espectacle/la-pols/">La Pols</a></h2></div><div><a href="/teatre/">Teatre</a></div>'
            '<p>Dt 17 nov. Dt 17 RITA 20:00 LA POLS 20:30 Dc 18 nov. Dc 18 RITA 20:00 OVERSHARING 21:00 Dj 19 nov. Dj 19 LA POLS 18:00 RITA 20:00</p>')
    AG = {'slug': 'espai_texas', 'name': 'Espai Texas', 'address': 'Carrer de Bailèn 205', 'type': 'cinema'}

    def test_cada_funcion_con_la_pagina_de_su_obra_y_el_listado_si_no_la_hay(self):
        import datetime as dt
        url = 'https://espaitexas.cat/teatre/'
        text, links = ai_agenda.clean(self.PAGE, url)
        nodes = ai_agenda.grid_nodes(text, self.AG, dt.date(2026, 11, 14), url, links)
        got = {(n['name'], n['startDate'][:10]): n['url'] for n in nodes}
        self.assertEqual(got[('RITA', '2026-11-17')], 'https://espaitexas.cat/espectacle/rita/')
        self.assertEqual(got[('LA POLS', '2026-11-19')], 'https://espaitexas.cat/espectacle/la-pols/')
        self.assertEqual(got[('OVERSHARING', '2026-11-18')], url)
        self.assertEqual({n['url'] for n in ai_agenda.grid_nodes(text, self.AG, dt.date(2026, 11, 14), url)}, {url})   # sin enlaces, como antes

    def test_direccion_con_acentos_se_codifica_al_pedirla(self):
        from unittest import mock
        from src import venue_feeds
        seen = {}

        class Response:
            status = 200
            def geturl(self): return 'final'
            def read(self, n): return b'ok'
            def __enter__(self): return self
            def __exit__(self, *a): pass

        def fake(request, timeout=0, context=None): seen['url'] = request.full_url; return Response()
        with mock.patch.object(venue_feeds, 'urlopen', fake):
            self.assertEqual(venue_feeds.fetch('https://traddigital.tradicionarius.cat/traddigital/2026/tràd-tardor26/goig')[0], 200)
        self.assertEqual(seen['url'], 'https://traddigital.tradicionarius.cat/traddigital/2026/tr%C3%A0d-tardor26/goig')


class PeliculasTests(unittest.TestCase):
    def test_titulo_limpio_y_lo_que_no_es_una_pelicula(self):
        from src import film_info as f
        known = f.cycles(['CICLO: NEO NOIR 1990s', 'Ciclo: BLOODY WEEKENDS', 'AKIRA (Proyección en 4K y VOSE)'])
        self.assertEqual(known, {'NEO NOIR 1990s', 'BLOODY WEEKENDS'})
        cases = {'2001: UNA ODISEA DEL ESPACIO (Proyección en 4K y VOSE)': ('2001: UNA ODISEA DEL ESPACIO', None), 'DUNE (1984) (Proyección en 4K y VOSE)': ('DUNE', 1984),
                 'CICLO: NEO NOIR 1990s SOSPECHOSOS HABITUALES (Proyección en 35 mm y VOSE)': ('SOSPECHOSOS HABITUALES', None),
                 'Ciclo: BLOODY WEEKENDS RESIDENT EVIL (2026) (Proyección en VOSE)': ('RESIDENT EVIL', 2026), 'PHANTASMA 2026: ARREBATO (Proyección en 35 mm y VOSE)': ('ARREBATO', None),
                 'KOLLEKTIVET (LA COMUNA)': ('KOLLEKTIVET (LA COMUNA)', None), 'CICLO: NEO NOIR 1990s': ('', None), 'Int: Matt Damon, Tom Holland': ('', None),
                 'FESTIVAL ÒMNIUM DE CINEMA': ('', None), 'PHANTASMA 2026: EL HOTEL DEL TERROR y LA CAÍDA DE LA CASA USHER (4K) (Proyección en VOSE)': ('', None)}
        for title, want in cases.items(): self.assertEqual(f.clean_title(title, known), want, title)

    def test_solo_vale_el_titulo_igual_y_sin_dudas(self):
        from src import film_info as f
        new = {'id': 1, 'title': 'Dune', 'original_title': 'Dune', 'release_date': '2021-09-15', 'vote_count': 12000, 'overview': 'x' * 100}
        old = {'id': 2, 'title': 'Dune', 'original_title': 'Dune', 'release_date': '1984-12-14', 'vote_count': 3000, 'overview': 'y' * 100}
        self.assertEqual(f.choose([new, old], 'DUNE'), (None, 'ambiguo'))
        self.assertEqual(f.choose([new, old], 'DUNE', 1984), (old, 'ok'))
        self.assertEqual(f.choose([new, {**old, 'vote_count': 100}], 'DUNE'), (new, 'ok'))
        self.assertEqual(f.choose([new], 'Dune: Parte dos'), (None, 'sin_coincidencia'))
        self.assertEqual(f.choose([{**new, 'overview': 'corta'}], 'DUNE')[1], 'sin_sinopsis')
        comuna = {'id': 3, 'title': 'La comuna', 'original_title': 'Kollektivet', 'release_date': '2016-01-14', 'vote_count': 400, 'overview': 'z' * 100}
        self.assertEqual(f.choose([comuna], 'KOLLEKTIVET (LA COMUNA)'), (comuna, 'ok'))

    def test_busqueda_con_clave_o_con_token_y_sin_red(self):
        from src import film_info as f
        seen = []
        def getter(url, headers): seen.append((url, headers)); return {'results': [{'id': 9, 'title': 'Akira', 'original_title': 'アキラ', 'release_date': '1988-07-16', 'vote_count': 4000, 'overview': 'w' * 120, 'poster_path': '/a.jpg'}]}
        got = f.lookup('abc123', 'AKIRA (Proyección en 4K y VOSE)', getter=getter)
        self.assertEqual((got['status'], got['tmdb_id'], got['poster'], got['url']), ('ok', 9, 'https://image.tmdb.org/t/p/w780/a.jpg', 'https://www.themoviedb.org/movie/9'))
        self.assertIn('api_key=abc123', seen[0][0]); self.assertIn('query=AKIRA', seen[0][0])
        f.lookup('eyJtoken', 'AKIRA', getter=getter)
        self.assertEqual(seen[1][1], {'Authorization': 'Bearer eyJtoken'}); self.assertNotIn('api_key', seen[1][0])
        self.assertEqual(f.lookup('abc123', 'CICLO: NEO NOIR 1990s', getter=getter)['status'], 'no_es_pelicula')


class EnlaceDelCartelTests(unittest.TestCase):
    """Phenomena: la ficha de cada película se enlaza solo desde su cartel, justo delante del título."""
    PAGE = ('<div><p><a href="https://phenomena-experience.com/index?pag=ficha&evento=2744"><img src="/obj/eventos/JPg000cq.jpg" /></a></p>'
            '<div class="ver-ficha">THE ROCKY HORROR PICTURE SHOW (Proyección en VOSE)</div><div class="ver-ficha">The Rocky Horror Picture Show</div><div>Sábado 28 de noviembre 22:30</div></div>'
            '<div><p><a href="https://phenomena-experience.com/index?pag=ficha&evento=459"><img src="/obj/eventos/a.jpg" /></a></p><div class="ver-ficha">AKIRA (Proyección en 4K y VOSE)</div></div>'
            '<article><a href="/films/krakatoa/"><h3>Krakatoa</h3><p>dijous 20</p></a></article><article><a href="/films/animals/"><h3>Animals bestials</h3></a></article>')

    def setUp(self):
        self.text, self.links = ai_agenda.clean(self.PAGE, 'https://phenomena-experience.com/index?pag=cartelera')
        self.hay = ai_agenda.vfold(self.text)

    def link(self, title):
        return ai_agenda.block_link(self.hay, ai_agenda._positions(title, self.hay), self.links)

    def test_el_enlace_del_cartel_pegado_al_titulo(self):
        self.assertEqual(self.links.image_only, {1, 2})
        self.assertEqual(self.link('THE ROCKY HORROR PICTURE SHOW (Proyección en VOSE)'), 'https://phenomena-experience.com/index?pag=ficha&evento=2744')
        self.assertEqual(self.link('AKIRA (Proyección en 4K y VOSE)'), 'https://phenomena-experience.com/index?pag=ficha&evento=459')

    def test_nunca_el_de_otro_acto_ni_un_enlace_con_texto(self):
        self.assertEqual(self.link('Krakatoa'), '')           # entre el cartel de Akira y este título hay otro título
        self.assertEqual(self.link('Animals bestials'), '')   # la marca de delante es la del bloque de Krakatoa, que lleva texto

    def test_la_sinopsis_solo_si_la_pagina_es_la_de_esa_pelicula(self):
        import sqlite3
        page = ('<div class="ficha-titulo">THE ROCKY HORROR PICTURE SHOW (Proyección en VOSE)</div><div class="ficha-sinopsis">'
                + 'Cuando una pareja regresa de la boda de unos amigos, estalla una violenta tormenta. ' * 3 + '</div>')
        self.assertGreaterEqual(len(venue_text.extract('venue_ia_phenomena', page)), venue_text.MIN_TEXT)
        conn = sqlite3.connect(':memory:'); venue_text.initialize(conn)
        conn.execute("CREATE TABLE source_records (source TEXT, id TEXT, title TEXT, source_url TEXT, end_date TEXT, start_date TEXT, eligibility TEXT)")
        url = 'https://phenomena-experience.com/index?pag=ficha&evento=2744'
        conn.executemany("INSERT INTO source_records VALUES ('venue_ia_phenomena', ?, ?, ?, '2026-12-01', '2026-11-28', 'public')",
                         [('1', 'THE ROCKY HORROR PICTURE SHOW (Proyección en VOSE)', url), ('2', 'AKIRA (Proyección en 4K y VOSE)', url)])
        venue_text.run(conn, fetcher=lambda u, t: (200, u, page), today='2026-11-14')
        got = dict(conn.execute("SELECT id, status FROM venue_texts WHERE lang='orig'"))
        self.assertEqual(got, {'1': 'ok', '2': 'otro_acto'})
        self.assertIsNone(venue_text.text_for(conn, 'venue_ia_phenomena', '2'))


class CualquierFuenteTests(unittest.TestCase):
    """Completar fichas de cualquier fuente: solo el peldaño seguro se publica; lo demás se anota sin publicar."""
    LONG = 'Del techno psicodélico al UK bass, una noche que recorre algunos de los sonidos más influyentes de la electrónica de club. ' * 2

    def page(self, name, description, og=''):
        node = {'@context': 'http://schema.org', '@type': 'Event', 'name': name, 'startDate': '2026-11-28T23:00', 'description': description}
        return ('<html><head><title>' + name + '</title><meta property="og:description" content="' + og + '"><script type="application/ld+json">'
                + json.dumps(node) + '</script></head><body></body></html>')

    def setUp(self):
        import sqlite3
        self.conn = sqlite3.connect(':memory:'); organizer_text.initialize(self.conn)
        self.conn.executescript("""CREATE TABLE source_records (source TEXT, id TEXT, title TEXT, source_url TEXT, raw_json TEXT, end_date TEXT, start_date TEXT, eligibility TEXT);
            CREATE TABLE listing_projections (source TEXT, id TEXT, projection_json TEXT);""")

    def add(self, source, rid, title, url, description=''):
        self.conn.execute("INSERT INTO source_records VALUES (?,?,?,?,?, '2026-12-01', '2026-11-28', 'public')", (source, rid, title, url, json.dumps({'loagendo': {'description': description}})))
        self.conn.execute("INSERT INTO listing_projections VALUES (?,?,?)", (source, rid, json.dumps({'has_description': 1 if description else 0})))

    def test_candidatas_sin_texto_o_recortadas_y_con_pagina_propia(self):
        self.add('venue_dice', '1', 'SOUNDIT: Joy Orbison', 'https://dice.fm/event/1-soundit', 'Del techno psicodélico al UK bass…')
        self.add('venue_dice', '2', 'Con texto entero', 'https://dice.fm/event/2-entero', 'Una descripción completa que no acaba recortada por la fuente.')
        self.add('web_conciertos_club', '3', 'Drop Collective', 'https://conciertos.club/barcelona/conciertos/130709-drop-collective')
        self.add('venue_songkick', '4', 'Portada', 'https://www.songkick.com/')
        self.add('venue_ia_marula', '5', 'De sala con IA', 'https://marulacafe.com/agenda/x')     # esa la mira candidates()
        got = {(s, i) for s, i, *_ in organizer_text.safe_candidates(self.conn, today=__import__('datetime').date(2026, 11, 14))}
        self.assertEqual(got, {('venue_dice', '1'), ('web_conciertos_club', '3')})

    def test_solo_schema_org_se_publica_y_lo_demas_se_anota(self):
        self.add('venue_dice', '1', 'SOUNDIT: Joy Orbison', 'https://dice.fm/event/1-soundit', 'Del techno psicodélico al UK bass…')
        self.add('web_conciertos_club', '3', 'Drop Collective', 'https://conciertos.club/barcelona/conciertos/130709-drop-collective')
        og = 'Drop Collective presenta su nuevo directo en Barcelona, con una banda de ocho músicos y un repertorio que mezcla funk y soul.'
        pages = {'https://dice.fm/event/1-soundit': self.page('SOUNDIT: Joy Orbison', self.LONG),
                 'https://conciertos.club/barcelona/conciertos/130709-drop-collective': self.page('Otro acto', 'x', og)}
        out = organizer_text.run(self.conn, fetcher=lambda u, t: (200, u, pages[u]), today=__import__('datetime').date(2026, 11, 14))
        rows = dict(self.conn.execute('SELECT id, status FROM organizer_texts'))
        self.assertEqual(rows, {'1': 'ok', '3': 'sin_schema'})
        self.assertEqual(out['cualquier_fuente'], {'con_texto': 1, 'genericos': 0, 'anotados_sin_publicar': 1})
        self.assertEqual(self.conn.execute('SELECT id, rung FROM organizer_text_shadow').fetchall(), [('3', 'og:description')])
        self.assertEqual(organizer_text.texts(self.conn)[('venue_dice', '1')][0], ' '.join(self.LONG.split()))

    def test_el_mismo_texto_en_dos_paginas_es_del_local_y_no_se_publica(self):
        blurb = 'In the heart of Barcelona, Les Enfants Brillants arises as a club that stands out for its intimate atmosphere and sound quality. ' * 2
        for rid, name in (('1', 'Les Enfants pres. Dan Ghenacia'), ('2', 'Les Enfants pres. Isaac Carter')):
            self.add('venue_dice', rid, name, f'https://dice.fm/event/{rid}-les-enfants', 'In the heart of Barcelona…')
        organizer_text.run(self.conn, fetcher=lambda u, t: (200, u, self.page('Les Enfants pres. Dan Ghenacia' if '/1-' in u else 'Les Enfants pres. Isaac Carter', blurb)),
                           today=__import__('datetime').date(2026, 11, 14))
        self.assertEqual(set(r[0] for r in self.conn.execute('SELECT status FROM organizer_texts')), {'generico_del_sitio'})
        self.assertEqual(organizer_text.texts(self.conn), {})

    def test_peldano_seguro_no_acepta_corto_recortado_ni_lo_que_no_mejora(self):
        self.assertEqual(organizer_text.safe_text(self.page('Akira', 'Corta'), 'Akira')[1], 'sin_schema')
        self.assertEqual(organizer_text.safe_text(self.page('Akira', self.LONG.strip() + '…'), 'Akira')[1], 'cortado')
        self.assertEqual(organizer_text.safe_text(self.page('Akira', self.LONG), 'Akira', self.LONG)[1], 'no_mejora')
        self.assertEqual(organizer_text.safe_text(self.page('Otra película', self.LONG), 'Akira')[1], 'sin_schema')   # el nombre no es el título
        long = organizer_text.safe_text(self.page('Akira', 'Una frase entera de prueba. ' * 200), 'Akira')[0]
        self.assertTrue(len(long) <= organizer_text.SAFE_MAX and long.endswith('.'))


class ListaPartidaTests(unittest.TestCase):
    """15-11-2026, CaixaForum: una lista que sigue en otra página se avisa; la configuración pide la lista entera."""
    def test_se_detecta_que_la_lista_sigue(self):
        self.assertTrue(ai_agenda.more_pages('<button type="button" id="loadMore" class="btn btn-viewmore"> <span> Carregar més resultats </span> </button>'))
        self.assertTrue(ai_agenda.more_pages('<link rel="next" href="?page=2">'))
        self.assertTrue(ai_agenda.more_pages('<nav class="pagination"><a href="?p=2">2</a></nav>'))
        self.assertFalse(ai_agenda.more_pages('<a href="/acte"><span>Veure més</span></a><p>Res més a dir</p>'))

    def test_caixaforum_lee_la_lista_entera_y_la_de_familia(self):
        urls = next(a for a in ai_agenda.load_agendas() if a['slug'] == 'caixaforum')['urls']
        self.assertIn('https://caixaforum.org/ca/barcelona/activitats?p=30', urls)
        self.assertIn('https://caixaforum.org/ca/barcelona/familia?p=30', urls)

"""Lectores con reglas de datos que la web de la sala carga aparte (15-11-2026): calendario de La Lleialtat (JSONP),
agenda de Razzmatazz (_payload.json de Nuxt) y tarjetas de CaixaForum. Y reintento de lecturas que fallan por HTTP."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from src import ai_agenda

TODAY = dt.date(2026, 11, 15)

# Forma real de agenda2.lleialtat.cat/feed?callback=x&… (15-11-2026)
FEED = 'x(' + json.dumps([
    {"id": "06c8", "title": "«Traços a la pell» —exposició fotogràfica", "color": "#B0171F",
     "description": "Una invitació a explorar històries de contacte. <br>\nAccés lliure.<br>\n<a href=\"https://lleialtat.cat/exposiciotracosalapell/\"_blank\">+ Informació aquí.\n\n",
     "location": "", "start": "2026-11-03T00:00:00+00:00", "end": "2026-11-27T00:00:00+00:00", "allDay": True},
    {"id": "a1", "title": "Ciència entre amigues: Ramats de foc", "description": None, "location": None,
     "start": "2026-11-19T18:30:00+01:00", "end": "2026-11-19T20:00:00+01:00", "allDay": False},
    {"id": "a2", "title": "Passejades històriques: El camí Ral [places exhaurides]", "description": "", "location": None,
     "start": "2026-11-28T11:00:00+01:00", "end": "2026-11-28T13:00:00+01:00", "allDay": False},
    {"id": "a3", "title": "Festa del Dia de Muertos", "description": "", "start": "2026-10-31T19:00:00+01:00", "end": "2026-10-31T23:00:00+01:00", "allDay": False},
]) + ');'
LLEIALTAT = {'slug': 'lleialtat', 'name': 'La Lleialtat Santsenca', 'address': "Carrer d'Olzinelles 31, 08014 Barcelona", 'type': 'culture',
             'urls': ['https://agenda2.lleialtat.cat/feed?callback=x&start={año}-01-01&end={año+1}-12-31'], 'reglas': 'calendario_json',
             'enlace': 'https://lleialtat.cat/agenda/'}


def devalue(value):
    """Escribe un valor como lo guarda Nuxt (lista plana con posiciones), para las pruebas."""
    arr = []

    def put(v):
        i = len(arr); arr.append(None)
        if isinstance(v, dict): arr[i] = {k: put(x) for k, x in v.items()}
        elif isinstance(v, list): arr[i] = [put(x) for x in v]
        elif isinstance(v, tuple): arr[i] = [v[0], put(v[1])]   # ("ShallowReactive", valor)
        else: arr[i] = v
        return i
    put(value)
    return json.dumps(arr, ensure_ascii=False)


IMG = {"asset": {"_id": "image-49c0-4444x2500-webp", "url": "https://cdn.sanity.io/images/7jg0n68u/production/49c0-4444x2500.webp", "metadata": {"lqip": "data:…"}}, "crop": None}
EVENTS = [
    {"_id": "1", "_type": "live", "artists": [{"title": "Salmo", "content": [{"_type": "block", "children": [{"text": "El rapero italiano presenta "}, {"text": "su gira."}]}], "featuredImage": IMG, "embeds": ["<iframe></iframe>"]}],
     "date": "2026-11-25", "featuredImage": None, "prices": [{"amount": 34, "title": "Anticipadas"}], "room": {"title": "Sala 1"},
     "schedules": {"doorOpen": "19:30", "eventStart": "21:00", "scheduleText": None}, "secondaryArtists": None, "slug": {"_type": "slug", "current": "25-11-2026-salmo"},
     "status": None, "subtitle": None, "ticketUrl": "https://dice.fm/x", "title": "Salmo"},
    {"_id": "2", "_type": "live", "artists": [{"title": "Meteosat", "content": None}, {"title": "L-Kan", "content": ""}], "date": "2026-12-05", "featuredImage": IMG,
     "prices": [{"amount": 15}, {"amount": 18.5}], "room": {"title": "Sala 3"}, "schedules": {"doorOpen": "20:00", "eventStart": None}, "slug": {"current": "2026-12-05-defecto"},
     "status": {"disableButton": True, "title": "Agotado. No se venden entradas en taquilla"}, "subtitle": "+ invitados", "title": None},
    {"_id": "3", "_type": "live", "artists": [{"title": "MNEK"}], "date": "2026-11-23", "prices": None, "room": {"title": "Sala 2"}, "schedules": None,
     "slug": {"current": "23-11-2026-mnek"}, "status": {"title": "Cancelado"}, "title": "MNEK"},
    {"_id": "4", "_type": "live", "artists": [{"title": "Otros"}], "date": "2026-12-01", "room": None, "schedules": {"eventStart": "20:00"},
     "slug": {"current": "01-12-2026-otros"}, "status": {"title": "Cambio de recinto"}, "title": "Otros"},
    {"_id": "5", "_type": "clubEvent", "date": "2026-11-18", "featuredImage": None, "mainDoorOpen": "0:30", "prices": [{"amount": 13}, {"amount": 26}], "status": None, "ticketUrl": None,
     "salas": [{"title": "El Dirty InstaGirl Autumn", "subtitle": "Purpur + Dani Patch", "slug": {"current": "18-11-2026-el-dirty-instagirl-autumn"}, "schedules": None, "content": None,
                "artists": [{"title": "El Dirty", "featuredImage": IMG}]},
               {"title": None, "activeRoom": True, "subtitle": None, "slug": {"current": "18-11-2026-el-sucio"}, "schedules": None, "artists": [{"title": "El Sucio"}]},
               {"title": None, "activeRoom": False, "subtitle": None, "slug": {"current": "18-11-2026-la-lolita"}, "schedules": None, "artists": [{"title": "La Lolita"}]}, None]},
    {"_id": "6", "_type": "live", "artists": [{"title": "Pasado"}], "date": "2026-11-01", "slug": {"current": "01-11-2026-pasado"}, "title": "Pasado"},
]
PAYLOAD = devalue({"data": ("ShallowReactive", {"globalSettings-all-langs-es": {"siteTitle": "Razzmatazz"}, "latestsAgendaEvents-es": EVENTS}), "prerenderedAt": 1})
RAZZ = {'slug': 'razzmatazz', 'name': 'Razzmatazz', 'address': 'Carrer dels Almogàvers 122, 08018 Barcelona', 'type': 'music',
        'urls': ['https://www.salarazzmatazz.com/agenda/_payload.json'], 'reglas': 'agenda_nuxt', 'salas_reglas': {'Sala 1': 'Razzmatazz 1', 'Sala 2': 'Razzmatazz 2', 'Sala 3': 'Razzmatazz 3'},
        'salas': [{'name': 'Razzmatazz 1', 'address': 'Carrer dels Almogàvers 122, 08018 Barcelona'}, {'name': 'Razzmatazz', 'address': 'Carrer dels Almogàvers 122, 08018 Barcelona'}]}

# Tarjetas reales de caixaforum.org/ca/barcelona/activitats (15-11-2026), recortadas
CARD = '''<article class="card-txt top"><div class="card-txt-item"><a data-index="1" data-title-gtm="Minari" data-is-description2="Cinefòrum" data-is-price="{price}" href="{href}">
 <picture data-fileentryid="5576930"> <source media="(max-width:300px)" srcset="/o/adaptive-media/image/5576930/Thumbnail-300x300/x.jpg?t=1"> <img width="400" height="250" loading="lazy" class="list-img-lazy" src="/documents/d/global/{img}" alt="x"> </picture>
 <p class="on-title dynamic-color">{kind}</p> <h2 class="activity-title">{title}</h2> </a> <time>{when}</time> <div class="primary-text"> <p>{desc}</p> </div>
 <div class="card-viewmore"><a href="https://caixaforum.org/ca/barcelona/p/cicle"> Veure tot el cicle</a> </div> </div> <div class="card-block-btn">{btn}</div> </article>'''
BTN = '<a href="https://ticket.caixaforum.org/ca/barcelona/tickets/minari-682331?date=2026-11-18&amp;time=10:30&amp;idOrigen=A-CC" class="btn"> <span>Entrada 4 €</span> <span class="sr-only">(obre en una finestra nova)</span> </a>'
CARDS = '<html><body><main>' + ''.join([
    CARD.format(price='4', href='/ca/barcelona/p/minari.-historia-de-mi-familia-barcelona', img='a-cc-06742_thumbnail_cat', kind='Cinefòrum', title='Minari. Historia de mi familia',
                when='Dimecres 18 de novembre de 2026', desc='Una família coreana es trasllada a l’Amèrica rural.', btn=BTN),
    CARD.format(price='0', href='/ca/barcelona/p/gratacels-barcelona', img='a-cc-02509_thumbnail_cat', kind='Taller', title='Gratacels: reptes d’altura',
                when='Del 19 de setembre al 13 de desembre de 2026', desc='Construïm un gratacel.', btn=''),
    CARD.format(price='3', href='/ca/barcelona/p/fabrica-barcelona', img='a-cc-06866_thumbnail_cat', kind='Visita-taller', title='El repte de la fàbrica modernista',
                when='Activitat permanent', desc='Permanent.', btn=''),
    CARD.format(price='6', href='/ca/barcelona/p/rock-barcelona', img='a-cc-06257_thumbnail_cat', kind='Espectacle', title='Vet aquí el rock',
                when='Dissabte 28 i diumenge 29 de novembre de 2026', desc='Concert familiar.', btn='<span class="btn">Exhaurides</span>'),
    CARD.format(price='5', href='/ca/barcelona/p/vell-barcelona', img='a', kind='Taller', title='Ja ha passat', when='Del 3 al 9 de novembre de 2026', desc='x', btn=''),
]) + '</main></body></html>'
CAIXA = {'slug': 'caixaforum', 'name': 'CaixaForum Barcelona', 'address': 'Avinguda de Francesc Ferrer i Guàrdia 6-8, 08004 Barcelona', 'type': 'culture',
         'urls': ['https://caixaforum.org/ca/barcelona/familia?p=30', 'https://caixaforum.org/ca/barcelona/exposiciones'], 'reglas': 'tarjetas', 'familia_en': '/familia'}


class Calendario(unittest.TestCase):
    def test_actos_del_calendario(self):
        nodes = ai_agenda.calendar_nodes(FEED, LLEIALTAT, TODAY, 'https://agenda2.lleialtat.cat/feed?callback=x')
        self.assertEqual([n['name'] for n in nodes], ['«Traços a la pell» —exposició fotogràfica', 'Ciència entre amigues: Ramats de foc', 'Passejades històriques: El camí Ral'])
        expo, talk, walk = nodes
        self.assertEqual((expo['startDate'], expo['endDate']), ('2026-11-03', '2026-11-26'))   # el fin de «todo el día» es exclusivo
        self.assertEqual(expo['url'], 'https://lleialtat.cat/exposiciotracosalapell/')
        self.assertEqual(expo['description'], 'Una invitació a explorar històries de contacte. Accés lliure.')
        self.assertEqual(talk['startDate'], '2026-11-19T18:30'); self.assertEqual(talk['url'], 'https://lleialtat.cat/agenda/'); self.assertNotIn('description', talk)
        self.assertEqual(walk['offers']['availability'], 'https://schema.org/SoldOut')

    def test_lo_que_no_es_una_lista_no_da_actos(self):
        self.assertEqual(ai_agenda.calendar_nodes('<html>mantenimiento</html>', LLEIALTAT, TODAY, 'https://x.test/'), [])
        self.assertEqual(ai_agenda.calendar_nodes('', LLEIALTAT, TODAY, 'https://x.test/'), [])

    def test_direccion_con_el_ano(self):
        self.assertEqual(ai_agenda.expand_urls(LLEIALTAT, TODAY), ['https://agenda2.lleialtat.cat/feed?callback=x&start=2026-01-01&end=2027-12-31'])


class AgendaNuxt(unittest.TestCase):
    def setUp(self):
        self.nodes = {n['name']: n for n in ai_agenda.nuxt_agenda_nodes(PAYLOAD, RAZZ, TODAY, 'https://www.salarazzmatazz.com/agenda/_payload.json')}

    def test_conciertos(self):
        self.assertEqual(set(self.nodes), {'Salmo', 'Meteosat + L-Kan', 'MNEK', 'Otros', 'El Dirty InstaGirl Autumn', 'El Sucio'})   # el pasado no entra
        s = self.nodes['Salmo']
        self.assertEqual(s['url'], 'https://www.salarazzmatazz.com/agenda/25-11-2026-salmo/')
        self.assertEqual(s['startDate'], '2026-11-25T19:30')   # puertas; self.assertEqual(s['location']['name'], 'Razzmatazz 1')
        self.assertEqual(s['offers'], {'@type': 'Offer', 'price': '34', 'priceCurrency': '€', 'url': 'https://dice.fm/x'})
        self.assertEqual(s['description'], 'El rapero italiano presenta su gira.')
        self.assertEqual(s['image'], 'https://cdn.sanity.io/images/7jg0n68u/production/49c0-4444x2500.webp?w=1200&fit=max')

    def test_titulo_de_los_artistas_precios_y_estado(self):
        d = self.nodes['Meteosat + L-Kan']
        self.assertEqual(d['startDate'], '2026-12-05T20:00')
        self.assertEqual((d['offers']['lowPrice'], d['offers']['highPrice'], d['offers']['availability']), ('15', '18,50', 'https://schema.org/SoldOut'))
        self.assertEqual(d['description'], '+ invitados'); self.assertEqual(d['location']['name'], 'Razzmatazz 3'); self.assertEqual(self.nodes['Otros']['location']['name'], 'Razzmatazz')
        self.assertIn('Cancelled', self.nodes['MNEK']['eventStatus']); self.assertEqual(self.nodes['MNEK']['startDate'], '2026-11-23')
        self.assertIn('VenueChanged', self.nodes['Otros']['eventStatus'])

    def test_una_sesion_por_sala_en_las_noches_de_club(self):
        c = self.nodes['El Sucio']
        self.assertEqual((c['startDate'], c['url']), ('2026-11-18T00:30', 'https://www.salarazzmatazz.com/agenda/18-11-2026-el-sucio/'))
        self.assertEqual(self.nodes['El Dirty InstaGirl Autumn']['description'], 'Purpur + Dani Patch')
        self.assertTrue(c['x_time_verified'])

    def test_otra_cosa_no_da_actos(self):
        for body in ('', '<html></html>', '[]', '{"a":1}', '[{"data":1},["ShallowReactive",2],{"otra":3},[]]'):
            self.assertEqual(ai_agenda.nuxt_agenda_nodes(body, RAZZ, TODAY, 'https://x.test/agenda/_payload.json'), [])


class Tarjetas(unittest.TestCase):
    def test_fechas(self):
        f = ai_agenda.card_dates
        self.assertEqual(f('Dimarts 17 de novembre de 2026'), ('2026-11-17', '2026-11-17'))
        self.assertEqual(f('Del 7 al 29 de novembre de 2026'), ('2026-11-07', '2026-11-29'))
        self.assertEqual(f('Del 3 d’octubre de 2026 al 10 de gener de 2027'), ('2026-10-03', '2027-01-10'))
        self.assertEqual(f("De l'11 d'octubre al 29 de novembre de 2026"), ('2026-10-11', '2026-11-29'))
        self.assertEqual(f('Del 12 de desembre al 10 de gener de 2027'), ('2026-12-12', '2027-01-10'))
        self.assertEqual(f('Del 20 de novembre del 2026 al 1 de març de 2027'), ('2026-11-20', '2027-03-01'))
        self.assertEqual(f('3 octubre 2026 - 10 gener 2027'), ('2026-10-03', '2027-01-10'))
        self.assertEqual(ai_agenda.card_days('Dissabtes 21 de novembre i 5 de desembre de 2026'), [('2026-11-21', '2026-11-21'), ('2026-12-05', '2026-12-05')])
        self.assertEqual(ai_agenda.card_days('Del 7 al 29 de novembre de 2026'), [('2026-11-07', '2026-11-29')]); self.assertEqual(ai_agenda.card_days('De l’octubre del 2026 al juny del 2027'), [])
        for text in ('Activitat permanent', 'De gener a març de 2027', 'Accés obert. Pregunta a recepció', '', '31 de febrer de 2027'): self.assertIsNone(f(text))

    def test_tarjetas(self):
        nodes = ai_agenda.card_nodes(CARDS, CAIXA, TODAY, 'https://caixaforum.org/ca/barcelona/familia?p=30')
        self.assertEqual([n['name'] for n in nodes], ['Minari. Historia de mi familia', 'Gratacels: reptes d’altura', 'Vet aquí el rock', 'Vet aquí el rock'])   # sin fecha o pasado: fuera
        film, workshop, show, show2 = nodes
        self.assertEqual(film['url'], 'https://caixaforum.org/ca/barcelona/p/minari.-historia-de-mi-familia-barcelona')
        self.assertEqual(film['startDate'], '2026-11-18T10:30'); self.assertEqual(film['offers']['price'], '4')
        self.assertEqual(film['image'], 'https://caixaforum.org/documents/d/global/a-cc-06742_thumbnail_cat')
        self.assertEqual(film['description'], 'Una família coreana es trasllada a l’Amèrica rural.')
        self.assertTrue(film['x_family'])
        # El tipo que pone la sala en la tarjeta da la categoría de la fuente (sin él, la ficha esperaba a la IA sin publicarse).
        self.assertEqual([n['@type'] for n in nodes], ['ScreeningEvent', 'EducationEvent', 'TheaterEvent', 'TheaterEvent'])
        self.assertEqual([ai_agenda.card_type(k) for k in ('Visita-taller', 'Concert', 'Conferència-espectacle', 'Trobada', 'Projecció', 'Activitat')],
                         ['EducationEvent', 'MusicEvent', 'TheaterEvent', 'LiteraryEvent', 'ScreeningEvent', ''])
        self.assertEqual((workshop['startDate'], workshop['endDate']), ('2026-09-19', '2026-12-13')); self.assertNotIn('offers', workshop)   # precio 0: no se publica como gratis
        self.assertEqual(show['offers']['availability'], 'https://schema.org/SoldOut'); self.assertEqual((show['startDate'], show['endDate'], show2['startDate']), ('2026-11-28', '2026-11-28', '2026-11-29'))   # dos días sueltos, no un periodo

    def test_cosmocaixa_en_la_configuracion(self):
        cosmo = next(a for a in ai_agenda.load_agendas() if a['slug'] == 'cosmocaixa')
        self.assertTrue(cosmo['activa'] and not cosmo.get('descartada')); self.assertEqual(cosmo['reglas'], 'tarjetas')
        nodes = ai_agenda.card_nodes(CARDS, cosmo, TODAY, 'https://cosmocaixa.org/ca/exposicions-ciencia-barcelona?p=30')
        self.assertEqual(nodes[0]['@type'], 'ExhibitionEvent'); self.assertEqual(nodes[0]['location']['name'], 'CosmoCaixa')

    def test_seccion_de_exposiciones(self):
        nodes = ai_agenda.card_nodes(CARDS, CAIXA, TODAY, 'https://caixaforum.org/ca/barcelona/exposiciones')
        self.assertEqual(nodes[0]['@type'], 'ExhibitionEvent'); self.assertNotIn('x_family', nodes[0])


# Forma real de salapangoli.com/horaris/ (15-11-2026), recortada
SIMCAL = '''<td class="simcal-day-21"><ul class="simcal-events">	<li class="simcal-event simcal-events-calendar-4684 simcal-tooltip">
		<span class="simcal-event-title">La mofeta presumida</span>
		<div class="simcal-event-details simcal-tooltip-content" style="display: none;"><p><strong><span class="simcal-event-title" itemprop="name">La mofeta presumida</span></strong></p>
<p><span class="simcal-event-start simcal-event-start-time" data-event-start="1793529000" data-event-format="H:i" itemprop="startDate" content="2026-11-21T11:00:00+01:00">11:00</span>h</p>
<div><div class="simcal-event-description" itemprop="description"><p><a href="https://www.google.com/url?q=https://www.salapangoli.com/producto/els-ratolinets-perez-un-viatge-musical/&amp;sa=D&amp;source=calendar" target="_blank">INFO I ENTRADES</a></p></div></div></div>
	</li>
	<li class="simcal-event simcal-events-calendar-4684 simcal-tooltip">
		<span class="simcal-event-title">Terapia Sexual</span>
		<div class="simcal-event-details"><p><strong><span class="simcal-event-title" itemprop="name">Terapia Sexual</span></strong></p>
<p><span class="simcal-event-start" itemprop="startDate" content="2026-11-21T17:30:00+01:00">17:30</span>h</p>
<div itemprop="description"><p><a href="https://www.google.com/url?q=https://www.salapangoli.com/producto/terapia-sexual/&amp;sa=D">INFO I ENTRADES</a></p></div></div>
	</li>
	<li class="simcal-event"><span class="simcal-event-title" itemprop="name">Ja ha passat</span><span itemprop="startDate" content="2026-11-01T11:30:00+01:00">11:30</span></li></ul></td>'''


class CalendarioSimcal(unittest.TestCase):
    def test_funciones_del_mes(self):
        agenda = {'slug': 'pangoli', 'name': 'Teatre Sala Pangolí', 'type': 'theatre', 'address': 'x'}
        nodes = ai_agenda.simcal_nodes(SIMCAL, agenda, TODAY, 'https://www.salapangoli.com/horaris/')
        self.assertEqual([(n['name'], n['startDate']) for n in nodes], [('La mofeta presumida', '2026-11-21T11:00'), ('Terapia Sexual', '2026-11-21T17:30')])
        self.assertEqual(nodes[0]['url'], 'https://www.salapangoli.com/horaris/')   # el enlace era el de otra obra: no se usa
        self.assertEqual(nodes[1]['url'], 'https://www.salapangoli.com/producto/terapia-sexual/')
        self.assertEqual(ai_agenda.simcal_nodes('<html></html>', agenda, TODAY, 'https://x.test/'), [])


class Sincronizacion(unittest.TestCase):
    def setUp(self):
        from mvp import catalog
        from src.pipeline import connect
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(Path(self.tmp.name) / 't.sqlite3'); catalog.initialize(self.conn)
        self.pages = {}; self.status = 200

    def tearDown(self): self.conn.close(); self.tmp.cleanup()

    def fetch(self, url, timeout):
        return (self.status, url, self.pages.get(url, '')) if self.status == 200 else (self.status, url, '')

    def no_ai(self, *a, **k): raise AssertionError('no se llama a la IA')

    def sync(self, agenda): return ai_agenda.sync_agenda(self.conn, agenda, 'k', today=TODAY, fetcher=self.fetch, requester=self.no_ai)

    def rows(self, source):
        return {r[0]: (r[1], r[2], json.loads(r[3])) for r in self.conn.execute('SELECT title,start_date,eligibility,raw_json FROM source_records WHERE source=?', (source,))}

    def test_razzmatazz_sin_ia(self):
        self.pages[RAZZ['urls'][0]] = PAYLOAD
        out = self.sync(RAZZ)
        self.assertEqual((out['status'], out['rows_received'], out['via']), ('completed', 6, ['reglas']))
        rows = self.rows('venue_ia_razzmatazz')
        self.assertEqual(rows['Salmo'][1], 'review'); self.assertEqual(rows['MNEK'][1], 'exclude'); self.assertEqual(rows['Otros'][1], 'exclude')
        raw = rows['Salmo'][2]
        self.assertEqual(raw['ai_agenda']['model'], 'reglas: datos de la agenda de la sala'); self.assertEqual(raw['normalized']['time_text'], '19:30')
        self.assertEqual(raw['normalized']['price_text'], '34 €'); self.assertEqual(raw['normalized']['venues'][0]['name'], 'Razzmatazz 1')
        self.assertEqual(rows['El Sucio'][2]['normalized']['time_text'], '00:30')
        self.assertTrue(self.sync(RAZZ).get('unchanged'))   # la misma respuesta otra vez: sin cambios
        # Un cambio al final del fichero (más allá de los primeros 70.000 caracteres) se ve.
        self.pages[RAZZ['urls'][0]] = devalue({"data": ("ShallowReactive", {"relleno": "x" * 80000, "latestsAgendaEvents-es": EVENTS[:1]}), "prerenderedAt": 1})
        self.sync(RAZZ)
        self.pages[RAZZ['urls'][0]] = devalue({"data": ("ShallowReactive", {"relleno": "x" * 80000, "latestsAgendaEvents-es": EVENTS[:2]}), "prerenderedAt": 1})
        self.assertFalse(self.sync(RAZZ).get('unchanged'))

    def test_datos_con_otra_forma_es_un_fallo_y_no_va_a_la_ia(self):
        self.pages[RAZZ['urls'][0]] = '[{"data":1},["ShallowReactive",2],{"otra":3},[]]'
        out = self.sync(RAZZ)
        self.assertEqual(out['status'], 'failed'); self.assertIn('forma inesperada', out['error'])

    def test_lleialtat_y_caixaforum(self):
        self.pages['https://agenda2.lleialtat.cat/feed?callback=x&start=2026-01-01&end=2027-12-31'] = FEED
        out = self.sync(LLEIALTAT)
        self.assertEqual((out['status'], out['rows_received']), ('completed', 3))
        rows = self.rows('venue_ia_lleialtat')
        self.assertEqual(rows['Ciència entre amigues: Ramats de foc'][2]['normalized']['time_text'], '18:30')
        for url in CAIXA['urls']: self.pages[url] = CARDS
        out = self.sync(CAIXA)
        self.assertEqual((out['status'], out['rows_received']), ('completed', 4))   # las mismas tarjetas en las dos páginas: una ficha por acto
        rows = self.rows('venue_ia_caixaforum')
        raw = rows['Minari. Historia de mi familia'][2]
        self.assertTrue(raw['loagendo']['family_audience'])
        from mvp import catalog
        self.assertTrue(catalog.family_audience(raw, 'venue_ia_caixaforum', 'Minari'))
        self.assertEqual(raw['loagendo']['description'], 'Una família coreana es trasllada a l’Amèrica rural.')

    def test_reintento_tras_http_403(self):
        src = 'venue_ia_caixaforum'
        self.assertFalse(ai_agenda.needs_retry(self.conn, src))
        self.status = 403
        self.assertEqual(self.sync(CAIXA)['status'], 'failed'); self.assertTrue(ai_agenda.needs_retry(self.conn, src))
        for _ in range(ai_agenda.HTTP_RETRIES): self.sync(CAIXA)
        self.assertFalse(ai_agenda.needs_retry(self.conn, src))   # 6 fallos seguidos: ya solo la lectura diaria
        self.status = 200
        for url in CAIXA['urls']: self.pages[url] = CARDS
        self.assertEqual(self.sync(CAIXA)['status'], 'completed'); self.assertFalse(ai_agenda.needs_retry(self.conn, src))


    def test_una_pagina_bloqueada_no_retira_nada_y_se_reintenta(self):
        src = 'venue_ia_caixaforum'
        for url in CAIXA['urls']: self.pages[url] = CARDS
        self.assertEqual(self.sync(CAIXA)['rows_received'], 4)
        blocked = CAIXA['urls'][0]
        real = self.fetch
        self.fetch = lambda url, timeout: (403, url, '') if url == blocked else real(url, timeout)
        self.pages[CAIXA['urls'][1]] = CARDS.replace('Concert familiar.', 'Concert familiar per a tothom.')
        out = self.sync(CAIXA)
        self.assertEqual(out['status'], 'completed')
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM source_records WHERE source=? AND eligibility<>'exclude'", (src,)).fetchone()[0], 4)
        self.assertTrue(ai_agenda.needs_retry(self.conn, src))
        # También cuando las páginas que sí responden no han cambiado.
        self.assertTrue(self.sync(CAIXA).get('unchanged')); self.assertTrue(ai_agenda.needs_retry(self.conn, src))
        self.fetch = real
        self.sync(CAIXA); self.assertFalse(ai_agenda.needs_retry(self.conn, src))


    def test_texto_en_castellano_de_la_propia_sala(self):
        from src import official_translations as ot
        ca = CARDS.replace('data-is-price="4"', 'data-is-mater-id-explotacion="A-CC-06742-0007-GM_1" data-is-price="4"').replace(
            'Una família coreana es trasllada a l’Amèrica rural.', 'Una família coreana es trasllada a l’Amèrica rural dels anys vuitanta amb l’esperança de construir una nova vida. A partir de 7 anys.')
        es = ca.replace('Minari. Historia de mi familia</h2>', 'Minari. Historia de mi familia (VOSE)</h2>').replace('/ca/barcelona/p/minari', '/es/barcelona/p/minari').replace(
            'Una família coreana es trasllada a l’Amèrica rural dels anys vuitanta amb l’esperança de construir una nova vida. A partir de 7 anys.',
            'Una familia coreana se traslada a la América rural de los años ochenta con la esperanza de construir una nueva vida. A partir de 7 años.').replace('<html>', '<html lang="es-ES">')
        agenda = {**CAIXA, 'activa': True, 'traducciones': {'es': ['https://caixaforum.org/es/barcelona/familia?p=30']}}
        for url in CAIXA['urls']: self.pages[url] = ca
        self.sync(agenda)
        self.assertEqual(self.rows('venue_ia_caixaforum')['Minari. Historia de mi familia'][2]['item']['x_id'], 'A-CC-06742-0007-GM_1')
        calls = []
        def fetch(url, timeout): calls.append(url); return 200, url, es
        stats = ot.run_cards(self.conn, fetch, 15, TODAY.isoformat(), real=False, agendas=[agenda])
        self.assertEqual(stats, {'es:ok': 1, 'es:titulo': 1})
        rid = self.conn.execute("SELECT id FROM source_records WHERE source='venue_ia_caixaforum' AND title LIKE 'Minari%'").fetchone()[0]
        got = ot.official_for(self.conn, f'venue_ia_caixaforum:{rid}', 'es')
        self.assertTrue(got['text'].startswith('Una familia coreana se traslada')); self.assertEqual(got['url'], 'https://caixaforum.org/es/barcelona/p/minari.-historia-de-mi-familia-barcelona')
        # El título en castellano de la sala: para enseñarlo en la web en castellano y para el buscador.
        from src import publish_static
        titles = ot.all_titles(self.conn, TODAY.isoformat())
        self.assertEqual(titles, {f'venue_ia_caixaforum:{rid}': {'es': 'Minari. Historia de mi familia (VOSE)'}})
        publish_static._TITLES.clear(); publish_static._TITLES.update(titles)
        try:
            self.assertEqual(publish_static.official_titles({'key': 'guiabcn:1', 'also_in': [f'venue_ia_caixaforum:{rid}']}), {'es': 'Minari. Historia de mi familia (VOSE)'})
            self.assertEqual(publish_static.official_titles({'key': 'guiabcn:2', 'also_in': []}), {})
        finally: publish_static._TITLES.clear()
        # Ya está al día: no se vuelve a pedir la lista.
        self.assertEqual(ot.run_cards(self.conn, fetch, 15, TODAY.isoformat(), real=False, agendas=[agenda]), {}); self.assertEqual(len(calls), 1)
        # Una lista bloqueada no guarda nada.
        self.conn.execute('DELETE FROM official_translations'); self.conn.commit()
        self.assertEqual(ot.run_cards(self.conn, lambda u, t: (403, u, ''), 15, TODAY.isoformat(), real=False, agendas=[agenda]), {'es:http_403': 1})


if __name__ == '__main__':
    unittest.main()

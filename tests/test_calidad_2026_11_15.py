"""Auditoría de calidad (15-11-2026): precio de la página del acto, etiqueta del programa municipal en el título,
párrafos del cuerpo como texto de la ficha."""
import sqlite3, unittest
from src.link_audit import page_price
from src.titles import display_title
from src import organizer_text as ot


class PrecioDeLaPagina(unittest.TestCase):
    def test_entradas(self):
        self.assertEqual(page_price('<p>Entrades anticipades: 13 € · Taquilla: 15 €</p>'), '13 – 15 €')
        self.assertEqual(page_price('<p>Tickets €12</p>'), '12 €')

    def test_sin_palabra_de_precio_no(self):
        self.assertEqual(page_price('<p>El projecte ha costat 40 €</p>'), '')

    def test_aparta_vip_y_consumicion(self):
        self.assertEqual(page_price('<p>Preu: 25€</p><p>Mesa VIP 180 €</p>'), '25 €')
        self.assertEqual(page_price('<p>Consumición mínima 5€</p>'), '')

    def test_miles_no(self):
        self.assertEqual(page_price('<p>Entrada: premi de 1.250 €</p>'), '')

    def test_muchos_importes_es_un_listado(self):
        self.assertEqual(page_price(''.join(f'<li>Entrada {n} €</li>' for n in range(5, 12))), '')


class EtiquetaDelPrograma(unittest.TestCase):
    def test_districte_cultural(self):
        self.assertEqual(display_title("Barcelona Districte Cultural - Cicle 'Pantalla': Projecció \"Sorda\""), 'Projecció "Sorda"')
        self.assertEqual(display_title('Programa Escena – Barcelona Districte Cultural: Espectacle de circ "Caiguda lliure"'), 'Espectacle de circ "Caiguda lliure"')

    def test_otros_prefijos_se_quedan(self):
        self.assertEqual(display_title('Candlelight: Tribut a Coldplay'), 'Candlelight: Tribut a Coldplay')


class CuerpoAnotado(unittest.TestCase):
    def test_promociona_y_aparta_repetidos(self):
        c = sqlite3.connect(':memory:'); ot.initialize(c)
        c.execute('CREATE TABLE IF NOT EXISTS source_records(source,id,title)')
        body = 'Broke Carrey presenta en directo su segundo disco en La Nau, con canciones nuevas y un repertorio de rock argentino actual.'
        rep = 'In the heart of Barcelona, the venue hosts concerts every week with a programme of local and international artists.'
        c.executemany('INSERT INTO source_records VALUES(?,?,?)', [('dice', '1', 'Broke Carrey'), ('dice', '2', 'Barcelona Night'), ('dice', '3', 'Other Night')])
        c.executemany('INSERT INTO organizer_text_shadow(source,id,url,rung,text,fetched_at) VALUES(?,?,?,?,?,?)',
                      [('dice', '1', 'u1', 'cuerpo', body, 'x'), ('dice', '2', 'u2', 'cuerpo', rep, 'x'), ('dice', '3', 'u3', 'cuerpo', rep, 'x')])
        self.assertEqual(ot.promote_body_shadow(c), 1)
        self.assertEqual(c.execute("SELECT id FROM organizer_texts WHERE status='ok'").fetchall(), [('1',)])


if __name__ == '__main__':
    unittest.main()

"""Franja horaria en la página del acto (22-11-2026, Museu Picasso: «de 17 a 19 h» se leía como las 19:00)."""
import unittest
from src.link_audit import page_times


class Franjas(unittest.TestCase):
    def test_hora_de_inicio(self):
        self.assertEqual(page_times('<p>Horaris: de 17 a 19 h</p>'), ['17:00'])
        self.assertEqual(page_times('de 10.30 a 13 h'), ['10:30'])
        self.assertEqual(page_times('17–19 h'), ['17:00'])
        self.assertEqual(page_times('de 17 h a 19 h'), ['17:00'])

    def test_sin_franja_igual_que_antes(self):
        self.assertEqual(page_times('dia 12 a les 19 h'), ['19:00'])
        self.assertEqual(page_times('a les 20.00 h'), ['20:00'])
        self.assertEqual(page_times('Durada: 1 h 30'), [])


if __name__ == '__main__':
    unittest.main()

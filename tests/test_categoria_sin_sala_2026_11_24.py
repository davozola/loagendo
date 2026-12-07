"""La respuesta de categoría de la IA sigue valiendo si solo cambia la sala (24-11-2026)."""
import unittest
from src import ai_assist


class CategoriaSinSala(unittest.TestCase):
    def test_huella_sin_sala(self):
        a = {'titulo': 'Sobreviure a la calor', 'sala': 'CCCB', 'categoria_fuente': '', 'tipo': 'single', 'extracto': 'Xerrada'}
        b = dict(a, sala='Pensament crític per a adolescents')
        self.assertEqual(ai_assist._input_hash('categoria', a), ai_assist._input_hash('categoria', b))
        self.assertNotEqual(ai_assist._input_hash('categoria', a), ai_assist._input_hash('categoria', dict(a, titulo='Otro')))
        self.assertEqual(ai_assist._input_hash('datos', a), ai_assist._hash(a))   # las demás tareas, como antes

    def test_category_for(self):
        ev = {'key': 'x:1', 'title': 'Sobreviure a la calor', 'source_venue': 'CCCB', 'kind': 'single', 'summary': 'Xerrada'}
        old = ai_assist.suggestions
        moved = dict(ev, source_venue='Pensament crític per a adolescents')
        stored = {('categoria', 'x:1'): {'answer': 'charlas', 'confidence': 0.9, 'reason': '', 'model': 'm', 'created_at': '',
                                         'prompt_version': ai_assist.prompt_version('categoria'),
                                         'input_hash': ai_assist._input_hash('categoria', ai_assist.category_payload(ev))}}
        ai_assist.suggestions = lambda conn: stored
        self.addCleanup(lambda: setattr(ai_assist, 'suggestions', old))
        self.assertEqual(ai_assist.category_for(None, 'x:1', moved)['answer'], 'charlas')
        self.assertIsNone(ai_assist.category_for(None, 'x:1', dict(ev, summary='Concert')))


if __name__ == '__main__':
    unittest.main()

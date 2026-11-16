"""Auditoría de completitud (15-11-2026): la ficha canónica sin categoría toma la de sus gemelas."""
import sqlite3, unittest
from mvp import catalog


def _conn(rows):
    c = sqlite3.connect(':memory:')
    c.execute("CREATE TABLE event_classification(source,id,category,status,method,evidence,ambiguous,channels,computed_at)")
    c.executemany("INSERT INTO event_classification(source,id,category,status) VALUES(?,?,?,?)", rows)
    return c


class CategoriaDeGemelas(unittest.TestCase):
    def test_mayoria(self):
        c = _conn([('a', '1', 'musica', 'probable'), ('b', '2', 'musica', 'probable'), ('c', '3', 'talleres', 'confirmada')])
        self.assertEqual(catalog.twin_category(c, ['a:1', 'b:2', 'c:3'])[:2], ('musica', 2))

    def test_ignora_pendientes_y_excluidas(self):
        c = _conn([('a', '1', 'pendiente', 'pendiente'), ('b', '2', 'excluida', 'excluida')])
        self.assertIsNone(catalog.twin_category(c, ['a:1', 'b:2']))

    def test_empate_manda_la_confirmada(self):
        c = _conn([('a', '1', 'musica', 'probable'), ('b', '2', 'escena', 'confirmada')])
        self.assertEqual(catalog.twin_category(c, ['a:1', 'b:2'])[0], 'escena')

    def test_empate_sin_confirmada_no_decide(self):
        c = _conn([('a', '1', 'musica', 'probable'), ('b', '2', 'escena', 'probable')])
        self.assertIsNone(catalog.twin_category(c, ['a:1', 'b:2']))


if __name__ == '__main__':
    unittest.main()

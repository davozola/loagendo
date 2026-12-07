"""Agenda desactivada con «retirar_fichas» (2-12-2026, World Press Photo leía el calendario entero del CCCB)."""
import sqlite3
import unittest
from src import ai_agenda


class RetirarAgenda(unittest.TestCase):
    def test_retira_lo_vigente_y_lo_anota(self):
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE source_records(source TEXT, id TEXT, start_date TEXT, end_date TEXT, eligibility TEXT)')
        conn.execute('CREATE TABLE source_record_retirements(source TEXT, id TEXT, run_id INTEGER, retired_at TEXT, previous_eligibility TEXT, reason TEXT)')
        conn.executemany('INSERT INTO source_records VALUES(?,?,?,?,?)', [('venue_ia_x', 'a', '2026-12-05', '2026-12-05', 'review'),
                         ('venue_ia_x', 'b', '2026-11-01', '2026-11-01', 'review'), ('venue_ia_y', 'c', '2026-12-05', '2026-12-05', 'review')])
        old = ai_agenda.load_agendas
        ai_agenda.load_agendas = lambda: [{'slug': 'x', 'activa': False, 'retirar_fichas': 'no es su programa'}, {'slug': 'y', 'activa': False}]
        self.addCleanup(lambda: setattr(ai_agenda, 'load_agendas', old))
        self.assertEqual(ai_agenda.withdraw_retired_agendas(conn, '2026-12-02'), {'venue_ia_x': 1})
        self.assertEqual(conn.execute("SELECT id, eligibility FROM source_records ORDER BY id").fetchall(), [('a', 'exclude'), ('b', 'review'), ('c', 'review')])
        self.assertIn('no es su programa', conn.execute('SELECT reason FROM source_record_retirements').fetchone()[0])
        self.assertEqual(ai_agenda.withdraw_retired_agendas(conn, '2026-12-02'), {})


if __name__ == '__main__':
    unittest.main()

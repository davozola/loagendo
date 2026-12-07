"""La dirección de una ficha retirada como duplicado lleva a la que queda (26-11-2026, Search Console: 404)."""
import datetime as dt
import sqlite3
import unittest
from src import publish_static as ps


class AliasDuplicados(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('CREATE TABLE source_record_retirements(source TEXT, id TEXT, run_id INTEGER, retired_at TEXT, previous_eligibility TEXT, reason TEXT)')
        self.conn.executemany('INSERT INTO source_record_retirements VALUES(?,?,?,?,?,?)', [
            ('venue_ia_phenomena', 'aaa111aaa111', 1, '2026-11-23T05:10:27+00:00', 'review', 'duplicado de bbb222bbb222: la misma sesión con otro título o enlace'),
            ('venue_ia_phenomena', 'ccc333ccc333', 1, '2026-11-23T05:10:27+00:00', 'review', 'duplicado de ddd444ddd444: la misma sesión'),
            ('venue_ia_phenomena', 'eee555eee555', 1, '2026-11-23T05:10:27+00:00', 'review', 'no sale en la página en 2 lecturas seguidas')])

    def test_alias(self):
        events = [{'key': 'venue_ia_phenomena:bbb222bbb222', 'also_in': []}]
        shards, cards = {}, {}
        target = 'venue_ia_phenomena:bbb222bbb222'
        cards.setdefault(ps.shard_of(target), {})[target] = {'t': 'Phantasma'}
        n = ps._duplicate_aliases(self.conn, events, shards, cards, dt.date(2026, 11, 26))
        self.assertEqual(n, 1)
        key = 'venue_ia_phenomena:aaa111aaa111'
        self.assertEqual(shards[ps.shard_of(key)][key], {'alias_of': target})
        self.assertEqual(cards[ps.shard_of(key)][key], {'t': 'Phantasma'})

    def test_publicada_otra_vez_no(self):
        events = [{'key': 'venue_ia_phenomena:bbb222bbb222', 'also_in': []}, {'key': 'venue_ia_phenomena:aaa111aaa111', 'also_in': []}]
        self.assertEqual(ps._duplicate_aliases(self.conn, events, {}, {}, dt.date(2026, 11, 26)), 0)


if __name__ == '__main__':
    unittest.main()

"""Auditoría del contenido de los enlaces (15-11-2026)."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path

from src import link_audit as la

ACT = '<html><head><title>Lorena Álvarez - Paral·lel 62</title></head><body>' + '<p>Concert de Lorena Álvarez, dimecres 27 de gener de 2027 a les 21 h.</p>' * 6 + '</body></html>'
OTHER = '<html><body>' + '<p>World Groove Gold. Sofía Gabanna Special Guest · 25 noviembre · Jam Session</p>' * 6 + '</body></html>'
HOME = '<html><body>' + '<p>Benvinguts a la sala. Programació, entrades, contacte i com arribar.</p>' * 8 + '</body></html>'


class Veredictos(unittest.TestCase):
    def test_acto_correcto(self):
        self.assertEqual(la.verdict(ACT, 'Lorena Álvarez', '2027-01-27', '2027-01-27'), ('ok', ''))

    def test_otra_fecha_y_otro_acto(self):
        self.assertEqual(la.verdict(OTHER, 'Jam Session', '2026-11-23', '2026-11-23')[0], 'otra_fecha')   # Marula: el enlace era el del día 25
        self.assertEqual(la.verdict(HOME, 'Lorena Álvarez', '2027-01-27', '2027-01-27')[0], 'otro_acto')
        self.assertEqual(la.verdict('<p>hola</p>', 'Lorena Álvarez', '2027-01-27', '2027-01-27')[0], 'sin_texto')

    def test_fechas(self):
        found = la.dates_in(la.fold('Del 3/11 al 9 de desembre · November 17 · 2026-11-20'), 2026)
        self.assertTrue({(11, 3), (12, 9), (11, 17), (11, 20)} <= found)
        self.assertTrue(la.title_found('Simfonies núm. 2 i 3 de Beethoven', la.fold('Simfonies 2 i 3 de Beethoven · Palau')))


class Trabajo(unittest.TestCase):
    def test_anota_sin_cambiar_fichas(self):
        from mvp import catalog
        from src.pipeline import connect
        from src import link_check
        from src.sync import initialize as init_sync
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        conn = connect(Path(tmp.name) / 't.sqlite3'); catalog.initialize(conn); init_sync(conn); link_check.initialize(conn)
        now = dt.datetime(2026, 11, 15, 22, tzinfo=dt.timezone.utc)
        for rid, title, day, url in (('a', 'Lorena Álvarez', '2027-01-27', 'https://p62.test/lorena'), ('b', 'Jam Session', '2026-11-23', 'https://marula.test/jam')):
            conn.execute("INSERT INTO source_records(source,id,title,start_date,end_date,kind,eligibility,evidence_level,source_url,raw_sha256,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         ('venue_x', rid, title, day, day, 'single', 'review', '', url, '', '{}'))
            conn.execute("INSERT INTO link_usage(url,source,id,label,last_seen_at) VALUES(?,?,?,?,?)", (url, 'venue_x', rid, 'Página de la fuente', now.isoformat()))
        conn.commit()
        pages = {'https://p62.test/lorena': ACT, 'https://marula.test/jam': OTHER}
        out = la.run(conn, fetcher=lambda u, t: (200, u, pages[u]), today='2026-11-15', now=now)
        self.assertEqual(out['veredictos'], {'ok': 1, 'otra_fecha': 1})
        totals, bad = la.summary(conn, '2026-11-15')
        self.assertEqual(totals, {'venue_x': {'ok': 1, 'otra_fecha': 1}}); self.assertEqual(bad[0][1], 'Jam Session')
        self.assertEqual(la.run(conn, fetcher=lambda u, t: (200, u, pages[u]), today='2026-11-15', now=now)['revisados'], 0)   # recién mirados: no se repiten
        later = now + dt.timedelta(days=2)
        conn.execute("UPDATE link_usage SET last_seen_at=?", (later.isoformat(),)); conn.commit()
        self.assertEqual(la.run(conn, fetcher=lambda u, t: (200, u, pages[u]), today='2026-11-15', now=later)['revisados'], 1)   # el malo, a los 2 días; el bueno, a los 7
        conn.close()


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""¿A qué reacciona el filtro de caixaforum.org? (15-11-2026). Siete peticiones, todas identificadas como Ontoca; ninguna se
hace pasar por un navegador. No escribe en la base. Guarda el resultado en tmp/prueba-caixaforum-AAAA-MM-DD.txt.

  A  como lee hoy el motor
  B  igual, más las cabeceras de idioma y compresión que envía cualquier cliente HTTP
  C  ficheros públicos del sitio (robots.txt, sitemap.xml)
  D  la web de venta de entradas (otra máquina)
Si alguna lista responde 200, se pasa por el lector de tarjetas para ver cuántos actos salen."""
import datetime as dt
import gzip
import sys
import time
import zlib
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import ai_agenda  # noqa: E402
from src.venue_feeds import USER_AGENT, tls_context  # noqa: E402

BASE = {"Accept": "text/html,application/ld+json;q=0.9,*/*;q=0.5", "User-Agent": USER_AGENT}
FULL = {**BASE, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "ca,es;q=0.8,en;q=0.5", "Accept-Encoding": "gzip, deflate"}
LIST = "https://caixaforum.org/ca/barcelona/familia?p=30"
TESTS = [("A  lista, como hoy", LIST, BASE), ("B  lista, con idioma y compresión", LIST, FULL),
         ("B  exposiciones, con idioma y compresión", "https://caixaforum.org/ca/barcelona/exposiciones", FULL),
         ("C  robots.txt", "https://caixaforum.org/robots.txt", BASE), ("C  sitemap.xml", "https://caixaforum.org/sitemap.xml", BASE),
         ("D  robots.txt de la venta de entradas", "https://ticket.caixaforum.org/robots.txt", BASE),
         ("D  venta de entradas, Barcelona", "https://ticket.caixaforum.org/ca/barcelona", FULL)]


def get(url, headers):
    try:
        with urlopen(Request(url, headers=headers), timeout=25, context=tls_context()) as r:  # nosec B310
            raw = r.read(4_000_000); enc = (r.headers.get("Content-Encoding") or "").lower()
            if enc == "gzip": raw = gzip.decompress(raw)
            elif enc == "deflate": raw = zlib.decompress(raw)
            return r.status, r.headers.get("Server") or "", raw.decode("utf-8", "replace")
    except HTTPError as e:
        return e.code, e.headers.get("Server") or "", (e.read(2000) or b"").decode("utf-8", "replace")
    except (URLError, OSError, ValueError) as e:
        return 0, "", str(e)


def main():
    today = dt.date.today(); lines = ["Lector: " + USER_AGENT]
    agenda = next(a for a in ai_agenda.load_agendas() if a["slug"] == "caixaforum")
    for label, url, headers in TESTS:
        status, server, body = get(url, headers)
        line = f"{label:44} HTTP {status} · {len(body)} caracteres · {server}"
        if status == 200 and "/barcelona/" in url and "caixaforum.org/ca" in url and "ticket." not in url:
            nodes = ai_agenda.card_nodes(body, agenda, today, url)
            has = lambda f: sum(1 for n in nodes if f(n))
            line += f" · {len(nodes)} actos (con hora {has(lambda n: 'T' in n['startDate'])}, con imagen {has(lambda n: n.get('image'))}, con texto {has(lambda n: n.get('description'))})"
        elif status != 200: line += " · " + " ".join(body.split())[:90]
        lines.append(line); time.sleep(4)
    text = "\n".join(lines); print(text)
    out = ROOT / "tmp" / f"prueba-caixaforum-{today.isoformat()}.txt"; out.parent.mkdir(exist_ok=True); out.write_text(text + "\n", encoding="utf-8")
    print("\nGuardado en", out)


if __name__ == "__main__":
    main()

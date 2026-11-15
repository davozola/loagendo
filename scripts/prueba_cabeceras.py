#!/usr/bin/env python3
"""¿Una web que responde 403 a nuestro lector deja pasar la misma petición con las cabeceras de idioma y compresión que envía
cualquier cliente HTTP? (15-11-2026). Dos peticiones por web, siempre identificadas como Ontoca. No escribe en la base.

    python3 scripts/prueba_cabeceras.py                  # Goethe-Institut y 23 Robadors
    python3 scripts/prueba_cabeceras.py https://…         # otra dirección
"""
import datetime as dt
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.venue_feeds import fetch, fetch_full, robots_allows  # noqa: E402

URLS = ["https://www.goethe.de/ins/es/ca/sta/bcn/ver.cfm", "https://23robadors.com/"]


def main():
    lines = []
    for url in sys.argv[1:] or URLS:
        if not robots_allows(url): lines.append(f"{url}\n   su robots.txt no permite leerla: no se pide"); continue
        a = fetch(url); time.sleep(4); b = fetch_full(url); time.sleep(4)
        lines.append(f"{url}\n   como hoy: HTTP {a[0]} · {len(a[2])} caracteres\n   con idioma y compresión: HTTP {b[0]} · {len(b[2])} caracteres")
    text = "\n".join(lines); print(text)
    out = ROOT / "tmp" / f"prueba-cabeceras-{dt.date.today().isoformat()}.txt"; out.parent.mkdir(exist_ok=True); out.write_text(text + "\n", encoding="utf-8")
    print("\nGuardado en", out)


if __name__ == "__main__":
    main()

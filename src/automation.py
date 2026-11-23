"""Bounded, auditable local scheduler for Brollant ingestion jobs.

It deliberately has no daemon or web endpoint: launchd (or another local
scheduler) invokes ``run.py --run-jobs``.  Each job writes its own audit row,
so a crash, a source error, or a disabled connector never hides the state of
the rest of the engine.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

from src.sync import GUIABCN_ENDPOINT, IncrementalSync, now_utc

STALE_LOCK_MINUTES = 240  # 22-10-2026: la publicación llegó a pasar de 2 h y otra pasada la daba por muerta a los 120 min
VALID_KINDS = {"api", "web", "opendata", "venues", "enrich", "media", "media_maintenance", "publish", "dedupe", "places", "eventbrite", "ticketmaster", "xceed", "dice", "ai", "ai_agenda", "organizer_text", "official_dates", "time_rescue", "official_translations", "venue_text", "report", "festival_finder", "audit", "official_images", "radar", "seleccio", "link_audit", "rebuild_candidates"}
# A completed run that returns far fewer rows than the source usually gives is
# a parser or site regression, not success (CCCB once returned 4 rows after 122).
LOW_VOLUME_RATIO = 0.3


def initialize(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS automation_runs (
      id INTEGER PRIMARY KEY AUTOINCREMENT, job_name TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
      kind TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
      result_json TEXT NOT NULL DEFAULT '{}', error TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS automation_runs_job_finished ON automation_runs(job_name, finished_at DESC);
    CREATE TABLE IF NOT EXISTS source_health (
      source TEXT PRIMARY KEY, last_success_at TEXT, last_failure_at TEXT,
      last_status TEXT NOT NULL DEFAULT 'never_run', consecutive_failures INTEGER NOT NULL DEFAULT 0,
      last_error TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS automation_locks (
      name TEXT PRIMARY KEY, held_at TEXT NOT NULL
    );
    """)
    # Proceso que tiene el candado (6-11-2026): si ya no existe, el candado se suelta en la siguiente pasada en vez de esperar
    # STALE_LOCK_MINUTES (la publicación del 5-11 y la del 6-11 murieron a medias y el motor estuvo 4 h sin hacer nada).
    if 'pid' not in {r[1] for r in conn.execute("PRAGMA table_info(automation_locks)")}:
        conn.execute("ALTER TABLE automation_locks ADD COLUMN pid INTEGER")


def _alive(pid):
    try: os.kill(int(pid), 0)
    except ProcessLookupError: return False
    except (PermissionError, OSError, ValueError, TypeError): return True
    return True


def load_config(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError("No existe la configuración de automatización") from error
    except json.JSONDecodeError as error:
        raise ValueError("automation.json no es JSON válido") from error
    if not isinstance(value, dict) or not isinstance(value.get("jobs"), list):
        raise ValueError("automation.json requiere una lista jobs")
    names = set()
    for job in value["jobs"]:
        if not isinstance(job, dict) or not isinstance(job.get("name"), str) or not job["name"]:
            raise ValueError("Cada trabajo requiere name")
        if job["name"] in names: raise ValueError("Los nombres de trabajo deben ser únicos")
        names.add(job["name"])
        if job.get("kind") not in VALID_KINDS: raise ValueError("Tipo de trabajo no permitido: %s" % job.get("kind"))
        if not isinstance(job.get("every_minutes"), int) or not 1 <= job["every_minutes"] <= 10080:
            raise ValueError("every_minutes debe estar entre 1 y 10080")
        if job["kind"] in ("api", "web") and not isinstance(job.get("source"), str):
            raise ValueError("Los trabajos de fuente requieren source")
    return value


def _last_terminal(conn, name):
    row = conn.execute("SELECT finished_at,status FROM automation_runs WHERE job_name=? AND status IN ('completed','failed','interrupted','suspect','partial') ORDER BY id DESC LIMIT 1", (name,)).fetchone()
    if not row or not row[0]: return None
    try: return (dt.datetime.fromisoformat(row[0]),row[1])
    except ValueError: return None


def _due_at(conn, job, now):
    """Trabajo a hora fija («at»: "08:00", hora de Madrid): una vez al día, a partir de esa hora.
    Si falla, se reintenta cada retry_after_minutes (60 por defecto) ese mismo día."""
    from zoneinfo import ZoneInfo
    hour, minute = (int(x) for x in job["at"].split(":"))
    local = now.astimezone(ZoneInfo(job.get("timezone", "Europe/Madrid")))
    target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if local < target: return False
    last = _last_terminal(conn, job["name"])
    if last is None: return True
    finished, status = last
    if finished.tzinfo is None: finished = finished.replace(tzinfo=dt.timezone.utc)
    if finished < target: return True
    return status != "completed" and now - finished >= dt.timedelta(minutes=job.get("retry_after_minutes", 60))


def is_due(conn, job, now):
    if job.get("at"): return _due_at(conn, job, now)
    last = _last_terminal(conn, job["name"])
    if last is None: return True
    finished,status=last
    # A failed connector should be visible and recover automatically, but it
    # must not hammer a site on every 15-minute scheduler wake-up. A job may
    # opt into a longer explicit retry delay; otherwise its normal cadence is
    # used for every terminal result.
    minutes=job.get('retry_after_minutes',job['every_minutes']) if status!='completed' else job['every_minutes']
    return now-finished >= dt.timedelta(minutes=minutes)


def _maintain_media(conn, media_root):
    """Repair references to missing previews without deleting audit metadata."""
    cleared = 0
    rows = conn.execute("SELECT asset_id,local_path FROM media_assets WHERE local_path IS NOT NULL").fetchall()
    for asset_id, local_path in rows:
        if not Path(local_path).is_file():
            conn.execute("UPDATE media_assets SET local_path=NULL,content_type=NULL WHERE asset_id=?", (asset_id,)); cleared += 1
    duplicate_refs = conn.execute("SELECT COUNT(*) FROM (SELECT sha256 FROM media_assets WHERE sha256<>'' GROUP BY sha256 HAVING COUNT(*)>1)").fetchone()[0]
    conn.commit()
    from src.media import retry_transient_download_failures, prune_past_originals
    retried = retry_transient_download_failures(conn)
    past = prune_past_originals(conn)
    return {"cleared_missing_paths": cleared, "deduplicated_file_groups": duplicate_refs, "transient_failures_requeued": retried, **past, "media_root": str(media_root)}


def execute(conn, job, media_root):
    kind = job["kind"]
    if kind == "api":
        source = job["source"]
        endpoint = job.get("endpoint") or (GUIABCN_ENDPOINT if source == "guiabcn" else "")
        if not endpoint.startswith("https://"): raise ValueError("Endpoint HTTPS pendiente para %s" % source)
        return IncrementalSync(conn).run(source, endpoint, page_size=job.get("page_size", 250), max_rows=job.get("max_rows", 10000), timeout_seconds=job.get("timeout_seconds", 180),
                                         organizers_endpoint=job.get("organizers_endpoint", ""), since_days=job.get("since_days", 0))
    if kind == "opendata":
        from src.opendata_bcn import sync as sync_opendata
        return sync_opendata(conn, timeout=job.get("timeout_seconds", 900), file=job.get("file") or None)
    if kind == "venues":
        from src.venue_feeds import sync_enabled
        return sync_enabled(conn, timeout=job.get("timeout_seconds", 25))
    if kind == "web":
        from src.web_agendas import sync
        return sync(conn, job["source"], timeout=job.get("timeout_seconds", 30))
    if kind == "enrich":
        from src.guia_detail import enrich_sources
        return enrich_sources(conn, job.get("limit", 100), timeout=job.get("timeout_seconds", 20))
    if kind == "official_images":   # imagen de la página del propio acto para las fichas sin foto (1-11-2026)
        from src.official_images import run as run_official_images
        return run_official_images(conn, limit=job.get("limit", 120), timeout=job.get("timeout_seconds", 10))
    if kind == "places":
        from src.place_images import fetch_place_images
        return fetch_place_images(conn, media_root, limit=job.get("limit", 60), timeout=job.get("timeout_seconds", 20))
    if kind == "ticketmaster":
        from src.ticketmaster_api import sync as sync_ticketmaster
        return sync_ticketmaster(conn)
    if kind == "xceed":
        from src.xceed_api import sync as sync_xceed
        return sync_xceed(conn)
    if kind == "dice":
        from src.dice_sitemap import sync as sync_dice
        return sync_dice(conn, limit=job.get("limit", 200))
    if kind == "eventbrite":
        from src.eventbrite_api import enrich_eventbrite
        return enrich_eventbrite(conn, job.get("limit", 300), timeout=job.get("timeout_seconds", 20))
    if kind == "ai":
        from src.ai_assist import run as run_ai
        return run_ai(conn, job)
    if kind == "organizer_text":
        from src.organizer_text import run as run_organizer
        return run_organizer(conn, job.get("limit", 150), timeout=job.get("timeout_seconds", 15))
    if kind == "official_dates":
        from src.official_dates import run_all
        return run_all(conn, job)
    if kind == "venue_text":
        from src.venue_text import run as run_venue_text
        return run_venue_text(conn, job)
    if kind == "official_translations":
        from src.official_translations import run as run_official_translations
        return run_official_translations(conn, job)
    if kind == "time_rescue":
        from src.time_rescue import run as run_rescue
        return run_rescue(conn, job)
    if kind == "ai_agenda":
        from src.ai_agenda import run as run_agendas
        return run_agendas(conn, job)
    if kind == "dedupe":
        from src.dedupe import refresh_match_candidates
        result = refresh_match_candidates(conn)
        return {"status": "completed", "pairs": result["pairs"], "records_compared": result["records_compared"], "by_source_pair": result["by_source_pair"]}
    if kind == "festival_finder":
        from src.festival_finder import run as run_finder
        return run_finder(conn, job)
    if kind == "radar":   # radar semanal de música con Mood (2-11-2026): solo informe, no publica nada
        from src.radar_mood import run as run_radar
        return run_radar(conn, job)
    if kind == "rebuild_candidates":   # sesiones recalculadas desde lo guardado tras mejorar un lector (18-11-2026, iCal de Open Data en UTC)
        from src.sync import rebuild_candidates
        return {"sesiones": rebuild_candidates(conn)}
    if kind == "link_audit":   # ¿los enlaces de las fichas llevan al acto? (src/link_audit.py, 15-11-2026)
        from src.link_audit import run as run_link_audit
        return run_link_audit(conn, job)
    if kind == "audit":
        from src.weekly_audit import run as run_audit
        return run_audit(conn, job)
    if kind == "seleccio":   # La Selecció, la newsletter de los jueves (src/seleccio.py, 4-11-2026)
        from src import seleccio
        return seleccio.run(conn, job)
    if kind == "report":
        from src.daily_report import run as run_report
        return run_report(conn, job)
    if kind == "publish":
        from src.publish_static import publish
        return publish(conn, job, media_root=media_root)
    if kind == "media":
        from src.media import download_local_previews
        return download_local_previews(conn, media_root, job.get("limit", 100), job.get("source"))
    return _maintain_media(conn, media_root)


def summarize_failure(result):
    """Texto corto del fallo para alertas y parte (26-10-2026).

    En los trabajos con varias fuentes (agendas-ia, recintos-schema-org) dice cuáles
    fallan y por qué, en vez del JSON entero, que se cortaba antes de llegar a ellas.
    El resultado completo sigue guardado en result_json."""
    parts = next((result.get(k) for k in ("agendas", "venues") if isinstance(result.get(k), list)), None)
    if parts is not None:
        bad = [p for p in parts if p.get("status") != "completed"]
        def why(p):
            text = p.get("error") or "; ".join(map(str, p.get("warnings") or [])) or p.get("status", "")
            return "%s: %s" % (p.get("source") or p.get("slug") or "?", str(text)[:120])
        return "%d de %d fallan · %s" % (len(bad), len(parts), " · ".join(why(p) for p in bad))
    for key in ("error", "reason"):
        if result.get(key): return str(result[key])
    if result.get("warnings"):
        text = "; ".join(map(str, result["warnings"]))
        code = "HTTP %s" % result["http_status"] if result.get("http_status") else ""
        return text if not code or code in text else code + " · " + text
    return json.dumps(result, ensure_ascii=False)


def _median_rows(conn, source, exclude_run_id=None):
    rows = [r[0] for r in conn.execute("SELECT rows_received FROM sync_runs WHERE source=? AND status='completed' AND id<>COALESCE(?,-1) ORDER BY id DESC LIMIT 7", (source, exclude_run_id))]
    if not rows: return None
    rows.sort(); return rows[len(rows) // 2]


def volume_check(conn, source, result):
    """Flag a completed run whose row count collapsed against recent history."""
    if not source or result.get("status") != "completed": return None
    received = result.get("rows_received")
    if received is None: return None
    median = _median_rows(conn, source, result.get("id"))
    if median is None or median < 10: return None
    if received < median * LOW_VOLUME_RATIO:
        return "LOW_VOLUME: %s filas frente a una mediana reciente de %s; posible cambio en la fuente o en el parser" % (received, median)
    return None


def _health(conn, source, status, error=""):
    # «skipped»: el trabajo no se ha podido intentar (p. ej. falta la clave de
    # la API); no dice nada de la salud de la fuente.
    if not source or status == "skipped": return
    now = now_utc()
    previous = conn.execute("SELECT consecutive_failures FROM source_health WHERE source=?", (source,)).fetchone()
    failures = 0 if status == "completed" else (previous[0] if previous else 0) + 1
    conn.execute("""INSERT INTO source_health(source,last_success_at,last_failure_at,last_status,consecutive_failures,last_error)
      VALUES(?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET last_success_at=excluded.last_success_at,
      last_failure_at=excluded.last_failure_at,last_status=excluded.last_status,
      consecutive_failures=excluded.consecutive_failures,last_error=excluded.last_error""",
      (source, now if status == "completed" else None, now if status != "completed" else None, status, failures, error[:500]))


def run_due(conn, config, media_root, *, force=False, now=None):
    initialize(conn)
    now = now or dt.datetime.now(dt.timezone.utc)
    # Un candado más viejo que esto se da por abandonado. 30 minutos se quedaba
    # corto: una publicación que recalcula todo el catálogo puede pasar de 30
    # minutos y otra pasada la daba por muerta (18-10-2026).
    stale_before = (now - dt.timedelta(minutes=STALE_LOCK_MINUTES)).isoformat(timespec="seconds")
    with conn:
        conn.execute("DELETE FROM automation_locks WHERE name='engine' AND held_at<?", (stale_before,))
        owner = conn.execute("SELECT pid FROM automation_locks WHERE name='engine'").fetchone()
        if owner and owner[0] and int(owner[0]) != os.getpid() and not _alive(owner[0]):
            conn.execute("DELETE FROM automation_locks WHERE name='engine'")   # su proceso ya no existe
        acquired = conn.execute("INSERT OR IGNORE INTO automation_locks(name,held_at,pid) VALUES ('engine',?,?)", (now_utc(), os.getpid())).rowcount
    if not acquired:
        return {"ran_at": now.isoformat(timespec="seconds"), "outcomes": [], "status": "engine_busy"}
    # launchd may terminate a process during logout, sleep, or an upgrade.
    # A row left running must never suppress the next safe retry or disguise
    # a stale job as an active sync.
    with conn:
        conn.execute("""UPDATE automation_runs SET status='interrupted',finished_at=?,
          error='Proceso interrumpido antes de finalizar' WHERE status='running'""", (now_utc(),))
    outcomes = []
    # Encargo de una sola vez (1-11-2026): volver a publicar actos retirados por lecturas a medias. Se prepara con
    # scripts/restaurar_retirados.py --encargar y se aplica aquí, con el candado puesto (no hay otra escritura a la vez).
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("restaurar_retirados", Path(__file__).resolve().parents[1] / "scripts" / "restaurar_retirados.py")
        restore = importlib.util.module_from_spec(spec); spec.loader.exec_module(restore)
        done = restore.run_pending(conn)
        if done: outcomes.append({"name": "restaurar-retirados", "status": "completed", "result": done})
    except Exception as error:
        outcomes.append({"name": "restaurar-retirados", "status": "failed", "error": str(error)[:300]})
    try:
        for job in config["jobs"]:
            if not job.get("enabled", True):
                outcomes.append({"name": job["name"], "status": "disabled"}); continue
            if not force and not is_due(conn, job, now):
                outcomes.append({"name": job["name"], "status": "not_due"}); continue
            source = job.get("source", "")
            with conn:
                run_id = conn.execute("INSERT INTO automation_runs(job_name,source,kind,started_at,status) VALUES(?,?,?,?,?)", (job["name"], source, job["kind"], now_utc(), "running")).lastrowid
            try:
                result = execute(conn, job, media_root)
                status = "completed" if result.get("status", "completed") == "completed" else result.get("status", "failed")
                error = "" if status == "completed" else summarize_failure(result)
                anomaly = volume_check(conn, source, result)
                if anomaly:
                    status, error = "suspect", anomaly; result = {**result, "anomaly": anomaly}
            except Exception as exc:
                result, status, error = {}, "failed", str(exc)
            with conn:
                conn.execute("UPDATE automation_runs SET finished_at=?,status=?,result_json=?,error=? WHERE id=?", (now_utc(), status, json.dumps(result, ensure_ascii=False, sort_keys=True), error[:1000], run_id))
                _health(conn, source, status, error)
            outcomes.append({"name": job["name"], "source": source, "status": status, "result": result, "error": error})
        # Vigilancia de horas por fuente (23-10-2026): si una fuente que daba horas deja de darlas, alerta y aviso.
        horas = None
        if any(o.get("status") not in ("disabled", "not_due") for o in outcomes):
            try:
                from src.time_health import check as _time_check
                horas = _time_check(conn)
            except Exception as exc:
                horas = {"error": str(exc)}
        # Volumen por fuente, trabajos que fallan y web sin publicar; avisa por correo de lo nuevo (25-10-2026).
        vigilancia = None
        if any(o.get("status") not in ("disabled", "not_due") for o in outcomes):
            try:
                from src.source_watch import check as _watch
                vigilancia = _watch(conn, config)
            except Exception as exc:
                vigilancia = {"error": str(exc)}
        return {"ran_at": now.isoformat(timespec="seconds"), "outcomes": outcomes, "horas": horas, "vigilancia": vigilancia}
    finally:
        with conn: conn.execute("DELETE FROM automation_locks WHERE name='engine'")


def status(conn):
    initialize(conn)
    from src.time_health import open_alerts
    return {
        "alerts": open_alerts(conn),
        "health": [dict(zip(("source", "last_success_at", "last_failure_at", "last_status", "consecutive_failures", "last_error"), row)) for row in conn.execute("SELECT source,last_success_at,last_failure_at,last_status,consecutive_failures,last_error FROM source_health ORDER BY source")],
        "recent_runs": [dict(zip(("job_name", "source", "kind", "started_at", "finished_at", "status", "error"), row)) for row in conn.execute("SELECT job_name,source,kind,started_at,finished_at,status,error FROM automation_runs ORDER BY id DESC LIMIT 100")],
    }

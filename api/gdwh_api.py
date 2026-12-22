"""
gdwh_api.py  –  GDWH API v2: Imports (DataPackages) per ID-Liste löschen

Entspricht in Swagger «DELETE imports»:
  DELETE /api/geodatasets/{gdsKey}/data/imports/{datapackageId}?email=...
Die Antwort bestätigt nur die Annahme des Löschauftrags; die Löschung selbst
läuft im GDWH asynchron als Job weiter (Abschluss-Mail an "email", falls gesetzt).
Den Job-Stand liefert GET /api/jobs/{jobId}.

Wichtig: immer nur EIN Lösch-Job zur Zeit. Am Ende jedes Jobs synchronisiert
GDWH; läuft dann bereits der nächste DELETE, bricht die Synchronisation ab
(Auskunft Team GDWH, 2026-12-22). Deshalb wartet die GUI pro DataPackage, bis
der Job fertig ist (gdwh_wait_for_job), plus GDWH_JOB_SETTLE_S Sekunden.

Swagger: PROD https://ltgdwh.adr.admin.ch/gdwh-api/v2/swagger/index.html
         INT  https://ltgdwhi.adr.admin.ch/gdwh-api/v2/swagger/index.html

Anmeldung: Windows SSPI/Kerberos (Paket requests-negotiate-sspi) – der
angemeldete Windows-User, wie im Browser. Kein Benutzername/Passwort im Tool.
"""

import json
import re
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

import requests

from .listfile import clean_list_line, read_list_text
from .stac_api import STAC_SSL_VERIFY

GDWH_ENVIRONMENTS = {
    "INT":  "https://ltgdwhi.adr.admin.ch/gdwh-api/v2/",
    "PROD": "https://ltgdwh.adr.admin.ch/gdwh-api/v2/",
}

# GDS, deren Imports im Tool gelöscht werden dürfen. SB_DSM_PUNKTWOLKE fehlt
# bewusst: nur das Team GDWH darf dort löschen (sonst Konflikt mit dem ReleaseKey).
GDWH_DELETE_GDS_KEYS = ("SB_DOP_DMC", "SB_DOP", "SB_DOP_16", "SB_DSM")

# GDWH-Zertifikate stammen von der Bundes-CA. Diese liegt im Windows-
# Zertifikatsspeicher (der Browser vertraut der Swagger-Seite), aber nicht im
# certifi-Bundle von requests. Deshalb dasselbe kombinierte Bundle (certifi +
# Windows ROOT/CA) wie für STAC – die TLS-Prüfung bleibt aktiv. Notfalls hier
# den Pfad zu einer PEM-Datei der Bundes-CA eintragen.
GDWH_SSL_VERIFY: Union[bool, str] = STAC_SSL_VERIFY

_UUID_RE  = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_JOB_ID_RE = re.compile(r"[A-Za-z0-9-]{1,64}")

# Warten auf Lösch-Jobs
GDWH_JOB_POLL_S     = 10       # Abfrage-Intervall GET /api/jobs/{id}
GDWH_JOB_TIMEOUT_S  = 30 * 60  # danach fragt die GUI, ob weiter gewartet wird
GDWH_JOB_MAX_ERRORS = 6        # so viele fehlgeschlagene Abfragen in Folge → Rückfrage
GDWH_JOB_SETTLE_S   = 25       # Pause nach Job-Ende vor dem nächsten DELETE

# Job-Status (Feld "status"). Live bestätigt ist nur "Enqueued" (PROD,
# 2026-12-22); Swagger dokumentiert das Feld ohne Enum. Die übrigen Werte sind
# gängige Bezeichnungen (u.a. Hangfire). Ein unbekannter Status gilt als «läuft
# noch» – so wird nie zu früh weitergelöscht, schlimmstenfalls greift das Timeout.
# Vergleich ohne Gross-/Kleinschreibung, Leer-, Binde- und Unterstriche.
_JOB_RUNNING = {"enqueued", "queued", "scheduled", "awaiting", "pending", "created",
                "new", "processing", "running", "inprogress", "started"}
_JOB_SUCCESS = {"succeeded", "success", "successful", "completed", "complete",
                "done", "finished", "ok"}
# "deleted" = Job verworfen (Hangfire) – lieber anhalten als weiterlöschen
_JOB_FAILED  = {"failed", "failure", "error", "faulted", "cancelled", "canceled",
                "aborted", "deleted"}


def is_datapackage_id(value: str) -> bool:
    """DataPackage-IDs im GDWH sind UUIDs. Die Prüfung verhindert zugleich,
    dass beliebiger Text (z.B. '../') in den Request-Pfad gelangt."""
    return bool(_UUID_RE.fullmatch(value))


def is_plausible_email(value: str) -> bool:
    return bool(_EMAIL_RE.fullmatch(value))


def parse_datapackage_ids(text: str) -> Tuple[List[str], List[str], List[Tuple[int, str]]]:
    """Liest DataPackage-IDs aus Text, eine ID pro Zeile.

    Leerzeilen werden übersprungen, Leerzeichen sowie Anführungszeichen und
    Trennzeichen am Rand entfernt (Kopien aus CSV/JSON). Doppelte IDs (Gross-/
    Kleinschreibung egal) werden nur einmal übernommen.
    Rückgabe: (ids, doppelte, ungültige als (Zeilennummer, Inhalt))."""
    ids: List[str] = []
    duplicates: List[str] = []
    invalid: List[Tuple[int, str]] = []
    seen = set()
    for line_no, line in enumerate(text.splitlines(), start=1):
        value = clean_list_line(line)
        if not value:
            continue
        if not is_datapackage_id(value):
            invalid.append((line_no, value))
            continue
        if value.lower() in seen:
            duplicates.append(value)
            continue
        seen.add(value.lower())
        ids.append(value)
    return ids, duplicates, invalid


def read_datapackage_id_file(path: Union[str, Path]) -> Tuple[List[str], List[str], List[Tuple[int, str]]]:
    """Liest eine TXT-Datei mit DataPackage-IDs (siehe parse_datapackage_ids);
    Kodierung siehe listfile.read_list_text."""
    return parse_datapackage_ids(read_list_text(path))


def gdwh_delete_url(env: str, gds_key: str, datapackage_id: str) -> str:
    return f"{GDWH_ENVIRONMENTS[env]}api/geodatasets/{gds_key}/data/imports/{datapackage_id}"


def _gdwh_session() -> requests.Session:
    """Session mit frischer SSPI-Auth und direkter Verbindung.

    GDWH ist intern; der Bundes-Proxy ist nur für das Internet, über ihn bricht
    der mehrstufige SSPI-Handshake ab (401). trust_env=False ignoriert Proxy-
    Umgebungsvariablen und den Windows-System-Proxy zuverlässig (ein leeres
    Session.proxies allein wird von Umgebungsvariablen übersteuert). Die Session
    hält die TCP-Verbindung für den Handshake offen – pro Request eine neue."""
    try:
        from requests_negotiate_sspi import HttpNegotiateAuth
    except ImportError:
        raise RuntimeError(
            "Python-Paket 'requests-negotiate-sspi' fehlt (Windows-Anmeldung am GDWH).\n"
            "Installieren mit:  python -m pip install --user requests-negotiate-sspi")
    s = requests.Session()
    s.trust_env = False
    s.proxies   = {"http": "", "https": ""}
    s.auth      = HttpNegotiateAuth()
    s.verify    = GDWH_SSL_VERIFY
    return s


def gdwh_delete_import(env: str, gds_key: str, datapackage_id: str,
                       email: str = "") -> requests.Response:
    """Löscht einen Import (DataPackage) wie «DELETE imports» in Swagger.

    WARNUNG: unwiderruflich. Gibt die Response unverändert zurück – jeder
    Statuscode, damit die GUI Code und Response body wie Swagger anzeigen kann.
    Netzwerkfehler (requests.RequestException) werden weitergereicht.
    GDS und ID werden vorab geprüft: SB_DSM_PUNKTWOLKE und Nicht-UUIDs werden
    nie gesendet (ValueError)."""
    if env not in GDWH_ENVIRONMENTS:
        raise ValueError(f"Unbekannte Umgebung: {env!r}")
    if gds_key not in GDWH_DELETE_GDS_KEYS:
        raise ValueError(f"GDS {gds_key!r} darf in diesem Tool nicht gelöscht werden.")
    if not is_datapackage_id(datapackage_id):
        raise ValueError(f"Keine gültige DatapackageID (UUID): {datapackage_id!r}")
    email  = (email or "").strip()
    params = {"email": email} if email else None
    with _gdwh_session() as s:
        return s.delete(gdwh_delete_url(env, gds_key, datapackage_id),
                        params=params, timeout=(30, 120))


# ─── Lösch-Jobs ───────────────────────────────────────────────────────────────

def gdwh_job_id(r: requests.Response) -> Optional[str]:
    """Job-ID aus der DELETE-Antwort, z.B. {"id": "3470", "status": "Enqueued",
    "url": ".../api/jobs/3470", ...}. None, wenn keine brauchbare ID drinsteht.
    Die ID wird geprüft, weil sie in den Pfad von GET /api/jobs/{id} kommt."""
    try:
        body = r.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    job_id = str(body.get("id") or body.get("jobId") or "").strip()
    return job_id if _JOB_ID_RE.fullmatch(job_id) else None


def gdwh_job_url(env: str, job_id: str) -> str:
    return f"{GDWH_ENVIRONMENTS[env]}api/jobs/{job_id}"


def gdwh_get_job(env: str, job_id: str) -> Dict:
    """Job-Stand wie «GET jobs» in Swagger. HTTP-Fehler → requests.HTTPError,
    keine JSON-Antwort → ValueError."""
    if env not in GDWH_ENVIRONMENTS:
        raise ValueError(f"Unbekannte Umgebung: {env!r}")
    if not _JOB_ID_RE.fullmatch(job_id or ""):
        raise ValueError(f"Keine gültige Job-ID: {job_id!r}")
    with _gdwh_session() as s:
        r = s.get(gdwh_job_url(env, job_id), timeout=(30, 60))
    r.raise_for_status()
    job = r.json()
    if not isinstance(job, dict):
        raise ValueError(f"Unerwartete Antwort für Job {job_id}: {str(job)[:200]}")
    return job


def gdwh_job_state(job: Dict) -> str:
    """Ordnet das Feld "status" ein: 'running', 'success', 'failed' oder
    'unknown' (wird beim Warten wie 'running' behandelt)."""
    status = re.sub(r"[\s_-]", "", str(job.get("status") or "")).lower()
    if status in _JOB_SUCCESS:
        return "success"
    if status in _JOB_FAILED:
        return "failed"
    if status in _JOB_RUNNING:
        return "running"
    return "unknown"


def gdwh_wait_for_job(env: str, job_id: str, stop: threading.Event,
                      on_poll: Optional[Callable[[Optional[Dict], str, float], None]] = None,
                      timeout: float = GDWH_JOB_TIMEOUT_S,
                      interval: float = GDWH_JOB_POLL_S,
                      max_errors: int = GDWH_JOB_MAX_ERRORS
                      ) -> Tuple[str, Optional[Dict], str]:
    """Fragt den Job alle interval Sekunden ab, bis er fertig ist.

    on_poll(job, fehler, sekunden) nach jeder Abfrage: job bei Erfolg, sonst
    None und fehler mit der Meldung.
    Rückgabe (ergebnis, letzter Job-Stand, letzte Fehlermeldung) mit ergebnis:
      'success' / 'failed' – Job abgeschlossen
      'stopped'            – stop wurde gesetzt
      'timeout'            – nach timeout Sekunden noch nicht fertig
      'error'              – max_errors Abfragen in Folge fehlgeschlagen
    Bei 'timeout'/'error' entscheidet der Aufrufer (weiter warten = erneut
    aufrufen); der Job läuft im GDWH so oder so weiter."""
    start  = time.monotonic()
    job: Optional[Dict] = None
    errors, last_err = 0, ""
    while True:
        if stop.wait(interval):
            return "stopped", job, last_err
        elapsed = time.monotonic() - start
        try:
            job, errors = gdwh_get_job(env, job_id), 0
        except (requests.RequestException, ValueError) as exc:
            errors  += 1
            last_err = (describe_request_error(exc) if isinstance(exc, requests.RequestException)
                        else str(exc))
            if on_poll:
                on_poll(None, last_err, elapsed)
            if errors >= max_errors:
                return "error", job, last_err
        else:
            if on_poll:
                on_poll(job, "", elapsed)
            state = gdwh_job_state(job)
            if state in ("success", "failed"):
                return state, job, ""
        if elapsed >= timeout:
            return "timeout", job, last_err


# ─── Ausgabe ──────────────────────────────────────────────────────────────────

def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) > limit:
        text = f"{text[:limit]}\n… ({len(text) - limit} Zeichen gekürzt)"
    return text or "(leer)"


def format_response_body(r: requests.Response, limit: int = 3000) -> str:
    """Response body wie in Swagger: JSON eingerückt, sonst Rohtext (gekürzt)."""
    text = r.text or ""
    try:
        text = json.dumps(r.json(), indent=2, ensure_ascii=False)
    except ValueError:
        pass
    return _truncate(text, limit)


def format_job(job: Optional[Dict], limit: int = 3000) -> str:
    """Job-Stand eingerückt wie in Swagger (gekürzt)."""
    return _truncate(json.dumps(job, indent=2, ensure_ascii=False) if job else "", limit)


def describe_request_error(exc: Exception) -> str:
    """Verständliche Meldung, wenn keine HTTP-Antwort zurückkam."""
    if isinstance(exc, requests.exceptions.SSLError):
        return (f"TLS-Zertifikat nicht prüfbar: {exc}\n"
                "→ GDWH_SSL_VERIFY in api/gdwh_api.py prüfen (PEM der Bundes-CA).")
    # ConnectTimeout erbt von ConnectionError: Request kam sicher nicht an
    if isinstance(exc, requests.exceptions.ConnectionError):
        return f"Keine Verbindung zum GDWH: {exc}\n→ Bundesnetz/VPN prüfen."
    if isinstance(exc, requests.exceptions.Timeout):
        return (f"Keine Antwort innerhalb der Wartezeit: {exc}\n"
                "→ Status unbekannt – der Auftrag kann trotzdem angekommen sein, im GDWH prüfen.")
    return f"{type(exc).__name__}: {exc}"

"""
gdwh_api.py  –  GDWH API v2: Imports (DataPackages) per ID-Liste löschen

Entspricht in Swagger «DELETE imports»:
  DELETE /api/geodatasets/{gdsKey}/data/imports/{datapackageId}?email=...
Die Antwort bestätigt nur die Annahme des Löschauftrags; die Löschung selbst
läuft im GDWH asynchron als Job weiter (Abschluss-Mail an "email", falls gesetzt).

Swagger: PROD https://ltgdwh.adr.admin.ch/gdwh-api/v2/swagger/index.html
         INT  https://ltgdwhi.adr.admin.ch/gdwh-api/v2/swagger/index.html

Anmeldung: Windows SSPI/Kerberos (Paket requests-negotiate-sspi) – der
angemeldete Windows-User, wie im Browser. Kein Benutzername/Passwort im Tool.
"""

import json
import re
from pathlib import Path
from typing import List, Tuple, Union

import requests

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
        value = line.strip().strip("\"',;").strip()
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
    """Liest eine TXT-Datei mit DataPackage-IDs (siehe parse_datapackage_ids).
    Erkennt UTF-8 (mit/ohne BOM) und UTF-16 mit BOM – Letzteres schreibt
    Windows PowerShell 5.1 bei "> datei.txt" bzw. Out-File."""
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    return parse_datapackage_ids(text)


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


def format_response_body(r: requests.Response, limit: int = 3000) -> str:
    """Response body wie in Swagger: JSON eingerückt, sonst Rohtext (gekürzt)."""
    text = r.text or ""
    try:
        text = json.dumps(r.json(), indent=2, ensure_ascii=False)
    except ValueError:
        pass
    text = text.strip()
    if len(text) > limit:
        text = f"{text[:limit]}\n… ({len(text) - limit} Zeichen gekürzt)"
    return text or "(leer)"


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

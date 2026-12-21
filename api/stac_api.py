"""
stac_api.py  –  STAC API Hilfsfunktionen für ch.swisstopo.spezialbefliegungen

Importiert von GUI_STAC_GDWH_delete.py.
Kurzinfo im Projektordner:  python -m api.stac_api
"""

import atexit
import logging
import os
import re
import ssl
import tempfile
import certifi
import requests
from urllib.parse import urljoin, urlsplit
from typing import Dict, List, Optional, Tuple, Union

from .listfile import clean_list_line


# Firmenproxy für externe Verbindungen (data.geo.admin.ch / sys-data.int.bgdi.ch)
_PROXY = {
    "http":  "http://proxy-bvcol.admin.ch:8080",
    "https": "http://proxy-bvcol.admin.ch:8080",
}

# INT/PROD sind öffentliche Endpunkte (sys-data.int.bgdi.ch / data.geo.admin.ch)
# mit regulär vertrauenswürdigen Zertifikaten – anders als GDWH (interne CA)
# gibt es hier keinen Grund, die TLS-Prüfung zu deaktivieren. DELETE-Requests
# tragen HTTP-Basic-Auth-Credentials; ohne Zertifikatsprüfung wären diese
# gegenüber einem Man-in-the-Middle im Netzwerkpfad ungeschützt.
#
# Der Bundes-Proxy bricht TLS teilweise auf (SSL-Inspection) und signiert dann
# mit der Bundes-CA neu – betrifft nicht alle Hosts gleich (INT ja, PROD nein).
# Diese CA liegt im Windows-Zertifikatsspeicher, aber nicht im certifi-Bundle
# von requests -> CERTIFICATE_VERIFY_FAILED. Deshalb wird ein kombiniertes
# Bundle (certifi + Windows ROOT/CA) erzeugt, die Prüfung bleibt aktiv.
STAC_SSL_VERIFY: Union[bool, str] = True

_log = logging.getLogger(__name__)


def _build_ca_bundle() -> Union[bool, str]:
    """Erzeugt eine PEM-Datei aus certifi + Windows-Zertifikatsspeicher.
    Gibt den Pfad zurück, bei Fehler/Nicht-Windows True (= nur certifi)."""
    if not hasattr(ssl, "enum_certificates"):
        return True
    try:
        pems = [open(certifi.where(), encoding="ascii").read()]
        for store in ("ROOT", "CA"):
            for der, enc, trust in ssl.enum_certificates(store):
                # Nur X.509 mit Serverauth-Vertrauen (trust=True = alle Zwecke)
                if enc == "x509_asn" and (trust is True or "1.3.6.1.5.5.7.3.1" in trust):
                    pems.append(ssl.DER_cert_to_PEM_cert(der))
        fd, path = tempfile.mkstemp(prefix="stac_ca_", suffix=".pem")
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write("\n".join(pems))
        atexit.register(lambda: os.path.exists(path) and os.remove(path))
        _log.debug("CA-Bundle erzeugt: %s (%d Zertifikate)", path, len(pems) - 1)
        return path
    except Exception as e:
        _log.warning("Windows-Zertifikate nicht ladbar, nur certifi: %s", e)
        return True


STAC_SSL_VERIFY = _build_ca_bundle()

COLLECTION_ID = "ch.swisstopo.spezialbefliegungen"

# CloudFront blockiert HEAD/GET (ohne Range) für Objekte > 50 GB mit Status 400
# (siehe swisstopo-Anleitung "Downloading Large Assets (> 50 GB)"). Ein 400 auf
# HEAD ist für solche Assets also korrekt und kein echter Fehler – siehe
# _probe_large_asset/check_asset_info.
LARGE_ASSET_THRESHOLD_BYTES = 50 * 1024 ** 3

# STAC API v1 (STAC 1.0.0). Pfadsegment ist "v1", nicht "v1.0" (liefert 404);
# v0.9 ist abgekündigt. Der abschliessende "/" ist Pflicht: urljoin() ersetzt
# sonst das letzte Segment und die Requests gingen an /api/stac/collections/...
# Umbenannte Asset-Felder (eo:gsd -> gsd, checksum:multihash -> file:checksum)
# werden von diesem Tool nicht ausgewertet.
ENVIRONMENTS = {
    "INT":  "https://sys-data.int.bgdi.ch/api/stac/v1/",
    "PROD": "https://data.geo.admin.ch/api/stac/v1/",
}

# ÜBERBRÜCKUNG: v1 akzeptiert kein Basic Auth mehr, nur noch JWT via AWS
# Cognito (https://docs.geo.admin.ch/download-data/stac-api/authentication.html:
# "Basic authentication and token authentication were removed in STAC API
# version v1"). Basic-Credentials werden von v1 stillschweigend ignoriert ->
# 401 "Authentication credentials were not provided.". v0.9 wertet Basic Auth
# weiterhin aus (live geprüft 2026-09-23, INT+PROD) und arbeitet auf denselben
# Daten. Deshalb laufen Schreib-Requests (DELETE, Upload-Abort) vorerst über
# v0.9, Lese-Requests über v1. Entfernen, sobald JWT-Auth umgesetzt ist –
# spätestens wenn v0.9 abgeschaltet wird.
_V1_SEGMENT   = "/api/stac/v1/"
_V09_SEGMENT  = "/api/stac/v0.9/"


def _write_base(base_url: str) -> str:
    """Leitet aus der v1-Basis-URL die v0.9-Basis-URL für Schreib-Requests ab."""
    if _V1_SEGMENT not in base_url:
        raise ValueError(f"Unerwartete STAC-Basis-URL (kein '{_V1_SEGMENT}'): {base_url}")
    return base_url.replace(_V1_SEGMENT, _V09_SEGMENT, 1)

# Hash-Routing-Basis des STAC-Browsers je Umgebung (für Kunden-Weitergabe).
# INT läuft direkt auf der Domain-Root, PROD unter /browser/index.html.
_BROWSER_BASE = {
    "INT":  "https://sys-data.int.bgdi.ch/#/collections/{cid}",
    "PROD": "https://data.geo.admin.ch/browser/index.html#/collections/{cid}",
}


def browser_url(env: str, item_id: Optional[str] = None) -> str:
    """Liefert den STAC-Browser-Link zur Collection, optional zu einem Item."""
    url = _BROWSER_BASE[env].format(cid=COLLECTION_ID)
    if item_id:
        url += f"/items/{item_id}"
    return url + "?.language=en"


AUFTRAGSTYPEN: Dict[str, str] = {
    "KRY (Kryosphäre)":   "kry",
    "RAM (Rapidmapping)": "ram",
    "Alle":               "",
}

EXT_PRESETS: List[Tuple[str, List[str]]] = [
    ("tif / tiff",      [".tif", ".tiff"]),
    ("copc.laz / laz",  [".copc.laz", ".laz"]),
    ("jpg / jpeg",      [".jpg", ".jpeg"]),
    ("kml",             [".kml"]),
    ("txt",             [".txt"]),
]


# ─── Interne Session-Funktionen ───────────────────────────────────────────────

# None = noch nicht getestet, True/False = Ergebnis des ersten Verbindungsversuchs.
# Ausserhalb des Bundesnetz (z.B. privater Rechner) ist proxy-bvcol.admin.ch nicht
# auflösbar -> nach einmaligem ProxyError auf Direktverbindung umschalten.
_USE_PROXY: Optional[bool] = None


def _request(method, url: str, **kwargs) -> requests.Response:
    global _USE_PROXY
    if _USE_PROXY is False:
        return method(url, proxies=None, **kwargs)
    try:
        r = method(url, proxies=_PROXY, **kwargs)
        _USE_PROXY = True
        return r
    except requests.exceptions.ProxyError:
        _USE_PROXY = False
        return method(url, proxies=None, **kwargs)


def _session_get(url: str, auth: Tuple, params: dict = None) -> requests.Response:
    return _request(requests.get, url, auth=auth, params=params,
                    verify=STAC_SSL_VERIFY, timeout=(30, 60))


def _session_delete(url: str, auth: Tuple) -> requests.Response:
    return _request(requests.delete, url, auth=auth,
                    verify=STAC_SSL_VERIFY, timeout=(30, 60))


def _session_post(url: str, auth: Tuple, json_body: dict = None) -> requests.Response:
    return _request(requests.post, url, auth=auth, json=json_body,
                    verify=STAC_SSL_VERIFY, timeout=(30, 60))


# ─── Öffentliche API-Funktionen ───────────────────────────────────────────────

def get_item_direct(base_url: str, auth: Tuple, item_id: str) -> Optional[Dict]:
    """Holt ein einzelnes Item per exakter ID. Gibt None bei 404 zurück."""
    url = urljoin(base_url, f"collections/{COLLECTION_ID}/items/{item_id.strip()}")
    r = _session_get(url, auth)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def get_collection_items(base_url: str, auth: Tuple, log_fn=print) -> List[Dict]:
    """Holt alle Items der Collection mit Paginierung."""
    all_items = []
    url    = urljoin(base_url, f"collections/{COLLECTION_ID}/items")
    params = {"limit": 1000}
    while url:
        r = _session_get(url, auth, params)
        r.raise_for_status()
        data = r.json()
        all_items.extend(data.get("features", []))
        nxt = next((lk for lk in data.get("links", []) if lk.get("rel") == "next"), None)
        if nxt:
            url    = nxt["href"]
            params = None
            log_fn(f"  Paginierung … bisher {len(all_items)} Items geladen\n")
        else:
            url = None
    return all_items


def _error_reason(r: requests.Response) -> str:
    """Extrahiert eine möglichst aussagekräftige Fehlermeldung aus einer
    fehlgeschlagenen Response – STAC/OGC-API-Fehler kommen meist als JSON
    ({"code": ..., "description": ...} o.ä.), sonst Klartext/Statustext."""
    try:
        data = r.json()
        if isinstance(data, dict):
            msg = data.get("description") or data.get("detail") or data.get("message")
            if msg:
                # "description" kommt bei Validierungsfehlern oft als Liste
                # von Einzelmeldungen zurück (z.B. ["Asset X has still an
                # upload in progress"]) statt als einzelner String.
                if isinstance(msg, list):
                    return "; ".join(str(m) for m in msg)
                return str(msg)
    except ValueError:
        pass
    text = (r.text or "").strip()
    if text:
        return text[:300]
    return r.reason or ""


def delete_asset(base_url: str, auth: Tuple,
                 item_id: str, asset_key: str) -> Tuple[bool, int, str]:
    """Löscht einen einzelnen Asset.
    Gibt (Erfolg, HTTP-Statuscode, Fehlermeldung bei Misserfolg) zurück."""
    url = urljoin(_write_base(base_url),
                  f"collections/{COLLECTION_ID}/items/{item_id}/assets/{asset_key}")
    r = _session_delete(url, auth)
    ok = r.status_code in (200, 204)
    return ok, r.status_code, ("" if ok else _error_reason(r))


def delete_item(base_url: str, auth: Tuple, item_id: str) -> Tuple[bool, int, str]:
    """Löscht ein Item vollständig (nur wenn leer).
    Gibt (Erfolg, HTTP-Statuscode, Fehlermeldung bei Misserfolg) zurück."""
    url = urljoin(_write_base(base_url), f"collections/{COLLECTION_ID}/items/{item_id}")
    r = _session_delete(url, auth)
    ok = r.status_code in (200, 204)
    return ok, r.status_code, ("" if ok else _error_reason(r))


def list_asset_uploads(base_url: str, auth: Tuple, item_id: str, asset_key: str,
                       status: Optional[str] = "in-progress") -> Tuple[bool, int, object]:
    """Listet Multipart-Uploads eines Assets (STAC Upload-Extension, rein
    lesend) – dient dazu, einen "has still an upload in progress"-Fehler beim
    Löschen zu beheben. Endpoint/Antwortform verifiziert anhand des produktiven
    Upload-Skripts topo-rapidmapping/main_multipart_upload_via_api.py
    (_abort_previous_upload): Response ist {"uploads": [{"upload_id": ..., ...}]}.
    status=None listet alle, sonst serverseitig gefiltert.
    Gibt (Erfolg, HTTP-Code, Liste der Upload-Dicts bzw. Fehlertext) zurück."""
    url = urljoin(
        base_url,
        f"collections/{COLLECTION_ID}/items/{item_id}/assets/{asset_key}/uploads")
    params = {"status": status} if status else None
    r = _session_get(url, auth, params=params)
    if r.status_code == 200:
        try:
            data = r.json()
        except ValueError:
            return True, r.status_code, []
        uploads = data.get("uploads", []) if isinstance(data, dict) else data
        return True, r.status_code, uploads
    return False, r.status_code, _error_reason(r)


def abort_asset_upload(base_url: str, auth: Tuple, item_id: str,
                       asset_key: str, upload_id: str) -> Tuple[bool, int, str]:
    """Bricht einen offenen Multipart-Upload eines Assets ab (STAC Upload-
    Extension), damit das Asset anschliessend gelöscht werden kann.
    Erfolg erfordert HTTP 200 UND status=="aborted" im Body (siehe Referenz-
    skript oben). Gibt (Erfolg, HTTP-Statuscode, Fehlermeldung bei Misserfolg) zurück."""
    url = urljoin(
        _write_base(base_url),
        f"collections/{COLLECTION_ID}/items/{item_id}/assets/{asset_key}"
        f"/uploads/{upload_id}/abort")
    r = _session_post(url, auth)
    ok = False
    if r.status_code == 200:
        try:
            ok = r.json().get("status") == "aborted"
        except ValueError:
            ok = True
    return ok, r.status_code, ("" if ok else _error_reason(r))


# Header-Namen, die auf einen CDN-/Cache-Layer vor dem eigentlichen Storage
# hindeuten (case-insensitive, requests.headers ist ein CaseInsensitiveDict).
# Dient der Diagnose von "Asset ist laut STAC gelöscht, aber via href
# weiterhin herunterladbar" – zeigt ob eine gecachte Kopie ausgeliefert wird
# (Age/X-Cache/CF-Cache-Status > 0 bzw. HIT) oder der Origin selbst antwortet.
_CACHE_DIAG_HEADERS = (
    "Cache-Control", "Age", "ETag", "Via", "Server",
    "X-Cache", "X-Cache-Status", "CF-Cache-Status",
    "X-Amz-Cf-Id", "X-Amz-Cf-Pop", "X-Served-By",
)


def _probe_large_asset(href: str, auth: Tuple) -> Optional[int]:
    """Prüft per GET Range: bytes=0-0, ob ein Asset > 50 GB ist (CloudFront
    blockiert HEAD/GET für solche Objekte mit Status 400, siehe swisstopo-
    Anleitung 'Downloading Large Assets (> 50 GB)'). Der Range-Request geht
    direkt an den S3-Origin und liefert bei Erfolg 206 mit Content-Range.
    Gibt die Gesamtgrösse in Bytes zurück, wenn das Asset tatsächlich > 50 GB
    ist, sonst None (dann war der 400er ein echter Fehler)."""
    headers = {"Range": "bytes=0-0"}
    try:
        r = _request(requests.get, href, headers=headers, verify=STAC_SSL_VERIFY,
                    timeout=(5, 15), allow_redirects=True, stream=True)
        if r.status_code in (401, 403):
            r = _request(requests.get, href, headers=headers, auth=auth,
                        verify=STAC_SSL_VERIFY, timeout=(5, 15),
                        allow_redirects=True, stream=True)
        r.close()
        if r.status_code != 206:
            return None
        m = re.search(r"/(\d+)\s*$", r.headers.get("Content-Range", ""))
        if not m:
            return None
        total_size = int(m.group(1))
        return total_size if total_size > LARGE_ASSET_THRESHOLD_BYTES else None
    except Exception:
        return None


def check_asset_info(href: str, auth: Tuple) -> Dict:
    """HEAD-Request auf Asset-URL.
    Gibt dict mit status, size_bytes, last_modified und cache_headers zurück.
    status: HTTP-Code oder negativ (-1=kein href, -2=timeout, -3=exception,
    -4=Asset > 50 GB, von CloudFront korrekterweise mit 400 auf HEAD
    beantwortet – siehe _probe_large_asset).
    cache_headers: nur die in _CACHE_DIAG_HEADERS tatsächlich vorhandenen
    Response-Header (leer, falls keiner davon gesetzt ist)."""
    result: Dict = {"status": -1, "size_bytes": None, "last_modified": None,
                    "cache_headers": {}}
    if not href:
        return result
    try:
        r = _request(requests.head, href, verify=STAC_SSL_VERIFY,
                    timeout=(5, 15), allow_redirects=True)
        if r.status_code in (401, 403):
            r = _request(requests.head, href, auth=auth, verify=STAC_SSL_VERIFY,
                        timeout=(5, 15), allow_redirects=True)
        result["status"] = r.status_code
        cl = r.headers.get("Content-Length", "")
        if cl.isdigit():
            result["size_bytes"] = int(cl)
        lm = r.headers.get("Last-Modified")
        if lm:
            result["last_modified"] = lm
        result["cache_headers"] = {
            h: r.headers[h] for h in _CACHE_DIAG_HEADERS if h in r.headers
        }

        if r.status_code == 400:
            total_size = _probe_large_asset(href, auth)
            if total_size is not None:
                result["status"]     = -4
                result["size_bytes"] = total_size
    except requests.exceptions.Timeout:
        result["status"] = -2
    except Exception:
        result["status"] = -3
    return result


def stac_item_acq_date(item: Dict) -> str:
    """Gibt das Aufnahmedatum aus der Item-ID zurück (Format: YYYY-MM-DD).
    Priorität: Item-ID (enthält immer das Befliegungsdatum), dann properties.datetime."""
    m = re.search(r"(20\d{2}-\d{2}-\d{2})", item.get("id", ""))
    if m:
        return m.group(1)
    return item.get("properties", {}).get("datetime", "")


def stac_item_year(item: Dict) -> str:
    """Extrahiert das Aufnahmejahr aus der Item-ID (Befliegungsdatum, nicht Importdatum).
    Nutzt (?<!\\d)/(?!\\d) statt \\b: '_' zählt als Wortzeichen, ein \\b-Anker würde
    Jahre nach einem Unterstrich (z.B. '..._2023-08-15') fälschlich NICHT matchen."""
    m = re.search(r"(?<!\d)(20\d{2})(?!\d)", item.get("id", ""))
    if m:
        return m.group(1)
    # Fallback: properties.datetime (kann Importdatum sein – nur wenn ID kein Jahr hat)
    m = re.search(r"(?<!\d)(20\d{2})(?!\d)", item.get("properties", {}).get("datetime", ""))
    return m.group(1) if m else ""


def stac_item_area(item: Dict) -> str:
    """Gibt den AOI-Namen zurück: zuerst aus Item-Properties (falls vorhanden),
    sonst aus der Description des ersten passenden Assets."""
    props = item.get("properties", {})
    for key in ("area", "aoi", "area_name", "region"):
        val = str(props.get(key, "")).strip()
        if val:
            return val.upper()
    for asset in item.get("assets", {}).values():
        area = asset_area(asset)
        if area:
            return area.upper()
    return ""


# Bekannte Schlüssel im "Key: Value, Key: Value, ..."-Format der Asset-Description
# (z.B. "Area: RANDA, TerrainModel: ..., Acquisition time: t1,t2,t3, LineId: ...").
# Einzelne Werte (Acquisition time, LineId) enthalten selbst Kommas – ein Split
# ausschliesslich anhand dieser bekannten Schlüssel verhindert falsches Zerteilen.
_ASSET_DESC_KEYS = [
    "Area", "TerrainModel", "SourceReferenceSystem", "CameraSystem",
    "Acquisition time", "LineId", "Commentary",
]


def parse_asset_description(description: str) -> Dict[str, str]:
    """Zerlegt die Asset-Description in ein Dict der bekannten Schlüssel."""
    if not description:
        return {}
    pattern = r"(" + "|".join(re.escape(k) for k in _ASSET_DESC_KEYS) + r"):\s*"
    matches = list(re.finditer(pattern, description))
    result: Dict[str, str] = {}
    for i, m in enumerate(matches):
        start = m.end()
        end   = matches[i + 1].start() if i + 1 < len(matches) else len(description)
        result[m.group(1)] = description[start:end].rstrip(", ").strip()
    return result


def asset_area(asset: Dict) -> str:
    """Extrahiert den 'Area'-Wert aus der Asset-Description, falls vorhanden."""
    return parse_asset_description(asset.get("description", "")).get("Area", "")


# ─── Asset-HREF-Listen (Löschen per TXT-Liste) ────────────────────────────────

# Asset-HREFs liegen auf dem Host der API-Umgebung, Pfad /{collection}/{item}/{asset},
# der Asset-Key ist der Dateiname (live geprüft 2026-12-21, INT und PROD), z.B.
#   https://data.geo.admin.ch/ch.swisstopo.spezialbefliegungen/
#       kry-2010-10-06t11260000/kry-2010-10-06t11260000-dsm-raster.tif
# Item-ID und Asset-Key müssen mit Buchstabe/Ziffer beginnen und dürfen nur
# [A-Za-z0-9._-] enthalten: so gelangt z.B. ".." oder "%2e" nie in den
# DELETE-Pfad (urljoin würde ".." auflösen).
_HREF_SEGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-]*")

# Eintrag einer HREF-Liste: (href, item_id, asset_key)
HrefEntry = Tuple[str, str, str]


def env_host(env: str) -> str:
    """Host der Umgebung, z.B. 'data.geo.admin.ch' für PROD."""
    return urlsplit(ENVIRONMENTS[env]).netloc.lower()


def parse_asset_href(href: str, env: str) -> Tuple[str, str]:
    """Zerlegt eine Asset-HREF in (item_id, asset_key).

    Wirft ValueError mit verständlichem Grund, wenn die HREF nicht zur
    gewählten Umgebung, zur Collection oder zum Pfadschema passt. Die Prüfung
    gegen den Host verhindert, dass eine PROD-Liste auf INT (oder umgekehrt)
    gleichnamige Assets löscht."""
    parts = urlsplit(href)
    if parts.scheme.lower() != "https" or not parts.netloc:
        raise ValueError("keine https-URL")
    host = parts.netloc.lower()
    if host != env_host(env):
        other = next((e for e in ENVIRONMENTS if env_host(e) == host), None)
        if other:
            raise ValueError(f"HREF gehört zu {other}, gewählte Umgebung ist {env}")
        raise ValueError(f"fremder Host {parts.netloc} (erwartet {env_host(env)})")
    if parts.query or parts.fragment:
        raise ValueError("HREF mit ?… oder #… – nur die reine Asset-URL angeben")
    segments = parts.path[1:].split("/")
    if len(segments) != 3:
        raise ValueError(f"kein Asset-Pfad /{COLLECTION_ID}/<item>/<asset>")
    collection, item_id, asset_key = segments
    if collection != COLLECTION_ID:
        raise ValueError(f"andere Collection: {collection}")
    for name, value in (("Item-ID", item_id), ("Asset-Key", asset_key)):
        if not _HREF_SEGMENT_RE.fullmatch(value):
            raise ValueError(f"unzulässige Zeichen in {name}: {value}")
    return item_id, asset_key


def parse_asset_hrefs(text: str, env: str
                      ) -> Tuple[List[HrefEntry], List[str], List[Tuple[int, str, str]]]:
    """Liest Asset-HREFs aus Text, eine HREF pro Zeile.

    Leerzeilen werden übersprungen, Ränder wie bei den DatapackageIDs bereinigt
    (listfile.clean_list_line). Doppelte (gleiches Item + Asset) nur einmal.
    Rückgabe: (einträge [(href, item_id, asset_key)], doppelte HREFs,
    ungültige als (Zeilennummer, Inhalt, Grund))."""
    entries: List[HrefEntry] = []
    duplicates: List[str] = []
    invalid: List[Tuple[int, str, str]] = []
    seen = set()
    for line_no, line in enumerate(text.splitlines(), start=1):
        href = clean_list_line(line)
        if not href:
            continue
        try:
            item_id, asset_key = parse_asset_href(href, env)
        except ValueError as exc:
            invalid.append((line_no, href, str(exc)))
            continue
        if (item_id, asset_key) in seen:
            duplicates.append(href)
            continue
        seen.add((item_id, asset_key))
        entries.append((href, item_id, asset_key))
    return entries, duplicates, invalid


def asset_href_problem(item: Optional[Dict], href: str, asset_key: str) -> str:
    """Prüft eine HREF gegen das aktuelle STAC-Item (get_item_direct).
    Gibt '' zurück, wenn das Asset mit genau dieser HREF existiert, sonst den
    Grund, weshalb es nicht gelöscht werden soll."""
    if item is None:
        return "Item nicht gefunden (404) – evtl. bereits gelöscht"
    asset = item.get("assets", {}).get(asset_key)
    if asset is None:
        return "Asset nicht im Item – evtl. bereits gelöscht"
    stac_href = asset.get("href", "")
    if stac_href != href:
        return f"HREF weicht von STAC ab: {stac_href or '(leer)'}"
    return ""


if __name__ == "__main__":
    print("stac_api.py – STAC API Modul")
    print(f"  Collection:  {COLLECTION_ID}")
    print(f"  Umgebungen:  {list(ENVIRONMENTS.keys())}")
    print("  Endpunkte:   DELETE asset, DELETE item, GET items")

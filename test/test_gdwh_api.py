"""
test_gdwh_api.py  –  pytest Tests für api/gdwh_api.py

Ausführen (im Projektordner):
    python -m pytest test/test_gdwh_api.py -v

Keine echten HTTP-Requests – die GDWH-Session wird gemockt.
"""

import threading
from unittest.mock import MagicMock, patch

import pytest
import requests

from api import gdwh_api
from api.gdwh_api import (
    GDWH_ENVIRONMENTS, GDWH_DELETE_GDS_KEYS,
    is_datapackage_id, is_plausible_email,
    parse_datapackage_ids, read_datapackage_id_file,
    gdwh_delete_url, gdwh_delete_import,
    gdwh_job_id, gdwh_job_url, gdwh_get_job, gdwh_job_state, gdwh_wait_for_job,
    format_response_body, format_job, describe_request_error,
)

ID_A = "3f2a6c1e-8b4d-4e2a-9c1f-0a1b2c3d4e5f"
ID_B = "9B1C2D3E-4F5A-4B6C-8D7E-1F2A3B4C5D6E"

# Echte Antwort auf DELETE …/imports/{id} (PROD-Log 2026-12-22)
DELETE_JOB = {
    "id": "3470", "user": None, "status": "Enqueued", "type": "ImportJob.DeleteImport",
    "date": "2026-12-22T09:37:09.706184Z",
    "url": "https://ltgdwh.adr.admin.ch/gdwh-api/v2/api/jobs/3470",
    "result": None, "parameters": None, "log": None, "progress": 0, "duration": None,
}


def _response(status=200, text="", json_data=None):
    r = MagicMock()
    r.status_code = status
    r.text = text
    if json_data is None:
        r.json.side_effect = ValueError("kein JSON")
    else:
        r.json.return_value = json_data
    return r


@pytest.fixture
def session():
    """Ersetzt _gdwh_session() durch eine Mock-Session (Kontextmanager)."""
    s = MagicMock()
    s.__enter__.return_value = s
    s.delete.return_value = _response(200, json_data={"jobId": 1})
    with patch.object(gdwh_api, "_gdwh_session", return_value=s) as factory:
        yield s, factory


class TestKonstanten:

    def test_punktwolke_nicht_loeschbar(self):
        # Fachliche Regel: SB_DSM_PUNKTWOLKE löscht nur das Team GDWH (ReleaseKey)
        assert "SB_DSM_PUNKTWOLKE" not in GDWH_DELETE_GDS_KEYS

    def test_gds_auswahl(self):
        assert set(GDWH_DELETE_GDS_KEYS) == {"SB_DOP_DMC", "SB_DOP", "SB_DOP_16", "SB_DSM"}

    def test_umgebungen(self):
        assert GDWH_ENVIRONMENTS["INT"].startswith("https://ltgdwhi.adr.admin.ch/")
        assert GDWH_ENVIRONMENTS["PROD"].startswith("https://ltgdwh.adr.admin.ch/")
        assert all(u.endswith("/gdwh-api/v2/") for u in GDWH_ENVIRONMENTS.values())

    def test_delete_url(self):
        assert gdwh_delete_url("PROD", "SB_DOP", ID_A) == (
            f"https://ltgdwh.adr.admin.ch/gdwh-api/v2/api/geodatasets/SB_DOP/data/imports/{ID_A}")


class TestValidierung:

    @pytest.mark.parametrize("value", [ID_A, ID_B])
    def test_uuid_gueltig(self, value):
        assert is_datapackage_id(value)

    @pytest.mark.parametrize("value", [
        "", "abc", ID_A[:-1], ID_A + "0", ID_A + "\n", f"../{ID_A}", ID_A.replace("-", ""),
    ])
    def test_uuid_ungueltig(self, value):
        assert not is_datapackage_id(value)

    @pytest.mark.parametrize("value,ok", [
        ("vorname.name@swisstopo.ch", True), ("a@b", False), ("a b@c.ch", False), ("", False),
    ])
    def test_email(self, value, ok):
        assert is_plausible_email(value) is ok


class TestParseIds:

    def test_eine_id_pro_zeile_mit_leerzeilen_und_leerzeichen(self):
        ids, dups, invalid = parse_datapackage_ids(f"  {ID_A}  \r\n\r\n\t{ID_B}\n\n")
        assert ids == [ID_A, ID_B]
        assert dups == [] and invalid == []

    def test_anfuehrungszeichen_und_trennzeichen(self):
        ids, _, invalid = parse_datapackage_ids(f'"{ID_A}",\n\'{ID_B}\';')
        assert ids == [ID_A, ID_B] and invalid == []

    def test_duplikate_gross_klein_egal(self):
        ids, dups, _ = parse_datapackage_ids(f"{ID_A}\n{ID_A.upper()}\n{ID_B}")
        assert ids == [ID_A, ID_B]
        assert dups == [ID_A.upper()]

    def test_ungueltige_zeilen_mit_zeilennummer(self):
        ids, _, invalid = parse_datapackage_ids(f"{ID_A}\nKommentar\n\n{ID_A}x")
        assert ids == [ID_A]
        assert invalid == [(2, "Kommentar"), (4, ID_A + "x")]


class TestReadIdFile:

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
    def test_kodierungen(self, tmp_path, encoding):
        # utf-16 mit BOM = Standard von Windows PowerShell 5.1 bei "> datei.txt"
        f = tmp_path / "ids.txt"
        f.write_bytes(f"{ID_A}\r\n{ID_B}\r\n".encode(encoding))
        ids, dups, invalid = read_datapackage_id_file(f)
        assert ids == [ID_A, ID_B] and dups == [] and invalid == []


class TestDeleteImport:

    def test_request_wie_swagger_mit_email(self, session):
        s, _ = session
        r = gdwh_delete_import("INT", "SB_DOP", ID_A, " a.b@swisstopo.ch ")
        s.delete.assert_called_once_with(
            gdwh_delete_url("INT", "SB_DOP", ID_A),
            params={"email": "a.b@swisstopo.ch"}, timeout=(30, 120))
        assert r.status_code == 200

    def test_ohne_email_kein_parameter(self, session):
        s, _ = session
        gdwh_delete_import("PROD", "SB_DSM", ID_A)
        assert s.delete.call_args[1]["params"] is None

    def test_fehlercode_wird_zurueckgegeben_nicht_geworfen(self, session):
        s, _ = session
        s.delete.return_value = _response(400, text="must have the status 'Imported'")
        assert gdwh_delete_import("INT", "SB_DOP", ID_A).status_code == 400

    @pytest.mark.parametrize("env,gds,pid", [
        ("INT", "SB_DSM_PUNKTWOLKE", ID_A),   # nur Team GDWH
        ("INT", "SB_XYZ", ID_A),
        ("TEST", "SB_DOP", ID_A),
        ("INT", "SB_DOP", "../../geodatasets"),
        ("INT", "SB_DOP", ""),
    ])
    def test_unzulaessig_wird_nie_gesendet(self, session, env, gds, pid):
        _, factory = session
        with pytest.raises(ValueError):
            gdwh_delete_import(env, gds, pid)
        factory.assert_not_called()


class TestJobId:

    def test_echte_delete_antwort(self):
        assert gdwh_job_id(_response(json_data=DELETE_JOB)) == "3470"

    @pytest.mark.parametrize("body,expected", [
        ({"id": 3471}, "3471"),            # Zahl statt String
        ({"jobId": "77"}, "77"),
        ({"id": "../geodatasets"}, None),  # nie in den Pfad übernehmen
        ({"id": ""}, None),
        ({"status": "Enqueued"}, None),
        (["3470"], None),
    ])
    def test_varianten(self, body, expected):
        assert gdwh_job_id(_response(json_data=body)) == expected

    def test_kein_json(self):
        assert gdwh_job_id(_response(text="OK")) is None

    def test_url_wie_in_der_antwort(self):
        assert gdwh_job_url("PROD", "3470") == DELETE_JOB["url"]


class TestJobState:

    @pytest.mark.parametrize("status,state", [
        ("Enqueued", "running"), ("Processing", "running"), ("In Progress", "running"),
        ("Succeeded", "success"), ("COMPLETED", "success"),
        ("Failed", "failed"), ("Cancelled", "failed"), ("Deleted", "failed"),
        ("Irgendwas", "unknown"), (None, "unknown"),
    ])
    def test_status(self, status, state):
        assert gdwh_job_state({"status": status}) == state


class TestGetJob:

    def test_request_und_antwort(self, session):
        s, _ = session
        s.get.return_value = _response(json_data={**DELETE_JOB, "status": "Processing"})
        job = gdwh_get_job("PROD", "3470")
        s.get.assert_called_once_with(DELETE_JOB["url"], timeout=(30, 60))
        assert job["status"] == "Processing"

    def test_http_fehler_wird_geworfen(self, session):
        s, _ = session
        r = _response(404, json_data={})
        r.raise_for_status.side_effect = requests.HTTPError("404")
        s.get.return_value = r
        with pytest.raises(requests.HTTPError):
            gdwh_get_job("INT", "1")

    @pytest.mark.parametrize("env,job_id", [("TEST", "1"), ("INT", "../x"), ("INT", "")])
    def test_unzulaessig_wird_nie_gesendet(self, session, env, job_id):
        _, factory = session
        with pytest.raises(ValueError):
            gdwh_get_job(env, job_id)
        factory.assert_not_called()


class TestWaitForJob:

    @staticmethod
    def _wait(side_effect, stop=None, **kw):
        polls = []
        with patch.object(gdwh_api, "gdwh_get_job", side_effect=side_effect) as get:
            result = gdwh_wait_for_job(
                "PROD", "3470", stop or threading.Event(),
                on_poll=lambda job, err, sec: polls.append((job, err)),
                interval=0, **kw)
        return result, polls, get

    def test_bis_fertig(self):
        jobs = [{"status": s} for s in ("Enqueued", "Processing", "Succeeded")]
        (outcome, job, err), polls, get = self._wait(jobs)
        assert outcome == "success" and job["status"] == "Succeeded" and err == ""
        assert get.call_count == 3 and len(polls) == 3

    def test_fehlgeschlagen(self):
        (outcome, job, _), _, _ = self._wait([{"status": "Failed", "log": "x"}])
        assert outcome == "failed" and job["log"] == "x"

    def test_unbekannter_status_wartet_weiter(self):
        (outcome, _, _), _, get = self._wait([{"status": "Syncing"}, {"status": "Completed"}])
        assert outcome == "success" and get.call_count == 2

    def test_stopp_ohne_abfrage(self):
        stop = threading.Event()
        stop.set()
        (outcome, _, _), _, get = self._wait([], stop=stop)
        assert outcome == "stopped"
        get.assert_not_called()

    def test_timeout(self):
        (outcome, job, _), _, _ = self._wait([{"status": "Processing"}], timeout=0)
        assert outcome == "timeout" and job["status"] == "Processing"

    def test_fehler_in_folge(self):
        errs = [requests.ConnectionError("weg")] * 3
        (outcome, _, err), polls, _ = self._wait(errs, max_errors=3)
        assert outcome == "error" and "Keine Verbindung" in err
        assert all(job is None and e for job, e in polls)

    def test_erfolgreiche_abfrage_setzt_fehlerzaehler_zurueck(self):
        seq = [requests.ConnectionError("x"), {"status": "Processing"},
               requests.ConnectionError("x"), {"status": "Succeeded"}]
        (outcome, _, _), _, _ = self._wait(seq, max_errors=2)
        assert outcome == "success"


class TestSession:

    def test_direkt_ohne_proxy_mit_sspi_und_tls_pruefung(self):
        pytest.importorskip("requests_negotiate_sspi")
        with gdwh_api._gdwh_session() as s:
            assert s.trust_env is False          # keine Proxy-Umgebungsvariablen/System-Proxy
            assert s.proxies == {"http": "", "https": ""}
            assert type(s.auth).__name__ == "HttpNegotiateAuth"
            assert s.verify is not False          # TLS-Prüfung bleibt aktiv

    def test_fehlendes_sspi_paket_klare_meldung(self):
        with patch.dict("sys.modules", {"requests_negotiate_sspi": None}):
            with pytest.raises(RuntimeError, match="requests-negotiate-sspi"):
                gdwh_api._gdwh_session()


class TestFormatierung:

    def test_json_eingerueckt(self):
        body = format_response_body(_response(json_data={"jobId": 7, "status": "Pending"}))
        assert '"jobId": 7' in body and "\n" in body

    def test_text_und_leer(self):
        assert format_response_body(_response(text=" Fehlertext ")) == "Fehlertext"
        assert format_response_body(_response(text="")) == "(leer)"

    def test_kuerzung(self):
        body = format_response_body(_response(text="x" * 50), limit=10)
        assert body.startswith("x" * 10) and "40 Zeichen gekürzt" in body

    def test_job(self):
        assert '"status": "Enqueued"' in format_job(DELETE_JOB)
        assert format_job(None) == "(leer)"

    @pytest.mark.parametrize("exc,text", [
        (requests.exceptions.SSLError("x"), "TLS-Zertifikat"),
        (requests.exceptions.ConnectTimeout("x"), "Keine Verbindung"),
        (requests.exceptions.ConnectionError("x"), "VPN"),
        (requests.exceptions.ReadTimeout("x"), "Status unbekannt"),
    ])
    def test_netzwerkfehler(self, exc, text):
        assert text in describe_request_error(exc)

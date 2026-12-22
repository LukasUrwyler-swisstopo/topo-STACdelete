# STAC / GDWH Deleting-Tool

Löscht Daten gezielt aus **STAC** (Collection `ch.swisstopo.spezialbefliegungen`) und aus dem **Geodata-Warehouse (GDWH)** – typischerweise, um einen fehlerhaften Import vor einem Re-Import sauber zu entfernen.

> ⚠️ **Löschungen sind endgültig.** Es gibt keinen Papierkorb und keine Wiederherstellung. Neue Abläufe immer zuerst auf **INT** ausprobieren, erst dann auf **PROD**.

## Auf einen Blick

| Tab | Was wird gelöscht? | Wie? | Anmeldung |
|---|---|---|---|
| **STAC Items & Assets** | Assets – und Items, die dadurch leer werden | Auswahl im Monitor-Fenster oder TXT-Liste mit Asset-HREFs | STAC-Zugangsdaten (`secrets/stac_credentials.json`) |
| **GDWH Imports** | Imports (DataPackages) | TXT-Liste mit DatapackageIDs im Tool oder manuell in der GDWH-API (Swagger) | Windows-Anmeldung (automatisch) |

Die Daten fliessen GDWH → automatischer STAC-Upload. Bei einem Re-Import müssen deshalb meist **beide** Systeme bereinigt werden.

## Starten

Im cmd-Terminal:
```bash
python pfad/GUI_STAC_GDWH_delete.py
```

Das Hauptfenster ist eine Startseite mit zwei Tabs; jeder Tab hat oben einen Hinweis und zwei Buttons, die den eigentlichen Ablauf in einem eigenen Fenster öffnen. Das Tool startet im Dark-Modus, der Button oben rechts schaltet auf „Hell“ bzw. „Dark“ um.

<img src="docs/img/startseite_stac.png" width="49%" alt="Startseite, Tab STAC Items & Assets"> <img src="docs/img/startseite_gdwh.png" width="49%" alt="Startseite, Tab GDWH Imports">

## Voraussetzungen

- **Netzwerk:** Bundesnetz oder VPN – GDWH ist nur intern erreichbar.
- **Windows** mit **Python 3.8+** (inkl. tkinter) und dem Paket `requests`. Für die GDWH-Löschung per ID-Liste zusätzlich `requests-negotiate-sspi` (Windows-Anmeldung):
  ```bash
  python -m pip install --user requests requests-negotiate-sspi
  ```
- **Nur für STAC:** Datei `secrets/stac_credentials.json` mit den Zugangsdaten. Diese bei TBKN/swisstopo anfragen. Aufbau:

```json
{
    "INT":  { "username": "...", "password": "..." },
    "PROD": { "username": "...", "password": "..." }
}
```

> Der Ordner `secrets/` ist per `.gitignore` von Git ausgeschlossen – Zugangsdaten nie committen.

---

## Tab „STAC Items & Assets“ – Assets löschen

Der Tab hat zwei Buttons:

- **STAC Assets via Monitor wählen und löschen …** – öffnet ein eigenes Fenster: ITEM-Liste laden, filtern, prüfen und die Assets im Baum ankreuzen (siehe unten).
- **STAC Assets per TXT-Liste löschen …** – löscht die Assets einer Liste von Asset-HREFs, ohne die ganze ITEM-Liste zu laden (siehe [unten](#stac-assets-per-txt-liste-löschen-)). Während im Monitor-Fenster eine Löschung läuft, ist dieser Button gesperrt.

In beiden Fällen gilt: Wird ein Item durch die Löschung ganz leer, löscht das Tool es automatisch mit – die [Sicherheitsabfrage](#sicherheitsabfrage) zeigt das vorher an. Scheitert eine Asset-Löschung an einem offenen Upload („upload in progress“), bricht das Tool diesen Upload ab und löscht das Asset ein zweites Mal.

> Wird ein Asset aus STAC gelöscht, muss auch das Datenpaket im GDWH gelöscht werden: zugehörige DatapackageID prüfen und den Import im Tab „GDWH Imports“ löschen. Darauf weist auch der Hinweis oben im Tab hin.

### Monitor-Fenster – Schritt für Schritt

<img src="docs/img/monitor_fenster.png" width="720" alt="Monitor-Fenster vor dem Laden der ITEM-Liste">

1. **Umgebung wählen** (INT/PROD) → **Credentials laden**. Der Button wird grün („Credentials geladen“), sobald die Zugangsdaten gelesen sind. Die URL der gewählten Umgebung steht daneben.
2. **ITEM-Liste laden** – holt die ganze Collection, das kann etwas dauern. Danach heisst der Button „ITEM-Liste aktualisieren“. Die Items stehen nach Aufnahmedatum sortiert im Baum, die neuesten zuerst.
3. **Liste eingrenzen** (Abschnitt 2). Die Filter wirken sofort auf die geladene Liste und gelten gleichzeitig:
   - **Auftragstyp:** KRY (Vorgabe), RAM oder Alle
   - **Jahr** (Aufnahmejahr aus der Item-ID), **Area**, **Item-ID** (Teilstring genügt)
   - **Asset-Key:** Teil des Keys oder Dateinamens, z.B. `nrgb`, `16bit`, `thumbnail`
   - **Dateiendung:** `tif/tiff`, `copc.laz/laz`, `jpg/jpeg`, `kml`, `txt` – mehrere Häkchen gelten als „oder“
4. Optional **Assets prüfen (HEAD)** – prüft, ob jede angezeigte Datei erreichbar ist, und füllt die Spalten *Status*, *Grösse* und *Geändert*:
   - ✓ `200` – in Ordnung
   - ✓ `>50GB` – in Ordnung; CloudFront beantwortet HEAD bei Dateien über 50 GB mit 400, das Tool bestätigt die Grösse dann mit einem Range-Request
   - ✗ `<Code>` rot, ✗ `timeout` / ✗ `err` orange – fehlerhaft oder nicht erreichbar
5. **Auswählen** – Klick in die Spalte *Auswahl*: auf ein Asset (⬤/◯) oder auf das Item (alle seine Assets, ◐ = teilweise). Dazu **Alle auswählen** / **Alle abwählen** und **Fehlerhafte auswählen** (siehe unten).
6. **Auswahl löschen** – der Button zeigt die Anzahl, z.B. „Asset Auswahl (3) löschen“ → [Sicherheitsabfrage](#sicherheitsabfrage) bestätigen.

Am Ende fasst ein Fenster das Ergebnis zusammen. Erfolgreich gelöschte Einträge verschwinden aus der Liste, fehlgeschlagene bleiben für einen neuen Versuch stehen. Schliessen blendet das Fenster nur aus – geladene Liste, Auswahl und Log bleiben beim erneuten Öffnen erhalten. Während einer Löschung lässt es sich nicht schliessen.

> Ein **Wechsel der Umgebung** verwirft die geladene Liste und die Auswahl, damit keine INT-Auswahl auf PROD gelöscht wird (oder umgekehrt). Danach Credentials und ITEM-Liste neu laden.

### Leere Items, Ansichten und Abkürzungen

- **Leere Items** (ganz ohne Assets) erscheinen mit „0 Assets (leer)“ und einer eigenen Auswahl; sie werden direkt gelöscht.
- **Fehlerhafte anzeigen** – nur fehlerhafte Assets (aus „Assets prüfen“) und leere Items. **Fehlerhafte auswählen** kreuzt genau diese an und ersetzt dabei die bisherige Auswahl.
- **ITEMs only with Thumbnail** – Items, die nur noch aus dem Thumbnail bestehen (keine Nutzdaten).
- **ITEMs ohne Thumbnail** – nur bei Auftragstyp RAM sichtbar, weil dort ein Thumbnail Pflicht ist. Items mit `t23595900` in der ID oder im Asset-Key fehlen hier, weil sie planmässig kein Thumbnail haben.
- Die drei Ansichts-Buttons lassen sich kombinieren; aktiv heissen sie „Alle Assets wieder anzeigen“.
- **Alle aufklappen** / **Alle einklappen** – Baum auf- bzw. zuklappen.
- **Doppelklick** auf ein Asset öffnet es im Browser.
- **Rechtsklick:** URL kopieren, im Browser öffnen, Item-ID kopieren, im STAC Browser öffnen.
- **STAC Browser öffnen** (Abschnitt 1) öffnet die Collection im STAC Browser und kopiert den Link.

> **Gelöscht, aber noch sichtbar?** Ein gelöschtes Asset bleibt bis ca. **15 Minuten** in der ITEM-Liste und über seinen Download-Link erreichbar. Das ist eine Verzögerung auf Seite STAC (Katalog und Speicher), kein Fehler – nach 15 Minuten neu laden.

### STAC Assets per TXT-Liste löschen …

Löscht Assets anhand ihrer HREF (Download-URL) – praktisch, wenn die betroffenen Dateien schon bekannt sind.

1. **Umgebung** wählen: INT (Vorgabe) oder PROD. Die Credentials werden automatisch aus `secrets/stac_credentials.json` geladen, der Benutzer steht im Fenster.
2. **TXT-Datei wählen …** – eine Asset-HREF pro Zeile, wie sie im STAC steht (Rechtsklick → „URL kopieren“ im Monitor-Fenster):
   ```text
   https://data.geo.admin.ch/ch.swisstopo.spezialbefliegungen/kry-2010-10-06t11260000/kry-2010-10-06t11260000-dsm-raster.tif
   https://data.geo.admin.ch/ch.swisstopo.spezialbefliegungen/kry-2010-10-06t11260000/kry-2010-10-06t11260000-dsm-hillshade.tif
   ```
   Siehe [TXT-Listen](#txt-listen). Rot angezeigt und ignoriert werden Zeilen, die keine reine Asset-HREF der gewählten Umgebung sind – z.B. eine PROD-HREF (`data.geo.admin.ch`), während INT (`sys-data.int.bgdi.ch`) gewählt ist, oder eine URL mit `?…`/`#…`.
3. Das Tool **prüft jede HREF automatisch gegen STAC**: Item vorhanden, Asset vorhanden, HREF identisch. Nicht passende HREFs (z.B. bereits gelöscht) werden rot angezeigt und nicht gesendet. Enthält die Liste alle Assets eines Items, steht im Terminal, dass das Item mitgelöscht wird. Ein Wechsel der Umgebung prüft die Liste neu.
4. **Assets löschen …** → [Sicherheitsabfrage](#sicherheitsabfrage) bestätigen.

Das Terminal zeigt pro Asset den HTTP-Code bzw. den Fehlergrund. Ein Fehler stoppt die übrigen Assets nicht, **Stopp** bricht nach dem laufenden Request ab. Danach bleiben nur die nicht gelöschten HREFs geladen – ein neuer Versuch sendet nichts doppelt. Ist im Monitor-Fenster eine ITEM-Liste derselben Umgebung geladen, verschwinden die gelöschten Assets auch dort.

---

## Tab „GDWH Imports“ – Imports löschen

| GDS | Selbst löschen? |
|---|---|
| `SB_DOP_DMC`, `SB_DOP`, `SB_DOP_16`, `SB_DSM` | ✅ ja, problemlos |
| `SB_DSM_PUNKTWOLKE` | ❌ **nein** – nur durch das Team GDWH, sonst Konflikt mit dem ReleaseKey |

Zu löschende Datenpakete von `SB_DSM_PUNKTWOLKE` deshalb mit ihren DatapackageIDs per E-Mail an den GDWH-Support senden – darauf weist auch der Hinweis oben im Tab hin.

Der Tab hat zwei Buttons:

### GDWH-API (Swagger) im Browser öffnen …

Öffnet die offizielle Swagger-Oberfläche der GDWH-API (PROD) zum manuellen Löschen:
<https://ltgdwh.adr.admin.ch/gdwh-api/v2/swagger/index.html>
Vorher erscheint der Hinweis zu den GDS oben, der mit **OK** bestätigt werden muss. Lässt sich kein Browser starten, kopiert das Tool den Link in die Zwischenablage.

### delete via DatapackageID-List …

Löscht mehrere Imports eines GDS – genau wie **DELETE imports** in Swagger, nur für eine ganze Liste, eine ID nach der anderen (siehe [Ablauf](#ablauf-immer-nur-ein-lösch-job-zur-zeit)).

<img src="docs/img/gdwh_id_liste.png" width="650" alt="Fenster delete via DatapackageID-List mit geladener Beispiel-Liste">

1. **Umgebung** wählen: INT (Vorgabe) oder PROD.
2. **GDS** wählen: `SB_DOP_DMC`, `SB_DOP`, `SB_DOP_16` oder `SB_DSM`. `SB_DSM_PUNKTWOLKE` steht bewusst nicht zur Auswahl.
3. **TXT-Datei wählen …** – eine DatapackageID pro Zeile, alle aus demselben GDS:
   ```text
   3f2a6c1e-8b4d-4e2a-9c1f-0a1b2c3d4e5f
   9b1c2d3e-4f5a-4b6c-8d7e-1f2a3b4c5d6e
   ```
   Siehe [TXT-Listen](#txt-listen). Zeilen ohne gültige ID (UUID) werden rot angezeigt und ignoriert.
4. Optional **E-Mail** – das GDWH schickt dorthin pro DataPackage die Abschluss-Mail, wie in Swagger. Eine nicht plausible Adresse sperrt den Lösch-Button.
5. **IDs löschen …** → [Sicherheitsabfrage](#sicherheitsabfrage) bestätigen.

#### Ablauf: immer nur ein Lösch-Job zur Zeit

Das GDWH synchronisiert am Ende jedes Lösch-Jobs. Läuft dann schon der nächste DELETE, bricht diese Synchronisation ab (Auskunft Team GDWH, Dezember 2026). Das Tool löscht deshalb eine ID nach der anderen:

1. `DELETE …/imports/{id}` senden – das Terminal zeigt **Code** (200, 400, 401, 404 …) und **Response body** wie Swagger. Ein **2xx-Code** heisst: Löschauftrag angenommen; die Antwort enthält den Lösch-Job, z.B. `"id": "3470", "status": "Enqueued"`.
2. Alle 10 s `GET /api/jobs/{id}` abfragen, bis der Job fertig ist. Das Terminal zeigt jeden Statuswechsel, die Statuszeile Status, Fortschritt und Laufzeit.
3. 25 s Pause, dann die nächste ID.

| Fall | Verhalten |
|---|---|
| DELETE abgelehnt (z.B. 400) | kein Job angelegt → weiter mit der nächsten ID |
| keine Antwort oder Antwort ohne Job-ID | Liste hält an – unklar, ob ein Job läuft |
| Job fehlgeschlagen | Liste hält an, Job-Inhalt im Terminal – vor einem neuen Versuch mit dem Team GDWH klären |
| Job nach 30 Min. nicht fertig oder 6 Abfragen in Folge fehlgeschlagen | Rückfrage: **Weiter warten**, **Job ist fertig – nächste ID** (nur wenn in Swagger oder per Abschluss-Mail geprüft) oder **Liste anhalten** |
| **Stopp** während ein Job läuft | Der Job läuft im GDWH weiter; ein neuer Start wartet zuerst auf ihn (solange das Tool offen ist) |

Danach bleiben nur die IDs geladen, deren DELETE nicht angenommen wurde – ein neuer Versuch sendet nichts doppelt. Die Wartezeiten stehen in `api/gdwh_api.py`: `GDWH_JOB_POLL_S` (10 s), `GDWH_JOB_SETTLE_S` (25 s), `GDWH_JOB_TIMEOUT_S` (30 Min.).

---

## TXT-Listen

Für beide Listen (Asset-HREFs, DatapackageIDs) gilt:

- ein Eintrag pro Zeile; Leerzeilen und Leerzeichen stören nicht
- Anführungszeichen, Kommas und Semikolons am Zeilenrand werden entfernt (Kopien aus CSV/JSON)
- doppelte Einträge werden nur einmal gesendet
- Kodierung UTF-8 (mit oder ohne BOM) oder UTF-16 – z.B. aus Windows PowerShell mit `> liste.txt` oder `Out-File`

## Sicherheitsabfrage

Vor jeder Löschung erscheint ein roter Dialog mit der Umgebung und dem Umfang – bei STAC Collection, Anzahl Items und Assets sowie die Items, die danach leer sind und mitgelöscht werden; bei GDWH GDS, Anzahl DataPackages und E-Mail.

1. Häkchen setzen: „Ich verstehe, dass die Daten permanent und unwiderruflich gelöscht werden.“
2. Den Namen der Umgebung eintippen (`INT` oder `PROD`).
3. Erst dann wird **JETZT LÖSCHEN** aktiv.

Während eine Löschung läuft, lässt sich die Umgebung nicht wechseln.

<img src="docs/img/sicherheitsabfrage.png" width="360" alt="Sicherheitsabfrage vor einer STAC-Löschung">


## Protokolle

Im Ordner `logs/` neben dem Skript (wird automatisch angelegt, nicht in Git):

- `stac_gdwh_delete_JJJJ-MM-TT.log` – Tagesprotokoll der beiden Listen-Fenster (GDWH-IDs, STAC-HREFs) und der Swagger-Aufrufe. Löschungen im Monitor-Fenster stehen nur in ihrem eigenen Protokoll (nächste Zeile).
- `LOG_STAC_<INT|PROD>_<Jahr>_<Area>_<Aufnahmedatum>.log` – Löschungen im Monitor-Fenster. Jahr, Area und Aufnahmedatum stammen von den gelöschten Items; bei mehreren Werten steht `multi` (beim Datum `multi_<Anzahl Items>`), ohne Wert `unbekannt`.
- `LOG_STAC_<INT|PROD>_HREF_<Listenname>_<JJJJ-MM-TT>.log` – STAC-Löschungen per HREF-Liste
- `LOG_GDWH_<INT|PROD>_<GDS>_<JJJJ-MM-TT>.log` – GDWH-Löschungen per ID-Liste (ID, Code, Response body, Statuswechsel und Ergebnis jedes Lösch-Jobs)

Ergibt sich derselbe Dateiname noch einmal, wird an die bestehende Datei angehängt.

## Probleme und Lösungen

| Problem | Lösung |
|---|---|
| GDWH: Swagger-Seite lädt nicht | Bundesnetz/VPN prüfen. GDWH nutzt die Windows-Anmeldung des Browsers. |
| GDWH-ID-Liste: „Python-Paket 'requests-negotiate-sspi' fehlt“ | `python -m pip install --user requests-negotiate-sspi` |
| GDWH-ID-Liste: „Keine Verbindung zum GDWH“ | Bundesnetz/VPN prüfen. Das Tool verbindet direkt, ohne Proxy. |
| GDWH-ID-Liste: „Keine Antwort innerhalb der Wartezeit“ | Status unbekannt – der Auftrag kann trotzdem angekommen sein, die Liste hält deshalb an. In Swagger prüfen, bevor die ID erneut gesendet wird. |
| GDWH-ID-Liste: Rückfrage „GDWH-Job – wie weiter?“ | Der Job dauert länger als 30 Min. oder lässt sich nicht abfragen. Im Zweifel **Weiter warten**; **Job ist fertig** nur, wenn Swagger (`GET /api/jobs/{id}`) oder die Abschluss-Mail das bestätigt. |
| GDWH-ID-Liste: „unbekannter Status – es wird weiter gewartet“ | Das GDWH meldet einen Job-Status, den das Tool nicht kennt. Es wartet sicherheitshalber weiter (nach 30 Min. Rückfrage). Den Status-Wert in `api/gdwh_api.py` ergänzen. |
| GDWH-ID-Liste: Code 401 | Windows-Anmeldung wird nicht akzeptiert – in Swagger mit demselben Konto testen. |
| GDWH-ID-Liste: „TLS-Zertifikat nicht prüfbar“ | Bundes-CA fehlt im Windows-Zertifikatsspeicher – `GDWH_SSL_VERIFY` in `api/gdwh_api.py` auf eine PEM-Datei der CA setzen. |
| GDWH-ID-Liste: Code 400 „must have the status 'Imported'“ | DataPackage ist nicht (mehr) im Status *Imported*, z.B. bereits gelöscht. |
| STAC: „Credentials laden“ meldet einen Fehler | Gibt es `secrets/stac_credentials.json`, und ist sie wie oben aufgebaut? |
| STAC: gelöschtes Asset noch sichtbar | ca. 15 Minuten warten, dann neu laden. |
| STAC: Löschung scheitert trotz Upload-Abbruch („upload in progress“) | Die Gründe (Upload-Liste, Abbruch) stehen im Log des Löschvorgangs. |
| STAC: Item ist leer, wurde aber nicht gelöscht | Im Monitor-Fenster ITEM-Liste neu laden, das leere Item ankreuzen und löschen. |
| STAC-HREF-Liste: „HREF gehört zu PROD, gewählte Umgebung ist INT“ | Oben die passende Umgebung wählen – die Liste wird dann neu geprüft. |
| STAC-HREF-Liste: „HREF weicht von STAC ab“ | Item und Asset-Key stimmen, die URL aber nicht – HREF im Monitor-Fenster kopieren (Rechtsklick → URL kopieren). |
| STAC-HREF-Liste: „Prüfung nicht vollständig – nichts zum Löschen freigegeben“ | Prüfung wurde gestoppt oder brach ab – TXT-Datei erneut wählen. |

---

## Technische Details

- **GDWH API v2** – [Swagger PROD](https://ltgdwh.adr.admin.ch/gdwh-api/v2/swagger/index.html), [Swagger INT](https://ltgdwhi.adr.admin.ch/gdwh-api/v2/swagger/index.html)
  - Vom Tool genutzt (`api/gdwh_api.py`): `DELETE /api/geodatasets/{gdsKey}/data/imports/{datapackageId}?email=…` – die Antwort bestätigt nur den Auftrag und liefert den Lösch-Job (`id`, `status`, `url`, `progress`, `duration`); dessen Stand fragt das Tool mit `GET /api/jobs/{jobId}` ab
  - Job-Status: live bestätigt ist bisher nur `Enqueued`. Als fertig gelten u.a. `Succeeded`/`Completed`, als fehlgeschlagen `Failed`/`Cancelled`; ein unbekannter Status gilt als «läuft noch» und wird im Terminal markiert
  - Nur in Swagger, nicht im Tool: Imports auflisten `GET /api/geodatasets/{gdsKey}/data/imports`
  - `SB_DSM_PUNKTWOLKE`, Werte, die keine UUID sind, und ungültige Job-IDs weist schon der Code ab – sie werden nie gesendet
  - Anmeldung per Windows SSPI/Kerberos, direkte Verbindung ohne Proxy (pro Request eine neue Session), TLS-Prüfung mit certifi + Windows-Zertifikatsspeicher
- **STAC API** – INT `sys-data.int.bgdi.ch`, PROD `data.geo.admin.ch`
  - Lesen über v1, Schreiben (DELETE Asset/Item, Upload-Abbruch) vorerst über v0.9: v1 akzeptiert keine Basic Auth mehr, nur noch JWT (AWS Cognito)
  - Offener Upload: `GET …/assets/{assetKey}/uploads?status=in-progress` → `POST …/uploads/{uploadId}/abort` → DELETE wiederholen
  - Asset-HREF: `https://{Host}/ch.swisstopo.spezialbefliegungen/{itemId}/{assetKey}` – die HREF-Liste wird daraus in `DELETE …/collections/…/items/{itemId}/assets/{assetKey}` übersetzt; vorher `GET …/items/{itemId}` zum Abgleich
  - HEAD-Prüfung mit 6 parallelen Requests; bei Code 400 zusätzlich `GET` mit `Range: bytes=0-0` – liefert die Datei mehr als 50 GB, gilt sie als in Ordnung
  - Verbindung über den Bundes-Proxy, ausserhalb des Bundesnetzes automatisch direkt. TLS-Prüfung mit certifi + Windows-Zertifikatsspeicher (der Proxy signiert INT mit der Bundes-CA neu)

### Projektstruktur

```text
GUI_STAC_GDWH_delete.py   GUI (tkinter): Startseite, Monitor-Fenster, Listen-Dialoge
api/stac_api.py           STAC: Items lesen, Assets/Items löschen, HEAD-Prüfung, HREF-Listen
api/gdwh_api.py           GDWH: Imports per DatapackageID löschen, auf Lösch-Jobs warten
api/listfile.py           TXT-Listen einlesen (gemeinsam für HREFs und IDs)
test/                     pytest-Tests
docs/img/                 Screenshots für diese README
secrets/, logs/           lokal, nicht in Git
```

### Tests

Im Projektordner:
```bash
python -m pytest test/ -v
```

Die Tests senden keine echten Requests – alle Netzwerkzugriffe sind gemockt. Sie laufen also auch ohne Bundesnetz und ohne Credentials (`pytest` muss installiert sein).

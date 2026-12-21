"""
test_stac_href.py  –  pytest Tests für das Löschen per Asset-HREF-Liste (api/stac_api.py)

Ausführen (im Projektordner):
    python -m pytest test/test_stac_href.py -v

Keine HTTP-Requests – getestet werden Zerlegung und Abgleich der HREFs.
"""

import pytest

from api.stac_api import (
    COLLECTION_ID, env_host, parse_asset_href, parse_asset_hrefs, asset_href_problem,
)
from api.listfile import read_list_text

ITEM = "kry-2010-10-06t11260000"
KEY  = f"{ITEM}-dsm-raster.tif"
# Aufbau wie live auf PROD/INT (2026-12-21): https://{API-Host}/{collection}/{item}/{asset}
PROD_HREF = f"https://data.geo.admin.ch/{COLLECTION_ID}/{ITEM}/{KEY}"
INT_HREF  = f"https://sys-data.int.bgdi.ch/{COLLECTION_ID}/{ITEM}/{KEY}"


class TestParseHref:

    def test_hosts(self):
        assert env_host("PROD") == "data.geo.admin.ch"
        assert env_host("INT") == "sys-data.int.bgdi.ch"

    @pytest.mark.parametrize("env,href", [("PROD", PROD_HREF), ("INT", INT_HREF)])
    def test_gueltig(self, env, href):
        assert parse_asset_href(href, env) == (ITEM, KEY)

    def test_thumbnail_key(self):
        href = f"https://data.geo.admin.ch/{COLLECTION_ID}/ram-2024-06-30t15505800/thumbnail.jpg"
        assert parse_asset_href(href, "PROD") == ("ram-2024-06-30t15505800", "thumbnail.jpg")

    @pytest.mark.parametrize("env,href", [("INT", PROD_HREF), ("PROD", INT_HREF)])
    def test_andere_umgebung_wird_abgelehnt(self, env, href):
        # Sicherheit: eine PROD-Liste darf auf INT nichts löschen (und umgekehrt)
        with pytest.raises(ValueError, match="gehört zu"):
            parse_asset_href(href, env)

    @pytest.mark.parametrize("href,grund", [
        (PROD_HREF.replace("https://", "http://"), "https"),
        (f"https://example.com/{COLLECTION_ID}/{ITEM}/{KEY}", "fremder Host"),
        (PROD_HREF + "?x=1", r"\?"),
        (PROD_HREF + "#frag", r"\?"),
        (f"https://data.geo.admin.ch/ch.swisstopo.andere/{ITEM}/{KEY}", "andere Collection"),
        (f"https://data.geo.admin.ch/{COLLECTION_ID}/{ITEM}", "kein Asset-Pfad"),
        (f"https://data.geo.admin.ch/{COLLECTION_ID}/{ITEM}/{KEY}/", "kein Asset-Pfad"),
        (f"https://data.geo.admin.ch/api/stac/v1/collections/{COLLECTION_ID}/items/{ITEM}",
         "kein Asset-Pfad"),
        (f"https://data.geo.admin.ch/{COLLECTION_ID}/../{KEY}", "unzulässige Zeichen"),
        (f"https://data.geo.admin.ch/{COLLECTION_ID}/{ITEM}/%2e%2e", "unzulässige Zeichen"),
        (f"https://data.geo.admin.ch/{COLLECTION_ID}/{ITEM}/.hidden", "unzulässige Zeichen"),
        ("kein link", "https"),
    ])
    def test_ungueltig(self, href, grund):
        with pytest.raises(ValueError, match=grund):
            parse_asset_href(href, "PROD")


class TestParseHrefListe:

    def test_eine_href_pro_zeile_mit_leerzeilen_und_rand(self):
        key2  = f"{ITEM}-dsm-hillshade.tif"
        href2 = PROD_HREF.replace(KEY, key2)
        text  = f"  {PROD_HREF}  \r\n\r\n\t\"{href2}\",\n"
        entries, dups, invalid = parse_asset_hrefs(text, "PROD")
        assert entries == [(PROD_HREF, ITEM, KEY), (href2, ITEM, key2)]
        assert dups == [] and invalid == []

    def test_duplikate(self):
        entries, dups, _ = parse_asset_hrefs(f"{PROD_HREF}\n{PROD_HREF}", "PROD")
        assert len(entries) == 1 and dups == [PROD_HREF]

    def test_ungueltige_zeilen_mit_zeilennummer_und_grund(self):
        entries, _, invalid = parse_asset_hrefs(f"{PROD_HREF}\nKommentar\n\n{INT_HREF}", "PROD")
        assert len(entries) == 1
        assert [(no, raw) for no, raw, _ in invalid] == [(2, "Kommentar"), (4, INT_HREF)]
        assert "gehört zu INT" in invalid[1][2]

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
    def test_kodierungen(self, tmp_path, encoding):
        # utf-16 mit BOM = Standard von Windows PowerShell 5.1 bei "> datei.txt"
        f = tmp_path / "hrefs.txt"
        f.write_bytes(f"{INT_HREF}\r\n".encode(encoding))
        entries, _, invalid = parse_asset_hrefs(read_list_text(f), "INT")
        assert entries == [(INT_HREF, ITEM, KEY)] and invalid == []


class TestAbgleichMitStac:

    ITEM_JSON = {"id": ITEM, "assets": {KEY: {"href": PROD_HREF}}}

    def test_vorhanden(self):
        assert asset_href_problem(self.ITEM_JSON, PROD_HREF, KEY) == ""

    def test_item_fehlt(self):
        assert "Item nicht gefunden" in asset_href_problem(None, PROD_HREF, KEY)

    def test_asset_fehlt(self):
        assert "Asset nicht im Item" in asset_href_problem(
            {"id": ITEM, "assets": {}}, PROD_HREF, KEY)

    def test_href_weicht_ab(self):
        item = {"id": ITEM, "assets": {KEY: {"href": "https://data.geo.admin.ch/x/y/z.tif"}}}
        assert "weicht von STAC ab" in asset_href_problem(item, PROD_HREF, KEY)

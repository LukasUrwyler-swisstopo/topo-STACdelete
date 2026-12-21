"""
listfile.py  –  TXT-Listen einlesen (ein Eintrag pro Zeile)

Gemeinsam genutzt von gdwh_api (DatapackageIDs) und stac_api (Asset-HREFs).
"""

from pathlib import Path
from typing import Union


def read_list_text(path: Union[str, Path]) -> str:
    """Liest eine TXT-Liste als Text. Erkennt UTF-8 (mit/ohne BOM) und UTF-16
    mit BOM – Letzteres schreibt Windows PowerShell 5.1 bei "> datei.txt" bzw.
    Out-File."""
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def clean_list_line(line: str) -> str:
    """Entfernt Leerzeichen sowie Anführungs- und Trennzeichen am Rand
    (Kopien aus CSV/JSON). Leere Rückgabe = Zeile überspringen."""
    return line.strip().strip("\"',;").strip()

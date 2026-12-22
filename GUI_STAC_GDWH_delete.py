"""
GUI_STAC_GDWH_delete.py  –  STAC / GDWH Deleting-Tool

Tab 1 – STAC Items & Assets:
  Löscht Assets/Items aus der Collection "ch.swisstopo.spezialbefliegungen".
  - «STAC Assets via Monitor wählen und löschen»: eigenes Fenster mit
    ITEM-Liste, Filtern, Prüfung und Auswahl im Baum.
  - «STAC Assets per TXT-Liste löschen»: löscht Assets anhand einer TXT-Datei
    mit Asset-HREFs (eine pro Zeile); jede HREF wird vorher gegen STAC geprüft.
  Leer gewordene Items werden in beiden Fällen mitgelöscht.
  Credentials: secrets/stac_credentials.json
  Format: {"INT": {"username": "...", "password": "..."}, "PROD": {...}}

Tab 2 – GDWH Imports:
  - Öffnet die offizielle Swagger-Oberfläche der GDWH-API (PROD) im Browser,
    über die GDWH-Imports manuell gelöscht werden. Vorher erscheint ein
    Pflicht-Hinweis, welche GDS selbst gelöscht werden dürfen.
  - «delete via DatapackageID-List»: löscht Imports eines GDS (INT/PROD) anhand
    einer TXT-Datei mit DataPackage-IDs, wie «DELETE imports» in Swagger –
    eine ID nach der anderen: Vor dem nächsten DELETE wartet das Tool, bis der
    GDWH-Job fertig ist (parallele Lösch-Jobs stören die GDWH-Synchronisation).
    Anmeldung: Windows SSPI (requests-negotiate-sspi).

Autor: (basierend auf util_stac_delete_ram.py von David Oesch)
Datum: 2025-12
Lizenz: MIT
"""

import re
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, filedialog
import ctypes
import threading
import concurrent.futures
import json
import logging
import textwrap
import time
import webbrowser
from email.utils import parsedate
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime

import requests

from api.stac_api import (
    COLLECTION_ID, ENVIRONMENTS, AUFTRAGSTYPEN, EXT_PRESETS,
    get_item_direct, get_collection_items,
    delete_asset, delete_item, check_asset_info, asset_area, browser_url,
    stac_item_year, stac_item_area, stac_item_acq_date,
    list_asset_uploads, abort_asset_upload,
    parse_asset_hrefs, asset_href_problem, HrefEntry,
)
from api.listfile import read_list_text
from api.gdwh_api import (
    GDWH_ENVIRONMENTS, GDWH_DELETE_GDS_KEYS,
    GDWH_JOB_POLL_S, GDWH_JOB_SETTLE_S,
    read_datapackage_id_file, is_plausible_email,
    gdwh_delete_url, gdwh_delete_import,
    gdwh_job_id, gdwh_job_state, gdwh_wait_for_job,
    format_response_body, format_job, describe_request_error,
)

# Offizielle Swagger-Oberfläche der GDWH-API (PROD) für die manuelle Löschung.
# Alternativ löscht «delete via DatapackageID-List» per ID-Liste (gdwh_api).
GDWH_SWAGGER_URL = "https://ltgdwh.adr.admin.ch/gdwh-api/v2/swagger/index.html"

# Pflicht-Hinweis vor dem Öffnen der Swagger-Seite: SB_DSM_PUNKTWOLKE darf nur
# das Team GDWH löschen (sonst Konflikt mit dem ReleaseKey).
_GDWH_SWAGGER_NOTICE = (
    "Imports des GDS «SB_DSM_PUNKTWOLKE» NICHT selbst löschen!\n\n"
    "Diese Daten werden ausschliesslich durch das Team GDWH gelöscht – "
    "bitte die Löschung dort beantragen. Eine manuelle Löschung führt zu "
    "Konflikten mit dem ReleaseKey.\n\n"
    "Imports der GDS «SB_DOP_DMC», «SB_DOP», «SB_DOP_16» und «SB_DSM» können problemlos "
    "manuell gelöscht werden.\n\n"
    "Swagger-Seite der GDWH-API (PROD) jetzt im Browser öffnen?"
)

# ─── Farbpaletten ─────────────────────────────────────────────────────────────

LIGHT = {
    "root":      "#f0f0f0",
    "panel":     "#f5f5f5",
    "input":     "#ffffff",
    "fg":        "#1a1a1a",
    "fg_dim":    "#666666",
    "accent":    "#0063b1",
    "hdr_bg":    "#1a3a5c",
    "hdr_fg":    "#ffffff",
    "btn":       "#e1e1e1",
    "btn_hover": "#c8c8c8",
    "list":      "#ffffff",
    "log_bg":    "#1e1e1e",
    "log_fg":    "#d4d4d4",
    "sep":       "#c0c0c0",
    "sel_bg":    "#0078d4",
    "sel_fg":    "#ffffff",
    "ok":        "#2e7d32",
    "err":       "#c62828",
    "hint":      "#8a6f2e",
    "chk_item":  "#0063b1",
    "chk_bg":    "#ffffff",
    "chk_row":   "#f9f9f9",
}

DARK = {
    "root":      "#1e1e1e",
    "panel":     "#252526",
    "input":     "#3c3c3c",
    "fg":        "#cccccc",
    "fg_dim":    "#7a7a7a",
    "accent":    "#4fc3f7",
    "hdr_bg":    "#1a1a1a",
    "hdr_fg":    "#cccccc",
    "btn":       "#3c3c3c",
    "btn_hover": "#505050",
    "list":      "#2d2d30",
    "log_bg":    "#1e1e1e",
    "log_fg":    "#d4d4d4",
    "sep":       "#3c3c3c",
    "sel_bg":    "#094771",
    "sel_fg":    "#cccccc",
    "ok":        "#66bb6a",
    "err":       "#ef5350",
    "hint":      "#c9a84c",
    "chk_item":  "#4fc3f7",
    "chk_bg":    "#2d2d30",
    "chk_row":   "#303030",
}


# ─── Hilfsfunktionen (Formatierung Tree-Spalten) ──────────────────────────────

def _fmt_size(size_bytes: Optional[int]) -> str:
    if size_bytes is None:
        return "–"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 ** 2:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 ** 3:
        return f"{size_bytes / 1024 ** 2:.1f} MB"
    return f"{size_bytes / 1024 ** 3:.2f} GB"


def _fmt_date(lm_str: Optional[str]) -> str:
    """Parst HTTP Last-Modified-Header auf YYYY-MM-DD."""
    if not lm_str:
        return "–"
    try:
        t = parsedate(lm_str)
        if t:
            return f"{t[0]}-{t[1]:02d}-{t[2]:02d}"
    except Exception:
        pass
    return lm_str[:10] if len(lm_str) >= 10 else lm_str


def _status_label(sc: Optional[int]) -> Tuple[str, str]:
    """Gibt (Anzeigetext, Tag-Name) für einen HTTP-Statuscode zurück."""
    if sc is None:
        return "–", "asset_dim"
    if sc == 200:
        return "✓  200", "asset_ok"
    if sc == -4:
        return "✓  >50GB", "asset_ok"
    if sc > 0:
        return f"✗  {sc}", "asset_err"
    if sc == -2:
        return "✗  timeout", "asset_warn"
    return "✗  err", "asset_warn"


def _set_titlebar_dark(win: tk.Misc, dark: bool):
    """Windows-Titelleiste eines Fensters (Tk oder Toplevel) dunkel/hell setzen."""
    if not win.winfo_ismapped():
        win.after(50, lambda: _set_titlebar_dark(win, dark))
        return
    try:
        hwnd  = int(win.wm_frame(), 16)
        value = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)
    except Exception:
        pass


# ─── STAC: Credentials und Löschen mit Upload-Rettung ─────────────────────────
# Gemeinsam genutzt vom Monitor-Fenster und von «per TXT-Liste löschen».

_STAC_CRED_FILE = Path(__file__).parent / "secrets" / "stac_credentials.json"


def load_stac_credentials(env: str) -> Tuple[str, str]:
    """Liest (Benutzer, Passwort) der Umgebung aus secrets/stac_credentials.json."""
    with open(_STAC_CRED_FILE, encoding="utf-8") as f:
        cfg = json.load(f)
    try:
        return cfg[env]["username"], cfg[env]["password"]
    except (KeyError, TypeError):
        raise ValueError(f'Eintrag "{env}" mit username/password fehlt in {_STAC_CRED_FILE}')


def _recover_stuck_upload(base_url: str, auth: Tuple, iid: str, ak: str,
                          session_logger: logging.Logger, env: str,
                          log_fn) -> Tuple[bool, int, str]:
    """Rettet einen an 'has still an upload in progress' gescheiterten
    Asset-Löschversuch: listet offene Multipart-Uploads des Assets (STAC
    Upload-Extension), bricht sie ab und versucht die Löschung danach
    einmal erneut. Gibt das Ergebnis des finalen Löschversuchs zurück
    (unverändert wie ein normaler delete_asset()-Aufruf).
    log_fn erhält Zeilen mit abschliessendem Zeilenumbruch."""
    log_fn(f"    [Upload] offener Upload erkannt – prüfe Uploads für {ak} …\n")
    list_ok, list_code, uploads = list_asset_uploads(base_url, auth, iid, ak)
    if not list_ok:
        log_fn(f"    [Upload] Liste nicht abrufbar (HTTP {list_code}): {uploads}\n")
        session_logger.warning(
            f"[STAC UPLOAD-LIST FAIL] {env}/{iid}/{ak}  HTTP {list_code}  {uploads}")
        return False, list_code, f"Upload-Liste nicht abrufbar: {uploads}"
    if not uploads:
        log_fn("    [Upload] keine offenen Uploads gefunden (Status in-progress).\n")
        return False, 0, "kein offener Upload gefunden (Ursache unklar)"

    aborted_any = False
    for up in uploads:
        upload_id = up.get("upload_id") if isinstance(up, dict) else None
        status    = up.get("status", "?") if isinstance(up, dict) else "?"
        if not upload_id:
            log_fn(f"    [Upload] unerwartetes Format: {up}\n")
            continue
        log_fn(f"    [Upload {upload_id}] Status={status} → breche ab …\n")
        ab_ok, ab_code, ab_reason = abort_asset_upload(base_url, auth, iid, ak, upload_id)
        if ab_ok:
            aborted_any = True
            log_fn(f"    [Upload {upload_id}] abgebrochen (HTTP {ab_code}).\n")
            session_logger.info(
                f"[STAC UPLOAD ABORT OK] {env}/{iid}/{ak}/{upload_id}  HTTP {ab_code}")
        else:
            log_fn(f"    [Upload {upload_id}] Abbruch fehlgeschlagen "
                   f"(HTTP {ab_code}): {ab_reason}\n")
            session_logger.warning(
                f"[STAC UPLOAD ABORT FAIL] {env}/{iid}/{ak}/{upload_id}"
                f"  HTTP {ab_code}  {ab_reason}")

    if not aborted_any:
        return False, 0, "Upload(s) gefunden, Abbruch aber fehlgeschlagen"

    log_fn(f"    [Retry] Lösche {ak} erneut …\n")
    return delete_asset(base_url, auth, iid, ak)


def delete_asset_with_recovery(base_url: str, auth: Tuple, iid: str, ak: str,
                               session_logger: logging.Logger, env: str,
                               log_fn) -> Tuple[bool, int, str]:
    """delete_asset(); scheitert es an einem offenen Upload, wird dieser
    abgebrochen und die Löschung einmal wiederholt (_recover_stuck_upload).
    Netzwerkfehler werden weitergereicht."""
    success, code, reason = delete_asset(base_url, auth, iid, ak)
    if not success and reason and "upload" in reason.lower() \
            and "progress" in reason.lower():
        success, code, reason = _recover_stuck_upload(
            base_url, auth, iid, ak, session_logger, env, log_fn)
    return success, code, reason


# ─── Bestätigungs-Dialoge (STAC / GDWH) ───────────────────────────────────────

class _BaseConfirmDialog(tk.Toplevel):
    """Basis für die Löschbestätigungs-Dialoge (STAC und GDWH).

    Unterklassen liefern Titel und Info-Text über _title()/_info_text();
    Aufbau, Bestätigungs-Checkbox/-Eingabe und Zustandslogik sind identisch.
    """

    def __init__(self, parent, environment: str, dark: bool):
        super().__init__(parent)
        self.result       = False
        self._environment = environment
        T = DARK if dark else LIGHT
        self.title(self._title())
        self.resizable(False, False)
        self.configure(bg=T["root"])
        self.grab_set()
        self.focus_set()
        self._build(T, environment)
        self.transient(parent)
        self.wait_window(self)

    def _title(self) -> str:
        raise NotImplementedError

    def _info_text(self, env: str) -> str:
        raise NotImplementedError

    def _build(self, T, env):
        hdr = tk.Frame(self, bg=T["err"], pady=6)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  WARNUNG – DIESE AKTION IST NICHT UMKEHRBAR  ",
                 bg=T["err"], fg="#ffffff", font=("Segoe UI", 11, "bold")).pack()

        body = tk.Frame(self, bg=T["root"], padx=20, pady=10)
        body.pack(fill="both")

        tk.Label(body, text=self._info_text(env), bg=T["root"], fg=T["fg"],
                 font=("Segoe UI", 10), justify="left").pack(anchor="w", pady=(6, 10))

        tk.Frame(body, bg=T["sep"], height=1).pack(fill="x", pady=6)

        self._check_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            body,
            text="Ich verstehe, dass die Daten permanent und unwiderruflich gelöscht werden.",
            variable=self._check_var, command=self._update_state,
            bg=T["root"], fg=T["fg"], selectcolor=T["input"],
            activebackground=T["root"], activeforeground=T["fg"],
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=4)

        tk.Label(body, text=f'\nZur Bestätigung den Umgebungsnamen tippen ("{env}"):',
                 bg=T["root"], fg=T["hint"],
                 font=("Segoe UI", 9, "italic")).pack(anchor="w", padx=4)

        self._env_var   = tk.StringVar()
        self._env_entry = tk.Entry(
            body, textvariable=self._env_var, width=16, state="disabled",
            bg=T["input"], fg=T["fg"], insertbackground=T["fg"],
            disabledbackground=T["sep"], disabledforeground=T["fg_dim"],
            font=("Segoe UI", 10),
        )
        self._env_entry.pack(anchor="w", padx=4, pady=(3, 12))
        self._env_var.trace_add("write", lambda *_: self._update_state())

        btn_row = tk.Frame(body, bg=T["root"])
        btn_row.pack(fill="x", pady=(4, 6))
        tk.Button(btn_row, text="Abbrechen",
                  bg=T["btn"], fg=T["fg"], activebackground=T["btn_hover"],
                  activeforeground=T["fg"], font=("Segoe UI", 10), relief="flat",
                  padx=14, pady=6, command=self.destroy).pack(side="right", padx=(8, 0))
        self._ok_btn = tk.Button(
            btn_row, text="JETZT LÖSCHEN",
            bg=T["err"], fg="#ffffff", activebackground="#b71c1c",
            activeforeground="#ffffff", font=("Segoe UI", 10, "bold"),
            relief="flat", padx=14, pady=6, state="disabled", command=self._confirm,
        )
        self._ok_btn.pack(side="right")

    def _update_state(self):
        checked = self._check_var.get()
        self._env_entry.config(state="normal" if checked else "disabled")
        env_ok = self._env_var.get().strip().upper() == self._environment.upper()
        self._ok_btn.config(state="normal" if (checked and env_ok) else "disabled")

    def _confirm(self):
        self.result = True
        self.destroy()


class ConfirmDialog(_BaseConfirmDialog):
    def __init__(self, parent, environment: str, item_count: int,
                 asset_count: int, items_fully_deleted: int, dark: bool):
        self._item_count          = item_count
        self._asset_count         = asset_count
        self._items_fully_deleted = items_fully_deleted
        super().__init__(parent, environment, dark)

    def _title(self) -> str:
        return "Löschung bestätigen"

    def _info_text(self, env: str) -> str:
        if self._items_fully_deleted > 0:
            item_note = (
                f"davon {self._items_fully_deleted} Item(s) vollständig leer →\n"
                "  werden ebenfalls gelöscht. Restliche Items bleiben erhalten."
            )
        else:
            item_note = "Die Items selbst bleiben erhalten."
        return (f"Umgebung:              {env}\n"
                f"Collection:            {COLLECTION_ID}\n"
                f"Betroffene Items:      {self._item_count}\n"
                f"Assets zum Löschen:   {self._asset_count}\n\n"
                f"{item_note}\n"
                "Assets werden permanent gelöscht.")


class GdwhConfirmDialog(_BaseConfirmDialog):
    def __init__(self, parent, environment: str, gds_key: str,
                 id_count: int, email: str, dark: bool):
        self._gds_key  = gds_key
        self._id_count = id_count
        self._email    = email
        super().__init__(parent, environment, dark)

    def _title(self) -> str:
        return "GDWH-Löschung bestätigen"

    def _info_text(self, env: str) -> str:
        return (f"Umgebung:              {env}\n"
                f"GDS:                       {self._gds_key}\n"
                f"DataPackages:          {self._id_count}\n"
                f"E-Mail:                    {self._email or '(keine)'}\n\n"
                "Alle importierten Daten dieser DataPackages werden im GDWH\n"
                "permanent gelöscht (wie «DELETE imports» in Swagger).\n\n"
                "Ablauf: ein DataPackage nach dem anderen – vor dem nächsten\n"
                f"DELETE wartet das Tool, bis der GDWH-Job fertig ist, plus {GDWH_JOB_SETTLE_S} s.")


# ─── Pop-ups «Löschen per TXT-Liste» (GDWH-IDs, STAC-HREFs) ──────────────────

# Das Terminal ist in beiden Themes dunkel (log_bg) → Farben immer aus DARK,
# sonst wären z.B. das dunkle Grün/Rot des hellen Themes kaum lesbar.
_TERM_TAG_COLORS = {"ok": DARK["ok"], "err": DARK["err"],
                    "hint": DARK["hint"], "dim": DARK["fg_dim"]}


class _ListDeleteDialog(tk.Toplevel):
    """Gemeinsame Basis der Pop-ups, die anhand einer TXT-Liste löschen:
    Umgebungswahl, Dateiwahl, Terminal, Fortschritt sowie Lösch- und
    Schliessen-/Stopp-Button.

    Unterklassen setzen die Klassenattribute und liefern _build_inputs(),
    _load_file(), _update_state() und _start(). Netzwerkarbeit läuft in einem
    Worker-Thread: die Unterklasse setzt dabei _running und prüft _stop."""

    _TITLE      = ""
    _ENVS: Dict[str, str] = {}      # Umgebung → Basis-URL (Anzeige)
    _DEL_LABEL  = ""
    _FILE_TITLE = ""
    _FILE_HINT  = ""
    _TERM_INTRO = ""
    _LBL_GRID   = dict(column=0, sticky="w", padx=(0, 12), pady=5)

    def __init__(self, app: "KryDeleteApp"):
        super().__init__(app)
        self._app     = app
        self._T       = DARK if app._dark else LIGHT
        self._running = False
        self._stop    = threading.Event()

        self.title(self._TITLE)
        self.configure(bg=self._T["panel"])
        self.minsize(860, 620)
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build()
        self._on_env_change()
        _set_titlebar_dark(self, app._dark)
        self.grab_set()
        self.focus_set()

    # ── Aufbau ────────────────────────────────────────────────────────────────

    def _build(self):
        T    = self._T
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        # Umgebung
        ttk.Label(body, text="Umgebung:").grid(row=0, **self._LBL_GRID)
        env_row = ttk.Frame(body)
        env_row.grid(row=0, column=1, sticky="w")
        self._env_var = tk.StringVar(value="INT")
        self._env_rbs = []
        for env in self._ENVS:
            rb = ttk.Radiobutton(env_row, text=env, value=env, variable=self._env_var,
                                 command=self._on_env_change)
            rb.pack(side="left", padx=(0, 12))
            self._env_rbs.append(rb)
        self._env_lbl = tk.Label(env_row, bg=T["panel"])
        self._env_lbl.pack(side="left", padx=(8, 0))

        row = self._build_inputs(body, 1)

        # Terminal
        body.rowconfigure(row, weight=1)
        self._out = scrolledtext.ScrolledText(
            body, height=18, state="disabled", wrap="word",
            font=("Cascadia Mono", 9), relief="flat", borderwidth=0,
            bg=T["log_bg"], fg=T["log_fg"], insertbackground=T["log_fg"],
        )
        self._out.grid(row=row, column=0, columnspan=2, sticky="nsew", pady=(10, 10))
        for tag, color in _TERM_TAG_COLORS.items():
            self._out.tag_configure(tag, foreground=color)
        self._out.tag_configure("head", foreground=DARK["accent"],
                                font=("Cascadia Mono", 9, "bold"))
        # Mausrad scrollt nur das Terminal – die globale Bindung des Haupt-
        # fensters (bind_all) würde sonst das STAC-Monitor-Fenster mitscrollen
        self._out.bind("<MouseWheel>", self._on_term_wheel)
        self._term(self._TERM_INTRO, "dim")

        # Aktionen – Buttons zuerst packen, damit ein langer Statustext sie
        # nicht aus dem Fenster drückt
        btn_row = ttk.Frame(body)
        btn_row.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        self._close_btn = ttk.Button(btn_row, text="Schliessen", command=self._on_close_btn)
        self._close_btn.pack(side="right", padx=(8, 0))
        self._del_btn = tk.Button(
            btn_row, text=self._DEL_LABEL, relief="flat", padx=14, pady=6,
            font=("Segoe UI", 10, "bold"), command=self._start,
        )
        self._del_btn.pack(side="right")
        self._progress = ttk.Progressbar(btn_row, mode="determinate", length=160)
        self._progress.pack(side="left")
        self._status_lbl = ttk.Label(btn_row, text="")
        self._status_lbl.pack(side="left", padx=12)

    def _build_inputs(self, body: ttk.Frame, row: int) -> int:
        """Eigene Eingabezeilen ab Zeile row; gibt die nächste freie Zeile zurück."""
        raise NotImplementedError

    def _build_file_row(self, body: ttk.Frame, row: int, caption: str) -> int:
        """Zeile «TXT-Datei wählen …» plus Info-Zeile darunter."""
        ttk.Label(body, text=caption).grid(row=row, **self._LBL_GRID)
        file_row = ttk.Frame(body)
        file_row.grid(row=row, column=1, sticky="ew")
        self._file_btn = ttk.Button(file_row, text="TXT-Datei wählen …",
                                    command=self._choose_file)
        self._file_btn.pack(side="left")
        self._path_lbl = ttk.Label(file_row, style="Dim.TLabel",
                                   text=f"keine Datei gewählt  –  {self._FILE_HINT}")
        self._path_lbl.pack(side="left", padx=(12, 0))
        self._info_lbl = ttk.Label(body, text="", style="Dim.TLabel")
        self._info_lbl.grid(row=row + 1, column=1, sticky="w")
        return row + 2

    # ── Zustand ───────────────────────────────────────────────────────────────

    def _on_env_change(self):
        env  = self._env_var.get()
        prod = env == "PROD"
        self._env_lbl.configure(
            text=("⚠ PRODUKTION   " if prod else "") + self._ENVS[env],
            fg=self._T["err"] if prod else self._T["fg_dim"],
            font=("Segoe UI", 9, "bold" if prod else "normal"))
        self._update_state()

    def _update_state(self):
        raise NotImplementedError

    def _set_del_btn(self, enabled: bool):
        T = self._T
        if enabled:
            self._del_btn.configure(state="normal", bg=T["err"], fg="#ffffff",
                                    activebackground="#b71c1c", activeforeground="#ffffff")
        else:
            self._del_btn.configure(state="disabled", bg=T["btn"],
                                    disabledforeground=T["fg_dim"])

    def _lock(self, locked: bool):
        """Eingaben während Prüfung/Löschung sperren; Schliessen wird zu Stopp."""
        state = "disabled" if locked else "normal"
        for rb in self._env_rbs:
            rb.configure(state=state)
        self._file_btn.configure(state=state)
        self._close_btn.configure(text="Stopp" if locked else "Schliessen", state="normal")
        if locked:
            self._set_del_btn(False)

    # ── Terminal / Thread-Hilfen ──────────────────────────────────────────────

    def _ui(self, fn):
        """fn im Tk-Hauptthread ausführen (aus dem Worker aufrufbar)."""
        try:
            self.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass  # Fenster bzw. App bereits geschlossen

    def _term(self, text: str, tag: Optional[str] = None):
        def _do():
            self._out.configure(state="normal")
            self._out.insert("end", text + "\n", (tag,) if tag else ())
            self._out.see("end")
            self._out.configure(state="disabled")
        self._ui(_do)

    def _on_term_wheel(self, event):
        self._out.yview_scroll(-1 * (event.delta // 120), "units")
        return "break"

    # ── Datei ─────────────────────────────────────────────────────────────────

    def _choose_file(self):
        path = filedialog.askopenfilename(
            parent=self, title=self._FILE_TITLE,
            filetypes=[("Textdateien", "*.txt"), ("Alle Dateien", "*.*")])
        if path:
            self._load_file(path)

    def _load_file(self, path: str):
        raise NotImplementedError

    def _start(self):
        raise NotImplementedError

    # ── Schliessen / Stopp ────────────────────────────────────────────────────

    def _on_close_btn(self):
        if not self._running:
            self._on_close()
            return
        self._stop.set()
        self._close_btn.configure(text="Stoppe …", state="disabled")
        self._term("\nStopp angefordert – laufende Requests werden noch abgeschlossen.", "hint")

    def _on_close(self):
        if self._running:
            messagebox.showwarning(
                "Vorgang läuft",
                "Bitte zuerst «Stopp» drücken und das Ende abwarten.", parent=self)
            return
        self.grab_release()
        self.destroy()


class GdwhIdListDialog(_ListDeleteDialog):
    """Pop-up «delete via DatapackageID-List»: löscht Imports eines GDS anhand
    einer TXT-Datei mit DataPackage-IDs (eine pro Zeile), wie «DELETE imports»
    in Swagger. Das Terminal zeigt pro ID den Code und den Response body.

    Immer nur ein Lösch-Job zur Zeit (parallele Jobs stören die GDWH-
    Synchronisation): Nach jedem angenommenen DELETE wartet der Worker, bis der
    GDWH-Job fertig ist, dann GDWH_JOB_SETTLE_S Sekunden – erst dann folgt die
    nächste ID. Ohne Antwort, ohne Job-ID oder bei einem fehlgeschlagenen Job
    hält die Liste an; ein abgelehnter DELETE (kein Job angelegt) stoppt den
    Rest nicht. Danach bleiben nur die nicht angenommenen IDs geladen, damit
    ein neuer Versuch nichts doppelt sendet."""

    _TITLE      = "GDWH  –  delete via DatapackageID-List"
    _ENVS       = GDWH_ENVIRONMENTS
    _DEL_LABEL  = "IDs löschen …"
    _FILE_TITLE = "TXT-Datei mit DatapackageIDs wählen"
    _FILE_HINT  = "eine ID pro Zeile, alle aus demselben GDS"
    _TERM_INTRO = (
        "Pro DatapackageID:  DELETE …/api/geodatasets/{gdsKey}/data/imports/{datapackageId}\n"
        "Code und Response body erscheinen hier – wie in Swagger.\n"
        f"Danach wartet das Tool, bis der GDWH-Job fertig ist (GET …/api/jobs/{{id}} alle "
        f"{GDWH_JOB_POLL_S} s),\nplus {GDWH_JOB_SETTLE_S} s Pause – erst dann folgt die nächste ID.")

    def __init__(self, app: "KryDeleteApp"):
        self._ids: List[str] = []
        super().__init__(app)

    def _build_inputs(self, body: ttk.Frame, row: int) -> int:
        # GDS
        ttk.Label(body, text="GDS:").grid(row=row, **self._LBL_GRID)
        gds_row = ttk.Frame(body)
        gds_row.grid(row=row, column=1, sticky="w")
        self._gds_var = tk.StringVar()
        self._gds_cb  = ttk.Combobox(gds_row, textvariable=self._gds_var, width=18,
                                     values=GDWH_DELETE_GDS_KEYS, state="readonly")
        self._gds_cb.pack(side="left")
        self._gds_cb.bind("<<ComboboxSelected>>", lambda _: self._update_state())
        ttk.Label(gds_row, style="Hint.TLabel",
                  text="SB_DSM_PUNKTWOLKE löscht nur das Team GDWH (ReleaseKey)"
                  ).pack(side="left", padx=(12, 0))

        # DatapackageID-Liste
        row = self._build_file_row(body, row + 1, "DatapackageIDs:")

        # E-Mail
        ttk.Label(body, text="E-Mail:").grid(row=row, **self._LBL_GRID)
        mail_row = ttk.Frame(body)
        mail_row.grid(row=row, column=1, sticky="w")
        self._email_var   = tk.StringVar()
        self._email_entry = ttk.Entry(mail_row, textvariable=self._email_var, width=40)
        self._email_entry.pack(side="left")
        ttk.Label(mail_row, text="optional  –  Benachrichtigung vom GDWH",
                  style="Dim.TLabel").pack(side="left", padx=(12, 0))
        self._email_var.trace_add("write", lambda *_: self._update_state())
        return row + 1

    # ── Zustand ───────────────────────────────────────────────────────────────

    def _update_state(self):
        if self._running:
            return
        email = self._email_var.get().strip()
        if not self._gds_var.get():
            ready, msg = False, "GDS wählen"
        elif not self._ids:
            ready, msg = False, "TXT-Datei mit DatapackageIDs wählen"
        elif email and not is_plausible_email(email):
            ready, msg = False, "E-Mail-Adresse prüfen"
        else:
            ready, msg = True, (f"Bereit: {len(self._ids)} DataPackage(s)  ·  "
                                f"{self._gds_var.get()}  ·  {self._env_var.get()}")
        self._set_del_btn(ready)
        self._status_lbl.configure(text=msg, style="TLabel" if ready else "Dim.TLabel")

    def _lock(self, locked: bool):
        super()._lock(locked)
        self._gds_cb.configure(state="disabled" if locked else "readonly")
        self._email_entry.configure(state="disabled" if locked else "normal")

    # ── ID-Liste laden ────────────────────────────────────────────────────────

    def _load_file(self, path: str):
        try:
            ids, dups, invalid = read_datapackage_id_file(path)
        except (OSError, UnicodeError) as exc:
            messagebox.showerror("Datei nicht lesbar", f"{path}\n\n{exc}", parent=self)
            return

        self._ids = ids
        # Nur der Dateiname – ein langer Pfad zöge das Fenster in die Breite;
        # der volle Pfad steht im Terminal und im Log
        self._path_lbl.configure(text=Path(path).name, style="TLabel")
        ignored = []
        if dups:
            ignored.append(f"{len(dups)} doppelt")
        if invalid:
            ignored.append(f"{len(invalid)} ungültig")
        info = f"{len(ids)} ID(s) geladen"
        if ignored:
            info += f"  –  ignoriert: {', '.join(ignored)}"
        self._info_lbl.configure(text=info, style="Hint.TLabel" if ignored or not ids
                                 else "Dim.TLabel")

        self._term(f"\n── ID-Liste: {path}", "head")
        if ids:
            self._term("\n".join(f"  {i:>4}  {pid}" for i, pid in enumerate(ids, 1)))
        else:
            self._term("  keine gültige DatapackageID gefunden", "err")
        for line_no, raw in invalid:
            self._term(f"  Zeile {line_no}: keine DatapackageID (UUID), ignoriert: {raw[:80]}",
                       "err")
        for pid in dups:
            self._term(f"  doppelt, ignoriert: {pid}", "dim")
        self._app._file_logger.info(f"[GDWH] ID-Liste geladen: {path} ({info})")
        self._update_state()

    # ── Löschen ───────────────────────────────────────────────────────────────

    def _start(self):
        env, gds = self._env_var.get(), self._gds_var.get()
        email    = self._email_var.get().strip()
        ids      = list(self._ids)
        dlg = GdwhConfirmDialog(self, env, gds, len(ids), email, self._app._dark)
        self.grab_set()  # Grab ging an den Bestätigungsdialog – zurückholen
        if not dlg.result:
            return
        self._running = True
        self._stop.clear()
        self._lock(True)
        self._progress.configure(maximum=len(ids), value=0)
        slog = self._app._make_session_logger(
            "GDWH", env, "", gds, datetime.now().strftime("%Y-%m-%d"))
        threading.Thread(target=self._worker, args=(env, gds, email, ids, slog),
                         daemon=True).start()

    def _delete_one(self, env: str, gds: str, email: str, pid: str,
                    slog: logging.Logger) -> Tuple[str, Optional[str]]:
        """Ein DELETE inkl. Terminal-/Log-Ausgabe. Rückgabe (ergebnis, Job-ID):
        'ok' (2xx), 'rejected' (anderer Code – kein Job angelegt) oder
        'no_answer' (keine HTTP-Antwort – unklar, ob ein Job läuft)."""
        try:
            r = gdwh_delete_import(env, gds, pid, email)
        except (requests.RequestException, ValueError) as exc:
            msg = (describe_request_error(exc) if isinstance(exc, requests.RequestException)
                   else str(exc))
            self._term(textwrap.indent(msg, "  "), "err")
            slog.error(f"{pid}  keine Antwort  {exc}")
            self._app._file_logger.error(f"[GDWH] {env} {gds} {pid}: {exc}")
            return "no_answer", None
        ok   = 200 <= r.status_code < 300
        body = format_response_body(r)
        self._term(f"  Code: {r.status_code} {r.reason or ''}".rstrip(), "ok" if ok else "err")
        self._term("  Response body:\n" + textwrap.indent(body, "    "))
        log_line = f"{pid}  {r.status_code}  {' '.join(body.split())[:500]}"
        (slog.info if ok else slog.error)(log_line)
        (self._app._file_logger.info if ok else self._app._file_logger.error)(
            f"[GDWH] {env} {gds} DELETE {log_line}")
        return ("ok", gdwh_job_id(r)) if ok else ("rejected", None)

    # ── Warten auf den GDWH-Job ───────────────────────────────────────────────

    def _await_job(self, env: str, job_id: str, label: str, slog: logging.Logger) -> str:
        """Wartet, bis der Lösch-Job fertig ist; label = Präfix der Statuszeile.
        Rückgabe 'success', 'failed', 'confirmed' (vom Nutzer als fertig
        bestätigt) oder 'stopped'."""
        self._term(f"  Job {job_id}: warte auf Abschluss – Abfrage alle {GDWH_JOB_POLL_S} s …",
                   "dim")
        t0, last_status = time.monotonic(), [None]

        def on_poll(job: Optional[Dict], error: str, elapsed: float):
            clock = datetime.now().strftime("%H:%M:%S")
            if error:
                self._term(f"  {clock}  Job-Abfrage fehlgeschlagen: {error.splitlines()[0]}",
                           "hint")
                return
            status = str(job.get("status") or "?")
            if status != last_status[0]:   # Terminal/Log nur bei Statuswechsel
                last_status[0] = status
                unknown = gdwh_job_state(job) == "unknown"
                self._term(f"  {clock}  Job {job_id}: {status}"
                           + ("  (unbekannter Status – es wird weiter gewartet)" if unknown else ""),
                           "hint" if unknown else None)
                slog.info(f"Job {job_id}  Status {status}")
            progress = job.get("progress")
            text = (f"{label}Job {job_id}: {status}"
                    + (f" · {progress} %" if progress not in (None, "") else "")
                    + f" · {int(elapsed // 60)}:{int(elapsed % 60):02d} min")
            self._ui(lambda: self._status_lbl.configure(text=text, style="TLabel"))

        while True:
            outcome, job, error = gdwh_wait_for_job(env, job_id, self._stop, on_poll)
            if outcome == "stopped":
                self._term(f"  Job {job_id}: Warten abgebrochen – der Job läuft im GDWH weiter.",
                           "hint")
                return outcome
            status = str((job or {}).get("status") or "unbekannt")
            if outcome in ("success", "failed"):
                ok       = outcome == "success"
                duration = (job or {}).get("duration")
                line     = (f"Job {job_id}: {'fertig' if ok else 'FEHLGESCHLAGEN'} ({status}"
                            + (f", Dauer {duration}" if duration else "") + ")")
                self._term(f"  {line}", "ok" if ok else "err")
                if not ok:
                    self._term("  Job:\n" + textwrap.indent(format_job(job), "    "))
                compact = ' '.join(format_job(job).split())[:500]
                (slog.info if ok else slog.error)(f"{line}  {compact}")
                (self._app._file_logger.info if ok else self._app._file_logger.error)(
                    f"[GDWH] {env} {line}")
                return outcome

            # Timeout oder Abfrage wiederholt fehlgeschlagen → Nutzer entscheidet
            waited = int((time.monotonic() - t0) // 60)
            reason = (f"Job {job_id} ist nach {waited} Min. noch nicht fertig.\n"
                      f"Letzter Status: {status}" if outcome == "timeout" else
                      f"Der Stand von Job {job_id} lässt sich nicht abfragen:\n{error}")
            self._term(f"  {reason.splitlines()[0].rstrip('.:')} – Rückfrage …", "hint")
            slog.warning(" ".join(reason.split()))
            choice = self._ask_from_worker(lambda: self._ask_overdue(
                f"{reason}\n\nDer Job läuft im GDWH so oder so weiter. Die nächste ID erst "
                "löschen, wenn er fertig ist – im GDWH (Swagger «GET jobs») oder an der "
                "Abschluss-Mail prüfen."))
            if choice == "wait":
                self._term(f"  Job {job_id}: weiter warten …", "dim")
                continue
            if choice == "done":
                self._term(f"  Job {job_id}: vom Nutzer als fertig bestätigt", "hint")
                slog.info(f"Job {job_id}  vom Nutzer als fertig bestätigt (Status {status})")
                self._app._file_logger.info(f"[GDWH] {env} Job {job_id}: als fertig bestätigt")
                return "confirmed"
            self._term(f"  Job {job_id}: Liste angehalten – der Job läuft im GDWH weiter.", "hint")
            return "stopped"

    def _ask_from_worker(self, fn):
        """fn (Dialog) im Tk-Hauptthread ausführen und auf das Ergebnis warten."""
        done, box = threading.Event(), {}

        def run():
            try:
                box["value"] = fn()
            finally:
                done.set()
        self._ui(run)
        done.wait()
        return box.get("value", "stop")

    def _ask_overdue(self, text: str) -> str:
        """Rückfrage bei Timeout/Abfragefehlern: 'wait', 'done' oder 'stop'
        (auch beim Schliessen des Fensters – anhalten ist die sichere Wahl)."""
        T, choice = self._T, ["stop"]
        win = tk.Toplevel(self)
        win.title("GDWH-Job – wie weiter?")
        win.configure(bg=T["panel"])
        win.resizable(False, False)
        win.transient(self)
        tk.Label(win, text=text, bg=T["panel"], fg=T["fg"], font=("Segoe UI", 10),
                 justify="left", wraplength=560).pack(anchor="w", padx=20, pady=(16, 12))
        row = ttk.Frame(win, padding=(20, 0, 20, 16))
        row.pack(fill="x")

        def pick(value: str):
            choice[0] = value
            win.destroy()

        for value, caption in (("stop", "Liste anhalten"),
                               ("done", "Job ist fertig – nächste ID"),
                               ("wait", "Weiter warten")):
            ttk.Button(row, text=caption, command=lambda v=value: pick(v)
                       ).pack(side="right", padx=(8, 0))
        win.protocol("WM_DELETE_WINDOW", lambda: pick("stop"))
        _set_titlebar_dark(win, self._app._dark)
        win.bell()
        win.grab_set()
        win.focus_set()
        self.wait_window(win)
        self.grab_set()   # Grab zurück ans Listen-Fenster
        return choice[0]

    def _settle(self, label: str) -> bool:
        """Pause nach Job-Ende vor dem nächsten DELETE; False bei Stopp."""
        self._term(f"  Pause {GDWH_JOB_SETTLE_S} s vor dem nächsten DELETE", "dim")
        for left in range(GDWH_JOB_SETTLE_S, 0, -1):
            self._ui(lambda left=left: self._status_lbl.configure(
                text=f"{label}Pause – nächster DELETE in {left} s", style="TLabel"))
            if self._stop.wait(1):
                return False
        return True

    def _wait_open_job(self, env: str, slog: logging.Logger) -> bool:
        """Wartet auf einen Lösch-Job, der beim letzten Stopp noch lief.
        False = Liste nicht starten (Stopp oder Job fehlgeschlagen)."""
        job_id = self._app._gdwh_open_jobs.get(env)
        if not job_id:
            return True
        self._term(f"\nJob {job_id} vom letzten Lauf war beim Stopp noch nicht fertig – "
                   "zuerst darauf warten.", "hint")
        outcome = self._await_job(env, job_id, "", slog)
        if outcome == "stopped":
            return False
        self._app._gdwh_open_jobs.pop(env, None)
        if outcome == "failed":
            self._term("  Dieser Job ist fehlgeschlagen → Liste nicht gestartet. Erst mit dem "
                       "Team GDWH klären, dann erneut starten.", "hint")
            return False
        return self._settle("")

    # ── Ablauf ────────────────────────────────────────────────────────────────

    def _worker(self, env: str, gds: str, email: str, ids: List[str],
                slog: logging.Logger):
        total = len(ids)
        # ok = Job fertig, open = angenommen, Job nicht abgeschlossen,
        # failed = DELETE abgelehnt/ohne Antwort, job_failed = Job fehlgeschlagen
        res: Dict[str, List[str]] = {"ok": [], "open": [], "failed": [], "job_failed": []}
        base = GDWH_ENVIRONMENTS[env]
        head = (f"DELETE imports  ·  {env}  ·  {gds}  ·  {total} DataPackage(s)  ·  "
                f"E-Mail: {email or '(keine)'}")
        self._term("\n" + "═" * 78 + f"\n{head}\n{base}\n" + "═" * 78, "head")
        slog.info(head)
        self._app._file_logger.info(f"[GDWH] Start: {head}")
        try:
            if not self._wait_open_job(env, slog):
                return
            for i, pid in enumerate(ids, 1):
                if self._stop.is_set():
                    break
                label = f"[{i}/{total}]  "
                self._ui(lambda label=label: self._status_lbl.configure(
                    text=f"{label}DELETE …", style="TLabel"))
                # Basis-URL steht im Kopf; pro ID nur der Pfad (bricht sonst um)
                path = gdwh_delete_url(env, gds, pid)[len(base) - 1:]
                self._term(f"\n[{i}/{total}]  DELETE {path}", "head")
                result, job_id = self._delete_one(env, gds, email, pid, slog)
                self._ui(lambda i=i: self._progress.configure(value=i))

                if result == "rejected":    # kein Job angelegt → gefahrlos weiter
                    res["failed"].append(pid)
                    continue
                if result == "no_answer":
                    res["failed"].append(pid)
                    self._term("  Ohne Antwort ist unklar, ob ein Lösch-Job läuft → Liste "
                               "angehalten.\n  Erst im GDWH prüfen bzw. die Abschluss-Mail "
                               "abwarten.", "hint")
                    break
                if not job_id:
                    res["open"].append(pid)
                    self._term("  Antwort ohne Job-ID – Abschluss nicht prüfbar → Liste "
                               "angehalten.\n  Erst nach der Abschluss-Mail weiterlöschen.",
                               "hint")
                    break

                self._app._gdwh_open_jobs[env] = job_id
                outcome = self._await_job(env, job_id, label, slog)
                if outcome == "stopped":
                    res["open"].append(pid)
                    break
                self._app._gdwh_open_jobs.pop(env, None)
                if outcome == "failed":
                    res["job_failed"].append(pid)
                    self._term("  Lösch-Job fehlgeschlagen → Liste angehalten. Vor dem "
                               "nächsten Versuch mit dem Team GDWH klären.", "hint")
                    break
                res["ok"].append(pid)
                if i < total and not self._settle(label):
                    break
        except Exception as exc:
            # z.B. requests-negotiate-sspi fehlt (RuntimeError) – betrifft alle IDs
            self._term(f"\nAbbruch: {exc}", "err")
            slog.exception("Abbruch")
            self._app._file_logger.exception("[GDWH] Abbruch der ID-Listen-Löschung")
        finally:
            self._ui(lambda: self._finish(env, gds, email, ids, res, slog))

    def _finish(self, env: str, gds: str, email: str, ids: List[str],
                res: Dict[str, List[str]], slog: logging.Logger):
        self._running = False
        accepted = set(res["ok"]) | set(res["open"])
        n_failed = len(res["failed"]) + len(res["job_failed"])
        not_sent = len(ids) - len(accepted) - n_failed
        # Angenommene IDs fallen weg → ein neuer Versuch sendet nichts doppelt
        self._ids = [pid for pid in ids if pid not in accepted]

        parts = [f"{len(res['ok'])} gelöscht (Job fertig)"]
        if res["open"]:
            parts.append(f"{len(res['open'])} angenommen, Job nicht abgeschlossen")
        if res["job_failed"]:
            parts.append(f"{len(res['job_failed'])} Job fehlgeschlagen")
        parts.append(f"{len(res['failed'])} DELETE-Fehler")
        if not_sent:
            parts.append(f"{not_sent} nicht gesendet")
        summary = "Fertig: " + ", ".join(parts)
        self._term("\n" + "─" * 78 + f"\n{summary}",
                   "ok" if not self._ids and not res["open"] else "hint")
        open_job = self._app._gdwh_open_jobs.get(env)
        if open_job:
            self._term(f"Job {open_job} läuft im GDWH weiter – ein neuer Start wartet "
                       "zuerst darauf.", "hint")
        if accepted and email:
            self._term(f"Abschluss-Mails vom GDWH gehen an {email}.", "dim")
        if self._ids:
            self._term("Nicht gelöscht (bleiben für einen neuen Versuch geladen):", "hint")
            self._term("\n".join(f"  {pid}" for pid in self._ids))
        slog.info(summary)
        self._app._file_logger.info(f"[GDWH] {env} {gds}: {summary}")

        self._info_lbl.configure(
            text=(f"{len(self._ids)} ID(s) übrig  –  fehlgeschlagen oder nicht gesendet"
                  if self._ids else "alle IDs gesendet"),
            style="Hint.TLabel" if self._ids else "Dim.TLabel")
        self._lock(False)
        self._update_state()
        short = f"Fertig: {len(res['ok'])} gelöscht, {n_failed} Fehler"
        if res["open"]:
            short += f", {len(res['open'])} Job offen"
        if not_sent:
            short += f", {not_sent} nicht gesendet"
        self._status_lbl.configure(text=short, style="TLabel")


class StacHrefListDialog(_ListDeleteDialog):
    """Pop-up «STAC Assets per TXT-Liste löschen»: löscht Assets anhand einer
    TXT-Datei mit Asset-HREFs (eine pro Zeile).

    Ablauf: Nach der Dateiwahl wird jede HREF lokal zerlegt (Host = gewählte
    Umgebung, Collection, Item, Asset) und danach automatisch gegen STAC
    geprüft: Item abrufen, Asset mit identischer HREF vorhanden. Nur geprüfte
    Assets werden gelöscht. Enthält die Liste alle Assets eines Items, wird
    das leere Item mitgelöscht – wie im Monitor-Fenster. Danach bleiben nur
    die nicht gelöschten HREFs geladen."""

    _TITLE      = "STAC  –  Assets per TXT-Liste löschen"
    _ENVS       = ENVIRONMENTS
    _DEL_LABEL  = "Assets löschen …"
    _FILE_TITLE = "TXT-Datei mit Asset-HREFs wählen"
    _FILE_HINT  = "eine Asset-HREF pro Zeile"
    _TERM_INTRO = (
        f"Pro Asset:  DELETE …/collections/{COLLECTION_ID}/items/{{item}}/assets/{{asset}}\n"
        "Vorher wird jede HREF gegen STAC geprüft (Item und Asset vorhanden, HREF identisch).\n"
        "Enthält die Liste alle Assets eines Items, wird das leere Item mitgelöscht.")

    _VERIFY_WORKERS = 6     # parallele Item-Abrufe, wie «Assets prüfen» im Monitor
    _MAX_INVALID_SHOWN = 20

    def __init__(self, app: "KryDeleteApp"):
        self._path: Optional[str] = None
        self._text = ""                                       # Listeninhalt
        self._entries: List[HrefEntry] = []                   # gültig für die Umgebung
        self._ready: Dict[str, List[Tuple[str, str]]] = {}    # geprüft: Item → [(href, key)]
        self._item_totals: Dict[str, int] = {}                # Item → Anzahl Assets in STAC
        self._auth: Optional[Tuple[str, str]] = None
        super().__init__(app)

    def _build_inputs(self, body: ttk.Frame, row: int) -> int:
        ttk.Label(body, text="Credentials:").grid(row=row, **self._LBL_GRID)
        self._cred_lbl = ttk.Label(body, text="", style="Dim.TLabel")
        self._cred_lbl.grid(row=row, column=1, sticky="w")
        return self._build_file_row(body, row + 1, "Asset-HREFs:")

    # ── Zustand ───────────────────────────────────────────────────────────────

    def _on_env_change(self):
        """Neue Umgebung: Credentials laden, Liste neu zerlegen (der Host muss
        zur Umgebung passen) und neu gegen STAC prüfen – eine Prüfung der
        vorherigen Umgebung gilt nicht mehr."""
        env = self._env_var.get()
        try:
            user, password = load_stac_credentials(env)
            self._auth = (user, password)
            self._cred_lbl.configure(text=f"Benutzer {user}  (secrets/stac_credentials.json)",
                                     style="Dim.TLabel")
        except Exception as exc:
            self._auth = None
            self._cred_lbl.configure(text=f"nicht ladbar – {exc}", style="Hint.TLabel")
        self._ready, self._item_totals = {}, {}
        if self._path:
            self._parse(list_all=False)
        super()._on_env_change()
        if self._entries:
            self._start_verify()

    def _update_state(self):
        if self._running:
            return
        env = self._env_var.get()
        if not self._path:
            ready, msg = False, "TXT-Datei mit Asset-HREFs wählen"
        elif not self._entries:
            ready, msg = False, f"keine gültige HREF für {env}"
        elif not self._ready:
            ready, msg = False, "keine löschbare HREF  –  siehe Terminal"
        elif self._auth is None:
            ready, msg = False, f"Credentials für {env} fehlen"
        else:
            n = sum(len(a) for a in self._ready.values())
            ready, msg = True, f"Bereit: {n} Asset(s) in {len(self._ready)} Item(s)  ·  {env}"
        self._set_del_btn(ready)
        self._status_lbl.configure(text=msg, style="TLabel" if ready else "Dim.TLabel")

    # ── Liste laden und prüfen ────────────────────────────────────────────────

    def _load_file(self, path: str):
        try:
            text = read_list_text(path)
        except (OSError, UnicodeError) as exc:
            messagebox.showerror("Datei nicht lesbar", f"{path}\n\n{exc}", parent=self)
            return
        self._path, self._text = path, text
        self._path_lbl.configure(text=Path(path).name, style="TLabel")
        self._ready, self._item_totals = {}, {}
        self._parse(list_all=True)
        self._update_state()
        if self._entries:
            self._start_verify()

    def _parse(self, list_all: bool):
        """Zerlegt die Liste für die gewählte Umgebung und zeigt das Ergebnis
        im Terminal (list_all: zusätzlich alle gültigen HREFs auflisten)."""
        env = self._env_var.get()
        entries, dups, invalid = parse_asset_hrefs(self._text, env)
        self._entries = entries
        n_items = len({iid for _, iid, _ in entries})
        ignored = []
        if dups:
            ignored.append(f"{len(dups)} doppelt")
        if invalid:
            ignored.append(f"{len(invalid)} ungültig")
        info = f"{len(entries)} HREF(s) in {n_items} Item(s) für {env}"
        if ignored:
            info += f"  –  ignoriert: {', '.join(ignored)}"
        self._info_lbl.configure(text=info, style="Hint.TLabel" if ignored or not entries
                                 else "Dim.TLabel")

        self._term(f"\n── HREF-Liste ({env}): {self._path}", "head")
        if list_all and entries:
            self._term("\n".join(f"  {i:>4}  {iid}/{ak}"
                                 for i, (_, iid, ak) in enumerate(entries, 1)))
        if not entries:
            self._term("  keine gültige Asset-HREF für diese Umgebung", "err")
        for line_no, raw, reason in invalid[:self._MAX_INVALID_SHOWN]:
            self._term(f"  Zeile {line_no}: {reason}  –  ignoriert: {raw[:100]}", "err")
        if len(invalid) > self._MAX_INVALID_SHOWN:
            self._term(f"  … und {len(invalid) - self._MAX_INVALID_SHOWN} weitere ungültige "
                       "Zeile(n)", "err")
        if not entries and any("gehört zu" in reason for _, _, reason in invalid):
            self._term("  → Die HREFs gehören zu einer anderen Umgebung: oben die passende "
                       "Umgebung wählen.", "hint")
        for href in dups:
            self._term(f"  doppelt, ignoriert: {href}", "dim")
        self._app._file_logger.info(f"[STAC HREF] Liste {self._path}: {info}")

    def _start_verify(self):
        by_item: Dict[str, List[Tuple[str, str]]] = {}
        for href, iid, ak in self._entries:
            by_item.setdefault(iid, []).append((href, ak))
        self._running = True
        self._stop.clear()
        self._lock(True)
        self._progress.configure(maximum=len(by_item), value=0)
        self._status_lbl.configure(text=f"Prüfe {len(by_item)} Item(s) gegen STAC …",
                                   style="TLabel")
        threading.Thread(target=self._verify_worker,
                         args=(self._env_var.get(), self._auth, by_item),
                         daemon=True).start()

    def _verify_worker(self, env: str, auth: Optional[Tuple[str, str]],
                       by_item: Dict[str, List[Tuple[str, str]]]):
        """Ruft jedes betroffene Item ab (nur lesend) und gleicht die HREFs ab."""
        base = ENVIRONMENTS[env]
        n_hrefs = sum(len(a) for a in by_item.values())
        self._term(f"\n── Prüfung gegen STAC ({env}): {n_hrefs} HREF(s) in "
                   f"{len(by_item)} Item(s) …", "head")

        def fetch(iid: str) -> Tuple[Optional[Dict], str]:
            if self._stop.is_set():
                return None, "nicht geprüft (Stopp)"
            try:
                return get_item_direct(base, auth, iid), ""
            except Exception as exc:
                return None, f"Item nicht abrufbar: {exc}"

        ready:    Dict[str, List[Tuple[str, str]]] = {}
        totals:   Dict[str, int] = {}
        problems: List[Tuple[str, str, str]] = []
        stopped = False
        try:
            results: Dict[str, Tuple[Optional[Dict], str]] = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=self._VERIFY_WORKERS) as pool:
                futures = {pool.submit(fetch, iid): iid for iid in by_item}
                for n, fut in enumerate(concurrent.futures.as_completed(futures), 1):
                    results[futures[fut]] = fut.result()
                    self._ui(lambda n=n: self._progress.configure(value=n))
            stopped = self._stop.is_set()
            for iid, assets in by_item.items():
                item, error = results[iid]
                if error:
                    problems.extend((iid, ak, error) for _, ak in assets)
                    continue
                if item is not None:
                    totals[iid] = len(item.get("assets", {}))
                for href, ak in assets:
                    reason = asset_href_problem(item, href, ak)
                    if reason:
                        problems.append((iid, ak, reason))
                    else:
                        ready.setdefault(iid, []).append((href, ak))
        except Exception as exc:
            # Unerwarteter Fehler: lieber nichts zum Löschen freigeben
            ready, stopped = {}, True
            self._term(f"\nPrüfung abgebrochen: {exc}", "err")
            self._app._file_logger.exception("[STAC HREF] Prüfung abgebrochen")
        finally:
            self._ui(lambda: self._verify_done(env, ready, totals, problems, stopped))

    def _verify_done(self, env: str, ready: Dict[str, List[Tuple[str, str]]],
                     totals: Dict[str, int], problems: List[Tuple[str, str, str]],
                     stopped: bool):
        self._running = False
        if stopped:
            ready = {}
            self._term("Prüfung nicht vollständig – nichts zum Löschen freigegeben. "
                       "Zum Fortfahren die TXT-Datei erneut wählen.", "hint")
        else:
            for iid, ak, reason in problems:
                self._term(f"  ✗ {iid}/{ak}  –  {reason}", "err")
            emptied = [iid for iid, a in ready.items() if len(a) == totals.get(iid)]
            for iid in emptied:
                self._term(f"  Item {iid}: alle {totals[iid]} Asset(s) in der Liste → "
                           "wird nach der Löschung mitgelöscht", "hint")
            n_ok = sum(len(a) for a in ready.values())
            summary = f"Prüfung: {n_ok} Asset(s) in {len(ready)} Item(s) löschbar"
            if emptied:
                summary += f", davon {len(emptied)} Item(s) danach leer → mitgelöscht"
            if problems:
                summary += f"  ·  {len(problems)} HREF(s) nicht löschbar (siehe oben)"
            self._term(summary, "hint" if problems else "ok")
            self._app._file_logger.info(f"[STAC HREF] {env}: {summary}")
        self._ready, self._item_totals = ready, totals
        self._lock(False)
        self._update_state()

    # ── Löschen ───────────────────────────────────────────────────────────────

    def _start(self):
        env    = self._env_var.get()
        ready  = {iid: list(a) for iid, a in self._ready.items()}
        totals = dict(self._item_totals)
        n_assets  = sum(len(a) for a in ready.values())
        n_emptied = sum(1 for iid, a in ready.items() if len(a) == totals.get(iid))
        dlg = ConfirmDialog(self, env, len(ready), n_assets, n_emptied, self._app._dark)
        self.grab_set()  # Grab ging an den Bestätigungsdialog – zurückholen
        if not dlg.result:
            return
        self._running = True
        self._stop.clear()
        self._lock(True)
        self._progress.configure(maximum=n_assets, value=0)
        list_name = Path(self._path).name
        slog = self._app._make_session_logger(
            "STAC", env, "HREF", Path(self._path).stem, datetime.now().strftime("%Y-%m-%d"))
        threading.Thread(target=self._delete_worker,
                         args=(env, self._auth, ready, totals, list_name, slog),
                         daemon=True).start()

    def _delete_item_if_empty(self, base: str, auth: Tuple, env: str, iid: str,
                              slog: logging.Logger) -> bool:
        self._term("  → Item ist leer und wird gelöscht …", "dim")
        code, reason = 0, ""
        try:
            ok, code, reason = delete_item(base, auth, iid)
        except Exception as exc:
            ok, reason = False, f"{type(exc).__name__}: {exc}"
        if ok:
            self._term(f"  ✓ Item gelöscht  (HTTP {code})", "ok")
            slog.info(f"[STAC OK]   Item {env}/{iid}  HTTP {code}")
        else:
            self._term(f"  ✗ Item nicht gelöscht  (HTTP {code})  –  {reason}", "err")
            slog.warning(f"[STAC FAIL] Item {env}/{iid}  HTTP {code}  {reason}")
        return ok

    def _delete_worker(self, env: str, auth: Tuple,
                       ready: Dict[str, List[Tuple[str, str]]], totals: Dict[str, int],
                       list_name: str, slog: logging.Logger):
        base     = ENVIRONMENTS[env]
        n_assets = sum(len(a) for a in ready.values())
        deleted:       List[Tuple[str, str]] = []
        failed:        List[Tuple[str, str]] = []
        items_deleted: List[str] = []
        items_failed:  List[str] = []

        def log_fn(text: str):
            self._term(text.rstrip("\n"), "hint")

        head = (f"DELETE assets  ·  {env}  ·  {n_assets} Asset(s) in {len(ready)} Item(s)  ·  "
                f"Liste: {list_name}")
        self._term("\n" + "═" * 78 + f"\n{head}\n{base}\n" + "═" * 78, "head")
        slog.info(f"[STAC START] {head}")
        self._app._file_logger.info(f"[STAC HREF] Start: {head}")
        done = 0
        try:
            for iid, assets in ready.items():
                if self._stop.is_set():
                    break
                total_in_item = totals.get(iid, 0)
                self._term(f"\nItem {iid}  ({len(assets)} von {total_in_item} Assets)", "head")
                ok_in_item = 0
                for _, ak in assets:
                    if self._stop.is_set():
                        break
                    done += 1
                    self._ui(lambda d=done: self._status_lbl.configure(
                        text=f"Lösche {d} / {n_assets} …", style="TLabel"))
                    code, reason = 0, ""
                    try:
                        ok, code, reason = delete_asset_with_recovery(
                            base, auth, iid, ak, slog, env, log_fn)
                    except Exception as exc:
                        ok, reason = False, f"{type(exc).__name__}: {exc}"
                    if ok:
                        ok_in_item += 1
                        deleted.append((iid, ak))
                        self._term(f"  ✓ {ak}  (HTTP {code})", "ok")
                        slog.info(f"[STAC OK]   {env}/{iid}/{ak}  HTTP {code}")
                    else:
                        failed.append((iid, ak))
                        self._term(f"  ✗ {ak}  (HTTP {code})  –  {reason}", "err")
                        slog.warning(f"[STAC FAIL] {env}/{iid}/{ak}  HTTP {code}  {reason}")
                    self._ui(lambda d=done: self._progress.configure(value=d))
                # Alle Assets des Items gelöscht → leeres Item mitlöschen
                if total_in_item and ok_in_item == total_in_item:
                    (items_deleted if self._delete_item_if_empty(base, auth, env, iid, slog)
                     else items_failed).append(iid)
        except Exception as exc:
            self._term(f"\nAbbruch: {exc}", "err")
            slog.exception("Abbruch")
            self._app._file_logger.exception("[STAC HREF] Abbruch der Listen-Löschung")
        finally:
            self._ui(lambda: self._finish(env, ready, totals, deleted, failed,
                                          items_deleted, items_failed, slog))

    def _finish(self, env: str, ready: Dict[str, List[Tuple[str, str]]],
                totals: Dict[str, int], deleted: List[Tuple[str, str]],
                failed: List[Tuple[str, str]], items_deleted: List[str],
                items_failed: List[str], slog: logging.Logger):
        self._running = False
        gone = set(deleted)
        # Nur nicht gelöschte HREFs bleiben geladen → ein neuer Versuch sendet
        # nichts doppelt. Die Asset-Zahl je Item sinkt um die gelöschten.
        self._entries = [e for e in self._entries if (e[1], e[2]) not in gone]
        self._text    = "\n".join(href for href, _, _ in self._entries)
        self._ready, self._item_totals = {}, {}
        for iid, assets in ready.items():
            rest = [(href, ak) for href, ak in assets if (iid, ak) not in gone]
            if rest:
                self._ready[iid] = rest
                self._item_totals[iid] = totals.get(iid, 0) - (len(assets) - len(rest))

        n_rest   = sum(len(a) for a in self._ready.values())
        not_sent = sum(len(a) for a in ready.values()) - len(deleted) - len(failed)
        parts = [f"{len(deleted)} Asset(s) gelöscht", f"{len(failed)} Fehler"]
        if not_sent:
            parts.append(f"{not_sent} nicht gesendet")
        if items_deleted or items_failed:
            parts.append(f"{len(items_deleted)} leere(s) Item(s) gelöscht")
        summary = "Fertig: " + ", ".join(parts)
        self._term("\n" + "─" * 78 + f"\n{summary}",
                   "ok" if not n_rest and not items_failed else "hint")
        if items_failed:
            self._term("Leer, aber nicht gelöscht (im Monitor-Fenster als leeres Item "
                       "löschen):\n" + "\n".join(f"  {iid}" for iid in items_failed), "hint")
        if deleted:
            self._term("Gelöschte Assets bleiben bis ca. 15 Minuten in Listen sichtbar und "
                       "über ihre HREF downloadbar (Cache/Such-Index/CDN) – die Löschung "
                       "selbst ist erfolgt.", "dim")
        if n_rest:
            self._term("Nicht gelöscht (bleiben für einen neuen Versuch geladen):", "hint")
            self._term("\n".join(f"  {iid}/{ak}" for iid, assets in self._ready.items()
                                 for _, ak in assets))
        slog.info(f"[STAC END] {summary}")
        self._app._file_logger.info(f"[STAC HREF] {env}: {summary}")
        self._app._sync_monitor_after_list_delete(env, deleted, items_deleted)

        self._info_lbl.configure(
            text=(f"{n_rest} HREF(s) übrig  –  fehlgeschlagen oder nicht gesendet"
                  if n_rest else "alle geprüften HREFs gelöscht"),
            style="Hint.TLabel" if n_rest else "Dim.TLabel")
        self._lock(False)
        self._update_state()
        short = f"Fertig: {len(deleted)} OK, {len(failed)} Fehler"
        if not_sent:
            short += f", {not_sent} nicht gesendet"
        self._status_lbl.configure(text=short, style="TLabel")


# ─── Haupt-GUI ────────────────────────────────────────────────────────────────

class KryDeleteApp(tk.Tk):

    _COLS      = ("sel", "area", "status", "typ", "groesse", "geaendert")
    _COL_HEADS = {"sel": "Auswahl", "area": "Area", "status": "Status", "typ": "Typ / Ext.",
                  "groesse": "Grösse", "geaendert": "Geändert"}
    _COL_W     = {"sel": 60, "area": 90, "status": 170, "typ": 90,
                  "groesse": 90, "geaendert": 105}

    _CHK_ON      = "⬤"
    _CHK_OFF     = "◯"
    _CHK_PARTIAL = "◐"

    _CRED_BTN_LABEL        = "Credentials laden"
    _CRED_LOADED_BTN_LABEL = "Credentials geladen"

    _LOAD_BTN_LABEL        = "ITEM-Liste laden"
    _LOAD_BTN_LABEL_RELOAD = "ITEM-Liste aktualisieren"
    _SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    _SHOW_FAULTY_BTN_LABEL   = "Fehlerhafte anzeigen"
    _SHOW_NO_THUMB_BTN_LABEL = "ITEMs ohne Thumbnail"
    _SHOW_ONLY_THUMB_BTN_LABEL = "ITEMs only with Thumbnail"
    _SHOW_ALL_BTN_LABEL      = "Alle Assets wieder anzeigen"
    # Items/Assets mit dieser Zeichenfolge im Namen haben planmässig nie ein
    # Thumbnail (z.B. Übersichts-/Mosaik-Items) – im "ITEMs ohne Thumbnail"-
    # Filter sind sie keine echten Kandidaten und sollen nicht auftauchen.
    _NO_THUMB_EXCLUDE_SUBSTR = "t23595900"

    def __init__(self):
        super().__init__()
        self.title("STAC / GDWH Deleting-Tool  —  ch.swisstopo.spezialbefliegungen")
        # Hauptfenster = Startseite (je Tab zwei Buttons); die Abläufe öffnen
        # eigene Fenster, siehe _build_stac_window / _ListDeleteDialog
        self.minsize(860, 520)

        self._dark: bool = True

        # STAC-Monitor-Fenster: True während einer Löschung (Schliessen
        # gesperrt, TXT-Listen-Button deaktiviert – siehe _set_env_controls_locked)
        self._stac_deleting: bool = False
        self._stac_win_placed: bool = False

        # STAC State
        self._auth: Optional[Tuple] = None
        self._base_url: str = ""
        self._items_preview: List[Dict] = []
        self._items_asset_hrefs: Dict[str, Dict[str, str]] = {}
        self._items_assets: Dict[str, List[str]] = {}
        # Baum-Metadaten: tree_iid → dict mit kind/item_id/asset_key/href/item
        self._nodes: Dict[str, Dict] = {}
        # Auswahl zum Löschen je Asset-Knoten (tree_iid → bool). Default = False
        # (bewusstes Opt-in, anders als beim read-only Monitor-Tool).
        self._checked: Dict[str, bool] = {}
        # Auswahl zum Löschen für Items OHNE Assets (item_id → bool) – solche
        # Items haben keine Asset-Kindknoten, die Checkbox sitzt daher direkt
        # auf der Item-Zeile.
        self._checked_items: Dict[str, bool] = {}
        # Letztes Prüfergebnis je Asset (item_id, asset_key) → Info-Dict mit
        # tag/status_text/size_text/date_text. Überlebt einen Tree-Rebuild
        # (Filterwechsel/Toggle "Nur Fehlerhafte"), da _populate_tree() den
        # Tree bei jedem Aufruf komplett neu aufbaut (siehe _clear_tree()).
        self._asset_status: Dict[Tuple[str, str], Dict] = {}
        # Toggle für "Fehlerhafte anzeigen" (fehlerhafte Assets + leere Items)
        self._show_faulty_only: bool = False
        # Toggle für "ITEMs ohne Thumbnail" (nur bei Auftragstyp RAM sichtbar)
        self._show_no_thumb_only: bool = False
        # Toggle für "ITEMs only with Thumbnail" (Item hat genau 1 Asset,
        # und dieses ist das thumbnail.jpg)
        self._show_only_thumb: bool = False

        # Lade-Spinner im "ITEM-Liste laden"-Button
        self._spinner_job: Optional[str] = None
        self._spinner_idx: int = 0
        # Kippt auf True, sobald zum ersten Mal Items im Tree angezeigt wurden
        # (nicht schon beim reinen Fetch) – danach zeigt der Button dauerhaft
        # die "aktualisieren"-Variante. Reset bei Umgebungswechsel.
        self._items_loaded_once: bool = False

        # GDWH-Lösch-Job je Umgebung, der beim Stopp noch lief (env → Job-ID).
        # Am App-Objekt, damit auch ein neu geöffnetes ID-Listen-Fenster zuerst
        # darauf wartet – nie zwei Lösch-Jobs gleichzeitig.
        self._gdwh_open_jobs: Dict[str, str] = {}

        self._file_logger = self._setup_file_logger()
        self._build_ui()
        self._apply_theme(True)

    # ── File-Logger Setup ─────────────────────────────────────────────────────

    def _setup_file_logger(self) -> logging.Logger:
        log_dir = Path(__file__).parent / "logs"
        log_dir.mkdir(exist_ok=True)
        log_file = log_dir / f"stac_gdwh_delete_{datetime.now().strftime('%Y-%m-%d')}.log"
        logger = logging.getLogger("stac_gdwh_delete_file")
        logger.setLevel(logging.DEBUG)
        if not logger.handlers:
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(logging.Formatter(
                "%(asctime)s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
            logger.addHandler(fh)
        return logger

    def _make_session_logger(self, mode: str, env: str,
                              year: str, area: str, stac_dt: str) -> logging.Logger:
        """Erstellt pro Lösch-Vorgang einen Logger mit beschreibendem Dateinamen.
        Format: LOG_STAC_INT_2024_ALETSCH_2024-08-20.log"""
        def _s(s: str) -> str:
            return re.sub(r"[^\w\-]", "_", s).strip("_") or ""
        dt_short = stac_dt[:10] if stac_dt else ""
        parts    = [p for p in ["LOG", mode, env, year, _s(area), _s(dt_short)] if p]
        log_name = "_".join(parts)
        log_dir  = Path(__file__).parent / "logs"
        log_dir.mkdir(exist_ok=True)
        log_file = log_dir / f"{log_name}.log"
        logger   = logging.getLogger(f"session_{log_name}")
        logger.setLevel(logging.DEBUG)
        if not logger.handlers:
            fh = logging.FileHandler(log_file, encoding="utf-8")
            fh.setFormatter(logging.Formatter(
                "%(asctime)s  %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
            logger.addHandler(fh)
        return logger

    # ── UI aufbauen ───────────────────────────────────────────────────────────

    def _build_ui(self):
        # Header
        self._hdr = tk.Frame(self, height=52)
        self._hdr.pack(fill="x")
        self._hdr.pack_propagate(False)
        self._hdr_lbl = tk.Label(
            self._hdr,
            text="  STAC / GDWH Deleting-Tool  —  ch.swisstopo.spezialbefliegungen",
            font=("Segoe UI", 13, "bold"),
        )
        self._hdr_lbl.pack(side="left", padx=16, pady=10)
        self._theme_btn = tk.Button(
            self._hdr, text="Hell", relief="flat", borderwidth=0,
            font=("Segoe UI", 9), cursor="hand2", padx=10, pady=4,
            command=self._toggle_theme,
        )
        self._theme_btn.pack(side="right", padx=12)

        # Notebook mit 2 Tabs – je zwei Buttons, die Abläufe öffnen eigene Fenster
        self._nb = ttk.Notebook(self)
        self._nb.pack(fill="both", expand=True, padx=12, pady=8)

        # ── Tab 1: STAC ───────────────────────────────────────────────────────
        stac_tab = ttk.Frame(self._nb)
        self._nb.add(stac_tab, text="  STAC  Items & Assets  ")
        self._build_stac_tab(stac_tab)

        # ── Tab 2: GDWH ───────────────────────────────────────────────────────
        gdwh_tab = ttk.Frame(self._nb)
        self._nb.add(gdwh_tab, text="  GDWH  Imports  ")
        self._build_gdwh_tab(gdwh_tab)

        self._nb.select(stac_tab)
        self._build_stac_window()

    # ═══════════════════════════════════════════════════════════════════════════
    # STAC Tab – Startseite und Monitor-Fenster
    # ═══════════════════════════════════════════════════════════════════════════

    def _build_tab_notice(self, parent, headline: str, detail: str):
        """Hinweis oben auf einer Tab-Startseite (blau, siehe Info.TLabel).
        wraplength: bei schmalem Fenster umbrechen statt abschneiden."""
        info = ttk.Frame(parent)
        info.pack(side="top", pady=(28, 0))
        ttk.Label(info, style="Info.TLabel", font=("Segoe UI", 11, "bold"),
                  text=headline, wraplength=800, justify="center").pack()
        ttk.Label(info, style="Info.TLabel", font=("Segoe UI", 10),
                  text=detail, wraplength=800, justify="center").pack(pady=(4, 0))

    def _build_stac_tab(self, parent):
        # Hinweis oben: STAC-Löschung zieht eine GDWH-Löschung nach sich
        self._build_tab_notice(
            parent,
            "⚠  Wird ein Asset aus STAC gelöscht, muss auch das Datenpaket im GDWH "
            "gelöscht werden.",
            "Zugehörige DatapackageID prüfen und den Import im Tab «GDWH Imports» löschen.")

        box = ttk.Frame(parent)
        box.place(relx=0.5, rely=0.4, anchor="center")
        ttk.Button(
            box, text="STAC Assets via Monitor wählen und löschen …",
            style="AmberBold.TButton", padding=(24, 12), cursor="hand2",
            command=self._open_stac_window,
        ).pack(fill="x")
        self._href_btn = ttk.Button(
            box, text="STAC Assets per TXT-Liste löschen …",
            style="AmberBold.TButton", padding=(24, 12), cursor="hand2",
            command=lambda: StacHrefListDialog(self),
        )
        self._href_btn.pack(fill="x", pady=(14, 0))

    def _build_stac_window(self):
        """Fenster «STAC Assets via Monitor wählen und löschen» (Schritte 1–4).
        Wird einmal versteckt aufgebaut; Schliessen blendet es nur aus, damit
        ITEM-Liste, Auswahl und Log beim erneuten Öffnen erhalten bleiben."""
        win = tk.Toplevel(self)
        win.withdraw()
        win.title(f"STAC  –  Assets via Monitor wählen und löschen  —  {COLLECTION_ID}")
        win.minsize(960, 740)
        win.transient(self)
        win.protocol("WM_DELETE_WINDOW", self._close_stac_window)
        self._stac_win = win

        outer = ttk.Frame(win)
        outer.pack(fill="both", expand=True, padx=12, pady=8)

        self._canvas = tk.Canvas(outer, highlightthickness=0)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)

        self._sf = ttk.Frame(self._canvas)
        win_id   = self._canvas.create_window((0, 0), window=self._sf, anchor="nw")
        self._sf.bind("<Configure>",
                      lambda _: self._canvas.configure(
                          scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>",
                          lambda e: self._canvas.itemconfig(win_id, width=e.width))
        # Mausrad scrollt global den Monitor; der Baum (Enter/Leave, siehe
        # _build_step3) und die Terminals der Listen-Pop-ups binden eigene
        self._canvas.bind_all("<MouseWheel>",
                              lambda e: self._canvas.yview_scroll(
                                  -1 * (e.delta // 120), "units"))

        self._build_step1(self._sf)
        self._build_step2(self._sf)
        self._build_actions(self._sf)
        self._build_step3(self._sf)
        self._build_step4(self._sf)

    def _open_stac_window(self):
        win = self._stac_win
        if not self._stac_win_placed:
            # Beim ersten Öffnen leicht versetzt über das Hauptfenster legen,
            # aber vollständig auf dem Bildschirm
            x = min(self.winfo_rootx() + 30, max(0, self.winfo_screenwidth() - 1000))
            y = min(self.winfo_rooty() + 30, max(0, self.winfo_screenheight() - 820))
            win.geometry(f"+{max(0, x)}+{max(0, y)}")
            self._stac_win_placed = True
        win.deiconify()
        win.lift()
        win.focus_set()
        _set_titlebar_dark(win, self._dark)

    def _close_stac_window(self):
        if self._stac_deleting:
            messagebox.showwarning(
                "Löschung läuft",
                "Bitte das Ende der Löschung abwarten – danach lässt sich das "
                "Fenster schliessen.", parent=self._stac_win)
            return
        self._stac_win.withdraw()

    def _sync_monitor_after_list_delete(self, env: str, deleted: List[Tuple[str, str]],
                                        items_deleted: List[str]):
        """Per TXT-Liste gelöschte Assets/Items auch aus einer im Monitor-Fenster
        geladenen ITEM-Liste derselben Umgebung entfernen – sonst stünden sie
        dort weiter zur Auswahl."""
        if env == self._env_var.get() and self._items_preview and (deleted or items_deleted):
            self._remove_deleted_assets(deleted, items_deleted)

    # ═══════════════════════════════════════════════════════════════════════════
    # STAC Monitor-Fenster – Schritte 1–4
    # ═══════════════════════════════════════════════════════════════════════════

    def _build_step1(self, parent):
        sec = ttk.LabelFrame(parent, text="1   Umgebung & Credentials",
                             padding=10, style="Section.TLabelframe")
        sec.pack(fill="x", pady=(0, 6))

        # Aufbau analog zum STAC Monitor:
        # Zeile 1: "Credentials laden" vor der Umgebungswahl – der Lade-Status
        # steckt im Button selbst (Text + Farbe amber/grün), kein separates Label.
        # Zeile 2: "ITEM-Liste laden" direkt darunter + "STAC Browser öffnen".
        # Die URL bleibt hier (anders als im Monitor) sichtbar: im Lösch-Tool
        # soll die Zielumgebung jederzeit auf einen Blick erkennbar sein.
        row1 = ttk.Frame(sec)
        row1.pack(side="top", anchor="w")

        self._cred_btn = ttk.Button(row1, text=self._CRED_BTN_LABEL,
                                     command=self._load_credentials,
                                     style="Amber.TButton")
        self._cred_btn.pack(side="left", padx=(0, 16))

        ttk.Label(row1, text="Umgebung:").pack(side="left", padx=(0, 6))
        self._env_var = tk.StringVar(value="INT")
        self._env_radios: List[ttk.Radiobutton] = []
        for env in ("INT", "PROD"):
            rb = ttk.Radiobutton(row1, text=env, variable=self._env_var, value=env,
                                  command=self._on_env_change)
            rb.pack(side="left", padx=4)
            self._env_radios.append(rb)

        self._url_lbl = ttk.Label(row1, text=ENVIRONMENTS["INT"],
                                   font=("Segoe UI", 8), style="Dim.TLabel")
        self._url_lbl.pack(side="left", padx=(12, 0))

        row2 = ttk.Frame(sec)
        row2.pack(side="top", anchor="w", pady=(6, 0))

        self._load_btn = ttk.Button(
            row2, text=self._LOAD_BTN_LABEL, command=self._load, state="disabled",
            style="AmberBold.TButton")
        self._load_btn.pack(side="left", padx=(0, 6))

        ttk.Button(row2, text="STAC Browser öffnen",
                   command=self._open_stac_browser).pack(side="left")

    def _build_step2(self, parent):
        sec = ttk.LabelFrame(parent, text="2   Auftragstyp, Item & Asset-Filter",
                             padding=10, style="Section.TLabelframe")
        sec.pack(fill="x", pady=(0, 6))
        sec.columnconfigure(1, weight=1)

        ttk.Label(sec, text="Auftragstyp:").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self._auftragstyp_var = tk.StringVar(value=list(AUFTRAGSTYPEN.keys())[0])
        typ_frame = ttk.Frame(sec)
        typ_frame.grid(row=0, column=1, columnspan=3, sticky="w")
        for typ in AUFTRAGSTYPEN:
            ttk.Radiobutton(typ_frame, text=typ, variable=self._auftragstyp_var, value=typ,
                            command=self._on_auftragstyp_change).pack(side="left", padx=(0, 14))

        ttk.Label(sec, text="Jahr:").grid(row=1, column=0, sticky="w",
                                          padx=(0, 8), pady=(6, 0))
        self._year_filter_var = tk.StringVar()
        self._year_filter_var.trace_add("write", lambda *_: self._apply_filters())
        ttk.Entry(sec, textvariable=self._year_filter_var, width=8).grid(
            row=1, column=1, sticky="w", pady=(6, 0))
        ttk.Label(
            sec, text="z.B. 2023  —  Leer = alle Jahre",
            font=("Segoe UI", 8, "italic"), style="Dim.TLabel",
        ).grid(row=1, column=2, sticky="w", pady=(6, 0))

        ttk.Label(sec, text="Area:").grid(row=2, column=0, sticky="w",
                                           padx=(0, 8), pady=(6, 0))
        self._area_filter_var = tk.StringVar()
        self._area_filter_var.trace_add("write", lambda *_: self._apply_filters())
        ttk.Entry(sec, textvariable=self._area_filter_var, width=46).grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=(0, 10), pady=(6, 0))

        ttk.Label(sec, text="Item-ID:").grid(row=3, column=0, sticky="w",
                                              padx=(0, 8), pady=(6, 0))
        self._item_id_var = tk.StringVar(value="")
        self._item_id_var.trace_add("write", lambda *_: self._apply_filters())
        ttk.Entry(sec, textvariable=self._item_id_var, width=46).grid(
            row=3, column=1, columnspan=2, sticky="ew", padx=(0, 10), pady=(6, 0))
        ttk.Label(
            sec, text="Teilstring genügt  —  filtert die geladene Liste  —  Leer = alle Items",
            font=("Segoe UI", 8, "italic"), style="Dim.TLabel",
        ).grid(row=3, column=3, sticky="w", pady=(6, 0))

        ttk.Label(sec, text="Asset-Key:").grid(row=4, column=0, sticky="w",
                                                padx=(0, 8), pady=(6, 0))
        self._asset_filter_var = tk.StringVar()
        self._asset_filter_var.trace_add("write", lambda *_: self._apply_filters())
        ttk.Entry(sec, textvariable=self._asset_filter_var, width=30).grid(
            row=4, column=1, sticky="w", padx=(0, 10), pady=(6, 0))
        ttk.Label(
            sec, text='Teilstring im Key oder Dateinamen, z.B. "nrgb" oder "16bit"  —  Leer = alle Assets',
            font=("Segoe UI", 8, "italic"), style="Dim.TLabel",
        ).grid(row=4, column=2, columnspan=2, sticky="w", pady=(6, 0))

        ttk.Label(sec, text="Dateiendung:").grid(row=5, column=0, sticky="w",
                                                  padx=(0, 8), pady=(6, 0))
        ext_frame = ttk.Frame(sec)
        ext_frame.grid(row=5, column=1, columnspan=3, sticky="w", pady=(6, 0))

        self._ext_vars: List[Tuple[tk.BooleanVar, List[str]]] = []
        for label, exts in EXT_PRESETS:
            var = tk.BooleanVar(value=False)
            var.trace_add("write", lambda *_: self._apply_filters())
            self._ext_vars.append((var, exts))
            ttk.Checkbutton(ext_frame, text=label, variable=var).pack(
                side="left", padx=(0, 10))

    def _build_actions(self, parent):
        # "ITEM-Liste laden" sitzt (analog STAC Monitor) in Abschnitt 1,
        # siehe _build_step1.
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(0, 6))

        self._expand_btn = ttk.Button(
            row, text="Alle aufklappen", command=self._expand_all, state="disabled")
        self._expand_btn.pack(side="left", padx=(0, 4))

        self._collapse_btn = ttk.Button(
            row, text="Alle einklappen", command=self._collapse_all, state="disabled")
        self._collapse_btn.pack(side="left")

    def _build_step3(self, parent):
        sec = ttk.LabelFrame(parent, text="3   Assets auswählen zum Löschen",
                             padding=10, style="Section.TLabelframe")
        sec.pack(fill="x", pady=(0, 6))
        sec.columnconfigure(0, weight=1)

        sel_row = ttk.Frame(sec)
        sel_row.grid(row=0, column=0, sticky="ew", pady=(0, 6))

        self._sel_all_btn = ttk.Button(
            sel_row, text="Alle auswählen",
            command=self._select_all_assets, state="disabled",
        )
        self._sel_all_btn.pack(side="left", padx=(0, 4))

        self._sel_none_btn = ttk.Button(
            sel_row, text="Alle abwählen",
            command=self._deselect_all_assets, state="disabled",
        )
        self._sel_none_btn.pack(side="left", padx=(0, 16))

        ttk.Separator(sel_row, orient="vertical").pack(side="left", fill="y", padx=(0, 16))

        self._check_btn = ttk.Button(
            sel_row, text="Assets prüfen (HEAD)",
            command=self._check_assets, state="disabled",
            style="Amber.TButton",
        )
        self._check_btn.pack(side="left", padx=(0, 4))

        self._show_faulty_btn = ttk.Button(
            sel_row, text=self._SHOW_FAULTY_BTN_LABEL,
            command=self._toggle_faulty_filter, state="disabled",
        )
        self._show_faulty_btn.pack(side="left", padx=(0, 4))

        self._sel_faulty_btn = ttk.Button(
            sel_row, text="Fehlerhafte auswählen",
            command=self._select_faulty_assets, state="disabled",
        )
        self._sel_faulty_btn.pack(side="left", padx=(0, 4))

        self._show_only_thumb_btn = ttk.Button(
            sel_row, text=self._SHOW_ONLY_THUMB_BTN_LABEL,
            command=self._toggle_only_thumb_filter, state="disabled",
        )
        self._show_only_thumb_btn.pack(side="left", padx=(0, 16))

        # Nur bei Auftragstyp RAM relevant (Thumbnail-Pflicht) – wird erst
        # sichtbar gepackt, wenn AUFTRAGSTYPEN[...] == "ram" ist, siehe
        # _update_no_thumb_btn_visibility(). "sel_row" bleibt so kompakt
        # für KRY/Alle, wo dieser Filter keinen Sinn ergibt.
        self._show_no_thumb_btn = ttk.Button(
            sel_row, text=self._SHOW_NO_THUMB_BTN_LABEL,
            command=self._toggle_no_thumb_filter, state="disabled",
        )

        tree_outer = ttk.Frame(sec)
        tree_outer.grid(row=1, column=0, sticky="nsew", pady=(0, 4))
        tree_outer.rowconfigure(0, weight=1)
        tree_outer.columnconfigure(0, weight=1)
        sec.rowconfigure(1, weight=1)

        self._tree = ttk.Treeview(
            tree_outer, columns=self._COLS, show="tree headings",
            selectmode="browse", height=12)

        self._tree.column("#0", width=320, minwidth=200, stretch=False)
        self._tree.heading("#0", text="Item / Asset")
        for col in self._COLS:
            self._tree.column(col, width=self._COL_W[col],
                              minwidth=55, stretch=False, anchor="center")
            self._tree.heading(col, text=self._COL_HEADS[col])

        vsb = ttk.Scrollbar(tree_outer, orient="vertical",   command=self._tree.yview)
        hsb = ttk.Scrollbar(tree_outer, orient="horizontal", command=self._tree.xview)
        self._tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self._tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        self._ctx = tk.Menu(self, tearoff=0)
        self._tree.bind("<Button-3>", self._on_right_click)
        self._tree.bind("<Double-1>", self._on_double_click)
        self._tree.bind("<Button-1>", self._on_tree_click)

        self._tree.bind("<Enter>", lambda _: self._tree.bind_all(
            "<MouseWheel>",
            lambda e: self._tree.yview_scroll(-1 * (e.delta // 120), "units")))
        self._tree.bind("<Leave>", lambda _: self._canvas.bind_all(
            "<MouseWheel>",
            lambda e: self._canvas.yview_scroll(-1 * (e.delta // 120), "units")))

        self._preview_lbl = ttk.Label(
            sec, text="Noch keine Vorschau geladen.",
            font=("Segoe UI", 9, "italic"), style="Dim.TLabel",
        )
        self._preview_lbl.grid(row=2, column=0, sticky="w", pady=(2, 0))

        self._update_no_thumb_btn_visibility()

    def _build_step4(self, parent):
        sec = ttk.LabelFrame(parent, text="4   Löschung ausführen",
                             padding=10, style="Section.TLabelframe")
        sec.pack(fill="both", expand=True, pady=(0, 4))
        sec.columnconfigure(0, weight=1)
        sec.rowconfigure(0, weight=1)

        self._log = scrolledtext.ScrolledText(
            sec, height=10, state="disabled",
            font=("Cascadia Mono", 9), wrap="word",
        )
        self._log.grid(row=0, column=0, sticky="nsew", pady=(0, 8))

        btn_row = ttk.Frame(sec)
        btn_row.grid(row=1, column=0, sticky="ew")

        self._del_btn = tk.Button(
            btn_row, text="Ausgewählte Assets löschen …",
            relief="flat", padx=14, pady=6,
            font=("Segoe UI", 10, "bold"), state="disabled",
            command=self._start_deletion,
        )
        self._del_btn.pack(side="left")

        self._progress = ttk.Progressbar(btn_row, mode="determinate", length=280)
        self._progress.pack(side="left", padx=16)

        self._status_lbl = ttk.Label(btn_row, text="", font=("Segoe UI", 9))
        self._status_lbl.pack(side="left")

    # ═══════════════════════════════════════════════════════════════════════════
    # GDWH Tab – Swagger-Link und Löschen per DatapackageID-Liste
    # ═══════════════════════════════════════════════════════════════════════════

    def _build_gdwh_tab(self, parent):
        # Hinweis oben: SB_DSM_PUNKTWOLKE löscht nur das Team GDWH (ReleaseKey)
        self._build_tab_notice(
            parent,
            "⚠  Datenpakete des GDS «SB_DSM_PUNKTWOLKE» löscht ausschliesslich das Team GDWH.",
            "Zum Löschen die betroffenen DatapackageIDs per E-Mail an den GDWH-Support senden.")

        box = ttk.Frame(parent)
        box.place(relx=0.5, rely=0.4, anchor="center")
        ttk.Button(
            box, text="GDWH-API (Swagger) im Browser öffnen …",
            style="AmberBold.TButton", padding=(24, 12), cursor="hand2",
            command=self._gdwh_open_swagger,
        ).pack(fill="x")
        ttk.Button(
            box, text="delete via DatapackageID-List …",
            style="AmberBold.TButton", padding=(24, 12), cursor="hand2",
            command=lambda: GdwhIdListDialog(self),
        ).pack(fill="x", pady=(14, 0))

    def _gdwh_open_swagger(self):
        """Zeigt den Pflicht-Hinweis zu den GDS-Zuständigkeiten und öffnet die
        Swagger-Seite erst nach Bestätigung mit OK."""
        if not messagebox.askokcancel(
                "GDWH-Imports löschen – bitte beachten", _GDWH_SWAGGER_NOTICE,
                icon="warning", parent=self):
            return
        try:
            opened = webbrowser.open(GDWH_SWAGGER_URL, new=2)
        except Exception as exc:
            self._file_logger.warning(f"[GDWH] Browser-Start fehlgeschlagen: {exc}")
            opened = False
        if opened:
            self._file_logger.info(f"[GDWH] Swagger-Seite geöffnet: {GDWH_SWAGGER_URL}")
            return
        # Kein Browser gefunden: Link für manuelles Öffnen bereitstellen
        self.clipboard_clear()
        self.clipboard_append(GDWH_SWAGGER_URL)
        messagebox.showerror(
            "Browser nicht geöffnet",
            "Der Browser konnte nicht gestartet werden. Der Link wurde in die "
            f"Zwischenablage kopiert:\n\n{GDWH_SWAGGER_URL}",
            parent=self)

    # ═══════════════════════════════════════════════════════════════════════════
    # Theme
    # ═══════════════════════════════════════════════════════════════════════════

    def _toggle_theme(self):
        self._apply_theme(not self._dark)

    def _apply_theme(self, dark: bool):
        self._dark = dark
        T = DARK if dark else LIGHT

        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".",
            background=T["panel"], foreground=T["fg"],
            fieldbackground=T["input"],
            selectbackground=T["sel_bg"], selectforeground=T["sel_fg"],
            bordercolor=T["sep"], lightcolor=T["panel"], darkcolor=T["sep"],
            insertcolor=T["fg"], troughcolor=T["root"],
        )
        s.configure("TFrame",     background=T["panel"])
        s.configure("TLabelframe",
            background=T["panel"], bordercolor=T["sep"])
        s.configure("TLabelframe.Label",
            background=T["panel"], foreground=T["fg"],
            font=("Segoe UI", 9, "bold"))
        s.configure("Section.TLabelframe",
            background=T["panel"], bordercolor=T["sep"])
        s.configure("Section.TLabelframe.Label",
            background=T["panel"], foreground=T["accent"],
            font=("Segoe UI", 10, "bold"))
        s.configure("TLabel",     background=T["panel"], foreground=T["fg"])
        s.configure("Dim.TLabel", background=T["panel"], foreground=T["fg_dim"])
        s.configure("Hint.TLabel", background=T["panel"], foreground=T["hint"])
        # Blaue Hinweise oben auf den Tab-Startseiten (_build_tab_notice)
        s.configure("Info.TLabel", background=T["panel"], foreground=T["accent"])
        s.configure("TButton",
            background=T["btn"], foreground=T["fg"],
            bordercolor=T["sep"], relief="flat",
            padding=(8, 4), focuscolor=T["panel"],
        )
        # WICHTIG: s.map() ERSETZT die komplette State-Map einer Option, statt
        # sie mit der Theme-Vorgabe zu kombinieren – ohne einen expliziten
        # "disabled"-Eintrag hier geht die eingebaute Clam-Abdunklung für
        # deaktivierte Buttons verloren. Sie sähen dann optisch identisch zu
        # aktiven Buttons aus (nur ohne Hover-Reaktion beim Drüberfahren),
        # was wie ein Darstellungsfehler wirkt statt wie "gerade nicht klickbar".
        s.map("TButton",
            background=[("disabled", T["btn"]), ("active", T["btn_hover"]),
                       ("pressed", T["sep"])],
            foreground=[("disabled", T["fg_dim"]), ("active", T["fg"])],
            relief=[("pressed", "flat")],
        )
        s.configure("Amber.TButton",
            background=T["btn"], foreground=T["hint"],
            bordercolor=T["sep"], relief="flat",
            padding=(8, 4), focuscolor=T["panel"],
        )
        s.map("Amber.TButton",
            background=[("disabled", T["btn"]), ("active", T["btn_hover"]),
                       ("pressed", T["sep"])],
            foreground=[("disabled", T["fg_dim"]), ("active", T["hint"])],
            relief=[("pressed", "flat")],
        )
        # Wie Amber, aber auch im Zustand "disabled" amber statt abgedunkelt:
        # für "Imports laden" ohne GDS-Key und "Imports werden geladen" – der
        # Button ist dann gesperrt, der Text soll trotzdem amber bleiben.
        s.configure("AmberLocked.TButton",
            background=T["btn"], foreground=T["hint"],
            bordercolor=T["sep"], relief="flat",
            padding=(8, 4), focuscolor=T["panel"],
        )
        s.map("AmberLocked.TButton",
            background=[("disabled", T["btn"])],
            foreground=[("disabled", T["hint"])],
        )
        s.configure("AmberBold.TButton",
            background=T["btn"], foreground=T["hint"],
            bordercolor=T["sep"], relief="flat",
            padding=(8, 4), focuscolor=T["panel"],
            font=("Segoe UI", 10, "bold"),
        )
        s.map("AmberBold.TButton",
            background=[("disabled", T["btn"]), ("active", T["btn_hover"]),
                       ("pressed", T["sep"])],
            foreground=[("disabled", T["fg_dim"]), ("active", T["hint"])],
            relief=[("pressed", "flat")],
        )
        s.configure("Green.TButton",
            background=T["btn"], foreground=T["ok"],
            bordercolor=T["sep"], relief="flat",
            padding=(8, 4), focuscolor=T["panel"],
        )
        s.map("Green.TButton",
            background=[("disabled", T["btn"]), ("active", T["btn_hover"]),
                       ("pressed", T["sep"])],
            foreground=[("disabled", T["fg_dim"]), ("active", T["ok"])],
            relief=[("pressed", "flat")],
        )
        s.configure("TRadiobutton",
            background=T["panel"], foreground=T["fg"], focuscolor=T["panel"])
        s.map("TRadiobutton",
            background=[("active", T["panel"])], foreground=[("active", T["fg"])])
        s.configure("TCheckbutton",
            background=T["panel"], foreground=T["fg"], focuscolor=T["panel"])
        s.map("TCheckbutton",
            background=[("active", T["panel"])], foreground=[("active", T["fg"])])
        s.configure("TEntry",
            fieldbackground=T["input"], foreground=T["fg"],
            bordercolor=T["sep"], insertcolor=T["fg"],
            selectbackground=T["sel_bg"], selectforeground=T["sel_fg"],
        )
        s.configure("TCombobox",
            fieldbackground=T["input"], foreground=T["fg"],
            background=T["input"], bordercolor=T["sep"], arrowcolor=T["fg"],
            selectbackground=T["sel_bg"], selectforeground=T["sel_fg"],
        )
        # "readonly" (State der GDS-Key-Auswahl) übersteuert sonst die obige
        # fieldbackground mit der hellen Theme-Vorgabe – muss pro State
        # gemappt werden, sonst bleibt das Feld im Dark Mode zu hell.
        s.map("TCombobox",
            fieldbackground=[("readonly", T["input"]), ("disabled", T["input"])],
            foreground=[("readonly", T["fg"])],
            selectbackground=[("readonly", T["sel_bg"])],
            selectforeground=[("readonly", T["sel_fg"])],
        )
        self.option_add("*TCombobox*Listbox.background", T["input"])
        self.option_add("*TCombobox*Listbox.foreground", T["fg"])
        self.option_add("*TCombobox*Listbox.selectBackground", T["sel_bg"])
        self.option_add("*TCombobox*Listbox.selectForeground", T["sel_fg"])
        s.configure("Vertical.TScrollbar",
            background=T["btn"], troughcolor=T["root"],
            bordercolor=T["sep"], arrowcolor=T["fg"],
        )
        s.configure("Horizontal.TScrollbar",
            background=T["btn"], troughcolor=T["root"],
            bordercolor=T["sep"], arrowcolor=T["fg"],
        )
        s.configure("Treeview",
            background=T["list"], foreground=T["fg"],
            fieldbackground=T["list"], rowheight=22, bordercolor=T["sep"])
        s.configure("Treeview.Heading",
            background=T["btn"], foreground=T["fg"],
            relief="flat", padding=(4, 4))
        s.map("Treeview",
            background=[("selected", T["sel_bg"])],
            foreground=[("selected", T["sel_fg"])])
        s.map("Treeview.Heading",
            background=[("active", T["btn_hover"])])
        s.configure("TSeparator", background=T["sep"])
        s.configure("TProgressbar",
            background=T["accent"], troughcolor=T["root"], bordercolor=T["sep"])
        s.configure("TNotebook",
            background=T["root"], bordercolor=T["sep"],
            tabmargins=[2, 4, 0, 0])
        s.configure("TNotebook.Tab",
            background=T["btn"], foreground=T["fg_dim"],
            padding=[10, 3],          # klein: nicht-aktiver Tab
            focuscolor=T["panel"])
        s.map("TNotebook.Tab",
            background=[("selected", T["sel_bg"]), ("active", T["btn_hover"])],
            foreground=[("selected", T["sel_fg"]),  ("active", T["fg"])],
            padding=[("selected", [16, 7])],   # grösser: aktiver Tab
        )

        self.configure(bg=T["root"])
        self._stac_win.configure(bg=T["root"])
        self._canvas.configure(bg=T["panel"], highlightbackground=T["sep"])
        self._hdr.configure(bg=T["hdr_bg"])
        self._hdr_lbl.configure(bg=T["hdr_bg"], fg=T["hdr_fg"])
        self._theme_btn.configure(
            bg=T["hdr_bg"], fg=T["hdr_fg"],
            activebackground=T["btn"], activeforeground=T["fg"],
            text="Hell" if dark else "Dark",
        )
        self._log.configure(bg=T["log_bg"], fg=T["log_fg"],
                             insertbackground=T["log_fg"])

        # STAC Asset-Tree
        self._tree.tag_configure("item", foreground=T["chk_item"], font=("Segoe UI", 9, "bold"))
        self._tree.tag_configure("item_selected", foreground=T["hint"], font=("Segoe UI", 9, "bold"))
        self._tree.tag_configure("item_empty", foreground=T["err"], font=("Segoe UI", 9, "italic"))
        self._tree.tag_configure("item_empty_selected", foreground=T["hint"], font=("Segoe UI", 9, "bold"))
        self._tree.tag_configure("asset_ok",   foreground=T["ok"])
        self._tree.tag_configure("asset_err",  foreground=T["err"])
        self._tree.tag_configure("asset_warn", foreground=T["hint"])
        self._tree.tag_configure("asset_dim",  foreground=T["fg_dim"])
        # Amber-Auswahlmarkierung: gilt nur, solange kein echtes Prüfergebnis
        # (asset_ok/err/warn) vorliegt – siehe _effective_asset_tag().
        self._tree.tag_configure("asset_selected", foreground=T["hint"])
        # Zusatz-Tag (kombiniert mit obigen, setzt nur die Schrift): macht eine
        # Auswahl auch dann sichtbar, wenn die Zeile bereits eine Statusfarbe
        # trägt (rot/orange) und die Glyphe ◯→⬤ allein zu unauffällig wäre.
        self._tree.tag_configure("checked_asset", font=("Segoe UI", 9, "bold"))

        # STAC Lösch-Button
        if str(self._del_btn["state"]) == "disabled":
            self._del_btn.configure(
                bg=T["btn"], fg=T["fg_dim"],
                activebackground=T["btn_hover"], activeforeground=T["fg"])
        else:
            self._del_btn.configure(
                bg=T["err"], fg="#ffffff",
                activebackground="#b71c1c" if dark else "#c62828",
                activeforeground="#ffffff")

        self._set_titlebar_dark(dark)

    def _set_titlebar_dark(self, dark: bool):
        _set_titlebar_dark(self, dark)
        # Verstecktes Monitor-Fenster erst beim Öffnen (_open_stac_window) –
        # _set_titlebar_dark fragt sonst bis zum Einblenden alle 50 ms nach
        if self._stac_win.winfo_viewable():
            _set_titlebar_dark(self._stac_win, dark)

    # ═══════════════════════════════════════════════════════════════════════════
    # STAC – Event Handler
    # ═══════════════════════════════════════════════════════════════════════════

    def _on_env_change(self):
        # Sicherheitskritisch: eine bereits geladene Item/Asset-Liste stammt aus
        # der VORHER gewählten Umgebung. Sie muss beim Umgebungswechsel sofort
        # verworfen werden – sonst könnte eine noch angehakte Auswahl aus INT
        # nach dem Wechsel auf PROD (oder umgekehrt) gelöscht werden, weil
        # Löschungen stets gegen die AKTUELL gewählte Umgebung laufen.
        env = self._env_var.get()
        self._url_lbl.configure(text=ENVIRONMENTS[env])
        self._auth = None
        self._cred_btn.configure(text=self._CRED_BTN_LABEL, style="Amber.TButton")
        # Neue Umgebung = noch nichts geladen: Button-Text auf Ausgangstext
        # zurücksetzen, sonst würde fälschlich "aktualisieren" stehen.
        self._items_loaded_once = False
        self._load_btn.configure(text=self._LOAD_BTN_LABEL, state="disabled",
                                 style="AmberBold.TButton")
        self._clear_tree()
        self._clear_state()
        self._preview_lbl.configure(text="Noch keine Vorschau geladen.")
        self._del_btn.config(text="Ausgewählte Assets löschen …", state="disabled")
        self._apply_theme(self._dark)

    def _on_auftragstyp_change(self):
        # Auftragstyp ist ein reiner Client-Filter auf der bereits geladenen
        # Liste – er darf das Item-ID-Suchfeld (Server-Filter beim Laden)
        # nicht mehr überschreiben, sonst werden andere Auftragstypen nie
        # geladen und bleiben nach dem Wechsel leer.
        self._update_no_thumb_btn_visibility()
        self._apply_filters()

    def _update_no_thumb_btn_visibility(self):
        """'ITEMs ohne Thumbnail' ergibt nur bei RAM (Thumbnail-Pflicht) Sinn –
        Button nur dort einblenden. Beim Wegschalten von RAM wird ein aktiver
        Filter automatisch zurückgesetzt (sonst bliebe die Auswahl unsichtbar
        aktiv hängen)."""
        # winfo_manager() statt winfo_ismapped(): Letzteres hängt zusätzlich
        # davon ab, ob das Fenster gerade tatsächlich auf dem Bildschirm
        # sichtbar ist (z.B. False direkt nach dem Bauen, vor dem ersten
        # Map-Event) – winfo_manager() spiegelt zuverlässig nur den reinen
        # Pack-Zustand des Widgets.
        is_ram = AUFTRAGSTYPEN.get(self._auftragstyp_var.get(), "") == "ram"
        if is_ram:
            if self._show_no_thumb_btn.winfo_manager() != "pack":
                self._show_no_thumb_btn.pack(side="left")
        else:
            if self._show_no_thumb_btn.winfo_manager() == "pack":
                self._show_no_thumb_btn.pack_forget()
            if self._show_no_thumb_only:
                self._show_no_thumb_only = False
                self._show_no_thumb_btn.config(text=self._SHOW_NO_THUMB_BTN_LABEL)

    def _load_credentials(self):
        env = self._env_var.get()
        try:
            username, password = load_stac_credentials(env)
            self._auth     = (username, password)
            self._base_url = ENVIRONMENTS[env]
            self._cred_btn.configure(text=self._CRED_LOADED_BTN_LABEL, style="Green.TButton")
            self._load_btn.config(state="normal")
            self._log_write(f"[STAC Credentials] {env} – Benutzer: {username}\n")
        except Exception as exc:
            self._cred_btn.configure(text=self._CRED_BTN_LABEL, style="Amber.TButton")
            self._log_write(f"[STAC Credentials] FEHLER ({env}): {exc}\n")
            messagebox.showerror("Credentials-Fehler", str(exc), parent=self._stac_win)

    def _load(self):
        self._load_btn.configure(style="TButton")
        self._set_busy(True)
        self._del_btn.config(state="disabled")
        self._apply_theme(self._dark)
        self._clear_tree()
        self._preview_lbl.configure(text="Lade …")
        self._clear_state()
        threading.Thread(target=self._load_worker, daemon=True).start()

    # ── STAC Worker-Thread ────────────────────────────────────────────────────

    def _load_worker(self):
        # "Item-Liste laden" holt IMMER die komplette Collection. Auftragstyp,
        # Jahr, Item-ID, Asset-Key und Dateiendung sind reine Client-Filter,
        # die erst danach in _apply_filters() auf diese vollständige Liste
        # angewendet werden – so filtern Änderungen an diesen Feldern sofort
        # die bereits geladene Liste, statt eine neue (Teil-)Ladung zu verlangen.
        try:
            self._log_write("[Abruf] Hole alle Items der Collection …\n")
            all_items = get_collection_items(self._base_url, self._auth, self._log_write)
            self._log_write(f"[Abruf] {len(all_items)} Items total.\n")
            if not all_items:
                self.after(0, lambda: self._preview_lbl.configure(
                    text="Keine Items gefunden."))
                return

            hrefs_map: Dict[str, Dict[str, str]] = {}
            full_items: List[Dict] = []
            for i, item in enumerate(all_items, 1):
                iid    = item["id"]
                assets = item.get("assets", {})
                if not assets:
                    full = get_item_direct(self._base_url, self._auth, iid)
                    if full is not None:
                        item   = full
                        assets = item.get("assets", {})
                hrefs_map[iid] = {k: v.get("href", "") for k, v in assets.items()}
                full_items.append(item)
                self._log_write(
                    f"  [{i}/{len(all_items)}] {iid}: {len(hrefs_map[iid])} Asset(s)\n")
            self._items_preview     = full_items
            self._items_asset_hrefs = hrefs_map
            self.after(0, self._apply_filters)
        except Exception as exc:
            self._log_write(f"[FEHLER] {exc}\n")
            self.after(0, lambda msg=str(exc): messagebox.showerror(
                "Fehler", msg, parent=self._stac_win))
        finally:
            self.after(0, lambda: self._set_busy(False))

    # ── STAC Filterung ────────────────────────────────────────────────────────

    def _get_active_extensions(self) -> List[str]:
        result = []
        for var, exts in self._ext_vars:
            if var.get():
                result.extend(exts)
        return result

    def _item_has_thumbnail(self, iid: str) -> bool:
        """Prüft anhand der ROHEN (ungefilterten) Assets, ob ein Item ein
        thumbnail.jpg besitzt – unabhängig von Asset-Key-/Extension-Filtern."""
        for key, href in self._items_asset_hrefs.get(iid, {}).items():
            key_l = key.lower()
            if "thumbnail" in key_l or (href and href.lower().endswith("thumbnail.jpg")):
                return True
        return False

    def _item_only_thumbnail(self, iid: str) -> bool:
        """Prüft anhand der ROHEN (ungefilterten) Assets, ob ein Item GENAU
        1 Asset besitzt und dieses ein thumbnail.jpg ist – solche Items
        bestehen praktisch nur aus dem Thumbnail, ohne echte Nutzdaten."""
        hrefs = self._items_asset_hrefs.get(iid, {})
        if len(hrefs) != 1:
            return False
        (key, href), = hrefs.items()
        key_l = key.lower()
        return "thumbnail" in key_l or (href and href.lower().endswith("thumbnail.jpg"))

    def _no_thumb_excluded(self, iid: str) -> bool:
        """True, wenn Item-ID oder eines seiner Asset-Keys
        _NO_THUMB_EXCLUDE_SUBSTR enthält – solche Items haben planmässig nie
        ein Thumbnail und sollen im 'ITEMs ohne Thumbnail'-Filter deshalb
        NICHT als (vermeintliche) Kandidaten auftauchen."""
        needle = self._NO_THUMB_EXCLUDE_SUBSTR
        if needle in iid.lower():
            return True
        return any(needle in ak.lower()
                   for ak in self._items_asset_hrefs.get(iid, {}))

    def _apply_filters(self):
        if not self._items_asset_hrefs:
            return
        id_filter   = self._item_id_var.get().strip().lower()
        typ_filter  = AUFTRAGSTYPEN.get(self._auftragstyp_var.get(), "").strip().lower()
        year_filter = self._year_filter_var.get().strip()
        area_filter = self._area_filter_var.get().strip()
        key_filter  = self._asset_filter_var.get().strip().lower()
        extensions  = self._get_active_extensions()
        assets_map: Dict[str, List[str]] = {}
        for iid, key_href in self._items_asset_hrefs.items():
            keys = []
            for k, href in key_href.items():
                href_l, k_l = href.lower(), k.lower()
                # Treffer im Asset-Key oder im Dateinamen aus der href
                if key_filter and key_filter not in k_l \
                        and key_filter not in href_l.rsplit("/", 1)[-1]:
                    continue
                if extensions:
                    if not any(href_l.endswith(e) or k_l.endswith(e) for e in extensions):
                        continue
                if self._show_faulty_only:
                    tag = self._asset_status.get((iid, k), {}).get("tag", "asset_dim")
                    if tag not in ("asset_err", "asset_warn"):
                        continue
                keys.append(k)
            assets_map[iid] = keys
        self._items_assets = assets_map
        items = self._items_preview
        if id_filter:
            items = [it for it in items if id_filter in it["id"].lower()]
        if typ_filter:
            items = [it for it in items if typ_filter in it["id"].lower()]
        if year_filter:
            items = [it for it in items if stac_item_year(it) == year_filter]
        if area_filter:
            items = [it for it in items
                     if area_filter.lower() in stac_item_area(it).lower()]
        if self._show_no_thumb_only:
            items = [it for it in items
                     if not self._item_has_thumbnail(it["id"])
                     and not self._no_thumb_excluded(it["id"])]
        if self._show_only_thumb:
            items = [it for it in items if self._item_only_thumbnail(it["id"])]
        self._populate_tree(items, assets_map)

    # ── STAC Asset-Tree ───────────────────────────────────────────────────────

    def _clear_tree(self):
        self._tree.delete(*self._tree.get_children())
        self._nodes.clear()
        self._checked.clear()
        self._checked_items.clear()

    def _is_checked(self, asset_nid: str) -> bool:
        return self._checked.get(asset_nid, False)

    def _chk_glyph(self, asset_nid: str) -> str:
        return self._CHK_ON if self._is_checked(asset_nid) else self._CHK_OFF

    def _effective_asset_tag(self, asset_nid: str) -> str:
        """Zeilen-Tag für eine Asset-Zeile: ein echtes Prüfergebnis
        (asset_ok/err/warn) hat immer Vorrang vor der reinen
        Amber-Auswahlmarkierung – sonst ginge die Information verloren,
        ob ein ausgewähltes Asset z.B. fehlgeschlagen ist."""
        status_tag = self._nodes.get(asset_nid, {}).get("status_tag", "asset_dim")
        if status_tag != "asset_dim":
            return status_tag
        return "asset_selected" if self._is_checked(asset_nid) else "asset_dim"

    def _asset_row_tags(self, asset_nid: str) -> Tuple[str, ...]:
        """Tag-Liste für eine Asset-Zeile. Bei einem Prüfergebnis (rot/orange)
        überdeckt dessen Farbe die Amber-Auswahlmarkierung (siehe
        _effective_asset_tag) – ohne weiteres Signal wäre eine Auswahl auf
        einer bereits fehlerhaft eingefärbten Zeile optisch nicht erkennbar
        (nur die kleine Kreis-Glyphe ändert sich). Deshalb zusätzlich fett,
        wenn ausgewählt – unabhängig von der Statusfarbe sichtbar."""
        tags = [self._effective_asset_tag(asset_nid)]
        if self._is_checked(asset_nid):
            tags.append("checked_asset")
        return tuple(tags)

    def _refresh_asset_row(self, asset_nid: str):
        if not self._tree.exists(asset_nid):
            return
        vals = list(self._tree.item(asset_nid, "values"))
        vals[0] = self._chk_glyph(asset_nid)
        self._tree.item(asset_nid, values=vals, tags=self._asset_row_tags(asset_nid))

    def _item_asset_nids(self, item_id: str) -> List[str]:
        return [nid for nid, d in self._nodes.items()
                if d["kind"] == "asset" and d["item_id"] == item_id]

    def _item_check_glyph(self, asset_nids: List[str]) -> str:
        if not asset_nids:
            return self._CHK_OFF
        states = [self._is_checked(n) for n in asset_nids]
        if all(states):
            return self._CHK_ON
        if not any(states):
            return self._CHK_OFF
        return self._CHK_PARTIAL

    def _refresh_item_glyph(self, item_id: str):
        item_nid = f"item::{item_id}"
        if not self._tree.exists(item_nid):
            return
        d = self._nodes.get(item_nid, {})
        if d.get("is_empty"):
            # Item ohne Assets: Checkbox hängt direkt am _checked_items-Flag,
            # nicht an Kind-Assets (es gibt keine).
            checked = self._checked_items.get(item_id, False)
            glyph = self._CHK_ON if checked else self._CHK_OFF
            tag   = "item_empty_selected" if checked else "item_empty"
        else:
            glyph = self._item_check_glyph(self._item_asset_nids(item_id))
            # Gruppenzeile wird nur bei VOLLSTÄNDIGER Auswahl amber – bei
            # Teilauswahl (◐) bleibt sie in der normalen "item"-Darstellung,
            # es gibt keinen dritten "amber-halb"-Zustand.
            tag = "item_selected" if glyph == self._CHK_ON else "item"
        vals = list(self._tree.item(item_nid, "values"))
        vals[0] = glyph
        self._tree.item(item_nid, values=vals, tags=(tag,))

    def _on_tree_click(self, event):
        if self._tree.identify_region(event.x, event.y) != "cell":
            return
        if self._tree.identify_column(event.x) != "#1":  # "sel"-Spalte
            return
        row = self._tree.identify_row(event.y)
        d = self._nodes.get(row)
        if not d:
            return

        if d["kind"] == "asset":
            self._checked[row] = not self._is_checked(row)
            self._refresh_asset_row(row)
            self._refresh_item_glyph(d["item_id"])
        elif d.get("is_empty"):  # Item ohne Assets: eigene Checkbox
            iid = d["item_id"]
            self._checked_items[iid] = not self._checked_items.get(iid, False)
            self._refresh_item_glyph(iid)
        else:  # item: alle zugehörigen Assets gemeinsam (de)selektieren
            asset_nids = self._item_asset_nids(d["item_id"])
            new_state  = self._item_check_glyph(asset_nids) != self._CHK_ON
            for nid in asset_nids:
                self._checked[nid] = new_state
                self._refresh_asset_row(nid)
            self._refresh_item_glyph(d["item_id"])
        self._update_preview_label()
        return "break"

    def _populate_tree(self, items: List[Dict],
                        assets_map: Dict[str, List[str]]):
        self._clear_tree()
        any_visible = False

        # Alle gefilterten Items anzeigen, auch OHNE Assets – solche leeren
        # Items sollen im Baum auffindbar und direkt löschbar sein, statt
        # unsichtbar zu verschwinden. Sortiert nach Aufnahmedatum (neueste zuerst).
        visible = list(items)
        visible.sort(key=stac_item_acq_date, reverse=True)
        _pfx = COLLECTION_ID + "_"

        for item in visible:
            iid        = item["id"]
            asset_keys = assets_map.get(iid, [])
            # "leer" bedeutet: das Item hat ÜBERHAUPT keine Assets (roh, vor
            # Key/Extension/Fault-Filter) – nicht bloss, dass unter dem
            # aktuellen Filter kein Asset matcht. Nur echte Leer-Items
            # bekommen die Item-Lösch-Checkbox; Items, deren Assets nur der
            # Filter ausblendet, werden ganz übersprungen (wie zuvor).
            is_empty = not self._items_asset_hrefs.get(iid)
            if not asset_keys and not is_empty:
                continue
            any_visible = True

            area = stac_item_area(item)
            acq  = stac_item_acq_date(item)
            display = iid[len(_pfx):] if iid.startswith(_pfx) else iid
            meta  = "  ".join(p for p in [area, acq] if p)
            label = display + (f"   [{meta}]" if meta else "")

            asset_node_ids = [f"asset::{iid}::{ak}" for ak in asset_keys]
            node_id = f"item::{iid}"
            self._nodes[node_id] = {
                "kind": "item", "item_id": iid, "item": item, "is_empty": is_empty}
            if is_empty:
                checked = self._checked_items.get(iid, False)
                glyph = self._CHK_ON if checked else self._CHK_OFF
                tag   = "item_empty_selected" if checked else "item_empty"
                groesse_txt = "0 Assets (leer)"
            else:
                glyph = self._item_check_glyph(asset_node_ids)
                tag   = "item_selected" if glyph == self._CHK_ON else "item"
                groesse_txt = f"{len(asset_keys)} Assets"
            self._tree.insert("", "end", iid=node_id, text=f"  {label}",
                              values=(glyph, area, "", "", groesse_txt, ""),
                              tags=(tag,), open=True)

            assets_dict = item.get("assets", {})
            for ak in asset_keys:
                aval   = assets_dict.get(ak, {})
                href   = self._items_asset_hrefs.get(iid, {}).get(ak, "")
                a_area = asset_area(aval) or area
                ext    = Path(href).suffix if href else ""
                atype  = aval.get("type", "")

                anid = f"asset::{iid}::{ak}"
                info = self._asset_status.get((iid, ak), {})
                status_tag = info.get("tag", "asset_dim")
                self._tree.insert(node_id, "end", iid=anid, text=f"        {ak}",
                                  values=(self._chk_glyph(anid), a_area,
                                          info.get("status_text", ""),
                                          ext or atype[:22],
                                          info.get("size_text", ""),
                                          info.get("date_text", "")),
                                  tags=(status_tag,))
                self._nodes[anid] = {
                    "kind": "asset", "item_id": iid, "asset_key": ak,
                    "href": href, "item": item, "status_tag": status_tag,
                }

        if not any_visible:
            if self._show_faulty_only and self._show_no_thumb_only:
                text = "Keine fehlerhaften/leeren Items ohne Thumbnail nach aktuellem Filter."
            elif self._show_faulty_only:
                text = "Keine fehlerhaften Assets/leeren Items nach aktuellem Filter."
            elif self._show_no_thumb_only:
                text = "Keine Items ohne Thumbnail nach aktuellem Filter."
            elif self._show_only_thumb:
                text = "Keine Items nur mit Thumbnail nach aktuellem Filter."
            else:
                text = "Keine Assets nach aktuellem Filter."
            self._preview_lbl.configure(text=text)
        else:
            self._items_loaded_once = True

        self._enable_search_btns()
        st = "normal" if any_visible else "disabled"
        self._sel_all_btn.config(state=st)
        self._sel_none_btn.config(state=st)
        self._check_btn.config(state=st)
        self._expand_btn.config(state=st)
        self._collapse_btn.config(state=st)
        # Leere Items gelten als "fehlerhaft" (siehe _select_faulty_assets/
        # "Fehlerhafte anzeigen") und sind ohne HEAD-Prüfung bereits
        # bekannt – Button also auch ohne Fehlertreffer aus "Assets prüfen"
        # freischalten, sobald es welche gibt (sonst bliebe er bei einer
        # reinen Leer-Item-Situation dauerhaft grau).
        self._sel_faulty_btn.config(
            state="normal" if self._has_faulty_or_empty() else "disabled")
        # Unabhängig von der aktuellen Filter-Trefferzahl klickbar halten,
        # solange überhaupt Daten geladen sind – sonst könnten sich diese
        # Buttons im aktiven Toggle-Zustand selbst aussperren, falls der
        # gefilterte Blick gerade leer ist (z.B. keine Fehler gefunden).
        has_data = bool(self._items_preview)
        self._show_faulty_btn.config(state="normal" if has_data else "disabled")
        self._show_no_thumb_btn.config(state="normal" if has_data else "disabled")
        self._show_only_thumb_btn.config(state="normal" if has_data else "disabled")
        self._update_preview_label()
        self._apply_theme(self._dark)

    def _has_faulty_or_empty(self) -> bool:
        """True, sobald es unter den GELADENEN (nicht nur sichtbaren) Daten
        entweder ein Asset mit Fehlerstatus (aus 'Assets prüfen') oder ein
        Item ganz ohne Assets gibt."""
        has_faulty = any(info.get("tag") in ("asset_err", "asset_warn")
                         for info in self._asset_status.values())
        has_empty  = any(not hrefs for hrefs in self._items_asset_hrefs.values())
        return has_faulty or has_empty

    def _expand_all(self):
        for node in self._tree.get_children():
            self._tree.item(node, open=True)

    def _collapse_all(self):
        for node in self._tree.get_children():
            self._tree.item(node, open=False)

    # ── STAC Asset-Prüfung ────────────────────────────────────────────────────

    def _check_assets(self):
        tasks = [
            (nid, d["item_id"], d["asset_key"], d["href"])
            for nid, d in self._nodes.items()
            if d["kind"] == "asset" and d.get("href")
        ]
        if not tasks:
            self._log_write("[Prüfung] Keine Assets zum Prüfen.\n")
            return
        self._check_btn.config(state="disabled", style="Green.TButton")
        self._sel_faulty_btn.config(state="disabled")
        self._log_write(f"[Prüfung] Starte HEAD-Requests für {len(tasks)} Assets …\n")
        for nid, _, _, _ in tasks:
            if self._tree.exists(nid):
                cur = list(self._tree.item(nid, "values"))
                cur[2] = "⟳"
                # Auswahl bleibt während der Prüfung sichtbar (Amber bleibt
                # erhalten, falls Asset ausgewählt ist) – status_tag ist noch
                # "asset_dim" (kein Ergebnis), daher via effektivem Tag setzen.
                self._tree.item(nid, values=cur, tags=self._asset_row_tags(nid))
        threading.Thread(target=self._check_worker, args=(tasks,), daemon=True).start()

    def _check_worker(self, tasks: List[Tuple[str, str, str, str]]):
        errors = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            future_map = {
                pool.submit(check_asset_info, href, self._auth): (nid, iid, ak)
                for nid, iid, ak, href in tasks
            }
            for future in concurrent.futures.as_completed(future_map):
                nid, iid, ak = future_map[future]
                try:
                    info = future.result()
                except Exception:
                    info = {"status": -3, "size_bytes": None, "last_modified": None}

                sc       = info.get("status")
                sz       = info.get("size_bytes")
                lm       = info.get("last_modified")
                stxt, tg = _status_label(sc)
                if sc is None or (sc != 200 and sc != -4):
                    errors += 1

                # Cache-/CDN-Header nur ins Log, nicht in die STATUS-Spalte:
                # ein Cache-Hit (Age > 0 / X-Cache: HIT) ist bei CDN-
                # ausgelieferten Assets der Normalfall, auch bei völlig
                # gesunden 200ern – als Badge neben ✓ 200 wirkte das wie ein
                # Fehler. Für die gezielte Diagnose "laut STAC gelöscht, href
                # aber weiterhin downloadbar" reicht der Header-Dump im Log.
                cache_headers = info.get("cache_headers") or {}

                self.after(0, lambda n=nid, i=iid, a=ak, s=stxt, t=tg,
                           sz_=_fmt_size(sz), lm_=_fmt_date(lm):
                           self._update_tree_row(n, i, a, s, t, sz_, lm_))
                cache_txt = ("  |  " + ", ".join(
                    f"{k}={v}" for k, v in cache_headers.items())) if cache_headers else ""
                self._log_write(f"  {iid}/{ak}  →  {stxt}  {_fmt_size(sz)}{cache_txt}\n")

        self._log_write(f"[Prüfung] {len(tasks)} Assets geprüft — {errors} fehlerhaft.\n")
        self.after(0, lambda: self._check_btn.config(state="normal"))
        self.after(0, lambda: self._sel_faulty_btn.config(
            state="normal" if self._has_faulty_or_empty() else "disabled"))

    def _update_tree_row(self, nid: str, item_id: str, asset_key: str,
                          status_text: str, tag: str,
                          size_text: str, date_text: str):
        # Prüfergebnis unabhängig vom aktuellen Tree-Inhalt festhalten, damit
        # ein späterer Rebuild (Filterwechsel, "Nur Fehlerhafte"-Toggle) es
        # wiederverwenden kann statt es zu verlieren.
        self._asset_status[(item_id, asset_key)] = {
            "tag": tag, "status_text": status_text,
            "size_text": size_text, "date_text": date_text,
        }
        if not self._tree.exists(nid):
            return
        if nid in self._nodes:
            self._nodes[nid]["status_tag"] = tag
        cur = list(self._tree.item(nid, "values"))
        cur[2], cur[4], cur[5] = status_text, size_text, date_text
        self._tree.item(nid, values=cur, tags=self._asset_row_tags(nid))

    def _select_faulty_assets(self):
        """Wählt alle fehlerhaften Assets (Status err/warn) UND alle leeren
        Items (ganz ohne Assets) zum Löschen aus – beide gelten als
        'fehlerhaft' im Sinne dieses Buttons, analog zu 'Nur Fehlerhafte
        anzeigen'. Ersetzt dabei die bestehende Auswahl vollständig."""
        count_assets = 0
        count_items = 0
        for nid, d in self._nodes.items():
            if d["kind"] == "asset":
                is_error = d.get("status_tag", "asset_dim") in ("asset_err", "asset_warn")
                self._checked[nid] = is_error
                if is_error:
                    count_assets += 1
                self._refresh_asset_row(nid)
            elif d["kind"] == "item" and d.get("is_empty"):
                self._checked_items[d["item_id"]] = True
                count_items += 1
        for nid, d in self._nodes.items():
            if d["kind"] == "item":
                self._refresh_item_glyph(d["item_id"])
        self._log_write(
            f"[Auswahl] {count_assets} fehlerhafte Asset(s) + "
            f"{count_items} leere(s) Item(s) ausgewählt.\n")
        self._update_preview_label()

    def _toggle_faulty_filter(self):
        """Blendet die Tree-Ansicht auf fehlerhafte Assets (Status err/warn
        aus 'Assets prüfen') sowie leere Items ein/aus. Kombiniert sich mit
        den übrigen Filtern (Jahr/Item-ID/Asset-Key/Extension)."""
        self._show_faulty_only = not self._show_faulty_only
        self._show_faulty_btn.config(
            text=self._SHOW_ALL_BTN_LABEL if self._show_faulty_only
                 else self._SHOW_FAULTY_BTN_LABEL,
            style="Amber.TButton" if self._show_faulty_only else "TButton")
        self._apply_filters()
        if self._show_faulty_only:
            n_assets = sum(1 for d in self._nodes.values() if d["kind"] == "asset")
            n_items  = sum(1 for d in self._nodes.values()
                           if d["kind"] == "item" and d.get("is_empty"))
            self._log_write(
                f"[Filter] Nur Fehlerhafte: {n_assets} Asset(s), "
                f"{n_items} leere(s) Item(s).\n")
        else:
            self._log_write("[Filter] Zeige wieder alle Assets.\n")

    def _toggle_no_thumb_filter(self):
        """Blendet die Tree-Ansicht auf Items OHNE thumbnail.jpg-Asset ein/aus
        (nur bei Auftragstyp RAM verfügbar). Kombiniert sich mit den übrigen
        Filtern inkl. 'Fehlerhafte anzeigen'."""
        self._show_no_thumb_only = not self._show_no_thumb_only
        self._show_no_thumb_btn.config(
            text=self._SHOW_ALL_BTN_LABEL if self._show_no_thumb_only
                 else self._SHOW_NO_THUMB_BTN_LABEL,
            style="Amber.TButton" if self._show_no_thumb_only else "TButton")
        self._apply_filters()
        if self._show_no_thumb_only:
            n_items = sum(1 for d in self._nodes.values() if d["kind"] == "item")
            self._log_write(f"[Filter] Items ohne Thumbnail: {n_items} Item(s).\n")
        else:
            self._log_write("[Filter] Zeige wieder alle Assets.\n")

    def _toggle_only_thumb_filter(self):
        """Blendet die Tree-Ansicht auf Items ein/aus, die GENAU 1 Asset
        besitzen und dieses ein thumbnail.jpg ist. Kombiniert sich mit den
        übrigen Filtern inkl. 'Fehlerhafte anzeigen' / 'ITEMs ohne Thumbnail'."""
        self._show_only_thumb = not self._show_only_thumb
        self._show_only_thumb_btn.config(
            text=self._SHOW_ALL_BTN_LABEL if self._show_only_thumb
                 else self._SHOW_ONLY_THUMB_BTN_LABEL,
            style="Amber.TButton" if self._show_only_thumb else "TButton")
        self._apply_filters()
        if self._show_only_thumb:
            n_items = sum(1 for d in self._nodes.values() if d["kind"] == "item")
            self._log_write(f"[Filter] ITEMs nur mit Thumbnail: {n_items} Item(s).\n")
        else:
            self._log_write("[Filter] Zeige wieder alle Assets.\n")

    def _select_all_assets(self):
        self._set_all_checked(True)

    def _deselect_all_assets(self):
        self._set_all_checked(False)

    def _set_all_checked(self, state: bool):
        for nid, d in self._nodes.items():
            if d["kind"] == "asset":
                self._checked[nid] = state
                self._refresh_asset_row(nid)
            elif d["kind"] == "item" and d.get("is_empty"):
                self._checked_items[d["item_id"]] = state
        for nid, d in self._nodes.items():
            if d["kind"] == "item":
                self._refresh_item_glyph(d["item_id"])
        self._update_preview_label()

    def _update_preview_label(self):
        asset_nids = [nid for nid, d in self._nodes.items() if d["kind"] == "asset"]
        total          = len(asset_nids)
        selected       = sum(1 for nid in asset_nids if self._is_checked(nid))
        empty_selected = sum(1 for v in self._checked_items.values() if v)
        n_total    = sum(len(v) for v in self._items_asset_hrefs.values())
        extra = f"  |  {empty_selected} leere(s) Item(s) ausgewählt" if empty_selected else ""
        self._preview_lbl.configure(
            text=f"{len(self._items_preview)} Item(s)  |  "
                 f"{n_total} Assets total  →  {total} nach Filter  |  "
                 f"{selected} Asset(s) ausgewählt zum Löschen{extra}"
        )
        if empty_selected:
            btn_text = f"Auswahl löschen ({selected} Asset(s), {empty_selected} leere(s) Item(s))"
        else:
            btn_text = f"Asset Auswahl ({selected}) löschen"
        self._del_btn.config(
            text=btn_text,
            state="normal" if (selected + empty_selected) > 0 else "disabled",
        )
        self._apply_theme(self._dark)

    # ── STAC Kontextmenü / Doppelklick ────────────────────────────────────────

    def _open_stac_browser(self, item_id: Optional[str] = None):
        url = browser_url(self._env_var.get(), item_id)
        webbrowser.open(url)
        self.clipboard_clear()
        self.clipboard_append(url)
        self._log_write(f"[STAC Browser] geöffnet & kopiert: {url}\n")

    def _on_right_click(self, event):
        row = self._tree.identify_row(event.y)
        if not row:
            return
        self._tree.selection_set(row)
        d = self._nodes.get(row, {})
        self._ctx.delete(0, "end")

        if d.get("kind") == "asset":
            href = d.get("href", "")
            if href:
                self._ctx.add_command(
                    label="URL kopieren", command=lambda h=href: self._clip(h))
                self._ctx.add_command(
                    label="Im Browser öffnen", command=lambda h=href: webbrowser.open(h))
                self._ctx.add_separator()

        iid = d.get("item_id")
        if iid:
            self._ctx.add_command(
                label="Item-ID kopieren", command=lambda i=iid: self._clip(i))
            self._ctx.add_command(
                label="Im STAC Browser öffnen",
                command=lambda i=iid: self._open_stac_browser(i))

        self._ctx.tk_popup(event.x_root, event.y_root)

    def _on_double_click(self, event):
        row = self._tree.identify_row(event.y)
        if not row:
            return
        d = self._nodes.get(row, {})
        if d.get("kind") == "asset":
            href = d.get("href", "")
            if href:
                webbrowser.open(href)

    def _clip(self, text: str):
        self.clipboard_clear()
        self.clipboard_append(text)
        self._log_write(f"[Clipboard] {text}\n")

    # ── STAC Löschung ─────────────────────────────────────────────────────────

    def _start_deletion(self):
        selected_items: Dict[str, List[str]] = {}
        for nid, d in self._nodes.items():
            if d["kind"] == "asset" and self._is_checked(nid):
                selected_items.setdefault(d["item_id"], []).append(d["asset_key"])
        empty_items_to_delete = [iid for iid, v in self._checked_items.items() if v]
        if not selected_items and not empty_items_to_delete:
            messagebox.showwarning("Nichts ausgewählt", "Keine Assets oder Items ausgewählt.",
                                   parent=self._stac_win)
            return
        total_assets = sum(len(v) for v in selected_items.values())
        items_fully_deleted = sum(
            1 for iid, asset_keys in selected_items.items()
            if len(asset_keys) == len(self._items_asset_hrefs.get(iid, {}))
        ) + len(empty_items_to_delete)
        total_items_affected = len(selected_items) + len(empty_items_to_delete)
        dlg = ConfirmDialog(self._stac_win, self._env_var.get(), total_items_affected,
                            total_assets, items_fully_deleted, self._dark)
        if not dlg.result:
            self._log_write("[Abbruch] Löschung durch Benutzer abgebrochen.\n")
            return
        self._del_btn.config(state="disabled")
        self._disable_search_btns()
        self._set_env_controls_locked(True)
        self._apply_theme(self._dark)
        self._progress["maximum"] = total_assets + len(empty_items_to_delete)
        self._progress["value"]   = 0
        self._status_lbl.configure(text="Lösche …")
        # base_url/auth JETZT einfrieren: die Löschung läuft in einem Hintergrund-
        # Thread über potenziell viele Requests. Würde man self._base_url/self._auth
        # live im Loop lesen, könnte ein Umgebungswechsel MITTEN in der laufenden
        # Löschung (Radiobutton + "Credentials laden" sind sonst weiter klickbar)
        # spätere Assets gegen die NEUE Umgebung löschen, obwohl deren IDs aus der
        # ALTEN Umgebung stammen. Deshalb: einmal snapshotten, nur noch lokal nutzen.
        base_url = self._base_url
        auth     = self._auth
        threading.Thread(target=self._delete_worker,
                         args=(selected_items, empty_items_to_delete, base_url, auth),
                         daemon=True).start()

    def _delete_worker(self, selected_items: Dict[str, List[str]],
                        empty_items_to_delete: List[str],
                        base_url: str, auth: Tuple):
        ok_list        = []
        ok_pairs       = []   # [(item_id, asset_key), ...] – für Tree-/Datenbereinigung
        fail_list      = []
        items_deleted  = []
        items_del_fail = []
        done           = 0
        total          = sum(len(v) for v in selected_items.values()) + len(empty_items_to_delete)
        ts             = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        env            = self._env_var.get()

        # Metadaten aus ausgewählten Items für Log-Dateiname und Protokoll
        sel_ids  = set(selected_items) | set(empty_items_to_delete)
        sel_objs = [it for it in self._items_preview if it["id"] in sel_ids]
        _yrs = list(dict.fromkeys(stac_item_year(it)     for it in sel_objs if stac_item_year(it)))
        _ars = list(dict.fromkeys(stac_item_area(it)     for it in sel_objs if stac_item_area(it)))
        _dts = list(dict.fromkeys(stac_item_acq_date(it) for it in sel_objs if stac_item_acq_date(it)))
        meta_year    = _yrs[0] if len(_yrs) == 1 else ("multi" if _yrs else "unbekannt")
        meta_area    = _ars[0] if len(_ars) == 1 else ("multi" if _ars else "unbekannt")
        # Für Logausgabe (nicht Dateiname): alle betroffenen Areas einzeln
        # auflisten statt zu "multi" zusammenzufassen – sonst ist im Log
        # nicht mehr nachvollziehbar, welche Areas tatsächlich gelöscht wurden.
        meta_area_full = ", ".join(_ars) if _ars else "unbekannt"
        meta_stac_dt = _dts[0] if len(_dts) == 1 else (f"multi_{len(sel_objs)}" if _dts else "")
        auftragstyp  = self._auftragstyp_var.get().split("(")[0].strip()

        # Dateiname bewusst mit dem kompakten meta_area (ggf. "multi"), sonst
        # würde ein Dateiname bei vielen Areas unhandlich lang.
        session_logger = self._make_session_logger("STAC", env, meta_year, meta_area, meta_stac_dt)

        self._log_write(f"\n{'='*60}\n[{ts}] STAC LÖSCHUNG GESTARTET\n{'='*60}\n")
        self._log_write(
            f"Umgebung:        {env}\n"
            f"Collection:      {COLLECTION_ID}\n"
            f"Auftragstyp:     {auftragstyp}\n"
            f"Jahr:            {meta_year}\n"
            f"AREA:            {meta_area_full}\n"
            f"STAC-Datetime:   {meta_stac_dt or '(unbekannt)'}\n"
            f"Items:           {len(sel_ids)}  (davon {len(empty_items_to_delete)} bereits leer)"
            f"  |  Assets: {total}\n\n"
        )
        session_logger.info(
            f"[STAC START] {env} | {COLLECTION_ID} | Auftragstyp: {auftragstyp} | "
            f"Jahr: {meta_year} | AREA: {meta_area_full} | StacDatetime: {meta_stac_dt} | "
            f"Items: {len(sel_ids)} (leer: {len(empty_items_to_delete)}) | Assets: {total}")

        # Area je Item für die Log-Zeilen unten nachschlagbar
        area_by_item = {it["id"]: (stac_item_area(it) or "unbekannt") for it in sel_objs}

        for iid, asset_keys in selected_items.items():
            total_in_item = len(self._items_asset_hrefs.get(iid, {}))
            item_area = area_by_item.get(iid, "unbekannt")
            self._log_write(
                f"Item: {iid}  ({len(asset_keys)} von {total_in_item} Assets)  "
                f"|  Area: {item_area}\n")
            ok_for_item = 0

            for ak in asset_keys:
                http_code, reason = 0, ""
                try:
                    success, http_code, reason = delete_asset_with_recovery(
                        base_url, auth, iid, ak, session_logger, env, self._log_write)
                except Exception as exc:
                    success = False
                    self._log_write(f"  [FEHLER] {ak}: {exc}\n")
                    session_logger.error(f"[STAC FEHLER] {env}/{iid}/{ak}: {exc}")

                if success:
                    ok_for_item += 1
                    ok_list.append(f"{iid}/{ak}")
                    ok_pairs.append((iid, ak))
                    self._log_write(f"  [OK]   gelöscht: {ak}  (HTTP {http_code})\n")
                    session_logger.info(f"[STAC OK]   {env}/{iid}/{ak}  HTTP {http_code}")
                else:
                    fail_list.append(f"{iid}/{ak}")
                    reason_txt = f"  – {reason}" if reason else ""
                    self._log_write(
                        f"  [FAIL] nicht gelöscht: {ak}  (HTTP {http_code}){reason_txt}\n")
                    session_logger.warning(
                        f"[STAC FAIL] {env}/{iid}/{ak}  HTTP {http_code}  {reason}")

                done += 1
                self.after(0, lambda d=done: self._progress.configure(value=d))

            # Item löschen falls alle Assets des gesamten Items erfolgreich gelöscht
            if ok_for_item == total_in_item:
                self._log_write(f"  → Item vollständig leer, wird gelöscht …\n")
                item_code, item_reason = 0, ""
                try:
                    item_ok, item_code, item_reason = delete_item(base_url, auth, iid)
                except Exception as exc:
                    item_ok = False
                    self._log_write(f"  [FEHLER] Item {iid}: {exc}\n")
                    session_logger.error(f"[STAC FEHLER] Item {env}/{iid}: {exc}")

                if item_ok:
                    items_deleted.append(iid)
                    self._log_write(f"  [OK]   Item gelöscht: {iid}  (HTTP {item_code})\n")
                    session_logger.info(f"[STAC OK]   Item {env}/{iid}  HTTP {item_code}")
                else:
                    items_del_fail.append(iid)
                    reason_txt = f"  – {item_reason}" if item_reason else ""
                    self._log_write(
                        f"  [FAIL] Item nicht gelöscht: {iid}  (HTTP {item_code}){reason_txt}\n")
                    session_logger.warning(
                        f"[STAC FAIL] Item {env}/{iid}  HTTP {item_code}  {item_reason}")

        # Items, die bereits ohne Assets ausgewählt wurden – direkt löschen,
        # da kein vorgelagerter Asset-Löschschritt nötig ist.
        for iid in empty_items_to_delete:
            item_area = area_by_item.get(iid, "unbekannt")
            self._log_write(
                f"Item: {iid}  (bereits ohne Assets, wird direkt gelöscht)  "
                f"|  Area: {item_area}\n")
            item_code, item_reason = 0, ""
            try:
                item_ok, item_code, item_reason = delete_item(base_url, auth, iid)
            except Exception as exc:
                item_ok = False
                self._log_write(f"  [FEHLER] Item {iid}: {exc}\n")
                session_logger.error(f"[STAC FEHLER] Item {env}/{iid}: {exc}")

            if item_ok:
                items_deleted.append(iid)
                self._log_write(f"  [OK]   Item gelöscht: {iid}  (HTTP {item_code})\n")
                session_logger.info(f"[STAC OK]   Item {env}/{iid}  HTTP {item_code}")
            else:
                items_del_fail.append(iid)
                reason_txt = f"  – {item_reason}" if item_reason else ""
                self._log_write(
                    f"  [FAIL] Item nicht gelöscht: {iid}  (HTTP {item_code}){reason_txt}\n")
                session_logger.warning(
                    f"[STAC FAIL] Item {env}/{iid}  HTTP {item_code}  {item_reason}")

            done += 1
            self.after(0, lambda d=done: self._progress.configure(value=d))

        ts2 = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._log_write(f"\n{'='*60}\n[{ts2}] ABGESCHLOSSEN\n"
                        f"  Assets erfolgreich:    {len(ok_list)}\n"
                        f"  Assets fehlgeschlagen: {len(fail_list)}\n")
        if items_deleted or items_del_fail:
            self._log_write(f"  Items gelöscht:        {len(items_deleted)}\n"
                            f"  Items fehlgeschlagen:  {len(items_del_fail)}\n")
        # Die serverseitige Such-/Katalog-Ansicht (GET .../items) UND der
        # direkte Asset-Download-Link hinken der transaktionalen Löschung
        # hinterher (Cache/Such-Index/CDN) - erfolgreich gelöschte Assets/
        # Items können nach "aktualisieren" deshalb kurzzeitig weiterhin
        # auftauchen bzw. herunterladbar bleiben, obwohl die Löschung (siehe
        # HTTP-Codes oben) bereits erfolgreich war. Per Test bestätigt: nach
        # ca. 15 Minuten sind sowohl Katalogeintrag als auch Download-Link
        # weg (kein Backend-Bug, reine Propagationszeit) – die vollen Cache-
        # Header (Age, X-Cache, …) landen bei "Assets prüfen" weiterhin im
        # Log (siehe _check_worker), nicht mehr in der STATUS-Spalte.
        delay_hint = ""
        if ok_list or items_deleted:
            delay_hint = (
                "\nHinweis: Änderungen können serverseitig einige Minuten "
                "(erfahrungsgemäss bis zu ca. 15 Minuten) benötigen, bis sie "
                "aus der Liste UND vom Asset-Download-Link verschwinden "
                "(Cache/Such-Index/CDN) - die Löschung selbst war bereits "
                "erfolgreich.\n"
            )
            self._log_write(delay_hint)
        self._log_write(f"{'='*60}\n")
        session_logger.info(
            f"[STAC END] Assets OK: {len(ok_list)} | FAIL: {len(fail_list)} | "
            f"Items gelöscht: {len(items_deleted)} | FAIL: {len(items_del_fail)}")

        item_summary = ""
        if items_deleted or items_del_fail:
            item_summary = (f"\n\nItems vollständig gelöscht:  {len(items_deleted)}\n"
                            f"Item-Löschung fehlgeschl.:   {len(items_del_fail)}")

        popup_hint = ""
        if ok_list or items_deleted:
            popup_hint = (
                "\n\nHinweis: Änderungen können serverseitig bis zu ca.\n"
                "15 Minuten benötigen, bis sie aus der Liste UND vom Asset-\n"
                "Download-Link verschwinden (Cache/Such-Index/CDN) - die\n"
                "Löschung selbst war bereits erfolgreich."
            )

        self.after(0, lambda: self._status_lbl.configure(
            text=f"Fertig: {len(ok_list)} OK  /  {len(fail_list)} Fehler"))
        self.after(0, self._enable_search_btns)
        self.after(0, lambda: self._set_env_controls_locked(False))
        self.after(0, lambda: self._remove_deleted_assets(ok_pairs, items_deleted))
        self.after(0, lambda: messagebox.showinfo(
            "STAC Löschung abgeschlossen",
            f"Assets erfolgreich:    {len(ok_list)}\n"
            f"Assets fehlgeschlagen: {len(fail_list)}"
            f"{item_summary}"
            f"{popup_hint}",
            parent=self._stac_win,
        ))

    def _remove_deleted_assets(self, ok_pairs: List[Tuple[str, str]],
                                items_deleted: List[str]):
        """Entfernt erfolgreich gelöschte Assets/Items aus Tree UND den
        zugrundeliegenden Datenstrukturen (_items_preview/_items_asset_hrefs/
        _items_assets), damit ein späterer Filterwechsel (_apply_filters()
        ruft _populate_tree() erneut auf) bereits gelöschte Zeilen nicht aus
        den noch alten Rohdaten wieder aufleben lässt."""
        touched_items = set()
        for iid, ak in ok_pairs:
            touched_items.add(iid)
            nid = f"asset::{iid}::{ak}"
            if self._tree.exists(nid):
                self._tree.delete(nid)
            self._nodes.pop(nid, None)
            self._checked.pop(nid, None)
            self._asset_status.pop((iid, ak), None)
            self._items_asset_hrefs.get(iid, {}).pop(ak, None)
            if iid in self._items_assets and ak in self._items_assets[iid]:
                self._items_assets[iid].remove(ak)

        for iid in items_deleted:
            touched_items.add(iid)
            node_id = f"item::{iid}"
            if self._tree.exists(node_id):
                self._tree.delete(node_id)
            self._nodes.pop(node_id, None)
            self._checked_items.pop(iid, None)
            self._items_preview = [it for it in self._items_preview if it["id"] != iid]
            self._items_asset_hrefs.pop(iid, None)
            self._items_assets.pop(iid, None)

        for iid in touched_items - set(items_deleted):
            self._refresh_item_glyph(iid)

        self._update_preview_label()

    # ═══════════════════════════════════════════════════════════════════════════
    # Hilfsfunktionen
    # ═══════════════════════════════════════════════════════════════════════════

    def _clear_state(self):
        self._items_preview     = []
        self._items_asset_hrefs = {}
        self._items_assets      = {}
        self._nodes             = {}
        self._checked           = {}
        self._checked_items     = {}
        self._asset_status      = {}
        self._show_faulty_only  = False
        self._show_faulty_btn.config(text=self._SHOW_FAULTY_BTN_LABEL, style="TButton")
        self._show_no_thumb_only = False
        self._show_no_thumb_btn.config(text=self._SHOW_NO_THUMB_BTN_LABEL, style="TButton")
        self._show_only_thumb   = False
        self._show_only_thumb_btn.config(text=self._SHOW_ONLY_THUMB_BTN_LABEL, style="TButton")
        self._check_btn.config(style="Amber.TButton")

    def _disable_search_btns(self):
        self._load_btn.config(state="disabled")

    def _enable_search_btns(self):
        self._load_btn.config(state="normal")

    def _set_env_controls_locked(self, locked: bool):
        # Während eine Löschung läuft, dürfen Umgebung und Credentials nicht
        # wechselbar sein: base_url/auth wurden zwar beim Start eingefroren
        # (siehe _start_deletion), aber ein Wechsel mitten in der Löschung
        # wäre trotzdem irreführend/gefährlich für die Bedienperson.
        state = "disabled" if locked else "normal"
        for rb in self._env_radios:
            rb.config(state=state)
        self._cred_btn.config(state=state)
        # Gleichzeitig keine Löschung per TXT-Liste starten und das Monitor-
        # Fenster nicht schliessen (siehe _close_stac_window)
        self._href_btn.config(state=state)
        self._stac_deleting = locked

    def _set_busy(self, busy: bool):
        state = "disabled" if busy else ("normal" if self._auth else "disabled")
        self._load_btn.config(state=state)
        if busy:
            self._start_load_spinner()
        else:
            self._stop_load_spinner()

    def _start_load_spinner(self):
        self._spinner_idx = 0
        self._animate_load_spinner()

    def _animate_load_spinner(self):
        frame = self._SPINNER_FRAMES[self._spinner_idx % len(self._SPINNER_FRAMES)]
        self._load_btn.config(text=f"{frame}  Lade Items …")
        self._spinner_idx += 1
        self._spinner_job = self.after(120, self._animate_load_spinner)

    def _stop_load_spinner(self):
        if self._spinner_job is not None:
            self.after_cancel(self._spinner_job)
            self._spinner_job = None
        # Grün nur, wenn dieser Lauf tatsächlich Items geliefert hat und die
        # Liste angezeigt wurde – _load() leert _items_preview vorab (via
        # _clear_state), bei Fehler/leerem Resultat bleibt sie leer.
        loaded = bool(self._items_preview) and self._items_loaded_once
        self._load_btn.config(text=self._current_load_btn_label(),
                              style="Green.TButton" if loaded else "TButton")

    def _current_load_btn_label(self) -> str:
        return (self._LOAD_BTN_LABEL_RELOAD if self._items_loaded_once
                else self._LOAD_BTN_LABEL)

    def _log_write(self, text: str):
        def _do():
            self._log.configure(state="normal")
            self._log.insert("end", text)
            self._log.see("end")
            self._log.configure(state="disabled")
        self.after(0, _do)


# ─── Einstiegspunkt ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    app = KryDeleteApp()
    app.mainloop()

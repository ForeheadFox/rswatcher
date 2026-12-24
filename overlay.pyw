import ctypes
from ctypes import wintypes
from functools import partial
import json
import logging
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
import urllib.request

# --- CONFIG ---
API_URL = "https://runelite-status.fredriknote3.workers.dev/"
UPDATE_URL = "https://raw.githubusercontent.com/ForeheadFox/rswatcher/main/overlay.pyw"
POLL_SECONDS = 8
PROCESS_CHECK_SECONDS = 1
TARGET_PROCESS_NAMES = {"runelite.exe", "runelite64.exe"}
TARGET_TITLE_SUBSTRING = "runelite"
DEFAULT_THEME = "dark"
THEMES = {
    "dark": {
        "bg": "#16181d",
        "card": "#1f222a",
        "bar": "#1b1e25",
        "text_main": "#f2f4f8",
        "text_sub": "#9aa3b2",
        "time": "#4fd18b",
        "world": "#7aa2f7",
        "fav": "#f5c542",
        "fav_bg": "#332c14",
        "fav_active": "#42391a",
        "btn_bg": "#1f222a",
        "btn_active": "#2a2e39",
        "ok_bg": "#2b5b44",
    },
    "nord": {
        "bg": "#2e3440",
        "card": "#3b4252",
        "bar": "#242933",
        "text_main": "#eceff4",
        "text_sub": "#a3b1c6",
        "time": "#a3be8c",
        "world": "#88c0d0",
        "fav": "#ebcb8b",
        "fav_bg": "#433c2b",
        "fav_active": "#524934",
        "btn_bg": "#3b4252",
        "btn_active": "#4c566a",
        "ok_bg": "#3b6e5c",
    },
    "amber": {
        "bg": "#191512",
        "card": "#241e19",
        "bar": "#14110e",
        "text_main": "#f6efe6",
        "text_sub": "#b3a392",
        "time": "#7fd18b",
        "world": "#e5a95c",
        "fav": "#ffd166",
        "fav_bg": "#3a2d14",
        "fav_active": "#4d3b1a",
        "btn_bg": "#241e19",
        "btn_active": "#332b24",
        "ok_bg": "#3a5f3b",
    },
}
# --------------

BASE_DIR = Path(__file__).resolve().parent
LOG_PATH = BASE_DIR / "overlay.log"
PREFS_PATH = BASE_DIR / "overlay_prefs.json"

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(message)s",
)

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
MAX_PATH = 260

HOTKEY_EXIT_ID = 1
HOTKEY_TOGGLE_ID = 2
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
VK_Q = 0x51
VK_T = 0x54

WORLD_RE = re.compile(r"\b(?:world|w)\s*#?(\d{3})\b", re.IGNORECASE)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * MAX_PATH),
    ]


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.IsZoomed.restype = wintypes.BOOL
GA_ROOT = 2
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND


def _clamp_int(val, default, lo, hi):
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def load_prefs():
    default = {
        "favorites": [],
        "nicknames": {},
        "favorites_only": False,
        "theme": DEFAULT_THEME,
        "grid_cols": 1,
        "grid_rows": 6,
        "grid_expand": "vertical",  # "vertical" | "horizontal" | "both"
        "require_maximized": True,
        "window_x": 40,
        "window_y": 40,
        "window_w": None,
        "window_h": None,
    }
    if not PREFS_PATH.exists():
        return default
    try:
        data = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default
        favs = [str(x) for x in data.get("favorites", []) if x]
        raw_nicks = data.get("nicknames", {})
        nicks = (
            {str(k): str(v).strip() for k, v in raw_nicks.items() if str(v).strip()}
            if isinstance(raw_nicks, dict)
            else {}
        )
        fav_only = bool(data.get("favorites_only", False))
        theme = str(data.get("theme") or DEFAULT_THEME).lower()
        if theme not in THEMES:
            theme = DEFAULT_THEME
        grid_expand = str(data.get("grid_expand") or "vertical").lower()
        if grid_expand not in {"vertical", "horizontal", "both"}:
            grid_expand = "vertical"
        win_w = data.get("window_w")
        win_h = data.get("window_h")
        return {
            "favorites": favs,
            "nicknames": nicks,
            "favorites_only": fav_only,
            "theme": theme,
            "grid_cols": _clamp_int(data.get("grid_cols"), 1, 1, 6),
            "grid_rows": _clamp_int(data.get("grid_rows"), 6, 1, 8),
            "grid_expand": grid_expand,
            "require_maximized": bool(data.get("require_maximized", True)),
            "window_x": _clamp_int(data.get("window_x"), 40, -4000, 8000),
            "window_y": _clamp_int(data.get("window_y"), 40, -4000, 8000),
            "window_w": _clamp_int(win_w, 280, 220, 3000) if win_w is not None else None,
            "window_h": _clamp_int(win_h, 240, 110, 2000) if win_h is not None else None,
        }
    except Exception as exc:
        logging.warning("Failed to load prefs: %s", exc)
        return default


def save_prefs(
    favorites,
    nicknames,
    favorites_only,
    theme=DEFAULT_THEME,
    grid_cols=1,
    grid_rows=6,
    grid_expand="vertical",
    require_maximized=True,
    window_x=40,
    window_y=40,
    window_w=None,
    window_h=None,
):
    clean_theme = theme if theme in THEMES else DEFAULT_THEME
    clean_expand = grid_expand if grid_expand in {"vertical", "horizontal", "both"} else "vertical"
    payload = {
        "favorites": sorted(set(favorites)),
        "nicknames": nicknames,
        "favorites_only": bool(favorites_only),
        "theme": clean_theme,
        "grid_cols": _clamp_int(grid_cols, 1, 1, 6),
        "grid_rows": _clamp_int(grid_rows, 6, 1, 8),
        "grid_expand": clean_expand,
        "require_maximized": bool(require_maximized),
        "window_x": int(window_x),
        "window_y": int(window_y),
        "window_w": int(window_w) if window_w is not None else None,
        "window_h": int(window_h) if window_h is not None else None,
    }
    try:
        PREFS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception as exc:
        logging.warning("Failed to save prefs: %s", exc)


def is_target_process_running(target_names):
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        return True

    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return True

        while True:
            if entry.szExeFile.lower() in target_names:
                return True
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
        return False
    finally:
        kernel32.CloseHandle(snapshot)


def get_foreground_state(overlay_hwnd, require_maximized=True):
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False

    overlay_root = user32.GetAncestor(overlay_hwnd, GA_ROOT) or overlay_hwnd
    fg_root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    if hwnd == overlay_hwnd or fg_root == overlay_root:
        return True

    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return False
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    if TARGET_TITLE_SUBSTRING not in buf.value.lower():
        return False
    if require_maximized and not bool(user32.IsZoomed(hwnd)):
        return False
    return True


def format_elapsed(start_ts):
    if not start_ts:
        return ""
    try:
        elapsed = max(0, int(time.time()) - int(start_ts))
    except (TypeError, ValueError):
        return ""
    hrs, rem = divmod(elapsed, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}" if hrs else f"{mins:02d}:{secs:02d}"


def extract_world(item, details, state):
    explicit = item.get("world")
    if explicit is not None:
        digits = re.sub(r"\D", "", str(explicit))
        if digits:
            return digits
    match = WORLD_RE.search(f"{details} {state}")
    return match.group(1) if match else ""


def parse_players_payload(raw_text):
    data = json.loads(raw_text)
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError("Response JSON is not an object")

    raw_players = data.get("players")
    if not isinstance(raw_players, list):
        raise ValueError("Missing or invalid 'players' list")

    players = []
    for item in raw_players:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        uid = str(item.get("user_id") or name).strip()
        if not uid or not name:
            continue
        details = str(item.get("details") or "")
        state = str(item.get("state") or "")
        players.append(
            {
                "user_id": uid,
                "name": name,
                "details": details,
                "state": state,
                "world": extract_world(item, details, state),
                "start_ts": item.get("start_ts"),
            }
        )
    return players


class RuneLiteOverlay:
    def __init__(self):
        prefs = load_prefs()
        self.favorites = set(prefs["favorites"])
        self.nicknames = dict(prefs["nicknames"])
        self.favorites_only = prefs["favorites_only"]
        self.theme = prefs["theme"]
        self._theme = THEMES[self.theme]
        self.grid_cols = prefs["grid_cols"]
        self.grid_rows = prefs["grid_rows"]
        self.grid_expand = prefs["grid_expand"]
        self.require_maximized = prefs["require_maximized"]
        self.window_x = prefs["window_x"]
        self.window_y = prefs["window_y"]
        self.window_w = prefs["window_w"]
        self.window_h = prefs["window_h"]

        self.root = tk.Tk()
        self.root.title("RuneLite Friends")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.88)
        self.root.configure(bg=self._theme["bg"])
        if self.window_w and self.window_h:
            self.root.geometry(f"{self.window_w}x{self.window_h}+{self.window_x}+{self.window_y}")
            self.root.pack_propagate(False)
        else:
            self.root.geometry(f"+{self.window_x}+{self.window_y}")
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.players = []
        self.players_by_id = {}
        self.cards = {}
        self._last_signature = None
        self._failed_polls = 0
        self.click_through = False
        self.resize_mode = False
        self.grid_editor_open = False
        self.game_running = False
        self.game_active_and_max = False
        self._visibility_initialized = False
        self._hover_visible = False
        self._hover_check_id = None
        self._dialog = None
        self._updating = False
        self._drag_x = 0
        self._drag_y = 0
        self._resize_start = (0, 0, 0, 0)
        self._after_id = None
        self._hotkey_thread_id = None
        self._closing = False

        # Compact header
        self.header = tk.Frame(self.root, bg=self._theme["bg"], padx=10, pady=5)
        self.header.pack(fill="x")

        self.title_lbl = tk.Label(
            self.header,
            text="RUNELITE FRIENDS",
            font=("Segoe UI", 8, "bold"),
            fg=self._theme["text_sub"],
            bg=self._theme["bg"],
        )
        self.title_lbl.pack(side="left")

        self.status_dot = tk.Label(
            self.header,
            text="●",
            font=("Segoe UI", 8),
            fg=self._theme["text_sub"],
            bg=self._theme["bg"],
        )
        self.status_dot.pack(side="right")

        # Collapsible grid editor drawer
        self.grid_drawer = tk.Frame(self.root, bg=self._theme["bar"], padx=8, pady=5)
        self._build_grid_drawer()

        # Player cards container
        self.container = tk.Frame(self.root, bg=self._theme["bg"], padx=8, pady=4)
        self.container.pack(fill="both", expand=True)

        self.empty_lbl = tk.Label(
            self.container,
            text="No friends playing",
            font=("Segoe UI", 9),
            fg=self._theme["text_sub"],
            bg=self._theme["bg"],
            padx=8,
            pady=6,
        )
        self.empty_lbl.grid(row=0, column=0, sticky="w")

        # Resize handles (visible when resize_mode is ON)
        self.grip = tk.Label(
            self.root,
            text="◢",
            font=("Segoe UI", 10, "bold"),
            fg=self._theme["world"],
            bg=self._theme["bar"],
            cursor="size_nw_se",
            padx=5,
            pady=1,
        )
        self.grip.bind("<ButtonPress-1>", self._start_resize)
        self.grip.bind("<B1-Motion>", self._do_resize)
        self.grip.bind("<ButtonRelease-1>", self._end_resize)

        self.edge_right = tk.Frame(
            self.root,
            bg=self._theme["world"],
            width=4,
            cursor="sb_h_double_arrow",
        )
        self.edge_right.bind("<ButtonPress-1>", self._start_resize_x)
        self.edge_right.bind("<B1-Motion>", self._do_resize_x)
        self.edge_right.bind("<ButtonRelease-1>", self._end_resize)

        self.edge_bottom = tk.Frame(
            self.root,
            bg=self._theme["world"],
            height=4,
            cursor="sb_v_double_arrow",
        )
        self.edge_bottom.bind("<ButtonPress-1>", self._start_resize_y)
        self.edge_bottom.bind("<B1-Motion>", self._do_resize_y)
        self.edge_bottom.bind("<ButtonRelease-1>", self._end_resize)

        # Hover-only footer
        self.hover_bar = tk.Frame(self.root, bg=self._theme["bar"], padx=8, pady=4)

        self.fav_toggle_btn = tk.Button(
            self.hover_bar,
            text="",
            font=("Segoe UI", 7, "bold"),
            relief="flat",
            bd=0,
            padx=6,
            pady=1,
            cursor="hand2",
            command=self.toggle_favorites_only,
        )
        self.fav_toggle_btn.pack(side="left")
        self._sync_fav_toggle_button()

        self.resize_toggle_btn = tk.Button(
            self.hover_bar,
            text="RESIZE: OFF",
            font=("Segoe UI", 7, "bold"),
            relief="flat",
            bd=0,
            padx=6,
            pady=1,
            cursor="hand2",
            command=self.toggle_resize_mode,
        )
        self.resize_toggle_btn.pack(side="left", padx=(6, 0))
        self._sync_resize_toggle_button()

        self.hint_lbl = tk.Label(
            self.hover_bar,
            text="Ctrl+Alt+T  •  Q",
            font=("Segoe UI", 7),
            fg=self._theme["text_sub"],
            bg=self._theme["bar"],
        )
        self.hint_lbl.pack(side="right")

        for widget in (self.header, self.title_lbl):
            widget.bind("<Button-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._do_drag)
            widget.bind("<ButtonRelease-1>", self._end_drag)

        # Dedicated reusable menus
        self.menu = tk.Menu(self.root, tearoff=0)
        self.player_menu = tk.Menu(self.root, tearoff=0)
        self._active_menu_uid = None
        self._rebuild_menus()

        self.header.bind("<Button-3>", self._show_menu)
        self.title_lbl.bind("<Button-3>", self._show_menu)
        self.status_dot.bind("<Button-3>", self._show_menu)
        self.empty_lbl.bind("<Button-3>", self._show_menu)

        self.root.bind("<Enter>", self._schedule_hover_check)
        self.root.bind("<Leave>", self._schedule_hover_check)

        self.root.withdraw()

        self.running = True
        self._hotkey_ready = threading.Event()
        threading.Thread(target=self._hotkey_loop, daemon=True).start()
        self._hotkey_ready.wait(timeout=1.0)
        threading.Thread(target=self._poll_loop, daemon=True).start()
        threading.Thread(target=self._process_watch_loop, daemon=True).start()
        self._render_loop()
        self.root.mainloop()

    def _build_grid_drawer(self):
        t = self._theme
        tk.Label(self.grid_drawer, text="Cols", font=("Segoe UI", 7), fg=t["text_sub"], bg=t["bar"]).grid(row=0, column=0, padx=(0, 2))
        self.cols_var = tk.IntVar(value=self.grid_cols)
        tk.Spinbox(self.grid_drawer, from_=1, to=6, width=3, textvariable=self.cols_var, command=self._apply_grid_drawer).grid(row=0, column=1, padx=(0, 6))

        tk.Label(self.grid_drawer, text="Rows", font=("Segoe UI", 7), fg=t["text_sub"], bg=t["bar"]).grid(row=0, column=2, padx=(0, 2))
        self.rows_var = tk.IntVar(value=self.grid_rows)
        tk.Spinbox(self.grid_drawer, from_=1, to=8, width=3, textvariable=self.rows_var, command=self._apply_grid_drawer).grid(row=0, column=3, padx=(0, 6))

        tk.Label(self.grid_drawer, text="Expand", font=("Segoe UI", 7), fg=t["text_sub"], bg=t["bar"]).grid(row=0, column=4, padx=(0, 2))
        self.expand_var = tk.StringVar(value=self.grid_expand)
        cb = ttk.Combobox(self.grid_drawer, values=["vertical", "horizontal", "both"], textvariable=self.expand_var, width=9, state="readonly")
        cb.grid(row=0, column=5)
        cb.bind("<<ComboboxSelected>>", lambda _e: self._apply_grid_drawer())

    def _apply_grid_drawer(self):
        self.grid_cols = _clamp_int(self.cols_var.get(), 1, 1, 6)
        self.grid_rows = _clamp_int(self.rows_var.get(), 6, 1, 8)
        exp = str(self.expand_var.get() or "vertical").lower()
        self.grid_expand = exp if exp in {"vertical", "horizontal", "both"} else "vertical"
        self._persist_prefs()
        self._last_signature = None

    def toggle_grid_editor(self):
        self.grid_editor_open = not self.grid_editor_open
        if self.grid_editor_open:
            self.grid_drawer.pack(fill="x", after=self.header)
        else:
            self.grid_drawer.pack_forget()
        self._apply_visibility(self._should_show_overlay())

    def toggle_require_maximized(self):
        self.require_maximized = not self.require_maximized
        self._persist_prefs()
        self._rebuild_menus()
        self._apply_visibility(self._should_show_overlay())

    def _append_theme_menu(self, parent_menu):
        theme_menu = tk.Menu(parent_menu, tearoff=0)
        for name in THEMES:
            marker = "✓ " if name == self.theme else ""
            theme_menu.add_command(
                label=f"{marker}{name.capitalize()}",
                command=partial(self.set_theme, name),
            )
        parent_menu.add_cascade(label="Theme", menu=theme_menu)

    def _append_common_menu_items(self, target_menu):
        max_mark = "✓ " if self.require_maximized else ""
        resize_mark = "✓ " if self.resize_mode else ""
        grid_mark = "✓ " if self.grid_editor_open else ""
        target_menu.add_command(label="Toggle Favorites Only", command=self.toggle_favorites_only)
        target_menu.add_command(label=f"{grid_mark}Grid Layout Editor...", command=self.toggle_grid_editor)
        target_menu.add_command(label=f"{resize_mark}Toggle Resize Mode", command=self.toggle_resize_mode)
        target_menu.add_command(label=f"{max_mark}Only When Maximized + Focused", command=self.toggle_require_maximized)
        target_menu.add_command(
            label="Toggle Click-Through (Ctrl+Alt+T)", command=self.toggle_click_through
        )
        target_menu.add_command(label="Reset Preferences", command=self.reset_preferences)
        target_menu.add_separator()
        self._append_theme_menu(target_menu)
        target_menu.add_command(label="Check for Updates", command=self.check_for_updates)
        target_menu.add_separator()
        target_menu.add_command(label="Exit (Ctrl+Alt+Q)", command=self.close)

    def _rebuild_menus(self):
        self.menu.delete(0, "end")
        self._append_common_menu_items(self.menu)

    def _persist_prefs(self):
        save_prefs(
            self.favorites,
            self.nicknames,
            self.favorites_only,
            self.theme,
            self.grid_cols,
            self.grid_rows,
            self.grid_expand,
            self.require_maximized,
            self.window_x,
            self.window_y,
            self.window_w,
            self.window_h,
        )

    def _display_name(self, player):
        uid = player["user_id"]
        nick = self.nicknames.get(uid)
        prefix = "★ " if uid in self.favorites else ""
        return f"{prefix}{nick or player['name']}"

    def _sync_fav_toggle_button(self):
        t = self._theme
        if self.favorites_only:
            self.fav_toggle_btn.config(
                text="FAVS ONLY",
                bg=t["fav_bg"],
                fg=t["fav"],
                activebackground=t["fav_active"],
            )
        else:
            self.fav_toggle_btn.config(
                text="ALL FRIENDS",
                bg=t["btn_bg"],
                fg=t["text_sub"],
                activebackground=t["btn_active"],
            )

    def _sync_resize_toggle_button(self):
        t = self._theme
        if self.resize_mode:
            self.resize_toggle_btn.config(
                text="RESIZE: ON",
                bg=t["ok_bg"],
                fg=t["text_main"],
                activebackground=t["btn_active"],
            )
        else:
            self.resize_toggle_btn.config(
                text="RESIZE: OFF",
                bg=t["btn_bg"],
                fg=t["text_sub"],
                activebackground=t["btn_active"],
            )

    def set_theme(self, theme_name):
        theme_name = (theme_name or DEFAULT_THEME).lower()
        if theme_name not in THEMES:
            theme_name = DEFAULT_THEME
        self.theme = theme_name
        self._theme = THEMES[theme_name]
        self._persist_prefs()
        self._apply_theme()
        self._rebuild_menus()

    def _apply_theme(self):
        t = self._theme
        self.root.configure(bg=t["bg"])
        self.header.configure(bg=t["bg"])
        self.title_lbl.configure(bg=t["bg"], fg=t["text_sub"])
        self.status_dot.configure(bg=t["bg"])
        self.grid_drawer.configure(bg=t["bar"])
        for child in self.grid_drawer.winfo_children():
            if isinstance(child, tk.Label):
                child.configure(bg=t["bar"], fg=t["text_sub"])
        self.container.configure(bg=t["bg"])
        self.empty_lbl.configure(bg=t["bg"], fg=t["text_sub"])
        self.hover_bar.configure(bg=t["bar"])
        self.hint_lbl.configure(bg=t["bar"], fg=t["text_sub"])
        self.grip.configure(bg=t["bg"], fg=t["world"])
        self._sync_fav_toggle_button()
        self._sync_resize_toggle_button()

        for uid, entry in self.cards.items():
            is_fav = uid in self.favorites
            entry["frame"].configure(bg=t["card"])
            entry["top"].configure(bg=t["card"])
            entry["name"].configure(bg=t["card"], fg=t["fav"] if is_fav else t["text_main"])
            entry["time"].configure(bg=t["card"], fg=t["time"])
            entry["world"].configure(bg=t["card"], fg=t["world"])
            entry["details"].configure(bg=t["card"], fg=t["text_main"])
            entry["state"].configure(bg=t["card"], fg=t["text_sub"])

        self._last_signature = None

    def toggle_favorites_only(self):
        self.favorites_only = not self.favorites_only
        self._sync_fav_toggle_button()
        self._persist_prefs()
        self._last_signature = None

    def toggle_favorite_player(self, uid):
        if uid in self.favorites:
            self.favorites.remove(uid)
        else:
            self.favorites.add(uid)
        self._persist_prefs()
        self._last_signature = None

    def reset_preferences(self):
        self.favorites.clear()
        self.nicknames.clear()
        self.favorites_only = False
        self.theme = DEFAULT_THEME
        self._theme = THEMES[DEFAULT_THEME]
        self.grid_cols = 1
        self.grid_rows = 6
        self.grid_expand = "vertical"
        self.require_maximized = True
        self.window_w = None
        self.window_h = None
        self.root.pack_propagate(True)
        self.cols_var.set(self.grid_cols)
        self.rows_var.set(self.grid_rows)
        self.expand_var.set(self.grid_expand)
        self._persist_prefs()
        self._apply_theme()
        self._rebuild_menus()

    def check_for_updates(self):
        if not UPDATE_URL or self._updating:
            return
        self._updating = True

        def worker():
            tmp_path = BASE_DIR / "overlay.pyw.new"
            target_path = BASE_DIR / "overlay.pyw"
            try:
                req = urllib.request.Request(
                    UPDATE_URL,
                    headers={"User-Agent": "RuneLiteOverlay-Updater/1.0"},
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    content = resp.read()
                if len(content) < 500 or b"class RuneLiteOverlay" not in content:
                    raise ValueError("Downloaded script failed sanity check")

                source = content.decode("utf-8")
                compile(source, str(target_path), "exec")
                tmp_path.write_bytes(content)

                def apply_and_restart():
                    os.replace(tmp_path, target_path)
                    pythonw = Path(sys.executable).with_name("pythonw.exe")
                    python_exe = Path(sys.executable).with_name("python.exe")
                    target_exe = str(pythonw if pythonw.exists() else sys.executable)
                    helper_exe = str(pythonw if pythonw.exists() else python_exe)
                    helper = (
                        "import subprocess, sys, time; "
                        "time.sleep(1); "
                        "subprocess.Popen([sys.argv[1], sys.argv[2]], close_fds=True)"
                    )
                    subprocess.Popen(
                        [helper_exe, "-c", helper, target_exe, str(target_path)],
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        close_fds=True,
                    )
                    self.close()

                self.root.after(0, apply_and_restart)
            except Exception as exc:
                logging.warning("Update failed: %s", exc)
                self._updating = False
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def set_nickname_player(self, uid):
        player = self.players_by_id.get(uid)
        current_name = player["name"] if player else uid
        current_nick = self.nicknames.get(uid, "")

        if self._dialog is not None and self._dialog.winfo_exists():
            self._dialog.lift()
            self._dialog.focus_force()
            return

        t = self._theme
        win = tk.Toplevel(self.root)
        self._dialog = win
        win.title(f"Nickname — {current_name}")
        win.configure(bg=t["bg"])
        win.attributes("-topmost", True)
        win.geometry("340x135")
        win.columnconfigure(0, weight=1)

        tk.Label(
            win,
            text=f"Nickname for {current_name} (blank to clear):",
            font=("Segoe UI", 9),
            fg=t["text_main"],
            bg=t["bg"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 6))

        var = tk.StringVar(value=current_nick)
        inp = tk.Entry(
            win,
            textvariable=var,
            font=("Segoe UI", 9),
            bg=t["card"],
            fg=t["text_main"],
            insertbackground=t["text_main"],
            relief="flat",
        )
        inp.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12), ipady=4)

        def save(_event=None):
            cleaned = var.get().strip()
            if cleaned:
                self.nicknames[uid] = cleaned
            else:
                self.nicknames.pop(uid, None)
            self._persist_prefs()
            self._last_signature = None
            close_win()

        def close_win(_event=None):
            if self._dialog is win:
                self._dialog = None
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass

        btns = tk.Frame(win, bg=t["bg"])
        btns.grid(row=2, column=0, sticky="e", padx=12, pady=(0, 12))

        tk.Button(
            btns,
            text="OK",
            font=("Segoe UI", 8, "bold"),
            bg=t["ok_bg"],
            fg=t["text_main"],
            relief="flat",
            padx=14,
            pady=4,
            command=save,
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            btns,
            text="Cancel",
            font=("Segoe UI", 8),
            bg=t["card"],
            fg=t["text_sub"],
            relief="flat",
            padx=12,
            pady=4,
            command=close_win,
        ).pack(side="left")

        for widget in (inp, win):
            widget.bind("<Return>", save)
            widget.bind("<KP_Enter>", save)
            widget.bind("<Escape>", close_win)
        win.protocol("WM_DELETE_WINDOW", close_win)

        x = max(20, self.root.winfo_rootx() + 20)
        y = max(20, self.root.winfo_rooty() + 20)
        win.geometry(f"340x135+{x}+{y}")
        win.update()
        win.lift()
        inp.focus_force()
        inp.select_range(0, tk.END)

    def clear_nickname_player(self, uid):
        if uid in self.nicknames:
            self.nicknames.pop(uid, None)
            self._persist_prefs()
            self._last_signature = None

    def _show_player_menu(self, event, uid):
        self._active_menu_uid = uid
        is_fav = uid in self.favorites
        has_nick = uid in self.nicknames

        self.player_menu.delete(0, "end")
        self.player_menu.add_command(
            label="Unfavorite" if is_fav else "Favorite",
            command=partial(self.toggle_favorite_player, uid),
        )
        self.player_menu.add_command(
            label="Edit Nickname..." if has_nick else "Set Nickname...",
            command=partial(self.set_nickname_player, uid),
        )
        if has_nick:
            self.player_menu.add_command(
                label="Clear Nickname",
                command=partial(self.clear_nickname_player, uid),
            )
        self.player_menu.add_separator()
        self._append_common_menu_items(self.player_menu)

        self.player_menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _schedule_hover_check(self, _event=None):
        if self._hover_check_id is not None:
            try:
                self.root.after_cancel(self._hover_check_id)
            except Exception:
                pass
        self._hover_check_id = self.root.after(60, self._check_hover)

    def _check_hover(self):
        self._hover_check_id = None
        if not self.running or self.click_through:
            self._set_hover_visible(False)
            return
        try:
            if self.root.state() != "normal":
                self._set_hover_visible(False)
                return
            px = self.root.winfo_pointerx()
            py = self.root.winfo_pointery()
            x0 = self.root.winfo_rootx()
            y0 = self.root.winfo_rooty()
            x1 = x0 + self.root.winfo_width()
            y1 = y0 + self.root.winfo_height()
            inside = (x0 <= px <= x1) and (y0 <= py <= y1)
            self._set_hover_visible(inside or self.resize_mode or self.grid_editor_open)
        except tk.TclError:
            pass

    def _set_hover_visible(self, visible):
        if visible == self._hover_visible:
            return
        self._hover_visible = visible
        try:
            if visible:
                self.hover_bar.pack(fill="x", side="bottom")
            else:
                self.hover_bar.pack_forget()
        except tk.TclError:
            pass

    def close(self):
        if self._closing:
            return
        self._closing = True
        self.running = False

        if self._hotkey_thread_id:
            user32.PostThreadMessageW(self._hotkey_thread_id, WM_QUIT, 0, 0)

        for aid in (self._after_id, self._hover_check_id):
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _start_drag(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _do_drag(self, event):
        x = self.root.winfo_x() + event.x - self._drag_x
        y = self.root.winfo_y() + event.y - self._drag_y
        self.window_x, self.window_y = x, y
        self.root.geometry(f"+{x}+{y}")

    def _end_drag(self, _event):
        self._persist_prefs()

    def _start_resize(self, event):
        self._start_resize_x(event)

    def _do_resize(self, event):
        dx = event.x_root - self._resize_start[0]
        dy = event.y_root - self._resize_start[1]
        w = max(220, self._resize_start[2] + dx)
        h = max(110, self._resize_start[3] + dy)
        self.window_w, self.window_h = w, h
        self.root.pack_propagate(False)
        self.root.geometry(f"{w}x{h}+{self.window_x}+{self.window_y}")

    def _end_resize(self, _event):
        self._persist_prefs()

    def _start_resize_x(self, event):
        self._resize_start = (
            event.x_root,
            event.y_root,
            max(220, self.root.winfo_width()),
            max(110, self.root.winfo_height()),
        )

    def _do_resize_x(self, event):
        w = max(220, self._resize_start[2] + (event.x_root - self._resize_start[0]))
        h = self.window_h or max(110, self.root.winfo_height())
        self.window_w, self.window_h = w, h
        self.root.pack_propagate(False)
        self.root.geometry(f"{w}x{h}+{self.window_x}+{self.window_y}")

    def _end_resize_x(self, _event):
        self._persist_prefs()

    def _start_resize_y(self, event):
        self._start_resize_x(event)

    def _do_resize_y(self, event):
        w = self.window_w or max(220, self.root.winfo_width())
        h = max(110, self._resize_start[3] + (event.y_root - self._resize_start[1]))
        self.window_w, self.window_h = w, h
        self.root.pack_propagate(False)
        self.root.geometry(f"{w}x{h}+{self.window_x}+{self.window_y}")

    def _end_resize_y(self, _event):
        self._persist_prefs()

    def _set_resize_handles_visible(self, visible):
        if visible:
            self.edge_right.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne")
            self.edge_bottom.place(relx=0.0, rely=1.0, relwidth=1.0, anchor="sw")
            self.grip.place(relx=1.0, rely=1.0, anchor="se")
            self.edge_right.lift()
            self.edge_bottom.lift()
            self.grip.lift()
        else:
            self.edge_right.place_forget()
            self.edge_bottom.place_forget()
            self.grip.place_forget()

    def toggle_resize_mode(self):
        if not self.running:
            return
        self.resize_mode = not self.resize_mode
        if self.resize_mode and self.click_through:
            self.click_through = False
            self._apply_click_through_style()
        self._sync_resize_toggle_button()
        self._rebuild_menus()
        if self.resize_mode:
            self.root.configure(highlightthickness=1, highlightbackground=self._theme["world"])
            self._set_resize_handles_visible(True)
            self._set_hover_visible(True)
        else:
            self.root.configure(highlightthickness=0)
            self._set_resize_handles_visible(False)
            self._persist_prefs()
            self._schedule_hover_check()
        self._apply_visibility(self._should_show_overlay())

    def _show_menu(self, event):
        self.menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _overlay_hwnd(self):
        hwnd = self.root.winfo_id()
        parent = user32.GetParent(hwnd)
        return parent or hwnd

    def _apply_click_through_style(self):
        hwnd = self._overlay_hwnd()
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if self.click_through:
            self._set_hover_visible(False)
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT
            )
            self.root.attributes("-alpha", 0.72)
        else:
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, ex_style & ~WS_EX_TRANSPARENT
            )
            self.root.attributes("-alpha", 0.88)

    def toggle_click_through(self):
        if not self.running:
            return
        self.click_through = not self.click_through
        if self.click_through and self.resize_mode:
            self.resize_mode = False
            self.root.configure(highlightthickness=0)
            self.grip.place_forget()
            self._sync_resize_toggle_button()
            self._rebuild_menus()
        self._apply_click_through_style()

    def _hotkey_loop(self):
        self._hotkey_thread_id = kernel32.GetCurrentThreadId()
        reg_toggle = user32.RegisterHotKey(
            None, HOTKEY_TOGGLE_ID, MOD_CONTROL | MOD_ALT, VK_T
        )
        reg_exit = user32.RegisterHotKey(
            None, HOTKEY_EXIT_ID, MOD_CONTROL | MOD_ALT, VK_Q
        )
        if not reg_toggle or not reg_exit:
            logging.warning(
                "RegisterHotKey partial/failed (toggle=%s, exit=%s)",
                reg_toggle,
                reg_exit,
            )
        self._hotkey_ready.set()

        msg = wintypes.MSG()
        try:
            while self.running:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    if msg.wParam == HOTKEY_TOGGLE_ID:
                        self.root.after(0, self.toggle_click_through)
                    elif msg.wParam == HOTKEY_EXIT_ID:
                        self.root.after(0, self.close)
                        break
        finally:
            if reg_toggle:
                user32.UnregisterHotKey(None, HOTKEY_TOGGLE_ID)
            if reg_exit:
                user32.UnregisterHotKey(None, HOTKEY_EXIT_ID)

    def _set_dot_color(self, color):
        if self.running:
            try:
                self.status_dot.config(fg=color)
            except tk.TclError:
                pass

    def _should_show_overlay(self):
        if self.resize_mode or self.grid_editor_open:
            return True
        return self.game_running and self.game_active_and_max

    def _apply_visibility(self, should_show):
        try:
            if should_show:
                if self.root.state() != "normal":
                    self.root.deiconify()
                    self.root.attributes("-topmost", True)
                    if self.click_through:
                        self._apply_click_through_style()
            else:
                if self.root.state() != "withdrawn":
                    self._set_hover_visible(False)
                    self.root.withdraw()
        except tk.TclError:
            pass

    def _process_watch_loop(self):
        while self.running:
            running_now = is_target_process_running(TARGET_PROCESS_NAMES)
            try:
                overlay_hwnd = self._overlay_hwnd()
                active_max_now = running_now and get_foreground_state(
                    overlay_hwnd, self.require_maximized
                )
            except Exception:
                active_max_now = False

            changed = (
                running_now != self.game_running
                or active_max_now != self.game_active_and_max
            )
            self.game_running = running_now
            self.game_active_and_max = active_max_now
            if changed and self.running:
                self.root.after(0, self._apply_visibility, self._should_show_overlay())
            for _ in range(max(1, int(PROCESS_CHECK_SECONDS * 10))):
                if not self.running:
                    return
                time.sleep(0.1)

    def _poll_loop(self):
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Accept": "application/json",
        }
        while self.running:
            try:
                req = urllib.request.Request(API_URL, headers=headers)
                with urllib.request.urlopen(req, timeout=4) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                players = parse_players_payload(raw)
                self.players = players
                self.players_by_id = {p["user_id"]: p for p in players}
                self._failed_polls = 0
                self.root.after(0, self._set_dot_color, self._theme["time"])
            except Exception as exc:
                self._failed_polls += 1
                logging.warning("Poll failed (%d): %s", self._failed_polls, exc)
                if self._failed_polls >= 3:
                    self.players = []
                    self.players_by_id = {}
                self.root.after(0, self._set_dot_color, "#e06c75")

            for _ in range(max(1, int(POLL_SECONDS * 10))):
                if not self.running:
                    return
                time.sleep(0.1)

    def _bind_card_menu(self, widgets, uid):
        handler = partial(self._show_player_menu, uid=uid)
        for w in widgets:
            w.bind("<Button-3>", handler)

    def _compute_grid_shape(self, count):
        max_cols = max(1, self.grid_cols)
        max_rows = max(1, self.grid_rows)
        n = max(1, count)

        if self.grid_expand == "horizontal":
            cols = min(max_cols, max(1, math.ceil(n / max_rows)))
            rows = min(max_rows, math.ceil(n / cols))
        elif self.grid_expand == "both":
            cols = min(max_cols, max(1, math.ceil(math.sqrt(n))))
            rows = min(max_rows, math.ceil(n / cols))
        else:  # "vertical"
            rows = min(max_rows, max(1, math.ceil(n / max_cols)))
            cols = min(max_cols, math.ceil(n / rows))
        return cols, rows

    def _render_loop(self):
        if not self.running:
            return

        if not self._visibility_initialized:
            self.game_running = is_target_process_running(TARGET_PROCESS_NAMES)
            try:
                self.game_active_and_max = self.game_running and get_foreground_state(
                    self._overlay_hwnd(), self.require_maximized
                )
            except Exception:
                self.game_active_and_max = False
            self._visibility_initialized = True

        self._apply_visibility(self._should_show_overlay())

        all_players = list(self.players)
        if self.favorites_only:
            players_snapshot = [p for p in all_players if p["user_id"] in self.favorites]
        else:
            players_snapshot = all_players

        signature = tuple(
            (
                p["user_id"],
                p["name"],
                self.nicknames.get(p["user_id"], ""),
                p["user_id"] in self.favorites,
                p["details"],
                p["state"],
                p["world"],
                p["start_ts"],
                self.grid_cols,
                self.grid_rows,
                self.grid_expand,
            )
            for p in players_snapshot
        )

        if signature != self._last_signature:
            self._last_signature = signature
            active_ids = {p["user_id"] for p in players_snapshot}
            t = self._theme
            self.root.configure(bg=t["bg"])
            self.header.configure(bg=t["bg"])
            self.title_lbl.configure(bg=t["bg"], fg=t["text_sub"])
            self.container.configure(bg=t["bg"])
            self.empty_lbl.configure(bg=t["bg"], fg=t["text_sub"])
            self.hover_bar.configure(bg=t["bar"])
            self.hint_lbl.configure(bg=t["bar"], fg=t["text_sub"])
            self._sync_fav_toggle_button()
            self._sync_resize_toggle_button()

            for uid in list(self.cards.keys()):
                if uid not in active_ids:
                    self.cards.pop(uid)["frame"].destroy()

            if not players_snapshot:
                self.empty_lbl.config(
                    text="No favorite friends online" if self.favorites_only else "No friends playing"
                )
                self.empty_lbl.grid(row=0, column=0, sticky="w")
            else:
                self.empty_lbl.grid_forget()
                cols, rows = self._compute_grid_shape(len(players_snapshot))
                for c in range(max(cols, 6)):
                    self.container.columnconfigure(c, weight=1 if c < cols else 0)
                for r in range(max(rows, 8)):
                    self.container.rowconfigure(r, weight=1 if r < rows else 0)

                capacity = cols * rows
                visible_players = players_snapshot[:capacity]

                for idx, p in enumerate(visible_players):
                    uid = p["user_id"]
                    r, c = divmod(idx, cols)
                    entry = self.cards.get(uid)
                    if entry is None:
                        frame = tk.Frame(self.container, bg=t["card"], padx=10, pady=6)
                        top = tk.Frame(frame, bg=t["card"])
                        top.pack(fill="x")

                        name_lbl = tk.Label(
                            top,
                            text="",
                            font=("Segoe UI", 9, "bold"),
                            fg=t["text_main"],
                            bg=t["card"],
                        )
                        name_lbl.pack(side="left", padx=(0, 12))

                        time_lbl = tk.Label(
                            top,
                            text="",
                            font=("Consolas", 9),
                            fg=t["time"],
                            bg=t["card"],
                        )
                        time_lbl.pack(side="right")

                        world_lbl = tk.Label(
                            top,
                            text="",
                            font=("Consolas", 8, "bold"),
                            fg=t["world"],
                            bg=t["card"],
                        )

                        details_lbl = tk.Label(
                            frame,
                            text="",
                            font=("Segoe UI", 8),
                            fg=t["text_main"],
                            bg=t["card"],
                        )
                        state_lbl = tk.Label(
                            frame,
                            text="",
                            font=("Segoe UI", 8),
                            fg=t["text_sub"],
                            bg=t["card"],
                        )

                        entry = {
                            "frame": frame,
                            "top": top,
                            "name": name_lbl,
                            "time": time_lbl,
                            "world": world_lbl,
                            "details": details_lbl,
                            "state": state_lbl,
                        }
                        self.cards[uid] = entry

                        self._bind_card_menu(
                            (
                                entry["frame"],
                                entry["top"],
                                entry["name"],
                                entry["time"],
                                entry["world"],
                                entry["details"],
                                entry["state"],
                            ),
                            uid,
                        )

                    entry["frame"].grid(row=r, column=c, sticky="nsew", padx=3, pady=3)

                    is_fav = uid in self.favorites
                    entry["name"].config(
                        text=self._display_name(p),
                        fg=t["fav"] if is_fav else t["text_main"],
                    )

                    if p["world"]:
                        entry["world"].config(text=f"W{p['world']}")
                        entry["world"].pack(side="right", padx=(0, 8))
                    else:
                        entry["world"].pack_forget()

                    if p["details"]:
                        entry["details"].config(text=p["details"])
                        entry["details"].pack(anchor="w")
                    else:
                        entry["details"].pack_forget()

                    if p["state"]:
                        entry["state"].config(text=p["state"])
                        entry["state"].pack(anchor="w")
                    else:
                        entry["state"].pack_forget()

                for p in players_snapshot[capacity:]:
                    uid = p["user_id"]
                    if uid in self.cards:
                        self.cards[uid]["frame"].grid_forget()

        for p in players_snapshot:
            entry = self.cards.get(p["user_id"])
            if entry:
                entry["time"].config(text=format_elapsed(p["start_ts"]))

        self._after_id = self.root.after(1000, self._render_loop)


if __name__ == "__main__":
    try:
        RuneLiteOverlay()
    except Exception:
        logging.exception("Overlay crashed")
        raise

import ctypes
from ctypes import wintypes
from functools import partial
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
import urllib.request
import wave

try:
    import winsound
except ImportError:
    winsound = None

def _build_notify_wav_bytes():
    sample_rate = 44100
    notes = [(440.0, 0.12), (659.25, 0.12)]  # Soft fifth: A4 -> E5
    overtone = 0.25
    pcm = bytearray()
    for freq, dur in notes:
        n_samples = int(sample_rate * dur)
        for i in range(n_samples):
            t = i / sample_rate
            attack = min(1.0, i / (sample_rate * 0.008))
            decay = (1.0 - (i / n_samples)) ** 1.8
            wave_val = math.sin(2.0 * math.pi * freq * t) + overtone * math.sin(
                2.0 * math.pi * freq * 2.0 * t
            )
            norm = wave_val / (1.0 + overtone)
            sample = int(0.18 * 32767 * attack * decay * norm)
            pcm.extend(struct.pack("<h", sample))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


NOTIFY_WAV_BYTES = _build_notify_wav_bytes()

# --- CONFIG ---
API_URL = "https://runelite-status.fredriknote3.workers.dev/"
UPDATE_URL = "https://raw.githubusercontent.com/ForeheadFox/rswatcher/main/overlay.pyw"
POLL_SECONDS = 8
PROCESS_CHECK_SECONDS = 1
TARGET_PROCESS_NAMES = {"runelite.exe", "runelite64.exe"}
TARGET_TITLE_SUBSTRING = "runelite"
DEFAULT_THEME = "dark"
DEFAULT_ALPHA = 0.93
ALPHA_PRESETS = {
    "solid": 0.96,
    "default": 0.93,
    "translucent": 0.80,
    "ghost": 0.62,
}
SIZE_PRESETS = {
    "auto": (None, None),
    "small": (240, 170),
    "large": (480, 400),
}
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
        "alpha": DEFAULT_ALPHA,
        "grid_cols": 2,
        "grid_rows": 6,
        "grid_expand": "vertical",
        "require_maximized": True,
        "always_show": False,
        "size_preset": "auto",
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
        alpha = data.get("alpha", DEFAULT_ALPHA)
        try:
            alpha = float(alpha)
        except (TypeError, ValueError):
            alpha = DEFAULT_ALPHA
        alpha = max(0.35, min(1.0, alpha))
        grid_expand = str(data.get("grid_expand") or "vertical").lower()
        if grid_expand not in {"vertical", "horizontal", "both"}:
            grid_expand = "vertical"
        size_preset = str(data.get("size_preset") or "auto").lower()
        if size_preset not in {"auto", "small", "default", "large", "custom"}:
            size_preset = "auto"
        win_w = data.get("window_w")
        win_h = data.get("window_h")
        return {
            "favorites": favs,
            "nicknames": nicks,
            "favorites_only": fav_only,
            "theme": theme,
            "alpha": alpha,
            "grid_cols": _clamp_int(data.get("grid_cols"), 2, 1, 6),
            "grid_rows": _clamp_int(data.get("grid_rows"), 6, 1, 8),
            "grid_expand": grid_expand,
            "require_maximized": bool(data.get("require_maximized", True)),
            "always_show": bool(data.get("always_show", False)),
            "size_preset": size_preset,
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
    grid_cols=2,
    grid_rows=6,
    grid_expand="vertical",
    require_maximized=True,
    always_show=False,
    size_preset="auto",
    window_x=40,
    window_y=40,
    window_w=None,
    window_h=None,
    alpha=DEFAULT_ALPHA,
):
    clean_theme = theme if theme in THEMES else DEFAULT_THEME
    clean_expand = grid_expand if grid_expand in {"vertical", "horizontal", "both"} else "vertical"
    clean_preset = (
        size_preset if size_preset in {"auto", "small", "default", "large", "custom"} else "auto"
    )
    try:
        clean_alpha = max(0.35, min(1.0, float(alpha)))
    except (TypeError, ValueError):
        clean_alpha = DEFAULT_ALPHA
    payload = {
        "favorites": sorted(set(favorites)),
        "nicknames": nicknames,
        "favorites_only": bool(favorites_only),
        "theme": clean_theme,
        "alpha": round(clean_alpha, 2),
        "grid_cols": _clamp_int(grid_cols, 2, 1, 6),
        "grid_rows": _clamp_int(grid_rows, 6, 1, 8),
        "grid_expand": clean_expand,
        "require_maximized": bool(require_maximized),
        "always_show": bool(always_show),
        "size_preset": clean_preset,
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


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD


def _find_target_hwnd(target_names):
    targets = {n.lower() for n in target_names}
    matches = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, ctypes.wintypes.LPARAM)
    def _enum_proc(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return True

        h_proc = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h_proc:
            return True
        try:
            buf = ctypes.create_unicode_buffer(MAX_PATH)
            size = wintypes.DWORD(MAX_PATH)
            if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
                exe_name = buf.value.rsplit("\\", 1)[-1].lower()
                if exe_name in targets:
                    rect = _RECT()
                    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        if (rect.right - rect.left) > 50 and (rect.bottom - rect.top) > 50:
                            matches.append(hwnd)
        finally:
            kernel32.CloseHandle(h_proc)
        return True

    user32.EnumWindows(_enum_proc, 0)
    return matches[0] if matches else 0


def get_game_onscreen_state(overlay_hwnd, require_maximized=False):
    game_hwnd = _find_target_hwnd(TARGET_PROCESS_NAMES)
    if not game_hwnd or not user32.IsWindow(game_hwnd):
        return False
    if not user32.IsWindowVisible(game_hwnd) or user32.IsIconic(game_hwnd):
        return False

    rect = _RECT()
    if not user32.GetWindowRect(game_hwnd, ctypes.byref(rect)):
        return False

    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return False

    if require_maximized and not bool(user32.IsZoomed(game_hwnd)):
        return False

    root_game = user32.GetAncestor(game_hwnd, GA_ROOT) or game_hwnd
    root_overlay = (
        user32.GetAncestor(overlay_hwnd, GA_ROOT) or overlay_hwnd
        if overlay_hwnd
        else 0
    )

    xs = [rect.left + int(w * f) for f in (0.15, 0.5, 0.85)]
    ys = [rect.top + int(h * f) for f in (0.15, 0.5, 0.85)]
    for y in ys:
        for x in xs:
            hit = user32.WindowFromPoint(wintypes.POINT(x, y))
            if not hit:
                continue
            root_hit = user32.GetAncestor(hit, GA_ROOT) or hit
            if root_hit == root_game or (root_overlay and root_hit == root_overlay):
                return True

    return False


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
        self.alpha = prefs["alpha"]
        self.grid_cols = prefs["grid_cols"]
        self.grid_rows = prefs["grid_rows"]
        self.grid_expand = prefs["grid_expand"]
        self.require_maximized = prefs["require_maximized"]
        self.always_show = prefs["always_show"]
        self.size_preset = prefs["size_preset"]
        self.window_x = prefs["window_x"]
        self.window_y = prefs["window_y"]
        self.window_w = prefs["window_w"]
        self.window_h = prefs["window_h"]

        self.root = tk.Tk()
        self.root.title("RuneLite Friends")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", self._effective_alpha())
        self.root.configure(bg=self._theme["bg"])
        self._apply_window_geometry()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.players = []
        self.players_by_id = {}
        self.test_mode = False
        self.test_players = []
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
        self._settings_win = None
        self._updating = False
        self._drag_x = 0
        self._drag_y = 0
        self._resize_start = (0, 0, 0, 0)
        self._after_id = None
        self._hotkey_thread_id = None
        self._closing = False
        self.sound_enabled = True
        self._seen_online_ids = set()
        self._initial_poll_done = False
        self._flash_until = {}
        self._flash_duration = 2.6
        self._flash_job = None

        # Compact header (slightly taller/balanced vertical rhythm)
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

        self.pin_btn = tk.Button(
            self.header,
            text="📌",
            font=("Segoe UI", 8),
            relief="flat",
            bd=0,
            padx=3,
            pady=0,
            cursor="hand2",
            bg=self._theme["bg"],
            fg=self._theme["fav"] if self.always_show else self._theme["text_sub"],
            activebackground=self._theme["btn_active"],
            command=self.toggle_always_show,
        )
        self.pin_btn.pack(side="right", padx=(0, 6))
        self._attach_tooltip(
            self.pin_btn,
            "Always Show: keep overlay visible even when RuneLite is closed",
        )

        # Collapsible grid editor drawer
        self.grid_drawer = tk.Frame(self.root, bg=self._theme["bar"], padx=8, pady=5)
        self._build_grid_drawer()

        # Player cards container (pushed slightly down from header)
        self.container = tk.Frame(self.root, bg=self._theme["bg"], padx=8, pady=5)
        self.container.pack(fill="both", expand=True, pady=(6, 0))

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
        self.edge_right.bind("<ButtonRelease-1>", self._end_resize_x)

        self.edge_bottom = tk.Frame(
            self.root,
            bg=self._theme["world"],
            height=4,
            cursor="sb_v_double_arrow",
        )
        self.edge_bottom.bind("<ButtonPress-1>", self._start_resize_y)
        self.edge_bottom.bind("<B1-Motion>", self._do_resize_y)
        self.edge_bottom.bind("<ButtonRelease-1>", self._end_resize_y)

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

    def _attach_tooltip(self, widget, text):
        tip = {"win": None}

        def show(_event=None):
            if tip["win"] is not None or not self.running:
                return
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            tk.Label(
                win,
                text=text,
                font=("Segoe UI", 8),
                bg=self._theme["bar"],
                fg=self._theme["text_main"],
                padx=8,
                pady=4,
            ).pack()
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            win.geometry(f"+{x}+{y}")
            tip["win"] = win

        def hide(_event=None):
            win = tip["win"]
            tip["win"] = None
            if win is not None:
                try:
                    win.destroy()
                except tk.TclError:
                    pass

        widget.bind("<Enter>", show)
        widget.bind("<Leave>", hide)

    def _effective_alpha(self):
        if getattr(self, "click_through", False):
            return max(0.35, min(self.alpha, 0.72))
        return self.alpha

    def apply_alpha(self, value):
        try:
            val = float(value)
        except (TypeError, ValueError):
            val = DEFAULT_ALPHA
        self.alpha = max(0.35, min(1.0, val))
        self.root.attributes("-alpha", self._effective_alpha())
        self._persist_prefs()
        self._rebuild_menus()

    def _append_alpha_menu(self, parent_menu):
        alpha_menu = tk.Menu(parent_menu, tearoff=0)
        for label, val in (
            ("Solid (96%)", 0.96),
            ("Default (93%)", 0.93),
            ("Translucent (80%)", 0.80),
            ("Ghost (62%)", 0.62),
        ):
            mark = "✓ " if abs(self.alpha - val) < 0.02 else ""
            alpha_menu.add_command(
                label=f"{mark}{label}",
                command=partial(self.apply_alpha, val),
            )
        parent_menu.add_cascade(label="Translucency", menu=alpha_menu)

    def _apply_window_geometry(self):
        if self.size_preset in {"auto", "default"} or not (self.window_w and self.window_h):
            self.window_w = None
            self.window_h = None
            self.root.minsize(1, 1)
            self.root.pack_propagate(True)
            self.root.update_idletasks()
            req_w = max(180, self.root.winfo_reqwidth())
            req_h = max(80, self.root.winfo_reqheight())
            self.root.geometry(f"{req_w}x{req_h}+{self.window_x}+{self.window_y}")
        else:
            self.root.minsize(220, 110)
            self.root.pack_propagate(False)
            self.root.geometry(f"{self.window_w}x{self.window_h}+{self.window_x}+{self.window_y}")

    def apply_size_preset(self, preset_name):
        preset = (preset_name or "auto").lower()
        if preset not in SIZE_PRESETS:
            preset = "auto"
        w, h = SIZE_PRESETS[preset]
        self.size_preset = preset
        self.window_w = w
        self.window_h = h
        self._apply_window_geometry()
        self._persist_prefs()
        self._rebuild_menus()
        self._last_signature = None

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
        self._rebuild_menus()
        self._schedule_hover_check()
        if self.size_preset == "auto" and not self.resize_mode:
            self._apply_window_geometry()
        self._apply_visibility(self._should_show_overlay())

    def _sync_settings_vars(self):
        if hasattr(self, "_settings_max_var") and self._settings_max_var is not None:
            try:
                self._settings_max_var.set(bool(self.require_maximized))
            except tk.TclError:
                pass
        if hasattr(self, "_settings_pin_var") and self._settings_pin_var is not None:
            try:
                self._settings_pin_var.set(bool(self.always_show))
            except tk.TclError:
                pass

    def toggle_require_maximized(self):
        self.require_maximized = not self.require_maximized
        self._sync_settings_vars()
        self._persist_prefs()
        self._rebuild_menus()
        self._last_signature = None
        self._apply_visibility(self._should_show_overlay())

    def toggle_always_show(self):
        self.always_show = not self.always_show
        self.pin_btn.config(
            fg=self._theme["fav"] if self.always_show else self._theme["text_sub"]
        )
        self._sync_settings_vars()
        self._persist_prefs()
        self._rebuild_menus()
        self._apply_visibility(self._should_show_overlay())

    def open_settings_window(self):
        if self._settings_win is not None and self._settings_win.winfo_exists():
            self._sync_settings_vars()
            self._settings_win.lift()
            self._settings_win.focus_force()
            self._apply_visibility(self._should_show_overlay())
            return

        t = self._theme
        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.title("Overlay Settings")
        win.configure(bg=t["bg"])
        win.attributes("-topmost", True)
        win.geometry("340x480")

        self._settings_max_var = tk.BooleanVar(master=win, value=bool(self.require_maximized))
        self._settings_pin_var = tk.BooleanVar(master=win, value=bool(self.always_show))

        def on_close():
            self._settings_win = None
            self._settings_max_var = None
            self._settings_pin_var = None
            try:
                win.destroy()
            except tk.TclError:
                pass
            self._apply_visibility(self._should_show_overlay())

        win.protocol("WM_DELETE_WINDOW", on_close)

        # Appearance
        tk.Label(win, text="Appearance", font=("Segoe UI", 9, "bold"), bg=t["bg"], fg=t["text_main"]).pack(anchor="w", padx=12, pady=(10, 4))
        theme_row = tk.Frame(win, bg=t["bg"])
        theme_row.pack(fill="x", padx=12)
        for name in THEMES:
            tk.Button(
                theme_row,
                text=name.capitalize(),
                bg=t["ok_bg"] if name == self.theme else t["card"],
                fg=t["text_main"],
                relief="flat",
                command=partial(self.set_theme, name),
            ).pack(side="left", padx=(0, 6))

        alpha_var = tk.DoubleVar(master=win, value=self.alpha)
        tk.Label(win, text="Translucency", font=("Segoe UI", 8), bg=t["bg"], fg=t["text_sub"]).pack(anchor="w", padx=12, pady=(8, 0))
        tk.Scale(
            win,
            from_=0.35,
            to=1.0,
            resolution=0.02,
            orient="horizontal",
            variable=alpha_var,
            bg=t["bg"],
            fg=t["text_main"],
            highlightthickness=0,
            command=lambda v: self.apply_alpha(v),
        ).pack(fill="x", padx=12)

        # Layout & Resize
        tk.Label(win, text="Size & Layout", font=("Segoe UI", 9, "bold"), bg=t["bg"], fg=t["text_main"]).pack(anchor="w", padx=12, pady=(10, 4))
        size_row = tk.Frame(win, bg=t["bg"])
        size_row.pack(fill="x", padx=12)
        for key, label in (("auto", "Auto"), ("small", "Small"), ("large", "Large")):
            tk.Button(
                size_row,
                text=label,
                bg=t["card"],
                fg=t["text_main"],
                relief="flat",
                command=partial(self.apply_size_preset, key),
            ).pack(side="left", padx=(0, 6))

        tk.Button(win, text="Toggle Resize Handles", bg=t["card"], fg=t["text_main"], relief="flat", command=self.toggle_resize_mode).pack(fill="x", padx=12, pady=(6, 2))
        tk.Button(win, text="Toggle Grid Editor Drawer", bg=t["card"], fg=t["text_main"], relief="flat", command=self.toggle_grid_editor).pack(fill="x", padx=12, pady=2)

        # Visibility
        tk.Label(win, text="Visibility", font=("Segoe UI", 9, "bold"), bg=t["bg"], fg=t["text_main"]).pack(anchor="w", padx=12, pady=(10, 4))

        def on_max_check():
            self.require_maximized = bool(self._settings_max_var.get())
            self._persist_prefs()
            self._rebuild_menus()
            self._apply_visibility(self._should_show_overlay())

        def on_pin_check():
            self.always_show = bool(self._settings_pin_var.get())
            self.pin_btn.config(
                fg=self._theme["fav"] if self.always_show else self._theme["text_sub"]
            )
            self._persist_prefs()
            self._rebuild_menus()
            self._apply_visibility(self._should_show_overlay())

        tk.Checkbutton(
            win,
            text="Only when maximized + focused",
            variable=self._settings_max_var,
            bg=t["bg"],
            fg=t["text_main"],
            selectcolor=t["card"],
            command=on_max_check,
        ).pack(anchor="w", padx=12)
        tk.Checkbutton(
            win,
            text="Always show (even when closed)",
            variable=self._settings_pin_var,
            bg=t["bg"],
            fg=t["text_main"],
            selectcolor=t["card"],
            command=on_pin_check,
        ).pack(anchor="w", padx=12)

        # Test Mode
        tk.Label(win, text="Test Mode", font=("Segoe UI", 9, "bold"), bg=t["bg"], fg=t["text_main"]).pack(anchor="w", padx=12, pady=(10, 4))
        test_row = tk.Frame(win, bg=t["bg"])
        test_row.pack(fill="x", padx=12)

        def set_live():
            self.test_mode = False
            self._rebuild_menus()
            self._last_signature = None

        for n in (0, 2, 6, 12):
            label = "Live" if n == 0 else f"{n} Fake"
            cmd = set_live if n == 0 else partial(self.set_fake_player_count, n)
            tk.Button(test_row, text=label, bg=t["card"], fg=t["text_main"], relief="flat", command=cmd).pack(side="left", padx=(0, 6))

        tk.Button(
            win,
            text="Test Sound",
            bg=t["card"],
            fg=t["text_main"],
            relief="flat",
            command=self._play_online_sound,
        ).pack(fill="x", padx=12, pady=(6, 0))

        tk.Button(win, text="Reset Preferences", bg=t["btn_active"], fg=t["text_main"], relief="flat", command=self.reset_preferences).pack(fill="x", padx=12, pady=(14, 10))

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

    def _append_resize_menu(self, parent_menu):
        resize_menu = tk.Menu(parent_menu, tearoff=0)
        resize_mark = "✓ " if self.resize_mode else ""
        resize_menu.add_command(
            label=f"{resize_mark}Toggle Resize Mode",
            command=self.toggle_resize_mode,
        )
        resize_menu.add_separator()
        for key, label in (
            ("auto", "Auto (Fit Content)"),
            ("small", "Small (240×170)"),
            ("large", "Large (480×400)"),
        ):
            mark = "✓ " if self.size_preset == key else ""
            resize_menu.add_command(
                label=f"{mark}{label}",
                command=partial(self.apply_size_preset, key),
            )
        resize_menu.add_separator()
        resize_menu.add_command(
            label="Reset Size",
            command=partial(self.apply_size_preset, "auto"),
        )
        parent_menu.add_cascade(label="Resize", menu=resize_menu)

    @staticmethod
    def _make_fake_player(idx, now_ts):
        presets = [
            ("Fox", "In Menu", "", 302, 28 * 60 + 5),
            ("Niko", "Guardians of the Rift", "Mass world", 305, 2 * 3600 + 36 * 60 + 12),
            ("Zezima", "Theatre of Blood", "Entry Mode", 306, 412),
            ("Lynx", "Woodcutting", "Redwoods", 318, 5400),
            ("B0aty", "Corrupted Gauntlet", "Prep", 420, 95),
            ("Woox", "Inferno", "Wave 63", 416, 3900),
            ("Settled", "Morytania", "Swamp locked", 330, 12900),
            ("KempQ", "Chambers of Xeric", "Solo", 365, 1840),
            ("Rendi", "Fight Caves", "Cape attempt", 301, 610),
            ("Alfie", "Nex", "Small team", 373, 2710),
            ("Mudkip", "CG", "HCIM", 484, 730),
            ("Soup", "Quest Cape", "Dialogue", 352, 150),
        ]
        name, details, state, world, elapsed = presets[idx % len(presets)]
        suffix = f" #{idx + 1}" if idx >= len(presets) else ""
        return {
            "user_id": f"test_{idx + 1}",
            "name": f"{name}{suffix}",
            "details": details,
            "state": state,
            "world": str(world),
            "start_ts": now_ts - elapsed,
        }

    def toggle_test_mode(self):
        self.test_mode = not self.test_mode
        if self.test_mode and not self.test_players:
            self.set_fake_player_count(6)
        self._rebuild_menus()
        self._last_signature = None

    def set_fake_player_count(self, count):
        now_ts = int(time.time())
        n = max(0, int(count))
        self.test_players = [self._make_fake_player(i, now_ts) for i in range(n)]
        self.test_mode = True
        self._rebuild_menus()
        self._last_signature = None

    def add_fake_player(self):
        now_ts = int(time.time())
        idx = len(self.test_players)
        self.test_players.append(self._make_fake_player(idx, now_ts))
        self.test_mode = True
        self._rebuild_menus()
        self._last_signature = None

    def _append_test_menu(self, parent_menu):
        test_menu = tk.Menu(parent_menu, tearoff=0)
        mark = "✓ " if self.test_mode else ""
        test_menu.add_command(label=f"{mark}Enable Test Mode", command=self.toggle_test_mode)
        test_menu.add_separator()
        for n in (2, 4, 6, 8, 12):
            test_menu.add_command(label=f"Load {n} Fake Players", command=partial(self.set_fake_player_count, n))
        test_menu.add_command(label="Add 1 Fake Player", command=self.add_fake_player)
        test_menu.add_command(label="Clear Fake Players", command=partial(self.set_fake_player_count, 0))
        test_menu.add_separator()
        test_menu.add_command(label="Test Sound", command=self._play_online_sound)
        parent_menu.add_cascade(label="Test Mode", menu=test_menu)

    def _append_common_menu_items(self, target_menu):
        target_menu.add_command(label="Settings...", command=self.open_settings_window)
        target_menu.add_command(label="Toggle Favorites Only", command=self.toggle_favorites_only)
        target_menu.add_command(
            label="Toggle Click-Through (Ctrl+Alt+T)", command=self.toggle_click_through
        )
        target_menu.add_separator()
        self._append_theme_menu(target_menu)
        self._append_alpha_menu(target_menu)
        self._append_resize_menu(target_menu)
        self._append_test_menu(target_menu)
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
            self.always_show,
            self.size_preset,
            self.window_x,
            self.window_y,
            self.window_w,
            self.window_h,
            self.alpha,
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
        if self.resize_mode:
            self.root.configure(highlightbackground=t["world"])
        self.header.configure(bg=t["bg"])
        self.title_lbl.configure(bg=t["bg"], fg=t["text_sub"])
        self.status_dot.configure(bg=t["bg"])
        self.pin_btn.configure(
            bg=t["bg"],
            fg=t["fav"] if self.always_show else t["text_sub"],
            activebackground=t["btn_active"],
        )
        self.grid_drawer.configure(bg=t["bar"])
        for child in self.grid_drawer.winfo_children():
            if isinstance(child, tk.Label):
                child.configure(bg=t["bar"], fg=t["text_sub"])
        self.container.configure(bg=t["bg"])
        self.empty_lbl.configure(bg=t["bg"], fg=t["text_sub"])
        self.hover_bar.configure(bg=t["bar"])
        self.hint_lbl.configure(bg=t["bar"], fg=t["text_sub"])
        self.grip.configure(bg=t["bar"], fg=t["world"])
        self.edge_right.configure(bg=t["world"])
        self.edge_bottom.configure(bg=t["world"])
        self._sync_fav_toggle_button()
        self._sync_resize_toggle_button()

        for uid, entry in self.cards.items():
            is_fav = uid in self.favorites
            entry["frame"].configure(bg=t["card"])
            entry["top"].configure(bg=t["card"])
            entry["name"].configure(bg=t["card"], fg=t["fav"] if is_fav else t["text_main"])
            entry["time"].configure(bg=t["card"], fg=t["time"])
            entry["world"].configure(bg=t["card"], fg=t["world"])
            entry["details"].configure(bg=t["card"], fg=t["text_sub"])
            entry["state"].configure(bg=t["card"], fg=t["text_main"])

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
        self.alpha = DEFAULT_ALPHA
        self.grid_cols = 2
        self.grid_rows = 6
        self.grid_expand = "vertical"
        self.require_maximized = True
        self.always_show = False
        self.size_preset = "auto"
        self.window_w = None
        self.window_h = None
        if self.resize_mode:
            self.resize_mode = False
            self.root.configure(highlightthickness=0)
            self._set_resize_handles_visible(False)
        if self.grid_editor_open:
            self.grid_editor_open = False
            self.grid_drawer.pack_forget()
        self.root.attributes("-alpha", self._effective_alpha())
        self._apply_window_geometry()
        self.cols_var.set(self.grid_cols)
        self.rows_var.set(self.grid_rows)
        self.expand_var.set(self.grid_expand)
        self._sync_settings_vars()
        self._persist_prefs()
        self._apply_theme()
        self._rebuild_menus()
        self._schedule_hover_check()
        self._apply_visibility(self._should_show_overlay())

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
        self._settings_win = win
        win.title("Overlay Settings")
        win.configure(bg=t["bg"])
        win.attributes("-topmost", True)
        win.geometry("340x480")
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
            self._set_hover_visible(inside)
        except tk.TclError:
            pass

    def _set_hover_visible(self, visible):
        if visible == self._hover_visible:
            return
        self._hover_visible = visible
        try:
            if visible:
                pad_b = 5 if self.resize_mode else 0
                self.hover_bar.pack(fill="x", side="bottom", pady=(0, pad_b))
            else:
                self.hover_bar.pack_forget()
        except tk.TclError:
            pass
        if self.size_preset == "auto" and not self.resize_mode:
            self.root.after_idle(self._apply_window_geometry)

    def close(self):
        if self._closing:
            return
        self._closing = True
        self.running = False

        if self._hotkey_thread_id:
            user32.PostThreadMessageW(self._hotkey_thread_id, WM_QUIT, 0, 0)

        for aid in (self._after_id, self._hover_check_id, self._flash_job):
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

    def _apply_geometry_locked(self, w, h):
        w = max(220, int(w))
        h = max(110, int(h))
        self.window_w, self.window_h = w, h
        self.size_preset = "custom"
        self.root.pack_propagate(False)
        self.root.geometry(f"{w}x{h}+{self.window_x}+{self.window_y}")

    def _start_resize(self, event):
        self._resize_start = (
            event.x_root,
            event.y_root,
            max(220, self.root.winfo_width()),
            max(110, self.root.winfo_height()),
        )

    def _do_resize(self, event):
        _, _, start_w, start_h = self._resize_start
        w = start_w + (event.x_root - self._resize_start[0])
        h = start_h + (event.y_root - self._resize_start[1])
        self._apply_geometry_locked(w, h)

    def _end_resize(self, _event):
        self._persist_prefs()
        self._rebuild_menus()

    def _start_resize_x(self, event):
        self._start_resize(event)

    def _do_resize_x(self, event):
        _, _, start_w, _ = self._resize_start
        cur_h = self.window_h or max(110, self.root.winfo_height())
        self._apply_geometry_locked(start_w + (event.x_root - self._resize_start[0]), cur_h)

    def _end_resize_x(self, _event):
        self._end_resize(_event)

    def _start_resize_y(self, event):
        self._start_resize(event)

    def _do_resize_y(self, event):
        _, _, _, start_h = self._resize_start
        cur_w = self.window_w or max(220, self.root.winfo_width())
        self._apply_geometry_locked(cur_w, start_h + (event.y_root - self._resize_start[1]))

    def _end_resize_y(self, _event):
        self._end_resize(_event)

    def _set_resize_handles_visible(self, visible):
        if visible:
            self.edge_right.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne")
            self.edge_bottom.place(relx=0.0, rely=1.0, relwidth=1.0, anchor="sw")
            self.grip.place(relx=1.0, rely=1.0, x=-2, y=-2, anchor="se")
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
        else:
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, ex_style & ~WS_EX_TRANSPARENT
            )
        self.root.attributes("-alpha", self._effective_alpha())

    def toggle_click_through(self):
        if not self.running:
            return
        self.click_through = not self.click_through
        if self.click_through and self.resize_mode:
            self.resize_mode = False
            self.root.configure(highlightthickness=0)
            self._set_resize_handles_visible(False)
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

    def _play_online_sound(self):
        if not getattr(self, "sound_enabled", True):
            return

        if winsound is not None:
            def _worker():
                try:
                    flags = winsound.SND_MEMORY | winsound.SND_NODEFAULT
                    winsound.PlaySound(NOTIFY_WAV_BYTES, flags)
                except Exception as exc:
                    logging.warning("winsound memory chime failed: %s", exc)
                    if sys.platform.startswith("win"):
                        try:
                            user32.MessageBeep(0x00000040)
                        except Exception:
                            pass

            threading.Thread(target=_worker, daemon=True).start()
            return

        try:
            self.root.bell()
        except tk.TclError:
            pass

        try:
            self.root.bell()
        except tk.TclError:
            pass

    @staticmethod
    def _hex_to_rgb(hex_color):
        c = hex_color.lstrip("#")
        return tuple(int(c[i : i + 2], 16) for i in (0, 2, 4))

    @classmethod
    def _lerp_hex(cls, c1, c2, t):
        t = max(0.0, min(1.0, float(t)))
        r1, g1, b1 = cls._hex_to_rgb(c1)
        r2, g2, b2 = cls._hex_to_rgb(c2)
        r = int(r1 + (r2 - r1) * t)
        g = int(g1 + (g2 - g1) * t)
        b = int(b1 + (b2 - b1) * t)
        return f"#{r:02x}{g:02x}{b:02x}"

    def _trigger_arrival_flash(self, uids):
        if not self.running or not uids:
            return
        now = time.monotonic()
        for uid in uids:
            self._flash_until[uid] = now + self._flash_duration
        if self._flash_job is None:
            self._tick_arrival_flash()

    def _set_card_flash_tint(self, uid, strength):
        entry = self.cards.get(uid)
        if not entry:
            return
        t = self._theme
        accent = t["fav"] if uid in self.favorites else t["time"]
        bg = self._lerp_hex(t["card"], accent, strength * 0.24)
        border = self._lerp_hex(t["card"], accent, strength * 0.85)
        try:
            entry["frame"].configure(
                bg=bg,
                highlightbackground=border,
                highlightcolor=border,
                highlightthickness=1 if strength > 0.02 else 0,
            )
            entry["top"].configure(bg=bg)
            for key in ("name", "time", "world", "details", "state"):
                entry[key].configure(bg=bg)
        except tk.TclError:
            pass

    def _tick_arrival_flash(self):
        self._flash_job = None
        if not self.running:
            return
        now = time.monotonic()
        expired = []
        any_active = False

        for uid, deadline in list(self._flash_until.items()):
            remaining = deadline - now
            if remaining <= 0:
                expired.append(uid)
                self._set_card_flash_tint(uid, 0.0)
                continue
            any_active = True
            progress = 1.0 - (remaining / self._flash_duration)
            # Slightly softer ease-out so the longer fade stays readable
            strength = (1.0 - progress) ** 1.65
            self._set_card_flash_tint(uid, strength)

        for uid in expired:
            self._flash_until.pop(uid, None)

        if any_active or self._flash_until:
            self._flash_job = self.root.after(45, self._tick_arrival_flash)

    def _is_helper_window_open(self):
        for win in (self._settings_win, self._dialog):
            if win is not None:
                try:
                    if win.winfo_exists() and win.state() != "withdrawn":
                        return True
                except tk.TclError:
                    pass
        return False

    def _should_show_overlay(self):
        if (
            self.always_show
            or self.resize_mode
            or self.grid_editor_open
            or self.test_mode
            or self._is_helper_window_open()
        ):
            return True
        if not self.game_running:
            return False
        if not self.require_maximized:
            return True
        return self.game_active_and_max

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
                helper_open = self._is_helper_window_open()
                active_max_now = running_now and (
                    helper_open
                    or get_game_onscreen_state(overlay_hwnd, self.require_maximized)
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
                current_ids = {p["user_id"] for p in players}

                if self._initial_poll_done:
                    arrived = current_ids - self._seen_online_ids
                    if arrived and self.game_running:
                        if hasattr(self, "_trigger_arrival_flash"):
                            self.root.after(0, self._trigger_arrival_flash, arrived)
                        self.root.after(0, self._play_online_sound)
                else:
                    self._initial_poll_done = True
                self._seen_online_ids = current_ids

                if not self.test_mode:
                    self.players = players
                    self.players_by_id = {p["user_id"]: p for p in players}
                self._failed_polls = 0
                self.root.after(0, self._set_dot_color, self._theme["time"])
            except Exception as exc:
                self._failed_polls += 1
                logging.warning("Poll failed (%d): %s", self._failed_polls, exc)
                if self._failed_polls >= 3 and not self.test_mode:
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
        else:
            rows = min(max_rows, max(1, math.ceil(n / max_cols)))
            cols = min(max_cols, math.ceil(n / rows))
        return cols, rows

    def _render_loop(self):
        if not self.running:
            return

        if not self._visibility_initialized:
            self.game_running = is_target_process_running(TARGET_PROCESS_NAMES)
            try:
                self.game_active_and_max = self.game_running and get_game_onscreen_state(
                    self._overlay_hwnd(), self.require_maximized
                )
            except Exception:
                self.game_active_and_max = False
            self._visibility_initialized = True

        self._apply_visibility(self._should_show_overlay())
        self._schedule_hover_check()

        source_players = self.test_players if self.test_mode else self.players
        all_players = list(source_players)
        if self.test_mode:
            self.players_by_id = {p["user_id"]: p for p in all_players}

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
                self.test_mode,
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
                        frame = tk.Frame(self.container, bg=t["card"], padx=10, pady=7)
                        top = tk.Frame(frame, bg=t["card"])
                        top.pack(fill="x", pady=(0, 2))

                        name_lbl = tk.Label(
                            top,
                            text="",
                            font=("Segoe UI", 9, "bold"),
                            fg=t["text_main"],
                            bg=t["card"],
                        )
                        name_lbl.pack(side="left", padx=(0, 8))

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
                            fg=t["text_sub"],
                            bg=t["card"],
                            justify="left",
                        )
                        state_lbl = tk.Label(
                            frame,
                            text="",
                            font=("Segoe UI", 8),
                            fg=t["text_main"],
                            bg=t["card"],
                            justify="left",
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
                    rem = self._flash_until.get(uid, 0.0) - time.monotonic()
                    if rem > 0:
                        strength = (rem / self._flash_duration) ** 1.65
                        self._set_card_flash_tint(uid, strength)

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

                    wrap_w = max(120, int((self.root.winfo_width() or 280) / max(1, cols)) - 28)
                    if p["details"]:
                        entry["details"].config(text=p["details"], wraplength=wrap_w)
                        entry["details"].pack(anchor="w", pady=(1, 0))
                    else:
                        entry["details"].pack_forget()

                    if p["state"]:
                        entry["state"].config(text=p["state"], wraplength=wrap_w)
                        entry["state"].pack(anchor="w", pady=(2, 0))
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

        if self.size_preset in {"auto", "default"} and not self.resize_mode:
            self._apply_window_geometry()

        self._after_id = self.root.after(1000, self._render_loop)


if __name__ == "__main__":
    try:
        RuneLiteOverlay()
    except Exception:
        logging.exception("Overlay crashed")
        raise

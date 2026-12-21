import ctypes
from ctypes import wintypes
from functools import partial
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request

# --- CONFIG ---
API_URL = "https://runelite-status.fredriknote3.workers.dev/"
UPDATE_URL = "https://raw.githubusercontent.com/ForeheadFox/rswatcher/main/overlay.pyw"
POLL_SECONDS = 8
PROCESS_CHECK_SECONDS = 1
TARGET_PROCESS_NAMES = {"runelite.exe", "runelite64.exe"}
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


def load_prefs():
    default = {
        "favorites": [],
        "nicknames": {},
        "favorites_only": False,
        "theme": DEFAULT_THEME,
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
        return {
            "favorites": favs,
            "nicknames": nicks,
            "favorites_only": fav_only,
            "theme": theme,
        }
    except Exception as exc:
        logging.warning("Failed to load prefs: %s", exc)
        return default


def save_prefs(favorites, nicknames, favorites_only, theme=DEFAULT_THEME):
    clean_theme = theme if theme in THEMES else DEFAULT_THEME
    payload = {
        "favorites": sorted(set(favorites)),
        "nicknames": nicknames,
        "favorites_only": bool(favorites_only),
        "theme": clean_theme,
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

        self.root = tk.Tk()
        self.root.title("RuneLite Friends")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.88)
        self.root.configure(bg=self._theme["bg"])
        self.root.geometry("+40+40")
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.players = []
        self.players_by_id = {}
        self.cards = {}
        self._last_signature = None
        self._failed_polls = 0
        self.click_through = False
        self.game_running = False
        self._visibility_initialized = False
        self._hover_visible = False
        self._hover_check_id = None
        self._dialog = None
        self._updating = False
        self._drag_x = 0
        self._drag_y = 0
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
        self.empty_lbl.pack(anchor="w")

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

        # Dedicated reusable menus (avoids stale grab/binding bugs)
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

    def _append_theme_menu(self, parent_menu):
        theme_menu = tk.Menu(parent_menu, tearoff=0)
        for name in THEMES:
            marker = "✓ " if name == self.theme else ""
            theme_menu.add_command(
                label=f"{marker}{name.capitalize()}",
                command=partial(self.set_theme, name),
            )
        parent_menu.add_cascade(label="Theme", menu=theme_menu)

    def _rebuild_menus(self):
        self.menu.delete(0, "end")
        self.menu.add_command(label="Toggle Favorites Only", command=self.toggle_favorites_only)
        self.menu.add_command(
            label="Toggle Click-Through (Ctrl+Alt+T)", command=self.toggle_click_through
        )
        self.menu.add_command(label="Reset Preferences", command=self.reset_preferences)
        self.menu.add_separator()
        self._append_theme_menu(self.menu)
        self.menu.add_command(label="Check for Updates", command=self.check_for_updates)
        self.menu.add_separator()
        self.menu.add_command(label="Exit (Ctrl+Alt+Q)", command=self.close)

    def _persist_prefs(self):
        save_prefs(self.favorites, self.nicknames, self.favorites_only, self.theme)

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

    def set_theme(self, theme_name):
        theme_name = (theme_name or DEFAULT_THEME).lower()
        if theme_name not in THEMES:
            theme_name = DEFAULT_THEME
        self.theme = theme_name
        self._theme = THEMES[theme_name]
        self._persist_prefs()
        self._apply_theme()

    def cycle_theme(self):
        names = list(THEMES.keys())
        idx = (names.index(self.theme) + 1) % len(names) if self.theme in names else 0
        self.set_theme(names[idx])

    def _apply_theme(self):
        t = self._theme
        self.root.configure(bg=t["bg"])
        self.header.configure(bg=t["bg"])
        self.title_lbl.configure(bg=t["bg"], fg=t["text_sub"])
        self.status_dot.configure(bg=t["bg"])
        self.container.configure(bg=t["bg"])
        self.empty_lbl.configure(bg=t["bg"], fg=t["text_sub"])
        self.hover_bar.configure(bg=t["bar"])
        self.hint_lbl.configure(bg=t["bar"], fg=t["text_sub"])
        self._sync_fav_toggle_button()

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
        self._persist_prefs()
        self._apply_theme()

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
        self.player_menu.add_command(
            label="Toggle Favorites Only", command=self.toggle_favorites_only
        )
        self.player_menu.add_command(
            label="Toggle Click-Through (Ctrl+Alt+T)", command=self.toggle_click_through
        )
        self.player_menu.add_command(label="Reset Preferences", command=self.reset_preferences)
        self.player_menu.add_separator()
        self._append_theme_menu(self.player_menu)
        self.player_menu.add_command(label="Check for Updates", command=self.check_for_updates)
        self.player_menu.add_separator()
        self.player_menu.add_command(label="Exit (Ctrl+Alt+Q)", command=self.close)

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
        self.root.geometry(f"+{x}+{y}")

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
            changed = running_now != self.game_running
            self.game_running = running_now
            if changed and self.running:
                self.root.after(0, self._apply_visibility, running_now)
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

    def _render_loop(self):
        if not self.running:
            return

        if not self._visibility_initialized:
            self.game_running = is_target_process_running(TARGET_PROCESS_NAMES)
            self._visibility_initialized = True

        self._apply_visibility(self.game_running)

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

            for uid in list(self.cards.keys()):
                if uid not in active_ids:
                    self.cards.pop(uid)["frame"].destroy()

            if not players_snapshot:
                self.empty_lbl.config(
                    text="No favorite friends online" if self.favorites_only else "No friends playing"
                )
                self.empty_lbl.pack(anchor="w")
            else:
                self.empty_lbl.pack_forget()
                for p in players_snapshot:
                    uid = p["user_id"]
                    entry = self.cards.get(uid)
                    if entry is None:
                        frame = tk.Frame(self.container, bg=t["card"], padx=10, pady=6)
                        frame.pack(fill="x", pady=(0, 5))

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

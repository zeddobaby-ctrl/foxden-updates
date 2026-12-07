"""FoxDen Launcher: one tray icon that runs the FoxDen apps for you, plus Stream-day mode.

- Opens with Windows (you can turn that off) and sits in the system tray.
- When OBS opens, it starts FoxDen Switcher and the Auto Clipper by itself (each one can be switched off).
- Stream-day mode: one button opens OBS, starts the Switcher, the Auto Clipper and the BetterTok listener,
  and checks that everything is ready. The Auto Clipper starts clipping by itself the moment you go live.
- After the stream: a recap of kills, clips, Twitch chat peaks and TikTok stats, saved next to your clips
  (D:\\FoxDen Clips\\_recaps). When the Auto Clipper's scan of the recording finishes, the recap adds it.

It never posts, never goes live for you, and never deletes anything.
Free: needs Python with  pip install customtkinter obsws-python  (and, for the tray icon,  pip install pystray pillow).
"""

import collections
import csv
import datetime as dt
import hashlib
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

try:
    import customtkinter as ctk
except ImportError:
    ctk = None
try:
    import obsws_python as obs
except ImportError:
    obs = None
try:
    import pystray
    from PIL import Image, ImageDraw
except Exception:          # no tray add-on (or no desktop to show it on): the window still works
    pystray = None

APP_VERSION = "1.0.1"
APP_NAME = "FoxDen Launcher"
UPDATE_URL = "https://raw.githubusercontent.com/zeddobaby-ctrl/foxden-updates/main/launcher/release.json"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "launcher_config.json")
UPDATE_PENDING_PATH = os.path.join(HERE, "backups", "INSTALL_PENDING.json")
CRED_TARGET = "FoxDenLauncher/OBS"
OBS_CRED_TARGETS = (CRED_TARGET, "FoxDenAutoClipper/OBS", "FoxDenSwitcher/OBS")   # reuse a remembered password
SINGLE_INSTANCE_PORT = 47870
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "FoxDen Launcher"
TICK_MS = 1000

LAUNCHER_RELEASE_NOTES = [
    "Fixed: clicking a section in Settings (Folders, About and updates) now opens it",
    "New app: one tray icon that starts FoxDen Switcher and the Auto Clipper when OBS opens",
    "Stream-day mode: one button opens OBS, starts the apps and the BetterTok listener, and checks everything is ready",
    "Stream recap after every stream: kills, clips, Twitch chat peaks and TikTok stats",
]

# ------------------------------------------------------------------- look ----

BG = "#120b1a"            # deep plum night, not plain black
SIDEBAR = "#180e24"
CARD = "#1f1430"
CARD2 = "#2a1c40"
BORDER = "#3d2a5a"
ACCENT = "#F2793A"        # fox-coat sunset orange
ACCENT_HOVER = "#D35F27"  # deeper russet
ACCENT_SOFT = "#3b1e2a"
ON_ACCENT = "#1c0f1f"     # dark text on orange buttons
PURPLE = "#9B4DFF"        # ZEDDO fox logo purple
PURPLE_HOVER = "#8436EE"
PURPLE_SOFT = "#2f1a4f"
LAVENDER = "#CDB4FF"
TEXT = "#F4EEFB"
MUTED = "#A898BE"
# Sunset grade used for the strip under the top bar: russet fox coat -> sunset -> dusk purple
SUNSET = ("#B8461C", "#E8692C", "#FF9A4A", "#F0607A", "#A24DE8", "#6E3BD9")
GREEN = "#2ecc71"
RED = "#e5484d"
AMBER = "#f5a623"


def _mix(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#{:02x}{:02x}{:02x}".format(*[round(x + (y - x) * t) for x, y in zip(a, b)])


def gradient_strip(parent, height=4, stops=SUNSET, bg=None):
    """A thin left-to-right sunset grade that redraws itself when the window resizes."""
    canvas = tk.Canvas(parent, width=1, height=height, highlightthickness=0, bd=0, bg=bg or stops[0])

    def draw(_event=None):
        width = max(canvas.winfo_width(), 2)
        canvas.delete("all")
        step = 2
        for x in range(0, width, step):
            pos = x / max(width - 1, 1) * (len(stops) - 1)
            i = min(int(pos), len(stops) - 2)
            canvas.create_rectangle(x, 0, x + step, height, width=0, fill=_mix(stops[i], stops[i + 1], pos - i))

    canvas.bind("<Configure>", draw)
    return canvas


def make_button(parent, text, command, kind="secondary", width=None, height=38, anchor="center"):
    styles = {
        "primary": (ACCENT, ACCENT_HOVER, ON_ACCENT),
        "secondary": (CARD2, PURPLE_SOFT, TEXT),
        "danger": ("#3a1518", "#5a1d22", "#ff8a8f"),
        "link": ("transparent", CARD2, MUTED),
        "ghost": ("transparent", PURPLE_SOFT, TEXT),
        "purple": (PURPLE, PURPLE_HOVER, "#ffffff"),
    }
    fg, hover, text_color = styles[kind]
    kwargs = {"width": width} if width else {}
    return ctk.CTkButton(
        parent, text=text, command=command, height=height, corner_radius=10,
        fg_color=fg, hover_color=hover, text_color=text_color, anchor=anchor,
        font=ctk.CTkFont(size=14 if height >= 34 else 13, weight="bold" if kind in ("primary", "purple") else "normal"),
        **kwargs,
    )


def make_card(parent, **kwargs):
    """A soft rounded panel. No outline: spacing and a lighter fill do the separating."""
    return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=16, border_width=0, **kwargs)


def make_more(parent, text="More settings", open_=False):
    """A 'More settings' fold: returns (button, body). The body starts hidden so pages stay short."""
    holder = ctk.CTkFrame(parent, fg_color="transparent")
    holder.pack(fill="x", padx=8, pady=(0, 8))   # kept off the card's rounded corners
    body = ctk.CTkFrame(holder, fg_color="transparent")
    state = {"open": open_}

    def flip():
        state["open"] = not state["open"]
        button.configure(text=("\u25be  " if state["open"] else "\u25b8  ") + text)
        if state["open"]:
            body.pack(fill="x", after=button)
        else:
            body.pack_forget()

    button = ctk.CTkButton(holder, text="\u25b8  " + text, command=flip, height=32, corner_radius=8,
                           fg_color="transparent", hover_color=CARD2, text_color=LAVENDER, anchor="w",
                           font=ctk.CTkFont(size=14, weight="bold"))
    button.pack(anchor="w", padx=12, pady=(0, 4))
    if open_:
        state["open"] = False
        flip()
    return button, body


LABEL_SIZES = {11: 12, 12: 13, 13: 14}   # a little bigger everywhere: easier to read at a glance


def make_label(parent, text, size=13, bold=False, color=TEXT, **kwargs):
    # bold text at the default size is a card title: make it stand out
    size = 16 if (bold and size == 13) else LABEL_SIZES.get(size, size)
    return ctk.CTkLabel(
        parent, text=text, text_color=color, anchor=kwargs.pop("anchor", "w"),
        font=ctk.CTkFont(size=size, weight="bold" if bold else "normal"), **kwargs,
    )


def make_entry(parent, variable=None, width=240, show=None, placeholder=""):
    kwargs = {}
    if show:
        kwargs["show"] = show
    return ctk.CTkEntry(
        parent, textvariable=variable, width=width, height=38, corner_radius=10, border_width=1,
        fg_color=CARD2, border_color=BORDER, text_color=TEXT, font=ctk.CTkFont(size=14),
        placeholder_text=placeholder, **kwargs,
    )


def make_combo(parent, variable, values, width=240):
    return ctk.CTkComboBox(
        parent, variable=variable, values=list(values) or [""], width=width, height=38,
        corner_radius=10, border_width=1, fg_color=CARD2, border_color=BORDER, button_color=BORDER,
        font=ctk.CTkFont(size=14), dropdown_font=ctk.CTkFont(size=14),
        button_hover_color=PURPLE, text_color=TEXT, dropdown_fg_color=CARD2, dropdown_text_color=TEXT,
    )


def page_header(parent, title, subtitle):
    box = ctk.CTkFrame(parent, fg_color="transparent")
    make_label(box, title, size=28, bold=True).pack(anchor="w")
    make_label(box, subtitle, size=14, color=MUTED, wraplength=780, justify="left").pack(anchor="w", pady=(4, 0))
    return box


# -- remembered OBS password (Windows Credential Manager) ---------------------

def _cred_api():
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                    ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                    ("LastWritten", FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]
    return ctypes, CREDENTIAL, ctypes.windll.advapi32


def cred_save(password, target=CRED_TARGET, user="obs"):
    try:
        ctypes, CREDENTIAL, adv = _cred_api()
        blob = password.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = CREDENTIAL()
        cred.Type = 1                      # generic
        cred.TargetName = target
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = 2                   # this PC, this Windows user
        cred.UserName = user
        return bool(adv.CredWriteW(ctypes.byref(cred), 0))
    except Exception:
        return False


def cred_load(target=CRED_TARGET):
    try:
        ctypes, CREDENTIAL, adv = _cred_api()
        ptr = ctypes.POINTER(CREDENTIAL)()
        if not adv.CredReadW(target, 1, 0, ctypes.byref(ptr)):
            return None
        try:
            c = ptr.contents
            raw = bytes(ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize))
            return raw.decode("utf-16-le")
        finally:
            adv.CredFree(ptr)
    except Exception:
        return None


def cred_clear(target=CRED_TARGET):
    try:
        ctypes, CREDENTIAL, adv = _cred_api()
        adv.CredDeleteW(target, 1, 0)
    except Exception:
        pass


def atomic_write_text(path, text):
    """Write a file so a power cut can't leave it half-written: temp file, flush to disk, then swap."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)




# ================================================================ settings ====

APPS = (
    # key, name shown, files to look for (best first), single-instance port, window title, starts with OBS
    {"key": "switcher", "name": "FoxDen Switcher", "files": ("switcher.pyw",), "port": 47855,
     "title": "FoxDen Switcher", "with_obs": True, "show_by_port": True,
     "what": "Scene themes, overlays and stream apps"},
    {"key": "clipper", "name": "Auto Clipper", "files": ("foxden_clipper_beta.pyw", "foxden_clipper.pyw"),
     "port": 47861, "title": "FoxDen Auto Clipper", "with_obs": True,
     "what": "Clips your best moments by itself while you're live"},
    {"key": "edit_builder", "name": "Edit Builder", "files": ("foxden_edit_builder.pyw",), "port": None,
     "title": "FoxDen Edit Builder", "with_obs": False,
     "what": "Rough edits for DaVinci Resolve (best after the stream)"},
)
APP_BY_KEY = {a["key"]: a for a in APPS}

DEFAULTS = {
    "start_with_windows": True,     # the launcher itself opens (hidden in the tray) when Windows starts
    "with_obs": {"switcher": True, "clipper": True, "edit_builder": False},   # start these when OBS opens
    "apps_minimized": True,         # apps started by the launcher open minimized so they don't cover the game
    "bettertok_on": True,           # Stream-day mode starts the BetterTok listener too
    "bettertok_with_obs": False,    # ...and opening OBS on its own does as well
    "bettertok_path": "",           # listener.py ("" = look for it next to the other apps)
    "bettertok_log_dir": "",        # "" = <clips folder>\_bettertok
    "bettertok_mode": "local",      # local (BetterTok desktop app) or cloud (needs BETTERTOK_API_KEY)
    "paths": {},                    # app key -> file, when picked by hand
    "obs_path": "",                 # obs64.exe ("" = the usual install places)
    "clips_dir": "",                # "" = D:\FoxDen Clips (or the Auto Clipper's own setting)
    "twitch_name": "",
    "recap_popup": True,            # show the recap when a stream ends
    "auto_update_check": True,
    "remember_password": True,
}


def load_config():
    cfg = {}
    for path in (CONFIG_PATH, CONFIG_PATH + ".bak"):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            break
        except (OSError, ValueError):
            continue
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("obs", {})
    cfg.setdefault("settings", {})
    s = cfg["settings"]
    for key, value in DEFAULTS.items():
        if key not in s:
            s[key] = json.loads(json.dumps(value))
    for key, value in DEFAULTS["with_obs"].items():
        s["with_obs"].setdefault(key, value)
    if not cfg["obs"] or not s.get("twitch_name"):
        borrowed = borrow_settings(os.path.dirname(HERE))
        for key, value in borrowed.get("obs", {}).items():
            cfg["obs"].setdefault(key, value)
        if not s.get("twitch_name"):
            s["twitch_name"] = borrowed.get("twitch_name", "")
        if not s.get("clips_dir") and borrowed.get("clips_dir"):
            s["clips_dir"] = borrowed["clips_dir"]
    cfg["obs"].setdefault("host", "localhost")
    cfg["obs"].setdefault("port", 4455)
    return cfg


def save_config(cfg):
    text = json.dumps(cfg, indent=2) + "\n"
    if os.path.exists(CONFIG_PATH):
        try:
            shutil.copy2(CONFIG_PATH, CONFIG_PATH + ".bak")
        except OSError:
            pass
    atomic_write_text(CONFIG_PATH, text)


def borrow_settings(root):
    """OBS address, Twitch name and clips folder from the Auto Clipper or Switcher next door (read only)."""
    out = {}
    for name in ("auto_clipper_beta_config.json", "auto_clipper_config.json", "config.json"):
        for folder in _sibling_dirs(root):
            path = os.path.join(folder, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            o = data.get("obs") if isinstance(data.get("obs"), dict) else {}
            if o and "obs" not in out:
                out["obs"] = {k: o[k] for k in ("host", "port") if k in o}
            tw = (data.get("settings") or {}).get("twitch_name") if isinstance(data.get("settings"), dict) else ""
            if tw and not out.get("twitch_name"):
                out["twitch_name"] = str(tw).strip().lstrip("@#")
            cl = data.get("clipper") if isinstance(data.get("clipper"), dict) else {}
            if cl.get("out_dir") and not out.get("clips_dir"):
                out["clips_dir"] = cl["out_dir"]
    return out


def _sibling_dirs(root):
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    return [os.path.join(root, n) for n in names if os.path.isdir(os.path.join(root, n))]


def default_clips_dir():
    if os.name == "nt" and os.path.isdir("D:\\"):
        return os.path.join("D:\\", "FoxDen Clips")
    home = os.path.expanduser("~")
    videos = os.path.join(home, "Videos")
    return os.path.join(videos if os.path.isdir(videos) else home, "FoxDen Clips")


def clips_dir(cfg):
    return cfg["settings"].get("clips_dir") or default_clips_dir()


def recaps_dir(cfg):
    return os.path.join(clips_dir(cfg), "_recaps")


def bettertok_log_dir(cfg):
    return cfg["settings"].get("bettertok_log_dir") or os.path.join(clips_dir(cfg), "_bettertok")


# ================================================================ finding the apps ====

SKIP_FOLDERS = {"backups", "__pycache__", ".git", "node_modules", "_calib"}


def _last_used(folder):
    """When an app folder was last used: its newest settings or log file."""
    best = 0.0
    try:
        for n in os.listdir(folder):
            if n.lower().endswith((".json", ".txt")):
                try:
                    best = max(best, os.path.getmtime(os.path.join(folder, n)))
                except OSError:
                    pass
    except OSError:
        pass
    return best


def find_app(root, files, depth=2):
    """The copy of an app to run: every folder under root (2 levels) holding one of `files`.
    Ignores backups. Picks the most recently used folder, then the file listed first."""
    found = []

    def walk(folder, level):
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for i, f in enumerate(files):
            if f in names and os.path.isfile(os.path.join(folder, f)):
                found.append((_last_used(folder), -i, os.path.join(folder, f)))
        if level < depth:
            for n in sorted(names):
                p = os.path.join(folder, n)
                if n.lower() not in SKIP_FOLDERS and not n.startswith(".") and os.path.isdir(p):
                    walk(p, level + 1)
    walk(root, 1)
    if not found:
        return ""
    found.sort(reverse=True)
    return found[0][2]


def is_bettertok_listener(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return "bettertok" in f.read(4000).lower()
    except OSError:
        return False


def find_bettertok(root, extra=()):
    places = [root] + [p for p in extra if p]
    for place in places:
        for depth in (3,):
            found = []

            def walk(folder, level):
                try:
                    names = os.listdir(folder)
                except OSError:
                    return
                if "listener.py" in names and is_bettertok_listener(os.path.join(folder, "listener.py")):
                    found.append(os.path.join(folder, "listener.py"))
                if level < depth:
                    for n in sorted(names):
                        p = os.path.join(folder, n)
                        if n.lower() not in SKIP_FOLDERS and not n.startswith(".") and os.path.isdir(p):
                            walk(p, level + 1)
            walk(place, 1)
            if found:
                return found[0]
    return ""


def apps_root():
    return os.path.dirname(HERE)    # the Agentics folder: every FoxDen app has its own folder in it


def app_path(cfg, key):
    picked = cfg["settings"]["paths"].get(key, "")
    if picked and os.path.isfile(picked):
        return picked
    return find_app(apps_root(), APP_BY_KEY[key]["files"])


def bettertok_path(cfg):
    picked = cfg["settings"].get("bettertok_path", "")
    if picked and os.path.isfile(picked):
        return picked
    home = os.path.expanduser("~")
    return find_bettertok(apps_root(), extra=(os.path.join(home, "FoxDen-Claude-Backup"),
                                              os.path.join(home, "Foxden-private"),
                                              os.path.join(home, "Documents", "Foxden-private")))


# ================================================================ processes ====

NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def python_exe(console=False):
    """pythonw.exe for the apps (no black window), python.exe for the BetterTok listener (it prints)."""
    exe = sys.executable
    folder, name = os.path.split(exe)
    if os.name == "nt":
        want = "python.exe" if console else "pythonw.exe"
        cand = os.path.join(folder, want)
        if os.path.isfile(cand):
            return cand
    return exe


def port_in_use(port):
    """An app is running if its one-copy-only port is taken (each FoxDen app holds one on 127.0.0.1)."""
    if not port:
        return False
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
    except OSError:
        return True
    finally:
        s.close()
    return False


def ask_to_show(port):
    """Ask a running app to show its window (the Switcher and this launcher understand this)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as conn:
            conn.sendall(b"show")
        return True
    except OSError:
        return False


def _startupinfo(minimized):
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= 0x00000001                 # STARTF_USESHOWWINDOW
    si.wShowWindow = 7 if minimized else 1   # SW_SHOWMINNOACTIVE: don't steal focus from the game
    return si


def launch_app(path, minimized=True, args=()):
    flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen([python_exe(), path] + list(args), cwd=os.path.dirname(path),
                            startupinfo=_startupinfo(minimized), creationflags=flags, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def list_windows():
    """{hwnd: title} of visible top-level windows (Windows only)."""
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    out = {}
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                out[hwnd] = buf.value
        return True
    user32.EnumWindows(proto(each), 0)
    return out


def minimize_new_window(title_start, before, wait=30.0):
    """Tk apps don't always honour 'start minimized', so minimize the app's new window once it shows up."""
    if os.name != "nt":
        return False
    import ctypes
    deadline = time.time() + wait
    while time.time() < deadline:
        for hwnd, title in list_windows().items():
            if hwnd not in before and title.startswith(title_start):
                time.sleep(0.8)       # let it finish drawing, then tuck it away
                ctypes.windll.user32.ShowWindow(hwnd, 6)    # SW_MINIMIZE
                return True
        time.sleep(0.5)
    return False


def obs_process_running():
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
            return "obs64.exe" in out.lower()
        except Exception:
            return False
    try:
        return subprocess.run(["pgrep", "-x", "obs"], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


def find_obs_exe(cfg):
    picked = cfg["settings"].get("obs_path", "")
    if picked and os.path.isfile(picked):
        return picked
    if os.name != "nt":
        return shutil.which("obs") or ""
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Steam", "steamapps",
                              "common")):
        for name in ("obs-studio", "OBS Studio"):
            p = os.path.join(base, name, "bin", "64bit", "obs64.exe")
            if os.path.isfile(p):
                return p
    return ""


def start_obs(exe):
    # OBS must start in its own bin folder or it can't find its files
    flags = 0x00000008 if os.name == "nt" else 0
    return subprocess.Popen([exe], cwd=os.path.dirname(exe), creationflags=flags, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def python_processes_with(text):
    """True if a running Python process has `text` in its command line (finds a listener started by hand)."""
    if os.name == "nt":
        cmd = ["powershell", "-NoProfile", "-Command",
               "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
               "ForEach-Object { $_.CommandLine }"]
    else:
        cmd = ["ps", "-eo", "args"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW).stdout
    except Exception:
        return False
    return any(text.lower() in line.lower() and "python" in line.lower() for line in out.splitlines())


# -- open with Windows ----------------------------------------------------------

def startup_command():
    return '"{}" "{}" --tray'.format(python_exe(), os.path.abspath(__file__))


def startup_get():
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            value, _ = winreg.QueryValueEx(k, RUN_NAME)
            return bool(value)
    except OSError:
        return False


def startup_set(on):
    """Add or remove the launcher from Windows start-up (this user only). Returns True when it worked."""
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


# ================================================================ Twitch chat (read only) ====

class ChatListener:
    """Read-only Twitch chat (anonymous, no login). Calls on_message(user, text) from its own thread."""

    def __init__(self, channel, on_message, on_status=None, host="irc.chat.twitch.tv", port=6667):
        self.channel = channel.strip().lstrip("#@").lower()
        self.on_message = on_message
        self.on_status = on_status or (lambda s: None)
        self.host, self.port = host, port
        self.stop_event = threading.Event()
        self.status = "off"

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def stop(self):
        self.stop_event.set()
        self.status = "off"

    def _set(self, status):
        self.status = status
        self.on_status(status)

    def run(self):
        stop = self.stop_event
        while not stop.is_set():
            try:
                sock = socket.create_connection((self.host, self.port), timeout=30)
                sock.settimeout(5)
                for line in ("CAP REQ :twitch.tv/tags", "NICK justinfan{}".format(int(time.time()) % 90000 + 10000),
                             "JOIN #" + self.channel):
                    sock.sendall((line + "\r\n").encode())
                self._set("listening")
                buf = ""
                while not stop.is_set():
                    try:
                        data = sock.recv(4096)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    buf += data.decode("utf-8", "ignore")
                    while "\r\n" in buf:
                        line, buf = buf.split("\r\n", 1)
                        if line.startswith("PING"):
                            sock.sendall(("PONG" + line[4:] + "\r\n").encode())
                            continue
                        parsed = parse_privmsg(line)
                        if parsed:
                            self.on_message(*parsed)
                sock.close()
            except Exception:
                pass
            if not stop.is_set():
                self._set("reconnecting")
            stop.wait(5)


def parse_privmsg(line):
    """(user, text) from a raw Twitch IRC chat line, or None."""
    if " PRIVMSG #" not in line:
        return None
    rest = line
    if line.startswith("@"):
        rest = line.split(" ", 1)[1] if " " in line else ""
    m = re.match(r":([^!\s]+)![^\s]* PRIVMSG #\S+ :(.*)", rest)
    if not m:
        return None
    return m.group(1).lower(), m.group(2)


CHAT_BOTS = {"nightbot", "streamelements", "streamlabs", "moobot", "fossabot", "wizebot", "sery_bot",
             "soundalerts", "kofistreambot"}


# ================================================================ BetterTok (TikTok LIVE) ====

def tiktok_event(frame):
    """Normalise one BetterTok frame (desktop app or cloud format) to (kind, viewer, fields) or None.
    Same rules as the listener, so the numbers match its summary."""
    if not isinstance(frame, dict):
        return None
    d = frame.get("data") if isinstance(frame.get("data"), dict) else {}
    if "event" in frame:                      # desktop app (TikFinity style, camelCase)
        t = frame.get("event")
        who = d.get("uniqueId") or d.get("nickname")
        if t == "gift":
            if d.get("giftType") == 1 and not d.get("repeatEnd"):
                return None
            count = d.get("repeatCount") or 1
            return ("gift", who, {"diamonds": (d.get("diamondCount") or 0) * count, "gift": d.get("giftName"),
                                  "count": count})
        if t == "follow" or (t == "social" and "follow" in str(d.get("displayType", "")).lower()):
            return ("follow", who, {})
        if t == "chat":
            return ("comment", who, {"text": d.get("comment", "")})
        if t == "like":
            return ("like", who, {"count": d.get("likeCount") or 1})
        if t == "share":
            return ("share", who, {})
        if t == "member":
            return ("join", who, {})
        if t == "roomUser":
            return ("viewers", None, {"count": d.get("viewerCount") or 0})
        return None
    t = frame.get("type")                     # cloud API (snake_case)
    who = d.get("viewer_username") or d.get("display_name")
    if t == "gift":
        return ("gift", who, {"diamonds": d.get("gift_total_value", 0), "gift": d.get("gift_name"),
                              "count": d.get("gift_count", 1)})
    if t == "follow":
        return ("follow", who, {})
    if t == "comment":
        return ("comment", who, {"text": d.get("comment", "")})
    if t == "like":
        return ("like", who, {"count": d.get("like_count") or d.get("count") or 1})
    if t == "share":
        return ("share", who, {})
    if t == "join":
        return ("join", who, {"viewers": d.get("current_viewers") or 0})
    if t == "viewer_count":
        return ("viewers", None, {"count": d.get("viewer_count") or d.get("current_viewers") or 0})
    return None


def stamp_of(folder_name):
    try:
        return dt.datetime.strptime(folder_name[:19], "%Y-%m-%d_%H-%M-%S").timestamp()
    except ValueError:
        return None


def tiktok_logs(log_dir, start, end):
    """BetterTok listener log files that belong to this stream (folders are named by their start time)."""
    out = []
    for folder in _sibling_dirs(log_dir):
        ev = os.path.join(folder, "events.jsonl")
        if not os.path.isfile(ev):
            continue
        began = stamp_of(os.path.basename(folder))
        try:
            changed = os.path.getmtime(ev)
        except OSError:
            continue
        if began is not None and began > end + 60:
            continue
        if changed < start - 60:
            continue
        out.append(ev)
    return out


def tiktok_stats(files):
    if not files:
        return None
    diamonds = collections.defaultdict(int)
    gifts = collections.Counter()
    followers, comments, likes, shares, joins, peak = [], 0, 0, 0, 0, 0
    for path in files:
        try:
            f = open(path, "r", encoding="utf-8", errors="ignore")
        except OSError:
            continue
        with f:
            for line in f:
                try:
                    ev = tiktok_event(json.loads(line))
                except ValueError:
                    continue
                if not ev:
                    continue
                kind, who, x = ev
                if kind == "gift":
                    diamonds[who or "unknown"] += int(x.get("diamonds") or 0)
                    gifts[x.get("gift") or "gift"] += int(x.get("count") or 1)
                elif kind == "follow":
                    followers.append(who or "unknown")
                elif kind == "comment":
                    comments += 1
                elif kind == "like":
                    likes += int(x.get("count") or 1)
                elif kind == "share":
                    shares += 1
                elif kind == "join":
                    joins += 1
                    peak = max(peak, int(x.get("viewers") or 0))
                elif kind == "viewers":
                    peak = max(peak, int(x.get("count") or 0))
    top = sorted(diamonds.items(), key=lambda kv: -kv[1])[:5]
    return {"diamonds": sum(diamonds.values()), "top_gifters": [[n, d] for n, d in top],
            "gifts": gifts.most_common(10), "followers": followers, "comments": comments, "likes": likes,
            "shares": shares, "joins": joins, "peak_viewers": peak}


class LogTail:
    """Reads new lines of the BetterTok log while you're live, so TikTok chat gets a time (the log has none)."""

    def __init__(self):
        self.path, self.pos = None, 0

    def poll(self, path):
        if path != self.path:
            self.path = path
            try:
                self.pos = os.path.getsize(path) if path else 0    # only count what arrives from now on
            except OSError:
                self.pos = 0
            return []
        if not path:
            return []
        out = []
        try:
            with open(path, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self.pos += end + 1
        for raw in data[:end].splitlines():
            try:
                ev = tiktok_event(json.loads(raw.decode("utf-8", "ignore")))
            except ValueError:
                continue
            if ev:
                out.append(ev)
        return out


# ================================================================ the live session ====

class LiveSession:
    """What happens during one stream, kept as it goes so a recap can be made at the end.
    Saved to a small file every minute, so closing the launcher mid-stream loses nothing."""

    def __init__(self, start):
        self.start = float(start)
        self.end = None
        self.chat = collections.Counter()           # minute into the stream -> Twitch messages
        self.samples = collections.defaultdict(list)    # minute -> a few messages from it
        self.chatters = set()
        self.tiktok_chat = collections.Counter()
        self.tiktok_samples = collections.defaultdict(list)
        self.tiktok_viewers = collections.Counter()   # minute -> highest TikTok viewer count
        self.lock = threading.Lock()

    def minute(self, wall):
        return max(0, int((wall - self.start) // 60))

    def add_chat(self, wall, user, text):
        if user in CHAT_BOTS:
            return
        m = self.minute(wall)
        with self.lock:
            self.chat[m] += 1
            self.chatters.add(user)
            if len(self.samples[m]) < 4 and text.strip() and not text.startswith("!"):
                self.samples[m].append([user, text[:120]])

    def add_tiktok(self, wall, ev):
        kind, who, x = ev
        m = self.minute(wall)
        with self.lock:
            if kind == "comment":
                self.tiktok_chat[m] += 1
                if len(self.tiktok_samples[m]) < 4 and str(x.get("text", "")).strip():
                    self.tiktok_samples[m].append([who or "viewer", str(x.get("text"))[:120]])
            elif kind == "viewers":
                self.tiktok_viewers[m] = max(self.tiktok_viewers[m], int(x.get("count") or 0))

    def chat_last(self, wall, minutes=5):
        m = self.minute(wall)
        with self.lock:
            got = sum(self.chat.get(i, 0) for i in range(m - minutes + 1, m + 1))
        return got / float(minutes)

    def to_json(self):
        with self.lock:
            return {"start": self.start, "end": self.end,
                    "chat": {str(k): v for k, v in self.chat.items()},
                    "samples": {str(k): v for k, v in self.samples.items()},
                    "chatters": sorted(self.chatters),
                    "tiktok_chat": {str(k): v for k, v in self.tiktok_chat.items()},
                    "tiktok_samples": {str(k): v for k, v in self.tiktok_samples.items()},
                    "tiktok_viewers": {str(k): v for k, v in self.tiktok_viewers.items()}}

    @classmethod
    def from_json(cls, data):
        s = cls(data["start"])
        s.end = data.get("end")
        s.chat.update({int(k): int(v) for k, v in (data.get("chat") or {}).items()})
        for k, v in (data.get("samples") or {}).items():
            s.samples[int(k)] = list(v)
        s.chatters = set(data.get("chatters") or [])
        s.tiktok_chat.update({int(k): int(v) for k, v in (data.get("tiktok_chat") or {}).items()})
        for k, v in (data.get("tiktok_samples") or {}).items():
            s.tiktok_samples[int(k)] = list(v)
        s.tiktok_viewers.update({int(k): int(v) for k, v in (data.get("tiktok_viewers") or {}).items()})
        return s


def live_session_path(cfg):
    return os.path.join(recaps_dir(cfg), "_live_session.json")


# ================================================================ the recap ====

KILL_KINDS = ("kill", "double kill", "triple kill", "multi-kill")


def hms(seconds):
    seconds = max(0, int(seconds))
    return "{}:{:02d}:{:02d}".format(seconds // 3600, seconds // 60 % 60, seconds % 60)


def length_text(seconds):
    m = int(seconds // 60)
    return "{} h {} min".format(m // 60, m % 60) if m >= 60 else "{} min".format(m)


def clock(wall):
    t = time.localtime(wall)
    return time.strftime("%I:%M %p", t).lstrip("0")


def peaks(counts, samples=None, top=3, gap=3, least=3):
    """The busiest minutes, at least `gap` minutes apart, so one long hype moment isn't listed three times."""
    picked = []
    for minute, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if n < least:
            break
        if any(abs(minute - p["minute"]) < gap for p in picked):
            continue
        picked.append({"minute": minute, "count": n, "samples": list((samples or {}).get(minute, []))[:3]})
        if len(picked) >= top:
            break
    return sorted(picked, key=lambda p: p["minute"])


def read_live_moments(root, start, end):
    """Moments the Auto Clipper spotted live (kills, hype, close calls...) between start and end."""
    out = []
    try:
        f = open(os.path.join(root, "live_moments.jsonl"), "r", encoding="utf-8")
    except OSError:
        return out
    with f:
        for line in f:
            try:
                m = json.loads(line)
                wall = float(m.get("wall", 0))
            except (ValueError, TypeError, AttributeError):
                continue
            if start <= wall <= end:
                out.append({"at": wall - start, "kind": str(m.get("kind", ""))})
    return out


def kill_streaks(kill_times, within=15.0):
    """Group kills that came close together: [[t1, t2], [t3], ...]."""
    streaks = []
    for t in sorted(kill_times):
        if streaks and t - streaks[-1][-1] <= within:
            streaks[-1].append(t)
        else:
            streaks.append([t])
    return streaks


def live_clips(root, start, end):
    """Clips the Auto Clipper made while you were live: '<date> live\\shorts\\*.mp4' made in the stream window."""
    out = []
    for folder in _sibling_dirs(root):
        if not os.path.basename(folder).endswith(" live"):
            continue
        shorts = os.path.join(folder, "shorts")
        try:
            names = os.listdir(shorts)
        except OSError:
            continue
        for n in names:
            p = os.path.join(shorts, n)
            if not n.lower().endswith(".mp4"):
                continue
            try:
                t = os.path.getmtime(p)
            except OSError:
                continue
            if start - 60 <= t <= end + 900:
                out.append({"path": p, "at": max(0.0, t - start), "reason": clip_reason(n)})
    return sorted(out, key=lambda c: c["at"])


def clip_reason(name):
    """'2026-12-01_21-04-33_war-thunder_kill.mp4' -> 'kill'."""
    base = os.path.splitext(name)[0]
    base = re.sub(r"-\d+$", "", base)
    parts = base.split("_")
    return parts[-1].replace("-", " ") if len(parts) >= 4 else ""


def scan_results(root, after):
    """The Auto Clipper's after-stream scans that finished after `after` (moments.csv in a recording folder)."""
    out = []
    for folder in _sibling_dirs(root):
        name = os.path.basename(folder)
        if name.startswith(("_", ".")) or name.endswith(" live") or name in ("Archive",):
            continue
        path = os.path.join(folder, "moments.csv")
        try:
            if os.path.getmtime(path) < after:
                continue
            with open(path, "r", encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
        except (OSError, ValueError, csv.Error):
            continue
        kinds = collections.Counter()
        shorts = longs = player = 0
        for r in rows:
            if r.get("vertical short"):
                shorts += 1
                kinds[r.get("kind", "")] += 1
            if r.get("long-form segment"):
                longs += 1
            if (r.get("target") or "").strip() == "player":
                player += 1
        out.append({"folder": folder, "recording": name, "shorts": shorts, "long": longs, "player_kills": player,
                    "kinds": dict(kinds)})
    return out


def scan_running(root):
    try:
        return any(n.startswith(".scan_") and n.endswith(".lock") for n in os.listdir(root))
    except OSError:
        return False


def build_recap(session, root, tiktok_files=(), now=None):
    now = now or time.time()
    start, end = session.start, session.end or now
    moments = read_live_moments(root, start, end)
    kills = [m["at"] for m in moments if m["kind"] in KILL_KINDS]
    streaks = kill_streaks(kills)
    kinds = collections.Counter(m["kind"] for m in moments if m["kind"] not in KILL_KINDS)
    clips = live_clips(root, start, end)
    with session.lock:
        chat = dict(session.chat)
        samples = {k: list(v) for k, v in session.samples.items()}
        chatters = len(session.chatters)
        tchat = dict(session.tiktok_chat)
        tsamples = {k: list(v) for k, v in session.tiktok_samples.items()}
    tiktok = tiktok_stats(list(tiktok_files))
    if tiktok is not None:
        tiktok["chat_peaks"] = peaks(tchat, tsamples)
    scans = scan_results(root, end)
    return {
        "app": "FoxDen Launcher {}".format(APP_VERSION),
        "start": start, "end": end, "seconds": end - start,
        "title": time.strftime("%a %b %d", time.localtime(start)).replace(" 0", " "),
        "kills": {"count": len(kills), "times": kills, "best_streak": max((len(s) for s in streaks), default=0),
                  "streaks": [[s[0], len(s)] for s in streaks if len(s) >= 2]},
        "moments": dict(kinds),
        "clips": clips,
        "chat": {"messages": sum(chat.values()), "chatters": chatters,
                 "per_minute": round(sum(chat.values()) / max((end - start) / 60.0, 1.0), 1),
                 "peaks": peaks(chat, samples)},
        "tiktok": tiktok,
        "scan": {"done": bool(scans), "running": scan_running(root), "recordings": scans},
    }


def recap_markdown(r):
    lines = ["# Stream recap: {}".format(r["title"]), "",
             "{} to {} ({})".format(clock(r["start"]), clock(r["end"]), length_text(r["seconds"])), ""]
    k = r["kills"]
    lines += ["## Kills (seen live)", "",
              "- Player kills: {}".format(k["count"]),
              "- Best streak: {}".format(k["best_streak"] or "-")]
    lines += ["- {} kills in a row at {}".format(n, hms(t)) for t, n in k["streaks"]]
    if k["times"]:
        lines.append("- Times: " + ", ".join(hms(t) for t in k["times"]))
    lines += ["", "## Clips made live ({})".format(len(r["clips"])), ""]
    lines += ["- {} {}: {}".format(hms(c["at"]), c["reason"] or "clip", os.path.basename(c["path"]))
              for c in r["clips"]] or ["- None"]
    if r["moments"]:
        lines += ["", "Other moments: " + ", ".join("{} x{}".format(n, c) for n, c in
                                                     sorted(r["moments"].items(), key=lambda kv: -kv[1]))]
    c = r["chat"]
    lines += ["", "## Twitch chat", "",
              "- Messages: {} from {} chatters ({} a minute)".format(c["messages"], c["chatters"], c["per_minute"])]
    for p in c["peaks"]:
        lines.append("- Peak at {}: {} messages in a minute".format(hms(p["minute"] * 60), p["count"]))
        lines += ["  - {}: {}".format(u, t) for u, t in p["samples"]]
    t = r.get("tiktok")
    lines += ["", "## TikTok LIVE (BetterTok)", ""]
    if t:
        lines += ["- New followers: {}".format(len(t["followers"])),
                  "- Diamonds: {}".format(t["diamonds"]),
                  "- Peak viewers: {}".format(t["peak_viewers"] or "-"),
                  "- Comments: {}, likes: {}, shares: {}".format(t["comments"], t["likes"], t["shares"])]
        if t["top_gifters"]:
            lines.append("- Top gifters: " + ", ".join("{} ({})".format(n, d) for n, d in t["top_gifters"]))
        for p in t.get("chat_peaks") or []:
            lines.append("- Chat peak at {}: {} comments in a minute".format(hms(p["minute"] * 60), p["count"]))
    else:
        lines.append("- No BetterTok log for this stream.")
    s = r["scan"]
    lines += ["", "## After-stream scan", ""]
    if s["recordings"]:
        for x in s["recordings"]:
            lines.append("- {}: {} shorts, {} long pieces, {} player kills".format(
                x["recording"], x["shorts"], x["long"], x["player_kills"]))
    else:
        lines.append("- Still waiting for the Auto Clipper's scan of the recording.")
    lines += ["", "_Made by {}_".format(r["app"])]
    return "\n".join(lines) + "\n"


def save_recap(cfg, recap):
    folder = os.path.join(recaps_dir(cfg), time.strftime("%Y-%m-%d_%H-%M", time.localtime(recap["start"])))
    os.makedirs(folder, exist_ok=True)
    atomic_write_text(os.path.join(folder, "recap.json"), json.dumps(recap, indent=2))
    atomic_write_text(os.path.join(folder, "recap.md"), recap_markdown(recap))
    return folder


def load_recaps(cfg, limit=60):
    out = []
    for folder in sorted(_sibling_dirs(recaps_dir(cfg)), reverse=True):
        if os.path.basename(folder).startswith("_"):
            continue
        try:
            with open(os.path.join(folder, "recap.json"), "r", encoding="utf-8") as f:
                r = json.load(f)
            r["folder"] = folder
            out.append(r)
        except (OSError, ValueError):
            continue
        if len(out) >= limit:
            break
    return out


# ================================================================ OBS + stream watcher ====

class StreamWatch:
    """Runs in the background: is OBS open, is it connected, are we live. Starts/ends sessions,
    listens to Twitch chat while live and reads the BetterTok log. Talks to the window through `events`."""

    def __init__(self, cfg, events, password_source, obs_probe=obs_process_running, every=3.0):
        self.cfg = cfg
        self.events = events
        self.password_source = password_source     # () -> password or None
        self.obs_probe = obs_probe
        self.every = every
        self.client = None
        self.obs_open = False
        self.connected = False
        self.auth_failed = False
        self.live = False
        self.replay = None           # True / False / None (unknown)
        self.recording = None
        self.scene = ""
        self.session = None
        self.chat = None
        self.tail = LogTail()
        self.stop_event = threading.Event()
        self.last_save = 0.0
        self.error = ""
        self.resumed_end = None

    def start(self):
        self.resume_session()
        threading.Thread(target=self.run, daemon=True).start()
        return self

    def stop(self):
        self.stop_event.set()
        if self.chat:
            self.chat.stop()
        self.save_session()

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.step()
            except Exception:
                traceback.print_exc()
            self.stop_event.wait(self.every)

    # -- one look -----------------------------------------------------------------
    def step(self):
        now = time.time()
        was_open = self.obs_open
        self.obs_open = bool(self.obs_probe())
        if self.obs_open != was_open:
            self.events.put(("obs_open", self.obs_open))
        if not self.connected and (self.obs_open or self.obs_probe is None):
            self.connect()
        if self.connected:
            try:
                st = self.client.get_stream_status()
                live, duration = bool(st.output_active), float(getattr(st, "output_duration", 0) or 0) / 1000.0
            except Exception as exc:
                self.lost(str(exc))
                live, duration = None, 0
            if live is not None:
                self.read_extras()
                if live and not self.live:
                    self.went_live(now - duration if duration > 0 else now)
                elif not live and self.live:
                    self.stream_ended(now)
                elif not live and self.session is not None:
                    # a stream from before the launcher (re)started has ended: finish its recap
                    self.live = True
                    self.stream_ended(self.resumed_end or now)
        elif self.live and not self.obs_open:
            self.stream_ended(now)            # OBS was closed while live
        if self.live and self.session is not None:
            self.read_tiktok(now)
            if now - self.last_save >= 60:
                self.save_session()
        self.events.put(("status", None))

    def connect(self):
        if obs is None:
            self.error = "obsws-python is not installed"
            return
        password = self.password_source()
        o = self.cfg["obs"]
        try:
            self.client = obs.ReqClient(host=o.get("host", "localhost"), port=int(o.get("port", 4455)),
                                        password=password or "", timeout=4)
            self.connected, self.auth_failed, self.error = True, False, ""
            self.events.put(("connected", True))
        except Exception as exc:
            self.client = None
            self.connected = False
            text = str(exc).lower()
            self.auth_failed = "auth" in text or "4009" in text or "password" in text
            self.error = str(exc)

    def reconnect(self):
        self.lost("")

    def lost(self, why):
        try:
            if self.client is not None:
                self.client.disconnect()
        except Exception:
            pass
        self.client = None
        if self.connected:
            self.events.put(("connected", False))
        self.connected = False
        self.error = why

    def read_extras(self):
        try:
            self.replay = bool(self.client.get_replay_buffer_status().output_active)
        except Exception:
            self.replay = None
        try:
            self.recording = bool(self.client.get_record_status().output_active)
        except Exception:
            self.recording = None
        try:
            self.scene = self.client.get_current_program_scene().current_program_scene_name
        except Exception:
            pass

    def start_replay_buffer(self):
        try:
            self.client.start_replay_buffer()
            return True
        except Exception:
            return False

    # -- live --------------------------------------------------------------------
    def went_live(self, start):
        self.live = True
        if self.session is None or abs(self.session.start - start) > 180 or self.session.end:
            self.session = LiveSession(start)
        self.tail = LogTail()
        self.start_chat()
        self.save_session()
        self.events.put(("live", self.session.start))

    def stream_ended(self, now):
        self.live = False
        if self.chat:
            self.chat.stop()
            self.chat = None
        session = self.session
        if session is None:
            return
        session.end = now
        self.save_session()
        self.session = None
        try:
            os.remove(live_session_path(self.cfg))
        except OSError:
            pass
        self.events.put(("ended", session))

    def start_chat(self):
        name = self.cfg["settings"].get("twitch_name", "").strip()
        if self.chat:
            self.chat.stop()
            self.chat = None
        if name:
            s = self.session
            self.chat = ChatListener(name, lambda user, text: s.add_chat(time.time(), user, text))
            self.chat.start()

    def read_tiktok(self, now):
        files = tiktok_logs(bettertok_log_dir(self.cfg), self.session.start, now)
        newest = max(files, key=lambda p: os.path.getmtime(p)) if files else None
        for ev in self.tail.poll(newest):
            self.session.add_tiktok(now, ev)

    def save_session(self):
        self.last_save = time.time()
        s = self.session
        if s is None:
            return
        try:
            os.makedirs(recaps_dir(self.cfg), exist_ok=True)
            atomic_write_text(live_session_path(self.cfg), json.dumps(s.to_json()))
        except Exception:
            pass

    def resume_session(self):
        """Launcher restarted mid-stream: carry on with the same session (chat counts so far included)."""
        try:
            with open(live_session_path(self.cfg), "r", encoding="utf-8") as f:
                data = json.load(f)
            if not data.get("end") and time.time() - float(data["start"]) < 16 * 3600:
                self.session = LiveSession.from_json(data)
                self.resumed_end = os.path.getmtime(live_session_path(self.cfg))
        except (OSError, ValueError, KeyError, TypeError):
            pass



# ==== FoxDen smooth updates: begin ==========================================================
# Shared by FoxDen Switcher and the FoxDen Auto Clipper. Edit tools/smooth_update_block.py in the
# repo, then run tools/sync_smooth_update.py, so both apps keep the exact same code.
# It expects the host app to define: ctk, tk, HERE, colours (BG, CARD, CARD2, ACCENT, ACCENT_HOVER,
# ON_ACCENT, PURPLE, PURPLE_SOFT, LAVENDER, TEXT, MUTED, SIDEBAR, BORDER, GREEN, RED, AMBER, SUNSET),
# make_button, make_label, gradient_strip, and the stdlib modules it imports.

SU_ACTIVE = ("checking", "downloading", "installing", "restarting")


def su_ver_tuple(text):
    parts = []
    for piece in str(text).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def su_notes(raw):
    """Changelog notes as a clean list of lines (manifests may give a list or one string)."""
    if isinstance(raw, (list, tuple)):
        items = [str(n).strip() for n in raw]
    else:
        items = [line.strip().lstrip("•-* ").strip() for line in str(raw or "").splitlines()]
    return [n[:300] for n in items if n][:20]


def su_fetch(url, user_agent, limit=1_000_000, timeout=15, progress=None):
    req = urllib.request.Request(url, headers={"User-Agent": user_agent, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        try:
            total = int(getattr(resp, "headers", {}).get("Content-Length") or 0)
        except Exception:
            total = 0
        chunks, got = [], 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
            if got > limit:
                raise ValueError("The download was bigger than expected, so it was stopped.")
            if progress and total:
                progress(min(got / total, 1.0))
        return b"".join(chunks)


def su_plan(manifest, base, allowed):
    """Check every file the manifest lists before anything is downloaded."""
    files = manifest.get("files") or []
    if not files:
        raise ValueError("This update lists no files.")
    base = Path(base).resolve()
    plan = []
    for f in files:
        rel = str(f.get("path", "")).replace("\\", "/")
        target = (base / rel).resolve()
        ok = (rel and not rel.startswith("/") and ".." not in Path(rel).parts and base in target.parents and
              allowed(rel, target) and str(f.get("url", "")).lower().startswith("https://") and
              len(str(f.get("sha256", ""))) == 64)
        if not ok:
            raise ValueError("The update lists a file this app won't install: {}".format(rel or "(empty)"))
        plan.append((rel, target, f["url"], str(f["sha256"]).lower()))
    return plan


def su_install(blobs, base, from_version, to_version, pending_path):
    """Back up what gets replaced (backups\\v<old>), then swap each file in atomically.
    A marker file lets the next start undo a half-finished install (PC switched off mid-way)."""
    base = Path(base).resolve()
    backup = base / "backups" / ("v" + from_version)
    for rel, target, data in blobs:
        if target.exists():
            dest = backup / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, dest)
    backup.mkdir(parents=True, exist_ok=True)
    os.makedirs(os.path.dirname(pending_path), exist_ok=True)
    tmp = pending_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"from": from_version, "to": to_version, "backup": str(backup)}, f)
    os.replace(tmp, pending_path)
    for rel, target, data in blobs:
        target.parent.mkdir(parents=True, exist_ok=True)
        new = target.with_name(target.name + ".new")
        with open(new, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(new, target)
    os.remove(pending_path)
    return backup


def su_recover(pending_path, base):
    """Run at start-up. Returns a note for the user if a cut-off install had to be undone, else ""."""
    if not os.path.exists(pending_path):
        return ""
    note = ""
    try:
        with open(pending_path, "r", encoding="utf-8") as f:
            info = json.load(f)
        backup = Path(info["backup"])
        base = Path(base).resolve()
        if backup.is_dir():
            for f in backup.rglob("*"):
                if f.is_file():
                    target = (base / f.relative_to(backup)).resolve()
                    if base in target.parents:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        tmp = target.with_name(target.name + ".new")
                        shutil.copy2(f, tmp)
                        os.replace(tmp, target)
        note = "An update was cut off last time, so v{} was put back. Close the app fully and open it again.".format(
            info.get("from", "?"))
    except Exception as exc:
        return "An update was cut off and could not be undone by itself ({}). Use Settings > About > " \
               "Restore previous version.".format(exc)
    try:
        os.remove(pending_path)
    except OSError:
        pass
    return note


class SmoothUpdater:
    """One-click updates: check -> download in the background -> install -> restart by itself.

    States: idle, checking, latest, downloading, ready, waiting (app busy, installs when free),
    installing, restarting, error. Pages subscribe with on_change(callback)."""

    def __init__(self, app, name, version, url, user_agent, allowed, pending_path, restart,
                 busy=None, busy_text="", base=None):
        self.app = app
        self.name = name
        self.version = version
        self.url = url                    # a string, or a function returning one (the Switcher's link can change)
        self.user_agent = user_agent
        self.allowed = allowed
        self.pending_path = pending_path
        self.restart = restart            # restart(): start a fresh copy that waits for this one, then quit
        self.busy = busy                  # busy(): True while installing now would interrupt something
        self.busy_text = busy_text
        self.base = base or HERE
        self.state = "idle"
        self.manifest = None
        self.plan = None
        self.blobs = None
        self.progress = 0.0
        self.error = ""
        self.want_install = False
        self.checked_at = ""
        self._listeners = []
        self._result = None
        self._silent = False

    # -- state ---------------------------------------------------------------
    @property
    def new_version(self):
        return str((self.manifest or {}).get("version", ""))

    @property
    def new_notes(self):
        return su_notes((self.manifest or {}).get("notes"))

    def on_change(self, callback):
        self._listeners.append(callback)
        callback(self)

    def _set(self, state, **fields):
        self.state = state
        for key, value in fields.items():
            setattr(self, key, value)
        for callback in list(self._listeners):
            try:
                callback(self)
            except Exception:
                pass

    def _run(self, work, done, poll_ms=150):
        """Run work() on a thread; call done(kind, payload) back on the Tk thread."""
        box = {}

        def runner():
            try:
                box["r"] = ("ok", work())
            except Exception as exc:
                box["r"] = ("err", str(exc) or exc.__class__.__name__)

        threading.Thread(target=runner, daemon=True).start()

        def poll():
            if "r" not in box:
                if self.state == "downloading":
                    self._set("downloading")          # progress repaint
                self.app.after(poll_ms, poll)
                return
            done(*box["r"])

        self.app.after(poll_ms, poll)

    # -- actions -------------------------------------------------------------
    def check(self, silent=False):
        if self.state in SU_ACTIVE or self.state in ("ready", "waiting"):
            return
        url = self.url() if callable(self.url) else self.url
        if not str(url).lower().startswith("https://"):
            if not silent:
                self._set("error", error="The update link must start with https://")
            return
        self._silent = silent
        if not silent:
            self._set("checking", error="")

        def work():
            data = json.loads(su_fetch(url, self.user_agent).decode("utf-8"))
            if not isinstance(data, dict) or "version" not in data:
                raise ValueError("The update file has no version in it.")
            return data

        self._run(work, self._checked)

    def _checked(self, kind, payload):
        self.checked_at = time.strftime("%I:%M %p").lstrip("0")
        if kind == "err":
            if self._silent:
                self._set("idle" if self.state in ("idle", "checking") else self.state)
            else:
                self._set("error", error="Couldn't reach the update server. Check the internet and try again.\n"
                                         "({})".format(payload[:160]))
            return
        if su_ver_tuple(payload["version"]) <= su_ver_tuple(self.version):
            self._set("latest", manifest=None, error="")
            return
        try:
            plan = su_plan(payload, self.base, self.allowed)
        except Exception as exc:
            self._set("error", manifest=payload, error=str(exc))
            return
        self._set("downloading", manifest=payload, plan=plan, blobs=None, progress=0.0, error="")
        self._download()

    def _download(self):
        plan = self.plan
        total = len(plan)

        def work():
            blobs = []
            for i, (rel, target, url, digest) in enumerate(plan):
                def prog(frac, i=i):
                    self.progress = (i + frac) / total
                data = su_fetch(url, self.user_agent, limit=50_000_000, timeout=60, progress=prog)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError("{} didn't match its fingerprint, so nothing was changed.".format(rel))
                blobs.append((rel, target, data))
                self.progress = (i + 1) / total
            return blobs

        self._run(work, self._downloaded)

    def _downloaded(self, kind, payload):
        if kind == "err":
            self.want_install = False
            self._set("error", error="The download didn't finish: {}".format(payload[:200]))
            return
        self._set("ready", blobs=payload, progress=1.0)
        if self.want_install:
            self.install()

    def install(self):
        """The one button. Works from any state that has an update waiting."""
        if self.state == "downloading":
            self.want_install = True
            self._set("downloading")
            return
        if self.state == "error" and not self.blobs:
            self.check()
            return
        if self.state not in ("ready", "waiting", "error") or not self.blobs:
            return
        if self.busy is not None and self.busy():
            self.want_install = True
            self._set("waiting")
            self.app.after(5000, self._retry_waiting)
            return
        self._set("installing", error="")
        self.app.after(700, self._do_install)    # let "Installing..." paint before the disk work

    def cancel_wait(self):
        if self.state == "waiting":
            self.want_install = False
            self._set("ready")

    def _retry_waiting(self):
        if self.state == "waiting" and self.want_install:
            self.install()

    def _do_install(self):
        try:
            su_install(self.blobs, self.base, self.version, self.new_version, self.pending_path)
        except Exception as exc:
            self._set("error", error="Installing failed ({}). Nothing is lost: use Restore previous version "
                                     "if the app misbehaves.".format(str(exc)[:160]))
            return
        try:
            settings = self.app.cfg.setdefault("settings", {})
            settings["just_updated"] = {"from": self.version, "to": self.new_version, "notes": self.new_notes}
            self.app.save_cfg()
        except Exception:
            pass
        self._set("restarting")
        self.app.after(2200, self.restart)


class WhatsNewDialog(ctk.CTkToplevel if ctk is not None else object):
    """A small sheet with one version's changes. Optional action button (e.g. Update now)."""

    def __init__(self, app, title, version, notes, action=None, action_text=""):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.configure(fg_color=BG)
        self.resizable(False, False)
        width, height = 560, 520
        try:
            x = app.winfo_rootx() + max((app.winfo_width() - width) // 2, 0)
            y = app.winfo_rooty() + max((app.winfo_height() - height) // 3, 0)
            self.geometry("{}x{}+{}+{}".format(width, height, x, y))
        except Exception:
            self.geometry("{}x{}".format(width, height))
        self.transient(app)
        gradient_strip(self, height=4).pack(fill="x")
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=28, pady=(22, 6))
        make_label(head, "WHAT'S NEW", size=12, bold=True, color=ACCENT).pack(anchor="w")
        make_label(head, "Version {}".format(version), size=26, bold=True).pack(anchor="w", pady=(2, 0))
        body = ctk.CTkScrollableFrame(self, fg_color=CARD, corner_radius=14)
        body.pack(fill="both", expand=True, padx=24, pady=(10, 12))
        for note in (notes or ["Small fixes and polish."]):
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(fill="x", padx=10, pady=6)
            make_label(row, "●", size=11, color=ACCENT).pack(side="left", anchor="n", padx=(0, 10), pady=(3, 0))
            make_label(row, note, color=TEXT, wraplength=430, justify="left").pack(side="left", fill="x")
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=24, pady=(0, 20))
        self.close_btn = make_button(foot, "Got it", self.destroy, width=110)
        self.close_btn.pack(side="right")
        if action is not None:
            def go():
                self.destroy()
                action()
            self.action_btn = make_button(foot, action_text or "Update now", go, kind="primary", width=170)
            self.action_btn.pack(side="right", padx=(0, 10))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.after(50, self._focus)

    def _focus(self):
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass


class UpdateCard(ctk.CTkFrame):
    """The version card: name + version on the left, What's new and one smart button on the right,
    a quiet status line under it. The button walks through Check -> Update -> Downloading -> Installing ->
    Restarting by itself."""

    def __init__(self, parent, app, updater, label, installed_notes):
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.up = updater
        self.installed_notes = installed_notes
        card = ctk.CTkFrame(self, fg_color=CARD, corner_radius=14)
        card.pack(fill="x")
        left = ctk.CTkFrame(card, fg_color="transparent")
        left.pack(side="left", padx=22, pady=16)
        make_label(left, label, bold=True).pack(anchor="w")
        make_label(left, updater.version, size=15, color=LAVENDER).pack(anchor="w")
        self.action = ctk.CTkButton(card, text="Check for updates", command=self.clicked, width=200, height=40,
                                    corner_radius=10, fg_color=CARD2, hover_color=PURPLE_SOFT, text_color=TEXT,
                                    text_color_disabled=LAVENDER, font=ctk.CTkFont(size=14, weight="bold"))
        self.action.pack(side="right", padx=(8, 18), pady=16)
        self.whats_new = ctk.CTkButton(card, text="WHAT'S NEW", command=self.show_whats_new, width=120, height=40,
                                       corner_radius=10, fg_color="transparent", hover_color=CARD2, text_color=TEXT,
                                       font=ctk.CTkFont(size=13, weight="bold"))
        self.whats_new.pack(side="right")
        self.bar = ctk.CTkProgressBar(self, height=4, corner_radius=2, fg_color=CARD2, progress_color=ACCENT)
        self.bar.set(0)
        self.note = ctk.CTkLabel(self, text="", text_color=MUTED, anchor="e", justify="right",
                                 font=ctk.CTkFont(size=13, slant="italic"))
        self.note.pack(fill="x", pady=(8, 0))
        updater.on_change(self.render)

    def clicked(self):
        st = self.up.state
        if st in ("idle", "latest") or (st == "error" and not self.up.blobs):
            self.up.check()
        elif st == "waiting":
            self.up.cancel_wait()
        else:
            self.up.install()

    def show_whats_new(self):
        if self.up.manifest and self.up.state not in ("latest", "idle"):
            WhatsNewDialog(self.app, "What's new", self.up.new_version, self.up.new_notes,
                           action=self.up.install, action_text="Update now")
        else:
            WhatsNewDialog(self.app, "What's new", self.up.version, self.installed_notes)

    def _button(self, text, kind="secondary", enabled=True):
        colours = {"primary": (ACCENT, ACCENT_HOVER, ON_ACCENT), "busy": (PURPLE_SOFT, PURPLE_SOFT, LAVENDER),
                   "secondary": (CARD2, PURPLE_SOFT, TEXT)}[kind]
        self.action.configure(text=text, fg_color=colours[0], hover_color=colours[1], text_color=colours[2],
                              state="normal" if enabled else "disabled")

    def render(self, up):
        st, new = up.state, up.new_version
        pct = int(round(up.progress * 100))
        show_bar = st in ("downloading", "installing", "restarting")
        if st in ("idle", "latest"):
            self._button("Check for updates")
            text = ("You're on the latest version. Checked at {}.".format(up.checked_at)
                    if st == "latest" else "")
            self.note.configure(text=text, text_color=MUTED)
        elif st == "checking":
            self._button("Checking...", "busy", False)
            self.note.configure(text="Looking for updates...", text_color=MUTED)
        elif st == "downloading":
            if up.want_install:
                self._button("Downloading {}%".format(pct), "busy", False)
                self.note.configure(text="Downloading update. The app will restart by itself when it's done.",
                                    text_color=MUTED)
            else:
                self._button("Update to {}".format(new), "primary")
                self.note.configure(text="Version {} is here. Getting it ready in the background ({}%).".format(new, pct),
                                    text_color=MUTED)
        elif st == "ready":
            self._button("Update to {}".format(new), "primary")
            self.note.configure(text="Version {} is ready. One click installs it and restarts the app.".format(new),
                                text_color=MUTED)
        elif st == "waiting":
            self._button("Cancel update")
            self.note.configure(text=up.busy_text or "The update installs as soon as the app is free.", text_color=AMBER)
        elif st == "installing":
            self._button("Installing...", "busy", False)
            self.note.configure(text="Installing update. The app will restart soon.", text_color=MUTED)
        elif st == "restarting":
            self._button("Restarting...", "busy", False)
            self.note.configure(text="Installing update. The app will restart soon.", text_color=MUTED)
        elif st == "error":
            self._button("Try again" if not up.blobs else "Update to {}".format(new), "secondary")
            self.note.configure(text=up.error, text_color=RED)
        if show_bar:
            self.bar.set(1.0 if st != "downloading" else up.progress)
            if not self.bar.winfo_ismapped():
                self.bar.pack(fill="x", padx=14, pady=(6, 0), before=self.note)
        elif self.bar.winfo_ismapped():
            self.bar.pack_forget()


class SettingsShell(ctk.CTkFrame):
    """A settings page with its own section list on the left (grouped, like a desktop app's settings)
    and one section shown at a time on the right."""

    def __init__(self, master, groups, footer=None):
        super().__init__(master, fg_color=BG)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        nav = ctk.CTkFrame(self, fg_color=SIDEBAR, width=230, corner_radius=0)
        nav.grid(row=0, column=0, sticky="ns")
        nav.grid_propagate(False)
        nav.pack_propagate(False)
        make_label(nav, "SETTINGS", size=15, bold=True, color=TEXT).pack(anchor="w", padx=26, pady=(28, 10))
        ctk.CTkFrame(nav, height=1, fg_color=BORDER).pack(fill="x", padx=20, pady=(0, 6))
        self.stack = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.stack.grid(row=0, column=1, sticky="nsew")
        self.stack.grid_columnconfigure(0, weight=1)
        self.stack.grid_rowconfigure(0, weight=1)
        self.sections, self.buttons, self.marks = {}, {}, {}
        self.current = None
        for gi, (group, items) in enumerate(groups):
            if gi:
                ctk.CTkFrame(nav, height=1, fg_color=BORDER).pack(fill="x", padx=20, pady=(10, 0))
            make_label(nav, group, size=11, bold=True, color="#7d6c96").pack(anchor="w", padx=26, pady=(14, 4))
            for name, build in items:
                row = ctk.CTkFrame(nav, fg_color="transparent")
                row.pack(fill="x", padx=(8, 14), pady=1)
                mark = ctk.CTkFrame(row, width=4, height=26, corner_radius=2, fg_color=SIDEBAR)
                mark.pack(side="left", padx=(0, 6))
                button = ctk.CTkButton(row, text=name, anchor="w", height=38, corner_radius=8,
                                       fg_color="transparent", hover_color=PURPLE_SOFT, text_color=MUTED,
                                       font=ctk.CTkFont(size=14), command=lambda n=name: self.open(n))
                button.pack(side="left", fill="x", expand=True)
                pane = ctk.CTkScrollableFrame(self.stack, fg_color=BG)
                pane.grid(row=0, column=0, sticky="nsew")
                pane.grid_columnconfigure(0, weight=1)
                make_label(pane, name.upper(), size=20, bold=True, color=LAVENDER).pack(anchor="w", padx=36,
                                                                                         pady=(30, 16))
                build(pane)
                self.sections[name], self.buttons[name], self.marks[name] = pane, button, mark
        if footer is not None:
            ctk.CTkFrame(nav, height=1, fg_color=BORDER).pack(fill="x", padx=20, pady=(12, 8))
            text, command = footer
            ctk.CTkButton(nav, text=text, anchor="w", height=36, corner_radius=8, fg_color="transparent",
                          hover_color="#3a1518", text_color="#ff8a8f", font=ctk.CTkFont(size=14, weight="bold"),
                          command=command).pack(fill="x", padx=(18, 14))
        self.open(groups[0][1][0][0])

    def open(self, name):
        self.current = name
        for key, button in self.buttons.items():
            active = key == name
            button.configure(fg_color=CARD if active else "transparent", text_color=TEXT if active else MUTED,
                             font=ctk.CTkFont(size=14, weight="bold" if active else "normal"))
            self.marks[key].configure(fg_color=ACCENT if active else SIDEBAR)
        pane = self.sections[name]
        getattr(pane, "_parent_frame", pane).tkraise()   # a scrollable pane must raise its outer frame


def su_section_title(parent, text):
    make_label(parent, text, size=13, bold=True, color=MUTED).pack(anchor="w", padx=36, pady=(18, 8))


def su_toggle_row(parent, title, detail, variable, command):
    """A setting with a title, a line of explanation, and a switch on the right."""
    row = ctk.CTkFrame(parent, fg_color="transparent")
    row.pack(fill="x", padx=36, pady=(4, 10))
    sw = ctk.CTkSwitch(row, text="", variable=variable, command=command, progress_color=PURPLE, width=46,
                       switch_width=44, switch_height=22)
    sw.pack(side="right", anchor="n", pady=(2, 0))
    text = ctk.CTkFrame(row, fg_color="transparent")
    text.pack(side="left", fill="x", expand=True)
    make_label(text, title, size=15, bold=True).pack(anchor="w")
    if detail:
        make_label(text, detail, size=12, color=MUTED, wraplength=540, justify="left").pack(anchor="w", pady=(2, 0))
    return sw


class UpdateToast(ctk.CTkFrame):
    """Top-bar pill after a restart: 'Updated to vX  ·  What's new'. Goes away by itself."""

    def __init__(self, bar, app, version, notes, ms=25000):
        super().__init__(bar, fg_color=PURPLE_SOFT, corner_radius=14)
        make_label(self, "✓  Updated to {}".format(version), size=13, bold=True, color=TEXT).pack(
            side="left", padx=(14, 6), pady=6)
        ctk.CTkButton(self, text="What's new", width=90, height=28, corner_radius=8, fg_color="transparent",
                      hover_color=CARD2, text_color=ACCENT, font=ctk.CTkFont(size=13, weight="bold"),
                      command=lambda: WhatsNewDialog(app, "What's new", version, notes)).pack(side="left", padx=(0, 4))
        ctk.CTkButton(self, text="✕", width=28, height=28, corner_radius=8, fg_color="transparent",
                      hover_color=CARD2, text_color=MUTED, command=self.destroy).pack(side="left", padx=(0, 6))
        self.after(ms, self._gone)

    def _gone(self):
        try:
            self.destroy()
        except Exception:
            pass


def su_after_restart(app, bar, version, notes_fallback):
    """On start-up: if the last run installed this version, say so (once)."""
    settings = app.cfg.get("settings", {})
    info = settings.pop("just_updated", None)
    if not info:
        return None
    try:
        app.save_cfg()
    except Exception:
        pass
    if str(info.get("to")) != str(version):
        return None
    toast = UpdateToast(bar, app, version, su_notes(info.get("notes")) or notes_fallback)
    toast.pack(side="right", padx=(0, 10), pady=12)
    return toast

# ==== FoxDen smooth updates: end ============================================================


# ================================================================ window ====

def dot(parent, color):
    return make_label(parent, "●", size=14, color=color)


class StatusRow(ctk.CTkFrame):
    """One line of the 'ready to go live' list: dot, name, detail, and an optional button."""

    def __init__(self, parent, name):
        super().__init__(parent, fg_color="transparent")
        self.pack(fill="x", padx=18, pady=3)
        self.dot = dot(self, MUTED)
        self.dot.pack(side="left", padx=(0, 10))
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(side="left", fill="x", expand=True)
        make_label(box, name, size=14, bold=True).pack(anchor="w")
        self.detail = make_label(box, "", size=12, color=MUTED, wraplength=520, justify="left")
        self.detail.pack(anchor="w")
        self.button = make_button(self, "", lambda: None, width=130, height=32)
        self.action = None
        self.state = None

    def set(self, color, detail, action_text="", action=None):
        state = (color, detail, action_text)
        if state == self.state:
            return
        self.state = state
        self.dot.configure(text_color=color)
        self.detail.configure(text=detail)
        if action_text and action:
            self.button.configure(text=action_text, command=action)
            if not self.button.winfo_ismapped():
                self.button.pack(side="right")
        elif self.button.winfo_ismapped():
            self.button.pack_forget()


class Tile(ctk.CTkFrame):
    def __init__(self, parent, label, value="-", color=TEXT):
        super().__init__(parent, fg_color=CARD2, corner_radius=14)
        self.value = make_label(self, value, size=26, bold=True, color=color)
        self.value.pack(anchor="w", padx=16, pady=(12, 0))
        make_label(self, label, size=12, color=MUTED).pack(anchor="w", padx=16, pady=(0, 12))

    def set(self, value):
        self.value.configure(text=str(value))


class StreamDayPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        body = ctk.CTkScrollableFrame(self, fg_color=BG)
        body.pack(fill="both", expand=True, padx=8, pady=8)
        page_header(body, "Stream day", "One click gets everything ready. Clipping starts by itself the moment "
                                        "you go live, and you get a recap when the stream ends.").pack(
            anchor="w", padx=24, pady=(18, 14))

        hero = make_card(body)
        hero.pack(fill="x", padx=24, pady=(0, 14))
        left = ctk.CTkFrame(hero, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True, padx=22, pady=20)
        self.hero_title = make_label(left, "Ready when you are", size=22, bold=True)
        self.hero_title.pack(anchor="w")
        self.hero_text = make_label(left, "", size=13, color=MUTED, wraplength=520, justify="left")
        self.hero_text.pack(anchor="w", pady=(4, 0))
        self.go_button = make_button(hero, "▶  Start stream day", self.app.start_stream_day, kind="primary",
                                     width=230, height=52)
        self.go_button.pack(side="right", padx=22, pady=20)

        self.live_card = make_card(body)
        tiles = ctk.CTkFrame(self.live_card, fg_color="transparent")
        tiles.pack(fill="x", padx=16, pady=16)
        self.tiles = {}
        for i, (key, label) in enumerate((("time", "Live for"), ("kills", "Player kills"), ("clips", "Clips made"),
                                           ("chat", "Chat a minute"), ("tiktok", "TikTok viewers"))):
            t = Tile(tiles, label, color=ACCENT if key == "kills" else TEXT)
            t.grid(row=0, column=i, sticky="ew", padx=6)
            tiles.grid_columnconfigure(i, weight=1)
            self.tiles[key] = t

        card = make_card(body)
        card.pack(fill="x", padx=24, pady=(0, 14))
        make_label(card, "Ready to go live", bold=True).pack(anchor="w", padx=18, pady=(16, 6))
        self.rows = {}
        for key, name in (("obs", "OBS"), ("connection", "OBS connection"), ("switcher", "FoxDen Switcher"),
                          ("clipper", "Auto Clipper"), ("replay", "Replay buffer"), ("chat", "Twitch chat"),
                          ("bettertok", "BetterTok listener (TikTok LIVE)")):
            self.rows[key] = StatusRow(card, name)
        ctk.CTkFrame(card, height=10, fg_color="transparent").pack()

        self.last_card = make_card(body)
        self.last_card.pack(fill="x", padx=24, pady=(0, 20))
        self.last_text = make_label(self.last_card, "No stream recaps yet. Your first one shows here after you "
                                                    "end a stream.", size=13, color=MUTED, wraplength=600,
                                    justify="left")
        self.last_text.pack(side="left", padx=18, pady=16)
        self.last_button = make_button(self.last_card, "Open recap", self.open_last, width=130)
        self.last = None

    def refresh(self):
        recaps = load_recaps(self.app.cfg, limit=1)
        self.last = recaps[0] if recaps else None
        if self.last:
            r = self.last
            self.last_text.configure(text="Last stream: {}, {}.  {} player kills, {} clips, {} chat messages.".format(
                r["title"], length_text(r["seconds"]), r["kills"]["count"], len(r["clips"]), r["chat"]["messages"]),
                text_color=TEXT)
            if not self.last_button.winfo_ismapped():
                self.last_button.pack(side="right", padx=18)
        self.update_view()

    def open_last(self):
        if self.last:
            self.app.show_recap(self.last)

    def update_view(self):
        app, w = self.app, self.app.watch
        s = app.cfg["settings"]
        if w.live and w.session is not None:
            self.hero_title.configure(text="●  You're live", text_color=RED)
            self.hero_text.configure(text="Everything's running. Your recap shows up here when the stream ends.")
            self.go_button.configure(text="●  LIVE", state="disabled", fg_color=RED, text_color_disabled="#ffffff")
            if not self.live_card.winfo_ismapped():
                self.live_card.pack(fill="x", padx=24, pady=(0, 14), after=self.hero_card())
            now = time.time()
            ss = w.session
            moments = read_live_moments(clips_dir(app.cfg), ss.start, now)
            self.tiles["time"].set(hms(now - ss.start))
            self.tiles["kills"].set(sum(1 for m in moments if m["kind"] in KILL_KINDS))
            self.tiles["clips"].set(len(live_clips(clips_dir(app.cfg), ss.start, now)))
            self.tiles["chat"].set("{:.0f}".format(ss.chat_last(now)) if w.chat else "-")
            v = max(ss.tiktok_viewers.values()) if ss.tiktok_viewers else 0
            last = ss.tiktok_viewers.get(ss.minute(now)) or ss.tiktok_viewers.get(ss.minute(now) - 1) or v
            self.tiles["tiktok"].set(last or "-")
        else:
            if self.live_card.winfo_ismapped():
                self.live_card.pack_forget()
            on = app.stream_day_on
            self.hero_title.configure(text="Stream day is on" if on else "Ready when you are",
                                      text_color=ACCENT if on else TEXT)
            self.hero_text.configure(text=(
                "Go live in OBS whenever you're ready. The Auto Clipper starts clipping by itself."
                if on else "Opens OBS, starts the Switcher, the Auto Clipper{} and checks it's all ready.".format(
                    " and the BetterTok listener" if s.get("bettertok_on") else "")))
            self.go_button.configure(text="✓  All set" if on and app.all_ready() else
                                     "▶  Start stream day", state="normal", fg_color=ACCENT)
        self.update_rows()

    def hero_card(self):
        return self.go_button.master

    def update_rows(self):
        app, w = self.app, self.app.watch
        r = self.rows
        if w.obs_open:
            r["obs"].set(GREEN, "Open")
        elif find_obs_exe(app.cfg):
            r["obs"].set(MUTED, "Not open", "Open OBS", app.open_obs)
        else:
            r["obs"].set(AMBER, "Not open, and OBS wasn't found in the usual place (pick it in Settings).")
        if w.connected:
            r["connection"].set(GREEN, "Connected" + ("  ·  " + w.scene if w.scene else ""))
        elif w.auth_failed:
            r["connection"].set(RED, "OBS said no to the password. Type it in the box at the top.")
        elif w.obs_open:
            r["connection"].set(AMBER, "Connecting... (in OBS: Tools > WebSocket Server Settings > Enable)")
        else:
            r["connection"].set(MUTED, "Connects by itself when OBS is open")
        for key in ("switcher", "clipper"):
            a = APP_BY_KEY[key]
            path = app.paths.get(key, "")
            if not path:
                r[key].set(AMBER, "Not found next to the launcher (pick it on the Apps page)", "Apps",
                           lambda: app.show_page("Apps"))
            elif app.app_running(key):
                r[key].set(GREEN, "Running", "Show", lambda k=key: app.open_app(k))
            else:
                r[key].set(MUTED, "Not running", "Start", lambda k=key: app.open_app(k))
        if not w.connected:
            r["replay"].set(MUTED, "Checked once OBS is connected")
        elif w.replay:
            r["replay"].set(GREEN, "On (live clips work)")
        elif w.replay is False:
            r["replay"].set(AMBER, "Off. The Auto Clipper turns it on when clipping starts.", "Turn on",
                            app.turn_on_replay)
        else:
            r["replay"].set(RED, "Not set up. In OBS: Settings > Output > Replay Buffer > tick Enable (60 s).")
        name = app.cfg["settings"].get("twitch_name", "")
        if not name:
            r["chat"].set(AMBER, "Add your Twitch name in Settings for chat peaks in the recap", "Settings",
                          lambda: app.show_page("Settings"))
        elif w.chat is not None and w.chat.status == "listening":
            r["chat"].set(GREEN, "Listening to #{} (read only)".format(name))
        elif w.live:
            r["chat"].set(AMBER, "Connecting to #{}...".format(name))
        else:
            r["chat"].set(MUTED, "Listens to #{} while you're live (read only)".format(name))
        b = app.bettertok_state()
        r["bettertok"].set(*b)


class AppsPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        body = ctk.CTkScrollableFrame(self, fg_color=BG)
        body.pack(fill="both", expand=True, padx=8, pady=8)
        page_header(body, "Apps", "Your FoxDen apps, each in its own folder. Tick the ones that should start "
                                  "by themselves when OBS opens.").pack(anchor="w", padx=24, pady=(18, 14))
        self.rows = {}
        s = app.cfg["settings"]
        for a in APPS:
            card = make_card(body)
            card.pack(fill="x", padx=24, pady=(0, 10))
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=18, pady=(14, 4))
            d = dot(top, MUTED)
            d.pack(side="left", padx=(0, 10))
            make_label(top, a["name"], bold=True).pack(side="left")
            status = make_label(top, "", size=12, color=MUTED)
            status.pack(side="left", padx=12)
            btn = make_button(top, "Start", lambda k=a["key"]: app.open_app(k), width=110, height=32)
            btn.pack(side="right")
            make_label(card, a["what"], size=12, color=MUTED).pack(anchor="w", padx=18)
            low = ctk.CTkFrame(card, fg_color="transparent")
            low.pack(fill="x", padx=18, pady=(6, 14))
            var = tk.BooleanVar(value=bool(s["with_obs"].get(a["key"])))
            ctk.CTkSwitch(low, text="Start when OBS opens and on stream day", variable=var,
                          progress_color=ACCENT, button_color=TEXT, text_color=TEXT,
                          command=lambda k=a["key"], v=var: self.toggle(k, v)).pack(side="left")
            make_button(low, "Change file...", lambda k=a["key"]: self.pick(k), kind="link", width=110,
                        height=28).pack(side="right")
            path_lbl = make_label(card, "", size=11, color="#7d6c96")
            path_lbl.pack(anchor="w", padx=18, pady=(0, 12))
            self.rows[a["key"]] = (d, status, btn, path_lbl)

        card = make_card(body)
        card.pack(fill="x", padx=24, pady=(6, 10))
        make_label(card, "BetterTok listener (TikTok LIVE)", bold=True).pack(anchor="w", padx=18, pady=(14, 2))
        make_label(card, "Logs gifts, follows and TikTok chat while you're live. It needs the BetterTok desktop "
                         "app open. Its logs feed the TikTok part of your recap.", size=12, color=MUTED,
                   wraplength=640, justify="left").pack(anchor="w", padx=18)
        low = ctk.CTkFrame(card, fg_color="transparent")
        low.pack(fill="x", padx=18, pady=(8, 4))
        self.bt_var = tk.BooleanVar(value=bool(s.get("bettertok_on")))
        ctk.CTkSwitch(low, text="Start it on stream day", variable=self.bt_var, progress_color=ACCENT,
                      button_color=TEXT, text_color=TEXT, command=self.toggle_bt).pack(side="left")
        self.bt_obs_var = tk.BooleanVar(value=bool(s.get("bettertok_with_obs")))
        ctk.CTkSwitch(low, text="Also when OBS opens", variable=self.bt_obs_var, progress_color=ACCENT,
                      button_color=TEXT, text_color=TEXT, command=self.toggle_bt).pack(side="left", padx=(18, 0))
        make_button(low, "Change file...", self.pick_bt, kind="link", width=110, height=28).pack(side="right")
        self.bt_path = make_label(card, "", size=11, color="#7d6c96", wraplength=640, justify="left")
        self.bt_path.pack(anchor="w", padx=18, pady=(0, 12))

        card = make_card(body)
        card.pack(fill="x", padx=24, pady=(6, 20))
        make_label(card, "The launcher itself", bold=True).pack(anchor="w", padx=18, pady=(14, 6))
        self.win_var = tk.BooleanVar(value=bool(s.get("start_with_windows")))
        ctk.CTkSwitch(card, text="Open the launcher when Windows starts (it waits quietly in the tray)",
                      variable=self.win_var, progress_color=ACCENT, button_color=TEXT, text_color=TEXT,
                      command=self.toggle_windows).pack(anchor="w", padx=18, pady=3)
        self.min_var = tk.BooleanVar(value=bool(s.get("apps_minimized")))
        ctk.CTkSwitch(card, text="Open apps minimized so they don't cover the game", variable=self.min_var,
                      progress_color=ACCENT, button_color=TEXT, text_color=TEXT,
                      command=self.toggle_min).pack(anchor="w", padx=18, pady=3)
        make_label(card, "The tray icon needs one free add-on: pip install pystray pillow" if pystray is None
                   else "Closing the window keeps the launcher in the tray (bottom right, near the clock).",
                   size=12, color=AMBER if pystray is None else MUTED).pack(anchor="w", padx=18, pady=(6, 14))

    def refresh(self):
        app = self.app
        for a in APPS:
            d, status, btn, path_lbl = self.rows[a["key"]]
            path = app.paths.get(a["key"], "")
            running = app.app_running(a["key"])
            d.configure(text_color=GREEN if running else (MUTED if path else AMBER))
            status.configure(text="Running" if running else ("Not running" if path else "Not found"))
            btn.configure(text="Show" if running else "Start", state="normal" if path else "disabled")
            path_lbl.configure(text=path or "Put it in its own folder next to the launcher's folder, or pick the file.")
        bt = app.bt_path
        self.bt_path.configure(text=bt or "listener.py wasn't found next to the apps. Pick it with Change file.")

    def toggle(self, key, var):
        self.app.cfg["settings"]["with_obs"][key] = bool(var.get())
        self.app.save_cfg()

    def toggle_bt(self):
        s = self.app.cfg["settings"]
        s["bettertok_on"], s["bettertok_with_obs"] = bool(self.bt_var.get()), bool(self.bt_obs_var.get())
        self.app.save_cfg()
        self.app.pages["Stream day"].update_view()

    def toggle_min(self):
        self.app.cfg["settings"]["apps_minimized"] = bool(self.min_var.get())
        self.app.save_cfg()

    def toggle_windows(self):
        on = bool(self.win_var.get())
        self.app.cfg["settings"]["start_with_windows"] = on
        self.app.save_cfg()
        if os.name == "nt" and not startup_set(on):
            self.app.flash("Windows didn't allow the start-up change", AMBER)
        else:
            self.app.flash("Opens with Windows" if on else "Won't open with Windows any more")

    def pick(self, key):
        from tkinter import filedialog
        a = APP_BY_KEY[key]
        path = filedialog.askopenfilename(title="Pick " + a["name"],
                                          filetypes=[("FoxDen app", " ".join(a["files"])), ("Python", "*.pyw *.py")])
        if path:
            self.app.cfg["settings"]["paths"][key] = path
            self.app.save_cfg()
            self.app.find_paths()
            self.refresh()

    def pick_bt(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(title="Pick the BetterTok listener", filetypes=[("listener.py", "*.py")])
        if path:
            self.app.cfg["settings"]["bettertok_path"] = path
            self.app.save_cfg()
            self.app.find_paths()
            self.refresh()


class RecapsPage(ctk.CTkFrame):
    """The list of stream recaps, and one recap in full."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.body = ctk.CTkScrollableFrame(self, fg_color=BG)
        self.body.pack(fill="both", expand=True, padx=8, pady=8)
        self.showing = None

    def clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def refresh(self):
        if self.showing is not None:
            self.show(self.showing)
        else:
            self.show_list()

    def show_list(self):
        self.showing = None
        self.clear()
        page_header(self.body, "Stream recaps", "One after every stream. Saved in {} as recap.md and "
                                                "recap.json.".format(recaps_dir(self.app.cfg))).pack(
            anchor="w", padx=24, pady=(18, 14))
        recaps = load_recaps(self.app.cfg)
        if not recaps:
            card = make_card(self.body)
            card.pack(fill="x", padx=24)
            make_label(card, "No recaps yet. End a stream with the launcher open and your first one shows up here.",
                       color=MUTED).pack(anchor="w", padx=18, pady=18)
            return
        for r in recaps:
            card = make_card(self.body)
            card.pack(fill="x", padx=24, pady=(0, 8))
            box = ctk.CTkFrame(card, fg_color="transparent")
            box.pack(side="left", padx=18, pady=12, fill="x", expand=True)
            make_label(box, "{}  ·  {}".format(r["title"], clock(r["start"])), bold=True).pack(anchor="w")
            make_label(box, "{}   ·   {} player kills   ·   {} clips   ·   {} chat messages{}".format(
                length_text(r["seconds"]), r["kills"]["count"], len(r["clips"]), r["chat"]["messages"],
                "   ·   {} TikTok follows".format(len(r["tiktok"]["followers"])) if r.get("tiktok") else ""),
                size=12, color=MUTED).pack(anchor="w")
            make_button(card, "Open", lambda x=r: self.show(x), width=100, height=34).pack(side="right", padx=18)

    def show(self, r):
        # re-read from disk: the scan may have added to it since
        try:
            with open(os.path.join(r["folder"], "recap.json"), "r", encoding="utf-8") as f:
                fresh = json.load(f)
            fresh["folder"] = r["folder"]
            r = fresh
        except (OSError, ValueError, KeyError):
            pass
        self.showing = r
        self.clear()
        b = self.body
        head = ctk.CTkFrame(b, fg_color="transparent")
        head.pack(fill="x", padx=24, pady=(14, 4))
        make_button(head, "←  All recaps", self.show_list, kind="link", width=120, height=30).pack(anchor="w")
        page_header(b, "Stream recap: " + r["title"], "{} to {}  ·  {}".format(
            clock(r["start"]), clock(r["end"]), length_text(r["seconds"]))).pack(anchor="w", padx=24, pady=(4, 12))
        tiles = ctk.CTkFrame(b, fg_color="transparent")
        tiles.pack(fill="x", padx=18, pady=(0, 12))
        t = r.get("tiktok")
        vals = [("Player kills", r["kills"]["count"], ACCENT), ("Best streak", r["kills"]["best_streak"] or "-", TEXT),
                ("Clips made", len(r["clips"]), TEXT), ("Chat messages", r["chat"]["messages"], TEXT)]
        if t:
            vals.append(("TikTok follows", len(t["followers"]), LAVENDER))
        for i, (label, value, color) in enumerate(vals):
            Tile(tiles, label, str(value), color).grid(row=0, column=i, sticky="ew", padx=6)
            tiles.grid_columnconfigure(i, weight=1)

        acts = ctk.CTkFrame(b, fg_color="transparent")
        acts.pack(fill="x", padx=24, pady=(0, 12))
        make_button(acts, "Open clips folder", lambda: open_path(clips_dir(self.app.cfg)), width=160).pack(
            side="left")
        make_button(acts, "Open Edit Builder", self.app.build_edit, kind="purple", width=170).pack(side="left",
                                                                                                padx=10)
        make_button(acts, "Open recap file", lambda: open_path(os.path.join(r["folder"], "recap.md")),
                    kind="ghost", width=150).pack(side="left")

        def section(title):
            card = make_card(b)
            card.pack(fill="x", padx=24, pady=(0, 12))
            make_label(card, title, bold=True).pack(anchor="w", padx=18, pady=(14, 6))
            return card

        def line(card, text, color=TEXT, size=13):
            make_label(card, text, size=size, color=color, wraplength=760, justify="left").pack(anchor="w", padx=18,
                                                                                               pady=1)

        k = r["kills"]
        card = section("Kills seen live")
        if k["times"]:
            line(card, "At " + ", ".join(hms(x) for x in k["times"]) + " into the stream.")
            for at, n in k["streaks"]:
                line(card, "★  {} kills in a row at {}".format(n, hms(at)), ACCENT)
        else:
            line(card, "No player kills were seen live (the scan below may still find some).", MUTED)
        if r["moments"]:
            line(card, "Other moments: " + ", ".join("{} ×{}".format(n, c) for n, c in
                                                      sorted(r["moments"].items(), key=lambda kv: -kv[1])), MUTED, 12)
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

        card = section("Clips made live ({})".format(len(r["clips"])))
        for c in r["clips"][:30]:
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=18, pady=1)
            make_label(row, "{}   {}".format(hms(c["at"]), c["reason"] or "clip"), size=13).pack(side="left")
            make_button(row, "Play", lambda p=c["path"]: open_path(p), kind="ghost", width=70, height=28).pack(
                side="right")
        if not r["clips"]:
            line(card, "None this time.", MUTED)
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

        c = r["chat"]
        card = section("Twitch chat")
        line(card, "{} messages from {} chatters, about {} a minute.".format(c["messages"], c["chatters"],
                                                                            c["per_minute"]))
        for p in c["peaks"]:
            line(card, "▲  Peak at {}: {} messages in one minute".format(hms(p["minute"] * 60), p["count"]),
                 ACCENT)
            for u, text in p["samples"]:
                line(card, "      {}: {}".format(u, text), MUTED, 12)
        if not c["peaks"]:
            line(card, "No big chat peaks.", MUTED)
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

        card = section("TikTok LIVE")
        if t:
            line(card, "{} new followers  ·  {} diamonds  ·  peak {} viewers  ·  {} comments  ·  "
                       "{} likes".format(len(t["followers"]), t["diamonds"], t["peak_viewers"] or "-", t["comments"],
                                         t["likes"]))
            if t["top_gifters"]:
                line(card, "Top gifters: " + ", ".join("{} ({})".format(n, d) for n, d in t["top_gifters"]))
            if t["followers"]:
                line(card, "New followers: " + ", ".join(t["followers"][:25]) +
                     (" and {} more".format(len(t["followers"]) - 25) if len(t["followers"]) > 25 else ""), MUTED, 12)
            for p in t.get("chat_peaks") or []:
                line(card, "▲  Chat peak at {}: {} comments in one minute".format(hms(p["minute"] * 60),
                                                                                      p["count"]), ACCENT)
        else:
            line(card, "No BetterTok log for this stream.", MUTED)
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

        s = r["scan"]
        card = section("After-stream scan")
        if s["recordings"]:
            for x in s["recordings"]:
                line(card, "{}: {} shorts, {} long pieces, {} player kills".format(
                    x["recording"], x["shorts"], x["long"], x["player_kills"]))
        else:
            line(card, "Waiting for the Auto Clipper to scan the recording. This recap updates by itself when "
                       "it's done.", MUTED)
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()


def open_path(path, make=False):
    try:
        if make:
            os.makedirs(path, exist_ok=True)
        if os.name == "nt":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        messagebox.showinfo(APP_NAME, "Couldn't open {}:\n\n{}".format(path, exc))


def launcher_update_allowed(rel, target):
    return "/" not in rel and target.parent == Path(HERE).resolve() and target.suffix.lower() in (".pyw", ".py")


class LauncherSettingsPage(ctk.CTkFrame):
    SECTION_UPDATES = "About and updates"

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.updater = app.updater
        s = app.cfg["settings"]
        self.host_var = tk.StringVar(value=str(app.cfg["obs"]["host"]))
        self.port_var = tk.StringVar(value=str(app.cfg["obs"]["port"]))
        self.twitch_var = tk.StringVar(value=s.get("twitch_name", ""))
        self.obs_var = tk.StringVar(value=s.get("obs_path", ""))
        self.clips_var = tk.StringVar(value=s.get("clips_dir", ""))
        self.btlog_var = tk.StringVar(value=s.get("bettertok_log_dir", ""))
        self.popup_var = tk.BooleanVar(value=bool(s.get("recap_popup", True)))
        self.upd_auto_var = tk.BooleanVar(value=bool(s.get("auto_update_check", True)))
        self.shell = SettingsShell(self, [
            ("GENERAL", [("OBS and Twitch", self.build_general), ("Folders", self.build_folders)]),
            ("APP", [(self.SECTION_UPDATES, self.build_about)]),
        ], footer=("Quit", app.quit_app))
        self.shell.pack(fill="both", expand=True)

    def grid_rows(self, pane, rows):
        g = ctk.CTkFrame(pane, fg_color="transparent")
        g.pack(fill="x", padx=36, pady=(10, 4))
        for r, (label, var, w, placeholder) in enumerate(rows):
            make_label(g, label, color=MUTED, size=12, width=130).grid(row=r, column=0, sticky="w", pady=3)
            make_entry(g, var, width=w, placeholder=placeholder).grid(row=r, column=1, sticky="w", padx=10, pady=3)
        return g

    def build_general(self, pane):
        su_section_title(pane, "OBS")
        make_label(pane, "The launcher reuses the OBS password the Switcher or Auto Clipper remembered.",
                   color=MUTED, size=12).pack(anchor="w", padx=36)
        self.grid_rows(pane, (("OBS host", self.host_var, 200, "localhost"), ("OBS port", self.port_var, 100, "4455"),
                              ("OBS program", self.obs_var, 420, "found by itself")))
        ctk.CTkFrame(pane, height=1, fg_color=BORDER).pack(fill="x", padx=36, pady=(14, 0))
        su_section_title(pane, "TWITCH")
        self.grid_rows(pane, (("Twitch name", self.twitch_var, 200, "your channel"),))
        make_label(pane, "Used for chat peaks in the recap. Read only: the launcher never types in chat.",
                   color=MUTED, size=12).pack(anchor="w", padx=36, pady=(4, 0))
        su_section_title(pane, "RECAP")
        su_toggle_row(pane, "Show the recap when a stream ends", "Pops the launcher up with your recap.",
                      self.popup_var, self.save)
        make_button(pane, "Save", self.save, kind="primary", width=110).pack(anchor="w", padx=36, pady=(16, 20))

    def build_folders(self, pane):
        su_section_title(pane, "WHERE THINGS ARE")
        self.grid_rows(pane, (("Clips folder", self.clips_var, 420, default_clips_dir()),
                              ("BetterTok logs", self.btlog_var, 420, os.path.join(default_clips_dir(), "_bettertok"))))
        make_label(pane, "Leave a box empty to use the folder shown in grey. Recaps go in the clips folder's "
                         "_recaps folder.", color=MUTED, size=12, wraplength=640, justify="left").pack(
            anchor="w", padx=36, pady=(4, 0))
        make_button(pane, "Save", self.save, kind="primary", width=110).pack(anchor="w", padx=36, pady=(16, 20))

    def build_about(self, pane):
        self.card = UpdateCard(pane, self.app, self.updater, "FoxDen Launcher version", LAUNCHER_RELEASE_NOTES)
        self.card.pack(fill="x", padx=36)
        su_section_title(pane, "UPDATES")
        su_toggle_row(pane, "Look for updates by myself",
                      "Checks when the app opens and every few hours, then gets the update ready in the background. "
                      "It never installs without your click.", self.upd_auto_var, self.save_updates)

    def refresh(self):
        pass

    def open_updates(self):
        self.shell.open(self.SECTION_UPDATES)

    def save(self):
        cfg, s = self.app.cfg, self.app.cfg["settings"]
        cfg["obs"]["host"] = self.host_var.get().strip() or "localhost"
        try:
            cfg["obs"]["port"] = int(self.port_var.get().strip() or 4455)
        except ValueError:
            messagebox.showerror("Port", "The OBS port must be a number (usually 4455).")
            return
        s["twitch_name"] = self.twitch_var.get().strip().lstrip("@#")
        s["obs_path"] = self.obs_var.get().strip().strip('"')
        s["clips_dir"] = self.clips_var.get().strip().strip('"')
        s["bettertok_log_dir"] = self.btlog_var.get().strip().strip('"')
        s["recap_popup"] = bool(self.popup_var.get())
        if self.app.save_cfg():
            self.app.watch.reconnect()
            self.app.flash("Settings saved")

    def save_updates(self):
        self.app.cfg["settings"]["auto_update_check"] = bool(self.upd_auto_var.get())
        if self.app.save_cfg():
            self.app.flash("Saved update settings")


def make_tray_image():
    """A small fox head in FoxDen orange with a purple ring, drawn in code (no image files needed)."""
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.ellipse([1, 1, 63, 63], fill=(155, 77, 255, 255))
    d.polygon([(12, 28), (16, 8), (29, 20)], fill=(242, 121, 58, 255))
    d.polygon([(52, 28), (48, 8), (35, 20)], fill=(242, 121, 58, 255))
    d.ellipse([10, 16, 54, 56], fill=(242, 121, 58, 255))
    d.polygon([(20, 40), (44, 40), (32, 56)], fill=(244, 238, 251, 255))
    d.ellipse([22, 30, 28, 36], fill=(28, 15, 31, 255))
    d.ellipse([36, 30, 42, 36], fill=(28, 15, 31, 255))
    return image


class LauncherApp(ctk.CTk):
    def __init__(self, cfg, start_hidden=False, obs_probe=obs_process_running):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.ThemeManager.theme["CTkFont"]["size"] = 14
        ctk.ThemeManager.theme["CTkScrollbar"]["button_color"] = [BORDER, BORDER]
        ctk.ThemeManager.theme["CTkScrollbar"]["button_hover_color"] = [PURPLE, PURPLE]
        self.cfg = cfg
        self.events = queue.Queue()
        self.flash_job = None
        self.tray = None
        self.procs = {}                 # app key -> Popen we started
        self.bt_proc = None
        self.bt_seen = (0.0, False)     # (checked at, a listener started by hand is running)
        self.stream_day_on = False
        self.pending_scan = []          # recaps waiting for the Auto Clipper's scan: [(folder, session end)]
        self.paths, self.bt_path = {}, ""
        self.find_paths()
        self.title(APP_NAME)
        self.geometry("1060x780")
        self.minsize(940, 640)
        self.configure(fg_color=BG)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.password_var = tk.StringVar(value="")
        self.typed_password = ""         # a plain copy: the OBS watcher runs on its own thread and can't read Tk
        self.password_var.trace_add("write", lambda *a: setattr(self, "typed_password", self.password_var.get()))
        self.updater = SmoothUpdater(
            self, APP_NAME, APP_VERSION, url=UPDATE_URL, user_agent="FoxDenLauncher/" + APP_VERSION,
            allowed=launcher_update_allowed, pending_path=UPDATE_PENDING_PATH, restart=self.restart_app,
            busy=lambda: self.watch.live,
            busy_text="You're live. The update installs by itself after the stream.")
        self.watch = StreamWatch(cfg, self.events, self.obs_password, obs_probe=obs_probe)
        self.build_topbar()
        self.build_sidebar()
        self.container = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.container.grid(row=1, column=1, sticky="nsew")
        self.container.grid_columnconfigure(0, weight=1)
        self.container.grid_rowconfigure(0, weight=1)
        self.pages = {"Stream day": StreamDayPage(self.container, self), "Apps": AppsPage(self.container, self),
                      "Recaps": RecapsPage(self.container, self), "Settings": LauncherSettingsPage(self.container, self)}
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        self.show_page("Stream day")
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.updater.on_change(self.render_update_badge)
        su_after_restart(self, self.topbar, APP_VERSION, LAUNCHER_RELEASE_NOTES)
        self.load_pending_scans()
        self.watch.start()
        self.start_tray()
        if start_hidden:
            self.withdraw() if self.tray is not None else self.iconify()
        if cfg["settings"].get("start_with_windows") and os.name == "nt" and not startup_get():
            startup_set(True)
        self.after(TICK_MS, self.tick)
        self.after(4000, self.recheck_updates)
        self.after(5000, self.refresh_tick)

    # -- passwords -----------------------------------------------------------------
    def obs_password(self):
        typed = self.typed_password
        if typed:
            return typed
        for target in OBS_CRED_TARGETS:
            saved = cred_load(target)
            if saved is not None:
                return saved
        return ""

    # -- layout ---------------------------------------------------------------------
    def build_topbar(self):
        bar = ctk.CTkFrame(self, fg_color=BG, height=64, corner_radius=0)
        bar.grid(row=0, column=1, sticky="ew")
        bar.grid_propagate(False)
        self.topbar = bar
        self.flash_label = make_label(bar, "", size=13, color=GREEN)
        self.flash_label.pack(side="left", padx=(32, 0))
        pill = ctk.CTkFrame(bar, fg_color=CARD, corner_radius=14)
        pill.pack(side="right", padx=(0, 20), pady=10)
        self.update_badge = ctk.CTkButton(bar, text="", command=self.update_badge_clicked, height=36, corner_radius=12,
                                          fg_color=PURPLE, hover_color=PURPLE_HOVER, text_color="#ffffff",
                                          font=ctk.CTkFont(size=13, weight="bold"))
        self.status_dot = make_label(pill, "●", size=14, color=MUTED)
        self.status_dot.pack(side="left", padx=(14, 6))
        self.status_chip = ctk.CTkLabel(pill, text="OBS not open", text_color=TEXT, anchor="w",
                                        font=ctk.CTkFont(size=13, weight="bold"))
        self.status_chip.pack(side="left", padx=(0, 14), pady=8)
        self.login_box = ctk.CTkFrame(pill, fg_color="transparent")
        make_label(self.login_box, "Password", size=12, color=MUTED).pack(side="left", padx=(0, 6))
        make_entry(self.login_box, self.password_var, width=160, show="*", placeholder="OBS password").pack(
            side="left", pady=6)
        make_button(self.login_box, "Connect", self.connect_clicked, kind="primary", width=100, height=34).pack(
            side="left", padx=(10, 8), pady=6)
        gradient_strip(bar, height=2).place(relx=0, rely=1, relwidth=1, anchor="sw")

    def build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=SIDEBAR, width=220, corner_radius=0)
        side.grid(row=0, column=0, rowspan=2, sticky="ns")
        side.grid_propagate(False)
        side.pack_propagate(False)
        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=22, pady=(20, 6))
        make_label(brand, "FoxDen", size=24, bold=True, color=ACCENT).pack(anchor="w")
        make_label(brand, "Launcher", size=14, bold=True, color=LAVENDER).pack(anchor="w")
        gradient_strip(side, height=3, bg=SIDEBAR).pack(fill="x", padx=22, pady=(8, 6))
        self.nav_buttons, self.nav_marks = {}, {}

        def nav_item(parent, name, icon):
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", padx=(0, 12), pady=1)
            mark = ctk.CTkFrame(row, width=4, height=24, corner_radius=2, fg_color=SIDEBAR)
            mark.pack(side="left", padx=(0, 8))
            button = ctk.CTkButton(
                row, text="{}   {}".format(icon, name), anchor="w", height=40, corner_radius=10,
                fg_color="transparent", hover_color=PURPLE_SOFT, text_color=MUTED, font=ctk.CTkFont(size=14),
                command=lambda n=name: self.show_page(n))
            button.pack(side="left", fill="x", expand=True)
            self.nav_buttons[name], self.nav_marks[name] = button, mark

        for name, icon in (("Stream day", "▶"), ("Apps", "▦"), ("Recaps", "★")):
            nav_item(side, name, icon)
        foot = ctk.CTkFrame(side, fg_color="transparent")
        foot.pack(side="bottom", fill="x", pady=(0, 14))
        nav_item(foot, "Settings", "⚙")
        low = ctk.CTkFrame(foot, fg_color="transparent")
        low.pack(fill="x", padx=(12, 12), pady=(8, 0))
        make_label(low, "v" + APP_VERSION, size=11, color="#7d6c96").pack(side="left", padx=(12, 0))
        ctk.CTkButton(low, text="Quit", command=self.quit_app, width=40, height=28, corner_radius=8,
                      fg_color="transparent", hover_color="#3a1518", text_color="#ff8a8f",
                      font=ctk.CTkFont(size=12)).pack(side="right")

    def show_page(self, name):
        self.current_page = name
        for key, button in self.nav_buttons.items():
            active = key == name
            button.configure(fg_color=PURPLE_SOFT if active else "transparent", text_color=TEXT if active else MUTED,
                             font=ctk.CTkFont(size=14, weight="bold" if active else "normal"))
            self.nav_marks[key].configure(fg_color=ACCENT if active else SIDEBAR)
        page = self.pages[name]
        if name == "Recaps" and getattr(self, "_nav_click", True):
            page.showing = None
        page.tkraise()
        page.refresh()

    def show_recap(self, recap):
        self._nav_click = False
        self.show_page("Recaps")
        self._nav_click = True
        self.pages["Recaps"].show(recap)

    def flash(self, text, color=GREEN, ms=6000):
        self.flash_label.configure(text=text if len(text) <= 78 else text[:77] + "…", text_color=color)
        if self.flash_job is not None:
            try:
                self.after_cancel(self.flash_job)
            except Exception:
                pass
        self.flash_job = self.after(ms, lambda: self.flash_label.configure(text=""))

    def save_cfg(self):
        try:
            save_config(self.cfg)
        except Exception as exc:
            messagebox.showerror("Could not save", "Settings could not be saved:\n\n{}".format(exc))
            return False
        return True

    # -- apps -------------------------------------------------------------------------
    def find_paths(self):
        self.paths = {a["key"]: app_path(self.cfg, a["key"]) for a in APPS}
        self.bt_path = bettertok_path(self.cfg)

    def app_running(self, key):
        a = APP_BY_KEY[key]
        if a["port"]:
            return port_in_use(a["port"])
        p = self.procs.get(key)
        return p is not None and p.poll() is None

    def start_app(self, key, minimized=None):
        """Start one app if it isn't running already. Returns True if it is running now (or starting)."""
        if self.app_running(key):
            return True
        path = self.paths.get(key) or app_path(self.cfg, key)
        if not path:
            return False
        if minimized is None:
            minimized = bool(self.cfg["settings"].get("apps_minimized", True))
        before = list_windows() if minimized else {}
        try:
            self.procs[key] = launch_app(path, minimized=minimized)
        except Exception as exc:
            self.flash("Couldn't start {}: {}".format(APP_BY_KEY[key]["name"], exc), RED, 10000)
            return False
        if minimized and os.name == "nt":
            threading.Thread(target=minimize_new_window, args=(APP_BY_KEY[key]["title"], before),
                             daemon=True).start()
        return True

    def open_app(self, key):
        """Show the app if it's running, else start it (in front, since you clicked)."""
        a = APP_BY_KEY[key]
        if self.app_running(key):
            if not (a.get("show_by_port") and ask_to_show(a["port"])) and os.name == "nt":
                self.restore_window(a["title"])
            return
        if self.start_app(key, minimized=False):
            self.flash("Starting {}...".format(a["name"]), ACCENT)
        self.after(2500, self.refresh_tick)

    @staticmethod
    def restore_window(title_start):
        try:
            import ctypes
            for hwnd, title in list_windows().items():
                if title.startswith(title_start):
                    ctypes.windll.user32.ShowWindow(hwnd, 9)      # SW_RESTORE
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
                    return True
        except Exception:
            pass
        return False

    def open_obs(self):
        exe = find_obs_exe(self.cfg)
        if not exe:
            messagebox.showinfo(APP_NAME, "OBS wasn't found in the usual place. Put the path to obs64.exe in "
                                          "Settings > OBS and Twitch.")
            return False
        try:
            start_obs(exe)
            self.flash("Opening OBS...", ACCENT)
            return True
        except Exception as exc:
            self.flash("Couldn't open OBS: {}".format(exc), RED, 10000)
            return False

    def turn_on_replay(self):
        if self.watch.start_replay_buffer():
            self.flash("Replay buffer on")
        else:
            self.flash("OBS couldn't start the replay buffer. Turn it on in OBS: Settings > Output > Replay Buffer.",
                       AMBER, 12000)

    def build_edit(self):
        path = self.paths.get("edit_builder") or app_path(self.cfg, "edit_builder")
        if not path:
            messagebox.showinfo(APP_NAME, "The Edit Builder wasn't found next to the launcher (see the Apps page).")
            return
        self.open_app("edit_builder")

    # -- BetterTok listener -------------------------------------------------------------
    def bettertok_running(self):
        if self.bt_proc is not None and self.bt_proc.poll() is None:
            return True
        checked, running = self.bt_seen
        if time.time() - checked > 20:
            def look():
                self.bt_seen = (time.time(), python_processes_with("listener.py"))
            self.bt_seen = (time.time(), running)
            threading.Thread(target=look, daemon=True).start()
        return running

    def start_bettertok(self):
        if self.bettertok_running():
            return True
        path = self.bt_path or bettertok_path(self.cfg)
        if not path:
            return False
        s = self.cfg["settings"]
        log_dir = bettertok_log_dir(self.cfg)
        try:
            os.makedirs(log_dir, exist_ok=True)
        except OSError:
            pass
        args = [python_exe(console=True), "-u", path, "--log-dir", log_dir]
        if s.get("bettertok_mode") == "cloud":
            args += ["--mode", "cloud"]
        flags = (0x00000010 | 0x00000200) if os.name == "nt" else 0   # its own console window, own group
        try:
            self.bt_proc = subprocess.Popen(args, cwd=os.path.dirname(path), creationflags=flags,
                                            startupinfo=_startupinfo(True), close_fds=True)
        except Exception as exc:
            self.flash("Couldn't start the BetterTok listener: {}".format(exc), RED, 10000)
            return False
        self.bt_seen = (time.time(), True)
        return True

    def stop_bettertok(self):
        if self.bt_proc is not None and self.bt_proc.poll() is None:
            try:
                self.bt_proc.terminate()
            except Exception:
                pass
            self.flash("BetterTok listener stopped. Its log is kept.")
        else:
            self.flash("That listener was started by hand: press Ctrl+C in its window.", AMBER, 9000)

    def bettertok_state(self):
        s = self.cfg["settings"]
        if not self.bt_path:
            return (MUTED if not s.get("bettertok_on") else AMBER,
                    "listener.py not found next to the apps (pick it on the Apps page)", "Apps",
                    lambda: self.show_page("Apps"))
        if self.bettertok_running():
            return (GREEN, "Running, logging to {}. It stops by itself when your TikTok LIVE ends.".format(
                bettertok_log_dir(self.cfg)), "Stop", self.stop_bettertok)
        if not s.get("bettertok_on"):
            return (MUTED, "Off for stream day (turn it on on the Apps page)", "Start", self.start_bettertok)
        return (MUTED, "Starts with stream day. Open the BetterTok desktop app before you go live on TikTok.",
                "Start", self.start_bettertok)

    # -- stream day ---------------------------------------------------------------------
    def start_stream_day(self, open_obs=True, quiet=False):
        """The one button: OBS, Switcher, Auto Clipper, BetterTok listener. Never goes live for you."""
        s = self.cfg["settings"]
        self.stream_day_on = True
        started = []
        if open_obs and not self.watch.obs_open and find_obs_exe(self.cfg):
            if self.open_obs():
                started.append("OBS")
        for a in APPS:
            if s["with_obs"].get(a["key"]) and not self.app_running(a["key"]):
                if self.start_app(a["key"]):
                    started.append(a["name"])
        if s.get("bettertok_on") and self.bt_path and not self.bettertok_running():
            if self.start_bettertok():
                started.append("BetterTok listener")
        if not quiet:
            self.flash(("Started " + ", ".join(started) + "." if started else "Everything's already running.") +
                       " Go live when you're ready.", ACCENT, 12000)
        self.after(2500, self.refresh_tick)

    def all_ready(self):
        w = self.watch
        s = self.cfg["settings"]
        ok = w.connected and all(self.app_running(k) for k in ("switcher", "clipper") if self.paths.get(k)
                                 and s["with_obs"].get(k))
        if s.get("bettertok_on") and self.bt_path:
            ok = ok and self.bettertok_running()
        return ok

    def on_obs_opened(self):
        s = self.cfg["settings"]
        started = []
        for a in APPS:
            if s["with_obs"].get(a["key"]) and not self.app_running(a["key"]) and self.start_app(a["key"]):
                started.append(a["name"])
        if s.get("bettertok_with_obs") and s.get("bettertok_on") and self.bt_path and not self.bettertok_running():
            if self.start_bettertok():
                started.append("BetterTok listener")
        if started:
            self.stream_day_on = True
            self.notify("OBS is open: started " + ", ".join(started))

    def on_stream_ended(self, session):
        recap = build_recap(session, clips_dir(self.cfg), tiktok_logs(bettertok_log_dir(self.cfg), session.start,
                                                                      session.end))
        try:
            folder = save_recap(self.cfg, recap)
        except Exception as exc:
            self.flash("Couldn't save the recap: {}".format(exc), RED, 12000)
            return
        recap["folder"] = folder
        self.stream_day_on = False
        if not recap["scan"]["done"]:
            self.pending_scan.append((folder, session.to_json()))
            self.save_pending_scans()
        self.notify("Stream recap ready: {} player kills, {} clips".format(recap["kills"]["count"],
                                                                           len(recap["clips"])))
        if self.cfg["settings"].get("recap_popup", True):
            self.show_window()
            self.show_recap(recap)

    # -- the Auto Clipper's scan finishing later ----------------------------------------------
    def pending_path(self):
        return os.path.join(recaps_dir(self.cfg), "_waiting_for_scan.json")

    def save_pending_scans(self):
        try:
            atomic_write_text(self.pending_path(), json.dumps(self.pending_scan))
        except Exception:
            pass

    def load_pending_scans(self):
        try:
            with open(self.pending_path(), "r", encoding="utf-8") as f:
                self.pending_scan = [tuple(x) for x in json.load(f)]
        except (OSError, ValueError, TypeError):
            self.pending_scan = []

    def check_scans(self):
        root = clips_dir(self.cfg)
        if not self.pending_scan or scan_running(root):
            return
        keep = []
        for folder, data in self.pending_scan:
            session = LiveSession.from_json(data)
            if time.time() - (session.end or 0) > 8 * 3600:
                continue                         # gave up waiting (scan off, or no recording)
            if not scan_results(root, session.end):
                keep.append((folder, data))
                continue
            try:
                with open(os.path.join(folder, "recap.json"), "r", encoding="utf-8") as f:
                    old = json.load(f)
                old["scan"] = build_recap(session, root)["scan"]
                atomic_write_text(os.path.join(folder, "recap.json"), json.dumps(old, indent=2))
                atomic_write_text(os.path.join(folder, "recap.md"), recap_markdown(old))
                kills = sum(x["player_kills"] for x in old["scan"]["recordings"])
                self.notify("Scan finished: recap updated ({} player kills found in the recording)".format(kills))
            except (OSError, ValueError, KeyError):
                pass
        if len(keep) != len(self.pending_scan):
            self.pending_scan = keep
            self.save_pending_scans()
            if self.current_page == "Recaps":
                self.pages["Recaps"].refresh()

    # -- ticking ---------------------------------------------------------------------------
    def tick(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "show":
                    self.show_window()
                elif kind == "quit":
                    self.quit_app()
                    return
                elif kind == "stream_day":
                    self.show_window()
                    self.start_stream_day()
                elif kind == "obs_open" and value:
                    self.on_obs_opened()
                elif kind == "live":
                    self.stream_day_on = True
                    self.notify("You're live. FoxDen is watching for highlights.")
                elif kind == "ended":
                    self.on_stream_ended(value)
        except queue.Empty:
            pass
        except Exception:
            traceback.print_exc()
        try:
            self.update_status_chip()
            if self.current_page == "Stream day" and self.state() != "withdrawn":
                self.pages["Stream day"].update_view()
        except Exception:
            traceback.print_exc()
        self.after(TICK_MS, self.tick)

    def refresh_tick(self):
        """Slower checks: app files found, scan finished."""
        try:
            self.find_paths()
            self.check_scans()
            if self.current_page == "Apps":
                self.pages["Apps"].refresh()
        except Exception:
            traceback.print_exc()
        self.after(30000, self.refresh_tick)

    def update_status_chip(self):
        w = self.watch
        if w.live:
            text, color = "LIVE  ·  OBS connected", RED
        elif w.connected:
            text, color = "OBS connected" + ("  ·  " + w.scene if w.scene else ""), GREEN
        elif w.auth_failed:
            text, color = "OBS wants a password", AMBER
        elif w.obs_open:
            text, color = "Connecting to OBS...", AMBER
        else:
            text, color = "OBS not open", MUTED
        self.status_chip.configure(text=text if len(text) <= 42 else text[:41] + "…")
        self.status_dot.configure(text_color=color)
        need = w.auth_failed and not w.connected
        if need and not self.login_box.winfo_ismapped():
            self.login_box.pack(side="left")
        elif not need and self.login_box.winfo_ismapped():
            self.login_box.pack_forget()

    def connect_clicked(self):
        password = self.password_var.get()
        self.watch.connect()
        if self.watch.connected:
            if self.cfg["settings"].get("remember_password", True) and password:
                cred_save(password, CRED_TARGET)
            self.flash("Connected to OBS")
        else:
            messagebox.showerror("Could not connect", "OBS didn't accept that:\n\n{}".format(self.watch.error))

    # -- tray, window, updates ------------------------------------------------------------------
    def start_tray(self):
        if pystray is None:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Open FoxDen Launcher", lambda icon, item: self.events.put(("show", None)), default=True),
            pystray.MenuItem("Start stream day", lambda icon, item: self.events.put(("stream_day", None))),
            pystray.MenuItem("Quit", lambda icon, item: self.events.put(("quit", None))),
        )
        try:
            self.tray = pystray.Icon("foxden_launcher", make_tray_image(), APP_NAME, menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def notify(self, text):
        self.flash(text, ACCENT, 15000)
        if self.tray is not None:
            try:
                self.tray.notify(text, APP_NAME)
            except Exception:
                pass

    def show_window(self):
        self.deiconify()
        self.lift()
        try:
            self.focus_force()
        except Exception:
            pass

    def on_close(self):
        if self.tray is not None:
            self.withdraw()          # keep watching from the tray
            self.notify("Still running in the tray. Right-click the fox to quit.")
        else:
            self.iconify()           # no tray add-on: minimize, since closing would stop the recaps

    def quit_app(self):
        try:
            self.watch.stop()
        except Exception:
            pass
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.destroy()

    def recheck_updates(self):
        if self.cfg["settings"].get("auto_update_check", True):
            self.updater.check(silent=True)
        self.after(3 * 3600 * 1000, self.recheck_updates)

    def render_update_badge(self, up):
        texts = {"downloading": "↑  Update to {}".format(up.new_version),
                 "ready": "↑  Update to {}".format(up.new_version),
                 "waiting": "↑  Update waiting", "installing": "Installing update...",
                 "restarting": "Restarting..."}
        text = texts.get(up.state)
        if up.state == "downloading" and up.want_install:
            text = "Downloading {}%".format(int(up.progress * 100))
        if text is None:
            if self.update_badge.winfo_ismapped():
                self.update_badge.pack_forget()
            return
        self.update_badge.configure(text=text)
        if not self.update_badge.winfo_ismapped():
            self.update_badge.pack(side="right", padx=(0, 10), pady=12)

    def update_badge_clicked(self):
        self.show_page("Settings")
        self.pages["Settings"].open_updates()
        if self.updater.state in ("downloading", "ready"):
            self.updater.install()

    def restart_app(self):
        try:
            lock = getattr(self, "instance_lock", None)
            if lock is not None:
                lock.close()
            flags = 0x00000008 if os.name == "nt" else 0
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "--restarted"], cwd=HERE,
                             creationflags=flags, close_fds=True)
        except Exception as exc:
            messagebox.showinfo(APP_NAME, "The update is installed. Open the app again to use it.\n\n({})".format(exc))
        self.quit_app()


# ================================================================ one copy only ====

def claim_single_instance(wait=0.0):
    """First copy: a listening socket. A second copy asks the first to show itself, then exits."""
    deadline = time.time() + wait
    while True:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
            sock.listen(2)
            return sock
        except OSError:
            sock.close()
            if time.time() < deadline:
                time.sleep(0.5)
                continue
            break
    ask_to_show(SINGLE_INSTANCE_PORT)
    return None


def listen_for_second_launch(sock, events):
    while True:
        try:
            conn, _ = sock.accept()
        except OSError:
            return
        try:
            if conn.recv(16).startswith(b"show"):
                events.put(("show", None))
        except OSError:
            pass
        finally:
            conn.close()


def report_crash(text):
    try:
        with open(os.path.join(HERE, "launcher_crash_log.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    try:
        messagebox.showerror(APP_NAME + " error", text[-1500:] + "\n\n(Also saved to launcher_crash_log.txt)")
    except Exception:
        pass


def main():
    if ctk is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Missing package", "The FoxDen Launcher needs two free packages.\n\nOpen a command "
                             "window and run:\npip install customtkinter obsws-python")
        return
    note = su_recover(UPDATE_PENDING_PATH, HERE)
    lock = claim_single_instance(wait=20.0 if "--restarted" in sys.argv else 0.0)
    if lock is None:
        return       # already running: it was asked to show its window
    try:
        app = LauncherApp(load_config(), start_hidden="--tray" in sys.argv)
        app.instance_lock = lock
        threading.Thread(target=listen_for_second_launch, args=(lock, app.events), daemon=True).start()
        if note:
            app.after(1500, lambda: messagebox.showwarning("Update undone", note))
        app.report_callback_exception = lambda *exc: report_crash("".join(traceback.format_exception(*exc)))
        app.mainloop()
    except Exception:
        report_crash(traceback.format_exc())


if __name__ == "__main__":
    main()

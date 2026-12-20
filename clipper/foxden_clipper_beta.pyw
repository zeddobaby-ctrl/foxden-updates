"""FoxDen Auto Clipper: catches your stream's best moments by itself and makes clips. Never posts.

- While you're live: watches Twitch chat (read only), your mic and the game sound in OBS. Funny moments,
  chat hype, close calls, multi-kills and big fights save the OBS replay buffer, and each moment becomes a
  45-second vertical short (1080x1920) plus a full-quality horizontal highlight.
- Goes live / stream ends: starts and stops by itself, and can record the stream in OBS.
- After the stream: scans new recordings by itself and makes shorts, highlights, long-form pieces and a
  moments.csv list. Everything lands in D:\\Edits\\WIP\\ForClaude\\Auto Clipper (or Videos\\FoxDen Clips).

Free: needs Python with  pip install customtkinter obsws-python  and ffmpeg (winget install Gyan.FFmpeg).
Two copies exist: foxden_clipper.pyw (full release) and foxden_clipper_beta.pyw (beta, gets features first).
They are the same app apart from CHANNEL below. Only one can run at a time.
"""

import collections
import csv
import datetime as dt
import hashlib
import json
import math
import os
import queue
import re
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from collections import deque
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

APP_VERSION = "1.4.0"
CHANNEL = "beta"             # "release" or "beta"
APP_NAME = "FoxDen Auto Clipper" + (" Beta" if CHANNEL == "beta" else "")
UPDATE_URL = "https://raw.githubusercontent.com/zeddobaby-ctrl/foxden-updates/main/clipper/{}.json".format(CHANNEL)
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "auto_clipper_beta_config.json" if CHANNEL == "beta" else "auto_clipper_config.json")
SWITCHER_CONFIG = os.path.join(HERE, "config.json")
CRED_TARGET = "FoxDenAutoClipper/OBS"
UPDATE_PENDING_PATH = os.path.join(HERE, "backups", "INSTALL_PENDING.json")
SINGLE_INSTANCE_PORT = 47861
TICK_MS = 1500
RECONNECT_EVERY = 3
MAX_RECONNECT_TRIES = 100000   # keep trying while the app is open: OBS may be started later

clipper = sys.modules[__name__]   # the clipper engine lives in this same file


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


_FONTS = {}


def ui_font(size=13, bold=False):
    """One shared font object per size/weight: making a new font for every widget is slow on long lists."""
    key = (size, bool(bold))
    if key not in _FONTS:
        _FONTS[key] = ctk.CTkFont(size=size, weight="bold" if bold else "normal")
    return _FONTS[key]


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
        font=ui_font(14 if height >= 34 else 13, kind in ("primary", "purple")),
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
        font=ui_font(size, bold), **kwargs,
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


def item_rect(tr):
    """Top-left x, y and size, in OBS canvas pixels, of a scene item from its OBS transform."""
    if str(tr.get("boundsType", "OBS_BOUNDS_NONE")) != "OBS_BOUNDS_NONE" and tr.get("boundsWidth"):
        w, h = float(tr["boundsWidth"]), float(tr["boundsHeight"])
    else:
        w, h = float(tr.get("width", 0)), float(tr.get("height", 0))
    align = int(tr.get("alignment", 5))
    fx = 0.0 if align & 1 else (1.0 if align & 2 else 0.5)
    fy = 0.0 if align & 4 else (1.0 if align & 8 else 0.5)
    return float(tr.get("positionX", 0)) - w * fx, float(tr.get("positionY", 0)) - h * fy, w, h


# ---------------------------------------------------------------- config ----

def switcher_configs():
    """FoxDen Switcher config files to borrow settings from, best first (beta Switcher first for the beta)."""
    found = [SWITCHER_CONFIG]
    parent = os.path.dirname(HERE)
    try:
        names = sorted(os.listdir(parent), key=lambda n: (("beta" in n.lower()) != (CHANNEL == "beta"), n))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(parent, name, "config.json")
        if os.path.join(parent, name) != HERE and os.path.isfile(os.path.join(parent, name, "switcher.pyw")):
            found.append(path)
    return found


def load_config():
    cfg = None
    for path in (CONFIG_PATH, CONFIG_PATH + ".bak"):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            break
        except (OSError, ValueError):
            continue
    if cfg is None:
        cfg = {}
        # first run: borrow OBS, Twitch and clipper settings from FoxDen Switcher, next to this file or in a
        # sibling app folder (each app lives in its own folder)
        for path in switcher_configs():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    old = json.load(f)
                cfg["obs"] = old.get("obs") or {}
                cfg["settings"] = {"twitch_name": (old.get("settings") or {}).get("twitch_name", "")}
                if isinstance(old.get("clipper"), dict):
                    cfg["clipper"] = old["clipper"]
                break
            except (OSError, ValueError, AttributeError):
                continue
    cfg.setdefault("obs", {})
    cfg["obs"].setdefault("host", "localhost")
    cfg["obs"].setdefault("port", 4455)
    cfg.setdefault("settings", {})
    cfg["settings"].setdefault("twitch_name", "")
    cfg["settings"].setdefault("remember_password", True)
    return cfg


def save_config(cfg):
    text = json.dumps(cfg, indent=2) + "\n"
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    if os.path.exists(CONFIG_PATH):
        try:
            shutil.copy2(CONFIG_PATH, CONFIG_PATH + ".bak")
        except OSError:
            pass
    os.replace(tmp, CONFIG_PATH)


class Session:
    """The OBS connection: connect, check it every tick, reconnect on its own."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.client = None
        self.password = None        # in memory only, never saved
        self.reconnecting = False
        self.tries = 0
        self._skip = 0
        self.scenes = []
        self.kinds = {}
        self.active_scene = ""

    @property
    def connected(self):
        return self.client is not None

    def open_connection(self, password):
        o = self.cfg["obs"]
        client = obs.ReqClient(host=o["host"], port=int(o["port"]), password=password, timeout=3)
        client.get_version()
        return client

    def connect(self, password):
        client = self.open_connection(password)
        self.client = client
        self.password = password
        self.reconnecting = False
        self.refresh()

    def refresh(self):
        """Re-read the scene list, source list and active scene from OBS."""
        if self.client is None:
            return
        try:
            self.scenes = [s["sceneName"] for s in self.client.get_scene_list().scenes]
        except Exception:
            pass
        try:
            self.kinds = {i["inputName"]: i["inputKind"] for i in self.client.get_input_list().inputs}
        except Exception:
            pass
        try:
            self.active_scene = self._current_scene() or self.active_scene
        except Exception:
            pass

    def _current_scene(self):
        resp = self.client.get_current_program_scene()
        return getattr(resp, "current_program_scene_name", None) or getattr(resp, "scene_name", None)

    def connection_lost(self):
        self.client = None
        if self.password is not None:
            self.reconnecting = True
            self.tries = 0

    def tick(self):
        """Call regularly. Returns a list of events: 'lost', 'scene', 'reconnected', 'gave_up'."""
        events = []
        if self.client is not None:
            try:
                scene = self._current_scene()
            except Exception:
                self.connection_lost()
                return ["lost"]
            if scene and scene != self.active_scene:
                self.active_scene = scene
                events.append("scene")
        elif self.reconnecting and self.password is not None:
            self._skip = (self._skip + 1) % RECONNECT_EVERY
            if self._skip == 0:
                events.extend(self._try_reconnect())
        return events

    def _try_reconnect(self):
        self.tries += 1
        try:
            self.client = self.open_connection(self.password)
        except Exception:
            self.client = None
            if self.tries >= MAX_RECONNECT_TRIES:
                self.reconnecting = False
                self.password = None
                return ["gave_up"]
            return []
        self.reconnecting = False
        self.refresh()
        return ["reconnected"]

    def disconnect(self):
        client, self.client = self.client, None
        self.password = None
        self.reconnecting = False
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                try:
                    client.base_client.ws.close()
                except Exception:
                    pass


# ================================================================ engine ====

OUT_W, OUT_H = 1080, 1920

CLIPPER_DEFAULTS = {
    "enabled_chat": True,        # chat spikes trigger clips
    "enabled_audio": True,       # mic loudness triggers clips
    "chat_command": True,        # a viewer typing !clip triggers a clip
    "sensitivity": "Medium",     # Low / Medium / High
    "mic_input": "",             # OBS audio input to watch ("" = first mic found)
    "seconds_before": 30,        # clip length before the moment
    "seconds_after": 15,         # and after it (45 s clips)
    "cooldown": 45,              # seconds between automatic clips
    "max_per_hour": 12,
    "layout": "Blur fill",       # see LAYOUTS
    "cam_rect": [0.78, 0.30, 0.22, 0.27],   # facecam box (with its border) as fractions of the frame: x, y, w, h
    "out_dir": "",               # "" = Videos\FoxDen Clips
    "ffmpeg": "",                # "" = find ffmpeg on PATH or next to the app
    "keep_raw": True,            # keep OBS's own replay file after cutting
    "scan_count": 8,             # clips to make from an old recording
    "enabled_action": True,      # bursts of game sound (multi-kills, big fights) trigger clips
    "game_input": "",            # OBS game/desktop audio input ("" = first desktop audio found)
    "auto_start": True,          # start auto clipping by itself when OBS starts streaming
    "auto_record": True,         # start an OBS recording when the stream starts (for long form + scanning)
    "auto_scan": True,           # scan new stream recordings by itself when not live
    "long_count": 6,             # long-form segments to cut from each recording
    "hide_cam": True,            # keep the facecam out of clips from the scan (game-only shorts and highlights)
    "scan_layout": "Game only",  # vertical shape for clips from the scan
    "watch_screen": True,        # look at the game picture live: skip menus, clip on 'Target destroyed'
    "enabled_kills": True,       # a kill or hit on screen ('Target destroyed', players or AI) makes a clip
    "auto_tidy": True,           # gallery: archive clips after archive_days, delete archived ones after delete_days
    "archive_days": 30,
    "delete_days": 30,
    "smart_length": True,        # fit each clip to its fight: starts a beat before the first shot, ends after the last
    "min_seconds": 15,           # shortest clip when the fight is short (longest = seconds before + after)
    "fades": True,               # quick fade in and out on vertical clips so they start and end smoothly
    "recap": True,               # make a stream recap when the stream ends (Recaps page)
    "recap_popup": True,         # and show it
    "bettertok_log_dir": "",     # BetterTok listener logs for the recap's TikTok part ("" = <clips>\_bettertok)
    "clip_reactions": True,      # scans also pick your big reactions (laughs, yells, hype) and chat moments
    "mic_track": "auto",         # recording track with only your mic (OBS 2nd track); auto = track 2 if there is one
    "tiktok_moments": True,      # TikTok LIVE moments (big gifts, follow waves, TikTok chat hype) make clips too
    "tiktok_gift_min": 500,      # diamonds in one gift (a whole streak) that count as a big gift
    "tiktok_hub": "ws://127.0.0.1:47880/",   # the FoxDen TikTok hub on this PC (read-only)
}

MOMENT_WEIGHT = {   # how much a live-logged moment boosts that spot when the recording is scanned
    "manual": 15.0, "chat clip": 12.0, "close call": 10.0, "funny moment": 9.0, "chat hype": 8.0,
    "action burst": 8.0, "loud moment": 5.0, "obs hotkey": 15.0, "tiktok gift": 10.0, "tiktok follows": 8.0,
}

LAYOUTS = {
    "Blur fill": "Whole frame in the middle, blurred copy behind it. Works for everything.",
    "Facecam top": "Your facecam on top, the middle of the game below. Set the facecam box first.",
    "Center crop": "Cuts the middle of the frame to 9:16. Best when the action is in the center.",
    "Game only": "A 9:16 slice of the game picked to stay clear of your facecam. No facecam, B-roll style.",
}

SENSITIVITY = {
    #          chat burst points, chat x baseline, mic jump dB, mic floor dBFS
    "Low":    (8, 4.0, 15.0, -14.0),
    "Medium": (5, 3.0, 12.0, -18.0),
    "High":   (3, 2.2, 9.0, -22.0),
}
ACTION = {"Low": (4, 12.0), "Medium": (3, 10.0), "High": (2, 8.0)}   # game-sound peaks in 20 s, dB jump
LAUGH_WORDS = ("lul", "lol", "lmao", "lmfao", "kekw", "omegalul", "haha", "xd", "icant", "dead",
               "\U0001F602", "\U0001F480", "\U0001F923")

HYPE_WORDS = ("lul", "lol", "lmao", "lmfao", "kekw", "omegalul", "pog", "poggers", "pogchamp", "clip",
              "clipit", "no way", "nah", "wtf", "holy", "omg", "bruh", "gg", "insane", "haha", "w ",
              "\U0001F602", "\U0001F480", "\U0001F525", "\U0001F923")
CHAT_BOTS = {"nightbot", "streamelements", "streamlabs", "moobot", "fossabot", "wizebot", "sery_bot",
             "soundalerts", "kofistreambot"}


def merged_settings(saved):
    out = dict(CLIPPER_DEFAULTS)
    for key, value in (saved or {}).items():
        if key in out:
            out[key] = value
    if out["sensitivity"] not in SENSITIVITY:
        out["sensitivity"] = "Medium"
    if out["layout"] not in LAYOUTS:
        out["layout"] = "Blur fill"
    return out


# ------------------------------------------------------------ detection ----

class ChatHeat:
    """Spots moments when chat suddenly gets busier than usual."""

    WINDOW = 8.0       # seconds counted as "right now"
    HISTORY = 180.0    # seconds used for "usual"

    def __init__(self, sensitivity="Medium"):
        self.events = deque()     # (time, points, is_laugh)
        self.set_sensitivity(sensitivity)

    def set_sensitivity(self, sensitivity):
        self.min_points, self.factor = SENSITIVITY.get(sensitivity, SENSITIVITY["Medium"])[:2]

    @staticmethod
    def points(text):
        t = " " + text.lower() + " "
        hype = any(w in t for w in HYPE_WORDS) or text.isupper() and len(text) >= 4
        return 2 if hype else 1

    def add(self, now, user, text):
        if user.lower() in CHAT_BOTS or text.startswith("!") and not text.lower().startswith("!clip"):
            return
        t = " " + text.lower() + " "
        self.events.append((now, self.points(text), any(w in t for w in LAUGH_WORDS)))

    def check(self, now):
        """Returns a short reason when chat is spiking right now, else None."""
        while self.events and self.events[0][0] < now - self.HISTORY:
            self.events.popleft()
        recent_ev = [e for e in self.events if e[0] >= now - self.WINDOW]
        recent = sum(e[1] for e in recent_ev)
        older = [e[1] for e in self.events if e[0] < now - self.WINDOW]
        span = max(30.0, min(self.HISTORY - self.WINDOW, now - (self.events[0][0] if self.events else now)))
        usual = sum(older) / span * self.WINDOW
        if recent >= max(self.min_points, usual * self.factor):
            laughs = sum(1 for e in recent_ev if e[2])
            self.events.clear()      # start counting fresh so one spike is one clip
            return "funny moment" if laughs * 2 >= len(recent_ev) else "chat hype"
        return None


class LoudnessHeat:
    """Spots moments when the mic suddenly gets much louder than usual (yelling, laughing)."""

    BUCKET = 0.25      # seconds per level sample
    HISTORY = 60.0

    def __init__(self, sensitivity="Medium"):
        self.history = deque()     # (time, dB) per bucket
        self.bucket_start = None
        self.bucket_peaks = []
        self.hot = 0
        self.set_sensitivity(sensitivity)

    def set_sensitivity(self, sensitivity):
        self.jump, self.floor = SENSITIVITY.get(sensitivity, SENSITIVITY["Medium"])[2:]

    @staticmethod
    def to_db(mul):
        return 20.0 * math.log10(mul) if mul > 0.00001 else -100.0

    def add(self, now, db):
        """Feed a mic level (dBFS). Returns a reason when it spikes, else None."""
        if self.bucket_start is None:
            self.bucket_start = now
        self.bucket_peaks.append(db)
        if now - self.bucket_start < self.BUCKET:
            return None
        level = max(self.bucket_peaks)
        self.bucket_start, self.bucket_peaks = now, []
        while self.history and self.history[0][0] < now - self.HISTORY:
            self.history.popleft()
        usual = statistics.median([d for _, d in self.history]) if len(self.history) >= 20 else None
        self.history.append((now, level))
        if usual is None:
            return None
        if level >= max(self.floor, usual + self.jump):
            self.hot += 1
        else:
            self.hot = 0
        if self.hot >= 2:          # loud for at least half a second
            self.hot = -12         # then ignore about 3 seconds so one yell is one clip
            return "loud moment"
        return None


class ActionHeat:
    """Spots action in the game sound: several big bangs close together (multi-kills, close fights)."""

    BUCKET = 0.1
    HISTORY = 60.0
    WINDOW = 20.0

    def __init__(self, sensitivity="Medium"):
        self.history = deque()
        self.peaks = deque()
        self.bucket_start = None
        self.bucket_peaks = []
        self.last_peak = -1e9
        self.set_sensitivity(sensitivity)

    def set_sensitivity(self, sensitivity):
        self.need, self.jump = ACTION.get(sensitivity, ACTION["Medium"])

    def add(self, now, db):
        """Feed a game-audio level (dBFS). Returns "action burst" when the action piles up, else None."""
        if self.bucket_start is None:
            self.bucket_start = now
        self.bucket_peaks.append(db)
        if now - self.bucket_start < self.BUCKET:
            return None
        level = max(self.bucket_peaks)
        self.bucket_start, self.bucket_peaks = now, []
        while self.history and self.history[0][0] < now - self.HISTORY:
            self.history.popleft()
        usual = statistics.median([d for _, d in self.history]) if len(self.history) >= 100 else None
        self.history.append((now, level))
        if usual is None:
            return None
        if level >= max(-24.0, usual + self.jump) and now - self.last_peak >= 0.6:
            self.last_peak = now
            self.peaks.append(now)
        while self.peaks and self.peaks[0] < now - self.WINDOW:
            self.peaks.popleft()
        if len(self.peaks) >= self.need:
            self.peaks.clear()
            return "action burst"
        return None


class ClipGate:
    """Cooldown and hourly limit for automatic clips (manual clips always go through)."""

    def __init__(self, cooldown=45, max_per_hour=12):
        self.cooldown, self.max_per_hour = cooldown, max_per_hour
        self.times = deque()

    def allow(self, now, manual=False):
        while self.times and self.times[0] < now - 3600:
            self.times.popleft()
        if not manual:
            if self.times and now - self.times[-1] < self.cooldown:
                return False
            if len(self.times) >= self.max_per_hour:
                return False
        self.times.append(now)
        return True


class ScreenWatcher:
    """Looks at the picture on air about every 1.5 s (an OBS screenshot, small and local) and reports whether
    War Thunder shows a menu or the match, and how much 'Target destroyed' text is on screen. Runs on its own
    OBS connection so the app never waits on it."""

    def __init__(self, host, port, password, on_state, every=1.5):
        self.host, self.port, self.password = host, int(port), password
        self.on_state, self.every = on_state, every
        self.stop_flag = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set()

    def run(self):
        import base64
        client = None
        while not self.stop_flag.is_set():
            try:
                if client is None:
                    client = obs.ReqClient(host=self.host, port=self.port, password=self.password, timeout=3)
                    formats = [f.lower() for f in (getattr(client.get_version(), "supported_image_formats", None)
                                                   or ["bmp"])]
                    if "bmp" not in formats:
                        self.on_state(time.monotonic(), "unsupported", 0.0, False)
                        return
                resp = client.get_current_program_scene()
                scene = getattr(resp, "current_program_scene_name", None) or getattr(resp, "scene_name", "")
                shot = client.get_source_screenshot(scene, "bmp", 960, 540, -1)
                data = base64.b64decode(shot.image_data.split(",", 1)[-1])
                state, pct = screen_state(data)
                lines = feed_lines(data) if state == "game" else []
                self.on_state(time.monotonic(), state, pct, lines)
            except Exception:
                try:
                    if client is not None:
                        client.base_client.ws.close()
                except Exception:
                    pass
                client = None
                self.stop_flag.wait(5)
                continue
            self.stop_flag.wait(self.every)
        try:
            if client is not None:
                client.base_client.ws.close()
        except Exception:
            pass


class ChatListener:
    """Read-only Twitch chat (anonymous, no login). Calls on_message(user, text) from its own thread."""

    def __init__(self, channel, on_message, on_status=None):
        self.channel = channel.strip().lstrip("#").lower()
        self.on_message = on_message
        self.on_status = on_status or (lambda s: None)
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def run(self):
        stop = self.stop_event
        while not stop.is_set():
            try:
                sock = socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=30)
                sock.settimeout(30)
                for line in ("CAP REQ :twitch.tv/tags", "NICK justinfan{}".format(int(time.time()) % 90000 + 10000),
                             "JOIN #" + self.channel):
                    sock.sendall((line + "\r\n").encode())
                self.on_status("listening")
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
                self.on_status("reconnecting")
            stop.wait(5)


class TikTokHubClient:
    """Read-only link to the FoxDen TikTok hub (the BetterTok listener 2.x) on this PC. Calls on_event(event)
    for each live TikTok event and on_status(state) with "connected" / "waiting". Never sends anything to TikTok."""

    def __init__(self, url, on_event, on_status=None):
        self.url = url or CLIPPER_DEFAULTS["tiktok_hub"]
        self.on_event = on_event
        self.on_status = on_status or (lambda s: None)
        self.stop_event = threading.Event()
        self.ws = None

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def stop(self):
        self.stop_event.set()
        ws = self.ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def run(self):
        try:
            import websocket          # websocket-client, installed with obsws-python
        except ImportError:
            self.on_status("off (websocket-client missing)")
            return
        stop, wait = self.stop_event, 3
        while not stop.is_set():
            try:
                self.ws = websocket.create_connection(self.url, timeout=5)
                self.ws.settimeout(2)
                self.on_status("connected")
                wait = 3
                while not stop.is_set():
                    try:
                        raw = self.ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not raw:
                        break
                    try:
                        ev = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(ev, dict) and ev.get("type") not in ("hello", "stats"):
                        self.on_event(ev)
            except Exception:
                pass
            finally:
                ws, self.ws = self.ws, None
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:
                        pass
            if not stop.is_set():
                self.on_status("waiting")
            stop.wait(wait)
            wait = min(wait * 2, 30)


def tiktok_moment(ev, gift_min=500):
    """The clip reason for a TikTok hub event, or None. Big gifts name the gifter; small ones don't clip."""
    t = ev.get("type")
    if t == "gift" and int(ev.get("diamonds") or 0) >= max(1, int(gift_min or 1)):
        return "tiktok gift by " + str(ev.get("user") or "viewer")
    if t == "follow_wave":
        return "tiktok follows"
    return None


def parse_privmsg(line):
    """(user, text) from a raw Twitch IRC chat line, or None."""
    if " PRIVMSG #" not in line:
        return None
    rest = line[1:] if line.startswith("@") else line
    if line.startswith("@"):
        rest = rest.split(" ", 1)[1] if " " in rest else ""
    m = re.match(r":([^!\s]+)![^\s]* PRIVMSG #\S+ :(.*)", rest)
    if not m:
        return None
    return m.group(1).lower(), m.group(2)


# --------------------------------------------------------------- ffmpeg ----

# no console window, and below-normal priority so clipping never steals CPU from the game or the stream
NO_WINDOW = (0x08000000 | 0x00004000) if os.name == "nt" else 0
_ENCODER = {}


def find_ffmpeg(configured="", here=""):
    """Path to ffmpeg.exe, or "" when it is not installed."""
    candidates = [configured] if configured else []
    if here:
        candidates += [os.path.join(here, "ffmpeg.exe"), os.path.join(here, "ffmpeg", "bin", "ffmpeg.exe")]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    found = shutil.which("ffmpeg")
    if found:
        return found
    if os.name == "nt":   # winget puts it here and the app may have started before PATH changed
        base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
        if os.path.isdir(base):
            for root, _dirs, files in os.walk(base):
                if "ffmpeg.exe" in files:
                    return os.path.join(root, "ffmpeg.exe")
    return ""


def _nice():
    try:
        os.nice(10)
    except Exception:
        pass


def _run(cmd, timeout=None):
    extra = {} if os.name == "nt" else {"preexec_fn": _nice}
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                          creationflags=NO_WINDOW, **extra)


def video_encoder(ffmpeg):
    """The graphics card's H.264 encoder when there is one (NVIDIA, AMD, Intel), else the CPU one."""
    if ffmpeg in _ENCODER:
        return _ENCODER[ffmpeg]
    found = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]
    for name, opts in (("h264_nvenc", ["-preset", "p4", "-cq", "23"]),
                       ("h264_amf", ["-quality", "balanced", "-rc", "cqp", "-qp_i", "23", "-qp_p", "23"]),
                       ("h264_qsv", ["-global_quality", "23"])):
        try:
            res = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=c=black:s=1080x1920:d=0.2", "-c:v", name, "-f", "null", "-"], timeout=20)
        except Exception:
            continue
        if res.returncode == 0:
            found = ["-c:v", name] + opts
            break
    _ENCODER[ffmpeg] = found
    return found


def probe(ffmpeg, path):
    """(width, height, duration seconds) of a video, read from ffmpeg's own report."""
    err = _run([ffmpeg, "-hide_banner", "-i", path], timeout=60).stderr.decode("utf-8", "ignore")
    w = h = 0
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    if not w:
        raise ValueError("ffmpeg could not read a video from {}".format(os.path.basename(path)))
    return w, h, dur


def _even(x):
    return max(2, int(x) // 2 * 2)


def vertical_filter(layout, w, h, cam_rect=None):
    """ffmpeg filter that turns a w x h frame into a 1080x1920 frame. Output label: [v]."""
    if layout == "Center crop":
        cw = min(w, _even(h * 9 / 16))
        return "[0:v]crop={}:{},scale={}:{},setsar=1[v]".format(cw, h, OUT_W, OUT_H)
    if layout == "Game only":
        cw = min(w, _even(h * 9 / 16))
        return "[0:v]crop={}:{}:{}:0,scale={}:{},setsar=1[v]".format(cw, h, game_slice_x(w, cw, cam_rect), OUT_W, OUT_H)
    if layout == "Facecam top":
        x, y, cw, ch = cam_rect or CLIPPER_DEFAULTS["cam_rect"]
        x, y = max(0.0, min(0.95, float(x))), max(0.0, min(0.95, float(y)))
        cw, ch = max(0.05, min(1.0 - x, float(cw))), max(0.05, min(1.0 - y, float(ch)))
        cam_h, game_h = 640, OUT_H - 640
        gw = min(w, _even(h * OUT_W / game_h))
        return ("[0:v]split=2[a][b];"
                "[a]crop={}:{}:{}:{},scale={}:{}:force_original_aspect_ratio=increase,crop={}:{}[cam];"
                "[b]crop={}:{},scale={}:{}[game];"
                "[cam][game]vstack=inputs=2,setsar=1[v]").format(
            _even(w * cw), _even(h * ch), int(w * x), int(h * y), OUT_W, cam_h, OUT_W, cam_h,
            gw, h, OUT_W, game_h)
    # Blur fill
    return ("[0:v]split=2[bg][fg];"
            "[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6:2,"
            "eq=brightness=-0.08,scale={W}:{H}[bgb];"
            "[fg]scale={W}:-2[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1[v]").format(W=OUT_W, H=OUT_H)


def game_slice_x(w, cw, cam_rect):
    """Left edge of a cw-wide slice of a w-wide frame: as central as possible, but clear of the facecam box."""
    center = (w - cw) // 2
    if not cam_rect:
        return center
    cx0, cx1 = float(cam_rect[0]) * w, (float(cam_rect[0]) + float(cam_rect[2])) * w
    best, best_cost = center, None
    for x in range(0, w - cw + 1, max(2, (w - cw) // 40 or 2)):
        overlap = max(0.0, min(x + cw, cx1) - max(x, cx0))
        cost = overlap * 10 + abs(x - center)
        if best_cost is None or cost < best_cost:
            best, best_cost = x, cost
    return int(best) // 2 * 2


def hide_cam_filter(w, h, cam_rect):
    """Blurs the facecam box out of a horizontal frame. Output label: [v]."""
    x, y, cw, ch = (float(v) for v in cam_rect)
    bx, by, bw, bh = int(w * x) // 2 * 2, int(h * y) // 2 * 2, max(16, _even(w * cw)), max(16, _even(h * ch))
    bw, bh = min(bw, w - bx), min(bh, h - by)
    return ("[0:v]split=2[m][c];[c]crop={bw}:{bh}:{bx}:{by},scale=w='max(32,iw/12)':h=-2,boxblur=4:2,scale={bw}:{bh}[b];"
            "[m][b]overlay={bx}:{by},setsar=1[v]").format(bw=bw, bh=bh, bx=bx, by=by)


def cut_horizontal(ffmpeg, src, dst, start, length, cam_rect, size=None):
    """Full-size horizontal cut with the facecam blurred out (re-encoded)."""
    w, h, dur = size or probe(ffmpeg, src)
    tmp = dst + ".part.mp4"
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "{:.2f}".format(max(0.0, start)), "-i", src,
           "-t", "{:.2f}".format(length), "-filter_complex", hide_cam_filter(w, h, cam_rect),
           "-map", "[v]", "-map", "0:a:0?"] + video_encoder(ffmpeg) + [
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp]
    res = _run(cmd, timeout=900)
    if res.returncode != 0 or not os.path.isfile(tmp):
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError("ffmpeg failed: " + res.stderr.decode("utf-8", "ignore").strip()[-400:])
    os.replace(tmp, dst)
    return dst


def cut_vertical(ffmpeg, src, dst, start, length, layout="Blur fill", cam_rect=None, size=None, fades=True):
    """Cut [start, start+length] out of src and save it as a vertical clip at dst. With fades, the picture
    fades up from black over a quarter second and down over the last 0.4 s, and the sound does the same."""
    w, h, dur = size or probe(ffmpeg, src)
    start = max(0.0, float(start))
    if dur:
        length = min(float(length), max(1.0, dur - start))
    high_fps, has_audio = _stream_info(ffmpeg, src)
    vf = vertical_filter(layout, w, h, cam_rect)
    af = []
    if fades and length >= 3:
        out = max(0.0, length - 0.4)
        vf = vf[:-3] + ",fade=t=in:st=0:d=0.25,fade=t=out:st={:.2f}:d=0.4[v]".format(out)
        if has_audio:
            af = ["-af", "afade=t=in:st=0:d=0.15,afade=t=out:st={:.2f}:d=0.4".format(out)]
    tmp = dst + ".part.mp4"
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "{:.2f}".format(start), "-i", src,
           "-t", "{:.2f}".format(length), "-filter_complex", vf,
           "-map", "[v]", "-map", "0:a:0?"] + af + video_encoder(ffmpeg) + [
           "-pix_fmt", "yuv420p", "-r", "60" if high_fps else "30",
           "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", tmp]
    res = _run(cmd, timeout=900)
    if res.returncode != 0 or not os.path.isfile(tmp):
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError("ffmpeg failed: " + res.stderr.decode("utf-8", "ignore").strip()[-400:])
    os.replace(tmp, dst)
    return dst


def _stream_info(ffmpeg, src):
    """(over 45 fps, has a sound track)"""
    err = _run([ffmpeg, "-hide_banner", "-i", src], timeout=60).stderr.decode("utf-8", "ignore")
    m = re.search(r"(\d+(?:\.\d+)?) fps", err)
    return bool(m and float(m.group(1)) > 45), "Audio:" in err


def _fps_is_high(ffmpeg, src):
    return _stream_info(ffmpeg, src)[0]


def loudness_series(ffmpeg, path, track=0, on_progress=None, stop=None):
    """[(seconds, dB)] every half second over a whole recording's audio."""
    duration = probe(ffmpeg, path)[2]
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", path, "-map", "0:a:{}".format(track), "-vn",
           "-af", "aresample=8000,asetnsamples=n=4000:p=0,astats=metadata=1:reset=1,"
                  "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-",
           "-f", "null", "-"]
    extra = {} if os.name == "nt" else {"preexec_fn": _nice}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, **extra)
    series, t = [], 0.0
    for raw in proc.stdout:
        line = raw.decode("utf-8", "ignore")
        if line.startswith("frame:"):
            m = re.search(r"pts_time:([\d.]+)", line)
            if m:
                t = float(m.group(1))
        elif "RMS_level=" in line:
            v = line.split("=", 1)[1].strip()
            db = -100.0 if v in ("-inf", "inf", "nan") else max(-100.0, float(v))
            series.append((t, db))
            if on_progress and duration and len(series) % 200 == 0:
                on_progress(min(0.99, t / duration))
        if stop is not None and stop.is_set():
            proc.kill()
            break
    proc.wait()
    if not series and (stop is None or not stop.is_set()):
        raise RuntimeError("No audio found in that recording (track {}).".format(track + 1))
    return series


def _read_meta(path, key):
    out, t = [], None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith("frame:"):
                    m = re.search(r"pts_time:([-\d.]+)", line)
                    t = float(m.group(1)) if m else None
                elif key in line and t is not None:
                    v = line.split("=", 1)[1].strip()
                    try:
                        val = float(v)
                    except ValueError:
                        val = -100.0
                    if val != val or val in (float("inf"), float("-inf")):
                        val = -100.0
                    out.append((t, val))
    except OSError:
        pass
    return out


def audio_tracks(ffmpeg, path):
    """How many sound tracks a recording has."""
    err = _run([ffmpeg, "-hide_banner", "-i", path], timeout=60).stderr.decode("utf-8", "ignore")
    return len(re.findall(r"Stream #\d+:\d+.*?: Audio:", err))


def combat_analysis(ffmpeg, path, track=0, on_progress=None, stop=None, mic_track=None, dense=True,
                    hwaccel="auto"):
    """One pass over a recording: per half second, the deep boom level (explosions, shots), the voice level
    (talking) and how much the picture moves (menus, hangar and loading screens barely move).
    Returns {"t": [...], "bass": [...], "voice": [...], "full": [...], "motion": [...]}.

    Motion, menus and the kill feed are read on keyframes only (fast). The kill text is read twice a second
    from every frame when dense is on: it is often up for only 1-2 s, and OBS recordings can have 2-8 s between
    keyframes, so reading it on keyframes missed kills. hwaccel lets the graphics card decode that part."""
    try:
        return _combat_analysis(ffmpeg, path, track, on_progress, stop, mic_track, dense, hwaccel)
    except RuntimeError:
        if not (dense and hwaccel) or (stop is not None and stop.is_set()):
            raise
        return _combat_analysis(ffmpeg, path, track, on_progress, stop, mic_track, dense, "")


def _combat_analysis(ffmpeg, path, track, on_progress, stop, mic_track, dense, hwaccel):
    import tempfile
    path = os.path.abspath(path)
    duration = probe(ffmpeg, path)[2]
    work = tempfile.mkdtemp(prefix="foxden_scan_")
    # the voice level comes from the mic's own track when the recording has one (OBS: a 2nd track with only
    # the mic), else from the mid band of the mixed track
    voice_src = ("[0:a:{}]aresample=8000[a3];".format(int(mic_track)) if mic_track is not None
                 else "")
    graph = (voice_src + ("[0:a:{tr}]aresample=8000,asplit=2[a1][a2];" if mic_track is not None
                          else "[0:a:{tr}]aresample=8000,asplit=3[a1][a2][a3];") +
             "[a1]asetnsamples=n=4000:p=0,astats=metadata=1:reset=1,"
             "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=full.txt[o1];"
             "[a2]lowpass=f=140,lowpass=f=140,asetnsamples=n=4000:p=0,astats=metadata=1:reset=1,"
             "ametadata=print:key=lavfi.astats.Overall.Peak_level:file=bass.txt[o2];"
             "[a3]highpass=f=300,lowpass=f=3000,asetnsamples=n=4000:p=0,astats=metadata=1:reset=1,"
             "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=voice.txt[o3];" +
             ("[1:v]scale=1920:1080,format=yuv420p,split=3[v1][v2][v4];"
              "[2:v]fps=2,scale=1920:1080,format=yuv420p[v3];" if dense else
              "[1:v]scale=1920:1080,format=yuv420p,split=4[v1][v2][v3][v4];") +
             "[v1]scale=96:54,format=gray,tblend=all_mode=difference,split[m1][m2];"
             "[m1]signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=motion.txt[o4];"
             "[m2]lut=y='if(gt(val,16),255,0)',signalstats,"
             "metadata=print:key=lavfi.signalstats.YAVG:file=spread.txt[o5];"
             # War Thunder's menus (hangar, respawn map, spectator, scoreboard, results, loading) all have a
             # flat dark panel in the bottom-right corner; a match never does
             "[v2]crop={tw}:{th}:{tx}:{ty},format=gray,signalstats,"
             "metadata=print:key=lavfi.signalstats.YAVG:file=tray_avg.txt,"
             "metadata=print:key=lavfi.signalstats.YLOW:file=tray_low.txt,"
             "metadata=print:key=lavfi.signalstats.YHIGH:file=tray_high.txt[o6];"
             # 'Target destroyed' / 'Aircraft destroyed': a line of light red words, centred under the top of
             # the screen. Only long runs of that red survive (words, not markers), then: how much of the best
             # row is covered in the middle band, and on either side of it (wide red = scoreboard, not a kill)
             "[v3]crop={kw}:{kh}:{kx}:{ky},scale={kw2}:{kh2},format=gbrp,"
             "geq=g='{red}':b='{red}':r='{red}',format=gray,"
             "avgblur=sizeX=10:sizeY=1,lut=y='if(gt(val,65),255,0)',split=3[k1][k2][k3];"
             # row by row: a row whose side bands are red too is a wide bar (the team score bar, the
             # scoreboard strip) and doesn't count; the best remaining row is the kill text
             "[k1]crop={cw}:{kh2}:{cx}:0,scale=1:{kh2}:flags=area[km];"
             "[k2]crop={fw}:{kh2}:0:0,scale=1:{kh2}:flags=area[kl];"
             "[k3]crop={fw}:{kh2}:{rx}:0,scale=1:{kh2}:flags=area[kr];"
             "[kl][kr]blend=all_mode=lighten[ks];"
             "[km][ks]blend=all_expr='if(lte(B,{side}),A,0)',signalstats,"
             "metadata=print:key=lavfi.signalstats.YMAX:file=kill.txt[o7];" + _feed_graph()).format(
                 tr=track, tw=TRAY_BOX[2], th=TRAY_BOX[3], tx=TRAY_BOX[0], ty=TRAY_BOX[1],
                 kw=KILL_BOX[2], kh=KILL_BOX[3], kx=KILL_BOX[0], ky=KILL_BOX[1],
                 kw2=KILL_BOX[2] // 2, kh2=KILL_BOX[3] // 2, red=RED_TEXT_EXPR,
                 cw=KILL_MID[1] // 2, cx=KILL_MID[0] // 2, fw=KILL_SIDE // 2, rx=(KILL_BOX[2] - KILL_SIDE) // 2,
                 side=int(KILL_SIDE_MAX * 2.55))
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-loglevel", "error", "-progress", "pipe:1",
           "-i", path, "-skip_frame", "nokey", "-i", path] + \
          ((["-hwaccel", hwaccel] if hwaccel else []) +
            ["-skip_frame", "noref", "-skip_loop_filter", "all", "-i", path] if dense else []) + ["-filter_complex", graph] + sum((["-map", "[o%d]" % k] for k in range(1, 12)), []) + ["-f", "null", "-"]
    extra = {} if os.name == "nt" else {"preexec_fn": _nice}
    try:
        proc = subprocess.Popen(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=NO_WINDOW, **extra)
        for raw in proc.stdout:
            line = raw.decode("utf-8", "ignore")
            if line.startswith("out_time_us=") and on_progress and duration:
                try:
                    on_progress(min(0.99, int(line.split("=")[1]) / 1e6 / duration))
                except ValueError:
                    pass
            if stop is not None and stop.is_set():
                proc.kill()
                break
        err = proc.stderr.read().decode("utf-8", "ignore")
        proc.wait()
        if proc.returncode and hwaccel and not (stop is not None and stop.is_set()):
            raise RuntimeError("graphics card decoding failed: " + err.strip()[-300:])   # retried without it
        full = _read_meta(os.path.join(work, "full.txt"), "RMS_level")
        bass = _read_meta(os.path.join(work, "bass.txt"), "Peak_level")
        voice = _read_meta(os.path.join(work, "voice.txt"), "RMS_level")
        motion = _read_meta(os.path.join(work, "motion.txt"), "YAVG")
        spread = _read_meta(os.path.join(work, "spread.txt"), "YAVG")
        tray = [_read_meta(os.path.join(work, "tray_%s.txt" % k), key)
                for k, key in (("avg", "YAVG"), ("low", "YLOW"), ("high", "YHIGH"))]
        kill = _read_meta(os.path.join(work, "kill.txt"), "YMAX")
        side = [[], []]                                    # side bands are already applied row by row
        feed = {k: _read_meta(os.path.join(work, "feed_%s.txt" % k), "YMAX") for k in ("g0", "r0", "g1", "r1")}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if not full and (stop is None or not stop.is_set()):
        raise RuntimeError("Could not read the recording's audio: " + err.strip()[-300:])
    n = min(len(full), len(bass), len(voice))
    times = [full[i][0] for i in range(n)]

    def carry(series):   # motion is measured on keyframes (every few seconds): carry the latest value forward
        out, j, last = [], 0, 0.0
        for t in times:
            while j < len(series) and series[j][0] <= t + 0.25:
                last = series[j][1]
                j += 1
            out.append(last)
        return out
    mot = carry(motion)
    menu_kf = [(tray[0][i][0], 1.0 if is_menu_panel(tray[0][i][1], tray[1][i][1], tray[2][i][1]) else 0.0)
               for i in range(min(len(x) for x in tray))] if all(tray) else []
    return {"t": times, "full": [full[i][1] for i in range(n)], "bass": [bass[i][1] for i in range(n)],
            "voice": [voice[i][1] for i in range(n)], "motion": mot,
            "spread": [v / 2.55 for v in carry(spread)], "has_motion": bool(motion), "mic_track": mic_track is not None,
            "menu": [v >= 0.5 for v in carry(menu_kf)] if menu_kf else [False] * n,
            "kill": _kill_series(carry, kill, side) if kill else [0.0] * n,
            "feed": _feed_series(carry, feed, n)}


def _feed_graph():
    """ffmpeg graph part: per feed box, how much of its best row is gold runs and red runs (outputs o8-o11)."""
    parts, k = ["[v4]split=2[f0][f1];"], 8
    for b, (x, y, w, h) in enumerate(FEED_BOXES):
        parts.append("[f{b}]crop={w}:{h}:{x}:{y},format=gbrp,split=2[fg{b}][fr{b}];".format(b=b, w=w, h=h, x=x, y=y))
        for c, expr in (("g", GOLD_TEXT_EXPR), ("r", RED_TEXT_EXPR)):
            parts.append("[f{c}{b}]geq=g='{e}':b='{e}':r='{e}',format=gray,avgblur=sizeX=6:sizeY=1,"
                         "lut=y='if(gt(val,65),255,0)',scale=1:{h}:flags=area,signalstats,"
                         "metadata=print:key=lavfi.signalstats.YMAX:file=feed_{c}{b}.txt[o{k}];".format(
                             c=c, b=b, e=expr.replace("{", "{{").replace("}", "}}"), h=h, k=k))
            k += 1
    return "".join(parts).rstrip(";").replace("{", "{{").replace("}", "}}")


def feed_player(gold0, red0, gold1, red1):
    """True when a kill feed box shows your gold name and a red (enemy player) name."""
    return (gold0 >= FEED_GOLD_PCT and red0 >= FEED_RED_PCT) or (gold1 >= FEED_GOLD_PCT and red1 >= FEED_RED_PCT)


def _feed_series(carry, feed, n):
    if not all(feed.values()):
        return [False] * n
    c = {k: carry(v) for k, v in feed.items()}
    return [feed_player(c["g0"][i] / 2.55, c["r0"][i] / 2.55, c["g1"][i] / 2.55, c["r1"][i] / 2.55)
            for i in range(n)]


def kill_value(mid, left, right):
    """Kill text score 0-100 from the row coverage (0-100) of the middle band and the two side bands."""
    return 0.0 if max(left, right) > KILL_SIDE_MAX else mid


def _kill_series(carry, kill, side):
    mid = carry(kill)
    sides = [carry(sd) if sd else [0.0] * len(mid) for sd in side]
    return [kill_value(mid[i] / 2.55, sides[0][i] / 2.55, sides[1][i] / 2.55) for i in range(len(mid))]


# Screen regions on a 1920x1080 War Thunder frame (x, y, w, h), found on Zeddo's recordings.
TRAY_BOX = (1790, 1030, 110, 30)     # right of the social icons in every menu; plain dark panel there
# 'Target destroyed' is ~190 px wide, centred on x=960 (within 1 px), somewhere between y=89 and y=225
# depending on the award lines stacked with it, in a light pinkish red (about 185-200, 75-100, 72-103).
# Red warnings (OVERLOAD, ARTILLERY FIRE) and target labels are a darker crimson (about 130, 15-50, 50).
KILL_BOX = (760, 50, 400, 260)       # where the kill line can show
KILL_MID = (110, 180)                # x offset and width (inside KILL_BOX) of the middle band the words fill
KILL_SIDE = 80                       # width of the band at each side of KILL_BOX that must stay clear
RED_TEXT_EXPR = ("if(gt(r(X,Y),145)*gt(r(X,Y)-g(X,Y),50)*gt(r(X,Y)-b(X,Y),40)"
                 "*lt(abs(g(X,Y)-b(X,Y)),40),255,0)")
# The kill feed (battle log): 'ZeddoDab (IS-2)' in gold, then the victim in red. A player victim always gets a
# line here; that is how a kill on a player is told apart from an AI target. Tank HUD: right side above the
# minimap; plane HUD: bottom right.
FEED_BOXES = ((1380, 700, 526, 36), (1380, 996, 526, 50))
GOLD_TEXT_EXPR = ("if(gt(r(X,Y),150)*gt(g(X,Y),125)*lt(b(X,Y),150)*gt(r(X,Y)-b(X,Y),45)"
                  "*gt(r(X,Y)-g(X,Y),4)*lt(r(X,Y)-g(X,Y),50),255,0)")
FEED_GOLD_PCT = 6.0                  # % of the best row covered by gold name runs
FEED_RED_PCT = 22.0                  # ...and by red name runs. A player victim is 'name (vehicle)', 130-260 px
                                     # wide; AI victims are one short word ('AAA', 'Howitzer', 'Light Pillbox':
                                     # under 110 px), so they stay under this
KILL_TEXT_PCT = 70.0                 # % of the best row of the middle band covered by red words
KILL_SIDE_MAX = 25.0                 # more than this in a side band = a wide red bar (scoreboard), not words


def is_menu_panel(avg, low, high):
    """True when the bottom-right corner is War Thunder's flat dark menu panel (about 28 of 255, no texture)."""
    return 16 <= avg <= 42 and high - low <= 8


def is_red_text(r, g, b):
    return r > 145 and r - g > 50 and r - b > 40 and abs(g - b) < 40


def is_gold_text(r, g, b):
    return r > 150 and g > 125 and b < 150 and r - b > 45 and 4 < r - g < 50


def read_bmp(data):
    """Tiny BMP reader for OBS screenshots (24/32 bit). Returns (w, h, pixel(x, y) -> (r, g, b))."""
    import struct
    if data[:2] != b"BM":
        raise ValueError("not a BMP")
    off = struct.unpack_from("<I", data, 10)[0]
    w, h = struct.unpack_from("<ii", data, 18)
    bpp = struct.unpack_from("<H", data, 28)[0]
    if bpp not in (24, 32):
        raise ValueError("unsupported BMP")
    bpr = bpp // 8
    stride = (w * bpr + 3) & ~3
    top_down = h < 0
    h = abs(h)

    def pixel(x, y):
        row = y if top_down else h - 1 - y
        i = off + row * stride + x * bpr
        return data[i + 2], data[i + 1], data[i]
    return w, h, pixel


def screen_state(bmp):
    """What a War Thunder screenshot shows: ('menu' | 'game', kill text %). Works at any size."""
    w, h, px = read_bmp(bmp)
    sx, sy = w / 1920.0, h / 1080.0
    x0, y0, bw, bh = TRAY_BOX
    vals = sorted(sum(px(int((x0 + i * bw / 12.0) * sx), int((y0 + j * bh / 4.0) * sy))) / 3.0
                  for i in range(12) for j in range(4))
    n = len(vals)
    menu = is_menu_panel(sum(vals) / n, vals[n // 10], vals[n * 9 // 10])
    x0, y0, bw, bh = KILL_BOX
    cols, rows = bw // 2, bh // 2           # same half-size grid as the recording scan
    mx, mw, fw = KILL_MID[0] // 2, KILL_MID[1] // 2, KILL_SIDE // 2
    best = {"mid": 0.0, "l": 0.0, "r": 0.0}
    for j in range(rows):
        y = min(h - 1, int((y0 + j * 2) * sy))
        row = [1 if is_red_text(*px(min(w - 1, int((x0 + i * 2) * sx)), y)) else 0 for i in range(cols)]
        runs = []
        run = sum(row[:10])
        for i in range(cols):                   # 21-wide moving average, like avgblur=sizeX=10
            if i + 10 < cols:
                run += row[i + 10]
            if i - 11 >= 0:
                run -= row[i - 11]
            runs.append(1 if run * 255 > 65 * 21 else 0)
        # row by row, like the recording scan: a row that is red at the sides too is a bar, not words
        best["mid"] = max(best["mid"], kill_value(100.0 * sum(runs[mx:mx + mw]) / mw,
                                                  100.0 * sum(runs[:fw]) / fw, 100.0 * sum(runs[cols - fw:]) / fw))
    return ("menu" if menu else "game"), best["mid"]


FEED_VICTIM_MIN = 110                # px: a player victim 'name (vehicle)' is wider than any AI type name
# The battle log stacks upward and status lines ('pilot is unconscious', 'set on fire') push the kill lines up,
# so the frame check reads a taller strip than the quick scan does (found on the Dec 12-17 recordings).
# Each line: killer, a small gold arrow and the weapon name (pale gold too), then the victim.
FEED_SCAN_BOXES = ((1380, 590, 526, 152), (1380, 896, 526, 170))
FEED_NAME_MIN = 150                  # px: your gold "^FoxDh^ ZeddoDab (vehicle) -> weapon" run (170-290 px
                                     # seen). A teammate's line has only the gold arrow + weapon: 60-130 px
FEED_NAME_GAP = 150                  # px: most between the end of your name and the victim (arrow + weapon)


def _bmp_rows(data):
    """(w, h, row(y) -> bytes of that row, bytes per pixel) for a 24/32 bit BMP, top row first."""
    import struct
    if data[:2] != b"BM":
        raise ValueError("not a BMP")
    off = struct.unpack_from("<I", data, 10)[0]
    w, h = struct.unpack_from("<ii", data, 18)
    bpp = struct.unpack_from("<H", data, 28)[0]
    if bpp not in (24, 32):
        raise ValueError("unsupported BMP")
    bpr = bpp // 8
    stride = (w * bpr + 3) & ~3
    top_down = h < 0
    h = abs(h)

    def row(y):
        r = y if top_down else h - 1 - y
        return data[off + r * stride: off + (r + 1) * stride]
    return w, h, row, bpr


def _runs(xs, gap):
    """[(x0, x1, count)] runs of sorted x positions with no hole wider than gap."""
    out = []
    for x in xs:
        if out and x - out[-1][1] <= gap:
            out[-1][1] = x
            out[-1][2] += 1
        else:
            out.append([x, x, 1])
    return [tuple(r) for r in out]


def feed_lines(bmp, step=2):
    """Kill feed lines where YOU killed someone, at any size of BMP: [(y, red_x0, red_x1)] in 1920x1080 pixels.

    A line is yours when a long gold run (your squad tag, name and vehicle) is followed, within an arrow and a
    weapon name, by a red run (the victim). A teammate's kill (blue name, gold arrow, red victim) and an enemy
    killing you (red, then gold) are not. Reads every 'step' px (in 1920 wide pixels) for speed."""
    w, h, row, bpr = _bmp_rows(bmp)
    sx, sy = w / 1920.0, h / 1080.0
    lines = []
    for x0, y0, bw, bh in FEED_SCAN_BOXES:
        xs = list(range(x0, x0 + bw, step))
        cols = [(x, min(w - 1, int(x * sx)) * bpr) for x in xs]
        rows = []
        for yy in range(y0, min(1080, y0 + bh), step):
            data = row(min(h - 1, int(yy * sy)))
            gold, red, blue = [], [], []
            for x, i in cols:
                b, g, r = data[i], data[i + 1], data[i + 2]
                if r > 145:
                    if r > 150 and g > 125 and b < 150 and r - b > 45 and 4 < r - g < 50:
                        gold.append(x)
                    elif r - g > 50 and r - b > 40 and -40 < g - b < 40:
                        red.append(x)
                elif b > 140 and b - r > 35 and b - g > 15:
                    blue.append(x)
            rows.append((yy, gold, red, blue))
        j = 0
        while j < len(rows):
            yy = rows[j][0]
            # your name: the widest gold run across the next 12 px of rows (one line of letters, spaces between
            # words), mostly text, not a solid gold patch
            gold = sorted({x for _, gg, _, _ in rows[j:j + 6] for x in gg})
            name = [r for r in _runs(gold, 40) if r[1] - r[0] >= FEED_NAME_MIN and
                    0.12 <= r[2] * step / float(r[1] - r[0] + step) <= 0.95]
            if not name:
                j += 1
                continue
            nx0, nx1, _c = max(name, key=lambda r: r[1] - r[0])
            band = rows[max(0, j - 1):j + 9]               # one text line is ~12-16 px tall
            # the arrow and the weapon name ('DM13', '30x170 APHE-I') are gold-ish too. On a teammate's line a
            # blue name sits right before them (an enemy's: a red one); on yours your gold name starts the line
            # (blue letters: 2+ separate blue bits in a row on 3+ rows; plain sky is one smooth blue run)
            if sum(1 for _, _, _, bb in band
                   if len(_runs([x for x in bb if nx0 - 40 <= x < nx0], step + 1)) >= 2) >= 3:
                j += 1
                continue
            reds = sorted({x for _, _, rr, _ in band for x in rr if nx1 < x <= 1906})
            victim = None
            for rx0, rx1, cnt in _runs(reds, 40):
                if rx0 - nx1 > FEED_NAME_GAP:
                    break
                if cnt >= 5:
                    victim = (rx0, rx1)
                    break
            if victim:
                if not (lines and abs(lines[-1][1] - victim[0]) <= 4 and abs(lines[-1][2] - victim[1]) <= 4
                        and 0 < yy - lines[-1][0] <= 24):          # the same line read twice
                    lines.append((yy, victim[0], victim[1]))
                j += 9
            else:
                j += 1
    return lines


def new_player_kill(before, after_frames):
    """True when a frame after the kill text shows a new feed line where you killed a player: the red victim
    is 'name (vehicle)' wide, and the line was not already there before the kill text."""
    old = feed_lines(before) if before else []
    for bmp in after_frames:
        for _y, x0, x1 in feed_lines(bmp):
            if x1 - x0 < FEED_VICTIM_MIN:
                continue                                   # AI target: 'AAA', 'Light AA', 'Howitzer'...
            if any(abs(x0 - a) <= 4 and abs(x1 - b) <= 4 for _, a, b in old):
                continue                                   # an older line still on screen
            return True
    return False


def grab_frame(ffmpeg, src, t):
    """One full-size frame at t seconds as BMP bytes (fast seek)."""
    res = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", "{:.2f}".format(max(0.0, t)), "-i", src,
                "-frames:v", "1", "-vf", "scale=1920:1080", "-pix_fmt", "bgr24", "-f", "image2pipe",
                "-vcodec", "bmp", "-"], timeout=60)
    if res.returncode != 0 or not res.stdout:
        raise RuntimeError("could not read a frame")
    return res.stdout


def verify_kills(ffmpeg, src, a, limit=400, stop=None):
    """Checks every kill text pop-up in an analysis against the kill feed, frame by frame, and rewrites
    a["feed"] so it is only on right after kills on players. Leaves a alone when frames can't be read."""
    t, kill, menu = a["t"], a.get("kill") or [], a.get("menu") or []
    n = len(t)
    if not kill or n < 2:
        return a
    onsets = [i for i in range(n) if kill[i] >= KILL_TEXT_PCT and not (menu and menu[i])
              and (i == 0 or kill[i - 1] < KILL_TEXT_PCT)]
    feed = [False] * n
    # too many pop-ups to check one by one: check the strongest ones. A kill that isn't checked never counts
    # as yours (Zeddo: only your kills on players), so nothing falls back to the rough check
    if len(onsets) > limit:
        onsets = sorted(sorted(onsets, key=lambda i: kill[i], reverse=True)[:limit])
    failed, mine = 0, []
    for i in onsets:
        if stop is not None and stop.is_set():
            return a
        try:
            before = grab_frame(ffmpeg, src, t[i] - 1.5)
            after = [grab_frame(ffmpeg, src, t[i] + d) for d in (0.5, 1.5, 2.5, 3.5)]
        except Exception:
            failed += 1
            continue
        if new_player_kill(before, after):
            mine.append(i)
            for k in range(i, min(n, i + 6)):
                feed[k] = True
    if onsets and failed == len(onsets):
        return a                                           # frames can't be read at all: keep the quick check
    a["feed"] = feed
    a["feed_checked"] = True
    a["kill_mine"] = mine        # the kill text pop-ups that were yours, one by one (a double kill = two)
    return a


DARK_LUMA = 38.0             # mean brightness (0-255) of the middle of the picture under which a clip is too dark
                             # to watch on a phone (night maps, smoke). Dusk on the Dec 17 footage is ~65
BAD_SIGNALS = {"dark": 45.0}  # signals that make a clip a worse pick: how much they take off in Top picks


def frame_luma(bmp, step=16):
    """Mean brightness (0-255) of the middle of a BMP frame (the HUD edges left out)."""
    w, h, row, bpr = _bmp_rows(bmp)
    tot = cnt = 0
    for y in range(int(h * 0.2), int(h * 0.8), max(1, h // 60)):
        d = row(y)
        for x in range(int(w * 0.25), int(w * 0.75), max(1, w // 120)):
            i = x * bpr
            tot += 0.114 * d[i] + 0.587 * d[i + 1] + 0.299 * d[i + 2]
            cnt += 1
    return tot / cnt if cnt else 0.0


def mark_dark(ffmpeg, src, moments):
    """Adds the 'dark' signal to moments whose picture is too dark to enjoy (checks 3 frames around each)."""
    for m in moments:
        vals = []
        for d in (-2.0, 0.0, 2.0):
            try:
                vals.append(frame_luma(grab_frame(ffmpeg, src, m["t"] + d)))
            except Exception:
                pass
        if vals and statistics.median(vals) < DARK_LUMA:
            sig = m.setdefault("signals", [])
            if "dark" not in sig:
                sig.append("dark")
    return moments


def feed_state(bmp):
    """True when the kill feed shows your gold name next to a red enemy name (you just killed a player)."""
    w, h, px = read_bmp(bmp)
    sx, sy = w / 1920.0, h / 1080.0
    vals = []
    for x0, y0, bw, bh in FEED_BOXES:
        cols = bw // 2
        best = {"g": 0.0, "r": 0.0}
        for j in range(0, bh, 2):
            y = min(h - 1, int((y0 + j) * sy))
            pix = [px(min(w - 1, int((x0 + i * 2) * sx)), y) for i in range(cols)]
            for key, test in (("g", is_gold_text), ("r", is_red_text)):
                row = [1 if test(*p) else 0 for p in pix]
                run, hits = sum(row[:3]), 0
                for i in range(cols):           # 7-wide moving average, like avgblur=sizeX=6 at full size
                    if i + 3 < cols:
                        run += row[i + 3]
                    if i - 4 >= 0:
                        run -= row[i - 4]
                    if run * 255 > 65 * 7:
                        hits += 1
                best[key] = max(best[key], 100.0 * hits / cols)
        vals += [best["g"], best["r"]]
    return feed_player(*vals)


def _rolling_median(vals, half, stride=4):
    n = len(vals)
    out = []
    for i in range(n):
        out.append(statistics.median(vals[max(0, i - half):min(n, i + half + 1):stride] or [0.0]))
    return out


FIGHT_MIN_SCORE = 65.0
KILL_PICKS_MAX = 40          # most extra clips for player kills past the per-recording count
IMPACT_BEFORE_TEXT = 0.5     # s: the hit lands about this long before 'Target destroyed' shows (Dec 17 footage)


def score_combat(a, live=(), count=8, min_gap=45.0):
    """Best fight moments: deep booms piling up while the picture moves. Menus, hangar and loading screens
    (still picture) and plain talking score low. Returns [{"t", "score", "kind"}] by time, and an
    'in_game' list (True per half second) for long segments."""
    t, bass, voice, motion = a["t"], a["bass"], a["voice"], a["motion"]
    n = len(t)
    if n < 20:
        return [], []
    step = (t[-1] - t[0]) / (n - 1) if n > 1 else 0.5
    half30, half10 = max(2, int(30 / step)), max(2, int(10 / step))
    bass_usual = _rolling_median(bass, half30)
    # still picture = menu / hangar / loading: judge by the typical movement over 20 s
    if a.get("has_motion"):
        mot_med = _rolling_median(motion, half10, 1)
        moving = sorted(m for m in mot_med if m > 0)
        ref = moving[len(moving) // 2] if moving else 0.0
        limit = max(1.5, ref * 0.45)
        in_game = [m >= limit for m in mot_med]
    else:
        in_game = [True] * n
    # in a match the engine and battle keep a steady low rumble; hangar, results and loading screens are
    # near silent down there (about -55 dB), even when their camera moves or the screen cuts
    rumble = _rolling_median(bass, max(2, int(8 / step)), 1)
    # the rumble must also have been there for the last 6 s, so a short burst of sound in a menu doesn't count
    back = max(1, int(6 / step))
    in_game = [in_game[i] and rumble[i] >= -42 and min(rumble[max(0, i - back):i + 1]) >= -45 for i in range(n)]
    # the game's own menu panel on screen = not playing (hangar, respawn map, spectating, scoreboard, results)
    menu = a.get("menu") or [False] * n
    in_game = [in_game[i] and not menu[i] for i in range(n)]
    # 'Target destroyed' / award text on screen = you got a kill or a hit (players, AI and bots alike)
    killtxt = a.get("kill") or [0.0] * n
    raw = [1 if killtxt[i] >= KILL_TEXT_PCT and not menu[i] else 0 for i in range(n)]
    # award text comes and goes; red that stays on screen (a marker, a HUD element) is not a kill
    half20 = max(2, int(20 / step))
    kill = [raw[i] if raw[i] and sum(raw[max(0, i - half20):i + half20 + 1]) <= 0.35 * len(raw[max(0, i - half20):i + half20 + 1]) else 0
            for i in range(n)]
    # a boom is a sharp, loud bass hit well above the usual game rumble (top few % of a War Thunder match);
    # engines and steady gunfire stay under it
    one = max(1, int(1 / step))
    onset = [bass[i] - min(bass[max(0, i - one):i] or [bass[i]]) for i in range(n)]
    jump = [bass[i] - bass_usual[i] for i in range(n)]
    # ...and much stronger than the voice band, so yelling, laughing and menu music (strong mids) are not booms
    boom = [1 if jump[i] >= 14 and onset[i] >= 10 and bass[i] > -26 and bass[i] - voice[i] >= 8 else 0
            for i in range(n)]
    # each new kill line popping up is one kill; it is on a player when your gold name and a red name show up
    # in the kill feed with it. Kill text with no feed line = an AI target (AAA, howitzer, pillbox) or an assist
    onsets = [i for i in range(n) if kill[i] and (i == 0 or not kill[i - 1])]
    feed = a.get("feed") or [False] * n
    # the feed line must be new: an older kill line can still be on screen when an AI kill pops up. A line
    # already there only counts when it belongs to a player kill a few seconds earlier (a streak)
    player_on = []
    mine = set(a["kill_mine"]) if a.get("feed_checked") and "kill_mine" in a else None
    for i in onsets:
        if mine is not None:             # checked frame by frame: each pop-up already told yours or not
            if any(j in mine for j in range(i - 1, i + 2)):
                player_on.append(i)
            continue
        after = any(feed[i:min(n, i + int(4 / step) + 1)])
        before = any(feed[max(0, i - int(3 / step)):max(0, i - one // 2)])
        streak_on = (not a.get("feed_checked")) and player_on and t[i] - t[player_on[-1]] <= 15.0
        if after and (not before or streak_on):
            player_on.append(i)
    other_on = [i for i in onsets if i not in set(player_on)]
    streak_span = 12.0
    player_set = set(player_on)
    span = max(1, int(6 / step))
    extra = moment_rules(a, boom, in_game, menu, player_on, step)
    scores, kinds, signals = [], [], []
    for i in range(n):
        lo, hi = max(0, i - span), min(n, i + span + 1)
        booms = sum(boom[lo:hi])
        if booms:
            peak = max(jump[j] for j in range(lo, hi) if boom[j])
            hit = max(onset[j] for j in range(lo, hi) if boom[j])
        else:
            peak = hit = 0.0
        talk = max(0.0, voice[i] - bass[i] - 6)          # loud voice without booms = talking
        sc = min(booms, 6) * 6.0 + peak * 0.6 + min(hit, 40) * 0.4 - talk * 0.5
        # the kill text shows a beat after the shot: count it from 2 s before to 3 s after this point
        near = [o for o in onsets if -6.0 <= t[o] - t[i] <= 3.0]
        kills = 1 if any(o in player_set for o in near) else 0
        other = 1 if near and not kills else 0
        streak = sum(1 for o in player_on if -streak_span <= t[o] - t[i] <= streak_span) if kills else 0
        sc += 50.0 * kills + 8.0 * other + 25.0 * max(0, min(streak, 5) - 1)
        if streak >= 2:
            kind = {2: "double kill", 3: "triple kill"}.get(streak, "multi-kill")
        else:
            kind = "kill" if kills else ("big fight" if booms >= 3 else ("explosion" if booms >= 1 else "loud moment"))
        bonus, sig, rename = extra(i)
        sc += bonus
        if rename and kind in ("big fight", "explosion", "loud moment"):
            kind = rename
        kinds.append(kind)
        signals.append(sig)
        if not in_game[i] or (a.get("has_motion") and motion[i] <= 3):   # still screen: respawn map, menu
            sc *= 0.1
        scores.append(sc)
    for lt, kind in live:
        base = kind.split(" by ")[0]
        w = {"manual": 30.0, "obs hotkey": 30.0, "kill": 30.0, "chat clip": 20.0, "close call": 12.0, "action burst": 10.0,
             "funny moment": 6.0, "chat hype": 6.0, "tiktok gift": 8.0, "tiktok follows": 6.0,
             "loud moment": 1.0}.get(base, 3.0)
        lo, hi = int((lt - t[0] - 15) / step), int((lt - t[0] + 3) / step)
        for i in range(max(0, lo), min(n, hi + 1)):
            add = w if in_game[i] or base in ("manual", "obs hotkey", "chat clip") else w * 0.1
            add *= 1.0 - 0.01 * abs(t[i] - lt)       # strongest right at the logged moment
            scores[i] += add
            if add >= 10 and kinds[i] == "loud moment":
                kinds[i] = base
    a["boom"], a["kill_on"], a["in_game"] = boom, [1 if i in player_set else 0 for i in range(n)], in_game
    order = sorted(range(n), key=lambda i: scores[i], reverse=True)
    picked, checks = [], 0
    for i in order:
        if scores[i] < 20 or len(picked) >= count:
            break
        if not all(abs(t[i] - p["t"]) >= min_gap for p in picked):
            continue
        # a fight with no kill of yours that doesn't end your life is usually nothing much (repairs, bombing,
        # AI targets): only the very loudest stay
        if kinds[i] in ("big fight", "explosion", "loud moment") and scores[i] < FIGHT_MIN_SCORE:
            checks += 1
            if checks > 300 or life_ends(a, t[i]) is None:
                continue
        picked.append({"t": t[i], "score": round(scores[i], 1), "kind": kinds[i], "signals": list(signals[i])})
    player_t = [t[o] for o in player_on]

    def on_the_kill(p):
        # the peak of a kill clip is the kill itself: the frame the kill text pops up, a beat after the hit.
        # Edits cut around 'peak in clip', so it must sit on the impact, not on the loudest boom near it.
        # Its streak is the kills that follow with no gap over streak_span
        near = [x for x in player_t if -6.0 <= x - p["t"] <= 3.0]
        if not near or p["kind"] not in KILL_KINDS:
            return p
        chain = [near[0]]
        for x in player_t:
            if x > chain[-1] and x - chain[-1] <= streak_span:
                chain.append(x)
        p["t"] = round(max(0.0, chain[0] - IMPACT_BEFORE_TEXT), 2)
        p["kind"] = {1: "kill", 2: "double kill", 3: "triple kill"}.get(len(chain), "multi-kill")
        p["last_kill"] = chain[-1]
        return p
    picked = [on_the_kill(p) for p in picked]
    # every kill of yours on a player gets a clip, even past 'count' (a long stream has more than 8 of them).
    # A streak is one clip: kills already in a pick's streak are covered
    extra_kills = 0
    for o in player_on:
        if extra_kills >= KILL_PICKS_MAX:
            break
        if all(not (p["t"] - 1.0 <= t[o] <= p.get("last_kill", p["t"]) + 1.0) and abs(t[o] - p["t"]) > 3.0
               for p in picked):
            picked.append(on_the_kill({"t": t[o], "score": round(scores[o], 1), "kind": "kill",
                                       "signals": list(signals[o])}))
            extra_kills += 1
    for p in picked:
        p.pop("last_kill", None)
    for p in picked:
        if any(-6.0 <= t[o] - p["t"] <= 15.0 for o in player_on):
            p["target"] = "player"
        elif any(-6.0 <= t[o] - p["t"] <= 15.0 for o in other_on):
            p["target"] = "ai or assist"
        else:
            p["target"] = ""
        end = life_ends(a, p["t"])
        if end is not None:      # play ended soon after: end the clip there and show the run before it
            p["end"] = end
            if p["kind"] not in ("kill", "double kill", "triple kill", "multi-kill"):
                p["kind"] = "last stand"
            elif p.get("target") == "player" and "died after" not in p["signals"]:
                p["signals"].append("died after")
    return sorted(picked, key=lambda p: p["t"]), in_game


RULE_BONUS = {"hype kill": 20.0, "close call": 15.0, "long fight": 10.0, "ambush": 8.0, "comeback kill": 10.0,
              "reacts to explosion": 10.0}


def moment_rules(a, boom, in_game, menu, player_on, step):
    """Extra rules that look at more than one signal at once, so the clipper knows WHY a moment matters.
    Returns f(i) -> (score bonus, [signal names], better kind or None). The rules:
      hype kill           your kill, and your voice jumps within 6 s of it (you reacted to it)
      close call          3+ big booms around you, you yell, and you are still alive 25 s later
      long fight          6+ booms within 30 s: a real battle, not one shot
      ambush              15 s of calm in a match, then 2+ booms within 3 s
      comeback kill       your first kill after a death or a respawn (within 3 minutes)
      reacts to explosion your voice jumps within 3 s after a boom (not a kill)"""
    t, voice, bass = a["t"], a["voice"], a["bass"]
    n = len(t)
    own_mic = a.get("mic_track")
    usual = _rolling_median(voice, max(2, int(30 / step)))
    vjump = [(voice[i] - usual[i]) if (own_mic or voice[i] - bass[i] >= 0) else 0.0 for i in range(n)]
    cum = [0]
    for b in boom:
        cum.append(cum[-1] + b)

    def booms(lo, hi):
        lo, hi = max(0, lo), min(n, hi)
        return cum[hi] - cum[lo] if hi > lo else 0

    def voice_peak(lo, hi):
        lo, hi = max(0, lo), min(n, hi)
        return max(vjump[lo:hi]) if hi > lo else 0.0
    # each death / trip to the menus: the start of a menu stretch that came after 20 s of play
    deaths, played = [], 0
    for i in range(n):
        if menu[i]:
            if played >= int(20 / step) and (i == 0 or not menu[i - 1]):
                deaths.append(t[i])
            played = 0
        elif in_game[i]:
            played += 1
    first_after = set()           # the first kill of yours after each death
    for d in deaths:
        later = [o for o in player_on if 0 < t[o] - d <= 180.0]
        if later:
            first_after.add(later[0])
    s1, s3, s6, s15 = (max(1, int(x / step)) for x in (1, 3, 6, 15))
    next_menu, nxt = [None] * n, None      # time of the next menu sample: a quick 'does this life end soon'
    for i in range(n - 1, -1, -1):
        next_menu[i] = nxt
        if menu[i]:
            nxt = t[i]

    has_menu = any(menu)

    def dies_soon(i):
        if not has_menu:
            return life_ends(a, t[i]) is not None
        return next_menu[i] is not None and next_menu[i] - t[i] <= 25.0 and not menu[i]

    def at(i):
        sig, bonus, rename = [], 0.0, None
        near = [o for o in player_on if -6.0 <= t[o] - t[i] <= 3.0]
        if near:
            o = near[-1]
            if voice_peak(o, o + s6 + 1) >= 8:
                sig.append("hype kill")
            if o in first_after:
                sig.append("comeback kill")
        around = booms(i - s6, i + s6 + 1)
        if not near and around >= 3 and voice_peak(i - s3, i + s6 + 1) >= 8 and in_game[i] and \
                not dies_soon(i):
            sig.append("close call")
            rename = "close call"
        if booms(i - s15, i + s15 + 1) >= 6:
            sig.append("long fight")
        if in_game[i] and booms(i - s15 - s3, i - s3) == 0 and booms(i - s3, i + 1) >= 2 and \
                all(in_game[max(0, i - s15):i]):
            sig.append("ambush")
        if not near and "close call" not in sig:
            hits = [j for j in range(max(0, i - s6), min(n, i + s1 + 1)) if boom[j]]
            if hits and voice_peak(hits[0], hits[0] + s3 + 1) >= 10:
                sig.append("reacts to explosion")
        for name in sig:
            bonus += RULE_BONUS.get(name, 0.0)
        return bonus, sig, rename
    return at


REACTION_LIVE = {"manual": 30.0, "obs hotkey": 30.0, "chat clip": 30.0, "funny moment": 25.0, "chat hype": 20.0,
                 "tiktok gift": 20.0, "tiktok follows": 15.0, "close call": 15.0, "loud moment": 10.0}


def score_reactions(a, live=(), count=3, min_gap=45.0, avoid=()):
    """Your big reactions: laughing, yelling, hype, rage. A sudden jump of your voice well above how you were
    just talking, held for a moment, plus what chat and the live clipper flagged. Works anywhere: in a match,
    in the hangar or on Just Chatting. Returns [{"t", "score", "kind", "window": (start, stop)}] by time."""
    t, voice, bass = a["t"], a["voice"], a["bass"]
    n = len(t)
    if n < 40:
        return []
    step = (t[-1] - t[0]) / (n - 1)
    own_mic = a.get("mic_track")
    menu = a.get("menu") or [False] * n
    usual = _rolling_median(voice, max(2, int(30 / step)))
    jump = [voice[i] - usual[i] for i in range(n)]
    # with the mic mixed into the game sound, a reaction must be louder in the voice band than the game's bass,
    # so explosions and gunfire don't count as yelling
    clear = [own_mic or voice[i] - bass[i] >= 0 for i in range(n)]
    hot = [1 if jump[i] >= 8 and clear[i] else 0 for i in range(n)]
    span = max(1, int(3 / step))
    # more rules: laughing = several separate bursts close together; a big yell = far above your usual;
    # right after a boom = you reacted to something that happened in the game
    bursts = [1 if hot[i] and (i == 0 or not hot[i - 1]) else 0 for i in range(n)]
    boom = a.get("boom") or [0] * n
    span4 = max(1, int(4 / step))
    scores, kinds, signals = [], [], []
    for i in range(n):
        lo, hi = max(0, i - span), min(n, i + span + 1)
        peak = max(jump[j] for j in range(lo, hi) if clear[j]) if any(clear[lo:hi]) else 0.0
        sc = max(0.0, peak - 8.0) * 3.0 + sum(hot[lo:hi]) * 1.5
        sig, kind = [], "reaction"
        if peak >= 8:
            if sum(bursts[max(0, i - span4):i + span4 + 1]) >= 3:
                sig.append("laughing")
                kind = "laughing"
                sc += 10.0
            if peak >= 16:
                sig.append("big reaction")
                kind = kind if kind == "laughing" else "big reaction"
                sc += 10.0
            if any(boom[max(0, i - span):i + 1]):
                sig.append("reacts to explosion")
                sc += 10.0
        if jump[i] < 10 or not clear[i]:
            sc *= 0.3                      # centre the pick on the loudest part
        if menu[i]:
            sc *= 0.4                      # the hangar or respawn screen is dull to watch: only huge ones stay
        scores.append(sc)
        kinds.append(kind)
        signals.append(sig)
    for lt, kind in live:
        base = kind.split(" by ")[0]
        w = REACTION_LIVE.get(base)
        if not w:
            continue
        for i in range(max(0, int((lt - t[0] - 10) / step)), min(n, int((lt - t[0] + 2) / step) + 1)):
            scores[i] += w * (1.0 - 0.02 * abs(t[i] - lt))
            kinds[i] = base if base not in ("manual", "obs hotkey", "loud moment") else kinds[i]
    order = sorted(range(n), key=lambda i: scores[i], reverse=True)
    picked = []
    for i in order:
        if scores[i] < 25 or len(picked) >= count:
            break
        if all(abs(t[i] - p["t"]) >= min_gap for p in picked) and all(abs(t[i] - x) >= min_gap for x in avoid):
            # a reaction needs its setup: what happened before it, then a beat after
            start = max(0.0, t[i] - 12.0)
            picked.append({"t": t[i], "score": round(scores[i], 1), "kind": kinds[i], "target": "",
                           "window": (start, t[i] + 6.0), "signals": signals[i]})
    return sorted(picked, key=lambda p: p["t"])


def mix_moments(combat, reactions, count):
    """The shorts for one recording: every kill of yours, then the best of the rest (fights, deaths,
    reactions, chat moments) so a stream gives a mix, not only kills."""
    kills = [m for m in combat if m.get("target") == "player"]
    rest = sorted([m for m in combat if m not in kills] + list(reactions), key=lambda m: m["score"], reverse=True)
    # reactions get at least a third of the slots when there are good ones
    want_r = min(len(reactions), max(1, count // 3)) if reactions else 0
    # every player kill stays (they are what Zeddo wants most); the other slots still get filled up to count,
    # and the best reactions keep their share even on a stream full of kills
    out = list(kills)
    cap = max(count, len(kills) + want_r)
    for m in [m for m in rest if m in reactions][:want_r]:
        if len(out) < cap:
            out.append(m)
    for m in rest:
        if len(out) >= max(count, len(kills)):
            break
        if m not in out:
            out.append(m)
    return sorted(out, key=lambda m: m["t"])


def life_ends(a, t0, within=25.0):
    """When a fight ends your life, War Thunder shows the 'Destroyed by' card for a few seconds and then a menu
    (respawn map, spectator or hangar); a match ending goes to the results the same way. Returns the time the
    clip should end (just after the card, before the menu) if that happens within 'within' s after t0."""
    t, menu = a["t"], a.get("menu")
    if menu and any(menu):
        if any(menu[i] for i in range(len(t)) if t0 - 3 <= t[i] <= t0):
            return None          # already in a menu at the moment itself: nothing to end
        for i in range(len(t)):
            if t0 < t[i] <= t0 + within and menu[i]:
                return max(t0 + 1.0, t[i] - 2.0)
        return None
    # older analyses without the menu check: the battle goes quiet behind the card
    bass, motion = a["bass"], a.get("motion") or []
    for i in range(len(t)):
        if t[i] <= t0 + 1.5:
            continue
        if t[i] > t0 + within:
            break
        if bass[i] <= -50 or (motion and a.get("has_motion") and motion[i] <= 3):
            return max(t0 + 4.0, t[i] - 2.0)
    return None


def action_window(a, t0, end=None, min_len=15.0, max_len=45.0, lead=5.0, tail=3.5, chain=8.0,
                  back=30.0, fwd=15.0, duration=None):
    """Start and end of a clip fitted to the fight around t0 (needs score_combat(a) first).

    The fight is the chain of booms and kill pop-ups around t0 with no gap longer than 'chain' seconds. The clip
    opens 'lead' seconds before its first shot (a beat of build-up), and closes 'tail' seconds after its last one
    (long enough to read the kill text), or where your life ended (end). It never opens on a menu or respawn
    screen, and is stretched to min_len / trimmed to max_len keeping the peak in view."""
    t = a["t"]
    n = len(t)
    boom, kon, menu = a.get("boom") or [0] * n, a.get("kill_on") or [0] * n, a.get("menu") or [False] * n
    dur = duration or (t[-1] + 0.5 if t else 0.0)
    # kill text shows about a second after the shot that earned it
    events = sorted([t[i] for i in range(n) if boom[i] and t0 - back <= t[i] <= t0 + fwd] +
                    [t[i] - 1.0 for i in range(n) if kon[i] and t0 - back <= t[i] <= t0 + fwd])
    kill_times = [t[i] for i in range(n) if kon[i] and t0 - back <= t[i] <= t0 + fwd]
    first = last = t0
    for e in reversed([e for e in events if e < t0]):
        if first - e > chain:
            break
        first = e
    for e in [e for e in events if e > t0]:
        if e - last > chain * 0.75:
            break
        last = e
    start = first - lead
    stop = last + tail
    if any(abs(k - 1.0 - last) < 0.01 or abs(k - last) < 1.5 for k in kill_times):
        stop += 1.0                                   # let the award text finish
    if end is not None:
        stop = end
    # don't open on a menu: start after the last menu frame before the moment (respawn map, spectating)
    floor = 0.0
    for i in range(n):
        if t[i] >= t0:
            break
        if menu[i]:
            # a menu for at least 2 s (respawn map, hangar), not a quick look at the scoreboard
            if all(menu[k] for k in range(max(0, i - 3), i + 1)):
                floor = t[i] + 1.0
    if end is None:                                   # nor run into one after it
        for i in range(n):
            if t[i] > t0 + 1.0 and menu[i]:
                stop = min(stop, t[i] - 0.5)
                break
    start = max(start, floor, 0.0)
    stop = min(max(stop, t0 + 1.0), dur)
    if stop - start < min_len:                        # short fight: add build-up first, a little after
        pad = min_len - (stop - start)
        cap_after = 0.0 if end is not None else pad * 0.35
        grow = min(pad - cap_after, start - max(floor, 0.0))
        start -= grow
        stop = min(dur, stop + (pad - grow))
        start = max(max(floor, 0.0), min(start, stop - min_len))
    if stop - start > max_len:                        # long fight: keep the end (the payoff), trim the run-up
        start = stop - max_len
        if t0 < start + 3.0:                          # ...unless that cuts the peak itself
            start = max(0.0, t0 - 3.0)
            stop = start + max_len
    return round(start, 2), round(stop, 2)


SMART_LIVE = ("kill", "action burst", "close call", "manual", "obs hotkey")


def live_window(ff, path, size, reason, back, length, s):
    """(start, length) for a live replay: fitted to the fight around the moment, which happened 'back' seconds
    before the end of the replay. Chat moments (talk, jokes) keep the plain window."""
    dur = size[2]
    plain = (max(0.0, dur - length) if dur else 0.0, length)
    if not dur or not s.get("smart_length", True) or reason.split(" by ")[0] not in SMART_LIVE or dur < 12:
        return plain
    a = combat_analysis(ff, path)
    if len(a["t"]) < 20:
        return plain
    score_combat(a, count=1)
    t0 = max(0.0, dur - back)
    start, stop = action_window(a, t0, life_ends(a, t0), float(s.get("min_seconds", 15)), length, duration=dur)
    return start, stop - start


def clip_start(m, before, length):
    """Where a clip for moment m starts: 'before' seconds ahead of it, or so it ends right where your life ended."""
    if m.get("end") is not None:
        return max(0.0, min(m["t"] - before, m["end"] + 1.0 - length))
    return max(0.0, m["t"] - before)


def scan_recording(ff, path, s, base, live=(), stop=None, on_progress=None, on_clip=None):
    """Finds the fights in one recording and cuts them. Returns (shorts, long pieces, folder), or None if stopped."""
    prog = on_progress or (lambda p: None)
    size = probe(ff, path)
    start_wall = os.path.getmtime(path) - size[2]
    mic = s.get("mic_track", "auto")
    if mic == "auto":
        try:
            mic = 1 if audio_tracks(ff, path) >= 2 else None
        except Exception:
            mic = None
    a = combat_analysis(ff, path, 0, lambda p: prog(p * 0.4), stop, mic_track=mic)
    if stop is not None and stop.is_set():
        return None
    verify_kills(ff, path, a, stop=stop)        # player kills only: read the kill feed frame by frame
    if stop is not None and stop.is_set():
        return None
    length = s["seconds_before"] + s["seconds_after"]
    moments, in_game = score_combat(a, live, s["scan_count"], max(45.0, length))
    if s.get("clip_reactions", True):
        reactions = score_reactions(a, live, max(2, s["scan_count"] // 2), 45.0, [m["t"] for m in moments])
        moments = mix_moments(moments, reactions, s["scan_count"])
    if stop is not None and stop.is_set():
        return None
    mark_dark(ff, path, moments)                # night maps and smoke rank lower in Top picks
    folder = os.path.join(base, slug(os.path.splitext(os.path.basename(path))[0], 40))
    if not moments:
        return 0, 0, folder
    for sub in ("shorts", "highlights", "long"):
        os.makedirs(os.path.join(folder, sub), exist_ok=True)
    ext = os.path.splitext(path)[1]
    cam = s.get("cam_rect") if s.get("hide_cam") else None
    layout = s.get("scan_layout") or s["layout"]
    rows = []
    segs = long_segments(score_combat(a, live, s["scan_count"] * 2, 30.0)[0], size[2], s["long_count"])
    steps = len(moments) + len(segs)
    for i, m in enumerate(moments):
        if stop is not None and stop.is_set():
            return None
        prog(0.4 + 0.6 * i / steps)
        t = m["t"]
        start, clip_len = clip_start(m, s["seconds_before"], length), length
        if m.get("window"):
            start = m["window"][0]
            clip_len = min(size[2] or 1e9, m["window"][1]) - start
        elif s.get("smart_length", True):
            start, clip_end = action_window(a, t, m.get("end"), float(s.get("min_seconds", 15)), length,
                                            duration=size[2])
            clip_len = clip_end - start
        name = clip_name(m["kind"], "at-" + mmss(t).replace(":", "-"), start_wall + t)
        short = unique_path(os.path.join(folder, "shorts"), name)
        cut_vertical(ff, path, short, start, clip_len, layout, s.get("cam_rect"), size, fades=s.get("fades", True))
        hl = ""
        if cam:
            try:
                hl = cut_horizontal(ff, path, unique_path(os.path.join(folder, "highlights"), name), start,
                                    clip_len, cam, size)
            except Exception:
                hl = ""
        if not hl:               # no facecam blur wanted, or it failed: a plain full-quality cut
            try:
                hl = copy_cut(ff, path, unique_path(os.path.join(folder, "highlights"), name[:-4] + ext),
                              start, clip_len)
            except Exception:
                hl = ""
        rows.append({"time": mmss(t), "kind": m["kind"], "score": m["score"], "start": mmss(start),
                     "seconds": round(clip_len, 1), "peak": round(t - start, 1),
                     "target": m.get("target", ""), "signals": "; ".join(m.get("signals") or []),
                     "short": os.path.basename(short), "highlight": os.path.basename(hl)})
        if on_clip:
            on_clip(m["kind"], t, short)
    for j, (sa, sb, score, kinds) in enumerate(segs):
        if stop is not None and stop.is_set():
            return None
        prog(0.4 + 0.6 * (len(moments) + j) / steps)
        name = "{:02d}_{}-{}_{}{}".format(j + 1, mmss(sa).replace(":", "-"), mmss(sb).replace(":", "-"),
                                          slug("-".join(kinds), 40), ext)
        dst = unique_path(os.path.join(folder, "long"), name)
        try:
            copy_cut(ff, path, dst, sa, sb - sa)
        except Exception:
            continue
        rows.append({"time": "{} to {}".format(mmss(sa), mmss(sb)), "kind": ", ".join(kinds), "score": score,
                     "long": os.path.basename(dst)})
    write_moments_csv(os.path.join(folder, "moments.csv"), rows)
    return len(moments), len(segs), folder


def pick_highlights(series, count=8, min_gap=45.0, min_jump=6.0):
    """The loudest moments compared with what was usual around them: [(seconds, score dB)], by time."""
    if len(series) < 10:
        return []
    levels = [d for _, d in series]
    n, half = len(levels), 60          # 30 s either side at 2 samples per second
    scores = []
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half)
        window = levels[lo:hi:4]       # every 4th sample keeps this fast on 4-hour streams
        usual = statistics.median(window)
        near = levels[max(0, i - 1):min(n, i + 2)]
        scores.append(sum(near) / len(near) - usual)
    order = sorted(range(n), key=lambda i: scores[i], reverse=True)
    picked = []
    for i in order:
        if scores[i] < min_jump or len(picked) >= count:
            break
        t = series[i][0]
        if all(abs(t - p[0]) >= min_gap for p in picked):
            picked.append((t, round(scores[i], 1)))
    return sorted(picked)


def score_recording(series, live=(), count=8, min_gap=45.0, min_jump=6.0):
    """Best moments of a recording from its sound plus moments logged live (chat, mic, game, buttons).

    series: [(seconds, dB)] from loudness_series. live: [(seconds into the recording, kind)].
    Returns [{"t", "score", "kind"}] sorted by time."""
    n = len(series)
    if n < 10:
        return []
    levels = [d for _, d in series]
    step = series[1][0] - series[0][0] if n > 1 and series[1][0] > series[0][0] else 0.5
    half = max(2, int(30 / step))
    usual = []
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half)
        usual.append(statistics.median(levels[lo:hi:4]))
    spike = []
    for i in range(n):
        near = levels[max(0, i - 1):min(n, i + 2)]
        spike.append(sum(near) / len(near) - usual[i])
    hot = [1 if levels[i] - usual[i] >= 8 else 0 for i in range(n)]
    span = max(1, int(10 / step))
    density = []
    for i in range(n):
        lo, hi = i - span, i + span
        density.append(sum(hot[max(0, lo):min(n, hi)]))
    scores = [spike[i] + 1.5 * max(0, density[i] - 2) for i in range(n)]
    kinds = ["action burst" if density[i] >= 6 else "loud moment" for i in range(n)]
    for t, kind in live:
        w = MOMENT_WEIGHT.get(kind.split(" by ")[0], 6.0)
        lo, hi = int((t - 15) / step), int((t + 3) / step)
        for i in range(max(0, lo), min(n, hi + 1)):
            if w > 0:
                scores[i] += w
                kinds[i] = kind.split(" by ")[0]
    order = sorted(range(n), key=lambda i: scores[i], reverse=True)
    picked = []
    for i in order:
        if scores[i] < min_jump or len(picked) >= count:
            break
        t = series[i][0]
        if all(abs(t - p["t"]) >= min_gap for p in picked):
            picked.append({"t": t, "score": round(scores[i], 1), "kind": kinds[i]})
    return sorted(picked, key=lambda p: p["t"])


def long_segments(moments, duration, count=6, join=90.0, before=45.0, after=30.0, longest=240.0):
    """Groups nearby moments into longer stretches for long-form editing: [(start, end, score, kinds)]."""
    groups = []
    for m in sorted(moments, key=lambda m: m["t"]):
        if groups and m["t"] - groups[-1][-1]["t"] <= join:
            groups[-1].append(m)
        else:
            groups.append([m])
    segs = []
    for g in groups:
        start = max(0.0, g[0]["t"] - before)
        end = min(duration or 1e12, g[-1]["t"] + after)
        if g[-1].get("end") is not None:          # play ended there (death, match over): stop before the menus
            end = min(end, g[-1]["end"] + 1.0)
        if end - start > longest:
            end = start + longest
        kinds = sorted({m["kind"] for m in g})
        segs.append((start, end, round(sum(m["score"] for m in g), 1), kinds))
    segs.sort(key=lambda s: s[2], reverse=True)
    return sorted(segs[:count])


def copy_cut(ffmpeg, src, dst, start, length):
    """Cut a piece out without re-encoding (fast, full quality, all audio tracks). Starts on a keyframe."""
    tmp = dst + ".part" + os.path.splitext(dst)[1]
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "{:.2f}".format(max(0.0, start)), "-i", src,
           "-t", "{:.2f}".format(length), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
           "-avoid_negative_ts", "make_zero", tmp]
    res = _run(cmd, timeout=900)
    if res.returncode != 0 or not os.path.isfile(tmp):
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError("ffmpeg failed: " + res.stderr.decode("utf-8", "ignore").strip()[-400:])
    os.replace(tmp, dst)
    return dst


VIDEO_EXT = (".mkv", ".mp4", ".flv", ".mov", ".ts")


def find_new_recordings(folders, scanned, skip_dirs=(), min_bytes=300_000_000, max_age_days=3, quiet_for=120):
    """Stream recordings in these folders (top level only) that are finished and not scanned yet."""
    now = time.time()
    found = []
    skip = [os.path.normcase(os.path.abspath(d)) for d in skip_dirs if d]
    for folder in folders:
        if not folder or not os.path.isdir(folder):
            continue
        if any(os.path.normcase(os.path.abspath(folder)).startswith(d) for d in skip):
            continue
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if not name.lower().endswith(VIDEO_EXT) or name.lower().startswith("replay"):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            if st.st_size < min_bytes or now - st.st_mtime < quiet_for or now - st.st_mtime > max_age_days * 86400:
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in scanned:
                continue
            found.append(path)
    return sorted(set(found), key=os.path.getmtime)


def write_moments_csv(path, rows):
    """rows: dicts with time, kind, score, short, highlight, long."""
    import csv
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        # columns are only ever added at the end: other tools (the Edit Builder) read them by name
        w.writerow(["time in recording", "kind", "score", "vertical short", "horizontal highlight", "long-form segment",
                    "clip start", "clip seconds", "peak in clip", "target", "signals"])
        for r in rows:
            w.writerow([r.get("time", ""), r.get("kind", ""), r.get("score", ""), r.get("short", ""),
                        r.get("highlight", ""), r.get("long", ""), r.get("start", ""), r.get("seconds", ""),
                        r.get("peak", ""), r.get("target", ""), r.get("signals", "")])


# --------------------------------------------------------------- naming ----

def slug(text, limit=28):
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return (s[:limit].strip("-")) or "stream"


def clip_name(game, reason, when=None):
    """2026-12-01_21-04-33_war-thunder_loud-moment.mp4"""
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(when or time.time()))
    return "{}_{}_{}.mp4".format(stamp, slug(game), slug(reason, 20))


def unique_path(folder, name):
    path = os.path.join(folder, name)
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = "{}-{}{}".format(base, n, ext)
        n += 1
    return path


def default_out_dir():
    if os.name == "nt" and os.path.isdir("D:\\"):
        return os.path.join("D:\\", "FoxDen Clips")      # its own folder, kept apart from D:\\Edits
    home = os.path.expanduser("~")
    videos = os.path.join(home, "Videos")
    return os.path.join(videos if os.path.isdir(videos) else home, "FoxDen Clips")


def mmss(seconds):
    seconds = int(seconds)
    return "{}:{:02d}:{:02d}".format(seconds // 3600, seconds // 60 % 60, seconds % 60)


# ============================================================== stream recaps ====
# After every stream: kills and streaks seen live, clips made live, Twitch chat peaks, TikTok stats from the
# BetterTok listener's log, and (when it finishes) the scan of the recording. Saved in <clips>\_recaps.
# The FoxDen Launcher reads the same recap.json files, so keep their keys.

def _sibling_dirs(root):
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    return [os.path.join(root, n) for n in names if os.path.isdir(os.path.join(root, n))]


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
        signals = collections.Counter()
        shorts = longs = player = 0
        for r in rows:
            for sig in (r.get("signals") or "").split(";"):
                if sig.strip():
                    signals[sig.strip()] += 1
            if r.get("vertical short"):
                shorts += 1
                kinds[r.get("kind", "")] += 1
            if r.get("long-form segment"):
                longs += 1
            if (r.get("target") or "").strip() == "player":
                player += 1
        out.append({"folder": folder, "recording": name, "shorts": shorts, "long": longs, "player_kills": player,
                    "kinds": dict(kinds), "signals": dict(signals)})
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
        "app": "{} {}".format(APP_NAME, APP_VERSION),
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
            if x.get("signals"):
                lines.append("  - " + ", ".join("{} x{}".format(n, c) for n, c in
                                                sorted(x["signals"].items(), key=lambda kv: -kv[1])))
    else:
        lines.append("- Still waiting for the Auto Clipper's scan of the recording.")
    lines += ["", "_Made by {}_".format(r["app"])]
    return "\n".join(lines) + "\n"


def recaps_dir(root):
    return os.path.join(root, "_recaps")


def live_session_path(root):
    return os.path.join(recaps_dir(root), "_live_session.json")


def save_recap(root, recap):
    folder = os.path.join(recaps_dir(root), time.strftime("%Y-%m-%d_%H-%M", time.localtime(recap["start"])))
    os.makedirs(folder, exist_ok=True)
    atomic_write_text(os.path.join(folder, "recap.json"), json.dumps(recap, indent=2))
    atomic_write_text(os.path.join(folder, "recap.md"), recap_markdown(recap))
    return folder


def load_recaps(root, limit=60):
    out = []
    for folder in sorted(_sibling_dirs(recaps_dir(root)), reverse=True):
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


# ============================================================== gallery ====
# Every clip in the clips folder shows in the Gallery. Clips you don't keep move to "Archive" after
# 30 days, and archived clips go to the Recycle Bin 30 days after that. Kept clips are never touched.

GALLERY_FILE = "gallery.json"
ARCHIVE_DIR = "Archive"
THUMB_DIR = ".thumbs"
DAY = 86400.0


def gallery_load(root):
    try:
        with open(os.path.join(root, GALLERY_FILE), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("clips"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"clips": {}}


def gallery_save(root, data):
    os.makedirs(root, exist_ok=True)
    atomic_write_text(os.path.join(root, GALLERY_FILE), json.dumps(data, indent=1, sort_keys=True))


def _rel(root, path):
    return os.path.relpath(path, root).replace("\\", "/")


def gallery_items(root, data=None):
    """All clips under root: [{rel, path, mtime, size, archived, kept, archived_at}], newest first.
    The record of a clip is keyed by its path outside the archive, so it follows the clip into the archive."""
    data = data or gallery_load(root)
    rec = data["clips"]
    items = []
    if not os.path.isdir(root):
        return items
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and not d.startswith("_")]
        for name in filenames:
            if not name.lower().endswith(VIDEO_EXT) or ".part" in name:
                continue
            path = os.path.join(dirpath, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            rel = _rel(root, path)
            archived = rel.split("/", 1)[0] == ARCHIVE_DIR
            key = rel.split("/", 1)[1] if archived and "/" in rel else rel
            r = rec.get(key, {})
            items.append({"rel": rel, "key": key, "path": path, "mtime": r.get("made", st.st_mtime),
                          "size": st.st_size, "archived": archived, "kept": bool(r.get("kept")),
                          "archived_at": r.get("archived_at"), "edit": bool(r.get("edit"))})
    items.sort(key=lambda i: i["mtime"], reverse=True)
    return items


def gallery_plan(items, now, archive_days=30, delete_days=30):
    """What tidying would do right now: (to_archive, to_delete) lists of items. Kept clips are never in it."""
    to_archive, to_delete = [], []
    for it in items:
        if it["kept"]:
            continue
        if not it["archived"] and now - it["mtime"] >= archive_days * DAY:
            to_archive.append(it)
        elif it["archived"] and now - (it["archived_at"] or now) >= delete_days * DAY:
            to_delete.append(it)
    return to_archive, to_delete


def days_left(it, now, archive_days=30, delete_days=30):
    """Days until the clip is archived (not archived yet) or deleted (archived). None when kept."""
    if it["kept"]:
        return None
    if it["archived"]:
        return max(0.0, delete_days - (now - (it["archived_at"] or now)) / DAY)
    return max(0.0, archive_days - (now - it["mtime"]) / DAY)


def send_to_recycle_bin(path):
    """Deletes a file the safe way: to the Recycle Bin on Windows (can be restored from there)."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                        ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        op = SHFILEOPSTRUCTW(None, 3, os.path.abspath(path) + "\0", None, 0x0040 | 0x0010 | 0x0004 | 0x0400,
                             False, None, None)       # FO_DELETE, ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
        if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) != 0 or os.path.exists(path):
            raise OSError("Could not move {} to the Recycle Bin".format(os.path.basename(path)))
    else:
        os.remove(path)


def gallery_set(root, item, **fields):
    data = gallery_load(root)
    data["clips"].setdefault(item["key"], {}).update(fields)
    gallery_save(root, data)


def gallery_delete(root, item):
    """Sends one clip to the Recycle Bin (it can be restored from there) and forgets it."""
    send_to_recycle_bin(item["path"])
    data = gallery_load(root)
    data["clips"].pop(item["key"], None)
    gallery_save(root, data)


EDIT_PICKS = os.path.join("_resolve", "picks.txt")


def write_edit_picks(root, items):
    """The clips picked for the next edit, in order, for the FoxDen Edit Builder: <clips>\_resolve\picks.txt,
    one full path per line. Returns its path."""
    dst = os.path.join(root, EDIT_PICKS)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst + ".tmp", "w", encoding="utf-8") as f:
        f.write("# Clips picked in the Auto Clipper gallery for the next edit, in order\n")
        f.write("".join(it["path"] + "\n" for it in items))
    os.replace(dst + ".tmp", dst)
    return dst


def find_edit_builder():
    """foxden_edit_builder.pyw in a sibling app folder (FoxDen Edit Builder), or None."""
    parent = os.path.dirname(HERE)
    try:
        names = sorted(os.listdir(parent))
    except OSError:
        return None
    for name in names:
        path = os.path.join(parent, name, "foxden_edit_builder.pyw")
        if os.path.isfile(path):
            return path
    return None


def edit_builder_version(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', f.read(), re.M)
        return tuple(int(x) for x in re.findall(r"\d+", m.group(1))[:3]) if m else (0,)
    except OSError:
        return (0,)


def gallery_archive(root, item, now=None):
    """Moves a clip into Archive (same subfolders). Returns the new path."""
    dst = os.path.join(root, ARCHIVE_DIR, *item["key"].split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        dst = unique_path(os.path.dirname(dst), os.path.basename(dst))
    os.replace(item["path"], dst)
    data = gallery_load(root)
    data["clips"].setdefault(item["key"], {}).update({"archived_at": now or time.time(), "made": item["mtime"]})
    gallery_save(root, data)
    return dst


def gallery_restore(root, item):
    """Moves an archived clip back to where it was."""
    dst = os.path.join(root, *item["key"].split("/"))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        dst = unique_path(os.path.dirname(dst), os.path.basename(dst))
    os.replace(item["path"], dst)
    data = gallery_load(root)
    r = data["clips"].setdefault(item["key"], {})
    r.pop("archived_at", None)
    r["made"] = time.time()          # a fresh 30 days
    gallery_save(root, data)
    return dst


def gallery_tidy(root, now=None, archive_days=30, delete_days=30, delete=send_to_recycle_bin):
    """Archives and deletes what is due. Returns (archived, deleted, errors)."""
    now = now or time.time()
    to_archive, to_delete = gallery_plan(gallery_items(root), now, archive_days, delete_days)
    archived = deleted = 0
    errors = []
    for it in to_archive:
        try:
            gallery_archive(root, it, now)
            archived += 1
        except OSError as exc:
            errors.append(str(exc))
    for it in to_delete:
        try:
            delete(it["path"])
            deleted += 1
            data = gallery_load(root)
            data["clips"].pop(it["key"], None)
            gallery_save(root, data)
        except OSError as exc:
            errors.append(str(exc))
    if os.path.isdir(os.path.join(root, ARCHIVE_DIR)):        # drop empty folders left in the archive
        for dirpath, _dirs, _files in sorted(os.walk(os.path.join(root, ARCHIVE_DIR)), reverse=True):
            try:
                if dirpath != os.path.join(root, ARCHIVE_DIR) and not os.listdir(dirpath):
                    os.rmdir(dirpath)
            except OSError:
                pass
    return archived, deleted, errors


ALL_FOLDERS = "All folders"
TOP_FOLDER = "(top folder)"


def gallery_folders(items):
    """The clip folders (a live day, a recording or VOD scan), the one with the newest clip first.
    A folder is the first part of a clip's path, so 'rescan 1.0.4/<recording>' shows as 'rescan 1.0.4'."""
    newest = {}
    for it in items:
        if it["archived"]:
            continue
        top = it["key"].split("/", 1)[0] if "/" in it["key"] else TOP_FOLDER
        newest[top] = max(newest.get(top, 0.0), it["mtime"])
    return sorted(newest, key=lambda k: newest[k], reverse=True)


TOP_PICKS = 25                 # how many clips the "Top picks" view shows
# live clips have no moments.csv: their name says why they were saved (..._<game>_<reason>.mp4)
LIVE_PICK_SCORE = {"kill": 70.0, "manual": 60.0, "obs-hotkey": 60.0, "chat-clip": 55.0, "close-call": 40.0,
                   "action-burst": 35.0, "funny-moment": 35.0, "tiktok-gift": 35.0, "chat-hype": 30.0,
                   "tiktok-follows": 30.0, "loud-moment": 10.0}
KILL_KINDS = ("kill", "double kill", "triple kill", "multi-kill")


def _read_moments(csv_path, cache):
    """{clip file name: row} from one moments.csv (vertical shorts and horizontal highlights both)."""
    if csv_path in cache:
        return cache[csv_path]
    import csv
    rows = {}
    try:
        with open(csv_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                for col in ("vertical short", "horizontal highlight"):
                    if r.get(col):
                        rows[r[col]] = r
    except (OSError, ValueError):
        pass
    cache[csv_path] = rows
    return rows


def pick_score(it, cache=None):
    """How good a clip is for the "Top picks" list, and why: (score, why) or (None, why) when it should not
    be a pick (bot kills and assists, long-form pieces, the horizontal copy of a vertical short).
    Your player kills rank first, then kills with a reaction, streaks, close calls and big reactions."""
    cache = {} if cache is None else cache
    parts = it["key"].split("/")
    sub = parts[-2] if len(parts) >= 2 else ""
    name = parts[-1]
    if sub in ("long", "highlights"):
        return None, "not a short"
    if sub == "shorts" and len(parts) >= 3:
        row = _read_moments(os.path.join(os.path.dirname(os.path.dirname(it["path"])), "moments.csv"), cache).get(name)
    else:
        row = None
    if row is not None:
        target = (row.get("target") or "").strip()
        if target == "ai or assist":
            return None, "bot kill or assist"
        try:
            sc = float(row.get("score") or 0)
        except ValueError:
            sc = 0.0
        kind = (row.get("kind") or "").strip()
        sig = [x.strip() for x in (row.get("signals") or "").split(";") if x.strip()]
        sc = min(sc, 150.0)
        if target == "player":
            sc += 60.0
        sc += {"double kill": 25.0, "triple kill": 45.0, "multi-kill": 60.0}.get(kind, 0.0)
        sc += 10.0 * len([x for x in sig if x not in BAD_SIGNALS])
        sc -= sum(BAD_SIGNALS.get(x, 0.0) for x in sig)
        shown = [x for x in sig if x != kind]
        why = kind + (" · " + ", ".join(shown) if shown else "")
        return sc, why
    # a live clip, or one without a moments.csv: go by the reason in its name
    stem = os.path.splitext(name)[0]
    reason = ""
    for key in sorted(LIVE_PICK_SCORE, key=len, reverse=True):
        if stem.endswith("_" + key) or stem.endswith("_" + key + "-2") or "_" + key + "-by-" in stem:
            reason = key
            break
    if not reason:
        return 5.0, "saved clip"
    return LIVE_PICK_SCORE[reason], reason.replace("-", " ") + " (live)"


def gallery_rank(items):
    """Adds 'pick' (score or None) and 'why' to each clip. Reads each moments.csv once."""
    cache = {}
    for it in items:
        try:
            it["pick"], it["why"] = pick_score(it, cache)
        except Exception:
            it["pick"], it["why"] = None, ""
    return items


def gallery_view(items, view="Clips", folder=ALL_FOLDERS):
    """The clips a Gallery view shows: Top picks / Clips / Kept / Archive, optionally only one folder."""
    if view == "Top picks":
        out = [i for i in items if not i["archived"] and i.get("pick") is not None]
    elif view == "Kept":
        out = [i for i in items if i["kept"]]
    elif view == "Archive":
        out = [i for i in items if i["archived"]]
    else:
        out = [i for i in items if not i["archived"]]
    if folder and folder != ALL_FOLDERS:
        out = [i for i in out if (i["key"].split("/", 1)[0] if "/" in i["key"] else TOP_FOLDER) == folder]
    if view == "Top picks":
        out = sorted(out, key=lambda i: (i["pick"], i["mtime"]), reverse=True)[:TOP_PICKS]
        for n, it in enumerate(out):
            it["rank"] = n + 1
    return out


def make_thumb(ffmpeg, src, dst, height=96):
    """A small PNG frame from a clip (for the gallery)."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".part.png"
    res = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "3", "-i", src, "-frames:v", "1",
                "-vf", "scale=-2:{}".format(height), tmp], timeout=60)
    if res.returncode != 0 or not os.path.isfile(tmp):
        res = _run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-frames:v", "1",
                    "-vf", "scale=-2:{}".format(height), tmp], timeout=60)
    if os.path.isfile(tmp):
        os.replace(tmp, dst)
        return dst
    return ""


def thumb_path(root, item):
    import hashlib
    h = hashlib.sha1((item["key"] + str(item["size"])).encode("utf-8")).hexdigest()[:16]
    return os.path.join(root, THUMB_DIR, h + ".png")


# ================================================================== page ====

class ClipperPage(ctk.CTkFrame):
    """Auto Clipper: saves highlight moments from OBS and turns them into vertical clips. Never posts."""

    MIC_KINDS = ("wasapi_input_capture", "coreaudio_input_capture", "pulse_input_capture", "alsa_input_capture")

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        s = clipper.merged_settings(app.cfg.get("clipper")) if clipper else {}
        self.s = s
        self.running = False
        self.events = queue.Queue()      # from the OBS event thread, chat thread and clip worker
        self.jobs = queue.Queue()        # clips waiting for ffmpeg
        self.event_client = None
        self.chat = None
        self.chat_heat = self.loud_heat = self.gate = None
        self.pending = None              # (save_at, reason, manual)
        self.waiting_save = None         # (reason, asked_at)
        self.made = []                   # (time text, reason, path)
        self.mic_db = -100.0
        self.mic_seen = 0.0
        self.scan_stop = None
        self.retry_at = 0.0
        self.chat_state = "off"
        self.tiktok = None
        self.tiktok_state = "off"
        self.action_heat = None
        self.game_db = -100.0
        self.streaming = None            # OBS stream state as last seen (None = unknown)
        self.stream_seconds = 0.0        # how long OBS says the stream has been live
        self.live_session = None         # this stream's recap data (chat per minute, TikTok)
        self.recap_tail = clipper.LogTail()
        self.recap_saved_at = 0.0
        self.recap_resumed_end = None
        self.waiting_scan = []           # recaps waiting for the scan of the recording: [(folder, session json)]
        self.recap_busy = False
        self.auto_started = False
        self.started_record = False
        self.stream_check_at = 0.0
        self.scan_check_at = time.monotonic() + 30
        self.scanning = False
        self.record_dir = ""
        threading.Thread(target=self.clip_worker, daemon=True).start()

        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Auto Clipper", "Catches your best moments while you stream. Nothing is ever posted: "
                                          "clips only go to your clips folder.").pack(
            fill="x", padx=32, pady=(28, 14))
        if clipper is None:
            card = make_card(host)
            card.pack(fill="x", padx=32, pady=8)
            make_label(card, "foxden_clipper.py is missing. Put it in the same folder as this app, then restart.",
                       color=RED, wraplength=720, justify="left").pack(anchor="w", padx=20, pady=14)
            return

        # -- status + big buttons: the one card you need while streaming
        c0 = make_card(host)
        c0.pack(fill="x", padx=32, pady=8)
        head = ctk.CTkFrame(c0, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(18, 0))
        self.state_dot = make_label(head, "\u25cf", size=20, color=MUTED)
        self.state_dot.pack(side="left", padx=(0, 8))
        self.state_lbl = make_label(head, "Auto clipping is off", size=20, bold=True)
        self.state_lbl.pack(side="left")
        self.mic_lbl = make_label(head, "", size=12, color=MUTED)
        self.mic_lbl.pack(side="right")
        self.status_lbl = make_label(c0, "", size=12, color=MUTED, justify="left", wraplength=760)
        self.status_lbl.pack(anchor="w", padx=20, pady=(6, 10))
        row = ctk.CTkFrame(c0, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 20))
        self.start_btn = make_button(row, "Start auto clipping", self.toggle, kind="primary", width=210, height=46)
        self.start_btn.pack(side="left")
        make_button(row, "\u2702  Clip that!", self.clip_now, kind="purple", width=150, height=46).pack(side="left", padx=10)
        make_button(row, "Open clips folder", self.open_folder, width=170, height=46).pack(side="left")

        # -- fully automatic
        ca = make_card(host)
        ca.pack(fill="x", padx=32, pady=8)
        make_label(ca, "Hands-free mode", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        make_label(ca, "Leave the app open. Closing the window only minimizes it.", size=12,
                   color=MUTED).pack(anchor="w", padx=20, pady=(0, 8))
        self.auto_start_var = tk.BooleanVar(value=s["auto_start"])
        self.auto_record_var = tk.BooleanVar(value=s["auto_record"])
        self.auto_scan_var = tk.BooleanVar(value=s["auto_scan"])
        for text, var in (("Start clipping when I go live, stop when the stream ends", self.auto_start_var),
                          ("Record the stream too (needed for long videos and the after-stream scan)",
                           self.auto_record_var),
                          ("Scan new recordings for highlights after the stream", self.auto_scan_var)):
            ctk.CTkSwitch(ca, text=text, variable=var, command=self.save, progress_color=ACCENT,
                          text_color=TEXT).pack(anchor="w", padx=20, pady=4)
        make_button(ca, "Scan new recordings now", self.scan_new_now, width=210).pack(anchor="w", padx=20, pady=(10, 20))

        # -- triggers
        c1 = make_card(host)
        c1.pack(fill="x", padx=32, pady=8)
        make_label(c1, "What makes a clip", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        make_label(c1, "Your OBS 'Save Replay' hotkey or Stream Deck button always works too.", size=12,
                   color=MUTED).pack(anchor="w", padx=20, pady=(0, 8))
        self.chat_var = tk.BooleanVar(value=s["enabled_chat"])
        self.audio_var = tk.BooleanVar(value=s["enabled_audio"])
        self.cmd_var = tk.BooleanVar(value=s["chat_command"])
        self.action_var = tk.BooleanVar(value=s["enabled_action"])
        self.kills_var = tk.BooleanVar(value=s["enabled_kills"])
        self.screen_var = tk.BooleanVar(value=s["watch_screen"])
        self.tiktok_var = tk.BooleanVar(value=s.get("tiktok_moments", True))
        for text, var in (("I get a kill or a hit ('Target destroyed' on screen, players and AI)", self.kills_var),
                          ("Skip clips while I'm in menus, the hangar, spectating or the respawn map",
                           self.screen_var),
                          ("Chat gets hyped or starts laughing", self.chat_var),
                          ("I get loud on the mic (yelling, laughing, close calls)", self.audio_var),
                          ("Big fights in the game (several explosions close together)", self.action_var),
                          ("A viewer types !clip in chat", self.cmd_var),
                          ("TikTok LIVE: a big gift, a wave of follows, or TikTok chat gets hyped", self.tiktok_var)):
            ctk.CTkCheckBox(c1, text=text, variable=var, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                            text_color=TEXT, command=self.save).pack(anchor="w", padx=20, pady=4)
        ctk.CTkFrame(c1, fg_color="transparent", height=8).pack()
        _b, tune = make_more(c1, "Fine-tune what it listens to")
        g = ctk.CTkFrame(tune, fg_color="transparent")
        g.pack(fill="x", padx=12, pady=(0, 16))
        self.sens_var = tk.StringVar(value=s["sensitivity"])
        self.mic_var = tk.StringVar(value=s["mic_input"] or "(first mic found)")
        make_label(g, "How easily it clips", color=MUTED, size=12).grid(row=0, column=0, sticky="w", pady=4)
        make_combo(g, self.sens_var, list(clipper.SENSITIVITY), width=160).grid(row=0, column=1, sticky="w", padx=12)
        make_label(g, "Your mic", color=MUTED, size=12).grid(row=1, column=0, sticky="w", pady=4)
        self.mic_combo = make_combo(g, self.mic_var, ["(first mic found)"], width=280)
        self.mic_combo.grid(row=1, column=1, sticky="w", padx=12)
        self.game_var = tk.StringVar(value=s["game_input"] or "(first desktop audio found)")
        make_label(g, "Game sound", color=MUTED, size=12).grid(row=2, column=0, sticky="w", pady=4)
        self.game_combo = make_combo(g, self.game_var, ["(first desktop audio found)"], width=280)
        self.game_combo.grid(row=2, column=1, sticky="w", padx=12)
        self.game_lbl = make_label(g, "", color=MUTED, size=12)
        self.game_lbl.grid(row=2, column=2, sticky="w", padx=6)
        self.gift_min_var = tk.StringVar(value=str(s.get("tiktok_gift_min", 500)))
        make_label(g, "Big TikTok gift (diamonds)", color=MUTED, size=12).grid(row=3, column=0, sticky="w", pady=4)
        gift_entry = make_entry(g, self.gift_min_var, width=80)
        gift_entry.grid(row=3, column=1, sticky="w", padx=12)
        gift_entry.bind("<FocusOut>", lambda e: self.save())
        make_label(g, "Needs the TikTok hub running on this PC (the Launcher's Stream-day mode starts it).",
                   color=MUTED, size=12).grid(row=4, column=0, columnspan=3, sticky="w", pady=(2, 4))
        self.sens_var.trace_add("write", lambda *a: self.save())
        self.mic_var.trace_add("write", lambda *a: self.save())
        self.game_var.trace_add("write", lambda *a: self.save())

        # -- old recordings
        c3 = make_card(host)
        c3.pack(fill="x", padx=32, pady=8)
        make_label(c3, "Find highlights in a recording", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        make_label(c3, "Pick a stream recording. You get vertical shorts, wide highlights and long-form pieces. "
                       "A 3-hour stream takes a few minutes.",
                   color=MUTED, size=12, wraplength=760, justify="left").pack(anchor="w", padx=20)
        r3 = ctk.CTkFrame(c3, fg_color="transparent")
        r3.pack(fill="x", padx=20, pady=(10, 4))
        self.rec_var = tk.StringVar(value="")
        self.count_var = tk.StringVar(value=str(s["scan_count"]))
        make_entry(r3, self.rec_var, width=400, placeholder="D:\\Videos\\2026-12-01 20-00-00.mkv").pack(side="left")
        make_button(r3, "Browse", self.pick_recording, width=90).pack(side="left", padx=8)
        make_label(r3, "How many", color=MUTED, size=12).pack(side="left", padx=(6, 6))
        make_entry(r3, self.count_var, width=50).pack(side="left")
        self.scan_btn = make_button(r3, "Find highlights", self.scan, kind="primary", width=150)
        self.scan_btn.pack(side="left", padx=10)
        self.scan_bar = ctk.CTkProgressBar(c3, progress_color=ACCENT, fg_color=CARD2, height=8, width=560)
        self.scan_bar.set(0)
        self.scan_bar.pack(anchor="w", padx=20, pady=(8, 4))
        self.scan_lbl = make_label(c3, "", color=MUTED, size=12, wraplength=760, justify="left")
        self.scan_lbl.pack(anchor="w", padx=20, pady=(0, 18))

        # -- clips made
        c4 = make_card(host)
        c4.pack(fill="x", padx=32, pady=8)
        make_label(c4, "Clips made this session", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        self.list_box = ctk.CTkFrame(c4, fg_color="transparent")
        self.list_box.pack(fill="x", padx=20, pady=(0, 18))

        # -- clip shape, facecam, timing, folder: set once, then forget, so it's folded away
        c2 = make_card(host)
        c2.pack(fill="x", padx=32, pady=(8, 28))
        make_label(c2, "Clip settings", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        make_label(c2, "Shape, facecam, clip length and where clips are saved. Set once and forget.", size=12,
                   color=MUTED).pack(anchor="w", padx=20, pady=(0, 8))
        _b, more = make_more(c2, "Show clip settings")
        make_label(more, "Vertical shape (1080 x 1920)", size=14, bold=True, color=LAVENDER).pack(anchor="w", padx=12, pady=(0, 4))
        self.layout_var = tk.StringVar(value=s["layout"])
        for name, hint in clipper.LAYOUTS.items():
            ctk.CTkRadioButton(more, text="{}: {}".format(name, hint), variable=self.layout_var, value=name,
                               fg_color=ACCENT, text_color=TEXT, command=self.save).pack(anchor="w", padx=12, pady=4)
        make_label(more, "Facecam box (percent of the screen)", size=14, bold=True,
                   color=LAVENDER).pack(anchor="w", padx=12, pady=(14, 4))
        cam2 = ctk.CTkFrame(more, fg_color="transparent")
        cam2.pack(fill="x", padx=12, pady=(0, 6))
        self.cam_src_var = tk.StringVar(value="")
        self.cam_combo = make_combo(cam2, self.cam_src_var, [""], width=240)
        self.cam_combo.pack(side="left")
        make_button(cam2, "Read it from OBS", self.read_cam, width=160).pack(side="left", padx=10)
        make_label(cam2, "pick your camera, then click", color=MUTED, size=12).pack(side="left")
        cam = ctk.CTkFrame(more, fg_color="transparent")
        cam.pack(fill="x", padx=12, pady=(0, 2))
        self.cam_vars = []
        for label, value in zip(("Left", "Top", "Width", "Height"), s["cam_rect"]):
            var = tk.StringVar(value=str(round(float(value) * 100, 1)))
            self.cam_vars.append(var)
            make_label(cam, label, color=MUTED, size=12).pack(side="left", padx=(0, 6))
            make_entry(cam, var, width=60).pack(side="left", padx=(0, 14))
        make_label(more, "Clip length", size=14, bold=True, color=LAVENDER).pack(anchor="w", padx=12, pady=(14, 4))
        t = ctk.CTkFrame(more, fg_color="transparent")
        t.pack(fill="x", padx=12, pady=(0, 2))
        self.before_var = tk.StringVar(value=str(s["seconds_before"]))
        self.after_var = tk.StringVar(value=str(s["seconds_after"]))
        self.cool_var = tk.StringVar(value=str(s["cooldown"]))
        for label, var in (("Seconds before", self.before_var), ("Seconds after", self.after_var),
                           ("Gap between clips", self.cool_var)):
            make_label(t, label, color=MUTED, size=12).pack(side="left", padx=(0, 6))
            make_entry(t, var, width=56).pack(side="left", padx=(0, 18))
        make_label(more, "Clips folder", size=14, bold=True, color=LAVENDER).pack(anchor="w", padx=12, pady=(14, 4))
        f = ctk.CTkFrame(more, fg_color="transparent")
        f.pack(fill="x", padx=12, pady=(0, 18))
        self.out_var = tk.StringVar(value=s["out_dir"] or clipper.default_out_dir())
        make_entry(f, self.out_var, width=420).pack(side="left")
        make_button(f, "Browse", self.pick_folder, width=90).pack(side="left", padx=8)
        make_button(f, "Save", self.save_clicked, kind="primary", width=80).pack(side="left")
        self.draw_list()
        self.update_status()
        self.after(200, self.poll)

    # -- settings ---------------------------------------------------------------

    def _num(self, var, default, lo, hi):
        try:
            return max(lo, min(hi, float(var.get())))
        except (ValueError, tk.TclError):
            return default

    def collect(self):
        s = self.s
        s["enabled_chat"], s["enabled_audio"], s["chat_command"] = (
            bool(self.chat_var.get()), bool(self.audio_var.get()), bool(self.cmd_var.get()))
        s["sensitivity"] = self.sens_var.get() if self.sens_var.get() in clipper.SENSITIVITY else "Medium"
        mic = self.mic_var.get()
        s["mic_input"] = "" if mic.startswith("(") else mic
        s["layout"] = self.layout_var.get()
        s["cam_rect"] = [self._num(v, d * 100, 0, 100) / 100.0
                         for v, d in zip(self.cam_vars, clipper.CLIPPER_DEFAULTS["cam_rect"])]
        s["seconds_before"] = int(self._num(self.before_var, 30, 3, 120))
        s["seconds_after"] = int(self._num(self.after_var, 15, 0, 60))
        s["cooldown"] = int(self._num(self.cool_var, 45, 5, 3600))
        s["scan_count"] = int(self._num(self.count_var, 8, 1, 40))
        s["enabled_action"] = bool(self.action_var.get())
        s["enabled_kills"] = bool(self.kills_var.get())
        s["watch_screen"] = bool(self.screen_var.get())
        tiktok_was = s.get("tiktok_moments", True)
        s["tiktok_moments"] = bool(self.tiktok_var.get())
        s["tiktok_gift_min"] = int(self._num(self.gift_min_var, 500, 1, 1000000))
        if self.running and s["tiktok_moments"] != tiktok_was:
            self.start_tiktok()
        game = self.game_var.get()
        s["game_input"] = "" if game.startswith("(") else game
        s["auto_start"], s["auto_record"], s["auto_scan"] = (
            bool(self.auto_start_var.get()), bool(self.auto_record_var.get()), bool(self.auto_scan_var.get()))
        out = self.out_var.get().strip()
        s["out_dir"] = "" if out == clipper.default_out_dir() else out
        if self.chat_heat:
            self.chat_heat.set_sensitivity(s["sensitivity"])
            self.loud_heat.set_sensitivity(s["sensitivity"])
            self.action_heat.set_sensitivity(s["sensitivity"])
            self.gate.cooldown = s["cooldown"]
        return s

    def save(self):
        self.app.cfg["clipper"] = dict(self.collect())
        self.app.save_cfg()

    def save_clicked(self):
        self.save()
        self.app.flash("Clipper settings saved")

    def out_dir(self):
        return self.s["out_dir"] or clipper.default_out_dir()

    def ffmpeg(self):
        return clipper.find_ffmpeg(self.s.get("ffmpeg", ""), HERE)

    def refresh(self):
        if clipper is None:
            return
        session = self.app.session
        mics = [n for n, k in session.kinds.items() if k in self.MIC_KINDS] or list(session.kinds)
        self.mic_combo.configure(values=["(first mic found)"] + mics)
        games = [n for n, k in session.kinds.items() if "output_capture" in k or "game_capture" in k
                 or "application_audio" in k]
        self.game_combo.configure(values=["(first desktop audio found)"] + (games or list(session.kinds)))
        others = [n for n, k in session.kinds.items() if k not in self.MIC_KINDS and "output_capture" not in k]
        self.cam_combo.configure(values=others or [""])
        if not self.cam_src_var.get():
            cams = [n for n, k in session.kinds.items() if k in ("dshow_input", "av_capture_input", "v4l2_input")]
            if cams:
                self.cam_src_var.set(cams[0])
        self.update_status()

    def update_status(self):
        lines = []
        ff = self.ffmpeg()
        if not ff:
            lines.append("ffmpeg is not installed, so clips can't be cut yet. It's free: open PowerShell and run  "
                         "winget install Gyan.FFmpeg  then restart this app.")
        if not self.app.session.connected:
            lines.append("Connect to OBS (top right) to clip live. Finding highlights in a recording works without OBS.")
        if self.running:
            parts = ["Auto clipping is ON."]
            if self.s["enabled_chat"] or self.s["chat_command"]:
                parts.append("Chat: {}.".format(self.chat_state))
            if self.s.get("tiktok_moments", True):
                parts.append("TikTok: {}.".format(self.tiktok_state))
            if self.s["enabled_audio"]:
                parts.append("Mic: {}.".format(self.mic_name() or "no mic found in OBS"))
            if self.s["enabled_action"]:
                parts.append("Game sound: {}.".format(self.game_name_input() or "no desktop audio found in OBS"))
            if self.event_client is None:
                parts.append("Waiting for OBS events...")
            lines.append(" ".join(parts))
        elif self.scanning:
            lines.append("Scanning a recording for highlights (see below). Clips go to: " + self.out_dir())
        elif not lines:
            if self.s["auto_start"]:
                lines.append("Ready. Auto clipping starts by itself when you go live. Clips go to: " + self.out_dir())
            else:
                lines.append("Ready. Click Start auto clipping when you go live. Clips go to: " + self.out_dir())
        self.status_lbl.configure(text="\n".join(lines), text_color=AMBER if not ff else MUTED)
        if self.running:
            state, color = "Auto clipping is on", GREEN
        elif self.scanning:
            state, color = "Scanning a recording", PURPLE
        elif not ff:
            state, color = "Needs ffmpeg", AMBER
        else:
            state, color = "Auto clipping is off", MUTED
        self.state_lbl.configure(text=state)
        self.state_dot.configure(text_color=color)
        self.start_btn.configure(text="Stop auto clipping" if self.running else "Start auto clipping")

    def game_name_input(self):
        name = self.s["game_input"]
        kinds = self.app.session.kinds
        if name:
            return name
        for n, k in kinds.items():
            if "output_capture" in k:
                return n
        return "Desktop Audio" if "Desktop Audio" in kinds else ""

    def mic_name(self):
        name = self.s["mic_input"]
        kinds = self.app.session.kinds
        if name:
            return name
        for n, k in kinds.items():
            if k in self.MIC_KINDS:
                return n
        return "Mic/Aux" if "Mic/Aux" in kinds else ""

    # -- start / stop -----------------------------------------------------------

    def toggle(self):
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self, quiet=False):
        self.save()
        session = self.app.session
        if not session.connected:
            if not quiet:
                messagebox.showinfo("Connect first", "Connect to OBS first (password box, top right).")
            return
        if not self.ffmpeg():
            if quiet:
                self.app.flash("Auto Clipper can't start: install ffmpeg (winget install Gyan.FFmpeg)", RED, 15000)
            else:
                messagebox.showinfo("ffmpeg needed", "ffmpeg (free) cuts the clips.\n\nOpen PowerShell and run:\n"
                                    "winget install Gyan.FFmpeg\n\nThen close and reopen the Auto Clipper.")
            return
        if not self.ensure_replay_buffer(quiet):
            return
        s = self.s
        self.chat_heat = clipper.ChatHeat(s["sensitivity"])
        self.loud_heat = clipper.LoudnessHeat(s["sensitivity"])
        self.action_heat = clipper.ActionHeat(s["sensitivity"])
        self.gate = clipper.ClipGate(s["cooldown"], s["max_per_hour"])
        self.pending = self.waiting_save = None
        self.chat_state = "off"
        self.tiktok = None
        self.tiktok_state = "off"
        if s["enabled_chat"] or s["chat_command"]:
            channel = str(self.app.cfg["settings"].get("twitch_name", "")).strip()
            if channel:
                self.chat_state = "connecting to #" + channel.lstrip("#").lower()
                self.chat = clipper.ChatListener(
                    channel, lambda u, t: self.events.put(("chat", time.monotonic(), u, t)),
                    lambda st: self.events.put(("chat_status", st)))
                self.chat.start()
            else:
                self.chat_state = "off (type your Twitch name in Settings)"
        self.start_tiktok()
        self.running = True
        self.screen_log = []
        self.kill_on = False
        self.kill_wait = None
        self.feed_log = []
        self.kill_before = []
        self.last_player_kill = -1e9
        if (s["watch_screen"] or s["enabled_kills"]) and session.password is not None:
            o = self.app.cfg["obs"]
            self.screen = clipper.ScreenWatcher(o["host"], o["port"], session.password,
                                                lambda t, st, pct, pl: self.events.put(("screen", t, st, pct, pl)))
            self.screen.start()
        self.connect_events()
        self.update_status()
        self.app.flash("Auto clipping is on")

    def ensure_replay_buffer(self, quiet=False):
        client = self.app.session.client
        try:
            if client.get_replay_buffer_status().output_active:
                return True
            client.start_replay_buffer()
            return True
        except Exception as exc:
            if quiet:
                self.app.flash("Auto Clipper can't start: turn on the Replay Buffer in OBS (Settings > Output)",
                               RED, 15000)
                return False
            messagebox.showinfo(
                "Turn on the OBS Replay Buffer",
                "OBS's Replay Buffer is off, and it keeps the last minute of your stream so it can be clipped.\n\n"
                "In OBS: Settings > Output > Replay Buffer > tick Enable Replay Buffer, set Maximum Replay "
                "Time to 60 seconds, click OK. Then click Start auto clipping again.\n\n(OBS said: {})".format(exc))
            return False

    def connect_events(self):
        """Second OBS connection that only listens: replay saved + mic levels. Runs in its own thread."""
        o = self.app.cfg["obs"]
        password = self.app.session.password
        meters = self.s["enabled_audio"] or self.s["enabled_action"]
        subs = obs.Subs.OUTPUTS | (obs.Subs.INPUTVOLUMEMETERS if meters else 0)
        self.retry_at = time.monotonic() + 8

        def work():
            try:
                ec = obs.EventClient(host=o["host"], port=int(o["port"]), password=password, timeout=5, subs=subs)
            except Exception as exc:
                self.events.put(("ec_failed", str(exc)))
                return

            def on_replay_buffer_saved(data):
                self.events.put(("saved", getattr(data, "saved_replay_path", "")))

            def on_input_volume_meters(data):
                self.events.put(("meters", time.monotonic(), getattr(data, "inputs", [])))
            ec.callback.register([on_replay_buffer_saved, on_input_volume_meters])
            self.events.put(("ec", ec))
        threading.Thread(target=work, daemon=True).start()

    def start_tiktok(self):
        """TikTok LIVE moments come from the FoxDen TikTok hub (read-only), when it's running on this PC."""
        if self.tiktok is not None:
            self.tiktok.stop()
            self.tiktok = None
        self.tiktok_state = "off"
        if not self.s.get("tiktok_moments", True):
            return
        self.tiktok_state = "looking for the TikTok hub"
        self.tiktok = clipper.TikTokHubClient(
            self.s.get("tiktok_hub") or clipper.CLIPPER_DEFAULTS["tiktok_hub"],
            lambda ev: self.events.put(("tiktok", time.monotonic(), ev)),
            lambda st: self.events.put(("tiktok_status", st)))
        self.tiktok.start()

    def on_tiktok(self, t, ev):
        if not self.running or not self.s.get("tiktok_moments", True):
            return
        if ev.get("type") == "chat" and self.s["enabled_chat"] and self.chat_heat is not None:
            self.chat_heat.add(t, str(ev.get("user") or "viewer"), str(ev.get("text") or ""))
            return
        reason = clipper.tiktok_moment(ev, self.s.get("tiktok_gift_min", 500))
        if reason:
            self.trigger(reason, 3)

    def stop(self):
        self.running = False
        if self.chat is not None:
            self.chat.stop()
            self.chat = None
        if self.tiktok is not None:
            self.tiktok.stop()
            self.tiktok = None
            self.tiktok_state = "off"
        if getattr(self, "screen", None) is not None:
            self.screen.stop()
            self.screen = None
        ec, self.event_client = self.event_client, None
        if ec is not None:
            threading.Thread(target=lambda: self._close(ec), daemon=True).start()
        self.pending = None
        self.update_status()
        self.app.flash("Auto clipping is off", MUTED)

    @staticmethod
    def _close(ec):
        try:
            ec.base_client.ws.close()
        except Exception:
            pass

    # -- triggers ---------------------------------------------------------------

    def clip_now(self):
        if not self.app.session.connected:
            messagebox.showinfo("Connect first", "Connect to OBS first (password box, top right).")
            return
        if not self.running and not self.ensure_replay_buffer():
            return
        self.trigger("manual", 0, manual=True)

    def log_moment(self, reason):
        """Every moment spotted live is remembered, so the scan of the recording afterwards uses it too."""
        try:
            folder = self.out_dir()
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "live_moments.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"wall": time.time(), "kind": reason}) + "\n")
        except Exception:
            pass

    def in_menus(self, now, span=8.0):
        """True when every look at the screen in the last few seconds showed a War Thunder menu."""
        recent = [st for t, st in getattr(self, "screen_log", []) if now - t <= span]
        return bool(recent) and all(st == "menu" for st in recent)

    def on_screen(self, t, state, pct, lines=()):
        if state == "unsupported":
            self.app.flash("This OBS can't take screenshots, so menu and kill checks are off.", AMBER, 10000)
            return
        log = self.screen_log
        log.append((t, state))
        del log[:-40]
        feed = self.feed_log
        killing = state == "game" and pct >= clipper.KILL_TEXT_PCT
        if killing and not self.kill_on:
            # kill text popped up: was it on a player? A new feed line with a player name says so. A line
            # already on screen is an older kill, unless that was a player kill moments ago (a streak)
            self.kill_wait = t
            self.kill_before = [ln for ft, fl in feed if 0.5 <= t - ft <= 3.0 for ln in fl]
        lines = list(lines or [])
        feed.append((t, lines))
        # a player kill = a new feed line where you killed someone with a 'name (vehicle)' wide victim
        player = any(x1 - x0 >= clipper.FEED_VICTIM_MIN and not any(
            abs(x0 - a) <= 6 and abs(x1 - b) <= 6 for _, a, b in self.kill_before) for _, x0, x1 in lines)
        del feed[:-10]
        self.kill_on = killing
        # only kills on players count (Zeddo: no AAA, howitzers or other AI targets, no assists)
        if self.kill_wait is not None:
            if player and self.s["enabled_kills"]:
                self.kill_wait = None
                self.last_player_kill = t
                self.trigger("kill", self.s["seconds_after"])
            elif t - self.kill_wait > 4.5:
                self.kill_wait = None

    def trigger(self, reason, delay, manual=False):
        now = time.monotonic()
        if (not manual and self.s["watch_screen"] and not reason.startswith("chat clip")
                and self.in_menus(now)):
            return                       # hangar, respawn map, spectating: not a moment worth a clip
        self.log_moment(reason)
        if self.pending is not None:
            return                       # a save is already on its way and will include this moment
        if self.gate is None:
            self.gate = clipper.ClipGate(self.s["cooldown"], self.s["max_per_hour"])
        if not self.gate.allow(now, manual):
            return
        self.pending = (now + delay, reason, manual, now)
        self.app.flash("Clipping: {} (saving in {}s)".format(reason, int(delay)) if delay else "Clipping...", ACCENT)

    def poll(self):
        try:
            self._poll()
        except Exception:
            traceback.print_exc()        # one bad event must never stop the clipper
        self.after(200, self.poll)

    def _poll(self):
        now = time.monotonic()
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "ec":
                if self.running:
                    self.event_client = ev[1]
                else:
                    self._close(ev[1])
                self.update_status()
            elif kind == "ec_failed":
                self.event_client = None
            elif kind == "recap":
                self.recap_ready(ev[1])
            elif kind == "recap_scan":
                self.recap_scan_done(ev[1], ev[2])
            elif kind == "chat_status" and self.running:
                channel = self.chat.channel if self.chat else ""
                self.chat_state = ("listening to #" + channel) if ev[1] == "listening" else "reconnecting to chat"
                self.update_status()
            elif kind == "chat":
                _, t, user, text = ev
                if self.live_session is not None:
                    self.live_session.add_chat(time.time(), user, text)
                if not self.running:
                    continue
                if self.s["chat_command"] and text.strip().lower().startswith("!clip"):
                    self.trigger("chat clip by " + user, 3)
                elif self.s["enabled_chat"]:
                    self.chat_heat.add(t, user, text)
            elif kind == "tiktok":
                self.on_tiktok(ev[1], ev[2])
            elif kind == "tiktok_status" and self.running:
                self.tiktok_state = {"connected": "connected", "waiting": "hub not running"}.get(ev[1], ev[1])
                self.update_status()
            elif kind == "meters" and self.running:
                self.on_meters(ev[1], ev[2])
            elif kind == "screen" and self.running:
                self.on_screen(ev[1], ev[2], ev[3], ev[4])
            elif kind == "saved":
                self.on_saved(ev[1])
            elif kind == "done":
                self.made.insert(0, (time.strftime("%H:%M:%S"), ev[1], ev[2]))
                self.draw_list()
                self.app.flash("Clip saved: " + os.path.basename(ev[2]), GREEN, 8000)
            elif kind == "failed":
                self.app.flash("Clip failed: " + ev[1][:120], RED, 12000)
            elif kind == "scan":
                self.on_scan_event(ev[1:])
            elif kind == "scanned":
                self.mark_scanned(ev[1])

        self.watch_stream(now)
        if not self.running:
            return
        if self.s["enabled_chat"] and self.chat_heat is not None:
            reason = self.chat_heat.check(now)
            if reason:
                self.trigger(reason, 3)
        if self.pending and now >= self.pending[0]:
            _, reason, _manual, moment_at = self.pending
            self.pending = None
            if self.app.session.connected:
                try:
                    self.app.session.client.save_replay_buffer()
                    self.waiting_save = (reason, now, moment_at)
                except Exception as exc:
                    self.app.flash("OBS would not save the replay: {}".format(exc), RED, 10000)
        if self.waiting_save and now - self.waiting_save[1] > 6:
            # no 'saved' event came (event connection down): ask OBS for the file instead
            try:
                path = self.app.session.client.get_last_replay_buffer_replay().saved_replay_path
                self.on_saved(path)
            except Exception:
                self.waiting_save = None
        # the listening connection drops when OBS restarts: bring it back
        ec = self.event_client
        if (ec is None or not ec.worker.is_alive()) and now >= self.retry_at and self.app.session.connected:
            self.event_client = None
            self.connect_events()
        if self.s["enabled_audio"] and now - self.mic_seen < 2:
            self.mic_lbl.configure(text="Mic {:.0f} dB".format(self.mic_db))
        elif self.s["enabled_audio"]:
            self.mic_lbl.configure(text="")
        if self.s["enabled_action"] and now - getattr(self, "game_seen", 0) < 2:
            self.game_lbl.configure(text="{:.0f} dB".format(self.game_db))

    def watch_stream(self, now):
        """Goes live / stream ended: start or stop clipping and recording, and scan recordings when offline."""
        session = self.app.session
        if session.connected and now >= self.stream_check_at:
            self.stream_check_at = now + 3
            try:
                st = session.client.get_stream_status()
                live = bool(st.output_active)
                self.stream_seconds = float(getattr(st, "output_duration", 0) or 0) / 1000.0
            except Exception:
                live = None
            if not self.record_dir:
                try:
                    self.record_dir = session.client.get_record_directory().record_directory
                except Exception:
                    pass
            if live and self.streaming is False or live and self.streaming is None:
                self.went_live()
            elif live is False and self.streaming:
                self.stream_ended()
            elif live is False and self.live_session is not None:
                self.finish_recap(self.recap_resumed_end)    # a stream that ended while the app was closed
            if live is not None:
                self.streaming = live
            if live and self.live_session is not None:
                self.recap_tick()
        if (self.s["auto_scan"] and not self.streaming and not self.scanning and self.scan_stop is None
                and now >= self.scan_check_at):
            self.scan_check_at = now + 180
            self.scan_new(auto=True)

    def went_live(self):
        self.recap_start()
        if self.scan_stop is not None:       # never scan while live: it would take CPU from the stream
            self.scan_stop.set()
            self.auto_paused_scan = True
        if self.s["auto_record"]:
            try:
                if not self.app.session.client.get_record_status().output_active:
                    self.app.session.client.start_record()
                    self.started_record = True
            except Exception as exc:
                self.app.flash("Could not start the OBS recording: {}".format(exc), AMBER, 10000)
        if self.s["auto_start"] and not self.running:
            self.start(quiet=True)
            self.auto_started = self.running
        self.update_status()

    def stream_ended(self):
        self.finish_recap()
        if self.auto_started and self.running:
            self.stop()
        self.auto_started = False
        if self.started_record:
            try:
                self.app.session.client.stop_record()
            except Exception:
                pass
            self.started_record = False
        self.scan_check_at = time.monotonic() + 45   # give OBS time to finish writing the file
        if self.s["auto_scan"]:
            self.app.flash("Stream over: the recording will be scanned for highlights in about a minute", ACCENT, 12000)

    # -- stream recap ------------------------------------------------------------

    def recap_root(self):
        return self.out_dir()

    def recap_bt_dir(self):
        return self.s.get("bettertok_log_dir") or os.path.join(self.recap_root(), "_bettertok")

    def recap_load_state(self):
        """On start-up: carry on with a stream that was live when the app closed, and recaps still waiting."""
        root = self.recap_root()
        try:
            path = clipper.live_session_path(root)
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not data.get("end") and time.time() - float(data["start"]) < 16 * 3600:
                self.live_session = clipper.LiveSession.from_json(data)
                self.recap_resumed_end = os.path.getmtime(path)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            with open(os.path.join(clipper.recaps_dir(root), "_waiting_for_scan.json"), "r", encoding="utf-8") as f:
                self.waiting_scan = [tuple(x) for x in json.load(f)]
        except (OSError, ValueError, TypeError):
            self.waiting_scan = []

    def recap_save_state(self):
        self.recap_saved_at = time.time()
        root = self.recap_root()
        try:
            os.makedirs(clipper.recaps_dir(root), exist_ok=True)
            path = clipper.live_session_path(root)
            if self.live_session is not None:
                atomic_write_text(path, json.dumps(self.live_session.to_json()))
            elif os.path.exists(path):
                os.remove(path)
            atomic_write_text(os.path.join(clipper.recaps_dir(root), "_waiting_for_scan.json"),
                              json.dumps(self.waiting_scan))
        except Exception:
            traceback.print_exc()

    def recap_start(self):
        if not self.s.get("recap", True):
            return
        start = time.time() - (self.stream_seconds if self.stream_seconds > 0 else 0)
        if self.live_session is None or abs(self.live_session.start - start) > 180:
            self.live_session = clipper.LiveSession(start)
        self.recap_tail = clipper.LogTail()
        self.recap_save_state()

    def recap_tick(self):
        """While live: TikTok chat from the BetterTok log gets its time here, and the session is saved each minute."""
        s, now = self.live_session, time.time()
        files = clipper.tiktok_logs(self.recap_bt_dir(), s.start, now)
        newest = max(files, key=os.path.getmtime) if files else None
        for ev in self.recap_tail.poll(newest):
            s.add_tiktok(now, ev)
        if now - self.recap_saved_at >= 60:
            self.recap_save_state()

    def finish_recap(self, end=None):
        session = self.live_session
        if session is None:
            return
        self.live_session = None
        session.end = end or time.time()
        self.recap_save_state()
        root, bt = self.recap_root(), self.recap_bt_dir()

        def work():          # file reading off the window's thread; the result comes back through events
            try:
                recap = clipper.build_recap(session, root, clipper.tiktok_logs(bt, session.start, session.end))
                recap["folder"] = clipper.save_recap(root, recap)
                self.events.put(("recap", (recap, session.to_json())))
            except Exception:
                traceback.print_exc()
        threading.Thread(target=work, daemon=True).start()

    def recap_ready(self, value):
        recap, data = value
        if not recap["scan"]["done"]:
            self.waiting_scan.append((recap["folder"], data))
            self.recap_save_state()
        self.app.flash("Stream recap ready: {} player kills, {} clips".format(recap["kills"]["count"],
                                                                             len(recap["clips"])), ACCENT, 15000)
        if self.s.get("recap_popup", True):
            self.app.show_recap(recap)

    def recap_check_scans(self):
        """A scan just finished: add it to any recap that was waiting for it."""
        if not self.waiting_scan or self.recap_busy:
            return
        root, waiting = self.recap_root(), list(self.waiting_scan)
        self.recap_busy = True

        def work():
            done = []
            for folder, data in waiting:
                session = clipper.LiveSession.from_json(data)
                if time.time() - (session.end or 0) > 12 * 3600:
                    done.append((folder, None))         # gave up waiting
                    continue
                scans = clipper.scan_results(root, session.end)
                if not scans:
                    continue
                try:
                    with open(os.path.join(folder, "recap.json"), "r", encoding="utf-8") as f:
                        old = json.load(f)
                    old["scan"] = {"done": True, "running": False, "recordings": scans}
                    atomic_write_text(os.path.join(folder, "recap.json"), json.dumps(old, indent=2))
                    atomic_write_text(os.path.join(folder, "recap.md"), clipper.recap_markdown(old))
                    done.append((folder, sum(x["player_kills"] for x in scans)))
                except (OSError, ValueError, KeyError):
                    done.append((folder, None))
            self.events.put(("recap_scan", waiting, done))
        threading.Thread(target=work, daemon=True).start()

    def recap_scan_done(self, waiting, done):
        self.recap_busy = False
        gone = {f for f, _ in done}
        self.waiting_scan = [w for w in self.waiting_scan if w[0] not in gone]
        self.recap_save_state()
        for folder, kills in done:
            if kills is not None:
                self.app.flash("Recap updated with the scan: {} player kills in the recording".format(kills), ACCENT,
                               12000)
        if getattr(self.app, "current_page", "") == "Recaps":
            self.app.pages["Recaps"].refresh()

    def scan_folders(self):
        folders = [self.record_dir, self.s.get("record_dir", "")]
        if os.name == "nt":
            folders.append(os.path.join("D:\\", "Edits", "WIP"))
        return [f for f in folders if f]

    def scanned_list(self):
        try:
            with open(os.path.join(self.out_dir(), ".scanned.json"), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def mark_scanned(self, path):
        data = self.scanned_list()
        data[os.path.normcase(os.path.abspath(path))] = time.strftime("%Y-%m-%d %H:%M")
        try:
            os.makedirs(self.out_dir(), exist_ok=True)
            atomic_write_text(os.path.join(self.out_dir(), ".scanned.json"), json.dumps(data, indent=1))
        except Exception:
            pass

    def scan_new(self, auto=False):
        if not self.ffmpeg():
            return 0
        if self.record_dir and self.s.get("record_dir") != self.record_dir:
            self.s["record_dir"] = self.record_dir
        found = clipper.find_new_recordings(self.scan_folders(), self.scanned_list(), [self.out_dir()])
        if found:
            self.start_scan(found[0], auto=auto)
        return len(found)

    def scan_new_now(self):
        if self.scan_stop is not None:
            messagebox.showinfo("Busy", "A scan is already running.")
            return
        if self.streaming:
            if not messagebox.askyesno("You're live", "Scanning takes CPU while you stream. Scan anyway?"):
                return
        if not self.ffmpeg():
            messagebox.showinfo("ffmpeg needed", "Open PowerShell and run:\nwinget install Gyan.FFmpeg\n\n"
                                "Then close and reopen the Auto Clipper.")
            return
        n = self.scan_new()
        if not n:
            messagebox.showinfo("Nothing new", "No new stream recordings found (bigger than 300 MB, from the last 3 "
                                "days) in:\n\n" + "\n".join(self.scan_folders() or ["(connect to OBS first)"]))

    def on_meters(self, t, inputs):
        mic, game = self.mic_name(), self.game_name_input()
        for item in inputs or []:
            name = item.get("inputName")
            if name not in (mic, game):
                continue
            levels = item.get("inputLevelsMul") or []
            peak = max([ch[1] for ch in levels if len(ch) > 1] or [0.0])
            db = clipper.LoudnessHeat.to_db(peak)
            if name == game and self.s["enabled_action"] and self.action_heat is not None:
                self.game_db, self.game_seen = db, time.monotonic()
                if self.action_heat.add(t, db):
                    self.trigger("action burst", 8)
            if name == mic and self.s["enabled_audio"] and self.loud_heat is not None:
                self.mic_db, self.mic_seen = db, time.monotonic()
                reason = self.loud_heat.add(t, db)
                if reason:
                    if self.action_heat is not None and t - self.action_heat.last_peak <= 4:
                        reason = "close call"
                    self.trigger(reason, self.s["seconds_after"])

    def on_saved(self, path):
        if not path:
            return
        length = self.s["seconds_before"] + self.s["seconds_after"]
        if self.waiting_save:
            reason, saved_at, moment_at = self.waiting_save
            self.waiting_save = None
            back = max(0.0, saved_at - moment_at)      # the moment was this long before the end of the replay
        else:
            reason, back = "obs hotkey", 1.0
        self.jobs.put(("replay", path, reason, length, self.game_name(), dict(self.s), back))

    def game_name(self):
        scene = self.app.session.active_scene
        return scene or "stream"

    # -- ffmpeg worker ----------------------------------------------------------

    def clip_worker(self):
        while True:
            job = self.jobs.get()
            try:
                if job[0] == "replay":
                    self.cut_replay(*job[1:])
                elif job[0] == "scan":
                    self.run_scan(*job[1:])
            except Exception as exc:
                self.events.put(("failed", str(exc)))
                if job[0] == "scan":
                    self.events.put(("scan", "error", str(exc)))
                    self.events.put(("scanned", job[1]))     # don't retry a file that fails every time

    def cut_replay(self, path, reason, length, game, s, back=None):
        ff = clipper.find_ffmpeg(s.get("ffmpeg", ""), HERE)
        if not ff:
            raise RuntimeError("ffmpeg is not installed (see the Auto Clipper page).")
        for _ in range(20):                 # OBS may still be finishing the file
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                break
            time.sleep(0.5)
        time.sleep(1.0)
        size = clipper.probe(ff, path)
        day = os.path.join(s["out_dir"] or clipper.default_out_dir(), time.strftime("%Y-%m-%d") + " live")
        name = clipper.clip_name(game, reason)
        start = max(0.0, size[2] - length) if size[2] else 0.0
        if back is not None:
            try:
                start, length = clipper.live_window(ff, path, size, reason, back, length, s)
            except Exception:
                traceback.print_exc()       # fall back to the plain last-N-seconds cut
        for sub in ("shorts", "highlights"):
            os.makedirs(os.path.join(day, sub), exist_ok=True)
        dst = clipper.unique_path(os.path.join(day, "shorts"), name)
        clipper.cut_vertical(ff, path, dst, start, length, s["layout"], s["cam_rect"], size,
                             fades=s.get("fades", True))
        try:   # the same moment, horizontal and full quality, for editing
            clipper.copy_cut(ff, path, clipper.unique_path(os.path.join(day, "highlights"),
                                                           name[:-4] + os.path.splitext(path)[1]), start, length)
        except Exception:
            pass
        if not s["keep_raw"]:
            try:
                os.remove(path)
            except OSError:
                pass
        self.events.put(("done", reason, dst))

    # -- old recordings ---------------------------------------------------------

    def pick_recording(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(title="Pick a stream recording", filetypes=[
            ("Videos", "*.mp4 *.mkv *.flv *.mov *.ts"), ("All files", "*.*")])
        if path:
            self.rec_var.set(path)

    def scan(self):
        if self.scan_stop is not None:
            self.scan_stop.set()
            self.scan_check_at = time.monotonic() + 3600   # a scan stopped by hand isn't restarted right away
            return
        path = self.rec_var.get().strip().strip('"')
        if not os.path.isfile(path):
            messagebox.showinfo("Pick a recording", "Pick a stream recording file first.")
            return
        if not self.ffmpeg():
            messagebox.showinfo("ffmpeg needed", "Open PowerShell and run:\nwinget install Gyan.FFmpeg\n\n"
                                "Then close and reopen the Auto Clipper.")
            return
        self.start_scan(path)

    def start_scan(self, path, auto=False):
        self.save()
        self.scan_stop = threading.Event()
        self.scanning = True
        self.scan_btn.configure(text="Stop")
        self.scan_bar.set(0)
        self.scan_lbl.configure(text="{}Listening through {}...".format(
            "New recording found. " if auto else "", os.path.basename(path)), text_color=MUTED)
        self.update_status()
        self.jobs.put(("scan", path, dict(self.s), self.scan_stop))

    def live_moments(self, folder, start_wall, end_wall):
        out = []
        try:
            with open(os.path.join(folder, "live_moments.jsonl"), "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if start_wall <= m.get("wall", 0) <= end_wall:
                        out.append((m["wall"] - start_wall, str(m.get("kind", ""))))
        except OSError:
            pass
        return out

    def run_scan(self, path, s, stop):
        base = s["out_dir"] or clipper.default_out_dir()
        os.makedirs(base, exist_ok=True)
        lock = os.path.join(base, ".scan_" + hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode()).hexdigest()[:12]
                            + ".lock")
        try:
            if time.time() - os.path.getmtime(lock) >= 7200:
                os.remove(lock)          # left over from a crash long ago
        except OSError:
            pass
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:      # the same recording is being scanned right now: don't make duplicates
            self.events.put(("scan", "end", "{} is already being scanned.".format(os.path.basename(path))))
            self.events.put(("scanned", path))
            return
        except OSError:
            pass
        try:
            self._run_scan(path, s, stop, base)
        finally:
            try:
                os.remove(lock)
            except OSError:
                pass

    def _run_scan(self, path, s, stop, base):
        ff = clipper.find_ffmpeg(s.get("ffmpeg", ""), HERE)
        size = clipper.probe(ff, path)
        end_wall = os.path.getmtime(path)
        live = self.live_moments(base, end_wall - size[2], end_wall)
        res = clipper.scan_recording(
            ff, path, s, base, live, stop=stop,
            on_progress=lambda p: self.events.put(("scan", "progress", p)),
            on_clip=lambda kind, t, short: self.events.put(("done", "{} at {}".format(kind, clipper.mmss(t)), short)))
        if res is None:
            self.events.put(("scan", "stopped", ""))
            return
        self.events.put(("scanned", path))
        shorts, segs, folder = res
        if not shorts:
            self.events.put(("scan", "end", "No fights stood out in {}.".format(os.path.basename(path))))
        else:
            self.events.put(("scan", "end", "Made {} shorts and {} long-form pieces in {}".format(shorts, segs, folder)))

    def on_scan_event(self, ev):
        kind, value = ev
        if kind == "progress":
            self.scan_bar.set(value)
            self.scan_lbl.configure(text="Working... {}%".format(int(value * 100)), text_color=MUTED)
            return
        self.scan_stop = None
        self.scanning = False
        self.scan_btn.configure(text="Find highlights")
        self.update_status()
        if kind == "end":
            self.scan_check_at = time.monotonic() + 5     # look for the next new recording soon
            self.recap_check_scans()
        if kind == "end":
            self.scan_bar.set(1)
            self.scan_lbl.configure(text=value, text_color=GREEN)
        elif kind == "stopped":
            self.scan_lbl.configure(text="Stopped.", text_color=MUTED)
        else:
            self.scan_lbl.configure(text="Could not finish: " + value[:300], text_color=RED)

    # -- facecam box from OBS ---------------------------------------------------

    def read_cam(self):
        session = self.app.session
        name = self.cam_src_var.get().strip()
        if not session.connected or not name:
            messagebox.showinfo("Facecam", "Connect to OBS and pick your camera source in the box first.")
            return
        client, scene = session.client, session.active_scene
        try:
            video = client.get_video_settings()
            base_w, base_h = float(video.base_width), float(video.base_height)
            items = client.get_scene_item_list(scene).scene_items
            item = next((i for i in items if i.get("sourceName") == name), None)
            if item is None:
                messagebox.showinfo("Facecam", "'{}' is not in the scene on air ({}).".format(name, scene))
                return
            tr = client.get_scene_item_transform(scene, item["sceneItemId"]).scene_item_transform
            x, y, w, h = item_rect(tr)
        except Exception as exc:
            messagebox.showerror("Facecam", "Could not read it from OBS:\n{}".format(exc))
            return
        x0, y0 = max(0.0, x), max(0.0, y)
        x1, y1 = min(base_w, x + w), min(base_h, y + h)
        rect = [x0 / base_w, y0 / base_h, max(0.0, x1 - x0) / base_w, max(0.0, y1 - y0) / base_h]
        for var, value in zip(self.cam_vars, rect):
            var.set(str(round(value * 100, 1)))
        self.layout_var.set("Facecam top")
        self.save()
        self.app.flash("Facecam box read from OBS")

    def stop_all(self):
        if self.running:
            self.stop()
        if self.scan_stop is not None:
            self.scan_stop.set()

    # -- misc -------------------------------------------------------------------

    def pick_folder(self):
        from tkinter import filedialog
        path = filedialog.askdirectory(title="Where should clips go?")
        if path:
            self.out_var.set(path)
            self.save()

    def open_folder(self):
        self.open_path(self.out_dir(), make=True)

    @staticmethod
    def open_path(path, make=False):
        try:
            if make:
                os.makedirs(path, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(path)
        except Exception as exc:
            messagebox.showerror("Could not open", str(exc))

    def draw_list(self):
        for child in self.list_box.winfo_children():
            child.destroy()
        if not self.made:
            make_label(self.list_box, "No clips yet.", color=MUTED, size=12).pack(anchor="w")
            return
        for when, reason, path in self.made[:25]:
            row = ctk.CTkFrame(self.list_box, fg_color="transparent")
            row.pack(fill="x", pady=2)
            make_label(row, when, color=MUTED, size=12, width=70, anchor="w").pack(side="left")
            make_label(row, reason, size=12, width=190, anchor="w").pack(side="left")
            make_label(row, os.path.basename(path), color=MUTED, size=12, anchor="w").pack(side="left", padx=6)
            make_button(row, "Play", lambda p=path: self.open_path(p), width=60, height=26).pack(side="right")


# ===================================================================== app ====

class RecapTile(ctk.CTkFrame):
    def __init__(self, parent, label, value="-", color=TEXT):
        super().__init__(parent, fg_color=CARD2, corner_radius=14)
        self.value = make_label(self, value, size=26, bold=True, color=color)
        self.value.pack(anchor="w", padx=16, pady=(12, 0))
        make_label(self, label, size=12, color=MUTED).pack(anchor="w", padx=16, pady=(0, 12))


def recap_open(path):
    try:
        if os.name == "nt":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        messagebox.showinfo(APP_NAME, "Couldn't open {}:\n\n{}".format(path, exc))


class RecapsPage(ctk.CTkFrame):
    """Stream recaps: the list, and one recap in full. Made by the Clipper when a stream ends."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.body = ctk.CTkScrollableFrame(self, fg_color=BG)
        self.body.pack(fill="both", expand=True, padx=8, pady=8)
        self.showing = None

    def root(self):
        return self.app.pages["Auto Clipper"].out_dir()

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
        page_header(self.body, "Stream recaps", "One after every stream: kills, clips, chat peaks and TikTok. Saved "
                                                "in {} as recap.md and recap.json.".format(recaps_dir(self.root()))).pack(
            anchor="w", padx=24, pady=(18, 14))
        recaps = load_recaps(self.root())
        if not recaps:
            card = make_card(self.body)
            card.pack(fill="x", padx=24)
            make_label(card, "No recaps yet. Keep the Auto Clipper open while you stream and your first one shows "
                             "up here when the stream ends.", color=MUTED, wraplength=700, justify="left").pack(
                anchor="w", padx=18, pady=18)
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
        try:        # read it again: the scan may have added to it since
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
            RecapTile(tiles, label, str(value), color).grid(row=0, column=i, sticky="ew", padx=6)
            tiles.grid_columnconfigure(i, weight=1)
        acts = ctk.CTkFrame(b, fg_color="transparent")
        acts.pack(fill="x", padx=24, pady=(0, 12))
        make_button(acts, "Open clips folder", lambda: recap_open(self.root()), width=160).pack(side="left")
        make_button(acts, "Open recap file", lambda: recap_open(os.path.join(r["folder"], "recap.md")),
                    kind="ghost", width=150).pack(side="left", padx=10)

        def section(title):
            card = make_card(b)
            card.pack(fill="x", padx=24, pady=(0, 12))
            make_label(card, title, bold=True).pack(anchor="w", padx=18, pady=(14, 6))
            return card

        def line(card, text, color=TEXT, size=13):
            make_label(card, text, size=size, color=color, wraplength=760, justify="left").pack(anchor="w", padx=18,
                                                                                               pady=1)

        def end(card):
            ctk.CTkFrame(card, height=8, fg_color="transparent").pack()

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
        end(card)

        card = section("Clips made live ({})".format(len(r["clips"])))
        for c in r["clips"][:30]:
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=18, pady=1)
            make_label(row, "{}   {}".format(hms(c["at"]), c["reason"] or "clip"), size=13).pack(side="left")
            make_button(row, "Play", lambda p=c["path"]: recap_open(p), kind="ghost", width=70, height=28).pack(
                side="right")
        if not r["clips"]:
            line(card, "None this time.", MUTED)
        end(card)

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
            line(card, "No big chat peaks." if c["messages"] else
                 "No chat counted. Chat is read while clipping, from the Twitch name in Settings.", MUTED)
        end(card)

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
        end(card)

        s = r["scan"]
        card = section("After-stream scan")
        if s["recordings"]:
            for x in s["recordings"]:
                line(card, "{}: {} shorts, {} long pieces, {} player kills".format(
                    x["recording"], x["shorts"], x["long"], x["player_kills"]))
                if x.get("signals"):
                    line(card, ", ".join("{} ×{}".format(n, c) for n, c in
                                         sorted(x["signals"].items(), key=lambda kv: -kv[1])), MUTED, 12)
        else:
            line(card, "Waiting for the scan of the recording. This recap updates by itself when it's done.", MUTED)
        end(card)


class GalleryPage(ctk.CTkFrame):
    """Every clip, newest first: play, keep, archive. Unkept clips are archived after 30 days and go to the
    Recycle Bin 30 days after that.
    Kept light so opening it never freezes the app: the clips folder is read in the background, rows are
    drawn a few at a time, Keep / + Edit change only their own row, and thumbnails are made one by one in
    the background and only for rows still on screen."""

    SHOW = 20          # rows per page ("Show more" adds this many)
    BATCH = 4          # rows drawn per UI tick
    FRESH = 20.0       # seconds: opening the page again within this keeps the list it already has

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.thumbs = {}            # path -> PhotoImage (kept so Tk doesn't drop them)
        self.thumb_jobs = queue.Queue()
        self.filter_var = tk.StringVar(value="Top picks")
        self.folder_var = tk.StringVar(value=ALL_FOLDERS)
        self.all_items = []         # every clip, newest first (from the last background read)
        self.items = []             # what the current view shows
        self.rows = {}              # item path -> row frame
        self.limit = self.SHOW
        self.gen = 0                # bumps on every redraw: queued work for older rows is dropped
        self.loading = False
        self.loaded_at = 0.0
        self.load_root = None
        self.blank = None
        top = ctk.CTkFrame(self, fg_color=BG)
        top.pack(fill="x")
        page_header(top, "Gallery", "Every clip in one place. Keep the ones you love: the rest move to the "
                    "archive after 30 days and to the Recycle Bin 30 days after that.").pack(
            fill="x", padx=32, pady=(28, 8))
        bar = ctk.CTkFrame(top, fg_color="transparent")
        bar.pack(fill="x", padx=32, pady=(0, 6))
        ctk.CTkSegmentedButton(bar, values=["Top picks", "Clips", "Kept", "Archive"], variable=self.filter_var,
                               command=lambda _v: self.apply_view(), selected_color=PURPLE,
                               selected_hover_color=PURPLE_HOVER, unselected_color=CARD,
                               fg_color=CARD).pack(side="left")
        self.folder_menu = ctk.CTkOptionMenu(bar, values=[ALL_FOLDERS], variable=self.folder_var, width=260,
                                             command=lambda _v: self.apply_view(), fg_color=CARD,
                                             button_color=PURPLE, button_hover_color=PURPLE_HOVER,
                                             dropdown_fg_color=CARD, dynamic_resizing=False)
        self.folder_menu.pack(side="left", padx=8)
        make_button(bar, "Open folder", self.open_folder, kind="ghost", width=120).pack(side="right")
        make_button(bar, "Refresh", lambda: self.reload(force=True), kind="ghost", width=90).pack(
            side="right", padx=6)
        self.edit_btn = make_button(bar, "Make Resolve timeline", self.make_timeline, kind="primary", width=200)
        self.edit_btn.pack(side="right", padx=6)
        self.note = make_label(top, "", size=12, color=MUTED, wraplength=820, justify="left")
        self.note.pack(anchor="w", padx=34, pady=(0, 6))
        self.listing = ctk.CTkScrollableFrame(self, fg_color=BG)
        self.listing.pack(fill="both", expand=True, padx=20, pady=(0, 12))
        self.done = queue.Queue()       # finished background work, run on the window's thread by _pump
        threading.Thread(target=self._thumb_worker, daemon=True).start()
        self.after(60, self._pump)
        self.after(4000, self.auto_tidy)

    # -- data ---------------------------------------------------------------------
    def s(self):
        return self.app.pages["Auto Clipper"].s

    def root(self):
        return self.app.pages["Auto Clipper"].out_dir()

    def refresh(self):
        """Called each time the page is opened: reuse a fresh list, else read the folder in the background."""
        if self.load_root == self.root() and time.time() - self.loaded_at < self.FRESH:
            return
        self.reload()

    def reload(self, force=False):
        """Reads the clips folder in a background thread, then shows it. The page stays usable meanwhile."""
        if self.loading and not force:
            return
        self.loading = True
        root = self.root()
        if not self.all_items:
            self.note.configure(text="Reading your clips...", text_color=MUTED)

        def work():
            try:
                items, err = gallery_rank(gallery_items(root)), None
            except Exception as exc:
                items, err = [], exc
            self.done.put(lambda: self._loaded(root, items, err))
        threading.Thread(target=work, daemon=True).start()

    def _pump(self):
        """Background work hands its results to the window here (Tk must only be touched from its own thread)."""
        try:
            for _ in range(40):
                self.done.get_nowait()()
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self.after(60, self._pump)
        except Exception:
            pass

    def _loaded(self, root, items, err):
        self.loading = False
        self.loaded_at = time.time()
        self.load_root = root
        self.all_items = items
        folders = gallery_folders(items)
        self.folder_menu.configure(values=[ALL_FOLDERS] + folders)
        if self.folder_var.get() not in folders:
            self.folder_var.set(ALL_FOLDERS)
        self.apply_view()
        if err is not None:
            self.note.configure(text="Could not read the clips folder: {}".format(err), text_color=RED)

    def show_folder(self, folder, view="Clips"):
        """Opens the Gallery on one folder (for example a VOD scan): newest clips first, or its top picks."""
        self.filter_var.set(view)
        self.folder_var.set(folder)
        self.apply_view()

    def apply_view(self):
        items = gallery_view(self.all_items, self.filter_var.get(), self.folder_var.get())
        self.items = items
        self.limit = self.SHOW
        self.update_note()
        self.draw()

    def update_note(self):
        s, now = self.s(), time.time()
        soon = [i for i in self.all_items if i["archived"] and
                (days_left(i, now, s["archive_days"], s["delete_days"]) or 99) <= 7]
        if self.filter_var.get() == "Top picks":
            total = len(gallery_view(self.all_items, "Clips", self.folder_var.get()))
            text = "Your best {} of {} clips, best first. Bot kills and assists are left out.".format(
                len(self.items), total)
        else:
            text = "{} clip{} here.".format(len(self.items), "" if len(self.items) == 1 else "s")
        if not s["auto_tidy"]:
            text += " Auto tidy is off: nothing gets archived or deleted."
        elif soon:
            text += " {} archived clip{} will go to the Recycle Bin within 7 days unless you keep {}.".format(
                len(soon), "" if len(soon) == 1 else "s", "it" if len(soon) == 1 else "them")
        self.note.configure(text=text, text_color=AMBER if soon and s["auto_tidy"] else MUTED)

    def open_folder(self):
        folder = self.folder_var.get()
        path = self.root()
        if folder not in (ALL_FOLDERS, TOP_FOLDER):
            path = os.path.join(path, *folder.split("/"))
        ClipperPage.open_path(path, make=True)

    # -- drawing ------------------------------------------------------------------
    def draw(self):
        self.gen += 1
        self.rows = {}
        for w in self.listing.winfo_children():
            w.destroy()
        try:
            self.listing._parent_canvas.yview_moveto(0)
        except Exception:
            pass
        if not self.items:
            make_label(self.listing, {"Kept": "No kept clips yet. Press Keep on a clip to save it for good.",
                                      "Archive": "The archive is empty.",
                                      "Top picks": "No picks yet. Once the clipper scans a stream, its best "
                                                   "moments show up here, best first."}.get(self.filter_var.get(),
                       "No clips yet. They show up here as soon as the clipper makes them."),
                       color=MUTED).pack(anchor="w", padx=14, pady=20)
            return
        self._draw_from(0, self.gen)

    def _draw_from(self, start, gen):
        """Draws a few rows, then lets the app breathe before the next few."""
        if gen != self.gen:
            return
        s, now = self.s(), time.time()
        stop = min(self.limit, len(self.items), start + self.BATCH)
        for it in self.items[start:stop]:
            self.draw_row(it, s, now, gen)
        if stop < min(self.limit, len(self.items)):
            self.after(15, lambda: self._draw_from(stop, gen))
        elif len(self.items) > self.limit:
            self.more_btn = make_button(self.listing, "Show more ({} more)".format(len(self.items) - self.limit),
                                        self.show_more, kind="ghost")
            self.more_btn.pack(pady=10)

    def show_more(self):
        start = self.limit
        self.limit += self.SHOW
        try:
            self.more_btn.destroy()
        except Exception:
            pass
        self._draw_from(start, self.gen)

    def draw_row(self, it, s, now, gen):
        row = make_card(self.listing)
        row.pack(fill="x", padx=12, pady=4)
        self.rows[it["path"]] = row
        self.fill_row(row, it, s, now, gen)

    def fill_row(self, row, it, s, now, gen):
        if self.blank is None:
            self.blank = tk.PhotoImage(width=96, height=96)     # an empty square until the picture is made
        thumb = tk.Label(row, bg=CARD2, width=96, height=96, bd=0,
                         image=self.thumbs.get(it["path"]) or self.blank)
        thumb.pack(side="left", padx=10, pady=10)
        if it["path"] not in self.thumbs:
            self.thumb_jobs.put((gen, it, thumb))
        # plain Tk labels for the text: far cheaper to draw than rounded widgets, same look on a card
        mid = tk.Frame(row, bg=CARD)
        mid.pack(side="left", fill="both", expand=True, pady=8)
        name = os.path.basename(it["rel"])
        if self.filter_var.get() == "Top picks" and it.get("rank"):
            tk.Label(mid, text="#{}  ·  {}".format(it["rank"], it.get("why") or ""), bg=CARD, fg=ACCENT, anchor="w",
                     font=ui_font(14, True)).pack(anchor="w")
        tk.Label(mid, text=name if len(name) <= 70 else name[:67] + "...", bg=CARD, fg=TEXT, anchor="w",
                 font=ui_font(16, True)).pack(anchor="w")
        folder = os.path.dirname(it["key"]) or TOP_FOLDER
        info = "{}  ·  {}  ·  {:.0f} MB".format(time.strftime("%b %d, %I:%M %p", time.localtime(it["mtime"])),
                                                 folder, it["size"] / 1e6)
        tk.Label(mid, text=info, bg=CARD, fg=MUTED, anchor="w", font=ui_font(13)).pack(anchor="w", pady=(2, 0))
        left = days_left(it, now, s["archive_days"], s["delete_days"])
        if it["kept"]:
            status, color = "★ Kept for good", ACCENT
        elif not s["auto_tidy"]:
            status, color = "Auto tidy off", MUTED
        elif it["archived"]:
            status = "Goes to the Recycle Bin in {} day{}".format(int(left + 0.99), "" if int(left + 0.99) == 1 else "s")
            color = RED if left <= 7 else AMBER
        else:
            status = "Moves to the archive in {} day{}".format(int(left + 0.99), "" if int(left + 0.99) == 1 else "s")
            color = MUTED
        tk.Label(mid, text=status, bg=CARD, fg=color, anchor="w", font=ui_font(13)).pack(anchor="w", pady=(2, 0))
        btns = tk.Frame(row, bg=CARD)
        btns.pack(side="right", padx=10)
        make_button(btns, "▶ Play", lambda p=it["path"]: ClipperPage.open_path(p), width=84,
                    height=32).pack(side="left", padx=3)
        make_button(btns, "★ Kept" if it["kept"] else "☆ Keep", lambda i=it: self.toggle_keep(i),
                    kind="primary" if it["kept"] else "secondary", width=90, height=32).pack(side="left", padx=3)
        make_button(btns, "✓ In edit" if it["edit"] else "+ Edit", lambda i=it: self.toggle_edit(i),
                    kind="primary" if it["edit"] else "ghost", width=90, height=32).pack(side="left", padx=3)
        if it["archived"]:
            make_button(btns, "Restore", lambda i=it: self.restore(i), kind="ghost", width=84,
                        height=32).pack(side="left", padx=3)
        make_button(btns, "Delete", lambda i=it: self.delete(i), kind="ghost", width=72,
                    height=32).pack(side="left", padx=3)

    def redraw_row(self, it):
        """Re-draws one row in place (after Keep / + Edit), without touching the rest of the list."""
        row = self.rows.get(it["path"])
        if row is None or not row.winfo_exists():
            return
        for w in row.winfo_children():
            w.destroy()
        self.fill_row(row, it, self.s(), time.time(), self.gen)

    def _thumb_worker(self):
        while True:
            gen, it, label = self.thumb_jobs.get()
            if gen != self.gen:
                continue                   # that row is gone (new view): skip it
            try:
                ff = self.app.pages["Auto Clipper"].ffmpeg()
                dst = thumb_path(self.root(), it)
                if not os.path.isfile(dst) and ff:
                    make_thumb(ff, it["path"], dst)
                if os.path.isfile(dst):
                    self.done.put(lambda i=it, l=label, d=dst: self._set_thumb(i, l, d))
            except Exception:
                pass

    def _set_thumb(self, it, label, path):
        try:
            img = self.thumbs.get(it["path"]) or tk.PhotoImage(file=path)
            self.thumbs[it["path"]] = img
            if label.winfo_exists():
                label.configure(image=img, width=96, height=96)
        except Exception:
            pass

    # -- actions --------------------------------------------------------------------
    def toggle_keep(self, it):
        try:
            gallery_set(self.root(), it, kept=not it["kept"])
            it["kept"] = not it["kept"]
        except Exception as exc:
            messagebox.showerror("Could not save", str(exc))
            return
        if self.filter_var.get() == "Kept" and not it["kept"]:
            self.apply_view()
        else:
            self.redraw_row(it)
            self.update_note()

    def toggle_edit(self, it):
        try:
            gallery_set(self.root(), it, edit=not it["edit"])
            it["edit"] = not it["edit"]
        except Exception as exc:
            messagebox.showerror("Could not save", str(exc))
            return
        self.redraw_row(it)

    def delete(self, it):
        if not messagebox.askyesno("Delete clip?", "Send {} to the Recycle Bin?\n\nYou can still restore it from "
                                   "the Recycle Bin.".format(os.path.basename(it["rel"]))):
            return
        try:
            gallery_delete(self.root(), it)
            self.app.flash("Sent to the Recycle Bin: " + os.path.basename(it["rel"]))
        except Exception as exc:
            messagebox.showerror("Could not delete", str(exc))
            return
        self.all_items = [i for i in self.all_items if i["path"] != it["path"]]
        self.items = [i for i in self.items if i["path"] != it["path"]]
        row = self.rows.pop(it["path"], None)
        if row is not None:
            row.destroy()
        self.update_note()

    def make_timeline(self):
        """Hands the clips marked '+ Edit' to the FoxDen Edit Builder, which writes a Resolve timeline."""
        root = self.root()
        picks = sorted([i for i in (self.all_items or gallery_items(root)) if i["edit"]], key=lambda i: i["mtime"])
        if not picks:
            messagebox.showinfo("Make Resolve timeline", "Press + Edit on the clips you want first. They go on "
                                "the timeline in the order they were recorded.")
            return
        try:
            path = write_edit_picks(root, picks)
        except Exception as exc:
            messagebox.showerror("Could not save the picks", str(exc))
            return
        builder = find_edit_builder()
        if builder and edit_builder_version(builder) < (1, 2, 0):
            self.app.flash("Saved {} picks. Your FoxDen Edit Builder is too old to use them: update it (1.2.0 or "
                           "newer), then press this again.".format(len(picks)), AMBER, 12000)
            return
        if not builder:
            self.app.flash("Saved {} picks to {}. Install FoxDen Edit Builder next to this app to build the "
                           "timeline.".format(len(picks), path), AMBER, 12000)
            return
        exe = sys.executable
        if os.name == "nt" and exe.lower().endswith("python.exe"):
            exe = exe[:-10] + "pythonw.exe"
        try:
            subprocess.Popen([exe, builder, "--auto", "--kind", "short", "--clips", root, "--picks", path],
                             cwd=os.path.dirname(builder), creationflags=NO_WINDOW)
            self.app.flash("Building a Resolve timeline from {} clips: it shows up in {}".format(
                len(picks), os.path.join(root, "_resolve")), ACCENT, 10000)
        except Exception as exc:
            messagebox.showerror("Could not start the Edit Builder", str(exc))

    def restore(self, it):
        try:
            gallery_restore(self.root(), it)
            self.app.flash("Restored " + os.path.basename(it["rel"]))
        except Exception as exc:
            messagebox.showerror("Could not restore", str(exc))
        self.reload()

    def auto_tidy(self):
        """Runs a few seconds after start and then every hour, in the background."""
        s = self.s()
        if s["auto_tidy"]:
            root = self.root()

            def work():
                try:
                    a, d, errors = gallery_tidy(root, archive_days=s["archive_days"], delete_days=s["delete_days"])
                except Exception as exc:
                    a, d, errors = 0, 0, [str(exc)]
                self.done.put(lambda: self._tidied(a, d, errors))
            threading.Thread(target=work, daemon=True).start()
        self.after(3600 * 1000, self.auto_tidy)

    def _tidied(self, archived, deleted, errors):
        if archived or deleted:
            parts = []
            if archived:
                parts.append("{} clip{} moved to the archive".format(archived, "" if archived == 1 else "s"))
            if deleted:
                parts.append("{} old archived clip{} sent to the Recycle Bin".format(deleted, "" if deleted == 1 else "s"))
            self.app.flash("Gallery: " + ", ".join(parts), MUTED, 10000)
        if errors:
            self.app.flash("Gallery tidy problem: " + errors[0][:100], AMBER, 12000)
        if getattr(self.app, "current_page", "") == "Gallery":
            self.reload()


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
        getattr(pane, "_parent_frame", pane).tkraise()   # a CTkScrollableFrame is gridded by its outer frame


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


CLIPPER_RELEASE_NOTES = [
    "New Recaps page: after every stream, a recap of player kills and streaks, clips made, Twitch chat peaks and TikTok stats",
    "The recap adds the scan of the recording by itself when it finishes",
    "Updates are one click now: the app finds them by itself, gets them ready in the background, installs and restarts on its own",
    "If you're clipping or scanning, an update waits and installs by itself as soon as that's done",
    "New Settings layout with its own section list: OBS and Twitch, About and updates",
    "A What's new sheet shows what changed, the top bar shows when an update is ready, and 'Updated' after the restart",
    "If an install is ever cut off (PC switched off), the next start puts the old version back",
]


def clipper_update_allowed(rel, target):
    return "/" not in rel and target.parent == Path(HERE).resolve() and target.suffix.lower() in (".pyw", ".py")


class ClipperSettingsPage(ctk.CTkFrame):
    """Settings with its own section list: OBS and Twitch, About and updates."""
    SECTION_UPDATES = "About and updates"

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.updater = app.updater
        self.host_var = tk.StringVar(value=str(app.cfg["obs"]["host"]))
        self.port_var = tk.StringVar(value=str(app.cfg["obs"]["port"]))
        self.twitch_var = tk.StringVar(value=app.cfg["settings"].get("twitch_name", ""))
        self.upd_auto_var = tk.BooleanVar(value=bool(app.cfg["settings"].get("auto_update_check", True)))
        self.shell = SettingsShell(self, [
            ("GENERAL", [("OBS and Twitch", self.build_general)]),
            ("APP", [(self.SECTION_UPDATES, self.build_about)]),
        ], footer=("Quit", app.quit_app))
        self.shell.pack(fill="both", expand=True)

    def build_general(self, pane):
        su_section_title(pane, "OBS")
        make_label(pane, "In OBS: Tools > WebSocket Server Settings > tick Enable. The password is typed at the top.",
                   color=MUTED, size=12).pack(anchor="w", padx=36)
        g = ctk.CTkFrame(pane, fg_color="transparent")
        g.pack(fill="x", padx=36, pady=(10, 4))
        for r, (label, var, w) in enumerate((("OBS host", self.host_var, 200), ("OBS port", self.port_var, 100))):
            make_label(g, label, color=MUTED, size=12, width=100).grid(row=r, column=0, sticky="w", pady=3)
            make_entry(g, var, width=w).grid(row=r, column=1, sticky="w", padx=10, pady=3)
        ctk.CTkFrame(pane, height=1, fg_color=BORDER).pack(fill="x", padx=36, pady=(14, 0))
        su_section_title(pane, "TWITCH")
        g2 = ctk.CTkFrame(pane, fg_color="transparent")
        g2.pack(fill="x", padx=36, pady=(0, 4))
        make_label(g2, "Twitch name", color=MUTED, size=12, width=100).grid(row=0, column=0, sticky="w", pady=3)
        make_entry(g2, self.twitch_var, width=200).grid(row=0, column=1, sticky="w", padx=10, pady=3)
        make_label(pane, "Chat hype and !clip from viewers come from this channel.", color=MUTED, size=12).pack(
            anchor="w", padx=36, pady=(4, 0))
        make_button(pane, "Save", self.save, kind="primary", width=110).pack(anchor="w", padx=36, pady=(16, 20))

    def build_about(self, pane):
        label = "Auto Clipper{} version".format(" Beta" if CHANNEL == "beta" else "")
        self.card = UpdateCard(pane, self.app, self.updater, label, CLIPPER_RELEASE_NOTES)
        self.card.pack(fill="x", padx=36)
        su_section_title(pane, "UPDATES")
        su_toggle_row(pane, "Look for updates by myself",
                      "Checks when the app opens and every few hours, then gets the update ready in the background. "
                      "It never installs without your click.", self.upd_auto_var, self.save_updates)
        make_label(pane, ("Beta channel: new features first, they may have bugs. The full release only gets them "
                          "once they've been tested." if CHANNEL == "beta" else
                          "Full release channel: updates arrive after they've been tested in the beta."),
                   color=MUTED, size=12, wraplength=680, justify="left").pack(anchor="w", padx=36, pady=(6, 4))
        fold = make_more(pane, "Advanced")[1]
        inner = ctk.CTkFrame(fold, fg_color="transparent")
        inner.pack(fill="x", padx=28)
        make_label(inner, "Installing keeps your settings and clips, checks each download against its fingerprint, "
                          "and saves the old version in backups\\v<old version> next to the app.",
                   color=MUTED, size=12, wraplength=680, justify="left").pack(anchor="w", pady=(4, 8))
        make_button(inner, "Restore previous version", self.restore_backup, width=210).pack(anchor="w", pady=(0, 6))
        self.upd_status = make_label(inner, "", color=MUTED, size=12, wraplength=680, justify="left")
        self.upd_status.pack(anchor="w", pady=(0, 10))

    def refresh(self):
        pass

    def open_updates(self):
        self.shell.open(self.SECTION_UPDATES)

    def save(self):
        cfg = self.app.cfg
        cfg["obs"]["host"] = self.host_var.get().strip() or "localhost"
        try:
            cfg["obs"]["port"] = int(self.port_var.get().strip())
        except ValueError:
            messagebox.showerror("Port", "The OBS port must be a number (usually 4455).")
            return
        cfg["settings"]["twitch_name"] = self.twitch_var.get().strip().lstrip("@#")
        if self.app.save_cfg():
            self.app.flash("Settings saved")

    def save_updates(self):
        self.app.cfg["settings"]["auto_update_check"] = bool(self.upd_auto_var.get())
        if self.app.save_cfg():
            self.app.flash("Saved update settings")

    @staticmethod
    def ver_tuple(v):
        return su_ver_tuple(v)

    def check_updates(self, silent=False):
        self.updater.check(silent=silent)

    def install_update(self):
        self.updater.install()

    def restore_backup(self):
        base = Path(HERE).resolve()
        root = base / "backups"
        versions = [d for d in root.iterdir() if d.is_dir() and d.name.startswith("v")] if root.is_dir() else []
        if not versions:
            messagebox.showinfo("Restore", "There are no backups yet. A backup is made each time you install an update.")
            return
        latest = max(versions, key=lambda d: d.stat().st_mtime)
        files = [f for f in latest.iterdir() if f.is_file() and f.suffix.lower() in (".pyw", ".py")]
        if not files:
            messagebox.showinfo("Restore", "The backup {} has no app files in it.".format(latest.name))
            return
        if not messagebox.askyesno("Restore previous version",
                                   "Put {} back? The app restarts afterwards. Your settings and clips are not "
                                   "touched.".format(latest.name)):
            return
        try:
            for f in files:
                target = base / f.name
                tmp = target.with_name(target.name + ".new")
                shutil.copy2(f, tmp)
                os.replace(tmp, target)
        except Exception as exc:
            messagebox.showerror("Restore failed", str(exc))
            return
        self.upd_status.configure(text="Restored {}. Restarting...".format(latest.name), text_color=GREEN)
        self.after(1500, self.app.restart_app)


class ClipperApp(ctk.CTk):
    def __init__(self, cfg):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.ThemeManager.theme["CTkFont"]["size"] = 14          # easier to read
        ctk.ThemeManager.theme["CTkScrollbar"]["button_color"] = [BORDER, BORDER]
        ctk.ThemeManager.theme["CTkScrollbar"]["button_hover_color"] = [PURPLE, PURPLE]
        self.cfg = cfg
        self.session = Session(cfg)
        self.flash_job = None
        self.title(APP_NAME)
        self.geometry("1100x760")
        self.minsize(960, 640)
        self.configure(fg_color=BG)
        self.password_var = tk.StringVar(value="")
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.updater = SmoothUpdater(
            self, APP_NAME, APP_VERSION, url=UPDATE_URL, user_agent="FoxDenAutoClipper/" + APP_VERSION,
            allowed=clipper_update_allowed, pending_path=UPDATE_PENDING_PATH, restart=self.restart_app,
            busy=self.busy_clipping,
            busy_text="The Auto Clipper is clipping or scanning right now. The update installs by itself "
                      "as soon as it's done.")
        self.build_topbar()
        self.build_sidebar()
        self.container = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.container.grid(row=1, column=1, sticky="nsew")
        self.container.grid_columnconfigure(0, weight=1)
        self.container.grid_rowconfigure(0, weight=1)
        self.pages = {
            "Auto Clipper": ClipperPage(self.container, self),
            "Settings": ClipperSettingsPage(self.container, self),
        }
        self.pages["Gallery"] = GalleryPage(self.container, self)
        self.pages["Recaps"] = RecapsPage(self.container, self)
        self.pages["Auto Clipper"].recap_load_state()
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        self.show_page("Auto Clipper")
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(TICK_MS, self.tick)
        self.after(5000, self.recheck_updates)
        self.updater.on_change(self.render_update_badge)
        su_after_restart(self, self.topbar, APP_VERSION, CLIPPER_RELEASE_NOTES)
        saved = cred_load(CRED_TARGET) or (cred_load("FoxDenSwitcher/OBS") if self.remember_var.get() else None)
        if self.remember_var.get() and saved is not None:
            self.password_var.set(saved)
            self.after(600, lambda: self.connect_clicked(quiet=True))

    def build_topbar(self):
        # the sidebar runs full height on the left; this bar sits over the page only
        bar = ctk.CTkFrame(self, fg_color=BG, height=64, corner_radius=0)
        bar.grid(row=0, column=1, sticky="ew")
        bar.grid_propagate(False)
        self.topbar = bar
        self.flash_label = make_label(bar, "", size=13, color=GREEN)
        self.flash_label.pack(side="left", padx=(32, 0))

        # connection: one tidy pill on the right. The password box only shows while you're not connected.
        pill = ctk.CTkFrame(bar, fg_color=CARD, corner_radius=14)
        pill.pack(side="right", padx=(0, 20), pady=10)
        self.update_badge = ctk.CTkButton(bar, text="", command=self.update_badge_clicked, height=36, corner_radius=12,
                                          fg_color=PURPLE, hover_color=PURPLE_HOVER, text_color="#ffffff",
                                          font=ctk.CTkFont(size=13, weight="bold"))
        self.status_dot = make_label(pill, "\u25cf", size=14, color=MUTED)
        self.status_dot.pack(side="left", padx=(14, 6))
        self.status_chip = ctk.CTkLabel(pill, text="OBS not connected", text_color=TEXT, anchor="w",
                                        font=ctk.CTkFont(size=13, weight="bold"))
        self.status_chip.pack(side="left", padx=(0, 12))
        self.login_box = ctk.CTkFrame(pill, fg_color="transparent")
        self.login_box.pack(side="left")
        self.remember_var = tk.BooleanVar(value=bool(self.cfg["settings"].get("remember_password", True)))
        make_label(self.login_box, "Password", size=12, color=MUTED).pack(side="left", padx=(0, 6))
        make_entry(self.login_box, self.password_var, width=170, show="*",
                   placeholder="OBS password").pack(side="left", pady=6)
        ctk.CTkCheckBox(self.login_box, text="Remember", variable=self.remember_var, width=20, checkbox_width=18,
                        checkbox_height=18, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=MUTED,
                        command=self.remember_toggled).pack(side="left", padx=(10, 0))
        self.connect_button = make_button(pill, "Connect", self.connect_clicked, kind="primary", width=110, height=36)
        self.connect_button.pack(side="left", padx=(12, 6), pady=6)
        # sunset grade along the bottom edge, drawn last so it sits on top
        gradient_strip(bar, height=2).place(relx=0, rely=1, relwidth=1, anchor="sw")

    def build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=SIDEBAR, width=220, corner_radius=0)
        side.grid(row=0, column=0, rowspan=2, sticky="ns")
        side.grid_propagate(False)
        side.pack_propagate(False)
        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.pack(fill="x", padx=22, pady=(20, 6))
        make_label(brand, "FoxDen", size=24, bold=True, color=ACCENT).pack(anchor="w")
        make_label(brand, "Auto Clipper" + (" Beta" if CHANNEL == "beta" else "") + "", size=14, bold=True, color=LAVENDER).pack(anchor="w")
        gradient_strip(side, height=3, bg=SIDEBAR).pack(fill="x", padx=22, pady=(8, 6))
        self.nav_buttons = {}
        self.nav_marks = {}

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
            self.nav_buttons[name] = button
            self.nav_marks[name] = mark

        for group, items in (
            ("", (("Auto Clipper", "\u2702"), ("Gallery", "\u25A6"), ("Recaps", "\u2605"))),
        ):
            if group:
                make_label(side, group, size=11, bold=True, color="#7d6c96").pack(anchor="w", padx=24, pady=(14, 4))
            for name, icon in items:
                nav_item(side, name, icon)
        foot = ctk.CTkFrame(side, fg_color="transparent")
        foot.pack(side="bottom", fill="x", pady=(0, 14))
        nav_item(foot, *("Settings", "\u2699"))
        low = ctk.CTkFrame(foot, fg_color="transparent")
        low.pack(fill="x", padx=(12, 12), pady=(8, 0))
        make_label(low, "v{}{}".format(APP_VERSION, " beta" if CHANNEL == "beta" else ""), size=11, color="#7d6c96").pack(side="left", padx=(12, 0))
        ctk.CTkButton(low, text="Quit", command=self.quit_app, width=40, height=28, corner_radius=8,
                      fg_color="transparent", hover_color="#3a1518", text_color="#ff8a8f",
                      font=ctk.CTkFont(size=12)).pack(side="right")

    # -- updates -------------------------------------------------------------
    def busy_clipping(self):
        page = self.pages.get("Auto Clipper") if hasattr(self, "pages") else None
        if page is None:
            return False
        return bool(page.running or page.scanning or page.pending or page.waiting_save or not page.jobs.empty())

    def recheck_updates(self):
        if self.cfg["settings"].get("auto_update_check", True):
            self.updater.check(silent=True)
        self.after(3 * 3600 * 1000, self.recheck_updates)

    def render_update_badge(self, up):
        texts = {"downloading": "\u2191  Update to {}".format(up.new_version),
                 "ready": "\u2191  Update to {}".format(up.new_version),
                 "waiting": "\u2191  Update waiting", "installing": "Installing update...",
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
        """Start a fresh copy (it waits for this one to close), then quit."""
        try:
            lock = getattr(self, "instance_lock", None)
            if lock is not None:
                lock.close()
            flags = 0x00000008 if os.name == "nt" else 0   # DETACHED_PROCESS
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "--restarted"], cwd=HERE,
                             creationflags=flags, close_fds=True)
        except Exception as exc:
            messagebox.showinfo(APP_NAME, "The update is installed. Open the app again to use it.\n\n({})".format(exc))
        self.quit_app()

    def show_page(self, name):
        self.current_page = name
        for key, button in self.nav_buttons.items():
            active = key == name
            button.configure(fg_color=PURPLE_SOFT if active else "transparent",
                             text_color=TEXT if active else MUTED,
                             font=ctk.CTkFont(size=14, weight="bold" if active else "normal"))
            self.nav_marks[key].configure(fg_color=ACCENT if active else SIDEBAR)
        page = self.pages[name]
        if name == "Recaps" and not getattr(self, "_opening_recap", False):
            page.showing = None
        page.tkraise()
        page.refresh()

    def show_recap(self, recap):
        """Bring the window up on a recap (the stream just ended)."""
        try:
            self.deiconify()
            self.lift()
        except Exception:
            pass
        self._opening_recap = True
        try:
            self.show_page("Recaps")
        finally:
            self._opening_recap = False
        self.pages["Recaps"].show(recap)

    def flash(self, text, color=GREEN, ms=5000):
        self.flash_label.configure(text=text[:90], text_color=color)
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

    def remember_toggled(self):
        self.cfg["settings"]["remember_password"] = bool(self.remember_var.get())
        if not self.remember_var.get():
            cred_clear(CRED_TARGET)
        elif self.session.password is not None:
            cred_save(self.session.password, CRED_TARGET)
        self.save_cfg()

    def update_status_chip(self):
        s = self.session
        if s.connected:
            text, color, button = "OBS connected  \u00b7  {}".format(s.active_scene or "-"), GREEN, "Reconnect"
        elif s.reconnecting:
            text, color, button = "Reconnecting to OBS...", AMBER, "Connect"
        else:
            text, color, button = "OBS not connected", MUTED, "Connect"
        self.status_chip.configure(text=text if len(text) <= 40 else text[:39] + "\u2026")
        self.status_dot.configure(text_color=color)
        self.connect_button.configure(text=button)
        if s.connected:
            self.login_box.pack_forget()
            self.connect_button.configure(fg_color="transparent", hover_color=PURPLE_SOFT, text_color=MUTED,
                                          font=ctk.CTkFont(size=13), width=90)
        else:
            self.login_box.pack(side="left", before=self.connect_button)
            self.connect_button.configure(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ON_ACCENT,
                                          font=ctk.CTkFont(size=14, weight="bold"), width=110)

    def connect_clicked(self, quiet=False):
        if obs is None:
            messagebox.showerror("Missing package", "Open a command window and run:\npip install obsws-python")
            return
        password = self.password_var.get()
        try:
            self.session.disconnect()
            self.session.connect(password)
        except Exception as exc:
            self.update_status_chip()
            if quiet:
                self.flash("Could not reach OBS yet. It will connect when you click Connect.", AMBER, 10000)
                self.session.password = password       # keep trying in the background
                self.session.reconnecting = True
                self.session.tries = 0
            else:
                messagebox.showerror("Could not connect", "Could not connect to OBS:\n\n{}\n\nIs OBS open, with "
                                     "Tools > WebSocket Server Settings > Enable ticked?".format(exc))
            return
        if self.remember_var.get():
            cred_save(password, CRED_TARGET)
        self.update_status_chip()
        self.flash("Connected to OBS")
        self.pages["Auto Clipper"].refresh()

    def tick(self):
        try:
            for event in self.session.tick():
                if event in ("lost", "reconnected", "gave_up", "scene"):
                    self.update_status_chip()
                if event == "reconnected":
                    self.pages["Auto Clipper"].refresh()
        finally:
            self.after(TICK_MS, self.tick)

    def on_close(self):
        page = self.pages["Auto Clipper"]
        if self.session.connected and (page.s.get("auto_start") or page.running):
            self.iconify()        # keep watching for the stream; Quit in the sidebar really closes it
        else:
            self.quit_app()

    def quit_app(self):
        try:
            self.pages["Auto Clipper"].stop_all()
        except Exception:
            pass
        self.session.disconnect()
        self.destroy()


def claim_single_instance(wait=0.0):
    """Only one Auto Clipper (beta or full) may run, or every moment would be clipped twice.
    After an update restart, wait up to `wait` seconds for the old copy to finish closing."""
    deadline = time.time() + wait
    while True:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
            sock.listen(1)
            return sock
        except OSError:
            sock.close()
            if time.time() < deadline:
                time.sleep(0.5)
                continue
            return None


def main():
    if ctk is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Missing package", "The Auto Clipper needs two free packages.\n\nOpen a command window "
                             "and run:\npip install customtkinter obsws-python")
        return
    note = su_recover(UPDATE_PENDING_PATH, HERE)
    lock = claim_single_instance(wait=20.0 if "--restarted" in sys.argv else 0.0)
    if lock is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(APP_NAME, "The Auto Clipper is already running (check the taskbar).")
        return
    try:
        app = ClipperApp(load_config())
        app.instance_lock = lock
        if note:
            app.after(1500, lambda: messagebox.showwarning("Update undone", note))
        app.report_callback_exception = lambda *exc: report_crash("".join(traceback.format_exception(*exc)))
        app.mainloop()
    except Exception:
        report_crash(traceback.format_exc())


def report_crash(text):
    try:
        with open(os.path.join(HERE, "auto_clipper_crash_log.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    try:
        messagebox.showerror(APP_NAME + " error", text[-1500:] + "\n\n(Also saved to auto_clipper_crash_log.txt)")
    except Exception:
        pass


if __name__ == "__main__":
    main()

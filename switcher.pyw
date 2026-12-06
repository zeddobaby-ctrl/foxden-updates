"""FoxDen Switcher: a theme for every OBS scene.

Pages: Dashboard, Scene Switcher (filter + multi-select), Scene Builder (canvas layout
designer, v2.1), Themes (one theme per
scene), AI Overlays, Stream Apps (FoxDen App Kit chat games and overlays), Auto Clipper (vertical highlight
clips, needs free ffmpeg), Settings. Reads and writes the same config.json as switcher.py.

- Talks to OBS over its built-in WebSocket server (OBS 28 or newer).
- Does not run at startup and does not schedule anything; it only runs while open.
- Your OBS password is typed in each time unless you tick Remember; then it is kept
  in Windows Credential Manager (never in config.json) and can be cleared by unticking.
- config.json is only written when you create, edit, copy or delete themes,
  or save settings. Nothing in OBS is ever deleted by this app.

Needs:  pip install customtkinter obsws-python
Optional (system tray):  pip install pystray pillow
"""

import json
import math
import os
import traceback
from pathlib import Path
from urllib.parse import urlencode, parse_qs, urlsplit, urlunsplit
import queue
import hashlib
import shutil
import urllib.request
import socket
import subprocess
import sys
import threading
import time
import base64
import re
import webbrowser
import tkinter as tk
import tkinter.font as tkfont
from tkinter import colorchooser, filedialog, messagebox

try:
    import customtkinter as ctk
except ImportError:
    ctk = None

try:
    import obsws_python as obs
except ImportError:
    obs = None

try:  # Auto Clipper engine (foxden_clipper.py next to this file)
    import foxden_clipper as clipper
except ImportError:
    clipper = None

try:  # optional: hide in the system tray instead of the taskbar
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    pystray = None

try:  # optional: AI overlay generator (pip install anthropic)
    import anthropic
except ImportError:
    anthropic = None

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")

TICK_MS = 1500              # how often the app checks OBS (connection + active scene)
RECONNECT_EVERY = 3         # try to reconnect every N ticks (about 4.5 seconds)
MAX_RECONNECT_TRIES = 65    # about 5 minutes, then it stops and says so
SINGLE_INSTANCE_PORT = 47855  # loopback-only
VERSION = "0.2.18.2"
# Built-in update source: the app checks this by itself, so nobody has to paste a link.
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/zeddobaby-ctrl/foxden-updates/main/foxden-update.json"
# FoxDen App Kit (stream apps): downloaded from the same repo, installed next to this app by default
APP_KIT_BASE_URL = "https://raw.githubusercontent.com/zeddobaby-ctrl/foxden-updates/main/app-kit/"

# Look: deep plum night with FoxDen purple and a fox-coat sunset orange (russet -> sunset -> dusk purple grade)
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

THEME_DEFAULTS = {
    "name": "",
    "scene": "",
    "accent_color": "#F2793A",
    "font": "",
    "title": "",
    "category": "",
    "accent_sources": [],
    "font_sources": [],
    "overlays": [],
    "overrides": [],
    "animations": [],
    "anim_speed": 1.0,
    "anim_amount": 10.0,
}
SETTINGS_DEFAULTS = {"update_url": "", "check_updates_on_start": False, "auto_update_check": True, "last_update_check": "", "apply_on_switch": True, "follow_obs": False, "twitch_name": "", "tiktok_name": "",
                     "remember_password": False}

APP_KIT_DEFAULT_DIR = os.path.join(HERE, "app-kit")

# Animated Starting Soon pages (HTML files in the starting_soon folder next to this app)
PAGES_DIR = HERE
PAGES = {
    "Fox embers": "starting_soon/fox_embers.html",
    "Neon den": "starting_soon/neon_den.html",
    "Night sky": "starting_soon/night_sky.html",
    "War Thunder HUD": "overlays/war_thunder.html",
    "Forza racing": "overlays/forza_horizon.html",
    "Just Chatting ambience": "overlays/just_chatting.html",
    "Just Chatting background": "overlays/just_chatting_bg.html",
    "Chill Time background": "overlays/chill_time_bg.html",
    "Fox sticker": "overlays/fox_sticker.html",
    "Face border": "overlays/face_border.html",
    "War Thunder Starting Soon": "overlays/war_thunder_soon.html",
    "Forza Horizon 6 Starting Soon": "overlays/forza_soon.html",
    "War Thunder Story": "overlays/war_thunder_story.html",
}
# Opaque full-scene backgrounds: "Create in OBS" puts these at the very bottom of the scene
BACKGROUND_PAGES = {"Just Chatting background", "Chill Time background", "War Thunder Starting Soon", "Forza Horizon 6 Starting Soon", "War Thunder Story"}

# One-click presets: what each game theme should look like
PRESETS = {
    "Forza Horizon 6": {"scene": "Forza Horizon 6", "accent": "#F2793A", "category": "Forza Horizon 6",
                        "title": "FOX HUNT | Forza Horizon 6 | FoxDen", "page": "Forza racing", "minutes": "0"},
    "Chill Den": {"scene": "Chill Time", "accent": "#7B68EE", "category": "Just Chatting",
                  "title": "Chill Time", "page": "Chill Time background", "minutes": "0"},
    "Chill Time": {"scene": "Just Chatting", "accent": "#7B68EE", "category": "Just Chatting",
                   "title": "FoxDen Hangout Time: chill and chat", "page": "Just Chatting background", "minutes": "0"},
    "Starting Soon": {"scene": "Starting Soon", "accent": "#F2793A", "category": "",
                      "title": "FOX HUNT", "page": "Fox embers", "minutes": "10"},
    "Starting Soon: Neon den": {"scene": "Starting Soon", "accent": "#FF3CAC", "category": "",
                                "title": "FOX HUNT", "page": "Neon den", "minutes": "10"},
    "Starting Soon: Night sky": {"scene": "Starting Soon", "accent": "#6C8CFF", "category": "",
                                 "title": "FOX HUNT", "page": "Night sky", "minutes": "10"},
}
# The Looks gallery shows Starting Soon screens only for now
LOOK_NAMES = ["Starting Soon", "Starting Soon: Neon den", "Starting Soon: Night sky"]
ANIM_KINDS = ["None", "Float", "Drift", "Sway", "Pulse"]


# ---------------------------------------------------------------- config ----

def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except ValueError:
        # config.json is damaged: fall back to the last good copy instead of failing to start
        with open(CONFIG_PATH + ".bak", "r", encoding="utf-8") as f:
            cfg = json.load(f)
        shutil.copy2(CONFIG_PATH + ".bak", CONFIG_PATH)
    cfg.setdefault("obs", {"host": "localhost", "port": 4455})
    cfg.setdefault("layouts", [])
    if "themes" not in cfg:  # older config files called them "games"
        cfg["themes"] = cfg.pop("games", [])
    settings = cfg.setdefault("settings", {})
    for key, value in SETTINGS_DEFAULTS.items():
        settings.setdefault(key, value)
    for theme in cfg["themes"]:
        for key, value in THEME_DEFAULTS.items():
            theme.setdefault(key, list(value) if isinstance(value, list) else value)
    return cfg


# -- optional remembered password (Windows Credential Manager, via ctypes) -------

CRED_TARGET = "FoxDenSwitcher/OBS"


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


def save_config(cfg):
    """Write config.json safely: write a temp file first, keep the last good copy as config.json.bak,
    then swap it in, so a crash or power loss mid-save can't leave a half-written config."""
    text = json.dumps(cfg, indent=2) + "\n"
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                json.load(f)                      # only keep a backup of a config that is valid
            shutil.copy2(CONFIG_PATH, CONFIG_PATH + ".bak")
        except Exception:
            pass
    os.replace(tmp, CONFIG_PATH)


def atomic_write_text(path, text):
    """Write a file so a power cut can't leave it half-written: temp file, flush to disk, then swap."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


ANIM_STATE_PATH = os.path.join(HERE, "animation_state.json")
UPDATE_PENDING_PATH = os.path.join(HERE, "backups", "INSTALL_PENDING.json")
RECOVERY_NOTE = ""


def recover_interrupted_update():
    """If the last update install was cut off (PC off, crash), put the backed-up files back so the app
    is never left half old, half new. Runs before anything else loads."""
    global RECOVERY_NOTE
    if not os.path.exists(UPDATE_PENDING_PATH):
        return
    try:
        with open(UPDATE_PENDING_PATH, "r", encoding="utf-8") as f:
            info = json.load(f)
        backup = Path(info["backup"])
        base = Path(HERE).resolve()
        if backup.is_dir():
            for f in backup.rglob("*"):
                if f.is_file():
                    target = (base / f.relative_to(backup)).resolve()
                    if base in target.parents:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        tmp = target.with_name(target.name + ".new")
                        shutil.copy2(f, tmp)
                        os.replace(tmp, target)
        RECOVERY_NOTE = "An update was interrupted last time, so v{} was put back. Close the app fully and reopen it.".format(
            info.get("from", "?"))
    except Exception as exc:
        RECOVERY_NOTE = "An update was interrupted and could not be undone automatically ({}). Use Settings > Restore previous version.".format(exc)
        return
    try:
        os.remove(UPDATE_PENDING_PATH)
    except OSError:
        pass


def theme_for_scene(cfg, scene):
    for theme in cfg["themes"]:
        if theme.get("scene") == scene:
            return theme
    return None


def build_page_url(settings, page_name, title, up_next, accent, font, minutes):
    """A file:// link to one of the animated pages, with this theme's look in the query."""
    path = Path(PAGES_DIR) / PAGES[page_name]
    params = {"title": title, "next": up_next, "minutes": minutes, "accent": (accent or "FF8C00").lstrip("#")}
    if font:
        params["font"] = font
    if settings.get("twitch_name"):
        params["twitch"] = settings["twitch_name"]
    if settings.get("tiktok_name"):
        params["tiktok"] = settings["tiktok_name"]
    params = {k: v for k, v in params.items() if v not in ("", None)}
    return path.as_uri() + "?" + urlencode(params)


def refresh_page_url(settings, url, title, up_next, accent, font):
    """If url is one of our animated pages, rebuild it with the theme's current title, color and font
    (keeping its minutes). Any other link is returned unchanged."""
    if not url.startswith("file:"):
        return url
    page_name = next((n for n, rel in PAGES.items() if url.split("?")[0].endswith("/" + rel)), None)
    if page_name is None:
        return url
    minutes = parse_qs(urlsplit(url).query).get("minutes", ["0"])[0]
    return build_page_url(settings, page_name, title, up_next, accent, font, minutes)


# -- AI overlay generator: a prompt (and optionally your art) in, an OBS-ready HTML page out -----------

AI_CRED_TARGET = "FoxDenSwitcher/Claude"
AI_MODEL = "claude-opus-5-5"
CUSTOM_DIR = "overlays/custom"          # generated pages live here, next to the app
MAX_ART_FILES = 4
MAX_ART_BYTES = 5 * 1024 * 1024         # per image; the API takes up to 5 MB each
ART_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".gif": "image/gif", ".webp": "image/webp"}

# What the page is for. "background" pages go under everything else in the scene.
OVERLAY_KINDS = {
    "Transparent overlay (sits on top of the game)": {
        "background": False,
        "brief": "A transparent 1920x1080 overlay that sits on top of gameplay. The page background must be "
                 "fully transparent. Keep the centre of the screen clear; decorate edges and corners only.",
    },
    "Full-screen background": {
        "background": True,
        "brief": "An opaque, animated 1920x1080 background for a talking or chill scene. It sits under the "
                 "webcam and other sources, so keep it calm and leave room for a camera in the middle.",
    },
    "Starting Soon / BRB screen": {
        "background": True,
        "brief": "An opaque 1920x1080 Starting Soon or Be Right Back screen with the title large, the "
                 "'next' line under it, an optional countdown and the social handles.",
    },
    "Webcam frame": {
        "background": False,
        "brief": "A transparent 1920x1080 page with a decorative frame around a webcam area. Put the frame "
                 "in the bottom-right corner, about 480x270 inside, and keep everything else transparent.",
    },
    "Lower third / name banner": {
        "background": False,
        "brief": "A transparent 1920x1080 page with an animated lower-third banner near the bottom-left "
                 "showing the title and the social handles. Everything else transparent.",
    },
}

AI_SYSTEM_PROMPT = """You design animated stream overlays for FoxDen, a Twitch and TikTok streaming brand.
Each overlay is one self-contained HTML file that OBS loads as a 1920x1080 Browser source.

Brand: the wordmark is "FoxDen" (one word). Brand colors: FoxDen sunset orange #F2793A (fox-coat russet #B8461C to sunset #FF9A4A) plus ZEDDO purple #9B4DFF, on deep plum #120B1A; sunset-to-purple gradients welcome. Avoid plain black with bright orange.
Mood accents: Chill Violet #7B68EE, Neon Pink #FF3CAC, Night Blue #6C8CFF. The voice is relaxed and cheeky.

Technical rules for every page:
- One HTML document: inline <style> and <script> only. No external scripts, images or network requests,
  except fonts from fonts.googleapis.com / fonts.gstatic.com. Draw with CSS, SVG and canvas.
- Size the page to exactly 1920x1080 with no scrollbars (html, body: margin 0, overflow hidden).
- Read the theme from the URL query string with URLSearchParams and fall back to sensible defaults:
  title (main text), next (secondary line), accent (hex without '#', default FF8C00), font (font family
  name; load it from Google Fonts if given), minutes (countdown length, 0 or missing = no countdown),
  twitch and tiktok (handles; show them only when present). Use the accent everywhere the main colour goes,
  as a CSS variable.
- Animations loop smoothly forever, run at 60fps with transforms/opacity, and stay subtle enough to watch
  for hours. Respect the layout brief so the overlay never covers what the viewer needs to see.
- Text must be readable on stream: bold, high contrast, never smaller than 28px for the title.
- If the user's reference art is attached, match its palette, shapes, line style and mood. If asset files
  are listed, show them with <img src="assets/FILENAME"> (relative path, exactly as given).

Reply with the finished HTML document only, starting with <!DOCTYPE html>. No explanation, no markdown fences."""

_ALLOWED_URL = re.compile(r"https?://(fonts\.googleapis\.com|fonts\.gstatic\.com)(/|$)", re.I)


def load_custom_overlays(cfg):
    """Make saved AI overlays show up everywhere built-in pages do (Themes, Scene Builder, Create in OBS)."""
    for item in cfg.get("custom_overlays", []):
        name, rel = item.get("name"), item.get("file")
        if not name or not rel:
            continue
        PAGES[name] = rel
        if item.get("background"):
            BACKGROUND_PAGES.add(name)
        else:
            BACKGROUND_PAGES.discard(name)


def overlay_slug(name):
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return (slug or "overlay")[:48]


def extract_html(text):
    """Pull the HTML document out of the model's reply, even if it wrapped it in a code fence."""
    text = text.strip()
    fence = re.search(r"```(?:html)?\s*(.*?)```", text, re.S | re.I)
    if fence and "<html" in fence.group(1).lower():
        text = fence.group(1).strip()
    start = text.lower().find("<!doctype html")
    if start < 0:
        start = text.lower().find("<html")
    end = text.lower().rfind("</html>")
    if start < 0 or end < 0:
        raise ValueError("The reply did not contain a complete HTML page. Try again.")
    return text[start:end + len("</html>")] + "\n"


def external_urls(html):
    """Any http(s) link in the page that is not Google Fonts. Overlays should not phone home."""
    found = set(re.findall(r"https?://[^\s\"'<>)]+", html))
    return sorted(u for u in found if not _ALLOWED_URL.match(u) and not u.startswith("http://www.w3.org/"))


def read_art(paths):
    """Check and load reference images. Returns [(filename, media_type, base64 text)]."""
    if len(paths) > MAX_ART_FILES:
        raise ValueError("Pick up to {} images.".format(MAX_ART_FILES))
    out = []
    for path in paths:
        ext = os.path.splitext(path)[1].lower()
        if ext not in ART_TYPES:
            raise ValueError("{} is not a PNG, JPG, GIF or WEBP image.".format(os.path.basename(path)))
        if os.path.getsize(path) > MAX_ART_BYTES:
            raise ValueError("{} is over 5 MB. Use a smaller copy.".format(os.path.basename(path)))
        with open(path, "rb") as f:
            out.append((os.path.basename(path), ART_TYPES[ext], base64.standard_b64encode(f.read()).decode("ascii")))
    return out


def build_overlay_request(prompt, kind, art=(), asset_names=(), previous_html=None, change=""):
    """The user message for one generation: art first, then the brief. Pure, so it can be tested offline."""
    content = []
    for filename, media_type, data in art:
        content.append({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}})
    lines = ["Overlay type: {}".format(kind), "Layout brief: {}".format(OVERLAY_KINDS[kind]["brief"]), "",
             "What I want: {}".format(prompt.strip() or "(no extra notes, use the brand)")]
    if art:
        lines.append("The attached image(s) are my art: use them as the style reference.")
    if asset_names:
        lines.append("Asset files you can show in the page: {}".format(", ".join("assets/" + n for n in asset_names)))
    if previous_html:
        lines += ["", "Here is the current version of the page:", previous_html, "",
                  "Change it like this, and keep everything else the same: {}".format(change.strip())]
    content.append({"type": "text", "text": "\n".join(lines)})
    return [{"role": "user", "content": content}]


CLAUDE_CHAT_URL = "https://claude.ai/new"


def build_chat_prompt(prompt, kind, art_names=(), asset_names=(), previous_html=None, change=""):
    """The same request as text to paste into a Claude chat, for the free (no API key) way."""
    text = build_overlay_request(prompt, kind, (), asset_names, previous_html, change)[0]["content"][-1]["text"]
    if art_names:
        text = text.replace("What I want:", "I attached my art ({}): use it as the style reference.\nWhat I want:".format(
            ", ".join(art_names)), 1)
    return (AI_SYSTEM_PROMPT.replace("Reply with the finished HTML document only",
                                     "Reply with the finished HTML document in one ```html code block")
            + "\n\n---\n\n" + text)


def generate_overlay_html(api_key, messages, on_progress=None):
    """Ask Claude for the page. Streams so long pages don't time out; on_progress(chars) reports progress.
    Runs on a worker thread: never touch Tk from here."""
    if anthropic is None:
        raise RuntimeError("The AI overlay generator needs the anthropic package.\n\n"
                           "Open a command window and run:\npip install anthropic")
    client = anthropic.Anthropic(api_key=api_key or None, timeout=600)
    kwargs = dict(model=AI_MODEL, max_tokens=64000, system=AI_SYSTEM_PROMPT, messages=messages,
                  thinking={"type": "adaptive"}, output_config={"effort": "high"})
    try:  # if a request is declined, let the API retry it on another model instead of failing
        stream_cm = client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"],
                                                fallbacks="default", **kwargs)
    except TypeError:  # older anthropic package without the fallbacks option
        stream_cm = client.messages.stream(**kwargs)
    chars = 0
    with stream_cm as stream:
        for text in stream.text_stream:
            chars += len(text)
            if on_progress:
                on_progress(chars)
        message = stream.get_final_message()
    if message.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request. Try describing the overlay differently.")
    if message.stop_reason == "max_tokens":
        raise RuntimeError("The page came out too long and was cut off. Ask for something a bit simpler.")
    text = "".join(b.text for b in message.content if getattr(b, "type", "") == "text")
    return extract_html(text)


def ai_error_text(exc):
    """A plain-English message for API errors."""
    if anthropic is not None:
        if isinstance(exc, anthropic.AuthenticationError):
            return "The Claude API key was not accepted. Check it on the AI Overlays page."
        if isinstance(exc, anthropic.PermissionDeniedError):
            return "This API key is not allowed to use {}. Check your Claude Console account.".format(AI_MODEL)
        if isinstance(exc, anthropic.RateLimitError):
            return "Too many requests right now (or no credit left). Wait a minute, or check billing in the Claude Console."
        if isinstance(exc, anthropic.APIStatusError):
            return "Claude API error {}: {}".format(exc.status_code, getattr(exc, "message", exc))
        if isinstance(exc, anthropic.APIConnectionError):
            return "Could not reach the Claude API. Check the internet connection."
    return str(exc)


def new_theme(scene, accent="#F2793A"):
    theme = {k: (list(v) if isinstance(v, list) else v) for k, v in THEME_DEFAULTS.items()}
    theme.update({"name": scene, "scene": scene, "accent_color": accent, "category": ""})
    return theme


# ------------------------------------------------------------- OBS logic ----

class SceneMissing(Exception):
    pass


def hex_to_obs_color(hex_color):
    """Convert '#RRGGBB' to the integer OBS color sources expect (0xAABBGGRR)."""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (0xFF << 24) | (b << 16) | (g << 8) | r


def color_settings(kind, hex_color):
    value = hex_to_obs_color(hex_color)
    if "text_ft2" in kind:
        return {"color1": value, "color2": value}
    return {"color": value}


def apply_theme(client, theme, switch_scene=True, settings=None):
    """Switch to the theme's scene (optional) and restyle its attached sources.

    Returns a list of problems (strings). Raises SceneMissing if the scene does
    not exist in OBS.
    """
    scene = theme.get("scene", "")
    available = [s["sceneName"] for s in client.get_scene_list().scenes]
    if scene not in available:
        raise SceneMissing(scene)
    if switch_scene:
        client.set_current_program_scene(scene)

    problems = []
    kinds = {i["inputName"]: i["inputKind"] for i in client.get_input_list().inputs}

    color = theme.get("accent_color", "")
    for name in theme.get("accent_sources", []):
        if name not in kinds:
            problems.append("Source '{}' was not found in OBS".format(name))
            continue
        if not color:
            continue
        try:
            client.set_input_settings(name, color_settings(kinds[name], color), True)
        except Exception as exc:
            problems.append("Color on '{}': {}".format(name, exc))

    face = theme.get("font", "")
    if face:
        for name in theme.get("font_sources", []):
            if name not in kinds:
                problems.append("Source '{}' was not found in OBS".format(name))
                continue
            try:
                current = client.get_input_settings(name).input_settings.get("font", {})
                font = dict(current) if current else {"size": 72, "style": "Regular", "flags": 0}
                font["face"] = face
                client.set_input_settings(name, {"font": font}, True)
            except Exception as exc:
                problems.append("Font on '{}': {}".format(name, exc))

    for overlay in theme.get("overlays", []):
        name, url = overlay.get("source", ""), overlay.get("url", "")
        if not name or not url:
            continue
        if settings is not None:
            # the theme's title/color/font are the source of truth for our animated pages
            url = refresh_page_url(settings, url, theme.get("title", ""), theme.get("name", ""),
                                   theme.get("accent_color", ""), theme.get("font", ""))
            overlay["url"] = url
        if name not in kinds:
            problems.append("Overlay source '{}' was not found in OBS".format(name))
            continue
        try:
            settings = {"url": url}
            if "browser" in kinds[name]:
                settings["is_local_file"] = False  # we pass a link, not a local-file path
            client.set_input_settings(name, settings, True)
        except Exception as exc:
            problems.append("Overlay '{}': {}".format(name, exc))

    for override in theme.get("overrides", []):
        name = override.get("source", "")
        if name not in kinds:
            problems.append("Source '{}' was not found in OBS".format(name))
            continue
        try:
            client.set_input_settings(name, override.get("settings", {}), True)
        except Exception as exc:
            problems.append("Settings on '{}': {}".format(name, exc))

    return problems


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


def compute_transform(base, kind, t, speed, amount):
    """Transform keys to set for one animated source at time t (seconds)."""
    w = 6.2832 * speed * t
    if kind == "float":
        return {"positionY": base["positionY"] + amount * math.sin(w * 0.25)}
    if kind == "drift":
        return {"positionX": base["positionX"] + amount * math.sin(w * 0.2),
                "positionY": base["positionY"] + amount * 0.5 * math.sin(w * 0.13 + 1.0)}
    if kind == "sway":
        return {"rotation": base["rotation"] + amount * 0.3 * math.sin(w * 0.2)}
    if kind == "pulse":
        k = 1.0 + amount / 200.0 * math.sin(w * 0.3)
        return {"scaleX": base["scaleX"] * k, "scaleY": base["scaleY"] * k}
    return {}


class Animator:
    """Gently animates existing OBS sources in one scene (float, drift, sway, pulse).
    Runs only while this app is open; stop() puts every source back where it was."""

    KEYS = ("positionX", "positionY", "rotation", "scaleX", "scaleY")

    def __init__(self, client, scene, animations, speed, amount):
        self.client, self.scene = client, scene
        self.speed, self.amount = speed, amount
        ids = {i["sourceName"]: i["sceneItemId"] for i in client.get_scene_item_list(scene).scene_items}
        self.items = []
        for anim in animations:
            item_id = ids.get(anim.get("source"))
            kind = str(anim.get("type", "")).lower()
            if item_id is None or kind not in ("float", "drift", "sway", "pulse"):
                continue
            tr = client.get_scene_item_transform(scene, item_id).scene_item_transform
            self.items.append({"id": item_id, "kind": kind, "base": {k: tr[k] for k in self.KEYS}})
        self.t0 = None
        if self.items:    # remember where everything belongs, so a crash or power-off can't leave sources displaced
            try:
                atomic_write_text(ANIM_STATE_PATH, json.dumps(
                    {"scene": scene, "items": [{"id": i["id"], "base": i["base"]} for i in self.items]}))
            except Exception:
                pass

    def frame(self, now):
        if self.t0 is None:
            self.t0 = now
        t = now - self.t0
        for item in self.items:
            self.client.set_scene_item_transform(
                self.scene, item["id"], compute_transform(item["base"], item["kind"], t, self.speed, self.amount))

    def stop(self):
        restored = True
        for item in self.items:
            try:
                self.client.set_scene_item_transform(self.scene, item["id"], dict(item["base"]))
            except Exception:
                restored = False
        if restored:
            try:
                os.remove(ANIM_STATE_PATH)
            except OSError:
                pass


# ------------------------------------------------------- tray / one copy ----

def make_tray_image():
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.polygon([(8, 26), (14, 4), (28, 18)], fill=(200, 90, 0, 255))     # ears
    draw.polygon([(56, 26), (50, 4), (36, 18)], fill=(200, 90, 0, 255))
    draw.ellipse([6, 14, 58, 60], fill=(255, 140, 0, 255))                  # face
    draw.ellipse([20, 30, 28, 38], fill=(30, 30, 30, 255))                  # eyes
    draw.ellipse([36, 30, 44, 38], fill=(30, 30, 30, 255))
    return image


def claim_single_instance():
    """First copy: returns a listening socket. Later copies: ask the first to
    show its window, then return None so they exit."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
        sock.listen(1)
        return sock
    except OSError:
        try:
            with socket.create_connection(("127.0.0.1", SINGLE_INSTANCE_PORT), timeout=1) as conn:
                conn.sendall(b"show")
        except OSError:
            pass
        sock.close()
        return None


def listen_for_second_launch(sock, events):
    while True:
        try:
            conn, _ = sock.accept()
        except OSError:
            return
        try:
            if conn.recv(16).startswith(b"show"):
                events.put("show")
        except OSError:
            pass
        finally:
            conn.close()


def describe_theme(theme):
    """Plain-language lines saying what applying this theme will do in OBS."""
    lines = []
    lines.append("Accent: {}".format(theme.get("accent_color") or "unchanged"))
    lines.append("Font: {}".format(theme.get("font") or "unchanged"))
    lines.append("Recolors {} source(s)".format(len(theme.get("accent_sources", []))))
    if theme.get("font"):
        lines.append("Font on {} source(s)".format(len(theme.get("font_sources", []))))
    for overlay in theme.get("overlays", []):
        if overlay.get("source") and overlay.get("url"):
            lines.append("Overlay link on '{}'".format(overlay["source"]))
    animated = [a for a in theme.get("animations", []) if a.get("type") not in (None, "", "none")]
    if animated:
        lines.append("Animates {} source(s)".format(len(animated)))
    return lines


# ------------------------------------------------------------ UI helpers ----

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


def safe_font(family, size, bold=True):
    """A font for previews; falls back to the default if the family is not installed."""
    try:
        if family:
            return ctk.CTkFont(family=family, size=size, weight="bold" if bold else "normal")
    except Exception:
        pass
    return ctk.CTkFont(size=size, weight="bold" if bold else "normal")


class ThemePreview(ctk.CTkFrame):
    """A small mock-up of a theme: accent bar, name and title in the theme's font,
    category, and what it will change in OBS."""

    def __init__(self, master):
        super().__init__(master, fg_color=CARD2, corner_radius=12, border_width=1, border_color=BORDER)
        self.bar = ctk.CTkFrame(self, height=8, corner_radius=4, fg_color=ACCENT)
        self.bar.pack(fill="x", padx=20, pady=(14, 10))
        self.name_label = ctk.CTkLabel(self, text="", anchor="w", text_color=TEXT)
        self.name_label.pack(fill="x", padx=20)
        self.title_label = ctk.CTkLabel(self, text="", anchor="w", text_color=TEXT, wraplength=420, justify="left")
        self.title_label.pack(fill="x", padx=20, pady=(2, 0))
        self.meta_label = ctk.CTkLabel(self, text="", anchor="w", text_color=MUTED, font=ctk.CTkFont(size=12))
        self.meta_label.pack(fill="x", padx=20, pady=(4, 0))
        self.detail_label = ctk.CTkLabel(self, text="", anchor="w", justify="left", text_color=MUTED,
                                         font=ctk.CTkFont(size=12))
        self.detail_label.pack(fill="x", padx=20, pady=(8, 14))

    def show(self, name, scene, color, font, title, category, lines):
        try:
            self.bar.configure(fg_color=color if color else ACCENT)
        except Exception:
            self.bar.configure(fg_color=ACCENT)
        self.name_label.configure(text=name or "(unnamed theme)", font=safe_font(font, 22))
        self.title_label.configure(text=title or "(no stream title)", font=safe_font(font, 15, bold=False))
        self.meta_label.configure(text="Scene: {}    Category: {}".format(scene or "-", category or "-"))
        self.detail_label.configure(text="   |   ".join(lines))


# ------------------------------------------------------------------ pages ----

class DashboardPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        host = ctk.CTkScrollableFrame(self, fg_color=BG)   # scrolls when the window is small
        host.pack(fill="both", expand=True)
        host.grid_columnconfigure(0, weight=1)

        page_header(host, "Dashboard", "Your OBS connection and one-click themes.").grid(
            row=0, column=0, sticky="ew", padx=32, pady=(28, 14))

        status = make_card(host)
        status.grid(row=1, column=0, sticky="ew", padx=32, pady=8)
        self.status_label = make_label(status, "", size=15, bold=True)
        self.status_label.pack(anchor="w", padx=16, pady=(14, 2))
        self.scene_label = make_label(status, "", color=MUTED)
        self.scene_label.pack(anchor="w", padx=16, pady=(0, 14))

        title_card = make_card(host)
        title_card.grid(row=2, column=0, sticky="ew", padx=32, pady=8)
        make_label(title_card, "Title (changes your OBS screen live; also paste into TikTok or Twitch)", bold=True).pack(
            anchor="w", padx=16, pady=(14, 6))
        row = ctk.CTkFrame(title_card, fg_color="transparent")
        row.pack(fill="x", padx=16)
        title_entry = make_entry(row, variable=app.title_var, width=520)
        title_entry.pack(side="left")
        title_entry.bind("<KeyRelease>", lambda _e: app.live_title_soon())
        make_button(row, "Copy title", app.copy_title, width=110).pack(side="left", padx=8)
        make_label(title_card, "", color=MUTED).pack()  # spacer
        self.category_label = make_label(title_card, "", color=MUTED)
        self.category_label.pack(anchor="w", padx=16, pady=(0, 14))

        timer_card = make_card(host)
        timer_card.grid(row=3, column=0, sticky="ew", padx=32, pady=8)
        make_label(timer_card, "Starting Soon countdown", bold=True).pack(anchor="w", padx=16, pady=(14, 2))
        self.cd_start = None             # time.time() when Start was pressed
        self.cd_total = 0.0              # seconds
        self.cd_label = make_label(timer_card, "--:--", size=30, bold=True)
        self.cd_label.pack(anchor="w", padx=16, pady=(0, 6))
        trow = ctk.CTkFrame(timer_card, fg_color="transparent")
        trow.pack(fill="x", padx=16, pady=(0, 6))
        make_label(trow, "Minutes", color=MUTED).pack(side="left")
        self.cd_minutes = tk.StringVar(value="10")
        make_entry(trow, self.cd_minutes, width=60).pack(side="left", padx=(6, 12))
        make_button(trow, "Start countdown", self.start_countdown, kind="primary", width=150).pack(side="left")
        make_button(trow, "End countdown", self.end_countdown, kind="danger", width=150).pack(side="left", padx=8)
        srow = ctk.CTkFrame(timer_card, fg_color="transparent")
        srow.pack(fill="x", padx=16, pady=(6, 4))
        self.seq_armed = False          # go-live sequence armed: it fires when the countdown above reaches zero
        self._retime_job = None
        self.seq_from = tk.StringVar()
        self.seq_to = tk.StringVar()
        make_label(srow, "Go live: open", color=MUTED).pack(side="left")
        self.seq_from_combo = make_combo(srow, self.seq_from, [], width=170)
        self.seq_from_combo.pack(side="left", padx=(6, 10))
        make_label(srow, "then switch to", color=MUTED).pack(side="left")
        self.seq_to_combo = make_combo(srow, self.seq_to, [], width=170)
        self.seq_to_combo.pack(side="left", padx=(6, 10))
        srow2 = ctk.CTkFrame(timer_card, fg_color="transparent")
        srow2.pack(fill="x", padx=16, pady=(0, 6))
        make_button(srow2, "Start go-live sequence", self.start_sequence, kind="primary", width=190).pack(side="left")
        make_button(srow2, "Cancel", self.cancel_sequence, width=90).pack(side="left", padx=8)
        make_button(srow2, "Switch now", self.switch_now, kind="danger", width=120).pack(side="left")
        self.seq_label = make_label(srow2, "", color=MUTED)
        self.seq_label.pack(side="left", padx=8)
        self.cd_minutes.trace_add("write", lambda *_a: self.schedule_retime())
        make_label(make_more(timer_card, "How the countdown works")[1], "Controls the countdown on every Starting Soon screen in OBS (Fox embers, Neon den, "
                   "Night sky, War Thunder, Forza). Start (re)starts it from the minutes above; End jumps it to zero "
                   "and cancels a go-live sequence. The go-live sequence switches OBS to the first scene now, then switches to "
                   "the second scene the moment the countdown above reaches zero, so the two are always the same clock: change "
                   "the minutes while it runs and both change. Switch now jumps to the second scene immediately and ends the "
                   "countdown. Only scenes you manage in this app (your themes) are listed. It never starts your stream.", color=MUTED, size=12,
                   wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(2, 14))
        self.after(500, self.cd_tick)

        make_label(host, "Scene themes", size=15, bold=True).grid(
            row=4, column=0, sticky="w", padx=32, pady=(14, 4))
        self.grid_frame = ctk.CTkFrame(host, fg_color="transparent")
        self.grid_frame.grid(row=5, column=0, sticky="ew", padx=20)

    # ---- Starting Soon countdown ---------------------------------------
    SOON_FILES = ("starting_soon/", "overlays/war_thunder_soon.html", "overlays/forza_soon.html", "overlays/war_thunder_story.html")

    @staticmethod
    def fmt_time(sec):
        sec = int(max(0, sec))
        return "{:02d}:{:02d}".format(sec // 60, sec % 60) if sec < 3600 else "{}:{:02d}:{:02d}".format(
            sec // 3600, sec % 3600 // 60, sec % 60)

    def start_sequence(self):
        app = self.app
        if not app.need_connection():
            return
        first, then = self.seq_from.get().strip(), self.seq_to.get().strip()
        ok = self.managed_scenes()
        if not first or not then or first not in ok or then not in ok:
            messagebox.showinfo("Go-live sequence", "Pick both scenes from the lists first.")
            return
        try:
            minutes = float(self.cd_minutes.get().strip())
            if minutes <= 0:
                raise ValueError
        except ValueError:
            messagebox.showinfo("Minutes", "Type how many minutes the countdown should run, for example 10.")
            return
        if not messagebox.askyesno(
                "Go-live sequence",
                "Switch OBS to '{}' now, run a {} minute countdown, then switch to '{}' when it ends?\n\n"
                "This does not start your stream. You can cancel any time.".format(first, self.cd_minutes.get().strip(), then)):
            return
        self.cancel_sequence(quiet=True)
        app.switch_to_scene(first, True)
        self.cd_start = None
        self.start_countdown()
        if self.cd_start is None:       # no Starting Soon screens were found, don't leave a timer hanging
            return
        self.seq_to_scene = then
        self.seq_from_scene = first
        self.seq_begin = time.time()
        self.seq_armed = True

    def finish_sequence(self):
        self.seq_armed = False
        self.seq_label.configure(text="")
        scene = getattr(self, "seq_to_scene", "")
        if scene:
            self.app.switch_to_scene(scene, True)
            self.app.flash("Countdown finished, switched to '{}'".format(scene), GREEN, 8000)

    def cancel_sequence(self, quiet=False):
        if self.seq_armed:
            self.seq_armed = False
            self.seq_label.configure(text="")
            if not quiet:
                self.app.flash("Go-live sequence cancelled", AMBER)

    def cd_tick(self):
        try:
            now = time.time()
            left = None if self.cd_start is None else self.cd_total - (now - self.cd_start)
            if self.seq_armed and now - self.seq_begin > 5:
                active = self.app.session.active_scene
                if active and active not in (self.seq_from_scene, self.seq_to_scene):
                    self.cancel_sequence(quiet=True)
                    self.app.flash("Go-live sequence cancelled because you switched scenes", AMBER, 9000)
            if self.seq_armed:
                if left is None:
                    self.cancel_sequence(quiet=True)
                elif left <= 0:
                    self.finish_sequence()          # the switch is tied to the countdown's own clock
                else:
                    self.seq_label.configure(text="Switching to '{}' in {}".format(
                        self.seq_to_scene, self.fmt_time(left)))
            if left is not None:
                self.cd_label.configure(text=self.fmt_time(left), text_color=GREEN if left > 0 else MUTED)
        finally:
            self.after(500, self.cd_tick)

    def managed_scenes(self):
        """Only the scenes you manage in this app (the ones with a theme) can be used for the go-live sequence."""
        have = set(self.app.session.scenes)
        out = []
        for theme in self.app.cfg.get("themes", []):
            name = theme.get("scene")
            if name and name in have and name not in out:
                out.append(name)
        return out

    def schedule_retime(self):
        if self._retime_job is not None:
            self.after_cancel(self._retime_job)
        self._retime_job = self.after(700, self.retime_countdown)

    def retime_countdown(self):
        """Minutes box changed while a countdown is running: move the running countdown (and so the scene switch) too."""
        self._retime_job = None
        try:
            if self.cd_start is None or not self.app.session.connected:
                return
            if self.cd_total - (time.time() - self.cd_start) <= 0:
                return                              # already ended, don't bring it back
            minutes = float(self.cd_minutes.get().strip())
            if minutes <= 0 or abs(minutes * 60 - self.cd_total) < 1:
                return
            text = str(int(minutes)) if minutes == int(minutes) else str(minutes)
            n = self.push_countdown(self.cd_start * 1000, text)
            if n:
                self.cd_total = minutes * 60
                self.app.flash("Countdown now {} min total, {} left".format(
                    text, self.fmt_time(self.cd_total - (time.time() - self.cd_start))), GREEN)
        except Exception:
            pass

    def switch_now(self):
        app = self.app
        if not app.need_connection():
            return
        then = self.seq_to.get().strip()
        if not then or then not in self.managed_scenes():
            messagebox.showinfo("Switch now", "Pick the scene to switch to in the 'then switch to' list first.")
            return
        self.cancel_sequence(quiet=True)
        app.switch_to_scene(then, True)
        try:
            self.push_countdown(1, self.cd_minutes.get().strip() or "10")
        except Exception:
            pass
        self.cd_start, self.cd_total = time.time(), 0.0
        self.cd_label.configure(text="00:00", text_color=MUTED)
        app.flash("Switched to '{}'".format(then), GREEN, 8000)

    def push_countdown(self, go_ms, minutes):
        """Point every Starting Soon browser source at the countdown start time. Returns how many were updated."""
        client = self.app.session.client
        done = 0
        for name, kind in list(self.app.session.kinds.items()):
            if "browser" not in kind:
                continue
            try:
                url = client.get_input_settings(name).input_settings.get("url", "")
                if not url.startswith("file:") or not any(f in url.split("?")[0] for f in self.SOON_FILES):
                    continue
                parts = urlsplit(url)
                query = parse_qs(parts.query)
                query = {k: v[0] for k, v in query.items()}
                query["go"] = str(int(go_ms))
                query["minutes"] = minutes
                new = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
                client.set_input_settings(name, {"url": new}, True)
                done += 1
            except Exception:
                pass
        return done

    def start_countdown(self):
        app = self.app
        if not app.need_connection():
            return
        try:
            minutes = float(self.cd_minutes.get().strip())
            if minutes <= 0:
                raise ValueError
        except ValueError:
            messagebox.showinfo("Minutes", "Type how many minutes the countdown should run, for example 10.")
            return
        text = str(int(minutes)) if minutes == int(minutes) else str(minutes)
        now = time.time()
        n = self.push_countdown(now * 1000, text)
        if n == 0:
            app.flash("No Starting Soon screens found in OBS", AMBER, 7000)
            return
        self.cd_start, self.cd_total = now, minutes * 60
        app.flash("Countdown started on {} screen(s)".format(n), GREEN)

    def end_countdown(self):
        app = self.app
        if not app.need_connection():
            return
        self.cancel_sequence(quiet=True)
        n = self.push_countdown(1, self.cd_minutes.get().strip() or "10")
        self.cd_start, self.cd_total = time.time(), 0.0
        self.cd_label.configure(text="00:00", text_color=MUTED)
        app.flash("Countdown ended on {} screen(s)".format(n), GREEN)

    def refresh(self):
        app = self.app
        session = app.session
        scenes = self.managed_scenes()
        self.seq_from_combo.configure(values=scenes)
        self.seq_to_combo.configure(values=scenes)
        for var in (self.seq_from, self.seq_to):
            if var.get() and var.get() not in scenes:
                var.set("")
        if session.connected:
            self.status_label.configure(text="Connected to OBS", text_color=GREEN)
        elif session.reconnecting:
            self.status_label.configure(text="OBS connection lost. Reconnecting...", text_color=AMBER)
        else:
            self.status_label.configure(text="Not connected to OBS", text_color=MUTED)
        active = session.active_scene or "-"
        theme = theme_for_scene(app.cfg, session.active_scene) if session.active_scene else None
        self.scene_label.configure(
            text="Active scene: {}    Theme: {}".format(active, theme["name"] if theme else "none"))
        self.category_label.configure(text="Category: {}".format(app.category_var.get()))

        for widget in self.grid_frame.winfo_children():
            widget.destroy()
        themes = app.cfg["themes"]
        if not themes:
            make_label(self.grid_frame, "No themes yet. Create one in Scene Switcher or Themes.",
                       color=MUTED).grid(row=0, column=0, padx=8, pady=8)
            return
        for index, theme in enumerate(themes):
            cell = make_card(self.grid_frame)
            cell.grid(row=index // 3, column=index % 3, padx=4, pady=4, sticky="nsew")
            self.grid_frame.grid_columnconfigure(index % 3, weight=1)
            bar = ctk.CTkFrame(cell, fg_color=theme.get("accent_color") or ACCENT, height=6, corner_radius=3)
            bar.pack(fill="x", padx=20, pady=(14, 8))
            make_label(cell, theme["name"], size=15, bold=True).pack(anchor="w", padx=20)
            tag = theme["scene"] + ("   (active)" if theme["scene"] == session.active_scene else "")
            make_label(cell, tag, color=GREEN if theme["scene"] == session.active_scene else MUTED).pack(
                anchor="w", padx=20, pady=(0, 8))
            ctk.CTkLabel(cell, text=(theme.get("title") or theme["name"])[:40], anchor="w", text_color=TEXT,
                         font=safe_font(theme.get("font"), 14, bold=False), wraplength=240,
                         justify="left").pack(fill="x", padx=20)
            make_label(cell, "Category: {}".format(theme.get("category") or "-"), color=MUTED, size=12).pack(
                anchor="w", padx=20, pady=(2, 0))
            make_label(cell, "\n".join(describe_theme(theme)), color=MUTED, size=12, justify="left").pack(
                anchor="w", padx=20, pady=(6, 10))
            make_button(cell, "Switch + apply theme",
                        lambda s=theme["scene"]: app.switch_to_scene(s, True), kind="primary").pack(
                fill="x", padx=20, pady=(0, 14))


class ScenesPage(ctk.CTkFrame):
    """Scene Switcher: an expanded list of your OBS scenes with selection tools."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.selected = set()
        self.focus_scene = ""
        self.filter_var = tk.StringVar(value="")
        self.mode_var = tk.StringVar(value="All")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        page_header(self, "Scene Switcher", "Pick scenes, switch to them, and give each one its own theme.").grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=32, pady=(28, 14))

        # left: expanded scene menu
        left = make_card(self, width=360)
        left.grid(row=1, column=0, sticky="nsw", padx=(24, 8), pady=(0, 20))
        left.grid_propagate(False)
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(14, 6))
        make_label(top, "Scenes", size=15, bold=True).pack(side="left")
        make_button(top, "Refresh", self.app.refresh_scenes, kind="ghost", width=70, height=28).pack(side="right")

        flt = make_entry(left, variable=self.filter_var, width=330, placeholder="Filter scenes...")
        flt.pack(padx=20, pady=4)
        self.filter_var.trace_add("write", lambda *_: self.render_list())

        self.mode = ctk.CTkSegmentedButton(
            left, values=["All", "With theme", "No theme"], variable=self.mode_var,
            command=lambda _v: self.render_list(), selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
            unselected_color=CARD2, unselected_hover_color=BORDER, text_color=TEXT, fg_color=CARD2)
        self.mode.pack(fill="x", padx=20, pady=6)

        tools = ctk.CTkFrame(left, fg_color="transparent")
        tools.pack(fill="x", padx=20, pady=(2, 6))
        make_button(tools, "Select all", self.select_all, kind="secondary", width=95, height=28).pack(side="left")
        make_button(tools, "Clear", self.clear_selection, kind="secondary", width=70, height=28).pack(side="left", padx=6)
        make_button(tools, "Invert", self.invert_selection, kind="secondary", width=70, height=28).pack(side="left")

        self.list_frame = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.list_frame.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        self.count_label = make_label(left, "", color=MUTED)
        self.count_label.pack(anchor="w", padx=16, pady=(0, 18))

        # right: details + bulk actions
        right = ctk.CTkScrollableFrame(self, fg_color="transparent")   # scrolls when the window is small
        right.grid(row=1, column=1, sticky="nsew", padx=(8, 24), pady=(0, 20))
        right.grid_columnconfigure(0, weight=1)
        self.detail = make_card(right)
        self.detail.grid(row=0, column=0, sticky="ew")
        self.bulk = make_card(right)
        self.bulk.grid(row=1, column=0, sticky="ew", pady=(12, 0))

    # -- helpers ---------------------------------------------------------------

    def visible_scenes(self):
        scenes = self.app.session.scenes
        text = self.filter_var.get().strip().lower()
        mode = self.mode_var.get()
        shown = []
        for scene in scenes:
            has = theme_for_scene(self.app.cfg, scene) is not None
            if text and text not in scene.lower():
                continue
            if mode == "With theme" and not has:
                continue
            if mode == "No theme" and has:
                continue
            shown.append(scene)
        return shown

    def select_all(self):
        self.selected = set(self.visible_scenes())
        self.render_list()

    def clear_selection(self):
        self.selected = set()
        self.render_list()

    def invert_selection(self):
        shown = set(self.visible_scenes())
        self.selected = (shown - self.selected) | (self.selected - shown)
        self.render_list()

    def toggle(self, scene, var):
        if var.get():
            self.selected.add(scene)
        else:
            self.selected.discard(scene)
        self.render_detail()

    def set_focus(self, scene):
        self.focus_scene = scene
        self.render_list()

    # -- drawing ---------------------------------------------------------------

    def refresh(self):
        scenes = self.app.session.scenes
        self.selected = {s for s in self.selected if s in scenes}
        if self.focus_scene not in scenes:
            self.focus_scene = self.app.session.active_scene if self.app.session.active_scene in scenes else (
                scenes[0] if scenes else "")
        self.render_list()

    def render_list(self):
        app = self.app
        for widget in self.list_frame.winfo_children():
            widget.destroy()
        shown = self.visible_scenes()
        if not app.session.connected and not shown:
            make_label(self.list_frame, "Connect to OBS to see your scenes.", color=MUTED).pack(pady=20)
        for scene in shown:
            row = ctk.CTkFrame(
                self.list_frame, corner_radius=8,
                fg_color=ACCENT_SOFT if scene == self.focus_scene else "transparent")
            row.pack(fill="x", pady=2)
            var = tk.BooleanVar(value=scene in self.selected)
            ctk.CTkCheckBox(
                row, text="", width=24, variable=var, checkbox_width=18, checkbox_height=18,
                fg_color=ACCENT, hover_color=ACCENT_HOVER,
                command=lambda s=scene, v=var: self.toggle(s, v)).pack(side="left", padx=(8, 0), pady=6)
            theme = theme_for_scene(app.cfg, scene)
            swatch = theme.get("accent_color") if theme else None
            if swatch:
                ctk.CTkFrame(row, width=8, height=22, corner_radius=4, fg_color=swatch).pack(side="left", padx=(2, 4))
            is_active = scene == app.session.active_scene
            ctk.CTkButton(
                row, text=scene, anchor="w", fg_color="transparent", hover_color=CARD2,
                text_color=GREEN if is_active else TEXT, height=30, corner_radius=6,
                command=lambda s=scene: self.set_focus(s)).pack(side="left", fill="x", expand=True)
            make_button(row, "Go", lambda s=scene: app.switch_to_scene(s), kind="secondary",
                        width=44, height=26).pack(side="right", padx=6)
        self.count_label.configure(
            text="{} shown   {} selected   {} total".format(len(shown), len(self.selected), len(app.session.scenes)))
        self.render_detail()

    def render_detail(self):
        app = self.app
        for card in (self.detail, self.bulk):
            for widget in card.winfo_children():
                widget.destroy()

        scene = self.focus_scene
        if not scene:
            make_label(self.detail, "No scene selected", size=15, bold=True).pack(anchor="w", padx=16, pady=16)
        else:
            theme = theme_for_scene(app.cfg, scene)
            head = ctk.CTkFrame(self.detail, fg_color="transparent")
            head.pack(fill="x", padx=16, pady=(14, 4))
            make_label(head, scene, size=18, bold=True).pack(side="left")
            if scene == app.session.active_scene:
                make_label(head, "   ACTIVE IN OBS", size=11, bold=True, color=GREEN).pack(side="left")
            if theme:
                row = ctk.CTkFrame(self.detail, fg_color="transparent")
                row.pack(fill="x", padx=16, pady=2)
                ctk.CTkFrame(row, width=26, height=26, corner_radius=6,
                             fg_color=theme.get("accent_color") or ACCENT).pack(side="left")
                make_label(row, "  Theme: {}".format(theme["name"]), bold=True).pack(side="left")
                bits = [
                    "Font: {}".format(theme["font"] or "unchanged"),
                    "Recolors {} source(s)".format(len(theme.get("accent_sources", []))),
                    "Font on {} source(s)".format(len(theme.get("font_sources", []))),
                    "{} overlay link(s)".format(len(theme.get("overlays", []))),
                ]
                make_label(self.detail, "   |   ".join(bits), color=MUTED).pack(anchor="w", padx=16, pady=(4, 0))
                make_label(self.detail, "Title: {}".format(theme["title"] or "-"), color=MUTED).pack(
                    anchor="w", padx=16, pady=(2, 0))
            else:
                make_label(self.detail, "No theme for this scene yet.", color=MUTED).pack(
                    anchor="w", padx=16, pady=(4, 0))
            buttons = ctk.CTkFrame(self.detail, fg_color="transparent")
            buttons.pack(fill="x", padx=16, pady=14)
            make_button(buttons, "Switch to scene" + (" + apply theme" if theme else ""),
                        lambda: app.switch_to_scene(scene, True), kind="primary", width=210).pack(side="left")
            if theme:
                make_button(buttons, "Apply theme only", lambda: app.apply_theme_only(scene),
                            width=140).pack(side="left", padx=8)
            make_button(buttons, "Edit theme" if theme else "Create theme",
                        lambda: app.edit_theme_for_scene(scene), width=120).pack(side="left")

        # bulk tools for the selected scenes
        count = len(self.selected)
        make_label(self.bulk, "Selection tools", size=15, bold=True).pack(anchor="w", padx=16, pady=(14, 0))
        make_label(self.bulk, "{} scene(s) selected".format(count), color=MUTED).pack(anchor="w", padx=16, pady=(0, 8))
        grid = ctk.CTkFrame(self.bulk, fg_color="transparent")
        grid.pack(fill="x", padx=16, pady=(0, 14))
        state = "normal" if count else "disabled"
        b1 = make_button(grid, "Create themes for selected", self.bulk_create, width=210)
        b1.grid(row=0, column=0, padx=(0, 8), pady=4)
        b2 = make_button(grid, "Copy look from this scene", self.bulk_copy_look, width=210)
        b2.grid(row=0, column=1, padx=(0, 8), pady=4)
        b3 = make_button(grid, "Remove themes from selected", self.bulk_remove, kind="danger", width=210)
        b3.grid(row=1, column=0, padx=(0, 8), pady=4)
        for button in (b1, b2, b3):
            button.configure(state=state)
        make_label(self.bulk, "Copy look = accent color and font only. Sources and overlays stay per scene.",
                   color=MUTED, size=12).pack(anchor="w", padx=16, pady=(0, 14))

    # -- bulk actions ----------------------------------------------------------

    def bulk_create(self):
        created = 0
        for scene in sorted(self.selected):
            if theme_for_scene(self.app.cfg, scene) is None:
                self.app.cfg["themes"].append(new_theme(scene))
                created += 1
        if created and not self.app.save_cfg():
            return
        self.app.flash("Created {} theme(s)".format(created), GREEN)
        self.app.refresh_pages()

    def bulk_copy_look(self):
        source = theme_for_scene(self.app.cfg, self.focus_scene)
        if source is None:
            messagebox.showinfo("No theme to copy", "Give '{}' a theme first, then copy its look.".format(self.focus_scene))
            return
        targets = [s for s in self.selected if s != self.focus_scene]
        if not targets:
            messagebox.showinfo("Pick other scenes", "Select the scenes that should get this look.")
            return
        for scene in targets:
            theme = theme_for_scene(self.app.cfg, scene)
            if theme is None:
                theme = new_theme(scene)
                self.app.cfg["themes"].append(theme)
            theme["accent_color"] = source["accent_color"]
            theme["font"] = source["font"]
        if self.app.save_cfg():
            self.app.flash("Copied look to {} scene(s)".format(len(targets)), GREEN)
        self.app.refresh_pages()

    def bulk_remove(self):
        victims = [t for t in self.app.cfg["themes"] if t.get("scene") in self.selected]
        if not victims:
            messagebox.showinfo("Nothing to remove", "None of the selected scenes have a theme.")
            return
        if not messagebox.askyesno(
            "Remove themes",
            "Remove the themes for {} scene(s)?\n\nThis only removes them from this app. "
            "Your OBS scenes and sources are not touched.".format(len(victims)),
            icon="warning",
        ):
            return
        backup = list(self.app.cfg["themes"])
        for theme in victims:
            self.app.cfg["themes"].remove(theme)
        if not self.app.save_cfg():
            self.app.cfg["themes"][:] = backup
        self.app.refresh_pages()


class ThemesPage(ctk.CTkFrame):
    """Create, edit and delete the theme for each scene."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.editing = None
        self.color = ACCENT
        self.accent_vars = {}
        self.font_vars = {}
        self.extra_overlays = []
        self.overrides = []

        self.name_var = tk.StringVar()
        self.scene_var = tk.StringVar()
        self.hex_var = tk.StringVar(value=ACCENT)
        self.font_var = tk.StringVar()
        self.title_var = tk.StringVar()
        self.category_var = tk.StringVar()
        self.overlay_src_var = tk.StringVar()
        self.overlay_url_var = tk.StringVar()

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        page_header(self, "Themes", "One theme per scene: colors, font, overlays and stream title.").grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=32, pady=(28, 14))

        left = make_card(self, width=300)
        left.grid(row=1, column=0, sticky="nsw", padx=(24, 8), pady=(0, 20))
        left.grid_propagate(False)
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(14, 6))
        make_label(top, "Your themes", size=15, bold=True).pack(side="left")
        make_button(top, "+ New", self.new_blank, kind="primary", width=70, height=28).pack(side="right")
        self.list_frame = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.list_frame.pack(fill="both", expand=True, padx=8, pady=(0, 18))

        self.editor = ctk.CTkScrollableFrame(self, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER)
        self.editor.grid(row=1, column=1, sticky="nsew", padx=(8, 24), pady=(0, 20))
        self.build_editor()

    # -- editor ----------------------------------------------------------------

    def field(self, label, widget_factory):
        row = ctk.CTkFrame(self.editor, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=5)
        make_label(row, label, color=MUTED, width=130).pack(side="left", anchor="n", pady=6)
        holder = ctk.CTkFrame(row, fg_color="transparent")
        holder.pack(side="left", fill="x", expand=True)
        widget_factory(holder)
        return row

    def build_editor(self):
        make_label(self.editor, "Preview", size=16, bold=True).pack(anchor="w", padx=16, pady=(14, 6))
        self.preview = ThemePreview(self.editor)
        self.preview.pack(fill="x", padx=16, pady=(0, 6))
        self.preset_var = tk.StringVar(value="Chill Time")
        quick = ctk.CTkFrame(self.editor, fg_color="transparent")
        quick.pack(fill="x", padx=16, pady=(4, 0))
        make_label(quick, "Preset", color=MUTED, width=60).pack(side="left")
        make_combo(quick, self.preset_var, list(PRESETS), width=190).pack(side="left", padx=(0, 8))
        make_button(quick, "Set up in one click", self.one_click_setup, kind="primary", width=170).pack(side="left")
        make_button(quick, "Fill form only", lambda: self.fill_from_preset(self.preset_var.get()), width=120).pack(
            side="left", padx=8)
        make_label(self.editor,
                   "One click picks the matching look, builds the link, adds the OBS source (asks first) and saves.",
                   color=MUTED, size=12).pack(anchor="w", padx=16, pady=(2, 0))
        make_label(self.editor, "Theme settings", size=16, bold=True).pack(anchor="w", padx=16, pady=(14, 6))
        self.field("Theme name", lambda h: make_entry(h, self.name_var, width=360).pack(anchor="w"))
        self.scene_combo = None

        def scene_widget(holder):
            self.scene_combo = make_combo(holder, self.scene_var, self.app.session.scenes, width=360)
            self.scene_combo.pack(anchor="w")
        self.field("OBS scene", scene_widget)

        def color_widget(holder):
            self.swatch = ctk.CTkFrame(holder, width=34, height=34, corner_radius=8, fg_color=self.color)
            self.swatch.pack(side="left")
            make_entry(holder, self.hex_var, width=110).pack(side="left", padx=8)
            make_button(holder, "Pick color...", self.pick_color, width=110).pack(side="left")
            self.hex_var.trace_add("write", lambda *_: self.sync_swatch())
        self.field("Accent color", color_widget)

        def font_widget(holder):
            families = [""] + sorted(set(tkfont.families(root=self.app)), key=str.lower)
            make_combo(holder, self.font_var, families, width=360).pack(anchor="w")
            make_label(holder, "Leave empty to keep each source's own font.", color=MUTED, size=12).pack(anchor="w")
        self.field("Font", font_widget)

        self.field("Stream title", lambda h: make_entry(h, self.title_var, width=360).pack(anchor="w"))
        self.field("Category", lambda h: make_entry(h, self.category_var, width=360).pack(anchor="w"))

        make_label(self.editor, "Attach OBS sources", size=14, bold=True).pack(anchor="w", padx=16, pady=(14, 0))
        make_label(self.editor, "Only the sources you tick get restyled when this theme is applied.",
                   color=MUTED, size=12).pack(anchor="w", padx=16)
        lists = ctk.CTkFrame(self.editor, fg_color="transparent")
        lists.pack(fill="x", padx=16, pady=6)
        lists.grid_columnconfigure((0, 1), weight=1)
        make_label(lists, "Recolor these", bold=True).grid(row=0, column=0, sticky="w")
        make_label(lists, "Change font on these", bold=True).grid(row=0, column=1, sticky="w")
        self.accent_frame = ctk.CTkScrollableFrame(lists, fg_color=CARD2, height=150)
        self.accent_frame.grid(row=1, column=0, sticky="ew", padx=(0, 6))
        self.font_frame = ctk.CTkScrollableFrame(lists, fg_color=CARD2, height=150)
        self.font_frame.grid(row=1, column=1, sticky="ew", padx=(6, 0))

        def overlay_widget(holder):
            self.overlay_combo = make_combo(holder, self.overlay_src_var, [], width=360)
            self.overlay_combo.pack(anchor="w", pady=(0, 4))
            make_entry(holder, self.overlay_url_var, width=360, placeholder="https://... overlay URL").pack(anchor="w")
        self.field("Overlay link", overlay_widget)

        self.page_var = tk.StringVar(value="(none)")
        self.minutes_var = tk.StringVar(value="10")

        def page_widget(holder):
            self.page_combo = make_combo(holder, self.page_var, ["(none)"] + list(PAGES), width=170)
            self.page_combo.pack(side="left")
            make_label(holder, "  Minutes", color=MUTED, size=12).pack(side="left")
            make_entry(holder, self.minutes_var, width=60).pack(side="left", padx=(4, 8))
            make_button(holder, "Fill link", self.fill_animated_link, width=90).pack(side="left")
            make_button(holder, "Create in OBS", self.create_obs_source, kind="primary", width=120).pack(
                side="left", padx=(8, 0))
        self.field("Animated page", page_widget)
        make_label(self.editor,
                   "Starting Soon: pick a style, click Fill link, then choose the OBS browser source above "
                   "and Save. The page uses this theme's title, color and font.",
                   color=MUTED, size=12, wraplength=620, justify="left").pack(anchor="w", padx=16)

        make_label(self.editor, "Animate your sources", size=14, bold=True).pack(anchor="w", padx=16, pady=(14, 0))
        make_label(self.editor,
                   "Pick a motion for any source in this scene. It animates while the app is open and the "
                   "scene is active, and snaps back when you leave.",
                   color=MUTED, size=12, wraplength=620, justify="left").pack(anchor="w", padx=16)
        self.speed_var = tk.StringVar(value="1")
        self.amount_var = tk.StringVar(value="10")
        arow = ctk.CTkFrame(self.editor, fg_color="transparent")
        arow.pack(fill="x", padx=16, pady=(6, 2))
        make_label(arow, "Speed", color=MUTED, size=12).pack(side="left")
        make_entry(arow, self.speed_var, width=60).pack(side="left", padx=(4, 12))
        make_label(arow, "Amount", color=MUTED, size=12).pack(side="left")
        make_entry(arow, self.amount_var, width=60).pack(side="left", padx=(4, 12))
        make_button(arow, "Load scene sources", lambda: self.fill_anim_list(self.current_anims()), width=150).pack(
            side="left")
        self.anim_frame = ctk.CTkScrollableFrame(self.editor, fg_color=CARD2, height=170)
        self.anim_frame.pack(fill="x", padx=16, pady=(4, 6))
        self.anim_vars = {}

        actions = ctk.CTkFrame(self.editor, fg_color="transparent")
        actions.pack(fill="x", padx=16, pady=16)
        make_button(actions, "Save theme", self.save, kind="primary", width=130).pack(side="left")
        make_button(actions, "Save + apply now", self.save_and_apply, width=150).pack(side="left", padx=8)
        make_button(actions, "Delete theme", self.delete, kind="danger", width=130).pack(side="right")
        for var in (self.name_var, self.scene_var, self.hex_var, self.font_var, self.title_var,
                    self.category_var, self.overlay_src_var, self.overlay_url_var):
            var.trace_add("write", lambda *_: self.update_preview())

    def fill_animated_link(self):
        page = self.page_var.get()
        if page not in PAGES:
            messagebox.showinfo("Pick a style", "Choose Fox embers, Neon den or Night sky first.")
            return
        if not os.path.exists(os.path.join(PAGES_DIR, PAGES[page])):
            messagebox.showwarning(
                "Page file missing",
                "Could not find {} next to the app (starting_soon or overlays folder).".format(PAGES[page]))
            return
        try:
            minutes = max(0.0, float(self.minutes_var.get().strip() or "0"))
        except ValueError:
            messagebox.showwarning("Minutes problem", "Minutes must be a number, like 10 (or 0 for no countdown).")
            return
        color = self.hex_var.get().strip()
        try:
            hex_to_obs_color(color)
        except ValueError:
            color = ""
        minutes_text = str(int(minutes)) if minutes == int(minutes) else str(minutes)
        self.overlay_url_var.set(build_page_url(
            self.app.cfg["settings"], page, self.title_var.get().strip(), self.name_var.get().strip(),
            color, self.font_var.get().strip(), minutes_text))
        if page in BACKGROUND_PAGES:
            scene_name = self.scene_var.get().strip()
            if self.overlay_src_var.get().strip() in ("", "{} Page".format(scene_name)):
                self.overlay_src_var.set("{} Background".format(scene_name))
        if not self.overlay_src_var.get().strip():
            self.app.flash("Link filled. Now pick the OBS browser source above.", AMBER, 8000)
        else:
            self.app.flash("Animated page link filled. Click Save theme.", GREEN)

    # -- presets and animation list ---------------------------------------------

    def fill_from_preset(self, name):
        preset = PRESETS[name]
        existing = theme_for_scene(self.app.cfg, preset["scene"])
        self.load(existing, scene=preset["scene"])
        self.name_var.set(existing["name"] if existing else name)
        self.scene_var.set(preset["scene"])
        self.hex_var.set(preset["accent"])
        self.title_var.set(preset["title"])
        self.category_var.set(preset["category"])
        self.page_var.set(preset["page"] or "(none)")
        self.minutes_var.set(preset["minutes"])
        if preset["page"]:
            self.overlay_url_var.set("")

    def current_anims(self):
        return {n: v.get() for n, v in self.anim_vars.items() if v.get() != "None"}

    def scene_source_names(self, scene):
        client = self.app.session.client
        if client is None or not scene:
            return []
        try:
            return [i["sourceName"] for i in client.get_scene_item_list(scene).scene_items]
        except Exception:
            return []

    def fill_anim_list(self, current):
        for widget in self.anim_frame.winfo_children():
            widget.destroy()
        self.anim_vars = {}
        names = self.scene_source_names(self.scene_var.get().strip())
        names += [n for n in current if n not in names]
        if not names:
            make_label(self.anim_frame, "Connect to OBS and pick a scene, then click Load scene sources.",
                       color=MUTED, size=12).pack(anchor="w", padx=6, pady=6)
        for name in names:
            row = ctk.CTkFrame(self.anim_frame, fg_color="transparent")
            row.pack(fill="x", pady=2)
            var = tk.StringVar(value=(current.get(name, "None") or "None").capitalize())
            make_label(row, name, size=13).pack(side="left", padx=(6, 0))
            make_combo(row, var, ANIM_KINDS, width=110).pack(side="right", padx=6)
            self.anim_vars[name] = var

    def one_click_setup(self):
        app = self.app
        if not app.need_connection():
            return
        name = self.preset_var.get()
        preset = PRESETS[name]
        if preset["scene"] not in app.session.scenes:
            messagebox.showwarning("Scene not found", "OBS has no scene named '{}'. Create it in OBS first.".format(preset["scene"]))
            return
        self.fill_from_preset(name)
        if preset["page"]:
            self.fill_animated_link()
            if not self.overlay_url_var.get().strip():
                return
            if not self.create_obs_source():
                return
        saved = self.save()
        if saved is None:
            return
        if preset["page"]:
            app.flash("'{}' is set up. Switch to the scene to see it.".format(name), GREEN)
        else:
            app.flash("'{}' saved. Pick a motion for your sources below, then Save theme.".format(name), GREEN)

    def create_obs_source(self):
        """Add a Browser source with the animated page to this theme's scene (asks first)."""
        app = self.app
        if not app.need_connection():
            return False
        scene = self.scene_var.get().strip()
        if not scene:
            messagebox.showinfo("Pick a scene", "Choose the OBS scene for this theme first (for example Starting Soon).")
            return False
        if not self.overlay_url_var.get().strip():
            self.fill_animated_link()
            if not self.overlay_url_var.get().strip():
                return False
        name = self.overlay_src_var.get().strip() or "{} Page".format(scene)
        url = self.overlay_url_var.get().strip()
        client = app.session.client
        is_bg = any(Path(PAGES[b]).name in url for b in BACKGROUND_PAGES)
        try:
            existing = {i["inputName"]: i["inputKind"] for i in client.get_input_list().inputs}
            if name in existing:
                if "browser" not in existing[name]:
                    messagebox.showwarning("Name in use", "'{}' already exists in OBS and is not a browser source.".format(name))
                    return False
                self.overlay_src_var.set(name)
                app.flash("'{}' already exists in OBS. Click Save theme.".format(name), AMBER)
                return True
            if not messagebox.askyesno(
                "Add to OBS",
                "Add a Browser source named '{}' to the OBS scene '{}'?\n\n"
                "It will sit {} of that scene's other sources. Nothing else in OBS is changed.".format(
                    name, scene, "underneath all" if is_bg else "on top")):
                return False
            made = client.create_input(scene, name, "browser_source",
                                       {"url": url, "width": 1920, "height": 1080, "is_local_file": False}, True)
            if is_bg:
                client.set_scene_item_index(scene, made.scene_item_id, 0)
        except Exception as exc:
            app.on_obs_error(exc)
            return False
        app.session.refresh()
        browsers = sorted((n for n, k in app.session.kinds.items() if "browser" in k), key=str.lower)
        self.overlay_combo.configure(values=browsers or [""])
        self.overlay_src_var.set(name)
        app.flash("Added '{}' to '{}'.".format(name, scene), GREEN)
        return True

    def update_preview(self):
        color = self.hex_var.get().strip()
        try:
            hex_to_obs_color(color)
        except ValueError:
            color = ""
        draft = {
            "accent_color": color,
            "font": self.font_var.get().strip(),
            "accent_sources": [n for n, v in self.accent_vars.items() if v.get()],
            "font_sources": [n for n, v in self.font_vars.items() if v.get()],
            "overlays": [{"source": self.overlay_src_var.get().strip(), "url": self.overlay_url_var.get().strip()}],
        }
        self.preview.show(
            self.name_var.get().strip(), self.scene_var.get().strip(), color, draft["font"],
            self.title_var.get().strip(), self.category_var.get().strip(), describe_theme(draft))

    def sync_swatch(self):
        value = self.hex_var.get().strip()
        if len(value) == 7 and value.startswith("#"):
            try:
                int(value[1:], 16)
            except ValueError:
                return
            self.color = value
            self.swatch.configure(fg_color=value)

    def pick_color(self):
        _, chosen = colorchooser.askcolor(color=self.color, parent=self.app, title="Accent color")
        if chosen:
            self.hex_var.set(chosen)

    def fill_checklist(self, frame, items, selected):
        for widget in frame.winfo_children():
            widget.destroy()
        names = sorted(set(items) | set(selected), key=str.lower)
        variables = {}
        if not names:
            make_label(frame, "Connect to OBS to list sources.", color=MUTED, size=12).pack(anchor="w", padx=6, pady=6)
        for name in names:
            var = tk.BooleanVar(value=name in selected)
            ctk.CTkCheckBox(frame, text=name, variable=var, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                            checkbox_width=18, checkbox_height=18, text_color=TEXT,
                            command=self.update_preview).pack(anchor="w", padx=6, pady=2)
            variables[name] = var
        return variables

    def load(self, theme, scene=None):
        """Load a theme into the editor. theme=None starts a new one (optionally for a scene)."""
        session = self.app.session
        self.editing = theme
        t = theme if theme is not None else new_theme(scene or "")
        if theme is None:
            t["name"] = scene or ""
        self.name_var.set(t["name"])
        self.scene_var.set(t["scene"])
        self.hex_var.set(t.get("accent_color") or ACCENT)
        self.font_var.set(t.get("font", ""))
        self.title_var.set(t.get("title", ""))
        self.category_var.set(t.get("category", ""))
        overlays = list(t.get("overlays", []))
        first = overlays[0] if overlays else {}
        self.extra_overlays = overlays[1:]
        self.overlay_src_var.set(first.get("source", ""))
        self.overlay_url_var.set(first.get("url", ""))
        self.overrides = list(t.get("overrides", []))
        if self.scene_combo is not None:
            self.scene_combo.configure(values=list(session.scenes) or [""])
        browsers = sorted((n for n, k in session.kinds.items() if "browser" in k), key=str.lower)
        self.overlay_combo.configure(values=browsers or [""])
        inputs = list(session.kinds)
        self.accent_vars = self.fill_checklist(self.accent_frame, inputs, set(t.get("accent_sources", [])))
        self.font_vars = self.fill_checklist(self.font_frame, inputs, set(t.get("font_sources", [])))
        self.speed_var.set(str(t.get("anim_speed", 1.0)))
        self.amount_var.set(str(t.get("anim_amount", 10.0)))
        self.fill_anim_list({a["source"]: a.get("type", "none") for a in t.get("animations", []) if a.get("source")})
        self.update_preview()
        self.render_list()

    def new_blank(self):
        self.load(None)

    # -- list ------------------------------------------------------------------

    def refresh(self):
        self.load(self.editing if self.editing in self.app.cfg["themes"] else None,
                  scene=self.scene_var.get() if self.editing is None else None)

    def render_list(self):
        for widget in self.list_frame.winfo_children():
            widget.destroy()
        themes = self.app.cfg["themes"]
        if not themes:
            make_label(self.list_frame, "No themes yet. Click + New.", color=MUTED).pack(pady=16)
        for theme in themes:
            selected = theme is self.editing
            row = ctk.CTkFrame(self.list_frame, corner_radius=8, fg_color=ACCENT_SOFT if selected else "transparent")
            row.pack(fill="x", pady=2)
            ctk.CTkFrame(row, width=8, height=30, corner_radius=4,
                         fg_color=theme.get("accent_color") or ACCENT).pack(side="left", padx=(8, 6), pady=6)
            text = ctk.CTkFrame(row, fg_color="transparent")
            text.pack(side="left", fill="x", expand=True)
            ctk.CTkButton(text, text=theme["name"], anchor="w", fg_color="transparent", hover_color=CARD2,
                          text_color=TEXT, height=22, corner_radius=6,
                          command=lambda t=theme: self.load(t)).pack(fill="x")
            make_label(text, theme["scene"], color=MUTED, size=11).pack(anchor="w", padx=10)

    # -- save / delete ---------------------------------------------------------

    def collect(self):
        name = self.name_var.get().strip()
        scene = self.scene_var.get().strip()
        if not name:
            messagebox.showwarning("Name needed", "Give the theme a name.")
            return None
        if not scene:
            messagebox.showwarning("Scene needed", "Pick the OBS scene for this theme.")
            return None
        color = self.hex_var.get().strip()
        try:
            hex_to_obs_color(color)
        except ValueError:
            messagebox.showwarning("Color problem", "The accent color must look like #F2793A.")
            return None
        for other in self.app.cfg["themes"]:
            if other is self.editing:
                continue
            if other["name"].lower() == name.lower():
                messagebox.showwarning("Name in use", "A theme called '{}' already exists.".format(name))
                return None
            if other.get("scene") == scene:
                messagebox.showwarning(
                    "Scene already has a theme",
                    "'{}' already has the theme '{}'. Edit that one instead.".format(scene, other["name"]))
                return None
        new = dict(self.editing) if self.editing else {}
        new.update({
            "name": name,
            "scene": scene,
            "accent_color": color,
            "font": self.font_var.get().strip(),
            "title": self.title_var.get().strip(),
            "category": self.category_var.get().strip(),
            "accent_sources": [n for n, v in self.accent_vars.items() if v.get()],
            "font_sources": [n for n, v in self.font_vars.items() if v.get()],
        })
        overlays = []
        src, url = self.overlay_src_var.get().strip(), self.overlay_url_var.get().strip()
        if src and url:
            url = refresh_page_url(self.app.cfg["settings"], url, self.title_var.get().strip(),
                                   self.name_var.get().strip(), self.hex_var.get().strip(), self.font_var.get().strip())
            self.overlay_url_var.set(url)
            overlays.append({"source": src, "url": url})
        overlays.extend(self.extra_overlays)
        new["overlays"] = overlays
        new["overrides"] = list(self.overrides)
        new["animations"] = [{"source": n, "type": v.get().lower()} for n, v in self.anim_vars.items()
                             if v.get() != "None"]
        try:
            new["anim_speed"] = max(0.1, float(self.speed_var.get().strip() or "1"))
            new["anim_amount"] = max(0.0, float(self.amount_var.get().strip() or "10"))
        except ValueError:
            messagebox.showwarning("Animation numbers", "Speed and Amount must be numbers, like 1 and 10.")
            return None
        return new

    def save(self):
        new = self.collect()
        if new is None:
            return None
        themes = self.app.cfg["themes"]
        if self.editing is not None and self.editing in themes:
            index = themes.index(self.editing)
            old = themes[index]
            themes[index] = new
        else:
            index, old = None, None
            themes.append(new)
        if not self.app.save_cfg():
            if index is None:
                themes.remove(new)
            else:
                themes[index] = old
            return None
        self.editing = new
        self.app.flash("Saved theme '{}'".format(new["name"]), GREEN)
        self.app.refresh_pages()
        self.app.sync_animation(force=True)
        # If this theme's scene is the one on screen, show the change in OBS right away
        if self.app.session.connected and self.app.session.active_scene == new["scene"]:
            self.app.apply_theme_only(new["scene"])
        return new

    def save_and_apply(self):
        new = self.save()
        if new is not None:
            self.app.switch_to_scene(new["scene"], True)

    def delete(self):
        theme = self.editing
        if theme is None or theme not in self.app.cfg["themes"]:
            messagebox.showinfo("Nothing to delete", "Pick a saved theme from the list first.")
            return
        if not messagebox.askyesno(
            "Delete theme",
            "Delete the theme '{}'?\n\nThis only removes it from this app. "
            "Your OBS scenes and sources are not touched.".format(theme["name"]),
            icon="warning",
        ):
            return
        themes = self.app.cfg["themes"]
        index = themes.index(theme)
        themes.remove(theme)
        if not self.app.save_cfg():
            themes.insert(index, theme)
            return
        self.editing = None
        self.app.flash("Deleted theme '{}'".format(theme["name"]), AMBER)
        self.app.refresh_pages()


# ------------------------------------------------------------ scene builder ----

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


def rect_transform(x, y, w, h):
    """OBS transform that places a source inside the box x, y, w, h (keeps its proportions)."""
    return {"positionX": float(x), "positionY": float(y), "alignment": 5,
            "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0,
            "boundsWidth": max(1.0, float(w)), "boundsHeight": max(1.0, float(h))}


def snap_value(value, targets, limit):
    for target in targets:
        if abs(value - target) <= limit:
            return target
    return value


class BuilderPage(ctk.CTkFrame):
    """Scene Builder: arrange a scene's layers on a canvas, save the layout, build it in OBS."""

    CW, CH = 576, 324

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.base = (1920.0, 1080.0)
        self.layers = []          # bottom -> top, like OBS
        self.sel = None           # index into self.layers
        self.drag = None
        self.photo = None
        self.scene_var = tk.StringVar()
        self.layout_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.src_var = tk.StringVar()
        self.page_var = tk.StringVar(value=list(PAGES)[0])
        self.readout = tk.StringVar(value="Click a layer to select it")

        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Scene Builder", "Arrange your layers on the canvas, then build the scene in OBS.").pack(
            fill="x", padx=32, pady=(28, 14))

        top = make_card(host)
        top.pack(fill="x", padx=32, pady=8)
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(12, 6))
        make_label(row, "Scene", color=MUTED).pack(side="left", padx=(0, 8))
        self.scene_combo = make_combo(row, self.scene_var, [], width=220)
        self.scene_combo.pack(side="left")
        make_button(row, "Load from OBS", self.load_from_obs, kind="primary", width=130).pack(side="left", padx=8)
        make_button(row, "Refresh preview", self.refresh_preview, width=130).pack(side="left")
        make_button(row, "New scene", self.new_scene, width=100).pack(side="left", padx=8)
        row2 = ctk.CTkFrame(top, fg_color="transparent")
        row2.pack(fill="x", padx=20, pady=(0, 18))
        make_label(row2, "Layout", color=MUTED).pack(side="left", padx=(0, 8))
        self.layout_combo = make_combo(row2, self.layout_var, [], width=220)
        self.layout_combo.pack(side="left")
        make_button(row2, "Open", self.open_layout, width=70).pack(side="left", padx=(8, 4))
        make_entry(row2, self.name_var, width=170, placeholder="layout name").pack(side="left", padx=(12, 4))
        make_button(row2, "Save layout", self.save_layout, width=110).pack(side="left", padx=4)
        make_button(row2, "Delete", self.delete_layout, kind="danger", width=70).pack(side="left", padx=4)

        mid = ctk.CTkFrame(host, fg_color="transparent")
        mid.pack(fill="x", padx=32, pady=8)
        left = make_card(mid)
        left.pack(anchor="w")
        self.canvas = tk.Canvas(left, width=self.CW, height=self.CH, bg="#0d0716", highlightthickness=0)
        self.canvas.pack(padx=12, pady=(12, 6))
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_motion)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        bar = ctk.CTkFrame(left, fg_color="transparent")
        bar.pack(fill="x", padx=12, pady=(0, 18))
        make_label(bar, "", textvariable=self.readout, color=MUTED, size=12).pack(side="left")
        make_button(bar, "Full screen", self.fill_selected, width=90, height=28).pack(side="right")
        make_button(bar, "Center", self.center_selected, width=70, height=28).pack(side="right", padx=6)

        right = make_card(mid)
        right.pack(fill="x", pady=(10, 0))
        make_label(right, "Layers (top of screen first)", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        self.list_frame = ctk.CTkScrollableFrame(right, fg_color="transparent", height=190)
        self.list_frame.pack(fill="x", padx=6, pady=(0, 10))

        add = make_card(host)
        add.pack(fill="x", padx=32, pady=8)
        arow = ctk.CTkFrame(add, fg_color="transparent")
        arow.pack(fill="x", padx=20, pady=(12, 6))
        make_label(arow, "Add OBS source", color=MUTED).pack(side="left", padx=(0, 8))
        self.src_combo = make_combo(arow, self.src_var, [], width=240)
        self.src_combo.pack(side="left")
        make_button(arow, "Add", self.add_source, width=70).pack(side="left", padx=8)
        arow2 = ctk.CTkFrame(add, fg_color="transparent")
        arow2.pack(fill="x", padx=20, pady=(0, 18))
        make_label(arow2, "Add animated page", color=MUTED).pack(side="left", padx=(0, 8))
        self.page_combo = make_combo(arow2, self.page_var, list(PAGES), width=240)
        self.page_combo.pack(side="left")
        make_button(arow2, "Add", self.add_page, width=70).pack(side="left", padx=8)

        go = ctk.CTkFrame(host, fg_color="transparent")
        go.pack(fill="x", padx=32, pady=(6, 24))
        make_button(go, "Build in OBS", self.build, kind="primary", width=180, height=40).pack(side="left")
        make_button(go, "Reload pages", self.reload_pages, width=130, height=40).pack(side="left", padx=(12, 0))
        make_label(go, "Sets the position, size, order and visibility of every layer. Other OBS settings are untouched.",
                   color=MUTED, size=12).pack(side="left", padx=12)

    # -- helpers ---------------------------------------------------------------

    @property
    def scale(self):
        return self.CW / self.base[0]

    def refresh(self):
        session = self.app.session
        scenes = list(session.scenes) or [""]
        self.scene_combo.configure(values=scenes)
        if not self.scene_var.get().strip():
            self.scene_var.set(session.active_scene or scenes[0])
        names = [l["name"] for l in self.app.cfg.get("layouts", [])]
        self.layout_combo.configure(values=names or [""])
        used = {l["source"] for l in self.layers}
        self.src_combo.configure(values=sorted((n for n in session.kinds if n not in used), key=str.lower) or [""])
        self.render_list()
        self.redraw()

    def scene(self):
        return self.scene_var.get().strip()

    # -- loading from OBS ------------------------------------------------------

    def load_from_obs(self):
        app = self.app
        if not app.need_connection():
            return
        scene = self.scene()
        if not scene:
            return
        client = app.session.client
        try:
            video = client.get_video_settings()
            self.base = (float(video.base_width), float(video.base_height))
            items = sorted(client.get_scene_item_list(scene).scene_items, key=lambda i: i["sceneItemIndex"])
            layers = []
            for item in items:
                x, y, w, h = item_rect(item["sceneItemTransform"])
                layers.append({"source": item["sourceName"], "x": x, "y": y, "w": w, "h": h,
                               "visible": bool(item["sceneItemEnabled"]), "kind": item.get("inputKind") or "",
                               "orig": (x, y, w, h)})
        except Exception as exc:
            app.on_obs_error(exc)
            return
        self.layers, self.sel = layers, None
        self.name_var.set(scene)
        self.grab_preview()
        self.refresh()
        app.flash("Loaded {} layers from '{}'".format(len(layers), scene), GREEN)

    def grab_preview(self):
        self.photo = None
        client = self.app.session.client
        if client is None or not self.scene():
            return
        try:
            shot = client.get_source_screenshot(self.scene(), "png", self.CW, self.CH, -1)
            data = shot.image_data.split(",", 1)[-1]
            self.photo = tk.PhotoImage(master=self.canvas, data=data)
        except Exception:
            self.photo = None

    def refresh_preview(self):
        if not self.app.need_connection():
            return
        self.grab_preview()
        self.redraw()

    # -- drawing and mouse -----------------------------------------------------

    def redraw(self):
        c = self.canvas
        c.delete("all")
        if self.photo is not None:
            c.create_image(0, 0, image=self.photo, anchor="nw")
        s = self.scale
        for i, layer in enumerate(self.layers):
            if layer["w"] <= 0 or layer["h"] <= 0:
                continue   # audio-only or empty sources have nothing to draw
            x0, y0 = layer["x"] * s, layer["y"] * s
            x1, y1 = x0 + layer["w"] * s, y0 + layer["h"] * s
            chosen = i == self.sel
            color = ACCENT if chosen else (GREEN if layer.get("page") else PURPLE)
            c.create_rectangle(x0, y0, x1, y1, outline=color, width=3 if chosen else 1,
                               dash=() if layer.get("visible", True) else (4, 4),
                               fill=color if chosen else "", stipple="gray12" if chosen else "")
            c.create_text(x0 + 6, y0 + 4, text=layer["source"], anchor="nw", fill=color, font=("Segoe UI", 8, "bold"))
            if chosen:
                c.create_rectangle(x1 - 9, y1 - 9, x1, y1, fill=ACCENT, outline="")
        self.update_readout()

    def update_readout(self):
        if self.sel is None or self.sel >= len(self.layers):
            self.readout.set("Click a layer to select it")
            return
        l = self.layers[self.sel]
        self.readout.set("{}   x {}  y {}   {} x {}".format(
            l["source"], int(l["x"]), int(l["y"]), int(l["w"]), int(l["h"])))

    def hit(self, px, py):
        """Pick the smallest visible layer under the cursor so small items are reachable under a big page."""
        s = self.scale
        best, best_area = None, None
        for i in range(len(self.layers) - 1, -1, -1):
            l = self.layers[i]
            if not l.get("visible", True) or l["w"] <= 0 or l["h"] <= 0:
                continue
            if l["x"] * s <= px <= (l["x"] + l["w"]) * s and l["y"] * s <= py <= (l["y"] + l["h"]) * s:
                area = l["w"] * l["h"]
                if best is None or area < best_area:
                    best, best_area = i, area
        return best

    def on_press(self, event):
        s = self.scale
        if self.sel is not None and self.sel < len(self.layers):
            l = self.layers[self.sel]
            if abs(event.x - (l["x"] + l["w"]) * s) <= 12 and abs(event.y - (l["y"] + l["h"]) * s) <= 12:
                self.drag = ("resize", event.x, event.y, dict(l))
                return
        self.sel = self.hit(event.x, event.y)
        if self.sel is not None:
            self.drag = ("move", event.x, event.y, dict(self.layers[self.sel]))
        else:
            self.drag = None
        self.render_list()
        self.redraw()

    def on_motion(self, event):
        if not self.drag or self.sel is None:
            return
        mode, sx, sy, start = self.drag
        s = self.scale
        dx, dy = (event.x - sx) / s, (event.y - sy) / s
        bw, bh = self.base
        l = self.layers[self.sel]
        limit = 8 / s
        if mode == "move":
            x = snap_value(start["x"] + dx, (0.0, (bw - start["w"]) / 2, bw - start["w"]), limit)
            y = snap_value(start["y"] + dy, (0.0, (bh - start["h"]) / 2, bh - start["h"]), limit)
            l["x"], l["y"] = x, y
        else:
            w = max(20.0, start["w"] + dx)
            h = max(20.0, start["h"] + dy)
            w = snap_value(start["x"] + w, (bw,), limit) - start["x"]
            h = snap_value(start["y"] + h, (bh,), limit) - start["y"]
            l["w"], l["h"] = w, h
        self.redraw()

    def on_release(self, _event):
        self.drag = None

    def fill_selected(self):
        if self.sel is not None:
            l = self.layers[self.sel]
            l["x"], l["y"], l["w"], l["h"] = 0.0, 0.0, self.base[0], self.base[1]
            self.redraw()

    def center_selected(self):
        if self.sel is not None:
            l = self.layers[self.sel]
            l["x"] = (self.base[0] - l["w"]) / 2
            l["y"] = (self.base[1] - l["h"]) / 2
            self.redraw()

    # -- layer list ------------------------------------------------------------

    def render_list(self):
        for widget in self.list_frame.winfo_children():
            widget.destroy()
        if not self.layers:
            make_label(self.list_frame, "Pick a scene and click Load from OBS.", color=MUTED).pack(pady=16)
            return
        for i in range(len(self.layers) - 1, -1, -1):
            layer = self.layers[i]
            chosen = i == self.sel
            row = ctk.CTkFrame(self.list_frame, corner_radius=8, fg_color=ACCENT_SOFT if chosen else "transparent")
            row.pack(fill="x", pady=1)
            var = tk.BooleanVar(value=layer.get("visible", True))
            ctk.CTkCheckBox(row, text="", variable=var, width=20, checkbox_width=18, checkbox_height=18,
                            fg_color=ACCENT, hover_color=ACCENT_HOVER,
                            command=lambda i=i, v=var: self.set_visible(i, v.get())).pack(side="left", padx=(8, 0))
            label = make_label(row, layer["source"] + ("   (new)" if layer.get("page") else ""),
                               color=ACCENT if chosen else TEXT, size=12)
            label.pack(side="left", padx=6, pady=6)
            label.bind("<Button-1>", lambda _e, i=i: self.select(i))
            make_button(row, "x", lambda i=i: self.remove_layer(i), kind="ghost", width=26, height=24).pack(side="right", padx=2)
            make_button(row, "v", lambda i=i: self.move_layer(i, -1), kind="ghost", width=26, height=24).pack(side="right")
            make_button(row, "^", lambda i=i: self.move_layer(i, 1), kind="ghost", width=26, height=24).pack(side="right")

    def select(self, index):
        self.sel = index
        self.render_list()
        self.redraw()

    def set_visible(self, index, value):
        self.layers[index]["visible"] = bool(value)
        self.redraw()

    def move_layer(self, index, delta):
        j = index + delta
        if 0 <= j < len(self.layers):
            self.layers[index], self.layers[j] = self.layers[j], self.layers[index]
            self.sel = j
            self.render_list()
            self.redraw()

    def remove_layer(self, index):
        del self.layers[index]
        self.sel = None
        self.refresh()

    # -- adding layers ---------------------------------------------------------

    def add_source(self):
        name = self.src_var.get().strip()
        if not name or any(l["source"] == name for l in self.layers):
            return
        w, h = self.base[0] * 0.25, self.base[1] * 0.25
        self.layers.append({"source": name, "x": (self.base[0] - w) / 2, "y": (self.base[1] - h) / 2,
                            "w": w, "h": h, "visible": True, "kind": ""})
        self.sel = len(self.layers) - 1
        self.src_var.set("")
        self.refresh()

    def add_page(self):
        page = self.page_var.get().strip()
        if page not in PAGES:
            return
        scene = self.scene()
        name, n = "{} {}".format(scene, page), 2
        while any(l["source"] == name for l in self.layers) or name in self.app.session.kinds:
            name = "{} {} {}".format(scene, page, n)
            n += 1
        theme = theme_for_scene(self.app.cfg, scene)
        title = theme.get("title", "") if theme else ""
        accent = theme.get("accent_color", "") if theme else ""
        font = theme.get("font", "") if theme else ""
        url = build_page_url(self.app.cfg["settings"], page, title, theme["name"] if theme else scene, accent, font, "0")
        layer = {"source": name, "page": page, "url": url, "x": 0.0, "y": 0.0,
                 "w": self.base[0], "h": self.base[1], "visible": True, "kind": "browser_source"}
        if page == "Face border":
            # Wrap the facecam layer: same position/size plus a 12 px margin for the glow
            cam = next((l for l in self.layers if l["source"].strip().lower() in ("face", "facecam", "face cam", "webcam")), None)
            if cam is None:
                cam = next((l for l in self.layers if "face" in l["source"].lower() or "cam" in l["source"].lower()), None)
            if cam is not None:
                pad = 12
                layer.update(x=cam["x"] - pad, y=cam["y"] - pad, w=cam["w"] + 2 * pad, h=cam["h"] + 2 * pad)
                layer["url"] = layer["url"] + ("&" if "?" in layer["url"] else "?") + "pad=%d" % pad
        if page in BACKGROUND_PAGES:
            self.layers.insert(0, layer)
            self.sel = 0
        else:
            self.layers.append(layer)
            self.sel = len(self.layers) - 1
        self.refresh()

    # -- saved layouts ---------------------------------------------------------

    def save_layout(self):
        name = self.name_var.get().strip()
        if not name or not self.layers:
            messagebox.showinfo("Nothing to save", "Load a scene and give the layout a name first.")
            return
        layout = {"name": name, "scene": self.scene(), "base": list(self.base), "layers": [
            {k: l[k] for k in ("source", "x", "y", "w", "h", "visible", "page", "url") if k in l}
            for l in self.layers]}
        layouts = self.app.cfg.setdefault("layouts", [])
        layouts[:] = [x for x in layouts if x["name"] != name] + [layout]
        if self.app.save_cfg():
            self.app.flash("Saved layout '{}'".format(name), GREEN)
            self.refresh()

    def open_layout(self):
        name = self.layout_var.get().strip()
        layout = next((x for x in self.app.cfg.get("layouts", []) if x["name"] == name), None)
        if layout is None:
            return
        self.base = tuple(layout.get("base", self.base))
        self.layers = [dict(l, kind=l.get("kind", "")) for l in layout["layers"]]
        self.scene_var.set(layout.get("scene", self.scene()))
        self.name_var.set(layout["name"])
        self.sel = None
        self.grab_preview()
        self.refresh()
        self.app.flash("Opened layout '{}'".format(name), GREEN)

    def delete_layout(self):
        name = self.layout_var.get().strip()
        layouts = self.app.cfg.get("layouts", [])
        if not any(x["name"] == name for x in layouts):
            return
        if not messagebox.askyesno("Delete layout", "Delete the saved layout '{}'?\n\nYour OBS scene is not changed.".format(name)):
            return
        layouts[:] = [x for x in layouts if x["name"] != name]
        self.layout_var.set("")
        if self.app.save_cfg():
            self.refresh()

    # -- build -----------------------------------------------------------------

    def new_scene(self):
        """Create an empty OBS scene named in the Scene box (never switches scenes, never touches existing ones)."""
        app = self.app
        if not app.need_connection():
            return
        name = self.scene()
        if not name:
            messagebox.showinfo("New scene", "Type the new scene's name in the Scene box first.")
            return
        if name in app.session.scenes:
            messagebox.showinfo("New scene", "'{}' already exists in OBS. Use Load from OBS to open it.".format(name))
            return
        if not messagebox.askyesno("New scene", "Create a new, empty OBS scene named '{}'?\n\nNothing else in OBS is "
                                   "changed and no scene is switched.".format(name)):
            return
        try:
            app.session.client.create_scene(name)
        except Exception as exc:
            app.on_obs_error(exc)
            return
        app.session.refresh()
        self.layers, self.sel = [], None
        self.refresh()
        app.flash("Created scene '{}'".format(name), GREEN)

    def reload_pages(self):
        """Refresh every animated page (browser source) in the loaded scene so edited HTML shows up."""
        app = self.app
        if not app.need_connection():
            return
        done = 0
        for layer in self.layers:
            name = layer["source"]
            if "browser" in app.session.kinds.get(name, "") or layer.get("kind") == "browser_source":
                try:
                    if name.endswith("Face border"):   # render at its real size so the glow isn't squashed
                        app.session.client.set_input_settings(
                            name, {"width": int(round(layer["w"])), "height": int(round(layer["h"]))}, True)
                    app.session.client.press_input_properties_button(name, "refreshnocache")
                    done += 1
                except Exception:
                    pass
        app.flash("Reloaded {} page(s)".format(done), GREEN)

    def build(self):
        app = self.app
        if not app.need_connection():
            return
        scene = self.scene()
        if not scene or not self.layers:
            messagebox.showinfo("Nothing to build", "Pick a scene and load or add some layers first.")
            return
        new_pages = [l for l in self.layers if l.get("page") and l["source"] not in app.session.kinds]
        if not messagebox.askyesno(
                "Build in OBS",
                "Apply this layout to the OBS scene '{}'?\n\n{} layers will be placed, sized and ordered"
                "{}. Nothing is deleted.".format(
                    scene, len(self.layers),
                    " and {} new animated page(s) added".format(len(new_pages)) if new_pages else "")):
            return
        client = app.session.client
        problems = []
        try:
            ids = {i["sourceName"]: i["sceneItemId"] for i in client.get_scene_item_list(scene).scene_items}
            for index, layer in enumerate(self.layers):
                name = layer["source"]
                if name not in ids:
                    if layer.get("page") and name not in app.session.kinds:
                        made = client.create_input(scene, name, "browser_source", {
                            "url": layer.get("url", ""),
                            "width": int(layer["w"]) if layer.get("page") == "Face border" else 1920,
                            "height": int(layer["h"]) if layer.get("page") == "Face border" else 1080,
                            "is_local_file": False}, True)
                        ids[name] = made.scene_item_id
                    elif name in app.session.kinds or name in app.session.scenes:
                        ids[name] = client.create_scene_item(scene, name, True).scene_item_id
                    else:
                        problems.append("'{}' was not found in OBS".format(name))
                        continue
                item = ids[name]
                rect = (layer["x"], layer["y"], layer["w"], layer["h"])
                if rect != layer.get("orig") and rect[2] > 0 and rect[3] > 0:   # only layers you moved, resized or added
                    client.set_scene_item_transform(scene, item, rect_transform(*rect))
                client.set_scene_item_enabled(scene, item, bool(layer.get("visible", True)))
                client.set_scene_item_index(scene, item, index)
        except Exception as exc:
            app.on_obs_error(exc)
            return
        # a page layer becomes the theme's live-title overlay if the theme has none yet
        theme = theme_for_scene(app.cfg, scene)
        if theme is not None and not theme.get("overlays"):
            page_layer = next((l for l in self.layers if l.get("page")), None)
            if page_layer:
                theme["overlays"] = [{"source": page_layer["source"], "url": page_layer["url"]}]
                app.save_cfg()
        app.session.refresh()
        for layer in self.layers:
            layer.pop("page", None)
            layer["orig"] = (layer["x"], layer["y"], layer["w"], layer["h"])
        app.sync_animation(force=True)
        self.refresh_preview()
        self.refresh()
        app.flash("Built '{}' in OBS".format(scene) + (" ({} problem(s))".format(len(problems)) if problems else ""),
                  AMBER if problems else GREEN)
        if problems:
            messagebox.showwarning("Built with problems", "- " + "\n- ".join(problems))


class LooksPage(ctk.CTkFrame):
    """Starting Soon: pick a look, type a title, click Apply. That's the whole page."""

    BLURBS = {
        "Starting Soon": "Fox embers: drifting orange embers.",
        "Starting Soon: Neon den": "Neon den: neon-lit den.",
        "Starting Soon: Night sky": "Night sky: a night sky.",
    }

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        theme = theme_for_scene(app.cfg, "Starting Soon") or {}
        self.look_var = tk.StringVar(value=LOOK_NAMES[0])
        self.title_var = tk.StringVar(value=theme.get("title") or PRESETS[LOOK_NAMES[0]]["title"])
        self.minutes_var = tk.StringVar(value=PRESETS[LOOK_NAMES[0]]["minutes"])
        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Starting Soon", "Change your Starting Soon screen in 3 steps.").pack(
            fill="x", padx=32, pady=(28, 14))

        c1 = make_card(host)
        c1.pack(fill="x", padx=32, pady=8)
        make_label(c1, "1. Pick a look", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        for name in LOOK_NAMES:
            row = ctk.CTkFrame(c1, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=3)
            ctk.CTkRadioButton(row, text=self.BLURBS[name], variable=self.look_var, value=name,
                               fg_color=PRESETS[name]["accent"], text_color=TEXT).pack(side="left")
        ctk.CTkFrame(c1, fg_color="transparent", height=8).pack()

        c2 = make_card(host)
        c2.pack(fill="x", padx=32, pady=8)
        make_label(c2, "2. Type the title", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        make_entry(c2, self.title_var, width=420, placeholder="FOX HUNT").pack(anchor="w", padx=20, pady=(0, 18))

        c3 = make_card(host)
        c3.pack(fill="x", padx=32, pady=8)
        make_label(c3, "3. Countdown minutes (0 = no countdown)", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        make_entry(c3, self.minutes_var, width=100).pack(anchor="w", padx=20, pady=(0, 18))

        make_button(host, "Apply to OBS", self.apply, kind="primary", width=200, height=42).pack(
            anchor="w", padx=32, pady=(10, 4))
        make_label(host, "This sets up the 'Starting Soon' scene in OBS. It does not switch scenes: pick it in "
                         "OBS when you want to show it.", color=MUTED, size=12).pack(anchor="w", padx=32, pady=(0, 24))

    def refresh(self):
        pass

    def apply(self):
        app = self.app
        if not app.need_connection():
            return
        name = self.look_var.get()
        preset = PRESETS[name]
        preset["title"] = self.title_var.get().strip() or preset["title"]
        minutes = self.minutes_var.get().strip()
        preset["minutes"] = minutes if minutes.isdigit() else preset["minutes"]
        themes = app.pages["Themes"]
        themes.preset_var.set(name)
        themes.one_click_setup()
        app.show_page("Starting Soon")


class ReactionsPage(ctk.CTkFrame):
    """Fox reactions: pick an event, type a name, click Play. One browser source does it all."""

    BRB_SCENE = "BRB"
    EVENTS = {"Raid": "raid", "New follow": "follow", "Game win (GG)": "win", "BRB (swipe to black, switch scene)": "brb"}
    SOURCE = "Fox Reaction"
    PAGE = "overlays/reactions.html"

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.event_var = tk.StringVar(value="Raid")
        self.name_var = tk.StringVar(value="")
        self.count_var = tk.StringVar(value="")
        self.game_var = tk.StringVar(value="")
        self.scene_var = tk.StringVar(value="Reactions")
        self.auto_var = tk.BooleanVar(value=False)
        self.sound_var = tk.StringVar(value=app.cfg.get("settings", {}).get("raid_sound", r"D:\Finished\Soundbits\Mask-off-raid.MP3"))
        self.raid_queue = queue.Queue()
        self.raid_stop = None
        self.prev_scene = ""
        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Fox Reactions", "Your fox pops up for raids, follows, wins and BRB.").pack(
            fill="x", padx=32, pady=(28, 14))

        c0 = make_card(host)
        c0.pack(fill="x", padx=32, pady=8)
        make_label(c0, "1. Set up once", bold=True).pack(anchor="w", padx=20, pady=(18, 4))
        make_label(c0, "Adds a 'Fox Reaction' source to the OBS scene below (a scene called 'Reactions' is made "
                       "if it does not exist). Put that scene inside any scene you stream from, as a source.",
                   color=MUTED, size=12, wraplength=720, justify="left").pack(anchor="w", padx=20)
        row = ctk.CTkFrame(c0, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(10, 18))
        self.scene_combo = make_combo(row, self.scene_var, ["Reactions"], width=240)
        self.scene_combo.pack(side="left")
        make_button(row, "Add to OBS", self.setup, width=120).pack(side="left", padx=10)

        c1 = make_card(host)
        c1.pack(fill="x", padx=32, pady=8)
        make_label(c1, "2. Pick the moment", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        for label in self.EVENTS:
            ctk.CTkRadioButton(c1, text=label, variable=self.event_var, value=label, fg_color=ACCENT,
                               text_color=TEXT).pack(anchor="w", padx=20, pady=3)
        ctk.CTkFrame(c1, fg_color="transparent", height=8).pack()

        c2 = make_card(host)
        c2.pack(fill="x", padx=32, pady=8)
        make_label(c2, "3. Details (all optional)", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        grid = ctk.CTkFrame(c2, fg_color="transparent")
        grid.pack(fill="x", padx=20, pady=(0, 18))
        for r, (label, var, hint) in enumerate((("Name", self.name_var, "who raided / followed"),
                                                ("Raid size", self.count_var, "25"),
                                                ("Game", self.game_var, "shown on GG"))):
            make_label(grid, label, color=MUTED, size=12).grid(row=r, column=0, sticky="w", pady=3)
            make_entry(grid, var, width=260, placeholder=hint).grid(row=r, column=1, padx=10, pady=3)

        c3 = make_card(host)
        c3.pack(fill="x", padx=32, pady=8)
        make_label(c3, "Raid sound", bold=True).pack(anchor="w", padx=20, pady=(18, 4))
        make_label(c3, "A sound file on this computer that plays with the raid reaction (button or automatic). "
                       "Leave empty for no sound. It plays through OBS as its own audio source.",
                   color=MUTED, size=12, wraplength=740, justify="left").pack(anchor="w", padx=20)
        srow = ctk.CTkFrame(c3, fg_color="transparent")
        srow.pack(fill="x", padx=20, pady=(10, 18))
        make_entry(srow, self.sound_var, width=520, placeholder="D:\\folder\\sound.mp3").pack(side="left")
        make_button(srow, "Save", self.save_sound, width=80).pack(side="left", padx=10)
        make_button(srow, "Preview on PC", self.test_sound, width=120).pack(side="left")
        vrow = ctk.CTkFrame(c3, fg_color="transparent")
        vrow.pack(fill="x", padx=20, pady=(0, 6))
        make_label(vrow, "Volume", color=MUTED).pack(side="left")
        self.vol_var = tk.IntVar(value=int(app.cfg.get("settings", {}).get("raid_volume", 80)))
        self.vol_label = make_label(vrow, "{}%".format(self.vol_var.get()), bold=True)
        ctk.CTkSlider(vrow, from_=0, to=100, number_of_steps=100, variable=self.vol_var, width=300,
                      progress_color=ACCENT, button_color=ACCENT, button_hover_color=ACCENT_HOVER,
                      command=self.vol_changed).pack(side="left", padx=10)
        self.vol_label.pack(side="left")
        arow = ctk.CTkFrame(c3, fg_color="transparent")
        arow.pack(fill="x", padx=20, pady=(0, 18))
        make_button(arow, "Add raid sound to OBS", self.add_sound_source, width=190).pack(side="left")
        make_label(arow, "Creates an audio source called '{}' (shows in your Audio Mixer) in every scene that has "
                         "the Fox Reaction. Nothing is deleted.".format(self.SOUND_SOURCE),
                   color=MUTED, size=12, wraplength=520, justify="left").pack(side="left", padx=10)

        bar = ctk.CTkFrame(host, fg_color="transparent")
        bar.pack(fill="x", padx=32, pady=(10, 4))
        make_button(bar, "Play it", self.play, kind="primary", width=140, height=42).pack(side="left")
        make_button(bar, "Hide / I am back", self.clear, width=150, height=42).pack(side="left", padx=10)
        c4 = make_card(host)
        c4.pack(fill="x", padx=32, pady=8)
        make_label(c4, "Automatic raids", bold=True).pack(anchor="w", padx=20, pady=(18, 4))
        ctk.CTkCheckBox(c4, text="Play the raid fox when my Twitch channel gets raided", variable=self.auto_var,
                        fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=TEXT,
                        command=self.auto_toggle).pack(anchor="w", padx=20, pady=4)
        self.auto_note = make_label(
            c4, "Off. Listens to your Twitch chat (read only, no login) using the Twitch name in Settings. "
                "Follows and wins cannot be detected this way, so those stay on the buttons.",
            color=MUTED, size=12, wraplength=740, justify="left")
        self.auto_note.pack(anchor="w", padx=20, pady=(0, 18))

        make_label(host, "Raid, follow and win play once, then the fox leaves. BRB swipes to black and switches OBS to your BRB scene by itself; \"Hide / I am back\" "
                         "swipes back to the scene you came from. Raid, follow and win never switch scenes.",
                   color=MUTED, size=12, wraplength=760, justify="left").pack(anchor="w", padx=32, pady=(0, 24))

    def refresh(self):
        scenes = list(self.app.session.scenes)
        if "Reactions" not in scenes:
            scenes = ["Reactions"] + scenes
        self.scene_combo.configure(values=scenes)

    SOUND_SOURCE = "Raid Sound"

    def play_file(self):
        """Preview the file on this PC (Windows MCI, handles mp3). Returns an error text or ''."""
        path = self.sound_var.get().strip().strip('"')
        if not path or not Path(path).exists():
            return "Sound file not found: {}".format(path or "(empty)")
        try:
            import ctypes
            mci = ctypes.windll.winmm
            buf = ctypes.create_unicode_buffer(256)
            mci.mciSendStringW("close raidsound", None, 0, 0)
            code = mci.mciSendStringW('open "{}" type mpegvideo alias raidsound'.format(path), buf, 255, 0)
            if code == 0:
                mci.mciSendStringW("setaudio raidsound volume to {}".format(int(self.vol_var.get()) * 10), buf, 255, 0)
                code = mci.mciSendStringW("play raidsound", buf, 255, 0)
            if code != 0:
                mci.mciGetErrorStringW(code, buf, 255)
                return "Windows could not play it: {}".format(buf.value)
        except Exception as exc:
            return "Could not play: {}".format(exc)
        return ""

    def test_sound(self):
        err = self.play_file()
        if err:
            messagebox.showwarning("Preview", err)
        else:
            self.app.flash("Previewing on this PC (the real raid plays through OBS)", GREEN)

    def vol_changed(self, _value=None):
        vol = int(self.vol_var.get())
        self.vol_label.configure(text="{}%".format(vol))
        self.app.cfg.setdefault("settings", {})["raid_volume"] = vol
        if getattr(self, "_vol_job", None):
            self.after_cancel(self._vol_job)
        self._vol_job = self.after(300, self.apply_volume)

    def apply_volume(self):
        self.app.save_cfg()
        client = self.app.session.client
        if client is None:
            return
        try:
            client.set_input_volume(self.SOUND_SOURCE, vol_mul=(int(self.vol_var.get()) / 100.0) ** 2)
        except Exception:
            pass

    def add_sound_source(self):
        app = self.app
        if not app.need_connection():
            return
        path = self.sound_var.get().strip().strip('"')
        if not path or not Path(path).exists():
            messagebox.showinfo("Raid sound", "Type the sound file's path above first (the file must exist).")
            return
        client = app.session.client
        try:
            targets = []
            for scene in app.session.scenes:
                names = {i["sourceName"] for i in client.get_scene_item_list(scene).scene_items}
                if self.SOURCE in names:
                    targets.append((scene, self.SOUND_SOURCE in names))
            if not targets:
                messagebox.showinfo("Raid sound", "No scene has the Fox Reaction yet. Use 'Add to OBS' in step 1 first.")
                return
            todo = [sc for sc, has in targets if not has]
            if not messagebox.askyesno(
                    "Add raid sound",
                    "Add an audio source '{}' to {} scene(s) that have the Fox Reaction?\n\nNothing is deleted "
                    "and no scene is switched.".format(self.SOUND_SOURCE, len(todo))):
                return
            settings = {"local_file": path, "looping": False, "restart_on_activate": False,
                        "close_when_inactive": False}
            existing = {i["inputName"] for i in client.get_input_list().inputs}
            for scene in todo:
                if self.SOUND_SOURCE not in existing:
                    client.create_input(scene, self.SOUND_SOURCE, "ffmpeg_source", settings, True)
                    existing.add(self.SOUND_SOURCE)
                else:
                    client.create_scene_item(scene, self.SOUND_SOURCE, True)
            client.set_input_settings(self.SOUND_SOURCE, settings, True)
            client.set_input_volume(self.SOUND_SOURCE, vol_mul=(int(self.vol_var.get()) / 100.0) ** 2)
            app.session.refresh()
        except Exception as exc:
            app.on_obs_error(exc)
            return
        app.flash("Raid sound added to {} scene(s)".format(len(todo)), GREEN)

    def play_raid_sound(self):
        """Play the raid sound through OBS (the 'Raid Sound' media source). Returns False if it isn't set up."""
        client = self.app.session.client
        path = self.sound_var.get().strip().strip('"')
        if client is None or not path:
            return False
        try:
            existing = {i["inputName"] for i in client.get_input_list().inputs}
            if self.SOUND_SOURCE not in existing:
                self.app.flash("Click 'Add raid sound to OBS' once so the raid can play a sound", AMBER, 8000)
                return False
            client.set_input_settings(self.SOUND_SOURCE, {"local_file": path}, True)
            client.set_input_mute(self.SOUND_SOURCE, False)
            client.set_input_volume(self.SOUND_SOURCE, vol_mul=(int(self.vol_var.get()) / 100.0) ** 2)
            client.trigger_media_input_action(self.SOUND_SOURCE, "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART")
            self._sound_checks = 0
            self.after(3000, self.clear_sound_when_done)
            return True
        except Exception:
            return False

    def clear_sound_when_done(self):
        """Once the raid sound has finished, empty the file on the OBS source.

        OBS saves media sources with their file and plays them when it starts, so a filled-in
        'Raid Sound' played the raid at every OBS launch. play_raid_sound() fills the file in
        again right before each real raid, so an empty source costs nothing."""
        client = self.app.session.client
        if client is None:
            return
        self._sound_checks = getattr(self, "_sound_checks", 0) + 1
        try:
            state = client.get_media_input_status(self.SOUND_SOURCE).media_state
        except Exception:
            state = ""
        if state == "OBS_MEDIA_STATE_PLAYING" and self._sound_checks < 60:
            self.after(2000, self.clear_sound_when_done)
            return
        try:
            client.set_input_settings(self.SOUND_SOURCE, {"local_file": ""}, True)
        except Exception:
            pass

    LAUNCH_SAFE_EVENTS = ("hide", "brb", "back")

    @staticmethod
    def event_of(url):
        return parse_qs(urlsplit(url or "").query).get("event", ["hide"])[0]

    def reset_after_reaction(self, url):
        """Put the Fox Reaction back to 'hide' once a raid/follow/win has played.

        OBS saves the browser source's URL, so leaving it on '?event=raid' made the raid fox
        play again every time OBS started."""
        client = self.app.session.client
        if client is None or url != getattr(self, "_last_url", None):
            return        # OBS is gone, or a newer reaction has been sent since
        try:
            client.set_input_settings(self.SOURCE, {"url": self.url("hide"), "is_local_file": False}, True)
            self._last_url = None
        except Exception:
            pass

    def clean_obs_state(self):
        """On connect: clear a raid/follow/win left in OBS so it doesn't replay on the next launch."""
        client = self.app.session.client
        if client is None:
            return
        fixed = False
        try:
            names = {i["inputName"] for i in client.get_input_list().inputs}
            if self.SOURCE in names:
                url = client.get_input_settings(self.SOURCE).input_settings.get("url", "")
                if self.event_of(url) not in self.LAUNCH_SAFE_EVENTS:
                    client.set_input_settings(self.SOURCE, {"url": self.url("hide"), "is_local_file": False}, True)
                    fixed = True
            if self.SOUND_SOURCE in names:
                if client.get_input_settings(self.SOUND_SOURCE).input_settings.get("local_file"):
                    client.trigger_media_input_action(self.SOUND_SOURCE, "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_STOP")
                    client.set_input_settings(self.SOUND_SOURCE, {"local_file": ""}, True)
                    fixed = True
        except Exception:
            return
        if fixed:
            self.app.flash("Cleared an old raid from OBS so it won't replay when OBS starts", AMBER, 8000)

    def save_sound(self):
        self.app.cfg.setdefault("settings", {})["raid_sound"] = self.sound_var.get().strip().strip('"')
        if self.app.save_cfg():
            self.app.flash("Raid sound saved", GREEN)

    def url(self, event=None, name=None, count=None):
        params = {"event": event or self.EVENTS[self.event_var.get()],
                  "name": self.name_var.get().strip() if name is None else name,
                  "count": self.count_var.get().strip() if count is None else count,
                  "game": self.game_var.get().strip(), "t": str(int(time.time()))}
        params = {k: v for k, v in params.items() if v}
        return (Path(PAGES_DIR) / self.PAGE).as_uri() + "?" + urlencode(params)

    def setup(self):
        app = self.app
        if not app.need_connection():
            return
        scene = self.scene_var.get().strip()
        if not scene:
            return
        client = app.session.client
        try:
            if not (Path(PAGES_DIR) / self.PAGE).exists():
                messagebox.showwarning("Missing file", "overlays/reactions.html was not found next to the app.")
                return
            existing = {i["inputName"] for i in client.get_input_list().inputs}
            if self.SOURCE in existing:
                app.flash("'{}' already exists in OBS. You can click Play.".format(self.SOURCE), AMBER)
                return
            have = scene in [s["sceneName"] for s in client.get_scene_list().scenes]
            if not messagebox.askyesno(
                    "Add to OBS",
                    "Add a Browser source named '{}' to the OBS scene '{}'{}?\n\nNothing else in OBS is "
                    "changed and no scene is switched.".format(
                        self.SOURCE, scene, "" if have else " (this new scene will be created)")):
                return
            if not have:
                client.create_scene(scene)
            client.create_input(scene, self.SOURCE, "browser_source",
                                {"url": self.url("hide"), "width": 1920, "height": 1080,
                                 "is_local_file": False}, True)
        except Exception as exc:
            app.on_obs_error(exc)
            return
        app.session.refresh()
        self.refresh()
        app.flash("Added '{}' to '{}'.".format(self.SOURCE, scene), GREEN)

    def push(self, url, done, quiet=False):
        app = self.app
        if quiet and not app.session.connected:
            return
        if not quiet and not app.need_connection():
            return
        try:
            existing = {i["inputName"] for i in app.session.client.get_input_list().inputs}
            if self.SOURCE not in existing:
                messagebox.showinfo("Set up first", "Click 'Add to OBS' in step 1 first.")
                return
            app.session.client.set_input_settings(self.SOURCE, {"url": url, "is_local_file": False}, True)
            self._last_url = url
            if "event=raid" in url:
                self.play_raid_sound()
            if self.event_of(url) not in self.LAUNCH_SAFE_EVENTS:
                self.after(45000, lambda u=url: self.reset_after_reaction(u))
        except Exception as exc:
            if quiet:        # automatic reactions never pop up a dialog; just note it and carry on
                app.session.connection_lost()
                app.update_status_chip()
                app.flash("Could not reach OBS for the reaction. Reconnecting...", AMBER, 8000)
            else:
                app.on_obs_error(exc)
            return
        app.flash(done, GREEN)

    def play(self):
        if self.EVENTS[self.event_var.get()] == "brb":
            return self.start_brb()
        self.push(self.url(), "Playing '{}'.".format(self.event_var.get()))

    def go_scene(self, scene):
        try:
            self.app.session.client.set_current_program_scene(scene)
            self.app.session.active_scene = scene
        except Exception as exc:
            self.app.on_obs_error(exc)

    def start_brb(self):
        """Swipe to black, switch OBS to the BRB scene, then the sleeping fox arrives."""
        app = self.app
        if not app.need_connection():
            return
        if self.BRB_SCENE not in app.session.scenes:
            messagebox.showinfo("No BRB scene", "There is no OBS scene called '{}'.".format(self.BRB_SCENE))
            return
        if app.session.active_scene != self.BRB_SCENE:
            self.prev_scene = app.session.active_scene
        self.push(self.url("brb"), "BRB: swiping to black, then switching to '{}'.".format(self.BRB_SCENE))
        self.after(1100, lambda: self.go_scene(self.BRB_SCENE))

    # -- automatic raids (anonymous, read-only Twitch chat connection) ---------

    def auto_toggle(self):
        if self.auto_var.get():
            channel = str(self.app.cfg["settings"].get("twitch_name", "")).strip().lstrip("#").lower()
            if not channel:
                self.auto_var.set(False)
                messagebox.showinfo("Twitch name needed", "Type your Twitch name in Settings first.")
                return
            self.raid_stop = threading.Event()
            threading.Thread(target=self.raid_listen, args=(channel, self.raid_stop), daemon=True).start()
            self.auto_note.configure(text="On. Waiting for raids on #{}.".format(channel))
            self.after(500, self.raid_poll)
        else:
            if self.raid_stop is not None:
                self.raid_stop.set()
            self.auto_note.configure(text="Off. Listens to your Twitch chat (read only, no login) using the Twitch "
                                          "name in Settings. Follows and wins cannot be detected this way.")

    def raid_listen(self, channel, stop):
        while not stop.is_set():
            try:
                sock = socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=30)
                sock.settimeout(30)
                for line in ("CAP REQ :twitch.tv/tags twitch.tv/commands", "NICK justinfan{}".format(
                        int(time.time()) % 90000 + 10000), "JOIN #" + channel):
                    sock.sendall((line + "\r\n").encode())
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
                        elif " USERNOTICE " in line and "msg-id=raid" in line:
                            tags = dict(t.split("=", 1) for t in line[1:].split(" ", 1)[0].split(";") if "=" in t)
                            name = tags.get("msg-param-displayName") or tags.get("msg-param-login") or ""
                            self.raid_queue.put((name.replace("\\s", " ")[:30], tags.get("msg-param-viewerCount", "")))
                sock.close()
            except Exception:
                pass
            stop.wait(5)

    def raid_poll(self):
        if not self.auto_var.get():
            return
        try:
            while True:
                name, count = self.raid_queue.get_nowait()
                if self.app.session.connected:
                    self.push(self.url("raid", name, count), "Raid from {}!".format(name or "someone"), quiet=True)
        except queue.Empty:
            pass
        except Exception:
            pass        # never let one bad raid stop automatic raids
        finally:
            if self.auto_var.get():
                self.after(1000, self.raid_poll)

    def clear(self):
        app = self.app
        if app.session.connected and app.session.active_scene == self.BRB_SCENE and self.prev_scene:
            back = self.prev_scene
            self.push(self.url("back"), "Back: swiping to black, then returning to '{}'.".format(back))
            self.after(900, lambda: self.go_scene(back))
            self.prev_scene = ""
            return
        self.push(self.url("hide"), "Reaction hidden.")


class OverlayStudioPage(ctk.CTkFrame):
    """AI Overlays: describe an overlay (and add your art), Claude builds the page, add it to OBS."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.art_paths = []
        self._job = None            # ("ok", html) / ("err", text) when the worker thread finishes
        self._chars = 0
        self._pending = None        # what to do with the result: ("new", name, kind, assets) or ("revise", name)
        self.paste_target = None    # where a page pasted back from Claude chat goes (same shape as _pending)
        self.key_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.kind_var = tk.StringVar(value=list(OVERLAY_KINDS)[0])
        self.embed_var = tk.BooleanVar(value=False)
        self.pick_var = tk.StringVar()
        self.change_var = tk.StringVar()
        self.scene_var = tk.StringVar()

        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "AI Overlays", "Describe an overlay, add your art if you like, and Claude builds it. Free with your Claude plan.").pack(
            fill="x", padx=32, pady=(28, 14))

        c1 = make_card(host)
        c1.pack(fill="x", padx=32, pady=8)
        make_label(c1, "1. Name and type", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        row = ctk.CTkFrame(c1, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 18))
        make_entry(row, self.name_var, width=240, placeholder="War Thunder night ops").pack(side="left")
        make_combo(row, self.kind_var, list(OVERLAY_KINDS), width=330).pack(side="left", padx=8)

        c2 = make_card(host)
        c2.pack(fill="x", padx=32, pady=8)
        make_label(c2, "2. Describe it", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        self.prompt_box = ctk.CTkTextbox(c2, height=110, fg_color=CARD2, border_color=BORDER, border_width=1,
                                         text_color=TEXT, corner_radius=8, wrap="word")
        self.prompt_box.pack(fill="x", padx=20, pady=(0, 4))
        make_label(c2, "e.g. 'Military radar sweep in the corners, green phosphor glow, my handles bottom left'",
                   color=MUTED, size=12).pack(anchor="w", padx=20, pady=(0, 18))

        c3 = make_card(host)
        c3.pack(fill="x", padx=32, pady=8)
        make_label(c3, "3. Your art (optional, up to {})".format(MAX_ART_FILES), bold=True).pack(
            anchor="w", padx=20, pady=(18, 6))
        row = ctk.CTkFrame(c3, fg_color="transparent")
        row.pack(fill="x", padx=20)
        make_button(row, "Add art...", self.add_art, width=110).pack(side="left")
        make_button(row, "Clear", self.clear_art, kind="ghost", width=70).pack(side="left", padx=8)
        self.art_label = make_label(row, "No art: the FoxDen brand is used.", color=MUTED, size=12)
        self.art_label.pack(side="left", padx=4)
        ctk.CTkCheckBox(c3, text="Also put my art inside the overlay (otherwise it is only a style reference)",
                        variable=self.embed_var, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=TEXT,
                        checkbox_width=18, checkbox_height=18).pack(anchor="w", padx=20, pady=(10, 18))

        c5 = make_card(host)
        c5.pack(fill="x", padx=32, pady=8)
        make_label(c5, "4. Make it with Claude (free with your Claude plan)", bold=True).pack(
            anchor="w", padx=20, pady=(18, 4))
        make_label(c5, "Click the button: the full request is copied and a Claude chat opens. Paste it (Ctrl+V), "
                       "attach your art there too, and send.\nWhen Claude replies, click Copy on its code block and "
                       "paste it in the box below.", color=MUTED, size=12, justify="left").pack(anchor="w", padx=20)
        row = ctk.CTkFrame(c5, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(8, 6))
        self.copy_btn = make_button(row, "Copy request & open Claude", self.copy_for_chat, kind="primary",
                                    width=230, height=40)
        self.copy_btn.pack(side="left")
        make_button(row, "Import HTML file...", self.import_file, width=150).pack(side="left", padx=8)
        self.paste_box = ctk.CTkTextbox(c5, height=110, fg_color=CARD2, border_color=BORDER, border_width=1,
                                        text_color=TEXT, corner_radius=8, wrap="none")
        self.paste_box.pack(fill="x", padx=20, pady=(2, 6))
        row = ctk.CTkFrame(c5, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 18))
        make_button(row, "Save pasted page", self.save_pasted, kind="primary", width=170).pack(side="left")
        self.target_label = make_label(row, "", size=12, color=MUTED)
        self.target_label.pack(side="left", padx=12)

        row = ctk.CTkFrame(host, fg_color="transparent")
        row.pack(fill="x", padx=32, pady=(4, 4))
        self.gen_btn = make_button(row, "Generate automatically (API key, paid)", self.generate, width=280)
        self.gen_btn.pack(side="left")
        self.status = make_label(row, "", size=12, color=MUTED)
        self.status.pack(side="left", padx=12)

        c4 = make_card(host)
        c4.pack(fill="x", padx=32, pady=(14, 6))
        make_label(c4, "Your AI overlays", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        row = ctk.CTkFrame(c4, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 6))
        self.pick_combo = make_combo(row, self.pick_var, [], width=260)
        self.pick_combo.pack(side="left")
        make_button(row, "Preview in browser", self.preview, width=150).pack(side="left", padx=8)
        self.undo_btn = make_button(row, "Undo last change", self.undo, width=140)
        self.undo_btn.pack(side="left")
        make_button(row, "Delete", self.delete, kind="danger", width=80).pack(side="left", padx=8)
        row = ctk.CTkFrame(c4, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=6)
        make_entry(row, self.change_var, width=420, placeholder="Change it: e.g. slower embers, bigger title").pack(
            side="left")
        self.revise_btn = make_button(row, "Revise", self.revise, width=90)
        self.revise_btn.pack(side="left", padx=8)
        row = ctk.CTkFrame(c4, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(6, 4))
        make_label(row, "OBS scene", size=12, color=MUTED).pack(side="left", padx=(0, 8))
        self.scene_combo = make_combo(row, self.scene_var, [], width=220)
        self.scene_combo.pack(side="left")
        make_button(row, "Add to OBS / update", self.add_to_obs, kind="primary", width=170).pack(side="left", padx=8)
        make_label(c4, "Saved overlays also appear in Themes and Scene Builder page lists. The title, colour and "
                       "font come from that scene's theme.", color=MUTED, size=12).pack(anchor="w", padx=20, pady=(4, 18))
        c0 = make_card(host)
        c0.pack(fill="x", padx=32, pady=(14, 24))
        make_label(c0, "Optional: Claude API key (only for the paid automatic button)", bold=True).pack(anchor="w", padx=20, pady=(18, 4))
        make_label(c0, "Not needed for the free way above. An API key from console.anthropic.com is billed per use "
                       "(a few cents per overlay). Kept in Windows Credential Manager, never in config.json.", color=MUTED, size=12).pack(
            anchor="w", padx=20)
        row = ctk.CTkFrame(c0, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(6, 4))
        make_entry(row, self.key_var, width=340, show="*", placeholder="sk-ant-...").pack(side="left")
        make_button(row, "Save key", self.save_key, kind="primary", width=100).pack(side="left", padx=8)
        make_button(row, "Forget key", self.forget_key, width=100).pack(side="left")
        self.key_status = make_label(c0, "", size=12, color=MUTED)
        self.key_status.pack(anchor="w", padx=20, pady=(0, 18))

        self.refresh()

    # -- helpers -----------------------------------------------------------------

    def api_key(self):
        return self.key_var.get().strip() or cred_load(AI_CRED_TARGET) or os.environ.get("ANTHROPIC_API_KEY", "")

    def items(self):
        return self.app.cfg.setdefault("custom_overlays", [])

    def item(self, name):
        return next((i for i in self.items() if i.get("name") == name), None)

    def path_of(self, item):
        return os.path.join(PAGES_DIR, item["file"])

    def refresh(self):
        names = [i["name"] for i in self.items()]
        self.pick_combo.configure(values=names or [""])
        if self.pick_var.get() not in names:
            self.pick_var.set(names[-1] if names else "")
        scenes = self.app.session.scenes
        self.scene_combo.configure(values=scenes or [""])
        if not self.scene_var.get() and scenes:
            self.scene_var.set(self.app.session.active_scene or scenes[0])
        if anthropic is None:
            self.key_status.configure(text="The paid button also needs:  pip install anthropic", text_color=MUTED)
        elif cred_load(AI_CRED_TARGET):
            self.key_status.configure(text="Key saved on this PC.", text_color=GREEN)
        elif os.environ.get("ANTHROPIC_API_KEY"):
            self.key_status.configure(text="Using the ANTHROPIC_API_KEY environment variable.", text_color=GREEN)
        else:
            self.key_status.configure(text="No key saved. That's fine: the free way doesn't need one.", text_color=MUTED)
        target = self.paste_target
        if target is None:
            self.target_label.configure(text="")
        elif target[0] == "revise":
            self.target_label.configure(text="Saves as a new version of '{}'".format(target[1]))
        else:
            self.target_label.configure(text="Saves as new overlay '{}'".format(target[1]))
        busy = self._pending is not None
        for button in (self.gen_btn, self.revise_btn):
            button.configure(state="disabled" if busy else "normal")
        item = self.item(self.pick_var.get())
        has_prev = bool(item) and os.path.exists(self.path_of(item) + ".prev")
        self.undo_btn.configure(state="normal" if has_prev else "disabled")

    def pages_changed(self):
        """New or removed overlays: update the page lists on other pages without a restart."""
        load_custom_overlays(self.app.cfg)
        themes, builder = self.app.pages.get("Themes"), self.app.pages.get("Scene Builder")
        if themes is not None and hasattr(themes, "page_combo"):
            themes.page_combo.configure(values=["(none)"] + list(PAGES))
        if builder is not None and hasattr(builder, "page_combo"):
            builder.page_combo.configure(values=list(PAGES))
        self.refresh()

    def save_key(self):
        key = self.key_var.get().strip()
        if not key.startswith("sk-ant-"):
            messagebox.showwarning("API key", "That does not look like a Claude API key (they start with sk-ant-).")
            return
        if cred_save(key, AI_CRED_TARGET, "claude"):
            self.key_var.set("")
            self.app.flash("Claude API key saved.", GREEN)
        else:
            messagebox.showwarning("API key", "Could not save to Windows Credential Manager. The key will be "
                                              "used until you close the app.")
        self.refresh()

    def forget_key(self):
        cred_clear(AI_CRED_TARGET)
        self.key_var.set("")
        self.refresh()
        self.app.flash("Claude API key removed from this PC.", AMBER)

    def add_art(self):
        paths = filedialog.askopenfilenames(
            title="Pick your art", filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.webp")])
        if not paths:
            return
        self.art_paths = (self.art_paths + list(paths))[:MAX_ART_FILES]
        self.art_label.configure(text=", ".join(os.path.basename(p) for p in self.art_paths), text_color=TEXT)

    def clear_art(self):
        self.art_paths = []
        self.art_label.configure(text="No art: the FoxDen brand is used.", text_color=MUTED)

    # -- generate / revise -------------------------------------------------------

    def start(self, messages, pending, label):
        key = self.api_key()
        if anthropic is None:
            messagebox.showinfo("One more package", "The automatic button needs the anthropic package "
                                                    "(pip install anthropic) and a paid API key.\n\n"
                                                    "To make it for free, use 'Copy request & open Claude' in step 4.")
            return
        if not key:
            messagebox.showinfo("API key", "The automatic button needs a paid API key (bottom of this page).\n\n"
                                           "To make it for free, use 'Copy request & open Claude' in step 4.")
            return
        self._job, self._chars, self._pending = None, 0, pending

        def progress(n):
            self._chars = n

        def work():
            try:
                self._job = ("ok", generate_overlay_html(key, messages, progress))
            except Exception as exc:
                self._job = ("err", ai_error_text(exc))
        threading.Thread(target=work, daemon=True).start()
        self.status.configure(text=label, text_color=AMBER)
        self.refresh()
        self.after(500, self.poll)

    def poll(self):
        if self._job is None:
            text = "Designing..." if self._chars == 0 else "Writing the page... {:,} characters".format(self._chars)
            self.status.configure(text=text, text_color=AMBER)
            self.after(500, self.poll)
            return
        status, value = self._job
        pending, self._pending = self._pending, None
        if status == "err":
            self.status.configure(text="Failed.", text_color=RED)
            messagebox.showwarning("Overlay not made", value)
            self.refresh()
            return
        self.finish(pending, value)

    def finish(self, pending, value):
        """Save a finished page (from the API, a paste or a file), then preview it. True when saved."""
        try:
            name = self.save_result(pending, value)
        except Exception as exc:
            self.status.configure(text="Could not save.", text_color=RED)
            messagebox.showwarning("Overlay not saved", str(exc))
            self.refresh()
            return False
        urls = external_urls(value)
        self.status.configure(text="Saved '{}'.".format(name), text_color=GREEN)
        self.pages_changed()
        self.pick_var.set(name)
        self.refresh()
        if urls:
            messagebox.showwarning("Check this overlay",
                                   "The page links to outside addresses, which overlays should not need:\n\n"
                                   + "\n".join(urls[:8]) + "\n\nPreview it before adding it to OBS, or click Revise "
                                   "and ask it to remove them.")
        self.preview()
        return True

    def save_result(self, pending, html):
        if pending[0] == "revise":
            item = self.item(pending[1])
            path = self.path_of(item)
            if os.path.exists(path):
                shutil.copy2(path, path + ".prev")
            atomic_write_text(path, html)
            return item["name"]
        _, name, kind, assets = pending
        os.makedirs(os.path.join(PAGES_DIR, CUSTOM_DIR, "assets"), exist_ok=True)
        rel = "{}/{}.html".format(CUSTOM_DIR, overlay_slug(name))
        atomic_write_text(os.path.join(PAGES_DIR, rel), html)
        for src, dest in assets:
            shutil.copy2(src, os.path.join(PAGES_DIR, CUSTOM_DIR, "assets", dest))
        items = [i for i in self.items() if i.get("name") != name]
        items.append({"name": name, "file": rel, "kind": kind,
                      "background": OVERLAY_KINDS[kind]["background"],
                      "created": time.strftime("%Y-%m-%d %H:%M")})
        self.app.cfg["custom_overlays"] = items
        save_config(self.app.cfg)
        return name

    def check_new(self, need_brief=True):
        """Validate steps 1-3 for a new overlay. Returns (name, kind, prompt, assets) or None."""
        name = self.name_var.get().strip()
        kind = self.kind_var.get()
        prompt = self.prompt_box.get("1.0", "end").strip()
        if not name:
            messagebox.showinfo("Name it", "Give the overlay a name first (step 1).")
            return None
        if name in PAGES and not self.item(name):
            messagebox.showinfo("Name in use", "'{}' is a built-in page. Pick another name.".format(name))
            return None
        clash = next((i for i in self.items() if i["name"] != name
                      and i["file"].endswith("/" + overlay_slug(name) + ".html")), None)
        if clash:
            messagebox.showinfo("Name in use", "That name saves over '{}'. Pick another name.".format(clash["name"]))
            return None
        if self.item(name) and not messagebox.askyesno("Replace?", "'{}' already exists. Replace it?".format(name)):
            return None
        if kind not in OVERLAY_KINDS:
            messagebox.showinfo("Pick a type", "Choose what kind of overlay this is.")
            return None
        if need_brief and not prompt and not self.art_paths:
            messagebox.showinfo("Describe it", "Describe the overlay, or add some art, first.")
            return None
        assets = []
        if self.embed_var.get():
            slug = overlay_slug(name)
            assets = [(p, "{}_{}{}".format(slug, n + 1, os.path.splitext(p)[1].lower()))
                      for n, p in enumerate(self.art_paths)]
        return name, kind, prompt, assets

    def generate(self):
        checked = self.check_new()
        if not checked:
            return
        name, kind, prompt, assets = checked
        try:
            art = read_art(self.art_paths)
        except (OSError, ValueError) as exc:
            messagebox.showwarning("Art problem", str(exc))
            return
        messages = build_overlay_request(prompt, kind, art, [d for _, d in assets])
        self.start(messages, ("new", name, kind, assets), "Sending to Claude...")

    # -- the free way: copy the request into a Claude chat, paste the page back ---------------

    def to_chat(self, text, target):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()                   # keep the clipboard filled after focus moves to the browser
        self.paste_target = target
        self.paste_box.delete("1.0", "end")
        self.refresh()
        webbrowser.open(CLAUDE_CHAT_URL)
        self.app.flash("Request copied. Paste it into Claude (Ctrl+V), then paste Claude's page back here.", GREEN, 9000)

    def copy_for_chat(self):
        checked = self.check_new()
        if not checked:
            return
        name, kind, prompt, assets = checked
        art_names = [os.path.basename(p) for p in self.art_paths]
        text = build_chat_prompt(prompt, kind, art_names, [d for _, d in assets])
        self.to_chat(text, ("new", name, kind, assets))

    def save_pasted(self):
        target = self.paste_target
        text = self.paste_box.get("1.0", "end").strip()
        if target is None:
            messagebox.showinfo("Copy the request first", "Click 'Copy request & open Claude' (or Revise) first, "
                                                         "so the app knows which overlay this page is for.")
            return
        if not text:
            messagebox.showinfo("Paste the page", "Paste Claude's reply (the HTML code block) into the box first.")
            return
        try:
            html = extract_html(text)
        except ValueError:
            messagebox.showwarning("No page found", "That doesn't contain a full HTML page (it should start with "
                                                    "<!DOCTYPE html> and end with </html>). Use Claude's Copy button "
                                                    "on the code block and paste again.")
            return
        if self.finish(target, html):
            self.paste_target = None
            self.paste_box.delete("1.0", "end")
            self.refresh()

    def import_file(self):
        path = filedialog.askopenfilename(title="Pick an overlay page", filetypes=[("Web page", "*.html *.htm")])
        if not path:
            return
        if not self.name_var.get().strip():
            self.name_var.set(os.path.splitext(os.path.basename(path))[0].replace("_", " ").replace("-", " ").title())
        checked = self.check_new(need_brief=False)
        if not checked:
            return
        name, kind, _, assets = checked
        try:
            with open(path, "r", encoding="utf-8") as f:
                html = extract_html(f.read())
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            messagebox.showwarning("Not imported", "Could not read a page from that file.\n\n{}".format(exc))
            return
        self.finish(("new", name, kind, assets), html)

    def revise(self):
        item = self.item(self.pick_var.get())
        change = self.change_var.get().strip()
        if not item:
            messagebox.showinfo("Pick one", "Pick one of your AI overlays first.")
            return
        if not change:
            messagebox.showinfo("What to change", "Type what to change in the box next to Revise.")
            return
        try:
            with open(self.path_of(item), "r", encoding="utf-8") as f:
                current = f.read()
        except OSError as exc:
            messagebox.showwarning("Missing file", str(exc))
            return
        kind = item.get("kind") if item.get("kind") in OVERLAY_KINDS else list(OVERLAY_KINDS)[0]
        if anthropic is None or not self.api_key():   # the free way: through a Claude chat
            self.to_chat(build_chat_prompt("", kind, previous_html=current, change=change), ("revise", item["name"]))
            self.change_var.set("")
            return
        messages = build_overlay_request("", kind, previous_html=current, change=change)
        self.start(messages, ("revise", item["name"]), "Sending the change to Claude...")
        self.change_var.set("")

    def undo(self):
        item = self.item(self.pick_var.get())
        if not item:
            return
        path = self.path_of(item)
        if not os.path.exists(path + ".prev"):
            return
        os.replace(path + ".prev", path)
        self.app.flash("Went back to the previous version of '{}'.".format(item["name"]), GREEN)
        self.refresh()
        self.refresh_in_obs(item["name"])

    def delete(self):
        item = self.item(self.pick_var.get())
        if not item or not messagebox.askyesno(
                "Delete", "Delete '{}' from this app? Any OBS source using it is left alone.".format(item["name"])):
            return
        for path in (self.path_of(item), self.path_of(item) + ".prev"):
            try:
                os.remove(path)
            except OSError:
                pass
        self.app.cfg["custom_overlays"] = [i for i in self.items() if i is not item]
        save_config(self.app.cfg)
        PAGES.pop(item["name"], None)
        BACKGROUND_PAGES.discard(item["name"])
        self.pick_var.set("")
        self.pages_changed()

    # -- preview and OBS -----------------------------------------------------------

    def url_for(self, name, scene=""):
        theme = theme_for_scene(self.app.cfg, scene) if scene else None
        theme = theme or {}
        return build_page_url(self.app.cfg["settings"], name, theme.get("title") or "FOX HUNT",
                              theme.get("name", ""), theme.get("accent_color") or "#F2793A",
                              theme.get("font", ""), "0")

    def preview(self):
        name = self.pick_var.get()
        if not self.item(name):
            return
        webbrowser.open(self.url_for(name, self.scene_var.get().strip()))

    def refresh_in_obs(self, name):
        session = self.app.session
        if session.connected and "browser" in session.kinds.get(name, ""):
            try:
                session.client.press_input_properties_button(name, "refreshnocache")
            except Exception:
                pass

    def add_to_obs(self):
        app = self.app
        name = self.pick_var.get()
        item = self.item(name)
        if not item:
            messagebox.showinfo("Pick one", "Pick one of your AI overlays first.")
            return
        if not app.need_connection():
            return
        scene = self.scene_var.get().strip()
        if not scene:
            messagebox.showinfo("Pick a scene", "Choose the OBS scene to add it to.")
            return
        url = self.url_for(name, scene)
        client = app.session.client
        try:
            existing = {i["inputName"]: i["inputKind"] for i in client.get_input_list().inputs}
            if name in existing:
                if "browser" not in existing[name]:
                    messagebox.showwarning("Name in use", "'{}' already exists in OBS and is not a browser source.".format(name))
                    return
                client.set_input_settings(name, {"url": url}, True)
                client.press_input_properties_button(name, "refreshnocache")
                app.flash("Updated '{}' in OBS.".format(name), GREEN)
                return
            if not messagebox.askyesno(
                    "Add to OBS",
                    "Add a Browser source named '{}' to the OBS scene '{}'?\n\nIt will sit {} of that scene's other "
                    "sources. Nothing else in OBS is changed.".format(
                        name, scene, "underneath all" if item.get("background") else "on top")):
                return
            made = client.create_input(scene, name, "browser_source",
                                       {"url": url, "width": 1920, "height": 1080, "is_local_file": False}, True)
            if item.get("background"):
                client.set_scene_item_index(scene, made.scene_item_id, 0)
        except Exception as exc:
            app.on_obs_error(exc)
            return
        app.session.refresh()
        app.flash("Added '{}' to '{}'.".format(name, scene), GREEN)


class AppsPage(ctk.CTkFrame):
    """Stream apps from the FoxDen App Kit: chat games and overlays that run next to this app.

    The kit is its own program (app-kit/foxkit.py). This page installs or updates it,
    starts and stops it, lists its apps, and adds an app's overlay to OBS.
    """

    POLL_MS = 3000

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.proc = None
        self.log_file = None
        self.status = None          # last /api/status from the kit, or None when it isn't answering
        self._status_sig = None
        self._busy = False
        self._result = None
        self.dir_var = tk.StringVar(value=app.cfg["settings"].get("app_kit_dir") or APP_KIT_DEFAULT_DIR)

        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Stream Apps", "Games and fun stuff your chat can play with.").pack(
            fill="x", padx=32, pady=(28, 14))

        top = make_card(host)
        top.pack(fill="x", padx=32, pady=8)
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=16)
        self.power_btn = make_button(row, "Turn on", self.power, kind="primary", width=150, height=42)
        self.power_btn.pack(side="left")
        self.kit_status = make_label(row, "", size=14)
        self.kit_status.pack(side="left", padx=16)
        self.more_btn = make_button(row, "More", self.toggle_more, kind="ghost", width=70)
        self.more_btn.pack(side="right")

        # Rarely needed things live behind "More" so the page stays simple.
        self.more = ctk.CTkFrame(top, fg_color="transparent")
        mrow = ctk.CTkFrame(self.more, fg_color="transparent")
        mrow.pack(fill="x", padx=16, pady=(0, 8))
        self.install_btn = make_button(mrow, "Update apps", self.install_kit, width=120)
        self.install_btn.pack(side="left")
        make_button(mrow, "Make a new app", self.new_app, width=130).pack(side="left", padx=8)
        make_button(mrow, "Test page", self.open_dashboard, width=100).pack(side="left")
        frow = ctk.CTkFrame(self.more, fg_color="transparent")
        frow.pack(fill="x", padx=16, pady=(0, 14))
        make_label(frow, "Apps folder", color=MUTED, size=12, width=80).pack(side="left")
        make_entry(frow, self.dir_var, width=380).pack(side="left", padx=(0, 8))
        make_button(frow, "Save", self.save_dir, width=60).pack(side="left")

        self.apps_box = ctk.CTkFrame(host, fg_color="transparent")
        self.apps_box.pack(fill="x", padx=32, pady=(6, 24))
        self.after(self.POLL_MS, self.poll)

    def toggle_more(self):
        if self.more.winfo_ismapped():
            self.more.pack_forget()
            self.more_btn.configure(text="More")
        else:
            self.more.pack(fill="x", padx=4, pady=(0, 6))
            self.more_btn.configure(text="Less")

    def power(self):
        """The one big button: set up (first time), turn on, or turn off."""
        if not (self.kit_dir() / "foxkit.py").exists():
            self._start_after_install = True
            self.install_kit(ask=False)
        else:
            self.toggle_kit()

    # -- paths -------------------------------------------------------------

    def kit_dir(self):
        return Path(self.dir_var.get().strip() or APP_KIT_DEFAULT_DIR)

    def kit_port(self):
        try:
            with open(self.kit_dir() / "config.json", "r", encoding="utf-8") as f:
                return int(json.load(f).get("port", 8765))
        except Exception:
            return 8765

    def base_url(self):
        return "http://127.0.0.1:{}".format(self.kit_port())

    def save_dir(self):
        self.app.cfg["settings"]["app_kit_dir"] = self.dir_var.get().strip()
        self.app.save_cfg()
        self.app.flash("Saved the App Kit folder.", GREEN)
        self.refresh()

    # -- start / stop ------------------------------------------------------

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def toggle_kit(self):
        if self.running():
            self.stop_kit()
        else:
            self.start_kit()
        self.refresh()

    def start_kit(self):
        script = self.kit_dir() / "foxkit.py"
        if not script.exists():
            messagebox.showinfo("Not set up yet", "Click 'Turn on' to set up the stream apps first.")
            return
        if self.status is not None:
            self.app.flash("The stream apps are already on.", AMBER)
            return
        args = [sys.executable, str(script)]
        channel = (self.app.cfg["settings"].get("twitch_name") or "").strip().lstrip("@#")
        if channel:
            args += ["--channel", channel.lower()]
        (self.kit_dir() / "data").mkdir(exist_ok=True)
        self.log_file = open(self.kit_dir() / "data" / "kit.log", "a", encoding="utf-8")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.proc = subprocess.Popen(args, cwd=str(self.kit_dir()), stdout=self.log_file,
                                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         creationflags=flags,
                                         env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
        except Exception as exc:
            messagebox.showerror("Could not start", "The App Kit didn't start:\n{}".format(exc))
            return
        self.app.flash("Turning on stream apps...", GREEN)

    def stop_kit(self):
        if self.running():
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
        self.proc = None
        if self.log_file:
            self.log_file.close()
            self.log_file = None
        self.status = None

    def restart_kit(self):
        if self.running():
            self.stop_kit()
            self.after(800, self.start_kit)

    # -- status polling (in a thread so the window never freezes) ----------

    def poll(self):
        if not self._busy and (self.running() or self.app.current_page == "Stream Apps"):
            self._busy = True
            url = self.base_url() + "/api/status"

            def work():
                try:
                    with urllib.request.urlopen(url, timeout=2) as resp:
                        self._result = ("ok", json.loads(resp.read().decode("utf-8")))
                except Exception:
                    self._result = ("down", None)
            threading.Thread(target=work, daemon=True).start()
            self.after(250, self.poll_result)
        self.after(self.POLL_MS, self.poll)

    def poll_result(self):
        if self._result is None:
            self.after(250, self.poll_result)
            return
        kind, data = self._result
        self._result = None
        self._busy = False
        self.status = data if kind == "ok" else None
        self.refresh()

    # -- install / update --------------------------------------------------

    def install_kit(self, ask=True):
        dest = self.kit_dir()
        if ask and not messagebox.askyesno("Update apps", "Download the newest version of the stream apps?\n\n"
                                           "Your points, settings and your own apps are kept."):
            return
        self.install_btn.configure(state="disabled", text="Downloading...")
        self.power_btn.configure(state="disabled", text="Setting up...")
        self._install = None

        def work():
            try:
                self._install = ("ok", download_app_kit(dest))
            except Exception as exc:
                self._install = ("err", str(exc))
        threading.Thread(target=work, daemon=True).start()
        self.after(300, self.install_done)

    def install_done(self):
        if self._install is None:
            self.after(300, self.install_done)
            return
        kind, info = self._install
        self.install_btn.configure(state="normal", text="Update apps")
        self.power_btn.configure(state="normal")
        start = getattr(self, "_start_after_install", False)
        self._start_after_install = False
        if kind == "err":
            messagebox.showerror("Couldn't download", "Nothing was changed. Check your internet and try again.\n\n{}".format(info))
            self.refresh()
            return
        self.app.flash("Stream apps are up to date.", GREEN, 6000)
        if start:
            self.start_kit()
        else:
            self.restart_kit()
        self.refresh()

    # -- other buttons -----------------------------------------------------

    def open_dashboard(self):
        if self.status is None:
            messagebox.showinfo("Turn on first", "Click 'Turn on' first.")
            return
        webbrowser.open(self.base_url() + "/")

    def new_app(self):
        if not (self.kit_dir() / "new_app.py").exists():
            messagebox.showinfo("Not set up yet", "Click 'Turn on' first.")
            return
        dialog = ctk.CTkInputDialog(text="Name for the new app (for example: Tank Vote)", title="New app")
        name = (dialog.get_input() or "").strip()
        if not name:
            return
        app_id = "-".join("".join(c if c.isalnum() else " " for c in name.lower()).split())[:40]
        if len(app_id) < 2:
            messagebox.showinfo("New app", "Use at least two letters or numbers in the name.")
            return
        try:
            out = subprocess.run([sys.executable, "new_app.py", app_id, name], cwd=str(self.kit_dir()),
                                 capture_output=True, text=True, timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as exc:
            messagebox.showerror("New app", str(exc))
            return
        if out.returncode != 0:
            messagebox.showerror("New app", (out.stderr or out.stdout).strip())
            return
        self.app.flash("Made '{}'. Ask Claude to fill it in, then turn the apps off and on.".format(name), GREEN, 8000)
        self.restart_kit()

    def add_to_obs(self, item):
        app = self.app
        if not app.need_connection():
            return
        scene = app.session.active_scene
        if not scene:
            messagebox.showinfo("Pick a scene", "Switch OBS to the scene you want it on, then try again.")
            return
        source = "App: {}".format(item["name"])
        overlay = item.get("overlay") or {}
        url = self.base_url() + overlay.get("url", "/apps/{}/".format(item["id"]))
        client = app.session.client
        try:
            existing = {i["inputName"] for i in client.get_input_list().inputs}
            if source in existing:
                client.set_input_settings(source, {"url": url, "is_local_file": False}, True)
                app.flash("{} is already on that scene.".format(item["name"]), AMBER)
                return
            if not messagebox.askyesno("Show on stream", "Add {} to your '{}' scene in OBS?\n\n"
                                       "Nothing else in OBS is changed.".format(item["name"], scene)):
                return
            client.create_input(scene, source, "browser_source",
                                {"url": url, "width": int(overlay.get("width", 1920)),
                                 "height": int(overlay.get("height", 1080)), "is_local_file": False}, True)
        except Exception as exc:
            app.on_obs_error(exc)
            return
        app.session.refresh()
        app.flash("{} is now on '{}'.".format(item["name"], scene), GREEN)

    def run_action(self, item, action):
        label = action.get("label") or action["name"]
        if action["name"].startswith("reset") and not messagebox.askyesno(label, "Run '{}'? This can't be undone.".format(label)):
            return
        url = "{}/api/apps/{}/action".format(self.base_url(), item["id"])
        body = json.dumps({"name": action["name"]}).encode("utf-8")

        def work():
            try:
                req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=3).read()
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()
        self.app.flash("{}: done".format(label), GREEN)

    # -- drawing -----------------------------------------------------------

    def refresh(self):
        installed = (self.kit_dir() / "foxkit.py").exists()
        if self.status is not None:
            twitch = self.status.get("status", {}).get("twitch", "")
            tiktok = self.status.get("status", {}).get("tiktok", "")
            if "reading" in twitch:
                text, color = "On. Watching your chat.", GREEN
            elif twitch.startswith("off"):
                text, color = "On, but add your Twitch name in Settings so it can see chat.", AMBER
            else:
                text, color = "On. Connecting to chat...", AMBER
            if "connected" in tiktok:
                text = text.replace("your chat", "Twitch and TikTok")
            self.power_btn.configure(text="Turn off" if self.running() else "On",
                                     state="normal" if self.running() else "disabled",
                                     fg_color=CARD2, hover_color=BORDER, text_color=TEXT)
            self.kit_status.configure(text=text, text_color=color)
        elif self.running():
            self.power_btn.configure(text="Turn off", state="normal", fg_color=CARD2, hover_color=BORDER, text_color=TEXT)
            self.kit_status.configure(text="Turning on...", text_color=AMBER)
        else:
            self.power_btn.configure(text="Turn on", state="normal", fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                     text_color=ON_ACCENT)
            self.kit_status.configure(
                text="Off" if installed else "Off. Click Turn on to set up your stream apps.", text_color=MUTED)

        apps = (self.status or {}).get("apps", [])
        sig = json.dumps(apps, sort_keys=True)
        if sig == self._status_sig:
            return
        self._status_sig = sig
        for child in self.apps_box.winfo_children():
            child.destroy()
        if not apps:
            return
        for item in apps:
            card = make_card(self.apps_box)
            card.pack(fill="x", pady=6)
            head = ctk.CTkFrame(card, fg_color="transparent")
            head.pack(fill="x", padx=16, pady=(14, 0))
            make_label(head, item.get("name", item["id"]), size=16, bold=True).pack(side="left")
            make_button(head, "Show on stream", lambda i=item: self.add_to_obs(i), kind="primary",
                        width=150).pack(side="right")
            if item.get("description"):
                make_label(card, item["description"], color=MUTED, size=13, wraplength=640,
                           justify="left").pack(anchor="w", padx=16, pady=(2, 0))
            viewer_cmds = [c.get("cmd", "").split()[0] for c in item.get("commands", []) if not c.get("mod")]
            if viewer_cmds:
                make_label(card, "Viewers type " + "  ".join(viewer_cmds), size=13).pack(anchor="w", padx=16, pady=(6, 0))
            actions = [a for a in item.get("actions", []) if not a["name"].startswith("reset")]
            if actions:
                row = ctk.CTkFrame(card, fg_color="transparent")
                row.pack(fill="x", padx=16, pady=(10, 0))
                for action in actions:
                    make_button(row, action.get("label") or action["name"],
                                lambda i=item, a=action: self.run_action(i, a)).pack(side="left", padx=(0, 8))
            if item.get("error"):
                make_label(card, "Something went wrong in this app. Ask Claude to take a look.", color=RED,
                           size=12).pack(anchor="w", padx=16, pady=(8, 0))
            ctk.CTkFrame(card, fg_color="transparent", height=12, width=1).pack()


def download_app_kit(dest):
    """Fetch app-kit/kit-manifest.json from the update repo and install the files it lists.

    Every file is checked against its sha256 before anything is written. Kit files are
    replaced; an app folder is only added when it isn't there yet, so your own edits,
    config.json and data/ (points) are never touched.
    """
    def fetch(url, limit):
        req = urllib.request.Request(url, headers={"User-Agent": "FoxDenSwitcher/" + VERSION})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read(limit)

    manifest = json.loads(fetch(APP_KIT_BASE_URL + "kit-manifest.json", 1_000_000).decode("utf-8"))
    files = {}
    for entry in manifest["files"]:
        rel = entry["path"]
        if rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
            raise ValueError("Unsafe path in kit manifest: " + rel)
        data = fetch(APP_KIT_BASE_URL + rel, 5_000_000)
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("{} didn't match its checksum. GitHub may still be updating; try again in a few minutes.".format(rel))
        files[rel] = data
    dest = Path(dest)
    existing_apps = {p.name for p in (dest / "apps").iterdir()} if (dest / "apps").exists() else set()
    new_apps = set()
    for rel, data in files.items():
        parts = Path(rel).parts
        if parts[0] == "apps":
            if parts[1] in existing_apps:
                continue
            new_apps.add(parts[1])
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
    return {"version": manifest.get("version", "?"), "new_apps": len(new_apps)}


class SettingsPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.apply_var = tk.BooleanVar(value=app.cfg["settings"]["apply_on_switch"])
        self.follow_var = tk.BooleanVar(value=app.cfg["settings"]["follow_obs"])
        self.host_var = tk.StringVar(value=str(app.cfg["obs"]["host"]))
        self.port_var = tk.StringVar(value=str(app.cfg["obs"]["port"]))

        host = ctk.CTkScrollableFrame(self, fg_color=BG)   # scrolls when the window is small
        host.pack(fill="both", expand=True)
        host.grid_columnconfigure(0, weight=1)
        page_header(host, "Settings", "How themes are applied, and where OBS lives.").grid(
            row=0, column=0, sticky="ew", padx=32, pady=(28, 14))

        behaviour = make_card(host)
        behaviour.grid(row=1, column=0, sticky="ew", padx=32, pady=8)
        make_label(behaviour, "Theme behavior", size=15, bold=True).pack(anchor="w", padx=16, pady=(14, 8))
        ctk.CTkSwitch(
            behaviour, text="Apply a scene's theme when I switch to it from this app",
            variable=self.apply_var, command=self.save_settings, progress_color=ACCENT,
            text_color=TEXT).pack(anchor="w", padx=16, pady=4)
        ctk.CTkSwitch(
            behaviour, text="Follow OBS: apply a scene's theme whenever OBS changes to that scene",
            variable=self.follow_var, command=self.save_settings, progress_color=ACCENT,
            text_color=TEXT).pack(anchor="w", padx=16, pady=4)
        make_label(
            behaviour,
            "Follow OBS also reacts to switches you make inside OBS itself or from Stream Deck.\n"
            "It restyles sources automatically, so leave it off while you are live unless you want that.",
            color=MUTED, size=12, justify="left").pack(anchor="w", padx=16, pady=(4, 14))

        conn = make_card(host)
        conn.grid(row=2, column=0, sticky="ew", padx=32, pady=8)
        make_label(conn, "OBS connection", size=15, bold=True).pack(anchor="w", padx=16, pady=(14, 8))
        row = ctk.CTkFrame(conn, fg_color="transparent")
        row.pack(fill="x", padx=16)
        make_label(row, "Address", color=MUTED, width=70).pack(side="left")
        make_entry(row, self.host_var, width=160).pack(side="left", padx=(0, 12))
        make_label(row, "Port", color=MUTED, width=40).pack(side="left")
        make_entry(row, self.port_var, width=90).pack(side="left", padx=(0, 12))
        make_button(row, "Save", self.save_connection, width=80).pack(side="left")
        make_label(conn, "Changes apply the next time you click Connect. The password is only kept if you tick Remember (top bar).",
                   color=MUTED, size=12).pack(anchor="w", padx=16, pady=(8, 14))

        handles = make_card(host)
        handles.grid(row=3, column=0, sticky="ew", padx=32, pady=8)
        make_label(handles, "Names shown on Starting Soon pages", size=15, bold=True).pack(
            anchor="w", padx=16, pady=(14, 8))
        self.twitch_var = tk.StringVar(value=app.cfg["settings"].get("twitch_name", ""))
        self.tiktok_var = tk.StringVar(value=app.cfg["settings"].get("tiktok_name", ""))
        hrow = ctk.CTkFrame(handles, fg_color="transparent")
        hrow.pack(fill="x", padx=16, pady=(0, 6))
        make_label(hrow, "Twitch", color=MUTED, width=60).pack(side="left")
        make_entry(hrow, self.twitch_var, width=170).pack(side="left", padx=(0, 12))
        make_label(hrow, "TikTok", color=MUTED, width=60).pack(side="left")
        make_entry(hrow, self.tiktok_var, width=170).pack(side="left", padx=(0, 12))
        make_button(hrow, "Save", self.save_handles, width=80).pack(side="left")
        make_label(handles, "Leave one empty to hide it. Links are built when you click Fill link on the Themes page.",
                   color=MUTED, size=12).pack(anchor="w", padx=16, pady=(0, 14))

        upd = make_card(host)
        upd.grid(row=4, column=0, sticky="ew", padx=32, pady=8)
        make_label(upd, "Updates", size=15, bold=True).pack(anchor="w", padx=16, pady=(14, 4))
        make_label(upd, "Installed version: v{}".format(VERSION), color=MUTED).pack(anchor="w", padx=16)
        self.upd_url_var = tk.StringVar(value=app.cfg["settings"].get("update_url", "") or DEFAULT_UPDATE_URL)
        self.upd_auto_var = tk.BooleanVar(value=bool(app.cfg["settings"].get("auto_update_check", True)))
        urow = ctk.CTkFrame(upd, fg_color="transparent")
        urow.pack(fill="x", padx=16, pady=(8, 4))
        make_label(urow, "Update link", color=MUTED, width=80).pack(side="left")
        make_entry(urow, self.upd_url_var, width=470, placeholder="https://.../foxden-update.json").pack(side="left")
        make_button(urow, "Save", self.save_updates, width=80).pack(side="left", padx=10)
        ctk.CTkSwitch(upd, text="Check for updates automatically when the app starts (it only tells you, never installs by itself)",
                      variable=self.upd_auto_var, command=self.save_updates, progress_color=ACCENT,
                      text_color=TEXT).pack(anchor="w", padx=16, pady=(4, 4))
        brow = ctk.CTkFrame(upd, fg_color="transparent")
        brow.pack(fill="x", padx=16, pady=(4, 4))
        self.check_btn = make_button(brow, "Check for updates", self.check_updates, kind="primary", width=170)
        self.check_btn.pack(side="left")
        self.install_btn = make_button(brow, "Install update", self.install_update, width=140)
        make_button(brow, "Restore previous version", self.restore_backup, width=190).pack(side="right")
        self.upd_status = make_label(upd, "", color=MUTED, wraplength=720, justify="left")
        self.upd_status.pack(anchor="w", padx=16, pady=(2, 2))
        # changelog box: only shown while an update is available
        self.cl_frame = ctk.CTkFrame(upd, fg_color=ACCENT_SOFT, corner_radius=10, border_width=1, border_color=ACCENT)
        self.cl_title = make_label(self.cl_frame, "", size=14, bold=True, color=ACCENT)
        self.cl_title.pack(anchor="w", padx=20, pady=(10, 2))
        self.cl_body = make_label(self.cl_frame, "", color=TEXT, wraplength=680, justify="left")
        self.cl_body.pack(anchor="w", padx=20, pady=(0, 10))
        self.upd_last = make_label(upd, "", color=MUTED, size=12)
        self.upd_last.pack(anchor="w", padx=16, pady=(0, 4))
        make_label(make_more(upd, "What installing does")[1], "Installing keeps your config.json and themes, saves a copy of every file it replaces in a "
                        "'backups' folder next to the app, and checks each download against its fingerprint. "
                        "Restart the app afterwards. Only use an update link you control: an update can replace the app's code. "
                        "If a new version misbehaves, 'Restore previous version' puts the last backup back.",
                   color=MUTED, size=12, wraplength=720,
                   justify="left").pack(anchor="w", padx=16, pady=(0, 14))
        self.update_info = None
        self._upd_result = None
        self.show_last_checked()

        about = make_card(host)
        about.grid(row=5, column=0, sticky="ew", padx=32, pady=8)
        make_label(about, "About", size=15, bold=True).pack(anchor="w", padx=16, pady=(14, 4))
        tray = ("Closing the window keeps the app running in the system tray."
                if pystray is not None else
                "Tip: pip install pystray pillow lets the app hide in the system tray when you close it.")
        make_label(about, "FoxDen Switcher v{}   |   {}".format(VERSION, tray), color=MUTED).pack(
            anchor="w", padx=16, pady=(0, 6))
        make_button(about, "Disconnect & Quit", app.quit_app, kind="danger", width=170).pack(
            anchor="w", padx=16, pady=(4, 14))

    def refresh(self):
        pass

    def save_settings(self):
        self.app.cfg["settings"]["apply_on_switch"] = bool(self.apply_var.get())
        self.app.cfg["settings"]["follow_obs"] = bool(self.follow_var.get())
        self.app.save_cfg()

    # ---- updates ------------------------------------------------------
    ALLOWED_EXT = {".pyw", ".py", ".html", ".png", ".txt", ".css", ".js", ".jpg", ".webp", ".gif", ".svg"}

    @staticmethod
    def ver_tuple(text):
        parts = []
        for piece in str(text).strip().lstrip("vV").split("."):
            digits = "".join(ch for ch in piece if ch.isdigit())
            parts.append(int(digits) if digits else 0)
        return tuple(parts)

    def show_last_checked(self):
        last = self.app.cfg["settings"].get("last_update_check", "")
        self.upd_last.configure(text="Last checked: {}".format(last) if last else "Not checked yet.")

    def save_updates(self):
        url = self.upd_url_var.get().strip()
        self.app.cfg["settings"]["update_url"] = "" if url == DEFAULT_UPDATE_URL else url
        self.app.cfg["settings"]["auto_update_check"] = bool(self.upd_auto_var.get())
        if self.app.save_cfg():
            self.app.flash("Saved update settings", GREEN)

    def check_updates(self, silent=False):
        url = self.upd_url_var.get().strip() or DEFAULT_UPDATE_URL
        if not url:
            if not silent:
                self.upd_status.configure(text="Paste your update link above first.", text_color=AMBER)
            return
        if not url.lower().startswith("https://"):
            if not silent:
                self.upd_status.configure(text="The update link must start with https://", text_color=RED)
            return
        self.save_updates() if not silent else None
        self.install_btn.pack_forget()
        self.cl_frame.pack_forget()
        self.check_btn.configure(state="disabled", text="Checking...")
        self.upd_status.configure(text="Checking...", text_color=MUTED)
        self._upd_result = None
        self._upd_silent = silent

        def work():
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "FoxDenSwitcher/" + VERSION})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read(1_000_000).decode("utf-8"))
                if "version" not in data:
                    raise ValueError("The update link did not contain a version.")
                self._upd_result = ("ok", data)
            except Exception as exc:
                self._upd_result = ("err", str(exc))
        threading.Thread(target=work, daemon=True).start()
        self.after(300, self.poll_update_check)

    def poll_update_check(self):
        if self._upd_result is None:
            self.after(300, self.poll_update_check)
            return
        kind, payload = self._upd_result
        self.check_btn.configure(state="normal", text="Check for updates")
        silent = getattr(self, "_upd_silent", False)
        if kind == "err":
            if not silent:
                self.upd_status.configure(text="Could not check: {}".format(payload), text_color=RED)
            return
        self.app.cfg["settings"]["last_update_check"] = time.strftime("%Y-%m-%d %H:%M")
        self.app.save_cfg()
        self.show_last_checked()
        newer = self.ver_tuple(payload["version"]) > self.ver_tuple(VERSION)
        if newer:
            self.update_info = payload
            notes = payload.get("notes", "")
            if isinstance(notes, (list, tuple)):
                notes = "\n".join("\u2022 " + str(n).strip() for n in notes if str(n).strip())
            notes = str(notes).strip()[:1500]
            self.upd_status.configure(
                text="Update available: v{} (you have v{}).".format(payload["version"], VERSION), text_color=GREEN)
            self.cl_title.configure(text="What's new in v{}".format(payload["version"]))
            self.cl_body.configure(text=notes or "No changelog was provided for this update.")
            self.cl_frame.pack(anchor="w", padx=16, pady=(4, 6), fill="x", before=self.upd_last)
            self.install_btn.pack(side="left", padx=10)
            if silent:
                self.app.flash("Update available: v{} (Settings > Updates)".format(payload["version"]), AMBER, 12000)
        elif not silent:
            self.upd_status.configure(text="You're up to date (v{}).".format(VERSION), text_color=GREEN)

    def install_update(self):
        info = self.update_info
        if not info:
            return
        files = info.get("files") or []
        if not files:
            messagebox.showinfo("Update", "This update has no files listed.")
            return
        base = Path(HERE).resolve()
        plan = []
        for f in files:
            rel = str(f.get("path", "")).replace("\\", "/")
            target = (base / rel).resolve()
            ok = (rel and not rel.startswith("/") and ".." not in Path(rel).parts and
                  base in target.parents and target.suffix.lower() in self.ALLOWED_EXT and
                  target.name.lower() != "config.json" and
                  str(f.get("url", "")).lower().startswith("https://") and len(str(f.get("sha256", ""))) == 64)
            if not ok:
                messagebox.showerror("Update refused", "The update lists a file this app won't install:\n{}".format(rel or "(empty)"))
                return
            plan.append((rel, target, f["url"], str(f["sha256"]).lower()))
        names = "\n".join("  " + p[0] for p in plan[:15]) + ("\n  ..." if len(plan) > 15 else "")
        if not messagebox.askyesno(
                "Install update",
                "Install v{}?\n\nThese files on this computer will be replaced (a copy of each is saved in "
                "backups\\v{} next to the app):\n{}\n\nYour config.json is not touched.".format(
                    info["version"], VERSION, names)):
            return
        self.install_btn.configure(state="disabled")
        self.upd_status.configure(text="Downloading... (you can keep using the app)", text_color=MUTED)
        self._dl_result = None

        def work():
            try:
                blobs = []
                for rel, target, url, digest in plan:
                    req = urllib.request.Request(url, headers={"User-Agent": "FoxDenSwitcher/" + VERSION})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        data = resp.read(50_000_000)
                    if hashlib.sha256(data).hexdigest() != digest:
                        raise ValueError("{} did not match its fingerprint, nothing was changed.".format(rel))
                    blobs.append((rel, target, data))
                self._dl_result = ("ok", blobs)
            except Exception as exc:
                self._dl_result = ("err", str(exc))
        threading.Thread(target=work, daemon=True).start()
        self.after(300, lambda: self.poll_install(info))

    def poll_install(self, info):
        if self._dl_result is None:
            self.after(300, lambda: self.poll_install(info))
            return
        kind, payload = self._dl_result
        if kind == "err":
            self.install_btn.configure(state="normal")
            self.upd_status.configure(text="Update failed: {}".format(payload), text_color=RED)
            return
        base = Path(HERE).resolve()
        try:
            backup = base / "backups" / ("v" + VERSION)
            for rel, target, data in payload:
                if target.exists():
                    dest = backup / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, dest)
            backup.mkdir(parents=True, exist_ok=True)   # the folder may not exist yet if every file in the update is new
            # marker: if the PC dies before this finishes, the next start puts the backup back
            atomic_write_text(UPDATE_PENDING_PATH, json.dumps({"from": VERSION, "to": info["version"], "backup": str(backup)}))
            for rel, target, data in payload:
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(target.name + ".new")
                with open(tmp, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, target)
            os.remove(UPDATE_PENDING_PATH)
        except Exception as exc:
            self.install_btn.configure(state="normal")
            self.upd_status.configure(text="Update failed: {}. Use 'Restore previous version' if the app misbehaves.".format(exc),
                                      text_color=RED)
            return
        self.install_btn.pack_forget()
        self.cl_frame.pack_forget()
        self.install_btn.configure(state="normal")
        self.update_info = None
        self.auto_close_after_update(info["version"], 5)

    def auto_close_after_update(self, version, seconds):
        """The new code only loads on a fresh start, so close the app by itself and let the user reopen it."""
        if seconds <= 0:
            self.app.quit_app()
            return
        self.upd_status.configure(
            text="Updated to v{}. Closing in {}... then open the app again.".format(version, seconds),
            text_color=GREEN)
        self.after(1000, lambda: self.auto_close_after_update(version, seconds - 1))

    def restore_backup(self):
        base = Path(HERE).resolve()
        root = base / "backups"
        versions = [d for d in root.iterdir() if d.is_dir() and d.name.startswith("v")] if root.is_dir() else []
        if not versions:
            messagebox.showinfo("Restore", "There are no backups yet. A backup is made each time you install an update.")
            return
        latest = max(versions, key=lambda d: d.stat().st_mtime)   # newest backup by date (version numbers are not a safe order)
        files = [f for f in latest.rglob("*") if f.is_file() and f.suffix.lower() in self.ALLOWED_EXT]
        if not files:
            messagebox.showinfo("Restore", "The backup {} has no files in it.".format(latest.name))
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if not messagebox.askyesno(
                "Restore previous version",
                "Put the files from backups\\{} back ({} files)?\n\nThe versions that are there now are first "
                "saved in backups\\before_restore_{}. Your config.json is not touched.".format(
                    latest.name, len(files), stamp)):
            return
        try:
            safe = root / ("before_restore_" + stamp)
            for f in files:
                rel = f.relative_to(latest)
                target = (base / rel).resolve()
                if base not in target.parents:
                    raise ValueError("unsafe path in backup: {}".format(rel))
                if target.exists():
                    (safe / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, safe / rel)
            for f in files:
                rel = f.relative_to(latest)
                target = base / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(target.name + ".new")
                shutil.copy2(f, tmp)
                os.replace(tmp, target)
        except Exception as exc:
            messagebox.showerror("Restore failed", str(exc))
            return
        self.upd_status.configure(text="Restored {}. Close the app fully and open it again.".format(latest.name),
                                  text_color=GREEN)
        messagebox.showinfo("Restored", "Restored the files from {}.\n\nClose the app fully (Disconnect & Quit) "
                            "and open it again.".format(latest.name))

    def save_handles(self):
        self.app.cfg["settings"]["twitch_name"] = self.twitch_var.get().strip()
        self.app.cfg["settings"]["tiktok_name"] = self.tiktok_var.get().strip()
        if self.app.save_cfg():
            self.app.flash("Saved names", GREEN)

    def save_connection(self):
        host = self.host_var.get().strip() or "localhost"
        try:
            port = int(self.port_var.get().strip())
        except ValueError:
            messagebox.showwarning("Port problem", "The port must be a number, like 4455.")
            return
        self.app.cfg["obs"]["host"] = host
        self.app.cfg["obs"]["port"] = port
        if self.app.save_cfg():
            self.app.flash("Saved OBS address", GREEN)


# ------------------------------------------------------------------- app ----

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
        threading.Thread(target=self.clip_worker, daemon=True).start()

        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Auto Clipper", "Catches your best moments while you stream. Nothing is ever posted.").pack(
            fill="x", padx=32, pady=(28, 14))
        # The Auto Clipper is its own app in its own folder now. This page only opens it, so the two never
        # clip the same moment twice and this folder stays free of clipper files.
        self.launcher_only = True
        card = make_card(host)
        card.pack(fill="x", padx=32, pady=8)
        make_label(card, "The Auto Clipper is its own app now", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        self.launch_lbl = make_label(card, "", size=12, color=MUTED, wraplength=760, justify="left")
        self.launch_lbl.pack(anchor="w", padx=20, pady=(0, 10))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 20))
        self.launch_btn = make_button(row, "\u2702  Open Auto Clipper", self.open_clipper_app, kind="primary",
                                      width=220, height=46)
        self.launch_btn.pack(side="left")
        make_button(row, "Open clips folder", self.open_clips_folder, width=170, height=46).pack(side="left", padx=10)
        self.update_launcher()
        return

        # -- status + big buttons
        c0 = make_card(host)
        c0.pack(fill="x", padx=32, pady=8)
        self.status_lbl = make_label(c0, "", size=12, color=MUTED, justify="left", wraplength=760)
        self.status_lbl.pack(anchor="w", padx=20, pady=(12, 6))
        row = ctk.CTkFrame(c0, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(4, 18))
        self.start_btn = make_button(row, "Start auto clipping", self.toggle, kind="primary", width=190, height=42)
        self.start_btn.pack(side="left")
        make_button(row, "\u2702  Clip that!", self.clip_now, kind="purple", width=150, height=42).pack(side="left", padx=10)
        make_button(row, "Open clips folder", self.open_folder, width=150, height=42).pack(side="left")
        self.mic_lbl = make_label(row, "", size=12, color=MUTED)
        self.mic_lbl.pack(side="left", padx=20)

        # -- triggers
        c1 = make_card(host)
        c1.pack(fill="x", padx=32, pady=8)
        make_label(c1, "What makes a clip", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        self.chat_var = tk.BooleanVar(value=s["enabled_chat"])
        self.audio_var = tk.BooleanVar(value=s["enabled_audio"])
        self.cmd_var = tk.BooleanVar(value=s["chat_command"])
        for text, var in (("Twitch chat suddenly gets busy (uses the Twitch name in Settings, read only)", self.chat_var),
                          ("You suddenly get loud on your mic (yelling, laughing)", self.audio_var),
                          ("A viewer types !clip in Twitch chat", self.cmd_var)):
            ctk.CTkCheckBox(c1, text=text, variable=var, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                            text_color=TEXT, command=self.save).pack(anchor="w", padx=20, pady=3)
        make_label(c1, "Your own OBS 'Save Replay' hotkey or Stream Deck button also makes a clip.",
                   size=12, color=MUTED).pack(anchor="w", padx=20, pady=(2, 4))
        ctk.CTkFrame(c1, fg_color="transparent", height=6).pack()
        g = ctk.CTkFrame(make_more(c1, "Fine-tune what it listens to")[1], fg_color="transparent")
        g.pack(fill="x", padx=12, pady=(0, 12))
        self.sens_var = tk.StringVar(value=s["sensitivity"])
        self.mic_var = tk.StringVar(value=s["mic_input"] or "(first mic found)")
        make_label(g, "Sensitivity", color=MUTED, size=12).grid(row=0, column=0, sticky="w", pady=3)
        make_combo(g, self.sens_var, list(clipper.SENSITIVITY), width=160).grid(row=0, column=1, sticky="w", padx=10)
        make_label(g, "Mic to watch", color=MUTED, size=12).grid(row=1, column=0, sticky="w", pady=3)
        self.mic_combo = make_combo(g, self.mic_var, ["(first mic found)"], width=260)
        self.mic_combo.grid(row=1, column=1, sticky="w", padx=10)
        self.sens_var.trace_add("write", lambda *a: self.save())
        self.mic_var.trace_add("write", lambda *a: self.save())

        # -- clip shape
        c2 = make_card(host)
        c2.pack(fill="x", padx=32, pady=8)
        make_label(c2, "Clip settings", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        make_label(c2, "Shape (1080 x 1920 vertical), facecam, clip length and the clips folder. Set once and forget.",
                   size=12, color=MUTED).pack(anchor="w", padx=20, pady=(0, 8))
        c2body = make_more(c2, "Show clip settings")[1]
        self.layout_var = tk.StringVar(value=s["layout"])
        for name, hint in clipper.LAYOUTS.items():
            ctk.CTkRadioButton(c2body, text="{}: {}".format(name, hint), variable=self.layout_var, value=name,
                               fg_color=ACCENT, text_color=TEXT, command=self.save).pack(anchor="w", padx=12, pady=3)
        cam = ctk.CTkFrame(c2body, fg_color="transparent")
        cam.pack(fill="x", padx=12, pady=(6, 2))
        make_label(cam, "Facecam box %", color=MUTED, size=12).pack(side="left")
        self.cam_vars = []
        for label, value in zip(("left", "top", "width", "height"), s["cam_rect"]):
            var = tk.StringVar(value=str(round(float(value) * 100, 1)))
            self.cam_vars.append(var)
            make_label(cam, label, color=MUTED, size=11).pack(side="left", padx=(10, 2))
            make_entry(cam, var, width=52).pack(side="left")
        cam2 = ctk.CTkFrame(c2body, fg_color="transparent")
        cam2.pack(fill="x", padx=12, pady=(4, 2))
        self.cam_src_var = tk.StringVar(value="")
        self.cam_combo = make_combo(cam2, self.cam_src_var, [""], width=240)
        self.cam_combo.pack(side="left")
        make_button(cam2, "Read facecam box from OBS", self.read_cam, width=210).pack(side="left", padx=10)
        make_label(cam2, "pick your camera source, it's read from the scene on air", color=MUTED,
                   size=11).pack(side="left")
        t = ctk.CTkFrame(c2body, fg_color="transparent")
        t.pack(fill="x", padx=12, pady=(8, 2))
        self.before_var = tk.StringVar(value=str(s["seconds_before"]))
        self.after_var = tk.StringVar(value=str(s["seconds_after"]))
        self.cool_var = tk.StringVar(value=str(s["cooldown"]))
        for label, var in (("Seconds before the moment", self.before_var), ("after", self.after_var),
                           ("Min. seconds between auto clips", self.cool_var)):
            make_label(t, label, color=MUTED, size=12).pack(side="left", padx=(0, 4))
            make_entry(t, var, width=50).pack(side="left", padx=(0, 14))
        f = ctk.CTkFrame(c2body, fg_color="transparent")
        f.pack(fill="x", padx=12, pady=(10, 18))
        self.out_var = tk.StringVar(value=s["out_dir"] or clipper.default_out_dir())
        make_label(f, "Clips folder", color=MUTED, size=12).pack(side="left", padx=(0, 6))
        make_entry(f, self.out_var, width=420).pack(side="left")
        make_button(f, "Browse", self.pick_folder, width=80).pack(side="left", padx=8)
        make_button(f, "Save", self.save_clicked, width=70).pack(side="left")

        # -- old recordings
        c3 = make_card(host)
        c3.pack(fill="x", padx=32, pady=8)
        make_label(c3, "Clip an old recording", bold=True).pack(anchor="w", padx=20, pady=(18, 4))
        make_label(c3, "Pick a stream recording (mp4, mkv, flv). The loudest moments compared with the rest of "
                       "the stream become vertical clips. A 3-hour stream takes a few minutes.",
                   color=MUTED, size=12, wraplength=760, justify="left").pack(anchor="w", padx=20)
        r3 = ctk.CTkFrame(c3, fg_color="transparent")
        r3.pack(fill="x", padx=20, pady=(8, 4))
        self.rec_var = tk.StringVar(value="")
        self.count_var = tk.StringVar(value=str(s["scan_count"]))
        make_entry(r3, self.rec_var, width=420, placeholder="D:\\Videos\\2026-12-01 20-00-00.mkv").pack(side="left")
        make_button(r3, "Browse", self.pick_recording, width=80).pack(side="left", padx=8)
        make_label(r3, "Clips", color=MUTED, size=12).pack(side="left", padx=(6, 4))
        make_entry(r3, self.count_var, width=44).pack(side="left")
        self.scan_btn = make_button(r3, "Find highlights", self.scan, kind="primary", width=140)
        self.scan_btn.pack(side="left", padx=10)
        self.scan_bar = ctk.CTkProgressBar(c3, progress_color=ACCENT, width=560)
        self.scan_bar.set(0)
        self.scan_bar.pack(anchor="w", padx=20, pady=(6, 2))
        self.scan_lbl = make_label(c3, "", color=MUTED, size=12, wraplength=760, justify="left")
        self.scan_lbl.pack(anchor="w", padx=20, pady=(0, 18))

        # -- clips made
        c4 = make_card(host)
        c4.pack(fill="x", padx=32, pady=(8, 28))
        make_label(c4, "Clips made this session", bold=True).pack(anchor="w", padx=20, pady=(18, 6))
        self.list_box = ctk.CTkFrame(c4, fg_color="transparent")
        self.list_box.pack(fill="x", padx=20, pady=(0, 18))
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
        out = self.out_var.get().strip()
        s["out_dir"] = "" if out == clipper.default_out_dir() else out
        if self.chat_heat:
            self.chat_heat.set_sensitivity(s["sensitivity"])
            self.loud_heat.set_sensitivity(s["sensitivity"])
            self.gate.cooldown = s["cooldown"]
        return s

    def save(self):
        self.app.cfg["clipper"] = dict(self.collect())
        self.app.save_cfg()

    def save_clicked(self):
        self.save()
        self.app.flash("Clipper settings saved")

    CLIPPER_FILES = ("foxden_clipper_beta.pyw", "foxden_clipper.pyw")

    @classmethod
    def find_clipper_app(cls):
        """Look for the Auto Clipper app in the folders next to this one (e.g. Agentics\\FoxDen Auto Clipper Beta)."""
        parent = os.path.dirname(HERE)
        try:
            folders = sorted(os.listdir(parent), key=lambda n: (0 if "clipper" in n.lower() else 1, n.lower()))
        except OSError:
            folders = []
        for name in folders:
            folder = os.path.join(parent, name)
            if folder == HERE or not os.path.isdir(folder):
                continue
            for fname in cls.CLIPPER_FILES:
                path = os.path.join(folder, fname)
                if os.path.isfile(path):
                    return path
        return None

    def update_launcher(self):
        path = self.find_clipper_app()
        if path:
            self.launch_lbl.configure(text="It catches your best moments while you stream and never posts anything. "
                                           "Found it in: " + os.path.dirname(path))
            self.launch_btn.configure(state="normal")
        else:
            self.launch_lbl.configure(text="Couldn't find it next to this app. Put the Auto Clipper in its own folder "
                                           "beside this one (for example Agentics\\FoxDen Auto Clipper Beta).")
            self.launch_btn.configure(state="disabled")

    def open_clipper_app(self):
        path = self.find_clipper_app()
        if not path:
            self.update_launcher()
            return
        try:
            if os.name == "nt":
                os.startfile(path)   # opens with pythonw, like double-clicking it
            else:
                subprocess.Popen([sys.executable, path], cwd=os.path.dirname(path))
            self.app.flash("Opening the Auto Clipper...")
        except Exception as exc:
            messagebox.showerror("Auto Clipper", "Could not open the Auto Clipper:\n\n{}".format(exc))

    def open_clips_folder(self):
        folder = r"D:\FoxDen Clips"
        try:
            os.makedirs(folder, exist_ok=True)
            if os.name == "nt":
                os.startfile(folder)
        except Exception as exc:
            messagebox.showerror("Clips folder", str(exc))

    def out_dir(self):
        return self.s["out_dir"] or clipper.default_out_dir()

    def ffmpeg(self):
        return clipper.find_ffmpeg(self.s.get("ffmpeg", ""), HERE)

    def refresh(self):
        if getattr(self, "launcher_only", False):
            self.update_launcher()
            return
        if clipper is None:
            return
        session = self.app.session
        mics = [n for n, k in session.kinds.items() if k in self.MIC_KINDS] or list(session.kinds)
        self.mic_combo.configure(values=["(first mic found)"] + mics)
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
            lines.append("Connect to OBS (top right) to clip live. 'Clip an old recording' works without OBS.")
        if self.running:
            parts = ["Auto clipping is ON."]
            if self.s["enabled_chat"] or self.s["chat_command"]:
                parts.append("Chat: {}.".format(self.chat_state))
            if self.s["enabled_audio"]:
                parts.append("Mic: {}.".format(self.mic_name() or "no mic found in OBS"))
            if self.event_client is None:
                parts.append("Waiting for OBS events...")
            lines.append(" ".join(parts))
        elif not lines:
            lines.append("Ready. Click Start auto clipping when you go live. Clips go to: " + self.out_dir())
        self.status_lbl.configure(text="\n".join(lines), text_color=AMBER if not ff else (GREEN if self.running else MUTED))
        self.start_btn.configure(text="Stop auto clipping" if self.running else "Start auto clipping")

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

    def start(self):
        self.save()
        session = self.app.session
        if not session.connected:
            messagebox.showinfo("Connect first", "Connect to OBS first (password box, top right).")
            return
        if not self.ffmpeg():
            messagebox.showinfo("ffmpeg needed", "ffmpeg (free) cuts the clips.\n\nOpen PowerShell and run:\n"
                                "winget install Gyan.FFmpeg\n\nThen close and reopen FoxDen Switcher.")
            return
        if not self.ensure_replay_buffer():
            return
        s = self.s
        self.chat_heat = clipper.ChatHeat(s["sensitivity"])
        self.loud_heat = clipper.LoudnessHeat(s["sensitivity"])
        self.gate = clipper.ClipGate(s["cooldown"], s["max_per_hour"])
        self.pending = self.waiting_save = None
        self.chat_state = "off"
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
        self.running = True
        self.connect_events()
        self.update_status()
        self.app.flash("Auto clipping is on")

    def ensure_replay_buffer(self):
        client = self.app.session.client
        try:
            if client.get_replay_buffer_status().output_active:
                return True
            client.start_replay_buffer()
            return True
        except Exception as exc:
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
        subs = obs.Subs.OUTPUTS | (obs.Subs.INPUTVOLUMEMETERS if self.s["enabled_audio"] else 0)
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

    def stop(self):
        self.running = False
        if self.chat is not None:
            self.chat.stop()
            self.chat = None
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

    def trigger(self, reason, delay, manual=False):
        now = time.monotonic()
        if self.pending is not None:
            return                       # a save is already on its way and will include this moment
        if self.gate is None:
            self.gate = clipper.ClipGate(self.s["cooldown"], self.s["max_per_hour"])
        if not self.gate.allow(now, manual):
            return
        self.pending = (now + delay, reason, manual)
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
            elif kind == "chat_status" and self.running:
                channel = self.chat.channel if self.chat else ""
                self.chat_state = ("listening to #" + channel) if ev[1] == "listening" else "reconnecting to chat"
                self.update_status()
            elif kind == "chat" and self.running:
                _, t, user, text = ev
                if self.s["chat_command"] and text.strip().lower().startswith("!clip"):
                    self.trigger("chat clip by " + user, 3)
                elif self.s["enabled_chat"]:
                    self.chat_heat.add(t, user, text)
            elif kind == "meters" and self.running:
                self.on_meters(ev[1], ev[2])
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

        if not self.running:
            return
        if self.s["enabled_chat"] and self.chat_heat is not None:
            reason = self.chat_heat.check(now)
            if reason:
                self.trigger(reason, 3)
        if self.pending and now >= self.pending[0]:
            _, reason, _manual = self.pending
            self.pending = None
            if self.app.session.connected:
                try:
                    self.app.session.client.save_replay_buffer()
                    self.waiting_save = (reason, now)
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

    def on_meters(self, t, inputs):
        name = self.mic_name()
        for item in inputs or []:
            if item.get("inputName") != name:
                continue
            levels = item.get("inputLevelsMul") or []
            peak = max([ch[1] for ch in levels if len(ch) > 1] or [0.0])
            db = clipper.LoudnessHeat.to_db(peak)
            self.mic_db, self.mic_seen = db, time.monotonic()
            if self.loud_heat is not None:
                reason = self.loud_heat.add(t, db)
                if reason:
                    self.trigger(reason, self.s["seconds_after"])
            return

    def on_saved(self, path):
        if not path:
            return
        if self.waiting_save:
            reason, _ = self.waiting_save
            self.waiting_save = None
            length = self.s["seconds_before"] + self.s["seconds_after"]
        else:
            reason, length = "obs hotkey", self.s["seconds_before"] + self.s["seconds_after"]
        self.jobs.put(("replay", path, reason, length, self.game_name(), dict(self.s)))

    def game_name(self):
        scene = self.app.session.active_scene
        theme = theme_for_scene(self.app.cfg, scene)
        return (theme or {}).get("category") or scene or "stream"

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

    def cut_replay(self, path, reason, length, game, s):
        ff = clipper.find_ffmpeg(s.get("ffmpeg", ""), HERE)
        if not ff:
            raise RuntimeError("ffmpeg is not installed (see the Auto Clipper page).")
        for _ in range(20):                 # OBS may still be finishing the file
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                break
            time.sleep(0.5)
        time.sleep(1.0)
        size = clipper.probe(ff, path)
        folder = s["out_dir"] or clipper.default_out_dir()
        os.makedirs(folder, exist_ok=True)
        dst = clipper.unique_path(folder, clipper.clip_name(game, reason))
        start = max(0.0, size[2] - length) if size[2] else 0.0
        clipper.cut_vertical(ff, path, dst, start, length, s["layout"], s["cam_rect"], size)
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
            return
        path = self.rec_var.get().strip().strip('"')
        if not os.path.isfile(path):
            messagebox.showinfo("Pick a recording", "Pick a stream recording file first.")
            return
        if not self.ffmpeg():
            messagebox.showinfo("ffmpeg needed", "Open PowerShell and run:\nwinget install Gyan.FFmpeg\n\n"
                                "Then close and reopen FoxDen Switcher.")
            return
        self.save()
        self.scan_stop = threading.Event()
        self.scan_btn.configure(text="Stop")
        self.scan_bar.set(0)
        self.scan_lbl.configure(text="Listening through the recording...", text_color=MUTED)
        self.jobs.put(("scan", path, dict(self.s), self.scan_stop))

    def run_scan(self, path, s, stop):
        ff = clipper.find_ffmpeg(s.get("ffmpeg", ""), HERE)
        size = clipper.probe(ff, path)
        series = clipper.loudness_series(ff, path, 0, lambda p: self.events.put(("scan", "progress", p * 0.5)), stop)
        if stop.is_set():
            self.events.put(("scan", "stopped", ""))
            return
        moments = clipper.pick_highlights(series, s["scan_count"], max(45.0, s["seconds_before"] + s["seconds_after"]))
        if not moments:
            self.events.put(("scan", "end", "No moments stood out. Try High sensitivity or a longer recording."))
            return
        folder = os.path.join(s["out_dir"] or clipper.default_out_dir(),
                              clipper.slug(os.path.splitext(os.path.basename(path))[0], 40))
        os.makedirs(folder, exist_ok=True)
        stamp = os.path.getmtime(path) - size[2]
        for i, (t, score) in enumerate(moments):
            if stop.is_set():
                self.events.put(("scan", "stopped", ""))
                return
            self.events.put(("scan", "progress", 0.5 + 0.5 * i / len(moments)))
            name = clipper.clip_name("recording", "at-" + clipper.mmss(t).replace(":", "-"), stamp + t)
            dst = clipper.unique_path(folder, name)
            clipper.cut_vertical(ff, path, dst, t - s["seconds_before"], s["seconds_before"] + s["seconds_after"],
                                 s["layout"], s["cam_rect"], size)
            self.events.put(("done", "recording at " + clipper.mmss(t), dst))
        self.events.put(("scan", "end", "Made {} clips in {}".format(len(moments), folder)))

    def on_scan_event(self, ev):
        kind, value = ev
        if kind == "progress":
            self.scan_bar.set(value)
            self.scan_lbl.configure(text="Working... {}%".format(int(value * 100)), text_color=MUTED)
            return
        self.scan_stop = None
        self.scan_btn.configure(text="Find highlights")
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


class App(ctk.CTk):
    def __init__(self, cfg):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.ThemeManager.theme["CTkFont"]["size"] = 14          # easier to read
        ctk.ThemeManager.theme["CTkScrollbar"]["button_color"] = [BORDER, BORDER]
        ctk.ThemeManager.theme["CTkScrollbar"]["button_hover_color"] = [PURPLE, PURPLE]
        self.cfg = cfg
        load_custom_overlays(cfg)
        self.session = Session(cfg)
        self.events = queue.Queue()   # "show" / "quit" from the tray or a second launch
        self.tray = None
        self.animator = None
        self.anim_theme = None
        self.anim_job = None
        self.title("FoxDen Switcher")
        self.geometry("1120x740")
        self.minsize(1000, 660)
        self.configure(fg_color=BG)

        self.title_var = tk.StringVar(value="")
        self._title_job = None   # pending live title update (see live_title_soon)
        self.category_var = tk.StringVar(value="")
        self.flash_job = None
        self.password_var = tk.StringVar(value="")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.build_topbar()
        self.build_sidebar()

        self.container = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.container.grid(row=1, column=1, sticky="nsew")
        self.container.grid_columnconfigure(0, weight=1)
        self.container.grid_rowconfigure(0, weight=1)
        self.pages = {
            "Starting Soon": LooksPage(self.container, self),
            "Dashboard": DashboardPage(self.container, self),
            "Scene Switcher": ScenesPage(self.container, self),
            "Scene Builder": BuilderPage(self.container, self),
            "Themes": ThemesPage(self.container, self),
            "Reactions": ReactionsPage(self.container, self),
            "AI Overlays": OverlayStudioPage(self.container, self),
            "Stream Apps": AppsPage(self.container, self),
            "Auto Clipper": ClipperPage(self.container, self),
            "Settings": SettingsPage(self.container, self),
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        self.current_page = "Starting Soon"
        self.show_page("Starting Soon")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.start_tray()
        self.after(TICK_MS, self.tick)
        self.after(200, self.poll_events)
        if self.cfg["settings"].get("auto_update_check", True):
            self.after(6000, lambda: self.pages["Settings"].check_updates(silent=True))
        if self.remember_var.get():
            saved = cred_load()
            if saved:
                self.password_var.set(saved)
                self.after(600, lambda: self.connect_clicked(quiet=True))

    # -- chrome ----------------------------------------------------------------

    def build_topbar(self):
        # the sidebar runs full height on the left; this bar sits over the page only
        bar = ctk.CTkFrame(self, fg_color=BG, height=64, corner_radius=0)
        bar.grid(row=0, column=1, sticky="ew")
        bar.grid_propagate(False)
        self.flash_label = make_label(bar, "", size=13, color=GREEN)
        self.flash_label.pack(side="left", padx=(32, 0))

        # connection: one tidy pill on the right. The password box only shows while you're not connected.
        pill = ctk.CTkFrame(bar, fg_color=CARD, corner_radius=14)
        pill.pack(side="right", padx=(0, 20), pady=10)
        self.status_dot = make_label(pill, "\u25cf", size=14, color=MUTED)
        self.status_dot.pack(side="left", padx=(14, 6))
        self.status_chip = ctk.CTkLabel(pill, text="OBS not connected", text_color=TEXT, anchor="w",
                                        font=ctk.CTkFont(size=13, weight="bold"))
        self.status_chip.pack(side="left", padx=(0, 12))
        self.login_box = ctk.CTkFrame(pill, fg_color="transparent")
        self.login_box.pack(side="left")
        self.remember_var = tk.BooleanVar(value=bool(self.cfg["settings"].get("remember_password")))
        make_label(self.login_box, "Password", size=12, color=MUTED).pack(side="left", padx=(0, 6))
        make_entry(self.login_box, self.password_var, width=190, show="*",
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
        make_label(brand, "Switcher", size=14, bold=True, color=LAVENDER).pack(anchor="w")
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
            ("STREAM", (("Starting Soon", "\u25f7"), ("Dashboard", "\u2302"), ("Scene Switcher", "\u21c4"))),
            ("LOOK", (("Themes", "\u25d0"), ("Scene Builder", "\u25a6"), ("Reactions", "\u2726"),
                      ("AI Overlays", "\u270e"))),
            ("EXTRAS", (("Stream Apps", "\u25a3"), ("Auto Clipper", "\u2702"))),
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
        make_label(low, "v{}".format(VERSION), size=11, color="#7d6c96").pack(side="left", padx=(12, 0))
        ctk.CTkButton(low, text="Disconnect & Quit", command=self.quit_app, width=40, height=28, corner_radius=8,
                      fg_color="transparent", hover_color="#3a1518", text_color="#ff8a8f",
                      font=ctk.CTkFont(size=12)).pack(side="right")

    def show_page(self, name):
        self.current_page = name
        for key, button in self.nav_buttons.items():
            active = key == name
            button.configure(fg_color=PURPLE_SOFT if active else "transparent",
                             text_color=TEXT if active else MUTED,
                             font=ctk.CTkFont(size=14, weight="bold" if active else "normal"))
            self.nav_marks[key].configure(fg_color=ACCENT if active else SIDEBAR)
        page = self.pages[name]
        page.tkraise()
        page.refresh()

    def refresh_pages(self):
        self.pages[self.current_page].refresh()

    def flash(self, text, color=GREEN, ms=5000):
        self.flash_label.configure(text=text, text_color=color)
        if self.flash_job is not None:
            try:
                self.after_cancel(self.flash_job)
            except Exception:
                pass
        self.flash_job = self.after(ms, lambda: self.flash_label.configure(text=""))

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
        if self.tray is not None:
            try:
                self.tray.title = "FoxDen Switcher: {}".format(self.status_chip.cget("text"))[:120]
            except Exception:
                pass

    def remember_toggled(self):
        self.cfg["settings"]["remember_password"] = bool(self.remember_var.get())
        try:
            save_config(self.cfg)
        except Exception:
            pass
        if not self.remember_var.get():
            cred_clear()
            self.flash("Password forgotten", GREEN)

    def connect_clicked(self, quiet=False):
        if obs is None:
            messagebox.showerror(
                "Missing package",
                "The obsws-python package is not installed.\n\nOpen a terminal and run:\npip install obsws-python")
            return
        try:
            self.session.connect(self.password_var.get())
        except Exception as exc:
            self.session.client = None
            self.session.reconnecting = False
            self.session.password = None
            self.update_status_chip()
            if quiet:
                return
            messagebox.showerror(
                "Connection failed",
                "Could not connect to OBS.\n\nCheck that:\n"
                "- OBS is open\n"
                "- Tools > WebSocket Server Settings > Enable is ticked\n"
                "- The password matches\n\n"
                "Details: {}".format(exc))
            return
        self.update_status_chip()
        self.flash("Connected to OBS", GREEN)
        if self.remember_var.get():
            cred_save(self.password_var.get())
        self.restore_animation_state()
        try:
            self.pages["Reactions"].clean_obs_state()
        except Exception:
            pass
        self.refresh_pages()

    def restore_animation_state(self):
        """After a crash or power-off while sources were animating, put them back where they belong."""
        if not os.path.exists(ANIM_STATE_PATH):
            return
        try:
            with open(ANIM_STATE_PATH, "r", encoding="utf-8") as f:
                state = json.load(f)
            for item in state.get("items", []):
                self.session.client.set_scene_item_transform(state["scene"], item["id"], item["base"])
            os.remove(ANIM_STATE_PATH)
            self.flash("Put animated sources back where they were before the last shutdown", AMBER, 9000)
        except Exception:
            pass

    def need_connection(self):
        if not self.session.connected:
            messagebox.showinfo("Connect first", "Connect to OBS first (top right), then try again.")
            return False
        return True

    def refresh_scenes(self):
        if self.session.connected:
            self.session.refresh()
        self.refresh_pages()

    def on_obs_error(self, exc):
        self.session.connection_lost()
        self.update_status_chip()
        self.refresh_pages()
        if self.session.reconnecting:
            messagebox.showwarning(
                "OBS connection lost",
                "Lost the connection to OBS. The app will keep trying to reconnect on its own.\n\n"
                "Details: {}".format(exc))
        else:
            messagebox.showerror("OBS error", str(exc))

    def tick(self):
        try:
            events = self.session.tick()
            for event in events:
                if event == "lost":
                    self.animator = None
                    self.anim_theme = None
                    self.anim_job = None
                    self.update_status_chip()
                    self.flash("OBS connection lost. Reconnecting...", AMBER, 8000)
                elif event == "reconnected":
                    self.update_status_chip()
                    self.flash("Reconnected to OBS", GREEN)
                elif event == "gave_up":
                    self.update_status_chip()
                    self.flash("Could not reconnect. Click Connect to try again.", RED, 12000)
                elif event == "scene":
                    self.update_status_chip()
                    self.on_scene_changed()
                    self.sync_animation()
            # Only redraw when something changed; redrawing every tick wiped the UI.
            if events and self.current_page in ("Dashboard", "Scene Switcher"):
                self.refresh_pages()
        finally:
            self.after(TICK_MS, self.tick)

    def on_scene_changed(self):
        """OBS changed scene. Optionally apply that scene's theme (Follow OBS)."""
        scene = self.session.active_scene
        theme = theme_for_scene(self.cfg, scene)
        if theme is None:
            return
        self.title_var.set(theme.get("title", ""))
        self.category_var.set(theme.get("category", ""))
        if self.cfg["settings"]["follow_obs"] and self.session.connected:
            try:
                problems = apply_theme(self.session.client, theme, False, self.cfg["settings"])
            except Exception as exc:
                self.flash("Theme not applied: {}".format(exc), RED, 8000)
                return
            self.flash("Applied theme '{}'".format(theme["name"]) + (
                " (with {} problem(s))".format(len(problems)) if problems else ""),
                AMBER if problems else GREEN)

    # -- scene / theme actions -------------------------------------------------

    def switch_to_scene(self, scene, apply_theme_now=None):
        if not self.need_connection():
            return
        theme = theme_for_scene(self.cfg, scene)
        do_apply = self.cfg["settings"]["apply_on_switch"] if apply_theme_now is None else apply_theme_now
        problems = []
        try:
            if theme is not None and do_apply:
                problems = apply_theme(self.session.client, theme, True, self.cfg["settings"])
            else:
                available = [s["sceneName"] for s in self.session.client.get_scene_list().scenes]
                if scene not in available:
                    raise SceneMissing(scene)
                self.session.client.set_current_program_scene(scene)
        except SceneMissing as missing:
            messagebox.showwarning(
                "Scene not found",
                "OBS has no scene named '{}'.\n\nEdit the theme and pick an existing scene.".format(missing))
            return
        except Exception as exc:
            self.on_obs_error(exc)
            return
        self.session.active_scene = scene
        self.sync_animation()
        if theme is not None:
            self.title_var.set(theme.get("title", ""))
            self.category_var.set(theme.get("category", ""))
        self.update_status_chip()
        self.flash("Switched to '{}'".format(scene) + (" + theme" if theme is not None and do_apply else ""))
        self.refresh_pages()
        if problems:
            messagebox.showwarning(
                "Theme applied with problems",
                "The scene switched, but:\n\n- " + "\n- ".join(problems))

    def apply_theme_only(self, scene):
        if not self.need_connection():
            return
        theme = theme_for_scene(self.cfg, scene)
        if theme is None:
            return
        try:
            problems = apply_theme(self.session.client, theme, False, self.cfg["settings"])
        except SceneMissing as missing:
            messagebox.showwarning("Scene not found", "OBS has no scene named '{}'.".format(missing))
            return
        except Exception as exc:
            self.on_obs_error(exc)
            return
        self.flash("Applied theme '{}'".format(theme["name"]))
        if problems:
            messagebox.showwarning("Theme applied with problems", "- " + "\n- ".join(problems))

    def edit_theme_for_scene(self, scene):
        theme = theme_for_scene(self.cfg, scene)
        self.show_page("Themes")
        self.pages["Themes"].load(theme, scene=scene)

    def live_title_soon(self):
        """Called as you type in the Dashboard title box: waits for a short pause, then updates OBS."""
        if self._title_job is not None:
            self.after_cancel(self._title_job)
        self._title_job = self.after(700, self.apply_live_title)

    def apply_live_title(self):
        self._title_job = None
        scene = self.session.active_scene
        theme = theme_for_scene(self.cfg, scene) if scene else None
        if theme is None:
            return
        title = self.title_var.get().strip()
        theme["title"] = title
        for overlay in theme.get("overlays", []):
            overlay["url"] = refresh_page_url(
                self.cfg["settings"], overlay.get("url", ""), title, theme["name"],
                theme.get("accent_color", ""), theme.get("font", ""))
        if not self.save_cfg():
            return
        themes_page = self.pages.get("Themes")
        if themes_page is not None and themes_page.editing is theme:
            themes_page.title_var.set(title)
        if not self.session.connected:
            self.flash("Title saved. Connect to OBS to show it on screen.", AMBER)
            return
        try:
            for overlay in theme.get("overlays", []):
                name, url = overlay.get("source", ""), overlay.get("url", "")
                if name and url:
                    self.session.client.set_input_settings(name, {"url": url, "is_local_file": False}, True)
        except Exception as exc:
            self.on_obs_error(exc)
            return
        self.flash("Title updated on screen", GREEN)

    def copy_title(self):
        title = self.title_var.get()
        if title:
            self.clipboard_clear()
            self.clipboard_append(title)
            self.flash("Title copied", GREEN)

    # -- animation of existing sources -------------------------------------------

    def stop_animation(self):
        if self.anim_job is not None:
            try:
                self.after_cancel(self.anim_job)
            except Exception:
                pass
            self.anim_job = None
        if self.animator is not None:
            self.animator.stop()
            self.animator = None
            self.anim_theme = None

    def sync_animation(self, force=False):
        """Animate the active scene's theme sources, and stop when the scene changes."""
        theme = theme_for_scene(self.cfg, self.session.active_scene) if self.session.connected else None
        wanted = theme if theme is not None and [a for a in theme.get("animations", []) if a.get("type") not in (None, "", "none")] else None
        if not force and wanted is self.anim_theme:
            return
        self.stop_animation()
        if wanted is None:
            return
        try:
            animator = Animator(self.session.client, theme["scene"], wanted.get("animations", []),
                                float(wanted.get("anim_speed", 1.0)), float(wanted.get("anim_amount", 10.0)))
        except Exception as exc:
            self.flash("Could not start animation: {}".format(exc), RED, 8000)
            return
        if not animator.items:
            return
        self.animator, self.anim_theme = animator, wanted
        self.anim_tick()

    def anim_tick(self):
        if self.animator is None:
            return
        started = time.monotonic()
        try:
            self.animator.frame(started)
        except Exception:
            try:
                self.animator.stop()
            except Exception:
                pass
            self.animator = None
            self.anim_theme = None
            self.anim_job = None
            return
        # If OBS is slow to answer, every frame freezes this window. Two slow frames in a row: stop animating.
        self.anim_slow = (getattr(self, "anim_slow", 0) + 1) if time.monotonic() - started > 1.0 else 0
        if self.anim_slow >= 2:
            self.anim_slow = 0
            self.stop_animation()
            self.flash("Source animation stopped because OBS was slow to respond", AMBER, 9000)
            return
        self.anim_job = self.after(70, self.anim_tick)

    def save_cfg(self):
        try:
            save_config(self.cfg)
        except Exception as exc:
            messagebox.showerror("Could not save", "config.json could not be saved:\n\n{}".format(exc))
            return False
        return True

    # -- tray ------------------------------------------------------------------

    def start_tray(self):
        if pystray is None:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Show Switcher", lambda icon, item: self.events.put("show"), default=True),
            pystray.MenuItem("Disconnect & Quit", lambda icon, item: self.events.put("quit")),
        )
        try:
            self.tray = pystray.Icon("foxden_switcher_v2", make_tray_image(), "FoxDen Switcher", menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event == "show":
                    self.show_window()
                elif event == "quit":
                    self.quit_app()
                    return
        except queue.Empty:
            pass
        self.after(200, self.poll_events)

    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def on_close(self):
        if self.tray is not None:
            self.withdraw()           # hide to the tray, keep running
        elif self.session.connected or self.session.reconnecting:
            self.iconify()            # no tray add-on: minimize instead of quitting
        else:
            self.destroy()

    def quit_app(self):
        self.stop_animation()
        self.pages["Stream Apps"].stop_kit()
        self.session.disconnect()
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        self.destroy()


def report_crash():
    """Show the error in a dialog and save it to crash_log.txt next to the app."""
    text = traceback.format_exc()
    try:
        with open(os.path.join(HERE, "crash_log.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    try:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("FoxDen Switcher crashed", text[-1500:] + "\n\n(Also saved to crash_log.txt)")
    except Exception:
        pass


def main():
    if ctk is None:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "Missing package",
            "FoxDen Switcher needs the customtkinter package.\n\n"
            "Open a command window and run:\npip install customtkinter")
        return
    try:
        recover_interrupted_update()
        cfg = load_config()
        sock = claim_single_instance()
        if sock is None:
            return  # a copy is already running; it was asked to show its window
        app = App(cfg)
        threading.Thread(target=listen_for_second_launch, args=(sock, app.events), daemon=True).start()
        app.report_callback_exception = lambda *exc: report_crash_exc(*exc)
        if RECOVERY_NOTE:
            app.after(1500, lambda: messagebox.showwarning("Update recovered", RECOVERY_NOTE))
        app.mainloop()
    except Exception:
        report_crash()


def report_crash_exc(exc_type, exc, tb):
    """Errors inside button clicks: show them instead of failing silently."""
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        with open(os.path.join(HERE, "crash_log.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    try:
        messagebox.showerror("FoxDen Switcher error", text[-1500:] + "\n\n(Also saved to crash_log.txt)")
    except Exception:
        pass


if __name__ == "__main__":
    main()

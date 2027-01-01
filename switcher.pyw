"""FoxDen Switcher: a theme for every OBS scene.

Pages: Scenes (tiles, options panel, Manage view), Scene Builder (canvas layout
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
import mimetypes
import os
import traceback
from pathlib import Path
from urllib.parse import urlencode, parse_qs, quote, unquote, urlsplit, urlunsplit
from urllib.request import url2pathname
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import queue
import hashlib
import shutil
import urllib.request
import socket
import socketserver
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
VERSION = "0.2.32.0"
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
    "Metro 2033 Starting Soon": "overlays/metro_2033_soon.html",
    "Christmas Starting Soon": "overlays/christmas_soon.html",
}
# Opaque full-scene backgrounds: "Create in OBS" puts these at the very bottom of the scene
BACKGROUND_PAGES = {"Just Chatting background", "Chill Time background", "War Thunder Starting Soon", "Forza Horizon 6 Starting Soon", "War Thunder Story",
                    "Metro 2033 Starting Soon", "Christmas Starting Soon"}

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
    "Starting Soon: Metro 2033": {"scene": "Starting Soon", "accent": "#F2793A", "category": "",
                                  "title": "FOX HUNT", "page": "Metro 2033 Starting Soon", "minutes": "10"},
    "Starting Soon: Christmas": {"scene": "Starting Soon", "accent": "#F2793A", "category": "",
                                 "title": "FOX HUNT", "page": "Christmas Starting Soon", "minutes": "10"},
}
# The Looks gallery shows Starting Soon screens only for now
LOOK_NAMES = ["Starting Soon", "Starting Soon: Neon den", "Starting Soon: Night sky", "Starting Soon: Metro 2033",
              "Starting Soon: Christmas"]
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
    RECOVERY_NOTE = su_recover(UPDATE_PENDING_PATH, HERE)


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
            new = {"url": url}   # (not "settings": that name is the app settings used for the next overlay)
            if "browser" in kinds[name]:
                new["is_local_file"] = False  # we pass a link, not a local-file path
            client.set_input_settings(name, new, True)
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


# ------------------------------------------------------------ app icon ----
# The FoxDen fox (purple ears, sunset coat, plum badge). Plain PNGs: Tk shows them without Pillow.
FOX_ICON_32 = (
    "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")
FOX_ICON_64 = (
    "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")
FOX_ICON_128 = (
    "iVBORw0KGgoAAAANSUhEUgAAAIAAAACACAYAAADDPmHLAABBzElEQVR42u29eZxfVX3//3yfc+/9rLPPZN9DWBJAlE0WSSJSF0SK"
    "MlELaLGt29e6UbVqdTKtFiq21r22+Gu1rhm3fhEVQUncUAQRJUGQVZZAtlk/2733nPfvj/uZySRkmYRs8u19PMIM8/nMZ+4979d5"
    "vV/v5ZwjPM0uBaGvT9iwQVi6VCa95KW/30/pM/r6zNq1mBUrVmQ/2LBZWbpe6V+tgujTabzkj97gqsKqVaZp7L0aWYBNr3lHS3fO"
    "BsPD4z9tI5W66/li/4hOCRwrzIppm3X10vXaP0VQ/S8ADqTR+/oMrDWw4kkG176+iLGts+tqjvKexXizAC9zUq+z8LZbvOS8M+2i"
    "EqkXvDd4AjxB6rzd5gkSh90kEj7hNHjUETyoztwvQXRvWC88PG9gVW1HxlFZu3ytXbFihZd+0YyE/hcAB83o0r8u3fHnr5+W4k/S"
    "hDOcN6d6x1L1ZnbJRhESgDfgBDy4VHDNr94D3qBqcASoBkCISvYViVBCnBoa3jAWJ84TPgbBXZ7wNif2ZyL5Xz/jiy96ZPL93LT8"
    "pqAJBv+/ADgQ/nxNr2H9Up080xsffNWJ4oIXeqfn4c2zcjbqAAtOcLGn4cCn6tUbr17AG7yKqBNRL6g3Mv5z1SYDqMVpoBkbGFVC"
    "dWpRLJ5AVANrTB5r8gg5YoVKko55DW+H8Aei5runDJz7y3GNMMEM61a4I1k3HJEAUEVYvdxOnu2Nq16xTDS60HhekjpOy0V5IYU0"
    "dsQJHi/eeZMZWY2Iihi1BBisWiwGoxbUZKwwAQCLI8B7S9r8PvaGRC2xE2IVEm9xatRroB6rqqF6CQQiG9oCRvKMpQmpN7/xEnzb"
    "u+ibK79++q2TWWHtirX+SNQLcqQZfu3q5XZl0/Da9+KiaytehAv+XB3Lg1wuJFYadY86Uq9WvMPgjQQYQgmwYgEDKVRiZajmGKyl"
    "bK2nbK7G1BJlqJEwFjsMBkVwKuRMSEeuQGBCOqMSbVGJlrBEOSqRMwWMRDgsdQf1VIgVnFpVCb2qVUcQhKZEaEqMJA08wc8g+Hwq"
    "tYEXDJy5DWBNr9r1S1cfUcJRjsQZr5+6aJqLg9eh8mobhItJhbTucF5S78R4Z8SokZy1GGPBG6o1z0NDMXdtqXLX1hq/H6zyyFid"
    "TdWY0Til7jyJ93jVnVSaToyEAUSEUIScDSgFIZ25EjMKrcwrdbOgZRqLWmYyo9BDKWxBCak6T915UrV4tV6JvMMEOduKkTyjSWMj"
    "En4hic2nL7z22AfGgdA7gD8SXMNhB4Cu6bWyasAB6KfPn+01/3Ycl5gwmk7dkzTUqTd4j0Gt5I0BG0ACD26L+cUjFW5+ZJQ7NlV4"
    "cLjOSMPhVLECoTUERrAiGAEz6XFlD3JdAa+KUyVVR+o9Xj0iQimImFHoYEnrLJZ1LGJZx1HMLM4itAWqqaeeehIMaOgdVo3J25xt"
    "Yyypj6hGaxx69Uu/tfiecSCsGhD3/yQAtK/PsHq1iojqRy5s93n/VtS+0URRD1VHkpKqF6OpGIsliCw4w4NbYq6/Z5QfPjDCHY9X"
    "2VRJAIgCIWcNgQgioJoZUp804/dtcESk+X321akn8SmxT1GU1rDE4tY5nNR1HKf2PJPZpXmI5KikCQ2vqAbqCR0SBYWgg0rSGPME"
    "14wl/sN/ft28RzMgrLGrBla5/2cAoH3Lgwm6/4/zXw1mNWG0gIojTUhVxXonkjMWwoBaRbnp3jEGfjPMTx8aY3MlJTBQCC2hlfGE"
    "EF4P1aAJIhkkUnU0XELqU1rCEse2H8XZM8/kpK6TaY26qKYpNefwBKqETiUKCkEn1aSxOVWuvHv40x/vX9ef9i2/Kehft8JxiN2C"
    "HPpZ368iqH7yBSf6vPkXE4bn0lBcQ1P1xnonElkDYcDmrSlf/80oX759mPVP1FGFUmQyoyu78OeH5zIiCIJTT93V8eqZVZrF2TOe"
    "w5kzVjK9OJ+aS6mnKZ6MEYR8EAXt1JL6rXWt/81ffHvWOoC+PjX9hzCHIIdh1kv66Re+QwJZbSJb8LXUoUZcakwoBiLL5m2Oz/1i"
    "lP/+5TAPDcYUQkMxNCDgvR7RqTYjBoDYxTRcg/ZcO2fNWMnK2RcwvbiQiouJncdnoaSLbDlIfKre69Vbttyz+oqfn1nL2GBl+nQB"
    "gGhfpvD1E39ylLPyWVsIz9G6Q1EHxqoz2LylMqb8589G+fefDvOHwYRyzpAPDP4Q0vuBdBNGDKlPqboKbVEH58x8Ic+dezGt0UxG"
    "kypeLV7FexEpBR1STyu/qcbVv3rD9+fdcqgihYMKgCy86xPp7/fpx8/rFWv+zUS20zVciohVEQkiA2K47lc1rvzeEHdujCnnhHxg"
    "cKroH3ntbQIImlJLK/QUZvLC+a/i9OkX4AmppTVUDKqaRrYUpD5txD5+++u+M+tTh8IlHDQAaF+fGU/fNv713KujQvg3mnqcVyfG"
    "WBUhKFsefiJl9f+M8K1fV4gCoRQ9PQy/q6G2Yoh9g4arc1zHqVy4+C3MLR9PJR3Bq8erODA2H7RSTUc//1il9rr+dQvrBzNcPCgA"
    "GI/tte+0VtfR8gVbii5IKrFDjFERiUIDOeFLN1fpv3aErWNKW1EOqZI/nIwgYqi7KqGEnDfvNayYexlePQ1XRxFVxRXDzqCajP58"
    "zI2s+pvvL3n4YOkCOVjGr1y1fE4YBdeFxeDEuJYmYiT0KuRKhqGq8q6vj7DmtirlvMFIA0Me5Wlu/YlBNzhtIBJQS0c5ruNMLl7y"
    "bjrzcxlLhhAsDp/mbWvQ8PVHGn7s/Ld+b/FvDgYIzAFX+qsG3MgHz14aRvbmMDQnNipJKkLoPOTKhtseSHjRx7YycFud1kLCtOJ8"
    "ls99K7V0GBHztDe+kYCxZAtnzH4N81qfSWRy/H7ol3zijr/izq1rKYcdKB6BoJaOpAYzJyctP7763AdW9K9bmfYt1+CIBMB4mDfy"
    "wbOX5vPhD0Irc+qNNEUIvEK+ZPjyzVUu+sw27t+S0l22xC6lGHRw/qLXcs7cN1BNBjFin9bGryZbOXl6Ly9d8nbacrNIfJ1i2EY1"
    "HeFzG97JjX+4hrwtj5smiF3dKdpaCEvXXX3u71f0r5MDCoIDAgBd02snjB8FPwiMzKg1UtfsriCXF668boz/89URBCjlhMSDqqMj"
    "P5fYKS9e/DecNvNSxpItWAmedsa3ElBNtnFs13msOvZqnFc6cnMA8OoIJCJnC3znwY/ztXs/gJWgORnUJq7uwRfzQeskENwUHBEA"
    "GPf5Ix88e2kuMD8IjMyoN5wDsdZCGAhv/uooV91Qob0gGAPOjxdjlK7CAkSEeprwsqP7eea0lzH6NAOBkYBKso1F7WdyydJ/xavH"
    "qdBdWIhpmkDxKFAKO7jl8W/yhd+9A68pgckBmNQ3vOKLUdB63ZXn/r7pDp46CMxTo32MrBpwW97z7NmRMd8PrZlRi51TxBojeOCN"
    "a0b5r1tq9JQFr+wQ3hmxdBUWNHMG2eu9x/wjx3SspJoOYp4GIDASUHcjzCofzyXHfZTQFLIwF+jIzyWweZTxMF/x6iiHnfxu20/5"
    "4u/+loarEJgIbYIAfDFny9dd+Sf3P6N/3cp0Ta/awwKAvj4Mq9HN/3RmS6kUfDcXmNmV5swPbBZfXPbfI3zl9gbTyoZ0p1SGV09o"
    "CnTkZuM8GGNwXrGS47Jln2BW+URq6dAfNQiMWGI3Rls0i1cf/++Uo05i5zFicR7aohnkg1a8TyeqjQBOU0phB/cP/5LPbfhr6q5C"
    "2GSCxMXOiBRDzX2373n3zVs1IK6vT80hBYCCrGa5EUHzDflyPhecMNZIUxGxIoo18JZvjHH9PQk9ZXmS8QXBa0IhbKc1NwOnzZ+K"
    "IfGeyBa5/Pj/YHrxGOrpyB+lMMyMX6MYdnH5CZ+lIz+dhnMYMc3CERSjTlqiHpymT4rIvaYUgzY2Vu7ma79/H6mPsSYAwcau5kKb"
    "n1ki+sY/P/sPhQ0bBkRROXQM0Mztj7z/2VeXi+H5Y7U0EcmmaiFneOu3qnzp9piekpC4XUfCTlNao2kUg1a8bq+3GzHEztOa6+LS"
    "ZZ+iNTeDxNX+qEAgGJyPCU2eS477BLPKi6inbodnUPVERmjPzc4AsAvzOU0pBu3cP3QLA/e8BzAZgERsPR1JC2HryY2i+6+BgVVu"
    "9fK19pAAYFzxD/7d6S9tKYR/U6nGqUDgPJQKwj/eUOPzv2owbRczf3L6yWtKR242oRVUJ7/RY8RQTx3Ti/N49bJrCG2B1Df+KPIE"
    "gqA4Uk34s6Wf4KiOk6gk48b3k1hUCQx05eahuqML2BkEpbCDe4du5jsP/BOhyQOKYIJKMpiUcp2rPvDce9+6v6Jwn0ZU+zCsGvCD"
    "7z1tYT6yn62n3itiUo+0FoUv3Rrz4R/V6SruwfgTLsDRmV9AVtrXSdRnmiCw1FLHnJYlXLb0M4hYnE8QzBFufCV2NV5+7L9yXNcZ"
    "VJK02ajqm8+2gyuls7hgr/lPpynFsJ3bN13Ljx/9TwpBG14doEE9GUkjW7r6A8vveXb/upVpb+8ae7AAICzrFRTEyBdygWmPU6/O"
    "Y1rywi0PpbzrezVa8jKlhK4gdBXnN9+b1QDy5g/MKfwHqRqEdAIER3eeTO8xH8Zr2sySyRFpfkRouDFevLiPU6Y/n2riMBIgpCRq"
    "mFn4MuXgDpySQUWhKz+fwIR7TYN7dRSDdn78yGfZsPVGCmEbql68Tw0QSBB94erzNpaa7CIHHAA39S23smrAbXvvaX/TVgjPHKmn"
    "KSI2CmBb1fPma2skDgJhr5U8RbEmpDM/H9Xt7s9Ig0Wl9zOn8AViDSZAMJakPGv687hoyZXU0xEQ4Uhb0mDEUIm3cN78v2HFvD9j"
    "LMnuPTN+wLTcDzi6/BYCGcrgIuAU2nOziExpJze4+5ELTMT1D36YrbUHCW0BFUzia2k+aF9cSSsf2lc9YKZK/Sv716Ujf3f6cfnA"
    "/EOlnjpBrCrkA+Hd1ze4e7OnHNFU9OwVzTnbQntuJqlmg6FAYLbhiVhUeh8zct8jaYLASsBYnHL6rAu5YHE/tWRoolnzSFH8lWQr"
    "K+e9mfMWvI5KPD7zHYkGdIS3cnT5LaBCaIYm5rpTaImmUYy6cJrsldm0CYBqMsz3Hrgq61TOfieopUNpzpbf2LfywefuS35gagyw"
    "oVcAnNN/y4cml6riFGkrCP99e8LX7kz26vcnK2TvE8pRF6WwG++3t2hHZjOCx2ueo8t/TUf4yyYIXDOP7lgx71JWzvvrZt3g8OcI"
    "bDPLd8qMV/DixVfQcB7EImRrBcrBfRzX8lcYYjwBkXl83GHgvZIPCrRF03E+nRKreXXkgxYeGrmNnz/2eXJBGa8eVW/AI+i/ffQF"
    "mlu/FGUKrmCvANA1vVYGBty2d51yaXshOGe0nqaqYosh3LfF84G1DVpy2aLLqbpKpyltuZnkgwg/yV+EshkhwROCeI5r+UvKwX2k"
    "apsgsFSTlPMXv5UzZ7+GsXjTYU0Z22Zl7/ju81l1zJU0nMv0OR6nhpzZwtKWvyAw23BaQHCEsnliIBRPYKEzPxev6ZRZzWtKIWjj"
    "lse/yCOjvyZnyyhqEl9Li2H7km21+97R3y9+Te/e7bvHN6girB/QLX2ntRqRq2qJU8hiscAI/7AuZmtViezU10RnEUBKZ24egWFS"
    "GhRyZuN4lgCveQIzzLKWV5G3m3CazSokoJ46LjzqvZw84+WMJVsPCxMYCaikgyzpWMErjv1QM72bZfY9gpUaS1svp2DvxWkLIilg"
    "yJnHd1iUYiDTQuxj15dkkdS6hz+F0ziLQBTbSEa8mODdfc97dF7vAH5vWcI9I2T1civ9eGr+bW3FYHY99c4ppi0vXHt3yrV3p7QX"
    "pkb9O/uyzsL8ndbpQGg2T9yS4HBaJm8fZlnLqwnMGF6z2aUYnELvMVdyTOdKaoe4bjCR3y8dzyVLP9rMU+hEgQuU41pfR2twG6m2"
    "I6TN57aEZmvzCc32ULCwYKIoNOUxVE/Olnhk7A7u2PQt8kErihdH6nNBS9El1b8XRJdt2LNfMXvO9a9zo+8+fXpoePNYPXNuoYGh"
    "mnL1TxIiK/vVuzdeBFLG/X8W3UeyFZ10S0JKqq2Ugzs4ruX1IA7fvGnvs9u/bOknmdty8iErHhmxNNwoHbl5XH7CZykErc38fjb3"
    "nRqOLr+DzvD7JNo5YfwsQ2Cxsg0RZTz36TVzATsWhZiiK/DkTIlbH/8SQ/VHmpVDtY102FuT+7O/W/nQslUD+D3lBnYLgPFcf5wk"
    "72rNB52J994r0pITPndHyvrNnlLIPvfw7VwEykI6gxGwZitKwORMQhZGddIR3sjR5XegarJcgEDqldDmedWyTzGztOyg1w3G8/st"
    "0XReffxnaMt1TRhfcKRqWVS6ium5L5Bo94TxJ3hPAwIzQiCjGfhF9lgUmgqXWhMylmzmtie+QmjyqKp4VR/ZYuhd8oG9rTQyu/X9"
    "/evc8N+e2iVGXj3acKoqNhfAwyPKZ3/laIn2QfjtoQg07g+tVAllGFXLzooiA0E3M3JfZFHpg0094HaoG7xq2adpy80kPkh1AxFD"
    "6mNCk+PSpZ+alN83zfuzzCt8lrmFj+zC+BPZDwIZzQCg20PBPRWFphpS37X1u2yq3k1oC4DaejrirQnO/7uV9x8zMLBqt1rA7Nb3"
    "gybOv6EjH3QmTp0HKUfCl37reGREyQX7sxnOk4tATcARyBCBGUYJ2NUnCymxTmNu4WPMK/7bRI5gvG7QVZjF5cf/f+SDFhJf22Pd"
    "QAQCs32oA9Mkoj2Frs0s5GXL/p0Fbcsm8vvjiZ6Z+W+xqPQ+Uu3KxOpu5puRKoHZ0nR/OqWi0N7BaWm4Cnds+gZWIhQVxftcUA6d"
    "d+8EdqsFzK5KvfSvc39427MLeP6qkngFTM7Cw8PKF3/rsoTP/ixV2EMRKDBDGGp71KWCI9YuFhb/npn5r08CgaWeOmaVF3HJ0k8R"
    "SO5JdQMBrGT/YgdbqkrsMxe2pao0UjI3JDvaQJrhmvMJq475F47pPIVq4rCTjN8V/YQl5beRamsTvLoHKCWEZus+F4X2LAgdOVvm"
    "94M3sbl6D6EpgKptpKMqYlb1LX9gxqoBcX30mb0zQF82+0umcWF73s6rp957xZQj4X/ucTw8okTB/m2FtasikDR1cyBbEYn3QoHZ"
    "+1NtZUn5Cnqim4h9gDSLR5U05ZiOZ7Hq2I/gNMaTYEWwJqPaoYYy1FCml4S/fGbEf73I8t/nG958WsT8NmE0VgbrSurHwZI5qFo6"
    "zAWLV3PyjD+ZlOL1JBrQFt7JcS2vbW4yZdjTyCiCkBLKlh3eNdWi0FTE6V3bvksgEaDivXMF21aOvf9zAJavngIAWOebvum1TjNP"
    "FRgYqitrNnjyAU9p8caORaDtAxCZLRhSdK8zQFECvOY5puUNdOd+hGtWEK0EjMQxJ/Ys55LjPgYYRmJlsAaFAF6yJODfX5jnOy/P"
    "8+HzcjyjM2VxOebvV+S4blWez12Q55XLAtrzwmBDGYkh9jEXLfl7zp6zitFG3Ew8ZT19bcGdLG25vJm8yu9Q7t0tBaJEZtMOkNiX"
    "otCexHVkStw7uJaReCPWRM3kUB0v7vK+5Rr0r8PtPMOCnXP+0o/f/JYTjgmE54zFHg+mLRKuu0/ZsFlpy00t3z+1IpBMDFo2KH63"
    "DJCFh9kMCmS4qaojpue+xlByejPEEkphRC2F6aVzWNR2JuVoLRcd08byecKijmyPkGqiDFYcm0djvPfkR1MKoeWFiw0vOirg4WHP"
    "Tx5Rvnn3GI+MHM+81vOpJlAMI1IPTh1g6Ml9i0C2YSTGUMNpESVsmtrvgg0yz78dANLMjO5rUWj3EcFo/Dj3D/2IE6e9nMQNmcTV"
    "fGRLR9fTu8+BY3/Y26t2YNIys50C5+UG1nmxwcVt+SDYVnepGAm8wjd+5yeDeD9RumMRKLN1ZvBIHn/Sh+9o9NGmz+1gKHkOW+Pn"
    "MRivpOEXEJmsoXQ0hk3VO0n0Oma33si/nDfK8T2dhBbqqTLcUMazmHEc45wDhbgRU4gKE693F4VXLjOsOq6Nu7c9xI/+cBH3DS7H"
    "8GJ6iqfSlgsJDTxY/Tserb+GjnAdndGNtAa/JDJbUAxei1lKeycwKIZInpjIf9BsDxsvCo00NhJkQm7/JphE3Dt0E8d1X4Bki069"
    "lUiQ4BXAD5duWrt7BmD1Okc/OK8X1VOPguQt3D+k3PyopxiOJ2D2h/oNztdpK8yYKAKNp0ekWQhSzEQiaNdGP4+heDlVv6iZi4fU"
    "w7b6MA13E+35b/PcRXdwQk+dnmKJxAdUE0Xj7QJvPAqo1BrN74VKrUFruTDxeuKhUc/u66j2gKVdDQbr32T9lmv57aZlPDb2IgLz"
    "PFqjHoRZPNF4JY/XX0nePkJ7+OM9gMGgBJOygfKkotBg7WECm9uvWabqCU2eTdW72Vy9m2nFZdRd1SSuKqr+RW979h8K/evm1bIi"
    "UZYfCHagf8FvfeszlomRZ1YTVQ+mEAg/eFDZXIXOwn6q/10UgRKnzeJHlgTN6uRCIKMYGjsZfQU1vzBzG02SaKSQ6p2Uct/hWTN/"
    "yDHdjzKjFGKlSC0tMNTwCIrZqXVAgCRx1OoJphn7NeKURpyQi0JUdSJiAKilSjW1hKadM2YrZ8zewObqr7l76zXct+05DNfPx8qz"
    "yAWWhp/D4xNgeJT28Ec7gSFAEayMYsSh2ObMdQTW0pmfy/1DP0dE9n91tBica3D/0I+ZUToJUJNqw0dBeTZUzgGu7+3FDAzgdmKA"
    "5UZZp1uUF3fmrNlWd6kxEsQe1j7ks8LNUxR/k4tAsfMIWf+4EU/e3ocnx3ByBtvicxmKV1BtGt1IJjydByNDFMN1LO68joUdv2Zm"
    "uUZki8Sug2qiZO1kbsKATx4foVKJcc5jTPYm75WxaoN8LnzSM2ZvURTHWAxQpDUqcfbcKs+e/Q2eqFzL/YPH88jICxlrPBev07AC"
    "DT+bx+tPBkNb+HPy9kECGSLWroms534XhZ5EAx4rEY+O/YqGG2u2oKs3EopX/hS4frIbCCarfwHdBOcl2TYskrfCQ8PKbzYrhYCn"
    "vGb/yUUgbc6IOo/U3spweirVdBE6PvCauRwx0JHfwMyW7zCn9Yd0Fx+hEASkvkjs8xmYxDWNtTeaVCrVxg6JHzFCtR7jXMYYuttQ"
    "C8CTKiSxRWinp6jMKt9J3f2KbbVreGRkORtHz2db7SRSbwhMBoaNk8DQEf4kY2DdKRTcj6LQroV2jqH6w2yr3UdPaSmprxjn64Lo"
    "yj7U9K+TdAcAKIj040fefnJ3zSWn1lKPV0whgFs3ZvTf8RTU/66LQDLxX6dFNtZfjkizVcplXqo1t5E5reuY1/YDuoq/IWerOC2S"
    "+nYqiSLiERxTbQ4SERpxQiPesfY+4RYaMeViDt1LnJttH6eAI/EQuyJGSvQUK8woD5C4/2FbbSl/GH4uDw+vZLgxH++zcDr2s3ms"
    "/vJJCSdpsuP+F4V2lbZOXJXHxm5nRvkZgErq62rFHlU7697j+Cnr+1DTj/iMAXp7DQMDbjRJn9WRD1rHEu+lmUv9xWN6QDZAf3IR"
    "qKmORVG12bIxD8VomAVtNzO//Qaml39FPtiC15DUF6mlHRNGN/uVMoWxaiPz87tATaXaoFzM7au0QZo7uCTeErt2jHi6i+uZXrqd"
    "E6Zdw5bqiTw0fB6PjpzNaKMna4ETMJIhXYUdikJxOoaR4Cnsl6AYCXi88tusV0CMqJLmgpagrtvOANazfK1hHU0ALN0kWUeOnhEZ"
    "UcAHghmO4beb2c+8/47+32lCIeygLTcd38xHJN7gFXJBwuzW25jfdgOzW39GOXoMRUhdgUbaAaLNbJ97CvcAzinVeozsAj3GCLVG"
    "TJI4Amv2M9OpSPMeE18k1hJGUma23Mzs1p9QTaaxcfQ0Hho+j8dHn00tLWCadQnFUYraaYl62JQMYSTc73hbNQsHt9UfpJpsJbJt"
    "JJqMO4gzgWt2cAEDG9ZlW5wLp6WqoiBRINw7pDw0ouQsT3HrFgFxtOd6iGw7tSR76J7Seua2rWVu61ra8/dhJCX1BRppWxYly/YB"
    "fcrVPCPUKg2SxE2Iv50v55RKrUF7a3GvbmDvT+ybrklIfDlrCLUVFnVex6LO7zDSmM8jw+fwh+GVbKmeRDWxFEPozM1iU/Wu7Z2y"
    "+5sUkpBqso3B+h+YVT6ZmIZxPka9Pxkg25QSCQBZNYC79bUnh/hkaZwqqkhk4O6tykgD2p+y/1e2VurMb11IT/FxuorfZ0H7TXQV"
    "NxCYKs7nSXwJVDKKP0jb5441Y/89uYhKLaa1XDiwpWSyzldVS9wEdyncyLJpn+PYni8zWDuaB4fOYVv1fErRUWytfI8ZJf+UOt9F"
    "BKcxW2u/Z07LaQgqqSYoLL7ijHun/fPNsklRCbQPkX50cZTMSWB2nCFfjMDdg82Z/xSyf6giYchlJ3VxyZLbeda8V2N5FNVcc7Z3"
    "gPiJQToYlwBx4qg34t3O/p1FYiEX7tCwemCu7YzmNMKleRBPR+Eeuot34FjDrFLEUV1dXHt/SKNWxZj9c0fjZhusP9gUlSJeEw1t"
    "vuQkWQJsWtWLMeMt3w31R5VCG3qvXkQk9XDvINinGv+LUG/EvPmKv+I5p7cRjz5GrNNIfHFiQOQgbw4lRqjWGrgp0JhqM0t4kJcd"
    "yKRnT12ehk4nrg5y8tEp7/m7N4J5iqOiHiMhw/EjpL6etaypuMDmcOKPzaQfYsYFIMKiIItNvBWopvDoaFarfiqXDSyVkRHW/HIT"
    "+qqPECx8FlS2NIXYoVnc4b1SqcVTChe35wT8IVt7JNZAdRvSswD/mo/xzXs8Tzz6OFEUPoU4YPueRA03hjQbbQQDKkcBbBy7Tcxt"
    "G8ea222bRaa5rMtKVjvfXJ3aUq89D76nWCzyw+t/RNrwlF/994SnvAitDI/HUAd1cI3IRKp3Kn33k1PFYg42DQgYg1aGCI87g5bL"
    "r8S0dHP9tTcQ5XLoU3JBmvUIpCPU0m0Ysdk5CHgMuhBgZnlUzckzy81DjpjrdXyJFgzXs+paFqI8tdlXKOS4595H+fUvf4vkQ3IX"
    "/DX55/8FGtfAOzDmYHItlVpj30AsMFarH9zdSiXzrVodJXf2xeR7341paeEP6+/mtjvupVjM49xTTAghpL7RXEpnARVVh0dnA7Bi"
    "hTfjDSAGne6aKWBjYFsd6g4OxCQwRqjXY7574y0QGHx1lOicV1DsfTfYAI3rYOzBsD2p81Rr8T7NZiNCvZ6QJO7grEE0FlwMLqFw"
    "wZvIveB1uEYdDS03rrudbdtGCEN7QEDm1TXXTWQAyJaV0wPQ3y/e0N+c4CI9LjtmQ6zA5lpWFj0Qj++9J5+P+PFP78CPVLFhgI4N"
    "Eiw7m9KrPohpn47WRg84CMQItXpMkrp9fg7nlUq9ceA9lLFoo4LkShRe+X7C018C1RGMgKSOm9beliWiDhD9KJ5aum1cb4mqA9XO"
    "15x5V8t4fWP8nLucTpo59ZQDtm/vuBvYcNeDrP/tvUixgIrNHnzmYkp/fhXBopMyXWDsLsWh1/27n/1V9CJQrTXw+/hHdU/3aSxa"
    "HcFOW0jxz68kOOpkqAyhIphCjiceeIxbbvsdxWIB7w/UBuFK6hs7ld8kzJkkyJgfuOs1x7QItDttFoYEhhtN8XeAZoC1hkqlxvdu"
    "+AVEYfaAxkK9ghRbKP5ZH9GpuxaHCpQjoRhmdfLUK073LE6lKf7qje11/30NX6fy+0qWJEu9NtPaQmvO7FHsFV/9QUzXbGiynnMe"
    "LeT54bpfsWnTNsIwOGD6QxAabrRZVxBUHQplK1H7BABKYkNVcrr9BLVm7ftAhmKeXC7ihh/+Ej88RraXXNMfpjF4T/4lb9mlOBSB"
    "G++v8bstMYVQ6Cha2nNmYmnaBCB2GvNGnOKc7heGpTmb63GywyTQJhuNGzw0QlvO0FG0lCLDH4YTrvt9ZWKt4M5ir/Dy9yJhDhq1"
    "CZdnjCBJyne/fzPWGA708cOJr076TEXEBFFKbqIWoJF9UjP7gY6AvFeKxTx3bniA9b+9lxNOW4YfyzJd2SB5qGfi0HTOovZ/P4rG"
    "dTQskDee0ML5X36MuW0hZ8/Nc+bcAidOj5jdEhAFJvv1VGm4rKlMvVIqRIxEAXGS7rOY8wpBYGgp5idOHvMKkYF8aDId55SNY447"
    "N8X87JEaNz9S5zePN/jYC3soR4aqE0waA0rhgjcRnnYB1McyZDXBraqYfMQTDzzGL365gWLpQNL/dhbYmbec6I4tYYfistZQbbqB"
    "E84+Ce91ewQ4vu1LZSgTh+3TqH7tQ/itj1LPt/DcRUX+v5dM58KvbuRnD9cohMN0FyzHdYecNa/A6bPzLOuJmNMa0EiVRqpYY+ju"
    "KLNx8/B+eE6lq72FMLQ4p4RWKITCE2OOXzxW45eP1vnJwzXu3BTzRMVRTxWvyhcumsHLT2hhuC5IXEGKbeQvejvB0adBZTibWZPA"
    "6LzHTtD/IJ2dbVmz6iG6AgCJnZDfsYnqYMTAk93AFW+/ZLsb2DlEmiQOa9/8Z9L7fsWgtvK8o0oMXDyDl3/9cXKBMBZ71j1U48YH"
    "akRWmNsasKA94L1nd3LG3Dy1xJPPhbS1FBgcru6xDrAzW7WW85SLOVLnyQWGu7fEvH/tNu7ZFvPwcEotzbKkhcBQjoTUK5984XQu"
    "OamVwSrY+gh25mIKF78T0zMPKkO7jHKMHFz6Hwfzk6IczVBoAIrFcipCIpP8XD44GADY0Q1IMb9ruttZHJ7yImx9hMGK40VHl/mP"
    "F0+jlmTs0ZY3dBUN7XnD77fGlELD0p6IuNl06r3S3lIknwumVNxRVcLQ0tFWQn32GYlTFnaEzGyx/G5TTDkSuouWtpwhCmBbzXPV"
    "ud385cltDFY9tjYu9v5xB7G3q791sOkfIJDcJDUvmQcQk0wAoPvjt4yoMmhNs2qpWQewyIEH5IQbuHE8GtDdJ0smi8M/+Qusq7Nt"
    "LOYVJ7Xz4ed1M1jzeM2OhH2i4njVM1r5+qqZtERmYu+hcUXf3dEy5Wigq71M0KzCbV+9DP92wTTedXYHm6q+KaZgc8XxrrM6eNtZ"
    "nQxVU2x9bLdi70mz0HmYRP8HUv1Pnv35oL2pAxQRi6JjVR8PTgBgXCxOZoDIHpxSzYQb+MFO0cBu06XbxWGx992EUcjg4BhveHYn"
    "Hz6vi5GGZ1PFcdkJLVxzwTSqiafhdIcEjqqSiwI6Wot7jOsz6i9QKuy4d5E0Q73hqueq53XzjjPa2Vr1bKl63nFGBx84t4ehkTpG"
    "04nMHkkDXLrHNLcxAuP0bw8O/QNYCXeKbyQp+igFCMaXg4mwyYosRVS9QncBQnPgb2ncDay/60HuWn8/y045Fj9Wy6KB3WVkdiEO"
    "B7c8ytue08PDw45HR1Oueck0Gqk2W8d3/XfbWopU6zG1XcT2qkoUWjpaS7sEyfgipuG655/O66aWKFtqjn96/nRGhkexpTaKF70d"
    "uxuxt0v6z0VsfnAjt9x61wFO/ky+b0Mh7BwHlxqxAvHgx285ZiRjgGW94+tlNtnsPFx1HjrzPOWFoHtMCo3VWPvj2yGKppZtmywO"
    "L7+KaNFJjGzexgfO7eE/L5xOvAfj70zvdpe1dqGrI3ttT7kBERite/7ped38x0tmMjY0hJm+gNKfX4ltZvayWS97ZUIt5PjpL+5k"
    "0+aDQ/9ZT0BAIehobi0rKmIRYUsThGJuu/H+ZrZFHzbNTROch448lMPtp3scaBaIooDrb/gFVGpN+ptiEaVeQQotlC7pIzz1RSRj"
    "wzgFp7JX4293BaUdev4ydihQzEd7FYrja/oSFdzYEPbYMyjtReztFkxe+e71N08k4w+G+rcmohC0o00ANHdPeQxgYBVmohwMPDC+"
    "9CpVaMsJ3UUmdvI80DqgWMzz69/ey+83PNCMBnTqIGiKw8JL3kLh+X+BNmqITq2sPO7ni4UoS/AoU9IHk3WJoFAbJTrrYopTEHu7"
    "o//Bhx/npz//LaVSYZ9rDlOB2Phi3ELQidesIGYwKPYBgBvvv80YNkzLmgCV+9NmP6DTbPbPKmeHOx2UBERgGRke4/s//CV+vDaw"
    "D2XOHcThqkll5SluKd/VXm7qDqW7vTy1CEEkA1+zjJt/4dTE3q4mgC/k+NFP7uCxx7ZknT8HmP+zVHZKMewiF7SgZPsPKYqKvw9g"
    "ZvlkNSwdaK5blvvGYu+MiFVVDQwsbm+6gIMQDmRuIOJ73/85xjnE7OOCSJHM2JUhgmXPycrKHTMyA+3lhlWVXJjN+raWIoUpUD8i"
    "4B1SaNmhjNssn+3zs5so5Lrrb26614MgtMQ092OaRWAKePUgmNQ3sF5+B7BhGmpkdfbXe0z1IVU2jit/BY7u3L5G72CEg+VygVtu"
    "u4v/+NhXsd3tGQvs60wwFipDmDnHUbjgzVOeSc57Wkp5OlqLuKmwjwga18k//y8IjjsTxganJPZ2vtLUEU7v5NrPf4fvfO9mWtvK"
    "T7nzZ/daxdOen99cb6hqxJokrdWNRvcArBnAGwTVPox8/N6GGP1dzhqM4GMHx3XJlHcA318QFPI5/vZ9/8Znrv5vbEcLrjlD9y2s"
    "CKAyhJ17LMH8ZWijNmVXMGW2iRvYafMJlpwCo4PZ39zHK3WeoLuNb37uOl77pg9NOTW9XwJQs8Uh3YUleHUoolZCRPSBD/1s3sbx"
    "IlFzlJab5g9+GZgsFIydMq9VmNMixO7AVweZlKVrayvzzvd8ig+891PYtnK2n8b++MQgJDxxJag7sKGLGDRtEC47Bwqt2efvs/Ed"
    "QXcb13z0K/zF6/+RXC4ksPaA+/7tAjAlH7TTkV/Q3IreeGtyIObXgmhzO/nm5oFNIZg6/VniFREkaYaCx3dDwx28Bu5MiXu6u9u5"
    "+l++xAfe88kMBLqPIDAGGjWCo0/NQrIkPnDixaVIqZ3w+LMz0bcv7KIZ7Qfd7VzzkS/zznd/krbWclanOEhdp+Orgjry8ylFPTiN"
    "GV+FLPifAqzfxPZiEAMDHiDA/mosTqtWxKqiInDaLDmgnUG7BgE45zIQfOTLGQg6WlCRfVuj5xKk3Em49Gw0qR8YN2AM2qgSLDkF"
    "6Z7bBIBM+cGceoJpHVzzkS/xzvd8kra28gTwD96VLcadXjqeQHLN1dBqYzemqvpzANbhJwAgZDqg55O3P6ZweyHIdEA9hdNmCh0F"
    "9nlH8P2aaE0QfPijX+F9b/8IJh+h1kwdBGIgjQmPPwcptIBPDww6bUh04kp2ON9mCszmANtW5uMf/E/e9d5PHyLjZ/ccSI7Z5Wc2"
    "t5/FByYv3qcPlu2xdwD0I36nYlBTBxi5MbKZDqinyqIOYVm3UEsOng54Egi62vjXT6zhTW+4CpMLpw4CEYjrmBkLsybTRu2prTkQ"
    "A3EdO3sJdv4JWbJnCqyimq3Gs21lPvDeT/Oevs8cMuOPrwVozc+hu7CE1NcRjA9MXkF+tPPB09ufpqkDUPftsawf3HrNNlg8Z26W"
    "EDpUx/SkqWPGjC4+/6XredPrr8LkMiaYcrJIIXzGuc2E0VOLpdQl2eyPclnyaSrG16bx3/NJrv7Il5g+rQNVf/Bn/kT832BW6Rnk"
    "gzZ8xgCi6kRV/udJHm7i9wYGvIJ0t935q3rqNhQDI0LmBs5bZGjPP4UdwvbjSpKUaT3tfP7L1/Om1/8jJh9hwmDvIDAG4hrBwhOx"
    "MxdBUt8/5IpAmmA6ZhAc+2yI9/456jPhZDtamsb/Mt3d7aSp41DYfpz+jYQsan/O+FYzak1oG+nolkbifwCwOtsbYCcGAM2OhMUH"
    "Yr6VDzMdUEuVYzqFU2cKlUPkBiYzwbSedr7w1Rv480vfTz1xmFyE3xsSvYNCmfD45WgS758YFIPGNYJjz0Dapu01w6heITCYXMg7"
    "/8+H+OePfoXu7kPb35fRf52uwiKml5aSuBqCcZEtqiDf//gtR4+s6VUrk84Q2GlkVmTCwPuBsUa2j1vW+gwXHZMd03KoT2tLU0dP"
    "Vzvf+L8/4rJL30c9TjD5cM8gEAONOuHSszBt3eCSfb9x75BckeiEFU3jmz3PfGuQKORNb/wnPv0f36Srq+2gZPj2TFqGVBssbl9O"
    "zrY2S8CIVyeIfmWXhLnDB/T3e+3DdHz0jl83vN5aDi1GcGOJ8twFhqM6hHpy6I9sTNKU6dM6uOGmW7nskvdRj1NMfg9M0CzaSOdM"
    "gqNPa2YGZZ9nv11wAmbWUXsM/Xxz+y+Ti3jT66/i81+6nhkzukhTx6G+nE8pBp0sbl9B4muA+MDmbMONPpyX8Aay3WD8bgEwORqw"
    "Rq4Js/3SSRxMKwkvPdZQTQ/uYt49aYKe7vYJEFTrMaaQw++OYrNdoQhPfC4SRvtWY2iuColOfG5Wa9jN73rvMWEAYcibXv+PfP7L"
    "1zOtp50kSQ/5+IhYEl9hYfvZdOTn43wDQXxkiogE/92/bmG9b/lNducjZJ5sytXrMt6wsmawlm6OrBgRtJooFx9nmFbKAHE4zu1M"
    "kpTurjZ+sO5XXHThFWzZPIgpFXG7mm2SiUE791jsvH2oD0zO+x91crPOb3bhITwmF1FPUi55xXv4wldvYFpP+2GZ+Zn28wQmz9Ku"
    "85vKX1REbC0dia032a5gK1b4PbqA5vOr9i0POv/ptmGQz7VEVgRcLYWjOg29x1lGG4eHBcY1QWdHC7+8/W56V72bLZu2YcuFXYNA"
    "dd/rA5Pz/sXWXSaTvPOYfEg9Trjs0vdz3fU309N1+IwvYondGAvbzmJm6XhiXwUxLh+0Cur+7wd/vOCB3l61/f2ydwBk1zqvIFj7"
    "0ZF6OmaNWEPGAq8+ydJ9GFlgHARdna38Zv399Pa+iy2bBrGtu2CC/akP7CXv753HFCLqccpll7yPG266lWk9HSRpyuG6VD3WRJw0"
    "/eLm6erZ08eu5q2Nrsr+d4C9isDtYhDPml7T/aFbHkk9a9ryVkTU1RJY0mm49ISA0YZizWF7ZpIkpaO9zG/WP0Bv77t47A9PYFtL"
    "TwbBvtQH9pL3985hijlGxmoTxu/pPjw+f+KWxdJwYyzpWMms8onErgJqXN62mFQba//hpvm39fWpGRhY5aYMAADWD6iC2EA+ONZw"
    "FSvGGEErsfLaUwLmtxvq6aEPC3dmgo72MuvvepDzX/xW7r3rAWx7eUcQ7Et9YA95f5c6TKnAls1D/OlLruAH635Fd1fbYTU+NA+T"
    "tmVOnXEJzjfDXUFSbagY3gcqG/ZweuhuATDOAu1X3Xp/7LimtWCNoK7hYGaL8LYzAiqJ7nZb9kMJgtbWEo9t3MrLev+We9dnIEjH"
    "DTPV+sAe8v4uddhygS2bBuntfRd33HkvXZ2th83nT579dTfCM6dfTE9xSRb6qbhC2GoSV7v2gzct+Vlv74CZfETM1BkAWL1+QLUP"
    "E1lz5Wg9HQxtxgLDNeUVJwSsWGAZPsyuYBwELS1FHt80yMW97+Le9Q8QdLWRTvbLe6sP7Cbv71KHbS1NGP836x+go73lsM98wZC4"
    "OtMKS3jW9JfTSMcQjDZPN03FyHue8vHx/f14lvVKy5W/eCJ22l/KWYOqG9/Pf/XKiEIgB2XtwH6BoFxg46ZBXtb7Ln798zsJOloz"
    "d9CsD9gFJ2BmLMz2HRCZ6H1UBE0SpH069pjTJ1jCpQ7bVuLB+x7hZS97J79d/wAd7eXDPvPHAes05Zw5byBvW/HZtvmuELba1DU+"
    "+YGblqxf08tuff+UAADAqgGvvb22K1/65HAt/U05FwQi6sZieMYsy9vPjBiqH34WGAdBuVRg0+YhXvqyd/KLdb/CdrVl7kBAWjso"
    "PvN5BD4mtIbQSPYvMASuRuGE52B6ZiOiuDTFtpe5d8OD/OmFV7Dh7odoP0KMbySglgxz0rQ/ZXH7WdTdKIJ4KzlbS0YeL4Wmr69P"
    "Te/A3g8eMFMAWrZYoH9dKl5fn3pVg2AFHa0pb3x2yLmLAobqT31X0QOSDnWOYjFHI0l55SXv4xc/vJVgWifbtg6x7ZFHGJmxjG1h"
    "J1tHG2ytuexfJWGbLzA651kMPv44m5/Yiu1o49719/Oy3nexcdMgba2lI8L4IobYVZheOppz5ryW2NeyPQYQH5q84P2b//bGxcPL"
    "NiCyl4Ojx5OeU4s1+5YH0r8u3fbu0z/U0RK+Y7iWpmJMkI+Ex8bg/M9VGa4rkT046wn39bLWUK8nhIHhm9/8MO2tec4+9zIKhQLa"
    "qKGTC0SahYBBoYUtQ9v49ppPMGfBAs5/4ZvYtGWYlnLhyKD9ZrO3orzimI8yo3QsNVdFVV0+6LCVdHBN3w8Xv3xNr9pVA1Pbcn3q"
    "c7Z/ndPeXtsxo+N9I/X0rlLOBuO5gQUdhn85P0/slIPcPrgPTODJ50MS57nwwrfzxBPDvOeKv+S+R37PcC1la82zteqyfzXHSEP5"
    "/cP38JeXXkR3Vw8v/JM3svmIMj7Ng7JHee68/8OclhNpuAoG8YHJmdiNbQ7iwpv6+tSsH5h6G4zZB+zpACBv+V7De7kk9RpbI4xH"
    "Bc8/NuS9K/Nsqx4ZemAcBLkoxCv86UvfwZJFi3jZC1/E8NgI+SiY0AD50FKpjHHWyadxwQvO5cUXvp0tg6OUSkeS8QMqySCnzujl"
    "5Gkvo5oOIWI1a/eKxLvk8vf+ZNbmZRuQ8X6/A8sAwKqBAad9y4OOD9x8eyPxbynmAouoCwyM1pS3PCfP5adEbK4ooT0yQOC9J4pC"
    "gjDgdX/9Yc5+9mksmDuLWi3L8qlAnKS0tZd56Yufz5ve/q8Mj1YolwqHtJljr6IvHeLojrN53vw3Z8fBYUG9K0QdQT0dverv1i6+"
    "rm+5BlOl/n3WALvSA0PvP+O/21qjS0draWrEBMYKQSBc9uUK37s7oad08BaX7vMgGkO93qCtrYWFC7v42S23EgRZb2Qcx5z6rGcw"
    "uDXh0cc2US4XDnkzx56SPbV0lJmlo7nkuI9hJUeqCdkhUK1BNRm96W9/MO/c1cvX2uwYGNknBbZ/ZL060wNtEv1VrZre0pILAkWd"
    "99k5f9esKnPuUSFba0cWE+TzEWNjVe666zEK+RLeO7x6CvkiD9y/jU2bt1Eq5Y8g4wc0XIXpxcW84piriWwBpwkoLrTFoJFWH/CN"
    "xssBWLfW76vx9xsAIihLB1T619XV6UWN1D+aD60FdamHQgjXvKLMM2YGbK0owREDAiUIsuVYoSllp2gAUVDGe08YBgdhnf7+z/xG"
    "OkZL1M3Lj7mKlqibxNURFW9NYFTTSt1VLnrvT47evKp3wPTTv1+o3W+5Jv14XdNrS/0/e6xaTV7o1I9FobGC+kYCLTnha5e3suKo"
    "kC1jRw4TjLdmWxsShS3kglLzsGYOTdv2VEJYCailo/QUF3L50k/SkZuZKX4x3hiLkUAarvan77/pmDv6lt8U7C3bd8A1wOTrpr7l"
    "wcr+dengP5y1opQLrkOkmHr1iJhcZKg5uPyLo1x/d0xPKUsbHxnDfGReVgIqyRCzy8dy6XEfphR2U0vHUEQNVo2JTD2uvPIdP1z4"
    "lb7lGkw+BvawAGCyKBz9h7NW5ArhdSDF1HuPGBOGBjXCFd8Y5XO31OgqZaTj/xcFOxlCEDGMJYMc1/kcVh3dT2gKNFwdEA8WY0JT"
    "SyuvfMcNB8b4BwwATwJBMbpORIqpUydGrLFCmDf8y41Vrvz+GLlAyAeHZr3hH8NlxODUUU/HOGvWKs5f+DacehIfg4pHLEZCU0vH"
    "XnnFDQu/8pmTbw1fd9spyYHKLXLAQXDl8hX5vL3WGlNupM4ZY6yKkCtbvnNHnSu+NsLmMU97UThC8iyHlfLrrkJgIl688M2cMbOX"
    "ajKKw6MeJyawhsBX0tolV9ww74Aa/4ADYDIIxq4855lRPvh2mAtmxQ2XipHAq5BrsTy4KeUtXx1m7T0NOksGI4d22dkRQflisnMZ"
    "kiHmlI+ld8l7mN/6DEbjIQSDw6ehKQZO3Vg9rb30rd+ff8OBov2DCoDJIKhevXJ+GJqvBcXwlLiapmLEKiJR3uAQPnLDKP9ywyip"
    "h9a87PUUkKfPrLc0XA2nKWfNupgXLXgjkS1RS8cAg1efFoL2oOFq99V8pfct31t4+8Ew/kEDAICu6bWyasBtvPq8UldOrwmL4SvS"
    "Wpr1XxhjjBFMyfKre2Pe980hfnpfg5a8kAsM6dNUIRqxOE2ppmPMLS/hJYvexNLO5dRcldQlgHivUIw6TS0dvbFSG730rT9c/ETf"
    "8puC/nUrD0oL0kEt3Glfn5H+LEERf+y8t5nQfMhaE7jEp4gEKkKQN7hY+OxPxvjoD4Z5bNjRVjAERp42QDCSnQJWTccoBmWeO+di"
    "Vs75M/JBB2PJGJq9nlrJBSIBjbR+1aPf/fR7++n3+1LaPeIAkCVXEAZ6jawacPHHzjvLRvazJh8c42qpz47TMcaoQfKWR59wfOKm"
    "Yb502ygjdU9bPgNC8zzDP2LDVwhNyCnTzuEF8y9hdulYxtIaiRdQ4x1oMWy3dVfbGLv6G177ndn/o6isZrXsb4bviAHAzrpgS98L"
    "Wrtm8kFC+yaM4Bs+xRvrnEhoLQSG3z0c85mfDvPN34wyVHe0RIZcYPDNzReO9HjeiCH1KTVXI7IRz+o+nfPm/imL255B7JVamuAJ"
    "1RM4K/kgMDnqaf3L9WTsitddv2DjwaT8wwaAyboAIPnU858f5IJ/JhcsY8zjHKk6Y70TiUILxvK7Rxp88bYRvnXnMI8MJ0RWKEYG"
    "29xh60gBQ2Z0waM0XEzsYjpy7ZzScyrLZ53H4rZlpGqoJDEei9fQeQJbDLupJPWHlfRdl1077csAB5vyDysAdnYJj/a9uDhrLm/3"
    "Xt5pwrDFjzm8w6la4x2SCwIwlse3pXx7wwhfv3OYOzbWsrOAAiEfmGzrdwWvh85NZNvGNzddUyX2CbFPCIxlfnkOZ04/ndOnncHM"
    "0jwaHipJgseChi4VawpBl9TSOPEEnxir1T7wV9+ft21Nr9reAbzsR0XvjwoAu2ID/cwLFnty7yWVS00Uhr7iSB1OvTE4kcgESGhJ"
    "63D7ozWu/d0wP3pwlHu31RmLHaEVcjY7R1Aka2NVmDju7UAZG7KOvNQ7Yp+SeEfOhswu9rCsYwlnTD+FJW1LKIZtVFNHzTm8WvUa"
    "ei/WFGyH1LxDNfh6w8cf/LP/u/D2wzHrjwgAZIOJZNvSrEsBGh99yTODIHiPOnmJDaNIq47UkXonxnsxFktkLYilXvX89ok6P35o"
    "lF88OspdW2tsqsQ0nEeEZrtXJiKzrtntD6xTuzd8c5+/1HsSdc0ysqUjKjG/PI2lHQt5RufRLGpdQDlsI/ZCNXXECmjknQQeDYJ8"
    "0E7FxaiG1yci/3jxNxb9aNzwh2PWHzEA2C4Qs5NLJhjhXy863hO8Rb1cbKOonYYSx86rt947jDpjAgxREIBYiOHx0YS7t9b5zaYK"
    "v9ta5f7hGo9XYgYbCXXnSLxOuImdTqadMPnEa0BoDDlraQ3zdOfKzC51sLA8jSVts5lXmkFXvpPAFGh4qKWeRIVUjaKRd1gJTNGE"
    "QZnRuFFHw/9JCP71wm8e/fPsedWsJju9+/DrlyPo0r4+w7IN24Hw0UvmuNRdpk4uDUywFBNA3VFP1OPEO2+MehFRK5EYQgkAA97Q"
    "iD2DNc/mSszmasrmWswT1Zha4hlqpIwlaXZ4goJHyJmQjihPaEO6cmU6ciU6ojIduRbKYZmcKYCExF6op0JdldRbPNZD4D2hiORs"
    "ZMokKtRS94An/Eri5L/O/9ZJ9wD0NQ0vR4Dhj0gA7A4It7725PDko5YuTz29OHl+YIL5SACxpx57vJNUveCcGLwRMGLUYNUSYrDY"
    "bF9sb8ELeIO65lc1OAK8Bni1OAJStaRqaXhD7IXYGxIvOAL13iqE3ovFaRAEtkBoiiTeUE3d4w77A/HhQKkR3HDKt0+pZlS/xvYu"
    "7dUjyfBHNAB2iBhWb9cIAHr1paW0Yc7x3lyAkxXemWPzUV7wAonSiD2JQ/HivDfgBfVGvEfUG1EviLeobgeAJ8CpwXnb/D5QFate"
    "A1UsTgO8BkZMaIzkCUweT8hYkpCquddr8BOV8NrURjc950vPGRy/15uW3xSsXbHW9/f3H7GlriMaADuIxTW92Va2TVaYYAoeXhq7"
    "4Nni5Uzn5JnqWBzasCUwYTbjHZBmaeU0FbwH7wTnQJoASAlQDUAClBAIEYlAsu9TDailnprTqsc+oER3KMFPRcJfmKT62+MHVk2c"
    "tb6md40F6B3oPazi7mkFgF2CYf0mmcwM49fYe147M0pzC53T49KEJaJmAd7OSr1OF2/aRU3knZQNNvBOQA2OkNQb79WOOLGpEmxV"
    "wi1Og41OzUPeB/eJyd9VT5P7jv/q5Y/sbFjtVQsD8Edi9D9qADw5jOwTWGtYNk0ns8Ours2veUdLd84GQ0nSbryJSKxCjji04lNJ"
    "c2mwLZWi6/niW0b2ZEXtXWPXbuqRFStWePpF5Y+4zfGPGgC7FZAbNghLlwrAWmAFeNlHP9zX12dWb1gmLO3JxmjDZl29dL329/cr"
    "T6O+1v8fNDZpIg+kY9UAAAAASUVORK5CYII=")


def set_windows_app_id(app_id="FoxDen.Switcher"):
    """Windows groups a .pyw under Python's own icon unless the app has its own ID. Call before the window."""
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except Exception:
            pass


def apply_app_icon(window):
    """Put the fox on the window title bar and the taskbar. Returns the images (keep them alive)."""
    try:
        images = [tk.PhotoImage(master=window, data=d) for d in (FOX_ICON_128, FOX_ICON_64, FOX_ICON_32)]
        window.iconphoto(True, *images)
        window._iconbitmap_method_called = True     # stops customtkinter swapping in its own icon
        return images
    except Exception:
        return []


# ------------------------------------------------------- tray / one copy ----

def make_tray_image():
    try:
        import io
        return Image.open(io.BytesIO(base64.b64decode(FOX_ICON_64))).convert("RGBA")
    except Exception:
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.polygon([(8, 26), (14, 4), (28, 18)], fill=(155, 77, 255, 255))   # ears
        draw.polygon([(56, 26), (50, 4), (36, 18)], fill=(155, 77, 255, 255))
        draw.ellipse([6, 14, 58, 60], fill=(242, 121, 58, 255))                 # face
        return image


def claim_single_instance(wait=0.0):
    """First copy: returns a listening socket. Later copies: ask the first to
    show its window, then return None so they exit. After an update restart, wait
    up to `wait` seconds for the old copy to finish closing."""
    deadline = time.time() + wait
    while True:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)   # fresh socket each try (Windows)
        try:
            sock.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
            sock.listen(1)
            return sock
        except OSError:
            if time.time() < deadline:
                sock.close()
                time.sleep(0.5)
                continue
            break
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


OBS_ERROR_HINTS = {
    600: "OBS can't find that scene or source. It may have been renamed or deleted in OBS: click Refresh and try again.",
    601: "Something with that name already exists in OBS. Pick another name.",
    604: "That source is the wrong type for this action.",
    605: "OBS is missing the plugin for that kind of source (usually Browser Source). Reinstall OBS with its default plugins.",
    702: "OBS couldn't finish that. Check it isn't busy (recording settings open, a dialog waiting) and try again.",
}


def obs_request_error(exc):
    """True when OBS answered with an error for one request (the connection itself is fine)."""
    return exc.__class__.__name__ == "OBSSDKRequestError" or hasattr(exc, "code") and isinstance(getattr(exc, "code"), int)


def obs_error_text(exc):
    code = getattr(exc, "code", None)
    hint = OBS_ERROR_HINTS.get(code, "OBS said no to that request.")
    return "{}\n\nDetails from OBS: {}".format(hint, exc)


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


_FONT_CACHE = {}


def safe_font(family, size, bold=True):
    """A font for previews; falls back to the default if the family is not installed.
    Fonts are cached: making a new one on every keystroke slowed the Themes page down."""
    key = (family or "", size, bool(bold))
    if key not in _FONT_CACHE:
        font = None
        try:
            if family:
                font = ctk.CTkFont(family=family, size=size, weight="bold" if bold else "normal")
        except Exception:
            font = None
        _FONT_CACHE[key] = font or ctk.CTkFont(size=size, weight="bold" if bold else "normal")
    return _FONT_CACHE[key]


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
    """Scenes: one tile per OBS scene (click to switch), its options at the side, extras folded away."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.option_scene = ""
        self.grid_key = self.panel_key = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        host = ctk.CTkScrollableFrame(self, fg_color=BG)   # scrolls when the window is small
        host.grid(row=0, column=0, sticky="nsew")
        host.grid_columnconfigure(0, weight=1)
        self.panel = ctk.CTkScrollableFrame(self, fg_color=CARD, width=270, corner_radius=16)

        top = ctk.CTkFrame(host, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=32, pady=(24, 10))
        make_button(top, "Manage", lambda: app.show_page("Manage Scenes"), width=100).pack(side="right", anchor="n")
        make_label(top, "Scenes", size=28, bold=True).pack(anchor="w")
        self.status_label = make_label(top, "", size=13, color=MUTED)
        self.status_label.pack(anchor="w")

        self.grid_frame = ctk.CTkFrame(host, fg_color="transparent")
        self.grid_frame.grid(row=1, column=0, sticky="ew", padx=28)

        timer_wrap = make_card(host)
        timer_wrap.grid(row=2, column=0, sticky="ew", padx=32, pady=(14, 6))
        _button, timer_card = make_more(timer_wrap, "Countdown and go live")
        self.running_label = make_label(timer_wrap, "", size=12, color=GREEN)
        self.running_label.pack(anchor="w", padx=24)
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
                   "Night sky, War Thunder, Forza, Metro 2033). Start (re)starts it from the minutes above; End jumps it to zero "
                   "and cancels a go-live sequence. The go-live sequence switches OBS to the first scene now, then switches to "
                   "the second scene the moment the countdown above reaches zero, so the two are always the same clock: change "
                   "the minutes while it runs and both change. Switch now jumps to the second scene immediately and ends the "
                   "countdown. Only scenes you manage in this app (your themes) are listed. It never starts your stream.", color=MUTED, size=12,
                   wraplength=720, justify="left").pack(anchor="w", padx=16, pady=(2, 14))
        self.after(500, self.cd_tick)

        title_wrap = make_card(host)
        title_wrap.grid(row=3, column=0, sticky="ew", padx=32, pady=(6, 20))
        _button, title_card = make_more(title_wrap, "Stream title")
        make_label(title_card, "Changes your OBS screen live. Also paste it into TikTok or Twitch.",
                   size=12, color=MUTED).pack(anchor="w", padx=16, pady=(0, 6))
        row = ctk.CTkFrame(title_card, fg_color="transparent")
        row.pack(fill="x", padx=16)
        title_entry = make_entry(row, variable=app.title_var, width=420)
        title_entry.pack(side="left")
        title_entry.bind("<KeyRelease>", lambda _e: app.live_title_soon())
        make_button(row, "Copy title", app.copy_title, width=110).pack(side="left", padx=8)
        self.category_label = make_label(title_card, "", color=MUTED)
        self.category_label.pack(anchor="w", padx=16, pady=(6, 8))

    # ---- Starting Soon countdown ---------------------------------------
    SOON_FILES = ("starting_soon/", "overlays/war_thunder_soon.html", "overlays/forza_soon.html", "overlays/war_thunder_story.html",
                  "overlays/metro_2033_soon.html", "overlays/christmas_soon.html")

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
        if self.cd_start is None:       # the countdown did not start (bad minutes): no sequence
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
            note = "" if left is None or left <= 0 else "Countdown running: " + self.fmt_time(left)
            if self.seq_armed and note:
                note += ", then " + self.seq_to_scene
            self.running_label.configure(text=note)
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
        self.cd_start, self.cd_total = now, minutes * 60   # the timer here always runs, screens or not
        if n == 0:
            app.flash("Countdown running here. No Starting Soon screen in OBS shows it yet.", AMBER, 8000)
        else:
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
            self.status_label.configure(text="Click a scene to switch to it.", text_color=MUTED)
        elif session.reconnecting:
            self.status_label.configure(text="OBS connection lost. Reconnecting...", text_color=AMBER)
        else:
            self.status_label.configure(text="Connect to OBS (top right) to see all your scenes.", text_color=AMBER)
        self.category_label.configure(text="Category: {}".format(app.category_var.get()))
        self.draw_tiles()
        self.draw_panel()

    # ---- scene tiles -------------------------------------------------------
    def tile_scenes(self):
        """Every OBS scene, then any themed scene OBS doesn't have (yet), so nothing disappears."""
        scenes = list(self.app.session.scenes) if self.app.session.connected else []
        for theme in self.app.cfg.get("themes", []):
            name = theme.get("scene")
            if name and name not in scenes:
                scenes.append(name)
        return scenes

    def draw_tiles(self):
        app, session = self.app, self.app.session
        scenes = self.tile_scenes()
        columns = 2 if self.option_scene else 3
        looks = []
        for scene in scenes:
            theme = theme_for_scene(app.cfg, scene) or {}
            looks.append((scene, theme.get("name"), theme.get("accent_color"), scene in session.scenes))
        key = (session.active_scene, self.option_scene, columns, tuple(looks))
        if key == self.grid_key:
            return                      # nothing changed: don't tear down and rebuild the tiles (that was the lag)
        self.grid_key = key
        for widget in self.grid_frame.winfo_children():
            widget.destroy()
        for column in range(3):
            self.grid_frame.grid_columnconfigure(column, weight=1 if column < columns else 0,
                                                 uniform="tiles" if column < columns else "")
        if not scenes:
            make_label(self.grid_frame, "No scenes to show yet.", color=MUTED).grid(row=0, column=0, padx=8, pady=8)
        for index, (scene, theme_name, color, in_obs) in enumerate(looks):
            active = session.connected and scene == session.active_scene
            tile = ctk.CTkFrame(self.grid_frame, fg_color=ACCENT_SOFT if active else CARD, corner_radius=16,
                                border_width=2, border_color=ACCENT if active else
                                (PURPLE if scene == self.option_scene else CARD))
            tile.grid(row=index // columns, column=index % columns, padx=4, pady=4, sticky="nsew")
            bar = ctk.CTkFrame(tile, fg_color=color or PURPLE_SOFT, height=6, corner_radius=3)
            bar.pack(fill="x", padx=18, pady=(14, 8))
            name = make_label(tile, scene if len(scene) <= 22 else scene[:21] + "\u2026", size=18, bold=True)
            name.pack(anchor="w", padx=18)
            state = "ON AIR IN OBS" if active else ("Not in OBS yet" if not in_obs and session.connected else
                                                   (theme_name or "No theme"))
            sub = make_label(tile, state[:30], size=12, color=GREEN if active else MUTED)
            sub.pack(anchor="w", padx=18)
            row = ctk.CTkFrame(tile, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=(8, 12))
            make_button(row, "Switch", lambda s=scene: app.switch_to_scene(s, True),
                        kind="secondary" if active else "primary", width=90, height=32).pack(side="left", padx=4)
            make_button(row, "Options", lambda s=scene: self.open_options(s), kind="ghost", width=80,
                        height=32).pack(side="right", padx=4)
            for widget in (tile, bar, name, sub):
                widget.bind("<Button-1>", lambda _e, s=scene: app.switch_to_scene(s, True))
                widget.configure(cursor="hand2")

    # ---- options for one scene -------------------------------------------------
    def open_options(self, scene):
        self.option_scene = "" if scene == self.option_scene else scene
        self.draw_tiles()
        self.draw_panel()

    def draw_panel(self):
        app = self.app
        scene = self.option_scene
        if scene and scene not in self.tile_scenes():
            scene = self.option_scene = ""
        if not scene:
            self.panel_key = None
            self.panel.grid_forget()
            return
        theme = theme_for_scene(app.cfg, scene)
        settings = app.cfg["settings"]
        picked = (settings.get("tiktok_tall") or {}).get(scene, "")
        key = (scene, json.dumps(theme, sort_keys=True, default=str), scene_covers(settings, scene), picked)
        self.panel.grid(row=0, column=1, sticky="nsew", padx=(0, 20), pady=20)
        if key == self.panel_key:
            return
        self.panel_key = key
        for widget in self.panel.winfo_children():
            widget.destroy()

        def line(text, **kwargs):
            make_label(self.panel, text, wraplength=240, justify="left", **kwargs).pack(anchor="w", padx=10, pady=2)

        def button(text, command, kind="secondary"):
            make_button(self.panel, text, command, kind=kind, height=34).pack(fill="x", padx=10, pady=3)

        make_button(self.panel, "Close", lambda: self.open_options(scene), kind="ghost", width=60, height=28).pack(
            anchor="e", padx=6)
        line(scene, size=18, bold=True)
        if theme:
            line("Theme: {}".format(theme["name"]), color=MUTED)
            line("\n".join(describe_theme(theme)), size=12, color=MUTED)
            button("Switch + apply theme", lambda: app.switch_to_scene(scene, True), "primary")
            button("Apply theme only", lambda: app.apply_theme_only(scene))
            button("Edit theme", lambda: app.edit_theme_for_scene(scene))
        else:
            line("No theme for this scene yet.", color=MUTED)
            button("Switch to scene", lambda: app.switch_to_scene(scene, True), "primary")
            button("Create theme", lambda: app.edit_theme_for_scene(scene))

        line("TikTok", size=14, bold=True)
        cover = tk.BooleanVar(value=scene_covers(settings, scene))
        ctk.CTkSwitch(self.panel, text="Cover the game", variable=cover, progress_color=PURPLE,
                      command=lambda: self.tiktok("set_cover", scene, cover)).pack(anchor="w", padx=10, pady=4)
        if cover.get():
            line("9:16 version: " + (os.path.basename(picked) if picked else "Automatic"), size=12, color=MUTED)
            button("Choose 9:16 file", lambda: self.tiktok("pick_tall", scene))
            if picked:
                button("Use automatic", lambda: self.tiktok("set_tall", scene, ""))

    def tiktok(self, action, *args):
        page = self.app.pages["TikTok Screens"]
        page.listed = None                 # its switches are redrawn next time it opens
        getattr(page, action)(*args)
        page.listed = None
        self.draw_panel()


class ScenesPage(ctk.CTkFrame):
    """Manage scenes: an expanded list of your OBS scenes with selection tools."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.selected = set()
        self.focus_scene = ""
        self.filter_var = tk.StringVar(value="")
        self.mode_var = tk.StringVar(value="All")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=2, sticky="ew", padx=32, pady=(28, 14))
        make_button(head, "Back to Scenes", lambda: self.app.show_page("Scenes"), width=150).pack(side="right",
                                                                                                 anchor="n")
        page_header(head, "Manage scenes", "Search, pick several scenes and change their themes together.").pack(
            side="left")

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
        """Draw the scene rows. Rows are only rebuilt when the list itself changes; picking a scene or
        ticking a box just recolours the existing rows (rebuilding them every click made the page lag)."""
        app = self.app
        shown = self.visible_scenes()
        key = (tuple(shown), app.session.connected, app.session.active_scene,
               tuple((theme_for_scene(app.cfg, s) or {}).get("accent_color") for s in shown))
        if key != getattr(self, "list_key", None):
            self.list_key = key
            self.row_widgets = {}
            for widget in self.list_frame.winfo_children():
                widget.destroy()
            if not app.session.connected and not shown:
                make_label(self.list_frame, "Connect to OBS to see your scenes.", color=MUTED).pack(pady=20)
            for scene in shown:
                row = ctk.CTkFrame(self.list_frame, corner_radius=8, fg_color="transparent")
                row.pack(fill="x", pady=2)
                var = tk.BooleanVar(value=False)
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
                self.row_widgets[scene] = (row, var)
        for scene, (row, var) in self.row_widgets.items():
            focus = scene == self.focus_scene
            if getattr(row, "_fox_focus", None) != focus:
                row.configure(fg_color=ACCENT_SOFT if focus else "transparent")
                row._fox_focus = focus
            if var.get() != (scene in self.selected):
                var.set(scene in self.selected)
        self.count_label.configure(
            text="{} shown   {} selected   {} total".format(len(shown), len(self.selected), len(app.session.scenes)))
        self.render_detail()

    def render_detail(self):
        app = self.app
        scene = self.focus_scene
        theme = theme_for_scene(app.cfg, scene) if scene else None
        key = (scene, scene == app.session.active_scene, json.dumps(theme, sort_keys=True, default=str))
        if key != getattr(self, "detail_key", None):
            self.detail_key = key
            self.draw_detail(scene, theme)
        count = len(self.selected)
        if count != getattr(self, "bulk_key", None):
            self.bulk_key = count
            self.draw_bulk(count)

    def draw_detail(self, scene, theme):
        app = self.app
        for widget in self.detail.winfo_children():
            widget.destroy()
        if not scene:
            make_label(self.detail, "No scene selected", size=15, bold=True).pack(anchor="w", padx=16, pady=16)
        else:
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


    def draw_bulk(self, count):
        for widget in self.bulk.winfo_children():
            widget.destroy()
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
    """One theme per scene: pick the scene, choose its look, tick what it restyles."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.editing = None
        self.loaded = False             # has the editor shown a theme yet
        self.color = ACCENT
        self.rows = {}                  # source name -> {"color": var|None, "font": var|None, "motion": var}
        self.table_key = None           # what the source table was last built for
        self.list_key = None            # what the theme list was last drawn from
        self.extra_overlays = []
        self.overrides = []
        self._quiet = False             # True while loading: one preview update at the end, not dozens
        self._scene_job = None

        self.name_var = tk.StringVar()
        self.scene_var = tk.StringVar()
        self.hex_var = tk.StringVar(value=ACCENT)
        self.font_var = tk.StringVar()
        self.title_var = tk.StringVar()
        self.category_var = tk.StringVar()
        self.overlay_src_var = tk.StringVar()
        self.overlay_url_var = tk.StringVar()
        self.page_var = tk.StringVar(value="(none)")
        self.minutes_var = tk.StringVar(value="10")
        self.speed_var = tk.StringVar(value="1")
        self.amount_var = tk.StringVar(value="10")
        self.preset_var = tk.StringVar(value="Chill Time")

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        page_header(self, "Themes", "Each scene can have a theme: its colour, font and title, and which "
                                    "sources it restyles when you switch to it.").grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=32, pady=(28, 14))

        left = make_card(self, width=280)
        left.grid(row=1, column=0, sticky="nsw", padx=(24, 8), pady=(0, 20))
        left.grid_propagate(False)
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(16, 6))
        make_label(top, "Your themes", bold=True).pack(side="left")
        make_button(top, "+ New", self.new_blank, kind="primary", width=70, height=30).pack(side="right")
        self.list_frame = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.list_frame.pack(fill="both", expand=True, padx=8, pady=(0, 16))

        self.editor = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.editor.grid(row=1, column=1, sticky="nsew", padx=(8, 24), pady=(0, 20))
        self.build_editor()

    # -- editor ----------------------------------------------------------------

    def row(self, parent, label):
        """A labelled row inside a card. Returns the holder for the input widgets."""
        line = ctk.CTkFrame(parent, fg_color="transparent")
        line.pack(fill="x", padx=20, pady=5)
        make_label(line, label, color=MUTED, width=120).pack(side="left", anchor="n", pady=7)
        holder = ctk.CTkFrame(line, fg_color="transparent")
        holder.pack(side="left", fill="x", expand=True)
        return holder

    def build_editor(self):
        # 1. the look
        look = make_card(self.editor)
        look.pack(fill="x", pady=(0, 10))
        make_label(look, "1. The look", bold=True).pack(anchor="w", padx=20, pady=(16, 8))
        self.preview = ThemePreview(look)
        self.preview.pack(fill="x", padx=20, pady=(0, 8))
        make_entry(self.row(look, "Theme name"), self.name_var, width=340).pack(anchor="w")
        holder = self.row(look, "OBS scene")
        self.scene_combo = make_combo(holder, self.scene_var, self.app.session.scenes, width=340)
        self.scene_combo.pack(anchor="w")
        holder = self.row(look, "Colour")
        self.swatch = ctk.CTkFrame(holder, width=38, height=38, corner_radius=10, fg_color=self.color)
        self.swatch.pack(side="left")
        make_entry(holder, self.hex_var, width=110).pack(side="left", padx=8)
        make_button(holder, "Pick colour...", self.pick_color, width=120).pack(side="left")
        holder = self.row(look, "Font")
        families = [""] + sorted(set(tkfont.families(root=self.app)), key=str.lower)
        make_combo(holder, self.font_var, families, width=340).pack(anchor="w")
        make_label(holder, "Leave empty to keep each source's own font.", color=MUTED, size=12).pack(anchor="w")
        make_entry(self.row(look, "Stream title"), self.title_var, width=340).pack(anchor="w")
        make_entry(self.row(look, "Category"), self.category_var, width=340,
                   placeholder="War Thunder").pack(anchor="w", pady=(0, 12))

        # 2. what it restyles: one table of the scene's own sources
        what = make_card(self.editor)
        what.pack(fill="x", pady=10)
        make_label(what, "2. What it changes in the scene", bold=True).pack(anchor="w", padx=20, pady=(16, 2))
        make_label(what, "Tick the sources this theme should restyle. Motion gently moves a source while "
                         "the scene is on screen and puts it back when you leave.",
                   color=MUTED, size=12, wraplength=640, justify="left").pack(anchor="w", padx=20, pady=(0, 8))
        head = ctk.CTkFrame(what, fg_color="transparent")
        head.pack(fill="x", padx=20)
        self.table_columns(head, make_label(head, "Source", color=MUTED, size=12, bold=True),
                           make_label(head, "Colour", color=MUTED, size=12, bold=True, width=70),
                           make_label(head, "Font", color=MUTED, size=12, bold=True, width=60),
                           make_label(head, "Motion", color=MUTED, size=12, bold=True, width=120))
        self.table = ctk.CTkFrame(what, fg_color=CARD2, corner_radius=12)
        self.table.pack(fill="x", padx=20, pady=(4, 8))
        self.table_note = make_label(what, "", color=MUTED, size=12)
        self.table_note.pack(anchor="w", padx=20)
        body = make_more(what, "Motion speed")[1]
        line = ctk.CTkFrame(body, fg_color="transparent")
        line.pack(fill="x", padx=12, pady=(0, 8))
        make_label(line, "Speed", color=MUTED, size=12).pack(side="left")
        make_entry(line, self.speed_var, width=60).pack(side="left", padx=(6, 14))
        make_label(line, "Amount", color=MUTED, size=12).pack(side="left")
        make_entry(line, self.amount_var, width=60).pack(side="left", padx=6)
        make_label(line, "(1 and 10 are gentle)", color=MUTED, size=12).pack(side="left", padx=6)

        # 3. optional: an animated background or overlay link
        extra = make_card(self.editor)
        extra.pack(fill="x", pady=10)
        body = make_more(extra, "Animated background or overlay link (optional)")[1]
        make_label(body, "Puts one of the FoxDen animated pages (or any web overlay) in this scene, using this "
                         "theme's title, colour and font.", color=MUTED, size=12, wraplength=620,
                   justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        line = ctk.CTkFrame(body, fg_color="transparent")
        line.pack(fill="x", padx=12, pady=4)
        make_label(line, "Page", color=MUTED, width=90).pack(side="left")
        self.page_combo = make_combo(line, self.page_var, ["(none)"] + list(PAGES), width=230)
        self.page_combo.pack(side="left")
        make_label(line, "  Minutes", color=MUTED, size=12).pack(side="left")
        make_entry(line, self.minutes_var, width=60).pack(side="left", padx=(4, 0))
        line = ctk.CTkFrame(body, fg_color="transparent")
        line.pack(fill="x", padx=12, pady=4)
        make_button(line, "Add it to OBS", self.create_obs_source, kind="primary", width=140).pack(side="left")
        make_button(line, "Only fill the link", self.fill_animated_link, kind="link", width=130).pack(side="left", padx=6)
        line = ctk.CTkFrame(body, fg_color="transparent")
        line.pack(fill="x", padx=12, pady=(10, 4))
        make_label(line, "Source", color=MUTED, width=90).pack(side="left")
        self.overlay_combo = make_combo(line, self.overlay_src_var, [], width=300)
        self.overlay_combo.pack(side="left")
        line = ctk.CTkFrame(body, fg_color="transparent")
        line.pack(fill="x", padx=12, pady=(4, 12))
        make_label(line, "Link", color=MUTED, width=90).pack(side="left")
        make_entry(line, self.overlay_url_var, width=420, placeholder="https://... overlay link").pack(side="left")

        # quick start
        quick = make_card(self.editor)
        quick.pack(fill="x", pady=10)
        body = make_more(quick, "Quick start from a FoxDen preset")[1]
        line = ctk.CTkFrame(body, fg_color="transparent")
        line.pack(fill="x", padx=12, pady=(0, 6))
        make_combo(line, self.preset_var, list(PRESETS), width=230).pack(side="left", padx=(0, 8))
        make_button(line, "Set it all up", self.one_click_setup, kind="primary", width=130).pack(side="left")
        make_button(line, "Only fill the form", lambda: self.fill_from_preset(self.preset_var.get()),
                    kind="link", width=140).pack(side="left", padx=6)
        make_label(body, "'Set it all up' makes the scene if it's missing, adds the animated page (asks first) "
                         "and saves the theme.", color=MUTED, size=12, wraplength=620,
                   justify="left").pack(anchor="w", padx=12, pady=(0, 12))

        actions = ctk.CTkFrame(self.editor, fg_color="transparent")
        actions.pack(fill="x", pady=(10, 20))
        make_button(actions, "Save theme", self.save, kind="primary", width=140).pack(side="left")
        make_button(actions, "Save and switch to it", self.save_and_apply, kind="purple", width=180).pack(
            side="left", padx=8)
        self.delete_btn = make_button(actions, "Delete theme", self.delete, kind="danger", width=130)
        self.delete_btn.pack(side="right")

        for var in (self.name_var, self.hex_var, self.font_var, self.title_var,
                    self.category_var, self.overlay_src_var, self.overlay_url_var):
            var.trace_add("write", lambda *_: self.update_preview())
        self.hex_var.trace_add("write", lambda *_: self.sync_swatch())
        self.scene_var.trace_add("write", lambda *_: self.scene_changed_soon())

    @staticmethod
    def table_columns(line, name, color, font, motion):
        motion.pack(side="right", padx=(6, 8))
        font.pack(side="right", padx=4)
        color.pack(side="right", padx=4)
        name.pack(side="left", fill="x", expand=True, padx=(8, 0))

    # -- the source table ------------------------------------------------------

    def scene_items(self, scene):
        """Names of the sources in an OBS scene, top first. None when OBS can't say."""
        client = self.app.session.client
        if client is None or not scene:
            return None
        try:
            items = client.get_scene_item_list(scene).scene_items
        except Exception:
            return None
        return [i["sourceName"] for i in reversed(items)]

    def current_choices(self):
        colour = {n for n, r in self.rows.items() if r["color"] is not None and r["color"].get()}
        font = {n for n, r in self.rows.items() if r["font"] is not None and r["font"].get()}
        motion = {n: r["motion"].get().lower() for n, r in self.rows.items() if r["motion"].get() != "None"}
        return colour, font, motion

    def build_table(self, colour, font, motion, force=False):
        """Draw one row per source in the chosen scene. Skipped when nothing it depends on changed."""
        scene = self.scene_var.get().strip()
        session = self.app.session
        key = (scene, session.connected, id(self.editing), tuple(session.kinds))
        if key == self.table_key and not force:
            return
        names = self.scene_items(scene)
        self.table_key = key if names is not None or not session.connected else None
        for widget in self.table.winfo_children():
            widget.destroy()
        self.rows = {}
        missing = [n for n in list(colour) + list(font) + list(motion) if names is None or n not in names]
        listed = list(names or []) + sorted(set(missing), key=str.lower)
        if not listed:
            text = ("Connect to OBS to see this scene's sources." if not session.connected else
                    "Pick the OBS scene above." if not scene else
                    "'{}' has no sources yet. Add some in OBS, then come back.".format(scene))
            make_label(self.table, text, color=MUTED, size=12).pack(anchor="w", padx=12, pady=12)
            self.table_note.configure(text="")
            return
        for name in listed:
            kind = session.kinds.get(name, "")
            line = ctk.CTkFrame(self.table, fg_color="transparent", height=40)
            line.pack(fill="x", pady=1)
            gone = names is not None and name not in names
            label = make_label(line, name + ("   (not in this scene)" if gone else ""),
                               color=MUTED if gone else TEXT, size=13)
            row = {"color": None, "font": None, "motion": tk.StringVar(
                value=(motion.get(name) or "none").capitalize())}
            if "text" in kind or "color_source" in kind or name in colour:
                row["color"] = tk.BooleanVar(value=name in colour)
                c = ctk.CTkCheckBox(line, text="", width=70, variable=row["color"], fg_color=ACCENT,
                                    hover_color=ACCENT_HOVER, checkbox_width=20, checkbox_height=20,
                                    command=self.update_preview)
            else:
                c = make_label(line, "–", color=BORDER, width=70, anchor="center")
            if "text" in kind or name in font:
                row["font"] = tk.BooleanVar(value=name in font)
                f = ctk.CTkCheckBox(line, text="", width=60, variable=row["font"], fg_color=ACCENT,
                                    hover_color=ACCENT_HOVER, checkbox_width=20, checkbox_height=20,
                                    command=self.update_preview)
            else:
                f = make_label(line, "–", color=BORDER, width=60, anchor="center")
            m = ctk.CTkOptionMenu(line, variable=row["motion"], values=ANIM_KINDS, width=120, height=30,
                                  corner_radius=8, fg_color=BG, button_color=BORDER, button_hover_color=PURPLE,
                                  text_color=TEXT, dropdown_fg_color=CARD2, dropdown_text_color=TEXT,
                                  command=lambda _v: self.update_preview())
            self.table_columns(line, label, c, f, m)
            self.rows[name] = row
        self.table_note.configure(text="Colour works on text and colour sources; font on text sources.")

    def scene_changed_soon(self):
        if self._quiet:
            return
        if self._scene_job is not None:
            self.after_cancel(self._scene_job)
        self._scene_job = self.after(350, self.scene_changed)

    def scene_changed(self):
        self._scene_job = None
        self.build_table(*self.current_choices())
        self.update_preview()

    # -- presets, links and OBS sources -----------------------------------------

    def fill_animated_link(self):
        page = self.page_var.get()
        if page not in PAGES:
            messagebox.showinfo("Pick a page", "Choose one of the animated pages in the Page list first.")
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
        scene_name = self.scene_var.get().strip()
        if page in BACKGROUND_PAGES:
            if self.overlay_src_var.get().strip() in ("", "{} Page".format(scene_name)):
                self.overlay_src_var.set("{} Background".format(scene_name))
        elif not self.overlay_src_var.get().strip() and scene_name:
            self.overlay_src_var.set("{} Page".format(scene_name))
        self.app.flash("Link filled. Click 'Add it to OBS', or Save theme if the source already exists.", GREEN, 8000)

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

    def one_click_setup(self):
        app = self.app
        if not app.need_connection():
            return
        name = self.preset_var.get()
        preset = PRESETS[name]
        if not app.ensure_scene(preset["scene"]):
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
            app.flash("'{}' saved. Pick a motion for your sources, then Save theme.".format(name), GREEN)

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
        if not app.ensure_scene(scene):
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
        self.update_overlay_choices()
        self.overlay_src_var.set(name)
        self.build_table(*self.current_choices(), force=True)
        app.flash("Added '{}' to '{}'.".format(name, scene), GREEN)
        return True

    def update_overlay_choices(self):
        browsers = sorted((n for n, k in self.app.session.kinds.items() if "browser" in k), key=str.lower)
        self.overlay_combo.configure(values=browsers or [""])

    # -- preview ---------------------------------------------------------------

    def draft(self):
        color = self.hex_var.get().strip()
        try:
            hex_to_obs_color(color)
        except ValueError:
            color = ""
        colour, font, motion = self.current_choices()
        return {
            "accent_color": color,
            "font": self.font_var.get().strip(),
            "accent_sources": sorted(colour),
            "font_sources": sorted(font),
            "overlays": [{"source": self.overlay_src_var.get().strip(), "url": self.overlay_url_var.get().strip()}],
            "animations": [{"source": n, "type": t} for n, t in motion.items()],
        }

    def update_preview(self):
        if self._quiet:
            return
        draft = self.draft()
        self.preview.show(
            self.name_var.get().strip(), self.scene_var.get().strip(), draft["accent_color"], draft["font"],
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
        _, chosen = colorchooser.askcolor(color=self.color, parent=self.app, title="Theme colour")
        if chosen:
            self.hex_var.set(chosen)

    # -- loading ---------------------------------------------------------------

    def load(self, theme, scene=None):
        """Show a theme in the editor. theme=None starts a new one (optionally for a scene)."""
        session = self.app.session
        self.editing = theme
        self.loaded = True
        t = theme if theme is not None else new_theme(scene or "")
        if theme is None:
            t["name"] = scene or ""
        self._quiet = True
        try:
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
            self.speed_var.set(str(t.get("anim_speed", 1.0)))
            self.amount_var.set(str(t.get("anim_amount", 10.0)))
        finally:
            self._quiet = False
        if self._scene_job is not None:
            self.after_cancel(self._scene_job)
            self._scene_job = None
        self.scene_combo.configure(values=list(session.scenes) or [""])
        self.update_overlay_choices()
        self.build_table(set(t.get("accent_sources", [])), set(t.get("font_sources", [])),
                         {a["source"]: a.get("type", "none") for a in t.get("animations", []) if a.get("source")},
                         force=True)
        self.delete_btn.configure(state="normal" if theme is not None else "disabled")
        self.update_preview()
        self.render_list()

    def new_blank(self):
        scene = self.app.session.active_scene
        self.load(None, scene=scene if scene and theme_for_scene(self.app.cfg, scene) is None else None)

    def refresh(self):
        """Page shown or OBS changed. Keeps whatever you are typing; only redraws what changed."""
        session = self.app.session
        themes = self.app.cfg["themes"]
        self.scene_combo.configure(values=list(session.scenes) or [""])
        self.update_overlay_choices()
        if not self.loaded or (self.editing is not None and self.editing not in themes):
            # first visit, or the theme was deleted elsewhere: open the active scene's theme, else the first one
            theme = theme_for_scene(self.app.cfg, session.active_scene) if session.active_scene else None
            self.load(theme or (themes[0] if themes else None), scene=None if themes else session.active_scene)
            return
        self.build_table(*self.current_choices())
        self.render_list()

    def render_list(self):
        themes = self.app.cfg["themes"]
        key = (id(self.editing), tuple((t.get("name"), t.get("scene"), t.get("accent_color")) for t in themes))
        if key == self.list_key:
            return
        self.list_key = key
        for widget in self.list_frame.winfo_children():
            widget.destroy()
        if not themes:
            make_label(self.list_frame, "No themes yet.\nClick + New, or open\n'Quick start' on the right.",
                       color=MUTED, justify="left").pack(anchor="w", padx=10, pady=16)
        for theme in themes:
            selected = theme is self.editing
            row = ctk.CTkFrame(self.list_frame, corner_radius=10, fg_color=PURPLE_SOFT if selected else "transparent")
            row.pack(fill="x", pady=2)
            ctk.CTkFrame(row, width=8, height=30, corner_radius=4,
                         fg_color=theme.get("accent_color") or ACCENT).pack(side="left", padx=(8, 6), pady=8)
            text = ctk.CTkFrame(row, fg_color="transparent")
            text.pack(side="left", fill="x", expand=True)
            ctk.CTkButton(text, text=theme["name"], anchor="w", fg_color="transparent", hover_color=CARD2,
                          text_color=TEXT, height=24, corner_radius=6, font=ctk.CTkFont(size=14, weight="bold"),
                          command=lambda t=theme: self.load(t)).pack(fill="x")
            make_label(text, theme["scene"], color=MUTED, size=12).pack(anchor="w", padx=10)

    # -- save / delete ---------------------------------------------------------

    def collect(self):
        name = self.name_var.get().strip()
        scene = self.scene_var.get().strip()
        if not scene:
            messagebox.showwarning("Scene needed", "Pick the OBS scene for this theme.")
            return None
        if not name:
            name = scene
            self.name_var.set(name)
        color = self.hex_var.get().strip()
        try:
            hex_to_obs_color(color)
        except ValueError:
            messagebox.showwarning("Colour problem", "The colour must look like #F2793A. Or click Pick colour.")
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
                    "'{}' already has the theme '{}'. Pick it in the list to edit it.".format(scene, other["name"]))
                return None
        try:
            speed = max(0.1, float(self.speed_var.get().strip() or "1"))
            amount = max(0.0, float(self.amount_var.get().strip() or "10"))
        except ValueError:
            messagebox.showwarning("Motion numbers", "Motion speed and amount must be numbers, like 1 and 10.")
            return None
        draft = self.draft()
        new = dict(self.editing) if self.editing else {}
        new.update({
            "name": name,
            "scene": scene,
            "accent_color": color,
            "font": draft["font"],
            "title": self.title_var.get().strip(),
            "category": self.category_var.get().strip(),
            "accent_sources": draft["accent_sources"],
            "font_sources": draft["font_sources"],
            "animations": draft["animations"],
            "anim_speed": speed,
            "anim_amount": amount,
        })
        overlays = []
        src, url = self.overlay_src_var.get().strip(), self.overlay_url_var.get().strip()
        if src and url:
            url = refresh_page_url(self.app.cfg["settings"], url, new["title"], name, color, new["font"])
            self.overlay_url_var.set(url)
            overlays.append({"source": src, "url": url})
        overlays.extend(self.extra_overlays)
        new["overlays"] = overlays
        new["overrides"] = list(self.overrides)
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
        self.table_key = None
        self.delete_btn.configure(state="normal")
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
        self.loaded = False             # the next refresh opens another theme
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

    CW, CH = 704, 396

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

        self.loaded_scene = None   # the scene whose layers are on the canvas
        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Scene Builder", "Choose where things sit in a scene, like your camera box and overlays, by dragging them.").pack(
            fill="x", padx=32, pady=(28, 14))

        top = make_card(host)
        top.pack(fill="x", padx=32, pady=8)
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=16)
        make_label(row, "Scene", bold=True).pack(side="left", padx=(0, 10))
        self.scene_combo = make_combo(row, self.scene_var, [], width=260)
        self.scene_combo.configure(command=lambda _v: self.load_from_obs(quiet=True))
        self.scene_combo.pack(side="left")
        make_button(row, "Reload from OBS", self.load_from_obs, width=140).pack(side="left", padx=8)
        make_button(row, "+ New scene", self.new_scene, kind="link", width=110).pack(side="left")

        steps = ctk.CTkFrame(top, fg_color="transparent")
        steps.pack(fill="x", padx=20, pady=(0, 16))
        for n, text in enumerate(("Pick a scene above. Its layers show up as boxes on the picture below.",
                                  "Click a box and drag it. Drag its orange corner to resize it.",
                                  "Click Apply to OBS. Nothing changes in OBS until you do."), 1):
            make_label(steps, "{}.  {}".format(n, text), color=MUTED, size=13).pack(anchor="w", pady=1)

        canvas_card = make_card(host)
        canvas_card.pack(fill="x", padx=32, pady=8)
        self.canvas = tk.Canvas(canvas_card, width=self.CW, height=self.CH, bg="#0d0716", highlightthickness=0)
        self.canvas.pack(anchor="w", padx=16, pady=(16, 6))
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_motion)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        bar = ctk.CTkFrame(canvas_card, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(0, 16))
        make_label(bar, "", textvariable=self.readout, color=MUTED, size=12).pack(side="left")
        make_button(bar, "Refresh picture", self.refresh_preview, kind="link", width=120, height=30).pack(side="right")
        make_button(bar, "Full screen", self.fill_selected, width=100, height=30).pack(side="right", padx=6)
        make_button(bar, "Center", self.center_selected, width=80, height=30).pack(side="right")

        right = make_card(host)
        right.pack(fill="x", padx=32, pady=8)
        make_label(right, "Layers (top of screen first)", bold=True).pack(anchor="w", padx=20, pady=(16, 6))
        self.list_frame = ctk.CTkScrollableFrame(right, fg_color="transparent", height=190)
        self.list_frame.pack(fill="x", padx=6, pady=(0, 10))

        add = make_card(host)
        add.pack(fill="x", padx=32, pady=8)
        make_label(add, "Add a layer", bold=True).pack(anchor="w", padx=20, pady=(16, 6))
        arow = ctk.CTkFrame(add, fg_color="transparent")
        arow.pack(fill="x", padx=20, pady=4)
        make_label(arow, "OBS source", color=MUTED, width=120).pack(side="left")
        self.src_combo = make_combo(arow, self.src_var, [], width=260)
        self.src_combo.pack(side="left")
        make_button(arow, "Add", self.add_source, width=70).pack(side="left", padx=8)
        arow2 = ctk.CTkFrame(add, fg_color="transparent")
        arow2.pack(fill="x", padx=20, pady=(4, 16))
        make_label(arow2, "Animated page", color=MUTED, width=120).pack(side="left")
        self.page_combo = make_combo(arow2, self.page_var, list(PAGES), width=260)
        self.page_combo.pack(side="left")
        make_button(arow2, "Add", self.add_page, width=70).pack(side="left", padx=8)

        saved = make_card(host)
        saved.pack(fill="x", padx=32, pady=8)
        body = make_more(saved, "Saved layouts (keep a copy of this arrangement)")[1]
        row2 = ctk.CTkFrame(body, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(0, 6))
        self.layout_combo = make_combo(row2, self.layout_var, [], width=220)
        self.layout_combo.pack(side="left")
        make_button(row2, "Open", self.open_layout, width=70).pack(side="left", padx=(8, 4))
        make_button(row2, "Delete", self.delete_layout, kind="danger", width=70).pack(side="left", padx=4)
        row3 = ctk.CTkFrame(body, fg_color="transparent")
        row3.pack(fill="x", padx=12, pady=(0, 12))
        make_entry(row3, self.name_var, width=220, placeholder="layout name").pack(side="left")
        make_button(row3, "Save layout", self.save_layout, width=110).pack(side="left", padx=8)

        go = ctk.CTkFrame(host, fg_color="transparent")
        go.pack(fill="x", padx=32, pady=(6, 4))
        make_button(go, "Apply to OBS", self.build, kind="primary", width=180, height=42).pack(side="left")
        make_button(go, "Reload animated pages", self.reload_pages, kind="link", width=170, height=42).pack(
            side="left", padx=(12, 0))
        make_label(host, "Apply sets the position, size, order and visibility of every layer in OBS. Other OBS "
                         "settings are untouched.", color=MUTED, size=12, wraplength=640,
                   justify="left").pack(anchor="w", padx=32, pady=(4, 24))

    # -- helpers ---------------------------------------------------------------

    @property
    def scale(self):
        return self.CW / self.base[0]

    def refresh(self):
        session = self.app.session
        scenes = list(session.scenes) or [""]
        self.scene_combo.configure(values=scenes)
        if not self.scene_var.get().strip() or (self.loaded_scene is None and self.scene_var.get() not in scenes):
            self.scene_var.set(session.active_scene or scenes[0])
        if session.connected and self.scene() and self.loaded_scene != self.scene() and self.scene() in scenes:
            self.load_from_obs(quiet=True)   # no 'Load' click needed: show the scene straight away
            return
        names = [l["name"] for l in self.app.cfg.get("layouts", [])]
        self.layout_combo.configure(values=names or [""])
        used = {l["source"] for l in self.layers}
        self.src_combo.configure(values=sorted((n for n in session.kinds if n not in used), key=str.lower) or [""])
        self.render_list()
        self.redraw()

    def scene(self):
        return self.scene_var.get().strip()

    # -- loading from OBS ------------------------------------------------------

    def load_from_obs(self, quiet=False):
        app = self.app
        if quiet and not app.session.connected:
            return
        if not app.need_connection():
            return
        scene = self.scene()
        if not scene:
            return
        self.loaded_scene = scene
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
        if not quiet:
            app.flash("Loaded {} layers from '{}'".format(len(layers), scene), GREEN)

    def grab_preview(self):
        """Fetch a picture of the scene in the background, on its own OBS connection, so the page never
        freezes while OBS (busy streaming) renders it. The boxes show straight away; the picture follows."""
        session = self.app.session
        scene = self.scene()
        if getattr(self, "photo_scene", None) != scene:
            self.photo = None
        if not session.connected or not scene or session.password is None:
            return
        token = object()
        self._shot = (token, None)
        o = self.app.cfg["obs"]
        host, port, password, cw, ch = o["host"], int(o["port"]), session.password, self.CW, self.CH

        def work():
            data = None
            try:
                client = obs.ReqClient(host=host, port=port, password=password, timeout=5)
                try:
                    data = client.get_source_screenshot(scene, "png", cw, ch, -1).image_data.split(",", 1)[-1]
                finally:
                    try:
                        client.disconnect()
                    except Exception:
                        pass
            except Exception:
                data = None
            self._shot = (token, (scene, data))

        threading.Thread(target=work, daemon=True).start()
        self.after(80, lambda: self._take_shot(token, 0))

    def _take_shot(self, token, tries):
        current, result = getattr(self, "_shot", (None, None))
        if current is not token:
            return                                  # a newer picture was asked for
        if result is None:
            if tries < 100:
                self.after(80, lambda: self._take_shot(token, tries + 1))
            return
        scene, data = result
        if data and scene == self.scene():
            try:
                self.photo = tk.PhotoImage(master=self.canvas, data=data)
                self.photo_scene = scene
            except Exception:
                self.photo = None
            self.redraw()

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
        if getattr(self, "_redraw_job", None) is None:      # at most one redraw per screen refresh while dragging
            self._redraw_job = self.after(16, self._redraw_now)

    def _redraw_now(self):
        self._redraw_job = None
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
        """Layer rows are rebuilt only when the layers change; selecting one just recolours it."""
        key = (tuple((l["source"], bool(l.get("page")), l.get("visible", True)) for l in self.layers),
               self.app.session.connected, self.scene())
        if key != getattr(self, "list_key", None):
            self.list_key = key
            self.row_widgets = []
            for widget in self.list_frame.winfo_children():
                widget.destroy()
            if not self.layers:
                make_label(self.list_frame, "This scene is empty. Add a layer below." if self.app.session.connected
                           and self.scene() else "Connect to OBS and pick a scene above.", color=MUTED).pack(pady=16)
            for i in range(len(self.layers) - 1, -1, -1):
                layer = self.layers[i]
                row = ctk.CTkFrame(self.list_frame, corner_radius=8, fg_color="transparent")
                row.pack(fill="x", pady=1)
                var = tk.BooleanVar(value=layer.get("visible", True))
                ctk.CTkCheckBox(row, text="", variable=var, width=20, checkbox_width=18, checkbox_height=18,
                                fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                command=lambda i=i, v=var: self.set_visible(i, v.get())).pack(side="left", padx=(8, 0))
                label = make_label(row, layer["source"] + ("   (new)" if layer.get("page") else ""), size=12)
                label.pack(side="left", padx=6, pady=6)
                label.bind("<Button-1>", lambda _e, i=i: self.select(i))
                make_button(row, "x", lambda i=i: self.remove_layer(i), kind="ghost", width=26, height=24).pack(side="right", padx=2)
                make_button(row, "v", lambda i=i: self.move_layer(i, -1), kind="ghost", width=26, height=24).pack(side="right")
                make_button(row, "^", lambda i=i: self.move_layer(i, 1), kind="ghost", width=26, height=24).pack(side="right")
                self.row_widgets.append((i, row, label))
        for i, row, label in getattr(self, "row_widgets", []):
            chosen = i == self.sel
            if getattr(row, "_fox_sel", None) != chosen:
                row._fox_sel = chosen
                row.configure(fg_color=ACCENT_SOFT if chosen else "transparent")
                label.configure(text_color=ACCENT if chosen else TEXT)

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
        """Ask for a name and create an empty OBS scene (never switches scenes, never touches existing ones)."""
        app = self.app
        if not app.need_connection():
            return
        name = (ctk.CTkInputDialog(text="Name for the new OBS scene:", title="New scene").get_input() or "").strip()
        if not name:
            return
        if name in app.session.scenes:
            self.scene_var.set(name)
            self.load_from_obs(quiet=True)
            app.flash("'{}' already exists in OBS, so it's open now.".format(name), AMBER)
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
        self.scene_var.set(name)
        self.loaded_scene = name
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
            messagebox.showinfo("Nothing to apply", "Pick a scene and add some layers first.")
            return
        new_pages = [l for l in self.layers if l.get("page") and l["source"] not in app.session.kinds]
        if not messagebox.askyesno(
                "Apply to OBS",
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

    SCENE = "Starting Soon"
    SOURCE = "Starting Soon Page"
    BLURBS = {
        "Starting Soon": "Fox embers: drifting orange embers.",
        "Starting Soon: Neon den": "Neon den: neon-lit den.",
        "Starting Soon: Night sky": "Night sky: a night sky.",
        "Starting Soon: Metro 2033": "Metro 2033: a lamp-lit metro tunnel with a gas mask filter countdown.",
        "Starting Soon: Christmas": "Christmas: the FoxDen fox by the tree in the snow.",
    }

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.synced = None                 # the saved theme this page last read its choices from
        self.look_var = tk.StringVar(value=LOOK_NAMES[0])
        self.title_var = tk.StringVar(value=PRESETS[LOOK_NAMES[0]]["title"])
        self.minutes_var = tk.StringVar(value=PRESETS[LOOK_NAMES[0]]["minutes"])
        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Starting Soon", "Change your Starting Soon screen in 3 steps.").pack(
            fill="x", padx=32, pady=(28, 14))

        now = make_card(host)
        now.pack(fill="x", padx=32, pady=8)
        self.now_label = make_label(now, "", bold=True)
        self.now_label.pack(anchor="w", padx=20, pady=(16, 2))
        self.now_detail = make_label(now, "", color=MUTED, size=12, wraplength=640, justify="left")
        self.now_detail.pack(anchor="w", padx=20, pady=(0, 16))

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

        row = ctk.CTkFrame(host, fg_color="transparent")
        row.pack(fill="x", padx=32, pady=(10, 4))
        make_button(row, "Apply to OBS", self.apply, kind="primary", width=200, height=42).pack(side="left")
        make_button(row, "Show it on stream now", self.show_now, kind="purple", width=200, height=42).pack(
            side="left", padx=10)
        make_label(host, "Apply updates the 'Starting Soon' scene in OBS straight away, without switching to it. "
                         "Show it on stream now switches OBS to that scene.", color=MUTED, size=12,
                   wraplength=640, justify="left").pack(anchor="w", padx=32, pady=(4, 24))

    def theme(self):
        return theme_for_scene(self.app.cfg, self.SCENE)

    @staticmethod
    def look_of(theme):
        """Which look a saved theme uses, from its page link. None if it isn't one of ours."""
        for overlay in (theme or {}).get("overlays", []):
            path = overlay.get("url", "").split("?")[0]
            for look in LOOK_NAMES:
                if path.endswith("/" + PAGES[PRESETS[look]["page"]]):
                    return look, overlay
        return None, None

    def refresh(self):
        theme = self.theme()
        look, overlay = self.look_of(theme)
        if theme is not self.synced:            # read the saved choices once, then leave your typing alone
            self.synced = theme
            if look:
                self.look_var.set(look)
                minutes = parse_qs(urlsplit(overlay["url"]).query).get("minutes", [None])[0]
                if minutes:
                    self.minutes_var.set(minutes)
            if theme and theme.get("title"):
                self.title_var.set(theme["title"])
        if look:
            self.now_label.configure(text="Your screen: {}".format(self.BLURBS[look].split(":")[0]), text_color=TEXT)
            self.now_detail.configure(text="Title '{}'. It is shown by the '{}' source in the '{}' scene.".format(
                theme.get("title") or "-", overlay.get("source", ""), self.SCENE))
        else:
            self.now_label.configure(text="Not set up yet", text_color=AMBER)
            self.now_detail.configure(text="Pick a look and click Apply to OBS. The app makes the scene and the "
                                           "screen for you (it asks first).")

    def apply(self):
        app = self.app
        if not app.need_connection() or not app.ensure_scene(self.SCENE):
            return
        look = self.look_var.get()
        preset = PRESETS[look]
        page_file = os.path.join(PAGES_DIR, PAGES[preset["page"]])
        if not os.path.exists(page_file):
            messagebox.showwarning("Page file missing", "Could not find {} next to the app. Use Settings > About "
                                   "and updates to reinstall the latest version.".format(PAGES[preset["page"]]))
            return
        title = self.title_var.get().strip() or preset["title"]
        minutes = self.minutes_var.get().strip()
        minutes = minutes if minutes.isdigit() else preset["minutes"]
        old = self.theme()
        theme = dict(old) if old else new_theme(self.SCENE, preset["accent"])
        theme["name"] = (old or {}).get("name") or self.SCENE
        theme["accent_color"] = preset["accent"]
        theme["title"] = title
        url = build_page_url(app.cfg["settings"], preset["page"], title, theme["name"], preset["accent"],
                             theme.get("font", ""), minutes)
        _look, current = self.look_of(old)
        source = (current or {}).get("source") or self.SOURCE
        client = app.session.client
        try:
            kinds = {i["inputName"]: i["inputKind"] for i in client.get_input_list().inputs}
            if source in kinds and "browser" not in kinds[source]:
                source = self.SOURCE
            if source in kinds:
                client.set_input_settings(source, {"url": url, "is_local_file": False}, True)
            else:
                if not messagebox.askyesno("Add to OBS", "Add your Starting Soon screen (a Browser source named "
                                           "'{}') to the '{}' scene?\n\nIt goes underneath that scene's other "
                                           "sources. Nothing else in OBS changes.".format(source, self.SCENE)):
                    return
                made = client.create_input(self.SCENE, source, "browser_source",
                                           {"url": url, "width": 1920, "height": 1080, "is_local_file": False}, True)
                client.set_scene_item_index(self.SCENE, made.scene_item_id, 0)
        except Exception as exc:
            app.on_obs_error(exc)
            return
        others = [o for o in theme.get("overlays", []) if o is not current and o.get("source") != source]
        theme["overlays"] = [{"source": source, "url": url}] + others
        themes = app.cfg["themes"]
        backup = list(themes)
        if old in themes:
            themes[themes.index(old)] = theme
        else:
            themes.append(theme)
        if not app.save_cfg():
            themes[:] = backup
            return
        app.session.refresh()
        themes_page = app.pages.get("Themes")
        if themes_page is not None and themes_page.editing is old:
            themes_page.loaded = False          # it re-opens the saved version next time you look
        self.synced = None
        self.refresh()
        app.flash("Starting Soon screen updated: {}".format(self.BLURBS[look].split(":")[0]), GREEN)

    def show_now(self):
        if self.theme() is None:
            messagebox.showinfo("Set it up first", "Click Apply to OBS first, then show it.")
            return
        self.app.switch_to_scene(self.SCENE, True)



# -- TikTok LIVE (read-only, through the FoxDen TikTok hub on this PC) --------

TIKTOK_HUB_URL = "ws://127.0.0.1:47880/"
TIKTOK_DEFAULTS = {"tiktok_reactions": False, "tiktok_follow_fox": True, "tiktok_gift_min": 500,
                   "tiktok_gift_fox": "GG fox", "tiktok_gift_scene": "", "tiktok_gift_secs": 10,
                   "tiktok_hub": TIKTOK_HUB_URL}
TIKTOK_FOXES = {"Follow fox": "follow", "GG fox": "win", "Raid fox": "raid"}


class TikTokHubLink:
    """Read-only link to the FoxDen TikTok hub (BetterTok listener 2.x) on this PC. Calls on_message(msg) from
    a background thread for every hub message (events and stats) and on_status(state). Never sends anything
    to TikTok; the only thing it ever sends the hub is the word 'stats'."""

    def __init__(self, url, on_message, on_status):
        self.url = url or TIKTOK_HUB_URL
        self.on_message = on_message
        self.on_status = on_status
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
            self.on_status("missing")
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
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(msg, dict):
                        self.on_message(msg)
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
            wait = min(wait * 2, 15)


class TikTokRules:
    """Turns TikTok hub events into Switcher actions. Pure logic (no OBS, no Tk) so it can be tested.

    decide(event, now, scene) returns a list of actions:
      ("fox", event, name, count)   play a Fox Reaction
      ("scene", scene_name, secs)   show a scene for a while, then go back
    Cooldowns keep a gift storm or a follow wave from spamming the stream."""

    FOLLOW_GAP = 15        # seconds between follow foxes (a follow wave gets one fox)
    GIFT_GAP = 20          # seconds between gift foxes
    SCENE_GAP = 60         # seconds between scene switches
    NO_SWITCH_SCENES = ("BRB", "Starting Soon", "Ending")

    def __init__(self, settings):
        self.settings = settings
        self.last = {"follow": -1e9, "gift": -1e9, "scene": -1e9}
        self.seen = set()

    def setting(self, key):
        return self.settings.get(key, TIKTOK_DEFAULTS[key])

    def gift_min(self):
        try:
            return max(1, int(self.setting("tiktok_gift_min")))
        except (TypeError, ValueError):
            return TIKTOK_DEFAULTS["tiktok_gift_min"]

    def decide(self, ev, now, scene=""):
        if not self.setting("tiktok_reactions") or not isinstance(ev, dict):
            return []
        key = (ev.get("type"), ev.get("ts"), ev.get("user"), ev.get("gift"), ev.get("count"))
        if key in self.seen:          # the hub replays recent events on reconnect
            return []
        self.seen.add(key)
        if len(self.seen) > 2000:
            self.seen.clear()
        t = ev.get("type")
        name = str(ev.get("name") or ev.get("user") or "")[:30]
        out = []
        if t in ("follow", "follow_wave") and self.setting("tiktok_follow_fox"):
            if now - self.last["follow"] >= self.FOLLOW_GAP:
                self.last["follow"] = now
                out.append(("fox", "follow", "" if t == "follow_wave" else name, ""))
        elif t == "gift":
            try:
                diamonds = int(ev.get("diamonds") or 0)
            except (TypeError, ValueError):
                diamonds = 0
            if diamonds < self.gift_min():
                return []
            fox = TIKTOK_FOXES.get(self.setting("tiktok_gift_fox"), "")
            if fox and now - self.last["gift"] >= self.GIFT_GAP:
                self.last["gift"] = now
                out.append(("fox", fox, name, ""))
            target = str(self.setting("tiktok_gift_scene") or "").strip()
            if (target and target != scene and scene not in self.NO_SWITCH_SCENES
                    and now - self.last["scene"] >= self.SCENE_GAP):
                self.last["scene"] = now
                try:
                    secs = min(120, max(3, int(self.setting("tiktok_gift_secs"))))
                except (TypeError, ValueError):
                    secs = TIKTOK_DEFAULTS["tiktok_gift_secs"]
                out.append(("scene", target, secs))
        return out



THANKS_DEFAULTS = {"tiktok_thanks": False, "tiktok_thanks_follow": "Thanks for the follow, {name}!",
                   "tiktok_thanks_follows": "Thanks for the follows, {names}!",
                   "tiktok_thanks_gift": "{name}, thank you for the {gift}!",
                   "tiktok_thanks_share": "Thanks for sharing the stream, {name}!",
                   "tiktok_thanks_gift_min": 1, "tiktok_thanks_secs": 6}


class ThankYouEngine:
    """FoxDen's own gift/follow/share thank-yous, from TikTok hub events. Pure logic (no OBS, no Tk).

    feed(event, now) collects events; due(now) returns the thank-yous ready to show, as (kind, text).
    Follows that arrive close together become one 'Thanks for the follows, A, B and 3 others!', gifts from the
    same person are added up, one thank-you shows at a time, and a flood is trimmed so the stream never lags
    minutes behind. The same messages could later go to chat, if a safe way to post there ever exists."""

    BATCH = 4.0            # seconds to wait for more of the same before thanking
    MAX_WAITING = 6        # keep at most this many thank-yous queued; drop the oldest follows first

    def __init__(self, settings):
        self.settings = settings
        self.follows = []      # (time, name)
        self.gifts = {}        # user -> [first time, name, {gift: count}, diamonds]
        self.ready = []        # (kind, text)
        self.next_show = 0.0
        self.seen = set()

    def setting(self, key):
        val = self.settings.get(key)
        return THANKS_DEFAULTS[key] if val is None else val      # an empty wording line means "skip"

    def secs(self):
        try:
            return min(15, max(3, int(self.setting("tiktok_thanks_secs"))))
        except (TypeError, ValueError):
            return THANKS_DEFAULTS["tiktok_thanks_secs"]

    @staticmethod
    def fill(template, **values):
        out = str(template)
        for key, val in values.items():
            out = out.replace("{" + key + "}", str(val))
        return out[:140]

    @staticmethod
    def names(names):
        names = list(dict.fromkeys(n for n in names if n))
        if not names:
            return "everyone"
        if len(names) == 1:
            return names[0]
        if len(names) <= 3:
            return ", ".join(names[:-1]) + " and " + names[-1]
        return "{}, {} and {} others".format(names[0], names[1], len(names) - 2)

    def feed(self, ev, now):
        if not self.setting("tiktok_thanks") or not isinstance(ev, dict):
            return
        key = (ev.get("type"), ev.get("ts"), ev.get("user"), ev.get("gift"), ev.get("count"))
        if key in self.seen:
            return
        self.seen.add(key)
        if len(self.seen) > 2000:
            self.seen.clear()
        t = ev.get("type")
        name = str(ev.get("name") or ev.get("user") or "").strip()[:24]
        if t == "follow" and self.setting("tiktok_thanks_follow"):
            self.follows.append((now, name))
        elif t == "gift" and self.setting("tiktok_thanks_gift"):
            try:
                diamonds = int(ev.get("diamonds") or 0)
                count = max(1, int(ev.get("count") or 1))
            except (TypeError, ValueError):
                diamonds, count = 0, 1
            user = ev.get("user") or name
            g = self.gifts.setdefault(user, [now, name, {}, 0])
            gift = str(ev.get("gift") or "gift")[:24]
            g[2][gift] = g[2].get(gift, 0) + count
            g[3] += diamonds
        elif t == "share" and self.setting("tiktok_thanks_share"):
            self.ready.append(("share", self.fill(self.setting("tiktok_thanks_share"), name=name or "friend")))
        self.trim()

    def gift_text(self, name, gifts):
        parts = ["{}x {}".format(n, g) if n > 1 else g for g, n in gifts.items()]
        return self.fill(self.setting("tiktok_thanks_gift"), name=name or "friend", gift=self.names(parts),
                         count=sum(gifts.values()))

    def collect(self, now):
        if self.follows and now - self.follows[-1][0] >= self.BATCH:
            names = [n for _t, n in self.follows]
            if len(names) == 1:
                text = self.fill(self.setting("tiktok_thanks_follow"), name=names[0] or "friend")
            else:
                text = self.fill(self.setting("tiktok_thanks_follows"), names=self.names(names))
            self.ready.append(("follow", text))
            self.follows = []
        try:
            gmin = max(1, int(self.setting("tiktok_thanks_gift_min")))
        except (TypeError, ValueError):
            gmin = 1
        for user, (first, name, gifts, diamonds) in list(self.gifts.items()):
            if now - first >= self.BATCH:
                del self.gifts[user]
                if diamonds >= gmin or (diamonds == 0 and gmin <= 1):
                    self.ready.append(("gift", self.gift_text(name, gifts)))
        self.trim()

    def trim(self):
        while len(self.ready) > self.MAX_WAITING:
            for i, (kind, _text) in enumerate(self.ready):
                if kind != "gift":
                    del self.ready[i]
                    break
            else:
                del self.ready[0]

    def due(self, now):
        """The next thank-you to show now, or None. One at a time, each on screen for secs()."""
        self.collect(now)
        if not self.ready or now < self.next_show:
            return None
        self.next_show = now + self.secs() + 0.5
        return self.ready.pop(0)


# -- TikTok screens: this app serves your full-screen scenes to TikTok LIVE Studio (a Link source) ----------
TIKTOK_SCREENS_PORT = 47890
TIKTOK_SWIPE_NAME = "FoxDen Swipe"          # the OBS stinger transition's name
TIKTOK_SWIPE_MS = 500                       # the swipe covers the whole picture at this point
TIKTOK_SCREEN_WORDS = ("starting", "brb", "be right back", "ending", "offline", "intermission")
SCREEN_MEDIA = {".mp4": "video", ".webm": "video", ".mov": "video",
                ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image"}
SCREEN_ASSETS = {".html", ".css", ".js", ".svg", ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".ogg"} | set(SCREEN_MEDIA)


def scene_covers(settings, scene):
    """Does this OBS scene replace the whole TikTok picture (True) or leave the gameplay showing (False)?"""
    chosen = (settings.get("tiktok_screen_scenes") or {}).get(scene)
    if chosen is not None:
        return bool(chosen)
    return any(word in scene.lower() for word in TIKTOK_SCREEN_WORDS)


def screen_card(scene):
    low = scene.lower()
    if "starting" in low:
        return "Starting Soon"
    if "brb" in low or "be right back" in low:
        return "Be Right Back"
    if "ending" in low or "offline" in low:
        return "Thanks for watching"
    return scene[:40]


class ScreenFiles:
    """The only files the screen server will hand out: ones an OBS scene is showing right now or has shown."""

    def __init__(self, app_dir):
        self.app_dir = os.path.realpath(app_dir)
        self.entries = {}       # id -> (path, is_page)
        self.lock = threading.Lock()

    def add(self, path, is_page=False):
        path = os.path.realpath(path)
        key = hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        with self.lock:
            self.entries[key] = (path, is_page)
        return "/f/{}/{}".format(key, quote(os.path.basename(path)))

    def inside_app(self, path):
        return os.path.realpath(path).startswith(self.app_dir + os.sep)

    def find(self, key, rel):
        """The file for /f/<key>/<rel>, or None. A page may also load pictures and styles from its own folder."""
        with self.lock:
            entry = self.entries.get(key)
        if entry is None:
            return None
        path, is_page = entry
        if rel == os.path.basename(path):
            return path if os.path.isfile(path) else None
        if not is_page:
            return None
        folder = os.path.dirname(path)
        other = os.path.realpath(os.path.join(folder, rel))
        if not other.startswith(folder + os.sep) or os.path.splitext(other)[1].lower() not in SCREEN_ASSETS:
            return None
        return other if os.path.isfile(other) else None


def scene_layers(client, scene, files):
    """What an OBS scene shows full screen, bottom to top: animated pages, videos and pictures."""
    video = client.get_video_settings()
    need_w, need_h = video.base_width * 0.8, video.base_height * 0.8
    items = client.get_scene_item_list(scene).scene_items
    layers = []
    for item in sorted(items, key=lambda i: i.get("sceneItemIndex", 0)):
        kind = item.get("inputKind") or ""
        box = item.get("sceneItemTransform") or {}
        if not item.get("sceneItemEnabled", True) or kind not in ("browser_source", "ffmpeg_source", "image_source"):
            continue
        boxed = box.get("boundsType", "OBS_BOUNDS_NONE") != "OBS_BOUNDS_NONE"    # "fit to screen" sizing
        width, height = ("boundsWidth", "boundsHeight") if boxed else ("width", "height")
        if abs(box.get(width, 0)) < need_w or abs(box.get(height, 0)) < need_h:
            continue        # a camera frame, logo or border: not a screen
        st = client.get_input_settings(item["sourceName"]).input_settings
        if kind == "browser_source":
            query = ""
            if st.get("is_local_file"):
                path = st.get("local_file", "")
            else:
                parts = urlsplit(st.get("url", ""))
                if parts.scheme != "file":
                    continue
                path, query = url2pathname(parts.path), parts.query
            # only this app's own pages; never an arbitrary file a source happens to point at
            if not path.lower().endswith(".html") or not files.inside_app(path) or not os.path.isfile(path):
                continue
            url = files.add(path, is_page=True)
            layers.append({"type": "page", "url": url + ("?" + query if query else "")})
        else:
            path = st.get("local_file" if kind == "ffmpeg_source" else "file", "")
            media = SCREEN_MEDIA.get(os.path.splitext(path)[1].lower())
            if media and os.path.isfile(path):
                layers.append({"type": media, "url": files.add(path)})
    return layers


TIKTOK_TALL = {"christmas": "overlays/tall/christmas_soon.html", "brb": "overlays/tall/brb.html",
               "sleeping": "overlays/tall/sleeping_by_the_fire.html"}
TIKTOK_TALL_ANY = "overlays/tall/any_screen.html"      # every other screen: its title and countdown, 9:16


def auto_tall(scene, layers):
    """Which of the FoxDen 9:16 screens matches what this scene is showing (or "" if none)."""
    shown = " ".join(unquote(urlsplit(l["url"]).path.rsplit("/", 1)[-1]) for l in layers)
    shown = shown.lower().replace("-", " ").replace("_", " ")
    if "christmas soon" in shown or "foxden christmas." in shown:
        return "christmas"
    if "sleeping by the fire" in shown:
        return "sleeping"
    low = scene.lower()
    if "brb" in low or "be right back" in low:
        return "brb"
    return ""


def any_tall(scene, layers, files):
    """The 9:16 screen for a scene with no tall design of its own: same title and countdown as the wide one."""
    path = os.path.join(files.app_dir, *TIKTOK_TALL_ANY.split("/"))
    if not os.path.isfile(path):
        return None
    wide = {}
    for layer in layers:
        if layer["type"] == "page":
            wide.update({k: v[0] for k, v in parse_qs(urlsplit(layer["url"]).query).items()})
    query = {k: wide[k] for k in ("title", "minutes", "go") if wide.get(k)}
    query.setdefault("title", screen_card(scene))
    return {"type": "page", "url": files.add(path, is_page=True) + "?" + urlencode(query)}


def tall_layer(settings, scene, layers, files):
    """The 9:16 version of a scene's screen: the file you picked, else the matching FoxDen one, else None."""
    path = (settings.get("tiktok_tall") or {}).get(scene, "")
    if not path or not os.path.isfile(path):
        name = auto_tall(scene, layers)
        path = os.path.join(files.app_dir, *TIKTOK_TALL[name].split("/")) if name else ""
    if not path or not os.path.isfile(path):
        return any_tall(scene, layers, files)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".html":
        if not files.inside_app(path):
            return None
        query = next((urlsplit(l["url"]).query for l in layers if l["type"] == "page"), "")
        return {"type": "page", "url": files.add(path, is_page=True) + ("?" + query if query else "")}
    media = SCREEN_MEDIA.get(ext)
    return {"type": media, "url": files.add(path)} if media else None


class ScreenState:
    """What TikTok should show now. seq goes up on every scene change, which plays the swipe."""

    def __init__(self):
        self.lock = threading.Lock()
        self.seq, self.scene, self.cover, self.layers, self.card = 0, "", False, [], ""
        self.tall = None
        self.test_until = 0.0
        self.reaction, self.reaction_id, self.reaction_until = None, 0, 0.0
        self.closed = False      # sharing turned off: viewers still connected must show the game

    def set(self, scene, cover, layers, tall=None):
        with self.lock:
            if scene != self.scene:
                self.seq += 1
            self.scene, self.cover, self.layers, self.tall = scene, cover, layers, tall
            self.card = screen_card(scene) if cover and not layers else ""

    def test(self, seconds=6):
        with self.lock:
            self.test_until = time.monotonic() + seconds

    def react(self, url, seconds=9):
        """Show a fox reaction over whatever TikTok has now; None takes it away."""
        with self.lock:
            self.reaction_id += 1
            self.reaction = {"id": self.reaction_id, "url": url} if url else None
            self.reaction_until = time.monotonic() + seconds

    def snapshot(self):
        with self.lock:
            if self.closed:
                return {"seq": self.seq, "cover": False, "layers": [], "card": ""}
            react = self.reaction if time.monotonic() < self.reaction_until else None
            if time.monotonic() < self.test_until:
                return {"seq": "test", "cover": True, "layers": [], "card": "TikTok screen test", "react": react}
            return {"seq": self.seq, "cover": self.cover, "layers": self.layers if self.cover else [],
                    "card": self.card if self.cover else "", "tall": self.tall if self.cover else None,
                    "react": react, "v": VERSION}


TIKTOK_VIEW_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>FoxDen TikTok screens</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent}
#screen{position:fixed;top:0;left:0;width:100%;height:100%;display:none;background:radial-gradient(circle at 50% 40%,#2f1a4f,#120b1a 75%)}
#stage{position:absolute;left:0;top:0;width:100%;height:100%}
#stage>*{position:absolute;top:0;left:0;width:100%;height:100%;border:0;object-fit:cover}
#check{position:fixed;left:2%;top:2%;z-index:9;display:none;padding:12px;background:#9B4DFF;color:#fff;font:bold 24px sans-serif}
.card{display:flex;flex-direction:column;align-items:center;justify-content:center;color:#F4EEFB;
 font:700 8vmin Impact,"Bebas Neue",sans-serif;letter-spacing:.4vmin;text-align:center;text-transform:uppercase}
.card img{width:28vmin;height:28vmin;margin-bottom:4vmin}
.card i{width:30vmin;height:1vmin;margin-top:3vmin;background:linear-gradient(90deg,#F2793A,#9B4DFF)}
#swipe{position:fixed;top:0;bottom:0;left:-25vw;width:150vw;display:none;background:#1a0e26;transform:translateX(-200vw) skewX(-14deg);
 box-shadow:0 0 0 2.5vw #9B4DFF,0 0 0 5vw #F2793A;z-index:2}
#react{position:absolute;width:1920px;height:1080px;border:0;background:transparent;transform-origin:0 0;z-index:1}
#swipe img{position:absolute;left:50%;top:50%;width:30vmin;height:30vmin;margin:-15vmin;transform:skewX(14deg)}
#swipe.run{display:block;animation:swipe 1s ease-in-out}
@keyframes swipe{0%{transform:translateX(-200vw) skewX(-14deg)}42%,58%{transform:translateX(0) skewX(-14deg)}100%{transform:translateX(200vw) skewX(-14deg)}}
</style></head><body><div id="screen"><div id="stage"></div></div><div id="swipe"><img src="/fox.png" alt=""></div><div id="check">FoxDen link loaded</div>
<script>
var box=document.getElementById("screen"),stage=document.getElementById("stage"),swipe=document.getElementById("swipe");
var seq=null,shown="",misses=0,ver=null;
// LIVE Studio draws the source with an older browser than its preview: stick to long-supported features.
var check=document.getElementById("check"),checking=/[?&]check/.test(location.search);
if(checking)check.style.display="block";
function fit(){                      // the biggest centred 9:16 box in whatever size the source is
 var W=window.innerWidth,H=window.innerHeight,w=Math.min(W,H*9/16),h=Math.min(H,W*16/9);
 if(!w||!h)return;
 stage.style.width=w+"px";stage.style.height=h+"px";stage.style.left=(W-w)/2+"px";stage.style.top=(H-h)/2+"px"}
window.addEventListener("resize",fit);
// A fox reaction: the 1920 x 1080 page OBS shows, cut to its middle and sat above TikTok's chat.
var rid=0,fox=null;
function placeFox(){
 if(!fox)return;
 var W=window.innerWidth,H=window.innerHeight,k=Math.min(W,H*9/16)/1000;
 fox.style.transform="scale("+k+")";fox.style.left=(W-1920*k)/2+"px";fox.style.top=(H*0.78-1080*k)+"px"}
window.addEventListener("resize",placeFox);
function react(r){
 var id=r?r.id:0;
 if(id===rid)return;
 rid=id;
 if(fox){document.body.removeChild(fox);fox=null}
 if(!r)return;
 fox=el("iframe",{src:r.url,id:"react",allowtransparency:"true"});
 fox.onload=function(){try{var d=this.contentDocument,c=d.createElement("style");
  c.textContent="#stage{top:0;left:0;width:1920px;height:1080px}";d.head.appendChild(c)}catch(e){}};
 document.body.appendChild(fox);placeFox()}
function el(tag,attrs){var e=document.createElement(tag);for(var k in attrs)e.setAttribute(k,attrs[k]);return e}
function draw(s){
 stage.textContent="";fit();
 var tall=!!s.tall;
 box.style.display=s.cover?"block":"none";
 if(!s.cover)return;
 (tall?[s.tall]:s.layers||[]).forEach(function(l){
  if(l.type==="video"){var v=el("video",{src:l.url,autoplay:"",loop:"",playsinline:""});v.muted=true;stage.appendChild(v)}
  else stage.appendChild(el(l.type==="image"?"img":"iframe",{src:l.url}))});
 if(s.card&&!tall){var c=el("div",{"class":"card"});c.appendChild(el("img",{src:"/fox.png"}));
  var t=el("span",{});t.textContent=s.card;c.appendChild(t);c.appendChild(el("i",{}));stage.appendChild(c)}
}
function apply(s){
 if(s.v){if(ver&&s.v!==ver)return location.reload();ver=s.v}
 var next=JSON.stringify([s.cover,s.layers,s.card,s.tall]),changed=seq!==null&&s.seq!==seq;
 seq=s.seq;react(s.react);
 if(changed){shown=next;swipe.classList.remove("run");void swipe.offsetWidth;swipe.classList.add("run");
  clearTimeout(apply.t);apply.t=setTimeout(function(){draw(s)},500)}
 else if(next!==shown){shown=next;draw(s)}
}
function poll(){
 var x=new XMLHttpRequest();
 x.open("GET","/state?t="+Date.now());x.timeout=2000;
 x.onloadend=function(){
  try{var s=JSON.parse(x.responseText);misses=0;apply(s);
   if(checking)check.textContent="Connected. Screen "+(s.cover?"ON":"off")+", "+window.innerWidth+" x "+window.innerHeight}
  catch(e){if(checking)check.textContent="No answer from the app: "+e.message;
   if(++misses===8){seq=null;shown="";react(null);draw({cover:false})}}   // app closed: never hide the game
  setTimeout(poll,200)};
 x.send();
}
swipe.addEventListener("animationend",function(){swipe.classList.remove("run")});
poll();
</script></body></html>
"""


def make_screen_server(state, files, port, host="0.0.0.0"):
    """A read-only web server with four things on it: the viewer, its state, the fox icon and the screen files."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, *args):
            pass                # pythonw has no console

        def do_GET(self):
            try:
                self.route()
            except (ConnectionError, TimeoutError):
                pass

        def route(self):
            path = urlsplit(self.path).path
            if path in ("/", "/tiktok"):
                return self.send(TIKTOK_VIEW_HTML.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/state":
                return self.send(json.dumps(state.snapshot()).encode("utf-8"), "application/json")
            if path == "/fox.png":
                return self.send(base64.b64decode(FOX_ICON_128), "image/png")
            parts = path.split("/", 3)
            found = files.find(parts[2], unquote(parts[3])) if len(parts) == 4 and parts[1] == "f" else None
            if found is None:
                return self.send(b"Not found", "text/plain", 404)
            self.send_file(found)

        def send(self, body, kind, status=200):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_file(self, found):
            size = os.path.getsize(found)
            start, end, status = 0, size - 1, 200
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
            if m and (m.group(1) or m.group(2)):        # video players ask for pieces
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)) if m.group(2) else end, size - 1)
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    return self.send(b"", "text/plain", 416)
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", mimetypes.guess_type(found)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Accept-Ranges", "bytes")
            if status == 206:
                self.send_header("Content-Range", "bytes {}-{}/{}".format(start, end, size))
            self.end_headers()
            left = end - start + 1
            with open(found, "rb") as f:
                f.seek(start)
                while left > 0:
                    chunk = f.read(min(left, 256 * 1024))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def server_bind(self):                    # skip the slow name lookup, which froze the window
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = "foxden", self.server_address[1]

        allow_reuse_address = os.name != "nt"     # on Windows this would let two apps share the port

    return Server((host, port), Handler)


def lan_address():
    """This PC's address on the home network (no data is sent to find it)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.255.255", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


FOX_EVENTS = ("raid", "follow", "win")      # reactions that pop up over the stream and leave again


def scene_shows(client, scene, source, seen=None, group=False):
    """Is the source visibly in this scene, directly or inside a scene or group that is in it?"""
    seen = set() if seen is None else seen
    seen.add(scene)
    get = client.get_group_scene_item_list if group else client.get_scene_item_list
    for item in get(scene).scene_items:
        if not item.get("sceneItemEnabled", True):
            continue
        name = item.get("sourceName")
        if name == source:
            return True
        nested = item.get("isGroup") or item.get("sourceType") == "OBS_SOURCE_TYPE_SCENE"
        if nested and name not in seen and scene_shows(client, name, source, seen, bool(item.get("isGroup"))):
            return True
    return False


def put_on_live_scene(client, source):
    """Make sure the source is on the scene that is live now. Returns the scene's name if it had to change it."""
    resp = client.get_current_program_scene()
    scene = getattr(resp, "current_program_scene_name", None) or getattr(resp, "scene_name", "")
    if not scene or scene_shows(client, scene, source):
        return ""
    hidden = [i for i in client.get_scene_item_list(scene).scene_items if i.get("sourceName") == source]
    if hidden:
        item = hidden[0]["sceneItemId"]
        client.set_scene_item_enabled(scene, item, True)
    else:
        item = client.create_scene_item(scene, source, True).scene_item_id
        video = client.get_video_settings()
        client.set_scene_item_transform(scene, item, {
            "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsWidth": video.base_width,
            "boundsHeight": video.base_height, "positionX": 0, "positionY": 0})
    return scene


class ScreenShare:
    """Runs the server, and follows OBS on its own connection so the swipe lands on time."""

    def __init__(self, connect_info, settings, app_dir, port=TIKTOK_SCREENS_PORT):
        self.connect_info, self.settings, self.port = connect_info, settings, port
        self.files = ScreenFiles(app_dir)
        self.state = ScreenState()
        self.stop_event = threading.Event()
        self.server = None

    def start(self):
        self.server = make_screen_server(self.state, self.files, self.port)   # raises OSError if the port is taken
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        threading.Thread(target=self.watch, daemon=True).start()

    def stop(self):
        self.stop_event.set()
        self.state.closed = True
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def link(self):
        # the PC's name, not its number: LIVE Studio refuses the number, and the number can change
        return "http://{}.local:{}/tiktok".format(socket.gethostname(), self.port)

    def react(self, page_url):
        """Play on TikTok the fox reaction OBS was just given (the same file:// page and settings)."""
        parts = urlsplit(page_url)
        path = url2pathname(parts.path)
        event = parse_qs(parts.query).get("event", ["hide"])[0]
        if event not in FOX_EVENTS or not self.files.inside_app(path) or not os.path.isfile(path):
            return self.state.react(None)
        self.state.react(self.files.add(path, is_page=True) + "?" + parts.query)

    def watch(self):
        client, looked, scene, layers, tall = None, 0.0, "", [], None
        while not self.stop_event.is_set():
            info = self.connect_info()
            if info is None:
                client, scene = None, ""
                self.state.set("", False, [])       # no OBS: show the game
                self.stop_event.wait(0.5)
                continue
            try:
                if client is None:
                    client = obs.ReqClient(host=info[0], port=info[1], password=info[2], timeout=3)
                resp = client.get_current_program_scene()
                now = getattr(resp, "current_program_scene_name", None) or getattr(resp, "scene_name", "")
                cover = scene_covers(self.settings, now)
                if now != scene or time.monotonic() - looked > 2.0:
                    scene, looked = now, time.monotonic()
                    try:
                        layers = scene_layers(client, now, self.files) if cover else []
                    except Exception:
                        layers = []                 # fall back to the FoxDen card
                    tall = tall_layer(self.settings, now, layers, self.files) if cover else None
                elif cover and not self.state.cover:
                    layers = scene_layers(client, now, self.files)
                    tall = tall_layer(self.settings, now, layers, self.files)
                self.state.set(now, cover, layers, tall)
            except Exception:
                client = None
                self.state.set("", False, [])
                self.stop_event.wait(1.0)
            self.stop_event.wait(0.15)


TIKTOK_SWIPE_WEBM = (
    "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAXxqEU2bdLtNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHYTb"
    "uMU6uEElTDZ1OsggErTbuNU6uEHFO7a1OsgwF8VOwBAAAAAAAAWAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsirXsYMPQkBNgI1MYXZmNjAuMTYuMTAwV0GNTGF2ZjYwLj"
    "E2LjEwMESJiECQJAAAAAAAFlSua86uAQAAAAAAAEXXgQFzxYig44jfg+NrbJyBACK1nIN1bmSIgQCGhVZfVlA5g4EBI+ODhAH8oFXglrCCB4C6"
    "ggQ4moECU8CBAVWwhFW5gQESVMNnQIBzc6BjwIBnyJpFo4dFTkNPREVSRIeNTGF2ZjYwLjE2LjEwMHNz2mPAi2PFiKDjiN+D42tsZ8ilRaOHRU"
    "5DT0RFUkSHmExhdmM2MC4zMS4xMDIgbGlidnB4LXZwOWfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDEuMDMzMDAwMDAwAB9DtnUhepzngQCgTaWh"
    "SIiBAAAAgkmDQgB38EN2GDgkHBhWGAFYf9n6Po/neA/7D/I+w+/a/be06p6je+Sbqe63d7rsH9uV6915bnrnU9a3c/r2nvf6U9d7Jr/5/8P5v3"
    "6q/V8j9PxuEYu9Ni79QqdfBwBCKv/AD3H6AAAAAAeIfdWeFB0Icr4lerKRNI3X6gOEzBoTiilOujyHmS68Y+Uq5ozjsQ/dWxy9UTbdiOtvkzog"
    "Ik28b5Obm6ePXI7/A7lWoAgzYhPnqyfRCE56uEzZhlSiPyYLgEyKtFWMGp2GQ6EJegmi4tCMqjyLt1I/z0ABNL9fwqSkBhall4wtth00xQGQvk"
    "yuh/mcMtm7EskkMN2T6X+4hDBdhd7XCtYotlT6qTXmXReewZR7+441gkA5x3JrBN42xO0/Hr5WuFmwAaTAA6RwNH39OygI1g6ceqrJpOxnkVKy"
    "NnAy8eSkQXR+d2EtsHLfnTa9Kh0I8ZqL1TKXgRjDoJ9Is4b5ZCaq5WffCegdRxRxOz/WQHNRtaWplGLjoDEQm9wb0RPqaWEc+nHxWalnVYGd5N"
    "7f6uBcQ4zDRyJa4FHJZ0/M8BFHkEHKJTHGXBF9LdVK26sXDWX+b4zltA7fZXhMUdZ682yLOA6o8V4OWLbbIAjs/g3anOSE6SORFj6M7uaCne+t"
    "GxdKtA/lmSAerm1aRrtIgA5iPpdrTA/7iRBAZaYA1lnRpnkVOBrIEWQUBTge7NbgiI3Wsl1hPw0izKVRdM2acqJn6cEqMLmYbZQqLcc+bV6coV"
    "ugJZ2YGeBWf/CqOiwrHeHrAs/nPqw0RZZYmlVfHbzIFjxy7IVkykQsFUHOP99lmqa22RZe+5f3VazxjYB7JbG0xvinEehT2EmMp281Gw0YPaXQ"
    "PjMWQ13HyxGbT2unuofYaQl8RX+C9s0zBGrMgs1Kime2Kxu/JBQkCc5f4C14dlG44WS3SslmYs7/FgyuNIUk1MhrJLYgEWjfzGT4eHJ0sgDnmH"
    "cqhySKmlLf5sHgFAxj2PRA+CbWy0tFMrFSmMjQJptAAr6CYDwnUlD2bK4AqiHkyzc8fR1FS0+eVxzQIyPe1x0TW4/4PxRsUpJJdZDjbHARFWTl"
    "Gm8C25FXhNvj2xECvsmbZhC6KIMZsdukfS7Wr9+yNTxwWhO5djJPFnixeyj5hE7ilXh1XSFXA8GfJLItoXw3FFL6zz9FshS3Ex04ADmE/POkOL"
    "hR06vFitHIfZtU1MfJxzhq1lAHKtahxwOrX7mKWYB50aJhpIH2YNvBx1LsIyRaQyaCIYkfyGHiJHRKnPfRzP8cHRK3PjJltrA6J0f4G6XbJJJF"
    "0xd73SPdKitT+4f8dqHkIsIpCEOwVd4odZwwQ4B7HCR8//K5bRvbHUMh6s4PtLn/7kAbdXvtJS/ghtBu6Rmudpt5PmG+90R5gBmyWAZiUK6DJf"
    "7gvQ2YM3D+iV++Ti0WOhWaPDDnKOwEpQaQf7rTXc4m389Jiz0LU18EWcJMOBrc8wd4z+2I6qWiDg9s5Cx6LTdOHj+hPEXfyRQJAIKn3mebHJOY"
    "BpbK/uQXoCSKLg9Ehqu28PbI8OCFVU8ZdXDERwo0nLPhfjZECA/YbcE9GVpgldJvzKuOMjjd4quREJdZDjbHARJHzI4XElGdE4ot7/k9FCiOqO"
    "J2f6yA5qNrS1MoxcdAYiE3tB609eI5/W9AQg2NOCKVR3XmmXA4zp1yTL+RGgHcFTKw+ABdZGUSs1aiB/p9KqAmPubmPq2SDPhQPerqDMYp6h8+"
    "Zuhp8urGy9r3sfVPdn/nAgeA78iYgBYfyuPgbpUms1j3h0HsOI4IqvIG/2oWctoHb7K8JijrPXm2RZwHVHiu/9zKMBHRZoQ0msY+qLJjlZ1LxK"
    "RqLXr8R2ECQO/Wo8D9qpBtjnG1KobxmuDyWk4+AKRy82QU0DDfuvAFR7AzppAhIAlaI4AX9zDpXWsa3nJg4jgiq8fZhd6nl8GVcY/B/Saky+4n"
    "piHEz/+jd9pGQ0msdIg7Vtds6iswO5gVD2raSoNIaWrBICGYB9q1ED/XlRCMtSykc9+BJYPYyKhXiU8WRBrfblngboDnVcNLFDBvG7FvxYzRQP"
    "FE3Rlz7o+LhI1rmKqY4YfRspAurdFGz17Bu+OOcNWuFro0D6zWaJElHpBtgKczcoCCM2P52tZ714FVLk0q7LcdGBxTECwKKgN3HZnsGscGxSkk"
    "l1kONscBEVZOUabwLbkVeE2+PbEQK+yZtmALf7q5oVIajWwAfg3484iq1E7fGdulV2LCxsONOOsdQ0T8+8B6fpk5lnnk529KYRIJwpcHktJxws"
    "fRndzQU73wljCQ9E1FF2bPmMK2nkSyQ1L3xDaXBpqY+TjnDVrKAOVa1Djgc+HYRqu28PbI8OCFVU8ZdXDERwo0nLPhfjZECA/YbcGTyg1CvzJF"
    "pDJoIhiXQo5RA9LwQgN0Hiq6prClSK8CuAp+cdT34AVp68Rz+t6AhBsacEUqjuvNMuBxnTrkmX8iNAO4KmVh8GDgBGGFwYTyoWdHEP21UWyQOB"
    "zd6n3SfjLpyiYg+mp/Cf9h88xjJYBMpIlL7J0yVgC7Vwd3HOi3n5n4lOeh4DOxJJdZDjbHARO/zfGctoHb7K8JijrQRLPnkuhA0bUXNTzZNSp0"
    "WaENJrGPqiyY5WdS8Skai16/EZ1Zuvn1hnb3Op2MEGcSG9jHG4cYQ4whxhDjCHGEOMIcYQ4whxhDjCHCwAAAAAAvZzg1kSzJc1PgclA3whw/Ld"
    "x67Nv2ZlsyZ5kgnI6KBxhDh+W7j12bfszLZkzzI2AAAAAqZzg1kSzJcW2ZlszLZmWzMtmZbMy2ZlszLZmWzMtmZbMy2ZlszLZmWzIAZzg1kSzJ"
    "c1PgclA3whw/Ldx67Nv2ZlsyZ5kgnI6KBxhDh+W7j12bfszLZkzzI2B1oUUWpkUT7oEBpUUNgkmDQgB38EN2CDgkHBhWGADofp3gP+w/yPsXv+"
    "f2XuunfxvZvpeHwznrvddy3y+o615bntFAdO9c6/gHlNescs8AzR19IBeA+B7gAAAABC1l1R11ULO45FivDe1Nm3oQHGKiNfsqPVPYaFcJgQFf"
    "wI1N9o4nHDYq9Fax3KqS0uHf7EteD3sddFrOFcG4VOiyJrsKTShBc+2XFs8GPctqg63Zko5JiIut9L//D0lUdGG673gcZ2DGnA5oz1ojKCf4a0"
    "gArCZ6a4/YEKAA12OagLubnHsdfXV8RlfPUU3F+u6JFZ31cX+O95xonOCMwfEUCs1RTZXTMPYD+VJdMmmHCnV7QzSB5QbDvFoM7axtnAcVh0rk"
    "L44yVOU70wIfljEUpta/NJVMJgO7+7PWVOz99xwnQea8WG4w+doiuhzoIld0ax3wGMtXn1ymlygpxL68OLP3SNsn0+I8HAeIFa9KgX1vCG6gGu"
    "xzUBdzc4bZiTbEO/7IvVxD8u8eTGwV6jQ5AW84TgD7XpfICfupuJqqpbEVvVEymq2aW+XpvoHHgd1dz5qL7zPlV3qrc6PJ+3uNh9DhXgOyCNkZ"
    "r//rqGaN0e9uWs0ZkN3SDux18VQU2nKGUlGHjvHmsadDktejVQbZcWzkuEte1vi28phZjBKPmBFChp11G8VuZxO4UH8je0999RyKDdRtpW3C+S"
    "YP+AqK33wLYai9ilhtBLPRxOOGxV6K1juVUlPHszjOjx2r8lYGDf1RiZjcEJN65H7NhNHjdNhwOlGitgbH2J3ONrl8m4VOiyJrsKTShBc+2XFs"
    "9TWXG4o33pi1iuUaCJI3/w9JVHRhuu94HGdgxpv3NXM8aU+YmpEFehv55tmdn6gnQU1DSzBR2RcYLQnjJRmeGEh0O9KgX1gPHcJq5EUYrcCW5o"
    "ZBciQKQJwiLBv7+v8hm4SeMIrctka5vAvF9BD+S4o5fCW3f/vXg+QuToLMftxjtsB8kLL14/+Jr7oFlGitgbH2J3chFgBCIk5eiXZKh9pjXu/J"
    "U+TOzodjw/Kkbzb1Y1nRwwsj6FfMehOE+05Y/maME1ccZuQ4TDv1TMwRtEsXyC/dkmhgIXu4AKj+P/nseiFX26qkro1ZJ/X+QzcJPGNqWJu6/+"
    "poFOSstcX/iXSn30rxvW8qgDTNkrxYEycnH/kHHnlPohIKtLVPWC5PYt0tHmz2dNtsvlEN5dSQ3UA12OagLubnDTY9wazaH/aOdcf/E19xxEJM"
    "Av+XkrZ4PoDPfBOziCDdQ4rDpXIXxxkqcp3qjt0Xo1yAEuTxxR7Rme74ro1ZJ/X+QzcJPF9G1AcWQl5GQgHKqrXlI0kmWWGIsjisYVC/LvrZfJ"
    "mHtcqN2C7k4YlS4hr3dim6RUhyHfA2k6TckXir68mG2cs5qdou7p/Ccgbotr17pb2FlB6n8f/h6SfP1JHVWklCVKFMv2nIwib338NeYkkG8iC8"
    "IAtm8oQbD0W2NBJjQ2gtPzvK19mmTMGN3FMOMsw9bt83e3A+OzYBvZmC7dozDcAAAAAAL2XVKEC4T8+97dvm7imG9mYH72ZfN3FMN7MwP3sy+b"
    "uKYb2ZgfvZl83cUw3szA2AAAAAKmXVKEC4T845u3zd7cD47NgG9mYLt2jMOMsw9bt83e3A+OzYBvZmC7dlgGXVKEC4T8+97dvm7imG9mYH72Zf"
    "N3FMN7MwP3sy+buKYb2ZgfvZl83cUw3szA2AoEG5oUEHgQAhAIYAQJLxIUQGABR/ow0Rxb+z1+uv0z7B0E/xDVaAAAAAAMt/9d+cp2yMIvW+Yk"
    "ph56RcStLrXr/FZqCUndmWdnwoEf3V3p2vDLRShEhxnIdJfwiGuZ4X9dvodto7Ifsmbtc8czk4gMQjOOQbfVLCvEsKu3X3dhdWG5OdCP0hgI3d"
    "WEEeZ79XOmeBzblrD/YzcjAIO+1Ly2V5u20L1v4L92to+aEywMUg0AK7y8MWQ5WozWmwtLPs/S0LHysmZYKMcxruvFO/VzZgowzsG9Ax7bUHbR"
    "c+UzkTZWRL40kXeuAb35tpW4e6rmIZPFHsgAAAAAVoERY+AAAAAARn+w8AaBEWPgB1oUCopkCl7oEBpUCfhgBAkpw4UQGABAASeUBhji39nr9c"
    "HQSEq0AAAAAAbF6M9WgbmpDSWub+Rm90iRE8x7B32kG63D5Qt1MwspfCpUFu/tqfsKBq8tc+FQ1bdsJrehyU9yy1kUP/i2GFPWDKecZjWdpOBq"
    "2O2NWS0KBdJySLxu3iS7vPLnzgHyq+4RDIkQsvw5/bItDm5AAAAARLJUigAAAABEsyqYBLJUig+4HfoEHooUFtgQBDAIYAQJKcRE/BgAQAf9/7"
    "jTGABp5MVuu/yUwAAAAAATZ/3AfSr/n/gFXi924zQpIKWloye+qsxoZhHrkpc9bcrMOVjpx3j9QE+b0chxb1lenjxZ300KTbMLYcbBWUnKoK2D"
    "iwd4XObMFoGvIO/sD2byLUWi+WjZLPrubCY/UGb20eeHxbx0uMpg471c49LPqqv5odGiY+e6/BhGkhRu8pys5ePFKjn+2qPG6q9bj7E55DXeMK"
    "LzO/ZSQddC4fdiN846E4Tt6DHREpZFs7Pp52FFCgjyg5Or0T8CDkknneVxQOi/s5oIpPzLv7wCcN1RX6WiKcOQs/0sbTAFPt8UANduXbrxg5Eq"
    "X6SNrFbAzsgjxIoQ7YXrf5KSG8sVYwZFQ25bBVX4XrhCxAXzYOgEp5xzpPyijK/sjSE/nzE2KtU+/k+63BJOHVy15IAzR41SNOqT0bbVeAAAAA"
    "BGmHHXAAAAAEaWNlYGmHHXB1ofKm8O6BAaXrhgBAkpxAT8GAAkBwxvl1UlcQAAAAAABCd0+SYc4sAxDpm4DoAaFomRloA3g1maGgUGUS+gwrL8"
    "dSDr54GxgJt5bng0jXJXP+1VTOkCTfpCSXZIVn8Yt+F2GgAAAAA04IbAAAAANOCEBOCGz7gd6gQoGhQT2BAGQAhgBAkpxkUQGAAUBwzaAAAAAA"
    "AQ4ALKhQCP/xAffX/z8IVZgBjOTa+bVgBLzc506HWjFKfc12nt+griglzKUW+gradrv1p+jEwglV7U0D/1nJViE1MSNpIspppKKn6gGy7InY8h"
    "XSV0ys+QyTRZn3wjzvcmzf9NHdZhNlMIjsQEHtOT962Z8IC3HgFPKDeqy12DiM4MMF0apRFyeI5xSALCMDm/Z9egCpYIE2G4Qbn4iF24HfamKn"
    "oldgQQwkO/MxJ6NfrPqBUOci+8SB1ZxD3V3/1gQ64FlnjkPZzpw6qw8x1u0c+ribmS3wEhYHJMb+yYqX5B3WbHBEO9hY3cVd6BPsTFOdcxRuzL"
    "UYeawwyqGi0QMzXOBGCI2tk99ygb4rRIAAAAAFQ8nWyAAAAAAFQ593wABDydbIAHWhQTqmQTfugQGlQTGGAECSnEhRAYABwH7YFAdpnAAAAAEK"
    "dgNv/z5IzPtbTygWEZm014rf9i4eBcgFJfpzifKADgj8GoT+5rMdCKJ6GbctGiDzJQSVeC3hdz6dzqAQAKH+16l4bzG/+vmERsKXWZGKbmzKlG"
    "qJ6VWeQjLK/6lAIrAsjixDlyP37skl/F892cfIoL5wLDtepg4mRTJUL9DGduiMySg9Oj68cuHUPwcxSj6ZTRyGSFh9LyttYXEQsDa8VYxhwsbv"
    "4q7q10eakKRgqOHyuxJNhonlIFqrbJrQcg82mWz3TG0K6OsZzzOLeaCZtim1DjmA4TlFMeE8bvCRLrZ2Jwc0++3AxBcoDaDgf6OxfbNLzmdjJ5"
    "KY4w+wVCdarD08LUPMC5aPG64AAAADTghsAAAAA04IQE4IbPuB36BEZ6FCcIEAhQCGAECSnDhOQYAIgH7PBi/wjxiyIi9GitFSGXO5/UduxifU"
    "l3yvt/QmR2C3AAAAAAInc8Qu9zIafTNd40fwufC0VqdSK+X6aIptXP1aPuleeo+W3I3uk0UVBtA9mw+YVCBOC4w1zQscFjKffNBrmah7IKg1fw"
    "rrMYDmVBelJJfu7Wf6nyFBiBCTV62f+nkL6KY1zyMnC8QDwoOqEJQiiLg8eeoe1fSlPK7mITP/j5cFXIIdonkV/Oap0Albu37AMPuCKRy0DdVX"
    "vW601lsDgJlBhqpPr2ar5XgxsZi3zPP4Cw58F/i5199xB4gott4wQTOjGo8IuhmJfvJIVUINtookWJHIqCZUDhs+ya5IU/zSIScwTVSs3KwSTe"
    "LV8qqUZBl6nszlupRXLTU/oSL2RuWrcUqH7VY5PF2wEMawa6Z/EwbAqrzbatndrCDyxFCS8dSlDa2Ok+gi6CHT9ctujo7dQFQL9K94L3YMDJnk"
    "SuenqJBG8Ozx0maQP0+rvE+UTANqzDJJgrriq1BJMKkeKPRIGqgF7VoXaRpOhS2bTtueXGnSI0JjxLzHS/Zii12KrQAugAo4H1t+WwPL4/dt9z"
    "xtxCR7UM9ITIdk4pNayPMutuWZLvxueNXwkTYh24KGD622Hz+XRrpUq4M5B71zvKBZ5z0MiYm4O9IzrQI9PIVkcttAABthac/xT5qbAD1LmMY8"
    "HLPB/xftvgD/ZyEqAK+X93c7jqOnZ1huNi2cn0oGxrChel2dOd/8JB4NX9cEYfHp2Zd3bXY/2eq6+DyQn+DTTwp2yXGuc2AAAAAEW/Mk+gAAAA"
    "RblhIgW/Mk+nWhQe2mQerugQGlQeSGAECSnEBOQYAHgHd73kfsWBZPAE6o6nukgdEojRdbtfFboJQQltwAAAAAAaNzocQ4075h9T8wnLZsCw4N"
    "q1271YrOhD9poquyjPf/a0rOVcz8ZGZ+4YD+T9dWHUyLzxojJuVHSZVec2zeVnk4gTaTvZKB/wpqPet9kJ69lRxgj8/3OUJQbR9Gmn9kbAfPWl"
    "RSRDNsHNEGs5L514ehbGOPrwGX+28Klc52bHx2Yv6Di/4wz8AIcAdpCqTdpEUumVyQs9N/P2S8eFW5s29R4LIKAgvynzO1g7tq3cHSTiVXcKMt"
    "TqzfqUdynEL6Tl6ysR3C5HgNnxCM9MDULrf7sAhmxDOI3wOA0R7hTUusbaEjvird3135mi5jtRJyBgOn8EiOAg0QH2zvqfXcc/seWTeeeXqIL9"
    "xg4ZoLiAQk05ocODJRc1HnEobIsanTyChiiYYbzsRHuPGII3hZ7ybG8T2ydOaAWqafA2rce6iqIrREUJDSsyzhF+kIUWSCkHwvMVFX6JjtjFx9"
    "KciWvRbIQzmPOvAJbcQFUylsfunkIm7ET91ry0mp51HM3siOUgxVtIEbaVOXSANAnZROkxyPJDsQiGdQwY13yUk67FB5cdM5AAAAAARUulcAAA"
    "AABFVfIQBUulcA+4HfoEbooUODgQCnAIYAQJLxEUQGACt/m/xxX89OfMyrjAhrsHwG5P4C8WNENb4YSBFpXpKQs4H1f+f/Xq0UYAAAAAACnTOV"
    "izWyqjIhVEeHKEGeSIZ4vtFMzS0wbNbnLIcWnzBEsZwmrJLwD9/WtbC4cum/y/RPUuhJ/nUfgeWtiRlYdYOX0aL0snvjb1QYstCgJhNSm0IGpL"
    "J2TwTyfUJUGMXdFJ3BtCOefE/N8+m16eGOPn1ZWaOnrUuT6VkPXgEK7KCpz4z6cAQo+pgquUCS3UapjrL/77p1T40Xp6zpjfIEILj9+/wFEneO"
    "W8Gmv3juoCJAmBJKeM/GiVLXebwgqgpIfSpXtxJE45t7wnijNgIaw60kuhJ/nUfeqgifGTYVUA7LbogGYGTDcqpvMK+YfWJrYX/AoA96Z/wSVL"
    "Sjc2aYjdW8Mwny8neJExf/zBmqgcsond3vnbAtmkOzezCiPpskmIHaCUPWFZ2jEnYbkmj19Jqsfg22pwLQydgDeT1Z0e6QLpu3HXZ0gbhehOES"
    "8nyraVZFRHQkBfjWGomxBQBDFOIKl5sijldMG80mDVMO0QgLJjvKySpMDd/RW49skcbX6YmPNb+X/QGXRYv5GHd71J0gyqHBYcMHhbwwgnmdoR"
    "/AuM6O5168hzL1BNciXS99UhXWn/7Eqm0xvE1rf+hCj9jBPsQXnarIlXU2kkfUtBp7G4HfBdXS1ssGx7xjBA4sbgFvN6pXoL3No8XDbu+ITrTY"
    "OlRgIoF9Y93aY9PwEW3mJWPk3FkzgHtdZfLH80SxvGiDciRlrk/3W3z3EzTsL7T3orAHgq13Yf0nB0syLOVitruTTkJZ6ThD6btitfCc5c/6PI"
    "hHeqKLzBZG/viVLJ+0Y3PXU8EIKVkfU6Jj57LkvVWcvKzlLJrdPbtwH7tfkWhAhrQzJe09LFSOye6eUd/HS+SM33wY1GBAOvq5Q/0Q9jHRS2pm"
    "2dcPMTzkYAAAAJZ/+IEM5RImrreHnSQ/qETtmxSo0aGMKNZTvbtu3CZprDPCAfvsG/pW9JA03J8EIGHHaEEaNSXW2VACG6aw5byUezgnCX5Iqn"
    "cvmR21AcMyiuTTdlyabWsdiXHkafPPY0LTJnGX6CzaygTUGyp9Rtejc+tM/qlHMNphLcWfb/ONkETadCdsCghAlYxmcpnuI3v30PkfIngAAAAF"
    "Swf2pghLSP0fcwB1oUNbpkNY7oEBpUNShgBAkpxwUQGACUB/Y33A/s+dojRWCfkesyN4jJ3qPzEPND+LwNokjxkCiA5gegAAAAACc01KKGHF+B"
    "drt6MJ2XeE5IqT/KFfwk8Gl11VS0QPwxi1ZY3hw5i1sAZdI345F4yFshTK1+SgUWizhxhsVVO1JjEIPoDtWM9/tGjZUfS/RxLK5HtVzs7wE3l0"
    "d7oFz0FBK9GIQi1fAEyDipSJKI2933qSiO0Ug0cUcy+ooN+5+QXJFm7SscQCT837aeRHWFl8xX/kk+t54HwWnB/771/wPgoj4CDaBlsdpPK/+m"
    "w1LA8fx74A2sLxqngTZpruNEU4/po1ltlvEk9NRWTwt1f/po2gywL85lVRlMYQrotsoihZTg0zIgUYfHey4KJAx/2DpQYNl/rgXtuQEmBi30Lv"
    "/tTYC7a8gcdAr4IqsiGUKOf5mJcSf7P++18xHsQ80Ym+7Vc0+LDiE2QYiGtsIHwWm+k8qXFZkIw1RVok2O18lqW+GjClivWIwvUIA81tvsL8ms"
    "+iz0p7RLcAa1OJrj/PULAQ6nK25Dd5GCd1FIMA7pJzdY6eTkWbxRjGRczQZUBmOacG5gG7bTtM4F/ARe6UoPV+ZTznCcWo6BhDMzDwphg0redL"
    "ks83dPTF6BhKg2fID2z0AckEtI2dsh7HWGQxzn0ybndcBtSm3fAdCMInyqu6TK9zEfePpc5u9yGxdZy+D9jH3H3ugdK4hbZRFCynBpmRAow9kO"
    "QeMe08UVszT9HHyegHHwlBFYkIkfydMweBrGZ2Djcn2/QexHpIO7CNbu0u6+jXSFuBmSWfoTLVPOWuZptUXfDFZmQ4o/Wkq+gkM3VExj5+Wqmt"
    "sUp8CVZFwkjpUzLokcf1vJYpvdpq6pQdm2rkD8O9J9HXP/S29B6xwwojFAAAAJt/4n/QqpA7rROEW6aX6smbwJAe3rOspda4Z2Qyo41weFVhZd"
    "B7gGkr5ZMQwj29OasUtqYOoZsHhVDIFQO4NQMLKdO0nJm0BYWY3vM1NaU5FDwY/Sz7wkFHlB0AWdSgDsOIa5DBGaqVEEg/UYXKEJXRVSyCD/av"
    "iKEyTzEre4XfZFSE9k5jf7P2BygvWfG/KyHDU7QdVrZwZFrcAAAAAARhUyuAYcVHoPuB3qBf06FUgoEAyACGAECS8NE/BgCvf8v7P1fG4i/F/w"
    "/3PdN+L8rwftv4vx/i/V/ufo8N9kfu9N5m/R/G+T5mfo85vlXvjfdD9GsXpPug+D+vT5f5/4P4YAfRukaL9v/Nkb8nxtVfk/R+P7qv1fo4J+P9"
    "OyPjfC9NqX9Hw/xem/Jsj1GLvX3EXwPq7zWGf0hTKo+Z7/wbAP8w111GD+H4P5HkfUfrwAd1/P/l8aG6vWaI/daO6d9XrX5v2Vv9ek+D6/hAAA"
    "AAAEtwH26cey+be4Yc9DerR+XQnJrzAFIGW+3fNL0eSrV26GMv8Hqsaijs379g/E6OilUv1QPgamDNo8/VNzoVE5j5w1jOV2hnN1YDMhAAABNg"
    "AP3v4Bn/6YP640yN2hJF5jVyPbMhcFyUthIAMF8Tt9Y8+3q/c2v7om5dzh6MWPRfc5xP18k20cLpUm6zKw2F5HFgt9G2bsQi3EyLVzlsqb7+Hu"
    "TnhTysYVmlSQ+gaDowlXno9Pn65id5ADxQqdWGLnx64QlN/ShIIw45W7u6OKq6/0UyhyeCSAfNDvojb36EMy2oLlXjNouIX8FVPYv1+rYiO2f1"
    "9lrU0k/bKHj5B5EB6iMTpqWNV8GYymJjz0KiT9d5URWwJaw1HLNIE9316bRz06TRabsq9wSoOw0/lcAVDHBxW05SWfGv+8/CCv0QPACPPBRHl6"
    "hodGI0Cq6KBUxZr1Aih3hBhybQFUyHtFWBiPEwu37TqriXpSRcn3mnJ47Mfswe6dLd4bbfDJc2A/qSnb1oG3joWk/GAXMYj2HnwefwhsVLoitZ"
    "vBosZ6Y5h/UGxLwxjNESJRW6iIufsjYT+X/tVkzONMMUM2FjdWNQZn1wdjDV2wXIqiX7jZHAETJWsIrW5jVddBM2eAiaiLvOJJpKAMXDWUw8PF"
    "iuJTc8DAQlXm9bDHjvpk2RaHajtrzod+Yi6bHkqRRvGcLuN5+aA19udUbDiU4XMeAC+at89eM0wBQ0J8fE7QzRTmqu+kSu1PdvrvGUfEeo1KwL"
    "tt6z1e+V+2zXe8x96VoqtLrBS4/9OSOg1ag05Jl1Gk2Y/g2APefkW/ohlXxYawI65ebPUipHYE/EqF9yqNVRChxsueUflwWuVOLig7XYuUhtwq"
    "14225tMpZ0o6dt79LXOv0qYcOLRUcD9NICljZfadFqcrNie5A15zMLTS+HauXtaccVsIHFbWUj9PRbMI59tFdvSllAZuVULd4qS+3xIiWtPnKK"
    "BlnBaaa0+eQ6TM4krPmOzXSOIGxWftVybwq1apYOVCwStzMkgCfz42u2cAD/LHJEEiUVupSkipb7gExV3GEPmTgan9JppFmwnSNnVIDUJQyab7"
    "Rq5Zq3cBHk1gIZjVeK6J6yrzjoti6Vzm4pdka+3RYIYxe43mx88tloirnLdsL4XRKYxi2+sZplBIxrJKtdoXgA32VXqgMBtSSYQkpRVCswN+Ur"
    "t5R2Bzva4x7WqqsR7xPu2D2ReR5r8Je0GLC1NE0O1+l/EyIZbqGhcSq0rePez3q9EYOG8URDGkZKK91RfrY1HR9fZdktyU5zvfHJlAkY3sq9d/"
    "rf9qBzHtkyCCbQyIf+DRApV1oGaSbJqTAyDIIAU8vC7bRiTn41YNI4JOuUVBARdMuRKUYaPVlch7o2hCLVQmY+ZEMbWJSAIg0Acx0bh5nQ9d+m"
    "uy0cpDUiojEMRlIpqcVPm1gpAKNmobLUNkzUgSKicHiUOyGVpPl0gj+K5Jf+bgWYYwjX0fsYQoe7Y4KJC2jqAOlxn/9KTwJVq4lKRLp5ho4mX9"
    "VS83Adwb3gSnYtODnb2lRUVzok55rE5aEVSzoDZb5VRsNxHsnbNJRyqH9XvRvLqQn15hAoEe7c/vHR9LLKmqWJAABd8MT1A0Mes1A3EI5ca+7K"
    "rJhmblJ/iIsXoDUXwfRFm8FJMehycBBAMpzmAUo0Ti3nDoAuPiw4SRArtHah24O+TWVqm2ABDp9hpTrNqDDnuauv9FMocnz7WGIBFv/CgW6Fgy"
    "aQeOT1NK2ZDGxBjs0+8G2MVhg97QwI9NS5yFvhwOuZrYxsj9W9Rt0Vw8WxrzdA8HevzeNNXfHr763vQCxm0mD27OFazLyD8hURGjcM77FTQ5Yi"
    "nxQe99Wl8LbZbT34Qf+zA2m6GO6G8sv5NnPIRzD8g4rYQPq4HP5lMWjfYvs+7La70BtdGxX906gKLLOh9k5fnC7LwGc1G24z9mUL95gW3Iz9iZ"
    "7llUz7zTk8dmbpma3I9ABhc+732BmLVtPd1Jfqnv04jwJES1p85RQMs4LTTWnzyH0fSJnBmidTQnP6Z/WJ3L8WeZWI1ZJkSqc96Ar8P+La5/jO"
    "JrH3taCqb7+HuR0/KAwfuW1CcHAETJXEep24bDAPdHZ56meLyPe46FPCqoYAEOn2GlOs2oMOeyPUpQj8kujS5nRiBwRLaFhxnB0HB8npDtoZQl"
    "Yfj/iZAcIC7jNLsdn3Oq3NqNdY63lLLLo63lgg/nyWxwe6CRI2qaw9nlUGsj6cVU94CpYfEH7v6Ksnv9LxeBcd3GlbMcqo1qbDmY6aIXQW5cqL"
    "proEtj3Pj/nqQNSECM7iSs+Y7Ldaqz+l8yh1CpIuufho1mEfGfPbYPwrzO5EbkddGYIVy8PA0dJxNvO9Y7Omf9iV2IrIcyN/7Cm0Z5gIgRJV+z"
    "CzXjbhIq8LGRyupVyQjwCVdv8+BsGcgSoJ78zhvFDdwQorwumAWQo1xI946x+pYYcWfDOSuhK4AX6TPYjdMMwXN1lCbtJmOT4nnG9iSXwKbJEo"
    "mpOZ5Qm8gEmb73/3mzgYZ5lhYe9/zEDqMR3cnSkmeNU5drKYeINruLI3oriGXQbZigeST/Teqo1A+mLqYyi7Z0Y9Wq4KM6Mdju/QwLZQHmJUq2"
    "10v0ZlafW2AichEp6CFrUBeDF5HvcdCnhUkzqkfCtpCLZEbdCwdoctK3j3s82Xi+CxBCSkK07l4QmFDEmTlHxMF+2MxhFvr+voIfT34Qf+y4DK"
    "b6GO8ciIAQBP6QSEErRVaXWFIxoEoF8kGefr0E9dJ7tZ8oyi8+3cwlXSQpZ7hUVqmQsyCfHRCr2xS1ipqvZzSww8p+2E1BDGCFYbvknxIYzX3H"
    "uwhSt+pU73hC+gX4znmPTaFnnW+8Rn8roSxWftVybwx7AHrscsFuh9l4gxbnbKsLP5kS9sMI28rIftXXElZ8x2dj4Hxsq+xubjdPhSZGXMgnt+"
    "7jT/+LPr9Nia0vAPVJkTq7KwcOteEuua4Kf90TcuqN8F2PGVBPzj6oNWnwlPSoXRGYkrbiP8v/9oEfoKLT30nLzNaOIkU46I9OF7s42qh/RkNB"
    "50D3pXKni39XvRXEMug2zEMhukSgpL7L3HPF5PG8Lz92QN77YL3vT7TPUO+CTmuaKaSYMOdKBymZ304WJusAZRLYb7AsLrwVZcWS4qNotzRqGD"
    "AVpeDkNaYlbXoP4gEyJfYx0hJmNykLqMUTWRP2a/ZgnlRYRXihcL4+LEI7WtnbZLC2HjKjK9N2OVDnIAR8YEazS6PcsqmfeacnjszdMzW5HqSD"
    "FuKa+Fe8PHUMIpDZ2MMqGxglFHhx/SOfxuNmv4aNZhHxnz22D8K8zuRG5HXRYzSk5CiM0izYAtto+Uxj/45jIAi61HF5VHkdNmhRbafwpHRSzv"
    "C7e2rt8kpePhPIRpzWI7i1PAP1y2tK1deS/Tei8ATIVWrnwNgzkB2F2TDPFgc1DTxk5gdeGjJQhmLrQogHCr1NhfC6JThVbwhvF24zKW0SEp6l"
    "HrNQNxCOXGvuyqyYZm5Sf4iLF6A1F8H0RgqOCnRb9jWnKggl1gyaQeO8A+7qWwkAGC+J3okXHuo6VvoYjf70u6VxqpPrjD+Hoem8zOaq4LxmyK"
    "OMIgrhrrtgMpzfGIO4JOpxU+bWCr6Aso2XlmJEGA2+LfQHU8ZVln234/TvY1qc8azv1ouPAAKZuPAZJWKwEEC7lQS/EDw2CC4zcNFRFSLLgg3T"
    "rH4aokjqZaJUqu/M9pOXtL6KsuQzwvKqPn4hEkMW0Izj9ijPEESqa7UGWjSksuLe/S1zsFmcyeeaxOJnkgyxBr+R1whyU4yc/Zj37QeKqrAm32"
    "tibZXkIth2WHXQBYLxLJETmmQZTfK0JUI/tBLbAzKsE8A/4veYWml8O1cva044rYQOK2spH6ejUti+z7strvQG10bFfsKrSxvrmxCSHa8o+AjU"
    "C59PzmMUdGOx3esH0XKJwnDKdgxPoj3ifdr6lrU2mgsXpNULTg6egc9SKXoKULP2iAvO0TVZFkNnrsyHyoFzuV+9aEYOfTTVRZBRgOogi2GYaN"
    "z6mqnax6cILVKEhAIw+RVEF8d4SUPoKeDO22AIy89h4tjXm6B4O9fm8aau+PX31vegFjNpMHt2eOXFvP16Ceuk92cnUrYxsj9W9Rtz9whZaLZC"
    "l1lKxYxCos+4wr8bUVwQJSAbYW1JKb4Ul6IVcnMoT/BDPt+M/YwTBh+R0Vir30JTBzUb2tstcOMObuAvEskROWRlnBaZ2HnWHwE4eOlPJOCIf7"
    "8+mr/3xN/uUbVf6U6jJ5RMBlrEHz6D3a7xJ3GEPzveFnnW+8RGoYCCMqeJVQqSLrn4aNZhHxnz22D8K8zuRG5HXRq4j4QPA0dJxNvO9Y7Omf9i"
    "V2IrIcyN/7Cm0Z5gIgRJV+zC0qD9877VJy33A//3tBsJ6n9pbu2IPk0QjXxszAWe6iE0+3byV2zfC+Vtv7ylohxDp3nu1bFVdf6KZQ5PBJAqdq"
    "7EdK30WZ9cXsp0MAqOdoCr7tX4Q6juFoux1N3tz5OlJM8apy7WUw8QbXcWRvRXEMug2zFA8kn+m9Tq+Spcs3+UjB7AS2GChn2gJc9ClWLeqMWj"
    "FrKBqiAUUwXqsW7nDx2NV8IHJ610LveoKtdxad90S4kvwQI6USvlwebzmWD2moCLAKvoNUwG7APG251ORDa2dkJFWLrr3dCVwAv0mexG6YZgub"
    "rKE3e4gVRxMdznI3gaI2pCok/XeVEVsCWsVaWUCL7ltmRKjnp0mi03ZV7glQdhp+wHg13bCD/2ZmLae7qS/VUduM/15MfkCF3aMMZuQH6B8EU0"
    "iknQggCb1D6Jpuc2JOmXEpyS/LPe+T+do5W5GDhmZGxmETZlrVG/c7hXbhi/nXROY7wkofHt5DD7OsSITobPAcvkMLw9uNAQ0jGaNNtuK2395S"
    "3vbkN9N7IuC2UB5iVKttdIdPCQCU76yk/pBHPJHWmfX8+FDQ96alzkLfDgYqjJV0dHQvMljev8RdNjyVIo3jOF3G8/NBi9XdYeSbPEed/QnkbH"
    "168Z74xFTWJe0GLC1NE0Q4ssqapy7WUw8QbVl0prpYfdy/3tM80EVDZBvsrA1vtJntGD2L/Q0dQNtpETljcWaopOhyqvMHjo636rjOqbjzJDQA"
    "sgdCzvMO03B+OLk2iFXtilrFTVezmlhh5T9sJqCGMEKw3fJPiQxm1mPJigb0RmDJpBYvWNGVW/wKtJZLzc2TKYOajzWZDcoAWaf2scX7r/xoAz"
    "aWzX8NGswj4z57bB+FeZ3Ijcjsppw078RiXpSWrZkTwMcU54QkF+sOL5qrpAvBeVI7wKY0IakBkSIzjRXbN/9hDe0ObOOkPltmo6VvoXQS0hPz"
    "o3QNcUnD3zCasYsqY+9loCPPppLl9zDzqFanImo5IG+CuqtP2UqYlbXoP4gDuKeOZweZtuGSQdxWd6A850/XbAZTm+MQdwSdTip82sFIBRs1DZ"
    "ahsmakCRUTg80K/mpMxkARdakLjcIjt9zHe4TyTgiH1lSCmoz1L82LvUGadBee9zaoJpQdugfOzI2iVGEIRpJ0k32RMbI4eofKVKKbSdw+BTXY"
    "phVMwXN1kWDM8kGWINfyOuEOSnGTn7Me/aDxVVYE2+1sTbdhoXlVHz8QiSGLaEZx+xRniCJWHwfNe0bzmutwWgaP05nNxnCC13LEEXMZBvzTM6"
    "MDakCA91f1DGOHR5hf71ByIQXfFJjVJ9SXIsg+1xTzURtW3qJRZLOaIerxTCAVGVon5GIZ8wb0irekqsIXa0MxYpuX+FgGDAIyB2lsKtJZLzc2"
    "SQSyRM8y6cuhVACotL4slcvoMl1L8R7RckvZtCl5EaEYIB67HLBbiD59B7td4k7jCIIVERo3DO+xU0OWIp8UHvfVpfC22W09+EH/swNpuhjuhv"
    "LL+TZzyEcw/IOK2ED6uBz+ZTFo32L7Puy2u9AbXRsV/dOoCigavXBiKfFAzlhz4YGmELOgrObB2RyKsqnkVoEx46Ot+q3KQ5xuWmn9M7gSCCcs"
    "7lveEJpFnUf0dpWnNhczA8IB+gfBFMHL7MnPTKuZpFm+eLzpfSNSiN4o3RdCRJJKrWwqawYR8IHgaOk4m3nesdnTP+xK7EVkOZG/9hTaM8wEQI"
    "kq/ZhawcgY5T2c0zFDSEvXf0Px+ppoUGU+SOV1KuSEeASrt/nwNgzkCVBPfmcN4obuE7dVroCPOTuNDQgZPKA/QPgimkV6FcnCKGzrwq5Sd7y8"
    "fQlCTX7rlv5vmxb+P+XsA4AcGHOHsBlqNfrMjCUgfA9+EH/szMW093Ul+qo7cZ/ryY/IELu0YYzcgP0D4IppFJOhBAE6PHhxtH5k5YT08gG8iV"
    "yoMz64OzY78uVR5HTZofZBACnl4d0hGV5duLN+ZainRQ8i06qPAOQce9pY4MbuwhSt+pU73hC+gX4znmPTaFnnW+8Rn8roSxWftVybwTNEYrYI"
    "FamJkLdjY5FdMTEqiVdAfWZxXRbSp02kW093Ul+qdwUAO5HTH6lhhxZDRQH2Sj0krFAkrDtQ0OjEajrE/ORjgfTz0yrmaRZsLqw7Aw5w9gMtVj"
    "uHD+y+ZQPlCMS9KSAW3hlVSxb7sTW5jLn9rR3FqeAsptwM+O3G0Soan4AmQzXeLX7P/2pSH5h+bN9+GSc/m3XdxEpNp1oAe5pKpN1sF7UJZWsM"
    "Ss7X7EMuMqwnAAAAAAdvzwG9/uMAb9qUpSlJQnWhS0emS0TugQGlSz6GAECSnIBPwYARQH7bNevgQRCayTW7rXrvA+T3NaX8Pfd67pd4/b5S8p"
    "fq/LEmi3X7fzKvadOqnPdex6X5R3rv/9AQTiwcT89uzcljTikAAAAAAFlxRjfGiZLsStaBqKd+rREJQ3meWR8pEZ9cFoJFQmBdfH+6blg7Ln9N"
    "eLPG/xMNxW2IgmlB+QpAkjp0NqHJcjvRWriQBhRu0SMBCQh3a7kNPX45F19BIKG7AAAACn94guCi6PaMNp1QQpgTMCN4Edou3A39A8X6fMm35A"
    "7v8MVkJ9sJz+Dxx99vx0wEjvQFitTSH8Hibq1uX/mRgdEO26df9f51LsNr9o0HDQYrHYr6nzb2KLXz9kznpGPp8shqzNFW/s0FFeEcgRUCXnpL"
    "sKIDh/TfV1efZXTrKLpxNzV3LpIEwkTPiAvZL6z0qE5w2XzumK53PxJEQWIDfRpbKyDOzyrrqlAVG2mEyZKUfXA4DKqa90WF4JGj/m9L8l8Iwu"
    "2FxRS7WX4vLJPk5vICt5pT9Nnnb8xzjUgwaHQHl1FNB8d6Ej3qGCPdmUpM4UOw1AlxbtNVsmeg8psYbLT0OVpfXWSFlIFJSDnYGXKgNnq7aG1Z"
    "IaYBxsBbTdjpCY/SXjks+ljZmwGsg+arHzTZH+ZuK2Vxx/EAKNObivwN3CShWsoPbDoljvQJy3geXGWFGx802R/mfxZSz+J1n27UAGeXvaF1qO"
    "CzK6qf3QlyHMJiH8d6Ej3qFyfn5dWvNLvohnm41z2dd34YENoj7sN7e8rfUUcK9KUgUu1mCy2hnQfNkBFt27mapxEGfQV2w84orG2FnYc7JBtY"
    "IUHQYz1Mpe8M+WYPUDB9I18QTvh4ksYVm1kK+xhiWP8QFzL9/ljXtME8AFDqduXH7foK2KWYJNiJR0uSz0EBbt/gk09LLA9o16EYMm6/5Odr14"
    "knnn3UoU1TNJW0QQAeic3mLZcUyZKC+y2xq01RAVFAaZGeWsfBStVnxVvtnA1yJIkSx3oE7D8fk8Bm2cfk8BmxttiDeJteHsq/ae7LFnGqHbbU"
    "2ZmUoi5TAWLTEUSt0Ir4InXv9c0BEm5f+tgVdlvz0+WQ27Qu9Cuq6+F7FJRPWrxfZn3icky8dXyLvPwhs0PzFR+iO6MLNaXC/kALyczV3073jl"
    "FIWaApI+fCmy7o2wWnttmlMD+h42GgcUkLccCywPaNehGDAA6ORJZYyLov5Tvd42BRSjv3Gen9uVqYCxaYiiO7aDGepoFYjSCvhJvQS8xi/+IG"
    "4QrChG49NXRP2nuxwLLA9o16EYOAzrSY0qcqWOB3rLFmryOLa9imSfDurW5f+ZGB0Q7bp1/1/nUuw2v2jQcNBisdivqfNvXpy3l6nBg3mehBrr"
    "xH8NKmaDGepoEkfy1l3oAbXzriq8neVUCWuebSLWuLVTXDk9cwG4uyos/k78/Lq15pd9EM5E1Bz/htyd1oN5fJ+jNmfIHUWQZ2a+z4vPzi8556"
    "m2bjWohjl1sXtINBc1KUFQi3InRV7vdy+R0/ZmsRHZn9iO9A6AGKjbTCZMlEEm3n2qMoju05KER05GxdcxGC8vLDDz9crx7mp8FRJVZu73+uaA"
    "iPElljIui/lO92xkPgpnQ+z/KRC1j3SzqjE/yq0N7Bae8qj3YLl4LKJAnhOfRiup5C5FEomBsBcy/f5Y16UAq6DGepoC5onCxV/xjd47fK8c1S"
    "ZJH8tZd6AG185QjoTiSpuDMbBKA4kCZFzuiIELJ3OcZ2iuIwoRuPTVxMb2Nz9/88l79K5qkvT3nDSNwC9Fp+Wse6WdUiUaT3+uaAiu6DGeplL3"
    "hnyzB6gYPpGviCd8PEljCs2shX2MMSx/iAuZfv8sa9pgngAodTty4/b9BY27tDrUE2vD1zMzu6IkbKv6WU5tbxs5uXPSfo9JHgLGVZSQQ8OzrM"
    "OE6UoyDTZURJ+0wW5uK5HEXQNKCrlFYAtvlltQ7KiPzPcPUqtUd7K3V0PvE2VPaTKUqmi8urXml30QzY1aJY70Cdh+PyeAzbOPyeAzY22xBvE2"
    "vD2VftPdlizjVDtrZP+G3J3Wg3lpRggh19UlRwtRtacH65Xj3NT4KipTV8vgZ2vfAQTEMlmZau1cSpJ1/LIbdoXehXVdfC9ikozIHNs5BdqxyR"
    "Jb++TrlWfF5+cXnPJmp0t59qjKI7tOSwi9QhQrnc/EkREn3J+2lKm2snruhG95ZJ8nN5AVuxn1qXYbX7RoI8W50s8raod2y53RECFk7nYl2tOF"
    "XnGfQru1hIxnYvDKBX1chvr+p59KR0LigQYIIdfVJVhhzbhHiOZ8jbBae3O0LxJifiF3aSq8Avs5wBVT+6F5UiUaT3+uaAiIc9JZp1Km2snruh"
    "LwH4mYZ7CS0Lv9Up2iO+csp0mA/JWppD+DxN1Z+0REooay/qQd3OnmrBdNUr29reNBjvuKdTK/qefLC0ruKKXay/F5ZJ8nN5AVvNKfps87fmOc"
    "akGDQ6A8uopoPjvQke9QwR7sylJnCh2GoEuLdpqtkz0HlNjDZaehytL66yQspApKQc7Ay5UBs9XbQ2rJDTB3lrzklbVDuidodagm14evfE+XFn"
    "zCKEvB3hPztUun3c9KM4p4NgLabsdITH6S8cln0sbM2A1kHzVY+abI/zNxWyuOP4gBRpzcV+Bu4SUK1lCQcuKKXay55HuzcVyOIugaUFXbgeWt"
    "bkn5BrUhvyqDr/r/OpdhtftGggvg4u2Uxi7nhuc4ztFcRhQjcemriY3sbn7/55L36VzVJenvOGkbgHS1Gckraod18ln0sbM2A5b2I5nyNsFp7Y"
    "u71khpZZfZzgCqn90IYSJY70BmsHtcSpJ1/LIkti8MoZleLwIXsUlLo92hdN73jlFIWaAvLm3CPEcz5G2C09tTML1Szytqh3fhtoXq+ZmgVeTw"
    "AUOp25cft+iEB5dp0YVfKJ8C+k/TZ52/Mc41IMGh0B5dfJZ9LGzNgNk7tO+u6AdcCUaKcu7VS4+YEFM6H2f5Z8ts3EDiLB4KfBQXcJVeFitbzS"
    "M1eD09gVd1E/kBCj0cxpMAK8vSIhfzVt7gRw9T7dGjiYeKZCzUuN3LiCZ5UrapnqKVqs+Kt9s4GuQ4jHTkbF1zEYL7Rggh19UlRyRyyfdgsP64"
    "mym/n9QlTTfV1efZXTrKn3EDiLB4KfBQXbbjXPZ13fhgQ2hYK9v3R7lurxciu+kB0Wsu9ADa+cYJlkNOyQbWCJoRLHegTsDMQ/jvQke9SvE4X/"
    "pPH6dF+ULoFsw8u03kI6UoyDTZUVFAzbMuivXLGZMsYQ3QtcDFRtphMmSi2icKQd7oiRvcE7yqgS1zzaRa0ltBZMi9IEiS+lrYhmQiUUNZf1IO"
    "7nT2ciiTmGBrSmdE24/w/EzDPYSWhd/qlO0R3zllOkwH5K1NIfweJurNGTqLApO7r7yU84iQhQrnc/EkROZOgxnqaBJH8tZd6AG1864qvJ3lVA"
    "lrnm0i1ri1U1w5PXMBuLsqLP5O/Py6teaXfRDOAJbZq6mFzEaGOh7Azu0yuDXJuBk/mJghba9imSfDurTHGT7+kQwqW2jx61LsNr9o0GZ/tKGG"
    "/lDZuQfNVj5psj/M3FbK44/iAFGmr4SGty+UCAPLtPPhTZd0bYLT6CCTdX9vE6/z0qE5w35HQuKNc9nXd+GBDaFspK29ELLZ91hB6GJY/FBV49"
    "mwFPPPupQpxGDFY7KaVYl7O36dE/aapO7QLFpiKI50FaLD6n6C5UrapiOKVqs+Kt9s4GuRGgFE3bLWYelPQNbLwNTMAH7s8IxS3aHXZdNvzlC0"
    "jjkvlE+BX7aHDX0tdb5BLEAAAAAAVuYXaMAG7CvxuA+4HfoGGZoVcCgQDpAIYAQJKcOFEBgCGAf8ufh/9j6n8/xPCeE7D8PpH+98bcvhvjfC+H"
    "iLwWh7ensfEv3vzPpYo+6xdE7fW7vY6auL6tZ3TvF/K9+L/c+H+Pkn4/hdp4J6L7hvt75WRsSRvfmfP3pS+5aIOGUI0bb1mZ2PTvcWqZn/AOlH"
    "8AwEUdIpK5mjYwAHfKVdzuTO6ryzR0MAAAAAAOdn1OJfm1vJcgZYdzHiwAAA3Rd3rFuwcqijhDrJZOV0nNJnZGaqVEHfTJkRQyEMpJrwfJky0a"
    "jZtuC3xxdrV6YLic0tvwt9h0rHbBdWtPBdajSmkEKauhbra8gQS61XMcBiIJ9LFkLQ7ugZdnpABggXyRC/DvaczVOvj+JSOXkJgoue5URijQnd"
    "OcJQBwyajzn1d0tzHRyx2MKLrHGzAovsZ2UsiL/GHT+zHYdOdpM8ropkcdiEg+eSuK3mDqdeMDJsuTCfPexSUh9+eV8gWUFymzBc+KUToJlUOB"
    "8fqouzEz8h+9GFu8GEx8kJMWZ9jgAv2XAeUec+rueSnX/cLjx3p1AKi2k6i0avPwnxswvfRA7jBQUD1iREimqi+m8rL7VhJjTbeTSWWvjshjiT"
    "EWnMoHt40LLUlufGSELgVZUGubXQYm7cfBBaqq5AfaRaWVRnyk6LlzwmuFr/rnP87g30ybvpL4g2LbyLlpiPIxTYmOVI1oWdjh2web1AGUSXdZ"
    "Jjx/v8vfIdyGvsretv8sxMbOM7KNXFgIqiw4EKTfHlaQTi1niwGzjlBT/C1ZTttFBlPNex2juV5WR7URuzfO1AFVhUm8adRfvO+n64tmFboWj7"
    "zx8j37OMv2EU/0d0mGyhOS6Ji4DIBbbvpTG9MXoLFWvER6xfcCTwl+3xyqBgwrv1hSq1nxD0YxRsWLH3iNjwuk/G8eySRijKafj8p9ahNea3ss"
    "gSqhAMCj04BOW9PBoWJWmg8wVOtA6oZm5bCT7DbhGrTtcYOAfSGM7lKRRG+1YYBsL7y2DdGmsw5pMSqNdQHmxNTg8rzqfue/n4Yj/KXkj3b7pb"
    "/WWf3Qkj4HzprGlac1dXI6kPSwClaiApE6HkdENLsdLbHCYH5IMEQaUP8mrPLfWDjbz5qQWJOqg1DpB9eNCxF1yhun1cSt1c14fuSVbOhGBsWY"
    "3UWlv3TLpuWg797gShC661w4zHlWpO0JoOGDwx9cTklFEeaPpb1YYBwkhhahcPuGQxqH0VwO/kB7tei+G5AiPtWzgJHgOrsABn5VfjAKOYTlOi"
    "5NGE2PaV9SB53wJs3c8sMc5a5emJc/NNeMoybL3BNrDaoYCuxtUQsiCsPd6l01d/4st0IC/4oltD0ys6LjJ3n7iCBsXHYVapOfpux1K8uttgqU"
    "44uCRrzAIp6zexByMnFBuzI8ZT96p/9sq8LgBj2c999ov42E1xgBhFwdLbQ8AUW8BrwTH9j8R+ZzvVhgJt0KlF4f4atJirp9owgIjv0yvrRg1U"
    "lZy952Jc9BQVMnQoGvlNmC58UonQTKocD4/VRdmJn5D96MLd4MJj5ISahr88r5Asi/UhFrZYFHCSRijKYbqo5CQoT03EAuzcwXctxhzXsxzZY+"
    "Uu4GklHXfffGyE4xsvIFYs0rOjjsOYOjjiSduY5Z4QLNkbSdOC3c1uEn5clwWwG6Le+9e+JYw390Ty2rPNpbK0ultOZAC+CZ9M2zogdsIDTgE9"
    "hq5wlAGsDpVaraY54ir8pwuWnKu7Vt4eDyFoF735Kq9cvASI30zVIHUGVD7VSMMAWuUi9aNMwy4e3ALaQxVWAaAcWVJR3+9PkIAffry7q+OXGo"
    "ZKvl0UwksmiGmPpgab1Ud3GK8vXBP4XBIUCQdzXv/xonPOIr7xr+FGbElqlpX0Ygs0k/3DkYKjbaLTOxLFCxSfrjZMiEvj44ZFZ03igMelz29K"
    "xQQZg8iIPzG4t8iUDpbaHgB1g2JacLZr2CoSZ5XcLxroiOHClePZXc0qYvZTO3fIscXGe+456MjOzPDmkzyivThW9ZUGubXQYm7cfBBaqq5Afa"
    "RaWVRnyk6LlzwmuBGSUo0ppBCj8bEmPUSraggAePHhbkdTjsbI8WBEAyiS7rJMeP9/l75DuQ19lb1t/lmJZ+Q7n2ioObXf5uWAGyQqAREFS1h4"
    "o5vi/QmTKu1aOVDQUI63B/duG1B7HvldYrRBFYlE1epTGeZbYc+J7cuOyPkmEoDTas1CSWL8+JjJVg6OBeq6M4Y26Srifyl80Ms7+FDi6UbJO7"
    "swXpyArqlj+b4QtF0nt6DwUc27X+K+w0VoAjqKVggo6XDXjpm9kcVGS4CyLQbTP01CPAAfO0it/WpKGMsKU6mQTqIvj42IvwMTKxQQYzSxmfTT"
    "JoGF+SRM3WZ3C2xkAaxDU2dq9ZEGxo48EdCXI6lBknwfeatJirp9owgIhSwj0+AgVq+doxwMAKjeC8oAYvsrcwAcpOS5tkv2+eTJFgvnvvpFfY"
    "vzZLFxf2EZJyP3Z1GP0ZNqlB8L6Gf+oI2fOXQzNzsoTm2kjMDeyg+HVNwDX94DPpQUp7//HoI4FMeL7Lbr7ewfhA9IbulG/fjQPcIXASz7Bw/t"
    "qdyXybcw8Xg8jRgrPTQB6QLJsg+Ao0C3NEyCCIzKj1OBvPw1i2T7oXlYMGtgblmoi7O9ye7he6qZuai9fFvFqsrVUqDm14GPQlPMa2Jz/FuoqF"
    "Qnav5t5CRI/aO/8ZxejO5PuUOOYB2pHyVZ30/556AJ+V2uLaoJ/KMTgASzOdecEd0gu/fvx3EdCFmCh3zRWJ5iTOyhNh+dUAWwCc+BOzuTkP9S"
    "yFiVpoPMFTrQOqGZuWwk+w24Rq07XGDgH0hjO5SkaNQRtKDJBMyJylhTaw0gXZS2f20zmYxQgF5dwZI/ccnpwthzYUpHAj0269HF9kcuS4D8tI"
    "fRNnvRi3j/mZ9t7bEeLX7o4COhGCmrKb3dxHef+x7LrRgU1hF0jJPWY+R35uvyyjzLdIPrqXvBaXiis1R9VO5K02jxQiDDyxAI2EdbzPhqPSE0"
    "r6zyKbSlJbdNyhzL6W0k83a5gnUj9yNdAi1O8qkl5tfMDP354BRk18xx1rp7bOlc2aQXQk9Zj5HxTzGtic/zQmvthBqr4C1hdhKXAvFGXAU5E1"
    "0m+wzwpmA2n4TMy0o4UvBZ24bUHseEXwShZzj3PUungT+w9vSuExp7KORKADZIVAIgBIKv6rfNuHQ8OwMcqRrZ1DzNwV+JCtxrM+YMpW2bex5o"
    "xz5x5z6DXb+tTpDglDCllahHX+ROU6Lk0YTY+3uWVbCqUsBfpEX11cZ60sn+nQ5yFzrWRy5LgP0zCsq0vOrvcShjukn6CxbkC0nVsTupdAbtao"
    "dDIe6TC8tQMn5BknTazl4zabhxshOMbLyBZ43VsMHDcafi9t3rrqObSgUBlwaFFreWdd+5pcgsX83fTghaP7LVsHp2Y0o65pJoiBTSS3VhgR+6"
    "kp1shYJ/KEPdzqjoC86To4OQ1xdQjZu1qxV7tz+chXC8vNs1EygZcg9gk2rS7DuVX9S8dvqwCQvthSL+/aGAYUlp4iQvlyXBbAXn6ALpa7VMc3"
    "90Ty2kjxstlaXS2nMgBfBM+mbZ0QWY6CEUfR7Ivtd4BSrXq9PTvsxbTHPEVk6e4eJB5tX1pIpjpJsoObxQUjGvnYL4acuXQ5j7OrFKZ0aMqPgS"
    "YKtPppk6ZVw3LDhqdlsSGh7GaDtiSJ+UR6F8DNsugHt40LLUlu8etYlHi88BzrE+EG2rygBi8JW5gA4dcb1+QaPCaZNH5JYpFvHFFVG3Xo4L6/"
    "6AywZNBCoBGBj/sH9MU9B3MbNBRU5anJT7/7HCMZtaV/JJltiOG7kle8TxqtmRLHmFY9vPj+IE/NkBH9puB013+lyCuiOs1zp25q/gTMSlep4E"
    "uWBb6rtAC03NRevikB92j5pxjoFlAeMZl94TjiDR73hji4JCgSDua9/+PpnR4ZJItgQbTNzQPcIXAKlucd0bWKwjCwOxcLqpknrMfI1129qziN"
    "eLh5u/vy97FKn/2QAL0P/n1CyWCZRafEPIfVQxNwtOFb9PQrlh8rcKJNP9uBuBoPfyi7OWZlsucBaVtOgu1XWvagHC52y4jjm2GZZ5QgrfKTou"
    "XPCa4Wv+uc/zuDfTJu+kviDYtvIuWmI8jFNiY5UjWhZ2OHbAoBTZa/9btWO5XR0GWfPt933xOv8icp0XJowmxnK7bRQZTzXsdo7leVke1Ebs3z"
    "tQBVYVJvGnUX7zvp+uLZhYr6DLH+s5cCNnUedBhSot8C49MjiiGbjh8dJC0HRoqgI5yLbEj0k2XIluwUocXdhd/RDD6FrJ875OlBZFKfy125GF"
    "XNh7+Z3ddx/2NtyIiKg5teAUAo6pAPm/bCaRjAjJpIhPhsGvUXqJzd+6KggXwLgQ/AIjLiKnUFn5jYeq4/776/7QggywafoSiT9GAA146ZvZHF"
    "RkxLcIHpDd0o378aB7hC4CWfYOH9tTuS+TbmHi8HkaMFZ6aAPSBZNkI6BeeVr2mwbCb2NYIb3d2TnEC3hIR55WAOCH7IpGfhDhUHQTKocF9guL"
    "0xZdkOwYSclzbJft89pjVSESRdSHfKymI6d1G/li70/Xh6zPyxs28wyiR82qmcrbspalw6s/NDfdc00INaELpuS29nwOkonX/fKBkXWQvV/LQD"
    "5Z3MH9L9iHCeEYkjlsrE8tIEDHynCxwn91PqHdK0PWFYz96Ui6uqfgjCCoHD/ks2RR+hEsZPgFG7XbW3iCTWLcHRwL1XVMV1nvY5NdwMOw2vWQ"
    "Qi99wVGhoAF6G4gVAzp6gwA+DYB34sgEkUVyw+Vuv/Js/MJsICF8fbuciw7cOJVY9KUcmuCU7dZXIzLEq9x//tjNF4EyHsTLSNKnERcLTnByG8"
    "bEiMBlY5ptYYefPrvxfmgGhEe9L/ZRYvz4mMX8AGyQqAR3uQAAAIe388/ASPdStmXykKlHlnrcA6/GrxPuAhthcFWt7tChYLahWIQUZ8Iyq0Ql"
    "RzIVhuziBseQhSvTZy4IHO7IXipgzDDfWrsykpcXdVASgUbI4xRsedO8tM4oZaHvFoxybPBIDMpu8MKuKFAcSRPMICI8/ncCjlgi+SpU6iFNvr"
    "17yAegdNjXEiqldgugc/2nJun+CwwC3Dq+zjoQAUScCXZ2SVMT0QiZYmElW3pgIWGr2U/oJgTWl1GjIBHHevuxGGVg3rdsI/us7E9lKI3c5+V/"
    "pSi/3OQldEcJ8Zog9fzNKsWwHRUYSfrI/tLeX7FEdzHF8/nY0xZbM4gW8I5sX7FnkIm5OqS/jNlth0GGEE83aXFQlMA+JXj5ta0WZ/1pkVb9pQ"
    "IGJLBAsQFtIYqrANAOLKko7/enyEAPv15d1fHLjUMlXy6KYSWTRDTH0wNN6qO7jFeXrgn8LgkKBIO5r3/4+mdHhkki2BBtWPTt1Wc00yK/zO41"
    "+vFBl2fAAKAJtS0+Auwji9xeHcO40kuPlLh1Z+0vxJx+3YWkAwtSHfNrYBFEJ0XhP87g30ybvpL4g2LbzKlOgu1XWvagHC52y4jjm2GZZ5Qgrf"
    "KTouXPCa4EZJSjSmkEKPxsSY9RKtqCAB7HwVnkBxJrGRYVudN2+tPd4Dio8895fZaGmYMnORTb4FAEfq9FxacGls4ygvPgyiS7rJMeP9/l75Du"
    "Q19lb1t/lmJZ+5IsntdWUlUO+xyZbUqPs5lu8d5B7D5N9wiNWaL9B9PSv454px7jClKYIkDVpS8jQa9jVrKA8YzL62WC3aOi5ipST3Qdtowk1Q"
    "juxpo+67a28QFtNHXiw+CAArx43G6P9ADkcZ7Y58V/lpEHH58Sztw2oPZJWNCwX86rWUTV6lMbZfvOo9DmgDsdqY0fecABudXENbrNIO83qeB/"
    "6YQa8vzRAt711qfdSt/qNXfj86aKC8aar84hzCNT9BMnknxc4k7lSbxp1F+876fri2YFFj5pfyoZA9elKRdxsweTs5lkY/Gll9waB8YGnwj59R"
    "dU/GY8wTiaZNwU2LxRmmjeQcI8312DjN364ZKW7bSRmBvZQfDqm4Br+8Bn0oKU9//j0EQP6uX33MllKRoIOk38mnQiphUNRwe7qKHEPy3fEyGF"
    "vff2KPkS+CIJXfQkg+DW4LvZFyYzBwIk4CDqmZgxXKA+wtuQHpCm14EOKIyRPTXg6qPN7TfUzQJvY1ghvd3ZOcQLeEhHnlYA4KpwWdbBG/KRYa"
    "Q0thYmAn8w/88Ao3a7a28QSaxbg6OBeq6pius97HJruBi6exfkfKoGJmcDStneiFAM42hwv2KOlkjlCAVOA9O5Y8cA07DRCtaHj6SSnomQFO6u"
    "VtwKHQseZAW+3tu5D6vdyW3s+B0lE6/75QMGvTDNx7njBVPRKIVOh+Udl7w3cryslG/LIllDfmd5Xe1vT87NezHNlj5S7gaSUdQhL4V15kgo1X"
    "shSsK1jZh/Vu8CJgodj5weJMQmGF+JEnUKBhq57S7Hh+jTxHUKu8p0nBDJW3EWT+9ZHD25KSh9g9T9UjY+gvHZHca1pGfKxtZCOlTIi+BIMXzb"
    "CfyaSFq9iZaRpU4iLhac4OQ3jYkRgMrHNNrDDz59d+L80A0Ij3pe1w8E8x+7QAPSZ8ujYSrrk0dxfsbddNVDgKevY1c3RyMoL62gxstIQ34bFQ"
    "zhq121t4gZWppFgDdM8X1lf0L4tA3qUASHdVYjsgfUHF7gyJLQjvkLCzU/HIoHBf2EZJrepdNXf+LLdCAv+KJbQ9MrODEBPd9ZkoiPpGS6l86M"
    "OryK0PW8Op1xOWZMas0UUwfgg60Ejpia6iAZ7UiFklNP9DDtt7ml1HcseOAU8U+KswNR8b4Id7j8+zCbvewJDTQkn0VDe9wdT15DbySZnAxHAS"
    "gISBR4yn71T/7ZV4XADHs5777SZMg08/KuitP2RF8CQYuTCmPYVaQL3XgwaZ6wSKigipItjuDo8FmOghFH0eyL7XeAUobVenqOKVAnAQdU2LN9"
    "4a/uGD/V7SUv8zGR0WYOVri45PQFGLauU0z+XMCqBKyFiNAiKqs6TdFYvBDlW3ieNW5kgBXbCHMo1RbKvU5YHw2rxc+YVenG004msXYqkqO7jF"
    "eXrgn8LgkKBIO5r3/40TnnEV941/CjPliIdwouPiLgDHcAiap4fskCYG9iPEvU2WWvTGjQlLFYS2526YSORCJPAE4f21O3wkGMrG1kI/6kTFso"
    "8YZ9X37FyYZVuFpzg5DetI1PHfzDYulq9SmM8y2w58T25cdkfJMJQGm1W5TQPcIXAKlucd0bWKwjCwOxcIOufSRmdPJCPPHxipRfXNp7Tb+FN0"
    "U7vABUyr3FyEFI56hOb1PT128rhaIcjl/FySwQLEBlme2J5Rx77k7C//tH7tkOb3RPLaaz4+xsO20YSaoR3Y0Llga+bS2Vpc7RyLXDpkRgShS1"
    "5ZjRXDECMkNCDqv3PBKlLRGxob/kIMx87BPNfvuH+ydWlJeNht+1GKMacUikwJnPGWb2RTktkDM61V2FiYCfzUPngFI57j3Qj1t4Bm4i9la8ui"
    "/zHnBzWwhn13sX5HyqBiZnA0rZ3ohQDONocL9ijpZI5QgFTgPTuWPHANOw0QrWh4z5Nx5w2iuElTTD07W1M38fz4JQs5x7nqXTwJ/Ye3pXCY09"
    "lHDGZLC3f+uT1QDlY4c1BW/yk+t95thP5NII5VQg6r8AAklbcGsFEOR7ruP+xt101UOAp69jVzdHIygvraDGy0hDfhsVDSZPR+0aqLk8gLblmV"
    "og+Zmf7VUwFrC7CUuBeKMuApyJrpN9hnhTMBlT8DzRzml1HcseOAU8U+KswNR8b4Id7j8+zCbvewJDTQkoHyKb/odouUJuo/BHWhSo2mSorugQ"
    "GlSoSGAECSnGBRAYALgH/hyKDaervrpBpSAHvTdLxaU+Ggr/r3Xt+K/DPqNOtqKBd0fznBwHB7oOHYAAAAAAAGdNsCz5dwAAAE72hiojYcIsTB"
    "mQadR9GlNyzXIVYbJCYYRo0VUcb+GOU3HCjyq1Yd9RNJIvJGYObFbFskDykEG8Azw6GthrEPnEy0z4DGxtUxPobIvYouCYfAXBtF0YmwbwrA3O"
    "YQmDaGpx4zRmBMfyKR9ENy58VetvWUdJpIFoDLqpc8kK4qhe9fqyFC1etZ1pPOYr0R1lvLBv1EY1Rk0/NLOU3Hw4TrvdfpVxfeuCsOhecCRJ2+"
    "TARb5yRedl2bpp1RxuiyRfhuj7yXly88UglrB1wNF4qEp7hx11aS8Ho4EH2zj5HlHX2ieQCM0X6smt3sls+8W0aeZpYGnvhxmEVp/Ir8NrGV8j"
    "ByQMRdFbKrmrcjKwvwjzX7k4SAMF2nChbqkEDAo+cdx6QQbwDPDo231QJr1gxQxVX6ICQN+7ZCxe8lff2d4F5GIKaH6oZVnlg5cDPf81LzutXA"
    "x91G3pfIvq9T9cH6GuYY9XC93K4iTtkhMMI0ENmYfIuliv4s6NWItUGmrUTrMY8xr6loAWfJW5OG/TJQI+lonMp5VNUQmLVFmaqgH1CikjTHDs"
    "OAbrM9S9Q8VxFOskAt3dycJAGC7VyLufsHmyCA8nRNI2/5zt6Xu9laJo+CCTotGU6H2kSOlhbIAouc25gGFWJ3GV0WEaDZegUr7lzXkx28gdq2"
    "GTw+SqZWYRpwK3l5XOO5CrDciPDpb393tNVbYWd6zCR10XOeFaXfWYmw8CQlESdvkwByyhFGV/7rOpAUUbqgzQUkDV3FnefKHJOFfCsgXbqi5W"
    "1CHXCh4jb/nO3pe72S2hBBVkVWg12cq62lbMYuGCmCxsKa3i+9cFYdC+iKZmyAtKWFv5mKO83pBusz1L1Y+bt/lAOdjlNxwo8qtHjGr1tizA0m"
    "+gkaGrPMXa8mSrOoIw7cBb74hXwrIFGxzJR96RoWL88kX4bo+7EriKdZICh3qEluqgG2JAPFQvxkYqRyKdUcbxg3mi6LLA7pt20t5NJAtAZdVF"
    "tXSUWwWHYB7zJ1gklbrnAXXmQFwbRdGJsG8KwNzmEJg2hraLV0/mds53k0/NeHU7AWgYOMa+paAFnyVC6rtuFxgyJuSEStRnHcbRCF5hRXeyFm"
    "7vgW++IV8KyBZJZrkKqL6KE4G/315agDtDAHLKEUZX/us6kAxRdVegTomjR86XazMIgVbiMnbM3KspieNQwYnxKYOcuUtwYHxyLutKfTYUZssU"
    "m7a+paAFnyWR95Sk+9Ymr3yBQw7zc7obp4n1S0MpZQijK/9vvoKsTgfIzEsSG7uThIAwXacKFuqQQDy/RpTQBiGJiuS1RMqO43LV62PjvNWNJy"
    "tuj4IJOi0ZTofewryszZinZ280XWm+o1YExutqVQupzmK9EdZKYzAmP5FI+iGfuGmkE5EpptS5qaMqCf5AQ6CmuMCQS1gyoTteuHSRipHGdcK6"
    "0p9NhRmyvRmi/Vk1u9iGgq20KrRKqCbVgaSztRX4bXVki/DdH3YrQNWia7z5j9WRURjVGTT8+PLmM64+oQ66qAbX53CjfhwgU6b5xhNQbbtkmN"
    "0xJ6s7kwPlaDyfUrS+3qbaqYk/3MeheSLpuol1D9G72QpyAW7u5OEgDBdpmTQ3sob1F8IdSBXDRZIvw3R93BGlQktwloggtNvpXe6+jnHchVhu"
    "RHh0t7+729xec63p00Ssa3AAAABUYAGlpgBMPbZ8tX9ZP/5ECxGSGl31mJsPAjgFwbRdGJsG8KwNzmEJg2hqceM0ZgTH8ikfRDcufFXrb1lHSa"
    "SBaAy6qXPJCuKoXvX8SwpavWs60nnMV6I6y3lg36iMaoyafmlnKbj4cJ13uv0q4vvXBWHQvOBIk7fJgIt85IvOy7N006o43RZIvw3R95Ly5eeK"
    "QS1g64Gi8VCU9w466tLGqjVvS1etj47zVjScrbo+CCTotGU6H3sK8rM2Yp2dvNF1pvqNWBMaWs4LKQ8bm5jkdvG7+Z2zneTT8zbTr8B/TkwTZe"
    "MjcUQyfC/yXVpP1TiSNhRmyxSbtr6loAWfJZH3lKT71iavfIFDDvNzuhunifVRzRWnHEQVwpOOL4SJ3NDmlPK8XVGqSzTTta3BgWcBQGUiTtkh"
    "MMI0ENmYfIuliv4s6NWItUGmrUTrMY8xr6loAWfJW5OG/TJQI+lonMp5VNUQmLVFmaqgH1CikjTHDsOAbrM9S9QnbQU2XBUQJXjRqks008FPHD"
    "CPymF9aNFVHDvxlRyLKo1FSDTKuV4sBKIoTPGTbpezRw2+bPprbuY02XyXIXIFTb0D1iipjhVHuO1bDJ4fJVMrMI058iiTt8mXgXLAhVHDvxlR"
    "yLKo7xvqJsC/rJ//IgWI7nVHG+e8gdrvYGXIm62cKque5YdLPDpUvoaXmmc8xeBYEglrBeGKhfjIxUjjWOM4+R5R19ojG6zxwwgixraPqjytxZ"
    "4bcv3U8HTjIfjy5aMwJj+RSPohwEfsHmyCA8ElD4lQX6smt3sltCCCrIqtBrs5V1tK2YxcMFMFjYU1vF964Kw6F7AWCqGVZ5YOXAz15iG5Vf1T"
    "5zE63zRgvYiwSQPQg5IGIuiYdBTZcFRuXXVXoaKqON/DHKbjhR5VasO+omkkXkjMHNiti2SB5SCDeAZ4dDxVeAuPfC221e+QAfWfDMTYeBHALg"
    "2i6MTYN4VgbnMITBtDW0Wrp/M7ZzvJp+a8Op2AtAwcY19S0ALPkqF1XbcLjBkTh++GTOUdTgnShYWgq+eTctD6GlFv6p85ipkSdvkwEW+ckXnZ"
    "dm6adUcboskX4bo+8l5cvPFIJawdcDReKhKe4cddWj62WxGw+2D4EZp4zhAvBQX6smt3sls+8W0aeZpYGnvhxmEVp/Ir8Nq6BjFjW0fVHk0jER"
    "MJ4OnGQ82uF1Jwr4VkCh/YC0DBcFCfFvHpYZ0o1vlI2m9Tr0KgUnCIQYynLsc+IMJRvfPFO1+NGktm+GwEQ1xCkpsONhQTt8nQ4byAGcFlIeNz"
    "cxyO3jd/M7ZzvJp+Ztp1+A/pyYJsvGRuKIZPhgb1ADEMTFclqiZUch0FNcYEglrBlQna9cOkjFSOM64V1pT6bCjNlejNF+rJrd7ENBVtoVWiVU"
    "E2rA0lnaivw2urJF+G6Puxbif4IpJf1J4axhGWlgloXzYjkUGBZwnRNI2/5zt6Xu9laJo+CCTotGU6H2gFRMO4y9BqwnXe7HuBnm9Hij2qsOhf"
    "e6bcICxpHJcpOSHhqV40apLNNO1IfZaCCp0w07hnGNxDyoSZSBkCQDGBvAEX9S615VtCFChlCCUV61W8/ao4d+MqORZVHeN9RNgX9ZP/5ECxHc"
    "6o43z3kDtd7Ay48HGbii1bdUnljYnYkuRDyoSZSBkRZIHT6Mvc8bBBY6N1H+pPDWMIy0sEfxGEflML60Idm4d+MqORZVHeNd6rtuFxgyJ78Xel"
    "vnoje2mo4BTW8X3rgrDoYOmK0nnMV6I6yTAj9ycJAGC7TjA9rlxfHsAfUz0lAuDFQy/qR07tHg+4HfoG7UoWMMgQELAIYAQJKcLEuhgDPAf8nM"
    "eq745e9wnPXeo4Zov13VN1+u6X67uvqm6/b+Xv1TxR2qDV/M567ePwN3WV706j0v10Ud3eH/D8gYwcA9dey7XwPG/k/2nbOu9v7r8h/Xe0zsSh"
    "HwPFH8/3vmVMo31/Oeuoj1H2PVN4uR3Ri6uPSN3Y0xX7T2O7qKA64rdHwnqnw/ov9raL9pUZ6jSP1ejvXda9pvGvXUdy/V9g6p7qvXxsq3C/G6"
    "0kr4NYKof7IfaYk+HCnQ2+/QqQC4vUaNAga1/HWme66H7T1kl9AAAAAACXl7M8fiuHgSAAAAAB95fijaVUk06hR1586sbGphNRkVLiJ7Z5Dwu3"
    "zpV4+AAAASrns5/EvoCw2r442YKobAhE6CQ/nTHqDhoSbRLYrrGvoAplnqA41+sGkjur4Dg99ScNYWFS/BWVutkspUJDucBi2cs/UXEjUtsKtv"
    "Etj1yKDEd54uePLG2+NBNV8/p+aEiD2L0zBpQZVsCqgNyhA4nJpMVb7qnvCirSYcKszIEU9k3rDCwdjSZD5cn0owdM5FNtrl235m8A27K2hcEv"
    "oN20jAOK8Sy5RPtxgZbNi6Ixeo5I7K4Vt+WnvkA8MMXHdS/NAnkBIRnBetzAi8I7NLRkC172yzar1avr1I0eHpMNl/lHGSJPmUtXlHCCnun3E3"
    "QI3PngmwzyJ60lNXUnz/pHfX5sv8Zc4WjWREKlnUfwKunvFuVFT3MywrvIt2tTaoDL5pcw44LX2p1gwruTIzAn58mqwlsIzJD1ds5FNw++wtZ7"
    "ujzl6Svc0ltyrx3d/cR6BHs7Nj8AAlsyUCeTUv6Wv1+w4GuLfh29OwTmmv/3q1G4igM+Qh8jul+p4oItTd5VrCIdeX/yuyr1oHFeJZdQmzH8BN"
    "ZXc38p08L00arxMhEqfx1OcAUpadZGSW5T6gZHkeTvwKyBiFvpqNnlB/rYu1q+4TRYAwHQG5MKY1fAcHvjfCu6CZvPAjXDUl45zj5P7QmYOWrt"
    "h6rsNOdY1qal/SUme0gjLQKBDUqu8LKFUFhd3+QRfsTGpJ5PIVlaDQrdjCoOUUwOKaOMhn9ikxUDhzY2E/MDh+IKsJbCX1iB744iNj7Fb2Atu8"
    "TnShZcJJ7rD5zo/GXf1NBEiwdFzur7rJel3JQ0AHvFiZBuit/tQm8rBOKelhc6U/qOCkLWGQUOO6hta+LSsI41hx6TCqI9/6fmhD3LhNdh+MGl"
    "B/n0zGDZbydPEKlc4SXpT930+LNutZNCO8EF4mI47/eyHdtCWkN00cWrRsbBTQ6RFguNh0c066cqQNDKwCGIHr1cdG8zk0MEk8HeRc/qW8RJIM"
    "jUf99ZGgMbtpGAcV4llyifbjAy2bF0Ri9RiwTCzgdjmPFjqAJm/zp3BGpkqWxNz65rLRxelKXGk5gz9wlY1NLgTHRYr7IsYJBFdPs9+5N/HfJ0"
    "RwUC6DH0HvLSbMu36hmAigKJp5tIS6kkSEGCO9dATnP19qXBjiLNg+huvkSPSVqXejx9G94e1YrokX6sGAAacfpWqFTYUHh4UskSWO4EiQCiWS"
    "EaYcFUu2nUO5Zs+N4bQb+aljIyNdkhiMAIYJR4y4f+udjJiIyTLKQebS5GZ7v2gpn3T0XfBwat4eppeXHLTUV1PA6Rsb4YFAuuNv0mfRdt0tHR"
    "bpfxg87XmyLaDjPY8aEmR+nji07dMiibPfQk6JjI7/qTH9ofer4YJMZOGky/3p3I4SapJ4GuL6EcqtR8ImAEebUCD9n6AKZZ6gONfrBpI7q+A4"
    "PfUnDWFhUvwVlXPkmWYQoYsxJ4eSVcUbLPsPlnuz5l0OELTqiKWrQ6UDqlJKTy9u7l0d0veAq0c8OATWKqkUCItJxQ5M0iU3yWPT+28clDa+Jb"
    "rAWByIxZCagioak/GO2lGljFJaYnlso9ighP1GQEO984EfTzk0tfG9CAE8jLdcKdbo/8aBZkWumQsYKvju0VIYR429BNn0fZioHbzUIJ9s/o7C"
    "i7XzBkaLXzXt6XJc7vw6ur6hvFiZBuit/tQm8rBYqR8x2UZrVfEcFupLTn4AI+Xo7Y+V1ZFjhaVb7qnvCirSYcKszIEU9k3rDCwdjSZD5cn0ow"
    "dM5FNtrl235m8A27K2hb4KkHZXCtvy098gHhhi47qX5oE8gE6SRi0uRAygTa98oXBK2cv+Rbma6sLsIN+1/RTVI7gnxiZQ3cXGPftV1MAAqHhd"
    "TYZ5E9aSmrqT5/0jvr82X+MucLRrIiFSzqP4FXT3i3Kip7mZYV3kW7WptUBl80uYccFr7U6wYVknjN7utCujwVLqvW6LmKa8jlOyMGb9H0fQE4"
    "aIdJU28bE1VQYP8Wh5o0IGkugYpb731xOpwEj4R7I+ADIR3E2Oy3O4fXb2h6Aisnq+U5k72JmTKHq8fwp5BfX7IxtZ6o5QJt83PxcU9GaIE/ls"
    "d38vN+F4Uw0Pltk48TPQBMfz6wOLFnpTmDdvCzlwwQNoAnvMka6Jan7bJPbUtSeKmBV5RK1pjpv43wM57tAHmy/gKSctyTp/Vu3QWjmXJoHhHs"
    "zY7QDQE0ZcTgAsR8/pjYlNKQ1KjcNsE5q3vWnO35zxyh9gda5u481Q5Ii9nYFinmpGPHfiCpj33rhvCaKJ+eCDF3fJym6sIJgsPeNWNNyupa4W"
    "rgYU1UQxxibvl3kBXEc/mYyBjXmmRY/+3It68AF+AuwABdlA4Y1loH2I+Jm6r1RWcu4/GixK/vgE4EkMaTgzI/pt6dgnNNf/vVqNxFAZ8hD5Hd"
    "L9TxQRam7yqhKIJ6Lvg4NW5nIjB0zkU3D77C1nu6POXpK9zSW3KvHd39xHoEezs2Pam3OHY83mpY0b9Aj1oCLYyYiMkyykHm0uP58HE13u/3lz"
    "FJUGjsSdeQNfG524xOFZRiNybkW3s8tvB9U+3OkhRYLZUKBvR2ogXiyuaKmY8arxMhEqfx1OcAUpadZGSW5T6gZHkeTvwKyBiFoQBoc2oEH7P0"
    "AwqEgST3VfKy6uq1Wok4JWrmKHQd7kimkhkrl2rNvVJ2H05zF5o2jw3S9gy8znIrAIJCyUE3Gn56kC0FFkdggAH7ClHUUeBVYPCW/LVfSxtZxz"
    "0vPgftm5EElFGcn5lZDV6avYTi7gJaPUYKuJ+BneysCxTzUjHjvwMLNfn8NDQV0Pgs4GuHObsOX6tyebva5D3N5Oy630IZwqkeSNMRrTTGE2R7"
    "YqtMWBplUcxPlxU2AJf6pSiVxLqByrswZN/a1+Kx0RxKxale3GX6hFUxQEbW4P9n1SIl5HRk0rT6SIrWjxMaJeye4yE0F9+trEpcHOf+njZI51"
    "lv9gveW3yliPgE85/cnLNb2REGRDROKYPXR8XMQc+igS7xXLS3OIrNpkS+uoGCrzmgyfiBOZ6KATdjzVYBvTvhK3hhe5Xf0/6rxMht8d/vZDu2"
    "DefnEHoVXoX0Yk6OtkqiIGUCbXv4bLC5sAuY/quxKFBY7nh7g4camJUWRWY0l/6+3mFyBlD4YxjRjdF01hKFn5+nzRDOOAWBjdtIwDivEsuUT7"
    "cYGWzYuiMXqMWCYWcE2yd1UzIEU9kzjC4JWzl/yKuDEuEnEU37X9FNUjuCfWz4enMzR7cjLE+kalthVt4lseuRQYjvPFzx5Y23xoJqv/zg3KED"
    "icovZt4C02lLpkVIzoud1fdZL0u5KGgA94sTIN0Vv9qE3lYJ9VO71KrByADXippKCjwCaq4dZhwskb1XAnsyrcLX8wBHEzTHTfxvgZz3aAPNoA"
    "qQkd7XIa+3NSy1t29WkxbldWNlZxpj/HsVLDkWtzJwyXXNAzoK0QsDQVmKGUbMh7rSqNKqgnzfXna/G5aGbk76hkXZr+VBKkiSglcHUcUXANsq"
    "izLO1Bn7G9LadKy9HeF2v16fuPoWjEzn1wd9rPZnOgWPFIgYj15cJYzZj27QA0egj61qHHEaTXDObWHvkeEcNasw24E5Ef/424rbSiuYNw1oET"
    "gIZjzSPWfRCPeSYpu5VcFHkerDJWsu9htgnNW96052/OeOUPsDrXN3HmqHIziBHiPvn/rXKYjOSOhwSh1zbBFHGDrSbhf2HWcd2J28dqvEyF5x"
    "fmNOz/vRxB8lwkdiz3Z8y6BDbr2qAy+aXMOOC19qdY5jAGBlXKTweikABttovzJQJ5NS/pa/X7Dga4t+M4AUJnRV4Xf4qyN6njfrzvsHtg3LVt"
    "SvySWEF41NxOiUUQKTgWqJa/alzevbC5soxEbH2Msrl8IbQyEb4o5KxsUwYRR6htrOi4PF2DIbQ8vWgcV4ll1CbMfwE1ldzfynTwvTZIt940qo"
    "pSMAyPI8mniAq1SEenltUKmwoPDwpZIksdwJEgFEskI0w4KpdtOodyzZ8bxJ3GqWMjI12SGIwAhglHjLh/652MmIjJMspB5tLkZmU2ORej4Qvi"
    "Jx/Pvy7Ku6BY3MVY6myYFcBJwNOMsdz97Jyy/1EdVSQQy8GliNLuB5W5gsUe5dwQall64Fmj5Z2VA4C1GUUSzRiAEiwY51NRcfl8hOhILtpdNe"
    "dubf3lSxHwCec/uTlmt7IiDIhonFMHrokZiHkPdDOZkm1XAi7YRMYX3fERc8HOw1yjrGMxdd8dFnEnkqnZqZVv4U2TsPGmi9U17k5cr+rLngRd"
    "trQm7n58hOvyaIF29XwpzMh6u/sOTwFajcoE1c6WXYK2XQYO631fDG3AxbIFLqk3H/28VaFFZ0eqNhy9YzTZ38Haa5QBbEQcU1att6Ly6dQSJ7"
    "38dHBtRkql39NRIeMl31NdowcuJeuXjEgST3VfKyPPyw5KvM2oCkkVTDRoPeHaQYECIUMWYk//JKy+SHLSBcBk/2KA+N8UrMcodyeEYpgEnzeZ"
    "xnseTxAIKCS+4HPCyEIB7Do6A5MI/Le2oVwWW2NI2ghxqgCZv86fDoE9iwURcYXskUEgmEJGCJ0X5O1HfkRauC+fREVpm7RzSQosFT1GBSZAHZ"
    "2bTMFilPfYWs93R5T0agGqlDwy4STl4lKqB/LctT6pC0wwUcxY0MClbG6g4k6I4KBdC5hx+zZWTilhfTxz2EpwLuEDNpK+wBT4JI2ZtiQLddLg"
    "OotYEmsWUzzhKpai+oeiRrZpOiS9fbHRAWZ5dI5tI6lZN1XPx26Sqh1ZEUTmYWvpJS8xvw5FhTjl3Zh8DxqPWE6Qyss9l1CJkDqjtzRL2T3GQm"
    "gvv1tYlLg5z/08bJHOst/sF7y3DWC8MWWETxHqqlz/E/qylIydlGExY7TwG0v8NL+HJ5WJYghPMGfpeYrLlMHLixR2rvhBtqfztBvHBSFrDIN+"
    "J1T2YruyjqkdxNjstzuH129oegIrJ6vlOZO9iZkyh6vH8KeQX1+yMbWeqOUCbhshnA2UjF3Xm5BcbYxAMx5/aLP9rSQYnlRey3cMvWI8M5YPin"
    "yd7ci3rwAOBo1wlXhklnqhsEiQw/EFWEthGZIertnIpuH32FrPd0ecvSV7mktuVeO7v7iPQI9nZsfBmuA8Jt2NhPy9co+LiP3xTvkWKurpedUR"
    "nyx/cJWNONh9nzAa9igz0QovWG6ZRgB4RecX5jTs/6eDm6DJXVVJosGvFSqGGVE/zLeAf5kvcn6AU4yWwLVPh5ifkEX6XNoI2F7hUrTZdaftaN"
    "A5pRW96UauYCsJ8Z0xR64OB2HPagESrxbNbwQBLSjg0oh/T1+FBvklqRMwLdFIJlpJX+1I7tBm9V3858Lm0d20JaQ3TRxatFsSShQmdFXhd/ir"
    "I3qeN+vO+we2DctW1K/mcZs2Ey7y7qWNG/QI9aAi2MmIjJMspB5tLjTRBMVtUl4htV+gfGlgSdIzvkT4kGk1lyOkzVfbjvAnSLASl2I1KMMUYK"
    "8Yq2DiAHDyHZJr4OwPwLx9q5xvwtKg0Votx/5vjW3CjrszpuqDYWV7WYHcL8MgOgfeAAaLx6GzFF5eR0ZNKxX/GN523yc7P612G+W0zGf0jdFm"
    "imRY/+3It68AICEmf3K9DY8yr4kQmnjdAEL29SUyBgmWhWSz5bsBwpXeYG+ncSK0SXNfD1pT4CZKKFnrPz8MK6Z2auKfkVTkCzmAgqQ4h713H6"
    "NjURBInvfx0cG1GSqXf01Eh2EjtUpRK4l1A5V2YMm/ta/FY6I4lYtSvbjL6XrzlokoqxBCT/0Z2K/ATWV3N/KdPC9NGq8TIRKn8dTnAFKWnWRk"
    "luU+oGR5Hk78CsgYhb6ajZ5Qf62LtavuE0WAMB0BuTCmNXwHB743wrugmbzwI1w1JeOc4+T+0JnGIitMKh3Sl6n8M83u1eZrG7rov0Apxktg+n"
    "REl6U/d9P1XYm72XHa//ODcoQOJyi2z5g7TMMcToX28dEd6cqQNDoy3Mzd03z9SooT2SaXAyhtfEt1jC7bTodaPhiwo+D4H1at/cV7w3jvxkLG"
    "Cr5cn44H7VHWprZx1XSR9vIUIYpxsYmU7rsEDTbPArO7zwEXQ/aDtSLWQTZChUbnJuq5+O3SVXDNQban87P5ELqnzWl5z0i9j+zu9bZwq2hiQ5"
    "Q7M+OqJKjWPOvRH1+rcnm72uRE1+Tb6pczwpnZ1NEGQyoyZYBdqrmXPAXqal09PMeGy8xDWNXibUz0OX7SvYmYrVDkbO/BgnOenj9Jxk4hX90M"
    "A7cM9FAJux5qsA3p3wlbww0pVAnwF2AALs2+YxjOUUbDvdi/HOCsfah93H2UO++BnRbeGIWEwLMWyrOySDg9YQt+B5nmPgDQDpsmG2Cc1b1wGF"
    "KvfLmlAAM+oTijGYK/74q6bbX7Uub2PqNb85mGNG2ATgZOAqOw6mqdPc0ltxLwdtcAAdAyatj1ImuscIFBLl0d0oSvwi6ojvlumRRNnvoSdExk"
    "d/1Jj+0PvV8MEmMnDT8dxw6V+CLkcZAwn7S8MZ8FXW5pUkmjaPDdL2DLzOciuiBQhNrYEttlFYVT9C6XTbIgwKBB+z9AFMs9QHGv1g0kd1fAcH"
    "vqThrCwqX4Kyk1MLOrVvXm3C1A2n6X864xWHyz3Z8y6HCFp1RFLVodKB1SklJ5e4OcJMPIhqXrosWpU6/pOgDcoQOJyaQuCjxkLGCr47tFSGEe"
    "NvQTZ9H2YqB281CCfbP6Owou18wZGi1817elyXO78Orq+obxYmQborf7UJvKwWN7IAEVwMcwNoycPuL/nX62w4fFrbvKRo5a/mj11eQjNxYnJL"
    "dcKdcnrflxcVox9rfm++vF3Y3fT3nZsZ9rX4rHRHErFqV7cZfTb/qnIit6ma4I/0Ku/jo4NqMlW2l+y/W+HRHssh8+UkiR+29b7gEt529zQxYC"
    "axwKneBcX/rudLsTX5NvqlzPCmdnU0QZDKjJkz/AaUH49tj9DVY8ORYU45d2YeNlIEzWKeakY8d8xX8IfwiWMZgvcZCaC+/W1iUuDnP/Tx07qf"
    "liRKaSMrwIYXpmQ9Xf2IeB7MUE5hKa0jz+BnPrXrWy6DB3W4X7m+FHCCCyD2O++5TB0Li+bJ3vCUSEaRar4jgt1Jac/ABHy9HbHyurIscN1yaL"
    "HUATN/nUPGpuJ0Si1rcqYRHuJum5RYL26SRj8Pv0Zv0XGPftV1MAAqHhdTYZ5E9aSmrqT5/0jvr82X+MucLRrIiFSzqP4FXT3i3Kip7mZYV3kW"
    "7WptUBl80uYccFr7U6wYVs8GmaFgdibopQ41QBM3+dPh0CexYKIuML2SKCQTCEjBE6L8najvyItXBfO/+/sFUVnmgb/JL21GmfRaCFT1QC6nZN"
    "7utCukTOHS5nIAm5YoT3KHsuFqF3eNMb3sZwdFrKgz/M25SOtk+BJAeOay0mzK+aKQlG/UmwQGGoluqNKmFgQwANxJENZ2mOm/jfAznu0AebL+"
    "ApJy3JOn9W7dBaOZcmgeEezNjtANATRlxOACxHz+mNiVdCpXYBdmpuck0grnVhQ1TQvYVZFb1M1wSAdsjKwjjIAy5jBS3zig02+bn4uKejNECf"
    "y2O7+Xm/C8KYaHy2yceJnoAmP59YHFiz0pzBu3hZy4YIG0AT3mSNdENRG/C0qDRWi3H/m+NbcKOuzOm6oNhZXtZgdwvwyA6B94ABovHobMUXl5"
    "HRk0rFf8Y3nbfJzs/rX7FpoCNrcH9taE3c/PkJ1+TRAu3q+JRT9QlA+LKxaLWwapagMNhweY2zMh6u/sOVbCtXV9mOlqZYhh4OPExHHf72Q7to"
    "S0humji1aLYklChM6KvC7/FWRvU8b9ed9g9sG5atqV/MQ3FWRg1wXd8hIiOxWFbYz8Kyul2SKrFj9XEc5lV47QW1WU9EaxS7YAgbvdTNdL3xnx"
    "V9XUkcUDjqi/l82juj/lPO4etlvMwoWMqRc3Lcv86jAcnweibXqYfwKyBiFoQBoc2oEH7P0AwqEgST3VfKy6uq1Wok4JWrmKHQd7kimkhkrl2r"
    "NvVJ2H05zg2cYaljRv0CPWgItjJiIyTLKQebS4/nwcTXe7/eXMUlQaOxJ15A18bnbjE4VlGI3JuRbezy22BkQz+nXxCv5DI8tRkt7qARg4mPtJ"
    "YhvhIvQ39abjT89SBaCiyOwQAD9hSjqKPAqsHhLflqvpY2s456XnwP2zciCSijOULVYQ941Y03LtTHvvXDeE0UZOBqPp9qkZIX+XqQmHv3sAJX"
    "0AZign3jLf0fA+sHQ6ny9HhsBKBNfpT3oH3gAGi8d/th83N0ph5mQE72/CLH6si/KNpaudpeRuZkJqrHqTVSWm3VenKhcU1bXxI3ysI4yAMuWs"
    "6Pt4deF3MlcvD8Ux7svwYPj/ol4AlEnF0edlPb/pzVA1Vwe+NLJgoxcYCucCLrGnQ2dREXQsNNXmvTnW9nxFF0SeKU7XiIueDnYa5RynlinmpG"
    "PHfLgJ+GCGbsQIPtc8hRlEzbEZeLR7PcV4RpVqhaZoWB2JuimJvA+jKipaI1AnsWCiLjC/LBNcNhtQbfZoFhPvKWFv/EaJxq2F9I1LbCrbxLY9"
    "cigxHeeLnjyxtvjQTVf/nBuUIHE5RezOb2vDz0NaF8NH6tOWk0gh2vSqIxBE9HzhhK8nir6unlUYFJkAdnZtMwWBkfnxTO18XasFaV/yPXXKPi"
    "4j98U56aTa/M3D5TmIzL7hKxqaXAmOixX2RYvideVKckJCp8Z0xR64OB2HPagTeGv6dbjXLng4D3eCe/QWmRl5dXPmwLV+pQ1mvNrA351/bma1"
    "XrdFr1V5MaNYuueAzMBoQWlYRxrDj/DrFQJ8BdgAC7NvmMYzlFGw73YvxzgrH2ofdx9QUaZgt0dagOFK7zA3A2mad7px2r+Zriu03oiel5rt7Q"
    "9ARWT/bRMdCl48GB0Dt2iO2NREG4t7+Ojg2oyWTAOnKMk6gtJJtl+iKxnenraZaG4qOY0M1T1HW++EdWtfTxz2EkWTClpUUAxo6TxUwMrdPo3Q"
    "8d37shaUNq0ILUbNqVOI40Kw7ZPjqfTsEDZ99oBUFU2Je1qK6YcLikkAXtmFpUGitFuP/N8a24UddmdN1QbCyvazA7KaWNXtfbLA7UfWK6fKVz"
    "xh1vZeA3j6hjMjmj4gXlfsZRu0M8ietJTV1J9bhKc07SEMdC0n/Now3ypV6idHLcG/Dz1ayU6rO8jTt40blFI4AGb+EtmSgTyal/S1+v2HA1xb"
    "8jbME5pr/96tRuIoDPkIfI7pfqeKCLU3eMGKB+5zFpN1tT/KicrX2aA6gsVgkAsuTc8fVpkSB/DqKbMqljIyNdkhiMAIYJR4y4f+udjJiIyTLK"
    "QebS5GZ4Jgnou+Dg1bw9TS8uOWmorqeB0jY3wwKBdcbfpM+i7bpaOi3S/jB52vNjZRBKvJ4q+rqSOKBx1Rfy+bR3R/ynomlBwOnUpOUVdAaGuA"
    "HU0hmbfAX0ES+xmz3Gu8TwqCLKCnCAn9No9U7jSF3SjBrpSWdKJiiEt7qARg4mPtJYhvVuyWtwbs9y99WbNZrVSSNYN6JaqniWtJXAtrgLRa75"
    "PjqfTsEDaaZV8SK1X4TWPfmtT6EVEezFBOYSm2xwNvFE1ggpgLsAAXZQJwM1AsmLHmCaQuAbZVFmWehVWSG8ySqFmYg59FAl3ikN1HvqHJpVko"
    "r25CMAar3jfItpvCO1SlEriXUDlXZgyb+1r8VjojiVi1K9uMslLPiwwCv7kW9eAwEt529zQxYCaxwKneBcX/rudLsTX5NvqlzPCmdnU0QZDKjJ"
    "ljoNuq9OVC4pq2viRvlYRxkAZctZ0fbw7DR9CYtQobJTbEH7MBGvMGR/k+z6PsxUDt5qEE+klva+pb49RBOkXFNmRzkO1n34dXV9Q3ixMg3RW/"
    "2oTeVgsaT9qfq9pHJnmR2YYxX7lDB3rNDX25qWWtu3q10H+FvTNx8wTkiNmt9uEG2p/O0G8cFIWsMg34nVPZiu7Si+8asabl2pj33rhvCaKMnA"
    "1H0+1KOpXP/WuUxB6/+x2CjzQ7tpT13CH/mqN9wItt6Zv+0dQs05DM30hcv0lOhQbB94hnmGcHG/aLyFQjjmuDqJ+FwDbKosyzk1hfbZsiRfYF"
    "73CpJu79nkmXx+ni5K0WTXT92G2vMqwvIrJ6vlOZO9iZkyh6vH8KeQX1+yMbWeqOUCbhshnA2UjF3Xm5BcbYxAMx5/aLP9rSQYnlRey3cMvWI8"
    "M5YPinyd7ci3rwAOBo1wlXh1MBlC+7h+EVC+CYQXUkiQgwR3roCc5+vtS3znMlTNbwQBLSjg0oh/T1+FBvklqRMwLdFIJlpJX+1I7tCoHAIy5X"
    "KsnCQIF3Exsn89fjVrupY3LWSdHhLYpU4l1Heu8b01HfAyIZ/Tr4hX8hkfuxAkO79yyfI6IO99u92wozZ3nGk4sPre+bI1KMMUYK8JctnxsBKB"
    "NfpT3oH3gAGi8d/th83N0ph5mQE72/CLH6si/KNpaudpeRuZkJqrHqTVC/9ngO1WrW/Pg6WVsUxo5x8Wb4ac8EHtFEChoays7NcPXOnerqvwd0"
    "F9n2TjAJe7IlQAyNZqeB/LuvUf4TMovIjX4ON6TAlRJPjpYJqFQOT0W+sISIPvMvFK56eY8Nl4DePqGMyOaPiBeUvGx+DqD4srFotbBqlqAw2H"
    "B5kPRsH3iGeMZu/hbeeuqh/92iIaE/sk3nt9jyjPFDyAkmv1v3Wrzc+rgfFEKrx5Qv9WEM1uLYV37GFVobGJmKSM4+1GbNzRejDyRxmjyaqCOT"
    "46n07BA3GArnAi6xp0NnURF0LDTV5r051vZ8RRdEnilO14iLng52GuUdobdKD8e2x+hqseHIsKccu7MPgeNSTWK2JHxsv6+2goHDPhG5dW+gz5"
    "HN/+Uj4GO06tr7ZYHaj6ZgKcyWG6fkAJOJjVF2r+hvCTHM8FwFn9lUimFXthaCcXcqoK1AFD7g6jii4BtlUWZZ2oM/Y3pbTp/0+TXLzU3fWgqT"
    "ZArgoPjSRypd6Hp0VOl+zzi5muCQOsSC76pLLecACOWzh8MTRAt4nkD7ZhaVBorRbj/zfGtuFHXZnTdUGwsr2swOymljV7X2ywO1H1iunylc8Y"
    "db2XgN4+oYzI5o+IF5HShASlhCjPwlQ3UGrETm2lFcwbhrQInAQzHmkes+iEe8kxTdyq4KPI9Tgg74uu+OiziTyVTs1Mq38KbJ2HjTReqa9ycu"
    "VybVXMueAfiR0RZJGmdg2DiP+CkAKJFcyOLGXm9w+kemC3SlMt2A4UrvMDcTwqyQ3mSVRF5+GFdM7NXEUhZr5yM4C26CF9W/PI7IrRtJ1mHnzj"
    "gsd5wL2bPwMVc/g7oL7PsnGAS92RKf/OKatW29F5dOoJE97+Ojg2oyVS7+mokPGU4Q129bZwq2hiQ5Q7M+OqJKjWPOvRxmeg59FAl3iuWlucRW"
    "bTIl9dQMFXnNBk/EIIsHtuAQpkbNz08x4bLzENY1eJtKq8MQsJgWYs4KIu7sQHp0aMmLFp69jZy5MUMufbb5MRq6y0vX90MBQBPf1xoWYSbwGq"
    "jwXAWf2VSI/SyYsdp4DaX+Gl/Dk8rEsQQnmDP0vMVlymDlxYo7V3YJJaywB1oUu+pku77oEBpUu1hgBAkpwwS6GADwB85PUfC5j0D+bx/EeKvX"
    "Yp/b8j8ujvifr9Pvh+g/Pda8UYK9EaI9767KvivaT6RL2tEzOGdI9j5NAAAAAAAAAEdNruoAAAAAd07oEcs8BIAAAEsnfgG5UVbHwXEUmCii8u"
    "gwAaBv4zNwDDnX2uJy/7c0ho1HTTknHAs6K5KMD/xzx1C7BNmyTESMLjvCsgZxwxZlrJ6A+PoknjiDrX4N6ay7houNXiCED4WxvonkAIOEBaIB"
    "F5PjvxaVHLX66XVK8ZgXa+h3Iulj+Q06rT4nSQ0sVjkeYQPagsxNynssXfMNXYF/XZ67JWD0hiBT+gDEam3HH47yd3eHTngXyyHfBMkwCCfIA4"
    "cCDUnX2uea/iGzdDn7nnGNfv4RYbsr3hurDOgKowr+OWjuoSkW6bI8K4zJ2InOT8XvyT3LbDYoULNtXDCR0brYQ0OKOSVzNDVKdV3tiT6+blvy"
    "Bx85no9eglm6VHrnA44OGMugSk42ZbcG57IOpcX20BGH7VrNAd10uqWQHxgUKJHzyEA4LjwX15nkBkYysy6x34tKjlr9eYLCuInCBeWuPLGGmn"
    "My/0vSq8IJAW6+OiVrt1fKLMoCi6hB5j7iQU4TO3ON+okFBruRFT+O8nd3h1XY6E/Ih1YQwW33LtP4xOmzDqvdJ9lJzr8S9DPJr6Ocp31oF3QT"
    "02GsfNa3RTFy2ENDijklczR/mbAL6WpzpH4Zql3xK71Rv47Qffi5+ZsEKBDLoPiUYzMhAHDgQak6+1zzX7AFGVwR3b5LGjz0f7r0T5NvuSPek2"
    "TLlEsvwOUFn91wq7bTSaZW8Qe+pm2c2xr4VGiIbyvZZsp9p7mbqB6/ORsYmuM2+8f8GOvgUIBwXHgvrzPIPyT8q5h8BoQvlIdqW+5kzjCkAMuP"
    "cbOCDmDm7qW9jDhEQO5SeaPVXPhS7GyvOd7UAU1VCbXw8Nd5Yr32BZWxx9w2MVlm6y93y8K2MsQFL9BHkSSUSqfc/eIrEsGL/Gm/6RrZRQT02G"
    "sfNaxKWkEFvLCQKonI+eIii1ROvd83LffWyV61uPaUYrkZVAJP51+XvT4IglrfjdE+XQUUuwoYQ8nmORnKdLkhNvSbuw7K45C6icxIbrSk99Zc"
    "YONWXmGi3xVsyKCNAzf0nbXfLwq99/pCon64xzkVZtCcw/c/PIwLY205mK4I7t8ljR56P92JrhMK6BXgWGn+8eGs3/wBZnKpkz/cyWmzYOQUEQ"
    "yN6rd/igSm53XZSWlKMLaVawhIYzCh+eOzwT8q1zQ+uiGO768ozf6Ht6CPrlWrA+q5FDuZ31UKfAcT5V4hd9TtnCg065ev83vpyBg3G6UYrkZV"
    "AJP51+XIj8huz0BEZg+sCJQOVRvFgB/bx7KS20YlDt9SGkP6ORn0AEGHHMRsgrCkcmKRDqwzoCqMK/jlo7qEpFumyPCuMydiJzk/F78k9y2w2K"
    "FCzbVwpwk262ENDijklczQ1SnVd7Yk+vm5b8gcfOZ6PXoJZulR65wOODhjLoEpONmW3Bq4jWJsqoLnc5OQ6mTxODNV3qhT4DifKvELvqXQAdof"
    "VLFeo4O2YILkinUDZmHwkR/8a22kaYRyq+yjjEKRoJm6Fk90TxPBiBS/QR5EklEqntF7a4MwGJREzW5fOPtTbjj8d5O7vDqux0J+RDqwhgtvuX"
    "afxidNmHVyQ+Y/GaH3FW/0mr0Kpu1hImW9bE/vD4+RQ4ABwaAADf3lHPS1UlfUZ/ds/u8WdSrbSQk4todpzwxeh7yApdFOe2SVC6MfK1KOUPJk"
    "g0kMD8QjN1CdUcnIpMD49GkRxTe8BtQ8Ix/HhRp88ZkfJtjgufzBm/KWsDg1dN0l6xqcVrmrqw8CCfWPjvYzQPWLYUy9wKoMJ1IOQo2JJ5LNrl"
    "RvmqxMB3nQhk7KlRvvwSSVeqN/HaD78XPx7Lh5+DIWrxSXFgkVs8QGewd5M2Tz54vdj4YUTd3b+HJo4ZkDQrTNHa4nPmrliuQs/9RP1ge8B78S"
    "WyiBiMilgzEJZulR65l1J1Nv40rnANuE9mpJYpZdB84nOIXrwXAh7L6iybZvHqjGSAQ+KSKXvFN1cOWQ3DoZhYNwtYHBq6bpL1jUnXoukXd7wV"
    "hVkgEIUovU871td4dHwrpfBtFxkuIEKTk3qC53OTkOpk8TghhP4iWhgKYLFNNGVGlNCihLB0c+dE92upb9f5waUJ6YiAMgwF+/u7YMxgktqBZl"
    "e8N1YZ0BVGFfxy0d1CUi3TZHhXGZOxE5yfi9+Se5bYbFChZtq4YSOjdbCGhxRySuZoapTqu9sSfXzct+QOPnM9Hr0Es3So9c4HHBwxl0CUnGzL"
    "bg2lXyzTxLmk4VGCCOCDshv46Dp01oLYinrMbooQnFT2g96bos6tmLL81OWi2WL+fGD6MGXrbx9ZOx6m+RTGQzj+WRpOc2nBVqNuveG6sIYLb7"
    "l2n8YnTZh1UIs3HnlBRSy+6NPcz68O5kIhEpuS+sfNayIZlHYkQwwe5ZkMCbLs1wDIvz89pbzzBJUsjWXcNFxq8QMQPe007divdBx7HhJYpZdB"
    "84nOIXrvAM48kBikFhULsE2bH+PCjT54zI+TbHM0Y+n+ennBv9IwwLAC1oWYfCRIBTmwmHSTs6GEPJ5jkZynSz0sUsug+cTnEL13iAKaqhNr4e"
    "Gu8sV77AsrY4+4bGKyzdZe75eFbGWICl+gjyJJKJVPufvEViWDF/jTf9I1sooJ6bDWPmtYuUGG1NuOPx3k7u8Oo5XC6uzaB2AcbRiz0ZkaH0GQ"
    "QJjjHdqS/pnCpT+XornphBkC4fAqvnvpOJ8fAeIv6xUUF5ydLKiHmeTkcQL+zJQUwy7VqWAr2FT7nGoA4gHVRptPCBUDVhkvexIijjHaV4Cvl1"
    "rJt5jkZynS5ITb0m7sOyuOQuonMSG60pPfWXGDjVl5hot8VbMigjQM39J213y8Kvff6QqJ+uMc5FWcaMKFjtJOa4tQeR6rLOASQ1LP0l0ADx4o"
    "HjN3pz68X0QF7nTQQ+Hw18g4IQ/BXq9dwlZHkVuzT3qhjvR4wQoEMug+JRjMzXak/8CjYknks2uVG+bDV6byS9owEIUovU871td4dHwm6E/Ih1"
    "YZ0BVGFfxy0d1CUi3TZHhXGZOxE5yfi9+Se5bYbFChZtq4TH4VPuxE2SzFwkrxZZZIZiBCA/K5hjwUXUCV8P3uRTlZHkVuzT3ns6c+Fsb6J5AC"
    "DhAYhMyoWeb4x2bq1kqzvQBSNeqwyYhU76cgYNxulGK5GVQCT+dflyI/Ibs9ARGYPrIDoYQ8nmORnKdKxx6cgworUCQv1pk6z6ACDDjmI2QVd4"
    "BsxKP5AINSdfa55r+25EOgXdBPTYax81rEsoxlHB0nGoPXw34IrYFxmuOfCwsPcXiLb7SLpV/58Ql+RKPHSwsgxtUHLvf6QqJ+uMc5FWaBwb0R"
    "2OYEmdQL+jRGghDm4VpzifyTdQ9nqE99WEMFt9y7T+MTpsw6tUgBqmB6jRKF1Nf/1GEL5CLakB4NVDDxJzQCSxcG2mobO8DW5xfkhwBZnKpjsR"
    "FWUZXBHdvksaPPR/uvRPk2+5I96TZMuUSy/A5QWf3XCrttNJplbxB76mbZzbGEX4N6ay7houNXiBiB72mnbsV7oOPY8JLFLLoPnE5xC9eASSd4"
    "JzL8KZe4FUGE4pLbRiUO31IaQ/oUtpMEciYzXS8TkbBj4ZpRvnd90DVreT7t9FvvwrDWI9IBWw0W+rfTk7ygopZfdGnuaDi3OTYj9qBkHs0e5V"
    "qN3+Kfx3k7u8Oo5XC6uzaB2AcbRi38WX2ug9wTp6ILaWK+gJEaQBnioTApA7eGr3eUurQLYT1M4VKfy9Fc9MIMgXD4FV899JxPj4DwKgzJaRW0"
    "fS0+RJJRKp+UMTYYsCqFRo5L6j4/3IO26zHkrFxJfzF9NqEfNabqyOMc24KAd50IZOypUb78EklXqjfx2g+/Fz8ey4efgyFq8UlxYJFbPEBmdO"
    "sA+4HeoF5XoVVJgQEsAIYAQJKcNFEBgB7AfKP3S+J0f/hPmfm6H4r835vjf859u/m92Pjfp6J/0/5/haRfk+H+P8nyP/A2X6X5XpcD4x/j+LsX"
    "9PxOIvo/oPh/j/Tin7K/g2j7J8jUfxfR5i1Z7yfpNi8G2K/p7tfr5Hqr0vMHqf1cD/UxI6X67xTYMTZAM0pRGgAAAAAACHl8Vw8D4HRQAAAACn"
    "l+JtvgBJaywAAAAAAOeXxWsx3m1EsACjK9x2B6XjIAOH7gishkYYyEFM3lIL5Npb/+RytECNmb1zmS0TanR47ADmvHA+k0A7yv1h4Rcjzit6zb"
    "I50sTMAqZm7H8GRt7p2PZOf3gQ2q/OKrIPy4AtXERPA825h18IMQ403MCXl4sJlxjk4jY5z3MBYusNeNugUBEbQReYlyhODYQ+bWz6eB7/fbbJ"
    "b6cJOzEdzwk9dOMbCU08XIh+uLvjMY6wHLGRxTFnpy8FpA4XlYwW5GT9AVfax9nOihri1mzUjDdekga8RY+BnFEgFv6Ka7RNJTMu4kIMoOYhCz"
    "0XClIIMOeWzft1jMjSEIZDHVwppJMfCyXlQftFdMFypX3fSkK4uYI9LwFE+v+QAVrc7JRwPwRndk6+OwPRSEwadMUCE1SfcqPAP5N5bGeCiuXH"
    "+DrUQtwo6xSNfq2MT//D6HOkI2pZ5fj9kiWpsMW5oTEjpzSDzsc0SxuuDqjrNsMK8ZSuJAOX3uYcpM2+A7kinHhFlpuO0UwS9Fz86qZwIZcxa7"
    "jmf123/EXBew9V5SJM/TwKrT49LDH498AxFZ+73WypDCON0AG87Nzl9Ca54DDohbVMUdN6Ye36JJjYL93wvfoiMsdyE/3wLERMP4AxEZeIshdK"
    "D+ZyeLppgfWUm/44qIwfkU5s3lIcdUUF3hRjdmkpU5flhw2rjL961EBzCcj+8iIDJtHGlQTPejAzqtdjKQPGfBz4/3uUV20RTFtZsTxdyau8u4"
    "x5w6pLyyIbmXl2YetG1xrZEIJNUBUIN6MtHw1wco2nzdldHJVbuI1T4OoaVL6n8o3cAryHxthv36jPWDgGf6F7yhocsWRs92pCuhRNcoBcgJ/s"
    "mZsJ3kbAvfTzRYtKgmbp4yjeYJZbtPZqFJddU8yvfFp2uVzjNeJsCJudAy/bsVOrdgZAOFrBKUrlf4NXKKFMNlu8RnKoB6td+E3FhulwMRFZVC"
    "WXfOt4oj2dhhoFU664eKwdAy6EBkk1lmtc7JQ3Tl0xn2B4wXk+UnKNmXPjbTxsF6gIc3HoT5fRgt0vWwvX5C0cVrNbT6lTueIEv5ix9Q8MvoKv"
    "M2bDj0ZivMoraZzzOp3Q2MiNxIT2Y8bvbFqtO2hJwqwrNozxqYtRbNnL4IjOXPU3xwZXFC0jMe7mIZckcjGZAc6OSkWpZilT4UmAcbOOmSJ5t3"
    "dhMM2E2gADApES6mfKszLm1WutbemU1U51p2YP/f6Mo4drVVY3MgkJO31VqCiPU5Z2WDH9wL5pGqoFpJrvNeKjGAg/1lP+2hektVTQtqphggwy"
    "xirwsHBKMuHESuoGIk6xly3TDPM5PF3HA73/olp+v/MVCfRE/Q4H0md5+iUynebEfaOTB3lsZ0+5VOWBgnWbCHyKJqUiU6xneCCNdhdUjlPFNf"
    "1/tWwXeWkZOpxYRGFMFRAOX3uYcqdOEOh9W6MJ8hR/jHQQgNPbQkMVD576/B+Y8hhuYO96w8FeNXPnSMmisojKTA0e1DUHAWFurevYUp/U2//e"
    "yIHGFUZnnhUKhoQIRjIVMXb7QuP5jaSLP2paR8lUovdYnBrPL0eeIH2TBJ39L1JUJv42pqqzJ4xHapVDa7Akm2qJw6iqng6q49f+KQtmxvNnlT"
    "1wQAAKD8eN0pqzSCppldM0npkO2oGokNydJEV/q3gZbz2h6r++zhKWCEIBX9SZgt3Jc118OEui47QfAyybceh/IA5EYuZKR4zWxo7sq3174K7u"
    "kzhimRFltZTeVwNy4+R8xo4G3+zmu74p0GcfpQj50ftRVm2LmuPMZiM7Di1mwh8iiZW2wPtsUEnWVA94Mx2iiQC39FNdomkpmXcSEGUHMQgddW"
    "mFmA/QABOblN9hYd05GpOOz4KS1ZsAP3RdM3ZytyKA22L+zUxYOugGF4o7pFh+uLvjMY6wHLGRxTFnpyeCqkRaM81lRWEs2R20YhurXO2S5Rbi"
    "gD57QoLeQ3GgbYfKoOAocNZOtmABmvIpTKIJdNIHXAAGYa/7rxciYTZtlrOGB1hhtWo4IaGfkn+w0oj4LYej9w3VYrkH2jgQf9Xx9Tei9fycta"
    "/X0v+qtN45KTRfgEd8NUNpfkZ9k68fjW2jCnn9PdNgS86SRK5/Vt4QGHQH6CpRDpBU0yr4k+K2PMsCkRLqZ8qzMuRK4Qq2PFl6uD2VKXJS37ZP"
    "Nx9f+NjGkHQbC/rreacagZALvd5CB1xSXTdwAWgTxSPUEezYMIkmdU8tT0ljssTQhyLoY1F21BMZx3D8qdJNpPPL3QMiRg4QPjJlAZ1v2zdjOE"
    "8FIFosCtK36gqJ62MwjjdABvOzc5fQmueAw6IW1TFHQf6EtnA+d3b+MMg+o7I0YpJ8Pxez4gXYAQSRQoKfWFMFRAOX3uYcoupANXYzNx+6palh"
    "JlWZmlvYIP2Nc3EVX/W3r4M0309nUn3qNisH18bKu/Ge8Sl7fOvu/5IuqR4y046nuVup6nqt+rXqmbEdBCA10RWOlU7jaSDs0MgwEdkIAhcDGy"
    "+ALEn7Lnzx1cO4pPDnPryGlGYVsn7hsLCE/3P0qhYzCJZfnG7JA/ZOCC0icR1e2b5nTW1A1EhuTpItzurCose5GXh2DaSl8kRkAdfqxg6P0QOT"
    "mCUoFP5hgxXRyWwE/EXCbGK8RZ/x9Nssq/WCqi5HnEtazbI5zQYH1lJwSmwzdOVhLGK7Bp8JTzS3l6Rg4QGXxFaJr85CC73pwzfcipNXeXcY84"
    "dUl5ZENzLy7MPWiXt/D1/kgqDDoChlYUWNX/mhaNij7tDxsJOIFpCXv2zGQGsEtAmbAh/mW5J6p8JTuJWbfq3CHQVsKRpW5seUE7QJ9S9cQzWu"
    "0TV2N1BqxcosQKCgW2LFyl5Y+VVYjO7Z2KiDZjGrDPZ/ggQjGQit+JKJ+PyQQtEotCT2Ch4YvazI1/HGdWnMpLxhWNVUqTMH8vIfG2G/fqM9YO"
    "AZ/oXvKGhyxZGz3akK6FE1ygFyAn+yZmwu+6hAoJ4G30H2i8Ootw+9HYa2BG7pynHT+pzvrbROFWFZtGeNTFqLZs5fBEZzJwFCx1Ioy+AvxOdV"
    "9w78Tgwo1GTY+eHVXIuPeSRN9/x3jJwbx67C99fJSyCfBZyputj9CbOjq6UwB/MB2vtfAsREr2aHYS5j0Xtt7WOBNy7YkeVhRY1b6cJOzEg2P8"
    "HWfByAfMUjBDioXi2fHGUJM0wzzwGHf+PpVePoPrdX6wKjyb7Dxsn9FzvOfcxr9j9OUnrgcuG/PCsT53dw6x1KP/EKU+MLvbm6CgqsXpEtnqMd"
    "fNDAbxMzWarY6yZxwT06giztxYymyNZIkccfBPSgdAg/6vj+YWmDET5+FD63hTjjm12H/5KAmS6+Gt3DAUUEpizLTvq3H3p2xmkvkQ/763n0Od"
    "5CWOp3sAlh7yNaUS5GkvuHO1TnZ/GCTv6XqSoTfxtTVVmTxiO1SqG12BJNtUTh1FVPB1Vx6/8UhbNjee+cESuf1c00gdcAEabd9SweuDO8FZ+8"
    "+G9mESy/ON2RohyruXAACtOlHyoy2TCEHjJSGKh899fg/MeQw3MHe9YeCvGphLCyU+pwYwBiJOsZct0wzzOTxdxwO9/6JaaqQK0honM5R06dgt"
    "peyqWzFVlksQGIqGO9dk4doRIMuwUlev6s/a4abr2TLBdTwSKdJRFw185DZSyaSNkDviOYETv/HFZoTsk6bX28uRne2qtBWSNn/CI7fIt9fQQ/"
    "XF3xmMdYDljI4piz05eC0gcLysYLcjJ+gKvtY+znRQ1xaylyCrp76imbKu+D7yzAYJMxzUlxp0RoIDFolx2RBiXA/uXYZHxwbTiKYIckGHhx/z"
    "EgRSInLjqf1lGUMHKSkpe3zr8DO6KeTJpbliAVghJzjYSb/Rlo+GuDjPcP/yT/AT6hXnZMUbkY9v/roo3Nn9HSkbcNUem8clJonIzveJ4oAvAg"
    "hTrv7ZL943n+a31ygFyAn+yZmwtaLK3OMjzrDCyiQC39FNdomkpmXcSEGUHMQhZ6LhSkEGHPLZv26xmRpCEMhjq4U0kmPhZ3poGdcXmuqR0EbV"
    "8gbC/rreacagZALvd5CB1xSXTdwAWgTxSPUEeQscNgMTuNo0Rnw2gos0QG4vsdKxHrsbj/MODboNOu5oKHmgMhBms1Wx1luJWoxtlsGKkqkffq"
    "rzsULG/R+abbgHYGqbBCuStiIEl95RRrqSFIMUIBHoDKSbXLkqq88BSoQIRjIT7SCD5ys9pCcgfh0AwNDYG15nMBfL+ldqkH7C5mRIVbGxza7D"
    "/8lATJdfDW7hgKKCVE+bpOF1+O492OCPYFLryJxOak7xy/IzNx+6palhJlWZmlvYIP2Nc2sXG2+qtQUQazlnZYMcB2RWFrUaqg8lTXoGpsJ4zD"
    "8B4f/koCwxd1KmA0nJOmjrW+lDvvEr4TQi/SFs2N5qzW6pn96HaJ2M8TwH0dAoCI2fRXqbr2SF1PBIqlELoO0CxFXA2WYIGKJhyremZPPU04dl"
    "YPzVDvg0Ab3beAFQLTtjFdljLfghNb97py/LDhtXGX71qIDmE5H95EQGTaONKgme9GBnVa7GUjXf57/uIjhLgYiMvEWQulB/M5PF00wPrKTf8c"
    "VEYPyKc2bykOOqKC7woxsF3gebs+CGr8zjZixvUFnfXHz/3mWw9ul0NVKXO8MfxnJLnbk/04KoGYrMvJVnuoKMh/BlQ+epdM+ydePxrbRhTz+n"
    "yhEJ+iGfJemPA/DoBh3M3zOmtq40SWJS39nlOvrHh0ee2B59Fah0QgR0OJjJpW01yBbm1TntfcmUCxzNz93fQCoeGL2syNfxxnVpzKS4RcQwVS"
    "5l4bgR4/Nry6opDy4C70VIZwKc13RuZvKSp95/DBcwoBcP/yT/Iif9W38PX+SCoMOgKGVhRY1f+aFo2KPu0PGwk4gfg9jLkX6XH+DrUQB4hxhm"
    "YOnwlO4lZt+rcIdAePrXnHsYLUo3pP8+9FITBxXUDERWVQll3zreKI9nYYaBVOuuHisHQMuhAZJNZZrXOyUN05XFKsNDjJtFYBkRlCQ8NTIFG6"
    "aM/Adm45pgvh7YW7mKY/lJzW6vNBAgzEjpzSDzsuQ1o+s6yqNuMqO5G3sJN7mDN749XUQBfuH1xzD4y0bRrJ0BfLLl+9UsI1NaAgwRLMPjbDfw"
    "DOZrWXFwboDw+Iob56eW1QcW3gZhpqwMPHl2OaLXUilT/yvbENTJYJ4esnQF8v6V2qQfsMEIEYwteFghUHkq6pt6BZDsXZLuv7t4xZmJ0fogco"
    "cQP/4YrYqyHbAT8Qljqd7AJYe8jWlEuRpL7hztVAh6es5ioT6In6HA+kzvP0SmU7zYj7RyYO8tjOn3KpywME6zYQ+RRNSkSnWM7wQRrsLqkcp4"
    "pr+wVGEvzwGHOGainZKfU4MYAxEnWMuW6YZ5nJ4u44He/9EtTyQxUPnvr8H5jyGG5g73rDwV41c+Wh42/TYAe95VIiMKYKiAcvvcw5U6cIdD6t"
    "0YT5Cj/GOghAaesHBpCBCMZCpi7faFx/MbSRZ+1LSPkqlF7rE4NZ5ejzxBAITCSeEoXjPQ16tq33bRp6LeGvBLdX9UzLgC8V8kTz7tuTKPounw"
    "btiuVC8TbzDOZrWXGuHnVgRu6cpxd3AM4nMDePzHcFv5QxADPFH7ZZoTvZuC0riQFnQ0CwwZzlNdA3N2otU0vUUwGuC+Z9bE5fvG8/0fwuTG6E"
    "h6/v6E5lkzQbyrTUE/XOrrnR3g4vkmlCfc9H6XhZAAAOuafTmleIiy2spvK4G5cfI+Y0cDb/ZzXd8U6DOP0oR86P2oqzbFzXHmMxGdhxazYQ+R"
    "RMrbYH22KCcA0sGpcqiJf0S75KouRsvUKJALf0U12iaSmZdxIQZQcxCB11aYWYD9AAE5uU32Fh3Tkak47PgpLVmwA/dF0zdnK3IoD6Hcea+p0d"
    "cE+V9SmtnX2S8DMPlUHAUOGsnWzAAzXkaOO6RYfri74zGOsByxkcUxZ6cngqpEWjPNZUVhLNkdtGIYo5DHx00UiSh0htaZGODXQHzK6zXDxPVH"
    "mcvIOSlLOo21Xe8KZZMPoN43QMe/BZzAXyy5fvVK6gJM9gcyv+YLGRWrDbBWLWHsuOFu4bL+QNtJXs3jAh3MkjCsUhQ7itA9GnkQR3F2YcbLB/"
    "tJHmnm8YQ5PdjJm2b9v0lL5PAHepNQf7QpOFhBcjRey3V/skCKLaZc2KphrXccz+u2/4i4L2HqvKRJn6eBVafHpYY/HvjNMlYJMUtL+My57R9K"
    "Lqd8KNc8hm2r3B6KR2RYllHJlNv5+8eBrBZAD4v1bJSQAtAnikeoI9mwYRJM6p5anpLHZYmhDkXQxqLtqCYzjuH5U6MCVYboe/4rlyW4ecopTz"
    "5EVw83lOxekS2e1Z7m6vWarY6y3Ec37eN5+CLB6nqt+rXqmbEdBCA10RWOlU7jaSDs0MgwEdkIAhcDGy+fdK1PcTuMcwkXQUSjJcjSX3DnapDo"
    "M0x3pqda0ZPk/iCxLdwvGzuVf7dveDnD/TTGT362yGDfFpyPiArTvq3H3pxMyaXyIfwGxR+UOB3QzO87nBgppTrpsIOV+rhk+g5gCYj0AouuCu"
    "GlbdYHOjkpZCWD5wzxR1rrWqZPBi2tauhjO6Zy+CIznduVXen9+1nfp2oDa8Qbj9FjC07QZDlYHZYuBYGIjLxFkLpQfzOTxdNMD6yk4JTYZunK"
    "wljFdg0+Ep5pby9IwcIDL4itE1+chBd70H9tY5CUpapvpVIqUZ2HFufCHyKJkbtBW75ShrapL9sxkBrBLQJmwmLoc9cTfyN0cOBwcn09Xf4O3V"
    "f4PhxTl3qqxGd2zsVEGzGNWGes7OupnNaOAZESBwvKxgsaveyKmdrQo3bjcER+oU6TBErn9WLQ57V7wxMFrr3Qi6xODWiAEoNwiZ5tq05lJeMK"
    "xqqlSZg/l5D42w379RnrBwDP9C95Q0OWLI2e7UhXQomuUAuQE/2TM2FNtZ1O6GxkRuJCezHjdJN+LeF6jL4laX/VWm8clJphbBWLWHsiiNtTTS"
    "PkltgP1icGsVgURDLRoHWhSQSmSQHugQGlSPuGAECSnFRRAYAHwHq61KioqU/HnDwT8/UXseKsFeu+IAOaP0KEG6rvwAAAAAAEdb3jkgAAAAV1"
    "9c4bAAAAABF1vgDxiKjp7btU/aElqlNOAHh9FJ0/6FDgFVq6NW9LPNg4AgT87CuWBsElCuTDfiv4z1as6KdjS3Leyfb5OReFdj12vmxPq3L47K"
    "I8eEzGrr2JPilgkIzVIqDGqWJ2ECJCGBbwEwqwDX205eNul2utrAhh36hvX/uCxnrielQvE4YRoiVacdtT3xEOZSw3zqd4SikXPQrKXFydbRG9"
    "taH1afUObpZPexyMdwl8yvkMWDUdez5KbXSVOY39Y3VLsBF/oWolbBeYq0jJPSRyB3zMfBd5A5J88Q7RLKyELGBn7U1ayGkAvkRKUy9h1ksDjx"
    "Pirz/2HISsDfkeZtjlc0gRhuDLI1darJrj7SbIoiaRDdyGy/DzlpShy2sJ17GrbhQasvfx+a7AacWwjBwVjfmlJCxtD8p97iEzf4TwaFgZcQ57"
    "hyMF/CAMenTo95D1MZ+K8Zfr34Xf/NYvKOoepJMsoLASIdA9eNX6xP9ozoFlVBGGpskVBjVLFF6GZswaqJHEoVyYb8V/GeqXAqdCwLx9+tePES"
    "dTf9wOYpmny30NkxSafborLxZnUO1rCPjjO/BK8CuwIpJW1PcGDf9nbzvBTvbZ4E45reaXa62sCGHfqKKae5mB23Z8+odHNbKG18hJxTnNYYXz"
    "X8oSikXPQrK5PMxQdNx+0vFVygC2kVumD5QrOveSEYLC1/ZB6lO2vVb9CouE8GhYGXEOiW4QcC6lny7gT8jHl8cUX0S+ZfRToffIZzZc24Ot5A"
    "L5ESlMvYdZLA48T4q8/9hyEq9udKzcngtjFj445ZA5pxPUXRLMYN9mOrFZEnZ0qum6a53k2Jr/nzxB72kS50GHke36c8oDkWXnG8sXyhKKRc9C"
    "sqzLoiJPniHaJZVbEEumD5QrOveSEGGfiZf+axeUdy7KHdfYnzFhvd8gupZ8u4E/QAawR3NF5tw5TcLGBn7U1ayGeUJsY2Tg9wYOBskLG5OOcf"
    "KIiT54h2iWWq1LNXryc2EQoATv4pJMP2c2zPpfuBzFM0+XA09CB2lzkkhWppK1RMqU7EcslVIqDGqWJwJvCervWIxjqGLWTLantVY2h+U+9xCa"
    "r4akkyygsBIh0JE4m3Nt2GEXhXY9dr5rabRhScIzUcrKbrkw34r+M9UWz6hzdLJ72ORnvm+4Fx1tTcaxBHV/hDwYdM620oIsfOZBxoPxml5ja6"
    "fz7zHDNC7FVaKLBZetDAP/HPxAZpXLVicnCuG+gh4LgY9PAZ2iKIrKq3CHNPuPRgTHANksHa1hHxxpXeaGl5pnRLLYH0v2fHe2zugedDFg1HXs"
    "+N4eTg9wYOCJYE/N/YV21EZVyj2ZsutbLkoZxPp1tEb21oflX3AWHABHoUaU3KqCMNwYD9DC91f7dRrbC+chhqSTLKCwEiHYVEiXHNapm2jV2g"
    "ziqg7ts2vj04TKcK/hqQ3xGqgoqK7KjJSdteq41n9JCHiqeZzCWkzrbSgix85IM8Qe9lUNLzTOiWX0hOEwrlgTMuiIk+eIdollaK0G+rhXEgdA"
    "0NisXYoYHi4y77ZMUmn26Ky8WZ1Dtawj44zvwSvArsCKbBZG4iRIJ7EUipTXny4NpF+qWeOxpYaht0SynwM9jRF+erJjTfLzOcqe3OuoI7bOsE"
    "AW04fHUfBA6skfRNdADQvNscNTZIqDGqWKEEW5vwwTEKWebBczpDzc+WlqefsTDoVDC4jwnNAgspZmERaoEg8TF8fNRCeXV6DoXMuGVKdiObok"
    "DJFQY1SxSrwBV1TwTt7lElIs+EGSzUvv7PTKGBcC4aJhVoAqtATRr5CTinOVkeEfszZda2XHtz8PtLoCrKZTgJoYpM5Ps7msreEKaczMklJ216"
    "rtBFbs0tHXs+MnLxq/WJ/tGdVccs82DgCBPzsK5YGwSUK5MN+K/jPVqzop2NLct7J9vk5F4V2PXa+bE+rcvjsojx4TMauvYk+KWCQjNUioMapY"
    "qFy/ikkw/ZzbKLZu1tT2qsbQ/Kfe4hNV8NSSZZQWAkQ6EicTbm27DCLwrseu182Utwk1hU4K6lJOoXJqPZmy61suPBHSHLawnXsaZ7CiHqYz8V"
    "4xio/FTZaM7WIV8LH/CwD4Yc++4vnkZ+3IsSRyFkLhh4JyA/yyB0YwQpYBvsIPkNLxVcn56N5bE0naASS5pAi3F2KGB4uM4l1aSeGwEV3LEWfN"
    "vLyuaQIw3BlkautVk1x9oYacoSONDtG2Ty7K+KbLtuHcFOMJDtOj3kPUxn4rxl+vfhd/81i8o6h6kkyygsBIh0D141frE/2jOgWVUEYamyRUGN"
    "UsUXoZmzBqokcShXJhvxX8Z6pcCp0LAvH3615BgCA2SwdrWEfHGld5oaXmmdEstgfS/Z8d7bO6B50MWDUdez4wUZBOX8ADW6Md/afm/sK7Z6vu"
    "L8y0afZTFBXXsSfFLBIQILSUA4NDKRIYFwLjPYACrqngnb3KwebsBmV8hiwajr2fJTdkSgdkOFWgHQRSbpzygORZecZlBlx7+wlpyLYQhU9fN1"
    "eXJ1tEb21ofmsc0WM5Ps7msreEQv0zSrHKhnwN4kbDMr5DFg1HXs+NZlUwbAOG2EWM9Gu004nqLollJknaD+hbHJ3pAL5ESlMvYdZLA48T4q8/"
    "9hyEq9udKzcngtjFj445ZA5pxPUXRLMYN9mOrFZEnZ0qum6a53k2JshAawR3NF5tw5TcLGBn7U1ayGi2IYFwLhomFWgCq0BNGvkJOKc5WR4R+z"
    "Nl1rZce3Pw+0ugKsplOAkYd2wPys/U9WTGdb34Xf/NYvKO5dlDuvsT5iw3u+QXUs+XcCe1Qo+aQIw3BkhE7Qf0fHBuXke4l1L3bV2NmFs0Hlmc"
    "4xjIYkq5a86yUpk9njQVAM8Z0cQg8zsbkWJdhwcExM/5cJ2y1CCV4FdgRSzXNIESCP+T5JGuuO1Ol2utrAhh36iaSdzNhVoByig7ts2vj0dmBK"
    "RDdyGy/AH65MN+K/jPVPcA+4HfoF0PoVy7gQFNAIYAwJKcoEuhgC+Af9f5v3fG2F9N+z9fyfRfn6F0n5XotR0XfkprQ1wxQbNPe9IgNo73RVzo"
    "vXPl6j1H2Pq6EOg9v1fcrl6ERp4FKvSMItnJqb2n+Se0u70v5PFES/aIR9RiVxfq+ndTkD7FdN939bLHqf1/J8Fb/jvJQ6M9Z7vcu6h9jWp9+M"
    "A/n+weq9ftH4XxfsHsHrKWnrtFsSfq93rxL2DmcRrgi4BvTlfgs7CAOMNr/i/J+v//3w/0/t/F+r8kVr5nZrpAAAAAAAh8XnwPgfA6KAAADAV8"
    "X5t1zC6HS5yvjQZzfkRQgplpTRsBqiOOF/fScxq2jFQjgi///9SZ/Ft/lDmf5+sKX3JgH4bKK4N8NWLry8VPRq2Xz4q820PDYJ2w1N8/8p/3v1"
    "AZuVuaT1UbPsBQrr6UcVophkCOi9q72Rfi9z9ayEbv4Vlk/jfI3Qp4PPe94nKIlyKOJyMrJyP2aHJ+4yW1eyM2AXumiVr5nwErYqfIghT2dHzz"
    "TCHpRrjZdQbJ9MdjnaLExzDn8wkI01qEZDKq3dTzhA9Ym/FcVIbzyS8bW9WSKz//+egDulMy9yqMg6PFWygYvH41jBathYkvMXm1tunt9SdUAG"
    "ZEBmG56Sssyok5LhwW7Lf94+FU4L0iuCVZz248fEjkpIMEqz5oSJJFxeMByEXep1qBl2kQkyGtXuERwYyTLGfvgSiB8kfp18tPQovTkUo7wJEQ"
    "ifM0WfN4D98UTQvHu5eJIH2g6KmGVUSsPEHLNkqnzWeUcyheohgkNs7C/UkeDvlKe+22+QcLEI42/ASNVt75ELzmQpECv0opbH5GG0EVKRvkNa"
    "orcRTXVbhDqQjvLXoVBwTWwIZAEyMps4ypirgerZI9Qtm6XfaZ54YQgE3RwYYoCARyR6mLmqD7oMLxP0+b/nXXvXBir0ZW10FglO4T9Y/KBWFO"
    "J+Y6RhVWAX2NBFHBhwV5a5XLH37wpo6qR+RguteF3JZq0wgfNpXz7zSMT3E6scNCt/r9CeL+x7Xh3r9+kuk/FaWG3lyPv4UJlmlXGAa3n//1U2"
    "YGcSFDPA5cCM58+v+JwNRLdVWXoOVQFR+3RbaFIEQqz9WKGJ+PBq72PB/ik0MTnssDdbAsjp9bY10BRhX0bK9rTyRJyDJCzP8VQCqYM0brRs+d"
    "zJMwc54/7GvJG2McnBuNHrWUFWmgQQbaynAUOstspBpVGXGbuREIEF0TNfZEOT6yebBk4AvH3RGaMWbo0elp+7g2QEE5gLKW01+QUwBO6bbKqq"
    "WHDUXI7m2WH0krPCLmPZXDOiaDo2yWkhv0s4Gdc9Zjv67zatvHD/atBNzFkK9oY5KIJj6v08BpPaocQ8DpAmCm+B4JIZtgi73v11oeyIDhNfqU"
    "q1TzOc/xqZdCDAbJLBrQhytpgMzAiL5w0NNCqllBbQw30x5TEwIsapP1wxz38kZuVvhmEU3C1cmZjvhDfhSODfmQDode52LcmZMc+0vND/7n3K"
    "0tLNBu2DrJc6AsiIC0chQbhV7zRDS8JXvzajTrGaYHL2vd6Mqx3EclC+MAy+rJf8YVJHNAkOGTpcPapT0I2+sf9lskNT41W3c1IWyifH0GkfTe"
    "pZtOTi4Xu9hvcPADtXnpuDdTTRojvX79XYcMFW84WBPBY9BcJAsB5Ddzva8pu5hn+tuizybIwf6ZH0WK/TtdcBDQpDkDb3bjUPc2BDdXnHfUgI"
    "dqC+TdTR4bg52zlbvW8Ho8/0LfgEEjtV+cnJUaXe8ZReD/Mk4gS5cnvF66nA6q86eg/My1XIbsMF0SQbjipH/Se40bALLlQ8zpkJZbvCISWlmH"
    "r+bWvQDGdnAyLzqGSs3BJSvH/v6sSUwPVBQonLEb4A3yajNakX2eYoxZMN7tcnFfiyJcZh5Fe8msVxzvbaPxLS9B7tQh+Sg/IA8rZdR7HAgf61"
    "tTd8VB3GkU6y98ARFhzVTHXL1AS0BiykMSeEl15nmZptCQ+Q0XY63NF8wABgWcinTNzlzeSHywsSYtTWB4WpvLUFfqyiRMbcz+wDUfVF6p0VPz"
    "L5hrRxWc5CSZl8WAuBqU596ITwUUU2vy+jWIfzd5ZeZ+moFIrTI2HoXaRfIx1JdLyp3A2jDaMOefNv7F0diVabFo30f/+sQVDIqwCcV+ZxQsj+"
    "SEck0OMRG07KySknnkO5VO39GJFyqOqy9ZeX/mzWvc68scDizU7oyj35LHIvYufrSZuL7l06fiEstFjZtzkMugDzTdp2Ozh90bnw7J23BBu3AY"
    "sKROD3enUee7fqpwUI91uiVbT/VHRkk9kcz5uw0Z5gMkvkDwsohqcwPNAVB3fDxGkyXPYSH/+fE/233XyciQIeDQmz/Bf1IRrocmC+seMk9wjd"
    "lgeVvS7PmBpsJm5/8Y8SpqyPN2p1u8qOIxAuqo/7F7x62IpA3ZOH8gGZKtBnCtT8cJMmV9iNSWe+1prafXrYYH1sUeKD0aWHb43fZsf+v6feuT"
    "h1a04eNsVGEgAa/ABrOV5SMVyNmC7hd6fbivXtV5ebv/itp7vDMZq9WJmhgIQckqwozvpvGalFHe+XrEgt71iTijO0rV1gCdlLJxgkt7K2GdMB"
    "Z7EGRUsMpthLHVUrnLlao6SGqG6duo/53/zjN5LVWaFkofpdek48nSY37VyH/OSuUA8VxNUNi+fbMI7lNAWtiyaGMoh44PzbeXwVBEfyWUh1ox"
    "Y9ksJkQaO7hkDtKjUz8TYt55ywtLNxdHg/kn6v20WMH8kF3iVraB8kFPW91Gznpjpfzf5mS4dAy+6k33W94nud4rbaPOXX7wkZuJVJNmQPfFUg"
    "W0gg70ke15Ym6+T40ZVGBLH2raU3egO6FTpR49vUr4dZBbca0ZbNQbA2/8Q1CuurilHhUBrUZFV0xP7xcOc88MrdE63x/5/D21oC6gl3FJAImp"
    "Uc5FKAICcUUn9SHsa9X66FGqO7t89qCkcWbhAg3HPqMUO/trdMhERiItdFT0UqRqptr1e8w1qRa8TuO2mr+b/OO70Kg3ONAwlybQUi4eAfzoAk"
    "wa9lF+el3eMVixmQwwja4vSi50uFj4x++JRR9WgRWv82YnBFzY0CTPhJHNiVda8MxOtEPJHlm+OjyX4roNI8qQCfOoaEmqqsNAwR6ltGsez9zX"
    "+UuWdN9gNMpFe0aOIB3VEek6sMK+x9Ql6+ObRMfpzy8O0TTF3JV9PgWSeqn51UBaGAJiDeYHoPXBlMED+4anz3+NQhHImbAe1c+TmOrCotOXAO"
    "zspuWPcXV+otbk8GsHzpPvDlKIOAy++0AlhINDqt+UzqpWWP7rK2oTPJN3pBvjIjzS/gkai8RK4FauYvH8KzDipgn47EnJnAQ6pfs6XAo8ZDLx"
    "Dmt5+LeN/zmUN+U9C4JXrlxOvGYW0vLkgPbO6aBowSuVSgGXZeiheLZZ+nKFu7LmtunTrqMoFh+mSmAy34OgqGJC5kwF68F8DgxPFGg8sEum96"
    "Eh/F668ChxkVXsW2xmnapipLnnrgimjY6RA5kgLIOXFYTOR/NwlviyYW4rMlKMADla7l4za/MLR/UG1b+S/P6yE1zMX05/4PkZjJd05cnF1Lu6"
    "PoJ/kiIH4nNsopzUAmVRg697z6QQ6FuosQyNt+UBxhV/mjneAAN5y+oYxIsyOT329Rx/YhQpFav+qn1bn4rklLeg67SsFTkZBAIkjZcdAuiufA"
    "25k4+MRWhOXd8Hr1diU7W4lOkhN2sP/k0RVHdrs8q/SJeuRFE/57Csujz8aHtOvih8r6hsoE+icbzMeeurX/pP3EbwbtNqbIu0PMxER4AJfvkb"
    "bBcPFgmBwrdDBbYI6pRtW5ZPc1aYOzFOiw2rbPwA3d7FBAyaNlvXzZ1qaPDpcfR6f4XLiLjL039DZz1mjY0pSCyxYqR6au0r9gx+EfI3dW3bYA"
    "O+s76txuty7Qy046/DJxxORJnwk/Ec7eT4TJNNYOsj7LJ5FHASZxZ92zQX1DxkGZmrliYG6j5LZGYUvAVJFu4jWhioDpwgnAEwNMTgYEezZTkh"
    "xd4xAywmFBmsJGK9/GR1rHMQJ681LJ42y8/IroV5PIf23VbWdfaVZ7hCBj8sl3EmY6lMqNYW+UqdlDgXkLl+ewdPsW6g1Wg4HLW1tB3XjIAUwl"
    "60gUUOkBYdTa2x23NqwdMJA1hlwzJYDclP8z/nfUrTCE+0Z4xnmrCudrojrAFBwWSP45FaCnIjYcD+M5u1ee1GxgvloDvqqelhyKrWRSEnVQDz"
    "zHQzfCX5DsC6vnkkxm50CYiA4qM8nVcuuY8pRnrIni6W36vrYDMCJf/StWqxaIQ1emT6vRO8v23mMRGz0FYTnfTXs8hmdIezJiQMz34T9dmuXX"
    "zN3LWth2I0WOOmc7dQ3MWD3jS4k81qAAAAC61yC0rWaGQ/3EcptXAt7NR4+4A6Teqf//inC2sAZY7ViPViUZmsk4EpXLc2x5lfvaBhXwrctAp0"
    "PsnA0nvp+ijNnqFA4hHFoC+pPf57XgFdy9hT6+W58fBuv0OASY22com6Io4f1Hkf9cUEh+lv0miBPQFV/jf0Li6OKDFRumIvTEHYGxifrrOpLR"
    "ASmTuSEXImRfUtlIg5vJ6aRo+bCFjM6Jy3WvtN8aA5yITA75g3aSXZsELfV456wsCNMphgPgXUEZp7K8UjWLc27Az/8DocsYaPP/V7m1ksRJgk"
    "ZLZhC71f+Jvw5BkO1gYSYI16CGdHfjU6hX61fhBYreUT+tZtBpdj/jGIw3QNcnXUkTkf9rHtem7d9kjIQ/9SgihmW9oDKgquDSHkBjJEBDmpzE"
    "0X4WA1EeFpPJc5U9COaxfo8nAxqzy6qB2mZHG7nnCSgYqN/y08kfLtFLmjrE/s/IBcnaldbYfiGi4qCWUF8eszRkQR5ic6u76Ol4kIWEYK0ddY"
    "bhez8mm1sCH2ExHoT3YpME0hZS//rL343ucMh0cybAVQVmAzcnCf+zrM6/VnuO8nJJeUmPrctLcDNQ/ApQAUDiyZDyY1OEZSRXbp0Gb/dCVF/Z"
    "stEuTEfyskLGfAfYgacEGK3/1xAgW1Kg65e+owTFs1tg9d5ruJeLa+O4H8JB9SvRRR84SZPiBRuUtBoN9+s3C/chrML79GgLNKTU1BGAX4appm"
    "mpI9xW6uRzV2eepfekkkH2l1jVPaEpLD8k8xdUO8sAZlSXQIwOnuQjziKXb8ZOZs4VR1K91qaOibENvd6Kg357oA4GvxgVLJADgBr5YTBuX/+7"
    "vFzONasyBPRcE6oFXpQttVf/jG9pejsbf9l/9Ah0jpTusHIoNWIcPwmcHZp+18QA83WJOBQW35NJTOfg/lrS7LO11E4Go7faW6L0uX+Z5+VHEc"
    "/5foxaNHReqJDuvBkkrQaHWMfA9h4kTBknPuz3+81pult4GZP+4D00152jw7mOmy6GlLsfaRVuCpAgDk9jIbu5KYNHjAkHMzMvCZIQz0Ftl1QA"
    "Dt5JosIfQszUBiq0Md3bLbIyYVnN3wrAovRUD0v93n2HiqVRnkFgz6k2b9Eu9ePll2zDTx9NCeyGXIUzW/tW0UuTLRzDDUQjUCc9Ty2fEOO0fQ"
    "iCUQEwbrvLIhu1pcc4Xjvgaq9ROeEYG64WR6mCA74x/naFW6UJlzg+C9Is/g4p9Oz4ECGKckmBN1UmV3q+kaJk9SEuz6daRAtsGvLCrl3zCPR1"
    "kDSbJ/xckbKWQiQX15sOOO/h+aikZEbQxybuBRV1d/ODYWtjReMCvm1WPxTMGfH0+2y3vwM4zAP7gEtrEHnQZZbgKiuhuSloKGfipDZxMQUGWL"
    "pybgRcpKslnC6ywjmyowbgzblGnseL4/s/uJzQPZQjnnkzO/xkmnOqqZ7+ogffsAJFQZaPR31DUS/S16fhIwzBbm6p7yt5qe3HhrZqAYGTS9GK"
    "MYG4nM+VJ7yEU43cp1CO78LADkou2v0GHgKY4hIy4J+mQchYXmL8IZm+ZQ5B06E/+ZDhFcAVv4I1VweueymX5ZDg6U9C5qPfcCmpZVugG9UbEy"
    "8ZZoJ/TSZ8F36YVSTbvSUped98gou4Amd1aNj3u7bXEuCIzPdaYvXQLbaQpqVr/fDD5BZwB/jyvNFKBLglJ32bmcec9MmvejU/CHRO8qh/XqNf"
    "/1uW/1pRAuAX/JG4f8VSMvidLGE2H0IKbzVxSC6dbJBmrwn4iIVwLLUHGiYx24CfQfQ7TwzT0npKfu6+ZiwR39s19wQxQhC9x8g3NKgfS1uzeo"
    "2hrgPw/kATo9B3gpzK8cpWXFI8oOV5shd1P7+XH/NtEgx2zrOiDjgHwY0KLVkWuDSPxkaA/7kPPI2YvMyY79v8EocoyzFqwOIc65JxkP7ZorNs"
    "Drf9eNqt14OYrfLopY2ZBJEM8jnfWE5Pu34eEvKC9Hsqs2+us/y54gMwDAcCBEJDvXu/5FCuur3r/Rax5JF6MqsoPmdCeIHql9nhRF57WX2WQl"
    "8Hyp20oXTuy17pVr44wu2fr/GFHz/wH13aDBRw/2u9gmDgbIxrfebq5Vd+H6BwxjBUCHBPqf70GbEJ9GtmIUQfxIGc3azWzUVM+Kn9iGnM/+3n"
    "F/aP+zrGWY1nVHXZCRsGV4TAuKNxuT2NOCfW//8kMSTW1IU4n4qK6saToW6lV5ILUZNTXiGIBXpxsitALutlMpzYPQ/Uq+/U/79lBd9rvB1cJ2"
    "xs/8BKel6s/nEd1ZESCz5mfAOfzBvkE66AsBeCPrCHddFPNaMzloka15YzmQCF5gbk234oz663DUDsXdUscOin2cals+TyLqxpDsUI9bMl2h4M"
    "zOA9CXcUfzWXvj+B8FM0JzIRQKwt6ULVA9BdCQxqeyXdkRHyVYyx1QNKfgxo0mR7Ax8guKTbH9gkIFKjTmLl4MqfB8FPFYgAZOTQU16rjgS4tc"
    "pmNj3LTvW48zB0s7lIX4WLKDyYHyBiPAQZmy/0kYO2rUXlPOL+vEeTTR+2ujhw/CKyvnRygYAJxfkvgZUAmpJ36ObxbXqoCFHG/J0WnUHGqWQV"
    "v8y6pHdCC+EpHingg7y9usy787TIYsyQgOKTGwLI4QehTASbxEFcTHvB2b9Yc9ztoKRkkAVPNhtEYzql+rC1pFEnOsr7f0tV7n5xfoWZ//WQ7A"
    "ZAAUDyFdOT08tlYej8RJKMTl+px4DYnHBfkiHTyTf46vaiCQlngjFq5uwotCps0HwsKkhnqt4mjsA2KhyQsxT7ACBcSKSn3+c+zfffNCx6Wmxy"
    "INtZMD8OigQ4bpBJHnDIH/cK0w40kU9kn+/Hwrev9fv88hv/6/her9nd922SDjrYJTb/Xhp9ywBiasMpc2UlmtyV3RnJt3zNQFkQ712aBFeoV+"
    "zLwTADOhhTFuy4pbgd47hD9cnrf1fpWFoHHUGrkWkMxLnz+0wDoYJqWTm2oLkE8K16KbAisuoQM5pigd9RF7z6EtQhhxVE3ZnzdfZosiBuxFt0"
    "fEad6eZHZPsM2Y1K5SWmH8x3/vDd7dZ1KNDGnx0EIAZYlJQMeIwk2qK54a4y4rMgTK6AW5sF5EjTVcejVT75CAFwrXphG+TBBX/ukgGE4vgRP1"
    "M/zyt+DJ6cCGBNrY1V+Ny5d6qfCiJHQzQd0Cwxjl5vHKVB+OU4T1L/MSGW6LsodpgP12x+HD7yL2fdtXWELgvSREXkhynBcElKLOxyBznnszBu"
    "CQ/DSA4hoJbD8qSCSB8Yoe5oYkjFivB7Wqh7jbT4yadfzM74W/vRLZeKc5AABm+2X/9YeoS/CAwqurO2CNDgCqdgO0Wxwf6XxB19erx4Q2SF/j"
    "1CoBg0MovhC66Xtd/P+/b9Ia9sx6obfA+f+y9wL42JdqTb2LNWpEdzDmncWN5cX5OMpPZCQQrmwSkzoznLVhTHLQaFArfnl/deYBMV8x4XG86T"
    "Y0u94SDx0IvN0zUQatPg3ArpDxLJnFQgZn73MxiY0DImphCbBpiBqKDa0gB0Kpd1lYQ3onqgvaP/9Wy+9DMW+vy1bm8E9ZdE71U67lh0+lLQgt"
    "z/WHQ0kYTOe6DVBIjr2Tv12O9b4176epmJA2fup10RWcj6js9r/IkGPrLHeITYGkzXvSgXUpP5O6JdPpWFu04+U76p9w8L7lAR/jVM4RoSmUNX"
    "1Xy3xXn33+Hiho/l/76A2sfMP4C3e7FwsNsAr6FC0WnuVhk59SnSWhiNq3CI98pfQeSGyLIKQKf5f5foPPK7437/YyeAkJXLjjPJbWWZ3/uOu4"
    "Pw6erZM3UyehzUySnXdjSg8tj+8QLcLmOaU/THAmjoFLCHyo/7Bv2IaBWMFVzVtQ0lpqG3+Qd0sFX8NB6+DnnNL/kQflVlVdFu+LknW6+zqwBs"
    "scVhTsO/5u1cq44W4PjeL7N5XhCmggHn1ZoGz3aLnnFj8CYrfRQAXfunymmmnwfGG+M+znu5mcykTe0Rky2ZANhdpc+BnPnQ4FK0Mwheapc4YI"
    "/+P6RhaUFixCCQ34ovpwHKq3VRVZT5v3Lfh68DKOY+unBFeBksWjcFMubgu/mcg80biQ4E/YDXWu6DgyDZf/EZNHduEAoIpGl2/v3j8p8v/XA0"
    "yNe8F8ApqFwISUUpPLV2TSGMsjwKfN+5b8PXgrCarHRY7eJHYyfhIGx0nHosAbG9Uf+6AdPOF82nGaqdoyoQPKEfgyNmmWvdtS8NDSbduVBBkY"
    "ELZ/9upYqKv+PszIe1c74fadc1+cqX/Z9TTIglnNRUpGh8xRqlWxzhzJ1yEAC7ZpGmr8lw3FYhAvuU1O6yqMKrSBCyZ3dwUssNziihAtYTPewS"
    "il5Ew2hETfBCg10zXixiL2p7KEPyitwPOTTRAzeRSK4VyK2Lf7gkoRAQF3IVZldj0elNBKIQKzuyogRU12AON8CUpxHmFnd1U7fuQnuV8XFwiy"
    "2GK7BqnZIW79d7t9klVOLlVzgPNewRZFm+xaxfqur2I0/UVR2YXZoMl+OohXe3M0OF3ZW5I6K/3FlRzNTyVQ3iuzAfp3HOM1Gyc4cyg9kh0Ltm"
    "RgPmxr9UkwhY5hONme5g4MzsIAmvIcmXOe5U95YQo0S0sbV7mr0u2pW5eThCbeu8XYu+M61NgZm5sBoeJAqCah4DpoTmPrpwRXgZLFo3BTLm4L"
    "v0Ri4IFV9oEBNbrXdBwZBsv/iMmju3CAUEUjS7eyMoTKjbv838oK7z5V+lxgtXvYc4dFxDRYgz9BkN5eWXtT+JRNIEZXE+DJckwqDFSZy3GXfM"
    "CQD3dVO3XCImV8XFwizdYL08BhDJrxTlzlaRM0jeMt6SHzrMkOeuJjNVO0XhloLiJ6xEQZ7+zEicDPvq1jkLYQE4WgZBikf7YiPbqcFCICd+u2"
    "7AsG8VUyhvdCkMNQRB+TNVeQbm11Fou1+O9+P7n9Ndjpx3dNn97l00iU2JMBYeRA5eihwwSfaCn+I9kE/gMVTb9M3DxGav1wnSRURob41KiJ3g"
    "qbcuSrv3cYMA+zwqJcSNV+itozF332KtAG8N6KZiZWI3S957CNqYCcc3PRJ1fv1IQpR2pVldsm6BOu5hkYVIbLVcUsdBska5Nt+fdDTtIXJnFI"
    "iHxRLc2tZ3j1rqfBd1dqovRIy7EYLa3LruO+9IyXLJ75zyDBqwtj8NEsb2ZmsI/Fw8nRdr/a60dJqCllhucUW1cUiJPc2K7xWtQgr1XlNYcBSM"
    "LcDHy+Vsuw+DG5/mDg0YdkLzyBOm2jd7ecaafKrzSz2Bs4K+yrPbjzAhWj3gTxVLAwXxK2mF6RvtUnHF8wTGW/YeU6YAcdQJHhpxhZwwo4/Vu0"
    "+qZQieerE6v4HGZ/akoxw+9tJHYGXyxMpw4QvTRYHMtBYv4RmAB1ocumye6BAaXEhgDAkpxUS6GAAgBg+R/bfUgAAAAAAANo1+AAAAADaR7oAA"
    "AAA2jX4G2ucXZgPVeo0//AjTqMEqNF8tWvUYXE4/ooA4D7gd+g+aHDgQFvAIYAQJKcFFEBgAIAYPov+CsFIAAAAAADcdAAAAAACHLXFr1imsAA"
    "AAAACnQ77b4dxa98HBhx/ywFmHAhz9RgAHWhrqas7oEBpaeGAECSnFRRAYABACU4IAAAAAADXXwAAAAAA13LAAAAAANdfABdywD7gd6gQIOhzo"
    "EBkACGAECSnAROQYAAwGAAAAAAAANx0AAAAAATcpzzCYNdsuYV6nL0+806ABB9gAAAABd0O+2+5nvm8eILetsaYS/Ualy4PSfAAHHYQHWhraar"
    "7oEBpaaGAECSnFROQYAAwCAAAAAAAANdfAAAAAADXcsAAAAAA118AF3LAPuB36DnobKBAbEAhgBAkpwAUQGAAMBgAAAAAAADcdAAAAAABXJwxT"
    "WAAAAACXQ77b4dzuHbAHHYQHWhraar7oEBpaaGAECSnFRRAYAAwCAAAAAAAANdfAAAAAADXcsAAAAAA118AF3LAPuB36DmobGBAdMAhgBAkpwA"
    "T8GAAMBgAAAAAAADcdAAAAAABXJCSmQAAAAACHQ77ANVbfgAcdhAdaGtpqvugQGlpoYAQJKcVE/BgADAIAAAAAAAA118AAAAAANdywAAAAADXX"
    "wAXcsA+4HeoOOhroEB9ACGAECSnABRAYAAwGAAAAAAAANx0AAAAAADcdhAAAAAB3Q77b4dt+Bx2EB1oa2mq+6BAaWmhgBAkpxUUQGAAMAgAAAA"
    "AAADXXwAAAAAA13LAAAAAANdfABdywD7gd+gQKqh9YECFQCGAECSnAhLoYACAGDUA/M07IAAAAAAA24KEAAAAC1uSdm3tZ6jGi4TfOfIjKfsZa"
    "MGdhl/r+3p8Vsif4uO+Swst7i+yGr3Btq/m4AAAAAebWZRqeNMU434mL73lRUofKAMuXH3z8BEAAGCil1Abgp4AHWhraar7oEBpaaGAECSnFRL"
    "oYAAwCAAAAAAAANdfAAAAAADXcsAAAAAA118AF3LAPuB36DlobCBAjcAhgBAkpwEUQGAAMBgAAAAAAADbgoQAAAABG4KeAAAAAAHb2DPOdqvAG"
    "4KeAB1oa2mq+6BAaWmhgBAkpxUUQGAAMAgAAAAAAADXXwAAAAAA13LAAAAAANdfABdywD7gd6g5aGwgQJYAIYAQJKcAE/BgADAYAAAAAAAA24K"
    "EAAAAARuCngAAAAAB29gzznarwBuCngAdaGtpqvugQGlpoYAQJKcVE/BgADAIAAAAAAAA118AAAAAANdywAAAAADXXwAXcsA+4HfoO2huIECeQ"
    "CGAECSjABRAYAAwGAAAAAAAANuChAAAAAKbkG8d79BE2piQAAAAAlvYNHh/sgnMABuCngAdaGtpqvugQGlpoYAQJKcVFEBgADAIAAAAAAAA118"
    "AAAAAANdywAAAAADXXwAXcsA+4HfoECFodCBApsAhgDAkpwAS6GAAMBgAAAAAAADbgoQAAAAFG5v/95pKftXbJRQzY8Avu8/BR8AAAAAF29gyB"
    "vJeRw0WdPGlwYASHUjKsTCxm0gbgp4AHWhraar7oEBpaaGAMCSnFRLoYAAwCAAAAAAAANdfAAAAAADXcsAAAAAA118AF3LAPuB3qBG/aFFwIEC"
    "vACGAECSjEBRAYAKwH/b+j0mZAXQaTweJsD+p0T7HmfKP9FwT/jPktga5/J/ZxfkClp9I+vpgAAAAAVVf9xG//g+SntvpJRVI4o3X8fWFeyL4Y"
    "+pInBE//kf+mJYfDZzBDcWyJcgnvVjOSCY5eqtpaf9WGjriOqzPhUUHwKt3tbw4do5JxMr5podmenqOvs273Af/1gpTQdAZmrnltMoHMNeRXCG"
    "INIL4u6E94fBNVjZzPDQCz+bFm3IKYhwaxVkPwy/ondj+98b9ZLQkxBkVGMItA+yQwg0NB+xVEoL1/yV1M802EHFOdMr/xVAyle3tLnAK46EoQ"
    "hqqyil2lI+xDE/9HOk1iLdQCSMWJW3uV1E0CQzQcMYaQveCLmOIBs3058MB/mEZEKH2E2XJMiCN6UdI3FusgC0fwESchd+MTqwATKfv6krBn/h"
    "D/GoqBnnHjiicWaABrnTFym3SF0kB8gMNNxJuqFxKDH7A4pxbNkFn7TLEWH04Pt2dhrikGAJ1xcZH6BsQoBc45GyKFE9fdRmqYtj0KgSzR3VPR"
    "VuPn8/Kd/f00Zqu4qJkwVnawGMD9BhvHvP/2rmdU5E/V+YpLS0RZ2M3YXlW8pCyKWrsbW3VhscI6omGnzxzbrs7n3Ar1qfn/3BmmdUlncX6+Gz"
    "hDTk9hSStwEYMEFn7SYUf09qyBpSR6AVxEKwTzapqIP3SQf5zXV+ZvJ4ZeYccNGoM6qQvuXIwmHcRWOrErClS873cwVwgmEfRHBwQHf1QmyMcE"
    "tlM1b2kSMgkzGlvw6WW/pln2cgdJHaqodurMhgLILl5H7MbeKT2FX4hsTQyL4jRRDhkIdIQegB5nBZMMZ4oGGfWJ9iz2JgbKaCvXvw3gEowdpG"
    "Ipq8HWi8W533nauJhIJjzAeWDyVePjjOG5ZdaF5Lz/3vlOCcXZ/ZZWHEFpZ6Wjy5l8B19X3EPWw/RAJj8ug7NXsMqk8lyjCYpYWmy78gOqnDqd"
    "3XqPANG5YerQVq51iLE8PepLdFdmqz7xskfFGVbYHnwtHQ0ISjnPkXDeHpvcq+8hs7KFppuXCavRgF3z0nS9UwZIhBWXQzCvKeAQ81IsMo+yZB"
    "f8ZqLgK0pkFA7J77LelW03fl0KPjgdDJsYhQC59YGC8E7As/bTYQntiXwdGSZ8dLTl9BOeTKi2epO2u3oSvf02i+zKpSjiDuRUCSN5Lo+hV3N5"
    "rrbSBDo56o/mYkaH2O2s4Fs/XjSSTMD7afJFAPlppAMxIfhwWkiFfg2BpY1dDlk5UdEsz5rUsSyhwQemouikKJV0TwjbcZvRxeZ/qXnD1oiE8l"
    "QS32GVoy9XnLbSrF11s2pbZJxXboAJSQ4JxvuOhe3laDVuqMD4Pk7Sdqs+pnDmMxX9RIBnTAOl+8bppQoUq1zyg2i4qzJvd9FQMwzZruukEUUw"
    "PG2VQJYf3NRQwyZS2WrIT4TzDiMgyGj6mCdnM0CBC0Ol2qeaqzOLZsrNh65r9f1NGm6vrw/QXUOeWmaP0Bx/HC6GNC49dhrdXLv/UX0EbDrNGq"
    "ZaIWz9MOHxHXA73+UbQnk9jcgsOKIerDNTnX4QJ5DXFZL0an1YIFSPhfGgKm1FguNwX4naPhUd0k8TZqTQuyH1LDU4/KYXB3yQBiNv6w1C2Q6j"
    "3O0+AEb4U2JSJp6CKIdyYRXjdWA8k26TKnGIOPRKrUhS26OeicbDM9LRnO8AODmXu70H2e2u6DGxDcvkjiXdGzmK+cxZMBU0moEfuX4kgQx/rP"
    "1pAIsQXOaecFGavxy4ck/S6bCbi6K4OByrAhLd2wgWUo0jKTB+8mJncmQO7uZYbp30OqjiG0v9uPYdayQjKJzH8LCsVTNNFE7DRmeRceJaCkwB"
    "He+7XibUUuJp5j43Gvw9wAc2wRdZ1YAAAAEndUjsy/DTtJPsLvL78L2TZ8QAAAAA53FqE8LY8ePHjx48eGYHdTibIodaFBM6ZBMO6BAaVBKoYA"
    "QJKcVFEBgAFAcJGkAAAAAAEFf9wKL//3f4AIzvsKjsY1cEKt+VFId4LrTMTkEj5CvshPnNklxWXbTVa4RXjiHAnpdcdk6WZrwarKdNr6vQ3Nhm"
    "EcpWYBEB5Wh2NJZLx5DocQPQLWvsxd4vveNgC/tgQ8ecLHnBiba6U7iCwzetFRGDNhUdjGrghVsAigbHRle97UWoA+88pJvBqmmzgVGNL8utQr"
    "R5oe226ExjjDcle9U/ofulX7y88XnNPoaRUT2OXx5Sy1uR2dsq3TwGkRSnC7kbZbiRKisu2mq1wivHEOBCSY3ePuMiaHrgXr8YcytaZ8brIoYh"
    "GSf9GqfOwsdJleRjuXqOweYpD4/FOMDmycQgyv5fqAAAAAA13LAAAAAANdfABdywD7gd+gY7ahWbeBAt0AhgBAkpw8T8GAJMB/SaQ/6Hbd0cH/"
    "b+T4/xP0Yn9H+fZH6/ieG/Js79V6jY/sHfuVGnd6STn1HqN+4QndfSPKdxR7GCLdHLf7R/W69y+xZ16vd3twY+63Q5Td3TutexjNw5xTGnt96Z"
    "rW94we6677dxHzHIPkXa+GcUjcL9P0AO0frsIwjH77Cwv6g+TljpH6tbvrsafReTdceK3QAAAAABTebbEx67F7hdvfhn4XXdXALVWanlKbv5aX"
    "d8HBPn8sZkpEj6YKPh+9fydg/lOio8XaKxYUGIO5o7isM8YGbPM40teELGqOjuChIT2abdq8/Lrp0y7P+V+KjuPlxejRBHS63+1k6MKccF5bap"
    "WXrDVY6UNrhg84MY6Sh+BOlfo0lD3ECQWj1UxpzMFhZpWTS2MuWdyJLJ+h3iAskmxX8g8iQEUXbmpQtkk8kf2NixLkHokKziK0KllTuUWeX6lp"
    "TZePGeSwY6riiZloS1jsAVA1teO5na4R1sW7GouqV259XeXZAKsZImmyQRddOK/w/azgZju6eeJKsOVOzTiTN3H/zPdS2MHQZeufOh+KohEo1N"
    "921iGYPiKPuMz5bOhspI2jLdrh8hIhcqOisMa9Vog9UWE8Mm1M9InoKXIYqn+TDNmkuFqmC4ejJ4n4MC9GZM6vVO3NjrOLNfL3SxKeW+PqAdpP"
    "mZKbRE/2OWPtdE1GgEt4dcj4cgCtxQddRB5TjY2o1AiayNy12w38QJZZkeL32Z9ijVGWqXbcVHi7RWLChHECvEZIaikn69TtS1vX2MrXv1iz27"
    "bN6B/cT4jWP0esYu+dZi5ijbPj5UJLmC0dU1/kyx/8qStjKp1jixiJjstdeqIP8QSJch77RA2ojEdVacl0NOL5h95QkAlDBdJRGt7yBghTajHD"
    "TdgG7mhIhMxLifMNWeSQGYdGOCYHL4Uc0RrH5JqEVqsWmhzkg8ziVarXPTKJyV4KZahKc7mOecaJcUXIhOtgz+fNY+ajNcHj/A5JPFgSTPbmZq"
    "mnEAIQeRTsQiBRVU+aJ+Srw55FFcobFljGXBUyTQ/FXSAW4qjWdBHFiZ07S2/TAMiSo500muNJF7JJYLfmmVQADiO5H4e+ULca768Zedg1HvJn"
    "lGnosDAJnWphqcjJO3wmwjngvxqocxPaYLOuddqULJ1kO8udbZKcvPchcIgPouGScd/vm80xjBn7CYL7JZd6XgKWWh5u7pQhz747F6uRpWBcgV"
    "ZkeL32bu474NcFeEtgJE9mrLb2VZr35djEi0vWuGLN2Kle/2OWPtdE1GgEt4kM09VgOdJamuL5WX51yF4BF104r/D9rOBmO7qfDnzrRhgSW+1x"
    "O4w0djkZ9GM6hI6Rqw4RC6T2zCJ75jES70W3QcuNOFMILLhMNtOgy1WcHO+PLBxPXNRk+NcmKBb4bE5ZHp99CNaY6ygDxlDUgDlqpnpoxJaaGl"
    "qpyX95W+bs1X86kXdz/5JtcZvR2M5Fu92zi+jNL6hsb3dYlQB6d8J70d0tabJhHQXPzQH8BVsVTCxqjo7goSE9mm3avPy66gdyXmpeYntNAqc0"
    "aII6XW/3Lg85eWHCu/1El0FnQj23+TVeFYyU3naQdkSilCxlSc/KY/Qglux2XHPom0Jx2ISiii62K+CeBi75Ml5taq2XV9n2FH2mZY9ggstBOq"
    "aTIwsKXoNBUD00vgb3PDwGgT6CDlRPMWknI1UZZMghlIkyvDsDj5DdEw06Y6O5FNpgIVmMN3tryIoJHVGHlr0Q6QUAtWkUHMyWIQe6ZvNhHjY7"
    "yhCjgowkzw6eppHFT6g6jdd/9OkN2Vz70IrEKXRW+FVUjWfaNkOsMNRpmAc3eZ2twuhlV7vbw47MidvzgZI/xdmkKdAhn22kz3K4K2p6Fsb1NR"
    "7Zsn99Z8U3SW6R4qgW3RBQN/da41314y87BpvZEVC/mQj2MGYUhHTGBy7udEbRq4h2juChIULscHQZeufOAva6ZGPBVTXjUh04SqIzgJGA/WD1"
    "ZaSntR3oJhnw9+3E9AxiGgN3RDEaOjdgTznAuF05ujY7HQdXr4EDX0cmOjhIRVYwti/SpsnogkzUVQaZBGutUu6jtZslDVaWDOABu87NU9QzON"
    "i1KU/HBHotGQL3a12uHOYRgTcESrIkCGOC3s6M46KODC0gPvESX/VBHwTJ9Pu/VI4dNnudrBnQJ7zvf2fi/l75nqv26aBzB1Emms9dxQ37t6/Z"
    "+gzK+1ixAC5AGzfw/w0dNCGfhlTkHYtyNq3Ejd9ZZEw2rMV/+KQ1MxMUaEBufmuQHQjDYJYXHYaxgMh6MDvG4wzi7foJfl/6Vcfug7yAjya5fM"
    "Ilsk7vTQKuAcbYFogkkglgppgd3huBRc8U6guaxeapPGMvVRbWRViNCBpqyBKFjKk5+Ux+hBLdjsuOfRNoTkDNMw99Nwqo656qY05mCws0rJpb"
    "GW6GZ8/4s3YqV7/Y5Y+10TUaAS3h6QuoaDWnpIiTMQj7pA7QkVUKHGw17ObAjA2WgE2A2AHvbFM5hB/KdFR4u0ViwoRxArxGSGopJ+vU7Utb19"
    "oFdTmdEAZaGes2+pBIgmZBwaB44ouuyU32/IJnNXc6sYKhKXx7CZ7z+c5jiUKPWMXfOsxcxRtnx8qElzBaOqa/yZY/+VJWTX75C6B8dUIgV9a1"
    "VEJDhRy0ax7APyZEoa8a/tUJWHJyGkduKvSghR4kQK1tMRxmeim9xb6yBhG9Sgw4SgdDJymHVB1/AQwcYLdzeMAuYKljcmcl2TIOs2fp5sODPj"
    "cZzdEAf5gPKyHlDnWVlCI57pzJe/EMKLgXG87UksTQSTybHm7eb+/IlSaEovVn1PfJa3+Gri8FoQdZWYHTQKuBvvtNbgJAWtCg4IWsspRx0wcX"
    "oRBn3oHXeHIHaT5mSjD8/2OWSpvOlu/s5Sb82VJNHFYDhGLUV1M9uZmqacQAhB5FOxCIFFVT5on5KvDnkUVyhsVOLca768Zedg1HvJnlGnosDA"
    "JnWphqcjJO3wmwjxFdaFyBRPprktTXF3WUSfOu8wdONYlfVYse7Ath//Ow6dX8QEo9IcESi+rps42WDjqav6oaHXBMjhIVOBKp+ziBNhxivXqC"
    "CY1vxrMCmWSdidQrPh+qvnTN/mEGTAIDu2NGy4Ya7hGCm96bd7cFVMwelEwV55XXKSlNb911AAtve/Kn6wf1ql3UdrNkoaw2h0rAcZ+H3bGp5s"
    "7NfH+YR8czljt+bgFDMOa2fX0o3ASrWksJElfsEXSxwO929ho8rgeSIHWt1WmqGZyBJJO7A7gxxe81zgLXQBskylU7CkyzPNxQl+GUa5tFEftn"
    "WVkAbIODwlrOpOND1c24YMRnYKu1JarkcXuPMYBUPP3uPXSom9ureyrNe/LsYk7RTkCUcQXF6d+xAnnOBcLpzdGxbyChRCa8EHShNR5QaKqL0X"
    "YVY9gJHOPhEk6dOu0s/OwymI1hRRNkML0ncrqK8bI1aU4WK57ZLttUf2EUu4wyEpu/lpd3wcE+fyxmSkSPpgrTfYo1Rlql23FR4u0ViwoMQdzR"
    "3FYZrPTD7G+BN+51mLmKNs+PlQkuYLR1TX89dLyuMLRPaaBU5o0QR0ut/qAu41suPBJ31FwDry+X22QlCc69KWQ+f1s00YktNUFEe5s+CQXfou"
    "hPW2pB9ZW6GZC04pTlJIJYKaYHd4bgUXPFN9953lVtXXgXgiBnvuDBaKIYz3PQZq9vNZGE39DQvjnTrmDqOJvemDtVGxZN35mx1Xi333LXrDqO"
    "nQYNZHImXLRrLR0Xtp5VQJW12ujFi/L/3ps/FS6QbPhZWSPJPyxYVX8oUE2b4/GAPqX/PVTfmrV85/s/jPgaa5VsQVSj86WDiMoTWopLLEUOgN"
    "9ThktdETnP0jSIQq1UFhnQhKAb/PzCqmFPC4RAfRch77RA2ojBRUwTdl8ehqZ0ChWZXbTM5nlCIvDqCSnglElALc86+3BNYUUXIhOtgz+f31Y6"
    "MkuNwrdcxtP3ntavkaiVqDzkBIAstCZljrNXjAhIGucFSontbv24MwnIFhzNs67RtBrT0ovJ58mCoRVYRyI4d74I6Yl4UeAw55FFcoazfB66us"
    "LLjJE02SCLrpxX+H7WcDMd3UE7FeTUTulKJcxRtnx8rojwxTljx86I1EM6nlHrUsYCad7gGOJ8I1sLlhb17AY7cVWxruFjz2rhsYF6opN0DUhT"
    "2kzw3kqq33pwjuba09+RmgKddPU0jip9QdRuu/+nSG7K596EViFPBY8WHyvPFyNKFHfPH1/xYPkoQWAxM7Cbtyvs84PVZzdxx5lihBBqZr7f6M"
    "06GyZGFBN7QRTuwRdLG5eCoX4MfSxGDwiSqyUlU3wVxtspgu9WWey4+N1t6qIAN9ThktMNWr5cZ+zeLp7DC8b28yDU33bWIZg+Io+4zPls6Gyk"
    "jaMt2uHyEiFyo6Kwxr1WiD1RYTwvK2vq9a4Ys3YqV7/Y5Y+10TUaAS3h6QuoaDWnpIiTMQj7pA7QkVI/Zyb0BlraXd8HBPn8sYbeWjjCVOWD0R"
    "RFG62FZ+VJyxW/Lm1xRvpvRfdSyEIK/gKKSTHwu4IQQdzw3DuXnl5+BWL3YsGEroLfhBkvmPfQ1qmCPms2904bVIRJuH3B7mASAP+g7ntrIhPh"
    "hi5YcGemjElLbvQ0s1DEGTQANMI4dUvIh+nk7XiYI+yWtfh/uwRO7Bn0HFPMP1OWW+bW/ZPTM73QjDYJYXHYaxgMh6MDvG4wzi7foJfl/6Vcfu"
    "g7yAjbdRt7lTQjXA4HXrkGz43gK/Dm+ug5OGf1BcCd2pi0QUrO8H4f9VnwX0zFzeMAuYKljcmcl2TIOs2fp5sEDxIgVraYjjM9FN7i31kDCN6l"
    "BhwlA58HdtNUHzwC44A+m7vZ5vHsOE4vyyOZJgB9H5LNL4irIwW7L1CHbY63yOk3x2cg96WegGCSJK8SrPQHfGzF9XTZxs5OYURwl0vSUgm7L4"
    "9DUzoFCsyu2mZzPKEReBLDqPt7KpQoEQtaIePyFvXwsROXSxMn6HeICySbFfyDyJARRduafV53Ie9FhVgL8KwugjFQVoW1nXJ57oYZLDf2mxeG"
    "t+8hqs76gjVuJ1na+2F6MtZ9mOHqk+g1ps5RikRK3UKc3tPllH2521zsztqgyXPQO+8eFuehzb7g25rVr1fEGMBdyEA0qXr8htJs9LiKtDEoq3"
    "6cJaMTaESutxsXWkbSWBmIL7c3wjvxfy980rmfZB987dCeNxnN2kMWL8v/HEdTU5GKr3QQ4LUHYHmz/0Dt7tT2Eb9ke9hL+3c5thPgpM1NB0iZ"
    "PKYazcAwbv+VVElynIKu+Y+nMGl7/dj0Er2Z2UVWxYvy/8RK2CzxKjrmUQxubTigYHD9+NuFSUDQd7q6wsuMkTTiVa5JW1Z2acSZu4/+Z7qWxg"
    "6DMAMnYC6VontMFnXOu1KFk6yHeXOtslOXnuQuEQH0XDJOO/3zeaYyEJKl8QTsH8ouZ2PiGuAriGAGmAfvFBTC28+Psw4ZVoebu6UIc++Oxerk"
    "aVgXIFWZHi99m7uO+DXBXhLYCRPZqy29lWa9+XYxItL1rhizdipXv9jlj7XRNRoBLeJDNPVYDnSWpri+Vl+dchZX/XZ1xTWwmFcKm9k+NcmKBb"
    "8mnchw+gCaP8Vt+I1RGhPRtB37FnKlyyMmU55GDBA3Yi43LbhvrOg+fC7ZJdGQB3BdZKSR73DtmXiXmOg2ENySI8cgbb1lkTBU0GbbVxIFxUo4"
    "lbfWp1FKo4EXQpfuc7/nESeTYboo2OJ8AGr9MLPFBPtLC+MMmzagok7z1Z7GB+WLXz5bdcqRbfcybVxUBl4OEmoxsOCjb3KmhGuBwOvXINnxvI"
    "RMLx2eEjZFXxMsufTXh56wiwitIfNQbkAA6zaJZUn1jF/FsUFiZP0O8QFkk2K/kHkSAii7c1UaQ83MU/+elBZrW4ElXKWfcypUGD97FGqMtUu2"
    "4qPF2isWFBiDuaO4rDKSOgufmgP4CrYqmFjVHR3BQkJ7NNu1efl11A7kvNS8xPaaBU5o0QR0ut/uUpg03tWWy2fWj6AXQaJsd4vDWyejLWfZjh"
    "6pOkEMGXE+UQLfyq3DxLPsiUUoWMqTn5TH6EEt2Oy459E2hOOxCUUUXWxXwTwMXfJkvNrVWy6vs+wo+0zLHsEFloJ1TSZGFhS9BoKgemk5VyCx"
    "Ii2jm5EV5a9EOkFALVpFBzMliEHumbzYR42O8oQo4G1OXT89831BX8eZRi5QO3bTVB8/3ghVzk0D75+uwID4QLyAOCd4kJ80OsrKERz3TmTAZq"
    "il0sSLwFOPb2sX+tnGWag9DWAc6AYlO2q2a/vCi7naNbHN0wW/SVU/MbRSjdniEaQ6/4MMHnOzJsEQNFEGfbipyH79WaxYT1itn0DQ1kcBwG1S"
    "9AoKSwY6riiZloS1lOBM7E4yqBtjgVOTadgTFObMp596ig+9Igen9l/tHGEqcsDCjlrTcxFv10aeiwMAmdamGpyMk7fCbCNQIlcLV/AUUkmPhd"
    "wQgg7nhuHcvPLz8CsXuxYMJXQW/CDJghrsJgvsll3peApZaHm7ulCHPvjumQXIFWZHi99m7uO+DXBXhLYCRPZk6fc0foDOp5R61LGB6JVtdFmj"
    "zwrTpGZZcBErC4qtjXc8RpC3RR/4O3772g1AXe83nsATzs2LFszd4LiS5YDKREN4pXIaGzVPUMzjYtSlPxwR6MpNzMXrg/uVWz6TIwoJvaCKd2"
    "CLpY3LwVC/Bj6WIweESVWSkqm+CuNtlMF3qygBsIbkkR4BjrpkqrufDE6JhMz5Bo29RE9A0gFOEkq6IpQ6EYbBLC47DWMBkPRgd43GGcXb9BL8"
    "v/Srj90HeQEeTXL5hEtknd6aBVwDjbAtEEkkEsFNMDu8NwKLninUAdrS9a4Ys3YqV7/Y5Y+10TUaAS3h6QuoaDWnpIiTMQj7pA7QkVUKHGw17O"
    "bAjA2WgE2A2AHvbFM5hB/KdFR4u0ViwoRxArxGSGopJ+vU7Utb19oPOo8EFQJR21CCM4ci1Bt3lzrbJTZhTwuEQH0XIe+0QNqI2oQD+Aq2KphY"
    "1R0dwUJCezTbtXn5ddjmq2dIutiGNq/LZQj/Ui+qy+9tIbLeRajh/gW5/rxhJl+YMhx2qjYMYWmAl04jZEgMNumM0iZHtUIJ96hMgL4EOl85BZ"
    "m1tldb+GF8B/XKXKm0TT6DWmzlGKRErb9GVjVg9teRFBI6bjuRTfmrV85/s/jPgaa5VsQU+Mamol/buc2wnwUmWEWroNT64cR+10U98lrhoM1U"
    "XCOHYzRiIUY+VdpwX4/pMwWxJey7TNU/MLI+wvwY+lIBKcAZhwAAAAQaf/qPooPvSIHqX/1JtWwG1UwVYk9SWg8fCPAUFGQho7tpbXOsAu2+Cl"
    "84vdU7brXCKTqEomq5Nk4CvZjTorH2uiajQCW8SHGbBDP/STSWzUb9CG4mx1gTHo0V/Gms3XusjXxqQPTEp/nX/Hf8+2rrJAPevSKNA9iYR7BN"
    "OcYfYyeOBsmwJor2kBUli9/O55Elf3QyfVCPlcPp8O5bqgZtBQiDfuDOfsxetR9nuwMpX8NizNufoY3Zfi6ANkMQOKLnine/CjGBnbKkyBNzUw"
    "MAlPyC+T3nfCfZaOwmD5f0NDNi7XQjvrPWYnnf5dTeAzKH6MmMxJ4msmPHFEcBTL4mFafshTJpBtBBPxecvxD5tF6n4wB9S/2QeUOdZWUIjnun"
    "Ml78QwouIWm8yMA8Gsk0/Wlvh85Z2v6Rz0wMyuw5s9C1FizOmhL9K3jEmQWKiW0wSokIm9JkBN3bYvkHeT+E5bhxzAqdnpcRVoYlFWxwdckkcR"
    "ZWFQQHyqmYPSgiMSDagveHbZY7NJz8RCnb+5Pv/uhW2B3RbmVKjIvVn1HnhaBhG9Toa2shP3/m6JKGzS2KgFvHGqGZyBGmmj6+EgokdS/Lcuzs"
    "bwi8xbVSiR4JQw5YRVr3OC/H9JoxU7aaoPpiEe1FlrWIEjR93FFMmf402X9qp+GVOQdi3I2rcSN31lkTDasxX/4os1cHpAg2p3at/ywbEbQnUk"
    "7C0Bt7lzGEc5HdFTo6TRnfTJddubjtszkcPhqLHvYTVZ5BrKFMhYvjYfCIdiQhrB0bfEX8CR31Sk5/Rt7lTQjXA4HXrkGz43gLJ81UywJ5Karr"
    "NO236LV3crQXtG54A1nn3ddX5H6cFZshPIWMTtjkyNn1o+f6eXv6PJW9On80C1P9OxvCL2kFMEe55M5SHmcY0BcFXu2ZwfWSqlAXgv+DCK60kU"
    "4ye3wIdL5yCzNrbK633kLTeWFbQAUHAAgH24lhgP11NwuHpAVO3hpLuu/S0BgFOPb2sX9WWe+T/d+VQvLbp9QdRvFb96JsDBzJG1biUS12CPsL"
    "j0Er2Z2haN+jMQX25vhHfi/l75pXM+yD7526E8bjObtIYsX5f+OI6mpyLiyxZrPXcTxKLBcFIx1tlSZAmOoeImk60ebqOlVeoZ+GVOQiOdRVSZ"
    "LZl4l5joNhDckiPHIG29ZZEwVNBm21cSBcVKOJW31qdRSqOBF0KX7nO/5xEnk2G6KNjhotjurgPqhCbsqrQ4cX3d3XS8vmES2Sd3poFXAONsC6"
    "Qq7yq2rrwLwRAz33BgtFEMZ7noM1e3msjCb+hoVyBExodDecPu2NUabFEdu2mqD5/vAH5fNwPgFU8CO4j4P1pcUhq8v36atXzn+z+M+BprlWxB"
    "UgUcTj29rF/Vlnvk+FwLUWvpQAAAAACWxxiFvCyuTAAGxztRa/DHCkdaFJ9aZJ8u6BAaVJ7IYAQJKcRE/BgAfAeCfUa914lsr6L11xfUVYfens"
    "eKQIJ35e9+G/jXNIAAAACWtn/hoUp+L3pwL5w+VQIRhGcwfqE7uHWWI4NGmJ55WYv2C84pB5dK+Y+DAM+gklMe4svy+0M9/oGlVmuBOqcHrZyE"
    "fg1wBVqH5loV9kWEr5r5k9cEJb6VUCgcMSYL39GXsAW48mYOntQekO1/tlwcUJapJ4Vzv70r1rq8Rzi/QHtp/QEPq5GMii6pePDz0LWSqHKBoN"
    "tiYKfvBe6Lq0yHW/7IxlwUgM56+NU094wvLA3JveloczLLEcGjTE87Helnei6udem4Ha1tmOdHrGpqAsZUl5dKLlQsvy+0M9wp8VlmRIhtQt0C"
    "V1B8jOss2V7P/mRZF/iJCOSkRLpx+AYFHuRYYgoLBfdBFVORbQtZKocoLHLUWRK78K6DLIazD/GxfI9pE5qkwXv6MvVs4+42dwRCPA+0lcmQ7F"
    "R/7af0BD6uP2PYwrWprWGPesfpnuNLjRXz0d5nUNHh1ENrgkiuDazSDq79sqqygfkdy/UbOCmEo9Y1NQFjKku7vNTyTLFP2OLZUxuQh6NfMm9z"
    "ZRnhESjDsiowZazHBhSgEd7YWGTNrnduSH42RO0mpy1jHsZIrcBkILkVU4UyU84KLlQsvy+0M9xdPXwVaJ+w/gqxgvNLHO0Bvv1vCKeo7aSqZ4"
    "k6CHY0J5HkRgQdVcVvq5Y6YHXASPbm47B0z3GlxollILOpPjPHb1pxlyTka7ehOGtg55MBGNoqSnK4GtmAICciRnIub/ZTfgE/LRqOjgk6u/Qe"
    "jdNMeYN+ovNiTGxfJXdCwfIRCCgO547sF1fG7+r03lqsamQFXwWYWwRlJdsdQIR+w/gqxgsKyFin1VopFU1wkoKilRnRz3JPNx1G1V8UKfv2fE"
    "FtvLPw/R3Qk+Ca1hiJdO6vHQzKLpQhNpq309iDESHp6FRbEyZhJRZMJzyYCMbRVu59MhfSFXGA2EQE5EjORc4p33fxyb52WZEiG1C3QJYHY52E"
    "Z1lmyvZ/8yQ6evPUkxqRsXyTZeW6FcJbIRPFHLca+ZgZqjKEPOI5rTJfsh5B2jKDpMhu0E8XPINK/2y4OKEtUk8K5396V611eN+i1fTPAx/gxy"
    "W2Jgp+8F7pL8PCISd/ZT41nLu3wOlU6f71e2F5YG5N70tDmZZYjg0aYnnY70s70XVzr03A7WNBVp0esamoCxlSXl0ouVCy/L7Qz3CnxWWZEiG1"
    "C3QJXUHyM6yzZXs/+ZF0F7nccfUtGTBCQ7KUt14S1Zc6KKmTphmcAQCm+kRLpx+AYFBG++AG2Vrq9O/7QtZKocoJB/5EPrc2Xp99rSmV3SVTXM"
    "l0HJtblubwUb117BxAF+LQfXv+5pXW0RaFV8FmFsEZSXfK5XnppyasDa3Jm1xoZtvLPw/R3SZ0ofdqhtZdRY9i8smNmySfvRQlRMy97h75uD7f"
    "Zn8AA3aUtPw+a7Abv/dZVEJ9/SRVmDDYIMhpnq+CzC2CMpLbg3gwYescFAcMexqy+btoYVhWKXF4O1xyb3Z4/YLzikHlCfVM7efwLpGEc928P5"
    "iXi036CsOTaPPgmtYYXKolveZZYIspBZ1J8Z47etOMuScjXb0Jw1sHPJgIxtFRdfjmpES6cfgGBQcqT8PbDW/a4bmhJB9MlJKs1KcL29bmNTKk"
    "toLXJm1zuH70tE6mW+r/B2OdubwUb117BxAEo2J3NaKKmTphmcAvwZtgx7qo2qvihT9/L0sXvbLg4oS1ST9CJFcrz005NWA1ZQPyO5fqNnBTCT"
    "8ATqJhqXcgTalkInijluNYuuya1hiJdO6vHQlkqUe9YIX9X5SsxibV9M8DH+DRJ40B1yWydi4JPcWX5faGe/0DSqzXAnVOD1s5CPwa4Aq1D8y0"
    "K+yLCV818ye4RWurUL0/XgA10iklRYzsS9/3NK62hz+g+hGyRL3p3MMthiCgsF9vp7cNUUSLzbDH8HQjqPbm5SIBu/91lUQm11AREAPJZsO5g1"
    "zut6UrpsB0+sexkU5CmZYJbYUFjHO/n8Ki2JkzCSifPqmzsliLTgooJBUAkir8zMj5RLkUNM6OPfBmG6a2htHILaV129AvckIvtBdZ3zrK7GJD"
    "Aj7k7h0jPCZe4svy+0M91jffADbK11eh/GC92UGNnAmq16PTZPcgqzOcKw2ByZthxZwT1ez/16jRmMWhLwfoyWWlU2RjLgo/g7Gqae8YXlgbj7"
    "r6Alcht3Vw2xCDoLx1Y+zEUU9R15LxRwSBgW3aNaQC6+yWFvMtJLy8cf42L5HtInNUmC9/Rl6tnH3GzuCIR4HZYxUKhuMbF8jl7iT1o/OCgOGP"
    "Y1ZfN20MKwrFCnTE6BtHFlGj3UqNjGr1qGUsXVtFFTJ0wzOBFoZStsqFl+X2hnuLp6+CrRP2H8FWMFAyQ3W755t3PrSA4p4xzn4AnUTDUu5RhH"
    "mAaq6UUoZMMSX4BIuqXisKdN/dXjpkB694wvLA3IzBpBfn9I75CPCbN8PkEqFreoz8fHNSIl04/AMCg5Un4e2Gt+1w3NCSD6ZKSVZqX1UQbvm3"
    "GkLoy2zgwtEmcJ09LGzj7jZ3BEI8Fai6UITaat9PYl6jUyAq+CzC2CMpLtjqBCP2H8FWMFhWQsU+qtFIqmuElBUUqM6Oe5J5uOo2qvihT9+z4g"
    "tt5Z+H6O6EnwTWsMRLp3V46CSdKcUaOVPzQS8Wm/QVh2MGw2su+U6RG1mkHV37ZbAohr5cFFBIniLF0tb8kuaYgICciRnIucU77v45N87LMiRD"
    "ahboEsDsc7CM6yzZXs/+ZIdPXnqSY1I2L5Ii2bl4MLRJnCdPSyfM7Evf9zSutoc/oPoRskS96dzDLYYgoLBfcI+NY+zEUU9RznirDK8VKukFoi"
    "dOGBtE7h0abAdPrHsZFOQpmWCW2FBYxzv5/CotiZMwkonz6ps7JYi04KKCQICeOZEo4JAwLbtGw0M+D6EbJEvene+c5OdXyX3OqGq8YlhGdZZs"
    "r2f/MiOYHNGA7qX9I6FppU80IJXVNs9FFTJ0wzOAIBTfSIl04/AMCgjffADbK11enf9oWslUOUEg/8iH1ubL0+nUQDk6ZQQhsvsv3Lz1MnnA8+"
    "Ca1hj3rH6Z7jS40V89HeZ1DR4dRDavO1jLLEcGjTE86tP4pvh8glQtb56ZDt0ITaat9QSL3wZhumtobQ0Y6neeW3M1DdYBRJcKxulZjShodlKW"
    "68Jax0hyQKdFFFc8hBRIVYO4ykKx+xisibYnGT/IOhzHUXkAAAAEJ/3o0yAq+CzC2CMpLqmCrRP2H8FWMFhWQsU+qtFIqmuElBUUqM6Oe5Z/dT"
    "EvFpv0FYclvgmtYY2w2Pq+DD65qYyoAAAAAEZJei8GS4KUqA+4HfoFuAoVIGgQL/AIYAQJKcNFEBgAyAex99jLEQXsdJnabupNi5xxTt1sH+x9"
    "j05N28Vkv8eoiL7r4HwChglHftmohbvczlAAAAAAATbEbUonQuLXk2TVnj5hU+qe3CgAAADNF+4DZd3m6xvY3dNxKMmqUv9bVf8LI6QC5Qnp/F"
    "3/UIwRqWUATm+xE8PpOMjnJFAfq2DQwDYtGMULSRG3vRc7GOh03CGvBVYbblb7bcdJyZo8hvhSe9WrGHI0lnDA9A9k4OGumcWIeUzmrXn1KOcY"
    "ve1EozAvCwkOIrPKDsvOndV1r/uXh0t+hHrDcKIBv5V/wL6CX+ZpCkXxdfqHcjM4tSPXbaJwpXt0OswLFQBPRi0XPHGdk6nOqn/BvS+92SDNyn"
    "6iwvLnjc2/kb3nzqxTnJd6O7g2VoU6azNqd6gCE1WD2JyrW2HAX6X0to0apf7NYIRvaoCu2FZUiw2DSVWtogYTxLsUyEyvH3vU3mMJhmGcbhy9"
    "OPB7Q3ZbBaLtAaMLIAXugl/t8r6NxIUyrSH79XqZsKIhmf1epX5IYWiIqLG+z/wJF3ZQooZK5sr26HWYNe7tCp7aKAKM/oOFT+7BU8WoTGTTir"
    "P0XqbRfAcgthlpIvY/HQTzwvhcs0nl603Ox7sLqeY63O2jBvmhgyyKmIqC5CksaNmyMM4R3A0rsK+wpTGc3qzCpzg7Mr9f8r0b7ah3nRQ7WySa"
    "XilGZX9o57E77od2GT7hv0iLRkYNhEFHoNyT3cNdsf0KZCYmkixkjlyszPwuseUnC4Nm1cj4iW/ehb96FtoSnHonlvLKmbH9k1hodP9DJdD+Jx"
    "FqcKMb07QltSP2aft4xoRKr/gX0Ev8zSFIu8advmA9G06GrzZfDk6WJQ6/7qMbtYLNGG6SZScsfeGs/r0zZFCen7uhdneNhCbhXIPLYssW0Ym/"
    "Y6KwMuh+3Ed9z4cXsNdcpb3siur3LDKQP2DyHZmpJxQL29+57o2fc/y2tSPXbaKCIIK1kZCawKD5wk/mp2xPaKl/MtNOwQIFJs9QJkesVGJZeS"
    "JT9jHPNxeDBXGOwJRQxFxjB1/cedCZXj73qbyGJy8VDhmGcbhy9OPB7Q3ZbBaLtAaMLIAXugl/t8r6NxIUyrSH79XqZsOJhZSyzfzoFCvF8Zl3"
    "dgqeLUJjJpxVn6L1Novf8C69BdNrg8gXwADMpMr/03567pg3ZefnCxlmGjtoNlHiyr9gp0SQ8zMAdICFITz37MTDrYWAk+ltsRSYM8QquxbNb0"
    "rhLh9zu4xl5mWd/m8vR5Br/OoqgvuoOVdSxcJSshtNvp8A1kRZTprQ3zknQJduxFxBPOCNLz03DCiizOzhrLJOaBRow4v4L8rOK7Puxu0iQ6cU"
    "v/x3ll1tEwChj+mMUDTAC4QUDJqbIxEqv+BfQS/zNIUi+Lr9Q7kZnFqR67bROFK9uh1mBYqAJ6MWi6tFnP1IsMIzZFokFpaGrHP2hDkpu9KdmE"
    "xRn87e5sKJTIeV5qqvRjpNMDlwXYKAUWWQuuFpeD6WlKYZk2ugxQw9V5vvmfhWYQFlShIGgkpW9E7WLGd4Jxtqg/xOItThRjenaEtqR+qdFSnK"
    "Y9c2xHffNoT0Vg4lxIG4zayfhzRcj1MrbDs6Ttc0/T5DwNLVmmHZuDbHbvISIODhyX/7fGwD6RWsxnwCI4wL5XtGmhJETn5dKRT1z5WBrwdTed"
    "a6sbFS532H7+x8ATZFdUw8HMAO+VBXXxBMVO9QBCarB7E5VrbDgL9L6W0aNUv9msEI3tUBXbCsqRVVIjNT2X4E/Ishyfkspy/1bTkKBw9jAgt5"
    "ZeSJT9jHPNxeDBXGOwWOchE0UE07/GPa/CvpM8q0JMZ1Kr/gX0zOtwCUxheFE/b2G7eTw+3PzKY0m2OJ8wnaeGLbImQA/8RwwiSIJx4rBR2pDz"
    "Kr8MF7gH+vHVpQyU45U9SYVDIppDLTKTAI8o0Xg9HAVm9ZVrw70XrnUWBqb4y3Mpz5Y7/IWinJEd2xCT+pDE20gFdd0wC1mdWfS93yBqa1zniM"
    "mA6WNx1MLwv1VDHnSCtKKf4VcX9J7QAMzKQwZlWyJvsxG+jv9NBufiwrifdpP8YpnAOX8HO4aJQNaN82EvCoZAQZJy1LWyf52pbi1UN0+N9tQ7"
    "zoodrZJNLxSjMr+0c9id90O7DJ9w36RFoyMGwiC98lxjDGK3PBi87FLvUtIxTRhmveyzpLRjSoguj9sJnOvw4FR48dBpbpuJRk1SXdoVPbRQBR"
    "n9Bwqf3YKni1CYyacVZ+i9TaL4DkJdi7iOGa0WHI6sZuO1PsFQKFP/+IfS4N+ho94x9+huTJmyoNTrO7QPdg02f2J5E+CjP4uyrC2l6ESHc6r1"
    "qTNiAMcv4sK6lWmpouYr7kUf/zxqWx+8Y293f8YffTRk0dn/ubBkdSK606tofC/iQNj6Ik7kznS0p7OjyCcX/FzUZzrRWlK+5qrWZ1b0MmdZ2W"
    "KtjCM27oufz8L4/oxp9dAXpA63r2/G7rn400vjWSKfuavZEGN3inRa1X4lYUBM4bBZ2kn5IZMg4Fl4BQIJTOHWJY4syLgy6R5OY42c0wxXbOmH"
    "ZuEQ27vFm+L/2lNHeOoeVf5/g3lmdm/U/30uak1V0WMrUBOCSZHR6Cbzh8IcGTBbsRxhkLnruRVYOAcdM6QK+MOxB15lY8qTeFM0eP/VsSx+AH"
    "fKgrr4gmKneoAhNW39qlxBbVzSNAEDUoMcPFm+L/26NIE5dYiMFu8CZHrFRiWXkiU/YxzzcXgwVxjsCUUMRcYwdf3HnQmV4+96m8hicuG4aReY"
    "yCHwU+EULqrf+CPPAdoCxfiHgr60K2Hgn9R3JGG8jK+VKoOKkdyYQw6d9jQHn4lnBknad7fU53xQiDq3kR0tOZnKmOxlFVsotkt/jafoDELgEl"
    "qQMVtyZChpWfNiofeGTZNr4AAAWqv5r4kugHe9cUY8LN4QcDRaSwYNVRJgKmz3QlLSbuqPtU+eSLVJ+R4+ZVWjxtbBVZE6wDSdNKAZieMUGVzH"
    "1egJsFHt/GcTUpm+EmLTmxR1WE18ujhFXNle3Q6zBsF/rar/hZHSAXKE9P4u/6hF2ccrt4QF0fc4Y8NKvLfDmg9B3jErnK34IGbRNCjxwNoGHt"
    "AXN98Y7dqCfVbl6/HFNuwAOiKoL7qDlXUsXCUrIbTb6fANZEWU6a0N85J0CXbsRcQTzgjS8/UM65b52kZ8mg9B3i/1wvGxUYlW57QcRytkQEEY"
    "gb05agRv8TyCTO4A+p/90jLH8VN/LlHyf/yKQVCUyLiiyy3G//XT/h//yybFrhEbkGUVUtfPS/01shg75RAQ6BLSvJzkSJfVJhKYrEoQbaDRl8"
    "ee4/ee0PEZ3odLg+pelD3Y56xCmloWtvvEYSjD2ZEsBG1vUdXWwu5nfuyZtZITXEJClo/ieFYuDAUbEHZjvJt3bBbDLSRex+OgnnhfC5ZpPL1p"
    "udj3YXU8x1udtGDfNDBljZcb2OFBqunt+bfi5SSDLl633/udjruUm5fa6WN5mwuhIrihzawp0VNdH0f4E/Xjh87UJiaSLGSOXKzM/C6x5ScLg2"
    "bVyPiJb96Fv3oW3PvS/1n6OMFuxHGV3GL047rn/Kv+BfQS/zNIUi7xp2+YD0bToavNl8OTpYlDr/uoxu1gs0YbpJk+xdWEPQ7hBUIBrSdeSqlA"
    "lmZGXaIuy6HQkr8rTQXgu+xk3W3UaijhOXwqlsX2kev6xNsFm494dcVjSBSbPUCZHrFRiWXkiU/YxzzcXgwVxjsCUUMRcYwdf3HnQmV4+96m8h"
    "icuBFyeOV28IC6PucMeGlXlvhzQeg7xiVzlb8EDNomhR44G0DD2gLm++Meo3HjoNLdNxKMmqUv9bVf8LI6QC5Qnp/F3/UIqBDO9GldzHPOsAJN"
    "xiYdbCwEn0ttiKTBniFV2LZrelcJcPud3GMvMtCW/ce38FwvWl62/FykkFp087tH/AukEZDqpiwgZgHfux24CNreo6MvW2qe4fbmGwIRwzWiw5"
    "HVjNx2p9gp51e0JK/K1AyLPqAITVri8+whxh2OstZskMuH+g3bE9oqX8iZjnsTvujQkxhPhIqQZ6Gt0EZPxC1Y38dHwlWQ5mq0fLAWUdS8NLbb"
    "WvqX03KCP6PllgOUa6r0OvVZLLBdezbUAjH3w3baIgIdAVv4/DfvyLmRQ0JjnIk3bWSEadvW2qwmoW4trQfqXXuWXmefPqGgZta+R+1a8vZWNE"
    "uie3ULnzDBan1xs4X9RP1oxju2Yda6sbFS532H7+x8ATZFdUw8HMAO+VBXXxBMVO9QBCarB7E5VrbDgL9L6W0aNUv9msEI3tUBXbCsqRY2yq1t"
    "EDCeJdimQmV4+96m85odyk3L7XiLTd2N2kSIGPmB2Poe1UicvqHAsxZHd5GK+kzyrQkzL13kMRdb1FvvSxFRq60lcqs5QnqQA6Kp3ohU/mPQdN"
    "85/zzKBlVlSm7A0Qrf1uj7AkO7DtJaAnUq8AtQhciT+h5WcAAABM1/+DBDoIPQd4v2ckOKHZqywBU9tFC2jtTEDi7ArZGMM63UY3awWaMNyhcA"
    "cksMV6klITyjazLdVRVrAPJHkAUF2fotj5YH94CqE5HS332O8dt8CAKYK56plwW5iDNIl6T1bbqpsAO+VBXXxBMVO9QBCatv7VLiC2tkx6irvz"
    "lrUH5V/wL6eMaMm98L2YGr35T4Z7enOnRN+mA9+78mmwb4wPq/01shg75RAQ6BLSvJzkRfQUb1JTV39iR3uLz+PBWxK13VVO08EImkzVpPUkwA"
    "Hjabl8KY7H5r9Gzd8L1ob0Jcjw0c+VBMMQ9gQ0QkZByLK+GE1kdjIEitZjPgERxgXyvaNNCR8cR5L/9vjYAABm91N76U/lBqpQR0ialFsE+99h"
    "Lqr9Oljrddr9PRE5xeuKj7VPnki1SfkM3j5LC5zxGTBHaEIxVPJIZFd+EUmR7zJsDI8wJ1qFearQQCRSeFfufnCmlXfvIPGgZeP6eK/BmGGHOy"
    "oHtAWUxXx3nCg7T5EhHtCHmxg2mvG1uzIlCZ+9j2gAGwEsJZpzo+8cNxNlJAOv6OJKclIEW7w1WBD+GZU8gHHdxjLym+YiPGVT4QFUu4JIh7/7"
    "FkUUMGRKnKznuNv8Hap8XgznMBuDxaaboQ8qEXzJsxjcpXkMrMAyWOwDWk7SjjTyagFXq1sltcdRAkTa4obAqZnsK5XQePZNqQLUsqgEasb+qN"
    "8sjJ8O7cYUZYFhs4bMQTGQK2qvFvg70EEvgrRn3eCTAXJdBZQpVKj4e//jVPgsAjHaKWVe3rtIzKgpuGnBtA0bJwpxdYh8WewpIc1bP6hDEkGk"
    "HqNFWlDzUC3rB7gTAeWXjpY0YzQLwx5hun/p67GtuPDXGWhczh9R5JynjuH7PzHUcsZjoUm/+gfIm/AvT8sJuosHZjdMsYoZQWtRF2/lEB5E7l"
    "eVNu/e+ASf0H7AMjQY4YMyjstEG/8gY3eKdCAeo7SzGfAFglgXyvaJpGWo6+MtzKc+WO/yFopyRHdsQk/qQxNtIBXXdZKCOXpY/rUE/1TtXVoZ"
    "p3YdpLQE6lXf+oGNrsJbDr2g/Lj8is2tFPw8gRgbH1egQk1+eSoQoe4WQsrXf6aDc992EprwXoRjFBrzyqZiEA6e8fmSRKiCWdaPKJFAkehFOR"
    "Su+uWWhjkbVTfkBb9sMv1q+WnpKAynHziGL5XXPzsUsK5XQePZNqQLUsqgGgJHGhP/hA0IUFwX25fB7KjlP/6tDsa9ZpLNnT2i/InJYbfbAwGa"
    "kO0+BDfTz4YNyN1oiieu+8DHxBL24L6fy/CvESJperzkeJSqjMQxeHs6Ttc0/T5DwNLVmmHaO1fFvY8dyAgr0H0OPUYlETlXyCaNYdUDq5Rxlu"
    "ZTnyx3+QtFOSI7tmCrCzqGy7vVaPzmls8KfJwwbkbqgAABF6tWx2WcdxYeWpHyLUvj57Nikb6tdRD/1QgNUj+ZWPKLTW4SAA6/gGEOy7+WtQge"
    "coLrRLl0EL96ZAkYmu1GUrd7cTxuAITJh7LPa/XWFlZbcTqiVGx3hPZ0eSrSGrgxI809L0gdb17fjd1z4pLgL7VpyDWZP06WO8toK8hzxeR4Co"
    "sjjmjNAX8Yka1uS4BpNdPrpu5L/9vjjYkKZWu2eYSGxztRa/DHCkdaFJcKZJbe6BAaVJZ4YAQJKcWFEBgAeAf6P2PcpkGmm4A+F8mZRvT13BwF"
    "UbiL9s3z38akAAAAAAEW66GrIEN1FZ1mI/5bTwhgNAAAAIXn7KC7yoNVlVpHis4l1gfmb3gwhO9+95yj5iFqDDLOs1PyCZV1aFXesyRW6PmIR/"
    "ehf/uboCa0unW5k4usRYaaYo1OFN8M0x+SJYw9ueCT8TnlZsjBuXt8d/cQGhyo8Fdz2tLQextZTouNKQMYe6YDEoXYffcKuWSPYp3NgZMjMq+4"
    "Ybc8En410EKd6E7rZadVyBvTTjFVe99g5MnNAsZEYPhISxbg23PGrIQxMC8pgsf6IDd9Nf4tBfgfo5ZAk9NJ7AjFh4eskn4ph7SJdaWG70I+x5"
    "y+JrFWbLcwEYtO863DisTBQF8oRrohumAxMl7a6vaexeEf22R3vufXdihbSVAYsEaEYPrd+cIvZuxnMQ0zbWrjA139b8NkYNy9vjv7XJFIq0n1"
    "LDLDM+cnhSjkDdoKZiU4LVQ8D7VVAc2hwGF1nBURKqL8Ua1d7rLT5VNJJ22vUsC8iO28h61sbM2jFJCmBvDEk0D+tQw4PkZWQSX3B6FKUdkZiR"
    "S9nHDDwsEpLIgt41Fcqxd1msWcY8G5TMGZdVcGVjgoWwHzFFonumAxLRPKAyqcdQ9Op3GktXBQmA6cgfiDD7VU6LjSkDJ/3nov4PyAl/ZkB8rB"
    "w3rj12cFnBUAWDRATrcyd4tbhaR4rOJdJnfYhBz8awdn6r8aYgkglmZYtwYCAdgQs6uNhNh3JoMcfrxNxeJJH9nWWCAr00xRqcKb4ZrNrAE62b"
    "cIvZuxnkbK7rFrx1yAS3wnxbcd9iZ3L8IbpgMTiUxx1D+hBDS4fMnQ9pJz5IiMG1u8xGhGlE7TZd6JZ2Z8Q0zbWrjA10yw+Dkyc0CxkRX46hUR"
    "KqL8UbDZKNPXzxbpy2ZcKzpcwf58MRIDLr1U/iO28hamCIWdXGwmw47lriM4Flm09s1iLDTTFGpwpvhmmPyRLGHtzwSfic8rNkYNy9vjv7iA0O"
    "VHgrue1nDsQ2sp0XGlINQbEX5FxWySuVYvEWfsc3uFkPjxAfApRyBu0FMxKk9O/47aBYyIsYwzN3r1/NFDjqHorWUhFKQyPbM6apAZnVLlyJwY"
    "4r8m4obGP9EBu+mv8WgvwP0csgSemk9gRk/ZYYySPp+nFb08GCtXEZwLLNp75Z39VZJJFfD1zl21fbRL+zCEKDh3evYE+ZDNJ0ubpJ2AQSdTL6"
    "xIpFWk+pYACAzOqP4Zw+ZOh7STn0er1gy53MdWpN2i2Mf8QnabLvRLOzTaCAfsc3uFkPjxALsXR3nUHt8p3kpLyTTGEWdLgJvgYdPklpaCC/t/"
    "9koN3cqyXghrFXJh0k80SMXnSOMOiSgEQIydzrsWrHmdB51lA7GM6uzd4NqD0Z9xYMbSvyX3VFiH06gyT78e4HLT+9Ihz+dwt2VF83p3SfDNtU"
    "pyq3CDTHpl1oMMmjbq42E2HFa4sGNpX5L7m55YL/X/wfkBL+zID5WDhvXHrs4LOCoAsGiAnW5k7xa3C0jxWcS6EkEl9wehSlHZF/AvY1ZCGJgX"
    "lFGcu+mvgvVrI+0u6dgQs6uNhNh3JoMcfrxNxeJJH9nWWCAr00xRqcKb4ZrNrAE62bcIvZuxnkRa1lF7qGu9D3ry/ODKxwUKRKrwgvRzNw5h0S"
    "cQ9DrqsqtI8VnEusD8ze8GEJ3v3vOUfMQtQYZaRTZlmNHy90xuAsr2+1VOi40pAsUVs24RezdjOYhpm2tXGBrtQhQqdANBTMhwei48SK5v2fv0"
    "Kc6HlQw03h/M4oHJunLZlwrOl0PvCRempnDDwsEpJMX5FxWySuVYu1BjVwDSecYKC4ciJ6Gw6KqTrhr2H9SZ74pPAP/11IL0cmd3SxVjrapp7F"
    "cA6cgY6EFfnlo+0dW1Hemba1cYGvBfs4ZPaowKMqIqyq0jxWcS8h9grWR9wHPGrIQxMC8pgsf6IDd9Nf4tBfgfo5ZAk9NJ7AjFh4eskn4ph7SJ"
    "daWG70I+x5y+JrFWbLcwEYtO863DisTBQF8nSy7RXhBejl0H6R2NqwJrZwcagLxvz6sQlY+MaXFW2fQnLtq+2iX9mOg5GXjbR7ge3N1aTFQlZ0"
    "D8aKUA5R1WpwAkvpt2OCJaWZrxeHvTmoMR4sMwk966fv86p3WiMMRKBs09HzEI/vQv/2qLXEZwLLNp8I1F2ViFSWDV4S9+LbjvsTO5QGJq/rqE"
    "eZ65a/PlsbhmfiKkvsq7sJUGKrvz9nvdUCKl7QPdiLJMQgKZYWQ8cgHC/33CuoeT5g41AXjfn1XjB5IFbF4USuoNVWE0lFXVoVd6zLOkX+v/g/"
    "ICX9mQHysHDeuPXZwWcFQBYNEBOtzJ3i1uFpHis4l1TBEK4zMEnBT1rSxemIJMEe+YIc9rAOwIWdXGwmw7k0GOP14m4vEkj+zrLBAV6aYo1OFN"
    "8M1m1gCdbNuEXs3YzyNld1i1465AJb4T4tuO+xM7l+EN0wGJxKY46h+rljrdKJnZkLH3T6lWPjGlxVtoCUNMxqK5Vi7LLd+lGzYtMqbLHLW/r2"
    "xkT6orJZLFQk4KethQagwyyXbiwY2lfkvuMblFyYhtZTouNKQNYgr88tH2jq2o70zbWrjA14L9nDJ7VGBRlRFWVWkeKziXkP9guZg5G+D0KUo7"
    "IviyNcb70TicajPt05bMuFZ0usJZzIoehEeZ65a/Fz+iKG/wjqQTFIb6LrFrx1yAS31Y5zqRPWa9tdrh7pgMShdh99wq5ZI9inc2BkyR+61aTF"
    "7Ja2p1feLdlSuDRIwjT5VPi0F+B+jlkCT00nsCMn7LDGSR9P04rengwVq4jOBZZtPfLO/qrJJIr4eucu2r7aJf2YbpDXEaYHp7y/vuFYwbIwbl"
    "7fHf2Zr84MrHBQo+kTsOGJ5gnUjHMQ6C1sXhRK6g+tAAAAAL5/+JRYsqIZuGZ+IqS7WEfXpyi7ECjPwbuL9TfgPWoYc3P3GWHWa+52a/fsdFlx"
    "yuKwI5gUeWwd94t2U95y0+VTCkPnJ4gVzhvwnHYcPNOzINFW9LE3F4kkf2dZYICvTTFGpwpvhms2sATrZtwi9m7GeR6Mcabj5dT7qOpnX5wZWO"
    "ChTeaewXo5m4cw6JPETVo0D5k6HtJOfJERg2t3mI0I0onabLvRLOzPiGmba1cYGurjLXEZwLLNp6D4JiXgctI5gwD7gd6gbGehYX+BAyAAhgBA"
    "kowsS6GAI8B+zcS+k+1/I+ieu3N8jtH6eycF+N+TSLxX5PVZo+Lbrdo9107p3RZae96jzJ+o7fqPuvpHqPXeJfqJGD4e7veso/k/XdO9pHF1fq"
    "nt4kO19j/uLovUd40O3dotZwQ2UfA5h/h/G4NCZ7Tuv1HdfM5qP2L6Pb7l+r9o+7FUdMASAZbR02Vw/hoTgvLO+eLAAAAAAAhs99T6rAVQeAAA"
    "ABRsez7cMYRKrjnwZ4d3MYss9eyzAAAAHBl+4NgITrY+SpY08Yncn0bGsQA1PvAv8KfvW76dyaTqOlgXO4BCWtKtIO8RkS6177MzSI1OUBRIRq"
    "NqyKMKYmfBeO3S/sk5+LWDDUrSOAAmykx3zXmASjgAAWULA6nRhzBBKXLQufak9JxJ+2+d3OWm4nBGfa+u6/dzn5PMD62RAMKqrFv1l7qubgdq"
    "n2FhZdKYxgBH++7/JNQA1G3kw151RDvFjRCDq6UkKeDZw3aUwwJL+ad6rTVvsPEsr3I8ilaz/H96AHHRuR5mYfq7TPQxPUpe7nXG/J+PWcU9bf"
    "l3KoioYtt5y4lpiXos/1Dcluj8Dz/2fer2Q1B5EXm9LuTafKEfMM9q5reh3slZLbUmPpXEolNYoQfBj/Y4DR7uRj56n5ZOIIm6HMP0VNeKKezk"
    "X3KoBDE4GesEo0fNZf618EjO6Qv14NiiFLY5OG5ASnXUWUZruavTUOJCgoPGn7Br3eUOYxhRmYWlxqaEIuiTUsfwWsEC2P90PcAhvbfJOEssog"
    "xcF9aAhNwqroKTslCwjBWjXcG6w7hPlk/jius++05uZyhIVFga8DFnvFtzTlJuqUTNGOwEuGJBs4fuzOsFvZMFGZf7yuFDWdPsLCy6Uqxb2TQn"
    "6f67SPfYCnqlAHrH/T6HbAvvxUYycH7f09wQpvZ51h77Xj4fyRe0LgcUTPblIE2/hL6mAmAqlieysSX4a+Tgl85jGYQu2KbnfzuLQssq1Z5Vdi"
    "PwXOihmFo0ETRcQApYzM1gUFmPl1XPnwfMvGp+NLJtKXAq8Xa04qmng3F+K/Ss9hAxnzbDuAaaEeYVnXlLSmt0yMVwyrrfj4xFZvNp7k0djCt3"
    "iMMmSN0ut6SOY4oEuDb0br8oJ36qOoyvRxfzs7J7OhaW3TuuiJDTXKz0wp+aYym/Xh7Ach8u3AnfKGd9B2551L5YtqL7dJFDnCKQMfVrxtDh8u"
    "CsHTts4UmUh2F4YkQUFK4Dt7cD2OGjPCT5n7CfkfKIQt+xbGImYkOY9Vpq32HiWV7keRSraX8uTq0TeyUuHgFBjH3Z78u9gG8LGDoNrMNNIMjy"
    "zJyTk+nmwXC7dFkVcO3d7jOA8jZhYl5PfDxcGvTgk+e0E5XlRoOdbTg+nYLG46+3dDUcA7Iv4J+VG9n/KgDzNeR1wUuP1ICDV1KY9ayFJZzwVj"
    "rXQ3LMQQuPf9S8p4OOxHsRSeaMxB44n3FTf/mAQ/L3n0eDoxmarFKQdPP8KLSHOGf9qU2xpPC3fLKE3F5jrJC/8LPLjcfe5dgVYX/gu6hCiGdV"
    "2LvTuT5rclRRhkf9vUXfhYdonysQMBPg++Tb7mHHVkW6P9ZjmYKyt1RizqVPYPeT9JMY8G0u2Sypxehmgc3AnlX2/pbffHX27mH2pvIer9IIK8"
    "gp8Pk8IdqOwrhUt1ZMV2cM1WPN+axxdto9H6u0z0UK6zKlavE07li+0VmjPTroK/LRODkWx8lSxp4xO5Po2NYgBqfeBf4U/et307k0nUdLAudw"
    "CEtaVaQd4jIl1r32ZmkRqclI6Oni8J05eseFq3DHTER2MU/LXtSaeQduUqan6kTcath8nWOoxqtyZAMN2ia+/zk+FDO0BX0wh+sga8yQsV39sw"
    "RHNJKjtL50r7/pe60YH9wAIkANUXZgSPJA4Pr97Nw8WKD7h29HlcnP5r6XqkVvavFmRi7UQqhH+pa0ssewxrV7qAMj7C+Zb6Ba8LdLVpFG5nZi"
    "AXCoc+ZO9n9gLgpA6It5d4qizLbT+ywqb6yCrD3wu9CbxgBNBSVMDDBrz9ECgsx8uq58+D5l41PxpZNpS4FXi7WecluFwYDfChJzeFJWaQazjx"
    "ahRDh5KlGHhluKyYuqBeIut7ev9xJg7MZBf4xyvyi/gJVVW5M1xY0R+DHkkv25YLJm1MCPFV3Z32PDTQ9LOOMycnEh4mhrn9REqO0EHRBDZfqY"
    "tLH19aMVyhXv7UeJzJIGhaCWnyhHzDPaua3od7JWS21Jj6VxKJTWKEHwY/2OA0e7kY+ep+WTiCJuhzD9FTVDqELxlJXSSo0Q5CZ4spoOT7WJjT"
    "BmGdfNq5Jcl0smA+RI4Jkn3FJCX209iO/J2/1hFB4f8dvxedASQoySL24Qcy3vpKvUByfggN0WJDmehM8ioOoDheAgV1HYEOd2++0PFmxNX4I/"
    "06cbgmWWzRrcxKBBBOlVEcTDrFIO4UAzIwauJFYnJHRScMTDIh5+zjqOPmM7rgUelqLTkfYR6jwAeGtOfjDYAujW3Uj1s3XrNXtLF4U0lAdk0Q"
    "WQCwNKwegv8EreRBHRucJjgLnjwnxrLkrdZhUPHUh6aBh5VQG4ExiSCpeSlTeWyl40ulBTgjsHyEEKXKrXqymEJbI8HUWYwyAdaXhr8r+XwTi3"
    "TCOLcmK00Sjb1nieVXPaPlve5ZDlCyDj5MoKeZncFcRJcG0WOQcb1T1ugnvYBPfTRwha6c9Xa+MHppBrOPFqFDTUzOis3LqZ26y8ch1rQt/rD9"
    "Es8Y4AO7eCn8deMjytB2+29HzagYLnO4PV2UgT/ibSBJ8CAj5RfG67eou/Cw7RPlYgYRmgjpgVRoGXyMIVseMfd7RWT7mByONxs/39I7Pgc5w0"
    "9MQrTbjpXQuO37lZFkmKhP7QgLttHo/V2meihXWZUrV4mncsX2is0Z6ddBX5KXu1wZ3WISXPqXEJ719Sux4ir342QbhmY21Wy013/Gbobte50W"
    "eFDl+b9zshjKKPyHIKHl3I1bxi1PAku144FGUW8XXRTWWKmxWTXkyTwXjXHH0eRBR9crRSHNIvfGtXukRkZ3VWrwQ9riJaG1wmO5N0fiWWLvTu"
    "T5rclV+sMdDHy6bOMy9UO/djC8I91sJMQuYuUYYgs2RVr0Qyr/UG+SgodQYu9DPNloryuWxFjoZ/FclVR1HiqZNK93QYVAhVJtryol6/aAlAtD"
    "90FUkoEEE6WCiR3C/4SRw4plewXpyJENlHUiyg/OKiqiP5/Lbf5PKky+izs9cEeQ32bIZ/4MUVXtLrUUkGHnZ0suUV+VU8jG36nveGqfzuh3jq"
    "SYcbx7ugwqBCqLqhOS6OvzzK2UnZrxZBWygH6L9gDeJ8bEArn2pPScSftvndzlpuJwRn2vruv3c5+TzA/LhKCBt2RrYTwhhj5KljTxie7lbaWj"
    "LPj9lq+cp2TFNIlnKu+cg/XHY3AgqKYxVgsdWJUchFrDNvDxDCD9bLp1KgzsfNtumKe13sIHXBL1TYR/kxu049uO+9q98LVxYRtBCTwxk3Ybmx"
    "i1MkYm/gx7O2VhvmFEnUkFptMCXTkWeb0saWH9xgvIjCu+ncCjSL3XjopCXPdY6jGq3JkAw3aJr7/OT4LHzvku9J9g+G0baWvFCqoKk8lC8dRw"
    "CNQRhnLplg3oOddBSg6mfmVZPMXV7Y8Y7HYRr5mEsTEzhYf41TuICFXKLyJHBMk+4pIS+2nsR344Oo7f6wig8P+O34vOgJIUgi1VNFSQdSgR+Z"
    "R7fDvMOTz/pk8Omnk+Ovp9d7ISvEZtI3eAk/shLQChGIUUh02yc0TcRYTJ5dFi9ng8yF7+t7WTPVyq2P4VQE1Cusn+Q+xefh1VdVAvu+QMVDRv"
    "Z6HnwDCgLRxZf6LWaMYIT1A2TdVh92Y9WJe+JPbW8qH8lJLVickdElP4pqdtfJ4A0MJT84PsEimFbXe3htoYwm8qve1s6/R96R7/T+uiw4nCYz"
    "BCshOYjPIzYdoWrf4L9cSRiTeljSw/Q+R5Yn2Zyv7j0U/cL+riBMy1rya0IZBuzKC8gUQJI9fo8xkgSShm//DQz6fmqxTEED6CIDJ8A4+TKCnm"
    "Z3BQhLg2ixyDjeqet0E97AJ76aOELXTnq5Zv91lUp+ljTxid2kQ7fbR0IG3ZGthPCexxKW+Ie1FzmVYJIKxRfXguUN+Q8IRji/JoN0hzjTWZ98"
    "mtSetiwzRwE3slMOI/oMjVEjWi2R6Kt3nMRPHu5hemxMapw9e7YQ3w8sY4WBLkuFuvO4wSYRriI+FUTbGj1LrElTYhy6m/rY2kUuKyLDzqU5k3"
    "3gaQl8V3DVN+dhEA2V1ybHWj79n6Wj77ONMKlWmE2bjyWPCt/JVRjvJt8w3geEfFhKgKCDUceDUh+/pHZ8DnOGnoTdJlPDfwAtqWhumvdWiZf1"
    "87CjKogkxwspKKL1dvkZ8F9P5o2GZWcCDxvd4K3qib7SDRAWNXFuTttJkEjwqU0BoEJpycO+6y/EKirRd6+2OKNY8uyE6aQPEL2KZeRUlMr5a9"
    "aIp4OovVVew5lLZImxUdGaEgGP9X1HrO/msHMDlsVz/wpleJck8CmPzXdQpbEHLvg3suhXMe5fS0BfyOpKZj0YK88d/A4YRTjDsNGYosvmlnU/"
    "92zjMZmeWeOmQVtcbm1t4nMtlu/m4YP58k7nuzvwkkYTJr/OnQkJYxaT+wjHyMJXD7ncAhLWlWkHeIyJda99mZpEanKAokI1G1ZFGFMTPgvHbp"
    "f2Sc/FrBhqVpHAATZSY75rzAJRwAALKFgdTow5gglLkYXKp8UoOxRYxECgsx8uq58+D5l41PxpZNpS4FXi7WecluFwYDfChJzeFJWaQazjxahR"
    "Dh5KlGHhluKyYuqBaDa5gBXoYeSfb8k6snfs8w4+XEmGfVwD1p7XLo3wehIF+kLnv2P0JHWH4KK583IvVlN6mzCQxa8ePWdPDaz9s8IeURpocr"
    "fYJTiAjuigPBfpTAzuYuZBC25G7OhpzriJaG1wl34No13yS0fX00LIH8jpEkyQtZUixcxVRZluS/ZYn/7Zzrmg8wEvRcA2956nHNJEiAzAgLXi"
    "6a/GanpQt7wDaipIVJ9ddzX0+U4ztVkA0hymBWtDrxOMJVAmOOUFP99W4gXafCE+GdThIVZOM/+0hAiQHpB6m6KMr0cX87O6B2qedB1XtaePmO"
    "92EaMk94PMHmQvf1vayZ6uVWx/CqAmpHFMFZkDGdJGE1bEFUbMttWiQI/IGZzWT/IfYvPwAMp9WgOHi4gBpZem+tvu/GGyJ/A7Tn8U1O3b8aV5"
    "FVO9yI9Ciq9YRv2B9wz+yXxlouDO6xCS59S97MaKz8e/pRO+9R9dr8CxJiOfQr8w3ICU66iyjRjm6cMXsKY1NfgFLOA9e7YQ3mltqrisZo9VBO"
    "A8jZhYl5PfDxcGvTgk+e0E5XlRoOdbTg+nSFEd0bOHJZ2fDh/Dg2HaYSaT+mlilIOncOeJIxJvSxpYfofI8sT7M5X9x6KfuF9FVDldpPHUcfMZ"
    "3XAo9LUWnIT4yGJzKIL9Ku4MGHWpTbGk8Ld8soTcXmOsmRt+FOuPb0EmO9TZY/bqWVnIYPKrntHy3vcshyhZBx8mUFPMzuCuIkuDaLHION6p63"
    "QT3sAnvpo4QtdOerta4o2j6bbsacWjgGPA/nUu2Sypxd0iLTIZInK65NjrR9+z9LR99nGth5rVOu0zjYI/M3dytCK9vWDJ0SWsoc7Hhmbv9yzF"
    "6k6Ad3bSTiVKuGm9r3FtkNL1Y9rBAo+vQufgwxG8drD6RoEarU+0fv68uGWTHYHLGlul5KVN5bKXjS70i50vxZuQsWz6zXPs0+Dj5I/A86f3U9"
    "+Wz0V3Ypw16XZNXwcMTWXTZb+ZeqHfuxheEe62EmIXMXKMMQWBuzbIzdNSBXpRmL2pwcn4IDc+yOKWlaF4mqxNN0mhP2vspK+7hCd9Z2ueWuXg"
    "Y9DOYPMhe/nkFCBU5WOmaFSzooHJIUaZ2qCoTY7QZ0la2kN1ZMV2cM1WPOC/MXjUarNnLq8hH/Wr2b9JCcaCsCQD/rZyt5oURbHyVLGnjE7k+j"
    "Y1iAGp94F/hT963fTcANQ5PwskZXD7ncAhLWlWkHeIyJda99mZpEanJgRUMe026/MpPb40MCmBxFxx+lYi06AtchhWzf3XOoXUkGqoxYfcWHdL"
    "rb+iBZxYLwUhE0XEAKWMzNYFBZj5dVz58HzLxqfjSybSlwKvF2tOKpp4Nxfiv0rPYQMZ82w7gGmhHmFZ15S0prdMjFcLSrJPMr99VsoNLqbY9B"
    "x+FgBYtMYj6co9RU62i1RSCFUI/1Va/SmBncxcx981T2MFfGHKwLXhbpatLvwgG/HxiKzebT3Jo7GFbvEYZMkbpdb0kcxxQJcG3o3X5QTv1UdR"
    "leji/nZ2T2dC0tunddESGmuVjp58ZGEUpa1RQIcQ4l3ljAYsbrKaqVKtV/3oXLkJ2sMn0F0yGC79H2zXYDw5y0hhroGDGh8Ro1n99VK99roea+"
    "ziwg+5ucHjYuCAwJV3PeI0xns7O2ZZ1rLlf8ELBpDlMCuHIn1Jc/KD2D4lDv3YmB9aYGTzM8YPwhlqs+dhgvp/NGzw8rC73ohAQni/fohqv9Qb"
    "5KCQWI8YM0beJVcYRU9cc+OYtcCZPjkFZocfFvOt7ev9xJg7MZBf4xyvyi/gJVVW5M1uTni/hnXxV6GnI3ASRbnvr69GNMcn4M5OHLeaWx9hjj"
    "HpOYxV8xRJTUFSY6RIYFhEPoRYK3EtMS9Fn+obkt0fgef+z71eyGoPIsYgEFVzIPgx/scBo93Ix89T8snEETdDmIC+n0JFgXkyPSjhinXU9Rsu"
    "71kfQkzjF15s7zy8Y1ISwa012+ta8mtCGQWudLKERpxCgYn5gEPy959Hg6MZmqxSkHTz/Ci0hzhSj+EcU6hjYmPwWLEDS7xwdR2/1hFB4f8dvx"
    "edASQpBGYwBWKWP079XLEg0QuPf9S8p4OOxHsRSeaMxB1hdpfGxCUGGb9WEPza2L62TND9FXdNmxzyeDpWNLdLyUqby2UvGl0oKDM6xjmYH4EN"
    "NI7pvbHzysZVcRIVjwUg/QX+CVvEtEgOQsWF6JclxwNvjAEtEqIVg1cd4JU3IYigAbasJafFiF7FMvIqSmV8tetEU8HUXqqvYcylskS+9S4Ke/"
    "LZ6LIzXX2YxzLJDm/jyV2pDptk5om5j2zehZ8XDffBvZdCuY9y+loC/kdSUy8U92ERQHv6fMgnKweTbQ6z/KaCjd1kWnM4oEOHCWjv/DWebbVf"
    "fHHpJFeSd7GJ5JYA8Z0XZOfYRRILcC/rAglFcS0LQziE+9XV3mFnoB81bcUS6mdusvHIda0Lf6w/RLPGOADu3gp/HXh38Sh1yAszb07hAYI8kj"
    "VEjWi2R6Kt3nMRPHu5hemxMapw9e7YQ3w8sY4WBLkuFuvO+f++fTCH6yBrzJCxXf2zBEc0lCOn3q7CTy+QWRJE17FKzkGSPYqZFmMh8uNRnzph"
    "4ulsM16WWn12yhrvPt7byNFSyHyUjo6eLwnTl6x4WrcMdMRHYxT8te1Jp5B25SpqfqRNxq2HydY6jGq3JkAw3aJr7/OT4UI4l33+wmdxJnuITz"
    "6fdd432uc/P4b1y1xEtDa4S9dGbKGIFQwY/g5/WehQPkQvKjTgEagjDPO9ByD16ILfDH+l7rRgf3AAiQA1RdmBI8kDg+v3s3DxYoPuHb0eVyc/"
    "mvpeqRW9q8cGyHvIHjRWv/Ebt3zxkDnD/KsHHtHA69ctCF/YpDZ3KJbHPfJ3iyMz4csHHmEmZ7NFL2KJkpWLxgH8zRHXWJobDS610d4Ryn0jZV"
    "aD0BK7FU71P/9q0KdC6Y3Bf1ldJ5J/9hT05Dl3+ydgXgfCaMxZs40Y3JzLl8yL2YyyZ0x5Y6ChI7ZTnSt6WM0CrxIlldOOetROHNbB4FMJryWb"
    "oR89OWjflzEbL07xXg72LeLLRueOq7ajU78cu3l+3LBZM2pgR4qu7O+x4aaHpZxxmTk4kPE0Nc/qIlR2gg6IIbL9TFpY+vrRiuUK9/ajxOZJA0"
    "LQS0+UI+YZ7VzW9DvZKyW2pMfSuJRKaxQg+DH+xwGj3cjHz1PyycQRN0OYfoqa6AWHOX+DG/ijmgKaDL9bOpxM0qZVzyzcQyKaO9iVcJMWijzb"
    "glOJoYz5th3ANNCPMKzrylpTW6ZMVV3RCFv2LYxEzEhzHqtNW+w8SyvcjyKVrP8f1zFuk2DVqU+IqjqMr0cX87O6B2qedB1XtaePmO92EqkZyC"
    "xhsMVxst8e+Tr8V1sgFSCTY3bDx3kWjZe+Jea2HiaEOo4+YzuuBR6WotOR9hHqPAB4a05+MNgC6NbdSPWzdes1e0sXhTSUB2TRBZALA0rB6C/w"
    "St5EErbhBzLe+kq9QHJ+CA3RYkOZ6EzyKg6gOF4CBXUdgQ53b77Q8WbE1fgj/TpxuCZZbNGtzEoEEE6VURxMOsUg7hQDMjBq4kVickdFJwxMMi"
    "IIDoL0xp52jaxHje4HKVXAx5FatmnpEAUslEbWv0Q66mRlmqf3PeDkiOp393IhhhnxeIBLejKYvR4I3myz9vj7gZKbrOB48WPrvZCU9q+t4TsE"
    "cZrr6/ZlYlmkvqUAWDdOvspMd82FlvWHS+DC1Jnc6KgdZTinF/0laWe+sKhwSIR8wz2lF9EBWP7FP+uqYDxdL+SCKwFKdFFm4E8q+39Lb746+3"
    "cw+1N5D1fpBBXkHbu+vTcrzxX6VpPYdh9217UXOZTkOcQG7NnTYkybB2HEf0GRqiRrRbT0gESSA78dR1g4eFpm6r4aaHrD8Ln1pnPzEB1LD9Oi"
    "7Jz7CKJBW/5saxADU+8C/wp+9bvpuAGocn4WSMrh9zuAQlrSrSDvEZEute+zM0iNTkwIsocxhjDI/7eou/Cw7RPlYgYRmgjpgVRoGXyMIVseMf"
    "d7RWT7mByONxs/39I7Pgc5w09VVP1D44r6Y3Q0R446QIQIMeeNspCK/fVbKBDUM4b2a3zOB/SR9TwR24viL4tCwcfehcOrmE3SEin22U/W6jM+"
    "ONkAqFiLxn6XJWfsivLCoM430/gxviWGxQ42u6XHkDMfV4+CnGZeqHfuxheEe62EmIXMXKMMQWbIq16IZV/qDfJQUOoMXehnmy0V5XLYix0M/i"
    "uSqo6jxVMmle7oMKgQqk215US9ftASgWh+6CqSUCCCdLBRI7hf8JI4cUyvYLZS1qigQ4hxLvLGAxY3WU1UqVar/vQuXITtYZPoLpkMF36Ptmuw"
    "Hhy0C/fI16o9j1JaRQfRV70Xbur1wfn0IsUzg0ED6CH75nTtNd9Q8Sf9m1A57obte50WgvonwegI6Pmtaemt56uxpxaN+Bx1ZFuj/WZUDgI/33"
    "f5JqAGo9eaIL4DFn9s6VNAQRKIUVNmnP5T8dGR2FllWrPKrsR+C50UMwtGgiaLhkRyvkHRCFv2LYxEzEhzHqtNW+w8SyvcjyKVbS/lydWib2Sl"
    "w8AoMY+7Pfl5LmVXnMRPHu5heBSzgPXu2EN5pbaq4rGaPU/kWJLm/rveiu1vD15cxC1/dnYqJMQKHDQ/b7jPM56nzVBKy/QAnfqo6jK9HF/Ozs"
    "ns6FpbdO66IkNNcd32P062Olb0sZoFmbFCoxauoBQmd1gFRovnf1PxYSd0SWWWjlu1FpmX0lqr47a+FfjfMYXE38NHQG7c//kybFDZaC7yQNkb"
    "v9OoCcGa7ypIbEQQCevR1hBeYletH1ZTepswkMWvHFvTGpd+ZRN9s8IeURpocq1uIBuIXHv+peU8HHYj2IpXyAyCcrB5NtDrP8poKN3WRaczig"
    "Q4cJaO/8NZ5ttV98cekkV5J3sYnje0sB7PwYYjeO1h9I0CNVqfaPfRqH88oVovEnEQ/89EKoR/qvKG0ERv9+H77i4yV6U34PGd1Vq8DSqTzJoM"
    "1s14l/htKtln9WcXIjx5uHY6H+KQASQWt0VGGfeMAMOWY4KK583IvVlN6mzCQxa8ePWdPDaz9s8IeURpocrFx7RhTmlRohyEzxZTQcn5v++4/p"
    "qEdfM6IJ1Y43pIiIYODXOdc0HmAl6LgG3vPU46MhtgjLRYoM430/gxviWGxQ42u6XHkDMfV4925J6ilSjtDl3NnB0WMVt1jyKJlJeF6loxEeQC"
    "uahFyVpUJiovZVo09g592wheaQBY/Z8/9TpGMHHFMFZkDGdJGE1bEFUbMttWiQI/IGZzWT/IfYvPwAMp9WgOHi4gBpZem+tvu/GGyJ/A7Tn8U1"
    "O3b8aV5FVO9yI9Ciq9YRv2B9xHJJBBGRVWDHgtEkxzJK9mSA/oZXVUlYrRmIJCLEXLqhVY+gPf2jAEHpXzg/Czy43H3uXYFWF/4ObGaf4ma5YJ"
    "FOLxW0IZs8FuGTu7P3uvRLkuOBt8YKkWFIQaoXTDsVRoGXyMIVseMfd7RWT8GzOlZqSSpEDc6SqIYtmYE6aOFAqzVp6b/cD5KS8L1LRph765pu"
    "7NsjN01IFelGYvanByfggNz7I4paVoXiarE03SaE/a+ykr7uEJ31na55a5eBj0M5g8yF7+eQUIFTlY6ZoVLOigckhRpnaoeUuCi60ClIv8gRMa"
    "ndOz+OpEjPODNd5UkNe241KdDfzfOEbMm4QfP1tJc0gCx+z565pigoeWEZNGXSsclh5mvyv5fBOLdMI4ty61eMsGXkeCgXY8CeUD/RdawA3PTp"
    "kiGA7tOGndeSrAXx96Fw6uYTdISKfbZT9bsboR7em8RWIvGfpclZodpp2s7bfZJECDjDMyjk4d91l+IFfwc7fX2oe/68PGWAd9JuATWLGMWse1"
    "rxdNfjNT0oW94BtRUkKk+uu5r6gSqVZ1P/ds43EnnC+GpoTPQ31OAf9qXOy/bQCLjwf3U9+Wz1iX48gFc1NTq8vrZvGre72WC1scuQoOHbVOrN"
    "jHMt76Sr1Acn4IDdFiQ5noQ+4AaWGACgSsR4wZo28Sq4wip6458cxa4EyfHIKzQ49dRHpH4Jfk6EdgQHBA/RCHRI7w3KsXfYUPPTt6M8HJEdTv"
    "7uRDDDPi8QA1E9QNk3VYfdmPViXviT21vKh/JSS1YnJHRJT+KanbXyeANDCU/OD64S2GTmkAWP2fPZe7G4GSm6zhhljhr0x6Qfwwzo3nOEjD6h"
    "SSkJnUoFWatPTf7gfJSXhepaNMPfXNaECctovgR6SYKq2CPYpl5FSUy8U92ERQHv4ptpglAtD90FUkoEEE6WCiR3C/6WV88MXughzVrKKlDc8i"
    "qFStp4wrbgJtltFLhyeYWRe1x7OzH+8InJHaCDb+pnAiiPYe0W5GZMmggwrPb0f0YLv0fmydWds51zQeYCXouAbe89TjmkiRAZgQSEvahQfnFR"
    "VRH8/ltv8nlSZfRZ2vUMWQAHmneNjuXIBtjNtiuN3PFcZtl5XKJSqLg/9vVoZxV7Eme0GVr5RfnoLoaBep8D8/bF55y8OwdaFK3qZK2+6BAaVK"
    "1YYAQJKcQEuhgAfAfA5x+7eW/3SiShIIarUr6v9WhRQfDOnex/VOjAAAAAAAAAVypITQAAAAAA5yohGGYQyuQLEZaJGFAAAACod+zri5/m7GH+"
    "Fi8QV4OHHepcyHzGPOQUfDLQQz6L8SD0vpuKGIdGFwntF0mNK6l7cwKErAS5G64vNNQrn8BvHbERY7FsA94YsGptC/rJ3rj9b+VrZ3r0bQKZxD"
    "NJU8XC7dGBqEY1WpVWCDDSqgFBcRDKAWLnS/Kpbf/qjIuEyhMlqDhX1yGSQ0W4RKiNZaJM9v5HlTRnHvpjx7x2265zG18Q5hPG0mEMBTE89d4M"
    "PTa3Kl0UjDaNfkOktMwy28YfaduSziAsidEJxPYJKGISahi+md5KrzZvRRYzOJK7sDyTTzPsiyYRSfiCdWb6UQsOOM/PTSmRhsjUGf3PwYlkDA"
    "gXBMzGa1PTd6/SGGrAnOqUasdQiSWtFI3wK+VXwj5QQRaV10COcrLqhe6pKpazoWCIumHaxcLtMieN8ilA47f1y+5sZLBzgyh7ureU9hivbv9z"
    "8TLg4lauNnqMLqGtFmrHxMZS3EFIaRoB2JcBwFqUPYRiJ5+br7lMFl/r2sg1Bo4c607OBBaQPK/tXKEQBLV39dDnt7GSljYXKsyEzuhx9cqcAy"
    "tqEIIuXfFhdcRp6CqSThbqHZKMNSF0Zn6KR/CK/oKrevdNe31M7K5hGCzEosjDZGoM/ufg4pquRcrqd2YFCVgJcjdcXx36ph2w25KYq1zDAI0a"
    "jVWkTWJrMhKqZNEUFwue2gWb1xd4pH8Ir+gqt694hcdoDpo6S9WbX2HUTySGVg9t6cfuOnff0CGR8vzbAVlKOsx3HJ1JEuKj5hXkbn/VpM/GRU"
    "zMUoxw2P5pN6Hn7R0Wz5Yhxsr73qJxwx6lnEBZE6HLkIRjValVYIMNJpHUPUSFeKWNLl/hE6737jGDZN8ADxfS/MCO9ec2bPqTfRCjpI10/9He"
    "h5JZUEBmBDZ8plg1i8MunwuYDr/eO2EbaD9ReXWFh6Rl12AsAPD5gjTnVlyhwjmJ2P5uxh/hYvEFeDhx3qXMh8xjzkFHwy0EM+i/Eg9L6bihiH"
    "RhcJ7RggpM2BKjhJTl8bAfWAilOC4k2AAVG8kaavTDxp6C5IO/6hAATgKG4IbfzZXjt+a5DKyeg8+WASccy6FNBgpDaRsw7VxwWA7YK9i8jsAA"
    "JFlwjBZfjr5ftHkkpeP8wj9jxs4ZGNpYkdDAKtowNRIYyPkPUb0YDvivbv9z8TLg4lZdm1byB/Rsl0LIAM3qoB3Ot3ANBWngsbjDr4FotmQjOc"
    "LwFwwyWjf3pqfBFwHUPUSFeKWNLmAXaZdfZ8zfNGBxY1EoVSPQcqQnTJ5Uyykbe7NajVWkTWJqugY7uv5UxV6TwBQuCynealVYIMNIyWW/UyCk"
    "klLx/mvlim2xV/Exzg1XJgJwovv6BDI+X5pn5FKBx2/rl9zQMRVp4a3wTd6qCCSmYNnNZbDguibT6nnrvBh6bW5UujDC5ApDSNAOxLgOAtSh7C"
    "MRPPzdfcpgsv9e1kGoNHDnWnZwILSB5X9q5QiAJc86y5ACHPb2MlLGwuVmq9whMoaIoLhc9tAs3qJjnuiopmtFd/+bK6yJADU0uJulzoVOec2b"
    "PqTfRCjhe0B00dJerNr7DqJ5JDKvjNXrSiy+ZTsqTI+X5tgKylHWY7jk6jw2zk9W03PI6iyE+SbZffHOjtgIQO/Pza9ez/UcnDmEyhMvHbn7/x"
    "0grjCVoJGk7mBQlYCXI3XF0ixnQLOjpldc5EQLmXU7swKErAS5G64vjv1TDthRBIw/3NaK7/81Mjr3fW9BQ7IbdgLIMvhd6/MMhPaU93DqrVUR"
    "rSdLAJOOZdCmgwbE9qJRjValVYIMNPKnsixRKOX8FwdFJSqR5FG5lTKS3RN/Ygnp4zQnZw/+88bRlOMFrfVv+WREmyzAEU8WswSZm6a5DI/11s"
    "NcTAasdM2OviqzmeoLJnm56jhpNC/UL9o8klLx/msvpTrscKsZJCiB2VY9aCsmGSorkCU0uoHLQ723KFFd796RVIC0Py/9oSnb9TTm2StTDtiI"
    "sdi2Ae8MWDU2hf1k71x+t/K1rgfY6BGVD+OmO2gWbtbp/j3SCGfRfiQefNRy/guDopKVSPIUFPDhzK3/Q38fqQhmAlWOKpJ8P/vPG0ZTjBZ4pb"
    "dX8Q1hrLGBL6oKMr6pkYbI1Bn9z8GQ79sJftrarnDAPlrQWDWLwy6fC5gdO7U1abnkdRZCfJPVHxjhsfzSb0PP43+bsYf4WLxBXqmvvFujSAmj"
    "DtKcm+N4JKGISahi+md5KrzZvRRYzOJK7sDyTTzPsiyYRSfiCdWb6UQsOOM6V8gVTAS2HIZJEUv1mqWIFbVv8vtFZPdaJQjQNDbRY9aCsmGSoq"
    "7Z8VAqQdu3jGpAKSV9mDkjk6nrGhQZ5dANrJOpVgA/Gz1GF1DWizVj4mMpbtQHCqkOHMrf9DfyEDbmx6KY8C0WzIRguNI2Ydq44LAdsFexduVI"
    "JMeY/X1ZjNDQJhkJ7Snu4dVaoBiqQFofl/7QlO3SvXHZZ0dMrrnIhldTJoiguFz20Czd8tMXTDtYuF2mRcGxzNURI4AQVBH1+pkFJJKXj/PmGZ"
    "KZaL2JOzh/9542jKcYLbTUKylJfNLA2hXJYm59fbeb3qdGNOCWv5Bl3EQqtJmi2HBdEx0qpCQXxM/sEGB8bWRjzLbzo4CZ4TwxliKskZHHNAE7"
    "7kUbaDQIE9d47cUg3xsdlnZYG4MqDfC73APqwbJRaGEGQISRZaEOJ3VJVLWdCwRF0w7WLhdpkVbRmKHvuRCciGc1VXj2e78pxfpa4LJbpPCa0B"
    "0z3iANTS4m6XOhA1ND0tl/FwzTG/It756WmT9qNZaJM9v94uJASe7F4ZdPhcwHX+8dsI20H6i8usLD0jLrsBYAeHzBGnOrLlDhHLykpkYbI1Bn"
    "9z8GOzcYdfAtFsyEYnbCdrsUJHBEJGVoJNyn1lvKf21yvfAUH8PqnDrD5Q4iJmBmKTLC/l3xYwR7syeVMspKMgtX0157rxSEsggVXfOqZQ93Vt"
    "DbLRezYBgMy+P+KetTPxkVNJr//i5pj22GEDvz82yJBURtec2bPqTfRCjtFfIf5pu6GhnkI3vUXzkMDULKd5qVVggw0r2sO8R17vregodkNvAl"
    "sk4buHWHyhxETL+3xEjHZZ0x46a+Vj8CV8v+VGtt6t7wwyWjf3pqfBGJhu0LZ1GwM0ZnxXpx5lt50cBM8JgDQEPkoQIaaB62e8+gJPdi8Munwu"
    "YDSWAlEL4RvgQsWkpx51+DctiVV9XLv+hddp1NBgm0QjGq1KqwQYaRkst+pkFJJKXj/NfLFNtir+JjnBquTAThRff0CGR8vzTPyKUDjt/XL7mg"
    "Qp0lAuhKsevFfMKp0Nz/q0mfjIuMpk9o4bH80m9Dz/ExcApDSNAOxLgOAtSh7CMRPPzdfcpgsv9e1kGoNHDnWnZwILSB5X9q5QiAJcinJ+ARo1"
    "GqtImsTWPX6+RL4MhxO6pKpazpSQryF3Z+c8gO2CwNL3iANTS4m6XOhU55zZs+pN9EKOjdJ3MChKwEuRuuLpFjOgWdHTK65yIiAjrHjZwyMbSx"
    "I6GBOqXfyHHU3uKLx0dlMoe7q3UMECuqCPcZ/zJzWqUAm5gLpjNDxudkQqm9AActI5gwD7gd+gYEOhVtmBA0EAhgBAkow4UQGAHcB85PR/i8Nw"
    "bVfxeidm4V8L8WkH6/hfp9V+vYfpflYhwF+P5Hw+D+o/L8TZfyv978f48rf0+o/dmX5Hx/zbF+T7yX5/EbD5N8n8XhtS1NVkv0N67sfveweu6j"
    "qP2m7pmbo+rNnUrgfa52kBEWO0ibpB3LxGBHUgAAAAAAh5iD56n1V5sAAAAAl5i81TmapzHGAAAAATeV18jvWGM8JyUfBQUtA8vN9gAH74sGck"
    "KBi8bUZH9GWSNJE0MBkhFCLd83zjDgLW7mhVeyVseCiB8qX9bP6f//0hA9qvm4OZhDcx+GDeDeOGUyCt4DJXGhwoj2ClhMW6RwHFSWNyH9k1Hl"
    "CRN+SmWMXAAZfg9eTjGccU16YhxQWGRVxCmtbb4ZsY7zkVgFQX9SwXz0uVcC6s1T87QQRS2lrnRlGgXN+/h4Gs9Ix7JK7dauyIXBJBKOqVdIf7"
    "JiRYHB5/vluOO7hjzP10uWP1ihXVwDzvZs9OS1g7gMFpayCsmJTCIpWXAV1WGF78c/GZHYBTiCLn9wwAMxrF8uc06xUbqe4hgBdNTdfqyYMZkb"
    "WsgCLM1rifClzCNSg9b5eFMumLP7g5JK0U4evxsyBbEwCSUyRBg4vtYPNt/RqJfz6mKm6/a8EcSInjPv+Az7FF3jkTLqnL+7+2S+Rgh9A/BPGy"
    "B+CbAaECNGkjeyNoApSVWHJIAtgIbJJ32t1vN7We+6hFrwhZpdNZbUAGd9U5VcWf2ZEgt3VLI9G9x4XkFbzXJmRpuDmYFkJu9eBZFlFpwKBAuA"
    "MfigIrdvnmrFtXG9o2o/95m7sVG2E3OjuVNU5XFIrDIqz6q9NzGOkN/FTupL2WK/d44J5aic4KSMQH9t3aY0f7k4rL0w1FX7TBnci56dPQJWC6"
    "MAvTvhyiF5aKVdInBIM3hNxx7EMYQMgroKLiNhn+nqo9R6sH0iHku3ZKZ7ZMaFCo8Zj5CSSAyvDdroUb+EqYNtfmoE6MtDhTmZQRdZLZeqavE0"
    "YoveQjGDh2XEyTwnaPVuuU2/U4i/pfkZ+1/Jvx0HsiHsZrbs6Pe9RqIbe5V1ShRlTgyTzTS7C3UVkMTGReYeXjKdCTKNmfX7iwvAOXnzLPRao7"
    "wXAQK75UzWwl87RH8dUTHVdZ6RIhmoYyyMGCnQZeADepSaKVlwAw6K2EcArw2Qw/mOwv+tKxYeUqlg0SBtoe+qPtFKsmMvLlJdndLRqaIbbLnU"
    "VccHG32CPUt98oC6SmDWe/M99oyicjXwY3VSFD0GKfWmpIUDF42oyP6MskaSJoYDJCHBRTbuBp32/lx69Wk7d0WEU+ibA4kOQYdL8jGEuvyg9t"
    "KIs/jHmS+c6GcX3gBqIVVo8YaAIKyTDC+boL2z4ln44mEwT0YP3zhwhuOBcZuwCXFR+Qu7XGz63J25Cm6mO9HpoKVbwhXXNmU+nWG5rTY5GNqG"
    "soQwuEYKyppLRE8h6iEV1tkT7FFu/AcznkhIhRrdMtj6D5iVj3xBAnOSr9SC/KspCVoEbKsyjseax8dSIL0Sk1PY5J+XGXJFZObU1CWQ/b9SUz"
    "FLDZ2uNc7B7i6vFa8XXwzwOxhwq0ZHXiAE6r61Bz2Gj03zaDZvwPtCTyZnSh4iUasZshOmlAqVJEyN+wgEU9vLI0dnpfDmNUOtR7dWnwtuDLmL"
    "ofjX4YWpvxhx7sUsJ3e1EAk90PhSO6ohwhuQqikBmOtO3VHKxdaumltY4XlFq01m4/yTVvWirYatbuo0YGkeOSc2ljz+47GMoBOstL8WgEeNcH"
    "MDYucELviXivPVdCGhAAl4gsv8lseAHWhWbsdba9koa63+CwCXRpNSmeZfszs1Bx6pxvCjvwp7TFR6P+fv4o7Q2gJF2GjvReOwT+HK7v0jgZ3D"
    "N26a8JuOPYhjCBmY36Mtd3Iw26Mk+TlLwmrv1cZXHOyiJao93FiuEgUqKW7z1ZKnJp9nlDRiix99TSSSgCHbI8lyDGBmV5P4siY25atPhRxtfY"
    "EL97aw/VkahBzTUkqyVwOM1evG1Nrzxma0bChvPnYd/cEVtc4uN3WNdjRfphSUcXhbifP2/too3SxmvspLl0/GSA6q7QKY8KAp7zoX2O57hagS"
    "jVSVYP6cPo/DKK+aaoLxIqEk40kHy/oii4A/5tKyHN8PUqMxXgghYo/Zmsa6BhQMbF+WC1z/i3w1ZeE5rlmzzLbM/WykzrFq9a3Y2982jU0lo5"
    "CSc0fES2uyABquKlqQKAWbyajM3xff/SPxi2FcFh1UA3t4M2Wja3JPQ9FY+F9sHc1mIKnKYwO0hp3tW9CQpF1aEYG1BvPXfv8ul5nB/fw/I6Dq"
    "Yj88xfUYLDosID6NLsCRvjnlxOHvUrFy+ezTfUctOsKdGt+7N1tlynsmgMFqGkTwcPHY81j46kQXolJqexySxvIcCTJLPN+3sAUl4R4GdiTtAb"
    "eec03MVK4BnNCBGjR76YeXXdrFIO7blJcNTGp2NXXD21FDLsfoG9m+hSDfKqx70/VKrmqgyiuKmh9Cw8pVLBn6KGpKaL5c29xuEV8XW9QTE+5Q"
    "sxDc5MjK19dWGxKfFJazCFPIXcWee7Trb5FfLIwWT3mtHV1z4hZccDLbFTWfHz8ql82vIxgdGDtJmRrDReiD1sluAkxNXaL+klc9oHOg8uik2Q"
    "ks/yrIxWlN3bw8Q1Hu6fZAP+Kga/y0dOqQW9y2pej4zEHEYQ1XrNKuxqlqJkt36llrVc97HWV2C+p7sPrWipE8KLRXgeIpgGQT+Lr/1vcaqHSC"
    "pynlqNx6NhJLVMdNtwshP+w5g830h0pDVZwwGR/9WePNkpft0NQt78Y1/yPZbKV38b4qiptSzUMZdH4aKblC52URLVHu4sVwkClLyuRAZ25l+R"
    "b1QpUJ6XzCi590mDh2RQjVMaQwfW6SCOluAq/DZzKu/Jvx0Hr6dtprbtACWEIgHpkVKWxddkNUi5olssR2fg9fctZKWkz/OLsppai4s8HerYA9"
    "uku6C2hq+DwCTPI/4GxtmziUXNnbk8h5xv1AuXnkSwVn41N5cMzjG5a1z0kde96y6olo5YjShlPw7PCnUPtG/1ycKhR0ZJm+fRUbYTc6O5U1Tl"
    "cUisMirPqr03MY6Q38VO6kvZYr93jgnlqJzgmJlalGdrpty7oAABdXrhaKyemsoB68gPgNktrDCL7yheYixUHiq80jNj/mZlVUWZVN0Slq3ZMe"
    "2lEWfxMEZqwfNLwsj1+Q49eGS4HpqRUP8U+uHCxlfgTXmAXZZI6O8e85pCb8JWBx7heGDR5zFTkBTYgRyOzGVVw6wNONNRLKLFdCSMMP1Z0yFW"
    "AB+N8kJEKNbplsfQfMSse+IIE5yVfqQX5VlIStAjZV3npeRFYZMmlpO9Sh3vHF/Ndte/mGr+BuPnW2kU6dO+Wo6acOAMZ5ugvbPiWfjiYTBPRg"
    "/fOHCG44Fxm7AJcVH5C7tcbpJTjISFwrAi0aNrjDjQRcVjmqrXtfHqj7RSrJjLy5SXZ3S0amfEddzTmKhdK3lQKHPQEU7YfKSKHxQZ3IspwTRt"
    "Egr27kQ6xvg/og9bJbgJMTV2i/pJTQZ5QP7bu1BWfHbkptTFyYt0DbkBb2uzi1APkzWxqrmXxCuubMphNDAsaYDxx/ItkoRq94XUHuM7FJWOKA"
    "VdpaOr1skeUejnbJpJzNTGx7i78wJ8JRU53w5/dlAvM1GahzzCUcE+HqLSXEyTwnaPVuuU5pJahfW9bUnpicjjrS8TwAKyQBJdK1KDd2vNxVDm"
    "kJvtgmuyJ+bgB2MN8cYqripCeDwpZBPm8c2sNujJPk5S8Jq79XGVxzsoiWqPdxYrhIFKbRa1HyVwEvuAAJe6Ae4vYWBtONwSHQ0rNzdeyIGqUo"
    "4EA6ARnUNwPWJN8NkMQAkrOfi3w1ahe40zb1aYKMY2xKt9rJI0KQRuL6hE95oEvUsf/HYxOvCGqRc0S2SqT3l5IhFiWMVE0CVDe1HIL67QHdf1"
    "j4WhdxObT2xmHovqTl+mJFXa2ho1SBnunY9pnh0pfqKmlGWKIIeUh8wANI62d8jRIS9Vt+ERajtDaAkXYaO9F47BP4cru/MeSTn8QVkUlnrMno"
    "HSXJaZ4Rj2KrNuENL4aPJFKoMvDmr9+cmZNvXWrj8lzpIa8ABBL+SR3GuJZH6ipDa5GhBVm1wWeJGLTDAW/8iX0SiCi4jYZ/p63CT8UKaL4Wwb"
    "UzXTvBp81jN663yo25VS+5cr+ZB3PHzs3j0xdx/rvbycVD+Z2K0qaNAujVmRoTonBslgL8ysMUovCi8desgdqRunEhyoOqIu+JDmiamEXWjAYb"
    "QAR1mGEvJZUbiO+y0NWXhOa5Zs8y2zP1spMUwreD3T9qAxUlOu9xevbyZH1atbkooiUBqMNlrbjVOlxUfkLu1uK3Y/4WG5OHu8Ofndl1/Hme0c"
    "xTdBnpyWrrWSaHpRHsN9uRDr6VCpnH3mnCaNsxKZYxOGRVxCmtbb4ZsY7zkVgFQX9SwXz0uVcC6s1T8649YxXX+juGSkDuWzO3vlOSusKUNX3R"
    "+CHbJ6tI8CjGE5MWmMCqxsUDXe7binQCtipzTrFRup7qJ+eikKuuHtqJYtk1ZbVQQbAd+Sz0WrThMHN2Zli6g8wvb+xlpW1BmE4FLhBbclcBXx"
    "pEbuA3npNGni9BzSE32zt4dDfNIWsQbN4KPNpTpHOtu0oAeXw9fqBkvFmoGE107KIlqj3cWK4SBSi/1/t9HCHA/AL2uG9y9bze1nvuoRa8IWaY"
    "tD8a/DDJCX9SwXz0lsU+JeI7Y3P84ETGMqbun2QD/ioGv8tHTqkFvctqXo+MxBxGENV6zSrsapaiZLd+pf0KjbCbnR3KmqcrikVhkVZ9Vem5jH"
    "SG/ip3Ul7LFfu8cE8tROcFJGID+27tMaP9ycVl6Yair9pgzuRc9OnoErBdGAXp3w5RC8tFKukPeKjGnoKHRpp+K3GpKPGUIUhloDK8DxFMAyCf"
    "xdf+t7jVQ6UPLkwh9qo3KQpt17o5+0M8CMQvR8U4TN3HG4G3XMk17OYM8n1VycFEhZ3oWTcxjcqE9bVaFw9TSSSgCHbI8lyDGBmWUcGZhDS+Gj"
    "xU2F5qGMI/aA288wpYm/Igm52jDEewgLxYLwUJjH3Vkn0WsvbxqiNdEIrrPXd79hFCmxAjkdmfHtPcW8uXnOwgXJFmPNo/qzpkKsAPPWrBNxj9"
    "/8iy/giGIrq4L/Ua+O+t2FfrRCHn6RqmEsr4Q6XTu2pWfjU3lwzOMblrXPSR173rLqiWjliNKGU/Ds8KdQ+0b/XJwqFHRkmb4mE18QHkvow4Wb"
    "fxdo8l9iUMp+HZ4idjljPbdF895eSIYYnz9v7zrMgxaGFczc665eQzkgoDhmf1+Fi596UbnR1KyQFi26OHAPjqNd+CCHa7xqmZ4Kk9TOCM3EmH"
    "N6G4H+1ZgnYgiAkdqsMOkVBVeQ4EmSWeb9vYO74wlxmDTxt3Vt1DZIR2uJAZAi3yNPshDp19fVOVcyP21zyvhpBFi/USCyVZsW1Hz+ePQlLVN1"
    "tiZ3Xao8ZTjLSHSkNSaAxIxywAvfqpqUEPc3eqONgYr7oPiSWxoDAMl5U075He7cbznTiF9zW5NzJRJOtIBDocnzXbXv5hq/gbj51tpFOk2X8Q"
    "VerDhT0L8YNdql6YaSu+lVRj7Pz0kaOz0vhzGqHWo9urT4W3BlzF0Pxr8MLU34w492KWE7vaiASe6HwpHdUQ4Q3IiUlKPJXAS+4AAl7oB7i9hY"
    "G043BIif7kNgwt97Zxtu5oVXs6KTEvcE4a0Azk/3Acl9gFjweAGHRYZsrjFeGXHxO6oBbp2/BmDOIxexDvRMzH7le4PRhKKoMBcoTyk4/WwVXW"
    "yX1PnDaFeHkAvpxrXhNxx7EMYQMzITSjxLu7lOwblwdktgahMEotJPNQWjpaAg2hrMbf3dAR8wgfrh+GXLob1w0Essk7Okj/Jf/yKe1szICX4i"
    "Dos0gpUJ62q0Bs1aHOWQecelayKyPC9q1SejjXVpaBO5DoGoMk9HDvtXN9OsAyc2ppuWukiv/MlA/BV/uznNqURlMsSPtnvmG5HtS5xiBO5Dor"
    "KEf/XgN2kDEZivBBCxR+zNY10DCgY2L8sFrn/Fvhqy8JzXLNnmW2Z+tlJnWLV61uxt75tGppLRyEk5o+IltdkADVcVLUgUAs3k1GZvi/AF6dry"
    "Rkg5GO9rdCQscN6wLMYCqKawM9s7g/QFDMY+0imGJURQmQYei+pOX6YkVdraGjVIGe6dj2meHSl+oqaUZYogbcc8JUdSF6PinEeD7G9La+6YSi"
    "I4AwHYPwp8BKdNG2iZQTFtWKS/K6FXoSZKYm66hOxi6tWyEy3eECTchkSE8OiC5+wSGUY4Vp3jUqJioUUIR6T9lK+7SKRRqhIucwjZPKGaJToe"
    "qG5E0C5NNHAoY21VKR+8KBNjMNRHHU0RuAI487mu2vfzDV/A3HzrbSKbDTJyUwAkm9RvYApLwjwM7EnaA2885puYqVwDOaECNGj30w8uu7WKQd"
    "0gSr8/G+C+N9qJh07ai8J3W8Px5s2/eO69r49UfaKVZMZeXKS7O6WjU0O2Uy/77T6H3i3WMV1/o7hkpA7lszt75TkrrClDV91Qjj/Q/HtxW4U0"
    "v1W0U7IwhS/gPcttw/VsXqBAkfihjIAtEVpWtsGLgNq+ggSAZNTg7mLoy+Yn2aJcZo+MxBxGENV6zSrsapaiZLd+pZebCZieQ6vJUAtdEPkxJp"
    "7v7gk1LDL4MODddof3epgmB6yGlpbEX2oshr45J3G8KO/kjxws2KoDtkmqmHmSCA2go2iwmECGsQGwufAb6Q6Uhqs4YDI/+rPHmyUv26GoW9+M"
    "a/5HstlK7+N8VRU2pZqGMuj8NFNyhc7KIlqj3cWK4SBSl9zjMzzC4vNRkUnqRvttYk+3ei2+MCJ0Rip1BcdsmA+IE7kOe7mq3+UaNLfzamm5Jc"
    "FRDLpVH4STa0AX9SwXvO5VLC2cs2xVSuSNmnRgfbf/IZYRmaZHxJVMWv3c+ezqkr6z4dZDFPx9/FTupL2WK/d44J5aic4JiZWpRna6bcu6AAAW"
    "uLWUNu8vyBxxdwun+p/QUpKYNZ78z32jKJyNfBjdVIUPQYrLSQoGLxtRkf0ZZI0kTQwGSEOCim3cDTvt/Lj16tJ27osIp9E2BxIcgw5khMVpcW"
    "en65M/uE2IKB7zbnM8HcI066Ci4jYZ/p60J7jjcCiYUk05Q51DycPDp9wiyvyHvEb2dr0tK++CgQFeVPh8x/vlTNbCXzNnpZZNpf2KQiMb5iz+"
    "30YtaARTCAZFdMi4vutnfI1AuCQfbaOoDV1EP/33owc/vYnqKcIRnpLY0BgGS8qad8jvduN5zpxC+5rcm5koknWkAh0QLKgSKRilu4kYObtweW"
    "WKFM9LLJtI3JBL/2FhcUXR17zlV0roKZtDZLJv5fSSoRq6aWouQD7ImMalZt/9fBt0jkFnTONOs/xJf2EGrRmWMaRIHXHOGHuoCaR2Y75PhteS"
    "MkHpd8i0THuQ0GckkeHQ3Ux3o9NBSreEK65symE0MCxpgPHH8i2ShGr3leI5RP+YuxLAiu0CmPCf8iY9/WPhYDSkAWI8XN2kzI1hovRB62S3AS"
    "YmrtF/SSmg2MSIu9zTEZtqomMqtaqhxLeoWN5UWe1HfPPXyf1DcOvI37D7ZL5Jm+V0lgyxZs1Cm741KvX7WatedlEVrJh1crBiRjlgBe/VTUoI"
    "e5u9UcbAxX3Qe8agIisvyMjZ0NxmsW5FAvP+2E0PgIQqXIuy0zRfC6Gvr2PoIzVAaxCAgHWhSWCmSV3ugQGlSVeGAECSnFhRAYAFwHm/Yx+x4x"
    "YO9W2/jB87+OTvwzrAAAAAAAAABXKkhNAAAAAABXLSOYMAAAAAE3QOwgNSSyZhN/ocFNhfsUj5MzB+1WloPZxww8LBIRoeUQRaPtHGxdrfu59N"
    "4qDiD/20aRSE/hZEfL1oX+o+PPIWHQ3rZAMQAmur2fiw/otug1P5Kx/bDrXEhvpg3xAnq4Rq1x+peGhzMFnxGtkE03Pv8wehO62CMzu+1cRnAs"
    "s2WuMk5CIi0FjYOAJQzQQeWXUjZk07OrCXSCmuRpvSWIqMeFSfyiOtF3Hss3VEOmlxaMZORBx4Ik28Nis8QfBcyv1aOJLXJbeuprHiTJk+Tcod"
    "HEWttHt2EO+Ld+ekMo0/uwcmTvIWHQ3+O3jah+rljotug1P5EkUoZDjAAMD7trsbHKUMH5ptGLAZVxgXGZYW9nHDDwsEhGwxotXll1I2ZYbm7T"
    "nJlimkgXDEk0D+tQmWD9ouTENrKz/MIqWFVjOCbPjhb94INb93PpvFQcPdKpPCXVT8H3edQe3yneSeQBs0bVmlrTUL19qRBvCbfFkeCnH5I9jD"
    "uCOduLdUr2ccMPCwSEgeNL5u3wSaepmtb3+YPQndbBLim6VSb6DLZJyPj99F/uHPpNXaP++4Vdy8BYCwWO9iKjHXXPiryy6kbMoirmrW6ESgcY"
    "IEbXxVzQuooZ9KdlmVlmRFLtvtQ26Y6dOyykIwAbkhPpCHgZww8LBIRE3BbbGcNoXKs+5sHJk7yFh0N9De/fcKx5pTf9olO4mp/i3fnpDKNPrC"
    "a1mBEplVWVh1riQ30waUNGmOcbbQ6BP04sSYrGbMRHIHjJfYH9dQjzPXLS3Ea4sGNpX5LsjGfOEdKqiQS6DXIgQzPKTONtxL0nBn8TBlEpD04s"
    "iqrQLOiyRFV+SPYw7gjnbgcnedQe3yneSeLkpCVfbRL+HCB18Ra20e3YeJVw4ebM8ondBHh2QOIAd5t068grViIy8AFbE/pQGMV/oDCe3yXVhR"
    "KWIqO4VaKZhCNXE4iuqvrn03ioN3YDxAOeEuqn4Oz94Q9vlO8k8QEgaw0ygux5c+KvLLqRsyUmIPnjHqaoE4G1ZlfFRjmCmAFBOtzP8+8Niuao"
    "WUhGADckJ+HzU2T2UHqOGi0yahXohrOpK3GuvKpknWbLwaY20e3YQ74t356QyjT+7ByZO8hYdDf47eNqICou8qB/XUI8z1y0tneEbVMpEP8cGZ"
    "G17di1B1as0srWyEHLff/AUwsO9w9ysRa/3O2XfJHsYdwRztuuWIp50l9xnCm+BHlofI6Xzdvgk05538oq9x+xuaYngZZjh6BogHTLnqz/Mmop"
    "r+FPe7DPErjQg1snqt5Ea2QSA/S0/fKZAxsjlriM4Flmy1AcKs+drKz/MIqWBkrRFy87Gz8VwvvG1DyvTaZvXQRxdCF+n774GhXA8U9C8KIc9P"
    "EWN6acYqp3K51B7fKd5J5AGSyzK+Kb+O4z5FfiDnkuQDCl3MyH82cSUvqIBd0FZH6ZQXcgCh0mb79TdiOslIHHUZOFmQsTh9BKRYIjzPXLS2Oh"
    "gSr7aJfw3Vb9Clrf2lTcf8/Fprr7G1YE1rMCJTKqsrDrXEhvpg1NsDT5EKkRFnPWjFgMq4wLj+Gb/3mPOWrfeqvZAQivedrhkopezjhh4WCQiH"
    "6AmtLp1uWVxSdgQzR8CLmVEjwnStboRKBxggRt3EC3EoatcZz4e5WItf7nbKwqaeyXAOQmGKqMrIGsNMoL7yB/XUI8z1y0tyHfXDM/EU//eoAl"
    "2rkPjl+Tz8UqTfLZJcdrHFgCuHACvptk0KFg2KYa+vsa7qamqBFTbxMPszPdjTwf4KPBqSJAzBNnxwt+74xRaq+ufTeKg3dgPEA54S6qfg7P3h"
    "D2+U7yTxHpd6IdNncI/5ip3QiUDjBAjahUsYiox4VJ/KI60XceyzdUQ6aXFoxk5EHHgiTbw2KzxB8FzK/Vo4ktclt66mseJMmT5Nyh0cRa20e3"
    "YQ74t356QyjT+7ByZO8hYdDf47eNqH9CCGYmTUU1/CnvdhniVxoQa2T1W8iNbIJAfpafvlMgY02w/rqEeZ65aW6OTu6kNFemwtfHZnG24l6Tfm"
    "biwY2lfkuyMLUGTHJY2wZ1cZ/H0Xb5i7HNYFVZSEYANyQn1XhPOoPb5TvJPGbOaIi0faONoB+XGrcH/aJTuKK4ncWhWAw22eFEBkmfsuCtsqJU"
    "fl7KvHL6L4GypfEELQR5//I2CPWuGyZLZlwrOd70eDgrkNFpk1HivmJJJBodnIcAkM0nSdyxrRxiAnLOXNES2UiH+ODMjaOH0W7nrFWGtz+YvK"
    "LD+R1fVIAphYUtk12CJVRoZsRdPa1z6xuWANFdNF+8Ie3yneSeJ0EdL5u3wSacPYO1ZVamgrKcEm+GcdWO33GXuFkPjl6vX5ysBhtsy67wZkBg"
    "6WXMovays/zCKleEaNMc422h0CfpxYkxWM2YiOQPIdlnmC9nHDDwsEhGh5RBFo+0cbF2t+7n03ioOIP/bRpFIT+D6CPDsgcQA7zbp15BWrERl4"
    "AK2J/SgMYr/QGE9vkurFkBgvZxww8LBIRnB0BNaXTrcsrik7Ahmj4EXMqJHhOla3QiUDjBAjbvCMnNsGdXHQxo/A8TLSRvRVZSEYANyQnz1LSD"
    "FSbJ6reRGtkE3wcLQR5//I2CMzu+1cRnAss2WuMk5CIi0FjYMxIGsNMoLseXPiryy6kbMlJiD54x6mqBOBTj8vWiINE+i7fMXY5rCfkBZs46jJ"
    "wsyFicPqb6LnEnKMvoOwOrieQFi4oy5+GiX8N9RoaMWAyrjAuOIX5ysBhtsy8pS1v7SpuP+frV5XV7Ta8bA/rqEeZ65aWzvCNqmUiH+ODMja9u"
    "xag6tWaWVrY8njotug1P5EkUoZDjAAMD7trsbHKUMH5ptGLAZVxgXGtTdOWzLhWc7mE9DNjqSprOlg7OuYS0TiOskY+ERDqLWt5tBQWct4lgMT"
    "fa6bbq8U+dSVuNdeVTHWBwtBHn/8jYIzO6+LQrAYbbNF+oaTP2XBW2UYJogSGzYfevZOo/77hV3LwFgLAWvwmYLPiNbILNwqYPQndbBIqr15A/"
    "Gik938D2ccMPCwSExLdIIS3MyoS8Sy0SFXS1ajy/DJNlGl7q0Cn64AqN1CR7uViLX+521gvLVi/J6X2n6bFAD7gd+gUWWhR1mBA2MAhgBAkoxE"
    "T8GAFMB/j+k6uoDvwr3/T+L/E4R/B4zY/Svzdm3N+O7B0X2MS/Y6F9R75jn9G7vmYCvb3bqX0xkB1rcG4vT+o+HaY+zUApQVGXpB0C6BXAvQXo"
    "L0F6AAAAAAAAdxPHbhHbSAAAAACHFD813pSioAAAAAB3E8duEdtIBhe3gWpwcPP3AwIQhKrMygC1uRgL6tbvJN196gphF9cDeBsHUt3NxRT7bi"
    "DMyKbHhNY2pkVgI4n//kRKGSuMPrEKqSdEhJBjjErgbA7T9j7iw23d6DOdp4ihJsnNVRQ5QIX7xqzRvpEQMDlSmumhp0iHgA4HHqxj/ikYfrHU"
    "ovLnzJeWAIZiGfIq18Sv0LeHIlD1wG8f2l9FFTZqtd1CA5Qb4arcQ1BCwrbL8C943fTbFhEs1KSyulI1WYDdVrEdbh+ywHJRkVqTRnELn9Bls0"
    "Yk+3sspMQChoFS8R8hew+eXejSCKTzMEBTYjK7oRVOAQ/wFk7nylDtqR3x3F0+A7/u+aHkl7yXCo8oLX3V70If2dA7edMhCOI7805mFus8clfK"
    "LhfRw99WP/zjoyw1Z15AWeF2gTXUKIMDC1p2aIB5ACuPabJghRXEqzLFkTnJv1LntJ4dOHOqtdklzqFEAvbT1UHPbr874iiz6hzYxqsArmwjfy"
    "ELErTKBIYmNT1j36aieQ8vm8JejzNVArtMrGsURv1onAtJ/WB2sf4KqOXRxoYwnK21aOSjqVPJbcxlVhK8Y9UllJnomUACGuKxI+7q1kA1yNgj"
    "P0fQntUdjmfm7UcVV4NhRdTJpNibE0jgTGR5bXydXQWyXtLqy9WCE4Hy6hR7R+BCTmL/M8rWsGcQESOlz1Xkuo7v2qkAKApdOPIMJiCCKlzSPn"
    "x3ToW9I1XGa+UcKsqdClSVMxo4HwhA63QCyxOzldcj4hKa0HUdWPIYoWvSyYANbB1+iJR/SxuS5wTJtqvSU3VH+uAiD7Pd4FrrtVL0hmmY/G/q"
    "QKKn41wRn4AkEac/kuBCEFP2a4VWPc0SdFX8rxUowdaK26enuJpMEJfC6Cy58Ib1q8iVgHtlzjua7P2q8CQaYMzl3yBgJDeTCAovd61OV2m6zx"
    "yWJpjMpkuhOy2K21B88u1Cyqa/YPdWPP3XpA55RUUVTlYsIsbkTANr5Z07JK6Kn9YK+QfFn9BVKo4RvJCwaiWSW2DpAWXMSvHlo4dLYI8PG636"
    "75a/6fz3B4d9dd6DtYg1MYw3L5rUskaWxfInsPuG3z9SzKlWJKk5SMtAE1VPyh1IlcnvrZbPJiVoONwuIxHnTmKtT/MC+JSWpfNLJW/nwtvtx7"
    "a6LWltDEyYlknHmr9lDdtaOSjqVPJbcxlVhK8Y9UllJnomUACGuKxI+7q1kA1yNgkXShWjF0IULlvcn7xlU5MTl3xR0qSG1yAWWFwpY3U8fF24"
    "KxxgsgcqX2ZYS/MsCg0ZXUBxEmR9W0+IBQ/gcHwyDTWnpq4HMCoTEHMVxEhYuRnR+auVEhKe/RPAACzJMbQOJV5Bc2Eb+OpFOhUvSVrDZwLca1"
    "o+dWOSSq1/O+slk9E/fMLU5o5BZE7QmokyWF7cNsmaAuLuUNbw4TUW6yv86AToVd5OAzdkCkiGm6zxyWpXMJFXvCCGnSVQ6yhFHkkGLt91ENRt"
    "FCN6OV6oodU3hI/FjB7XO9jzXQS6dcylJk03bke11xavqe66kh6pSbTby7ALDW9H59QfoyESW7qKXcQEe0y1Lqgs8MBR53XSj7OAze2Tr4ixSr"
    "jRxYfsy//IlwSIwT0p3VoF0NOSy5kpQoci3ilUUc7LPaDNjU7lOBRd2iDRzfUbxfXVCTRrzyPCnyOifC2+6VkXi+aY0/dQAM0X9faEz24lvPYh"
    "41K06byslTMZm1LTsaVv+WlhwnNMyckAi5GWfjZM2JWb94EcanfndE8VDSlWCBM2PcX/A14k7AuZ+azJMIk8S1EqC0X0deebo1Foxo58lGPjRs"
    "hzv9hiBQgbAUVCVihaNzHufJoHOJFjdC19yFQL5g5CRRrJ5r1PD0oXsKWN1QoP47CCazrGaU0PHXJQ0Jo7yjJLN3djwv3jVmjfSIhFmp3uI5OQ"
    "blDcCHBFl7ZTnFTW8ZuGdS0m8C8c5cOD1L1sd8CR5VcKjygtfdXvQh/ZIlEQ5amU+wpYDUcYaSFwJjUOPqa2Q+N5Uu56eJ9wDM+j1GcELzBgJZ"
    "vgiQCdIt5oBKBodiRcipmdBtUDWYLkMcGjDURFqb2W+rFdWzon75hanNHCNCVKDjcLd0mHSrBAmXnoSWa3kqGnCfhcNAYcAAA7NUnlaiRMc2Hn"
    "GXI3NphbqEU73H97VeV2D04tDv6i2UrcvbhfNYbz4FJ1raScpGWgsZj22Gpcui86YLHO1II1vvRssbZW4U3efBSKi7L7i6xWtbMzmm8YgWTjkW"
    "y5gO83eDMwdQ5UFHDgBf0s0kKhgcZWQoA6Mql97hLCX5DLMOK6J/CpmtQEjAvZ2anfndOmBsk0B1oUoCpkn/7oEBpUn5hgBAkpxET8GABUB4+r"
    "LqlS6VoP4PyZl3q+qex4pAAAAAAAAFcqSE0AAAAAAFctI5gwAAAAAFcqSEyBB0n2t+zk1BYMOr5pTKfjnDFTtqqQeAG2Vrq0o8YfFzjLcv1Gzf"
    "9Xp2ySpCVbnM6+qEzmL77akltyEC6AN9z6a2XTutrYcv9EImXnOE0RobS2hIBB8uS0Mykl0OETWw3riZAfSzlJZQybII764JixN3Mx3sHh5yag"
    "seje5GDEljgi23otlSgrjPc158q4tAWzl2lauTnTZZQdI1LoKYEeb6iklJjZ/HCTECQdNlg+7KdGmFz00tXgsLzVktDMpJc4uDqXQKeBb4cVKQ"
    "zGIXpfLgooIbJk6M4mW8rlK6JCX6XJLbkIFz8J+SXN1+IXVQIVT3i/eVK2uNy3ItemnGZSsOP03A62Gyqae3ymPhPdY6joLUjs79aCWswtgjKS"
    "4ntiG+QV5BQi1RZDzSURbsG/iLmvEgfb8bkm8ze9TLzmN5srldnIzG2ZOL5fJNhiHB9C+3sRzmIBYJ0iy0y1ly3gkT1yxT9jkmaQc/grQPZKbZ"
    "La+XBRQQmfirE1YIYO6qQOhQoQamLjJWRZCj2/JHa3mb3uMo2q3Qwg9qT8kD3LHpR4rLEpVJPjpDRDxe1nfuQIop6hotGoPj4T3WOo6CxbG4h1"
    "fNKZT8c37oXfLgq8vQrACrQfah1l9AUi3yTmK/QHK8FPQ3sw6TXyqH73p22w+tvilIuGvdsc2WVgRe1BFVcsg9Xg0efxckubjwF4W1sOX+iFCs"
    "kDHOE0RobS400wsojcL57tbEVQWjdeShecUg6Doaje5GDEljgi23js87QrMcQPX/XMYIqeFTG2ZNuP1RQCb44SYgRu6U8nEznSA22GJKjNWYbE"
    "tb8kuZ/W/I1PnamtoKh8EkqcDQeMlvbxdACr0PzBfeQGyh+jbMnWK36N+HOeE2bHvfvcblBuR4uGvwZOmxF5qyWhmUkug68LqP5hS/SFWLkfdn"
    "eDXqFrJVDk8VxeFoKkJVuczr64EneNIED73W7pRCQo9vyWLKoDx8v9Ea76RACBM5e38qa68/J3AKqhn9O188IwC5Voou250yqd2pacBxz5VxaA"
    "tlxDXBccvkUKIjQAEUl+PzxL7TpLGNnAmqsAysqYDPv1TOrrls7MWNkwUWsvWAgLQlo1CHKe43KDcjxbQ0YRmRPXLFP2OV66j+YUv0hVi4nQV/"
    "jSCJrJOKW4VvF+TthLNRxYFVhSngyudU16hbZNUvEj9MKNqt0MIPaiVQRlaHQVknyCHUkQor0fCHVf0zZIcIAI9yx6aeRefJQM+/VNMb4K6r/X"
    "zSmU/HOCObLHOoglgterTwSvLRqE0jOOfKuLQFsru5GoHGuqlmxs4cpCwCSZx5oQJ3fbAa8bxThSKqSbK7/DNQX9VjW0FSWkHP4K0D2Sm2S2vl"
    "wUUEJn4qxNWCGDuv8VmNejvbUktuQgXlGVSa/JHa3mb3uMo2q3Qwg9qT8aLVaEiY1AAikvx+eJgIypN8xvD5BKhazueMPavPkoGffqmgW7OcKK"
    "As+TNKCNW9P4FExCPI8ZLe9BtdXzrOLGIYTiOncO941LoEE907gFVQz+nZ+J39fpdG1IlmZNhiHB9C+3sMm23t4RWKDVklxh4MDotCQhzrGKtF"
    "Iqk73bEag5vydsJZqOMvWVHPwtHzZ+H2+i0p/nmEyG1l0sa1crH/jVlgl817IQRbgtOh6i8DJOJb1IOrLWJNBuWd+5AiinqGh93EQTl8ihSEX+"
    "s5X1IYLY9Q+fHBknL6Tv6tiDu7lMfCe6x1HQWIi/180plPxzfibEM8MCUYHRhA6+X8h+0L+uYueB2jWVTT3KupyYbpraGz3RqGAvb3UlGgtegd"
    "eFwbhQ6TXyqH5bwaOUjOJlvK5SrbOacNyBA+91u6Sz5gq1Ht+RL+aYXM3vWjcEk+PUU6HpVH2AfLktDMpJdDhE1sN64mQH0s5SWUMmyCO+uCYs"
    "TdzMd7B4ecmoLHo3uRgxJY4Itt6LZUoK4z3NefKuLQFs5dpWrk502WUHSNS6CQN2JyPqqBCqe8X7ypW1xuW5Fr004zKVhx+m4HWw2VTT2+Ux8J"
    "7rHUdBakdnfrQS1mFsEZSXE9sQ3yCvIKEWqLIeaSiLdg38Rc14kD7fRDmyxhfuaqK3CkNjuPceszkaSJlsPxEYtuMzeigLPkzSgoNap7+v0uja"
    "kTCAqrbpuBz9Rs4BArffk7YSzUcYlNW3pB+mJ9SSEcFHt+RYh5d2Iq4Cx2c82VyuzkZjbMnF8vkmwxDg+hfb2I5zEAsE6RZaZay5bwSJ65Yp+x"
    "yTNIOfwVoHslNsltfLgooITPxViasEMHdlsDoUKEGpi4yVkWQo9vyR2t5m97jKNqt0MIPak/JA9yx6UeKyxKVST46Q0Q8XtZ37kCKKeoaLRqD4"
    "+E91jqOgsWxuIdXzSmU/HN8jEY4BV5ehWAFWg+1DrL6ApFvknNCgqtml/5QterTwS0sYRj0FoLJypqP3IeILjl8iglDWcmNn8cJMQI3dKeTiZz"
    "pAbbE87slArGOSLkcMfpuB10xelP9/oziZbyuUr2B4wAvvtqSW3IQLpT3lZckTWy6gKtXKx/41ZYJfNeyEEW4LToeovAyTiW9SDqy1iTQblnfu"
    "QIop6hjw+8jymPhPdY6joLERf6+aUyn45vxNiGeGBKMDowgdfL+Q/aF/XMVj1k27rrWF06pM480IE7vvWAeRMwsOV9SQHOTUFgw6vmlMp+OcEc"
    "2WQSUs9BQWC+ixcetUbLGKtFIqkqlZUS80yf32dujOTvL8KU8GVzqmzlncmqXu30wW343Dp9MvOcJojQ2l18suQCD5cloZlJMC2lTG28G9hjMt"
    "579p9u8pCs51lPZGxBw4EZjmYTrG6yqaelkb23MnaShIhrXbEAYWkiZbD8RGLbjM3ooCz5M0oKDWqe/r9Lo2pEn/zGIXpfLgooIUiVvb4pSLhr"
    "3XSRD21JLbkIFy5HsXVhjexBjK0OgrJPkAHrQd/7rKofi9z4cxzimcKRLy2EqoEKp7xfvKlbXG5bkWvTTjMpWHH6bgda4lWXJAGABWVTT2+Ux8"
    "J7rHUdBakdnfrQS1mFsEZSXE9sQ3yCvIKEWqLIeaSiLdg38Rc14kD7e3rr0nYF1Us2NnDlIWASTOPNCBO77YDXjeKcKRVSTZXf4ZqC/qsa2gqS"
    "0g5/BWgeyU2yW18uCighM/FWJqwQwd2E6MZruN9D50b3g7e8NrLriDOX+iORjardDCD2pPxotVoSJjUACKS/H54mAjKk3zG8PkEqFrO54w9q8+"
    "SgZ9+qaBbs5wooCz5M0oIQ3W4yLCker5+0A6xnPSkKznWU9kbD4DHMm8vkUH7PXaN+HOeE2bD5Snk4mc6QG3aA+4HeoEGaoUCygQOEAIYAQJKc"
    "QFEBgAIAcMifkD9+AAAAAAAFaJ628wAAAAAFaMumjYAAAAAFaJ628wBbx1zL/k5x2QBhHGtjTntzBvbvYNrh7WapS0JolPj/0qdtKhQA0FyC92"
    "ae1+v1DBh2KSJqEYHqUTgfmHsp8y89u/DwKgp3tpp3RypUcn1JuvFon+QGOf0cqreem7ZMtWfxF8qLetBNIVMmePXsxJeqJyQT7xe8tWNZDXg8"
    "TZ8IAHWhQN6mQNvugQGlQNWGAECSnFhRAYAEwH+d6ydXltrXOTgQVP1MfTvAAAAAAAAEZwPAAAAAAANnbCAAAAAEZwPAAHH8olizMZ9f8jDTay"
    "tBf47mCrpPg1fbUiwQp6l9E/fNJvNA0bIsntbiqoqM1WVWpr7K6vytWwz2z+jk7Gme3K7Nz6eqyq1NfZXV+CGU7C/4POSW41IAoV2BPYNT+L8j"
    "Psr/3vFp4Z6IHCdS/UmMCMPZfZ0TdAg1af2bP14la69OlOy+hD6+xt3hqiWOBhH/R4mho9Xt1ydDN3dwRST+RrD7gd+gQQKhQKaBA6UAhgBAkp"
    "wkTkGAAgBwg09q/3/gAAAAAARfKSEAAAAABF9f84AAAAAEXykhAF8sQtwB62ghzZk+WKLDVRcyfYQZJ/RVMqHKoIPZJsOPRTzOleFSFVO8xds2"
    "onVr5iIieb4mlT1H2lLQmiVEc+myaHTKgmUXX2PmQSiTVz/Z5suvpod7XEdg6yiKNX1pVRnjlG09wEVOcUsZdhHvApMHoSC1EjAAdaHTptHugQ"
    "GlzIYAQJKcWE5BgADAcAAAAAAABGcDwAAAAAADZ2wgAAAABGcDwABlQIR13sbt1BIXlalc70QOE4c+Wz8gs1hSdJ3G7VlPDtlTstMA0AD7gd+g"
    "QiahQQqBA8cAhgBAkvExRAYABnAM4Fb9AAAAAARbP2AAAAAABFtaa7AAAAAEWz9gAFtYzJmevrXuszrEN/79ifR5WbtJNpx1qBrCQYRGQZPtWN"
    "ZBWxm9m+HtBgKawtXTK8PCn75werHGHExyk8HESpnH7QZL1fQ1RNCPP8Bg7Gm0lrBkpaOE8otF9onIgN5Rs+Pm+EBGgnefNsXhvgDaI3ciXgDh"
    "0X3D4atv2P8PwoLkOQctBVDjsziSnfLvK5qjb3U8hIIdkYYu8y4gN32D2AI4c1eVie/WkR5JqNjNrwoqarQ7bqBAZnCBlKSb1dTTzmje8yNSPn"
    "qR8bY56BntlNMtisydtBTfeHUMrS3AAHWhQRKmQQ/ugQGlQQmGAECSnFBRAYACwHDGm9XwFsJlLYAAAAAABGoM2AAAAAADaiEUAAAABGoM2ABp"
    "/ptTjB3o2xXp0p2YecYgCgx4F8LPPO0nB7OovUBhKkZLMvNBDlw743xob+Ln1vZXiSOk0cTH6tyBcqhGThp4g2vzqD2+V0ZmtlJ5RxdNO/Rs6/"
    "Gk4WCb5q0UKLo+0f/xLZak8/sadOvwJWISZNJnxUlDhhW99JU9jqF067syXph6kUsx079J7vwtcrXrgrmtzKcbQSMhsJOJDYIeyRYQlYzLwLAl"
    "L7xb9hxLr4d9Zjp4Ymh/gM+baB3ZNlSjRAywSPEzOhssD2LLuP46vyCRQouj7Sn7BIwMytxA+4HeoEHxoUGWgQPoAIYAwJKMPEuhgARAd3tet/"
    "jc5EAD5/BwEIB/+gAAAAAEXykhAAAAAARfX/OAAAAABF8pIQBfYcnCELIx+c1aVgNLmVpEk7jBMUGgNzqt8jFTQSfioYLUi7nxywp7VFFkZoiF"
    "/oomlQC6RsA7bWWZsGkp21s7u47Qub9zrkKPR/42EKudn3hFZL4a/rNbYcPGnyWhHN80lhY4cuhiLzo5Z4IOczm8viAZtiB09OQUM69oW4zIuX"
    "oUTiM9JJp0cUzu6mB+l1vwv8qk8UGw8pABzZRHSvBKA+tLh0M7TZ2F2yCGYKDwSXF/vgbKA7+vqwEMQxu9xK9o8E6hqSBCbUDMVLTeC4PVQcqo"
    "+nP3PAx5dEzvzxTAqVwMvLS1Oo7+HzL/mUh/GKAnirvNuDEgmFgchPE+GtbyN3EyB23MNFAJtqSt5h703tdbydEh6C7/cDwqbjE6ZSsfikz3U7"
    "sMD54/O/f7MgO8TEGuIm1Ft+LTfkefjnCKJncgHO/HnrFjErcLZANdW24C1OFQhhI0LNEraeOQAHWh0qbQ7oEBpcuGAMCSnCBLoYABQHAM34AA"
    "AAAABGoM2AAAAAADaiEUAAAABGoM2ABqKm6gnqaSOFnnw+b3VLfpW/N6rdwER0+mzjt3lWqx9orHqoD7gd8cU7trkbuPs4EAt4r3gQHxggGx8I"
    "ED"
)


class TikTokScreensPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        self.share = None
        self.on_var = tk.BooleanVar(value=bool(app.cfg["settings"].get("tiktok_screens")))
        self.link_var = tk.StringVar(value="")
        page_header(self, "TikTok Screens", "Your full-screen scenes and a fox swipe, on TikTok LIVE Studio.").pack(
            fill="x", padx=32, pady=(18, 8))
        body = ctk.CTkScrollableFrame(self, fg_color=BG)
        body.pack(fill="both", expand=True, padx=20, pady=(0, 12))

        card = make_card(body)
        card.pack(fill="x", padx=8, pady=6)
        ctk.CTkSwitch(card, text="Share my screens with TikTok LIVE Studio", variable=self.on_var,
                      progress_color=ACCENT, command=self.toggled).pack(anchor="w", padx=18, pady=(16, 8))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(0, 6))
        make_entry(row, self.link_var, width=340, placeholder="Turn sharing on to get your link").pack(side="left")
        make_button(row, "Copy link", self.copy_link, kind="primary", width=110).pack(side="left", padx=(8, 0))
        make_button(row, "Preview here", self.preview, width=120).pack(side="left", padx=(8, 0))
        make_button(row, "Test screen (6 s)", self.test, width=140).pack(side="left", padx=(8, 0))
        make_label(card, "In LIVE Studio: add a Link source, paste this link, make it fill the picture and keep it "
                   "on top.\nIf Windows asks about network access, allow it on private networks.",
                   size=12, color=MUTED, justify="left").pack(anchor="w", padx=18, pady=(0, 14))

        card = make_card(body)
        card.pack(fill="x", padx=8, pady=6)
        make_label(card, "Which scenes cover the game?", size=14, bold=True).pack(anchor="w", padx=18, pady=(14, 2))
        make_label(card, "On: TikTok shows that scene's screen. Off: your gameplay stays visible.",
                   size=12, color=MUTED).pack(anchor="w", padx=18)
        self.scene_box = ctk.CTkFrame(card, fg_color="transparent")
        self.scene_box.pack(fill="x", padx=18, pady=(8, 14))
        self.listed = None

        card = make_card(body)
        card.pack(fill="x", padx=8, pady=6)
        make_label(card, "TikTok version (9:16)", size=14, bold=True).pack(anchor="w", padx=18, pady=(14, 2))
        make_label(card, "TikTok always gets a vertical screen. Automatic uses the FoxDen tall screen that "
                   "matches, or a tall one with the same title and countdown.", size=12, color=MUTED).pack(anchor="w", padx=18)
        self.tall_box = ctk.CTkFrame(card, fg_color="transparent")
        self.tall_box.pack(fill="x", padx=18, pady=(8, 14))

        card = make_card(body)
        card.pack(fill="x", padx=8, pady=6)
        make_label(card, "Same swipe in OBS (Twitch)", size=14, bold=True).pack(anchor="w", padx=18, pady=(14, 2))
        make_label(card, "1. Save the swipe file.  2. In OBS, under Scene Transitions, click + and choose Stinger, "
                   "named " + TIKTOK_SWIPE_NAME + ".\n3. Pick the saved file, set Transition Point to "
                   + str(TIKTOK_SWIPE_MS) + " ms, click OK.  4. Click Use it.",
                   size=12, color=MUTED, justify="left").pack(anchor="w", padx=18)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(anchor="w", padx=18, pady=(8, 14))
        make_button(row, "Save swipe file", self.save_swipe, width=150).pack(side="left")
        make_button(row, "Use it in OBS", self.use_swipe, width=130).pack(side="left", padx=(8, 0))
        if self.on_var.get():
            self.after(800, self.start)

    def connect_info(self):
        s, o = self.app.session, self.app.cfg["obs"]
        if not s.connected or s.password is None:
            return None
        return o["host"], int(o["port"]), s.password

    def start(self):
        if self.share is not None:
            return
        share = ScreenShare(self.connect_info, self.app.cfg["settings"], PAGES_DIR)
        try:
            share.start()
        except OSError as exc:
            self.on_var.set(False)
            self.app.flash("TikTok screens could not start: {}".format(exc), RED, 9000)
            return
        self.share = share
        self.link_var.set(share.link())

    def toggled(self):
        on = bool(self.on_var.get())
        if on:
            self.start()
        elif self.share is not None:
            self.share.stop()
            self.share = None
            self.link_var.set("")
        self.app.cfg["settings"]["tiktok_screens"] = bool(self.on_var.get())
        self.app.save_cfg()

    def copy_link(self):
        if not self.link_var.get():
            self.app.flash("Turn sharing on first", AMBER)
            return
        self.clipboard_clear()
        self.clipboard_append(self.link_var.get())
        self.app.flash("Link copied", GREEN)

    def preview(self):
        if self.share is None:
            self.app.flash("Turn sharing on first", AMBER)
            return
        webbrowser.open("http://127.0.0.1:{}/tiktok".format(self.share.port))

    def test(self):
        if self.share is None:
            self.app.flash("Turn sharing on first", AMBER)
            return
        self.share.state.test()
        self.app.flash("Showing the test screen on TikTok for 6 seconds", GREEN)

    def set_cover(self, scene, var):
        chosen = dict(self.app.cfg["settings"].get("tiktok_screen_scenes") or {})
        chosen[scene] = bool(var.get())
        # edited in place: the running share reads the same settings dict
        self.app.cfg["settings"]["tiktok_screen_scenes"] = chosen
        self.app.save_cfg()
        self.list_tall()

    def list_tall(self):
        for child in self.tall_box.winfo_children():
            child.destroy()
        settings = self.app.cfg["settings"]
        picked = settings.get("tiktok_tall") or {}
        scenes = [s for s in (self.listed or []) if scene_covers(settings, s)]
        if not scenes:
            make_label(self.tall_box, "Scenes that cover the game appear here.", size=12, color=MUTED).grid(sticky="w")
        for row, scene in enumerate(scenes):
            make_label(self.tall_box, scene, size=13).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=3)
            name = os.path.basename(picked[scene]) if picked.get(scene) else "Automatic"
            make_label(self.tall_box, name, size=12, color=MUTED).grid(row=row, column=1, sticky="w", padx=(0, 16))
            make_button(self.tall_box, "Choose file", lambda n=scene: self.pick_tall(n), width=110, height=30).grid(
                row=row, column=2, padx=(0, 8))
            if picked.get(scene):
                make_button(self.tall_box, "Automatic", lambda n=scene: self.set_tall(n, ""), width=100,
                            height=30).grid(row=row, column=3)

    def pick_tall(self, scene):
        path = filedialog.askopenfilename(
            title="TikTok version of " + scene,
            filetypes=[("Video, picture or screen", "*.mp4 *.webm *.mov *.png *.jpg *.jpeg *.gif *.webp *.html")])
        if not path:
            return
        ext = os.path.splitext(path)[1].lower()
        if ext == ".html" and not ScreenFiles(PAGES_DIR).inside_app(path):
            messagebox.showinfo("Move it first", "HTML screens need to be inside the Switcher's folder.")
            return
        if ext != ".html" and ext not in SCREEN_MEDIA:
            messagebox.showinfo("Not a screen", "Pick a video, a picture or an HTML screen.")
            return
        self.set_tall(scene, path)

    def set_tall(self, scene, path):
        chosen = dict(self.app.cfg["settings"].get("tiktok_tall") or {})
        if path:
            chosen[scene] = path
        else:
            chosen.pop(scene, None)
        self.app.cfg["settings"]["tiktok_tall"] = chosen
        self.app.save_cfg()
        self.list_tall()

    def refresh(self):
        scenes = list(self.app.session.scenes) if self.app.session.connected else []
        if scenes == self.listed:
            return
        self.listed = scenes
        for child in self.scene_box.winfo_children():
            child.destroy()
        if not scenes:
            make_label(self.scene_box, "Connect to OBS to see your scenes.", size=12, color=MUTED).pack(anchor="w")
        for i, scene in enumerate(scenes):
            var = tk.BooleanVar(value=scene_covers(self.app.cfg["settings"], scene))
            ctk.CTkSwitch(self.scene_box, text=scene, variable=var, progress_color=PURPLE,
                          command=lambda n=scene, v=var: self.set_cover(n, v)).grid(
                row=i // 3, column=i % 3, sticky="w", padx=(0, 24), pady=4)
        self.list_tall()

    def save_swipe(self):
        path = os.path.join(HERE, "foxden_swipe.webm")
        try:
            with open(path, "wb") as f:
                f.write(base64.b64decode(TIKTOK_SWIPE_WEBM))
        except OSError as exc:
            messagebox.showerror("Could not save", str(exc))
            return
        self.clipboard_clear()
        self.clipboard_append(path)
        messagebox.showinfo("Swipe saved", "Saved to:\n{}\n\nThe path is copied, so you can paste it into "
                            "OBS's file box.".format(path))

    def use_swipe(self):
        if not self.app.need_connection():
            return
        client = self.app.session.client
        try:
            names = [t.get("transitionName") for t in client.get_scene_transition_list().transitions]
            if TIKTOK_SWIPE_NAME not in names:
                messagebox.showinfo("Add it in OBS first", "OBS has no transition named '{}' yet. Follow steps 1 "
                                    "to 3, then click Use it again.".format(TIKTOK_SWIPE_NAME))
                return
            client.set_current_scene_transition(TIKTOK_SWIPE_NAME)
        except Exception as exc:
            self.app.on_obs_error(exc)
            return
        self.app.flash("OBS now uses the fox swipe", GREEN)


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
        page_header(host, "Fox Reactions", "Your fox pops up on stream for raids, follows, wins, BRB and TikTok LIVE gifts.").pack(
            fill="x", padx=32, pady=(28, 14))

        # -- 1. ready or not
        c0 = make_card(host)
        c0.pack(fill="x", padx=32, pady=8)
        head = ctk.CTkFrame(c0, fg_color="transparent")
        head.pack(fill="x", padx=20, pady=(18, 4))
        self.ready_dot = make_label(head, "\u25cf", size=18, color=MUTED)
        self.ready_dot.pack(side="left", padx=(0, 8))
        self.ready_lbl = make_label(head, "Not set up yet", size=18, bold=True)
        self.ready_lbl.pack(side="left")
        self.setup_btn = make_button(head, "Set up in OBS", self.setup, kind="primary", width=150)
        self.setup_btn.pack(side="right")
        self.ready_note = make_label(c0, "", color=MUTED, size=12, wraplength=740, justify="left")
        self.ready_note.pack(anchor="w", padx=20, pady=(0, 6))
        _b, where = make_more(c0, "Change which scene it goes in")
        row = ctk.CTkFrame(where, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(0, 12))
        self.scene_combo = make_combo(row, self.scene_var, ["Reactions"], width=240)
        self.scene_combo.pack(side="left")
        make_label(row, "Put this scene inside the scenes you stream from, as a source.", color=MUTED,
                   size=12).pack(side="left", padx=10)

        # -- 2. play one
        c1 = make_card(host)
        c1.pack(fill="x", padx=32, pady=8)
        make_label(c1, "Play a reaction", bold=True).pack(anchor="w", padx=20, pady=(18, 8))
        grid = ctk.CTkFrame(c1, fg_color="transparent")
        grid.pack(fill="x", padx=20, pady=(0, 4))
        for col, (label, event_label, kind) in enumerate((("\u2694  Raid", "Raid", "primary"),
                                                          ("\u2665  Follow", "New follow", "purple"),
                                                          ("\u2605  GG win", "Game win (GG)", "purple"),
                                                          ("\u263e  BRB", "BRB (swipe to black, switch scene)", "secondary"))):
            make_button(grid, label, lambda e=event_label: self.play_event(e), kind=kind, width=150,
                        height=48).grid(row=0, column=col, padx=(0, 10))
        make_button(grid, "I'm back / hide", self.clear, width=150, height=48).grid(row=0, column=4)
        details = ctk.CTkFrame(c1, fg_color="transparent")
        details.pack(fill="x", padx=20, pady=(10, 4))
        for label, var, hint, width in (("Name", self.name_var, "who raided or followed", 220),
                                        ("Raid size", self.count_var, "25", 80),
                                        ("Game", self.game_var, "for GG", 180)):
            make_label(details, label, color=MUTED, size=12).pack(side="left", padx=(0, 6))
            make_entry(details, var, width=width, placeholder=hint).pack(side="left", padx=(0, 16))
        make_label(c1, "All optional. Raid, follow and GG play once and the fox leaves. BRB swipes to black and "
                       "switches to your BRB scene; \"I'm back\" swipes back.",
                   color=MUTED, size=12, wraplength=760, justify="left").pack(anchor="w", padx=20, pady=(6, 18))

        # -- 3. automatic
        c4 = make_card(host)
        c4.pack(fill="x", padx=32, pady=8)
        make_label(c4, "Automatic raids", bold=True).pack(anchor="w", padx=20, pady=(18, 4))
        ctk.CTkSwitch(c4, text="Play the raid fox by itself when my Twitch channel gets raided", variable=self.auto_var,
                      progress_color=ACCENT, text_color=TEXT, command=self.auto_toggle).pack(anchor="w", padx=20, pady=4)
        self.auto_note = make_label(
            c4, "Off. Uses your Twitch name from Settings (read only, no login). Follows and wins stay on the buttons.",
            color=MUTED, size=12, wraplength=740, justify="left")
        self.auto_note.pack(anchor="w", padx=20, pady=(0, 18))

        # -- 3b. TikTok LIVE (through the FoxDen TikTok hub)
        st = app.cfg.setdefault("settings", {})
        self.tt_rules = TikTokRules(st)
        self.thanks = ThankYouEngine(st)
        self.tt_link = None
        self.tt_queue = queue.Queue()
        self.tt_return = None
        ct = make_card(host)
        ct.pack(fill="x", padx=32, pady=8)
        thead = ctk.CTkFrame(ct, fg_color="transparent")
        thead.pack(fill="x", padx=20, pady=(18, 4))
        make_label(thead, "TikTok LIVE", bold=True).pack(side="left")
        self.tt_dot = make_label(thead, "\u25cf", size=16, color=MUTED)
        self.tt_dot.pack(side="right")
        self.tt_state = make_label(thead, "Off", color=MUTED, size=12)
        self.tt_state.pack(side="right", padx=6)
        self.tt_on_var = tk.BooleanVar(value=bool(st.get("tiktok_reactions", False)))
        ctk.CTkSwitch(ct, text="React to my TikTok LIVE by itself (follows and big gifts)", variable=self.tt_on_var,
                      progress_color=ACCENT, text_color=TEXT, command=self.tt_toggle).pack(anchor="w", padx=20, pady=4)
        make_label(ct, "Read only: it listens to the FoxDen TikTok hub on this PC (Start TikTok Hub, with BetterTok "
                       "open) and never sends anything to TikTok.", color=MUTED, size=12, wraplength=740,
                   justify="left").pack(anchor="w", padx=20, pady=(0, 8))
        tiles = ctk.CTkFrame(ct, fg_color="transparent")
        tiles.pack(fill="x", padx=20, pady=(0, 8))
        self.tt_tiles = {}
        for col, (key, label) in enumerate((("viewers", "Viewers"), ("likes", "Likes"),
                                            ("diamonds", "Diamonds"), ("followers", "New follows"))):
            box = ctk.CTkFrame(tiles, fg_color=BG, corner_radius=10)
            box.grid(row=0, column=col, padx=(0, 10), sticky="w")
            val = make_label(box, "-", size=20, bold=True)
            val.pack(anchor="w", padx=14, pady=(8, 0))
            make_label(box, label, color=MUTED, size=11).pack(anchor="w", padx=14, pady=(0, 8))
            self.tt_tiles[key] = val
        _b, rules = make_more(ct, "Choose what happens")
        self.tt_follow_var = tk.BooleanVar(value=bool(st.get("tiktok_follow_fox", True)))
        ctk.CTkCheckBox(rules, text="New follow: play the Follow fox with their name", variable=self.tt_follow_var,
                        text_color=TEXT, fg_color=ACCENT, command=self.tt_save).pack(anchor="w", padx=12, pady=4)
        grow = ctk.CTkFrame(rules, fg_color="transparent")
        grow.pack(fill="x", padx=12, pady=4)
        make_label(grow, "Big gift: at least", color=MUTED).pack(side="left")
        self.tt_min_var = tk.StringVar(value=str(st.get("tiktok_gift_min", TIKTOK_DEFAULTS["tiktok_gift_min"])))
        make_entry(grow, self.tt_min_var, width=70, placeholder="500").pack(side="left", padx=6)
        make_label(grow, "diamonds plays", color=MUTED).pack(side="left")
        self.tt_fox_var = tk.StringVar(value=st.get("tiktok_gift_fox", TIKTOK_DEFAULTS["tiktok_gift_fox"]))
        make_combo(grow, self.tt_fox_var, ["GG fox", "Follow fox", "Raid fox", "No fox"], width=130).pack(
            side="left", padx=6)
        srow = ctk.CTkFrame(rules, fg_color="transparent")
        srow.pack(fill="x", padx=12, pady=4)
        make_label(srow, "and shows the scene", color=MUTED).pack(side="left")
        self.tt_scene_var = tk.StringVar(value=st.get("tiktok_gift_scene", "") or "(don't switch)")
        self.tt_scene_combo = make_combo(srow, self.tt_scene_var, ["(don't switch)"], width=200)
        self.tt_scene_combo.pack(side="left", padx=6)
        make_label(srow, "for", color=MUTED).pack(side="left")
        self.tt_secs_var = tk.StringVar(value=str(st.get("tiktok_gift_secs", TIKTOK_DEFAULTS["tiktok_gift_secs"])))
        make_entry(srow, self.tt_secs_var, width=50, placeholder="10").pack(side="left", padx=6)
        make_label(srow, "seconds, then goes back", color=MUTED).pack(side="left")
        brow = ctk.CTkFrame(rules, fg_color="transparent")
        brow.pack(fill="x", padx=12, pady=(6, 4))
        make_button(brow, "Save", self.tt_save, kind="primary", width=90).pack(side="left")
        make_button(brow, "Test a big gift", self.tt_test, width=150).pack(side="left", padx=8)
        make_label(rules, "Built-in limits: one follow fox every 15 s, one gift fox every 20 s, one scene switch a "
                          "minute, and never away from BRB, Starting Soon or Ending.", color=MUTED, size=12,
                   wraplength=720, justify="left").pack(anchor="w", padx=12, pady=(2, 12))
        # thank-yous on screen
        make_label(ct, "Thank-yous on screen", bold=True).pack(anchor="w", padx=20, pady=(14, 4))
        self.th_on_var = tk.BooleanVar(value=bool(st.get("tiktok_thanks", False)))
        ctk.CTkSwitch(ct, text="Thank TikTok followers, gifters and sharers on stream", variable=self.th_on_var,
                      progress_color=ACCENT, text_color=TEXT, command=self.tt_toggle).pack(anchor="w", padx=20, pady=4)
        self.th_note = make_label(ct, "", color=MUTED, size=12, wraplength=740, justify="left")
        self.th_note.pack(anchor="w", padx=20, pady=(0, 6))
        throw = ctk.CTkFrame(ct, fg_color="transparent")
        throw.pack(fill="x", padx=20, pady=(0, 6))
        make_button(throw, "Add to OBS", self.th_setup, kind="primary", width=130).pack(side="left")
        make_button(throw, "Show a test thank-you", self.th_test, width=190).pack(side="left", padx=8)
        _b, words = make_more(ct, "Change the wording")
        self.th_vars = {}
        for key, label in (("tiktok_thanks_follow", "One follow"), ("tiktok_thanks_follows", "Several follows"),
                           ("tiktok_thanks_gift", "Gift"), ("tiktok_thanks_share", "Share")):
            row = ctk.CTkFrame(words, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=3)
            make_label(row, label, color=MUTED, width=130, anchor="w").pack(side="left")
            var = tk.StringVar(value=st.get(key, THANKS_DEFAULTS[key]))
            make_entry(row, var, width=460).pack(side="left")
            self.th_vars[key] = var
        make_label(words, "{name} is the viewer, {names} lists several, {gift} is what they sent. Leave a line "
                          "empty to skip that kind. Several follows within 4 seconds share one thank-you, and gifts "
                          "from one person are added up.", color=MUTED, size=12, wraplength=700,
                   justify="left").pack(anchor="w", padx=12, pady=(4, 4))
        make_button(words, "Save wording", self.th_save, kind="primary", width=130).pack(anchor="w", padx=12,
                                                                                       pady=(2, 12))
        make_label(ct, "", size=4).pack()
        self.th_update_note()
        if self.tt_on_var.get() or self.th_on_var.get():
            self.after(1500, self.tt_start)

        # -- 4. raid sound (set once)
        c3 = make_card(host)
        c3.pack(fill="x", padx=32, pady=(8, 28))
        make_label(c3, "Raid sound", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        make_label(c3, "Plays with every raid reaction, through OBS. Set it once.", color=MUTED,
                   size=12).pack(anchor="w", padx=20, pady=(0, 8))
        _b, snd = make_more(c3, "Show sound settings")
        srow = ctk.CTkFrame(snd, fg_color="transparent")
        srow.pack(fill="x", padx=12, pady=(0, 8))
        make_entry(srow, self.sound_var, width=420, placeholder="D:\\folder\\sound.mp3").pack(side="left")
        make_button(srow, "Browse", self.browse_sound, width=90).pack(side="left", padx=8)
        make_button(srow, "\u25b6  Preview", self.test_sound, width=110).pack(side="left")
        vrow = ctk.CTkFrame(snd, fg_color="transparent")
        vrow.pack(fill="x", padx=12, pady=(0, 8))
        make_label(vrow, "Volume", color=MUTED).pack(side="left")
        self.vol_var = tk.IntVar(value=int(app.cfg.get("settings", {}).get("raid_volume", 80)))
        self.vol_label = make_label(vrow, "{}%".format(self.vol_var.get()), bold=True)
        ctk.CTkSlider(vrow, from_=0, to=100, number_of_steps=100, variable=self.vol_var, width=300,
                      progress_color=ACCENT, button_color=ACCENT, button_hover_color=ACCENT_HOVER,
                      command=self.vol_changed).pack(side="left", padx=10)
        self.vol_label.pack(side="left")
        arow = ctk.CTkFrame(snd, fg_color="transparent")
        arow.pack(fill="x", padx=12, pady=(0, 14))
        make_button(arow, "Save", self.save_sound, kind="primary", width=90).pack(side="left")
        make_button(arow, "Add the sound to OBS", self.add_sound_source, width=190).pack(side="left", padx=8)
        make_label(arow, "Adds an audio source called '{}' next to the Fox Reaction.".format(self.SOUND_SOURCE),
                   color=MUTED, size=12).pack(side="left", padx=6)

    def play_event(self, label):
        self.event_var.set(label)
        self.play()

    def browse_sound(self):
        path = filedialog.askopenfilename(title="Pick the raid sound",
                                          filetypes=[("Sound", "*.mp3 *.wav *.ogg *.m4a"), ("All files", "*.*")])
        if path:
            self.sound_var.set(os.path.normpath(path))
            self.save_sound()

    def update_ready(self):
        session = self.app.session
        if not session.connected:
            self.ready_lbl.configure(text="Connect to OBS to use reactions")
            self.ready_dot.configure(text_color=MUTED)
            self.ready_note.configure(text="")
            self.setup_btn.pack_forget()
            return
        if self.SOURCE in session.kinds:
            self.ready_lbl.configure(text="Ready")
            self.ready_dot.configure(text_color=GREEN)
            self.ready_note.configure(text="The '{}' source is in OBS. Make sure its scene is inside the scenes you "
                                           "stream from.".format(self.SOURCE))
            self.setup_btn.pack_forget()
        else:
            self.ready_lbl.configure(text="Not set up yet")
            self.ready_dot.configure(text_color=AMBER)
            self.ready_note.configure(text="One click adds the '{}' source to a '{}' scene in OBS.".format(
                self.SOURCE, self.scene_var.get().strip() or "Reactions"))
            if not self.setup_btn.winfo_ismapped():
                self.setup_btn.pack(side="right")

    def refresh(self):
        scenes = list(self.app.session.scenes)
        if "Reactions" not in scenes:
            scenes = ["Reactions"] + scenes
        self.scene_combo.configure(values=scenes)
        self.tt_scene_combo.configure(values=["(don't switch)"] + list(self.app.session.scenes))
        self.th_update_note()
        self.update_ready()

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
                messagebox.showinfo("Set up first", "Click 'Set up in OBS' at the top of this page first.")
                return
            if self.event_of(url) in FOX_EVENTS:
                try:
                    added = put_on_live_scene(app.session.client, self.SOURCE)
                    if added:
                        done = "{} Added the fox to '{}'.".format(done, added)
                except Exception:
                    app.flash("Could not add the fox to your live scene", AMBER, 8000)
            app.session.client.set_input_settings(self.SOURCE, {"url": url, "is_local_file": False}, True)
            self._last_url = url
            share = app.pages["TikTok Screens"].share
            if share is not None:
                share.react(url)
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

    # -- TikTok LIVE (read-only, FoxDen TikTok hub) ---------------------------

    def tt_save(self, quiet=False):
        st = self.app.cfg.setdefault("settings", {})
        st["tiktok_reactions"] = bool(self.tt_on_var.get())
        st["tiktok_thanks"] = bool(self.th_on_var.get())
        st["tiktok_follow_fox"] = bool(self.tt_follow_var.get())
        try:
            st["tiktok_gift_min"] = max(1, int(self.tt_min_var.get().strip()))
        except ValueError:
            st["tiktok_gift_min"] = TIKTOK_DEFAULTS["tiktok_gift_min"]
            self.tt_min_var.set(str(st["tiktok_gift_min"]))
        st["tiktok_gift_fox"] = self.tt_fox_var.get()
        scene = self.tt_scene_var.get().strip()
        st["tiktok_gift_scene"] = "" if scene.startswith("(") else scene
        try:
            st["tiktok_gift_secs"] = min(120, max(3, int(self.tt_secs_var.get().strip())))
        except ValueError:
            st["tiktok_gift_secs"] = TIKTOK_DEFAULTS["tiktok_gift_secs"]
        self.tt_secs_var.set(str(st["tiktok_gift_secs"]))
        if self.app.save_cfg() and not quiet:
            self.app.flash("TikTok reactions saved", GREEN)

    def tt_toggle(self):
        self.tt_save(quiet=True)
        self.th_update_note()
        if self.tt_on_var.get() or self.th_on_var.get():
            self.tt_start()
        else:
            self.tt_stop()

    def tt_start(self):
        if self.tt_link is not None:
            return
        url = self.app.cfg.get("settings", {}).get("tiktok_hub") or TIKTOK_HUB_URL
        self.tt_link = TikTokHubLink(url, lambda m: self.tt_queue.put(("msg", m)),
                                     lambda s: self.tt_queue.put(("status", s)))
        self.tt_link.start()
        self.tt_show_state("waiting")
        self.after(300, self.tt_poll)

    def tt_stop(self):
        if self.tt_link is not None:
            self.tt_link.stop()
            self.tt_link = None
        self.tt_show_state("off")

    def tt_show_state(self, state):
        text, color = {"connected": ("Hub connected", GREEN),
                       "waiting": ("Waiting for the TikTok hub (Start TikTok Hub)", AMBER),
                       "missing": ("websocket-client is missing (pip install websocket-client)", RED),
                       "off": ("Off", MUTED)}.get(state, (state, MUTED))
        try:
            self.tt_state.configure(text=text, text_color=color if state != "off" else MUTED)
            self.tt_dot.configure(text_color=color)
        except Exception:
            pass

    def tt_poll(self):
        if self.tt_link is None:
            return
        try:
            for _ in range(200):
                kind, msg = self.tt_queue.get_nowait()
                if kind == "status":
                    self.tt_show_state(msg)
                else:
                    self.tt_handle(msg)
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            item = self.thanks.due(time.time())
            if item is not None:
                self.th_show(*item)
        except Exception:
            pass        # one bad message never stops TikTok reactions or thank-yous
        finally:
            if self.tt_link is not None:
                self.after(300, self.tt_poll)

    def tt_handle(self, msg):
        t = msg.get("type")
        if t in ("hello", "stats"):
            stats = msg.get("stats") if t == "hello" else msg
            if isinstance(stats, dict):
                for key, lbl in self.tt_tiles.items():
                    val = stats.get(key)
                    lbl.configure(text="-" if val is None else "{:,}".format(val) if isinstance(val, int) else str(val))
            if t == "hello":      # don't react to the recent events the hub replays on connect
                for ev in msg.get("recent") or []:
                    self.tt_mark_seen(ev)
            return
        if t == "source":
            if msg.get("source") == "waiting":
                self.tt_state.configure(text="Hub running, waiting for the BetterTok app", text_color=AMBER)
            return
        self.thanks.feed(msg, time.time())
        self.tt_run(self.tt_rules.decide(msg, time.time(), self.app.session.active_scene or ""))

    def tt_mark_seen(self, ev):
        if isinstance(ev, dict):
            key = (ev.get("type"), ev.get("ts"), ev.get("user"), ev.get("gift"), ev.get("count"))
            self.tt_rules.seen.add(key)
            self.thanks.seen.add(key)

    def tt_run(self, actions):
        session = self.app.session
        for action in actions:
            if not session.connected:
                return
            if action[0] == "fox":
                _k, event, name, count = action
                who = name or "someone"
                self.push(self.url(event, name, count), "TikTok: {} {}".format(
                    "follow from" if event == "follow" else "big gift from", who), quiet=True)
            elif action[0] == "scene":
                _k, scene, secs = action
                if scene not in session.scenes:
                    self.app.flash("TikTok gift: there's no OBS scene called '{}'".format(scene), AMBER, 8000)
                    continue
                back = session.active_scene
                try:
                    session.client.set_current_program_scene(scene)
                    session.active_scene = scene
                except Exception:
                    continue
                token = object()
                self.tt_return = token
                self.after(int(secs * 1000), lambda b=back, s=scene, tk_=token: self.tt_go_back(b, s, tk_))

    def tt_go_back(self, back, scene, token):
        session = self.app.session
        if token is not self.tt_return or not session.connected or not back:
            return
        if session.active_scene != scene:
            return        # you switched scenes yourself meanwhile; leave it
        try:
            session.client.set_current_program_scene(back)
            session.active_scene = back
        except Exception:
            pass

    # -- thank-yous on screen ---------------------------------------------------

    TH_SOURCE = "TikTok Thank-yous"
    TH_PAGE = "overlays/tiktok_thanks.html"

    def th_url(self, kind="", text=""):
        params = {"kind": kind, "text": text, "secs": str(self.thanks.secs()), "t": str(int(time.time() * 1000))}
        params = {k: v for k, v in params.items() if v}
        return (Path(PAGES_DIR) / self.TH_PAGE).as_uri() + ("?" + urlencode(params) if text else "")

    def th_update_note(self):
        try:
            on = self.th_on_var.get()
            have = self.TH_SOURCE in self.app.session.kinds
        except Exception:
            return
        if not on:
            text = "Off. BetterTok keeps thanking people in chat either way; this shows thank-yous on screen."
        elif not have:
            text = "On. Click 'Add to OBS' once so the thank-yous have somewhere to show."
        else:
            text = "On. Thank-yous show in the '{}' source, one at a time.".format(self.TH_SOURCE)
        self.th_note.configure(text=text)

    def th_save(self, quiet=False):
        st = self.app.cfg.setdefault("settings", {})
        for key, var in self.th_vars.items():
            st[key] = var.get().strip()
        if self.app.save_cfg() and not quiet:
            self.app.flash("Thank-you wording saved", GREEN)

    def th_setup(self):
        app = self.app
        if not app.need_connection():
            return
        scene = self.scene_var.get().strip() or "Reactions"
        client = app.session.client
        try:
            if not (Path(PAGES_DIR) / self.TH_PAGE).exists():
                messagebox.showwarning("Missing file", "{} was not found next to the app. Update the app and try "
                                                       "again.".format(self.TH_PAGE))
                return
            existing = {i["inputName"] for i in client.get_input_list().inputs}
            if self.TH_SOURCE in existing:
                app.flash("'{}' is already in OBS".format(self.TH_SOURCE), AMBER)
                return
            have = scene in [x["sceneName"] for x in client.get_scene_list().scenes]
            if not messagebox.askyesno(
                    "Add to OBS",
                    "Add a Browser source named '{}' to the OBS scene '{}'{}?\n\nIt is see-through until someone "
                    "is thanked. Nothing else in OBS is changed and no scene is switched.".format(
                        self.TH_SOURCE, scene, "" if have else " (this new scene will be created)")):
                return
            if not have:
                client.create_scene(scene)
            client.create_input(scene, self.TH_SOURCE, "browser_source",
                                {"url": self.th_url(), "width": 1920, "height": 1080, "is_local_file": False}, True)
        except Exception as exc:
            app.on_obs_error(exc)
            return
        app.session.refresh()
        self.th_update_note()
        app.flash("Added '{}' to '{}'.".format(self.TH_SOURCE, scene), GREEN)

    def th_show(self, kind, text):
        session = self.app.session
        if not session.connected or self.TH_SOURCE not in session.kinds:
            return
        try:
            session.client.set_input_settings(self.TH_SOURCE, {"url": self.th_url(kind, text), "is_local_file": False},
                                              True)
            self._th_last = text
        except Exception:
            return
        self.after((self.thanks.secs() + 1) * 1000, lambda t=text: self.th_reset(t))

    def th_reset(self, text):
        """Empty the page again once shown, so OBS doesn't replay an old thank-you when it starts."""
        session = self.app.session
        if getattr(self, "_th_last", None) != text or not session.connected:
            return
        try:
            session.client.set_input_settings(self.TH_SOURCE, {"url": self.th_url(), "is_local_file": False}, True)
            self._th_last = None
        except Exception:
            pass

    def th_test(self):
        self.th_save(quiet=True)
        if not self.app.need_connection():
            return
        if self.TH_SOURCE not in self.app.session.kinds:
            messagebox.showinfo("Set up first", "Click 'Add to OBS' first.")
            return
        eng = ThankYouEngine(dict(self.app.cfg.get("settings", {}), tiktok_thanks=True))
        text = eng.gift_text("Test Viewer", {"Rose": 5}) if eng.setting("tiktok_thanks_gift") else \
            eng.fill(eng.setting("tiktok_thanks_follow"), name="Test Viewer")
        self.th_show("gift", text)
        self.app.flash("Showing a test thank-you", GREEN)

    def tt_test(self):
        """Play a pretend big gift through the same rules (cooldowns reset so the test always shows)."""
        self.tt_save(quiet=True)
        if not self.app.need_connection():
            return
        rules = TikTokRules(dict(self.app.cfg.get("settings", {}), tiktok_reactions=True))
        ev = {"type": "gift", "user": "test_viewer", "name": "Test Viewer", "gift": "Lion", "count": 1,
              "diamonds": rules.gift_min(), "ts": time.time()}
        actions = rules.decide(ev, time.time(), self.app.session.active_scene or "")
        if not actions:
            self.app.flash("Nothing to play: pick a fox or a scene for big gifts first", AMBER)
            return
        self.tt_run(actions)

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
        page_header(host, "AI Overlays", "Describe an overlay and Claude builds it for you. Free with your Claude plan.").pack(
            fill="x", padx=32, pady=(28, 14))

        # -- step 1: describe it, send it to Claude
        c1 = make_card(host)
        c1.pack(fill="x", padx=32, pady=8)
        make_label(c1, "1. Describe a new overlay", bold=True).pack(anchor="w", padx=20, pady=(18, 8))
        row = ctk.CTkFrame(c1, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 8))
        make_entry(row, self.name_var, width=260, placeholder="Name, e.g. War Thunder night ops").pack(side="left")
        make_combo(row, self.kind_var, list(OVERLAY_KINDS), width=330).pack(side="left", padx=8)
        self.prompt_box = ctk.CTkTextbox(c1, height=96, fg_color=CARD2, border_color=BORDER, border_width=1,
                                         text_color=TEXT, corner_radius=10, wrap="word", font=ctk.CTkFont(size=14))
        self.prompt_box.pack(fill="x", padx=20, pady=(0, 4))
        make_label(c1, "e.g. 'radar sweep in the corners, green glow, my handles bottom left'", color=MUTED,
                   size=12).pack(anchor="w", padx=20, pady=(0, 8))
        art = ctk.CTkFrame(c1, fg_color="transparent")
        art.pack(fill="x", padx=20, pady=(0, 10))
        make_button(art, "Add art (optional)", self.add_art, width=160).pack(side="left")
        make_button(art, "Clear", self.clear_art, kind="ghost", width=70).pack(side="left", padx=6)
        self.art_label = make_label(art, "No art: the FoxDen brand is used.", color=MUTED, size=12)
        self.art_label.pack(side="left", padx=4)
        ctk.CTkCheckBox(c1, text="Put my art inside the overlay (otherwise it's only a style guide)",
                        variable=self.embed_var, fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=TEXT,
                        checkbox_width=18, checkbox_height=18).pack(anchor="w", padx=20, pady=(0, 12))
        self.copy_btn = make_button(c1, "Copy request & open Claude", self.copy_for_chat, kind="primary",
                                    width=260, height=44)
        self.copy_btn.pack(anchor="w", padx=20, pady=(0, 6))
        make_label(c1, "Paste it into the Claude chat that opens (Ctrl+V) and send. Attach your art there too.",
                   color=MUTED, size=12).pack(anchor="w", padx=20, pady=(0, 18))

        # -- step 2: paste the page back
        c2 = make_card(host)
        c2.pack(fill="x", padx=32, pady=8)
        make_label(c2, "2. Paste Claude's page here", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        make_label(c2, "When Claude replies, click Copy on its code block and paste it below.", color=MUTED,
                   size=12).pack(anchor="w", padx=20, pady=(0, 8))
        self.paste_box = ctk.CTkTextbox(c2, height=96, fg_color=CARD2, border_color=BORDER, border_width=1,
                                        text_color=TEXT, corner_radius=10, wrap="none")
        self.paste_box.pack(fill="x", padx=20, pady=(0, 8))
        row = ctk.CTkFrame(c2, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 18))
        make_button(row, "Save overlay", self.save_pasted, kind="primary", width=150).pack(side="left")
        make_button(row, "or import an HTML file", self.import_file, kind="link", width=180).pack(side="left", padx=8)
        self.target_label = make_label(row, "", size=12, color=MUTED)
        self.target_label.pack(side="left", padx=8)

        # -- step 3: use it
        c4 = make_card(host)
        c4.pack(fill="x", padx=32, pady=(8, 28))
        make_label(c4, "3. Your overlays", bold=True).pack(anchor="w", padx=20, pady=(18, 8))
        row = ctk.CTkFrame(c4, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 8))
        self.pick_combo = make_combo(row, self.pick_var, [], width=260)
        self.pick_combo.pack(side="left")
        make_label(row, "in scene", size=12, color=MUTED).pack(side="left", padx=(12, 6))
        self.scene_combo = make_combo(row, self.scene_var, [], width=200)
        self.scene_combo.pack(side="left")
        make_button(row, "Add to OBS", self.add_to_obs, kind="primary", width=130).pack(side="left", padx=8)
        row = ctk.CTkFrame(c4, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 8))
        make_entry(row, self.change_var, width=420, placeholder="Change it, e.g. slower embers, bigger title").pack(
            side="left")
        self.revise_btn = make_button(row, "Ask Claude to change it", self.revise, width=200)
        self.revise_btn.pack(side="left", padx=8)
        row = ctk.CTkFrame(c4, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 18))
        make_button(row, "Preview in browser", self.preview, width=160).pack(side="left")
        self.undo_btn = make_button(row, "Undo last change", self.undo, width=150)
        self.undo_btn.pack(side="left", padx=8)
        make_button(row, "Delete", self.delete, kind="danger", width=90).pack(side="left")

        # The paid automatic mode stays in the code for anyone with an API key, but isn't shown:
        # FoxDen uses the free copy-and-paste way.
        hidden = ctk.CTkFrame(self, fg_color="transparent")
        self.gen_btn = make_button(hidden, "Generate automatically", self.generate)
        self.status = make_label(hidden, "", size=12, color=MUTED)
        self.key_status = make_label(hidden, "", size=12, color=MUTED)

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


SWITCHER_RELEASE_NOTES = [
    "TikTok screens are always vertical (9:16) now, whatever size the link is in LIVE Studio",
    "Screens without their own tall design get a tall FoxDen screen with the same title and countdown",
]


def switcher_update_allowed(rel, target):
    return target.suffix.lower() in SettingsPage.ALLOWED_EXT and target.name.lower() != "config.json"


class SettingsPage(ctk.CTkFrame):
    """Settings with its own section list on the left: General, OBS connection, About and updates."""
    ALLOWED_EXT = {".pyw", ".py", ".html", ".png", ".txt", ".css", ".js", ".jpg", ".webp", ".gif", ".svg"}
    SECTION_UPDATES = "About and updates"

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        st = app.cfg["settings"]
        self.apply_var = tk.BooleanVar(value=st["apply_on_switch"])
        self.follow_var = tk.BooleanVar(value=st["follow_obs"])
        self.host_var = tk.StringVar(value=str(app.cfg["obs"]["host"]))
        self.port_var = tk.StringVar(value=str(app.cfg["obs"]["port"]))
        self.twitch_var = tk.StringVar(value=st.get("twitch_name", ""))
        self.tiktok_var = tk.StringVar(value=st.get("tiktok_name", ""))
        self.upd_url_var = tk.StringVar(value=st.get("update_url", "") or DEFAULT_UPDATE_URL)
        self.upd_auto_var = tk.BooleanVar(value=bool(st.get("auto_update_check", True)))
        self.updater = app.updater
        self.shell = SettingsShell(self, [
            ("GENERAL", [("General", self.build_general), ("OBS connection", self.build_connection)]),
            ("APP", [(self.SECTION_UPDATES, self.build_about)]),
        ], footer=("Disconnect & Quit", app.quit_app))
        self.shell.pack(fill="both", expand=True)

    # -- sections ------------------------------------------------------------
    def build_general(self, pane):
        su_section_title(pane, "THEMES")
        su_toggle_row(pane, "Apply a scene's theme when I switch to it",
                      "Switching scenes from this app also restyles them.", self.apply_var, self.save_settings)
        su_toggle_row(pane, "Follow OBS",
                      "Apply a scene's theme whenever OBS changes to it, also from inside OBS or a Stream Deck. "
                      "It restyles sources by itself, so leave it off while you're live unless you want that.",
                      self.follow_var, self.save_settings)
        ctk.CTkFrame(pane, height=1, fg_color=BORDER).pack(fill="x", padx=36, pady=(14, 0))
        su_section_title(pane, "NAMES ON STARTING SOON PAGES")
        hrow = ctk.CTkFrame(pane, fg_color="transparent")
        hrow.pack(fill="x", padx=36, pady=(0, 6))
        make_label(hrow, "Twitch", color=MUTED, width=60).pack(side="left")
        make_entry(hrow, self.twitch_var, width=170).pack(side="left", padx=(0, 12))
        make_label(hrow, "TikTok", color=MUTED, width=60).pack(side="left")
        make_entry(hrow, self.tiktok_var, width=170).pack(side="left", padx=(0, 12))
        make_button(hrow, "Save", self.save_handles, width=80).pack(side="left")
        make_label(pane, "Leave one empty to hide it. Links are built when you click Fill link on the Themes page.",
                   color=MUTED, size=12).pack(anchor="w", padx=36, pady=(2, 20))

    def build_connection(self, pane):
        su_section_title(pane, "WHERE OBS LIVES")
        row = ctk.CTkFrame(pane, fg_color="transparent")
        row.pack(fill="x", padx=36)
        make_label(row, "Address", color=MUTED, width=70).pack(side="left")
        make_entry(row, self.host_var, width=160).pack(side="left", padx=(0, 12))
        make_label(row, "Port", color=MUTED, width=40).pack(side="left")
        make_entry(row, self.port_var, width=90).pack(side="left", padx=(0, 12))
        make_button(row, "Save", self.save_connection, width=80).pack(side="left")
        make_label(pane, "In OBS: Tools > WebSocket Server Settings > Enable. Changes apply the next time you click "
                         "Connect. The password is only kept if you tick Remember (top bar).",
                   color=MUTED, size=12, wraplength=560, justify="left").pack(anchor="w", padx=36, pady=(10, 20))

    def build_about(self, pane):
        self.card = UpdateCard(pane, self.app, self.updater, "FoxDen Switcher version", SWITCHER_RELEASE_NOTES)
        self.card.pack(fill="x", padx=36)
        su_section_title(pane, "UPDATES")
        su_toggle_row(pane, "Look for updates by myself",
                      "Checks when the app opens and every few hours, then gets the update ready in the background. "
                      "It never installs without your click.", self.upd_auto_var, self.save_updates)
        tray = ("Closing the window keeps the app running in the system tray."
                if pystray is not None else
                "Tip: pip install pystray pillow lets the app hide in the system tray when you close it.")
        make_label(pane, tray, color=MUTED, size=12).pack(anchor="w", padx=36, pady=(6, 4))
        fold = make_more(pane, "Advanced")[1]
        inner = ctk.CTkFrame(fold, fg_color="transparent")
        inner.pack(fill="x", padx=28)
        urow = ctk.CTkFrame(inner, fg_color="transparent")
        urow.pack(fill="x", pady=(4, 4))
        make_label(urow, "Update link", color=MUTED, width=90).pack(side="left")
        make_entry(urow, self.upd_url_var, width=430, placeholder="https://.../foxden-update.json").pack(side="left")
        make_button(urow, "Save", self.save_updates, width=80).pack(side="left", padx=10)
        make_label(inner, "Installing keeps your config.json and themes, checks each download against its "
                          "fingerprint, and saves a copy of every replaced file in backups\\v<old version> next to "
                          "the app. Only use an update link you control: an update can replace the app's code.",
                   color=MUTED, size=12, wraplength=680, justify="left").pack(anchor="w", pady=(4, 8))
        make_button(inner, "Restore previous version", self.restore_backup, width=210).pack(anchor="w", pady=(0, 6))
        self.upd_status = make_label(inner, "", color=MUTED, size=12, wraplength=680, justify="left")
        self.upd_status.pack(anchor="w", pady=(0, 10))

    def refresh(self):
        pass

    def open_updates(self):
        self.shell.open(self.SECTION_UPDATES)

    def save_settings(self):
        self.app.cfg["settings"]["apply_on_switch"] = bool(self.apply_var.get())
        self.app.cfg["settings"]["follow_obs"] = bool(self.follow_var.get())
        self.app.save_cfg()

    # ---- updates ------------------------------------------------------
    @staticmethod
    def ver_tuple(text):
        return su_ver_tuple(text)

    def update_url(self):
        return self.upd_url_var.get().strip() or DEFAULT_UPDATE_URL

    def save_updates(self):
        url = self.upd_url_var.get().strip()
        self.app.cfg["settings"]["update_url"] = "" if url == DEFAULT_UPDATE_URL else url
        self.app.cfg["settings"]["auto_update_check"] = bool(self.upd_auto_var.get())
        if self.app.save_cfg():
            self.app.flash("Saved update settings", GREEN)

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
        latest = max(versions, key=lambda d: d.stat().st_mtime)   # newest backup by date (version numbers are not a safe order)
        files = [f for f in latest.rglob("*") if f.is_file() and f.suffix.lower() in self.ALLOWED_EXT]
        if not files:
            messagebox.showinfo("Restore", "The backup {} has no files in it.".format(latest.name))
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if not messagebox.askyesno(
                "Restore previous version",
                "Put the files from backups\\{} back ({} files)?\n\nThe versions that are there now are first "
                "saved in backups\\before_restore_{}. Your config.json is not touched. The app restarts "
                "afterwards.".format(latest.name, len(files), stamp)):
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
        self.upd_status.configure(text="Restored {}. Restarting...".format(latest.name), text_color=GREEN)
        self.app.flash("Restored {}. Restarting...".format(latest.name), GREEN)
        self.after(1500, self.app.restart_app)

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
    """Opens the FoxDen Auto Clipper, which is its own app in its own folder (so the two never clip twice)."""

    def __init__(self, master, app):
        super().__init__(master, fg_color=BG)
        self.app = app
        host = ctk.CTkScrollableFrame(self, fg_color=BG)
        host.pack(fill="both", expand=True)
        page_header(host, "Auto Clipper", "Catches your best moments while you stream. Nothing is ever posted.").pack(
            fill="x", padx=32, pady=(28, 14))
        card = make_card(host)
        card.pack(fill="x", padx=32, pady=8)
        make_label(card, "The Auto Clipper is its own app", bold=True).pack(anchor="w", padx=20, pady=(18, 2))
        self.launch_lbl = make_label(card, "", size=12, color=MUTED, wraplength=760, justify="left")
        self.launch_lbl.pack(anchor="w", padx=20, pady=(0, 10))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 20))
        self.launch_btn = make_button(row, "\u2702  Open Auto Clipper", self.open_clipper_app, kind="primary",
                                      width=220, height=46)
        self.launch_btn.pack(side="left")
        make_button(row, "Open clips folder", self.open_clips_folder, width=170, height=46).pack(side="left", padx=10)
        self.update_launcher()

    def refresh(self):
        self.update_launcher()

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


class App(ctk.CTk):
    def __init__(self, cfg):
        set_windows_app_id()
        super().__init__()
        self.icon_images = apply_app_icon(self)
        self.after(300, lambda: apply_app_icon(self))   # again after customtkinter's own icon step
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
        self.updater = SmoothUpdater(
            self, "FoxDen Switcher", VERSION,
            url=lambda: self.cfg["settings"].get("update_url", "") or DEFAULT_UPDATE_URL,
            user_agent="FoxDenSwitcher/" + VERSION, allowed=switcher_update_allowed,
            pending_path=UPDATE_PENDING_PATH, restart=self.restart_app)
        self.build_topbar()
        self.build_sidebar()

        self.container = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.container.grid(row=1, column=1, sticky="nsew")
        self.container.grid_columnconfigure(0, weight=1)
        self.container.grid_rowconfigure(0, weight=1)
        self.pages = {
            "Starting Soon": LooksPage(self.container, self),
            "Scenes": DashboardPage(self.container, self),
            "Manage Scenes": ScenesPage(self.container, self),
            "Scene Builder": BuilderPage(self.container, self),
            "Themes": ThemesPage(self.container, self),
            "Reactions": ReactionsPage(self.container, self),
            "AI Overlays": OverlayStudioPage(self.container, self),
            "TikTok Screens": TikTokScreensPage(self.container, self),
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
        self.after(6000, self.recheck_updates)    # and every few hours after that, while the app stays open
        self.updater.on_change(self.render_update_badge)
        su_after_restart(self, self.topbar, VERSION, SWITCHER_RELEASE_NOTES)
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
        self.topbar = bar
        self.flash_label = make_label(bar, "", size=13, color=GREEN)
        self.flash_label.pack(side="left", padx=(32, 0))

        # connection: one tidy pill on the right. The password box only shows while you're not connected.
        pill = ctk.CTkFrame(bar, fg_color=CARD, corner_radius=14)
        pill.pack(side="right", padx=(0, 20), pady=10)
        self.brb_return = ""             # the scene "I'm back" goes to
        self.brb_button = make_button(bar, "BRB", self.toggle_brb, kind="purple", width=110, height=36)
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
        try:
            self.brand_fox = tk.PhotoImage(master=self, data=FOX_ICON_64)
            tk.Label(brand, image=self.brand_fox, bg=SIDEBAR, bd=0, highlightthickness=0).pack(
                side="left", padx=(0, 10))
        except Exception:
            pass
        words = ctk.CTkFrame(brand, fg_color="transparent")
        words.pack(side="left", anchor="center")
        make_label(words, "FoxDen", size=24, bold=True, color=ACCENT).pack(anchor="w")
        make_label(words, "Switcher", size=14, bold=True, color=LAVENDER).pack(anchor="w")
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
            ("STREAM", (("Starting Soon", "\u25f7"), ("Scenes", "\u2302"),
                        ("TikTok Screens", "\u25b6"))),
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
            active = key == ("Scenes" if name == "Manage Scenes" else name)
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
        self.update_brb_button()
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

    # -- BRB -------------------------------------------------------------------

    BRB_SOURCE = "FoxDen BRB"
    BRB_PAGE = "overlays/brb.html"

    def brb_scene(self):
        for scene in self.session.scenes:
            if scene.strip().lower() in ("brb", "be right back"):
                return scene
        return ""

    def update_brb_button(self):
        s = self.session
        if not s.connected:
            self.brb_button.pack_forget()
            return
        away = bool(s.active_scene) and s.active_scene == self.brb_scene()
        if s.active_scene and not away:
            self.brb_return = s.active_scene       # however you get to BRB, this is where you came from
        self.brb_button.configure(text="I'm back" if away else "BRB",
                                  fg_color=ACCENT if away else PURPLE,
                                  hover_color=ACCENT_HOVER if away else PURPLE_HOVER,
                                  text_color=ON_ACCENT if away else "#ffffff")
        if not self.brb_button.winfo_manager():
            self.brb_button.pack(side="right", padx=(0, 10))

    def toggle_brb(self):
        if not self.need_connection():
            return
        try:
            self.refresh_scenes()
            active = self.session.client.get_current_program_scene().current_program_scene_name
            scene = self.brb_scene()
            if scene and active == scene:
                if not self.brb_return or self.brb_return not in self.session.scenes:
                    self.show_page("Scenes")
                    self.flash("Pick the scene to go back to", AMBER)
                    return
                self.switch_to_scene(self.brb_return)
                return
            created = not scene
            if created:
                scene = "BRB"
                self.session.client.create_scene(scene)
            self.brb_return = active
            try:
                self.add_brb_screen(scene, created)
            except Exception as exc:          # the switch matters more than the screen
                self.flash("BRB screen not added: {}".format(exc), AMBER, 8000)
            if created:
                self.refresh_scenes()
        except Exception as exc:
            self.on_obs_error(exc)
            return
        self.switch_to_scene(scene)

    def add_brb_screen(self, scene, new_scene):
        """Put the FoxDen BRB screen on top of the BRB scene, once. If you hide or delete it later, it stays that way."""
        settings = self.cfg["settings"]
        page = Path(PAGES_DIR) / self.BRB_PAGE
        if not page.is_file() or (settings.get("brb_screen_added") and not new_scene):
            return
        client = self.session.client
        if not any(i["sourceName"] == self.BRB_SOURCE for i in client.get_scene_item_list(scene).scene_items):
            video = client.get_video_settings()
            if any(i["inputName"] == self.BRB_SOURCE for i in client.get_input_list().inputs):
                item = client.create_scene_item(scene, self.BRB_SOURCE, True).scene_item_id
            else:
                item = client.create_input(scene, self.BRB_SOURCE, "browser_source",
                                           {"url": page.as_uri(), "width": 1920, "height": 1080,
                                            "is_local_file": False}, True).scene_item_id
            client.set_scene_item_transform(scene, item, {
                "positionX": 0, "positionY": 0, "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0,
                "boundsWidth": video.base_width, "boundsHeight": video.base_height})
        settings["brb_screen_added"] = True
        self.save_cfg()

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

    def ensure_scene(self, name):
        """Make sure OBS has a scene with this name, offering to create it. Returns True when it exists."""
        if not self.need_connection():
            return False
        if name in self.session.scenes:
            return True
        try:
            if name in [x["sceneName"] for x in self.session.client.get_scene_list().scenes]:
                self.session.refresh()
                return True
            if not messagebox.askyesno("Create scene?", "OBS has no scene called '{}' yet.\n\nCreate it now? "
                                       "It starts empty; nothing else in OBS changes.".format(name)):
                return False
            self.session.client.create_scene(name)
        except Exception as exc:
            self.on_obs_error(exc)
            return False
        self.session.refresh()
        self.flash("Created the '{}' scene in OBS".format(name))
        self.refresh_pages()
        return True

    def refresh_scenes(self):
        if self.session.connected:
            self.session.refresh()
        self.refresh_pages()

    def on_obs_error(self, exc):
        if obs_request_error(exc):
            # OBS answered but refused this one request: the connection is fine, so don't drop it
            messagebox.showerror("OBS couldn't do that", obs_error_text(exc))
            self.refresh_pages()
            return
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
            if events and self.current_page in ("Scenes", "Manage Scenes"):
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
        """Called as you type in the Scenes title box: waits for a short pause, then updates OBS."""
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

    def restart_app(self):
        """Start a fresh copy of this app (it waits for this one to close), then quit."""
        try:
            sock = getattr(self, "instance_sock", None)
            if sock is not None:
                sock.close()
            flags = 0x00000008 if os.name == "nt" else 0   # DETACHED_PROCESS
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "--restarted"], cwd=HERE,
                             creationflags=flags, close_fds=True)
        except Exception as exc:
            messagebox.showinfo("Restart", "The update is installed. Open the app again to use it.\n\n({})".format(exc))
        self.quit_app()

    def render_update_badge(self, up):
        """A pill in the top bar while an update is on its way or ready, so it can't be missed."""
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

    def show_update_badge(self, version):
        self.render_update_badge(self.updater)

    def update_badge_clicked(self):
        self.show_page("Settings")
        self.pages["Settings"].open_updates()
        if self.updater.state in ("downloading", "ready"):
            self.updater.install()

    def recheck_updates(self):
        if self.cfg["settings"].get("auto_update_check", True):
            self.pages["Settings"].check_updates(silent=True)
        self.after(3 * 3600 * 1000, self.recheck_updates)

    def quit_app(self):
        self.stop_animation()
        try:
            self.pages["Reactions"].tt_stop()
        except Exception:
            pass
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
        sock = claim_single_instance(wait=20.0 if "--restarted" in sys.argv else 0.0)
        if sock is None:
            return  # a copy is already running; it was asked to show its window
        app = App(cfg)
        app.instance_sock = sock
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

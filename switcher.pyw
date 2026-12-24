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
VERSION = "0.2.25.0"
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
    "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"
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
                   "Night sky, War Thunder, Forza, Metro 2033). Start (re)starts it from the minutes above; End jumps it to zero "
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

        themes = app.cfg["themes"]
        key = (session.active_scene, tuple((t.get("name"), t.get("scene"), t.get("accent_color"), t.get("title"),
                                            t.get("font"), t.get("category"), tuple(describe_theme(t)))
                                           for t in themes))
        if key == getattr(self, "grid_key", None):
            return                      # nothing changed: don't tear down and rebuild the cards (that was the lag)
        self.grid_key = key
        for widget in self.grid_frame.winfo_children():
            widget.destroy()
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
    "New Metro 2033 Starting Soon screen: a lamp-lit metro tunnel in FoxDen colours with a gas mask filter countdown",
    "Pick it on the Starting Soon page (or as a preset in Themes); the Dashboard countdown and go-live sequence drive it",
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

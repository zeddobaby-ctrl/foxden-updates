"""FoxDen App Kit.

Runs your stream apps on your own PC. It reads Twitch chat (no key needed)
and TikTok LIVE events from the BetterTok desktop app, hands them to each app
in the apps/ folder, and serves each app's overlay to OBS as a browser source.

Start it:      python foxkit.py
Dashboard:     http://127.0.0.1:8765/
App overlay:   http://127.0.0.1:8765/apps/<app-id>/

Make a new app: python new_app.py my-app "My App"

Only the Python standard library is required. TikTok events need the optional
`websockets` package (pip install -r requirements.txt).
"""

import argparse
import asyncio
import importlib.util
import json
import mimetypes
import os
import queue
import random
import re
import socket
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

# Apps do `from foxkit import BaseApp`; make that the same module when run as a script.
sys.modules.setdefault("foxkit", sys.modules[__name__])

KIT_VERSION = "1.1.0"
ROOT = Path(__file__).resolve().parent
APPS_DIR = ROOT / "apps"
KIT_DIR = ROOT / "kit"
DATA_DIR = ROOT / "data"
CONFIG_PATH = ROOT / "config.json"

DEFAULT_CONFIG = {
    "port": 8765,
    "twitch_channel": "",          # e.g. "zeddobaby" (lowercase, no #)
    "tiktok": True,                # read the BetterTok desktop app's local feed
    "tiktok_url": "ws://127.0.0.1:21213",
    "tiktok_hub_url": "ws://127.0.0.1:47880/raw",   # FoxDen TikTok hub, used first when it's running
    "command_prefix": "!",
    "mods": [],                    # extra usernames treated as mods in apps
    "disabled_apps": [],           # app ids to skip on start
}

LOCK = threading.RLock()   # every app callback runs under this, so apps never race


for _stream in (sys.stdout, sys.stderr):   # never crash on an emoji username
    try:
        _stream.reconfigure(errors="replace")
    except Exception:
        pass


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except ValueError as e:
            sys.exit(f"config.json has a typo ({e}). Fix it or delete it to start fresh.")
    else:
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
        log("Created config.json. Put your Twitch channel name in it.")
    return cfg


def atomic_write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Events and shared points
# --------------------------------------------------------------------------

class Msg:
    """A chat message from Twitch or TikTok."""

    def __init__(self, platform, user, text, display=None, is_mod=False, is_sub=False,
                 is_broadcaster=False, raw=None):
        self.platform = platform          # "twitch" | "tiktok" | "test"
        self.user = (user or "someone").lower()
        self.display = display or user or "someone"
        self.text = text or ""
        self.is_mod = is_mod or is_broadcaster
        self.is_sub = is_sub
        self.is_broadcaster = is_broadcaster
        self.raw = raw or {}

    def to_dict(self):
        return {"platform": self.platform, "user": self.user, "display": self.display,
                "text": self.text, "is_mod": self.is_mod, "is_sub": self.is_sub}


class TikTokEvent:
    """A TikTok LIVE event from BetterTok: gift, follow, like, share, join, viewers."""

    def __init__(self, kind, user=None, display=None, **data):
        self.kind = kind
        self.user = (user or "someone").lower()
        self.display = display or user or "someone"
        self.data = data   # gift: gift, count, diamonds | like: count | viewers: count

    def to_dict(self):
        return {"kind": self.kind, "user": self.user, "display": self.display, **self.data}


class Points:
    """Fox points shared by every app, saved to data/points.json."""

    def __init__(self):
        self.path = DATA_DIR / "points.json"
        self.table = {}
        self.names = {}
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                self.table = saved.get("points", {})
                self.names = saved.get("names", {})
            except ValueError:
                log("points.json was unreadable; starting from zero (old file kept as .bad)")
                self.path.replace(self.path.with_suffix(".bad"))
        self._dirty = False

    def get(self, user):
        return self.table.get(user.lower(), 0)

    def add(self, user, amount, display=None):
        key = user.lower()
        self.table[key] = max(0, self.table.get(key, 0) + int(amount))
        if display:
            self.names[key] = display
        self._dirty = True
        return self.table[key]

    def spend(self, user, amount):
        """Take points if the viewer has enough. Returns True when paid."""
        if self.get(user) < amount:
            return False
        self.add(user, -amount)
        return True

    def top(self, n=10):
        rows = sorted(self.table.items(), key=lambda kv: -kv[1])[:n]
        return [{"user": u, "display": self.names.get(u, u), "points": p} for u, p in rows]

    def flush(self):
        if self._dirty:
            atomic_write_json(self.path, {"points": self.table, "names": self.names})
            self._dirty = False


# --------------------------------------------------------------------------
# Apps
# --------------------------------------------------------------------------

class BaseApp:
    """Subclass this in apps/<id>/logic.py as `class App(BaseApp)`.

    Override whichever hooks you need:
      on_start()                       app loaded
      on_command(cmd, args, msg)       chat command like !hunt (cmd is "hunt")
      on_chat(msg)                     every chat message (after commands)
      on_tiktok(event)                 TikTok gift/follow/like/share/join/viewers
      on_action(name, data)            a button on the dashboard or overlay
      tick()                           once a second
      overlay_state()                  dict the overlay gets when it (re)connects

    Helpers:
      self.emit(event, data)           push to this app's overlay
      self.say(text)                   show a line in the kit console + dashboard feed
      self.state / self.save()         a dict saved to data/<id>.json
      self.settings                    "settings" from app.json
      self.points                      shared fox points (get/add/spend/top)
      self.cooldown(key, seconds)      True if allowed now, then starts the cooldown
    """

    def __init__(self, kit, app_id, manifest, folder):
        self.kit = kit
        self.id = app_id
        self.manifest = manifest
        self.folder = folder
        self.settings = dict(manifest.get("settings", {}))
        self.points = kit.points
        self.random = random
        self._state_path = DATA_DIR / f"{app_id}.json"
        self.state = {}
        if self._state_path.exists():
            try:
                self.state = json.loads(self._state_path.read_text(encoding="utf-8"))
            except ValueError:
                self.state = {}
        self._cooldowns = {}

    # hooks
    def on_start(self): pass
    def on_command(self, cmd, args, msg): pass
    def on_chat(self, msg): pass
    def on_tiktok(self, event): pass
    def on_action(self, name, data): pass
    def tick(self): pass
    def overlay_state(self): return {}

    # helpers
    def emit(self, event, data=None):
        self.kit.bus.publish(self.id, event, data or {})

    def say(self, text):
        log(f"[{self.id}]", text)
        self.kit.feed(self.id, text)

    def save(self):
        atomic_write_json(self._state_path, self.state)

    def cooldown(self, key, seconds):
        now = time.time()
        if now < self._cooldowns.get(key, 0):
            return False
        self._cooldowns[key] = now + seconds
        return True

    def cooldown_left(self, key):
        return max(0, int(self._cooldowns.get(key, 0) - time.time() + 0.999))


def load_app(kit, folder):
    manifest_path = folder / "app.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    app_id = folder.name
    logic = folder / "logic.py"
    cls = BaseApp
    if logic.exists():
        spec = importlib.util.spec_from_file_location(f"foxapp_{app_id.replace('-', '_')}", logic)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        cls = getattr(mod, "App", BaseApp)
    return cls(kit, app_id, manifest, folder)


# --------------------------------------------------------------------------
# Overlay push (Server-Sent Events)
# --------------------------------------------------------------------------

class Bus:
    def __init__(self):
        self.subs = {}   # app id -> list of queues
        self.lock = threading.Lock()

    def subscribe(self, app_id):
        q = queue.Queue(maxsize=500)
        with self.lock:
            self.subs.setdefault(app_id, []).append(q)
        return q

    def unsubscribe(self, app_id, q):
        with self.lock:
            if q in self.subs.get(app_id, []):
                self.subs[app_id].remove(q)

    def publish(self, app_id, event, data):
        payload = json.dumps({"event": event, "data": data}, ensure_ascii=False)
        with self.lock:
            targets = list(self.subs.get(app_id, []))
        for q in targets:
            try:
                q.put_nowait(payload)
            except queue.Full:
                pass


# --------------------------------------------------------------------------
# Kit
# --------------------------------------------------------------------------

class Kit:
    def __init__(self, cfg):
        self.cfg = cfg
        self.bus = Bus()
        self.points = Points()
        self.apps = {}
        self.errors = {}
        self.status = {"twitch": "off", "tiktok": "off"}
        self.recent = []      # dashboard feed
        self.mods = {m.lower() for m in cfg.get("mods", [])}

    def feed(self, source, text):
        self.recent.append({"t": time.strftime("%H:%M:%S"), "source": source, "text": text})
        del self.recent[:-60]
        self.bus.publish("_kit", "feed", self.recent[-1])

    def load_apps(self):
        disabled = set(self.cfg.get("disabled_apps", []))
        for folder in sorted(APPS_DIR.iterdir()):
            if not folder.is_dir() or folder.name.startswith(("_", ".")) or folder.name in disabled:
                continue
            if not (folder / "app.json").exists():
                continue
            try:
                app = load_app(self, folder)
                self.apps[app.id] = app
                self.call(app, "on_start")
                log(f"Loaded app: {app.manifest.get('name', app.id)}")
            except Exception:
                self.errors[folder.name] = traceback.format_exc()
                log(f"App {folder.name} failed to load:\n{self.errors[folder.name]}")

    def call(self, app, hook, *args):
        with LOCK:
            try:
                return getattr(app, hook)(*args)
            except Exception:
                err = traceback.format_exc()
                self.errors[app.id] = err
                log(f"[{app.id}] error in {hook}:\n{err}")
                return None

    def handle_chat(self, msg):
        if msg.user in self.mods:
            msg.is_mod = True
        prefix = self.cfg.get("command_prefix", "!")
        text = msg.text.strip()
        cmd, args = None, []
        if text.startswith(prefix) and len(text) > len(prefix):
            parts = text[len(prefix):].split()
            cmd, args = parts[0].lower(), parts[1:]
        for app in list(self.apps.values()):
            if cmd:
                self.call(app, "on_command", cmd, args, msg)
            self.call(app, "on_chat", msg)

    def handle_tiktok(self, event):
        for app in list(self.apps.values()):
            self.call(app, "on_tiktok", event)

    def tick_loop(self):
        last_flush = time.time()
        while True:
            time.sleep(1)
            for app in list(self.apps.values()):
                self.call(app, "tick")
            if time.time() - last_flush > 5:
                with LOCK:
                    self.points.flush()
                last_flush = time.time()


# --------------------------------------------------------------------------
# Twitch chat (anonymous read-only IRC, no key needed)
# --------------------------------------------------------------------------

def parse_tags(raw):
    tags = {}
    for part in raw.split(";"):
        k, _, v = part.partition("=")
        tags[k] = v.replace("\\s", " ").replace("\\:", ";").replace("\\\\", "\\")
    return tags


def twitch_loop(kit, channel):
    channel = channel.lower().lstrip("#")
    backoff = 2
    while True:
        try:
            kit.status["twitch"] = "connecting"
            sock = socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=330)
            nick = f"justinfan{random.randint(10000, 99999)}"
            sock.sendall(b"CAP REQ :twitch.tv/tags twitch.tv/commands\r\n")
            sock.sendall(f"NICK {nick}\r\nJOIN #{channel}\r\n".encode())
            kit.status["twitch"] = f"reading #{channel}"
            log(f"Twitch: reading chat in #{channel}")
            backoff = 2
            buf = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionError("Twitch closed the connection")
                buf += chunk
                while b"\r\n" in buf:
                    line, buf = buf.split(b"\r\n", 1)
                    handle_irc_line(kit, sock, line.decode("utf-8", "replace"))
        except Exception as e:
            kit.status["twitch"] = f"reconnecting ({e.__class__.__name__})"
            log(f"Twitch: connection lost ({e}). Retrying in {backoff}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)


def handle_irc_line(kit, sock, line):
    if line.startswith("PING"):
        sock.sendall(("PONG" + line[4:] + "\r\n").encode())
        return
    tags = {}
    if line.startswith("@"):
        raw_tags, _, line = line[1:].partition(" ")
        tags = parse_tags(raw_tags)
    m = re.match(r"^:(\w+)!\S+ PRIVMSG #\S+ :(.*)$", line)
    if not m:
        return
    user, text = m.group(1), m.group(2)
    badges = tags.get("badges", "")
    msg = Msg("twitch", user, text, display=tags.get("display-name") or user,
              is_mod=tags.get("mod") == "1", is_sub=tags.get("subscriber") == "1",
              is_broadcaster="broadcaster/" in badges, raw=tags)
    kit.handle_chat(msg)


# --------------------------------------------------------------------------
# TikTok via the BetterTok desktop app's local feed (optional)
# --------------------------------------------------------------------------

def tiktok_frame(kit, frame):
    t = frame.get("event") or frame.get("type")
    d = frame.get("data") or {}
    user, display = d.get("uniqueId"), d.get("nickname") or d.get("uniqueId")
    if t == "chat":
        kit.handle_chat(Msg("tiktok", user, d.get("comment", ""), display=display,
                            is_mod=bool(d.get("isModerator")), is_sub=bool(d.get("isSubscriber")), raw=d))
        return
    if t == "gift":
        if d.get("giftType") == 1 and not d.get("repeatEnd"):
            return   # streak still going; count it when it ends
        count = d.get("repeatCount") or 1
        ev = TikTokEvent("gift", user, display, gift=d.get("giftName"), count=count,
                         diamonds=(d.get("diamondCount") or 0) * count)
    elif t == "follow" or (t == "social" and "follow" in str(d.get("displayType", "")).lower()):
        ev = TikTokEvent("follow", user, display)
    elif t == "like":
        ev = TikTokEvent("like", user, display, count=d.get("likeCount") or 1)
    elif t == "share":
        ev = TikTokEvent("share", user, display)
    elif t == "member":
        ev = TikTokEvent("join", user, display)
    elif t == "roomUser":
        ev = TikTokEvent("viewers", count=d.get("viewerCount") or 0)
    else:
        return
    kit.handle_tiktok(ev)


def tiktok_loop(kit, url, hub_url=None):
    try:
        import websockets
    except ImportError:
        kit.status["tiktok"] = "off (run: pip install -r requirements.txt)"
        log("TikTok: off. Install it with: pip install -r requirements.txt")
        return

    async def run():
        backoff = 2
        while True:
            try:
                kit.status["tiktok"] = "connecting"
                ws, via = None, "BetterTok"
                if hub_url:       # the FoxDen TikTok hub shares one BetterTok link with every FoxDen app
                    try:
                        ws = await websockets.connect(hub_url, open_timeout=3)
                        via = "the FoxDen TikTok hub"
                    except Exception:
                        ws = None
                if ws is None:
                    ws = await websockets.connect(url)
                async with ws:
                    kit.status["tiktok"] = "connected to " + via
                    log("TikTok: connected to " + via)
                    backoff = 2
                    async for raw in ws:
                        try:
                            frame = json.loads(raw)
                        except ValueError:
                            continue
                        tiktok_frame(kit, frame)
            except Exception as e:
                kit.status["tiktok"] = "waiting for BetterTok app"
                if backoff >= 16:
                    log(f"TikTok: BetterTok not reachable ({e.__class__.__name__}). Is the app open?")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    asyncio.run(run())


# --------------------------------------------------------------------------
# Web server: dashboard, overlays, events
# --------------------------------------------------------------------------

def make_handler(kit):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def send_json(self, data, code=200):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_file(self, path):
            path = path.resolve()
            if not path.is_file() or not (path.is_relative_to(ROOT)):
                return self.send_error(404)
            body = path.read_bytes()
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path in ("/", "/dashboard"):
                return self.send_file(KIT_DIR / "dashboard.html")
            if path.startswith("/kit/"):
                return self.send_file(KIT_DIR / path[5:])
            if path == "/api/status":
                return self.send_json(self.status_payload())
            if path == "/api/feed":
                return self.stream("_kit", lambda: {"recent": kit.recent})
            m = re.match(r"^/apps/([\w-]+)/(.*)$", path)
            if m:
                app_id, rest = m.groups()
                app = kit.apps.get(app_id)
                if not app:
                    return self.send_error(404, "No such app (is it in disabled_apps?)")
                if rest == "events":
                    return self.stream(app_id, lambda: kit.call(app, "overlay_state") or {})
                return self.send_file(app.folder / (rest or "overlay.html"))
            if path == "/apps":
                self.send_response(301)
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_error(404)

        def do_POST(self):
            path = urlsplit(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self.send_json({"error": "bad json"}, 400)
            if path == "/api/test-chat":
                msg = Msg("test", body.get("user") or "testfox", body.get("text", ""),
                          is_mod=bool(body.get("mod")))
                kit.feed("test", f"{msg.display}: {msg.text}")
                kit.handle_chat(msg)
                return self.send_json({"ok": True})
            if path == "/api/test-tiktok":
                d = dict(body)
                kind = d.pop("kind", "gift")
                user = d.pop("user", "testfox")
                kit.feed("test", f"TikTok {kind} from {user}")
                kit.handle_tiktok(TikTokEvent(kind, user, user, **d))
                return self.send_json({"ok": True})
            m = re.match(r"^/api/apps/([\w-]+)/action$", path)
            if m and m.group(1) in kit.apps:
                app = kit.apps[m.group(1)]
                result = kit.call(app, "on_action", body.get("name", ""), body.get("data") or {})
                return self.send_json({"ok": True, "result": result})
            self.send_json({"error": "not found"}, 404)

        def status_payload(self):
            return {
                "version": KIT_VERSION,
                "status": kit.status,
                "points_top": kit.points.top(10),
                "apps": [{
                    "id": a.id,
                    "name": a.manifest.get("name", a.id),
                    "description": a.manifest.get("description", ""),
                    "commands": a.manifest.get("commands", []),
                    "actions": a.manifest.get("actions", []),
                    "overlay": {"url": f"/apps/{a.id}/", **a.manifest.get("overlay", {})},
                    "error": kit.errors.get(a.id, ""),
                } for a in kit.apps.values()],
                "load_errors": {k: v for k, v in kit.errors.items() if k not in kit.apps},
            }

        def stream(self, app_id, first):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = kit.bus.subscribe(app_id)
            try:
                hello = json.dumps({"event": "state", "data": first()}, ensure_ascii=False)
                self.wfile.write(f"data: {hello}\n\n".encode())
                self.wfile.flush()
                while True:
                    try:
                        payload = q.get(timeout=15)
                        self.wfile.write(f"data: {payload}\n\n".encode())
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                kit.bus.unsubscribe(app_id, q)
                self.close_connection = True

    return Handler


def main():
    p = argparse.ArgumentParser(description="FoxDen App Kit")
    p.add_argument("--port", type=int)
    p.add_argument("--channel", help="Twitch channel to read (overrides config.json)")
    p.add_argument("--no-tiktok", action="store_true")
    a = p.parse_args()

    cfg = load_config()
    if a.port:
        cfg["port"] = a.port
    if a.channel:
        cfg["twitch_channel"] = a.channel
    if a.no_tiktok:
        cfg["tiktok"] = False

    DATA_DIR.mkdir(exist_ok=True)
    kit = Kit(cfg)
    kit.load_apps()

    threading.Thread(target=kit.tick_loop, daemon=True).start()
    if cfg.get("twitch_channel"):
        threading.Thread(target=twitch_loop, args=(kit, cfg["twitch_channel"]), daemon=True).start()
    else:
        kit.status["twitch"] = "off (set twitch_channel in config.json)"
        log("Twitch: off. Put your channel name in config.json as twitch_channel.")
    if cfg.get("tiktok"):
        threading.Thread(target=tiktok_loop, args=(kit, cfg["tiktok_url"], cfg.get("tiktok_hub_url")), daemon=True).start()

    server = ThreadingHTTPServer(("127.0.0.1", cfg["port"]), make_handler(kit))
    server.daemon_threads = True
    log(f"FoxDen App Kit {KIT_VERSION} running. Dashboard: http://127.0.0.1:{cfg['port']}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with LOCK:
            kit.points.flush()
        log("Stopped. Points saved.")


if __name__ == "__main__":
    main()

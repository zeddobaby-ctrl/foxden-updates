"""FoxDen auto clipper: the parts that do not need a window.

Finds highlight moments and turns them into vertical (9:16) clips for TikTok, Shorts and Reels.
Everything here is free and runs on this computer:

- Live: listens to Twitch chat (read only, no login) and to your mic level in OBS. When chat
  suddenly gets busy or you suddenly get loud, the switcher saves the OBS replay buffer.
- Afterwards: ffmpeg (free) cuts the moment out of the replay and makes a 1080x1920 clip.
- Old recordings: scans a whole stream recording for its loudest moments and clips them.

Nothing is ever posted anywhere. Clips only land in a folder on this computer.
FoxDen Switcher (switcher.pyw) imports this file; it must sit next to it.
"""

import math
import os
import re
import shutil
import socket
import statistics
import subprocess
import threading
import time
from collections import deque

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
    "cam_rect": [0.0, 0.0, 0.3, 0.3],   # facecam box as fractions of the frame: x, y, w, h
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
}

MOMENT_WEIGHT = {   # how much a live-logged moment boosts that spot when the recording is scanned
    "manual": 15.0, "chat clip": 12.0, "close call": 10.0, "funny moment": 9.0, "chat hype": 8.0,
    "action burst": 8.0, "loud moment": 5.0, "obs hotkey": 15.0,
}

LAYOUTS = {
    "Blur fill": "Whole frame in the middle, blurred copy behind it. Works for everything.",
    "Facecam top": "Your facecam on top, the middle of the game below. Set the facecam box first.",
    "Center crop": "Cuts the middle of the frame to 9:16. Best when the action is in the center.",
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


def cut_vertical(ffmpeg, src, dst, start, length, layout="Blur fill", cam_rect=None, size=None):
    """Cut [start, start+length] out of src and save it as a vertical clip at dst."""
    w, h, dur = size or probe(ffmpeg, src)
    start = max(0.0, float(start))
    if dur:
        length = min(float(length), max(1.0, dur - start))
    tmp = dst + ".part.mp4"
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "{:.2f}".format(start), "-i", src,
           "-t", "{:.2f}".format(length), "-filter_complex", vertical_filter(layout, w, h, cam_rect),
           "-map", "[v]", "-map", "0:a:0?"] + video_encoder(ffmpeg) + [
           "-pix_fmt", "yuv420p", "-r", "60" if _fps_is_high(ffmpeg, src) else "30",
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


def _fps_is_high(ffmpeg, src):
    err = _run([ffmpeg, "-hide_banner", "-i", src], timeout=60).stderr.decode("utf-8", "ignore")
    m = re.search(r"(\d+(?:\.\d+)?) fps", err)
    return bool(m and float(m.group(1)) > 45)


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
        w.writerow(["time in recording", "kind", "score", "vertical short", "horizontal highlight", "long-form segment"])
        for r in rows:
            w.writerow([r.get("time", ""), r.get("kind", ""), r.get("score", ""), r.get("short", ""),
                        r.get("highlight", ""), r.get("long", "")])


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
    wip = os.path.join("D:\\", "Edits", "WIP")
    if os.name == "nt" and os.path.isdir(wip):
        return os.path.join(wip, "ForClaude", "Auto Clipper")
    home = os.path.expanduser("~")
    videos = os.path.join(home, "Videos")
    return os.path.join(videos if os.path.isdir(videos) else home, "FoxDen Clips")


def mmss(seconds):
    seconds = int(seconds)
    return "{}:{:02d}:{:02d}".format(seconds // 3600, seconds // 60 % 60, seconds % 60)

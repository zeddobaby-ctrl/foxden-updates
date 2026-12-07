"""FoxDen Edit Builder: turns the Auto Clipper's picks into a ready rough edit for DaVinci Resolve (free).

It reads the moments.csv lists the Auto Clipper writes in D:\\FoxDen Clips, picks the best player fights,
and writes a timeline file. In Resolve: File > Import > Timeline, pick the .fcpxml file, and the cut is
laid out with your clips already linked. Polish it, then render. It never posts anything.

- Short days (Mon/Tue/Thu/Fri/Sat): a ~30 s vertical 1080x1920 cut, one hit per clip, no captions.
- Long days (Wed/Sun): a 16:9 YouTube cut, 10-20 min. It opens cold on the best player kill (no title card),
  then plays every fight stretch that has a player kill in it, in the order it happened.
- Every clip keeps its full length as handles, so you can drag any cut point out in Resolve.

Free: Python (tkinter comes with it; customtkinter is used when installed) and ffmpeg (winget install
Gyan.FFmpeg). Also runs without a window:  pythonw foxden_edit_builder.pyw --auto [--date 2026-12-07]
[--kind short|long] [--clips "D:\\FoxDen Clips"]
[--picks "D:\\FoxDen Clips\\_resolve\\picks.txt"]   (Gallery picks: exactly those clips, in that order)
"""

import csv
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import traceback
import urllib.parse
from fractions import Fraction
from xml.sax.saxutils import quoteattr

APP_VERSION = "1.2.0"
APP_NAME = "FoxDen Edit Builder"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "edit_builder_config.json")
LOG_PATH = os.path.join(HERE, "edit_builder_log.txt")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

DEFAULTS = {
    "clips_dir": r"D:\FoxDen Clips",
    "lookback_hours": 36,        # scans newer than this count as "new" footage for the next edit
    "short_clips": 5,            # hits in a short
    "short_before": 4.5,         # seconds kept before each hit
    "short_after": 2.5,          # and after it
    "long_minutes": 15,          # aim for this long a long-form cut
    "long_min_minutes": 10,      # below this, single kill clips are added to fill it out
    "long_max_minutes": 20,      # never longer than this
    "long_lookback_hours": 96,   # long days look back further: everything since the last long day
    "cold_before": 3.5,          # cold open: seconds before the best player kill
    "cold_after": 3.0,           # and after it
    "long_days": [2, 6],         # Wed, Sun (Monday = 0)
    "clip_before": 30,           # where the hit sits in an Auto Clipper short (its seconds_before)
    "clip_after": 15,
    "ffmpeg": "",
}

# What each kind of moment is worth in a short. Talking, menus and deaths rank low: player kills only.
KIND_WEIGHT = {
    "manual": 3.0, "clip that": 3.0, "obs hotkey": 3.0, "chat clip": 2.0,
    "multi-kill": 2.6, "triple kill": 2.4, "double kill": 2.2, "kill": 2.0,
    "big fight": 1.6, "explosion": 1.3, "close call": 1.2, "action burst": 1.2,
    "last stand": 0.7, "chat hype": 0.5, "funny moment": 0.4, "loud moment": 0.0,
}
LIVE_KEEP = ("manual", "clip-that", "obs-hotkey", "chat-clip")   # live clips Zeddo or chat asked for
SKIP_DIRS = ("_calib", "_resolve")


# -------------------------------------------------------------- settings ----

def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except Exception:
        pass
    return s


def save_settings(s):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2)


def log(msg):
    line = "{}  {}".format(dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    return line


# ---------------------------------------------------------------- ffmpeg ----

def find_ffmpeg(configured=""):
    for c in (configured, os.path.join(HERE, "ffmpeg.exe")):
        if c and os.path.isfile(c):
            return c
    found = shutil.which("ffmpeg")
    if found:
        return found
    if os.name == "nt":   # winget puts it here and PATH may not have caught up
        base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
        if os.path.isdir(base):
            for root, _dirs, files in os.walk(base):
                if "ffmpeg.exe" in files:
                    return os.path.join(root, "ffmpeg.exe")
    return ""


FPS_NAMES = {"23.98": Fraction(24000, 1001), "23.976": Fraction(24000, 1001), "29.97": Fraction(30000, 1001),
             "59.94": Fraction(60000, 1001), "47.95": Fraction(48000, 1001)}


def probe(ffmpeg, path):
    """dict(w, h, fps Fraction, dur seconds, audio bool, rate) read from ffmpeg's own report."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=60, creationflags=NO_WINDOW)
    err = r.stderr.decode("utf-8", "ignore")
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", err)
    if not m:
        raise ValueError("ffmpeg could not read a video from " + os.path.basename(path))
    w, h = int(m.group(1)), int(m.group(2))
    fps = Fraction(60)
    m = re.search(r"Video:.*?([\d.]+) fps", err) or re.search(r"Video:.*?([\d.]+) tbr", err)
    if m:
        txt = m.group(1)
        fps = FPS_NAMES.get(txt) or Fraction(txt).limit_denominator(1001)
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    am = re.search(r"Audio:.*?(\d{4,6}) Hz", err)
    return {"w": w, "h": h, "fps": fps, "dur": dur, "audio": bool(am), "rate": int(am.group(1)) if am else 48000}


# ---------------------------------------------------------------- picks -----

def secs(txt):
    parts = [float(p) for p in txt.strip().split(":")]
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def is_dupe(name):
    """The '-2' copies a scan race made on 2026-12-05."""
    return bool(re.search(r"-\d\.(mp4|mkv|mov)$", name))


def scan_folders(clips_dir):
    """{recording name: folder} using the newest moments.csv for each recording (rescans win)."""
    best = {}
    for root, dirs, files in os.walk(clips_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        if "moments.csv" in files:
            p = os.path.join(root, "moments.csv")
            rec = os.path.basename(root)
            t = os.path.getmtime(p)
            if rec not in best or t > best[rec][0]:
                best[rec] = (t, root)
    return {rec: (root, t) for rec, (t, root) in best.items()}


def read_moments(folder):
    rows = []
    with open(os.path.join(folder, "moments.csv"), encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows


def load_skip(clips_dir):
    """File names never to use (bot/AAA kills, filler): one per line in _resolve\\skip.txt; # starts a note."""
    names = set()
    try:
        with open(os.path.join(clips_dir, "_resolve", "skip.txt"), encoding="utf-8") as f:
            for line in f:
                line = line.split("#")[0].strip()
                if line:
                    names.add(os.path.basename(line).lower())
    except OSError:
        pass
    return names


def flagged(r):
    """True when the Auto Clipper marks a row as a bot/AI kill or not wanted (optional columns)."""
    for col in ("bot", "ai kill", "skip"):
        if (r.get(col) or "").strip().lower() in ("1", "yes", "true", "y"):
            return True
    # Clipper 1.1.0+ "target": "player" (kill feed confirmed), "ai or assist" (AAA, howitzer, pillbox, assist), ""
    return (r.get("target") or "").strip().lower() in ("bot", "ai or assist", "ai", "assist")


def gather(s, now=None, log_fn=print, lookback=None):
    """All usable moments from scans newer than lookback hours: list of dicts."""
    now = now or dt.datetime.now()
    since = (now - dt.timedelta(hours=float(lookback or s["lookback_hours"]))).timestamp()
    clips_dir = s["clips_dir"]
    skip = load_skip(clips_dir)
    out = []
    for rec, (folder, mtime) in sorted(scan_folders(clips_dir).items()):
        if mtime < since:
            continue
        rows = read_moments(folder)
        has_target = bool(rows) and "target" in rows[0]     # Clipper 1.1.0+ reads the kill feed
        for r in rows:
            if flagged(r) or {(r.get("vertical short") or "").lower(), (r.get("long-form segment") or "").lower()} & skip:
                continue
            kind = (r.get("kind") or "").strip()
            score = float(r.get("score") or 0)
            t = r.get("time in recording", "")
            short, longseg = (r.get("vertical short") or "").strip(), (r.get("long-form segment") or "").strip()
            try:
                peak = float(r.get("peak in clip") or "")   # Clipper 1.1.0+: shorts are fitted to each fight
            except ValueError:
                peak = None
            target = (r.get("target") or "").strip().lower()
            # player kill: kill feed confirmed (1.1.0+); older scans can only go by the kind of moment
            player = target == "player" if has_target else "kill" in kind.lower()
            hl = (r.get("horizontal highlight") or "").strip()
            if hl and not is_dupe(hl) and player and " to " not in t:
                p = os.path.join(folder, "highlights", hl)
                if os.path.isfile(p):
                    out.append({"type": "highlight", "path": p, "kind": kind, "score": score, "rec": rec,
                                "t": secs(t), "peak": peak, "player": True, "confirmed": has_target,
                                "label": "{} {}".format(kind, t)})
            if short and not is_dupe(short):
                p = os.path.join(folder, "shorts", short)
                if os.path.isfile(p):
                    out.append({"type": "short", "path": p, "kind": kind, "score": score, "rec": rec,
                                "t": secs(t), "peak": peak, "label": "{} {}".format(kind, t),
                                "player": (r.get("target") or "").strip().lower() == "player"})
            if longseg and not is_dupe(longseg):
                p = os.path.join(folder, "long", longseg)
                if os.path.isfile(p):
                    a, b = (secs(t.split(" to ")[0]), secs(t.split(" to ")[1])) if " to " in t else (0.0, 0.0)
                    out.append({"type": "long", "path": p, "kind": kind, "score": score, "rec": rec, "t": a,
                                "t_end": b, "label": "fight {}".format(t)})
        log_fn("  {}: {}".format(rec, os.path.relpath(folder, clips_dir)))
    # live clips Zeddo or chat asked for by hand (no moments.csv for those)
    for name in sorted(os.listdir(clips_dir)) if os.path.isdir(clips_dir) else []:
        d = os.path.join(clips_dir, name, "shorts")
        if not name.endswith(" live") or not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            p = os.path.join(d, f)
            if is_dupe(f) or f.lower() in skip or os.path.getmtime(p) < since or not any(k in f for k in LIVE_KEEP):
                continue
            kind = next(k for k in LIVE_KEEP if k in f).replace("-", " ")
            out.append({"type": "short", "path": p, "kind": kind, "score": 60.0, "rec": name, "t": 0.0,
                        "live": True, "label": "live " + kind})
    return out


def weight(m):
    w = m["score"] * KIND_WEIGHT.get(m["kind"].split(",")[0].strip(), 0.8)
    return w * 3.0 if m.get("player") else w      # confirmed player kills always outrank everything else


def plan_short(moments, s, info):
    """[(moment, in seconds, out seconds)] for a ~30 s short: strongest hit first, then building up."""
    cands = [m for m in moments if m["type"] == "short" and weight(m) > 0]
    cands.sort(key=weight, reverse=True)
    picked = []
    for m in cands:
        if len(picked) >= int(s["short_clips"]):
            break
        if any(p["rec"] == m["rec"] and abs(p["t"] - m["t"]) < 20 for p in picked):
            continue
        picked.append(m)
    if not picked:
        return []
    order = [picked[0]] + sorted(picked[1:], key=weight)
    edits = []
    for m in order:
        dur = info[m["path"]]["dur"]
        if m.get("peak") is not None:
            hit = min(m["peak"], dur)
        elif m.get("live"):
            hit = dur - float(s["clip_after"])            # live clips end clip_after seconds past the moment
        elif m["kind"] == "last stand":
            hit = dur - 1.0 - float(s["short_after"])    # these end on the death card
        else:
            hit = min(float(s["clip_before"]), dur)
        a = max(0.3, hit - float(s["short_before"]))       # stay clear of the Clipper's fade-in / fade-out
        b = min(dur - 0.45, hit + float(s["short_after"]))
        if b - a >= 1.0:
            edits.append((m, a, b))
    return edits


def plan_long(moments, s, info):
    """[(moment, in, out)] for a 16:9 YouTube cut. Player kills only, no title card:
    1. cold open: the best player kill, a few seconds either side of the hit;
    2. every fight stretch (Clipper long-form segment) that has a player kill in it, strongest first until the
       target length, then put back in the order it happened;
    3. if that's still under long_min_minutes, single player-kill clips not already covered fill it out."""
    kills = sorted([m for m in moments if m["type"] == "highlight" and m.get("player")], key=weight, reverse=True)
    if not kills:
        return []
    target, low, high = (float(s[k]) * 60 for k in ("long_minutes", "long_min_minutes", "long_max_minutes"))

    def kills_in(seg):
        return [k for k in kills if k["rec"] == seg["rec"] and seg["t"] - 2 <= k["t"] <= seg["t_end"] + 2]

    segs = []
    for m in moments:
        if m["type"] == "long":
            k = kills_in(m)
            if k:
                m["kills"] = len(k)
                m["label"] = "{} ({} player kill{})".format(m["label"], len(k), "" if len(k) == 1 else "s")
                segs.append(m)
    segs.sort(key=lambda m: (m["kills"], m["score"]), reverse=True)
    body, total = [], 0.0
    for m in segs:
        d = info[m["path"]]["dur"]
        if total + d > high:
            continue
        body.append((m, 0.0, d))
        total += d
        if total >= target:
            break
    covered = {id(k) for m, _a, _b in body for k in kills_in(m)}
    if total < low:                           # not enough fight stretches: add single kills
        for k in kills:
            if id(k) in covered:
                continue
            d = info[k["path"]]["dur"]
            if total + d > high:
                continue
            body.append((k, 0.3, max(0.6, d - 0.45)))   # clear of the Clipper's fades
            total += d
            if total >= target:
                break
    body.sort(key=lambda e: (e[0]["rec"], e[0]["t"]))
    best = kills[0]
    dur = info[best["path"]]["dur"]
    hit = min(best["peak"], dur) if best.get("peak") is not None else min(float(s["clip_before"]), dur)
    a = max(0.3, hit - float(s["cold_before"]))
    b = min(dur - 0.45, hit + float(s["cold_after"]))
    cold = dict(best, label="cold open: " + best["label"])
    return ([(cold, a, b)] if b - a >= 1.0 else []) + body


def chapters(edits, s):
    """YouTube chapter lines for the description: one per fight, the first at 0:00 (it covers the cold open),
    each at least 10 s long as YouTube requires."""
    lines, t, n, last = [], 0.0, 0, -10.0
    for m, a, b in edits:
        if not m["label"].startswith("cold open"):
            n += 1
            kills = m.get("kills", 1)
            at = 0.0 if n == 1 else t
            if n == 1 or at - last >= 10:
                lines.append("{}:{:02d} Fight {}: {} player kill{}".format(int(at // 60), int(at % 60), n, kills,
                                                                           "" if kills == 1 else "s"))
                last = at
        t += b - a
    return lines


# --------------------------------------------------------------- writers ----

def file_url(path):
    """file:///D:/FoxDen%20Clips/... the way Resolve and Final Cut expect it."""
    p = os.path.abspath(path).replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", p):
        return "file:///" + p[:2] + urllib.parse.quote(p[2:])
    return "file://" + urllib.parse.quote(p)


def rt(frames, fps):
    """FCPXML time for a whole number of frames, kept on the frame grid (e.g. 1530/60s or 91091/60000s)."""
    fd = Fraction(1) / fps
    frames = int(frames)
    return "0s" if frames == 0 else "{}/{}s".format(frames * fd.numerator, fd.denominator)


def write_fcpxml(path, title, edits, info, width, height, fps):
    fd = Fraction(1) / fps
    fmt_id = "r1"
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<!DOCTYPE fcpxml>", '<fcpxml version="1.10">',
             "  <resources>",
             '    <format id="{}" name="FoxDen {}x{}" frameDuration="{}/{}s" width="{}" height="{}"/>'.format(
                 fmt_id, width, height, fd.numerator, fd.denominator, width, height)]
    assets, fmts = {}, {(width, height, fps): fmt_id}
    n = 2
    for m, _a, _b in edits:
        p = m["path"]
        if p in assets:
            continue
        i = info[p]
        key = (i["w"], i["h"], i["fps"])
        if key not in fmts:
            fmts[key] = "r{}".format(n)
            n += 1
            f = Fraction(1) / i["fps"]
            lines.append('    <format id="{}" frameDuration="{}/{}s" width="{}" height="{}"/>'.format(
                fmts[key], f.numerator, f.denominator, i["w"], i["h"]))
        aid = "r{}".format(n)
        n += 1
        assets[p] = aid
        frames = int(i["dur"] * i["fps"])
        audio = ' hasAudio="1" audioSources="1" audioChannels="2" audioRate="{}"'.format(i["rate"]) if i["audio"] else ""
        lines.append('    <asset id="{}" name={} start="0s" duration="{}" hasVideo="1" format="{}"{}>'.format(
            aid, quoteattr(os.path.basename(p)), rt(frames, i["fps"]), fmts[key], audio))
        lines.append('      <media-rep kind="original-media" src={}/>'.format(quoteattr(file_url(p))))
        lines.append("    </asset>")
    lines.append("  </resources>")
    clips, offset = [], 0
    for m, a, b in edits:
        i = info[m["path"]]
        length = max(1, round((b - a) * fps))
        src_start = rt(round(a * i["fps"]), i["fps"])
        clips.append('            <asset-clip ref="{}" offset="{}" name={} start="{}" duration="{}" format="{}" '
                     'tcFormat="NDF"/>'.format(assets[m["path"]], rt(offset, fps), quoteattr(m["label"]),
                                               src_start, rt(length, fps),
                                               fmts[(i["w"], i["h"], i["fps"])]))
        offset += length
    lines += ["  <library>",
              "    <event name={}>".format(quoteattr(title)),
              "      <project name={}>".format(quoteattr(title)),
              '        <sequence format="{}" duration="{}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" '
              'audioRate="48k">'.format(fmt_id, rt(offset, fps)),
              "          <spine>"] + clips + [
              "          </spine>", "        </sequence>", "      </project>", "    </event>", "  </library>",
              "</fcpxml>"]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return offset / fps


def write_otio(path, title, edits, info, fps):
    """The same cut as OpenTimelineIO (Resolve 18.5+ imports .otio too): a backup if the FCPXML ever fails."""
    def rtime(v, rate):
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(rate), "value": float(v)}

    def trange(start, dur, rate):
        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": rtime(start, rate), "duration": rtime(dur, rate)}

    def clip(m, a, b, kind):
        i = info[m["path"]]
        r = float(i["fps"])
        return {"OTIO_SCHEMA": "Clip.2", "name": m["label"], "metadata": {},
                "source_range": trange(round(a * r), max(1, round((b - a) * r)), r),
                "media_references": {"DEFAULT_MEDIA": {
                    "OTIO_SCHEMA": "ExternalReference.1", "name": os.path.basename(m["path"]), "metadata": {},
                    "target_url": file_url(m["path"]),
                    "available_range": trange(0, int(i["dur"] * r), r)}},
                "active_media_reference_key": "DEFAULT_MEDIA", "effects": [], "markers": [], "enabled": True}

    tracks = []
    for kind in ("Video", "Audio"):
        tracks.append({"OTIO_SCHEMA": "Track.1", "name": kind[0] + "1", "kind": kind, "metadata": {},
                       "children": [clip(m, a, b, kind) for m, a, b in edits
                                    if kind == "Video" or info[m["path"]]["audio"]],
                       "effects": [], "markers": [], "enabled": True, "source_range": None})
    doc = {"OTIO_SCHEMA": "Timeline.1", "name": title, "metadata": {},
           "global_start_time": rtime(0, float(fps)),
           "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "metadata": {}, "children": tracks,
                      "effects": [], "markers": [], "enabled": True, "source_range": None}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)


def fmt_secs(v):
    return "{}:{:04.1f}".format(int(v // 60), v % 60)


# ----------------------------------------------------------------- build ----

def edit_kind(day, s):
    return "long" if day.weekday() in [int(x) for x in s["long_days"]] else "short"


def read_picks(path, log_fn=print):
    """Full clip paths from a Gallery picks file, in order. # starts a comment; missing files are skipped."""
    out = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip().strip('"')
            if not line or line.startswith("#"):
                continue
            if os.path.isfile(line):
                out.append(os.path.normpath(line))
            else:
                log_fn("  skipped (file not found): " + line)
    return out


def short_index(clips_dir):
    """{short file name (lower case): moments.csv row} over every scan, newest scan winning."""
    found = {}
    for root, dirs, files in os.walk(clips_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        if "moments.csv" not in files:
            continue
        mt = os.path.getmtime(os.path.join(root, "moments.csv"))
        try:
            rows = read_moments(root)
        except Exception:
            continue
        for r in rows:
            name = (r.get("vertical short") or "").strip().lower()
            if name and (name not in found or mt > found[name][0]):
                found[name] = (mt, r)
    return {k: v[1] for k, v in found.items()}


def picks_moments(paths, clips_dir):
    """Moments for hand-picked clips: the peak from moments.csv when the clip is listed there."""
    idx = short_index(clips_dir)
    out = []
    for p in paths:
        r = idx.get(os.path.basename(p).lower())
        m = {"type": "short", "path": p, "rec": os.path.basename(os.path.dirname(os.path.dirname(p))),
             "t": 0.0, "score": 0.0, "kind": "pick", "picked": True}
        if r is not None:
            m["kind"] = (r.get("kind") or "pick").strip()
            m["matched"] = True
            try:
                m["peak"] = float(r.get("peak in clip") or "")
            except ValueError:
                m["peak"] = None
        m["label"] = "{} {}".format(m["kind"], os.path.splitext(os.path.basename(p))[0][-20:])
        out.append(m)
    return out


def plan_picks(moments, s, info, kind):
    """Hand-picked clips in the given order: cut around the peak when it's known, else use the whole clip."""
    edits = []
    for m in moments:
        dur = info[m["path"]]["dur"]
        if kind == "short" and m.get("peak") is not None:
            a = max(0.3, m["peak"] - float(s["short_before"]))
            b = min(dur - 0.45, m["peak"] + float(s["short_after"]))
        elif kind == "short" and m.get("matched"):          # Clipper 1.0.x short: the hit sits at clip_before
            edits += plan_short([dict(m, score=1.0, kind=m["kind"] if KIND_WEIGHT.get(m["kind"], 0) > 0 else "explosion")],
                                dict(s, short_clips=1), info)
            continue
        else:
            a, b = 0.0, dur
        if b - a >= 1.0:
            edits.append((m, a, b))
    return edits


def build(s, day=None, kind=None, log_fn=print, picks=None):
    """Writes <clips>\\_resolve\\<date>\\<date>_<kind>.fcpxml (+ .otio, picks.txt). Returns the fcpxml path.
    With picks (a Gallery picks file) it uses exactly those clips, in that order, and names the files <date>_picks."""
    day = day or dt.date.today()
    kind = kind or ("short" if picks else edit_kind(day, s))
    ff = find_ffmpeg(s.get("ffmpeg", ""))
    if not ff:
        raise RuntimeError("ffmpeg isn't installed. Open PowerShell and run:  winget install Gyan.FFmpeg")
    if not os.path.isdir(s["clips_dir"]):
        raise RuntimeError("Can't find the clips folder: " + s["clips_dir"])
    log_fn(log("Building the {} edit for {} from {}{}".format(kind, day.isoformat(), s["clips_dir"],
                                                             " (Gallery picks)" if picks else "")))
    hours = s["lookback_hours"] if kind == "short" else s.get("long_lookback_hours", 96)
    if picks:
        moments = picks_moments(read_picks(picks, log_fn), s["clips_dir"])
        if not moments:
            raise RuntimeError("None of the picked clips were found. Pick them again in the Gallery.")
    else:
        moments = gather(s, log_fn=log_fn, lookback=hours)
        want = ("short",) if kind == "short" else ("long", "highlight")
        moments = [m for m in moments if m["type"] in want]
    if not moments:
        raise RuntimeError("No new Auto Clipper picks from the last {} hours. Run a scan first, or raise "
                           "'look back' in the settings.".format(hours))
    info = {}
    for m in moments:
        try:
            info[m["path"]] = probe(ff, m["path"])
        except Exception as e:
            log_fn("  skipped {}: {}".format(os.path.basename(m["path"]), e))
    moments = [m for m in moments if m["path"] in info and info[m["path"]]["dur"] > 1]
    if picks:
        edits = plan_picks(moments, s, info, kind)
    else:
        edits = plan_short(moments, s, info) if kind == "short" else plan_long(moments, s, info)
    if not edits:
        raise RuntimeError("Nothing good enough to cut today (only talking or menu moments)." if kind == "short"
                           else "No player kills in the last {} hours of Auto Clipper scans.".format(hours))
    first = info[edits[0][0]["path"]]
    width, height = (1080, 1920) if kind == "short" else (max(first["w"], 1920), max(first["h"], 1080))
    fps = first["fps"]
    out_dir = os.path.join(s["clips_dir"], "_resolve", day.isoformat())
    os.makedirs(out_dir, exist_ok=True)
    title = "FoxDen {} {}".format(day.isoformat(), "Picks" if picks else ("Short" if kind == "short" else "Long"))
    base = os.path.join(out_dir, "{}_{}".format(day.isoformat(), "picks" if picks else kind))
    total = write_fcpxml(base + ".fcpxml", title, edits, info, width, height, fps)
    write_otio(base + ".otio", title, edits, info, fps)
    with open(base + ("_list.txt" if picks else "_picks.txt"), "w", encoding="utf-8") as f:
        f.write("{}  ({} clips, {} long, {}x{} @ {:.2f} fps)\n\n".format(title, len(edits), fmt_secs(float(total)),
                                                                       width, height, float(fps)))
        for n, (m, a, b) in enumerate(edits, 1):
            f.write("{:2d}. {:<28} {} to {}  {}\n".format(n, m["label"], fmt_secs(a), fmt_secs(b),
                                                         os.path.relpath(m["path"], s["clips_dir"])))
        if kind == "long":
            if float(total) < float(s["long_min_minutes"]) * 60:
                f.write("\nTOO SHORT: only {} of player-kill footage in the last {} hours, under the {} min minimum "
                        "for a long video. Stream more, rescan, or post a short instead.\n".format(
                            fmt_secs(float(total)), hours, s["long_min_minutes"]))
            if not all(m.get("confirmed", True) for m, _a, _b in edits):
                f.write("\nHeads up: some scans are from before Clipper 1.1.0, so their kills aren't checked against "
                        "the kill feed (could be AI or AAA kills). Watch those clips.\n")
            f.write("\nYouTube chapters (paste into the description):\n" + "\n".join(chapters(edits, s)) + "\n")
        f.write("\nIn DaVinci Resolve: File > Import > Timeline, pick {}\n".format(os.path.basename(base) + ".fcpxml"))
    log_fn(log("Done: {} clips, {} long -> {}".format(len(edits), fmt_secs(float(total)), base + ".fcpxml")))
    return base + ".fcpxml"


# -------------------------------------------------------------------- UI ----

BG, CARD, BORDER = "#120b1a", "#1f1430", "#3d2a5a"
ACCENT, ACCENT_HOVER, ON_ACCENT = "#F2793A", "#D35F27", "#1c0f1f"
PURPLE, TEXT, MUTED, GREEN, RED = "#9B4DFF", "#F4EEFB", "#A898BE", "#2ecc71", "#e5484d"


def run_ui():
    import tkinter as tk
    from tkinter import filedialog
    try:
        import customtkinter as ctk
    except ImportError:
        ctk = None
    s = load_settings()
    root = ctk.CTk() if ctk else tk.Tk()
    if ctk:
        ctk.set_appearance_mode("dark")
        root.configure(fg_color=BG)
    else:
        root.configure(bg=BG)
    root.title("{} {}".format(APP_NAME, APP_VERSION))
    root.geometry("640x520")
    root.minsize(560, 460)

    def label(parent, text, size=13, color=TEXT, bold=False):
        if ctk:
            return ctk.CTkLabel(parent, text=text, text_color=color, font=("Segoe UI", size, "bold" if bold else "normal"),
                                justify="left", anchor="w")
        return tk.Label(parent, text=text, fg=color, bg=BG, font=("Segoe UI", size, "bold" if bold else "normal"),
                        justify="left", anchor="w")

    def button(parent, text, cmd, primary=False):
        if ctk:
            return ctk.CTkButton(parent, text=text, command=cmd, height=40, corner_radius=10,
                                 fg_color=ACCENT if primary else CARD, hover_color=ACCENT_HOVER if primary else BORDER,
                                 text_color=ON_ACCENT if primary else TEXT, border_width=0 if primary else 1,
                                 border_color=BORDER, font=("Segoe UI", 14, "bold" if primary else "normal"))
        return tk.Button(parent, text=text, command=cmd, bg=ACCENT if primary else CARD,
                         fg=ON_ACCENT if primary else TEXT, relief="flat", padx=14, pady=8)

    pad = {"padx": 18, "pady": (6, 0)}
    label(root, "\U0001F98A  " + APP_NAME, 20, bold=True).pack(fill="x", padx=18, pady=(16, 0))
    label(root, "Builds a rough edit from the Auto Clipper's picks for DaVinci Resolve.", 12, MUTED).pack(fill="x", **pad)

    row = tk.Frame(root, bg=BG)
    row.pack(fill="x", padx=18, pady=(14, 0))
    day_var = tk.StringVar(value=dt.date.today().isoformat())
    kind_var = tk.StringVar(value="Auto (by weekday)")
    label(row, "Edit for", 13).pack(side="left")
    (ctk.CTkEntry(row, textvariable=day_var, width=120) if ctk else tk.Entry(row, textvariable=day_var, width=12)).pack(
        side="left", padx=8)
    choices = ["Auto (by weekday)", "Short (9:16)", "Long (16:9)"]
    (ctk.CTkOptionMenu(row, variable=kind_var, values=choices, fg_color=CARD, button_color=PURPLE)
     if ctk else tk.OptionMenu(row, kind_var, *choices)).pack(side="left", padx=8)

    row2 = tk.Frame(root, bg=BG)
    row2.pack(fill="x", padx=18, pady=(10, 0))
    dir_var = tk.StringVar(value=s["clips_dir"])
    label(row2, "Clips folder", 13).pack(side="left")
    (ctk.CTkEntry(row2, textvariable=dir_var, width=300) if ctk else tk.Entry(row2, textvariable=dir_var, width=36)).pack(
        side="left", padx=8)

    def browse():
        d = filedialog.askdirectory(initialdir=dir_var.get() or "D:\\")
        if d:
            dir_var.set(os.path.normpath(d))

    button(row2, "Browse", browse).pack(side="left")

    status = label(root, "", 13, MUTED)
    out = tk.Text(root, height=12, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", wrap="word",
                  font=("Consolas", 10), highlightthickness=1, highlightbackground=BORDER)
    last = {"path": ""}

    def say(msg):
        root.after(0, lambda: (out.insert("end", msg + "\n"), out.see("end")))

    def go():
        try:
            day = dt.date.fromisoformat(day_var.get().strip())
        except ValueError:
            status.configure(text="Date must look like 2026-12-07", text_color=RED) if ctk else status.configure(
                text="Date must look like 2026-12-07", fg=RED)
            return
        k = {"Short (9:16)": "short", "Long (16:9)": "long"}.get(kind_var.get())
        s["clips_dir"] = dir_var.get().strip()
        save_settings(s)
        out.delete("1.0", "end")
        build_btn.configure(state="disabled")

        def work():
            try:
                p = build(s, day, k, log_fn=say)
                last["path"] = p
                say("\nReady. In Resolve: File > Import > Timeline, then pick:\n" + p)
            except Exception as e:
                log(traceback.format_exc())
                say("\nCouldn't build it: {}".format(e))
            root.after(0, lambda: build_btn.configure(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    def open_folder():
        d = os.path.dirname(last["path"]) if last["path"] else os.path.join(dir_var.get(), "_resolve")
        if os.path.isdir(d) and os.name == "nt":
            os.startfile(d)

    row3 = tk.Frame(root, bg=BG)
    row3.pack(fill="x", padx=18, pady=(16, 0))
    build_btn = button(row3, "Build rough edit", go, primary=True)
    build_btn.pack(side="left")
    button(row3, "Open edits folder", open_folder).pack(side="left", padx=10)
    status.pack(fill="x", **pad)
    out.pack(fill="both", expand=True, padx=18, pady=(8, 18))
    root.mainloop()


def main(argv):
    if "--auto" in argv:
        s = load_settings()
        day = kind = None
        if "--date" in argv:
            day = dt.date.fromisoformat(argv[argv.index("--date") + 1])
        if "--kind" in argv:
            kind = argv[argv.index("--kind") + 1]
        if "--clips" in argv:
            s["clips_dir"] = argv[argv.index("--clips") + 1]
        picks = argv[argv.index("--picks") + 1] if "--picks" in argv else None
        if "--lookback" in argv:
            s["lookback_hours"] = s["long_lookback_hours"] = float(argv[argv.index("--lookback") + 1])
        try:
            print(build(s, day, kind, picks=picks))
            return 0
        except Exception as e:
            print(log("FAILED: {}".format(e)), file=sys.stderr)
            return 1
    run_ui()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

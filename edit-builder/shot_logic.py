"""FoxDen shot logic checker + shot rating (for daily shorts and the Edit Builder).

Zeddo (2026-12-22): "make a logic checker that checks against something random happening and something
influenced by me", and "rate the clips using a rating system where certain things happening within the
scene gets rated". Also: a short cut a shot before a double kill landed, and slow-mo was put on explosions
that had nothing to do with Zeddo.

What it does, for one shot in a 16:9 War Thunder recording (the kill feed must be in the picture, so run it
on the recording or a 16:9 highlight, never on a 9:16 short):

1. Reads the shot frame by frame (6 fps) and the game sound around it:
   - booms: sharp bass hits in the sound (explosions, cannon hits),
   - your kill feed lines: a NEW line with your gold name and a red victim (Clipper 1.4.0 feed_lines, which
     already drops teammates' lines). A victim 'name (vehicle)' >= 110 px wide is a player, shorter is AI,
   - the red kill banner in the top middle ('Target destroyed', 'Aircraft destroyed', 'Double strike!'),
   - menus and dark frames.
2. LOGIC: every boom is tagged
   - "yours"   : one of your player-kill lines or your kill banner shows up from 0.6 s before to
                 CONFIRM_MAX s after it (bomb kills can be credited 6-8 s late),
   - "bot"     : only an AI target line (AAA, Howitzer...) confirms it,
   - "random"  : nothing of yours confirms it (someone else's fight, a teammate's kill, scenery).
   Only "yours" booms may get a speed ramp / time curve. A random boom never does.
3. RATING (0-100+): points for what is in the shot, see RATING below. A shot needs PASS_SCORE and no hard
   fail to be used.
4. CUT PLAN: the shot starts LEAD s before the first boom of yours (to show the cause: aiming, shooting,
   the bomb drop) and never ends before the LAST kill of the chain is confirmed + TAIL s, so a double or
   triple kill is never cut short. If the wait for a late confirmation is long, the dead gap is sped up
   rather than cut.

Usage (needs ffmpeg on PATH or --ffmpeg):
    python shot_logic.py <video> [--start S] [--end S] [--json out.json]
    python shot_logic.py --batch shots.csv            (columns: video,start,end[,label])
"""

import argparse
import csv
import importlib.machinery
import importlib.util
import json
import math
import os
import shutil
import struct
import subprocess
import sys

VERSION = "1.0.0"

FPS = 6                 # frames read per second
CONFIRM_MAX = 9.0       # s after a boom that your kill line / banner may still confirm it (bombs lag)
CONFIRM_EARLY = 0.6     # s: the banner can show a hair before the loudest part of the boom
IMPACT_BEFORE = 0.5     # s: hit lands about this long before your kill line shows (Clipper 1.4.0)
CHAIN_GAP = 4.0         # s: your kill lines this close together are one multi-kill
LEAD = 1.5              # s of cause before the first boom of yours
TAIL = 0.6              # s kept after the last confirmation
DEAD_GAP = 3.0          # s: a wait longer than this between boom and confirmation gets sped up, not cut
BOOM_JUMP = 12.0        # dB: a boom is the bass this much over the 1 s before it
BOOM_MIN = -38.0        # dB: ...and at least this loud
BOOM_SPACING = 0.35     # s between separate booms
DARK_LUMA = 38.0
PASS_SCORE = 60

RATING = {
    "kill_player": 40,      # each of your player kills in the shot (up to 3 count)
    "multi_kill": 25,       # 2+ of your kills in one chain (one bomb, one burst)
    "banner_in_shot": 10,   # the red kill banner shows inside the shot (readable in 9:16 too)
    "cause_shown": 10,      # the shot starts >= 1 s before your first boom
    "fast_confirm": 5,      # confirmed within 1.5 s of the boom (clear cause -> effect)
    "random_boom": -15,     # each random boom that would be on screen (distraction)
    "bot_kill": -60,        # your only kill is on an AI target (rule 3)
    "dark": -40,            # middle of the picture too dark to read on a phone
    "menu": -100,           # menu / hangar frames inside the shot
}
HARD_FAILS = ("no kill of yours", "bot kill only", "menu in shot")


# ---------------------------------------------------------------- detection from the Auto Clipper
def load_clipper(path=None):
    """The Auto Clipper's frame readers (feed_lines, screen_state). Pass the 1.4.0+ beta file, or it looks next
    to this file and in the repo."""
    here = os.path.dirname(os.path.abspath(__file__))
    tries = [path] if path else []
    tries += [os.path.join(here, "foxden_clipper_beta.pyw"),
              os.path.join(here, "..", "clipper", "foxden_clipper_beta.pyw")]
    try:
        import tkinter  # noqa: F401  (the Clipper imports it at the top; only its UI needs it)
    except ImportError:
        import types

        class _Any:
            def __init__(self, *a, **k):
                pass

            def __getattr__(self, name):
                return _Any

        def _stub(name):
            m = types.ModuleType(name)
            m.__getattr__ = lambda attr: _Any
            return m
        sys.modules.setdefault("tkinter", _stub("tkinter"))
        sys.modules.setdefault("tkinter.messagebox", _stub("tkinter.messagebox"))
        sys.modules["tkinter"].messagebox = sys.modules["tkinter.messagebox"]
    try:
        import customtkinter  # noqa: F401
    except ImportError:
        import types
        ctk = types.ModuleType("customtkinter")
        ctk.__getattr__ = lambda attr: type(attr, (), {"__init__": lambda self, *a, **k: None})
        sys.modules["customtkinter"] = ctk
    for p in tries:
        if p and os.path.isfile(p):
            loader = importlib.machinery.SourceFileLoader("foxden_clipper_beta", p)
            spec = importlib.util.spec_from_loader("foxden_clipper_beta", loader)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["foxden_clipper_beta"] = mod
            loader.exec_module(mod)
            if not hasattr(mod, "FEED_SCAN_BOXES"):
                raise RuntimeError("Auto Clipper at %s is older than 1.4.0 (no teammate check)" % p)
            return mod
    raise RuntimeError("foxden_clipper_beta.pyw (1.4.0+) not found; pass --clipper")


def _ffmpeg(path=None):
    p = path or shutil.which("ffmpeg")
    if not p:
        raise RuntimeError("ffmpeg not found")
    return p


def _bmp_header(w, h):
    size = w * h * 3
    return (b"BM" + struct.pack("<IHHI", 54 + size, 0, 0, 54) +
            struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 24, 0, size, 2835, 2835, 0, 0))


def read_frames(ff, src, start, end, fps=FPS):
    """[(t, bmp_bytes)] at fps, 1920x1080, top-down 24-bit BMP (what the Clipper's readers take)."""
    w, h = 1920, 1080
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-ss", "%.3f" % max(0.0, start), "-i", src,
           "-t", "%.3f" % (end - start), "-vf", "fps=%d,scale=%d:%d" % (fps, w, h),
           "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, timeout=600).stdout
    n = w * h * 3
    hdr = _bmp_header(w, h)
    t0 = max(0.0, start)
    return [(t0 + i / float(fps), hdr + raw[i * n:(i + 1) * n]) for i in range(len(raw) // n)]


def bass_series(ff, src, start, end, hop=0.05):
    """[(t, dB)] of the low end (under 150 Hz) every hop s."""
    sr = 2000
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-ss", "%.3f" % max(0.0, start), "-i", src,
           "-t", "%.3f" % (end - start), "-vn", "-ac", "1", "-af", "lowpass=f=150,lowpass=f=150",
           "-ar", str(sr), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, timeout=600).stdout
    n = len(raw) // 2
    smp = struct.unpack("<%dh" % n, raw[:n * 2]) if n else ()
    step = int(sr * hop)
    out = []
    t0 = max(0.0, start)
    for i in range(0, max(0, n - step + 1), step):
        seg = smp[i:i + step]
        rms = math.sqrt(sum(s * s for s in seg) / float(len(seg))) / 32768.0
        out.append((t0 + i / float(sr), 20 * math.log10(max(rms, 1e-6))))
    return out


def find_booms(series, hop=0.05):
    """Times of sharp bass hits: BOOM_JUMP dB over the median of the second before, and BOOM_MIN loud."""
    booms = []
    back = int(1.0 / hop)
    for i in range(back, len(series)):
        t, v = series[i]
        prev = sorted(x[1] for x in series[i - back:i])
        base = prev[len(prev) // 2]
        if v >= BOOM_MIN and v - base >= BOOM_JUMP:
            if booms and t - booms[-1][0] < BOOM_SPACING:
                if v > booms[-1][1]:
                    booms[-1] = (booms[-1][0], v)
                continue
            booms.append((t, v))
    return [b[0] for b in booms]


def frame_luma(bmp, w=1920, h=1080):
    """Mean brightness of the middle third of the picture."""
    off = 54
    vals = []
    for y in range(h // 3, 2 * h // 3, 24):
        row = off + y * w * 3
        for x in range(w // 3, 2 * w // 3, 24):
            i = row + x * 3
            vals.append((bmp[i] + bmp[i + 1] + bmp[i + 2]) / 3.0)
    return sum(vals) / len(vals)


# ---------------------------------------------------------------- events
def frame_events(clip, frames):
    """Per frame: feed lines of yours, banner score, menu, luma."""
    rows = []
    for t, bmp in frames:
        state, banner = clip.screen_state(bmp)
        rows.append({"t": t, "lines": clip.feed_lines(bmp), "banner": banner,
                     "menu": state == "menu", "luma": frame_luma(bmp)})
    return rows


def new_kill_lines(rows):
    """[(t, victim_width, kind)] each time a NEW feed line of yours shows. kind = 'player' or 'ai'.
    Lines are right-aligned and scroll up, so a line is known by its victim's start x and width."""
    seen = {}               # key -> last frame index it was seen
    out = []
    for i, r in enumerate(rows):
        for _y, x0, x1 in r["lines"]:
            key = (round(x0 / 6.0), round((x1 - x0) / 6.0))
            near = [k for k in seen if abs(k[0] - key[0]) <= 1 and abs(k[1] - key[1]) <= 1]
            if near and any(i - seen[k] <= 3 * FPS for k in near):
                for k in near:
                    seen[k] = i
                continue
            # one frame only is a misread; needs the next frame (or the one after) to show it too
            later = rows[i + 1:i + 3]
            if not any(any(abs(a - x0) <= 6 and abs((b - a) - (x1 - x0)) <= 6 for _, a, b in q["lines"])
                       for q in later):
                continue
            seen[key] = i
            width = x1 - x0
            out.append((r["t"], width, "player" if width >= 110 else "ai"))
    return out


def banner_onsets(rows, pct=70.0):
    """Times the red kill banner appears (top middle)."""
    out = []
    on = False
    for r in rows:
        if r["banner"] >= pct and not on:
            out.append(r["t"])
        on = r["banner"] >= pct
    return out


def align_banners(kills, banners, back=2.5):
    """Your kill banner often shows before the feed line does (Dec 14 footage: 1.5 s). A banner up to 'back' s
    before one of your player lines marks the real moment of that kill. Returns (kills with banner times,
    {kill time: feed line time})."""
    used, out, line_t = set(), [], {}
    for t, w, kind in kills:
        te = t
        if kind == "player":
            cand = [b for b in banners if t - back <= b <= t + 0.2 and b not in used]
            if cand:
                te = min(cand)
                used.add(te)
        out.append((te, w, kind))
        line_t[te] = max(line_t.get(te, t), t)
    return out, line_t


def classify_booms(booms, kills, banners):
    """LOGIC: each boom -> {t, tag, confirm, kills}. tag: yours / bot / random.
    A kill line of yours confirms the latest boom before it within CONFIRM_MAX (the boom that caused it).
    A kill of yours with no boom heard before it (quiet hit, loud voice over it) gets a boom of its own at
    IMPACT_BEFORE s before the line. The red banner alone never makes a boom yours: it also shows for
    assists, so only your own kill feed line counts (players only, no assists)."""
    booms = sorted(booms)
    for t, _w, kind in kills:
        if not any(b - CONFIRM_EARLY <= t <= b + CONFIRM_MAX for b in booms):
            booms.append(round(t - IMPACT_BEFORE, 2))     # (t is the banner time when there was one)
    booms.sort()
    res = {b: {"t": b, "tag": "random", "confirm": None, "kills": []} for b in booms}

    def cause_of(t):
        cands = [b for b in booms if b - CONFIRM_EARLY <= t <= b + CONFIRM_MAX]
        if not cands:
            return None
        before = [b for b in cands if b <= t + CONFIRM_EARLY]
        return max(before) if before else min(cands)

    for t, width, kind in kills:
        r = res[cause_of(t)]
        r["kills"].append({"t": t, "kind": kind, "width": width})
        if kind == "player":
            r["tag"] = "yours"
        elif r["tag"] == "random":
            r["tag"] = "bot"
        r["confirm"] = t if r["confirm"] is None else min(r["confirm"], t)
    for t in banners:
        b = cause_of(t)
        if b is not None and res[b]["tag"] == "random":
            res[b]["banner_only"] = True     # banner but no kill line of yours: assist or misread
    return [res[b] for b in booms]


def chains(kills):
    """Your player kills grouped into chains (multi-kills): [[t, ...], ...]."""
    out = []
    for t, _w, kind in kills:
        if kind != "player":
            continue
        if out and t - out[-1][-1] <= CHAIN_GAP:
            out[-1].append(t)
        else:
            out.append([t])
    return out


# ---------------------------------------------------------------- rating + cut plan
def plan_cut(tagged, kills, banners, clip_start, clip_end, line_t=None):
    """Where to cut the shot so the cause and EVERY kill of the best chain are in it, and which booms may get
    a time curve. Returns dict or None when nothing of yours is in the clip."""
    mine = [b for b in tagged if b["tag"] == "yours"]
    if not mine:
        return None
    ch = chains(kills)
    best = max(ch, key=len) if ch else None
    if best:
        causes = [b["t"] for b in mine if any(k["t"] in best for k in b["kills"])]
        first_boom = min(causes) if causes else mine[0]["t"]
        last_confirm = max((line_t or {}).get(t, t) for t in best)
    else:
        first_boom = mine[0]["t"]
        last_confirm = mine[0]["confirm"] or mine[0]["t"]
    # the banner of that chain (e.g. 'Double strike!') can come a moment after the feed line
    later_banners = [t for t in banners if last_confirm - 1.0 <= t <= last_confirm + 2.0]
    if later_banners:
        last_confirm = max(last_confirm, max(later_banners) + 0.5)
    start = max(clip_start, first_boom - LEAD)
    end = min(clip_end, last_confirm + TAIL)
    ramp = [b["t"] for b in mine if start <= b["t"] <= end]
    gaps = []
    for b in mine:
        if b["confirm"] and b["confirm"] - b["t"] > DEAD_GAP:
            gaps.append((round(b["t"] + 0.8, 2), round(b["confirm"] - 0.4, 2)))   # speed this part up
    return {"start": round(start, 2), "end": round(end, 2), "ramp_on": [round(t, 2) for t in ramp],
            "no_ramp_on": [round(b["t"], 2) for b in tagged if b["tag"] != "yours" and start <= b["t"] <= end],
            "speed_up": gaps, "chain_kills": len(best) if best else 0,
            "cut_short": end < last_confirm + TAIL - 0.05}


def rate(tagged, kills, banners, rows, cut):
    """Score + reasons for one shot (inside its planned cut, or the whole clip when there's no cut)."""
    s0 = cut["start"] if cut else rows[0]["t"]
    s1 = cut["end"] if cut else rows[-1]["t"]
    inside = [r for r in rows if s0 <= r["t"] <= s1]
    pk = [k for k in kills if k[2] == "player" and s0 <= k[0] <= s1 + TAIL]
    ak = [k for k in kills if k[2] == "ai" and s0 <= k[0] <= s1 + TAIL]
    score, why, fails = 0, [], []

    def add(key, n=1, note=""):
        nonlocal score
        pts = RATING[key] * n
        score += pts
        why.append("%+d %s%s" % (pts, key.replace("_", " "), (" (" + note + ")") if note else ""))

    if pk:
        add("kill_player", min(3, len(pk)), "%d" % len(pk))
    mc = max((len(c) for c in chains(pk)), default=0)
    if mc >= 2:
        add("multi_kill", 1, "%d in one chain" % mc)
    if any(s0 <= t <= s1 for t in banners):
        add("banner_in_shot")
    mine = [b for b in tagged if b["tag"] == "yours"]
    if cut and mine and mine[0]["t"] - s0 >= 1.0:
        add("cause_shown")
    if any(b["confirm"] is not None and b["confirm"] - b["t"] <= 1.5 for b in mine):
        add("fast_confirm")
    rnd = [b for b in tagged if b["tag"] == "random" and s0 <= b["t"] <= s1]
    if rnd:
        add("random_boom", len(rnd), ", ".join("%.1fs" % b["t"] for b in rnd))
    if ak and not pk:
        add("bot_kill")
        fails.append("bot kill only")
    if inside and sum(r["luma"] for r in inside) / len(inside) < DARK_LUMA:
        add("dark")
    if any(r["menu"] for r in inside):
        add("menu")
        fails.append("menu in shot")
    if not mine:
        fails.append("no kill of yours")
    if cut and cut["cut_short"]:
        fails.append("clip ends before the last kill lands")
    verdict = "PASS" if score >= PASS_SCORE and not fails else "FAIL"
    return {"score": score, "verdict": verdict, "why": why, "fails": fails}


def check(src, start=0.0, end=None, ff=None, clip=None):
    """Full check of one shot. Returns a dict (JSON-friendly)."""
    ff = _ffmpeg(ff)
    clip = clip or load_clipper()
    if end is None:
        out = subprocess.run([ff.replace("ffmpeg", "ffprobe") if "ffmpeg" in os.path.basename(ff) else "ffprobe",
                              "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                             capture_output=True, text=True).stdout.strip()
        end = float(out or 0)
    frames = read_frames(ff, src, start, end)
    rows = frame_events(clip, frames)
    booms = find_booms(bass_series(ff, src, start, end))
    banners = banner_onsets(rows)
    kills, line_t = align_banners(new_kill_lines(rows), banners)
    tagged = classify_booms(booms, kills, banners)
    cut = plan_cut(tagged, kills, banners, start, end, line_t)
    rating = rate(tagged, kills, banners, rows, cut)
    return {"video": src, "start": start, "end": round(end, 2), "version": VERSION,
            "booms": [{"t": round(b["t"], 2), "tag": b["tag"],
                       "confirm": None if b["confirm"] is None else round(b["confirm"], 2),
                       "kills": [k["kind"] for k in b["kills"]]} for b in tagged],
            "kills": [{"t": round(t, 2), "kind": k, "victim_px": w} for t, w, k in kills],
            "banners": [round(t, 2) for t in banners], "cut": cut, **rating}


def summary(r):
    lines = ["%s  [%s %d]" % (os.path.basename(r["video"]), r["verdict"], r["score"])]
    for b in r["booms"]:
        lines.append("  boom %6.2fs  %-6s %s" % (b["t"], b["tag"],
                     ("confirmed %.2fs (%s)" % (b["confirm"], ",".join(b["kills"]) or "banner"))
                     if b["confirm"] is not None else ""))
    if r["cut"]:
        c = r["cut"]
        lines.append("  cut %.2f-%.2f  chain %d  ramp on %s  NO ramp on %s  speed up %s" %
                     (c["start"], c["end"], c["chain_kills"], c["ramp_on"], c["no_ramp_on"], c["speed_up"]))
    lines += ["  " + w for w in r["why"]]
    if r["fails"]:
        lines.append("  FAILS: " + "; ".join(r["fails"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("video", nargs="?")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--batch", help="CSV with video,start,end[,label]")
    ap.add_argument("--json", help="write results here")
    ap.add_argument("--ffmpeg")
    ap.add_argument("--clipper", help="path to foxden_clipper_beta.pyw 1.4.0+")
    a = ap.parse_args(argv)
    clip = load_clipper(a.clipper)
    jobs = []
    if a.batch:
        with open(a.batch, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                jobs.append((row["video"], float(row.get("start") or 0),
                             float(row["end"]) if row.get("end") else None, row.get("label", "")))
    elif a.video:
        jobs.append((a.video, a.start, a.end, ""))
    else:
        ap.error("give a video or --batch")
    results = []
    for v, s, e, label in jobs:
        try:
            r = check(v, s, e, a.ffmpeg, clip)
        except Exception as ex:              # keep going on a bad file
            r = {"video": v, "start": s, "end": e, "verdict": "ERROR", "score": 0, "why": [], "fails": [str(ex)],
                 "booms": [], "cut": None}
        r["label"] = label
        results.append(r)
        print(("[%s] " % label if label else "") + summary(r) if r["verdict"] != "ERROR" else
              "%s ERROR %s" % (v, r["fails"][0]), flush=True)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1)
    return results


if __name__ == "__main__":
    main()

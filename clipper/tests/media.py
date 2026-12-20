"""Builds small fake War Thunder recordings with ffmpeg for the tests.

A recording is a list of segments: ("game" | "menu" | "card", seconds, events), where events are
(offset, "boom" | "kill"). 'game' is a moving picture with a low engine rumble, 'menu' is a still menu
with War Thunder's flat dark panel in the bottom-right corner, 'card' is the 'Destroyed by' card
(moving picture, quiet). Booms are deep bass hits, kills show red award text near the top middle."""
import os
import subprocess

W, H, FPS = 640, 360, 10


GOLD = "0xb7a468"


def _letters(x, width, col, y=706, h=14):
    """A run of 'letters' (12 px blocks with 6 px gaps) in 1920x1080 pixels."""
    return [(xx, y, 12, h, col) for xx in range(x, x + width - 11, 18)]


def _seg(ff, kind, secs, events, dst):
    sx = W / 1920.0
    if kind in ("menu", "spect"):
        v = "color=c=0x0c1018:s={}x{}:r={},drawbox=x={}:y={}:w={}:h={}:c=0x1c1c1c:t=fill".format(
            W, H, FPS, int(1700 * sx), int(1010 * sx), W - int(1700 * sx), H - int(1010 * sx))
        if kind == "spect":      # spectating: the match moves behind the menu bar
            v = ("life=s={}x{}:r={}:ratio=0.4:mold=8:life_color=#c8d0d8:death_color=#304050,"
                 "drawbox=x={}:y={}:w={}:h={}:c=0x1c1c1c:t=fill").format(
                W, H, FPS, int(1700 * sx), int(1010 * sx), W - int(1700 * sx), H - int(1010 * sx))
    else:
        v = "life=s={}x{}:r={}:ratio=0.4:mold=8:life_color=#c8d0d8:death_color=#304050:mold_color=#607080".format(
            W, H, FPS)
    draws = []
    for off, ev in events:
        # kill: 'Target destroyed' line, light red, centred; warn: a centred dark crimson warning (OVERLOAD);
        # strip: a wide light red bar (scoreboard team strip). Only 'kill' is a kill.
        # aikill: the same kill line but no kill feed line (an AI target). kill also adds the feed line:
        # your gold name, then a red enemy player name.
        # Feed text is drawn as letters (12 px blocks, 6 px gaps), like the real battle log: your gold
        # '^FoxDh^ ZeddoDab (vehicle) -> weapon' run is ~220 px; a teammate's line has a blue name, then only the
        # gold arrow + weapon (~90 px), then the red victim.
        boxes = {"kill": [(865, 200, 190, 24, "0xe6505a")] + _letters(1404, 220, GOLD) +
                         [(1650, 706, 200, 14, "0xc05a64")],
                 "aikill": [(865, 200, 190, 24, "0xe6505a")],
                 # a kill whose text is up for only 1 s, between two keyframes (the feed line stays longer)
                 "killshort": [(865, 200, 190, 24, "0xe6505a", 1.0)] + _letters(1404, 220, GOLD) +
                              [(1650, 706, 200, 14, "0xc05a64")],
                 # an AI kill that does get a feed line: your name, then a short red type name ('Light AA')
                 "aifeed": [(865, 200, 190, 24, "0xe6505a")] + _letters(1404, 220, GOLD) +
                           [(1650, 706, 60, 14, "0xc05a64")],
                 # the feed line alone (stays on screen after the kill text is gone)
                 "feedonly": _letters(1404, 220, GOLD) + [(1650, 706, 200, 14, "0xc05a64")],
                 # a teammate's kill: kill text (your assist) and their line, which is not yours
                 "mate": [(865, 200, 190, 24, "0xe6505a")] + _letters(1400, 150, "0x5a6ad8") +
                         _letters(1560, 90, GOLD) + [(1670, 706, 200, 14, "0xc05a64")],
                 # a kill while War Thunder's team score bar (red and blue) runs across the top of the screen
                 "killbar": [(865, 200, 190, 24, "0xe6505a"), (760, 84, 200, 8, "0x3c5ad2"),
                             (960, 84, 200, 8, "0xe6505a")] + _letters(1404, 220, GOLD) +
                            [(1650, 706, 200, 14, "0xc05a64")],
                 "warn": [(880, 140, 160, 22, "0x861830")],
                 "strip": [(700, 260, 520, 16, "0xc05a5a")]}.get(ev, [])
        for box in boxes:
            x, y, bw, bh, col = box[:5]
            on_for = box[5] if len(box) > 5 else 3
            draws.append("drawbox=x={}:y={}:w={}:h={}:c={}:t=fill:enable='between(t,{},{})'".format(
                int(x * sx), int(y * sx), int(bw * sx), max(2, int(bh * sx)), col, off, off + on_for))
    if draws:
        v += "," + ",".join(draws)
    vol = 0.08 if kind in ("game", "spect") else 0.0
    sounds = ["0.9*sin(2*PI*55*t)*between(t,{},{})".format(off, off + 0.4) for off, ev in events if ev == "boom"]
    # yell: you laughing / shouting, a loud voice-band sound for 2 s
    sounds += ["0.5*(sin(2*PI*650*t)+sin(2*PI*1100*t))*between(t,{},{})".format(off, off + 2.0)
               for off, ev in events if ev == "yell"]
    booms = "+".join(sounds) or "0"
    a = "aevalsrc='{}':s=48000:d={}".format(booms, secs)
    noise = "anoisesrc=c=brown:a={}:d={}:r=48000".format(vol, secs)
    cmd = [ff, "-v", "error", "-y", "-f", "lavfi", "-t", str(secs), "-i", v, "-f", "lavfi", "-i", a,
           "-f", "lavfi", "-i", noise, "-filter_complex", "[1:a][2:a]amix=inputs=2:normalize=0[a]",
           "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-g", str(FPS * 2),
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", dst]
    subprocess.run(cmd, check=True)


def make_recording(ff, dst, segments):
    work = dst + ".parts"
    os.makedirs(work, exist_ok=True)
    parts = []
    for k, (kind, secs, events) in enumerate(segments):
        part = os.path.join(work, "%02d.mkv" % k)
        _seg(ff, kind, secs, events, part)
        parts.append(part)
    lst = os.path.join(work, "list.txt")
    with open(lst, "w") as f:
        f.write("".join("file '%s'\n" % os.path.abspath(p) for p in parts))
    subprocess.run([ff, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", dst], check=True)
    return dst


def make_screenshot(ff, dst, kind="game", kill=False, size=(960, 540)):
    """One OBS-style BMP screenshot of a fake War Thunder screen. kill: True / "kill" / "warn" / "strip"."""
    ev = "kill" if kill is True else kill
    src = os.path.join(os.path.dirname(dst), "_shot_src_%s_%s.mkv" % (kind, ev))
    _seg(ff, kind, 2, [(0, ev)] if ev else [], src)
    subprocess.run([ff, "-v", "error", "-y", "-ss", "1", "-i", src, "-frames:v", "1", "-s", "%dx%d" % size,
                    "-pix_fmt", "bgr24", dst], check=True)
    os.remove(src)
    return dst


def read(path):
    with open(path, "rb") as f:
        return f.read()

"""Builds small fake War Thunder recordings with ffmpeg for the tests.

A recording is a list of segments: ("game" | "menu" | "card", seconds, events), where events are
(offset, "boom" | "kill"). 'game' is a moving picture with a low engine rumble, 'menu' is a still menu
with War Thunder's flat dark panel in the bottom-right corner, 'card' is the 'Destroyed by' card
(moving picture, quiet). Booms are deep bass hits, kills show red award text near the top middle."""
import os
import subprocess

W, H, FPS = 640, 360, 10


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
        if ev == "kill":
            draws.append("drawbox=x={}:y={}:w={}:h={}:c=0xe03030:t=fill:enable='between(t,{},{})'".format(
                int(860 * sx), int(250 * sx), int(200 * sx), int(16 * sx), off, off + 3))
    if draws:
        v += "," + ",".join(draws)
    vol = 0.08 if kind in ("game", "spect") else 0.0
    booms = "+".join("0.9*sin(2*PI*55*t)*between(t,{},{})".format(off, off + 0.4)
                     for off, ev in events if ev == "boom") or "0"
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
    """One OBS-style BMP screenshot of a fake War Thunder screen."""
    src = os.path.join(os.path.dirname(dst), "_shot_src_%s_%d.mkv" % (kind, int(kill)))
    _seg(ff, kind, 2, [(0, "kill")] if kill else [], src)
    subprocess.run([ff, "-v", "error", "-y", "-ss", "1", "-i", src, "-frames:v", "1", "-s", "%dx%d" % size,
                    "-pix_fmt", "bgr24", dst], check=True)
    os.remove(src)
    return dst


def read(path):
    with open(path, "rb") as f:
        return f.read()

"""Tests for the FoxDen Launcher (no Windows, no real OBS needed).

    xvfb-run -a python3.12 launcher/tests/test_launcher.py          (add --shots DIR to save screenshots)

Covers: finding the apps, settings borrowed from the Switcher/Clipper, the OBS watcher against a fake OBS
(open, connect, live, ended, OBS closed while live), and the window: OBS opening starts the apps, the
Stream-day button starts the apps and the BetterTok listener (never twice), live numbers from the Clipper's
files, the last recap the Auto Clipper saved, and every Settings section opening when clicked.
The stream recap itself is made and tested in the Auto Clipper (clipper/tests)."""
import importlib.util, json, os, shutil, subprocess, sys, tempfile, time, traceback
from importlib.machinery import SourceFileLoader
import faulthandler
sys.dont_write_bytecode = True
faulthandler.dump_traceback_later(300, exit=True)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "clipper", "tests"))
from fake_obs import FakeOBS   # noqa: E402

SHOTS = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else ""
FAILS = []
TMP = tempfile.mkdtemp(prefix="launcher_test_")
AGENTICS = os.path.join(TMP, "Agentics")
CLIPS = os.path.join(TMP, "FoxDen Clips")


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name, "" if ok else info, flush=True)
    if not ok:
        FAILS.append(name)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


FAKE_APP = '''import socket, sys, time, os
s = socket.socket(); s.bind(("127.0.0.1", {port})); s.listen(1)
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "started.txt"), "w").write(" ".join(sys.argv))
time.sleep(120)
'''
FAKE_LISTENER = '''"""FoxDen BetterTok listener (test stand-in)."""
import json, os, sys, time
d = sys.argv[sys.argv.index("--log-dir") + 1]
f = os.path.join(d, time.strftime("%Y-%m-%d_%H-%M-%S")); os.makedirs(f, exist_ok=True)
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "started.txt"), "w").write(" ".join(sys.argv))
time.sleep(120)
'''


def setup_tree():
    launcher_dir = os.path.join(AGENTICS, "FoxDen Launcher")
    os.makedirs(launcher_dir)
    shutil.copy(os.path.join(ROOT, "launcher", "foxden_launcher.pyw"), launcher_dir)
    # two Switcher copies: the beta one was used last, so it should be picked
    write(os.path.join(AGENTICS, "Stream Assistant App", "switcher.pyw"), FAKE_APP.format(port=47855))
    write(os.path.join(AGENTICS, "Stream Assistant App", "config.json"), json.dumps({"obs": {"host": "localhost"}}))
    os.utime(os.path.join(AGENTICS, "Stream Assistant App", "config.json"), (time.time() - 9000,) * 2)
    write(os.path.join(AGENTICS, "Stream Assistant App Beta", "switcher.pyw"), FAKE_APP.format(port=47855))
    write(os.path.join(AGENTICS, "Stream Assistant App Beta", "config.json"),
          json.dumps({"obs": {"host": "127.0.0.1", "port": 4466}, "settings": {"twitch_name": "zeddobaby"}}))
    write(os.path.join(AGENTICS, "Stream Assistant App Beta", "backups", "v0.2.19.0", "switcher.pyw"), "old")
    write(os.path.join(AGENTICS, "FoxDen Auto Clipper Beta", "foxden_clipper_beta.pyw"), FAKE_APP.format(port=47861))
    write(os.path.join(AGENTICS, "FoxDen Auto Clipper Beta", "auto_clipper_beta_config.json"),
          json.dumps({"obs": {"host": "127.0.0.1", "port": 4466}, "clipper": {"out_dir": CLIPS}}))
    write(os.path.join(AGENTICS, "FoxDen Edit Builder", "foxden_edit_builder.pyw"), "import time\ntime.sleep(60)\n")
    write(os.path.join(AGENTICS, "tradingbot", "listener.py"), "# a different listener\n")
    write(os.path.join(AGENTICS, "BetterTok Listener", "listener.py"), FAKE_LISTENER)
    os.makedirs(CLIPS)
    return launcher_dir


def load(launcher_dir):
    path = os.path.join(launcher_dir, "foxden_launcher.pyw")
    spec = importlib.util.spec_from_loader("launcher", SourceFileLoader("launcher", path))
    m = importlib.util.module_from_spec(spec)
    sys.modules["launcher"] = m
    spec.loader.exec_module(m)
    return m


def unit_tests(L):
    check("clip_reason", L.clip_reason("2026-12-07_21-04-33_war-thunder_kill.mp4") == "kill" and
          L.clip_reason("2026-12-07_21-04-33_war-thunder_chat-clip-by-bob-2.mp4") == "chat clip by bob")
    check("hms / length", L.hms(3725) == "1:02:05" and L.length_text(7500) == "2 h 5 min" and
          L.length_text(600) == "10 min")
    start = time.time() - 600
    with open(os.path.join(CLIPS, "live_moments.jsonl"), "w") as f:
        for d, k in ((-100, "kill"), (30, "kill"), (60, "laughing")):
            f.write(json.dumps({"wall": start + d, "kind": k}) + "\n")
    got = L.read_live_moments(CLIPS, start, time.time())
    check("live moments from the Clipper's file (older ones left out)", [m["kind"] for m in got] == ["kill", "laughing"],
          got)
    os.remove(os.path.join(CLIPS, "live_moments.jsonl"))


def find_tests(L, launcher_dir):
    sw = L.find_app(AGENTICS, ("switcher.pyw",))
    check("finds the Switcher that was used last, never a backup",
          sw == os.path.join(AGENTICS, "Stream Assistant App Beta", "switcher.pyw"), sw)
    cl = L.find_app(AGENTICS, ("foxden_clipper_beta.pyw", "foxden_clipper.pyw"))
    check("finds the Auto Clipper", cl.endswith(os.path.join("FoxDen Auto Clipper Beta", "foxden_clipper_beta.pyw")),
          cl)
    bt = L.find_bettertok(AGENTICS)
    check("finds the BetterTok listener, not another listener.py", bt.endswith(
        os.path.join("BetterTok Listener", "listener.py")), bt)
    cfg = L.load_config()
    check("first run borrows OBS port and clips folder",
          cfg["obs"]["port"] == 4466 and cfg["settings"]["clips_dir"] == CLIPS, cfg)
    check("defaults: Switcher + Clipper with OBS, Edit Builder not",
          cfg["settings"]["with_obs"] == {"switcher": True, "clipper": True, "edit_builder": False})
    L.save_config(cfg)
    check("config saved next to the launcher, no clutter",
          sorted(os.listdir(launcher_dir)) == ["foxden_launcher.pyw", "launcher_config.json"], os.listdir(launcher_dir))
    return cfg


def stream_test(L, cfg):
    """The OBS watcher on its own against a fake OBS."""
    import queue
    fake = FakeOBS(4466, os.path.join(TMP, "x.mkv"), TMP, TMP).start()
    events = queue.Queue()
    is_open = {"v": True}
    w = L.StreamWatch(cfg, events, lambda: "", obs_probe=lambda: is_open["v"], every=0.3).start()
    deadline = time.time() + 10
    while not w.connected and time.time() < deadline:
        time.sleep(0.1)
    check("connects to OBS", w.connected, w.error)
    time.sleep(0.6)
    check("reads replay buffer + scene", w.replay is True and w.scene == "War Thunder", (w.replay, w.scene))

    def wait_for(kind, sec=5):
        end = time.time() + sec
        while time.time() < end:
            try:
                k, v = events.get(timeout=0.2)
            except queue.Empty:
                continue
            if k == kind:
                return (v,)
        return None
    fake.streaming = True
    got = wait_for("live")
    check("sees the stream start", got is not None and w.live and abs(w.live_start - time.time()) < 5)
    fake.streaming = False
    got = wait_for("ended")
    check("sees the stream end", got is not None and not w.live)
    fake.streaming = True
    wait_for("live")
    w.lost("test")
    fake.stop()
    is_open["v"] = False
    got = wait_for("ended")
    check("OBS closed while live counts as the end", got is not None and not w.live)
    w.stop()


def gui_test(L, cfg):
    obs_port = 4467                  # a fresh port: the stream test's fake OBS may still be closing on 4466
    cfg["obs"]["port"] = obs_port
    L.save_config(cfg)
    fake = FakeOBS(obs_port, os.path.join(TMP, "x.mkv"), TMP, TMP).start()
    L.startup_set = lambda on: True
    L.find_obs_exe = lambda cfg: ""
    app = L.LauncherApp(L.load_config(), obs_probe=lambda: True)
    app.watch.every = 0.3

    def pump(seconds, until=None):
        end = time.time() + seconds
        while time.time() < end and not (until and until()):
            app.update()
            time.sleep(0.03)

    def shot(name):
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            app.update()
            subprocess.run(["import", "-window", "root", "-crop", "1060x780+0+0",
                            os.path.join(SHOTS, name + ".png")], check=False)

    try:
        app.geometry("1060x780+0+0")
        pump(3)
        check("window: connected to OBS", app.watch.connected and "OBS connected" in app.status_chip.cget("text"),
              app.status_chip.cget("text"))
        check("window: found the apps", app.paths["switcher"].endswith(os.path.join("Stream Assistant App Beta",
                                                                                    "switcher.pyw"))
              and app.paths["clipper"] and app.bt_path.endswith("listener.py"), (app.paths, app.bt_path))
        check("no Recaps page in the launcher any more", "Recaps" not in app.pages)
        check("OBS opening starts the Switcher and Auto Clipper by itself", L.port_in_use(47855) and
              L.port_in_use(47861))
        check("...but not BetterTok (that's for stream day unless switched on)", app.bt_proc is None)
        for p in app.procs.values():
            p.kill()
            p.wait()
        app.procs.clear()
        app.stream_day_on = False
        pump(1.5)
        row = app.pages["Stream day"].rows["switcher"]
        check("window: shows Switcher not running", row.state and row.state[1] == "Not running", row.state)
        shot("1-stream-day-before")
        app.pages["Stream day"].go_button.invoke()
        pump(3)
        check("Start stream day starts the Switcher", L.port_in_use(47855))
        check("...and the Auto Clipper", L.port_in_use(47861))
        check("...but not the Edit Builder", "edit_builder" not in app.procs)
        started = os.path.join(AGENTICS, "BetterTok Listener", "started.txt")
        pump(3, lambda: os.path.isfile(started))
        check("...and the BetterTok listener, logging to the clips folder", os.path.isfile(started) and
              L.bettertok_log_dir(cfg) in open(started).read(), open(started).read() if os.path.isfile(started) else "")
        procs = [p for p in app.procs.values()] + [app.bt_proc]
        n_before = len([p for p in procs if p])
        app.start_stream_day(quiet=True)
        pump(1)
        check("pressing it again doesn't start second copies", len([p for p in app.procs.values() if p]) + 1 ==
              n_before and app.procs["switcher"] is procs[0])
        pump(2)
        check("everything shows ready", app.all_ready(), (app.watch.connected, app.bettertok_running()))
        check("button says all set", "All set" in app.pages["Stream day"].go_button.cget("text"),
              app.pages["Stream day"].go_button.cget("text"))
        shot("2-stream-day-ready")
        fake.streaming = True
        pump(3, lambda: app.watch.live)
        pump(1)
        check("window shows live", app.watch.live and "LIVE" in app.status_chip.cget("text"))
        start = app.watch.live_start
        with open(os.path.join(CLIPS, "live_moments.jsonl"), "a") as f:
            for d in (1.0, 0.5):
                f.write(json.dumps({"wall": max(start, time.time() - d), "kind": "kill"}) + "\n")
        write(os.path.join(CLIPS, time.strftime("%Y-%m-%d") + " live", "shorts",
                           "2026-12-07_21-04-33_war-thunder_kill.mp4"), "x")
        pump(2)
        tiles = app.pages["Stream day"].tiles
        check("live tiles count kills and clips", tiles["kills"].value.cget("text") == "2" and
              tiles["clips"].value.cget("text") == "1",
              (tiles["kills"].value.cget("text"), tiles["clips"].value.cget("text")))
        shot("3-live")
        fake.streaming = False
        pump(3, lambda: not app.watch.live)
        pump(1)
        check("stream end noticed, stream day off", not app.watch.live and not app.stream_day_on)
        check("says the Auto Clipper makes the recap", "Auto Clipper" in app.flash_label.cget("text"),
              app.flash_label.cget("text"))
        # the Auto Clipper saves its recap; the launcher shows the latest one
        folder = os.path.join(CLIPS, "_recaps", time.strftime("%Y-%m-%d_%H-%M"))
        write(os.path.join(folder, "recap.json"), json.dumps({
            "start": start, "end": time.time(), "seconds": 4000, "title": "Mon Dec 7",
            "kills": {"count": 7}, "clips": [{}, {}, {}], "chat": {"messages": 120}}))
        app.pages["Stream day"].refresh()
        pump(1)
        txt = app.pages["Stream day"].last_text.cget("text")
        check("stream day shows the Clipper's last recap", "Last stream" in txt and "7 player kills" in txt, txt)
        check("...with a button that opens the Auto Clipper",
              app.pages["Stream day"].last_button.cget("text") == "Open in Auto Clipper")
        shot("4-stream-day-after")
        app.show_page("Apps")
        pump(1)
        shot("5-apps")
        app.show_page("Settings")
        pump(1)
        shell = app.pages["Settings"].shell
        for name in ("Folders", "About and updates", "OBS"):
            shell.open(name)
            pump(0.5)
            pane = shell.sections[name]
            outer = getattr(pane, "_parent_frame", pane)
            x, y = outer.winfo_rootx() + outer.winfo_width() // 2, outer.winfo_rooty() + 60
            hit = app.winfo_containing(x, y)
            inside = False
            while hit is not None:
                if hit is outer:
                    inside = True
                    break
                hit = hit.master
            check("Settings section '{}' shows when clicked".format(name), inside)
        shot("6-settings")
    finally:
        for p in list(app.procs.values()) + [app.bt_proc]:
            try:
                p.kill()
            except Exception:
                pass
        try:
            app.quit_app()
        except Exception:
            pass
        fake.stop()


def main():
    subprocess.run(["pkill", "-f", "launcher_test_"], check=False)   # fake apps left from an earlier run
    launcher_dir = setup_tree()
    L = load(launcher_dir)
    try:
        unit_tests(L)
        cfg = find_tests(L, launcher_dir)
        stream_test(L, cfg)
        if os.environ.get("DISPLAY"):
            gui_test(L, L.load_config())
        else:
            print("SKIP window tests (no display: run with xvfb-run)")
    except Exception:
        traceback.print_exc()
        FAILS.append("crashed")
    print("\n{} failed".format(len(FAILS)) if FAILS else "\nALL PASSED")
    shutil.rmtree(TMP, ignore_errors=True)
    os._exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()

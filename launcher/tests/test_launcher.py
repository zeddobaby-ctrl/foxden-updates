"""Tests for the FoxDen Launcher (no Windows, no real OBS needed).

    xvfb-run -a python3.12 launcher/tests/test_launcher.py          (add --shots DIR to save screenshots)

Covers: finding the apps, settings borrowed from the Switcher/Clipper, Twitch chat parsing, BetterTok events
in both formats, kill streaks, chat peaks, the recap (live moments, live clips, scan results, TikTok), a full
stream against a fake OBS + fake Twitch chat + fake BetterTok log, and the window itself: Stream-day button
starting the apps and the listener, the recap popping up after the stream, the scan updating it later."""
import importlib.util, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, traceback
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


class FakeTwitch:
    """Accepts the launcher's anonymous IRC login and sends chat lines on demand."""

    def __init__(self):
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(2)
        self.port = self.srv.getsockname()[1]
        self.conn = None
        self.joined = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        self.conn, _ = self.srv.accept()
        buf = b""
        while b"JOIN #" not in buf:
            buf += self.conn.recv(1024)
        self.joined.set()

    def say(self, user, text):
        line = "@badge-info=;color=#FF0000 :{0}!{0}@{0}.tmi.twitch.tv PRIVMSG #zeddobaby :{1}\r\n".format(user, text)
        self.conn.sendall(line.encode())


def unit_tests(L):
    check("parse_privmsg with tags", L.parse_privmsg(
        "@badge-info=;color=#1E90FF :viewer1!viewer1@viewer1.tmi.twitch.tv PRIVMSG #zeddobaby :W kill LUL")
        == ("viewer1", "W kill LUL"))
    check("parse_privmsg ignores joins", L.parse_privmsg(":tmi.twitch.tv 001 justinfan1 :Welcome") is None)
    check("clip_reason", L.clip_reason("2026-12-07_21-04-33_war-thunder_kill.mp4") == "kill" and
          L.clip_reason("2026-12-07_21-04-33_war-thunder_chat-clip-by-bob-2.mp4") == "chat clip by bob")
    check("kill streaks", L.kill_streaks([10, 20, 30, 100, 300, 310]) == [[10, 20, 30], [100], [300, 310]])
    p = L.peaks({1: 3, 2: 9, 3: 8, 10: 5, 20: 2, 30: 7}, {2: [["a", "hi"]]})
    check("chat peaks: spaced out, sorted by time, small minutes left out",
          [x["minute"] for x in p] == [2, 10, 30] and p[0]["samples"] == [["a", "hi"]], p)
    check("hms / length", L.hms(3725) == "1:02:05" and L.length_text(7500) == "2 h 5 min" and
          L.length_text(600) == "10 min")
    local = [{"event": "gift", "data": {"uniqueId": "fan1", "giftType": 1, "repeatEnd": False, "repeatCount": 3,
                                        "diamondCount": 1, "giftName": "Rose"}},
             {"event": "gift", "data": {"uniqueId": "fan1", "giftType": 1, "repeatEnd": True, "repeatCount": 5,
                                        "diamondCount": 1, "giftName": "Rose"}},
             {"event": "gift", "data": {"uniqueId": "fan2", "giftType": 2, "diamondCount": 99, "giftName": "Fox"}},
             {"event": "follow", "data": {"uniqueId": "newfan"}},
             {"event": "social", "data": {"uniqueId": "newfan2", "displayType": "pm_mt_msg_viewer_follow"}},
             {"event": "chat", "data": {"uniqueId": "fan3", "comment": "lets go"}},
             {"event": "like", "data": {"uniqueId": "fan3", "likeCount": 15}},
             {"event": "roomUser", "data": {"viewerCount": 41}}]
    cloud = [{"type": "gift", "data": {"viewer_username": "c1", "gift_total_value": 10, "gift_name": "GG",
                                       "gift_count": 2}},
             {"type": "follow", "data": {"viewer_username": "c2"}},
             {"type": "join", "data": {"viewer_username": "c3", "current_viewers": 57}},
             {"type": "connected"}]
    logdir = os.path.join(TMP, "bt_unit")
    ev = write(os.path.join(logdir, time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(time.time() - 3600)),
                            "events.jsonl"),
               "\n".join(json.dumps(x) for x in local + cloud) + "\nnot json\n")
    st = L.tiktok_stats([ev])
    check("TikTok stats (both formats, streak gifts counted once)",
          st["diamonds"] == 5 + 99 + 10 and st["followers"] == ["newfan", "newfan2", "c2"] and st["comments"] == 1
          and st["likes"] == 15 and st["peak_viewers"] == 57 and st["top_gifters"][0] == ["fan2", 99], st)
    files = L.tiktok_logs(logdir, time.time() - 600, time.time())
    check("BetterTok log picked by time", files == [ev], files)
    old = L.stamp_of("2026-12-07_20-00-00")
    check("old BetterTok log skipped", L.tiktok_logs(logdir, time.time() + 3600, time.time() + 7200) == [], old)

    t = L.LogTail()
    check("LogTail skips what was there", t.poll(ev) == [])
    with open(ev, "a") as f:
        f.write(json.dumps({"event": "chat", "data": {"uniqueId": "x", "comment": "yo"}}) + "\n")
        f.write('{"event": "chat", "data": {"uniq')   # half a line: not read yet
    got = t.poll(ev)
    check("LogTail reads new full lines only", len(got) == 1 and got[0][0] == "comment", got)

    s = L.LiveSession(1000.0)
    s.add_chat(1000 + 65, "bob", "W")
    s.add_chat(1000 + 70, "nightbot", "follow the socials")
    s.add_chat(1000 + 70, "amy", "!clip")
    s.add_tiktok(1000 + 130, ("viewers", None, {"count": 33}))
    back = L.LiveSession.from_json(json.loads(json.dumps(s.to_json())))
    check("LiveSession counts and saves (bots left out, commands not sampled)",
          back.chat == {1: 2} and back.samples[1] == [["bob", "W"]] and back.chatters == {"bob", "amy"} and
          back.tiktok_viewers == {2: 33}, back.to_json())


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
    check("first run borrows OBS port, Twitch name and clips folder",
          cfg["obs"]["port"] == 4466 and cfg["settings"]["twitch_name"] == "zeddobaby" and
          cfg["settings"]["clips_dir"] == CLIPS, cfg)
    check("defaults: Switcher + Clipper with OBS, Edit Builder not",
          cfg["settings"]["with_obs"] == {"switcher": True, "clipper": True, "edit_builder": False})
    L.save_config(cfg)
    check("config saved next to the launcher, no clutter",
          sorted(os.listdir(launcher_dir)) == ["foxden_launcher.pyw", "launcher_config.json"], os.listdir(launcher_dir))
    return cfg


def stream_test(L, cfg):
    """A whole stream with fake OBS, fake Twitch chat and a fake BetterTok log, no window."""
    import queue
    obs_port = 4466
    fake = FakeOBS(obs_port, os.path.join(TMP, "x.mkv"), TMP, TMP).start()
    tw = FakeTwitch()
    orig = L.ChatListener.__init__

    def init(self, channel, on_message, on_status=None, host="", port=0):
        orig(self, channel, on_message, on_status, host="127.0.0.1", port=tw.port)
    L.ChatListener.__init__ = init
    events = queue.Queue()
    w = L.StreamWatch(cfg, events, lambda: "", obs_probe=lambda: True, every=0.3).start()
    deadline = time.time() + 10
    while not w.connected and time.time() < deadline:
        time.sleep(0.1)
    check("connects to OBS", w.connected, w.error)
    time.sleep(0.6)
    check("reads replay buffer + scene", w.replay is True and w.scene == "War Thunder", (w.replay, w.scene))
    # a BetterTok listener log already running before we go live
    btdir = L.bettertok_log_dir(cfg)
    bt = write(os.path.join(btdir, time.strftime("%Y-%m-%d_%H-%M-%S"), "events.jsonl"),
               json.dumps({"event": "follow", "data": {"uniqueId": "early"}}) + "\n")
    fake.streaming = True
    deadline = time.time() + 5
    while not w.live and time.time() < deadline:
        time.sleep(0.1)
    check("sees the stream start", w.live and w.session is not None)
    check("joins Twitch chat while live", tw.joined.wait(5))
    start = w.session.start
    for i in range(6):
        tw.say("viewer%d" % i, "W kill" if i else "no way LUL")
    with open(bt, "a") as f:
        for i in range(4):
            f.write(json.dumps({"event": "chat", "data": {"uniqueId": "tt%d" % i, "comment": "fox!"}}) + "\n")
        f.write(json.dumps({"event": "roomUser", "data": {"viewerCount": 64}}) + "\n")
        f.write(json.dumps({"event": "gift", "data": {"uniqueId": "big", "giftType": 2, "diamondCount": 30,
                                                      "giftName": "Fox"}}) + "\n")
    # what the Auto Clipper writes while live
    with open(os.path.join(CLIPS, "live_moments.jsonl"), "a") as f:
        f.write(json.dumps({"wall": start - 500, "kind": "kill"}) + "\n")        # before this stream
        for dt_, kind in ((20, "kill"), (28, "kill"), (35, "kill"), (200, "chat hype"), (400, "kill")):
            f.write(json.dumps({"wall": start + dt_, "kind": kind}) + "\n")
    live = os.path.join(CLIPS, time.strftime("%Y-%m-%d") + " live", "shorts")
    for n in ("2026-12-07_21-04-33_war-thunder_kill.mp4", "2026-12-07_21-09-00_war-thunder_chat-hype.mp4"):
        write(os.path.join(live, n), "x")
    old = write(os.path.join(live, "2026-12-01_10-00-00_war-thunder_kill.mp4"), "x")
    os.utime(old, (start - 86400,) * 2)
    time.sleep(1.5)
    check("counts Twitch chat", sum(w.session.chat.values()) == 6, dict(w.session.chat))
    check("reads TikTok chat and viewers live", sum(w.session.tiktok_chat.values()) == 4 and
          max(w.session.tiktok_viewers.values()) == 64, w.session.to_json())
    check("saves the session as it goes", os.path.isfile(L.live_session_path(cfg)))
    fake.streaming = False
    ended = None
    deadline = time.time() + 5
    while ended is None and time.time() < deadline:
        try:
            k, v = events.get(timeout=0.2)
            if k == "ended":
                ended = v
        except queue.Empty:
            pass
    check("sees the stream end", ended is not None and not w.live)
    check("stops listening to chat after", w.chat is None)
    w.stop()
    fake.stop()
    L.ChatListener.__init__ = orig
    ended.end = start + 600          # pretend it was a 10 minute stream so every moment falls inside it
    r = L.build_recap(ended, CLIPS, L.tiktok_logs(btdir, ended.start, ended.end))
    check("recap kills (old ones left out) and best streak",
          r["kills"]["count"] == 4 and r["kills"]["best_streak"] == 3 and r["kills"]["streaks"] == [[20, 3]], r["kills"])
    check("recap other moments", r["moments"] == {"chat hype": 1}, r["moments"])
    check("recap live clips (older day left out)", [c["reason"] for c in r["clips"]] == ["kill", "chat hype"],
          r["clips"])
    check("recap chat peak with samples", r["chat"]["messages"] == 6 and r["chat"]["chatters"] == 6 and
          r["chat"]["peaks"] and r["chat"]["peaks"][0]["count"] == 6 and len(r["chat"]["peaks"][0]["samples"]) == 3,
          r["chat"])
    t = r["tiktok"]
    check("recap TikTok", t and t["followers"] == ["early"] and t["diamonds"] == 30 and t["peak_viewers"] == 64 and
          t["chat_peaks"][0]["count"] == 4, t)
    check("recap waits for the scan", not r["scan"]["done"])
    md = L.recap_markdown(r)
    check("recap text", "Player kills: 4" in md and "3 kills in a row at 0:00:20" in md and "Diamonds: 30" in md,
          md)
    return ended


def write_scan(start_after):
    folder = os.path.join(CLIPS, "2026-12-07-20-00-00")
    path = write(os.path.join(folder, "moments.csv"),
                 "time in recording,kind,score,vertical short,horizontal highlight,long-form segment,clip start,"
                 "clip seconds,peak in clip,target\n"
                 "0:10:00,kill,9,a.mp4,a.mkv,,0:09:56,20,4,player\n"
                 "0:20:00,double kill,12,b.mp4,b.mkv,,0:19:50,30,10,player\n"
                 "0:30:00,kill,5,c.mp4,c.mkv,,0:29:56,20,4,ai or assist\n"
                 "0:00:00 to 0:04:00,kill,20,,,long1.mkv,,,,\n")
    os.utime(path, (start_after + 30,) * 2)
    return folder


def gui_test(L, cfg):
    obs_port = 4467                  # a fresh port: the stream test's fake OBS may still be closing on 4466
    cfg["obs"]["port"] = obs_port
    L.save_config(cfg)
    fake = FakeOBS(obs_port, os.path.join(TMP, "x.mkv"), TMP, TMP).start()
    tw = FakeTwitch()
    orig = L.ChatListener.__init__

    def init(self, channel, on_message, on_status=None, host="", port=0):
        orig(self, channel, on_message, on_status, host="127.0.0.1", port=tw.port)
    L.ChatListener.__init__ = init
    L.startup_set = lambda on: True
    L.find_obs_exe = lambda cfg: ""
    for p in (L.live_session_path(cfg),):
        try:
            os.remove(p)
        except OSError:
            pass
    app = L.LauncherApp(L.load_config(), obs_probe=lambda: True)
    app.watch.every = 0.3

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.update()
            time.sleep(0.03)

    def shot(name):
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            app.update()
            subprocess.run(["import", "-window", "root", "-crop", "1060x780+0+0",
                            os.path.join(SHOTS, name + ".png")], check=False)

    procs = []
    try:
        app.geometry("1060x780+0+0")
        pump(3)
        check("window: connected to OBS", app.watch.connected and "OBS connected" in app.status_chip.cget("text"),
              app.status_chip.cget("text"))
        check("window: found the apps", app.paths["switcher"].endswith(os.path.join("Stream Assistant App Beta",
                                                                                    "switcher.pyw"))
              and app.paths["clipper"] and app.bt_path.endswith("listener.py"), (app.paths, app.bt_path))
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
        pump(2)
        check("window shows live", app.watch.live and "LIVE" in app.status_chip.cget("text"))
        tw.joined.wait(5)
        start = app.watch.session.start
        for i in range(7):
            tw.say("fan%d" % i, "LETS GO" if i % 2 else "W fox")
        with open(os.path.join(CLIPS, "live_moments.jsonl"), "a") as f:
            for d in (1.0, 0.5):
                f.write(json.dumps({"wall": max(start, time.time() - d), "kind": "kill"}) + "\n")
        pump(2)
        check("live tiles count kills", app.pages["Stream day"].tiles["kills"].value.cget("text") == "2",
              app.pages["Stream day"].tiles["kills"].value.cget("text"))
        shot("3-live")
        app.update_idletasks()
        fake.streaming = False
        pump(3)
        check("recap pops up after the stream", app.current_page == "Recaps" and
              app.pages["Recaps"].showing is not None, app.current_page)
        r = app.pages["Recaps"].showing or {}
        check("recap saved to _recaps", r.get("folder") and os.path.isfile(os.path.join(r["folder"], "recap.md")))
        check("recap counts this stream's chat", r.get("chat", {}).get("messages") == 7, r.get("chat"))
        check("waiting for the scan", len(app.pending_scan) == 1)
        shot("4-recap")
        # the Auto Clipper's scan finishes a bit later
        write_scan(r["end"])
        app.check_scans()
        pump(1)
        with open(os.path.join(r["folder"], "recap.json")) as f:
            r2 = json.load(f)
        check("scan result added to the recap", r2["scan"]["done"] and
              r2["scan"]["recordings"][0]["player_kills"] == 2 and r2["scan"]["recordings"][0]["shorts"] == 3,
              r2["scan"])
        check("no longer waiting", app.pending_scan == [])
        app.show_recap(r)
        pump(1)
        shot("5-recap-with-scan")
        app.show_page("Recaps")
        pump(1)
        shot("6-recaps-list")
        app.show_page("Apps")
        pump(1)
        shot("7-apps")
        app.show_page("Settings")
        pump(1)
        shell = app.pages["Settings"].shell
        for name in ("Folders", "About and updates", "OBS and Twitch"):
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
        shot("8-settings")
        app.show_page("Stream day")
        pump(1)
        check("stream day shows last recap", "Last stream" in app.pages["Stream day"].last_text.cget("text"))
        shot("9-stream-day-after")
        # launcher restarted mid-stream: carries on with the same session
        app.watch.stop()
        fake.streaming = True
        w2 = L.StreamWatch(cfg, __import__("queue").Queue(), lambda: "", obs_probe=lambda: True, every=0.3).start()
        t0 = time.time()
        while not w2.live and time.time() - t0 < 5:
            time.sleep(0.1)
        w2.session.add_chat(time.time(), "keep", "me")
        w2.save_session()
        w2.stop()
        w3 = L.StreamWatch(cfg, __import__("queue").Queue(), lambda: "", obs_probe=lambda: True, every=0.3)
        w3.resume_session()
        check("restart mid-stream keeps the chat counted so far", w3.session is not None and
              sum(w3.session.chat.values()) == 1)
        fake.streaming = False
        q = __import__("queue").Queue()
        w3.events = q
        w3.start()
        got = None
        t0 = time.time()
        while got is None and time.time() - t0 < 5:
            try:
                k, v = q.get(timeout=0.2)
                if k == "ended":
                    got = v
            except Exception:
                pass
        check("a stream that ended while the launcher was closed still gets its recap", got is not None)
        w3.stop()
    finally:
        L.ChatListener.__init__ = orig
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

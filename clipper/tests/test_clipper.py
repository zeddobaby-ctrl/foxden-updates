"""Tests for the FoxDen Auto Clipper (beta file).

Run from the repo:   python -m unittest discover -s clipper/tests -v
Needs ffmpeg on PATH, plus customtkinter, obsws-python and websockets (pip). On Linux without a screen,
run it under xvfb-run. The app file is copied to a temp folder first, so its settings never touch yours."""
import csv
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from importlib.machinery import SourceFileLoader

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import media  # noqa: E402

APP_FILE = os.environ.get("CLIPPER_FILE") or os.path.join(HERE, "..", "foxden_clipper_beta.pyw")
TMP = tempfile.mkdtemp(prefix="clipper_tests_")


def load_app():
    dst = os.path.join(TMP, "foxden_clipper_beta.pyw")
    shutil.copy(APP_FILE, dst)
    spec = importlib.util.spec_from_loader("ac", SourceFileLoader("ac", dst))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ac"] = mod
    spec.loader.exec_module(mod)
    mod.clipper = mod
    mod.cred_load = lambda *a, **k: None
    mod.cred_save = lambda *a, **k: None
    mod.messagebox.showinfo = lambda *a, **k: None
    mod.messagebox.showerror = lambda *a, **k: None
    return mod


ac = load_app()
FF = ac.find_ffmpeg()


def probe_wh_dur(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", path],
                         capture_output=True, text=True).stdout
    d = json.loads(out)
    st = d["streams"][0]
    return st["width"], st["height"], float(d["format"]["duration"])


# ------------------------------------------------------------------ pure helpers

class Helpers(unittest.TestCase):
    def test_menu_panel(self):
        self.assertTrue(ac.is_menu_panel(28, 27, 29))
        self.assertFalse(ac.is_menu_panel(28, 10, 60))      # textured: game world
        self.assertFalse(ac.is_menu_panel(120, 118, 121))   # flat but bright: sky, not the panel

    def test_red_text(self):
        self.assertTrue(ac.is_red_text(225, 60, 70))
        self.assertFalse(ac.is_red_text(240, 160, 40))      # orange fire
        self.assertFalse(ac.is_red_text(200, 200, 200))

    def test_clip_start(self):
        self.assertEqual(ac.clip_start({"t": 100.0}, 30, 45), 70.0)
        self.assertEqual(ac.clip_start({"t": 10.0}, 30, 45), 0.0)
        # play ended at 106: the clip must end there, not 15 s after the moment
        self.assertAlmostEqual(ac.clip_start({"t": 100.0, "end": 106.0}, 30, 45), 62.0)

    def test_life_ends_with_menu(self):
        t = [i * 0.5 for i in range(200)]
        menu = [x >= 60 for x in t]
        a = {"t": t, "menu": menu, "bass": [-30] * 200}
        self.assertAlmostEqual(ac.life_ends(a, 45.0), 58.0)   # 2 s before the menu shows
        self.assertIsNone(ac.life_ends(a, 20.0))             # menu is 40 s later: not this fight
        self.assertIsNone(ac.life_ends(a, 62.0))             # already in a menu

    def test_game_slice_avoids_cam(self):
        w, cw = 1920, 608
        x = ac.game_slice_x(w, cw, [0.78, 0.30, 0.22, 0.27])
        self.assertLessEqual(x + cw, int(0.78 * w))
        self.assertEqual(ac.game_slice_x(w, cw, None), (w - cw) // 2)

    def test_clip_gate(self):
        g = ac.ClipGate(cooldown=45, max_per_hour=2)
        self.assertTrue(g.allow(0))
        self.assertFalse(g.allow(10))                        # cooldown
        self.assertTrue(g.allow(10, manual=True))            # manual always goes through
        self.assertFalse(g.allow(100))                       # hourly cap (2 already)
        self.assertTrue(g.allow(3700))

    def test_parse_privmsg(self):
        line = "@badge-info=;color=#FF0000 :zed!zed@zed.tmi.twitch.tv PRIVMSG #zeddobaby :LMAO that was close"
        self.assertEqual(ac.parse_privmsg(line), ("zed", "LMAO that was close"))
        self.assertIsNone(ac.parse_privmsg(":tmi.twitch.tv PING"))

    def test_chat_heat(self):
        h = ac.ChatHeat("Medium")
        for i in range(60):                                  # quiet chat for a while
            h.add(i * 3.0, "u%d" % (i % 5), "hello")
        self.assertIsNone(h.check(180.0))
        for i in range(25):                                  # then everyone laughs at once
            h.add(181.0 + i * 0.2, "v%d" % i, "LMAO KEKW")
        self.assertIsNotNone(h.check(186.0))

    def test_names(self):
        self.assertEqual(ac.mmss(3725), "1:02:05")
        d = tempfile.mkdtemp(dir=TMP)
        open(os.path.join(d, "a.mp4"), "w").close()
        self.assertTrue(ac.unique_path(d, "a.mp4").endswith("a-2.mp4"))

    def test_settings_merge(self):
        s = ac.merged_settings({"layout": "nonsense", "sensitivity": "Huge", "cooldown": 30, "junk": 1})
        self.assertEqual(s["layout"], "Blur fill")
        self.assertEqual(s["sensitivity"], "Medium")
        self.assertEqual(s["cooldown"], 30)
        self.assertNotIn("junk", s)
        self.assertTrue(s["watch_screen"] and s["enabled_kills"])

    def test_config_survives_a_broken_file(self):
        cfg = ac.load_config()
        cfg["clipper"] = {"cooldown": 33}
        ac.save_config(cfg)
        ac.save_config(cfg)                                  # second save leaves a .bak
        with open(ac.CONFIG_PATH, "w") as f:
            f.write("{ broken")
        self.assertEqual(ac.load_config()["clipper"]["cooldown"], 33)

    def test_borrows_switcher_settings_from_a_sibling_folder(self):
        parent = tempfile.mkdtemp(dir=TMP)
        sw = os.path.join(parent, "Stream Assistant App Beta")
        me = os.path.join(parent, "FoxDen Auto Clipper Beta")
        os.makedirs(sw)
        os.makedirs(me)
        open(os.path.join(sw, "switcher.pyw"), "w").close()
        with open(os.path.join(sw, "config.json"), "w") as f:
            json.dump({"obs": {"host": "localhost", "port": 4999}, "settings": {"twitch_name": "zeddobaby"}}, f)
        old = (ac.HERE, ac.CONFIG_PATH, ac.SWITCHER_CONFIG)
        try:
            ac.HERE, ac.CONFIG_PATH = me, os.path.join(me, "auto_clipper_beta_config.json")
            ac.SWITCHER_CONFIG = os.path.join(me, "config.json")
            cfg = ac.load_config()
        finally:
            ac.HERE, ac.CONFIG_PATH, ac.SWITCHER_CONFIG = old
        self.assertEqual(cfg["obs"]["port"], 4999)
        self.assertEqual(cfg["settings"]["twitch_name"], "zeddobaby")

    def test_find_new_recordings(self):
        d = tempfile.mkdtemp(dir=TMP)
        old = time.time() - 600

        def mk(name, size, mtime=old):
            p = os.path.join(d, name)
            with open(p, "wb") as f:
                f.truncate(size)
            os.utime(p, (mtime, mtime))
            return p
        good = mk("2026-12-06 20-00-00.mkv", 5000)
        mk("Replay 2026.mkv", 5000)                         # replay buffer files are not recordings
        mk("tiny.mkv", 10)                                   # too small
        mk("live.mkv", 5000, time.time())                    # still being written
        mk("ancient.mkv", 5000, time.time() - 10 * 86400)    # too old
        found = ac.find_new_recordings([d], set(), min_bytes=1000, quiet_for=120)
        self.assertEqual(found, [good])
        self.assertEqual(ac.find_new_recordings([d], {os.path.normcase(os.path.abspath(good))}, min_bytes=1000), [])

    def test_version_compare(self):
        vt = ac.ClipperSettingsPage.ver_tuple
        self.assertGreater(vt("1.0.10"), vt("1.0.9"))
        self.assertGreater(vt("1.1.0"), vt("1.0.99"))


# ------------------------------------------------------------------------ gallery

class TikTok(unittest.TestCase):
    """TikTok LIVE moments from the FoxDen TikTok hub (a fake hub on a spare port)."""

    def test_moment_rules(self):
        self.assertEqual(ac.tiktok_moment({"type": "gift", "user": "lion_king", "diamonds": 1000}, 500),
                         "tiktok gift by lion_king")
        self.assertIsNone(ac.tiktok_moment({"type": "gift", "user": "rosie", "diamonds": 5}, 500))
        self.assertEqual(ac.tiktok_moment({"type": "follow_wave", "count": 5}, 500), "tiktok follows")
        self.assertIsNone(ac.tiktok_moment({"type": "follow", "user": "a"}, 500))
        self.assertIsNone(ac.tiktok_moment({"type": "chat", "text": "hi"}, 500))

    def test_live_clip_names_rank(self):
        for reason, why in (("tiktok gift by lion_king", "tiktok gift (live)"), ("tiktok follows", "tiktok follows (live)")):
            name = ac.clip_name("War Thunder", reason)
            sc, got = ac.pick_score({"key": "2026-12-18/" + name, "path": os.path.join(TMP, name)})
            self.assertEqual(got, why)
            self.assertGreater(sc, 10)

    def test_hub_client(self):
        import asyncio
        import socket
        import websockets
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        got, states, ready = [], [], threading.Event()

        async def hub(ws, *a):
            await ws.send(json.dumps({"type": "hello", "recent": [{"type": "gift", "diamonds": 9999}]}))
            await ws.send(json.dumps({"type": "stats", "viewers": 3}))
            await ws.send(json.dumps({"type": "gift", "user": "lion_king", "diamonds": 1000}))
            await ws.send(json.dumps({"type": "chat", "user": "fan", "text": "LETS GO"}))
            await asyncio.sleep(1.5)

        def serve():
            async def main():
                try:
                    from websockets.asyncio.server import serve as srv
                except ImportError:
                    srv = websockets.serve
                async with srv(hub, "127.0.0.1", port):
                    ready.set()
                    await asyncio.sleep(4)
            asyncio.run(main())
        threading.Thread(target=serve, daemon=True).start()
        ready.wait(5)
        c = ac.TikTokHubClient("ws://127.0.0.1:%d/" % port, got.append, states.append)
        c.start()
        deadline = time.time() + 5
        while len(got) < 2 and time.time() < deadline:
            time.sleep(0.05)
        c.stop()
        self.assertEqual([e["type"] for e in got], ["gift", "chat"])   # hello and stats are not moments
        self.assertIn("connected", states)

    def test_hub_client_waits_without_hub(self):
        states = []
        c = ac.TikTokHubClient("ws://127.0.0.1:9/", lambda e: None, states.append)
        c.start()
        deadline = time.time() + 5
        while not states and time.time() < deadline:
            time.sleep(0.05)
        c.stop()
        self.assertEqual(states[:1], ["waiting"])

    def test_defaults(self):
        self.assertTrue(ac.CLIPPER_DEFAULTS["tiktok_moments"])
        self.assertEqual(ac.CLIPPER_DEFAULTS["tiktok_gift_min"], 500)
        self.assertEqual(ac.MOMENT_WEIGHT["tiktok gift"], 10.0)


class Gallery(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        self.now = time.time()
        self.deleted = []

    def clip(self, rel, age_days):
        p = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"x" * 100)
        t = self.now - age_days * ac.DAY
        os.utime(p, (t, t))
        return p

    def tidy(self, days_later=0):
        return ac.gallery_tidy(self.root, now=self.now + days_later * ac.DAY,
                               delete=lambda p: (self.deleted.append(p), os.remove(p)))

    def test_delete_and_edit_picks(self):
        a = self.clip("rec1/shorts/a.mp4", 2)
        b = self.clip("rec1/shorts/b.mp4", 1)
        items = {i["path"]: i for i in ac.gallery_items(self.root)}
        ac.gallery_set(self.root, items[a], edit=True, kept=True)
        ac.gallery_set(self.root, items[b], edit=True)
        items = {i["path"]: i for i in ac.gallery_items(self.root)}
        self.assertTrue(items[a]["edit"] and items[b]["edit"])
        picks = sorted([i for i in items.values() if i["edit"]], key=lambda i: i["mtime"])
        path = ac.write_edit_picks(self.root, picks)
        with open(path, encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        self.assertEqual(lines, [a, b])                       # oldest first
        self.assertFalse([i for i in ac.gallery_items(self.root) if "_resolve" in i["path"]])
        old = ac.send_to_recycle_bin
        try:
            ac.send_to_recycle_bin = lambda p: (self.deleted.append(p), os.remove(p))
            ac.gallery_delete(self.root, items[a])
        finally:
            ac.send_to_recycle_bin = old
        self.assertEqual(self.deleted, [a])
        self.assertNotIn("rec1/shorts/a.mp4", ac.gallery_load(self.root)["clips"])

    def test_lifecycle(self):
        new = self.clip("rec1/shorts/new.mp4", 0.5)
        old = self.clip("rec1/shorts/old.mp4", 31)
        kept = self.clip("rec1/shorts/kept.mp4", 200)
        self.clip("_calib/skip.mp4", 400)                     # tool folders are ignored
        open(os.path.join(self.root, "notes.txt"), "w").close()
        ac.gallery_set(self.root, [i for i in ac.gallery_items(self.root) if i["path"] == kept][0], kept=True)
        self.assertEqual(self.tidy(), (1, 0, []))
        self.assertTrue(os.path.exists(new) and os.path.exists(kept) and not os.path.exists(old))
        arch = os.path.join(self.root, "Archive", "rec1", "shorts", "old.mp4")
        self.assertTrue(os.path.exists(arch))
        self.assertEqual(self.tidy(29), (0, 0, []))           # archived 29 days ago: still there
        self.assertTrue(os.path.exists(arch))
        a, d, e = self.tidy(30.1)                             # 30 days in the archive: gone
        self.assertEqual((a, d), (1, 1))                      # ...and the newer clip is now 30 days old
        self.assertEqual(self.deleted, [arch])
        self.assertTrue(os.path.exists(kept))                 # kept clips are never touched
        self.assertTrue(os.path.exists(os.path.join(self.root, "_calib", "skip.mp4")))
        self.tidy(61)
        self.assertFalse(os.path.exists(os.path.join(self.root, "Archive", "rec1")))   # empty folders cleaned

    def test_keep_in_archive_and_restore(self):
        self.clip("live/a.mp4", 40)
        self.tidy()
        it = [i for i in ac.gallery_items(self.root) if i["archived"]][0]
        ac.gallery_set(self.root, it, kept=True)
        self.assertEqual(self.tidy(100)[1], 0)                # kept while archived: never deleted
        it = [i for i in ac.gallery_items(self.root) if i["archived"]][0]
        self.assertTrue(it["kept"])
        dst = ac.gallery_restore(self.root, it)
        self.assertEqual(dst, os.path.join(self.root, "live", "a.mp4"))
        back = [i for i in ac.gallery_items(self.root) if i["path"] == dst][0]
        self.assertFalse(back["archived"])
        self.assertTrue(back["kept"])

    def test_days_left(self):
        it = {"kept": False, "archived": False, "mtime": self.now - 10 * ac.DAY, "archived_at": None}
        self.assertAlmostEqual(ac.days_left(it, self.now), 20, delta=0.01)
        it.update(archived=True, archived_at=self.now - 25 * ac.DAY)
        self.assertAlmostEqual(ac.days_left(it, self.now), 5, delta=0.01)
        it["kept"] = True
        self.assertIsNone(ac.days_left(it, self.now))

    def test_broken_gallery_file(self):
        with open(os.path.join(self.root, ac.GALLERY_FILE), "w") as f:
            f.write("not json")
        self.clip("x.mp4", 1)
        self.assertEqual(len(ac.gallery_items(self.root)), 1)

    def test_thumbnail(self):
        src = media.make_recording(FF, os.path.join(self.root, "t.mkv"), [("game", 6, [])])
        dst = ac.make_thumb(FF, src, os.path.join(self.root, ".thumbs", "t.png"))
        self.assertTrue(dst and os.path.getsize(dst) > 100)


# ----------------------------------------------------------- screen reading (BMP)

class Screens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.mkdtemp(dir=TMP)
        cls.shots = {k: media.read(media.make_screenshot(FF, os.path.join(d, k + ".bmp"), *v))
                     for k, v in {"menu": ("menu", False), "game": ("game", False), "kill": ("game", True),
                                  "card": ("card", False), "warn": ("game", "warn"), "aikill": ("game", "aikill"),
                                  "strip": ("game", "strip")}.items()}

    def test_menu(self):
        self.assertEqual(ac.screen_state(self.shots["menu"])[0], "menu")

    def test_game(self):
        state, pct = ac.screen_state(self.shots["game"])
        self.assertEqual(state, "game")
        self.assertLess(pct, ac.KILL_TEXT_PCT)

    def test_kill(self):
        state, pct = ac.screen_state(self.shots["kill"])
        self.assertEqual(state, "game")
        self.assertGreaterEqual(pct, ac.KILL_TEXT_PCT)

    def test_kill_feed_tells_player_kills(self):
        self.assertTrue(ac.feed_state(self.shots["kill"]))
        for k in ("aikill", "game", "menu", "warn"):
            self.assertFalse(ac.feed_state(self.shots[k]), k)
        self.assertGreaterEqual(ac.screen_state(self.shots["aikill"])[1], ac.KILL_TEXT_PCT)

    def test_feed_lines_frame_check(self):
        d = tempfile.mkdtemp(dir=TMP)
        big = {k: media.read(media.make_screenshot(FF, os.path.join(d, k + ".bmp"), "game", k, size=(1920, 1080)))
               for k in ("kill", "aikill", "aifeed", "feedonly")}
        plain = media.read(media.make_screenshot(FF, os.path.join(d, "plain.bmp"), "game", False, size=(1920, 1080)))
        lines = ac.feed_lines(big["kill"])
        self.assertEqual(len(lines), 1, lines)
        self.assertGreaterEqual(lines[0][2] - lines[0][1], ac.FEED_VICTIM_MIN)
        self.assertTrue(ac.new_player_kill(plain, [big["kill"]]))
        self.assertFalse(ac.new_player_kill(plain, [big["aikill"]]))        # no feed line: AI
        self.assertFalse(ac.new_player_kill(plain, [big["aifeed"]]))        # short victim name: AI
        self.assertFalse(ac.new_player_kill(big["feedonly"], [big["kill"]]))  # the line was already there

    def test_red_warning_and_scoreboard_strip_are_not_kills(self):
        for k in ("warn", "strip"):
            state, pct = ac.screen_state(self.shots[k])
            self.assertEqual(state, "game")
            self.assertLess(pct, ac.KILL_TEXT_PCT, k)

    def test_death_card_is_not_a_menu(self):
        self.assertEqual(ac.screen_state(self.shots["card"])[0], "game")

    def test_small_and_32bit(self):
        d = tempfile.mkdtemp(dir=TMP)
        p = os.path.join(d, "s.bmp")
        subprocess.run([FF, "-v", "error", "-y", "-f", "bmp_pipe", "-i", "pipe:0",
                        "-frames:v", "1", "-s", "480x270", "-pix_fmt", "bgra", p],
                       input=self.shots["menu"], check=True)
        self.assertEqual(ac.screen_state(media.read(p))[0], "menu")

    def test_not_a_bmp(self):
        with self.assertRaises(ValueError):
            ac.read_bmp(b"\x89PNG....")


# --------------------------------------------------------------- 1.4.0: smarter picks

class Smarter(unittest.TestCase):
    """Beta 1.4.0, from Zeddo's Dec 12-17 recordings: a teammate's kill passed as Zeddo's (the gold arrow and
    weapon name in every feed line read as his name), short kill pop-ups between keyframes were missed, the team
    score bar hid kill text, only 8 clips were cut per stream, and dark clips ranked like any other."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(dir=TMP)
        cls.shot = {k: media.read(media.make_screenshot(FF, os.path.join(cls.dir, k + ".bmp"), "game", k,
                                                        size=(1920, 1080)))
                    for k in ("kill", "mate", "killbar")}
        cls.plain = media.read(media.make_screenshot(FF, os.path.join(cls.dir, "plain.bmp"), "game", False,
                                                     size=(1920, 1080)))
        # keyframes every 2 s (media: -g 20 at 10 fps). A 1 s kill text at 12.4 sits between two of them
        cls.rec = media.make_recording(FF, os.path.join(cls.dir, "2026-12-19 20-00-00.mkv"), [
            ("game", 70, [(12.4, "killshort"), (35, "mate"), (52, "killbar")])])

    def test_teammate_kill_is_not_yours(self):
        self.assertEqual(ac.feed_lines(self.shot["mate"]), [])
        self.assertFalse(ac.new_player_kill(self.plain, [self.shot["mate"]]))
        self.assertTrue(ac.new_player_kill(self.plain, [self.shot["kill"]]))

    def test_kill_text_under_the_score_bar(self):
        self.assertGreaterEqual(ac.screen_state(self.shot["killbar"])[1], ac.KILL_TEXT_PCT)
        self.assertTrue(ac.new_player_kill(self.plain, [self.shot["killbar"]]))

    def test_short_kill_text_found_and_only_your_kills_count(self):
        def onsets(a):
            k = a["kill"]
            return [a["t"][i] for i in range(len(k)) if k[i] >= ac.KILL_TEXT_PCT and
                    (i == 0 or k[i - 1] < ac.KILL_TEXT_PCT)]
        quick = ac.combat_analysis(FF, self.rec, dense=False)
        self.assertFalse(any(11.5 <= x <= 14 for x in onsets(quick)), onsets(quick))   # the old way missed it
        a = ac.combat_analysis(FF, self.rec)
        on = onsets(a)
        for want in (12.4, 35, 52):
            self.assertTrue(any(abs(x - want) <= 1.0 for x in on), (want, on))
        ac.verify_kills(FF, self.rec, a)
        mine = [a["t"][i] for i in range(len(a["t"])) if a["feed"][i] and (i == 0 or not a["feed"][i - 1])]
        self.assertEqual(len(mine), 2, mine)
        self.assertTrue(abs(mine[0] - 12.4) <= 1.0 and abs(mine[1] - 52) <= 1.0, mine)

    def _kills_at(self, secs, n=1200):
        t = [i * 0.5 for i in range(n)]
        kill = [100.0 if any(k <= x < k + 2 for k in secs) else 0.0 for x in t]
        return {"t": t, "bass": [-30.0] * n, "voice": [-50.0] * n, "motion": [20.0] * n, "has_motion": True,
                "menu": [False] * n, "kill": kill, "feed": [k > 0 for k in kill], "feed_checked": True,
                "kill_mine": [int(k / 0.5) for k in secs]}

    def test_double_kill_counts_both_kills(self):
        a = self._kills_at((100, 103.5, 200))
        a["kill_mine"] = [int(100 / 0.5), int(103.5 / 0.5)]           # the kill at 200 was a teammate's
        m, _ = ac.score_combat(a, count=8)
        kills = [x for x in m if x["target"] == "player"]
        self.assertEqual([x["kind"] for x in kills], ["double kill"], m)
        self.assertFalse(any(195 <= x["t"] <= 205 and x["target"] == "player" for x in m), m)

    def test_every_player_kill_gets_a_clip_with_the_peak_on_the_kill(self):
        secs = (60, 150, 240, 330, 420, 510)
        m, _ = ac.score_combat(self._kills_at(secs), count=2)
        kills = [x for x in m if x["target"] == "player"]
        self.assertEqual(len(kills), len(secs), m)
        for x, k in zip(kills, secs):
            self.assertAlmostEqual(x["t"], k - ac.IMPACT_BEFORE_TEXT, delta=0.01)

    def test_mix_keeps_every_kill(self):
        combat = [{"t": 100.0 * i, "score": 80, "kind": "kill", "target": "player"} for i in range(1, 11)]
        combat.append({"t": 1150.0, "score": 60, "kind": "big fight", "target": ""})
        reactions = [{"t": 20.0, "score": 30, "kind": "reaction", "window": (8, 26)}]
        out = ac.mix_moments(combat, reactions, 3)
        self.assertEqual(len([m for m in out if m.get("target") == "player"]), 10)
        self.assertIn(20.0, [m["t"] for m in out])                          # a reaction still gets its slot
        self.assertNotIn(1150.0, [m["t"] for m in out])

    def test_dark_clips_rank_lower(self):
        def shot(colour):
            p = os.path.join(self.dir, colour + ".bmp")
            subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=%s:s=640x360" % colour,
                            "-frames:v", "1", "-pix_fmt", "bgr24", p], check=True)
            return media.read(p)
        self.assertLess(ac.frame_luma(shot("0x101418")), ac.DARK_LUMA)
        self.assertGreater(ac.frame_luma(shot("0x707a80")), ac.DARK_LUMA)
        root = tempfile.mkdtemp(dir=TMP)
        rec = os.path.join(root, "rec")
        os.makedirs(os.path.join(rec, "shorts"))
        ac.write_moments_csv(os.path.join(rec, "moments.csv"), [
            {"time": "1:00", "kind": "kill", "score": 90, "target": "player", "signals": "", "short": "a.mp4"},
            {"time": "2:00", "kind": "kill", "score": 90, "target": "player", "signals": "dark", "short": "b.mp4"}])
        items = [{"key": "rec/shorts/" + n, "path": os.path.join(rec, "shorts", n)} for n in ("a.mp4", "b.mp4")]
        lit, dark = (ac.pick_score(it)[0] for it in items)
        self.assertLess(dark, lit - 40)


# --------------------------------------------------------------- recording scan

#  0- 40  hangar (menu, quiet), you laugh out loud at 20 (a reaction worth a clip, no kill)
# 40-140  match: a loud talking bit at 60, 3 booms at 70, a red warning at 85 and a wide red strip at 90
#         (neither is a kill), a kill at 100 (red text, no booms: AI target)
# 140-170 match: big fight at 150-153 ...
# 170-176 ... ending in the 'Destroyed by' card
# 176-206 respawn map (menu)
# 206-246 match again, an AI kill at 221 (kill text, no kill feed line): not a highlight
# 246-286 spectating after the last life: menu panel, game sound, moving picture
SEGMENTS = [
    ("menu", 40, [(20, "yell")]),
    ("game", 100, [(30, "boom"), (31.5, "boom"), (33, "boom"), (45, "warn"), (50, "strip"), (60, "kill")]),
    ("game", 30, [(18, "boom"), (19, "boom"), (20, "boom"), (21, "boom"), (22, "boom")]),
    ("card", 6, []),
    ("menu", 30, []),
    ("game", 40, [(15, "aikill"), (30, "aifeed")]),
    ("spect", 40, [(10, "boom"), (11, "boom"), (12, "boom"), (13, "boom")]),
]


class Scan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(dir=TMP)
        cls.rec = media.make_recording(FF, os.path.join(cls.dir, "2026-12-06 20-00-00.mkv"), SEGMENTS)
        t0 = time.time()
        cls.a = ac.combat_analysis(FF, cls.rec)
        cls.analysis_secs = time.time() - t0

    def at(self, key, sec):
        t = self.a["t"]
        i = min(range(len(t)), key=lambda k: abs(t[k] - sec))
        return self.a[key][i]

    def test_analysis_is_fast(self):
        self.assertLess(self.analysis_secs, 60)

    def test_menus_found(self):
        for sec in (10, 30, 185, 200, 255, 280):
            self.assertTrue(self.at("menu", sec), sec)
        for sec in (50, 120, 160, 173, 220):
            self.assertFalse(self.at("menu", sec), sec)

    def test_kill_text_found(self):
        self.assertGreaterEqual(self.at("kill", 101), ac.KILL_TEXT_PCT)
        self.assertLess(self.at("kill", 120), ac.KILL_TEXT_PCT)
        self.assertTrue(self.at("feed", 101))                          # with its kill feed line
        self.assertFalse(self.at("feed", 222))                         # the AI kill has none
        self.assertFalse(self.at("feed", 120))
        self.assertLess(self.at("kill", 86.5), ac.KILL_TEXT_PCT)     # dark red warning
        self.assertLess(self.at("kill", 91.5), ac.KILL_TEXT_PCT)     # wide strip

    def test_clip_windows_fit_the_fight(self):
        moments, _ = ac.score_combat(self.a, count=8)
        dur = self.a["t"][-1]
        for m in moments:
            start, stop = ac.action_window(self.a, m["t"], m.get("end"), 15, 45, duration=dur)
            self.assertGreaterEqual(stop - start, 15 - 0.01, m)
            self.assertLessEqual(stop - start, 45 + 0.01, m)
            self.assertLessEqual(start, m["t"])
            self.assertGreater(stop, m["t"])
            # never opens on the hangar / respawn map
            self.assertFalse(any(self.at("menu", x) for x in (start + 1.5, start + 3)), (m, start))
        fight = [m for m in moments if 105 <= m["t"] <= 115]
        if fight:   # the 3-boom fight at 70-73 is short: build-up first, ends a few s after the last boom
            start, stop = ac.action_window(self.a, fight[0]["t"], None, 15, 45, duration=dur)
            self.assertTrue(start <= 106 and stop <= 125, (start, stop))
        last = [m for m in moments if 150 <= m["t"] <= 165][0]
        start, stop = ac.action_window(self.a, last["t"], last.get("end"), 15, 45, duration=dur)
        self.assertTrue(170 <= stop <= 177, stop)      # ends on the death card
        self.assertLessEqual(start, 158)                # shows the fight (booms from 158)

    def test_window_is_clamped(self):
        t = [i * 0.5 for i in range(600)]
        n = len(t)
        a = {"t": t, "boom": [1 if 60 <= x <= 160 and x % 6 == 0 else 0 for x in t], "kill_on": [0] * n,
             "menu": [x < 50 for x in t]}
        start, stop = ac.action_window(a, 150.0, None, 15, 45, duration=300)
        self.assertTrue(40 <= stop - start <= 45.01, (start, stop))   # looks back at most 30 s for the start
        start, stop = ac.action_window(a, 150.0, None, 15, 30, duration=300)
        self.assertAlmostEqual(stop - start, 30, delta=0.01)
        self.assertTrue(start < 150 and stop >= 159, (start, stop))   # run-up trimmed, the end of the fight kept
        a["boom"] = [0] * n
        start, stop = ac.action_window(a, 52.0, None, 15, 45, duration=300)
        self.assertGreaterEqual(start, 50.0)           # not on the menu before
        self.assertAlmostEqual(stop - start, 15, delta=0.01)

    def test_verify_kills_frame_by_frame(self):
        import copy
        a = copy.deepcopy(self.a)
        ac.verify_kills(FF, self.rec, a)
        self.assertTrue(a.get("feed_checked"))
        on = [a["t"][i] for i in range(len(a["t"])) if a["feed"][i]]
        self.assertTrue(on and all(99 <= x <= 105 for x in on), on)   # only the player kill at 100
        moments, _ = ac.score_combat(a, count=8)
        self.assertEqual([m["target"] for m in moments if 95 <= m["t"] <= 104], ["player"])
        self.assertFalse(any(215 <= m["t"] <= 245 and "kill" in m["kind"] for m in moments))

    def test_picks(self):
        moments, in_game = ac.score_combat(self.a, count=8)
        kinds = {round(m["t"]): m["kind"] for m in moments}
        times = [m["t"] for m in moments]
        # the kill (AI target, no explosion sound) is found
        self.assertTrue(any(95 <= t <= 104 and m["kind"] == "kill" for t, m in zip(times, moments)), kinds)
        # the fight that ended in a death is a last stand that ends on the card, before the respawn map
        last = [m for m in moments if 150 <= m["t"] <= 165]
        self.assertEqual(len(last), 1, kinds)
        self.assertEqual(last[0]["kind"], "last stand")
        end = ac.clip_start(last[0], 30, 45) + 45
        self.assertTrue(170 <= end <= 177, end)
        self.assertEqual([m for m in moments if 95 <= m["t"] <= 104][0]["target"], "player")
        self.assertFalse(any(215 <= m["t"] <= 245 and "kill" in m["kind"] for m in moments), kinds)
        # nothing from the hangar, the respawn map or spectating
        self.assertFalse(any(t < 40 or 176 <= t <= 206 or t >= 246 for t in times), kinds)

    def test_reactions_found_anywhere(self):
        r = ac.score_reactions(self.a, count=3)
        self.assertTrue(any(18 <= m["t"] <= 24 and m["kind"] in ("reaction", "big reaction", "laughing") for m in r), r)
        self.assertFalse(any(148 <= m["t"] <= 156 for m in r), r)      # the explosions are not reactions
        m = [x for x in r if 18 <= x["t"] <= 24][0]
        self.assertLessEqual(m["window"][0], m["t"] - 10)                # shows the setup

    def test_mix_keeps_kills_and_adds_reactions(self):
        combat = [{"t": 100.0, "score": 80, "kind": "kill", "target": "player"},
                  {"t": 200.0, "score": 60, "kind": "big fight", "target": ""},
                  {"t": 300.0, "score": 55, "kind": "big fight", "target": ""}]
        reactions = [{"t": 20.0, "score": 30, "kind": "reaction", "window": (8, 26)}]
        out = ac.mix_moments(combat, reactions, 3)
        self.assertEqual([m["t"] for m in out], [20.0, 100.0, 200.0])

    def test_kill_streak(self):
        t = [i * 0.5 for i in range(400)]
        kill = [100.0 if any(k <= x < k + 2 for k in (100, 106, 111)) else 0.0 for x in t]
        a = {"t": t, "bass": [-30.0] * 400, "voice": [-50.0] * 400, "motion": [20.0] * 400, "has_motion": True,
             "menu": [False] * 400, "kill": kill, "feed": [k > 0 for k in kill]}
        m, _ = ac.score_combat(a)
        self.assertEqual(len(m), 1)
        self.assertEqual(m[0]["kind"], "triple kill")
        self.assertTrue(98 <= m[0]["t"] <= 113)

    def test_old_feed_line_does_not_make_an_ai_kill_a_player_kill(self):
        t = [i * 0.5 for i in range(400)]
        kill = [100.0 if 130 <= x < 133 else 0.0 for x in t]          # AI kill text at 130
        feed = [60 <= x < 140 for x in t]                               # a player kill line from long before
        a = {"t": t, "bass": [-30.0] * 400, "voice": [-50.0] * 400, "motion": [20.0] * 400, "has_motion": True,
             "menu": [False] * 400, "kill": kill, "feed": feed}
        m, _ = ac.score_combat(a)
        self.assertFalse(any("kill" in x["kind"] for x in m), m)

    def test_live_moments_count(self):
        quiet = ac.score_combat(self.a, count=8)[0]
        self.assertFalse(any(210 <= m["t"] <= 240 for m in quiet))
        moments, _ = ac.score_combat(self.a, live=[(225.0, "manual")], count=8)
        self.assertTrue(any(210 <= m["t"] <= 228 for m in moments))

    def test_scan_recording_end_to_end(self):
        s = ac.merged_settings({})
        out = os.path.join(self.dir, "out")
        made = []
        res = ac.scan_recording(FF, self.rec, s, out, on_clip=lambda k, t, p: made.append(p))
        self.assertIsNotNone(res)
        shorts, longs, folder = res
        self.assertGreaterEqual(shorts, 2)
        self.assertEqual(len(made), shorts)
        for p in made:
            w, h, dur = probe_wh_dur(p)
            self.assertEqual((w, h), (1080, 1920))
            self.assertTrue(14 <= dur <= 46.5, dur)    # fitted to the fight
        # the first frame fades up from black
        first = subprocess.run([FF, "-v", "error", "-i", made[0], "-frames:v", "1", "-vf", "scale=8:8,format=gray",
                                "-f", "rawvideo", "-"], capture_output=True).stdout
        self.assertLess(sum(first) / max(1, len(first)), 20)
        hl = os.listdir(os.path.join(folder, "highlights"))
        self.assertEqual(len(hl), shorts)
        with open(os.path.join(folder, "moments.csv"), newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), shorts + longs)
        self.assertFalse([n for n in os.listdir(os.path.join(folder, "shorts")) if ".part" in n])

    def test_scan_can_be_stopped(self):
        stop = threading.Event()
        stop.set()
        self.assertIsNone(ac.scan_recording(FF, self.rec, ac.merged_settings({}), os.path.join(self.dir, "x"),
                                            stop=stop))

    def test_audio_only_file_does_not_crash(self):
        p = os.path.join(self.dir, "audio_only.mkv")
        subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=30", p], check=True)
        with self.assertRaises(Exception):
            ac.scan_recording(FF, p, ac.merged_settings({}), os.path.join(self.dir, "y"))

    def test_broken_file_reports_an_error(self):
        p = os.path.join(self.dir, "broken.mkv")
        with open(p, "wb") as f:
            f.write(os.urandom(200000))
        with self.assertRaises(Exception):
            ac.scan_recording(FF, p, ac.merged_settings({}), os.path.join(self.dir, "z"))


# ------------------------------------------------------------- live, with fake OBS

class Rules(unittest.TestCase):
    """The extra moment rules (1.2.4): why a moment matters, not only that it was loud."""

    def base(self, n=600):
        t = [i * 0.5 for i in range(n)]
        return {"t": t, "bass": [-35.0] * n, "voice": [-40.0] * n, "motion": [20.0] * n, "has_motion": True,
                "menu": [False] * n, "kill": [0.0] * n, "feed": [False] * n}

    def boom(self, a, sec):
        i = int(sec * 2)
        a["bass"][i - 2] = -40.0
        a["bass"][i] = -12.0

    def yell(self, a, sec, db=-14.0, length=2.0):
        for k in range(int(sec * 2), int((sec + length) * 2)):
            a["voice"][k] = db

    def test_hype_kill_beats_a_quiet_kill(self):
        a = self.base()
        for x, (k0, yell) in enumerate(((100, True), (200, False))):
            for i in range(k0 * 2, k0 * 2 + 4):
                a["kill"][i] = 100.0
                a["feed"][i] = True
            if yell:
                self.yell(a, k0 + 1)
        m, _ = ac.score_combat(a)
        hype = [x for x in m if 95 <= x["t"] <= 105][0]
        quiet = [x for x in m if 195 <= x["t"] <= 205][0]
        self.assertIn("hype kill", hype["signals"])
        self.assertNotIn("hype kill", quiet["signals"])
        self.assertGreater(hype["score"], quiet["score"])

    def test_close_call_and_long_fight(self):
        a = self.base()
        for sec in (100, 103, 106, 109, 112, 115, 118):
            self.boom(a, sec)
        self.yell(a, 108)
        m, _ = ac.score_combat(a)
        fight = [x for x in m if 95 <= x["t"] <= 120]
        self.assertTrue(fight, m)
        self.assertEqual(fight[0]["kind"], "close call", fight)
        self.assertIn("long fight", fight[0]["signals"])

    def test_no_close_call_when_you_die(self):
        a = self.base()
        for sec in (100, 103, 106):
            self.boom(a, sec)
        self.yell(a, 104)
        for i in range(115 * 2, 140 * 2):
            a["menu"][i] = True
        m, _ = ac.score_combat(a)
        self.assertFalse(any(x["kind"] == "close call" for x in m), m)

    def test_ambush_after_calm(self):
        a = self.base()
        self.boom(a, 150)
        self.boom(a, 151.5)
        boom = [1 if i in (300, 303) else 0 for i in range(len(a["t"]))]
        rules = ac.moment_rules(a, boom, [True] * len(a["t"]), a["menu"], [], 0.5)
        self.assertIn("ambush", rules(303)[1])
        self.assertNotIn("ambush", rules(200)[1])
        # a fight that was already going is not an ambush
        boom[290] = 1
        rules = ac.moment_rules(a, boom, [True] * len(a["t"]), a["menu"], [], 0.5)
        self.assertNotIn("ambush", rules(303)[1])

    def test_comeback_kill_after_a_death(self):
        a = self.base()
        for i in range(60 * 2, 80 * 2):
            a["menu"][i] = True
        for i in range(150 * 2, 150 * 2 + 4):
            a["kill"][i] = 100.0
            a["feed"][i] = True
        m, _ = ac.score_combat(a)
        k = [x for x in m if 145 <= x["t"] <= 155]
        self.assertTrue(k and "comeback kill" in k[0]["signals"], m)

    def test_laughing_and_big_reactions(self):
        a = self.base()
        for sec in (50, 51.5, 53, 54.5):            # laughing: short bursts close together
            self.yell(a, sec, -22.0, 0.5)
        self.yell(a, 200, -12.0, 2.0)                # one huge yell
        r = ac.score_reactions(a, count=3)
        kinds = {round(x["t"]): x["kind"] for x in r}
        self.assertTrue(any(48 <= x["t"] <= 57 and x["kind"] == "laughing" for x in r), kinds)
        self.assertTrue(any(198 <= x["t"] <= 203 and x["kind"] == "big reaction" for x in r), kinds)

    def test_moments_csv_has_signals_last(self):
        p = os.path.join(TMP, "m.csv")
        ac.write_moments_csv(p, [{"time": "1:00", "kind": "kill", "target": "player",
                                  "signals": "hype kill; long fight"}])
        with open(p, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0][-2:], ["target", "signals"])
        self.assertEqual(rows[1][-1], "hype kill; long fight")


class GalleryFast(unittest.TestCase):
    """Opening the Gallery must not freeze the app, even with hundreds of clips."""

    def test_folders_and_views(self):
        mk = lambda key, m, arch=False, kept=False: {"key": key, "mtime": m, "archived": arch, "kept": kept,
                                                      "path": key, "rel": key}
        items = [mk("2026-12-07 morning VOD/rec/shorts/a.mp4", 300), mk("2026-12-06 live/shorts/b.mp4", 200),
                 mk("rescan 1.0.4/x/shorts/c.mp4", 100, kept=True), mk("loose.mp4", 50),
                 mk("old/shorts/d.mp4", 400, arch=True)]
        self.assertEqual(ac.gallery_folders(items), ["2026-12-07 morning VOD", "2026-12-06 live", "rescan 1.0.4",
                                                     ac.TOP_FOLDER])
        self.assertEqual([i["mtime"] for i in ac.gallery_view(items, "Clips", "2026-12-07 morning VOD")], [300])
        self.assertEqual(len(ac.gallery_view(items, "Clips")), 4)
        self.assertEqual(len(ac.gallery_view(items, "Kept")), 1)
        self.assertEqual(len(ac.gallery_view(items, "Archive")), 1)
        self.assertEqual(len(ac.gallery_view(items, "Clips", ac.TOP_FOLDER)), 1)

    def test_open_gallery_with_many_clips_stays_responsive(self):
        root = tempfile.mkdtemp(dir=TMP)
        for f in range(6):
            d = os.path.join(root, "folder %d" % f, "shorts")
            os.makedirs(d)
            for k in range(60):
                with open(os.path.join(d, "clip_%02d.mp4" % k), "wb") as fh:
                    fh.write(b"x")
        cfg = ac.load_config()
        cfg["clipper"] = {"out_dir": root, "auto_scan": False, "auto_record": False, "enabled_chat": False}
        app = ac.ClipperApp(cfg)
        errors = []
        app.report_callback_exception = lambda *e: errors.append(e)
        g = app.pages["Gallery"]
        g.app.pages["Auto Clipper"].ffmpeg = lambda: ""      # no thumbnails needed here
        app.update()
        t0 = time.time()
        app.show_page("Gallery")
        app.update()
        opened = time.time() - t0
        deadline = time.time() + 20
        while time.time() < deadline and (g.loading or len(g.rows) < min(g.SHOW, len(g.items)) or not g.items):
            app.update()
            time.sleep(0.01)
        self.assertLess(opened, 0.5, "opening the page should return at once")
        self.assertEqual(len(g.all_items), 360)
        self.assertEqual(len(g.rows), g.SHOW)
        # one folder only
        g.show_folder("folder 2")
        for _ in range(200):
            app.update()
            time.sleep(0.005)
        self.assertEqual(len(g.items), 60)
        self.assertTrue(all(i["key"].startswith("folder 2/") for i in g.items))
        # Keep changes only its own row
        first = g.items[0]
        others = [g.rows[i["path"]] for i in g.items[1:4]]
        g.toggle_keep(first)
        app.update()
        self.assertTrue(first["kept"])
        self.assertTrue(all(r.winfo_exists() for r in others))
        self.assertTrue(ac.gallery_load(root)["clips"][first["key"]]["kept"])
        # opening the page again right away reuses the list (no new read)
        g.loaded_at_before = g.loaded_at
        app.show_page("Auto Clipper")
        app.show_page("Gallery")
        app.update()
        self.assertFalse(g.loading)
        self.assertEqual(g.loaded_at, g.loaded_at_before)
        app.destroy()
        self.assertFalse(errors, errors)


class TopPicks(unittest.TestCase):
    """The Gallery's Top picks: a short ranked list, your kills first, no bot kills or assists."""

    def test_ranking(self):
        root = tempfile.mkdtemp(dir=TMP)
        rec = os.path.join(root, "rescan", "rec1")
        for sub in ("shorts", "highlights", "long"):
            os.makedirs(os.path.join(rec, sub))
        rows = [{"time": "1:00", "kind": "kill", "score": 90, "target": "player", "signals": "hype kill",
                 "short": "kill_a.mp4", "highlight": "kill_a.mkv"},
                {"time": "2:00", "kind": "kill", "score": 120, "target": "ai or assist", "short": "kill_b.mp4"},
                {"time": "3:00", "kind": "big fight", "score": 70, "target": "", "short": "fight_c.mp4"},
                {"time": "4:00", "kind": "double kill", "score": 110, "target": "player", "short": "dk_d.mp4"},
                {"time": "5:00 to 9:00", "kind": "kill", "score": 200, "long": "01_long.mkv"}]
        ac.write_moments_csv(os.path.join(rec, "moments.csv"), rows)
        files = ["shorts/kill_a.mp4", "highlights/kill_a.mkv", "shorts/kill_b.mp4", "shorts/fight_c.mp4",
                 "shorts/dk_d.mp4", "long/01_long.mkv"]
        for f in files:
            with open(os.path.join(rec, *f.split("/")), "wb") as fh:
                fh.write(b"x")
        live = os.path.join(root, "2026-12-10 live", "shorts")
        os.makedirs(live)
        for n in ("2026-12-10_20-00-00_war-thunder_kill.mp4", "2026-12-10_20-05-00_war-thunder_loud-moment.mp4"):
            with open(os.path.join(live, n), "wb") as fh:
                fh.write(b"x")
        items = ac.gallery_rank(ac.gallery_items(root))
        top = ac.gallery_view(items, "Top picks")
        names = [os.path.basename(i["key"]) for i in top]
        self.assertEqual(names[:2], ["dk_d.mp4", "kill_a.mp4"])          # your kills first, the streak on top
        self.assertNotIn("kill_b.mp4", names)                             # bot kill / assist left out
        self.assertNotIn("kill_a.mkv", names)                             # no horizontal duplicate
        self.assertNotIn("01_long.mkv", names)                            # no long-form pieces
        self.assertIn("2026-12-10_20-00-00_war-thunder_kill.mp4", names)  # live clips are ranked too
        self.assertEqual(names[-1], "2026-12-10_20-05-00_war-thunder_loud-moment.mp4")
        self.assertEqual([i["rank"] for i in top], list(range(1, len(top) + 1)))
        self.assertIn("hype kill", [i for i in top if i["key"].endswith("kill_a.mp4")][0]["why"])
        only = ac.gallery_view(items, "Top picks", "2026-12-10 live")
        self.assertEqual(len(only), 2)

    def test_top_picks_capped(self):
        mk = lambda k: {"key": "d/shorts/x%d_war-thunder_kill.mp4" % k, "path": "/nope/x%d.mp4" % k,
                        "mtime": k, "archived": False, "kept": False}
        items = ac.gallery_rank([mk(k) for k in range(60)])
        self.assertEqual(len(ac.gallery_view(items, "Top picks")), ac.TOP_PICKS)


class Live(unittest.TestCase):
    PORT = 4466

    @classmethod
    def setUpClass(cls):
        import fake_obs
        cls.dir = tempfile.mkdtemp(dir=TMP)
        d = cls.dir
        cls.replay = media.make_recording(FF, os.path.join(d, "replay_src.mkv"), [("game", 60, [(40, "boom")])])
        cls.shots = {k: media.read(media.make_screenshot(FF, os.path.join(d, k + ".bmp"), *v))
                     for k, v in {"menu": ("menu", False), "game": ("game", False),
                                  "kill": ("game", True)}.items()}
        os.makedirs(os.path.join(d, "obs_out"))
        os.makedirs(os.path.join(d, "rec"))
        cls.obs = fake_obs.FakeOBS(cls.PORT, cls.replay, os.path.join(d, "obs_out"), os.path.join(d, "rec")).start()

    @classmethod
    def tearDownClass(cls):
        cls.obs.stop()

    def test_screen_watcher(self):
        got = []
        self.obs.screenshot = self.shots["kill"]
        w = ac.ScreenWatcher("127.0.0.1", self.PORT, "", lambda t, st, pct, pl: got.append((st, pct, pl)), every=0.3)
        w.start()
        deadline = time.time() + 10
        while time.time() < deadline and len(got) < 2:
            time.sleep(0.1)
        self.obs.screenshot = self.shots["menu"]
        n = len(got)
        while time.time() < deadline and len(got) < n + 3:
            time.sleep(0.1)
        w.stop()
        self.assertTrue(got and got[0][0] == "game" and got[0][1] >= ac.KILL_TEXT_PCT and got[0][2], got)
        self.assertEqual(got[-1][0], "menu")

    def test_app_end_to_end(self):
        """Start the real window against fake OBS: a kill on screen makes a clip, loud mic in menus does not."""
        obs = self.obs
        obs.screenshot = self.shots["game"]
        obs.streaming = False
        cfg = ac.load_config()
        cfg["obs"] = {"host": "127.0.0.1", "port": self.PORT}
        out = os.path.join(self.dir, "clips")
        cfg["clipper"] = {"out_dir": out, "cooldown": 5, "auto_scan": False, "auto_record": False,
                          "enabled_chat": False, "chat_command": False}
        app = ac.ClipperApp(cfg)
        errors = []
        app.report_callback_exception = lambda *e: errors.append(e)
        page = app.pages["Auto Clipper"]
        if hasattr(page, "screen_every"):
            page.screen_every = 0.3
        log = {}

        def step(name, fn, wait_ms):
            def run():
                try:
                    fn()
                except Exception as exc:    # pragma: no cover - reported below
                    errors.append(exc)
            return name, run, wait_ms

        def connect():
            app.password_var.set("")
            app.connect_clicked()
            page.start()

        def kill_on_screen():
            log["saves_before_kill"] = len(obs.saves)
            obs.screenshot = self.shots["kill"]

        def back_to_game():
            log["saves_after_kill"] = len(obs.saves)
            obs.screenshot = self.shots["game"]

        def menus_and_yelling():
            obs.screenshot = self.shots["menu"]

        def yell():
            log["saves_before_yell"] = len(obs.saves)
            obs.mic = 0.9

        def quiet():
            obs.mic = 0.01
            log["saves_after_yell"] = len(obs.saves)

        def gallery():
            app.show_page("Gallery")
            app.update()
            log["gallery_rows"] = len(app.pages["Gallery"].items)
            app.show_page("Auto Clipper")

        plan = [step("gallery", gallery, 500), step("connect", connect, 3000), step("kill", kill_on_screen, 4000 + 15000 + 2000),
                step("game", back_to_game, 6000), step("menus", menus_and_yelling, 10000),
                step("yell", yell, 3000), step("quiet", quiet, 12000)]

        def run_plan(i=0):
            if i >= len(plan):
                app.quit_app() if hasattr(app, "quit_app") else app.destroy()
                return
            _name, fn, wait = plan[i]
            fn()
            app.after(wait, lambda: run_plan(i + 1))
        app.after(500, run_plan)
        app.mainloop()
        self.assertFalse(errors, errors)
        self.assertGreater(log["saves_after_kill"], log["saves_before_kill"], "a kill on screen should save a clip")
        self.assertEqual(log["saves_after_yell"], log["saves_before_yell"], "yelling in the menus should not clip")
        clips = [os.path.join(r, f) for r, _d, fs in os.walk(out) for f in fs if f.endswith(".mp4")]
        self.assertTrue(any("kill" in os.path.basename(c) for c in clips), clips)
        w, h, _ = probe_wh_dur([c for c in clips if "kill" in os.path.basename(c)][0])
        self.assertEqual((w, h), (1080, 1920))


class Recap(unittest.TestCase):
    """Stream recaps: built from what the Clipper saw live, chat, the BetterTok log and the scan afterwards."""

    def test_recap_from_files(self):
        root = tempfile.mkdtemp(dir=TMP)
        start = time.time() - 3600
        with open(os.path.join(root, "live_moments.jsonl"), "w") as f:
            f.write(json.dumps({"wall": start - 100, "kind": "kill"}) + "\n")       # an older stream
            for d, k in ((60, "kill"), (70, "kill"), (900, "kill"), (1200, "laughing")):
                f.write(json.dumps({"wall": start + d, "kind": k}) + "\n")
        shorts = os.path.join(root, time.strftime("%Y-%m-%d") + " live", "shorts")
        os.makedirs(shorts)
        for n in ("2026-12-07_21-04-33_war-thunder_kill.mp4", "2026-12-07_21-09-00_war-thunder_laughing.mp4"):
            open(os.path.join(shorts, n), "w").close()
        bt = os.path.join(root, "_bettertok", time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(start + 5)))
        os.makedirs(bt)
        with open(os.path.join(bt, "events.jsonl"), "w") as f:
            for fr in ({"event": "follow", "data": {"uniqueId": "newfox"}},
                       {"event": "gift", "data": {"uniqueId": "g", "giftType": 2, "diamondCount": 20,
                                                  "giftName": "Fox"}},
                       {"event": "roomUser", "data": {"viewerCount": 12}}):
                f.write(json.dumps(fr) + "\n")
        s = ac.LiveSession(start)
        for i in range(5):
            s.add_chat(start + 125, "v%d" % i, "W")
        s.add_chat(start + 125, "nightbot", "socials")
        s.end = time.time()
        r = ac.build_recap(s, root, ac.tiktok_logs(os.path.join(root, "_bettertok"), s.start, s.end))
        self.assertEqual(r["kills"]["count"], 3)
        self.assertEqual(r["kills"]["streaks"], [[60, 2]])
        self.assertEqual(r["moments"], {"laughing": 1})
        self.assertEqual([c["reason"] for c in r["clips"]], ["kill", "laughing"])
        self.assertEqual((r["chat"]["messages"], r["chat"]["peaks"][0]["minute"]), (5, 2))
        self.assertEqual((r["tiktok"]["followers"], r["tiktok"]["diamonds"]), (["newfox"], 20))
        self.assertFalse(r["scan"]["done"])
        folder = os.path.join(root, "Replay 2026-12-07")
        os.makedirs(folder)
        ac.write_moments_csv(os.path.join(folder, "moments.csv"), [
            {"time": "0:10:00", "kind": "kill", "short": "a.mp4", "target": "player", "signals": "hype kill; long fight"},
            {"time": "0:20:00", "kind": "kill", "short": "b.mp4", "target": "ai or assist"}])
        scans = ac.scan_results(root, s.end - 5)
        self.assertEqual(scans[0]["player_kills"], 1)
        self.assertEqual(scans[0]["signals"], {"hype kill": 1, "long fight": 1})
        r["scan"] = {"done": True, "running": False, "recordings": scans}
        md = ac.recap_markdown(r)
        self.assertIn("Player kills: 3", md)
        self.assertIn("hype kill x1", md)
        r["folder"] = ac.save_recap(root, r)
        self.assertEqual([x["folder"] for x in ac.load_recaps(root)], [r["folder"]])

    def test_app_makes_recap_when_stream_ends(self):
        import fake_obs
        d = tempfile.mkdtemp(dir=TMP)
        obs = fake_obs.FakeOBS(4468, os.path.join(d, "x.mkv"), d, d).start()
        out = os.path.join(d, "clips")
        os.makedirs(out)
        cfg = ac.load_config()
        cfg["obs"] = {"host": "127.0.0.1", "port": 4468}
        cfg["clipper"] = {"out_dir": out, "auto_scan": False, "auto_record": False, "auto_start": False}
        app = ac.ClipperApp(cfg)
        errors = []
        app.report_callback_exception = lambda *e: errors.append(e)
        page = app.pages["Auto Clipper"]
        log = {}

        def pump(sec, until=None):
            end = time.time() + sec
            while time.time() < end and not (until and until()):
                app.update()
                time.sleep(0.03)

        try:
            app.connect_clicked()
            pump(1)
            obs.streaming = True
            page.stream_check_at = 0
            pump(5, lambda: page.live_session is not None)
            log["live"] = page.live_session is not None
            for i in range(4):
                page.events.put(("chat", time.monotonic(), "fan%d" % i, "LETS GO"))
            with open(os.path.join(out, "live_moments.jsonl"), "a") as f:
                f.write(json.dumps({"wall": time.time(), "kind": "kill"}) + "\n")
            pump(1)
            log["saved_session"] = os.path.isfile(ac.live_session_path(out))
            obs.streaming = False
            page.stream_check_at = 0
            pump(8, lambda: app.current_page == "Recaps" and app.pages["Recaps"].showing)
            r = app.pages["Recaps"].showing or {}
            log["recap"] = r
            log["session_file_gone"] = not os.path.exists(ac.live_session_path(out))
            log["waiting"] = len(page.waiting_scan)
            folder = os.path.join(out, "Replay 1")
            os.makedirs(folder)
            ac.write_moments_csv(os.path.join(folder, "moments.csv"), [
                {"time": "0:01:00", "kind": "kill", "short": "a.mp4", "target": "player"}])
            os.utime(os.path.join(folder, "moments.csv"), (time.time() + 5,) * 2)
            page.recap_check_scans()
            pump(5, lambda: not page.waiting_scan)
            with open(os.path.join(r["folder"], "recap.json")) as f:
                log["after_scan"] = json.load(f)["scan"]
            app.show_page("Recaps")
            pump(1)
            log["list_rows"] = len(app.pages["Recaps"].body.winfo_children())
        finally:
            app.quit_app()
            obs.stop()
        self.assertFalse(errors, errors)
        self.assertTrue(log["live"])
        self.assertTrue(log["saved_session"])
        r = log["recap"]
        self.assertEqual(r["chat"]["messages"], 4)
        self.assertEqual(r["kills"]["count"], 1)
        self.assertTrue(os.path.isfile(os.path.join(r["folder"], "recap.md")))
        self.assertTrue(log["session_file_gone"])
        self.assertEqual(log["waiting"], 1)
        self.assertTrue(log["after_scan"]["done"])
        self.assertEqual(log["after_scan"]["recordings"][0]["player_kills"], 1)
        self.assertGreaterEqual(log["list_rows"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

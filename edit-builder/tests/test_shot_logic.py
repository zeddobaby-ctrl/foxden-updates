"""Logic tests for shot_logic (no video needed). Run: python -m unittest discover edit-builder/tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import shot_logic as sl  # noqa: E402


def rows(t0, t1, fps=6, menu=(), luma=90.0):
    return [{"t": t0 + i / float(fps), "lines": [], "banner": 0.0, "menu": any(a <= t0 + i / float(fps) <= b
             for a, b in menu), "luma": luma} for i in range(int((t1 - t0) * fps) + 1)]


def run(booms, kills, banners, t0=0.0, t1=20.0, **kw):
    kills, line_t = sl.align_banners(kills, banners)
    tagged = sl.classify_booms(booms, kills, banners)
    cut = sl.plan_cut(tagged, kills, banners, t0, t1, line_t)
    return tagged, cut, sl.rate(tagged, kills, banners, rows(t0, t1, **kw), cut)


class Logic(unittest.TestCase):
    def test_random_boom_is_not_yours(self):
        tagged, cut, r = run([5.0], [], [])
        self.assertEqual(tagged[0]["tag"], "random")
        self.assertIsNone(cut)
        self.assertIn("no kill of yours", r["fails"])

    def test_teammate_banner_alone_is_not_yours(self):
        tagged, cut, r = run([6.9], [], [10.6])
        self.assertEqual(tagged[0]["tag"], "random")
        self.assertEqual(r["verdict"], "FAIL")

    def test_your_kill_confirms_its_boom_only(self):
        tagged, cut, r = run([4.0, 9.7, 17.9], [(9.17, 260, "player")], [9.17])
        tags = {b["t"]: b["tag"] for b in tagged}
        self.assertEqual(tags[9.7], "yours")
        self.assertEqual(tags[4.0], "random")
        self.assertEqual(tags[17.9], "random")
        self.assertEqual(cut["ramp_on"], [9.7])
        self.assertEqual(r["verdict"], "PASS")

    def test_double_kill_never_cut_short(self):
        # one bomb at 7.4, kills credited 8 s later (Dec 10 Tu-2 double)
        tagged, cut, r = run([7.4], [(15.4, 180, "player"), (15.6, 170, "player")], [15.5], t1=30)
        self.assertGreaterEqual(cut["end"], 15.6 + sl.TAIL - 0.01)
        self.assertEqual(cut["chain_kills"], 2)
        self.assertTrue(cut["speed_up"])                       # the 8 s wait is sped up, not cut
        self.assertFalse(cut["cut_short"])
        self.assertTrue(any("multi kill" in w for w in r["why"]))

    def test_cut_short_when_clip_ends_early(self):
        tagged, cut, r = run([7.4], [(15.4, 180, "player"), (18.9, 170, "player")], [], t1=19.0)
        self.assertTrue(cut["cut_short"])
        self.assertIn("clip ends before the last kill lands", r["fails"])

    def test_bot_kill_fails(self):
        tagged, cut, r = run([5.0], [(5.4, 62, "ai")], [])
        self.assertEqual(tagged[0]["tag"], "bot")
        self.assertIn("bot kill only", r["fails"])

    def test_quiet_kill_gets_own_boom(self):
        tagged, cut, r = run([], [(12.17, 206, "player")], [10.5])
        self.assertEqual(tagged[0]["tag"], "yours")
        self.assertAlmostEqual(tagged[0]["t"], 10.5 - sl.IMPACT_BEFORE, places=2)

    def test_menu_is_hard_fail(self):
        tagged, cut, r = run([5.0], [(5.4, 200, "player")], [], menu=[(5.5, 6.5)])
        self.assertIn("menu in shot", r["fails"])

    def test_dark_costs_points(self):
        _, _, r1 = run([5.0], [(5.4, 200, "player")], [])
        _, _, r2 = run([5.0], [(5.4, 200, "player")], [], luma=20.0)
        self.assertEqual(r1["score"] - r2["score"], -sl.RATING["dark"])

    def test_booms_from_bass(self):
        hop = 0.05
        series = [(i * hop, -60.0) for i in range(200)]
        series[100] = (5.0, -20.0)
        series[101] = (5.05, -22.0)
        self.assertEqual(sl.find_booms(series, hop), [5.0])


if __name__ == "__main__":
    unittest.main()

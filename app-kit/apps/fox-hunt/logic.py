"""Fox Hunt: viewers type !hunt to catch foxes for fox points."""

import time

from foxkit import BaseApp, Msg

# name, rarity, chance weight, point range, flavour
FOXES = [
    ("Red Fox",      "common",    60, (5, 15),    "a classic"),
    ("Arctic Fox",   "uncommon",  25, (20, 40),   "fluffy and cold"),
    ("Fennec Fox",   "rare",      10, (60, 100),  "all ears"),
    ("Silver Fox",   "epic",       4, (150, 250), "shiny!"),
    ("Kitsune",      "legendary",  1, (500, 500), "nine tails of pure luck"),
]
GOLDEN = [f for f in FOXES if f[1] in ("rare", "epic", "legendary")]
ESCAPES = [
    "tripped over a log and the fox laughed",
    "got outsmarted. Foxes are clever",
    "found only a very judgmental squirrel",
    "chased a fox straight into a bush",
    "hunted for ages and found a sock",
]


class App(BaseApp):
    def on_start(self):
        self.state.setdefault("dex", {})       # user -> {fox name: count}
        self.state.setdefault("catches", 0)
        self.storm_until = 0

    # ---- chat ----
    def on_command(self, cmd, args, msg):
        if cmd == "hunt":
            self.hunt(msg)
        elif cmd in ("foxes", "points", "dex"):
            dex = self.state["dex"].get(msg.user, {})
            self.emit("points", {"user": msg.display, "points": self.points.get(msg.user),
                                 "caught": len(dex), "of": len(FOXES)})
        elif cmd == "top":
            if self.cooldown("top", 20):
                self.emit("leaderboard", {"rows": self.points.top(5), "show": True})
        elif cmd == "foxstorm" and msg.is_mod:
            self.start_storm()
        elif cmd == "givefox" and msg.is_mod and len(args) >= 2:
            who = args[0].lstrip("@").lower()
            try:
                amount = int(args[1])
            except ValueError:
                return
            total = self.points.add(who, amount)
            self.say(f"{msg.display} gave {who} {amount} points (now {total})")
            self.emit("points", {"user": who, "points": total, "given": amount})

    def hunt(self, msg, golden=False):
        storm = time.time() < self.storm_until
        if not golden and not storm and not self.cooldown(f"hunt:{msg.user}", self.settings["cooldown_seconds"]):
            return   # still on cooldown; stay quiet so chat isn't spammed
        if not golden and self.random.random() < self.settings["escape_chance"]:
            self.emit("escape", {"user": msg.display, "line": self.random.choice(ESCAPES)})
            return
        pool = GOLDEN if golden else FOXES
        name, rarity, _, (lo, hi), flavour = self.random.choices(pool, weights=[f[2] for f in pool])[0]
        pts = self.random.randint(lo, hi) * (2 if storm else 1)
        total = self.points.add(msg.user, pts, msg.display)
        dex = self.state["dex"].setdefault(msg.user, {})
        first = name not in dex
        dex[name] = dex.get(name, 0) + 1
        self.state["catches"] += 1
        self.save()
        self.say(f"{msg.display} caught {'an' if name[0] in 'AEIOU' else 'a'} {name} (+{pts})")
        self.emit("catch", {"user": msg.display, "fox": name, "rarity": rarity, "flavour": flavour,
                            "points": pts, "total": total, "first": first, "storm": storm,
                            "golden": golden, "platform": msg.platform})
        self.emit("leaderboard", {"rows": self.points.top(5)})

    # ---- TikTok ----
    def on_tiktok(self, ev):
        if ev.kind == "gift" and self.settings.get("gift_golden_hunts"):
            self.hunt(Msg("tiktok", ev.user, "", display=ev.display), golden=True)
        elif ev.kind == "follow":
            total = self.points.add(ev.user, self.settings["follow_bonus"], ev.display)
            self.emit("points", {"user": ev.display, "points": total,
                                 "given": self.settings["follow_bonus"], "reason": "thanks for the follow"})

    # ---- storm ----
    def start_storm(self):
        self.storm_until = time.time() + self.settings["storm_seconds"]
        self.say("Fox Storm started")
        self.emit("storm", {"active": True, "seconds": self.settings["storm_seconds"]})

    def tick(self):
        if self.storm_until and time.time() >= self.storm_until:
            self.storm_until = 0
            self.emit("storm", {"active": False})

    # ---- dashboard buttons ----
    def on_action(self, name, data):
        if name == "storm":
            self.start_storm()
        elif name == "show_top":
            self.emit("leaderboard", {"rows": self.points.top(5), "show": True})
        elif name == "reset_hunt":
            self.state = {"dex": {}, "catches": 0}
            self.save()
            self.say("Hunt stats reset (fox points kept)")

    def overlay_state(self):
        left = max(0, int(self.storm_until - time.time()))
        return {"rows": self.points.top(5), "storm": left > 0, "storm_left": left}

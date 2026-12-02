"""__NAME__."""

from foxkit import BaseApp


class App(BaseApp):
    def on_start(self):
        self.state.setdefault("uses", 0)

    def on_command(self, cmd, args, msg):
        if cmd == "__CMD__" and self.cooldown(f"__CMD__:{msg.user}", self.settings["cooldown_seconds"]):
            self.state["uses"] += 1
            self.save()
            self.emit("popup", {"user": msg.display, "text": " ".join(args) or "said hi!"})

    def on_tiktok(self, ev):
        if ev.kind == "gift":
            self.emit("popup", {"user": ev.display, "text": f"sent {ev.data.get('count', 1)}x {ev.data.get('gift')}"})

    def on_action(self, name, data):
        if name == "test":
            self.emit("popup", {"user": "FoxDen", "text": "the overlay works!"})

    def overlay_state(self):
        return {"uses": self.state["uses"]}

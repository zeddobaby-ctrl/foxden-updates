# TikTok LIVE reactions test (Switcher 0.2.23+): rule logic, then the Reactions page against a real OBS and a
# pretend FoxDen TikTok hub. usage: xvfb-run -a python3.12 tiktok_test.py ../../switcher.pyw
import sys, os, shutil, json, time, threading, asyncio, importlib.util, faulthandler, traceback
faulthandler.dump_traceback_later(120, exit=True)
src = os.path.abspath(sys.argv[1])
work = "/tmp/sw_tt"; shutil.rmtree(work, ignore_errors=True); os.makedirs(work)
shutil.copy(src, os.path.join(work, "switcher_test.py"))
spec = importlib.util.spec_from_file_location("switcher_test", os.path.join(work, "switcher_test.py"))
m = importlib.util.module_from_spec(spec); sys.modules["switcher_test"] = m; spec.loader.exec_module(m)
FAIL = []
def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what, flush=True)
    if not ok: FAIL.append(what)

# ---- 1. rules (pure logic) ----
R = m.TikTokRules
r = R({})
check(r.decide({"type": "follow", "name": "a", "ts": 1}, 100) == [], "off by default: no reactions")
st = {"tiktok_reactions": True, "tiktok_gift_scene": "Gift Cam", "tiktok_gift_secs": 5}
r = R(st)
check(r.decide({"type": "follow", "name": "Ann", "ts": 1}, 100) == [("fox", "follow", "Ann", "")], "follow plays follow fox")
check(r.decide({"type": "follow", "name": "Bob", "ts": 2}, 105) == [], "second follow inside 15 s is held back")
check(r.decide({"type": "follow", "name": "Cat", "ts": 3}, 116) == [("fox", "follow", "Cat", "")], "follow after 15 s plays")
check(r.decide({"type": "follow", "name": "Cat", "ts": 3}, 200) == [], "same event twice (hub replay) is ignored")
check(r.decide({"type": "gift", "name": "Dan", "diamonds": 499, "ts": 4}, 300) == [], "gift under 500 diamonds ignored")
a = r.decide({"type": "gift", "name": "Eve", "diamonds": 500, "ts": 5}, 310, "Main")
check(a == [("fox", "win", "Eve", ""), ("scene", "Gift Cam", 5)], "500-diamond gift: GG fox + scene (%s)" % a)
a = r.decide({"type": "gift", "name": "Fay", "diamonds": 900, "ts": 6}, 335, "Main")
check(a == [("fox", "win", "Fay", "")], "second big gift: fox after 20 s, no scene inside 60 s (%s)" % a)
r2 = R(dict(st))
check(r2.decide({"type": "gift", "name": "G", "diamonds": 999, "ts": 7}, 1, "BRB") == [("fox", "win", "G", "")],
      "never switches scene away from BRB")
r3 = R(dict(st, tiktok_gift_fox="No fox", tiktok_gift_min="abc"))
check(r3.decide({"type": "gift", "name": "H", "diamonds": 600, "ts": 8}, 1, "Main") == [("scene", "Gift Cam", 5)],
      "No fox + bad threshold falls back to 500")
r4 = R(dict(st, tiktok_follow_fox=False))
check(r4.decide({"type": "follow", "name": "I", "ts": 9}, 1) == [], "follow fox can be turned off")
check(R(st).decide({"type": "chat", "text": "hi", "ts": 10}, 1) == [], "chat does nothing")

# ---- 2. Reactions page + real OBS + pretend hub ----
import websockets
clients, loop_box = set(), {}
async def handler(ws):
    clients.add(ws)
    await ws.send(json.dumps({"type": "hello", "hub": "2.0.0", "source": "replay",
                              "stats": {"viewers": 41, "likes": 1200, "diamonds": 5, "followers": 2},
                              "recent": [{"type": "follow", "name": "Old Follower", "user": "old", "ts": 50}]}))
    try:
        async for _ in ws: pass
    finally:
        clients.discard(ws)
def hub_thread():
    loop = asyncio.new_event_loop(); loop_box["loop"] = loop
    async def main():
        async with websockets.serve(handler, "127.0.0.1", 47999):
            await asyncio.Future()
    loop.run_until_complete(main())
threading.Thread(target=hub_thread, daemon=True).start(); time.sleep(0.5)
def hub_send(ev):
    async def go():
        for c in list(clients): await c.send(json.dumps(ev))
    asyncio.run_coroutine_threadsafe(go(), loop_box["loop"]).result(5)

import obsws_python as obs
c = obs.ReqClient(host="localhost", port=4455, password="foxtest", timeout=5)
scenes = [s["sceneName"] for s in c.get_scene_list().scenes]
for sc in ("TT Main", "Gift Cam"):
    if sc not in scenes: c.create_scene(sc)
inputs = {i["inputName"] for i in c.get_input_list().inputs}
if "Fox Reaction" not in inputs:
    c.create_input("TT Main", "Fox Reaction", "color_source_v3", {}, True)   # Linux OBS has no Browser Source
c.set_current_program_scene("TT Main")

json.dump({"obs": {"host": "localhost", "port": 4455}, "themes": [],
           "settings": {"auto_update_check": False, "tiktok_hub": "ws://127.0.0.1:47999/"}},
          open(os.path.join(work, "config.json"), "w"))
for n in ("showerror", "showwarning", "showinfo", "askyesno"):
    setattr(m.messagebox, n, lambda *a, **k: True)
m.cred_load = lambda *a, **k: None; m.cred_save = lambda *a, **k: None
app = m.App(m.load_config())
errors = []
app.report_callback_exception = lambda et, ev, tb: errors.append("".join(traceback.format_exception(et, ev, tb)))
def pump(secs):
    end = time.time() + secs
    while time.time() < end:
        app.update(); time.sleep(0.03)
def url_now():
    return c.get_input_settings("Fox Reaction").input_settings.get("url", "")
def scene_now():
    return c.get_current_program_scene().current_program_scene_name
app.password_var.set("foxtest"); app.connect_clicked(); pump(1.5)
check(app.session.connected, "Switcher connected to OBS")
page = app.pages["Reactions"]
app.show_page("Reactions"); pump(0.5)
check("Gift Cam" in page.tt_scene_combo.cget("values"), "scene list offers OBS scenes")
page.tt_scene_var.set("Gift Cam"); page.tt_secs_var.set("3")
page.tt_on_var.set(True); page.tt_toggle(); pump(2)
check(page.tt_state.cget("text") == "Hub connected", "hub connected (%s)" % page.tt_state.cget("text"))
check(page.tt_tiles["viewers"].cget("text") == "41" and page.tt_tiles["likes"].cget("text") == "1,200", "live tiles filled from hub")
check("Old Follower" not in url_now(), "replayed recent follow did not react")
saved = json.load(open(os.path.join(work, "config.json")))["settings"]
check(saved.get("tiktok_reactions") is True and saved.get("tiktok_gift_scene") == "Gift Cam", "settings saved")
hub_send({"type": "stats", "viewers": 57, "likes": 1500, "diamonds": 5, "followers": 3}); pump(0.8)
check(page.tt_tiles["viewers"].cget("text") == "57", "tiles update on stats")
hub_send({"type": "follow", "user": "newfox", "name": "New Fox", "ts": time.time()}); pump(1)
u = url_now(); check("event=follow" in u and "New+Fox" in u, "follow -> follow fox in OBS (%s)" % u[-60:])
hub_send({"type": "gift", "user": "small", "name": "Small", "gift": "Rose", "count": 1, "diamonds": 1, "ts": time.time()}); pump(1)
check("Small" not in url_now() and scene_now() == "TT Main", "1-diamond gift ignored")
hub_send({"type": "gift", "user": "big", "name": "Big Spender", "gift": "Lion", "count": 1, "diamonds": 29999, "ts": time.time()}); pump(1)
u = url_now(); check("event=win" in u and "Big+Spender" in u, "big gift -> GG fox (%s)" % u[-60:])
check(scene_now() == "Gift Cam", "big gift -> Gift Cam scene")
pump(3)
check(scene_now() == "TT Main", "goes back to TT Main after 3 s")
page.tt_on_var.set(False); page.tt_toggle(); pump(1)
check(page.tt_link is None and page.tt_state.cget("text") == "Off", "switching off stops the hub link")
page.tt_test(); pump(1)
check("Test+Viewer" in url_now(), "Test a big gift button plays the fox")
pump(3.5)
check(not errors, "no Tk errors" + ("".join(errors)[-800:] if errors else ""))
for sc in ("TT Main", "Gift Cam"):
    try: c.remove_scene(sc)
    except Exception: pass
try: c.remove_input("Fox Reaction")
except Exception: pass
print("\n%d failed" % len(FAIL) if FAIL else "\nALL PASS", flush=True)
os._exit(1 if FAIL else 0)

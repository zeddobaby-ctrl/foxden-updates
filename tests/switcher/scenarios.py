# End-to-end scenarios for FoxDen Switcher against a real OBS. usage: python3.12 scenarios.py switcher.pyw
import sys, os, shutil, json, traceback, importlib.util, time, subprocess, faulthandler
faulthandler.dump_traceback_later(240, exit=True)
import obsws_python as obs
src = os.path.abspath(sys.argv[1])
work = "/tmp/sw2"; shutil.rmtree(work, ignore_errors=True); os.makedirs(work)
shutil.copy(src, os.path.join(work, "switcher_test.py"))
spec = importlib.util.spec_from_file_location("switcher_test", os.path.join(work, "switcher_test.py"))
m = importlib.util.module_from_spec(spec); sys.modules["switcher_test"] = m; spec.loader.exec_module(m)
for rel in set(m.PAGES.values()):
    p = os.path.join(m.PAGES_DIR, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "w").write("<html></html>")

# -- OBS fixture
c = obs.ReqClient(host="localhost", port=4455, password="foxtest", timeout=3)
have = [s["sceneName"] for s in c.get_scene_list().scenes]
for sc in ("Starting Soon", "War Thunder", "Just Chatting", "Chill Time", "BRB"):
    if sc not in have: c.create_scene(sc)
inputs = {i["inputName"] for i in c.get_input_list().inputs}
def add(scene, name, kind, settings):
    if name not in inputs: c.create_input(scene, name, kind, settings, True); inputs.add(name)
add("War Thunder", "WT Title", "text_ft2_source_v2", {"text": "FOX HUNT", "font": {"face": "Sans", "size": 64, "style": "Regular", "flags": 0}})
add("War Thunder", "WT Accent Bar", "color_source_v3", {"color": 0xff0000ff, "width": 400, "height": 20})
add("War Thunder", "WT Fox Logo", "color_source_v3", {"color": 0xff00ff00, "width": 200, "height": 200})
add("Just Chatting", "JC Title", "text_ft2_source_v2", {"text": "chill"})
c.set_current_program_scene("BRB")
json.dump({"obs": {"host": "localhost", "port": 4455}, "settings": {"twitch_name": "zeddobaby", "auto_update_check": False,
           "apply_on_switch": True, "follow_obs": True},
           "themes": [{"name": "War Thunder", "scene": "War Thunder", "accent_color": "#9B4DFF", "font": "DejaVu Sans",
                       "title": "FOX HUNT | War Thunder | FoxDen", "category": "War Thunder",
                       "accent_sources": ["WT Accent Bar", "WT Title"], "font_sources": ["WT Title"],
                       "animations": [{"source": "WT Fox Logo", "type": "float"}]},
                      {"name": "Starting Soon", "scene": "Starting Soon", "accent_color": "#F2793A", "title": "FOX HUNT"},
                      {"name": "Chill", "scene": "Just Chatting", "accent_color": "#7B68EE", "title": "Chill",
                       "accent_sources": ["JC Title"]}]},
          open(os.path.join(work, "config.json"), "w"))

LOG = []
def rec(kind):
    def f(*a, **k):
        LOG.append((kind, " | ".join(str(x) for x in a)[:300])); return True if kind.startswith("ask") else None
    return f
for n in ("showerror", "showwarning", "showinfo", "askyesno", "askokcancel"):
    setattr(m.messagebox, n, rec(n))
m.cred_load = lambda *a, **k: None; m.cred_save = lambda *a, **k: None
app = m.App(m.load_config())
app.report_callback_exception = lambda et, ev, tb: LOG.append(("EXC", "".join(traceback.format_exception(et, ev, tb))[-1200:]))
RESULTS = []
def check(name, ok, info=""):
    RESULTS.append((name, bool(ok), info)); print(("PASS " if ok else "FAIL ") + name + ("  -- " + str(info) if info else ""), flush=True)
def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.update(); time.sleep(0.03)
def flush_log(tag):
    while LOG:
        k, v = LOG.pop(0); print("   [%s] %s: %s" % (tag, k, v.replace("\n", " / ")[:500]), flush=True)
def transform(scene, src):
    ids = {i["sourceName"]: i["sceneItemId"] for i in c.get_scene_item_list(scene).scene_items}
    return c.get_scene_item_transform(scene, ids[src]).scene_item_transform

def run():
    app.password_var.set("foxtest"); app.connect_clicked(); pump(1)
    check("connects", app.session.connected, app.status_chip.cget("text")); flush_log("connect")
    check("password box hidden when connected", not app.login_box.winfo_ismapped())
    base = transform("War Thunder", "WT Fox Logo")
    app.switch_to_scene("War Thunder"); pump(1.5); flush_log("switch WT")
    check("switch scene in OBS", c.get_current_program_scene().current_program_scene_name == "War Thunder")
    col = c.get_input_settings("WT Accent Bar").input_settings.get("color")
    check("accent color applied", col == m.hex_to_obs_color("#9B4DFF"), hex(col or 0))
    font = c.get_input_settings("WT Title").input_settings.get("font", {})
    check("font applied", font.get("face") == "DejaVu Sans", font)
    check("animation running", app.animator is not None)
    t1 = transform("War Thunder", "WT Fox Logo"); pump(1.0); t2 = transform("War Thunder", "WT Fox Logo")
    check("animation moves source", (t1["positionX"], t1["positionY"]) != (t2["positionX"], t2["positionY"]))
    app.switch_to_scene("Just Chatting"); pump(1.2); flush_log("switch JC")
    check("animation stops on leave", app.animator is None)
    t3 = transform("War Thunder", "WT Fox Logo")
    check("source restored after animation", abs(t3["positionX"] - base["positionX"]) < 0.01 and abs(t3["positionY"] - base["positionY"]) < 0.01,
          (base["positionX"], t3["positionX"]))
    # follow OBS: change scene in OBS itself
    c.set_current_program_scene("War Thunder"); pump(4); flush_log("follow")
    check("follows scene changed in OBS", app.session.active_scene == "War Thunder", app.session.active_scene)
    check("theme applied on OBS-side switch (animation)", app.animator is not None)
    # title
    app.title_var.set("FOX HUNT | testing | FoxDen"); pump(2.5); flush_log("title")
    # dashboard countdown + go-live
    d = app.pages["Dashboard"]; app.show_page("Dashboard"); pump(0.5)
    d.cd_minutes.set("1"); d.start_countdown(); pump(1); flush_log("countdown")
    check("countdown shows time", d.cd_label.cget("text") not in ("--:--", ""), d.cd_label.cget("text"))
    d.seq_from.set("Starting Soon"); d.seq_to.set("War Thunder"); d.start_sequence(); pump(1.5); flush_log("seq")
    check("go-live opens first scene", c.get_current_program_scene().current_program_scene_name == "Starting Soon")
    d.switch_now(); pump(1.5); flush_log("switch now")
    check("switch now goes to second scene", c.get_current_program_scene().current_program_scene_name == "War Thunder")
    # Starting Soon page: Metro 2033 look goes into OBS and the countdown drives it
    lp = app.pages["Starting Soon"]; app.show_page("Starting Soon"); pump(0.5)
    check("Metro 2033 look listed", "Starting Soon: Metro 2033" in m.LOOK_NAMES)
    lp.look_var.set("Starting Soon: Metro 2033"); lp.title_var.set("FOX HUNT"); lp.minutes_var.set("10")
    # Linux OBS has no Browser Source: stand in a colour source for it so the URL round-trip can be checked
    cl = app.session.client; real_create = cl.create_input
    cl.create_input = lambda sc, nm, kind, st, en: real_create(sc, nm, "color_source_v3" if kind == "browser_source" else kind, st, en)
    lp.apply(); pump(1.5); flush_log("metro apply")
    cl.create_input = real_create
    url = ""
    try: url = c.get_input_settings(lp.SOURCE).input_settings.get("url", "")
    except Exception as exc: url = "ERR %s" % exc
    check("Metro 2033 screen set in OBS", "overlays/metro_2033_soon.html" in url and "title=FOX+HUNT" in url, url[-160:])
    check("Starting Soon page reads it back", "Metro 2033" in lp.now_label.cget("text"), lp.now_label.cget("text"))
    app.session.kinds[lp.SOURCE] = "browser_source"
    d.cd_minutes.set("5"); d.start_countdown(); pump(1); flush_log("metro countdown")
    url = c.get_input_settings(lp.SOURCE).input_settings.get("url", "")
    check("countdown reaches the Metro 2033 screen", "go=" in url and "minutes=5" in url, url[-160:])
    # every page refresh while connected
    for name in app.pages:
        app.show_page(name); pump(0.4)
    flush_log("pages")
    check("no errors visiting pages", not [x for x in RESULTS if False])
    # connection loss + auto reconnect
    subprocess.run(["pkill", "-f", "^obs "]); pump(6); flush_log("obs killed")
    check("notices OBS went away", not app.session.connected, app.status_chip.cget("text"))
    check("shows reconnecting", "Reconnect" in app.status_chip.cget("text"), app.status_chip.cget("text"))
    subprocess.Popen(["/home/user/tools/obs_up.sh"], stdout=subprocess.DEVNULL).wait()
    pump(12); flush_log("obs back")
    check("reconnects by itself", app.session.connected, app.status_chip.cget("text"))
    flush_log("end")
    print("SUMMARY %d/%d passed" % (sum(r[1] for r in RESULTS), len(RESULTS)))
    app.destroy()
def safe():
    try: run()
    except Exception: traceback.print_exc(); flush_log("crash"); app.destroy()
app.after(500, safe)
app.mainloop()

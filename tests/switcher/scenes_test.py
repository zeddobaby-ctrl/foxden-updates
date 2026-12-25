# The merged Scenes page against a real OBS (xvfb). usage: python3.12 scenes_test.py ../../switcher.pyw
import sys, os, json, shutil, time, importlib.util, tempfile, subprocess
work = tempfile.mkdtemp()
shutil.copy(sys.argv[1], work + "/switcher_test.py")
spec = importlib.util.spec_from_file_location("switcher_test", work + "/switcher_test.py")
m = importlib.util.module_from_spec(spec); sys.modules["switcher_test"] = m; spec.loader.exec_module(m)
m.cred_load = lambda *a: None; m.cred_save = lambda *a: None; errors = []
json.dump({"obs": {"host": "localhost", "port": 4455}, "settings": {"auto_update_check": False}, "themes": []},
          open(work + "/config.json", "w"))
for n in ("showinfo", "showerror", "showwarning"):
    setattr(m.messagebox, n, lambda *a, **k: errors.append(a))
app = m.App(m.load_config())
app.report_callback_exception = lambda *a: errors.append(a)
def pump(t):
    end = time.time() + t
    while time.time() < end:
        app.update(); time.sleep(0.02)
def check(name, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + name, "" if ok else extra)
    if not ok:
        errors.append(name)
def texts(w):
    out = []
    for c in w.winfo_children():
        try:
            out.append(str(c.cget("text")))
        except Exception:
            pass
        out += texts(c)
    return out
def buttons(w, label):
    out = []
    for c in w.winfo_children():
        if isinstance(c, m.ctk.CTkButton) and c.cget("text") == label:
            out.append(c)
        out += buttons(c, label)
    return out
app.geometry("1180x780"); pump(1)
app.password_var.set("foxtest"); app.connect_clicked(); pump(1.5)
check("connected", app.session.connected)
c = app.session.client
for s in ("S Game", "S Chat"):
    try:
        c.create_scene(s)
    except Exception:
        pass
c.set_current_program_scene("S Game"); app.refresh_scenes(); app.show_page("Scenes"); pump(1.5)
p = app.pages["Scenes"]
def tile(name):
    return next(t for t in p.grid_frame.winfo_children() if name in texts(t))
check("every OBS scene has a tile", all(any(s in texts(t) for t in p.grid_frame.winfo_children()) for s in app.session.scenes))
check("live scene is marked", "ON AIR IN OBS" in texts(tile("S Game")))
buttons(tile("S Chat"), "Switch")[0].invoke(); pump(1.5)
check("Switch changes OBS", c.get_current_program_scene().current_program_scene_name == "S Chat")
check("mark follows", "ON AIR IN OBS" in texts(tile("S Chat")))
def shot(path):
    pump(1); subprocess.run(["import", "-window", "root", "-crop", "1180x780+0+0", path])
shot("/tmp/xt/scenes_tiles.png")
buttons(tile("S Game"), "Options")[0].invoke(); pump(1)
check("Options opens the panel", p.panel.winfo_ismapped() and "Create theme" in texts(p.panel))
check("opening options does not switch", c.get_current_program_scene().current_program_scene_name == "S Chat")
p.tiktok("set_cover", "S Game", m.tk.BooleanVar(value=True)); pump(0.5)
check("TikTok cover saved", app.cfg["settings"]["tiktok_screen_scenes"]["S Game"] is True and "Choose 9:16 file" in texts(p.panel))
app.cfg["themes"].append(m.new_theme("S Game")); app.save_cfg(); app.refresh_pages(); pump(1)
check("panel shows the theme", "Switch + apply theme" in texts(p.panel))
shot("/tmp/xt/scenes_options.png")
buttons(p.panel, "Close")[0].invoke(); pump(0.5)
check("Close hides the panel", not p.panel.winfo_ismapped())
app.cfg["themes"].append(m.new_theme("Not In Obs")); app.refresh_pages(); pump(0.5)
check("theme without an OBS scene still shows", "Not in OBS yet" in texts(tile("Not In Obs")))
buttons(p, "Manage")[0].invoke(); pump(1)
check("Manage opens", app.current_page == "Manage Scenes")
buttons(app.pages["Manage Scenes"], "Back to Scenes")[0].invoke(); pump(0.5)
check("Back returns", app.current_page == "Scenes")
p.cd_minutes.set("2"); p.start_countdown(); pump(1.5)
check("running countdown shows while folded", "Countdown running" in p.running_label.cget("text"), p.running_label.cget("text"))
p.end_countdown(); pump(1)
print("ALL PASSED" if not errors else "FAILED {}".format(errors))
os._exit(1 if errors else 0)

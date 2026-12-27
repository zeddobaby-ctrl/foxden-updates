# The BRB / I'm back button against a real OBS (xvfb). usage: python3.12 brb_test.py ../../switcher.pyw
import sys, os, json, shutil, time, importlib.util, tempfile, subprocess
src = os.path.abspath(sys.argv[1])
work = tempfile.mkdtemp()
shutil.copy(src, work + "/switcher_test.py")
os.makedirs(work + "/overlays")
shutil.copy(os.path.join(os.path.dirname(src), "overlays", "brb.html"), work + "/overlays/brb.html")
json.dump({"obs": {"host": "localhost", "port": 4455}, "settings": {"auto_update_check": False}, "themes": []},
          open(work + "/config.json", "w"))
spec = importlib.util.spec_from_file_location("switcher_test", work + "/switcher_test.py")
m = importlib.util.module_from_spec(spec); sys.modules["switcher_test"] = m; spec.loader.exec_module(m)
m.cred_load = lambda *a: None; m.cred_save = lambda *a: None; errors = []
for n in ("showinfo", "showerror", "showwarning"):
    setattr(m.messagebox, n, lambda *a, **k: errors.append(a))
app = m.App(m.load_config())
app.report_callback_exception = lambda *a: errors.append(a)
def pump(t):
    end = time.time() + t
    while time.time() < end:
        app.update(); time.sleep(0.02)
def check(name, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + name, "" if ok else extra, flush=True)
    if not ok:
        errors.append(name)
app.geometry("1180x780"); pump(1)
check("hidden while not connected", not app.brb_button.winfo_ismapped())
app.password_var.set("foxtest"); app.connect_clicked(); pump(1.5)
c = app.session.client
made, real = {}, c.create_input
def create_input(scene, name, kind, settings, enabled):     # Linux OBS has no Browser source: stand a colour in
    made[name] = (kind, settings)
    return real(scene, name, "color_source_v3", {"width": 1920, "height": 1080}, enabled)
c.create_input = create_input
def now():
    return c.get_current_program_scene().current_program_scene_name
def items(scene):
    return [i["sourceName"] for i in c.get_scene_item_list(scene).scene_items]
for s in ("B Game", "B Chat"):
    if s not in app.session.scenes:
        c.create_scene(s)
c.set_current_program_scene("B Game"); pump(0.5)
if "BRB" in app.session.scenes:
    c.remove_scene("BRB")
c.set_current_program_scene("B Chat"); pump(1.5)
check("button shows BRB", app.brb_button.winfo_ismapped() and app.brb_button.cget("text") == "BRB")
app.brb_button.invoke(); pump(2)
check("creates and switches to BRB", now() == "BRB", now())
check("wide screen added", items("BRB") == ["FoxDen BRB"], items("BRB"))
check("button turns into I'm back", app.brb_button.cget("text") == "I'm back")
kind, settings = made.get("FoxDen BRB", ("", {}))
check("it is a browser source", kind == "browser_source", kind)
url = settings.get("url", "")
check("points at the app's page", url.startswith("file:") and url.endswith("overlays/brb.html"), url)
tall = m.auto_tall("BRB", [{"url": url, "type": "page"}])
check("TikTok covers it with the tall BRB", m.scene_covers({}, "BRB") and tall == "brb", tall)
subprocess.run(["import", "-window", "root", "-crop", "1180x780+0+0", "/tmp/xt/brb_button.png"])
app.brb_button.invoke(); pump(2)
check("I'm back returns", now() == "B Chat", now())
c.set_current_program_scene("B Game"); pump(1.5)
c.set_current_program_scene("BRB"); pump(1.5)
app.brb_button.invoke(); pump(2)
check("returns even after switching to BRB elsewhere", now() == "B Game", now())
c.remove_scene_item("BRB", c.get_scene_item_list("BRB").scene_items[0]["sceneItemId"])
app.brb_button.invoke(); pump(2)
check("a screen you deleted stays deleted", now() == "BRB" and items("BRB") == [], items("BRB"))
app.brb_button.invoke(); pump(1.5)
print("ALL PASSED" if not errors else "FAILED {}".format(errors))
os._exit(1 if errors else 0)

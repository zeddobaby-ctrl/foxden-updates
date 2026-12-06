# usage: python3.12 shot.py <app.pyw> <outdir> <prefix> [pages...]
import sys, os, shutil, tempfile, importlib.util, subprocess
src, outdir, prefix = sys.argv[1], sys.argv[2], sys.argv[3]
pages = sys.argv[4:]
W, H = int(os.environ.get("W", 1180)), int(os.environ.get("H", 780))
work = tempfile.mkdtemp()
dst = os.path.join(work, "app_under_test.py")
shutil.copy(src, dst)
repo = os.path.dirname(os.path.abspath(src))
for extra in ("foxden_clipper.py",):
    p = os.path.join(repo, extra)
    if os.path.exists(p): shutil.copy(p, work)
import json
json.dump({"obs":{"host":"localhost","port":4455},"themes":[
 {"name":"War Thunder","scene":"War Thunder","accent_color":"#F2793A","title":"FOX HUNT | War Thunder | FoxDen","category":"War Thunder"},
 {"name":"Forza Horizon 6","scene":"Forza Horizon 6","accent_color":"#F2793A","title":"FOX HUNT | Forza Horizon 6 | FoxDen","category":"Forza Horizon 6"},
 {"name":"Chill Time","scene":"Just Chatting","accent_color":"#7B68EE","title":"FoxDen Hangout Time: chill and chat","category":"Just Chatting"}],
 "settings":{"twitch_name":"zeddobaby"}}, open(os.path.join(work,"config.json"),"w"))
sys.path.insert(0, work)
spec = importlib.util.spec_from_file_location("app_under_test", dst)
m = importlib.util.module_from_spec(spec); sys.modules["app_under_test"] = m; spec.loader.exec_module(m)
m.cred_load = lambda *a, **k: None
cfg = m.load_config()
App = getattr(m, "App", None) or getattr(m, "ClipperApp")
app = App(cfg) if "cfg" in App.__init__.__code__.co_varnames else App()
app.geometry("{}x{}+0+0".format(W, H))
def snap(i=0):
    if i >= len(pages):
        app.destroy(); return
    name = pages[i]
    try: app.show_page(name)
    except Exception as e: print("ERR", name, e)
    def grab():
        if os.environ.get("OPEN"):
            def walk(w):
                for c in w.winfo_children():
                    yield c; yield from walk(c)
            for w in list(walk(app)):
                try:
                    if w.__class__.__name__ == "CTkButton" and str(w.cget("text")).startswith("\u25b8"):
                        w.invoke()
                except Exception as e: print(e)
        app.update(); out = os.path.join(outdir, "%s-%s.png" % (prefix, name.replace(" ", "_")))
        subprocess.run(["import", "-window", "root", "-crop", "{}x{}+0+0".format(W, H), out])
        print(out); snap(i + 1)
    app.after(900, grab)
def fake():
    cls = type(app.session)
    cls.connected = property(lambda self: os.environ.get("CONN") == "1")
    app.session.active_scene = "War Thunder"
    app.update_status_chip()
if os.environ.get("CONN"): app.after(1000, fake)
app.after(1500, snap)
app.mainloop()

# Click-everything test of FoxDen Switcher against a real OBS (xvfb). usage: python3.12 clickall.py switcher.pyw [pages...]
import sys, os, shutil, json, traceback, importlib.util, time, faulthandler
faulthandler.dump_traceback_later(40, exit=True)
src = os.path.abspath(sys.argv[1]); only = sys.argv[2:]
work = "/tmp/sw"; shutil.rmtree(work, ignore_errors=True); os.makedirs(work)
shutil.copy(src, os.path.join(work, "switcher_test.py"))
spec = importlib.util.spec_from_file_location("switcher_test", os.path.join(work, "switcher_test.py"))
m = importlib.util.module_from_spec(spec); sys.modules["switcher_test"] = m; spec.loader.exec_module(m)
for rel in set(m.PAGES.values()):
    p = os.path.join(m.PAGES_DIR, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write("<html><body>test</body></html>")
json.dump({"obs": {"host": "localhost", "port": 4455}, "themes": [], "settings": {"twitch_name": "zeddobaby", "auto_update_check": False}},
          open(os.path.join(work, "config.json"), "w"))
LOG = []
def rec(kind):
    def f(*a, **k):
        LOG.append((kind, " | ".join(str(x) for x in a)[:400])); return True if kind.startswith("ask") else None
    return f
from tkinter import messagebox, filedialog, simpledialog
import tkinter
for n in ("showerror", "showwarning", "showinfo"):
    setattr(messagebox, n, rec(n)); setattr(m.messagebox, n, rec(n))
for n in ("askyesno", "askokcancel", "askyesnocancel", "askquestion"):
    setattr(messagebox, n, rec(n)); setattr(m.messagebox, n, rec(n))
for n in dir(filedialog):
    if n.startswith("ask"): setattr(filedialog, n, lambda *a, **k: "")
simpledialog.askstring = lambda *a, **k: "Test Name"
class _Ask:
    def __init__(self, *a, **k): pass
    def get_input(self): return "Test Scene"
m.ctk.CTkInputDialog = _Ask
from tkinter import colorchooser; colorchooser.askcolor = lambda *a, **k: (None, None); m.colorchooser.askcolor = colorchooser.askcolor
import webbrowser; webbrowser.open = rec("browser"); m.webbrowser.open = rec("browser")
m.cred_load = lambda *a, **k: None; m.cred_save = lambda *a, **k: None
cfg = m.load_config()
app = m.App(cfg)
app.report_callback_exception = lambda et, ev, tb: LOG.append(("EXC", "".join(traceback.format_exception(et, ev, tb))[-1500:]))
app.geometry("1180x780+0+0")
SKIP = ("Quit", "Install", "Restore", "Turn on", "Turn off", "Delete", "Remove")
def walk(w):
    for c in w.winfo_children():
        yield c; yield from walk(c)
def pump(n=6):
    for _ in range(n):
        app.update(); time.sleep(0.05)
def run():
    app.password_var.set("foxtest"); app.connect_clicked(); pump(10)
    LOG.append(("info", "connected=%s scene=%s" % (app.session.connected, app.session.active_scene)))
    pages = only or list(app.pages)
    for name in pages:
        app.show_page(name); pump()
        page = app.pages[name]
        buttons = [w for w in walk(page) if w.__class__.__name__ == "CTkButton"]
        for b in buttons:
            try:
                if not b.winfo_exists(): continue
                t = str(b.cget("text")); st = str(b.cget("state"))
            except Exception: continue
            if st == "disabled" or any(s in t for s in SKIP): continue
            before = len(LOG)
            try:
                b.invoke()
            except Exception:
                LOG.append(("EXC", traceback.format_exc()[-1500:]))
            pump(3)
            print("click", name, t[:30], flush=True)
            for e in LOG[before:]:
                print("[%s] %-22s %s: %s" % (name, t[:22], e[0], e[1].replace("\n", " / ")[:600]))
        app.show_page(name); pump()
    print("DONE"); print([x for x in LOG if x[0] == "info"])
    app.after(100, app.destroy)
def safe_run():
    try: run()
    except Exception: traceback.print_exc(); app.destroy()
app.after(800, safe_run)
app.mainloop()

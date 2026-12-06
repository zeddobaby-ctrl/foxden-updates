import sys, os, shutil, json, importlib.util, time, hashlib, io, traceback, faulthandler
faulthandler.dump_traceback_later(90, exit=True)
src = os.path.abspath(sys.argv[1]); work = "/tmp/sw3"; shutil.rmtree(work, ignore_errors=True); os.makedirs(work)
shutil.copy(src, os.path.join(work, "switcher.pyw"))
from importlib.machinery import SourceFileLoader
spec = importlib.util.spec_from_loader("switcher_t", SourceFileLoader("switcher_t", os.path.join(work, "switcher.pyw")))
m = importlib.util.module_from_spec(spec); sys.modules["switcher_t"] = m; spec.loader.exec_module(m)
json.dump({"obs": {"host": "localhost", "port": 4455}, "themes": [], "settings": {}}, open(os.path.join(work, "config.json"), "w"))
newcode = open(src, "rb").read().replace(b'VERSION = "', b'VERSION = "9.', 1)
manifest = {"version": "9.0.0", "notes": ["Test update"], "files": [{"path": "switcher.pyw", "url": "https://x/switcher.pyw", "sha256": hashlib.sha256(newcode).hexdigest()}]}
class R(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): pass
def fake_urlopen(req, timeout=0):
    url = req.full_url if hasattr(req, "full_url") else req
    return R(json.dumps(manifest).encode() if url.endswith(".json") else newcode)
m.urllib.request.urlopen = fake_urlopen
LOG = []
for n in ("showerror", "showwarning", "showinfo", "askyesno"):
    setattr(m.messagebox, n, (lambda n: lambda *a, **k: LOG.append((n, a)) or True)(n))
SPAWNED = []
m.subprocess.Popen = lambda *a, **k: SPAWNED.append((a, k))
m.cred_load = lambda *a, **k: None
app = m.App(m.load_config())
app.report_callback_exception = lambda *e: LOG.append(("EXC", "".join(traceback.format_exception(*e))))
def pump(t):
    end = time.time() + t
    while time.time() < end:
        app.update(); time.sleep(0.03)
def check(n, ok, info=""): print(("PASS " if ok else "FAIL ") + n, info, flush=True)
def run():
    pump(7.5)
    check("update badge appears by itself", app.update_badge.winfo_ismapped(), app.update_badge.cget("text"))
    app.update_badge_clicked(); pump(8)
    check("new file installed", b'VERSION = "9.' in open(os.path.join(work, "switcher.pyw"), "rb").read())
    check("backup kept in backups\\v<old>", os.path.exists(os.path.join(work, "backups", "v" + m.VERSION, "switcher.pyw")))
    check("no backup files at top level", not [f for f in os.listdir(work) if "backup" in f.lower() and f != "backups"], os.listdir(work))
    check("restarts itself", SPAWNED and "--restarted" in SPAWNED[0][0][0], SPAWNED[:1])
    print("LOG", [l for l in LOG if l[0] != "askyesno"])
try:
    app.after(100, run); app.mainloop()
except Exception: traceback.print_exc()

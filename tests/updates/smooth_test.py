"""End-to-end test of the one-click update flow in both apps (no network, no real restart).

    xvfb-run -a python3.12 tests/updates/smooth_test.py switcher   (or: clipper, launcher)

Checks: finds the update by itself, downloads in the background, top-bar badge, What's new sheet,
one click -> Installing -> Restarting, file swapped + backup + no marker left, restart spawned with
--restarted, 'Updated' toast on the next start, clipper waits while clipping, a bad fingerprint
changes nothing, and a cut-off install is undone on the next start."""
import hashlib, importlib.util, io, json, os, shutil, sys, time, traceback
from importlib.machinery import SourceFileLoader
import faulthandler
faulthandler.dump_traceback_later(240, exit=True)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WHICH = sys.argv[1] if len(sys.argv) > 1 else "switcher"
SRC = {"switcher": os.path.join(ROOT, "switcher.pyw"),
       "clipper": os.path.join(ROOT, "clipper", "foxden_clipper_beta.pyw"),
       "launcher": os.path.join(ROOT, "launcher", "foxden_launcher.pyw")}[WHICH]
FNAME = os.path.basename(SRC)
WORK = "/tmp/smooth_" + WHICH
FAILS = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name, info if not ok else "", flush=True)
    if not ok:
        FAILS.append(name)


def fresh():
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    shutil.copy(SRC, os.path.join(WORK, FNAME))


def load(tag):
    name = "app_" + tag
    spec = importlib.util.spec_from_loader(name, SourceFileLoader(name, os.path.join(WORK, FNAME)))
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


class R(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}
    def __enter__(self): return self
    def __exit__(self, *a): pass


def wire(m, manifest, newcode):
    def fake_urlopen(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else req
        time.sleep(0.2)
        return R(json.dumps(manifest).encode() if url.endswith(".json") else newcode)
    m.urllib.request.urlopen = fake_urlopen
    log = []
    for n in ("showerror", "showwarning", "showinfo", "askyesno"):
        setattr(m.messagebox, n, (lambda n: lambda *a, **k: log.append((n, a)) or True)(n))
    spawned = []
    m.subprocess.Popen = lambda *a, **k: spawned.append(a[0])
    m.cred_load = lambda *a, **k: None
    m.cred_save = lambda *a, **k: None
    return log, spawned


def make_app(m):
    if WHICH == "switcher":
        if not os.path.exists(os.path.join(WORK, "config.json")):
            json.dump({"obs": {"host": "localhost", "port": 4455}, "themes": [], "settings": {}},
                      open(os.path.join(WORK, "config.json"), "w"))
        app = m.App(m.load_config())
    elif WHICH == "launcher":
        m.pystray = None                       # no tray icon in the test
        app = m.LauncherApp(m.load_config(), obs_probe=lambda: False)
    else:
        app = m.ClipperApp(m.load_config())
    errs = []
    app.report_callback_exception = lambda *e: errs.append("".join(traceback.format_exception(*e)))
    return app, errs


def pump(app, secs, until=None):
    end = time.time() + secs
    while time.time() < end:
        app.update()
        if until and until():
            return True
        time.sleep(0.03)
    return bool(until and until())


def version_line(m):
    return 'VERSION = "' if WHICH == "switcher" else 'APP_VERSION = "'


def main():
    fresh()
    m = load("a")
    cur = m.VERSION if WHICH == "switcher" else m.APP_VERSION
    newcode = open(SRC, "rb").read().replace(version_line(m).encode() + cur.encode(),
                                             version_line(m).encode() + b"9.9.9", 1)
    manifest = {"version": "9.9.9", "notes": ["Shiny thing", "Another fix"],
                "files": [{"path": FNAME, "url": "https://x/" + FNAME, "sha256": hashlib.sha256(newcode).hexdigest()}]}
    log, spawned = wire(m, manifest, newcode)
    app, errs = make_app(m)
    up = app.updater
    states = []
    up.on_change(lambda u: states.append(u.state) if not states or states[-1] != u.state else None)

    # 1) finds it by itself and gets it ready
    check("finds the update by itself and downloads it", pump(app, 15, lambda: up.state == "ready"), states)
    check("went through downloading", "downloading" in states, states)
    check("top-bar badge shows", app.update_badge.winfo_ismapped() and "9.9.9" in app.update_badge.cget("text"),
          app.update_badge.cget("text"))
    page = app.pages["Settings"]
    app.update_badge_clicked.__func__  # exists
    # settings page + card
    app.show_page("Settings"); page.open_updates(); pump(app, 0.5)
    check("Settings opens on About and updates", page.shell.current == page.SECTION_UPDATES)
    check("button says Update to 9.9.9", page.card.action.cget("text") == "Update to 9.9.9", page.card.action.cget("text"))
    # What's new sheet for the new version
    page.card.show_whats_new(); pump(app, 0.5)
    sheets = [w for w in app.winfo_children() if isinstance(w, m.WhatsNewDialog)]
    check("What's new sheet opens with Update now", sheets and hasattr(sheets[-1], "action_btn"))
    for s in sheets:
        s.destroy()

    # 2) clipper: waits while clipping
    if WHICH == "clipper":
        cp = app.pages["Auto Clipper"]
        cp.running = True
        page.card.clicked(); pump(app, 1)
        check("clipper waits while clipping", up.state == "waiting", up.state)
        check("waiting note shown", "as soon as" in page.card.note.cget("text"), page.card.note.cget("text"))
        cp.running = False
    if WHICH == "launcher":
        app.watch.live = True
        page.card.clicked(); pump(app, 1)
        check("launcher waits while live", up.state == "waiting", up.state)
        app.watch.live = False

    # 3) one click -> installing -> restarting -> restart
    if up.state != "waiting":
        page.card.clicked()
    ok = pump(app, 12, lambda: bool(spawned))
    check("one click installs and restarts", ok, (states, log, errs))
    check("showed Installing... then Restarting...", "installing" in states and "restarting" in states, states)
    check("no confirm popups during update", not [l for l in log if l[0] == "askyesno"], log)
    data = open(os.path.join(WORK, FNAME), "rb").read()
    check("new file installed", data == newcode)
    check("backup kept", os.path.exists(os.path.join(WORK, "backups", "v" + cur, FNAME)))
    check("no install marker left", not os.path.exists(os.path.join(WORK, "backups", "INSTALL_PENDING.json")))
    check("no stray files at top level", not [f for f in os.listdir(WORK) if f.endswith(".new")], os.listdir(WORK))
    check("restart uses --restarted", spawned and "--restarted" in spawned[0], spawned)
    cfgname = "config.json" if WHICH == "switcher" else os.path.basename(m.CONFIG_PATH)
    saved = json.load(open(os.path.join(WORK, cfgname)))
    check("remembers what was installed", saved["settings"].get("just_updated", {}).get("to") == "9.9.9")
    check("no errors", not errs, errs)
    try:
        app.destroy()
    except Exception:
        pass

    # 4) next start: 'Updated' toast, once
    m2 = load("b")
    wire(m2, {"version": "0.0.1", "files": []}, b"")
    app2, errs2 = make_app(m2)
    pump(app2, 1.5)
    toasts = [w for w in app2.topbar.winfo_children() if isinstance(w, m2.UpdateToast)]
    check("'Updated to 9.9.9' toast after restart", bool(toasts))
    saved = json.load(open(os.path.join(WORK, cfgname)))
    check("toast only once", "just_updated" not in saved["settings"])
    check("no errors on the new version", not errs2, errs2)
    app2.destroy()

    # 5) bad fingerprint changes nothing
    fresh()
    m3 = load("c")
    bad = dict(manifest, files=[dict(manifest["files"][0], sha256="0" * 64)])
    wire(m3, bad, newcode)
    app3, errs3 = make_app(m3)
    pump(app3, 12, lambda: app3.updater.state == "error")
    check("bad download shows an error", app3.updater.state == "error", app3.updater.state)
    check("bad download changed nothing", open(os.path.join(WORK, FNAME), "rb").read() == open(SRC, "rb").read())
    pg = app3.pages["Settings"]
    check("error button offers Try again", pg.card.action.cget("text") == "Try again", pg.card.action.cget("text"))
    app3.destroy()

    # 6) cut-off install is undone on next start
    fresh()
    m4 = load("d")
    os.makedirs(os.path.join(WORK, "backups", "v1.0"), exist_ok=True)
    shutil.copy(SRC, os.path.join(WORK, "backups", "v1.0", FNAME))
    open(os.path.join(WORK, FNAME), "wb").write(b"half-written")
    json.dump({"from": "1.0", "to": "9.9.9", "backup": os.path.join(WORK, "backups", "v1.0")},
              open(os.path.join(WORK, "backups", "INSTALL_PENDING.json"), "w"))
    note = m4.su_recover(os.path.join(WORK, "backups", "INSTALL_PENDING.json"), WORK)
    check("cut-off install undone", open(os.path.join(WORK, FNAME), "rb").read() == open(SRC, "rb").read() and "put back" in note)

    print("RESULT", WHICH, "FAILED: " + ", ".join(FAILS) if FAILS else "all passed", flush=True)
    os._exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()

# TikTok Screens end to end: real OBS -> the app's share -> the viewer page in Chromium.
# usage: ./obs_up.sh; xvfb-run -a python3.12 screens_test.py ../../switcher.pyw   (needs playwright + Chromium)
import sys, os, shutil, json, time, base64, subprocess, importlib.util, urllib.request, urllib.error
import obsws_python as obs
work = "/tmp/sw_screens"; shutil.rmtree(work, ignore_errors=True); os.makedirs(work + "/overlays")
shutil.copy(os.path.abspath(sys.argv[1]), work + "/switcher_test.py")
spec = importlib.util.spec_from_file_location("switcher_test", work + "/switcher_test.py")
m = importlib.util.module_from_spec(spec); sys.modules["switcher_test"] = m; spec.loader.exec_module(m)
FAILED = []
def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("  -- " + str(info) if info and not ok else ""), flush=True)
    if not ok: FAILED.append(name)

png = work + "/brb.png"
open(png, "wb").write(base64.b64decode(m.FOX_ICON_128))
open(work + "/overlays/soon.html", "w").write("<html><body style='margin:0;background:#f00'>soon</body></html>")
open(work + "/config.json", "w").write('{"secret": 1}')
open(work + "/overlays/notes.txt", "w").write("private")

c = obs.ReqClient(host="localhost", port=4455, password="foxtest", timeout=3)
have = [s["sceneName"] for s in c.get_scene_list().scenes]
for sc in ("T Game", "T BRB", "T Starting Soon", "T Ending"):
    if sc not in have: c.create_scene(sc)
video = c.get_video_settings()
def full(scene, name, kind, settings):
    if name not in {i["inputName"] for i in c.get_input_list().inputs}:
        c.create_input(scene, name, kind, settings, True)
    for i in range(20):
        item = c.get_scene_item_id(scene, name).scene_item_id
        if c.get_scene_item_transform(scene, item).scene_item_transform["sourceWidth"]: break
        time.sleep(0.2)
    c.set_scene_item_transform(scene, item, {"boundsType": "OBS_BOUNDS_STRETCH", "boundsWidth": video.base_width,
                                              "boundsHeight": video.base_height, "positionX": 0, "positionY": 0})
full("T BRB", "T BRB picture", "image_source", {"file": png})
c.set_current_program_scene("T Game")

settings = {"tiktok_screen_scenes": {}}
info = ["localhost", 4455, "foxtest"]
share = m.ScreenShare(lambda: tuple(info) if info else None, settings, work, port=47991)
share.start()
base = "http://127.0.0.1:47991"
def get(path, headers=None):
    try:
        r = urllib.request.urlopen(urllib.request.Request(base + path, headers=headers or {}), timeout=3)
        return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, b"", dict(e.headers)
def state(): return json.loads(get("/state")[1])
def switch(scene): c.set_current_program_scene(scene); time.sleep(0.8); return state()

time.sleep(1)
s = state(); check("game scene is see-through", not s["cover"] and s["layers"] == [], s)
n = s["seq"]
s = switch("T BRB"); check("BRB covers, with its picture", s["cover"] and [l["type"] for l in s["layers"]] == ["image"], s)
check("scene change raises seq", s["seq"] == n + 1, (n, s["seq"]))
url = s["layers"][0]["url"]
check("picture is served", get(url)[1] == open(png, "rb").read())
code, body, head = get(url, {"Range": "bytes=2-5"})
check("range request", code == 206 and body == open(png, "rb").read()[2:6], (code, head))
s = switch("T Starting Soon"); check("empty screen scene gets the FoxDen card", s["cover"] and s["card"] == "Starting Soon", s)
settings["tiktok_screen_scenes"] = {"T Game": True, "T BRB": False}
s = switch("T Game"); check("a game scene can be set to cover", s["cover"], s)
s = switch("T BRB"); check("a screen scene can be set see-through", not s["cover"] and not s["layers"], s)
settings["tiktok_screen_scenes"] = {}

# pages: only this app's own, and nothing else in the folder
files = share.files
page = files.add(work + "/overlays/soon.html", is_page=True)
key = page.split("/")[2]
check("page served", get(page + "?minutes=5")[0] == 200)
for bad in ("/f/%s/../config.json" % key, "/f/%s/%%2e%%2e/config.json" % key, "/f/%s/notes.txt" % key,
            "/f/%s/..%%2fswitcher_test.py" % key, "/config.json", "/switcher_test.py", "/f/nothing/soon.html"):
    check("refused " + bad, get(bad)[0] == 404)

class Fake:                      # Linux OBS has no browser source, so feed the reader one by hand
    def __init__(self, st): self.st = st
    def get_video_settings(self): return type("V", (), {"base_width": 1920, "base_height": 1080})
    def get_scene_item_list(self, scene):
        items = [{"sourceName": "p", "inputKind": "browser_source", "sceneItemIndex": 0,
                  "sceneItemTransform": {"width": 1920, "height": 1080}},
                 {"sourceName": "cam", "inputKind": "browser_source", "sceneItemIndex": 1,
                  "sceneItemTransform": {"width": 400, "height": 300}}]
        return type("R", (), {"scene_items": items})
    def get_input_settings(self, name): return type("R", (), {"input_settings": self.st})
from pathlib import Path
good = Path(work + "/overlays/soon.html").as_uri() + "?minutes=10&title=FOX+HUNT"
got = m.scene_layers(Fake({"url": good}), "x", files)
check("our browser page is mirrored with its query", len(got) == 1 and got[0]["url"].endswith("soon.html?minutes=10&title=FOX+HUNT"), got)
got = m.scene_layers(Fake({"is_local_file": True, "local_file": work + "/overlays/soon.html"}), "x", files)
check("local-file browser page too", len(got) == 1, got)
outside = "/tmp/outside_screen.html"; open(outside, "w").write("x")
check("pages outside the app folder are ignored", m.scene_layers(Fake({"url": Path(outside).as_uri()}), "x", files) == [])
check("web links are ignored", m.scene_layers(Fake({"url": "https://example.com/a.html"}), "x", files) == [])

# the viewer itself
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
    pg = b.new_page(viewport={"width": 1280, "height": 720}); errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    c.set_current_program_scene("T Game"); time.sleep(0.6)
    pg.goto(base + "/tiktok"); pg.wait_for_timeout(900)
    shown = lambda: pg.eval_on_selector("#screen", "e=>getComputedStyle(e).display") != "none"
    check("viewer starts see-through", not shown())
    pg.screenshot(path="/tmp/sw_screens/0_game.png", omit_background=True)
    c.set_current_program_scene("T Starting Soon"); pg.wait_for_timeout(520)
    check("swipe plays on a scene change", pg.eval_on_selector("#swipe", "e=>e.classList.contains('run')"))
    pg.screenshot(path="/tmp/sw_screens/1_swipe.png")
    pg.wait_for_timeout(1100)
    check("card shown after the swipe", shown() and "STARTING SOON" in pg.inner_text("#stage").upper())
    pg.screenshot(path="/tmp/sw_screens/2_card.png")
    c.set_current_program_scene("T BRB"); pg.wait_for_timeout(1600)
    check("picture screen shown", pg.locator("#stage img").count() == 1 and shown())
    pg.set_viewport_size({"width": 540, "height": 960}); share.state.test(2); pg.wait_for_timeout(1600)
    pg.screenshot(path="/tmp/sw_screens/3_tall.png")
    c.set_current_program_scene("T Game"); pg.wait_for_timeout(2200)
    check("back to see-through", not shown())
    c.set_current_program_scene("T BRB"); pg.wait_for_timeout(1600)
    info.clear(); pg.wait_for_timeout(2000)
    check("OBS gone: game is not covered", not shown())
    info.extend(["localhost", 4455, "foxtest"]); pg.wait_for_timeout(2500)
    check("OBS back: screen returns", shown())
    # 9:16 versions
    c.set_current_program_scene("T BRB"); pg.wait_for_timeout(1600)
    check("no tall file installed: wide screen", pg.locator("#stage img").count() == 1)
    shutil.copytree(os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "overlays", "tall"), work + "/overlays/tall")
    pg.wait_for_timeout(3000)
    check("tall BRB screen", pg.locator("#stage iframe").count() == 1, pg.inner_html("#stage")[:200])
    pg.screenshot(path="/tmp/sw_screens/4_tall_brb.png")
    def shape():
        r = pg.locator("#stage").bounding_box()
        return r["width"] / r["height"]
    pg.set_viewport_size({"width": 1280, "height": 720}); pg.wait_for_timeout(800)
    check("stays 9:16 in a wide source", abs(shape() - 9 / 16) < 0.01 and pg.locator("#stage iframe").count() == 1, shape())
    pg.set_viewport_size({"width": 540, "height": 960})
    settings["tiktok_tall"] = {"T BRB": png}; pg.wait_for_timeout(3000)
    check("your own tall file wins", pg.locator("#stage img").count() == 1)
    settings["tiktok_tall"] = {}
    c.set_current_program_scene("T Starting Soon"); pg.wait_for_timeout(1600)
    frame = pg.frame_locator("#stage iframe")
    check("a screen without a design gets the tall one", "STARTING SOON" in frame.locator("#t").inner_text().upper())
    pg.screenshot(path="/tmp/sw_screens/5_tall_any.png")
    got = m.any_tall("Starting Soon", [{"url": "/f/a/embers.html?title=FOX+HUNT&minutes=5&go=9", "type": "page"}],
                     m.ScreenFiles(work))
    check("title and countdown carry over", got["url"].endswith("any_screen.html?title=FOX+HUNT&minutes=5&go=9"), got)
    L = [{"url": "/f/a/christmas_soon.html?minutes=5", "type": "page"}]
    got = m.tall_layer({}, "Starting Soon", L, m.ScreenFiles(work))
    check("Christmas countdown setting carries over", got and got["url"].endswith("christmas_soon.html?minutes=5"), got)
    check("sleeping loop is matched", m.auto_tall("Sleeping", [{"url": "/f/a/sleeping-by-the-fire-loop-v2.mp4"}]) == "sleeping")
    share.stop(); pg.wait_for_timeout(4000)
    check("app closed: game is not covered", not shown())
    check("no script errors", not errors, errors)
    b.close()
for sc in ("T Game", "T BRB", "T Starting Soon", "T Ending"):
    c.remove_scene(sc)
print("FAILED:" if FAILED else "ALL PASSED", FAILED or "", flush=True)
sys.exit(1 if FAILED else 0)

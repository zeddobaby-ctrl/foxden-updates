# FoxDen App Kit

Stream apps for ZeddoBABY: chat games, overlays and viewer interactions that run
on your own PC for $0. It reads Twitch chat (no login or key) and TikTok LIVE
events from the BetterTok desktop app, and shows each app in OBS as a browser
source.

It runs by itself, or from the **Stream Apps** page in FoxDen Switcher.

## Run it from FoxDen Switcher (easiest)

1. Put your Twitch name in **Settings** so the apps can see chat.
2. Open **Stream Apps** in the sidebar and click **Turn on**. The first time,
   it downloads the apps next to the Switcher (`app-kit` folder) and checks
   every file.
3. Switch OBS to the scene you want, then click **Show on stream** on an app.

**More** holds the rarely needed buttons: Update apps, Make a new app, the
Test page, and the apps folder. The apps turn off when you click
**Disconnect & Quit**.

## Run it on its own

Needs Python 3.10 or newer.

```
cd app-kit
pip install -r requirements.txt     # only needed for TikTok events
python foxkit.py --channel zeddobaby
```

Then open the test page at http://127.0.0.1:8765/ . It has a **Try it** box
for typing commands like a viewer, each app's buttons and a **Copy OBS link**
button for adding it to OBS by hand.

`config.json` (made on first run) holds your channel, the port, extra mod names
and any apps you want switched off.

## Apps included

### Fox Hunt

Viewers type `!hunt` to catch a fox and earn fox points. Rarer foxes are worth
more: Red Fox, Arctic Fox, Fennec Fox, Silver Fox and the legendary Kitsune.
Sometimes the fox gets away.

| Command | Who | What it does |
| --- | --- | --- |
| `!hunt` | everyone | go hunting (60 s cooldown each) |
| `!foxes` | everyone | your points and how many fox types you've found |
| `!top` | everyone | flashes the leaderboard on screen |
| `!foxstorm` | mods | 60 s of double points with no cooldowns |
| `!givefox name 50` | mods | give someone points |

TikTok: every gift gives that viewer a **gift hunt** (always a rare fox or
better), and a follow gives 25 points.

Overlay link: `http://127.0.0.1:8765/apps/fox-hunt/` (1920x1080). Add
`?board=1` to keep the leaderboard always on screen or `?board=0` to hide it.

## Making a new app

Ask Claude in the FoxDen project ("make a stream app where..."), or start one
yourself:

```
python new_app.py tank-vote "Tank Vote"
```

Each app is one folder in `apps/`:

- `app.json`: name, chat commands (add `"mod": true` to keep a command out of
  the viewer list), buttons, overlay size, settings
- `logic.py`: what happens when chat, TikTok or a button does something
- `overlay.html`: what shows in OBS

`logic.py` is a class with these hooks (use only the ones you need):

```python
from foxkit import BaseApp

class App(BaseApp):
    def on_command(self, cmd, args, msg): ...   # !cmd from Twitch or TikTok chat
    def on_chat(self, msg): ...                 # every message
    def on_tiktok(self, ev): ...                # gift / follow / like / share / join / viewers
    def on_action(self, name, data): ...        # dashboard or Switcher button
    def tick(self): ...                         # every second
    def overlay_state(self): return {}          # sent when the overlay (re)connects
```

Helpers: `self.emit(event, data)` sends to the overlay, `self.points` is the
shared fox points (get, add, spend, top), `self.state` and `self.save()` keep
data between streams, `self.cooldown(key, seconds)` stops spam.

In `overlay.html`, include `/kit/fox.css` and `/kit/foxkit.js`, then:

```js
FoxKit.on("my-event", data => { ... });
FoxKit.start();
```

Overlays are transparent and hide themselves if the kit stops, so a dead
overlay never shows on stream.

## Releasing kit changes (for the repo)

After changing kit files, bump `KIT_VERSION` in `foxkit.py`, run
`python make_manifest.py`, and commit `kit-manifest.json` with the files. The
Switcher's **Install / update kit** button reads that manifest from `main`.

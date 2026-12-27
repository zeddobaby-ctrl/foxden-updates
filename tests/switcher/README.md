# FoxDen Switcher tests

Run on Linux with a real OBS 30 (headless) before every Switcher release.

Setup (once): `apt-get install -y obs-studio python3-tk xvfb imagemagick`, `pip install customtkinter obsws-python`.
In `~/.config/obs-studio/global.ini` set `[General] FirstRun=false` and an `[OBSWebSocket]` section with
`ServerEnabled=true`, `ServerPort=4455`, `AuthRequired=true`, `ServerPassword=foxtest`.

1. `./obs_up.sh` starts OBS on a virtual screen.
2. `xvfb-run -a python3.12 scenarios.py ../../switcher.pyw`: connect, scene switch, theme colour/font, animations start, stop and restore, follow OBS, countdown, go-live, switch now, OBS dropping out and auto-reconnect.
3. `xvfb-run -a python3.12 clickall.py ../../switcher.pyw`: clicks every button on every page and prints every popup and error.
4. `xvfb-run -a python3.12 updtest.py ../../switcher.pyw`: update badge, install, backup in backups\v<old>, self-restart.
5. `shot.py` takes screenshots of pages for previews.

Linux OBS has no Browser Source, so "missing plugin" popups there are expected.
7. `xvfb-run -a python3.12 screens_test.py ../../switcher.pyw`: TikTok Screens from real OBS to the viewer page (needs Python Playwright).
8. `xvfb-run -a python3.12 scenes_test.py ../../switcher.pyw`: the Scenes page (tiles, Options panel, Manage view).
9. `xvfb-run -a python3.12 brb_test.py ../../switcher.pyw`: the BRB / I'm back button.
6. `xvfb-run -a python3.12 ../updates/smooth_test.py switcher` (and `clipper`): the one-click update flow end to end.

The update code (SmoothUpdater, UpdateCard, What's new sheet, Settings section list) is shared by both apps.
Edit `tools/smooth_update_block.py`, then run `python tools/sync_smooth_update.py` to copy it into both.

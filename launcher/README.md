# FoxDen Launcher

One tray icon that runs the FoxDen apps for you, plus **Stream-day mode**. Free, and it **never posts, never goes live for you and never deletes anything**.

## What it does

- **Opens with Windows** and waits quietly in the tray (the fox near the clock). You can turn this off on the Apps page.
- **When OBS opens**, it starts FoxDen Switcher and the Auto Clipper by itself, minimized so they don't cover the game. Each app has its own switch on the Apps page. The Edit Builder is off by default because it's for after the stream.
- **Stream day** (one big button, or right-click the tray fox > Start stream day): opens OBS, starts the Switcher, the Auto Clipper and the BetterTok listener, then shows a "Ready to go live" list: OBS, the OBS connection, each app, the replay buffer, Twitch chat and BetterTok. The Auto Clipper starts clipping by itself the moment you go live.
- **While you're live**: time live, player kills and clips made (read from the Auto Clipper's files).
- **After the stream**: the **Auto Clipper makes the stream recap** on its own Recaps page (kills, clips, Twitch chat peaks, TikTok stats, and its scan of the recording). The launcher's Stream day page shows your last stream and opens the Auto Clipper to see it in full. Recaps live in `D:\FoxDen Clips\_recaps\`.

The launcher reuses the OBS password the Switcher or Auto Clipper already remembered (Windows Credential Manager), and borrows the OBS address and clips folder from their settings on first run.

## Install (Windows, once)

1. Make a folder next to the other apps: `C:\Users\zachj\OneDrive\Desktop\Agentics\FoxDen Launcher\` and put `foxden_launcher.pyw` in it.
2. Python, customtkinter and obsws-python are already there for the other apps. For the tray icon: `pip install pystray pillow`.
3. Double-click `foxden_launcher.pyw`. It finds the Switcher, the Auto Clipper, the Edit Builder and the BetterTok `listener.py` in the folders next to it (most recently used copy first, never a backup). Anything it can't find can be picked on the Apps page.

Its own files stay in its folder: `launcher_config.json`, and `backups\` after an update.

## Updates

Same one-click updater as the Switcher and Auto Clipper (Settings > About and updates), from `launcher/release.json`. While you're live, an update waits until the stream is over. The shared update code lives in `tools/smooth_update_block.py`; run `tools/sync_smooth_update.py` after changing it.

## Tests

```
xvfb-run -a python3.12 launcher/tests/test_launcher.py [--shots DIR]
```

Uses the fake OBS from `clipper/tests` and a fake BetterTok listener. It covers finding the apps, starting them when OBS opens and on stream day (and never twice), the OBS watcher (live, ended, OBS closed while live), the live numbers, the last recap from the Auto Clipper, and every Settings section opening.

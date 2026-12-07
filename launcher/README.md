# FoxDen Launcher

One tray icon that runs the FoxDen apps for you, plus **Stream-day mode**. Free, and it **never posts, never goes live for you and never deletes anything**.

## What it does

- **Opens with Windows** and waits quietly in the tray (the fox near the clock). You can turn this off on the Apps page.
- **When OBS opens**, it starts FoxDen Switcher and the Auto Clipper by itself, minimized so they don't cover the game. Each app has its own switch on the Apps page. The Edit Builder is off by default because it's for after the stream.
- **Stream day** (one big button, or right-click the tray fox > Start stream day): opens OBS, starts the Switcher, the Auto Clipper and the BetterTok listener, then shows a "Ready to go live" list: OBS, the OBS connection, each app, the replay buffer, Twitch chat and BetterTok. The Auto Clipper starts clipping by itself the moment you go live.
- **While you're live**: time live, player kills, clips made, Twitch chat per minute and TikTok viewers.
- **After the stream**: a recap pops up and is saved in `D:\FoxDen Clips\_recaps\<date_time>\` as `recap.md` and `recap.json`:
  - player kills seen live, kill streaks, and other moments (hype, close calls)
  - the clips made live, each with a Play button
  - Twitch chat: messages, chatters, and the 3 busiest minutes with a few messages from each
  - TikTok LIVE from the BetterTok log: new followers, diamonds, top gifters, peak viewers, and chat peaks
  - the Auto Clipper's scan of the recording (shorts, long pieces and player kills). That scan runs after the stream, so the recap updates by itself when it's done.

## Where things come from

| Recap part | Source |
| --- | --- |
| Kills and moments | `D:\FoxDen Clips\live_moments.jsonl` (written by the Auto Clipper) |
| Clips made live | `D:\FoxDen Clips\<date> live\shorts\` |
| Twitch chat | read-only anonymous Twitch chat, only while live |
| TikTok | the BetterTok listener's `events.jsonl` (default log folder `D:\FoxDen Clips\_bettertok`) |
| Scan | `moments.csv` in each recording's folder |

The launcher reuses the OBS password the Switcher or Auto Clipper already remembered (Windows Credential Manager), and borrows the OBS address and Twitch name from their settings on first run.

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

Uses the fake OBS from `clipper/tests`, a fake Twitch chat and a fake BetterTok listener. It covers finding the apps, starting them when OBS opens and on stream day (and never twice), a whole stream from going live to the recap, the scan updating the recap later, and a launcher restart in the middle of a stream.

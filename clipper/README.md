# FoxDen Auto Clipper

A separate app from FoxDen Switcher. It catches the best moments of every stream by itself and turns them into clips. It is free and **never posts anything**.

## Two files: full release and beta

| File | Channel | Gets updates from |
| --- | --- | --- |
| `foxden_clipper.pyw` | Full release | `clipper/release.json` |
| `foxden_clipper_beta.pyw` | Beta (new features first) | `clipper/beta.json` |

The two files are the same app except for the `CHANNEL` line near the top. Each one keeps its own settings file (`auto_clipper_config.json` or `auto_clipper_beta_config.json`). Only one can run at a time, so a moment is never clipped twice.

**Release process:** change the beta file first, bump `APP_VERSION`, commit it, then point `beta.json` at that commit with each file's sha256. Once the beta has been tested, copy it over `foxden_clipper.pyw`, set `CHANNEL = "release"`, and update `release.json` the same way.

## Install (Windows, once)

1. Install Python, then run: `pip install customtkinter obsws-python`
2. Install ffmpeg (free): `winget install Gyan.FFmpeg`
3. Download `foxden_clipper.pyw` (or the beta) and save it next to FoxDen Switcher. On its first run, it copies the Switcher's OBS and Twitch settings.
4. In OBS, go to Settings > Output > Replay Buffer, tick Enable, and set it to 60 seconds.
5. Double-click the file, type the OBS password and tick Remember.

## What it does

- **While you're live:**
  - It starts by itself when OBS starts streaming, and it can start an OBS recording too.
  - It watches Twitch chat for hype and laughing, your mic for yelling and laughing, and the game sound for several big bangs close together (multi-kills, big fights).
  - A yell right after a bang counts as a close call. A viewer typing `!clip`, or the **Clip that!** button, also makes a clip.
  - Each moment becomes a 45-second vertical short and a full-quality horizontal highlight.
- **After the stream:** it scans new recordings from the OBS recording folder and `D:\Edits\WIP` by itself. Moments flagged live count extra in that scan. The scan (beta 1.0.3 and later) skips hangar, menu, loading and results screens, ranks explosions and fights above loud talking, and keeps the facecam out: shorts use the "Game only" shape and highlights blur the cam. Each recording gets these outputs:
  - `shorts/`: vertical 1080x1920 clips
  - `highlights/`: horizontal clips at full quality
  - `long/`: 1 to 4 minute stretches for long-form editing
  - `moments.csv`: the list of moments
- **Where clips go:** `D:\FoxDen Clips\` (beta 1.0.1 and later), kept apart from `D:\Edits`. The full release still uses `D:\Edits\WIP\ForClaude\Auto Clipper\` until it's promoted.

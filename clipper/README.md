# FoxDen Auto Clipper

A separate app from FoxDen Switcher. It catches the best moments of every stream by itself and turns them into clips. It is free and **never posts anything**.

## Two files: full release and beta

| File | Channel | Gets updates from |
| --- | --- | --- |
| `foxden_clipper.pyw` | Full release | `clipper/release.json` |
| `foxden_clipper_beta.pyw` | Beta (new features first) | `clipper/beta.json` |

The two files are the same app except for the `CHANNEL` line near the top. Each one keeps its own settings file (`auto_clipper_config.json` or `auto_clipper_beta_config.json`). Only one can run at a time, so a moment is never clipped twice.

**Updates (beta 1.2.0 and later):** Settings > About and updates. The app checks by itself, gets an update ready in the background, and one click installs it and restarts the app. While it's clipping or scanning, the update waits and installs as soon as that's done. The update code is shared with the Switcher: edit `tools/smooth_update_block.py`, then run `tools/sync_smooth_update.py`.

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
- **Beta 1.1.0 and later:**
  - **Reads the game screen.** It knows the hangar, respawn map, spectator view, scoreboard and results screens, and never clips them. A kill line ("Target destroyed", "Aircraft destroyed") in the middle of the screen makes a clip live and boosts that spot in the scan. Several kills close together become a double, triple or multi-kill.
  - **Clips fit the fight.** Each clip starts about 4 seconds before the first shot of the fight and ends a few seconds after the last one (or on the "Destroyed by" card). Clips run 15 to 45 seconds and never open on a menu. Vertical clips fade in and out. Turn this off in the config with `"smart_length": false`.
  - **Gallery page.** Every clip shows up with a thumbnail. Tap **Keep** to keep a clip for good. Clips you don't keep move to `Archive\` after 30 days, and 30 days after that they go to the Recycle Bin, so they can still be restored from there. Kept clips are never touched.
- **Beta 1.2.1:** every kill text in a recording is checked frame by frame against the kill feed. Only a new line with your name and a full `name (vehicle)` victim counts, so AI targets like "Light AA" and "AAA" are left out. Clips end 2 s before the scoreboard or respawn screen. A quick look at the scoreboard no longer cuts off a clip's start. Fights with no kill and no death only make a clip when they're very loud. In the Gallery, **Delete** sends a clip to the Recycle Bin. Press **+ Edit** on clips, then **Make Resolve timeline** to send them to the FoxDen Edit Builder (1.2.0 or newer) as `_resolve\picks.txt`.
- **Beta 1.2.4: more rules, faster Gallery.** Each moment now says WHY it matters, in a new `signals` column at the end of moments.csv: **hype kill** (your kill, and you react within 6 s), **close call** (3+ big booms around you, you yell, and you are still alive 25 s later), **long fight** (6+ booms in 30 s), **ambush** (15 s of calm in a match, then 2+ booms in 3 s), **comeback kill** (your first kill after a death), **reacts to explosion**, **laughing** (several bursts close together) and **big reaction** (far above your usual voice). Each rule adds to the score, so these moments win slots over plain noise. The Gallery reads the clips folder in the background, draws 20 rows a few at a time, changes only the row you press Keep or + Edit on, and has a folder picker (pick a VOD scan or a live day to see only its clips).
- **Beta 1.2.6: Top picks.** The Gallery opens on **Top picks**: the best 25 clips, ranked, with the reason for each (for example "#1 · double kill" or "#2 · kill · hype kill, long fight"). Your player kills rank first, and streaks and rule signals (hype kill, close call, laughing...) add to the score. Bot kills and assists, the horizontal copies of shorts and long-form pieces are left out. Live clips are ranked by why they were saved. Use the folder picker to see the top picks of one stream or VOD.
- **Beta 1.2.2: important moments, not just kills.** A scan also picks your big reactions, like laughs, yells, hype and rage. It finds them when your voice jumps well above how you were just talking, anywhere: in a match, in the hangar or on Just Chatting. It also uses chat moments flagged live. Every player kill is kept, and reactions get at least a third of the remaining slots, so each stream gives a mix. A reaction clip shows about 12 s of setup and 6 s after. If the recording has a mic-only second audio track (OBS: Output > Recording > Audio Track 2), the voice is read from it (`"mic_track": "auto"`). Turn reactions off with `"clip_reactions": false`.
- **Beta 1.2.5 and later: Recaps page.** When a stream ends, the Auto Clipper makes a stream recap and shows it: player kills seen live and kill streaks, the clips it made live (with Play buttons), Twitch chat (messages, chatters and the 3 busiest minutes with a few messages from each, counted while clipping), and TikTok LIVE from the BetterTok listener's log (new followers, diamonds, top gifters, peak viewers, chat peaks; log folder `<clips>\_bettertok` unless `bettertok_log_dir` is set). When the scan of the recording finishes, the recap adds it (shorts, long pieces, player kills and signals). Each recap is saved in `<clips>\_recaps\<date_time>\` as `recap.md` and `recap.json`; the FoxDen Launcher shows the latest one. Turn it off with `"recap": false` (or `"recap_popup": false` to keep it without the pop-up).
- **Where clips go:** `D:\FoxDen Clips\` (beta 1.0.1 and later), kept apart from `D:\Edits`. The full release still uses `D:\Edits\WIP\ForClaude\Auto Clipper\` until it's promoted.

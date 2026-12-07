# FoxDen Edit Builder

A small standalone app that turns the FoxDen Auto Clipper's picks into a **ready rough edit for DaVinci Resolve (free)**. It never posts, deletes or moves anything. It only reads your clips and writes a timeline file.

Why a timeline file? Resolve 21.1 (September 2026) made Python scripting Studio-only, so free Resolve can't be driven by a script any more. Free Resolve can still **import a timeline** (File > Import > Timeline), and that's what this app writes.

## Install (Windows, once)

1. Install DaVinci Resolve (the free one, not Studio) from blackmagicdesign.com.
2. Python and ffmpeg are already on the PC for the Auto Clipper. If not: install Python, then `winget install Gyan.FFmpeg`.
3. Put `foxden_edit_builder.pyw` in its own folder: `C:\Users\zachj\OneDrive\Desktop\Agentics\FoxDen Edit Builder\`.

## Use

1. Double-click `foxden_edit_builder.pyw` and click **Build rough edit**. The date picks short or long by weekday: Wed/Sun are long, every other day is short. You can also choose one yourself.
2. In Resolve: **File > Import > Timeline**, then pick `D:\FoxDen Clips\_resolve\<date>\<date>_short.fcpxml` (or `_long`).
3. The cut appears with your clips linked. Every clip keeps its full length as handles, so you can drag any edit point out.

**Gallery picks (1.2.0+):** in the Auto Clipper's Gallery, press **+ Edit** on the clips you want, then **Make Resolve timeline**. The Clipper writes `D:\FoxDen Clips\_resolve\picks.txt` (one full clip path per line, `#` for comments) and runs this app with `--picks`. Exactly those clips go on the timeline, in that order. Each one is cut around its peak when the clip's `moments.csv` has one, and used whole when it doesn't. Missing files are skipped. The output is `_resolve\<date>\<date>_picks.fcpxml`, so it never overwrites the daily edit.

Without a window (for scheduled runs): `pythonw foxden_edit_builder.pyw --auto [--date 2026-12-07] [--kind short|long] [--clips "D:\FoxDen Clips"] [--lookback 36] [--picks "D:\FoxDen Clips\_resolve\picks.txt"]`

## What it picks

- It uses every Auto Clipper scan (`moments.csv`) from the last 36 hours. If a recording was scanned more than once (rescans), it uses the newest scan.
- **Shorts (9:16, about 30 s):** the 5 best hits. Kills rank first, then big fights, explosions and close calls. Deaths ("last stand") rank low, and talking ("loud moment") is never used. It cuts 4.5 s before each hit and 2.5 s after it, then puts the strongest hit first and builds up from there. No captions.
- **Long (16:9, YouTube, 10 to 20 min, aims for 15):** player kills only, and no title card.
  1. **Cold open:** the very first frames are the best player kill of the week (about 3.5 s before the hit to 3 s after). No intro text, because TikTok stats showed people leave in the first second when a video opens on a text card.
  2. **Fights:** every Auto Clipper fight stretch (`long` folder) that has a confirmed player kill in it, strongest first until about 15 min, then put back in the order they happened. Stretches with only AI kills, assists or no kills are left out.
  3. **Filler:** if that's under 10 min, single player-kill clips (`highlights` folder) fill it out. Under 10 min even then, `_picks.txt` says TOO SHORT.
  - Long days look back 96 hours (everything since the last long day). Short days look back 36.
  - `_picks.txt` ends with YouTube chapters to paste into the description.
- **Live clips** are used only when you or chat asked for them (manual / Clip that / OBS hotkey / chat clip).
- **Player kills first:** with Clipper 1.1.0+, rows with `target = player` (kill feed confirmed) rank above everything else, and `target = ai or assist` (AAA, howitzer, pillbox, assists) is never used.
- **Never use a clip:** add its file name on its own line in `D:\FoxDen Clips\_resolve\skip.txt`.
- Works with Clipper 1.0.x (hit at 30 s) and 1.1.0+ (`peak in clip` column).

## Output

`D:\FoxDen Clips\_resolve\<date>\` holds three files:

- `<date>_<kind>.fcpxml`: import this one.
- `<date>_<kind>.otio`: the same cut as OpenTimelineIO, a backup in case the FCPXML ever fails.
- `<date>_<kind>_picks.txt`: the list of clips it used (long: plus YouTube chapters).

The app's own settings live next to it in `edit_builder_config.json`.

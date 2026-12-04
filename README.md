# deadlock-shorts

Turns long Deadlock recordings into 9:16 candidate clips. Everything runs locally. ffmpeg and faster-whisper do the mechanical work, and an Ollama vision model (default `qwen3.5:9b`, which beat qwen2.5vl:7b, gemma4:12b and qwen3-vl:8b-instruct in a 24-window test) makes the decisions. The prompts live in `prompts.md` and are read on every run, so you can edit them.

Needs: Python with `faster-whisper` and `numpy`, ffmpeg/ffprobe on PATH, and Ollama running with the model pulled (`ollama pull qwen3.5:9b`).

## Commands

**Everything at once (the coordinator).** Put new recordings in `A:\gameplay`, then double-click `run.bat` (or run `python shorts.py run`). For each video in that folder it:

1. skips files under 5 minutes, and any video another scan is working on right now
2. splits it into one file per match in `full games\<recording>\` (skipped if that's already done)
3. cuts the best 10 clips into `clips\candidates\<recording>\` (skipped if it already has clips)
4. edits its full games into YouTube videos in `EDITED-fullgames\<recording>\` (skipped for games already edited)
5. moves the video to `A:\gameplay\used gameplay\`, but only if every step worked; a failed video stays put so the next run retries it

It starts Ollama if it isn't running and keeps the PC awake until it finishes. Each video's output goes to `work\run_<recording>.log`. Use `--folder D:\somewhere` for a different gameplay folder.

The single steps, if you want to run one by hand:


Find highlights and cut candidates into `clips/candidates/<recording name>/` (only the `.mp4` files):

```
python shorts.py scan "%USERPROFILE%\Videos\2026-11-12 08-09-59.mkv"
```

Options: `--start 1200 --duration 600` scans only part of the video; `--top 10` sets how many of the best clips to cut (default 10); `--audio-track 1` uses the second audio stream; `--whisper medium` picks a bigger transcription model; `--model gemma4:12b` (before `scan`) switches the Ollama model.

Review the clips, then move the keepers into `clips/approved/` (subfolders are fine). Then:

```
python shorts.py captions
```

This writes `<clip>.captions.json` (hook, title, description, hashtags) next to each approved clip. Use `python shorts.py --model gpt-oss:20b captions --text-model gpt-oss:20b` to use a text model instead.

Split a recording into one file per match, in `full games/<recording name>/`:

```
python shorts.py games "%USERPROFILE%\Videos\2026-11-21 10-32-27.mkv"
```

It reads the match clock at the top of the screen every 30 s (Prompt 5). A new match starts where the clock jumps back to a low value. Each match runs from 20 s before its clock started to 45 s after its last clock reading, and is copied without re-encoding (full quality, both audio tracks). Takes about 3 minutes per recording.

Edit full games into YouTube videos (condensed, Lomein style; research in `fullgame-style.md`):

```
python fullgames.py
```

This edits every game in `full games\` that isn't in `EDITED-fullgames\` yet. To do just some, name the recordings: `python fullgames.py "A:\gameplay\used gameplay\2026-11-21 10-32-27.mkv"`. For each game it writes `EDITED-fullgames\<recording>\<recording> game N.mp4`, plus a `.txt` (title, description, YouTube chapters) and a `.jpg` thumbnail. It:

- renders from the source recording (found in `A:\gameplay`, `A:\gameplay\used gameplay` or `%USERPROFILE%\Videos`), using the game span worked out from the clock readings
- keeps the opening (loading screen), the last 45 s (result and scoreboard), and every stretch with something in it: Richard's kills or deaths, an objective, a clutch, an angle, or a fight that's exciting (7+) or has kills nearby
- cuts respawn waits, the shop and the scoreboard, and trims quiet stretches over 20 s to 3 s jump cuts
- zooms in 1.2x for 2 s on each of Richard's kills (read from the kill feed, each kill counted once), clutches and objectives
- adds edits during the video, modelled on the channels without a facecam (CF3, ItsHorizontal; see "Edits during the video" in `fullgame-style.md`):
  - a title card for the first 3 s
  - big yellow callouts for multi-kills (DOUBLE KILL, TRIPLE KILL...) and for objectives Richard takes (WALKER DOWN, SHRINE DOWN...)
  - captions when someone is talking (3 words at a time, from the transcript)
- `python fullgames.py --redo` re-edits games that are already done, after you change any of this
- has the local model write the title, description, chapter names and thumbnail text from the facts; the script sets every time

It needs the recording to have been scanned with the current scanner (it needs the `fighting` and downtime facts). Older scans are skipped with a message. The coordinator runs it as its `edit` step, and it's the `deadlock-editor` moon in the agent panel. To check the cut logic, run `python fullgames.py selftest`.

Watch a running scan, in a second terminal:

```
python shorts.py monitor
```

This opens http://127.0.0.1:8780/monitor.html in your browser (or paste that address in yourself) and refreshes it every 5 s. It shows progress and time left, how many windows will become clips, the spread of scores so far, and the 15 latest windows with the 4 frames the model saw, its score (and the score before the downtime cap), and what it says happened. Ctrl+C stops it.

Check the clip-merging logic:

```
python shorts.py selftest
```

## How it works

1. Extracts audio, transcribes it with word timestamps, and measures loudness every 0.5 s.
2. Prompt 1 looks at 5 frames and decides whether there's a facecam and where it is.
3. Prompt 2 looks at each 15 s window (stepping 10 s): 4 frames, the kill feed at full resolution, loudness and transcript. It reports facts (fighting, downtime frames, objective, clutch, angle, readable, excitement) and a 3-5 word hook, not a score. Prompt 4 copies the kill-feed rows and the script counts Richard's kills and deaths and other kills from them. The script turns the facts into a 1.00-10.00 score (`score_window` in shorts.py: 4 for a fight, +1.5 per Richard kill, +1.5 for an angle such as fail or greed, and so on) and caps it at 5 or 3 when frames show the shop, scoreboard, death or respawn screen. The rules behind the scoring, from a study of this month's top Deadlock Shorts, are in `clip-rules.md`.
4. Windows scoring 6.00 or higher that overlap are merged, and the best 10 clips are kept. Each clip runs from 4 s before the first peak (8 s if the model says it needs setup) to 2 s after the last peak, is stretched to at least 8 s (60% of the extra before the action, 40% after) and capped at 30 s. Saying "clip that" (or "clip it", "save that") while recording adds a candidate covering the 25 s before it. How other clipping tools do this, and which of their rules the pipeline follows, is in `tool-rules.md`. Overlapping clips are dropped, keeping the higher score.
5. ffmpeg cuts 1080x1920 clips, named best first (`01_score8.06_...mp4`, `02_...`), replacing that recording's earlier candidates: facecam stacked on top of the gameplay if a facecam was found, otherwise a full-height center crop of the gameplay (`ZOOM` in shorts.py; 1.3 zooms out). The hook is burned in as a banner across the whole clip, and clips with real talking get word-by-word captions. A `.json` in `work/sidecars/` (same name as the clip) holds the scores, what happened, and the transcript.

Intermediate files (audio, transcript, frames, layout, per-window scores) go in `work/`. Scores are cached, so an interrupted scan resumes where it stopped. Delete `work/<video>_<start>_<end>/` to rescore from scratch.

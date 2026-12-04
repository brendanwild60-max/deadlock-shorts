# How other gaming-clip tools find and cut highlights

Research done 2026-12-03. Companion to `clip-rules.md`, which covers what viewers watch; this file covers how other automatic clipping tools decide what to cut. Most vendor pages are marketing and publish no weights or formulas. The concrete numbers below come from the open-source projects and the few vendor pages that give any.

## The tools

| Tool | How it finds moments | How it cuts | Notes |
|---|---|---|---|
| **Medal, Outplayed** (desktop clippers) | Read events straight from the game (Outplayed through Overwolf's game-event feed): kills, multikills, aces, round ends | Fixed window around the event; Outplayed allows up to 180 s before and after | Only works for games with an event profile. Memory-reading tools break on game updates and can trip anti-cheat. |
| **NVIDIA Highlights** | The game itself calls NVIDIA's SDK on events | Saves "the last 15-30 seconds" | The game has to add support. |
| **Eklipse** (AI VOD clipper) | Old engine: a trigger (kill feed, chat spike, audio peak), then a fixed "15-30 s" window. New engine (2026): scores candidate windows on game events, voice vs game audio, action density, and **continuity** (streaks, comebacks); game events are "downweighted as standalone signals" | Reads the frames to set start and end per moment ("a no-scope is a 6-second clip", "a 1v4 clutch with a comeback is 22 seconds") | Talk-heavy moments need "at least one anchor event". Vertical crop and captions. |
| **OpusClip** (general video) | Scores clips 0-99 on Hook, Flow, Value and Trend | Sorted by score; the score only compares clips from the same video | Built for talking videos, not gameplay. |
| **montage_maker** (open source) | Kill feed OCR. A kill counts only when **the player's gamertag is on the killer side**, one per distinct victim; deaths ignored | Keeps the kill windows; dead-air gaps between them are deleted or sped up | Needs the exact in-game name and a per-game kill feed region. "Accuracy over speed." |
| **crispy** (open source) | A per-game neural net on kill icons; OCR where there's no icon | `second-before` 3-8 s, `second-after` 0-3 s, and kills closer than `second-between-kills` (3-10 s by game) merge into one clip. Samples 4-8 frames a second | Breaks when the HUD is moved or customized. |
| **Auto-clipper** (open source) | Pixel analysis (muzzle flash, damage vignette, HUD zones, audio peaks), a YOLO model, and **voice triggers** from Whisper: "clip it", "clip that", "save that" | A trigger makes a clip of "the preceding 30 seconds"; ±1/±5 s trim buttons | 9:16 with a webcam preset (gameplay 70% / cam 30%). The README's first fix for "boring clips" is to combine signals. |
| **clipforge** (open source) | Audio loudness only (RMS per scene); the top 10 scenes | Shorts up to 60 s with Whisper captions; a trailer mode with 0.5x slow motion on the top moment | The author says audio gets "80% of the way there"; the main failure is loud moments with no action. |
| **FragCut** (blog post) | Health changes, score changes, audio spikes, movement, camera behaviour; signals "don't combine linearly" (a kill at 5% health matters more than at 80%) | Predicts the peak and places it **near 70% of the clip**; criticises fixed sliding windows for "arbitrary boundaries" | Shows about 5 candidates for a human to approve, not a single "best" clip. |

## Rules

### Finding moments
1. **The kill feed is the most precise signal, and only the player's own rows count.** A kill is a row with the player on the killer side, one per distinct victim. Count deaths separately. (montage_maker, and the way this pipeline now works.)
2. **Never trust a single weak signal on its own.** Audio peaks and chat spikes are cheap but noisy (loud talking, music). Events with no other signal are "downweighted" (Eklipse). Use loudness to support a moment, never to create one.
3. **Context changes a kill's value, and not additively.** A kill at low health, a 1vX, or a kill that ends a losing fight counts for much more than the same kill at full health (FragCut, Eklipse "comebacks").
4. **Reward continuity.** Kills in quick succession are one streak, worth more than the same kills spread out (Eklipse "continuity"; crispy merges kills less than 3-10 s apart).
5. **A spoken trigger is a highlight.** If the player says "clip that" or "clip it", make a clip ending there that covers the preceding 20-30 s (Auto-clipper).
6. **Sample often enough to catch every kill.** crispy samples 4-8 frames a second for kill icons. A kill feed row stays on screen for several seconds, so roughly every 2-4 s is enough for the kill feed, but not for a frame-perfect start.

### Cutting
7. **Pad 3-4 s before the first kill and 0.5-3 s after the last** (crispy's per-game defaults). Give it more lead-in (6-8 s) only when the payoff needs setup.
8. **Merge kills less than about 5 s apart into one clip** (crispy uses 3-10 s, depending on the game's pace).
9. **Let the moment set the length, not a fixed window.** A single flick is 6-8 s and a clutch is 20-25 s (Eklipse). Don't stretch a 6-second play to fill a minimum length.
10. **Put the peak at about 70% of the clip** (FragCut): enough build-up to understand it, and a short tail after.

### Presenting
11. **Offer several ranked candidates, not one.** The human picks. About 5-10 per recording (FragCut, Auto-clipper's confidence bars).
12. **For longer edits (montages, full games), cut or speed up the dead air between moments** instead of leaving gaps (montage_maker). This applies to the planned full-game editor.
13. **Captions come from the voice track only.** Separating voice from game audio improves both captions and audio scoring (Eklipse).

### Robustness
14. **Fixed screen regions break when the HUD changes.** Kill feed position, a custom HUD or a different resolution (crispy, montage_maker). Check the kill feed crop when the game updates or the HUD layout changes.
15. **Prefer reading the screen over reading game memory.** Memory-reading tools break on every game update and can trip anti-cheat (TechCrunch, 2021).

## How this pipeline compares

| Rule | Status | Where / what it would need |
|---|---|---|
| 1, own kill-feed rows | **Done** | Prompt 4 copies the rows; `count_feed` counts Richard's kills by victim and his deaths. |
| 2, no single weak signal | **Done** | Loudness is worth at most +0.75; downtime is capped. |
| 3, context (low health, 1vX) | **Done** | In a clutch each Richard kill is worth 2.5 instead of 1.5; a clutch with no kill is +0.75. |
| 4, continuity / streaks | **Done** | 2+ Richard kills in one window: +1. Across a merged clip, each extra Richard kill (different victim) beyond the best window's adds +1. |
| 5, "clip that" | **Done** | `find_triggers` scans the transcript for "clip that / clip it / clip this / save that / save clip"; each one becomes a candidate covering the 25 s before, scored 9.5, using the hook of the best window inside it. |
| 6, sampling rate | OK for kills | 4 frames per 15 s window, about one every 3.75 s, catches kill feed rows. Start and end points are only as precise as that. |
| 7, padding 3-4 s / 0.5-3 s | **Done** | 4 s before (8 s with setup), 2 s after. |
| 8, merge under about 5 s | Roughly | Windows step 10 s and merge when they overlap, so kills up to about 15 s apart end up in one clip. Fine for teamfights; tighter merging would need per-kill timestamps. |
| 9, moment sets the length | **Done** | `MIN_LEN` is 8 s (up to 30 s), so a quick play stays quick. |
| 10, peak at about 70% | **Done** | When a clip is stretched to the minimum, 60% of the extra goes before and 40% after, so a single peak lands at about 65-70%. |
| 11, several candidates | **Done** | 10 ranked candidates, picked by hand into `clips/approved/`. |
| 12, cut dead air | Not yet | Belongs in the full-game editor. |
| 13, captions from voice only | Partly | Captions come from Whisper on the mixed track, and only when there's real talking (1.2+ words a second). In the one recording checked (Nov 12), the two audio tracks were identical, so voice couldn't be separated from game audio. If OBS records the mic on its own track, the captions and loudness should use that track. |
| 14, HUD changes break the crop | Risk | The kill feed crop is a fixed region (`killfeed()` in shorts.py). Check it after game updates or HUD changes. |
| 15, screen over memory | **Done** | Everything is read from the recording. |

## Sources

- Medal: [best clipping software](https://medal.tv/learn/best-clipping-software), [Medal vs Outplayed](https://medal.tv/compare/medal-vs-outplayed), [Medal settings](https://support.medal.tv/support/solutions/articles/48001271487-getting-to-know-medal-s-settings)
- Outplayed: [Outplayed vs Medal](https://outplayed.tv/compare/outplayed-vs-medal); [an independent comparison](https://cilevi.com/blog/medal-vs-outplayed)
- Eklipse: [How Gameplay Intelligence works](https://blog.eklipse.gg/streaming-tips/how-gameplay-intelligence-works-2.html), [features](https://eklipse.gg/features), [Insights vs Eklipse](https://insights.gg/blog/insights-vs-eklipse)
- OpusClip: [Virality Score](https://help.opus.pro/docs/article/virality-score)
- Open source: [montage_maker](https://github.com/rlmsinclair/montage_maker), [crispy](https://github.com/Flowtter/crispy), [Auto-clipper](https://github.com/bendawg2010/Auto-clipper), [stream-clipper](https://github.com/nirvagold/stream-clipper), [EZClips](https://github.com/corp14x3/EZClips), [highlightly](https://github.com/CGodiksen/highlightly)
- Write-ups: [How gaming highlight detection actually works (FragCut)](https://dev.to/jacobpark/how-gaming-highlight-detection-actually-works-and-why-its-harder-than-it-looks-3med), [clipforge](https://dev.to/lakshmisravyavedantham/i-built-an-ai-that-turns-raw-gameplay-into-tiktok-youtube-and-trailer-clips-automatically-373), [TechCrunch: 3 methodologies](https://techcrunch.com/2021/09/10/3-methodologies-for-automated-video-game-highlight-detection-and-capture/), [Gameplay Highlights Generation (arXiv)](https://arxiv.org/abs/2505.07721)

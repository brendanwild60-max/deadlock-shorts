# Deadlock → Shorts: Ollama prompts

The pipeline is a script that does the mechanical work: it runs ffmpeg and faster-whisper, pulls out frames, measures loudness and cuts the clips. The local Ollama model only looks at the material and decides. That gives three prompts, one job each. Use a **vision** model for prompts 1 and 2, such as `qwen2.5vl`, `gemma3` or `llama3.2-vision`. Call it with `format: "json"`.

Flow: **detect layout → score windows → cut clips into `clips/candidates/` → you move the keepers to `clips/approved/` → captions for approved clips only.**

---

## Prompt 1: Layout detection (run once per video)

Script input: 5 frames sampled across the video (10%, 30%, 50%, 70%, 90%).

```
You are checking the screen layout of a Deadlock gameplay recording so a script can crop it into a 9:16 vertical video.

<task>
Look at the frames. Decide whether a facecam (a live camera of a real person) is overlaid on the gameplay, and if so, where.
</task>

<rules>
- A facecam is a rectangle showing a real person's face or upper body, present in the same spot in most frames. Hero portraits, in-game character models, the minimap, the shop or scoreboard are not facecams.
- Report the facecam only if it appears in at least 3 of the 5 frames.
- Coordinates are fractions of the frame (0.0–1.0) from the top-left corner. Approximate is fine; err slightly larger so the face isn't cut off.
- If unsure, set "facecam" to false and explain in "notes". A wrong facecam crop is worse than none.
</rules>

<output>
Return only JSON:
{"facecam": true|false, "region": {"x": 0.0, "y": 0.0, "w": 0.0, "h": 0.0} | null, "frames_seen": 0-5, "notes": "short reason"}
</output>

<example>
{"facecam": true, "region": {"x": 0.76, "y": 0.68, "w": 0.23, "h": 0.30}, "frames_seen": 5, "notes": "Webcam of a person bottom-right in every frame."}
</example>
```

The script then uses a stacked layout (facecam on top, gameplay center-crop below) if `facecam` is true. Otherwise it uses a center-cropped gameplay layout.

---

## Prompt 2: Moment scoring (run per window)

Script input per 15-second window (with 5 s overlap): 4 frames, audio stats, and the transcript for that span.

```
You are a highlight scout for Deadlock, Valve's 6v6 hero shooter / MOBA. The player recording this is named Richard. You are looking at one 15-second window of a long recording and reporting the facts a script uses to score it for a YouTube Short or TikTok. Report only what you can see or hear. Do not invent events. Kills are counted separately from the kill feed, so you don't need to count them.

<images>
Images 1-4 are full gameplay frames from the window, in time order.
Image 5 is the kill feed from the top-left corner of those same 4 moments, in a 2x2 grid. Use it only to understand what happened.
</images>

<downtime>
A frame is downtime if it shows any of these:
- a red "Respawn in: N" box near the bottom of the screen. Richard is dead and the game is showing someone else. It often looks like a fight, but it is not Richard's play.
- the shop: the "Curiosity Shop" sign or the shop menu
- the scoreboard: a large table of hero stats covering the top of the screen
- a dark or grey death screen, or a victory or rank-up screen
Count how many of the 4 frames are downtime.
</downtime>

<angle>
The Shorts that do well have an angle, not just a fight. Pick one only if it is clearly visible or audible; most windows are "none".
- funny: something silly or absurd happens
- fail: someone messes up badly (wastes an ultimate, dies to something dumb, falls off the map)
- greed: going for souls or an objective instead of staying safe, AND it visibly pays off or backfires (Richard dies, nearly dies, or steals it). Simply fighting a Guardian, Walker, Mid Boss or Rift is not greed; that is "none".
- irony: the opposite of what was expected happens
- reaction: a loud or funny voice reaction in the transcript or audio
- experiment: an unusual build, item stack or trick being shown off
- none: an ordinary fight, farming, walking, or anything else
</angle>

<input>
window: {{start_sec}}–{{end_sec}}
audio: {"mean_db": {{mean_db}}, "peak_db": {{peak_db}}, "peak_vs_avg_db": {{peak_vs_match_avg}}}
transcript: "{{transcript_or_empty}}"
</input>

<output>
Return only JSON:
{
  "seen": "at most two sentences: what is literally visible",
  "downtime_frames": 0-4,
  "fighting": true if Richard is fighting enemy heroes (not just troopers or monsters) in the gameplay frames,
  "objective": true if a Guardian, Walker, Mid Boss, Patron or the Hidden King is being attacked or taken during a fight,
  "clutch": true if Richard survives a fight at very low health or wins while outnumbered,
  "angle": "funny | fail | greed | irony | reaction | experiment | none",
  "readable": true if someone watching on a phone could tell what happened, false if it is a blur of effects,
  "excitement": 0-10, your gut feeling of how well this works as a Short,
  "type": "multikill | outplay | ultimate | objective | funny | fail | none",
  "what_happens": "one plain sentence describing the moment",
  "peak_offset_sec": seconds into the window where the action peaks,
  "needs_setup": true if the payoff only makes sense with a few seconds of context before this window,
  "hook": "3-5 words in ALL CAPS about what makes this moment worth watching: the angle, the irony, or the tension. Never a kill count, stats, or a game label, and never wording copied from this prompt. Empty if nothing happens"
}
</output>

<examples>
<example>
{"seen": "Richard's ultimate hits three enemies on a bridge and they go down one after another.", "downtime_frames": 0, "fighting": true, "objective": false, "clutch": false, "angle": "none", "readable": true, "excitement": 8, "type": "multikill", "what_happens": "Richard's ultimate catches three enemies on the bridge.", "peak_offset_sec": 9, "needs_setup": true, "hook": "THEY ALL STOOD TOGETHER"}
</example>
<example>
{"seen": "Richard stops to farm a soul urn while an enemy walks up behind him, then he is shot down.", "downtime_frames": 0, "fighting": true, "objective": false, "clutch": false, "angle": "greed", "readable": true, "excitement": 7, "type": "fail", "what_happens": "Richard gets greedy farming souls and gets punished for it.", "peak_offset_sec": 11, "needs_setup": false, "hook": "ONE MORE SOUL..."}
</example>
<example>
{"seen": "Frame 1 is the scoreboard, frame 2 shows the Curiosity Shop sign, frames 3-4 Richard ziplines.", "downtime_frames": 2, "fighting": false, "objective": false, "clutch": false, "angle": "none", "readable": true, "excitement": 0, "type": "none", "what_happens": "Richard checks the scoreboard, shops, and ziplines back to lane.", "peak_offset_sec": 0, "needs_setup": false, "hook": ""}
</example>
</examples>
```

Script side: kills come from Prompt 4, not from this prompt. The script turns these facts plus loudness into a 1.00–10.00 score (`score_window` in shorts.py), caps it for downtime, merges adjacent windows scoring ≥ 6, pads them (4 s before the peak, 8 s if `needs_setup`, 2 s after), keeps clips 12–30 s long with no overlaps, burns the `hook` onto the clip, and cuts the best 10 to `clips/candidates/<recording>/`. The rules behind this are in `clip-rules.md`.

---

## Prompt 3: Captions (run only on clips in `clips/approved/`)

Script input: the clip's scorer JSON plus its transcript. A text-only model works here.

```
You write post captions for YouTube Shorts and TikTok of Deadlock (Valve's hero shooter) gameplay. The creator has already chosen this clip. Your job is to make people stop scrolling and watch to the end.

<clip>
what happens: {{what_happens}}
type: {{type}}
transcript: "{{transcript_or_empty}}"
</clip>

<instructions>
1. Hook text: the on-screen text for the first 2 seconds, 3-5 words in ALL CAPS, which names the angle, the irony or the tension without spoiling the payoff. Never a kill count, stats or a game label, and never wording copied from this prompt.
2. Title: under 60 characters. Include one word in ALL CAPS or a number. At most one hashtag in the title, and only #deadlock. No clickbait the clip doesn't deliver.
3. Description: 1-2 short sentences in a casual gamer voice. Quote the transcript if a line is funny.
4. Hashtags for the description: 4-6, always including #deadlock, then a mix of broad tags (#gaming, #shorts) and specific ones (the hero name only if it's stated in the input).
Only describe what's in the input. Don't name heroes, items or events that aren't mentioned.
</instructions>

<output>
Return only JSON:
{"hook": "", "title": "", "description": "", "hashtags": []}
</output>

<example>
{"hook": "THEY THOUGHT IT WAS 3V1", "title": "One ult, THREE kills #deadlock", "description": "Bridge fight went exactly as planned (it did not).", "hashtags": ["#deadlock", "#deadlockgame", "#gaming", "#shorts", "#valve"]}
</example>
```

---

## Prompt 4: Kill feed reader (run on every window)

Script input: the kill feed (the top-left corner of the screen) at the window's 4 moments, as 4 separate images in time order. The model only copies what it reads; the script does the counting, because models count badly, and uses the image number to time each kill (a row first seen in image 3 happened between moments 2 and 3). A kill is a row with Richard on the left; a death is Richard on the right; objectives, soul bags, revives and repeats are dropped by the script.

```
Look only at the text in these 4 images. They show the kill feed of the video game Deadlock at 4 moments, in time order: image 1 is the earliest, image 4 the latest.

Each row has a name on the left (with small hero icons and a soul amount such as $ 774 under it: ignore those), an arrow icon, then a name or a label on the right. Copy every row you can read in every image, exactly as written: the left side as "left", the right side as "right", and the image number as "image". The same row usually appears in several images; copy it once for each image it appears in. If the right side is a label such as SOUL BAG, REVIVED! or RIFT SECURED!, copy the label as "right".

Return only JSON:
{"entries": [{"image": 1, "left": "", "right": ""}]}

If you can't read any rows, return {"entries": []}.
```

---

## Prompt 5: Match clock (for splitting a recording into full games)

Script input: the top-centre of one frame, sampled every 30 s. The script finds where the clock jumps back to a low value; that's where a new match starts. Menus and loading screens have no clock, or show 0:00.

```
This image is the top-centre of a frame from the video game Deadlock. During a match, a small dark box there shows the match clock as minutes:seconds, for example 10:08 or 38:28.

Read the clock exactly. If there is no clock in the image, answer null.

Return only JSON:
{"clock": "mm:ss" or null}
```

---

## Prompt 6: Full-game video text (run once per edited full game)

Script input: facts the script worked out from the match: Richard's kills and deaths from the kill feed, the biggest moments with their times in the edited video, and the chapter times (fixed by the script, after the cuts). The model only names things. The style comes from `fullgame-style.md` (Lomein and Zerggy).

```
You write the YouTube title, description and chapter names for a full Deadlock match video. The player is Richard. The video is one whole match, condensed, with the boring parts cut.

<facts>
Richard's kills: {{kills}}, deaths: {{deaths}}
Biggest moments, with their time in the video:
{{moments}}
Chapters (the times are fixed; you only name them):
{{chapters}}
Titles already used for other games from this session (write a different one): {{used_titles}}
</facts>

<instructions>
1. Title: under 70 characters. A claim about the match, the play or the outcome, with one word in ALL CAPS, the way popular Deadlock channels title their full-match videos. No clickbait the video doesn't deliver. Don't name a hero, item or result unless it's in the facts.
2. Description: 2-3 short sentences in a casual gamer voice.
3. Chapter names: one short name (2-5 words) for each chapter, in order, based on what happens around that time.
4. Thumbnail text: 1-3 words in ALL CAPS.
</instructions>

<output>
Return only JSON:
{"title": "", "description": "", "chapters": ["one name per chapter"], "thumbnail_text": ""}
</output>
```

---

## Prompt 7: Health reader (run at each of Richard's kills)

Script input: the health readout from the bottom-left of the HUD, cropped from the frame at the moment of the kill. The script divides the two numbers; at 30% health or less, the kill counts as a clutch (a low-health kill is worth more). This replaced the scoring model's own `clutch` guess for kill windows, which called a full-health kill "low on health".

```
This image is the health readout from the video game Deadlock: a large number (current health) with a smaller number after a slash under it (maximum health), for example 799 and / 1416.

Read both numbers exactly. Ignore small numbers with a + or - sign in front of them (healing and damage) and the small number with a decimal point in the top corner, such as 87.9 (that is stamina, not health). If there is no health readout in the image, answer null for both.

Return only JSON:
{"health": number or null, "max_health": number or null}
```

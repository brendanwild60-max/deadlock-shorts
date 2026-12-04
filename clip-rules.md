# Deadlock Shorts: what the high performers have in common

Research done 2026-12-03 on YouTube. Shorts posted 2026-11-03 to 2026-12-03 found through 8 searches ("deadlock", "deadlock outplay", "deadlock clutch", "deadlock highlights", "deadlock gameplay shorts", "deadlock multikill", "deadlock clip", "deadlock funny"): 166 Shorts found, 107 posted in the last 30 days. 13 were studied frame by frame (5 frames each: first frame, 2-3 s, middle, end).

Limits: search results are YouTube's own ranking, not every Short. Views depend heavily on channel size, which this doesn't control for. 107 videos is a small sample, so the numbers are correlations, not proof.

## The big finding

**Raw gameplay highlights are not what wins.** Of the top 10 Deadlock Shorts this month, only 1 is a plain gameplay clip:

| Views | Short | What it is |
|---|---|---|
| 2.3M | LEAVE REM ALONE, DRIFTER | animated meme |
| 1.5M | Charlie, What Wraith Build Are You Using? | streamer facecam + gameplay |
| 1.5M | Dynamo & Drifter | hero voice-line interaction |
| 1.3M | Paige & Drifter | hero voice-line interaction |
| 1.3M | The Abrams Of All Time | **gameplay** (a funny moment, with a meme edit) |
| 1.2M | Deadlock's Character Names Are Funny | commentary |
| 939K | Mirage has BEEF with Drifter | hero voice-line interaction |

The best pure gameplay clips this month: "The Abrams Of All Time" (1.3M), "THE best Rem player" (541K), "10,000 Stacks on Drifter" (468K), "Greed is a sin" (440K). Ordinary kill clips ("Apollo Triple Kill at 43 HP" 44K, "3 vs Shiv" 61K, "This was an INSANE CLUTCH" 32K) sit far below.

**What separates the gameplay clips that worked from the ones that didn't is an angle, not the size of the play.** The winners are a joke, a story, a consequence or an experiment. The losers are "here is a fight".

## Rules

### Picking the moment
1. **Pick moments with an angle, not just kills.** Funny, greedy, a fail, an irony, a reaction, or a consequence ("Greed is a sin": greedy farming, then death). A triple kill on its own is the weakest kind of winner.
2. **The payoff must be readable on a phone.** Clips where the action is a blur of ability effects (the "INSANE CLUTCH" clip) or tiny in a letterboxed band (the "43 HP TRIPLE KILL" clip) underperformed. One clear subject, one clear outcome.
3. **Downtime is never the clip.** No shop, scoreboard, respawn or menu frames in the body of a clip. A victory screen is fine as the last 1-2 s (the Rem clip ends on "Victory").

### Length and pacing
4. **Aim for 12-30 s.** 70% of the top quarter are 30 s or shorter (median 24 s). Viral gameplay clips run 13 s ("Greed is a sin"), 26 s (Rem) and 38 s (Abrams). Go past 30 s only if there's commentary carrying it.
5. **Start on the action or on a hook card. Never on a zoomed HUD or a walk-up.** The weak "INSANE CLUTCH" clip opens on a close-up of hero portraits.
6. **End 1-2 s after the payoff.** The winners cut right after the punchline (the soul counter, the "Victory" screen, the meme reaction).

### On-screen text
7. **Put a hook in the first frame.** Either a bold title card over the hero ("DRIFTER / 10,000 / STACKS") or a fixed one-line banner that stays the whole clip ("GREED IS A SIN"). 3-5 words, all caps, big, top third of the screen.
8. **The hook names the angle, not the stats.** "GREED IS A SIN" beat "43 HP TRIPLE KILL". Tease the irony or the joke; don't announce the kill count.
9. **If there's talking, caption it word by word**, big and centred (Rem clip, Drifter stacks clip, Charlie clip). Silent gameplay needs the hook text to do the job alone.

### Layout
10. **Full-height vertical crop of the gameplay, character centred** (Abrams, Rem, Drifter). A small 16:9 band with blank space above and below reads as low effort and makes the action tiny.
11. **Facecam on top only when the person's reaction is part of the joke** (Charlie clip). Otherwise leave it out.
12. **A credit or handle line is normal and doesn't hurt** ("CREDIT: twitch/SUGARFREE", "abelvii"). Keep it small, at the top.
13. **A light meme edit at the payoff helps** (Abrams clip ends with a meme dialogue box overlaid). Optional, done by hand.

### Title and tags
14. **Titles with a word in ALL CAPS or a number do better:** 37% of the top quarter have an all-caps word (19% of the bottom); 22% have a number (11% of the bottom). Examples: "THE best Rem player", "10,000 Stacks on Drifter", "NO WAY VINDICTA...".
15. **Don't stuff hashtags into the title.** 3+ hashtags in the title: 44% of the bottom quarter, 22% of the top. Use `#deadlock` once; put other tags in the description.
16. **A hero name in the title isn't an advantage by itself** (22% of the top vs 30% of the bottom). It helps only when the title is about that hero's moment.

## How the pipeline applies these (since 2026-12-03)

| Rule | Where | What it does now |
|---|---|---|
| 1, angle over kills | Prompt 2 + `score_window` | The model tags an `angle` (funny, fail, greed, irony, reaction, experiment, or none). A fight with an angle gets +1.5, and dying in it isn't penalised, but only when something happens to Richard (a kill or a death) or the model rates it 8+ excitement; plain objective fights used to be tagged "greed". An angle alone, with no fight, tops out at 4.5, so it can't become a clip by itself. |
| kills (accuracy) | Prompt 4 + `count_feed` | The model only copies the kill-feed rows; the script counts Richard's kills (deduped by victim), deaths and other kills, and drops objectives, soul bags, revives and soul amounts. |
| 2, readable | Prompt 2 + `score_window` | `readable: false` costs 1 point. |
| 3, no downtime | `score_window` | Downtime cap: 1 downtime frame caps the score at 5, 2 or more at 3. |
| 4, 12-30 s | `MIN_LEN`/`MAX_LEN` | 12-30 s. |
| 5-6, start on action, end 1-2 s after | `plan_clips` | 4 s before the peak (8 s if it needs setup), 2 s after; the shorter minimum means less dead lead-in. |
| 7-8, hook | Prompt 2 `hook`, `pick_hook` + `cut` | 3-5 words in ALL CAPS, burned in as a banner across the whole clip, just under the HUD portraits, sized to fit. A hook copied from `prompts.md` or this file, made of a game label (RIFT SECURED!), or longer than 5 words is rewritten with Prompt 3; every clip gets one. |
| 9, captions | `cut` | Word-by-word captions from the transcript, 3 words at a time, only when a clip has real talking (1.2+ words per second). |
| 10, full-height crop | `ZOOM` | `ZOOM = 1.0` (full height). Set it to 1.3 for the earlier zoomed-out look. |
| 14-15, title | Prompt 3 | An ALL-CAPS word or a number, at most one hashtag (#deadlock) in the title; 4-6 hashtags for the description. |

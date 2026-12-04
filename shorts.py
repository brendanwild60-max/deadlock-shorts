"""Deadlock recording -> 9:16 short clips. Ollama decides, this script does the work.

  python shorts.py run [--folder A:\\gameplay]   # everything, for every new video in the folder
  python shorts.py scan VIDEO [--start S] [--duration D] [--top N]
  python shorts.py games VIDEO
  python shorts.py edit VIDEO                    # its full games -> EDITED-fullgames (fullgames.py)
  python shorts.py captions
  python shorts.py monitor
  python shorts.py selftest
"""
import argparse, base64, glob, json, os, re, shutil, subprocess, sys, time, urllib.request, wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
PROMPTS = ROOT / "prompts.md"
CANDIDATES = ROOT / "clips" / "candidates"
FULL_GAMES = ROOT / "full games"
APPROVED = ROOT / "clips" / "approved"
WORK = ROOT / "work"
SIDECARS = WORK / "sidecars"  # scorer output per clip, read by the captions command
OLLAMA = "http://127.0.0.1:11434/api/chat"  # not "localhost": IPv6 attempts can hang for minutes on Windows

WIN, STEP = 15.0, 10.0            # 15 s windows, 5 s overlap
HOT = 6.0                         # windows scoring >= HOT can become clips (about one kill by Richard); --top keeps the best
PRE, PRE_SETUP, POST = 4.0, 8.0, 2.0
POST_KILL = 3.0  # after the last kill: 2 s plus the kill-time estimate's 1-2 s uncertainty
CLUTCH_HP, CLUTCH_LEAD = 0.30, 10.0  # a kill at 30% health or less is a clutch; its clip opens 10 s before (the build-up)
MIN_LEN, MAX_LEN = 8.0, 30.0        # clip-rules.md rule 4 (up to 30 s), tool-rules.md rule 9 (quick plays stay quick)
OUT_W, OUT_H = 1080, 1920
ZOOM = 1.0                        # clip-rules.md rule 10: full-height crop. >1 zooms out (1.3 = wider view, blurred fill above/below)


# ---------- helpers ----------

def load_prompts():
    blocks = re.findall(r"```\n(.*?)```", PROMPTS.read_text(encoding="utf-8"), re.S)
    if len(blocks) < 7:
        sys.exit(f"{PROMPTS} must contain 7 fenced prompt blocks, found {len(blocks)}")
    return blocks[:7]  # layout, scoring, captions, kill feed, match clock, full-game text, health


def fill(template, **values):
    for k, v in values.items():
        template = template.replace("{{" + k + "}}", str(v))
    return template


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def ollama_json(model, prompt, images=()):
    """Call Ollama with format=json; retry once if the reply isn't a JSON object."""
    msg = {"role": "user", "content": prompt}
    if images:
        msg["images"] = [base64.b64encode(Path(p).read_bytes()).decode() for p in images]
    for attempt in (1, 2):
        # num_predict stops a repetition loop fast; the retry is warmer so it doesn't repeat the same loop
        body = json.dumps({"model": model, "messages": [msg], "format": "json", "stream": False,
                           "think": False,  # thinking models otherwise spend num_predict before writing the JSON
                           "options": {"temperature": 0 if attempt == 1 else 0.6, "num_ctx": 8192,
                                       "num_predict": 600}}).encode()
        req = urllib.request.Request(OLLAMA, body, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                text = json.loads(r.read())["message"]["content"]
        except urllib.error.HTTPError as e:  # Ollama can 500 when its runner crashes; it restarts on the next call
            print(f"  Ollama error {e.code} (attempt {attempt})")
            continue
        try:
            out = json.loads(text)
            if isinstance(out, dict):
                return out
        except json.JSONDecodeError:
            pass
        print(f"  invalid JSON from model (attempt {attempt}): {text[:120]!r}")
    return None


def frame(video, t, path):
    if not path.exists():
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video),
             "-frames:v", "1", "-vf", "scale=640:-2", "-q:v", "4", str(path)])
    return path


def killfeed(video, times, path):
    """Top-left kill feed at full resolution from 4 moments, as one 2x2 image (unreadable in the 640 px frames)."""
    if not path.exists():
        crop = "crop=iw*0.22:ih*0.30:0:ih*0.17"
        inputs = [x for t in times for x in ("-ss", f"{t:.2f}", "-i", str(video))]
        run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
             "".join(f"[{i}]{crop}[k{i}];" for i in range(4)) + "[k0][k1][k2][k3]xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0",
             "-frames:v", "1", "-q:v", "3", str(path)])
    return path


OFFSETS = (0.125, 0.375, 0.625, 0.875)  # where in a window its 4 moments are sampled
FEED_V = 2  # Prompt 4 version stored with each window's feed; an older one is re-read from the cached images


def kf_tiles(grid):
    """The 2x2 kill-feed grid as 4 images in time order, so the image number tells the model which moment it is."""
    out = []
    for i, (x, y) in enumerate((("0", "0"), ("iw/2", "0"), ("0", "ih/2"), ("iw/2", "ih/2")), 1):
        tile = grid.with_name(f"{grid.stem}{i}.jpg")
        if not tile.exists():
            run(["ffmpeg", "-v", "error", "-y", "-i", str(grid), "-vf", f"crop=iw/2:ih/2:{x}:{y}", "-q:v", "3", str(tile)])
        out.append(tile)
    return out


def fix_max_health(v):
    """The slash before max health is often read as a leading 1 (/ 3672 -> 13672)."""
    try:
        v = int(float(v))
    except (TypeError, ValueError):
        return None
    return int(str(v)[1:]) if v > 9999 and str(v).startswith("1") else v


def health_ratio(readings):
    """Median of current/max over a few reads around the kill; a single hallucinated read (879 for 2005) can't flip it."""
    ratios = []
    for r in readings:
        try:
            h, m = int(float(r.get("health"))), fix_max_health(r.get("max_health"))
        except (TypeError, ValueError, AttributeError):
            continue
        if m and 0 < h <= m:
            ratios.append(h / m)
    return round(sorted(ratios)[(len(ratios) - 1) // 2], 3) if ratios else None  # even count: the lower middle


def respawn_box(frame):
    """True if the red "Respawn in: N" box (Richard is dead, the game shows a teammate) is on this frame. Measured on
    Nov 21: dead frames score about 0.86 red in that spot, alive ones 0-0.11; the model's downtime count missed some."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(frame), "-vf", "crop=iw*0.11:ih*0.04:iw*0.422:ih*0.74,scale=48:8",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    if not raw:
        return False
    a = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(int)
    r, g, b = a[:, 0], a[:, 1], a[:, 2]
    return float(np.mean((r > 170) & (g < 120) & (b < 140) & (r - g > 80))) >= 0.3


def health_at_kills(video, kills, work, model, p_health):
    """Richard's health ratio at each kill (Prompt 7 on the HUD readout, 3 reads), cached in work/health.json."""
    cache_f = work / "health.json"
    cache = json.loads(cache_f.read_text()) if cache_f.exists() else {}
    for k in kills:
        if f"{k:.1f}" in cache:
            continue
        reads = []
        for dt in (-0.8, -0.3, 0.2):
            img = work / "frames" / f"hp_{k + dt:.1f}.jpg"
            if not img.exists():
                run(["ffmpeg", "-v", "error", "-y", "-ss", f"{k + dt:.2f}", "-i", str(video), "-frames:v", "1",
                     "-vf", "crop=iw*0.14:ih*0.16:iw*0.20:ih*0.60,scale=-2:240", "-q:v", "3", str(img)])
            reads.append(ollama_json(model, p_health, [img]) or {})
        cache[f"{k:.1f}"] = {"reads": reads, "ratio": health_ratio(reads)}
        cache_f.write_text(json.dumps(cache, indent=1))
    return {k: cache[f"{k:.1f}"]["ratio"] for k in kills}


def kill_times(windows):
    """Times of Richard's kills from the kill-feed rows: a row first seen at a moment happened in the ~3.75 s before
    it, so the kill is put 1.5 s before the first sighting (checked against 1-second ground truth: within about 1-2 s).
    The same victim seen again within 20 s (overlapping windows, misread names) is the same kill."""
    seen = []  # (time first seen, victim)
    for w in windows:
        if w.get("feed_v") != FEED_V:
            continue
        for r in w.get("feed") or []:
            if not isinstance(r, dict) or not str(r.get("image", "")).isdigit() or not 1 <= int(r["image"]) <= 4:
                continue
            c = count_feed([r])
            if c["richard_kills"] == 1:
                t = w["start"] + OFFSETS[int(r["image"]) - 1] * (w["end"] - w["start"])
                seen.append((t, re.sub(r"[^A-Z0-9]", "", str(r.get("right", "")).upper())))
    import difflib  # a player can't die twice within 20 s, so near-same names inside that span are one kill (KINO/KIND)
    kills = []
    for t, v in sorted(seen):
        if not any(abs(k[0] + 1.5 - t) <= 20 and (v in k[1] or k[1] in v or difflib.SequenceMatcher(None, v, k[1]).ratio() >= 0.6)
                   for k in kills):
            kills.append((t - 1.5, v))
    return [round(t, 1) for t, _ in kills]


def duration(video):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(video)], capture_output=True, text=True, check=True)
    return float(out.stdout)


# ---------- audio ----------

def extract_audio(video, start, dur, track, wav):
    if not wav.exists():
        run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-t", str(dur), "-i", str(video),
             "-map", f"0:a:{track}", "-ac", "1", "-ar", "16000", str(wav)])


def loudness_blocks(wav, block=0.5):
    """RMS dB per 0.5 s block (index i covers [i*block, (i+1)*block) from segment start)."""
    with wave.open(str(wav)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        n = int(w.getframerate() * block)
    x = x[: len(x) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1e-9)


def transcribe(wav, cache, model_size):
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    from faster_whisper import WhisperModel
    words = None
    for device, ctype in (("cuda", "float16"), ("cpu", "int8")):
        try:
            m = WhisperModel(model_size, device=device, compute_type=ctype)
            segs, _ = m.transcribe(str(wav), word_timestamps=True, vad_filter=True)
            words = [{"t": w.start, "e": w.end, "w": w.word} for s in segs for w in s.words]
            print(f"  whisper {model_size} on {device}: {len(words)} words")
            break
        except Exception as e:  # missing CUDA DLLs etc. -> fall back to CPU
            print(f"  whisper on {device} failed ({e}); trying next")
    cache.write_text(json.dumps(words), encoding="utf-8")
    return words


def text_between(words, a, b):
    return "".join(w["w"] for w in words if a <= w["t"] < b).strip().replace('"', "'")


# ---------- clip planning (pure, self-tested) ----------

def cap_downtime(score, downtime_frames):
    """Shop/scoreboard/respawn/death frames: 1 of 4 caps the score at 5, 2 or more at 3."""
    try:
        n = int(downtime_frames or 0)
    except (TypeError, ValueError):
        n = 0
    return min(score, 3) if n >= 2 else min(score, 5) if n == 1 else score


PLAYER = "RICHAR"  # name prefix in the kill feed; a prefix tolerates misreads like RICHARO
OBJECTIVES = ("GUARDIAN", "WALKER", "MIDBOSS", "PATRON", "SHRINE", "BASE")
NOT_KILLS = OBJECTIVES + ("SOULBAG", "REVIVED", "RETURNED", "STOLEN", "RIFT", "URN", "TROOPER")
ANGLES = ("funny", "fail", "greed", "irony", "reaction", "experiment")


def count_feed(entries):
    """Prompt 4's transcribed kill-feed rows -> counts. The model copies, the script counts (models count badly).
    Richard's kills are deduped on the victim (a misread killer name in one moment can't double-count);
    objectives, soul bags, revives, soul amounts and rows without a victim are not kills. feed_objective means
    Richard himself took an objective (anyone else's objective elsewhere on the map isn't his play)."""
    import difflib
    norm = lambda s: re.sub(r"[^A-Z0-9]", "", str(s or "").upper())

    same = lambda n, m: n in m or m in n or difflib.SequenceMatcher(None, n, m).ratio() >= 0.8

    def add(names, n):  # the same victim read slightly differently in two moments (TIMIPK / TIMIRPK, G DONG / DONG) is one
        if not any(same(n, m) for m in names):
            names.add(n)
    kill_rows, death_rows, objective = [], [], False
    kills, deaths, others = set(), set(), set()
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict):
            continue
        left, right = norm(e.get("left")), norm(e.get("right"))
        if not left or not re.search(r"[A-Z]", right):  # no victim, or a soul amount like "$ 2,000"
            continue
        if any(k in right for k in NOT_KILLS) or left.startswith("TROOPER") and not right.startswith(PLAYER):
            objective = objective or left.startswith(PLAYER) and any(k in right for k in OBJECTIVES)  # Richard's only
            continue
        if left.startswith(PLAYER):
            kill_rows.append(right)
        elif right.startswith(PLAYER):
            death_rows.append(left)
        else:
            add(others, right)
    # a row read backwards in one moment (BIG PETE -> RICHARD among two RICHARD -> BIG PETE): the majority wins
    for n in kill_rows:
        if sum(same(n, d) for d in death_rows) <= sum(same(n, k) for k in kill_rows):
            add(kills, n)
    for n in death_rows:
        if sum(same(n, k) for k in kill_rows) <= sum(same(n, d) for d in death_rows):
            add(deaths, n)
    return {"richard_kills": len(kills), "richard_deaths": min(len(deaths), 1), "other_kills": len(others),
            "feed_objective": objective}


def score_window(o):
    """1.00-10.00 from the facts (the model reads well but does arithmetic badly). Rules in clip-rules.md and
    tool-rules.md. Fight base 4 (no fight: 1-4.5), +1.5 per Richard kill (max 4), or +2.5 per kill in a clutch
    (low health / outnumbered makes a kill worth more, not just add a flat bonus), +1 streak bonus for 2+ kills in
    the window, +0.4 per other kill (max 4), +1 objective, +0.75 clutch with no kill, +1.5 for an angle (funny,
    fail, greed...), -1 if unreadable, -1 if Richard died with no kill and no angle, +0.75 for loudness, +-0.75
    from the model's gut excitement; then the downtime cap."""
    def num(k, hi):
        try:
            return min(max(float(o.get(k) or 0), 0), hi)
        except (TypeError, ValueError):
            return 0.0
    yes = lambda k: str(o.get(k)).lower() == "true"
    rk, exc = num("richard_kills", 4), num("excitement", 10)
    # an angle only counts when something happens to Richard (a kill or a death) or it's a standout moment;
    # otherwise the model tags plain objective fights as "greed" (51 of 640 windows on Nov 21)
    angle = (str(o.get("angle", "")).lower().strip() in ANGLES
             and (num("richard_kills", 4) or num("richard_deaths", 5) or num("excitement", 10) >= 8))
    try:
        loud = min(max(float(o.get("audio", {}).get("peak_vs_avg_db", 0)) / 10, 0), 1)
    except (TypeError, ValueError):
        loud = 0.0
    if yes("fighting") or rk:
        clutch = yes("clutch")
        s = (4 + (2.5 if clutch else 1.5) * rk + (rk >= 2) + 0.4 * num("other_kills", 4)
             + (yes("objective") or yes("feed_objective")) + 0.75 * (clutch and not rk) + 1.5 * angle
             - (1 if num("richard_deaths", 5) and not rk and not angle else 0) + 0.75 * loud + (exc - 5) * 0.15)
    else:  # no fight: an angle helps, but can't make it a clip (max 4.5) on its own
        s = 1 + 0.2 * exc + 0.5 * loud + 1.0 * angle
    s -= str(o.get("readable")).lower() == "false"
    dt = max(num("downtime_frames", 4), num("dead_frames", 4))  # the model's count, or the measured "Respawn in" box
    return round(max(1.0, cap_downtime(min(max(s, 1.0), 10.0), dt)), 2)


TRIGGERS = ("clip that", "clip it", "clip this", "save that", "save clip")
TRIGGER_SCORE, TRIGGER_LEAD = 9.5, 25.0  # the player asked for it: rank it near the top, cover the 25 s before


def find_triggers(words):
    """(time, phrase) where the transcript says "clip that" etc. (tool-rules.md rule 5)."""
    norm = [re.sub(r"[^a-z]", "", str(w["w"]).lower()) for w in words]
    out = []
    for i in range(len(words) - 1):
        phrase = f"{norm[i]} {norm[i + 1]}"
        if phrase in TRIGGERS and (not out or words[i]["t"] - out[-1][0] > 10):
            out.append((words[i + 1]["e"], phrase))
    return out


def plan_clips(windows, seg_start, seg_end, top=10, triggers=(), kills=()):
    """windows: dicts with start, end, score, peak_offset_sec, needs_setup (sorted by start).
    triggers: (time, phrase) from find_triggers; each becomes a clip of the TRIGGER_LEAD s before it.
    kills: Richard's kill times from kill_times; a clip with kills is cut around them (PRE before the first, POST after
    the last) instead of around the model's guessed peak, which put kills at the very end or cut a double kill in half.
    Returns non-overlapping [start, end] clips of MIN_LEN..MAX_LEN s, best score first."""
    groups, cur = [], []
    for w in sorted(windows, key=lambda w: w["start"]):
        if w["score"] < HOT:
            continue
        if cur and w["start"] > cur[-1]["end"]:
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)

    def peak(w):
        return w["start"] + min(max(float(w.get("peak_offset_sec") or 0), 0), w["end"] - w["start"])

    clips = []
    for g in groups:
        best = max(g, key=lambda w: w["score"])
        lead = PRE_SETUP if best.get("needs_setup") else PRE
        if any(str(w.get("clutch")).lower() == "true" and w.get("health_at_kill") is not None for w in g):
            lead = max(lead, CLUTCH_LEAD)  # a measured low-health kill: show the build-up
        ks = [t for t in kills if g[0]["start"] - 1 <= t <= g[-1]["end"]]
        if ks:  # cut around the real kill times; the moment the best window peaks is its nearest kill
            start, end = min(ks) - lead, max(ks) + POST_KILL
            anchor = min(ks, key=lambda t: abs(t - (best["start"] + best["end"]) / 2))
        else:
            start = peak(g[0]) - (PRE_SETUP if g[0].get("needs_setup") else PRE)
            end = peak(g[-1]) + POST
            anchor = peak(best)
        if end - start > MAX_LEN:  # keep MAX_LEN s around the best moment
            start = max(start, anchor - lead - 10)
            end = min(end, start + MAX_LEN)
        if end - start < MIN_LEN:  # too short: 60% of the extra before the action, 40% after (peak near 70%)
            d = MIN_LEN - (end - start)
            start, end = start - 0.6 * d, end + 0.4 * d
        end = min(end, seg_end)
        start = max(seg_start, min(start, end - MIN_LEN))
        end = min(seg_end, max(end, start + MIN_LEN))
        # streak across windows: Richard's kills over the whole clip (by victim) beyond what the best window has
        rows = [r for w in g for r in (w.get("feed") or []) if isinstance(r, dict)]
        streak = max(0, count_feed(rows)["richard_kills"] - count_feed(best.get("feed"))["richard_kills"])
        if end - start >= MIN_LEN - 0.01:
            clips.append({"start": round(start, 2), "end": round(end, 2), "score": round(min(10.0, best["score"] + streak), 2),
                          "best": best, "windows": g})
    for t, phrase in triggers:
        start, end = max(seg_start, t - TRIGGER_LEAD), min(seg_end, t + 1.0)
        inside = [w for w in windows if w["start"] < end and w["end"] > start]
        best = max(inside, key=lambda w: w["score"], default={})
        clips.append({"start": round(start, 2), "end": round(end, 2), "score": TRIGGER_SCORE,
                      "best": {**best, "trigger": phrase, "score": TRIGGER_SCORE,
                               "what_happens": best.get("what_happens") or f'Richard said "{phrase}"'},
                      "windows": inside})

    kept = []
    for c in sorted(clips, key=lambda c: (-c["score"], -c["best"].get("audio", {}).get("peak_vs_avg_db", 0))):  # ties: louder first
        if all(c["end"] <= k["start"] or c["start"] >= k["end"] for k in kept):
            kept.append(c)
    return kept[:top]


def selftest():
    W = lambda s, sc, pk=7, setup=False: {"start": s, "end": s + WIN, "score": sc,
                                          "peak_offset_sec": pk, "needs_setup": setup}
    assert (MIN_LEN, MAX_LEN) == (8.0, 30.0)  # the numbers below assume these
    # nothing hot -> no clips
    assert plan_clips([W(0, 3), W(10, 5)], 0, 600) == []
    # single hot window: peak 107, pad 4 before / 2 after = 6 s, stretched to 8 s split 60/40 (peak at 65%)
    c, = plan_clips([W(100, 8)], 0, 600)
    assert (c["start"], c["end"]) == (101.8, 109.8), c
    # needs_setup pads 8 s before the peak instead of 4 (10 s, no stretch needed)
    c, = plan_clips([W(100, 8, setup=True)], 0, 600)
    assert (c["start"], c["end"]) == (99, 109), c
    # adjacent overlapping hot windows merge (peaks 102-133 = 37 s) and are capped at 30 s around the best (113)
    c, = plan_clips([W(100, 8, pk=2), W(110, 9, pk=3), W(120, 7, pk=13)], 0, 600)
    assert (c["start"], c["end"], c["score"]) == (99, 129, 9), c
    # a gap (cold window between) gives two clips, best score first
    cs = plan_clips([W(100, 7), W(110, 2), W(120, 2), W(130, 9)], 0, 600)
    assert [x["score"] for x in cs] == [9, 7] and cs[0]["start"] >= cs[1]["end"], cs
    # overlapping clips: the lower-scoring one is dropped
    cs = plan_clips([W(100, 7, pk=14), W(120, 9, pk=0)], 0, 600)  # gap at 115-120 -> 2 groups
    assert len(cs) == 1 and cs[0]["score"] == 9, cs
    # long hot run is capped at 60 s and contains the best peak
    run_ = [W(s, 7) for s in range(0, 200, 10)]
    run_[10]["score"] = 10
    c, = plan_clips(run_, 0, 600)
    assert c["end"] - c["start"] <= MAX_LEN and c["start"] <= 107 <= c["end"], c
    # clamped to the scanned segment
    c, = plan_clips([W(0, 8, pk=0)], 0, 600)
    assert c["start"] == 0 and c["end"] == 8, c
    c, = plan_clips([W(590, 8, pk=10)], 0, 600)
    assert c["end"] <= 600 and c["end"] - c["start"] >= MIN_LEN, c
    # top N
    assert len(plan_clips([W(s, 8) for s in range(0, 600, 100)], 0, 600, top=3)) == 3
    # streak across windows: kills in neighbouring windows (different victims) add +1 each beyond the best window's
    k = lambda *v: [{"left": "RICHARD", "right": x} for x in v]
    c, = plan_clips([{**W(100, 8), "feed": k("A")}, {**W(110, 7.5), "feed": k("A", "B")}], 0, 600)
    assert c["score"] == 9.0, c
    # "clip that": a clip of the 25 s before, ranked high, taking the best overlapping window's details
    cs = plan_clips([W(100, 8), {**W(300, 5), "hook": "WAIT FOR IT"}], 0, 600, triggers=[(310.0, "clip that")])
    assert (cs[0]["start"], cs[0]["end"], cs[0]["score"]) == (285, 311, TRIGGER_SCORE) and cs[0]["best"]["hook"] == "WAIT FOR IT", cs
    w_ = [{"w": x, "t": i, "e": i + 0.5} for i, x in enumerate([" Oh", " CLIP", " that!", " nice", " clip", " it", " lol"])]
    assert find_triggers(w_) == [(2.5, "clip that")]  # a second trigger within 10 s is the same request
    assert find_triggers([]) == []
    # downtime cap
    assert [cap_downtime(9, d) for d in (0, None, "x", 1, 2, 4)] == [9, 9, 9, 5, 3, 3]
    assert cap_downtime(2, 1) == 2
    # score_window: facts -> 1.00-10.00
    F = lambda **k: score_window({"fighting": True, "excitement": 5, "audio": {"peak_vs_avg_db": 0}, **k})
    assert score_window({"fighting": False, "excitement": 0, "audio": {"peak_vs_avg_db": 0}}) == 1.0
    assert [F(), F(richard_kills=1), F(richard_kills=2), F(richard_kills=3)] == [4.0, 5.5, 8.0, 9.5]  # 2+: streak +1
    assert F(clutch=True) == 4.75 and F(clutch=True, richard_kills=1) == 6.5  # a clutch kill is worth 2.5, not 1.5
    assert F(richard_kills=4, objective=True, clutch="true", excitement=10, audio={"peak_vs_avg_db": 12}) == 10.0
    assert F(richard_deaths=1) == 3.0 and F(richard_deaths=1, richard_kills=1) == 5.5
    assert F(richard_kills=3, downtime_frames=1) == 5.0 and F(richard_kills=3, downtime_frames=2) == 3.0
    assert F(richard_kills="x", other_kills=None, excitement="?", audio={}) == 3.25
    assert score_window({}) == 1.0  # model failed
    # angle beats a plain fight; alone (no fight) it can't reach a clip; unreadable costs 1
    assert F(angle="fail", richard_kills=1) == 7.0 and F(angle="none") == 4.0 and F(angle="nonsense") == 4.0
    # an angle with nothing happening to Richard doesn't count (plain objective fights tagged "greed") unless 8+ excitement
    assert F(angle="greed") == 4.0 and F(angle="greed", excitement=8) == 5.95
    assert F(angle="greed", richard_deaths=1) == 5.5  # dying to greed is the content, no death penalty
    assert score_window({"angle": "funny", "excitement": 10, "audio": {"peak_vs_avg_db": 10}}) == 4.5 < HOT
    assert F(readable=False) == 3.0 and F(readable="true") == 4.0
    # kill feed counting: the two windows that fooled the old check (Nov 21 5940 s, Nov 22 3440 s)
    E = lambda *rows: [{"left": l, "right": r} for l, r in rows]
    assert count_feed(E(("RICHARD", "SHLOBBERT"), ("U FKN SUCK", "REVIVED!"), ("RICHARD", "REVIVED!"),
                        ("RICHARD", "SHLOBBERT"), ("ZACHA PRIME", "MR. 1000 YEARS"), ("GASSY LABUBU", "1,010 SOUL BAG"),
                        ("PESC", '"IT\'S JUST A GAME"'))) == {"richard_kills": 1, "richard_deaths": 0, "other_kills": 2,
                                                             "feed_objective": False}
    assert count_feed(E(("SUGANDEESE", "WALKER"), ("MASSI", "SUGANDEESE"), ("WASAKI", "952 SOUL BAG"),
                        ("CAN'T DO NATHAN", "WALKER"), ("MASSI", "RICHARD"))) == {"richard_kills": 0, "richard_deaths": 1,
                                                                                 "other_kills": 1, "feed_objective": False}
    # Nov 21 5900 s: soul amounts read as rows; Richard's Shrine is his objective, not a kill
    assert count_feed(E(("WISHING", "TOONIES"), ("WISHING", "$ 758"), ("RICHARD", "SHRINE"), ("RICHARD", "$ 2,000"),
                        ("WISHING", "ZACHA PRIME"))) == {"richard_kills": 0, "richard_deaths": 0, "other_kills": 2,
                                                         "feed_objective": True}
    assert count_feed(E(("RICHARD", "KINO"), ("RICHARO", "KINO"), ("TROOPER #3.176", "BASE GUARDIANS"),
                        ("RICHARD", "SHRINE"), ("ZEPHYR", ""), ("", "X")))["richard_kills"] == 1
    assert fit_size("GREED IS A SIN", 1000, 84) == 84 and fit_size("X" * 40, 1000, 84) * 0.56 * 40 <= 1000
    # a row read backwards once (Nov 21 3830 s) is not a death; a real trade (one row each way) keeps both
    assert count_feed(E(("BIG PETE", "RICHARD"), ("RICHARD", "BIG PETE"), ("RICHARD", "BIG PETE")))[
        "richard_kills"] == 1 and count_feed(E(("BIG PETE", "RICHARD"), ("RICHARD", "BIG PETE"), ("RICHARD", "BIG PETE")))["richard_deaths"] == 0
    assert count_feed(E(("BIG PETE", "RICHARD"), ("RICHARD", "BIG PETE")))["richard_deaths"] == 1
    # misread victim names across moments are one kill; genuinely different names stay separate
    assert count_feed(E(("RICHARD", "TIMIPK"), ("RICHARD", "TIMIRPK"), ("RICHARD", "6 DONG"), ("RICHARD", "DONG")))["richard_kills"] == 2
    assert count_feed(E(("RICHARD", "TIMPIK"), ("RICHARD", "TIMPK"), ("RICHARD", "KINO"), ("RICHARD", "LUCKER49")))["richard_kills"] == 3
    assert count_feed(E(("RICHARD", "KINO"), ("RICHARD", "KIND")))["richard_kills"] == 2  # 0.75 similar: kept apart
    # hooks: copied examples, game labels, too long or too short are rejected
    bn = banned_hooks()
    assert "GREED IS A SIN" in bn and not good_hook("Greed is a sin", bn)
    assert {"THEY THOUGHT IT WAS 3V1", "ONE MORE SOUL..."} <= bn, bn
    assert not good_hook("RIFT SECURED!", bn) and not good_hook("REALLY? NOTHING YOU COULD HAVE DONE BETTER", bn)
    assert not good_hook("", bn) and not good_hook("WOW", bn) and good_hook("Solo vs the Mid Boss 😤", bn)
    assert pick_hook({"hook": "Walker dive gone wrong"}, None, "", "", bn) == "WALKER DIVE GONE WRONG"
    assert pick_hook({"hook": "RIFT SECURED!"}, None, "", "", bn) == ""  # no description to rewrite from: no banner
    # kill timing: first sighting minus 1.5 s; the same victim again (next window, misread) is one kill
    kw = lambda s, rows: {"start": s, "end": s + WIN, "feed_v": FEED_V, "feed": [{"image": i, "left": l, "right": r} for i, l, r in rows]}
    assert kill_times([kw(480, [(2, "RICHARD", "LUCKER49"), (4, "RICHARD", "LUCKER49")]), kw(490, [(1, "RICHARD", "LUCKER49"),
                       (4, "RICHARD", "KIND")]), kw(500, [(1, "RICHARD", "KINO"), (3, "BLAZZ", "RICHARD")])]) == [484.1, 500.4]  # truth 485, 501
    assert kill_times([kw(100, [("x", "RICHARD", "A")]), {"start": 0, "end": 15, "feed": [{"image": 1, "left": "RICHARD", "right": "B"}]}]) == []
    # a clip is cut around the kills (4 s before the first, 3 s after the last), not the model's peak guess
    c, = plan_clips([W(480, 9, pk=14), W(490, 9, pk=0)], 0, 600, kills=[484.1, 500.4])
    assert (c["start"], c["end"]) == (480.1, 503.4), c
    # health: slash read as a leading 1, a hallucinated read outvoted, impossible readings dropped
    assert fix_max_health(13672) == 3672 and fix_max_health("2948") == 2948 and fix_max_health(None) is None
    assert health_ratio([{"health": 2005, "max_health": 3661}, {"health": 879, "max_health": 3661}, {"health": 2010, "max_health": 3661}]) == 0.548
    assert health_ratio([{"health": 387, "max_health": 13672}]) == 0.105 and health_ratio([{"health": 7, "max_health": None}, {}]) is None
    assert health_ratio([{"health": 5000, "max_health": 3000}]) is None
    assert health_ratio([{"health": 437, "max_health": 1184}, {"health": 162, "max_health": 1184}, {}]) == 0.137
    # a measured death frame caps the score like the model's downtime count does
    assert F(richard_kills=3, dead_frames=1) == 5.0 and F(richard_kills=3, dead_frames=2, downtime_frames=0) == 3.0
    assert count_feed(None) == count_feed([]) == count_feed("junk") == {"richard_kills": 0, "richard_deaths": 0,
                                                                          "other_kills": 0, "feed_objective": False}
    # full-game splitting
    assert [parse_clock(v) for v in ("38:28", "0:00", None, "1:75", "abc", " 1:55 ")] == [2308, None, None, None, None, 115]
    sm = [(t, 600 + t) for t in range(0, 1501, 30)]            # recording starts mid-match at 10:00
    sm += [(t, None) for t in range(1530, 1801, 30)]           # menus between matches
    sm += [(t, t - 1800) for t in range(1830, 3601, 30)]       # new match from 0:30
    sm[30] = (900, 100)                                        # misread low
    sm = [x if x[0] != 2400 else (2400, 5000) for x in sm]     # misread high
    assert split_games(sorted(sm), 4000) == [(0.0, 1545.0), (1780.0, 3645.0)], split_games(sorted(sm), 4000)
    assert split_games([(t, None) for t in range(0, 600, 30)], 600) == []
    assert split_games([(0, 30), (30, 60), (60, 90)], 600) == []  # too short to be a game
    print("selftest ok")


# ---------- cutting ----------

def even(v):
    return int(v) // 2 * 2


def game_filter(src, out, src_w, src_h, h):
    """Gameplay box OUT_W x h: a center crop ZOOM times wider than a tight fill, on a blurred fill behind it."""
    tight = min(src_w, even(src_h * OUT_W / h))
    wide = min(src_w, even(tight * ZOOM))
    return (f"[{src}]split[g1][g2];"
            f"[g1]crop={tight}:{src_h},scale={OUT_W}:{h},boxblur=20[bg];"
            f"[g2]crop={wide}:{src_h},scale={OUT_W}:-2[fg];"
            f"[bg][fg]overlay=0:(H-h)/2[{out}]")


def vertical_filter(layout, src_w, src_h):
    r = layout.get("region") if layout.get("facecam") else None
    if not r:
        return game_filter("0:v", "v", src_w, src_h, OUT_H)
    fx, fy, fw, fh = (even(r["x"] * src_w), even(r["y"] * src_h),
                      even(r["w"] * src_w), even(r["h"] * src_h))
    top_h = min(even(OUT_W * fh / fw), even(OUT_H * 0.4))
    bot_h = OUT_H - top_h
    return (f"[0:v]split[a][b];"
            f"[a]crop={fw}:{fh}:{fx}:{fy},scale={OUT_W}:{top_h}:force_original_aspect_ratio=increase,"
            f"crop={OUT_W}:{top_h}[cam];"
            + game_filter("b", "game", src_w, src_h, bot_h) + ";"
            f"[cam][game]vstack[v]")


FONT = Path("C:/Windows/Fonts/impact.ttf")
TXT = WORK / "txt"  # drawtext reads text from files here (no spaces in the path, no escaping of the text)
SPEECH_WPS = 1.2    # words per second above which a clip counts as talking and gets captions


def fit_size(text, max_w, max_size):
    """Font size that keeps one line of Impact caps within max_w pixels (caps average about 0.56 of the size wide)."""
    return max(24, min(max_size, int(max_w / (0.56 * max(len(text), 1)))))


HOOK_LABELS = ("SECURED", "SOUL BAG", "REVIVED", "STOLEN", "RESPAWN", "RETURNED", "KILLING BLOW")


def clean_hook(h):
    return re.sub(r"\s+", " ", re.sub(r"[^ -~]", "", str(h or ""))).strip().upper()  # emoji don't render


def banned_hooks():
    """Every ALL-CAPS phrase quoted in prompts.md or clip-rules.md: models copy examples (Nov 21's #1 got GREED IS A SIN
    verbatim from an older prompt; clip-rules.md quotes other creators' real hooks)."""
    text = "".join(f.read_text(encoding="utf-8") for f in (PROMPTS, ROOT / "clip-rules.md") if f.exists())
    return {clean_hook(s) for s in re.findall(r"\"([A-Z0-9][A-Z0-9 ,.!?'-]{5,})\"", text)}


def good_hook(h, banned):
    """2-5 words, fits the banner, not copied from the prompts, not a game label like RIFT SECURED!."""
    h = clean_hook(h)
    return 2 <= len(h.split()) <= 5 and len(h) <= 28 and h not in banned and not any(l in h for l in HOOK_LABELS)


def pick_hook(best, model, p_cap, transcript, banned):
    """The window's own hook if it's good; otherwise ask Prompt 3 (text only) for one; otherwise no banner."""
    if good_hook(best.get("hook"), banned):
        return clean_hook(best["hook"])
    if not best.get("what_happens"):
        return ""
    for _ in range(2):
        out = ollama_json(model, fill(p_cap, what_happens=best.get("what_happens", ""), type=best.get("type", ""),
                                      transcript_or_empty=transcript)) or {}
        if good_hook(out.get("hook"), banned):
            return clean_hook(out["hook"])
    return ""


def fesc(p):
    """A path as a drawtext option value: forward slashes, escaped colon, quoted."""
    return "'" + str(p).replace("\\", "/").replace(":", "\\:") + "'"


def text_filters(hook, words, start, end, stem):
    """drawtext filters for the hook banner (whole clip, top) and word captions (only if there's real talking)."""
    TXT.mkdir(parents=True, exist_ok=True)
    font = FONT if FONT.exists() else Path("C:/Windows/Fonts/arialbd.ttf")
    base = f"fontfile={fesc(font)}:expansion=none:fontcolor=white:bordercolor=black:x=(w-text_w)/2"
    out = []
    hook = re.sub(r"[^\x20-\x7E]", "", str(hook or "")).strip().upper()  # emoji don't render
    if hook:
        f = TXT / f"{stem}_hook.txt"
        f.write_text(hook, encoding="utf-8")
        out.append(f"drawtext={base}:textfile={fesc(f)}:fontsize={fit_size(hook, OUT_W - 80, 84)}:borderw=7:y=h*0.165")
    words = [w for w in words if start <= w["t"] < end]
    if len(words) / max(end - start, 1) >= SPEECH_WPS:
        for i in range(0, len(words), 3):
            chunk = words[i:i + 3]
            text = re.sub(r"[^\x20-\x7E]", "", "".join(w["w"] for w in chunk)).strip().upper()
            if not text:
                continue
            f = TXT / f"{stem}_c{i // 3}.txt"
            f.write_text(text, encoding="utf-8")
            a, b = chunk[0]["t"] - start, chunk[-1]["e"] - start + 0.15
            out.append(f"drawtext={base}:textfile={fesc(f)}:fontsize=72:borderw=6:y=h*0.60:enable='between(t,{a:.2f},{b:.2f})'")
    return out


def cut(video, clip, layout, track, src_w, src_h, out, hook="", words=()):
    graph = vertical_filter(layout, src_w, src_h)
    texts = text_filters(hook, list(words), clip["start"], clip["end"], out.stem)
    if texts:
        graph += ";[v]" + ",".join(texts) + "[vt]"
    run(["ffmpeg", "-v", "error", "-y", "-ss", str(clip["start"]), "-t",
         str(round(clip["end"] - clip["start"], 2)), "-i", str(video),
         "-filter_complex", graph, "-map", "[vt]" if texts else "[v]", "-map", f"0:a:{track}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(out)])


# ---------- commands ----------

def valid_region(layout):
    r = layout.get("region") if isinstance(layout, dict) else None
    try:
        x, y, w, h = (float(r[k]) for k in "xywh")
    except Exception:
        return False
    return 0 <= x < 1 and 0 <= y < 1 and 0.05 <= w <= 0.6 and 0.05 <= h <= 0.6 and x + w <= 1.01 and y + h <= 1.01


def scan(a):
    t0 = time.time()
    p_layout, p_score, _, p_feed = load_prompts()[:4]
    keep_awake()
    ensure_ollama()
    video = Path(a.video).resolve()
    total = duration(video)
    seg_start = a.start
    seg_end = min(total, a.start + a.duration) if a.duration else total
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0", str(video)],
                           capture_output=True, text=True, check=True).stdout.strip().split(",")
    src_w, src_h = int(probe[0]), int(probe[1])
    work = WORK / f"{video.stem}_{int(seg_start)}_{int(seg_end)}"
    (work / "frames").mkdir(parents=True, exist_ok=True)
    print(f"{video.name}: scanning {seg_start:.0f}-{seg_end:.0f}s of {total:.0f}s ({src_w}x{src_h})")

    # 1. audio + transcript
    wav = work / "audio.wav"
    extract_audio(video, seg_start, seg_end - seg_start, a.audio_track, wav)
    db = loudness_blocks(wav)
    match_avg = float(20 * np.log10(np.sqrt(np.mean(10 ** (db / 10))) + 1e-9))
    words = transcribe(wav, work / "transcript.json", a.whisper)
    for w in words:  # make word times absolute
        w["t"] += seg_start
        w["e"] += seg_start
    print(f"  audio + transcript done ({time.time() - t0:.0f}s)")

    # 2. layout (Prompt 1)
    lp = work / "layout.json"
    if lp.exists():
        layout = json.loads(lp.read_text())
    else:
        frames = [frame(video, seg_start + f * (seg_end - seg_start), work / "frames" / f"layout_{i}.jpg")
                  for i, f in enumerate((0.1, 0.3, 0.5, 0.7, 0.9))]
        layout = ollama_json(a.model, p_layout, frames) or {"facecam": False, "notes": "model failed"}
        if layout.get("facecam") and not valid_region(layout):
            layout["notes"] = f"region rejected as implausible: {layout.get('region')}; " + str(layout.get("notes"))
            layout["facecam"] = False
        lp.write_text(json.dumps(layout, indent=1))
    print(f"  layout: {layout}")

    # 3. score windows (Prompt 2), cached so a rerun resumes
    sp = work / "scores.json"
    scores = json.loads(sp.read_text()) if sp.exists() else {}
    starts = np.arange(seg_start, max(seg_end - WIN, seg_start) + 0.01, STEP)
    for n, s in enumerate(starts, 1):
        key = f"{s:.1f}"
        kf = work / "frames" / f"{s:.0f}_kf.jpg"
        if key in scores and scores[key].get("feed_v") != FEED_V and kf.exists():  # newer Prompt 4: re-read the feed only
            w = scores[key]
            w["feed"] = (ollama_json(a.model, p_feed, kf_tiles(kf)) or {}).get("entries")
            w["feed_v"] = FEED_V
            w.update(count_feed(w["feed"]))
            w["score"] = score_window(w)
            sp.write_text(json.dumps(scores, indent=1))
            if n % 20 == 0:
                print(f"  [{n}/{len(starts)}] {s:6.0f}s re-read kill feed: Richard kills {w['richard_kills']}")
            continue
        if key in scores:
            continue
        e = min(s + WIN, seg_end)
        times = [s + o * (e - s) for o in OFFSETS]
        frames = [frame(video, t, work / "frames" / f"{s:.0f}_{i}.jpg") for i, t in enumerate(times)]
        frames.append(killfeed(video, times, work / "frames" / f"{s:.0f}_kf.jpg"))
        blk = db[int((s - seg_start) / 0.5): int((e - seg_start) / 0.5)]
        mean_db = float(20 * np.log10(np.sqrt(np.mean(10 ** (blk / 10))) + 1e-9))
        peak_db = float(blk.max())
        prompt = fill(p_score, start_sec=f"{s:.0f}", end_sec=f"{e:.0f}", mean_db=f"{mean_db:.1f}",
                      peak_db=f"{peak_db:.1f}", peak_vs_match_avg=f"{peak_db - match_avg:.1f}",
                      transcript_or_empty=text_between(words, s, e))
        out = ollama_json(a.model, prompt, frames) or {"type": "none", "what_happens": "model failed"}
        feed = (ollama_json(a.model, p_feed, kf_tiles(frames[-1])) or {}).get("entries")  # failed read = no kills
        out["feed"], out["feed_v"] = feed, FEED_V
        out.update(count_feed(feed))
        out.update(start=float(s), end=float(e), audio={"mean_db": round(mean_db, 1), "peak_db": round(peak_db, 1),
                   "peak_vs_avg_db": round(peak_db - match_avg, 1)})
        out["score"] = score_window(out)
        scores[key] = out
        sp.write_text(json.dumps(scores, indent=1))
        print(f"  [{n}/{len(starts)}] {s:6.0f}s score {out['score']:5.2f} {out.get('type', '')}: "
              f"{str(out.get('what_happens', ''))[:90]}")

    # 4. plan + cut
    for w in scores.values():  # counting/formula changes apply to cached windows too (only ones with kill-feed rows)
        if "feed" in w:
            w.update(count_feed(w["feed"]))
            w["score"] = score_window(w)
    triggers = find_triggers(words)
    print(f"  {len(triggers)} 'clip that' trigger(s): {[round(t) for t, _ in triggers]}")
    kills = kill_times(list(scores.values()))
    changed = False
    for w in scores.values():  # measured death frames, cached per window
        if "dead_flags" not in w:
            w["dead_flags"] = [respawn_box(work / "frames" / f"{w['start']:.0f}_{i}.jpg") for i in range(4)]
            changed = True
        ks = [k for k in kills if w["start"] - 10 <= k <= w["end"]]  # a kill row stays ~9 s, so it can predate the window
        ft = [w["start"] + o * (w["end"] - w["start"]) for o in OFFSETS]
        # a death after Richard's kill in the same window is a trade; the clip ends 3 s after the kill anyway
        w["dead_frames"] = sum(f for f, t in zip(w["dead_flags"], ft) if not (ks and t > min(ks)))
        w["score"] = score_window(w)
    if changed:
        sp.write_text(json.dumps(scores, indent=1))
    print(f"  windows with a measured death frame: {sum(1 for w in scores.values() if w['dead_frames'])}")
    health = health_at_kills(video, kills, work, a.model, load_prompts()[6])
    low = [k for k, r in health.items() if r is not None and r <= CLUTCH_HP]
    print(f"  {len(kills)} Richard kill(s) timed from the kill feed; {len(low)} at {CLUTCH_HP:.0%} health or less: {low}")
    for w in scores.values():  # for windows with a kill, clutch = the measured health, not the model's guess
        ks = [k for k in kills if w["start"] <= k <= w["end"]]
        if ks and "feed" in w:
            w["clutch"] = any(k in low for k in ks)
            w["health_at_kill"] = min((health[k] for k in ks if health[k] is not None), default=None)
            w["score"] = score_window(w)
    clips = plan_clips(list(scores.values()), seg_start, seg_end, a.top, triggers, kills)
    p_cap, banned = load_prompts()[2], banned_hooks()
    out_dir = CANDIDATES / video.stem  # one folder per recording, only the .mp4s
    out_dir.mkdir(parents=True, exist_ok=True)
    SIDECARS.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.mp4"):  # a rescan replaces this recording's candidates so the ranks stay true
        old.unlink()
    for rank, c in enumerate(clips, 1):  # clips come best-first; the rank prefix makes name order = score order
        name = f"{rank:02d}_score{c['score']:.2f}_{video.stem}_{int(c['start'])}s".replace(" ", "_")
        hook = pick_hook(c["best"], a.model, p_cap, text_between(words, c["start"], c["end"]), banned)
        cut(video, c, layout, a.audio_track, src_w, src_h, out_dir / f"{name}.mp4", hook=hook, words=words)
        side = {"source": str(video), "start": c["start"], "end": c["end"], "score": c["score"], "hook": hook,
                "best": c["best"], "windows": c["windows"], "layout": layout,
                "transcript": text_between(words, c["start"], c["end"])}
        (SIDECARS / f"{name}.json").write_text(json.dumps(side, indent=1), encoding="utf-8")
        print(f"  clip {name}.mp4 ({c['end'] - c['start']:.0f}s): {c['best'].get('what_happens')}")
    print(f"done: {len(clips)} clips from {len(starts)} windows in {time.time() - t0:.0f}s")


# ---------- full games ----------

def parse_clock(v):
    """'38:28' -> 2308 s; None for no clock, 0:00 (menus/loading) or anything unreadable."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(v or ""))
    if not m or int(m[2]) >= 60:
        return None
    return int(m[1]) * 60 + int(m[2]) or None


def split_games(samples, total, min_len=180):
    """samples: sorted (recording_s, clock_s or None). A new match starts where the clock jumps back
    and the next reading confirms it; single misreads (a clock jumping back or racing ahead) are skipped.
    Returns [(start_s, end_s)] per match: 20 s before clock 0:00, to 45 s after the last clock (victory screen)."""
    valid = [(t, c) for t, c in samples if c]
    groups, cur = [], []
    for i, (t, c) in enumerate(valid):
        if cur:
            pt, pc = cur[-1]
            if c < pc - 60:  # clock went back: new match, or a misread
                nxt = valid[i + 1] if i + 1 < len(valid) else None
                if nxt and abs(nxt[1] - (c + nxt[0] - t)) > 90:
                    continue
                groups.append(cur)
                cur = []
            elif c > pc + (t - pt) + 120:  # clock can't run faster than the recording: misread
                continue
        cur.append((t, c))
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        start = max(0.0, g[0][0] - g[0][1] - 20, out[-1][1] if out else 0.0)
        end = min(total, g[-1][0] + 45)
        if end - start >= min_len:
            out.append((round(start, 2), round(end, 2)))
    for i in range(len(out) - 1):  # the next match's pre-roll never overlaps this one's victory screen
        out[i] = (out[i][0], min(out[i][1], out[i + 1][0]))
    return out


def games(a):
    """Split a recording into one file per match in full games/<recording>/, copied without re-encoding."""
    t0 = time.time()
    p_clock = load_prompts()[4]
    keep_awake()
    ensure_ollama()
    video = Path(a.video).resolve()
    total = duration(video)
    work = WORK / f"{video.stem}_games"
    work.mkdir(parents=True, exist_ok=True)
    cache = work / "clocks.json"
    clocks = json.loads(cache.read_text()) if cache.exists() else {}
    times = np.arange(5, total, 30)
    for n, t in enumerate(times, 1):
        key = f"{t:.0f}"
        if key in clocks:
            continue
        img = work / f"clock_{key}.jpg"
        run(["ffmpeg", "-v", "error", "-y", "-ss", key, "-i", str(video), "-frames:v", "1",
             "-vf", "crop=iw*0.14:ih*0.06:iw*0.43:0,scale=-2:120", "-q:v", "3", str(img)])
        clocks[key] = (ollama_json(a.model, p_clock, [img]) or {}).get("clock")
        cache.write_text(json.dumps(clocks, indent=0))
        if n % 20 == 0 or n == len(times):
            print(f"  [{n}/{len(times)}] {t:5.0f}s clock {clocks[key]}")
    samples = sorted((float(k), parse_clock(v)) for k, v in clocks.items())
    out_dir = FULL_GAMES / video.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.mkv"):  # a rerun replaces this recording's games
        old.unlink()
    found = split_games(samples, total)
    for i, (s, e) in enumerate(found, 1):
        dst = out_dir / f"{video.stem} game {i}.mkv"
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{s:.2f}", "-i", str(video), "-t", f"{e - s:.2f}",
             "-map", "0", "-c", "copy", "-avoid_negative_ts", "make_zero", str(dst)])
        print(f"  {dst.name}: {s / 60:.1f}-{e / 60:.1f} min ({(e - s) / 60:.0f} min)")
    print(f"done: {len(found)} games in {time.time() - t0:.0f}s")


def edit(a):
    import fullgames  # the full-game editor lives in fullgames.py
    keep_awake()
    ensure_ollama()
    sys.exit(0 if fullgames.edit_recording(a.video, a.model) else 1)


# ---------- coordinator ----------

def keep_awake():
    """Keep the PC awake until this process ends (a sleeping PC turned a 35 min scan into 15 h)."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)


def ensure_ollama():
    """Start the Ollama app if its API isn't answering (it has been found stopped several times)."""
    def up():
        try:
            urllib.request.urlopen(OLLAMA.replace("/api/chat", "/api/version"), timeout=3)
            return True
        except Exception:
            return False
    if up():
        return
    app = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
    print("Ollama isn't running; starting it")
    subprocess.Popen([str(app)] if app.exists() else ["ollama", "serve"])
    for _ in range(30):
        time.sleep(2)
        if up():
            return
    sys.exit("Ollama didn't start within 60 s; start it by hand and run again")


def run_all(a):
    """For every video in the gameplay folder: split full games, cut clips, edit the full games into YouTube videos,
    then move it to 'used gameplay'.
    Each step is its own process, so one bad video can't stop the rest; a video is moved only if every step worked."""
    t0 = time.time()
    folder = Path(a.folder)
    used = folder / "used gameplay"
    if not folder.is_dir():
        sys.exit(f"gameplay folder not found: {folder}")
    keep_awake()
    ensure_ollama()
    videos = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in (".mkv", ".mp4"))
    print(f"{len(videos)} video(s) in {folder}")
    moved = 0
    for v in videos:
        try:
            length = duration(v)
        except Exception as e:
            print(f"- {v.name}: can't read it ({e}); left in place")
            continue
        if length < 300:
            print(f"- {v.name}: only {length:.0f} s long, not a game; left in place")
            continue
        if any(time.time() - Path(p).stat().st_mtime < 120 for p in glob.glob(str(WORK / f"{glob.escape(v.stem)}_*" / "scores.json"))):
            print(f"- {v.name}: another scan is working on it right now; skipped")
            continue
        steps = []
        if not any((FULL_GAMES / v.stem).glob("*.mkv")):
            steps.append("games")
        if not any((CANDIDATES / v.stem).glob("*.mp4")):
            steps.append("scan")
        steps.append("edit")  # full games -> EDITED-fullgames; quick when every game is already edited
        print(f"- {v.name} ({length / 60:.0f} min): {', '.join(steps)}")
        log = WORK / f"run_{v.stem}.log"
        ok = True
        for step in steps:
            s0 = time.time()
            with open(log, "a", encoding="utf-8") as f:
                rc = subprocess.run([sys.executable, "-u", str(Path(__file__).resolve()), "--model", a.model, step, str(v)],
                                    stdout=f, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONIOENCODING": "utf-8"}).returncode
            print(f"    {step}: {'done' if rc == 0 else f'FAILED (exit {rc}), see {log}'} in {(time.time() - s0) / 60:.0f} min")
            if rc:
                ok = False
                break
        if not ok:
            print("    left in place, so the next run tries again")
            continue
        dest = used / v.name
        if dest.exists():
            print(f"    not moved: {dest} already exists")
            continue
        used.mkdir(exist_ok=True)
        shutil.move(str(v), str(dest))
        moved += 1
        print(f"    moved to {dest}")
    print(f"finished: {moved} video(s) moved to {used} in {(time.time() - t0) / 60:.0f} min")


def captions(a):
    p_cap = load_prompts()[2]
    clips = sorted(APPROVED.rglob("*.mp4"))
    if not clips:
        print(f"no clips in {APPROVED}")
    for clip in clips:
        side = next((p for p in (clip.with_suffix(".json"), SIDECARS / f"{clip.stem}.json") if p.exists()), None)
        if not side:
            print(f"  {clip.name}: no .json sidecar found, skipped")
            continue
        info = json.loads(side.read_text(encoding="utf-8"))
        prompt = fill(p_cap, what_happens=info["best"].get("what_happens", ""),
                      type=info["best"].get("type", ""), transcript_or_empty=info.get("transcript", ""))
        out = ollama_json(a.text_model or a.model, prompt)
        if out is None:
            print(f"  {clip.name}: model gave no valid JSON, skipped")
            continue
        clip.with_name(clip.stem + ".captions.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        print(f"  {clip.name}: {out.get('title')}")


def monitor_html(run):
    """Live status page for one work/<recording>_<start>_<end> folder, built from files the scan already writes."""
    import collections, html, urllib.parse
    scores = json.loads((run / "scores.json").read_text(encoding="utf-8"))
    name, s0, s1 = run.name.rsplit("_", 2)
    # shortcut: folder name holds whole seconds, so the total can be off by one window
    total = len(np.arange(float(s0), max(float(s1) - WIN, float(s0)) + 0.01, STEP))
    done = len(scores)
    order = list(scores.values())  # insertion order = order scored
    times = [p.stat().st_mtime for w in order[-21:] if (p := run / "frames" / f"{w['start']:.0f}_0.jpg").exists()]
    rate = (times[-1] - times[0]) / (len(times) - 1) if len(times) > 1 else None
    running = bool(times) and time.time() - times[-1] < 120
    eta = f"{rate * (total - done) / 60:.0f} min left at {rate:.1f} s/window" if rate and done < total else ""
    hist = collections.Counter(min(int(w["score"]), 10) for w in order)  # bucket 6 = 6.00-6.99
    top = max(hist.values(), default=1)
    bars = "".join(f"<div class=bar><span>{s}</span><i style='width:{hist[s] / top * 100:.0f}%'></i><b>{hist[s]}</b></div>"
                   for s in range(11))
    rows = []
    for w in reversed(order[-15:]):
        m, s = divmod(int(w["start"]), 60)
        h, m = divmod(m, 60)
        names = [f"{w['start']:.0f}_{i}.jpg" for i in range(4)] + [f"{w['start']:.0f}_kf.jpg"] * (run / "frames" / f"{w['start']:.0f}_kf.jpg").exists()
        imgs = "".join(f"<img src='{urllib.parse.quote(f'{run.name}/frames/{n}')}'>" for n in names)
        facts = " · ".join(f"{k} {w[k]}" for k in ("richard_kills", "richard_deaths", "other_kills", "downtime_frames",
                                                   "objective", "clutch", "angle", "readable", "excitement", "hook") if k in w)
        rows.append(f"<tr class='{'hot' if w['score'] >= HOT else ''}'><td>{h}:{m:02d}:{s:02d}</td>"
                    f"<td class=sc>{float(w['score']):.2f}</td><td>{html.escape(str(w.get('type', '')))}<br>"
                    f"<small>{html.escape(facts)} · "
                    f"loud {w.get('audio', {}).get('peak_vs_avg_db', '?')} dB</small></td>"
                    f"<td>{html.escape(str(w.get('seen') or ''))}<br><em>{html.escape(str(w.get('what_happens', '')))}</em></td>"
                    f"<td class=fr>{imgs}</td></tr>")
    state = "running" if running else ("finished" if done >= total else "stopped")
    return f"""<!DOCTYPE html><html><head><meta charset=utf-8><meta http-equiv=refresh content=5>
<title>{done}/{total} {html.escape(name)}</title><style>
body{{font:14px system-ui;background:#111;color:#ddd;margin:20px}} h1{{font-size:18px;margin:0 0 6px}}
.prog{{background:#333;height:10px;border-radius:5px;margin:8px 0}} .prog i{{display:block;height:100%;background:#4a9;border-radius:5px}}
.bar{{display:flex;align-items:center;gap:6px;width:360px}} .bar span{{width:16px;text-align:right}}
.bar i{{display:block;height:12px;background:#4a9;min-width:1px}} .bar b{{font-weight:normal;color:#999}}
table{{border-collapse:collapse;margin-top:14px;width:100%}} td{{border-top:1px solid #333;padding:6px;vertical-align:top}}
tr.hot td{{background:#1c2a22}} .sc{{font-size:22px;width:80px}} .fr{{white-space:nowrap}} .fr img{{height:84px;margin-right:3px}} small{{color:#999}}
</style></head><body>
<h1>{html.escape(name)} — {state}</h1>
<div>{done} of {total} windows scored · {eta} · {sum(1 for w in order if w['score'] >= HOT)} windows at {HOT}+ (become clips)</div>
<div class=prog><i style='width:{done / max(total, 1) * 100:.1f}%'></i></div>
<h1>Scores so far</h1>{bars}
<h1>Latest windows (newest first, green = becomes a clip)</h1><table>{''.join(rows)}</table>
<p><small>Refreshes every 5 s. Updated {time.strftime('%H:%M:%S')}.</small></p></body></html>"""


def monitor(a):
    """Serve work/ on localhost (file:// pages open unreliably on Windows) and rebuild monitor.html every 5 s."""
    import functools, http.server, threading, webbrowser

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), functools.partial(Quiet, directory=str(WORK)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url, opened = f"http://127.0.0.1:{a.port}/monitor.html", False
    print(f"monitor at {url}  (Ctrl+C to stop)")
    while True:
        runs = sorted(WORK.glob("*/scores.json"), key=lambda p: p.stat().st_mtime)
        if runs:
            (WORK / "monitor.html").write_text(monitor_html(runs[-1].parent), encoding="utf-8")
            if not opened:
                webbrowser.open(url)
                opened = True
        time.sleep(5)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # model text can hold chars cp1252 can't print
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="qwen3.5:9b")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="find highlights in a recording and cut candidates")
    s.add_argument("video")
    s.add_argument("--start", type=float, default=0, help="seconds into the video to start")
    s.add_argument("--duration", type=float, default=0, help="seconds to scan (0 = to the end)")
    s.add_argument("--top", type=int, default=10, help="max clips to cut")
    s.add_argument("--audio-track", type=int, default=0, help="audio stream to use (0 = first)")
    s.add_argument("--whisper", default="small", help="faster-whisper model size")
    c = sub.add_parser("captions", help="write .captions.json for clips in clips/approved")
    c.add_argument("--text-model", default=None, help="defaults to --model")
    sub.add_parser("selftest")
    r = sub.add_parser("run", help="split games and cut clips for every new video in the gameplay folder, then move it")
    r.add_argument("--folder", default=r"A:\gameplay", help="where new recordings are put")
    g = sub.add_parser("games", help="split a recording into one file per match in 'full games/'")
    g.add_argument("video")
    e = sub.add_parser("edit", help="edit a recording's full games into YouTube videos in 'EDITED-fullgames/'")
    e.add_argument("video")
    m = sub.add_parser("monitor", help="live page showing what the model is deciding in the running scan")
    m.add_argument("--port", type=int, default=8780)
    a = ap.parse_args()
    {"scan": scan, "captions": captions, "monitor": monitor, "games": games, "run": run_all, "edit": edit,
     "selftest": lambda _: selftest()}[a.cmd](a)


if __name__ == "__main__":
    main()

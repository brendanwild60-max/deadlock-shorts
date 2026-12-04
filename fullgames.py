"""Full games -> condensed YouTube videos, Lomein style (see fullgame-style.md): one match, in order,
the boring parts cut, zoom punch-ins on Richard's kills, a title, description, chapters and thumbnail.

  python fullgames.py                 # every recording in 'full games/' that has unedited games
  python fullgames.py RECORDING ...   # just these (a path to the recording, or its name)
  python fullgames.py --retitle      # rewrite titles, chapters and thumbnails only (no re-render)
  python fullgames.py --redo ...      # re-edit games that are already done
  python fullgames.py selftest

Output goes to EDITED-fullgames/<recording>/: <game>.mp4, <game>.txt (title, description, chapters), <game>.jpg.
"""
import glob, json, re, subprocess, sys, time
from pathlib import Path

import shorts
from shorts import WORK, FULL_GAMES, ROOT, fesc, fit_size, run, duration, ollama_json, load_prompts, count_feed

EDITED = ROOT / "EDITED-fullgames"
RECORDING_DIRS = [Path(r"A:\gameplay"), Path(r"A:\gameplay\used gameplay"), Path(r"%USERPROFILE%\Videos")]
SLOT = 10.0         # the scanner scores a 15 s window every 10 s; each 10 s slot takes its window's facts
OPEN_KEEP = 10.0    # keep the loading screen / roster at the start
END_KEEP = 45.0     # keep the result and the scoreboard at the end
QUIET_MAX = 20.0    # quiet stretches up to this long stay whole...
BRIDGE = 3.0        # ...longer ones keep only their first and last 3 s, as a jump cut
ZOOM, ZOOM_PRE, ZOOM_POST = 1.2, 0.5, 1.5   # punch-in on each Richard kill
FIGHT_EXCITEMENT = 7  # tested on Nov 21: keeps 58-65% of each match (5 or 6 kept 72-84%)


# ---------- planning (pure, self-tested) ----------

def label(w):
    """dead = respawn/shop/scoreboard. action = something worth watching: Richard kills or dies, an objective, a
    clutch, an angle (funny, fail...), or a fight that's exciting (7+) or has kills nearby. Everything else is
    quiet, including ordinary lane trading, which the model calls "fighting" about 80% of the time."""
    yes = lambda k: str(w.get(k)).lower() == "true"
    num = lambda k: float(w.get(k) or 0) if str(w.get(k) or 0).replace(".", "", 1).isdigit() else 0
    if num("downtime_frames") >= 2:
        return "dead"
    if num("richard_kills") or num("richard_deaths") or yes("objective") or yes("clutch")             or str(w.get("angle", "")).lower() in shorts.ANGLES:
        return "action"
    if yes("fighting") and (num("excitement") >= FIGHT_EXCITEMENT or num("other_kills") >= 1):
        return "action"
    return "quiet"


def plan_edit(windows, gs, ge):
    """windows: scanner facts with 'start' (recording s). Returns the kept [start, end] intervals of the game span."""
    by_start = sorted(windows, key=lambda w: w["start"])
    def at(t):
        best = None
        for w in by_start:
            if w["start"] <= t + 0.01:
                best = w
            else:
                break
        return best
    slots, t = [], gs
    while t < ge:
        w = at(t)
        slots.append([t, min(t + SLOT, ge), label(w) if w else "quiet"])
        t += SLOT
    keep = [(gs, min(gs + OPEN_KEEP, ge)), (max(gs, ge - END_KEEP), ge)]
    i = 0
    while i < len(slots):
        a, b, kind = slots[i]
        j = i
        while j + 1 < len(slots) and slots[j + 1][2] == kind:
            j += 1
        end = slots[j][1]
        if kind == "action" or kind == "quiet" and end - a <= QUIET_MAX:
            keep.append((a, end))
        elif kind == "quiet":
            keep += [(a, a + BRIDGE), (end - BRIDGE, end)]
        i = j + 1
    keep.sort()
    out = []
    for a, b in keep:
        if out and a <= out[-1][1] + 1.0:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return [(round(a, 2), round(b, 2)) for a, b in out]


def to_output(t, keep):
    """Recording time -> time in the edited video (None if that moment was cut)."""
    pos = 0.0
    for a, b in keep:
        if a <= t <= b:
            return round(pos + t - a, 2)
        pos += b - a
    return None


def chapter_times(keep, actions, total, gap=150.0):
    """Chapter starts in output time: 0:00, then the first action at least `gap` s after the previous chapter.
    YouTube needs >= 3 chapters, ascending, each >= 10 s; returns [] if the video can't have them."""
    times = [0.0]
    for t in sorted(to_output(a, keep) for a in actions if to_output(a, keep) is not None):
        if t - times[-1] >= gap and total - t >= 30:
            times.append(t)
    return times if len(times) >= 3 else []


def selftest():
    W = lambda s, **k: {"start": float(s), **k}
    # 0-600 s game: quiet laning 0-200, fight 200-260 (Richard kill at 230), dead (respawn) 260-320, quiet 320-560, end
    ws = ([W(s) for s in range(0, 200, 10)] + [W(s, fighting=True, excitement=8) for s in range(200, 260, 10)]
          + [W(s, downtime_frames=2) for s in range(260, 320, 10)] + [W(s) for s in range(320, 600, 10)])
    ws[22]["richard_kills"] = 1
    k = plan_edit(ws, 0, 600)
    keeps = lambda t: any(a <= t <= b for a, b in k)
    assert keeps(5) and keeps(230) and keeps(590), k            # opening, the kill, the ending
    assert not keeps(290), k                                    # respawn wait cut
    assert not keeps(100) and not keeps(15) and keeps(198), k   # long quiet laning cut; 3 s bridge before the fight
    assert keeps(322) and not keeps(400), k                     # quiet after respawn: bridge, then cut
    kept = sum(b - a for a, b in k)
    assert 100 < kept < 200, (kept, k)
    assert all(b > a for a, b in k) and all(k[i][1] < k[i + 1][0] for i in range(len(k) - 1))
    # a short quiet gap between two fights stays whole
    k2 = plan_edit([W(0, fighting=True), W(10), W(20, fighting=True)], 0, 30)
    assert k2 == [(0, 30)], k2
    # output time mapping and chapters
    assert to_output(5, [(0, 10), (100, 110)]) == 5 and to_output(105, [(0, 10), (100, 110)]) == 15
    assert to_output(50, [(0, 10), (100, 110)]) is None
    keep = [(0, 1000)]
    assert chapter_times(keep, [100, 200, 400, 700], 1000) == [0.0, 200, 400, 700]
    assert chapter_times(keep, [100], 1000) == []
    assert label({"downtime_frames": "3", "fighting": True}) == "dead" and label({"richard_deaths": 1}) == "action"
    assert label({"fighting": True, "excitement": 6}) == "quiet" and label({"fighting": True, "other_kills": 2}) == "action"
    assert label({"angle": "fail"}) == "action" and label({}) == "quiet"
    # the same kill seen in two overlapping windows counts once; a different victim counts again
    R = lambda *rows: [{"left": l, "right": r} for l, r in rows]
    k, d = kill_events([W(100, rows=R(("RICHARD", "KINO"))), W(110, rows=R(("RICHARD", "KINO"), ("RICHARD", "BLAZZ"))),
                        W(120, rows=R(("MASSI", "RICHARD"))), W(130, rows=R(("MASSI", "RICHARD"), ("RICHARD", "REVIVED!")))])
    assert [x for _, x in k] == ["KINO", "BLAZZ"] and [x for _, x in d] == ["MASSI"], (k, d)
    assert fix_title("RICHARD CARRIES HARD BUT DIES") == "Richard CARRIES Hard But Dies"
    assert fix_title("RICHARD'S LAST STAND") == "Richard's Last STAND"
    assert fix_title("This Build NEEDS A Nerf!") == "This Build NEEDS A Nerf!" and fix_title(None) == ""
    # edits during the video: multi-kill callouts, Richard's objectives, captions only for real talking
    ev = [(100, "A"), (106, "B"), (113, "C"), (200, "D"), (300, "E"), (305, "F")]
    co = event_callouts([W(400, peak_offset_sec=5, rows=R(("RICHARD", "WALKER"))), W(410, rows=R(("RICHARD", "WALKER"))),
                         W(500, rows=R(("MASSI", "SHRINE")))], ev)
    assert co == [(113, "TRIPLE KILL"), (305, "DOUBLE KILL"), (405, "WALKER DOWN")], co
    wd = lambda t, s: {"t": t, "e": t + 0.3, "w": " " + s}
    cap = caption_chunks([wd(10, "we"), wd(10.4, "need"), wd(10.8, "help"), wd(50, "lonely"), wd(58, "words"),
                          wd(60, "here"), wd(200, "cut"), wd(200.5, "out"), wd(201, "here")], [(0, 100)])
    assert cap == [(10, 11.3, "WE NEED HELP")], cap
    f = overlay_filters("selftest", "Richard's Big Match", [(30, "DOUBLE KILL"), (99.5, "LATE")], [(1, 2, "TOO EARLY"), (40, 41, "OK")], 100)
    assert len(f) == 4 and "drawbox" in f[0] and all("textfile=" in x for x in f[1:]), f
    # sounds and reactions: every kill gets a hit, reactions at most every 45 s, none past the end
    snd, img = plan_fx([10, 20], [30, 50, 100, 199.5], [(20, "DOUBLE KILL"), (60, "WALKER DOWN")], [70], [120], 200)
    kinds = [f.parent.name for _, f, _ in snd]
    if (ASSETS / "sfx").exists():
        assert kinds.count("kill") == 2 and "multikill" in kinds and "objective" in kinds and "whoosh" in kinds, kinds
        spans = sorted(s for v in img.values() for s in v)
        assert [a for a, _ in spans] == [30, 100], spans  # 50 too soon after 30, 120 too soon after 100, 199.5 past the end
        assert kinds.count("fail") == 2 and "funny" not in kinds, kinds
    assert plan_fx([], [], [], [], [], 10) == ([], {})
    print("fullgames selftest ok")


# ---------- data ----------

def find_recording(stem, hint=None):
    for p in ([Path(hint)] if hint else []) + [d / f"{stem}.mkv" for d in RECORDING_DIRS]:
        if p.exists() and p.stem == stem:
            return p
    return None


def game_spans(stem, total):
    clocks = json.loads((WORK / f"{stem}_games" / "clocks.json").read_text())
    samples = sorted((float(k), shorts.parse_clock(v)) for k, v in clocks.items())
    return shorts.split_games(samples, total)


def recording_windows(stem):
    """The scanner's per-window facts for the whole recording (the scan with the most windows)."""
    best = max((Path(p) for p in glob.glob(str(WORK / f"{glob.escape(stem)}_0_*" / "scores.json"))),
               key=lambda p: p.stat().st_size, default=None)
    return (json.loads(best.read_text(encoding="utf-8")), best.parent) if best else ({}, None)


def feeds(video, windows, scan_dir, cache_dir, model, p_feed):
    """Kill-feed counts per window: the scanner's own reading if it has one, else Prompt 4 now (cached here,
    never written into the scanner's scores). Older scans counted kills from the model and over-counted."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cf = cache_dir / "feed.json"
    cache = json.loads(cf.read_text()) if cf.exists() else {}
    for n, w in enumerate(windows, 1):
        key = f"{w['start']:.1f}"
        if "feed" in w:
            w["rows"] = w["feed"] if isinstance(w["feed"], list) else []
            w.update(count_feed(w["rows"]))
            continue
        if key not in cache:
            s, e = w["start"], w["end"]
            times = [s + o * (e - s) for o in (0.125, 0.375, 0.625, 0.875)]
            kf = shorts.killfeed(video, times, scan_dir / "frames" / f"{s:.0f}_kf.jpg")
            cache[key] = (ollama_json(model, p_feed, [kf]) or {}).get("entries")
            cf.write_text(json.dumps(cache))
            if n % 25 == 0:
                print(f"    kill feed {n}/{len(windows)}")
        w["rows"] = cache[key] if isinstance(cache[key], list) else []
        w.update(count_feed(w["rows"]))
    return windows


def kill_events(windows):
    """Richard's kills and deaths as (time, who) events. A feed row stays up for a few seconds, so the same kill
    shows in neighbouring windows: one event per victim (or killer, for deaths) within 20 s."""
    norm = lambda s: re.sub(r"[^A-Z0-9]", "", str(s or "").upper())
    kills, deaths = [], []
    for w in sorted(windows, key=lambda w: w["start"]):
        t = w["start"] + min(max(float(w.get("peak_offset_sec") or 7), 0), 15)
        for row in w.get("rows") or []:
            c = count_feed([row])  # the scanner's own rules decide what a row is
            for got, events, who in ((c["richard_kills"], kills, norm(row.get("right"))),
                                     (c["richard_deaths"], deaths, norm(row.get("left")))):
                if got and not any(x == who and abs(t - s) < 20 for s, x in events):
                    events.append((t, who))
    return kills, deaths


# ---------- edits during the video (fullgame-style.md, "Edits during the video") ----------

MULTI = {2: "DOUBLE KILL", 3: "TRIPLE KILL", 4: "QUAD KILL"}  # 5+ -> RAMPAGE
OBJ_NAMES = {"GUARDIAN": "GUARDIAN DOWN", "WALKER": "WALKER DOWN", "SHRINE": "SHRINE DOWN", "PATRON": "PATRON DOWN",
             "MIDBOSS": "MID BOSS DOWN", "BASE": "GUARDIAN DOWN"}
CALLOUT_LEN, TITLE_LEN = 1.8, 3.0


def event_callouts(windows, kill_ev):
    """Big text on events, from facts only: multi-kills (each kill within 10 s of the last) and objectives
    Richard himself took (from the kill feed rows). Returns [(recording_time, text)]."""
    out, run_ = [], []
    for t, _ in sorted(kill_ev) + [(float("inf"), None)]:
        if run_ and t - run_[-1] > 10:
            if len(run_) >= 2:
                out.append((run_[-1], MULTI.get(len(run_), "RAMPAGE")))
            run_ = []
        run_.append(t)
    norm = lambda s: re.sub(r"[^A-Z0-9]", "", str(s or "").upper())
    for w in sorted(windows, key=lambda w: w["start"]):
        t = w["start"] + min(max(float(w.get("peak_offset_sec") or 7), 0), 15)
        for row in w.get("rows") or []:
            if not norm(row.get("left")).startswith(shorts.PLAYER):
                continue
            text = next((v for k, v in OBJ_NAMES.items() if k in norm(row.get("right"))), None)
            if text and not any(x == text and abs(t - s) < 60 for s, x in out):
                out.append((t, text))
    return sorted(out)


def caption_chunks(words, keep, per=3, max_span=3.0):
    """Captions only where someone is talking: 3-word chunks whose words come quickly (span <= 3 s),
    in output time, and only if the whole chunk survived the cuts. Returns [(start, end, text)]."""
    words = sorted((w for w in words if str(w.get("w", "")).strip()), key=lambda w: w["t"])
    out, i = [], 0
    while i < len(words):
        chunk = words[i:i + per]
        i += per
        if len(chunk) < 2 or chunk[-1]["e"] - chunk[0]["t"] > max_span:
            continue
        a, b = to_output(chunk[0]["t"], keep), to_output(chunk[-1]["e"], keep)
        if a is None or b is None or b - a > max_span + 0.5:  # cut in the middle
            continue
        text = re.sub(r"[^\x20-\x7E]", "", "".join(w["w"] for w in chunk)).strip().upper()
        if text:
            out.append((a, round(b + 0.2, 2), text))
    return out


def overlay_filters(tag, title, callouts, captions, total):
    """drawtext filters (output time): title card, event callouts, captions. Text goes through files, so no escaping."""
    shorts.TXT.mkdir(parents=True, exist_ok=True)
    font = shorts.FONT if shorts.FONT.exists() else Path("C:/Windows/Fonts/arialbd.ttf")
    base = f"fontfile={fesc(font)}:expansion=none:bordercolor=black:x=(w-text_w)/2"
    out, n = [], 0
    def put(text, extra):
        nonlocal n
        f = shorts.TXT / f"{tag}_{n}.txt"
        n += 1
        f.write_text(text, encoding="utf-8")
        out.append(f"drawtext={base}:textfile={fesc(f)}:{extra}")
    title = re.sub(r"[^\x20-\x7E]", "", str(title or "")).strip()
    if title:
        out.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.45:t=fill:enable='between(t,0,{TITLE_LEN})'")
        put(title.upper(), f"fontcolor=white:borderw=8:fontsize={fit_size(title, 1180, 92)}:y=(h-text_h)/2"
                           f":enable='between(t,0.2,{TITLE_LEN})'")
    for t, text in callouts:
        if t + CALLOUT_LEN <= total:
            put(text, f"fontcolor=0xFFD21F:borderw=9:fontsize={fit_size(text, 1100, 110)}:y=h*0.17"
                      f":enable='between(t,{t:.2f},{t + CALLOUT_LEN:.2f})'")
    for a, b, text in captions:
        if a >= TITLE_LEN:
            put(text, f"fontcolor=white:borderw=6:fontsize={fit_size(text, 1100, 58)}:y=h*0.80"
                      f":enable='between(t,{a:.2f},{b:.2f})'")
    return out


# ---------- sounds and reaction images (assets/, licences in assets/licenses/) ----------

ASSETS = ROOT / "assets"
DEATH_REACTIONS = ["emoji/skull", "emoji/crying", "art/vanitas-skull", "emoji/clown", "art/the-scream", "emoji/grimace"]
FUNNY_REACTIONS = ["art/laughing-man", "emoji/rofl", "emoji/tears-of-joy"]
REACT_LEN, REACT_GAP = 1.6, 45.0
GAIN = {"kill": 0.6, "multikill": 0.8, "objective": 0.7, "fail": 0.7, "whoosh": 0.4, "funny": 0.5}


def sfx(kind, i):
    """The i-th sound of a kind, cycling (sorted, so the same video always gets the same sounds)."""
    files = sorted((ASSETS / "sfx" / kind).glob("*.mp3"))
    return files[i % len(files)] if files else None


def reaction(name):
    p = next(iter(sorted((ASSETS / "reactions").glob(f"{name}.*"))), None)
    return p


def plan_fx(kills, deaths, callouts, clutches, funny, total):
    """Output-time events -> (sounds [(t, file, gain)], images {file: [(a, b)]}). Every kill gets a hit; callouts get
    their own sound; deaths and funny moments get a reaction image plus a sound, at most one reaction per 45 s
    so it never turns into noise."""
    sounds, images, last = [], {}, -REACT_GAP
    add = lambda t, kind, i: (f := sfx(kind, i)) and sounds.append((round(t, 2), f, GAIN[kind]))
    for i, t in enumerate(kills):
        add(t, "kill", i)
    for i, (t, text) in enumerate(callouts):
        add(t, "multikill" if "KILL" in text or text == "RAMPAGE" else "objective", i)
    for i, t in enumerate(clutches):
        add(max(0, t - 0.5), "whoosh", i)
    nd = nf = 0
    for t, kind in sorted([(t, "death") for t in deaths] + [(t, "funny") for t in funny]):
        if t - last < REACT_GAP or t + REACT_LEN > total:
            continue
        pool, n = (DEATH_REACTIONS, nd) if kind == "death" else (FUNNY_REACTIONS, nf)
        img = reaction(pool[n % len(pool)])
        if not img:
            continue
        images.setdefault(img, []).append((round(t, 2), round(t + REACT_LEN, 2)))
        add(t, "fail" if kind == "death" else "funny", n)
        nd, nf = (nd + 1, nf) if kind == "death" else (nd, nf + 1)
        last = t
    return sorted(sounds, key=lambda s: s[0]), images


# ---------- rendering ----------

def render(video, gs, ge, keep, zooms, out, src_w, src_h, overlays=(), sounds=(), images=None):
    """One ffmpeg pass (no joins, so no audio clicks): keep the intervals, punch in on the zoom times, pop the
    reaction images, then draw the text overlays (all in output time). The game audio is levelled (the recordings
    are very quiet, about -58 dB) and the sound effects are mixed on top."""
    rel = [(a - gs, b - gs) for a, b in keep]
    total = sum(b - a for a, b in keep)
    sel = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in rel)
    on = lambda spans: "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in spans)
    zw, zh = shorts.even(src_w / ZOOM), shorts.even(src_h / ZOOM)
    inputs, k = [], 1
    graph = f"[0:v]select='{sel}',setpts=N/FRAME_RATE/TB[v0];"
    cur = "v0"
    if zooms:
        graph += (f"[v0]split[m][z];[z]crop={zw}:{zh}:(iw-{zw})/2:(ih-{zh})/2,scale={src_w}:{src_h}[zz];"
                  f"[m][zz]overlay=0:0:enable='{on(zooms)}'[v1];")
        cur = "v1"
    for j, (img, spans) in enumerate((images or {}).items()):
        inputs += ["-loop", "1", "-t", f"{total:.2f}", "-i", str(img)]
        graph += (f"[{k}:v]scale=-2:{int(src_h * 0.42)},format=rgba[r{j}];"
                  f"[{cur}][r{j}]overlay=x=W-w-50:y=H*0.15:eof_action=pass:enable='{on(spans)}'[vr{j}];")
        cur, k = f"vr{j}", k + 1
    graph += f"[{cur}]" + (",".join(overlays) if overlays else "null") + "[v];"
    graph += f"[0:a:0]aselect='{sel}',asetpts=N/SR/TB,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[g]"
    mix = ["[g]"]
    for j, (t, f, gain) in enumerate(sounds):
        inputs += ["-i", str(f)]
        ms = int(t * 1000)
        graph += f";[{k}:a]aresample=48000,volume={gain},adelay={ms}|{ms}[s{j}]"
        mix.append(f"[s{j}]")
        k += 1
    graph += (f";{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,alimiter=limit=0.95[a]"
              if sounds else ";[g]alimiter=limit=0.95[a]")
    script = out.with_suffix(".filter.txt")
    script.write_text(graph, encoding="utf-8")
    try:
        run(["ffmpeg", "-v", "error", "-y", "-ss", f"{gs:.2f}", "-t", f"{ge - gs:.2f}", "-i", str(video), *inputs,
             "-/filter_complex", str(script), "-map", "[v]", "-map", "[a]",
             "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "24", "-b:v", "6M", "-maxrate", "9M", "-bufsize", "18M",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
    finally:
        script.unlink(missing_ok=True)


def thumbnail(video, t, text, out):
    text = re.sub(r"[^\x20-\x7E]", "", str(text or "")).strip().upper()[:30]
    vf = "scale=1280:720"
    if text:
        f = shorts.TXT / f"{out.stem.replace(' ', '_')}_thumb.txt"
        shorts.TXT.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        font = shorts.FONT if shorts.FONT.exists() else Path("C:/Windows/Fonts/arialbd.ttf")
        vf += (f",drawtext=fontfile={fesc(font)}:textfile={fesc(f)}:expansion=none:fontcolor=white:borderw=10"
               f":bordercolor=black:fontsize={fit_size(text, 1180, 170)}:x=(w-text_w)/2:y=h*0.06")
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-vf", vf, "-q:v", "2", str(out)])


def fix_title(title):
    """The model often writes the whole title in capitals; the channels capitalise one word ("This Build NEEDS A Nerf!")."""
    title = re.sub(r"\s+", " ", str(title or "")).strip()[:90]
    if not title.isupper():
        return title
    words = [w[:1].upper() + w[1:].lower() for w in title.split(" ")]  # not str.title(): it writes "Richard'S"
    i = max(range(len(words)), key=lambda j: len(re.sub(r"\W", "", words[j])) if j else 0)  # longest, not the first
    words[i] = words[i].upper()
    return " ".join(words)


def clock(t):
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


# ---------- per game ----------

def edit_game(video, stem, n, gs, ge, windows, scan_dir, model, prompts, used_titles=(), text_only=False):
    t0 = time.time()
    name = f"{stem} game {n}"
    out_dir = EDITED / stem
    final = out_dir / f"{name}.mp4"
    out_dir.mkdir(parents=True, exist_ok=True)
    gw = [w for w in windows if gs - 10 <= w["start"] < ge]
    feeds(video, gw, scan_dir, WORK / f"{stem}_edit", model, prompts[3])
    keep = plan_edit(gw, gs, ge)
    total = sum(b - a for a, b in keep)
    kill_ev, death_ev = kill_events(gw)
    kills, deaths = len(kill_ev), len(death_ev)
    callouts = [(o, text) for t, text in event_callouts(gw, kill_ev) if (o := to_output(t, keep)) is not None]
    clutches = [w["start"] + min(max(float(w.get("peak_offset_sec") or 7), 0), 15)
                for w in gw if str(w.get("clutch")).lower() == "true"]
    zooms = []
    punch = sorted([o for t, _ in kill_ev if (o := to_output(t, keep)) is not None] + [o for o, _ in callouts]
                   + [o for t in clutches if (o := to_output(t, keep)) is not None])
    for o in punch:
        if not zooms or o - zooms[-1][1] > 2:
            zooms.append((max(0, o - ZOOM_PRE), min(total, o + ZOOM_POST)))
    words = json.loads((scan_dir / "transcript.json").read_text(encoding="utf-8")) \
        if (scan_dir / "transcript.json").exists() else []
    captions = caption_chunks(words, keep)
    outs = lambda ts: [o for t in ts if (o := to_output(t, keep)) is not None]
    funny = [w["start"] + min(max(float(w.get("peak_offset_sec") or 7), 0), 15) for w in gw
             if str(w.get("angle", "")).lower() in ("funny", "fail")]
    sounds, images = plan_fx(outs(t for t, _ in kill_ev), outs(t for t, _ in death_ev), callouts, outs(clutches),
                             outs(funny), total)
    print(f"  {name}: {(ge - gs) / 60:.1f} min match -> {total / 60:.1f} min ({100 * total / (ge - gs):.0f}%), "
          f"{len(keep)} pieces, {len(zooms)} zooms, {len(callouts)} callouts, {len(captions)} captions, "
          f"{len(sounds)} sounds, {sum(map(len, images.values()))} reactions, about {kills} kills / {deaths} deaths")
    src_w, src_h = (int(x) for x in subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0",
         str(video)], capture_output=True, text=True, check=True).stdout.strip().split(","))
    part = out_dir / f"{name}.partial.mp4"

    # text: the script fixes the facts and the times, the model only names things (Prompt 6). Written before the
    # render because the title also goes on the title card.
    actions = [w["start"] for w in gw if label(w) == "action"]
    chaps = chapter_times(keep, actions, total)
    top = sorted((w for w in gw if to_output(w["start"], keep) is not None and label(w) == "action"),
                 key=lambda w: (-int(w.get("richard_kills") or 0), -float(w.get("excitement") or 0)))[:6]
    moments = "\n".join(f"- {clock(to_output(w['start'], keep))} {w.get('what_happens', '')}"
                        for w in sorted(top, key=lambda w: w["start"])) or "- (none)"
    chap_txt = "\n".join(f"{i + 1}. {clock(t)}" for i, t in enumerate(chaps)) or "(none)"
    text = ollama_json(model, shorts.fill(prompts[5], kills=kills, deaths=deaths, moments=moments, chapters=chap_txt,
                                          used_titles="; ".join(used_titles) or "(none)")) or {}
    names = text.get("chapters") if isinstance(text.get("chapters"), list) else []
    title = fix_title(text.get("title")) or name
    if title.lower() in {u.lower() for u in used_titles}:  # the model often ignores "write a different one"
        hook = next((str(w.get("hook")) for w in top if w.get("hook")), "")
        title = f"{title}: {fix_title(hook)}" if hook else f"{title} (Game {n})"
    lines = [title, "", str(text.get("description") or "")]
    if chaps:
        lines += [""] + [f"{clock(t)} {str(names[i]) if i < len(names) and names[i] else f'Part {i + 1}'}"
                         for i, t in enumerate(chaps)]
    lines += ["", "#deadlock"]
    if not text_only:
        overlays = overlay_filters(re.sub(r"\W", "_", name), title, callouts, captions, total)
        render(video, gs, ge, keep, zooms, part, src_w, src_h, overlays, sounds, images)
        part.replace(final)  # only a finished video gets the real name
    # text and thumbnail only after the video, so a stopped run never leaves them out of step with it
    (out_dir / f"{name}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    best = top[0]["start"] + 7 if top else gs + (ge - gs) / 2
    thumbnail(video, best, text.get("thumbnail_text"), out_dir / f"{name}.jpg")
    print(f"    -> {final} ({(time.time() - t0) / 60:.0f} min) title: {lines[0]}")
    return lines[0]


def edit_recording(arg, model="qwen3.5:9b", text_only=False, force=False):
    """Edit every unedited game of one recording (text_only: rewrite the text and thumbnail of edited ones).
    Returns False if any game failed."""
    stem = Path(arg).stem
    video = find_recording(stem, arg if str(arg).lower().endswith((".mkv", ".mp4")) else None)
    games_dir = FULL_GAMES / stem
    mkvs = sorted(games_dir.glob("*.mkv"), key=lambda p: int(re.search(r"game (\d+)", p.stem)[1]))
    todo = [p for p in mkvs if force or (EDITED / stem / f"{p.stem}.mp4").exists() == text_only]
    if not todo:
        print(f"- {stem}: nothing to edit")
        return True
    if not video:
        print(f"- {stem}: source recording not found in {', '.join(map(str, RECORDING_DIRS))}; skipped")
        return False
    scores, scan_dir = recording_windows(stem)
    windows = list(scores.values())
    if not windows or not all("fighting" in w and "downtime_frames" in w for w in windows[:50]):
        print(f"- {stem}: scanned with an older version (no fighting/downtime facts); rescan it with "
              f"'python shorts.py scan' first (that also recuts its clips). Skipped")
        return False
    spans = game_spans(stem, duration(video))
    print(f"- {stem}: {len(todo)} game(s) to edit, source {video}")
    prompts = load_prompts()
    used = [] if text_only or force else [t.splitlines()[0] for t in (f.read_text(encoding="utf-8")
                                                          for f in (EDITED / stem).glob("*.txt")) if t.strip()]
    ok = True
    for p in todo:
        n = int(re.search(r"game (\d+)", p.stem)[1])
        if n > len(spans):
            print(f"  {p.name}: no matching game in the clock readings; skipped")
            ok = False
            continue
        gs, ge = spans[n - 1]
        if abs(duration(p) - (ge - gs)) > 6:  # the .mkv was cut from these same readings; if not, don't guess
            print(f"  {p.name}: length {duration(p):.0f}s doesn't match the clock readings ({ge - gs:.0f}s); skipped")
            ok = False
            continue
        try:
            used.append(edit_game(video, stem, n, gs, ge, windows, scan_dir, model, prompts, used, text_only))
        except subprocess.CalledProcessError as e:
            print(f"  {p.name}: ffmpeg failed: {e.stderr.decode(errors='replace')[-300:] if e.stderr else e}")
            ok = False
    return ok


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    if args == ["selftest"]:
        return selftest()
    shorts.keep_awake()
    shorts.ensure_ollama()
    text_only = "--retitle" in args  # rewrite titles, chapters and thumbnails of already-edited games, no re-render
    force = "--redo" in args          # re-edit games that are already done (after changing the edit rules)
    args = [a for a in args if a not in ("--retitle", "--redo")]
    targets = args or sorted(p.name for p in FULL_GAMES.iterdir() if p.is_dir())
    results = [edit_recording(t, text_only=text_only, force=force) for t in targets]
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()

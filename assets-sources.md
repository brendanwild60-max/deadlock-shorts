# Meme images, music and sound effects: what's safe to use

Research 2026-12-03. The risk on YouTube isn't usually a lawsuit. It's a Content ID claim, which takes the video's ad money or blocks it. Automated claims don't consider fair use. These are notes, not legal advice. Check each source's license page before relying on it.

## Sound effects

| Source | License | Credit needed | Sign-in to download | Notes |
|---|---|---|---|---|
| [YouTube Audio Library](https://support.google.com/youtube/answer/3376882) (in YouTube Studio) | YouTube's own | only on tracks marked Creative Commons | yes, your YouTube account | safest for YouTube: YouTube knows these files |
| [Mixkit](https://mixkit.co/terms/) | Mixkit Sound Effects Free License | no | no | free for YouTube and commercial use; one review flagged a conflicting notice, so check each sound's page |
| [Freesound](https://freesound.org/help/faq) | per sound: CC0, CC BY or CC BY-NC | CC0 no; CC BY yes | yes (free account) | filter to **CC0** only. Skip CC BY-NC: no monetised use |
| [Pixabay](https://pixabay.com/service/faq/) | Pixabay Content License | no | free account | fine for sound effects; see the music note |

## Music

| Source | Credit needed | Content ID risk | Notes |
|---|---|---|---|
| [YouTube Audio Library](https://support.google.com/youtube/answer/3376882) | only on CC tracks; filter "Attribution not required" | lowest | standard-license tracks are for YouTube only |
| [NCS (NoCopyrightSounds)](https://ncs.io/usage-policy) | yes: artist and song in the description | low if you follow their policy | the classic gaming and montage sound; monetisation allowed |
| [Pixabay Music](https://pixabay.com/service/faq/) | no | **some tracks do get claimed**: their composers registered them with Content ID | a claim can be disputed with Pixabay's license certificate, but it still happens |

**Avoid:** chart songs, TikTok sounds, and "meme sound" packs of unknown origin (re-uploads of other people's audio). They're what gets claimed.

## Meme and reaction images

- **Real meme images** (reaction pictures, "Among Us", "Truth Nuke", film stills) belong to someone. Fair use is decided case by case, and YouTube's automated systems can demonetise anyway. Not safe to insert automatically.
- **Safe alternatives:**
  - **Emoji as reactions.** [Google Noto Emoji](https://github.com/googlefonts/noto-emoji) images are Apache 2.0: free to use, including commercially, with the license kept on record. A huge 💀, 😂, 🔥 or 🤡 popped over a fail reads as a meme.
  - **Our own text memes:** "SKILL ISSUE", "BRUH", "HE'S COOKED", in the same style as the callouts. We make them, so we own them.
  - **Deadlock itself.** Valve's video policy allows monetised videos of its games. It objects only to redistributing game assets on their own (voice lines, music, items). Freeze frames and zooms from Richard's own footage are fully his.
  - **[Openverse](https://openverse.org) / Wikimedia Commons, filtered to CC0:** free, but mostly stock photos, not memes.

## How the editor would use them (not built yet)

- `assets/sfx/` (in subfolders `kill/`, `multikill/`, `objective/`, `whoosh/`, `fail/`): a sound on each callout, zoom and fail
- `assets/music/`: a quiet music bed under the whole video, turned down further whenever someone is talking
- `assets/reactions/`: emoji or our own text memes on deaths and fails
- `assets/credits.txt`: credit lines added to every video's description automatically (NCS and CC BY need this)

## What's in `assets/` now (downloaded 2026-12-03)

- `assets/sfx/`: 22 sound effects from Mixkit, about 2 MB, all 1-10 s long. License: `assets/licenses/mixkit-sound-effects-free-license.txt` (copied from mixkit.co/license on 2026-12-03: free for YouTube and commercial use, no credit needed; don't redistribute the files on their own or register them with a rights-management service). Every file and its Mixkit number is listed in `assets/licenses/sfx-sources.txt`.
  - `whoosh/` (3): zooms and cuts
  - `kill/` (3): punch and bass hits
  - `multikill/` (3): big impacts and an achievement bell
  - `objective/` (3): explosions
  - `fail/` (5): trombone, failure piano, buzzer, clown horn
  - `funny/` (3): crowd laugh, cartoon laugh, boing
  - `win/` (2): crowd cheering, level complete
- `assets/reactions/emoji/`: 16 Google Noto Emoji at 512x512 (💀 😂 🤣 😭 🔥 🤡 😳 💯 🐐 🧠 😬 🫡 👀 😤 🗿 🙏). Apache 2.0, per the project's README. License: `assets/licenses/noto-emoji-LICENSE-Apache-2.0.txt`; list: `assets/licenses/emoji-sources.txt`.

## Meme search results

- **Real memes aren't available licence-safely.** Several owners actively enforce: Trollface is licensed by its creator, Matt Furie has gone after Pepe, and "This is Fine" belongs to KC Green. Others come from photos someone owns (Doge, "Distracted Boyfriend") or from games (Among Us).
- **Public-domain art works as meme-style reactions.** Found via Openverse (openverse.org), filtered to CC0 from museum and Wikimedia sources:
  - Rembrandt's laughing-man etching ("Laughing Man in a Gorget", The Met, CC0): for laughs
  - Munch, *The Scream* (1893, public domain): for panic
  - a vanitas still life with a skull (CC0): for deaths (the 💀 emoji covers this too)
  - *Not used:* Goya's *Saturn Devouring His Son*. It's public domain but too graphic: YouTube can limit ads on violent imagery.
- **Labels can be wrong.** Openverse's Flickr results often carry a "public domain mark" the uploader added themselves. Only museum and Wikimedia CC0 sources are trusted here.
- **Best automatic option:** emoji plus our own text memes ("SKILL ISSUE", "BRUH", "HE'S COOKED"), which we own outright.
- **Downloaded to `assets/reactions/art/`.** Each was checked at its original source, not the Openverse mirror. Sources: `assets/licenses/art-sources.txt`.
  - `laughing-man.jpg`: "Laughing Man in a Gorget", Jan Georg van Vliet after Rembrandt, 1625-40. The Met, object 394177, Open Access public domain. 526x624; the full-size original is on the Met page.
  - `the-scream.jpg`: Edvard Munch, *The Scream*, 1893, National Gallery of Norway. Public domain on Wikimedia Commons. 1920x2383.
  - `vanitas-skull.jpg`: Adriaen Coorte, *Vanitas Still Life with Skull and Hourglass*. Public domain on Wikimedia Commons. 1920x2386.

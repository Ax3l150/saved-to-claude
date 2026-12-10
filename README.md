# saved-to-claude

**Save a video on your phone. Open it in Claude.**

![saved-to-claude demo: save a video to the "claude" collection, ask Claude, get what's in it](docs/demo.gif)

You scroll TikTok or Instagram, see something worth thinking about, and tap *Save → "claude"*.
Later, in Claude Desktop or Claude Code, you say:

> check my claude collection

and Claude gets each one **as if you had handed it the video**:
- **what it shows:** a contact sheet with a frame every few seconds, so it sees the screen, the
  on-screen text, and the game or the recipe;
- **what it says:** a timestamped transcript;
- **what's around it:** the caption, the top comments, and any links.

Photo posts and carousels work too: Claude sees every picture. Then it's ready to summarise, compare,
turn into notes, steal the hook from, whatever you need.

It goes easy on your Claude usage: a video's frames arrive as **one contact-sheet image**, not 16
separate ones.

No more screen-recording, downloading, and dragging files around.

**[⬇ Download for Claude Desktop](https://github.com/Ax3l150/saved-to-claude/releases/latest/download/saved-to-claude.mcpb)**,
then drag it onto the Claude window ([details](#install)).

## Demo

```mermaid
flowchart LR
    A["📱 Save video<br/>→ collection 'claude'"] --> B["💬 'check my claude collection'"]
    B --> C["digest, for each video:<br/>1 contact sheet + transcript<br/>+ caption, comments, links"]
    C --> F["Claude answers<br/>about what it saw and heard"]
```

**1. On your phone:** tap *Save → `claude`* on any TikTok, Reel or photo post. That's all you do there.

**2. In Claude, once:**

> **You:** set up saved-to-claude
>
> **Claude:** Which apps do you save videos in: TikTok, Instagram, or both? *(It opens a login window
> and asks for your collection links. About 2 minutes.)*

**3. Every day after:**

> **You:** check my claude collection and tell me what's worth my time
>
> **Claude:** You have 21 new videos. The three worth your time:
> 1. **@example.creator's editing tools.** The one that turns long videos into shorts is open source;
>    the creator posted the GitHub link in a reply, so you don't need to comment "tools".
> 2. …

**What Claude receives for each video:** this text, plus one contact-sheet image of the video.

```markdown
# TikTok video by @example.creator
Link: https://www.tiktok.com/@example.creator/video/7700000000000000000
Duration: 00:42  |  Language: en  |  Likes: 18200  |  Views: 240000

## Caption
3 free tools that replaced my video editor 🤯 comment "tools" and I'll send the list

## Transcript
[00:00] I stopped paying for a video editor, and here are the three free tools I use instead.
[00:31] And number three, the best one, turns one long video into ten shorts.

## Heads-up
The creator asks viewers to comment "tools" to receive the resource, so it is most likely sent by DM…

## Links found (caption + comments)
- https://github.com/example/short-maker

## Top comments
- @example.creator (CREATOR) replying to @viewer1 [212 likes]: the third one is github.com/example/short-maker

## What it shows: the image below is the video (14 frames, 4 per row, read left to right, top to bottom)
#1 00:00, #2 00:03, #3 00:06, …
```

The contact sheet is what makes videos with no speech readable: a silent slideshow of tips, a game
clip, a design before-and-after. Need more detail on one video? `get_video(url, frames="all")` sends
every frame on its own.

*Example creators and videos are made up; the output format is exactly what the tool returns.*
**[Full walkthrough → DEMO.md](DEMO.md)**

## How it works

```
Phone: Save video → collection "claude"
                          │
Claude  ──MCP──►  saved-to-claude (runs on your computer)
                    1. reads your "claude" collection (your own login)
                    2. downloads new videos            (yt-dlp / gallery-dl)
                    3. extracts frames + contact sheet (ffmpeg, bundled)
                    4. transcribes the audio offline   (faster-whisper, guided by the caption)
                    5. reads top comments + links      (the creator's replies first)
                    6. hands Claude the text + one contact sheet per post
```

| Platform  | Collections | Single links | Status |
|-----------|-------------|--------------|--------|
| TikTok    | ✅ Favorites → Collections | ✅ | tested (videos and photo posts) |
| Instagram | ✅ Saved → Collections     | ✅ | tested (reels, videos, photo posts and carousels) |
| Facebook  | ❌ | ❌ | planned |

## Install

### Claude Desktop: one click (recommended)

1. Download **`saved-to-claude.mcpb`** from the
   [latest release](https://github.com/Ax3l150/saved-to-claude/releases/latest).
2. **Drag the file onto the Claude Desktop window** and click **Install**. You can leave the fields empty.
   Don't double-click it: Windows may open it in Notepad, which shows it as random characters.
3. Open a new chat and say **"set up saved-to-claude"**.

No Python, terminal, or config file needed. The first start takes a minute or two while it sets itself up.

### Claude Code

You need [uv](https://docs.astral.sh/uv/).

```bash
claude mcp add saved-to-claude -- uvx --from git+https://github.com/Ax3l150/saved-to-claude saved-to-claude
```

### Claude Desktop, manual config (if you prefer not to use the extension)

You need [uv](https://docs.astral.sh/uv/). Settings → Developer → Edit config, and add:

```json
{
  "mcpServers": {
    "saved-to-claude": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Ax3l150/saved-to-claude", "saved-to-claude"]
    }
  }
}
```

Restart Claude Desktop.

## Setup (once, about 2 minutes)

Just tell Claude **"set up saved-to-claude"**. It asks which apps you use, opens the login window,
and asks for your collection links. Everything is stored on your own computer, in `~/.saved-to-claude/`,
so each person's install uses only their own accounts.

Or do it by hand:

1. **Create the collection.** Name it `claude`.
   - *TikTok app:* Profile → Favorites (bookmark icon) → Collections → **+** → `claude`.
   - *Instagram app:* Profile → ☰ → Saved → **+** → `claude`.
2. **Give the collection link.** Paste it to Claude, or run `saved-to-claude set-collection <link>`.
   - *TikTok:* open the collection → Share → Copy link.
     Looks like `https://www.tiktok.com/@you/collection/claude-7371330159376370462`
   - *Instagram (on a computer):* instagram.com → Profile → Saved → `claude`, then copy the address bar.
     Looks like `https://www.instagram.com/you/saved/claude/17912345678901234/`
3. **Log in once.** Ask Claude to run `login`, or in a terminal:
   ```bash
   uvx --from git+https://github.com/Ax3l150/saved-to-claude saved-to-claude login
   ```
   A browser window opens (the Edge or Chrome you already have). Log in to TikTok and/or Instagram
   as usual, and the window closes by itself once you're in. The tool keeps **only those two sites'
   cookies**, in `~/.saved-to-claude/cookies.txt`.
   Your password goes to the real site and never passes through this tool.

   *Already use Firefox?* `saved-to-claude set-cookies firefox` reads its cookies directly.

## Use

In Claude:

- "check my claude collection"
- "what's new in my claude collection? summarise each one in 3 bullets"
- "compare the hooks of the last 5 videos I saved"
- "open this: https://www.tiktok.com/@someone/video/123…" (any single link works too)

Tools exposed to Claude:

| Tool | What it does |
|------|--------------|
| `digest(limit)` | Goes through the newest posts: for each, one contact sheet plus caption, transcript, top comments and links. `frames="none"` makes it a text-only quick list. |
| `get_video(url, frames)` | One video in full. `frames="sheet"` (default) sends one contact-sheet image, `"all"` sends every frame, `"none"` sends text only. `refresh=true` reprocesses it. Cached. |
| `check_collection` | Lists videos in your collection(s) not handed to Claude yet, without processing them |
| `mark_done(keys)` | Stops a video from showing up again |
| `setup_status` / `set_collection` / `set_cookies` / `login` | Setup |

Everything is stored in `~/.saved-to-claude/` (override with `STC_DATA_DIR`):

```
videos/tiktok_7059698374567611694/
  video.mp4
  frames/0001.jpg …
  sheet.jpg          all frames in one image
  transcript.md
  meta.json
config.json   cookies.txt   done.json
```

## Configuration

`~/.saved-to-claude/config.json`:

| Key | Default | |
|-----|---------|---|
| `frame_interval` | `2.0` | seconds between frames |
| `max_frames` | `16` | cap per video (long videos get spaced-out frames) |
| `frame_width` | `512` | px |
| `transcribe` | `true` | |
| `whisper_model` | `base` | `tiny`, `base`, `small`, `medium`, `large-v3`. Bigger is more accurate and slower. |
| `keep_video` | `true` | keep the .mp4 after processing |

Env overrides: `STC_TIKTOK_COLLECTION`, `STC_INSTAGRAM_COLLECTION`, `STC_COOKIES_BROWSER`,
`STC_COOKIES_FILE`, `STC_WHISPER_MODEL`, `STC_TRANSCRIBE`, `STC_DATA_DIR`.

## CLI (to test without Claude)

```bash
saved-to-claude status
saved-to-claude login
saved-to-claude check
saved-to-claude get <video-url>
```

## Troubleshooting

- **"The collection came back empty"**: you aren't logged in, or the login expired. Run `login` again.
- **Chrome/Edge cookie errors on Windows**: those browsers lock their cookie database. Use `login`, which
  doesn't need it.
- **The first `get_video` is slow**: the first run downloads the whisper model (~150 MB for `base`).
  After that it's quick.
- **TikTok or Instagram changed something and it broke**: update the downloaders with
  `uv cache clean` (uvx) or `pip install -U yt-dlp gallery-dl`.

## Responsible use

This tool automates what you could do by hand with your own account: open your own saved videos and
look at them. It is meant for **personal study and analysis**.

- Automated access to a logged-in account is against TikTok's and Instagram's terms of service. The
  tool goes slowly (rate-limited, only your one collection), but **you use it at your own risk** to
  your account.
- Don't re-upload or redistribute other people's videos.
- `cookies.txt` gives access to your accounts. Never share it or commit it.

## Roadmap

- [x] Contact sheet instead of separate frames (v0.2)
- [x] Caption-guided transcription, so names like "Claude" are spelled right (v0.2)
- [x] Top comments, creator replies, links, and "comment X to get it" detection (v0.2)
- [x] Claude sees every post by default (one contact sheet each), photo posts and carousels included (v0.2.2)
- [ ] `search_videos` across everything already processed
- [ ] Per-collection instructions (`claude-recipes` → recipe card)
- [x] One-click Claude Desktop extension (.mcpb) and guided setup (v0.2.1)
- [x] Demo GIF in this README (source: `docs/demo/demo.html`, rebuild with `python docs/demo/capture.py`)
- [ ] A real screen recording to go with it
- [ ] Facebook saved collections
- [ ] Optionally un-save a video from the collection once processed
- [ ] Scene-change frame selection, instead of a fixed interval
- [ ] Use the platform's own captions when they exist, which is faster than whisper
- [ ] Publish to PyPI (`uvx saved-to-claude`)

## License

MIT

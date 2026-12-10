# saved-to-claude

**Save a video on your phone. Open it in Claude.**

You scroll TikTok or Instagram, see something worth thinking about, and tap *Save → "claude"*.
Later, in Claude Desktop or Claude Code, you say:

> check my claude collection

and Claude gets every new video as **frames + a timestamped transcript + the caption**, ready to summarise,
compare, turn into notes, steal the hook from, whatever you need.

No more screen-recording, downloading, and dragging files around.

```
Phone: Save video → collection "claude"
                          │
Claude  ──MCP──►  saved-to-claude (runs on your computer)
                    1. reads your "claude" collection (your own login)
                    2. downloads new videos            (yt-dlp / gallery-dl)
                    3. extracts frames                 (ffmpeg, bundled)
                    4. transcribes the audio offline   (faster-whisper)
                    5. hands text + images to Claude
```

| Platform  | Collections | Single links | Status |
|-----------|-------------|--------------|--------|
| TikTok    | ✅ Favorites → Collections | ✅ | MVP |
| Instagram | ✅ Saved → Collections     | ✅ | MVP |
| Facebook  | ❌ | ❌ | planned |

## Install

You need **Python 3.10+** and [uv](https://docs.astral.sh/uv/) (or pip).

### Claude Code

```bash
claude mcp add saved-to-claude -- uvx --from git+https://github.com/YOUR-GITHUB-USER/saved-to-claude saved-to-claude
```

### Claude Desktop

Settings → Developer → Edit config, and add:

```json
{
  "mcpServers": {
    "saved-to-claude": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/YOUR-GITHUB-USER/saved-to-claude", "saved-to-claude"]
    }
  }
}
```

Restart Claude Desktop.

## Setup (once, about 2 minutes)

Just tell Claude **"set up saved-to-claude"**. It will walk you through it. Or do it by hand:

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
   uvx --from git+https://github.com/YOUR-GITHUB-USER/saved-to-claude saved-to-claude login
   ```
   A browser window opens (the Edge or Chrome you already have). Log in to TikTok and/or Instagram
   as usual. The tool keeps **only those two sites' cookies**, in `~/.saved-to-claude/cookies.txt`.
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
| `check_collection` | Lists videos in your collection(s) not handed to Claude yet |
| `get_video(url)` | Caption, timestamped transcript, and frames (as images). Cached. |
| `mark_done(keys)` | Stops a video from showing up again |
| `setup_status` / `set_collection` / `set_cookies` / `login` | Setup |

Everything is stored in `~/.saved-to-claude/` (override with `STC_DATA_DIR`):

```
videos/tiktok_7059698374567611694/
  video.mp4
  frames/0001.jpg …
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

- [ ] Facebook saved collections
- [ ] Optionally un-save a video from the collection once processed
- [ ] Scene-change frame selection, instead of a fixed interval
- [ ] Use the platform's own captions when they exist, which is faster than whisper
- [ ] Publish to PyPI (`uvx saved-to-claude`)

## License

MIT

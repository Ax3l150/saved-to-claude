# Demo: what using saved-to-claude looks like

This walks through a real session, from saving a video on your phone to Claude working with it.
The creators and videos below are **made-up examples**. The flow, the tool calls, and the shape of
the output are exactly what the tool does.

```mermaid
flowchart LR
    A["📱 Phone: Save video<br/>→ collection 'claude'"] --> B["💬 Claude:<br/>'check my claude collection'"]
    B --> C["digest, for each video:<br/>1 contact sheet + transcript<br/>+ caption, comments, links"]
    C --> F["Answer about what<br/>it saw and heard"]
    F --> G["mark_done"]
```

---

## 1. On your phone: save, don't think

You're scrolling and see a video worth coming back to. Tap **Save**, then pick the **`claude`** collection.
That's all you do on the phone. Save five today and ten tomorrow; they wait for you.

## 2. First time only: "set up saved-to-claude"

> **You:** set up saved-to-claude
>
> **Claude:** Which apps do you save videos in: TikTok, Instagram, or both?
>
> **You:** both
>
> **Claude:** A browser window is opening on your computer. Log in to TikTok and Instagram there as you
> normally would; it closes by itself once you're in. Your password goes only to TikTok and Instagram.
>
> Then make a collection called `claude` in each app and send me its link: on TikTok, open the
> collection → Share → Copy link; on Instagram, go to instagram.com → Profile → Saved → claude and copy
> the address bar.
>
> **You:** *(pastes the two links)*
>
> **Claude:** Connected. I found 12 videos on TikTok and 9 on Instagram.

Setup takes about two minutes. Everything stays on your computer, in `~/.saved-to-claude/`.

## 3. Every day after: one sentence

> **You:** check my claude collection and tell me what's worth my time

Claude calls `digest`, which hands over each new video **as if you had given it the video**: one
contact-sheet image of what it shows, plus the caption, a timestamped transcript, the most useful
comments, and any links. The text part of one video looks like this:

```markdown
# TikTok video by @example.creator
Link: https://www.tiktok.com/@example.creator/video/7700000000000000000
Key: tiktok_7700000000000000000  |  Duration: 00:42  |  Language: en
Likes: 18200  |  Views: 240000

## Caption
3 free tools that replaced my video editor 🤯 comment "tools" and I'll send the list #ai #editing

## Transcript
[00:00] I stopped paying for a video editor, and here are the three free tools I use instead.
[00:05] Number one cuts your silences automatically...
[00:19] Number two writes captions in your style...
[00:31] And number three, the best one, turns one long video into ten shorts.

## Heads-up
The creator asks viewers to comment "tools" to receive the resource, so it is most likely sent by
DM and not public. Check the links and the creator's comments below; otherwise name what is shown
so the user can find it.

## Links found (caption + comments)
- https://github.com/example/short-maker

## Top comments
- @example.creator (CREATOR) replying to @viewer1 [212 likes]: the third one is github.com/example/short-maker
- @viewer2 [96 likes]: number two is the one I didn't know, thanks

## What it shows: the image below is the video (14 frames, 4 per row, read left to right, top to bottom)
#1 00:00, #2 00:03, #3 00:06, …
```

So Claude can answer with what's **in** the videos, not just their titles:

> **Claude:** You have 21 new videos. The three worth your time:
>
> 1. **@example.creator's editing tools.** The one that turns long videos into shorts is open source
>    (the creator posted the GitHub link in a reply, so you don't need to comment "tools").
> 2. ...
>
> Want me to open any of them in more detail?

## 4. Claude sees every video: one image, not sixteen

Each video's **contact sheet** is every frame (one every few seconds, up to 16) tiled into a single
image. Claude reads the on-screen text, the UI, and what is happening from it, at a fraction of the cost
of sending each frame on its own.

That is what makes posts with **no speech** readable. A slideshow of tips set to music, a game clip, a
design before-and-after: their captions say little, but the pictures say everything. **Photo posts
and carousels** work the same way, with every picture on the sheet.

> **You:** open the first one, I want to read the small text in the interface

Claude calls `get_video(url, frames="all")`, which sends every frame separately for full detail.

## 5. Keep the list clean

> **You:** mark those done

Claude calls `mark_done`, and those videos won't come back next time.

---

## Things people ask it

- "Summarise each new video in three bullets."
- "Which of these mention a tool, and what is it?"
- "Compare the hooks of the last five videos I saved."
- "Turn the recipe in this one into a shopping list."
- "Make study notes from everything I saved this week."
- "Open this: https://www.tiktok.com/@someone/video/123…" (any single link works too)

## What it costs you

| | |
|---|---|
| Your time | About 2 minutes of setup, then one sentence |
| Your Claude usage | One contact-sheet image per video, not 16 frames; `digest(frames="none")` for a text-only list |
| Your data | Stays on your computer. Only TikTok and Instagram cookies are kept, nothing else |
| Money | Free and open source (MIT) |

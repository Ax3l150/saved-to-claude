"""The MCP server: the tools Claude sees."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys

import anyio
import anyio.from_thread
import anyio.to_thread
from mcp.server.mcpserver import Context, Image, MCPServer

from . import config as cfgmod
from . import media, sources, state

logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                    format="[saved-to-claude] %(levelname)s %(message)s")

INSTRUCTIONS = """\
saved-to-claude brings videos the user saved on TikTok / Instagram into this chat.
The user saves videos into a collection named "claude" on their phone.

Treat each video as if the user had handed it to you: you get what is SAID (transcript),
what is WRITTEN (caption, on-screen text in the frames, comments) and what is SHOWN
(a contact sheet: one image with a frame every few seconds, in reading order).
Look at the contact sheet, not only the text: many videos carry their meaning visually
(games, design, UI demos, cooking, fitness, memes, videos with music and no speech).
Describe what you see when it matters, and never guess a video's content from its caption
alone when you have its frames.

Typical flow when the user says "check my claude collection" (or similar):
1. digest -> for each new video: caption, transcript, top comments, links AND its
   contact sheet. (check_collection only lists them, without processing.)
2. For a closer look at one video, get_video(url, frames="all") sends every frame
   separately (heavier; use it when detail matters, e.g. reading small on-screen text).
3. Do what the user asked (summarise, compare, extract steps, find the tool shown...).
4. mark_done(keys) so they don't come back next time (ask the user first if unsure).
If the user only wants a quick list, digest(frames="none") is text only.

Many saved videos say "comment X and I'll send you the link": the resource is then
usually not public. Look at the links and the creator's comments in the output, and
otherwise name what is shown so the user can search for it.

First-time setup (or when the user says "set up saved-to-claude"): call setup_status
and walk the user through its To-do list, one step at a time, in plain words:
- they create a collection named "claude" in the app and paste its link -> set_collection;
- login(platform) opens a browser window on their computer and returns at once: tell
  them to log in there and to tell you when the window has closed; then call
  setup_status again to confirm.
get_video also works with any single TikTok / Instagram link the user pastes.
"""

mcp = MCPServer("saved-to-claude", instructions=INSTRUCTIONS)


NAMES = {"tiktok": "TikTok", "instagram": "Instagram"}
HOW_TO_LINK = {
    "tiktok": "TikTok app: Profile > Favorites (bookmark icon) > Collections > + > name it 'claude'. "
              "Save videos into it. Then open it > Share > Copy link. "
              "Looks like https://www.tiktok.com/@user/collection/claude-7371330159376370462",
    "instagram": "Instagram app: Profile > menu > Saved > + > name it 'claude'. Save reels into it. "
                 "Then on a computer: instagram.com > Profile > Saved > 'claude', copy the address bar. "
                 "Looks like https://www.instagram.com/user/saved/claude/17912345678901234/",
}


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        # Not os.kill(pid, 0): on Windows signal 0 is CTRL_C_EVENT and would stop the process.
        import ctypes

        k = ctypes.windll.kernel32
        handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(handle, ctypes.byref(code))
        k.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _login_running() -> bool:
    p = cfgmod.data_dir() / "login.pid"
    try:
        return p.exists() and _pid_alive(int(p.read_text()))
    except ValueError:
        return False


def _setup_text(cfg: cfgmod.Config) -> str:
    from .login import logged_in_platforms

    logged = logged_in_platforms(cfg.cookies_file)
    lines = ["# saved-to-claude setup", ""]
    for p in ("tiktok", "instagram"):
        url = cfg.collections.get(p)
        if cfg.cookies_browser:
            login = f"cookies from {cfg.cookies_browser}"
        else:
            login = "logged in" if p in logged else "not logged in"
        lines.append(f"- {NAMES[p]}: collection {'set' if url else 'NOT SET'}, {login}"
                     + (f" ({url})" if url else ""))
    lines.append(f"- Transcription: {'whisper ' + cfg.whisper_model if cfg.transcribe else 'off'}")
    lines.append(f"- Data folder: {cfgmod.data_dir()}")
    if _login_running():
        lines.append("- A login window is open right now: the user should finish logging in there.")

    todo = []
    if not cfg.collections:
        todo.append("Ask which app(s) the user saves videos in (TikTok, Instagram or both), then for "
                    "each: tell them how to make the collection and paste its link, then call "
                    "set_collection(url).\n  * " + "\n  * ".join(HOW_TO_LINK.values()))
    for p in cfg.collections:
        if not cfg.cookies_browser and p not in logged:
            todo.append(f"Call login('{p}'): a browser window opens on the user's computer. Tell them to "
                        f"log in to {NAMES[p]} there and wait until the window closes by itself, then "
                        "to tell you. Then call setup_status to confirm.")
    if todo:
        lines += ["", "## To do"] + [f"{i + 1}. {t}" for i, t in enumerate(todo)]
        lines += ["", "Other apps can be added later with set_collection. Firefox users can call "
                      "set_cookies(browser='firefox') instead of login."]
    else:
        lines += ["", "Ready. Call digest (or check_collection)."]
    return "\n".join(lines)


@mcp.tool()
def setup_status() -> str:
    """Show the current configuration and what is still missing, with instructions for the user."""
    return _setup_text(cfgmod.load())


@mcp.tool()
def set_collection(url: str) -> str:
    """Save the link of the user's 'claude' collection (TikTok or Instagram)."""
    platform = sources.platform_of(url)
    if not platform or not sources.is_collection(url):
        return ("That is not a collection link. Expected something like "
                "https://www.tiktok.com/@user/collection/claude-123 or "
                "https://www.instagram.com/user/saved/claude/123/")
    cfg = cfgmod.load()
    cfg.collections[platform] = url.split("?")[0]
    cfgmod.save(cfg)
    return f"Saved the {platform} collection.\n\n" + _setup_text(cfg)


@mcp.tool()
def set_cookies(browser: str | None = None, cookies_file: str | None = None) -> str:
    """Choose where login cookies come from: a browser name (firefox, chrome, edge, brave, safari,
    opera, vivaldi) or the path to an exported Netscape cookies.txt file."""
    cfg = cfgmod.load()
    if cookies_file:
        cfg.cookies_file, cfg.cookies_browser = cookies_file, None
    elif browser:
        cfg.cookies_browser, cfg.cookies_file = browser.lower().strip(), None
    else:
        return "Give either browser or cookies_file."
    cfgmod.save(cfg)
    return "Saved.\n\n" + _setup_text(cfg)


@mcp.tool()
def login(platform: str = "all") -> str:
    """Open a browser window on the user's computer to log in to TikTok and/or Instagram
    (platform: "all", "tiktok", "instagram"). Returns immediately; the window stays open up to
    10 minutes and closes by itself once logged in, keeping only those sites' cookies.
    Tell the user to look for the window, log in, and tell you when it closed; then call setup_status."""
    if platform not in ("all", "tiktok", "instagram"):
        return 'platform must be "all", "tiktok" or "instagram".'
    if _login_running():
        return "A login window is already open on the user's computer. Ask them to finish there."
    d = cfgmod.data_dir()
    log_file = open(d / "login.log", "w", encoding="utf-8")
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    proc = subprocess.Popen([sys.executable, "-m", "saved_to_claude", "login", platform],
                            stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT,
                            creationflags=flags)
    (d / "login.pid").write_text(str(proc.pid))
    return (f"A browser window is opening on the user's computer for {platform}. Tell them: log in "
            "there as usual (the password goes only to the real site), and wait until the window "
            "closes by itself, then tell me. If no window appears within a minute, call setup_status.")


@mcp.tool()
async def check_collection(platform: str = "all", include_done: bool = False, limit: int = 30) -> str:
    """List the videos in the user's 'claude' collection(s) that have not been handed to Claude yet.

    platform: "all", "tiktok" or "instagram". include_done: also list videos already marked done.
    Returns JSON: {"new": [{key, platform, url, title, author}], "errors": {...}}.
    """
    cfg = cfgmod.load()
    if not cfg.collections:
        return "No collection configured yet.\n\n" + _setup_text(cfg)
    done = state.load_done()
    out: dict = {"new": [], "already_done": 0, "errors": {}}
    for p, url in cfg.collections.items():
        if platform != "all" and p != platform:
            continue
        try:
            refs = await anyio.to_thread.run_sync(sources.list_collection, cfg, p, url, limit)
        except Exception as exc:
            out["errors"][p] = str(exc)
            continue
        if not refs:
            out["errors"][p] = sources.EMPTY_HINT
        for r in refs:
            if r.key in done and not include_done:
                out["already_done"] += 1
            else:
                out["new"].append(r.to_dict())
    if not out["errors"]:
        del out["errors"]
    return json.dumps(out, indent=2, ensure_ascii=False)


def _progress_fn(ctx: Context, total: int):
    step = 0

    def progress(msg: str) -> None:
        nonlocal step
        step += 1
        try:
            anyio.from_thread.run(ctx.report_progress, step, total, msg)
        except Exception:
            pass

    return progress


def _video_content(result: dict, frames: str) -> list:
    """Text block followed by the video's images, as MCP content."""
    if frames == "sheet" and not result.get("sheet"):
        frames = "all"  # no sheet could be made: fall back to separate frames
    content: list = [media.describe(result, frames=frames)]
    folder = media.video_dir(result["key"])
    if frames == "sheet":
        content.append(Image(path=folder / "sheet.jpg"))
    elif frames == "all":
        content += [Image(path=folder / f["file"]) for f in result["frames"]]
    return content


@mcp.tool(structured_output=False)
async def get_video(url: str, ctx: Context, frames: str = "sheet", refresh: bool = False) -> list:
    """Open one TikTok / Instagram video as if the user handed it to you: caption, timestamped
    transcript, top comments, links, and what it shows. Works with any pasted link too.

    frames: "sheet" (default) = ONE image with a frame every few seconds, tiled in reading order;
            "all" = every frame as its own image (up to 16; heavier, for reading small details);
            "none" = text only.
    refresh: re-download and re-process even if cached.
    First call can take a minute (download + transcription); results are cached."""
    cfg = cfgmod.load()
    try:
        ref = sources.ref_from_url(url)
    except sources.SourceError as exc:
        return [str(exc)]
    if refresh and ref.id:
        shutil.rmtree(media.video_dir(ref.key), ignore_errors=True)

    try:
        result = await anyio.to_thread.run_sync(media.process, cfg, ref, _progress_fn(ctx, 5))
    except Exception as exc:
        return [f"Could not open {url}:\n{exc}"]
    return _video_content(result, frames)


@mcp.tool(structured_output=False)
async def digest(ctx: Context, limit: int = 5, platform: str = "all", frames: str = "sheet") -> list:
    """Go through the newest not-yet-done videos of the 'claude' collection(s), each one as if the
    user handed it to you: caption, transcript, top comments, links, and its contact sheet (ONE
    image per video with a frame every few seconds, so you see what the video shows).
    frames: "sheet" (default), or "none" for a text-only quick list.
    Each new video takes ~20-60 s the first time (cached afterwards), so keep limit small."""
    cfg = cfgmod.load()
    if not cfg.collections:
        return ["No collection configured yet.\n\n" + _setup_text(cfg)]
    frames = "none" if frames == "none" else "sheet"  # "all" x many videos would be too heavy
    done = state.load_done()
    refs, errors = [], {}
    for p, url in cfg.collections.items():
        if platform != "all" and p != platform:
            continue
        try:
            found = await anyio.to_thread.run_sync(sources.list_collection, cfg, p, url, 30)
        except Exception as exc:
            errors[p] = str(exc)
            continue
        if not found:
            errors[p] = sources.EMPTY_HINT
        refs += [r for r in found if r.key not in done]
    total_new = len(refs)
    refs = refs[:max(1, limit)]

    head = [f"{total_new} new video(s); showing {len(refs)}."
            + (f" Call digest again with a bigger limit, or mark these done, to see the rest."
               if total_new > len(refs) else "")]
    if errors:
        head += [f"{p}: {e}" for p, e in errors.items()]
    content: list = ["\n".join(head)]
    progress = _progress_fn(ctx, len(refs) * 5)
    for i, r in enumerate(refs, 1):
        try:
            result = await anyio.to_thread.run_sync(media.process, cfg, r, progress)
            parts = _video_content(result, frames)
            parts[0] = f"--- Video {i} of {len(refs)} ---\n" + parts[0]
            content += parts
        except Exception as exc:
            content.append(f"--- Video {i} of {len(refs)} ---\n# {r.key}\nLink: {r.url}\nCould not process: {exc}")
    return content


@mcp.tool()
def mark_done(keys: list[str]) -> str:
    """Mark videos (by `key` from check_collection / get_video) as handled so they are not listed again."""
    total = state.mark_done(keys)
    return f"Marked {len(keys)} video(s) as done ({len(total)} in total)."


def run() -> None:
    mcp.run()

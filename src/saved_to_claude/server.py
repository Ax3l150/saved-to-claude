"""The MCP server: the tools Claude sees."""

from __future__ import annotations

import json
import logging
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

Typical flow when the user says "check my claude collection" (or similar):
1. check_collection -> list of new videos (each has a `key` and `url`).
2. get_video(url) for each one you need -> caption, transcript and frames (images).
3. Do what the user asked with them (summarise, compare, extract steps, ...).
4. mark_done(keys) so they don't come back next time.

If check_collection reports missing setup, call setup_status and walk the user
through it: they paste the collection link (set_collection) and pick the browser
they are logged in with (set_cookies). get_video also works with any single
TikTok / Instagram link the user pastes, collection or not.
"""

mcp = MCPServer("saved-to-claude", instructions=INSTRUCTIONS)


def _setup_text(cfg: cfgmod.Config) -> str:
    lines = ["# saved-to-claude setup", ""]
    for p in ("tiktok", "instagram"):
        url = cfg.collections.get(p)
        lines.append(f"- {p.title()} collection: {url or 'NOT SET'}")
    login = cfg.cookies_file or cfg.cookies_browser
    lines.append(f"- Login cookies from: {login or 'NOT SET'}")
    lines.append(f"- Transcription: {'whisper ' + cfg.whisper_model if cfg.transcribe else 'off'}")
    lines.append(f"- Data folder: {cfgmod.data_dir()}")
    todo = []
    if not cfg.collections:
        todo.append(
            "Ask the user to create a collection called 'claude' and paste its link, then call "
            "set_collection(url).\n"
            "  * TikTok app: Profile > Favorites (bookmark) > Collections > 'claude' > Share > Copy link. "
            "Looks like https://www.tiktok.com/@user/collection/claude-7371330159376370462\n"
            "  * Instagram (on a computer): instagram.com > Profile > Saved > 'claude', copy the address bar. "
            "Looks like https://www.instagram.com/user/saved/claude/17912345678901234/")
    if not login:
        todo.append(
            "Log in once: call login() (or tell the user to run `saved-to-claude login` in a terminal). "
            "A browser window opens; the user logs in to TikTok / Instagram by hand and the tool keeps "
            "only those cookies. Alternative: set_cookies(browser='firefox') if they use Firefox "
            "(Chrome/Edge lock their cookies on Windows), or set_cookies(cookies_file=path).")
    if todo:
        lines += ["", "## To do"] + [f"{i + 1}. {t}" for i, t in enumerate(todo)]
    else:
        lines += ["", "Ready. Call check_collection."]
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
async def login(platform: str = "all") -> str:
    """Open a browser window on the user's computer so they can log in to TikTok and/or Instagram
    (platform: "all", "tiktok", "instagram"). Waits up to 10 minutes for the login, then saves only
    those sites' cookies. Tell the user to look for the new browser window."""
    from . import login as loginmod

    plats = ["tiktok", "instagram"] if platform == "all" else [platform]
    try:
        path = await anyio.to_thread.run_sync(lambda: loginmod.login(plats))
    except Exception as exc:
        return f"Login did not complete: {exc}"
    cfg = cfgmod.load()
    cfg.cookies_file, cfg.cookies_browser = str(path), None
    cfgmod.save(cfg)
    return "Logged in, cookies saved.\n\n" + _setup_text(cfg)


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


@mcp.tool(structured_output=False)
async def get_video(url: str, ctx: Context, include_frames: bool = True) -> list:
    """Open one TikTok / Instagram video: returns caption, timestamped transcript and frames
    (one every few seconds) as images. Works with collection items and any pasted link.
    First call can take a minute (download + transcription); results are cached."""
    cfg = cfgmod.load()
    try:
        ref = sources.ref_from_url(url)
    except sources.SourceError as exc:
        return [str(exc)]

    step = 0

    def progress(msg: str) -> None:
        nonlocal step
        step += 1
        try:
            anyio.from_thread.run(ctx.report_progress, step, 4, msg)
        except Exception:
            pass

    try:
        result = await anyio.to_thread.run_sync(media.process, cfg, ref, progress)
    except Exception as exc:
        return [f"Could not open {url}:\n{exc}"]

    content: list = [media.describe(result)]
    if include_frames:
        folder = media.video_dir(result["key"])
        content += [Image(path=folder / f["file"]) for f in result["frames"]]
    return content


@mcp.tool()
def mark_done(keys: list[str]) -> str:
    """Mark videos (by `key` from check_collection / get_video) as handled so they are not listed again."""
    total = state.mark_done(keys)
    return f"Marked {len(keys)} video(s) as done ({len(total)} in total)."


def run() -> None:
    mcp.run()

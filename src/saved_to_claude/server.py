"""The MCP server: the tools Claude sees."""

from __future__ import annotations

import json
import logging
import shutil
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
1. digest -> text only (caption, transcript, top comments, links) for the new videos.
   This is cheap; start here. (check_collection only lists them, without processing.)
2. Only when the visuals matter for what the user asked, get_video(url) for that
   video: by default it adds ONE contact-sheet image of all frames; frames="all"
   sends every frame separately (expensive, use for close visual study only).
3. Do what the user asked (summarise, compare, extract steps, find the tool shown...).
4. mark_done(keys) so they don't come back next time (ask the user first if unsure).

Many saved videos say "comment X and I'll send you the link": the resource is then
usually not public. Look at the links and the creator's comments in the output, and
otherwise name what is shown so the user can search for it.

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


@mcp.tool(structured_output=False)
async def get_video(url: str, ctx: Context, frames: str = "sheet", refresh: bool = False) -> list:
    """Open one TikTok / Instagram video: caption, timestamped transcript, top comments, links,
    and frames. Works with collection items and any pasted link.

    frames: "sheet" (default) = ONE image with all frames tiled, cheap;
            "all" = every frame as its own image (up to 16, expensive, for close visual study);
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

    if frames == "sheet" and not result.get("sheet"):
        frames = "all"  # no sheet could be made: fall back to separate frames
    content: list = [media.describe(result, frames=frames)]
    folder = media.video_dir(result["key"])
    if frames == "sheet":
        content.append(Image(path=folder / "sheet.jpg"))
    elif frames == "all":
        content += [Image(path=folder / f["file"]) for f in result["frames"]]
    return content


@mcp.tool()
async def digest(ctx: Context, limit: int = 5, platform: str = "all") -> str:
    """Process the newest not-yet-done videos of the 'claude' collection(s) and return TEXT ONLY
    for each: caption, transcript, top comments, links. The cheap way to go through a collection;
    then call get_video(url) only for videos whose visuals matter.
    Each new video takes ~20-60 s the first time (cached afterwards), so keep limit small."""
    cfg = cfgmod.load()
    if not cfg.collections:
        return "No collection configured yet.\n\n" + _setup_text(cfg)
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

    blocks = []
    progress = _progress_fn(ctx, len(refs) * 5)
    for r in refs:
        try:
            result = await anyio.to_thread.run_sync(media.process, cfg, r, progress)
            blocks.append(media.describe(result, frames="none"))
        except Exception as exc:
            blocks.append(f"# {r.key}\nLink: {r.url}\nCould not process: {exc}")
    head = [f"{total_new} new video(s); showing {len(refs)}."
            + (f" Call digest again with a bigger limit, or mark these done, to see the rest."
               if total_new > len(refs) else "")]
    if errors:
        head += [f"{p}: {e}" for p, e in errors.items()]
    return "\n".join(head) + "\n\n" + "\n\n---\n\n".join(blocks)


@mcp.tool()
def mark_done(keys: list[str]) -> str:
    """Mark videos (by `key` from check_collection / get_video) as handled so they are not listed again."""
    total = state.mark_done(keys)
    return f"Marked {len(keys)} video(s) as done ({len(total)} in total)."


def run() -> None:
    mcp.run()

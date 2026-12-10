"""Platform-specific code: read a collection, download one video.

TikTok goes through yt-dlp, Instagram through gallery-dl (which supports
saved collections). Both reuse the user's browser login via cookies, so this
tool never sees a password.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import Config

log = logging.getLogger("saved_to_claude")

TIKTOK_COLLECTION = re.compile(r"tiktok\.com/@[\w.-]+/collection/[^/?#]+-\d+")
TIKTOK_VIDEO = re.compile(r"tiktok\.com/@[\w.-]+/(?:video|photo)/(\d+)")
TIKTOK_SHORT = re.compile(r"(?:vm|vt)\.tiktok\.com/|tiktok\.com/t/")
IG_COLLECTION = re.compile(r"instagram\.com/[^/?#]+/saved/[^/?#]+/[^/?#]+")
IG_POST = re.compile(r"instagram\.com/(?:[^/?#]+/)?(?:p|reel|reels|tv)/([\w-]+)")


@dataclass
class VideoRef:
    platform: str
    id: str
    url: str
    title: str = ""
    author: str = ""

    @property
    def key(self) -> str:
        return f"{self.platform}_{self.id}"

    def to_dict(self) -> dict:
        return {"key": self.key, "platform": self.platform, "url": self.url,
                "title": self.title[:120], "author": self.author}


class SourceError(RuntimeError):
    pass


EMPTY_HINT = ("The collection came back empty. Either it really is empty, or the site needs "
              "you to be logged in to see it (private collections always do): run login.")


def platform_of(url: str) -> str | None:
    if "tiktok.com" in url:
        return "tiktok"
    if "instagram.com" in url:
        return "instagram"
    return None


def is_collection(url: str) -> bool:
    return bool(TIKTOK_COLLECTION.search(url) or IG_COLLECTION.search(url))


def ref_from_url(url: str) -> VideoRef:
    """Turn a single-video link into a VideoRef (id may be resolved later)."""
    if m := TIKTOK_VIDEO.search(url):
        return VideoRef("tiktok", m.group(1), url)
    if TIKTOK_SHORT.search(url):
        return VideoRef("tiktok", "", url)  # id resolved on download
    if m := IG_POST.search(url):
        return VideoRef("instagram", m.group(1), f"https://www.instagram.com/p/{m.group(1)}/")
    raise SourceError(f"Not a TikTok or Instagram video link: {url}")


# --------------------------------------------------------------------------- yt-dlp


class _StderrLogger:
    """yt-dlp must never write to stdout: that is the MCP channel."""

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        log.warning(msg)

    def error(self, msg):
        log.error(msg)


def _ydl_opts(cfg: Config, **extra) -> dict:
    opts = {"quiet": True, "no_warnings": True, "noprogress": True,
            "logger": _StderrLogger(), "sleep_interval_requests": 1}
    if cfg.cookies_file:
        opts["cookiefile"] = cfg.cookies_file
    elif cfg.cookies_browser:
        opts["cookiesfrombrowser"] = (cfg.cookies_browser,)
    opts.update(extra)
    return opts


def _ydl_error(exc: Exception) -> SourceError:
    msg = str(exc)
    if "cookie" in msg.lower() and ("decrypt" in msg.lower() or "copy" in msg.lower()):
        msg += ("\nHint: Chrome/Edge on Windows lock their cookie database. Use Firefox "
                "(set_cookies browser=firefox) or export a cookies.txt file.")
    return SourceError(msg)


def list_tiktok(cfg: Config, url: str, limit: int) -> list[VideoRef]:
    import yt_dlp

    opts = _ydl_opts(cfg, extract_flat="in_playlist", playlistend=limit)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # yt-dlp raises DownloadError for everything
        raise _ydl_error(exc) from exc
    refs = []
    for e in (info or {}).get("entries") or []:
        if not e or not e.get("id"):
            continue
        author = e.get("uploader") or e.get("channel") or ""
        link = e.get("url") or e.get("webpage_url") or \
            f"https://www.tiktok.com/@{author or '_'}/video/{e['id']}"
        refs.append(VideoRef("tiktok", str(e["id"]), link,
                             e.get("title") or e.get("description") or "", author))
    return refs


def download_tiktok(cfg: Config, ref: VideoRef, workdir: Path) -> tuple[Path, dict]:
    import yt_dlp

    opts = _ydl_opts(cfg, outtmpl=str(workdir / "video.%(ext)s"),
                     format="best[ext=mp4]/best", overwrites=True)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(ref.url, download=True)
    except Exception as exc:
        raise _ydl_error(exc) from exc
    path = Path(ydl.prepare_filename(info))
    if not path.exists():
        cands = sorted(workdir.glob("video.*"))
        if not cands:
            raise SourceError("Download finished but no video file was written.")
        path = cands[0]
    ref.id = ref.id or str(info.get("id"))
    meta = {
        "caption": info.get("description") or info.get("title") or "",
        "author": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration"),
        "upload_date": info.get("upload_date"),
        "views": info.get("view_count"),
        "likes": info.get("like_count"),
    }
    return path, meta


# --------------------------------------------------------------------------- gallery-dl


def _gdl(cfg: Config, args: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "gallery_dl", "--quiet", "--sleep-request", "1-2"]
    if cfg.cookies_file:
        cmd += ["--cookies", cfg.cookies_file]
    elif cfg.cookies_browser:
        cmd += ["--cookies-from-browser", cfg.cookies_browser]
    cmd += args
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise SourceError("Instagram took too long to answer (timeout).") from exc


def _gdl_messages(cfg: Config, url: str, extra: list[str]) -> list:
    proc = _gdl(cfg, ["--dump-json", *extra, url])
    try:
        messages = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        messages = []
    errors = [m[1] for m in messages if m and m[0] == -1]
    if not messages or (errors and len(errors) == len(messages)):
        detail = (errors[0].get("message") if errors and isinstance(errors[0], dict) else "") \
            or proc.stderr.strip()[-500:] or "no data returned"
        if "login" in detail.lower() or "redirect" in detail.lower() or not cfg.cookies_browser and not cfg.cookies_file:
            detail += ("\nHint: Instagram collections need you to be logged in. "
                       "Log in on instagram.com in your browser, then run set_cookies.")
        raise SourceError(f"Instagram: {detail}")
    return messages


def list_instagram(cfg: Config, url: str, limit: int) -> list[VideoRef]:
    messages = _gdl_messages(cfg, url, ["--post-range", f"1-{limit}"])
    seen: dict[str, VideoRef] = {}
    for m in messages:
        if not m or m[0] != 3:  # 3 = file URL message
            continue
        kw = m[2]
        is_video = kw.get("video_url") or kw.get("extension") == "mp4"
        code = kw.get("post_shortcode") or kw.get("shortcode")
        if not is_video or not code or code in seen:
            continue
        seen[code] = VideoRef("instagram", code,
                              kw.get("post_url") or f"https://www.instagram.com/p/{code}/",
                              (kw.get("description") or "").split("\n")[0],
                              kw.get("username") or "")
    return list(seen.values())


def download_instagram(cfg: Config, ref: VideoRef, workdir: Path) -> tuple[Path, dict]:
    proc = _gdl(cfg, ["-D", str(workdir), "-f", "video_{num}.{extension}",
                      "--filter", "extension == 'mp4'", "--write-metadata",
                      "--no-skip", ref.url])
    videos = sorted(workdir.glob("video_*.mp4"))
    if not videos:
        detail = proc.stderr.strip()[-500:] or "no video found in this post"
        raise SourceError(f"Instagram download failed: {detail}")
    meta: dict = {}
    side = videos[0].with_name(videos[0].name + ".json")
    if side.exists():
        kw = json.loads(side.read_text(encoding="utf-8"))
        meta = {"caption": kw.get("description") or "",
                "author": kw.get("username") or "",
                "upload_date": str(kw.get("post_date") or kw.get("date") or ""),
                "likes": kw.get("likes")}
    if len(videos) > 1:
        meta["note"] = f"Carousel post with {len(videos)} videos; only the first is analysed."
    return videos[0], meta


# --------------------------------------------------------------------------- comments


def _comment(author: str, text: str, likes, creator: str, reply_to: str | None = None) -> dict:
    return {"author": author or "", "text": (text or "").strip(), "likes": likes or 0,
            "by_creator": bool(creator) and (author or "").lower() == creator.lower(),
            "reply_to": reply_to}


def comments_tiktok(cfg: Config, ref: VideoRef, creator: str, count: int = 30) -> list[dict]:
    """TikTok's web comment API (yt-dlp has no TikTok comment support)."""
    from urllib.parse import urlencode

    import yt_dlp
    from yt_dlp.networking import Request

    q = {"aid": "1988", "aweme_id": ref.id, "count": count, "cursor": 0}
    with yt_dlp.YoutubeDL(_ydl_opts(cfg)) as ydl:
        r = ydl.urlopen(Request("https://www.tiktok.com/api/comment/list/?" + urlencode(q),
                                headers={"Referer": "https://www.tiktok.com/"}))
        data = json.loads(r.read().decode("utf-8", "replace") or "{}")
    out = []
    for c in data.get("comments") or []:
        user = (c.get("user") or {}).get("unique_id", "")
        out.append(_comment(user, c.get("text"), c.get("digg_count"), creator))
        for rep in c.get("reply_comment") or []:  # first replies, often the creator's answer
            ru = (rep.get("user") or {}).get("unique_id", "")
            out.append(_comment(ru, rep.get("text"), rep.get("digg_count"), creator, reply_to=user))
    return out


def comments_instagram(cfg: Config, ref: VideoRef, creator: str) -> list[dict]:
    import yt_dlp

    opts = _ydl_opts(cfg, getcomments=True, skip_download=True)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(ref.url, download=False)
    return [_comment(c.get("author"), c.get("text"), c.get("like_count"), creator)
            for c in info.get("comments") or []]


def fetch_comments(cfg: Config, ref: VideoRef, creator: str) -> list[dict]:
    """Best effort: comments are a bonus, so failures return [] instead of raising."""
    try:
        if ref.platform == "tiktok":
            return comments_tiktok(cfg, ref, creator)
        return comments_instagram(cfg, ref, creator)
    except Exception as exc:
        log.warning("comments for %s failed: %s", ref.key, exc)
        return []


# --------------------------------------------------------------------------- dispatch


def list_collection(cfg: Config, platform: str, url: str, limit: int = 30) -> list[VideoRef]:
    if platform == "tiktok":
        return list_tiktok(cfg, url, limit)
    if platform == "instagram":
        return list_instagram(cfg, url, limit)
    raise SourceError(f"Unsupported platform: {platform}")


def download(cfg: Config, ref: VideoRef, workdir: Path) -> tuple[Path, dict]:
    workdir.mkdir(parents=True, exist_ok=True)
    if ref.platform == "tiktok":
        return download_tiktok(cfg, ref, workdir)
    return download_instagram(cfg, ref, workdir)

"""Platform-specific code: read a collection, download one post.

TikTok collections are read from TikTok's own collection API (it works with the
login cookies and, unlike yt-dlp, keeps the pictures of photo posts); videos are
downloaded with yt-dlp. Instagram goes through gallery-dl, which supports saved
collections. Both reuse the user's login cookies, so this tool never sees a password.

A post is either a video, or a photo post (slideshow / carousel) made of images,
often with music or a voice-over.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode

from .config import Config

log = logging.getLogger("saved_to_claude")

TIKTOK_COLLECTION = re.compile(r"tiktok\.com/@[\w.-]+/collection/[^/?#]+-(\d+)")
TIKTOK_VIDEO = re.compile(r"tiktok\.com/@[\w.-]+/(?:video|photo)/(\d+)")
TIKTOK_SHORT = re.compile(r"(?:vm|vt)\.tiktok\.com/|tiktok\.com/t/")
IG_COLLECTION = re.compile(r"instagram\.com/[^/?#]+/saved/[^/?#]+/[^/?#]+")
IG_POST = re.compile(r"instagram\.com/(?:[^/?#]+/)?(?:p|reel|reels|tv)/([\w-]+)")

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
MAX_IMAGES = 16


@dataclass
class VideoRef:
    platform: str
    id: str
    url: str
    title: str = ""
    author: str = ""
    images: list[str] = field(default_factory=list)  # photo-post picture URLs, when known

    @property
    def key(self) -> str:
        return f"{self.platform}_{self.id}"

    @property
    def kind(self) -> str:
        return "photo" if self.images else "video"

    def to_dict(self) -> dict:
        return {"key": self.key, "platform": self.platform, "kind": self.kind, "url": self.url,
                "title": self.title[:120], "author": self.author}


@dataclass
class Downloaded:
    """What a download produced: a video, or images (+ the post's audio, if any)."""
    video: Path | None = None
    images: list[Path] = field(default_factory=list)
    audio: Path | None = None
    meta: dict = field(default_factory=dict)

    @property
    def media(self) -> Path | None:
        """The file to transcribe."""
        return self.video or self.audio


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
    """Turn a single-post link into a VideoRef (id may be resolved later)."""
    if m := TIKTOK_VIDEO.search(url):
        return VideoRef("tiktok", m.group(1), url)
    if TIKTOK_SHORT.search(url):
        return VideoRef("tiktok", "", url)  # id resolved on download
    if m := IG_POST.search(url):
        return VideoRef("instagram", m.group(1), f"https://www.instagram.com/p/{m.group(1)}/")
    raise SourceError(f"Not a TikTok or Instagram video link: {url}")


# --------------------------------------------------------------------------- yt-dlp / http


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
        msg += ("\nHint: Chrome/Edge on Windows lock their cookie database. Use the login tool "
                "instead, or Firefox (set_cookies browser=firefox).")
    return SourceError(msg)


def _http_get(cfg: Config, url: str, referer: str = "https://www.tiktok.com/") -> tuple[bytes, str]:
    """GET with the user's cookies, through yt-dlp's networking. Returns (body, content-type)."""
    import yt_dlp
    from yt_dlp.networking import Request

    with yt_dlp.YoutubeDL(_ydl_opts(cfg)) as ydl:
        r = ydl.urlopen(Request(url, headers={"Referer": referer}))
        return r.read(), r.headers.get("Content-Type", "")


def _tiktok_api(cfg: Config, path: str, query: dict) -> dict:
    body, _ = _http_get(cfg, f"https://www.tiktok.com{path}?{urlencode(query)}")
    try:
        return json.loads(body.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError as exc:
        raise SourceError("TikTok answered with something that is not data (maybe a captcha). "
                          "Try again later, or run login again.") from exc


def _save_images(cfg: Config, urls: list[str], workdir: Path, referer: str) -> list[Path]:
    out = []
    for i, u in enumerate(urls[:MAX_IMAGES], 1):
        try:
            body, ctype = _http_get(cfg, u, referer)
        except Exception as exc:
            log.warning("image %d failed: %s", i, exc)
            continue
        ext = {"image/webp": ".webp", "image/png": ".png", "image/heic": ".heic"}.get(
            ctype.split(";")[0].strip(), ".jpg")
        p = workdir / f"photo_{i:02d}{ext}"
        p.write_bytes(body)
        out.append(p)
    return out


# --------------------------------------------------------------------------- TikTok


def _tiktok_item_ref(it: dict) -> VideoRef:
    author = (it.get("author") or {}).get("uniqueId") or ""
    images = [((img.get("imageURL") or {}).get("urlList") or [None])[0]
              for img in (it.get("imagePost") or {}).get("images") or []]
    images = [u for u in images if u]
    kind = "photo" if images else "video"
    return VideoRef("tiktok", str(it["id"]), f"https://www.tiktok.com/@{author or '_'}/{kind}/{it['id']}",
                    it.get("desc") or "", author, images)


def list_tiktok(cfg: Config, url: str, limit: int) -> list[VideoRef]:
    m = TIKTOK_COLLECTION.search(url)
    if not m:
        raise SourceError(f"Not a TikTok collection link: {url}")
    refs: list[VideoRef] = []
    cursor = 0
    while len(refs) < limit:
        data = _tiktok_api(cfg, "/api/collection/item_list/",
                           {"aid": "1988", "collectionId": m.group(1), "count": 30,
                            "cursor": cursor, "sourceType": "113"})
        refs += [_tiktok_item_ref(it) for it in data.get("itemList") or [] if it.get("id")]
        if not data.get("hasMore"):
            break
        cursor = int(data.get("cursor") or cursor + 30)
    return refs[:limit]


def _tiktok_images_from_collections(cfg: Config, post_id: str) -> list[str]:
    """Photo posts opened by link: their pictures are only exposed in collection data."""
    url = cfg.collections.get("tiktok")
    if not url:
        return []
    try:
        for r in list_tiktok(cfg, url, 200):
            if r.id == post_id:
                return r.images
    except Exception as exc:
        log.warning("collection lookup for %s failed: %s", post_id, exc)
    return []


def download_tiktok(cfg: Config, ref: VideoRef, workdir: Path) -> Downloaded:
    import yt_dlp

    opts = _ydl_opts(cfg, outtmpl=str(workdir / "video.%(ext)s"),
                     format="best[ext=mp4]/best", overwrites=True)
    info, path = None, None
    ydl_url = ref.url.replace("/photo/", "/video/")  # yt-dlp only knows /video/ links
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(ydl_url, download=True)
            path = Path(ydl.prepare_filename(info))
    except Exception as exc:
        if not ref.images:  # for photo posts the audio is optional; for videos it's everything
            raise _ydl_error(exc) from exc
        log.warning("photo post audio failed: %s", exc)
    if path is not None and not path.exists():
        cands = sorted(workdir.glob("video.*"))
        path = cands[0] if cands else None

    info = info or {}
    ref.id = ref.id or str(info.get("id") or "")
    meta = {
        "caption": info.get("description") or info.get("title") or ref.title,
        "author": info.get("uploader") or info.get("channel") or ref.author,
        "duration": info.get("duration"),
        "upload_date": info.get("upload_date"),
        "views": info.get("view_count"),
        "likes": info.get("like_count"),
    }
    has_video = bool(path) and info.get("vcodec") not in (None, "none") and path.suffix not in (".mp3", ".m4a")
    if has_video:
        return Downloaded(video=path, meta=meta)

    # Photo post: yt-dlp only gets the music. Fetch the pictures.
    urls = ref.images or _tiktok_images_from_collections(cfg, ref.id)
    if not urls:
        raise SourceError("This TikTok is a photo post. Its pictures can only be read when it is in your "
                          "'claude' collection: save it there, then try again.")
    images = _save_images(cfg, urls, workdir, "https://www.tiktok.com/")
    if not images:
        raise SourceError("Could not download the pictures of this TikTok photo post.")
    meta["note"] = f"Photo post with {len(urls)} picture(s)" + (
        f"; the first {MAX_IMAGES} are shown." if len(urls) > MAX_IMAGES else ".")
    return Downloaded(images=images, audio=path, meta=meta)


# --------------------------------------------------------------------------- Instagram (gallery-dl)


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
            detail += ("\nHint: Instagram collections need you to be logged in: run login.")
        raise SourceError(f"Instagram: {detail}")
    return messages


def list_instagram(cfg: Config, url: str, limit: int) -> list[VideoRef]:
    messages = _gdl_messages(cfg, url, ["--post-range", f"1-{limit}"])
    posts: dict[str, dict] = {}
    for m in messages:
        if not m or m[0] != 3:  # 3 = file URL message
            continue
        kw = m[2]
        code = kw.get("post_shortcode") or kw.get("shortcode")
        if not code:
            continue
        p = posts.setdefault(code, {"kw": kw, "video": False, "images": []})
        if kw.get("video_url") or kw.get("extension") == "mp4":
            p["video"] = True
        else:
            p["images"].append(m[1])
    refs = []
    for code, p in posts.items():
        kw = p["kw"]
        refs.append(VideoRef("instagram", code,
                             kw.get("post_url") or f"https://www.instagram.com/p/{code}/",
                             (kw.get("description") or "").split("\n")[0], kw.get("username") or "",
                             [] if p["video"] else p["images"]))
    return refs


def download_instagram(cfg: Config, ref: VideoRef, workdir: Path) -> Downloaded:
    proc = _gdl(cfg, ["-D", str(workdir), "-f", "media_{num:>02}.{extension}", "--write-metadata",
                      "--no-skip", ref.url])
    files = sorted(f for f in workdir.glob("media_*") if f.suffix.lower() != ".json")
    videos = [f for f in files if f.suffix.lower() == ".mp4"]
    images = [f for f in files if f.suffix.lower() in IMAGE_EXT]
    if not files:
        detail = proc.stderr.strip()[-500:] or "nothing found in this post"
        raise SourceError(f"Instagram download failed: {detail}")
    meta: dict = {}
    side = files[0].with_name(files[0].name + ".json")
    if side.exists():
        kw = json.loads(side.read_text(encoding="utf-8"))
        meta = {"caption": kw.get("description") or "",
                "author": kw.get("username") or "",
                "upload_date": str(kw.get("post_date") or kw.get("date") or ""),
                "likes": kw.get("likes")}
    if videos:
        if len(files) > 1:
            meta["note"] = (f"Carousel with {len(videos)} video(s) and {len(images)} picture(s); "
                            "the first video is analysed.")
        return Downloaded(video=videos[0], meta=meta)
    meta["note"] = f"Photo post with {len(images)} picture(s)" + (
        f"; the first {MAX_IMAGES} are shown." if len(images) > MAX_IMAGES else ".")
    return Downloaded(images=images[:MAX_IMAGES], meta=meta)


# --------------------------------------------------------------------------- comments


def _comment(author: str, text: str, likes, creator: str, reply_to: str | None = None) -> dict:
    return {"author": author or "", "text": (text or "").strip(), "likes": likes or 0,
            "by_creator": bool(creator) and (author or "").lower() == creator.lower(),
            "reply_to": reply_to}


def comments_tiktok(cfg: Config, ref: VideoRef, creator: str, count: int = 30) -> list[dict]:
    """TikTok's web comment API (yt-dlp has no TikTok comment support)."""
    data = _tiktok_api(cfg, "/api/comment/list/", {"aid": "1988", "aweme_id": ref.id,
                                                   "count": count, "cursor": 0})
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


def download(cfg: Config, ref: VideoRef, workdir: Path) -> Downloaded:
    workdir.mkdir(parents=True, exist_ok=True)
    if ref.platform == "tiktok":
        return download_tiktok(cfg, ref, workdir)
    return download_instagram(cfg, ref, workdir)

"""Turn a video link into something Claude can read: transcript, comments, frames.

Output for each video lives in ~/.saved-to-claude/videos/<platform>_<id>/:
    video.mp4        (optional, see keep_video)
    frames/0001.jpg  one frame every few seconds
    sheet.jpg        all frames tiled into one image (cheap for Claude to look at)
    transcript.md    what is said, with timestamps
    meta.json        caption, author, link, comments, links, frame timestamps
Processing is cached: asking twice for the same video is instant.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Callable

from .config import Config, data_dir
from .sources import VideoRef, download, fetch_comments

log = logging.getLogger("saved_to_claude")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
Progress = Callable[[str], None]

VERSION = 2  # bump when processing adds new fields; old cache entries get upgraded


def ffmpeg_exe() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg  # bundled static ffmpeg, so users don't need to install one

    return imageio_ffmpeg.get_ffmpeg_exe()


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)


def probe(video: Path) -> tuple[float, bool]:
    """Return (duration in seconds, has_audio)."""
    out = _run([ffmpeg_exe(), "-hide_banner", "-i", str(video)]).stderr
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", out)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    return dur, bool(re.search(r"Stream #.*Audio:", out))


def _image_size(path: Path) -> tuple[int, int]:
    out = _run([ffmpeg_exe(), "-hide_banner", "-i", str(path)]).stderr
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", out)
    return (int(m.group(1)), int(m.group(2))) if m else (512, 910)


def extract_frames(video: Path, outdir: Path, cfg: Config, duration: float) -> list[dict]:
    if outdir.exists():
        shutil.rmtree(outdir)
    outdir.mkdir(parents=True)
    interval = max(cfg.frame_interval, (duration / cfg.max_frames) if duration else 0)
    proc = _run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", str(video),
                 "-vf", f"fps=1/{interval:.3f},scale={cfg.frame_width}:-2",
                 "-frames:v", str(cfg.max_frames), "-q:v", "4",
                 str(outdir / "%04d.jpg")])
    frames = sorted(outdir.glob("*.jpg"))
    if not frames:
        raise RuntimeError(f"ffmpeg could not extract frames: {proc.stderr[-300:]}")
    return [{"file": f"frames/{f.name}", "t": round(i * interval, 1)}
            for i, f in enumerate(frames)]


def images_to_frames(images: list[Path], outdir: Path, cfg: Config) -> list[dict]:
    """Photo posts: each picture becomes a frame (a 'slide')."""
    if outdir.exists():
        shutil.rmtree(outdir)
    outdir.mkdir(parents=True)
    frames = []
    for img in images:
        n = len(frames) + 1
        out = outdir / f"{n:04d}.jpg"
        _run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(img),
              "-vf", f"scale='min({cfg.frame_width * 2},iw)':-2", "-frames:v", "1", "-q:v", "3", str(out)])
        if out.exists():
            frames.append({"file": f"frames/{out.name}", "t": None, "slide": n})
        else:
            log.warning("could not convert picture %s", img.name)
    if not frames:
        raise RuntimeError("None of the post's pictures could be read.")
    return frames


def make_sheet(folder: Path, n_frames: int) -> str | None:
    """Tile every frame into one image: one image costs Claude far less than 16.

    Each frame is first fitted into a cell of one fixed size (pictures of a photo post
    can all differ), then the cells are tiled in reading order."""
    frames = sorted((folder / "frames").glob("*.jpg"))
    if not frames:
        return None
    ratios = sorted(h / w for w, h in (_image_size(f) for f in frames))
    ratio = ratios[len(ratios) // 2]  # median shape decides the cell shape
    if ratio > 1.5:      # tall 9:16 (most short videos)
        cols, cell_w, cell_h = 4, 240, 426
    elif ratio > 1.1:    # portrait 4:5 / 3:4 (feed posts, carousels)
        cols, cell_w, cell_h = 4, 300, 376
    elif ratio < 0.83:   # wide
        cols, cell_w, cell_h = 3, 400, 226
    else:                # square-ish
        cols, cell_w, cell_h = 4, 300, 300
    cols = min(cols, len(frames))
    if len(frames) <= 2:  # one or two pictures: show them big
        cell_w, cell_h = cell_w * 2, cell_h * 2
    rows = math.ceil(len(frames) / cols)

    cells = folder / "_cells"
    shutil.rmtree(cells, ignore_errors=True)
    cells.mkdir()
    fit = (f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,"
           f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:color=white,setsar=1")
    for i, f in enumerate(frames, 1):
        _run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(f),
              "-vf", fit, "-frames:v", "1", "-q:v", "3", str(cells / f"{i:04d}.jpg")])
    out = folder / "sheet.jpg"
    proc = _run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
                 "-framerate", "1", "-i", str(cells / "%04d.jpg"),
                 "-vf", f"tile={cols}x{rows}:padding=6:margin=6:color=white",
                 "-frames:v", "1", "-q:v", "3", str(out)])
    shutil.rmtree(cells, ignore_errors=True)
    if not out.exists():
        log.warning("contact sheet failed: %s", proc.stderr[-300:])
        return None
    return f"sheet.jpg ({cols} per row)"


_whisper = {}


def transcribe(video: Path, cfg: Config, hint: str = "") -> tuple[str, str | None]:
    """Return (markdown transcript, detected language).

    `hint` (caption + hashtags) is given to whisper as context, so it spells
    names it would otherwise mishear ("Claude", not "Cloud").
    """
    from faster_whisper import WhisperModel

    model = _whisper.get(cfg.whisper_model)
    if model is None:
        model = WhisperModel(cfg.whisper_model, device="cpu", compute_type="int8")
        _whisper[cfg.whisper_model] = model
    segments, info = model.transcribe(str(video), vad_filter=True,
                                      initial_prompt=hint[:400] or None)
    lines = [f"[{int(s.start // 60):02d}:{int(s.start % 60):02d}] {s.text.strip()}"
             for s in segments if s.text.strip()]
    return "\n".join(lines), getattr(info, "language", None)


# --------------------------------------------------------------------------- links & comments

URL_RE = re.compile(r"(?:https?://|www\.)[^\s)\]>\"']+"
                    r"|\b(?:github\.com|huggingface\.co|linktr\.ee|bit\.ly)/[^\s)\]>\"']+", re.I)
LEAD_RE = re.compile(r"\b(?:comment|comenta|comente|commente|kommentiere)\s+[\"“'«]?([\w-]{2,20})", re.I)


def find_links(*texts: str) -> list[str]:
    seen: dict[str, None] = {}
    for t in texts:
        for m in URL_RE.findall(t or ""):
            seen.setdefault(m.rstrip(".,;:!?"), None)
    return list(seen)


def lead_magnet(caption: str, transcript: str) -> str | None:
    m = LEAD_RE.search(caption or "") or LEAD_RE.search(transcript or "")
    if not m:
        return None
    return (f'The creator asks viewers to comment "{m.group(1)}" to receive the resource, '
            "so it is most likely sent by DM and not public. Check the links and the creator's "
            "comments below; otherwise name what is shown so the user can find it.")


def pick_comments(comments: list[dict], keep: int = 8) -> list[dict]:
    """Creator's own comments and comments with links first, then the most liked."""
    def score(c):
        return (c["by_creator"], bool(find_links(c["text"])), c["likes"])

    useful = [c for c in comments if c["text"] and len(c["text"]) > 2]
    return sorted(useful, key=score, reverse=True)[:keep]


# --------------------------------------------------------------------------- pipeline


def _mmss(t: float | None) -> str:
    t = t or 0
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def video_dir(key: str) -> Path:
    return data_dir() / "videos" / key


def _save(result: dict) -> dict:
    (video_dir(result["key"]) / "meta.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def _add_extras(cfg: Config, ref: VideoRef, result: dict) -> dict:
    """Fields added in v0.2: comments, links, lead-magnet note, contact sheet."""
    comments = pick_comments(fetch_comments(cfg, ref, result.get("author") or ""))
    result["comments"] = comments
    result["links"] = find_links(result.get("caption", ""), *[c["text"] for c in comments])
    result["lead_magnet"] = lead_magnet(result.get("caption", ""), result.get("transcript", ""))
    result["sheet"] = make_sheet(video_dir(result["key"]), len(result["frames"]))
    result["version"] = VERSION
    return result


def load_cached(key: str) -> dict | None:
    p = video_dir(key) / "meta.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def process(cfg: Config, ref: VideoRef, progress: Progress = lambda m: None) -> dict:
    if ref.id and (cached := load_cached(ref.key)):
        if cached.get("version", 1) < VERSION:
            progress("Adding comments and contact sheet to a cached video...")
            return _save(_add_extras(cfg, ref, cached))
        progress("Already processed, using the cache.")
        return cached

    # Short links have no id until downloaded: download into a temp dir, then move.
    tmp = data_dir() / "videos" / f"_tmp_{uuid.uuid4().hex[:8]}"
    progress(f"Downloading from {ref.platform}...")
    try:
        dl = download(cfg, ref, tmp)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if cached := load_cached(ref.key):  # resolved short link we already had
        shutil.rmtree(tmp, ignore_errors=True)
        return cached
    out = video_dir(ref.key)
    if out.exists():
        shutil.rmtree(out)
    shutil.move(str(tmp), str(out))
    moved = lambda p: out / p.name if p else None  # noqa: E731
    video, audio = moved(dl.video), moved(dl.audio)
    images = [out / p.name for p in dl.images]
    meta = dl.meta

    if video:
        kind = "video"
        duration, has_audio = probe(video)
        progress(f"Extracting frames ({duration:.0f}s video)...")
        frames = extract_frames(video, out / "frames", cfg, duration)
    else:
        kind = "photo"
        progress(f"Reading {len(images)} picture(s)...")
        frames = images_to_frames(images, out / "frames", cfg)
        duration, has_audio = probe(audio) if audio else (0.0, False)
    sound = video or audio

    caption = meta.get("caption", "")
    transcript, language = "", None
    if not has_audio:
        transcript = "(no sound)" if kind == "photo" else "(no audio track)"
    elif cfg.transcribe:
        progress(f"Transcribing audio (whisper '{cfg.whisper_model}', first run downloads the model)...")
        try:
            transcript, language = transcribe(sound, cfg, hint=caption)
            if not transcript:
                transcript, language = "(no speech detected: music or silence)", None
        except Exception as exc:  # never lose the frames because of the transcript
            log.exception("transcription failed")
            transcript = f"(transcription failed: {exc})"
    else:
        transcript = "(transcription disabled)"
    (out / "transcript.md").write_text(transcript, encoding="utf-8")

    for f in [*out.glob("video_*.json"), *out.glob("media_*.json")]:  # gallery-dl sidecars
        f.unlink()
    if not cfg.keep_video:
        for f in (video, audio):
            if f:
                f.unlink(missing_ok=True)

    result = {
        **ref.to_dict(),
        "kind": kind,
        "title": ref.title[:120],
        "caption": caption,
        "author": meta.get("author") or ref.author,
        "duration": duration,
        "language": language,
        "upload_date": meta.get("upload_date"),
        "likes": meta.get("likes"),
        "views": meta.get("views"),
        "note": meta.get("note"),
        "frames": frames,
        "transcript": transcript,
        "folder": str(out),
        "video_file": str(video) if (video and cfg.keep_video) else None,
    }
    progress("Reading comments and links...")
    return _save(_add_extras(cfg, ref, result))


def describe(result: dict, frames: str = "sheet") -> str:
    """Text block that goes to Claude (before the images, if any)."""
    photo = result.get("kind") == "photo"
    n = len(result["frames"])
    platform = {"tiktok": "TikTok", "instagram": "Instagram"}.get(result["platform"], result["platform"])
    length = f"{n} picture(s)" if photo else f"Duration: {_mmss(result.get('duration'))}"
    lines = [
        f"# {platform} {'photo post' if photo else 'video'} by @{result.get('author') or '?'}",
        f"Link: {result['url']}",
        f"Key: {result['key']}  |  {length}"
        + (f"  |  Language: {result['language']}" if result.get("language") else ""),
    ]
    stats = [f"{k.title()}: {result[k]}" for k in ("likes", "views") if result.get(k) is not None]
    if stats:
        lines.append("  |  ".join(stats))
    if result.get("note"):
        lines.append(f"Note: {result['note']}")
    lines += ["", "## Caption", result.get("caption") or "(none)",
              "", "## Transcript", result.get("transcript") or "(none)"]
    if result.get("lead_magnet"):
        lines += ["", "## Heads-up", result["lead_magnet"]]
    if result.get("links"):
        lines += ["", "## Links found (caption + comments)"] + [f"- {u}" for u in result["links"]]
    if result.get("comments"):
        lines += ["", "## Top comments"]
        for c in result["comments"]:
            who = f"@{c['author']}" + (" (CREATOR)" if c["by_creator"] else "")
            to = f" replying to @{c['reply_to']}" if c.get("reply_to") else ""
            lines.append(f"- {who}{to} [{c['likes']} likes]: {c['text'][:300]}")
    if photo:
        times = ", ".join(f"#{i + 1} = picture {i + 1}" for i in range(n))
        what = f"the image below shows the post's {n} picture(s)"
    else:
        times = ", ".join(f"#{i + 1} {_mmss(f['t'])}" for i, f in enumerate(result["frames"]))
        what = f"the image below is the video ({n} frames"
    if frames == "sheet" and result.get("sheet"):
        lines += ["", f"## What it shows: {what}" + ("" if photo else ")")
                  + f", {result['sheet']}, read left to right, top to bottom", times]
    elif frames == "all":
        lines += ["", f"## {'Pictures' if photo else 'Frames'} ({n}, in order)", times]
    else:
        lines += ["", f"(Images not included: call get_video with frames='sheet' or 'all' to see "
                      f"the {n} {'pictures' if photo else 'frames'}.)"]
    lines += ["", f"Files on disk: {result['folder']}"]
    return "\n".join(lines)

"""Turn a video link into something Claude can read: frames + transcript.

Output for each video lives in ~/.saved-to-claude/videos/<platform>_<id>/:
    video.mp4        (optional, see keep_video)
    frames/0001.jpg  one frame every few seconds
    transcript.md    what is said, with timestamps
    meta.json        caption, author, link, frame timestamps
Processing is cached: asking twice for the same video is instant.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Callable

from .config import Config, data_dir
from .sources import VideoRef, download

log = logging.getLogger("saved_to_claude")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
Progress = Callable[[str], None]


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


def extract_frames(video: Path, outdir: Path, cfg: Config, duration: float) -> list[dict]:
    if outdir.exists():
        shutil.rmtree(outdir)
    outdir.mkdir(parents=True)
    interval = max(cfg.frame_interval, (duration / cfg.max_frames) if duration else 0)
    proc =_run([ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", str(video),
                 "-vf", f"fps=1/{interval:.3f},scale={cfg.frame_width}:-2",
                 "-frames:v", str(cfg.max_frames), "-q:v", "4",
                 str(outdir / "%04d.jpg")])
    frames = sorted(outdir.glob("*.jpg"))
    if not frames:
        raise RuntimeError(f"ffmpeg could not extract frames: {proc.stderr[-300:]}")
    return [{"file": f"frames/{f.name}", "t": round(i * interval, 1)}
            for i, f in enumerate(frames)]


_whisper = {}


def transcribe(video: Path, cfg: Config) -> tuple[str, str | None]:
    """Return (markdown transcript, detected language)."""
    from faster_whisper import WhisperModel

    model = _whisper.get(cfg.whisper_model)
    if model is None:
        model = WhisperModel(cfg.whisper_model, device="cpu", compute_type="int8")
        _whisper[cfg.whisper_model] = model
    segments, info = model.transcribe(str(video), vad_filter=True)
    lines = [f"[{int(s.start // 60):02d}:{int(s.start % 60):02d}] {s.text.strip()}"
             for s in segments if s.text.strip()]
    return "\n".join(lines), getattr(info, "language", None)


def _mmss(t: float | None) -> str:
    t = t or 0
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def video_dir(key: str) -> Path:
    return data_dir() / "videos" / key


def load_cached(key: str) -> dict | None:
    p = video_dir(key) / "meta.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def process(cfg: Config, ref: VideoRef, progress: Progress = lambda m: None) -> dict:
    if ref.id and (cached := load_cached(ref.key)):
        progress("Already processed, using the cache.")
        return cached

    # Short links have no id until downloaded: download into a temp dir, then move.
    tmp = data_dir() / "videos" / f"_tmp_{uuid.uuid4().hex[:8]}"
    progress(f"Downloading from {ref.platform}...")
    try:
        video, meta = download(cfg, ref, tmp)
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
    video = out / video.name

    duration, has_audio = probe(video)
    progress(f"Extracting frames ({duration:.0f}s video)...")
    frames = extract_frames(video, out / "frames", cfg, duration)

    transcript, language = "", None
    if not has_audio:
        transcript = "(no audio track)"
    elif cfg.transcribe:
        progress(f"Transcribing audio (whisper '{cfg.whisper_model}', first run downloads the model)...")
        try:
            transcript, language = transcribe(video, cfg)
            transcript = transcript or "(no speech detected: music or silence)"
        except Exception as exc:  # never lose the frames because of the transcript
            log.exception("transcription failed")
            transcript = f"(transcription failed: {exc})"
    else:
        transcript = "(transcription disabled)"
    (out / "transcript.md").write_text(transcript, encoding="utf-8")

    for f in out.glob("video_*.json"):  # gallery-dl sidecar, already merged into meta
        f.unlink()
    if not cfg.keep_video:
        video.unlink(missing_ok=True)

    result = {
        **ref.to_dict(),
        "title": ref.title[:120],
        "caption": meta.get("caption", ""),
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
        "video_file": str(video) if cfg.keep_video else None,
    }
    (out / "meta.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def describe(result: dict) -> str:
    """Text block that goes to Claude before the frames."""
    lines = [
        f"# {result['platform'].title()} video by @{result.get('author') or '?'}",
        f"Link: {result['url']}",
        f"Key: {result['key']}  |  Duration: {_mmss(result.get('duration'))}"
        + (f"  |  Language: {result['language']}" if result.get("language") else ""),
    ]
    stats = [f"{k.title()}: {result[k]}" for k in ("likes", "views") if result.get(k) is not None]
    if stats:
        lines.append("  |  ".join(stats))
    if result.get("note"):
        lines.append(f"Note: {result['note']}")
    lines += ["", "## Caption", result.get("caption") or "(none)",
              "", "## Transcript", result.get("transcript") or "(none)",
              "", f"## Frames ({len(result['frames'])}, in order)",
              ", ".join(f"#{i + 1} at {_mmss(f['t'])}" for i, f in enumerate(result["frames"])),
              "", f"Files on disk: {result['folder']}"]
    return "\n".join(lines)

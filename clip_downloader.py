#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys
if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
"""
Clip Downloader
Downloads a precise time-range from a YouTube video.

Strategy:
  1. yt-dlp extracts the direct stream URL (no download yet)
  2. ffmpeg seeks to the start position and downloads ONLY the clip bytes
     (HTTP range request → fast, seconds not minutes)

Default quality : 720p (progressive stream = true partial download)
HD quality      : 1080p via --hd flag (may take longer for some videos)

Requires ffmpeg in PATH.
  Windows: winget install ffmpeg
  Mac:     brew install ffmpeg

Usage:
    python clip_downloader.py <URL> <start> <end> [--output name] [--hd]

Examples:
    python clip_downloader.py "https://youtu.be/abc123" 1:20 1:40
    python clip_downloader.py "https://youtu.be/abc123" 27:38 28:22
    python clip_downloader.py "https://youtu.be/abc123" 1:02:30 1:03:15
    python clip_downloader.py "https://youtu.be/abc123" 1:20 1:40 --output speed_kiss_clip
    python clip_downloader.py "https://youtu.be/abc123" 27:38 28:22 --hd
"""

import re
import argparse
import subprocess
from pathlib import Path
from datetime import datetime

# ── Timestamp helpers ─────────────────────────────────────────────────────────

def parse_timestamp(ts: str) -> float:
    """Convert MM:SS or HH:MM:SS to total seconds. Also accepts plain floats."""
    ts = ts.strip()
    if re.fullmatch(r"\d+(\.\d+)?", ts):
        return float(ts)
    parts = ts.split(":")
    try:
        parts = [float(p) for p in parts]
    except ValueError:
        sys.exit(f"❌  Invalid timestamp '{ts}'. Use MM:SS or HH:MM:SS.")
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    elif len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    sys.exit(f"❌  Invalid timestamp '{ts}'. Use MM:SS or HH:MM:SS.")


def secs_to_hhmmss(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def secs_to_readable(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


# ── ffmpeg locator ─────────────────────────────────────────────────────────────

def find_ffmpeg() -> str | None:
    import shutil, os, glob as _glob
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        search_patterns = [
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\*\bin\ffmpeg.exe"),
            os.path.expandvars(r"%PROGRAMFILES%\ffmpeg\bin\ffmpeg.exe"),
            os.path.expandvars(r"%PROGRAMFILES(X86)%\ffmpeg\bin\ffmpeg.exe"),
            r"C:\ffmpeg\bin\ffmpeg.exe",
        ]
        for pattern in search_patterns:
            matches = _glob.glob(pattern, recursive=False)
            if matches:
                ffmpeg_bin = matches[0]
                break
    if ffmpeg_bin:
        import os
        ffmpeg_dir = str(Path(ffmpeg_bin).parent)
        os.environ["PATH"] = ffmpeg_dir + os.pathsep + os.environ.get("PATH", "")
    return ffmpeg_bin


# ── Core downloader ───────────────────────────────────────────────────────────

def download_clip(
    url: str,
    start: str,
    end: str,
    output_name: str | None = None,
    output_dir: str = ".",
    hd: bool = False,
) -> str:
    """
    Download the [start, end] section of a YouTube video.

    Fast path (default): extracts the direct progressive 720p stream URL via
    yt-dlp, then lets ffmpeg seek + download ONLY the clip bytes — typically
    takes 5-30 seconds.

    HD path (--hd flag): same approach but requests the best available 1080p
    stream. When 1080p is a DASH stream, ffmpeg still seeks efficiently using
    byte ranges on each DASH segment, so it's still much faster than the old
    full-video approach.
    """
    try:
        import yt_dlp
    except ImportError:
        sys.exit("❌  yt-dlp not installed. Run: pip install yt-dlp")

    start_sec = parse_timestamp(start)
    end_sec   = parse_timestamp(end)
    duration  = end_sec - start_sec

    if duration <= 0:
        sys.exit("❌  End time must be after start time.")
    if duration > 600:
        print(f"⚠️   Clip is {duration:.0f}s ({duration/60:.1f} min). This may take a while.")

    start_ts = secs_to_hhmmss(start_sec)
    duration_ts = secs_to_hhmmss(duration)

    # ── Build output filename ──────────────────────────────────────────────────
    safe_start = start.replace(":", "-")
    safe_end   = end.replace(":", "-")
    if not output_name:
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_name = f"clip_{safe_start}_to_{safe_end}_{ts_tag}"
    output_path = str(Path(output_dir) / output_name) + ".mp4"

    # ── Locate ffmpeg ──────────────────────────────────────────────────────────
    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        sys.exit(
            "❌  ffmpeg not found.\n\n"
            "   Install ffmpeg:\n"
            "     Windows : winget install ffmpeg\n"
            "     Mac     : brew install ffmpeg\n"
            "     Linux   : sudo apt install ffmpeg\n"
            "\n   Then restart your terminal and try again."
        )

    # ── Step 1: extract stream URLs with yt-dlp (no download) ─────────────────
    # For progressive (muxed) streams like fmt 22, yt-dlp returns a single URL.
    # For DASH streams, it returns separate video + audio URLs.
    # Either way, ffmpeg will fast-seek and download only the clip portion.
    if hd:
        fmt = "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/137+140/22/best[height<=1080][ext=mp4]/best[height<=1080]/best"
        quality_label = "1080p HD"
    else:
        # Format 22 = 720p progressive muxed MP4; 18 = 360p fallback
        fmt = "22/18/best[height<=360][ext=mp4]/best[height<=360]/best"
        quality_label = "360p (fast mode)"

    print("\n" + "=" * 58)
    print("  ⬇️   CLIP DOWNLOADER")
    print("=" * 58)
    print(f"  URL      : {url}")
    print(f"  Clip     : {secs_to_readable(start_sec)} → {secs_to_readable(end_sec)}")
    print(f"  Duration : {duration:.0f} seconds")
    print(f"  Quality  : {quality_label}")
    print(f"  Output   : {output_path}")
    print(f"  ffmpeg   : {ffmpeg_bin}")
    print("=" * 58)
    print("  Extracting stream URL...", flush=True)

    try:
        extract_opts = {
            "format": fmt,
            "quiet": True,
            "no_warnings": True,
            "ffmpeg_location": str(Path(ffmpeg_bin).parent),
        }

        # Try without cookies first; retry with browser cookies on bot-detection
        info = None
        for attempt, opts in enumerate([
            extract_opts,
            {**extract_opts, "cookiesfrombrowser": ("chrome",)},
            {**extract_opts, "cookiesfrombrowser": ("edge",)},
            {**extract_opts, "cookiesfrombrowser": ("firefox",)},
        ]):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                break
            except Exception as e:
                msg = str(e)
                if "sign in" in msg.lower() or "bot" in msg.lower():
                    if attempt == 0:
                        print("  YouTube bot-check triggered — retrying with browser cookies...")
                    continue
                raise  # Re-raise non-bot errors immediately
        if info is None:
            sys.exit("❌  YouTube blocked the request. Open YouTube in your browser, log in, then retry.")

        title = info.get("title", "Unknown")
        req_fmts = info.get("requested_formats")

        if req_fmts and len(req_fmts) >= 2:
            # DASH: separate video and audio streams
            video_url = req_fmts[0]["url"]
            audio_url = req_fmts[1]["url"]
            actual_height = req_fmts[0].get("height", "?")
            actual_vcodec = req_fmts[0].get("vcodec", "?")
            is_dash = True
            print(f"  Stream   : {actual_height}p {actual_vcodec} (DASH, 2 streams)")
        else:
            # Progressive: single muxed stream
            video_url = info.get("url") or info.get("webpage_url")
            audio_url = None
            actual_height = info.get("height", "?")
            actual_vcodec = info.get("vcodec", "?")
            is_dash = False
            print(f"  Stream   : {actual_height}p {actual_vcodec} (progressive)")

    except Exception as exc:
        sys.exit(f"❌  Could not extract stream URL: {exc}")

    # ── Step 2: download the clip ──────────────────────────────────────────────
    # For progressive/muxed streams: ffmpeg range-seek via HTTP byte range (fast).
    # For DASH (separate video+audio): yt-dlp's native download_ranges.
    try:
        if is_dash:
            # yt-dlp DASH path: downloads only the relevant DASH segments
            print("  Using yt-dlp (DASH range download)...\n", flush=True)

            _last_pct: dict = {"v": -1, "a": -1}

            def _progress_hook(d: dict) -> None:
                status = d.get("status")
                if status != "downloading":
                    return
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                downloaded = d.get("downloaded_bytes", 0)
                if not total:
                    return
                pct = int(downloaded / total * 100)
                fname = d.get("filename", "")
                stream = "audio" if "f140" in fname or "f251" in fname or "f250" in fname else "video"
                key = "a" if stream == "audio" else "v"
                if pct != _last_pct[key]:
                    _last_pct[key] = pct
                    speed = d.get("speed") or 0
                    speed_kb = speed / 1024
                    bar_len = 30
                    filled = int(bar_len * pct / 100)
                    bar = "#" * filled + "-" * (bar_len - filled)
                    print(f"  [{stream:5}] [{bar}] {pct:3d}%  {speed_kb:6.0f} KB/s", flush=True)

            dash_opts = {
                "format": fmt,
                "outtmpl": output_path[:-4],   # yt-dlp adds extension
                "merge_output_format": "mp4",
                "download_ranges": yt_dlp.utils.download_range_func(
                    None, [(start_sec, end_sec)]
                ),
                "force_keyframes_at_cuts": False,  # stream copy = fast
                "quiet": False,
                "no_warnings": False,
                "ffmpeg_location": str(Path(ffmpeg_bin).parent),
                "progress_hooks": [_progress_hook],
                **({k: v for k, v in [
                    ("cookiesfrombrowser", ("chrome",))
                ]} if hd else {}),
            }
            # Re-add cookies if needed (already resolved above, reuse browser)
            for attempt, copts in enumerate([
                dash_opts,
                {**dash_opts, "cookiesfrombrowser": ("chrome",)},
                {**dash_opts, "cookiesfrombrowser": ("edge",)},
            ]):
                try:
                    with yt_dlp.YoutubeDL(copts) as ydl:
                        ydl.download([url])
                    break
                except Exception as e:
                    if "sign in" in str(e).lower() or "bot" in str(e).lower():
                        if attempt < 2:
                            continue
                    raise
            # yt-dlp may produce a differently-named file; find it
            if not Path(output_path).exists():
                candidates = list(Path(output_dir).glob(
                    f"{Path(output_path).stem}.*"
                ))
                if candidates:
                    output_path = str(candidates[0])
        else:
            # Progressive path: ffmpeg seeks via HTTP range request (fast)
            print("  Running ffmpeg...\n", flush=True)
            cmd = [
                ffmpeg_bin,
                "-ss", start_ts, "-t", duration_ts,
                "-i", video_url,
                "-c", "copy",
                "-y", output_path,
            ]
            result = subprocess.run(cmd, capture_output=False)
            if result.returncode != 0:
                sys.exit(f"❌  ffmpeg exited with code {result.returncode}")

    except FileNotFoundError:
        sys.exit(f"❌  ffmpeg not found at: {ffmpeg_bin}")

    # ── Done ───────────────────────────────────────────────────────────────────
    saved_size = Path(output_path).stat().st_size if Path(output_path).exists() else 0
    saved_mb = saved_size / (1024 * 1024)

    print("\n" + "=" * 58)
    print("  ✅  DONE")
    print("=" * 58)
    print(f"  Video    : {title}")
    print(f"  Saved    : {output_path}")
    print(f"  Size     : {saved_mb:.1f} MB")
    print(f"  Clip     : {secs_to_readable(start_sec)} → {secs_to_readable(end_sec)} ({duration:.0f}s)")
    print("=" * 58 + "\n")
    return output_path


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="clip-downloader",
        description="⬇️   Download a precise YouTube clip (fast — no full-video download)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            '  python clip_downloader.py "https://youtu.be/abc123" 1:20 1:40\n'
            '  python clip_downloader.py "https://youtu.be/abc123" 27:38 28:22\n'
            '  python clip_downloader.py "https://youtu.be/abc123" 1:02:30 1:03:15\n'
            '  python clip_downloader.py "https://youtu.be/abc123" 1:20 1:40 --output my_clip\n'
            '  python clip_downloader.py "https://youtu.be/abc123" 27:38 28:22 --hd\n'
        ),
    )
    parser.add_argument("url",   help="YouTube URL")
    parser.add_argument("start", help="Start time  (MM:SS or HH:MM:SS)")
    parser.add_argument("end",   help="End time    (MM:SS or HH:MM:SS)")
    parser.add_argument(
        "--output", "-o",
        help="Output filename without extension (auto-generated if omitted)",
        default=None,
    )
    parser.add_argument(
        "--dir", "-d",
        help="Output directory (default: current folder)",
        default=".",
    )
    parser.add_argument(
        "--hd",
        help="Download in 1080p instead of 720p (may be slower for some videos)",
        action="store_true",
    )
    args = parser.parse_args()
    download_clip(args.url, args.start, args.end, args.output, args.dir, args.hd)


if __name__ == "__main__":
    main()

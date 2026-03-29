#!/usr/bin/env python3
"""
HD clip downloader using YouTube's DASH sidx (Segment Index) to find
the EXACT byte range for any timestamp. Downloads only what's needed.
"""
import sys, io, re, struct, subprocess, shutil, tempfile, os
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)

import requests

def ts_to_sec(ts):
    parts = list(map(float, ts.strip().split(":")))
    if len(parts) == 2:   return parts[0]*60 + parts[1]
    if len(parts) == 3:   return parts[0]*3600 + parts[1]*60 + parts[2]
    return float(ts)

def bar(pct, width=28):
    filled = int(width * pct / 100)
    return "#" * filled + "-" * (width - filled)

YT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Origin": "https://www.youtube.com",
    "Referer": "https://www.youtube.com/",
}

def yt_get_bytes(url, start, end):
    """Download byte range from YouTube stream."""
    range_url = re.sub(r"&range=\d+-\d+", "", url) + f"&range={start}-{end}"
    r = requests.get(range_url, headers=YT_HEADERS, stream=True, timeout=60)
    r.raise_for_status()
    return b"".join(r.iter_content(65536))

def parse_sidx(data, sidx_offset, sidx_size, first_data_byte):
    """
    Parse an MP4 sidx (Segment Index) box.
    Returns list of (start_byte, end_byte, start_sec, end_sec) tuples.
    """
    off = sidx_offset + 8  # skip size+type
    version = data[off]
    off += 4  # version + flags
    off += 4  # reference_ID
    timescale = struct.unpack(">I", data[off:off+4])[0]; off += 4
    if version == 0:
        earliest_pts = struct.unpack(">I", data[off:off+4])[0]; off += 4
        first_offset = struct.unpack(">I", data[off:off+4])[0]; off += 4
    else:
        earliest_pts = struct.unpack(">Q", data[off:off+8])[0]; off += 8
        first_offset = struct.unpack(">Q", data[off:off+8])[0]; off += 8
    off += 2  # reserved
    ref_count = struct.unpack(">H", data[off:off+2])[0]; off += 2

    # Byte offset of first segment = end_of_sidx_box + first_offset
    segment_start_byte = first_data_byte + first_offset
    current_pts = earliest_pts
    segments = []
    for _ in range(ref_count):
        val1 = struct.unpack(">I", data[off:off+4])[0]; off += 4
        subseg_dur = struct.unpack(">I", data[off:off+4])[0]; off += 4
        off += 4  # SAP info
        ref_type = (val1 >> 31) & 1
        ref_size = val1 & 0x7FFFFFFF
        if ref_type == 0:  # media segment (not segment index)
            seg_end_byte = segment_start_byte + ref_size - 1
            t_start = current_pts / timescale
            t_end = (current_pts + subseg_dur) / timescale
            segments.append((segment_start_byte, seg_end_byte, t_start, t_end))
            segment_start_byte += ref_size
        current_pts += subseg_dur
    return segments

def find_segments_for_range(segments, t_start, t_end):
    """Return segments that overlap [t_start, t_end]."""
    result = []
    for seg in segments:
        s_byte, e_byte, s_sec, e_sec = seg
        if s_sec < t_end and e_sec > t_start:
            result.append(seg)
    return result

def download_stream_clip(stream_url, t_start, t_end, label, outfile):
    """
    Download only the DASH segments needed for [t_start, t_end].
    Writes a valid fMP4 (moov + relevant segments) to outfile.
    Shows real-time progress.
    """
    # Download enough to get ftyp + moov + sidx
    print(f"  [{label}] Reading segment index (30 KB)...", flush=True)
    header_data = yt_get_bytes(stream_url, 0, 32767)  # 32 KB

    # Parse MP4 boxes to find moov and sidx
    offset = 0
    moov_end = 0
    sidx_offset = None
    sidx_size = 0
    while offset < len(header_data) - 8:
        box_size = struct.unpack(">I", header_data[offset:offset+4])[0]
        box_type = header_data[offset+4:offset+8].decode("ascii", errors="replace")
        if box_type == "moov":
            moov_end = offset + box_size
        elif box_type == "sidx":
            sidx_offset = offset
            sidx_size = box_size
        if box_size == 0 or box_size < 8:
            break
        offset += box_size
        if offset >= len(header_data):
            break

    if sidx_offset is None:
        raise RuntimeError(f"No sidx found in first 32 KB of {label} stream")

    first_data_byte = sidx_offset + sidx_size
    segments = parse_sidx(header_data, sidx_offset, sidx_size, first_data_byte)
    total_segments = len(segments)
    needed = find_segments_for_range(segments, t_start, t_end)

    if not needed:
        raise RuntimeError(f"No segments found for t={t_start}-{t_end} in {label}")

    byte_start = needed[0][0]
    byte_end   = needed[-1][1]
    total_bytes = byte_end - byte_start + 1
    print(f"  [{label}] {len(needed)}/{total_segments} segments  ~{total_bytes/1024:.0f} KB", flush=True)

    # Download: moov (init) + all needed segments in one range request
    moov_data = header_data[:moov_end]

    print(f"  [{label}] Downloading...", flush=True)
    range_url = re.sub(r"&range=\d+-\d+", "", stream_url) + f"&range={byte_start}-{byte_end}"
    r = requests.get(range_url, headers=YT_HEADERS, stream=True, timeout=120)
    r.raise_for_status()

    chunks = [moov_data]
    downloaded = 0
    last_pct = -1
    for chunk in r.iter_content(65536):
        if chunk:
            chunks.append(chunk)
            downloaded += len(chunk)
            pct = min(99, int(downloaded / total_bytes * 100))
            if pct != last_pct:
                last_pct = pct
                b = bar(pct)
                print(f"  [{label:5}] [{b}] {pct:3d}%  {downloaded//1024} KB / {total_bytes//1024} KB", flush=True)
    print(f"  [{label:5}] [{'#'*28}] 100%  ({downloaded//1024} KB)", flush=True)

    with open(outfile, "wb") as f:
        for c in chunks:
            f.write(c)

# ── Main ──────────────────────────────────────────────────────────────────────

url    = sys.argv[1]
start  = sys.argv[2]
end    = sys.argv[3]
output = sys.argv[4] if len(sys.argv) > 4 else "clip_out.mp4"

start_sec = ts_to_sec(start)
end_sec   = ts_to_sec(end)
duration  = end_sec - start_sec

print("=" * 56)
print(f"  Clip: {start} -> {end}  ({duration:.0f}s)  [720p HD]")
print(f"  Output: {output}")
print("=" * 56)
print("  Getting stream URLs...", flush=True)

COOKIES = ["--cookies-from-browser", "chrome"]
result = subprocess.run(
    ["yt-dlp", "-f", "136+140", "-g", url] + COOKIES,
    capture_output=True, text=True, timeout=30
)
lines = [l.strip() for l in result.stdout.strip().splitlines() if l.strip()]

if len(lines) < 2:
    print("  720p DASH unavailable, falling back to format 18 (360p muxed)...", flush=True)
    result = subprocess.run(["yt-dlp", "-f", "18/best", "-g", url] + COOKIES,
                            capture_output=True, text=True, timeout=30)
    lines = [l.strip() for l in result.stdout.strip().splitlines() if l.strip()]
    if not lines:
        sys.exit(f"ERROR: yt-dlp: {result.stderr[-400:]}")
    # Format 18: direct ffmpeg fast seek (has ratebypass)
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    cmd = [ffmpeg_bin, "-y", "-ss", str(start_sec), "-t", str(duration), "-i", lines[0], "-c", "copy", output]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0: sys.exit(f"ffmpeg error:\n{r.stderr[-400:]}")
else:
    video_url, audio_url = lines[0], lines[1]
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    tmpdir = tempfile.mkdtemp()
    tmp_v = os.path.join(tmpdir, "v.mp4")
    tmp_a = os.path.join(tmpdir, "a.m4a")

    try:
        download_stream_clip(video_url, start_sec, end_sec, "video", tmp_v)
        download_stream_clip(audio_url, start_sec, end_sec, "audio", tmp_a)

        print("  Cutting exact clip with ffmpeg...", flush=True)
        # Use INPUT seek (-ss before -i): finds keyframe >= start_sec in the fMP4
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", str(start_sec), "-t", str(duration), "-i", tmp_v,
            "-ss", str(start_sec), "-t", str(duration), "-i", tmp_a,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "copy",
            output,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        # Check if cmd produced a proper-length clip (>= 80% of expected size)
        expected_min = int(duration * 100_000)  # ~100 KB/s minimum for video+audio
        got = Path(output).stat().st_size if Path(output).exists() else 0
        if r.returncode != 0 or got < expected_min:
            # Fallback: skip the -ss entirely; the raw fMP4 already starts near
            # our target timestamp.  Reset timestamps to 0, limit to duration+5s.
            cmd2 = [ffmpeg_bin, "-y",
                    "-i", tmp_v, "-i", tmp_a,
                    "-t", str(duration + 5),
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "copy", "-c:a", "copy",
                    "-avoid_negative_ts", "make_zero",
                    output]
            r2 = subprocess.run(cmd2, capture_output=True, text=True)
            print(r2.stderr[-300:] if r2.stderr else "", flush=True)
            if r2.returncode != 0:
                sys.exit(f"ERROR: ffmpeg (code {r.returncode}/{r2.returncode})")
    finally:
        for f in [tmp_v, tmp_a]:
            try: os.unlink(f)
            except: pass
        try: os.rmdir(tmpdir)
        except: pass

size_mb = Path(output).stat().st_size / 1024 / 1024 if Path(output).exists() else 0
print("=" * 56)
print(f"  DONE -> {output}  ({size_mb:.1f} MB)")
print("=" * 56)

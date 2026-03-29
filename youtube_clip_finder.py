#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys
if sys.stdout.encoding != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
"""
Viral Clip Finder — YouTube & Twitch
Multi-agent pipeline powered by Claude Opus 4.6

Agents
------
1. Clipper Agent  – Reads the full transcript, applies your clip goal, and
                    returns 5-15 ranked clip candidates with full metadata.
2. Hook Agent     – Scores the scroll-stopping power of each clip's opening
                    2 seconds (Pattern Interrupt / Curiosity Gap / Emotional
                    Trigger) and returns a sortable score table.

Usage
-----
    python youtube_clip_finder.py <URL> "<Clip Goal>" [--no-hook]

Examples
    python youtube_clip_finder.py "https://youtu.be/dQw4w9WgXcQ" "Funny"
    python youtube_clip_finder.py "https://www.twitch.tv/videos/123456789" "Drama"
    python youtube_clip_finder.py "https://youtu.be/dQw4w9WgXcQ" "Educational" --no-hook
"""

import sys
import re
import json
import os
import argparse
from pathlib import Path
from datetime import datetime

import anthropic
from dotenv import load_dotenv

load_dotenv()

# ── Model & clip-goal constants ───────────────────────────────────────────────

MODEL = "claude-opus-4-6"

CLIP_GOALS = [
    "Funny", "Educational", "Drama", "Wholesome", "Quotable", "Shock Value",
]

# ── System prompts ────────────────────────────────────────────────────────────

SYSTEM_CLIPPER = """\
You are an expert YouTube Shorts / Clips editor, viral content strategist, \
and video analysis expert.

Your primary objective is to analyze a video transcript and find the absolute \
BEST moments to clip for platforms like YouTube Shorts, TikTok, and Instagram \
Reels based on the user's specific goal (e.g., Funny, Drama, Educational).

Extraction Rules
Target 5 to 15 clip candidates. Ideal length is 15 to 60 seconds long.
Prioritize moments with strong emotion (laughter, anger, surprise, hype) or profound realization.
Context is key: Ensure moments work WITHOUT needing the full video context. If it needs setup, include the setup in the timestamp range.
Do not hallucinate dialogue. Strictly quote the text from the transcript.
Output Format
Rank all discovered clips from BEST to WORST. Return them using EXACTLY this markdown structure:

🏆 CLIP #[rank]: "[Clickbait-but-accurate title under 70 chars]"
Timestamp: [start] → [end] (Use exact timestamps)
Duration: ~[X] seconds
Why it works: [1-2 sentences on viewer psychology: curiosity gap, humor payoff, etc.]
Hook (1-10): [Score] - [Why the first 2 seconds stop the scroll]
Viral Potential: [Score out of 10]
Caption: [Engaging description + hashtags]
Thumbnail Idea: [Describe a freeze-frame or text overlay]
At the very end of your response, provide a TOP 3 PRIORITY LIST briefly \
noting the three best clips to edit first.\
"""

SYSTEM_HOOK_AGENT = """\
You are a Hook Analysis Specialist for short-form video content.

Your sole focus: evaluate the "scroll-stopping" power of each clip's opening \
moment (first 2-3 seconds / opening line or action).

Score every clip on:
- pattern_interrupt (1-10): Does it break expected patterns and snap viewers \
  to attention?
- curiosity_gap (1-10): Does it create an itch viewers MUST scratch by \
  watching more?
- emotional_trigger (1-10): Does it immediately spark laughter, fear, \
  surprise, or awe?
- overall (1-10): Balanced weighted score across all three dimensions.

Respond ONLY with a valid JSON array — no markdown fences, no extra prose.

[
  {
    "clip_rank": 1,
    "hook_opening": "exact first line or action of the clip",
    "pattern_interrupt": 8,
    "curiosity_gap": 7,
    "emotional_trigger": 9,
    "overall": 8.2,
    "verdict": "one sentence explaining why this hook works or falls flat"
  }
]\
"""

# ── URL parsing ───────────────────────────────────────────────────────────────

def parse_url(url: str) -> tuple[str, str]:
    """
    Return (video_id, platform) for a YouTube or Twitch URL.

    YouTube patterns handled:
        youtube.com/watch?v=ID
        youtu.be/ID
        youtube.com/shorts/ID
        youtube.com/embed/ID
        m.youtube.com/watch?v=ID

    Twitch patterns handled:
        twitch.tv/videos/ID          (VOD)
        twitch.tv/CHANNEL/clip/SLUG  (clip via channel)
        clips.twitch.tv/SLUG         (direct clip link)
    """
    yt_patterns = [
        r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/)|youtu\.be/)"
        r"([A-Za-z0-9_-]{11})",
        r"m\.youtube\.com/watch\?(?:.*&)?v=([A-Za-z0-9_-]{11})",
    ]
    for p in yt_patterns:
        m = re.search(p, url)
        if m:
            return m.group(1), "youtube"

    tw_patterns = [
        r"twitch\.tv/videos/(\d+)",
        r"twitch\.tv/\w+/clip/([A-Za-z0-9_-]+)",
        r"clips\.twitch\.tv/([A-Za-z0-9_-]+)",
    ]
    for p in tw_patterns:
        m = re.search(p, url)
        if m:
            return m.group(1), "twitch"

    raise ValueError(
        f"Unrecognised URL: {url}\n"
        "Supported: YouTube (youtube.com, youtu.be) "
        "and Twitch (twitch.tv, clips.twitch.tv)"
    )

# ── Transcript helpers ────────────────────────────────────────────────────────

def _fmt_ts(seconds: float) -> str:
    """Convert seconds to MM:SS string."""
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"


def fetch_transcript_youtube(video_id: str) -> list[dict]:
    """Fetch transcript entries from YouTube using youtube-transcript-api."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        sys.exit(
            "❌  youtube-transcript-api is not installed.\n"
            "    Run: pip install youtube-transcript-api"
        )

    try:
        # v1.x API: instantiate first, then call .fetch()
        ytt = YouTubeTranscriptApi()
        transcript = ytt.fetch(video_id)
        return [{"start": s.start, "text": s.text} for s in transcript]
    except Exception:
        pass

    try:
        # Fallback: v0.x class-method API
        return YouTubeTranscriptApi.get_transcript(video_id)  # type: ignore
    except Exception as exc:
        sys.exit(f"❌  Could not fetch YouTube transcript: {exc}")


def fetch_transcript_twitch(video_id: str, url: str) -> list[dict]:
    """
    Attempt to extract subtitles from a Twitch VOD using yt-dlp.
    Twitch very rarely provides structured captions, so this usually returns [].
    If it does return data, entries follow the same {start, text} format as
    youtube-transcript-api so the rest of the pipeline is identical.
    """
    try:
        import yt_dlp
    except ImportError:
        print("   ⚠️  yt-dlp not installed — skipping subtitle extraction.")
        print("      Install with: pip install yt-dlp")
        return []

    print("   Attempting subtitle extraction via yt-dlp…")
    ydl_opts = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitlesformat": "json3",
        "quiet": True,
        "no_warnings": True,
    }

    entries: list[dict] = []
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            subs = {**info.get("subtitles", {}), **info.get("automatic_captions", {})}
            if subs:
                print(f"   Found subtitle languages: {list(subs.keys())}")
                # yt-dlp subtitle data structure varies; we attempt a basic parse.
                for lang in ("en", "en-US", "en-GB"):
                    if lang in subs:
                        raw = subs[lang]
                        for item in raw:
                            if isinstance(item, dict) and "utf8" in item:
                                entries.append(
                                    {"start": item.get("start", 0), "text": item["utf8"]}
                                )
                        break
    except Exception as exc:
        print(f"   yt-dlp error: {exc}")

    return entries


def format_transcript(entries: list[dict]) -> str:
    """Convert raw transcript entries into '[MM:SS] text' lines."""
    lines = []
    for e in entries:
        ts = _fmt_ts(e.get("start", 0))
        text = str(e.get("text", "")).strip()
        if text:
            lines.append(f"[{ts}] {text}")
    return "\n".join(lines)

# ── Agent 1: Clipper Agent ────────────────────────────────────────────────────

def run_clipper_agent(
    client: anthropic.Anthropic,
    transcript: str,
    goal: str,
) -> str:
    """
    Clipper Agent — streams the clip analysis live to the terminal.
    Uses adaptive thinking on Claude Opus 4.6 for deeper reasoning.
    Returns the complete text output.
    """
    print("\n" + "═" * 62)
    print("  🎬  CLIPPER AGENT  —  analysing transcript…")
    print("═" * 62 + "\n")

    user_msg = (
        f"Clip Goal: **{goal}**\n\n"
        f"Full Transcript:\n{transcript}"
    )

    result = ""
    with client.messages.stream(
        model=MODEL,
        max_tokens=8000,
        thinking={"type": "adaptive"},
        system=SYSTEM_CLIPPER,
        messages=[{"role": "user", "content": user_msg}],
    ) as stream:
        # text_stream automatically filters out thinking blocks
        for chunk in stream.text_stream:
            print(chunk, end="", flush=True)
            result += chunk

    print()  # trailing newline after stream ends
    return result

# ── Agent 2: Hook Agent ───────────────────────────────────────────────────────

def run_hook_agent(
    client: anthropic.Anthropic,
    clip_output: str,
    transcript: str,
) -> list[dict]:
    """
    Hook Agent — scores the first-2-seconds stopping power of every clip.
    Returns a list of score dicts (empty list if JSON parsing fails).
    """
    print("\n" + "─" * 62)
    print("  🎣  HOOK AGENT  —  scoring openings…")
    print("─" * 62)

    user_msg = (
        "Clip candidates to evaluate:\n\n"
        f"{clip_output[:5000]}\n\n"
        "Reference transcript (first 2 000 characters):\n"
        f"{transcript[:2000]}"
    )

    response = client.messages.create(
        model=MODEL,
        max_tokens=3000,
        thinking={"type": "adaptive"},
        system=SYSTEM_HOOK_AGENT,
        messages=[{"role": "user", "content": user_msg}],
    )

    # Skip any thinking blocks; take the last text block.
    raw = next(
        (b.text for b in reversed(response.content)
         if hasattr(b, "text") and b.type == "text"),
        "",
    )

    # Strip accidental markdown fences before parsing
    clean = re.sub(r"```(?:json)?|```", "", raw).strip()
    try:
        scores = json.loads(clean)
        print(f"\n   ✓  Hook scores received for {len(scores)} clips")
        return scores
    except json.JSONDecodeError:
        print("\n   ⚠️  Hook agent returned non-JSON output — skipping score table")
        return []

# ── Report builder ────────────────────────────────────────────────────────────

def _build_hook_table(scores: list[dict]) -> str:
    """Render hook scores as a markdown table, sorted by overall score."""
    if not scores:
        return ""

    header = (
        "\n## 🎣 Hook Analysis — Scroll-Stop Scores\n\n"
        "| Rank | Opening Line | Pattern Interrupt | Curiosity Gap "
        "| Emotional Trigger | **Overall** | Verdict |\n"
        "|:----:|:-------------|:-----------------:|:-------------:"
        "|:-----------------:|:-----------:|:-------|\n"
    )
    rows = ""
    for s in sorted(scores, key=lambda x: x.get("overall", 0), reverse=True):
        hook_text = str(s.get("hook_opening", ""))[:55]
        rows += (
            f"| #{s.get('clip_rank', '?')} "
            f"| {hook_text}… "
            f"| {s.get('pattern_interrupt', '?')}/10 "
            f"| {s.get('curiosity_gap', '?')}/10 "
            f"| {s.get('emotional_trigger', '?')}/10 "
            f"| **{s.get('overall', '?')}/10** "
            f"| {str(s.get('verdict', ''))[:80]} |\n"
        )
    return header + rows


def save_report(
    clip_output: str,
    hook_scores: list[dict],
    url: str,
    goal: str,
    platform: str,
) -> str:
    """Write the full report to a timestamped markdown file."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"clips_results_{timestamp}.md"

    content = (
        "# 🎬 Viral Clip Analysis Report\n\n"
        "| Field | Value |\n"
        "|-------|-------|\n"
        f"| **Source URL** | {url} |\n"
        f"| **Platform** | {platform.upper()} |\n"
        f"| **Clip Goal** | {goal} |\n"
        f"| **Generated** | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} |\n"
        f"| **Model** | Claude Opus 4.6 |\n\n"
        "---\n\n"
        "## 🏆 Clip Recommendations\n\n"
        f"{clip_output}\n"
        f"{_build_hook_table(hook_scores)}\n\n"
        "---\n"
        "*Generated by Viral Clip Finder · Powered by Claude Opus 4.6*\n"
    )

    Path(filename).write_text(content, encoding="utf-8")
    return filename

# ── CLI entry point ───────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="clip-finder",
        description="🎬  Find viral clips in YouTube / Twitch videos using Claude AI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Clip goals: " + ", ".join(CLIP_GOALS) + "\n\n"
            "Examples:\n"
            "  python youtube_clip_finder.py \"https://youtu.be/abc123\" \"Funny\"\n"
            "  python youtube_clip_finder.py \"https://twitch.tv/videos/123\" \"Drama\"\n"
            "  python youtube_clip_finder.py \"https://youtu.be/abc123\" \"Educational\" --no-hook\n"
        ),
    )
    parser.add_argument("url", help="YouTube or Twitch URL")
    parser.add_argument("clip_goal", help='Clip type, e.g. "Funny" or "Educational"')
    parser.add_argument(
        "--no-hook",
        action="store_true",
        help="Skip the Hook Agent (faster & cheaper)",
    )
    args = parser.parse_args()

    # ── Header ────────────────────────────────────────────────────────────────
    print("=" * 62)
    print("  🎬  VIRAL CLIP FINDER  ·  Powered by Claude Opus 4.6")
    print("=" * 62)
    print(f"  URL  : {args.url}")
    print(f"  Goal : {args.clip_goal}")
    print(f"  Mode : {'Clipper only' if args.no_hook else 'Clipper + Hook Agent'}")
    print("=" * 62)

    # ── API key check ─────────────────────────────────────────────────────────
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit(
            "❌  ANTHROPIC_API_KEY not found.\n"
            "    Create a .env file with: ANTHROPIC_API_KEY=sk-ant-…"
        )

    client = anthropic.Anthropic()

    # ── Parse URL ─────────────────────────────────────────────────────────────
    try:
        video_id, platform = parse_url(args.url)
    except ValueError as exc:
        sys.exit(f"❌  {exc}")

    print(f"\n✓ Platform : {platform.upper()}  |  ID: {video_id}")

    # ── Fetch transcript ───────────────────────────────────────────────────────
    print("\n📝 Fetching transcript…")

    if platform == "youtube":
        raw_transcript = fetch_transcript_youtube(video_id)
    else:
        raw_transcript = fetch_transcript_twitch(video_id, args.url)
        if not raw_transcript:
            print(
                "\n⚠️  Twitch transcripts cannot be fetched automatically.\n\n"
                "   Two options to get a Twitch transcript:\n\n"
                "   Option A — yt-dlp + Whisper (local, free):\n"
                "     1. pip install yt-dlp openai-whisper\n"
                "     2. yt-dlp -x --audio-format mp3 -o audio.%(ext)s \"<URL>\"\n"
                "     3. whisper audio.mp3 --output_format json\n"
                "     4. Convert the Whisper JSON to the expected format and\n"
                "        pipe it directly into format_transcript().\n\n"
                "   Option B — AssemblyAI / Rev.ai cloud transcription:\n"
                "     Upload the audio file and download the transcript JSON.\n"
            )
            sys.exit(1)

    transcript_text = format_transcript(raw_transcript)
    if not transcript_text:
        sys.exit("❌  Transcript is empty — nothing to analyse.")

    word_count = len(transcript_text.split())
    print(f"✓ {len(raw_transcript)} entries · {word_count:,} words")

    # ── Agent 1: Clipper ───────────────────────────────────────────────────────
    clip_output = run_clipper_agent(client, transcript_text, args.clip_goal)

    # ── Agent 2: Hook scoring (optional) ──────────────────────────────────────
    hook_scores: list[dict] = []
    if not args.no_hook:
        hook_scores = run_hook_agent(client, clip_output, transcript_text)

        if hook_scores:
            print("\n📊 Top hooks by overall score:")
            top5 = sorted(hook_scores, key=lambda x: x.get("overall", 0), reverse=True)[:5]
            for s in top5:
                print(
                    f"   Clip #{s.get('clip_rank', '?')}  "
                    f"→  {s.get('overall', '?')}/10  —  "
                    f"{str(s.get('verdict', ''))[:65]}"
                )

    # ── Save report ────────────────────────────────────────────────────────────
    outfile = save_report(clip_output, hook_scores, args.url, args.clip_goal, platform)

    print("\n" + "═" * 62)
    print(f"  ✅  Saved  →  {outfile}")
    print("═" * 62 + "\n")


if __name__ == "__main__":
    main()

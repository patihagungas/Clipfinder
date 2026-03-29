# Clipperfiner

AI-powered viral clip extraction tool for YouTube and Twitch videos. Uses Claude Opus to analyze transcripts, rank the best clips, and download them.

## Requirements

- Python 3.8+
- [ffmpeg](https://ffmpeg.org/) installed and in PATH
- [Anthropic API key](https://console.anthropic.com/)

## Setup

**1. Install Python dependencies**

```bash
pip install -r requirements.txt
```

**2. Install ffmpeg**

```bash
# Windows
winget install ffmpeg

# macOS
brew install ffmpeg

# Linux
sudo apt install ffmpeg
```

**3. Configure API key**

```bash
cp .env.example .env
```

Edit `.env` and replace the placeholder with your actual key:

```
ANTHROPIC_API_KEY=sk-ant-api03-your-actual-key-here
```

---

## Usage

### Step 1 — Find viral clips

Analyzes the video transcript with Claude and outputs a ranked list of clip candidates.

```bash
python youtube_clip_finder.py "<URL>" "<GOAL>"
```

**Goal options:** `Funny`, `Educational`, `Drama`, `Wholesome`, `Quotable`, `Shock Value`

**Examples:**

```bash
# YouTube
python youtube_clip_finder.py "https://youtu.be/dQw4w9WgXcQ" "Funny"

# Twitch VOD
python youtube_clip_finder.py "https://twitch.tv/videos/123456789" "Drama"

# Skip hook scoring (faster, cheaper)
python youtube_clip_finder.py "https://youtu.be/dQw4w9WgXcQ" "Educational" --no-hook
```

Results are saved to a markdown file like `clips_results_20260330_120000.md`.

---

### Step 2 — Download a clip

Once you have timestamps from the analysis report, download just that segment.

```bash
python clip_downloader.py "<URL>" <START> <END> [OPTIONS]
```

**Timestamps format:** `MM:SS` or `H:MM:SS`

**Examples:**

```bash
# Fast download (360p)
python clip_downloader.py "https://youtu.be/dQw4w9WgXcQ" 1:20 1:40

# HD download (1080p)
python clip_downloader.py "https://youtu.be/dQw4w9WgXcQ" 27:38 28:22 --hd

# Custom output filename
python clip_downloader.py "https://youtu.be/dQw4w9WgXcQ" 1:20 1:40 --output my_clip.mp4
```

**Alternative downloader with progress bar (DASH streams):**

```bash
python download_clip_progress.py "https://youtu.be/dQw4w9WgXcQ" 1:20 1:40 output.mp4
```

---

## Workflow Example

```bash
# 1. Analyze a video
python youtube_clip_finder.py "https://youtu.be/dQw4w9WgXcQ" "Funny"

# 2. Open the generated report and find good timestamps
#    e.g. Clip #1: 27:38 → 28:22

# 3. Download that clip in HD
python clip_downloader.py "https://youtu.be/dQw4w9WgXcQ" 27:38 28:22 --hd
```

---

## Files

| File | Description |
|------|-------------|
| `youtube_clip_finder.py` | Main AI analysis — finds and ranks clip candidates |
| `clip_downloader.py` | Downloads a specific time range from a video |
| `download_clip_progress.py` | Alternative downloader with real-time progress |
| `_check_formats.py` | Utility to list available video formats for a URL |
| `.env` | Your API key (never commit this) |
| `.env.example` | Template for `.env` |

---

## Troubleshooting

**`youtube_transcript_api` error / no transcript found**
- The video may have auto-generated captions disabled. Try a different video.

**`ffmpeg not found`**
- Make sure ffmpeg is installed and accessible from your terminal: `ffmpeg -version`

**YouTube bot detection / 403 error**
- The downloader will automatically try your browser cookies. Make sure you are logged into YouTube in your browser.

**API key errors**
- Double-check your `.env` file has the correct key with no extra spaces.
- Verify the key is active at [console.anthropic.com](https://console.anthropic.com/).

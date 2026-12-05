# LONG_VIDEO_AUTOMATION

Automated YouTube long-form documentary production system.
Produces 3 cinematic 15-minute historical documentaries per week, fully automated.

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         GITHUB ACTIONS (Orchestrator)                       │
│  • Daily topic discovery (06:00 UTC)                                        │
│  • 4-hour production pipeline (research → script → assets → render → upload)│
│  • State persistence in repo (production_queue.json)                        │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
        ┌───────────────────────────┼───────────────────────────┐
        ▼                           ▼                           ▼
┌───────────────┐          ┌───────────────┐          ┌───────────────┐
│   RESEARCH    │          │    SCRIPT     │          │   ASSETS      │
│  (GitHub Act) │─────────▶│  (Gemini API) │─────────▶│ (edge-tts,    │
└───────────────┘          └───────────────┘          │  Manim,       │
                                                      │  Music/SFX)   │
                                                      └───────────────┘
                                    │                           │
                                    ▼                           ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                    GITHUB ACTIONS (CPU) - Rendering                         │
│  • Manim: animated maps, timelines, charts, diagrams                        │
│  • FFmpeg (libx264): Ken Burns pan/zoom, cross-dissolve transitions         │
│  • MoviePy: composition, audio mixing, subtitle burning                     │
│  • edge-tts: narration (en-US-AndrewNeural, en-US-ChristopherNeural)       │
│  • Direct artifact flow: local workspace → YouTube upload                   │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                      YOUTUBE UPLOAD (GitHub Actions)                        │
│  • OAuth 2.0 with refresh token                                             │
│  • Resumable upload, 1600 quota units/video                                 │
│  • Scheduled publishing via publishAt (Mon/Wed/Sat 20:00 Istanbul)          │
│  • Custom thumbnail upload                                                  │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Key Features

- **Zero-budget operation**: Uses only free tiers (GitHub Actions public repo: unlimited Linux minutes, Gemini API free tier)
- **100% GitHub Actions**: No external cloud services needed; runs entirely on scheduled GitHub Actions runners
- **Cinematic quality**: 60-90 visual transitions per 15-min video, Ken Burns effects, Manim animations, neural TTS
- **Historical accuracy**: Multi-source research (Wikipedia, Wikidata, LOC, Wikimedia Commons) with fact-checking
- **Reliability**: 3-video backlog, automatic retries, validation gates, failure alerts
- **Monitoring**: GitHub Pages dashboard, Slack/email alerts on failure

## Quick Start

### Prerequisites

1. **GitHub account** (public repository)
2. **Google Cloud project** with YouTube Data API v3 enabled
3. **Gemini API key** (Google AI Studio) or Groq API key

### Setup

```bash
# 1. Clone repository
git clone https://github.com/yourusername/LONG_VIDEO_AUTOMATION
cd LONG_VIDEO_AUTOMATION

# 2. Configure secrets in GitHub Environments (production)
# Required secrets:
# - GEMINI_API_KEY (or GROQ_API_KEY)
# - YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN
# - ALERT_WEBHOOK_URL (optional, for Slack/Discord)

# 3. Prepare asset libraries
# - Download YouTube Audio Library music to assets/music/{mood}/
# - Download Pixabay/Freesound SFX to assets/sfx/
# - Install fonts: Cinzel, Source Serif Pro, IBM Plex Sans

# 4. Run one-time asset setup (downloads fonts, creates placeholders)
python scripts/setup_assets.py

# 5. Push to GitHub - workflows will start automatically
git push origin main
```

### YouTube OAuth Setup

```bash
# 1. Google Cloud Console → APIs & Services → Credentials
# 2. Create OAuth 2.0 Client ID (Desktop app)
# 3. Add redirect URI: http://localhost
# 4. Run local auth flow to generate refresh token:
python youtube/upload.py
# Follow browser prompt, then copy refresh token to GitHub secrets
```

## Configuration

All settings in `config/settings.yaml`:

- Video specs (1920x1080, 30fps, 15 min target)
- Publishing schedule (Mon/Wed/Sat 20:00 Europe/Istanbul)
- LLM provider (Gemini/Groq) and model
- TTS voices (en-US-AndrewNeural, en-US-ChristopherNeural)
- Visual style (colors, fonts, motion parameters)
- YouTube quota limits (1600 units/video, 10000/day)

## Production Pipeline

### Phase 1: Topic Discovery (Daily 06:00 UTC)
- Fetches historical events from Wikipedia "On This Day", Wikidata, LOC
- Scores topics by narrative potential, asset availability, originality
- Adds top candidates to production queue

### Phase 2: Research (Per Video)
- Deep-dive on selected topic
- Cross-references facts across sources
- Collects public domain visual assets (Wikimedia Commons, LOC, Internet Archive)

### Phase 3: Script Generation (Gemini/Groq)
- Generates 2,200-word documentary script
- 60-90 scenes with visual specifications
- Validates word count, scene count, duration

### Phase 4: Asset Generation
- Narration via edge-tts (documentary voices)
- Subtitles (SRT) synchronized to narration
- Historical image downloads (verified public domain, ≥1080p, no watermarks)
- Manim scene definitions for maps/timelines/charts
- Background music & SFX from local library
- Thumbnail generation

### Phase 5: CPU Rendering (GitHub Actions)
- Manim: animated maps, timelines, charts, diagrams (high quality, 1080p30)
- FFmpeg (libx264): Ken Burns pan/zoom on historical images
- MoviePy: cross-dissolve transitions, audio mixing, subtitle burning
- edge-tts narration, ducked background music, SFX
- Validation (duration, resolution, codecs, black frames)
- Direct upload to YouTube (no intermediate storage)

### Phase 6: YouTube Upload & Scheduling
- Resumable upload with exponential backoff
- Quota tracking (1600 units/video)
- Scheduled publish via `publishAt` (Istanbul timezone)
- Custom thumbnail upload
- Verification of scheduled time

## Monitoring

- **GitHub Pages Dashboard**: `https://yourusername.github.io/LONG_VIDEO_AUTOMATION/`
- **GitHub Actions**: Workflow runs show real-time progress
- **Alerts**: Slack/Discord webhook on failures
- **State**: `state/production_queue.json` in repo

## Cost Breakdown (Monthly, 12 Videos)

| Service | Free Tier Usage | Cost |
|---------|-----------------|------|
| GitHub Actions (public) | Unlimited Linux minutes | $0 |
| Gemini API | ~2M tokens/mo | $0 |
| YouTube API | 19,200 quota units | $0 |
| **Total** | | **$0/month** |

## Directory Structure

```
LONG_VIDEO_AUTOMATION/
├── .github/workflows/       # GitHub Actions workflows
├── config/                  # Central configuration (settings.yaml, prompts)
├── orchestrator/            # State management, pipeline runner, config loader
├── research/                # Topic discovery, scoring, research
├── scripts/                 # LLM script generation (Gemini/Groq)
├── assets/                  # TTS, subtitles, images, music, SFX, thumbnails
├── render/                  # CPU rendering (GitHub Actions)
├── youtube/                 # YouTube upload, OAuth, scheduling
├── monitoring/              # Dashboard generation
├── tests/                   # Unit/integration tests
├── docs/                    # Documentation
└── state/                   # Production queue (git-tracked)
```

## License

MIT License - see LICENSE file for details.

## Disclaimer

This system automates content creation for educational historical documentaries.
All facts are sourced from public domain/reliable sources.
No AI-generated content is presented as primary source material.
Users are responsible for compliance with YouTube ToS and copyright law.
#!/usr/bin/env python3
"""
Script Generation for LONG_VIDEO_AUTOMATION.
Uses Google GenAI SDK (google-genai) with dynamic flash model selection
to generate a structured 8-10 minute English historical documentary script
with 25 narrated segments and Wikipedia/Wikimedia search queries.
"""
from __future__ import annotations
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any


def generate_script(video, config, state_manager):
    """Pipeline handler for script generation phase."""
    video_id = video.video_id
    research = video.research_package or {}

    # Build research context for LLM
    research_context = build_research_context(research)

    # Generate script via LLM (Gemini 3 Flash via google-genai)
    script_json = call_llm_for_script(research_context, config)

    if not script_json:
        return {"success": False, "error": "LLM script generation failed"}

    # Validate script structure
    validation = validate_script(script_json, config)
    if not validation["valid"]:
        return {"success": False, "error": f"Script validation failed: {validation['errors']}"}

    # Store script
    updates = {"script": script_json}
    return {"success": True, "updates": updates}


def build_research_context(research: dict) -> str:
    """Build structured research context for LLM prompt."""
    parts = [
        f"TOPIC: {research.get('topic', 'Unknown')}",
        f"YEAR: {research.get('year', 'Unknown')}",
        f"SOURCE: {research.get('source', 'Unknown')}",
        "",
        "RAW TEXT:",
        research.get("raw_text", research.get("description", "No description available")),
        "",
    ]

    if research.get("wikipedia_pages"):
        parts.append("WIKIPEDIA PAGES:")
        for page in research["wikipedia_pages"][:10]:
            parts.append(f"  - {page}")
        parts.append("")

    if research.get("entities"):
        parts.append("KEY ENTITIES (Wikidata):")
        for entity in research["entities"][:20]:
            parts.append(f"  - {entity.get('label', '')} ({entity.get('id', '')}): {entity.get('description', '')}")
        parts.append("")

    if research.get("citations"):
        parts.append("CITATIONS:")
        for cite in research["citations"][:10]:
            parts.append(f"  - {cite}")
        parts.append("")

    return "\n".join(parts)


def call_llm_for_script(research_context: str, config) -> dict | None:
    """Call Google Gemini 3 Flash API via google-genai SDK with dynamic model selection."""
    provider = getattr(config.llm, "provider", "gemini")
    temperature = getattr(config.llm, "temperature", 0.3)
    max_tokens = getattr(config.llm, "max_tokens", 8192)
    system_prompt = load_system_prompt(config)

    user_prompt = f"""Generate a documentary script for the following historical topic.

RESEARCH CONTEXT:
{research_context}

REQUIREMENTS:
- ~8-10 minutes total narration (25 segments, ~24 seconds each)
- 25 narrated segments (each ~24 seconds, visual change per segment)
- 8-10 minute target duration (480-600 seconds)
- MINIMUM 1500 words total (target 1500-2000) for 8+ minute runtime at ~150 wpm
- Output MUST be valid JSON matching the exact schema in system prompt
- Every factual claim must be traceable to research context
- No invented quotes, dialogue, or specific numbers not in research
- Use present tense narration where possible
- Include [PAUSE] and [BEAT] pacing cues
- Each segment MUST include a "wikimedia_query" field for fetching historical images from Wikipedia/Wikimedia Commons

Return ONLY the JSON object, no markdown formatting."""

    if provider != "gemini":
        print(f"Only 'gemini' provider supported, got: {provider}", file=sys.stderr)
        return None

    result = call_gemini_flash(system_prompt, user_prompt, temperature, max_tokens)
    if result is not None:
        return result

    # LLM failed - do NOT fall back to programmatic scripts
    print("ERROR: LLM generation failed and no fallback allowed", file=sys.stderr)
    return None


def call_gemini_flash(system_prompt: str, user_prompt: str, temperature: float, max_tokens: int) -> dict | None:
    """Call Google Gemini Flash API via google-genai SDK with dynamic model selection and exponential backoff retry."""
    from google import genai
    from google.genai import types
    import time

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("ERROR: GEMINI_API_KEY not set", file=sys.stderr)
        return None

    client = genai.Client(api_key=api_key)

    # Dynamically pick the latest available flash models
    flash_models = []
    try:
        for model in client.models.list():
            name = model.name.lower()
            if name.startswith("models/"):
                name = name[7:]
            if "flash" in name and ("3" in name or "preview" in name or "2.5" in name or "2.0" in name or "1.5" in name):
                flash_models.append(name)
    except Exception:
        pass

    # Define model fallback chain: prioritize gemini-3.5-flash-lite, then gemini-3.5-flash
    model_fallback_chain = [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash-preview",
        "gemini-3.5-flash",
        "gemini-3.5-flash-latest",
        "gemini-2.5-flash-preview",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-1.5-flash",
        "gemini-1.5-flash-latest",
    ]
    # Filter to only available models
    available_models = [m for m in model_fallback_chain if m in flash_models]
    if not available_models and flash_models:
        available_models = flash_models
    if not available_models:
        available_models = ["gemini-3.5-flash-lite", "gemini-3.5-flash"]  # Last resort

    # Define JSON schema for structured output (defined once, reused across retries)
    segment_schema = types.Schema(
        type=types.Type.OBJECT,
        properties={
            "segment_id": types.Schema(type=types.Type.INTEGER),
            "start_time": types.Schema(type=types.Type.NUMBER),
            "end_time": types.Schema(type=types.Type.NUMBER),
            "narration": types.Schema(type=types.Type.STRING),
            "visual_type": types.Schema(type=types.Type.STRING, enum=["ken_burns", "text_quote", "title_card", "map", "diagram"]),
            "visual_prompt": types.Schema(type=types.Type.STRING),
            "wikimedia_query": types.Schema(type=types.Type.STRING),
            "transition": types.Schema(type=types.Type.STRING, enum=["cross_dissolve", "ink_wipe", "map_route", "cut", "fade"]),
            "music_mood": types.Schema(type=types.Type.STRING, enum=["somber", "tense", "triumphant", "mysterious", "peaceful", "dramatic"]),
            "subtitle_text": types.Schema(type=types.Type.STRING),
        },
        required=["segment_id", "start_time", "end_time", "narration", "visual_type", "visual_prompt", "wikimedia_query", "transition", "music_mood", "subtitle_text"],
    )

    script_schema = types.Schema(
        type=types.Type.OBJECT,
        properties={
            "title": types.Schema(type=types.Type.STRING),
            "description": types.Schema(type=types.Type.STRING),
            "estimated_duration_seconds": types.Schema(type=types.Type.INTEGER),
            "word_count": types.Schema(type=types.Type.INTEGER),
            "segments": types.Schema(type=types.Type.ARRAY, items=segment_schema),
            "tags": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
            "sources": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
        },
        required=["title", "description", "estimated_duration_seconds", "word_count", "segments", "tags", "sources"],
    )

    # Retry configuration
    max_retries = 4
    base_wait = 10  # seconds: 10s, 20s, 40s, 80s
    retryable_errors = ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")

    last_error = None

    for model_idx, model_name in enumerate(available_models):
        print(f"Trying model: {model_name} (attempt {model_idx + 1}/{len(available_models)})")

        for attempt in range(max_retries):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=temperature,
                        max_output_tokens=max_tokens,
                        response_mime_type="application/json",
                        response_schema=script_schema,
                    ),
                )

                if response.text:
                    text = response.text.strip()
                    if text.startswith("```json"):
                        text = text[7:]
                    if text.startswith("```"):
                        text = text[3:]
                    if text.endswith("```"):
                        text = text[:-3]
                    text = text.strip()

                    try:
                        result = json.loads(text)
                        print(f"Success with model: {model_name}")
                        return result
                    except json.JSONDecodeError as e:
                        print(f"JSON parse error with {model_name}: {e}", file=sys.stderr)
                        print(f"Raw response (first 500 chars): {text[:500]}", file=sys.stderr)
                        # Don't retry JSON parse errors - try next model
                        break

                # Empty response - retry
                last_error = "Empty response from API"

            except Exception as e:
                error_str = str(e)
                last_error = error_str
                print(f"Attempt {attempt + 1}/{max_retries} failed for {model_name}: {error_str}")

                # Check if error is retryable (503, 429, UNAVAILABLE, RESOURCE_EXHAUSTED)
                is_retryable = any(code in error_str for code in retryable_errors)

                if is_retryable and attempt < max_retries - 1:
                    wait_time = base_wait * (2 ** attempt)  # 10s, 20s, 40s, 80s
                    print(f"Retryable error ({model_name}), waiting {wait_time}s before retry {attempt + 2}/{max_retries}...")
                    time.sleep(wait_time)
                    continue
                elif is_retryable and attempt == max_retries - 1:
                    print(f"Max retries ({max_retries}) reached for {model_name}. Trying next model in fallback chain...")
                    break  # Try next model
                else:
                    # Non-retryable error - try next model immediately
                    print(f"Non-retryable error for {model_name}, trying next model...")
                    break

        # If we exhausted retries for this model, continue to next model in fallback chain

    print(f"All models exhausted. Last error: {last_error}", file=sys.stderr)
    return None


def load_system_prompt(config) -> str:
    prompt_path = Path(getattr(config.llm, "system_prompt_file", "config/prompts/script_generation.txt"))
    if prompt_path.exists():
        with open(prompt_path, "r", encoding="utf-8") as f:
            return f.read()
    # Built-in fallback prompt if file not found
    return """You are an expert documentary scriptwriter for a YouTube history channel producing cinematic 8-10 minute historical documentaries.

## TASK
Write a compelling, narratively rich ~2,000-word documentary script on the given historical topic, divided into 25 distinct narrated segments (each ~24 seconds).

## OUTPUT FORMAT (JSON)
```json
{
  "title": "Compelling, SEO-friendly title (< 100 chars)",
  "description": "2-3 sentence hook for video description",
  "estimated_duration_seconds": 540,
  "word_count": 2000,
  "segments": [
    {
      "segment_id": 1,
      "start_time": 0.0,
      "end_time": 24.0,
      "narration": "Opening narration text...",
      "visual_type": "ken_burns",
      "visual_prompt": "Detailed description for historical image search",
      "wikimedia_query": "Wikipedia/Wikimedia Commons search query for this segment",
      "transition": "cross_dissolve",
      "music_mood": "somber",
      "subtitle_text": "Exact narration text for subtitle sync without pacing cues"
    }
  ],
  "tags": ["tag1", "tag2", ...],
  "sources": ["citation1", "citation2", ...]
}
```

## WRITING PRINCIPLES

### Hook (Segments 1-2, ~48 seconds)
- Open with a vivid, specific moment — not a general statement
- Pose an implicit question the documentary answers
- Establish stakes: why does this matter *now*?

### Narrative Structure (5-6 Acts, ~1.5-2 min each)
1. **Context** — World before the event
2. **Catalyst** — The spark / inciting incident
3. **Escalation** — Rising tension, key decisions
4. **Climax** — The pivotal moment
5. **Consequence** — Immediate aftermath
6. **Legacy** — Long-term impact, why it matters today

### Segment Distribution (25 segments = ~24 sec each)
- **Ken Burns photos**: 60% — historical images with slow pan/zoom
- **Text quotes/title cards**: 20% — Primary source excerpts, act breaks
- **Maps/diagrams**: 20% — Simple visual aids (can use gradient fallback)

### Narration Style
- **Present tense** where possible ("Napoleon stands at the ridge...")
- **Specific over general** ("the 18,000 men of the Old Guard" not "many soldiers")
- **Sensory details** — smell of gunpowder, sound of rain on canvas
- **Rhythm**: Short sentences for tension. Long, flowing for reflection.
- **Pacing cues**: [PAUSE] for emphasis, [BEAT] for scene transitions

### Wikimedia Queries
Each segment MUST include a "wikimedia_query" field with a specific search query for fetching a relevant historical image from Wikipedia/Wikimedia Commons. Examples:
- "Magna Carta 1215 Runnymede manuscript"
- "Napoleon Waterloo 1815 painting"
- "King John of England portrait"
- "Runnymede meadow aerial view"

### Fact Discipline
- **Never invent** quotes, dialogue, or specific numbers not in research
- **Attribute** contested claims ("According to British records...")
- **Flag uncertainty** in segment metadata if sources disagree
- **Use citations** from research package for every factual claim

## QUALITY CHECKLIST (Self-verify before output)
- [ ] Word count 1500-2000 (minimum 1500 for 8+ minutes)
- [ ] 25 segments with proper timing (sum ≈ 480-600s)
- [ ] Every factual claim traceable to research citations
- [ ] No invented quotes or dialogue
- [ ] Visual types distributed per ratios above
- [ ] Music mood shifts match narrative arcs
- [ ] Transitions vary (not all cross_dissolve)
- [ ] SEO title under 100 chars, includes topic + hook
- [ ] 15-20 relevant tags
- [ ] JSON is valid and parseable
- [ ] Every segment has a "wikimedia_query" field"""


def validate_script(script: dict, config) -> dict:
    """Validate generated script meets requirements."""
    errors = []
    warnings = []

    # Accept both "segments" (new) and "scenes" (legacy) field names
    segments = script.get("segments") or script.get("scenes", [])
    if "scenes" in script and "segments" not in script:
        warnings.append("Using legacy 'scenes' field; prefer 'segments'")
        script["segments"] = script["scenes"]

    # Required fields
    required = ["title", "description", "estimated_duration_seconds", "word_count", "segments", "tags", "sources"]
    for field in required:
        if field not in script:
            errors.append(f"Missing required field: {field}")

    if errors:
        return {"valid": False, "errors": errors, "warnings": warnings}

    # Word count check - ENFORCE minimum 1500 words for 8-10 minute documentary
    target_words = getattr(config.video, "target_word_count", 2000)
    word_count = script.get("word_count", 0)
    min_words = 1500  # Hard minimum for 8+ minutes at ~150 wpm narration
    if word_count < min_words:
        errors.append(f"Word count {word_count} below minimum {min_words} for 8+ minute documentary")
    elif abs(word_count - target_words) > 200:
        warnings.append(f"Word count {word_count} differs from target {target_words} by >200")

    # Segment count check (25 segments for full documentary)
    segment_count = len(segments)
    if segment_count != 25:
        warnings.append(f"Segment count {segment_count} != 25 (expected for full documentary)")

    # Duration check
    total_duration = 0
    valid_visual_types = {"ken_burns", "text_quote", "title_card", "map", "diagram"}
    valid_transitions = {"cross_dissolve", "ink_wipe", "map_route", "cut", "fade"}
    valid_moods = {"somber", "tense", "triumphant", "mysterious", "peaceful", "dramatic"}

    for i, segment in enumerate(segments):
        # Required segment fields
        for field in ["segment_id", "start_time", "end_time", "narration", "visual_type", "visual_prompt", "wikimedia_query", "transition", "music_mood", "subtitle_text"]:
            if field not in segment:
                errors.append(f"Segment {i}: missing field '{field}'")

        # Timing
        start = segment.get("start_time", 0)
        end = segment.get("end_time", 0)
        if end <= start:
            errors.append(f"Segment {segment.get('segment_id', i)}: end_time <= start_time")
        total_duration += (end - start)

        # Enum validation
        if segment.get("visual_type") not in valid_visual_types:
            warnings.append(f"Segment {segment.get('segment_id', i)}: unknown visual_type '{segment.get('visual_type')}'")
        if segment.get("transition") not in valid_transitions:
            warnings.append(f"Segment {segment.get('segment_id', i)}: unknown transition '{segment.get('transition')}'")
        if segment.get("music_mood") not in valid_moods:
            warnings.append(f"Segment {segment.get('segment_id', i)}: unknown music_mood '{segment.get('music_mood')}'")

        # Wikimedia query check
        if not segment.get("wikimedia_query", "").strip():
            warnings.append(f"Segment {segment.get('segment_id', i)}: empty wikimedia_query")

        # Segment narration word count check (each ~60-80 words for ~24s at 150 wpm)
        segment_words = len(segment.get("narration", "").split())
        if segment_words < 40:
            warnings.append(f"Segment {segment.get('segment_id', i)}: only {segment_words} words (aim for 60-80)")

    # Total duration check (~8-10 minutes = 480-600 seconds)
    if total_duration < 480 or total_duration > 650:
        warnings.append(f"Total segment duration {total_duration:.1f}s outside 480-650s range (expected 8-10 min)")

    # Title length
    if len(script.get("title", "")) > 100:
        warnings.append("Title exceeds 100 characters")

    # Tags count
    if len(script.get("tags", [])) > 20:
        warnings.append("More than 20 tags")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "word_count": word_count,
            "segment_count": segment_count,
            "total_duration": total_duration,
        }
    }


if __name__ == "__main__":
    # CLI test
    import yaml
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    # Simple test
    class MockConfig:
        llm = type('obj', (object,), {
            'provider': 'gemini',
            'temperature': 0.7,
            'max_tokens': 4000,
            'system_prompt_file': 'config/prompts/script_generation.txt'
        })()
        video = type('obj', (object,), {
            'target_duration_seconds': 600,
            'target_word_count': 2000,
            'target_scenes': 25
        })()

    print("Script generation module ready. Run via pipeline.")
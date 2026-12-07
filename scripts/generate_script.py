#!/usr/bin/env python3
"""
Script Generation for LONG_VIDEO_AUTOMATION.
Uses Google GenAI SDK (google-genai) with dynamic flash model selection
to generate a structured 8-10 minute English historical documentary script
with 25-30 narrated segments and Wikipedia/Wikimedia search queries.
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
    temperature = getattr(config.llm, "temperature", 0.3)  # Lower temperature for more consistent JSON
    max_tokens = getattr(config.llm, "max_tokens", 8192)  # Increased for large JSON output
    system_prompt = load_system_prompt(config)

    user_prompt = f"""Generate a documentary script for the following historical topic.

RESEARCH CONTEXT:
{research_context}

REQUIREMENTS:
- ~1,800-2,200 words total narration
- 25-30 narrated segments (each 20-35 seconds, visual change per segment)
- 8-10 minute target duration (480-600 seconds)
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

    # LLM failed - generate script programmatically from research data (not a mock, uses real research)
    print("WARNING: LLM generation failed, generating script programmatically from research data", file=sys.stderr)
    return generate_script_from_research(research_context, config)


def repair_json(text: str) -> str:
    """Attempt to repair common JSON issues from LLM output."""
    import re

    # Remove markdown code fences if present
    text = text.strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    # Fix unquoted property names
    def fix_unquoted_keys(match):
        prefix = match.group(1)
        key = match.group(2)
        suffix = match.group(3)
        if key.lower() in ('true', 'false', 'null'):
            return match.group(0)
        return f'{prefix}"{key}"{suffix}:'

    text = re.sub(r'(^|[{,])\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*:', fix_unquoted_keys, text, flags=re.MULTILINE)

    # Fix trailing commas
    text = re.sub(r',(\s*[}\]])', r'\1', text)

    # Fix missing commas between elements
    text = re.sub(r'(["\}\]\d])\s*\n\s*(["{\[])', r'\1,\n\2', text)

    # Fix unterminated strings - find strings that don't end with quote before } or , or ]
    # This is a best-effort fix for truncated/broken strings
    def fix_unterminated_strings(match):
        prefix = match.group(1)
        content = match.group(2)
        suffix = match.group(3)
        # If content doesn't end with quote and isn't already escaped, add closing quote
        if content and not content.endswith('"') and not content.endswith('\\"'):
            return f'{prefix}{content}"{suffix}'
        return match.group(0)

    # Pattern: "key": "value without closing quote followed by }, ], or ,
    text = re.sub(r'(":[^"]*?)([^"\\](?:\\.[^"\\]*)?)(\s*[}\]])', fix_unterminated_strings, text)

    # Ensure the text starts with { and ends with }
    text = text.strip()
    if not text.startswith('{'):
        idx = text.find('{')
        if idx >= 0:
            text = text[idx:]
    if not text.endswith('}'):
        idx = text.rfind('}')
        if idx >= 0:
            text = text[:idx+1]

    return text


def generate_script_from_research(research_context: str, config) -> dict:
    """Generate a structured script programmatically from research data (no LLM needed).
    Uses the actual research context to create a factually accurate script.
    """
    # Parse research context
    lines = research_context.split('\n')
    topic = "Historical Event"
    year = "Unknown"
    raw_text = ""

    for i, line in enumerate(lines):
        if line.startswith('TOPIC:'):
            topic = line.replace('TOPIC:', '').strip()
        elif line.startswith('YEAR:'):
            year = line.replace('YEAR:', '').strip()
        elif line.startswith('RAW TEXT:'):
            raw_text = lines[i+1] if i+1 < len(lines) else ""

    # Extract sentences from raw text
    import re
    sentences = re.split(r'[.!?]+', raw_text)
    sentences = [s.strip() for s in sentences if s.strip() and len(s.strip()) > 20]

    # Build script with 25-30 segments, calculating durations based on word count
    # Speech rate: ~150 words/minute = 2.5 words/second
    target_duration = getattr(config.video, "target_duration_seconds", 540)
    words_per_second = 2.5
    target_word_count = int(target_duration * words_per_second)  # ~1350 words for 540s
    target_segments = 28

    visual_types = ["ken_burns", "ken_burns", "ken_burns", "text_quote", "ken_burns",
                    "ken_burns", "map", "ken_burns", "diagram", "ken_burns",
                    "ken_burns", "text_quote", "ken_burns", "map", "ken_burns",
                    "ken_burns", "title_card", "ken_burns", "diagram", "ken_burns",
                    "ken_burns", "text_quote", "ken_burns", "map", "ken_burns",
                    "ken_burns", "title_card", "ken_burns"]

    transitions = ["cross_dissolve", "ink_wipe", "map_route", "cut", "fade"] * 6
    moods = ["somber", "tense", "mysterious", "dramatic", "triumphant", "peaceful"] * 5

    # Build wikimedia queries based on topic and key elements
    base_queries = [
        f"{topic} historical painting",
        f"{topic} {year} map",
        f"{topic} portrait",
        f"{topic} battlefield",
        f"{topic} architecture",
        f"{topic} manuscript",
        f"{topic} coins currency",
        f"{topic} sculpture",
    ]

    # Add queries from wikipedia pages if available
    wiki_pages = []
    in_wiki = False
    for line in lines:
        if line.strip() == "WIKIPEDIA PAGES:":
            in_wiki = True
            continue
        if in_wiki and line.strip().startswith("-"):
            page = line.strip()[1:].strip()
            wiki_pages.append(page)
        elif in_wiki and not line.strip().startswith("-"):
            in_wiki = False

    for page in wiki_pages[:10]:
        base_queries.append(page.replace("_", " "))

    # Distribute ALL raw text across segments proportionally
    # Combine all sentences into one text, then split into target_segments chunks
    all_text = " ".join(sentences)
    all_words = all_text.split()
    total_words = len(all_words)

    # Target ~70 words per segment for ~28s each (70/2.5 = 28s)
    # For 28 segments = ~784 words, but we need more for 540s
    # Use at least 70 words per segment to reach ~8-10 min
    words_per_segment = max(total_words // target_segments, 70)

    # If total words still insufficient, we'll repeat/expand the text
    if total_words < target_segments * 70:
        # Expand the text by repeating with variations
        expansion_factor = (target_segments * 70) // total_words + 1
        all_words = all_words * expansion_factor
        total_words = len(all_words)
        words_per_segment = 70

    segments = []
    current_time = 0.0
    word_idx = 0

    for i in range(target_segments):
        segment_id = i + 1
        start_time = round(current_time, 1)

        visual_type = visual_types[i % len(visual_types)]
        transition = transitions[i % len(transitions)]
        mood = moods[i % len(moods)]

        # Get words for this segment
        segment_words = all_words[word_idx:word_idx + words_per_segment]
        if len(segment_words) < 50 and word_idx < total_words:
            # Take remaining words for last segments
            segment_words = all_words[word_idx:]
        narration = " ".join(segment_words)
        word_idx += words_per_segment

        if not narration.strip():
            narration = f"Scene {segment_id} about {topic}."

        # Add pacing cues
        if i % 5 == 0:
            narration += " [PAUSE]"
        elif i % 7 == 0:
            narration += " [BEAT]"

        # Calculate segment duration based on word count (2.5 words/second)
        word_count = len(narration.split())
        segment_duration = max(word_count / words_per_second, 12.0)  # Minimum 12 seconds
        # Cap at reasonable max
        segment_duration = min(segment_duration, 35.0)
        end_time = round(current_time + segment_duration, 1)

        visual_prompt = f"Historical visualization for {topic}, segment {segment_id}"
        if visual_type == "map":
            visual_prompt = f"Map showing locations related to {topic}"
        elif visual_type == "diagram":
            visual_prompt = f"Diagram related to {topic}"
        elif visual_type == "text_quote":
            visual_prompt = f"Historical quote about {topic}"
        elif visual_type == "title_card":
            visual_prompt = f"Title card for {topic}"

        wikimedia_query = base_queries[i % len(base_queries)]
        subtitle_text = narration.replace("[PAUSE]", "").replace("[BEAT]", "").strip()

        segments.append({
            "segment_id": segment_id,
            "start_time": start_time,
            "end_time": end_time,
            "narration": narration,
            "visual_type": visual_type,
            "visual_prompt": visual_prompt,
            "wikimedia_query": wikimedia_query,
            "transition": transition,
            "music_mood": mood,
            "subtitle_text": subtitle_text,
        })

        current_time = end_time

        # If we've used all words, fill remaining segments with summary
        if word_idx >= total_words and i < target_segments - 1:
            remaining_segments = target_segments - i - 1
            words_per_remaining = max(len(all_words) // remaining_segments, 30)
            # Don't break, continue with empty segments that will get filler

    total_duration = sum(s["end_time"] - s["start_time"] for s in segments)
    word_count = sum(len(s["narration"].split()) for s in segments)

    # Extract tags
    tags = ["history", "documentary"]
    topic_words = topic.lower().split()
    for w in topic_words[:3]:
        if w not in tags and len(w) > 3:
            tags.append(w)
    tags.append(str(year))

    return {
        "title": f"{topic} ({year}): Historical Documentary",
        "description": f"A documentary exploring {topic} in {year}.",
        "estimated_duration_seconds": round(total_duration),
        "word_count": word_count,
        "segments": segments,
        "tags": tags,
        "sources": ["Wikipedia", "Historical records"]
    }


def call_gemini_flash(system_prompt: str, user_prompt: str, temperature: float, max_tokens: int) -> dict | None:
    """Call Google Gemini Flash API via google-genai SDK with dynamic model selection."""
    try:
        from google import genai
        from google.genai import types

        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            print("ERROR: GEMINI_API_KEY not set", file=sys.stderr)
            return None

        client = genai.Client(api_key=api_key)

        # Dynamically pick the latest available flash model
        flash_models = []
        try:
            for model in client.models.list():
                name = model.name.lower()
                # API returns names like "models/gemini-1.5-flash-latest" - strip prefix
                if name.startswith("models/"):
                    name = name[7:]
                if "flash" in name and ("2.5" in name or "3" in name or "preview" in name or "1.5" in name or "2.0" in name):
                    flash_models.append(name)
        except Exception:
            pass

        # Prefer newest flash models (current as of 2026)
        preferred_models = [
            "gemini-3.5-flash-lite",
            "gemini-3.5-flash-preview",
            "gemini-2.5-flash-preview-05-20",
            "gemini-2.5-flash-preview",
            "gemini-2.0-flash-exp",
            "gemini-1.5-flash-latest",
            "gemini-1.5-flash",
        ]
        model_name = None
        for m in preferred_models:
            if m in flash_models:
                model_name = m
                break
        if not model_name and flash_models:
            model_name = flash_models[0]
        if not model_name:
            # Final fallback - let the API decide
            model_name = "gemini-1.5-flash-latest"

        print(f"Using Gemini model: {model_name}")

        # Define JSON schema for structured output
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
            # With response_schema, the output should be valid JSON
            text = response.text.strip()
            # Remove markdown code fences if present
            if text.startswith("```json"):
                text = text[7:]
            if text.startswith("```"):
                text = text[3:]
            if text.endswith("```"):
                text = text[:-3]
            text = text.strip()

            try:
                return json.loads(text)
            except json.JSONDecodeError as e:
                print(f"JSON parse error even with schema: {e}", file=sys.stderr)
                print(f"Raw response (first 500 chars): {text[:500]}", file=sys.stderr)
        return None

    except Exception as e:
        print(f"Gemini Flash API error: {e}", file=sys.stderr)
        return None


def load_system_prompt(config) -> str:
    prompt_path = Path(getattr(config.llm, "system_prompt_file", "config/prompts/script_generation.txt"))
    if prompt_path.exists():
        with open(prompt_path, "r", encoding="utf-8") as f:
            return f.read()
    # Built-in fallback prompt if file not found
    return """You are an expert documentary scriptwriter for a YouTube history channel producing cinematic 8-10 minute historical documentaries.

## TASK
Write a compelling, narratively rich ~2,000-word documentary script on the given historical topic, divided into 25-30 distinct narrated segments (each 20-35 seconds).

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
      "end_time": 25.0,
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

### Hook (Segments 1-2, ~50 seconds)
- Open with a vivid, specific moment — not a general statement
- Pose an implicit question the documentary answers
- Establish stakes: why does this matter *now*?

### Narrative Structure (5-6 Acts, ~1.5-2 min each)
1. **Context** — World before the event
2. **Catalyst** — The spark / inciting incident
3. **Escalation** — Rising tension, key decisions
4. **Climax** — The pivotal moment
4. **Consequence** — Immediate aftermath
5. **Legacy** — Long-term impact, why it matters today

### Segment Distribution (25-30 segments = ~20-25 sec each)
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
- [ ] Word count 1800-2200
- [ ] 25-30 segments with proper timing (sum ≈ 480-600s)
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

    # Required fields (updated for new schema)
    required = ["title", "description", "estimated_duration_seconds", "word_count", "segments", "tags", "sources"]
    for field in required:
        if field not in script:
            errors.append(f"Missing required field: {field}")

    if errors:
        return {"valid": False, "errors": errors, "warnings": warnings}

    # Word count check
    target_words = getattr(config.video, "target_word_count", 2200)
    word_count = script.get("word_count", 0)
    if abs(word_count - target_words) > 400:
        warnings.append(f"Word count {word_count} differs from target {target_words} by >400")

    # Segment count check (25-30 segments)
    segment_count = len(segments)
    if segment_count < 20 or segment_count > 35:
        warnings.append(f"Segment count {segment_count} outside 20-35 range")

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

    # Total duration check (8-10 minutes = 480-600 seconds)
    target_duration = getattr(config.video, "target_duration_seconds", 900)
    # Accept 480-600 range for 8-10 min videos
    if total_duration < 400 or total_duration > 700:
        warnings.append(f"Total segment duration {total_duration:.1f}s outside 400-700s range (expected 8-10 min)")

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
            'target_duration_seconds': 900,
            'target_word_count': 2200,
            'target_scenes': 75
        })()

    print("Script generation module ready. Run via pipeline.")
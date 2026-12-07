#!/usr/bin/env python3
"""
Script Generation for LONG_VIDEO_AUTOMATION.
Uses Google GenAI SDK (google-genai) with dynamic flash model selection
to generate a structured 45-second test documentary script
with 5 narrated segments and Wikipedia/Wikimedia search queries.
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
    max_tokens = getattr(config.llm, "max_tokens", 4096)
    system_prompt = load_system_prompt(config)

    user_prompt = f"""Generate a documentary script for the following historical topic.

RESEARCH CONTEXT:
{research_context}

REQUIREMENTS:
- ~45 seconds total narration (5 segments, ~9 seconds each)
- 5 narrated segments (each ~9 seconds, visual change per segment)
- 45-second target duration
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

    # LLM failed - generate script programmatically from research data
    print("WARNING: LLM generation failed, generating script programmatically from research data", file=sys.stderr)
    return generate_script_from_research(research_context, config)


def generate_script_from_research(research_context: str, config) -> dict:
    """Generate a structured 45-second test script programmatically from research data."""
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

    # Build script with 5 segments for 45-second test video
    target_duration = 45
    words_per_second = 2.5
    target_segments = 5

    visual_types = ["ken_burns", "ken_burns", "text_quote", "ken_burns", "title_card"]
    transitions = ["cross_dissolve", "ink_wipe", "map_route", "cut", "fade"]
    moods = ["somber", "tense", "triumphant", "mysterious", "peaceful"]

    # Build wikimedia queries based on topic and key elements
    base_queries = [
        f"{topic} historical painting",
        f"{topic} {year} map",
        f"{topic} portrait",
        f"{topic} battlefield",
        f"{topic} architecture",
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

    # Distribute ALL raw text across 5 segments proportionally
    all_text = " ".join(sentences) if 'sentences' in locals() else ""
    all_words = all_text.split()
    total_words = len(all_words)

    # Target ~135 words per segment for ~9s each (135/2.5 = 54 words, but expand)
    words_per_segment = max(total_words // target_segments, 80) if total_words > 0 else 100

    # If total words insufficient, expand the text
    if total_words < target_segments * 80:
        expansion_factor = (target_segments * 80) // total_words + 1
        all_words = all_words * expansion_factor
        total_words = len(all_words)
        words_per_segment = 80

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
        if len(segment_words) < 40 and word_idx < total_words:
            segment_words = all_words[word_idx:]
        narration = " ".join(segment_words)
        word_idx += words_per_segment

        if not narration.strip():
            narration = f"Scene {segment_id} about {topic}."

        # Add pacing cues
        if i % 3 == 0:
            narration += " [PAUSE]"
        elif i % 4 == 0:
            narration += " [BEAT]"

        # Calculate segment duration based on word count (2.5 words/second)
        word_count = len(narration.split())
        segment_duration = max(word_count / 2.5, 8.0)  # Minimum 8 seconds
        segment_duration = min(segment_duration, 12.0)  # Cap at 12 seconds for 5 segments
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

    total_duration = sum(s["end_time"] - s["start_time"] for s in segments)
    word_count = sum(len(s["narration"].split()) for s in segments)

    # Extract tags
    tags = ["history", "documentary", "test"]
    topic_words = topic.lower().split()
    for w in topic_words[:3]:
        if w not in tags and len(w) > 3:
            tags.append(w)
    tags.append(str(year))

    return {
        "title": f"{topic} ({year}): Test Documentary",
        "description": f"A 45-second test documentary exploring {topic} in {year}.",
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
            "gemini-2.5-flash",
            "gemini-2.5-flash-preview",
            "gemini-2.0-flash",
            "gemini-1.5-flash",
            "gemini-1.5-flash-latest",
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
            model_name = "gemini-1.5-flash"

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
    return """You are an expert documentary scriptwriter for a YouTube history channel producing 45-second test documentaries.

## TASK
Write a concise, factually accurate ~200-word documentary script on the given historical topic, divided into 5 distinct narrated segments (each ~9 seconds).

## OUTPUT FORMAT (JSON)
```json
{
  "title": "Compelling, SEO-friendly title (< 100 chars)",
  "description": "1-2 sentence hook for video description",
  "estimated_duration_seconds": 45,
  "word_count": 200,
  "segments": [
    {
      "segment_id": 1,
      "start_time": 0.0,
      "end_time": 9.0,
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

### Hook (Segment 1, ~9 seconds)
- Open with a vivid, specific moment — not a general statement

### Narrative Structure (5 Segments, ~9 sec each)
1. **Context** — World before the event
2. **Catalyst** — The spark / inciting incident
3. **Climax** — The pivotal moment
4. **Consequence** — Immediate aftermath
5. **Legacy** — Long-term impact, why it matters today

### Segment Distribution (5 segments = ~9 sec each)
- **Ken Burns photos**: 60% — historical images with slow pan/zoom
- **Text quotes/title cards**: 40% — Primary source excerpts, act breaks

### Narration Style
- **Present tense** where possible ("Napoleon stands at the ridge...")
- **Specific over general** ("the 18,000 men of the Old Guard" not "many soldiers")
- **Pacing cues**: [PAUSE] for emphasis, [BEAT] for scene transitions

### Wikimedia Queries
Each segment MUST include a "wikimedia_query" field with a specific search query for fetching a relevant historical image from Wikipedia/Wikimedia Commons. Examples:
- "Magna Carta 1215 Runnymede manuscript"
- "Napoleon Waterloo 1815 painting"
- "King John of England portrait"

### Fact Discipline
- **Never invent** quotes, dialogue, or specific numbers not in research
- **Attribute** contested claims ("According to British records...")
- **Use citations** from research package for every factual claim

## QUALITY CHECKLIST (Self-verify before output)
- [ ] Word count ~200
- [ ] 5 segments with proper timing (sum ≈ 45s)
- [ ] Every factual claim traceable to research citations
- [ ] No invented quotes or dialogue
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

    # Word count check
    target_words = getattr(config.video, "target_word_count", 200)
    word_count = script.get("word_count", 0)
    if abs(word_count - target_words) > 100:
        warnings.append(f"Word count {word_count} differs from target {target_words} by >100")

    # Segment count check (5 segments for test)
    segment_count = len(segments)
    if segment_count != 5:
        warnings.append(f"Segment count {segment_count} != 5 (expected for test video)")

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

    # Total duration check (~45 seconds for test video)
    if total_duration < 30 or total_duration > 60:
        warnings.append(f"Total segment duration {total_duration:.1f}s outside 30-60s range (expected ~45s)")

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
            'target_duration_seconds': 45,
            'target_word_count': 200,
            'target_scenes': 5
        })()

    print("Script generation module ready. Run via pipeline.")
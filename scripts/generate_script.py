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
import random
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
    """Call Google Gemini 3 Flash API via google-genai SDK with 4-batch split generation."""
    provider = getattr(config.llm, "provider", "gemini")
    temperature = getattr(config.llm, "temperature", 0.3)
    max_tokens = getattr(config.llm, "max_tokens", 8192)
    system_prompt = load_system_prompt(config)

    if provider != "gemini":
        print(f"Only 'gemini' provider supported, got: {provider}", file=sys.stderr)
        return None

    # Split generation into 4 batches (6-7 segments each) for reliable word count
    # Batch 1: Title, description, tags, sources + Segments 1-7
    print("Generating script Batch 1 (Segments 1-7)...")
    batch1 = call_gemini_flash_batch(
        system_prompt=system_prompt,
        research_context=research_context,
        temperature=temperature,
        max_tokens=max_tokens,
        batch=1,
        previous_segments=None,
    )
    if not batch1:
        print("ERROR: Batch 1 generation failed", file=sys.stderr)
        return None

    # Batch 2: Segments 8-14 (passing Segment 7's ending context)
    print("Generating script Batch 2 (Segments 8-14)...")
    batch2 = call_gemini_flash_batch(
        system_prompt=system_prompt,
        research_context=research_context,
        temperature=temperature,
        max_tokens=max_tokens,
        batch=2,
        previous_segments=batch1.get("segments", []),
    )
    if not batch2:
        print("ERROR: Batch 2 generation failed", file=sys.stderr)
        return None

    # Batch 3: Segments 15-20 (passing Segment 14's ending context)
    print("Generating script Batch 3 (Segments 15-20)...")
    batch3 = call_gemini_flash_batch(
        system_prompt=system_prompt,
        research_context=research_context,
        temperature=temperature,
        max_tokens=max_tokens,
        batch=3,
        previous_segments=batch2.get("segments", []),
    )
    if not batch3:
        print("ERROR: Batch 3 generation failed", file=sys.stderr)
        return None

    # Batch 4: Segments 21-25 (passing Segment 20's ending context)
    print("Generating script Batch 4 (Segments 21-25)...")
    batch4 = call_gemini_flash_batch(
        system_prompt=system_prompt,
        research_context=research_context,
        temperature=temperature,
        max_tokens=max_tokens,
        batch=4,
        previous_segments=batch3.get("segments", []),
    )
    if not batch4:
        print("ERROR: Batch 4 generation failed", file=sys.stderr)
        return None

    # Merge all 4 batches
    merged_script = merge_script_batches([batch1, batch2, batch3, batch4])

    # AUTO TOP-UP: If total words < 1500, expand shortest segments
    merged_script = ensure_minimum_word_count(merged_script, research_context, config, min_words=1500)

    # Final validation
    validation = validate_script(merged_script, config)
    if not validation["valid"]:
        print(f"WARNING: Merged script validation warnings: {validation['warnings']}")

    return merged_script


def ensure_minimum_word_count(script: dict, research_context: str, config, min_words: int = 1500) -> dict:
    """Automatically expand shortest segments until total words >= min_words."""
    total_words = sum(len(s.get("narration", "").split()) for s in script.get("segments", []))

    if total_words >= min_words:
        print(f"Word count OK: {total_words} words (target >= {min_words})")
        return script

    print(f"Word count shortfall: {total_words} words, need >= {min_words}. Running expansion pass...")

    # Find segments with fewest words (candidates for expansion)
    segments = script.get("segments", [])
    segments_with_counts = [(i, s, len(s.get("narration", "").split())) for i, s in enumerate(segments)]
    segments_with_counts.sort(key=lambda x: x[2])  # Sort by word count ascending

    # Expand shortest segments one at a time until target reached
    max_expansion_passes = 3
    for pass_num in range(max_expansion_passes):
        if total_words >= min_words:
            break

        # Get shortest segment that hasn't been expanded yet
        for i, seg, word_count in segments_with_counts:
            if total_words >= min_words:
                break

            if word_count >= 85:  # Already good
                continue

            # Expand this segment
            expanded = expand_segment(
                segment=seg,
                segment_index=i,
                research_context=research_context,
                config=config,
                target_words=85,
            )
            if expanded:
                old_count = len(seg.get("narration", "").split())
                new_count = len(expanded.get("narration", "").split())
                total_words += (new_count - old_count)
                segments[i] = expanded
                print(f"  Expanded segment {seg['segment_id']}: {old_count} -> {new_count} words (total: {total_words})")

        # Re-sort for next pass
        segments_with_counts = [(i, s, len(s.get("narration", "").split())) for i, s in enumerate(segments)]
        segments_with_counts.sort(key=lambda x: x[2])

    script["word_count"] = total_words
    if segments:
        script["estimated_duration_seconds"] = segments[-1].get("end_time", 600)

    print(f"Final word count after expansion: {total_words} words")
    return script


def expand_segment(segment: dict, segment_index: int, research_context: str, config, target_words: int = 85) -> dict | None:
    """Expand a single segment with additional historical details."""
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None

    client = genai.Client(api_key=api_key)
    system_prompt = load_system_prompt(config)

    current_narration = segment.get("narration", "")
    current_words = len(current_narration.split())

    if current_words >= target_words:
        return segment

    prompt = f"""Expand the following documentary segment narration with 2-3 additional historical details/sentences.

CURRENT NARRATION ({current_words} words):
{current_narration}

RESEARCH CONTEXT:
{research_context}

REQUIREMENTS:
- Add 2-3 rich, detailed historical sentences with specific facts from research
- Maintain present tense narration style
- Include [PAUSE] or [BEAT] pacing cues naturally
- Target: ~{target_words} words total for this segment
- Do NOT change segment timing or structure
- Return ONLY the expanded narration text (no JSON, no markdown)"""

    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.3,
                max_output_tokens=2048,
            ),
        )

        if response.text:
            expanded_narration = response.text.strip()
            if expanded_narration and len(expanded_narration.split()) > current_words:
                new_segment = segment.copy()
                new_segment["narration"] = expanded_narration
                # Also update subtitle_text
                new_segment["subtitle_text"] = expanded_narration.replace("[PAUSE]", "").replace("[BEAT]", "").strip()
                return new_segment
    except Exception as e:
        print(f"Segment expansion failed: {e}")

    return None


def call_gemini_flash_batch(
    system_prompt: str,
    research_context: str,
    temperature: float,
    max_tokens: int,
    batch: int,
    previous_segments: list | None,
) -> dict | None:
    """Call Gemini for a specific batch of the script (1-4)."""
    from google import genai
    from google.genai import types
    import time
    import random

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("ERROR: GEMINI_API_KEY not set", file=sys.stderr)
        return None

    client = genai.Client(api_key=api_key)

    # Only use active models: gemini-3.5-flash-lite (primary), gemini-3.5-flash (secondary)
    model_fallback_chain = [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.5-flash-preview",
        "gemini-3.5-flash-latest",
    ]

    # Batch configurations
    batch_config = {
        1: {"name": "Segments 1-7", "seg_ids": list(range(1, 8)), "include_meta": True, "words": "450-600"},
        2: {"name": "Segments 8-14", "seg_ids": list(range(8, 15)), "include_meta": False, "words": "450-600"},
        3: {"name": "Segments 15-20", "seg_ids": list(range(15, 21)), "include_meta": False, "words": "450-600"},
        4: {"name": "Segments 21-25", "seg_ids": list(range(21, 26)), "include_meta": False, "words": "300-450"},
    }

    cfg = batch_config.get(batch, batch_config[1])
    seg_ids = cfg["seg_ids"]
    include_meta = cfg["include_meta"]
    target_words = cfg["words"]

    # Build context from previous segments
    prev_context = ""
    if previous_segments:
        prev_context = "\n".join([
            f"Segment {s['segment_id']}: {s['narration'][:200]}... (ends at {s['end_time']:.1f}s)"
            for s in previous_segments
        ])
        prev_context = f"PREVIOUS SEGMENTS CONTEXT:\n{prev_context}\n\n"

    # Build user prompt
    meta_fields = ""
    if include_meta:
        meta_fields = """- Generate title, description, tags, sources, AND segments {seg_ids} only
- Output fields: title, description, estimated_duration_seconds, word_count, segments (7 items), tags, sources""".format(seg_ids=seg_ids)
    else:
        meta_fields = """- Generate segments {seg_ids} ONLY (continuing from previous segment)
- Output fields: segments ({count} items, segment_id {start}-{end})""".format(
            seg_ids=seg_ids, count=len(seg_ids), start=seg_ids[0], end=seg_ids[-1])

    user_prompt = f"""Generate a documentary script BATCH for the following historical topic.

RESEARCH CONTEXT:
{research_context}

{prev_context}REQUIREMENTS:
{meta_fields}
- ~8-10 minutes total narration target (this batch: ~{target_words} words, {len(seg_ids)} segments)
- {len(seg_ids)} narrated segments (each ~24 seconds, visual change per segment)
- Segment IDs MUST be {seg_ids}
- Output MUST be valid JSON matching the exact schema in system prompt
- Every factual claim must be traceable to research context
- No invented quotes, dialogue, or specific numbers not in research
- Use present tense narration where possible
- Include [PAUSE] and [BEAT] pacing cues
- Each segment MUST include a "wikimedia_query" field for fetching historical images from Wikipedia/Wikimedia Commons
- CRITICAL: Each segment narration MUST be 65-85 words (4-5 rich, detailed historical sentences)
- Target: {target_words} words total for this batch

Return ONLY the JSON object, no markdown formatting."""

    # Schema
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

    if include_meta:
        response_schema = types.Schema(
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
    else:
        response_schema = types.Schema(
            type=types.Type.OBJECT,
            properties={
                "segments": types.Schema(type=types.Type.ARRAY, items=segment_schema),
            },
            required=["segments"],
        )

    # Retry configuration: 6 retries with jittered backoff (15s, 30s, 45s, 60s, 90s, 120s)
    max_retries = 6
    base_wait = 15
    retryable_errors = ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")

    last_error = None

    for model_idx, model_name in enumerate(model_fallback_chain):
        print(f"Trying model: {model_name} (Batch {batch} - {cfg['name']}, attempt {model_idx + 1}/{len(model_fallback_chain)})")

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
                        response_schema=response_schema,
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
                        print(f"Success with model: {model_name} (Batch {batch} - {cfg['name']})")
                        return result
                    except json.JSONDecodeError as e:
                        print(f"JSON parse error with {model_name}: {e}", file=sys.stderr)
                        print(f"Raw response (first 500 chars): {text[:500]}", file=sys.stderr)
                        break

                last_error = "Empty response from API"

            except Exception as e:
                error_str = str(e)
                last_error = error_str
                print(f"Batch {batch} Attempt {attempt + 1}/{max_retries} failed for {model_name}: {error_str}")

                is_retryable = any(code in error_str for code in retryable_errors)

                if is_retryable and attempt < max_retries - 1:
                    # Jittered backoff: base + random jitter
                    wait_time = base_wait * (attempt + 1) + random.uniform(0, 5)
                    wait_time = min(wait_time, 120)  # Cap at 120s
                    print(f"Retryable error ({model_name}), waiting {wait_time:.1f}s before retry {attempt + 2}/{max_retries}...")
                    time.sleep(wait_time)
                    continue
                elif is_retryable and attempt == max_retries - 1:
                    print(f"Max retries ({max_retries}) reached for {model_name}. Trying next model...")
                    break
                else:
                    print(f"Non-retryable error for {model_name}, trying next model...")
                    break

    print(f"All models exhausted for Batch {batch}. Last error: {last_error}", file=sys.stderr)
    return None


def merge_script_batches(batches: list[dict]) -> dict:
    """Merge 4 batches into a complete 25-segment script."""
    if not batches:
        return {}

    # Take metadata from first batch
    batch1 = batches[0]
    merged = {
        "title": batch1.get("title", ""),
        "description": batch1.get("description", ""),
        "estimated_duration_seconds": batch1.get("estimated_duration_seconds", 600),
        "word_count": 0,
        "segments": [],
        "tags": batch1.get("tags", []),
        "sources": batch1.get("sources", []),
    }

    all_segments = []

    for batch_idx, batch in enumerate(batches):
        batch_segments = batch.get("segments", [])
        if not batch_segments:
            continue

        # First batch: keep as-is (should have segment_ids 1-7)
        if batch_idx == 0:
            all_segments.extend(batch_segments)
        else:
            # Subsequent batches: adjust timing to continue from previous
            last_end = all_segments[-1].get("end_time", 0) if all_segments else 0

            for i, seg in enumerate(batch_segments):
                # Ensure correct segment_id based on batch
                expected_id = (batch_idx * 7) + (i + 1)
                if batch_idx == 3:  # Batch 4 has 5 segments (21-25)
                    expected_id = 21 + i
                seg["segment_id"] = expected_id

                # Adjust timing to continue from previous segment
                duration = seg.get("end_time", 0) - seg.get("start_time", 0)
                if duration <= 0:
                    duration = 24.0
                seg["start_time"] = last_end + (i * duration)
                seg["end_time"] = seg["start_time"] + duration
                all_segments.append(seg)

    merged["segments"] = all_segments

    # Recalculate total word count and duration
    total_words = sum(len(s.get("narration", "").split()) for s in all_segments)
    merged["word_count"] = total_words

    if all_segments:
        merged["estimated_duration_seconds"] = all_segments[-1].get("end_time", 600)

    return merged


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
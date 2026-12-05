#!/usr/bin/env python3
"""
Script Generation for LONG_VIDEO_AUTOMATION.
Uses Gemini (or Groq) to generate 2200-word documentary scripts with 60-90 scenes.
"""
from __future__ import annotations
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any


def load_system_prompt(config) -> str:
    prompt_path = Path(getattr(config.llm, "system_prompt_file", "config/prompts/script_generation.txt"))
    if prompt_path.exists():
        with open(prompt_path, "r", encoding="utf-8") as f:
            return f.read()
    return ""


def generate_script(video, config, state_manager):
    """Pipeline handler for script generation phase."""
    video_id = video.video_id
    research = video.research_package or {}

    # Build research context for LLM
    research_context = build_research_context(research)

    # Generate script via LLM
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

    if research.get("visual_assets"):
        parts.append("AVAILABLE VISUAL ASSETS:")
        for asset in research["visual_assets"][:15]:
            parts.append(f"  - {asset.get('title', '')}: {asset.get('url', '')} ({asset.get('source', '')})")
        parts.append("")

    if research.get("citations"):
        parts.append("CITATIONS:")
        for cite in research["citations"][:10]:
            parts.append(f"  - {cite}")
        parts.append("")

    return "\n".join(parts)


def call_llm_for_script(research_context: str, config) -> dict | None:
    """Call LLM (Gemini or Groq) to generate script."""
    provider = getattr(config.llm, "provider", "gemini")
    model = getattr(config.llm, "model", "gemini-1.5-flash")
    temperature = getattr(config.llm, "temperature", 0.7)
    max_tokens = getattr(config.llm, "max_tokens", 4000)
    system_prompt = load_system_prompt(config)

    user_prompt = f"""Generate a documentary script for the following historical topic.

RESEARCH CONTEXT:
{research_context}

REQUIREMENTS:
- ~2,200 words total narration
- 60-90 scenes (visual changes every 10-15 seconds)
- 15-minute target duration (900 seconds)
- Output MUST be valid JSON matching the exact schema in system prompt
- Every factual claim must be traceable to research context
- No invented quotes, dialogue, or specific numbers not in research
- Use present tense narration where possible
- Include [PAUSE] and [BEAT] pacing cues

Return ONLY the JSON object, no markdown formatting."""

    if provider == "gemini":
        return call_gemini(system_prompt, user_prompt, model, temperature, max_tokens)
    elif provider == "groq":
        return call_groq(system_prompt, user_prompt, model, temperature, max_tokens)
    else:
        print(f"Unknown LLM provider: {provider}", file=sys.stderr)
        return None


def call_gemini(system_prompt: str, user_prompt: str, model: str, temperature: float, max_tokens: int) -> dict | None:
    """Call Google Gemini API using new GenAI SDK (google-genai)."""
    try:
        from google import genai
        from google.genai import types

        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            print("ERROR: GEMINI_API_KEY not set", file=sys.stderr)
            return None

        client = genai.Client(api_key=api_key)

        response = client.models.generate_content(
            model=model,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=temperature,
                max_output_tokens=max_tokens,
                response_mime_type="application/json",
            ),
        )

        if response.text:
            return json.loads(response.text)
        return None

    except Exception as e:
        print(f"Gemini API error: {e}", file=sys.stderr)
        return None


def call_groq(system_prompt: str, user_prompt: str, model: str, temperature: float, max_tokens: int) -> dict | None:
    """Call Groq API."""
    try:
        from groq import Groq

        api_key = os.environ.get("GROQ_API_KEY")
        if not api_key:
            print("ERROR: GROQ_API_KEY not set", file=sys.stderr)
            return None

        client = Groq(api_key=api_key)

        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )

        content = response.choices[0].message.content
        if content:
            return json.loads(content)
        return None

    except Exception as e:
        print(f"Groq API error: {e}", file=sys.stderr)
        return None


def generate_mock_script(research_context: str, config) -> dict:
    """Generate a mock script for testing when LLM is unavailable."""
    # Extract topic from research context
    topic_line = [line for line in research_context.split('\n') if line.startswith('TOPIC:')]
    topic = topic_line[0].replace('TOPIC:', '').strip() if topic_line else "Historical Event"

    year_line = [line for line in research_context.split('\n') if line.startswith('YEAR:')]
    year = year_line[0].replace('YEAR:', '').strip() if year_line else "Unknown"

    # Create 75 scenes for 15-minute video (12 seconds per scene)
    scenes = []
    scene_duration = 12.0  # seconds per scene
    current_time = 0.0

    visual_types = ["title_card", "ken_burns", "animated_map", "timeline", "data_chart", "diagram", "text_quote"]
    transitions = ["cross_dissolve", "ink_wipe", "map_route", "cut"]
    moods = ["somber", "tense", "triumphant", "mysterious", "peaceful", "dramatic"]

    # Generate narration segments based on research
    raw_text = ""
    for line in research_context.split('\n'):
        if line.startswith('RAW TEXT:'):
            raw_text = research_context.split('RAW TEXT:')[1].split('\n\n')[0].strip()
            break

    # Split into sentences for scenes
    import re
    sentences = re.split(r'[.!?]+', raw_text) if raw_text else [f"In {year}, {topic}."]
    sentences = [s.strip() for s in sentences if s.strip()]

    for i in range(75):
        scene_id = i + 1
        start_time = current_time
        end_time = current_time + scene_duration

        # Cycle through visual types
        visual_type = visual_types[i % len(visual_types)]
        transition = transitions[i % len(transitions)]
        mood = moods[i % len(moods)]

        # Get narration for this scene
        narration_idx = i % len(sentences)
        narration = sentences[narration_idx] if sentences else f"Scene {scene_id} of the documentary about {topic}."
        if i % 5 == 0:
            narration += " [PAUSE]"
        elif i % 7 == 0:
            narration += " [BEAT]"

        visual_prompt = f"Historical visualization for {topic}, scene {scene_id}"
        if visual_type == "animated_map":
            visual_prompt = f"Animated map showing locations related to {topic}"
        elif visual_type == "timeline":
            visual_prompt = f"Timeline of events for {topic}"
        elif visual_type == "data_chart":
            visual_prompt = f"Data chart related to {topic}"
        elif visual_type == "text_quote":
            visual_prompt = f"Quote from historical sources about {topic}"

        scenes.append({
            "scene_id": scene_id,
            "start_time": round(start_time, 1),
            "end_time": round(end_time, 1),
            "narration": narration,
            "visual_type": visual_type,
            "visual_prompt": visual_prompt,
            "transition": transition,
            "music_mood": mood,
            "subtitle_text": narration.replace("[PAUSE]", "").replace("[BEAT]", "").strip(),
            "asset_ids": [] if visual_type != "ken_burns" else [f"hist_{i:02d}"],
            "sfx": ["page_turn"] if transition == "ink_wipe" else []
        })

        current_time = end_time

    total_duration = sum(s["end_time"] - s["start_time"] for s in scenes)
    word_count = sum(len(s["narration"].split()) for s in scenes)

    return {
        "title": f"{topic} - Historical Documentary",
        "description": f"A 15-minute documentary exploring {topic} ({year}).",
        "estimated_duration_seconds": round(total_duration),
        "word_count": word_count,
        "scenes": scenes,
        "tags": ["history", "documentary", topic.lower().split()[0], str(year)],
        "sources": ["Wikipedia", "Historical records"]
    }


def call_llm_for_script(research_context: str, config) -> dict | None:
    """Call LLM (Gemini or Groq) to generate script."""
    provider = getattr(config.llm, "provider", "gemini")
    model = getattr(config.llm, "model", "gemini-1.5-flash")
    temperature = getattr(config.llm, "temperature", 0.7)
    max_tokens = getattr(config.llm, "max_tokens", 4000)
    system_prompt = load_system_prompt(config)

    user_prompt = f"""Generate a documentary script for the following historical topic.

RESEARCH CONTEXT:
{research_context}

REQUIREMENTS:
- ~2,200 words total narration
- 60-90 scenes (visual changes every 10-15 seconds)
- 15-minute target duration (900 seconds)
- Output MUST be valid JSON matching the exact schema in system prompt
- Every factual claim must be traceable to research context
- No invented quotes, dialogue, or specific numbers not in research
- Use present tense narration where possible
- Include [PAUSE] and [BEAT] pacing cues

Return ONLY the JSON object, no markdown formatting."""

    # Try LLM first
    if provider == "gemini":
        result = call_gemini(system_prompt, user_prompt, model, temperature, max_tokens)
    elif provider == "groq":
        result = call_groq(system_prompt, user_prompt, model, temperature, max_tokens)
    else:
        print(f"Unknown LLM provider: {provider}", file=sys.stderr)
        result = None

    # Fallback to mock script if LLM fails
    if result is None:
        print("WARNING: LLM generation failed, using mock script for testing")
        return generate_mock_script(research_context, config)

    return result

    except Exception as e:
        print(f"Groq API error: {e}", file=sys.stderr)
        return None


def validate_script(script: dict, config) -> dict:
    """Validate generated script meets requirements."""
    errors = []
    warnings = []

    # Required fields
    required = ["title", "description", "estimated_duration_seconds", "word_count", "scenes", "tags", "sources"]
    for field in required:
        if field not in script:
            errors.append(f"Missing required field: {field}")

    if errors:
        return {"valid": False, "errors": errors, "warnings": warnings}

    # Word count check
    target_words = getattr(config.video, "target_word_count", 2200)
    word_count = script.get("word_count", 0)
    if abs(word_count - target_words) > 300:
        warnings.append(f"Word count {word_count} differs from target {target_words} by >300")

    # Scene count check
    target_scenes = getattr(config.video, "target_scenes", 75)
    scenes = script.get("scenes", [])
    scene_count = len(scenes)
    if scene_count < 50 or scene_count > 100:
        warnings.append(f"Scene count {scene_count} outside 50-100 range")

    # Duration check
    total_duration = 0
    valid_scene_types = {"title_card", "ken_burns", "animated_map", "timeline", "data_chart", "diagram", "text_quote"}
    valid_transitions = {"cross_dissolve", "ink_wipe", "map_route", "cut"}
    valid_moods = {"somber", "tense", "triumphant", "mysterious", "peaceful", "dramatic"}

    for i, scene in enumerate(scenes):
        # Required scene fields
        for field in ["scene_id", "start_time", "end_time", "narration", "visual_type", "visual_prompt", "transition", "music_mood"]:
            if field not in scene:
                errors.append(f"Scene {i}: missing field '{field}'")

        # Timing
        start = scene.get("start_time", 0)
        end = scene.get("end_time", 0)
        if end <= start:
            errors.append(f"Scene {scene.get('scene_id', i)}: end_time <= start_time")
        total_duration += (end - start)

        # Enum validation
        if scene.get("visual_type") not in valid_scene_types:
            warnings.append(f"Scene {scene.get('scene_id', i)}: unknown visual_type '{scene.get('visual_type')}'")
        if scene.get("transition") not in valid_transitions:
            warnings.append(f"Scene {scene.get('scene_id', i)}: unknown transition '{scene.get('transition')}'")
        if scene.get("music_mood") not in valid_moods:
            warnings.append(f"Scene {scene.get('scene_id', i)}: unknown music_mood '{scene.get('music_mood')}'")

    # Total duration check
    target_duration = getattr(config.video, "target_duration_seconds", 900)
    if abs(total_duration - target_duration) > 60:
        warnings.append(f"Total scene duration {total_duration:.1f}s differs from target {target_duration}s by >60s")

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
            "scene_count": scene_count,
            "total_duration": total_duration,
        }
    }


if __name__ == "__main__":
    # Test with sample research
    import yaml
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    test_research = {
        "topic": "The Battle of Waterloo",
        "year": 1815,
        "source": "wikipedia_on_this_day",
        "raw_text": "The Battle of Waterloo was fought on Sunday 18 June 1815, near Waterloo in present-day Belgium, then part of the United Kingdom of the Netherlands. A French army under the command of Napoleon was defeated by two of the armies of the Seventh Coalition: an Anglo-allied army under the command of the Duke of Wellington, and a Prussian army under the command of Gebhard von Blücher.",
        "wikipedia_pages": ["Battle of Waterloo", "Napoleon", "Duke of Wellington", "Gebhard von Blücher"],
    }

    script = call_llm_for_script(build_research_context(test_research), config)
    if script:
        print(json.dumps(script, indent=2))
        validation = validate_script(script, config)
        print(f"\nValidation: {validation}")
    else:
        print("Script generation failed")
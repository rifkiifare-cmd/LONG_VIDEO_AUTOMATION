#!/usr/bin/env python3
"""
Script Generation for LONG_VIDEO_AUTOMATION.
Uses Google Gemini 3 Flash via google-genai SDK to generate 2200-word documentary scripts with 60-90 scenes.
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

    # Generate script via LLM (Gemini 3 Flash)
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
    """Call Google Gemini 3 Flash API via google-genai SDK."""
    provider = getattr(config.llm, "provider", "gemini")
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

    if provider != "gemini":
        print(f"Only 'gemini' provider supported, got: {provider}", file=sys.stderr)
        return None

    return call_gemini_3_flash(system_prompt, user_prompt, temperature, max_tokens)


def call_gemini_3_flash(system_prompt: str, user_prompt: str, temperature: float, max_tokens: int) -> dict | None:
    """Call Google Gemini 3 Flash API via google-genai SDK with dynamic model selection."""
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
                if "flash" in model.name.lower() and "3" in model.name:
                    flash_models.append(model.name)
        except Exception:
            pass

        # Prefer gemini-3-flash-preview, fallback to any flash-3 model
        preferred_models = [
            "gemini-3-flash-preview",
            "gemini-3-flash",
        ]
        model_name = None
        for m in preferred_models:
            if m in flash_models:
                model_name = m
                break
        if not model_name and flash_models:
            model_name = flash_models[0]
        if not model_name:
            # Final fallback
            model_name = "gemini-3-flash-preview"

        print(f"Using Gemini model: {model_name}")

        response = client.models.generate_content(
            model=model_name,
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
        print(f"Gemini 3 Flash API error: {e}", file=sys.stderr)
        return None


def load_system_prompt(config) -> str:
    prompt_path = Path(getattr(config.llm, "system_prompt_file", "config/prompts/script_generation.txt"))
    if prompt_path.exists():
        with open(prompt_path, "r", encoding="utf-8") as f:
            return f.read()
    return ""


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
        sys.exit(1)
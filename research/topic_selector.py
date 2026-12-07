#!/usr/bin/env python3
"""
Topic Discovery & Selection for LONG_VIDEO_AUTOMATION.
Fetches historical topics from multiple sources, scores them, and outputs candidates.
"""
from __future__ import annotations
import argparse
import asyncio
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import wikipediaapi
import httpx
from google import genai
from google.genai import types


class TopicSource:
    """Base class for topic sources."""

    async def fetch_candidates(self, min_years_ago: int, max_age_days: int) -> list[dict]:
        raise NotImplementedError


class WikipediaOnThisDay(TopicSource):
    """Fetch historical events from Wikipedia's 'On This Day' API."""

    def __init__(self, user_agent: str):
        self.user_agent = user_agent
        self.client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": user_agent})

    async def fetch_candidates(self, min_years_ago: int, max_age_days: int) -> list[dict]:
        candidates = []
        for days_back in range(30):
            date = datetime.now(timezone.utc) - timedelta(days=days_back)
            month, day = date.month, date.day
            url = f"https://en.wikipedia.org/api/rest_v1/feed/onthisday/events/{month}/{day}"
            try:
                resp = await self.client.get(url)
                resp.raise_for_status()
                data = resp.json()
                for event in data.get("events", []):
                    year = event.get("year")
                    if year and (datetime.now().year - year) >= min_years_ago:
                        candidates.append({
                            "topic": event.get("text", "").split(".")[0],
                            "year": year,
                            "source": "wikipedia_on_this_day",
                            "date": f"{month:02d}-{day:02d}",
                            "raw_text": event.get("text", ""),
                            "wikipedia_pages": [link.get("title") for link in event.get("pages", [])],
                        })
            except Exception as e:
                print(f"Warning: Failed to fetch {url}: {e}", file=sys.stderr)
        return candidates


class WikidataSource(TopicSource):
    """Fetch historical entities from Wikidata via SPARQL."""

    def __init__(self):
        self.endpoint = "https://query.wikidata.org/sparql"
        self.client = httpx.AsyncClient(timeout=60.0)

    async def fetch_candidates(self, min_years_ago: int, max_age_days: int) -> list[dict]:
        query = f"""
        SELECT ?entity ?entityLabel ?date ?description ?image WHERE {{
          ?entity wdt:P31/wdt:P279* wd:Q1190554.
          ?entity wdt:P585 ?date.
          ?entity schema:description ?description.
          FILTER(LANG(?description) = "en")
          FILTER(?date < "{datetime.now().year - min_years_ago}-01-01T00:00:00Z"^^xsd:dateTime)
          OPTIONAL {{ ?entity wdt:P18 ?image. }}
          SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
        }}
        LIMIT 100
        """
        try:
            resp = await self.client.get(self.endpoint, params={"query": query, "format": "json"})
            resp.raise_for_status()
            data = resp.json()
            candidates = []
            for binding in data.get("results", {}).get("bindings", []):
                candidates.append({
                    "topic": binding.get("entityLabel", {}).get("value", ""),
                    "year": binding.get("date", {}).get("value", "")[:4] if binding.get("date") else "",
                    "source": "wikidata",
                    "description": binding.get("description", {}).get("value", ""),
                    "image_url": binding.get("image", {}).get("value", ""),
                    "entity_id": binding.get("entity", {}).get("value", "").split("/")[-1],
                })
            return candidates
        except Exception as e:
            print(f"Warning: Wikidata query failed: {e}", file=sys.stderr)
            return []


class LibraryOfCongressSource(TopicSource):
    """Fetch topics from Library of Congress free-to-use collections."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=30.0)

    async def fetch_candidates(self, min_years_ago: int, max_age_days: int) -> list[dict]:
        return []


class WikimediaCommonsSource(TopicSource):
    """Fetch high-quality historical images from Wikimedia Commons."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=30.0)

    async def fetch_candidates(self, min_years_ago: int, max_age_days: int) -> list[dict]:
        return []


class TopicScorer:
    """Score topics for audience interest, originality, and asset availability."""

    def __init__(self, gemini_client: genai.Client | None = None):
        self.gemini = gemini_client

    def score_topic(self, topic: dict, existing_topics: set[str]) -> float:
        score = 0.5
        try:
            year = int(topic.get("year", "0"))
            if year > 0:
                years_ago = datetime.now().year - year
                if years_ago > 100:
                    score += 0.15
                elif years_ago > 50:
                    score += 0.1
        except (ValueError, TypeError):
            pass

        if topic.get("image_url") or topic.get("wikipedia_pages"):
            score += 0.15

        desc = topic.get("description") or topic.get("raw_text", "")
        if len(desc) > 200:
            score += 0.1

        topic_hash = self._hash_topic(topic.get("topic", ""))
        if topic_hash in existing_topics:
            score -= 0.5

        if self.gemini:
            try:
                narrative_score = self._assess_narrative_potential(topic)
                score += narrative_score * 0.2
            except Exception:
                pass

        return max(0.0, min(1.0, score))

    def _hash_topic(self, topic: str) -> str:
        normalized = topic.lower().strip()
        for word in ["the", "a", "an", "of", "and", "in", "on", "at", "to", "for"]:
            normalized = normalized.replace(f" {word} ", " ")
        return hashlib.sha256(normalized.encode()).hexdigest()[:16]

    def _assess_narrative_potential(self, topic: dict) -> float:
        """Assess narrative potential using Gemini with dynamic model selection."""
        if not self.gemini:
            return 0.5

        prompt = f"""Rate the documentary potential of this historical topic from 0.0 to 1.0.
Consider: narrative arc, visual potential, audience interest, uniqueness.
Topic: {topic.get('topic', '')}
Year: {topic.get('year', '')}
Description: {topic.get('description') or topic.get('raw_text', '')[:500]}
Return only a number between 0.0 and 1.0."""

        try:
            # Use available flash model
            client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
            flash_models = []
            for model in client.models.list():
                name = model.name.lower()
                if name.startswith("models/"):
                    name = name[7:]
                if "flash" in name and ("3" in name or "2.5" in name or "2.0" in name or "1.5" in name):
                    flash_models.append(name)

            preferred = ["gemini-3.5-flash-lite", "gemini-3.5-flash-preview", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-flash-latest"]
            model_name = "gemini-1.5-flash"
            for m in preferred:
                if m in flash_models:
                    model_name = m
                    break

            resp = self.gemini.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.1, max_output_tokens=10),
            )
            return float(resp.text.strip())
        except Exception:
            return 0.5


async def discover_topics(
    min_years_ago: int,
    max_age_days: int,
    sources: list[str],
    gemini_api_key: str | None,
    existing_topics: set[str],
    user_agent: str = "LONG_VIDEO_AUTOMATION/1.0",
) -> list[dict]:
    source_map = {
        "wikipedia_on_this_day": lambda: WikipediaOnThisDay(user_agent),
        "wikidata": WikidataSource,
        "library_of_congress": LibraryOfCongressSource,
        "wikimedia_commons": WikimediaCommonsSource,
    }

    all_candidates = []
    for source_name in sources:
        if source_name in source_map:
            source = source_map[source_name]()
            candidates = await source.fetch_candidates(min_years_ago, max_age_days)
            all_candidates.extend(candidates)
            print(f"Source {source_name}: {len(candidates)} candidates")

    seen = set()
    unique_candidates = []
    for c in all_candidates:
        h = TopicScorer()._hash_topic(c.get("topic", ""))
        if h not in seen:
            seen.add(h)
            unique_candidates.append(c)

    gemini_client = genai.Client(api_key=gemini_api_key) if gemini_api_key else None
    scorer = TopicScorer(gemini_client)

    scored = []
    for candidate in unique_candidates:
        score = scorer.score_topic(candidate, existing_topics)
        candidate["score"] = score
        candidate["topic_hash"] = scorer._hash_topic(candidate.get("topic", ""))
        scored.append(candidate)

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


def load_state(state_path: str) -> dict:
    path = Path(state_path)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            import portalocker
            portalocker.lock(f, portalocker.LOCK_SH)
            try:
                return json.load(f)
            finally:
                portalocker.unlock(f)
    return {}


def main():
    parser = argparse.ArgumentParser(description="Discover historical topics for documentaries")
    parser.add_argument("--state-path", required=True, help="Path to production queue state file")
    parser.add_argument("--output", required=True, help="Output JSON file for discovered topics")
    parser.add_argument("--force", action="store_true", help="Force discovery even if backlog full")
    parser.add_argument("--min-years-ago", type=int, default=50)
    parser.add_argument("--max-age-days", type=int, default=365)
    parser.add_argument("--sources", nargs="+", default=[
        "wikipedia_on_this_day", "wikidata", "library_of_congress", "wikimedia_commons"
    ])
    parser.add_argument("--top-n", type=int, default=20, help="Number of top topics to output")
    args = parser.parse_args()

    state = load_state(args.state_path)
    existing_topics = set(state.get("topic_registry", []))

    backlog_count = sum(1 for v in state.get("videos", []) if v.get("state") in ["scheduled", "published"])
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    backlog_target = 3
    if config_path.exists():
        import yaml
        with open(config_path) as f:
            cfg = yaml.safe_load(f)
            backlog_target = cfg.get("publishing", {}).get("backlog_target", 3)

    if not args.force and backlog_count >= backlog_target:
        print(f"Backlog full ({backlog_count}/{backlog_target}). Use --force to override.")
        result = {"topics": [], "topics_found": False, "backlog_count": backlog_count}
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        return

    gemini_key = os.environ.get("GEMINI_API_KEY")
    user_agent = os.environ.get("WIKIPEDIA_USER_AGENT", "LONG_VIDEO_AUTOMATION/1.0")
    candidates = asyncio.run(discover_topics(
        min_years_ago=args.min_years_ago,
        max_age_days=args.max_age_days,
        sources=args.sources,
        gemini_api_key=gemini_key,
        existing_topics=existing_topics,
        user_agent=user_agent,
    ))

    top_topics = candidates[:args.top_n]
    result = {
        "topics": top_topics,
        "topics_found": len(top_topics) > 0,
        "backlog_count": backlog_count,
        "total_candidates": len(candidates),
    }

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"Discovered {len(top_topics)} topics (from {len(candidates)} candidates)")
    for t in top_topics[:5]:
        print(f"  {t['topic']} ({t.get('year', '?')}) - score: {t['score']:.3f}")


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

    if research.get("wikipedia_content"):
        parts.append("WIKIPEDIA CONTENT:")
        parts.append(research["wikipedia_content"][:3000])
        parts.append("")

    if research.get("timeline"):
        parts.append("TIMELINE:")
        for event in research["timeline"][:20]:
            parts.append(f"  - {event.get('date', '')}: {event.get('event', '')}")
        parts.append("")

    if research.get("key_facts"):
        parts.append("KEY FACTS:")
        for fact in research["key_facts"][:15]:
            parts.append(f"  - {fact}")
        parts.append("")

    return "\n".join(parts)


def research_topic(video, config, state_manager):
    """Deep research on selected topic for documentary script.
    Uses the same sources as topic discovery but goes deeper on the specific topic.
    """
    video_id = video.video_id
    topic = video.topic
    research = video.research_package or {}

    print(f"Researching topic: {topic}")

    # Get user agent and API key
    user_agent = os.environ.get("WIKIPEDIA_USER_AGENT", "LONG_VIDEO_AUTOMATION/1.0")
    gemini_key = os.environ.get("GEMINI_API_KEY")

    # Build research context from existing data
    research_context = build_research_context(research)

    # If we don't have enough detail, do additional research
    if not research.get("entities") or not research.get("visual_assets"):
        # Do additional deep research
        additional_research = asyncio.run(do_deep_research(topic, user_agent, gemini_key))
        research.update(additional_research)

    # Store enhanced research
    state_manager.update_video(video_id, research_package=research)
    return {"success": True, "updates": {"research_package": research}}


async def do_deep_research(topic: str, user_agent: str, gemini_api_key: str | None) -> dict:
    """Do deep research on a specific topic using multiple sources."""
    from datetime import datetime, timezone

    additional = {
        "entities": [],
        "visual_assets": [],
        "citations": [],
        "deep_research_done": True,
    }

    # Use Wikipedia API to get detailed article
    wiki_wiki = wikipediaapi.Wikipedia(
        language='en',
        extract_format=wikipediaapi.ExtractFormat.WIKI,
        user_agent=user_agent
    )
    page = wiki_wiki.page(topic)
    if page.exists():
        additional["wikipedia_content"] = page.text[:5000]  # First 5000 chars
        additional["wikipedia_sections"] = [s.title for s in page.sections]
        additional["wikipedia_url"] = page.fullurl

    # Use Wikidata for structured data
    if gemini_api_key:
        try:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=gemini_api_key)

            # Get available flash models
            flash_models = []
            for model in client.models.list():
                name = model.name.lower()
                if name.startswith("models/"):
                    name = name[7:]
                if "flash" in name and ("3" in name or "2.5" in name or "2.0" in name or "1.5" in name):
                    flash_models.append(name)

            preferred = ["gemini-3.5-flash-lite", "gemini-3.5-flash-preview", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-flash-latest"]
            model_name = "gemini-1.5-flash"
            for m in preferred:
                if m in flash_models:
                    model_name = m
                    break

            prompt = f"""Provide key historical facts about: {topic}
Include: key dates, people, locations, events, significance.
Format as JSON with fields: entities (list of {{label, description, type}}), timeline (list of {{date, event}}), key_facts (list of strings)."""
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.3, max_output_tokens=2000, response_mime_type="application/json"),
            )
            if resp.text:
                import json
                try:
                    parsed = json.loads(resp.text)
                    additional["entities"] = parsed.get("entities", [])
                    additional["timeline"] = parsed.get("timeline", [])
                    additional["key_facts"] = parsed.get("key_facts", [])
                    additional["citations"].append("Gemini deep research")
                except json.JSONDecodeError:
                    pass
        except Exception as e:
            print(f"Gemini research failed: {e}")

    return additional


if __name__ == "__main__":
    main()
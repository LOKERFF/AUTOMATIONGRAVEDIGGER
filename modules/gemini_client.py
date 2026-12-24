"""AI copy generator supporting Google Gemini (default) and selectable AI models.

Uses the official google-genai SDK (Interactions API) for Gemini models and
official OpenAI-compatible HTTPS endpoints via requests when another provider
is chosen in config.yaml or the Streamlit UI.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import requests

from modules.config_loader import AI_PROVIDER_PRESETS
from modules.logger import get_logger

REQUEST_TIMEOUT_SECONDS = 30
INSTAGRAM_CAPTION_LIMIT = 2200
PINTEREST_TITLE_LIMIT = 100
PINTEREST_DESCRIPTION_LIMIT = 500

# Mapping for users who still pass deprecated Gemini model names in older configs
_DEPRECATED_GEMINI_REDIRECTS = {
    "gemini-2.5-flash": "gemini-helium",
    "gemini-2.5-pro": "gemini-4-neon",
    "gemini-2.0-flash": "gemini-helium",
    "gemini-1.5-flash": "gemini-helium",
    "gemini-1.5-pro": "gemini-4-neon",
}


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Safely parse a JSON object from model output."""
    cleaned = _strip_code_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Fallback: extract first balanced {...} block
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        snippet = cleaned[start : end + 1]
        parsed = json.loads(snippet)
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Model response did not contain a valid JSON object.")


def _normalize_hashtags(raw_tags: Any, hashtag_count: int) -> list[str]:
    tags: list[str] = []
    if isinstance(raw_tags, str):
        items = re.split(r"[\s,]+", raw_tags)
    elif isinstance(raw_tags, list):
        items = [str(item) for item in raw_tags]
    else:
        items = []

    seen: set[str] = set()
    for item in items:
        clean = re.sub(r"[^A-Za-z0-9_\u0900-\u097F]", "", item.strip().lstrip("#"))
        if not clean:
            continue
        lower = clean.lower()
        if lower in seen:
            continue
        seen.add(lower)
        tags.append(f"#{clean}")
        if len(tags) >= hashtag_count:
            break
    return tags


def _truncate_text(text: str, max_chars: int) -> str:
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    if max_chars <= 3:
        return text[:max_chars]
    return text[: max_chars - 3].rstrip() + "..."


def _ensure_link_present(text: str, link: str, max_chars: int) -> str:
    """Guarantee link appears inside text while staying under platform character limits."""
    link = (link or "").strip()
    text = (text or "").strip()
    if not link:
        return _truncate_text(text, max_chars)
    if link in text:
        return _truncate_text(text, max_chars)

    suffix = f"\n\nLink: {link}"
    available = max_chars - len(suffix)
    if available <= 0:
        return _truncate_text(link, max_chars)
    return _truncate_text(text, available) + suffix


def build_fallback_copy(
    *,
    mode: str,
    topic: str = "",
    campaign_name: str = "",
    link: str = "",
    language: str = "English",
    hashtag_count: int = 7,
) -> dict[str, Any]:
    """Deterministic safe fallback copy when the AI API fails or returns bad JSON."""
    subject = (topic or campaign_name or "Featured Update").strip()
    link = (link or "").strip()

    if language == "Hindi":
        title = f"{subject}"
        if mode == "promotion":
            caption = f"खास ऑफ़र: {subject}! अभी देखें और इसका लाभ उठाएँ।"
            description = f"{subject} के बारे में पूरी जानकारी और ऑफ़र यहाँ देखें।"
        elif mode == "pinterest_pin":
            caption = f"{subject} — प्रेरणा और उपयोगी जानकारी के लिए इसे सेव करें।"
            description = f"{subject} के बारे में अधिक जानने के लिए पिन पर क्लिक करें।"
        else:
            caption = f"{subject} से जुड़ा आज का खास पोस्ट! पसंद आए तो लाइक और शेयर करें।"
            description = f"{subject} पर हमारी नई तस्वीर देखें।"
    elif language == "Hinglish":
        title = f"{subject}"
        if mode == "promotion":
            caption = f"Check out {subject}! Yeh best deal miss mat karna — abhi try karo!"
            description = f"{subject} ke baare mein poori detail aur offer link yahan dekhein."
        elif mode == "pinterest_pin":
            caption = f"{subject} — save karo baad ke liye aur friends ke saath share karo!"
            description = f"{subject} ki poori jankari ke liye is pin par click karein."
        else:
            caption = f"{subject} par aaj ka special post! Kaisa laga comment mein zaroor batana."
            description = f"{subject} se judi fresh update dekhein."
    else:
        title = f"{subject}"
        if mode == "promotion":
            caption = f"Discover {subject}! Don't miss out — check out the details today."
            description = f"Explore {subject} and learn more through the link below."
        elif mode == "pinterest_pin":
            caption = f"{subject} — save this pin for inspiration and quick access later."
            description = f"Check out {subject} and click through for full details."
        else:
            caption = f"Sharing something fresh about {subject}. What do you think?"
            description = f"A closer look at {subject}."

    default_tags = [
        "#Trending",
        "#MustSee",
        "#DailyUpdate",
        "#Explore",
        "#InstaDaily",
        "#ViralPost",
        "#Featured",
        "#NewPost",
        "#Creator",
        "#Discover",
    ]
    topic_words = [w for w in re.split(r"[^A-Za-z0-9\u0900-\u097F]+", subject) if len(w) >= 3]
    combined_tags = [f"#{w}" for w in topic_words[:3]] + default_tags
    hashtags = _normalize_hashtags(combined_tags, max(5, min(10, hashtag_count)))

    caption = _ensure_link_present(caption, link, INSTAGRAM_CAPTION_LIMIT) if mode == "promotion" else _truncate_text(caption, INSTAGRAM_CAPTION_LIMIT)
    description = _ensure_link_present(description, link, PINTEREST_DESCRIPTION_LIMIT)
    title = _truncate_text(title, PINTEREST_TITLE_LIMIT)

    return {
        "title": title,
        "caption": caption,
        "description": description,
        "hashtags": hashtags,
        "source": "fallback",
    }


def _build_prompt(
    *,
    mode: str,
    topic: str,
    campaign_name: str,
    link: str,
    language: str,
    hashtag_count: int,
) -> str:
    subject = topic.strip() or campaign_name.strip() or "Featured visual post"
    mode_instructions = {
        "promotion": (
            "Write a catchy promotional social media caption that encourages clicks. "
            "IMPORTANT: The exact link MUST appear inside the caption text because "
            "Instagram captions are not clickable. Include the link in description too."
        ),
        "image_post": (
            "Write an engaging social media title, caption, and relevant hashtags "
            "for an Instagram and Facebook Page image post."
        ),
        "pinterest_pin": (
            "Write a search-friendly Pinterest pin title (STRICT max 100 characters) "
            "and pin description (STRICT max 500 characters). If a link is provided, "
            "include it inside the description."
        ),
    }

    language_rule = {
        "English": "Write all text in natural, simple English.",
        "Hindi": "Write all text in clear Hindi (Devanagari script). Hashtags may be English or Hindi.",
        "Hinglish": "Write all text in natural Hinglish (Hindi written in Roman/English letters).",
    }.get(language, "Write all text in natural, simple English.")

    link_line = f"Link to include: {link}" if link else "Link: none provided"
    campaign_line = f"Campaign name: {campaign_name}" if campaign_name else "Campaign name: none"

    return (
        "You are a helpful social media copywriter. Follow all rules strictly.\n"
        f"Mode: {mode}\n"
        f"Topic / keyword: {subject}\n"
        f"{campaign_line}\n"
        f"{link_line}\n"
        f"Language rule: {language_rule}\n"
        f"Task: {mode_instructions.get(mode, mode_instructions['image_post'])}\n"
        f"Hashtag count: produce exactly {hashtag_count} short relevant hashtags (each starting with #).\n"
        "Character limits:\n"
        "- title: maximum 100 characters\n"
        "- description: maximum 500 characters\n"
        "- caption: maximum 2000 characters (leaving room for hashtags)\n\n"
        "Return ONLY strict valid JSON with NO markdown fences, NO extra notes, matching this exact shape:\n"
        '{"title": "...", "caption": "...", "description": "...", "hashtags": ["#tag1", "#tag2"]}'
    )


def _call_gemini_api(prompt: str, model_name: str, timeout: int) -> str:
    """Call Google Gemini via the official google-genai SDK Interactions API."""
    logger = get_logger()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY environment variable / GitHub Secret.")

    resolved_model = _DEPRECATED_GEMINI_REDIRECTS.get(model_name, model_name)
    if resolved_model != model_name:
        logger.warning(
            "Model '%s' is deprecated; automatically using '%s' instead.",
            model_name,
            resolved_model,
        )

    from google import genai

    client = genai.Client(
        api_key=api_key,
        http_options={"timeout": timeout * 1000},
    )
    interaction = client.interactions.create(
        model=resolved_model,
        input=prompt,
    )
    output_text = getattr(interaction, "output_text", None)
    if not output_text or not str(output_text).strip():
        raise ValueError("Gemini API returned an empty response.")
    return str(output_text)


def _call_openai_compatible_api(
    prompt: str,
    provider: str,
    model_name: str,
    custom_base_url: str,
    temperature: float,
    timeout: int,
) -> str:
    """Call OpenAI / Groq / OpenRouter / custom OpenAI-compatible chat completions API."""
    preset = AI_PROVIDER_PRESETS.get(provider, {})
    env_key = preset.get("env_key", "CUSTOM_AI_API_KEY")
    api_key = os.getenv(env_key, "").strip()
    if not api_key:
        raise RuntimeError(f"Missing {env_key} environment variable / GitHub Secret.")

    endpoint = (custom_base_url or preset.get("base_url") or "").strip()
    if not endpoint:
        raise RuntimeError(
            f"Missing base URL for AI provider '{provider}'. Set ai.custom_base_url in config.yaml."
        )

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model_name,
        "temperature": temperature,
        "messages": [
            {
                "role": "system",
                "content": "You return only strict JSON objects with no markdown formatting.",
            },
            {"role": "user", "content": prompt},
        ],
    }

    response = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
    if response.status_code != 200:
        raise RuntimeError(
            f"AI provider '{provider}' returned HTTP {response.status_code}: {response.text[:200]}"
        )
    data = response.json()
    choices = data.get("choices") or []
    if not choices:
        raise ValueError(f"AI provider '{provider}' returned no choices.")
    content = choices[0].get("message", {}).get("content", "")
    if not content or not str(content).strip():
        raise ValueError(f"AI provider '{provider}' returned empty message content.")
    return str(content)


def generate_post_copy(
    *,
    mode: str,
    topic: str = "",
    campaign_name: str = "",
    link: str = "",
    language: str = "English",
    hashtag_count: int = 7,
    ai_provider: str = "gemini",
    ai_model: str = "gemini-helium",
    custom_base_url: str = "",
    temperature: float = 0.7,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Generate structured title, caption, description, and hashtags.

    Retries once if JSON parsing or the API call fails, then falls back cleanly
    to a template built from the topic and link.
    """
    logger = get_logger()
    provider = (ai_provider or "gemini").strip().lower()
    if provider not in AI_PROVIDER_PRESETS:
        provider = "gemini"

    model_name = (ai_model or AI_PROVIDER_PRESETS[provider]["models"][0]).strip()
    hashtag_count = max(1, min(30, int(hashtag_count)))
    if mode == "image_post":
        hashtag_count = max(5, min(10, hashtag_count))

    prompt = _build_prompt(
        mode=mode,
        topic=topic,
        campaign_name=campaign_name,
        link=link,
        language=language,
        hashtag_count=hashtag_count,
    )

    last_error: Exception | None = None
    for attempt in range(1, 3):
        try:
            logger.info(
                "Generating AI copy (provider=%s, model=%s, attempt=%d/2)...",
                provider,
                model_name,
                attempt,
            )
            if provider == "gemini":
                raw_output = _call_gemini_api(prompt, model_name=model_name, timeout=timeout)
            else:
                raw_output = _call_openai_compatible_api(
                    prompt,
                    provider=provider,
                    model_name=model_name,
                    custom_base_url=custom_base_url,
                    temperature=temperature,
                    timeout=timeout,
                )

            parsed = _extract_json_object(raw_output)
            title = _truncate_text(str(parsed.get("title") or topic or campaign_name or "New Post"), PINTEREST_TITLE_LIMIT)
            caption = str(parsed.get("caption") or "").strip()
            description = str(parsed.get("description") or caption).strip()
            hashtags = _normalize_hashtags(parsed.get("hashtags", []), hashtag_count)

            if not caption:
                raise ValueError("JSON output contained an empty 'caption' field.")

            if mode == "promotion":
                caption = _ensure_link_present(caption, link, INSTAGRAM_CAPTION_LIMIT)
                description = _ensure_link_present(description, link, PINTEREST_DESCRIPTION_LIMIT)
            elif mode == "pinterest_pin":
                description = _ensure_link_present(description, link, PINTEREST_DESCRIPTION_LIMIT)
                caption = _truncate_text(caption, INSTAGRAM_CAPTION_LIMIT)
            else:
                caption = _truncate_text(caption, INSTAGRAM_CAPTION_LIMIT)
                description = _truncate_text(description, PINTEREST_DESCRIPTION_LIMIT)

            logger.info("AI copy generated successfully with %s/%s.", provider, model_name)
            return {
                "title": title,
                "caption": caption,
                "description": description,
                "hashtags": hashtags,
                "source": f"{provider}:{model_name}",
            }
        except Exception as exc:
            last_error = exc
            logger.warning("AI copy attempt %d failed: %s", attempt, exc)

    logger.warning(
        "Using fallback caption template because AI generation failed: %s",
        last_error,
    )
    return build_fallback_copy(
        mode=mode,
        topic=topic,
        campaign_name=campaign_name,
        link=link,
        language=language,
        hashtag_count=hashtag_count,
    )


def format_caption_with_hashtags(caption: str, hashtags: list[str], max_chars: int = INSTAGRAM_CAPTION_LIMIT) -> str:
    """Append hashtags to caption cleanly without exceeding max_chars."""
    base = (caption or "").strip()
    clean_tags = [t.strip() for t in (hashtags or []) if t and t.strip()]
    if not clean_tags:
        return _truncate_text(base, max_chars)

    tag_line = " ".join(clean_tags)
    if tag_line in base:
        return _truncate_text(base, max_chars)

    # Avoid duplicating tags that already appear in base caption
    missing_tags = [t for t in clean_tags if t.lower() not in base.lower()]
    if not missing_tags:
        return _truncate_text(base, max_chars)

    suffix = "\n\n" + " ".join(missing_tags)
    if len(base) + len(suffix) <= max_chars:
        return base + suffix

    available = max_chars - len(suffix)
    if available <= 20:
        return _truncate_text(base, max_chars)
    return _truncate_text(base, available) + suffix

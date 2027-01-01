"""
Horizon Archive - Script Generator & Multi-Language Adaptation Module
Uses Gemini 3 Flash Preview / Flash Lite + 70B Cloudflare fallback with strict JSON mode,
batched Deep-Dive localization, non-English verification, viral curiosity-gap titles,
and engaging native pinned comments.
"""

import json
import os
import re
import time
import hashlib
import random
import threading
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional

from engine.config import GEMINI_API_KEY, BRAND_NAME, CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN
from engine.db import db

BANNED_WORDS = [
    "delve into", "in a world where", "unravel", "tapestry", "testament",
    "welcome to", "don't forget to like", "smash that subscribe button",
    "like and subscribe", "subscribe for more", "comment below", "pinned comment",
    "let's dive in", "fascinating journey", "hit the bell"
]

SERIES_BADGE_TEMPLATES = {
    "en": "Part {part}/{total}",
    "es": "Parte {part}/{total}",
    "de": "Teil {part}/{total}",
    "fr": "Partie {part}/{total}",
    "pt": "Parte {part}/{total}",
    "ja": "第{part}/{total}話",
    "ko": "파트 {part}/{total}",
}


def format_series_badge(lang: str, part: int, total: int = 5) -> str:
    tpl = SERIES_BADGE_TEMPLATES.get((lang or "en").lower(), "Part {part}/{total}")
    return tpl.format(part=part, total=total)

TITLE_STYLES = [
    "Surprising Number / Scale Shock",
    "Direct Curiosity Question",
    "What If... Comparison",
    "Little-Known Scientific Fact",
]

# 4 Breakout Hook Styles rotated automatically for low-view channels & viral testing
BREAKOUT_HOOK_STYLES = [
    "CURIOSITY GAP: Open in the first 2 seconds with an impossible mystery hidden inside a familiar place (e.g., inside the Moon, Sun, Earth's core, or an empty void).",
    "BOLD VERIFIED FACT: Open in the first 2 seconds with an extreme, jaw-dropping real number or speed contrast (e.g., '2 million MPH', '100,000 years vanished in 10', '40,000-degree fire wall').",
    "STORY CLIFFHANGER: Open in the first 2 seconds with a sudden, eerie cosmic event that broke expectations ('Everyone thought this dead star was harmless — until it started racing across space').",
    "SERIES MYSTERY CASE (Part X/5): Open in the first 2 seconds as an urgent unsolved dossier entry tying concrete scale proof to the continuing 5-part mystery.",
]

WINNING_TOPIC_PATTERNS = (
    "PROVEN WINNING ANGLES (from our top 1,000-6,400+ view videos): "
    "(1) Extreme speed/scale numbers ('100,000 years vanished in 10', '2 million MPH rogue planet', '3 billion tons inside the Moon'), "
    "(2) Hidden anomalies inside familiar bodies (Moon, Sun, Earth's core, solar system edge), "
    "(3) Cosmic voids or missing matter ('where 10,000 galaxies vanished', '500-light-year void'), "
    "(4) High-contrast physical impossibilities ('40,000-degree wall of fire', 'star made of diamond', 'ice boiling in space')."
)


NO_HUMAN_PROMPT_CLAUSE = (
    "strictly no humans, no people, no faces, no portraits, no women, no men, "
    "purely inanimate environment, architecture, artifacts, or cosmic scenery"
)


def _strip_urls(text: str) -> str:
    """Removes any http/https/www URLs cleanly without mangling spacing."""
    cleaned = re.sub(r"(?:https?://|www\.)\S+", "", text or "", flags=re.IGNORECASE)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def _sanitize_title(title: str, max_chars: int = 70) -> str:
    """Strips URLs and enforces clean <=70-character curiosity-gap titles."""
    clean = _strip_urls(title).strip(" -–—|:")
    if len(clean) <= max_chars:
        return clean
    truncated = clean[:max_chars].rsplit(" ", 1)[0].strip()
    return truncated if len(truncated) >= 24 else clean[:max_chars].strip()


def _sanitize_fb_reel_caption(caption: str) -> str:
    """Enforces clean 2-line engaging hook with strictly ZERO URLs and strips accidental Line 1:/Line 2: labels."""
    no_urls = _strip_urls(caption)
    label_pat = re.compile(
        r"^(?:line|linha|ligne|zeile|l[ií]nea|hook)\s*\d*\s*[:\-–—]\s*",
        flags=re.IGNORECASE,
    )
    lines = [label_pat.sub("", ln.strip()).strip() for ln in no_urls.splitlines() if ln.strip()]
    lines = [ln for ln in lines if ln]
    if len(lines) >= 2:
        return "\n".join(lines[:2])
    if len(lines) == 1:
        # Split into 2 balanced sentences if single paragraph
        parts = [p.strip() for p in re.split(r"(?<=[.!?。！？])\s+", lines[0]) if p.strip()]
        if len(parts) >= 2:
            return f"{parts[0]}\n{parts[1]}"
        return lines[0]
    return ""


def _coerce_dict(val: Any) -> Dict[str, Any]:
    """Safely coerces dict or single-item dict-list from LLM JSON into a dict."""
    if isinstance(val, dict):
        return val
    if isinstance(val, list) and val and isinstance(val[0], dict):
        return val[0]
    return {}


def _flatten_sequence(items: Any, depth: int = 0) -> List[Any]:
    """Flattens accidentally nested JSON arrays returned by LLMs (e.g. [[{...}]])."""
    if not isinstance(items, (list, tuple)) or depth > 3:
        return [items] if items is not None else []
    flat: List[Any] = []
    for item in items:
        if isinstance(item, (list, tuple)):
            flat.extend(_flatten_sequence(item, depth + 1))
        else:
            flat.append(item)
    return flat


def _normalize_scenes(
    raw_scenes: Any, start_num: int = 1, default_chapter: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Normalizes LLM `scenes` payloads into clean, uniform Dict[str, Any] entries."""
    if isinstance(raw_scenes, dict):
        if any(k in raw_scenes for k in ("narration", "text", "voiceover")):
            candidates = [raw_scenes]
        else:
            candidates = list(raw_scenes.values())
    elif isinstance(raw_scenes, (list, tuple)):
        candidates = _flatten_sequence(raw_scenes)
    else:
        return []

    allowed_sfx = {"ocean", "space", "wind", "rain"}
    clean: List[Dict[str, Any]] = []
    for item in candidates:
        if isinstance(item, str):
            text = item.strip()
            if len(text) < 10:
                continue
            item = {"narration": text}
        elif not isinstance(item, dict):
            continue

        narr = str(item.get("narration") or item.get("text") or item.get("voiceover") or "").strip()
        if not narr:
            continue

        sfx = str(item.get("sfx_theme") or "space").strip().lower()
        if sfx not in allowed_sfx:
            sfx = "space"

        scene_obj: Dict[str, Any] = {
            "scene_number": start_num + len(clean),
            "narration": narr,
            "visual_keywords": str(item.get("visual_keywords") or "deep space nebula").strip(),
            "flux_prompt": str(
                item.get("flux_prompt")
                or "authentic 35mm observatory photograph, dramatic contrast, borderless frame, zero text, zero logos, no humans"
            ).strip(),
            "sfx_theme": sfx,
        }
        chapter = item.get("chapter_title") or default_chapter
        if chapter:
            scene_obj["chapter_title"] = str(chapter).strip()
        clean.append(scene_obj)
    return clean


def _expand_scenes_if_needed(scenes: List[Dict[str, Any]], min_count: int) -> List[Dict[str, Any]]:
    """Splits long multi-sentence scenes cleanly so valid 4-5 scene LLM outputs reach rapid-cut scene counts."""
    expanded = [dict(s) for s in scenes]
    while len(expanded) < min_count:
        best_idx = -1
        best_parts: List[str] = []
        best_len = 0
        for idx, sc in enumerate(expanded):
            narr = str(sc.get("narration") or "").strip()
            parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", narr) if p.strip()]
            if len(parts) < 2:
                words = narr.split()
                if len(words) >= 14:
                    mid = len(words) // 2
                    parts = [" ".join(words[:mid]), " ".join(words[mid:])]
            if len(parts) >= 2 and len(narr) > best_len:
                best_len = len(narr)
                best_idx = idx
                best_parts = parts
        if best_idx == -1:
            break
        orig = expanded[best_idx]
        split_at = max(1, len(best_parts) // 2)
        first_s = dict(orig, narration=" ".join(best_parts[:split_at]))
        second_s = dict(orig, narration=" ".join(best_parts[split_at:]))
        expanded = expanded[:best_idx] + [first_s, second_s] + expanded[best_idx + 1:]

    for i, sc in enumerate(expanded, start=1):
        sc["scene_number"] = i
    return expanded


def clean_and_parse_json(text: Any) -> Dict[str, Any]:
    """Robustly cleans and repairs LLM JSON output using json_repair, always returning a dict."""
    if isinstance(text, dict):
        return text
    if isinstance(text, list):
        if text and all(isinstance(x, dict) and ("narration" in x or "scene_number" in x) for x in text):
            return {"scenes": text}
        if len(text) == 1 and isinstance(text[0], dict):
            return text[0]
        return {}
    if not isinstance(text, str):
        text = str(text)

    try:
        import json_repair
        parsed = json_repair.loads(text)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            if parsed and all(isinstance(x, dict) and ("narration" in x or "scene_number" in x) for x in parsed):
                return {"scenes": parsed}
            if len(parsed) == 1 and isinstance(parsed[0], dict):
                return parsed[0]
    except Exception:
        pass

    clean = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.MULTILINE)
    clean = re.sub(r"```\s*$", "", clean.strip(), flags=re.MULTILINE)
    start = clean.find("{")
    end = clean.rfind("}")
    if start != -1 and end != -1:
        clean = clean[start:end + 1]
    clean = re.sub(r",\s*([\]}])", r"\1", clean)

    try:
        res = json.loads(clean, strict=False)
        return res if isinstance(res, dict) else {}
    except Exception:
        try:
            def repl_newlines(match):
                return match.group(0).replace("\n", "\\n").replace("\r", "\\r")
            repaired = re.sub(r'"(?:[^"\\]|\\.)*"', repl_newlines, clean)
            res = json.loads(repaired, strict=False)
            return res if isinstance(res, dict) else {}
        except Exception:
            return {}


def _validate_localized_text(text: str, lang: str, english_ref: str = "") -> bool:
    """Ensures translated text actually uses target script/language and didn't silently stay English."""
    if not text or len(text.strip()) < 10:
        return False
    lang_lower = (lang or "en").lower()
    if lang_lower == "ja":
        return bool(re.search(r"[\u3040-\u30ff\u4e00-\u9faf]", text))
    if lang_lower == "ko":
        return bool(re.search(r"[\uac00-\ud7af]", text))
    if lang_lower in ["es", "de", "fr", "pt"] and english_ref:
        # Must not share >70% identical lowered words with English reference
        en_words = set(re.findall(r"[a-z]{4,}", english_ref.lower()))
        tr_words = set(re.findall(r"[a-z]{4,}", text.lower()))
        if en_words and len(en_words & tr_words) / max(1, len(en_words)) > 0.70:
            return False
    return True


def _validate_localized_hashtags(hashtags: Any, lang: str, en_hashtags: Any = None) -> bool:
    """Ensures hashtags are genuinely localized in the target language (not left in English)."""
    if not isinstance(hashtags, list) or len(hashtags) < 3:
        return False
    lang_lower = (lang or "en").lower()
    if lang_lower == "en":
        return True
    cleaned = [str(h).strip() for h in hashtags if str(h).strip() and str(h).strip().lower() not in ("#shorts", "#horizonarchive")]
    if len(cleaned) < 2:
        return False
    joined = " ".join(cleaned)
    if lang_lower == "ja":
        return sum(1 for h in cleaned if re.search(r"[\u3040-\u30ff\u4e00-\u9faf]", h)) >= 2
    if lang_lower == "ko":
        return sum(1 for h in cleaned if re.search(r"[\uac00-\ud7af]", h)) >= 2
    if lang_lower in ("es", "de", "fr", "pt") and isinstance(en_hashtags, list) and en_hashtags:
        en_set = {str(x).strip().lower().lstrip("#") for x in en_hashtags if str(x).strip()}
        same_count = sum(1 for h in cleaned if h.lower().lstrip("#") in en_set)
        if same_count > len(cleaned) // 2:
            return False
    return bool(joined)


class ScriptGenerator:
    def __init__(self):
        self.api_key = GEMINI_API_KEY
        # Live-verified active Flash / Lite models prioritized by reliability & latency
        self.candidate_models = [
            "gemini-3.1-flash-lite-preview",
            "gemini-flash-lite-latest",
            "gemini-3-flash-preview",
            "gemini-flash-latest",
        ]
        self._rr_lock = threading.Lock()
        self._rr_index = 0
        self.groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
        self.cf_account = CLOUDFLARE_ACCOUNT_ID
        self.cf_token = CLOUDFLARE_API_TOKEN

    def _next_round_robin_models(self) -> List[str]:
        """Returns candidate models rotated via thread-safe round-robin index."""
        models = list(self.candidate_models)
        if not models:
            return []
        with self._rr_lock:
            start = self._rr_index % len(models)
            self._rr_index = (start + 1) % len(models)
        return models[start:] + models[:start]

    def _call_gemini(self, prompt: str, max_tokens: int = 4096) -> Dict[str, Any]:
        """Calls Gemini API with thread-safe round-robin failover (2s switch on 503/429) and 70B Cloudflare emergency backup."""
        headers = {"Content-Type": "application/json"}
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.72,
                "maxOutputTokens": max_tokens,
                "responseMimeType": "application/json"
            }
        }

        if self.api_key:
            for pass_num in range(2):
                ordered_models = self._next_round_robin_models()
                for model in ordered_models:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
                    try:
                        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
                        with urllib.request.urlopen(req, timeout=60) as resp:
                            data = json.loads(resp.read().decode("utf-8"))
                            text = data["candidates"][0]["content"]["parts"][0]["text"]
                            parsed = clean_and_parse_json(text)
                            if parsed and isinstance(parsed, dict):
                                if "$schema" in parsed or ("properties" in parsed and "scenes" not in parsed):
                                    print(f"[WARN] Gemini model {model} returned JSON Schema metadata instead of data. Switching...")
                                    continue
                                return parsed
                            print(f"[WARN] Gemini model {model} returned empty/unparseable JSON. Switching...")
                    except urllib.error.HTTPError as he:
                        if he.code in (429, 503):
                            print(f"[WARN] Gemini model {model} HTTP {he.code} -> switching to next model in 2s...")
                            time.sleep(2)
                        else:
                            print(f"[WARN] Gemini model {model} HTTP {he.code} -> switching to next model...")
                    except Exception as e:
                        print(f"[WARN] Gemini model {model} failed ({e}). Switching to next model...")

                if pass_num == 0:
                    if self.groq_api_key:
                        print("[+] Gemini pass 1 busy — trying Groq 120B/27B backup...")
                        try:
                            return self._call_groq_llm(prompt, max_tokens=max_tokens)
                        except Exception as gq_err:
                            print(f"[WARN] Groq backup unavailable ({gq_err}). Trying Cloudflare...")
                    print("[+] Trying Cloudflare Workers AI 70B backup...")
                    try:
                        return self._call_cloudflare_llm(prompt, max_tokens=max_tokens)
                    except Exception as cf_err:
                        print(f"[WARN] Cloudflare backup unavailable ({cf_err}). Cooling down 6s for Gemini pass 2...")
                        time.sleep(6)

        if self.groq_api_key:
            try:
                print("[+] Engaging final Groq backup...")
                return self._call_groq_llm(prompt, max_tokens=max_tokens)
            except Exception as gq_err2:
                print(f"[WARN] Final Groq backup unavailable ({gq_err2}).")

        print("[+] Engaging final Cloudflare Workers AI 70B fallback...")
        return self._call_cloudflare_llm(prompt, max_tokens=max_tokens)

    def _call_groq_llm(self, prompt: str, max_tokens: int = 4096) -> Dict[str, Any]:
        """Groq high-speed JSON backup using live-verified open-weights models."""
        if not self.groq_api_key:
            raise RuntimeError("GROQ_API_KEY missing")
        groq_models = [
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-20b",
        ]
        last_err = None
        for gm in groq_models:
            try:
                body = json.dumps({
                    "model": gm,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are a master documentary producer for Horizon Archive. Output ONLY valid JSON matching the exact schema requested with no markdown or commentary.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "response_format": {"type": "json_object"},
                    "max_tokens": max_tokens,
                    "temperature": 0.68,
                }).encode("utf-8")
                req = urllib.request.Request(
                    "https://api.groq.com/openai/v1/chat/completions",
                    data=body,
                    headers={
                        "Authorization": f"Bearer {self.groq_api_key}",
                        "Content-Type": "application/json",
                        "User-Agent": "HorizonArchive/1.0",
                    },
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    text = data["choices"][0]["message"]["content"]
                    parsed = clean_and_parse_json(text)
                    if isinstance(parsed, dict) and parsed:
                        return parsed
            except urllib.error.HTTPError as he:
                last_err = he
                print(f"[WARN] Groq model {gm} HTTP {he.code} -> switching...")
                if he.code == 429:
                    time.sleep(2)
            except Exception as e:
                last_err = e
                print(f"[WARN] Groq model {gm} failed: {e}")
        raise RuntimeError(f"Groq fallback failed: {last_err}")

    def _call_cloudflare_llm(self, prompt: str, max_tokens: int = 4096) -> Dict[str, Any]:
        """Cloudflare Workers AI 70B high-quality fallback."""
        cf_models = [
            "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
            "@cf/meta/llama-3.1-70b-instruct",
            "@cf/meta/llama-3.1-8b-instruct",
        ]
        last_err = None
        for m in cf_models:
            try:
                url = f"https://api.cloudflare.com/client/v4/accounts/{self.cf_account}/ai/run/{m}"
                body = json.dumps({
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are a master documentary producer for Horizon Archive. Output ONLY valid JSON matching the exact schema requested with no markdown formatting or commentary."
                        },
                        {"role": "user", "content": prompt}
                    ],
                    "max_tokens": max_tokens,
                    "temperature": 0.65
                }).encode("utf-8")
                req = urllib.request.Request(url, data=body, headers={
                    "Authorization": f"Bearer {self.cf_token}",
                    "Content-Type": "application/json"
                })
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    res_obj = data.get("result", {})
                    if "choices" in res_obj and res_obj["choices"]:
                        text = res_obj["choices"][0].get("message", {}).get("content", "")
                    else:
                        text = res_obj.get("response", "")
                    parsed = clean_and_parse_json(text)
                    if isinstance(parsed, dict) and parsed:
                        return parsed
            except urllib.error.HTTPError as he:
                last_err = he
                err_txt = ""
                try:
                    err_txt = he.read().decode("utf-8", errors="ignore")
                except Exception:
                    pass
                print(f"[WARN] Cloudflare model {m} HTTP {he.code}: {err_txt[:120] or he.reason}")
                if he.code == 429 and ("4006" in err_txt or "10,000 neurons" in err_txt.lower()):
                    break
                if he.code == 429:
                    time.sleep(2)
            except Exception as e:
                last_err = e
                print(f"[WARN] Cloudflare model {m} failed: {e}")

        raise RuntimeError(f"All LLM providers failed: {last_err}")

    def generate_shorts_script(
        self,
        custom_topic: Optional[str] = None,
        _retry: int = 0,
        series_info: Optional[Dict[str, Any]] = None,
        linked_long_video: Optional[Dict[str, Any]] = None,
        lang: str = "en",
    ) -> Dict[str, Any]:
        """
        Generates a 9:16 Shorts script (42-56 seconds sweet spot, 98-120 words) across 10-12 rapid visual scenes
        with a 5-part numbered mini-series structure, myth-busting 1.5s scroll-stopping hook,
        on-screen visual proof telemetry (motion_type/visual_stat), 2s cliffhanger CTA,
        and dynamic topic-specific hashtags.
        """
        used_topics = db.get_used_topics()
        forbidden_list = [f"- {t.get('core_subject')} ({t.get('title')})" for t in used_topics[-120:]]
        forbidden_str = "\n".join(forbidden_list) if forbidden_list else "None yet."

        settings = db.get_dashboard_settings()
        last_style = settings.get("last_title_style", "")
        idx = (TITLE_STYLES.index(last_style) + 1) % len(TITLE_STYLES) if last_style in TITLE_STYLES else 0
        chosen_style = TITLE_STYLES[idx]
        last_hook = settings.get("last_hook_style_idx", -1)
        hook_idx = (int(last_hook) + 1) % len(BREAKOUT_HOOK_STYLES) if isinstance(last_hook, int) else 0
        chosen_hook = BREAKOUT_HOOK_STYLES[hook_idx]

        s_info = series_info or db.get_next_series_info(lang)
        part_num = int(s_info.get("part", 1))
        total_parts = int(s_info.get("total_parts", 5))
        part_label = format_series_badge("en", part_num, total_parts)

        if linked_long_video and linked_long_video.get("core_subject"):
            teaser_directive = (
                f"DAILY LONG-VIDEO TEASER MODE (Short #3): This Short MUST act as an unsolved cliffhanger teaser "
                f"for today's full documentary '{linked_long_video.get('title')}' "
                f"(Subject: '{linked_long_video.get('core_subject')}'). Pose the eerie central paradox and end cleanly "
                f"on an unresolved question pointing viewers to watch the full breakdown — DO NOT invent a different unrelated topic!"
            )
        else:
            next_p = part_num + 1 if part_num < total_parts else 1
            teaser_directive = (
                f"5-PART MINI-SERIES EPISODE ({part_label}): Build a gripping episode belonging to a numbered 5-part mini-series. "
                f"Include '{part_label}' or 'Case #{part_num:02d}' naturally in the title. End the last scene with a 2-second "
                f"curiosity cliffhanger teasing Part {next_p}/{total_parts} (NEVER say generic 'like and subscribe', 'follow for more', or mention comments!)."
            )

        prompt = f"""
You are the viral documentary showrunner for "{BRAND_NAME}".

NICHE: Mind-blowing, verified scientific mysteries in Deep Space, Deep Ocean Trenches, Extreme Earth Geology, or Ancient Megastructures.
{WINNING_TOPIC_PATTERNS}
{teaser_directive}

VIRAL SHORTS RETENTION RULES:
1. STRICT NO-HUMAN INANIMATE VISUALS: ZERO humans, ZERO women, men, children, faces, portraits, hands, or animals, ZERO instruments. ONLY galaxies, stars, black holes, ocean depths, volcanoes, glaciers, desert monoliths, ancient stone ruins, museum artifacts, antique clockwork gears.
2. WORD COUNT, NARRATIVE ARC & FAST SCENE CUTS: Total narration across all scenes MUST be strictly 98 to 120 words (~42-54 seconds spoken — the viral retention sweet spot). Split into 10 to 12 ultra-fast-paced scenes (~9-10 words each, every 3-4 seconds the visual changes!) following a continuous cause-and-effect puzzle ("Common myth or question -> surprising twist -> visual scale/data proof -> jaw-dropping payoff").
3. COLD-OPEN 3-SECOND BREAKOUT HOOK ({chosen_hook}): Scene 1 MUST hit IMMEDIATELY in the first 1.5 to 3 seconds using this exact assigned hook style. STRICTLY BAN generic intros like "Welcome back", "Today we will talk about", "In this video", "Have you ever wondered".
4. ON-SCREEN VISUAL PROOF (HUD TELEMETRY & DOMAIN BALANCE): On 3 to 5 key scenes, include `motion_type` ("counter", "orbital", "scale_bar", or "timeline"), a short universal `visual_stat` (numbers/units like "40B SUNS", "200 km/s", "96% -> 0%", "+12h 31m"), and a 1-3 word `callout_label`. Even on solar/space topics, use `motion_type: "orbital"` on AT MOST 1-2 scenes (never back-to-back, and NEVER on ocean, ruins, or non-orbital scenes) — balance the rest with diverse `cinematic` B-roll, `counter`, `scale_bar`, and `timeline`.
5. STRONG 3-5s CLOSING CTA & COMMENT TRIGGER: End the final scene (last 3-5 seconds) with a sharp, curiosity-driven comment question + next-episode cliffhanger for Part {min(part_num + 1, total_parts)} (e.g. "Would Earth survive this? Comment your guess below — and follow for Part {min(part_num + 1, total_parts)}!") so viewers stay to the end, comment, and follow.
6. HIGH-CTR VIRAL TITLE & COMPLEMENTARY HOOK (Angle: {chosen_style}, STRICTLY under 60 chars, ZERO URLs):
   - Use ONLY the assigned angle ({chosen_style}) and NEVER repeat the same opening verb, adjective, or dramatic phrasing from recent titles. Include the series tag ({part_label}) for non-teaser shorts.
   - Also output `hook_text`: strictly 2 to 4 punchy curiosity words complementary to the title (NEVER copy the title verbatim) for the opening 3.0s overlay.
7. DYNAMIC TOPIC-SPECIFIC HASHTAGS & 15-20 SEO TAGS: Generate 4-5 unique viral hashtags specific to THIS exact mystery AND 15-20 high-volume YouTube SEO keyword tags (e.g. #Magnetar #NeutronStar #CosmicParadox #DeepSpaceAnomaly #Astrophysics) — NEVER reuse generic static hashtag blocks!
8. CRYSTAL-CLEAR STOCK KEYWORDS & BRAND-FREE FLUX PROMPTS:
   - `visual_keywords`: 3-4 unambiguous inanimate visual nouns (e.g. "deep space galaxies cosmos nebula", "quantum physics fluid waves", "ancient stone ruins architecture", "antique clockwork gears"). NEVER write ambiguous words like "person", "face", "human", "web", or "titan" alone!
   - `flux_prompt`: Authentic raw 35mm documentary camera / observatory description including "{NO_HUMAN_PROMPT_CLAUSE}". Strictly NEVER include "National Geographic", "NatGeo", "BBC", "Discovery", "NASA logo".
9. BANNED CLICHES: Never use {BANNED_WORDS}.
10. FORBIDDEN PREVIOUS TOPICS (NEVER REPEAT OR EXCEED 65% SIMILARITY WITH ANY OF THESE):
{forbidden_str}

{"CUSTOM TOPIC REQUEST: " + custom_topic if custom_topic else ("Pick the core mystery from the Daily Long Video Teaser directive above." if linked_long_video else "Pick a MASS-APPEAL, jaw-dropping cosmic, ocean, or physics mystery that everyday viewers instantly understand (avoid dry academic catalog jargon) and completely distinct from the forbidden list.")}

Return a valid JSON object matching this structure (CRITICAL: output actual documentary narration and scenes data, NEVER a schema definition):
{{
  "topic_slug": "short-unique-hyphenated-slug",
  "core_subject": "core scientific subject name",
  "title_style": "{chosen_style}",
  "series_part": {part_num},
  "series_total": {total_parts},
  "title": "High-CTR Title + ({part_label}) under 60 chars, NO URLs",
  "youtube_metadata": {{
    "description": "2 gripping sentences + 3 verified bullet facts specific to this topic (NO timestamps, NO comment-bait lines)",
    "hashtags": ["#SpecificTag1", "#SpecificTag2", "#SpecificTag3", "#SpecificTag4", "#SpecificTag5"],
    "tags": ["topic keyword 1", "topic keyword 2", "science mystery", "deep space documentary", "horizon archive", "...up to 20 localized SEO keywords"]
  }},
  "facebook_metadata": {{
    "caption": "Shocking 1-sentence hook.\\nUnsolved mystery cliffhanger (2 short lines, NEVER write 'Line 1:' or 'Line 2:', ZERO URLs)"
  }},
  "tiktok_metadata": {{
    "caption": "Scroll-stopping 1-liner + 4 topic hashtags (DO NOT mention YouTube)"
  }},
  "scenes": [
    {{
      "scene_number": 1,
      "narration": "Punchy 8-11 word hook narration for Scene 1.",
      "visual_keywords": "deep space galaxies cosmos nebula",
      "flux_prompt": "authentic 35mm observatory photograph, dramatic scale contrast, bright clear focal glow, no text, no logos, {NO_HUMAN_PROMPT_CLAUSE}",
      "sfx_theme": "space",
      "motion_type": "orbital",
      "visual_stat": "40B SUNS",
      "callout_label": "EVENT HORIZON"
    }}
  ]
}}
Allowed sfx_theme values: "ocean", "space", "wind", "rain".
Allowed motion_type values: "counter", "orbital", "scale_bar", "timeline", "cinematic".
Ensure 10 to 12 scenes total and 98 to 120 narration words total.
"""
        result = self._call_gemini(prompt, max_tokens=4096)

        scenes = _normalize_scenes(result.get("scenes"))
        if 3 <= len(scenes) < 8:
            scenes = _expand_scenes_if_needed(scenes, min_count=8)
        if len(scenes) < 4:
            if _retry < 3:
                print(f"[WARN] Incomplete/malformed Shorts script generated ({len(scenes)} valid scenes, attempt {_retry + 1}/3). Retrying...")
                return self.generate_shorts_script(custom_topic, _retry=_retry + 1, series_info=series_info, linked_long_video=linked_long_video, lang=lang)
            print("[WARN] Gemini retries exhausted. Engaging backup pass...")
            try:
                cf_res = self._call_cloudflare_llm(prompt, max_tokens=4096)
                cf_scenes = _expand_scenes_if_needed(_normalize_scenes(cf_res.get("scenes")), min_count=8)
                if len(cf_scenes) >= 4:
                    result, scenes = cf_res, cf_scenes
            except Exception as cf_e:
                print(f"[WARN] Cloudflare fallback failed ({cf_e}); retrying Gemini after cooldown...")
                time.sleep(4)
                g_res = self._call_gemini(prompt, max_tokens=4096)
                g_scenes = _expand_scenes_if_needed(_normalize_scenes(g_res.get("scenes")), min_count=8)
                if len(g_scenes) >= 4:
                    result, scenes = g_res, g_scenes
            if len(scenes) < 4:
                raise RuntimeError(f"Failed to generate valid Shorts script with scenes from both Gemini and Cloudflare (got {len(scenes)})")

        result["scenes"] = scenes
        result["title"] = _sanitize_title(result.get("title", ""), max_chars=65)
        yt_meta = _coerce_dict(result.get("youtube_metadata"))
        fb_meta = _coerce_dict(result.get("facebook_metadata"))
        tt_meta = _coerce_dict(result.get("tiktok_metadata"))
        if fb_meta.get("caption"):
            fb_meta["caption"] = _sanitize_fb_reel_caption(fb_meta["caption"])
        result["youtube_metadata"] = yt_meta
        result["facebook_metadata"] = fb_meta
        result["tiktok_metadata"] = tt_meta

        full_narration = " ".join([s["narration"] for s in scenes])
        if len(full_narration.split()) < 1050:
            scenes = self._expand_long_chapters_if_short(
                scenes,
                core_subject=result.get("core_subject", result.get("title", "Cosmic Mystery")),
                min_words=1150,
                words_per_scene=110,
                max_passes=2,
            )
            full_narration = " ".join([s["narration"] for s in scenes])
        script_hash = hashlib.sha256(full_narration.encode("utf-8")).hexdigest()
        topic_slug = result.get("topic_slug", f"horizon-mystery-{int(time.time())}")
        title = result.get("title", "")
        core_subject = result.get("core_subject", "")
        desc = yt_meta.get("description", "")
        htags = yt_meta.get("hashtags", [])

        if not custom_topic and not linked_long_video:
            if db.is_topic_or_script_duplicate(topic_slug, script_hash, title, core_subject, description=desc, hashtags=htags, lang=lang) and _retry < 3:
                print(f"[RETRY] Similarity >65% or duplicate topic '{topic_slug}' detected! Regenerating fresh topic...")
                return self.generate_shorts_script(custom_topic, _retry=_retry + 1, series_info=series_info, linked_long_video=linked_long_video, lang=lang)

        result["script_hash"] = script_hash
        result["video_type"] = "short"
        result["full_narration"] = full_narration
        result["series_part"] = part_num
        result["series_total"] = total_parts
        result["series_badge"] = format_series_badge("en", part_num, total_parts)
        try:
            db.update_dashboard_settings({"last_title_style": chosen_style, "last_hook_style_idx": hook_idx})
        except Exception:
            pass
        return result

    def generate_long_script(self, custom_topic: Optional[str] = None, _retry: int = 0, lang: str = "en") -> Dict[str, Any]:
        """Generates a 16:9 8-12 minute Medium-Long Documentary script (1,200-1,800 words across 14-16 scenes)."""
        used_topics = db.get_used_topics()
        forbidden_list = [f"- {t.get('core_subject')} ({t.get('title')})" for t in used_topics[-120:]]
        forbidden_str = "\n".join(forbidden_list) if forbidden_list else "None yet."

        settings = db.get_dashboard_settings()
        last_style = settings.get("last_title_style", "")
        idx = (TITLE_STYLES.index(last_style) + 1) % len(TITLE_STYLES) if last_style in TITLE_STYLES else 0
        chosen_style = TITLE_STYLES[idx]
        last_hook = settings.get("last_hook_style_idx", -1)
        hook_idx = (int(last_hook) + 1) % len(BREAKOUT_HOOK_STYLES) if isinstance(last_hook, int) else 0
        chosen_hook = BREAKOUT_HOOK_STYLES[hook_idx]

        prompt = f"""
You are the executive documentary writer for "{BRAND_NAME}" — high-RPM, ultra-bingeable 8-12 minute YouTube documentaries.

NICHE: Deep Space Anomalies, Abyssal Ocean Trenches, Extreme Planet Physics, or Ancient Stone Megastructures.
{WINNING_TOPIC_PATTERNS}
RULES:
1. STRICT NO-HUMAN INANIMATE VISUALS: ZERO humans, women, men, children, faces, portraits, hands, or animals, ZERO instruments. ONLY cosmic phenomena, ancient ruins, museum artifacts, clockwork mechanisms, mountains, volcanic calderas, abyssal trenches.
2. SCRIPT PACING: Strictly 1,200 to 1,800 words TOTAL across 14 to 16 rich scenes (~85-115 words per scene).
3. COLD-OPEN BREAKOUT HOOK (First 2-15 seconds | {chosen_hook}): Drop straight into this assigned hook style in Scene 1 with concrete shocking scale/mystery. STRICTLY BAN "Welcome back", "Today we will talk about", "In this video", "Welcome to", or any slow generic intro!
4. NATURAL MID-ROLL CTA (35-40% mark, around Scene 5 or 6): Weave ONE brief, story-matched line naturally into the mystery inviting viewers to subscribe/follow for the deeper cosmic archive before revealing the next anomaly.
5. END TEASER (Final Scene): End the last scene with ONE vivid cliffhanger sentence teasing the next documentary investigation.
6. BRAND-FREE INANIMATE VISUALS & KEYWORDS: `visual_keywords` must use clear inanimate scenery nouns (e.g. "deep space galaxies cosmos nebula", "quantum physics fluid waves", "ancient stone ruins architecture", "antique clockwork gears" — NEVER "person", "face", "human", "web", "titan"). Include "{NO_HUMAN_PROMPT_CLAUSE}" inside `flux_prompt` and `thumbnail_flux_prompt`. NEVER include "National Geographic", "NatGeo", "BBC", or any brand/logo.
7. HIGH-CTR COMPLEMENTARY THUMBNAIL: `thumbnail_title` MUST be strictly 2 to 4 ultra-punchy curiosity words max (e.g. "NOTHING ESCAPES HERE", "IT SHOULDN'T EXIST") — NEVER copy-paste the video `title`! `thumbnail_flux_prompt` MUST describe ONE single massive dramatic focal subject (never cluttered tiny objects) with high-contrast rim lighting and clean dark sky space for text.
8. HIGH-CTR TITLE ({chosen_style}, STRICTLY under 68 chars, ZERO URLs): Clean, irresistible curiosity-gap title with NO URLs or links.
9. DYNAMIC TOPIC HASHTAGS & ZERO CHAPTERS: Generate 4 unique topic-specific hashtags; STRICTLY NO timestamps, NO video chapters, NO comment-bait spam.
10. BANNED CLICHES: Never use "welcome to", "don't forget to like", "smash that subscribe button", "like and subscribe", "comment below", "pinned comment", "let's dive in", "delve into", "tapestry".
11. FORBIDDEN TOPICS (NEVER REPEAT OR EXCEED 65% SIMILARITY WITH ANY OF THESE):
{forbidden_str}

{"CUSTOM TOPIC: " + custom_topic if custom_topic else "Pick a MASS-APPEAL, awe-inspiring cosmic, ocean, or physics mystery that general audiences instantly click on (avoid dry academic catalog jargon)."}

Return valid JSON:
{{
  "topic_slug": "unique-hyphenated-slug",
  "core_subject": "core scientific subject name",
  "title_style": "{chosen_style}",
  "title": "High-CTR Title under 68 chars, NO URLs",
  "thumbnail_title": "2 to 4 punchy words",
  "thumbnail_flux_prompt": "authentic 8k observatory documentary photography background, bright contrasting cosmic focal glow, clean dark empty sky at top for headline, zero CGI, zero text, zero logos, {NO_HUMAN_PROMPT_CLAUSE}",
  "youtube_metadata": {{
    "description": "3 gripping paragraphs + 5 verified key discoveries + SEO terms (STRICTLY NEVER INCLUDE TIMESTAMPS OR CHAPTERS; NO comment bait)",
    "hashtags": ["#SpecificTag1", "#SpecificTag2", "#SpecificTag3", "#SpecificTag4", "#SpecificTag5"],
    "tags": ["space documentary", "universe", "astrophysics", "science documentary", "horizon archive", "...up to 20 SEO keywords"]
  }},
  "facebook_metadata": {{
    "caption": "Intriguing story hook + unsolved mystery cliffhanger + 3 topic-specific hashtags (ZERO URLs, DO NOT mention YouTube)"
  }},
  "tiktok_metadata": {{
    "caption": "Preview teaser + 4 topic hashtags (DO NOT mention YouTube)"
  }},
  "scenes": [
    {{
      "scene_number": 1,
      "chapter_title": "Act I - Chapter",
      "narration": "85-100 words of dignified documentary storytelling.",
      "visual_keywords": "deep space galaxies cosmos nebula",
      "flux_prompt": "authentic 35mm documentary observatory photograph, dramatic contrast, borderless frame, zero CGI, zero text, zero logos, {NO_HUMAN_PROMPT_CLAUSE}",
      "sfx_theme": "space"
    }}
  ]
}}
"""
        result = self._call_gemini(prompt, max_tokens=8192)
        scenes = _normalize_scenes(result.get("scenes"))
        if 6 <= len(scenes) < 10:
            scenes = _expand_scenes_if_needed(scenes, min_count=10)
        if len(scenes) < 6:
            if _retry < 2:
                print(f"[WARN] Incomplete/malformed Medium documentary script ({len(scenes)} valid scenes, attempt {_retry + 1}/2). Retrying...")
                return self.generate_long_script(custom_topic, _retry=_retry + 1, lang=lang)
            print("[WARN] Gemini retries exhausted. Engaging backup pass...")
            try:
                cf_res = self._call_cloudflare_llm(prompt, max_tokens=8192)
                cf_scenes = _expand_scenes_if_needed(_normalize_scenes(cf_res.get("scenes")), min_count=10)
                if len(cf_scenes) >= 6:
                    result, scenes = cf_res, cf_scenes
            except Exception as cf_e:
                print(f"[WARN] Cloudflare fallback failed ({cf_e}); retrying Gemini after cooldown...")
                time.sleep(4)
                g_res = self._call_gemini(prompt, max_tokens=8192)
                g_scenes = _expand_scenes_if_needed(_normalize_scenes(g_res.get("scenes")), min_count=10)
                if len(g_scenes) >= 6:
                    result, scenes = g_res, g_scenes
            if len(scenes) < 6:
                raise RuntimeError(f"Failed to generate valid Medium script with scenes from both Gemini and Cloudflare (got {len(scenes)})")

        result["scenes"] = scenes
        result["title"] = _sanitize_title(result.get("title", ""), max_chars=70)
        yt_meta = _coerce_dict(result.get("youtube_metadata"))
        fb_meta = _coerce_dict(result.get("facebook_metadata"))
        if fb_meta.get("caption"):
            fb_meta["caption"] = _strip_urls(fb_meta["caption"])
        result["youtube_metadata"] = yt_meta
        result["facebook_metadata"] = fb_meta
        result["tiktok_metadata"] = _coerce_dict(result.get("tiktok_metadata"))

        full_narration = " ".join([s["narration"] for s in scenes])
        if len(full_narration.split()) < 1050:
            scenes = self._expand_long_chapters_if_short(
                scenes,
                core_subject=result.get("core_subject", result.get("title", "Cosmic Mystery")),
                min_words=1150,
                words_per_scene=110,
                max_passes=2,
            )
            full_narration = " ".join([s["narration"] for s in scenes])
        script_hash = hashlib.sha256(full_narration.encode("utf-8")).hexdigest()
        topic_slug = result.get("topic_slug", f"deep-doc-{int(time.time())}")
        title = result.get("title", "")
        core_subject = result.get("core_subject", "")

        if not custom_topic and db.is_topic_or_script_duplicate(
            topic_slug, script_hash, title, core_subject,
            description=yt_meta.get("description", ""), hashtags=yt_meta.get("hashtags", []), lang=lang
        ) and _retry < 2:
            print(f"[RETRY] Duplicate/similar medium doc '{topic_slug}' detected! Regenerating...")
            return self.generate_long_script(custom_topic, _retry=_retry + 1, lang=lang)

        result["script_hash"] = script_hash
        result["video_type"] = "long"
        result["full_narration"] = full_narration
        return result

    def _expand_long_chapters_if_short(
        self,
        scenes: List[Dict[str, Any]],
        core_subject: str,
        min_words: int,
        words_per_scene: int = 150,
        max_passes: int = 3,
    ) -> List[Dict[str, Any]]:
        """Auto-expands short Long/Deep-Dive scripts with additional rich chapters until min_words is reached."""
        expanded = [dict(s) for s in scenes]
        for pass_idx in range(1, max_passes + 1):
            cur_words = len(" ".join(s.get("narration", "") for s in expanded).split())
            if cur_words >= min_words:
                break
            deficit = min_words - cur_words
            needed_scenes = max(4, min(10, (deficit // max(80, words_per_scene)) + 2))
            start_num = len(expanded) + 1
            print(
                f"[WARN] Script too short ({cur_words} < {min_words} words). "
                f"Auto-expanding +{needed_scenes} deep chapters (pass {pass_idx}/{max_passes})..."
            )
            exp_prompt = f"""
You are expanding a "{BRAND_NAME}" documentary on "{core_subject}" so it reaches full documentary depth.
Write {needed_scenes} brand-new, detailed documentary scenes (Scenes {start_num} to {start_num + needed_scenes - 1})
exploring deeper scientific evidence, historical measurements, cosmic scale comparisons, and physical implications
that have NOT been covered yet.
RULES:
- Each scene's `narration` MUST be {words_per_scene} to {words_per_scene + 35} words of vivid storytelling.
- Keep `visual_keywords` strictly inanimate (NO humans, faces, animals).
- Include "{NO_HUMAN_PROMPT_CLAUSE}" in `flux_prompt`.
Return ONLY valid JSON:
{{
  "scenes": [
    {{
      "scene_number": {start_num},
      "chapter_title": "Deep Analysis",
      "narration": "{words_per_scene}+ words...",
      "visual_keywords": "deep space galaxies cosmos nebula",
      "flux_prompt": "8k documentary observatory photograph, zero text, zero logos, {NO_HUMAN_PROMPT_CLAUSE}",
      "sfx_theme": "space"
    }}
  ]
}}
"""
            try:
                res = self._call_gemini(exp_prompt, max_tokens=8192)
                extra = _normalize_scenes(res.get("scenes"), start_num=start_num, default_chapter="Deep Analysis")
                if extra:
                    # Insert new expansion chapters right before the final closing scene so end teaser stays at the end
                    if len(expanded) >= 2:
                        expanded = expanded[:-1] + extra + [expanded[-1]]
                    else:
                        expanded.extend(extra)
                    for idx_s, sc in enumerate(expanded, start=1):
                        sc["scene_number"] = idx_s
            except Exception as ex:
                print(f"[WARN] Chapter auto-expand pass {pass_idx} failed: {ex}")
                break
        return expanded

    def generate_deep_dive_script(self, custom_topic: Optional[str] = None, _retry: int = 0, lang: str = "en") -> Dict[str, Any]:
        """
        Generates a 16:9 30-40 minute Deep-Dive Documentary script (4,500-6,000 words across 30+ scenes).
        Uses Multi-Act Sequential Generation (6 distinct Acts ~5 mins each, with explicit 4-5 minute curiosity re-hooks).
        """
        used_topics = db.get_used_topics()
        forbidden_list = [f"- {t.get('core_subject')} ({t.get('title')})" for t in used_topics[-120:]]
        forbidden_str = "\n".join(forbidden_list) if forbidden_list else "None yet."

        settings = db.get_dashboard_settings()
        last_style = settings.get("last_title_style", "")
        idx = (TITLE_STYLES.index(last_style) + 1) % len(TITLE_STYLES) if last_style in TITLE_STYLES else 0
        chosen_style = TITLE_STYLES[idx]

        # Step 1: Generate Master Blueprint with 6 Acts outline
        blueprint_prompt = f"""
You are the executive showrunner for "{BRAND_NAME}" architecting a monumental 35-minute Deep-Dive Science Documentary.
NICHE: Exhaustive exploration of an awe-inspiring, mind-bending Deep Space phenomenon.
{WINNING_TOPIC_PATTERNS}
RULES:
1. STRICT NO-HUMAN INANIMATE VISUALS: {NO_HUMAN_PROMPT_CLAUSE}.
2. HIGH-CTR TITLE ({chosen_style}, under 68 chars, ZERO URLs): Ultra-high-CTR curiosity gap hook with NO links.
3. THUMBNAIL HOOK: `thumbnail_title` must be 2 to 4 bold curiosity words max.
4. DYNAMIC TOPIC HASHTAGS: Generate 4 unique hashtags specific to THIS anomaly (never copy generic templates, and strictly no comment-baiting).
5. STRICTLY NO TIMESTAMPS OR CHAPTERS in `youtube_metadata.description`.
6. DEFINE 6 GRAND ACTS (~5 minutes each, every Act containing an explicit curiosity re-hook every 4-5 minutes, natural subscribe/follow invitation inside Act 3 (~35-40% mark), and next-documentary teaser at the end of Act 6):
   Act 1: The Initial Cosmic Anomaly & The First Detection
   Act 2: The Breaking of Known Physics & Models
   Act 3: Observational Data & Telescopic Breakthroughs
   Act 4: Competing Hypotheses & Astrophysical Clashes
   Act 5: Quantum & Relativistic Underpinnings
   Act 6: The Ultimate Cosmic Fate & Philosophical Horizon
7. FORBIDDEN TOPICS (NEVER REPEAT OR EXCEED 65% SIMILARITY WITH ANY OF THESE):
{forbidden_str}

{"CUSTOM TOPIC: " + custom_topic if custom_topic else "Pick an extraordinary deep-dive cosmic mystery."}

Return valid JSON:
{{
  "topic_slug": "deep-dive-slug",
  "core_subject": "subject name",
  "title_style": "{chosen_style}",
  "title": "Deep Dive Title under 68 chars, NO URLs",
  "thumbnail_title": "2 to 4 bold words",
  "thumbnail_flux_prompt": "authentic 8k observatory photography, bright glowing focal center, dark void sky at top, zero CGI, zero logos, zero text, {NO_HUMAN_PROMPT_CLAUSE}",
  "youtube_metadata": {{
    "description": "4-paragraph detailed scientific overview + 8 key discoveries + SEO keywords (STRICTLY NO TIMESTAMPS, CHAPTERS, OR COMMENT BAIT)",
    "hashtags": ["#SpecificTag1", "#SpecificTag2", "#SpecificTag3", "#SpecificTag4", "#SpecificTag5"],
    "tags": ["space documentary", "universe", "astrophysics", "deep dive documentary", "horizon archive", "...up to 20 SEO keywords"]
  }},
  "facebook_metadata": {{
    "caption": "Epic documentary teaser + open mystery hook + 3 topic-specific hashtags (DO NOT mention YouTube or comments)"
  }},
  "tiktok_metadata": {{
    "caption": "Preview teaser + 4 topic hashtags (DO NOT mention YouTube)"
  }},
  "acts": [
    {{"act_number": 1, "title": "Act I - The Unseen Anomaly", "focus": "initial mystery and detection"}},
    {{"act_number": 2, "title": "Act II - Laws of Physics in Crisis", "focus": "theoretical paradoxes"}},
    {{"act_number": 3, "title": "Act III - Deep Space Observation", "focus": "telescopic data and spectral findings"}},
    {{"act_number": 4, "title": "Act IV - Clashing Hypotheses", "focus": "competing scientific models"}},
    {{"act_number": 5, "title": "Act V - Extreme Physical Dynamics", "focus": "gravity, quantum geometry, and thermodynamics"}},
    {{"act_number": 6, "title": "Act VI - The Edge of Eternity", "focus": "cosmic fate and existential perspective"}}
  ]
}}
"""
        print("[*] Generating Deep-Dive Documentary Master Blueprint...")
        blueprint = self._call_gemini(blueprint_prompt, max_tokens=4096)
        raw_acts = _flatten_sequence(blueprint.get("acts")) if isinstance(blueprint, dict) else []
        acts = [a for a in raw_acts if isinstance(a, dict)]
        if not blueprint or len(acts) < 6:
            if _retry < 1:
                return self.generate_deep_dive_script(custom_topic, _retry=_retry + 1, lang=lang)

        core_subject = blueprint.get("core_subject", "Cosmic Phenomenon")
        master_title = blueprint.get("title", "The Cosmic Mystery")
        yt_meta = _coerce_dict(blueprint.get("youtube_metadata"))
        blueprint["youtube_metadata"] = yt_meta
        blueprint["facebook_metadata"] = _coerce_dict(blueprint.get("facebook_metadata"))
        blueprint["tiktok_metadata"] = _coerce_dict(blueprint.get("tiktok_metadata"))
        if not custom_topic and db.is_topic_or_script_duplicate(
            blueprint.get("topic_slug", ""), "", master_title, core_subject,
            description=yt_meta.get("description", ""), hashtags=yt_meta.get("hashtags", []), lang=lang
        ) and _retry < 2:
            print(f"[RETRY] Duplicate/similar Deep-Dive blueprint '{blueprint.get('topic_slug')}' detected! Regenerating...")
            return self.generate_deep_dive_script(custom_topic, _retry=_retry + 1, lang=lang)

        # Step 2: Generate 5 deep scenes for each Act (total 30 scenes)
        all_scenes: List[Dict[str, Any]] = []
        scene_counter = 1

        for act in acts:
            act_num = act.get("act_number", 1)
            act_title = act.get("title", f"Act {act_num}")
            act_focus = act.get("focus", "cosmic evolution")
            print(f"  [*] Synthesizing {act_title} (Scenes {scene_counter} to {scene_counter + 4})...")

            act_prompt = f"""
You are the master documentary filmmaker and narrator for "{BRAND_NAME}" (producing a world-class production on par with MelodySheep and National Geographic Cosmos).
Produce exactly 5 detailed scenes (Scenes {scene_counter} to {scene_counter + 4}) for:
SECTION: {act_title} — Focus: {act_focus}
DOCUMENTARY SUBJECT: {core_subject} ({master_title})

CRITICAL MANDATORY RULES:
1. COLD-OPEN HOOK (First 15s) & MID-ROLL CTA (Act 3) & END TEASER (Act 6):
   - If Act 1 (Scene 1): start immediately in the first 15 seconds with the deepest unresolved paradox or shocking scale fact — ZERO welcome or generic intro!
   - If Act 3 (roughly 35-40% mark of the documentary): naturally weave ONE story-matched sentence inviting viewers to follow/subscribe for the ongoing cosmic investigation before jumping to the breakthrough data.
   - If Act 6 (final scene): end with ONE intriguing teaser sentence pointing to the next deep-space investigation.
   - For all Acts II-VI: open scene {scene_counter} with a surprising 4-5 minute curiosity re-hook and end scene {scene_counter + 4} with forward tension.
2. WORD COUNT: Every single scene's `narration` MUST be 160 to 185 words minimum of rich, evocative, dignified documentary storytelling. Do NOT truncate or abbreviate! Total for this act must exceed 800 words.
3. CINEMATIC VISUAL KEYWORDS: `visual_keywords` must use clear inanimate nouns (e.g. "deep space galaxies cosmos nebula", "quantum physics fluid waves", "ancient stone ruins architecture", "antique clockwork gears" — NEVER "person", "face", "human", "web", "titan").
4. STRICT NO-HUMAN INANIMATE VISUALS: Include "{NO_HUMAN_PROMPT_CLAUSE}" in `flux_prompt`. ZERO humans, ZERO faces, ZERO animals.
5. BRAND-FREE: NEVER include brand logos, BBC, or NatGeo in `flux_prompt`.
6. NO TIMESTAMPS & NO COMMENT BAIT: Strictly zero timestamps and never mention comments or "like and subscribe".

Return valid JSON:
{{
  "scenes": [
    {{
      "scene_number": {scene_counter},
      "chapter_title": "{act_title}",
      "narration": "160 to 185 words of profound documentary prose explaining {act_focus}...",
      "visual_keywords": "deep space galaxies cosmos nebula",
      "flux_prompt": "8k anamorphic film photography of deep cosmic phenomena, cinematic volumetric lighting, borderless, zero text, zero logos, {NO_HUMAN_PROMPT_CLAUSE}",
      "sfx_theme": "space"
    }}
  ]
}}
"""
            act_res = self._call_gemini(act_prompt, max_tokens=8192)
            act_scenes = _normalize_scenes(act_res.get("scenes"), start_num=scene_counter, default_chapter=act_title)
            if not act_scenes:
                act_res = self._call_gemini(act_prompt, max_tokens=8192)
                act_scenes = _normalize_scenes(act_res.get("scenes"), start_num=scene_counter, default_chapter=act_title)

            all_scenes.extend(act_scenes)
            scene_counter += len(act_scenes)

        # Step 3: Verify scene count and enforce >= 4,000 words (27-40 min) via chapter auto-expand
        full_narration = " ".join([s.get("narration", "") for s in all_scenes if isinstance(s, dict)])
        total_words = len(full_narration.split())
        if total_words < 4000:
            all_scenes = self._expand_long_chapters_if_short(
                all_scenes,
                core_subject=core_subject,
                min_words=4400,
                words_per_scene=165,
                max_passes=3,
            )
            full_narration = " ".join([s.get("narration", "") for s in all_scenes if isinstance(s, dict)])
            total_words = len(full_narration.split())
        print(f"  [✓] Deep-Dive Multi-Act Generation Complete: {len(all_scenes)} scenes | {total_words} words!")

        script_hash = hashlib.sha256(full_narration.encode("utf-8")).hexdigest()
        topic_slug = blueprint.get("topic_slug", f"deep-dive-{int(time.time())}")

        blueprint["title"] = _sanitize_title(master_title, max_chars=70)
        blueprint["scenes"] = all_scenes
        blueprint["script_hash"] = script_hash
        blueprint["video_type"] = "deep_dive"
        blueprint["full_narration"] = full_narration
        return blueprint

    def _translate_scene_batch(
        self, batch_scenes: List[Dict[str, Any]], lang_name: str, target_lang: str, attempt: int = 0
    ) -> Dict[int, str]:
        """Translates a chunk of scenes cleanly and verifies native target language."""
        payload_list = [{"scene_number": s["scene_number"], "narration": s["narration"]} for s in batch_scenes]
        ref_sample = " ".join([s["narration"] for s in batch_scenes[:2]])

        prompt = f"""
You are an elite native documentary scriptwriter for {lang_name} ({target_lang}).
Adapt these English documentary narrations into natural, vivid, spoken conversational {lang_name} ({target_lang}).
CRITICAL RULES:
- MUST be written 100% in natural native {lang_name} script/words — NEVER leave English sentences untranslated!
- NEVER translate opening hooks (Scene 1) or closing loops literally word-for-word; rewrite them into punchy, spoken, curiosity-driven native {lang_name} phrasing that stops native scrollers immediately!
- Keep exact same number of items ({len(batch_scenes)}) and matching `scene_number` keys.
- Match the punchy documentary cadence and keep roughly similar spoken duration (~10-15% word flexibility).

INPUT SCENES:
{json.dumps(payload_list, ensure_ascii=False)}

Return ONLY valid JSON:
{{
  "scenes": [
    {{"scene_number": 1, "narration": "Native {lang_name} translation..."}}
  ]
}}
"""
        data = self._call_gemini(prompt, max_tokens=8192)
        out_scenes = _flatten_sequence(data.get("scenes")) if isinstance(data, dict) else []
        mapped: Dict[int, str] = {}

        for idx, item in enumerate(out_scenes):
            if not isinstance(item, dict):
                continue
            txt = str(item.get("narration") or "").strip()
            if not txt:
                continue
            s_num = item.get("scene_number")
            if s_num is not None:
                try:
                    mapped[int(s_num)] = txt
                    continue
                except (TypeError, ValueError):
                    pass
            if idx < len(batch_scenes):
                mapped[int(batch_scenes[idx]["scene_number"])] = txt

        # Verify all scenes present and genuinely localized
        combined = " ".join(mapped.values())
        all_present = all(int(s["scene_number"]) in mapped and mapped[int(s["scene_number"])] for s in batch_scenes)
        if (not all_present or not _validate_localized_text(combined, target_lang, ref_sample)) and attempt < 2:
            print(f"[WARN] Translation validation failed for '{target_lang}' (batch start {batch_scenes[0]['scene_number']}), retrying...")
            return self._translate_scene_batch(batch_scenes, lang_name, target_lang, attempt + 1)

        if not _validate_localized_text(combined, target_lang, ref_sample):
            raise RuntimeError(f"Translation validation failed for {target_lang}: output remained unlocalized.")

        return mapped

    def translate_script_package(self, master_script: Dict[str, Any], target_lang: str) -> Dict[str, Any]:
        """
        Translates metadata, pinned comment, thumbnail headline, and batched scenes
        into natural idiomatic target language with strict non-English verification.
        """
        if target_lang.lower() == "en":
            return master_script

        from engine.config import get_channel_profile
        chan_profile = get_channel_profile(target_lang)
        lang_name = chan_profile.get("native_name", chan_profile.get("name", target_lang))
        brand = chan_profile.get("name", "Horizon Archive")
        series_part = master_script.get("series_part")
        series_total = master_script.get("series_total", 5)
        native_badge = format_series_badge(target_lang, int(series_part), int(series_total)) if series_part else ""
        badge_rule = (
            f"Include the native series indicator '{native_badge}' naturally in the title."
            if native_badge else ""
        )

        is_short_doc = (master_script.get("video_type") == "short")
        fb_caption_rule = (
            "4. `facebook_metadata.caption`: strictly 2 engaging lines (hook + unsolved mystery teaser) in natural native {lang_name} with ZERO URLs, ZERO links, ZERO YouTube mentions!"
            if is_short_doc
            else "4. `facebook_metadata.caption`: native hook + unsolved mystery cliffhanger + 3 UNIQUE topic-specific native hashtags (STRICTLY ZERO URLs/links, DO NOT mention YouTube!)."
        ).format(lang_name=lang_name)

        meta_prompt = f"""
You are a top viral YouTube strategist and native copywriter for "{brand}" ({lang_name}, code `{target_lang}`).
Adapt all titles, thumbnail headline, descriptions, and topic-specific hashtags into natural, high-CTR native {lang_name}.
STRICT RULES:
1. Everything MUST be 100% written in natural idiomatic {lang_name} — NO clunky machine typos, NO leftover English sentences!
2. `thumbnail_title` & `hook_text`: strictly 2 to 4 ultra-bold curiosity words in {lang_name} complementary to the title (NEVER copy the `title` verbatim!).
3. `title`: engaging viral curiosity-gap title in {lang_name} (STRICTLY under 68 chars, ZERO URLs). Vary opening verbs & structure — NEVER repeat consecutive verbs/formulas (e.g., never repeat 'hurler'/'ELLE A HURLÉ' back-to-back). {badge_rule}
{fb_caption_rule}
5. COUNTRY-TARGETED NATIVE HASHTAGS & 15-20 SEO TAGS: For this {lang_name} ({target_lang}) channel, generate 4-5 UNIQUE viral #hashtags AND 15-20 trending YouTube SEO search `tags` 100% in natural native {lang_name} script & local search phrasing (except `#HorizonArchive` / `#Shorts` — NEVER leave tags or hashtags in English!). NO timestamps or chapters.
6. Do NOT generate comment-bait lines ("comment below", "pinned comment", "like and subscribe").

INPUT:
Title: {master_script.get('title')}
Opening Hook: {master_script.get('hook_text', master_script.get('thumbnail_title', ''))}
Thumbnail Hook: {master_script.get('thumbnail_title', '')}
Core Subject: {master_script.get('core_subject')}
YouTube Description: {master_script.get('youtube_metadata', {}).get('description', '')}
Facebook Caption: {master_script.get('facebook_metadata', {}).get('caption', '')}
TikTok Caption: {master_script.get('tiktok_metadata', {}).get('caption', '')}

Return ONLY valid JSON:
{{
  "title": "Native Viral Title in {lang_name}",
  "core_subject": "Localized scientific subject name in {lang_name}",
  "hook_text": "3-5 BOLD OPENING WORDS IN {lang_name}",
  "thumbnail_title": "2-4 BOLD WORDS",
  "youtube_metadata": {{
    "description": "Adapted YouTube description in {lang_name}",
    "hashtags": ["#NativeTag1", "#NativeTag2", "#NativeTag3", "#NativeTag4", "#NativeTag5"],
    "tags": ["native SEO keyword 1", "native SEO keyword 2", "native SEO keyword 3", "...15-20 native trending search keywords in {lang_name}"]
  }},
  "facebook_metadata": {{
    "caption": "Native Facebook caption in {lang_name}"
  }},
  "tiktok_metadata": {{
    "caption": "Native TikTok caption in {lang_name}"
  }}
}}
"""
        translated_meta = {}
        en_htags = (master_script.get("youtube_metadata") or {}).get("hashtags", [])
        for attempt in range(2):
            translated_meta = self._call_gemini(meta_prompt, max_tokens=4096)
            title_ok = _validate_localized_text(translated_meta.get("title", ""), target_lang, master_script.get("title", ""))
            tr_htags = (translated_meta.get("youtube_metadata") or {}).get("hashtags", []) if isinstance(translated_meta.get("youtube_metadata"), dict) else []
            tags_ok = _validate_localized_hashtags(tr_htags, target_lang, en_htags)
            if title_ok and tags_ok:
                break
            print(f"[WARN] Metadata/hashtag localization check failed for '{target_lang}' (title_ok={title_ok}, tags_ok={tags_ok}), retrying...")

        scenes = _normalize_scenes(master_script.get("scenes"))
        indexed_scenes = [{"scene_number": s.get("scene_number", i + 1), "narration": s.get("narration", "")} for i, s in enumerate(scenes)]

        # Translate scenes in safe 8-scene batches so even 28-scene Deep-Dive docs never truncate
        trans_map: Dict[int, str] = {}
        batch_size = 8
        for start in range(0, len(indexed_scenes), batch_size):
            batch = indexed_scenes[start:start + batch_size]
            batch_mapped = self._translate_scene_batch(batch, lang_name, target_lang)
            trans_map.update(batch_mapped)

        translated_pkg = dict(master_script)
        translated_pkg["language"] = target_lang
        translated_pkg["title"] = _sanitize_title(translated_meta.get("title") or master_script.get("title", ""), max_chars=70)
        translated_pkg["core_subject"] = translated_meta.get("core_subject") or master_script.get("core_subject", "")
        translated_pkg["hook_text"] = translated_meta.get("hook_text") or master_script.get("hook_text", "")
        translated_pkg["thumbnail_title"] = translated_meta.get("thumbnail_title") or master_script.get("thumbnail_title")
        if native_badge:
            translated_pkg["series_badge"] = native_badge

        if isinstance(translated_meta.get("youtube_metadata"), dict):
            translated_pkg["youtube_metadata"] = translated_meta["youtube_metadata"]
        if isinstance(translated_meta.get("facebook_metadata"), dict):
            fb_m = dict(translated_meta["facebook_metadata"])
            if fb_m.get("caption"):
                fb_m["caption"] = _sanitize_fb_reel_caption(fb_m["caption"]) if is_short_doc else _strip_urls(fb_m["caption"])
            translated_pkg["facebook_metadata"] = fb_m
        if isinstance(translated_meta.get("tiktok_metadata"), dict):
            translated_pkg["tiktok_metadata"] = translated_meta["tiktok_metadata"]

        new_scenes = []
        for i, original_scene in enumerate(scenes):
            scene_copy = dict(original_scene)
            s_num = int(original_scene.get("scene_number", i + 1))
            scene_copy["narration"] = trans_map.get(s_num) or scene_copy.get("narration", "")
            new_scenes.append(scene_copy)

        translated_pkg["scenes"] = new_scenes
        translated_pkg["full_narration"] = " ".join([s["narration"] for s in new_scenes])
        return translated_pkg


# Singleton instance
script_gen = ScriptGenerator()

"""
Horizon Archive - High-CTR Viral Thumbnail Generator Module
Generates ultra-clickable 16:9 thumbnails for Long Documentaries:
- Cloudflare Flux AI (8 steps) creates clean, single-subject 8K cinematic photography
- Anti-repetition tracking (data/recent_thumbnails.json) prevents repeating recent
  backgrounds or hook texts within 10 days / last 10 videos
- Strips third-party stock/brand watermarks & logos
- Pillow renders massive 2-4 word typography strictly inside the central 64% safe-zone
  so both YouTube cards and Facebook square/vertical grids never clip edges.
"""

import os
import re
import json
import base64
import hashlib
import shutil
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional, Set, Tuple
from PIL import Image, ImageDraw, ImageFont, ImageEnhance

from engine.config import (
    CLOUDFLARE_ACCOUNT_ID,
    CLOUDFLARE_API_TOKEN,
    FONT_BLACK_PATH,
    OUTPUT_DIR,
    PROJECT_ROOT,
    TEMP_DIR,
    resolve_font_for_language,
    sanitize_flux_prompt,
)
from engine.media_fetcher import media_fetcher

RECENT_THUMBNAILS_PATH = PROJECT_ROOT / "data" / "recent_thumbnails.json"

THIRD_PARTY_WATERMARK_TERMS = (
    "shutterstock", "gettyimages", "getty images", "alamy", "istock", "istockphoto",
    "adobe stock", "adobestock", "dreamstime", "123rf", "depositphotos", "vecteezy",
    "watermark", "stock photo", "national geographic", "natgeo", "bbc", "discovery",
    "history channel", "nasa logo",
)

HOOK_ROTATION_BANK: Dict[str, List[str]] = {
    "en": ["BEYOND PHYSICS", "HIDDEN TRUTH", "ZERO EXPLANATION", "COSMIC PARADOX", "STILL UNSOLVED"],
    "es": ["SIN EXPLICACIÓN", "VERDAD OCULTA", "DESAFÍA LA FÍSICA", "MISTERIO CÓSMICO", "AÚN SIN RESPUESTA"],
    "de": ["OHNE ERKLÄRUNG", "VERBORGENE WAHRHEIT", "BRICHT DIE PHYSIK", "KOSMISCHES RÄTSEL", "NOCH UNGELÖST"],
    "fr": ["SANS EXPLICATION", "VÉRITÉ CACHÉE", "DÉFIE LA PHYSIQUE", "PARADOXE COSMIQUE", "TOUJOURS INEXPLIQUÉ"],
    "pt": ["SEM EXPLICAÇÃO", "VERDADE OCULTA", "DESAFIA A FÍSICA", "PARADOXO CÓSMICO", "AINDA SEM RESPOSTA"],
    "ja": ["物理法則の崩壊", "未解明の真実", "説明不能の謎", "宇宙のパラドックス", "消えた現実"],
    "ko": ["설명 불가능", "숨겨진 진실", "물리학 붕괴", "우주의 역설", "미해결 미스터리"],
}

# Anti-repetition visual themes (rotated deterministically per title/topic)
THUMBNAIL_THEMES = [
    {
        "name": "solar_gold",
        "line1": (255, 230, 0, 255),     # Electric Gold
        "line2": (255, 255, 255, 255),   # Pure White
        "veil": (5, 8, 18),
        "flux_style": "warm golden rim light against deep obsidian cobalt cosmos, single monumental focal subject",
    },
    {
        "name": "cosmic_cyan",
        "line1": (0, 229, 255, 255),     # Neon Cyan
        "line2": (255, 255, 255, 255),
        "veil": (4, 10, 24),
        "flux_style": "electric cyan volumetric glow against pitch black void, single colossal focal object",
    },
    {
        "name": "crimson_alert",
        "line1": (255, 72, 58, 255),     # High-CTR Crimson Coral
        "line2": (255, 255, 255, 255),
        "veil": (16, 5, 8),
        "flux_style": "dramatic fiery crimson backlit horizon silhouette, single awe-inspiring subject",
    },
    {
        "name": "emerald_anomaly",
        "line1": (72, 255, 136, 255),    # Vivid Emerald
        "line2": (255, 255, 255, 255),
        "veil": (4, 14, 12),
        "flux_style": "bioluminescent emerald and teal contrast lighting against deep abyssal dark sky, single clear subject",
    },
]


def _pick_theme(seed_text: str) -> dict:
    digest = hashlib.md5((seed_text or "horizon").encode("utf-8")).hexdigest()
    idx = int(digest[:8], 16) % len(THUMBNAIL_THEMES)
    return THUMBNAIL_THEMES[idx]


def _norm_hook_text(text: str) -> str:
    clean = re.sub(r"[^\w\s]", " ", (text or "").lower())
    return " ".join(clean.split())


def _strip_third_party_watermarks(text: str) -> str:
    cleaned = sanitize_flux_prompt(text or "")
    for term in THIRD_PARTY_WATERMARK_TERMS:
        cleaned = re.sub(re.escape(term), "", cleaned, flags=re.IGNORECASE)
    return " ".join(cleaned.split()).strip()


def _load_recent_thumbnails() -> List[Dict[str, Any]]:
    if not RECENT_THUMBNAILS_PATH.exists():
        return []
    try:
        with open(RECENT_THUMBNAILS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            items = data.get("recent") if isinstance(data, dict) else []
            return [x for x in (items or []) if isinstance(x, dict)]
    except Exception:
        return []


def _save_recent_thumbnail(entry: Dict[str, Any]) -> None:
    try:
        RECENT_THUMBNAILS_PATH.parent.mkdir(parents=True, exist_ok=True)
        items = _load_recent_thumbnails()
        cutoff = datetime.now(timezone.utc) - timedelta(days=14)
        kept: List[Dict[str, Any]] = []
        for it in items:
            ts_str = str(it.get("timestamp_utc") or "")
            try:
                dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt >= cutoff:
                    kept.append(it)
            except Exception:
                kept.append(it)
        kept.append(entry)
        with open(RECENT_THUMBNAILS_PATH, "w", encoding="utf-8") as f:
            json.dump({"recent": kept[-100:]}, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[WARN] Could not persist recent_thumbnails.json: {e}")


def _file_sha256(path: str) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except Exception:
        return ""


def _resolve_non_repeating_hook(title_text: str, lang: str, recent_items: List[Dict[str, Any]]) -> str:
    """Prevents reusing identical hook text across the last 10 videos (7-10 days) for a language."""
    lang_key = (lang or "en").lower()
    cutoff = datetime.now(timezone.utc) - timedelta(days=10)
    recent_lang_hooks: List[str] = []
    for it in recent_items:
        if str(it.get("lang") or "").lower() != lang_key:
            continue
        ts_str = str(it.get("timestamp_utc") or "")
        try:
            dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                continue
        except Exception:
            pass
        hn = str(it.get("hook_text_norm") or "").strip()
        if hn:
            recent_lang_hooks.append(hn)

    recent_last_10 = set(recent_lang_hooks[-10:])
    candidate = (title_text or "THE UNKNOWN").strip()
    if _norm_hook_text(candidate) not in recent_last_10:
        return candidate

    bank = HOOK_ROTATION_BANK.get(lang_key, HOOK_ROTATION_BANK["en"])
    for alt in bank:
        if _norm_hook_text(alt) not in recent_last_10:
            print(f"[*] Thumbnail anti-repetition rotated repeated hook '{candidate}' -> '{alt}' [{lang_key.upper()}]")
            return alt
    return candidate


def _clamp_thumb_words(title_text: str, lang: str) -> str:
    """Enforces ultra-punchy 2-4 words (or <=14 chars for JA) for instant mobile readability."""
    clean = " ".join((title_text or "THE UNKNOWN").strip().split())
    lang_lower = (lang or "en").lower()
    if lang_lower == "ja" and " " not in clean:
        return clean[:14]
    words = clean.split()
    if len(words) > 4:
        words = words[:4]
    return " ".join(words)


def _split_headline_lines(title_text: str, lang: str) -> List[str]:
    clean = _clamp_thumb_words(title_text, lang)
    lang_lower = (lang or "en").lower()
    if lang_lower not in ["ja", "ko"]:
        clean = clean.upper()

    if lang_lower == "ja" and " " not in clean:
        if len(clean) <= 7:
            return [clean]
        mid = len(clean) // 2
        best_split = mid
        for offset in range(0, 4):
            for pos in (mid + offset, mid - offset):
                if 2 <= pos <= len(clean) - 2 and clean[pos - 1] in ("の", "は", "が", "を", "に", "で", "と", "、", "？", "！"):
                    best_split = pos
                    break
            else:
                continue
            break
        return [clean[:best_split], clean[best_split:]]

    words = clean.split()
    if len(words) >= 4:
        mid = len(words) // 2
        return [" ".join(words[:mid]), " ".join(words[mid:])]
    if len(words) >= 2 and sum(len(w) for w in words) > 10:
        mid = len(words) // 2
        return [" ".join(words[:mid]), " ".join(words[mid:])]
    return [" ".join(words)]


def _wrap_headline_to_safe_box(draw: ImageDraw.ImageDraw, title_text: str, lang: str, font_file: str, max_width: int) -> Tuple[ImageFont.FreeTypeFont, List[str]]:
    """Finds the largest font size & wrapped lines that fit strictly inside max_width without edge clipping."""
    initial_lines = _split_headline_lines(title_text, lang)
    clean = _clamp_thumb_words(title_text, lang)
    if (lang or "en").lower() not in ["ja", "ko"]:
        clean = clean.upper()
    words = clean.split()

    font_size = 152 if len(initial_lines) == 1 else 134
    best_font = ImageFont.truetype(font_file, font_size)
    best_lines = initial_lines

    while font_size >= 58:
        font = ImageFont.truetype(font_file, font_size)
        cand_lines = initial_lines
        max_w = max(draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0] for ln in cand_lines)
        if max_w <= max_width:
            best_font, best_lines = font, cand_lines
            break

        if len(words) > 1:
            wrapped: List[str] = []
            cur = ""
            for w in words:
                test = f"{cur} {w}".strip()
                tw = draw.textbbox((0, 0), test, font=font)[2] - draw.textbbox((0, 0), test, font=font)[0]
                if tw <= max_width or not cur:
                    cur = test
                else:
                    wrapped.append(cur)
                    cur = w
            if cur:
                wrapped.append(cur)
            if len(wrapped) <= 2:
                w_max = max(draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0] for ln in wrapped)
                if w_max <= max_width:
                    best_font, best_lines = font, wrapped
                    break

        font_size -= 6
    return best_font, best_lines


class ThumbnailGenerator:
    def __init__(self):
        self.cf_account = CLOUDFLARE_ACCOUNT_ID
        self.cf_token = CLOUDFLARE_API_TOKEN

    def generate_thumbnail(
        self,
        title_text: str,
        flux_prompt: str,
        output_filename: str = "thumbnail.jpg",
        lang: str = "en",
        reuse_bg: bool = False,
    ) -> str:
        """
        Creates a scroll-stopping 1920x1080 YouTube/Facebook thumbnail with:
        - Anti-repetition tracking for recent backgrounds & hook texts
        - Watermark/logo-free single-subject background
        - Central 64% safe-zone typography so neither YouTube nor Facebook grids clip edges
        """
        out_path = str(OUTPUT_DIR / output_filename)
        bg_path = str(TEMP_DIR / f"thumb_bg_{lang}.png")

        recent_items = _load_recent_thumbnails()
        effective_title = _resolve_non_repeating_hook(title_text, lang, recent_items)
        theme = _pick_theme(f"{effective_title}:{flux_prompt}")

        # 1. Generate clean text-free single-subject background via Cloudflare Flux (unless already shared in this batch)
        used_pixabay_id: Optional[str] = None
        if not (reuse_bg and os.path.exists(bg_path) and os.path.getsize(bg_path) > 5000):
            recent_bg_hashes = {str(it.get("bg_hash") or "") for it in recent_items[-35:] if it.get("bg_hash")}
            recent_pix_ids = {str(it.get("pixabay_id") or "") for it in recent_items[-35:] if it.get("pixabay_id")}
            used_pixabay_id = self._generate_background(
                flux_prompt,
                bg_path,
                theme_style=theme["flux_style"],
                seed_text=effective_title,
                avoid_hashes=recent_bg_hashes,
                avoid_pixabay_ids=recent_pix_ids,
            )

        bg_hash = _file_sha256(bg_path)

        # 2. Crop center band -> exact 16:9 ratio before scaling (prevents vertical squashing)
        raw = Image.open(bg_path).convert("RGBA")
        rw, rh = raw.size
        target_ratio = 16.0 / 9.0
        cur_ratio = rw / max(1, rh)
        if cur_ratio < target_ratio:
            crop_h = int(rw / target_ratio)
            top = (rh - crop_h) // 2
            raw = raw.crop((0, top, rw, top + crop_h))
        elif cur_ratio > target_ratio:
            crop_w = int(rh * target_ratio)
            left = (rw - crop_w) // 2
            raw = raw.crop((left, 0, left + crop_w, rh))

        img = raw.resize((1920, 1080), Image.Resampling.LANCZOS)

        # Boost visual vibrancy and sharp documentary contrast
        rgb_tmp = img.convert("RGB")
        rgb_tmp = ImageEnhance.Color(rgb_tmp).enhance(1.34)
        rgb_tmp = ImageEnhance.Contrast(rgb_tmp).enhance(1.22)
        rgb_tmp = ImageEnhance.Sharpness(rgb_tmp).enhance(1.22)
        img = rgb_tmp.convert("RGBA")

        # Cinematic dark vignette & top-zone gradient backdrop for instant mobile readability
        vr, vg, vb = theme["veil"]
        overlay = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
        draw_ov = ImageDraw.Draw(overlay)
        for y in range(0, 560):
            alpha = int(212 * max(0.0, 1.0 - (y / 560.0) ** 1.35))
            draw_ov.line([(0, y), (1920, y)], fill=(vr, vg, vb, alpha))
        for y in range(880, 1080):
            alpha = int(145 * ((y - 880) / 200.0))
            draw_ov.line([(0, y), (1920, y)], fill=(vr, vg, vb, alpha))
        img = Image.alpha_composite(img, overlay)

        # 3. Render giant high-CTR 2-4 word headline strictly inside center 64% safe bounding box
        # (prevents left/right cropping on both YouTube cards and Facebook square/vertical grids)
        draw = ImageDraw.Draw(img)
        _, font_file = resolve_font_for_language(lang)
        if not os.path.exists(font_file):
            font_file = str(FONT_BLACK_PATH)

        safe_max_w = int(1920 * 0.64)
        font, lines = _wrap_headline_to_safe_box(draw, effective_title, lang, font_file, safe_max_w)

        line_heights = []
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            line_heights.append(bbox[3] - bbox[1])
        line_gap = 26
        y_cursor = 92 if len(lines) == 2 else 145

        for i, line in enumerate(lines):
            bbox = draw.textbbox((0, 0), line, font=font)
            text_w = bbox[2] - bbox[0]
            x = (1920 - text_w) // 2 - bbox[0]
            y = y_cursor

            # Deep ambient drop shadow behind heavy black stroke
            draw.text((x + 7, y + 11), line, font=font, fill=(0, 0, 0, 225), stroke_width=18, stroke_fill=(0, 0, 0, 195))

            color = theme["line1"] if i == 0 else theme["line2"]
            draw.text((x, y), line, font=font, fill=color, stroke_width=16, stroke_fill=(0, 0, 0, 255))

            y_cursor += line_heights[i] + line_gap

        final_rgb = img.convert("RGB")
        final_rgb.save(out_path, "JPEG", quality=95)

        _save_recent_thumbnail({
            "lang": (lang or "en").lower(),
            "hook_text_norm": _norm_hook_text(effective_title),
            "bg_hash": bg_hash,
            "pixabay_id": used_pixabay_id or "",
            "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })

        print(f"[✓] High-CTR Thumbnail generated [{lang.upper()} | {theme['name']}]: {out_path}")
        return out_path

    def _generate_background(
        self,
        prompt: str,
        target_path: str,
        theme_style: str = "",
        seed_text: str = "",
        avoid_hashes: Optional[Set[str]] = None,
        avoid_pixabay_ids: Optional[Set[str]] = None,
    ) -> Optional[str]:
        clean_p = _strip_third_party_watermarks(prompt).replace("abyss", "deep ocean cavern").strip()

        if self.cf_account and self.cf_token and not media_fetcher._flux_exhausted:
            try:
                locked_prompt = (
                    f"authentic high-budget real documentary camera photograph, NASA observatory and field lens realism, "
                    f"ONE single clear massive focal subject with zero clutter, extreme scale contrast, "
                    f"{theme_style or 'dramatic volumetric light against dark deep cobalt shadow sky at top'}, "
                    f"natural optical film texture, ultra crisp 8k photo, full bleed borderless frame, "
                    f"zero CGI, zero 3D render, zero cartoon, zero logos, zero watermarks, zero stock badges, zero typography, "
                    f"strictly no humans, no people, no faces, no portraits, no women, no men, "
                    f"purely inanimate environment, architecture, artifacts, or cosmic scenery: {clean_p}"
                )
                url = f"https://api.cloudflare.com/client/v4/accounts/{self.cf_account}/ai/run/@cf/black-forest-labs/flux-1-schnell"
                body = json.dumps({"prompt": locked_prompt, "steps": 8}).encode("utf-8")
                req = urllib.request.Request(url, data=body, headers={
                    "Authorization": f"Bearer {self.cf_token}",
                    "Content-Type": "application/json"
                })
                with urllib.request.urlopen(req, timeout=35) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    if "result" in data and "image" in data["result"]:
                        img_bytes = base64.b64decode(data["result"]["image"])
                        with open(target_path, "wb") as f:
                            f.write(img_bytes)
                        print("[✓] Flux 8-step authentic documentary thumbnail background generated cleanly!")
                        return None
            except Exception as e:
                print(f"[WARN] Thumbnail Flux background generation failed: {e}")

        if media_fetcher.pixabay_key:
            used_ids = set(avoid_pixabay_ids or set())
            kw = " ".join([w.strip(",.") for w in clean_p.split() if len(w) > 3][:3])
            for q in [kw, "deep space nebula galaxy", "volcano cosmos earth", "ancient ruins night sky"]:
                if not q:
                    continue
                res = media_fetcher._search_pixabay_photo(q, used_ids, 0, is_shorts=False)
                if res and os.path.exists(res[0]):
                    cand_hash = _file_sha256(res[0])
                    if avoid_hashes and cand_hash in avoid_hashes:
                        used_ids.add(str(res[1]))
                        continue
                    shutil.copy(res[0], target_path)
                    print(f"[✓] Thumbnail Pixabay HD fallback photo applied ({q})!")
                    return str(res[1])

        existing = list(TEMP_DIR.glob("scene_*_flux.png")) + list(TEMP_DIR.glob("scene_*_pixabay_*.jpg"))
        for ex in existing:
            if not (avoid_hashes and _file_sha256(str(ex)) in avoid_hashes):
                shutil.copy(str(ex), target_path)
                print("[✓] Thumbnail reused high-res scene frame fallback!")
                return None

        self._procedural_background(target_path, seed_text=seed_text)
        return None

    def _procedural_background(self, target_path: str, seed_text: str = ""):
        theme = _pick_theme(seed_text)
        vr, vg, vb = theme["veil"]
        l1 = theme["line1"][:3]
        img = Image.new("RGB", (1920, 1080), (vr + 6, vg + 10, vb + 14))
        draw = ImageDraw.Draw(img)
        for r in range(600, 0, -10):
            ratio = 1.0 - (r / 600.0)
            c = (
                min(255, int(vr + l1[0] * ratio * 0.38)),
                min(255, int(vg + l1[1] * ratio * 0.38)),
                min(255, int(vb + l1[2] * ratio * 0.38)),
            )
            draw.ellipse([960 - r, 580 - r, 960 + r, 580 + r], fill=c)
        img.save(target_path)


# Singleton instance
thumbnail_gen = ThumbnailGenerator()

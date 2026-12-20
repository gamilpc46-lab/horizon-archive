"""
Horizon Archive - High-CTR Viral Thumbnail Generator Module
Generates ultra-clickable 16:9 thumbnails for Long Documentaries:
- Cloudflare Flux AI (8 steps) creates clean, brand-free 8K cinematic photography
- Pillow renders massive static Black/ExtraBold typography with heavy strokes and auto-width fit.
"""

import os
import json
import base64
import shutil
import urllib.request
from typing import List
from PIL import Image, ImageDraw, ImageFont, ImageEnhance

from engine.config import (
    CLOUDFLARE_ACCOUNT_ID,
    CLOUDFLARE_API_TOKEN,
    FONT_BLACK_PATH,
    OUTPUT_DIR,
    TEMP_DIR,
    resolve_font_for_language,
    sanitize_flux_prompt,
)
from engine.media_fetcher import media_fetcher


def _split_headline_lines(title_text: str, lang: str) -> List[str]:
    clean = (title_text or "THE UNKNOWN").strip()
    lang_lower = (lang or "en").lower()
    if lang_lower not in ["ja", "ko"]:
        clean = clean.upper()

    if lang_lower == "ja" and " " not in clean:
        if len(clean) > 16:
            clean = clean[:16]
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
    if len(words) > 6:
        words = words[:6]
    if len(words) >= 4:
        mid = len(words) // 2
        return [" ".join(words[:mid]), " ".join(words[mid:])]
    if len(words) >= 2 and sum(len(w) for w in words) > 12:
        mid = len(words) // 2
        return [" ".join(words[:mid]), " ".join(words[mid:])]
    return [" ".join(words)]


def _wrap_headline_to_safe_box(draw: ImageDraw.ImageDraw, title_text: str, lang: str, font_file: str, max_width: int) -> tuple:
    """Finds the largest font size & wrapped lines that fit strictly inside max_width without edge clipping."""
    initial_lines = _split_headline_lines(title_text, lang)
    clean = (title_text or "THE UNKNOWN").strip()
    if (lang or "en").lower() not in ["ja", "ko"]:
        clean = clean.upper()
    words = clean.split()

    font_size = 144 if len(initial_lines) == 1 else 130
    best_font = ImageFont.truetype(font_file, font_size)
    best_lines = initial_lines

    while font_size >= 56:
        font = ImageFont.truetype(font_file, font_size)
        # First try preset split lines
        cand_lines = initial_lines
        max_w = max(draw.textbbox((0, 0), ln, font=font)[2] - draw.textbbox((0, 0), ln, font=font)[0] for ln in cand_lines)
        if max_w <= max_width:
            best_font, best_lines = font, cand_lines
            break

        # If spaces exist, try greedy word-wrapping into <= 3 balanced lines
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
            if len(wrapped) <= 3:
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
        Creates a scroll-stopping 1920x1080 YouTube thumbnail with thick static Black/CJK typography
        auto-scaled to stay inside safe frame margins.
        """
        out_path = str(OUTPUT_DIR / output_filename)
        bg_path = str(TEMP_DIR / f"thumb_bg_{lang}.png")

        # 1. Generate clean text-free background via Cloudflare Flux (unless already copied/shared)
        if not (reuse_bg and os.path.exists(bg_path) and os.path.getsize(bg_path) > 5000):
            self._generate_background(flux_prompt, bg_path)

        # 2. Crop center band from 1024x1024 -> exact 16:9 ratio before scaling (prevents vertical squashing!)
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
        rgb_tmp = ImageEnhance.Color(rgb_tmp).enhance(1.32)
        rgb_tmp = ImageEnhance.Contrast(rgb_tmp).enhance(1.20)
        rgb_tmp = ImageEnhance.Sharpness(rgb_tmp).enhance(1.20)
        img = rgb_tmp.convert("RGBA")

        # Cinematic dark vignette & top-zone gradient backdrop for instant mobile readability
        overlay = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
        draw_ov = ImageDraw.Draw(overlay)
        for y in range(0, 560):
            # Strongest dark veil across top 55-420px where headline sits
            alpha = int(205 * max(0.0, 1.0 - (y / 560.0) ** 1.4))
            draw_ov.line([(0, y), (1920, y)], fill=(5, 8, 15, alpha))
        # Subtle bottom edge darken so bottom corners look rich
        for y in range(880, 1080):
            alpha = int(140 * ((y - 880) / 200.0))
            draw_ov.line([(0, y), (1920, y)], fill=(5, 8, 15, alpha))
        img = Image.alpha_composite(img, overlay)

        # 3. Render giant high-CTR headline in center 72% safe bounding box
        # (prevents left/right cropping even when Facebook crops 16:9 covers into feed/grid cards)
        draw = ImageDraw.Draw(img)
        _, font_file = resolve_font_for_language(lang)
        if not os.path.exists(font_file):
            font_file = str(FONT_BLACK_PATH)

        safe_max_w = int(1920 * 0.72)
        font, lines = _wrap_headline_to_safe_box(draw, title_text, lang, font_file, safe_max_w)

        line_heights = []
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            line_heights.append(bbox[3] - bbox[1])
        line_gap = 28
        y_cursor = 95 if len(lines) == 2 else 140

        for i, line in enumerate(lines):
            bbox = draw.textbbox((0, 0), line, font=font)
            text_w = bbox[2] - bbox[0]
            x = (1920 - text_w) // 2 - bbox[0]
            y = y_cursor

            # Soft deep ambient drop shadow behind stroke
            draw.text((x + 6, y + 10), line, font=font, fill=(0, 0, 0, 210), stroke_width=16, stroke_fill=(0, 0, 0, 180))

            # Line 1: Vivid Electric Gold (#FFE600) | Line 2: Pure Crisp White (#FFFFFF)
            color = (255, 230, 0, 255) if i == 0 else (255, 255, 255, 255)
            draw.text((x, y), line, font=font, fill=color, stroke_width=14, stroke_fill=(0, 0, 0, 255))

            y_cursor += line_heights[i] + line_gap

        final_rgb = img.convert("RGB")
        final_rgb.save(out_path, "JPEG", quality=95)
        print(f"[✓] High-CTR Thumbnail generated [{lang.upper()}]: {out_path}")
        return out_path

    def _generate_background(self, prompt: str, target_path: str):
        clean_p = sanitize_flux_prompt(prompt).replace("abyss", "deep ocean cavern").strip()

        if self.cf_account and self.cf_token and not media_fetcher._flux_exhausted:
            try:
                locked_prompt = (
                    f"authentic high-budget real documentary camera photograph, NASA observatory and field lens realism, "
                    f"extreme scale contrast, dramatic volumetric light against dark deep cobalt shadow sky at top, "
                    f"natural optical film texture, ultra crisp 8k photo, full bleed borderless frame, "
                    f"zero CGI, zero 3D render, zero cartoon, zero logos, zero watermarks, zero typography, "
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
                        return
            except Exception as e:
                print(f"[WARN] Thumbnail Flux background generation failed: {e}")

        # Fallback 1: Fetch real landscape HD photography from Pixabay (never a flat blue circle!)
        if media_fetcher.pixabay_key:
            used_ids = set()
            kw = " ".join([w.strip(",.") for w in clean_p.split() if len(w) > 3][:3])
            for q in [kw, "deep space nebula galaxy", "volcano cosmos earth"]:
                if not q:
                    continue
                res = media_fetcher._search_pixabay_photo(q, used_ids, 0, is_shorts=False)
                if res and os.path.exists(res[0]):
                    shutil.copy(res[0], target_path)
                    print(f"[✓] Thumbnail Pixabay HD fallback photo applied ({q})!")
                    return

        # Fallback 2: Reuse any real scene frame already on disk before procedural backup
        existing = list(TEMP_DIR.glob("scene_*_flux.png")) + list(TEMP_DIR.glob("scene_*_pixabay_*.jpg"))
        if existing:
            shutil.copy(str(existing[0]), target_path)
            print("[✓] Thumbnail reused high-res scene frame fallback!")
            return

        self._procedural_background(target_path)

    def _procedural_background(self, target_path: str):
        img = Image.new("RGB", (1920, 1080), (10, 16, 28))
        draw = ImageDraw.Draw(img)
        for r in range(600, 0, -10):
            alpha = int((1.0 - (r / 600.0)) * 75)
            draw.ellipse([960 - r, 580 - r, 960 + r, 580 + r], fill=(15, 50, alpha + 70))
        img.save(target_path)


# Singleton instance
thumbnail_gen = ThumbnailGenerator()

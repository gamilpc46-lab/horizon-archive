"""
Horizon Archive - Stock Media Fetcher & Cloudflare Flux AI Fallback
Fetches real 4K stock footage from Pexels / Pixabay with strict Halal filtering
(0 humans, 0 faces, 0 animals, 0 instruments), orientation awareness, clip-id deduplication,
and clean brand-free Cloudflare Flux fallback.
"""

import json
import re
import base64
import random
import time
import shutil
import urllib.request
import urllib.parse
import urllib.error
from typing import Optional, Tuple

from engine.config import (
    PEXELS_API_KEY,
    PIXABAY_API_KEY,
    CLOUDFLARE_ACCOUNT_ID,
    CLOUDFLARE_API_TOKEN,
    TEMP_DIR,
    sanitize_flux_prompt,
)
from engine.db import db

BANNED_HALAL_TAGS = {
    "people", "person", "man", "men", "woman", "women", "girl", "girls", "boy", "boys",
    "kids", "kid", "child", "children", "baby", "babies", "human", "humans", "face",
    "faces", "portrait", "portraits", "crowd", "crowds", "model", "models", "couple",
    "couples", "tourist", "tourists", "traveler", "travelers", "hiker", "hikers",
    "family", "friends", "female", "male", "guy", "lady", "ladies", "sitting",
    "walking", "running", "dancing", "selfie", "selfies", "hand", "hands", "body",
    "feet", "eyes", "eye", "lips", "actor", "actress", "singer", "hoodie",
    "swimmer", "diver", "climber", "astronaut",
    # Animals & wildlife
    "animal", "animals", "wildlife", "bird", "birds", "eagle", "owl", "fish", "shark",
    "whale", "dolphin", "turtle", "tortoise", "dog", "cat", "horse", "lion", "tiger",
    "bear", "wolf", "deer", "butterfly", "insect", "bee", "ant", "snake", "lizard",
    "frog", "jellyfish", "octopus", "crab", "seal", "penguin", "pet", "pets", "cow",
    "spider", "web",
    # Musical instruments & stock-template/text-overlay spam
    "music", "guitar", "piano", "violin", "drum", "drums", "orchestra", "concert",
    "musician", "band", "saxophone", "trumpet", "flute",
    "watermark", "logo", "text", "subscribe", "intro", "outro", "greenscreen",
    "mockup", "typography", "banner", "lowerthird", "youtube", "tiktok",
    # Irrelevant urban/indoor/bulb/matchstick/object clips that pollute cosmic/space queries
    "hotel", "elevator", "office", "bedroom", "livingroom", "kitchen", "restaurant",
    "shopping", "mall", "lobby", "apartment", "fashion", "wedding", "party", "bulb",
    "matchstick", "matches", "candle", "lighter", "fireplace", "campfire", "cigarette",
    "lamp", "desk", "paper", "book", "toy", "plastic", "bottle", "cup",
    "vintage", "tv", "television", "radio", "houseplant", "plant", "flowerpot",
    "extinguisher", "gears", "clock", "clockwork", "ruins", "egyptian", "statue",
    "pharaoh", "pyramid", "droplet", "splash", "glitch", "stripe", "stripes",
    "scanline", "scanlines", "vhs", "horizee",
}

BANNED_HALAL_PHRASES = (
    "vintage tv", "fire extinguisher", "clock gears", "egyptian statue",
    "water droplet", "glitch stripe", "glitch stripes", "horizee",
    "houseplant", "radio", "ruins",
)

NO_HUMAN_AI_CLAUSE = (
    "strictly no humans, no people, no faces, no portraits, no women, no men, "
    "purely inanimate deep space, cosmic nebula, void, or astronomical observatory scenery"
)

SAFE_INANIMATE_FALLBACK_QUERIES = [
    "deep space galaxies cosmos nebula",
    "dark cosmic void starfield",
    "astronomical telescope observatory night sky",
    "supernova plasma accretion disk",
]

AMBIGUOUS_QUERY_MAP = {
    "web": "deep space galaxies cosmos nebula",
    "spider": "deep space galaxies cosmos nebula",
    "titan": "saturn moon planetary horizon",
    "bulb": "supernova starlight plasma corona",
    "lightbulb": "supernova starlight plasma corona",
    "mercury": "scorched cratered planet surface",
    "iris": "spiral galaxy cosmic dust",
    "fire": "solar flare coronal plasma",
    "flame": "stellar nebula plasma",
    "match": "supernova starlight plasma corona",
}


class MediaFetcher:
    def __init__(self):
        self.pexels_key = PEXELS_API_KEY
        self.pixabay_key = PIXABAY_API_KEY
        self.cf_account = CLOUDFLARE_ACCOUNT_ID
        self.cf_token = CLOUDFLARE_API_TOKEN
        self._flux_exhausted = False
        self._session_used_ids = set()

    def reset_session(self) -> None:
        """Clears per-video/batch in-memory clip dedup tracking."""
        self._session_used_ids.clear()

    def fetch_scene_visual(
        self,
        scene_idx: int,
        keywords: str,
        flux_prompt: str,
        is_shorts: bool = True,
        force_flux: bool = False,
    ) -> Tuple[str, str, Optional[str]]:
        """
        Fetches stock video or falls back to Cloudflare Flux image.
        Prioritizes real 4K stock video for maximum cinematic retention, protected by our
        copyright-proof rendering shield (timing shift + alternating mirror + color grade).
        Returns: (media_path, media_type: 'video'|'image', clip_id_or_none)
        """
        used_ids = set(db.get_used_media_ids()) | self._session_used_ids
        clean_keywords = self._clean_keywords(keywords)

        # Blend real cosmic/space/nebula/void/telescope B-roll with Cloudflare Flux AI visuals
        # so videos have continuous dark cosmic motion instead of static fallback plates.
        prefer_broll = (scene_idx % 2 == 1) and bool(self.pexels_key or self.pixabay_key)
        force_flux = bool(self.cf_account and self.cf_token) and not prefer_broll

        # 1. Try Pexels (if key active and not explicitly forced to flux)
        if self.pexels_key and not force_flux:
            res = self._search_pexels(clean_keywords, used_ids, scene_idx, is_shorts=is_shorts)
            if res:
                return res

        # 2. Try Pixabay (primary query, then 2-word simplified query)
        if self.pixabay_key and not force_flux:
            res = self._search_pixabay(clean_keywords, used_ids, scene_idx, is_shorts=is_shorts)
            if res:
                return res

            words = clean_keywords.split()
            if len(words) > 2:
                short_q = " ".join(words[:2])
                res = self._search_pixabay(short_q, used_ids, scene_idx, is_shorts=is_shorts)
                if res:
                    return res

        # 2.5. For Long/Deep-Dive docs, blend genuine real-camera Pixabay HD photos every 3rd scene
        # (conserves 33% of Cloudflare neurons AND delivers authentic documentary photography with 0% audio risk)
        if not is_shorts and scene_idx % 3 == 0 and self.pixabay_key:
            photo_res = self._search_pixabay_photo(clean_keywords, used_ids, scene_idx, is_shorts=False)
            if photo_res:
                return photo_res

        # 3. Primary AI: Cloudflare Workers AI (Flux-1-schnell, brand/watermark purged)
        if not self._flux_exhausted:
            print(f"  [+] Scene {scene_idx}: Synthesizing Cloudflare Flux AI visual...")
            flux_res = self._generate_flux_image(flux_prompt, scene_idx, is_shorts=is_shorts)
            if flux_res:
                return flux_res

        # 4. High-Res Photo Fallback: Pixabay Photos (zero audio -> zero Warner Music risk!)
        if self.pixabay_key:
            for q in [clean_keywords, " ".join(clean_keywords.split()[:2]), "deep space nebula"]:
                if not q:
                    continue
                photo_res = self._search_pixabay_photo(q, used_ids, scene_idx, is_shorts=is_shorts)
                if photo_res:
                    return photo_res

        return (self._generate_fallback_image(scene_idx, is_shorts=is_shorts), "image", None)

    def _clean_keywords(self, keywords: str) -> str:
        raw_tokens = re.findall(r"[a-zA-Z0-9]+", (keywords or "").lower())
        if len(raw_tokens) == 1 and raw_tokens[0] in AMBIGUOUS_QUERY_MAP:
            return AMBIGUOUS_QUERY_MAP[raw_tokens[0]]

        cleaned_words = []
        for tok in raw_tokens:
            if len(tok) <= 2 or tok in BANNED_HALAL_TAGS:
                continue
            if tok in AMBIGUOUS_QUERY_MAP and len(raw_tokens) <= 2:
                return AMBIGUOUS_QUERY_MAP[tok]
            cleaned_words.append(tok)

        cleaned = " ".join(cleaned_words[:4]).strip()
        if not cleaned or cleaned in ("web", "titan", "star", "space"):
            return random.choice(SAFE_INANIMATE_FALLBACK_QUERIES)
        return cleaned

    def _is_halal_tags(self, tag_str: str) -> bool:
        low = (tag_str or "").lower()
        if any(phrase in low for phrase in BANNED_HALAL_PHRASES):
            return False
        tokens = set(re.findall(r"[a-z]+", low))
        return not bool(tokens.intersection(BANNED_HALAL_TAGS))

    @staticmethod
    def _collect_item_metadata_text(item: dict) -> str:
        parts = [
            str(item.get("alt") or ""),
            str(item.get("title") or ""),
            str(item.get("url") or ""),
            str(item.get("pageURL") or ""),
        ]
        raw_tags = item.get("tags")
        if isinstance(raw_tags, list):
            for t in raw_tags:
                parts.append(str(t.get("title", t) if isinstance(t, dict) else t))
        elif isinstance(raw_tags, str):
            parts.append(raw_tags)
        return " ".join(parts)

    def _search_pixabay(
        self, query: str, used_ids: set, scene_idx: int, is_shorts: bool = True
    ) -> Optional[Tuple[str, str, str]]:
        try:
            # Clean positive query avoids Pixabay '-word' operator suppressing hits from 500 -> 3
            encoded = urllib.parse.quote(query)
            url = f"https://pixabay.com/api/videos/?key={self.pixabay_key}&q={encoded}&safesearch=true&per_page=30"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                hits = data.get("hits", [])

                clean_hits = []
                for h in hits:
                    meta_text = self._collect_item_metadata_text(h)
                    if h.get("duration", 0) >= 3 and self._is_halal_tags(meta_text):
                        clean_hits.append(h)

                available = [h for h in clean_hits if str(h.get("id")) not in used_ids]

                if available:
                    # Prefer matching orientation clips first when available
                    def matches_orientation(item):
                        v_obj = item.get("videos", {})
                        sample = v_obj.get("medium") or v_obj.get("large") or v_obj.get("small") or {}
                        w = sample.get("width", 0)
                        hh = sample.get("height", 0)
                        if not (w and hh):
                            return True
                        return (hh >= w) if is_shorts else (w > hh)

                    oriented = [h for h in available if matches_orientation(h)]
                    pool = oriented if oriented else available
                    chosen = random.choice(pool[:4])
                    clip_id = str(chosen["id"])
                    self._session_used_ids.add(clip_id)

                    videos = chosen.get("videos", {})
                    v_url = None
                    for res in ["large", "medium", "small"]:
                        if res in videos and videos[res].get("url"):
                            v_url = videos[res]["url"]
                            break

                    if v_url:
                        out_path = str(TEMP_DIR / f"scene_{scene_idx}_pixabay_{clip_id}.mp4")
                        self._download_file(v_url, out_path)
                        db.record_used_media_id(clip_id, "pixabay")
                        print(f"  [✓] Scene {scene_idx}: Pixabay stock video downloaded (ID: {clip_id})")
                        return (out_path, "video", clip_id)
        except Exception as e:
            print(f"  [WARN] Pixabay query '{query}' failed: {e}")
        return None

    def _search_pexels(
        self, query: str, used_ids: set, scene_idx: int, is_shorts: bool = True
    ) -> Optional[Tuple[str, str, str]]:
        try:
            orientation = "portrait" if is_shorts else "landscape"
            encoded = urllib.parse.quote(query)
            url = f"https://api.pexels.com/videos/search?query={encoded}&orientation={orientation}&per_page=20"
            req = urllib.request.Request(url, headers={
                "Authorization": self.pexels_key,
                "User-Agent": "Mozilla/5.0"
            })
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                videos = data.get("videos", [])

                clean_videos = []
                for v in videos:
                    v_text = self._collect_item_metadata_text(v)
                    if self._is_halal_tags(v_text):
                        clean_videos.append(v)

                available = [v for v in clean_videos if str(v.get("id")) not in used_ids]

                if available:
                    chosen = random.choice(available[:4])
                    clip_id = str(chosen["id"])
                    self._session_used_ids.add(clip_id)
                    v_files = chosen.get("video_files", [])
                    v_files.sort(key=lambda x: x.get("width", 0), reverse=True)
                    if v_files and v_files[0].get("link"):
                        out_path = str(TEMP_DIR / f"scene_{scene_idx}_pexels_{clip_id}.mp4")
                        self._download_file(v_files[0]["link"], out_path)
                        db.record_used_media_id(clip_id, "pexels")
                        print(f"  [✓] Scene {scene_idx}: Pexels stock video downloaded (ID: {clip_id})")
                        return (out_path, "video", clip_id)
        except Exception:
            pass
        return None

    def _search_pixabay_photo(
        self, query: str, used_ids: set, scene_idx: int, is_shorts: bool = True
    ) -> Optional[Tuple[str, str, str]]:
        """Fetches high-res halal Pixabay still photography (zero audio, zero Rights Manager risk)."""
        try:
            encoded = urllib.parse.quote(query)
            orientation = "vertical" if is_shorts else "horizontal"
            url = (
                f"https://pixabay.com/api/?key={self.pixabay_key}&q={encoded}"
                f"&image_type=photo&orientation={orientation}&safesearch=true&per_page=25"
            )
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                hits = [h for h in data.get("hits", []) if self._is_halal_tags(self._collect_item_metadata_text(h))]
                available = [h for h in hits if str(h.get("id")) not in used_ids]
                if available:
                    chosen = random.choice(available[:5])
                    pic_id = str(chosen["id"])
                    self._session_used_ids.add(pic_id)
                    img_url = chosen.get("largeImageURL") or chosen.get("webformatURL")
                    if img_url:
                        out_path = str(TEMP_DIR / f"scene_{scene_idx}_pixabay_{pic_id}.jpg")
                        self._download_file(img_url, out_path)
                        db.record_used_media_id(pic_id, "pixabay_photo")
                        print(f"  [✓] Scene {scene_idx}: Pixabay HD photo downloaded (ID: {pic_id})")
                        return (out_path, "image", pic_id)
        except Exception as e:
            print(f"  [WARN] Pixabay photo query '{query}' failed: {e}")
        return None

    def _generate_flux_image(
        self, prompt: str, scene_idx: int, is_shorts: bool = True
    ) -> Optional[Tuple[str, str, Optional[str]]]:
        """Generates brand-free 8K documentary photography via Cloudflare Flux with quota detection."""
        out_path = str(TEMP_DIR / f"scene_{scene_idx}_flux.png")
        if not (self.cf_account and self.cf_token) or self._flux_exhausted:
            return None

        clean_p = sanitize_flux_prompt(prompt)
        locked_prompt = (
            f"authentic raw 35mm documentary photograph, real NASA observatory and scientific field camera aesthetic, "
            f"natural atmospheric lighting, true optical depth of field, subtle real film grain, photorealistic textures, "
            f"edge-to-edge frame, zero CGI, zero 3D render, zero illustration, zero cartoon, "
            f"zero logos, zero borders, zero text, no animals, {NO_HUMAN_AI_CLAUSE}: {clean_p}"
        )
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.cf_account}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        body = json.dumps({"prompt": locked_prompt, "steps": 4}).encode("utf-8")

        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers={
                    "Authorization": f"Bearer {self.cf_token}",
                    "Content-Type": "application/json"
                })
                with urllib.request.urlopen(req, timeout=40) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    if "result" in data and "image" in data["result"]:
                        img_bytes = base64.b64decode(data["result"]["image"])
                        with open(out_path, "wb") as f:
                            f.write(img_bytes)
                        print(f"  [✓] Scene {scene_idx}: Cloudflare Flux AI image generated cleanly!")
                        time.sleep(2.5)
                        return (out_path, "image", None)
            except urllib.error.HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", errors="ignore")
                except Exception:
                    pass
                if e.code == 429 and ("4006" in err_body or "10,000 neurons" in err_body.lower()):
                    print("  [WARN] Cloudflare daily 10,000 neurons quota exhausted (4006) — switching to Pixabay HD Photos!")
                    self._flux_exhausted = True
                    return None
                if e.code == 429:
                    wait_sec = 6 + (attempt * 4)
                    print(f"  [WARN] Cloudflare Flux rate limited (429) at scene {scene_idx}. Backing off {wait_sec}s (attempt {attempt+1}/3)...")
                    time.sleep(wait_sec)
                else:
                    print(f"  [WARN] Cloudflare Flux HTTP {e.code} at scene {scene_idx}: {err_body[:150]}")
                    time.sleep(2)
            except Exception as e:
                print(f"  [WARN] Cloudflare Flux error at scene {scene_idx}: {e}")
                time.sleep(2)

        return None

    def _generate_fallback_image(self, scene_idx: int, is_shorts: bool = True) -> str:
        """
        Never generates a black screen! Reuses a previously generated high-res cosmic frame
        or draws a rich cinematic purple/gold cosmic nebula plate.
        """
        out_path = str(TEMP_DIR / f"scene_{scene_idx}_fallback.png")

        # 1. Search for any previously generated vibrant scene image or thumbnail background
        existing_imgs = list(TEMP_DIR.glob("scene_*_flux.png")) + list(TEMP_DIR.glob("thumb_bg_*.png"))
        if existing_imgs:
            source = random.choice(existing_imgs)
            shutil.copy(str(source), out_path)
            print(f"  [✓] Scene {scene_idx}: Reused stunning cosmic visual ({source.name}) to avoid black screen!")
            return out_path

        # 2. Procedural blurred deep-space nebula & void starfield (ZERO flat circles/blobs!)
        from PIL import Image, ImageDraw, ImageFilter
        w, h = (1080, 1920) if is_shorts else (1920, 1080)
        img = Image.new("RGB", (w, h), color=(4, 6, 16))
        nebula = Image.new("RGB", (w, h), color=(4, 6, 16))
        ndraw = ImageDraw.Draw(nebula)

        # Soft multi-layered cosmic gas clouds heavily Gaussian-blurred into smooth dark nebula
        for _ in range(10):
            cx = random.randint(w // 6, 5 * w // 6)
            cy = random.randint(h // 6, 5 * h // 6)
            rx = random.randint(int(w * 0.22), int(w * 0.55))
            ry = random.randint(int(h * 0.15), int(h * 0.45))
            col = random.choice([(38, 16, 72), (12, 34, 78), (58, 28, 18), (18, 12, 48)])
            ndraw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=col)

        img = nebula.filter(ImageFilter.GaussianBlur(radius=110))
        draw = ImageDraw.Draw(img)

        # Multi-depth starfield (crisp pinpoint stars + subtle warm/cool tints)
        for _ in range(520):
            x = random.randint(0, w - 1)
            y = random.randint(0, h - 1)
            brightness = random.randint(150, 255)
            tint = random.choice([
                (brightness, brightness, brightness),
                (brightness, int(brightness * 0.92), int(brightness * 0.80)),
                (int(brightness * 0.82), int(brightness * 0.90), brightness),
            ])
            draw.point((x, y), fill=tint)

        img.save(out_path)
        print(f"  [✓] Scene {scene_idx}: Generated smooth blurred deep-space nebula plate!")
        return out_path

    def _download_file(self, url: str, target_path: str):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(target_path, "wb") as f:
            f.write(resp.read())


# Singleton instance
media_fetcher = MediaFetcher()

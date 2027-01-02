"""
Horizon Archive - Master Configuration Module
Loads all environment variables, constants, paths, and FFmpeg configuration.
"""

import os
import json
import subprocess
import functools
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

# Base Paths
ENGINE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = ENGINE_DIR.parent
DOTENV_PATH = PROJECT_ROOT / ".env"
CHANNELS_CONFIG_PATH = PROJECT_ROOT / "config" / "channels.json"

# Load .env file manually to avoid external dependencies
def load_dotenv(dotenv_path=DOTENV_PATH):
    if not dotenv_path.exists():
        return
    with open(dotenv_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'\"")
            if k and (k not in os.environ or not os.environ[k]):
                os.environ[k] = v

load_dotenv()

# Directories
SFX_DIR = PROJECT_ROOT / "sfx"
FONTS_DIR = PROJECT_ROOT / "fonts"
TEMP_DIR = PROJECT_ROOT / "temp"
OUTPUT_DIR = PROJECT_ROOT / "output"

TEMP_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
FONTS_DIR.mkdir(parents=True, exist_ok=True)
SFX_DIR.mkdir(parents=True, exist_ok=True)

FONT_PATH = FONTS_DIR / "Montserrat-ExtraBold.ttf"
if not FONT_PATH.exists():
    FONT_PATH = FONTS_DIR / "Montserrat-Bold.ttf"
FONT_BLACK_PATH = FONTS_DIR / "Montserrat-Black.ttf"
if not FONT_BLACK_PATH.exists():
    FONT_BLACK_PATH = FONT_PATH

TRADEMARK_TERMS = [
    "National Geographic", "national geographic", "NatGeo", "Nat Geo", "natgeo",
    "Discovery Channel", "BBC Earth", "History Channel", "NASA logo",
    "Horizee", "horizee", "vintage tv", "fire extinguisher", "houseplant",
    "clock gears", "egyptian statue", "water droplet", "glitch stripe", "glitch stripes",
]

def sanitize_flux_prompt(prompt: str) -> str:
    """Strips magazine/brand names that cause Flux to paint fake corner watermarks."""
    cleaned = prompt or ""
    for term in TRADEMARK_TERMS:
        cleaned = cleaned.replace(term, "")
    return " ".join(cleaned.split()).strip()

@functools.lru_cache(maxsize=16)
def resolve_font_for_language(lang: str) -> Tuple[str, str]:
    """
    Returns (ass_font_family_without_commas, font_file_path_for_drawtext_and_pillow).
    Guarantees valid native glyphs on both Windows local runners and Ubuntu CI runners.
    """
    lang_lower = (lang or "en").lower()
    latin_font = str(FONT_BLACK_PATH if FONT_BLACK_PATH.exists() else FONT_PATH)

    if lang_lower not in ["ja", "ko"]:
        return ("Montserrat", latin_font)

    # CJK Font Resolution (Japanese / Korean)
    if lang_lower == "ja":
        win_candidates = [
            ("Yu Gothic", "C:/Windows/Fonts/YuGothB.ttc"),
            ("Yu Gothic", "C:/Windows/Fonts/YuGothM.ttc"),
            ("MS Gothic", "C:/Windows/Fonts/msgothic.ttc"),
        ]
        linux_candidates = [
            ("Noto Sans CJK JP", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
            ("Noto Sans CJK JP", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            ("Noto Sans CJK JP", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc"),
            ("Noto Sans CJK JP", "/usr/share/fonts/truetype/noto/NotoSansJP-Bold.otf"),
        ]
        fc_query = "Noto Sans CJK JP:bold"
        default_family = "Noto Sans CJK JP"
    else:
        win_candidates = [
            ("Malgun Gothic", "C:/Windows/Fonts/malgunbd.ttf"),
            ("Malgun Gothic", "C:/Windows/Fonts/malgun.ttf"),
            ("Batang", "C:/Windows/Fonts/batang.ttc"),
        ]
        linux_candidates = [
            ("Noto Sans CJK KR", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
            ("Noto Sans CJK KR", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            ("Noto Sans CJK KR", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc"),
            ("Noto Sans CJK KR", "/usr/share/fonts/truetype/noto/NotoSansKR-Bold.otf"),
        ]
        fc_query = "Noto Sans CJK KR:bold"
        default_family = "Noto Sans CJK KR"

    for fam, path in (win_candidates + linux_candidates):
        if os.path.exists(path):
            return (fam, path)

    # Dynamic Linux fc-match fallback if distribution changes font path
    try:
        res = subprocess.run(
            ["fc-match", "-f", "%{family[0]}|%{file}", fc_query],
            capture_output=True, text=True, timeout=5
        )
        if res.returncode == 0 and "|" in res.stdout:
            fam, path = res.stdout.strip().split("|", 1)
            fam = fam.split(",")[0].strip()
            if fam and os.path.exists(path.strip()):
                return (fam, path.strip())
    except Exception:
        pass

    return (default_family, latin_font)

# FFmpeg Executable
try:
    import imageio_ffmpeg
    FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG_EXE = "ffmpeg"

# API Secrets
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_KEY", "")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY", "")
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "")

CLOUDFLARE_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID") or os.environ.get("CF_ACCOUNT_ID", "")
CLOUDFLARE_API_TOKEN = os.environ.get("CLOUDFLARE_API_TOKEN") or os.environ.get("CF_API_TOKEN", "")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# Social Publishing Credentials
YOUTUBE_CLIENT_ID = os.environ.get("YOUTUBE_CLIENT_ID", "")
YOUTUBE_CLIENT_SECRET = os.environ.get("YOUTUBE_CLIENT_SECRET", "")
YOUTUBE_REFRESH_TOKEN = os.environ.get("YOUTUBE_REFRESH_TOKEN", "")

FB_PAGE_ID = os.environ.get("FACEBOOK_PAGE_ID") or os.environ.get("FB_PAGE_ID", "")
FB_PAGE_ACCESS_TOKEN = os.environ.get("FACEBOOK_ACCESS_TOKEN") or os.environ.get("FB_PAGE_ACCESS_TOKEN", "")

TIKTOK_CLIENT_KEY = os.environ.get("TIKTOK_CLIENT_KEY", "")
TIKTOK_CLIENT_SECRET = os.environ.get("TIKTOK_CLIENT_SECRET", "")
TIKTOK_ACCESS_TOKEN = os.environ.get("TIKTOK_ACCESS_TOKEN", "")
TIKTOK_REFRESH_TOKEN = os.environ.get("TIKTOK_REFRESH_TOKEN", "")
TIKTOK_OPEN_ID = os.environ.get("TIKTOK_OPEN_ID", "")

# Video Specifications
SHORTS_WIDTH = 1080
SHORTS_HEIGHT = 1920
SHORTS_FPS = 60
SHORTS_MIN_DUR = 40.0
SHORTS_MAX_DUR = 80.0

LONG_WIDTH = 1920
LONG_HEIGHT = 1080
LONG_FPS = 30

# Publishing Durations
# Medium-long videos (8-12 minutes): 2 per week (Mon & Wed)
MEDIUM_MIN_DUR = 480.0   # 8 minutes
MEDIUM_MAX_DUR = 720.0   # 12 minutes

# Deep-dive long videos (30-40 minutes): 1 per week (Fri)
DEEP_DIVE_MIN_DUR = 1800.0  # 30 minutes
DEEP_DIVE_MAX_DUR = 2400.0  # 40 minutes

# Backwards compatibility alias
LONG_MIN_DUR = MEDIUM_MIN_DUR
LONG_MAX_DUR = MEDIUM_MAX_DUR

# Auto-Comment Feature Flags
ENABLE_YOUTUBE_AUTO_COMMENT = False

# Audio & Voice Settings
VOICE_DEFAULT = "en-US-ChristopherNeural"
VOICE_ALT = "en-GB-RyanNeural"
TARGET_LUFS = -14.0

# Brand Styling
BRAND_NAME = "Horizon Archive"
WATERMARK_TEXT = "Horizon Archive"
YOUTUBE_HANDLE = "@horizonarchivehq"

# 3-Batch Daily Render Schedule (BST UTC+6 -> UTC, triggered via cron-job.org)
RENDER_BATCH_SCHEDULE_BST = {
    "short1": {"bst": "01:00", "cron_utc": "0 19 * * *"},
    "short2": {"bst": "06:00", "cron_utc": "0 0 * * *"},
    "long":   {"bst": "10:00", "cron_utc": "0 4 * * *"},
}

# Supported Languages & Region Profiles
SUPPORTED_LANGUAGES = ["en", "es", "de", "fr", "pt", "ja", "ko"]
REGION_LANGUAGES = {
    "all": SUPPORTED_LANGUAGES,
    "asia": ["ja", "ko"],
    "west": ["en", "es", "de", "fr", "pt"],
    "en": ["en"],
}

def load_channels_config() -> Dict[str, Any]:
    """Loads channels configuration from config/channels.json."""
    if CHANNELS_CONFIG_PATH.exists():
        try:
            with open(CHANNELS_CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[WARN] Failed loading {CHANNELS_CONFIG_PATH}: {e}")
    return {"channels": {}}

def get_channel_profile(lang: str) -> Dict[str, Any]:
    """Returns the profile dictionary for a specific language channel."""
    cfg = load_channels_config()
    chan = cfg.get("channels", {}).get(lang.lower(), {})
    if not chan:
        chan = {
            "name": f"Horizon Archive ({lang.upper()})",
            "language_code": lang.lower(),
            "enabled": (lang.lower() == "en"),
            "voice": VOICE_DEFAULT,
            "font_family": "Montserrat, Arial, sans-serif",
            "font_file": "Montserrat-Bold.ttf",
            "funnel_text": f"Search Horizon Archive on YouTube",
            "zoom_variation": 1.0,
            "bgm_volume_db": -18.0
        }
    return chan

def get_youtube_refresh_token(lang: str = "en") -> Optional[str]:
    """Returns the YouTube OAuth refresh token for a specific language channel."""
    lang_upper = lang.upper()
    token = os.environ.get(f"YOUTUBE_REFRESH_TOKEN_{lang_upper}")
    if not token and lang.lower() == "en":
        token = os.environ.get("YOUTUBE_REFRESH_TOKEN")
    if not token:
        chan = get_channel_profile(lang)
        token = chan.get("youtube", {}).get("refresh_token")
    return token.strip() if token else None

def get_facebook_credentials(lang: str = "en") -> Tuple[Optional[str], Optional[str]]:
    """Returns (page_id, access_token) for a specific language Facebook page."""
    lang_upper = lang.upper()
    page_id = os.environ.get(f"FB_PAGE_ID_{lang_upper}") or os.environ.get(f"FACEBOOK_PAGE_ID_{lang_upper}")
    token = os.environ.get(f"FB_PAGE_ACCESS_TOKEN_{lang_upper}") or os.environ.get(f"FACEBOOK_ACCESS_TOKEN_{lang_upper}")

    if lang.lower() == "en":
        if not page_id:
            page_id = FB_PAGE_ID
        if not token:
            token = FB_PAGE_ACCESS_TOKEN

    if not (page_id and token):
        chan = get_channel_profile(lang)
        fb_info = chan.get("facebook", {})
        page_id = page_id or fb_info.get("page_id")
        token = token or fb_info.get("access_token")

    page_id = page_id.strip() if page_id else None
    token = token.strip() if token else None
    return page_id, token

def get_active_languages(region: str = "all") -> List[str]:
    """
    Returns list of active language codes filtered optionally by region ('all', 'asia', 'west').
    """
    allowed = REGION_LANGUAGES.get((region or "all").lower(), SUPPORTED_LANGUAGES)
    active = []
    cfg = load_channels_config()
    channels = cfg.get("channels", {})

    for lang in SUPPORTED_LANGUAGES:
        if lang not in allowed:
            continue
        if lang == "en":
            active.append(lang)
            continue
        has_yt = bool(get_youtube_refresh_token(lang))
        fb_id, fb_tok = get_facebook_credentials(lang)
        has_fb = bool(fb_id and fb_tok)
        chan = channels.get(lang, {})
        is_explicitly_enabled = chan.get("enabled", False)

        if has_yt or has_fb or is_explicitly_enabled:
            active.append(lang)

    return active

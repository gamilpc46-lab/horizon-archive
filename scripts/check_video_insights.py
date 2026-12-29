"""Verify debug_token (exp=0, read_insights) and live HTTP 200 video_insights across all 7 FB pages."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests
from dotenv import load_dotenv

load_dotenv(ROOT / ".env", override=True)

from engine.config import SUPPORTED_LANGUAGES, get_facebook_credentials
from engine.publisher import publisher


def main() -> int:
    app_id = os.getenv("FB_APP_ID", "").strip()
    app_secret = os.getenv("FB_APP_SECRET", "").strip()
    app_token = f"{app_id}|{app_secret}" if app_id and app_secret else ""

    all_ok = True
    for lang in SUPPORTED_LANGUAGES:
        page_id, fb_token = get_facebook_credentials(lang)
        if not page_id or not fb_token:
            print(f"[FAIL] {lang.upper()}: Missing page_id or token")
            all_ok = False
            continue

        # 1. debug_token check (never print tokens)
        token_status = "skip"
        if app_token:
            dbg = requests.get(
                "https://graph.facebook.com/v21.0/debug_token",
                params={"input_token": fb_token, "access_token": app_token},
                timeout=15,
            )
            dbg_data = dbg.json().get("data", {}) if dbg.ok else {}
            scopes = dbg_data.get("scopes", [])
            is_valid = dbg_data.get("is_valid")
            exp = dbg_data.get("expires_at")
            has_ri = "read_insights" in scopes
            token_status = f"valid={is_valid} exp={exp} read_insights={has_ri}"
            if not (is_valid and exp == 0 and has_ri):
                all_ok = False

        # 2. Fetch latest published video on the page
        vids_resp = requests.get(
            f"https://graph.facebook.com/v21.0/{page_id}/videos",
            params={"fields": "id,title,created_time", "limit": 1, "access_token": fb_token},
            timeout=20,
        )
        if vids_resp.status_code != 200:
            print(f"[FAIL] {lang.upper()} ({page_id}): {token_status} | videos list HTTP {vids_resp.status_code}")
            all_ok = False
            continue

        videos = vids_resp.json().get("data", [])
        if not videos:
            print(f"[WARN] {lang.upper()} ({page_id}): {token_status} | no videos found on page")
            continue

        vid_id = videos[0]["id"]
        res = publisher.fetch_fb_video_insights(vid_id, lang=lang)
        if res.get("ok") and res.get("status_code") == 200:
            metrics = res.get("metrics", {})
            print(
                f"[OK] {lang.upper()} ({page_id}): {token_status} | "
                f"video={vid_id} | HTTP 200 | metrics={metrics}"
            )
        else:
            print(
                f"[FAIL] {lang.upper()} ({page_id}): {token_status} | "
                f"video={vid_id} | HTTP {res.get('status_code')} | err={res.get('error')}"
            )
            all_ok = False

    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""
Horizon Archive - YouTube Master Playlist Sync & Long-Video Backfill
1. Ensures all 7 language Master Playlists exist & are cached in data/playlists_cache.json.
2. Saves YOUTUBE_PLAYLIST_ID / YOUTUBE_PLAYLIST_ID_<LANG> into .env and GitHub Actions Secrets.
3. Backfills all existing Long Videos (>180s, excluding Shorts) into their channel's Master Playlist without duplicates.
"""

import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Set
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import DOTENV_PATH, SUPPORTED_LANGUAGES
from engine.comments_manager import _get_youtube_token, ensure_youtube_master_playlist
from scripts.auth_youtube_channels import sync_secret_to_github


def _iso8601_to_seconds(dur: str) -> int:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", dur or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def _update_dotenv_key(key: str, value: str):
    lines = []
    found = False
    if DOTENV_PATH.exists():
        with open(DOTENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith(f"{key}="):
                    lines.append(f"{key}={value}\n")
                    found = True
                else:
                    lines.append(line)
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines.append("\n")
        lines.append(f"{key}={value}\n")
    with open(DOTENV_PATH, "w", encoding="utf-8") as f:
        f.writelines(lines)


def backfill_all_playlists() -> Dict[str, Dict[str, int]]:
    summary: Dict[str, Dict[str, int]] = {}
    for lang in SUPPORTED_LANGUAGES:
        lang_u = lang.upper()
        summary[lang_u] = {"playlist_id": "", "added": 0, "total_in_playlist": 0}
        tok = _get_youtube_token(lang)
        if not tok:
            print(f"[WARN] YT [{lang_u}]: Missing token.")
            continue
        headers = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}

        pl_id = ensure_youtube_master_playlist(lang, access_token=tok)
        if not pl_id:
            print(f"[WARN] YT [{lang_u}]: Could not resolve/create master playlist.")
            continue
        summary[lang_u]["playlist_id"] = pl_id

        env_key = "YOUTUBE_PLAYLIST_ID" if lang == "en" else f"YOUTUBE_PLAYLIST_ID_{lang_u}"
        _update_dotenv_key(env_key, pl_id)
        sync_secret_to_github(env_key, pl_id)

        # 1. Existing playlist items (avoid duplicates)
        existing_vids: Set[str] = set()
        pt = None
        for _ in range(10):
            params = {"part": "contentDetails", "playlistId": pl_id, "maxResults": 50}
            if pt:
                params["pageToken"] = pt
            pr = requests.get("https://www.googleapis.com/youtube/v3/playlistItems", params=params, headers=headers, timeout=20).json()
            for it in pr.get("items") or []:
                vid = it.get("contentDetails", {}).get("videoId")
                if vid:
                    existing_vids.add(vid)
            pt = pr.get("nextPageToken")
            if not pt:
                break

        # 2. Fetch channel uploads playlist
        ch = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "contentDetails", "mine": "true"},
            headers=headers,
            timeout=20,
        ).json()
        uploads_id = (ch.get("items") or [{}])[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if not uploads_id:
            summary[lang_u]["total_in_playlist"] = len(existing_vids)
            continue

        all_upload_ids: List[str] = []
        upt = None
        for _ in range(10):
            params = {"part": "contentDetails", "playlistId": uploads_id, "maxResults": 50}
            if upt:
                params["pageToken"] = upt
            ur = requests.get("https://www.googleapis.com/youtube/v3/playlistItems", params=params, headers=headers, timeout=20).json()
            for it in ur.get("items") or []:
                vid = it.get("contentDetails", {}).get("videoId")
                if vid and vid not in all_upload_ids:
                    all_upload_ids.append(vid)
            upt = ur.get("nextPageToken")
            if not upt:
                break

        # 3. Check video durations in batches of 50 (only Long > 180s)
        long_vids: List[str] = []
        for idx in range(0, len(all_upload_ids), 50):
            batch = all_upload_ids[idx:idx + 50]
            vr = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "contentDetails,snippet", "id": ",".join(batch)},
                headers=headers,
                timeout=20,
            ).json()
            for v in vr.get("items") or []:
                dur_sec = _iso8601_to_seconds(v.get("contentDetails", {}).get("duration", ""))
                if dur_sec > 180:
                    long_vids.append(v["id"])

        # Insert oldest -> newest so playlist order is clean
        for vid in reversed(long_vids):
            if vid in existing_vids:
                continue
            ins = requests.post(
                "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
                headers=headers,
                json={"snippet": {"playlistId": pl_id, "resourceId": {"kind": "youtube#video", "videoId": vid}}},
                timeout=20,
            )
            if ins.status_code in (200, 201):
                existing_vids.add(vid)
                summary[lang_u]["added"] += 1
                print(f"  [+] Backfilled {vid} -> {pl_id} [{lang_u}]")
            else:
                print(f"  [WARN] Failed backfill {vid} [{lang_u}]: {ins.status_code}")

        summary[lang_u]["total_in_playlist"] = len(existing_vids)
        print(f"[✓] YT [{lang_u}] Master Playlist {pl_id}: +{summary[lang_u]['added']} added | total={len(existing_vids)}")

    return summary


if __name__ == "__main__":
    rep = backfill_all_playlists()
    print("\n=== PLAYLIST BACKFILL SUMMARY ===")
    print(json.dumps(rep, ensure_ascii=False, indent=2))

"""
Horizon Archive - Duplicate Content Scanner & Cleanup Utility
Scans all 7 YouTube channels and 7 Facebook pages to detect duplicate videos
(matching normalized title, identical description, or matching duration in short windows).
Keeps the oldest / highest-view copy and deletes extra duplicates via API when --execute is passed.
Defaults to --dry-run.
"""

import argparse
import os
import re
import sys
from difflib import SequenceMatcher
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import SUPPORTED_LANGUAGES, load_dotenv, get_facebook_credentials, get_channel_profile
from engine.publisher import SocialPublisher

load_dotenv()


def _norm_text(txt: str) -> str:
    clean = re.sub(r"#\S+", " ", (txt or "").lower())
    clean = re.sub(r"https?://\S+", " ", clean)
    clean = re.sub(r"[^\w\s]", " ", clean)
    return " ".join(clean.split())


def _parse_iso_duration(dur: str) -> float:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", dur or "")
    if not m:
        return 0.0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def _parse_dt(ts_str: str) -> float:
    if not ts_str:
        return 0.0
    try:
        clean = ts_str.replace("Z", "+00:00")
        return datetime.fromisoformat(clean).timestamp()
    except Exception:
        return 0.0


def _are_duplicates(a: Dict[str, Any], b: Dict[str, Any]) -> Tuple[bool, str]:
    # Never treat a Short/Reel (<=90s) as a duplicate of a Long Video (>90s)
    if (a["duration"] > 90) != (b["duration"] > 90):
        return False, ""

    ta, tb = a["norm_title"], b["norm_title"]
    if ta and tb and len(ta) >= 8:
        if ta == tb:
            return True, "identical normalized title"
        ratio = SequenceMatcher(None, ta, tb).ratio()
        if ratio >= 0.94:
            return True, f"near-identical title ({ratio:.0%})"

    da, db_desc = a["norm_desc"], b["norm_desc"]
    if da and db_desc and len(da) >= 50:
        if da == db_desc:
            return True, "identical description"
        if SequenceMatcher(None, da[:240], db_desc[:240]).ratio() >= 0.94:
            return True, "near-identical description"

    dur_a, dur_b = a["duration"], b["duration"]
    dt_diff = abs(a["created_ts"] - b["created_ts"])
    if dur_a > 5 and dur_b > 5 and abs(dur_a - dur_b) <= 2.0 and dt_diff <= 7200:
        title_overlap = SequenceMatcher(None, ta, tb).ratio() if (ta and tb) else 0.0
        desc_overlap = SequenceMatcher(None, da[:200], db_desc[:200]).ratio() if (da and db_desc) else 0.0
        if max(title_overlap, desc_overlap) >= 0.55:
            return True, f"identical duration ({dur_a:.1f}s vs {dur_b:.1f}s) within 2h + overlapping text"
    return False, ""


def _find_duplicate_clusters(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    n = len(items)
    visited = [False] * n
    actions = []
    for i in range(n):
        if visited[i]:
            continue
        cluster = [items[i]]
        reasons = set()
        visited[i] = True
        for j in range(i + 1, n):
            if visited[j]:
                continue
            is_dup, reason = _are_duplicates(cluster[0], items[j])
            if is_dup:
                cluster.append(items[j])
                reasons.add(reason)
                visited[j] = True
        if len(cluster) > 1:
            # Keep highest views, tie-break oldest upload timestamp
            cluster.sort(key=lambda x: (-x["views"], x["created_ts"]))
            keep = cluster[0]
            for extra in cluster[1:]:
                actions.append({
                    "keep": keep,
                    "delete": extra,
                    "reason": ", ".join(sorted(reasons)),
                })
    return actions


def fetch_youtube_items(pub: SocialPublisher, lang: str) -> List[Dict[str, Any]]:
    token = pub.get_youtube_access_token(lang)
    if not token:
        return []
    hdrs = {"Authorization": f"Bearer {token}"}
    items_out: List[Dict[str, Any]] = []
    try:
        ch = requests.get(
            "https://www.googleapis.com/youtube/v3/channels?part=contentDetails&mine=true",
            headers=hdrs, timeout=15,
        ).json()
        uploads_id = (ch.get("items") or [{}])[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if not uploads_id:
            return []
        vid_ids: List[str] = []
        page_token = None
        for _ in range(3):
            url = f"https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&playlistId={uploads_id}&maxResults=50"
            if page_token:
                url += f"&pageToken={page_token}"
            pl = requests.get(url, headers=hdrs, timeout=15).json()
            for it in pl.get("items", []):
                vid = it.get("contentDetails", {}).get("videoId")
                if vid:
                    vid_ids.append(vid)
            page_token = pl.get("nextPageToken")
            if not page_token:
                break

        for start in range(0, len(vid_ids), 50):
            batch = vid_ids[start:start + 50]
            vs = requests.get(
                f"https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics,contentDetails,status&id={','.join(batch)}",
                headers=hdrs, timeout=20,
            ).json()
            for v in vs.get("items", []):
                sn = v.get("snippet", {})
                st = v.get("statistics", {})
                cd = v.get("contentDetails", {})
                vid = v["id"]
                dur = _parse_iso_duration(cd.get("duration", ""))
                items_out.append({
                    "id": vid,
                    "title": sn.get("title", ""),
                    "norm_title": _norm_text(sn.get("title", "")),
                    "norm_desc": _norm_text(sn.get("description", "")),
                    "duration": dur,
                    "views": int(st.get("viewCount", 0) or 0),
                    "created_ts": _parse_dt(sn.get("publishedAt", "")),
                    "created_str": sn.get("publishedAt", ""),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "token": token,
                })
    except Exception as e:
        print(f"  [WARN] YouTube scan failed [{lang.upper()}]: {e}")
    return items_out


def fetch_facebook_items(lang: str) -> List[Dict[str, Any]]:
    page_id, page_token = get_facebook_credentials(lang)
    if not (page_id and page_token):
        return []
    seen: Dict[str, Dict[str, Any]] = {}
    endpoints = [
        f"https://graph.facebook.com/v21.0/{page_id}/videos?fields=id,title,description,length,created_time,permalink_url,views&limit=100&access_token={page_token}",
        f"https://graph.facebook.com/v21.0/{page_id}/video_reels?fields=id,description,length,created_time,permalink_url&limit=100&access_token={page_token}",
    ]
    for url in endpoints:
        try:
            res = requests.get(url, timeout=20).json()
            for v in res.get("data", []):
                vid = str(v.get("id", ""))
                if not vid or vid in seen:
                    continue
                raw_title = (v.get("title") or "").strip()
                raw_desc = (v.get("description") or "").strip()
                first_line = raw_title or (raw_desc.splitlines()[0] if raw_desc else "")
                perm = v.get("permalink_url") or f"https://www.facebook.com/{page_id}/videos/{vid}/"
                if perm.startswith("/"):
                    perm = f"https://www.facebook.com{perm}"
                seen[vid] = {
                    "id": vid,
                    "title": first_line[:90],
                    "norm_title": _norm_text(raw_title or first_line),
                    "norm_desc": _norm_text(raw_desc),
                    "duration": float(v.get("length", 0) or 0),
                    "views": int(v.get("views", 0) or 0),
                    "created_ts": _parse_dt(v.get("created_time", "")),
                    "created_str": v.get("created_time", ""),
                    "url": perm,
                    "page_token": page_token,
                }
        except Exception as e:
            print(f"  [WARN] Facebook endpoint scan error [{lang.upper()}]: {e}")
    return list(seen.values())


def main():
    parser = argparse.ArgumentParser(description="Scan & remove duplicate videos across 7 YT channels and 7 FB pages.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="Preview duplicates only (default)")
    mode.add_argument("--execute", action="store_true", help="Delete detected duplicates via API")
    args = parser.parse_args()
    execute = bool(args.execute)

    pub = SocialPublisher()
    print("=" * 72)
    print(f"HORIZON ARCHIVE DUPLICATE AUDIT ({'EXECUTE DELETE' if execute else 'DRY RUN'})")
    print("=" * 72)

    total_yt_dups = 0
    total_fb_dups = 0
    fb_manual_urls: List[str] = []

    print("\n--- YOUTUBE (7 CHANNELS) ---")
    for lang in SUPPORTED_LANGUAGES:
        prof = get_channel_profile(lang)
        cname = prof.get("name", lang.upper())
        yt_items = fetch_youtube_items(pub, lang)
        dups = _find_duplicate_clusters(yt_items)
        total_yt_dups += len(dups)
        print(f"\n[{lang.upper()}] {cname}: scanned {len(yt_items)} videos -> {len(dups)} duplicate(s)")
        for d in dups:
            keep, rem = d["keep"], d["delete"]
            print(f"  * KEEP  : {keep['id']} | views={keep['views']} | {keep['created_str'][:16]} | {keep['title'][:48]}")
            print(f"    DELETE: {rem['id']} | views={rem['views']} | {rem['created_str'][:16]} | reason={d['reason']} | {rem['url']}")
            if execute:
                r = requests.delete(
                    f"https://www.googleapis.com/youtube/v3/videos?id={rem['id']}",
                    headers={"Authorization": f"Bearer {rem['token']}"}, timeout=15,
                )
                print(f"      -> YT API DELETE status: {r.status_code}")

    print("\n--- FACEBOOK (7 PAGES) ---")
    for lang in SUPPORTED_LANGUAGES:
        prof = get_channel_profile(lang)
        pname = prof.get("facebook", {}).get("page_name", lang.upper())
        fb_items = fetch_facebook_items(lang)
        dups = _find_duplicate_clusters(fb_items)
        total_fb_dups += len(dups)
        print(f"\n[{lang.upper()}] {pname}: scanned {len(fb_items)} videos -> {len(dups)} duplicate(s)")
        for d in dups:
            keep, rem = d["keep"], d["delete"]
            print(f"  * KEEP  : {keep['id']} | views={keep['views']} | {keep['created_str'][:16]} | {keep['title'][:48]}")
            print(f"    DELETE: {rem['id']} | views={rem['views']} | {rem['created_str'][:16]} | reason={d['reason']} | {rem['url']}")
            if execute:
                r = requests.delete(
                    f"https://graph.facebook.com/v21.0/{rem['id']}?access_token={rem['page_token']}",
                    timeout=15,
                )
                if r.status_code in (200, 204):
                    print(f"      -> FB API DELETE OK: {r.text}")
                else:
                    print(f"      -> FB API DELETE BLOCKED ({r.status_code}): {r.text[:140]}")
                    fb_manual_urls.append(rem["url"])

    print("\n" + "=" * 72)
    print(f"SUMMARY: YouTube duplicates={total_yt_dups} | Facebook duplicates={total_fb_dups}")
    if fb_manual_urls:
        print("\nFacebook URLs requiring manual deletion (API permission limit):")
        for u in fb_manual_urls:
            print(f"  - {u}")
    print("=" * 72)


if __name__ == "__main__":
    main()

"""
Horizon Archive - Quota-Safe Duplicate Comment Cleanup (7 YouTube Channels + 7 Facebook Pages)
- YouTube: Uses channels.list(mine=True) -> Uploads playlistItems.list (NO search.list) -> commentThreads.list
  Deletes ONLY extra duplicate comments authored by our own channelId (keeps oldest 1, never touches viewer comments).
- Facebook: Checks recent /{page_id}/posts and /{page_id}/videos -> /{id}/comments
  Deletes ONLY extra duplicate comments authored by our own page_id (keeps oldest 1, never touches viewer comments).
"""

import json
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import SUPPORTED_LANGUAGES, get_facebook_credentials
from engine.comments_manager import _get_youtube_token


def cleanup_youtube_duplicate_comments() -> Dict[str, Dict[str, int]]:
    report: Dict[str, Dict[str, int]] = {}
    for lang in SUPPORTED_LANGUAGES:
        lang_u = lang.upper()
        report[lang_u] = {"videos_scanned": 0, "duplicates_deleted": 0, "errors": 0}
        tok = _get_youtube_token(lang)
        if not tok:
            print(f"[WARN] YT [{lang_u}]: Missing token, skipping.")
            continue
        headers = {"Authorization": f"Bearer {tok}"}

        # 1. Get own channelId + Uploads playlist ID (1 quota unit)
        ch_res = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "id,contentDetails", "mine": "true"},
            headers=headers,
            timeout=20,
        ).json()
        items = ch_res.get("items") or []
        if not items:
            print(f"[WARN] YT [{lang_u}]: No channel returned.")
            continue
        channel_id = items[0]["id"]
        uploads_id = items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if not uploads_id:
            continue

        # 2. Fetch recent videos from Uploads playlist (1 unit per 50 items)
        video_ids: List[str] = []
        page_tok = None
        for _ in range(3):
            params = {"part": "contentDetails", "playlistId": uploads_id, "maxResults": 50}
            if page_tok:
                params["pageToken"] = page_tok
            pl_res = requests.get(
                "https://www.googleapis.com/youtube/v3/playlistItems",
                params=params,
                headers=headers,
                timeout=20,
            ).json()
            for it in pl_res.get("items") or []:
                vid = it.get("contentDetails", {}).get("videoId")
                if vid and vid not in video_ids:
                    video_ids.append(vid)
            page_tok = pl_res.get("nextPageToken")
            if not page_tok:
                break

        report[lang_u]["videos_scanned"] = len(video_ids)
        print(f"[*] YT [{lang_u}] ({channel_id}): scanning {len(video_ids)} videos from {uploads_id}...")

        for vid in video_ids:
            ct_resp = requests.get(
                "https://www.googleapis.com/youtube/v3/commentThreads",
                params={"part": "snippet", "videoId": vid, "maxResults": 100},
                headers=headers,
                timeout=15,
            )
            if ct_resp.status_code != 200:
                continue
            own_comments: List[Tuple[str, str]] = []
            for th in ct_resp.json().get("items") or []:
                tlc = th.get("snippet", {}).get("topLevelComment", {})
                snip = tlc.get("snippet", {})
                author_id = (snip.get("authorChannelId") or {}).get("value", "")
                if author_id == channel_id and tlc.get("id"):
                    own_comments.append((str(snip.get("publishedAt") or ""), str(tlc["id"])))

            if len(own_comments) > 1:
                own_comments.sort(key=lambda x: x[0])  # Keep oldest 1
                for _, del_cid in own_comments[1:]:
                    d_resp = requests.delete(
                        "https://www.googleapis.com/youtube/v3/comments",
                        params={"id": del_cid},
                        headers=headers,
                        timeout=15,
                    )
                    if d_resp.status_code in (200, 204):
                        report[lang_u]["duplicates_deleted"] += 1
                        print(f"  [✓] YT [{lang_u}] deleted duplicate comment {del_cid} on {vid}")
                    else:
                        report[lang_u]["errors"] += 1
                        print(f"  [WARN] YT [{lang_u}] failed deleting {del_cid}: {d_resp.status_code}")

    return report


def cleanup_facebook_duplicate_comments() -> Dict[str, Dict[str, int]]:
    report: Dict[str, Dict[str, int]] = {}
    for lang in SUPPORTED_LANGUAGES:
        lang_u = lang.upper()
        report[lang_u] = {"objects_scanned": 0, "duplicates_deleted": 0, "errors": 0}
        page_id, page_token = get_facebook_credentials(lang)
        if not (page_id and page_token):
            print(f"[WARN] FB [{lang_u}]: Missing credentials, skipping.")
            continue

        obj_ids: List[str] = []
        seen: Set[str] = set()
        for edge in ("posts", "videos"):
            r = requests.get(
                f"https://graph.facebook.com/v21.0/{page_id}/{edge}",
                params={"fields": "id,created_time", "limit": 50, "access_token": page_token},
                timeout=20,
            )
            if r.status_code != 200:
                continue
            for item in r.json().get("data") or []:
                oid = str(item.get("id") or "")
                if oid and oid not in seen:
                    seen.add(oid)
                    obj_ids.append(oid)

        report[lang_u]["objects_scanned"] = len(obj_ids)
        print(f"[*] FB [{lang_u}] ({page_id}): scanning {len(obj_ids)} posts/videos/reels...")

        for oid in obj_ids:
            cr = requests.get(
                f"https://graph.facebook.com/v21.0/{oid}/comments",
                params={"fields": "id,from,message,created_time", "limit": 100, "access_token": page_token},
                timeout=15,
            )
            if cr.status_code != 200:
                continue
            own_comments: List[Tuple[str, str]] = []
            for c in cr.json().get("data") or []:
                from_id = str((c.get("from") or {}).get("id") or "")
                cid = str(c.get("id") or "")
                if from_id == str(page_id) and cid:
                    own_comments.append((str(c.get("created_time") or ""), cid))

            if len(own_comments) > 1:
                own_comments.sort(key=lambda x: x[0])  # Keep oldest 1
                for _, del_cid in own_comments[1:]:
                    dr = requests.delete(
                        f"https://graph.facebook.com/v21.0/{del_cid}",
                        params={"access_token": page_token},
                        timeout=15,
                    )
                    if dr.status_code == 200 and dr.json().get("success", True):
                        report[lang_u]["duplicates_deleted"] += 1
                        print(f"  [✓] FB [{lang_u}] deleted duplicate comment {del_cid} on {oid}")
                    else:
                        report[lang_u]["errors"] += 1
                        print(f"  [WARN] FB [{lang_u}] failed deleting {del_cid}: {dr.status_code} {dr.text[:120]}")

    return report


def main():
    yt_rep = cleanup_youtube_duplicate_comments()
    fb_rep = cleanup_facebook_duplicate_comments()
    yt_total = sum(v["duplicates_deleted"] for v in yt_rep.values())
    fb_total = sum(v["duplicates_deleted"] for v in fb_rep.values())
    print("\n=== CLEANUP SUMMARY ===")
    print("YouTube:", json.dumps(yt_rep, ensure_ascii=False))
    print("Facebook:", json.dumps(fb_rep, ensure_ascii=False))
    print(f"TOTAL_YT_DELETED={yt_total} | TOTAL_FB_DELETED={fb_total}")


if __name__ == "__main__":
    main()

"""
Horizon Archive - Conflict-Free Semantic JSON State Sync
Replaces fragile `git pull --rebase` on concurrent JSON state files
(data/pending_comments.json, data/playlists_cache.json, data/local_db.json)
so parallel Shorts, Long, and Comment workflows NEVER drop queued comments
or fail with git merge conflicts.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Set

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
PENDING_PATH = DATA_DIR / "pending_comments.json"
PLAYLISTS_PATH = DATA_DIR / "playlists_cache.json"
LOCAL_DB_PATH = DATA_DIR / "local_db.json"
RECENT_THUMBS_PATH = DATA_DIR / "recent_thumbnails.json"


def _read_json(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else dict(default)
    except Exception:
        return dict(default)


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _run(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(PROJECT_ROOT), capture_output=True, text=True, check=check)


def _git_head_json(rel_path: str, default: Dict[str, Any]) -> Dict[str, Any]:
    res = _run(["git", "show", f"HEAD:{rel_path}"], check=False)
    if res.returncode == 0 and res.stdout.strip():
        try:
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return dict(default)


def _merge_pending_comments(
    mode: str,
    remote: Dict[str, Any],
    base: Dict[str, Any],
    local: Dict[str, Any],
) -> Dict[str, Any]:
    remote_items = [c for c in (remote.get("comments") or []) if isinstance(c, dict) and c.get("id")]
    base_items = [c for c in (base.get("comments") or []) if isinstance(c, dict) and c.get("id")]
    local_items = [c for c in (local.get("comments") or []) if isinstance(c, dict) and c.get("id")]

    base_ids: Set[str] = {str(c["id"]) for c in base_items}
    local_by_id: Dict[str, Dict[str, Any]] = {str(c["id"]): c for c in local_items}
    remote_by_id: Dict[str, Dict[str, Any]] = {str(c["id"]): c for c in remote_items}

    if mode == "consume":
        # Consumer (post_comments.yml):
        # - Remove items that existed in base and were removed in local (posted/dropped)
        # - Update retry_count for items that existed in base and were updated in local
        # - Preserve any brand-new items added on remote while this job ran
        removed_ids = base_ids - set(local_by_id.keys())
        merged: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        for item in remote_items:
            cid = str(item["id"])
            if cid in removed_ids or cid in seen:
                continue
            seen.add(cid)
            if cid in local_by_id:
                merged.append(local_by_id[cid])
            else:
                merged.append(item)
        return {"comments": merged}

    # Producer (shorts_factory.yml / long_video_factory.yml):
    # - Keep all remote items (never resurrect comments popped by post_comments.yml)
    # - Append any newly created items in local that were not in base
    merged = list(remote_items)
    seen = set(remote_by_id.keys())
    for item in local_items:
        cid = str(item["id"])
        if cid not in base_ids and cid not in seen:
            merged.append(item)
            seen.add(cid)
    return {"comments": merged}


def _merge_playlists(remote: Dict[str, Any], local: Dict[str, Any]) -> Dict[str, Any]:
    r_pl = dict(remote.get("playlists") or {})
    l_pl = dict(local.get("playlists") or {})
    merged = dict(r_pl)
    for k, v in l_pl.items():
        if k not in merged and isinstance(v, dict) and v.get("playlist_id"):
            merged[k] = v
    return {"playlists": merged}


def _merge_local_db(remote: Dict[str, Any], local: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(remote)

    # 1. used_topics (union deduplicated)
    r_topics = [t for t in (remote.get("used_topics") or []) if isinstance(t, dict)]
    l_topics = [t for t in (local.get("used_topics") or []) if isinstance(t, dict)]
    seen_t = {
        (t.get("topic_slug", ""), t.get("lang", ""), t.get("title", ""))
        for t in r_topics
    }
    for t in l_topics:
        key = (t.get("topic_slug", ""), t.get("lang", ""), t.get("title", ""))
        if key not in seen_t:
            r_topics.append(t)
            seen_t.add(key)
    merged["used_topics"] = r_topics[-1500:]

    # 2. videos (union by topic_slug + created_at/title)
    r_vids = [v for v in (remote.get("videos") or []) if isinstance(v, dict)]
    l_vids = [v for v in (local.get("videos") or []) if isinstance(v, dict)]
    seen_v = {(v.get("topic_slug", ""), v.get("title", "")) for v in r_vids}
    for v in l_vids:
        key = (v.get("topic_slug", ""), v.get("title", ""))
        if key not in seen_v:
            r_vids.append(v)
            seen_v.add(key)
    merged["videos"] = r_vids[-800:]

    # 3. published_slots (union dict)
    r_slots = dict(remote.get("published_slots") or {})
    l_slots = dict(local.get("published_slots") or {})
    r_slots.update(l_slots)
    merged["published_slots"] = r_slots

    # 4. daily_long_videos (union dict)
    r_daily = dict(remote.get("daily_long_videos") or {})
    l_daily = dict(local.get("daily_long_videos") or {})
    r_daily.update(l_daily)
    merged["daily_long_videos"] = r_daily

    # 5. series_state (keep latest/higher series progress per language)
    r_series = dict(remote.get("series_state") or {})
    l_series = dict(local.get("series_state") or {})
    for lang, l_val in l_series.items():
        if not isinstance(l_val, dict):
            continue
        r_val = r_series.get(lang)
        if not isinstance(r_val, dict):
            r_series[lang] = l_val
        else:
            r_score = (int(r_val.get("series_number", 0)), int(r_val.get("part", 0)))
            l_score = (int(l_val.get("series_number", 0)), int(l_val.get("part", 0)))
            if l_score >= r_score:
                r_series[lang] = l_val
    merged["series_state"] = r_series

    # 6. dashboard_settings
    r_set = dict(remote.get("dashboard_settings") or {})
    l_set = dict(local.get("dashboard_settings") or {})
    r_set.update(l_set)
    merged["dashboard_settings"] = r_set

    # 7. posted_comment_ids (union deduplicated zero-duplicate comment lock)
    r_cids = [str(x) for x in (remote.get("posted_comment_ids") or []) if x]
    l_cids = [str(x) for x in (local.get("posted_comment_ids") or []) if x]
    seen_c = set(r_cids)
    for cid in l_cids:
        if cid not in seen_c:
            r_cids.append(cid)
            seen_c.add(cid)
    merged["posted_comment_ids"] = r_cids[-2000:]

    return merged


def _merge_recent_thumbnails(remote: Dict[str, Any], local: Dict[str, Any]) -> Dict[str, Any]:
    r_items = [x for x in (remote.get("recent") or []) if isinstance(x, dict)]
    l_items = [x for x in (local.get("recent") or []) if isinstance(x, dict)]
    seen = {(x.get("lang", ""), x.get("hook_text_norm", ""), x.get("timestamp_utc", "")) for x in r_items}
    for x in l_items:
        key = (x.get("lang", ""), x.get("hook_text_norm", ""), x.get("timestamp_utc", ""))
        if key not in seen:
            r_items.append(x)
            seen.add(key)
    return {"recent": r_items[-100:]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Semantic conflict-free sync for Horizon JSON state")
    parser.add_argument("--mode", choices=["append", "consume"], default="append")
    parser.add_argument("--message", default="chore: sync state [skip ci]")
    args = parser.parse_args()

    # Check if any tracked data file actually changed locally
    diff_res = _run(["git", "status", "--porcelain", "data/pending_comments.json", "data/playlists_cache.json", "data/local_db.json", "data/recent_thumbnails.json"], check=False)
    if not diff_res.stdout.strip():
        print("[*] No local state changes to sync.")
        return 0

    # Snapshot base (HEAD) and local (working tree)
    base_pending = _git_head_json("data/pending_comments.json", {"comments": []})
    local_pending = _read_json(PENDING_PATH, {"comments": []})
    local_playlists = _read_json(PLAYLISTS_PATH, {"playlists": {}})
    local_db = _read_json(LOCAL_DB_PATH, {})
    local_thumbs = _read_json(RECENT_THUMBS_PATH, {"recent": []})

    _run(["git", "config", "user.name", "Horizon Archive Bot"])
    _run(["git", "config", "user.email", "bot@horizonarchive.local"])

    for attempt in range(1, 7):
        _run(["git", "rebase", "--abort"], check=False)
        _run(["git", "fetch", "origin", "main"])
        _run(["git", "reset", "--hard", "origin/main"])

        remote_pending = _read_json(PENDING_PATH, {"comments": []})
        remote_playlists = _read_json(PLAYLISTS_PATH, {"playlists": {}})
        remote_db = _read_json(LOCAL_DB_PATH, {})
        remote_thumbs = _read_json(RECENT_THUMBS_PATH, {"recent": []})

        merged_pending = _merge_pending_comments(args.mode, remote_pending, base_pending, local_pending)
        merged_playlists = _merge_playlists(remote_playlists, local_playlists)
        merged_db = _merge_local_db(remote_db, local_db)
        merged_thumbs = _merge_recent_thumbnails(remote_thumbs, local_thumbs)
        _write_json(LOCAL_DB_PATH, merged_db)
        _write_json(RECENT_THUMBS_PATH, merged_thumbs)

        _write_json(PENDING_PATH, merged_pending)
        _write_json(PLAYLISTS_PATH, merged_playlists)

        _run(["git", "add", "data/pending_comments.json", "data/playlists_cache.json", "data/local_db.json", "data/recent_thumbnails.json"])
        staged = _run(["git", "diff", "--staged", "--quiet"], check=False)
        if staged.returncode == 0:
            print("[*] State already up-to-date on origin/main after semantic merge.")
            return 0

        _run(["git", "commit", "-m", args.message])
        push_res = _run(["git", "push", "origin", "main"], check=False)
        if push_res.returncode == 0:
            print(f"[✓] Semantic state sync pushed cleanly on attempt {attempt} ({args.mode}).")
            return 0

        print(f"[WARN] Push rejected on attempt {attempt}, retrying semantic merge... ({push_res.stderr.strip()[:120]})")
        time.sleep(attempt * 3)

    print("[ERROR] Failed to push semantic state sync after 6 attempts.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

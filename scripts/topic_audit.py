"""
Horizon Archive - Full-Archive Dual-Source Topic & Performance Audit
Audits ALL historical + recent videos across:
  1. 7 Facebook Pages (via Graph API v21.0 read_insights / video_insights)
  2. 7 YouTube Channels (via YouTube Data API v3 uploads playlist + statistics)

- Filters out videos younger than 48 hours (MIN_AGE_HOURS = 48).
- Merges new metrics into a local history cache (data/performance_history_cache.json)
  instead of blindly re-fetching everything on every run.
- Scores and ranks Pages and Channels INDEPENDENTLY using:
    70% cumulative/all-time views & retention + 30% recent 7-14 day momentum.
- Updates config/topic_weights.json with separate `pages` and `channels` sections
  (75% top performers / 25% exploration).
- Writes a compact non-secret summary to reports/topic_audit_latest.md.
"""

import json
import math
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests

from engine.config import (
    SUPPORTED_LANGUAGES,
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    get_facebook_credentials,
    get_youtube_refresh_token,
)
from engine.publisher import publisher

CACHE_PATH = ROOT / "data" / "performance_history_cache.json"
WEIGHTS_PATH = ROOT / "config" / "topic_weights.json"
REPORT_PATH = ROOT / "reports" / "topic_audit_latest.md"

MIN_AGE_HOURS = 48
REFRESH_INTERVAL_HOURS = 24
TOP_PERFORMER_SHARE = 0.75
EXPLORATION_SHARE = 0.25

# Horizon Archive niche-specific topic pillars (no cross-contamination)
TOPIC_PILLARS: Dict[str, List[str]] = {
    "black_holes_singularities": [
        "black hole", "event horizon", "singularity", "hawking", "quasar",
        "agujero negro", "trou noir", "schwarzes loch", "buraco negro", "ブラックホール", "블랙홀",
    ],
    "deep_space_cosmology": [
        "galaxy", "galaxies", "universe", "cosmos", "nebula", "dark matter", "dark energy",
        "big bang", "voyager", "james webb", "jwst", "supernova", "neutron star", "pulsar",
        "galaxia", "universo", "galaxie", "galaxie", "galáxia", "宇宙", "銀河", "은하", "우주",
    ],
    "planetary_mysteries": [
        "mars", "jupiter", "saturn", "venus", "titan", "europa", "exoplanet", "moon", "sun",
        "solar", "planet", "asteroid", "comet", "marte", "saturno", "惑星", "행성",
    ],
    "quantum_physics_time": [
        "quantum", "time", "relativity", "gravity", "dimension", "entropy", "paradox",
        "speed of light", "wormhole", "cuántica", "quantique", "quanten", "quântica", "量子", "양자",
    ],
    "earth_abyssal_anomalies": [
        "ocean", "trench", "mariana", "abyss", "volcano", "earth", "core", "magnetic",
        "antarctica", "deep sea", "océano", "tiefsee", "abismo", "深海", "심해",
    ],
    "ancient_cosmic_artifacts": [
        "ancient", "ruins", "observatory", "megalith", "lost", "artifact", "sky",
        "antiguo", "antique", "antigo", "古代", "고대",
    ],
}


def _parse_iso_dt(dt_str: Optional[str]) -> Optional[datetime]:
    if not dt_str:
        return None
    s = dt_str.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Facebook often returns +0000 without colon
    m = re.match(r"^(.*[+-]\d{2})(\d{2})$", s)
    if m and ":" not in s[-6:]:
        s = f"{m.group(1)}:{m.group(2)}"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_yt_duration_seconds(dur_str: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", dur_str or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def _classify_topic(title: str, description: str = "") -> str:
    hay = f"{title or ''} {description or ''}".lower()
    for pillar, keywords in TOPIC_PILLARS.items():
        if any(kw in hay for kw in keywords):
            return pillar
    return "general_cosmic_mystery"


def _load_cache() -> Dict[str, Any]:
    if CACHE_PATH.exists():
        try:
            data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("pages", {})
                data.setdefault("channels", {})
                return data
        except Exception:
            pass
    return {"schema_version": 1, "updated_at": None, "pages": {}, "channels": {}}


def _save_cache(cache: Dict[str, Any], now_utc: datetime) -> None:
    cache["schema_version"] = 1
    cache["updated_at"] = now_utc.isoformat()
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")


def _should_refresh_insights(cached: Optional[Dict[str, Any]], now_utc: datetime, age_days: float) -> bool:
    if not cached:
        return True
    last_dt = _parse_iso_dt(cached.get("last_fetched_at"))
    if not last_dt:
        return True
    hours_since = (now_utc - last_dt).total_seconds() / 3600.0
    # Refresh active videos (< 30d old) at most once per 24h; older archive videos once per 7 days
    min_hours = REFRESH_INTERVAL_HOURS if age_days <= 30.0 else 168.0
    return hours_since >= min_hours


def _update_momentum_snapshot(entry: Dict[str, Any], current_views: int, now_utc: datetime) -> float:
    """
    Maintain lightweight view snapshots to compute 7-14 day view delta without bloating cache.
    Returns estimated recent 7-14d views/day velocity.
    """
    history: List[Dict[str, Any]] = entry.get("view_history") or []
    today_iso = now_utc.strftime("%Y-%m-%d")
    if not history or history[-1].get("date") != today_iso:
        history.append({"date": today_iso, "views": int(current_views)})
    else:
        history[-1]["views"] = int(current_views)
    # Keep at most last 12 snapshots
    entry["view_history"] = history[-12:]

    pub_dt = _parse_iso_dt(entry.get("published_at"))
    age_days = max((now_utc - pub_dt).total_seconds() / 86400.0, 2.0) if pub_dt else 7.0

    # Look for a snapshot 5-16 days ago
    target_old = None
    for snap in history[:-1]:
        s_dt = _parse_iso_dt(f"{snap['date']}T00:00:00+00:00")
        if s_dt:
            diff_days = (now_utc - s_dt).total_seconds() / 86400.0
            if 5.0 <= diff_days <= 16.0:
                target_old = (diff_days, int(snap.get("views", 0)))
                break

    if target_old:
        diff_days, old_views = target_old
        delta = max(0, int(current_views) - old_views)
        return delta / max(diff_days, 1.0)

    # If video itself is <= 14 days old, its lifetime views / age_days represents recent momentum
    if age_days <= 14.0:
        return float(current_views) / age_days

    # Baseline fallback for newly cached older videos on first run
    return (float(current_views) / age_days) * 0.35


def audit_facebook_pages(cache: Dict[str, Any], now_utc: datetime) -> Dict[str, Any]:
    pages_cache: Dict[str, Dict[str, Any]] = cache.setdefault("pages", {})
    summary: Dict[str, Any] = {}

    for lang in SUPPORTED_LANGUAGES:
        page_id, fb_token = get_facebook_credentials(lang)
        lang_cache: Dict[str, Any] = pages_cache.setdefault(lang, {})
        if not page_id or not fb_token:
            summary[lang] = {"status": "missing_credentials", "total_cached": len(lang_cache)}
            continue

        # Paginate full archive of videos on this Page
        url: Optional[str] = f"https://graph.facebook.com/v21.0/{page_id}/videos"
        params: Optional[Dict[str, Any]] = {
            "fields": "id,title,description,created_time,length,views",
            "limit": 50,
            "access_token": fb_token,
        }
        discovered_ids = set()
        api_error = None
        pages_fetched = 0
        to_fetch_insights: List[Tuple[str, Dict[str, Any]]] = []
        while url and pages_fetched < 40:
            try:
                resp = requests.get(url, params=params, timeout=25)
                if resp.status_code != 200:
                    api_error = f"HTTP {resp.status_code}"
                    break
                payload = resp.json()
                for item in payload.get("data", []):
                    vid_id = str(item.get("id") or "")
                    if not vid_id:
                        continue
                    discovered_ids.add(vid_id)
                    existing = lang_cache.get(vid_id) or {}
                    created_at = item.get("created_time") or existing.get("published_at")
                    title = item.get("title") or existing.get("title") or "(untitled)"
                    desc = item.get("description") or existing.get("description") or ""
                    duration_sec = float(item.get("length") or existing.get("duration_sec") or 0.0)
                    direct_views = int(item.get("views") or 0)

                    pub_dt = _parse_iso_dt(created_at)
                    age_hours = ((now_utc - pub_dt).total_seconds() / 3600.0) if pub_dt else 999.0
                    age_days = age_hours / 24.0

                    entry = {
                        "id": vid_id,
                        "lang": lang,
                        "platform": "facebook",
                        "title": title[:160],
                        "topic_pillar": existing.get("topic_pillar") or _classify_topic(title, desc),
                        "published_at": created_at,
                        "duration_sec": duration_sec,
                        "views": max(int(existing.get("views", 0) or 0), direct_views),
                        "avg_time_watched_ms": float(existing.get("avg_time_watched_ms", 0.0)),
                        "retention_ratio": float(existing.get("retention_ratio", 0.0)),
                        "view_history": existing.get("view_history", []),
                        "last_fetched_at": existing.get("last_fetched_at"),
                    }
                    lang_cache[vid_id] = entry

                    if age_hours >= MIN_AGE_HOURS and _should_refresh_insights(existing, now_utc, age_days):
                        to_fetch_insights.append((vid_id, entry))

                url = (payload.get("paging") or {}).get("next")
                params = None  # paging.next already includes query params
                pages_fetched += 1
            except Exception as exc:
                api_error = str(exc)[:120]
                break

        if to_fetch_insights:
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = {
                    pool.submit(publisher.fetch_fb_video_insights, vid_id, lang): (vid_id, entry)
                    for vid_id, entry in to_fetch_insights
                }
                for fut in as_completed(futs):
                    vid_id, entry = futs[fut]
                    try:
                        ins = fut.result()
                        if ins.get("ok"):
                            m = ins.get("metrics") or {}
                            ins_views = int(m.get("total_video_views", 0) or 0)
                            avg_ms = float(m.get("total_video_avg_time_watched", entry["avg_time_watched_ms"]) or 0.0)
                            dur = entry.get("duration_sec") or 0.0
                            ret = min(1.0, (avg_ms / 1000.0) / dur) if dur > 0 and avg_ms > 0 else 0.0
                            entry["views"] = max(int(entry.get("views", 0) or 0), ins_views)
                            entry["avg_time_watched_ms"] = avg_ms
                            entry["retention_ratio"] = round(ret, 4)
                            entry["last_fetched_at"] = now_utc.isoformat()
                    except Exception:
                        pass

        for vid_id, entry in lang_cache.items():
            entry["recent_velocity"] = round(_update_momentum_snapshot(entry, entry.get("views", 0), now_utc), 3)

        print(f"  [FB {lang.upper()}] discovered={len(discovered_ids)} refreshed={len(to_fetch_insights)} cached={len(lang_cache)}", flush=True)

        summary[lang] = {
            "status": "ok" if not api_error else f"partial ({api_error})",
            "discovered": len(discovered_ids),
            "total_cached": len(lang_cache),
        }

    return summary


def _get_yt_access_token(lang: str) -> Optional[str]:
    refresh = get_youtube_refresh_token(lang)
    if not (YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and refresh):
        return None
    try:
        r = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": YOUTUBE_CLIENT_ID,
                "client_secret": YOUTUBE_CLIENT_SECRET,
                "refresh_token": refresh,
                "grant_type": "refresh_token",
            },
            timeout=15,
        )
        if r.status_code == 200:
            return r.json().get("access_token")
    except Exception:
        pass
    return None


def audit_youtube_channels(cache: Dict[str, Any], now_utc: datetime) -> Dict[str, Any]:
    ch_cache: Dict[str, Dict[str, Any]] = cache.setdefault("channels", {})
    summary: Dict[str, Any] = {}

    for lang in SUPPORTED_LANGUAGES:
        lang_cache: Dict[str, Any] = ch_cache.setdefault(lang, {})
        token = _get_yt_access_token(lang)
        if not token:
            summary[lang] = {"status": "token_unavailable", "total_cached": len(lang_cache)}
            continue

        headers = {"Authorization": f"Bearer {token}"}
        try:
            ch_res = requests.get(
                "https://www.googleapis.com/youtube/v3/channels",
                params={"part": "contentDetails,snippet", "mine": "true"},
                headers=headers,
                timeout=20,
            )
            if ch_res.status_code != 200:
                summary[lang] = {"status": f"channels_http_{ch_res.status_code}", "total_cached": len(lang_cache)}
                continue
            items = ch_res.json().get("items", [])
            if not items:
                summary[lang] = {"status": "no_channel_found", "total_cached": len(lang_cache)}
                continue

            uploads_pl = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

            # Paginate full uploads playlist
            all_video_ids: List[str] = []
            page_token: Optional[str] = None
            for _ in range(40):
                pl_params: Dict[str, Any] = {
                    "part": "contentDetails",
                    "playlistId": uploads_pl,
                    "maxResults": 50,
                }
                if page_token:
                    pl_params["pageToken"] = page_token
                pl_res = requests.get(
                    "https://www.googleapis.com/youtube/v3/playlistItems",
                    params=pl_params,
                    headers=headers,
                    timeout=20,
                )
                if pl_res.status_code != 200:
                    break
                pl_json = pl_res.json()
                for pi in pl_json.get("items", []):
                    cd = pi.get("contentDetails") or {}
                    vid = cd.get("videoId")
                    pub_at = cd.get("videoPublishedAt")
                    if vid:
                        # Skip if cached and fresh
                        existing = lang_cache.get(vid)
                        pub_dt = _parse_iso_dt(pub_at or (existing or {}).get("published_at"))
                        age_hours = ((now_utc - pub_dt).total_seconds() / 3600.0) if pub_dt else 999.0
                        if age_hours >= MIN_AGE_HOURS and _should_refresh_insights(existing, now_utc, age_hours / 24.0):
                            all_video_ids.append(vid)
                page_token = pl_json.get("nextPageToken")
                if not page_token:
                    break

            # Batch fetch videos.list (50 IDs per call)
            fetched_count = 0
            for i in range(0, len(all_video_ids), 50):
                batch_ids = all_video_ids[i : i + 50]
                v_res = requests.get(
                    "https://www.googleapis.com/youtube/v3/videos",
                    params={"part": "snippet,statistics,contentDetails", "id": ",".join(batch_ids)},
                    headers=headers,
                    timeout=25,
                )
                if v_res.status_code != 200:
                    continue
                for v in v_res.json().get("items", []):
                    vid = v["id"]
                    snip = v.get("snippet") or {}
                    stats = v.get("statistics") or {}
                    cd = v.get("contentDetails") or {}
                    title = snip.get("title") or "(untitled)"
                    desc = snip.get("description") or ""
                    pub_at = snip.get("publishedAt")
                    dur_sec = _parse_yt_duration_seconds(cd.get("duration", ""))
                    views = int(stats.get("viewCount", 0) or 0)
                    likes = int(stats.get("likeCount", 0) or 0)
                    comments = int(stats.get("commentCount", 0) or 0)
                    # Engagement-based retention proxy (YouTube Data API v3 doesn't expose AVD without Analytics API)
                    eng_proxy = min(1.0, ((likes + comments * 2.0) / max(views, 1)) * 10.0)

                    existing = lang_cache.get(vid) or {}
                    entry = {
                        "id": vid,
                        "lang": lang,
                        "platform": "youtube",
                        "title": title[:160],
                        "topic_pillar": existing.get("topic_pillar") or _classify_topic(title, desc),
                        "published_at": pub_at,
                        "duration_sec": dur_sec,
                        "views": views,
                        "likes": likes,
                        "comments": comments,
                        "retention_ratio": round(eng_proxy, 4),
                        "view_history": existing.get("view_history", []),
                        "last_fetched_at": now_utc.isoformat(),
                    }
                    entry["recent_velocity"] = round(_update_momentum_snapshot(entry, views, now_utc), 3)
                    lang_cache[vid] = entry
                    fetched_count += 1

            summary[lang] = {
                "status": "ok",
                "refreshed": fetched_count,
                "total_cached": len(lang_cache),
            }
        except Exception as exc:
            summary[lang] = {"status": f"error ({str(exc)[:80]})", "total_cached": len(lang_cache)}

    return summary


def score_and_rank_source(source_cache: Dict[str, Dict[str, Any]], now_utc: datetime) -> Dict[str, Any]:
    """
    Independently scores a single source (either Facebook Pages OR YouTube Channels)
    using 70% cumulative views & retention + 30% recent 7-14d momentum,
    excluding videos < MIN_AGE_HOURS old.
    """
    eligible_videos: List[Dict[str, Any]] = []
    skipped_too_young = 0

    for lang, items in source_cache.items():
        for vid_id, entry in items.items():
            pub_dt = _parse_iso_dt(entry.get("published_at"))
            if pub_dt:
                age_hours = (now_utc - pub_dt).total_seconds() / 3600.0
                if age_hours < MIN_AGE_HOURS:
                    skipped_too_young += 1
                    continue
            eligible_videos.append(entry)

    if not eligible_videos:
        return {
            "eligible_count": 0,
            "skipped_too_young": skipped_too_young,
            "language_ranking": [],
            "topic_weights": {},
            "top_videos": [],
        }

    max_log_views = max(math.log1p(max(0, v.get("views", 0))) for v in eligible_videos) or 1.0
    max_vel = max(math.log1p(max(0.0, v.get("recent_velocity", 0.0))) for v in eligible_videos) or 1.0

    scored: List[Dict[str, Any]] = []
    lang_scores: Dict[str, List[float]] = defaultdict(list)
    lang_views: Dict[str, int] = defaultdict(int)
    topic_scores: Dict[str, List[float]] = defaultdict(list)

    for v in eligible_videos:
        norm_views = math.log1p(max(0, v.get("views", 0))) / max_log_views
        ret = min(1.0, max(0.0, float(v.get("retention_ratio", 0.0))))
        cumulative_component = 0.70 * norm_views + 0.30 * ret
        momentum_component = math.log1p(max(0.0, v.get("recent_velocity", 0.0))) / max_vel

        blended = round((0.70 * cumulative_component + 0.30 * momentum_component) * 100.0, 2)
        v_copy = {
            "id": v["id"],
            "lang": v["lang"],
            "title": v["title"],
            "topic_pillar": v["topic_pillar"],
            "views": v.get("views", 0),
            "retention_ratio": v.get("retention_ratio", 0.0),
            "recent_velocity": v.get("recent_velocity", 0.0),
            "blended_score": blended,
        }
        scored.append(v_copy)
        lang_scores[v["lang"]].append(blended)
        lang_views[v["lang"]] += int(v.get("views", 0))
        topic_scores[v["topic_pillar"]].append(blended)

    scored.sort(key=lambda x: x["blended_score"], reverse=True)

    # Language ranking
    lang_ranking = []
    for lang in SUPPORTED_LANGUAGES:
        vals = lang_scores.get(lang, [])
        avg_sc = round(sum(vals) / len(vals), 2) if vals else 0.0
        lang_ranking.append({
            "lang": lang,
            "videos_audited": len(vals),
            "total_views": lang_views.get(lang, 0),
            "avg_blended_score": avg_sc,
        })
    lang_ranking.sort(key=lambda x: x["avg_blended_score"], reverse=True)

    # 75% top performers / 25% exploration rule-based topic weights
    all_pillars = list(TOPIC_PILLARS.keys()) + ["general_cosmic_mystery"]
    raw_pillar_means = {
        p: (sum(topic_scores[p]) / len(topic_scores[p]) if topic_scores.get(p) else 10.0)
        for p in all_pillars
    }
    total_raw = sum(raw_pillar_means.values()) or 1.0
    uniform_explore = 1.0 / len(all_pillars)

    topic_weights: Dict[str, float] = {}
    for p in all_pillars:
        exploit = raw_pillar_means[p] / total_raw
        w = TOP_PERFORMER_SHARE * exploit + EXPLORATION_SHARE * uniform_explore
        topic_weights[p] = round(w, 4)

    # Normalize exactly to 1.0
    w_sum = sum(topic_weights.values()) or 1.0
    topic_weights = {k: round(v / w_sum, 4) for k, v in sorted(topic_weights.items(), key=lambda kv: kv[1], reverse=True)}

    return {
        "eligible_count": len(eligible_videos),
        "skipped_too_young": skipped_too_young,
        "language_ranking": lang_ranking,
        "topic_weights": topic_weights,
        "top_videos": scored[:10],
    }


def write_weights_and_report(
    pages_rank: Dict[str, Any],
    channels_rank: Dict[str, Any],
    fb_summary: Dict[str, Any],
    yt_summary: Dict[str, Any],
    now_utc: datetime,
) -> None:
    weights_payload = {
        "schema_version": 1,
        "project": "horizon-archive",
        "generated_at_utc": now_utc.isoformat(),
        "scoring_formula": "0.70 * cumulative(views + retention) + 0.30 * recent_7_14d_momentum",
        "allocation_policy": {
            "top_performers_share": TOP_PERFORMER_SHARE,
            "exploration_share": EXPLORATION_SHARE,
            "min_video_age_hours": MIN_AGE_HOURS,
        },
        "pages": {
            "eligible_videos": pages_rank["eligible_count"],
            "skipped_under_48h": pages_rank["skipped_too_young"],
            "topic_weights": pages_rank["topic_weights"],
            "language_ranking": pages_rank["language_ranking"],
        },
        "channels": {
            "eligible_videos": channels_rank["eligible_count"],
            "skipped_under_48h": channels_rank["skipped_too_young"],
            "topic_weights": channels_rank["topic_weights"],
            "language_ranking": channels_rank["language_ranking"],
        },
    }
    WEIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEIGHTS_PATH.write_text(json.dumps(weights_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # Compact non-secret markdown summary
    lines = [
        "# Horizon Archive — Weekly Full-Archive Dual-Source Topic Audit",
        f"- **Generated (UTC):** {now_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}",
        f"- **Scoring Blend:** 70% Cumulative (Views & Retention) + 30% Recent 7–14d Momentum",
        f"- **Weight Policy:** 75% Top Performers / 25% Exploration (videos < {MIN_AGE_HOURS}h excluded)",
        "",
        "## 1. Facebook Pages (Independent Ranking)",
        f"- Eligible Videos Audited: **{pages_rank['eligible_count']}** (Skipped < {MIN_AGE_HOURS}h: {pages_rank['skipped_too_young']})",
        "",
        "| Lang | Audited | Total Views | Avg Score | Top Topic Weight |",
        "| :--- | ---: | ---: | ---: | :--- |",
    ]
    top_fb_topic = next(iter(pages_rank["topic_weights"].items()), ("-", 0))
    for lr in pages_rank["language_ranking"]:
        lines.append(
            f"| {lr['lang'].upper()} | {lr['videos_audited']} | {lr['total_views']:,} | {lr['avg_blended_score']} | `{top_fb_topic[0]}` ({top_fb_topic[1]:.2%}) |"
        )

    lines.extend([
        "",
        "### Facebook Topic Weights (75/25)",
        ", ".join(f"`{k}`: {v:.2%}" for k, v in pages_rank["topic_weights"].items()),
        "",
        "## 2. YouTube Channels (Independent Ranking)",
        f"- Eligible Videos Audited: **{channels_rank['eligible_count']}** (Skipped < {MIN_AGE_HOURS}h: {channels_rank['skipped_too_young']})",
        "",
        "| Lang | Audited | Total Views | Avg Score | Top Topic Weight |",
        "| :--- | ---: | ---: | ---: | :--- |",
    ])
    top_yt_topic = next(iter(channels_rank["topic_weights"].items()), ("-", 0))
    for lr in channels_rank["language_ranking"]:
        lines.append(
            f"| {lr['lang'].upper()} | {lr['videos_audited']} | {lr['total_views']:,} | {lr['avg_blended_score']} | `{top_yt_topic[0]}` ({top_yt_topic[1]:.2%}) |"
        )

    lines.extend([
        "",
        "### YouTube Topic Weights (75/25)",
        ", ".join(f"`{k}`: {v:.2%}" for k, v in channels_rank["topic_weights"].items()),
        "",
        "## 3. Source Fetch Status",
        f"- **Facebook Pages:** " + ", ".join(f"{k.upper()}={v.get('status')}" for k, v in fb_summary.items()),
        f"- **YouTube Channels:** " + ", ".join(f"{k.upper()}={v.get('status')}" for k, v in yt_summary.items()),
    ])

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    now_utc = datetime.now(timezone.utc)
    cache = _load_cache()

    print("[1/4] Auditing Facebook Pages (full archive + cache merge)...", flush=True)
    fb_summary = audit_facebook_pages(cache, now_utc)
    _save_cache(cache, now_utc)

    print("[2/4] Auditing YouTube Channels (full archive + cache merge)...", flush=True)
    yt_summary = audit_youtube_channels(cache, now_utc)

    print("[3/4] Saving performance history cache...", flush=True)
    _save_cache(cache, now_utc)

    print("[4/4] Computing independent 70/30 rankings & 75/25 topic weights...", flush=True)
    pages_rank = score_and_rank_source(cache.get("pages", {}), now_utc)
    channels_rank = score_and_rank_source(cache.get("channels", {}), now_utc)
    write_weights_and_report(pages_rank, channels_rank, fb_summary, yt_summary, now_utc)

    print(
        f"[DONE] Pages eligible={pages_rank['eligible_count']} (skipped<{MIN_AGE_HOURS}h={pages_rank['skipped_too_young']}) | "
        f"Channels eligible={channels_rank['eligible_count']} (skipped<{MIN_AGE_HOURS}h={channels_rank['skipped_too_young']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
Horizon Archive - Database & State Management Module
Implements the 4-layer anti-duplicate shield, video queue state machine,
concurrency locks, and activity logging via Supabase (with resilient local cache).
"""

import os
import re
import json
import hashlib
import time
from difflib import SequenceMatcher
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional, Set, Tuple

from engine.config import (
    SUPABASE_URL,
    SUPABASE_SERVICE_ROLE_KEY,
    PROJECT_ROOT
)

LOCAL_DB_PATH = PROJECT_ROOT / "data" / "local_db.json"
LOCAL_DB_PATH.parent.mkdir(parents=True, exist_ok=True)


def _normalize_text(text: str) -> str:
    """Normalizes titles/descriptions for similarity checks across runs."""
    clean = re.sub(r"https?://\S+", " ", (text or "").lower())
    clean = re.sub(r"#\S+", " ", clean)
    clean = re.sub(r"\b(?:part|teil|partie|parte)\s*\d+\s*/\s*\d+\b", " ", clean)
    clean = re.sub(r"[^\w\s]", " ", clean)
    return " ".join(clean.split())


def compute_text_similarity(a: str, b: str) -> float:
    """Returns conservative max(SequenceMatcher ratio, Jaccard word overlap) in [0.0, 1.0]."""
    na = _normalize_text(a)
    nb = _normalize_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq_ratio = SequenceMatcher(None, na, nb).ratio()
    wa = set(na.split())
    wb = set(nb.split())
    jacc = len(wa & wb) / max(1, len(wa | wb)) if (len(wa) >= 3 and len(wb) >= 3) else 0.0
    return max(seq_ratio, jacc)

class DatabaseManager:
    def __init__(self):
        self.supabase = None
        self._init_client()
        self._init_local_db()

    def _init_client(self):
        if SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY:
            try:
                from supabase import create_client
                self.supabase = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
            except Exception as e:
                print(f"[WARN] Supabase client init failed: {e}")
                self.supabase = None

    def _init_local_db(self):
        if not LOCAL_DB_PATH.exists():
            default_data = {
                "settings": {
                    "master_mode": "full_auto",
                    "shorts_engine_enabled": True,
                    "long_engine_enabled": True,
                    "yt_enabled": True,
                    "fb_enabled": True,
                    "tt_enabled": True,
                    "daily_shorts_count": 1,
                    "long_video_days": ["Mon", "Wed", "Fri"],
                    "posting_times_bst": ["22:00", "02:00"],
                    "is_paused": False,
                    "custom_topic_queue": [],
                    "last_title_style": ""
                },
                "used_topics": [],
                "used_media_ids": [],
                "videos": [],
                "activity_logs": [],
                "locks": {},
                "language_history": {},
                "series_state": {},
                "slot_registry": {}
            }
            with open(LOCAL_DB_PATH, "w", encoding="utf-8") as f:
                json.dump(default_data, f, indent=2)

    def _read_local(self) -> dict:
        try:
            with open(LOCAL_DB_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"used_topics": [], "used_media_ids": [], "videos": [], "settings": {}}

    def _write_local(self, data: dict):
        try:
            with open(LOCAL_DB_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"[WARN] Could not write to local DB: {e}")

    # ==========================================
    # LAYER 1: Anti-Duplicate Topic & Script Lock
    # ==========================================

    def get_used_topics(self) -> List[Dict[str, str]]:
        """Returns list of all previously used topics and slugs."""
        if self.supabase:
            try:
                res = self.supabase.table("used_topics").select("topic_slug, core_subject, title, script_hash").execute()
                if res.data:
                    return res.data
            except Exception as e:
                pass
        
        # Fallback to local db
        local = self._read_local()
        return local.get("used_topics", [])

    def is_topic_or_script_duplicate(
        self,
        topic_slug: str,
        script_hash: str,
        title: str = "",
        core_subject: str = "",
        description: str = "",
        hashtags: Optional[List[str]] = None,
        lang: str = "en",
        similarity_threshold: float = 0.65,
    ) -> bool:
        """
        Multi-layer anti-duplicate shield (>65% similarity blocker). Checks:
        1. Topic slug match
        2. Exact script SHA256 hash match
        3. Title similarity (>65%) across global & per-language history
        4. Core scientific subject similarity (>65%)
        5. Normalized description signature / >65% description similarity
        6. Exact or >65% overlapping hashtag sets per language
        """
        topics = self.get_used_topics()
        norm_title = _normalize_text(title)
        norm_subject = _normalize_text(core_subject)
        desc_sig = hashlib.sha256(_normalize_text(description).encode("utf-8")).hexdigest() if description else ""
        tag_set = {t.lower().lstrip("#") for t in (hashtags or []) if t and isinstance(t, str)}

        for t in topics:
            if t.get("topic_slug") == topic_slug or t.get("script_hash") == script_hash:
                return True
            if norm_title and compute_text_similarity(norm_title, t.get("title", "")) >= similarity_threshold:
                return True
            if norm_subject and compute_text_similarity(norm_subject, t.get("core_subject", "")) >= similarity_threshold:
                return True

        local = self._read_local()
        lang_entries = local.get("language_history", {}).get((lang or "en").lower(), [])
        for entry in lang_entries:
            if entry.get("script_hash") == script_hash:
                return True
            if norm_title and compute_text_similarity(norm_title, entry.get("normalized_title", "")) >= similarity_threshold:
                return True
            if desc_sig and entry.get("description_signature") == desc_sig:
                return True
            if description and entry.get("description_preview"):
                if compute_text_similarity(description[:300], entry.get("description_preview", "")) >= similarity_threshold:
                    return True
            if tag_set and entry.get("hashtag_set"):
                prev_tags = {x.lower().lstrip("#") for x in entry.get("hashtag_set", [])}
                if prev_tags and len(tag_set & prev_tags) / max(1, len(tag_set | prev_tags)) > similarity_threshold:
                    return True

        return False

    def record_used_topic(
        self,
        topic_slug: str,
        core_subject: str,
        title: str,
        script_hash: str,
        video_type: str,
        lang: str = "en",
        description: str = "",
        hashtags: Optional[List[str]] = None,
    ):
        """Permanently records used topic & per-language uniqueness signatures."""
        now_iso = datetime.now(timezone.utc).isoformat()
        row = {
            "topic_slug": topic_slug,
            "core_subject": core_subject,
            "title": title,
            "script_hash": script_hash,
            "video_type": video_type,
            "created_at": now_iso,
        }
        if self.supabase:
            try:
                self.supabase.table("used_topics").insert(row).execute()
            except Exception:
                pass

        local = self._read_local()
        local.setdefault("used_topics", []).append(row)
        lang_key = (lang or "en").lower()
        lang_hist = local.setdefault("language_history", {}).setdefault(lang_key, [])
        lang_hist.append({
            "topic_slug": topic_slug,
            "core_subject": core_subject,
            "script_hash": script_hash,
            "normalized_title": _normalize_text(title),
            "description_signature": hashlib.sha256(_normalize_text(description).encode("utf-8")).hexdigest() if description else "",
            "description_preview": (description or "")[:300],
            "hashtag_set": list(hashtags or []),
            "video_type": video_type,
            "created_at": now_iso,
        })
        # Keep bounded per-language history while preserving latest 250 entries cleanly
        if len(lang_hist) > 250:
            local["language_history"][lang_key] = lang_hist[-250:]
        self._write_local(local)

    def get_next_series_info(self, lang: str = "en") -> Dict[str, Any]:
        """Returns the current 5-part mini-series counter (part 1..5) for a language."""
        local = self._read_local()
        state = local.get("series_state", {}).get((lang or "en").lower(), {})
        cur_series = int(state.get("series_number", 1))
        next_part = int(state.get("next_part", 1))
        if next_part < 1 or next_part > 5:
            next_part = 1
        return {
            "series_number": cur_series,
            "part": next_part,
            "total_parts": 5,
            "series_theme": state.get("series_theme", ""),
        }

    def advance_series_state(self, lang: str, series_number: int, completed_part: int, series_theme: str = ""):
        """Advances 5-part mini-series state after a Short publishes."""
        local = self._read_local()
        lang_key = (lang or "en").lower()
        if completed_part >= 5:
            new_series = series_number + 1
            new_part = 1
            new_theme = ""
        else:
            new_series = series_number
            new_part = completed_part + 1
            new_theme = series_theme
        local.setdefault("series_state", {})[lang_key] = {
            "series_number": new_series,
            "next_part": new_part,
            "series_theme": new_theme,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._write_local(local)

    def record_slot_publish(
        self,
        lang: str,
        slot: str,
        publish_date_bdt: str,
        payload: Dict[str, Any],
    ):
        """Records daily published/scheduled video IDs and links per (lang, date_bdt, slot)."""
        local = self._read_local()
        reg = local.setdefault("slot_registry", {})
        day_bucket = reg.setdefault(publish_date_bdt, {}).setdefault((lang or "en").lower(), {})
        day_bucket[slot] = {
            **payload,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        # Prune slot_registry older than last 21 dates to stay compact
        all_dates = sorted(reg.keys())
        if len(all_dates) > 21:
            for old_d in all_dates[:-21]:
                reg.pop(old_d, None)
        self._write_local(local)

    def get_daily_long_video(self, lang: str, publish_date_bdt: str) -> Optional[Dict[str, Any]]:
        """Returns that day's scheduled/published Long Video info for (lang, publish_date_bdt)."""
        local = self._read_local()
        return local.get("slot_registry", {}).get(publish_date_bdt, {}).get((lang or "en").lower(), {}).get("long")

    def has_slot_published(self, lang: str, slot: str, publish_date_bdt: str) -> bool:
        """Checks if this exact (lang, date_bdt, slot) already published to block duplicate cron reruns."""
        local = self._read_local()
        entry = local.get("slot_registry", {}).get(publish_date_bdt, {}).get((lang or "en").lower(), {}).get(slot)
        return bool(entry and (entry.get("yt_video_id") or entry.get("fb_video_id")))

    def check_short_cap_and_gap(
        self,
        lang: str,
        target_utc: datetime,
        max_per_24h: int = 3,
        min_gap_hours: float = 3.75,
    ) -> Tuple[bool, str]:
        """
        Enforces rolling 24h cap (<=3 Shorts/Reels) and minimum gap (>=3.75h) per language
        to prevent calendar/timezone cap violations and reach-splitting clusters.
        """
        local = self._read_local()
        reg = local.get("slot_registry", {})
        lang_key = (lang or "en").lower()
        target_ts = target_utc.astimezone(timezone.utc).timestamp()

        short_times: List[float] = []
        for date_str, langs_map in reg.items():
            slots_map = (langs_map or {}).get(lang_key) or {}
            for s_name, s_info in slots_map.items():
                if s_name not in ("short1", "short2", "short3") or not isinstance(s_info, dict):
                    continue
                if not (s_info.get("yt_video_id") or s_info.get("fb_video_id")):
                    continue
                pub_iso = s_info.get("publish_at_utc") or s_info.get("recorded_at")
                if pub_iso:
                    try:
                        dt = datetime.fromisoformat(str(pub_iso).replace("Z", "+00:00"))
                        short_times.append(dt.astimezone(timezone.utc).timestamp())
                    except Exception:
                        pass

        recent_24h = [t for t in short_times if abs(target_ts - t) <= 86400]
        if len(recent_24h) >= max_per_24h:
            return False, f"Rolling 24h cap reached ({len(recent_24h)}/{max_per_24h}) for {lang_key.upper()}"

        for t in short_times:
            gap_h = abs(target_ts - t) / 3600.0
            if gap_h < min_gap_hours:
                return False, f"Minimum Short gap < {min_gap_hours}h ({gap_h:.2f}h) for {lang_key.upper()}"

        return True, "OK"

    # ==========================================
    # LAYER 3: Used Stock Media Tracking
    # ==========================================

    def get_used_media_ids(self) -> Set[str]:
        """Returns set of all previously used stock footage clip IDs."""
        used = set()
        if self.supabase:
            try:
                res = self.supabase.table("used_media_ids").select("clip_id").execute()
                if res.data:
                    for r in res.data:
                        used.add(str(r["clip_id"]))
                    return used
            except Exception:
                pass
        
        local = self._read_local()
        for r in local.get("used_media_ids", []):
            used.add(str(r.get("clip_id")))
        return used

    def record_used_media_id(self, clip_id: str, provider: str):
        """Records stock media ID so it is never reused in future videos."""
        row = {
            "clip_id": str(clip_id),
            "provider": provider,
            "used_at": datetime.now(timezone.utc).isoformat()
        }
        if self.supabase:
            try:
                self.supabase.table("used_media_ids").insert(row).execute()
            except Exception:
                pass
        
        local = self._read_local()
        local.setdefault("used_media_ids", []).append(row)
        self._write_local(local)

    # ==========================================
    # LAYER 2: Video Queue & Idempotent Publishing
    # ==========================================

    def create_video_record(self, data: Dict[str, Any]) -> str:
        """Inserts a new video into review queue."""
        vid_id = data.get("id") or hashlib.md5(f"{data.get('title')}{time.time()}".encode()).hexdigest()
        data["id"] = vid_id
        data.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        data.setdefault("updated_at", datetime.now(timezone.utc).isoformat())
        data.setdefault("review_status", "pending_review")
        data.setdefault("yt_status", "pending")
        data.setdefault("fb_status", "pending")
        data.setdefault("tt_status", "pending")

        if self.supabase:
            try:
                self.supabase.table("videos").insert(data).execute()
            except Exception:
                pass

        local = self._read_local()
        local.setdefault("videos", []).append(data)
        self._write_local(local)
        return vid_id

    def update_video_status(self, video_id: str, updates: Dict[str, Any]):
        """Updates video record status or platform IDs."""
        updates["updated_at"] = datetime.now(timezone.utc).isoformat()
        if self.supabase:
            try:
                self.supabase.table("videos").update(updates).eq("id", video_id).execute()
            except Exception:
                pass

        local = self._read_local()
        for v in local.get("videos", []):
            if v.get("id") == video_id:
                v.update(updates)
                break
        self._write_local(local)

    # ==========================================
    # LAYER 4: Concurrency Locks & Logging
    # ==========================================

    def acquire_lock(self, lock_name: str, locked_by: str = "worker") -> bool:
        """Acquires job lock to prevent parallel double-executions."""
        local = self._read_local()
        lock = local.setdefault("locks", {}).get(lock_name, {})
        is_locked = lock.get("is_locked", False)
        locked_at = lock.get("locked_at", 0)

        # Timeout after 30 minutes if orphaned
        if is_locked and (time.time() - locked_at < 1800):
            return False

        local["locks"][lock_name] = {
            "is_locked": True,
            "locked_at": time.time(),
            "locked_by": locked_by
        }
        self._write_local(local)
        return True

    def release_lock(self, lock_name: str):
        """Releases job lock."""
        local = self._read_local()
        if lock_name in local.get("locks", {}):
            local["locks"][lock_name]["is_locked"] = False
            self._write_local(local)

    def log_activity(self, level: str, action: str, message: str, details: Optional[Dict] = None):
        """Logs system activity & errors."""
        entry = {
            "level": level,
            "action": action,
            "message": message,
            "details": details or {},
            "created_at": datetime.now(timezone.utc).isoformat()
        }
        print(f"[{level.upper()}] [{action}] {message}")
        if self.supabase:
            try:
                self.supabase.table("activity_logs").insert(entry).execute()
            except Exception:
                pass
        local = self._read_local()
        local.setdefault("activity_logs", []).append(entry)
        self._write_local(local)

    def get_dashboard_settings(self) -> Dict[str, Any]:
        """Loads dashboard settings."""
        if self.supabase:
            try:
                res = self.supabase.table("dashboard_settings").select("*").eq("id", 1).execute()
                if res.data:
                    return res.data[0]
            except Exception:
                pass
        local = self._read_local()
        settings = local.get("settings", {})
        
        # Priority 1: Environment variable (Guarantees Full Auto in Cloud Runners)
        env_mode = os.getenv("MASTER_MODE")
        if env_mode:
            settings["master_mode"] = env_mode
        elif not settings.get("master_mode"):
            settings["master_mode"] = "full_auto"
            
        return settings

# Singleton instance
db = DatabaseManager()

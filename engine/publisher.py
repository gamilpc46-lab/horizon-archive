"""
Horizon Archive - Social Publishing Module
Publishes localized videos across 7 YouTube channels & 7 Facebook Pages with:
- Language-specific defaultLanguage & defaultAudioLanguage YouTube seeding
- Quota-resilient YouTube error handling (never blocks Facebook publishing on quotaExceeded)
- Randomized 3-12 minute API jitter during 6h pre-scheduled runs
- Dynamic topic-specific hashtags (no static tag spam) and ZERO automated comment posting
- Long-video top description CTA & Facebook caption CTA for 3rd daily Shorts
"""

import os
import re
import random
import time
import unicodedata
from datetime import datetime, timedelta, timezone
import requests
from typing import Dict, Any, Optional

from engine.config import (
    YOUTUBE_CLIENT_ID,
    YOUTUBE_CLIENT_SECRET,
    TIKTOK_CLIENT_KEY,
    TIKTOK_CLIENT_SECRET,
    TIKTOK_ACCESS_TOKEN,
    TIKTOK_REFRESH_TOKEN,
    ENABLE_YOUTUBE_AUTO_COMMENT,
    get_youtube_refresh_token,
    get_facebook_credentials,
    get_channel_profile,
)
from engine.comments_manager import (
    add_video_to_youtube_master_playlist,
    build_first_comment,
    enqueue_pending_comment,
)


YT_LANG_CODES = {
    "en": "en",
    "es": "es",
    "de": "de",
    "fr": "fr",
    "pt": "pt",
    "ja": "ja",
    "ko": "ko",
}

LONG_CTA_PREFIX = {
    "en": "Watch the full investigation here:",
    "es": "Mira la investigación completa aquí:",
    "de": "Die vollständige Dokumentation hier ansehen:",
    "fr": "Regardez l'enquête complète ici :",
    "pt": "Assista à investigação completa aqui:",
    "ja": "本編の完全解説はこちら：",
    "ko": "전체 다큐멘터리 본편 보기:",
}


def _apply_api_jitter(schedule_time_utc: Optional[datetime], context: str = ""):
    """Sleeps randomized 3-12 minutes between API calls when running >=30 mins ahead of schedule."""
    if os.getenv("DISABLE_JITTER") == "1" or not schedule_time_utc:
        return
    remaining_sec = schedule_time_utc.timestamp() - time.time()
    if remaining_sec > 1800:
        jitter_sec = random.randint(180, 720)
        print(f"[*] Applying {jitter_sec}s ({jitter_sec / 60:.1f}m) anti-burst jitter {context}...")
        time.sleep(jitter_sec)


class SocialPublisher:
    def __init__(self):
        pass

    def get_youtube_access_token(self, lang: str = "en") -> Optional[str]:
        """Exchanges long-lived refresh token for a fresh short-lived YouTube access token."""
        refresh_token = get_youtube_refresh_token(lang)
        if not (YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET and refresh_token):
            return None

        url = "https://oauth2.googleapis.com/token"
        data = {
            "client_id": YOUTUBE_CLIENT_ID,
            "client_secret": YOUTUBE_CLIENT_SECRET,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        try:
            resp = requests.post(url, data=data, timeout=15)
            if resp.status_code == 200:
                return resp.json().get("access_token")
            print(f"[ERROR] Failed refreshing YouTube token for '{lang}': {resp.text}")
            return None
        except Exception as e:
            print(f"[ERROR] YouTube token request exception for '{lang}': {e}")
            return None

    def publish_to_youtube(
        self,
        video_path: str,
        title: str,
        description: str,
        tags: list,
        thumbnail_path: Optional[str] = None,
        is_shorts: bool = True,
        schedule_time_utc: Optional[datetime] = None,
        lang: str = "en",
        hashtags: Optional[list] = None,
        linked_long_url: Optional[str] = None,
        core_subject: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Uploads video to YouTube with pre-upload file validation, quotaExceeded isolation, scheduling, and top CTA link."""
        if not video_path or not os.path.exists(video_path) or os.path.getsize(video_path) < 10240:
            return {"status": "failed", "platform": "youtube", "error": f"Invalid or empty MP4 file: {video_path}"}
        token = self.get_youtube_access_token(lang)
        if not token:
            print(f"[INFO] YouTube credentials missing for '{lang}'. Skipping YouTube.")
            return {"status": "skipped", "platform": "youtube", "reason": f"No YouTube token for '{lang}'"}

        chan_name = get_channel_profile(lang).get("name", f"Horizon Archive ({lang.upper()})")
        print(f"[*] Initiating YouTube upload for [{chan_name}]: {title}...")
        init_url = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(os.path.getsize(video_path)),
        }

        should_schedule = bool(schedule_time_utc and (schedule_time_utc.timestamp() - time.time()) > 720)
        iso_publish_time = schedule_time_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z") if should_schedule else None

        status_payload: Dict[str, Any] = {
            "selfDeclaredMadeForKids": False,
            "embeddable": True,
            "publicStatsViewable": True,
        }
        if should_schedule:
            status_payload["privacyStatus"] = "private"
            status_payload["publishAt"] = iso_publish_time
        else:
            status_payload["privacyStatus"] = "public"

        yt_lang = YT_LANG_CODES.get(lang.lower(), "en")
        # Strip timestamps so YouTube never generates chapter badges above the playbar
        clean_desc = re.sub(r'(?m)^\s*(?:\(?\d{1,2}:\d{2}(?::\d{2})?\)?|\d{1,2}:\d{2})\s*[-–—:]?.*$', '', description)
        clean_desc = re.sub(r'\n{3,}', '\n\n', clean_desc).strip()

        if is_shorts and linked_long_url:
            cta_hdr = LONG_CTA_PREFIX.get(lang.lower(), LONG_CTA_PREFIX["en"])
            clean_desc = f"{cta_hdr} {linked_long_url}\n\n{clean_desc}".strip()

        # Smart word-boundary title fitting:
        # Shorts -> "<Hook Title> #Shorts #<Tag1> #<Tag2> #<Tag3> #<Tag4>" within 100 chars without cutting words
        # Long   -> clean URL-free curiosity title <= 100 chars
        raw_title = re.sub(r"(?:https?://|www\.)\S+", "", title or "", flags=re.IGNORECASE).strip(" -–—|:")
        clean_tags: list = []
        if hashtags:
            seen_ht = set()
            for h in hashtags:
                ht = h.strip()
                if not ht:
                    continue
                if not ht.startswith("#"):
                    ht = f"#{ht}"
                ht = re.sub(r"\s+", "", ht)
                if ht.lower() not in seen_ht:
                    seen_ht.add(ht.lower())
                    clean_tags.append(ht)

        if is_shorts:
            base_title = re.sub(r"#shorts\b", "", raw_title, flags=re.IGNORECASE).strip(" -–—|:")
            if len(base_title) > 68:
                words = base_title[:69].rsplit(" ", 1)
                base_title = words[0].strip() if len(words) > 1 and words[0].strip() else base_title[:68].strip()
            title_parts = [base_title, "#Shorts"]
            for ht in clean_tags:
                if ht.lower() == "#shorts":
                    continue
                candidate = " ".join(title_parts + [ht])
                if len(candidate) <= 100 and len(title_parts) < 6:
                    title_parts.append(ht)
            final_title = " ".join(title_parts)[:100].strip()

            desc_tags = list(clean_tags[:4])
            if "#shorts" not in [t.lower() for t in desc_tags]:
                desc_tags = ["#Shorts"] + desc_tags
            tag_block = " ".join(desc_tags[:5])
        else:
            if len(raw_title) > 100:
                words = raw_title[:101].rsplit(" ", 1)
                final_title = words[0].strip() if len(words) > 1 and words[0].strip() else raw_title[:100].strip()
            else:
                final_title = raw_title
            tag_block = " ".join(clean_tags[:5])

        if tag_block and tag_block not in clean_desc:
            clean_desc = f"{clean_desc}\n\n{tag_block}".strip()

        # YouTube forbids '<' and '>' in snippet title/description/tags and enforces <=500 total chars across tags
        final_title = re.sub(r"[<>]", "", final_title).strip()
        clean_desc = re.sub(r"[<>]", "", clean_desc).strip()

        clean_seo_tags = []
        seen_seo = set()
        total_tag_chars = 0
        for t in (tags or []):
            ts = re.sub(r"[<>]", "", str(t)).strip()
            if ts and ts.lower() not in seen_seo:
                # Account for quotes/comma overhead per tag safely under YouTube's 500-char limit
                add_cost = len(ts) + (3 if " " in ts else 1)
                if total_tag_chars + add_cost > 460:
                    continue
                seen_seo.add(ts.lower())
                clean_seo_tags.append(ts)
                total_tag_chars += add_cost
            if len(clean_seo_tags) >= 20:
                break

        body = {
            "snippet": {
                "title": final_title[:100],
                "description": clean_desc[:5000],
                "tags": clean_seo_tags[:20],
                "categoryId": "28",
                "defaultLanguage": yt_lang,
                "defaultAudioLanguage": yt_lang,
            },
            "status": status_payload,
        }

        try:
            init_resp = requests.post(init_url, headers=headers, json=body, timeout=20)
            if init_resp.status_code != 200:
                err_txt = init_resp.text or ""
                if "quotaExceeded" in err_txt or "uploadLimitExceeded" in err_txt or init_resp.status_code == 403:
                    print(f"[WARN] YouTube quota/limit hit for [{lang.upper()}]: {err_txt[:180]}. Continuing cleanly to Facebook...")
                    return {"status": "quota_exceeded", "platform": "youtube", "error": err_txt[:300]}
                print(f"[WARN] YouTube init failed [{lang.upper()}] ({init_resp.status_code}): {err_txt[:180]}")
                return {"status": "failed", "platform": "youtube", "error": err_txt[:300]}

            upload_url = init_resp.headers.get("Location")
            if not upload_url:
                return {"status": "failed", "platform": "youtube", "error": "No upload URL returned by YouTube"}

            with open(video_path, "rb") as f:
                upload_resp = requests.put(
                    upload_url,
                    headers={"Content-Type": "video/mp4"},
                    data=f,
                    timeout=600,
                )

            if upload_resp.status_code in [200, 201]:
                res_data = upload_resp.json()
                video_id = res_data.get("id")
                print(f"[✓] Uploaded to YouTube [{lang.upper()}]! Video ID: {video_id}")

                if not is_shorts and thumbnail_path and os.path.exists(thumbnail_path):
                    try:
                        thumb_url = f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}"
                        with open(thumbnail_path, "rb") as tf:
                            t_resp = requests.post(
                                thumb_url,
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"},
                                data=tf,
                                timeout=30,
                            )
                        if t_resp.status_code in (200, 201):
                            print(f"[✓] Custom Thumbnail uploaded to YouTube [{lang.upper()}]!")
                        else:
                            print(f"[WARN] Thumbnail upload returned {t_resp.status_code}: {t_resp.text[:200]}")
                    except Exception as te:
                        print(f"[WARN] Thumbnail upload failed: {te}")

                if should_schedule and iso_publish_time:
                    print(f"[*] ⏰ YouTube [{lang.upper()}] scheduled for exact release: {iso_publish_time}")

                playlist_id = None
                if not is_shorts and video_id:
                    try:
                        playlist_id = add_video_to_youtube_master_playlist(lang, video_id, access_token=token)
                    except Exception as pe:
                        print(f"[WARN] Master playlist error [{lang.upper()}]: {pe}")
                    if ENABLE_YOUTUBE_AUTO_COMMENT:
                        try:
                            eff_pub_utc = schedule_time_utc if (should_schedule and schedule_time_utc) else datetime.now(timezone.utc)
                            c_text = build_first_comment(
                                "youtube",
                                lang,
                                core_subject or final_title,
                                title=final_title,
                                playlist_id=playlist_id,
                            )
                            enqueue_pending_comment("youtube", lang, str(video_id), eff_pub_utc, c_text)
                        except Exception as ce:
                            print(f"[WARN] YouTube comment queue skipped [{lang.upper()}]: {ce}")
                    else:
                        print(f"[INFO] YouTube auto-comment disabled by config (ENABLE_YOUTUBE_AUTO_COMMENT=False) [{lang.upper()}].")

                yt_link = (
                    f"https://www.youtube.com/shorts/{video_id}"
                    if is_shorts
                    else f"https://www.youtube.com/watch?v={video_id}"
                )
                return {
                    "status": "success",
                    "platform": "youtube",
                    "video_id": video_id,
                    "playlist_id": playlist_id,
                    "link": yt_link,
                    "scheduled": should_schedule,
                }
            else:
                err_txt = upload_resp.text or ""
                if "quotaExceeded" in err_txt or "uploadLimitExceeded" in err_txt or upload_resp.status_code == 403:
                    print(f"[WARN] YouTube upload quota hit for [{lang.upper()}]: {err_txt[:180]}. Continuing cleanly to Facebook...")
                    return {"status": "quota_exceeded", "platform": "youtube", "error": err_txt[:300]}
                return {"status": "failed", "platform": "youtube", "error": err_txt[:300]}

        except Exception as e:
            err_s = str(e)
            if "quotaExceeded" in err_s:
                print(f"[WARN] YouTube quotaExceeded exception for [{lang.upper()}]: {err_s[:180]}. Continuing...")
                return {"status": "quota_exceeded", "platform": "youtube", "error": err_s[:300]}
            print(f"[WARN] YouTube exception [{lang.upper()}]: {err_s[:180]}")
            return {"status": "failed", "platform": "youtube", "error": err_s[:300]}

    def publish_to_facebook(
        self,
        video_path: str,
        title: str,
        description: str,
        is_shorts: bool = True,
        schedule_time_utc: Optional[datetime] = None,
        lang: str = "en",
        thumbnail_path: Optional[str] = None,
        hashtags: Optional[list] = None,
        linked_long_url: Optional[str] = None,
        core_subject: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Publishes Reel (9:16) or Horizontal Video (16:9) to Facebook Page cleanly with pre-upload MP4 validation."""
        if not video_path or not os.path.exists(video_path) or os.path.getsize(video_path) < 10240:
            return {"status": "failed", "platform": "facebook", "error": f"Invalid or empty MP4 file: {video_path}"}
        page_id, page_token = get_facebook_credentials(lang)
        if not (page_id and page_token):
            print(f"[INFO] Facebook credentials missing for '{lang}'. Skipping Facebook.")
            return {"status": "skipped", "platform": "facebook", "reason": f"Missing FB credentials for '{lang}'"}

        chan_name = get_channel_profile(lang).get("name", f"Horizon Archive ({lang.upper()})")
        print(f"[*] Publishing to Facebook [{chan_name}] ({'Reel 9:16' if is_shorts else 'Video 16:9'})...")
        try:
            # Strip ALL URLs from Facebook captions (never put any URL/link on FB Reels)
            clean_desc = re.sub(r"(?:https?://|www\.)\S+", "", description or "", flags=re.IGNORECASE).strip()

            if is_shorts:
                # Strictly 3-part Facebook caption:
                # (a) Title (1 short catchy line, NO #hashtags)
                # (b) Description (1 short paragraph, max 2-3 lines)
                # (c) 1 clean bottom block of 4-5 accent-deduplicated hashtags
                raw_title = re.sub(r"(?:https?://|www\.)\S+", "", title or "", flags=re.IGNORECASE)
                raw_title = re.sub(r"#\S+", "", raw_title).strip(" -–—|:")
                fb_title = raw_title.splitlines()[0].strip() if raw_title else ""

                label_pat = re.compile(r"^(?:line|linha|ligne|zeile|l[ií]nea|hook)\s*\d*\s*[:\-–—]\s*", flags=re.IGNORECASE)
                no_hash_desc = re.sub(r"#\S+", "", clean_desc)
                hook_lines = [label_pat.sub("", ln.strip()).strip() for ln in no_hash_desc.splitlines() if ln.strip()]
                hook_lines = [ln for ln in hook_lines if ln]
                fb_body = " ".join(hook_lines[:3]).strip()
                if not fb_body:
                    fb_body = fb_title

                def _fold_tag(tag_str: str) -> str:
                    nfkd = unicodedata.normalize("NFKD", tag_str.lower())
                    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))

                clean_tags = []
                seen_fb = set()
                if hashtags:
                    for h in hashtags:
                        ht = re.sub(r"\s+", "", str(h).strip())
                        if not ht:
                            continue
                        if not ht.startswith("#"):
                            ht = f"#{ht}"
                        folded = _fold_tag(ht)
                        if folded not in seen_fb and folded not in ("#shorts", "#reels"):
                            seen_fb.add(folded)
                            clean_tags.append(ht)
                        if len(clean_tags) >= 5:
                            break
                tag_block = " ".join(clean_tags[:5])
                parts = [p for p in (fb_title, fb_body, tag_block) if p]
                clean_desc = "\n\n".join(parts)
            else:
                raw_title = re.sub(r"(?:https?://|www\.)\S+", "", title or "", flags=re.IGNORECASE)
                raw_title = re.sub(r"#\S+", "", raw_title).strip(" -–—|:")
                fb_title = raw_title.splitlines()[0].strip() if raw_title else ""

                no_hash_desc = re.sub(r"#\S+", "", clean_desc)
                desc_lines = [ln.strip() for ln in no_hash_desc.splitlines() if ln.strip()]
                fb_body = " ".join(desc_lines[:3]).strip()
                if len(fb_body) > 360:
                    fb_body = fb_body[:357].rsplit(" ", 1)[0].strip() + "..."

                def _fold_tag(tag_str: str) -> str:
                    nfkd = unicodedata.normalize("NFKD", tag_str.lower())
                    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))

                clean_tags = []
                seen_fb = set()
                if hashtags:
                    for h in hashtags:
                        ht = re.sub(r"\s+", "", str(h).strip())
                        if not ht:
                            continue
                        if not ht.startswith("#"):
                            ht = f"#{ht}"
                        folded = _fold_tag(ht)
                        if folded not in seen_fb and folded not in ("#shorts", "#reels"):
                            seen_fb.add(folded)
                            clean_tags.append(ht)
                        if len(clean_tags) >= 5:
                            break
                tag_block = " ".join(clean_tags[:5])
                parts = [p for p in (fb_title, fb_body, tag_block) if p]
                clean_desc = "\n\n".join(parts)

            if is_shorts:
                res = self._publish_fb_reel(
                    page_id=page_id,
                    page_token=page_token,
                    video_path=video_path,
                    title=title,
                    clean_desc=clean_desc,
                    lang=lang,
                    schedule_time_utc=schedule_time_utc,
                )
            else:
                res = self._publish_fb_chunked_video(
                    page_id=page_id,
                    page_token=page_token,
                    video_path=video_path,
                    title=title,
                    clean_desc=clean_desc,
                    lang=lang,
                    schedule_time_utc=schedule_time_utc,
                    thumbnail_path=thumbnail_path,
                )

            if res.get("status") == "success" and res.get("video_id"):
                try:
                    eff_pub_utc = schedule_time_utc if (res.get("scheduled") and schedule_time_utc) else datetime.now(timezone.utc)
                    c_text = build_first_comment("facebook", lang, core_subject or title, title=title)
                    enqueue_pending_comment(
                        "facebook", lang, str(res["video_id"]), eff_pub_utc, c_text, post_id=res.get("post_id")
                    )
                except Exception as ce:
                    print(f"[WARN] Facebook comment queue skipped [{lang.upper()}]: {ce}")

            return res

        except Exception as e:
            print(f"[ERROR] Facebook publish exception [{lang.upper()}]: {e}")
            return {"status": "failed", "platform": "facebook", "error": str(e)}

    def _remux_mp4_for_meta(self, video_path: str, lang: str) -> Optional[str]:
        """Creates a clean faststart MP4 with re-encoded AAC audio for Meta rupload recovery."""
        import subprocess
        from engine.config import FFMPEG_EXE, TEMP_DIR

        remux_path = str(TEMP_DIR / f"meta_heal_{lang}_{int(time.time())}.mp4")
        cmd = [
            FFMPEG_EXE, "-y", "-i", video_path,
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", remux_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0 and os.path.exists(remux_path) and os.path.getsize(remux_path) > 10000:
            return remux_path
        if os.path.exists(remux_path):
            try:
                os.remove(remux_path)
            except OSError:
                pass
        return None

    def _publish_fb_reel(
        self,
        page_id: str,
        page_token: str,
        video_path: str,
        title: str,
        clean_desc: str,
        lang: str,
        schedule_time_utc: Optional[datetime],
    ) -> Dict[str, Any]:
        """Uploads a 9:16 Facebook Reel with fresh-session retries, MP4 self-healing, and chunked fallback."""
        init_url = f"https://graph.facebook.com/v21.0/{page_id}/video_reels"
        backoff_secs = [0, 10, 22, 40]
        upload_path = video_path
        healed_path: Optional[str] = None
        last_error = "Unknown Facebook Reel upload failure"

        try:
            for attempt, delay in enumerate(backoff_secs, start=1):
                if delay > 0:
                    print(f"[*] Retrying Facebook Reel [{lang.upper()}] in {delay}s (attempt {attempt}/{len(backoff_secs)})...")
                    time.sleep(delay)

                if attempt == 3 and healed_path is None:
                    healed = self._remux_mp4_for_meta(video_path, lang)
                    if healed:
                        healed_path = healed
                        upload_path = healed_path
                        print(f"[*] Prepared faststart+AAC healed MP4 for Facebook Reel [{lang.upper()}] retry...")

                video_id = None
                try:
                    init_resp = requests.post(
                        init_url,
                        data={"upload_phase": "start", "access_token": page_token},
                        timeout=25,
                    )
                    init_res = init_resp.json()
                    video_id = init_res.get("video_id")
                    upload_url = init_res.get("upload_url")
                    if not (video_id and upload_url):
                        last_error = f"Start HTTP {init_resp.status_code}: {init_res}"
                        print(f"[WARN] FB Reel start failed [{lang.upper()}] (attempt {attempt}): {last_error}")
                        continue

                    file_size = os.path.getsize(upload_path)
                    headers = {
                        "Authorization": f"OAuth {page_token}",
                        "offset": "0",
                        "file_size": str(file_size),
                        "Content-Length": str(file_size),
                        "Content-Type": "application/octet-stream",
                    }
                    with open(upload_path, "rb") as vf:
                        up_res = requests.post(upload_url, headers=headers, data=vf, timeout=300)

                    if up_res.status_code not in (200, 201):
                        last_error = f"Upload HTTP {up_res.status_code}: {up_res.text[:300]}"
                        print(f"[WARN] FB Reel rupload failed [{lang.upper()}] (attempt {attempt}): {last_error}")
                        self._cleanup_failed_fb_video(video_id, page_token)
                        continue

                    try:
                        up_json = up_res.json()
                        if up_json.get("success") is False or "error" in up_json:
                            last_error = f"Upload JSON error: {up_json}"
                            print(f"[WARN] FB Reel rupload JSON error [{lang.upper()}] (attempt {attempt}): {last_error}")
                            self._cleanup_failed_fb_video(video_id, page_token)
                            continue
                    except Exception:
                        pass

                    scheduled_ts = None
                    if schedule_time_utc and (schedule_time_utc.timestamp() - time.time()) > 720:
                        scheduled_ts = int(schedule_time_utc.timestamp())

                    pub_payload: Dict[str, Any] = {
                        "upload_phase": "finish",
                        "access_token": page_token,
                        "video_id": video_id,
                        "video_state": "SCHEDULED" if scheduled_ts else "PUBLISHED",
                        "description": clean_desc[:2000],
                        "defaultLanguage": lang.lower(),
                        "defaultAudioLanguage": lang.lower(),
                    }
                    if scheduled_ts:
                        pub_payload["scheduled_publish_time"] = scheduled_ts
                        print(f"[*] ⏰ Facebook Reel ({lang}) scheduled at timestamp {scheduled_ts}")

                    pub_res = requests.post(init_url, data=pub_payload, timeout=35).json()
                    if "error" in pub_res and scheduled_ts:
                        print(f"[WARN] FB Reel schedule rejected ({pub_res['error'].get('message')}), publishing live...")
                        pub_payload["video_state"] = "PUBLISHED"
                        pub_payload.pop("scheduled_publish_time", None)
                        pub_res = requests.post(init_url, data=pub_payload, timeout=35).json()

                    if "error" in pub_res:
                        last_error = f"Finish failed: {pub_res}"
                        print(f"[WARN] FB Reel finish failed [{lang.upper()}] (attempt {attempt}): {last_error}")
                        self._cleanup_failed_fb_video(video_id, page_token)
                        continue

                    try:
                        requests.post(
                            f"https://graph.facebook.com/v21.0/{video_id}",
                            data={
                                "access_token": page_token,
                                "content_category": "SCIENCE",
                                "default_language": lang.lower(),
                                "defaultLanguage": lang.lower(),
                                "defaultAudioLanguage": lang.lower(),
                            },
                            timeout=15,
                        )
                    except Exception:
                        pass

                    is_sched = (pub_payload.get("video_state") == "SCHEDULED")
                    fb_link = f"https://www.facebook.com/reel/{video_id}"
                    print(f"[✓] Facebook Reel Published/Scheduled [{lang.upper()}]: {pub_res}")
                    return {
                        "status": "success",
                        "platform": "facebook",
                        "video_id": video_id,
                        "post_id": pub_res.get("post_id"),
                        "link": fb_link,
                        "scheduled": is_sched,
                    }

                except Exception as exc:
                    last_error = str(exc)
                    print(f"[WARN] FB Reel exception [{lang.upper()}] (attempt {attempt}): {last_error}")
                    if video_id:
                        self._cleanup_failed_fb_video(video_id, page_token)

            print(
                f"[WARN] FB Reel endpoint failed after {len(backoff_secs)} attempts [{lang.upper()}]: {last_error}. "
                f"Falling back to graph-video chunked upload..."
            )
            fallback_res = self._publish_fb_chunked_video(
                page_id=page_id,
                page_token=page_token,
                video_path=upload_path,
                title=title,
                clean_desc=clean_desc,
                lang=lang,
                schedule_time_utc=schedule_time_utc,
                thumbnail_path=None,
            )
            if fallback_res.get("status") == "success":
                return fallback_res
            return {
                "status": "failed",
                "platform": "facebook",
                "error": f"{last_error} | Chunked fallback: {fallback_res.get('error', '')}",
            }
        finally:
            if healed_path and os.path.exists(healed_path):
                try:
                    os.remove(healed_path)
                except OSError:
                    pass

    @staticmethod
    def _cleanup_failed_fb_video(video_id: str, page_token: str) -> None:
        """Best-effort cleanup of an aborted Facebook Reel draft before starting a fresh session."""
        try:
            requests.delete(
                f"https://graph.facebook.com/v21.0/{video_id}",
                params={"access_token": page_token},
                timeout=10,
            )
        except Exception:
            pass

    def _publish_fb_chunked_video(
        self,
        page_id: str,
        page_token: str,
        video_path: str,
        title: str,
        clean_desc: str,
        lang: str,
        schedule_time_utc: Optional[datetime],
        thumbnail_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Resumable chunked upload via graph-video.facebook.com with session retry protection."""
        base_url = f"https://graph-video.facebook.com/v21.0/{page_id}/videos"
        file_size = os.path.getsize(video_path)
        chunk_size = 10 * 1024 * 1024  # 10MB chunks

        start_res: Dict[str, Any] = {}
        for attempt in range(1, 4):
            start_res = requests.post(
                base_url,
                data={
                    "upload_phase": "start",
                    "file_size": str(file_size),
                    "access_token": page_token,
                },
                timeout=30,
            ).json()
            if "upload_session_id" in start_res:
                break
            print(f"[WARN] FB chunked init attempt {attempt}/3 failed [{lang.upper()}]: {start_res}")
            if attempt < 3:
                time.sleep(attempt * 8)

        if "upload_session_id" not in start_res:
            return {"status": "failed", "platform": "facebook", "error": f"Init failed: {start_res}"}

        session_id = start_res["upload_session_id"]
        video_id = start_res.get("video_id")

        with open(video_path, "rb") as vf:
            start_offset = 0
            while start_offset < file_size:
                chunk = vf.read(chunk_size)
                if not chunk:
                    break
                transfer_res: Dict[str, Any] = {}
                for chunk_try in range(1, 4):
                    try:
                        transfer_res = requests.post(
                            base_url,
                            data={
                                "upload_phase": "transfer",
                                "upload_session_id": session_id,
                                "start_offset": str(start_offset),
                                "access_token": page_token,
                            },
                            files={"video_file_chunk": ("chunk.mp4", chunk, "application/octet-stream")},
                            timeout=120,
                        ).json()
                        if "error" not in transfer_res:
                            break
                    except Exception as ce:
                        transfer_res = {"error": {"message": str(ce)}}
                    print(f"[WARN] FB chunk transfer retry {chunk_try}/3 at offset {start_offset}: {transfer_res}")
                    time.sleep(chunk_try * 5)

                if "error" in transfer_res:
                    return {"status": "failed", "platform": "facebook", "error": f"Transfer failed: {transfer_res}"}
                start_offset = int(transfer_res.get("start_offset", start_offset + len(chunk)))

        effective_sched_ts = None
        if schedule_time_utc and (schedule_time_utc.timestamp() - time.time()) > 900:
            effective_sched_ts = int(schedule_time_utc.timestamp())

        finish_payload: Dict[str, Any] = {
            "upload_phase": "finish",
            "upload_session_id": session_id,
            "title": re.sub(r"#\S+", "", title or "").strip(" -–—|:")[:100],
            "description": clean_desc[:2000],
            "content_category": "SCIENCE",
            "default_language": lang.lower(),
            "defaultLanguage": lang.lower(),
            "defaultAudioLanguage": lang.lower(),
            "access_token": page_token,
        }
        if effective_sched_ts:
            finish_payload["published"] = "false"
            finish_payload["scheduled_publish_time"] = effective_sched_ts
            print(f"[*] ⏰ Facebook Video ({lang}) scheduled at timestamp {effective_sched_ts}")
        else:
            finish_payload["published"] = "true"

        finish_res = requests.post(base_url, data=finish_payload, timeout=60).json()
        if "error" in finish_res and effective_sched_ts:
            print(f"[WARN] FB Video schedule rejected ({finish_res['error'].get('message')}), publishing live...")
            finish_payload.pop("scheduled_publish_time", None)
            finish_payload["published"] = "true"
            finish_res = requests.post(base_url, data=finish_payload, timeout=60).json()

        if "error" in finish_res:
            return {"status": "failed", "platform": "facebook", "error": f"Finish failed: {finish_res}"}

        target_vid = video_id or finish_res.get("id")

        try:
            requests.post(
                f"https://graph.facebook.com/v21.0/{target_vid}",
                data={
                    "access_token": page_token,
                    "content_category": "SCIENCE",
                    "default_language": lang.lower(),
                    "defaultLanguage": lang.lower(),
                    "defaultAudioLanguage": lang.lower(),
                },
                timeout=15,
            )
        except Exception:
            pass

        if thumbnail_path and os.path.exists(thumbnail_path):
            try:
                thumb_url = f"https://graph.facebook.com/v21.0/{target_vid}/thumbnails"
                with open(thumbnail_path, "rb") as tf:
                    t_resp = requests.post(
                        thumb_url,
                        data={"access_token": page_token, "is_preferred": "true"},
                        files={"source": tf},
                        timeout=30,
                    )
                if t_resp.status_code in (200, 201):
                    print(f"[✓] Custom Thumbnail uploaded to Facebook [{lang.upper()}]!")
                else:
                    print(f"[WARN] FB Thumbnail upload returned {t_resp.status_code}: {t_resp.text[:200]}")
            except Exception as te:
                print(f"[WARN] FB Thumbnail upload failed: {te}")

        is_sched = bool(effective_sched_ts and finish_payload.get("published") != "true")
        fb_link = f"https://www.facebook.com/{page_id}/videos/{target_vid}/"
        print(f"[✓] Facebook Video Published/Scheduled [{lang.upper()}]: {finish_res}")
        return {
            "status": "success",
            "platform": "facebook",
            "video_id": target_vid,
            "link": fb_link,
            "scheduled": is_sched,
        }

    def get_tiktok_access_token(self) -> Optional[str]:
        if TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET and TIKTOK_REFRESH_TOKEN:
            try:
                url = "https://open.tiktokapis.com/v2/oauth/token/"
                data = {
                    "client_key": TIKTOK_CLIENT_KEY,
                    "client_secret": TIKTOK_CLIENT_SECRET,
                    "grant_type": "refresh_token",
                    "refresh_token": TIKTOK_REFRESH_TOKEN,
                }
                resp = requests.post(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=15)
                if resp.status_code == 200:
                    tok = resp.json().get("access_token")
                    if tok:
                        return tok
            except Exception as e:
                print(f"[WARN] TikTok token refresh failed: {e}")
        return TIKTOK_ACCESS_TOKEN or None

    def publish_to_tiktok(self, video_path: str, title: str, is_shorts: bool = True) -> Dict[str, Any]:
        token = self.get_tiktok_access_token()
        if not token:
            return {"status": "skipped", "reason": "Missing TikTok Access Token"}

        video_size = os.path.getsize(video_path)
        init_url = "https://open.tiktokapis.com/v2/post/publish/video/init/"
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"}

        publish_id = None
        upload_url = None
        privacy = "PUBLIC_TO_EVERYONE"
        for priv in ["PUBLIC_TO_EVERYONE", "SELF_ONLY"]:
            privacy = priv
            payload = {
                "post_info": {
                    "title": title[:150],
                    "privacy_level": priv,
                    "disable_duet": False,
                    "disable_comment": False,
                    "disable_stitch": False,
                    "video_cover_timestamp_ms": 1000,
                },
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": video_size,
                    "chunk_size": video_size,
                    "total_chunk_count": 1,
                },
            }
            try:
                init_res = requests.post(init_url, json=payload, headers=headers, timeout=20).json()
                err = init_res.get("error", {})
                if err.get("code") == "ok":
                    publish_id = init_res["data"].get("publish_id")
                    upload_url = init_res["data"].get("upload_url")
                    break
                if priv == "SELF_ONLY":
                    return {"status": "failed", "error": str(init_res)}
            except Exception as e:
                return {"status": "failed", "error": str(e)}

        if not (publish_id and upload_url):
            return {"status": "failed", "error": "Could not initialize TikTok upload"}

        try:
            with open(video_path, "rb") as vf:
                up_res = requests.put(
                    upload_url,
                    data=vf,
                    headers={"Content-Range": f"bytes 0-{video_size - 1}/{video_size}", "Content-Type": "video/mp4"},
                    timeout=300,
                )
            if up_res.status_code in [200, 201]:
                return {
                    "status": "success",
                    "platform": "tiktok",
                    "publish_id": publish_id,
                    "privacy_level": privacy,
                    "link": "https://www.tiktok.com/@horizonarchivehq",
                }
            return {"status": "failed", "error": f"HTTP {up_res.status_code}: {up_res.text[:200]}"}
        except Exception as e:
            return {"status": "failed", "error": str(e)}

    def publish_all(
        self,
        video_path: str,
        title: str,
        description: str,
        tags: list,
        thumbnail_path: Optional[str] = None,
        is_shorts: bool = True,
        schedule_time_utc: Optional[datetime] = None,
        lang: str = "en",
        fb_caption: Optional[str] = None,
        hashtags: Optional[list] = None,
        linked_long_yt_url: Optional[str] = None,
        linked_long_fb_url: Optional[str] = None,
        core_subject: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Publishes to YouTube (with quota isolation), Facebook (with jitter & URL-free Reels captions), and optional TikTok."""
        results = {}
        target_platform = (os.getenv("TARGET_PLATFORM") or "all").strip().lower()

        if target_platform in ("all", "youtube"):
            print("\n" + "=" * 50)
            print(f"▶ PUBLISHING TO YOUTUBE ({lang.upper()})")
            print("=" * 50)
            results["youtube"] = self.publish_to_youtube(
                video_path=video_path,
                title=title,
                description=description,
                tags=tags,
                thumbnail_path=thumbnail_path,
                is_shorts=is_shorts,
                schedule_time_utc=schedule_time_utc,
                lang=lang,
                hashtags=hashtags,
                linked_long_url=linked_long_yt_url,
                core_subject=core_subject,
            )
            if target_platform == "all":
                _apply_api_jitter(schedule_time_utc, context=f"between YouTube & Facebook [{lang.upper()}]")
        else:
            results["youtube"] = {"status": "skipped", "reason": f"TARGET_PLATFORM={target_platform}"}

        if target_platform in ("all", "facebook"):
            print("\n" + "=" * 50)
            print(f"▶ PUBLISHING TO FACEBOOK ({lang.upper()})")
            print("=" * 50)
            results["facebook"] = self.publish_to_facebook(
                video_path=video_path,
                title=title,
                description=(fb_caption or description),
                is_shorts=is_shorts,
                schedule_time_utc=schedule_time_utc,
                lang=lang,
                thumbnail_path=thumbnail_path,
                hashtags=hashtags,
                linked_long_url=linked_long_fb_url,
                core_subject=core_subject,
            )
        else:
            results["facebook"] = {"status": "skipped", "reason": f"TARGET_PLATFORM={target_platform}"}

        if target_platform in ("all", "tiktok") and lang.lower() == "en" and is_shorts:
            results["tiktok"] = self.publish_to_tiktok(video_path=video_path, title=title, is_shorts=is_shorts)

        return results

    def publish_all_languages(
        self,
        packages_by_lang: Dict[str, Dict[str, Any]],
        is_shorts: bool = True,
        base_schedule_time_utc: Optional[datetime] = None,
        stagger_interval_min: int = 0,
        linked_long_by_lang: Optional[Dict[str, Dict[str, Any]]] = None,
        schedule_times_by_lang: Optional[Dict[str, datetime]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Publishes localized packages using each language's exact IANA-DST fixed target UTC time
        (from schedule_times_by_lang) or base_schedule_time_utc, with randomized 3-12m API jitter.
        """
        all_results = {}
        print("\n" + "=" * 60)
        print(f"🌍 MULTI-CHANNEL PUBLISHING: {len(packages_by_lang)} CHANNELS")
        print(f"Channels: {', '.join([k.upper() for k in packages_by_lang.keys()])}")
        print("=" * 60)

        for idx, (lang, pkg) in enumerate(packages_by_lang.items()):
            lang_sched = (schedule_times_by_lang or {}).get(lang)
            if lang_sched is None and base_schedule_time_utc:
                lang_sched = base_schedule_time_utc + timedelta(minutes=idx * stagger_interval_min)
            if lang_sched and (lang_sched.timestamp() - time.time()) < 780:
                print(f"[*] Target schedule for '{lang.upper()}' already near/passed; switching to immediate publish...")
                lang_sched = None
            if lang_sched:
                print(f"[*] ⏰ Channel '{lang.upper()}' target release: UTC {lang_sched.strftime('%Y-%m-%d %H:%M:%S')}")

            linked = (linked_long_by_lang or {}).get(lang) or pkg.get("linked_long_video") or {}
            yt_meta = pkg.get("youtube_metadata") or {}
            fb_meta = pkg.get("facebook_metadata") or {}
            try:
                res = self.publish_all(
                    video_path=pkg["video_path"],
                    title=pkg["title"],
                    description=yt_meta.get("description", pkg["title"]),
                    tags=yt_meta.get("tags", ["documentary", "science"]),
                    thumbnail_path=pkg.get("thumbnail_path"),
                    is_shorts=is_shorts,
                    schedule_time_utc=lang_sched,
                    lang=lang,
                    fb_caption=fb_meta.get("caption"),
                    hashtags=yt_meta.get("hashtags", []),
                    linked_long_yt_url=linked.get("yt_link"),
                    linked_long_fb_url=linked.get("fb_link"),
                    core_subject=pkg.get("core_subject"),
                )
            except Exception as pe:
                print(f"[WARN] Batch publish isolated error for [{lang.upper()}]: {pe}")
                res = {
                    "youtube": {"status": "failed", "error": str(pe)[:200]},
                    "facebook": {"status": "failed", "error": str(pe)[:200]},
                }
            res["scheduled_utc"] = lang_sched.strftime("%Y-%m-%dT%H:%M:%SZ") if lang_sched else None
            all_results[lang] = res

            # Free large rendered media immediately after uploading each language (prevents disk-full on 7x 40m docs)
            if not is_shorts:
                try:
                    vp = pkg.get("video_path")
                    if vp and os.path.exists(vp):
                        os.remove(vp)
                except OSError:
                    pass

            if idx < len(packages_by_lang) - 1:
                if lang_sched or base_schedule_time_utc:
                    _apply_api_jitter(lang_sched or base_schedule_time_utc, context=f"before next language")
                else:
                    delay_sec = int(os.getenv("STAGGER_DELAY_SECONDS", "8"))
                    time.sleep(delay_sec)

        return all_results

    def fetch_fb_video_insights(self, video_id: str, lang: str = "en") -> Dict[str, Any]:
        """Fetch Facebook Graph API video_insights metrics for a published video/reel."""
        _, fb_token = get_facebook_credentials(lang)
        if not fb_token:
            return {"status_code": None, "ok": False, "error": f"Missing FB token for {lang}"}

        url = f"https://graph.facebook.com/v21.0/{video_id}/video_insights"
        params = {
            "metric": "total_video_views,total_video_avg_time_watched",
            "access_token": fb_token,
        }
        try:
            resp = requests.get(url, params=params, timeout=20)
            payload = resp.json() if resp.content else {}
            if resp.status_code == 200:
                metrics = {}
                for item in payload.get("data", []):
                    name = item.get("name")
                    values = item.get("values") or []
                    if name and values:
                        metrics[name] = values[0].get("value")
                return {
                    "status_code": resp.status_code,
                    "ok": True,
                    "video_id": video_id,
                    "metrics": metrics,
                    "raw_count": len(payload.get("data", [])),
                }
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            return {
                "status_code": resp.status_code,
                "ok": False,
                "video_id": video_id,
                "error": err.get("message") or f"HTTP {resp.status_code}",
                "error_code": err.get("code"),
            }
        except Exception as exc:
            return {
                "status_code": None,
                "ok": False,
                "video_id": video_id,
                "error": str(exc)[:200],
            }


# Singleton instance
publisher = SocialPublisher()

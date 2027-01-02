"""
Horizon Archive - Master Automation Pipeline Coordinator
Integrates script generation, native localization, WordBoundary TTS & ASS subtitles,
Halal media & SFX mixing, anti-duplicate variation, multi-region 1.5h pre-scheduling,
auto-commenting, and clean Telegram reporting.
"""

import html
import os
import math
import time
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional, Tuple
from zoneinfo import ZoneInfo

from engine.config import (
    TEMP_DIR,
    OUTPUT_DIR,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    SHORTS_WIDTH,
    SHORTS_HEIGHT,
    SHORTS_FPS,
    LONG_WIDTH,
    LONG_HEIGHT,
    LONG_FPS,
    SHORTS_MIN_DUR,
    SHORTS_MAX_DUR,
    MEDIUM_MIN_DUR,
    MEDIUM_MAX_DUR,
    DEEP_DIVE_MIN_DUR,
    DEEP_DIVE_MAX_DUR,
    get_active_languages,
    get_channel_profile,
    resolve_font_for_language,
)
from engine.db import db
from engine.script_generator import script_gen
from engine.voice_synthesizer import voice_engine
from engine.media_fetcher import media_fetcher
from engine.audio_mixer import audio_mixer
from engine.motion_graphics import motion_graphics
from engine.video_composer import video_composer
from engine.thumbnail_generator import thumbnail_gen
from engine.comments_manager import process_pending_comments


def _run_comment_queue_safely(stage: str):
    """Queue processing is handled by post_comments.yml (with concurrency lock) to avoid stale-checkout race drops."""
    return None


def send_telegram_notification(message: str, parse_mode: Optional[str] = "HTML"):
    """Sends immediate execution summary alert to user's Telegram, safely chunked <= 4096 chars."""
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID) or not message:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    max_len = 3900
    chunks = []
    text = str(message)
    while len(text) > max_len:
        split_at = text.rfind("\n\n", 0, max_len)
        if split_at <= 0:
            split_at = text.rfind("\n", 0, max_len)
        if split_at <= 0:
            split_at = max_len
        chunks.append(text[:split_at].strip())
        text = text[split_at:].strip()
    if text:
        chunks.append(text)

    for chunk in chunks:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "disable_web_page_preview": "true",
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        try:
            data = urllib.parse.urlencode(payload).encode("utf-8")
            req = urllib.request.Request(url, data=data)
            urllib.request.urlopen(req, timeout=15)
        except Exception as e:
            if parse_mode:
                try:
                    payload.pop("parse_mode", None)
                    data = urllib.parse.urlencode(payload).encode("utf-8")
                    urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15)
                    continue
                except Exception:
                    pass
            print(f"[WARN] Failed sending Telegram alert: {e}")


COUNTRY_PRIME_SCHEDULE_IANA = {
    "ja": {"tz": "Asia/Tokyo", "slots": {"short1": (8, 30), "short2": (13, 30), "long": (19, 30)}},
    "ko": {"tz": "Asia/Seoul", "slots": {"short1": (9, 0), "short2": (14, 0), "long": (20, 0)}},
    "de": {"tz": "Europe/Berlin", "slots": {"short1": (9, 0), "short2": (14, 0), "long": (19, 30)}},
    "fr": {"tz": "Europe/Paris", "slots": {"short1": (9, 30), "short2": (14, 30), "long": (20, 0)}},
    "pt": {"tz": "America/Sao_Paulo", "slots": {"short1": (9, 0), "short2": (14, 0), "long": (19, 30)}},
    "en": {"tz": "America/New_York", "slots": {"short1": (9, 0), "short2": (14, 0), "long": (19, 30)}},
    "es": {"tz": "America/Mexico_City", "slots": {"short1": (8, 30), "short2": (13, 30), "long": (19, 0)}},
}


def get_target_publish_utc(lang: str, slot: str, now_utc: Optional[datetime] = None) -> Optional[datetime]:
    """
    Resolves exact target UTC publish datetime using each country's IANA timezone (auto-DST).
    If today's local fixed slot is < 30 minutes away or already passed, schedules tomorrow's fixed slot.
    """
    cfg = COUNTRY_PRIME_SCHEDULE_IANA.get((lang or "").lower())
    if not cfg:
        return None
    sched = cfg["slots"].get((slot or "").lower())
    if not sched:
        return None
    tz = ZoneInfo(cfg["tz"])
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_local = now.astimezone(tz)
    pub_h, pub_m = sched
    cand_local = now_local.replace(hour=pub_h, minute=pub_m, second=0, microsecond=0)
    if (cand_local.astimezone(timezone.utc) - now).total_seconds() < 1800:
        cand_local = (now_local + timedelta(days=1)).replace(hour=pub_h, minute=pub_m, second=0, microsecond=0)
    return cand_local.astimezone(timezone.utc)


def get_batch_schedule_map(slot: str, langs: list, now_utc: Optional[datetime] = None) -> Dict[str, datetime]:
    """Computes per-language IANA-DST fixed UTC publish times for a 7-language batch."""
    out: Dict[str, datetime] = {}
    ref_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    for l in langs:
        dt = get_target_publish_utc(l, slot, ref_now)
        if dt:
            out[l.lower()] = dt
    return out


def format_publish_time_label(lang: str, utc_dt: Optional[datetime], now_utc: Optional[datetime] = None) -> str:
    """Formats a language's publish time strictly in Bangladesh Time (Asia/Dhaka) as আজ/কাল + time."""
    if not utc_dt:
        return "এখনই"
    dhaka_tz = ZoneInfo("Asia/Dhaka")
    pub_bd = utc_dt.astimezone(dhaka_tz)
    now_bd = (now_utc or datetime.now(timezone.utc)).astimezone(dhaka_tz)
    day_word = "আজ" if pub_bd.date() <= now_bd.date() else "কাল"
    time_str = pub_bd.strftime("%I:%M %p").lstrip("0")
    return f"{day_word} {time_str}"


def get_long_mode_for_publish_utc(target_publish_utc: datetime) -> str:
    """
    Strictly alternates Long-Video format day-by-day in Asia/Dhaka:
    Even ordinal day -> 'medium' (8-12 min)
    Odd ordinal day  -> 'deep_dive' (30-40 min)
    """
    pub_bd = target_publish_utc.astimezone(ZoneInfo("Asia/Dhaka"))
    return "medium" if (pub_bd.toordinal() % 2 == 0) else "deep_dive"


def get_schedule_plan(now_utc: Optional[datetime] = None) -> Tuple[str, str, Optional[datetime]]:
    """
    Legacy multi-region fallback helper; single-country prime slots should use get_target_publish_utc(lang, slot).
    """
    now = now_utc or datetime.now(timezone.utc)
    hour_float = now.hour + (now.minute / 60.0)

    settings = db.get_dashboard_settings()
    long_enabled = settings.get("long_engine_enabled", True)

    target: Optional[datetime] = None
    mode = "short"
    region = "all"

    if 1.0 <= hour_float < 7.5:
        target = now.replace(hour=9, minute=0, second=0, microsecond=0)
        mode = "short"
        region = "asia"
    elif 7.5 <= hour_float < 14.5:
        target = now.replace(hour=16, minute=0, second=0, microsecond=0)
        mode = "short"
        region = "west"
    elif 14.5 <= hour_float <= 24.0 or 0.0 <= hour_float < 1.0:
        target = now.replace(hour=22, minute=0, second=0, microsecond=0)
        region = "all"
        if long_enabled:
            mode = get_long_mode_for_publish_utc(target)

    if target and (target - now).total_seconds() < 780:
        target = None

    return mode, region, target


def _calibrate_voice(
    text: str,
    voice_path: str,
    voice_name: Optional[str],
    min_dur: float,
    max_dur: float,
    target_match_dur: Optional[float] = None,
) -> Tuple[list, float]:
    """Synthesizes speech cleanly and adjusts speed if outside target monetization duration window."""
    bounds = voice_engine.synthesize(text, voice_path, rate="+0%", voice=voice_name)
    dur = bounds[-1]["end"] if bounds else min_dur

    desired_target = target_match_dur or ((min_dur + max_dur) / 2.0)

    if dur < min_dur or dur > max_dur:
        ratio = ((dur - desired_target) / max(1.0, desired_target)) * 100.0
        rate_adj = max(-10, min(8, int(round(ratio))))
        if abs(rate_adj) >= 3:
            rate_str = f"+{rate_adj}%" if rate_adj > 0 else f"{rate_adj}%"
            print(f"  [*] Calibrating speech rate to {rate_str} (measured {dur:.1f}s -> target ~{desired_target:.1f}s)...")
            bounds = voice_engine.synthesize(text, voice_path, rate=rate_str, voice=voice_name)
            dur = bounds[-1]["end"] if bounds else dur

    # Only if audio STILL exceeds max_dur (e.g. >80s Shorts), gently atempo down to 75s without clipping
    if max_dur <= 90.0 and dur > max_dur and os.path.exists(voice_path):
        import subprocess
        from engine.config import FFMPEG_EXE
        target_cap = min(75.0, max_dur - 5.0)
        tempo = max(1.01, min(1.5, dur / target_cap))
        tmp_atempo = f"{voice_path}.atempo.mp3"
        proc = subprocess.run(
            [FFMPEG_EXE, "-y", "-i", voice_path, "-af", f"atempo={tempo:.4f}", "-c:a", "libmp3lame", tmp_atempo],
            capture_output=True, text=True,
        )
        if proc.returncode == 0 and os.path.exists(tmp_atempo) and os.path.getsize(tmp_atempo) > 1000:
            os.replace(tmp_atempo, voice_path)
            scale = 1.0 / tempo
            for b in bounds:
                b["start"] *= scale
                b["end"] *= scale
                b["duration"] *= scale
            dur = bounds[-1]["end"] if bounds else target_cap
            print(f"  [*] Applied gentle atempo={tempo:.3f} -> {dur:.1f}s (subtitles re-synced cleanly).")

    return bounds, dur


def _compute_scene_durations(scenes: list, total_dur: float, min_scene_sec: float = 2.8) -> list:
    total_chars = sum(max(1, len(s.get("narration", ""))) for s in scenes)
    durs = []
    for s in scenes:
        c = max(1, len(s.get("narration", "")))
        d = max(min_scene_sec, (c / max(1, total_chars)) * total_dur)
        durs.append(d)
    s_sum = max(0.1, sum(durs))
    return [(d / s_sum) * total_dur for d in durs]


def _format_telegram_report(
    batch_label: str,
    duration_label: str,
    core_subject: str,
    pub_results: Dict[str, Dict[str, Any]],
    schedule_map: Optional[Dict[str, datetime]] = None,
) -> str:
    total = len(pub_results)
    ok_count = sum(
        1 for r in pub_results.values()
        if (r.get("youtube", {}).get("link") or r.get("facebook", {}).get("link"))
    )
    lines = []
    errors = []
    for l_code, l_res in pub_results.items():
        yt = l_res.get("youtube", {})
        fb = l_res.get("facebook", {})
        yt_link = yt.get("link")
        fb_link = fb.get("link")
        yt_part = f'<a href="{html.escape(yt_link, quote=True)}">YT</a>' if yt_link else "YT ❌"
        fb_part = f'<a href="{html.escape(fb_link, quote=True)}">FB</a>' if fb_link else "FB ❌"
        if not yt_link and yt.get("status") not in ("skipped", None):
            errors.append(f"{l_code.upper()} YT: {str(yt.get('error', yt.get('status', 'failed')))[:80]}")
        if not fb_link and fb.get("status") not in ("skipped", None):
            errors.append(f"{l_code.upper()} FB: {str(fb.get('error', fb.get('status', 'failed')))[:80]}")
        sched_dt = (schedule_map or {}).get(l_code.lower())
        bd_time = format_publish_time_label(l_code, sched_dt)
        lines.append(f"🌐 {l_code.upper()} — {bd_time} | {yt_part} • {fb_part}")

    hdr = f"<b>Horizon Archive — {html.escape(batch_label)} ({html.escape(duration_label)}) • {ok_count}/{total} OK</b>"
    topic_ln = f"📌 {html.escape(core_subject)}"
    err_block = ("\n\n⚠️ <b>Errors:</b>\n" + "\n".join(html.escape(e) for e in errors[:6])) if errors else ""
    return f"{hdr}\n{topic_ln}\n\n" + "\n".join(lines) + err_block


def _cleanup_workspace_artifacts():
    """Removes all generated video, audio, image, and subtitle files after publishing completes."""
    removed = 0
    for folder in (TEMP_DIR, OUTPUT_DIR):
        if not folder.exists():
            continue
        for item in folder.iterdir():
            try:
                if item.is_file() or item.is_symlink():
                    item.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                pass
    if removed:
        print(f"[✓] Post-upload cleanup removed {removed} temporary & rendered media files.")


def _generate_unique_script(
    generator_fn,
    custom_topic: Optional[str],
    attempts: int = 2,
    lang: str = "en",
    series_info: Optional[Dict[str, Any]] = None,
    linked_long_video: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generates script and re-rolls if it collides (>65% similarity) with db history."""
    kwargs: Dict[str, Any] = {"lang": lang}
    if series_info is not None:
        kwargs["series_info"] = series_info
    if linked_long_video is not None:
        kwargs["linked_long_video"] = linked_long_video

    data = generator_fn(custom_topic, **kwargs)
    if custom_topic or linked_long_video:
        return data
    for _ in range(attempts):
        yt_m = data.get("youtube_metadata") or {}
        if not db.is_topic_or_script_duplicate(
            data.get("topic_slug", ""),
            data.get("script_hash", ""),
            data.get("title", ""),
            data.get("core_subject", ""),
            description=yt_m.get("description", ""),
            hashtags=yt_m.get("hashtags", []),
            lang=lang,
        ):
            return data
        print(f"[WARN] Duplicate/similar topic '{data.get('topic_slug')}' detected — regenerating fresh topic...")
        data = generator_fn(None, **kwargs)
    return data


class VideoPipeline:
    def __init__(self):
        pass

    def run_shorts_pipeline(
        self,
        custom_topic: Optional[str] = None,
        region: str = "all",
        target_schedule_utc: Optional[datetime] = None,
        target_lang: Optional[str] = None,
        slot: str = "short1",
        schedule_times_by_lang: Optional[Dict[str, datetime]] = None,
    ) -> Dict[str, Any]:
        """Creates localized 9:16 Shorts/Reels with 5-part series structure, 80% safe-zone captions, and long-video CTA."""
        active_langs = [target_lang.lower()] if target_lang else get_active_languages(region=region)
        primary_lang = active_langs[0] if active_langs else "en"
        pub_dt = target_schedule_utc or datetime.now(timezone.utc)
        publish_date_bdt = (pub_dt.astimezone(timezone.utc) + timedelta(hours=6)).strftime("%Y-%m-%d")

        print("\n" + "=" * 60)
        print(f"🎬 STARTING HORIZON ARCHIVE SHORTS PIPELINE (Slot: {slot} | Langs: {', '.join(l.upper() for l in active_langs)})")
        print("=" * 60)

        _run_comment_queue_safely("pre_short")

        if target_lang and not custom_topic and db.has_slot_published(primary_lang, slot, publish_date_bdt):
            print(f"[SKIP] Slot ({primary_lang.upper()}, {slot}, {publish_date_bdt}) already published! Blocking duplicate.")
            return {"status": "skipped_duplicate", "lang": primary_lang, "slot": slot, "date": publish_date_bdt}

        if target_lang and not custom_topic:
            cap_ok, cap_reason = db.check_short_cap_and_gap(primary_lang, pub_dt)
            if not cap_ok:
                print(f"[SKIP] Cap/Gap Safeguard triggered: {cap_reason}")
                return {"status": "skipped_cap_guard", "lang": primary_lang, "slot": slot, "reason": cap_reason}

        lock_key = f"video_generation_{primary_lang}_{slot}" if target_lang else "video_generation"
        if not db.acquire_lock(lock_key, f"shorts_{slot}"):
            print(f"[WARN] Lock '{lock_key}' active. Continuing carefully...")

        try:
            print(f"[*] Target Languages: {', '.join(l.upper() for l in active_langs)}")
            series_info = db.get_next_series_info(primary_lang)
            linked_long = db.get_daily_long_video(primary_lang, publish_date_bdt) if slot == "short3" else None
            if slot == "short3" and linked_long:
                print(f"[*] Linking Short #3 as teaser for today's Long Video: {linked_long.get('title')} ({linked_long.get('yt_link')})")

            print("[1/6] Generating viral Halal Shorts script...")
            script_data = _generate_unique_script(
                script_gen.generate_shorts_script,
                custom_topic,
                lang=primary_lang,
                series_info=series_info,
                linked_long_video=linked_long,
            )
            title = script_data.get("title", "Horizon Mystery")
            topic_slug = script_data.get("topic_slug", f"horizon-{int(time.time())}")
            core_subject = script_data.get("core_subject", "Science Mystery")
            script_hash = script_data.get("script_hash", "hash")
            scenes = [s for s in (script_data.get("scenes") or []) if isinstance(s, dict) and s.get("narration")]
            if not scenes:
                raise RuntimeError("Script generator returned no valid scene dicts.")
            print(f"  [✓] Master Title: {title} ({len(scenes)} scenes)")

            print("[2/6] Computing master voice pacing & subtitles...")
            media_fetcher.reset_session()
            motion_graphics.reset_session()
            full_en = " ".join([s.get("narration", "") for s in scenes])
            en_voice = str(TEMP_DIR / f"{topic_slug}_en_voice.mp3")
            en_boundaries, en_dur = _calibrate_voice(
                full_en, en_voice, get_channel_profile("en").get("voice"), SHORTS_MIN_DUR, SHORTS_MAX_DUR
            )
            scene_durations = _compute_scene_durations(scenes, en_dur, min_scene_sec=2.6)
            print(f"  [✓] Master Duration Baseline: {en_dur:.2f}s")

            print("[3/6] Fetching 9:16 Halal visuals & rendering 60fps clips + animated HUD overlays (2-4s dynamic cuts, zero tail freeze)...")
            _, hud_font_path = resolve_font_for_language(primary_lang)
            rendered_clips = []
            clip_counter = 0
            for i, scene in enumerate(scenes):
                dur = scene_durations[i]
                # Break any scene > 3.5s into 2.5-3.5s visual beats so no clip/graphic holds > 3.5s
                num_beats = max(2, int(math.ceil(dur / 3.2))) if dur > 3.5 else 1
                beat_dur = dur / num_beats
                for b in range(num_beats):
                    clip_counter += 1
                    media_path, media_type, _ = media_fetcher.fetch_scene_visual(
                        clip_counter,
                        scene.get("visual_keywords", "deep space nebula"),
                        scene.get("flux_prompt", "authentic 35mm documentary observatory photo"),
                        is_shorts=True,
                    )
                    hud_overlay = None
                    if b == 0:
                        hud_overlay = motion_graphics.render_hud_overlay(
                            scene=scene,
                            duration=beat_dur,
                            scene_idx=clip_counter,
                            width=SHORTS_WIDTH,
                            height=SHORTS_HEIGHT,
                            fps=SHORTS_FPS,
                            font_path=hud_font_path,
                            tag="s",
                        )
                    clip_path = video_composer.render_scene_clip(
                        media_path, media_type, beat_dur, clip_counter, is_shorts=True, pad_tail_seconds=0.0, hud_overlay_path=hud_overlay
                    )
                    rendered_clips.append(clip_path)

            # Append fresh 3.2s closing B-roll beats (instead of freezing the final frame) for translated language length variance
            tail_cushion = max(8.0, min(28.0, SHORTS_MAX_DUR - en_dur))
            tail_remaining = tail_cushion
            tail_idx = 0
            while tail_remaining > 0.2:
                seg_dur = min(3.4, max(2.2, tail_remaining))
                clip_counter += 1
                ref_scene = scenes[-(1 + (tail_idx % min(3, len(scenes))))]
                media_path, media_type, _ = media_fetcher.fetch_scene_visual(
                    clip_counter,
                    ref_scene.get("visual_keywords", "deep space nebula"),
                    ref_scene.get("flux_prompt", "authentic 35mm documentary observatory photo"),
                    is_shorts=True,
                )
                clip_path = video_composer.render_scene_clip(
                    media_path, media_type, seg_dur, clip_counter, is_shorts=True, pad_tail_seconds=0.0, hud_overlay_path=None
                )
                rendered_clips.append(clip_path)
                tail_remaining -= seg_dur
                tail_idx += 1

            print("[4/6] Localizing, synthesizing WordBoundary ASS & rendering target channels...")
            packages_by_lang: Dict[str, Dict[str, Any]] = {}

            def _build_lang_short(lang: str) -> Tuple[str, Dict[str, Any]]:
                chan_prof = get_channel_profile(lang)
                if lang == "en":
                    pkg_script = script_data
                    l_voice = en_voice
                    l_bounds = en_boundaries
                    l_dur = en_dur
                else:
                    print(f"  [*] Translating Shorts package -> {lang.upper()}...")
                    pkg_script = script_gen.translate_script_package(script_data, lang)
                    l_voice = str(TEMP_DIR / f"{topic_slug}_{lang}_voice.mp3")
                    l_narration = " ".join([s.get("narration", "") for s in pkg_script.get("scenes", scenes)])
                    l_bounds, l_dur = _calibrate_voice(
                        l_narration,
                        l_voice,
                        chan_prof.get("voice"),
                        SHORTS_MIN_DUR,
                        SHORTS_MAX_DUR,
                        target_match_dur=max(42.0, min(en_dur + 2.0, 56.0)),
                    )

                l_dur = max(SHORTS_MIN_DUR, min(SHORTS_MAX_DUR, l_dur))

                l_scenes = pkg_script.get("scenes", scenes)
                l_ass = str(TEMP_DIR / f"{topic_slug}_{lang}_subtitles.ass")
                l_mixed = str(TEMP_DIR / f"{topic_slug}_{lang}_mixed.aac")
                l_out = f"HorizonArchive_Short_{topic_slug}_{lang}.mp4" if lang != "en" else f"HorizonArchive_Short_{topic_slug}.mp4"

                voice_engine.generate_ass_subtitles(l_bounds, l_ass, is_shorts=True, lang=lang)
                l_scene_durs = _compute_scene_durations(l_scenes, l_dur, min_scene_sec=2.4)
                audio_mixer.mix_scene_audio(l_voice, l_scenes, l_scene_durs, l_mixed, lang=lang)

                badge = pkg_script.get("series_badge") if slot != "short3" else None
                hook_txt = pkg_script.get("hook_text") or " ".join((pkg_script.get("core_subject") or pkg_script.get("title") or "").split()[:4])
                l_mp4 = video_composer.compose_final_video(
                    rendered_clips, l_mixed, l_ass, l_dur, l_out, is_shorts=True, lang=lang, series_badge=badge, hook_text=hook_txt
                )
                l_linked = db.get_daily_long_video(lang, publish_date_bdt) if slot == "short3" else None
                return lang, {
                    "video_path": l_mp4,
                    "title": pkg_script.get("title", title),
                    "core_subject": pkg_script.get("core_subject", core_subject),
                    "duration": l_dur,
                    "youtube_metadata": pkg_script.get("youtube_metadata"),
                    "facebook_metadata": pkg_script.get("facebook_metadata"),
                    "tiktok_metadata": pkg_script.get("tiktok_metadata"),
                    "linked_long_video": l_linked,
                }

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = {pool.submit(_build_lang_short, l): l for l in active_langs}
                for fut in as_completed(futures):
                    lang_key = futures[fut]
                    try:
                        k, val = fut.result()
                        packages_by_lang[k] = val
                    except Exception as le:
                        print(f"[ERROR] Failed generating Short for '{lang_key}': {le}")

            ordered_pkgs = {l: packages_by_lang[l] for l in active_langs if l in packages_by_lang}

            print("[5/6] Recording topic & per-language uniqueness history...")
            for l_code, pkg in ordered_pkgs.items():
                yt_m = pkg.get("youtube_metadata") or {}
                db.record_used_topic(
                    topic_slug, core_subject, pkg.get("title", title), script_hash, "short",
                    lang=l_code, description=yt_m.get("description", ""), hashtags=yt_m.get("hashtags", []),
                )
            primary_pkg = next(iter(ordered_pkgs.values()), {})
            video_id = db.create_video_record({
                "topic_slug": topic_slug,
                "title": primary_pkg.get("title", title),
                "script_hash": script_hash,
                "video_type": "short",
                "storage_path": primary_pkg.get("video_path", ""),
                "review_status": "pending_review",
                "metadata": {
                    "region": region,
                    "slot": slot,
                    "duration": en_dur,
                    "languages": list(ordered_pkgs.keys()),
                    "youtube": script_data.get("youtube_metadata"),
                    "facebook": script_data.get("facebook_metadata"),
                },
            })

            print("[6/6] Multi-Channel Publishing...")
            settings = db.get_dashboard_settings()
            master_mode = os.getenv("MASTER_MODE") or settings.get("master_mode", "full_auto")

            if master_mode == "full_auto" and ordered_pkgs:
                batch_scheds = schedule_times_by_lang or get_batch_schedule_map(slot, list(ordered_pkgs.keys()))
                sched = target_schedule_utc

                from engine.publisher import publisher
                pub_results = publisher.publish_all_languages(
                    packages_by_lang=ordered_pkgs,
                    is_shorts=True,
                    base_schedule_time_utc=sched,
                    stagger_interval_min=0,
                    schedule_times_by_lang=batch_scheds if not target_lang else None,
                )

                for l_code, res in pub_results.items():
                    yt_r = res.get("youtube", {})
                    fb_r = res.get("facebook", {})
                    l_sched = (batch_scheds.get(l_code) if not target_lang else sched) or pub_dt
                    if yt_r.get("video_id") or fb_r.get("video_id"):
                        db.record_slot_publish(l_code, slot, publish_date_bdt, {
                            "title": ordered_pkgs[l_code].get("title", title),
                            "core_subject": core_subject,
                            "video_type": "short",
                            "publish_at_utc": l_sched.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "yt_video_id": yt_r.get("video_id"),
                            "yt_link": yt_r.get("link"),
                            "fb_video_id": fb_r.get("video_id"),
                            "fb_link": fb_r.get("link"),
                            "scheduled": bool(res.get("scheduled_utc")),
                        })
                        if slot != "short3":
                            db.advance_series_state(
                                l_code,
                                int(series_info.get("series_number", 1)),
                                int(series_info.get("part", 1)),
                                series_info.get("series_theme", ""),
                            )

                first_res = next(iter(pub_results.values()), {})
                db.update_video_status(video_id, {
                    "review_status": "published",
                    "yt_status": "posted" if any(r.get("youtube", {}).get("status") == "success" for r in pub_results.values()) else "failed",
                    "fb_status": "posted" if any(r.get("facebook", {}).get("status") == "success" for r in pub_results.values()) else "failed",
                    "tt_status": "posted" if first_res.get("tiktok", {}).get("status") == "success" else "failed",
                })

                batch_label = "Short #1" if slot == "short1" else ("Short #2" if slot == "short2" else slot.upper())
                sched_map_for_msg = {primary_lang: sched} if (target_lang and sched) else batch_scheds
                send_telegram_notification(_format_telegram_report(
                    batch_label, f"{en_dur:.1f}s", core_subject, pub_results, schedule_map=sched_map_for_msg
                ))

            return {"status": "success", "video_id": video_id, "video_path": primary_pkg.get("video_path"), "packages": ordered_pkgs}
        except Exception as e:
            err_msg = f"⚠️ HORIZON PIPELINE ERROR (Shorts - {primary_lang.upper()} {slot}):\n\n❌ {str(e)[:300]}\n\nServer will automatically retry on next schedule."
            print(f"[FATAL] Pipeline error: {e}")
            send_telegram_notification(err_msg)
            raise e
        finally:
            _run_comment_queue_safely("post_short")
            db.release_lock(lock_key)
            _cleanup_workspace_artifacts()

    def run_long_video_pipeline(
        self,
        custom_topic: Optional[str] = None,
        is_deep_dive: bool = False,
        region: str = "all",
        target_schedule_utc: Optional[datetime] = None,
        target_lang: Optional[str] = None,
        schedule_times_by_lang: Optional[Dict[str, datetime]] = None,
    ) -> Dict[str, Any]:
        """Creates localized 16:9 Documentaries (8-12m Medium or 30-40m Deep-Dive) across target channels."""
        doc_label = "30-40M DEEP-DIVE DOCUMENTARY" if is_deep_dive else "8-12M MEDIUM DOCUMENTARY"
        active_langs = [target_lang.lower()] if target_lang else get_active_languages(region=region)
        primary_lang = active_langs[0] if active_langs else "en"
        pub_dt = target_schedule_utc or datetime.now(timezone.utc)
        publish_date_bdt = (pub_dt.astimezone(timezone.utc) + timedelta(hours=6)).strftime("%Y-%m-%d")

        print("\n" + "=" * 60)
        print(f"🎥 STARTING {doc_label} (Langs: {', '.join(l.upper() for l in active_langs)})")
        print("=" * 60)

        _run_comment_queue_safely("pre_long")

        if target_lang and not custom_topic and db.has_slot_published(primary_lang, "long", publish_date_bdt):
            print(f"[SKIP] Long slot ({primary_lang.upper()}, {publish_date_bdt}) already published! Blocking duplicate.")
            return {"status": "skipped_duplicate", "lang": primary_lang, "slot": "long", "date": publish_date_bdt}

        lock_key = f"video_generation_{primary_lang}_long" if target_lang else "video_generation"
        if not db.acquire_lock(lock_key, "long_pipeline"):
            print(f"[WARN] Lock '{lock_key}' active. Continuing carefully...")

        try:
            print(f"[*] Target Languages: {', '.join(l.upper() for l in active_langs)}")

            print(f"[1/7] Generating {doc_label} script...")
            gen_fn = script_gen.generate_deep_dive_script if is_deep_dive else script_gen.generate_long_script
            script_data = _generate_unique_script(gen_fn, custom_topic, lang=primary_lang)
            title = script_data["title"]
            thumb_title = script_data.get("thumbnail_title", title[:24])
            thumb_flux_p = script_data.get("thumbnail_flux_prompt", "cosmic horizon light against deep void")
            topic_slug = script_data.get("topic_slug", f"horizon-doc-{int(time.time())}")
            core_subject = script_data.get("core_subject", title)
            script_hash = script_data.get("script_hash", "")
            scenes = [s for s in (script_data.get("scenes") or []) if isinstance(s, dict) and s.get("narration")]
            if not scenes:
                raise RuntimeError("Script generator returned no valid scene dicts for Long Documentary.")
            print(f"  [✓] Master Title: {title} ({len(scenes)} scenes)")

            min_dur = DEEP_DIVE_MIN_DUR if is_deep_dive else MEDIUM_MIN_DUR
            max_dur = DEEP_DIVE_MAX_DUR if is_deep_dive else MEDIUM_MAX_DUR

            print("[2/7] Generating base thumbnail artwork & voice baseline...")
            en_thumb = thumbnail_gen.generate_thumbnail(thumb_title, thumb_flux_p, f"Thumbnail_{topic_slug}_en.jpg", lang="en")
            # Copy background master once so all 7 thumbnails share clean 8K art instantaneously
            master_bg = TEMP_DIR / f"thumb_bg_en.png"
            for l in active_langs:
                l_bg = TEMP_DIR / f"thumb_bg_{l}.png"
                if l != "en" and master_bg.exists() and not l_bg.exists():
                    l_bg.write_bytes(master_bg.read_bytes())

            print("[3/7] Synthesizing English baseline narration...")
            media_fetcher.reset_session()
            motion_graphics.reset_session()
            full_en = " ".join([s.get("narration", "") for s in scenes])
            en_voice = str(TEMP_DIR / f"{topic_slug}_en_long_voice.mp3")
            en_bounds, en_dur = _calibrate_voice(
                full_en, en_voice, get_channel_profile("en").get("voice"), min_dur, max_dur
            )
            scene_durations = _compute_scene_durations(scenes, en_dur, min_scene_sec=6.0)
            print(f"  [✓] Baseline Duration: {en_dur / 60:.2f} minutes")

            print("[4/7] Fetching 16:9 Halal stock clips & rendering base visuals + milestone HUDs (zero tail freeze)...")
            _, long_hud_font = resolve_font_for_language(primary_lang)
            rendered_clips = []
            long_clip_counter = 0
            for i, scene in enumerate(scenes):
                dur = scene_durations[i]
                # Split Long-form scenes > 5.5s into 3.5-5.5s dynamic cuts with distinct motion/B-roll
                num_beats = max(2, int(math.ceil(dur / 4.8))) if dur > 5.5 else 1
                beat_dur = dur / num_beats
                base_media_path = None
                base_media_type = None
                for b in range(num_beats):
                    long_clip_counter += 1
                    # Fetch fresh visual on beat 0 and every 2nd beat; alternate motion on intermediate beats
                    if b % 2 == 0 or base_media_path is None:
                        base_media_path, base_media_type, _ = media_fetcher.fetch_scene_visual(
                            long_clip_counter,
                            scene.get("visual_keywords", "deep space galaxies cosmos nebula"),
                            scene.get("flux_prompt", "8k anamorphic film photography cosmos"),
                            is_shorts=False,
                        )
                    media_path, media_type = base_media_path, base_media_type
                    hud_overlay = None
                    if b == 0 and (i == 0 or (i % 6 == 0) or scene.get("visual_stat")):
                        hud_overlay = motion_graphics.render_hud_overlay(
                            scene=scene,
                            duration=min(beat_dur, 3.5),
                            scene_idx=long_clip_counter,
                            width=LONG_WIDTH,
                            height=LONG_HEIGHT,
                            fps=LONG_FPS,
                            font_path=long_hud_font,
                            tag="l",
                        )
                    clip_path = video_composer.render_scene_clip(
                        media_path, media_type, beat_dur, long_clip_counter, is_shorts=False, pad_tail_seconds=0.0, hud_overlay_path=hud_overlay
                    )
                    rendered_clips.append(clip_path)

            # Append fresh 6s closing B-roll segments (instead of freezing 90s on one frame) for translated language variance
            long_tail_rem = 90.0
            long_tail_idx = 0
            while long_tail_rem > 0.5:
                seg_dur = min(6.0, long_tail_rem)
                long_clip_counter += 1
                ref_scene = scenes[-(1 + (long_tail_idx % min(4, len(scenes))))]
                media_path, media_type, _ = media_fetcher.fetch_scene_visual(
                    long_clip_counter,
                    ref_scene.get("visual_keywords", "deep cosmos stars"),
                    ref_scene.get("flux_prompt", "8k anamorphic film photography cosmos"),
                    is_shorts=False,
                )
                clip_path = video_composer.render_scene_clip(
                    media_path, media_type, seg_dur, long_clip_counter, is_shorts=False, pad_tail_seconds=0.0, hud_overlay_path=None
                )
                rendered_clips.append(clip_path)
                long_tail_rem -= seg_dur
                long_tail_idx += 1

            print("[5/7] Localizing, generating native thumbnails & rendering MP4s...")
            packages_by_lang: Dict[str, Dict[str, Any]] = {}

            def _build_lang_long(lang: str) -> Tuple[str, Dict[str, Any]]:
                chan_prof = get_channel_profile(lang)
                if lang == "en":
                    pkg_script = script_data
                    l_thumb = en_thumb
                    l_voice = en_voice
                    l_bounds = en_bounds
                    l_dur = en_dur
                else:
                    print(f"  [*] Translating Documentary package -> {lang.upper()}...")
                    pkg_script = script_gen.translate_script_package(script_data, lang)
                    l_thumb_title = pkg_script.get("thumbnail_title", thumb_title)
                    l_thumb = thumbnail_gen.generate_thumbnail(
                        l_thumb_title, thumb_flux_p, f"Thumbnail_{topic_slug}_{lang}.jpg", lang=lang, reuse_bg=True
                    )
                    l_voice = str(TEMP_DIR / f"{topic_slug}_{lang}_long_voice.mp3")
                    l_text = " ".join([s.get("narration", "") for s in pkg_script.get("scenes", scenes)])
                    l_bounds, l_dur = _calibrate_voice(
                        l_text,
                        l_voice,
                        chan_prof.get("voice"),
                        min_dur,
                        max_dur + 90.0,
                    )

                l_scenes = pkg_script.get("scenes", scenes)
                l_ass = str(TEMP_DIR / f"{topic_slug}_{lang}_long_subtitles.ass")
                l_mixed = str(TEMP_DIR / f"{topic_slug}_{lang}_long_mixed.aac")
                l_out = f"HorizonArchive_Doc_{topic_slug}_{lang}.mp4" if lang != "en" else f"HorizonArchive_Doc_{topic_slug}.mp4"

                voice_engine.generate_ass_subtitles(l_bounds, l_ass, is_shorts=False, lang=lang)
                l_scene_durs = _compute_scene_durations(l_scenes, l_dur, min_scene_sec=5.0)
                audio_mixer.mix_scene_audio(l_voice, l_scenes, l_scene_durs, l_mixed, lang=lang)

                l_mp4 = video_composer.compose_final_video(
                    rendered_clips, l_mixed, l_ass, l_dur, l_out, is_shorts=False, lang=lang
                )
                for tmp_p in [l_voice, l_mixed, l_ass]:
                    try:
                        if tmp_p and os.path.exists(tmp_p):
                            os.remove(tmp_p)
                    except OSError:
                        pass
                return lang, {
                    "video_path": l_mp4,
                    "title": pkg_script.get("title", title),
                    "core_subject": pkg_script.get("core_subject", core_subject),
                    "thumbnail_path": l_thumb,
                    "duration": l_dur,
                    "youtube_metadata": pkg_script.get("youtube_metadata"),
                    "facebook_metadata": pkg_script.get("facebook_metadata"),
                    "tiktok_metadata": pkg_script.get("tiktok_metadata"),
                }

            workers = 1 if is_deep_dive else 2
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_build_lang_long, l): l for l in active_langs}
                for fut in as_completed(futures):
                    lang_key = futures[fut]
                    try:
                        k, val = fut.result()
                        packages_by_lang[k] = val
                    except Exception as le:
                        print(f"[ERROR] Failed generating Doc for '{lang_key}': {le}")

            ordered_pkgs = {l: packages_by_lang[l] for l in active_langs if l in packages_by_lang}

            print("[6/7] Recording in Database & per-language uniqueness history...")
            for l_code, pkg in ordered_pkgs.items():
                yt_m = pkg.get("youtube_metadata") or {}
                db.record_used_topic(
                    topic_slug, core_subject, pkg.get("title", title), script_hash, "long",
                    lang=l_code, description=yt_m.get("description", ""), hashtags=yt_m.get("hashtags", []),
                )
            primary_pkg = next(iter(ordered_pkgs.values()), {})
            video_id = db.create_video_record({
                "topic_slug": topic_slug,
                "title": primary_pkg.get("title", title),
                "script_hash": script_hash,
                "video_type": "long",
                "storage_path": primary_pkg.get("video_path", ""),
                "thumbnail_path": primary_pkg.get("thumbnail_path", en_thumb),
                "review_status": "pending_review",
                "metadata": {
                    "format": "deep_dive" if is_deep_dive else "medium",
                    "region": region,
                    "duration": en_dur,
                    "languages": list(ordered_pkgs.keys()),
                    "youtube": script_data.get("youtube_metadata"),
                    "facebook": script_data.get("facebook_metadata"),
                },
            })

            print("[7/7] Multi-Channel Publishing...")
            settings = db.get_dashboard_settings()
            master_mode = os.getenv("MASTER_MODE") or settings.get("master_mode", "full_auto")

            if master_mode == "full_auto" and ordered_pkgs:
                batch_scheds = schedule_times_by_lang or get_batch_schedule_map("long", list(ordered_pkgs.keys()))
                sched = target_schedule_utc

                from engine.publisher import publisher
                pub_results = publisher.publish_all_languages(
                    packages_by_lang=ordered_pkgs,
                    is_shorts=False,
                    base_schedule_time_utc=sched,
                    stagger_interval_min=0,
                    schedule_times_by_lang=batch_scheds if not target_lang else None,
                )

                for l_code, res in pub_results.items():
                    yt_r = res.get("youtube", {})
                    fb_r = res.get("facebook", {})
                    l_sched = (batch_scheds.get(l_code) if not target_lang else sched) or pub_dt
                    if yt_r.get("video_id") or fb_r.get("video_id"):
                        db.record_slot_publish(l_code, "long", publish_date_bdt, {
                            "title": ordered_pkgs[l_code].get("title", title),
                            "core_subject": core_subject,
                            "video_type": "deep_dive" if is_deep_dive else "medium",
                            "publish_at_utc": l_sched.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "yt_video_id": yt_r.get("video_id"),
                            "yt_link": yt_r.get("link"),
                            "fb_video_id": fb_r.get("video_id"),
                            "fb_link": fb_r.get("link"),
                            "scheduled": bool(res.get("scheduled_utc")),
                        })

                db.update_video_status(video_id, {
                    "review_status": "published",
                    "yt_status": "posted" if any(r.get("youtube", {}).get("status") == "success" for r in pub_results.values()) else "failed",
                    "fb_status": "posted" if any(r.get("facebook", {}).get("status") == "success" for r in pub_results.values()) else "failed",
                    "tt_status": "disabled",
                })

                batch_label = "Long 30-40m" if is_deep_dive else "Long 8-12m"
                sched_map_for_msg = {primary_lang: sched} if (target_lang and sched) else batch_scheds
                send_telegram_notification(_format_telegram_report(
                    batch_label, f"{en_dur / 60:.1f}m", core_subject, pub_results, schedule_map=sched_map_for_msg
                ))

            return {"status": "success", "video_id": video_id, "video_path": primary_pkg.get("video_path"), "thumbnail_path": primary_pkg.get("thumbnail_path"), "packages": ordered_pkgs}
        except Exception as e:
            err_msg = f"⚠️ HORIZON PIPELINE ERROR ({doc_label} - {primary_lang.upper()}):\n\n❌ {str(e)[:300]}\n\nServer will automatically retry on next schedule."
            print(f"[FATAL] Pipeline error: {e}")
            send_telegram_notification(err_msg)
            raise e
        finally:
            _run_comment_queue_safely("post_long")
            db.release_lock(lock_key)
            _cleanup_workspace_artifacts()

    def run_medium_video_pipeline(
        self,
        custom_topic: Optional[str] = None,
        region: str = "all",
        target_schedule_utc: Optional[datetime] = None,
        target_lang: Optional[str] = None,
        schedule_times_by_lang: Optional[Dict[str, datetime]] = None,
    ) -> Dict[str, Any]:
        return self.run_long_video_pipeline(
            custom_topic=custom_topic, is_deep_dive=False, region=region, target_schedule_utc=target_schedule_utc, target_lang=target_lang, schedule_times_by_lang=schedule_times_by_lang
        )

    def run_deep_dive_video_pipeline(
        self,
        custom_topic: Optional[str] = None,
        region: str = "all",
        target_schedule_utc: Optional[datetime] = None,
        target_lang: Optional[str] = None,
        schedule_times_by_lang: Optional[Dict[str, datetime]] = None,
    ) -> Dict[str, Any]:
        return self.run_long_video_pipeline(
            custom_topic=custom_topic, is_deep_dive=True, region=region, target_schedule_utc=target_schedule_utc, target_lang=target_lang, schedule_times_by_lang=schedule_times_by_lang
        )


# Singleton instance
pipeline = VideoPipeline()

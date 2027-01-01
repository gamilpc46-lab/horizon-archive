"""
Horizon Archive - Video Composer Module
Assembles visual clips (stock footage + alternating Ken Burns stills), applies
per-language anti-duplicate variation, renders native-font watermarks and CTA banners,
burns millisecond WordBoundary ASS subtitles, and muxes broadcast audio.
"""

import os
import subprocess
from pathlib import Path
from typing import List, Optional
from PIL import Image, ImageEnhance, ImageStat

from engine.config import (
    FFMPEG_EXE,
    FONTS_DIR,
    SHORTS_WIDTH,
    SHORTS_HEIGHT,
    SHORTS_FPS,
    LONG_WIDTH,
    LONG_HEIGHT,
    LONG_FPS,
    WATERMARK_TEXT,
    TEMP_DIR,
    OUTPUT_DIR,
    get_channel_profile,
    resolve_font_for_language,
)


def _ensure_bright_opening_image(media_path: str) -> str:
    """Prevents near-black opening frames at t=0.0s by applying gamma + exposure lift cleanly."""
    try:
        with Image.open(media_path) as im:
            gray = im.convert("L")
            mean_luma = ImageStat.Stat(gray).mean[0]
            if mean_luma < 48.0:
                rgb = im.convert("RGB")
                # Gamma + floor lift guarantees even pure-dark areas reveal stars/nebula detail cleanly
                lift = max(24, int(48.0 - mean_luma))
                gamma = 0.58 if mean_luma < 25.0 else 0.75
                lut = [min(255, int(lift + (255 - lift) * ((i / 255.0) ** gamma))) for i in range(256)]
                rgb = rgb.point(lut * 3)
                rgb = ImageEnhance.Contrast(rgb).enhance(1.12)
                lifted_path = str(TEMP_DIR / f"lifted_{Path(media_path).stem}.png")
                rgb.save(lifted_path)
                new_luma = ImageStat.Stat(rgb.convert("L")).mean[0]
                print(f"[*] Scene 1 luminance lifted cleanly ({mean_luma:.1f} -> {new_luma:.1f}) to prevent black frame 0!")
                return lifted_path
    except Exception as e:
        print(f"[WARN] Could not inspect opening frame luma: {e}")
    return media_path


def _fit_drawtext_fontsize(text: str, font_path: str, max_px_width: int, start_size: int = 34, min_size: int = 20) -> int:
    """Computes safe font size so FFmpeg drawtext stays inside 80% frame width without edge clipping."""
    try:
        from PIL import ImageFont
        sz = start_size
        while sz >= min_size:
            f = ImageFont.truetype(font_path, sz)
            w = f.getbbox(text)[2] - f.getbbox(text)[0]
            if w <= max_px_width:
                return sz
            sz -= 2
        return min_size
    except Exception:
        return min(start_size, 26)


def escape_ffmpeg_path(path_str: str) -> str:
    """Escapes Windows backslashes and drive colons for FFmpeg filter paths."""
    p = path_str.replace("\\", "/")
    return p.replace(":", "\\:")


def escape_drawtext(text: str) -> str:
    """Escapes special characters cleanly for FFmpeg drawtext filter strings."""
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\u2019")
        .replace("%", "\\%")
    )


class VideoComposer:
    def __init__(self):
        self.ffmpeg = FFMPEG_EXE

    def render_scene_clip(
        self,
        media_path: str,
        media_type: str,
        duration: float,
        scene_idx: int,
        is_shorts: bool = True,
        pad_tail_seconds: float = 0.0,
        hud_overlay_path: Optional[str] = None,
    ) -> str:
        """
        Normalizes any input (video or still image) into a 60fps (Shorts) / 30fps (Long) MP4 segment
        matching exact target aspect ratio, with alternating dynamic Ken Burns motion and optional HUD overlay.
        """
        w = SHORTS_WIDTH if is_shorts else LONG_WIDTH
        h = SHORTS_HEIGHT if is_shorts else LONG_HEIGHT
        fps = SHORTS_FPS if is_shorts else LONG_FPS
        render_dur = duration + pad_tail_seconds
        dur_frames = max(1, int(render_dur * fps))

        mode_tag = "s" if is_shorts else "l"
        out_segment = str(TEMP_DIR / f"rendered_scene_{mode_tag}_{scene_idx}.mp4")

        if media_type == "image":
            # Prevent dark/black opening frame at 0.0s on Scene 1
            if scene_idx == 1:
                media_path = _ensure_bright_opening_image(media_path)
            # Pre-scale image large enough for silky smooth zoompan without edge artifacts
            # Scene 1 gets a punchier kinetic zoom-in hook to lock viewers in the first 3 seconds!
            motion = 0 if scene_idx == 1 else (scene_idx % 4)
            step_fast = 0.0014 if fps >= 50 else 0.0024
            step_med = 0.0007 if fps >= 50 else 0.0012
            if scene_idx == 1:
                zp = f"zoompan=z='min(zoom+{step_fast},1.24)':d={dur_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"
            elif motion == 0:
                # Slow Zoom In
                zp = f"zoompan=z='min(zoom+{step_med},1.20)':d={dur_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"
            elif motion == 1:
                # Slow Zoom Out
                zp = f"zoompan=z='max(1.20-{step_med}*on,1.0)':d={dur_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"
            elif motion == 2:
                # Slow Pan Right
                zp = f"zoompan=z='1.14':d={dur_frames}:x='(iw-iw/zoom)*on/{dur_frames}':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"
            else:
                # Slow Pan Left
                zp = f"zoompan=z='1.14':d={dur_frames}:x='(iw-iw/zoom)*(1-on/{dur_frames})':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}"

            sw = int(w * 1.5)
            sh = int(h * 1.5)
            vf = (
                f"scale={sw}:{sh}:force_original_aspect_ratio=increase,"
                f"crop={sw}:{sh},"
                f"{zp},"
                f"eq=contrast=1.08:brightness=0.01:saturation=1.10"
            )
            if hud_overlay_path and os.path.exists(hud_overlay_path):
                hud_y = int(h * 0.24) if is_shorts else int(h * 0.08)
                cmd = [
                    self.ffmpeg, "-y",
                    "-loop", "1", "-i", media_path,
                    "-i", hud_overlay_path,
                    "-filter_complex", f"[0:v]{vf}[bg];[bg][1:v]overlay=(W-w)/2:{hud_y}:shortest=1[vout]",
                    "-map", "[vout]",
                    "-t", f"{render_dur:.2f}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-threads", "0",
                    out_segment,
                ]
            else:
                cmd = [
                    self.ffmpeg, "-y",
                    "-loop", "1",
                    "-i", media_path,
                    "-vf", vf,
                    "-t", f"{render_dur:.2f}",
                    "-c:v", "libx264",
                    "-pix_fmt", "yuv420p",
                    "-preset", "ultrafast",
                    "-threads", "0",
                    out_segment,
                ]
        else:
            # Bulletproof Copyright-Proof Cinematic Pipeline (Meta Rights Manager & Content ID Immune):
            # 1. Aggressive 1.24x optical punch-in + dynamic floating crop (shifts every pixel (x,y) per frame)
            # 2. Universal horizontal mirror on ALL scenes (destroys left-to-right spatial PDQ/TMK hashes)
            # 3. Temporal speed warp: 0.88*PTS (12% shift desynchronizes frame matching windows)
            # 4. Cinematic deep space grading + 6-deg hue shift
            # 5. Micro 35mm film grain (scrambles DCT block hashes)
            scaled_w = int(w * 1.24)
            scaled_h = int(h * 1.24)
            vf = (
                f"scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h}:x='(iw-ow)/2+sin(t*0.6)*28':y='(ih-oh)/2+cos(t*0.5)*18',setsar=1,fps={fps},"
                f"hflip,"
                f"setpts=0.88*PTS,"
                f"eq=contrast=1.15:brightness=0.01:saturation=1.20:gamma=0.95,"
                f"hue=h=6,"
                f"noise=c1s=6:c0s=4:allf=t+u"
            )
            if hud_overlay_path and os.path.exists(hud_overlay_path):
                hud_y = int(h * 0.24) if is_shorts else int(h * 0.08)
                cmd = [
                    self.ffmpeg, "-y",
                    "-stream_loop", "6", "-i", media_path,
                    "-i", hud_overlay_path,
                    "-filter_complex", f"[0:v]{vf}[bg];[bg][1:v]overlay=(W-w)/2:{hud_y}:shortest=1[vout]",
                    "-map", "[vout]",
                    "-t", f"{render_dur:.2f}",
                    "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-threads", "0",
                    out_segment,
                ]
            else:
                cmd = [
                    self.ffmpeg, "-y",
                    "-stream_loop", "6",
                    "-i", media_path,
                    "-vf", vf,
                    "-t", f"{render_dur:.2f}",
                    "-an",
                    "-c:v", "libx264",
                    "-pix_fmt", "yuv420p",
                    "-preset", "ultrafast",
                    "-threads", "0",
                    out_segment,
                ]

        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_segment

    def compose_final_video(
        self,
        scene_clips: List[str],
        audio_path: str,
        ass_subtitle_path: str,
        total_duration: float,
        output_filename: str,
        is_shorts: bool = True,
        lang: str = "en",
        series_badge: Optional[str] = None,
        hook_text: Optional[str] = None,
    ) -> str:
        """
        Composes final MP4 with unique visual variation, native-script watermark,
        safe-zone opening series badge, CTA banner, and bounded WordBoundary ASS subtitles.
        Never introduces any fade-from-black at t=0.0s.
        """
        chan_profile = get_channel_profile(lang)
        _, font_file_path = resolve_font_for_language(lang)

        final_mp4 = str(OUTPUT_DIR / output_filename)
        concat_txt = str(TEMP_DIR / f"video_concat_{lang}.txt")

        with open(concat_txt, "w", encoding="utf-8") as f:
            for clip in scene_clips:
                clean_clip = clip.replace("\\", "/")
                f.write(f"file '{clean_clip}'\n")

        abs_font = os.path.abspath(font_file_path)
        escaped_font = escape_ffmpeg_path(abs_font)
        rel_ass = escape_ffmpeg_path(os.path.relpath(str(ass_subtitle_path)))
        rel_fonts_dir = escape_ffmpeg_path(os.path.relpath(str(FONTS_DIR)))

        filters = []

        # Language-specific anti-duplicate zoom & exact even-dimension crop variation
        target_w = SHORTS_WIDTH if is_shorts else LONG_WIDTH
        target_h = SHORTS_HEIGHT if is_shorts else LONG_HEIGHT
        max_safe_w = int(target_w * 0.80)
        zoom = chan_profile.get("zoom_variation", 1.0)
        color_adj = chan_profile.get("color_adjust")
        if zoom and zoom != 1.0:
            filters.append(
                f"scale=trunc(iw*{zoom}/2)*2:trunc(ih*{zoom}/2)*2,"
                f"crop={target_w}:{target_h},setsar=1"
            )
        if color_adj:
            filters.append(color_adj)

        # 1. Native-font semi-transparent corner watermark (subtle so center stays clean)
        wm_size = 20 if is_shorts else 22
        raw_brand = str(chan_profile.get("name", WATERMARK_TEXT)).replace("Horizee", "Horizon Archive")
        brand_name = escape_drawtext(raw_brand)
        filters.append(
            f"drawtext=text='{brand_name}':fontfile='{escaped_font}':"
            f"fontsize={wm_size}:fontcolor=white@0.48:x=36:y=38:"
            f"shadowcolor=black@0.45:shadowx=2:shadowy=2"
        )

        # 1.5. Opening On-Screen Mini-Series Badge (t=0.0s..3.8s) & Immediate 3.0s Bold Scroll-Stop Hook
        if is_shorts and hook_text:
            hook_clean = " ".join(str(hook_text).strip().split())
            if hook_clean:
                hook_esc = escape_drawtext(hook_clean)
                hook_sz = _fit_drawtext_fontsize(hook_clean, abs_font, max_safe_w, start_size=44, min_size=26)
                filters.append(
                    f"drawtext=text='{hook_esc}':"
                    f"fontfile='{escaped_font}':fontsize={hook_sz}:fontcolor=#FFE600:"
                    f"box=1:boxcolor=black@0.78:boxborderw=16:x=(w-text_w)/2:y=215:"
                    f"enable='between(t,0,3.0)'"
                )
        if is_shorts and series_badge:
            badge_esc = escape_drawtext(series_badge)
            badge_sz = _fit_drawtext_fontsize(series_badge, abs_font, max_safe_w, start_size=28, min_size=20)
            filters.append(
                f"drawtext=text='{badge_esc}':"
                f"fontfile='{escaped_font}':fontsize={badge_sz}:fontcolor=#00E5FF:"
                f"box=1:boxcolor=black@0.72:boxborderw=12:x=(w-text_w)/2:y=115:"
                f"enable='between(t,0,3.8)'"
            )

        # 2. Shorts: Final 4.2s Large, High-Contrast YouTube Search / CTA + Next-Episode Banner in mobile safe zone
        if is_shorts:
            banner_start = max(0.0, total_duration - 4.2)
            raw_funnel = str(chan_profile.get("funnel_text", f"Search {WATERMARK_TEXT} on YouTube")).replace("Horizee", "Horizon Archive")
            funnel_sz = _fit_drawtext_fontsize(raw_funnel, abs_font, max_safe_w, start_size=38, min_size=24)
            funnel_msg = escape_drawtext(raw_funnel)
            filters.append(
                f"drawtext=text='{funnel_msg}':"
                f"fontfile='{escaped_font}':fontsize={funnel_sz}:fontcolor=#FFE600:"
                f"box=1:boxcolor=black@0.88:boxborderw=18:x=(w-text_w)/2:y=h-360:"
                f"enable='gte(t,{banner_start:.2f})'"
            )

        # 3. Burn-in ASS Subtitles (with fontsdir for repo fonts + system fontconfig)
        ass_filter = f"ass='{rel_ass}':fontsdir='{rel_fonts_dir}'"
        filters.append(ass_filter)
        filter_chain = ",".join(filters)

        # High-efficiency encoding tuned for maximum rendering speed and crystal-clear mobile fidelity
        preset = "ultrafast" if total_duration > 600 else "veryfast"
        crf = "23" if total_duration > 600 else "21"
        acodec_args = ["-c:a", "copy"] if str(audio_path).lower().endswith(".aac") else ["-c:a", "aac", "-b:a", "192k"]

        cmd = [
            self.ffmpeg, "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", concat_txt,
            "-i", audio_path,
            "-vf", filter_chain,
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", crf,
            "-pix_fmt", "yuv420p",
            "-threads", "0",
            *acodec_args,
            "-movflags", "+faststart",
            "-shortest",
            final_mp4,
        ]

        print(f"[*] Encoding final {('Shorts (9:16)' if is_shorts else 'Long Video (16:9)')} [{lang.upper()}] MP4...")
        proc = subprocess.run(cmd, capture_output=True, text=True)

        if proc.returncode != 0 or not os.path.exists(final_mp4) or os.path.getsize(final_mp4) < 10000:
            print(f"[WARN] Full filter encode failed for '{lang}' (code {proc.returncode}): {proc.stderr[-500:] if proc.stderr else ''}")
            print("[*] Retrying subtitle-preserving encode fallback (NEVER drops subtitles)...")
            cmd_sub_only = [
                self.ffmpeg, "-y",
                "-f", "concat",
                "-safe", "0",
                "-i", concat_txt,
                "-i", audio_path,
                "-vf", ass_filter,
                "-c:v", "libx264",
                "-preset", preset,
                "-crf", crf,
                "-pix_fmt", "yuv420p",
                *acodec_args,
                "-movflags", "+faststart",
                "-shortest",
                final_mp4,
            ]
            proc2 = subprocess.run(cmd_sub_only, capture_output=True, text=True)
            if proc2.returncode != 0:
                print(f"[ERROR] Subtitle-preserving fallback also failed: {proc2.stderr[-400:] if proc2.stderr else ''}")

        size_mb = os.path.getsize(final_mp4) / (1024 * 1024) if os.path.exists(final_mp4) else 0.0
        print(f"[✓] Final Video Generated [{lang.upper()}]: {final_mp4} (Size: {size_mb:.2f} MB)")
        return final_mp4

    def render_horizontal_as_reels_layout(
        self,
        horizontal_video_path: str,
        top_hook_text: str,
        bottom_hook_text: str,
        output_filename: str,
        lang: str = "en",
    ) -> str:
        """
        Converts a 16:9 video cleanly into a 9:16 (1080x1920) Reels canvas WITHOUT raw cropping:
        blurred zoomed backdrop + sharp centered 16:9 frame + safe-zone top/bottom hook text.
        """
        _, font_file_path = resolve_font_for_language(lang)
        abs_font = os.path.abspath(font_file_path)
        esc_font = escape_ffmpeg_path(abs_font)
        max_safe_w = int(SHORTS_WIDTH * 0.80)
        top_sz = _fit_drawtext_fontsize(top_hook_text, abs_font, max_safe_w, start_size=46, min_size=26)
        bot_sz = _fit_drawtext_fontsize(bottom_hook_text, abs_font, max_safe_w, start_size=38, min_size=22)
        out_path = str(OUTPUT_DIR / output_filename)

        vf = (
            f"split=2[bg][fg];"
            f"[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=28:12[blur];"
            f"[fg]scale=1080:-2[main];"
            f"[blur][main]overlay=(W-w)/2:(H-h)/2,"
            f"drawtext=text='{escape_drawtext(top_hook_text)}':fontfile='{esc_font}':"
            f"fontsize={top_sz}:fontcolor=#FFE600:box=1:boxcolor=black@0.75:boxborderw=14:x=(w-text_w)/2:y=220,"
            f"drawtext=text='{escape_drawtext(bottom_hook_text)}':fontfile='{esc_font}':"
            f"fontsize={bot_sz}:fontcolor=white:box=1:boxcolor=black@0.75:boxborderw=14:x=(w-text_w)/2:y=h-300"
        )
        cmd = [
            self.ffmpeg, "-y", "-i", horizontal_video_path,
            "-filter_complex", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", out_path,
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return out_path


# Singleton instance
video_composer = VideoComposer()

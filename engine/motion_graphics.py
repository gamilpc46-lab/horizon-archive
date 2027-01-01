"""
Horizon Archive - Programmatic Motion Graphics & Data Visualization Engine
Renders crisp 60fps transparent HUD overlays (animated counters, orbital geometry,
scale comparison bars, and live cosmic timelines) directly via PIL + FFmpeg pipe.
100% Halal & Zero-Human.
"""

import math
import re
import subprocess
from pathlib import Path
from typing import Dict, Any, Optional, Tuple
from PIL import Image, ImageDraw, ImageFont

from engine.config import FFMPEG_EXE, TEMP_DIR


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - pow(1.0 - t, 3)


def _ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 3 * t * t - 2 * t * t * t


def _load_font(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(font_path, size)
    except Exception:
        return ImageFont.load_default()


def _parse_stat_animation(stat_text: str) -> Tuple[Optional[float], float, str, str, int]:
    """
    Parses a visual_stat string like '96% -> 0%', '+12h 31m', '40,000,000,000 Suns', '200 km/s'
    into (start_val, end_val, prefix, suffix, decimals).
    """
    s = (stat_text or "").strip()
    if "->" in s or "→" in s:
        parts = re.split(r"->|→", s, maxsplit=1)
        m1 = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", parts[0])
        m2 = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", parts[1])
        if m1 and m2:
            v1 = float(m1.group(0).replace(",", ""))
            v2 = float(m2.group(0).replace(",", ""))
            prefix = parts[0][:m1.start()].strip()
            suffix = parts[1][m2.end():].strip()
            dec = len(m2.group(0).split(".")[1]) if "." in m2.group(0) else 0
            return v1, v2, prefix, suffix, dec

    m = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", s)
    if not m:
        return None, 0.0, "", s, 0
    num_str = m.group(0).replace(",", "")
    val = float(num_str)
    prefix = s[:m.start()]
    suffix = s[m.end():]
    dec = len(num_str.split(".")[1]) if "." in num_str else 0
    return 0.0, val, prefix, suffix, dec


def _format_num(val: float, decimals: int) -> str:
    if decimals > 0:
        return f"{val:,.{decimals}f}"
    return f"{int(round(val)):,}"


class MotionGraphicsEngine:
    def __init__(self):
        self.ffmpeg = FFMPEG_EXE
        self._last_hud_type: Optional[str] = None
        self._orbital_count: int = 0

    def reset_session(self) -> None:
        """Resets per-video HUD type rotation so orbital graphics never stack."""
        self._last_hud_type = None
        self._orbital_count = 0

    @staticmethod
    def _is_orbital_context(scene: Dict[str, Any]) -> bool:
        hay = " ".join([
            str(scene.get("narration") or ""),
            str(scene.get("visual_keywords") or ""),
            str(scene.get("flux_prompt") or ""),
            str(scene.get("callout_label") or ""),
            str(scene.get("visual_stat") or ""),
        ]).lower()
        orbital_terms = (
            "orbit", "planet", "black hole", "event horizon", "galaxy", "star",
            "moon", "satellite", "cosmos", "gravity", "solar", "eclipse",
            "nebula", "comet", "asteroid", "ring", "pulsar", "neutron",
        )
        return any(t in hay for t in orbital_terms)

    def should_render_hud(self, scene: Dict[str, Any], scene_idx: int) -> bool:
        mtype = (scene.get("motion_type") or "").strip().lower()
        stat = (scene.get("visual_stat") or "").strip()
        label = (scene.get("callout_label") or "").strip()
        if mtype in ("orbital", "counter", "scale_bar", "timeline"):
            if mtype == "orbital" and not self._is_orbital_context(scene) and not stat and not label:
                return False
            return True
        if stat or label:
            return True
        return False

    def render_hud_overlay(
        self,
        scene: Dict[str, Any],
        duration: float,
        scene_idx: int,
        width: int,
        height: int,
        fps: int,
        font_path: str,
        tag: str = "s",
    ) -> Optional[str]:
        """
        Generates a lightweight transparent RGBA overlay video (.mov with png codec)
        sized to the HUD band so compositing is ultra-fast on CPU.
        Returns path to overlay video, or None if skipped.
        """
        if not self.should_render_hud(scene, scene_idx):
            return None

        mtype = (scene.get("motion_type") or "").strip().lower()
        stat = (scene.get("visual_stat") or "").strip()
        label = (scene.get("callout_label") or "").strip()

        if mtype not in ("orbital", "counter", "scale_bar", "timeline"):
            if stat:
                mtype = "counter"
            elif label:
                mtype = "timeline"
            else:
                mtype = "scale_bar"
        if mtype == "orbital" and not self._is_orbital_context(scene):
            mtype = "counter" if stat else "scale_bar"
        elif mtype == "orbital" and (self._last_hud_type == "orbital" or self._orbital_count >= 2):
            # Domain balance: prevent back-to-back or excessive orbital rings on space/solar topics
            mtype = "counter" if stat else ("timeline" if label else "scale_bar")

        self._last_hud_type = mtype
        if mtype == "orbital":
            self._orbital_count += 1

        # Cap any single HUD/ring graphic at 3.5s to prevent long static holds
        duration = min(float(duration), 3.5)

        # Render full-frame width but compact HUD height (faster pipe & encode)
        is_portrait = height > width
        hud_w = width
        hud_h = int(height * 0.44) if is_portrait else int(height * 0.38)
        total_frames = max(1, int(round(duration * fps)))

        out_mov = str(TEMP_DIR / f"hud_overlay_{tag}_{scene_idx}.mov")

        # Fonts
        stat_font = _load_font(font_path, 58 if is_portrait else 46)
        label_font = _load_font(font_path, 30 if is_portrait else 24)
        small_font = _load_font(font_path, 22 if is_portrait else 18)

        start_val, end_val, prefix, suffix, dec = _parse_stat_animation(stat)

        cmd = [
            self.ffmpeg, "-y",
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-pix_fmt", "rgba",
            "-s", f"{hud_w}x{hud_h}",
            "-r", str(fps),
            "-i", "pipe:0",
            "-c:v", "png",
            "-pix_fmt", "rgba",
            "-threads", "0",
            out_mov,
        ]

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        cx = hud_w // 2
        cy = hud_h // 2

        try:
            for f_idx in range(total_frames):
                t = f_idx / max(1, total_frames - 1)
                eased = _ease_out_cubic(min(1.0, t / 0.72))  # Reach target by 72% of scene
                fade_alpha = 1.0
                if t < 0.08:
                    fade_alpha = t / 0.08
                elif t > 0.90:
                    fade_alpha = max(0.0, (1.0 - t) / 0.10)

                img = Image.new("RGBA", (hud_w, hud_h), (0, 0, 0, 0))
                draw = ImageDraw.Draw(img)

                gold = (255, 230, 0, int(245 * fade_alpha))
                cyan = (0, 229, 255, int(235 * fade_alpha))
                white = (255, 255, 255, int(245 * fade_alpha))
                panel_bg = (8, 12, 24, int(175 * fade_alpha))
                panel_border = (0, 229, 255, int(130 * fade_alpha))

                if mtype == "orbital":
                    # Concentric glowing orbital diagram + moving satellite + callout line
                    rx1 = int(hud_w * (0.28 if is_portrait else 0.16))
                    ry1 = int(rx1 * 0.42)
                    rx2 = int(rx1 * 0.62)
                    ry2 = int(ry1 * 0.62)
                    oy = cy + 20

                    draw.ellipse(
                        [cx - rx1, oy - ry1, cx + rx1, oy + ry1],
                        outline=(0, 229, 255, int(120 * fade_alpha)),
                        width=3,
                    )
                    draw.ellipse(
                        [cx - rx2, oy - ry2, cx + rx2, oy + ry2],
                        outline=(255, 230, 0, int(110 * fade_alpha)),
                        width=2,
                    )
                    # Central body glow
                    draw.ellipse([cx - 14, oy - 14, cx + 14, oy + 14], fill=gold)
                    # Moving orbiter 1
                    ang1 = t * math.tau * 1.15 - math.pi / 4
                    ox1 = int(cx + math.cos(ang1) * rx1)
                    oy1 = int(oy + math.sin(ang1) * ry1)
                    draw.ellipse([ox1 - 10, oy1 - 10, ox1 + 10, oy1 + 10], fill=cyan)
                    # Moving orbiter 2
                    ang2 = -t * math.tau * 1.85 + math.pi / 3
                    ox2 = int(cx + math.cos(ang2) * rx2)
                    oy2 = int(oy + math.sin(ang2) * ry2)
                    draw.ellipse([ox2 - 7, oy2 - 7, ox2 + 7, oy2 + 7], fill=white)

                    # Callout pointer from orbiter 1
                    if label or stat:
                        tag_txt = stat or label
                        px = ox1 + (28 if ox1 < cx else -28)
                        py = max(48, oy1 - 54)
                        draw.line([(ox1, oy1), (px, py)], fill=cyan, width=2)
                        bbox = draw.textbbox((0, 0), tag_txt, font=small_font)
                        tw = bbox[2] - bbox[0]
                        tx = max(30, min(hud_w - tw - 30, px - tw // 2))
                        draw.rounded_rectangle(
                            [tx - 12, py - 34, tx + tw + 12, py - 2],
                            radius=8,
                            fill=panel_bg,
                            outline=panel_border,
                            width=2,
                        )
                        draw.text((tx, py - 30), tag_txt, font=small_font, fill=gold)

                elif mtype == "scale_bar":
                    # Animated comparative scale bars
                    box_w = int(hud_w * (0.76 if is_portrait else 0.48))
                    bx = (hud_w - box_w) // 2
                    by = cy - 65
                    draw.rounded_rectangle(
                        [bx - 24, by - 22, bx + box_w + 24, by + 135],
                        radius=18,
                        fill=panel_bg,
                        outline=panel_border,
                        width=2,
                    )
                    header = (label or stat or "SCALE RATIO").upper()[:32]
                    draw.text((bx, by - 8), header, font=small_font, fill=cyan)

                    bar1_w = max(24, int(box_w * 0.16 * eased))
                    bar2_w = max(36, int(box_w * 0.92 * eased))
                    draw.rounded_rectangle([bx, by + 34, bx + bar1_w, by + 58], radius=6, fill=white)
                    draw.rounded_rectangle([bx, by + 78, bx + bar2_w, by + 108], radius=8, fill=gold)
                    if stat:
                        draw.text((bx + min(bar2_w + 10, box_w - 140), by + 76), stat[:20], font=small_font, fill=white)

                elif mtype == "timeline":
                    # Live progressing timeline / telemetry bar
                    box_w = int(hud_w * (0.78 if is_portrait else 0.50))
                    bx = (hud_w - box_w) // 2
                    by = cy - 45
                    draw.rounded_rectangle(
                        [bx - 22, by - 24, bx + box_w + 22, by + 104],
                        radius=16,
                        fill=panel_bg,
                        outline=panel_border,
                        width=2,
                    )
                    cur_txt = stat if stat else f"T + {eased * 100:.1f}%"
                    if start_val is not None:
                        cur_v = start_val + (end_val - start_val) * eased
                        cur_txt = f"{prefix}{_format_num(cur_v, dec)}{suffix}".strip()
                    draw.text((bx, by - 8), cur_txt[:28], font=label_font, fill=gold)
                    if label:
                        draw.text((bx, by + 28), label[:36], font=small_font, fill=white)
                    # Progress track
                    track_y = by + 68
                    draw.rounded_rectangle([bx, track_y, bx + box_w, track_y + 10], radius=5, fill=(255, 255, 255, int(60 * fade_alpha)))
                    fill_w = max(12, int(box_w * eased))
                    draw.rounded_rectangle([bx, track_y, bx + fill_w, track_y + 10], radius=5, fill=cyan)
                    draw.ellipse([bx + fill_w - 9, track_y - 4, bx + fill_w + 9, track_y + 14], fill=gold)

                else:
                    # "counter": Bold high-contrast live numeric counter badge
                    if start_val is not None:
                        cur_v = start_val + (end_val - start_val) * eased
                        disp = f"{prefix}{_format_num(cur_v, dec)}{suffix}".strip()
                    else:
                        disp = (stat or label or f"DATA #{scene_idx:02d}")[:26]

                    sb = draw.textbbox((0, 0), disp, font=stat_font)
                    sw = sb[2] - sb[0]
                    sh = sb[3] - sb[1]
                    pad_x = 34
                    pad_y = 22
                    pw = min(int(hud_w * 0.84), sw + pad_x * 2)
                    ph = sh + pad_y * 2 + (36 if label else 0)
                    px0 = cx - pw // 2
                    py0 = cy - ph // 2

                    draw.rounded_rectangle(
                        [px0, py0, px0 + pw, py0 + ph],
                        radius=20,
                        fill=panel_bg,
                        outline=panel_border,
                        width=3,
                    )
                    tx = cx - sw // 2
                    draw.text((tx, py0 + pad_y - 4), disp, font=stat_font, fill=gold)
                    if label:
                        lb = draw.textbbox((0, 0), label[:34], font=small_font)
                        lw = lb[2] - lb[0]
                        draw.text((cx - lw // 2, py0 + pad_y + sh + 10), label[:34], font=small_font, fill=cyan)

                    # Animated bottom accent bar
                    bar_w = max(16, int((pw - 40) * eased))
                    draw.rounded_rectangle(
                        [px0 + 20, py0 + ph - 10, px0 + 20 + bar_w, py0 + ph - 5],
                        radius=3,
                        fill=cyan,
                    )

                proc.stdin.write(img.tobytes())

            proc.stdin.close()
            proc.wait(timeout=60)
            if proc.returncode == 0 and Path(out_mov).exists() and Path(out_mov).stat().st_size > 1000:
                return out_mov
        except Exception as e:
            print(f"[WARN] Motion graphics overlay skipped on scene {scene_idx}: {e}")
            try:
                proc.kill()
            except Exception:
                pass
        return None


motion_graphics = MotionGraphicsEngine()

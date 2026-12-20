"""
Horizon Archive - 100% Halal Audio Mixer Module
Mixes natural ambient soundscapes (ocean, space, wind, rain) AND scene-synced
Foley whoosh transitions (sfx/whoosh) at exact cut timestamps, with randomized
start offsets (-ss), smooth fade transitions, and broadcast -14 LUFS normalization.
STRICTLY ZERO MUSIC / ZERO INSTRUMENTS.
"""

import random
import subprocess
from typing import List, Dict, Any

from engine.config import (
    FFMPEG_EXE,
    SFX_DIR,
    TEMP_DIR,
    TARGET_LUFS,
)


class AudioMixer:
    def __init__(self):
        self.ffmpeg = FFMPEG_EXE
        self.sfx_dir = SFX_DIR

    def _pick_whoosh_files(self) -> List[str]:
        whoosh_dir = self.sfx_dir / "whoosh"
        if whoosh_dir.exists():
            files = sorted(str(p) for p in whoosh_dir.glob("*.mp3"))
            if files:
                return files
        return []

    def mix_scene_audio(
        self,
        voice_audio_path: str,
        scenes: List[Dict[str, Any]],
        scene_durations: List[float],
        output_audio_path: str,
        lang: str = "en",
    ) -> str:
        """
        Creates a dynamically matched ambient track + action-synced Halal whoosh transitions
        under the voiceover, normalized to -14 LUFS.
        """
        ambient_segments = []

        # 1. Prepare ambient clip for each scene
        for i, scene in enumerate(scenes):
            dur = scene_durations[i] if i < len(scene_durations) else 6.0
            theme = scene.get("sfx_theme", "space").lower()
            if theme not in ["ocean", "space", "wind", "rain"]:
                theme = "space"

            var_idx = random.randint(1, 3)
            sfx_file = self.sfx_dir / theme / f"{theme}_{var_idx}.mp3"
            if not sfx_file.exists():
                files = list((self.sfx_dir / theme).glob("*.mp3"))
                sfx_file = files[0] if files else self.sfx_dir / "space" / "space_1.mp3"

            rand_offset = random.uniform(2.0, 25.0)
            seg_out = str(TEMP_DIR / f"amb_seg_{lang}_{i}.mp3")

            fade_in_d = min(0.5, dur / 3)
            fade_out_d = min(0.5, dur / 3)
            fade_out_st = max(0, dur - fade_out_d)

            cmd = [
                self.ffmpeg, "-y",
                "-ss", f"{rand_offset:.2f}",
                "-i", str(sfx_file),
                "-t", f"{dur:.2f}",
                "-af", f"afade=t=in:ss=0:d={fade_in_d:.2f},afade=t=out:st={fade_out_st:.2f}:d={fade_out_d:.2f}",
                "-c:a", "libmp3lame",
                seg_out,
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ambient_segments.append(seg_out)

        # 2. Concatenate ambient segments into one continuous background track
        concat_txt = str(TEMP_DIR / f"ambient_concat_{lang}.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for seg in ambient_segments:
                clean_seg = seg.replace("\\", "/")
                f.write(f"file '{clean_seg}'\n")

        full_ambient = str(TEMP_DIR / f"full_ambient_{lang}.mp3")
        concat_cmd = [
            self.ffmpeg, "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", concat_txt,
            "-c:a", "libmp3lame",
            full_ambient,
        ]
        subprocess.run(concat_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # 3. Build scene-synced Halal whoosh transition timestamps (0% music)
        whoosh_files = self._pick_whoosh_files()
        whoosh_cues_ms: List[int] = []
        if whoosh_files and scene_durations:
            total_dur = sum(scene_durations)
            is_short = total_dur <= 90.0
            step = 1 if is_short else max(1, len(scene_durations) // 20)
            cum_t = 0.0
            for idx, d in enumerate(scene_durations):
                if idx == 0 and is_short:
                    whoosh_cues_ms.append(0)
                elif idx > 0 and (idx % step == 0):
                    # Place whoosh slightly before the visual cut (-120ms) for snappy editorial feel
                    ms = max(0, int(round((cum_t - 0.12) * 1000)))
                    whoosh_cues_ms.append(ms)
                cum_t += d
            whoosh_cues_ms = whoosh_cues_ms[:22]

        # 4. Mix voice + ambient + scene-synced whooshes & normalize to -14 LUFS
        print(
            f"[*] Mixing Voiceover, Halal Ambient & {len(whoosh_cues_ms)} Scene-Synced Whooshes "
            f"(Normalizing to {TARGET_LUFS} LUFS)..."
        )

        inputs = ["-i", voice_audio_path, "-i", full_ambient]
        filter_parts = ["[1:a]volume=0.11[amb]"]
        mix_labels = ["[0:a]", "[amb]"]

        for w_idx, cue_ms in enumerate(whoosh_cues_ms):
            wf = whoosh_files[w_idx % len(whoosh_files)]
            in_idx = 2 + w_idx
            inputs.extend(["-i", wf])
            lbl = f"[wh{w_idx}]"
            vol = 0.34 if cue_ms == 0 else 0.24
            filter_parts.append(
                f"[{in_idx}:a]atrim=0:0.55,afade=t=in:ss=0:d=0.04,afade=t=out:st=0.28:d=0.27,"
                f"volume={vol},adelay={cue_ms}|{cue_ms}{lbl}"
            )
            mix_labels.append(lbl)

        n_inputs = len(mix_labels)
        amix_in = "".join(mix_labels)
        filter_parts.append(
            f"{amix_in}amix=inputs={n_inputs}:duration=first:normalize=0:dropout_transition=2,"
            f"loudnorm=I={TARGET_LUFS}:LRA=7:TP=-1.5[aout]"
        )
        filter_complex = ";".join(filter_parts)

        mix_cmd = [
            self.ffmpeg, "-y",
            *inputs,
            "-filter_complex", filter_complex,
            "-map", "[aout]",
            "-c:a", "aac",
            "-b:a", "192k",
            output_audio_path,
        ]
        res = subprocess.run(mix_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode != 0:
            print("[WARN] Full whoosh/loudnorm mix failed, using safe ambient fallback...")
            fallback_cmd = [
                self.ffmpeg, "-y",
                "-i", voice_audio_path,
                "-i", full_ambient,
                "-filter_complex", "[1:a]volume=0.10[sfx];[0:a][sfx]amix=inputs=2:duration=first:normalize=0",
                "-c:a", "aac",
                "-b:a", "192k",
                output_audio_path,
            ]
            subprocess.run(fallback_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        print(f"[✓] Halal mixed broadcast audio ready: {output_audio_path}")
        return output_audio_path


# Singleton instance
audio_mixer = AudioMixer()

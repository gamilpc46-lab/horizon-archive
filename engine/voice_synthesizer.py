"""
Horizon Archive - Voice Synthesizer & Subtitle Engine
Uses edge-tts with exact WordBoundary millisecond timestamps across all 7 languages,
including chunked synthesis for 30-40 minute Deep-Dive documentaries.
"""

import asyncio
import os
import re
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Optional

import edge_tts
from engine.config import (
    VOICE_DEFAULT,
    SHORTS_WIDTH,
    SHORTS_HEIGHT,
    LONG_WIDTH,
    LONG_HEIGHT,
    FFMPEG_EXE,
    TEMP_DIR,
    resolve_font_for_language
)


def seconds_to_ass_time(seconds: float) -> str:
    """Converts float seconds to ASS subtitle timestamp format: H:MM:SS.cs"""
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    cs = int(round((seconds - int(seconds)) * 100))
    if cs >= 100:
        cs = 99
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _probe_audio_duration(audio_path: str) -> float:
    """Extracts exact duration of synthesized MP3 using FFmpeg stderr probe."""
    try:
        res = subprocess.run([FFMPEG_EXE, "-i", audio_path], capture_output=True, text=True)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _split_text_chunks(text: str, max_chars: int = 2400) -> List[str]:
    """Splits long narration into sentence-safe chunks so Edge-TTS never times out on 40m docs."""
    if len(text) <= max_chars:
        return [text]
    sentences = re.split(r"(?<=[.!?。！？])\s+", text)
    chunks = []
    current = ""
    for sent in sentences:
        if len(current) + len(sent) + 1 > max_chars and current:
            chunks.append(current.strip())
            current = sent
        else:
            current = f"{current} {sent}".strip() if current else sent
    if current:
        chunks.append(current.strip())
    return chunks or [text]


class VoiceSynthesizer:
    def __init__(self, voice: str = VOICE_DEFAULT):
        self.voice = voice

    async def _synthesize_single_chunk(
        self, text: str, out_path: str, rate: str, voice: str
    ) -> List[Dict[str, Any]]:
        communicate = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
        audio_data = bytearray()
        word_bounds = []
        sent_bounds = []

        async for chunk in communicate.stream():
            ctype = chunk["type"]
            if ctype == "audio":
                audio_data.extend(chunk["data"])
            elif ctype in ("WordBoundary", "SentenceBoundary"):
                start_sec = chunk["offset"] / 10_000_000.0
                dur_sec = chunk["duration"] / 10_000_000.0
                item = {
                    "type": ctype,
                    "text": chunk["text"],
                    "start": start_sec,
                    "end": start_sec + dur_sec,
                    "duration": dur_sec,
                }
                if ctype == "WordBoundary":
                    word_bounds.append(item)
                else:
                    sent_bounds.append(item)

        if not audio_data:
            return []

        with open(out_path, "wb") as f:
            f.write(audio_data)

        return word_bounds if word_bounds else sent_bounds

    async def _synthesize_async(
        self, text: str, output_audio_path: str, rate: str = "+0%", voice: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        clean_text = text.replace('"', "").replace("“", "").replace("”", "").replace("—", " - ").strip()
        active_voice = voice or self.voice
        candidate_voices = list(dict.fromkeys([active_voice, self.voice, "en-US-ChristopherNeural"]))
        text_chunks = _split_text_chunks(clean_text, max_chars=2400)

        last_err = None
        for v in candidate_voices:
            try:
                if len(text_chunks) == 1:
                    bounds = await self._synthesize_single_chunk(text_chunks[0], output_audio_path, rate, v)
                    if bounds:
                        dur = _probe_audio_duration(output_audio_path)
                        if dur > bounds[-1]["end"]:
                            bounds[-1]["end"] = dur
                            bounds[-1]["duration"] = max(0.05, dur - bounds[-1]["start"])
                        return bounds
                else:
                    all_bounds: List[Dict[str, Any]] = []
                    chunk_files: List[str] = []
                    cum_offset = 0.0
                    stem = Path(output_audio_path).stem

                    ok = True
                    for idx, ch_txt in enumerate(text_chunks):
                        ch_path = str(TEMP_DIR / f"{stem}_tts_part_{idx}.mp3")
                        ch_bounds = await self._synthesize_single_chunk(ch_txt, ch_path, rate, v)
                        if not ch_bounds:
                            ok = False
                            break
                        ch_dur = _probe_audio_duration(ch_path) or (ch_bounds[-1]["end"] + 0.15)
                        for b in ch_bounds:
                            all_bounds.append({
                                "type": b["type"],
                                "text": b["text"],
                                "start": b["start"] + cum_offset,
                                "end": b["end"] + cum_offset,
                                "duration": b["duration"],
                            })
                        cum_offset += ch_dur
                        chunk_files.append(ch_path)

                    if ok and chunk_files:
                        list_file = str(TEMP_DIR / f"{stem}_tts_concat.txt")
                        with open(list_file, "w", encoding="utf-8") as lf:
                            for cf in chunk_files:
                                lf.write(f"file '{cf.replace(chr(92), '/')}'\n")
                        subprocess.run(
                            [FFMPEG_EXE, "-y", "-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy", output_audio_path],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                        )
                        if os.path.exists(output_audio_path) and os.path.getsize(output_audio_path) > 1000:
                            return all_bounds
            except Exception as e:
                last_err = e

        raise RuntimeError(f"Voice synthesis failed on all candidate voices: {last_err}")

    def synthesize(
        self, text: str, output_audio_path: str, rate: str = "+0%", voice: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Synchronous wrapper for speech synthesis."""
        return asyncio.run(self._synthesize_async(text, output_audio_path, rate=rate, voice=voice))

    def _expand_tokens(self, boundaries: List[Dict[str, Any]], lang_lower: str) -> List[Dict[str, Any]]:
        """Normalizes either WordBoundary or SentenceBoundary events into word tokens with start/end."""
        tokens: List[Dict[str, Any]] = []
        for b in boundaries:
            txt = _escape_ass_text(b.get("text", ""))
            if not txt:
                continue
            if b.get("type") == "WordBoundary":
                tokens.append({"text": txt, "start": b["start"], "end": max(b["start"] + 0.05, b["end"])})
            else:
                words = txt.split()
                if lang_lower == "ja" and any(len(w) > 8 for w in words):
                    expanded = []
                    for w in words:
                        if len(w) > 8:
                            expanded.extend([w[i:i + 4] for i in range(0, len(w), 4)])
                        else:
                            expanded.append(w)
                    words = expanded
                if not words:
                    continue
                total_chars = max(1, sum(len(w) for w in words))
                cur = b["start"]
                dur = max(0.2, b["end"] - b["start"])
                for w in words:
                    w_dur = (len(w) / total_chars) * dur
                    tokens.append({"text": w, "start": cur, "end": cur + w_dur})
                    cur += w_dur
        return tokens

    def generate_ass_subtitles(
        self,
        boundaries: List[Dict[str, Any]],
        output_ass_path: str,
        is_shorts: bool = True,
        lang: str = "en",
    ) -> str:
        """
        Generates exact millisecond-synced ASS subtitles using comma-free Style Fontname
        so libass never shifts style columns. Active spoken word flashes Vivid Gold (#FFEA00).
        """
        width = SHORTS_WIDTH if is_shorts else LONG_WIDTH
        height = SHORTS_HEIGHT if is_shorts else LONG_HEIGHT
        lang_lower = (lang or "en").lower()

        font_family, _ = resolve_font_for_language(lang_lower)
        # Critical safety: ASS style fields are comma-separated
        font_family = font_family.split(",")[0].strip()

        if is_shorts:
            font_size = 68 if lang_lower in ["ja", "ko"] else 76
            margin_v = 480
            margin_lr = int(width * 0.10)  # Strict 80% max safe frame width (10% margin each side)
            outline = 8
            shadow = 4
        else:
            font_size = 44 if lang_lower in ["ja", "ko"] else 50
            margin_v = 85
            margin_lr = int(width * 0.10)  # Strict 80% max safe frame width
            outline = 5
            shadow = 2

        ass_header = f"""[Script Info]
Title: Horizon Archive Subtitles
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
PlayResX: {width}
PlayResY: {height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_family},{font_size},&H00FFFFFF,&H0000EAFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        tokens = self._expand_tokens(boundaries, lang_lower)
        events: List[str] = []

        if is_shorts:
            # Group into ultra-punchy 1-2 word pop captions (or ~7 chars for Japanese)
            groups: List[List[Dict[str, Any]]] = []
            buf: List[Dict[str, Any]] = []
            for tok in tokens:
                buf.append(tok)
                if lang_lower == "ja":
                    char_len = sum(len(t["text"]) for t in buf)
                    ends_sentence = tok["text"].endswith(("。", "！", "？", ".", "!", "?"))
                    if char_len >= 7 or len(buf) >= 3 or ends_sentence:
                        groups.append(buf)
                        buf = []
                else:
                    char_len = sum(len(t["text"]) for t in buf)
                    ends_sentence = tok["text"].endswith((".", "!", "?", "。", "！", "？"))
                    if len(buf) >= 2 or char_len >= 11 or ends_sentence:
                        groups.append(buf)
                        buf = []
            if buf:
                groups.append(buf)

            joiner = "" if lang_lower == "ja" else " "
            for g in groups:
                for active_idx, tok in enumerate(g):
                    start_t = tok["start"]
                    # Extend smoothly up to the start of the next word in the group to eliminate flicker
                    if active_idx + 1 < len(g):
                        end_t = max(tok["end"], g[active_idx + 1]["start"])
                    else:
                        end_t = tok["end"]
                    parts = []
                    for j, w in enumerate(g):
                        txt = w["text"].upper() if lang_lower not in ["ja", "ko"] else w["text"]
                        if j == active_idx:
                            parts.append(r"{\fscx112\fscy112\t(0,75,\fscx100\fscy100)\c&H0000EAFF&}" + txt + r"{\c&H00FFFFFF&}")
                        else:
                            parts.append(txt)
                    display_text = joiner.join(parts)
                    events.append(
                        f"Dialogue: 0,{seconds_to_ass_time(start_t)},{seconds_to_ass_time(end_t)},Default,,0,0,0,,{display_text}"
                    )
        else:
            # Long video: crisp 5-7 word readable cinema lower-third lines
            groups = []
            buf = []
            for tok in tokens:
                buf.append(tok)
                char_len = sum(len(t["text"]) for t in buf)
                ends_sentence = tok["text"].endswith((".", "!", "?", "。", "！", "？"))
                if lang_lower == "ja":
                    if char_len >= 22 or ends_sentence:
                        groups.append(buf)
                        buf = []
                else:
                    if len(buf) >= 7 or char_len >= 42 or ends_sentence:
                        groups.append(buf)
                        buf = []
            if buf:
                groups.append(buf)

            joiner = "" if lang_lower == "ja" else " "
            for g in groups:
                start_t = g[0]["start"]
                end_t = g[-1]["end"]
                line_text = joiner.join(t["text"] for t in g)
                events.append(
                    f"Dialogue: 0,{seconds_to_ass_time(start_t)},{seconds_to_ass_time(end_t)},Default,,0,0,0,,{line_text}"
                )

        full_content = ass_header + "\n".join(events) + "\n"
        with open(output_ass_path, "w", encoding="utf-8") as f:
            f.write(full_content)

        return output_ass_path


# Singleton instance
voice_engine = VoiceSynthesizer()

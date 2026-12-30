"""Synchronized SRT and ASS subtitle generator supporting Tamil (Noto Sans Tamil) and English."""
from __future__ import annotations

import re


def _fmt_srt_time(seconds: float) -> str:
    ms = int(round((seconds % 1) * 1000))
    total = int(seconds)
    s = total % 60
    m = (total // 60) % 60
    h = total // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_ass_time(seconds: float) -> str:
    cs = int(round((seconds % 1) * 100))
    total = int(seconds)
    s = total % 60
    m = (total // 60) % 60
    h = total // 3600
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def split_caption_segments(script: str, total_duration: float) -> list[tuple[float, float, str]]:
    """Split narration script into evenly timed readable subtitle cues."""
    cleaned = re.sub(r"\s+", " ", script.strip())
    if not cleaned:
        return []
    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", cleaned) if s.strip()]
    if not sentences:
        sentences = [cleaned]
    total_chars = sum(len(s) for s in sentences) or 1
    cursor = 0.0
    segments: list[tuple[float, float, str]] = []
    for idx, sentence in enumerate(sentences):
        share = max(1.8, (len(sentence) / total_chars) * total_duration)
        end = total_duration if idx == len(sentences) - 1 else min(total_duration, cursor + share)
        segments.append((cursor, end, sentence))
        cursor = end
    return segments


def build_srt(script: str, total_duration: float) -> str:
    segments = split_caption_segments(script, total_duration)
    lines: list[str] = []
    for i, (start, end, text) in enumerate(segments, start=1):
        lines.append(f"{i}\n{_fmt_srt_time(start)} --> {_fmt_srt_time(end)}\n{text}\n")
    return "\n".join(lines).strip() + "\n"


def build_ass(script: str, total_duration: float, language: str = "ta") -> str:
    font_name = "Noto Sans Tamil" if language == "ta" else "Plus Jakarta Sans"
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_name},52,&H00FFFFFF,&H0010B981,&H00060D1A,&H80000000,"
        "1,0,0,0,100,100,0,0,1,3,1,2,72,72,220,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for start, end, text in split_caption_segments(script, total_duration):
        escaped = text.replace("{", "").replace("}", "").replace("\n", "\\N")
        events.append(f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},Default,,0,0,0,,{escaped}")
    return header + "\n".join(events) + "\n"

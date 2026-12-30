"""Synchronized SRT and ASS subtitle generator supporting Tamil (Noto Sans Tamil) and English."""
from __future__ import annotations

import re


def _fmt_srt_time(seconds: float) -> str:
    safe_sec = max(0.0, float(seconds))
    total_ms = int(round(safe_sec * 1000))
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_ass_time(seconds: float) -> str:
    safe_sec = max(0.0, float(seconds))
    total_cs = int(round(safe_sec * 100))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def _wrap_caption_lines(text: str, max_chars_per_line: int = 34) -> str:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= max_chars_per_line:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return "\\N".join(lines)


def split_caption_segments(script: str, total_duration: float) -> list[tuple[float, float, str]]:
    """Split narration script into proportionally timed subtitle cues synchronized to audio duration."""
    cleaned = re.sub(r"\s+", " ", (script or "").strip())
    if not cleaned:
        return []
    duration = max(0.5, float(total_duration))
    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", cleaned) if s.strip()]
    if not sentences:
        sentences = [cleaned]

    total_chars = sum(len(s) for s in sentences) or 1
    cursor = 0.0
    segments: list[tuple[float, float, str]] = []
    for idx, sentence in enumerate(sentences):
        share = (len(sentence) / total_chars) * duration
        # Keep short cues readable without exceeding total audio length
        end = duration if idx == len(sentences) - 1 else min(duration, cursor + max(0.8, share))
        if end <= cursor:
            end = min(duration, cursor + 0.4)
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
    font_name = "Noto Sans Tamil" if language == "ta" else "Noto Sans"
    font_size = 46 if language == "ta" else 50
    max_chars = 30 if language == "ta" else 36
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_name},{font_size},&H00FFFFFF,&H0010B981,&H00060D1A,&H90060D1A,"
        "1,0,0,0,100,100,0,0,1,3,1,2,72,72,220,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for start, end, text in split_caption_segments(script, total_duration):
        safe_text = text.replace("{", "").replace("}", "").replace("\n", " ")
        wrapped = _wrap_caption_lines(safe_text, max_chars_per_line=max_chars)
        events.append(f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},Default,,0,0,0,,{wrapped}")
    return header + "\n".join(events) + "\n"

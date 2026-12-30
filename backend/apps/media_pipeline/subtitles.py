"""Synchronized SRT and ASS subtitle generator supporting Tamil (Noto Sans Tamil) and English.

Uses dual ASS styles ('Tamil' and 'Latin') so mixed-script captions (e.g. Tamil narration with
brand names, model codes, numbers, or ₹ amounts) never render as square tofu glyphs in libass.
"""
from __future__ import annotations

import re

_TAMIL_RE = re.compile(r"([\u0B80-\u0BFF\u200C\u200D]+)")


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


def _spoken_weight(text: str) -> float:
    """Estimate relative speaking duration weight, ignoring excessive whitespace/punctuation."""
    compact = re.sub(r"[\s.,!?;:|—–\-]+", "", text or "")
    return max(1.0, float(len(compact)))


def _split_long_clause(sentence: str, max_cue_chars: int) -> list[str]:
    """Break long sentences at natural punctuation or word boundaries for mobile readability."""
    cleaned = re.sub(r"\s+", " ", (sentence or "").strip())
    if len(cleaned) <= max_cue_chars:
        return [cleaned] if cleaned else []

    # First try splitting on clause delimiters (commas, semicolons, dashes)
    clauses = [c.strip() for c in re.split(r"(?<=[,;:])\s+|\s+[—–]\s+", cleaned) if c.strip()]
    if len(clauses) == 1:
        # Fall back to balanced word-count split
        words = cleaned.split(" ")
        chunks: list[str] = []
        current = ""
        for word in words:
            cand = word if not current else f"{current} {word}"
            if len(cand) <= max_cue_chars:
                current = cand
            else:
                if current:
                    chunks.append(current)
                current = word
        if current:
            chunks.append(current)
        return chunks

    merged: list[str] = []
    current = ""
    for clause in clauses:
        cand = clause if not current else f"{current} {clause}"
        if len(cand) <= max_cue_chars:
            current = cand
        else:
            if current:
                merged.append(current)
            if len(clause) > max_cue_chars:
                merged.extend(_split_long_clause(clause, max_cue_chars))
                current = ""
            else:
                current = clause
    if current:
        merged.append(current)
    return merged


def _wrap_caption_lines(text: str, max_chars_per_line: int = 34) -> list[str]:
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
    return lines


def _format_ass_mixed_line(line: str, primary_style: str) -> str:
    """Tag Tamil and Latin/numeric runs with dedicated ASS styles to prevent square glyphs."""
    safe = (line or "").replace("{", "").replace("}", "").replace("\\", "")
    if not safe:
        return ""
    if primary_style != "Tamil":
        # Even in English captions, switch to Tamil style if a Tamil word appears
        if not _TAMIL_RE.search(safe):
            return safe
    parts = _TAMIL_RE.split(safe)
    out: list[str] = []
    active = primary_style
    for part in parts:
        if not part:
            continue
        if part.isspace():
            out.append(part)
            continue
        target = "Tamil" if _TAMIL_RE.fullmatch(part) else "Latin"
        if target != active:
            out.append(f"{{\\r{target}}}")
            active = target
        out.append(part)
    return "".join(out)


def split_caption_segments(
    script: str,
    total_duration: float,
    *,
    language: str = "ta",
) -> list[tuple[float, float, str]]:
    """Split narration script into non-overlapping cues synchronized to exact audio duration."""
    cleaned = re.sub(r"\s+", " ", (script or "").strip())
    if not cleaned:
        return []
    duration = max(0.5, float(total_duration))
    max_cue_chars = 56 if language == "ta" else 68

    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", cleaned) if s.strip()]
    cues: list[str] = []
    for sentence in sentences or [cleaned]:
        cues.extend(_split_long_clause(sentence, max_cue_chars=max_cue_chars))
    if not cues:
        cues = [cleaned]

    weights = [_spoken_weight(c) for c in cues]
    total_weight = sum(weights) or 1.0

    cursor = 0.0
    segments: list[tuple[float, float, str]] = []
    last_idx = len(cues) - 1
    for idx, (cue, w) in enumerate(zip(cues, weights)):
        if idx == last_idx:
            start = min(cursor, max(0.0, duration - 0.1))
            end = duration
        else:
            share = (w / total_weight) * duration
            remaining_cues = last_idx - idx
            max_end = max(cursor + 0.25, duration - remaining_cues * 0.25)
            start = cursor
            end = min(max_end, cursor + max(0.65, share))
        if end <= start:
            end = min(duration, start + 0.1)
        segments.append((round(start, 3), round(end, 3), cue))
        cursor = end
    return segments


def build_srt(script: str, total_duration: float, language: str = "ta") -> str:
    segments = split_caption_segments(script, total_duration, language=language)
    lines: list[str] = []
    for i, (start, end, text) in enumerate(segments, start=1):
        lines.append(f"{i}\n{_fmt_srt_time(start)} --> {_fmt_srt_time(end)}\n{text}\n")
    return "\n".join(lines).strip() + "\n"


def build_ass(script: str, total_duration: float, language: str = "ta") -> str:
    """Build mobile-optimized 1080x1920 ASS subtitles with dual Tamil/English font fallback."""
    primary_style = "Tamil" if language == "ta" else "Latin"
    max_chars = 28 if language == "ta" else 34

    # BorderStyle=3 adds a sleek translucent dark backdrop behind captions for high contrast on mobile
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
        "Style: Tamil,Noto Sans Tamil,42,&H00FFFFFF,&H0010B981,&H8C060D1A,&H8C060D1A,"
        "1,0,0,0,100,100,0,0,3,10,0,2,72,72,210,1\n"
        "Style: Latin,Noto Sans,46,&H00FFFFFF,&H0010B981,&H8C060D1A,&H8C060D1A,"
        "1,0,0,0,100,100,0,0,3,10,0,2,72,72,210,1\n"
        f"Style: Default,{'Noto Sans Tamil' if language == 'ta' else 'Noto Sans'},"
        f"{42 if language == 'ta' else 46},&H00FFFFFF,&H0010B981,&H8C060D1A,&H8C060D1A,"
        "1,0,0,0,100,100,0,0,3,10,0,2,72,72,210,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = []
    for start, end, text in split_caption_segments(script, total_duration, language=language):
        safe_text = text.replace("{", "").replace("}", "").replace("\n", " ")
        wrapped_lines = _wrap_caption_lines(safe_text, max_chars_per_line=max_chars)
        formatted = "\\N".join(_format_ass_mixed_line(ln, primary_style) for ln in wrapped_lines)
        events.append(
            f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},{primary_style},,0,0,0,,{formatted}"
        )
    return header + "\n".join(events) + "\n"

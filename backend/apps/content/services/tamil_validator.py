"""Strict Tamil script validator and speech normalizer for TTS & visual rendering.

Rejects Bengali, Devanagari, and unintended foreign scripts inside Tamil narration.
Never silently falls back to English when a Tamil voice is requested.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


# Unicode script blocks explicitly forbidden inside Tamil narration
FORBIDDEN_SCRIPT_RANGES: list[tuple[str, int, int]] = [
    ("Devanagari", 0x0900, 0x097F),
    ("Bengali", 0x0980, 0x09FF),
    ("Gurmukhi", 0x0A00, 0x0A7F),
    ("Gujarati", 0x0A80, 0x0AFF),
    ("Oriya", 0x0B00, 0x0B7F),
    ("Telugu", 0x0C00, 0x0C7F),
    ("Kannada", 0x0C80, 0x0CFF),
    ("Malayalam", 0x0D00, 0x0D7F),
    ("Arabic", 0x0600, 0x06FF),
    ("Cyrillic", 0x0400, 0x04FF),
    ("CJK", 0x4E00, 0x9FFF),
]

TAMIL_RANGE = (0x0B80, 0x0BFF)

TAMIL_VOICES = {"ta-IN-ValluvarNeural", "ta-IN-PallaviNeural"}

ACRONYM_MAP_TA = {
    "USB": "யூ.எஸ்.பி",
    "LED": "எல்.இ.டி",
    "OLED": "ஓ.எல்.இ.டி",
    "AMOLED": "அமோலெட்",
    "HD": "எச்.டி",
    "4K": "ஃபோர் கே",
    "5G": "ஃபைவ் ஜி",
    "ANC": "ஏ.என்.சி",
    "SSD": "எஸ்.எஸ்.டி",
    "RAM": "ராம்",
    "MRP": "எம்.ஆர்.பி",
    "INR": "ரூபாய்",
    "₹": "ரூபாய் ",
    "%": " சதவீதம்",
}


@dataclass
class ScriptValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    tamil_ratio: float = 0.0
    normalized_text: str = ""


def validate_tamil_script(text: str, require_tamil_characters: bool = True) -> ScriptValidationResult:
    """Validate Tamil narration text before TTS or HarfBuzz/FFmpeg rendering."""
    if not text or not text.strip():
        return ScriptValidationResult(valid=False, errors=["Narration text is empty."])

    errors: list[str] = []
    forbidden_found: dict[str, int] = {}
    tamil_chars = 0
    alpha_chars = 0

    for ch in text:
        cp = ord(ch)
        if TAMIL_RANGE[0] <= cp <= TAMIL_RANGE[1]:
            tamil_chars += 1
            alpha_chars += 1
            continue
        for script_name, start, end in FORBIDDEN_SCRIPT_RANGES:
            if start <= cp <= end:
                forbidden_found[script_name] = forbidden_found.get(script_name, 0) + 1
                alpha_chars += 1
                break
        else:
            if ch.isalpha():
                alpha_chars += 1

    for script_name, count in forbidden_found.items():
        errors.append(
            f"Forbidden {script_name} script detected ({count} characters) in Tamil narration."
        )

    if require_tamil_characters and tamil_chars == 0:
        errors.append("Tamil script characters are required when Tamil language/voice is selected.")

    ratio = (tamil_chars / alpha_chars) if alpha_chars > 0 else 0.0
    if require_tamil_characters and alpha_chars > 0 and ratio < 0.35:
        errors.append(
            f"Insufficient Tamil script proportion ({ratio:.0%}). Refusing silent English fallback."
        )

    return ScriptValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        tamil_ratio=round(ratio, 3),
        normalized_text=normalize_tamil_for_tts(text),
    )


def normalize_tamil_for_tts(text: str) -> str:
    """Normalize currency symbols, numbers with commas, and common tech acronyms for natural Tamil TTS."""
    normalized = text
    # Strip commas inside numeric literals like 12,999 -> 12999
    normalized = re.sub(r"(?<=\d),(?=\d)", "", normalized)
    normalized = normalized.replace("₹", "ரூபாய் ")
    normalized = normalized.replace("Rs.", "ரூபாய் ").replace("Rs ", "ரூபாய் ")
    normalized = normalized.replace("%", " சதவீதம்")
    for acronym, spoken in ACRONYM_MAP_TA.items():
        if acronym in ("₹", "%"):
            continue
        normalized = re.sub(rf"\b{re.escape(acronym)}\b", spoken, normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def ensure_voice_matches_language(language: str, voice_name: str) -> None:
    """Block falling back to an English voice when Tamil narration is requested."""
    if language == "ta" and voice_name not in TAMIL_VOICES:
        raise ValueError(
            f"Voice '{voice_name}' is not an approved Tamil voice. Use ta-IN-ValluvarNeural or ta-IN-PallaviNeural."
        )

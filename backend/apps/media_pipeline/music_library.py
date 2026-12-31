"""Original royalty-free instrumental music library & synthesizer for tech product Reels.

Design principles:
- Zero copyrighted YouTube, Instagram, or third-party music downloads.
- Generates crisp, musical 44.1 kHz stereo WAV tracks procedurally using Python stdlib only
  (math, struct, wave, random) so every GitHub Actions runner can render immediately without
  external audio downloads or extra native packages.
- Supports workspace-uploaded commercially licensed soundtracks with rights metadata.
- Selects style automatically by product category and avoids repeating the previous Reel's track.
- Computes accurate beat grids and applies smooth audio fade-in / fade-out.
"""
from __future__ import annotations

import array
import math
import random
import struct
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

SAMPLE_RATE = 44100
DEFAULT_DURATION_SECONDS = 20.0
MIN_REEL_DURATION = 15.0
MAX_REEL_DURATION = 25.0

MUSIC_STYLES: dict[str, dict[str, Any]] = {
    "futuristic_electronic": {
        "label": "Futuristic Electronic",
        "description": "Crisp synth pulse, arpeggiated highlights, and clean modern kick groove.",
        "default_bpm": 124,
        "recommended_categories": ["smartphones", "electronics", "computers"],
    },
    "upbeat_tech": {
        "label": "Upbeat Tech Instrumental",
        "description": "Energetic plucked leads and driving percussion for gadget reveals.",
        "default_bpm": 120,
        "recommended_categories": ["electronics", "smartphones", "accessories"],
    },
    "cinematic_bass": {
        "label": "Cinematic Bass",
        "description": "Deep sub-bass swells and wide impacts crafted for flagship product reveals.",
        "default_bpm": 96,
        "recommended_categories": ["computers", "smartphones", "electronics"],
    },
    "minimal_electronic": {
        "label": "Minimal Electronic",
        "description": "Clean marimba-synth motifs with restrained rhythmic pulse and clarity.",
        "default_bpm": 112,
        "recommended_categories": ["accessories", "books", "home_kitchen", "other"],
    },
    "luxury_ambient": {
        "label": "Luxury Ambient",
        "description": "Warm evolving pads and delicate crystalline tones for refined branding.",
        "default_bpm": 84,
        "recommended_categories": ["fashion", "beauty"],
    },
    "modern_chill": {
        "label": "Modern Chill",
        "description": "Smooth electric-piano chords with a relaxed beat for everyday lifestyle picks.",
        "default_bpm": 100,
        "recommended_categories": ["home_kitchen", "fashion", "books", "beauty", "other"],
    },
}

VIDEO_MUSIC_MOODS: dict[str, dict[str, Any]] = {
    "cinematic_tech": {
        "label": "Cinematic Tech",
        "description": "Deep sub-bass swells and futuristic synth pulses for flagship product reveals.",
        "mapping_style": "cinematic_bass",
        "default_bpm": 96,
    },
    "luxury_ambient": {
        "label": "Luxury Ambient",
        "description": "Warm evolving pads and crystalline tones for refined luxury branding.",
        "mapping_style": "luxury_ambient",
        "default_bpm": 84,
    },
    "corporate_electronic": {
        "label": "Corporate Electronic",
        "description": "Crisp arpeggiated highlights and clean modern electronic pulse.",
        "mapping_style": "futuristic_electronic",
        "default_bpm": 124,
    },
    "energetic_showcase": {
        "label": "Energetic Showcase",
        "description": "Driving percussion and plucked leads built for dynamic product launches.",
        "mapping_style": "upbeat_tech",
        "default_bpm": 120,
    },
    "minimal_chill": {
        "label": "Minimal Chill",
        "description": "Clean marimba-synth motifs with relaxed rhythmic clarity.",
        "mapping_style": "minimal_electronic",
        "default_bpm": 112,
    },
    "future_technology": {
        "label": "Future Technology",
        "description": "Cutting-edge pulse and rhythmic tech grooves for next-gen hardware.",
        "mapping_style": "futuristic_electronic",
        "default_bpm": 126,
    },
    "urban_instrumental": {
        "label": "Urban Instrumental",
        "description": "Smooth electric piano chords with everyday lifestyle rhythm.",
        "mapping_style": "modern_chill",
        "default_bpm": 100,
    },
    "premium_product_launch": {
        "label": "Premium Product Launch",
        "description": "Sophisticated sub-bass depth and refined instrumental shimmer.",
        "mapping_style": "cinematic_bass",
        "default_bpm": 92,
    },
}


def list_video_music_moods() -> list[dict[str, Any]]:
    return [{"key": k, **v} for k, v in VIDEO_MUSIC_MOODS.items()]


def resolve_music_mood_to_style(mood_key: str | None) -> str:
    cleaned = (mood_key or "").strip().lower()
    if cleaned in VIDEO_MUSIC_MOODS:
        return VIDEO_MUSIC_MOODS[cleaned]["mapping_style"]
    if cleaned in MUSIC_STYLES:
        return cleaned
    return "upbeat_tech"


CATEGORY_STYLE_PREFERENCES: dict[str, tuple[str, ...]] = {
    "smartphones": ("futuristic_electronic", "cinematic_bass", "upbeat_tech"),
    "computers": ("cinematic_bass", "futuristic_electronic", "minimal_electronic"),
    "electronics": ("upbeat_tech", "futuristic_electronic", "cinematic_bass"),
    "accessories": ("minimal_electronic", "upbeat_tech", "modern_chill"),
    "fashion": ("luxury_ambient", "modern_chill", "minimal_electronic"),
    "beauty": ("luxury_ambient", "modern_chill", "minimal_electronic"),
    "home_kitchen": ("modern_chill", "minimal_electronic", "upbeat_tech"),
    "books": ("minimal_electronic", "modern_chill", "luxury_ambient"),
    "other": ("upbeat_tech", "modern_chill", "futuristic_electronic"),
}



@dataclass(frozen=True)
class BuiltinTrack:
    id: str
    title: str
    style: str
    bpm: int
    root_midi: int
    chord_progression: tuple[tuple[int, ...], ...]
    variant: int

    def to_dict(self) -> dict[str, Any]:
        meta = MUSIC_STYLES[self.style]
        return {
            "id": self.id,
            "title": self.title,
            "style": self.style,
            "style_label": meta["label"],
            "description": meta["description"],
            "bpm": self.bpm,
            "source": "builtin_original",
            "license_type": "AffiliatePilot Original Synthesis (Commercial Use Allowed)",
            "rights_source": "Procedurally generated original instrumental",
            "commercial_use_allowed": True,
            "recommended_categories": list(meta["recommended_categories"]),
        }


# 12 distinct original compositions (2 distinct variants per style) so consecutive Reels never repeat
BUILTIN_TRACKS: tuple[BuiltinTrack, ...] = (
    BuiltinTrack(
        id="builtin:futuristic_electronic:a",
        title="Neon Pulse (Original)",
        style="futuristic_electronic",
        bpm=124,
        root_midi=50,  # D3 minor
        chord_progression=((0, 3, 7), (-2, 2, 5), (-4, 0, 3), (-5, -2, 2)),
        variant=0,
    ),
    BuiltinTrack(
        id="builtin:futuristic_electronic:b",
        title="Quantum Horizon (Original)",
        style="futuristic_electronic",
        bpm=126,
        root_midi=52,  # E3 minor
        chord_progression=((0, 3, 7), (-4, 0, 3), (3, 7, 10), (-2, 2, 5)),
        variant=1,
    ),
    BuiltinTrack(
        id="builtin:upbeat_tech:a",
        title="Circuit Spark (Original)",
        style="upbeat_tech",
        bpm=120,
        root_midi=53,  # F3 major
        chord_progression=((0, 4, 7), (-3, 0, 4), (-7, -3, 0), (-5, -1, 2)),
        variant=0,
    ),
    BuiltinTrack(
        id="builtin:upbeat_tech:b",
        title="Launch Velocity (Original)",
        style="upbeat_tech",
        bpm=122,
        root_midi=55,  # G3 major
        chord_progression=((0, 4, 7), (-5, -1, 2), (-3, 0, 4), (5, 9, 12)),
        variant=1,
    ),
    BuiltinTrack(
        id="builtin:cinematic_bass:a",
        title="Obsidian Reveal (Original)",
        style="cinematic_bass",
        bpm=96,
        root_midi=48,  # C3 minor
        chord_progression=((0, 3, 7), (-4, 0, 3), (-5, -2, 2), (-2, 2, 5)),
        variant=0,
    ),
    BuiltinTrack(
        id="builtin:cinematic_bass:b",
        title="Titan Sub (Original)",
        style="cinematic_bass",
        bpm=92,
        root_midi=45,  # A2 minor
        chord_progression=((0, 3, 7), (3, 7, 10), (-4, 0, 3), (-2, 2, 5)),
        variant=1,
    ),
    BuiltinTrack(
        id="builtin:minimal_electronic:a",
        title="Clean Grid (Original)",
        style="minimal_electronic",
        bpm=112,
        root_midi=57,  # A3 minor
        chord_progression=((0, 3, 7), (5, 8, 12), (-4, 0, 3), (-2, 2, 5)),
        variant=0,
    ),
    BuiltinTrack(
        id="builtin:minimal_electronic:b",
        title="Precision Glass (Original)",
        style="minimal_electronic",
        bpm=108,
        root_midi=55,  # G3 major
        chord_progression=((0, 4, 7), (4, 7, 11), (5, 9, 12), (-2, 2, 7)),
        variant=1,
    ),
    BuiltinTrack(
        id="builtin:luxury_ambient:a",
        title="Velvet Atelier (Original)",
        style="luxury_ambient",
        bpm=84,
        root_midi=51,  # Eb3 major
        chord_progression=((0, 4, 7, 11), (-3, 0, 4, 7), (5, 9, 12, 16), (-5, -1, 2, 5)),
        variant=0,
    ),
    BuiltinTrack(
        id="builtin:luxury_ambient:b",
        title="Aura Lumina (Original)",
        style="luxury_ambient",
        bpm=80,
        root_midi=53,  # F3 major
        chord_progression=((0, 4, 7, 11), (2, 5, 9, 12), (-3, 0, 4, 7), (-5, -1, 2, 7)),
        variant=1,
    ),
    BuiltinTrack(
        id="builtin:modern_chill:a",
        title="Warm Desk (Original)",
        style="modern_chill",
        bpm=100,
        root_midi=55,  # G3 major
        chord_progression=((0, 4, 7, 11), (4, 7, 11, 14), (2, 5, 9, 12), (-5, -1, 2, 5)),
        variant=0,
    ),
    BuiltinTrack(
        id="builtin:modern_chill:b",
        title="Studio Daylight (Original)",
        style="modern_chill",
        bpm=98,
        root_midi=48,  # C3 major
        chord_progression=((0, 4, 7, 11), (-3, 0, 4, 7), (5, 9, 12, 16), (-5, -1, 2, 5)),
        variant=1,
    ),
)

BUILTIN_BY_ID: dict[str, BuiltinTrack] = {t.id: t for t in BUILTIN_TRACKS}


def list_builtin_tracks() -> list[dict[str, Any]]:
    return [t.to_dict() for t in BUILTIN_TRACKS]


def list_music_styles() -> list[dict[str, Any]]:
    return [{"key": key, **meta} for key, meta in MUSIC_STYLES.items()]


def get_recommended_styles_for_category(category: str | None) -> tuple[str, ...]:
    key = (category or "other").strip().lower()
    return CATEGORY_STYLE_PREFERENCES.get(key, CATEGORY_STYLE_PREFERENCES["other"])


def select_soundtrack_for_product(
    *,
    category: str | None = None,
    requested_style: str | None = None,
    requested_track_id: str | None = None,
    uploaded_tracks: Sequence[dict[str, Any]] = (),
    last_used_track_id: str | None = None,
) -> dict[str, Any]:
    """Select an original or commercially licensed soundtrack, avoiding consecutive repeats.

    Uploaded tracks are eligible ONLY when commercial_use_allowed is explicitly True.
    """
    eligible_uploads = [
        t for t in uploaded_tracks if bool(t.get("commercial_use_allowed")) and t.get("storage_url")
    ]

    # 1. Explicit track ID takes priority if valid & commercial-use cleared
    if requested_track_id:
        req = requested_track_id.strip()
        if req in BUILTIN_BY_ID:
            return BUILTIN_BY_ID[req].to_dict()
        match_upload = next((t for t in eligible_uploads if str(t.get("id")) == req), None)
        if match_upload:
            return {
                **match_upload,
                "source": "uploaded_licensed",
                "bpm": int(match_upload.get("bpm") or MUSIC_STYLES.get(match_upload.get("style", ""), {}).get("default_bpm", 112)),
            }

    # 2. Build candidate pool from requested style or category recommendations
    norm_style = (requested_style or "").strip().lower()
    if norm_style and norm_style != "auto" and norm_style in MUSIC_STYLES:
        style_order = (norm_style,)
    else:
        style_order = get_recommended_styles_for_category(category)

    pool: list[dict[str, Any]] = []
    for style_key in style_order:
        # Prefer licensed uploaded tracks matching this style alongside original built-ins
        style_uploads = [
            {
                **t,
                "source": "uploaded_licensed",
                "bpm": int(t.get("bpm") or MUSIC_STYLES[style_key]["default_bpm"]),
            }
            for t in eligible_uploads
            if (t.get("style") or "").strip().lower() == style_key
        ]
        style_builtins = [t.to_dict() for t in BUILTIN_TRACKS if t.style == style_key]
        pool.extend(style_uploads)
        pool.extend(style_builtins)

    if not pool:
        pool = list_builtin_tracks()

    # 3. Never repeat the exact same soundtrack consecutively when another option exists
    if last_used_track_id and len(pool) > 1:
        non_repeating = [t for t in pool if str(t["id"]) != str(last_used_track_id)]
        if non_repeating:
            return non_repeating[0]

    return pool[0]


def _midi_to_hz(midi_note: int) -> float:
    return 440.0 * (2.0 ** ((midi_note - 69) / 12.0))


def _soft_clip(val: float) -> float:
    # Smooth tanh saturation keeps master bright and punchy without harsh digital clipping
    return math.tanh(val)


def synthesize_instrumental_wav(
    *,
    track_id: str,
    duration_seconds: float = DEFAULT_DURATION_SECONDS,
    output_path: str | Path,
    fade_in_seconds: float = 0.6,
    fade_out_seconds: float = 1.2,
) -> dict[str, Any]:
    """Generate a high-quality stereo 44.1 kHz WAV original instrumental track."""
    track = BUILTIN_BY_ID.get(track_id) or BUILTIN_TRACKS[0]
    duration = max(5.0, min(float(duration_seconds), 60.0))
    total_frames = int(round(duration * SAMPLE_RATE))
    beat_sec = 60.0 / float(track.bpm)
    bar_sec = beat_sec * 4.0
    two_pi = 2.0 * math.pi
    rng = random.Random(hash(track.id) & 0xFFFFFFFF)

    style = track.style
    has_driving_kick = style in ("futuristic_electronic", "upbeat_tech", "cinematic_bass", "minimal_electronic")
    has_hats = style in ("futuristic_electronic", "upbeat_tech", "minimal_electronic", "modern_chill")
    has_arp = style in ("futuristic_electronic", "upbeat_tech", "minimal_electronic")
    is_ambient = style == "luxury_ambient"
    is_cinematic = style == "cinematic_bass"
    is_chill = style == "modern_chill"

    # Precompute tiny noise buffer for crisp hats/rims
    noise_len = SAMPLE_RATE // 8
    noise_buf = [rng.uniform(-1.0, 1.0) for _ in range(noise_len)]

    # Precompute frequencies per chord
    chords_hz = [
        [_midi_to_hz(track.root_midi + semi) for semi in chord]
        for chord in track.chord_progression
    ]
    bass_hz = [_midi_to_hz(track.root_midi - 12 + chord[0]) for chord in track.chord_progression]
    arp_hz = [
        [_midi_to_hz(track.root_midi + 12 + semi) for semi in chord] + [_midi_to_hz(track.root_midi + 24 + chord[0])]
        for chord in track.chord_progression
    ]

    pcm = array.array("h")
    fade_in_f = max(1, int(fade_in_seconds * SAMPLE_RATE))
    fade_out_f = max(1, int(fade_out_seconds * SAMPLE_RATE))

    for i in range(total_frames):
        t = i / SAMPLE_RATE
        bar_idx = int(t / bar_sec) % len(chords_hz)
        bar_pos = t % bar_sec
        beat_idx = int(t / beat_sec)
        beat_pos = t % beat_sec
        eighth_pos = t % (beat_sec / 2.0)
        sixteenth_idx = int(t / (beat_sec / 4.0))
        sixteenth_pos = t % (beat_sec / 4.0)

        # Master fade-in and fade-out envelope
        env_master = 1.0
        if i < fade_in_f:
            env_master = i / fade_in_f
        elif i >= total_frames - fade_out_f:
            env_master = max(0.0, (total_frames - 1 - i) / fade_out_f)

        left = 0.0
        right = 0.0

        # 1. Wide stereo warm pad chord
        chord = chords_hz[bar_idx]
        pad_swell = 0.65 + 0.35 * math.sin(min(math.pi, (bar_pos / bar_sec) * math.pi))
        if has_driving_kick:
            # Subtle sidechain ducking on the kick beat for modern electronic polish
            sidechain = min(1.0, 0.32 + beat_pos * 2.8)
        else:
            sidechain = 1.0

        pad_l = 0.0
        pad_r = 0.0
        for c_i, f_hz in enumerate(chord):
            detune = 1.0 + (0.0028 if c_i % 2 == 0 else -0.0028)
            s_a = math.sin(two_pi * f_hz * t)
            s_b = math.sin(two_pi * (f_hz * detune) * t + 0.4)
            # Soft odd-harmonic shimmer for modern synth character
            s_c = 0.25 * math.sin(two_pi * (f_hz * 2.0) * t) if (is_ambient or is_chill) else 0.12 * math.sin(two_pi * (f_hz * 3.0) * t)
            voice = (s_a + 0.7 * s_b + s_c) * 0.14
            pan = (c_i / max(1, len(chord) - 1)) - 0.5
            pad_l += voice * (0.72 - pan * 0.35)
            pad_r += voice * (0.72 + pan * 0.35)

        pad_gain = (0.95 if is_ambient else 0.58 if is_chill else 0.48) * pad_swell * sidechain
        left += pad_l * pad_gain
        right += pad_r * pad_gain

        # 2. Sub / pulsing tech bass
        b_hz = bass_hz[bar_idx]
        if is_cinematic:
            bass_env = 0.85 * math.exp(-bar_pos * 0.42) + 0.28
            bass_sig = math.sin(two_pi * b_hz * t) + 0.3 * math.sin(two_pi * b_hz * 2.0 * t)
            bass_val = bass_sig * bass_env * 0.36
        elif has_driving_kick:
            pulse = math.exp(-eighth_pos * (6.2 if style == "futuristic_electronic" else 5.0))
            bass_sig = math.sin(two_pi * b_hz * t) + 0.22 * math.tanh(2.4 * math.sin(two_pi * b_hz * 2.0 * t))
            bass_val = bass_sig * (0.3 + 0.7 * pulse) * 0.28 * sidechain
        else:
            bass_env = math.exp(-bar_pos * 0.9) * 0.7 + 0.25
            bass_val = math.sin(two_pi * b_hz * t) * bass_env * 0.22
        left += bass_val
        right += bass_val

        # 3. Crisp arpeggiated tech lead / ambient chimes
        if has_arp:
            notes = arp_hz[bar_idx]
            step_idx = (sixteenth_idx + track.variant) % len(notes)
            # Rest slightly on sparse steps for clean groove
            active = (style != "minimal_electronic") or (sixteenth_idx % 2 == 0)
            if active:
                n_hz = notes[step_idx]
                pluck_env = math.exp(-sixteenth_pos * (14.0 if style == "upbeat_tech" else 11.0))
                pluck = (math.sin(two_pi * n_hz * t) + 0.28 * math.sin(two_pi * n_hz * 2.0 * t)) * pluck_env * 0.14
                pan = math.sin(sixteenth_idx * 0.9) * 0.45
                left += pluck * (0.75 - pan * 0.45)
                right += pluck * (0.75 + pan * 0.45)
        elif is_ambient or is_chill:
            # Sparse crystalline bell/EP chime on chord changes & mid-bar
            bell_pos = bar_pos if bar_pos < bar_sec * 0.5 else bar_pos - bar_sec * 0.5
            bell_idx = 0 if bar_pos < bar_sec * 0.5 else min(len(arp_hz[bar_idx]) - 1, 2)
            bell_hz = arp_hz[bar_idx][bell_idx]
            bell_env = math.exp(-bell_pos * 2.1)
            bell = (math.sin(two_pi * bell_hz * t) + 0.18 * math.sin(two_pi * bell_hz * 3.0 * t)) * bell_env * 0.10
            left += bell * 0.9
            right += bell * 0.72

        # 4. Synthesized punchy kick (no copyright samples)
        if has_driving_kick:
            kick_trigger = (not is_cinematic) or (beat_idx % 4 == 0 or beat_idx % 4 == 2)
            if kick_trigger and beat_pos < 0.28:
                k_freq = 48.0 + 115.0 * math.exp(-beat_pos * 28.0)
                k_env = math.exp(-beat_pos * (12.0 if not is_cinematic else 7.5))
                kick = math.sin(two_pi * k_freq * beat_pos) * k_env * (0.44 if is_cinematic else 0.36)
                left += kick
                right += kick
        elif is_chill and beat_idx % 2 == 0 and beat_pos < 0.22:
            k_freq = 52.0 + 80.0 * math.exp(-beat_pos * 26.0)
            kick = math.sin(two_pi * k_freq * beat_pos) * math.exp(-beat_pos * 14.0) * 0.22
            left += kick
            right += kick

        # 5. Soft crisp off-beat hi-hat / shaker texture
        if has_hats:
            hat_on = (eighth_pos < 0.045) and (
                (style in ("futuristic_electronic", "upbeat_tech")) or (sixteenth_idx % 4 == 2)
            )
            if hat_on:
                h_env = math.exp(-eighth_pos * 85.0)
                # Cheap high-pass texture from differenced noise
                ni = i % noise_len
                hp = noise_buf[ni] - noise_buf[ni - 1]
                hat = hp * h_env * 0.065
                left += hat * 0.85
                right += hat * 1.15

        # Gentle cinematic downbeat riser/impact at bar 0 and transition bars
        if is_cinematic and bar_pos < 0.55 and (bar_idx == 0 or beat_idx % 8 == 0):
            imp = math.sin(two_pi * (42.0 + 60.0 * math.exp(-bar_pos * 10.0)) * bar_pos) * math.exp(-bar_pos * 4.5) * 0.25
            left += imp
            right += imp

        # Master soft limiter -> 16-bit signed stereo PCM
        s_l = int(max(-1.0, min(1.0, _soft_clip(left * 0.92) * env_master)) * 32767)
        s_r = int(max(-1.0, min(1.0, _soft_clip(right * 0.92) * env_master)) * 32767)
        pcm.append(s_l)
        pcm.append(s_r)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())

    return {
        "output_path": str(out),
        "track_id": track.id,
        "title": track.title,
        "style": track.style,
        "bpm": track.bpm,
        "duration_seconds": round(total_frames / SAMPLE_RATE, 3),
        "sample_rate": SAMPLE_RATE,
        "channels": 2,
        "source": "builtin_original",
    }

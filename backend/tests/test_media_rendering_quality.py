"""Regression tests for upgraded image templates, Tamil/English font fallback,
spec-card fallbacks, mixed ASS subtitles, and dynamic multi-scene animated Reels.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from apps.media_pipeline.subtitles import (
    _format_ass_mixed_line,
    build_ass,
    build_srt,
    split_caption_segments,
)
from apps.media_pipeline.video_renderer import (
    REEL_FPS,
    REEL_HEIGHT,
    REEL_WIDTH,
    build_dynamic_reel_ffmpeg_cmd,
    compute_scene_durations,
    render_dynamic_reel,
)
from apps.media_pipeline.worker import _verified_original_price_text


def test_mixed_script_run_splitter_prevents_single_font_tofu():
    pytest.importorskip("PIL")
    from apps.media_pipeline.image_renderer import split_script_runs

    mixed = "Affiliate link: இந்த இணைப்பின் மூலம் ₹2,499 விலையில் கிடைக்கும்."
    runs = split_script_runs(mixed)
    scripts = {s for s, _ in runs}
    assert "latin" in scripts
    assert "ta" in scripts
    # Reconstructed text must match the original character-for-character
    assert "".join(seg for _, seg in runs) == mixed
    # Verify Tamil characters never land inside latin runs and ASCII letters never land inside ta runs
    for script, seg in runs:
        for ch in seg:
            if ch.isspace():
                continue
            if script == "ta":
                assert 0x0B80 <= ord(ch) <= 0x0BFF or ord(ch) in (0x200C, 0x200D)
            else:
                assert not (0x0B80 <= ord(ch) <= 0x0BFF)


def test_mixed_ass_subtitles_dual_styles_and_brace_sanitization():
    script = "இன்று 5G AMOLED திரை கொண்ட தயாரிப்பு ₹2,499 மட்டும். {bad} இணைப்பு அறிவிப்பு."
    ass = build_ass(script, 18.0, language="ta")

    assert "Style: Tamil,Noto Sans Tamil" in ass
    assert "Style: Latin,Noto Sans" in ass
    assert r"{\rLatin}" in ass
    assert r"{\rTamil}" in ass
    # Injected curly braces from untrusted text must be stripped
    assert "{bad}" not in ass
    # BorderStyle=3 translucent dark backdrop for mobile contrast
    assert ",3,10,0,2,72,72,210,1" in ass

    # Pure English helper preserves clean text without unnecessary switching
    assert _format_ass_mixed_line("Verified specs only", "Latin") == "Verified specs only"


def test_caption_segments_monotonic_non_overlapping_and_synced_to_duration():
    long_ta = (
        "இன்று இந்த தயாரிப்பின் சரிபார்க்கப்பட்ட விவரங்களைப் பார்க்கலாம், "
        "நீடித்த பேட்டரி மற்றும் வேகமான சார்ஜிங் வசதியுடன் கிடைக்கிறது. "
        "தற்போதைய விலையும் இருப்பும் அதிகாரப்பூர்வ தளத்தில் சரிபார்க்கப்பட்டது! "
        "முழு விவரங்களை ஸ்டோர்ஃப்ரண்ட் இணைப்பில் பார்க்கவும்."
    )
    duration = 21.4
    segments = split_caption_segments(long_ta, duration, language="ta")
    assert len(segments) >= 3
    assert segments[0][0] == 0.0
    assert segments[-1][1] == pytest.approx(duration, abs=0.05)

    for idx in range(len(segments)):
        start, end, text = segments[idx]
        assert end > start
        assert text.strip()
        if idx > 0:
            assert start >= segments[idx - 1][1] - 0.001

    srt = build_srt(long_ta, duration, language="ta")
    assert "00:00:21,400" in srt


def test_compute_scene_durations_lands_on_exact_total_with_xfade():
    for scene_count in (1, 2, 4, 5):
        total = 20.0
        durations, eff_trans = compute_scene_durations(total, scene_count, transition_duration=0.45)
        assert len(durations) == scene_count
        net_duration = sum(durations) - (scene_count - 1) * eff_trans
        assert net_duration == pytest.approx(total, abs=0.02)
        for d in durations:
            assert d >= 1.5

    # Very short audio safely disables transitions without negative durations
    short_durs, short_trans = compute_scene_durations(2.0, 3, transition_duration=0.45)
    assert short_trans == 0.0
    assert sum(short_durs) == pytest.approx(2.0, abs=0.02)


def test_build_dynamic_reel_ffmpeg_cmd_enforces_spec_and_transitions(tmp_path):
    scenes = [tmp_path / f"scene_{i}.png" for i in range(4)]
    for s in scenes:
        s.write_bytes(b"png")
    audio = tmp_path / "narration.mp3"
    audio.write_bytes(b"mp3")
    ass = tmp_path / "captions.ass"
    ass.write_text("[Script Info]\n", encoding="utf-8")
    out = tmp_path / "out.mp4"

    cmd = build_dynamic_reel_ffmpeg_cmd(
        ffmpeg_bin="ffmpeg",
        scene_paths=scenes,
        narration_audio_path=audio,
        ass_subtitle_path=ass,
        output_mp4_path=out,
        total_duration=19.5,
        enable_transitions=True,
    )
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "zoompan=" in fc
    assert "xfade=transition=" in fc
    assert "ass=" in fc
    assert "libx264" in cmd
    assert "yuv420p" in cmd
    assert "aac" in cmd
    assert str(REEL_FPS) in cmd
    assert "+faststart" in cmd

    # Concat fallback stays animated (still uses zoompan, zero xfade)
    fallback_cmd = build_dynamic_reel_ffmpeg_cmd(
        ffmpeg_bin="ffmpeg",
        scene_paths=scenes,
        narration_audio_path=audio,
        ass_subtitle_path=ass,
        output_mp4_path=out,
        total_duration=19.5,
        enable_transitions=False,
    )
    fb_fc = fallback_cmd[fallback_cmd.index("-filter_complex") + 1]
    assert "zoompan=" in fb_fc
    assert "concat=n=4:v=1:a=0" in fb_fc
    assert "xfade=" not in fb_fc


def test_render_dynamic_reel_falls_back_on_xfade_failure_and_tracks_target_window(tmp_path):
    scenes = [tmp_path / "s1.png", tmp_path / "s2.png", tmp_path / "s3.png"]
    for s in scenes:
        s.write_bytes(b"png")
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"mp3")
    ass = tmp_path / "cap.ass"
    ass.write_text("[Script Info]\n", encoding="utf-8")
    out = tmp_path / "reel.mp4"

    first_fail = MagicMock(returncode=1, stderr="No such filter: 'xfade'", stdout="")
    second_ok = MagicMock(returncode=0, stderr="", stdout="")
    fake_probe = {
        "valid": True,
        "width": REEL_WIDTH,
        "height": REEL_HEIGHT,
        "fps": 30.0,
        "video_codec": "h264",
        "audio_codec": "aac",
        "duration_seconds": 18.4,
        "file_size_bytes": 123456,
    }

    with patch("apps.media_pipeline.video_renderer.shutil.which", return_value="/usr/bin/ffmpeg"), \
         patch("apps.media_pipeline.video_renderer.subprocess.run", side_effect=[first_fail, second_ok]) as mock_run, \
         patch("apps.media_pipeline.video_renderer.probe_video", return_value=fake_probe):
        res = render_dynamic_reel(
            scene_paths=scenes,
            narration_audio_path=audio,
            ass_subtitle_path=ass,
            output_mp4_path=out,
            total_duration=18.4,
        )
    assert mock_run.call_count == 2
    assert res["has_transitions"] is False
    assert res["scene_count"] == 3
    assert res["target_15_25s_met"] is True


def test_verified_original_price_helper_never_fabricates_or_leaks_amazon_price():
    class Prod:
        def __init__(self, *, verified, orig, curr, amazon=False, auth=True):
            self.original_price_verified = verified
            self.original_price = Decimal(orig) if orig is not None else None
            self.current_price = Decimal(curr)
            self.currency = "INR"
            self.is_amazon_product = amazon
            self.is_price_authorized = auth

    assert _verified_original_price_text(Prod(verified=False, orig="2999", curr="1999")) is None
    assert _verified_original_price_text(Prod(verified=True, orig="1999", curr="1999")) is None
    assert _verified_original_price_text(Prod(verified=True, orig="2999", curr="1999", amazon=True, auth=False)) is None
    assert _verified_original_price_text(Prod(verified=True, orig="2999", curr="1999")) == "INR 2999"


def test_render_promotional_graphic_and_storyboard_spec_cards(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image
    from apps.media_pipeline.image_renderer import (
        render_promotional_graphic,
        render_reel_storyboard_frames,
    )

    disclosure_mixed = "Affiliate link disclosure — இணைப்பு அறிவிப்பு: இந்த இணைப்பு மூலம் கமிஷன் கிடைக்கலாம்."
    specs = ["6.7-inch AMOLED display", "5000 mAh battery", "5G dual SIM", "USB-C fast charging"]

    # Blocked when rights missing and policy blocks text-only
    with pytest.raises(PermissionError):
        render_promotional_graphic(
            output_path=tmp_path / "blocked.png",
            format_type="1080x1080",
            preset_key="featured_product",
            product_title="Test Phone",
            merchant="Shop",
            price_text="INR 19999",
            disclosure=disclosure_mixed,
            has_media_rights=False,
            block_without_rights=True,
        )

    # Spec-card fallback (unverified deal badge must stay neutral)
    out_sq = tmp_path / "spec_1080x1080.png"
    info_sq = render_promotional_graphic(
        output_path=out_sq,
        format_type="1080x1080",
        preset_key="deal_of_the_day",
        product_title="Smartwatch Pro",
        merchant="VerifiedMerchant",
        price_text="Check price on Amazon",
        disclosure=disclosure_mixed,
        has_media_rights=False,
        specs=specs,
        is_verified_deal=False,
        language="ta",
    )
    assert out_sq.exists()
    assert info_sq["used_text_only_fallback"] is True
    assert info_sq["header_label"] == "FEATURED PRODUCT"
    with Image.open(out_sq) as img:
        assert img.size == (1080, 1080)

    # Authorized product image displayed prominently
    photo_path = tmp_path / "authorized_product.png"
    Image.new("RGBA", (400, 400), (59, 130, 246, 255)).save(photo_path, format="PNG")
    out_tall = tmp_path / "photo_1080x1350.png"
    info_tall = render_promotional_graphic(
        output_path=out_tall,
        format_type="1080x1350",
        preset_key="deal_of_the_day",
        product_title="Wireless Headphones",
        merchant="AudioStore",
        price_text="INR 3499",
        original_price_text="INR 4999",
        disclosure=disclosure_mixed,
        has_media_rights=True,
        product_image_path=photo_path,
        specs=specs,
        is_verified_deal=True,
        language="en",
    )
    assert out_tall.exists()
    assert info_tall["used_text_only_fallback"] is False
    assert info_tall["header_label"] == "VERIFIED OFFER"
    with Image.open(out_tall) as img:
        assert img.size == (1080, 1350)

    # Multi-scene 1080x1920 Reel storyboard with 4 verified specs produces 5 scenes
    sb = render_reel_storyboard_frames(
        output_dir=tmp_path / "scenes",
        preset_key="electronics_spotlight",
        product_title="Wireless Headphones",
        merchant="AudioStore",
        price_text="INR 3499",
        disclosure=disclosure_mixed,
        has_media_rights=True,
        product_image_path=photo_path,
        specs=specs,
        is_verified_deal=False,
        language="ta",
    )
    assert sb["scene_count"] == 5
    for scene in sb["scenes"]:
        sp = Path(scene["path"])
        assert sp.exists()
        with Image.open(sp) as simg:
            assert simg.size == (1080, 1920)

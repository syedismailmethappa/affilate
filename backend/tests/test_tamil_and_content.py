import pytest

from apps.content.services.gemini_service import append_affiliate_disclosure
from apps.content.services.tamil_validator import (
    ensure_voice_matches_language,
    normalize_tamil_for_tts,
    validate_tamil_script,
)
from apps.media_pipeline.subtitles import build_ass, build_srt


def test_tamil_validator_accepts_clean_tamil():
    text = "இன்று சிறந்த தயாரிப்பு ₹2,499 மட்டும். 5G மற்றும் AMOLED திரை."
    res = validate_tamil_script(text)
    assert res.valid is True
    assert "ரூபாய்" in res.normalized_text
    assert "ஃபைவ் ஜி" in res.normalized_text


def test_tamil_validator_rejects_devanagari_and_bengali():
    mixed_devanagari = "இன்று சிறந்த தயாரிப்பு नमस्ते உலகம்"
    assert validate_tamil_script(mixed_devanagari).valid is False

    mixed_bengali = "இன்று சிறந்த தயாரிப்பு বাংলা"
    assert validate_tamil_script(mixed_bengali).valid is False


def test_tamil_voice_rejects_english_fallback():
    with pytest.raises(ValueError):
        ensure_voice_matches_language("ta", "en-IN-NeerjaNeural")
    ensure_voice_matches_language("ta", "ta-IN-ValluvarNeural")
    ensure_voice_matches_language("ta", "ta-IN-PallaviNeural")


def test_normalizer_strips_commas_in_numbers():
    assert "12999" in normalize_tamil_for_tts("விலை ₹12,999 மட்டுமே")


@pytest.mark.django_db
def test_affiliate_disclosure_appended(workspace_a):
    out = append_affiliate_disclosure("Great specs for the price.", "en", workspace_a)
    assert "affiliate links" in out.lower()


def test_srt_and_ass_subtitles_contain_tamil_text():
    sample = "முதல் வரி. இரண்டாவது வரி."
    srt = build_srt(sample, 10.0)
    ass = build_ass(sample, 10.0, language="ta")
    assert "-->" in srt and "முதல் வரி." in srt
    assert "Noto Sans Tamil" in ass and "Dialogue:" in ass

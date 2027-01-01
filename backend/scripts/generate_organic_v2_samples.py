#!/usr/bin/env python3
"""Generate sample Organic Content V2 previews (English Reel, Tamil Reel, editorial Carousel).

Runs strictly in zero-cost mode (official free-tier Pexels/Pixabay APIs if configured,
otherwise original topic-specific vector illustrations + edge-tts/espeak-ng + auto-ducked
procedural background music).

Usage (from backend/):
    PYTHONPATH=. python scripts/generate_organic_v2_samples.py --out tmp/organic_v2_samples
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from apps.automation.organic_planner import (
    build_organic_post_draft,
    evaluate_organic_quality_gate,
    select_next_organic_topic,
)
from apps.media_pipeline.organic_renderer_v2 import (
    render_organic_carousel_v2,
    render_organic_reel_v2,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Organic Content V2 sample previews")
    parser.add_argument("--out", default="tmp/organic_v2_samples", help="Output directory")
    parser.add_argument("--brand", default="ISMAA", help="Watermark brand name")
    parser.add_argument("--handle", default="ismaa_products24l7", help="Instagram handle")
    parser.add_argument("--allow-illustrations", action="store_true", help="Disable strict real-photo/video requirement")
    args = parser.parse_args()
    strict_full_bleed = not bool(args.allow_illustrations)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, object] = {}
    used_keys: set[str] = set()
    used_assets: set[str] = set()
    last_track_id: str | None = None

    # 1. English Reel (1080x1920 H.264/AAC)
    topic_en = select_next_organic_topic(used_topic_keys=used_keys, preferred_category="smartphone_tips")
    used_keys.add(topic_en["topic_key"])
    draft_en = build_organic_post_draft(
        topic=topic_en,
        language="en",
        content_format="reel",
        brand_name=args.brand,
        instagram_handle=args.handle,
        variation_index=0,
    )
    en_res = render_organic_reel_v2(
        slides=draft_en["script_slides"],
        output_path=out_dir / "sample_en_reel.mp4",
        category=draft_en["category"],
        topic_key=draft_en["topic_key"],
        language="en",
        brand_name=args.brand,
        instagram_handle=args.handle,
        hook_text=draft_en["hook"],
        cta_text=draft_en["cta_text"],
        recent_asset_ids=used_assets,
        last_used_track_id=last_track_id,
        require_real_visuals=strict_full_bleed,
    )
    used_assets.update(en_res["visuals"].get("used_asset_ids") or [])
    last_track_id = en_res["audio_mix"].get("music_track_id")
    en_gate = evaluate_organic_quality_gate(
        {**draft_en, "media_urls": [f"file://{en_res['path']}"], "media_format": "mp4", "media_width": 1080, "media_height": 1920},
        require_media=True,
        v2_validation=en_res["quality"],
    )
    report["en_reel"] = {"path": en_res["path"], "tts": en_res["tts"], "audio_mix": en_res["audio_mix"], "visual_counts": en_res["visuals"]["counts"], "quality": en_gate}

    # 2. Tamil Reel (1080x1920 H.264/AAC)
    topic_ta = select_next_organic_topic(used_topic_keys=used_keys, preferred_category="money_saving")
    used_keys.add(topic_ta["topic_key"])
    draft_ta = build_organic_post_draft(
        topic=topic_ta,
        language="ta",
        content_format="reel",
        brand_name=args.brand,
        instagram_handle=args.handle,
        variation_index=1,
    )
    ta_res = render_organic_reel_v2(
        slides=draft_ta["script_slides"],
        output_path=out_dir / "sample_ta_reel.mp4",
        category=draft_ta["category"],
        topic_key=draft_ta["topic_key"],
        language="ta",
        brand_name=args.brand,
        instagram_handle=args.handle,
        hook_text=draft_ta["hook"],
        cta_text=draft_ta["cta_text"],
        recent_asset_ids=used_assets,
        last_used_track_id=last_track_id,
        require_real_visuals=strict_full_bleed,
    )
    used_assets.update(ta_res["visuals"].get("used_asset_ids") or [])
    ta_gate = evaluate_organic_quality_gate(
        {**draft_ta, "media_urls": [f"file://{ta_res['path']}"], "media_format": "mp4", "media_width": 1080, "media_height": 1920},
        require_media=True,
        v2_validation=ta_res["quality"],
    )
    report["ta_reel"] = {"path": ta_res["path"], "tts": ta_res["tts"], "audio_mix": ta_res["audio_mix"], "visual_counts": ta_res["visuals"]["counts"], "quality": ta_gate}

    # 3. Editorial Carousel (1080x1350 JPEGs)
    topic_car = select_next_organic_topic(used_topic_keys=used_keys, preferred_category="gadget_buying_guides")
    draft_car = build_organic_post_draft(
        topic=topic_car,
        language="en",
        content_format="carousel",
        brand_name=args.brand,
        instagram_handle=args.handle,
        variation_index=2,
    )
    car_res = render_organic_carousel_v2(
        slides=draft_car["script_slides"],
        output_dir=out_dir / "sample_carousel",
        category=draft_car["category"],
        topic_key=draft_car["topic_key"],
        language="en",
        brand_name=args.brand,
        instagram_handle=args.handle,
        recent_asset_ids=used_assets,
        require_real_visuals=strict_full_bleed,
    )
    car_gate = evaluate_organic_quality_gate(
        {
            **draft_car,
            "media_urls": [f"file://{s['path']}" for s in car_res["slides"]],
            "media_format": "jpeg",
            "media_width": 1080,
            "media_height": 1350,
        },
        require_media=True,
        v2_validation=car_res["quality"],
    )
    report["carousel"] = {
        "slide_count": len(car_res["slides"]),
        "visual_counts": car_res["visuals"]["counts"],
        "quality": car_gate,
    }

    report_path = out_dir / "quality_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

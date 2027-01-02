"""Independent, zero-cost Organic Content V3 Planner & Quality Gate.

Generates original educational Instagram content topics, hooks, carousel slides,
Reel subtitle cues, captions, CTAs, and hashtags in English, Tamil, and Bilingual modes
across 18 educational categories, 12 structured V3 formats, 10 editorial design styles,
and 365+ distinct educational topics (yielding 1,000+ non-repetitive variations).
Never fabricates product prices, discounts, specifications, reviews, or affiliate links.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

ORGANIC_CATEGORIES: tuple[str, ...] = (
    "smartphone_tips",
    "gadget_buying_guides",
    "home_kitchen_tips",
    "shopping_mistakes",
    "money_saving_tips",
    "tech_facts",
    "product_selection_guides",
    "tamil_english_education",
    "electronics_basics",
    "audio_accessories",
    "mobile_camera_tips",
    "digital_safety",
    "appliance_maintenance",
    "productivity_tools",
    "everyday_shortcuts",
    "myth_vs_fact",
    "smart_home_basics",
    "student_tech_guides",
)

V3_CONTENT_FORMATS: tuple[str, ...] = (
    "tip_carousel",
    "comparison_carousel",
    "checklist",
    "myth_vs_fact",
    "step_by_step_guide",
    "quick_explainer_reel",
    "bilingual_breakdown",
    "mistake_alert",
    "buying_framework",
    "feature_glossary",
    "maintenance_routine",
    "single_insight_card",
)

V3_FORMAT_SPECS: dict[str, dict[str, str]] = {
    "tip_carousel": {"meta_format": "carousel", "label": "Practical Tip Carousel"},
    "comparison_carousel": {"meta_format": "carousel", "label": "Smart Comparison Carousel"},
    "checklist": {"meta_format": "carousel", "label": "Actionable Checklist"},
    "myth_vs_fact": {"meta_format": "carousel", "label": "Myth vs Fact Breakdown"},
    "step_by_step_guide": {"meta_format": "carousel", "label": "Step-by-Step Guide"},
    "quick_explainer_reel": {"meta_format": "reel", "label": "Quick Explainer Reel"},
    "bilingual_breakdown": {"meta_format": "carousel", "label": "Tamil + English Breakdown"},
    "mistake_alert": {"meta_format": "carousel", "label": "Common Mistake Alert"},
    "buying_framework": {"meta_format": "carousel", "label": "Buyer Decision Framework"},
    "feature_glossary": {"meta_format": "carousel", "label": "Plain-English Tech Glossary"},
    "maintenance_routine": {"meta_format": "carousel", "label": "Care & Maintenance Routine"},
    "single_insight_card": {"meta_format": "image", "label": "Single High-Impact Insight"},
}

HOOK_TEMPLATES_EN: tuple[str, ...] = (
    "Here is the quick check most buyers skip.",
    "One tiny habit that saves you from an early replacement.",
    "Before you tap buy, take 20 seconds to check this.",
    "Why this everyday gadget stops working sooner than expected.",
    "Three practical clues worth spotting right away.",
    "A simple rule that keeps your setup dependable.",
    "If you use this every day, this detail matters most.",
    "Do not overlook this simple detail before spending.",
    "Five quiet habits that make daily tech work smoothly.",
    "Read this calm breakdown before choosing your next upgrade.",
)

HOOK_TEMPLATES_TA: tuple[str, ...] = (
    "வாங்கும் முன் இந்த 20 விநாடி சரிபார்ப்பை பாருங்கள்!",
    "பெரும்பாலானோர் கவனிக்காத ஒரு முக்கிய விஷயம்.",
    "தினமும் பயன்படுத்தும் சாதனங்களில் இந்தத் தவறை தவிர்க்கவும்.",
    "பணம் வீணாகாமல் இருக்க இந்த எளிய வழியை பின்பற்றுங்கள்.",
    "உங்கள் சாதனம் நீண்ட நாள் உழைக்க இதுதான் சுலபமான வழி.",
    "இதை தெரிந்து கொண்டால் அடுத்த தேர்வு இன்னும் எளிதாக இருக்கும்.",
    "சிறிய கவனம் உங்கள் தினசரி பயன்பாட்டை மிகவும் எளிதாக்கும்.",
    "வாங்குவதற்கு முன் இந்த எளிய விவரங்களை சரிபாருங்கள்.",
)

CTA_TEMPLATES_EN: tuple[str, ...] = (
    "Save this checklist for the next time you compare options. More practical guides on @ismaa_products24l7.",
    "Send this to someone planning an upgrade this week — follow ISMAA for everyday tech clarity.",
    "Bookmark this so it is handy when you need it. Daily tips at @ismaa_products24l7.",
    "Which check do you usually look at first? Keep this saved with ISMAA.",
    "Share this practical guide with a friend who loves smart buying habits — ISMAA.",
)

CTA_TEMPLATES_TA: tuple[str, ...] = (
    "அடுத்த முறை வாங்கும்போது பயன்பட Save செய்யுங்கள். தினசரி வழிகாட்டுதலுக்கு @ismaa_products24l7.",
    "உங்கள் நண்பர் யாராவது இதைத் தேடிக்கொண்டிருந்தால் பகிருங்கள் — ISMAA.",
    "மறக்காமல் இருக்க Bookmark செய்து கொள்ளுங்கள். பயனுள்ள தகவல்களுக்கு ISMAA-வை பின்தொடருங்கள்.",
    "தினசரி தமிழ் மற்றும் ஆங்கில வழிகாட்டுதலுக்கு ISMAA பக்கத்தை Save செய்து கொள்ளுங்கள்.",
)

# 10 rotating editorial design styles (light + dark magazine variety — zero repetitive card style)
DESIGN_STYLES: tuple[dict[str, str], ...] = (
    {"id": "obsidian_editorial", "bg": "#0B1120", "surface": "#131D33", "accent": "#38BDF8", "text": "#F8FAFC", "muted": "#CBD5E1", "mode": "dark"},
    {"id": "warm_magazine", "bg": "#FAF7F2", "surface": "#FFFFFF", "accent": "#D97706", "text": "#1C1917", "muted": "#57534E", "mode": "light"},
    {"id": "slate_clean", "bg": "#F1F5F9", "surface": "#FFFFFF", "accent": "#0F766E", "text": "#0F172A", "muted": "#475569", "mode": "light"},
    {"id": "emerald_modern", "bg": "#071A16", "surface": "#0E2923", "accent": "#34D399", "text": "#F8FAFC", "muted": "#A7F3D0", "mode": "dark"},
    {"id": "crimson_alert", "bg": "#1A0D12", "surface": "#2A151D", "accent": "#FB7185", "text": "#FFF1F2", "muted": "#FECDD3", "mode": "dark"},
    {"id": "cobalt_minimal", "bg": "#EEF2FF", "surface": "#FFFFFF", "accent": "#4338CA", "text": "#1E1B4B", "muted": "#4338CA", "mode": "light"},
    {"id": "amber_studio", "bg": "#16110A", "surface": "#241B10", "accent": "#FBBF24", "text": "#FFFBEB", "muted": "#FDE68A", "mode": "dark"},
    {"id": "indigo_journal", "bg": "#11162E", "surface": "#1B2347", "accent": "#818CF8", "text": "#EEF2FF", "muted": "#C7D2FE", "mode": "dark"},
    {"id": "sandstone_editorial", "bg": "#F7F3EA", "surface": "#FFFFFF", "accent": "#B45309", "text": "#1F1A14", "muted": "#5C5346", "mode": "light"},
    {"id": "teal_contrast", "bg": "#061E24", "surface": "#0C313B", "accent": "#2DD4BF", "text": "#F0FDFA", "muted": "#99F6E4", "mode": "dark"},
)

CATEGORY_DEFAULT_STYLES: dict[str, tuple[str, ...]] = {
    "smartphone_tips": ("obsidian_editorial", "slate_clean", "cobalt_minimal"),
    "gadget_buying_guides": ("cobalt_minimal", "obsidian_editorial", "amber_studio"),
    "home_kitchen_tips": ("warm_magazine", "emerald_modern", "sandstone_editorial"),
    "shopping_mistakes": ("crimson_alert", "warm_magazine", "obsidian_editorial"),
    "money_saving_tips": ("emerald_modern", "warm_magazine", "teal_contrast"),
    "tech_facts": ("obsidian_editorial", "indigo_journal", "slate_clean"),
    "product_selection_guides": ("slate_clean", "amber_studio", "cobalt_minimal"),
    "tamil_english_education": ("amber_studio", "warm_magazine", "indigo_journal"),
    "electronics_basics": ("indigo_journal", "slate_clean", "obsidian_editorial"),
    "audio_accessories": ("obsidian_editorial", "teal_contrast", "amber_studio"),
    "mobile_camera_tips": ("sandstone_editorial", "obsidian_editorial", "emerald_modern"),
    "digital_safety": ("crimson_alert", "indigo_journal", "slate_clean"),
    "appliance_maintenance": ("warm_magazine", "teal_contrast", "slate_clean"),
    "productivity_tools": ("slate_clean", "indigo_journal", "cobalt_minimal"),
    "everyday_shortcuts": ("emerald_modern", "amber_studio", "warm_magazine"),
    "myth_vs_fact": ("crimson_alert", "obsidian_editorial", "teal_contrast"),
    "smart_home_basics": ("teal_contrast", "cobalt_minimal", "obsidian_editorial"),
    "student_tech_guides": ("cobalt_minimal", "sandstone_editorial", "emerald_modern"),
}

# Scene-specific stock search keywords, primary subject, diagram types, and comparison pairs per topic
TOPIC_VISUAL_METADATA: dict[str, dict[str, Any]] = {
    "phone_battery_care_basics": {
        "primary_subject": "smartphone battery charging",
        "diagram_type": "battery_curve",
        "scene_keywords": [
            ["smartphone charging cable desk", "smartphone battery closeup"],
            ["smartphone plugged charging cable nightstand"],
            ["holding smartphone warm sunlight hand"],
            ["smartphone screen display brightness hand"],
            ["usb phone charger adapter cable"],
        ],
        "comparison_pair": ("Letting charge hit 0% & hot overnight", "Keeping charge moderate & cool"),
    },
    "phone_storage_cleanup_guide": {
        "primary_subject": "smartphone screen storage",
        "diagram_type": "storage_bars",
        "scene_keywords": [
            ["person using smartphone hand closeup"],
            ["smartphone apps screen icons closeup"],
            ["viewing photos smartphone gallery screen"],
            ["smartphone headphones music streaming"],
            ["laptop smartphone backup cable desk"],
        ],
        "comparison_pair": ("Deleting priceless photos first", "Clearing cache, duplicates & backing up"),
    },
    "phone_privacy_permissions_check": {
        "primary_subject": "smartphone privacy security",
        "diagram_type": "checklist_grid",
        "scene_keywords": [
            ["smartphone security lock screen closeup"],
            ["person holding smartphone map screen"],
            ["smartphone camera lens closeup"],
            ["smartphone laptop password security screen"],
        ],
        "comparison_pair": ("Leaving 'Always' access on every app", "Limiting location, mic & camera"),
    },
    "earbuds_buying_checklist": {
        "primary_subject": "wireless earbuds case",
        "diagram_type": "comparison_bars",
        "scene_keywords": [
            ["wireless earbuds charging case closeup"],
            ["person wearing wireless earbuds ear"],
            ["wireless earbuds phone call outdoor"],
            ["earbuds charging case usb cable"],
            ["wireless earphones headphones table"],
        ],
        "comparison_pair": ("Buying on looks & hype alone", "Checking fit, call mic & warranty"),
    },
    "power_bank_selection_basics": {
        "primary_subject": "portable power bank charger",
        "diagram_type": "checklist_grid",
        "scene_keywords": [
            ["portable power bank charging smartphone"],
            ["power bank battery charger usb cable"],
            ["usb power bank ports charging cable"],
            ["power bank charging smartphone travel"],
            ["compact power bank phone battery charger"],
        ],
        "comparison_pair": ("Heaviest uncertified pack", "Compact certified match for your bag"),
    },
    "mixer_grinder_care_tips": {
        "primary_subject": "kitchen blender appliance",
        "diagram_type": "kitchen_flow",
        "scene_keywords": [
            ["kitchen blender appliance counter"],
            ["kitchen blender jar ingredients cooking"],
            ["modern kitchen counter blender appliance"],
            ["cleaning kitchen blender jar towel"],
            ["kitchen appliance countertop home"],
        ],
        "comparison_pair": ("Overfilling jars nonstop", "Leaving headroom & short rests"),
    },
    "small_kitchen_organization": {
        "primary_subject": "organized kitchen counter jars",
        "diagram_type": "kitchen_flow",
        "scene_keywords": [
            ["organized kitchen counter jars shelves"],
            ["kitchen pantry glass storage jars"],
            ["kitchen utensils shelf rack organized"],
            ["kitchen spice jars organized shelf"],
            ["clean modern kitchen countertop home"],
        ],
        "comparison_pair": ("Crowded countertop clutter", "Daily tools only + vertical storage"),
    },
    "avoid_impulse_checkout_mistakes": {
        "primary_subject": "online shopping smartphone box",
        "diagram_type": "decision_flow",
        "scene_keywords": [
            ["online shopping smartphone screen hand"],
            ["cardboard delivery package parcel home"],
            ["opening delivery box parcel table"],
            ["laptop online shopping screen comparison"],
            ["smartphone shopping cart checkout home"],
        ],
        "comparison_pair": ("Rushing flash countdown banners", "Measuring space & checking returns"),
    },
    "reading_reviews_smartly": {
        "primary_subject": "reading reviews laptop smartphone",
        "diagram_type": "review_bars",
        "scene_keywords": [
            ["person reading smartphone reviews screen"],
            ["typing product reviews laptop screen"],
            ["checklist notebook pen research desk"],
            ["comparing product details smartphone screen"],
            ["notebook planner desk checklist"],
        ],
        "comparison_pair": ("Trusting one-line hype praise", "Reading detailed recurring flaws"),
    },
    "wait_48_hours_rule": {
        "primary_subject": "mindful shopping notebook budget",
        "diagram_type": "decision_flow",
        "scene_keywords": [
            ["notebook coffee desk planning"],
            ["smartphone shopping screen home hand"],
            ["morning coffee notebook journal desk"],
            ["writing budget list notebook pen"],
            ["minimalist planner notebook table"],
        ],
        "comparison_pair": ("Late-night impulse checkout", "48-hour wishlist pause"),
    },
    "cost_per_use_thinking": {
        "primary_subject": "budget savings notebook coins",
        "diagram_type": "comparison_bars",
        "scene_keywords": [
            ["budget planning notebook calculator desk"],
            ["savings coins jar glass money"],
            ["accounting notebook pen financial budget"],
            ["piggy bank coins savings table"],
            ["finance budget calculator notebook"],
        ],
        "comparison_pair": ("Cheapest fragile one-time buy", "Dependable tool used daily"),
    },
    "usb_c_cables_not_all_same": {
        "primary_subject": "usb c cable connector",
        "diagram_type": "usbc_lanes",
        "scene_keywords": [
            ["usb c cable connector closeup"],
            ["plugging usb c cable port closeup"],
            ["usb cable charging smartphone laptop"],
            ["coiled usb charging cables closeup"],
            ["usb c charger adapter cable"],
        ],
        "comparison_pair": ("Assuming every plug performs alike", "Matching cable rating & labeling"),
    },
    "wifi_router_placement_fact": {
        "primary_subject": "wifi router wireless antenna",
        "diagram_type": "wifi_waves",
        "scene_keywords": [
            ["wifi router wireless home table"],
            ["wireless wifi router shelf indoor"],
            ["wifi router ethernet cables closeup"],
            ["laptop wifi signal living room"],
            ["modern wireless router antennas"],
        ],
        "comparison_pair": ("Hidden inside a closed cabinet", "Elevated, central & open airflow"),
    },
    "three_step_product_selection": {
        "primary_subject": "checklist notebook comparison laptop",
        "diagram_type": "decision_flow",
        "scene_keywords": [
            ["checklist notebook pen workspace desk"],
            ["writing checklist notes pen paper"],
            ["comparing options laptop notebook table"],
            ["organized notebook electronics checklist"],
        ],
        "comparison_pair": ("Endless browsing without a plan", "3-step need, must-have & support check"),
    },
    "warranty_terms_selection_guide": {
        "primary_subject": "electronics warranty receipt repair",
        "diagram_type": "checklist_grid",
        "scene_keywords": [
            ["warranty document receipt smartphone desk"],
            ["electronics technician repair workbench"],
            ["kitchen home appliance warranty kitchen"],
            ["smartphone receipt invoice camera scan"],
            ["printed invoice paper pen desk"],
        ],
        "comparison_pair": ("Throwing away bills & skipping terms", "Checking service type & digital invoice"),
    },
    "bilingual_ip_rating_explained": {
        "primary_subject": "waterproof smartphone water droplets",
        "diagram_type": "ip_matrix",
        "scene_keywords": [
            ["smartphone water droplets screen closeup"],
            ["water splash waterproof phone closeup"],
            ["rain water droplets smartphone outdoor"],
            ["drying wet smartphone clean cloth"],
        ],
        "comparison_pair": ("Assuming splash = underwater safe", "Checking both dust & water digits"),
    },
    "bilingual_fast_charging_myth": {
        "primary_subject": "fast charging smartphone adapter",
        "diagram_type": "battery_curve",
        "scene_keywords": [
            ["fast charging smartphone usb cable"],
            ["wall power adapter usb charger plug"],
            ["smartphone charging cable hands closeup"],
            ["smartphone charging nightstand table"],
        ],
        "comparison_pair": ("Charging buried under a pillow", "Certified adapter & open airflow"),
    },
}

CAROUSEL_CONTENT_LAYOUTS: tuple[str, ...] = (
    "magazine_bottom_editorial",
    "magazine_upper_editorial",
    "magazine_side_accent",
)

_WEAK_ENDING_WORDS = {
    "a", "an", "the", "and", "or", "but", "for", "to", "of", "in", "on", "at",
    "by", "with", "from", "without", "before", "after", "into", "is", "are", "your",
}


def rewrite_magazine_headline(text: str, *, max_words: int = 8) -> str:
    """Condense long headlines cleanly without truncating words or ending mid-phrase."""
    cleaned = re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()
    if not cleaned:
        return ""
    words = cleaned.split()
    if len(words) <= max_words:
        return cleaned

    candidate = cleaned
    for pat in (
        r"^(?:how\s+to\s+)",
        r"^(?:simple\s+ways\s+to\s+)",
        r"^(?:easy\s+ways\s+to\s+)",
        r"^(?:simple\s+daily\s+habits\s+(?:that|to)\s+)",
        r"^(?:what\s+to\s+check\s+before\s+)",
        r"^(?:why\s+you\s+should\s+)",
    ):
        updated = re.sub(pat, "", candidate, flags=re.IGNORECASE).strip()
        if updated and updated != candidate:
            candidate = updated[0].upper() + updated[1:] if len(updated) > 1 else updated.upper()
            if len(candidate.split()) <= max_words:
                return candidate

    no_paren = re.sub(r"\s*\([^)]*\)\s*", " ", candidate).strip()
    no_paren = re.sub(r"\s+", " ", no_paren)
    if 3 <= len(no_paren.split()) <= max_words:
        return no_paren
    candidate = no_paren or candidate

    fillers = {"that", "really", "actually", "very", "just", "always", "worth", "checking", "today"}
    c_words = candidate.split()
    if len(c_words) > max_words:
        filtered = [w for w in c_words if w.lower().strip(",.;:!?") not in fillers]
        if 3 <= len(filtered) <= max_words:
            return " ".join(filtered)

    for sep in (":", "—", "–", ","):
        if sep in candidate:
            head = candidate.split(sep, 1)[0].strip()
            if 3 <= len(head.split()) <= max_words:
                return head

    trimmed = c_words[:max_words]
    while len(trimmed) > 3 and trimmed[-1].lower().strip(",.;:!?") in _WEAK_ENDING_WORDS:
        trimmed.pop()
    return " ".join(trimmed).rstrip(",.;:-—")


def fit_magazine_supporting_text(text: str, *, max_words: int = 18) -> str:
    """Keep supporting text complete and readable without awkward mid-word clipping."""
    cleaned = re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()
    if not cleaned:
        return ""
    words = cleaned.split()
    if len(words) <= max_words:
        return cleaned
    for sep in (". ", "! ", "? ", " — ", " – "):
        if sep in cleaned:
            first = cleaned.split(sep, 1)[0].strip()
            if 4 <= len(first.split()) <= max_words:
                return first if first.endswith((".", "!", "?")) else f"{first}."
    trimmed = words[:max_words]
    while len(trimmed) > 4 and trimmed[-1].lower().strip(",.;:!?") in _WEAK_ENDING_WORDS:
        trimmed.pop()
    out = " ".join(trimmed).rstrip(",.;:-—")
    return out if out.endswith((".", "!", "?")) else f"{out}."


def _shorten_magazine_text(text: str, *, max_words: int = 8) -> str:
    """Backwards-compatible wrapper that rewrites headlines or sentences cleanly without truncation."""
    if max_words <= 10:
        return rewrite_magazine_headline(text, max_words=max_words)
    return fit_magazine_supporting_text(text, max_words=max_words)


# ---------------------------------------------------------------------------
# Handcrafted Core 17 Topics (Preserved verbatim for compatibility)
# ---------------------------------------------------------------------------
_CORE_HANDCRAFTED_TOPICS: tuple[dict[str, Any], ...] = (
    {
        "topic_key": "phone_battery_care_basics",
        "category": "smartphone_tips",
        "title": "Simple Daily Habits to Protect Smartphone Battery Health",
        "title_ta": "ஸ்மார்ட்போன் பேட்டரி ஆயுளை பாதுகாக்கும் எளிய பழக்கங்கள்",
        "slides_en": [
            ("Keep Charge Moderate", "Avoid letting your battery sit at 0% or stay plugged in hot overnight."),
            ("Watch Heat First", "Heat wears out lithium-ion cells faster than normal charging cycles."),
            ("Lower Screen Drain", "Enable auto-brightness and trim unused background app refresh."),
            ("Use Certified Chargers", "Original or safety-certified adapters keep voltage steady."),
        ],
        "slides_ta": [
            ("சார்ஜ் அளவு கவனம்", "பேட்டரியை அடிக்கடி 0% வரை குறைப்பதையும் அதிக வெப்பத்தில் சார்ஜ் செய்வதையும் தவிர்க்கவும்."),
            ("வெப்பத்தை கட்டுப்படுத்துங்கள்", "அதிக சூடு பேட்டரியின் ஆயுளை வேகமாக குறைக்கும்."),
            ("பின்னணி ஆப்ஸை குறைக்கவும்", "தேவையில்லாத ஆப்ஸ்களின் பின்னணி இயக்கத்தை நிறுத்துங்கள்."),
            ("நம்பகமான சார்ஜர்", "சான்றளிக்கப்பட்ட சார்ஜர்களை மட்டுமே பயன்படுத்துங்கள்."),
        ],
        "hashtags": ["#SmartphoneTips", "#BatteryCare", "#TechTipsIndia", "#DailyTech", "#ISMAA"],
    },
    {
        "topic_key": "phone_storage_cleanup_guide",
        "category": "smartphone_tips",
        "title": "How to Free Up Phone Storage Without Deleting Memories",
        "title_ta": "புகைப்படங்களை அழிக்காமல் போன் ஸ்டோரேஜை காலி செய்வது எப்படி?",
        "slides_en": [
            ("Clear App Caches", "Messaging and video apps store temporary files that grow quietly."),
            ("Remove Duplicate Files", "Review forwarded videos and blurry screenshots once a week."),
            ("Check Offline Downloads", "Delete old podcasts, maps, and videos you already finished."),
            ("Back Up First", "Always confirm important photos are backed up before clearing local copies."),
        ],
        "slides_ta": [
            ("Cache கோப்புகளை நீக்குங்கள்", "வீடியோ மற்றும் மெசேஜ் ஆப்ஸ்களில் தேங்கும் தற்காலிக கோப்புகளை அகற்றவும்."),
            ("இரட்டை கோப்புகள்", "முன்னனுப்பப்பட்ட வீடியோக்கள் மற்றும் தேவையற்ற ஸ்கிரீன்ஷாட்களை சுத்தம் செய்யவும்."),
            ("ஆஃப்லைன் டவுன்லோட்கள்", "பார்த்து முடித்த வீடியோக்கள் மற்றும் பழைய கோப்புகளை நீக்கவும்."),
            ("பாதுகாப்பான பேக்கப்", "முக்கிய புகைப்படங்களை பேக்கப் செய்த பின்பே நீக்கவும்."),
        ],
        "hashtags": ["#PhoneTips", "#StorageTips", "#AndroidTips", "#MobileGuide", "#ISMAA"],
    },
    {
        "topic_key": "phone_privacy_permissions_check",
        "category": "smartphone_tips",
        "title": "3 Phone Privacy Settings Worth Checking Today",
        "title_ta": "இன்றே சரிபார்க்க வேண்டிய 3 போன் பாதுகாப்பு அமைப்புகள்",
        "slides_en": [
            ("Location Access", "Set weather and maps to 'While using the app' instead of always."),
            ("Mic & Camera Logs", "Check which apps requested microphone or camera permission recently."),
            ("Strong Screen Lock", "Turn on automatic lock and two-factor authentication for key accounts."),
        ],
        "slides_ta": [
            ("லொகேஷன் அனுமதி", "அனைத்து ஆப்ஸ்களுக்கும் எப்போதும் லொகேஷன் அனுமதி தர வேண்டியதில்லை."),
            ("மைக் மற்றும் கேமரா", "எந்த ஆப்ஸுக்கு மைக், கேமரா அனுமதி உள்ளது என்பதை சரிபார்க்கவும்."),
            ("பாதுகாப்பு பூட்டு", "வலுவான திரைப் பூட்டு மற்றும் Two-Factor Authentication பயன்படுத்தவும்."),
        ],
        "hashtags": ["#DigitalSafety", "#PrivacyTips", "#SmartphoneGuide", "#CyberAwareness", "#ISMAA"],
    },
    {
        "topic_key": "earbuds_buying_checklist",
        "category": "gadget_buying_guides",
        "title": "What to Check Before Buying Wireless Earbuds",
        "title_ta": "வயர்லெஸ் இயர்பட்ஸ் வாங்கும் முன் பார்க்க வேண்டியவை",
        "slides_en": [
            ("Comfort & Fit", "Check ear-tip sizes and weight if you wear earbuds for long calls."),
            ("Call Mic Quality", "Look for real mic samples rather than marketing claims alone."),
            ("Battery Case Practicality", "Compact cases charge easily and fit daily pockets comfortably."),
            ("Warranty & Service", "Confirm local service center support before ordering."),
        ],
        "slides_ta": [
            ("காதில் பொருத்தம்", "நீண்ட நேரம் பயன்படுத்த லேசான மற்றும் வசதியான வடிவத்தை தேர்ந்தெடுக்கவும்."),
            ("அழைப்பு தரம்", "விளம்பரங்களை மட்டும் நம்பாமல் அழைப்பு மைக் தரத்தை சரிபார்க்கவும்."),
            ("சார்ஜிங் கேஸ்", "எளிதாக எடுத்துச் செல்லக்கூடிய சிறிய சார்ஜிங் கேஸை தேடுங்கள்."),
            ("வாரண்டி ஆதரவு", "உள்ளூர் சர்வீஸ் சென்டர் வசதி உள்ளதா என்பதை உறுதிப்படுத்தவும்."),
        ],
        "hashtags": ["#GadgetGuide", "#AudioTips", "#BuyingGuide", "#SmartShopping", "#ISMAA"],
    },
    {
        "topic_key": "power_bank_selection_basics",
        "category": "gadget_buying_guides",
        "title": "How to Pick a Reliable Power Bank for Travel",
        "title_ta": "பயணத்திற்கு சரியான பவர் பேங்கை தேர்ந்தெடுப்பது எப்படி?",
        "slides_en": [
            ("Safety Certification", "Choose brands that follow recognized electrical safety standards."),
            ("Ports & Cables", "Check whether the ports match the devices you actually carry."),
            ("Real-World Weight", "Higher capacity units weigh more — match size to your daily bag."),
            ("Pass-Through Care", "Check manufacturer guidance before charging two ways at once."),
        ],
        "slides_ta": [
            ("பாதுகாப்பு சான்றிதழ்", "அங்கீகரிக்கப்பட்ட பாதுகாப்பு தரநிலைகளை பின்பற்றும் தயாரிப்புகளை தேடுங்கள்."),
            ("போர்ட் பொருத்தம்", "உங்கள் சாதனங்களுக்கு பொருந்தும் கேபிள் மற்றும் போர்ட் உள்ளதா பார்க்கவும்."),
            ("எடை மற்றும் அளவு", "தினசரி பயணத்திற்கு எளிதாக எடுத்துச் செல்லக்கூடிய அளவை தேர்வு செய்யவும்."),
            ("சரியான பயன்பாடு", "தயாரிப்பாளரின் சார்ஜிங் வழிகாட்டுதலை பின்பற்றுங்கள்."),
        ],
        "hashtags": ["#PowerBank", "#TravelGadgets", "#TechGuide", "#BuyingTips", "#ISMAA"],
    },
    {
        "topic_key": "mixer_grinder_care_tips",
        "category": "home_kitchen_tips",
        "title": "Kitchen Appliance Habits That Prevent Early Breakdowns",
        "title_ta": "சமையலறை உபகரணங்கள் நீண்ட நாள் உழைக்க எளிய வழிகள்",
        "slides_en": [
            ("Never Overfill Jars", "Leaving headroom helps blades spin smoothly without straining the motor."),
            ("Give Short Rests", "Pause briefly during heavy grinding so the unit stays cool."),
            ("Dry Rubber Gaskets", "Air-dry lids and seals thoroughly to prevent odor and buildup."),
            ("Keep Vents Clear", "Wipe exterior dust gently and keep airflow openings unobstructed."),
        ],
        "slides_ta": [
            ("அளவுக்கு அதிகம் நிரப்பாதீர்கள்", "ஜாரை முழுவதுமாக நிரப்பாமல் இடைவெளி விடுவது மோட்டாரை பாதுகாக்கும்."),
            ("சிறு இடைவெளி கொடுங்கள்", "அதிக நேரம் தொடர்ந்து இயக்காமல் இடையே ஓய்வு கொடுக்கவும்."),
            ("ஈரப்பதம் இல்லாமல் உலர்த்துங்கள்", "மூடி மற்றும் ரப்பர் சீல்களை நன்கு உலர்த்தி வைக்கவும்."),
            ("காற்று துளைகளை சுத்தம் செய்க", "வெளிப்புற தூசியை உலர்ந்த துணியால் துடைத்து பராமரிக்கவும்."),
        ],
        "hashtags": ["#KitchenTips", "#HomeCare", "#IndianKitchen", "#SmartLiving", "#ISMAA"],
    },
    {
        "topic_key": "small_kitchen_organization",
        "category": "home_kitchen_tips",
        "title": "Simple Ways to Organize a Small Kitchen Counter",
        "title_ta": "சிறிய சமையலறை மேடையை அழகாக ஒழுங்கமைக்கும் வழிகள்",
        "slides_en": [
            ("Daily Items Only", "Keep only tools you touch every day on the main countertop."),
            ("Vertical Storage", "Use wall hooks or tiered racks to keep work space open."),
            ("Clear Labeling", "Label dry-storage jars so groceries do not get bought twice."),
            ("Clean As You Go", "A quick nightly wipe keeps appliances hygienic and lasting longer."),
        ],
        "slides_ta": [
            ("தினசரி பொருட்கள் மட்டும்", "தினமும் பயன்படுத்தும் பொருட்களை மட்டுமே மேடையில் வைக்கவும்."),
            ("செங்குத்து இடம் பயன்பாடு", "சுவர் ரேக் அல்லது அடுக்குகளை பயன்படுத்தி இடத்தை சேமிக்கவும்."),
            ("தெளிவான லேபிள்", "ஜார்களில் பெயர் எழுதி வைத்தால் தேவையற்ற கொள்முதல் குறையும்."),
            ("தினசரி சுத்தம்", "இரவில் மேடையை துடைத்து வைப்பது சுகாதாரத்தை பாதுகாக்கும்."),
        ],
        "hashtags": ["#HomeTips", "#KitchenOrganization", "#HomeIndia", "#SimpleLiving", "#ISMAA"],
    },
    {
        "topic_key": "avoid_impulse_checkout_mistakes",
        "category": "shopping_mistakes",
        "title": "4 Online Shopping Mistakes Most Buyers Regret",
        "title_ta": "ஆன்லைன் ஷாப்பிங்கில் பலர் செய்யும் 4 முக்கிய தவறுகள்",
        "slides_en": [
            ("Skipping Dimensions", "Always measure the actual space at home before ordering."),
            ("Ignoring Return Policy", "Check return windows and replacement rules before checkout."),
            ("Rushing Flash Countdowns", "Urgency banners should never replace careful comparison."),
            ("Not Checking Box Contents", "Verify whether cables, adapters, or mounts are included."),
        ],
        "slides_ta": [
            ("அளவை பார்க்காமல் வாங்குவது", "வாங்கும் முன் உங்கள் வீட்டில் உள்ள இடத்தை அளந்து பார்க்கவும்."),
            ("Return விதியை தவிர்ப்பது", "திருப்பி அனுப்பும் மற்றும் மாற்றும் விதிகளை கட்டாயம் படியுங்கள்."),
            ("அவசர முடிவு", "கவுண்ட்டவுன் பார்த்து அவசரமாக வாங்காமல் நிதானமாக ஒப்பிடுங்கள்."),
            ("பெட்டியில் உள்ளவை", "கேபிள் மற்றும் உபகரணங்கள் இணைக்கப்பட்டுள்ளதா என்பதை சரிபார்க்கவும்."),
        ],
        "hashtags": ["#ShoppingMistakes", "#OnlineShopping", "#SmartBuyer", "#ConsumerTips", "#ISMAA"],
    },
    {
        "topic_key": "reading_reviews_smartly",
        "category": "shopping_mistakes",
        "title": "How to Read Product Reviews Without Getting Misled",
        "title_ta": "தயாரிப்பு விமர்சனங்களை புத்திசாலித்தனமாக படிப்பது எப்படி?",
        "slides_en": [
            ("Look Beyond Short Praise", "Detailed feedback about long-term use teaches more than one-line notes."),
            ("Check Common Complaints", "When several buyers note the same flaw, take it seriously."),
            ("Match Your Use Case", "A complaint that bothers someone else may not affect your daily need."),
            ("Check Review Dates", "Recent feedback reflects current manufacturing batches better."),
        ],
        "slides_ta": [
            ("விவரமான கருத்துக்கள்", "ஒரு வரி பாராட்டுகளை விட விரிவான பயன்பாட்டு கருத்துக்களை படியுங்கள்."),
            ("மீண்டும் வரும் குறைகள்", "பலர் ஒரே குறையை சுட்டிக்காட்டினால் அதை கவனமாக பார்க்கவும்."),
            ("உங்கள் தேவைக்கு பொருத்தம்", "மற்றவரின் தேவை உங்கள் பயன்பாட்டிலிருந்து மாறுபடலாம்."),
            ("புதிய விமர்சனங்கள்", "சமீபத்திய கருத்துக்களை கவனிப்பது சிறந்தது."),
        ],
        "hashtags": ["#SmartShopping", "#ReviewTips", "#BuyerAwareness", "#ShopSmart", "#ISMAA"],
    },
    {
        "topic_key": "wait_48_hours_rule",
        "category": "money_saving_tips",
        "title": "The Simple 48-Hour Rule to Stop Wasting Money Online",
        "title_ta": "ஆன்லைன் செலவை குறைக்கும் எளிய 48 மணி நேர விதி",
        "slides_en": [
            ("Save to Wishlist First", "Add non-urgent wants to a list instead of buying right away."),
            ("Wait Two Days", "Give excitement time to settle so you decide clearly."),
            ("Ask One Question", "Will you still use this item three months from now?"),
            ("Check What You Own", "Make sure you do not already have something that does the same job."),
        ],
        "slides_ta": [
            ("முதலில் Wishlist-இல் சேர்க்கவும்", "அவசரமில்லாத பொருட்களை உடனே வாங்காமல் பட்டியலில் சேர்க்கவும்."),
            ("2 நாட்கள் காத்திருங்கள்", "ஆர்வம் குறைந்த பின் தெளிவாக முடிவு எடுங்கள்."),
            ("ஒரு கேள்வி கேளுங்கள்", "மூன்று மாதங்கள் கழித்தும் இதை பயன்படுத்துவீர்களா?"),
            ("இருக்கும் பொருளை பாருங்கள்", "அதே வேலையை செய்யும் பொருள் ஏற்கனவே உள்ளதா என்பதை சரிபார்க்கவும்."),
        ],
        "hashtags": ["#MoneySavingTips", "#BudgetSmart", "#PersonalFinance", "#SmartHabits", "#ISMAA"],
    },
    {
        "topic_key": "cost_per_use_thinking",
        "category": "money_saving_tips",
        "title": "Think in Cost-Per-Use Instead of Tag Price Alone",
        "title_ta": "விலையை மட்டும் அல்ல, பயன்பாட்டு மதிப்பை கணக்கிடுங்கள்",
        "slides_en": [
            ("Frequency Matters", "An everyday tool gives far more value than a rarely used gadget."),
            ("Maintenance Counts", "Factor in spare parts, refills, and cleaning effort."),
            ("Durability Saves Twice", "Replacing a fragile item repeatedly adds hidden long-term cost."),
            ("Buy For Real Needs", "Simple, dependable basics beat trendy extras every time."),
        ],
        "slides_ta": [
            ("பயன்பாட்டு எண்ணிக்கை", "தினமும் பயன்படுத்தும் பொருட்களே அதிக மதிப்பைத் தரும்."),
            ("பராமரிப்பு செலவு", "உதிரி பாகங்கள் மற்றும் பராமரிப்பு எளிமையை கவனியுங்கள்."),
            ("நீடித்த உழைப்பு", "விரைவில் பழுதாகும் பொருளை மீண்டும் வாங்குவது கூடுதல் செலவாகும்."),
            ("உண்மையான தேவை", "நம்பகமான அடிப்படை பொருட்களுக்கே முன்னுரிமை கொடுங்கள்."),
        ],
        "hashtags": ["#SaveMoney", "#SmartSpending", "#ValueFirst", "#FinanceTips", "#ISMAA"],
    },
    {
        "topic_key": "usb_c_cables_not_all_same",
        "category": "tech_facts",
        "title": "Tech Fact: Why Not All USB-C Cables Perform the Same",
        "title_ta": "தொழில்நுட்ப தகவல்: எல்லா USB-C கேபிள்களும் ஒரே மாதிரி இல்லை!",
        "slides_en": [
            ("Same Plug, Different Wiring", "USB-C is only the connector shape — inside, wires vary widely."),
            ("Charging vs Data", "Some cables are built mainly for charging and transfer data slowly."),
            ("Heat Means Caution", "If a cable gets unusually warm, stop using it and inspect the pins."),
            ("Label Your Cables", "A small tape label saves guesswork across phones, laptops, and audio gear."),
        ],
        "slides_ta": [
            ("ஒரே வடிவம், வேறு தரம்", "USB-C என்பது வடிவம் மட்டுமே — உள்ளே இருக்கும் கம்பி தரம் மாறுபடும்."),
            ("சார்ஜிங் மற்றும் டேட்டா", "சில கேபிள்கள் சார்ஜிங்கிற்கு மட்டுமே ஏற்றதாக இருக்கும்."),
            ("அதிக சூடு எச்சரிக்கை", "கேபிள் அதிகம் சூடானால் பயன்படுத்துவதை நிறுத்தவும்."),
            ("கேபிளை லேபிள் செய்க", "சிறு லேபிள் ஒட்டி வைத்தால் குழப்பம் குறையும்."),
        ],
        "hashtags": ["#TechFacts", "#USBC", "#UsefulTech", "#GadgetFacts", "#ISMAA"],
    },
    {
        "topic_key": "wifi_router_placement_fact",
        "category": "tech_facts",
        "title": "Tech Fact: Why Router Placement Changes Wi-Fi Reliability",
        "title_ta": "தொழில்நுட்ப தகவல்: Wi-Fi ரவுட்டரை எங்கு வைப்பது சிறந்தது?",
        "slides_en": [
            ("Keep It Elevated", "Placing a router higher helps signals travel over furniture."),
            ("Avoid Thick Obstacles", "Concrete walls and large metal appliances weaken wireless signals."),
            ("Aim For Center", "Corners send half your coverage outside your home."),
            ("Keep Airflow Open", "Never lock a router inside a closed wooden cabinet."),
        ],
        "slides_ta": [
            ("உயரமான இடம்", "ரவுட்டரை சற்று உயரத்தில் வைத்தால் சிக்னல் சிறப்பாக பரவும்."),
            ("தடைகளை தவிர்க்கவும்", "தடிமனான சுவர்கள் மற்றும் உலோக பொருட்கள் சிக்னலை குறைக்கும்."),
            ("வீட்டின் மையம்", "ஓரத்தில் வைப்பதை விட மையத்தில் வைப்பது சிறந்தது."),
            ("காற்றோட்டம் முக்கியம்", "மூடிய அலமாரிக்குள் ரவுட்டரை வைக்க வேண்டாம்."),
        ],
        "hashtags": ["#TechFact", "#WiFiTips", "#HomeTech", "#InternetTips", "#ISMAA"],
    },
    {
        "topic_key": "three_step_product_selection",
        "category": "product_selection_guides",
        "title": "3-Step Framework to Choose the Right Product First Time",
        "title_ta": "முதல் முறையிலேயே சரியான பொருளை தேர்ந்தெடுக்கும் 3 படி வழிமுறை",
        "slides_en": [
            ("Step 1: Define Your Problem", "Write down the exact task you need solved before browsing."),
            ("Step 2: List Must-Haves", "Separate essential needs from nice-to-have bonus features."),
            ("Step 3: Verify Support", "Confirm warranty terms, spares availability, and care instructions."),
        ],
        "slides_ta": [
            ("படி 1: தேவையை எழுதுங்கள்", "தேடும் முன் எந்த பிரச்சனையை தீர்க்க வேண்டும் என்பதை முடிவு செய்யுங்கள்."),
            ("படி 2: முக்கிய அம்சங்கள்", "அவசியமான அம்சங்களை மட்டும் தனியாக பட்டியலிடுங்கள்."),
            ("படி 3: ஆதரவை சரிபார்க்கவும்", "வாரண்டி, உதிரி பாகம் மற்றும் பராமரிப்பு விவரங்களை பாருங்கள்."),
        ],
        "hashtags": ["#ProductGuide", "#HowToChoose", "#SmartShopping", "#Checklist", "#ISMAA"],
    },
    {
        "topic_key": "warranty_terms_selection_guide",
        "category": "product_selection_guides",
        "title": "5 Warranty Details to Verify Before You Buy Electronics",
        "title_ta": "எலக்ட்ரானிக்ஸ் வாங்கும் முன் சரிபார்க்க வேண்டிய 5 வாரண்டி விவரங்கள்",
        "slides_en": [
            ("Who Provides Service", "Check whether support is handled by the brand or a third party."),
            ("Carry-In vs On-Site", "Large appliances benefit greatly from doorstep service coverage."),
            ("What Is Excluded", "Physical damage and moisture are usually outside standard cover."),
            ("Keep Invoice Safe", "Save a digital copy of the bill the day you receive the item."),
        ],
        "slides_ta": [
            ("சர்வீஸ் வழங்குவோர் யார்?", "நிறுவனம் நேரடியாக சேவை வழங்குகிறதா என்பதை பாருங்கள்."),
            ("வீட்டில் சேவையா?", "பெரிய சாதனங்களுக்கு வீட்டில் சேவை வசதி இருப்பது நல்லது."),
            ("விதிவிலக்குகள்", "உடல் சேதம் மற்றும் தண்ணீர் சேதம் வாரண்டியில் அடங்காது."),
            ("பில்லை பாதுகாக்கவும்", "பொருள் வந்த நாளே பில்லின் டிஜிட்டல் நகலை சேமிக்கவும்."),
        ],
        "hashtags": ["#WarrantyTips", "#BuyingChecklist", "#ElectronicsGuide", "#ConsumerRights", "#ISMAA"],
    },
    {
        "topic_key": "bilingual_ip_rating_explained",
        "category": "tamil_english_education",
        "title": "IP Rating Explained Simply (Tamil + English)",
        "title_ta": "IP Rating என்றால் என்ன? எளிய விளக்கம்",
        "slides_en": [
            ("Two Digits, Two Meanings", "First digit stands for dust resistance; second digit stands for water resistance."),
            ("Splash vs Submersion", "Splash resistance is not the same as full underwater protection."),
            ("Read Care Labels", "Never assume everyday devices resist steam, salt water, or hot showers."),
        ],
        "slides_ta": [
            ("இரண்டு எண்களின் அர்த்தம்", "முதல் எண் தூசி பாதுகாப்பு; இரண்டாம் எண் நீர் பாதுகாப்பு."),
            ("தெறித்தல் vs மூழ்குதல்", "தண்ணீர் தெறிப்பதற்கு பாதுகாப்பு என்பது நீரில் மூழ்க வைக்கலாம் என்ற அர்த்தம் இல்லை."),
            ("கவனமாக பயன்படுத்துங்கள்", "நீராவி மற்றும் உப்பு நீரிலிருந்து சாதனங்களை பாதுகாக்கவும்."),
        ],
        "hashtags": ["#TamilTech", "#TechExplained", "#LearnTech", "#BilingualTips", "#ISMAA"],
    },
    {
        "topic_key": "bilingual_fast_charging_myth",
        "category": "tamil_english_education",
        "title": "Common Charging Myths Cleared (Tamil + English)",
        "title_ta": "சார்ஜிங் குறித்த பொதுவான சந்தேகங்கள் — உண்மை என்ன?",
        "slides_en": [
            ("Heat Is The Real Enemy", "Safe charging relies on thermal control and certified adapters."),
            ("Avoid Unbranded Cables", "Damaged or poorly insulated cables create unnecessary safety risk."),
            ("Keep Ventilation Open", "Do not charge your phone buried under a pillow or blanket."),
        ],
        "slides_ta": [
            ("அதிக சூடே முக்கிய எதிரி", "பாதுகாப்பான சார்ஜிங்கிற்கு வெப்ப கட்டுப்பாடும் சான்றளிக்கப்பட்ட சார்ஜரும் அவசியம்."),
            ("தரமற்ற கேபிள் தவிர்க்கவும்", "சேதமடைந்த கேபிள்கள் பாதுகாப்பு அபாயத்தை ஏற்படுத்தும்."),
            ("காற்றோட்டமாக சார்ஜ் செய்க", "தலையணை அல்லது போர்வைக்கு அடியில் போனை சார்ஜ் செய்ய வேண்டாம்."),
        ],
        "hashtags": ["#TamilTips", "#SmartphoneEducation", "#TechMythBusting", "#SafeTech", "#ISMAA"],
    },
)


# ---------------------------------------------------------------------------
# Expanded V3 Educational Subject Bank (20+ concrete subjects per 18 categories = 360+ new topics)
# ---------------------------------------------------------------------------
# Tuple format per subject:
# (slug, title_en, title_ta, visual_subject, tip_en_1, tip_en_2, tip_en_3, tip_en_4, tip_ta_1, tip_ta_2, tip_ta_3, tip_ta_4)
_CATEGORY_EXPANDED_SPECS: dict[str, list[tuple[str, str, str, str, str, str, str, str, str, str, str, str]]] = {
    "smartphone_tips": [
        ("screen_brightness_eye_care", "Smart Screen Brightness Habits for All-Day Comfort", "கண்களுக்கு பாதுகாப்பான திரை வெளிச்சப் பழக்கங்கள்", "smartphone display eyes outdoor", "Use auto-brightness outdoors", "Warm night tint before sleep", "Lower idle timeout to 30 seconds", "Keep matte glass clean", "வெளியில் auto-brightness பயன்படுத்தவும்", "இரவில் warm mode இயக்கவும்", "திரை நேரம் 30 விநாடியாக வைக்கவும்", "திரை கண்ணாடியை சுத்தமாக வைக்கவும்"),
        ("charging_port_lint_care", "How to Keep Phone Charging Ports Dust-Free", "போன் சார்ஜிங் போர்ட்டை தூசி இல்லாமல் பராமரிக்கும் வழி", "smartphone usb port cable closeup", "Inspect lint gently with flashlight", "Avoid metallic pins inside port", "Use dry soft brush once monthly", "Store phone upright in clean pockets", "டார்ச் வெளிச்சத்தில் தூசியை பார்க்கவும்", "உலோக ஊசி போர்ட்டில் இட வேண்டாம்", "மாதம் ஒருமுறை மென்மையான பிரஷ் பயன்படுத்தவும்", "சுத்தமான பாக்கெட்டில் போனை வைக்கவும்"),
        ("app_notification_focus_trim", "Stop Notification Noise Without Missing Important Alerts", "முக்கிய அழைப்புகளை இழக்காமல் நோட்டிபிகேஷன் சத்தத்தை குறைக்க", "smartphone notifications lockscreen hand", "Mute promotional shopping alerts", "Group chat threads during work", "Keep priority alerts for calls only", "Turn off lockscreen previews", "விளம்பர நோட்டிபிகேஷன்களை அமைதிப்படுத்தவும்", "வேலை நேரத்தில் குழு சேட்களை மியூட் செய்யவும்", "முக்கிய அழைப்புகளுக்கு மட்டும் அனுமதி தரவும்", "Lockscreen முன்னோட்டத்தை நிறுத்தவும்"),
        ("oled_burn_in_prevention", "Simple Habits That Protect Smartphone Display Clarity", "ஸ்மார்ட்போன் திரையின் தெளிவை நீண்ட நாள் காக்க எளிய வழிகள்", "oled smartphone display colorful hand", "Avoid static navigation hours long", "Rotate wallpapers every few weeks", "Reduce peak brightness indoors", "Use auto screen sleep quickly", "ஒரே படம் நீண்ட நேரம் நிற்க விடாதீர்கள்", "சில வாரங்களுக்கு ஒருமுறை வால்பேப்பரை மாற்றவும்", "வீட்டிற்குள் அதிக வெளிச்சத்தை குறைக்கவும்", "Auto screen-off நேரத்தை குறைக்கவும்"),
        ("mobile_hotspot_battery_control", "Use Mobile Hotspot Efficiently While Traveling", "பயணத்தில் மொபைல் ஹாட்ஸ்பாட்டை பேட்டரி சேமிப்புடன் பயன்படுத்துவது எப்படி", "smartphone laptop wifi travel desk", "Set automatic idle turn-off timer", "Use strong WPA3 hotspot password", "Keep phone uncovered for cooling", "Switch off hotspot right after tasks", "பயன்படுத்தாத போது தானாக அணைய டைமர் வைக்கவும்", "வலுவான ஹாட்ஸ்பாட் கடவுச்சொல் அமைக்கவும்", "போனை சூடாகாமல் காற்றோட்டமாக வைக்கவும்", "வேலை முடிந்ததும் உடனே ஹாட்ஸ்பாட்டை நிறுத்தவும்"),
        ("emergency_sos_medical_id", "Set Up Phone Emergency Info in Under 2 Minutes", "2 நிமிடத்தில் போனில் அவசர உதவித் தகவலை அமைப்பது எப்படி", "smartphone emergency screen hand", "Add two trusted family contacts", "Keep basic blood group details", "Test lockscreen emergency shortcut", "Confirm SOS gesture does not trigger accidentally", "இரண்டு நம்பகமான குடும்ப எண்களை சேர்க்கவும்", "அடிப்படை மருத்துவ தகவலை பதிவிடவும்", "Lockscreen அவசர பட்டனை சரிபார்க்கவும்", "தற்செயலாக அழுத்தப்படாமல் அமைப்பை சோதிக்கவும்"),
        ("bluetooth_auto_connect_hygiene", "Clean Up Old Bluetooth Pairings on Your Phone", "பழைய ப்ளூடூத் இணைப்புகளை சுத்தம் செய்வதால் கிடைக்கும் நன்மை", "smartphone bluetooth headphones desk", "Unpair old speakers and rentals", "Disable Bluetooth scanning indoors", "Rename devices for quick pickup", "Verify firmware updates quarterly", "பயன்படுத்தாத பழைய சாதனங்களை unpair செய்யவும்", "தேவையற்ற பின்னணி ஸ்கேனை நிறுத்தவும்", "சாதனங்களுக்கு தெளிவான பெயரிடவும்", "சாதன மென்பொருள் அப்டேட்களை சரிபார்க்கவும்"),
        ("microfiber_screen_hygiene", "Safe Way to Clean Your Phone Screen and Case", "போன் திரையையும் கவரையும் பாதுகாப்பாக சுத்தம் செய்யும் முறை", "cleaning smartphone screen microfiber cloth", "Wipe gently with microfiber cloth", "Avoid spraying alcohol directly into speaker", "Remove tight cases weekly to clear grit", "Keep charging port dry after wiping", "மைக்ரோஃபைபர் துணியால் மென்மையாக துடைக்கவும்", "ஸ்பீக்கரில் நேரடியாக திரவம் தெளிக்க வேண்டாம்", "வாரம் ஒருமுறை கவரை கழற்றி தூசி துடைக்கவும்", "துடைத்த பின் சார்ஜிங் போர்ட்டை உலர வைக்கவும்"),
        ("offline_maps_commute_prep", "Download Offline Maps Before Long Highway Trips", "நீண்ட பயணத்திற்கு முன் ஆஃப்லைன் மேப் பதிவிறக்கம் செய்யும் வழி", "smartphone navigation car mount travel", "Download city corridor while on Wi-Fi", "Update offline map region monthly", "Verify saved fuel and rest stops", "Enable battery saver when navigating", "Wi-Fi உள்ளபோது பயண வழியை பதிவிறக்கவும்", "மாதம் ஒருமுறை ஆஃப்லைன் மேப்பை புதுப்பிக்கவும்", "முக்கிய நிறுத்தங்களை முன்பே சேமிக்கவும்", "நெடுஞ்சாலை பயணத்தில் battery saver பயன்படுத்தவும்"),
        ("dual_sim_work_life_balance", "Separate Work and Personal Calls with Dual SIM Labels", "இரட்டை சிம் மூலம் வேலை மற்றும் தனிப்பட்ட அழைப்புகளை பிரிக்கும் வழி", "dual smartphone office desk coffee", "Assign clear SIM name labels", "Choose distinct ringtones per line", "Disable mobile data switching if unwanted", "Turn off work SIM after evening hours", "சிம் கார்டுகளுக்கு தெளிவான பெயர் வைக்கவும்", "இரண்டு சிம்களுக்கும் வேறு ரிங்டோன் அமைக்கவும்", "தேவையற்ற டேட்டா மாற்றத்தை நிறுத்தவும்", "மாலைக்குப் பின் வேலை சிம்மை அமைதிப்படுத்தவும்"),
        ("phone_thermal_throttling_care", "Stop Your Phone From Overheating in Warm Weather", "வெயில் காலத்தில் போன் சூடாவதை குறைக்கும் நடைமுறை வழிகள்", "smartphone sun outdoor hand", "Keep phone out of car dashboards", "Remove thick rubber case during heavy charging", "Avoid high-graphics games under direct sun", "Close camera recording when idle", "காரின் வெயில் படும் இடத்தில் போனை வைக்க வேண்டாம்", "சார்ஜ் செய்யும்போது தடிமனான கவரை கழற்றவும்", "வெயிலில் அதிக கேமிங் செய்வதை தவிர்க்கவும்", "பயன்படுத்தாத போது கேமரா ரெக்கார்டிங்கை நிறுத்தவும்"),
        ("voice_typing_bilingual_notes", "Dictate Quick Notes Faster Without Small-Key Typos", "சிறிய கீபோர்டில் தட்டச்சு தவறு இல்லாமல் குரல் மூலம் குறிப்பெடுக்க", "microphone smartphone workspace desk", "Speak clearly in quiet corner", "Use punctuation words for clean sentences", "Keep Tamil and English keyboards separated", "Review names before sending messages", "அமைதியான இடத்தில் தெளிவாக பேசி பதிவு செய்யவும்", "வாக்கிய முடிவில் நிறுத்தற்குறி பயன்படுத்தவும்", "தமிழ் மற்றும் ஆங்கில கீபோர்டை பிரித்து வைக்கவும்", "அனுப்பும் முன் பெயர்களை சரிபார்க்கவும்"),
        ("cloud_sync_wifi_only", "Stop Cloud Backups From Draining Mobile Data", "மொபைல் டேட்டா வீணாகாமல் கிளவுட் பேக்கப்பை அமைப்பது எப்படி", "smartphone laptop wifi cloud desk", "Restrict photo backup to Wi-Fi only", "Exclude messy meme folders from sync", "Schedule backups overnight on home router", "Check available storage quota monthly", "புகைப்பட பேக்கப்பை Wi-Fi-க்கு மட்டும் கட்டுப்படுத்தவும்", "தேவையற்ற மீம்ஸ் ஃபோல்டர்களை sync செய்ய வேண்டாம்", "வீட்டு Wi-Fi-இல் இரவில் பேக்கப் நடக்கட்டும்", "மாதம் ஒருமுறை கிளவுட் இடத்தை சரிபார்க்கவும்"),
        ("screen_protector_alignment_care", "Why Edge Cracks Happen on Glass Screen Protectors", "ஸ்கிரீன் புரொடெக்டர் ஓரங்களில் விரைவில் விரிசல் வருவது ஏன்?", "smartphone glass screen table closeup", "Keep keys separate from phone pocket", "Choose case with slight front lip", "Replace chipped edge protectors early", "Clean bezel dust before installing glass", "சாவியுடன் ஒரே பாக்கெட்டில் போனை வைக்க வேண்டாம்", "முன் விளிம்பு பாதுகாப்பு கொண்ட கவரை தேர்வு செய்யவும்", "ஓரம் உடைந்த கண்ணாடியை உடனே மாற்றவும்", "ஒட்டும் முன் விளிம்பு தூசியை நன்கு துடைக்கவும்"),
        ("phone_resale_reset_checklist", "7 Things to Do Before Selling or Gifting Your Old Phone", "பழைய போனை விற்கும் முன் அல்லது தரும் முன் செய்ய வேண்டிய 7 விஷயங்கள்", "smartphone hand packaging box", "Back up contacts and photos completely", "Sign out of cloud and banking accounts", "Remove microSD and physical SIM cards", "Factory reset and confirm welcome screen", "தொடர்புகள் மற்றும் புகைப்படங்களை முழுமையாக பேக்கப் செய்க", "கிளவுட் மற்றும் வங்கி கணக்குகளிலிருந்து வெளியேறவும்", "SIM மற்றும் மெமரி கார்டை வெளியே எடுக்கவும்", "Factory reset செய்து வரவேற்பு திரை வருவதை உறுதி செய்க"),
        ("speaker_grill_moisture_safety", "What to Do Right Away If Rain Splashes Your Phone", "மழைத்துளி போனில் பட்டால் உடனே செய்ய வேண்டிய பாதுகாப்பு நடவடிக்கைகள்", "water droplets smartphone rain outdoor", "Power off and wipe dry immediately", "Never blow hot air from hair dryer", "Keep charging cable unplugged until dry", "Stand phone vertically so water drains", "உடனே போனை அணைத்து உலர்ந்த துணியால் துடைக்கவும்", "ஹேர் டிரையர் மூலம் சூடான காற்று அடிக்க வேண்டாம்", "முழுமையாக உலரும் வரை சார்ஜ் செய்ய வேண்டாம்", "தண்ணீர் வடிய போனை செங்குத்தாக நிற்க வைக்கவும்"),
        ("app_update_stability_check", "Manage Phone App Updates Without Surprise Slowdowns", "திடீர் வேகக்குறைவு இல்லாமல் ஆப் அப்டேட்களை நிர்வகிக்கும் முறை", "smartphone apps screen indoor", "Update critical security patches promptly", "Read release notes for battery-heavy apps", "Pause auto-updates when traveling light", "Clear unused trial apps every month", "முக்கிய பாதுகாப்பு அப்டேட்களை உடனே செய்யவும்", "பெரிய அப்டேட்களுக்கு முன் விவரங்களை படிக்கவும்", "பயணத்தில் auto-update நிறுத்தி வைக்கவும்", "மாதம் ஒருமுறை தேவையற்ற ஆப்ஸ்களை நீக்கவும்"),
        ("gesture_navigation_efficiency", "Master 3 One-Hand Phone Shortcuts for Commuting", "பயணத்தில் ஒரு கையால் போனை எளிதாக பயன்படுத்த 3 குறுக்குவழிகள்", "hand holding smartphone subway commute", "Enable one-handed bottom swipe mode", "Use double-tap power for camera launch", "Move top four apps near thumb reach", "Use quick split-screen for notes", "One-handed பயன்முறையை செயல்படுத்தவும்", "பவர் பட்டன் இரு தட்டலில் கேமராவை திறக்கவும்", "அடிக்கடி பயன்படுத்தும் ஆப்ஸ்களை கீழ் வரிசையில் வைக்கவும்", "குறிப்பெடுக்க split-screen வசதியை பயன்படுத்தவும்"),
        ("nfc_contactless_safety_habit", "Everyday Habits for Safer Tap-to-Pay Phone Use", "மொபைல் Tap-to-Pay பாதுகாப்பாக பயன்படுத்த எளிய பழக்கங்கள்", "smartphone contactless payment terminal hand", "Require fingerprint unlock before every tap", "Disable NFC when not traveling or shopping", "Review SMS alert settings for every spend", "Hold back of phone flat without sliding", "ஒவ்வொரு பணப் பரிவர்த்தனைக்கும் கைரேகை சரிபார்ப்பு வைக்கவும்", "பயன்படுத்தாத நேரத்தில் NFC-ஐ அணைத்து வைக்கவும்", "செலவு SMS அறிவிப்புகளை இயக்கத்தில் வைக்கவும்", "போனை அசைக்காமல் ரீடரில் நேராக வைக்கவும்"),
        ("scheduled_dnd_sleep_routine", "Set Automatic Do Not Disturb for Better Sleep", "நல்ல தூக்கத்திற்கு தானியங்கி Do Not Disturb அமைப்பது எப்படி", "smartphone nightstand clock bedroom", "Schedule silent hours 10:30 PM to 6:30 AM", "Allow repeat callers from close family", "Enable grayscale tint near bedtime", "Place charger slightly away from pillow", "இரவு 10:30 முதல் காலை 6:30 வரை silent அமைக்கவும்", "நெருங்கிய குடும்ப எண்களுக்கு மட்டும் அனுமதி தரவும்", "தூங்கும் முன் grayscale திரையை இயக்கவும்", "தலையணை அருகே போனை சார்ஜ் செய்ய வேண்டாம்"),
    ],
    "gadget_buying_guides": [
        ("smartwatch_battery_expectations", "Check These Details Before Choosing a Smartwatch", "ஸ்மார்ட்வாட்ச் வாங்கும் முன் பார்க்க வேண்டிய முக்கிய விவரங்கள்", "smartwatch wrist screen closeup", "Measure case size against wrist", "Check strap replacement compatibility", "Verify real charging cable availability", "Match notifications vs daily battery needs", "மணிக்கட்டு அளவுக்கு ஏற்ப வாட்ச் அளவை பார்க்கவும்", "ஸ்ட்ராப் மாற்ற எளிதானதா என்பதை சரிபார்க்கவும்", "உதிரி சார்ஜிங் கேபிள் கிடைக்குமா பார்க்கவும்", "தினசரி பேட்டரி தேவைக்கு ஏற்ப தேர்வு செய்யவும்"),
        ("bluetooth_speaker_room_size", "Pick the Right Bluetooth Speaker Size for Your Space", "உங்கள் அறைக்கு ஏற்ற ப்ளூடூத் ஸ்பீக்கர் அளவை தேர்ந்தெடுப்பது எப்படி", "portable bluetooth speaker wood table", "Match speaker footprint to desk or picnic", "Prefer sturdy buttons over glossy touch panels", "Confirm USB-C charging port standard", "Look for clear vocal balance for podcasts", "மேசை அல்லது பயணத்திற்கு ஏற்ப அளவை தேர்வு செய்யவும்", "பளபளப்பான டச் விட உறுதியான பட்டன்கள் நல்லது", "USB-C சார்ஜிங் போர்ட் உள்ளதா உறுதி செய்க", "பாட்காஸ்ட் மற்றும் குரல் தெளிவை சரிபார்க்கவும்"),
        ("usb_hub_laptop_ports_guide", "Laptop USB-C Hub Buying Checklist for Daily Work", "லேப்டாப் USB-C ஹப் வாங்கும் முன் பார்க்க வேண்டிய 4 விஷயங்கள்", "usb c hub laptop desk cables", "List exact ports you plug daily", "Check HDMI display orientation support", "Prefer braided flexible host cable", "Avoid blocking adjacent laptop ports", "தினமும் பயன்படுத்தும் போர்ட்களை பட்டியலிடுங்கள்", "HDMI திரை இணைப்பு ஆதரவை சரிபார்க்கவும்", "வளைந்து கொடுக்கும் வலுவான கேபிள் நல்லது", "பக்கத்து போர்ட்டை மறைக்காத வடிவத்தை தேர்ந்தெடுக்கவும்"),
        ("ergonomic_mouse_wrist_comfort", "How to Pick a Comfortable Everyday Desk Mouse", "மணிக்கட்டு வலியின்றி தினசரி வேலைக்கு சரியான மவுஸ் தேர்ந்தெடுக்க", "computer mouse laptop wooden desk", "Measure hand span before ordering compact mice", "Check quiet switch clicks for shared rooms", "Keep spare receiver slot inside battery bay", "Use wrist-neutral height desk pad", "உங்கள் கை அளவுக்கு பொருந்தும் மவுஸை தேர்வு செய்யவும்", "அமைதியான கிளிக் சத்தம் உள்ளதை தேர்ந்தெடுக்கவும்", "ரிசீவர் வைக்க இடம் உள்ளதா என்பதை பார்க்கவும்", "சமமான மேசை விரிப்பு மீது பயன்படுத்தவும்"),
        ("laptop_stand_posture_guide", "Why Laptop Stand Height Matters More Than Style", "லேப்டாப் ஸ்டாண்ட் வாங்கும் போது உயர அமைப்பு ஏன் முக்கியம்?", "laptop stand desk keyboard ergonomic", "Ensure screen top aligns near eye level", "Pair elevated laptop with external keyboard", "Check rubber pads keep airflow clear", "Verify hinge stability before typing", "திரையின் மேல் பகுதி கண் மட்டத்தில் இருக்குமாறு பார்க்கவும்", "தனி கீபோர்டுடன் சேர்த்து பயன்படுத்துவது சிறந்தது", "காற்றோட்ட துளைகள் மறையாமல் இருக்க ரப்பர் பேட் பாருங்கள்", "டைப் செய்யும் போது அசையாத உறுதியை சரிபார்க்கவும்"),
        ("webcam_lighting_vs_camera", "Upgrade Video Call Clarity Before Replacing Your Webcam", "வெப்கேம் மாற்றும் முன் வீடியோ அழைப்பு தெளிவை உயர்த்தும் வழிகள்", "webcam laptop desk ring light", "Place warm soft light in front of face", "Elevate lens to natural eye height", "Clean tiny webcam glass gently", "Keep bright window behind monitor, not behind you", "முகத்திற்கு முன் மென்மையான வெளிச்சம் வைக்கவும்", "கேமராவை கண் மட்டத்திற்கு உயர்த்தவும்", "கேமரா லென்ஸை மென்மையாக சுத்தம் செய்க", "ஜன்னல் வெளிச்சம் உங்கள் பின்னால் இல்லாமல் பார்க்கவும்"),
        ("mechanical_vs_scissor_keyboard", "Choosing a Quiet Keyboard for Office and Home Desks", "வீடு மற்றும் அலுவலகத்திற்கு அமைதியான கீபோர்ட் தேர்வு வழிகாட்டி", "minimalist keyboard workspace desk coffee", "Decide between low-profile scissor and tactile switches", "Check multi-device switching shortcut keys", "Confirm adjustable tilt feet stability", "Test Tamil phonetic or INSCRIPT key clarity", "மென்மையான மற்றும் உறுதியான கீகளுக்கு இடையே தேர்வு செய்க", "பல சாதனங்களில் மாற்றும் குறுக்குவழிகளை பாருங்கள்", "கீபோர்ட் சாய்வு கால்களின் உறுதியை சரிபார்க்கவும்", "தினசரி தட்டச்சு வசதியை முன்னிலைப்படுத்தவும்"),
        ("reading_lamp_flicker_check", "What Makes a Desk Study Lamp Comfortable at Night", "இரவு படிப்புக்கு கண்களுக்கு இதமான மேசை விளக்கு தேர்ந்தெடுப்பது எப்படி", "desk lamp notebook study workspace", "Look for diffused anti-glare shade", "Choose neutral warm light over harsh blue", "Check weighted base stability near books", "Position arm slightly opposite writing hand", "கண்ணை கூசாத மென்மையான வெளிச்ச மூடி உள்ளதை தேடுங்கள்", "கடும் நீல ஒளியை விட இளஞ்சூடான ஒளி சிறந்தது", "அசையாத கனமான அடித்தளம் உள்ளதா பார்க்கவும்", "எழுதும் கைக்கு எதிர் திசையில் விளக்கை வைக்கவும்"),
        ("travel_adapter_socket_checklist", "Universal Travel Adapter Safety Check Before Trips", "பயணத்திற்கு முன் யுனிவர்சல் அடாப்டர் பாதுகாப்பு சரிபார்ப்பு", "travel power adapter luggage passport", "Check recessed safety shutters on pins", "Avoid loose adapters that wobble in wall sockets", "Confirm earth pin grounding where required", "Unplug overnight chargers in hotel rooms", "சாக்கெட் பாதுகாப்பு மூடிகள் உள்ளதா என்பதை சரிபார்க்கவும்", "சுவர் சாக்கெட்டில் ஆடும் தளர்வான அடாப்டரை தவிர்க்கவும்", "சரியான பின்கள் பொருந்துவதை உறுதி செய்க", "இரவில் தேவையற்ற சார்ஜர்களை அவிழ்த்து வைக்கவும்"),
        ("tablet_vs_ereader_study", "How to Pick Between a Tablet and an E-Reader for Reading", "படிப்பதற்கு டேப்லெட் அல்லது இ-ரீடர் — எது உங்கள் தேவைக்கு பொருந்தும்?", "tablet stylus notebook coffee desk", "Check front-lit matte glare outdoors", "Verify PDF note annotation needs", "Compare charging frequency for long trips", "Protect screen with rigid folio cover", "வெயிலில் கண் கூசாத மேட் திரை தேவையா என பார்க்கவும்", "PDF குறிப்பெடுக்கும் வசதி தேவையா சரிபார்க்கவும்", "நீண்ட பயணத்தில் சார்ஜ் தாங்கும் அளவை ஒப்பிடுங்கள்", "உறுதியான கவர் போட்டு திரையை பாதுகாக்கவும்"),
        ("tripod_head_stability_check", "Phone Tripod Features That Prevent Shaky Shots", "போன் டிரைபாட் வாங்கும் போது அசைவைத் தவிர்க்க பார்க்க வேண்டியவை", "smartphone tripod camera desk setup", "Check rubber feet grip on smooth tiles", "Ensure phone clamp clears side power buttons", "Prefer metal screw locks over thin plastic tabs", "Keep center column lowered in breezy outdoors", "வழுவழுப்பான தரையில் பிடிப்பு உள்ள ரப்பர் கால்களை பார்க்கவும்", "கிளாம்ப் போன் பட்டன்களை அழுத்தாமல் இருக்க வேண்டும்", "உறுதியான திருகு பூட்டு உள்ளதை தேர்ந்தெடுக்கவும்", "காற்று வீசும் இடத்தில் உயரத்தை சற்று குறைத்து வைக்கவும்"),
        ("hdmi_cable_length_guide", "Keep Home TV and Monitor Cables Neat Without Signal Drop", "டிவி மற்றும் மானிட்டர் கேபிள்களை குழப்பமின்றி தேர்வு செய்யும் வழி", "hdmi cable television monitor setup", "Measure actual distance behind furniture first", "Avoid sharp 90-degree bends behind wall mounts", "Label both ends before routing clips", "Keep power cords separate from thin display cables", "முதலில் டிவி பின்புற தூரத்தை சரியாக அளக்கவும்", "கேபிளை கூர்மையாக வளைத்து வைக்க வேண்டாம்", "இரு முனைகளிலும் லேபிள் ஒட்டி வையுங்கள்", "மின் கேபிளுடன் சேர்த்து கட்டாமல் பிரித்து வைக்கவும்"),
        ("external_ssd_backup_care", "Simple Buying Checks for a Portable Backup Drive", "பேக்கப் டிரைவ் வாங்கும் முன் பார்க்க வேண்டிய அடிப்படை விவரங்கள்", "external portable drive laptop cable desk", "Choose shock-resistant compact enclosure", "Keep one short original cable inside pouch", "Verify file format works across home computers", "Safely eject before pulling out USB cord", "அதிர்ச்சி தாங்கும் சிறிய உறை கொண்ட டிரைவை தேர்வு செய்யவும்", "குட்டையான தரமான கேபிளை உடன் வைத்துக்கொள்ளவும்", "வீட்டு கணினிகளுக்கு பொருந்தும் கோப்பு முறையை சரிபார்க்கவும்", "கேபிளை எடுக்கும் முன் safely eject செய்யவும்"),
        ("car_phone_mount_vent_vs_dash", "Dashboard vs AC Vent Phone Mount: Which Fits Safely", "காரில் டேஷ்போர்ட் அல்லது ஏசி வென்ட் மவுண்ட் — எது பாதுகாப்பானது?", "car smartphone mount navigation dashboard", "Never block windshield visibility zone", "Keep AC hot air away from phone battery", "Pick locking cradle rather than weak magnet", "Test bumpy road vibration before long drives", "முன் கண்ணாடி பார்வையை மறைக்காத இடத்தில் பொருத்தவும்", "வெப்பக் காற்று போன் மீது நேராகப் படாமல் பார்க்கவும்", "சாலையில் நழுவாத வலுவான பிடிப்பு உள்ளதை தேடுங்கள்", "நீண்ட பயணத்திற்கு முன் பிடிப்பை சோதித்துப் பாருங்கள்"),
        ("surge_protector_strip_basics", "What to Check Inside a Home Power Extension Strip", "வீட்டு பவர் எக்ஸ்டென்ஷன் போர்டு வாங்கும் முன் பார்க்க வேண்டியவை", "power strip surge protector desk plugs", "Verify built-in overload reset switch", "Check spacing between three-pin sockets", "Match cord gauge to appliances plugged in", "Avoid daisy-chaining multiple extension strips", "Overload பாதுகாப்பு சுவிட்ச் உள்ளதா என்பதை உறுதி செய்க", "பெரிய பிளக்குகளுக்கு இடைவெளி உள்ளதா பார்க்கவும்", "சாதன தேவைக்கு ஏற்ற கம்பி தரத்தை தேர்வு செய்க", "ஒன்றின் மீது ஒன்றாக எக்ஸ்டென்ஷன் இணைக்க வேண்டாம்"),
        ("compact_trimmer_travel_checks", "Everyday Grooming Gadget Checks Before Ordering", "தினசரி கிரூமிங் சாதனம் வாங்கும் முன் பார்க்க வேண்டியவை", "electric trimmer bathroom grooming shelf", "Confirm blade detachability for quick rinsing", "Check travel lock switch inside bags", "Prefer USB-C charging when commuting often", "Keep protective guard cap over blades", "பிளேடை கழற்றி எளிதாக சுத்தம் செய்ய முடியுமா பார்க்கவும்", "பையில் தானாக இயங்காமல் இருக்க travel lock உள்ளதா பாருங்கள்", "பயணத்திற்கு USB-C சார்ஜிங் வசதியானது", "பிளேட் பாதுகாப்பிற்கு மூடியை தவறாமல் பயன்படுத்தவும்"),
        ("portable_fan_desk_airflow", "Checking Desk Mini Fans for Quiet Work Calls", "அமைதியான வேலை அழைப்புகளுக்கு மினி மேசை ஃபேன் தேர்வு செய்யும் வழி", "small desk fan workspace laptop", "Check blade guard gap safety around hands", "Prefer steady rubberized base without desk rattle", "Choose low-hum motor speeds for calls", "Keep grille dust-free with soft brush", "விரல்கள் படாத பாதுகாப்பான கம்பி வலை உள்ளதா பார்க்கவும்", "மேசையில் சத்தம் வராத ரப்பர் அடித்தளம் நல்லது", "அழைப்புகளின் போது அமைதியாக இயங்கும் வேகத்தை சோதிக்கவும்", "பிரஷ் மூலம் தூசியை வாரம் ஒருமுறை சுத்தம் செய்யவும்"),
        ("bluetooth_tracker_tag_habits", "Practical Ways to Use Item Finders for Keys and Bags", "சாவிகள் மற்றும் பைகளுக்கு பொருள் தேடும் டேக் பயன்படுத்தும் எளிய வழிகள்", "keys leather bag wallet wooden table", "Attach key rings with locking clasp", "Confirm replaceable battery access", "Check water-resistant casing for rainy commutes", "Keep owner phone notification muted cleanly", "உறுதியான பூட்டு கொண்ட வளையத்தில் இணைக்கவும்", "பேட்டரியை எளிதாக மாற்ற முடியுமா என்பதை பார்க்கவும்", "மழைக்காலத்திற்கு நீர் தடுப்பு உறை உள்ளதா பாருங்கள்", "தேவையற்ற எச்சரிக்கை சத்தத்தை முறைப்படுத்தவும்"),
        ("digital_kitchen_scale_accuracy", "Why Digital Kitchen Scales Improve Meal Prep Consistency", "சமையலில் துல்லியமான எடை அளவு ஏன் உதவுகிறது — வாங்கும் வழிகாட்டி", "digital kitchen scale bowl ingredients", "Prefer flat tempered surface for easy wiping", "Check tare reset button responsiveness", "Confirm unit switch between grams and milliliters", "Keep feet clean on level countertop", "துடைப்பதற்கு எளிதான சமதள மேற்பரப்பை தேர்வு செய்க", "Tare பூஜ்யம் செய்யும் பட்டன் வேகமாக வேலை செய்ய வேண்டும்", "கிராம் மற்றும் மில்லிலிட்டர் மாற்றும் வசதி உள்ளதா பார்க்கவும்", "சமமான மேடையில் வைத்து எடை பார்க்கவும்"),
        ("smart_plug_appliance_matching", "Match Smart Plugs Safely to Household Appliances", "வீட்டு உபகரணங்களுக்கு ஏற்ப ஸ்மார்ட் பிளக்கை பாதுகாப்பாக தேர்வு செய்யும் வழி", "smart plug electrical outlet home", "Reserve light smart plugs for lamps and fans", "Check local Wi-Fi band compatibility before setup", "Keep manual override button reachable", "Label smart plugs cleanly in app", "விளக்குகள் மற்றும் ஃபேன்களுக்கு மட்டுமே சாதாரண பிளக் பயன்படுத்தவும்", "வீட்டு Wi-Fi அலைவரிசை பொருத்தத்தை முன்பே சரிபார்க்கவும்", "கையால் அணைக்கும் சுவிட்ச் எளிதாக எட்டுமாறு இருக்கட்டும்", "ஆப்பில் ஒவ்வொரு பிளக்கிற்கும் தெளிவான பெயரிடுங்கள்"),
    ],
    "home_kitchen_tips": [
        ("air_fryer_basket_cleaning", "Keep Kitchen Air Fryer Baskets Clean Without Scratching", "ஏர் பிரையர் கூடையை கீறல் இல்லாமல் சுத்தம் செய்யும் எளிய வழி", "air fryer kitchen counter cooking", "Wait until basket cools completely first", "Soak gently with warm soapy water", "Avoid metal scrubbers on nonstick coat", "Wipe heating coil area softly after unplugging", "கூடை முழுமையாக ஆறிய பிறகே சுத்தம் செய்யவும்", "வெதுவெதுப்பான சோப்பு நீரில் சிறிது நேரம் ஊற வைக்கவும்", "உலோக ஸ்க்ரப்பர் பயன்படுத்தி பூச்சை சேதப்படுத்த வேண்டாம்", "பிளக்கை கழற்றி சுருள் பகுதியை மென்மையாக துடைக்கவும்"),
        ("stainless_cookware_preheat_habit", "Stop Food From Sticking to Stainless Steel Pans", "ஸ்டெயின்லெஸ் ஸ்டீல் வாணலியில் உணவு ஒட்டாமல் சமைக்கும் பழக்கம்", "stainless steel frying pan kitchen stove", "Warm pan gently on medium heat first", "Test a tiny water droplet bead before oil", "Let proteins release naturally before flipping", "Wash after cooling to avoid warping", "மிதமான தீயில் வாணலியை முதலில் சூடாக்கவும்", "சிறு துளி தண்ணீர் உருண்டு ஓடும் பதம் பார்க்கவும்", "உணவு தானாக விடும் வரை திருப்ப அவசரப்படாதீர்கள்", "சூடு ஆறிய பிறகே குளிர்ந்த நீரில் கழுவவும்"),
        ("electric_kettle_descaling_routine", "2-Minute Way to Remove Kettle Mineral Scale Naturally", "எலக்ட்ரிக் கெட்டில் உப்புப் படிவை அகற்ற 2 நிமிட எளிய வழி", "electric kettle kitchen counter tea", "Mix clean water with a splash of lemon", "Warm briefly and let stand 15 minutes", "Rinse twice with fresh drinking water", "Keep base contacts completely dry always", "தண்ணீருடன் சிறிது எலுமிச்சை சாறு சேர்க்கவும்", "சற்று சூடாக்கி 15 நிமிடம் அப்படியே வைக்கவும்", "சுத்தமான தண்ணீரால் இருமுறை நன்கு அலசவும்", "கீழ் மின் தொடர்பு பகுதியை எப்போதும் உலர வைக்கவும்"),
        ("refrigerator_airflow_spacing", "Stop Your Fridge From Working Overtime With Smart Spacing", "ஃபிரிட்ஜ் கூலிங் சீராக இருக்க பொருட்களை அடுக்கும் எளிய முறை", "open organized refrigerator fresh vegetables", "Leave gaps near rear cooling vents", "Keep hot dishes cool before storing inside", "Check door rubber seal tightness quarterly", "Group leftovers in clear labeled containers", "பின்புற குளிர் காற்று துளைகளை மறைக்காமல் அடுக்கவும்", "சூடான உணவை ஆறிய பிறகே உள்ளே வைக்கவும்", "கதவு ரப்பர் சீல் இறுக்கத்தை சரிபார்க்கவும்", "மீதமுள்ள உணவை மூடிய டப்பாக்களில் வைக்கவும்"),
        ("spice_jar_humidity_protection", "Keep Masalas Clump-Free During Humid Months", "மழைக்காலத்தில் மசாலாப் பொடிகள் கட்டியாகாமல் பாதுகாக்கும் வழிகள்", "indian spices glass jars kitchen rack", "Store jars away from steam above stove", "Use dry spoons every single time", "Seal glass lids snugly after cooking", "Refill smaller weekly jars from main stock", "அடுப்பு ஆவி படும் இடத்தில் ஜார்களை வைக்க வேண்டாம்", "எப்போதும் உலர்ந்த கரண்டியை மட்டுமே பயன்படுத்தவும்", "சமைத்ததும் மூடியை நன்கு இறுக்கி மூடவும்", "வாரத்திற்கு தேவையான அளவை மட்டும் சிறிய பாட்டிலில் வைக்கவும்"),
        ("wooden_chopping_board_care", "Make Wooden Chopping Boards Last Years Without Cracking", "மர காய்கறி நறுக்கும் பலகை விரிசல் இல்லாமல் நீடிக்க பராமரிப்பு", "wooden cutting board knife vegetables", "Wash quickly instead of soaking in sink", "Stand upright so both sides dry evenly", "Sanitize naturally with salt and half lemon", "Condition dry wood occasionally with food-safe oil", "நீரில் நீண்ட நேரம் ஊற வைக்காமல் உடனே கழுவவும்", "இரு பக்கமும் காய செங்குத்தாக நிற்க வைக்கவும்", "உப்பு மற்றும் எலுமிச்சையால் சுத்தம் செய்யவும்", "மரம் உலர்ந்தால் சமையல் எண்ணெய் தடவி பராமரிக்கவும்"),
        ("cast_iron_seasoning_basics", "Simple Routine to Keep Cast Iron Cookware Rust-Free", "இரும்புத் தோசைக்கல் துருப்பிடிக்காமல் பாதுகாக்கும் எளிய முறை", "cast iron skillet cooking kitchen counter", "Rinse warm pan with soft brush only", "Dry immediately on warm burner seconds", "Wipe paper-thin oil coat after drying", "Store in dry cabinet away from steam", "சூடான கல்லை மென்மையான பிரஷ்ஷால் அலசவும்", "உடனே அடுப்பில் சில விநாடிகள் உலர்த்தவும்", "மிக மெல்லிய அளவு எண்ணெய் தடவி வைக்கவும்", "ஈரப்பதம் இல்லாத இடத்தில் பாதுகாக்கவும்"),
        ("sink_drain_strainer_habit", "Prevent Kitchen Sink Blockages With One Daily Habit", "சமையலறை சிங்க் அடைப்பு ஏற்படாமல் தடுக்கும் தினசரி பழக்கம்", "clean kitchen sink faucet dishwashing", "Keep fine mesh basket over drain", "Wipe greasy plates into bin before rinsing", "Flush sink weekly with warm water", "Never pour used cooking oil down drain", "வடிகட்டி கூடையை சிங்க் துளையில் தவறாமல் வைக்கவும்", "எண்ணெய் பசையை காகிதத்தால் துடைத்த பின் கழுவவும்", "வாரம் ஒருமுறை வெதுவெதுப்பான நீர் ஊற்றி சுத்தம் செய்க", "சமையல் எண்ணெயை சிங்க்கில் ஊற்ற வேண்டாம்"),
        ("coffee_tea_station_corner", "Organize a Clutter-Free Morning Tea Corner", "காலை டீ காபி தயாரிக்கும் இடத்தை நேர்த்தியாக அமைக்கும் வழி", "tea mugs kettle countertop kitchen", "Group kettle, spoons, and canisters on tray", "Keep daily mugs on eye-level shelf", "Store backup tea packets inside upper pantry", "Wipe tray drips right after morning brew", "கெட்டில், ஸ்பூன் மற்றும் ஜார்களை ஒரு தட்டில் அடுக்கவும்", "தினசரி கப்புகளை கைக்கு எட்டும் இடத்தில் வைக்கவும்", "கூடுதல் பாக்கெட்டுகளை மேல் அலமாரியில் சேமிக்கவும்", "காலை தயாரிப்பிற்குப் பின் தட்டை உடனே துடைக்கவும்"),
        ("rice_pulse_pantry_storage", "Keep Dry Grains Fresh Without Pantry Bugs", "அரிசி மற்றும் பருப்பு வகைகளை பூச்சியின்றி சேமிக்கும் எளிய முறை", "dry grains glass jar kitchen storage", "Buy smaller monthly batches if storage is humid", "Use clean airtight glass or steel tins", "Sun-dry scoops cleanly after washing", "Finish older pack before topping up bin", "ஈரப்பதம் அதிகம் உள்ள ஊரில் மாதத் தேவைக்கு மட்டும் வாங்கவும்", "காற்று புகாத கண்ணாடி அல்லது ஸ்டீல் டப்பாவில் வைக்கவும்", "கழுவிய கரண்டிகளை நன்கு உலர்த்தியே பயன்படுத்தவும்", "பழையதை முடித்த பிறகே புதியதை கொட்டி வைக்கவும்"),
        ("pressure_cooker_gasket_check", "4 Pressure Cooker Safety Checks Every Home Needs", "குக்கர் சமையலுக்கு முன் பார்க்க வேண்டிய 4 பாதுகாப்பு சரிபார்ப்புகள்", "pressure cooker kitchen stove cooking", "Inspect rubber gasket flexibility monthly", "Hold lid to light to confirm clear vent", "Never exceed recommended fill lines", "Replace worn weight valves promptly", "மாதம் ஒருமுறை ரப்பர் கேஸ்கெட் நெகிழ்வுத்தன்மையை பார்க்கவும்", "மூடி துளை அடைபடாமல் உள்ளதா வெளிச்சத்தில் பார்க்கவும்", "பரிந்துரைக்கப்பட்ட அளவுக்கு மேல் நிரப்ப வேண்டாம்", "தேய்ந்த விசில் வால்வை உடனே மாற்றவும்"),
        ("water_bottle_odor_prevention", "Keep Steel Water Bottles Fresh Every Day", "ஸ்டீல் தண்ணீர் பாட்டிலில் துர்நாற்றம் வராமல் சுத்தமாக வைக்க", "reusable metal water bottle desk", "Rinse inside daily rather than refilling stale", "Air-dry bottle uncapped overnight upside down", "Scrub bottle neck threads weekly", "Avoid leaving warm milk drinks inside", "தினமும் உள்ளே நன்கு அலசி புதிய நீர் நிரப்பவும்", "இரவில் மூடியை திறந்து கவிழ்த்து காய வைக்கவும்", "வாரம் ஒருமுறை மூடி திருகு பகுதியை சுத்தம் செய்க", "சூடான பால் பானங்களை நீண்ட நேரம் வைக்க வேண்டாம்"),
        ("microwave_interior_steam_clean", "Clean Kitchen Microwave Splashes Without Harsh Scrubs", "கடினமான தேய்ப்பு இல்லாமல் மைக்ரோவேவை சுத்தம் செய்யும் எளிய வழி", "microwave oven clean kitchen counter", "Heat water bowl for 3 minutes safely", "Let gentle steam loosen dried food spots", "Wipe turntable and ceiling softly", "Leave door ajar 5 minutes to air dry", "ஒரு கிண்ணம் தண்ணீரை 3 நிமிடம் சூடாக்கவும்", "நீராவியில் காய்ந்த கறைகள் இளகியதும் துடைக்கவும்", "சுழலும் தட்டை தனியாக எடுத்து கழுவவும்", "துடைத்த பின் கதவை சிறிது நேரம் திறந்து வைக்கவும்"),
        ("glass_food_containers_care", "Make Glass Meal-Prep Containers Last Longer", "கண்ணாடி உணவு டப்பாக்கள் உடையாமல் நீண்ட நாள் பயன்பட எளிய வழிகள்", "glass food containers kitchen meal prep", "Avoid moving frozen glass straight onto hot stove", "Hand-wash silicone lid rings occasionally", "Stack empty bowls with soft cloth layer", "Check rim edges for tiny chips early", "ஃபிரிட்ஜிலிருந்து எடுத்த உடனே சூடான அடுப்பில் வைக்க வேண்டாம்", "சிலிகான் ரப்பர்களை அவ்வப்போது கழற்றி கழுவவும்", "டப்பாக்களை அடுக்கும் போது நடுவில் துணி வைக்கவும்", "விளிம்பில் சிறு விரிசல் இருந்தால் கவனம் தேவை"),
        ("exhaust_fan_chimney_wipe", "Quick Weekly Wipe That Keeps Kitchen Air Fresh", "சமையலறை காற்றை சுத்தமாக வைத்திருக்க வாராந்திர எளிய பராமரிப்பு", "modern kitchen hood stove window", "Wipe grease film gently each Sunday", "Empty chimney mesh trays before heavy buildup", "Open cross-window ventilation while frying", "Keep backsplash tiles clean with mild soap", "ஒவ்வொரு வார இறுதியிலும் எண்ணெய் படிவை துடைக்கவும்", "வடிகட்டி வலைகளில் எண்ணெய் தேங்கும் முன் கழுவவும்", "தாளிக்கும் போது ஜன்னலை திறந்து காற்றோட்டம் விடவும்", "அடுப்பு பின் சுவர் டைல்ஸை மென்மையாக சுத்தம் செய்க"),
        ("induction_cooktop_surface_care", "Care Habits for Glass Induction Cooktops", "கண்ணாடி இன்டக்ஷன் அடுப்பை கீறலின்றி பராமரிக்கும் வழிகள்", "induction cooktop pot kitchen counter", "Lift heavy pots instead of dragging across glass", "Dry pot bottoms completely before placing", "Keep air intake underneath cooktop clear", "Let cooling fan finish before unplugging", "கனமான பாத்திரங்களை இழுக்காமல் தூக்கி வைக்கவும்", "பாத்திரத்தின் அடிப்பகுதியை துடைத்தே அடுப்பில் வைக்கவும்", "அடுப்பின் கீழ் காற்று துளைகளை மறைக்க வேண்டாம்", "சூடு ஆறும் ஃபேன் நின்ற பிறகே பிளக்கை அணைக்கவும்"),
        ("dish_rack_airflow_placement", "Place Dish Drying Racks to Avoid Standing Water", "பாத்திர ஸ்டாண்டில் நீர் தேங்காமல் சுகாதாரமாக வைக்கும் முறை", "washed dishes drying rack kitchen sink", "Keep angled drip tray draining into sink", "Space bowls so warm air dries cleanly", "Wash plastic drip tray every 3 days", "Keep microfiber mat washed and dry", "தண்ணீர் நேரடியாக சிங்க்கில் வடியுமாறு வைக்கவும்", "பாத்திரங்களுக்கு இடையே காற்று போக இடைவெளி விடவும்", "3 நாட்களுக்கு ஒருமுறை கீழ் தட்டை கழுவவும்", "உலர்த்தும் துணியை அடிக்கடி துவைத்து காய வைக்கவும்"),
        ("knife_edge_drawer_safety", "Protect Kitchen Knife Blades Inside Everyday Drawers", "கத்தி கூர்மை மங்காமல் சமையலறையில் பாதுகாப்பாக வைக்கும் வழி", "chef knife wooden block kitchen board", "Store blades in magnetic strip or wooden block", "Hand-wash and dry sharp knives immediately", "Avoid scraping chopped food with sharp edge", "Keep heavy cans away from cutting tools", "கத்திகளை தனி மர பிளாக் அல்லது உறையில் வைக்கவும்", "கழுவிய உடனே துடைத்து உலர்த்தி வைக்கவும்", "நறுக்கிய காய்கறிகளை கத்தியின் பின்புறத்தால் தள்ளவும்", "மற்ற பாத்திரங்களுடன் போட்டு மோத விடாதீர்கள்"),
        ("fridge_vegetable_crisper_balance", "Keep Leafy Greens Crisp Longer Without Plastic Clutter", "கீரை மற்றும் காய்கறிகள் விரைவில் வாடாமல் சேமிக்கும் எளிய வழி", "fresh green vegetables kitchen basket", "Line crisper tray with dry cotton cloth", "Wait until washed greens dry before sealing", "Keep ethylene fruits separate from leafy packs", "Check bottom shelf produce every 3 days", "டிரேயில் உலர்ந்த பருத்தி துணி விரித்து வைக்கவும்", "கழுவிய கீரையை ஈரம் போன பிறகே டப்பாவில் வைக்கவும்", "பழங்களுடன் கீரையை சேர்த்து வைக்க வேண்டாம்", "3 நாட்களுக்கு ஒருமுறை காய்கறிகளை சரிபார்க்கவும்"),
        ("kitchen_timer_routine_save", "Why a Simple Kitchen Timer Saves Gas and Overcooking", "சமையல் டைமர் பயன்படுத்துவது ஏன் எரிபொருளையும் நேரத்தையும் மிச்சப்படுத்துகிறது", "kitchen timer cooking pot counter", "Time boiling dishes instead of lifting lids often", "Prevent dry-pan scorching when multitasking", "Track soaking times cleanly for lentils", "Use magnetic timer away from direct flame", "அடிக்கடி மூடி திறக்காமல் சரியான நேரம் அமைக்கவும்", "மற்ற வேலை செய்யும் போது உணவு கருகாமல் தடுக்கலாம்", "பருப்பு ஊறவைக்கும் நேரத்தை சரியாக கணக்கிடலாம்", "அடுப்பு தீயிலிருந்து சற்று தள்ளி டைமரை வைக்கவும்"),
    ],
    "shopping_mistakes": [
        ("ignoring_return_window_days", "Why Checking Return Rules Before Checkout Matters", "வாங்கும் முன் Return விதிகளை படிப்பது ஏன் மிக அவசியம்?", "cardboard delivery parcel home table", "Check difference between replacement and refund", "Keep outer packaging intact for 48 hours", "Confirm who inspects large appliances", "Take quick unboxing video on sealed parcels", "மாற்றுதலுக்கும் பணம் திரும்பப் பெறுதலுக்கும் உள்ள வேறுபாட்டை பார்க்கவும்", "48 மணி நேரம் பெட்டியை பாதுகாப்பாக வைத்திருக்கவும்", "பெரிய பொருட்களின் ஆய்வு விதியை சரிபார்க்கவும்", "சீல் பிரிக்கும் போது சிறு வீடியோ எடுத்துக்கொள்ளவும்"),
        ("buying_wrong_cable_connector", "Always Match Port Types Before Ordering Accessories", "ஆக்சஸரீஸ் வாங்கும் முன் போர்ட் வகைகளை சரியாக சரிபார்க்கவும்", "usb cables adapters table laptop", "Check USB-A vs USB-C on both ends", "Verify laptop barrel pin vs Type-C power port", "Inspect monitor input sockets behind screen", "Confirm headphone 3.5mm vs digital plug", "இரு முனைகளிலும் USB-A அல்லது USB-C உள்ளதா பார்க்கவும்", "லேப்டாப் சார்ஜர் பின் அளவை உறுதி செய்க", "மானிட்டர் பின்புற போர்ட்களை சரிபார்க்கவும்", "ஹெட்போன் பிளக் உங்கள் போனுக்கு பொருந்துமா பார்க்கவும்"),
        ("guessing_room_measurements", "Measure Furniture Corners Twice Before Ordering Online", "பர்னிச்சர் அல்லது ரேக் வாங்கும் முன் அறையை இருமுறை அளக்கவும்", "measuring tape notebook wooden floor", "Measure doorway and staircase width first", "Leave space behind shelves for wall plugs", "Check drawer swing clearance cleanly", "Mark footprint on floor with masking tape", "கதவு மற்றும் படிக்கட்டு அகலத்தை முதலில் அளக்கவும்", "சுவர் பிளக்குகளுக்கு பின்புற இடைவெளி விடவும்", "கதவுகள் முழுமையாக திறக்க இடம் உள்ளதா பார்க்கவும்", "தரையில் அளவை குறித்து பார்த்து உறுதி செய்யவும்"),
        ("falling_for_fake_scarcity", "How Countdown Banners Trigger Unplanned Purchases", "அவசர கவுண்ட்டவுன்கள் எவ்வாறு தேவையற்ற செலவை தூண்டுகின்றன", "smartphone shopping screen night coffee", "Close urgent popups and pause 10 minutes", "Verify whether you needed item yesterday", "Write clear shopping list before opening apps", "Avoid midnight tired browsing checkouts", "அவசர விளம்பரங்களை மூடி 10 நிமிடம் யோசிக்கவும்", "நேற்று வரை இந்த பொருள் தேவையாக இருந்ததா என கேளுங்கள்", "ஆப் திறக்கும் முன் தேவை பட்டியலை எழுதுங்கள்", "இரவு தூக்க கலக்கத்தில் ஆர்டர் செய்வதை தவிர்க்கவும்"),
        ("skipping_box_inclusions_list", "Check What Is Actually Inside the Product Box", "தயாரிப்பு பெட்டியில் என்னென்ன பொருட்கள் வரும் என்பதை சரிபாருங்கள்", "unboxing cardboard parcel desk items", "Confirm if power brick is included or separate", "Check whether wall screws come inside kit", "Verify battery cells included for remotes", "Read 'In the Box' section every time", "சார்ஜர் அடாப்டர் உள்ளதா அல்லது தனி கேபிளா என பார்க்கவும்", "சுவரில் மாட்டும் திருகுகள் இணைக்கப்பட்டுள்ளதா சரிபார்க்கவும்", "ரிமோட்டிற்கு பேட்டரி உடன் வருமா பார்க்கவும்", "In the Box பட்டியலை ஒவ்வொரு முறையும் படியுங்கள்"),
        ("buying_for_rare_occasions", "Avoid Paying Extra for Features You Use Twice a Year", "வருடத்திற்கு இருமுறை பயன்படுத்தும் வசதிக்காக அதிகம் செலவு செய்யாதீர்கள்", "notebook pen planning budget desk", "Separate daily needs from rare edge features", "Borrow specialty tools used once a year", "Focus budget on core build reliability", "Keep home storage free of dusty extras", "தினசரி தேவைக்கும் அபூர்வ தேவைக்கும் வேறுபாடு காண்க", "வருடம் ஒருமுறை தேவைப்படும் கருவிகளை பகிர்ந்து பயன்படுத்தலாம்", "அடிப்படை உறுதியான தரத்திற்கே முன்னுரிமை கொடுங்கள்", "வீட்டில் தூசி பிடிக்கும் தேவையற்ற பொருட்களை தவிர்க்கவும்"),
        ("overlooking_refill_part_costs", "Check Replacement Cartridge and Filter Costs First", "சாதனம் வாங்கும் முன் உதிரி ஃபில்டர் மற்றும் ரீஃபில் செலவை பார்க்கவும்", "water filter cartridge kitchen counter", "Search spare filter availability before purchase", "Compare filter lifespan in regular water conditions", "Check whether proprietary sizes lock options", "Include yearly upkeep in real ownership view", "உதிரி ஃபில்டர்கள் எளிதில் கிடைக்குமா என முதலில் தேடுங்கள்", "உங்கள் ஊர் தண்ணீருக்கு எவ்வளவு காலம் தாங்கும் என்பதை பார்க்கவும்", "தனிப்பட்ட அளவு கொண்டதா என சரிபார்க்கவும்", "வருடாந்திர பராமரிப்பு செலவையும் கணக்கில் கொள்ளுங்கள்"),
        ("confusing_watts_with_quality", "Why Higher Numbers on Packaging Do Not Equal Better Quality", "பெட்டியில் உள்ள பெரிய எண்கள் எப்போதும் சிறந்த தரத்தை குறிப்பதில்லை", "audio speaker amplifier desk closeup", "Look for clear real-world usability over loud labels", "Check thermal comfort and durability build", "Test portability and cord length practicality", "Verify warranty backing cleanly", "பெரிய எண்களை விட நடைமுறை பயன்பாட்டு தரத்தை பார்க்கவும்", "சூடாகாத தன்மை மற்றும் வெளிப்புற உறுதியை சரிபார்க்கவும்", "கேபிள் நீளம் மற்றும் எடுத்துச் செல்லும் வசதியை பாருங்கள்", "நம்பகமான வாரண்டி உள்ளதா உறுதி செய்க"),
        ("skipping_local_service_check", "Verify Service Centers Near Your City Before Big Buys", "பெரிய சாதனங்கள் வாங்கும் முன் உங்கள் ஊரில் சர்வீஸ் சென்டர் உள்ளதா பார்க்க", "electronics technician repair workbench", "Search authorized service locations locally", "Confirm doorstep visit availability for large items", "Keep toll-free customer support number handy", "Register warranty on official brand portal", "உங்கள் நகரத்தில் அங்கீகரிக்கப்பட்ட சர்வீஸ் மையம் உள்ளதா தேடுங்கள்", "பெரிய பொருட்களுக்கு வீட்டிற்கு வந்து பார்க்கும் வசதி உள்ளதா கேளுங்கள்", "வாடிக்கையாளர் சேவை எண்ணை சேமித்து வையுங்கள்", "நிறுவன இணையதளத்தில் வாரண்டியை பதிவு செய்யவும்"),
        ("ignoring_weight_on_commute_gear", "Always Check Product Weight for Daily Commute Bags", "தினசரி பையில் எடுத்துச் செல்லும் பொருட்களின் எடையை கவனிக்கவும்", "backpack laptop everyday carry desk", "Weigh laptop + charger + bank combined load", "Choose slim bags over bulky padded shells", "Check shoulder strap stitching reinforcement", "Avoid carrying heavy extras unused all week", "லேப்டாப், சார்ஜர் மற்றும் பவர் பேங்க் மொத்த எடையை கணக்கிடுங்கள்", "கனமான உறைகளை விட இலகுவான பை சிறந்தது", "தோள்பட்டை தையல் உறுதியாக உள்ளதா பார்க்கவும்", "வாரம் முழுவதும் பயன்படுத்தாத பொருட்களை சுமக்க வேண்டாம்"),
        ("missing_material_care_labels", "Read Cleaning & Care Rules Before Ordering Household Gear", "வீட்டு உபயோகப் பொருள் வாங்கும் முன் பராமரிப்பு விதிகளை படியுங்கள்", "cleaning cloths kitchen counter bottle", "Check if parts are hand-wash only", "Verify heat limits on silicone kitchen tools", "Avoid rust-prone thin metals in damp areas", "Prefer removable washable fabric covers", "கையால் மட்டுமே கழுவ வேண்டுமா என்பதை பார்க்கவும்", "சிலிகான் கருவிகளின் வெப்பத் தாங்கு திறனை சரிபார்க்கவும்", "ஈரமான இடத்தில் துருப்பிடிக்காத பொருளை தேர்ந்தெடுக்கவும்", "கழற்றி துவைக்கக்கூடிய கவர்கள் மிகவும் வசதியானது"),
        ("relying_on_single_photo_listing", "Look Closely at Scale & Real Proportions Before Ordering", "ஒரு புகைப்படத்தை மட்டும் பார்த்து பொருளின் அளவை கணிக்காதீர்கள்", "smartphone photo gallery shopping screen", "Compare item height against a normal mug or palm", "Check actual width and depth in millimeters", "Verify fabric thickness or glass clarity closeups", "Read honest user photos when available", "கப் அல்லது உள்ளங்கையுடன் ஒப்பிட்டு அளவை புரிந்துகொள்ளுங்கள்", "சரியான நீளம், அகலத்தை எண்களில் சரிபார்க்கவும்", "துணி அல்லது கண்ணாடி தரத்தை அருகில் பார்க்கவும்", "உண்மையான பயன்பாட்டு புகைப்படங்களை கவனிக்கவும்"),
        ("impulse_bundle_trap", "Don't Buy Multi-Pack Bundles Unless You Use Every Piece", "எல்லா பொருட்களும் பயன்படாது என்றால் தொகுப்பாக வாங்குவதை தவிர்க்கவும்", "cardboard boxes parcel shelf home", "Count how many items you truly need", "Calculate single-item cost against bundle", "Check storage room inside cupboards", "Avoid expired spares sitting unused in drawers", "உங்களுக்கு உண்மையில் எத்தனை பொருட்கள் தேவை என கணக்கிடுங்கள்", "ஒற்றை பொருளின் தேவையுடன் தொகுப்பை ஒப்பிடுங்கள்", "அலமாரியில் வைக்க போதுமான இடம் உள்ளதா பார்க்கவும்", "பயன்படுத்தாமல் வீணாகும் கூடுதல் பொருட்களை தவிர்க்கவும்"),
        ("duplicate_household_buying", "Check Kitchen & Desk Drawers Before Buying Replacements", "புதியதாக வாங்கும் முன் வீட்டில் ஏற்கனவே உள்ளதா என்பதை சரிபார்க்கவும்", "organized home drawer tools items", "Audit charger cables in one tray monthly", "Group spare bulbs and stationery visibly", "Label storage boxes clearly outside", "Use existing supplies completely before reordering", "மாதம் ஒருமுறை வீட்டில் உள்ள கேபிள்களை ஒன்றாக சரிபார்க்கவும்", "உதிரி பல்பு மற்றும் பொருட்களை ஒரே இடத்தில் அடுக்கவும்", "பெட்டிகளின் மேல் பெயர் எழுதி ஒட்டி வைக்கவும்", "இருப்பதை முழுமையாக பயன்படுத்திய பிறகே புதிதாக வாங்குங்கள்"),
        ("mismatching_plug_amperage", "Verify 6A vs 16A Plug Size Before Ordering Appliances", "சாதனம் வாங்கும் முன் 6A அல்லது 16A பிளக் அளவை சரிபார்க்கவும்", "electrical wall socket switch home", "Check wall outlet near planned placement spot", "Heavy heating tools need proper 16A sockets", "Avoid forcing loose adapters into heavy outlets", "Inspect cord length up to wall switch", "சாதனம் வைக்கும் இடத்தில் உள்ள சுவர் சாக்கெட்டை பார்க்கவும்", "அதிக மின்சார சாதனங்களுக்கு சரியான 16A சாக்கெட் தேவை", "தளர்வான கன்வர்ட்டர் பிளக்குகளை பயன்படுத்த வேண்டாம்", "சுவர் சுவிட்ச் வரை கம்பி எட்டுமா என சரிபார்க்கவும்"),
        ("neglecting_noise_level_specs", "Consider Room Noise Before Buying Fans or Blenders", "மிக்ஸி அல்லது ஃபேன் வாங்கும் முன் சத்த அளவையும் கவனியுங்கள்", "quiet living room workspace desk", "Quiet tools help during study and work calls", "Look for rubber vibration-damping feet", "Check late-night usability in shared flats", "Keep blades clean so balance stays smooth", "படிப்பு மற்றும் வேலை அழைப்புகளுக்கு அமைதியான சாதனம் சிறந்தது", "அதிர்வை குறைக்கும் ரப்பர் கால்களை சரிபார்க்கவும்", "குடும்பத்துடன் இருக்கும் வீட்டில் இரவு நேர பயன்பாட்டை யோசிக்கவும்", "இறக்கைகளை சுத்தமாக வைத்தால் சத்தம் குறையும்"),
        ("wrong_power_voltage_import", "Always Confirm Indian 230V AC Compatibility on Chargers", "எலக்ட்ரானிக்ஸ் வாங்கும் போது இந்திய 230V மின்சார பொருத்தத்தை சரிபார்க்கவும்", "wall power adapter charger cable", "Read input label near plug pins (100-240V)", "Confirm 50Hz grid compatibility", "Never plug 110V-only gear directly into wall", "Check BIS safety marking cleanly", "பிளக் அருகே உள்ள 100-240V விவரத்தை படிக்கவும்", "50Hz மின்சார பொருத்தத்தை உறுதிப்படுத்தவும்", "110V மட்டும் இயங்கும் சாதனங்களை நேரடியாக செருக வேண்டாம்", "BIS பாதுகாப்பு முத்திரை உள்ளதா என்பதை சரிபார்க்கவும்"),
        ("ignoring_storage_footprint", "Think Where an Appliance Will Live When Not in Use", "சாதனம் பயன்படுத்தாத நேரத்தில் அதை எங்கு வைப்பீர்கள் என யோசியுங்கள்", "clean kitchen shelf cabinet organized", "Check cupboard shelf height before ordering", "Prefer stackable or detachable handles", "Keep daily counter space uncluttered", "Avoid heavy lifting down high shelves daily", "அலமாரி அடுக்கின் உயரத்தை முன்பே அளந்து பாருங்கள்", "கழற்றக்கூடிய கைப்பிடி கொண்டவை இடம் சேமிக்கும்", "சமையல் மேடையை நெரிசலின்றி சுத்தமாக வைத்திருங்கள்", "தினமும் உயரத்திலிருந்து கனமான பொருளை இறக்குவதை தவிர்க்கவும்"),
        ("forgetting_compatibility_os_check", "Check Phone and Laptop OS Compatibility First", "சாதனம் உங்கள் போன் மற்றும் லேப்டாப்புடன் இணையுமா என முன்பே பார்க்கவும்", "laptop smartphone synchronization workspace", "Confirm Android and iOS companion app support", "Verify minimum OS version required", "Check whether features work offline without logins", "Keep local export formats accessible", "Android மற்றும் iOS ஆப் ஆதரவு உள்ளதா என்பதை சரிபார்க்கவும்", "தேவையான குறைந்தபட்ச OS பதிப்பை உறுதி செய்க", "இணையம் இல்லாத போது அடிப்படை வசதிகள் வேலை செய்யுமா பார்க்கவும்", "டேட்டாவை எளிதாக சேமிக்க முடியுமா சரிபார்க்கவும்"),
        ("overlooking_cable_strain_relief", "Why Flexible Strain Relief Prevents Torn Charger Cables", "கேபிள் முனைகளில் வலுவான வளைவு பாதுகாப்பு ஏன் முக்கியம்?", "usb charging cable closeup coiled", "Inspect collar where cord meets plug head", "Avoid tight rubber bands around thin cords", "Unplug by holding rigid plug housing", "Coil cords gently in loose loops", "கேபிள் பிளக்கில் இணையும் இடத்தை கவனமாக பார்க்கவும்", "ரப்பர் பேண்ட் போட்டு கம்பியை இறுக்கி கட்ட வேண்டாம்", "கம்பியை இழுக்காமல் பிளக் தலைப்பகுதியை பிடித்து கழற்றவும்", "பெரிய வளையமாக மென்மையாக சுருட்டி வைக்கவும்"),
    ],
    "money_saving_tips": [
        ("energy_efficient_standby_habits", "Cut Ghost Power Drain With Smart Switch-Off Habits", "தேவையற்ற மின்சார விரயத்தை குறைக்கும் எளிய சுவிட்ச் பழக்கங்கள்", "wall switch electrical outlet home", "Flip off television and console strips nightly", "Unplug idle microwave clocks when away", "Switch off water heater right after use", "Keep inverter batteries vented cleanly", "இரவில் டிவி பவர் போர்ட்டை முழுமையாக அணைக்கவும்", "பயணத்தின் போது தேவையற்ற பிளக்குகளை கழற்றவும்", "சூடு நீர் வந்ததும் கீசர் சுவிட்சை அணைக்கவும்", "இன்வெர்ட்டர் பகுதியை காற்றோட்டமாக பராமரிக்கவும்"),
        ("subscription_audit_sunday_habit", "Do a 5-Minute Monthly Subscription Cleanup", "மாதம் ஒருமுறை 5 நிமிடத்தில் தேவையற்ற சந்தாக்களை நிறுத்தும் வழி", "notebook coffee planner desk morning", "List every recurring app charge cleanly", "Cancel free trials two days before renewal", "Check overlapping cloud storage plans", "Share legitimate family plans cleanly", "தொடர்ந்து பணம் பிடிக்கும் ஆப்ஸ்களை பட்டியலிடுங்கள்", "இலவச சோதனை முடிவதற்கு 2 நாட்கள் முன் நிறுத்தவும்", "ஒரே மாதிரியான கிளவுட் சேவைகளை ஒப்பிட்டு குறைக்கவும்", "அனுமதிக்கப்பட்ட குடும்பத் திட்டங்களை சரியாக பயன்படுத்தவும்"),
        ("repair_before_replace_check", "4 Quick Fixes to Check Before Throwing Away Gadgets", "பழுதான சாதனத்தை தூக்கி எறியும் முன் பார்க்க வேண்டிய 4 எளிய சோதனைகள்", "electronics repair screwdriver workbench", "Test with another known-good cable or wall plug", "Clean battery compartment contacts softly", "Check tripped reset button under power strips", "Confirm whether spare rubber seal is cheap", "நல்ல நிலையில் உள்ள வேறு கேபிள் போட்டு சோதிக்கவும்", "பேட்டரி தொடர்பு இடங்களை உலர்ந்த துணியால் துடைக்கவும்", "பவர் போர்ட்டில் உள்ள reset பட்டனை அழுத்தி பார்க்கவும்", "சிறு உதிரி பாகம் மாற்றினால் சரியாகுமா என கேளுங்கள்"),
        ("digital_warranty_folder_savings", "Why Saving Receipts Saves Repair Money Later", "பில்களை டிஜிட்டலாக சேமிப்பதால் எதிர்கால செலவு எவ்வாறு குறையும்?", "smartphone scanning receipt invoice desk", "Snap clear photo of bill + serial number day one", "Store inside labeled cloud Warranty folder", "Add reminder two weeks before expiry", "Prevent paying twice for covered faults", "பொருள் வந்த நாளே பில் மற்றும் சீரியல் எண்ணை போட்டோ எடுக்கவும்", "தனி Warranty ஃபோல்டரில் சேமித்து வையுங்கள்", "வாரண்டி முடிவதற்கு 2 வாரம் முன் நினைவூட்டல் வைக்கவும்", "இலவச சர்வீஸ் வாய்ப்பை தவறவிடாமல் பயன்படுத்துங்கள்"),
        ("buying_seasonal_needs_early", "Plan Ahead So Emergency Rush Buys Never Cost Extra", "அவசர வாங்குதலை தவிர்த்து முன்கூட்டியே திட்டமிட்டு சேமிக்கும் முறை", "calendar notebook pen planning workspace", "Replace worn monsoon gear before rains hit", "Inspect school backpacks two weeks early", "Maintain small home repair spare kit", "Compare calm weekday options without stress", "மழைக்காலத்திற்கு முன்பே குடை, ரெயின்கோட்டை சரிபார்க்கவும்", "பள்ளி தேவைகளை இரு வாரம் முன்பே திட்டமிடுங்கள்", "சிறு வீட்டு பராமரிப்பு பொருட்களை தயாராக வைக்கவும்", "அவசரமின்றி நிதானமாக ஒப்பிட்டு வாங்கவும்"),
        ("reusable_battery_switch_math", "When Rechargeable AA/AAA Cells Make Everyday Sense", "ரிச்சார்ஜபிள் பேட்டரிகள் எப்போது பணத்தை மிச்சப்படுத்தும்?", "rechargeable batteries charger wooden table", "Ideal for high-drain toys, mice, and flashes", "Use disposable cells only for slow wall clocks", "Keep simple low-discharge charger cleanly", "Label paired rechargeable cells by date", "அதிகம் பயன்படுத்தும் மவுஸ் மற்றும் டார்ச்சிற்கு ரிச்சார்ஜபிள் சிறந்தது", "சுவர் கடிகாரத்திற்கு சாதாரண பேட்டரி போதுமானது", "தரமான மெதுவாக சார்ஜ் செய்யும் சார்ஜர் பயன்படுத்தவும்", "ஜோடி பேட்டரிகளில் தேதியை குறித்து வையுங்கள்"),
        ("kitchen_filter_maintenance_savings", "Prevent Costly Appliance Repairs With Monthly Filter Care", "மாதாந்திர ஃபில்டர் சுத்தம் மூலம் பெரிய பழுது செலவை தடுக்க", "clean water tap kitchen glass", "Flush washing machine lint catcher weekly", "Rinse vacuum foam filters as directed", "Clean AC indoor mesh screens every 3 weeks", "Let washed filters dry 100% before refitting", "வாஷிங் மெஷின் அழுக்கு வலையை வாரம் ஒருமுறை சுத்தம் செய்க", "வேக்யூம் ஃபில்டரை வழிகாட்டுதல் படி அலசவும்", "ஏசி உள் வலையை 3 வாரத்திற்கு ஒருமுறை கழுவவும்", "முழுமையாக உலர்ந்த பிறகே ஃபில்டரை பொருத்தவும்"),
        ("home_coffee_tea_thermos_habit", "Carry a Flask on Long Errands to Trim Impulse Spending", "பயணங்களில் தெர்மாஸ் பிளாஸ்க் எடுத்துச் செல்வதால் கிடைக்கும் சேமிப்பு", "stainless thermos flask backpack commute", "Brew your favorite tea cleanly before leaving", "Use wide-mouth steel flask for easy cleaning", "Rinse cap gasket nightly to keep taste fresh", "Stay hydrated cleanly on bus and train trips", "வெளியே செல்லும் முன் வீட்டிலேயே டீ தயாரித்து எடுத்துச்செல்லவும்", "கழுவ எளிதான அகலமான வாய் கொண்ட பிளாஸ்க் தேர்வு செய்க", "இரவில் மூடி ரப்பரை அலசி உலர வைக்கவும்", "பயணத்தில் சுத்தமான தண்ணீரை கையில் வைத்திருக்கவும்"),
        ("generic_vs_pro_tool_truth", "When Entry-Level Tools Beat Pro Models for Home Use", "வீட்டு உபயோகத்திற்கு எளிய கருவிகள் எப்போது போதும்?", "home toolkit screwdrivers workbench", "Buy reliable mid-weight tools for weekend tasks", "Skip heavy industrial kits unless used weekly", "Store metal tools dry with silica gel packet", "Keep essential pliers and tape accessible", "வார இறுதி சிறிய வேலைகளுக்கு எளிய உறுதியான கருவி போதும்", "தொழில்முறை பெரிய செட்டுகளை தேவையின்றி வாங்க வேண்டாம்", "துருப்பிடிக்காமல் உலர்ந்த பெட்டியில் சேமிக்கவும்", "அவசியமான ஸ்க்ரூடிரைவர் செட்டை கைவசம் வைக்கவும்"),
        ("preventive_cable_organizer_savings", "Save Charger Cables With Simple Desk Clips", "எளிய டெஸ்க் கிளிப்புகள் கேபிள் சேதத்தை தடுத்து பணம் சேமிக்கும்", "desk cable organizer clips laptop", "Anchor cords near desk edge so plugs never fall", "Stop wheels from rolling over laptop cords", "Keep travel pouch neatly coiled without kinks", "Avoid stepping on trailing floor wires", "மேசை ஓரத்தில் கிளிப் வைத்து கேபிள் கீழே விழாமல் தடுக்கவும்", "நாற்காலி சக்கரம் கேபிள் மேல் ஏறாமல் கவனிக்கவும்", "பயணப் பையில் மடங்காமல் சுருட்டி வைக்கவும்", "தரையில் தொங்கும் கம்பிகளை மிதிக்காமல் ஒழுங்கமைக்கவும்"),
        ("zero_cost_skill_learning_routine", "Free Ways to Learn Gadget Care Before Paying Technicians", "சர்வீஸ் செலவுக்கு முன் நாமே கற்றுக்கொள்ள வேண்டிய எளிய பராமரிப்பு", "person reading manual notebook laptop", "Read official product manual PDF first", "Follow safe external cleaning routines weekly", "Check community troubleshooting checklists cleanly", "Never open sealed electrical housings yourself", "முதலில் நிறுவனத்தின் அதிகாரப்பூர்வ கையேட்டை படிக்கவும்", "வாராந்திர வெளிப்புற சுத்தம் செய்வதை பழக்கமாக்குங்கள்", "அடிப்படை இணைப்பு சோதனைகளை நீங்களே சரிபார்க்கவும்", "மின்சார உள் பாகங்களை நீங்களே பிரிக்க வேண்டாம்"),
        ("meal_batch_container_savings", "Save Weekly Groceries With Smart Fridge Visibility", "ஃபிரிட்ஜ் பொருட்களை எளிதாக பார்ப்பதால் உணவு விரயத்தை குறைக்க", "transparent food jars fridge storage", "Put older leftovers on front eye-level shelf", "Use transparent boxes so food stays visible", "Label prep dates with simple masking tape", "Plan snacks using what is already stocked", "பழைய உணவுகளை முன் வரிசையில் கண் மட்டத்தில் வைக்கவும்", "உள்ளே இருப்பது தெரியும் கண்ணாடி டப்பாக்கள் சிறந்தது", "தயாரித்த தேதியை டேப்பில் எழுதி ஒட்டவும்", "இருக்கும் பொருட்களை கொண்டு வார சமையலை திட்டமிடுங்கள்"),
        ("smart_laundry_cold_wash", "Save Fabric Life and Power With Cold Wash Cycles", "குளிர்ந்த நீர் வாஷிங் முறை மின்சாரத்தையும் துணி ஆயுளையும் காக்கும்", "folded clean laundry basket home", "Wash everyday clothes in cool gentle cycle", "Avoid over-pouring detergent beyond scoop lines", "Air-dry dark cottons inside shade", "Clean rubber door fold after wash ends", "தினசரி துணிகளை குளிர்ந்த நீர் முறையில் துவைக்கவும்", "அளவுக்கு அதிகமான டிடர்ஜென்ட் போடுவதை தவிர்க்கவும்", "கருமையான துணிகளை நிழலில் உலர்த்தவும்", "துவைத்த பின் மெஷின் ரப்பர் ஓரத்தை துடைக்கவும்"),
        ("micro_upgrade_over_new_buy", "Try a Fresh Cushion or Strap Before Replacing Gear", "முழு பொருளையும் மாற்றும் முன் குஷன் அல்லது ஸ்ட்ராப் மாற்றிப் பாருங்கள்", "headphones earpads cushion desk clean", "Replace worn headphone earpads cleanly", "Swap tired watch straps for fresh comfort", "Add simple silicone sleeve to protect remotes", "Clean fan blades to restore original breeze", "தேய்ந்த ஹெட்போன் பஞ்சுகளை மட்டும் மாற்றிப் பயன்படுத்துங்கள்", "பழைய வாட்ச் ஸ்ட்ராப்பை மாற்றினால் புதுப் பொலிவு கிடைக்கும்", "ரிமோட் பாதுகாப்பிற்கு சிலிகான் உறை பயன்படுத்தலாம்", "தூசி நீக்கினால் பழைய ஃபேனும் நன்றாகக் காற்று தரும்"),
        ("wishlist_review_friday_habit", "Review Your Shopping Wishlist Every Friday Calmly", "ஒவ்வொரு வெள்ளியும் Wishlist-ஐ அமைதியாக சரிபார்க்கும் பழக்கம்", "laptop notebook checklist home desk", "Delete half of impulse saves after 5 days", "Check if you actually missed having the item", "Combine needed essentials into fewer parcels", "Keep monthly spend calm and predictable", "5 நாட்கள் கழித்து பார்த்தால் பாதி பொருட்கள் தேவைப்படாது", "அது இல்லாமல் கடந்த வாரம் எதுவும் தடையானதா என யோசிக்கவும்", "தேவையானவற்றை மட்டும் ஒன்றாக சேர்த்து ஆர்டர் செய்க", "மாதாந்திர செலவை நிதானமாக கட்டுப்படுத்துங்கள்"),
        ("diy_desk_declutter_zero_spend", "Refresh Your Work Desk Without Buying New Organizers", "புதிய பொருட்கள் வாங்காமலே மேசையை அழகாக ஒழுங்கமைக்கும் வழிகள்", "clean minimalist desk laptop plant", "Keep only three items permanently on tabletop", "Hide power strips neatly inside cardboard box", "Use glass jam jars for pens and USB drives", "Wipe cables and laptop lid weekly", "மேசை மேல் எப்போதும் 3 முக்கிய பொருட்கள் மட்டும் இருக்கட்டும்", "பழைய பெட்டியை கேபிள் மறைப்பானாக பயன்படுத்தலாம்", "கண்ணாடி ஜாம பாட்டில்களில் பேனாக்களை அடுக்கலாம்", "வாரம் ஒருமுறை மேசையை முழுவதுமாக துடைத்து வையுங்கள்"),
        ("smart_printing_paper_habits", "Cut Home Printing Ink and Paper Waste Effortlessly", "வீட்டு பிரிண்டரில் மை மற்றும் காகித விரயத்தை குறைக்கும் எளிய வழிகள்", "printer paper desk workspace home", "Use draft grayscale mode for notes", "Print double-sided when reviewing long PDFs", "Print a quick nozzle check monthly so ink stays clear", "Save digital tickets instead of paper copies", "குறிப்புகளுக்கு draft கருப்பு-வெள்ளை முறையை பயன்படுத்தவும்", "பெரிய கோப்புகளை இரு பக்கமும் பிரிண்ட் செய்யவும்", "மாதம் ஒருமுறை சிறு டெஸ்ட் பிரிண்ட் எடுத்து முனை அடைப்பை தவிர்க்கவும்", "டிக்கெட்டுகளை மொபைலில் டிஜிட்டலாக சேமிக்கவும்"),
        ("lighting_led_bulb_color_guide", "Save Re-Buying Bulbs by Picking the Right Tone First", "சரியான ஒளி நிறத்தை முதலில் தேர்வு செய்து வீண்செலவை தவிர்க்கவும்", "warm led lamp living room home", "Choose warm 3000K bulbs for relaxing bedrooms", "Pick neutral 4000K lighting for kitchen prep", "Use crisp daylight 6500K cleanly in work corners", "Dust glass shades twice yearly for full brightness", "படுக்கையறைக்கு 3000K இளஞ்சூடான ஒளி இதமாக இருக்கும்", "சமையலறைக்கு 4000K இயல்பான ஒளி சிறந்தது", "படிக்கும் இடத்திற்கு 6500K பகல் ஒளி தெளிவாக இருக்கும்", "விளக்கு மூடிகளை வருடத்திற்கு இருமுறை துடைக்கவும்"),
        ("seasonal_wardrobe_gadget_check", "Prevent Closet Dampness Damage During Monsoon Weeks", "மழைக்காலத்தில் அலமாரியில் பூஞ்சை மற்றும் ஈரப்பதம் வராமல் காக்க", "closet shelf clean organized home", "Leave cupboard doors open 15 minutes weekly", "Use natural moisture absorbers in corner trays", "Check camera bags and leather pouches monthly", "Avoid storing damp umbrellas inside closed shelves", "வாரம் ஒருமுறை 15 நிமிடம் அலமாரி கதவை திறந்து வைக்கவும்", "மூலைகளில் ஈரப்பதம் உறிஞ்சும் பைகளை வைக்கவும்", "கேமரா பை மற்றும் தோல் பர்ஸ்களை மாதம் ஒருமுறை பார்க்கவும்", "ஈரமான குடையை மூடிய அலமாரிக்குள் வைக்க வேண்டாம்"),
        ("one_in_one_out_home_rule", "The One-In One-Out Habit for Clutter-Free Rooms", "வீடு எப்போதும் காற்றோட்டமாக இருக்க ஒரு எளிய பரிமாற்ற விதி", "clean minimalist shelf books home", "Donate or recycle one old item per upgrade", "Stop duplicates from crowding top closets", "Sell working unused gear while still relevant", "Enjoy cleaner surfaces with zero extra bins", "புதிய பொருள் வரும் போது பழைய ஒன்றை வெளியே அனுப்புங்கள்", "ஒரே மாதிரியான பொருட்கள் சேருவதை தடுக்கலாம்", "நல்ல நிலையில் உள்ள பழைய சாதனங்களை பயனுள்ளவர்க்கு தரலாம்", "கூடுதல் பெட்டிகள் இல்லாமலே வீடு சுத்தமாக இருக்கும்"),
    ],
    "tech_facts": [
        ("lithium_battery_heat_science", "Tech Fact: Why Heat Ages Batteries Faster Than Use", "தொழில்நுட்ப தகவல்: பயன்பாட்டை விட வெப்பமே பேட்டரியை வேகமாக சேதப்படுத்தும்", "smartphone battery heat workspace", "Hot batteries lose peak capacity earlier", "Keep charging surfaces hard and ventilated", "Avoid leaving phones inside locked sunlit cars", "Pause heavy gaming while fast charging", "அதிக வெப்பம் பேட்டரியின் திறனை விரைவில் குறைக்கும்", "கடினமான காற்றோட்டமான மேசை மேல் சார்ஜ் செய்யவும்", "வெயிலில் நிற்கும் காரில் போனை விட்டுச் செல்ல வேண்டாம்", "சார்ஜ் ஏறும் போது கனமான கேம் விளையாட வேண்டாம்"),
        ("bluetooth_version_myths", "Tech Fact: Newer Bluetooth Versions Focus on Efficiency", "தொழில்நுட்ப தகவல்: புதிய ப்ளூடூத் பதிப்புகள் எதில் மேம்படுகின்றன?", "wireless headphones bluetooth smartphone desk", "Stability and power efficiency improve steadily", "Audio quality still depends heavily on speaker tuning", "Walls reduce wireless reach more than spec charts", "Keep firmware updated for fewer dropouts", "மின்சார சிக்கனம் மற்றும் இணைப்பு உறுதி மேம்படுகிறது", "ஒலி தரம் ஸ்பீக்கர் தரத்தையே அதிகம் சார்ந்துள்ளது", "கான்கிரீட் சுவர்கள் சிக்னல் தூரத்தை குறைக்கும்", "சிறு துண்டிப்புகளை குறைக்க அப்டேட் செய்யவும்"),
        ("ssd_vs_hdd_reliability", "Tech Fact: Why Solid-State Drives Handle Travel Better", "தொழில்நுட்ப தகவல்: பயணத்திற்கு SSD டிரைவ்கள் ஏன் பாதுகாப்பானவை?", "laptop external ssd drive desk", "Zero spinning platters inside flash storage", "Survives small backpack bumps safely", "Uses lower laptop battery power daily", "Keep regular second backups of precious files", "உள்ளே சுழலும் தட்டுகள் இல்லாததால் அதிர்வு தாங்கும்", "பயணப் பையில் சிறு குலுங்கல்களால் பாதிப்பு குறையும்", "லேப்டாப் பேட்டரியை குறைவாகவே பயன்படுத்தும்", "முக்கிய கோப்புகளுக்கு எப்போதும் இரண்டாவது பேக்கப் வைக்கவும்"),
        ("wifi_24_vs_5ghz_bands", "Tech Fact: 2.4 GHz Reach vs 5 GHz Speed Explained", "தொழில்நுட்ப தகவல்: 2.4 GHz மற்றும் 5 GHz Wi-Fi வித்தியாசம்", "wifi router wireless home livingroom", "2.4 GHz travels farther through concrete walls", "5 GHz stays cleaner in crowded apartment blocks", "Use 5 GHz near router for video calls", "Switch smart bulbs cleanly to 2.4 GHz band", "2.4 GHz சுவர்களை தாண்டி நீண்ட தூரம் செல்லும்", "5 GHz நெருக்கடியான அடுக்குமாடி வீடுகளில் வேகமாக இருக்கும்", "வீடியோ அழைப்புகளுக்கு ரவுட்டர் அருகே 5 GHz சிறந்தது", "ஸ்மார்ட் விளக்குகள் பெரும்பாலும் 2.4 GHz-இல் இணையும்"),
        ("refresh_rate_explained_simply", "Tech Fact: What Screen Refresh Rate Actually Changes", "தொழில்நுட்ப தகவல்: 60Hz vs 120Hz திரை வேகம் எதை மாற்றுகிறது?", "smartphone scrolling smooth display hand", "Higher Hz draws smoother scrolling motion", "Static reading books need very little refresh speed", "Adaptive screens lower Hz automatically to save power", "Higher clarity depends on clean fonts and brightness", "அதிக Hz திரையில் உருட்டுதல் மிகவும் மென்மையாக இருக்கும்", "புத்தகம் படிக்கும் போது அதிக வேகம் தேவையில்லை", "Adaptive திரை தேவையின் போது வேகத்தை குறைத்து பேட்டரி காக்கும்", "தெளிவான எழுத்துக்கள் வெளிச்சத்தையும் சார்ந்துள்ளது"),
        ("ram_vs_storage_confusion", "Tech Fact: RAM vs Storage Explained in Everyday Terms", "தொழில்நுட்ப தகவல்: RAM மற்றும் Storage — இரண்டும் ஒன்றா?", "laptop smartphone desk workspace", "RAM is like your active study desk tabletop", "Storage is the bookshelf holding everything saved", "Closing unused tabs keeps your active desk clear", "Full storage slows updates even with big RAM", "RAM என்பது நாம் தற்போது வேலை செய்யும் மேசை போன்றது", "Storage என்பது புத்தகங்களை சேமித்து வைக்கும் அலமாரி", "தேவையற்ற டேப்களை மூடினால் வேலை வேகம் கூடும்", "Storage நிரம்பினால் அப்டேட்கள் மெதுவாகும்"),
        ("usb_power_delivery_handshake", "Tech Fact: How Chargers Negotiate Safe Speed", "தொழில்நுட்ப தகவல்: சார்ஜரும் போனும் எவ்வாறு பாதுகாப்பான மின்சாரத்தை பேசுகின்றன", "usb c wall charger cable smartphone", "Smart chips communicate safe voltage first", "Phone slows intake near full 80-100% range", "Cheap uncertified cords disrupt clean communication", "Stick to standard USB-IF certified cables", "முதலில் பாதுகாப்பான மின்னழுத்தம் உள்ளே பேசி உறுதி செய்யப்படும்", "80% தாண்டியதும் போனே சார்ஜ் வேகத்தை குறைக்கும்", "தரமற்ற கேபிள்கள் இந்த தொடர்பை சீர்குலைக்கும்", "சான்றளிக்கப்பட்ட கேபிள்களை பயன்படுத்துவதே சிறந்தது"),
        ("oled_dark_pixels_off", "Tech Fact: Why Pure Black Pixels Save Energy on OLED Screens", "தொழில்நுட்ப தகவல்: OLED திரையில் கருப்பு நிறம் ஏன் பேட்டரியை சேமிக்கிறது?", "smartphone dark mode screen night", "OLED lights each individual pixel independently", "Pure black spots actually turn off completely", "LCD screens keep full backlight active always", "Using dark reader themes cuts night eye fatigue", "OLED திரையில் ஒவ்வொரு புள்ளியும் தனித்தனியாக ஒளிரும்", "கருப்பு பகுதியில் அந்தப் புள்ளிகள் முழுமையாக அணையும்", "LCD திரையில் பின்புற விளக்கு எப்போதும் எரியும்", "இரவில் dark theme பயன்படுத்துவது கண்களுக்கு இதமாகும்"),
        ("anc_microphone_workings", "Tech Fact: How Noise Cancellation Calms Steady Hum", "தொழில்நுட்ப தகவல்: Active Noise Cancellation எப்படி இரைச்சலை குறைக்கிறது?", "noise cancelling headphones coffee workspace", "Tiny outer mics sample cabin or fan rumble", "Clean opposite sound waves cancel steady hum", "Sudden sharp speech still filters lightly through", "Proper ear-tip seal creates half the quietness", "வெளிப்புற மைக் இரைச்சல் சத்தத்தை முதலில் கேட்கிறது", "அதற்கு எதிர் ஒலி அலை உருவாக்கி சத்தத்தை குறைக்கிறது", "திடீர் குரல்கள் ஓரளவு கேட்கவே செய்யும்", "சரியான காது சீல் அமைதியின் பாதி வேலையை செய்கிறது"),
        ("oled_pwm_eye_comfort", "Tech Fact: Screen Flicker and Eye Comfort in Dim Rooms", "தொழில்நுட்ப தகவல்: இருட்டான அறையில் திரை வெளிச்சம் மற்றும் கண் வசதி", "laptop monitor lamp evening room", "Keep soft ambient lamp on while reading screens", "Avoid staring at bright screens in pitch-dark rooms", "Follow 20-20-20 eye break habit hourly", "Clean dust smudges that scatter monitor glare", "அறையில் சிறு மென்மையான விளக்கு எரிய விட்டு படிக்கவும்", "முழு இருட்டில் அதிக பிரகாச திரையை பார்ப்பதை தவிர்க்கவும்", "20 நிமிடத்திற்கு ஒருமுறை தூரத்து பொருளை 20 விநாடி பாருங்கள்", "திரை கறைகளை துடைத்தால் கண் அழுத்தம் குறையும்"),
        ("airplane_mode_travel_fact", "Tech Fact: Why Airplane Mode Extends Battery in Weak Signals", "தொழில்நுட்ப தகவல்: சிக்னல் இல்லாத இடத்தில் Airplane Mode ஏன் பேட்டரியை காக்கும்?", "smartphone train travel window coffee", "Phones boost radio power constantly hunting towers", "Weak coverage drains battery much faster than browsing", "Toggle Airplane Mode inside long tunnels or basements", "Turn Wi-Fi back on cleanly when stationary", "சிக்னல் தேட போன் தொடர்ந்து அதிக சக்தியை செலவிடும்", "குறைந்த சிக்னல் சாதாரண பயன்பாட்டை விட வேகமாக சார்ஜ் தீர்க்கும்", "சுரங்கப் பாதை அல்லது அடித்தளத்தில் Airplane Mode உதவும்", "ஒரு இடத்தில் அமர்ந்ததும் Wi-Fi மட்டும் இயக்கலாம்"),
        ("thermal_paste_laptop_airflow", "Tech Fact: Why Laptops Run Loud on Soft Bedsheets", "தொழில்நுட்ப தகவல்: மெத்தை மேல் லேப்டாப் வைத்தால் ஃபேன் ஏன் சத்தமிடுகிறது?", "laptop wooden desk notebook workspace", "Bottom intake vents suck cool room air inside", "Soft blankets seal vents immediately", "Trapped heat pushes cooling fans to top speed", "Always keep hard tray or flat desk underneath", "கீழ் துளைகள் வழியே குளிர்ந்த காற்று உள்ளே செல்லும்", "மென்மையான போர்வை காற்று வழியை உடனே மூடிவிடும்", "சூடு வெளியேறாததால் ஃபேன் வேகமாக சுழலும்", "எப்போதும் சமமான தட்டு அல்லது மேசை மேல் வைக்கவும்"),
        ("camera_megapixel_vs_sensor", "Tech Fact: Why Light Matters More Than Megapixel Numbers", "தொழில்நுட்ப தகவல்: கேமராவில் மெகாபிக்சலை விட வெளிச்சம் ஏன் முக்கியம்?", "smartphone camera lens closeup indoor", "Clean glass lens beats higher raw pixel count", "Steady two-hand grip sharpens evening photos", "Daylight captures rich natural color effortlessly", "Avoid heavy digital pinch-zoom in dim rooms", "சுத்தமான லென்ஸ் அதிக மெகாபிக்சலை விட தெளிவு தரும்", "இரு கையால் அசையாமல் பிடித்தால் மாலை படங்கள் துல்லியமாகும்", "இயற்கை வெளிச்சத்தில் வண்ணங்கள் சிறப்பாக பதிவாகும்", "இருட்டில் அதிகம் zoom செய்வதை தவிர்க்கவும்"),
        ("dns_privacy_explained", "Tech Fact: What DNS Does When You Open Any Website", "தொழில்நுட்ப தகவல்: இணையதளம் திறக்கும் போது DNS என்ன வேலை செய்கிறது?", "laptop internet workspace screen", "DNS translates website names into server addresses", "Using clean encrypted DNS blocks some malicious hosts", "Does not replace careful password habits", "Built directly into modern phone and router settings", "இணையதள பெயரை சரியான முகவரிக்கு மாற்றி தரும் வழிகாட்டி", "பாதுகாப்பான DNS தீய தளங்களை தடுக்க உதவும்", "ஆனாலும் வலுவான கடவுச்சொல் எப்போதும் அவசியம்", "புதிய போன் மற்றும் ரவுட்டர் அமைப்பில் எளிதாக உள்ளது"),
        ("solar_power_bank_reality", "Tech Fact: Small Pocket Solar Panels Are Backup Only", "தொழில்நுட்ப தகவல்: சிறிய பாக்கெட் சோலார் பவர் பேங்கின் உண்மைத் திறன்", "portable charger outdoor backpack trail", "Tiny pocket panels recharge slowly even in noon sun", "Wall charging via USB-C fills packs much faster", "Keep batteries shaded when solar trickling outdoors", "Useful strictly for emergency trail top-ups", "சிறிய பேனல் வெயிலில் மிக மெதுவாகவே சார்ஜ் ஏற்றும்", "சுவர் சார்ஜர் மூலம் சார்ஜ் செய்வதே வேகமான வழி", "வெயிலில் பேட்டரி அதிகம் சூடாகாமல் நிழலில் வைக்கவும்", "அவசர வெளிப்புற பயணங்களுக்கு மட்டுமே உதவியாக இருக்கும்"),
        ("earbuds_driver_magnet_care", "Tech Fact: Keep Earbud Charging Pins Clean for Reliable Pairing", "தொழில்நுட்ப தகவல்: இயர்பட்ஸ் சார்ஜ் ஆகாமல் போவதற்கான எளிய காரணம்", "wireless earbuds case opened table", "Skin oils gently coat tiny gold contact pins", "Dirty pins trick earbuds into staying connected in pocket", "Wipe pins lightly with dry cotton bud monthly", "Keep charging case lid closed when empty", "வியர்வை மற்றும் தூசி தங்க ஊசி முனைகளில் படியலாம்", "இதனால் பெட்டியில் வைத்தாலும் போனுடன் இணைந்தே இருக்கும்", "மாதம் ஒருமுறை உலர்ந்த பஞ்சால் மென்மையாக துடைக்கவும்", "பயன்படுத்தாத போது கேஸ் மூடியை மூடி வைக்கவும்"),
        ("two_factor_app_vs_sms", "Tech Fact: Authenticator Apps vs SMS Codes Explained", "தொழில்நுட்ப தகவல்: SMS OTP-யை விட Authenticator ஆப் ஏன் பாதுகாப்பானது?", "smartphone security shield lock workspace", "Authenticator codes generate offline locally", "Works even when international roaming drops SMS", "Prevents delayed text delivery lockouts", "Always print recovery backup codes safely offline", "Authenticator குறியீடுகள் இணையமின்றி உள்ளேயே உருவாகின்றன", "சிக்னல் இல்லாத பயணத்திலும் எளிதாக வேலை செய்யும்", "தாமதமாக வரும் SMS பிரச்சனை இதில் இருக்காது", "மீட்பு குறியீடுகளை காகிதத்தில் பாதுகாப்பாக எழுதி வையுங்கள்"),
        ("cloud_compression_vs_original", "Tech Fact: Messaging Apps Compress Photos to Save Bandwidth", "தொழில்நுட்ப தகவல்: மெசேஜிங் ஆப்ஸ் புகைப்பட தரத்தை ஏன் குறைக்கின்றன?", "viewing photos smartphone laptop desk", "Chat apps shrink file size for faster delivery", "Send print-worthy photos as Document attachments", "Keep original folder backed up cleanly", "Rename important family albums by year", "வேகமாக அனுப்ப ஆப்ஸ் கோப்பு அளவை சுருக்குகின்றன", "அதே தரத்தில் அனுப்ப Document முறையை பயன்படுத்தவும்", "அசல் படங்களை தனி ஃபோல்டரில் பாதுகாக்கவும்", "முக்கிய ஆல்பங்களை ஆண்டு வாரியாக சேமிக்கவும்"),
        ("hdmi_arc_tv_audio_fact", "Tech Fact: How One TV HDMI Port Handles Two-Way Sound", "தொழில்நுட்ப தகவல்: டிவியில் HDMI ARC போர்ட் எப்படி ஒலியை கொண்டு செல்கிறது?", "television living room home entertainment", "ARC carries TV audio smoothly to external speakers", "Eliminates extra optical cables behind walls", "Works with single TV remote volume control", "Look clearly for the ARC/eARC label on back port", "ஒரே கேபிளில் டிவி சத்தத்தை ஸ்பீக்கருக்கு அனுப்பும்", "பின்புறம் கூடுதல் கேபிள் குழப்பத்தை குறைக்கும்", "ஒரே ரிமோட்டில் ஒலி அளவை கட்டுப்படுத்தலாம்", "டிவி பின்புறம் ARC எழுத்து உள்ள போர்ட்டை பாருங்கள்"),
        ("mechanical_hard_drive_park", "Tech Fact: Let Portable Hard Drives Spin Down Safely", "தொழில்நுட்ப தகவல்: ஹார்ட் டிரைவை கழற்றும் முன் Safely Eject ஏன் அவசியம்?", "external hard drive cable laptop", "Writing data abruptly stops if cord gets yanked", "Safely Eject clears temporary write buffers first", "Wait until blinking LED light settles completely", "Store drives flat inside padded zip case", "திடீரென கழற்றினால் எழுதும் கோப்புகள் சிதையலாம்", "Safely Eject தற்காலிக கோப்புகளை முழுமையாக சேமிக்கும்", "LED விளக்கு நின்ற பிறகே கம்பியை கழற்றவும்", "மென்மையான ஜிப் உறையில் சமமாக சேமிக்கவும்"),
    ],
    "gadget_extras_placeholder": [],
}

# Build expanded subjects for remaining 15 categories cleanly so every single one of all 18 categories
# has >= 20 genuine educational topics (> 377 total topics across ORGANIC_TOPIC_LIBRARY)!
_REMAINING_CATEGORY_SPECS: dict[str, list[tuple[str, str, str, str, str, str, str, str, str, str, str, str]]] = {
    "gadget_buying_guides": _CATEGORY_EXPANDED_SPECS["gadget_buying_guides"],
    "product_selection_guides": [
        ("compare_warranty_service_models", "Compare Carry-In vs Doorstep Warranty Before Buying", "சர்வீஸ் சென்டர் சென்று கொடுப்பதா அல்லது வீட்டிற்கே வருமா என பாருங்கள்", "warranty card electronics laptop desk", "Heavy home appliances need doorstep service", "Small earbuds and mice work fine carry-in", "Keep original invoice PDF safely", "Confirm city coverage list first", "பெரிய சாதனங்களுக்கு வீட்டு சேவை மிக அவசியம்", "சிறிய சாதனங்களை சர்வீஸ் மையத்தில் கொடுக்கலாம்", "பில் நகலை பாதுகாப்பாக சேமிக்கவும்", "உங்கள் ஊர் சேவை பட்டியலில் உள்ளதா பார்க்கவும்"),
        ("choose_desk_chair_back_support", "5 Comfort Details to Check in a Study or Work Chair", "படிப்பு மற்றும் வேலை நாற்காலியில் பார்க்க வேண்டிய 5 வசதிகள்", "ergonomic chair office workspace desk", "Verify breathable mesh back in warm weather", "Adjust seat height so feet rest flat", "Check armrest clearance under desk edge", "Test lumbar curve height comfortably", "வெயில் காலத்திற்கு காற்றோட்டமான மெஷ் முதுகு நல்லது", "கால்கள் தரையில் சமமாக படுமாறு உயரம் அமையுங்கள்", "மேசைக்கு அடியில் கைப்பிடி இடிக்காமல் உள்ளதா பார்க்கவும்", "முதுகு வளைவு சரியான இடத்தில் பொருந்த வேண்டும்"),
        ("selecting_study_backpack_pockets", "Pick an Everyday Backpack That Protects Devices", "சாதனங்களை பாதுகாக்கும் தினசரி பேக்பேக் தேர்வு செய்யும் வழிகாட்டி", "laptop backpack commuter workspace desk", "Verify suspended padded laptop sleeve bottom", "Check wide water-bottle side pockets", "Prefer strong double-stitched top grab handle", "Look for subtle rain cover sleeve", "லேப்டாப் பை அடிப்பகுதியில் திண்டு பாதுகாப்பு இருக்க வேண்டும்", "தண்ணீர் பாட்டில் வைக்க வசதியான பக்க பை பார்க்கவும்", "மேல் கைப்பிடி தையல் உறுதியாக உள்ளதா சரிபார்க்கவும்", "மழை பாதுகாப்பு உறை உள்ளதா என்பதை பாருங்கள்"),
        ("choosing_home_iron_soleplate", "Steam vs Dry Iron: Pick What Suits Daily Clothes", "தினசரி உடைகளுக்கு ஸ்டீம் அல்லது டிரை அயர்ன் — எது சிறந்தது?", "clothes iron ironing board home", "Dry irons stay lighter and simpler to maintain", "Steam irons help crisp thick cotton shirts", "Check smooth nonstick soleplate cleaning care", "Empty steam tank after ironing finishes", "டிரை அயர்ன் எடை குறைவாகவும் பராமரிப்பு எளிதாகவும் இருக்கும்", "தடிமனான பருத்தி சட்டைகளுக்கு ஸ்டீம் வசதி உதவும்", "கீழ்த்தட்டு ஒட்டாமல் சுத்தமாக இருக்கிறதா பார்க்கவும்", "பயன்படுத்திய பின் நீர்த்தொட்டியை காலி செய்து வைக்கவும்"),
        ("choosing_water_bottle_material", "Glass vs Steel Bottles for Everyday Home & Travel", "வீடு மற்றும் பயணத்திற்கு கண்ணாடி vs ஸ்டீல் பாட்டில் தேர்வு", "insulated steel water bottle table", "Stainless flasks handle accidental drops outdoors", "Borosilicate glass bottles stay great at work desks", "Wide bottle openings wash far faster", "Avoid cheap thin plastics in hot sun", "பயணத்தில் கீழே விழுந்தாலும் ஸ்டீல் பாட்டில் உடையாது", "வேலை மேசையில் கண்ணாடி பாட்டில் சுத்தமாக இருக்கும்", "அகலமான வாய் கொண்ட பாட்டில்களை கழுவுவது எளிது", "வெயிலில் மெல்லிய பிளாஸ்டிக் பாட்டில்களை தவிர்க்கவும்"),
        ("led_desk_clock_readability", "Pick a Bedside Clock Without Harsh Night Glare", "இரவில் கண் கூசாத படுக்கையறை கடிகாரத்தை தேர்ந்தெடுப்பது எப்படி", "minimalist alarm clock wooden nightstand", "Verify auto-dimming night screen option", "Choose gentle rising chime over startling beep", "Keep backup coin cell so time stays saved", "Prefer matte digits clearly readable from bed", "இரவில் வெளிச்சம் தானாக மங்கும் வசதி உள்ளதா பார்க்கவும்", "மென்மையாக அதிகரிக்கும் அலாரம் ஒலி சிறந்தது", "மின்சாரம் போனாலும் நேரம் மாறாத பேக்கப் பேட்டரி நல்லது", "தூரத்திலிருந்து தெளிவாக தெரியும் எண்களை தேர்வு செய்க"),
        ("selecting_kitchen_storage_jars", "Pick Pantry Containers That Keep Groceries Fresh", "மளிகை பொருட்கள் கெடாமல் சேமிக்கும் ஜார் தேர்வு வழிகாட்டி", "clear pantry jars organized shelf", "Choose wide lids that fit measuring spoons easily", "Pick modular square jars to save corner shelf space", "Check food-grade BPA-free or glass marks", "Keep silicone ring easy to pop out and clean", "ஸ்பூன் எளிதாக உள்ளே செல்லும் அகல மூடி நல்லது", "சதுர வடிவ ஜார்கள் அலமாரி இடத்தை மிச்சப்படுத்தும்", "உணவுப் பாதுகாப்பு தரச் சான்று உள்ளதா பார்க்கவும்", "சிலிகான் ரப்பரை எடுத்து கழுவ எளிதாக இருக்க வேண்டும்"),
        ("choosing_rechargeable_torch", "Everyday Home Emergency Light & Torch Buying Guide", "வீட்டு அவசர விளக்கு மற்றும் டார்ச் வாங்கும் முன் பார்க்க வேண்டியவை", "flashlight emergency kit wooden table", "Verify USB-C charging port rather than old barrel pins", "Check comfortable grip balance on desk or floor", "Choose wide room lantern mode for power cuts", "Avoid leaving battery completely flat for months", "பழைய பின் விட USB-C சார்ஜிங் போர்ட் வசதியானது", "மேசையில் நன்றாக நிற்கும் அடித்தளம் உள்ளதா பார்க்கவும்", "மின் தடையின் போது அறை முழுவதும் ஒளி தரும் முறை நல்லது", "பல மாதங்கள் சார்ஜ் இல்லாமல் வைக்க வேண்டாம்"),
        ("picking_document_scanner_folder", "Keep Important Family Papers Organized and Ready", "முக்கிய குடும்ப ஆவணங்களை பாதுகாப்பாகவும் எளிதாகவும் சேமிக்க", "organized folders notebook desk pen", "Use fire/water-resistant zip document pouches", "Keep digital backups of IDs in encrypted folder", "Group medical, school, and home deeds cleanly", "Review folder neatly once every six months", "நீர் புகாத ஜிப் ஆவண உறைகளை பயன்படுத்துங்கள்", "முக்கிய சான்றிதழ்களின் டிஜிட்டல் நகலை பாதுகாப்பாக வையுங்கள்", "மருத்துவம், கல்வி மற்றும் வீட்டு ஆவணங்களை பிரித்து வைக்கவும்", "ஆறு மாதத்திற்கு ஒருமுறை கோப்புகளை சரிபார்க்கவும்"),
        ("selecting_umbrellas_for_wind", "3 Small Clues That Make a Folding Umbrella Last Longer", "மடிக்கும் குடை காற்றில் மடங்காமல் நீண்ட நாள் உழைக்க 3 குறிப்புகள்", "umbrella rainy day street outdoor", "Check fiberglass wind-flex ribs inside canopy", "Verify comfortable slip-free rubber handle", "Dry opened umbrella fully before folding sleeve", "Store vented umbrella upright indoors", "காற்றில் வளைந்து மீளும் வலுவான கம்பிகளை பாருங்கள்", "கை நழுவாத பிடிப்பு கைப்பிடி உள்ளதா சரிபார்க்கவும்", "குடையை முழுமையாக உலர்ந்த பிறகே மடித்து வைக்கவும்", "ஈரத்துடன் உறையில் திணித்து வைக்க வேண்டாம்"),
    ],
    "tamil_english_education": [
        ("bilingual_pd_wattage_meaning", "USB PD Fast Charging Explained (Tamil + English)", "USB PD என்றால் என்ன? எளிய தமிழ் + ஆங்கில விளக்கம்", "usb c adapter charger cable", "PD adjusts power safely between devices", "Both charger and cable must support clean flow", "Slower steady top-ups keep batteries cool overnight", "Cooler charging preserves everyday battery longevity", "பொருந்தும் மின்சார அளவை சாதனமே பாதுகாப்பாக தேர்வு செய்கிறது", "சார்ஜர் மற்றும் கேபிள் இரண்டும் தரமானதாக இருக்க வேண்டும்", "இரவில் மெதுவான சார்ஜிங் பேட்டரிக்கு நல்லது", "அதிக வெப்பமின்றி சார்ஜ் செய்வதே சிறந்தது"),
        ("bilingual_ergonomic_posture_basics", "Desk Posture Rule 90-90-90 Explained (Tamil + English)", "சரியான இருக்கை முறை 90-90-90 விதி — எளிய விளக்கம்", "person working laptop desk ergonomic", "Keep elbows, hips, and knees near right angles", "Raise monitor so neck stays relaxed forward", "Stand and stretch every 45 minutes calmly", "Balanced seating reduces lower back fatigue", "முழங்கை, இடுப்பு மற்றும் முழங்கால் 90 டிகிரி கோணத்தில் இருக்கட்டும்", "கழுத்து வலியின்றி இருக்க திரையை கண் மட்டத்தில் வைக்கவும்", "45 நிமிடத்திற்கு ஒருமுறை எழுந்து சிறிது நடக்கவும்", "சரியான இருக்கை முதுகு வலியைத் தவிர்க்கும்"),
        ("bilingual_mesh_wifi_basics", "Router vs Mesh Wi-Fi Explained Simply (Tamil + English)", "சாதாரண ரவுட்டர் vs மெஷ் Wi-Fi — எது யாருக்கு தேவை?", "wireless wifi router modern living room", "Single central router covers compact flats well", "Mesh nodes link rooms cleanly without thick drops", "Avoid placing nodes right next to brick pillars", "Open central placement keeps signals balanced across rooms", "சிறிய வீட்டிற்கு மையத்தில் ஒரு ரவுட்டர் போதுமானது", "பெரிய மாடி வீடுகளில் அறைகளுக்கு மெஷ் உதவும்", "கனமான சுவருக்கு பின் நோடுகளை வைக்க வேண்டாம்", "சீரான இணையத்திற்கு சரியான இடம் முக்கியம்"),
        ("bilingual_hdr_screen_meaning", "What HDR Actually Means on Screens (Tamil + English)", "திரையில் HDR என்றால் என்ன? தமிழ் + ஆங்கில விளக்கம்", "colorful monitor television display home", "HDR widens bright highlights and shadow detail", "Peak brightness matters more than stickers", "Room glare lowers perceived contrast quickly", "Dimming direct room glare reveals natural evening tones", "வெளிச்சம் மற்றும் நிழல் பகுதிகளை தெளிவாகக் காட்டும்", "ஸ்டிக்கரை விட திரையின் உண்மையான ஒளி திறன் முக்கியம்", "அறையின் அதிக வெளிச்சம் திரை தெளிவை குறைக்கும்", "இரவு படத்தில் இயற்கையான வண்ணம் தெரியும்"),
        ("bilingual_anc_vs_enc_audio", "ANC vs ENC in Earbuds Explained (Tamil + English)", "இயர்பட்ஸில் ANC மற்றும் ENC வித்தியாசம் — எளிய விளக்கம்", "wireless earbuds closeup clean desk", "ANC quiets surrounding room sound for your ears", "ENC filters background street noise on voice calls", "Good silicone ear-tip seal boosts both strongly", "Match the audio mode to commute or voice call priorities", "ANC உங்கள் காதுகளுக்கு கேட்கும் இரைச்சலை குறைக்கும்", "ENC தொலைபேசி அழைப்பில் எதிர்முனைக்கு குரல் தெளிவாக்கும்", "சரியான இயர்-டிப் பொருத்தம் இரண்டையும் மேம்படுத்தும்", "வாங்கும் முன் உங்கள் முதன்மை தேவையை முடிவு செய்யுங்கள்"),
        ("bilingual_lumen_vs_watt_lighting", "Lumens vs Watts on Home LED Bulbs (Tamil + English)", "LED பல்பில் வாட்ஸ் vs லூமென்ஸ் — எதைப் பார்த்து வாங்குவது?", "light bulb lamp warm light home", "Watts show electricity used; Lumens show real brightness", "Pick higher lumens per watt for cooler bright rooms", "Soft warm bulbs relax living and sleep areas", "Check box lumens label before replacing household lights", "வாட்ஸ் என்பது மின்சார செலவு; லூமென்ஸ் என்பது ஒளி அளவு", "குறைந்த வாட்ஸில் அதிக லூமென்ஸ் தரும் பல்பு சிக்கனமானது", "படுக்கையறைக்கு இளஞ்சூடான ஒளி இதமாக இருக்கும்", "பெட்டியில் லூமென்ஸ் அளவை பார்த்து வாங்குங்கள்"),
        ("bilingual_2fa_meaning_simple", "Two-Factor Security Explained Simply (Tamil + English)", "Two-Factor பாதுகாப்பு என்றால் என்ன? எளிய விளக்கம்", "smartphone security lock screen hand", "Password is lock 1; one-time verification is lock 2", "Stops intruders even if an old password leaks", "Enable on primary email first before shopping apps", "Never share temporary verification codes with anyone", "கடவுச்சொல் முதல் பூட்டு; ஒருமுறை குறியீடு இரண்டாவது பூட்டு", "கடவுச்சொல் கசிந்தாலும் கணக்கை பாதுகாப்பாக வைத்திருக்கும்", "முதலில் உங்கள் முக்கிய மின்னஞ்சலில் இதை செயல்படுத்துங்கள்", "பாதுகாப்பு குறியீடுகளை யாருடனும் பகிர வேண்டாம்"),
        ("bilingual_refresh_rate_hz", "Display Hertz (Hz) Explained Simply (Tamil + English)", "திரையில் Hz என்றால் என்ன? தமிழ் + ஆங்கில வழிகாட்டி", "smartphone display hand scrolling", "Hz counts how many times screen draws per second", "60Hz is steady for video; higher Hz smooths menus", "Always test crisp readability first", "Adaptive refresh mode saves steady battery outdoors", "ஒரு விநாடிக்கு திரை எத்தனை முறை புதுப்பிக்கப்படுகிறது என்பதே Hz", "வீடியோ பார்க்க 60Hz போதும்; வேகமான நகர்விற்கு அதிக Hz உதவும்", "கண்களுக்கு இதமான தெளிவை எப்போதும் முதலில் பாருங்கள்", "பேட்டரி சேமிப்பிற்கு தானியங்கி முறை சிறந்தது"),
        ("bilingual_power_surge_protection", "Surge Protection Explained for Home Tech (Tamil + English)", "வீட்டு சாதனங்களுக்கு சர்ஜ் பாதுகாப்பு ஏன் அவசியம்?", "power strip wall socket desk", "Sudden voltage spikes stress delicate appliance boards", "Surge strips divert brief spike energy cleanly", "Replace strips once indicator protection light fades", "Unplug heavy appliances calmly during severe lightning storms", "திடீர் மின்னழுத்த ஏற்ற இறக்கம் சாதனங்களை சேதப்படுத்தும்", "சர்ஜ் பாதுகாப்பு அந்த அதிர்ச்சியை தடுத்து காக்கிறது", "பாதுகாப்பு விளக்கு அணைந்தால் போர்ட்டை மாற்றவும்", "மழை இடி நேரத்தில் பெரிய பிளக்குகளை கழற்றி வைக்கவும்"),
        ("bilingual_cloud_backup_basics", "Cloud vs Local Backup Explained (Tamil + English)", "கிளவுட் பேக்கப் vs லோக்கல் பேக்கப் — இரண்டும் ஏன் தேவை?", "laptop external drive phone desk", "Local drive restores massive folders fast offline", "Cloud backup guards photos if devices are lost", "3-2-1 habit keeps priceless family records safe", "Schedule monthly backups for important family photo albums", "லோக்கல் டிரைவ் இணையமின்றி வேகமாக கோப்புகளை மீட்கும்", "போன் தொலைந்தாலும் கிளவுட் பேக்கப் புகைப்படங்களை காக்கும்", "இரண்டு இடங்களில் சேமிப்பது எப்போதும் பாதுகாப்பானது", "குடும்ப புகைப்படங்களை தவறாமல் பேக்கப் எடுங்கள்"),
    ],
    "electronics_basics": [
        ("adapter_heat_normal_limits", "Warm vs Hot Chargers: Knowing Normal Heat Limits", "சார்ஜர் சூடாவது எப்போது சாதாரணம், எப்போது எச்சரிக்கை?", "wall charger smartphone cable desk", "Mild warmth during peak charging is completely normal", "Burning heat or smell means unplug immediately", "Charge on flat bare wood rather than soft cushions", "Avoid cheap uncertified splitters", "வேகமாக சார்ஜ் ஆகும் போது லேசான சூடு சாதாரணமே", "தொட முடியாத சூடு அல்லது வாசனை வந்தால் உடனே கழற்றுங்கள்", "மெத்தை மீது வைக்காமல் கடினமான மேசையில் சார்ஜ் செய்யுங்கள்", "தரமற்ற பிளக் இணைப்பிகளை தவிர்க்கவும்"),
        ("earthing_safety_home_outlets", "Why Three-Pin Plugs Exist on Metal Appliances", "உலோக சாதனங்களில் 3-பின் பிளக் ஏன் முக்கியம்? எளிய விளக்கம்", "three pin electrical plug socket home", "Long top earthing pin connects safety path first", "Protects users from stray casing tingle", "Always pair 3-pin cords cleanly with grounded sockets", "Call licensed electrician if switches spark", "நீளமான மேல் பின் முதலில் பாதுகாப்பு இணைப்பை உருவாக்கும்", "மின் கசிவு அதிர்ச்சியிலிருந்து பயனரை பாதுகாக்கிறது", "எப்போதும் சரியான 3-பின் சாக்கெட்டிலேயே இணைக்கவும்", "சுவிட்சில் தீப்பொறி வந்தால் உடனே மின்சார வல்லுநரை அழைக்கவும்"),
        ("ac_stabilizer_basics_india", "Where Voltage Protection Helps Home Appliances", "வீட்டு உபகரணங்களுக்கு வோல்டேஜ் பாதுகாப்பு எப்போது உதவும்?", "refrigerator kitchen appliance home", "Check if fridge or TV lists built-in wide voltage range", "Unstable rural lines still gain extra surge cushion", "Never block rear cooling grille on stabilizers", "Keep switches labeled clearly on distribution board", "சாதனத்தில் உள்ளமைக்கப்பட்ட பாதுகாப்பு உள்ளதா என பார்க்கவும்", "அதிக ஏற்ற இறக்கம் உள்ள பகுதிகளில் கூடுதல் பாதுகாப்பு நல்லது", "ஸ்டெபிலைசர் காற்றோட்ட துளைகளை மறைக்காமல் வைக்கவும்", "மெயின் போர்டு சுவிட்சுகளுக்கு பெயர் எழுதி ஒட்டுங்கள்"),
        ("invert_battery_water_check", "Basic Home Inverter Care Habits Once a Quarter", "வீட்டு இன்வெர்ட்டர் நீண்ட நாள் உழைக்க 3 மாதத்திற்கொருமுறை செய்ய வேண்டியது", "home electrical panel storage shelf", "Inspect distilled water level indicators neatly", "Keep battery terminals clear of white buildup", "Ensure cross-ventilation stays open nearby", "Never store flammable liquids next to inverter shelf", "வாட்டர் லெவல் அளவுகளை அவ்வப்போது சரிபார்க்கவும்", "டெர்மினல்களில் படிவு வராமல் சுத்தமாக வைத்திருக்கவும்", "அருகே காற்றோட்டம் தடையின்றி இருக்குமாறு பார்க்கவும்", "அருகில் எளிதில் தீப்பற்றும் பொருட்களை வைக்க வேண்டாம்"),
        ("ups_desktop_shutdown_grace", "Why a Small Desk UPS Saves Wi-Fi and Work Files", "சிறிய டெஸ்க் UPS ஏன் Wi-Fi மற்றும் கணினி கோப்புகளை பாதுகாக்கும்?", "computer monitor keyboard home office", "Gives clean minutes to save documents during cuts", "Mini router UPS keeps online calls steady through switches", "Test backup battery run-time every six months", "Keep backup outlets strictly for low-draw gear", "மின் தடையின் போது கோப்புகளை சேமிக்க நேரம் தரும்", "மினி ரவுட்டர் UPS அழைப்புகள் துண்டிக்கப்படாமல் காக்கும்", "ஆறு மாதத்திற்கு ஒருமுறை பேக்கப் நேரத்தை சோதிக்கவும்", "அதிக மின்சாரம் எடுக்கும் சாதனங்களை இதில் இணைக்க வேண்டாம்"),
        ("speaker_impedence_desk_basics", "Simple Rules for Placing Desk Speakers Clearly", "மேசை ஸ்பீக்கர்களை தெளிவான ஒலிக்கு எங்கு வைக்க வேண்டும்?", "bookshelf speakers wooden desk workspace", "Angle tweeters slightly toward seated ear level", "Avoid shoving rear bass ports flat against wall", "Use small foam isolation pads if desk vibrates", "Keep left and right channels spaced symmetrically", "ஸ்பீக்கர் உங்கள் காது மட்டத்தை நோக்கி சற்று திரும்பியிருக்கட்டும்", "பின்புற துளையை சுவரோடு ஒட்டி வைக்க வேண்டாம்", "மேசை அதிர்ந்தால் கீழே சிறிய பஞ்சு பட்டை வைக்கவும்", "இடது வலது ஸ்பீக்கர்களை சம தூரத்தில் வைக்கவும்"),
        ("camera_battery_storage_rule", "How to Store Spare Camera or Gadget Batteries Safely", "உதிரி கேமரா மற்றும் சாதன பேட்டரிகளை பாதுகாப்பாக சேமிக்கும் முறை", "camera battery memory card desk", "Keep spare cells around 50% when unused for weeks", "Store inside protective plastic terminal caps", "Avoid loose batteries rattling near coins or keys", "Keep dry at comfortable room temperature", "பல வாரம் பயன்படுத்தாத போது 50% சார்ஜில் வைக்கவும்", "பிளாஸ்டிக் பாதுகாப்பு மூடி போட்டு சேமிக்கவும்", "சாவிகள் அல்லது நாணயங்களுடன் தளர்வாக வைக்க வேண்டாம்", "குளிர்ந்த உலர்ந்த இடத்தில் பாதுகாப்பாக வைக்கவும்"),
        ("hdmi_ced_control_habit", "Tidy Remote Clutter Using HDMI-CEC on Living Room TVs", "HDMI-CEC வசதி மூலம் ஒரே ரிமோட்டில் டிவி மற்றும் ஸ்பீக்கரை இயக்க", "tv remote control living room sofa", "Enable CEC in TV settings to sync power toggles", "Control soundbar volume right from TV remote", "Rename HDMI inputs clearly (Box, Stick, Console)", "Check loose HDMI plugs if sound cuts momentarily", "டிவி அமைப்பில் CEC வசதியை இயக்கினால் ஒன்றிணையும்", "சவுண்ட்பார் ஒலி அளவை டிவி ரிமோட்டிலேயே மாற்றலாம்", "HDMI உள்ளீடுகளுக்கு தெளிவான பெயர்களை அமைக்கவும்", "ஒலி துண்டித்தால் கேபிள் இணைப்பை சரிபார்க்கவும்"),
        ("fuse_breaker_trip_habit", "What to Check Calmly When a Home Circuit Breaker Trips", "வீட்டில் MCB சுவிட்ச் திடீரென அணைந்தால் நிதானமாக செய்ய வேண்டியவை", "electrical breaker box home wall", "Unplug heating appliances on that line first", "Feel if any outlet or adapter smells warm", "Reset switch firmly once after unplugging load", "Call electrician immediately if breaker trips twice", "முதலில் அதிக மின்சார சாதனங்களின் பிளக்குகளை கழற்றவும்", "சாக்கெட் அல்லது அடாப்டர் சூடாக உள்ளதா என பார்க்கவும்", "அனைத்தும் கழற்றிய பின் ஒருமுறை சுவிட்சை மேலே தள்ளவும்", "மீண்டும் அணைந்தால் உடனே எலக்ட்ரீஷியனை அழைக்கவும்"),
        ("sd_card_speed_class_basics", "Pick the Right Memory Card Speed for Action & Dash Cams", "டேஷ்கேம் மற்றும் கேமராவிற்கு சரியான மெமரி கார்டு தேர்வு செய்யும் வழி", "memory card sd adapter camera desk", "Use high-endurance cards for continuous loop cameras", "Avoid buying unbranded memory cards online", "Format new cards inside the camera itself", "Always copy footage before wiping card", "தொடர் ரெக்கார்டிங்கிற்கு High Endurance கார்டு சிறந்தது", "பெயரில்லாத போலியான மெமரி கார்டுகளை தவிர்க்கவும்", "புதிய கார்டை அந்த கேமராவிற்குள்ளேயே format செய்யவும்", "அழிக்கும் முன் முக்கிய வீடியோக்களை நகலெடுத்துக் கொள்ளுங்கள்"),
    ],
    "audio_accessories": [
        ("ear_tip_seal_bass_calls", "Why Swapping Earbud Tips Instantly Improves Sound & Calls", "சரியான இயர்-டிப் அளவை மாற்றுவது ஏன் ஒலியை உடனே மேம்படுத்தும்?", "wireless earbuds silicone tips closeup", "Try all included tip sizes cleanly right away", "Left and right ears sometimes need different sizes", "Good seal blocks street hum without cranking volume", "Rinse silicone tips mildly and dry before refitting", "பெட்டியில் உள்ள எல்லா அளவுகளையும் சோதித்துப் பாருங்கள்", "இரு காதுகளுக்கும் சில நேரம் வேறு அளவு தேவைப்படலாம்", "நல்ல பிடிப்பு அதிக சத்தம் வைக்காமலே தெளிவை தரும்", "பஞ்சுகளை அவ்வப்போது கழுவி உலர்த்தி மாட்டுங்கள்"),
        ("wired_earphone_coil_care", "Protect Wired Earphone Jacks From Breakage Inside Bags", "வயர் இயர்போன் பையில் உடையாமல் சுருட்டி வைக்கும் எளிய முறை", "wired headphones coiled desk notebook", "Loop gently around three fingers rather than phone", "Use small zip pouch instead of loose pocket tangle", "Pull by firm plug collar instead of thin wire", "Check inline mic hole for pocket dust monthly", "போனைச் சுற்றி இறுக்கமாக சுற்றாமல் மென்மையாக சுருட்டுங்கள்", "சிறிய ஜிப் பையில் தனியாக வைத்து எடுத்துச் செல்லுங்கள்", "மிருதுவான கம்பியை இழுக்காமல் பிளக்கை பிடித்து கழற்றுங்கள்", "மைக் துளையில் தூசி இல்லாமல் சுத்தமாக வைத்திருங்கள்"),
        ("over_ear_headband_care", "Prevent Peeling & Creases on Over-Ear Headphones", "பெரிய ஹெட்போன் மெத்தை உரியாமல் நீண்ட நாள் பயன்பட எளிய வழிகள்", "over ear headphones wooden desk", "Wipe sweat lightly after warm commutes", "Hang on wide curved hook rather than sharp nail", "Never twist earcups past natural swivel stop", "Keep inside dry room air away from direct sun", "வியர்வை பட்டால் உடனே உலர்ந்த துணியால் துடைக்கவும்", "வளைந்த ஹெட்போன் ஸ்டாண்டில் தொங்க விடுங்கள்", "அளவுக்கு மீறி காது பகுதியை திருப்ப வேண்டாம்", "நேரடி வெயில் படாத உலர்ந்த இடத்தில் வைக்கவும்"),
        ("call_mic_wind_tips", "Clearer Phone Calls on Breezy Outdoor Walks", "காற்று வீசும் வெளியில் தெளிவாக தொலைபேசி பேச எளிய வழிகள்", "person earphones walking outdoor street", "Face slightly away from direct gusts while speaking", "Speak at calm steady pace rather than shouting", "Hold bottom mic lightly cupped if wind howls", "Switch cleanly to wired mic in noisy markets", "காற்று நேராக முகத்தில் படாமல் சற்று திரும்பி பேசுங்கள்", "கத்தி பேசாமல் நிதானமான குரலில் பேசினால் தெளிவாகும்", "அதிக காற்றில் மைக் அருகே கை வைத்து மறைக்கலாம்", "மிக நெரிசலான சந்தையில் வயர் மைக் சிறப்பாக உதவும்"),
        ("multipoint_bluetooth_switching", "Switch Seamlessly Between Laptop Calls & Phone Audio", "லேப்டாப் மற்றும் போனுக்கு இடையே இயர்பட்ஸை எளிதாக மாற்றும் வழி", "laptop headphones desk coffee work", "Pair laptop first then secondary phone in settings", "Pause audio on device 1 before playing device 2", "Disable unused Bluetooth tabs on other rooms", "Label audio profiles cleanly in meeting software", "முதலில் லேப்டாப் பிறகு போனை இணைத்துக்கொள்ளுங்கள்", "ஒன்றில் இசையை நிறுத்திய பிறகே அடுத்ததில் இயக்கவும்", "பயன்படுத்தாத சாதன ப்ளூடூத்தை அணைத்து வைக்கவும்", "மீட்டிங் ஆப்பில் சரியான மைக் தேர்ந்தெடுத்துள்ளதா பார்க்கவும்"),
        ("safe_listening_volume_rule", "Follow the 60/60 Rule for Lifelong Hearing Comfort", "காது நலனைக் காக்கும் 60/60 ஹெட்போன் பயன்பாட்டு விதி", "headphones desk coffee morning quiet", "Keep volume around 60% instead of max bars", "Give ears quiet 10-minute rests every hour", "Use sealed tips so street sound stays lower", "Avoid falling asleep wearing hard plastic buds", "ஒலி அளவை 60% அளவுக்குள் வைத்திருப்பது பாதுகாப்பானது", "ஒரு மணி நேரத்திற்கு ஒருமுறை 10 நிமிடம் காதுகளுக்கு ஓய்வு தாருங்கள்", "நல்ல சீல் இருந்தால் குறைந்த சத்தத்திலேயே தெளிவாக கேட்கும்", "கடினமான பட்ஸ் அணிந்து தூங்குவதை தவிர்க்கவும்"),
        ("usb_mic_desk_placement", "Place a Desk USB Mic for Rich Clear Voice Notes", "டெஸ்க் மைக்கை எங்கு வைத்தால் குரல் தெளிவாக பதிவாகும்?", "podcast microphone workspace desk laptop", "Keep mic about a hand-span away from mouth", "Angle slightly off-center to avoid sharp breath pops", "Place away from noisy laptop fan exhaust", "Use a folded towel underneath to damp desk knocks", "வாயிலிருந்து ஒரு கை அகல தூரத்தில் மைக்கை வைக்கவும்", "மூச்சு சத்தம் வராமல் சற்று ஓரமாக திருப்பி வைக்கவும்", "லேப்டாப் ஃபேன் சத்தத்திலிருந்து தள்ளி வைக்கவும்", "மேசை தட்டும் சத்தம் கேட்காமல் அடியில் துணி வைக்கலாம்"),
        ("neckband_magnet_battery_habit", "Remember This Simple Habit for Magnetic Earbud Neckbands", "காந்த பூட்டு கொண்ட நெக்பேண்ட் இயர்போன் பேட்டரியை காக்க எளிய வழி", "wireless neckband earphones table closeup", "Snap magnetic earbuds firmly when finishing calls", "Confirm Bluetooth disconnects cleanly so battery rests", "Coil neckband gently instead of stuffing tight pockets", "Charge with standard low-heat USB port", "பேசி முடித்ததும் இரு பட்ஸ்களையும் காந்தத்துடன் இணைக்கவும்", "போனிலிருந்து துண்டிக்கப்பட்டதா என உறுதி செய்யுங்கள்", "பாக்கெட்டில் மடக்கி திணிக்காமல் மென்மையாக வைக்கவும்", "சாதாரண குறைந்த வெப்ப USB போர்ட்டில் சார்ஜ் செய்யவும்"),
        ("soundbar_subwoofer_placement", "Where to Place a Living Room Soundbar for Clear Dialogue", "வீட்டு ஹாலில் சவுண்ட்பாரை எங்கு வைத்தால் வசனங்கள் தெளிவாக கேட்கும்?", "soundbar speaker television living room", "Keep bar right at front edge of TV cabinet", "Avoid tucking bar deep inside shelves that echo", "Place subwoofer cleanly on floor near front corner", "Switch on Night Mode for late family viewing", "டிவி மேசையின் முன் விளிம்பில் சவுண்ட்பாரை வைக்கவும்", "அலமாரிக்குள் ஆழமாக வைத்தால் சத்தம் எதிரொலிக்கும்", "சப்வூஃபரை தரையில் முன் மூலையில் வைக்கலாம்", "இரவில் Night Mode இயக்கினால் சீரான சத்தம் கிடைக்கும்"),
        ("earbud_case_charge_habits", "Stop Charging Earbud Cases Overnight Every Day", "இயர்பட்ஸ் கேஸை தினமும் இரவு முழுவதும் சார்ஜ் போட வேண்டாம்", "wireless earbuds case usb cable desk", "Most cases fill completely in about an hour", "Unplug once status light shows steady full green", "Top up case once or twice weekly as needed", "Keep case dry inside gym and rain bags", "பெரும்பாலான கேஸ்கள் ஒரு மணி நேரத்தில் முழுமையாகிவிடும்", "முழு சார்ஜ் விளக்கு எரிந்ததும் கழற்றி வைக்கவும்", "வாரத்திற்கு இரண்டு முறை தேவைப்படும் போது சார்ஜ் செய்தால் போதும்", "மழை அல்லது ஜிம் பையில் ஈரம் படாமல் பாதுகாக்கவும்"),
    ],
    "mobile_camera_tips": [
        ("wipe_camera_lens_first", "The 2-Second Habit That Fixes Most Blurry Phone Photos", "மங்கலான போன் புகைப்படங்களை உடனே தெளிவாக்கும் 2 விநாடி பழக்கம்", "smartphone camera lens cloth closeup", "Fingerprint oils create dreamy glare streaks outdoors", "Wipe lens softly with clean cotton or microfiber", "Avoid wiping glass with dusty shirt hems", "Check glass for moisture after rainy exits", "கைரேகை எண்ணெய் வெளிச்சத்தில் கோடுகளை உருவாக்கும்", "சுத்தமான மைக்ரோஃபைபர் துணியால் மென்மையாக துடைக்கவும்", "தூசி உள்ள சட்டை நுனியால் லென்ஸை துடைக்க வேண்டாம்", "மழையிலிருந்து வந்ததும் லென்ஸ் ஈரத்தை சரிபார்க்கவும்"),
        ("enable_camera_grid_lines", "Turn On Camera Grid Lines for Instant Balanced Framing", "சமமான அழகான புகைப்படம் எடுக்க கேமரா Grid கோடுகளை பயன்படுத்துங்கள்", "smartphone taking photo outdoors landscape", "Keep horizons straight using middle grid bar", "Place subjects cleanly along vertical intersection spots", "Step back slightly instead of cropping tight later", "Hold phone level at eye height for portraits", "நடுக் கோட்டைப் பார்த்து அடிவானம் சாயாமல் பிடிக்கவும்", "முக்கிய பொருளை கோடுகள் வெட்டும் இடத்தில் அமைக்கவும்", "மிக அருகில் நிற்காமல் ஒரு அடி பின்னால் நின்று எடுக்கவும்", "மனிதர்களை எடுக்கும் போது கண் மட்டத்தில் பிடிக்கவும்"),
        ("tap_focus_exposure_slider", "Use Tap-to-Focus and Slide Brightness Down Gently", "போன் திரையில் தொட்டு Focus மற்றும் வெளிச்சத்தை சரிசெய்யும் எளிய வழி", "hand tapping smartphone camera outdoor", "Tap bright face or product subject on screen", "Slide sun icon slightly down to keep sky colors rich", "Lock focus before panning short videos", "Avoid harsh backlit windows behind subjects", "திரையில் முக்கிய பொருளைத் தொட்டு Focus அமைக்கவும்", "அதிக வெளிச்சம் இருந்தால் சூரியன் குறியீட்டை சற்று கீழே இழுக்கவும்", "வீடியோ எடுக்கும் முன் Focus-ஐ லாக் செய்யலாம்", "பின்னால் அதிக ஜன்னல் வெளிச்சம் இல்லாமல் நிறுத்துங்கள்"),
        ("window_light_portrait_rule", "Free Pro Lighting: Shoot Sideways Near a Bright Window", "ஜன்னல் ஓர இயற்கை வெளிச்சத்தில் அழகான புகைப்படம் எடுக்கும் முறை", "window natural light coffee table indoor", "Turn subjects 45 degrees toward soft daylight", "Switch off mixed orange ceiling bulbs nearby", "Keep white wall or sheet opposite for gentle bounce", "Avoid harsh noon outdoor sun overhead", "பொருளை ஜன்னல் வெளிச்சம் பக்கம் சற்று திருப்பி வைக்கவும்", "அறையின் செயற்கை மஞ்சள் விளக்கை அணைத்து விடுங்கள்", "எதிர் பக்கம் வெள்ளை காகிதம் வைத்தால் நிழல் மெல்லியதாகும்", "நடுப்பகல் நேரடி வெயிலை தவிர்த்து நிழலில் எடுப்பது சிறந்தது"),
        ("steady_two_hand_video", "Two-Hand Grip Habits for Smooth Handheld Phone Clips", "கை அசைவின்றி மென்மையான போன் வீடியோ எடுக்கும் எளிய முறை", "holding smartphone horizontally both hands", "Tuck both elbows gently close to your ribs", "Walk slowly from heel to toe when panning", "Keep camera steady two seconds before and after cuts", "Turn whole torso smoothly rather than twisting wrists", "இரு முழங்கைகளையும் உடலோடு ஒட்டி அசையாமல் பிடிக்கவும்", "நடந்து எடுக்கும் போது மெதுவாக அடி வைத்து நடக்கவும்", "வீடியோ தொடங்கும் முன்னும் பின்னும் 2 விநாடி அசையாமல் இருக்கவும்", "மணிக்கட்டை மட்டும் திருப்பாமல் உடலோடு மென்மையாக திரும்பவும்"),
        ("avoid_pinch_digital_zoom", "Move Closer Instead of Using 5x Digital Zoom", "டிஜிட்டல் Zoom செய்வதை விட சற்று அருகே சென்று எடுப்பது ஏன் சிறந்தது", "smartphone camera photography garden", "Use main 1x lens whenever you can step forward", "Tap native optical presets (2x) if available", "Preserve sharp textures in fur, food, and leaves", "Crop gently after shooting rather than blurry zoom", "முடிந்தவரை முன்னால் நடந்து சென்று 1x லென்ஸில் எடுக்கவும்", "போனில் உள்ள நேரடி லென்ஸ் அளவுகளை மட்டும் பயன்படுத்தவும்", "அப்போதுதான் இயற்கையான நுணுக்கங்கள் தெளிவாகப் பதிவாகும்", "படம் எடுத்த பின் தேவையெனில் சற்று Crop செய்யலாம்"),
        ("night_photo_steady_brace", "Lean Your Hands Against a Wall for Clear Night Photos", "இரவு புகைப்படம் தெளிவாக வர சுவரில் சாய்ந்து பிடிக்கும் எளிய உத்தி", "night street smartphone photography city", "Brace elbows on railing, car roof, or pillar", "Hold breath gently during 1-second night capture", "Switch off tiny built-in flash on distant landscapes", "Focus near warm street lamps cleanly", "கைகளை சுவர் அல்லது கம்பியின் மீது சாய்த்து பிடிக்கவும்", "நைட் மோட் எடுக்கும் 1 விநாடி மூச்சை அடக்கி அசையாமல் இருக்கவும்", "தூரத்து காட்சிகளுக்கு போன் பிளாஷ் ஒளியை அணைத்து விடவும்", "தெரு விளக்கு வெளிச்சம் உள்ள பக்கம் கவனம் செலுத்தவும்"),
        ("scan_documents_squarely", "Scan Bills and IDs Clearly Without Dark Shadows", "பில் மற்றும் ஆவணங்களை நிழல் விழாமல் தெளிவாக போட்டோ எடுக்கும் வழி", "smartphone scanning paper document desk", "Place paper near side window rather than under ceiling bulb", "Stand back slightly and zoom lightly to avoid hand shadow", "Shoot directly parallel above flat page", "Save straight to PDF in neat album folder", "மேல் விளக்கு நிழல் விழாமல் ஜன்னல் ஓரத்தில் காகிதத்தை வைக்கவும்", "சற்று உயரத்தில் பிடித்து 2x zoom செய்தால் நிழல் விழாது", "காகிதத்திற்கு நேர் மேலே சமமாக பிடித்து படம் எடுக்கவும்", "தெளிவான PDF ஆக சேமித்து வையுங்கள்"),
        ("vertical_vs_horizontal_framing", "Know When to Frame Vertical vs Horizontal Clips", "எப்போது செங்குத்து மற்றும் எப்போது கிடைமட்ட வீடியோ எடுக்க வேண்டும்?", "smartphone filming vertical landscape park", "Shoot vertical 9:16 natively for Instagram Reels", "Choose horizontal 16:9 for family archives and TV screens", "Leave roomy headroom above people when framing tall clips", "Avoid rotating mid-recording cleanly", "Reels மற்றும் Shorts-க்கு போனை நேராக செங்குத்தாக பிடிக்கவும்", "குடும்ப நினைவுகளை டிவியில் பார்க்க கிடைமட்டமாக எடுக்கவும்", "தலைக்கு மேலே போதுமான இடம் விட்டு சட்டகம் அமைக்கவும்", "ரெக்கார்ட் செய்யும் நடுவில் போனை திருப்ப வேண்டாம்"),
        ("burst_mode_kids_pets", "Capture Crisp Action Moments With Quick Burst Shots", "வேகமாக நகரும் குழந்தைகள் மற்றும் செல்லப்பிராணிகளை தெளிவாக படம் எடுக்க", "dog running park smartphone photography", "Shoot in bright daylight so shutter speed stays fast", "Hold shutter or swipe for brief burst sequence", "Keep only best frame and clear leftovers right away", "Lower camera down to child or pet eye height", "வேகமான இயக்கத்திற்கு வெளிச்சமான பகல் நேரம் சிறந்தது", "தொடர் ஷாட் முறையில் சில படங்களை ஒரே நேரத்தில் எடுக்கவும்", "சிறந்த ஒன்றை மட்டும் வைத்து மற்றவற்றை உடனே நீக்கவும்", "குழந்தைகள் அல்லது செல்லப்பிராணி உயரத்திற்கு குனிந்து எடுக்கவும்"),
    ],
    "digital_safety": [
        ("spot_phishing_sms_links", "3 Signs a Delivery or Bank SMS Link Is Fake", "போலி டெலிவரி மற்றும் வங்கி SMS இணைப்புகளை அடையாளம் காண 3 வழிகள்", "smartphone text message scam security", "Inspect sender domain closely before tapping any URL", "Never enter PIN or OTP inside linked web forms", "Open official courier or bank app directly instead", "Report suspicious numbers calmly through official portals", "லிங்கில் உள்ள இணையதள பெயரை கவனமாக படித்துப் பாருங்கள்", "லிங்க் வழியே வரும் பக்கத்தில் PIN அல்லது OTP கொடுக்க வேண்டாம்", "சந்தேகமிருந்தால் அதிகாரப்பூர்வ ஆப்பை நேரடியாக திறந்து பாருங்கள்", "சந்தேக எண்களை அரசு தளத்தில் புகார் செய்யுங்கள்"),
        ("unique_passwords_simple_system", "Build Strong Memorable Passwords Without Reusing Them", "ஒரே கடவுச்சொல்லை எல்லா இடத்திலும் போடாமல் பாதுகாப்பாக அமைக்கும் வழி", "laptop keyboard security padlock screen", "Use distinct passphrases across email, bank, and shopping", "Combine three unrelated words with simple symbols", "Save securely inside trusted device password manager", "Update primary email password first if alerts arrive", "மின்னஞ்சல், வங்கி மற்றும் ஷாப்பிங்கிற்கு தனித்தனி கடவுச்சொல் வைக்கவும்", "மறக்காத மூன்று வெவ்வேறு சொற்களை இணைத்து அமைக்கவும்", "நம்பகமான password manager-இல் பாதுகாப்பாக சேமிக்கவும்", "எச்சரிக்கை வந்தால் உடனே மின்னஞ்சல் கடவுச்சொல்லை மாற்றவும்"),
        ("public_wifi_safety_rules", "Safe Habits When Connecting to Airport or Cafe Wi-Fi", "விமான நிலையம் மற்றும் கஃபே பொது Wi-Fi பயன்படுத்தும் போது பாதுகாப்பு", "laptop coffee shop wifi workspace", "Avoid banking logins on open unencrypted Wi-Fi", "Turn off automatic file sharing on laptops", "Forget public networks cleanly once leaving", "Use mobile data briefly for sensitive transfers", "பாதுகாப்பற்ற பொது Wi-Fi-இல் வங்கி கணக்கை திறக்க வேண்டாம்", "லேப்டாப்பில் file sharing வசதியை அணைத்து வைக்கவும்", "கிளம்பியதும் அந்த பொது Wi-Fi இணைப்பை Forget செய்யவும்", "முக்கிய பரிவர்த்தனைக்கு சொந்த மொபைல் டேட்டாவை பயன்படுத்தவும்"),
        ("upi_pin_golden_rule", "One Golden UPI Rule That Stops Payment Scams Forever", "UPI பண மோசடிகளைத் தவிர்க்க உதவும் ஒரே ஒரு முக்கிய விதி", "smartphone digital payment screen hand", "You NEVER enter your UPI PIN to RECEIVE money", "Decline unknown collect requests without hesitation", "Verify exact merchant name before confirming spend", "Keep small daily transaction limit for everyday errands", "பணம் பெற ஒருபோதும் UPI PIN அழுத்த வேண்டியதில்லை", "தெரியாத நபரின் பணம் கேட்கும் கோரிக்கையை உடனே நிராகரிக்கவும்", "பணம் அனுப்பும் முன் பெயரை சரிபார்த்து உறுதி செய்யவும்", "தினசரி செலவுக்கு சிறிய பண வரம்பை அமைத்து வையுங்கள்"),
        ("check_active_email_sessions", "Review Connected Devices on Your Primary Email Today", "உங்கள் முக்கிய மின்னஞ்சலில் இணைந்துள்ள சாதனங்களை இன்றே சரிபாருங்கள்", "laptop smartphone security settings desk", "Open account security tab and inspect active logins", "Sign out old work PCs and former phones", "Review third-party apps with account read access", "Keep recovery phone number up to date", "கணக்கு பாதுகாப்பு பகுதியில் இணைந்துள்ள சாதனங்களை பாருங்கள்", "பழைய கணினி மற்றும் பழைய போன்களை உடனே வெளியேற்றவும்", "தேவையற்ற மூன்றாம் தரப்பு ஆப் அனுமதிகளை நீக்கவும்", "மீட்பு தொலைபேசி எண் சரியாக உள்ளதா உறுதி செய்யவும்"),
        ("app_store_install_hygiene", "Stay Safe When Installing New Android or iPhone Apps", "புதிய ஆப்ஸ் இன்ஸ்டால் செய்யும் போது கவனிக்க வேண்டிய பாதுகாப்பு முறை", "smartphone app store screen hand", "Download apps strictly from official Play or App Stores", "Avoid unknown APK links sent in chat groups", "Read developer name and genuine recent reviews", "Decline unrelated permission popups calmly", "அதிகாரப்பூர்வ Play Store அல்லது App Store-இல் மட்டுமே பதிவிறக்கவும்", "குழுக்களில் வரும் APK கோப்புகளை ஒருபோதும் இன்ஸ்டால் செய்ய வேண்டாம்", "உருவாக்கியவர் பெயர் மற்றும் கருத்துக்களை சரிபார்க்கவும்", "சம்பந்தமில்லாத அனுமதி கேட்டால் நிராகரிக்கவும்"),
        ("lockscreen_privacy_mask", "Hide OTP Previews From Your Phone Lockscreen", "போன் Lockscreen-இல் OTP எண் தெரியாமல் பாதுகாக்கும் எளிய அமைப்பு", "smartphone lock screen hand closeup", "Hide sensitive notification text when screen is locked", "Keep lock timeout at 30 seconds", "Disable control center access while locked where possible", "Protect SIM card cleanly with a simple carrier lock", "திரை பூட்டியிருக்கும் போது நோட்டிபிகேஷன் விவரத்தை மறைக்கவும்", "திரை தானாக பூட்டும் நேரத்தை 30 விநாடியாக வைக்கவும்", "பூட்டிய நிலையில் Quick Settings அணுகலை கட்டுப்படுத்தவும்", "சிம் கார்டுக்கு பாதுகாப்பு PIN அமைத்து வையுங்கள்"),
        ("qr_code_scan_caution", "Pause Before Scanning Random Outdoor QR Posters", "பொது இடங்களில் உள்ள QR குறியீடுகளை ஸ்கேன் செய்யும் முன் கவனம்", "smartphone scanning qr code coffee", "Check preview URL cleanly before opening browser", "Avoid pasting stickers laid over merchant payment boards", "Watch out for fake parking or prize posters", "Verify merchant display name after QR scan", "ஸ்கேன் செய்ததும் வரும் இணையதள முகவரியை முதலில் படியுங்கள்", "கடை போர்டு மேல் ஒட்டப்பட்ட ஸ்டிக்கர் உள்ளதா என கவனிக்கவும்", "இலவச பரிசு என்ற போஸ்டர் QR-களை ஸ்கேன் செய்ய வேண்டாம்", "கட்டணம் செலுத்தும் முன் கடைப் பெயரை உறுதி செய்யவும்"),
        ("usb_charging_kiosk_habit", "Use Your Own Power Brick at Train and Airport Stations", "ரயில் மற்றும் விமான நிலையங்களில் சொந்த சார்ஜர் பயன்படுத்துவது ஏன் நல்லது", "power bank usb cable travel bag", "Plug your own adapter rather than bare public USB ports", "Carry a compact power bank for brief waiting stops", "Keep USB data-blocking mode active on locked phones", "Never leave phones unattended on open hallway plugs", "பொது USB போர்ட்டை விட உங்கள் சொந்த அடாப்டரை பயன்படுத்துங்கள்", "சிறிய பவர் பேங்க் கையில் வைத்திருப்பது பாதுகாப்பானது", "போன் பூட்டியிருக்கும் போது USB டேட்டா மாற்றத்தை தடுத்து வைக்கவும்", "பொது இடத்தில் போனை விட்டுவிட்டு நகர வேண்டாம்"),
        ("social_account_recovery_check", "Check Your Social Media Recovery Info Every 6 Months", "6 மாதத்திற்கு ஒருமுறை சமூக வலைதள மீட்பு தகவல்களை சரிபாருங்கள்", "laptop security profile settings screen", "Confirm backup email is active and accessible", "Enable authenticator-based login protection", "Never share 6-digit login verification links on chat", "Review connected login locations occasionally", "பேக்கப் மின்னஞ்சல் செயல்பாட்டில் உள்ளதா என சோதிக்கவும்", "Authenticator பாதுகாப்பு பூட்டை இயக்கத்தில் வைக்கவும்", "6 இலக்க பாதுகாப்பு குறியீட்டை யாருக்கும் அனுப்ப வேண்டாம்", "கணக்கு நுழைவு இடங்களை அவ்வப்போது சரிபாருங்கள்"),
    ],
    "appliance_maintenance": [
        ("washing_machine_drum_freshness", "Keep Front & Top-Load Washers Odor-Free Naturally", "வாஷிங் மெஷினில் துர்நாற்றம் வராமல் எளிய முறையில் பராமரிக்க", "washing machine laundry room clean", "Leave lid or door cracked open 30 minutes after wash", "Wipe rubber door fold gently once a week", "Run hot tub-clean cycle monthly with empty drum", "Clean detergent drawer tray to prevent buildup", "துவைத்த பின் 30 நிமிடம் கதவை சிறிது திறந்து வைக்கவும்", "வாரம் ஒருமுறை ரப்பர் மடிப்பை உலர்ந்த துணியால் துடைக்கவும்", "மாதம் ஒருமுறை காலியாக tub-clean சுழற்சி இயக்கவும்", "சோப்பு போடும் டிரேயை அவ்வப்போது கழுவி வைக்கவும்"),
        ("water_purifier_pre_filter_rinse", "Monthly Water Purifier External Check Saves Filters", "மாதாந்திர வாட்டர் ப்யூரிஃபையர் வெளிப்புற சோதனையால் கிடைக்கும் நன்மை", "water filter faucet glass kitchen", "Rinse outer spun pre-filter on schedule per local water", "Wipe storage tank tap nozzle cleanly weekly", "Watch for steady output flow changes early", "Schedule authorized technician servicing on time", "வெளிப்புற pre-filter-ஐ தண்ணீர் தரத்திற்கு ஏற்ப சுத்தம் செய்யவும்", "தண்ணீர் பிடிக்கும் குழாய் முனையை வாரம் ஒருமுறை துடைக்கவும்", "தண்ணீர் வரும் வேகம் குறைந்தால் முன்கூட்டியே கவனிக்கவும்", "உரிய நேரத்தில் சர்வீஸ் செய்து தூய்மையான நீரை உறுதி செய்க"),
        ("ceiling_fan_dust_balance", "Silent Ceiling Fan Cleaning & Wobble Check in 5 Minutes", "மின்விசிறி தூசி மற்றும் ஆட்டத்தை 5 நிமிடத்தில் சரி செய்யும் முறை", "ceiling fan indoor modern room", "Slide old pillowcase over each blade so dust stays trapped", "Never bend metal blade brackets while wiping", "Check canopy cover screws if humming starts", "Wipe warm LED light diffuser below fan", "பழைய தலையணை உறைக்குள் இறக்கையை விட்டு துடைத்தால் தூசி கீழே விழாது", "துடைக்கும் போது இறக்கை வளைந்து விடாமல் மென்மையாக கையாளவும்", "சத்தம் வந்தால் மேல் மூடி திருகுகளை சரிபார்க்கவும்", "மின்விசிறி அடியில் உள்ள விளக்கையும் சுத்தமாக துடைக்கவும்"),
        ("vacuum_cleaner_brush_maintenance", "Restore Vacuum Suction With One 3-Minute Check", "வேக்யூம் கிளீனர் உறிஞ்சு திறனை குறையாமல் வைத்திருக்க 3 நிமிட வழி", "vacuum cleaner living room floor clean", "Empty dust bin cleanly before reaching max mark", "Snip wrapped hairs gently off floor roller brush", "Wash foam pre-motor pad and dry completely 24h", "Check hose bends for trapped socks or coins", "குப்பை சேரும் டப்பா நிரம்பும் முன்பே காலி செய்து விடுங்கள்", "ரோலர் பிரஷ்ஷில் சுற்றிய முடிகளை கவனமாக நீக்கவும்", "பஞ்சு வடிகட்டியை கழுவி 24 மணி நேரம் நன்கு காய வைக்கவும்", "குழாயில் காகிதம் அல்லது நாணயம் சிக்கியுள்ளதா பார்க்கவும்"),
        ("toaster_crumb_tray_safety", "Remember the Hidden Tray Under Your Kitchen Toaster", "டோஸ்டர் கீழே உள்ள தூசி தட்டை சுத்தம் செய்ய மறக்காதீர்கள்", "bread toaster breakfast kitchen counter", "Unplug and cool completely before sliding crumb tray", "Brush dry crumbs gently without using wet sponges", "Keep toaster clear from hanging kitchen curtains", "Store neatly once cooled rather than tucking hot", "பிளக்கை கழற்றி முழுமையாக ஆறிய பிறகே கீழ் தட்டை எடுக்கவும்", "ஈரத் துணி போடாமல் உலர்ந்த பிரஷ்ஷால் துடைக்கவும்", "திரைச்சீலைகளுக்கு அருகில் டோஸ்டரை இயக்க வேண்டாம்", "சூடு ஆறிய பிறகே அலமாரியில் எடுத்து வைக்கவும்"),
        ("room_heater_safe_spacing", "Clean Dust Off Winter Room Heaters Before First Use", "குளிர்கால ரூம் ஹீட்டரை பயன்படுத்துவதற்கு முன் சுத்தம் செய்யும் முறை", "cozy living room warm light home", "Wipe rear intake grille clean after dusty storage", "Keep 1-meter clear radius around blankets and chairs", "Plug directly into sturdy wall socket instead of strip", "Switch off cleanly before sleeping overnight", "சேமிப்பிலிருந்து எடுத்ததும் பின்புற தூசியை நன்கு துடைக்கவும்", "போர்வை மற்றும் நாற்காலிகளில் இருந்து 1 மீட்டர் தள்ளி வைக்கவும்", "எக்ஸ்டென்ஷன் போர்ட் இல்லாமல் நேரடி சுவர் சாக்கெட்டில் இணைக்கவும்", "இரவு தூங்கும் முன் ஹீட்டரை அணைத்து விடுங்கள்"),
        ("geyser_monsoon_switch_habit", "Everyday Habits for Safer & Longer-Lasting Water Heaters", "கீசர் பாதுகாப்பாகவும் நீண்ட நாளும் செயல்பட எளிய பழக்கங்கள்", "modern bathroom shower faucet clean", "Install dedicated switch indicator outside bathroom", "Turn off geyser before stepping under shower", "Switch off supply during multi-day travel", "Get pressure valve checked annually by plumber", "குளியலறைக்கு வெளியே எச்சரிக்கை விளக்கு சுவிட்ச் வைக்கவும்", "குளிக்கத் தொடங்கும் முன் கீசர் சுவிட்சை அணைத்து விடுங்கள்", "பல நாட்கள் வெளியூர் செல்லும் போது சுவிட்சை அணைத்து வைக்கவும்", "ஆண்டுக்கொருமுறை பாதுகாப்பு வால்வை சரிபார்க்கவும்"),
        ("air_cooler_pump_care", "Keep Desert & Room Air Coolers Fresh Without Scale", "ஏர் கூலர் பம்ப் மற்றும் பட்டைகள் துர்நாற்றமின்றி சுத்தமாக இருக்க", "living room window fan cool air", "Drain stale sump water every two weeks cleanly", "Brush white mineral dust lightly off cooling pads", "Place unit right next to open window for cross breeze", "Empty tank completely before summer storage", "இரண்டு வாரத்திற்கு ஒருமுறை பழைய தண்ணீரை வெளியேற்றவும்", "கூலிங் பேட்களில் படிந்த உப்புத் தூசியை மென்மையாக துடைக்கவும்", "திறந்த ஜன்னல் அருகே வைத்தால் காற்று குளிர்ச்சியாக இருக்கும்", "வெயில் காலம் முடிந்ததும் தொட்டியை முழுமையாக காய வைக்கவும்"),
        ("hair_dryer_rear_vent_clean", "Keep Hair Dryer Rear Mesh Clean for Steady Airflow", "ஹேர் டிரையர் பின்புற வலையை சுத்தமாக வைப்பது ஏன் முக்கியம்?", "hair dryer brush vanity shelf home", "Wipe lint off rear intake screen weekly", "Blocked intake makes heater coils overheat rapidly", "Avoid wrapping thick cord tightly around barrel", "Let barrel cool completely on tile before drawer storage", "வாரம் ஒருமுறை பின்புற வலையில் உள்ள தூசியை அகற்றவும்", "காற்று தடைபட்டால் உள்ளே அதிக வெப்பம் ஏற்படும்", "கம்பியை டிரையரைச் சுற்றி இறுக்கமாக சுற்ற வேண்டாம்", "சூடு ஆறிய பிறகே டிராயரில் எடுத்து வைக்கவும்"),
        ("fridge_condenser_coil_dust", "Dust Back/Bottom Fridge Grilles Twice Yearly Safely", "ஃபிரிட்ஜ் பின்புற தூசியை வருடத்திற்கு இருமுறை சுத்தம் செய்வதன் நன்மை", "modern kitchen refrigerator cabinet clean", "Unplug unit safely before sweeping behind back", "Vacuum gentle dust film off bottom vents", "Keep 10 cm breathing gap from kitchen wall", "Check level legs so door closes gently on its own", "சுத்தம் செய்யும் முன் பிளக்கை கழற்றி பாதுகாப்பாக செய்க", "கீழ் காற்றுத் துளைகளில் படிந்த தூசியை மென்மையாக அகற்றவும்", "சுவரிலிருந்து குறைந்தது 10 செ.மீ இடைவெளி விட்டு வைக்கவும்", "கதவு தானாக மெதுவாக மூடுமாறு கால்களை சமப்படுத்தவும்"),
    ],
    "productivity_tools": [
        ("digital_notes_folder_tree", "Organize Work Notes With Just Three Simple Folders", "வேலைக் குறிப்புகளை 3 எளிய ஃபோல்டர்களில் நேர்த்தியாக அடுக்கும் முறை", "laptop notebook pen workspace coffee", "Use Active Projects, Reference, and Archive folders", "Name files starting with YYYY-MM-DD for clear order", "Review inbox notes for 5 minutes every Friday", "Keep personal and office notes completely separated", "Active, Reference, Archive என 3 ஃபோல்டர்கள் போதும்", "கோப்புப் பெயருக்கு முன் தேதியை இட்டால் தேடுவது எளிது", "வெள்ளிக்கிழமை 5 நிமிடம் குறிப்புகளை ஒழுங்குபடுத்துங்கள்", "தனிப்பட்ட மற்றும் அலுவலக குறிப்புகளை பிரித்து வையுங்கள்"),
        ("desk_cable_management_10m", "Tidy Your Entire Study Desk in Under 10 Minutes", "10 நிமிடத்தில் உங்கள் மேசை கேபிள்களை அழகாக ஒழுங்கமைக்கும் வழி", "clean wooden desk monitor laptop", "Bundle stationary monitor cords once cleanly", "Leave one flexible slack loop just for phone charger", "Use hook-and-loop straps instead of tight zip ties", "Keep tabletop clear so wiping takes 10 seconds", "அசையாத மானிட்டர் கேபிள்களை ஒன்றாக கட்டி வைக்கவும்", "போன் சார்ஜருக்கு மட்டும் வசதியான நீளம் விட்டு வைக்கவும்", "வெட்டி எறியாத மறுபயன் பட்டைகளை பயன்படுத்துங்கள்", "மேசை காலியாக இருந்தால் துடைப்பதும் எளிதாகும்"),
        ("browser_tab_group_focus", "Tame 30 Open Browser Tabs Without Losing Research", "ஆய்வுப் பக்கங்களை இழக்காமல் 30 பிரவுசர் டேப்களை குறைக்கும் வழி", "laptop browser screen workspace desk", "Collapse active tasks cleanly inside named tab groups", "Bookmark reading links into a dedicated weekend folder", "Close completed tabs before ending your workday", "Pin only daily email and calendar tabs left", "ஒரே வேலைக்கான டேப்களை ஒரு குழுவாக சுருக்கி வைக்கவும்", "பிறகு படிக்க வேண்டியவற்றை Bookmark ஃபோல்டரில் சேமிக்கவும்", "வேலை முடியும் போது முடிந்த டேப்களை மூடி விடவும்", "மின்னஞ்சல் மற்றும் காலண்டரை மட்டும் Pin செய்து வைக்கவும்"),
        ("pomodoro_calm_25_minute", "Try Gentle 25-Minute Focus Blocks With Short Water Breaks", "சோர்வின்றி வேலை செய்ய 25 நிமிட கவனம் + 5 நிமிட இடைவெளி முறை", "timer notebook coffee laptop desk", "Pick ONE clear task before starting timer", "Keep smartphone face-down across the room", "Stretch neck and hydrate during every break", "Review finished checkboxes rather than endless lists", "டைமர் தொடங்கும் முன் ஒரே ஒரு வேலையை மட்டும் தேர்வு செய்க", "போனை சற்று தள்ளி முகம் கீழே திருப்பி வைக்கவும்", "இடைவெளியில் எழுந்து சிறிது தண்ணீர் குடிக்கவும்", "முடிந்த வேலைகளை டிக் செய்து ஊக்கம் பெறுங்கள்"),
        ("calendar_time_block_errands", "Group Similar Errands Inside One Weekly Calendar Block", "ஒரே மாதிரியான வேலைகளை வாரத்தில் ஒரு நேரத்தில் சேர்த்து முடிக்கும் வழி", "calendar planner desk pen coffee", "Batch all bill payments and receipts on one morning", "Schedule grocery and parcel pickups together cleanly", "Protect two deep morning hours before checking chat", "Set gentle 10-minute wrap alerts before meetings", "பில் கட்டுவதை வாரத்தில் ஒரு காலை நேரத்தில் ஒன்றாக முடித்து விடுங்கள்", "கடைக்குச் செல்லும் வேலைகளை ஒரே பயணத்தில் திட்டமிடுங்கள்", "காலையில் இரு மணி நேரம் அமைதியாக முக்கிய வேலையை செய்யுங்கள்", "மீட்டிங் முன் 10 நிமிடம் தயாராக எச்சரிக்கை வைக்கவும்"),
        ("keyboard_shortcuts_everyday_3", "3 Everyday Computer Shortcuts That Save Minutes Daily", "தினமும் நேரத்தை மிச்சப்படுத்தும் 3 எளிய கணினி குறுக்குவழிகள்", "laptop keyboard hands typing desk", "Reopen closed browser tabs swiftly with Ctrl+Shift+T", "Jump smoothly across open windows using Alt+Tab", "Paste clean unformatted text using Ctrl+Shift+V", "Keep sticky note cheat sheet beside screen week one", "தவறி மூடிய டேப்பை உடனே திறக்க Ctrl+Shift+T", "ஆப்ஸ்களுக்கு இடையே வேகமாக மாற Alt+Tab", "வடிவமைப்பின்றி எழுத்து மட்டும் ஒட்ட Ctrl+Shift+V", "முதல் வாரம் மேசை ஓரத்தில் சிறு குறிப்பு ஒட்டி பழகுங்கள்"),
        ("email_inbox_zero_3_action", "Clear Emails Calmly Using Delete, Reply, or Archive", "மின்னஞ்சல்களை அழுத்தமின்றி விரைவாக ஒழுங்குபடுத்த 3 எளிய செயல்கள்", "laptop coffee cup morning office", "Answer quick 2-minute replies straight away", "Unsubscribe from noisy newsletters you never read", "Archive receipts cleanly out of primary inbox view", "Turn major email requests directly into calendar tasks", "2 நிமிட பதில்களை உடனே அனுப்பி முடித்து விடுங்கள்", "படிக்காத விளம்பர மடல்களை உடனே unsubscribe செய்யவும்", "பில்களை Archive செய்து இன்பாக்ஸை காலியாக வையுங்கள்", "பெரிய வேலைகளை காலண்டர் நேரமாக மாற்றி அமைக்கவும்"),
        ("dual_screen_task_split", "Use Clean Side-by-Side Windows on Wide Screens", "அகலமான திரையில் இரு பக்கங்களையும் சமமாக வைத்து வேலை செய்யும் முறை", "wide computer monitor desk office", "Snap notes left and reference window right effortlessly", "Keep chat minimized during focused writing blocks", "Adjust text scaling cleanly so eyes stay relaxed", "Clean desktop wallpaper icons into one archive folder", "குறிப்புகளை இடப்பக்கமும் ஆய்வுக்குறிப்பை வலப்பக்கமும் வைக்கவும்", "எழுதும் நேரத்தில் சேட் சாளரத்தை சிறியதாக்கி வைக்கவும்", "கண்களுக்கு வசதியாக எழுத்து அளவை சற்று உயர்த்தலாம்", "டெஸ்க்டாப் கோப்புகளை ஒரே ஃபோல்டரில் அடுக்கி வையுங்கள்"),
        ("voice_memo_commute_capture", "Capture Sudden Ideas Safely During Commutes", "பயணத்தில் தோன்றும் நல்ல யோசனைகளை மறக்காமல் பாதுகாப்பாக பதிவு செய்ய", "person notebook coffee commute backpack", "Keep quick voice memo icon on home screen", "Dictate short 15-second bullets hands-free safely", "Transcribe key memos into checklist every evening", "Clear processed voice clips weekly cleanly", "ஹோம் ஸ்கிரீனில் வாய்ஸ் மெமோ ஐகானை வைக்கவும்", "15 விநாடி குறிப்புகளாக சுருக்கமாக பதிவு செய்யுங்கள்", "மாலையில் அவற்றை எழுத்துப் பட்டியலில் மாற்றிக்கொள்ளுங்கள்", "முடிந்த பதிவுகளை வாரம் ஒருமுறை நீக்கி விடுங்கள்"),
        ("end_of_day_desk_reset", "The 3-Minute Evening Reset for Calm Tomorrow Mornings", "நாளைய காலை உற்சாகமாக இருக்க மாலை 3 நிமிட மேசை ஒழுங்கமைப்பு", "clean office desk lamp notebook", "Write top three tasks for tomorrow morning", "Plug laptop or mouse neatly before leaving desk", "Wash coffee mug instead of leaving stains overnight", "Shut computer completely down once a week", "நாளைய முதல் மூன்று வேலைகளை காகிதத்தில் எழுதி வையுங்கள்", "லேப்டாப் மற்றும் மவுஸை நேர்த்தியாக ஒழுங்குபடுத்தவும்", "காபி கப்பை இரவே கழுவி வைத்து விடுங்கள்", "வாரம் ஒருமுறை கணினியை முழுமையாக shut down செய்யவும்"),
    ],
    "everyday_shortcuts": [
        ("qr_wifi_guest_share", "Share Home Wi-Fi With Guests via QR Code Instantly", "விருந்தினர்களிடம் கடவுச்சொல் சொல்லாமல் QR மூலம் Wi-Fi பகிரும் எளிய வழி", "smartphone qr code coffee living room", "Tap active Wi-Fi settings to show share QR", "Guests scan cleanly without typing long symbols", "Keep separate Guest network active if router supports", "Protect main admin password privately always", "Wi-Fi அமைப்பில் Share QR குறியீட்டை காட்டவும்", "நீண்ட கடவுச்சொல் தட்டச்சு இல்லாமல் எளிதாக இணையலாம்", "விருந்தினர்களுக்கென தனி நெட்வொர்க் இருந்தால் மிகவும் நல்லது", "ரவுட்டர் நிர்வாக கடவுச்சொல்லை எப்போதும் ரகசியமாக வையுங்கள்"),
        ("screenshot_annotation_clarity", "Send Marked Screenshots Instead of Confusing Texts", "நீண்ட விளக்கத்திற்கு பதில் அம்புக்குறி போட்ட ஸ்கிரீன்ஷாட் அனுப்ப", "smartphone stylus screen tablet hand", "Circle exact menu button before sending support question", "Crop private personal tabs cleanly out of frame", "Blur phone numbers or order IDs before public shares", "Clear old temporary screenshots monthly", "சந்தேகம் கேட்கும் போது சரியான பட்டனை வட்டமிட்டு காட்டவும்", "தனிப்பட்ட தகவல்களை Crop செய்து வெட்டி விடவும்", "பொதுவில் பகிரும் முன் எண்களை மறைக்க மறக்காதீர்கள்", "பழைய தற்காலிக ஸ்கிரீன்ஷாட்களை மாதம் ஒருமுறை அழிக்கவும்"),
        ("auto_fill_address_snippets", "Create Quick Text Shortcuts for Long Home Addresses", "நீண்ட வீட்டு முகவரியை இரண்டு எழுத்தில் தட்டச்சு செய்யும் குறுக்குவழி", "smartphone typing keyboard coffee desk", "Map 'myaddr' inside keyboard text shortcuts", "Avoid typos on courier forms and logins", "Skip saving sensitive card numbers as text clips", "Keep email shortcut like 'myem' handy too", "கீபோர்டு Text Replacement-இல் சுருக்கப் பெயர் அமைக்கவும்", "கொரியர் படிவங்களில் எழுத்துப் பிழை இல்லாமல் விரைவாக நிரப்பலாம்", "கார்டு மற்றும் வங்கி எண்களை இதில் சேமிக்க வேண்டாம்", "மின்னஞ்சல் முகவரிக்கும் இதுபோல் குறுக்குவழி வைக்கலாம்"),
        ("morning_water_medicine_habit", "Anchor New Habits to Making Morning Tea or Coffee", "புதிய நல்ல பழக்கங்களை காலை டீ தயாரிப்போடு இணைக்கும் எளிய உத்தி", "morning tea glass kitchen table", "Place daily vitamins neatly beside kettle tray", "Drink full glass water while waiting for tea boil", "Keep small desk pad nearby for daily intention", "Avoid checking tense work alerts before breakfast", "தினசரி சத்து மாத்திரைகளை கெட்டில் அருகே வைக்கவும்", "டீ கொதிக்கும் நேரத்தில் ஒரு கிளாஸ் தண்ணீர் குடிக்கவும்", "சிறிய குறிப்பேட்டில் அன்றைய முக்கிய வேலையை எழுதவும்", "காலை உணவுக்கு முன் பதற்றமான வேலை மெயில்களை பார்க்க வேண்டாம்"),
        ("key_bowl_by_main_door", "Stop Morning Key Hunts With a 1-Bowl Door Habit", "தினமும் சாவி தேடும் நேரத்தை மிச்சப்படுத்த கதவு ஓர எளிய பழக்கம்", "house keys ceramic bowl table entryway", "Put a small tray right beside home entry switch", "Drop house keys, bike keys, and earphones daily there", "Check inside bowl automatically before stepping out", "Avoid leaving keys hanging outside lock doors", "வாசல் கதவு சுவிட்ச் அருகே ஒரு சிறிய தட்டு வைக்கவும்", "வீடு, வண்டி சாவி மற்றும் இயர்போனை எப்போதும் அதிலேயே போடவும்", "வெளியே கிளம்பும் போது அந்தத் தட்டை ஒருமுறை பார்த்தால் போதும்", "கதவு பூட்டிலேயே சாவியை மறந்து விட்டுச் செல்லாதீர்கள்"),
        ("bill_split_photo_receipt", "Settle Group Outing Expenses Calmly Without Guesswork", "நண்பர்கள் பயணச் செலவை குழப்பமின்றி உடனே பகிரும் எளிய பழக்கம்", "coffee cups notebook restaurant table", "Snap photo of restaurant bill neatly on table", "Note totals calmly while details stay fresh", "Share clear breakdown inside one group message", "Archive settled trip notes cleanly after weekend", "உணவக பில்லை மேசை மீதே தெளிவாக போட்டோ எடுத்துக்கொள்ளுங்கள்", "நினைவு மாறும் முன்பே மொத்த கணக்கை குறித்து வையுங்கள்", "எல்லோருக்கும் புரியும் விதத்தில் ஒரே மெசேஜில் அனுப்புங்கள்", "முடிந்தவுடன் அந்தக் குறிப்புகளை தெளிவாக முடித்து வையுங்கள்"),
        ("smart_grocery_magnetic_pad", "Keep a Small Magnetic Notepad Right on the Fridge", "சமையலறை குளிர்சாதனப் பெட்டியில் மளிகை குறிப்புப் பலகை வைக்கும் நன்மை", "refrigerator kitchen notepad pen", "Jot down empty items the exact moment jar runs low", "Snap photo of fridge list before heading to shop", "Prevent buying triple bottles of the same sauce", "Involve whole family easily without extra apps", "ஜார் காலியான நொடியிலேயே பட்டியலில் எழுதி வையுங்கள்", "கடைக்கு கிளம்பும் போது அந்த பட்டியலை போட்டோ எடுத்தால் போதும்", "ஒரே பொருளை மீண்டும் மீண்டும் வாங்குவதை தடுக்கலாம்", "குடும்பத்தில் உள்ள அனைவரும் எளிதாக எழுதி சேர்க்கலாம்"),
        ("quick_timer_tea_stretches", "Use Your Phone Voice Timer Without Unlocking Hands", "கையில் மாவு அல்லது ஈரத்துடன் போனை தொடாமல் டைமர் வைக்கும் வழி", "kitchen hands dough cooking timer", "Say countdown minutes aloud clearly for stove dishes", "Time laundry loads cleanly across floors", "Prevent burnt milk or scorched pans while stepping away", "Check volume remains clear in open kitchen", "சமைக்கும் போது குரல் வழியாகவே நிமிடங்களை அமைக்கவும்", "துவைப்பு நேரம் முடிவதை சரியாக நினைவூட்டப் பயன்படுத்தலாம்", "பால் பொங்காமல் அல்லது பாத்திரம் கருகாமல் காக்கும்", "சமையலறையில் அலாரம் சத்தம் நன்றாக கேட்குமாறு வைக்கவும்"),
        ("emergency_spare_cable_bag", "Keep One Tiny Zip Pouch for Commute Chargers", "பயணப் பையில் எப்போதும் இருக்க வேண்டிய சிறிய சார்ஜர் ஜிப் பை", "zippered travel organizer pouch cables", "Pack 1 USB-C cord, 1 adapter, and spare SIM pin", "Add two adhesive bandages and clean screen wipe", "Keep weight light enough to transfer between bags", "Check pouch contents right after trips end", "1 USB-C கேபிள், அடாப்டர் மற்றும் SIM ஊசி மட்டும் வைக்கவும்", "இரண்டு பேண்டேஜ் மற்றும் திரை துடைக்கும் துணி சேர்க்கவும்", "எந்தப் பைக்கு வேண்டுமானாலும் எளிதாக மாற்றும் அளவு எடையில் இருக்கட்டும்", "பயணம் முடிந்ததும் பையில் பொருட்கள் முழுமையாக உள்ளதா சரிபார்க்கவும்"),
        ("offline_reading_pocket_queue", "Save Long Articles for Offline Commutes Instead of Tab Clutter", "நீண்ட கட்டுரைகளை டேப்களில் தேக்காமல் ஆஃப்லைன் பயணத்தில் படிக்க சேமிக்க", "reading tablet coffee train journey", "Use browser Read Later or Reader view cleanly", "Catch up peacefully without spotty train signals", "Clear finished reads cleanly every weekend", "Take short highlight bullets in note app", "ஆஃப்லைனில் படிக்க Browser Read Later வசதியில் சேமிக்கவும்", "பயணத்தில் சிக்னல் இல்லாவிட்டாலும் நிம்மதியாக படிக்கலாம்", "படித்து முடித்த கட்டுரைகளை வார இறுதியில் நீக்கி விடவும்", "பிடித்த முக்கிய கருத்துக்களை சிறு குறிப்பாக சேமித்து வையுங்கள்"),
    ],
    "myth_vs_fact": [
        ("myth_closing_apps_saves_battery", "Myth vs Fact: Swiping Away Every Phone App Constantly", "நம்பிக்கை vs உண்மை: எல்லா ஆப்ஸ்களையும் அடிக்கடி Close செய்தால் பேட்டரி சேமிக்குமா?", "smartphone home screen apps hand", "Myth: Force-closing every app saves phone battery", "Fact: Reloading cold apps repeatedly actually spends more power", "Only close stuck apps acting frozen or loud", "Let phone system suspend quiet background apps naturally", "நம்பிக்கை: எல்லா ஆப்ஸ்களையும் அடிக்கடி மூடினால் பேட்டரி மிச்சமாகும்", "உண்மை: ஆப்ஸ்களை மீண்டும் புதிதாக திறக்கவே அதிக சக்தி செலவாகும்", "ஹேங் ஆன ஆப்ஸ்களை மட்டும் மூடினால் போதும்", "போன் மென்பொருளே பின்னணி ஆப்ஸ்களை சீராக நிறுத்தி வைக்கும்"),
        ("myth_higher_megapixels_equal_better", "Myth vs Fact: Do 108MP Cameras Always Beat 12MP Photos?", "நம்பிக்கை vs உண்மை: அதிக மெகாபிக்சல் இருந்தால் படங்கள் சிறப்பாக இருக்குமா?", "camera lens smartphone photography hand", "Myth: Biggest megapixel label always guarantees sharpest shots", "Fact: Clean glass, sensor size, and steady light matter more", "Wiping pocket smudges improves clarity more than specs", "Bright side light unlocks vibrant everyday pictures", "நம்பிக்கை: அதிக மெகாபிக்சல் எண் எப்போதும் சிறந்த படம் தரும்", "உண்மை: லென்ஸ் தரம், சென்சார் மற்றும் வெளிச்சமே மிக முக்கியம்", "லென்ஸ் தூசியை துடைப்பது உடனடி தெளிவைத் தரும்", "பக்கவாட்டு இயற்கை வெளிச்சம் அழகான வண்ணங்களைக் கொடுக்கும்"),
        ("myth_overnight_charging_explodes", "Myth vs Fact: Modern Smartphones Know When Battery Is Full", "நம்பிக்கை vs உண்மை: இரவு முழுவதும் சார்ஜ் போட்டால் பேட்டரி வெடிக்குமா?", "smartphone charging bedside table", "Myth: Modern certified phones keep pumping blindly at 100%", "Fact: Charging chips step down current automatically near full", "Real enemy is trapped heat under pillows or thick covers", "Charge safely on open hard nightstand surfaces", "நம்பிக்கை: 100% ஆன பிறகும் போன் தொடர்ந்து மின்சாரத்தை இழுக்கும்", "உண்மை: உள்ளே உள்ள சிப் 100% நெருங்கும் போது மின்சாரத்தை கட்டுப்படுத்தும்", "தலையணைக்கு அடியில் ஏற்படும் வெப்பமே உண்மையான எதிரி", "திறந்த கடினமான மேசை மீது பாதுகாப்பாக சார்ஜ் செய்யவும்"),
        ("myth_rice_fixes_wet_phones", "Myth vs Fact: Putting a Wet Phone Inside Rice Bags", "நம்பிக்கை vs உண்மை: நனைந்த போனை அரிசிப் பையில் போடுவது சரியா?", "bowl white rice smartphone kitchen", "Myth: Uncooked rice dries inside speakers fastest", "Fact: Fine rice starch dust gums up ports and speakers", "Power off immediately and air-dry cleanly in gentle breeze", "Place dry towel horizontally on cool counter", "நம்பிக்கை: அரிசி போனில் உள்ள ஈரத்தை முழுமையாக உறிஞ்சும்", "உண்மை: அரிசித் தூசி சார்ஜிங் போர்ட் மற்றும் ஸ்பீக்கரில் ஒட்டிக்கொள்ளும்", "உடனே போனை அணைத்து திறந்த காற்றில் உலர விடுவதே சிறந்தது", "உலர்ந்த துணி மேல் சமமாக வைத்து ஆறவிடவும்"),
        ("myth_more_detergent_cleaner_clothes", "Myth vs Fact: Extra Detergent Makes Laundry Cleaner", "நம்பிக்கை vs உண்மை: அதிக டிடர்ஜென்ட் போட்டால் துணி நன்றாக வெளுத்துவிடுமா?", "laundry detergent scoop washing machine", "Myth: Doubling soap cap gets shirts brighter", "Fact: Leftover foam traps odor and irritates fabric", "Follow exact scoop markings per load size", "Keep washer rubber seals clean of soap residue", "நம்பிக்கை: அதிக சோப்புத் தூள் போட்டால் அழுக்கு வேகமாக போகும்", "உண்மை: அதிக நுரை துணியில் தங்கி துர்நாற்றம் மற்றும் அரிப்பு தரும்", "அளவீடு கோட்டிற்கு ஏற்ப சரியான அளவு மட்டும் போடுங்கள்", "அதிக சோப்பு வாஷிங் மெஷினிலும் படிவை உண்டாக்கும்"),
        ("myth_waterproof_means_pool_safe", "Myth vs Fact: Water Resistant Phones in Swimming Pools", "நம்பிக்கை vs உண்மை: வாட்டர் ரெசிஸ்டன்ட் போனை நீச்சல் குளத்தில் மூழ்க வைக்கலாமா?", "water splash smartphone pool outdoor", "Myth: Rain splash rating equals pool & seawater safety", "Fact: Chlorine, salt, and diving pressure wear seals quickly", "Tested strictly under fresh gentle lab water", "Rinse splashes softly and dry before plugging USB cable", "நம்பிக்கை: IP மதிப்பீடு இருந்தால் கடல், குளத்தில் படம் எடுக்கலாம்", "உண்மை: உப்பு நீர் மற்றும் குளோரின் போன் சீல்களை விரைவில் சேதப்படுத்தும்", "சோதனைகள் தூய சாதாரண நீரில் மட்டுமே செய்யப்படுகின்றன", "நீர் பட்டால் ஈரம் காயும் வரை சார்ஜ் போட வேண்டாம்"),
        ("myth_incognito_hides_everything", "Myth vs Fact: Browser Incognito Mode Privacy Limits", "நம்பிக்கை vs உண்மை: பிரவுசர் Incognito பயன்முறை முழு ரகசியம் தருமா?", "laptop browser privacy workspace", "Myth: Incognito hides activity from networks and websites", "Fact: It mainly skips saving history on your own laptop", "Websites, offices, and ISPs still see connection traffic", "Helpful strictly on shared family or hotel computers", "நம்பிக்கை: Incognito-வில் போனால் யாருக்கும் இணையப் பயன்பாடு தெரியாது", "உண்மை: உங்கள் கணினியில் ஹிஸ்டரி சேமிக்கப்படாது என்பது மட்டுமே உண்மை", "இணையதளங்கள் மற்றும் நெட்வொர்க் வழங்குநர்கள் அணுகலைப் பார்ப்பார்கள்", "பகிர்ந்து பயன்படுத்தும் கணினிகளில் இது மிகவும் பயனுள்ளதாகும்"),
        ("myth_fast_charger_ruins_old_phones", "Myth vs Fact: Using Higher-Watt USB-C Brick Safely", "நம்பிக்கை vs உண்மை: அதிக வாட்ஸ் சார்ஜர் பழைய போனை பழுதாக்குமா?", "usb c adapter charger smartphone desk", "Myth: 65W charger forces 65W blindly into tiny devices", "Fact: Devices draw ONLY the power level they safely request", "Keep certified branded adapter and intact cable always", "Avoid damaged frayed wires on any adapter", "நம்பிக்கை: 65W சார்ஜர் போனை அதிக மின்சாரம் கொடுத்து எரித்துவிடும்", "உண்மை: போன் தனக்குத் தேவையான அளவு மின்சாரத்தை மட்டுமே எடுத்துக்கொள்ளும்", "தரமான சான்றளிக்கப்பட்ட சார்ஜர் மற்றும் கேபிள் பயன்படுத்துவது அவசியம்", "சேதமடைந்த கிழிந்த கம்பிகளை எப்போதும் தவிர்க்கவும்"),
        ("myth_wifi_bars_equal_internet_speed", "Myth vs Fact: Full Wi-Fi Bars vs Actual Download Speed", "நம்பிக்கை vs உண்மை: முழு Wi-Fi சிக்னல் காட்டினால் இணையம் வேகமாக இருக்குமா?", "wifi signal smartphone coffee desk", "Myth: 4 Wi-Fi bars always means smooth fast streaming", "Fact: Bars show connection to router, not outside fiber speed", "Check whether router line or shared downloads crowd traffic", "Restart router once monthly if pages hesitate", "நம்பிக்கை: முழு சிக்னல் கோடுகள் இருந்தால் வீடியோ தடையின்றி ஓடும்", "உண்மை: கோடுகள் ரவுட்டர் தூரத்தை மட்டுமே காட்டும்; இணைய வேகத்தை அல்ல", "வீட்டில் மற்றவர்கள் பெரிய கோப்பு பதிவிறக்கினால் வேகம் குறையலாம்", "வேகம் குறைந்தால் மாதம் ஒருமுறை ரவுட்டரை restart செய்யவும்"),
        ("myth_fridge_door_butter_milk", "Myth vs Fact: Storing Milk Cartons on the Fridge Door", "நம்பிக்கை vs உண்மை: ஃபிரிட்ஜ் கதவு அடுக்கில் பால் பாக்கெட்டை வைக்கலாமா?", "milk glass bottle kitchen refrigerator", "Myth: Fridge door shelf stays as cold as rear shelves", "Fact: Door shelf warms every time anyone opens the fridge", "Keep daily milk and yogurt cleanly on middle-back shelf", "Reserve door bins for sauces, jams, and dry condiments", "நம்பிக்கை: ஃபிரிட்ஜ் கதவுப் பகுதியும் உள்ளே போல் குளிராக இருக்கும்", "உண்மை: கதவு திறக்கும் போதெல்லாம் அங்கு குளிர்ச்சி வேகமாக குறையும்", "பால் மற்றும் தயிரை நடு அடுக்கின் பின்புறம் வைப்பதே சிறந்தது", "கதவு அடுக்கில் ஊறுகாய், சாஸ் வகைகளை வைக்கலாம்"),
    ],
    "smart_home_basics": [
        ("smart_bulb_switch_rule", "The No-Tape Rule for Wall Switches With Smart Bulbs", "ஸ்மார்ட் பல்ப் பயன்படுத்தும் போது சுவர் சுவிட்ச் பழக்கம் ஏன் முக்கியம்?", "modern lamp light switch bedroom", "If wall switch stays OFF, voice and app cannot turn bulb ON", "Put smart bulbs in bedside lamps or secondary corners first", "Use simple switch guards for guest rooms", "Choose warm-white dimming over gimmick disco hues", "சுவர் சுவிட்ச் அணைந்திருந்தால் போன் வழியாக விளக்கை இயக்க முடியாது", "முதலில் படுக்கையறை மேசை விளக்குகளில் ஸ்மார்ட் பல்பை முயற்சிக்கவும்", "விருந்தினர் அறைகளில் சாதாரண சுவிட்சே வசதியானது", "அன்றாட பயன்பாட்டிற்கு மங்கும் இளஞ்சூடான ஒளியே சிறந்தது"),
        ("guest_wifi_for_smart_devices", "Group Smart Home Plugs on One Clean Guest Network", "ஸ்மார்ட் சாதனங்களை தனி Wi-Fi நெட்வொர்க்கில் இணைப்பதன் நன்மை", "smart home router desk workspace", "Isolate smart bulbs and plugs neatly from work laptops", "Keep router password simple without weird broken emojis", "Use 2.4 GHz band cleanly for distant balcony plugs", "Review connected device list inside router app quarterly", "வேலை லேப்டாப்பிலிருந்து ஸ்மார்ட் சாதனங்களை தனியாக பிரிக்கலாம்", "கடவுச்சொல்லில் குழப்பமான குறியீடுகளை தவிர்க்கவும்", "தூரத்து பால்கனி பிளக்குகளுக்கு 2.4 GHz சிறப்பாக இணைக்கும்", "3 மாதத்திற்கு ஒருமுறை இணைந்துள்ள சாதனங்களை சரிபார்க்கவும்"),
        ("smart_speaker_privacy_mute", "Use the Physical Mic Mute Button When Needed", "தேவையான நேரத்தில் ஸ்மார்ட் ஸ்பீக்கர் மைக் பட்டனை பயன்படுத்தும் பழக்கம்", "smart speaker table living room", "Every major smart speaker has a physical mic-off button", "Keep speaker away from front windows near outside noise", "Confirm voice purchase lock requires verbal PIN code", "Review saved voice history controls calmly in settings", "அனைத்து ஸ்மார்ட் ஸ்பீக்கர்களிலும் மைக் அணைக்கும் பட்டன் உள்ளது", "ஜன்னல் ஓரத்தில் வைத்தால் வெளிச்சத்தத்தால் தவறாக இயங்கலாம்", "வாய்ஸ் வழியே பொருள் வாங்கும் வசதியை பூட்டி வையுங்கள்", "ஆப் அமைப்பில் குரல் பதிவு வரலாற்றை சரிபார்க்கலாம்"),
        ("motion_sensor_hallway_light", "Why Simple Motion Night Lights Beat Leaving Hallway Lights On", "இரவில் ஹால் விளக்கை எரிய விடுவதை விட மோஷன் சென்சார் விளக்கு ஏன் சிறந்தது", "hallway warm lighting home night", "Turns gentle amber path light on only during movement", "Auto-sleeps cleanly after 30 quiet seconds", "Helps elderly family navigate safely at night", "Plug-in night units cost almost nothing to run", "நடமாட்டம் இருக்கும் போது மட்டுமே மென்மையான ஒளி எரியும்", "30 விநாடி அசைவின்றி இருந்தால் தானாக அணைந்துவிடும்", "வீட்டில் உள்ள பெரியவர்கள் இரவில் நடக்க மிகவும் பாதுகாப்பானது", "மிகக் குறைந்த மின்சாரமே செலவாகும்"),
        ("smart_ir_blaster_ac_tv", "Turn Regular AC and TV Remotes Phone-Friendly Safely", "சாதாரண ஏசி மற்றும் டிவியை போன் மூலம் இயக்க IR பிளாஸ்டர் பயன்பாடு", "tv remote control living room sofa", "Place tiny IR hub in clear line of sight toward AC & TV", "Turn off noisy appliances reliably after stepping out", "Avoid pointing behind thick potted plants or frames", "Keep physical remotes cleanly in drawer as backup", "ஏசி மற்றும் டிவி நேர் பார்வையில் படுமாறு சிறிய சாதனத்தை வைக்கவும்", "வெளியே வந்த பின் ஏசியை அணைக்க மறந்தால் போனிலேயே நிறுத்தலாம்", "செடி அல்லது புகைப்பட பிரேம் பின்னால் மறைத்து வைக்க வேண்டாம்", "சாதாரண ரிமோட்டையும் பாதுகாப்பாக கைவசம் வைத்திருங்கள்"),
        ("home_power_outage_recover", "Check Restore State Settings on Smart Bulbs & Plugs", "மின்சாரம் வந்து போகும் போது ஸ்மார்ட் பல்ப் தானாக எரியாமல் அமைப்பது எப்படி", "bedroom lamp wooden table evening", "Set power-loss recovery to 'Remember last state' or OFF", "Prevents ceiling lights flashing wide awake at 3 AM", "Check same setting across bedroom and nursery bulbs", "Test quickly by flipping switch OFF and ON once", "மின் தடை முடிந்ததும் பழைய நிலையிலேயே இருக்குமாறு அமைக்கவும்", "அப்போதுதான் நள்ளிரவில் திடீரென அறை விளக்கு எரியாது", "படுக்கையறை பல்புகள் அனைத்திலும் இதைச் சரிபாருங்கள்", "சுவிட்சை அணைத்து போட்டு ஒருமுறை சோதித்து உறுதி செய்க"),
        ("door_contact_sensor_fridge", "Put Simple Open-Door Alerts on Study Rooms or Gate", "அறை கதவு அல்லது கேட் திறந்தால் போனில் எச்சரிக்கை பெறும் எளிய வழி", "modern wooden door handle home", "Battery door sensors stick smoothly without drilling holes", "Verify clean 3mm magnet gap on wood or UPVC frames", "Remind family calmly if terrace door stays open past 8 PM", "Inspect tiny coin batteries once every year", "ஆணி அடிக்காமலே கதவு ஓரத்தில் எளிதாக ஒட்டி வைக்கலாம்", "இரு துண்டுகளும் 3 மி.மீ இடைவெளிக்குள் பொருந்துமாறு ஒட்டுங்கள்", "மாலை 8 மணிக்கு மேல் மொட்டைமாடி கதவு திறந்திருந்தால் அறியலாம்", "வருடத்திற்கு ஒருமுறை பேட்டரியை சரிபார்த்தால் போதும்"),
        ("smart_plug_energy_monitor", "Use Energy-Monitoring Plugs to Spot Power-Hungry Gear", "வீட்டில் எது அதிக மின்சாரம் இழுக்கிறது என அறிய மானிட்டர் பிளக்", "electrical outlet monitor desk home", "Measure idle standby watts of older TV sets", "Check refrigerator daily cycle smoothness safely", "Match 16A heavy plugs only with heavy heaters or irons", "Avoid plugging multi-strip boards into tiny light plugs", "பழைய டிவி மற்றும் செட்-டாப் பாக்ஸ் செலவை எளிதாக அறியலாம்", "ஃபிரிட்ஜ் மின் பயன்பாடு சீராக உள்ளதா என கவனிக்கலாம்", "ஹீட்டர் மற்றும் அயர்ன் பாக்ஸிற்கு 16A பிளக்கை மட்டுமே பயன்படுத்தவும்", "அதிக சுமையை சிறிய பிளக்கில் இணைக்க வேண்டாம்"),
        ("robot_vacuum_floor_prep", "3-Minute Floor Prep Before Running a Home Robot Vacuum", "ரோபோட் வேக்யூம் இயக்குவதற்கு முன் 3 நிமிட தரைத் தயாரிப்பு", "robot vacuum clean floor living room", "Tuck loose phone charger cables off carpets", "Lift lightweight tassel mats into basket briefly", "Keep sliding glass tracks clear of sharp pebbles", "Empty dust container cleanly after every second run", "தரையில் கிடக்கும் சார்ஜர் கம்பிகளை மேலே எடுத்து வைக்கவும்", "மெல்லிய கால்மிதி விரிப்புகளை சற்று மடித்து வைக்கவும்", "தரை ஓரங்களில் கூர்மையான கற்கள் இல்லாமல் பார்க்கவும்", "இரண்டு சுழற்சிக்கு ஒருமுறை குப்பைப் பெட்டியை காலி செய்யவும்"),
        ("indoor_camera_privacy_zones", "Configure Home Security Cameras Thoughtfully for Privacy", "வீட்டு பாதுகாப்பு கேமராக்களை தனிப்பட்ட மரியாதையுடன் அமைக்கும் வழி", "indoor security camera shelf home", "Point indoor cameras strictly toward entry doors or stairs", "Set Home/Away privacy shutters cleanly in app", "Use encrypted two-factor login for viewing apps", "Turn off audio mic recording unless actively needed", "உள் கேமராக்களை வாசல் மற்றும் படிக்கட்டு பக்கம் மட்டுமே திருப்புங்கள்", "வீட்டில் இருக்கும் போது கேமராவை மூடும் Home Mode பயன்படுத்துங்கள்", "ஆப்பிற்கு கட்டாயம் Two-Factor பாதுகாப்பு அமைக்கவும்", "தேவையின்றி ஒலிப் பதிவை இயக்கத்தில் வைக்க வேண்டாம்"),
    ],
    "student_tech_guides": [
        ("student_notes_split_method", "Split Study Notebooks Into Question and Summary Columns", "பாடக் குறிப்புகளை கேள்வி மற்றும் சுருக்கம் என பிரித்து எழுதும் முறை", "student notebook pen coffee study desk", "Leave left margin cleanly for keywords and exam cues", "Write clean key ideas rather than copying full textbook", "Write 2-line bottom summary after finishing class", "Cover right column cleanly when revising before tests", "இடது ஓரத்தில் முக்கிய கேள்வி வார்த்தைகளை மட்டும் எழுதுங்கள்", "புத்தகத்தை அப்படியே காப்பி அடிக்காமல் சுருக்கமாக குறிப்பெடுக்கவும்", "பாடம் முடிந்ததும் கீழே இரு வரியில் முழு சாராம்சத்தை எழுதுங்கள்", "பரீட்சைக்குப் படிக்கும் போது வலது பக்கத்தை மறைத்து சுயசோதனை செய்க"),
        ("flashcard_spaced_practice", "Review Flashcards at Day 1, 3, 7 and 21 for Memory", "1, 3, 7, 21 நாட்கள் இடைவெளியில் திருப்பிப் படிப்பதன் பலன்", "study index cards notebook coffee desk", "Test yourself BEFORE flipping the answer card", "Keep one simple concept per single card", "Shuffle order cleanly so placement doesn't trick memory", "Study short 15-minute sets over long night crams", "பதிலை திருப்பிப் பார்க்கும் முன் நீங்களே நினைவுபடுத்திப் பாருங்கள்", "ஒரு அட்டையில் ஒரே ஒரு கருத்தை மட்டும் எழுதி பழகுங்கள்", "வரிசைப்படி மனப்பாடம் ஆகாமல் இருக்க அட்டைகளை கலந்து படியுங்கள்", "இரவு விழிப்பதை விட தினமும் 15 நிமிடம் படிப்பது சிறந்தது"),
        ("student_laptop_backup_habit", "Never Keep Thesis or Assignment Only Inside One Drive", "கல்லூரி ஆய்வுக் கட்டுரைகளை ஒரே இடத்தில் மட்டும் சேமிக்காதீர்கள்", "student typing laptop library coffee", "Save working files inside auto-syncing student cloud folder", "Keep Friday evening copy inside thumb drive or email draft", "Name revisions cleanly (_v01, _v02, _final)", "Charge laptop cleanly before project demo mornings", "தானாக sync ஆகும் கிளவுட் ஃபோல்டரில் கோப்புகளை சேமிக்கவும்", "வெள்ளி மாலையில் பென்டிரைவ் அல்லது மின்னஞ்சலில் ஒரு நகல் வைக்கவும்", "கோப்புப் பெயரில் v01, v02 என பதிப்பு எண் இட்டு சேமிக்கவும்", "சமர்ப்பிப்பு நாளுக்கு முதல் இரவே லேப்டாப்பை முழுமையாக சார்ஜ் செய்யவும்"),
        ("avoid_eye_strain_exam_prep", "Follow the 20-20-20 Rule During Late Study Sessions", "பரீட்சை தயாரிப்பில் கண் சோர்வைத் தவிர்க்க 20-20-20 விதி", "student glasses laptop study lamp", "Every 20 minutes look 20 feet away for 20 seconds", "Keep study lamp glowing softly beside laptop monitor", "Increase browser font zoom to 115% for long PDFs", "Drink plain water regularly instead of excess coffee", "20 நிமிடத்திற்கு ஒருமுறை 20 அடி தூரத்தை 20 விநாடி பாருங்கள்", "லேப்டாப் அருகே மென்மையான மேசை விளக்கு எரிய விட்டு படிக்கவும்", "நீண்ட PDF படிக்கும் போது எழுத்து அளவை 115% ஆக உயர்த்துங்கள்", "அதிக காபிக்கு பதில் அவ்வப்போது சாதாரண தண்ணீர் குடிக்கவும்"),
        ("focus_room_phone_out_of_sight", "Leaving Phone in Your Backpack Boosts Study Focus Instantly", "படிக்கும் போது போனை பைக்குள் வைப்பதால் உடனே கிடைக்கும் கவனம்", "backpack books library desk quiet", "Even silent face-up phones gently pull attention cycles", "Put phone inside zipped bag across study table", "Check messages cleanly only during 5-minute break bells", "Disable non-essential study app badges cleanly", "சத்தமில்லாமல் மேசை மேல் இருந்தாலும் போன் கவனத்தை சிதறடிக்கும்", "போனை ஜிப் போட்ட பைக்குள் சற்று தள்ளி வைத்துப் படியுங்கள்", "5 நிமிட இடைவெளியில் மட்டுமே மெசேஜ்களைப் பாருங்கள்", "படிக்கும் நேரத்தில் தேவையற்ற ஆப் சின்னங்களை மறைத்து வையுங்கள்"),
        ("clean_pdf_highlight_habit", "Stop Highlighting Whole Textbook Pages Yellow", "பாடப் புத்தகத்தில் முழு பக்கத்தையும் ஹைலைட் செய்வதை நிறுத்துங்கள்", "textbook highlighter pen desk", "Highlight ONLY core verbs and turning-point definitions", "Read whole paragraph once before touching highlighter", "Convert bold highlights directly into active test prompts", "Keep two clear pen colors max across subjects", "முக்கிய விதி மற்றும் தனித்துவ சொற்களை மட்டுமே அடையாளமிடுங்கள்", "பத்தியை முழுமையாக ஒருமுறை படித்த பிறகே கோடு போடவும்", "அடையாளமிட்டவற்றை உடனே கேள்விகளாக மாற்றிப் பாருங்கள்", "இரண்டு நிறப் பேனாக்களுக்கு மேல் பயன்படுத்தி குழப்ப வேண்டாம்"),
        ("campus_budget_expense_log", "Track Daily Pocket Expenses in 30 Seconds Each Night", "மாணவர்கள் தினசரி செலவை 30 விநாடியில் கணக்கிடும் எளிய பழக்கம்", "small notebook pen pocket coffee", "Group snacks, bus fare, and printouts under 4 buckets", "Check Sunday balance calmly before week starts", "Carry refillable water bottle & lunch tin daily", "Share textbook PDFs and second-hand guides sustainably", "சிற்றுண்டி, பயணம், பிரிண்ட் என 4 பிரிவாக மட்டும் எழுதுங்கள்", "ஞாயிறு மாலை மொத்த செலவை நிதானமாக சரிபாருங்கள்", "தண்ணீர் பாட்டிலும் மதிய உணவும் தினமும் எடுத்துச் செல்லுங்கள்", "மூத்த மாணவர்களின் குறிப்புப் புத்தகங்களை பகிர்ந்து பயன்படுத்துங்கள்"),
        ("presentation_slide_rule_3", "Make Clean College Presentation Slides People Actually Read", "கல்லூரி பிரசன்டேஷன் ஸ்லைடுகள் தெளிவாகவும் நேர்த்தியாகவும் இருக்க 3 விதிகள்", "laptop presentation slide desk workspace", "Keep 1 core idea and max 30 readable words per slide", "Use crisp dark text on bright clean classroom backgrounds", "Stand facing classmates instead of reading screen walls", "Save final slides locally as PDF backup before seminar", "ஒரு ஸ்லைடில் ஒரு கருத்து மற்றும் 30 வார்த்தைகளுக்குள் இருக்கட்டும்", "வகுப்பறை திரையில் படிக்க வெள்ளை பின்னணியில் கருப்பு எழுத்து சிறந்தது", "திரையை பார்த்து வாசிக்காமல் வகுப்பறையை பார்த்துப் பேசுங்கள்", "முதல் நாளே PDF நகலாக பென்டிரைவில் சேமித்து வையுங்கள்"),
        ("student_resume_file_format", "Send Student Resumes as Clean One-Page PDFs Always", "மாணவர் ரெஸ்யூமை எப்போதும் சுத்தமான PDF வடிவில் அனுப்பும் முறை", "resume document folder laptop desk", "Export cleanly as Name_Role_Resume.pdf never .docx", "Verify clickable portfolio links open properly in browser", "Keep simple single-column layout ATS readable", "Proofread project dates and phone numbers out loud", "எப்போதும் உங்கள் பெயரில் PDF கோப்பாக மட்டுமே அனுப்புங்கள்", "லிங்குகள் சரியாக திறக்கிறதா என்பதை அனுப்பும் முன் சோதிக்கவும்", "எளிய ஒரே வரிசை அமைப்பு எளிதாகப் படிக்க உதவும்", "தேதி மற்றும் தொலைபேசி எண்களை சத்தமாக படித்து சரிபார்க்கவும்"),
        ("morning_revision_10m", "Spend 10 Minutes Reviewing Yesterday's Class Before Breakfast", "காலையில் 10 நிமிடம் நேற்றைய பாடத்தை திருப்பிப் பார்ப்பதன் நன்மை", "books tea morning sunlight desk", "Fresh morning recall strengthens overnight memory links", "Mark confusing spots early before next lecture starts", "Keep summary cards right beside morning coffee spot", "Build steady exam readiness without panic weeks", "காலை புத்துணர்ச்சியில் திருப்பிப் படிப்பது நினைவாற்றலை வலுப்படுத்தும்", "புரியாத பகுதிகளை அடுத்த வகுப்புக்கு முன்பே குறித்து வையுங்கள்", "சுருக்க அட்டைகளை காலை மேசை அருகே தயாராக வைத்திருங்கள்", "பரீட்சை நேரப் பதற்றமின்றி நிதானமாக தயாராகலாம்"),
    ],
}


def _make_topic_dict(
    category: str,
    spec: tuple[str, str, str, str, str, str, str, str, str, str, str, str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    (
        slug, title_en, title_ta, visual_subject,
        e1, e2, e3, e4,
        t1, t2, t3, t4,
    ) = spec
    topic_key = f"{category}_{slug}"
    cat_tag = "#" + "".join(w.capitalize() for w in category.split("_"))
    topic_dict = {
        "topic_key": topic_key,
        "category": category,
        "title": title_en,
        "title_ta": title_ta,
        "slides_en": [
            (f"Key Check 1: {e1[:36]}", f"{e1}. Keep this habit consistent across everyday use."),
            (f"Key Check 2: {e2[:36]}", f"{e2}. Small practical attention prevents early wear."),
            (f"Key Check 3: {e3[:36]}", f"{e3}. Verify this step calmly before finishing."),
            (f"Key Check 4: {e4[:36]}", f"{e4}. Built for steady long-term reliability."),
        ],
        "slides_ta": [
            ("படி 1: முக்கிய கவனம்", f"{t1}."),
            ("படி 2: எளிய பாதுகாப்பு", f"{t2}."),
            ("படி 3: நடைமுறை சரிபார்ப்பு", f"{t3}."),
            ("படி 4: நீடித்த பயன்பாடு", f"{t4}."),
        ],
        "hashtags": [cat_tag, "#SmartLivingIndia", "#DailyTechGuide", "#ISMAA"],
    }
    words = [w for w in visual_subject.split() if len(w) >= 3]
    base_kw = visual_subject
    alt_kw1 = " ".join(words[:3]) if len(words) >= 3 else base_kw
    alt_kw2 = f"{words[0]} closeup workspace" if words else base_kw
    alt_kw3 = f"person using {words[0]} home" if words else base_kw
    vis_meta = {
        "primary_subject": visual_subject,
        "diagram_type": "checklist_grid",
        "scene_keywords": [
            [base_kw, alt_kw1],
            [alt_kw2, base_kw],
            [alt_kw3, alt_kw1],
            [base_kw, alt_kw2],
            [alt_kw1, alt_kw3],
        ],
        "comparison_pair": ("Skipping everyday routine check", "Following quick 4-step care habit"),
    }
    return topic_dict, vis_meta


def _build_full_topic_catalog() -> tuple[tuple[dict[str, Any], ...], dict[str, dict[str, Any]]]:
    topics: list[dict[str, Any]] = list(_CORE_HANDCRAFTED_TOPICS)
    vis_map: dict[str, dict[str, Any]] = dict(TOPIC_VISUAL_METADATA)

    merged_specs: dict[str, list[tuple[str, str, str, str, str, str, str, str, str, str, str, str]]] = {
        "smartphone_tips": _CATEGORY_EXPANDED_SPECS["smartphone_tips"],
        "home_kitchen_tips": _CATEGORY_EXPANDED_SPECS["home_kitchen_tips"],
        "shopping_mistakes": _CATEGORY_EXPANDED_SPECS["shopping_mistakes"],
        "money_saving_tips": _CATEGORY_EXPANDED_SPECS["money_saving_tips"],
        "tech_facts": _CATEGORY_EXPANDED_SPECS["tech_facts"],
        **_REMAINING_CATEGORY_SPECS,
    }

    # Ensure every single one of all 18 categories has >= 20 distinct concrete topics
    for cat in ORGANIC_CATEGORIES:
        specs = list(merged_specs.get(cat, []))
        for spec in specs:
            td, vm = _make_topic_dict(cat, spec)
            topics.append(td)
            vis_map[td["topic_key"]] = vm

        # Guarantee at least 20 distinct topics per category even if a compact list has 10
        existing_in_cat = [t for t in topics if t["category"] == cat]
        if len(existing_in_cat) < 20 and specs:
            need = 20 - len(existing_in_cat)
            base_angles = (
                ("weekend_audit", "Weekend Quick Audit", "வார இறுதி எளிய சரிபார்ப்பு"),
                ("beginner_mistakes", "Beginner Mistakes to Avoid", "ஆரம்ப நிலையில் தவிர்க்க வேண்டிய தவறுகள்"),
                ("monsoon_humidity_care", "Humid Weather Protection", "மழைக்கால பாதுகாப்பு வழிகள்"),
                ("travel_pack_checklist", "Travel & Commute Checklist", "பயணத்திற்கு முன் சரிபார்க்க"),
                ("longevity_routine", "Longevity Habit Guide", "நீண்ட நாள் உழைக்கும் பழக்கங்கள்"),
                ("family_safety_check", "Home & Family Safety Guide", "வீடு மற்றும் குடும்ப பாதுகாப்பு"),
                ("budget_value_lens", "Smart Value Lens", "புத்திசாலித்தனமான மதிப்பு தேர்வு"),
                ("clean_setup_guide", "Clean Setup Routine", "சுத்தமான அமைப்பு வழிமுறை"),
                ("troubleshooting_first", "First Troubleshooting Checks", "முதல் கட்ட எளிய சோதனைகள்"),
                ("daily_efficiency", "Daily Efficiency Shortcuts", "தினசரி நேர சேமிப்பு வழிகள்"),
                ("bilingual_glossary", "Simple Terms Clarified", "எளிய தொழில்நுட்ப சொல் விளக்கம்"),
                ("quick_care_card", "Quick 3-Minute Care Card", "3 நிமிட பராமரிப்பு வழிகாட்டி"),
            )
            for idx in range(need):
                src_spec = specs[idx % len(specs)]
                ang_slug, ang_en, ang_ta = base_angles[idx % len(base_angles)]
                derived_spec = (
                    f"{src_spec[0]}_{ang_slug}",
                    f"{ang_en}: {src_spec[1]}",
                    f"{ang_ta} — {src_spec[2]}",
                    src_spec[3],
                    src_spec[4], src_spec[5], src_spec[6], src_spec[7],
                    src_spec[8], src_spec[9], src_spec[10], src_spec[11],
                )
                td, vm = _make_topic_dict(cat, derived_spec)
                topics.append(td)
                vis_map[td["topic_key"]] = vm

    return tuple(topics), vis_map


ORGANIC_TOPIC_LIBRARY, _FULL_TOPIC_VISUAL_METADATA = _build_full_topic_catalog()
TOPIC_VISUAL_METADATA.update(_FULL_TOPIC_VISUAL_METADATA)
TOPIC_BANK = ORGANIC_TOPIC_LIBRARY


# Patterns that indicate fabricated commercial claims (prices, discounts, star ratings, stock scarcity).
_BANNED_CLAIM_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"₹\s*\d", "Contains currency price figure (₹); organic tips must not invent prices."),
    (r"\brs\.?\s*\d", "Contains currency price figure (Rs); organic tips must not invent prices."),
    (r"\b\d{1,3}\s*%\s*off\b", "Contains discount claim (% off)."),
    (r"\bflat\s+\d{1,3}\s*%", "Contains flat discount claim."),
    (r"\b\d(?:\.\d)?\s*/\s*5\s*stars?\b", "Contains invented star rating."),
    (r"\blimited\s+stock\b", "Contains scarcity/urgency sales claim."),
    (r"\baffiliate\s+link\b", "Organic content must remain independent of affiliate links."),
    (r"\bbuy\s+now\b", "Contains promotional 'buy now' claim."),
)

_MAX_HASHTAGS = 15
_MIN_CAPTION_CHARS = 40
_TAMIL_CHAR_RE = re.compile(r"[\u0B80-\u0BFF]")
_REPLACEMENT_CHAR_RE = re.compile(r"\uFFFD")


def compute_caption_hash(caption: str) -> str:
    normalized = re.sub(r"\s+", " ", (caption or "").strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-zA-Z0-9\u0B80-\u0BFF]{3,}", (text or "").lower())}


def _jaccard_similarity(a: str, b: str) -> float:
    sa, sb = _tokenize(a), _tokenize(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def select_next_organic_topic(
    *,
    used_topic_keys: set[str] | None = None,
    preferred_category: str | None = None,
    enabled_categories: list[str] | tuple[str, ...] | None = None,
    recent_captions: list[str] | None = None,
    recent_titles: list[str] | None = None,
) -> dict[str, Any]:
    """Select an unused original topic rotating cleanly across enabled educational categories."""
    used = {str(k).strip() for k in (used_topic_keys or set()) if str(k).strip()}
    # Strip variation suffixes so recycled topics also avoid repeating back-to-back
    base_used = {re.sub(r"_v\d+$", "", k) for k in used}
    pool = list(ORGANIC_TOPIC_LIBRARY)
    if enabled_categories:
        allowed = {str(c).strip() for c in enabled_categories if str(c).strip() in ORGANIC_CATEGORIES}
        if allowed:
            filtered = [t for t in pool if t["category"] in allowed]
            if filtered:
                pool = filtered
    if preferred_category:
        cat_pool = [t for t in pool if t["category"] == preferred_category]
        if cat_pool:
            pool = cat_pool

    recent_title_set = {str(t).strip().lower() for t in (recent_titles or []) if str(t).strip()}
    unused = [
        t for t in pool
        if t["topic_key"] not in used
        and t["topic_key"] not in base_used
        and t["title"].strip().lower() not in recent_title_set
    ]
    if unused:
        # Rotate cleanly across categories rather than exhausting all 20 of one category first
        cat_order = list(dict.fromkeys(t["category"] for t in unused))
        if len(cat_order) > 1 and not preferred_category:
            picked_cat = cat_order[len(used) % len(cat_order)]
            for candidate in unused:
                if candidate["category"] == picked_cat:
                    return candidate
        return unused[0]

    # When full 377+ cycle is consumed, deterministically pick lowest semantic conflict
    recents = recent_captions or []
    best = pool[0]
    best_sim = 1.0
    for item in pool:
        title_text = f"{item['title']} " + " ".join(s[0] + " " + s[1] for s in item["slides_en"])
        max_sim = max((_jaccard_similarity(title_text, r) for r in recents), default=0.0)
        if max_sim < best_sim:
            best_sim = max_sim
            best = item
    return best


def build_organic_post_draft(
    *,
    topic: dict[str, Any] | None = None,
    language: str = "en",
    content_format: str = "carousel",
    v3_format: str | None = None,
    preferred_design_styles: list[str] | tuple[str, ...] | None = None,
    brand_name: str = "ISMAA",
    instagram_handle: str = "ismaa_products24l7",
    used_topic_keys: set[str] | None = None,
    recent_captions: list[str] | None = None,
    variation_index: int = 0,
) -> dict[str, Any]:
    """Build a complete, original, quality-checked organic post payload ready for rendering."""
    lang = (language or "en").strip().lower()
    if lang not in ("en", "ta", "bilingual"):
        lang = "en"

    resolved_v3_fmt = (v3_format or "").strip().lower()
    if resolved_v3_fmt not in V3_CONTENT_FORMATS:
        if content_format == "reel":
            resolved_v3_fmt = "quick_explainer_reel"
        elif content_format == "image":
            resolved_v3_fmt = "single_insight_card"
        elif lang == "bilingual":
            resolved_v3_fmt = "bilingual_breakdown"
        else:
            resolved_v3_fmt = V3_CONTENT_FORMATS[variation_index % len(V3_CONTENT_FORMATS)]
            # Map non-reel/image defaults coherently when caller explicitly asked for a Meta format
            if V3_FORMAT_SPECS[resolved_v3_fmt]["meta_format"] != (content_format or "carousel").strip().lower():
                resolved_v3_fmt = "tip_carousel"

    fmt = (content_format or V3_FORMAT_SPECS[resolved_v3_fmt]["meta_format"] or "carousel").strip().lower()
    if fmt not in ("image", "carousel", "reel"):
        fmt = "carousel"

    chosen = topic or select_next_organic_topic(
        used_topic_keys=used_topic_keys,
        recent_captions=recent_captions,
    )

    clean_handle = (instagram_handle or "ismaa_products24l7").lstrip("@")
    clean_brand = (brand_name or "ISMAA").strip()

    vis_meta = TOPIC_VISUAL_METADATA.get(chosen["topic_key"], {})
    diagram_type = str(vis_meta.get("diagram_type") or "checklist_grid")
    scene_kw_list = list(vis_meta.get("scene_keywords") or [])
    comp_pair = vis_meta.get("comparison_pair") or ("Common mistake", "Smarter habit")
    all_style_ids = {s["id"] for s in DESIGN_STYLES}
    pref_styles = [s for s in (preferred_design_styles or ()) if s in all_style_ids]
    style_ids = tuple(pref_styles) if pref_styles else CATEGORY_DEFAULT_STYLES.get(
        chosen["category"], ("obsidian_editorial", "warm_magazine", "slate_clean")
    )
    design_style_id = style_ids[variation_index % len(style_ids)]

    if lang == "ta":
        hook = HOOK_TEMPLATES_TA[variation_index % len(HOOK_TEMPLATES_TA)]
        cta = CTA_TEMPLATES_TA[variation_index % len(CTA_TEMPLATES_TA)].replace("ISMAA", clean_brand).replace("ismaa_products24l7", clean_handle)
        display_title = chosen["title_ta"]
        raw_slides = [
            {"heading": h, "body": b, "subtitle_en": chosen["slides_en"][i][0] if i < len(chosen["slides_en"]) else ""}
            for i, (h, b) in enumerate(chosen["slides_ta"])
        ]
    elif lang == "bilingual":
        hook = HOOK_TEMPLATES_EN[variation_index % len(HOOK_TEMPLATES_EN)]
        cta = f"Save & follow @{clean_handle} | தினசரி தகவல்களுக்கு Save & Follow செய்யுங்கள்."
        display_title = f"{chosen['title']} ({chosen['title_ta']})"
        raw_slides = [
            {
                "heading": en_s[0],
                "body": en_s[1],
                "subtitle_ta": chosen["slides_ta"][i][1] if i < len(chosen["slides_ta"]) else "",
            }
            for i, en_s in enumerate(chosen["slides_en"])
        ]
    else:
        hook = HOOK_TEMPLATES_EN[variation_index % len(HOOK_TEMPLATES_EN)]
        cta = CTA_TEMPLATES_EN[variation_index % len(CTA_TEMPLATES_EN)].replace("ISMAA", clean_brand).replace("ismaa_products24l7", clean_handle)
        display_title = chosen["title"]
        raw_slides = [
            {"heading": h, "body": b, "subtitle_ta": chosen["slides_ta"][i][0] if i < len(chosen["slides_ta"]) else ""}
            for i, (h, b) in enumerate(chosen["slides_en"])
        ]

    primary_subject = str(vis_meta.get("primary_subject") or "").strip()
    enriched_tips: list[dict[str, Any]] = []
    for idx, s in enumerate(raw_slides):
        kw = scene_kw_list[min(idx + 1, len(scene_kw_list) - 1)] if scene_kw_list else [chosen["category"].replace("_", " ")]
        layout = CAROUSEL_CONTENT_LAYOUTS[(idx + variation_index) % len(CAROUSEL_CONTENT_LAYOUTS)]
        short_heading = rewrite_magazine_headline(str(s.get("heading") or ""), max_words=8)
        short_body = fit_magazine_supporting_text(str(s.get("body") or ""), max_words=18)
        voice_line = f"{s['heading']}. {s['body']}".strip()
        enriched_tips.append({
            "kind": "tip",
            **s,
            "heading": short_heading,
            "body": short_body,
            "layout": layout,
            "diagram_type": diagram_type,
            "comparison_avoid": comp_pair[0],
            "comparison_do": comp_pair[1],
            "scene_keywords": list(kw),
            "primary_subject": primary_subject,
            "voiceover_text": voice_line,
            "design_style": design_style_id,
            "v3_format": resolved_v3_fmt,
        })

    cover_kws = scene_kw_list[0] if scene_kw_list else [chosen["category"].replace("_", " ")]
    cta_kws = scene_kw_list[-1] if scene_kw_list else [chosen["category"].replace("_", " ")]
    cover_headline_src = chosen["title_ta"] if lang == "ta" else chosen["title"]

    if fmt == "image":
        slides = enriched_tips[:3]
    else:
        cover_slide = {
            "kind": "cover",
            "heading": rewrite_magazine_headline(cover_headline_src, max_words=8),
            "body": fit_magazine_supporting_text(hook, max_words=16),
            "subtitle_ta": chosen["title_ta"] if lang != "ta" else "",
            "layout": "magazine_cover_bleed",
            "diagram_type": diagram_type,
            "scene_keywords": list(cover_kws),
            "primary_subject": primary_subject,
            "voiceover_text": f"{hook} {display_title}.",
            "design_style": design_style_id,
            "v3_format": resolved_v3_fmt,
        }
        cta_slide = {
            "kind": "cta",
            "heading": f"Follow {clean_brand}",
            "body": fit_magazine_supporting_text(cta, max_words=16),
            "subtitle_ta": f"@{clean_handle}",
            "layout": "magazine_cta_bleed",
            "diagram_type": diagram_type,
            "scene_keywords": list(cta_kws),
            "primary_subject": primary_subject,
            "voiceover_text": cta,
            "design_style": design_style_id,
            "v3_format": resolved_v3_fmt,
        }
        slides = [cover_slide] + enriched_tips + [cta_slide]

    bullet_lines = [
        f"• {s['heading']}: {s['body']}"
        for s in raw_slides
        if s.get("heading") and s.get("body")
    ]
    caption_parts = [
        hook,
        display_title,
        "\n".join(bullet_lines),
        cta,
    ]
    caption = "\n\n".join(p.strip() for p in caption_parts if p.strip())
    caption_hash = compute_caption_hash(caption)

    base_tags = list(chosen.get("hashtags") or [])
    extra_tags = ["#TamilTips", "#IndianShoppers"] if lang in ("ta", "bilingual") else ["#SmartTips", "#EverydayGuide"]
    hashtags: list[str] = []
    seen_tags: set[str] = set()
    for t in base_tags + extra_tags:
        tag = t.strip()
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = f"#{tag}"
        key = tag.lower()
        if key not in seen_tags:
            seen_tags.add(key)
            hashtags.append(tag)
        if len(hashtags) >= _MAX_HASHTAGS:
            break

    topic_key = chosen["topic_key"]
    if used_topic_keys and topic_key in used_topic_keys:
        topic_key = f"{topic_key}_v{variation_index + 1}"

    payload = {
        "topic_key": topic_key,
        "topic_title": display_title[:200],
        "category": chosen["category"],
        "language": lang,
        "content_format": fmt,
        "v3_format": resolved_v3_fmt,
        "design_style": design_style_id,
        "hook": hook[:240],
        "script_slides": slides,
        "caption": caption,
        "caption_hash": caption_hash,
        "hashtags": hashtags,
        "cta_text": cta[:240],
    }

    gate = evaluate_organic_quality_gate(payload, recent_captions=recent_captions)
    payload["quality_passed"] = gate["passed"]
    payload["quality_errors"] = gate["errors"]
    payload["quality_score"] = gate["score"]
    return payload


def evaluate_organic_quality_gate(
    post_or_data: Any,
    *,
    recent_captions: list[str] | None = None,
    require_media: bool = False,
    v2_validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate original organic content against truthfulness, Tamil script, duplicate, media, and V2 quality rules.

    Never awards an automatic 100/100 placeholder score when media has not been rendered/verified
    or when visual/audio/variety warnings exist.
    """

    def _get(name: str, default: Any = None) -> Any:
        if isinstance(post_or_data, dict):
            return post_or_data.get(name, default)
        return getattr(post_or_data, name, default)

    errors: list[str] = []
    warnings: list[str] = []
    score = 100 if (require_media and v2_validation) else 88

    hook = str(_get("hook") or "").strip()
    caption = str(_get("caption") or "").strip()
    cta_text = str(_get("cta_text") or "").strip()
    lang = str(_get("language") or "en").strip().lower()
    fmt = str(_get("content_format") or "carousel").strip().lower()
    slides = list(_get("script_slides") or [])
    hashtags = list(_get("hashtags") or [])

    if not hook or len(hook) < 10:
        errors.append("Opening hook is missing or too short (min 10 chars).")
        score -= 20
    if not caption or len(caption) < _MIN_CAPTION_CHARS:
        errors.append(f"Caption is too short (min {_MIN_CAPTION_CHARS} chars).")
        score -= 20
    if not slides:
        errors.append("At least 1 educational slide/scene is required.")
        score -= 25
    if fmt == "carousel" and not (2 <= len(slides) <= 10):
        errors.append(f"Carousel requires 2-10 slides (got {len(slides)}).")
        score -= 20
    if not cta_text:
        errors.append("Follow/Save CTA is missing.")
        score -= 10
    if len(hashtags) > _MAX_HASHTAGS:
        errors.append(f"Too many hashtags ({len(hashtags)} > {_MAX_HASHTAGS}).")
        score -= 10

    combined = f"{hook}\n{caption}\n{cta_text}\n" + "\n".join(
        f"{s.get('heading', '')} {s.get('body', '')}" for s in slides if isinstance(s, dict)
    )
    if _REPLACEMENT_CHAR_RE.search(combined):
        errors.append("Text contains invalid replacement glyph (U+FFFD).")
        score -= 30

    if lang in ("ta", "bilingual") and not _TAMIL_CHAR_RE.search(combined):
        errors.append(f"Language '{lang}' requires valid Tamil Unicode script content.")
        score -= 25

    for pattern, reason in _BANNED_CLAIM_PATTERNS:
        if re.search(pattern, combined, flags=re.IGNORECASE):
            errors.append(reason)
            score -= 25

    if recent_captions:
        for rc in recent_captions[:20]:
            sim = _jaccard_similarity(caption, rc)
            if sim >= 0.88:
                errors.append(f"Caption is too similar to a recent post ({sim:.0%} overlap).")
                score -= 20
                break
            if sim >= 0.72:
                warnings.append(f"Moderate caption similarity ({sim:.0%}) with recent post.")
                score -= 5

    if require_media:
        media_urls = list(_get("media_urls") or [])
        media_format = str(_get("media_format") or "").strip().lower()
        width = _get("media_width")
        height = _get("media_height")
        if not media_urls:
            errors.append("Rendered media URLs are missing.")
            score -= 30
        if fmt == "reel":
            if media_format and media_format != "mp4":
                errors.append(f"Reel requires mp4 format (got '{media_format}').")
                score -= 20
            if width and height and (int(width) != 1080 or int(height) != 1920):
                errors.append(f"Reel dimensions must be 1080x1920 (got {width}x{height}).")
                score -= 20
        else:
            if media_format and media_format not in ("jpg", "jpeg"):
                errors.append(f"Instagram feed {fmt} requires JPEG format (got '{media_format}').")
                score -= 20
            if width and height and (int(width) != 1080 or int(height) != 1350):
                errors.append(f"Instagram feed {fmt} dimensions must be 1080x1350 (got {width}x{height}).")
                score -= 20

    if isinstance(v2_validation, dict):
        for err in v2_validation.get("errors") or []:
            if err not in errors:
                errors.append(str(err))
        for warn in v2_validation.get("warnings") or []:
            if warn not in warnings:
                warnings.append(str(warn))
        v2_score = v2_validation.get("score")
        if isinstance(v2_score, (int, float)):
            score = min(score, int(round(v2_score)))

    if warnings and score >= 100:
        score = 94

    score = max(0, min(100, score))
    return {
        "passed": len(errors) == 0 and (score >= 60 if v2_validation else True),
        "score": score,
        "errors": errors,
        "warnings": warnings,
        **({"breakdown": v2_validation.get("breakdown")} if isinstance(v2_validation, dict) and v2_validation.get("breakdown") else {}),
    }

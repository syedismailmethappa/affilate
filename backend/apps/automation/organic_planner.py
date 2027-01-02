"""Independent, zero-cost Organic Content Planner & Quality Gate.

Generates original educational Instagram content topics, hooks, carousel slides,
Reel subtitle cues, captions, CTAs, and hashtags in English, Tamil, and Bilingual modes.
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
)

HOOK_TEMPLATES_EN: tuple[str, ...] = (
    "Here is the quick check most buyers skip.",
    "One tiny habit that saves you from an early replacement.",
    "Before you tap buy, take 20 seconds to check this.",
    "Why this everyday gadget stops working sooner than expected.",
    "Three practical clues worth spotting right away.",
    "A simple rule that keeps your setup dependable.",
    "If you use this every day, this detail matters most.",
)

HOOK_TEMPLATES_TA: tuple[str, ...] = (
    "வாங்கும் முன் இந்த 20 விநாடி சரிபார்ப்பை பாருங்கள்!",
    "பெரும்பாலானோர் கவனிக்காத ஒரு முக்கிய விஷயம்.",
    "தினமும் பயன்படுத்தும் சாதனங்களில் இந்தத் தவறை தவிர்க்கவும்.",
    "பணம் வீணாகாமல் இருக்க இந்த எளிய வழியை பின்பற்றுங்கள்.",
    "உங்கள் சாதனம் நீண்ட நாள் உழைக்க இதுதான் சுலபமான வழி.",
    "இதை தெரிந்து கொண்டால் அடுத்த தேர்வு இன்னும் எளிதாக இருக்கும்.",
)

CTA_TEMPLATES_EN: tuple[str, ...] = (
    "Save this checklist for the next time you compare options. More practical guides on @ismaa_products24l7.",
    "Send this to someone planning an upgrade this week — follow ISMAA for everyday tech clarity.",
    "Bookmark this so it is handy when you need it. Daily tips at @ismaa_products24l7.",
    "Which check do you usually look at first? Keep this saved with ISMAA.",
)

CTA_TEMPLATES_TA: tuple[str, ...] = (
    "அடுத்த முறை வாங்கும்போது பயன்பட Save செய்யுங்கள். தினசரி வழிகாட்டுதலுக்கு @ismaa_products24l7.",
    "உங்கள் நண்பர் யாராவது இதைத் தேடிக்கொண்டிருந்தால் பகிருங்கள் — ISMAA.",
    "மறக்காமல் இருக்க Bookmark செய்து கொள்ளுங்கள். பயனுள்ள தகவல்களுக்கு ISMAA-வை பின்தொடருங்கள்.",
)

# 7 rotating editorial design styles (light + dark magazine variety — zero repetitive single card style)
DESIGN_STYLES: tuple[dict[str, str], ...] = (
    {"id": "obsidian_editorial", "bg": "#0B1120", "surface": "#131D33", "accent": "#38BDF8", "text": "#F8FAFC", "muted": "#CBD5E1", "mode": "dark"},
    {"id": "warm_magazine", "bg": "#FAF7F2", "surface": "#FFFFFF", "accent": "#D97706", "text": "#1C1917", "muted": "#57534E", "mode": "light"},
    {"id": "slate_clean", "bg": "#F1F5F9", "surface": "#FFFFFF", "accent": "#0F766E", "text": "#0F172A", "muted": "#475569", "mode": "light"},
    {"id": "emerald_modern", "bg": "#071A16", "surface": "#0E2923", "accent": "#34D399", "text": "#F8FAFC", "muted": "#A7F3D0", "mode": "dark"},
    {"id": "crimson_alert", "bg": "#1A0D12", "surface": "#2A151D", "accent": "#FB7185", "text": "#FFF1F2", "muted": "#FECDD3", "mode": "dark"},
    {"id": "cobalt_minimal", "bg": "#EEF2FF", "surface": "#FFFFFF", "accent": "#4338CA", "text": "#1E1B4B", "muted": "#4338CA", "mode": "light"},
    {"id": "amber_studio", "bg": "#16110A", "surface": "#241B10", "accent": "#FBBF24", "text": "#FFFBEB", "muted": "#FDE68A", "mode": "dark"},
)

CATEGORY_DEFAULT_STYLES: dict[str, tuple[str, ...]] = {
    "smartphone_tips": ("obsidian_editorial", "slate_clean", "cobalt_minimal"),
    "gadget_buying_guides": ("cobalt_minimal", "obsidian_editorial", "amber_studio"),
    "home_kitchen_tips": ("warm_magazine", "emerald_modern", "slate_clean"),
    "shopping_mistakes": ("crimson_alert", "warm_magazine", "obsidian_editorial"),
    "money_saving_tips": ("emerald_modern", "warm_magazine", "slate_clean"),
    "tech_facts": ("obsidian_editorial", "cobalt_minimal", "slate_clean"),
    "product_selection_guides": ("slate_clean", "amber_studio", "cobalt_minimal"),
    "tamil_english_education": ("amber_studio", "warm_magazine", "obsidian_editorial"),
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

    # Step 1: Trim verbose tutorial openers while preserving full topic meaning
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
            # Capitalize first ASCII letter if lowered
            candidate = updated[0].upper() + updated[1:] if len(updated) > 1 else updated.upper()
            if len(candidate.split()) <= max_words:
                return candidate

    # Step 2: Strip conversational parentheticals or subtitle suffixes after punctuation
    no_paren = re.sub(r"\s*\([^)]*\)\s*", " ", candidate).strip()
    no_paren = re.sub(r"\s+", " ", no_paren)
    if 3 <= len(no_paren.split()) <= max_words:
        return no_paren
    candidate = no_paren or candidate

    # Step 3: Trim weak filler words if just 1-2 words over
    fillers = {"that", "really", "actually", "very", "just", "always", "worth", "checking", "today"}
    c_words = candidate.split()
    if len(c_words) > max_words:
        filtered = [w for w in c_words if w.lower().strip(",.;:!?") not in fillers]
        if 3 <= len(filtered) <= max_words:
            return " ".join(filtered)

    # Step 4: Prefer clean clause boundary (colon, dash, comma) rather than slicing mid-sentence
    for sep in (":", "—", "–", ","):
        if sep in candidate:
            head = candidate.split(sep, 1)[0].strip()
            if 3 <= len(head.split()) <= max_words:
                return head

    # Final fallback: step back from dangling prepositions/articles rather than leaving broken phrasing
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
    # Prefer the first complete sentence if it fits within budget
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

# Original educational topic catalog — strictly fact-safe, zero invented prices/discounts/specs.
ORGANIC_TOPIC_LIBRARY: tuple[dict[str, Any], ...] = (
    # --- 1. smartphone_tips ---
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
    # --- 2. gadget_buying_guides ---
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
    # --- 3. home_kitchen_tips ---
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
    # --- 4. shopping_mistakes ---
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
    # --- 5. money_saving_tips ---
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
    # --- 6. tech_facts ---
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
    # --- 7. product_selection_guides ---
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
    # --- 8. tamil_english_education ---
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
    recent_captions: list[str] | None = None,
) -> dict[str, Any]:
    """Select an unused original topic rotating across all 8 educational categories."""
    used = {str(k).strip() for k in (used_topic_keys or set()) if str(k).strip()}
    pool = list(ORGANIC_TOPIC_LIBRARY)
    if preferred_category:
        cat_pool = [t for t in pool if t["category"] == preferred_category]
        if cat_pool:
            pool = cat_pool

    unused = [t for t in pool if t["topic_key"] not in used]
    if unused:
        return unused[0]

    # When full cycle is consumed, deterministically recycle least-recently-conflicting topic
    # while caller attaches a unique variation suffix to topic_key/hook/caption.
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
    fmt = (content_format or "carousel").strip().lower()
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
    style_ids = CATEGORY_DEFAULT_STYLES.get(chosen["category"], ("obsidian_editorial", "warm_magazine", "slate_clean"))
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

    # Attach scene-specific keywords anchored to the main topic subject, full-bleed layouts & clean headlines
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

    # Fold real FFmpeg/ffprobe/visual/audio quality metrics when supplied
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

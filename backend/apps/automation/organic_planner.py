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
    "Stop scrolling — check this before your next purchase.",
    "Most shoppers miss this simple rule.",
    "Save this checklist before you buy anything online.",
    "Quick 30-second guide that saves real money.",
    "A small habit that makes everyday tech last longer.",
)

HOOK_TEMPLATES_TA: tuple[str, ...] = (
    "அடுத்த முறை வாங்கும் முன் இதை கவனியுங்கள்!",
    "பெரும்பாலானோர் செய்யும் இந்தத் தவறை தவிர்க்கவும்.",
    "உடனே Save செய்து கொள்ளுங்கள் — பயனுள்ள தகவல்!",
    "ஸ்மார்ட்டாக தேர்வு செய்ய 3 எளிய வழிகள்.",
    "தினசரி பயன்படுத்தும் சாதனங்களை பாதுகாக்கும் வழி.",
)

CTA_TEMPLATES_EN: tuple[str, ...] = (
    "Save this guide for your next purchase & follow ISMAA for daily smart-buying tips.",
    "Share this with a friend who shops online & follow @ismaa_products24l7.",
    "Bookmark this post so you never forget these checks. Follow ISMAA!",
)

CTA_TEMPLATES_TA: tuple[str, ...] = (
    "இந்த பதிவை Save செய்து, நண்பர்களுக்கும் பகிருங்கள்! தினசரி தகவல்களுக்கு ISMAA-வை Follow செய்யுங்கள்.",
    "பயனுள்ளதாக இருந்ததா? Save செய்யவும் & @ismaa_products24l7 பக்கத்தை Follow செய்யுங்கள்.",
)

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

    if lang == "ta":
        hook = HOOK_TEMPLATES_TA[variation_index % len(HOOK_TEMPLATES_TA)]
        cta = CTA_TEMPLATES_TA[variation_index % len(CTA_TEMPLATES_TA)]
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

    if fmt == "image":
        slides = raw_slides[:3]
    else:
        # Carousel (cover + content + CTA) or Reel (hook + points + CTA)
        cover_slide = {
            "kind": "cover",
            "heading": display_title,
            "body": hook,
            "subtitle_ta": chosen["title_ta"] if lang != "ta" else "",
        }
        cta_slide = {
            "kind": "cta",
            "heading": f"Follow {clean_brand}",
            "body": cta,
            "subtitle_ta": f"@{clean_handle}",
        }
        slides = [cover_slide] + [{"kind": "tip", **s} for s in raw_slides] + [cta_slide]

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
) -> dict[str, Any]:
    """Validate original organic content against truthfulness, Tamil script, duplicate, and format rules."""

    def _get(name: str, default: Any = None) -> Any:
        if isinstance(post_or_data, dict):
            return post_or_data.get(name, default)
        return getattr(post_or_data, name, default)

    errors: list[str] = []
    warnings: list[str] = []
    score = 100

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

    score = max(0, min(100, score))
    return {
        "passed": len(errors) == 0,
        "score": score,
        "errors": errors,
        "warnings": warnings,
    }

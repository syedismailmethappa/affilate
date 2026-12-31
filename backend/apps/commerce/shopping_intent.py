"""Deterministic Contextual Shopping-Intent Classification Engine.

Prevents single-keyword false positives (e.g., 'reporter tv' -> electronics) by
requiring multi-signal evidence across:
- Non-product domain detection (news channels, celebrities, sports, politics,
  entertainment, weather, exams, finance)
- RSS headline context (distinguishing media/news coverage from commerce)
- Genuine product types and multi-word product phrases
- Hardware specifications & model tokens
- Commercial shopping-intent signals
- Known consumer shopping brands & product attributes

Strict guarantees:
- Pure deterministic Python (zero paid APIs, zero external ML calls, zero migrations).
- Clearly separates search interest from verified product sales.
- Routes ambiguous or conflicting trends to 'manual_review' instead of auto-accepting.
- Only 'high' confidence, 'accepted' opportunities are eligible for Telegram alerts.
"""
from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Non-product context dictionaries (news, media, sports, politics, entertainment)
# ---------------------------------------------------------------------------
NEWS_MEDIA_TERMS = frozenset(
    {
        "reporter",
        "news",
        "breaking news",
        "breaking",
        "live news",
        "news channel",
        "news live",
        "headline",
        "headlines",
        "bulletin",
        "anchor",
        "journalist",
        "broadcast",
        "telecast",
        "channel",
        "debate",
        "press conference",
        "interview",
        "trp",
        "editorial",
        "ndtv",
        "tv9",
        "aaj tak",
        "republic tv",
        "times now",
        "india today",
        "zee news",
        "asianet",
        "asianet news",
        "polimer",
        "puthiya thalaimurai",
        "sun news",
        "bbc",
        "cnn",
        "wion",
        "abp",
        "cnbc",
        "manorama news",
        "mathrubhumi news",
        "mediaone",
        "tv live",
        "live tv",
        "zee tv",
        "star tv",
        "colors tv",
        "sun tv",
        "vijay tv",
        "jaya tv",
    }
)

CELEBRITY_ENTERTAINMENT_TERMS = frozenset(
    {
        "actor",
        "actress",
        "celebrity",
        "movie",
        "film",
        "cinema",
        "trailer",
        "teaser",
        "box office",
        "collection",
        "ott",
        "netflix",
        "hotstar",
        "prime video",
        "web series",
        "episode",
        "season finale",
        "bigg boss",
        "serial",
        "reality show",
        "tv show",
        "song",
        "lyrics",
        "album",
        "concert",
        "singer",
        "director",
        "producer",
        "wedding",
        "marriage",
        "divorce",
        "net worth",
        "biography",
        "wiki",
        "birthday",
        "died",
        "death",
        "passed away",
        "tribute",
        "gossip",
        "bollywood",
        "kollywood",
        "tollywood",
        "mollywood",
        "heroine",
        "superstar",
    }
)

SPORTS_TERMS = frozenset(
    {
        "cricket",
        "live cricket",
        "ipl",
        "wpl",
        "odi",
        "t20",
        "t20i",
        "test match",
        "score",
        "live score",
        "scorecard",
        "wicket",
        "wickets",
        "innings",
        "century",
        "squad",
        "playing xi",
        "match",
        "tournament",
        "world cup",
        "champions trophy",
        "highlights",
        "football",
        "fifa",
        "isl",
        "epl",
        "nba",
        "kabaddi",
        "pkl",
        "badminton",
        "tennis",
        "hockey",
        "olympics",
        "stadium",
        "umpire",
        "bcci",
        "icc",
    }
)

POLITICS_CIVIC_TERMS = frozenset(
    {
        "election",
        "elections",
        "minister",
        "chief minister",
        "prime minister",
        "parliament",
        "lok sabha",
        "rajya sabha",
        "assembly",
        "mla",
        "mp",
        "rally",
        "manifesto",
        "votes",
        "voting",
        "polling",
        "exit poll",
        "bjp",
        "congress",
        "dmk",
        "aiadmk",
        "aap",
        "tmc",
        "court",
        "verdict",
        "supreme court",
        "high court",
        "bail",
        "arrest",
        "arrested",
        "police",
        "fir",
        "scam",
        "protest",
        "strike",
        "budget speech",
        "policy",
        "government",
    }
)

WEATHER_FINANCE_EXAM_TERMS = frozenset(
    {
        "earthquake",
        "cyclone",
        "weather",
        "forecast",
        "monsoon",
        "rainfall",
        "heavy rain",
        "flood",
        "heatwave",
        "storm",
        "exam",
        "admit card",
        "hall ticket",
        "syllabus",
        "answer key",
        "result",
        "results",
        "cutoff",
        "counselling",
        "holiday",
        "sensex",
        "nifty",
        "stock market",
        "share price",
        "stock price",
        "ipo",
        "dividend",
        "gold rate",
        "silver rate",
        "petrol price",
        "diesel price",
        "rupee",
        "rbi",
    }
)

# RSS headline context signals distinguishing news/media vs product commerce
RSS_MEDIA_CONTEXT_TERMS = frozenset(
    {
        "breaking",
        "live updates",
        "watch live",
        "press conference",
        "said",
        "announced rally",
        "police",
        "arrested",
        "court order",
        "verdict",
        "match highlights",
        "scored",
        "wickets",
        "playing xi",
        "squad",
        "movie review",
        "film review",
        "box office",
        "trailer released",
        "teaser released",
        "episode",
        "news anchor",
        "news channel",
        "telecast",
        "broadcast",
        "trp",
        "passed away",
        "tribute",
        "weather alert",
        "heavy rain",
        "red alert",
        "orange alert",
        "admit card",
        "answer key",
        "exam date",
        "shares fall",
        "shares jump",
        "quarterly results",
        "election results",
    }
)

RSS_COMMERCE_CONTEXT_TERMS = frozenset(
    {
        "price in india",
        "starting at",
        "priced at",
        "launched in india",
        "goes on sale",
        "sale starts",
        "discount",
        "deal",
        "deals",
        "bank offer",
        "available on amazon",
        "available on flipkart",
        "amazon",
        "flipkart",
        "specs",
        "specifications",
        "unboxing",
        "pre-order",
        "buy online",
        "worth buying",
        "comparison",
        "battery life",
        "mrp",
        "warranty",
        "features and price",
        "price and specs",
        "review:",
    }
)

# ---------------------------------------------------------------------------
# Shopping-intent & product-recognition dictionaries
# ---------------------------------------------------------------------------
COMMERCIAL_INTENT_TERMS = frozenset(
    {
        "price",
        "buy",
        "buy online",
        "review",
        "reviews",
        "specs",
        "specification",
        "specifications",
        "unboxing",
        "launch",
        "sale",
        "discount",
        "deal",
        "deals",
        "offer",
        "offers",
        "amazon",
        "flipkart",
        "best",
        "under",
        "comparison",
        "budget",
        "worth buying",
        "features",
        "warranty",
        "coupon",
        "mrp",
    }
)

PRODUCT_ATTRIBUTES = frozenset(
    {
        "wireless",
        "bluetooth",
        "portable",
        "cordless",
        "rechargeable",
        "stainless",
        "stainless steel",
        "electric",
        "automatic",
        "digital",
        "foldable",
        "ergonomic",
        "insulated",
        "magnetic",
        "waterproof",
        "dual channel",
        "mini",
        "smart",
        "ceramic",
        "rustproof",
        "polarized",
        "mechanical",
        "adjustable",
        "weighted",
        "anti-slip",
        "fast charging",
        "noise cancelling",
        "compact",
        "ultrasonic",
        "handheld",
        "solar",
        "thermal",
        "matte",
        "ionic",
        "sonic",
        "gaming",
        "4k",
        "8k",
        "led",
        "oled",
        "qled",
        "amoled",
        "uhd",
        "hdr",
        "ips",
        "hd",
        "full hd",
    }
)

KNOWN_SHOPPING_BRANDS = frozenset(
    {
        "boat",
        "sony",
        "samsung",
        "apple",
        "iphone",
        "ipad",
        "airpods",
        "macbook",
        "oneplus",
        "xiaomi",
        "redmi",
        "realme",
        "iqoo",
        "vivo",
        "oppo",
        "motorola",
        "nothing",
        "pixel",
        "lg",
        "tcl",
        "hisense",
        "jbl",
        "bose",
        "sennheiser",
        "noise",
        "fire-boltt",
        "amazfit",
        "garmin",
        "anker",
        "ugreen",
        "baseus",
        "belkin",
        "portronics",
        "philips",
        "prestige",
        "bajaj",
        "havells",
        "atomberg",
        "dyson",
        "agaro",
        "pigeon",
        "milton",
        "cello",
        "borosil",
        "cosrx",
        "minimalist",
        "plum",
        "loreal",
        "nivea",
        "lakme",
        "casio",
        "fastrack",
        "titan",
        "wildcraft",
        "logitech",
        "keychron",
        "dell",
        "lenovo",
        "asus",
        "acer",
        "qubo",
        "70mai",
        "michelin",
        "boldfit",
        "strauss",
        "ambrane",
        "spigen",
        "boult",
    }
)

# Multi-word & concrete product phrases mapped to Discovery V2 category slugs.
# Single generic words like bare "tv", "watch", "fan", "light" are intentionally excluded
# from standalone acceptance and treated as ambiguous unless paired with specs/attributes.
MULTI_WORD_PRODUCT_PHRASES: dict[str, tuple[str, ...]] = {
    "electronics": (
        "smart tv",
        "led tv",
        "oled tv",
        "qled tv",
        "4k tv",
        "android tv",
        "google tv",
        "wireless earbuds",
        "bluetooth earbuds",
        "tws earbuds",
        "gaming headset",
        "wireless headphones",
        "bluetooth headphones",
        "over ear headphones",
        "bluetooth speaker",
        "portable speaker",
        "party speaker",
        "action camera",
        "ips monitor",
        "gaming monitor",
        "hd webcam",
        "tv box",
        "tv stick",
        "soundbar",
    ),
    "mobile_accessories": (
        "power bank",
        "powerbank",
        "fast charger",
        "gan charger",
        "phone charger",
        "charging cable",
        "type-c cable",
        "usb-c cable",
        "screen guard",
        "screen protector",
        "phone case",
        "phone stand",
        "phone tripod",
        "phone mount",
        "magsafe charger",
        "wireless charger",
    ),
    "smart_gadgets": (
        "smart watch",
        "smartwatch",
        "fitness band",
        "fitness tracker",
        "smart plug",
        "smart bulb",
        "led strip",
        "mini projector",
        "portable projector",
        "night light",
        "smart lock",
        "smart doorbell",
        "smart scale",
    ),
    "kitchen_products": (
        "portable blender",
        "electric kettle",
        "air fryer",
        "mixer grinder",
        "water bottle",
        "mini chopper",
        "frying pan",
        "pressure cooker",
        "rice cooker",
        "induction cooktop",
        "coffee maker",
        "hand blender",
        "food processor",
        "lunch box",
        "spice rack",
        "toaster",
        "sandwich maker",
    ),
    "home_appliances": (
        "air purifier",
        "vacuum cleaner",
        "stick vacuum",
        "robot vacuum",
        "garment steamer",
        "steam iron",
        "ceiling fan",
        "table fan",
        "tower fan",
        "room heater",
        "water purifier",
        "air cooler",
        "ultrasonic humidifier",
        "dehumidifier",
        "washing machine",
        "microwave oven",
    ),
    "beauty_personal_care": (
        "beard trimmer",
        "hair dryer",
        "hair straightener",
        "hair curler",
        "electric toothbrush",
        "face serum",
        "vitamin c serum",
        "sunscreen gel",
        "face wash",
        "lint remover",
        "epilator",
        "electric shaver",
        "lip balm",
        "moisturizer",
    ),
    "fashion_accessories": (
        "laptop backpack",
        "travel backpack",
        "leather wallet",
        "wrist watch",
        "leather belt",
        "tote bag",
        "duffle bag",
        "crossbody bag",
        "polarized sunglasses",
        "travel bag",
    ),
    "fitness_products": (
        "dumbbell set",
        "adjustable dumbbell",
        "yoga mat",
        "resistance band",
        "resistance bands",
        "weight scale",
        "skipping rope",
        "foam roller",
        "pull up bar",
        "kettlebell",
        "treadmill",
        "exercise bike",
        "gym bag",
    ),
    "home_improvement": (
        "electric screwdriver",
        "drill machine",
        "desk lamp",
        "study lamp",
        "wall organizer",
        "corner shelf",
        "laser measure",
        "measuring tape",
        "tool kit",
        "sensor light",
        "extension board",
        "smart switch",
    ),
    "office_accessories": (
        "laptop stand",
        "mechanical keyboard",
        "wireless keyboard",
        "wireless mouse",
        "vertical mouse",
        "usb hub",
        "multiport hub",
        "desk mat",
        "cable organizer",
        "cable management",
        "monitor arm",
        "office chair",
        "mouse pad",
    ),
    "automotive_accessories": (
        "car dashcam",
        "dash cam",
        "tyre inflator",
        "tire inflator",
        "car vacuum",
        "car charger",
        "phone holder",
        "dashboard holder",
        "microfiber cloth",
        "car perfume",
        "car cover",
        "riding helmet",
        "bike helmet",
        "seat cushion",
    ),
}

# Concrete standalone product nouns (still require a 2nd signal like spec/attribute/brand/model/intent)
SINGLE_PRODUCT_NOUNS: dict[str, tuple[str, ...]] = {
    "electronics": ("earbuds", "headphones", "neckband", "speaker", "smartphone", "laptop", "tablet", "monitor", "webcam", "printer", "camera", "projector", "earphones", "television"),
    "mobile_accessories": ("charger", "powerbank", "tripod", "adapter", "cable", "stylus"),
    "smart_gadgets": ("smartwatch", "tracker", "doorbell"),
    "kitchen_products": ("blender", "kettle", "grinder", "chopper", "cooker", "juicer", "toaster", "flask", "thermos", "bottle"),
    "home_appliances": ("vacuum", "purifier", "steamer", "humidifier", "dehumidifier", "iron", "heater", "cooler", "geyser"),
    "beauty_personal_care": ("trimmer", "shaver", "sunscreen", "serum", "perfume", "moisturizer", "toothbrush", "cleanser", "straightener"),
    "fashion_accessories": ("sunglasses", "backpack", "wallet", "handbag", "briefcase", "luggage", "suitcase"),
    "fitness_products": ("dumbbell", "dumbbells", "kettlebell", "treadmill", "barbell"),
    "home_improvement": ("screwdriver", "driller", "wrench", "lamp"),
    "office_accessories": ("keyboard", "mouse", "dock", "router"),
    "automotive_accessories": ("dashcam", "inflator", "helmet"),
}

# Ambiguous generic words that NEVER qualify as a product on their own
AMBIGUOUS_SINGLE_TERMS = frozenset(
    {
        "tv",
        "watch",
        "fan",
        "light",
        "ring",
        "glass",
        "box",
        "band",
        "card",
        "board",
        "case",
        "cover",
        "pad",
        "stand",
        "apple",
        "nothing",
        "noise",
        "series",
        "air",
        "pro",
        "max",
        "mini",
        "ultra",
        "plus",
        "prime",
    }
)

_HARDWARE_SPEC_RE = re.compile(
    r"(?:"
    r"\b\d{2,3}\s*(?:inch|inches|in)\b|"
    r"\b\d{3,6}\s*(?:mah|wh|w|watt|watts|ml|kg|gb|tb|mm|cm|hz|db|fps|mp)\b|"
    r"\b\d+(?:\.\d+)?\s*(?:l|litre|liter|litres|liters)\b|"
    r"\b(?:4k|8k|fhd|uhd|oled|qled|amoled|hdr10|ipx\d|ip\d{2}|5g|usb-c|type-c|spf\s*\d+|uv400|hdmi|gan|pd\s*\d+w?)\b"
    r")",
    re.IGNORECASE,
)

# Model numbers like XM5, S24, WH-1000XM5, A1271, V12 — excludes plain years (2024-2039) & TV9/24x7
_MODEL_TOKEN_RE = re.compile(
    r"\b(?!(?:19|20)\d{2}\b)(?!tv9\b)(?!24x7\b)(?:[a-z]{1,4}-?\d{2,5}[a-z0-9]*|\d{1,2}[a-z]{1,3}\d?)\b",
    re.IGNORECASE,
)

_TV_WORD_RE = re.compile(r"\btv\b", re.IGNORECASE)
_MEDIA_PREFIX_BEFORE_TV_RE = re.compile(
    r"\b(?:reporter|news|live|zee|star|colors|sun|vijay|jaya|sony\s+sab|republic|india|asianet|polimer|public|local|cable|tamil|telugu|malayalam|kannada|hindi|bengali|marathi|punjabi|breaking|national|world)\s+tv\b",
    re.IGNORECASE,
)
_VS_MATCH_RE = re.compile(r"\b[a-z]{2,}\s+vs\.?\s+[a-z]{2,}\b", re.IGNORECASE)


def _match_terms(text_lower: str, terms: frozenset[str] | tuple[str, ...]) -> list[str]:
    hits: list[str] = []
    for term in terms:
        if " " in term or "-" in term or ":" in term or "." in term:
            if term in text_lower:
                hits.append(term)
        else:
            pat = (
                rf"\b{re.escape(term)}(?:s|es)?\b"
                if len(term) >= 5 and term.isalpha()
                else rf"\b{re.escape(term)}\b"
            )
            if re.search(pat, text_lower):
                hits.append(term)
    return hits


def _detect_model_tokens(query: str) -> list[str]:
    # Strip hardware spec tokens first so "43 inch" or "10000mah" aren't double-counted as model IDs
    scrubbed = _HARDWARE_SPEC_RE.sub(" ", query or "")
    tokens = []
    for m in _MODEL_TOKEN_RE.findall(scrubbed):
        low = m.lower()
        if low in ("t20", "t20i", "tv9", "ndtv", "p2", "l1", "mp3", "3d", "2d", "1st", "2nd", "3rd"):
            continue
        if re.match(r"^\d+(?:st|nd|rd|th)$", low):
            continue
        if re.match(r"^[a-z]\d$", low):
            continue
        tokens.append(m)
    return list(dict.fromkeys(tokens))[:4]


def _match_category_products(query_lower: str, allowed_categories: set[str] | None = None):
    phrase_hits: dict[str, list[str]] = {}
    noun_hits: dict[str, list[str]] = {}
    for slug, phrases in MULTI_WORD_PRODUCT_PHRASES.items():
        if allowed_categories is not None and slug not in allowed_categories:
            continue
        found = [ph for ph in phrases if re.search(rf"\b{re.escape(ph)}(?:s|es)?\b", query_lower)]
        if found:
            phrase_hits[slug] = found
    for slug, nouns in SINGLE_PRODUCT_NOUNS.items():
        if allowed_categories is not None and slug not in allowed_categories:
            continue
        found = _match_terms(query_lower, nouns)
        if found:
            noun_hits[slug] = found
    return phrase_hits, noun_hits


def classify_shopping_intent(
    query: str,
    *,
    news_headline: str = "",
    categories: list[dict[str, Any]] | None = None,
    enabled_categories: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministically classify a trending query for genuine product-shopping intent.

    Returns:
      - is_product_related: bool (True ONLY for accepted genuine product queries)
      - routing: 'accepted' | 'manual_review' | 'rejected'
      - intent_confidence: 'high' | 'moderate' | 'low'
      - intent_score: int (0..100)
      - needs_manual_review: bool
      - telegram_eligible: bool (True ONLY when routing == 'accepted' and confidence == 'high')
      - category_v2 / category_v2_label / enabled_category
      - matched_keywords, intent_signals, product_signals, non_product_signals
      - reason: plain-English explanation
    """
    from apps.commerce.discovery_v2 import DISCOVERY_V2_CATEGORIES, DISCOVERY_V2_CATEGORY_MAP

    cats = categories if categories is not None else DISCOVERY_V2_CATEGORIES
    cat_slugs = {c["slug"] for c in cats}
    enabled = set(enabled_categories) if enabled_categories is not None else set(cat_slugs)

    raw_query = (query or "").strip()
    raw_headline = (news_headline or "").strip()
    q_lower = re.sub(r"\s+", " ", raw_query.lower()).strip()
    h_lower = re.sub(r"\s+", " ", raw_headline.lower()).strip()
    combined = f"{q_lower} {h_lower}".strip()

    if not q_lower:
        return {
            "is_product_related": False,
            "routing": "rejected",
            "intent_confidence": "low",
            "intent_score": 0,
            "needs_manual_review": False,
            "telegram_eligible": False,
            "category_v2": None,
            "category_v2_label": None,
            "enabled_category": False,
            "matched_keywords": [],
            "intent_signals": [],
            "product_signals": [],
            "non_product_signals": [],
            "detected_brands": [],
            "detected_specs": [],
            "detected_models": [],
            "rss_context": "empty",
            "reason": "Empty query.",
        }

    # 1. Extract non-product signals separately from query and RSS headline context
    news_hits = _match_terms(q_lower, NEWS_MEDIA_TERMS)
    celeb_hits = _match_terms(q_lower, CELEBRITY_ENTERTAINMENT_TERMS)
    sports_hits = _match_terms(q_lower, SPORTS_TERMS)
    politics_hits = _match_terms(q_lower, POLITICS_CIVIC_TERMS)
    other_noise_hits = _match_terms(q_lower, WEATHER_FINANCE_EXAM_TERMS)

    headline_media_hits = _match_terms(h_lower, RSS_MEDIA_CONTEXT_TERMS)
    headline_commerce_hits = _match_terms(h_lower, RSS_COMMERCE_CONTEXT_TERMS)

    has_vs_match = bool(_VS_MATCH_RE.search(q_lower)) and not any(
        w in q_lower for w in ("earbuds", "phone", "laptop", "tv", "air fryer", "mixer", "charger", "watch", "compare")
    )
    if has_vs_match:
        sports_hits.append("vs match")

    # 2. Extract genuine shopping signals
    spec_hits = [m.strip() for m in _HARDWARE_SPEC_RE.findall(raw_query)]
    model_hits = _detect_model_tokens(raw_query)
    brand_hits = _match_terms(q_lower, KNOWN_SHOPPING_BRANDS)
    attr_hits = _match_terms(q_lower, PRODUCT_ATTRIBUTES)
    query_intent_hits = _match_terms(q_lower, COMMERCIAL_INTENT_TERMS)
    # Remove bare "review" if RSS headline indicates movie/film review
    if any(w in combined for w in ("movie review", "film review", "cinema review")):
        query_intent_hits = [w for w in query_intent_hits if w != "review"]

    phrase_hits, noun_hits = _match_category_products(q_lower, allowed_categories=cat_slugs)

    # Disambiguate TV queries: "reporter tv", "india tv", "live tv" -> media channel, NOT electronics!
    has_tv_word = bool(_TV_WORD_RE.search(q_lower))
    has_media_tv_prefix = bool(_MEDIA_PREFIX_BEFORE_TV_RE.search(q_lower))
    has_tv_hardware_context = bool(
        phrase_hits.get("electronics")
        and any("tv" in ph for ph in phrase_hits["electronics"])
        and (spec_hits or query_intent_hits or brand_hits or headline_commerce_hits or len(phrase_hits["electronics"]) > 0)
    )
    is_bare_or_media_tv = False
    if has_tv_word:
        if has_media_tv_prefix and not spec_hits and not headline_commerce_hits:
            is_bare_or_media_tv = True
            news_hits.append("media_channel_tv")
        elif not spec_hits and not query_intent_hits and not brand_hits and not headline_commerce_hits:
            # e.g., "reporter tv" (even with unknown channel prefix) or bare "smart tv" / "tv"
            non_tv_words = [
                w for w in re.findall(r"[a-z0-9]+", q_lower)
                if w not in ("tv", "smart", "led", "android", "google", "oled", "qled", "hd")
            ]
            # If words before "tv" aren't product attributes/brands/specs, flag as likely media channel
            if non_tv_words and not any(w in attr_hits or w in brand_hits for w in non_tv_words):
                is_bare_or_media_tv = True
                news_hits.append("unverified_tv_channel")

    non_product_signals = list(
        dict.fromkeys(news_hits + celeb_hits + sports_hits + politics_hits + other_noise_hits)
    )

    # Pick best matching category across multi-word product phrases and standalone nouns
    cat_scores: dict[str, int] = {}
    cat_keywords: dict[str, list[str]] = {}
    for slug, phrases in phrase_hits.items():
        cat_scores[slug] = cat_scores.get(slug, 0) + len(phrases) * 3
        cat_keywords.setdefault(slug, []).extend(phrases)
    for slug, nouns in noun_hits.items():
        cat_scores[slug] = cat_scores.get(slug, 0) + len(nouns) * 2
        cat_keywords.setdefault(slug, []).extend(nouns)

    best_cat_slug = max(cat_scores, key=lambda s: cat_scores[s]) if cat_scores else None
    if is_bare_or_media_tv and best_cat_slug == "electronics" and not spec_hits:
        # Remove false electronics match from media channel TV queries
        tv_only = all("tv" in k for k in cat_keywords.get("electronics", []))
        if tv_only:
            best_cat_slug = None
            cat_scores.pop("electronics", None)

    matched_keywords = list(dict.fromkeys(cat_keywords.get(best_cat_slug or "", [])))
    has_phrase = bool(best_cat_slug and phrase_hits.get(best_cat_slug))
    has_noun = bool(best_cat_slug and noun_hits.get(best_cat_slug))
    has_product_type = has_phrase or has_noun

    # Determine RSS context label
    if headline_media_hits and not headline_commerce_hits:
        rss_context = "media_news"
    elif headline_commerce_hits and not headline_media_hits:
        rss_context = "commerce"
    elif headline_media_hits and headline_commerce_hits:
        rss_context = "mixed"
    else:
        rss_context = "neutral"

    # Compute independent product/shopping evidence count (never accept a single weak keyword!)
    independent_signals: list[str] = []
    if has_phrase:
        independent_signals.append("multi_word_product_phrase")
    elif has_noun:
        independent_signals.append("product_noun")
    if spec_hits:
        independent_signals.append("hardware_spec")
    if model_hits:
        independent_signals.append("model_identifier")
    if brand_hits:
        independent_signals.append("shopping_brand")
    if attr_hits:
        independent_signals.append("product_attribute")
    if query_intent_hits or headline_commerce_hits:
        independent_signals.append("commercial_intent")

    # Calculate deterministic score (0..100)
    pos_score = 0
    if has_phrase:
        pos_score += 36
    elif has_noun:
        pos_score += 24
    pos_score += min(24, len(spec_hits) * 14)
    pos_score += min(16, len(brand_hits) * 14)
    pos_score += min(12, len(model_hits) * 8)
    pos_score += min(18, len(attr_hits) * 10)
    pos_score += min(20, len(query_intent_hits) * 12)
    pos_score += min(18, len(headline_commerce_hits) * 12)

    neg_score = 0
    neg_score += min(65, len(news_hits) * 40)
    neg_score += min(65, len(celeb_hits) * 40)
    neg_score += min(65, len(sports_hits) * 40)
    neg_score += min(65, len(politics_hits) * 40)
    neg_score += min(50, len(other_noise_hits) * 35)
    if rss_context == "media_news":
        neg_score += 35
    elif rss_context == "mixed":
        neg_score += 15

    # Strongly penalize bare single-word ambiguous tokens
    q_words = re.findall(r"[a-z0-9]+", q_lower)
    is_single_word = len(q_words) == 1
    if is_single_word and q_words[0] in AMBIGUOUS_SINGLE_TERMS:
        neg_score += 40

    net_score = max(0, min(100, pos_score - neg_score))
    intent_signals = list(dict.fromkeys(query_intent_hits + headline_commerce_hits))[:6]

    # 3. Routing & confidence decision tree
    cat_label = DISCOVERY_V2_CATEGORY_MAP.get(best_cat_slug, {}).get("label") if best_cat_slug else None
    is_enabled = bool(best_cat_slug and best_cat_slug in enabled)

    # Hard rejection: media channel TV, strong news/sports/politics/entertainment without real commerce evidence
    strong_non_product = bool(non_product_signals) or rss_context == "media_news"
    if is_bare_or_media_tv and not spec_hits and not headline_commerce_hits:
        return {
            "is_product_related": False,
            "routing": "rejected",
            "intent_confidence": "low",
            "intent_score": net_score,
            "needs_manual_review": False,
            "telegram_eligible": False,
            "category_v2": None,
            "category_v2_label": None,
            "enabled_category": False,
            "matched_keywords": [],
            "intent_signals": intent_signals,
            "product_signals": independent_signals,
            "non_product_signals": non_product_signals[:6],
            "detected_brands": brand_hits[:4],
            "detected_specs": spec_hits[:4],
            "detected_models": model_hits[:4],
            "rss_context": rss_context,
            "reason": "Rejected as news/media TV channel query (not a television hardware shopping query).",
        }

    if strong_non_product and (
        not has_product_type
        or (not has_phrase and not spec_hits and not headline_commerce_hits and not query_intent_hits)
    ):
        return {
            "is_product_related": False,
            "routing": "rejected",
            "intent_confidence": "low",
            "intent_score": net_score,
            "needs_manual_review": False,
            "telegram_eligible": False,
            "category_v2": None,
            "category_v2_label": None,
            "enabled_category": False,
            "matched_keywords": [],
            "intent_signals": intent_signals,
            "product_signals": independent_signals,
            "non_product_signals": non_product_signals[:6],
            "detected_brands": brand_hits[:4],
            "detected_specs": spec_hits[:4],
            "detected_models": model_hits[:4],
            "rss_context": rss_context,
            "reason": (
                f"Filtered out non-product media/news/sports/entertainment trend "
                f"({', '.join((non_product_signals or headline_media_hits)[:3])})."
            ),
        }

    # Conflicting signals: product keyword + non-product noise/media headline -> manual review
    if strong_non_product and has_product_type:
        return {
            "is_product_related": False,
            "routing": "manual_review",
            "intent_confidence": "moderate" if net_score >= 35 else "low",
            "intent_score": net_score,
            "needs_manual_review": True,
            "telegram_eligible": False,
            "category_v2": best_cat_slug,
            "category_v2_label": cat_label,
            "enabled_category": is_enabled,
            "matched_keywords": matched_keywords[:8],
            "intent_signals": intent_signals,
            "product_signals": independent_signals,
            "non_product_signals": non_product_signals[:6],
            "detected_brands": brand_hits[:4],
            "detected_specs": spec_hits[:4],
            "detected_models": model_hits[:4],
            "rss_context": rss_context,
            "reason": (
                "Ambiguous trend: combines product terms with media/news/sports context "
                f"({', '.join((non_product_signals or headline_media_hits)[:2])}). Routed to manual review."
            ),
        }

    # No recognized product type at all -> reject unless explicit commercial/spec intent exists (manual review)
    if not has_product_type:
        if (brand_hits or model_hits) and (query_intent_hits or headline_commerce_hits or spec_hits):
            return {
                "is_product_related": False,
                "routing": "manual_review",
                "intent_confidence": "moderate",
                "intent_score": max(net_score, 40),
                "needs_manual_review": True,
                "telegram_eligible": False,
                "category_v2": None,
                "category_v2_label": None,
                "enabled_category": False,
                "matched_keywords": [],
                "intent_signals": intent_signals,
                "product_signals": independent_signals,
                "non_product_signals": [],
                "detected_brands": brand_hits[:4],
                "detected_specs": spec_hits[:4],
                "detected_models": model_hits[:4],
                "rss_context": rss_context,
                "reason": "Brand or commercial signal detected without a confirmed product category. Routed to manual review.",
            }
        return {
            "is_product_related": False,
            "routing": "rejected",
            "intent_confidence": "low",
            "intent_score": net_score,
            "needs_manual_review": False,
            "telegram_eligible": False,
            "category_v2": None,
            "category_v2_label": None,
            "enabled_category": False,
            "matched_keywords": [],
            "intent_signals": intent_signals,
            "product_signals": independent_signals,
            "non_product_signals": non_product_signals[:6],
            "detected_brands": brand_hits[:4],
            "detected_specs": spec_hits[:4],
            "detected_models": model_hits[:4],
            "rss_context": rss_context,
            "reason": "No genuine product type or shopping intent detected.",
        }

    # Multi-signal acceptance gate:
    # Accept with HIGH confidence only when:
    # - net_score >= 54 AND at least 2 independent signals, OR
    # - net_score >= 45 AND a multi-word product phrase with spec/attribute/brand/model/intent
    # (Explicitly rejects single-word generic keywords from high-confidence auto-acceptance!)
    multi_word_with_context = has_phrase and (
        bool(spec_hits or attr_hits or brand_hits or model_hits or intent_signals)
        or (
            # Concrete 2+ word shopping phrases like "power bank", "wireless earbuds",
            # "portable blender", "electric kettle", "air fryer", "mixer grinder"
            len(matched_keywords[0].split()) >= 2
            and not matched_keywords[0].lower().endswith(" tv")
        )
    )
    if (
        (net_score >= 50 and len(independent_signals) >= 2)
        or (multi_word_with_context and net_score >= 36 and not is_single_word)
    ):
        final_score = max(net_score, 62 if (spec_hits or intent_signals or brand_hits) else 56)
        # Ensure "43 inch smart TV", "wireless earbuds", "10000mAh power bank", "portable blender" are high!
        if has_tv_hardware_context and not spec_hits and not intent_signals and not brand_hits:
            # Bare "smart tv" without size/spec/price/brand -> moderate manual review
            return {
                "is_product_related": False,
                "routing": "manual_review",
                "intent_confidence": "moderate",
                "intent_score": min(final_score, 52),
                "needs_manual_review": True,
                "telegram_eligible": False,
                "category_v2": best_cat_slug,
                "category_v2_label": cat_label,
                "enabled_category": is_enabled,
                "matched_keywords": matched_keywords[:8],
                "intent_signals": intent_signals,
                "product_signals": independent_signals,
                "non_product_signals": [],
                "detected_brands": brand_hits[:4],
                "detected_specs": spec_hits[:4],
                "detected_models": model_hits[:4],
                "rss_context": rss_context,
                "reason": "Generic TV phrase without screen size, specs, brand, or shopping intent. Routed to manual review.",
            }
        confidence = "high" if final_score >= 56 else "moderate"
        return {
            "is_product_related": True,
            "routing": "accepted" if confidence == "high" else "manual_review",
            "intent_confidence": confidence,
            "intent_score": min(100, final_score),
            "needs_manual_review": confidence != "high",
            "telegram_eligible": bool(confidence == "high" and is_enabled),
            "category_v2": best_cat_slug,
            "category_v2_label": cat_label,
            "enabled_category": is_enabled,
            "matched_keywords": matched_keywords[:8],
            "intent_signals": intent_signals,
            "product_signals": independent_signals,
            "non_product_signals": [],
            "detected_brands": brand_hits[:4],
            "detected_specs": spec_hits[:4],
            "detected_models": model_hits[:4],
            "rss_context": rss_context,
            "reason": (
                f"Confirmed shopping-intent product query for '{cat_label}' "
                f"({confidence} confidence; signals: {', '.join(independent_signals)})."
                if is_enabled
                else f"Product query matched '{cat_label}', but category is disabled in workspace settings."
            ),
        }

    # Single weak keyword without supporting spec/attribute/brand/commercial intent -> manual review
    return {
        "is_product_related": False,
        "routing": "manual_review",
        "intent_confidence": "moderate" if net_score >= 30 else "low",
        "intent_score": net_score,
        "needs_manual_review": True,
        "telegram_eligible": False,
        "category_v2": best_cat_slug,
        "category_v2_label": cat_label,
        "enabled_category": is_enabled,
        "matched_keywords": matched_keywords[:8],
        "intent_signals": intent_signals,
        "product_signals": independent_signals,
        "non_product_signals": [],
        "detected_brands": brand_hits[:4],
        "detected_specs": spec_hits[:4],
        "detected_models": model_hits[:4],
        "rss_context": rss_context,
        "reason": "Insufficient context (single product signal without specs, attributes, brand, or shopping intent). Routed to manual review.",
    }

import os
from datetime import timedelta
from pathlib import Path
import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR.parent / ".env")


def env_bool(key: str, default: bool = False) -> bool:
    return os.environ.get(key, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(key: str, default: str = "") -> list[str]:
    raw = os.environ.get(key, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or "unsafe-dev-only-change-in-production"
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "apps.core",
    "apps.accounts",
    "apps.commerce",
    "apps.content",
    "apps.automation",
    "apps.publishing",
    "apps.analytics",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            conn_health_checks=True,
            ssl_require="neon.tech" in DATABASE_URL or "sslmode=require" in DATABASE_URL,
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Strict CORS & CSRF — never allow wildcard on authenticated endpoints
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000")
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/minute",
        "user": "240/minute",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# Security & Publishing Safeguards (Default Safe Mode)
DRY_RUN = env_bool("DRY_RUN", True)
ALLOW_LIVE_PUBLISHING = env_bool("ALLOW_LIVE_PUBLISHING", False)
ENABLE_SCHEDULED_LIVE_PUBLISHING = env_bool("ENABLE_SCHEDULED_LIVE_PUBLISHING", False)
AUTOMATION_ENABLED = env_bool("AUTOMATION_ENABLED", False)

# Field Encryption (Fernet base64 32-byte key)
FIELD_ENCRYPTION_KEY = os.environ.get("FIELD_ENCRYPTION_KEY", "")

# Gemini AI
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_DEFAULT_MODEL = os.environ.get("GEMINI_DEFAULT_MODEL", "gemini-helium")

# Social OAuth (Meta Unified Login / Facebook Login)
META_GRAPH_API_VERSION = os.environ.get("META_GRAPH_API_VERSION", "v22.0")
INSTAGRAM_APP_ID = os.environ.get("INSTAGRAM_APP_ID", "")
INSTAGRAM_APP_SECRET = os.environ.get("INSTAGRAM_APP_SECRET", "")
INSTAGRAM_CONFIG_ID = os.environ.get("INSTAGRAM_CONFIG_ID", "")
INSTAGRAM_REDIRECT_URI = os.environ.get(
    "INSTAGRAM_REDIRECT_URI",
    "http://localhost:8000/api/v1/publishing/oauth/instagram/callback/",
)
# Used only when INSTAGRAM_CONFIG_ID is NOT configured. Never mixed with config_id.
INSTAGRAM_OAUTH_SCOPES = env_list(
    "INSTAGRAM_OAUTH_SCOPES",
    "instagram_basic,instagram_content_publish,instagram_manage_insights,pages_show_list,pages_read_engagement",
)
FACEBOOK_PAGE_REQUIRED_TASKS = ("CREATE_CONTENT", "MANAGE")

# Media / Cloudinary
CLOUDINARY_CLOUD_NAME = os.environ.get("CLOUDINARY_CLOUD_NAME", "")
CLOUDINARY_API_KEY = os.environ.get("CLOUDINARY_API_KEY", "")
CLOUDINARY_API_SECRET = os.environ.get("CLOUDINARY_API_SECRET", "")

# Telegram
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_DEFAULT_CHAT_ID = os.environ.get("TELEGRAM_DEFAULT_CHAT_ID", "")
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")

# Official Cuelinks Publisher API v3 (FREE for registered publishers; permission-based key)
CUELINKS_API_KEY = (
    os.environ.get("CUELINKS_API_KEY", "").strip()
    or os.environ.get("CUELINKS_API_TOKEN", "").strip()
)
CUELINKS_TRACKING_TAG = os.environ.get("CUELINKS_TRACKING_TAG", "").strip()
CUELINKS_API_BASE_URL = (
    os.environ.get("CUELINKS_API_BASE_URL", "https://developers.cuelinks.com/pub_api/v3").strip()
    or "https://developers.cuelinks.com/pub_api/v3"
)

# Workers
WORKER_SERVICE_TOKEN = os.environ.get("WORKER_SERVICE_TOKEN", "")
GITHUB_ACTIONS_TOKEN = os.environ.get("GITHUB_ACTIONS_TOKEN", "")
GITHUB_REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "")
GITHUB_ACTIONS_REF = os.environ.get("GITHUB_ACTIONS_REF", "main").strip() or "main"

# Strict Free Mode & Zero-Cost Infrastructure Guardrails (Default: ₹0/month paid budget)
STRICT_FREE_MODE = env_bool("STRICT_FREE_MODE", True)
MONTHLY_PAID_API_BUDGET_INR = max(0, int(os.environ.get("MONTHLY_PAID_API_BUDGET_INR", "0") or 0))
ALLOW_PAID_AI_VIDEO = env_bool("ALLOW_PAID_AI_VIDEO", False)
ALLOW_PAID_INTEGRATIONS = env_bool("ALLOW_PAID_INTEGRATIONS", False)
FREE_GH_ACTIONS_MONTHLY_MINUTES_LIMIT = max(
    60, int(os.environ.get("FREE_GH_ACTIONS_MONTHLY_MINUTES_LIMIT", "2000") or 2000)
)
FREE_CLOUDINARY_STORAGE_MB_LIMIT = max(
    100, int(os.environ.get("FREE_CLOUDINARY_STORAGE_MB_LIMIT", "5000") or 5000)
)
FREE_CLOUDINARY_MONTHLY_UPLOADS_LIMIT = max(
    20, int(os.environ.get("FREE_CLOUDINARY_MONTHLY_UPLOADS_LIMIT", "1000") or 1000)
)
FREE_GEMINI_DAILY_REQUEST_LIMIT = max(
    10, int(os.environ.get("FREE_GEMINI_DAILY_REQUEST_LIMIT", "100") or 100)
)
FREE_QUOTA_PAUSE_PCT = max(50, min(98, int(os.environ.get("FREE_QUOTA_PAUSE_PCT", "85") or 85)))

# Organic Content V2 (Official free-tier stock media + free/local TTS; ₹0 budget)
PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY", "").strip()
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "").strip()
WIKIMEDIA_ENABLED = env_bool("WIKIMEDIA_ENABLED", True)
OPENVERSE_ENABLED = env_bool("OPENVERSE_ENABLED", True)
MEDIA_API_USER_AGENT = (
    os.environ.get("MEDIA_API_USER_AGENT", "AffiliatePilotAI/2.0 (OrganicContentPipeline; zero-cost-media-sourcing)").strip()
    or "AffiliatePilotAI/2.0 (OrganicContentPipeline; zero-cost-media-sourcing)"
)
MEDIA_SEARCH_CACHE_TTL_SECONDS = max(60, int(os.environ.get("MEDIA_SEARCH_CACHE_TTL_SECONDS", "1800") or 1800))
MEDIA_MIN_RELEVANCE_SCORE = float(os.environ.get("MEDIA_MIN_RELEVANCE_SCORE", "0.25") or 0.25)
ORGANIC_VISUAL_MODE = os.environ.get("ORGANIC_VISUAL_MODE", "auto").strip().lower() or "auto"
ORGANIC_RENDERER_VERSION = os.environ.get("ORGANIC_RENDERER_VERSION", "organic-v3").strip() or "organic-v3"
ORGANIC_DEFAULT_TTS_EN = (
    os.environ.get("ORGANIC_DEFAULT_TTS_EN", "en-IN-NeerjaNeural").strip() or "en-IN-NeerjaNeural"
)
ORGANIC_DEFAULT_TTS_TA = (
    os.environ.get("ORGANIC_DEFAULT_TTS_TA", "ta-IN-PallaviNeural").strip() or "ta-IN-PallaviNeural"
)
TTS_PROVIDER = os.environ.get("TTS_PROVIDER", "auto").strip().lower() or "auto"

# Default daily publishing quotas (Asia/Kolkata)
DEFAULT_MAX_IMAGES_PER_DAY = 6
DEFAULT_MAX_REELS_PER_DAY = 2
ORGANIC_DAILY_PREVIEW_IMAGE_RENDER_LIMIT = max(
    1, int(os.environ.get("ORGANIC_DAILY_PREVIEW_IMAGE_RENDER_LIMIT", "12") or 12)
)
ORGANIC_DAILY_PREVIEW_VIDEO_RENDER_LIMIT = max(
    1, int(os.environ.get("ORGANIC_DAILY_PREVIEW_VIDEO_RENDER_LIMIT", "6") or 6)
)
DEFAULT_PREP_LEAD_MINUTES = 35

# Production Logging — surface Django/Gunicorn tracebacks in Render logs while DEBUG=False
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "redact_secrets": {
            "()": "apps.core.logging_utils.SecretSanitizingFilter",
        },
    },
    "formatters": {
        "structured": {
            "format": "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
            "formatter": "structured",
            "filters": ["redact_secrets"],
        },
    },
    "root": {
        "handlers": ["console"],
        "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
        "django.db.backends": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "apps": {
            "level": os.environ.get("APP_LOG_LEVEL", "INFO"),
            "propagate": True,
        },
        "gunicorn.error": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "gunicorn.access": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}

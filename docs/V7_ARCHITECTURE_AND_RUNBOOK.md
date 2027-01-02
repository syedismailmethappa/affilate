# AffiliatePilot AI V7 — Architecture & Operations Runbook

## Overview
Version V7 upgrades **AffiliatePilot AI** (`Workspace: IsmaAffiliates`, `Brand: ISMAA`, `Instagram: @ismaa_products24l7`, `Timezone: Asia/Kolkata`, `Currency: INR`, `Monthly Paid API Budget: ₹0`) into an autonomous affiliate marketing and organic Instagram publishing platform while preserving every existing migration, record, and strict free-mode safety gate.

## 1. Non-Negotiable Operational Gates
- `STRICT_FREE_MODE=true`, `MONTHLY_PAID_API_BUDGET_INR=0`
- `ALLOW_PAID_AI_VIDEO=false`, `ALLOW_PAID_INTEGRATIONS=false`
- `DRY_RUN=true` default until owner explicitly activates live publishing (`ENABLE LIVE ORGANIC` / `ENABLE LIVE AUTOPILOT`) with server gates configured.
- Affiliate credentials (`CUELINKS_API_KEY`, `CUELINKS_TRACKING_TAG`, `AffiliateAccount.partner_tag`, Amazon Associates keys) remain workspace- and environment-configured—never hardcoded.

## 2. Database Upgrades (`0005_v7_platform_upgrade`)
- **`AutomationJob` & `OrganicContentPost`**:
  - Added statuses `waiting_for_provider`, `waiting_for_quota`, `needs_review` plus `failure_classification` and `next_eligible_at` so external HTTP 429 cooldowns and free-tier quota pauses defer work without burning retries or losing rendered scene selections.
- **`OrganicContentConfig.preferences`**:
  - Stores V3 scheduling & studio controls (`enabled_weekdays`, `enabled_categories` across 18 categories, `preferred_formats` across 12 V3 formats, `preferred_design_styles` across 10 typography presets, `reel_duration_target_seconds` 15–30s, `voice_mode` `voiceover` vs `music_only`, `voice_gender` `female` vs `male`, `voice_speed` 0.85–1.25x, `rotation_rule`, `duplicate_lookback_days`).
- **`ProviderRateLimitState`**:
  - Persists per-provider cooldown windows (`cooldown_until`), `Retry-After` respect, daily call counts, and consecutive error streaks across stateless GitHub Actions runners.
- **`AuthorizedMediaAsset`**:
  - Stores verified reusable Wikimedia Commons, Openverse, and Cloudinary photography with license, attribution, perceptual hash deduplication, reuse count, and admin `is_blacklisted` control.
- **`OrganicNotificationDelivery.Meta.indexes`**:
  - Preserved exact index names `automation__ws_ev_cr_orgnotif` and `automation__post_ev_orgnotif` matching applied migration `0004`.

## 3. Organic Content Studio V3 & Media Pipeline
- **18 Categories, 12 V3 Formats, 10 Design Styles, 377+ Bilingual Topics** (`apps/automation/organic_planner.py`).
- **Photography & Reuse Order** (`apps/media_pipeline/stock_media.py`):
  1. Non-blacklisted workspace `AuthorizedMediaAsset` library matches.
  2. Existing authorized workspace Cloudinary media.
  3. Wikimedia Commons MediaWiki API & Openverse Anonymous API (respecting DB cooldowns, `Retry-After`, SSRF checks, watermark filtering, perceptual deduplication, and CTA topic fallback).
  4. Optional Pexels / Pixabay providers when configured.
- **Audio Engine** (`apps/media_pipeline/organic_audio.py`):
  - Supports both Tamil/English spoken narration (`female`/`male` voices, speed `0.85–1.25x`, ambient music ducking) and `music_only` tracks verified by FFmpeg loudness measurement.

## 4. V7 REST API Endpoints (`/api/v1/automation/`)
- `GET /health/` — Live database & config inspection across **22 platform subsystems**.
- `POST /health/test/` — Non-destructive connection diagnostics (`include_live_probes` optional, admin/owner only).
- `GET /media-library/` — Filterable list of workspace `AuthorizedMediaAsset` items.
- `POST /media-library/<asset_id>/toggle/` — Enable or blacklist a reusable media asset (admin/owner only, audit logged).
- `GET /free-tier/` — Includes GitHub Actions minutes, Cloudinary storage/uploads/bandwidth, Gemini daily text calls, **Neon PostgreSQL footprint** (`FREE_NEON_STORAGE_MB_LIMIT=512`), IST reset timestamps, and `ProviderRateLimitState` cooldowns.

## 5. V7 Telegram Bot Commands
`/start`, `/help`, `/pause`, `/resume`, `/dryrun_on`, `/dryrun_off ENABLE LIVE ORGANIC` (owner only), `/health`, `/quotas`, `/organic`, `/slots`, `/categories`, `/recent`, `/cancel <id>`, `/regenerate <id>`.

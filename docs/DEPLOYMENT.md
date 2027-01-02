# AffiliatePilot AI — Cloud Deployment Architecture & Quotas

## Services
1. **Frontend**: Cloudflare Pages (`npm run build` → `dist/`)
2. **Backend API**: Render Web Service (`render.yaml`, Gunicorn + Django 5.2 LTS)
3. **Database**: Neon Serverless PostgreSQL (`DATABASE_URL` with `sslmode=require`)
4. **Scheduler**: Cloudflare Workers (`workers/scheduler`) with Durable Object atomic lock (`SCHEDULER_LOCK`)
5. **Media Rendering**: GitHub Actions (`video-render.yml`, `image-render.yml`) pinned to `ubuntu-24.04`
6. **Media Storage**: Cloudinary (H.264/AAC vertical MP4 Reels + promotional graphics)
7. **Notifications**: Telegram Bot API (workspace-scoped chat routing, 22:00 IST daily report)

## Safe Publishing Defaults
All new deployments and workspaces initialize with:
- `DRY_RUN=true`
- `ALLOW_LIVE_PUBLISHING=false`
- `ENABLE_SCHEDULED_LIVE_PUBLISHING=false`
- `AUTOMATION_ENABLED=false`

Live social media publication only occurs when BOTH server environment gates AND the workspace `global_pause=false` / `automation_enabled=true` toggles are explicitly enabled.

## Honest Free-Tier Constraints
Free tiers are suitable for preview, staging, and low-volume testing, not unlimited 24/7 operation:
- **Render Free Web Service**: Spins down after inactivity; cold starts can add 30–60s latency to cron ticks.
- **Neon Free Tier**: Compute hours and storage caps apply; connection pooling and `conn_max_age` help limit overhead.
- **Cloudflare Workers Free**: Daily request and CPU time caps apply; Durable Objects usage stays within plan quotas.
- **GitHub Actions Free**: Monthly runner minutes cap applies (video rendering with FFmpeg consumes minutes per Reel).
- **Gemini API Free Tier**: Rate limits (RPM/RPD) apply; model selection is configurable via `GEMINI_DEFAULT_MODEL`.
- **Cloudinary Free**: Monthly credit limits cover transformations, storage, and bandwidth.
- **External Approvals Required**: Amazon Associates PA-API 5.0, Cuelinks, Admitad, vCommission, and Meta Instagram Content Publishing require official account/app review before live API access becomes active.
- **Neon Storage Guard**: Configure `FREE_NEON_STORAGE_MB_LIMIT=512` to track PostgreSQL footprint inside `/api/v1/automation/free-tier/` and `/api/v1/automation/health/`.

## V7 Upgrade & Migration Notes
- Run `python manage.py migrate` to apply `0005_v7_platform_upgrade` (adds `WAITING_FOR_PROVIDER` / `WAITING_FOR_QUOTA` / `NEEDS_REVIEW` states, `OrganicContentConfig.preferences`, `ProviderRateLimitState`, and `AuthorizedMediaAsset` while preserving existing `OrganicNotificationDelivery` index names from `0004`).
- Inspect the 22-subsystem V7 health dashboard in **Automation Center** or via `/health` and `/quotas` in Telegram. See `docs/V7_ARCHITECTURE_AND_RUNBOOK.md` for full details.


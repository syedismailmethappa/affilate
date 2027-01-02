export type AppRoute =
  | 'landing'
  | 'signin'
  | 'signup'
  | 'forgot'
  | 'onboarding'
  | 'storefront'
  | 'dashboard'
  | 'discovery'
  | 'catalog'
  | 'networks'
  | 'deals'
  | 'content'
  | 'media'
  | 'calendar'
  | 'automation'
  | 'queue'
  | 'analytics'
  | 'integrations'
  | 'notifications'
  | 'settings';

export type ProductCategory =
  | 'electronics'
  | 'smartphones'
  | 'computers'
  | 'fashion'
  | 'home_kitchen'
  | 'books'
  | 'accessories'
  | 'beauty'
  | 'other';

export type MediaRightsStatus = 'authorized' | 'licensed' | 'user_owned' | 'unverified' | 'restricted';

export interface ProductMediaItem {
  id: string;
  image_url: string;
  rights_status: MediaRightsStatus;
  rights_source: string;
  allow_modification: boolean;
  is_primary: boolean;
  can_use_in_render: boolean;
}

export interface Product {
  id: string;
  title: string;
  merchant: string;
  category: ProductCategory;
  description: string;
  currentPrice: number;
  originalPrice?: number;
  originalPriceVerified: boolean;
  currency: string;
  availability: 'in_stock' | 'low_stock' | 'out_of_stock' | 'unknown';
  affiliateUrl: string;
  sourceUrl: string;
  imageUrl?: string;
  imageRights: MediaRightsStatus;
  imageRightsStatus?: string;
  verifiedAt?: string;
  offerExpiresAt?: string;
  networkSlug: string;
  networkName: string;
  status: 'draft' | 'approved' | 'paused' | 'expired' | 'unavailable';
  favorite: boolean;
  merchantRestricted: boolean;
  priceAuthorized?: boolean;
  mediaItems?: ProductMediaItem[];
  publicPriceDisplay?: string;
}

export interface AffiliateNetworkAccount {
  id: string;
  accountId?: string;
  slug: string;
  name: string;
  region: string;
  supportsApi: boolean;
  supportsReportingApi: boolean;
  supportsCsvImport: boolean;
  rateLimitPerMin: number;
  status:
    | 'not_configured'
    | 'pending_verification'
    | 'connected'
    | 'manual_only'
    | 'disabled_by_default'
    | 'error';
  detailStatus?: string;
  lastSyncedAt?: string;
  lastVerifiedAt?: string;
  lastError?: string;
  partnerTag?: string;
  credentialsConfigured: boolean;
  note: string;
  pricingTier?: 'free_documented' | 'paid' | 'unknown' | string;
  isOptionalPaidIntegration?: boolean;
  freeOperationAvailable?: boolean;
  productFeedAvailable?: boolean;
  productImagesAvailable?: boolean;
  rateLimitRemaining?: number | null;
  scopes?: string[];
}

export interface DraftMediaAssetDetail {
  id: string;
  asset_type: 'image' | 'video' | 'audio' | 'srt' | 'ass';
  storage_url: string;
  cloudinary_public_id?: string;
  width?: number | null;
  height?: number | null;
  duration_seconds?: number | null;
  used_text_only_fallback: boolean;
  verified_by_ffprobe: boolean;
}

export interface DraftReviewMetadata {
  review_state: string;
  display_status?: string;
  is_auto_validated?: boolean;
  automated_quality_gate_passed?: boolean;
  quality_gate_checked_at?: string | null;
  quality_gate_errors?: string[];
  approval_basis?: string | null;
  autopilot_v6?: boolean;
  scheduled_post_id?: string | null;
  review_note: string;
  reviewed_at: string | null;
  reviewed_by_email: string | null;
  submitted_for_review_at: string | null;
  platform: string;
  content_type: string;
  tone: string;
  live_publish_confirmed?: boolean;
  tracked_storefront_url?: string;
  template_preset?: string;
  campaign_date_ist?: string;
  campaign_time_ist?: string;
  music_only?: boolean;
  animation_style?: string;
  music_track_title?: string;
}

export interface ContentDraft {
  id: string;
  productId: string;
  productTitle: string;
  language: 'en' | 'ta';
  recommendation: string;
  shortCaption: string;
  features: string[];
  advantages: string[];
  limitations: string[];
  callToAction: string;
  hashtags: string[];
  reelNarration: string;
  storyContent: string;
  disclosure: string;
  validationPassed: boolean;
  validationErrors: string[];
  modelUsed: string;
  status: 'draft' | 'awaiting_review' | 'approved' | 'rejected';
  approvedByEmail?: string | null;
  mediaAssetId?: string | null;
  mediaAssetDetail?: DraftMediaAssetDetail | null;
  reviewMetadata?: DraftReviewMetadata;
  scheduledPostsCount?: number;
  createdAt: string;
  updatedAt?: string;
}

export interface PublishingSlot {
  id: string;
  timeIst: string;
  label: string;
  contentKind: 'image' | 'reel' | 'report';
  language: 'en' | 'ta';
  active: boolean;
  prepLeadMinutes: number;
  dayOfWeek?: string;
}

export interface AutomationJob {
  id: string;
  jobType:
    | 'sync_products'
    | 'verify_prices'
    | 'discover_offers'
    | 'generate_content'
    | 'render_image'
    | 'render_video'
    | 'prepare_publishing'
    | 'publish_post'
    | 'refresh_analytics'
    | 'send_daily_report';
  status: 'queued' | 'running' | 'completed' | 'failed' | 'skipped' | 'cancelled' | 'awaiting_review';
  idempotencyKey: string;
  scheduledFor: string;
  scheduledAt?: string;
  attemptCount: number;
  maxRetries: number;
  workerId?: string;
  heartbeatAt?: string;
  errorClass?: string;
  failureReason?: string;
  requiresReconciliation?: boolean;
}

export interface CommissionRecord {
  id: string;
  transactionId: string;
  networkName: string;
  productTitle: string;
  orderValue: number;
  commissionAmount: number;
  currency: string;
  status: 'pending' | 'approved' | 'rejected' | 'reversed';
  reportedClicks?: number;
  date: string;
}

export interface NotificationItem {
  id: string;
  eventType: string;
  severity: 'info' | 'warning' | 'error' | 'success';
  title: string;
  message: string;
  createdAt: string;
  read: boolean;
  deliveredTelegram: boolean;
}

export interface BrandKit {
  storeName: string;
  tagline: string;
  slug: string;
  primaryColor: string;
  secondaryColor: string;
  instagramUrl: string;
  telegramUrl: string;
  youtubeUrl: string;
}

export interface PublishingSafeguards {
  server: {
    dry_run: boolean;
    allow_live_publishing: boolean;
    enable_scheduled_live_publishing: boolean;
    automation_enabled: boolean;
  };
  workspace: {
    preview_mode: boolean;
    automation_enabled: boolean;
    global_pause: boolean;
  };
  live_publishing_allowed: boolean;
  effective_mode: 'live_permitted' | 'dry_run_only';
  blockers: string[];
  reason: string;
}

export interface WorkspaceApiRecord {
  id: string;
  name: string;
  slug: string;
  timezone: string;
  currency: string;
  preview_mode: boolean;
  automation_enabled: boolean;
  global_pause: boolean;
  max_images_per_day: number;
  max_reels_per_day: number;
  prep_lead_minutes: number;
  block_render_without_media_rights: boolean;
  affiliate_disclosure_en: string;
  affiliate_disclosure_ta: string;
  role?: 'owner' | 'admin' | 'editor' | 'viewer' | null;
  publishing_safeguards: PublishingSafeguards;
}

export interface WorkspaceConfig {
  name: string;
  slug: string;
  timezone: string;
  currency: string;
  dataMode: 'preview' | 'production';
  apiBaseUrl: string;
  previewMode?: boolean;
  role?: string | null;
  globalPause: boolean;
  automationEnabled: boolean;
  dryRun: boolean;
  allowLivePublishing: boolean;
  scheduledLivePublishing: boolean;
  serverAutomationEnabled?: boolean;
  publishingSafeguards?: PublishingSafeguards | null;
  maxImagesPerDay: number;
  maxReelsPerDay: number;
  prepLeadMinutes: number;
  blockRenderWithoutRights: boolean;
  disclosureEn: string;
  disclosureTa: string;
  telegramChatId: string;
  telegramDailyReportTime: string;
  brandKit: BrandKit;
}

export interface SocialConnectionInfo {
  id: string;
  provider: 'instagram' | 'facebook_page';
  external_account_id: string;
  account_name: string;
  username: string;
  linked_page_id: string;
  category: string;
  status: 'connected' | 'authorization_required' | 'permission_missing' | 'token_expired' | 'disconnected' | 'error';
  can_publish: boolean;
  is_selected: boolean;
  has_token: boolean;
  token_expires_at: string | null;
  granted_scopes: string[];
  missing_permissions: string[];
  asset_permissions: Array<string | { scope: string; target_ids: string[] }>;
  last_verified_at: string | null;
  last_error: string;
}

export interface InstagramIntegrationStatus {
  configured: boolean;
  config_id_present: boolean;
  login_mode: string;
  redirect_uri: string;
  authorized: boolean;
  connected: boolean;
  can_publish: boolean;
  selection_required?: boolean;
  token_type?: string;
  is_non_expiring?: boolean;
  account: SocialConnectionInfo | null;
  accounts?: SocialConnectionInfo[];
}

export interface FacebookIntegrationStatus {
  configured: boolean;
  authorized: boolean;
  connected: boolean;
  can_publish: boolean;
  selected_page: SocialConnectionInfo | null;
  pages: SocialConnectionInfo[];
}

export interface CloudinaryIntegrationStatus {
  configured: boolean;
  credentials_present: {
    CLOUDINARY_CLOUD_NAME: boolean;
    CLOUDINARY_API_KEY: boolean;
    CLOUDINARY_API_SECRET: boolean;
  };
  missing: string[];
}

export interface TelegramIntegrationStatus {
  channel_id?: string | null;
  configured: boolean;
  destination_configured: boolean;
  masked_destination: string;
  enabled: boolean;
  ready: boolean;
  token_source: 'workspace_override' | 'server_default' | 'missing';
  daily_report_time_ist: string;
}

export interface NotificationChannelRecord {
  id: string;
  workspace: string;
  channel_type: 'telegram' | 'email' | 'webhook';
  destination_id: string;
  is_enabled: boolean;
  daily_report_time_ist: string;
  has_token_override?: boolean;
}

export interface IntegrationsStatusResponse {
  workspace_id: string;
  workspace_name: string;
  checked_at: string;
  safeguards: {
    dry_run: boolean;
    allow_live_publishing: boolean;
    enable_scheduled_live_publishing: boolean;
    automation_enabled: boolean;
    workspace_global_pause: boolean;
  };
  instagram: InstagramIntegrationStatus;
  facebook: FacebookIntegrationStatus;
  cloudinary: CloudinaryIntegrationStatus;
  telegram: TelegramIntegrationStatus;
}

export interface CloudinaryTestResponse {
  ok: boolean;
  status?: string;
  configured?: boolean;
  credentials_present?: CloudinaryIntegrationStatus['credentials_present'];
  missing?: string[];
  test_asset_ref?: string;
  cleaned_up?: boolean;
  cleanup_error?: string;
  checked_at?: string;
  message: string;
}

export interface TelegramTestResponse {
  ok: boolean;
  status?: string;
  sent_at?: string;
  message: string;
}

export interface DjangoWorkspaceSummary {
  id: string;
  name: string;
  slug: string;
  role: string;
  preview_mode?: boolean;
  automation_enabled?: boolean;
  global_pause?: boolean;
}

export interface MediaAssetRecord {
  id: string;
  workspace: string;
  product: string;
  product_title?: string;
  asset_type: 'image' | 'video' | 'audio' | 'srt' | 'ass';
  storage_url: string;
  cloudinary_public_id: string;
  width?: number | null;
  height?: number | null;
  duration_seconds?: number | null;
  codec_info?: Record<string, unknown>;
  used_text_only_fallback: boolean;
  verified_by_ffprobe: boolean;
  created_at: string;
  updated_at?: string;
}

export interface VideoProjectRecord {
  id: string;
  workspace: string;
  product: string;
  product_title?: string;
  draft?: string | null;
  language: 'en' | 'ta';
  voice_name: string;
  narration_script: string;
  normalized_script?: string;
  duration_target_seconds: number;
  video_asset?: string | null;
  video_asset_detail?: {
    id: string;
    storage_url: string;
    cloudinary_public_id: string;
    width?: number | null;
    height?: number | null;
    duration_seconds?: number | null;
    used_text_only_fallback: boolean;
    verified_by_ffprobe: boolean;
  } | null;
  srt_content?: string;
  ass_content?: string;
  render_status: 'pending' | 'rendering' | 'completed' | 'failed';
  error_reason?: string;
  created_at: string;
  updated_at?: string;
}

export interface AutomationJobRecord {
  id: string;
  workspace: string;
  job_type: string;
  status:
    | 'queued'
    | 'running'
    | 'completed'
    | 'failed'
    | 'skipped'
    | 'cancelled'
    | 'awaiting_review'
    | 'waiting_for_provider'
    | 'waiting_for_quota'
    | 'needs_review';
  idempotency_key: string;
  payload: Record<string, unknown>;
  scheduled_for: string;
  attempt_count: number;
  max_retries: number;
  worker_id?: string;
  lease_expires_at?: string | null;
  heartbeat_at?: string | null;
  error_class?: string;
  failure_reason?: string;
  failure_classification?: string;
  next_eligible_at?: string | null;
  requires_reconciliation?: boolean;
  created_at: string;
  updated_at: string;
}

export interface MetaErrorDiagnostic {
  stage?: string;
  http_status?: number | null;
  message?: string;
  code?: number | string | null;
  error_subcode?: number | string | null;
  type?: string | null;
  fbtrace_id?: string | null;
  error_user_title?: string | null;
  error_user_msg?: string | null;
  recorded_at?: string;
}

export interface ScheduledPostExecutionSummary {
  mode:
    | 'live_published'
    | 'processing_container'
    | 'simulated_dry_run'
    | 'dry_run_pending'
    | 'live_pending'
    | 'failed'
    | 'cancelled'
    | 'reconciliation_required';
  simulated: boolean;
  published_to_meta: boolean;
  counts_toward_quota?: boolean;
  simulation_completed_at?: string | null;
  last_job_id?: string | null;
  last_job_type?: string | null;
  last_job_status?: string | null;
  last_job_error?: string;
  job_stage?: string | null;
  meta_creation_id?: string | null;
  meta_container_status?: string | null;
  meta_container_poll_count?: number | null;
  meta_container_defer_count?: number | null;
  meta_error?: MetaErrorDiagnostic | null;
  requires_reconciliation?: boolean;
  telegram_notified?: boolean;
  checks?: Record<string, unknown> | null;
}

export interface ScheduledPostRecord {
  id: string;
  workspace: string;
  product: string;
  product_title?: string;
  draft?: string | null;
  draft_caption?: string;
  draft_status?: string;
  draft_auto_validated?: boolean;
  draft_language?: string;
  media_asset?: string | null;
  media_asset_detail?: DraftMediaAssetDetail | null;
  channel: string;
  content_kind: 'image' | 'reel';
  scheduled_for: string;
  prepare_after?: string | null;
  status: string;
  skip_reason?: string;
  is_dry_run: boolean;
  execution_summary?: ScheduledPostExecutionSummary;
  created_at?: string;
  updated_at?: string;
}

export interface DashboardSummaryResponse {
  workspace: string;
  preview_mode: boolean;
  active_products: number;
  networks_connected: number;
  posts_published_today: number;
  live_published_total: number;
  dry_run_simulations_today: number;
  dry_run_simulations_total: number;
  scheduled_posts: number;
  reconciliation_required: number;
  rendered_reels: number;
  failed_jobs: number;
  outbound_link_clicks_local: number;
  reported_clicks_merchant: number | string;
  reported_conversions: number;
  pending_commissions: string;
  confirmed_commissions: string;
}

export interface MusicStyleOption {
  key: string;
  label: string;
  description: string;
  default_bpm: number;
  recommended_categories: string[];
}

export interface AnimationStyleOption {
  key: string;
  label: string;
  description: string;
}

export interface MusicTrackRecord {
  id: string;
  title: string;
  style: string;
  style_label: string;
  description?: string;
  bpm: number;
  source: 'builtin_original' | 'uploaded_licensed';
  storage_url?: string;
  duration_seconds?: number | null;
  license_type: string;
  rights_source: string;
  permission_evidence?: string;
  commercial_use_allowed: boolean;
  recommended_categories?: string[];
  created_at?: string;
}

export interface MusicLibraryResponse {
  styles: MusicStyleOption[];
  animation_styles: AnimationStyleOption[];
  builtin_tracks: MusicTrackRecord[];
  uploaded_tracks: MusicTrackRecord[];
}

export interface CampaignPostItem {
  id: string;
  product_id: string;
  product_title: string;
  merchant: string;
  public_price_display?: string;
  content_kind: 'image' | 'reel';
  channel: string;
  scheduled_for: string;
  time_ist: string;
  slot_id?: string | null;
  slot_label?: string;
  status: string;
  skip_reason?: string;
  is_dry_run: boolean;
  is_campaign: boolean;
  draft_id?: string | null;
  draft_language: 'en' | 'ta';
  draft_status: string;
  auto_validated?: boolean;
  draft_caption: string;
  tracked_storefront_url?: string;
  template_preset?: string;
  music_only: boolean;
  animation_style?: string;
  music_track_title?: string;
  live_publish_confirmed: boolean;
  render_status: string;
  render_progress_pct: number;
  media_asset?: {
    id: string;
    asset_type: 'image' | 'video';
    storage_url: string;
    width?: number | null;
    height?: number | null;
  } | null;
  published_url?: string | null;
  platform_post_id?: string | null;
  published_at?: string | null;
}

export interface CampaignDayPlan {
  date_ist: string;
  counts: {
    total: number;
    images: number;
    reels: number;
    rendered: number;
    awaiting_review: number;
    auto_validated?: number;
    approved: number;
    published_live: number;
    skipped: number;
  };
  posts: CampaignPostItem[];
}

export interface FreeTierQuotaStatus {
  policy: {
    strict_free_mode: boolean;
    monthly_paid_api_budget_inr: number;
    allow_paid_ai_video: boolean;
    allow_paid_integrations: boolean;
    billing_enabled: boolean;
    paid_subscriptions_enabled: boolean;
    video_animation_engine: string;
    gemini_text_model: string;
    auto_pause_before_quota: boolean;
    pause_at_pct: number;
  };
  checked_at_ist: string;
  month_ist: string;
  next_daily_reset_ist?: string;
  next_monthly_reset_ist?: string;
  generation_paused: boolean;
  paused_resources: string[];
  pause_reasons: string[];
  provider_rate_limits?: Record<
    string,
    {
      calls_today: number;
      consecutive_errors: number;
      cooling_down: boolean;
      cooldown_until: string | null;
    }
  >;
  quotas: {
    github_actions: {
      label: string;
      used: number;
      limit: number;
      unit: string;
      runs_this_month: number;
      workspace_runs_this_month: number;
      usage_pct: number;
      pause_at_pct: number;
      paused: boolean;
    };
    cloudinary: {
      label: string;
      storage_mb: number;
      storage_limit_mb: number;
      monthly_uploads: number;
      monthly_uploads_limit: number;
      workspace_assets: number;
      bandwidth_used_mb?: number | null;
      usage_pct: number;
      pause_at_pct: number;
      paused: boolean;
      live_api?: Record<string, unknown> | null;
    };
    gemini_free_tier: {
      label: string;
      used: number;
      limit: number;
      unit: string;
      model: string;
      usage_pct: number;
      pause_at_pct: number;
      paused: boolean;
    };
    neon_database?: {
      vendor: string;
      storage_mb: number | null;
      limit_mb: number;
      usage_pct: number;
    };
  };
}

export interface DailyCampaignStatusResponse {
  workspace_id: string;
  now_ist: string;
  safeguards: PublishingSafeguards;
  free_tier?: FreeTierQuotaStatus;
  telegram: TelegramIntegrationStatus;
  quotas: {
    max_images_per_day: number;
    max_reels_per_day: number;
    prep_lead_minutes: number;
  };
  slots: Array<{
    id: string;
    time_ist: string;
    label: string;
    content_kind: 'image' | 'reel' | 'report';
    language: 'en' | 'ta';
    is_active: boolean;
    prep_lead_minutes: number;
  }>;
  today: CampaignDayPlan;
  tomorrow: CampaignDayPlan;
  publishing_history: Array<{
    id: string;
    product_id: string;
    product_title: string;
    channel: string;
    content_kind: string;
    platform_post_id: string;
    published_url?: string | null;
    published_at: string;
    is_dry_run: boolean;
  }>;
  last_daily_report?: {
    id: string;
    period_end: string;
    sent_at?: string | null;
    summary: Record<string, unknown>;
  } | null;
}

export interface BulkReviewResponse {
  ok: boolean;
  action: 'approve' | 'reject' | 'request_changes';
  updated_count: number;
  errors: Array<{ draft_id: string; error: string }>;
  drafts: unknown[];
}

export type V7SubsystemStatus = 'healthy' | 'degraded' | 'paused' | 'unconfigured' | 'error';

export interface V7SubsystemHealth {
  id: string;
  name: string;
  category: string;
  status: V7SubsystemStatus;
  last_run: string | null;
  next_run: string | null;
  last_error: string;
  root_cause: string;
  recovery_action: string;
  details: Record<string, unknown>;
}

export interface V7HealthReport {
  checked_at_ist: string;
  workspace_id: string;
  workspace_name: string;
  overall_status: 'healthy' | 'degraded' | 'error';
  counts: {
    total: number;
    healthy: number;
    degraded: number;
    paused: number;
    unconfigured: number;
    error: number;
  };
  subsystems: V7SubsystemHealth[];
  free_tier: FreeTierQuotaStatus;
}

export interface V7ConnectionTestResponse {
  ok: boolean;
  tested_at_ist: string;
  live_probes: boolean;
  results: Array<{
    id: string;
    name: string;
    ok: boolean;
    detail: string;
  }>;
}

export interface AuthorizedMediaAssetItem {
  id: string;
  asset_key: string;
  provider: string;
  media_kind: string;
  subject_tags: string[];
  category: string;
  title: string;
  source_url: string;
  source_page_url: string;
  cloudinary_url: string;
  license_name: string;
  license_url: string;
  attribution: string;
  width: number;
  height: number;
  reuse_count: number;
  is_blacklisted: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface AuthorizedMediaLibraryResponse {
  total: number;
  usable: number;
  results: AuthorizedMediaAssetItem[];
}


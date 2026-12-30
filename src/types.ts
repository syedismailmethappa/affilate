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
  verifiedAt?: string;
  offerExpiresAt?: string;
  networkSlug: string;
  networkName: string;
  status: 'draft' | 'approved' | 'paused' | 'expired' | 'unavailable';
  favorite: boolean;
  merchantRestricted: boolean;
  priceAuthorized?: boolean;
}

export interface AffiliateNetworkAccount {
  id: string;
  slug: string;
  name: string;
  region: string;
  supportsApi: boolean;
  supportsReportingApi: boolean;
  supportsCsvImport: boolean;
  rateLimitPerMin: number;
  status: 'not_configured' | 'pending_verification' | 'connected' | 'manual_only' | 'error';
  lastSyncedAt?: string;
  partnerTag?: string;
  credentialsConfigured: boolean;
  note: string;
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
  createdAt: string;
}

export interface PublishingSlot {
  id: string;
  timeIst: string;
  label: string;
  contentKind: 'image' | 'reel' | 'report';
  language: 'en' | 'ta';
  active: boolean;
  prepLeadMinutes: number;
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

export interface WorkspaceConfig {
  name: string;
  slug: string;
  timezone: string;
  currency: string;
  dataMode: 'preview' | 'production';
  apiBaseUrl: string;
  globalPause: boolean;
  automationEnabled: boolean;
  dryRun: boolean;
  allowLivePublishing: boolean;
  scheduledLivePublishing: boolean;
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
}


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

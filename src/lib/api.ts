// Typed Django 5.2 REST Framework API client.
// Tokens are kept strictly in JS memory rather than localStorage.

import type { BackgroundConfig } from './backgroundPresets';
import type { MotionConfig } from './motionPresets';
import type {
  AuthorizedMediaLibraryResponse,
  AutomationJobRecord,
  BulkReviewResponse,
  CloudinaryTestResponse,
  ContentDraft,
  DailyCampaignStatusResponse,
  DashboardSummaryResponse,
  DjangoWorkspaceSummary,
  FreeTierQuotaStatus,
  IntegrationsStatusResponse,
  MediaAssetRecord,
  MusicLibraryResponse,
  MusicTrackRecord,
  NotificationChannelRecord,
  Product,
  ProductMediaItem,
  PublishingSafeguards,
  PublishingSlot,
  ScheduledPostRecord,
  SocialConnectionInfo,
  TelegramIntegrationStatus,
  TelegramTestResponse,
  V7ConnectionTestResponse,
  V7HealthReport,
  VideoProjectRecord,
  WorkspaceApiRecord,
} from '../types';

let accessTokenMemory: string | null = null;

export function setAccessToken(token: string | null): void {
  accessTokenMemory = token;
}

export function getAccessToken(): string | null {
  return accessTokenMemory;
}

export function getDefaultApiBaseUrl(): string {
  return (import.meta.env.VITE_API_BASE_URL as string | undefined) || 'http://localhost:8000/api/v1';
}

export interface HealthProbeResult {
  reachable: boolean;
  status: string;
  safeguards?: {
    dry_run: boolean;
    allow_live_publishing: boolean;
    enable_scheduled_live_publishing: boolean;
    automation_enabled: boolean;
  };
  error?: string;
}

export async function probeDjangoBackend(baseUrl: string): Promise<HealthProbeResult> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    const res = await fetch(`${baseUrl.replace(/\/$/, '')}/health/`, {
      method: 'GET',
      signal: controller.signal,
    });
    clearTimeout(timer);
    if (!res.ok) {
      return { reachable: false, status: 'error', error: `HTTP ${res.status}` };
    }
    const data = await res.json();
    return {
      reachable: true,
      status: data.status ?? 'ok',
      safeguards: data.safeguards,
    };
  } catch (err) {
    return {
      reachable: false,
      status: 'unreachable',
      error: err instanceof Error ? err.message : 'Unable to reach Django API.',
    };
  }
}

function formatApiErrorPayload(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== 'object') return fallback;
  const obj = payload as Record<string, unknown>;
  if (typeof obj.detail === 'string' && obj.detail.trim()) return obj.detail.trim();
  if (typeof obj.error === 'string' && obj.error.trim()) return obj.error.trim();
  if (typeof obj.message === 'string' && obj.message.trim()) return obj.message.trim();
  const parts: string[] = [];
  for (const [field, value] of Object.entries(obj)) {
    if (Array.isArray(value)) {
      const joined = value.map((v) => String(v)).filter(Boolean).join(' ');
      if (joined) {
        parts.push(field === 'non_field_errors' ? joined : `${field.replace(/_/g, ' ')}: ${joined}`);
      }
    } else if (typeof value === 'string' && value.trim()) {
      parts.push(field === 'non_field_errors' ? value.trim() : `${field.replace(/_/g, ' ')}: ${value.trim()}`);
    }
  }
  return parts.length > 0 ? parts.join(' | ') : fallback;
}

export async function apiRequest<T>(
  baseUrl: string,
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has('Content-Type') && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }
  if (accessTokenMemory) {
    headers.set('Authorization', `Bearer ${accessTokenMemory}`);
  }
  const res = await fetch(`${baseUrl.replace(/\/$/, '')}${path}`, { ...options, headers });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    let payload: unknown = undefined;
    try {
      payload = await res.json();
      message = formatApiErrorPayload(payload, message);
    } catch {
      // keep fallback
    }
    const err = new Error(message) as Error & { status?: number; payload?: unknown };
    err.status = res.status;
    err.payload = payload;
    throw err;
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

export interface DjangoAuthMeResponse {
  user: {
    id: string;
    email: string;
    full_name?: string;
  };
  workspaces: DjangoWorkspaceSummary[];
}

export async function loginToDjango(
  baseUrl: string,
  email: string,
  password: string
): Promise<{ access: string; me: DjangoAuthMeResponse }> {
  const tokenPayload = await apiRequest<{ access: string; refresh?: string }>(
    baseUrl,
    '/auth/login/',
    {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }
  );
  setAccessToken(tokenPayload.access);
  const me = await fetchDjangoMe(baseUrl);
  return { access: tokenPayload.access, me };
}

export function fetchDjangoMe(baseUrl: string): Promise<DjangoAuthMeResponse> {
  return apiRequest<DjangoAuthMeResponse>(baseUrl, '/auth/me/', { method: 'GET' });
}

export function fetchWorkspaceDetail(
  baseUrl: string,
  workspaceId: string
): Promise<WorkspaceApiRecord> {
  return apiRequest<WorkspaceApiRecord>(
    baseUrl,
    `/auth/workspaces/${encodeURIComponent(workspaceId)}/`,
    { method: 'GET' }
  );
}

export function updateWorkspacePublishingControls(
  baseUrl: string,
  workspaceId: string,
  payload: {
    preview_mode?: boolean;
    automation_enabled?: boolean;
    global_pause?: boolean;
    confirm_live_controls?: boolean;
  }
): Promise<WorkspaceApiRecord> {
  return apiRequest<WorkspaceApiRecord>(
    baseUrl,
    `/auth/workspaces/${encodeURIComponent(workspaceId)}/publishing-controls/`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }
  );
}

export function fetchIntegrationsStatus(
  baseUrl: string,
  workspaceId: string
): Promise<IntegrationsStatusResponse> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  return apiRequest<IntegrationsStatusResponse>(baseUrl, `/publishing/integrations/?${qs}`, {
    method: 'GET',
  });
}

export function startInstagramOAuth(
  baseUrl: string,
  workspaceId: string,
  mode: 'connect' | 'reauthorize' = 'connect'
): Promise<{ authorization_url: string; state_expires_in: number; mode: string; login_mode: string }> {
  return apiRequest(baseUrl, '/publishing/oauth/instagram/start/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, mode }),
  });
}

export function refreshInstagramStatus(
  baseUrl: string,
  workspaceId: string
): Promise<{ account: SocialConnectionInfo }> {
  return apiRequest(baseUrl, '/publishing/instagram/refresh/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function selectInstagramAccount(
  baseUrl: string,
  workspaceId: string,
  accountId: string
): Promise<{ selected_account: SocialConnectionInfo }> {
  return apiRequest(baseUrl, '/publishing/instagram/select/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, account_id: accountId }),
  });
}

export function disconnectInstagram(
  baseUrl: string,
  workspaceId: string
): Promise<{ disconnected: boolean }> {
  return apiRequest(baseUrl, '/publishing/instagram/disconnect/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function discoverFacebookPages(
  baseUrl: string,
  workspaceId: string
): Promise<{ pages: SocialConnectionInfo[]; count: number }> {
  return apiRequest(baseUrl, '/publishing/facebook/pages/discover/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function selectFacebookPage(
  baseUrl: string,
  workspaceId: string,
  pageId: string
): Promise<{ selected_page: SocialConnectionInfo }> {
  return apiRequest(baseUrl, '/publishing/facebook/pages/select/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, page_id: pageId }),
  });
}

export function disconnectFacebookPage(
  baseUrl: string,
  workspaceId: string
): Promise<{ disconnected: boolean }> {
  return apiRequest(baseUrl, '/publishing/facebook/pages/disconnect/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function testCloudinaryConnection(
  baseUrl: string,
  workspaceId: string
): Promise<CloudinaryTestResponse> {
  return apiRequest<CloudinaryTestResponse>(baseUrl, '/publishing/cloudinary/test/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function sendTelegramTestMessage(
  baseUrl: string,
  workspaceId: string,
  confirm: boolean
): Promise<TelegramTestResponse> {
  return apiRequest<TelegramTestResponse>(baseUrl, '/publishing/telegram/test/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, confirm }),
  });
}

export async function fetchTelegramChannel(
  baseUrl: string,
  workspaceId: string
): Promise<NotificationChannelRecord | null> {
  const qs = new URLSearchParams({ workspace: workspaceId, channel_type: 'telegram' }).toString();
  const payload = await apiRequest<
    NotificationChannelRecord[] | { results?: NotificationChannelRecord[] }
  >(baseUrl, `/analytics/notification-channels/?${qs}`, { method: 'GET' });
  const rows = Array.isArray(payload) ? payload : payload?.results ?? [];
  return rows.find((row) => row.channel_type === 'telegram' && row.workspace === workspaceId) ?? null;
}

export function saveTelegramChannel(
  baseUrl: string,
  payload: {
    id?: string;
    workspace: string;
    destination_id: string;
    is_enabled: boolean;
    daily_report_time_ist: string;
  }
): Promise<NotificationChannelRecord> {
  const body = JSON.stringify({
    workspace: payload.workspace,
    channel_type: 'telegram',
    destination_id: payload.destination_id.trim(),
    is_enabled: payload.is_enabled,
    daily_report_time_ist: payload.daily_report_time_ist.trim() || '22:00',
  });
  if (payload.id) {
    return apiRequest<NotificationChannelRecord>(
      baseUrl,
      `/analytics/notification-channels/${encodeURIComponent(payload.id)}/`,
      { method: 'PATCH', body }
    );
  }
  return apiRequest<NotificationChannelRecord>(baseUrl, '/analytics/notification-channels/', {
    method: 'POST',
    body,
  });
}

function unwrapList<T>(payload: T[] | { results?: T[] }): T[] {
  return Array.isArray(payload) ? payload : payload?.results ?? [];
}

interface PaginatedResponse<T> {
  count?: number;
  next?: string | null;
  previous?: string | null;
  results?: T[];
}

interface RawProduct {
  id: string;
  workspace?: string;
  title: string;
  merchant: string;
  category: string;
  description?: string;
  current_price: string | number;
  original_price?: string | number | null;
  original_price_verified?: boolean;
  currency?: string;
  availability?: Product['availability'];
  affiliate_url: string;
  source_url: string;
  verified_at?: string | null;
  offer_expires_at?: string | null;
  network_name?: string;
  network_slug_display?: string;
  status?: Product['status'];
  is_favorite?: boolean;
  merchant_restricted?: boolean;
  is_price_authorized?: boolean;
  public_price_display?: string;
  is_preview_fixture?: boolean;
  media_items?: ProductMediaItem[];
}

export function mapApiProduct(raw: RawProduct): Product {
  const mediaItems = Array.isArray(raw.media_items) ? raw.media_items : [];
  const primary = mediaItems.find((m) => m.is_primary) ?? mediaItems[0];
  return {
    id: raw.id,
    title: raw.title,
    merchant: raw.merchant || '',
    category: (raw.category || 'other') as Product['category'],
    description: raw.description || '',
    currentPrice: Number(raw.current_price ?? 0) || 0,
    originalPrice: raw.original_price != null ? Number(raw.original_price) : undefined,
    originalPriceVerified: Boolean(raw.original_price_verified),
    currency: raw.currency || 'INR',
    availability: raw.availability || 'unknown',
    affiliateUrl: raw.affiliate_url || '',
    sourceUrl: raw.source_url || '',
    imageUrl: primary?.image_url,
    imageRights: primary?.rights_status ?? 'unverified',
    verifiedAt: raw.verified_at ?? undefined,
    offerExpiresAt: raw.offer_expires_at ?? undefined,
    networkSlug:
      raw.network_slug_display ||
      (raw.network_name || 'custom').toLowerCase().replace(/[^a-z0-9]+/g, '_'),
    networkName: raw.network_name || 'Manual Entry',
    status: raw.status || 'draft',
    favorite: Boolean(raw.is_favorite),
    merchantRestricted: Boolean(raw.merchant_restricted),
    priceAuthorized: raw.is_price_authorized,
    mediaItems,
    publicPriceDisplay: raw.public_price_display,
  };
}

interface RawDraft {
  id: string;
  product: string;
  product_title?: string;
  language: 'en' | 'ta';
  recommendation?: string;
  short_caption?: string;
  features_summary?: string[];
  advantages_limitations?: { advantages?: string[]; limitations?: string[] } | Record<string, unknown>;
  call_to_action?: string;
  hashtags?: string[];
  reel_narration?: string;
  story_content?: string;
  affiliate_disclosure?: string;
  script_validation_passed?: boolean;
  script_validation_errors?: string[];
  model_used?: string;
  approval_status?: ContentDraft['status'];
  approved_by_email?: string | null;
  media_asset_id?: string | null;
  media_asset_detail?: ContentDraft['mediaAssetDetail'];
  review_metadata?: ContentDraft['reviewMetadata'];
  scheduled_posts_count?: number;
  created_at: string;
  updated_at?: string;
}

export function mapApiDraft(raw: RawDraft): ContentDraft {
  const al =
    raw.advantages_limitations && typeof raw.advantages_limitations === 'object'
      ? (raw.advantages_limitations as { advantages?: string[]; limitations?: string[] })
      : {};
  return {
    id: raw.id,
    productId: raw.product,
    productTitle: raw.product_title || 'Product',
    language: raw.language === 'ta' ? 'ta' : 'en',
    recommendation: raw.recommendation || '',
    shortCaption: raw.short_caption || '',
    features: Array.isArray(raw.features_summary) ? raw.features_summary : [],
    advantages: Array.isArray(al.advantages) ? al.advantages : [],
    limitations: Array.isArray(al.limitations) ? al.limitations : [],
    callToAction: raw.call_to_action || '',
    hashtags: Array.isArray(raw.hashtags) ? raw.hashtags : [],
    reelNarration: raw.reel_narration || '',
    storyContent: raw.story_content || '',
    disclosure: raw.affiliate_disclosure || '',
    validationPassed: Boolean(raw.script_validation_passed),
    validationErrors: Array.isArray(raw.script_validation_errors) ? raw.script_validation_errors : [],
    modelUsed: raw.model_used || '',
    status: raw.approval_status || 'draft',
    approvedByEmail: raw.approved_by_email ?? null,
    mediaAssetId: raw.media_asset_id ?? null,
    mediaAssetDetail: raw.media_asset_detail ?? null,
    reviewMetadata: raw.review_metadata,
    scheduledPostsCount: typeof raw.scheduled_posts_count === 'number' ? raw.scheduled_posts_count : 0,
    createdAt: raw.created_at,
    updatedAt: raw.updated_at,
  };
}

export async function fetchWorkspaceProducts(baseUrl: string, workspaceId: string): Promise<Product[]> {
  const all: RawProduct[] = [];
  let page = 1;
  const maxPages = 10;
  while (page <= maxPages) {
    const qs = new URLSearchParams({ workspace: workspaceId, page: String(page) }).toString();
    const payload = await apiRequest<RawProduct[] | PaginatedResponse<RawProduct>>(
      baseUrl,
      `/commerce/products/?${qs}`,
      { method: 'GET' }
    );
    if (Array.isArray(payload)) {
      all.push(...payload);
      break;
    }
    const pageRows = Array.isArray(payload?.results) ? payload.results : [];
    all.push(...pageRows);
    if (!payload?.next || pageRows.length === 0) break;
    page += 1;
  }
  return all.map(mapApiProduct);
}

export interface ProductWritePayload {
  workspace: string;
  network_slug?: string;
  title: string;
  merchant: string;
  category: Product['category'];
  description?: string;
  current_price: number;
  original_price?: number | null;
  currency?: string;
  availability?: Product['availability'];
  source_url: string;
  affiliate_url: string;
  status?: Product['status'];
  is_favorite?: boolean;
}

export async function createWorkspaceProduct(
  baseUrl: string,
  payload: ProductWritePayload
): Promise<Product> {
  const raw = await apiRequest<RawProduct>(baseUrl, '/commerce/products/', {
    method: 'POST',
    body: JSON.stringify({
      ...payload,
      network_slug: payload.network_slug || 'custom',
      currency: payload.currency || 'INR',
      availability: payload.availability || 'in_stock',
      status: payload.status || 'draft',
      original_price: payload.original_price ?? null,
    }),
  });
  return mapApiProduct(raw);
}

export async function updateWorkspaceProduct(
  baseUrl: string,
  productId: string,
  payload: Partial<ProductWritePayload>
): Promise<Product> {
  const raw = await apiRequest<RawProduct>(
    baseUrl,
    `/commerce/products/${encodeURIComponent(productId)}/`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }
  );
  return mapApiProduct(raw);
}

export async function deleteWorkspaceProduct(
  baseUrl: string,
  productId: string
): Promise<void> {
  await apiRequest<void>(baseUrl, `/commerce/products/${encodeURIComponent(productId)}/`, {
    method: 'DELETE',
  });
}

export async function verifyWorkspaceProduct(
  baseUrl: string,
  productId: string
): Promise<Product> {
  const raw = await apiRequest<RawProduct>(
    baseUrl,
    `/commerce/products/${encodeURIComponent(productId)}/verify/`,
    { method: 'POST' }
  );
  return mapApiProduct(raw);
}

export async function approveWorkspaceProduct(
  baseUrl: string,
  productId: string
): Promise<Product> {
  const raw = await apiRequest<RawProduct>(
    baseUrl,
    `/commerce/products/${encodeURIComponent(productId)}/approve/`,
    { method: 'POST' }
  );
  return mapApiProduct(raw);
}

export async function importWorkspaceProductsCsv(
  baseUrl: string,
  workspaceId: string,
  file: File,
  networkSlug = 'custom'
): Promise<{
  created?: number;
  updated?: number;
  skipped?: number;
  duplicates_skipped?: number;
  errors?: string[];
}> {
  const formData = new FormData();
  formData.append('workspace', workspaceId);
  formData.append('file', file);
  formData.append('network_slug', networkSlug);
  return apiRequest(baseUrl, '/commerce/products/import-csv/', {
    method: 'POST',
    body: formData,
  });
}

export async function uploadProductMedia(
  baseUrl: string,
  productId: string,
  formData: FormData
): Promise<{ media_item: ProductMediaItem; media_asset_id: string; product: Product }> {
  const data = await apiRequest<{
    media_item: ProductMediaItem;
    media_asset_id: string;
    product: RawProduct;
  }>(baseUrl, `/commerce/products/${encodeURIComponent(productId)}/upload-media/`, {
    method: 'POST',
    body: formData,
  });
  return {
    media_item: data.media_item,
    media_asset_id: data.media_asset_id,
    product: mapApiProduct(data.product),
  };
}

export async function setPrimaryProductMedia(
  baseUrl: string,
  productId: string,
  mediaId: string
): Promise<Product> {
  const raw = await apiRequest<RawProduct>(
    baseUrl,
    `/commerce/products/${encodeURIComponent(productId)}/media/${encodeURIComponent(mediaId)}/set-primary/`,
    { method: 'POST' }
  );
  return mapApiProduct(raw);
}

export async function deleteProductMedia(
  baseUrl: string,
  productId: string,
  mediaId: string
): Promise<Product> {
  const raw = await apiRequest<RawProduct>(
    baseUrl,
    `/commerce/products/${encodeURIComponent(productId)}/media/${encodeURIComponent(mediaId)}/`,
    { method: 'DELETE' }
  );
  return mapApiProduct(raw);
}

export async function fetchWorkspaceDrafts(
  baseUrl: string,
  workspaceId: string,
  approvalStatus?: string
): Promise<ContentDraft[]> {
  const params = new URLSearchParams({ workspace: workspaceId });
  if (approvalStatus && approvalStatus !== 'all') {
    params.set('approval_status', approvalStatus);
  }
  const payload = await apiRequest<RawDraft[] | PaginatedResponse<RawDraft>>(
    baseUrl,
    `/content/drafts/?${params.toString()}`,
    { method: 'GET' }
  );
  return unwrapList(payload).map(mapApiDraft);
}

export interface ContentDraftWritePayload {
  workspace: string;
  product: string;
  language: 'en' | 'ta';
  recommendation?: string;
  short_caption: string;
  features_summary?: string[];
  comparison_notes?: string;
  advantages_limitations?: Record<string, unknown>;
  call_to_action?: string;
  hashtags?: string[];
  reel_narration?: string;
  story_content?: string;
  affiliate_disclosure?: string;
  approval_status?: 'draft' | 'awaiting_review';
  media_asset?: string | null;
  platform?: string;
  content_type?: string;
  tone?: string;
}

export async function createWorkspaceDraft(
  baseUrl: string,
  payload: ContentDraftWritePayload
): Promise<ContentDraft> {
  const raw = await apiRequest<RawDraft>(baseUrl, '/content/drafts/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return mapApiDraft(raw);
}

export async function updateWorkspaceDraft(
  baseUrl: string,
  draftId: string,
  payload: Partial<ContentDraftWritePayload>
): Promise<ContentDraft> {
  const raw = await apiRequest<RawDraft>(
    baseUrl,
    `/content/drafts/${encodeURIComponent(draftId)}/`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }
  );
  return mapApiDraft(raw);
}

export async function submitDraftForReview(
  baseUrl: string,
  draftId: string,
  mediaAssetId?: string | null
): Promise<ContentDraft> {
  const body = mediaAssetId ? { media_asset: mediaAssetId } : {};
  const raw = await apiRequest<RawDraft>(
    baseUrl,
    `/content/drafts/${encodeURIComponent(draftId)}/submit-review/`,
    {
      method: 'POST',
      body: JSON.stringify(body),
    }
  );
  return mapApiDraft(raw);
}

export async function approveWorkspaceDraft(
  baseUrl: string,
  draftId: string,
  note = '',
  confirmLivePublish = false
): Promise<ContentDraft> {
  const raw = await apiRequest<RawDraft>(
    baseUrl,
    `/content/drafts/${encodeURIComponent(draftId)}/approve/`,
    {
      method: 'POST',
      body: JSON.stringify({ note, confirm_live_publish: confirmLivePublish }),
    }
  );
  return mapApiDraft(raw);
}

export async function bulkReviewDrafts(
  baseUrl: string,
  payload: {
    workspace: string;
    draft_ids: string[];
    action: 'approve' | 'reject' | 'request_changes';
    note?: string;
    confirm_live_publish?: boolean;
  }
): Promise<BulkReviewResponse> {
  return apiRequest<BulkReviewResponse>(baseUrl, '/content/drafts/bulk-review/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function rejectWorkspaceDraft(
  baseUrl: string,
  draftId: string,
  note: string
): Promise<ContentDraft> {
  const raw = await apiRequest<RawDraft>(
    baseUrl,
    `/content/drafts/${encodeURIComponent(draftId)}/reject/`,
    {
      method: 'POST',
      body: JSON.stringify({ note }),
    }
  );
  return mapApiDraft(raw);
}

export async function requestDraftChanges(
  baseUrl: string,
  draftId: string,
  note: string
): Promise<ContentDraft> {
  const raw = await apiRequest<RawDraft>(
    baseUrl,
    `/content/drafts/${encodeURIComponent(draftId)}/request-changes/`,
    {
      method: 'POST',
      body: JSON.stringify({ note }),
    }
  );
  return mapApiDraft(raw);
}

export async function fetchScheduledPosts(
  baseUrl: string,
  workspaceId: string
): Promise<ScheduledPostRecord[]> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  const payload = await apiRequest<ScheduledPostRecord[] | PaginatedResponse<ScheduledPostRecord>>(
    baseUrl,
    `/automation/scheduled-posts/?${qs}`,
    { method: 'GET' }
  );
  return unwrapList(payload);
}

export interface ManualDryRunResult {
  ok: boolean;
  status?: string;
  dry_run?: boolean;
  simulated?: boolean;
  published_to_meta?: boolean;
  telegram_notified?: boolean;
  global_pause_unchanged?: boolean;
  errors?: string[];
  error?: string;
  checks?: Record<string, unknown>;
  scheduled_post?: ScheduledPostRecord;
}

export async function runScheduledPostDryRun(
  baseUrl: string,
  scheduledPostId: string
): Promise<ManualDryRunResult> {
  return apiRequest<ManualDryRunResult>(
    baseUrl,
    `/automation/scheduled-posts/${encodeURIComponent(scheduledPostId)}/dry-run/`,
    { method: 'POST', body: JSON.stringify({}) }
  );
}

export async function cancelScheduledPost(
  baseUrl: string,
  scheduledPostId: string,
  reason = ''
): Promise<{ ok: boolean; cancelled_jobs: number; scheduled_post: ScheduledPostRecord }> {
  return apiRequest<{ ok: boolean; cancelled_jobs: number; scheduled_post: ScheduledPostRecord }>(
    baseUrl,
    `/automation/scheduled-posts/${encodeURIComponent(scheduledPostId)}/cancel/`,
    { method: 'POST', body: JSON.stringify({ reason }) }
  );
}

export async function fetchDashboardSummary(
  baseUrl: string,
  workspaceId: string
): Promise<DashboardSummaryResponse> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  return apiRequest<DashboardSummaryResponse>(
    baseUrl,
    `/analytics/summary/?${qs}`,
    { method: 'GET' }
  );
}

export async function fetchMediaAssets(
  baseUrl: string,
  workspaceId: string
): Promise<MediaAssetRecord[]> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  const payload = await apiRequest<MediaAssetRecord[] | { results?: MediaAssetRecord[] }>(
    baseUrl,
    `/content/assets/?${qs}`,
    { method: 'GET' }
  );
  return unwrapList(payload);
}

export async function fetchVideoProjects(
  baseUrl: string,
  workspaceId: string
): Promise<VideoProjectRecord[]> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  const payload = await apiRequest<VideoProjectRecord[] | { results?: VideoProjectRecord[] }>(
    baseUrl,
    `/content/video-projects/?${qs}`,
    { method: 'GET' }
  );
  return unwrapList(payload);
}

export async function fetchAutomationJobs(
  baseUrl: string,
  workspaceId: string,
  jobType?: string,
  statusFilter?: string
): Promise<AutomationJobRecord[]> {
  const all: AutomationJobRecord[] = [];
  let page = 1;
  const maxPages = 10;
  while (page <= maxPages) {
    const params = new URLSearchParams({ workspace: workspaceId, page: String(page) });
    if (jobType) params.set('job_type', jobType);
    if (statusFilter) params.set('status', statusFilter);
    const payload = await apiRequest<
      AutomationJobRecord[] | PaginatedResponse<AutomationJobRecord>
    >(baseUrl, `/automation/jobs/?${params.toString()}`, { method: 'GET' });
    if (Array.isArray(payload)) {
      all.push(...payload);
      break;
    }
    const rows = Array.isArray(payload?.results) ? payload.results : [];
    all.push(...rows);
    if (!payload?.next || rows.length === 0) break;
    page += 1;
  }
  return all;
}

export function enqueueImageRender(
  baseUrl: string,
  payload: {
    workspace: string;
    product: string;
    draft?: string | null;
    format_type: '1080x1080' | '1080x1350' | '1080x1920';
    preset_key: string;
    language: 'en' | 'ta';
    background_config?: BackgroundConfig;
  }
): Promise<{
  duplicate: boolean;
  job: AutomationJobRecord;
  dispatch_status: string;
  dispatch_note?: string;
  text_only_expected?: boolean;
  message?: string;
}> {
  return apiRequest(baseUrl, '/content/studio/render-image/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function fetchMusicLibrary(
  baseUrl: string,
  workspaceId: string
): Promise<MusicLibraryResponse> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  return apiRequest<MusicLibraryResponse>(baseUrl, `/content/music-tracks/?${qs}`, {
    method: 'GET',
  });
}

export function uploadMusicTrack(
  baseUrl: string,
  formData: FormData
): Promise<MusicTrackRecord> {
  return apiRequest<MusicTrackRecord>(baseUrl, '/content/music-tracks/upload/', {
    method: 'POST',
    body: formData,
  });
}

export function deleteMusicTrack(baseUrl: string, trackId: string): Promise<void> {
  return apiRequest<void>(baseUrl, `/content/music-tracks/${encodeURIComponent(trackId)}/`, {
    method: 'DELETE',
  });
}

export function enqueueReelRender(
  baseUrl: string,
  payload: {
    workspace: string;
    product: string;
    draft?: string | null;
    language: 'en' | 'ta';
    voice_name?: string;
    narration_script?: string;
    duration_target_seconds?: number;
    music_only?: boolean;
    music_style?: string;
    music_track_id?: string | null;
    animation_style?: string;
    music_volume?: number;
    preset_key?: string;
    graphic_template_id?: string;
    template_id?: string;
    layered_composition?: boolean;
    renderer_version?: string;
    force_rerender?: boolean;
    background_config?: BackgroundConfig;
    motion_config?: MotionConfig;
    ugc_spec?: {
      outfit_style?: string;
      room_setting?: string;
      product_name?: string;
      product_action?: string;
    };
  }
): Promise<{
  duplicate: boolean;
  reused_orphan_project?: boolean;
  project?: VideoProjectRecord;
  project_id?: string;
  job: AutomationJobRecord;
  music_only?: boolean;
  template_id?: string;
  graphic_template_id?: string;
  renderer_version?: string;
  dispatch_status: string;
  dispatch_note?: string;
  text_only_expected?: boolean;
  message?: string;
}> {
  return apiRequest(baseUrl, '/content/studio/render-reel/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function recoverPendingReels(
  baseUrl: string,
  workspaceId: string,
  opts?: { productId?: string; projectId?: string }
): Promise<{
  recovered_count: number;
  skipped_with_active_job: number;
  duplicate_orphans_marked: number;
  blocked_count: number;
  blocked: Array<{ project_id: string; product_id: string; product_title: string; reason: string }>;
  recovered_jobs: AutomationJobRecord[];
  projects: VideoProjectRecord[];
  dispatch_results: Record<string, string>;
}> {
  return apiRequest(baseUrl, '/content/studio/recover-pending-reels/', {
    method: 'POST',
    body: JSON.stringify({
      workspace: workspaceId,
      ...(opts?.productId ? { product: opts.productId } : {}),
      ...(opts?.projectId ? { project: opts.projectId } : {}),
    }),
  });
}

export function compileUgcPrompt(
  baseUrl: string,
  payload: {
    workspace: string;
    product: string;
    outfit_style?: string;
    room_setting?: string;
    product_name?: string;
    product_action?: string;
  }
): Promise<{
  prompt: string;
  variables: {
    outfit_style: string;
    room_setting: string;
    product_name: string;
    product_action: string;
  };
  reference_media: {
    has_authorized_reference: boolean;
    image_url: string | null;
    rights_status: string | null;
    rights_source: string;
    allow_modification: boolean;
  };
}> {
  return apiRequest(baseUrl, '/content/studio/ugc-prompt/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function retryAutomationJob(baseUrl: string, jobId: string): Promise<AutomationJobRecord> {
  return apiRequest<AutomationJobRecord>(
    baseUrl,
    `/automation/jobs/${encodeURIComponent(jobId)}/retry/`,
    { method: 'POST' }
  );
}

export function cancelAutomationJob(baseUrl: string, jobId: string): Promise<AutomationJobRecord> {
  return apiRequest<AutomationJobRecord>(
    baseUrl,
    `/automation/jobs/${encodeURIComponent(jobId)}/cancel/`,
    { method: 'POST' }
  );
}

export function reconcileAutomationJob(
  baseUrl: string,
  jobId: string,
  note = ''
): Promise<AutomationJobRecord> {
  return apiRequest<AutomationJobRecord>(
    baseUrl,
    `/automation/jobs/${encodeURIComponent(jobId)}/reconcile/`,
    {
      method: 'POST',
      body: JSON.stringify({ note }),
    }
  );
}

export interface DiscoveryScoringConfig {
  weights: {
    verified_status: number;
    specs_completeness: number;
    authorized_media: number;
    valid_affiliate_url: number;
    offer_freshness: number;
    rotation_priority: number;
  };
  min_eligibility_score: number;
  min_description_length: number;
  max_verification_age_hours: number;
  dedup_content_window_days: number;
  require_authorized_media: boolean;
  exclude_amazon_without_api: boolean;
}

export interface DiscoveryEligibility {
  score: number;
  tier: 'recommended' | 'eligible' | 'blocked';
  eligible: boolean;
  has_authorized_media: boolean;
  has_restricted_media_only: boolean;
  url_valid: boolean;
  is_expired: boolean;
  is_available: boolean;
  verified_fresh: boolean;
  specs_complete: boolean;
  blockers: string[];
  missing_checklist: string[];
  breakdown: Record<string, number>;
}

export interface DiscoveryScoredProduct {
  id: string;
  title: string;
  merchant: string;
  category: string;
  status: string;
  availability: string;
  network_name: string;
  public_price_display: string;
  affiliate_url: string;
  short_code: string | null;
  click_count_local: number;
  image_url: string | null;
  eligibility: DiscoveryEligibility;
}

export interface DiscoverySourceStatus {
  id: string;
  name: string;
  status: string;
  detail: string;
  item_count: number;
  supports_auto_sync: boolean;
  optional_paid?: boolean;
}

export interface DiscoveryDuplicateGroup {
  reason: string;
  count: number;
  products: Array<{
    id: string;
    title: string;
    merchant: string;
    status: string;
    source_url: string;
  }>;
}

export interface DiscoveryImportHistoryItem {
  id: string;
  action: string;
  summary: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface DailySelectionPlan {
  image_quota: number;
  reel_quota: number;
  selected_images: Array<Record<string, unknown> & { id: string; title: string; category: string; eligibility: DiscoveryEligibility }>;
  selected_reels: Array<Record<string, unknown> & { id: string; title: string; category: string; music_only?: boolean; eligibility: DiscoveryEligibility }>;
  skipped: Array<{ product_id: string; title: string; reason: string; score: number }>;
  eligible_count: number;
  total_catalog_count: number;
  categories_covered: string[];
  safeguards: {
    dry_run: boolean;
    allow_live_publishing: boolean;
    amazon_scraping_blocked: boolean;
    music_only_default: boolean;
  };
  next_discovery_at_ist: string;
}

export interface DiscoveryOverviewResponse {
  workspace_id: string;
  sources: DiscoverySourceStatus[];
  unavailable_sources?: Array<{
    id: string;
    name: string;
    status: string;
    reason: string;
  }>;
  scoring_config: DiscoveryScoringConfig;
  scored_products: DiscoveryScoredProduct[];
  recommended_products: DiscoveryScoredProduct[];
  duplicate_groups: DiscoveryDuplicateGroup[];
  duplicate_count: number;
  import_history: DiscoveryImportHistoryItem[];
  daily_plan: DailySelectionPlan;
  next_discovery_at_ist: string;
  safeguards: {
    amazon_scraping_blocked: boolean;
    no_fabricated_data: boolean;
    no_fabricated_trending_products?: boolean;
    no_auto_live_publish: boolean;
    strict_free_mode?: boolean;
    monthly_paid_api_budget_inr?: number;
    paid_integrations_disabled_by_default?: boolean;
  };
}

export function fetchDiscoveryOverview(
  baseUrl: string,
  workspaceId: string,
  category?: string
): Promise<DiscoveryOverviewResponse> {
  const params = new URLSearchParams({ workspace: workspaceId });
  if (category && category !== 'all') params.set('category', category);
  return apiRequest<DiscoveryOverviewResponse>(
    baseUrl,
    `/commerce/discovery/overview/?${params.toString()}`,
    { method: 'GET' }
  );
}

export function saveDiscoveryScoringConfig(
  baseUrl: string,
  workspaceId: string,
  config: Partial<DiscoveryScoringConfig>
): Promise<DiscoveryScoringConfig> {
  return apiRequest<DiscoveryScoringConfig>(baseUrl, '/commerce/discovery/scoring/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, ...config }),
  });
}

export function runWorkspaceDiscovery(
  baseUrl: string,
  workspaceId: string
): Promise<{
  exclusions: { expired_excluded: number; unavailable_excluded: number };
  duplicate_groups: DiscoveryDuplicateGroup[];
  daily_plan: DailySelectionPlan;
  next_discovery_at_ist: string;
}> {
  return apiRequest(baseUrl, '/commerce/discovery/run/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function generateAffiliateLink(
  baseUrl: string,
  payload: {
    workspace: string;
    product: string;
    partner_tag?: string;
    destination_url?: string;
  }
): Promise<{
  link: {
    id: string;
    short_code: string;
    destination_url: string;
    preserves_tracking_params: boolean;
    click_count_local: number;
  };
  validation: {
    valid: boolean;
    url: string;
    tracking_param: string;
    applied_tag: boolean;
    preserved_params: string[];
  };
  trackable_path: string;
}> {
  return apiRequest(baseUrl, '/commerce/links/generate/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function recordAffiliateClick(
  baseUrl: string,
  shortCode: string,
  sourceChannel = 'storefront'
): Promise<{ ok: boolean; click_count_local: number; destination_url: string }> {
  return apiRequest(baseUrl, `/commerce/links/${encodeURIComponent(shortCode)}/click/`, {
    method: 'POST',
    body: JSON.stringify({ source_channel: sourceChannel }),
  });
}

export function getDefaultIstDateAndTime(hoursAhead = 2): { date: string; time: string } {
  const target = new Date(Date.now() + hoursAhead * 3600 * 1000);
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(target);
  const get = (t: string) => parts.find((p) => p.type === t)?.value || '00';
  const hh = get('hour') === '24' ? '00' : get('hour');
  return {
    date: `${get('year')}-${get('month')}-${get('day')}`,
    time: `${hh}:${get('minute')}`,
  };
}

export function buildIstIsoString(dateStr: string, timeStr: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dateStr) || !/^\d{2}:\d{2}$/.test(timeStr)) {
    return null;
  }
  const iso = `${dateStr}T${timeStr}:00+05:30`;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return null;
  return iso;
}

export function scheduleApprovedContent(
  baseUrl: string,
  payload: {
    workspace: string;
    product: string;
    draft?: string | null;
    media_asset?: string | null;
    content_kind: 'image' | 'reel';
    channel: string;
    scheduled_for: string;
    is_dry_run?: boolean;
    confirm_live_publish?: boolean;
  }
): Promise<{
  duplicate: boolean;
  scheduled_post: ScheduledPostRecord;
  automation_job?: AutomationJobRecord;
  is_dry_run: boolean;
  publishing_safeguards?: PublishingSafeguards;
}> {
  return apiRequest(baseUrl, '/content/studio/schedule-post/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/**
 * Build a safe Cloudinary attachment download URL strictly for https://res.cloudinary.com assets.
 */
export function buildCloudinaryDownloadUrl(url: string, filename?: string): string | null {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' || parsed.hostname !== 'res.cloudinary.com') {
      return null;
    }
    const marker = '/upload/';
    const idx = parsed.pathname.indexOf(marker);
    if (idx === -1) return parsed.toString();
    const safeName = (filename || 'affiliatepilot_media')
      .replace(/[^A-Za-z0-9_-]/g, '_')
      .slice(0, 64);
    const flag = `fl_attachment:${safeName}/`;
    const before = parsed.pathname.slice(0, idx + marker.length);
    const after = parsed.pathname.slice(idx + marker.length);
    if (after.startsWith('fl_attachment')) return parsed.toString();
    parsed.pathname = `${before}${flag}${after}`;
    return parsed.toString();
  } catch {
    return null;
  }
}

interface RawPublishingSlot {
  id: string;
  workspace: string;
  time_ist: string;
  label: string;
  content_kind: 'image' | 'reel' | 'report';
  language: 'en' | 'ta';
  is_active: boolean;
  prep_lead_minutes: number;
}

function mapApiSlot(raw: RawPublishingSlot): PublishingSlot {
  return {
    id: raw.id,
    timeIst: String(raw.time_ist || '').slice(0, 5),
    label: raw.label || '',
    contentKind: raw.content_kind || 'image',
    language: raw.language === 'ta' ? 'ta' : 'en',
    active: Boolean(raw.is_active),
    prepLeadMinutes: Number(raw.prep_lead_minutes || 35),
  };
}

export async function fetchPublishingSlots(
  baseUrl: string,
  workspaceId: string
): Promise<PublishingSlot[]> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  const payload = await apiRequest<RawPublishingSlot[] | PaginatedResponse<RawPublishingSlot>>(
    baseUrl,
    `/automation/slots/?${qs}`,
    { method: 'GET' }
  );
  return unwrapList(payload).map(mapApiSlot);
}

export async function createPublishingSlot(
  baseUrl: string,
  payload: {
    workspace: string;
    time_ist: string;
    label: string;
    content_kind: 'image' | 'reel' | 'report';
    language: 'en' | 'ta';
    is_active: boolean;
    prep_lead_minutes: number;
  }
): Promise<PublishingSlot> {
  const raw = await apiRequest<RawPublishingSlot>(baseUrl, '/automation/slots/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return mapApiSlot(raw);
}

export async function updatePublishingSlot(
  baseUrl: string,
  slotId: string,
  payload: Partial<{
    time_ist: string;
    label: string;
    content_kind: 'image' | 'reel' | 'report';
    language: 'en' | 'ta';
    is_active: boolean;
    prep_lead_minutes: number;
  }>
): Promise<PublishingSlot> {
  const raw = await apiRequest<RawPublishingSlot>(
    baseUrl,
    `/automation/slots/${encodeURIComponent(slotId)}/`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }
  );
  return mapApiSlot(raw);
}

export async function deletePublishingSlot(baseUrl: string, slotId: string): Promise<void> {
  await apiRequest<void>(baseUrl, `/automation/slots/${encodeURIComponent(slotId)}/`, {
    method: 'DELETE',
  });
}

export async function seedDefaultPublishingSlots(
  baseUrl: string,
  workspaceId: string,
  syncDefaults = true
): Promise<PublishingSlot[]> {
  const raw = await apiRequest<RawPublishingSlot[]>(baseUrl, '/automation/slots/seed-default/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, sync_defaults: syncDefaults }),
  });
  return raw.map(mapApiSlot);
}

export function fetchDailyCampaign(
  baseUrl: string,
  workspaceId: string
): Promise<DailyCampaignStatusResponse> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  return apiRequest<DailyCampaignStatusResponse>(baseUrl, `/automation/campaign/?${qs}`, {
    method: 'GET',
  });
}

export function runDailyPreparation(
  baseUrl: string,
  workspaceId: string,
  targetDateIst: 'today' | 'tomorrow' | string = 'tomorrow'
): Promise<{
  preparation: Record<string, unknown>;
  campaign: DailyCampaignStatusResponse;
}> {
  return apiRequest(baseUrl, '/automation/campaign/prepare/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, target_date_ist: targetDateIst }),
  });
}

export function sendDailyCampaignReport(
  baseUrl: string,
  workspaceId: string,
  force = true
): Promise<{
  report: Record<string, unknown>;
  campaign: DailyCampaignStatusResponse;
}> {
  return apiRequest(baseUrl, '/automation/campaign/daily-report/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, force }),
  });
}

export function fetchFreeTierStatus(
  baseUrl: string,
  workspaceId: string,
  probe = false
): Promise<FreeTierQuotaStatus> {
  const params = new URLSearchParams({ workspace: workspaceId });
  if (probe) params.set('probe', '1');
  return apiRequest<FreeTierQuotaStatus>(baseUrl, `/automation/free-tier/?${params.toString()}`, {
    method: 'GET',
  });
}

export function updateFreeTierConfig(
  baseUrl: string,
  payload: {
    workspace: string;
    auto_pause_before_quota?: boolean;
    pause_at_pct?: number;
  }
): Promise<FreeTierQuotaStatus> {
  return apiRequest<FreeTierQuotaStatus>(baseUrl, '/automation/free-tier/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

// ---------------------------------------------------------------------------
// Intelligent Trending Product Discovery V2 Client API
// ---------------------------------------------------------------------------
export interface DiscoveryV2Category {
  slug: string;
  label: string;
  db_category: string;
  enabled: boolean;
}

export interface DiscoveryV2EvidenceFactor {
  weight: number;
  status: 'available' | 'unavailable';
  score: number | null;
  weighted_points: number | null;
  source: string;
  detail: string;
}

export interface DiscoveryV2Opportunity {
  opportunity_score: number | null;
  verified_weighted_points: number;
  available_weight: number;
  unavailable_weight: number;
  confidence: 'high' | 'moderate' | 'limited';
  penalties: string[];
  evidence: {
    demand_signals: DiscoveryV2EvidenceFactor;
    trend_growth: DiscoveryV2EvidenceFactor;
    audience_relevance: DiscoveryV2EvidenceFactor;
    content_potential: DiscoveryV2EvidenceFactor;
    authorized_media: DiscoveryV2EvidenceFactor;
    data_completeness: DiscoveryV2EvidenceFactor;
  };
  recommendation_reason: string;
  category_v2: string;
  category_v2_label: string;
  has_unavailable_signals: boolean;
}

export interface DiscoveryV2MediaCheck {
  status: 'verified' | 'quality_warning' | 'media_required';
  ready_for_content: boolean;
  ready_for_reel: boolean;
  media_id: string | null;
  image_url: string | null;
  reason: string;
  rights_status: string | null;
  rights_source?: string;
  allow_modification: boolean;
  width: number | null;
  height: number | null;
  identity_verified: boolean;
  quality_ok: boolean;
  warnings: string[];
}

export type DiscoveryV2Bucket =
  | 'affiliate_link_required'
  | 'media_required'
  | 'ready_for_content'
  | 'rejected';

export interface DiscoveryV2ProductCard {
  id: string;
  short_id: string;
  title: string;
  merchant: string;
  category: string;
  category_v2: string;
  category_v2_label: string;
  description: string;
  status: string;
  availability: string;
  bucket: DiscoveryV2Bucket;
  network_name: string;
  public_price_display: string;
  source_url: string;
  affiliate_url: string;
  affiliate_link_pending: boolean;
  affiliate_link_requested_at: string | null;
  short_code: string | null;
  click_count_local: number;
  asin: string | null;
  image_url: string | null;
  media_check: DiscoveryV2MediaCheck;
  opportunity: DiscoveryV2Opportunity;
  trend_evidence?: {
    query: string;
    category_v2?: string;
    published_at?: string;
    approx_traffic_label?: string | null;
    source_url?: string;
    source_name?: string;
    evidence_type: 'trending_search_interest';
    sales_verified: false;
  } | null;
  is_duplicate: boolean;
  recently_promoted: boolean;
  rejected_reason: string | null;
  verified_at: string | null;
  updated_at: string | null;
}

export interface DiscoveryV2Source {
  id: string;
  name: string;
  status: string;
  available: boolean;
  item_count: number;
  detail: string;
  scraping_allowed: boolean;
}

export interface DiscoveryV2Config {
  enabled_categories: string[];
  research_slots_ist: string[];
  telegram_link_requests_enabled: boolean;
  auto_media_check_enabled: boolean;
  dedup_content_window_days: number;
  min_opportunity_score: number;
  daily_image_quota: number;
  daily_reel_quota: number;
  weights: Record<string, number>;
}

export interface GoogleTrendsFeedHealth {
  source_id: string;
  source_name: string;
  source_url: string;
  status: 'healthy' | 'stale' | 'error' | 'not_synced';
  sync_outcome?: 'ok_with_matches' | 'no_product_trends' | 'error' | 'not_synced';
  healthy: boolean;
  empty_product_matches?: boolean;
  cache_fresh: boolean;
  cache_ttl_minutes: number;
  last_fetched_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
  raw_items_count: number;
  filtered_out_count?: number;
  product_trends_count: number;
  matched_catalog_count: number;
  unmatched_trends_count?: number;
  new_opportunities_count: number;
  metric_note: string;
}

export interface GoogleTrendsOpportunity {
  opportunity_id: string;
  query: string;
  category_v2: string | null;
  category_v2_label: string | null;
  matched_keywords: string[];
  published_at: string;
  detected_at: string;
  approx_traffic_label: string | null;
  source_name: string;
  source_url: string;
  amazon_search_url: string;
  evidence_type: 'trending_search_interest';
  sales_verified: false;
  status: 'research_opportunity';
  asin: null;
  affiliate_link_required: boolean;
  identity_verified: boolean;
  media_verified: boolean;
  content_generation_blocked: boolean;
  intent_confidence?: 'high' | 'moderate' | 'low';
  intent_score?: number;
  routing?: 'accepted' | 'manual_review' | 'rejected';
  needs_manual_review?: boolean;
  telegram_eligible?: boolean;
  intent_reason?: string;
  rss_context?: string;
}

export interface DiscoveryV2OverviewResponse {
  workspace_id: string;
  version: string;
  config: DiscoveryV2Config;
  categories: DiscoveryV2Category[];
  scheduler: {
    timezone: string;
    available_slots_ist: string[];
    enabled_slots_ist: string[];
    next_research_at_ist: string | null;
    last_successful_research_at: string | null;
    automation_enabled: boolean;
    global_pause: boolean;
  };
  telegram: TelegramIntegrationStatus;
  sources: DiscoveryV2Source[];
  google_trends_health?: GoogleTrendsFeedHealth;
  trend_opportunities?: GoogleTrendsOpportunity[];
  bucket_counts: {
    all: number;
    affiliate_link_required: number;
    media_required: number;
    ready_for_content: number;
    rejected: number;
  };
  products: DiscoveryV2ProductCard[];
  duplicate_count: number;
  duplicate_groups: DiscoveryDuplicateGroup[];
  daily_plan_summary: {
    image_quota: number;
    reel_quota: number;
    ready_products_count: number;
    awaiting_affiliate_link: number;
    media_required: number;
    requires_human_approval: boolean;
    music_only_reels: boolean;
  };
  research_history: DiscoveryImportHistoryItem[];
  safeguards: Record<string, boolean>;
}

export function fetchDiscoveryV2Overview(
  baseUrl: string,
  workspaceId: string,
  category?: string,
  status?: string
): Promise<DiscoveryV2OverviewResponse> {
  const params = new URLSearchParams({ workspace: workspaceId });
  if (category && category !== 'all') params.set('category', category);
  if (status && status !== 'all') params.set('status', status);
  return apiRequest<DiscoveryV2OverviewResponse>(
    baseUrl,
    `/commerce/discovery/v2/overview/?${params.toString()}`,
    { method: 'GET' }
  );
}

export function updateDiscoveryV2Config(
  baseUrl: string,
  workspaceId: string,
  updates: Partial<DiscoveryV2Config>
): Promise<DiscoveryV2Config> {
  return apiRequest<DiscoveryV2Config>(baseUrl, '/commerce/discovery/v2/config/', {
    method: 'PATCH',
    body: JSON.stringify({ workspace: workspaceId, ...updates }),
  });
}

export function runDiscoveryV2ResearchNow(
  baseUrl: string,
  workspaceId: string
): Promise<{
  run: {
    skipped: boolean;
    analyzed_count?: number;
    ready_count?: number;
    affiliate_required_count?: number;
    media_required_flagged?: number;
    link_requests_sent?: number;
    exclusions?: { expired_excluded: number; unavailable_excluded: number };
    reason?: string;
  };
  overview: DiscoveryV2OverviewResponse;
}> {
  return apiRequest(baseUrl, '/commerce/discovery/v2/research-now/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function submitDiscoveryV2UrlCandidate(
  baseUrl: string,
  payload: {
    workspace: string;
    source_url: string;
    title: string;
    merchant?: string;
    description?: string;
    current_price?: string | number;
  }
): Promise<{ ok: boolean; product_id: string; category_v2: string }> {
  return apiRequest(baseUrl, '/commerce/discovery/v2/url-candidate/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function submitDiscoveryV2AffiliateLink(
  baseUrl: string,
  workspaceId: string,
  productId: string,
  affiliateUrl: string
): Promise<{
  ok: boolean;
  product_id: string;
  affiliate_url: string;
  short_code: string | null;
  validation: { valid: boolean; warnings?: string[]; is_shortlink?: boolean };
}> {
  return apiRequest(
    baseUrl,
    `/commerce/discovery/v2/products/${encodeURIComponent(productId)}/submit-affiliate-link/`,
    {
      method: 'POST',
      body: JSON.stringify({ workspace: workspaceId, affiliate_url: affiliateUrl }),
    }
  );
}

export function requestDiscoveryV2AffiliateLink(
  baseUrl: string,
  workspaceId: string,
  productId: string,
  force = true
): Promise<{ ok: boolean; skipped?: boolean; delivered_telegram?: boolean; message?: string; reason?: string }> {
  return apiRequest(
    baseUrl,
    `/commerce/discovery/v2/products/${encodeURIComponent(productId)}/request-affiliate-link/`,
    {
      method: 'POST',
      body: JSON.stringify({ workspace: workspaceId, force }),
    }
  );
}

export function syncDiscoveryV2GoogleTrends(
  baseUrl: string,
  workspaceId: string,
  force = false
): Promise<{
  ok: boolean;
  cached?: boolean;
  error?: string;
  health: GoogleTrendsFeedHealth;
  raw_items_count?: number;
  filtered_out_count?: number;
  product_trends_count?: number;
  matched_catalog_count?: number;
  unmatched_trends_count?: number;
  matched_trends?: Array<{ query: string; matched_product_ids: string[] }>;
  new_opportunities?: GoogleTrendsOpportunity[];
  sources?: DiscoveryV2Source[];
  trend_opportunities?: GoogleTrendsOpportunity[];
  telegram_sent?: number;
}> {
  return apiRequest(baseUrl, '/commerce/discovery/v2/google-trends/sync/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, force }),
  });
}

export function rejectDiscoveryV2Product(
  baseUrl: string,
  workspaceId: string,
  productId: string,
  reason: string,
  restore = false
): Promise<{ ok: boolean; product_id: string; rejected: boolean; reason?: string }> {
  return apiRequest(
    baseUrl,
    `/commerce/discovery/v2/products/${encodeURIComponent(productId)}/reject/`,
    {
      method: 'POST',
      body: JSON.stringify({ workspace: workspaceId, reason, restore }),
    }
  );
}

// ---------------------------------------------------------------------------
// Intelligent Product Research V3 Client API
// ---------------------------------------------------------------------------
export interface ResearchV3SeasonalEvent {
  slug: string;
  name: string;
  enabled: boolean;
  start_month: number;
  start_day: number;
  end_month: number;
  end_day: number;
  lead_days: number;
  categories: string[];
  keywords: string[];
  phase: 'active' | 'advance_prep' | 'upcoming' | 'inactive' | 'disabled';
  is_actionable: boolean;
  days_until_start: number;
  window_start: string;
  window_end: string;
}

export interface ResearchV3OpportunityItem {
  opportunity_id: string;
  query: string;
  category_v2: string | null;
  category_v2_label: string | null;
  evidence_type: 'trending_search_interest' | 'seasonal_heuristic' | 'heuristic_suggestion';
  evidence_label: string;
  is_verified_trend: boolean;
  sales_verified: false;
  recommendation_reason: string;
  amazon_search_url: string;
  source_url?: string;
  approx_traffic_label?: string | null;
  event_name?: string;
  event_phase?: string;
  days_until_start?: number;
  category_performance_status?: string;
  asin: null;
  affiliate_link_required: boolean;
  content_generation_blocked: boolean;
  intent_confidence?: 'high' | 'moderate' | 'low';
  intent_score?: number;
  routing?: 'accepted' | 'manual_review' | 'rejected';
  needs_manual_review?: boolean;
  intent_reason?: string;
  rss_context?: string;
}

export interface ResearchV3TopProduct extends DiscoveryV2ProductCard {
  ig_posts: number;
  ig_impressions: number | null;
  ig_reach: number | null;
  recent_promotion_count: number;
  repetitive_promotion_warning: boolean;
  performance_measured: boolean;
  performance_rank_score: number;
}

export interface ResearchV3CategoryPerformance {
  category_v2: string;
  category_v2_label: string;
  product_count: number;
  tracked_clicks: number;
  reported_conversions: number;
  ig_live_posts: number;
  ig_impressions: number;
  ig_reach: number;
  has_ig_metrics: boolean;
  has_click_data: boolean;
  performance_status: 'measured' | 'insufficient_data';
  priority_boost: number;
}

export interface ResearchV3TelegramQuota {
  daily_cap: number;
  sent_today: number;
  remaining_today: number;
  date_ist: string;
}

export interface ResearchV3OverviewResponse {
  version: string;
  workspace_id: string;
  google_trends_health: GoogleTrendsFeedHealth;
  live_trends: ResearchV3OpportunityItem[];
  manual_review_trends?: ResearchV3OpportunityItem[];
  seasonal_calendar: ResearchV3SeasonalEvent[];
  seasonal_opportunities: ResearchV3OpportunityItem[];
  recommended_keywords: ResearchV3OpportunityItem[];
  top_performing_products: ResearchV3TopProduct[];
  affiliate_links_required: DiscoveryV2ProductCard[];
  category_performance: ResearchV3CategoryPerformance[];
  telegram_daily_quota: ResearchV3TelegramQuota;
  safeguards: Record<string, boolean | number>;
}

export function fetchResearchV3Overview(
  baseUrl: string,
  workspaceId: string,
  category?: string
): Promise<ResearchV3OverviewResponse> {
  const params = new URLSearchParams({ workspace: workspaceId });
  if (category && category !== 'all') params.set('category', category);
  return apiRequest<ResearchV3OverviewResponse>(
    baseUrl,
    `/commerce/discovery/v3/overview/?${params.toString()}`,
    { method: 'GET' }
  );
}

export function updateResearchV3Calendar(
  baseUrl: string,
  workspaceId: string,
  events: Array<Partial<ResearchV3SeasonalEvent> & { slug: string }>
): Promise<{ events: ResearchV3SeasonalEvent[] }> {
  return apiRequest(baseUrl, '/commerce/discovery/v3/calendar/', {
    method: 'PATCH',
    body: JSON.stringify({ workspace: workspaceId, events }),
  });
}

export function reclassifyDiscoveryV2GoogleTrends(
  baseUrl: string,
  workspaceId: string
): Promise<{
  ok: boolean;
  scanned: number;
  accepted: number;
  manual_review: number;
  rejected: number;
  updated: number;
  verified_products_touched: boolean;
}> {
  return apiRequest(baseUrl, '/commerce/discovery/v2/google-trends/reclassify/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function sendResearchV3TelegramBatch(
  baseUrl: string,
  workspaceId: string,
  maxToSend = 10
): Promise<{
  ok: boolean;
  sent: number;
  delivered_telegram: number;
  skipped_cap: boolean;
  quota: ResearchV3TelegramQuota;
  reason?: string;
}> {
  return apiRequest(baseUrl, '/commerce/discovery/v3/telegram-send/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, max_to_send: maxToSend }),
  });
}

// ---------------------------------------------------------------------------
// Smart Affiliate Link Intake V4 Client API
// ---------------------------------------------------------------------------
export type OnboardingStageKeyV4 =
  | 'discovered'
  | 'affiliate_link_required'
  | 'verification_required'
  | 'media_required'
  | 'product_approval_required'
  | 'ready_for_content'
  | 'rendering'
  | 'awaiting_content_approval'
  | 'scheduled'
  | 'published';

export interface IntakeV4StageInfo {
  key: OnboardingStageKeyV4;
  label: string;
  index: number;
  count: number;
}

export interface IntakeV4PipelineItem {
  id: string;
  short_id: string;
  title: string;
  merchant: string;
  category: string;
  status: string;
  asin: string | null;
  source_url: string;
  affiliate_url: string;
  resolved_url: string;
  tracking_params_present: string[];
  image_url: string | null;
  rights_status: string | null;
  rights_source: string | null;
  allow_modification: boolean;
  exact_media_confirmed: boolean;
  brand: string;
  model: string;
  stage: OnboardingStageKeyV4;
  stage_label: string;
  stage_index: number;
  missing_requirements: string[];
  next_action: string;
  can_approve_product: boolean;
  can_prepare_content: boolean;
  can_upload_media: boolean;
  can_reject: boolean;
  updated_at: string | null;
}

export interface IntakeV4PipelineResponse {
  workspace_id: string;
  version: string;
  stages: IntakeV4StageInfo[];
  stage_counts: Record<OnboardingStageKeyV4, number>;
  total_items: number;
  items: IntakeV4PipelineItem[];
  quotas: {
    images: { used: number; limit: number; available: boolean };
    reels: { used: number; limit: number; available: boolean };
  };
  cloudinary_configured: boolean;
  safeguards: Record<string, boolean>;
}

export function fetchIntakeV4Pipeline(
  baseUrl: string,
  workspaceId: string,
  stage?: string
): Promise<IntakeV4PipelineResponse> {
  const params = new URLSearchParams({ workspace: workspaceId });
  if (stage && stage !== 'all') params.set('stage', stage);
  return apiRequest<IntakeV4PipelineResponse>(
    baseUrl,
    `/commerce/intake/v4/pipeline/?${params.toString()}`,
    { method: 'GET' }
  );
}

export function submitIntakeV4Link(
  baseUrl: string,
  payload: {
    workspace: string;
    affiliate_url: string;
    title?: string;
    brand?: string;
    model?: string;
    specifications?: string;
    source_url?: string;
    product_id?: string;
  }
): Promise<{
  ok: boolean;
  error?: string;
  product_id?: string;
  short_id?: string;
  title?: string;
  created_draft?: boolean;
  duplicate_detected?: boolean;
  is_shortlink?: boolean;
  resolution_status?: string;
  resolved_url?: string;
  asin?: string | null;
  tracking_params_present?: string[];
  verification?: { verified: boolean; missing_fields: string[]; next_action: string };
}> {
  return apiRequest(baseUrl, '/commerce/intake/v4/link/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function submitIntakeV4Media(
  baseUrl: string,
  productId: string,
  payload: {
    workspace: string;
    image_url?: string;
    rights_status: string;
    rights_source: string;
    allow_modification: boolean;
    exact_product_confirmed: boolean;
    request_cutout?: boolean;
    file?: File | null;
  }
): Promise<{
  ok: boolean;
  error?: string;
  media_id?: string;
  image_url?: string;
  cutout_enabled?: boolean;
}> {
  if (payload.file) {
    const fd = new FormData();
    fd.append('workspace', payload.workspace);
    fd.append('file', payload.file);
    fd.append('rights_status', payload.rights_status);
    fd.append('rights_source', payload.rights_source);
    fd.append('allow_modification', String(payload.allow_modification));
    fd.append('exact_product_confirmed', String(payload.exact_product_confirmed));
    if (payload.request_cutout) fd.append('request_cutout', 'true');
    if (payload.image_url) fd.append('image_url', payload.image_url);
    return apiRequest(baseUrl, `/commerce/intake/v4/products/${encodeURIComponent(productId)}/media/`, {
      method: 'POST',
      body: fd,
    });
  }
  return apiRequest(baseUrl, `/commerce/intake/v4/products/${encodeURIComponent(productId)}/media/`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function approveIntakeV4Product(
  baseUrl: string,
  workspaceId: string,
  productId: string,
  confirm: boolean,
  note = ''
): Promise<{ ok: boolean; error?: string; status?: string; missing_fields?: string[] }> {
  return apiRequest(
    baseUrl,
    `/commerce/intake/v4/products/${encodeURIComponent(productId)}/approve/`,
    {
      method: 'POST',
      body: JSON.stringify({ workspace: workspaceId, confirm, note }),
    }
  );
}

export function rejectIntakeV4Product(
  baseUrl: string,
  workspaceId: string,
  productId: string,
  reason: string
): Promise<{ ok: boolean; error?: string; reason?: string }> {
  return apiRequest(
    baseUrl,
    `/commerce/intake/v4/products/${encodeURIComponent(productId)}/reject/`,
    {
      method: 'POST',
      body: JSON.stringify({ workspace: workspaceId, reason }),
    }
  );
}

export function prepareIntakeV4Content(
  baseUrl: string,
  workspaceId: string,
  productId: string
): Promise<{
  ok: boolean;
  error?: string;
  draft_ids?: string[];
  job_ids?: string[];
  approval_status?: string;
  tracked_url?: string;
  music_only?: boolean;
  allow_cutout?: boolean;
}> {
  return apiRequest(
    baseUrl,
    `/commerce/intake/v4/products/${encodeURIComponent(productId)}/prepare-content/`,
    {
      method: 'POST',
      body: JSON.stringify({ workspace: workspaceId }),
    }
  );
}
export type AutopilotV6Mode = 'manual' | 'auto_dry_run' | 'autopilot_live';

export interface AutopilotV6Config {
  enabled: boolean;
  execution_mode: AutopilotV6Mode;
  auto_onboard_from_telegram: boolean;
  auto_fetch_catalog_info: boolean;
  auto_fetch_authorized_media: boolean;
  auto_validate_products: boolean;
  auto_generate_media_and_copy: boolean;
  auto_quality_gate: boolean;
  auto_schedule_incremental: boolean;
  auto_add_to_storefront: boolean;
  live_authorized: {
    authorized: boolean;
    authorized_by: string | null;
    authorized_by_id: string | null;
    authorized_at: string | null;
    confirmation_phrase: string;
  };
}

export type AutopilotV6SchedulingOutcomeKey =
  | 'automatically_scheduled'
  | 'daily_quota_reached'
  | 'product_already_scheduled_for_day'
  | 'deferred_to_next_eligible_date'
  | 'quality_validation_blocked'
  | 'recovery_failed';

export interface AutopilotV6CreativeDiagnostic {
  asset_id: string;
  product_id: string | null;
  product_title: string;
  content_kind: 'image' | 'reel' | string;
  storage_url?: string;
  width?: number | null;
  height?: number | null;
  duration_seconds?: number | null;
  created_at?: string | null;
  outcome: AutopilotV6SchedulingOutcomeKey;
  outcome_label: string;
  reason: string;
  quality_gate_passed?: boolean;
  quality_errors?: string[];
  blocking_dates?: string[];
  next_eligible_date_ist?: string | null;
  candidate_next_date_ist?: string | null;
  candidate_next_time_ist?: string | null;
  scheduled_post_id?: string | null;
  date_ist?: string | null;
  time_ist?: string | null;
}

export interface AutopilotV6RecoverySummary {
  workspace_id?: string;
  worker_id?: string;
  ran_at?: string;
  summary?: string;
  skipped?: boolean;
  evaluated_count: number;
  attached_posts: number;
  validated_count: number;
  scheduled_count: number;
  deferred_count: number;
  blocked_count: number;
  failed_count: number;
  reason_counts: Record<AutopilotV6SchedulingOutcomeKey, number>;
  outcome_labels?: Record<AutopilotV6SchedulingOutcomeKey, string>;
  creatives: AutopilotV6CreativeDiagnostic[];
}

export interface AutopilotV6SchedulingDiagnostics {
  search_window_days_ist: number;
  unscheduled_creatives_count: number;
  unscheduled_creatives: AutopilotV6CreativeDiagnostic[];
  reason_counts: Record<AutopilotV6SchedulingOutcomeKey, number>;
  outcome_labels: Record<AutopilotV6SchedulingOutcomeKey, string>;
  last_recovery: AutopilotV6RecoverySummary | null;
}

export interface AutopilotV6StatusResponse {
  workspace_id: string;
  version: string;
  now_ist: string;
  config: AutopilotV6Config;
  execution_mode: AutopilotV6Mode;
  live_publishing_permitted: boolean;
  live_blockers: string[];
  safeguards?: Record<string, unknown>;
  scheduler: {
    research_slots_ist: string[];
    next_research_ist: string | null;
    due_slot_now_ist: string | null;
    heartbeat: {
      healthy: boolean;
      last_tick_at: string | null;
      last_tick_ist?: string | null;
      age_seconds?: number | null;
      worker_id: string | null;
      tick_count?: number;
      summary?: Record<string, unknown>;
    };
  };
  metrics: {
    affiliate_links_required: number;
    products_auto_validated_total: number;
    products_auto_validated_today: number;
    images_generating: number;
    reels_generating: number;
    scheduled_posts_pending: number;
    published_posts_today_live: number;
    dry_run_simulations_today: number;
    auto_skipped_count: number;
    active_errors_count: number;
    unscheduled_creatives_count?: number;
  };
  scheduling_diagnostics?: AutopilotV6SchedulingDiagnostics;
  auto_skipped_products: Array<{
    product_id: string;
    product_title: string;
    reason: string;
    skipped_at: string;
  }>;
  recent_errors: Array<{
    job_id: string;
    job_type: string;
    error_class: string;
    reason: string;
    updated_at: string;
  }>;
  free_tier_quotas_remaining: {
    github_actions_minutes_remaining: number;
    cloudinary_uploads_remaining: number;
    gemini_requests_remaining_today: number;
    generation_paused: boolean;
    pause_reasons: string[];
  };
}

export function fetchAutopilotV6Status(
  baseUrl: string,
  workspaceId: string
): Promise<AutopilotV6StatusResponse> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  return apiRequest<AutopilotV6StatusResponse>(baseUrl, `/automation/autopilot-v6/?${qs}`, {
    method: 'GET',
  });
}

export function configureAutopilotV6(
  baseUrl: string,
  workspaceId: string,
  patch: Partial<Omit<AutopilotV6Config, 'live_authorized'>>
): Promise<AutopilotV6StatusResponse> {
  return apiRequest<AutopilotV6StatusResponse>(baseUrl, '/automation/autopilot-v6/configure/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, ...patch }),
  });
}

export function authorizeAutopilotV6Live(
  baseUrl: string,
  workspaceId: string,
  confirmationPhrase: string
): Promise<AutopilotV6StatusResponse> {
  return apiRequest<AutopilotV6StatusResponse>(baseUrl, '/automation/autopilot-v6/authorize-live/', {
    method: 'POST',
    body: JSON.stringify({
      workspace: workspaceId,
      confirm: true,
      confirmation_phrase: confirmationPhrase,
    }),
  });
}

export function runAutopilotV6Cycle(
  baseUrl: string,
  workspaceId: string
): Promise<{
  recovery?: AutopilotV6RecoverySummary;
  today: Record<string, unknown>;
  tomorrow: Record<string, unknown>;
  status: AutopilotV6StatusResponse;
}> {
  return apiRequest(baseUrl, '/automation/autopilot-v6/run-cycle/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export interface AffiliateAccountApiRecord {
  id: string;
  workspace: string;
  network: string;
  network_name?: string;
  network_slug?: string;
  account_label: string;
  partner_tag: string;
  status: string;
  last_verified_at?: string | null;
  last_synced_at?: string | null;
  last_error?: string;
  rate_limit_remaining?: number | null;
  pricing_tier?: string;
  free_operation_available?: boolean;
  product_feed_available?: boolean;
  product_images_available?: boolean;
}

export interface AffiliateNetworkApiRecord {
  id: string;
  slug: string;
  name: string;
  region: string;
  supports_api: boolean;
  supports_csv_import: boolean;
  supports_reporting_api: boolean;
  rate_limit_per_minute: number;
  documentation_url?: string;
  disclosure_note: string;
  pricing_tier?: string;
  is_optional_paid_integration?: boolean;
  free_operation_available?: boolean;
  pricing_note?: string;
  product_feed_available?: boolean;
  product_images_available?: boolean;
}

export interface AffiliateConnectionTestResult {
  connected: boolean;
  status: string;
  detail_status?: string;
  optional_disabled?: boolean;
  pricing_tier?: string;
  free_operation_available?: boolean;
  product_feed_available?: boolean;
  product_images_available?: boolean;
  scopes?: string[];
  publisher_id?: string | null;
  rate_limit_remaining?: number | null;
  last_verified_at?: string | null;
  message: string;
  capabilities: string[];
}

export function ensureArray<T>(payload: unknown, contextLabel = 'API response'): T[] {
  if (Array.isArray(payload)) return payload as T[];
  if (payload && typeof payload === 'object') {
    const obj = payload as Record<string, unknown>;
    if (Array.isArray(obj.results)) return obj.results as T[];
    if (Array.isArray(obj.data)) return obj.data as T[];
    if (Array.isArray(obj.items)) return obj.items as T[];
  }
  throw new Error(
    `Unexpected ${contextLabel} format: expected an array or paginated results object.`
  );
}

function normalizeNextPath(nextUrl: string, baseUrl: string): string | null {
  if (!nextUrl || typeof nextUrl !== 'string') return null;
  const cleanedBase = baseUrl.replace(/\/+$/, '');
  const apiPrefix = `${cleanedBase}/api/v1`;
  if (nextUrl.startsWith(apiPrefix)) {
    return nextUrl.slice(apiPrefix.length);
  }
  if (nextUrl.startsWith('/api/v1/')) {
    return nextUrl.slice('/api/v1'.length);
  }
  if (nextUrl.startsWith('/')) {
    return nextUrl;
  }
  try {
    const parsed = new URL(nextUrl);
    if (parsed.pathname.startsWith('/api/v1/')) {
      return `${parsed.pathname.slice('/api/v1'.length)}${parsed.search}`;
    }
  } catch {
    return null;
  }
  return null;
}

async function fetchAllPaginated<T>(
  baseUrl: string,
  initialPath: string,
  contextLabel: string,
  maxPages = 20
): Promise<T[]> {
  const collected: T[] = [];
  let nextPath: string | null = initialPath;
  let pages = 0;

  while (nextPath && pages < maxPages) {
    pages += 1;
    const payload = await apiRequest<unknown>(baseUrl, nextPath, { method: 'GET' });
    const pageItems = ensureArray<T>(payload, contextLabel);
    collected.push(...pageItems);

    if (
      payload &&
      typeof payload === 'object' &&
      !Array.isArray(payload) &&
      typeof (payload as Record<string, unknown>).next === 'string'
    ) {
      nextPath = normalizeNextPath((payload as Record<string, unknown>).next as string, baseUrl);
    } else {
      nextPath = null;
    }
  }
  return collected;
}

export async function fetchAffiliateNetworks(baseUrl: string): Promise<AffiliateNetworkApiRecord[]> {
  return fetchAllPaginated<AffiliateNetworkApiRecord>(
    baseUrl,
    '/commerce/networks/',
    'affiliate networks'
  );
}

export async function fetchAffiliateAccounts(
  baseUrl: string,
  workspaceId: string
): Promise<AffiliateAccountApiRecord[]> {
  const qs = new URLSearchParams({ workspace: workspaceId }).toString();
  return fetchAllPaginated<AffiliateAccountApiRecord>(
    baseUrl,
    `/commerce/accounts/?${qs}`,
    'affiliate accounts'
  );
}

export function createOrUpdateAffiliateAccount(
  baseUrl: string,
  payload: {
    workspace: string;
    network: string;
    account_label: string;
    partner_tag: string;
  }
): Promise<AffiliateAccountApiRecord> {
  return apiRequest<AffiliateAccountApiRecord>(baseUrl, '/commerce/accounts/', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export function updateAffiliateAccountTag(
  baseUrl: string,
  accountId: string,
  partnerTag: string
): Promise<AffiliateAccountApiRecord> {
  return apiRequest<AffiliateAccountApiRecord>(baseUrl, `/commerce/accounts/${accountId}/`, {
    method: 'PATCH',
    body: JSON.stringify({ partner_tag: partnerTag }),
  });
}

export function testAffiliateAccountConnection(
  baseUrl: string,
  accountId: string
): Promise<AffiliateConnectionTestResult> {
  return apiRequest<AffiliateConnectionTestResult>(
    baseUrl,
    `/commerce/accounts/${accountId}/test-connection/`,
    { method: 'POST' }
  );
}

export function fetchCuelinksCapabilities(
  baseUrl: string,
  accountId: string
): Promise<{
  network: string;
  pricing_tier: string;
  pricing_note: string;
  docs_url: string;
  operation_pricing: Record<string, string>;
  product_feed_available: boolean;
  product_images_available: boolean;
  partner_tag_present: boolean;
  status: string;
  last_verified_at?: string | null;
  last_synced_at?: string | null;
  last_error?: string;
  rate_limit_remaining?: number | null;
}> {
  return apiRequest(baseUrl, `/commerce/accounts/${accountId}/cuelinks/capabilities/`, {
    method: 'GET',
  });
}

export interface CuelinksCampaign {
  id?: string | number;
  name?: string;
  url?: string;
  website?: string;
  domain?: string;
  access_status?: string;
  status?: string;
  payout?: string | number;
  commission?: string | number;
  deeplink?: boolean;
  deeplink_supported?: boolean;
  deep_link_allowed?: boolean;
  tracking_url?: string;
  epc_7d?: string | number;
}

export interface CuelinksCampaignsResponse {
  ok: boolean;
  detail_status?: string;
  message?: string;
  campaigns: CuelinksCampaign[];
  meta?: {
    page?: number;
    per_page?: number;
    total?: number;
    total_pages?: number;
    next_page?: number | null;
    prev_page?: number | null;
  };
  http_status?: number | null;
  campaign_count?: number;
  rate_limit_remaining?: number | null;
}

export function fetchCuelinksCampaigns(
  baseUrl: string,
  accountId: string,
  opts?: { q?: string; page?: number; perPage?: number; eligibleOnly?: boolean }
): Promise<CuelinksCampaignsResponse> {
  const qs = new URLSearchParams();
  if (opts?.q?.trim()) qs.set('q', opts.q.trim());
  if (opts?.page) qs.set('page', String(opts.page));
  if (opts?.perPage) qs.set('per_page', String(opts.perPage));
  if (opts?.eligibleOnly !== undefined) qs.set('eligible_only', opts.eligibleOnly ? 'true' : 'false');
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return apiRequest<CuelinksCampaignsResponse>(
    baseUrl,
    `/commerce/accounts/${accountId}/cuelinks/campaigns/${suffix}`,
    { method: 'GET' }
  );
}

// ---------------------------------------------------------------------------
// Independent Instagram Organic Content Mode
// ---------------------------------------------------------------------------

export interface OrganicScheduleSlot {
  time_ist: string;
  content_format: 'image' | 'carousel' | 'reel';
  language: 'en' | 'ta' | 'bilingual';
  label: string;
  enabled: boolean;
}

export interface OrganicV3Preferences {
  renderer_version?: 'organic-v3' | 'organic-v2' | 'organic-v1' | string;
  enabled_weekdays: number[];
  enabled_categories: string[];
  preferred_formats: string[];
  preferred_design_styles: string[];
  reel_duration_target_seconds: number;
  voice_mode: 'voiceover' | 'music_only';
  voice_gender: 'female' | 'male';
  voice_speed: number;
  rotation_rule: 'round_robin_category' | 'balanced_unused' | 'language_paired';
  duplicate_lookback_days: number;
}

export interface OrganicV3Catalog {
  categories: string[];
  v3_formats: string[];
  design_styles: string[];
  renderer_versions?: string[];
}

export interface OrganicContentConfig {
  id: string;
  workspace_id: string;
  enabled: boolean;
  live_publishing_enabled: boolean;
  live_authorized_by: string;
  live_authorized_at: string | null;
  confirmation_phrase_required: string;
  effective_mode: 'LIVE' | 'DRY_RUN';
  timezone: string;
  brand_name: string;
  instagram_handle: string;
  schedule_slots: OrganicScheduleSlot[];
  languages: string[];
  max_posts_per_day: number;
  max_reels_per_day: number;
  renderer_version?: string;
  executed_renderer_version?: string;
  preferences?: OrganicV3Preferences;
  catalog?: OrganicV3Catalog;
  notifications_enabled?: boolean;
  last_planned_date_ist: string | null;
  last_run_at: string | null;
  last_error: string;
  server_gates: {
    strict_free_mode: boolean;
    monthly_paid_api_budget_inr: number;
    server_dry_run: boolean;
    allow_live_publishing: boolean;
    enable_scheduled_live_publishing: boolean;
    automation_enabled: boolean;
    server_live_ready: boolean;
  };
}

export interface OrganicSlide {
  kind?: string;
  heading: string;
  body: string;
  subtitle_ta?: string;
  subtitle_en?: string;
}

export interface OrganicContentPost {
  id: string;
  short_id: string;
  topic_key: string;
  topic_title: string;
  category: string;
  language: 'en' | 'ta' | 'bilingual';
  content_format: 'image' | 'carousel' | 'reel';
  v3_format?: string;
  requested_renderer_version?: string;
  executed_renderer_version?: string;
  style_id?: string;
  media_source_counts?: Record<string, number>;
  unique_media_count?: number | null;
  duplicate_rejections?: number;
  audio_verified?: boolean | null;
  subtitle_verified?: boolean | null;
  render_duration?: number | null;
  worker_id?: string;
  retry_reason?: string;
  publishing_status?: string;
  regeneration_count?: number;
  archived_versions_count?: number;
  hook: string;
  script_slides: OrganicSlide[];
  caption: string;
  hashtags: string[];
  cta_text: string;
  media_urls: string[];
  media_format: string;
  media_width: number | null;
  media_height: number | null;
  duration_seconds: number | null;
  quality_passed: boolean;
  quality_errors: string[];
  quality_score: number;
  scheduled_for: string | null;
  slot_time_ist: string;
  status: string;
  failure_classification?: string;
  next_eligible_at?: string | null;
  is_dry_run: boolean;
  retry_count: number;
  meta_creation_id: string;
  meta_container_status: string;
  platform_post_id: string;
  published_url: string;
  published_at: string | null;
  last_error: string;
  diagnostics?: Record<string, unknown>;
  impressions: number | null;
  reach: number | null;
  likes: number | null;
  comments: number | null;
  saves: number | null;
  shares: number | null;
  metrics_updated_at: string | null;
  created_at: string;
}

export interface OrganicStatusResponse {
  config: OrganicContentConfig;
  counts: {
    total: number;
    today: number;
    preview: number;
    ready: number;
    published: number;
    failed: number;
    reconciling: number;
  };
  today_posts: OrganicContentPost[];
}

export interface OrganicAnalyticsResponse {
  live_published_count: number;
  impressions: number | null;
  reach: number | null;
  likes: number | null;
  comments: number | null;
  saves: number | null;
  shares: number | null;
  recent_posts: Array<{
    id: string;
    short_id: string;
    topic_title: string;
    content_format: string;
    platform_post_id: string;
    published_url: string;
    published_at: string | null;
    impressions: number | null;
    reach: number | null;
    likes: number | null;
    comments: number | null;
    saves: number | null;
    shares: number | null;
  }>;
}

export function fetchOrganicStatus(baseUrl: string, workspaceId: string): Promise<OrganicStatusResponse> {
  return apiRequest<OrganicStatusResponse>(
    baseUrl,
    `/automation/organic/status/?workspace=${encodeURIComponent(workspaceId)}`,
    { method: 'GET' }
  );
}

export function fetchOrganicQueue(baseUrl: string, workspaceId: string): Promise<{ results: OrganicContentPost[] }> {
  return apiRequest<{ results: OrganicContentPost[] }>(
    baseUrl,
    `/automation/organic/queue/?workspace=${encodeURIComponent(workspaceId)}`,
    { method: 'GET' }
  );
}

export function fetchOrganicAnalytics(baseUrl: string, workspaceId: string): Promise<OrganicAnalyticsResponse> {
  return apiRequest<OrganicAnalyticsResponse>(
    baseUrl,
    `/automation/organic/analytics/?workspace=${encodeURIComponent(workspaceId)}`,
    { method: 'GET' }
  );
}

export function configureOrganicMode(
  baseUrl: string,
  workspaceId: string,
  payload: Partial<{
    enabled: boolean;
    live_publishing_enabled: boolean;
    confirmation_phrase: string;
    schedule_slots: OrganicScheduleSlot[];
    max_posts_per_day: number;
    max_reels_per_day: number;
    preferences: Partial<OrganicV3Preferences>;
  }>
): Promise<{ ok: boolean; config: OrganicContentConfig; error?: string }> {
  return apiRequest(baseUrl, '/automation/organic/configure/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, ...payload }),
  });
}

export function generateOrganicPost(
  baseUrl: string,
  workspaceId: string,
  payload: {
    content_format: 'image' | 'carousel' | 'reel';
    language: 'en' | 'ta' | 'bilingual';
    category?: string;
    v3_format?: string;
    design_style?: string;
    renderer_version?: string;
    enqueue_render?: boolean;
  }
): Promise<{
  ok: boolean;
  created: boolean;
  post: OrganicContentPost;
  render_job_id?: string | null;
  renderer_version?: string;
}> {
  return apiRequest(baseUrl, '/automation/organic/generate/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, ...payload }),
  });
}

export function runOrganicCycle(baseUrl: string, workspaceId: string): Promise<{ ok: boolean; processed: number }> {
  return apiRequest(baseUrl, '/automation/organic/run-cycle/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function dryRunOrganicPost(
  baseUrl: string,
  workspaceId: string,
  postId: string
): Promise<{ ok: boolean; dry_run: boolean; errors?: string[]; post: OrganicContentPost }> {
  return apiRequest(baseUrl, `/automation/organic/posts/${encodeURIComponent(postId)}/dry-run/`, {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function retryOrganicPost(
  baseUrl: string,
  workspaceId: string,
  postId: string
): Promise<{ ok: boolean; action?: string; error?: string }> {
  return apiRequest(baseUrl, `/automation/organic/posts/${encodeURIComponent(postId)}/retry/`, {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

export function regenerateOrganicPost(
  baseUrl: string,
  workspaceId: string,
  postId: string,
  rendererVersion?: string
): Promise<{
  ok: boolean;
  error?: string;
  render_job_id?: string;
  design_style?: string;
  regeneration_count?: number;
  renderer_version?: string;
  executed_renderer_target?: string;
}> {
  return apiRequest(baseUrl, `/automation/organic/posts/${encodeURIComponent(postId)}/regenerate/`, {
    method: 'POST',
    body: JSON.stringify({
      workspace: workspaceId,
      ...(rendererVersion ? { renderer_version: rendererVersion } : {}),
    }),
  });
}

export function skipOrganicPost(
  baseUrl: string,
  workspaceId: string,
  postId: string
): Promise<{ ok: boolean; post: OrganicContentPost }> {
  return apiRequest(baseUrl, `/automation/organic/posts/${encodeURIComponent(postId)}/skip/`, {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId }),
  });
}

// ---------------------------------------------------------------------------
// V7 Health Monitor (22 Subsystems) & Authorized Media Library
// ---------------------------------------------------------------------------

export function fetchAutomationHealth(baseUrl: string, workspaceId: string): Promise<V7HealthReport> {
  return apiRequest<V7HealthReport>(
    baseUrl,
    `/automation/health/?workspace=${encodeURIComponent(workspaceId)}`,
    { method: 'GET' }
  );
}

export function runAutomationHealthTests(
  baseUrl: string,
  workspaceId: string,
  includeLiveProbes = false
): Promise<V7ConnectionTestResponse> {
  return apiRequest<V7ConnectionTestResponse>(baseUrl, '/automation/health/test/', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspaceId, include_live_probes: includeLiveProbes }),
  });
}

export function fetchAuthorizedMediaLibrary(
  baseUrl: string,
  workspaceId: string,
  opts?: { category?: string; provider?: string; include_blacklisted?: boolean; limit?: number }
): Promise<AuthorizedMediaLibraryResponse> {
  const qs = new URLSearchParams({ workspace: workspaceId });
  if (opts?.category) qs.set('category', opts.category);
  if (opts?.provider) qs.set('provider', opts.provider);
  if (opts?.include_blacklisted !== undefined) {
    qs.set('include_blacklisted', opts.include_blacklisted ? 'true' : 'false');
  }
  if (opts?.limit) qs.set('limit', String(opts.limit));
  return apiRequest<AuthorizedMediaLibraryResponse>(
    baseUrl,
    `/automation/media-library/?${qs.toString()}`,
    { method: 'GET' }
  );
}

export function toggleAuthorizedMediaAsset(
  baseUrl: string,
  workspaceId: string,
  assetId: string,
  isBlacklisted?: boolean
): Promise<{ ok: boolean; id: string; asset_key: string; is_blacklisted: boolean; error?: string }> {
  return apiRequest(baseUrl, `/automation/media-library/${encodeURIComponent(assetId)}/toggle/`, {
    method: 'POST',
    body: JSON.stringify({
      workspace: workspaceId,
      ...(isBlacklisted !== undefined ? { is_blacklisted: isBlacklisted } : {}),
    }),
  });
}




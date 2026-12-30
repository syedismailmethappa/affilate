// Typed Django 5.2 REST Framework API client.
// Tokens are kept strictly in JS memory rather than localStorage.

import type {
  CloudinaryTestResponse,
  DjangoWorkspaceSummary,
  IntegrationsStatusResponse,
  NotificationChannelRecord,
  SocialConnectionInfo,
  TelegramTestResponse,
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
    try {
      const payload = await res.json();
      message = payload.detail || payload.message || message;
    } catch {
      // keep fallback
    }
    const err = new Error(message) as Error & { status?: number; payload?: unknown };
    err.status = res.status;
    throw err;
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


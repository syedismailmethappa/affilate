// Typed Django 5.2 REST Framework API client.
// Tokens are kept strictly in JS memory rather than localStorage.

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
      message = payload.detail || message;
    } catch {
      // keep fallback
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

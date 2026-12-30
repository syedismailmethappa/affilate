import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  ExternalLink,
  Image as ImageIcon,
  Instagram,
  Loader2,
  Lock,
  RefreshCw,
  Send,
  Share2,
  ShieldCheck,
  Unplug,
  Workflow,
  XCircle,
} from 'lucide-react';
import {
  CloudinaryTestResponse,
  DjangoWorkspaceSummary,
  IntegrationsStatusResponse,
  NotificationChannelRecord,
  SocialConnectionInfo,
  TelegramTestResponse,
  WorkspaceConfig,
} from '../types';
import {
  disconnectFacebookPage,
  disconnectInstagram,
  discoverFacebookPages,
  fetchIntegrationsStatus,
  fetchTelegramChannel,
  getAccessToken,
  loginToDjango,
  refreshInstagramStatus,
  saveTelegramChannel,
  selectFacebookPage,
  selectInstagramAccount,
  sendTelegramTestMessage,
  setAccessToken,
  startInstagramOAuth,
  testCloudinaryConnection,
} from '../lib/api';
import { PageHeader } from './ui';

const DEFAULT_CALLBACK_URI =
  'https://affilate-api-zoor.onrender.com/api/v1/publishing/oauth/instagram/callback/';

interface IntegrationsViewProps {
  workspace: WorkspaceConfig;
  liveWorkspaceId: string | null;
  liveWorkspaces: DjangoWorkspaceSummary[];
  onLiveAuthSuccess: (email: string, workspaces: DjangoWorkspaceSummary[]) => void;
  onSelectLiveWorkspace: (id: string) => void;
  onLiveSignOut: () => void;
  oauthNotice?: { status: string; message: string } | null;
  onDismissOAuthNotice?: () => void;
}

function StatusLabel({
  tone,
  children,
}: {
  tone: 'emerald' | 'amber' | 'rose' | 'slate';
  children: React.ReactNode;
}) {
  const styles = {
    emerald: 'text-emerald-600 dark:text-emerald-400',
    amber: 'text-amber-600 dark:text-amber-400',
    rose: 'text-rose-600 dark:text-rose-400',
    slate: 'text-slate-500 dark:text-slate-400',
  }[tone];
  return <span className={`text-xs font-medium whitespace-nowrap ${styles}`}>{children}</span>;
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return 'Never';
  try {
    return new Date(iso).toLocaleString('en-IN', {
      dateStyle: 'medium',
      timeStyle: 'short',
    });
  } catch {
    return iso;
  }
}

function formatConnectionTone(conn: SocialConnectionInfo | null): 'emerald' | 'amber' | 'rose' | 'slate' {
  if (!conn) return 'slate';
  if (conn.status === 'connected' && conn.can_publish) return 'emerald';
  if (conn.status === 'permission_missing' || conn.status === 'authorization_required') return 'amber';
  if (conn.status === 'token_expired' || conn.status === 'error') return 'rose';
  return 'slate';
}

function formatConnectionStatusText(conn: SocialConnectionInfo | null): string {
  if (!conn) return 'Not connected';
  switch (conn.status) {
    case 'connected':
      return conn.can_publish ? 'Connected · Ready' : 'Connected · Limited';
    case 'authorization_required':
      return 'Authorization required';
    case 'permission_missing':
      return 'Permissions missing';
    case 'token_expired':
      return 'Token expired';
    case 'disconnected':
      return 'Disconnected';
    case 'error':
      return 'Error';
    default:
      return conn.status;
  }
}

function formatAssetPermissions(perms: SocialConnectionInfo['asset_permissions']): string[] {
  if (!Array.isArray(perms)) return [];
  return perms.map((entry) => {
    if (typeof entry === 'string') return entry;
    const count = Array.isArray(entry.target_ids) ? entry.target_ids.length : 0;
    return count > 0 ? `${entry.scope} (${count} asset${count === 1 ? '' : 's'})` : entry.scope;
  });
}

function isSafeMetaOAuthUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return (
      parsed.protocol === 'https:' &&
      (parsed.hostname === 'www.facebook.com' ||
        parsed.hostname === 'facebook.com' ||
        parsed.hostname === 'www.instagram.com' ||
        parsed.hostname === 'api.instagram.com')
    );
  } catch {
    return false;
  }
}

export function IntegrationsView({
  workspace,
  liveWorkspaceId,
  liveWorkspaces,
  onLiveAuthSuccess,
  onSelectLiveWorkspace,
  onLiveSignOut,
  oauthNotice,
  onDismissOAuthNotice,
}: IntegrationsViewProps) {
  const queryClient = useQueryClient();
  const baseUrl = workspace.apiBaseUrl;
  const hasLiveSession = Boolean(getAccessToken() && liveWorkspaceId);

  const [actionMessage, setActionMessage] = useState<{ tone: 'emerald' | 'rose' | 'amber'; text: string } | null>(null);
  const [cloudinaryResult, setCloudinaryResult] = useState<CloudinaryTestResponse | null>(null);
  const [telegramResult, setTelegramResult] = useState<TelegramTestResponse | null>(null);
  const [telegramConfirmOpen, setTelegramConfirmOpen] = useState(false);
  const [telegramSaveFeedback, setTelegramSaveFeedback] = useState<{
    tone: 'emerald' | 'rose';
    text: string;
  } | null>(null);
  const [tgChatId, setTgChatId] = useState('');
  const [tgEnabled, setTgEnabled] = useState(true);
  const [tgReportTime, setTgReportTime] = useState('22:00');
  const [tgDirty, setTgDirty] = useState(false);
  const [tgSyncedWorkspaceId, setTgSyncedWorkspaceId] = useState<string | null>(null);

  // Inline live Django login form state (when not signed in yet)
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);
  const [signingIn, setSigningIn] = useState(false);

  const statusQuery = useQuery<IntegrationsStatusResponse, Error>({
    queryKey: ['integrations-status', baseUrl, liveWorkspaceId],
    queryFn: () => fetchIntegrationsStatus(baseUrl, liveWorkspaceId!),
    enabled: hasLiveSession,
    staleTime: 15_000,
    retry: 1,
  });

  const telegramChannelQuery = useQuery<NotificationChannelRecord | null, Error>({
    queryKey: ['telegram-channel', baseUrl, liveWorkspaceId],
    queryFn: () => fetchTelegramChannel(baseUrl, liveWorkspaceId!),
    enabled: hasLiveSession,
    staleTime: 15_000,
    retry: 1,
  });

  // Reset Telegram form when switching workspaces and hydrate from API when clean.
  useEffect(() => {
    if (!hasLiveSession || !liveWorkspaceId) {
      setTgChatId('');
      setTgEnabled(true);
      setTgReportTime('22:00');
      setTgDirty(false);
      setTgSyncedWorkspaceId(null);
      setTelegramSaveFeedback(null);
      setTelegramResult(null);
      return;
    }
    if (tgSyncedWorkspaceId !== liveWorkspaceId) {
      setTgDirty(false);
      setTelegramSaveFeedback(null);
      setTelegramResult(null);
      setTgSyncedWorkspaceId(liveWorkspaceId);
    }
  }, [hasLiveSession, liveWorkspaceId, tgSyncedWorkspaceId]);

  useEffect(() => {
    if (!hasLiveSession || !liveWorkspaceId || telegramChannelQuery.isPending || tgDirty) return;
    if (telegramChannelQuery.isError) return;
    const ch = telegramChannelQuery.data;
    if (ch) {
      setTgChatId(ch.destination_id || '');
      setTgEnabled(Boolean(ch.is_enabled));
      setTgReportTime(ch.daily_report_time_ist || '22:00');
    } else {
      setTgChatId('');
      setTgEnabled(true);
      setTgReportTime('22:00');
    }
  }, [
    hasLiveSession,
    liveWorkspaceId,
    telegramChannelQuery.data,
    telegramChannelQuery.isPending,
    telegramChannelQuery.isError,
    tgDirty,
  ]);

  const invalidateStatus = () => {
    queryClient.invalidateQueries({ queryKey: ['integrations-status', baseUrl, liveWorkspaceId] });
  };

  const igStartMutation = useMutation({
    mutationFn: (mode: 'connect' | 'reauthorize') =>
      startInstagramOAuth(baseUrl, liveWorkspaceId!, mode),
    onSuccess: (data) => {
      if (!isSafeMetaOAuthUrl(data.authorization_url)) {
        setActionMessage({
          tone: 'rose',
          text: 'Blocked unexpected OAuth redirect URL from server.',
        });
        return;
      }
      setActionMessage({
        tone: 'emerald',
        text: 'Redirecting to official Meta Unified Login…',
      });
      window.location.assign(data.authorization_url);
    },
    onError: (err: Error) => {
      setActionMessage({ tone: 'rose', text: err.message });
    },
  });

  const igRefreshMutation = useMutation({
    mutationFn: () => refreshInstagramStatus(baseUrl, liveWorkspaceId!),
    onSuccess: () => {
      invalidateStatus();
      setActionMessage({
        tone: 'emerald',
        text: 'Instagram token and permissions re-verified against Meta Graph API.',
      });
    },
    onError: (err: Error) => {
      invalidateStatus();
      setActionMessage({
        tone: 'amber',
        text: `${err.message} Any previously working encrypted token was preserved.`,
      });
    },
  });

  const igSelectMutation = useMutation({
    mutationFn: (accountId: string) => selectInstagramAccount(baseUrl, liveWorkspaceId!, accountId),
    onSuccess: (res) => {
      invalidateStatus();
      const label = res.selected_account.username
        ? `@${res.selected_account.username}`
        : res.selected_account.account_name || res.selected_account.external_account_id;
      setActionMessage({
        tone: res.selected_account.can_publish ? 'emerald' : 'amber',
        text: res.selected_account.can_publish
          ? `Selected Instagram account ${label} with publishing permissions verified.`
          : `Selected Instagram account ${label}. Additional permissions are required before publishing.`,
      });
    },
    onError: (err: Error) => setActionMessage({ tone: 'rose', text: err.message }),
  });

  const igDisconnectMutation = useMutation({
    mutationFn: () => disconnectInstagram(baseUrl, liveWorkspaceId!),
    onSuccess: () => {
      invalidateStatus();
      setActionMessage({
        tone: 'emerald',
        text: 'Instagram account disconnected and encrypted tokens cleared.',
      });
    },
    onError: (err: Error) => setActionMessage({ tone: 'rose', text: err.message }),
  });

  const fbDiscoverMutation = useMutation({
    mutationFn: () => discoverFacebookPages(baseUrl, liveWorkspaceId!),
    onSuccess: (res) => {
      invalidateStatus();
      setActionMessage({
        tone: 'emerald',
        text: `Discovered ${res.count} Facebook Page(s) from Meta.`,
      });
    },
    onError: (err: Error) => setActionMessage({ tone: 'rose', text: err.message }),
  });

  const fbSelectMutation = useMutation({
    mutationFn: (pageId: string) => selectFacebookPage(baseUrl, liveWorkspaceId!, pageId),
    onSuccess: (res) => {
      invalidateStatus();
      setActionMessage({
        tone: res.selected_page.can_publish ? 'emerald' : 'amber',
        text: res.selected_page.can_publish
          ? `Selected Page "${res.selected_page.account_name}" with publishing access.`
          : `Selected Page "${res.selected_page.account_name}". Additional Page tasks/permissions are still required before publishing.`,
      });
    },
    onError: (err: Error) => setActionMessage({ tone: 'rose', text: err.message }),
  });

  const fbDisconnectMutation = useMutation({
    mutationFn: () => disconnectFacebookPage(baseUrl, liveWorkspaceId!),
    onSuccess: () => {
      invalidateStatus();
      setActionMessage({
        tone: 'emerald',
        text: 'Facebook Pages disconnected and tokens cleared.',
      });
    },
    onError: (err: Error) => setActionMessage({ tone: 'rose', text: err.message }),
  });

  const cloudinaryMutation = useMutation({
    mutationFn: () => testCloudinaryConnection(baseUrl, liveWorkspaceId!),
    onSuccess: (res) => {
      setCloudinaryResult(res);
      invalidateStatus();
    },
    onError: (err: Error) => {
      setCloudinaryResult({ ok: false, message: err.message });
    },
  });

  const telegramSaveMutation = useMutation({
    mutationFn: () =>
      saveTelegramChannel(baseUrl, {
        id: telegramChannelQuery.data?.id || statusQuery.data?.telegram.channel_id || undefined,
        workspace: liveWorkspaceId!,
        destination_id: tgChatId,
        is_enabled: tgEnabled,
        daily_report_time_ist: tgReportTime || '22:00',
      }),
    onSuccess: (saved) => {
      setTgChatId(saved.destination_id || '');
      setTgEnabled(Boolean(saved.is_enabled));
      setTgReportTime(saved.daily_report_time_ist || '22:00');
      setTgDirty(false);
      setTelegramResult(null);
      setTelegramSaveFeedback({
        tone: 'emerald',
        text: saved.is_enabled
          ? 'Telegram configuration saved. No test message was sent automatically — click Send Test Message when ready.'
          : 'Telegram configuration saved with notifications disabled.',
      });
      queryClient.setQueryData(['telegram-channel', baseUrl, liveWorkspaceId], saved);
      invalidateStatus();
    },
    onError: (err: Error) => {
      setTelegramSaveFeedback({ tone: 'rose', text: err.message });
    },
  });

  const handleSaveTelegram = (e: React.FormEvent) => {
    e.preventDefault();
    setTelegramSaveFeedback(null);
    const cleanedChatId = tgChatId.trim();
    const cleanedTime = (tgReportTime || '').trim() || '22:00';
    if (!cleanedChatId) {
      setTelegramSaveFeedback({ tone: 'rose', text: 'Enter a Telegram Chat ID before saving.' });
      return;
    }
    if (!/^(@[A-Za-z][A-Za-z0-9_]{4,31}|-?\d{4,20})$/.test(cleanedChatId)) {
      setTelegramSaveFeedback({
        tone: 'rose',
        text: 'Enter a valid numeric Telegram Chat ID (e.g., 123456789 or -1001234567890) or @channelusername.',
      });
      return;
    }
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(cleanedTime)) {
      setTelegramSaveFeedback({
        tone: 'rose',
        text: 'Daily report time must be in 24-hour HH:MM format (e.g., 22:00).',
      });
      return;
    }
    telegramSaveMutation.mutate();
  };

  const telegramMutation = useMutation({
    mutationFn: () => sendTelegramTestMessage(baseUrl, liveWorkspaceId!, true),
    onSuccess: (res) => {
      setTelegramConfirmOpen(false);
      setTelegramResult(res);
      invalidateStatus();
    },
    onError: (err: Error) => {
      setTelegramConfirmOpen(false);
      setTelegramResult({ ok: false, message: err.message });
    },
  });

  const handleLiveSignIn = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    setSigningIn(true);
    try {
      const { me } = await loginToDjango(baseUrl, email.trim(), password);
      if (!me.workspaces || me.workspaces.length === 0) {
        setAccessToken(null);
        setAuthError('Signed in, but no workspaces belong to this account yet.');
        return;
      }
      setPassword('');
      onLiveAuthSuccess(me.user.email, me.workspaces);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Unable to sign in to Django backend.');
    } finally {
      setSigningIn(false);
    }
  };

  const data = statusQuery.data;
  const ig = data?.instagram;
  const fb = data?.facebook;
  const cld = data?.cloudinary;
  const tg = data?.telegram;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Integrations"
        subtitle="Live, workspace-scoped status from your Django backend. Connecting an integration never triggers live social publishing."
        action={
          hasLiveSession ? (
            <div className="flex items-center gap-2">
              {liveWorkspaces.length > 1 && (
                <select
                  aria-label="Select live workspace"
                  value={liveWorkspaceId || ''}
                  onChange={(e) => onSelectLiveWorkspace(e.target.value)}
                  className="px-2.5 py-2 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                >
                  {liveWorkspaces.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name} ({w.role})
                    </option>
                  ))}
                </select>
              )}
              <button
                onClick={() => statusQuery.refetch()}
                disabled={statusQuery.isFetching}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-60 whitespace-nowrap"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${statusQuery.isFetching ? 'animate-spin' : ''}`} />
                Refresh All
              </button>
              <button
                onClick={onLiveSignOut}
                className="px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
              >
                Sign out API
              </button>
            </div>
          ) : undefined
        }
      />

      {oauthNotice && (
        <div
          className={`flex items-start justify-between gap-3 p-4 rounded-xl border text-xs ${
            oauthNotice.status === 'connected'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : oauthNotice.status === 'state_verified' || oauthNotice.status === 'selection_required'
                ? 'border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300'
                : 'border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300'
          }`}
        >
          <span>
            Meta OAuth callback ({oauthNotice.status}): {oauthNotice.message || 'Verification completed.'}
          </span>
          {onDismissOAuthNotice && (
            <button onClick={onDismissOAuthNotice} className="underline shrink-0">
              Dismiss
            </button>
          )}
        </div>
      )}

      {actionMessage && (
        <div
          className={`flex items-start justify-between gap-3 p-3.5 rounded-xl border text-xs ${
            actionMessage.tone === 'emerald'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : actionMessage.tone === 'amber'
                ? 'border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300'
                : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{actionMessage.text}</span>
          <button onClick={() => setActionMessage(null)} className="underline shrink-0">
            Close
          </button>
        </div>
      )}

      {/* Unauthenticated honest connect prompt */}
      {!hasLiveSession && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 grid grid-cols-1 lg:grid-cols-12 gap-6">
          <div className="lg:col-span-7 space-y-3">
            <div className="flex items-center gap-2 text-amber-600 dark:text-amber-400">
              <Lock className="w-4 h-4 shrink-0" />
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Sign in to your live Django workspace
              </h2>
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
              Integration status, OAuth tokens, Cloudinary credential checks, and Telegram destinations are loaded directly from your Django API ({baseUrl}). Preview data never pretends external accounts are connected.
            </p>
            <div className="pt-2 space-y-1 text-xs text-slate-500 dark:text-slate-400">
              <p>
                Meta OAuth Callback URI:{' '}
                <code className="font-mono text-[11px] text-slate-700 dark:text-slate-300 break-all">
                  {DEFAULT_CALLBACK_URI}
                </code>
              </p>
              <p>JWT access tokens stay strictly in memory and are never written to localStorage.</p>
            </div>
          </div>

          <form onSubmit={handleLiveSignIn} className="lg:col-span-5 space-y-3">
            <div>
              <label className="block text-xs text-slate-500 mb-1">Django account email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="admin@example.com"
                className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Password</label>
              <input
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            {authError && <p className="text-xs text-rose-600 dark:text-rose-400">{authError}</p>}
            <button
              type="submit"
              disabled={signingIn}
              className="w-full inline-flex items-center justify-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-60"
            >
              {signingIn && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              Connect to Live Workspace
            </button>
          </form>
        </div>
      )}

      {/* Loading / Error state when live session is active */}
      {hasLiveSession && statusQuery.isLoading && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-10 flex items-center justify-center gap-2.5 text-sm text-slate-500">
          <Loader2 className="w-4 h-4 animate-spin" />
          Loading live integration readiness from Django…
        </div>
      )}

      {hasLiveSession && statusQuery.isError && (
        <div className="bg-white dark:bg-[#0C1527] border border-rose-500/30 rounded-xl p-6 flex items-center justify-between gap-4">
          <div className="space-y-1">
            <p className="text-sm font-semibold text-rose-600 dark:text-rose-400">
              Unable to load live integration status
            </p>
            <p className="text-xs text-slate-600 dark:text-slate-400">
              {statusQuery.error?.message || 'Check that your Django API is reachable and CORS allows this frontend origin.'}
            </p>
          </div>
          <button
            onClick={() => statusQuery.refetch()}
            className="px-3.5 py-2 text-xs font-semibold rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 shrink-0"
          >
            Retry
          </button>
        </div>
      )}

      {/* Live Safeguards Strip */}
      {data && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2 font-medium text-slate-700 dark:text-slate-200">
            <ShieldCheck className="w-4 h-4 text-emerald-500 shrink-0" />
            <span>Workspace Safeguards ({data.workspace_name})</span>
          </div>
          <div className="flex flex-wrap items-center gap-4 text-[11px] font-mono">
            <span>DRY_RUN={String(data.safeguards.dry_run)}</span>
            <span>AUTOMATION={String(data.safeguards.automation_enabled)}</span>
            <span>LIVE_PUBLISH={String(data.safeguards.allow_live_publishing)}</span>
            <span>SCHEDULED_LIVE={String(data.safeguards.enable_scheduled_live_publishing)}</span>
            <span>PAUSED={String(data.safeguards.workspace_global_pause)}</span>
          </div>
        </div>
      )}

      {/* Live 4-Card Integration Grid */}
      {data && ig && fb && cld && tg && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          {/* 1. Instagram Unified Login */}
          <section className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex flex-col gap-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5 min-w-0">
                <Instagram className="w-5 h-5 text-purple-500 shrink-0" />
                <div>
                  <h2 className="text-base font-semibold">Instagram Unified Login</h2>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    {ig.login_mode === 'unified_config_id'
                      ? 'Mode: INSTAGRAM_CONFIG_ID (Unified Login)'
                      : 'Mode: Facebook Login scopes (no mixed scopes)'}
                  </p>
                </div>
              </div>
              <StatusLabel tone={ig.selection_required ? 'amber' : formatConnectionTone(ig.account)}>
                {ig.selection_required ? 'Select an account' : formatConnectionStatusText(ig.account)}
              </StatusLabel>
            </div>

            <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs border-y border-slate-200 dark:border-slate-800/70 py-3">
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Server config</span>
                <span className="font-medium">{ig.configured ? 'Configured' : 'Env vars missing'}</span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Account</span>
                <span className="font-medium">
                  {ig.account?.username
                    ? `@${ig.account.username}`
                    : ig.selection_required
                      ? 'Pending selection'
                      : 'Not connected'}
                </span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Account ID</span>
                <span className="font-mono text-[11px]">{ig.account?.external_account_id || 'Unavailable'}</span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Can publish</span>
                <span className={`font-medium ${ig.can_publish ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}`}>
                  {ig.can_publish ? 'Verified (gated by DRY_RUN)' : 'No'}
                </span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Last verified</span>
                <span>{formatDateTime(ig.account?.last_verified_at)}</span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Token expires</span>
                <span>
                  {ig.is_non_expiring
                    ? 'Non-expiring (System User)'
                    : ig.account?.token_expires_at
                      ? formatDateTime(ig.account.token_expires_at)
                      : 'Unavailable'}
                </span>
              </div>
              {ig.token_type && (
                <div className="col-span-2">
                  <span className="text-slate-500 dark:text-slate-400">Token type: </span>
                  <span className="font-mono text-[11px]">{ig.token_type}</span>
                </div>
              )}
            </div>

            {ig.account && (
              <div className="space-y-2 text-xs">
                <div>
                  <span className="text-slate-500 dark:text-slate-400">Granted scopes: </span>
                  <span className="font-mono text-[11px]">
                    {ig.account.granted_scopes.length > 0 ? ig.account.granted_scopes.join(', ') : 'None returned'}
                  </span>
                </div>
                {formatAssetPermissions(ig.account.asset_permissions).length > 0 && (
                  <div>
                    <span className="text-slate-500 dark:text-slate-400">Asset-scoped permissions: </span>
                    <span className="font-mono text-[11px]">
                      {formatAssetPermissions(ig.account.asset_permissions).join(', ')}
                    </span>
                  </div>
                )}
                {ig.account.missing_permissions.length > 0 && (
                  <p className="text-amber-600 dark:text-amber-400">
                    Missing permissions: {ig.account.missing_permissions.join(', ')}
                  </p>
                )}
                {ig.account.last_error && (
                  <p className="text-rose-600 dark:text-rose-400">Last error: {ig.account.last_error}</p>
                )}
              </div>
            )}

            {ig.accounts && (ig.selection_required || ig.accounts.length > 1) && (
              <div className="space-y-1.5">
                <p className="text-xs font-medium text-slate-700 dark:text-slate-300">
                  {ig.selection_required
                    ? `Select the Instagram account to connect (${ig.accounts.length} authorized):`
                    : `Authorized Instagram accounts (${ig.accounts.length}):`}
                </p>
                <div className="divide-y divide-slate-200 dark:divide-slate-800/70 max-h-48 overflow-y-auto border border-slate-200 dark:border-slate-800/70 rounded-lg px-3">
                  {ig.accounts.map((acc) => (
                    <div key={acc.id} className="py-2.5 flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <p className="text-xs font-semibold truncate">
                          {acc.username ? `@${acc.username}` : acc.account_name || acc.external_account_id}
                          {acc.is_selected && (
                            <span className="text-emerald-600 dark:text-emerald-400 font-normal"> · Selected</span>
                          )}
                        </p>
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 font-mono truncate">
                          ID: {acc.external_account_id}
                          {acc.can_publish ? ' · Publish ready' : ' · Permissions needed'}
                        </p>
                        {acc.missing_permissions.length > 0 && (
                          <p className="text-[11px] text-amber-600 dark:text-amber-400">
                            Missing: {acc.missing_permissions.join(', ')}
                          </p>
                        )}
                      </div>
                      <button
                        onClick={() => igSelectMutation.mutate(acc.external_account_id)}
                        disabled={acc.is_selected || igSelectMutation.isPending}
                        className="px-2.5 py-1.5 text-[11px] font-semibold rounded-md border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 shrink-0"
                      >
                        {acc.is_selected ? 'Active' : 'Select'}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <p className="text-[11px] text-slate-500 dark:text-slate-400 break-all">
              Callback URL: <code className="font-mono">{ig.redirect_uri || DEFAULT_CALLBACK_URI}</code>
            </p>

            <div className="flex flex-wrap items-center gap-2 pt-1 mt-auto">
              <button
                onClick={() => igStartMutation.mutate('connect')}
                disabled={!ig.configured || igStartMutation.isPending}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
              >
                {igStartMutation.isPending ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <ExternalLink className="w-3.5 h-3.5" />
                )}
                Connect Instagram
              </button>
              <button
                onClick={() => igStartMutation.mutate('reauthorize')}
                disabled={!ig.configured || igStartMutation.isPending}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
              >
                Reauthorize
              </button>
              <button
                onClick={() => igRefreshMutation.mutate()}
                disabled={!ig.authorized || igRefreshMutation.isPending}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
              >
                {igRefreshMutation.isPending && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Refresh Status
              </button>
              <button
                onClick={() => igDisconnectMutation.mutate()}
                disabled={(!ig.account && (ig.accounts?.length ?? 0) === 0) || igDisconnectMutation.isPending}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg text-rose-600 dark:text-rose-400 border border-rose-500/30 hover:bg-rose-500/10 disabled:opacity-40"
              >
                <Unplug className="w-3.5 h-3.5" />
                Disconnect
              </button>
            </div>
          </section>

          {/* 2. Facebook Pages */}
          <section className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex flex-col gap-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5 min-w-0">
                <Share2 className="w-5 h-5 text-blue-500 shrink-0" />
                <div>
                  <h2 className="text-base font-semibold">Facebook Pages</h2>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Env configuration, OAuth authorization, and Page publish tasks tracked separately.
                  </p>
                </div>
              </div>
              <StatusLabel tone={fb.connected ? 'emerald' : fb.authorized ? 'amber' : 'slate'}>
                {fb.connected
                  ? 'Page Connected'
                  : fb.authorized
                    ? 'Select a Page'
                    : fb.configured
                      ? 'Not authorized'
                      : 'Not configured'}
              </StatusLabel>
            </div>

            <div className="grid grid-cols-3 gap-3 text-xs border-y border-slate-200 dark:border-slate-800/70 py-3">
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Configured</span>
                <span className="font-medium">{fb.configured ? 'Yes' : 'No'}</span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Authorized</span>
                <span className="font-medium">{fb.authorized ? 'Yes' : 'No'}</span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Can publish</span>
                <span className={`font-medium ${fb.can_publish ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}`}>
                  {fb.can_publish ? 'Yes' : 'No'}
                </span>
              </div>
            </div>

            {fb.pages.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">
                No Facebook Pages discovered yet. Complete Meta Unified Login first, then click Discover Pages.
              </p>
            ) : (
              <div className="divide-y divide-slate-200 dark:divide-slate-800/70 max-h-52 overflow-y-auto">
                {fb.pages.map((page) => {
                  const tasks = formatAssetPermissions(page.asset_permissions);
                  return (
                    <div key={page.id} className="py-2.5 flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <p className="text-xs font-semibold truncate">
                          {page.account_name || page.external_account_id}{' '}
                          {page.is_selected && (
                            <span className="text-emerald-600 dark:text-emerald-400 font-normal">· Selected</span>
                          )}
                        </p>
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 font-mono truncate">
                          ID: {page.external_account_id}
                          {tasks.length > 0 ? ` · Tasks: ${tasks.join(', ')}` : ''}
                        </p>
                        {page.missing_permissions.length > 0 && (
                          <p className="text-[11px] text-amber-600 dark:text-amber-400">
                            Missing: {page.missing_permissions.join(', ')}
                          </p>
                        )}
                      </div>
                      <button
                        onClick={() => fbSelectMutation.mutate(page.external_account_id)}
                        disabled={page.is_selected || fbSelectMutation.isPending}
                        className="px-2.5 py-1.5 text-[11px] font-semibold rounded-md border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 shrink-0"
                      >
                        {page.is_selected ? 'Active' : 'Select'}
                      </button>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 pt-1 mt-auto">
              <button
                onClick={() => fbDiscoverMutation.mutate()}
                disabled={fbDiscoverMutation.isPending}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50"
              >
                {fbDiscoverMutation.isPending ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="w-3.5 h-3.5" />
                )}
                Discover Pages
              </button>
              <button
                onClick={() => fbDisconnectMutation.mutate()}
                disabled={fb.pages.length === 0 || fbDisconnectMutation.isPending}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg text-rose-600 dark:text-rose-400 border border-rose-500/30 hover:bg-rose-500/10 disabled:opacity-40"
              >
                <Unplug className="w-3.5 h-3.5" />
                Disconnect
              </button>
            </div>
          </section>

          {/* 3. Cloudinary Media Storage */}
          <section className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex flex-col gap-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <ImageIcon className="w-5 h-5 text-emerald-500 shrink-0" />
                <div>
                  <h2 className="text-base font-semibold">Cloudinary Media Storage</h2>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Presence verified server-side. Secrets are never returned to the browser.
                  </p>
                </div>
              </div>
              <StatusLabel tone={cld.configured ? 'emerald' : 'amber'}>
                {cld.configured ? '3/3 Credentials Present' : 'Credentials Missing'}
              </StatusLabel>
            </div>

            <div className="space-y-1.5 text-xs border-y border-slate-200 dark:border-slate-800/70 py-3 font-mono">
              {[
                { name: 'CLOUDINARY_CLOUD_NAME', ok: cld.credentials_present.CLOUDINARY_CLOUD_NAME },
                { name: 'CLOUDINARY_API_KEY', ok: cld.credentials_present.CLOUDINARY_API_KEY },
                { name: 'CLOUDINARY_API_SECRET', ok: cld.credentials_present.CLOUDINARY_API_SECRET },
              ].map((row) => (
                <div key={row.name} className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-slate-600 dark:text-slate-300">{row.name}</span>
                  <span className={`inline-flex items-center gap-1 text-[11px] ${row.ok ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-600 dark:text-rose-400'}`}>
                    {row.ok ? <CheckCircle2 className="w-3.5 h-3.5" /> : <XCircle className="w-3.5 h-3.5" />}
                    {row.ok ? 'Configured' : 'Missing'}
                  </span>
                </div>
              ))}
            </div>

            {cloudinaryResult && (
              <div
                className={`p-3 rounded-lg border text-xs space-y-1 ${
                  cloudinaryResult.ok
                    ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                    : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
                }`}
              >
                <p>{cloudinaryResult.message}</p>
                {cloudinaryResult.test_asset_ref && (
                  <p className="font-mono text-[11px] opacity-90">
                    Test asset: {cloudinaryResult.test_asset_ref} · Cleaned up: {cloudinaryResult.cleaned_up ? 'Yes' : 'No'}
                  </p>
                )}
                {cloudinaryResult.cleanup_error && (
                  <p className="text-amber-600 dark:text-amber-400">Cleanup note: {cloudinaryResult.cleanup_error}</p>
                )}
              </div>
            )}

            <div className="flex items-center gap-2 pt-1 mt-auto">
              <button
                onClick={() => cloudinaryMutation.mutate()}
                disabled={cloudinaryMutation.isPending}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
              >
                {cloudinaryMutation.isPending && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Test Connection
              </button>
              <span className="text-[11px] text-slate-500 dark:text-slate-400">
                Uploads and deletes a unique 1×1 PNG healthcheck asset.
              </span>
            </div>
          </section>

          {/* 4. Telegram Bot Reports */}
          <section className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex flex-col gap-4">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <Send className="w-5 h-5 text-blue-400 shrink-0" />
                <div>
                  <h2 className="text-base font-semibold">Telegram Bot Reports</h2>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Workspace-isolated notifications and scheduled daily summaries.
                  </p>
                </div>
              </div>
              <StatusLabel tone={tg.ready ? 'emerald' : tg.destination_configured ? 'amber' : 'slate'}>
                {tg.ready ? 'Ready' : tg.destination_configured ? 'Needs attention' : 'Destination missing'}
              </StatusLabel>
            </div>

            <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs border-y border-slate-200 dark:border-slate-800/70 py-3">
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Token source</span>
                <span className="font-mono text-[11px]">
                  {tg.token_source === 'server_default'
                    ? 'server_default (env)'
                    : tg.token_source === 'workspace_override'
                      ? 'workspace_override (encrypted)'
                      : 'missing'}
                </span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Destination</span>
                <span className="font-mono text-[11px]">
                  {tg.destination_configured ? tg.masked_destination : 'Not configured'}
                </span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Channel enabled</span>
                <span className="font-medium">{tg.enabled ? 'Yes' : 'No'}</span>
              </div>
              <div>
                <span className="text-slate-500 dark:text-slate-400 block">Daily report time</span>
                <span>{tg.daily_report_time_ist ? `${tg.daily_report_time_ist} IST` : '22:00 IST'}</span>
              </div>
            </div>

            {telegramChannelQuery.isError && (
              <div className="p-3 rounded-lg border border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300 text-xs">
                {telegramChannelQuery.error?.message ||
                  'Workspace owner or admin access is required to edit Telegram destination settings.'}
              </div>
            )}

            <form onSubmit={handleSaveTelegram} className="space-y-3 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="telegram-chat-id"
                    className="block text-[11px] font-medium text-slate-600 dark:text-slate-300 mb-1"
                  >
                    Telegram Chat ID
                  </label>
                  <input
                    id="telegram-chat-id"
                    type="text"
                    value={tgChatId}
                    onChange={(e) => {
                      setTgChatId(e.target.value);
                      setTgDirty(true);
                      setTelegramSaveFeedback(null);
                    }}
                    placeholder="-1001234567890 or @channel"
                    disabled={telegramChannelQuery.isError || telegramSaveMutation.isPending}
                    className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 disabled:opacity-50"
                  />
                </div>
                <div>
                  <label
                    htmlFor="telegram-report-time"
                    className="block text-[11px] font-medium text-slate-600 dark:text-slate-300 mb-1"
                  >
                    Daily report time (IST)
                  </label>
                  <input
                    id="telegram-report-time"
                    type="time"
                    value={tgReportTime}
                    onChange={(e) => {
                      setTgReportTime(e.target.value);
                      setTgDirty(true);
                      setTelegramSaveFeedback(null);
                    }}
                    disabled={telegramChannelQuery.isError || telegramSaveMutation.isPending}
                    className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 disabled:opacity-50"
                  />
                </div>
              </div>

              <div className="flex items-center justify-between gap-3 py-1">
                <div className="inline-flex items-center gap-2.5">
                  <button
                    id="telegram-enabled-toggle"
                    type="button"
                    role="switch"
                    aria-checked={tgEnabled}
                    disabled={telegramChannelQuery.isError || telegramSaveMutation.isPending}
                    onClick={() => {
                      setTgEnabled((prev) => !prev);
                      setTgDirty(true);
                      setTelegramSaveFeedback(null);
                    }}
                    className={`relative inline-flex h-5 w-9 shrink-0 rounded-full border border-transparent transition-colors disabled:opacity-50 ${
                      tgEnabled ? 'bg-emerald-600' : 'bg-slate-300 dark:bg-slate-700'
                    }`}
                  >
                    <span
                      className={`pointer-events-none inline-block h-4 w-4 rounded-full bg-white shadow transform transition-transform mt-0.5 ${
                        tgEnabled ? 'translate-x-4' : 'translate-x-0.5'
                      }`}
                    />
                  </button>
                  <label
                    htmlFor="telegram-enabled-toggle"
                    className="text-xs font-medium text-slate-700 dark:text-slate-200 cursor-pointer select-none"
                  >
                    Enable Telegram notifications
                  </label>
                </div>
                {tg.token_source === 'workspace_override' && (
                  <span className="text-[11px] text-slate-500 dark:text-slate-400">
                    Existing encrypted override preserved
                  </span>
                )}
              </div>

              {tgDirty && (
                <p className="text-[11px] text-amber-600 dark:text-amber-400">
                  Unsaved changes — click Save Configuration before sending a test message.
                </p>
              )}

              {telegramSaveFeedback && (
                <div
                  className={`p-3 rounded-lg border text-xs ${
                    telegramSaveFeedback.tone === 'emerald'
                      ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                      : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
                  }`}
                >
                  {telegramSaveFeedback.text}
                </div>
              )}

              {telegramResult && (
                <div
                  className={`p-3 rounded-lg border text-xs ${
                    telegramResult.ok
                      ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                      : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
                  }`}
                >
                  {telegramResult.message}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="submit"
                  disabled={telegramChannelQuery.isError || telegramSaveMutation.isPending}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                >
                  {telegramSaveMutation.isPending && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  Save Configuration
                </button>
                <button
                  type="button"
                  onClick={() => setTelegramConfirmOpen(true)}
                  disabled={!tg.ready || tgDirty || telegramMutation.isPending}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50"
                >
                  {telegramMutation.isPending ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Send className="w-3.5 h-3.5" />
                  )}
                  Send Test Message
                </button>
              </div>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Uses server-side <code className="font-mono">TELEGRAM_BOT_TOKEN</code> by default. Bot tokens are never sent to or shown in the browser.
              </p>
            </form>
          </section>

          {/* Infrastructure & AI Workers Readiness Cards */}
          <section className="lg:col-span-2 grid grid-cols-1 md:grid-cols-3 gap-5">
            <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <Cpu className="w-4 h-4 text-violet-500 shrink-0" />
                  <h3 className="text-sm font-semibold">Gemini AI</h3>
                </div>
                <StatusLabel tone="slate">Server-managed</StatusLabel>
              </div>
              <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                Draft generation and Tamil validation execute strictly server-side using Django{' '}
                <code className="font-mono text-[11px]">GEMINI_API_KEY</code>. Keys are never exposed to the browser.
              </p>
              <div className="pt-2 border-t border-slate-200 dark:border-slate-800/80 text-[11px] text-slate-500 dark:text-slate-400">
                Anti-fabrication rules enforced before approval
              </div>
            </div>

            <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <Workflow className="w-4 h-4 text-blue-500 shrink-0" />
                  <h3 className="text-sm font-semibold">GitHub Actions</h3>
                </div>
                <StatusLabel tone="emerald">Worker pipeline</StatusLabel>
              </div>
              <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                Executes Pillow/RAQM image renders and FFmpeg 1080×1920 H.264/AAC music-only Reel showcase jobs,
                then uploads verified assets to Cloudinary.
              </p>
              <div className="pt-2 border-t border-slate-200 dark:border-slate-800/80 text-[11px] text-slate-500 dark:text-slate-400">
                Workflows: image-render.yml · video-render.yml
              </div>
            </div>

            <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <Clock className="w-4 h-4 text-emerald-500 shrink-0" />
                  <h3 className="text-sm font-semibold">Cloudflare Scheduler</h3>
                </div>
                <StatusLabel tone="amber">Safeguarded</StatusLabel>
              </div>
              <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                Triggers periodic worker ticks and daily IST summary schedules. Automated live publishing stays
                locked while <code className="font-mono text-[11px]">DRY_RUN=true</code>.
              </p>
              <div className="pt-2 border-t border-slate-200 dark:border-slate-800/80 text-[11px] text-slate-500 dark:text-slate-400">
                Timezone: Asia/Kolkata (IST) · 22:00 summary
              </div>
            </div>
          </section>
        </div>
      )}

      {/* Explicit Confirmation Modal for Telegram Test Message */}
      {telegramConfirmOpen && tg && (
        <div
          className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
          onClick={() => setTelegramConfirmOpen(false)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-amber-500 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <h3 className="text-base font-semibold">Confirm Telegram Test Message</h3>
                <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">
                  Send a single non-promotional connectivity check for workspace{' '}
                  <strong>{data?.workspace_name || workspace.name}</strong> to destination{' '}
                  <code className="font-mono">{tg.masked_destination}</code>? No other workspace data will be included.
                </p>
              </div>
            </div>
            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                onClick={() => setTelegramConfirmOpen(false)}
                className="px-3.5 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                Cancel
              </button>
              <button
                onClick={() => telegramMutation.mutate()}
                disabled={telegramMutation.isPending}
                className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-60"
              >
                {telegramMutation.isPending && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                Confirm & Send
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

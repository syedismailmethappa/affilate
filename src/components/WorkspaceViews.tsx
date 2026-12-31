import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  Download,
  Lock,
  Pause,
  Printer,
  Server,
  Shield,
  ShieldCheck,
  Sliders,
  Upload,
  Users,
} from 'lucide-react';
import {
  AutomationJob,
  AutomationJobRecord,
  CommissionRecord,
  NotificationItem,
  Product,
  WorkspaceApiRecord,
  WorkspaceConfig,
} from '../types';
import { downloadCsvFile, formatCurrency } from '../lib/validators';
import {
  fetchAutomationJobs,
  fetchFreeTierStatus,
  fetchWorkspaceDetail,
  fetchWorkspaceProducts,
  probeDjangoBackend,
  updateFreeTierConfig,
  updateWorkspacePublishingControls,
  HealthProbeResult,
} from '../lib/api';
import { EmptyState, PageHeader, StatCard } from './ui';

interface AnalyticsProps {
  workspace: WorkspaceConfig;
  products?: Product[];
  jobs?: (AutomationJob | AutomationJobRecord)[];
  commissions: CommissionRecord[];
  localClicks: number;
  liveWorkspaceId?: string | null;
  onImportCommissions: (rows: CommissionRecord[]) => void;
}

export function AnalyticsView({
  workspace,
  products = [],
  jobs = [],
  commissions,
  localClicks,
  liveWorkspaceId,
  onImportCommissions,
}: AnalyticsProps) {
  const [importNote, setImportNote] = useState<string | null>(null);
  const [reportWindow, setReportWindow] = useState<'daily' | 'monthly'>('daily');
  const isLive = Boolean(liveWorkspaceId && workspace.apiBaseUrl);
  const isProd = workspace.dataMode === 'production' || isLive;

  const liveProductsQuery = useQuery({
    queryKey: ['workspace-products', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceProducts(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveJobsQuery = useQuery({
    queryKey: ['workspace-render-jobs', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchAutomationJobs(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const activeProducts = isLive ? (liveProductsQuery.data ?? []) : products;
  const activeJobs = isLive ? (liveJobsQuery.data ?? []) : jobs;

  const pending = commissions
    .filter((c) => c.status === 'pending')
    .reduce((a, b) => a + b.commissionAmount, 0);
  const approved = commissions
    .filter((c) => c.status === 'approved')
    .reduce((a, b) => a + b.commissionAmount, 0);

  const jobMetrics = useMemo(() => {
    const getStatus = (j: AutomationJob | AutomationJobRecord) => j.status;
    const getType = (j: AutomationJob | AutomationJobRecord) =>
      'job_type' in j ? j.job_type : j.jobType;

    const renderJobs = activeJobs.filter((j) => getType(j).includes('render'));
    const publishJobs = activeJobs.filter((j) => getType(j) === 'publish_post');
    const simulatedDryRunCount = publishJobs.filter(
      (j) =>
        'payload' in j &&
        getStatus(j) === 'completed' &&
        Boolean((j.payload as Record<string, unknown> | undefined)?.simulated)
    ).length;
    const livePublishedJobs = publishJobs.filter(
      (j) =>
        'payload' in j &&
        getStatus(j) === 'completed' &&
        Boolean((j.payload as Record<string, unknown> | undefined)?.published_to_meta)
    ).length;
    const calcRate = (list: typeof activeJobs) => {
      if (!list.length) return null;
      const done = list.filter((j) => getStatus(j) === 'completed').length;
      return Math.round((done / list.length) * 100);
    };

    const byStatus = ['completed', 'queued', 'running', 'failed', 'cancelled', 'awaiting_review'].map(
      (st) => ({
        status: st.replace(/_/g, ' '),
        count: activeJobs.filter((j) => getStatus(j) === st).length,
      })
    );

    return {
      renderRate: calcRate(renderJobs),
      renderTotal: renderJobs.length,
      publishRate: calcRate(publishJobs),
      publishTotal: publishJobs.length,
      simulatedDryRunCount,
      livePublishedJobs,
      byStatus: byStatus.filter((x) => x.count > 0),
    };
  }, [activeJobs]);

  const categoryBreakdown = useMemo(() => {
    const map = new Map<string, number>();
    activeProducts.forEach((p) => {
      const k = (p.category || 'other').replace(/_/g, ' ');
      map.set(k, (map.get(k) ?? 0) + 1);
    });
    return Array.from(map.entries()).map(([category, count]) => ({ category, count }));
  }, [activeProducts]);

  const handleExportSafeCsv = () => {
    downloadCsvFile(
      `affiliatepilot-${reportWindow}-report.csv`,
      ['Transaction ID', 'Network', 'Product', 'Order Value', 'Commission', 'Currency', 'Status', 'Date'],
      commissions.map((c) => [
        c.transactionId,
        c.networkName,
        c.productTitle,
        c.orderValue,
        c.commissionAmount,
        c.currency,
        c.status,
        c.date,
      ])
    );
  };

  const handleCommissionCsv = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    const lines = text.split(/\r?\n/).filter((l) => l.trim());
    if (lines.length < 2) {
      setImportNote('Upload a CSV with header and commission rows.');
      return;
    }
    const headers = lines[0].split(',').map((h) => h.trim().toLowerCase());
    if (!headers.includes('transaction_id') || !headers.includes('commission_amount') || !headers.includes('status')) {
      setImportNote('Required columns: transaction_id, commission_amount, status.');
      return;
    }
    const imported: CommissionRecord[] = [];
    for (let i = 1; i < lines.length; i += 1) {
      const cols = lines[i].split(',').map((c) => c.trim());
      const row: Record<string, string> = {};
      headers.forEach((h, idx) => { row[h] = cols[idx] ?? ''; });
      const amt = Number(row.commission_amount);
      if (!row.transaction_id || Number.isNaN(amt)) continue;
      imported.push({
        id: `imp-${Date.now()}-${i}`,
        transactionId: row.transaction_id,
        networkName: row.network_name || 'CSV Import',
        productTitle: row.product_title || 'Reported Transaction',
        orderValue: Number(row.order_value || 0),
        commissionAmount: amt,
        currency: row.currency || 'INR',
        status: (['pending', 'approved', 'rejected', 'reversed'].includes(row.status.toLowerCase())
          ? row.status.toLowerCase()
          : 'pending') as CommissionRecord['status'],
        date: row.date || new Date().toISOString().slice(0, 10),
      });
    }
    onImportCommissions(imported);
    setImportNote(`Imported ${imported.length} commission record(s).`);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Analytics & Reports"
        subtitle="Real workspace metrics separating outbound clicks from merchant-reported conversions. Unavailable integrations stay honestly empty."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center p-1 bg-slate-100 dark:bg-[#060D1A] rounded-lg">
              {(['daily', 'monthly'] as const).map((w) => (
                <button
                  key={w}
                  type="button"
                  onClick={() => setReportWindow(w)}
                  className={`px-3 py-1 text-xs font-medium capitalize rounded-md ${
                    reportWindow === w
                      ? 'bg-white dark:bg-[#0C1527] text-slate-900 dark:text-slate-100 shadow-sm'
                      : 'text-slate-500'
                  }`}
                >
                  {w}
                </button>
              ))}
            </div>
            <label className="cursor-pointer inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap">
              <Upload className="w-3.5 h-3.5" />
              Import CSV
              <input type="file" accept=".csv" onChange={handleCommissionCsv} className="hidden" />
            </label>
            <button onClick={handleExportSafeCsv} className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap">
              <Download className="w-3.5 h-3.5" />
              Export CSV
            </button>
            <button onClick={() => window.print()} className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg bg-emerald-600 text-white hover:bg-emerald-500 whitespace-nowrap">
              <Printer className="w-3.5 h-3.5" />
              Print Report
            </button>
          </div>
        }
      />

      {importNote && <p className="text-xs text-emerald-600 dark:text-emerald-400">{importNote}</p>}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard label="Local outbound clicks" value={localClicks} sub="Tracked storefront clicks" />
        <StatCard
          label="Rendering success rate"
          value={jobMetrics.renderRate === null ? 'No jobs' : `${jobMetrics.renderRate}%`}
          sub={`${jobMetrics.renderTotal} render job(s)`}
          tone="blue"
        />
        <StatCard
          label="Live / Simulated publishes"
          value={`${jobMetrics.livePublishedJobs} / ${jobMetrics.simulatedDryRunCount}`}
          sub={`${jobMetrics.publishTotal} publish job(s) · DRY_RUN separated`}
          tone="violet"
        />
        <StatCard
          label="Approved commissions"
          value={isProd && commissions.length === 0 ? 'Unavailable' : formatCurrency(approved)}
          sub={isProd && commissions.length === 0 ? 'Import merchant CSV' : `${formatCurrency(pending)} pending`}
          tone="emerald"
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <div>
            <h2 className="text-sm font-semibold">Automation Job Outcomes</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">Real job counts grouped by execution status.</p>
          </div>
          {jobMetrics.byStatus.length === 0 ? (
            <EmptyState
              title="No execution data yet"
              description="Run an image render, Reel showcase, or verification job to populate live success rates."
            />
          ) : (
            <div className="h-60">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={jobMetrics.byStatus}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.18)" />
                  <XAxis dataKey="status" tick={{ fontSize: 11, fill: '#94A3B8' }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#94A3B8' }} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#2563EB" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <div>
            <h2 className="text-sm font-semibold">Catalog Distribution by Category</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">Actual products stored in this workspace.</p>
          </div>
          {categoryBreakdown.length === 0 ? (
            <EmptyState
              title="No catalog products yet"
              description="Add verified products in Product Catalog or import a CSV to analyze category balance."
            />
          ) : (
            <div className="h-60">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={categoryBreakdown}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.18)" />
                  <XAxis dataKey="category" tick={{ fontSize: 11, fill: '#94A3B8' }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#94A3B8' }} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#10B981" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* Commission Ledger Table */}
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800/80 flex items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">Merchant-Reported Commissions</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">Instagram insights and affiliate payouts require live reporting API or CSV upload.</p>
          </div>
          <span className="text-xs font-mono tabular-nums text-slate-400">{commissions.length} record(s)</span>
        </div>
        {commissions.length === 0 ? (
          <div className="p-8">
            <EmptyState
              title="No commission records imported"
              description="Upload a merchant reporting CSV with columns transaction_id, commission_amount, and status to track verified payouts."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800/80">
                <tr>
                  <th className="text-left font-medium px-6 py-3">Transaction ID</th>
                  <th className="text-left font-medium px-4 py-3">Network</th>
                  <th className="text-left font-medium px-4 py-3">Status</th>
                  <th className="text-right font-medium px-4 py-3">Order value</th>
                  <th className="text-right font-medium px-6 py-3">Commission</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800/60">
                {commissions.map((rec) => (
                  <tr key={rec.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                    <td className="px-6 py-3.5 font-mono text-xs">{rec.transactionId}</td>
                    <td className="px-4 py-3.5 text-xs text-slate-500">{rec.networkName}</td>
                    <td className="px-4 py-3.5 text-xs capitalize">{rec.status}</td>
                    <td className="px-4 py-3.5 text-right font-mono tabular-nums">{formatCurrency(rec.orderValue, rec.currency)}</td>
                    <td className="px-6 py-3.5 text-right font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                      {formatCurrency(rec.commissionAmount, rec.currency)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export { IntegrationsView } from './IntegrationsView';

export function NotificationsView({
  notifications,
  onMarkAllRead,
  onMarkRead,
}: {
  notifications: NotificationItem[];
  onMarkAllRead: () => void;
  onMarkRead?: (id: string) => void;
}) {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Notifications"
        subtitle="Workspace-isolated operational alerts and daily Telegram delivery records."
        action={
          <button onClick={onMarkAllRead} className="px-3.5 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800">
            Mark all read
          </button>
        }
      />
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl divide-y divide-slate-200 dark:divide-slate-800/60">
        {notifications.length === 0 ? (
          <div className="p-8">
            <EmptyState title="All caught up" description="No workspace alerts or notifications have been logged." />
          </div>
        ) : (
          notifications.map((n) => (
            <div
              key={n.id}
              onClick={() => {
                if (!n.read && onMarkRead) onMarkRead(n.id);
              }}
              role={!n.read && onMarkRead ? 'button' : undefined}
              tabIndex={!n.read && onMarkRead ? 0 : undefined}
              onKeyDown={(e) => {
                if (!n.read && onMarkRead && (e.key === 'Enter' || e.key === ' ')) {
                  e.preventDefault();
                  onMarkRead(n.id);
                }
              }}
              className={`p-5 flex items-start justify-between gap-4 transition-colors ${
                !n.read ? 'bg-blue-500/[0.04] hover:bg-blue-500/[0.08] cursor-pointer' : ''
              }`}
            >
              <div className="flex gap-3">
                <Bell className={`w-4 h-4 mt-0.5 shrink-0 ${n.severity === 'error' ? 'text-rose-500' : n.severity === 'warning' ? 'text-amber-500' : 'text-emerald-500'}`} />
                <div>
                  <p className="text-sm font-semibold">{n.title}</p>
                  <p className="text-xs text-slate-600 dark:text-slate-400 mt-1">{n.message}</p>
                </div>
              </div>
              <span className="text-xs text-slate-400 whitespace-nowrap">{n.createdAt}</span>
            </div>
          ))
        )}
      </div>
    </div>
  );
}

type SettingsTab = 'profile' | 'security' | 'limits' | 'automation';

export function SettingsView({
  workspace,
  liveWorkspaceId,
  onUpdateWorkspace,
  onWorkspaceSynced,
  darkMode,
  onToggleDarkMode,
  signedInEmail,
  onNotify,
}: {
  workspace: WorkspaceConfig;
  liveWorkspaceId?: string | null;
  onUpdateWorkspace: (patch: Partial<WorkspaceConfig>) => void;
  onWorkspaceSynced?: (record: WorkspaceApiRecord) => void;
  darkMode: boolean;
  onToggleDarkMode: () => void;
  signedInEmail?: string | null;
  onNotify?: (msg: string) => void;
}) {
  const queryClient = useQueryClient();
  const isLive = Boolean(liveWorkspaceId && workspace.apiBaseUrl);
  const [tab, setTab] = useState<SettingsTab>('profile');
  const [probeResult, setProbeResult] = useState<HealthProbeResult | null>(null);
  const [probing, setProbing] = useState(false);

  const liveWorkspaceQuery = useQuery({
    queryKey: ['workspace-detail', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceDetail(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const wsRecord = liveWorkspaceQuery.data ?? null;
  const safeguards = wsRecord?.publishing_safeguards ?? workspace.publishingSafeguards ?? null;
  const role = wsRecord?.role ?? workspace.role ?? null;
  const isAdminOrOwner = role === 'owner' || role === 'admin';

  const freeTierQuery = useQuery({
    queryKey: ['free-tier-status', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchFreeTierStatus(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });
  const freeTier = freeTierQuery.data ?? null;

  const [draftPreviewMode, setDraftPreviewMode] = useState<boolean>(workspace.previewMode ?? true);
  const [draftAutomationEnabled, setDraftAutomationEnabled] = useState<boolean>(workspace.automationEnabled);
  const [draftGlobalPause, setDraftGlobalPause] = useState<boolean>(workspace.globalPause);
  const [confirmLiveControls, setConfirmLiveControls] = useState(false);
  const [savingControls, setSavingControls] = useState(false);
  const [savingFreeConfig, setSavingFreeConfig] = useState(false);
  const [controlError, setControlError] = useState<string | null>(null);
  const [controlNotice, setControlNotice] = useState<string | null>(null);
  const [pauseThresholdPct, setPauseThresholdPct] = useState<number>(85);
  const [autoPauseBeforeQuota, setAutoPauseBeforeQuota] = useState<boolean>(true);

  useEffect(() => {
    if (freeTier) {
      setPauseThresholdPct(freeTier.policy.pause_at_pct);
      setAutoPauseBeforeQuota(freeTier.policy.auto_pause_before_quota);
    }
  }, [freeTier?.policy.pause_at_pct, freeTier?.policy.auto_pause_before_quota]);

  useEffect(() => {
    if (wsRecord) {
      setDraftPreviewMode(wsRecord.preview_mode);
      setDraftAutomationEnabled(wsRecord.automation_enabled);
      setDraftGlobalPause(wsRecord.global_pause);
      setConfirmLiveControls(false);
    }
  }, [wsRecord?.preview_mode, wsRecord?.automation_enabled, wsRecord?.global_pause, wsRecord?.id]);

  const currentPreview = wsRecord ? wsRecord.preview_mode : Boolean(workspace.previewMode ?? true);
  const currentAutomation = wsRecord ? wsRecord.automation_enabled : Boolean(workspace.automationEnabled);
  const currentPause = wsRecord ? wsRecord.global_pause : Boolean(workspace.globalPause);

  const serverReady = safeguards
    ? !safeguards.server.dry_run &&
      safeguards.server.allow_live_publishing &&
      safeguards.server.enable_scheduled_live_publishing &&
      safeguards.server.automation_enabled
    : false;

  const hasControlChanges =
    draftPreviewMode !== currentPreview ||
    draftAutomationEnabled !== currentAutomation ||
    draftGlobalPause !== currentPause;

  const wouldEnableLive = !draftPreviewMode && draftAutomationEnabled && !draftGlobalPause;
  const wasLiveReady = !currentPreview && currentAutomation && !currentPause;
  const needsLiveConfirmation = wouldEnableLive && !wasLiveReady;

  const savePublishingControls = async (overridePayload?: {
    preview_mode?: boolean;
    automation_enabled?: boolean;
    global_pause?: boolean;
    confirm_live_controls?: boolean;
  }) => {
    if (!isLive || !liveWorkspaceId) {
      setControlError('Sign in to a Django workspace in Integrations to persist publishing controls.');
      return;
    }
    setControlError(null);
    setControlNotice(null);
    setSavingControls(true);
    try {
      const payload = overridePayload ?? {
        preview_mode: draftPreviewMode,
        automation_enabled: draftAutomationEnabled,
        global_pause: draftGlobalPause,
        confirm_live_controls: needsLiveConfirmation ? confirmLiveControls : false,
      };
      const updated = await updateWorkspacePublishingControls(
        workspace.apiBaseUrl,
        liveWorkspaceId,
        payload
      );
      queryClient.setQueryData(['workspace-detail', workspace.apiBaseUrl, liveWorkspaceId], updated);
      await queryClient.invalidateQueries({ queryKey: ['integrations-status'] });
      onWorkspaceSynced?.(updated);
      setConfirmLiveControls(false);
      const msg = updated.publishing_safeguards.live_publishing_allowed
        ? 'Publishing controls saved. Explicit live scheduling is now permitted.'
        : 'Publishing controls saved. Workspace remains safely gated to DRY_RUN.';
      setControlNotice(msg);
      onNotify?.(msg);
    } catch (err) {
      setControlError(err instanceof Error ? err.message : 'Unable to save publishing controls.');
    } finally {
      setSavingControls(false);
    }
  };

  const saveFreeModeConfig = async () => {
    if (!isLive || !liveWorkspaceId) {
      setControlError('Sign in to a Django workspace in Integrations to persist free-mode quota guard settings.');
      return;
    }
    setControlError(null);
    setControlNotice(null);
    setSavingFreeConfig(true);
    try {
      const updated = await updateFreeTierConfig(workspace.apiBaseUrl, {
        workspace: liveWorkspaceId,
        auto_pause_before_quota: autoPauseBeforeQuota,
        pause_at_pct: Math.max(50, Math.min(95, Number(pauseThresholdPct) || 85)),
      });
      queryClient.setQueryData(['free-tier-status', workspace.apiBaseUrl, liveWorkspaceId], updated);
      await queryClient.invalidateQueries({ queryKey: ['daily-campaign'] });
      const msg = `Free-tier quota guard saved (auto-pause=${updated.policy.auto_pause_before_quota ? 'ON' : 'OFF'} at ${updated.policy.pause_at_pct}%, budget ₹0/mo).`;
      setControlNotice(msg);
      onNotify?.(msg);
    } catch (err) {
      setControlError(err instanceof Error ? err.message : 'Unable to save free-tier quota guard settings.');
    } finally {
      setSavingFreeConfig(false);
    }
  };

  const testBackend = async () => {
    setProbing(true);
    const result = await probeDjangoBackend(workspace.apiBaseUrl);
    setProbeResult(result);
    setProbing(false);
    onNotify?.(result.reachable ? 'Django API connection verified.' : 'Django API unreachable.');
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings & Account"
        subtitle="Workspace profile, brand kit, security safeguards, team RBAC, publishing quotas, and Django backend connectivity."
      />

      <div className="flex flex-wrap gap-1 p-1 bg-slate-100 dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl w-fit">
        {([
          ['profile', 'Workspace & Brand', Sliders],
          ['security', 'Security & Team', Users],
          ['limits', 'Limits & AI', Shield],
          ['automation', 'Backend & Mode', Server],
        ] as const).map(([key, label, Icon]) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={`inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-lg transition-colors whitespace-nowrap ${
              tab === key
                ? 'bg-white dark:bg-[#16223A] text-slate-900 dark:text-slate-100 shadow-sm'
                : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
            }`}
          >
            <Icon className="w-3.5 h-3.5" />
            {label}
          </button>
        ))}
      </div>

      {tab === 'profile' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <h2 className="text-base font-semibold">Workspace & Storefront Brand Kit</h2>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Storefront name</label>
              <input
                value={workspace.brandKit.storeName}
                onChange={(e) => onUpdateWorkspace({ brandKit: { ...workspace.brandKit, storeName: e.target.value } })}
                className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Tagline</label>
              <input
                value={workspace.brandKit.tagline}
                onChange={(e) => onUpdateWorkspace({ brandKit: { ...workspace.brandKit, tagline: e.target.value } })}
                className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div className="grid grid-cols-2 gap-4">
              <div>
                <label className="block text-xs text-slate-500 mb-1">Primary brand accent</label>
                <input
                  type="color"
                  value={workspace.brandKit.primaryColor || '#10B981'}
                  onChange={(e) => onUpdateWorkspace({ brandKit: { ...workspace.brandKit, primaryColor: e.target.value } })}
                  className="h-9 w-full rounded border border-slate-300 dark:border-slate-700 bg-transparent cursor-pointer"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-500 mb-1">Default appearance</label>
                <button
                  type="button"
                  onClick={onToggleDarkMode}
                  className="w-full h-9 px-3 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  {darkMode ? 'Dark Mode Active' : 'Light Mode Active'}
                </button>
              </div>
            </div>
          </div>

          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <h2 className="text-base font-semibold">Mandatory Affiliate Disclosures</h2>
            <div>
              <label className="block text-xs text-slate-500 mb-1">English disclosure</label>
              <textarea
                rows={3}
                value={workspace.disclosureEn}
                onChange={(e) => onUpdateWorkspace({ disclosureEn: e.target.value })}
                className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Tamil disclosure (தமிழ்)</label>
              <textarea
                rows={3}
                value={workspace.disclosureTa}
                onChange={(e) => onUpdateWorkspace({ disclosureTa: e.target.value })}
                className="w-full px-3 py-2 text-xs font-tamil rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
          </div>
        </div>
      )}

      {tab === 'security' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <div className="flex items-center gap-2">
              <Lock className="w-4 h-4 text-emerald-500" />
              <h2 className="text-base font-semibold">Account Session & Encryption</h2>
            </div>
            <div className="space-y-2 text-xs text-slate-600 dark:text-slate-400">
              <p>Signed-in session: <span className="font-mono text-slate-900 dark:text-slate-100">{signedInEmail || 'Preview mode (not signed in)'}</span></p>
              <p>Authentication: Short-lived JWT with workspace-scoped queries.</p>
              <p>Secrets protection: OAuth tokens and affiliate API keys remain Fernet-encrypted on Django.</p>
            </div>
          </div>

          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-3">
            <h2 className="text-base font-semibold">Workspace RBAC Permissions</h2>
            <table className="w-full text-xs">
              <thead className="text-slate-500 border-b border-slate-200 dark:border-slate-800">
                <tr>
                  <th className="text-left py-2">Role</th>
                  <th className="text-left py-2">Allowed actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800/60">
                <tr><td className="py-2 font-semibold">Owner / Admin</td><td className="py-2 text-slate-500">Integrations, Telegram config, team, approvals, publishing controls</td></tr>
                <tr><td className="py-2 font-semibold">Editor</td><td className="py-2 text-slate-500">Products, drafts, renders, queue retry/cancel/reconcile</td></tr>
                <tr><td className="py-2 font-semibold">Viewer</td><td className="py-2 text-slate-500">Read-only access to catalog, queue, and reports</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'limits' && (
        <div className="space-y-6">
          {/* Owner/Admin Workspace Publishing Controls */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold inline-flex items-center gap-2">
                  {safeguards?.live_publishing_allowed ? (
                    <ShieldCheck className="w-4 h-4 text-emerald-500" />
                  ) : (
                    <Shield className="w-4 h-4 text-amber-500" />
                  )}
                  Workspace Publishing Controls (Owner / Admin)
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">
                  Persisted directly in Django. Changing these controls never converts existing DRY_RUN jobs into live jobs or auto-resumes paused publishing.
                </p>
              </div>
              {isLive && isAdminOrOwner && (
                <button
                  type="button"
                  disabled={savingControls || currentPause}
                  onClick={() => savePublishingControls({ global_pause: true })}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg border border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300 hover:bg-amber-500/20 disabled:opacity-50"
                >
                  <Pause className="w-3.5 h-3.5" />
                  {currentPause ? 'Paused' : 'Pause Now'}
                </button>
              )}
            </div>

            {!isLive ? (
              <div className="p-3 rounded-lg border border-amber-500/25 bg-amber-500/10 text-xs text-amber-800 dark:text-amber-300">
                Sign in to a Django workspace in Integrations to manage persisted publishing controls.
              </div>
            ) : !isAdminOrOwner ? (
              <div className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-[#060D1A] text-xs text-slate-500">
                Read-only view ({role || 'viewer'}). Owner or admin role is required to change preview mode, workspace automation, or global pause.
              </div>
            ) : null}

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
              <label className="flex items-start justify-between gap-3 p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] cursor-pointer">
                <div className="space-y-1">
                  <span className="font-semibold text-slate-900 dark:text-slate-100 block">
                    Preview mode
                  </span>
                  <span className="text-[11px] text-slate-500 dark:text-slate-400 block">
                    When ON, live publishing is blocked even if server flags are open.
                  </span>
                  <span className={`font-mono font-semibold text-[11px] ${draftPreviewMode ? 'text-amber-600 dark:text-amber-400' : 'text-emerald-600 dark:text-emerald-400'}`}>
                    {draftPreviewMode ? 'true (safe)' : 'false'}
                  </span>
                </div>
                <input
                  type="checkbox"
                  disabled={!isLive || !isAdminOrOwner || savingControls}
                  checked={draftPreviewMode}
                  onChange={(e) => {
                    setDraftPreviewMode(e.target.checked);
                    setConfirmLiveControls(false);
                  }}
                  className="w-4 h-4 mt-0.5 accent-amber-500"
                />
              </label>

              <label className="flex items-start justify-between gap-3 p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] cursor-pointer">
                <div className="space-y-1">
                  <span className="font-semibold text-slate-900 dark:text-slate-100 block">
                    Workspace automation
                  </span>
                  <span className="text-[11px] text-slate-500 dark:text-slate-400 block">
                    Enables scheduled execution when global pause is also off.
                  </span>
                  <span className={`font-mono font-semibold text-[11px] ${draftAutomationEnabled ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}`}>
                    {draftAutomationEnabled ? 'true' : 'false (safe)'}
                  </span>
                </div>
                <input
                  type="checkbox"
                  disabled={!isLive || !isAdminOrOwner || savingControls}
                  checked={draftAutomationEnabled}
                  onChange={(e) => {
                    setDraftAutomationEnabled(e.target.checked);
                    setConfirmLiveControls(false);
                  }}
                  className="w-4 h-4 mt-0.5 accent-emerald-600"
                />
              </label>

              <label className="flex items-start justify-between gap-3 p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] cursor-pointer">
                <div className="space-y-1">
                  <span className="font-semibold text-slate-900 dark:text-slate-100 block">
                    Global pause
                  </span>
                  <span className="text-[11px] text-slate-500 dark:text-slate-400 block">
                    Halts scheduled queue execution. Manual dry-runs still work while paused.
                  </span>
                  <span className={`font-mono font-semibold text-[11px] ${draftGlobalPause ? 'text-amber-600 dark:text-amber-400' : 'text-emerald-600 dark:text-emerald-400'}`}>
                    {draftGlobalPause ? 'true (paused)' : 'false (resumed)'}
                  </span>
                </div>
                <input
                  type="checkbox"
                  disabled={!isLive || !isAdminOrOwner || savingControls}
                  checked={draftGlobalPause}
                  onChange={(e) => {
                    setDraftGlobalPause(e.target.checked);
                    setConfirmLiveControls(false);
                  }}
                  className="w-4 h-4 mt-0.5 accent-amber-500"
                />
              </label>
            </div>

            {needsLiveConfirmation && (
              <div className="p-3.5 rounded-xl border border-rose-500/30 bg-rose-500/10 space-y-2 text-xs text-rose-800 dark:text-rose-200">
                <p className="font-semibold inline-flex items-center gap-1.5">
                  <AlertTriangle className="w-4 h-4 shrink-0" />
                  Confirm enabling live publishing readiness
                </p>
                {!serverReady ? (
                  <p>
                    Server environment safeguards currently block live publishing ({safeguards?.blockers.join(' ')}).
                    Save in a paused or preview state until server gates allow live publishing.
                  </p>
                ) : (
                  <label className="flex items-start gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={confirmLiveControls}
                      onChange={(e) => setConfirmLiveControls(e.target.checked)}
                      className="mt-0.5 accent-rose-600"
                    />
                    <span>
                      I confirm disabling preview mode, enabling workspace automation, and resuming this workspace.
                      New schedules will still default to <b>DRY_RUN</b> unless explicitly confirmed as live.
                    </span>
                  </label>
                )}
              </div>
            )}

            {controlError && (
              <div className="p-3 rounded-lg border border-rose-500/30 bg-rose-500/10 text-xs text-rose-700 dark:text-rose-300">
                {controlError}
              </div>
            )}
            {controlNotice && (
              <div className="p-3 rounded-lg border border-emerald-500/30 bg-emerald-500/10 text-xs text-emerald-700 dark:text-emerald-300">
                {controlNotice}
              </div>
            )}

            {isLive && isAdminOrOwner && (
              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400">
                  Effective mode:{' '}
                  <b className={safeguards?.live_publishing_allowed ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}>
                    {safeguards?.live_publishing_allowed ? 'live_permitted' : 'dry_run_only'}
                  </b>
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={!hasControlChanges || savingControls}
                    onClick={() => {
                      setDraftPreviewMode(currentPreview);
                      setDraftAutomationEnabled(currentAutomation);
                      setDraftGlobalPause(currentPause);
                      setConfirmLiveControls(false);
                      setControlError(null);
                    }}
                    className="px-3.5 py-2 text-xs rounded-lg border border-slate-300 dark:border-slate-700 disabled:opacity-45"
                  >
                    Reset
                  </button>
                  <button
                    type="button"
                    disabled={
                      !hasControlChanges ||
                      savingControls ||
                      (needsLiveConfirmation && (!confirmLiveControls || !serverReady))
                    }
                    onClick={() => savePublishingControls()}
                    className={`px-4 py-2 text-xs font-semibold rounded-lg text-white disabled:opacity-50 ${
                      needsLiveConfirmation ? 'bg-rose-600 hover:bg-rose-500' : 'bg-emerald-600 hover:bg-emerald-500'
                    }`}
                  >
                    {savingControls ? 'Saving...' : 'Save Publishing Controls'}
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
              <h2 className="text-base font-semibold">Daily Publishing Quotas & AI Defaults</h2>
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs text-slate-500 mb-1">Max images / day</label>
                  <input
                    type="number"
                    min={0}
                    max={6}
                    value={workspace.maxImagesPerDay}
                    onChange={(e) => onUpdateWorkspace({ maxImagesPerDay: Math.max(0, Math.min(6, Number(e.target.value))) })}
                    className="w-full px-3 py-2 text-sm font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                  />
                </div>
                <div>
                  <label className="block text-xs text-slate-500 mb-1">Max Reels / day</label>
                  <input
                    type="number"
                    min={0}
                    max={2}
                    value={workspace.maxReelsPerDay}
                    onChange={(e) => onUpdateWorkspace({ maxReelsPerDay: Math.max(0, Math.min(2, Number(e.target.value))) })}
                    className="w-full px-3 py-2 text-sm font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                  />
                </div>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Music-only Reels remain the default with zero TTS API calls unless narration mode is explicitly enabled per Reel.
              </p>
            </div>

            <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-3">
              <h2 className="text-base font-semibold">Effective Server Safeguards (Live from Django)</h2>
              <ul className="space-y-2 text-xs font-mono">
                <li className="flex justify-between">
                  <span>DRY_RUN</span>
                  <span className={safeguards ? (safeguards.server.dry_run ? 'text-amber-600 dark:text-amber-400' : 'text-emerald-600 dark:text-emerald-400') : 'text-slate-400'}>
                    {safeguards ? String(safeguards.server.dry_run) : String(workspace.dryRun)}
                  </span>
                </li>
                <li className="flex justify-between">
                  <span>ALLOW_LIVE_PUBLISHING</span>
                  <span className={safeguards ? (safeguards.server.allow_live_publishing ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400') : 'text-slate-400'}>
                    {safeguards ? String(safeguards.server.allow_live_publishing) : String(workspace.allowLivePublishing)}
                  </span>
                </li>
                <li className="flex justify-between">
                  <span>ENABLE_SCHEDULED_LIVE_PUBLISHING</span>
                  <span className={safeguards ? (safeguards.server.enable_scheduled_live_publishing ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400') : 'text-slate-400'}>
                    {safeguards ? String(safeguards.server.enable_scheduled_live_publishing) : String(workspace.scheduledLivePublishing)}
                  </span>
                </li>
                <li className="flex justify-between">
                  <span>AUTOMATION_ENABLED</span>
                  <span className={safeguards ? (safeguards.server.automation_enabled ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400') : 'text-slate-400'}>
                    {safeguards ? String(safeguards.server.automation_enabled) : String(Boolean(workspace.serverAutomationEnabled))}
                  </span>
                </li>
              </ul>
              <p className="text-[11px] text-slate-500 dark:text-slate-400 pt-1">
                {safeguards
                  ? safeguards.live_publishing_allowed
                    ? 'All server and workspace gates permit explicit live scheduling.'
                    : `Blockers: ${safeguards.blockers.join(' ')}`
                  : 'Connect to Django to read real server safeguards; safe defaults remain active.'}
              </p>
            </div>
          </div>

          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Lock className="w-4 h-4 text-emerald-500" />
                <h2 className="text-base font-semibold">Strict Free Mode & Zero-Cost Guardrails</h2>
              </div>
              <span className="text-xs font-mono px-2.5 py-1 rounded bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border border-emerald-500/20">
                Budget: ₹{freeTier?.policy.monthly_paid_api_budget_inr ?? 0} / mo
              </span>
            </div>

            <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
              <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800">
                <p className="text-slate-500 dark:text-slate-400">Video Animation</p>
                <p className="font-semibold text-slate-900 dark:text-slate-100 mt-0.5">FFmpeg Only</p>
              </div>
              <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800">
                <p className="text-slate-500 dark:text-slate-400">Paid AI Video</p>
                <p className="font-semibold text-amber-600 dark:text-amber-400 mt-0.5">Disabled</p>
              </div>
              <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800">
                <p className="text-slate-500 dark:text-slate-400">Gemini Text Model</p>
                <p className="font-mono font-semibold text-slate-900 dark:text-slate-100 mt-0.5">
                  {freeTier?.policy.gemini_text_model || 'gemini-helium'}
                </p>
              </div>
              <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800">
                <p className="text-slate-500 dark:text-slate-400">Paid Integrations</p>
                <p className="font-semibold text-slate-900 dark:text-slate-100 mt-0.5">Optional · Off by default</p>
              </div>
            </div>

            <div className="grid sm:grid-cols-2 gap-4 pt-1 items-end">
              <label className="flex items-center justify-between gap-3 p-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A]/70 cursor-pointer">
                <div>
                  <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
                    Auto-pause before free quota limit
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Halts FFmpeg dispatch, Gemini calls, and campaign prep before hitting GitHub Actions / Cloudinary / Gemini free caps.
                  </p>
                </div>
                <input
                  type="checkbox"
                  checked={autoPauseBeforeQuota}
                  disabled={!isAdminOrOwner}
                  onChange={(e) => setAutoPauseBeforeQuota(e.target.checked)}
                  className="h-4 w-4 accent-emerald-600 shrink-0"
                />
              </label>

              <div className="flex flex-wrap items-end gap-3">
                <div className="flex-1 min-w-[160px]">
                  <label className="block text-xs text-slate-500 mb-1">Auto-pause threshold (%)</label>
                  <input
                    type="number"
                    min={50}
                    max={95}
                    value={pauseThresholdPct}
                    disabled={!isAdminOrOwner}
                    onChange={(e) => setPauseThresholdPct(Math.max(50, Math.min(95, Number(e.target.value) || 85)))}
                    className="w-full px-3 py-2 text-sm font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                  />
                </div>
                <button
                  type="button"
                  onClick={saveFreeModeConfig}
                  disabled={!isLive || !isAdminOrOwner || savingFreeConfig}
                  className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                >
                  {savingFreeConfig ? 'Saving...' : 'Save Quota Guard'}
                </button>
              </div>
            </div>

            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              Billing activation and paid subscriptions remain permanently disabled in Strict Free Mode. Unavailable external research sources are reported instead of fabricating trending products.
            </p>
          </div>
        </div>
      )}

      {tab === 'automation' && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4 max-w-2xl">
          <div className="flex items-center gap-2">
            <Server className="w-4 h-4 text-blue-500" />
            <h2 className="text-base font-semibold">Django Backend Connection</h2>
          </div>
          <div>
            <label className="block text-xs text-slate-500 mb-1">API Base URL</label>
            <input
              value={workspace.apiBaseUrl}
              onChange={(e) => onUpdateWorkspace({ apiBaseUrl: e.target.value })}
              className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <button onClick={testBackend} disabled={probing} className="px-4 py-2 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-60">
              {probing ? 'Checking...' : 'Test Connection'}
            </button>
            <button
              onClick={() =>
                onUpdateWorkspace({ dataMode: workspace.dataMode === 'preview' ? 'production' : 'preview' })
              }
              className="px-4 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700"
            >
              Mode: {workspace.dataMode === 'preview' ? 'Preview Fixtures' : 'Production Live'}
            </button>
          </div>
          {probeResult && (
            <div className={`text-xs p-3 rounded-lg border ${probeResult.reachable ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' : 'border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300'}`}>
              {probeResult.reachable ? (
                <span className="inline-flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5" /> Connected to Django API ({probeResult.status})
                </span>
              ) : (
                <span>Backend not reachable in current environment ({probeResult.error}). Preview mode remains active.</span>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

import { useState } from 'react';
import { Bell, CheckCircle2, Download, Printer, Server, Upload } from 'lucide-react';
import { CommissionRecord, NotificationItem, WorkspaceConfig } from '../types';
import { downloadCsvFile, formatCurrency } from '../lib/validators';
import { probeDjangoBackend, HealthProbeResult } from '../lib/api';
import { PageHeader, StatCard } from './ui';

interface AnalyticsProps {
  workspace: WorkspaceConfig;
  commissions: CommissionRecord[];
  localClicks: number;
  onImportCommissions: (rows: CommissionRecord[]) => void;
}

export function AnalyticsView({ workspace, commissions, localClicks, onImportCommissions }: AnalyticsProps) {
  const [importNote, setImportNote] = useState<string | null>(null);
  const isProd = workspace.dataMode === 'production';

  const pending = commissions.filter((c) => c.status === 'pending').reduce((a, b) => a + b.commissionAmount, 0);
  const approved = commissions.filter((c) => c.status === 'approved').reduce((a, b) => a + b.commissionAmount, 0);

  const handleExportSafeCsv = () => {
    downloadCsvFile(
      'affiliatepilot-commissions.csv',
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
        subtitle="Distinguishes locally measured outbound clicks from merchant-reported conversions and commissions."
        action={
          <div className="flex items-center gap-2">
            <label className="cursor-pointer inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap">
              <Upload className="w-3.5 h-3.5" />
              Import CSV
              <input type="file" accept=".csv" onChange={handleCommissionCsv} className="hidden" />
            </label>
            <button onClick={handleExportSafeCsv} className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap">
              <Download className="w-3.5 h-3.5" />
              Safe CSV
            </button>
            <button onClick={() => window.print()} className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg bg-emerald-600 text-white hover:bg-emerald-500 whitespace-nowrap">
              <Printer className="w-3.5 h-3.5" />
              PDF Report
            </button>
          </div>
        }
      />

      {importNote && <p className="text-xs text-emerald-600 dark:text-emerald-400">{importNote}</p>}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <StatCard label="Local outbound clicks" value={localClicks} subtext="Never counted as purchases" />
        <StatCard label="Merchant reported clicks" value={isProd ? 'Unavailable' : 42} subtext="From reporting API/CSV" />
        <StatCard label="Pending commissions" value={isProd ? 'Unavailable' : formatCurrency(pending)} tone="amber" />
        <StatCard label="Approved commissions" value={isProd ? 'Unavailable' : formatCurrency(approved)} tone="emerald" />
      </div>

      <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden">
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
      </div>
    </div>
  );
}

export function IntegrationsView({ workspace }: { workspace: WorkspaceConfig }) {
  const items = [
    {
      name: 'Instagram Professional Account',
      status: 'OAuth setup required',
      detail: 'Uses Meta Unified Login / Facebook Login with INSTAGRAM_CONFIG_ID, single-use state validation, and safe token replacement.',
    },
    {
      name: 'Facebook Pages',
      status: 'OAuth setup required',
      detail: 'Requires official Meta app review for pages_manage_posts and pages_read_engagement permissions.',
    },
    {
      name: 'Cloudinary Media Storage',
      status: 'Env vars required',
      detail: 'Configure CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, and CLOUDINARY_API_SECRET on Render and GitHub Actions.',
    },
    {
      name: 'Telegram Bot Reports',
      status: workspace.telegramChatId ? 'Chat ID configured' : 'Optional',
      detail: `Daily summary scheduled for ${workspace.telegramDailyReportTime} IST with strict workspace isolation.`,
    },
  ];
  return (
    <div className="space-y-6">
      <PageHeader
        title="Integrations"
        subtitle="Official APIs and OAuth workflows only. No password-based browser bots or exposed raw tokens."
      />
      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        {items.map((item) => (
          <div key={item.name} className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-2">
            <div className="flex items-center justify-between gap-3">
              <h2 className="text-base font-semibold">{item.name}</h2>
              <span className="text-xs text-amber-600 dark:text-amber-400 whitespace-nowrap">{item.status}</span>
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed">{item.detail}</p>
          </div>
        ))}
      </div>
    </div>
  );
}

export function NotificationsView({
  notifications,
  onMarkAllRead,
}: {
  notifications: NotificationItem[];
  onMarkAllRead: () => void;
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
        {notifications.map((n) => (
          <div key={n.id} className={`p-5 flex items-start justify-between gap-4 ${!n.read ? 'bg-blue-500/[0.04]' : ''}`}>
            <div className="flex gap-3">
              <Bell className={`w-4 h-4 mt-0.5 shrink-0 ${n.severity === 'error' ? 'text-rose-500' : n.severity === 'warning' ? 'text-amber-500' : 'text-emerald-500'}`} />
              <div>
                <p className="text-sm font-semibold">{n.title}</p>
                <p className="text-xs text-slate-600 dark:text-slate-400 mt-1">{n.message}</p>
              </div>
            </div>
            <span className="text-xs text-slate-400 whitespace-nowrap">{n.createdAt}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function SettingsView({
  workspace,
  onUpdateWorkspace,
  darkMode,
  onToggleDarkMode,
}: {
  workspace: WorkspaceConfig;
  onUpdateWorkspace: (patch: Partial<WorkspaceConfig>) => void;
  darkMode: boolean;
  onToggleDarkMode: () => void;
}) {
  const [probeResult, setProbeResult] = useState<HealthProbeResult | null>(null);
  const [probing, setProbing] = useState(false);

  const testBackend = async () => {
    setProbing(true);
    const result = await probeDjangoBackend(workspace.apiBaseUrl);
    setProbeResult(result);
    setProbing(false);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        subtitle="Workspace branding, data-mode separation, theme preference, and Django API connectivity."
      />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <h2 className="text-base font-semibold">Workspace & Storefront Branding</h2>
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
          <div className="flex items-center justify-between pt-2 border-t border-slate-200 dark:border-slate-800/80">
            <span className="text-sm">Appearance theme</span>
            <button onClick={onToggleDarkMode} className="px-3.5 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700">
              Switch to {darkMode ? 'Light' : 'Dark'} Mode
            </button>
          </div>
        </div>

        <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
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
          <div className="flex items-center gap-2.5">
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
      </div>
    </div>
  );
}

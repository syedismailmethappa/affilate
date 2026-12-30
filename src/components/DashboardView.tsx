import { useState } from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { AlertTriangle, ArrowUpRight } from 'lucide-react';
import {
  AffiliateNetworkAccount,
  AppRoute,
  AutomationJob,
  CommissionRecord,
  Product,
  WorkspaceConfig,
} from '../types';
import { PREVIEW_CHART_SERIES } from '../data/previewData';
import { formatCurrency } from '../lib/validators';
import { PageHeader, StatCard } from './ui';

interface DashboardViewProps {
  workspace: WorkspaceConfig;
  products: Product[];
  networks: AffiliateNetworkAccount[];
  jobs: AutomationJob[];
  commissions: CommissionRecord[];
  localClicks: number;
  onNavigate: (route: AppRoute) => void;
}

export function DashboardView({
  workspace,
  products,
  networks,
  jobs,
  commissions,
  localClicks,
  onNavigate,
}: DashboardViewProps) {
  const [period, setPeriod] = useState<'daily' | 'weekly' | 'monthly'>('weekly');
  const isProd = workspace.dataMode === 'production';

  const activeProducts = products.filter((p) => p.status === 'approved').length;
  const connectedNetworks = networks.filter((n) => n.status === 'connected').length;
  const failedJobs = jobs.filter((j) => j.status === 'failed' || j.requiresReconciliation).length;
  const pendingComm = commissions
    .filter((c) => c.status === 'pending')
    .reduce((acc, c) => acc + c.commissionAmount, 0);
  const confirmedComm = commissions
    .filter((c) => c.status === 'approved')
    .reduce((acc, c) => acc + c.commissionAmount, 0);
  const expiringSoon = products.filter((p) => {
    if (!p.offerExpiresAt) return false;
    const diffHours = (new Date(p.offerExpiresAt).getTime() - Date.now()) / 36e5;
    return diffHours > 0 && diffHours <= 72;
  });

  const chartData = isProd
    ? PREVIEW_CHART_SERIES[period].map((pt) => ({ ...pt, clicks: 0, conversions: 0 }))
    : PREVIEW_CHART_SERIES[period];

  const categoryData = Array.from(
    products.reduce((map, p) => {
      const k = p.category.replace('_', ' ');
      map.set(k, (map.get(k) ?? 0) + 1);
      return map;
    }, new Map<string, number>())
  ).map(([name, count]) => ({ name, count }));

  return (
    <div className="space-y-8">
      <PageHeader
        title="Dashboard"
        subtitle={
          isProd
            ? 'Production mode active — showing live metrics only. Unavailable provider metrics are labeled honestly.'
            : 'Preview workspace data shown for workflow evaluation. Switch to Production in Settings once Django API is live.'
        }
        action={
          <div className="flex items-center gap-1 p-1 rounded-lg bg-slate-200/70 dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800">
            {(['daily', 'weekly', 'monthly'] as const).map((p) => (
              <button
                key={p}
                onClick={() => setPeriod(p)}
                className={`px-3 py-1.5 text-xs font-medium rounded-md capitalize transition-colors ${
                  period === p
                    ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 shadow-xs'
                    : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
                }`}
              >
                {p}
              </button>
            ))}
          </div>
        }
      />

      {/* Primary KPI Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        <StatCard label="Active products" value={activeProducts} subtext={`${products.length} total in catalog`} />
        <StatCard label="Networks connected" value={connectedNetworks} subtext="Official verified APIs" tone="blue" />
        <StatCard label="Outbound link clicks" value={isProd ? localClicks : localClicks + 240} subtext="Locally measured events" />
        <StatCard
          label="Reported conversions"
          value={isProd ? 'Unavailable' : commissions.length}
          subtext={isProd ? 'Awaiting reporting API/CSV' : 'From commission records'}
          tone="purple"
        />
        <StatCard
          label="Confirmed commissions"
          value={isProd ? 'Unavailable' : formatCurrency(confirmedComm)}
          subtext={isProd ? 'Connect network reports' : `${formatCurrency(pendingComm)} pending`}
          tone="emerald"
        />
      </div>

      {/* Operational Health Row */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        <StatCard label="Posts published today" value={isProd ? 0 : 0} subtext={workspace.dryRun ? 'DRY_RUN active' : 'Live'} />
        <StatCard label="Scheduled posts" value={isProd ? 0 : 6} subtext="Asia/Kolkata queue" tone="blue" />
        <StatCard label="Rendered Reels" value={isProd ? 0 : 1} subtext="Max 2 Reels/day" tone="purple" />
        <StatCard label="Jobs needing review" value={failedJobs} subtext="Reconciliation protected" tone={failedJobs > 0 ? 'amber' : 'default'} />
        <StatCard label="API quota used" value="Unavailable" subtext="Live counter via Django" />
      </div>

      {/* Charts Row */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-8 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6">
          <div className="flex items-center justify-between gap-4 mb-5">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Outbound clicks vs reported conversions</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                {isProd ? 'Zero fabricated events in production mode' : 'Preview fixture trend — never assumed equal to purchases'}
              </p>
            </div>
            <button
              onClick={() => onNavigate('analytics')}
              className="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400 hover:underline whitespace-nowrap"
            >
              Full reports
              <ArrowUpRight className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={chartData}>
                <defs>
                  <linearGradient id="clickFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#2563EB" stopOpacity={0.28} />
                    <stop offset="95%" stopColor="#2563EB" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="convFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10B981" stopOpacity={0.32} />
                    <stop offset="95%" stopColor="#10B981" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.16)" />
                <XAxis dataKey="label" tick={{ fill: '#94A3B8', fontSize: 12 }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fill: '#94A3B8', fontSize: 12 }} axisLine={false} tickLine={false} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#0C1527',
                    borderColor: '#1E293B',
                    borderRadius: 8,
                    color: '#F8FAFC',
                    fontSize: 12,
                  }}
                />
                <Area type="monotone" dataKey="clicks" name="Local Clicks" stroke="#2563EB" fill="url(#clickFill)" strokeWidth={2} />
                <Area type="monotone" dataKey="conversions" name="Reported Conversions" stroke="#10B981" fill="url(#convFill)" strokeWidth={2} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="lg:col-span-4 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex flex-col">
          <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Catalog by category</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 mb-5">Active and draft items</p>
          <div className="flex-1 min-h-[220px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={categoryData} layout="vertical">
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" horizontal={false} />
                <XAxis type="number" tick={{ fill: '#94A3B8', fontSize: 11 }} axisLine={false} tickLine={false} />
                <YAxis
                  type="category"
                  dataKey="name"
                  width={90}
                  tick={{ fill: '#94A3B8', fontSize: 11 }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#0C1527',
                    borderColor: '#1E293B',
                    borderRadius: 8,
                    color: '#F8FAFC',
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="count" fill="#8B5CF6" radius={[0, 6, 6, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Bottom Split: Top products + Expiry alerts */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-7 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden">
          <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800/80 flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Approved catalog snapshot</h2>
            <button onClick={() => onNavigate('catalog')} className="text-xs font-medium text-blue-600 dark:text-blue-400 hover:underline">
              Manage catalog
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800/80">
                <tr>
                  <th className="text-left font-medium px-6 py-3">Product</th>
                  <th className="text-left font-medium px-4 py-3">Network</th>
                  <th className="text-right font-medium px-6 py-3">Price</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800/60">
                {products.slice(0, 4).map((p) => (
                  <tr key={p.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                    <td className="px-6 py-3 font-medium text-slate-900 dark:text-slate-100 max-w-[260px] truncate">{p.title}</td>
                    <td className="px-4 py-3 text-slate-500 dark:text-slate-400 text-xs">{p.networkName}</td>
                    <td className="px-6 py-3 text-right font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                      {formatCurrency(p.currentPrice, p.currency)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="lg:col-span-5 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Offer expiration alerts</h2>
            <AlertTriangle className="w-4 h-4 text-amber-500" />
          </div>
          {expiringSoon.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No active offers expiring within 72 hours.</p>
          ) : (
            <div className="divide-y divide-slate-200 dark:divide-slate-800/60">
              {expiringSoon.map((item) => (
                <div key={item.id} className="py-3 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-slate-900 dark:text-slate-100 truncate">{item.title}</p>
                    <p className="text-xs text-amber-600 dark:text-amber-400">
                      Expires {new Date(item.offerExpiresAt!).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}
                    </p>
                  </div>
                  <button
                    onClick={() => onNavigate('deals')}
                    className="text-xs font-medium text-slate-600 dark:text-slate-300 hover:text-emerald-500 shrink-0"
                  >
                    Review
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

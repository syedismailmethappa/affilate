import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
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
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Circle,
  Clock,
  Film,
  Image as ImageIcon,
  Link2,
  Package,
  Plus,
  ShieldCheck,
  Sparkles,
  TrendingUp,
  Video,
  X,
} from 'lucide-react';
import {
  AffiliateNetworkAccount,
  AppRoute,
  AutomationJob,
  CommissionRecord,
  ContentDraft,
  Product,
  PublishingSlot,
  WorkspaceConfig,
} from '../types';
import { PREVIEW_CHART_SERIES } from '../data/previewData';
import {
  fetchAutomationJobs,
  fetchDashboardSummary,
  fetchIntegrationsStatus,
  fetchMediaAssets,
  fetchVideoProjects,
  fetchWorkspaceProducts,
} from '../lib/api';
import { formatCurrency, getPublicPriceLabel } from '../lib/validators';
import { computeProductReadiness } from '../lib/templates';
import {
  EmptyState,
  PageHeader,
  ProgressBar,
  ReadinessMeter,
  SafeImage,
  SkeletonCard,
  StatCard,
} from './ui';

interface DashboardViewProps {
  workspace: WorkspaceConfig;
  products: Product[];
  networks: AffiliateNetworkAccount[];
  jobs: AutomationJob[];
  drafts: ContentDraft[];
  slots: PublishingSlot[];
  commissions: CommissionRecord[];
  localClicks: number;
  liveWorkspaceId?: string | null;
  onNavigate: (route: AppRoute) => void;
}

export function DashboardView({
  workspace,
  products,
  networks,
  jobs,
  drafts,
  slots,
  commissions,
  localClicks,
  liveWorkspaceId,
  onNavigate,
}: DashboardViewProps) {
  const [period, setPeriod] = useState<'daily' | 'weekly' | 'monthly'>('weekly');
  const [checklistDismissed, setChecklistDismissed] = useState(false);

  const isLive = Boolean(liveWorkspaceId && workspace.apiBaseUrl);
  const isProd = workspace.dataMode === 'production' || isLive;
  const baseUrl = workspace.apiBaseUrl;

  const liveProductsQuery = useQuery({
    queryKey: ['workspace-products', baseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceProducts(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveAssetsQuery = useQuery({
    queryKey: ['workspace-media-assets', baseUrl, liveWorkspaceId],
    queryFn: () => fetchMediaAssets(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveProjectsQuery = useQuery({
    queryKey: ['workspace-video-projects', baseUrl, liveWorkspaceId],
    queryFn: () => fetchVideoProjects(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveJobsQuery = useQuery({
    queryKey: ['workspace-render-jobs', baseUrl, liveWorkspaceId],
    queryFn: () => fetchAutomationJobs(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveIntegrationsQuery = useQuery({
    queryKey: ['integrations-status', baseUrl, liveWorkspaceId],
    queryFn: () => fetchIntegrationsStatus(baseUrl, liveWorkspaceId!),
    enabled: isLive,
    retry: 1,
  });

  const liveSummaryQuery = useQuery({
    queryKey: ['dashboard-summary', baseUrl, liveWorkspaceId],
    queryFn: () => fetchDashboardSummary(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const activeProducts = isLive ? (liveProductsQuery.data ?? []) : products;
  const approvedProducts = activeProducts.filter((p) => p.status === 'approved').length;

  const liveAssets = liveAssetsQuery.data ?? [];
  const liveProjects = liveProjectsQuery.data ?? [];
  const liveJobs = liveJobsQuery.data ?? [];
  const liveSummary = liveSummaryQuery.data;

  const generatedImagesCount = isLive
    ? liveAssets.filter((a) => a.asset_type === 'image' && Boolean(a.storage_url)).length
    : 3;
  const generatedReelsCount = isLive
    ? liveProjects.filter((p) => Boolean(p.video_asset_detail?.storage_url) || p.render_status === 'completed').length
    : 1;

  const scheduledCount = isLive
    ? (liveSummary?.scheduled_posts ?? liveJobs.filter((j) => j.status === 'queued').length)
    : slots.filter((s) => s.active).length;
  const livePublishedCount = isLive ? (liveSummary?.live_published_total ?? 0) : 0;
  const dryRunSimCount = isLive
    ? (liveSummary?.dry_run_simulations_total ??
        liveJobs.filter(
          (j) =>
            j.status === 'completed' &&
            j.job_type === 'publish_post' &&
            Boolean((j.payload as Record<string, unknown> | undefined)?.simulated)
        ).length)
    : 0;
  const failedJobsCount = isLive
    ? liveJobs.filter((j) => j.status === 'failed').length
    : jobs.filter((j) => j.status === 'failed' || j.requiresReconciliation).length;

  const pendingComm = isProd
    ? 0
    : commissions
        .filter((c) => c.status === 'pending')
        .reduce((acc, c) => acc + c.commissionAmount, 0);
  const confirmedComm = isProd
    ? 0
    : commissions
        .filter((c) => c.status === 'approved')
        .reduce((acc, c) => acc + c.commissionAmount, 0);

  const avgReadiness = useMemo(() => {
    if (activeProducts.length === 0) return 0;
    const sum = activeProducts.reduce((acc, p) => acc + computeProductReadiness(p).score, 0);
    return Math.round(sum / activeProducts.length);
  }, [activeProducts]);

  const expiringSoon = activeProducts.filter((p) => {
    if (!p.offerExpiresAt) return false;
    const diffHours = (new Date(p.offerExpiresAt).getTime() - Date.now()) / 36e5;
    return diffHours > 0 && diffHours <= 72;
  });

  const chartData = isProd
    ? PREVIEW_CHART_SERIES[period].map((pt) => ({ ...pt, clicks: 0, conversions: 0 }))
    : PREVIEW_CHART_SERIES[period];

  const categoryData = Array.from(
    activeProducts.reduce((map, p) => {
      const k = (p.category || 'general').replace(/_/g, ' ');
      map.set(k, (map.get(k) ?? 0) + 1);
      return map;
    }, new Map<string, number>())
  ).map(([name, count]) => ({ name, count }));

  const igStatus = liveIntegrationsQuery.data?.instagram;
  const cldStatus = liveIntegrationsQuery.data?.cloudinary;
  const tgStatus = liveIntegrationsQuery.data?.telegram;

  const onboardingSteps = [
    {
      id: 'connect-django',
      label: 'Sign in to Django workspace',
      done: isLive,
      route: 'integrations' as AppRoute,
    },
    {
      id: 'add-product',
      label: 'Add your first product to Catalog',
      done: activeProducts.length > 0,
      route: 'catalog' as AppRoute,
    },
    {
      id: 'approve-product',
      label: 'Verify & approve a product',
      done: approvedProducts > 0,
      route: 'catalog' as AppRoute,
    },
    {
      id: 'render-media',
      label: 'Render an image or music-only Reel',
      done: generatedImagesCount + generatedReelsCount > 0,
      route: 'media' as AppRoute,
    },
    {
      id: 'telegram',
      label: 'Configure Telegram daily summary',
      done: Boolean(tgStatus?.ready),
      route: 'integrations' as AppRoute,
    },
  ];
  const onboardingCompleteCount = onboardingSteps.filter((s) => s.done).length;

  const recentActivity = isLive
    ? liveJobs.slice(0, 6).map((j) => ({
        id: j.id,
        title: j.job_type.replace(/_/g, ' '),
        meta: `${j.status} · ${new Date(j.created_at).toLocaleString('en-IN', { dateStyle: 'short', timeStyle: 'short' })}`,
        tone:
          j.status === 'completed'
            ? 'emerald'
            : j.status === 'failed'
              ? 'rose'
              : 'blue',
      }))
    : jobs.slice(0, 6).map((j) => ({
        id: j.id,
        title: j.jobType.replace(/_/g, ' '),
        meta: `${j.status} · ${j.scheduledAt}`,
        tone:
          j.status === 'completed'
            ? 'emerald'
            : j.status === 'failed' || j.requiresReconciliation
              ? 'amber'
              : 'blue',
      }));

  const isLoadingLive = isLive && liveProductsQuery.isLoading;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Dashboard"
        subtitle={
          isProd
            ? 'Live workspace command center. Unavailable external metrics are labeled honestly without synthetic figures.'
            : 'Preview workspace command center. Connect your Django API in Integrations to manage live catalog, media, and schedules.'
        }
        action={
          <div className="flex items-center gap-2 flex-wrap">
            <div className="flex items-center gap-0.5 p-1 rounded-lg bg-slate-200/70 dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800">
              {(['daily', 'weekly', 'monthly'] as const).map((p) => (
                <button
                  key={p}
                  onClick={() => setPeriod(p)}
                  className={`px-2.5 py-1 text-xs font-medium rounded-md capitalize transition-colors ${
                    period === p
                      ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100'
                      : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200'
                  }`}
                >
                  {p}
                </button>
              ))}
            </div>
            <button
              onClick={() => onNavigate('media')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-violet-600 hover:bg-violet-500 text-white whitespace-nowrap transition-colors"
            >
              <Video className="w-3.5 h-3.5" />
              New Reel
            </button>
          </div>
        }
      />

      {/* Primary KPI Grid */}
      {isLoadingLive ? (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <SkeletonCard />
          <SkeletonCard />
          <SkeletonCard />
          <SkeletonCard />
        </div>
      ) : (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <StatCard
            label="Total products"
            value={activeProducts.length}
            sub={`${approvedProducts} approved · ${avgReadiness}% avg readiness`}
            icon={<Package className="w-4 h-4" />}
            tone="blue"
          />
          <StatCard
            label="Generated media"
            value={generatedImagesCount + generatedReelsCount}
            sub={`${generatedImagesCount} images · ${generatedReelsCount} Reels`}
            icon={<Film className="w-4 h-4" />}
            tone="violet"
          />
          <StatCard
            label="Scheduled / Live published"
            value={`${scheduledCount} / ${livePublishedCount}`}
            sub={
              dryRunSimCount > 0
                ? `${dryRunSimCount} simulated (DRY_RUN) · no fake Meta posts`
                : workspace.dryRun
                  ? 'DRY_RUN safeguard active'
                  : 'Live publishing enabled'
            }
            icon={<Clock className="w-4 h-4" />}
            tone="amber"
          />
          <StatCard
            label="Verified commissions"
            value={isProd ? 'Unavailable' : formatCurrency(confirmedComm)}
            sub={
              isProd
                ? `${localClicks} local click(s) · connect network reports`
                : `${formatCurrency(pendingComm)} pending · ${localClicks + 240} clicks`
            }
            icon={<TrendingUp className="w-4 h-4" />}
            tone="emerald"
          />
        </div>
      )}

      {/* Onboarding Checklist (compact, dismissible) */}
      {!checklistDismissed && onboardingCompleteCount < onboardingSteps.length && (
        <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3.5">
          <div className="flex items-start justify-between gap-3">
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                  Workspace setup checklist
                </h2>
                <span className="text-xs font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                  {onboardingCompleteCount}/{onboardingSteps.length}
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Complete these steps to go from product entry to music-only Reel rendering.
              </p>
            </div>
            <button
              onClick={() => setChecklistDismissed(true)}
              aria-label="Dismiss checklist"
              className="p-1 rounded-lg text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 hover:text-slate-700 dark:hover:text-slate-200"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <ProgressBar value={onboardingCompleteCount} max={onboardingSteps.length} tone="emerald" />
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5 pt-1">
            {onboardingSteps.map((step) => (
              <button
                key={step.id}
                onClick={() => onNavigate(step.route)}
                className={`flex items-start gap-2 p-2.5 rounded-lg text-left text-xs transition-colors border ${
                  step.done
                    ? 'border-emerald-500/25 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300'
                    : 'border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700 text-slate-700 dark:text-slate-300'
                }`}
              >
                {step.done ? (
                  <CheckCircle2 className="w-3.5 h-3.5 shrink-0 mt-0.5 text-emerald-500" />
                ) : (
                  <Circle className="w-3.5 h-3.5 shrink-0 mt-0.5 text-slate-400" />
                )}
                <span className="leading-snug">{step.label}</span>
              </button>
            ))}
          </div>
        </section>
      )}

      {/* Charts + Daily Publishing Progress */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-8 bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-6">
          <div className="flex items-start justify-between gap-4 mb-5">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Performance trend
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                {isProd
                  ? 'Zero fabricated clicks or conversions shown in live mode'
                  : 'Preview trend — outbound clicks are never assumed equal to purchases'}
              </p>
            </div>
            <button
              onClick={() => onNavigate('analytics')}
              className="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400 hover:underline whitespace-nowrap"
            >
              Reports
              <ArrowUpRight className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={chartData}>
                <defs>
                  <linearGradient id="dashClickFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#2563EB" stopOpacity={0.26} />
                    <stop offset="95%" stopColor="#2563EB" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="dashConvFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10B981" stopOpacity={0.28} />
                    <stop offset="95%" stopColor="#10B981" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.14)" />
                <XAxis dataKey="label" tick={{ fill: '#94A3B8', fontSize: 11 }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fill: '#94A3B8', fontSize: 11 }} axisLine={false} tickLine={false} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#0C1527',
                    borderColor: '#1E293B',
                    borderRadius: 10,
                    color: '#F8FAFC',
                    fontSize: 12,
                  }}
                />
                <Area type="monotone" dataKey="clicks" name="Outbound Clicks" stroke="#2563EB" fill="url(#dashClickFill)" strokeWidth={2} />
                <Area type="monotone" dataKey="conversions" name="Reported Conversions" stroke="#10B981" fill="url(#dashConvFill)" strokeWidth={2} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="lg:col-span-4 space-y-5">
          {/* Today's Quotas */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Today&apos;s publishing progress
              </h2>
              <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400">IST</span>
            </div>
            <div className="space-y-3 text-xs">
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-slate-600 dark:text-slate-400">Images rendered</span>
                  <span className="font-mono tabular-nums font-medium">
                    {Math.min(generatedImagesCount, workspace.maxImagesPerDay)} / {workspace.maxImagesPerDay}
                  </span>
                </div>
                <ProgressBar value={generatedImagesCount} max={workspace.maxImagesPerDay} tone="blue" />
              </div>
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-slate-600 dark:text-slate-400">Reels rendered</span>
                  <span className="font-mono tabular-nums font-medium">
                    {Math.min(generatedReelsCount, workspace.maxReelsPerDay)} / {workspace.maxReelsPerDay}
                  </span>
                </div>
                <ProgressBar value={generatedReelsCount} max={workspace.maxReelsPerDay} tone="violet" />
              </div>
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-slate-600 dark:text-slate-400">Catalog readiness</span>
                  <span className="font-mono tabular-nums font-medium">{avgReadiness}%</span>
                </div>
                <ProgressBar value={avgReadiness} max={100} tone={avgReadiness >= 80 ? 'emerald' : 'amber'} />
              </div>
            </div>
          </div>

          {/* Integration Health */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Integration health
              </h2>
              <button
                onClick={() => onNavigate('integrations')}
                className="text-xs font-medium text-emerald-600 dark:text-emerald-400 hover:underline"
              >
                Manage
              </button>
            </div>
            <div className="divide-y divide-slate-100 dark:divide-slate-800/70 text-xs">
              {[
                {
                  name: 'Instagram Login',
                  state: isLive
                    ? igStatus?.can_publish
                      ? 'Ready'
                      : igStatus?.authorized
                        ? 'Needs permissions'
                        : 'Not connected'
                    : 'Sign in required',
                  ok: Boolean(isLive && igStatus?.can_publish),
                },
                {
                  name: 'Cloudinary Media',
                  state: isLive
                    ? cldStatus?.configured
                      ? 'Configured'
                      : 'Missing keys'
                    : 'Sign in required',
                  ok: Boolean(isLive && cldStatus?.configured),
                },
                {
                  name: 'Telegram Bot',
                  state: isLive
                    ? tgStatus?.ready
                      ? 'Ready'
                      : tgStatus?.destination_configured
                        ? 'Attention'
                        : 'Not set'
                    : 'Sign in required',
                  ok: Boolean(isLive && tgStatus?.ready),
                },
                {
                  name: 'Publishing Guard',
                  state: workspace.dryRun ? 'DRY_RUN=true' : 'Live',
                  ok: true,
                },
              ].map((row) => (
                <div key={row.name} className="py-2 flex items-center justify-between gap-2">
                  <span className="text-slate-600 dark:text-slate-400">{row.name}</span>
                  <span
                    className={`font-medium whitespace-nowrap ${
                      row.ok
                        ? 'text-emerald-600 dark:text-emerald-400'
                        : 'text-amber-600 dark:text-amber-400'
                    }`}
                  >
                    {row.state}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Quick Actions Strip */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {[
          { label: 'Add Product', desc: 'Save verified draft', icon: Plus, route: 'catalog' as AppRoute },
          { label: 'AI Content Studio', desc: 'Tamil & English copy', icon: Sparkles, route: 'content' as AppRoute },
          { label: 'Render Reel', desc: 'Music-only 1080×1920', icon: ImageIcon, route: 'media' as AppRoute },
          { label: 'Connect Accounts', desc: 'Meta, Cloudinary, TG', icon: Link2, route: 'integrations' as AppRoute },
        ].map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.label}
              onClick={() => onNavigate(item.route)}
              className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 hover:border-emerald-500/50 rounded-xl p-4 flex items-center gap-3 text-left transition-colors"
            >
              <span className="w-8 h-8 rounded-lg bg-slate-100 dark:bg-slate-800/80 text-emerald-600 dark:text-emerald-400 flex items-center justify-center shrink-0">
                <Icon className="w-4 h-4" />
              </span>
              <div className="min-w-0">
                <p className="text-xs font-semibold text-slate-900 dark:text-slate-100 truncate">
                  {item.label}
                </p>
                <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate">
                  {item.desc}
                </p>
              </div>
            </button>
          );
        })}
      </div>

      {/* Bottom Split: Top Products + Recent Activity + Upcoming Posts / Category Chart */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-7 bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl overflow-hidden flex flex-col">
          <div className="px-5 py-4 border-b border-slate-200/90 dark:border-slate-800/80 flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Catalog readiness snapshot
              </h2>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                {activeProducts.length} product(s) · {drafts.length} draft(s) · {networks.filter((n) => n.status === 'connected').length} network(s)
              </p>
            </div>
            <button
              onClick={() => onNavigate('catalog')}
              className="text-xs font-medium text-blue-600 dark:text-blue-400 hover:underline whitespace-nowrap"
            >
              Open catalog
            </button>
          </div>
          {activeProducts.length === 0 ? (
            <div className="p-6">
              <EmptyState
                icon={<Package className="w-5 h-5" />}
                title="No products in this workspace yet"
                description="Add a verified product or import a CSV in Product Catalog to unlock AI copy, templates, and Reel rendering."
                action={
                  <button
                    onClick={() => onNavigate('catalog')}
                    className="px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white"
                  >
                    Add First Product
                  </button>
                }
              />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="text-slate-500 dark:text-slate-400 border-b border-slate-200/90 dark:border-slate-800/80">
                  <tr>
                    <th className="text-left font-medium px-5 py-2.5">Product</th>
                    <th className="text-left font-medium px-3 py-2.5">Readiness</th>
                    <th className="text-right font-medium px-5 py-2.5">Price</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                  {activeProducts.slice(0, 5).map((p) => {
                    const readiness = computeProductReadiness(p);
                    return (
                      <tr key={p.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                        <td className="px-5 py-3">
                          <div className="flex items-center gap-3 min-w-0">
                            <SafeImage
                              src={p.imageUrl}
                              alt={p.title}
                              fallbackLabel="Text"
                              className="w-9 h-9 rounded-lg object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                            />
                            <div className="min-w-0">
                              <p className="font-medium text-slate-900 dark:text-slate-100 truncate max-w-[240px]">
                                {p.title}
                              </p>
                              <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate">
                                {p.merchant} · {p.status}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <ReadinessMeter score={readiness.score} compact />
                        </td>
                        <td className="px-5 py-3 text-right font-mono tabular-nums text-emerald-600 dark:text-emerald-400 whitespace-nowrap">
                          {getPublicPriceLabel(p)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="lg:col-span-5 space-y-5">
          {/* Recent Activity */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Recent activity
              </h2>
              <button
                onClick={() => onNavigate('queue')}
                className="text-xs font-medium text-slate-500 dark:text-slate-400 hover:text-emerald-500"
              >
                Queue ({failedJobsCount} attention)
              </button>
            </div>
            {recentActivity.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400 py-4 text-center">
                No recent rendering or publishing jobs recorded yet.
              </p>
            ) : (
              <div className="divide-y divide-slate-100 dark:divide-slate-800/60">
                {recentActivity.map((item) => (
                  <div key={item.id} className="py-2.5 flex items-center justify-between gap-3 text-xs">
                    <span className="font-medium text-slate-800 dark:text-slate-200 capitalize truncate">
                      {item.title}
                    </span>
                    <span
                      className={`shrink-0 font-mono text-[11px] whitespace-nowrap ${
                        item.tone === 'emerald'
                          ? 'text-emerald-600 dark:text-emerald-400'
                          : item.tone === 'rose'
                            ? 'text-rose-600 dark:text-rose-400'
                            : item.tone === 'amber'
                              ? 'text-amber-600 dark:text-amber-400'
                              : 'text-slate-500 dark:text-slate-400'
                      }`}
                    >
                      {item.meta}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Upcoming Posts + Expiry + Category Mini Chart */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                {expiringSoon.length > 0 ? 'Expiring offers' : 'Catalog by category'}
              </h2>
              {expiringSoon.length > 0 ? (
                <AlertTriangle className="w-4 h-4 text-amber-500" />
              ) : (
                <ShieldCheck className="w-4 h-4 text-emerald-500" />
              )}
            </div>
            {expiringSoon.length > 0 ? (
              <div className="divide-y divide-slate-100 dark:divide-slate-800/60 text-xs">
                {expiringSoon.map((item) => (
                  <div key={item.id} className="py-2.5 flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="font-medium truncate">{item.title}</p>
                      <p className="text-[11px] text-amber-600 dark:text-amber-400">
                        Expires {new Date(item.offerExpiresAt!).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })}
                      </p>
                    </div>
                    <button
                      onClick={() => onNavigate('deals')}
                      className="text-xs font-medium text-emerald-600 dark:text-emerald-400 hover:underline shrink-0"
                    >
                      Review
                    </button>
                  </div>
                ))}
              </div>
            ) : categoryData.length > 0 ? (
              <div className="h-40">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={categoryData} layout="vertical">
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" horizontal={false} />
                    <XAxis type="number" tick={{ fill: '#94A3B8', fontSize: 10 }} axisLine={false} tickLine={false} />
                    <YAxis
                      type="category"
                      dataKey="name"
                      width={86}
                      tick={{ fill: '#94A3B8', fontSize: 10 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: '#0C1527',
                        borderColor: '#1E293B',
                        borderRadius: 8,
                        color: '#F8FAFC',
                        fontSize: 11,
                      }}
                    />
                    <Bar dataKey="count" fill="#8B5CF6" radius={[0, 5, 5, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <p className="text-xs text-slate-500 dark:text-slate-400 py-3 text-center">
                Categories populate once products are added.
              </p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

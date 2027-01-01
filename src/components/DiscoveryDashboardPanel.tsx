import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  ImageOff,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Send,
  Settings2,
  ShieldCheck,
  Trash2,
  TrendingUp,
  X,
} from 'lucide-react';
import {
  DiscoveryV2Bucket,
  DiscoveryV2Config,
  DiscoveryV2OverviewResponse,
  DiscoveryV2ProductCard,
  fetchDiscoveryV2Overview,
  rejectDiscoveryV2Product,
  requestDiscoveryV2AffiliateLink,
  runDiscoveryV2ResearchNow,
  submitDiscoveryV2AffiliateLink,
  submitDiscoveryV2UrlCandidate,
  syncDiscoveryV2GoogleTrends,
  updateDiscoveryV2Config,
} from '../lib/api';
import { AppRoute, Product } from '../types';
import { ProductOnboardingPipelinePanel } from './ProductOnboardingPipelinePanel';
import { ResearchV3Panel } from './ResearchV3Panel';
import { ErrorBanner, SafeImage } from './ui';

interface DiscoveryPanelProps {
  apiBaseUrl?: string;
  liveWorkspaceId?: string | null;
  products: Product[];
  selectedCategory: string;
  onSelectProduct: (id: string) => void;
  onNavigate?: (route: AppRoute) => void;
  onNotify?: (msg: string) => void;
}

type StatusTab = 'all' | DiscoveryV2Bucket;

const STATUS_TABS: Array<{ key: StatusTab; label: string }> = [
  { key: 'all', label: 'All opportunities' },
  { key: 'affiliate_link_required', label: 'Affiliate link required' },
  { key: 'media_required', label: 'Media required' },
  { key: 'ready_for_content', label: 'Ready for content' },
  { key: 'rejected', label: 'Rejected' },
];

const EVIDENCE_LABELS: Array<{
  key: keyof DiscoveryV2ProductCard['opportunity']['evidence'];
  label: string;
}> = [
  { key: 'demand_signals', label: 'Verified demand signals' },
  { key: 'trend_growth', label: 'Trend growth' },
  { key: 'audience_relevance', label: 'Audience relevance' },
  { key: 'content_potential', label: 'Content creation potential' },
  { key: 'authorized_media', label: 'Authorized media availability' },
  { key: 'data_completeness', label: 'Product data completeness' },
];

function safeHref(raw?: string | null): string | null {
  if (!raw) return null;
  try {
    const u = new URL(raw);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.toString() : null;
  } catch {
    return null;
  }
}

function formatIst(iso?: string | null): string {
  if (!iso) return 'Never';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return `${d.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    dateStyle: 'medium',
    timeStyle: 'short',
  })} IST`;
}

function statusTextTone(status: string): string {
  if (status === 'ready' || status === 'connected' || status === 'healthy') return 'text-emerald-600 dark:text-emerald-400';
  if (status === 'error') return 'text-rose-600 dark:text-rose-400';
  if (status === 'unavailable' || status === 'not_configured' || status === 'stale' || status === 'not_synced') return 'text-amber-600 dark:text-amber-400';
  return 'text-slate-500 dark:text-slate-400';
}

function bucketTextTone(bucket: DiscoveryV2Bucket): string {
  if (bucket === 'ready_for_content') return 'text-emerald-600 dark:text-emerald-400';
  if (bucket === 'affiliate_link_required') return 'text-blue-600 dark:text-blue-400';
  if (bucket === 'media_required') return 'text-amber-600 dark:text-amber-400';
  return 'text-rose-600 dark:text-rose-400';
}

function bucketLabel(bucket: DiscoveryV2Bucket): string {
  if (bucket === 'ready_for_content') return 'Ready for content';
  if (bucket === 'affiliate_link_required') return 'Affiliate link required';
  if (bucket === 'media_required') return 'Media required';
  return 'Rejected';
}

export function DiscoveryDashboardPanel({
  apiBaseUrl,
  liveWorkspaceId,
  onSelectProduct,
  onNavigate,
  onNotify,
}: DiscoveryPanelProps) {
  const queryClient = useQueryClient();
  const isLive = Boolean(liveWorkspaceId && apiBaseUrl);

  const [statusTab, setStatusTab] = useState<StatusTab>('all');
  const [v2Category, setV2Category] = useState<string>('all');
  const [configOpen, setConfigOpen] = useState(false);
  const [addUrlOpen, setAddUrlOpen] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [linkInputs, setLinkInputs] = useState<Record<string, string>>({});
  const [panelMsg, setPanelMsg] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);

  const [urlForm, setUrlForm] = useState({
    source_url: '',
    title: '',
    merchant: '',
    description: '',
    current_price: '',
  });

  const overviewQuery = useQuery<DiscoveryV2OverviewResponse, Error>({
    queryKey: ['discovery-v2-overview', apiBaseUrl, liveWorkspaceId, v2Category, statusTab],
    queryFn: () => fetchDiscoveryV2Overview(apiBaseUrl!, liveWorkspaceId!, v2Category, statusTab),
    enabled: isLive,
    staleTime: 0,
    refetchOnMount: 'always',
  });

  const invalidateAll = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['discovery-v2-overview'], refetchType: 'active' }),
      queryClient.invalidateQueries({ queryKey: ['research-v3-overview'], refetchType: 'active' }),
      queryClient.invalidateQueries({ queryKey: ['discovery-overview'], refetchType: 'active' }),
      queryClient.invalidateQueries({ queryKey: ['workspace-products'], refetchType: 'active' }),
    ]);
  };

  const researchMutation = useMutation({
    mutationFn: () => runDiscoveryV2ResearchNow(apiBaseUrl!, liveWorkspaceId!),
    onSuccess: (res) => {
      void invalidateAll();
      const r = res.run;
      const msg = r.skipped
        ? r.reason || 'Research run skipped.'
        : `Research complete: ${r.analyzed_count ?? 0} checked, ${r.ready_count ?? 0} ready, ${r.affiliate_required_count ?? 0} awaiting affiliate link, ${r.media_required_flagged ?? 0} media required.`;
      setPanelMsg({ tone: 'ok', text: msg });
      onNotify?.(msg);
    },
    onError: (err: Error) => setPanelMsg({ tone: 'err', text: err.message }),
  });

  const trendsSyncMutation = useMutation({
    mutationFn: (force: boolean) => syncDiscoveryV2GoogleTrends(apiBaseUrl!, liveWorkspaceId!, force),
    onSuccess: async (res) => {
      // Immediately patch all cached Discovery V2 overview views with authoritative sync health.
      if (res.health) {
        queryClient.setQueriesData<DiscoveryV2OverviewResponse>(
          { queryKey: ['discovery-v2-overview', apiBaseUrl, liveWorkspaceId] },
          (prev) => {
            if (!prev) return prev;
            const nextOpportunities = res.trend_opportunities
              ? v2Category && v2Category !== 'all'
                ? res.trend_opportunities.filter((opp) => opp.category_v2 === v2Category)
                : res.trend_opportunities
              : prev.trend_opportunities;
            return {
              ...prev,
              google_trends_health: res.health,
              sources: res.sources ?? prev.sources,
              trend_opportunities: nextOpportunities,
            };
          }
        );
      }
      await invalidateAll();
      if (!res.ok) {
        setPanelMsg({ tone: 'err', text: res.error || 'Google Trends India RSS sync failed.' });
        return;
      }
      const parsed = res.raw_items_count ?? res.health.raw_items_count ?? 0;
      const filtered = res.product_trends_count ?? res.health.product_trends_count ?? 0;
      const matched = res.matched_catalog_count ?? res.health.matched_catalog_count ?? 0;
      const unmatched = res.unmatched_trends_count ?? res.health.unmatched_trends_count ?? 0;
      const msg = res.cached
        ? `Google Trends RSS cache is fresh (TTL ${res.health.cache_ttl_minutes} min): ${parsed} parsed, ${filtered} product-related, ${matched} matched, ${unmatched} unmatched.`
        : filtered === 0
          ? `Google Trends India RSS synced: ${parsed} parsed, 0 product-related trends matching enabled categories (0 matched, 0 unmatched). Nothing fabricated.`
          : `Google Trends India RSS synced: ${parsed} parsed, ${filtered} product-related, ${matched} matched, ${unmatched} unmatched (${res.new_opportunities?.length ?? 0} new). Search interest only — not verified sales.`;
      setPanelMsg({ tone: 'ok', text: msg });
      onNotify?.('Google Trends RSS synced.');
    },
    onError: (err: Error) => setPanelMsg({ tone: 'err', text: err.message }),
  });

  const configMutation = useMutation({
    mutationFn: (updates: Partial<DiscoveryV2Config>) =>
      updateDiscoveryV2Config(apiBaseUrl!, liveWorkspaceId!, updates),
    onSuccess: () => {
      invalidateAll();
      setPanelMsg({ tone: 'ok', text: 'Discovery V2 categories and IST schedule saved.' });
    },
    onError: (err: Error) => setPanelMsg({ tone: 'err', text: err.message }),
  });

  const submitLinkMutation = useMutation({
    mutationFn: ({ productId, url }: { productId: string; url: string }) =>
      submitDiscoveryV2AffiliateLink(apiBaseUrl!, liveWorkspaceId!, productId, url),
    onSuccess: (res, vars) => {
      invalidateAll();
      setLinkInputs((prev) => {
        const next = { ...prev };
        delete next[vars.productId];
        return next;
      });
      const warn = res.validation.warnings?.[0];
      const msg = warn
        ? `Affiliate link saved. Note: ${warn}`
        : 'Affiliate link verified and saved for this product.';
      setPanelMsg({ tone: 'ok', text: msg });
      onNotify?.('Affiliate link saved.');
    },
    onError: (err: Error) => setPanelMsg({ tone: 'err', text: err.message }),
  });

  const requestTelegramMutation = useMutation({
    mutationFn: (productId: string) =>
      requestDiscoveryV2AffiliateLink(apiBaseUrl!, liveWorkspaceId!, productId, true),
    onSuccess: (res) => {
      invalidateAll();
      const msg = res.delivered_telegram
        ? 'Affiliate link request sent to your workspace Telegram chat.'
        : 'Affiliate link request logged in Notifications (Telegram not configured or unreachable).';
      setPanelMsg({ tone: 'ok', text: msg });
    },
    onError: (err: Error) => setPanelMsg({ tone: 'err', text: err.message }),
  });

  const rejectMutation = useMutation({
    mutationFn: ({
      productId,
      reason,
      restore,
    }: {
      productId: string;
      reason: string;
      restore?: boolean;
    }) => rejectDiscoveryV2Product(apiBaseUrl!, liveWorkspaceId!, productId, reason, restore),
    onSuccess: (res) => {
      invalidateAll();
      setPanelMsg({
        tone: 'ok',
        text: res.rejected ? 'Product moved to Rejected.' : 'Product restored to Discovery review.',
      });
    },
    onError: (err: Error) => setPanelMsg({ tone: 'err', text: err.message }),
  });

  const addUrlMutation = useMutation({
    mutationFn: () =>
      submitDiscoveryV2UrlCandidate(apiBaseUrl!, {
        workspace: liveWorkspaceId!,
        source_url: urlForm.source_url.trim(),
        title: urlForm.title.trim(),
        merchant: urlForm.merchant.trim(),
        description: urlForm.description.trim(),
        current_price: urlForm.current_price.trim() || '0.00',
      }),
    onSuccess: () => {
      invalidateAll();
      setAddUrlOpen(false);
      setUrlForm({ source_url: '', title: '', merchant: '', description: '', current_price: '' });
      setStatusTab('affiliate_link_required');
      setPanelMsg({
        tone: 'ok',
        text: 'Product URL candidate added. Status set to Affiliate link required.',
      });
    },
    onError: (err: Error) => setPanelMsg({ tone: 'err', text: err.message }),
  });

  // Strict live-data policy: never display fabricated trending fixtures when signed out.
  if (!isLive) {
    return (
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-6 space-y-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
          <ShieldCheck className="w-4 h-4 text-emerald-500 shrink-0" />
          <span>Sign in to access live Product Discovery V2</span>
        </div>
        <p className="text-xs text-slate-600 dark:text-slate-400 leading-relaxed max-w-2xl">
          Intelligent Trending Product Discovery V2 displays only live workspace records, authorized
          source availability, and verified evidence scores. Preview fixture products are intentionally
          disabled here so trending scores and recommendations are never fabricated.
        </p>
        {onNavigate && (
          <button
            type="button"
            onClick={() => onNavigate('integrations')}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white"
          >
            Connect Django workspace
          </button>
        )}
      </div>
    );
  }

  const data = overviewQuery.data;

  const toggleCategory = (slug: string) => {
    if (!data) return;
    const current = new Set(data.config.enabled_categories);
    if (current.has(slug)) current.delete(slug);
    else current.add(slug);
    configMutation.mutate({ enabled_categories: Array.from(current) });
  };

  const toggleSlot = (slot: string) => {
    if (!data) return;
    const current = new Set(data.config.research_slots_ist);
    if (current.has(slot)) current.delete(slot);
    else current.add(slot);
    configMutation.mutate({ research_slots_ist: Array.from(current) });
  };

  return (
    <div className="space-y-5">
      {panelMsg && (
        <div
          className={`flex items-center justify-between gap-3 px-4 py-3 rounded-xl border text-xs ${
            panelMsg.tone === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{panelMsg.text}</span>
          <button type="button" onClick={() => setPanelMsg(null)} className="underline shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {overviewQuery.isError && (
        <ErrorBanner
          message={overviewQuery.error.message}
          onRetry={() => overviewQuery.refetch()}
        />
      )}

      {/* Header bar: Research status, last successful run, next slot, controls */}
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 flex flex-col xl:flex-row xl:items-center justify-between gap-4">
        <div className="space-y-1.5">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
            <ShieldCheck className="w-4 h-4 text-emerald-500 shrink-0" />
            <span>Intelligent Trending Product Discovery V2</span>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
            Last successful research: <span className="text-slate-800 dark:text-slate-200 font-medium">{formatIst(data?.scheduler.last_successful_research_at)}</span>
            {' · '}
            Next IST slot: <span className="text-slate-800 dark:text-slate-200 font-medium">{data?.scheduler.next_research_at_ist ? formatIst(data.scheduler.next_research_at_ist) : 'No slots enabled'}</span>
            {' · '}
            Daily target: <span className="text-slate-800 dark:text-slate-200 font-medium">{data?.daily_plan_summary.image_quota ?? 6} images + {data?.daily_plan_summary.reel_quota ?? 2} music-only Reels</span>
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap shrink-0">
          <button
            type="button"
            onClick={() => setAddUrlOpen(true)}
            className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Product URL
          </button>
          <button
            type="button"
            onClick={() => setConfigOpen((v) => !v)}
            disabled={!data}
            className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap"
          >
            <Settings2 className="w-3.5 h-3.5" />
            Categories &amp; Schedule
          </button>
          <button
            type="button"
            onClick={() => researchMutation.mutate()}
            disabled={researchMutation.isPending}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 whitespace-nowrap"
          >
            {researchMutation.isPending ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <RefreshCw className="w-3.5 h-3.5" />
            )}
            Research Now
          </button>
        </div>
      </div>

      {/* Collapsible 11-Category Toggles & IST Research Schedule Panel */}
      {configOpen && data && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-5">
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                Enabled Product Categories ({data.config.enabled_categories.length}/{data.categories.length})
              </h3>
              {configMutation.isPending && <Loader2 className="w-3.5 h-3.5 animate-spin text-emerald-500" />}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-2 text-xs">
              {data.categories.map((cat) => (
                <label
                  key={cat.slug}
                  className="flex items-center justify-between gap-2 px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-800 cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/40"
                >
                  <span className="truncate">{cat.label}</span>
                  <input
                    type="checkbox"
                    checked={cat.enabled}
                    disabled={configMutation.isPending}
                    onChange={() => toggleCategory(cat.slug)}
                    className="w-4 h-4 accent-emerald-600 shrink-0"
                  />
                </label>
              ))}
            </div>
          </div>

          <div className="pt-4 border-t border-slate-200/80 dark:border-slate-800/80 grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            <div className="space-y-2">
              <p className="font-semibold text-slate-700 dark:text-slate-200">
                Daily Automated Research Slots (IST)
              </p>
              <div className="flex items-center gap-3 flex-wrap">
                {data.scheduler.available_slots_ist.map((slot) => {
                  const checked = data.scheduler.enabled_slots_ist.includes(slot);
                  return (
                    <label
                      key={slot}
                      className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-800 cursor-pointer tabular-nums"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={configMutation.isPending}
                        onChange={() => toggleSlot(slot)}
                        className="w-3.5 h-3.5 accent-emerald-600"
                      />
                      <span>{slot} IST</span>
                    </label>
                  );
                })}
              </div>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Scheduled runs respect workspace automation ({data.scheduler.automation_enabled ? 'enabled' : 'disabled'}) and global pause ({data.scheduler.global_pause ? 'paused' : 'active'}).
              </p>
            </div>

            <div className="space-y-2.5">
              <label className="flex items-center justify-between gap-3 cursor-pointer">
                <span>Send Telegram Affiliate Link Requests automatically</span>
                <input
                  type="checkbox"
                  checked={data.config.telegram_link_requests_enabled}
                  disabled={configMutation.isPending}
                  onChange={(e) =>
                    configMutation.mutate({ telegram_link_requests_enabled: e.target.checked })
                  }
                  className="w-4 h-4 accent-emerald-600 shrink-0"
                />
              </label>
              <label className="flex items-center justify-between gap-3 cursor-pointer">
                <span>Flag missing authorized media automatically</span>
                <input
                  type="checkbox"
                  checked={data.config.auto_media_check_enabled}
                  disabled={configMutation.isPending}
                  onChange={(e) =>
                    configMutation.mutate({ auto_media_check_enabled: e.target.checked })
                  }
                  className="w-4 h-4 accent-emerald-600 shrink-0"
                />
              </label>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Telegram status: {data.telegram.ready ? `Ready (${data.telegram.masked_destination})` : 'Not configured in Integrations'}
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Honest Authorized Source Availability Strip */}
      {data && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
          {data.sources.map((src) => (
            <div
              key={src.id}
              className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-3.5 space-y-1"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-900 dark:text-slate-100 truncate">
                  {src.name}
                </span>
              </div>
              <p className={`text-[11px] font-medium capitalize ${statusTextTone(src.status)}`}>
                {src.status.replace(/_/g, ' ')} · <span className="tabular-nums">{src.item_count}</span>
              </p>
              <p className="text-[11px] text-slate-500 dark:text-slate-400 leading-snug line-clamp-2">
                {src.detail}
              </p>
            </div>
          ))}
        </div>
      )}

      {/* Free Official Google Trends India RSS Health & Unmatched Research Opportunities */}
      {data && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
                <TrendingUp className="w-4 h-4 text-blue-500 shrink-0" />
                <span>Google Trends India RSS</span>
              </div>
              <p className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                Status:{' '}
                <span className={`font-medium capitalize ${statusTextTone(data.google_trends_health?.status ?? 'not_synced')}`}>
                  {(data.google_trends_health?.status ?? 'not_synced').replace(/_/g, ' ')}
                </span>
                {' · '}
                Last synced:{' '}
                <span className="text-slate-700 dark:text-slate-200">
                  {formatIst(data.google_trends_health?.last_success_at ?? data.google_trends_health?.last_fetched_at)}
                </span>
                {' · '}
                Cache TTL: {data.google_trends_health?.cache_ttl_minutes ?? 90} min
              </p>
              <p className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                Parsed: <span className="text-slate-700 dark:text-slate-200 font-medium">{data.google_trends_health?.raw_items_count ?? 0}</span>
                {' · '}
                Filtered (product): <span className="text-slate-700 dark:text-slate-200 font-medium">{data.google_trends_health?.product_trends_count ?? 0}</span>
                {' · '}
                Matched: <span className="text-slate-700 dark:text-slate-200 font-medium">{data.google_trends_health?.matched_catalog_count ?? 0}</span>
                {' · '}
                Unmatched: <span className="text-slate-700 dark:text-slate-200 font-medium">{data.google_trends_health?.unmatched_trends_count ?? 0}</span>
                {' · '}
                Saved opportunities: <span className="text-slate-700 dark:text-slate-200 font-medium">{data.trend_opportunities?.length ?? 0}</span>
              </p>
              {data.google_trends_health?.sync_outcome === 'no_product_trends' && (
                <p className="text-[11px] text-emerald-700 dark:text-emerald-300">
                  Last sync succeeded ({data.google_trends_health.raw_items_count} trend(s) parsed, 0 matched your enabled product categories). No opportunities were fabricated.
                </p>
              )}
              <p className="text-[11px] text-amber-700 dark:text-amber-300">
                Trending search interest only — NOT verified product sales. Unmatched keywords require a real product URL, manual affiliate link, verified identity, and authorized media before content generation.
              </p>
              {data.google_trends_health?.last_error && (
                <p className="text-[11px] text-rose-600 dark:text-rose-400">
                  Last error: {data.google_trends_health.last_error}
                </p>
              )}
            </div>

            <button
              type="button"
              onClick={() => trendsSyncMutation.mutate(true)}
              disabled={trendsSyncMutation.isPending}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap self-start lg:self-auto"
            >
              {trendsSyncMutation.isPending ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <RefreshCw className="w-3.5 h-3.5" />
              )}
              Sync Google Trends
            </button>
          </div>

          {data.trend_opportunities && data.trend_opportunities.length > 0 ? (
            <div className="divide-y divide-slate-100 dark:divide-slate-800/70 border-t border-slate-100 dark:border-slate-800/70">
              {data.trend_opportunities.slice(0, 8).map((opp) => {
                const amazonHref = safeHref(opp.amazon_search_url);
                const sourceHref = safeHref(opp.source_url);
                return (
                  <div
                    key={opp.opportunity_id}
                    className="py-3 flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <p className="font-semibold text-slate-900 dark:text-slate-100 truncate">
                        {opp.query}
                      </p>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                        {opp.category_v2_label || 'Uncategorized'}
                        {' · '}
                        Search interest: {opp.approx_traffic_label || 'range unavailable'} (not sales)
                        {' · '}
                        {formatIst(opp.published_at)}
                      </p>
                      <p className="text-[11px] text-amber-700 dark:text-amber-300">
                        Research opportunity only · Manual affiliate link, verified identity &amp; authorized media required — content generation blocked.
                      </p>
                    </div>
                    <div className="flex items-center gap-2 shrink-0 flex-wrap">
                      {amazonHref && (
                        <a
                          href={amazonHref}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-slate-300 dark:border-slate-700 text-blue-600 dark:text-blue-400 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
                        >
                          <ExternalLink className="w-3 h-3" />
                          Amazon Search
                        </a>
                      )}
                      {sourceHref && (
                        <a
                          href={sourceHref}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
                        >
                          Source
                        </a>
                      )}
                      <button
                        type="button"
                        onClick={() => {
                          setUrlForm((prev) => ({
                            ...prev,
                            title: opp.query,
                            description: `Researched from Google Trends RSS (India) search interest signal (${opp.approx_traffic_label || 'traffic range unavailable'}).`,
                          }));
                          setAddUrlOpen(true);
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-emerald-500/40 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 whitespace-nowrap"
                      >
                        <Plus className="w-3 h-3" />
                        Add Product URL
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <p className="text-[11px] text-slate-500 dark:text-slate-400 border-t border-slate-100 dark:border-slate-800/70 pt-3">
              {data.google_trends_health?.status === 'healthy' || data.google_trends_health?.status === 'stale'
                ? 'Last successful sync returned 0 unmatched product-related research opportunities. No items were fabricated.'
                : 'No unmatched Google Trends research opportunities recorded yet. Sync the feed or wait for the next 06:00 / 12:00 / 18:00 IST run.'}
            </p>
          )}
        </div>
      )}

      {/* Intelligent Product Research V3: 5 Tabs + Seasonal Calendar + 10/day Telegram */}
      {isLive && (
        <ResearchV3Panel
          apiBaseUrl={apiBaseUrl!}
          workspaceId={liveWorkspaceId!}
          category={v2Category}
          onAddProductKeyword={(keyword, reason) => {
            setUrlForm((prev) => ({ ...prev, title: keyword, description: reason }));
            setAddUrlOpen(true);
          }}
          onSelectProduct={onSelectProduct}
          onMessage={(tone, text) => {
            setPanelMsg({ tone, text });
            if (tone === 'ok') onNotify?.(text);
          }}
          onDataChanged={() => {
            void invalidateAll();
          }}
        />
      )}

      {/* Smart Affiliate Link Intake V4: 10-Stage Onboarding Pipeline */}
      {isLive && (
        <ProductOnboardingPipelinePanel
          apiBaseUrl={apiBaseUrl!}
          workspaceId={liveWorkspaceId!}
          onSelectProduct={onSelectProduct}
          onMessage={(tone, text) => {
            setPanelMsg({ tone, text });
            if (tone === 'ok') onNotify?.(text);
          }}
          onDataChanged={() => {
            void invalidateAll();
          }}
        />
      )}

      {/* Status Tabs + Category Filter */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 border-b border-slate-200 dark:border-slate-800 pb-3">
        <div className="flex items-center gap-1.5 flex-wrap">
          {STATUS_TABS.map((tab) => {
            const count = data?.bucket_counts[tab.key] ?? 0;
            const active = statusTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setStatusTab(tab.key)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap tabular-nums ${
                  active
                    ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                    : 'text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800/70'
                }`}
              >
                {tab.label} ({count})
              </button>
            );
          })}
        </div>

        <select
          aria-label="Filter by Discovery V2 category"
          value={v2Category}
          onChange={(e) => setV2Category(e.target.value)}
          className="px-3 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700 text-slate-800 dark:text-slate-200"
        >
          <option value="all">All 11 categories</option>
          {(data?.categories ?? []).map((cat) => (
            <option key={cat.slug} value={cat.slug}>
              {cat.label}
              {cat.enabled ? '' : ' (disabled)'}
            </option>
          ))}
        </select>
      </div>

      {/* Product Opportunity Cards */}
      {overviewQuery.isPending ? (
        <div className="flex items-center justify-center py-12 text-xs text-slate-500 gap-2">
          <Loader2 className="w-4 h-4 animate-spin" />
          Loading live Discovery V2 opportunities...
        </div>
      ) : !data || data.products.length === 0 ? (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-8 text-center space-y-2">
          <p className="text-sm font-semibold text-slate-800 dark:text-slate-200">
            No products in this view
          </p>
          <p className="text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto">
            Import a product CSV, add an authorized product URL candidate, or switch status/category filters. External trending products are never fabricated when no authorized feed is connected.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {data.products.map((item) => {
            const isExpanded = expandedId === item.id;
            const safeSrcUrl = safeHref(item.source_url);
            const draftUrl = linkInputs[item.id] ?? '';
            const score = item.opportunity.opportunity_score;

            return (
              <div
                key={item.id}
                className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-4 space-y-3"
              >
                {/* Top row */}
                <div className="flex items-start gap-3">
                  {item.image_url ? (
                    <SafeImage
                      src={item.image_url}
                      alt={item.title}
                      fallbackLabel="Media"
                      className="w-16 h-16 rounded-lg object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                    />
                  ) : (
                    <div className="w-16 h-16 rounded-lg border border-dashed border-amber-500/40 bg-amber-500/5 flex flex-col items-center justify-center text-[10px] text-amber-700 dark:text-amber-300 shrink-0 px-1 text-center">
                      <ImageOff className="w-4 h-4 mb-0.5" />
                      No media
                    </div>
                  )}

                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onSelectProduct(item.id)}
                        className="text-sm font-semibold text-left text-slate-900 dark:text-slate-100 hover:underline line-clamp-2"
                      >
                        {item.title}
                      </button>
                      <div className="text-right shrink-0 tabular-nums">
                        <p className="text-base font-bold leading-none text-slate-900 dark:text-slate-100">
                          {score !== null ? score : '—'}
                          <span className="text-[11px] font-normal text-slate-400">/100</span>
                        </p>
                        <p className="text-[10px] text-slate-500 capitalize">
                          {item.opportunity.confidence} conf.
                        </p>
                      </div>
                    </div>

                    <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate tabular-nums">
                      <span className={`font-medium ${bucketTextTone(item.bucket)}`}>
                        {bucketLabel(item.bucket)}
                      </span>
                      {' · '}
                      {item.category_v2_label}
                      {' · '}
                      {item.merchant}
                      {' · '}
                      {item.public_price_display}
                      {item.asin ? ` · ${item.asin}` : ''}
                    </p>
                  </div>
                </div>

                {/* Recommendation reason & honest warnings */}
                <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
                  {item.opportunity.recommendation_reason}
                </p>

                {item.trend_evidence && (
                  <p className="text-[11px] text-blue-700 dark:text-blue-300 leading-snug">
                    Search interest match: &ldquo;{item.trend_evidence.query}&rdquo;
                    {item.trend_evidence.approx_traffic_label
                      ? ` (${item.trend_evidence.approx_traffic_label})`
                      : ''}
                    {' · '}Google Trends RSS (India) — search interest only, not verified sales.
                  </p>
                )}

                {(item.is_duplicate || item.recently_promoted || item.rejected_reason || !item.media_check.ready_for_content) && (
                  <div className="text-[11px] text-amber-700 dark:text-amber-300 space-y-0.5">
                    {!item.media_check.ready_for_content && (
                      <p className="flex items-center gap-1.5">
                        <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                        <span>Media Required: {item.media_check.reason} (Reel creation blocked)</span>
                      </p>
                    )}
                    {item.is_duplicate && <p>Duplicate SKU, canonical URL, or title detected.</p>}
                    {item.recently_promoted && <p>Recently promoted inside dedup window.</p>}
                    {item.rejected_reason && <p className="text-rose-600 dark:text-rose-400">Rejected: {item.rejected_reason}</p>}
                  </div>
                )}

                {/* Manual affiliate link submission form */}
                {item.bucket !== 'rejected' && (
                  <div className="pt-2 border-t border-slate-100 dark:border-slate-800/70 space-y-2">
                    <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-400">
                      {item.affiliate_link_pending
                        ? 'Submit your affiliate link (HTTPS, matched to this product)'
                        : 'Update owner affiliate link'}
                    </label>
                    <div className="flex items-center gap-2">
                      <input
                        type="url"
                        value={draftUrl}
                        onChange={(e) =>
                          setLinkInputs((prev) => ({ ...prev, [item.id]: e.target.value }))
                        }
                        placeholder={item.affiliate_url || 'https://link.amazon/..., https://amzn.to/..., or merchant link'}
                        className="flex-1 min-w-0 px-2.5 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono"
                      />
                      <button
                        type="button"
                        disabled={!draftUrl.trim() || submitLinkMutation.isPending}
                        onClick={() =>
                          submitLinkMutation.mutate({ productId: item.id, url: draftUrl.trim() })
                        }
                        className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 whitespace-nowrap"
                      >
                        <Link2 className="w-3.5 h-3.5" />
                        Save
                      </button>
                    </div>
                  </div>
                )}

                {/* Action strip */}
                <div className="flex items-center justify-between gap-2 flex-wrap pt-1 text-xs">
                  <div className="flex items-center gap-2 flex-wrap">
                    <button
                      type="button"
                      onClick={() => setExpandedId(isExpanded ? null : item.id)}
                      className="inline-flex items-center gap-1 text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white"
                    >
                      {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                      Evidence ({item.opportunity.available_weight}% verified)
                    </button>
                    {safeSrcUrl && (
                      <a
                        href={safeSrcUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-blue-600 dark:text-blue-400 hover:underline"
                      >
                        <ExternalLink className="w-3 h-3" />
                        Original URL
                      </a>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {item.bucket !== 'rejected' && (
                      <>
                        <button
                          type="button"
                          onClick={() => requestTelegramMutation.mutate(item.id)}
                          disabled={requestTelegramMutation.isPending}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                          title="Send affiliate link request via Telegram"
                        >
                          <Send className="w-3 h-3" />
                          Telegram
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            rejectMutation.mutate({
                              productId: item.id,
                              reason: 'Rejected during Discovery V2 review.',
                            })
                          }
                          disabled={rejectMutation.isPending}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-rose-500/30 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10"
                        >
                          <Trash2 className="w-3 h-3" />
                          Reject
                        </button>
                      </>
                    )}
                    {item.bucket === 'rejected' && (
                      <button
                        type="button"
                        onClick={() =>
                          rejectMutation.mutate({ productId: item.id, reason: '', restore: true })
                        }
                        disabled={rejectMutation.isPending}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-emerald-500/30 text-emerald-600 dark:text-emerald-400 hover:bg-emerald-500/10"
                      >
                        <RotateCcw className="w-3 h-3" />
                        Restore
                      </button>
                    )}
                  </div>
                </div>

                {/* Expandable transparent 6-factor scoring evidence */}
                {isExpanded && (
                  <div className="pt-3 border-t border-slate-200/70 dark:border-slate-800/70 space-y-2">
                    <p className="text-[11px] font-semibold text-slate-600 dark:text-slate-300">
                      Transparent Trend Evidence Breakdown (Unavailable ≠ 0)
                    </p>
                    <div className="space-y-1.5 text-[11px]">
                      {EVIDENCE_LABELS.map(({ key, label }) => {
                        const ev = item.opportunity.evidence[key];
                        return (
                          <div
                            key={key}
                            className="flex items-start justify-between gap-3 py-1 border-b border-slate-100 dark:border-slate-800/50 last:border-b-0"
                          >
                            <div className="min-w-0">
                              <p className="font-medium text-slate-800 dark:text-slate-200">
                                {label} ({ev.weight}%)
                              </p>
                              <p className="text-slate-500 dark:text-slate-400">{ev.detail}</p>
                            </div>
                            <span
                              className={`font-mono tabular-nums shrink-0 ${
                                ev.status === 'unavailable'
                                  ? 'text-amber-600 dark:text-amber-400'
                                  : 'text-emerald-600 dark:text-emerald-400'
                              }`}
                            >
                              {ev.status === 'unavailable' ? 'Unavailable' : `${ev.score}/100`}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Research History */}
      {data && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold">
              <Clock className="w-4 h-4 text-blue-500" />
              <span>Research &amp; Link Activity History</span>
            </div>
            <span className="text-xs text-slate-500 tabular-nums">
              {data.research_history.length} recent event(s)
            </span>
          </div>
          {data.research_history.length === 0 ? (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              No Discovery V2 research runs recorded yet. Click Research Now to execute the first pass.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left">
                <thead>
                  <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500">
                    <th className="py-2 pr-4 font-medium">When (IST)</th>
                    <th className="py-2 pr-4 font-medium">Event</th>
                    <th className="py-2 font-medium">Summary</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                  {data.research_history.slice(0, 12).map((row) => (
                    <tr key={row.id}>
                      <td className="py-2 pr-4 whitespace-nowrap font-mono text-[11px] text-slate-500 tabular-nums">
                        {formatIst(row.created_at)}
                      </td>
                      <td className="py-2 pr-4 whitespace-nowrap capitalize text-slate-700 dark:text-slate-300">
                        {row.action.replace(/^product\./, '').replace(/[._]/g, ' ')}
                      </td>
                      <td className="py-2 text-slate-600 dark:text-slate-300">{row.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Add Product URL Candidate Modal */}
      {addUrlOpen && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/60 flex items-center justify-center p-4"
          onClick={() => setAddUrlOpen(false)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold">Add Product URL Candidate</h3>
              <button
                type="button"
                onClick={() => setAddUrlOpen(false)}
                className="p-1 text-slate-400 hover:text-slate-200"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Adds a candidate without scraping Amazon pages. You will submit your own affiliate link afterwards.
            </p>
            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-slate-600 dark:text-slate-300 mb-1">Original Product URL *</label>
                <input
                  type="url"
                  value={urlForm.source_url}
                  onChange={(e) => setUrlForm({ ...urlForm, source_url: e.target.value })}
                  placeholder="https://www.amazon.in/dp/B0..."
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono"
                />
              </div>
              <div>
                <label className="block text-slate-600 dark:text-slate-300 mb-1">Product Title *</label>
                <input
                  type="text"
                  value={urlForm.title}
                  onChange={(e) => setUrlForm({ ...urlForm, title: e.target.value })}
                  placeholder="Verified product name"
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-slate-600 dark:text-slate-300 mb-1">Merchant</label>
                  <input
                    type="text"
                    value={urlForm.merchant}
                    onChange={(e) => setUrlForm({ ...urlForm, merchant: e.target.value })}
                    placeholder="Auto-detected"
                    className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                  />
                </div>
                <div>
                  <label className="block text-slate-600 dark:text-slate-300 mb-1">Price (optional)</label>
                  <input
                    type="number"
                    min="0"
                    step="0.01"
                    value={urlForm.current_price}
                    onChange={(e) => setUrlForm({ ...urlForm, current_price: e.target.value })}
                    placeholder="0.00"
                    className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono"
                  />
                </div>
              </div>
              <div>
                <label className="block text-slate-600 dark:text-slate-300 mb-1">Verified Specs / Description</label>
                <textarea
                  rows={3}
                  value={urlForm.description}
                  onChange={(e) => setUrlForm({ ...urlForm, description: e.target.value })}
                  placeholder="Key verified product features..."
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setAddUrlOpen(false)}
                className="px-3.5 py-2 text-xs rounded-lg border border-slate-300 dark:border-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={addUrlMutation.isPending || !urlForm.source_url.trim() || !urlForm.title.trim()}
                onClick={() => addUrlMutation.mutate()}
                className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
              >
                {addUrlMutation.isPending ? 'Adding...' : 'Add Candidate'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

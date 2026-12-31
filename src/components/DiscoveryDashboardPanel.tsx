import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Film,
  Image as ImageIcon,
  Layers,
  Loader2,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react';
import {
  DiscoveryOverviewResponse,
  DiscoveryScoringConfig,
  fetchDiscoveryOverview,
  runWorkspaceDiscovery,
  saveDiscoveryScoringConfig,
} from '../lib/api';
import { AppRoute, Product } from '../types';
import { computeProductReadiness } from '../lib/templates';
import { ErrorBanner, ProgressBar, ReadinessMeter, SafeImage } from './ui';

interface DiscoveryPanelProps {
  apiBaseUrl?: string;
  liveWorkspaceId?: string | null;
  products: Product[];
  selectedCategory: string;
  onSelectProduct: (id: string) => void;
  onNavigate?: (route: AppRoute) => void;
  onNotify?: (msg: string) => void;
}

export function DiscoveryDashboardPanel({
  apiBaseUrl,
  liveWorkspaceId,
  products,
  selectedCategory,
  onSelectProduct,
  onNavigate,
  onNotify,
}: DiscoveryPanelProps) {
  const queryClient = useQueryClient();
  const isLive = Boolean(liveWorkspaceId && apiBaseUrl);

  const [scoringOpen, setScoringOpen] = useState(false);
  const [draftConfig, setDraftConfig] = useState<DiscoveryScoringConfig | null>(null);
  const [panelMsg, setPanelMsg] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);

  const overviewQuery = useQuery<DiscoveryOverviewResponse, Error>({
    queryKey: ['discovery-overview', apiBaseUrl, liveWorkspaceId, selectedCategory],
    queryFn: () => fetchDiscoveryOverview(apiBaseUrl!, liveWorkspaceId!, selectedCategory),
    enabled: isLive,
  });

  const runMutation = useMutation({
    mutationFn: () => runWorkspaceDiscovery(apiBaseUrl!, liveWorkspaceId!),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['discovery-overview'] });
      queryClient.invalidateQueries({ queryKey: ['workspace-products'] });
      const msg = `Discovery complete: ${res.exclusions.expired_excluded} expired and ${res.exclusions.unavailable_excluded} unavailable excluded. Plan ready: ${res.daily_plan.selected_images.length} image + ${res.daily_plan.selected_reels.length} music-only Reel candidates.`;
      setPanelMsg({ tone: 'ok', text: msg });
      onNotify?.(msg);
    },
    onError: (err: Error) => {
      setPanelMsg({ tone: 'err', text: err.message });
    },
  });

  const saveScoringMutation = useMutation({
    mutationFn: (cfg: DiscoveryScoringConfig) =>
      saveDiscoveryScoringConfig(apiBaseUrl!, liveWorkspaceId!, cfg),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['discovery-overview'] });
      setScoringOpen(false);
      setPanelMsg({ tone: 'ok', text: 'Selection scoring weights saved for this workspace.' });
      onNotify?.('Updated discovery scoring rules.');
    },
    onError: (err: Error) => {
      setPanelMsg({ tone: 'err', text: err.message });
    },
  });

  const data = overviewQuery.data;

  // Honest preview summary when unauthenticated
  const previewSources = [
    {
      id: 'official_api',
      name: 'Optional Affiliate APIs',
      status: 'disabled_by_default',
      detail: 'Optional & disabled by default in Strict Free Mode (₹0 budget). Manual links stay active.',
      item_count: 0,
    },
    {
      id: 'external_trending',
      name: 'External Trending Research',
      status: 'unavailable',
      detail: 'Unavailable without authorized free feeds — trending products are never fabricated.',
      item_count: 0,
    },
    {
      id: 'csv_import',
      name: 'CSV Product Imports',
      status: 'ready',
      detail: 'Free UTF-8 importer deduplicating by SKU, canonical URL, and title.',
      item_count: 0,
    },
    {
      id: 'manual_entry',
      name: 'Manual Product & Link Entry',
      status: 'ready',
      detail: 'Saves verified drafts and manual Amazon links with Cloudinary media.',
      item_count: products.length,
    },
  ];

  const previewRecommended = products
    .map((p) => ({
      product: p,
      readiness: computeProductReadiness(p),
    }))
    .sort((a, b) => b.readiness.score - a.readiness.score)
    .slice(0, 4);

  const openScoringModal = () => {
    if (!data?.scoring_config) return;
    setDraftConfig({
      ...data.scoring_config,
      weights: { ...data.scoring_config.weights },
    });
    setScoringOpen(true);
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
          <button onClick={() => setPanelMsg(null)} className="underline shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {isLive && overviewQuery.isError && (
        <ErrorBanner
          message={overviewQuery.error.message}
          onRetry={() => overviewQuery.refetch()}
        />
      )}

      {/* Header bar: safeguards + next discovery + controls */}
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-slate-100">
            <ShieldCheck className="w-4 h-4 text-emerald-500 shrink-0" />
            <span>Safe Product Discovery & Daily 6 + 2 Selection Engine (Strict Free Mode · ₹0/mo)</span>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Authorized free sources only · Unavailable research sources never fabricate trending products · FFmpeg music-only Reels ·{' '}
            <span className="font-mono">
              Next discovery:{' '}
              {data?.next_discovery_at_ist
                ? new Date(data.next_discovery_at_ist).toLocaleString('en-IN', {
                    timeZone: 'Asia/Kolkata',
                    dateStyle: 'medium',
                    timeStyle: 'short',
                  })
                : '08:00 / 20:00 IST'}
            </span>
          </p>
        </div>
        {isLive && (
          <div className="flex items-center gap-2 flex-wrap shrink-0">
            <button
              onClick={openScoringModal}
              disabled={!data}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" />
              Scoring Rules
            </button>
            <button
              onClick={() => runMutation.mutate()}
              disabled={runMutation.isPending}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 whitespace-nowrap"
            >
              {runMutation.isPending ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <RefreshCw className="w-3.5 h-3.5" />
              )}
              Run Safe Discovery
            </button>
          </div>
        )}
      </div>

      {/* Sources Status Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
        {(isLive ? (data?.sources ?? []) : previewSources).map((src) => (
          <div
            key={src.id}
            className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-4 space-y-1.5"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-slate-900 dark:text-slate-100 truncate">
                {src.name}
              </span>
              <span
                className={`text-[10px] font-medium whitespace-nowrap ${
                  src.status === 'connected' || src.status === 'ready'
                    ? 'text-emerald-600 dark:text-emerald-400'
                    : src.status === 'pending_setup' || src.status === 'unavailable'
                      ? 'text-amber-600 dark:text-amber-400'
                      : 'text-slate-500 dark:text-slate-400'
                }`}
              >
                {src.status.replace(/_/g, ' ')}
              </span>
            </div>
            <p className="text-[11px] text-slate-500 dark:text-slate-400 leading-snug line-clamp-2">
              {src.detail}
            </p>
            <p className="text-[11px] font-mono tabular-nums text-slate-700 dark:text-slate-300">
              {src.item_count} record(s)
            </p>
          </div>
        ))}
      </div>

      {isLive && (data?.unavailable_sources?.length ?? 0) > 0 && (
        <div className="p-3.5 rounded-xl border border-amber-500/30 bg-amber-500/5 text-xs text-amber-800 dark:text-amber-200 space-y-1">
          <div className="font-semibold inline-flex items-center gap-1.5">
            <AlertTriangle className="w-3.5 h-3.5 text-amber-500 shrink-0" />
            <span>Unavailable / Optional Paid Research Sources (Not Fabricated)</span>
          </div>
          {data!.unavailable_sources!.map((item) => (
            <p key={item.id} className="text-[11px] opacity-90">
              <strong>{item.name}:</strong> {item.reason}
            </p>
          ))}
        </div>
      )}

      {/* Daily 6-Image + 2-Music-Only-Reel Selection Plan + Duplicates + Recommended */}
      {isLive && data ? (
        <div className="space-y-5">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Daily Plan */}
          <div className="lg:col-span-7 bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-violet-500" />
                <h3 className="text-sm font-semibold">Today&apos;s Automatic Selection Plan</h3>
              </div>
              <span className="text-[11px] font-mono tabular-nums text-slate-500">
                {data.daily_plan.selected_images.length}/{data.daily_plan.image_quota} images ·{' '}
                {data.daily_plan.selected_reels.length}/{data.daily_plan.reel_quota} Reels
              </span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div className="space-y-2">
                <div className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300 font-medium">
                  <Film className="w-3.5 h-3.5 text-violet-500" />
                  <span>Music-only Reels (max {data.daily_plan.reel_quota})</span>
                </div>
                {data.daily_plan.selected_reels.length === 0 ? (
                  <p className="text-[11px] text-slate-500 dark:text-slate-400 py-2">
                    No approved products currently pass Reel eligibility & dedup checks.
                  </p>
                ) : (
                  <div className="space-y-1.5">
                    {data.daily_plan.selected_reels.map((item) => (
                      <button
                        key={item.id}
                        onClick={() => onSelectProduct(item.id)}
                        className="w-full p-2.5 rounded-lg border border-slate-200 dark:border-slate-800 hover:border-violet-500/40 text-left flex items-center justify-between gap-2"
                      >
                        <div className="min-w-0">
                          <p className="font-medium truncate">{item.title}</p>
                          <p className="text-[10px] text-slate-500 capitalize">
                            {item.category.replace('_', ' ')} · music-only · no TTS
                          </p>
                        </div>
                        <span className="font-mono text-[11px] text-emerald-600 dark:text-emerald-400 shrink-0 tabular-nums">
                          {item.eligibility.score}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div className="space-y-2">
                <div className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300 font-medium">
                  <ImageIcon className="w-3.5 h-3.5 text-blue-500" />
                  <span>Image Posts (max {data.daily_plan.image_quota})</span>
                </div>
                {data.daily_plan.selected_images.length === 0 ? (
                  <p className="text-[11px] text-slate-500 dark:text-slate-400 py-2">
                    Approve verified products with specs to populate daily image slots.
                  </p>
                ) : (
                  <div className="space-y-1.5 max-h-48 overflow-y-auto">
                    {data.daily_plan.selected_images.map((item) => (
                      <button
                        key={item.id}
                        onClick={() => onSelectProduct(item.id)}
                        className="w-full p-2.5 rounded-lg border border-slate-200 dark:border-slate-800 hover:border-blue-500/40 text-left flex items-center justify-between gap-2"
                      >
                        <div className="min-w-0">
                          <p className="font-medium truncate">{item.title}</p>
                          <p className="text-[10px] text-slate-500 capitalize">
                            {item.category.replace('_', ' ')} · 1080×1080
                          </p>
                        </div>
                        <span className="font-mono text-[11px] text-emerald-600 dark:text-emerald-400 shrink-0 tabular-nums">
                          {item.eligibility.score}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {data.daily_plan.skipped.length > 0 && (
              <div className="pt-3 border-t border-slate-100 dark:border-slate-800/70 space-y-1.5">
                <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                  Skipped by safeguards ({data.daily_plan.skipped.length})
                </p>
                <div className="space-y-1 max-h-28 overflow-y-auto text-[11px]">
                  {data.daily_plan.skipped.slice(0, 6).map((sk) => (
                    <div key={sk.product_id} className="flex items-center justify-between gap-2 text-slate-600 dark:text-slate-400">
                      <span className="truncate">{sk.title}</span>
                      <span className="text-amber-600 dark:text-amber-400 shrink-0 truncate max-w-[220px]">
                        {sk.reason}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Duplicates + Import History */}
          <div className="lg:col-span-5 space-y-4">
            <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-sm font-semibold">
                  <Layers className="w-4 h-4 text-amber-500" />
                  <span>Duplicate Detection</span>
                </div>
                <span className="text-xs font-mono tabular-nums text-slate-500">
                  {data.duplicate_count} duplicate(s)
                </span>
              </div>
              {data.duplicate_groups.length === 0 ? (
                <p className="text-xs text-emerald-600 dark:text-emerald-400 flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Zero duplicate SKU, URL, or title groups detected.
                </p>
              ) : (
                <div className="space-y-2 max-h-36 overflow-y-auto text-xs">
                  {data.duplicate_groups.map((grp, idx) => (
                    <div
                      key={`${grp.reason}-${idx}`}
                      className="p-2.5 rounded-lg border border-amber-500/30 bg-amber-500/5 space-y-1"
                    >
                      <p className="font-medium text-amber-700 dark:text-amber-300 capitalize flex items-center gap-1">
                        <AlertTriangle className="w-3 h-3" />
                        {grp.reason.replace(/_/g, ' ')} ({grp.count} products)
                      </p>
                      <p className="text-[11px] text-slate-600 dark:text-slate-400 truncate">
                        {grp.products.map((p) => p.title).join(' · ')}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold">
                <Clock className="w-4 h-4 text-blue-500" />
                <span>Import & Discovery History</span>
              </div>
              {data.import_history.length === 0 ? (
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  No CSV imports or discovery runs logged yet.
                </p>
              ) : (
                <div className="divide-y divide-slate-100 dark:divide-slate-800/60 max-h-40 overflow-y-auto text-xs">
                  {data.import_history.slice(0, 6).map((item) => (
                    <div key={item.id} className="py-2 space-y-0.5">
                      <p className="text-slate-800 dark:text-slate-200 leading-snug">{item.summary}</p>
                      <p className="text-[10px] font-mono text-slate-400">
                        {new Date(item.created_at).toLocaleString('en-IN', {
                          timeZone: 'Asia/Kolkata',
                          dateStyle: 'short',
                          timeStyle: 'short',
                        })}{' '}
                        IST
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Live Recommended Products & Missing Information Checklist */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-7 bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">Recommended Products</h3>
              <span className="text-[11px] font-mono tabular-nums text-slate-500">
                {data.recommended_products.length} eligible
              </span>
            </div>
            {data.recommended_products.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">
                No products currently meet the minimum eligibility score ({data.scoring_config.min_eligibility_score}). Complete missing checklist items below or adjust scoring rules.
              </p>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {data.recommended_products.slice(0, 6).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onSelectProduct(item.id)}
                    className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 hover:border-emerald-500/40 text-left space-y-2 transition-colors"
                  >
                    <div className="flex items-center gap-2.5">
                      <SafeImage
                        src={item.image_url || undefined}
                        alt={item.title}
                        fallbackLabel="Text"
                        className="w-11 h-11 rounded-lg object-cover shrink-0 border border-slate-200 dark:border-slate-800"
                      />
                      <div className="min-w-0 flex-1">
                        <p className="text-xs font-semibold truncate">{item.title}</p>
                        <p className="text-[11px] text-slate-500 truncate">
                          {item.merchant} · {item.public_price_display}
                        </p>
                      </div>
                    </div>
                    <div className="flex items-center justify-between gap-2 text-[11px] text-slate-500">
                      <ReadinessMeter score={item.eligibility.score} />
                      <span className="font-mono tabular-nums shrink-0">
                        {item.click_count_local} clicks
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="lg:col-span-5 bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold">Missing Information Checklist</h3>
              <span className="text-[11px] font-mono tabular-nums text-slate-500">
                {data.scored_products.filter((p) => p.eligibility.missing_checklist.length > 0).length} item(s)
              </span>
            </div>
            {(() => {
              const needsWork = data.scored_products.filter(
                (p) => p.eligibility.missing_checklist.length > 0
              );
              if (needsWork.length === 0) {
                return (
                  <p className="text-xs text-emerald-600 dark:text-emerald-400 flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    All products pass completeness checks.
                  </p>
                );
              }
              return (
                <div className="divide-y divide-slate-100 dark:divide-slate-800/60 max-h-60 overflow-y-auto text-xs">
                  {needsWork.slice(0, 8).map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => onSelectProduct(item.id)}
                      className="w-full py-2.5 text-left space-y-1 hover:bg-slate-50 dark:hover:bg-slate-800/30 rounded px-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium truncate text-slate-800 dark:text-slate-200">
                          {item.title}
                        </span>
                        <span className="font-mono tabular-nums text-[11px] text-amber-600 dark:text-amber-400 shrink-0">
                          {item.eligibility.score}/100
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 line-clamp-2">
                        {item.eligibility.missing_checklist.slice(0, 2).join(' · ')}
                      </p>
                    </button>
                  ))}
                </div>
              );
            })()}
          </div>
        </div>
        </div>
      ) : !isLive ? (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">Recommended products (Preview Scoring)</h3>
            {onNavigate && (
              <button
                onClick={() => onNavigate('integrations')}
                className="text-xs font-medium text-emerald-600 dark:text-emerald-400 hover:underline"
              >
                Sign in for live scoring
              </button>
            )}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {previewRecommended.map(({ product, readiness }) => (
              <button
                key={product.id}
                onClick={() => onSelectProduct(product.id)}
                className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 hover:border-emerald-500/40 text-left space-y-2"
              >
                <div className="flex items-center gap-2.5">
                  <SafeImage
                    src={product.imageUrl}
                    alt={product.title}
                    fallbackLabel="Text"
                    className="w-10 h-10 rounded-lg object-cover shrink-0 border border-slate-200 dark:border-slate-800"
                  />
                  <div className="min-w-0">
                    <p className="text-xs font-semibold truncate">{product.title}</p>
                    <p className="text-[11px] text-slate-500 truncate">{product.merchant}</p>
                  </div>
                </div>
                <ReadinessMeter score={readiness.score} />
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {/* Configurable Scoring Modal */}
      {scoringOpen && draftConfig && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/60 flex items-center justify-center p-4"
          onClick={() => setScoringOpen(false)}
        >
          <div
            className="w-full max-w-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 space-y-4 max-h-[90vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold">Configurable Product Selection Scoring</h3>
              <button
                onClick={() => setScoringOpen(false)}
                className="p-1 rounded text-slate-400 hover:text-slate-200"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Weights are normalized automatically to a 0–100 eligibility score. Saved per workspace inside BrandKit settings.
            </p>
            <div className="grid grid-cols-2 gap-3 text-xs">
              {(Object.keys(draftConfig.weights) as Array<keyof DiscoveryScoringConfig['weights']>).map(
                (key) => (
                  <div key={key} className="space-y-1">
                    <label className="block text-slate-600 dark:text-slate-300 capitalize">
                      {key.replace(/_/g, ' ')} ({draftConfig.weights[key]})
                    </label>
                    <input
                      type="range"
                      min={0}
                      max={50}
                      value={draftConfig.weights[key]}
                      onChange={(e) =>
                        setDraftConfig({
                          ...draftConfig,
                          weights: {
                            ...draftConfig.weights,
                            [key]: Number(e.target.value),
                          },
                        })
                      }
                      className="w-full accent-emerald-600"
                    />
                  </div>
                )
              )}
            </div>
            <div className="grid grid-cols-2 gap-3 pt-2 border-t border-slate-200 dark:border-slate-800 text-xs">
              <div>
                <label className="block text-slate-500 mb-1">Min eligibility score</label>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={draftConfig.min_eligibility_score}
                  onChange={(e) =>
                    setDraftConfig({
                      ...draftConfig,
                      min_eligibility_score: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-1.5 font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </div>
              <div>
                <label className="block text-slate-500 mb-1">Content dedup window (days)</label>
                <input
                  type="number"
                  min={0}
                  max={90}
                  value={draftConfig.dedup_content_window_days}
                  onChange={(e) =>
                    setDraftConfig({
                      ...draftConfig,
                      dedup_content_window_days: Number(e.target.value),
                    })
                  }
                  className="w-full px-3 py-1.5 font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </div>
            </div>
            <div className="space-y-2 text-xs">
              <label className="flex items-center justify-between gap-3 cursor-pointer">
                <span>Require authorized image for auto-selection</span>
                <input
                  type="checkbox"
                  checked={draftConfig.require_authorized_media}
                  onChange={(e) =>
                    setDraftConfig({ ...draftConfig, require_authorized_media: e.target.checked })
                  }
                  className="w-4 h-4 accent-emerald-600"
                />
              </label>
              <label className="flex items-center justify-between gap-3 cursor-pointer">
                <span>Exclude Amazon listings without PA-API</span>
                <input
                  type="checkbox"
                  checked={draftConfig.exclude_amazon_without_api}
                  onChange={(e) =>
                    setDraftConfig({ ...draftConfig, exclude_amazon_without_api: e.target.checked })
                  }
                  className="w-4 h-4 accent-emerald-600"
                />
              </label>
            </div>
            <div className="pt-2 flex justify-end gap-2">
              <button
                onClick={() => setScoringOpen(false)}
                className="px-3.5 py-2 text-xs rounded-lg border border-slate-300 dark:border-slate-700"
              >
                Cancel
              </button>
              <button
                onClick={() => saveScoringMutation.mutate(draftConfig)}
                disabled={saveScoringMutation.isPending}
                className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
              >
                {saveScoringMutation.isPending ? 'Saving...' : 'Save Scoring Rules'}
              </button>
            </div>
            <ProgressBar value={Object.values(draftConfig.weights).reduce((a, b) => a + b, 0)} max={150} tone="emerald" />
          </div>
        </div>
      )}
    </div>
  );
}

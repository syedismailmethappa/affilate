import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  Calendar,
  ExternalLink,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  Send,
} from 'lucide-react';
import {
  fetchResearchV3Overview,
  reclassifyDiscoveryV2GoogleTrends,
  ResearchV3OpportunityItem,
  ResearchV3OverviewResponse,
  ResearchV3SeasonalEvent,
  sendResearchV3TelegramBatch,
  submitDiscoveryV2AffiliateLink,
  updateResearchV3Calendar,
} from '../lib/api';

type ResearchV3Tab =
  | 'live_trends'
  | 'seasonal_opportunities'
  | 'recommended_keywords'
  | 'top_performing'
  | 'affiliate_links_required';

interface ResearchV3PanelProps {
  apiBaseUrl: string;
  workspaceId: string;
  category: string;
  onAddProductKeyword: (keyword: string, reason: string) => void;
  onSelectProduct: (id: string) => void;
  onMessage: (tone: 'ok' | 'err', text: string) => void;
  onDataChanged: () => void;
}

const V3_TABS: Array<{ key: ResearchV3Tab; label: string }> = [
  { key: 'live_trends', label: 'Live Trends' },
  { key: 'seasonal_opportunities', label: 'Seasonal Opportunities' },
  { key: 'recommended_keywords', label: 'Recommended Keywords' },
  { key: 'top_performing', label: 'Top Performing Products' },
  { key: 'affiliate_links_required', label: 'Affiliate Links Required' },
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

export function ResearchV3Panel({
  apiBaseUrl,
  workspaceId,
  category,
  onAddProductKeyword,
  onSelectProduct,
  onMessage,
  onDataChanged,
}: ResearchV3PanelProps) {
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<ResearchV3Tab>('live_trends');
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [linkDrafts, setLinkDrafts] = useState<Record<string, string>>({});

  const v3Query = useQuery<ResearchV3OverviewResponse, Error>({
    queryKey: ['research-v3-overview', apiBaseUrl, workspaceId, category],
    queryFn: () => fetchResearchV3Overview(apiBaseUrl, workspaceId, category),
    staleTime: 0,
    refetchOnMount: 'always',
  });

  const refreshV3 = async () => {
    await queryClient.invalidateQueries({ queryKey: ['research-v3-overview'], refetchType: 'active' });
    onDataChanged();
  };

  const telegramMutation = useMutation({
    mutationFn: () => sendResearchV3TelegramBatch(apiBaseUrl, workspaceId, 10),
    onSuccess: async (res) => {
      await refreshV3();
      if (res.skipped_cap) {
        onMessage('ok', res.reason || 'Daily Telegram recommendation limit reached (10/10).');
        return;
      }
      onMessage(
        'ok',
        `Sent ${res.sent} research recommendation(s) (${res.delivered_telegram} delivered via Telegram). Today: ${res.quota.sent_today}/${res.quota.daily_cap}.`
      );
    },
    onError: (err: Error) => onMessage('err', err.message),
  });

  const reclassifyMutation = useMutation({
    mutationFn: () => reclassifyDiscoveryV2GoogleTrends(apiBaseUrl, workspaceId),
    onSuccess: async (res) => {
      await refreshV3();
      onMessage(
        'ok',
        `Reclassified ${res.scanned} trend(s): ${res.accepted} accepted, ${res.manual_review} manual review, ${res.rejected} rejected (${res.updated} updated). Verified products untouched.`
      );
    },
    onError: (err: Error) => onMessage('err', err.message),
  });

  const calendarMutation = useMutation({
    mutationFn: (events: Array<Partial<ResearchV3SeasonalEvent> & { slug: string }>) =>
      updateResearchV3Calendar(apiBaseUrl, workspaceId, events),
    onSuccess: async () => {
      await refreshV3();
      onMessage('ok', 'Seasonal shopping calendar updated.');
    },
    onError: (err: Error) => onMessage('err', err.message),
  });

  const linkMutation = useMutation({
    mutationFn: ({ productId, url }: { productId: string; url: string }) =>
      submitDiscoveryV2AffiliateLink(apiBaseUrl, workspaceId, productId, url),
    onSuccess: async (_, vars) => {
      setLinkDrafts((prev) => {
        const next = { ...prev };
        delete next[vars.productId];
        return next;
      });
      await refreshV3();
      onMessage('ok', 'Manual affiliate link verified and saved.');
    },
    onError: (err: Error) => onMessage('err', err.message),
  });

  const data = v3Query.data;
  const quota = data?.telegram_daily_quota;

  const countForTab = (key: ResearchV3Tab): number => {
    if (!data) return 0;
    if (key === 'live_trends') return data.live_trends.length;
    if (key === 'seasonal_opportunities') return data.seasonal_opportunities.length;
    if (key === 'recommended_keywords') return data.recommended_keywords.length;
    if (key === 'top_performing') return data.top_performing_products.length;
    return data.affiliate_links_required.length;
  };

  const renderOpportunityRows = (items: ResearchV3OpportunityItem[], emptyText: string) => {
    if (items.length === 0) {
      return (
        <p className="text-xs text-slate-500 dark:text-slate-400 py-6 text-center">
          {emptyText}
        </p>
      );
    }
    return (
      <div className="divide-y divide-slate-100 dark:divide-slate-800/70">
        {items.map((item) => {
          const amazonHref = safeHref(item.amazon_search_url);
          const sourceHref = safeHref(item.source_url);
          return (
            <div
              key={item.opportunity_id}
              className="py-3 flex flex-col md:flex-row md:items-center justify-between gap-3 text-xs"
            >
              <div className="min-w-0 space-y-0.5">
                <p className="font-semibold text-slate-900 dark:text-slate-100 truncate">
                  {item.query}
                </p>
                <p className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                  <span
                    className={
                      item.is_verified_trend
                        ? 'font-medium text-blue-600 dark:text-blue-400'
                        : 'font-medium text-amber-700 dark:text-amber-300'
                    }
                  >
                    {item.is_verified_trend ? 'Verified RSS trend' : 'Heuristic suggestion'}
                  </span>
                  {' · '}
                  {item.category_v2_label || 'General'}
                  {item.intent_confidence
                    ? ` · ${item.intent_confidence} intent${item.intent_score != null ? ` (${item.intent_score}/100)` : ''}`
                    : ''}
                  {item.event_name ? ` · ${item.event_name} (${item.event_phase?.replace(/_/g, ' ')})` : ''}
                  {item.approx_traffic_label ? ` · ${item.approx_traffic_label} searches` : ''}
                </p>
                <p className="text-[11px] text-slate-600 dark:text-slate-300">
                  {item.recommendation_reason}
                </p>
                <p className="text-[11px] text-amber-700 dark:text-amber-300">
                  Manual affiliate link, verified product identity &amp; authorized media required — no ASIN or sales data invented.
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
                  onClick={() => onAddProductKeyword(item.query, item.recommendation_reason)}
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
    );
  };

  return (
    <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="space-y-1">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Intelligent Product Research V3
          </h3>
          <p className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
            Combines verified Google Trends RSS with clearly labeled seasonal &amp; category heuristic suggestions
            {quota ? ` · Daily Telegram alerts: ${quota.sent_today}/${quota.daily_cap} sent today` : ''}
            {' · '}Limits: 6 images + 2 music-only Reels/day
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap shrink-0">
          <button
            type="button"
            onClick={() => reclassifyMutation.mutate()}
            disabled={reclassifyMutation.isPending}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${reclassifyMutation.isPending ? 'animate-spin' : ''}`} />
            Reclassify Trends
          </button>
          <button
            type="button"
            onClick={() => setCalendarOpen((v) => !v)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
          >
            <Calendar className="w-3.5 h-3.5" />
            Seasonal Calendar
          </button>
          <button
            type="button"
            onClick={() => telegramMutation.mutate()}
            disabled={telegramMutation.isPending || (quota?.remaining_today ?? 1) === 0}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50 whitespace-nowrap tabular-nums"
          >
            {telegramMutation.isPending ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Send className="w-3.5 h-3.5" />
            )}
            Send Daily Telegram ({quota ? `${quota.sent_today}/${quota.daily_cap}` : '0/10'})
          </button>
        </div>
      </div>

      {data && (data.manual_review_trends?.length ?? 0) > 0 && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-[11px] text-amber-800 dark:text-amber-300">
          <AlertTriangle className="w-3.5 h-3.5 mt-0.5 shrink-0" />
          <span>
            {data.manual_review_trends!.length} ambiguous trend(s) routed to manual review and held back from Telegram:{' '}
            {data.manual_review_trends!.slice(0, 4).map((t) => t.query).join(', ')}
            {data.manual_review_trends!.length > 4 ? '…' : ''}
          </span>
        </div>
      )}

      {/* Collapsible configurable Indian festival & seasonal shopping calendar */}
      {calendarOpen && data && (
        <div className="border-t border-b border-slate-200 dark:border-slate-800 py-4 space-y-2.5">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
            Indian Festival &amp; Seasonal Shopping Calendar ({data.seasonal_calendar.length} events)
          </p>
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2.5 text-xs">
            {data.seasonal_calendar.map((ev) => (
              <div
                key={ev.slug}
                className="border border-slate-200 dark:border-slate-800 rounded-lg p-3 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-slate-900 dark:text-slate-100 truncate">
                    {ev.name}
                  </span>
                  <input
                    type="checkbox"
                    checked={ev.enabled}
                    disabled={calendarMutation.isPending}
                    onChange={(e) =>
                      calendarMutation.mutate([{ slug: ev.slug, enabled: e.target.checked }])
                    }
                    className="w-4 h-4 accent-emerald-600 shrink-0"
                    aria-label={`Toggle ${ev.name}`}
                  />
                </div>
                <p className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums capitalize">
                  {ev.phase.replace(/_/g, ' ')} · {ev.window_start} → {ev.window_end}
                </p>
                <label className="flex items-center justify-between gap-2 text-[11px] text-slate-600 dark:text-slate-300">
                  <span>Advance prep (days)</span>
                  <input
                    type="number"
                    min={0}
                    max={60}
                    defaultValue={ev.lead_days}
                    onBlur={(e) => {
                      const val = Math.max(0, Math.min(60, Number(e.target.value) || 0));
                      if (val !== ev.lead_days) {
                        calendarMutation.mutate([{ slug: ev.slug, lead_days: val }]);
                      }
                    }}
                    className="w-16 px-2 py-0.5 rounded bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono text-right tabular-nums"
                  />
                </label>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 5 Required Research V3 Tabs */}
      <div className="flex items-center gap-1.5 flex-wrap border-b border-slate-200 dark:border-slate-800 pb-3">
        {V3_TABS.map((tab) => {
          const active = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => setActiveTab(tab.key)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors whitespace-nowrap tabular-nums ${
                active
                  ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                  : 'text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800/70'
              }`}
            >
              {tab.label} ({countForTab(tab.key)})
            </button>
          );
        })}
      </div>

      {v3Query.isPending ? (
        <div className="flex items-center justify-center py-8 text-xs text-slate-500 gap-2">
          <Loader2 className="w-4 h-4 animate-spin" />
          Loading Research V3 insights...
        </div>
      ) : v3Query.isError ? (
        <p className="text-xs text-rose-600 dark:text-rose-400 py-4">
          {v3Query.error.message}
        </p>
      ) : !data ? null : activeTab === 'live_trends' ? (
        renderOpportunityRows(
          data.live_trends,
          'No verified Google Trends RSS product opportunities yet. Sync Google Trends above — heuristic keywords are kept separate in Recommended Keywords.'
        )
      ) : activeTab === 'seasonal_opportunities' ? (
        renderOpportunityRows(
          data.seasonal_opportunities,
          'No active or upcoming seasonal opportunities match your enabled categories and calendar.'
        )
      ) : activeTab === 'recommended_keywords' ? (
        renderOpportunityRows(
          data.recommended_keywords,
          'Enable at least one product category to generate heuristic research keywords.'
        )
      ) : activeTab === 'top_performing' ? (
        data.top_performing_products.length === 0 ? (
          <p className="text-xs text-slate-500 dark:text-slate-400 py-6 text-center">
            No products with verified clicks, Instagram reach/impressions, or ready status yet.
          </p>
        ) : (
          <div className="divide-y divide-slate-100 dark:divide-slate-800/70">
            {data.top_performing_products.map((p) => (
              <div
                key={p.id}
                className="py-3 flex flex-col md:flex-row md:items-center justify-between gap-2 text-xs"
              >
                <div className="min-w-0 space-y-0.5">
                  <button
                    type="button"
                    onClick={() => onSelectProduct(p.id)}
                    className="font-semibold text-slate-900 dark:text-slate-100 hover:underline text-left truncate block"
                  >
                    {p.title}
                  </button>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                    {p.category_v2_label}
                    {' · '}Clicks: {p.click_count_local}
                    {' · '}IG posts: {p.ig_posts}
                    {' · '}IG reach: {p.ig_reach !== null ? p.ig_reach : 'Unavailable'}
                    {' · '}IG impressions: {p.ig_impressions !== null ? p.ig_impressions : 'Unavailable'}
                  </p>
                  {p.repetitive_promotion_warning && (
                    <p className="text-[11px] text-amber-700 dark:text-amber-300 flex items-center gap-1">
                      <AlertTriangle className="w-3 h-3 shrink-0" />
                      Promoted {p.recent_promotion_count} times recently — deprioritized to avoid repetition.
                    </p>
                  )}
                </div>
                <span className="text-[11px] font-mono text-slate-600 dark:text-slate-300 shrink-0">
                  {p.performance_measured ? 'Measured data' : 'No engagement data yet'}
                </span>
              </div>
            ))}
          </div>
        )
      ) : data.affiliate_links_required.length === 0 ? (
        <p className="text-xs text-slate-500 dark:text-slate-400 py-6 text-center">
          No catalog products are currently waiting for a manual affiliate link.
        </p>
      ) : (
        <div className="divide-y divide-slate-100 dark:divide-slate-800/70">
          {data.affiliate_links_required.map((p) => {
            const srcHref = safeHref(p.source_url);
            const draftUrl = linkDrafts[p.id] ?? '';
            return (
              <div key={p.id} className="py-3 space-y-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <button
                      type="button"
                      onClick={() => onSelectProduct(p.id)}
                      className="font-semibold text-slate-900 dark:text-slate-100 hover:underline truncate block"
                    >
                      {p.title}
                    </button>
                    <p className="text-[11px] text-slate-500 dark:text-slate-400">
                      {p.category_v2_label} · {p.merchant} · Manual product-specific affiliate link required
                    </p>
                  </div>
                  {srcHref && (
                    <a
                      href={srcHref}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-[11px] text-blue-600 dark:text-blue-400 hover:underline shrink-0"
                    >
                      <ExternalLink className="w-3 h-3" />
                      Product URL
                    </a>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="url"
                    value={draftUrl}
                    onChange={(e) => setLinkDrafts((prev) => ({ ...prev, [p.id]: e.target.value }))}
                    placeholder="https://link.amazon/..., https://amzn.to/..., or merchant affiliate URL"
                    className="flex-1 min-w-0 px-2.5 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono"
                  />
                  <button
                    type="button"
                    disabled={!draftUrl.trim() || linkMutation.isPending}
                    onClick={() => linkMutation.mutate({ productId: p.id, url: draftUrl.trim() })}
                    className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 whitespace-nowrap"
                  >
                    <Link2 className="w-3.5 h-3.5" />
                    Submit Link
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

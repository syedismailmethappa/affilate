import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  ExternalLink,
  ImagePlus,
  Link2,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import {
  approveIntakeV4Product,
  fetchIntakeV4Pipeline,
  IntakeV4PipelineItem,
  OnboardingStageKeyV4,
  prepareIntakeV4Content,
  rejectIntakeV4Product,
  submitIntakeV4Link,
  submitIntakeV4Media,
} from '../lib/api';

interface ProductOnboardingPipelinePanelProps {
  apiBaseUrl: string;
  workspaceId: string;
  onSelectProduct: (id: string) => void;
  onMessage?: (tone: 'ok' | 'err', text: string) => void;
  onDataChanged?: () => void;
}

function safeHref(raw: string): string | null {
  try {
    const u = new URL(raw);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.toString() : null;
  } catch {
    return null;
  }
}

export function ProductOnboardingPipelinePanel({
  apiBaseUrl,
  workspaceId,
  onSelectProduct,
  onMessage,
  onDataChanged,
}: ProductOnboardingPipelinePanelProps) {
  const queryClient = useQueryClient();
  const [stageFilter, setStageFilter] = useState<'all' | OnboardingStageKeyV4>('all');
  const [intakeForm, setIntakeForm] = useState({
    affiliate_url: '',
    title: '',
    brand: '',
    model: '',
    specifications: '',
  });
  const [lastIntakeNote, setLastIntakeNote] = useState<string | null>(null);
  const [mediaTarget, setMediaTarget] = useState<IntakeV4PipelineItem | null>(null);
  const [mediaForm, setMediaForm] = useState({
    image_url: '',
    rights_status: 'authorized',
    rights_source: '',
    allow_modification: false,
    exact_product_confirmed: false,
    request_cutout: false,
    file: null as File | null,
  });

  const pipelineQuery = useQuery({
    queryKey: ['intake-v4-pipeline', apiBaseUrl, workspaceId, stageFilter],
    queryFn: () => fetchIntakeV4Pipeline(apiBaseUrl, workspaceId, stageFilter),
    enabled: Boolean(apiBaseUrl && workspaceId),
    staleTime: 0,
    refetchOnMount: 'always',
  });

  const refreshAll = async () => {
    await queryClient.invalidateQueries({ queryKey: ['intake-v4-pipeline'] });
    onDataChanged?.();
  };

  const linkMutation = useMutation({
    mutationFn: () =>
      submitIntakeV4Link(apiBaseUrl, {
        workspace: workspaceId,
        affiliate_url: intakeForm.affiliate_url.trim(),
        title: intakeForm.title.trim(),
        brand: intakeForm.brand.trim(),
        model: intakeForm.model.trim(),
        specifications: intakeForm.specifications.trim(),
      }),
    onSuccess: async (res) => {
      if (!res.ok) {
        onMessage?.('err', res.error || 'Affiliate link rejected.');
        return;
      }
      const parts = [
        res.created_draft ? 'Draft created' : 'Product updated',
        res.duplicate_detected ? 'duplicate matched' : null,
        res.is_shortlink ? `shortlink ${res.resolution_status}` : null,
        res.asin ? `ASIN ${res.asin}` : null,
        res.tracking_params_present?.length
          ? `preserved: ${res.tracking_params_present.join(', ')}`
          : null,
      ].filter(Boolean);
      const summary = `${parts.join(' · ')}.`;
      setLastIntakeNote(summary);
      setIntakeForm({ affiliate_url: '', title: '', brand: '', model: '', specifications: '' });
      onMessage?.('ok', summary);
      await refreshAll();
    },
    onError: (err: Error) => onMessage?.('err', err.message || 'Affiliate link intake failed.'),
  });

  const mediaMutation = useMutation({
    mutationFn: () => {
      if (!mediaTarget) throw new Error('No product selected.');
      return submitIntakeV4Media(apiBaseUrl, mediaTarget.id, {
        workspace: workspaceId,
        image_url: mediaForm.image_url.trim(),
        rights_status: mediaForm.rights_status,
        rights_source: mediaForm.rights_source.trim(),
        allow_modification: mediaForm.allow_modification,
        exact_product_confirmed: mediaForm.exact_product_confirmed,
        request_cutout: mediaForm.request_cutout,
        file: mediaForm.file,
      });
    },
    onSuccess: async (res) => {
      if (!res.ok) {
        onMessage?.('err', res.error || 'Media upload rejected.');
        return;
      }
      onMessage?.(
        'ok',
        `Authorized media attached (${res.cutout_enabled ? 'cutout allowed' : 'original preserved'}).`
      );
      setMediaTarget(null);
      setMediaForm({
        image_url: '',
        rights_status: 'authorized',
        rights_source: '',
        allow_modification: false,
        exact_product_confirmed: false,
        request_cutout: false,
        file: null,
      });
      await refreshAll();
    },
    onError: (err: Error) => onMessage?.('err', err.message || 'Media upload failed.'),
  });

  const approveMutation = useMutation({
    mutationFn: (productId: string) =>
      approveIntakeV4Product(apiBaseUrl, workspaceId, productId, true, 'Approved in V4 dashboard'),
    onSuccess: async (res) => {
      if (!res.ok) {
        onMessage?.('err', res.error || 'Approval blocked.');
        return;
      }
      onMessage?.('ok', 'Product approved for Tamil & English content preparation (not auto-published).');
      await refreshAll();
    },
    onError: (err: Error) => onMessage?.('err', err.message || 'Approval failed.'),
  });

  const rejectMutation = useMutation({
    mutationFn: (productId: string) =>
      rejectIntakeV4Product(apiBaseUrl, workspaceId, productId, 'Rejected in V4 onboarding review'),
    onSuccess: async (res) => {
      if (!res.ok) {
        onMessage?.('err', res.error || 'Rejection failed.');
        return;
      }
      onMessage?.('ok', 'Product rejected and logged to audit history.');
      await refreshAll();
    },
    onError: (err: Error) => onMessage?.('err', err.message || 'Rejection failed.'),
  });

  const prepMutation = useMutation({
    mutationFn: (productId: string) => prepareIntakeV4Content(apiBaseUrl, workspaceId, productId),
    onSuccess: async (res) => {
      if (!res.ok) {
        onMessage?.('err', res.error || 'Content preparation blocked.');
        return;
      }
      onMessage?.(
        'ok',
        `Prepared Tamil & English drafts (awaiting_review) and ${res.job_ids?.length ?? 0} render job(s).`
      );
      await refreshAll();
    },
    onError: (err: Error) => onMessage?.('err', err.message || 'Content preparation failed.'),
  });

  const data = pipelineQuery.data;

  return (
    <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-5">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-sm font-bold text-slate-900 dark:text-slate-100">
            <ShieldCheck className="w-4 h-4 text-emerald-500" />
            <span>Smart Affiliate Link Intake &amp; Onboarding Pipeline V4</span>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            HTTPS-only shortlink resolution, ASIN verification, rights-checked media intake, Tamil/English content prep, and explicit owner approval.
          </p>
        </div>

        <div className="flex items-center gap-3 text-xs tabular-nums">
          {data && (
            <span className="text-slate-500 dark:text-slate-400 whitespace-nowrap">
              Today Quota: Images {data.quotas.images.used}/{data.quotas.images.limit} · Reels{' '}
              {data.quotas.reels.used}/{data.quotas.reels.limit}
            </span>
          )}
          <button
            type="button"
            onClick={() => void pipelineQuery.refetch()}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${pipelineQuery.isFetching ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Inline Smart Affiliate Link Intake Form */}
      <div className="border border-slate-200/80 dark:border-slate-800 rounded-lg p-4 space-y-3 bg-slate-50/70 dark:bg-[#060D1A]/60">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs font-semibold text-slate-800 dark:text-slate-200 flex items-center gap-1.5">
            <Link2 className="w-3.5 h-3.5 text-emerald-500" />
            Submit Product-Specific Affiliate Link (Telegram: /addproduct, /pending, /status, /approve, /reject)
          </p>
          {data && !data.cloudinary_configured && (
            <span className="text-[11px] text-amber-600 dark:text-amber-400">
              Cloudinary not configured — use authorized HTTPS image URLs
            </span>
          )}
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-2.5 text-xs">
          <input
            type="url"
            value={intakeForm.affiliate_url}
            onChange={(e) => setIntakeForm((p) => ({ ...p, affiliate_url: e.target.value }))}
            placeholder="https://link.amazon/..., https://amzn.to/..., or https://www.amazon.in/dp/..."
            className="md:col-span-2 px-3 py-2 rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700 font-mono"
          />
          <input
            type="text"
            value={intakeForm.title}
            onChange={(e) => setIntakeForm((p) => ({ ...p, title: e.target.value }))}
            placeholder="Verified title (optional if existing)"
            className="px-3 py-2 rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
          />
          <div className="grid grid-cols-2 gap-2">
            <input
              type="text"
              value={intakeForm.brand}
              onChange={(e) => setIntakeForm((p) => ({ ...p, brand: e.target.value }))}
              placeholder="Brand"
              className="px-2.5 py-2 rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
            />
            <input
              type="text"
              value={intakeForm.model}
              onChange={(e) => setIntakeForm((p) => ({ ...p, model: e.target.value }))}
              placeholder="Model"
              className="px-2.5 py-2 rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
            />
          </div>
          <input
            type="text"
            value={intakeForm.specifications}
            onChange={(e) => setIntakeForm((p) => ({ ...p, specifications: e.target.value }))}
            placeholder="Verified specifications (no scraped Amazon data)"
            className="md:col-span-3 px-3 py-2 rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
          />
          <button
            type="button"
            disabled={!intakeForm.affiliate_url.trim() || linkMutation.isPending}
            onClick={() => linkMutation.mutate()}
            className="inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50"
          >
            {linkMutation.isPending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Link2 className="w-3.5 h-3.5" />}
            Process Link
          </button>
        </div>
        {lastIntakeNote && (
          <p className="text-[11px] text-emerald-700 dark:text-emerald-300 font-mono">
            {lastIntakeNote}
          </p>
        )}
      </div>

      {/* 10-Stage Visual Onboarding Pipeline Strip */}
      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs">
          <span className="font-semibold text-slate-700 dark:text-slate-300">
            10-Stage Onboarding Pipeline ({data?.total_items ?? 0} active items)
          </span>
          <button
            type="button"
            onClick={() => setStageFilter('all')}
            className={`text-[11px] ${stageFilter === 'all' ? 'font-bold text-emerald-600 dark:text-emerald-400' : 'text-slate-500 hover:underline'}`}
          >
            Show all stages
          </button>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-5 lg:grid-cols-10 gap-1.5">
          {(data?.stages ?? []).map((st) => {
            const active = stageFilter === st.key;
            return (
              <button
                key={st.key}
                type="button"
                onClick={() => setStageFilter(active ? 'all' : st.key)}
                className={`p-2 rounded-lg border text-left transition-colors tabular-nums ${
                  active
                    ? 'border-emerald-500 bg-emerald-500/10 text-emerald-800 dark:text-emerald-200'
                    : 'border-slate-200 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/50 text-slate-700 dark:text-slate-300'
                }`}
              >
                <div className="text-[10px] text-slate-400 font-mono">{st.index}/10</div>
                <div className="text-base font-bold leading-tight mt-0.5">{st.count}</div>
                <div className="text-[10px] leading-snug line-clamp-2 mt-0.5">{st.label}</div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Filtered Pipeline Table */}
      {pipelineQuery.isPending ? (
        <div className="flex items-center justify-center py-8 text-xs text-slate-500 gap-2">
          <Loader2 className="w-4 h-4 animate-spin" />
          Loading onboarding pipeline...
        </div>
      ) : !data || data.items.length === 0 ? (
        <p className="text-xs text-slate-500 dark:text-slate-400 py-4 text-center border-t border-slate-100 dark:border-slate-800/70">
          No onboarding items in this stage. Submit an HTTPS affiliate link above or switch stages.
        </p>
      ) : (
        <div className="overflow-x-auto border-t border-slate-200/80 dark:border-slate-800/80 pt-3">
          <table className="w-full text-xs text-left">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-500">
                <th className="py-2 pr-3 font-medium">Product</th>
                <th className="py-2 pr-3 font-medium">Stage</th>
                <th className="py-2 pr-3 font-medium">Missing Requirements</th>
                <th className="py-2 pr-3 font-medium">Next Action</th>
                <th className="py-2 font-medium text-right">Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
              {data.items.map((item) => {
                const affHref = safeHref(item.affiliate_url);
                return (
                  <tr key={item.id} className="align-top">
                    <td className="py-2.5 pr-3 min-w-[200px]">
                      <button
                        type="button"
                        onClick={() => onSelectProduct(item.id)}
                        className="font-semibold text-slate-900 dark:text-slate-100 hover:underline text-left"
                      >
                        {item.title}
                      </button>
                      <div className="text-[11px] text-slate-500 font-mono mt-0.5 tabular-nums">
                        {item.short_id}
                        {item.asin ? ` · ${item.asin}` : ''}
                        {item.tracking_params_present.length > 0
                          ? ` · params: ${item.tracking_params_present.join(',')}`
                          : ''}
                      </div>
                      {affHref && (
                        <a
                          href={affHref}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] text-blue-600 dark:text-blue-400 hover:underline mt-0.5"
                        >
                          <ExternalLink className="w-3 h-3" />
                          Affiliate URL
                        </a>
                      )}
                    </td>
                    <td className="py-2.5 pr-3 whitespace-nowrap tabular-nums">
                      <span className="font-medium text-slate-800 dark:text-slate-200">
                        {item.stage_index}. {item.stage_label}
                      </span>
                      <div className="text-[10px] text-slate-500 mt-0.5">
                        Cutout: {item.allow_modification ? 'allowed' : 'blocked'}
                      </div>
                    </td>
                    <td className="py-2.5 pr-3 text-[11px] text-amber-700 dark:text-amber-300 max-w-[240px]">
                      {item.missing_requirements.length > 0
                        ? item.missing_requirements.join('; ')
                        : 'All requirements met'}
                    </td>
                    <td className="py-2.5 pr-3 text-[11px] text-slate-600 dark:text-slate-300 max-w-[210px]">
                      {item.next_action}
                    </td>
                    <td className="py-2.5 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1.5 flex-wrap justify-end">
                        {item.can_upload_media && (
                          <button
                            type="button"
                            onClick={() => setMediaTarget(item)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                          >
                            <ImagePlus className="w-3 h-3" />
                            Media
                          </button>
                        )}
                        {item.can_approve_product && (
                          <button
                            type="button"
                            disabled={approveMutation.isPending}
                            onClick={() => approveMutation.mutate(item.id)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                          >
                            <CheckCircle2 className="w-3 h-3" />
                            Approve
                          </button>
                        )}
                        {item.can_prepare_content && (
                          <button
                            type="button"
                            disabled={prepMutation.isPending}
                            onClick={() => prepMutation.mutate(item.id)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50"
                          >
                            <Sparkles className="w-3 h-3" />
                            Prepare Content
                          </button>
                        )}
                        {item.can_reject && (
                          <button
                            type="button"
                            disabled={rejectMutation.isPending}
                            onClick={() => rejectMutation.mutate(item.id)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-rose-500/30 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50"
                          >
                            <Trash2 className="w-3 h-3" />
                            Reject
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Authorized Product Media Intake Modal */}
      {mediaTarget && (
        <div
          className="fixed inset-0 z-50 bg-slate-950/60 flex items-center justify-center p-4"
          onClick={() => setMediaTarget(null)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 space-y-4 text-xs"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold">Authorized Product Media Intake</h3>
              <button type="button" onClick={() => setMediaTarget(null)} className="text-slate-400 hover:text-slate-200">
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-slate-500 dark:text-slate-400">
              For: <span className="font-semibold text-slate-800 dark:text-slate-200">{mediaTarget.title}</span>
            </p>
            <div className="space-y-3">
              <div>
                <label className="block mb-1 text-slate-600 dark:text-slate-300">Authorized Image File (JPG/PNG/WebP, min 400px)</label>
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(e) =>
                    setMediaForm((p) => ({ ...p, file: e.target.files?.[0] ?? null }))
                  }
                  className="w-full text-[11px]"
                />
              </div>
              <div>
                <label className="block mb-1 text-slate-600 dark:text-slate-300">Or Authorized HTTPS Image URL</label>
                <input
                  type="url"
                  value={mediaForm.image_url}
                  onChange={(e) => setMediaForm((p) => ({ ...p, image_url: e.target.value }))}
                  placeholder="https://res.cloudinary.com/... or licensed URL"
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono"
                />
              </div>
              <div>
                <label className="block mb-1 text-slate-600 dark:text-slate-300">Usage Rights Status *</label>
                <select
                  value={mediaForm.rights_status}
                  onChange={(e) => setMediaForm((p) => ({ ...p, rights_status: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="authorized">Merchant Authorized</option>
                  <option value="licensed">Licensed Stock</option>
                  <option value="user_owned">User Owned Photograph</option>
                </select>
              </div>
              <div>
                <label className="block mb-1 text-slate-600 dark:text-slate-300">Usage Rights Evidence / Source *</label>
                <input
                  type="text"
                  value={mediaForm.rights_source}
                  onChange={(e) => setMediaForm((p) => ({ ...p, rights_source: e.target.value }))}
                  placeholder="e.g. Brand press kit PDF / Owner studio photo"
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </div>
              <label className="flex items-start gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={mediaForm.exact_product_confirmed}
                  onChange={(e) =>
                    setMediaForm((p) => ({ ...p, exact_product_confirmed: e.target.checked }))
                  }
                  className="mt-0.5"
                />
                <span>I confirm this photo depicts the exact product model being onboarded.</span>
              </label>
              <label className="flex items-start gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={mediaForm.allow_modification}
                  onChange={(e) =>
                    setMediaForm((p) => ({
                      ...p,
                      allow_modification: e.target.checked,
                      request_cutout: e.target.checked ? p.request_cutout : false,
                    }))
                  }
                  className="mt-0.5"
                />
                <span>Allow modification / background cutout (required to cut out product for Reels).</span>
              </label>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setMediaTarget(null)}
                className="px-3.5 py-2 rounded-lg border border-slate-300 dark:border-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={
                  mediaMutation.isPending ||
                  !mediaForm.exact_product_confirmed ||
                  mediaForm.rights_source.trim().length < 5 ||
                  (!mediaForm.file && !mediaForm.image_url.trim())
                }
                onClick={() => mediaMutation.mutate()}
                className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50"
              >
                {mediaMutation.isPending ? 'Saving...' : 'Verify & Attach Media'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

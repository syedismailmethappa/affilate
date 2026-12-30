import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, CalendarClock, Film, Image as ImageIcon, Shield, ShieldCheck, X } from 'lucide-react';
import type { ContentDraft, MediaAssetRecord, PublishingSafeguards } from '../types';
import {
  buildIstIsoString,
  fetchWorkspaceDetail,
  getDefaultIstDateAndTime,
  scheduleApprovedContent,
} from '../lib/api';
import { SafeImage } from './ui';

interface SchedulePostModalProps {
  open: boolean;
  onClose: () => void;
  apiBaseUrl: string;
  workspaceId: string | null | undefined;
  productId: string;
  productTitle: string;
  draft?: ContentDraft | null;
  approvedDrafts?: ContentDraft[];
  mediaAssets?: MediaAssetRecord[];
  defaultAssetId?: string | null;
  defaultContentKind?: 'image' | 'reel';
  dryRun?: boolean;
  maxImagesPerDay?: number;
  maxReelsPerDay?: number;
  onScheduled?: (message: string) => void;
}

export function SchedulePostModal({
  open,
  onClose,
  apiBaseUrl,
  workspaceId,
  productId,
  productTitle,
  draft,
  approvedDrafts = [],
  mediaAssets = [],
  defaultAssetId,
  defaultContentKind,
  dryRun = true,
  maxImagesPerDay = 6,
  maxReelsPerDay = 2,
  onScheduled,
}: SchedulePostModalProps) {
  const queryClient = useQueryClient();
  const isLive = Boolean(workspaceId && apiBaseUrl);

  const workspaceQuery = useQuery({
    queryKey: ['workspace-detail', apiBaseUrl, workspaceId],
    queryFn: () => fetchWorkspaceDetail(apiBaseUrl, workspaceId!),
    enabled: open && isLive,
    staleTime: 0,
  });

  const safeguards: PublishingSafeguards | null = workspaceQuery.data?.publishing_safeguards ?? null;
  const callerRole = workspaceQuery.data?.role ?? null;
  const isAdminOrOwner = callerRole === 'owner' || callerRole === 'admin';
  const livePermitted = Boolean(safeguards?.live_publishing_allowed && isAdminOrOwner);
  const effectiveMaxImages = workspaceQuery.data?.max_images_per_day ?? maxImagesPerDay;
  const effectiveMaxReels = workspaceQuery.data?.max_reels_per_day ?? maxReelsPerDay;

  const defaults = useMemo(() => getDefaultIstDateAndTime(2), [open]);

  const [selectedDraftId, setSelectedDraftId] = useState(draft?.id || '');
  const [contentKind, setContentKind] = useState<'image' | 'reel'>(defaultContentKind || 'image');
  const [channel, setChannel] = useState<'instagram' | 'facebook_page'>('instagram');
  const [selectedAssetId, setSelectedAssetId] = useState(defaultAssetId || '');
  const [dateIst, setDateIst] = useState(defaults.date);
  const [timeIst, setTimeIst] = useState(defaults.time);
  const [publishMode, setPublishMode] = useState<'dry_run' | 'live'>('dry_run');
  const [confirmLive, setConfirmLive] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const nextDefaults = getDefaultIstDateAndTime(2);
    const linkedAsset = draft?.mediaAssetDetail;
    const inferredKind: 'image' | 'reel' =
      defaultContentKind || (linkedAsset?.asset_type === 'video' ? 'reel' : 'image');

    setSelectedDraftId(draft?.id || approvedDrafts[0]?.id || '');
    setContentKind(inferredKind);
    setChannel('instagram');
    setSelectedAssetId(defaultAssetId || draft?.mediaAssetId || '');
    setDateIst(nextDefaults.date);
    setTimeIst(nextDefaults.time);
    setPublishMode('dry_run');
    setConfirmLive(false);
    setError(null);
  }, [open, draft, approvedDrafts, defaultAssetId, defaultContentKind]);

  // Safety fallback: if live gates close while modal is open, snap immediately back to DRY_RUN.
  useEffect(() => {
    if (publishMode === 'live' && !livePermitted) {
      setPublishMode('dry_run');
      setConfirmLive(false);
    }
  }, [publishMode, livePermitted]);

  const activeDraft = useMemo(() => {
    if (draft && draft.id === selectedDraftId) return draft;
    return approvedDrafts.find((d) => d.id === selectedDraftId) || draft || null;
  }, [draft, approvedDrafts, selectedDraftId]);

  const compatibleAssets = useMemo(() => {
    const requiredType = contentKind === 'reel' ? 'video' : 'image';
    return mediaAssets.filter(
      (a) =>
        (!productId || a.product === productId) &&
        a.asset_type === requiredType &&
        a.codec_info?.kind !== 'product_media'
    );
  }, [mediaAssets, productId, contentKind]);

  const chosenAsset = useMemo(
    () => compatibleAssets.find((a) => a.id === selectedAssetId) || null,
    [compatibleAssets, selectedAssetId]
  );

  // If the user switches content kind and the old asset doesn't match type, auto-pick first matching asset
  useEffect(() => {
    if (!open) return;
    if (selectedAssetId && !compatibleAssets.some((a) => a.id === selectedAssetId)) {
      setSelectedAssetId(compatibleAssets[0]?.id || '');
    } else if (!selectedAssetId && compatibleAssets.length > 0 && draft?.mediaAssetId) {
      const matched = compatibleAssets.find((a) => a.id === draft.mediaAssetId);
      if (matched) setSelectedAssetId(matched.id);
    }
  }, [open, contentKind, compatibleAssets, selectedAssetId, draft]);

  if (!open) return null;

  const isDraftApproved = activeDraft ? activeDraft.status === 'approved' : false;
  const requestingLive = publishMode === 'live' && livePermitted;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!isLive || !workspaceId) {
      setError('Sign in to a Django workspace in Integrations to schedule posts.');
      return;
    }
    if (!activeDraft) {
      setError('Select an approved content draft before scheduling.');
      return;
    }
    if (!isDraftApproved) {
      setError('Only approved drafts can be scheduled. Approve this draft first.');
      return;
    }
    if (activeDraft.language === 'ta' && !activeDraft.validationPassed) {
      setError('Tamil script validation failed for this draft. Fix script errors and re-approve.');
      return;
    }
    const isoIst = buildIstIsoString(dateIst, timeIst);
    if (!isoIst) {
      setError('Enter a valid date and time in IST (Asia/Kolkata).');
      return;
    }
    if (new Date(isoIst).getTime() <= Date.now() - 60_000) {
      setError('Choose a future date and time in IST.');
      return;
    }
    if (requestingLive && !confirmLive) {
      setError('Confirm live publishing before scheduling a live post.');
      return;
    }

    setSubmitting(true);
    try {
      const res = await scheduleApprovedContent(apiBaseUrl, {
        workspace: workspaceId,
        product: activeDraft.productId || productId,
        draft: activeDraft.id,
        media_asset: selectedAssetId || null,
        content_kind: contentKind,
        channel,
        scheduled_for: isoIst,
        is_dry_run: !requestingLive,
        confirm_live_publish: requestingLive ? confirmLive : false,
      });

      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workspace-scheduled-posts'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard-summary'] }),
      ]);

      const msg = res.duplicate
        ? `An identical ${contentKind} slot for ${dateIst} ${timeIst} IST already exists.`
        : `Scheduled ${contentKind} for ${channel === 'instagram' ? 'Instagram' : 'Facebook Page'} at ${dateIst} ${timeIst} IST${res.is_dry_run ? ' (DRY_RUN)' : ' (LIVE)'}.`;
      onScheduled?.(msg);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to schedule content post.');
    } finally {
      setSubmitting(false);
    }
  };

  const serverReady = safeguards
    ? !safeguards.server.dry_run &&
      safeguards.server.allow_live_publishing &&
      safeguards.server.enable_scheduled_live_publishing &&
      safeguards.server.automation_enabled
    : false;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-[1px] flex items-center justify-center p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Schedule Approved Content"
    >
      <div
        className="w-full max-w-lg bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 space-y-4 max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100 inline-flex items-center gap-2">
              <CalendarClock className="w-4 h-4 text-emerald-500" />
              Schedule Approved Content
            </h3>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 truncate max-w-[360px]">
              {productTitle}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="p-1 text-slate-400 hover:text-slate-200"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 text-xs">
          {!draft && (
            <label className="block space-y-1">
              <span className="font-medium text-slate-600 dark:text-slate-300">Approved Draft</span>
              <select
                value={selectedDraftId}
                onChange={(e) => setSelectedDraftId(e.target.value)}
                required
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              >
                <option value="">Select an approved draft...</option>
                {approvedDrafts.map((d) => (
                  <option key={d.id} value={d.id}>
                    [{d.language.toUpperCase()}] {d.productTitle.slice(0, 38)} — {d.shortCaption.slice(0, 30)}
                  </option>
                ))}
              </select>
            </label>
          )}

          {activeDraft && (
            <div className="p-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-slate-800 dark:text-slate-200">
                  {activeDraft.language.toUpperCase()} Caption Preview
                </span>
                <span
                  className={`text-[11px] font-semibold capitalize ${
                    isDraftApproved
                      ? 'text-emerald-600 dark:text-emerald-400'
                      : 'text-amber-600 dark:text-amber-400'
                  }`}
                >
                  {activeDraft.status.replace(/_/g, ' ')}
                </span>
              </div>
              <p className="font-tamil text-slate-600 dark:text-slate-400 line-clamp-3 whitespace-pre-wrap">
                {activeDraft.shortCaption || 'No caption text.'}
              </p>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="font-medium text-slate-600 dark:text-slate-300">Channel</span>
              <select
                value={channel}
                onChange={(e) => setChannel(e.target.value as 'instagram' | 'facebook_page')}
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              >
                <option value="instagram">Instagram</option>
                <option value="facebook_page">Facebook Page</option>
              </select>
            </label>

            <label className="block space-y-1">
              <span className="font-medium text-slate-600 dark:text-slate-300">Content Type</span>
              <select
                value={contentKind}
                onChange={(e) => setContentKind(e.target.value as 'image' | 'reel')}
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              >
                <option value="image">Promotional Image (PNG)</option>
                <option value="reel">Vertical Reel (MP4)</option>
              </select>
            </label>
          </div>

          <label className="block space-y-1">
            <span className="font-medium text-slate-600 dark:text-slate-300">
              Completed Media Asset ({contentKind === 'reel' ? 'MP4 Reel' : 'PNG Image'})
            </span>
            <select
              value={selectedAssetId}
              onChange={(e) => setSelectedAssetId(e.target.value)}
              className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
            >
              <option value="">No media linked yet (schedules as planned)</option>
              {compatibleAssets.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.asset_type.toUpperCase()} · {a.width || '?'}×{a.height || '?'}
                  {a.duration_seconds ? ` · ${Math.round(a.duration_seconds)}s` : ''}
                  {a.verified_by_ffprobe ? ' · FFprobe verified' : ''}
                </option>
              ))}
            </select>
          </label>

          {chosenAsset && (
            <div className="flex items-center gap-3 p-2.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-[#060D1A]">
              {chosenAsset.asset_type === 'video' ? (
                <video
                  src={chosenAsset.storage_url}
                  className="w-16 h-20 rounded-lg object-cover bg-black shrink-0"
                  muted
                />
              ) : (
                <SafeImage
                  src={chosenAsset.storage_url}
                  alt="Selected asset preview"
                  className="w-16 h-16 rounded-lg object-cover shrink-0 border border-slate-200 dark:border-slate-800"
                />
              )}
              <div className="min-w-0 space-y-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                <p className="font-semibold text-slate-800 dark:text-slate-200 inline-flex items-center gap-1">
                  {chosenAsset.asset_type === 'video' ? (
                    <Film className="w-3.5 h-3.5 text-violet-500" />
                  ) : (
                    <ImageIcon className="w-3.5 h-3.5 text-blue-500" />
                  )}
                  Ready for {channel === 'instagram' ? 'Instagram' : 'Facebook Page'}
                </p>
                <p className="font-mono tabular-nums">
                  {chosenAsset.width || '?'}×{chosenAsset.height || '?'}
                  {chosenAsset.duration_seconds ? ` · ${Math.round(chosenAsset.duration_seconds)}s` : ''}
                </p>
                <p>
                  Creates a {requestingLive ? 'LIVE ' : 'DRY_RUN '}publish_post job on the queue.
                </p>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block space-y-1">
              <span className="font-medium text-slate-600 dark:text-slate-300">Date (IST)</span>
              <input
                type="date"
                value={dateIst}
                onChange={(e) => setDateIst(e.target.value)}
                required
                className="w-full px-3 py-2 font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </label>
            <label className="block space-y-1">
              <span className="font-medium text-slate-600 dark:text-slate-300">Time (IST · Asia/Kolkata)</span>
              <input
                type="time"
                value={timeIst}
                onChange={(e) => setTimeIst(e.target.value)}
                required
                className="w-full px-3 py-2 font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </label>
          </div>

          {/* Live effective safeguards fetched directly from Django */}
          <div
            className={`p-3 rounded-xl border text-[11px] space-y-2 ${
              requestingLive
                ? 'bg-rose-500/10 border-rose-500/30 text-rose-800 dark:text-rose-200'
                : 'bg-amber-500/10 border-amber-500/25 text-amber-800 dark:text-amber-300'
            }`}
          >
            <div className="flex items-start gap-2">
              {requestingLive ? (
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              ) : safeguards?.live_publishing_allowed ? (
                <ShieldCheck className="w-4 h-4 shrink-0 mt-0.5 text-emerald-500" />
              ) : (
                <Shield className="w-4 h-4 shrink-0 mt-0.5" />
              )}
              <div className="space-y-1 flex-1">
                <p className="font-semibold">
                  {workspaceQuery.isLoading
                    ? 'Loading effective backend safeguards...'
                    : safeguards
                      ? `Effective mode: ${
                          safeguards.live_publishing_allowed ? 'Live publishing permitted' : 'DRY_RUN only'
                        } · Daily limits: ${effectiveMaxImages} img/day, ${effectiveMaxReels} Reel/day (IST)`
                      : `Daily limits enforced in IST: ${effectiveMaxImages} images/day, ${effectiveMaxReels} Reels/day. ${
                          dryRun ? 'Safe DRY_RUN default active.' : 'Checking backend safeguards...'
                        }`}
                </p>
                {safeguards && (
                  <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] opacity-90">
                    <span>
                      Server DRY_RUN: <b>{String(safeguards.server.dry_run)}</b>
                    </span>
                    <span>
                      WS preview_mode: <b>{String(safeguards.workspace.preview_mode)}</b>
                    </span>
                    <span>
                      Server ALLOW_LIVE: <b>{String(safeguards.server.allow_live_publishing)}</b>
                    </span>
                    <span>
                      WS automation: <b>{String(safeguards.workspace.automation_enabled)}</b>
                    </span>
                    <span>
                      Server SCHED_LIVE: <b>{String(safeguards.server.enable_scheduled_live_publishing)}</b>
                    </span>
                    <span>
                      WS global_pause: <b>{String(safeguards.workspace.global_pause)}</b>
                    </span>
                    <span>
                      Server AUTOMATION: <b>{String(safeguards.server.automation_enabled)}</b>
                    </span>
                    <span>
                      Role: <b>{callerRole || 'unknown'}</b>
                    </span>
                  </div>
                )}
                {safeguards && safeguards.blockers.length > 0 && (
                  <p className="pt-0.5">
                    Blocked: {safeguards.blockers.join(' ')}
                    {serverReady && ' Update workspace publishing controls in Settings → Limits & AI.'}
                  </p>
                )}
              </div>
            </div>
          </div>

          {/* Explicit Execution Mode Selector (DRY_RUN always safe default) */}
          <div className="space-y-2 p-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/60 dark:bg-[#060D1A]">
            <p className="font-medium text-slate-700 dark:text-slate-200">Execution Mode</p>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => {
                  setPublishMode('dry_run');
                  setConfirmLive(false);
                }}
                className={`px-3 py-2 rounded-lg border text-left transition-colors ${
                  publishMode === 'dry_run'
                    ? 'border-emerald-500 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 font-semibold'
                    : 'border-slate-300 dark:border-slate-700 text-slate-500'
                }`}
              >
                DRY_RUN (Safe default)
                <span className="block text-[10px] font-normal opacity-80">Simulates without calling Meta</span>
              </button>
              <button
                type="button"
                disabled={!livePermitted}
                onClick={() => setPublishMode('live')}
                className={`px-3 py-2 rounded-lg border text-left transition-colors disabled:opacity-45 disabled:cursor-not-allowed ${
                  requestingLive
                    ? 'border-rose-500 bg-rose-500/10 text-rose-700 dark:text-rose-300 font-semibold'
                    : 'border-slate-300 dark:border-slate-700 text-slate-500'
                }`}
              >
                Live Publishing
                <span className="block text-[10px] font-normal opacity-80">
                  {livePermitted
                    ? 'Publishes to connected account'
                    : isAdminOrOwner
                      ? 'Blocked by safeguard gates'
                      : 'Owner/admin only'}
                </span>
              </button>
            </div>

            {requestingLive && (
              <label className="flex items-start gap-2 pt-2 text-[11px] text-rose-700 dark:text-rose-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={confirmLive}
                  onChange={(e) => setConfirmLive(e.target.checked)}
                  className="mt-0.5 accent-rose-600"
                />
                <span>
                  I confirm this scheduled post will publish live to{' '}
                  <b>{channel === 'instagram' ? 'Instagram' : 'Facebook Page'}</b> at {dateIst} {timeIst} IST
                  when all pre-execution checks pass.
                </span>
              </label>
            )}
          </div>

          {error && (
            <div className="p-3 rounded-xl border border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300 text-xs">
              {error}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || !isLive || !isDraftApproved || (requestingLive && !confirmLive)}
              className={`px-4 py-2 font-semibold rounded-lg text-white disabled:opacity-50 ${
                requestingLive ? 'bg-rose-600 hover:bg-rose-500' : 'bg-emerald-600 hover:bg-emerald-500'
              }`}
            >
              {submitting
                ? 'Scheduling...'
                : requestingLive
                  ? 'Schedule Live Post'
                  : 'Schedule (DRY_RUN)'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

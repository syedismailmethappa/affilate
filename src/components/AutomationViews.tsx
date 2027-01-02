import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowRight,
  Calendar as CalendarIcon,
  CalendarClock,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Clock,
  Cpu,
  Edit3,
  ExternalLink,
  Eye,
  FileText,
  Film,
  Image as ImageIcon,
  ListChecks,
  Loader2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Send,
  Shield,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import {
  AppRoute,
  AutomationJob,
  AutomationJobRecord,
  CampaignPostItem,
  ContentDraft,
  DailyCampaignStatusResponse,
  FreeTierQuotaStatus,
  MediaAssetRecord,
  Product,
  PublishingSlot,
  ScheduledPostRecord,
  V7ConnectionTestResponse,
  V7HealthReport,
  V7SubsystemHealth,
  WorkspaceApiRecord,
  WorkspaceConfig,
} from '../types';
import {
  AutopilotV6Mode,
  AutopilotV6SchedulingOutcomeKey,
  AutopilotV6StatusResponse,
  approveWorkspaceDraft,
  authorizeAutopilotV6Live,
  bulkReviewDrafts,
  cancelAutomationJob,
  cancelScheduledPost,
  configureAutopilotV6,
  createPublishingSlot,
  deletePublishingSlot,
  fetchAutomationHealth,
  fetchAutomationJobs,
  fetchAutopilotV6Status,
  fetchDailyCampaign,
  fetchFreeTierStatus,
  fetchMediaAssets,
  fetchPublishingSlots,
  fetchScheduledPosts,
  fetchWorkspaceDetail,
  fetchWorkspaceDrafts,
  reconcileAutomationJob,
  rejectWorkspaceDraft,
  requestDraftChanges,
  retryAutomationJob,
  runAutopilotV6Cycle,
  runAutomationHealthTests,
  runDailyPreparation,
  runScheduledPostDryRun,
  seedDefaultPublishingSlots,
  sendDailyCampaignReport,
  submitDraftForReview,
  updatePublishingSlot,
  updateWorkspacePublishingControls,
} from '../lib/api';
import {
  Drawer,
  EmptyState,
  ErrorBanner,
  PageHeader,
  ProgressBar,
  SafeImage,
  SkeletonTableRows,
  StatCard,
} from './ui';
import { SchedulePostModal } from './SchedulePostModal';
import { OrganicContentPanel } from './OrganicContentPanel';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

const AUTOPILOT_OUTCOME_ORDER: Array<{
  key: AutopilotV6SchedulingOutcomeKey;
  label: string;
  toneClass: string;
  dotClass: string;
}> = [
  {
    key: 'automatically_scheduled',
    label: 'Automatically scheduled',
    toneClass: 'text-emerald-700 dark:text-emerald-300 border-emerald-500/30 bg-emerald-500/5',
    dotClass: 'bg-emerald-500',
  },
  {
    key: 'deferred_to_next_eligible_date',
    label: 'Deferred to next eligible date',
    toneClass: 'text-blue-700 dark:text-blue-300 border-blue-500/30 bg-blue-500/5',
    dotClass: 'bg-blue-500',
  },
  {
    key: 'daily_quota_reached',
    label: 'Daily quota reached',
    toneClass: 'text-amber-700 dark:text-amber-300 border-amber-500/30 bg-amber-500/5',
    dotClass: 'bg-amber-500',
  },
  {
    key: 'product_already_scheduled_for_day',
    label: 'Product already scheduled for that day',
    toneClass: 'text-amber-700 dark:text-amber-300 border-amber-500/30 bg-amber-500/5',
    dotClass: 'bg-amber-500',
  },
  {
    key: 'quality_validation_blocked',
    label: 'Quality validation blocked',
    toneClass: 'text-rose-700 dark:text-rose-300 border-rose-500/30 bg-rose-500/5',
    dotClass: 'bg-rose-500',
  },
  {
    key: 'recovery_failed',
    label: 'Recovery failed',
    toneClass: 'text-rose-700 dark:text-rose-300 border-rose-500/30 bg-rose-500/5',
    dotClass: 'bg-rose-500',
  },
];

function getOutcomeMeta(key: string) {
  return (
    AUTOPILOT_OUTCOME_ORDER.find((o) => o.key === key) ?? {
      key: 'recovery_failed' as AutopilotV6SchedulingOutcomeKey,
      label: 'Recovery failed',
      toneClass: 'text-rose-700 dark:text-rose-300 border-rose-500/30 bg-rose-500/5',
      dotClass: 'bg-rose-500',
    }
  );
}

function formatIst(iso: string | null | undefined): string {
  if (!iso) return '—';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}

function getIstWeekday(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Kolkata',
    weekday: 'short',
  }).format(d);
}

function getIstTimeLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(d);
}

function getIstDayNumber(iso: string): number {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return -1;
  const part = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
  }).format(d);
  return Number(part);
}

function getIstDateKey(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(d);
  const y = parts.find((p) => p.type === 'year')?.value || '';
  const m = parts.find((p) => p.type === 'month')?.value || '';
  const day = parts.find((p) => p.type === 'day')?.value || '';
  return `${y}-${m}-${day}`;
}

function getJobMediaUrl(payload: Record<string, unknown> | undefined): {
  url: string | null;
  isVideo: boolean;
} {
  if (!payload) return { url: null, isVideo: false };
  const nestedResult =
    payload.result && typeof payload.result === 'object'
      ? (payload.result as Record<string, unknown>)
      : undefined;
  const candidate =
    (typeof payload.output_url === 'string' && payload.output_url) ||
    (typeof payload.secure_url === 'string' && payload.secure_url) ||
    (typeof nestedResult?.output_url === 'string' && nestedResult.output_url) ||
    (typeof nestedResult?.secure_url === 'string' && nestedResult.secure_url) ||
    (typeof payload.media_url === 'string' && payload.media_url) ||
    null;
  if (!candidate) return { url: null, isVideo: false };
  const isVideo = /\.(mp4|mov|webm)(\?|$)/i.test(candidate) || candidate.includes('/video/upload/');
  return { url: candidate, isVideo };
}

interface NormalizedQueueJob {
  id: string;
  jobType: string;
  status: string;
  scheduledFor: string;
  createdAt: string;
  updatedAt: string;
  attemptCount: number;
  maxRetries: number;
  idempotencyKey: string;
  workerId: string;
  errorClass: string;
  failureReason: string;
  failureClassification: string;
  nextEligibleAt: string | null;
  requiresReconciliation: boolean;
  stage: string;
  progressPct: number;
  mediaUrl: string | null;
  isVideo: boolean;
  rawPayload: Record<string, unknown>;
  isLive: boolean;
}

function normalizeLiveJob(job: AutomationJobRecord): NormalizedQueueJob {
  const payload = (job.payload && typeof job.payload === 'object' ? job.payload : {}) as Record<
    string,
    unknown
  >;
  const { url, isVideo } = getJobMediaUrl(payload);
  const progressRaw = Number(payload.progress_pct ?? (job.status === 'completed' ? 100 : 0));
  const progressPct = Number.isFinite(progressRaw) ? Math.max(0, Math.min(100, progressRaw)) : 0;
  return {
    id: job.id,
    jobType: job.job_type,
    status: job.status,
    scheduledFor: job.scheduled_for,
    createdAt: job.created_at,
    updatedAt: job.updated_at,
    attemptCount: job.attempt_count,
    maxRetries: job.max_retries,
    idempotencyKey: job.idempotency_key,
    workerId: job.worker_id || '',
    errorClass: job.error_class || '',
    failureReason: job.failure_reason || '',
    failureClassification: job.failure_classification || '',
    nextEligibleAt: job.next_eligible_at || null,
    requiresReconciliation: Boolean(job.requires_reconciliation),
    stage: typeof payload.stage === 'string' ? payload.stage : job.status,
    progressPct,
    mediaUrl: url,
    isVideo,
    rawPayload: payload,
    isLive: true,
  };
}

function normalizePreviewJob(job: AutomationJob): NormalizedQueueJob {
  const progressPct =
    job.status === 'completed' ? 100 : job.status === 'running' ? 58 : job.status === 'queued' ? 10 : 0;
  return {
    id: job.id,
    jobType: job.jobType,
    status: job.status,
    scheduledFor: job.scheduledFor,
    createdAt: job.scheduledAt || job.scheduledFor,
    updatedAt: job.scheduledAt || job.scheduledFor,
    attemptCount: job.attemptCount,
    maxRetries: job.maxRetries,
    idempotencyKey: job.idempotencyKey,
    workerId: '',
    errorClass: '',
    failureReason: job.failureReason || '',
    failureClassification: '',
    nextEligibleAt: null,
    requiresReconciliation: Boolean(job.requiresReconciliation),
    stage: job.status,
    progressPct,
    mediaUrl: null,
    isVideo: false,
    rawPayload: {},
    isLive: false,
  };
}

interface CalendarProps {
  slots: PublishingSlot[];
  products?: Product[];
  liveWorkspaceId?: string | null;
  apiBaseUrl?: string;
  maxImagesPerDay?: number;
  maxReelsPerDay?: number;
  onToggleSlot: (id: string) => void;
  onRescheduleSlot?: (id: string, dayOfWeek: string, timeIst: string) => void;
}

export function ContentCalendarView({
  slots,
  liveWorkspaceId,
  apiBaseUrl,
  maxImagesPerDay = 6,
  maxReelsPerDay = 2,
  onToggleSlot,
  onRescheduleSlot,
}: CalendarProps) {
  const queryClient = useQueryClient();
  const isLive = Boolean(liveWorkspaceId && apiBaseUrl);
  const [viewMode, setViewMode] = useState<'daily' | 'weekly' | 'monthly'>('daily');
  const [platformFilter, setPlatformFilter] = useState<'all' | 'image' | 'reel'>('all');
  const [draggedSlotId, setDraggedSlotId] = useState<string | null>(null);
  const [slotBusyId, setSlotBusyId] = useState<string | null>(null);
  const [slotFeedback, setSlotFeedback] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [editingSlot, setEditingSlot] = useState<PublishingSlot | null>(null);
  const [slotForm, setSlotForm] = useState<{
    timeIst: string;
    label: string;
    contentKind: 'image' | 'reel' | 'report';
    language: 'en' | 'ta';
    prepLeadMinutes: number;
    active: boolean;
  }>({
    timeIst: '09:00',
    label: 'Custom promotional slot',
    contentKind: 'image',
    language: 'en',
    prepLeadMinutes: 35,
    active: true,
  });
  const [addingSlot, setAddingSlot] = useState(false);

  const liveScheduledQuery = useQuery({
    queryKey: ['workspace-scheduled-posts', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchScheduledPosts(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveSlotsQuery = useQuery({
    queryKey: ['workspace-publishing-slots', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchPublishingSlots(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
  });

  const effectiveSlots = isLive && (liveSlotsQuery.data?.length ?? 0) > 0
    ? liveSlotsQuery.data!
    : isLive && liveSlotsQuery.isSuccess
      ? []
      : slots;

  const refreshSlotsAndCampaign = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['workspace-publishing-slots'] }),
      queryClient.invalidateQueries({ queryKey: ['daily-campaign'] }),
    ]);
  };

  const handleToggleSlotAction = async (slot: PublishingSlot) => {
    if (!isLive) {
      onToggleSlot(slot.id);
      return;
    }
    setSlotBusyId(slot.id);
    setSlotFeedback(null);
    try {
      await updatePublishingSlot(apiBaseUrl!, slot.id, { is_active: !slot.active });
      await refreshSlotsAndCampaign();
      setSlotFeedback({
        tone: 'ok',
        text: `IST slot ${slot.timeIst} ${!slot.active ? 'enabled' : 'paused'}.`,
      });
    } catch (err) {
      setSlotFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to update IST slot.',
      });
    } finally {
      setSlotBusyId(null);
    }
  };

  const handleSaveSlotForm = async () => {
    if (!isLive || !liveWorkspaceId || !apiBaseUrl) return;
    setSlotBusyId(editingSlot?.id || 'new');
    setSlotFeedback(null);
    try {
      if (editingSlot) {
        await updatePublishingSlot(apiBaseUrl, editingSlot.id, {
          time_ist: slotForm.timeIst,
          label: slotForm.label.trim() || `${slotForm.timeIst} IST slot`,
          content_kind: slotForm.contentKind,
          language: slotForm.language,
          prep_lead_minutes: Number(slotForm.prepLeadMinutes) || 35,
          is_active: slotForm.active,
        });
        setSlotFeedback({ tone: 'ok', text: `Updated ${slotForm.timeIst} IST slot.` });
      } else {
        await createPublishingSlot(apiBaseUrl, {
          workspace: liveWorkspaceId,
          time_ist: slotForm.timeIst,
          label: slotForm.label.trim() || `${slotForm.timeIst} IST slot`,
          content_kind: slotForm.contentKind,
          language: slotForm.language,
          prep_lead_minutes: Number(slotForm.prepLeadMinutes) || 35,
          is_active: slotForm.active,
        });
        setSlotFeedback({ tone: 'ok', text: `Created ${slotForm.timeIst} IST slot.` });
      }
      setEditingSlot(null);
      setAddingSlot(false);
      await refreshSlotsAndCampaign();
    } catch (err) {
      setSlotFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to save IST slot.',
      });
    } finally {
      setSlotBusyId(null);
    }
  };

  const handleDeleteSlot = async (slot: PublishingSlot) => {
    if (!isLive || !apiBaseUrl) return;
    setSlotBusyId(slot.id);
    setSlotFeedback(null);
    try {
      await deletePublishingSlot(apiBaseUrl, slot.id);
      await refreshSlotsAndCampaign();
      setSlotFeedback({ tone: 'ok', text: `Deleted ${slot.timeIst} IST slot.` });
    } catch (err) {
      setSlotFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to delete IST slot.',
      });
    } finally {
      setSlotBusyId(null);
    }
  };

  const handleResetDefaultSlots = async () => {
    if (!isLive || !liveWorkspaceId || !apiBaseUrl) return;
    setSlotBusyId('seed-defaults');
    setSlotFeedback(null);
    try {
      await seedDefaultPublishingSlots(apiBaseUrl, liveWorkspaceId, true);
      await refreshSlotsAndCampaign();
      setSlotFeedback({
        tone: 'ok',
        text: 'Restored default IST slots (6 Images: 08, 10, 13, 15, 17, 20; 2 Reels: 12, 19).',
      });
    } catch (err) {
      setSlotFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to reset default IST slots.',
      });
    } finally {
      setSlotBusyId(null);
    }
  };

  const liveScheduledPosts = useMemo<ScheduledPostRecord[]>(() => {
    if (!isLive) return [];
    return (liveScheduledQuery.data ?? []).filter(
      (p) => platformFilter === 'all' || p.content_kind === platformFilter
    );
  }, [isLive, liveScheduledQuery.data, platformFilter]);

  const todayIstKey = useMemo(() => getIstDateKey(new Date().toISOString()), []);
  const scheduledTodayImages = (liveScheduledQuery.data ?? []).filter(
    (p) => p.content_kind === 'image' && p.status !== 'skipped' && getIstDateKey(p.scheduled_for) === todayIstKey
  ).length;
  const scheduledTodayReels = (liveScheduledQuery.data ?? []).filter(
    (p) => p.content_kind === 'reel' && p.status !== 'skipped' && getIstDateKey(p.scheduled_for) === todayIstKey
  ).length;

  const filteredSlots = effectiveSlots.filter(
    (s) => platformFilter === 'all' || s.contentKind === platformFilter
  );
  const activeImages = isLive
    ? scheduledTodayImages
    : effectiveSlots.filter((s) => s.active && s.contentKind === 'image').length;
  const activeReels = isLive
    ? scheduledTodayReels
    : effectiveSlots.filter((s) => s.active && s.contentKind === 'reel').length;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Content Calendar"
        subtitle={
          isLive
            ? `Configurable Asia/Kolkata (IST) posting slots enforcing ${maxImagesPerDay} images (08, 10, 13, 15, 17, 20) and ${maxReelsPerDay} music-only Reels (12, 19) daily.`
            : 'Asia/Kolkata schedule enforcing 6 image posts and 2 music-only Reels daily. Drag slots between days to reschedule.'
        }
        action={
          <div className="flex items-center gap-2 flex-wrap">
            {isLive && (
              <>
                <button
                  onClick={() => {
                    setEditingSlot(null);
                    setSlotForm({
                      timeIst: '09:00',
                      label: 'Custom IST slot',
                      contentKind: 'image',
                      language: 'en',
                      prepLeadMinutes: 35,
                      active: true,
                    });
                    setAddingSlot(true);
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-emerald-500/40 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 whitespace-nowrap"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add IST Slot
                </button>
                <button
                  onClick={handleResetDefaultSlots}
                  disabled={slotBusyId === 'seed-defaults'}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-60 whitespace-nowrap"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  Reset 6+2 Defaults
                </button>
                <button
                  onClick={() => {
                    liveScheduledQuery.refetch();
                    liveSlotsQuery.refetch();
                  }}
                  disabled={liveScheduledQuery.isFetching || liveSlotsQuery.isFetching}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-60 whitespace-nowrap"
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 ${liveScheduledQuery.isFetching || liveSlotsQuery.isFetching ? 'animate-spin' : ''}`}
                  />
                  Refresh
                </button>
              </>
            )}
            <div className="flex items-center gap-0.5 p-1 rounded-lg bg-slate-200/70 dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800">
              {(['daily', 'weekly', 'monthly'] as const).map((m) => (
                <button
                  key={m}
                  onClick={() => setViewMode(m)}
                  className={`px-2.5 py-1 text-xs font-medium rounded-md capitalize ${
                    viewMode === m
                      ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100'
                      : 'text-slate-600 dark:text-slate-400'
                  }`}
                >
                  {m}
                </button>
              ))}
            </div>
            <div className="flex items-center gap-1">
              {(['all', 'image', 'reel'] as const).map((pf) => (
                <button
                  key={pf}
                  onClick={() => setPlatformFilter(pf)}
                  className={`px-2.5 py-1.5 text-xs font-medium rounded-lg border capitalize ${
                    platformFilter === pf
                      ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                      : 'border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400'
                  }`}
                >
                  {pf === 'all' ? 'All types' : `${pf}s`}
                </button>
              ))}
            </div>
          </div>
        }
      />

      {/* Daily limit indicators */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="text-slate-500 dark:text-slate-400">Image post quota</span>
            <span className="font-mono tabular-nums font-semibold">
              {activeImages} / {maxImagesPerDay}
            </span>
          </div>
          <ProgressBar value={activeImages} max={maxImagesPerDay} tone="blue" />
        </div>
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="text-slate-500 dark:text-slate-400">Music-only Reel quota</span>
            <span className="font-mono tabular-nums font-semibold">
              {activeReels} / {maxReelsPerDay}
            </span>
          </div>
          <ProgressBar value={activeReels} max={maxReelsPerDay} tone="violet" />
        </div>
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-4 flex items-center justify-between text-xs">
          <div className="space-y-0.5">
            <p className="text-slate-500 dark:text-slate-400">Timezone</p>
            <p className="font-mono font-semibold text-slate-900 dark:text-slate-100">
              Asia/Kolkata (IST)
            </p>
          </div>
          <CalendarIcon className="w-4 h-4 text-emerald-500" />
        </div>
      </div>

      {slotFeedback && (
        <div
          className={`flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl border text-xs ${
            slotFeedback.tone === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{slotFeedback.text}</span>
          <button onClick={() => setSlotFeedback(null)} className="underline shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {(addingSlot || editingSlot) && isLive && (
        <div className="bg-white dark:bg-[#0C1527] border border-emerald-500/35 rounded-xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold">
              {editingSlot ? `Edit IST Slot (${editingSlot.timeIst})` : 'Add Custom IST Posting Slot'}
            </h3>
            <button
              onClick={() => {
                setEditingSlot(null);
                setAddingSlot(false);
              }}
              className="text-xs text-slate-400 hover:text-slate-200"
            >
              Close
            </button>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 text-xs">
            <div>
              <label className="block text-slate-500 mb-1">Time (IST HH:MM)</label>
              <input
                type="time"
                value={slotForm.timeIst}
                onChange={(e) => setSlotForm((prev) => ({ ...prev, timeIst: e.target.value }))}
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono"
              />
            </div>
            <div className="lg:col-span-2">
              <label className="block text-slate-500 mb-1">Label</label>
              <input
                type="text"
                value={slotForm.label}
                onChange={(e) => setSlotForm((prev) => ({ ...prev, label: e.target.value }))}
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-slate-500 mb-1">Format</label>
              <select
                value={slotForm.contentKind}
                onChange={(e) =>
                  setSlotForm((prev) => ({
                    ...prev,
                    contentKind: e.target.value as 'image' | 'reel' | 'report',
                  }))
                }
                className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              >
                <option value="image">Image Post</option>
                <option value="reel">Music-only Reel</option>
                <option value="report">Daily Report</option>
              </select>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-slate-500 mb-1">Lang</label>
                <select
                  value={slotForm.language}
                  onChange={(e) =>
                    setSlotForm((prev) => ({ ...prev, language: e.target.value as 'en' | 'ta' }))
                  }
                  className="w-full px-2.5 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 uppercase"
                >
                  <option value="en">EN</option>
                  <option value="ta">TA</option>
                </select>
              </div>
              <div>
                <label className="block text-slate-500 mb-1">Lead (m)</label>
                <input
                  type="number"
                  min={10}
                  max={120}
                  value={slotForm.prepLeadMinutes}
                  onChange={(e) =>
                    setSlotForm((prev) => ({
                      ...prev,
                      prepLeadMinutes: Number(e.target.value) || 35,
                    }))
                  }
                  className="w-full px-2.5 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 font-mono"
                />
              </div>
            </div>
          </div>
          <div className="flex items-center justify-between pt-2">
            <label className="inline-flex items-center gap-2 text-xs cursor-pointer">
              <input
                type="checkbox"
                checked={slotForm.active}
                onChange={(e) => setSlotForm((prev) => ({ ...prev, active: e.target.checked }))}
                className="accent-emerald-600"
              />
              Slot enabled for Daily Campaign Planner
            </label>
            <button
              type="button"
              disabled={slotBusyId !== null}
              onClick={handleSaveSlotForm}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
            >
              {slotBusyId ? 'Saving...' : editingSlot ? 'Save Slot Changes' : 'Create IST Slot'}
            </button>
          </div>
        </div>
      )}

      {isLive && liveScheduledQuery.isError && (
        <ErrorBanner
          message={
            liveScheduledQuery.error instanceof Error
              ? liveScheduledQuery.error.message
              : 'Unable to load scheduled posts from Django.'
          }
          onRetry={() => liveScheduledQuery.refetch()}
        />
      )}

      {viewMode === 'weekly' && (
        <div className="grid grid-cols-1 md:grid-cols-7 gap-3">
          {DAYS.map((day) => {
            const dayPosts = liveScheduledPosts.filter(
              (p) => getIstWeekday(p.scheduled_for) === day
            );
            const daySlots = filteredSlots.filter(
              (s) => !s.dayOfWeek || s.dayOfWeek === day || s.dayOfWeek === 'Daily'
            );
            return (
              <div
                key={day}
                onDragOver={(e) => e.preventDefault()}
                onDrop={() => {
                  if (draggedSlotId && onRescheduleSlot) {
                    const slot = effectiveSlots.find((s) => s.id === draggedSlotId);
                    if (slot) onRescheduleSlot(slot.id, day, slot.timeIst);
                  }
                  setDraggedSlotId(null);
                }}
                className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-3 space-y-2 min-h-[220px]"
              >
                <div className="flex items-center justify-between pb-2 border-b border-slate-100 dark:border-slate-800/70">
                  <span className="text-xs font-semibold text-slate-900 dark:text-slate-100">
                    {day}
                  </span>
                  <span className="text-[10px] font-mono text-slate-400 tabular-nums">
                    {isLive ? `${dayPosts.length} scheduled` : daySlots.length}
                  </span>
                </div>
                <div className="space-y-1.5">
                  {dayPosts.map((post) => (
                    <div
                      key={post.id}
                      className={`p-2 rounded-lg border text-[11px] ${
                        post.content_kind === 'reel'
                          ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-800 dark:text-emerald-200'
                          : 'border-emerald-500/35 bg-emerald-500/8 text-emerald-800 dark:text-emerald-200'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="font-mono font-semibold tabular-nums">
                          {getIstTimeLabel(post.scheduled_for)}
                        </span>
                        <span className="uppercase text-[9px] font-semibold">
                          {post.content_kind}
                        </span>
                      </div>
                      <p className="truncate font-medium mt-0.5">
                        {post.product_title || post.draft_caption || 'Scheduled post'}
                      </p>
                      <p className="text-[10px] opacity-80 capitalize truncate mt-0.5">
                        {post.channel.replace('_', ' ')} ·{' '}
                        {post.execution_summary?.mode === 'simulated_dry_run'
                          ? 'Simulated (DRY_RUN)'
                          : post.execution_summary?.mode === 'live_published'
                            ? 'Live published'
                            : post.execution_summary?.mode === 'reconciliation_required'
                              ? 'Reconcile'
                              : post.execution_summary?.mode === 'failed'
                                ? 'Failed'
                                : post.is_dry_run
                                  ? `${post.status} · DRY_RUN`
                                  : post.status}
                      </p>
                    </div>
                  ))}
                  {daySlots.map((slot) => (
                    <div
                      key={`${day}-${slot.id}`}
                      draggable={!isLive && Boolean(onRescheduleSlot)}
                      onDragStart={() => setDraggedSlotId(slot.id)}
                      className={`p-2 rounded-lg border text-[11px] transition-colors ${
                        slot.active
                          ? slot.contentKind === 'reel'
                            ? 'border-violet-500/30 bg-violet-500/8 text-violet-700 dark:text-violet-300'
                            : slot.contentKind === 'report'
                              ? 'border-amber-500/30 bg-amber-500/8 text-amber-700 dark:text-amber-300'
                              : 'border-blue-500/30 bg-blue-500/8 text-blue-700 dark:text-blue-300'
                          : 'border-slate-200 dark:border-slate-800 text-slate-400'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="font-mono font-semibold tabular-nums">{slot.timeIst}</span>
                        <span className="uppercase text-[9px]">{slot.language}</span>
                      </div>
                      <p className="truncate font-medium mt-0.5">{slot.label}</p>
                      <button
                        disabled={slotBusyId === slot.id}
                        onClick={() => handleToggleSlotAction(slot)}
                        className="mt-1 text-[10px] underline opacity-80 hover:opacity-100"
                      >
                        {slot.active ? 'Disable' : 'Enable'}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {viewMode === 'daily' && (
        <div className="space-y-5">
          {isLive && (
            <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl overflow-hidden">
              <div className="px-5 py-3 border-b border-slate-200 dark:border-slate-800/80 flex items-center justify-between">
                <h3 className="text-sm font-semibold">Live Scheduled Posts (IST)</h3>
                <span className="text-xs font-mono text-slate-500 tabular-nums">
                  {liveScheduledPosts.length} post{liveScheduledPosts.length === 1 ? '' : 's'}
                </span>
              </div>
              {liveScheduledPosts.length === 0 ? (
                <p className="px-5 py-6 text-xs text-slate-500 dark:text-slate-400">
                  No scheduled posts persisted in Django yet. Approve a draft in Content Review and click Schedule (IST).
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead className="text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800/80">
                      <tr>
                        <th className="text-left font-medium px-5 py-2.5">Scheduled (IST)</th>
                        <th className="text-left font-medium px-4 py-2.5">Product</th>
                        <th className="text-left font-medium px-4 py-2.5">Channel</th>
                        <th className="text-left font-medium px-4 py-2.5">Type</th>
                        <th className="text-left font-medium px-5 py-2.5">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                      {liveScheduledPosts.map((post) => (
                        <tr key={post.id}>
                          <td className="px-5 py-3 font-mono tabular-nums text-emerald-600 dark:text-emerald-400 whitespace-nowrap">
                            {formatIst(post.scheduled_for)}
                          </td>
                          <td className="px-4 py-3 font-medium truncate max-w-[240px]">
                            {post.product_title || '—'}
                          </td>
                          <td className="px-4 py-3 capitalize text-slate-500 dark:text-slate-400">
                            {post.channel.replace('_', ' ')}
                          </td>
                          <td className="px-4 py-3 uppercase text-slate-500 dark:text-slate-400">
                            {post.content_kind}
                          </td>
                          <td className="px-5 py-3 capitalize font-medium">
                            {post.execution_summary?.mode === 'simulated_dry_run'
                              ? 'Simulated (DRY_RUN)'
                              : post.execution_summary?.mode === 'live_published'
                                ? 'Live published'
                                : post.execution_summary?.mode === 'reconciliation_required'
                                  ? 'Reconciliation required'
                                  : post.execution_summary?.mode === 'failed'
                                    ? 'Failed'
                                    : `${post.status}${post.is_dry_run ? ' · DRY_RUN' : ''}`}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl overflow-hidden">
            <div className="px-5 py-3 border-b border-slate-200 dark:border-slate-800/80 flex items-center justify-between">
              <h3 className="text-sm font-semibold">Configured IST Posting Slots</h3>
              <span className="text-xs font-mono text-slate-500 tabular-nums">
                {filteredSlots.length} slot{filteredSlots.length === 1 ? '' : 's'}
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800/80">
                  <tr>
                    <th className="text-left font-medium px-5 py-3">Time (IST)</th>
                    <th className="text-left font-medium px-4 py-3">Slot label</th>
                    <th className="text-left font-medium px-4 py-3">Type</th>
                    <th className="text-left font-medium px-4 py-3">Language</th>
                    <th className="text-left font-medium px-4 py-3">Prep lead</th>
                    <th className="text-right font-medium px-5 py-3">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                  {filteredSlots.map((slot) => (
                    <tr key={slot.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                      <td className="px-5 py-3 font-mono tabular-nums text-emerald-600 dark:text-emerald-400 text-xs">
                        {slot.timeIst} IST
                      </td>
                      <td className="px-4 py-3 font-medium text-xs">{slot.label}</td>
                      <td className="px-4 py-3 text-xs capitalize text-slate-500 dark:text-slate-400">
                        {slot.contentKind === 'reel'
                          ? 'Music-only Reel'
                          : slot.contentKind === 'report'
                            ? 'Telegram Report'
                            : 'Image Post'}
                      </td>
                      <td className="px-4 py-3 text-xs uppercase text-slate-500 dark:text-slate-400">
                        {slot.language}
                      </td>
                      <td className="px-4 py-3 text-xs font-mono tabular-nums text-slate-500">
                        {slot.prepLeadMinutes}m
                      </td>
                      <td className="px-5 py-3 text-right space-x-2 whitespace-nowrap">
                        {isLive && (
                          <>
                            <button
                              onClick={() => {
                                setAddingSlot(false);
                                setEditingSlot(slot);
                                setSlotForm({
                                  timeIst: slot.timeIst,
                                  label: slot.label,
                                  contentKind: slot.contentKind,
                                  language: slot.language,
                                  prepLeadMinutes: slot.prepLeadMinutes,
                                  active: slot.active,
                                });
                              }}
                              className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded-md border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                            >
                              <Edit3 className="w-3 h-3" />
                              Edit
                            </button>
                            <button
                              disabled={slotBusyId === slot.id}
                              onClick={() => handleDeleteSlot(slot)}
                              className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded-md border border-rose-500/35 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50"
                            >
                              <Trash2 className="w-3 h-3" />
                            </button>
                          </>
                        )}
                        <button
                          disabled={slotBusyId === slot.id}
                          onClick={() => handleToggleSlotAction(slot)}
                          className={`px-2.5 py-1 text-xs font-medium rounded-md disabled:opacity-50 ${
                            slot.active
                              ? 'bg-emerald-600/15 text-emerald-700 dark:text-emerald-400'
                              : 'bg-slate-200 dark:bg-slate-800 text-slate-500'
                          }`}
                        >
                          {slot.active ? 'Enabled' : 'Disabled'}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {viewMode === 'monthly' && (
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5">
          <div className="grid grid-cols-7 gap-2 text-center text-[11px] font-medium text-slate-400 pb-2">
            {DAYS.map((d) => (
              <span key={d}>{d}</span>
            ))}
          </div>
          <div className="grid grid-cols-7 gap-2">
            {Array.from({ length: 28 }).map((_, idx) => {
              const dayNum = idx + 1;
              const dayImgs = isLive
                ? liveScheduledPosts.filter(
                    (p) => p.content_kind === 'image' && getIstDayNumber(p.scheduled_for) === dayNum
                  ).length
                : activeImages;
              const dayReels = isLive
                ? liveScheduledPosts.filter(
                    (p) => p.content_kind === 'reel' && getIstDayNumber(p.scheduled_for) === dayNum
                  ).length
                : activeReels;
              return (
                <div
                  key={idx}
                  className="border border-slate-100 dark:border-slate-800/70 rounded-lg p-2 min-h-[72px] flex flex-col justify-between text-xs"
                >
                  <span className="font-mono text-[11px] text-slate-500 tabular-nums">{dayNum}</span>
                  <div className="text-[10px] text-slate-500 dark:text-slate-400 space-y-0.5">
                    <p className="text-blue-600 dark:text-blue-400 tabular-nums">{dayImgs} img</p>
                    <p className="text-violet-600 dark:text-violet-400 tabular-nums">{dayReels} reel</p>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

interface AutomationCenterProps {
  workspace: WorkspaceConfig;
  liveWorkspaceId?: string | null;
  products?: Product[];
  drafts?: ContentDraft[];
  jobs?: AutomationJob[];
  onUpdateWorkspace: (patch: Partial<WorkspaceConfig>) => void;
  onWorkspaceSynced?: (record: WorkspaceApiRecord) => void;
  onNotify?: (msg: string) => void;
  onNavigate?: (route: AppRoute) => void;
}

export function AutomationCenterView({
  workspace,
  liveWorkspaceId,
  products = [],
  drafts = [],
  jobs = [],
  onUpdateWorkspace,
  onWorkspaceSynced,
  onNotify,
  onNavigate,
}: AutomationCenterProps) {
  const queryClient = useQueryClient();
  const isLive = Boolean(liveWorkspaceId && workspace.apiBaseUrl);
  const [toggleBusy, setToggleBusy] = useState(false);
  const [confirmResume, setConfirmResume] = useState(false);
  const [controlError, setControlError] = useState<string | null>(null);
  const [campaignDayTab, setCampaignDayTab] = useState<'today' | 'tomorrow'>('tomorrow');
  const [campaignBusy, setCampaignBusy] = useState<string | null>(null);
  const [campaignFeedback, setCampaignFeedback] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);

  const [autopilotBusy, setAutopilotBusy] = useState(false);
  const [liveAuthModalOpen, setLiveAuthModalOpen] = useState(false);
  const [liveAuthPhrase, setLiveAuthPhrase] = useState('');
  const [healthCategory, setHealthCategory] = useState<string>('all');
  const [includeLiveProbes, setIncludeLiveProbes] = useState(false);
  const [healthTesting, setHealthTesting] = useState(false);
  const [healthTestResult, setHealthTestResult] = useState<V7ConnectionTestResponse | null>(null);

  const liveWorkspaceQuery = useQuery({
    queryKey: ['workspace-detail', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceDetail(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveJobsQuery = useQuery({
    queryKey: ['workspace-render-jobs', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchAutomationJobs(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveCampaignQuery = useQuery({
    queryKey: ['daily-campaign', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchDailyCampaign(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const freeTierQuery = useQuery({
    queryKey: ['free-tier-status', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchFreeTierStatus(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const autopilotV6Query = useQuery<AutopilotV6StatusResponse>({
    queryKey: ['autopilot-v6-status', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchAutopilotV6Status(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const healthQuery = useQuery<V7HealthReport>({
    queryKey: ['automation-health', workspace.apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchAutomationHealth(workspace.apiBaseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const freeTier: FreeTierQuotaStatus | null =
    freeTierQuery.data ?? healthQuery.data?.free_tier ?? liveCampaignQuery.data?.free_tier ?? null;
  const autopilotV6 = autopilotV6Query.data ?? null;
  const healthReport = healthQuery.data ?? null;

  const wsRecord = liveWorkspaceQuery.data ?? null;
  const safeguards =
    liveCampaignQuery.data?.safeguards ?? wsRecord?.publishing_safeguards ?? workspace.publishingSafeguards ?? null;
  const role = wsRecord?.role ?? workspace.role ?? null;
  const isOwner = role === 'owner';
  const isAdminOrOwner = role === 'owner' || role === 'admin';
  const effectivePause = wsRecord ? wsRecord.global_pause : workspace.globalPause;

  const liveJobs = liveJobsQuery.data ?? [];
  const completedRenders = isLive
    ? liveJobs.filter(
        (j) =>
          j.status === 'completed' &&
          (j.job_type === 'render_image' || j.job_type === 'render_video')
      ).length
    : jobs.filter((j) => j.status === 'completed').length;
  const failedCount = isLive
    ? liveJobs.filter((j) => j.status === 'failed').length
    : jobs.filter((j) => j.status === 'failed').length;
  const queuedCount = isLive
    ? liveJobs.filter((j) => j.status === 'queued').length
    : jobs.filter((j) => j.status === 'queued').length;

  const pipelineStages = [
    { name: 'Discovery', metric: isLive ? 'Live rules' : `${products.length} items`, state: 'ready', route: 'discovery' as AppRoute },
    { name: 'Verification', metric: 'Price & URL', state: 'ready', route: 'catalog' as AppRoute },
    { name: 'AI Content', metric: isLive ? 'Server Gemini' : `${drafts.length} drafts`, state: 'ready', route: 'content' as AppRoute },
    { name: 'Media Render', metric: `${completedRenders} done`, state: failedCount > 0 ? 'attention' : 'ready', route: 'media' as AppRoute },
    { name: 'Approval', metric: 'Human gate', state: 'gated', route: 'content' as AppRoute },
    { name: 'Scheduling', metric: `${workspace.maxImagesPerDay} img · ${workspace.maxReelsPerDay} reel`, state: 'ready', route: 'calendar' as AppRoute },
    {
      name: 'Publishing',
      metric: safeguards?.live_publishing_allowed ? 'Live permitted' : 'DRY_RUN only',
      state: safeguards?.live_publishing_allowed ? 'ready' : 'gated',
      route: 'queue' as AppRoute,
    },
    { name: 'Analytics', metric: 'Real clicks', state: 'ready', route: 'analytics' as AppRoute },
    { name: 'Telegram', metric: '22:00 IST', state: 'ready', route: 'integrations' as AppRoute },
  ];

  const handleToggleGlobalPause = async (nextPause: boolean, confirmed = false) => {
    if (!isLive || !liveWorkspaceId) {
      onUpdateWorkspace({ globalPause: nextPause });
      return;
    }
    setControlError(null);
    setToggleBusy(true);
    try {
      const updated = await updateWorkspacePublishingControls(
        workspace.apiBaseUrl,
        liveWorkspaceId,
        {
          global_pause: nextPause,
          confirm_live_controls: confirmed,
        }
      );
      queryClient.setQueryData(['workspace-detail', workspace.apiBaseUrl, liveWorkspaceId], updated);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['integrations-status'] }),
        queryClient.invalidateQueries({ queryKey: ['daily-campaign'] }),
      ]);
      onWorkspaceSynced?.(updated);
      setConfirmResume(false);
      onNotify?.(
        nextPause
          ? 'Emergency Pause enabled: all scheduled live & automated runs halted.'
          : updated.publishing_safeguards.live_publishing_allowed
            ? 'Workspace resumed. Explicit live scheduling is now permitted.'
            : 'Workspace resumed (remaining gates keep publishing in DRY_RUN).'
      );
    } catch (err) {
      setControlError(err instanceof Error ? err.message : 'Unable to update global pause state.');
    } finally {
      setToggleBusy(false);
    }
  };

  const handleRunPreparation = async (target: 'today' | 'tomorrow') => {
    if (!isLive || !liveWorkspaceId) return;
    setCampaignBusy(`prepare-${target}`);
    setCampaignFeedback(null);
    try {
      const res = await runDailyPreparation(workspace.apiBaseUrl, liveWorkspaceId, target);
      queryClient.setQueryData(['daily-campaign', workspace.apiBaseUrl, liveWorkspaceId], res.campaign);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-scheduled-posts'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] }),
      ]);
      const planned = Number((res.preparation as { planned_count?: number }).planned_count ?? 0);
      const reason = String((res.preparation as { reason?: string }).reason || '');
      const msg =
        planned > 0
          ? `Prepared ${planned} post(s) for ${target.toUpperCase()} IST in Content Review (captions + renders queued).`
          : reason || `No additional unscheduled IST slots to prepare for ${target}.`;
      setCampaignDayTab(target);
      setCampaignFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setCampaignFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Daily campaign preparation failed.',
      });
    } finally {
      setCampaignBusy(null);
    }
  };

  const handleSendDailyReport = async () => {
    if (!isLive || !liveWorkspaceId) return;
    setCampaignBusy('report');
    setCampaignFeedback(null);
    try {
      const res = await sendDailyCampaignReport(workspace.apiBaseUrl, liveWorkspaceId, true);
      queryClient.setQueryData(['daily-campaign', workspace.apiBaseUrl, liveWorkspaceId], res.campaign);
      const delivered = Boolean((res.report as { delivered_telegram?: boolean }).delivered_telegram);
      const msg = delivered
        ? '22:00 IST Daily Performance Report sent to Telegram.'
        : '22:00 IST Daily Performance Report compiled (Telegram delivery skipped or unconfigured).';
      setCampaignFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setCampaignFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to send daily report.',
      });
    } finally {
      setCampaignBusy(null);
    }
  };

  const campaignData: DailyCampaignStatusResponse | null = liveCampaignQuery.data ?? null;
  const activePlan =
    campaignData && (campaignDayTab === 'today' ? campaignData.today : campaignData.tomorrow);

  const handleConfigureAutopilotV6 = async (patch: Record<string, unknown>) => {
    if (!isLive || !liveWorkspaceId) return;
    setAutopilotBusy(true);
    setControlError(null);
    try {
      const updated = await configureAutopilotV6(workspace.apiBaseUrl, liveWorkspaceId, patch);
      queryClient.setQueryData(['autopilot-v6-status', workspace.apiBaseUrl, liveWorkspaceId], updated);
      await queryClient.invalidateQueries({ queryKey: ['daily-campaign'] });
      onNotify?.(
        updated.config.enabled
          ? `Full Autopilot V6 updated (${updated.execution_mode}).`
          : 'Full Autopilot V6 paused (manual workflow active).'
      );
    } catch (err) {
      setControlError(err instanceof Error ? err.message : 'Unable to update Autopilot V6 settings.');
    } finally {
      setAutopilotBusy(false);
    }
  };

  const handleAuthorizeLiveAutopilot = async () => {
    if (!isLive || !liveWorkspaceId) return;
    setAutopilotBusy(true);
    setControlError(null);
    try {
      const updated = await authorizeAutopilotV6Live(
        workspace.apiBaseUrl,
        liveWorkspaceId,
        liveAuthPhrase.trim()
      );
      queryClient.setQueryData(['autopilot-v6-status', workspace.apiBaseUrl, liveWorkspaceId], updated);
      setLiveAuthModalOpen(false);
      setLiveAuthPhrase('');
      onNotify?.('Owner live authorization recorded for Full Autopilot V6.');
    } catch (err) {
      setControlError(err instanceof Error ? err.message : 'Live authorization failed.');
    } finally {
      setAutopilotBusy(false);
    }
  };

  const handleRunAutopilotV6Cycle = async () => {
    if (!isLive || !liveWorkspaceId) return;
    setAutopilotBusy(true);
    setCampaignFeedback(null);
    try {
      const res = await runAutopilotV6Cycle(workspace.apiBaseUrl, liveWorkspaceId);
      queryClient.setQueryData(['autopilot-v6-status', workspace.apiBaseUrl, liveWorkspaceId], res.status);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['daily-campaign'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-scheduled-posts'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] }),
      ]);
      const todayCount = Number((res.today as { planned_count?: number }).planned_count ?? 0);
      const tomorrowCount = Number((res.tomorrow as { planned_count?: number }).planned_count ?? 0);
      const rec = res.recovery;
      const recoveredTotal = rec ? rec.scheduled_count + rec.attached_posts : 0;
      const blockedTotal = rec ? rec.blocked_count + rec.failed_count : 0;
      const recoveryNote = rec
        ? ` Recovered ${recoveredTotal} completed creative(s)${blockedTotal > 0 ? ` (${blockedTotal} blocked/failed)` : ''}.`
        : '';
      const msg = `Autopilot V6 scheduled ${todayCount} open Today slot(s) and ${tomorrowCount} Tomorrow slot(s).${recoveryNote}`;
      setCampaignFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setCampaignFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to run Autopilot V6 scheduling cycle.',
      });
    } finally {
      setAutopilotBusy(false);
    }
  };

  const handleRefreshFreeTierProbe = async () => {
    if (!isLive || !liveWorkspaceId) return;
    setCampaignBusy('probe-free');
    try {
      const fresh = await fetchFreeTierStatus(workspace.apiBaseUrl, liveWorkspaceId, true);
      queryClient.setQueryData(['free-tier-status', workspace.apiBaseUrl, liveWorkspaceId], fresh);
      await queryClient.invalidateQueries({ queryKey: ['automation-health', workspace.apiBaseUrl, liveWorkspaceId] });
      onNotify?.('Updated GitHub Actions, Cloudinary, Neon, and Gemini free-tier usage.');
    } catch (err) {
      setCampaignFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to refresh free-tier usage.',
      });
    } finally {
      setCampaignBusy(null);
    }
  };

  const handleRunHealthTests = async () => {
    if (!isLive || !liveWorkspaceId) return;
    setHealthTesting(true);
    try {
      const res = await runAutomationHealthTests(
        workspace.apiBaseUrl,
        liveWorkspaceId,
        includeLiveProbes
      );
      setHealthTestResult(res);
      await queryClient.invalidateQueries({
        queryKey: ['automation-health', workspace.apiBaseUrl, liveWorkspaceId],
      });
      onNotify?.(
        res.ok
          ? `All ${res.results.length} V7 connection checks passed.`
          : 'Connection test completed with warnings — review subsystem diagnostics.'
      );
    } catch (err) {
      setCampaignFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to run connection tests.',
      });
    } finally {
      setHealthTesting(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Automation Center"
        subtitle="Daily Campaign Planner (6 images + 2 music-only Reels IST), advance preparation, human review gate, and 22:00 IST Telegram reporting."
        action={
          <div className="flex items-center gap-2 flex-wrap">
            {isLive && (
              <button
                disabled={campaignBusy !== null}
                onClick={() => handleRunPreparation(campaignDayTab)}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 whitespace-nowrap"
              >
                {campaignBusy?.startsWith('prepare-') ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Sparkles className="w-3.5 h-3.5" />
                )}
                Run Daily Preparation
              </button>
            )}
            {isLive && !isAdminOrOwner ? (
              <span className="text-xs font-mono text-slate-400">
                {effectivePause ? 'Paused (owner/admin control)' : 'Active (owner/admin control)'}
              </span>
            ) : effectivePause ? (
              <button
                disabled={toggleBusy}
                onClick={() => {
                  if (isLive) {
                    setConfirmResume(true);
                    setControlError(null);
                  } else {
                    onUpdateWorkspace({ globalPause: false });
                  }
                }}
                className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg text-white whitespace-nowrap bg-blue-600 hover:bg-blue-500 disabled:opacity-50"
              >
                <Play className="w-3.5 h-3.5" />
                Resume Workspace Queue
              </button>
            ) : (
              <button
                disabled={toggleBusy}
                onClick={() => handleToggleGlobalPause(true)}
                className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg text-white whitespace-nowrap bg-rose-600 hover:bg-rose-500 disabled:opacity-50"
              >
                <Pause className="w-3.5 h-3.5" />
                Emergency Pause
              </button>
            )}
          </div>
        }
      />

      {confirmResume && isLive && (
        <div className="p-4 rounded-xl border border-amber-500/35 bg-amber-500/10 flex flex-wrap items-center justify-between gap-3 text-xs text-amber-800 dark:text-amber-200">
          <span>
            Confirm disabling <b>global_pause</b> for this workspace. Existing DRY_RUN jobs are never converted to live posts.
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setConfirmResume(false)}
              className="px-3 py-1.5 rounded-lg border border-amber-500/35"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={toggleBusy}
              onClick={() => handleToggleGlobalPause(false, true)}
              className="px-3 py-1.5 font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
            >
              {toggleBusy ? 'Resuming...' : 'Confirm Resume'}
            </button>
          </div>
        </div>
      )}

      {controlError && <ErrorBanner message={controlError} />}

      {campaignFeedback && (
        <div
          className={`flex items-center justify-between gap-3 px-4 py-3 rounded-xl border text-xs ${
            campaignFeedback.tone === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{campaignFeedback.text}</span>
          <button onClick={() => setCampaignFeedback(null)} className="underline shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {/* Independent Instagram Organic Content Mode */}
      {isLive && liveWorkspaceId && (
        <OrganicContentPanel
          apiBaseUrl={workspace.apiBaseUrl}
          workspaceId={liveWorkspaceId}
          isOwner={isOwner}
          isAdminOrOwner={isAdminOrOwner}
          onNotify={onNotify}
        />
      )}

      {/* Full Autopilot V6 — Affiliate Link Only Control Center */}
      {isLive && autopilotV6 && (
        <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2 flex-wrap">
                <Cpu className="w-4 h-4 text-emerald-500" />
                <h2 className="text-sm font-semibold">Full Autopilot V6 — Affiliate Link Only Workflow</h2>
                <span
                  className={`text-[11px] font-mono px-2 py-0.5 rounded border ${
                    autopilotV6.config.enabled
                      ? autopilotV6.execution_mode === 'autopilot_live' && autopilotV6.live_publishing_permitted
                        ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300'
                        : 'border-blue-500/40 bg-blue-500/10 text-blue-600 dark:text-blue-300'
                      : 'border-slate-300 dark:border-slate-700 text-slate-500'
                  }`}
                >
                  {autopilotV6.config.enabled ? autopilotV6.execution_mode : 'manual'}
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Submit an Amazon affiliate link via Telegram; research, catalog fetch, media acquisition, auto-validation, bilingual copy, 15-preset rendering, quality gating, and IST scheduling run automatically.
              </p>
            </div>

            <div className="flex items-center gap-2 flex-wrap">
              {isAdminOrOwner && (
                <button
                  type="button"
                  disabled={autopilotBusy}
                  onClick={() =>
                    handleConfigureAutopilotV6({
                      enabled: !autopilotV6.config.enabled,
                      execution_mode: !autopilotV6.config.enabled
                        ? autopilotV6.config.execution_mode === 'manual'
                          ? 'auto_dry_run'
                          : autopilotV6.config.execution_mode
                        : autopilotV6.config.execution_mode,
                    })
                  }
                  className={`px-3.5 py-1.5 text-xs font-semibold rounded-lg text-white disabled:opacity-50 ${
                    autopilotV6.config.enabled
                      ? 'bg-emerald-600 hover:bg-emerald-500'
                      : 'bg-slate-700 hover:bg-slate-600'
                  }`}
                >
                  {autopilotV6.config.enabled ? 'Full Autopilot: ON' : 'Full Autopilot: OFF'}
                </button>
              )}
              {autopilotV6.config.enabled && (
                <button
                  type="button"
                  disabled={autopilotBusy}
                  onClick={handleRunAutopilotV6Cycle}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-emerald-500/40 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 disabled:opacity-50"
                >
                  {autopilotBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                  Schedule Open Slots Now
                </button>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
            <div className="p-3 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-2">
              <div className="flex items-center justify-between">
                <span className="font-semibold">Execution Mode</span>
                <span className="font-mono text-[11px] text-slate-500">
                  {autopilotV6.config.live_authorized.authorized ? 'Owner Live Authorized' : 'Live Auth Required'}
                </span>
              </div>
              <div className="grid grid-cols-3 gap-1">
                {(['manual', 'auto_dry_run', 'autopilot_live'] as AutopilotV6Mode[]).map((modeKey) => {
                  const disabled =
                    autopilotBusy || !isAdminOrOwner || (modeKey === 'autopilot_live' && !isOwner);
                  const active = autopilotV6.config.execution_mode === modeKey;
                  return (
                    <button
                      key={modeKey}
                      type="button"
                      disabled={disabled}
                      onClick={() =>
                        handleConfigureAutopilotV6({
                          execution_mode: modeKey,
                          enabled: modeKey === 'manual' ? false : true,
                        })
                      }
                      className={`px-2 py-1.5 rounded text-[11px] font-medium border transition ${
                        active
                          ? 'border-emerald-500 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                          : 'border-slate-200 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800/70'
                      } disabled:opacity-45`}
                    >
                      {modeKey === 'manual' ? 'Manual' : modeKey === 'auto_dry_run' ? 'Auto Dry-Run' : 'Autopilot Live'}
                    </button>
                  );
                })}
              </div>
              {isOwner && !autopilotV6.config.live_authorized.authorized && (
                <button
                  type="button"
                  onClick={() => setLiveAuthModalOpen(true)}
                  className="w-full py-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300 font-medium hover:bg-amber-500/15"
                >
                  One-Time Owner Live Authorization
                </button>
              )}
              {autopilotV6.live_blockers.length > 0 && (
                <p className="text-[11px] text-amber-600 dark:text-amber-300">
                  Live blockers: {autopilotV6.live_blockers.join(' · ')}
                </p>
              )}
            </div>

            <div className="p-3 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold">Scheduler Heartbeat</span>
                <span
                  className={`font-mono text-[11px] ${
                    autopilotV6.scheduler.heartbeat.healthy ? 'text-emerald-500' : 'text-amber-500'
                  }`}
                >
                  {autopilotV6.scheduler.heartbeat.healthy ? 'Healthy' : 'Stale / Pending'}
                </span>
              </div>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Next research: <span className="font-mono">{autopilotV6.scheduler.next_research_ist || '06:00 IST'}</span>
              </p>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Slots (IST): {autopilotV6.scheduler.research_slots_ist.join(', ')}
              </p>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Last tick:{' '}
                <span className="font-mono">
                  {autopilotV6.scheduler.heartbeat.last_tick_at
                    ? new Date(autopilotV6.scheduler.heartbeat.last_tick_at).toLocaleString()
                    : 'Not recorded yet'}
                </span>
              </p>
            </div>

            <div className="p-3 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] grid grid-cols-2 gap-2 text-[11px]">
              <div>
                <p className="text-slate-500">Links Required</p>
                <p className="font-mono text-sm font-semibold">{autopilotV6.metrics.affiliate_links_required}</p>
              </div>
              <div>
                <p className="text-slate-500">Auto-Validated</p>
                <p className="font-mono text-sm font-semibold text-emerald-600 dark:text-emerald-400">
                  {autopilotV6.metrics.products_auto_validated_today} today ({autopilotV6.metrics.products_auto_validated_total} total)
                </p>
              </div>
              <div>
                <p className="text-slate-500">Rendering Now</p>
                <p className="font-mono text-sm font-semibold">
                  {autopilotV6.metrics.images_generating} img · {autopilotV6.metrics.reels_generating} reel
                </p>
              </div>
              <div>
                <p className="text-slate-500">Today Posts</p>
                <p className="font-mono text-sm font-semibold">
                  {autopilotV6.metrics.published_posts_today_live} live · {autopilotV6.metrics.scheduled_posts_pending} queued
                </p>
              </div>
            </div>
          </div>

          {liveAuthModalOpen && isOwner && (
            <div className="p-4 rounded-xl border border-amber-500/40 bg-amber-500/10 space-y-3 text-xs">
              <div className="space-y-1">
                <p className="font-semibold text-amber-800 dark:text-amber-200">
                  Confirm One-Time Owner Authorization for Live Autopilot Publishing
                </p>
                <p className="text-amber-700 dark:text-amber-300">
                  Type <code className="font-mono font-semibold">ENABLE LIVE AUTOPILOT</code> below. Live publishing remains gated behind Emergency Pause, Quality Gate, and connected Instagram tokens. Existing DRY_RUN posts remain untouched.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={liveAuthPhrase}
                  onChange={(e) => setLiveAuthPhrase(e.target.value)}
                  placeholder="ENABLE LIVE AUTOPILOT"
                  className="px-3 py-1.5 rounded-lg border border-amber-500/40 bg-white dark:bg-[#060D1A] font-mono text-xs min-w-[240px]"
                />
                <button
                  type="button"
                  disabled={autopilotBusy || liveAuthPhrase.trim() !== 'ENABLE LIVE AUTOPILOT'}
                  onClick={handleAuthorizeLiveAutopilot}
                  className="px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50"
                >
                  Authorize Live Autopilot
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setLiveAuthModalOpen(false);
                    setLiveAuthPhrase('');
                  }}
                  className="px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}

          {autopilotV6.scheduling_diagnostics && (() => {
            const diag = autopilotV6.scheduling_diagnostics;
            const lastRec = diag.last_recovery;
            const hasUnscheduled = diag.unscheduled_creatives.length > 0;
            const displayCounts = hasUnscheduled
              ? diag.reason_counts
              : (lastRec?.reason_counts ?? diag.reason_counts);
            const displayItems = hasUnscheduled
              ? diag.unscheduled_creatives
              : (lastRec?.creatives ?? []);
            const countsSubtitle = hasUnscheduled
              ? `${diag.unscheduled_creatives_count} completed unscheduled creative(s)`
              : lastRec
                ? `Latest recovery run (${lastRec.evaluated_count} evaluated)`
                : 'No pending unscheduled creatives';

            return (
              <div className="p-3.5 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2 flex-wrap">
                      <CalendarClock className="w-3.5 h-3.5 text-emerald-500" />
                      <span className="font-semibold">
                        Scheduling Diagnostics &amp; Deferred Media ({diag.search_window_days_ist}-Day IST Window)
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-500 dark:text-slate-400">
                      {countsSubtitle}
                      {lastRec?.ran_at && (
                        <>
                          {' · '}Last recovery <span className="font-mono">{formatIst(lastRec.ran_at)}</span>
                          {lastRec.worker_id ? ` (${lastRec.worker_id})` : ''}
                        </>
                      )}
                    </p>
                  </div>
                  {lastRec && (
                    <div className="text-[11px] font-mono tabular-nums text-slate-500 dark:text-slate-400">
                      {lastRec.scheduled_count + lastRec.attached_posts} scheduled · {lastRec.deferred_count} deferred · {lastRec.blocked_count} quality-blocked · {lastRec.failed_count} failed
                    </div>
                  )}
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
                  {AUTOPILOT_OUTCOME_ORDER.map((item) => {
                    const count = Number(displayCounts?.[item.key] ?? 0);
                    return (
                      <div
                        key={item.key}
                        className={`px-2.5 py-2 rounded-md border ${
                          count > 0
                            ? item.toneClass
                            : 'border-slate-200/70 dark:border-slate-800/80 text-slate-500 dark:text-slate-400 bg-white/60 dark:bg-[#0C1527]/50'
                        }`}
                      >
                        <div className="flex items-center gap-1.5">
                          <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${count > 0 ? item.dotClass : 'bg-slate-400/50'}`} />
                          <span className="font-mono tabular-nums text-sm font-semibold">{count}</span>
                        </div>
                        <p className="text-[11px] leading-snug mt-0.5">{item.label}</p>
                      </div>
                    );
                  })}
                </div>

                {displayItems.length > 0 ? (
                  <div className="divide-y divide-slate-200/80 dark:divide-slate-800/80 border border-slate-200/80 dark:border-slate-800/80 rounded-md bg-white dark:bg-[#0C1527] max-h-60 overflow-y-auto">
                    {displayItems.map((creative, idx) => {
                      const meta = getOutcomeMeta(creative.outcome);
                      const nextDate =
                        creative.next_eligible_date_ist ||
                        creative.candidate_next_date_ist ||
                        creative.date_ist;
                      const nextTime = creative.candidate_next_time_ist || creative.time_ist;
                      const dims =
                        creative.width && creative.height ? `${creative.width}×${creative.height}` : null;
                      const dur =
                        creative.duration_seconds != null ? `${Math.round(creative.duration_seconds)}s` : null;
                      const blockedInfo =
                        creative.blocking_dates && creative.blocking_dates.length > 0
                          ? `Blocked ${creative.blocking_dates.join(', ')}`
                          : null;
                      const metaParts = [
                        creative.content_kind.toUpperCase(),
                        dims,
                        dur,
                        blockedInfo,
                        nextDate ? `Slot ${nextDate}${nextTime ? ` ${nextTime} IST` : ''}` : null,
                      ].filter(Boolean);

                      return (
                        <div
                          key={`${creative.asset_id}-${idx}`}
                          className="px-3 py-2.5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
                        >
                          <div className="min-w-0 space-y-0.5">
                            <div className="flex items-center gap-2 flex-wrap">
                              <span className="font-medium text-xs truncate max-w-[320px]">
                                {creative.product_title}
                              </span>
                              <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400">
                                {metaParts.join(' · ')}
                              </span>
                            </div>
                            <p className="text-[11px] text-slate-600 dark:text-slate-300">{creative.reason}</p>
                            {creative.quality_errors && creative.quality_errors.length > 0 && (
                              <p className="text-[11px] text-rose-600 dark:text-rose-400">
                                {creative.quality_errors.join(' · ')}
                              </p>
                            )}
                          </div>
                          <div className="shrink-0 flex items-center gap-1.5 self-start sm:self-center">
                            <span className={`w-1.5 h-1.5 rounded-full ${meta.dotClass}`} />
                            <span className="text-[11px] font-medium whitespace-nowrap">
                              {creative.outcome_label || meta.label}
                            </span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    All completed Autopilot creatives are scheduled across the 7-day IST window.
                  </p>
                )}
              </div>
            );
          })()}

          {(autopilotV6.auto_skipped_products.length > 0 || autopilotV6.recent_errors.length > 0) && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
              {autopilotV6.auto_skipped_products.length > 0 && (
                <div className="p-3 rounded-lg border border-amber-500/30 bg-amber-500/5 space-y-1.5">
                  <p className="font-semibold text-amber-700 dark:text-amber-300">
                    Auto-Skipped Products ({autopilotV6.auto_skipped_products.length})
                  </p>
                  <div className="space-y-1 max-h-36 overflow-y-auto">
                    {autopilotV6.auto_skipped_products.slice(0, 6).map((item, i) => (
                      <div key={`${item.product_id}-${i}`} className="text-[11px] flex justify-between gap-2">
                        <span className="font-medium truncate">{item.product_title}</span>
                        <span className="text-slate-500 shrink-0">{item.reason}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              {autopilotV6.recent_errors.length > 0 && (
                <div className="p-3 rounded-lg border border-rose-500/30 bg-rose-500/5 space-y-1.5">
                  <p className="font-semibold text-rose-700 dark:text-rose-300">
                    Recent Errors / Blockers ({autopilotV6.recent_errors.length})
                  </p>
                  <div className="space-y-1 max-h-36 overflow-y-auto">
                    {autopilotV6.recent_errors.slice(0, 6).map((errItem) => (
                      <div key={errItem.job_id} className="text-[11px]">
                        <span className="font-mono text-rose-500">{errItem.job_type}:</span> {errItem.reason}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* Strict Free Mode & Infrastructure Quota Monitor */}
      {isLive && freeTier && (
        <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-emerald-500" />
                <h2 className="text-sm font-semibold">Strict Free Mode &amp; Quota Guard</h2>
                <span className="text-[11px] font-mono text-emerald-600 dark:text-emerald-400">
                  ₹{freeTier.policy.monthly_paid_api_budget_inr}/mo budget · FFmpeg only · Billing off
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Monitors GitHub Actions, Cloudinary, and Gemini free-tier text calls ({freeTier.policy.gemini_text_model}), auto-pausing generation at {freeTier.policy.pause_at_pct}% before exceeding free limits.
              </p>
            </div>
            <button
              type="button"
              disabled={campaignBusy !== null}
              onClick={handleRefreshFreeTierProbe}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
            >
              {campaignBusy === 'probe-free' ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <RefreshCw className="w-3.5 h-3.5" />
              )}
              Check Free Quotas
            </button>
          </div>

          {freeTier.generation_paused && (
            <div className="p-3 rounded-lg border border-amber-500/35 bg-amber-500/10 text-xs text-amber-800 dark:text-amber-200 flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-500" />
              <span>
                <strong>Auto-Paused Before Quota Limit:</strong> {freeTier.pause_reasons.join(' ')}
              </span>
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
            <div className="p-3.5 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold">GitHub Actions</span>
                <span className={`font-mono tabular-nums ${freeTier.quotas.github_actions.paused ? 'text-amber-500' : 'text-emerald-600 dark:text-emerald-400'}`}>
                  {freeTier.quotas.github_actions.usage_pct}%
                </span>
              </div>
              <ProgressBar
                value={freeTier.quotas.github_actions.usage_pct}
                tone={freeTier.quotas.github_actions.paused ? 'amber' : 'emerald'}
              />
              <p className="text-[11px] font-mono tabular-nums text-slate-500 dark:text-slate-400">
                {freeTier.quotas.github_actions.used} / {freeTier.quotas.github_actions.limit} min · {freeTier.quotas.github_actions.runs_this_month} run(s)
              </p>
            </div>

            <div className="p-3.5 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold">Cloudinary Free Tier</span>
                <span className={`font-mono tabular-nums ${freeTier.quotas.cloudinary.paused ? 'text-amber-500' : 'text-emerald-600 dark:text-emerald-400'}`}>
                  {freeTier.quotas.cloudinary.usage_pct}%
                </span>
              </div>
              <ProgressBar
                value={freeTier.quotas.cloudinary.usage_pct}
                tone={freeTier.quotas.cloudinary.paused ? 'amber' : 'blue'}
              />
              <p className="text-[11px] font-mono tabular-nums text-slate-500 dark:text-slate-400">
                {freeTier.quotas.cloudinary.storage_mb} / {freeTier.quotas.cloudinary.storage_limit_mb} MB · {freeTier.quotas.cloudinary.monthly_uploads}/{freeTier.quotas.cloudinary.monthly_uploads_limit} uploads
                {typeof freeTier.quotas.cloudinary.bandwidth_used_mb === 'number'
                  ? ` · ${freeTier.quotas.cloudinary.bandwidth_used_mb} MB bw`
                  : ''}
              </p>
            </div>

            <div className="p-3.5 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold">Gemini Free Text (IST)</span>
                <span className={`font-mono tabular-nums ${freeTier.quotas.gemini_free_tier.paused ? 'text-amber-500' : 'text-emerald-600 dark:text-emerald-400'}`}>
                  {freeTier.quotas.gemini_free_tier.usage_pct}%
                </span>
              </div>
              <ProgressBar
                value={freeTier.quotas.gemini_free_tier.usage_pct}
                tone={freeTier.quotas.gemini_free_tier.paused ? 'amber' : 'violet'}
              />
              <p className="text-[11px] font-mono tabular-nums text-slate-500 dark:text-slate-400">
                {freeTier.quotas.gemini_free_tier.used} / {freeTier.quotas.gemini_free_tier.limit} reqs today · {freeTier.quotas.gemini_free_tier.model}
              </p>
            </div>

            <div className="p-3.5 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold">Neon PostgreSQL</span>
                <span className="font-mono tabular-nums text-emerald-600 dark:text-emerald-400">
                  {freeTier.quotas.neon_database ? `${freeTier.quotas.neon_database.usage_pct}%` : '—'}
                </span>
              </div>
              <ProgressBar
                value={freeTier.quotas.neon_database?.usage_pct ?? 0}
                tone={(freeTier.quotas.neon_database?.usage_pct ?? 0) >= 85 ? 'amber' : 'emerald'}
              />
              <p className="text-[11px] font-mono tabular-nums text-slate-500 dark:text-slate-400">
                {freeTier.quotas.neon_database?.storage_mb != null
                  ? `${freeTier.quotas.neon_database.storage_mb} / ${freeTier.quotas.neon_database.limit_mb} MB`
                  : `Vendor: ${freeTier.quotas.neon_database?.vendor ?? 'postgresql'}`}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-[11px] text-slate-500 dark:text-slate-400 border-t border-slate-200/70 dark:border-slate-800/70">
            <div className="font-mono tabular-nums">
              {freeTier.next_daily_reset_ist
                ? `Daily reset: ${formatIst(freeTier.next_daily_reset_ist)}`
                : 'Daily reset: 00:00 IST'}
              {freeTier.next_monthly_reset_ist
                ? ` · Monthly reset: ${formatIst(freeTier.next_monthly_reset_ist)}`
                : ''}
            </div>
            {freeTier.provider_rate_limits && Object.keys(freeTier.provider_rate_limits).length > 0 && (
              <div className="flex flex-wrap items-center gap-3 font-mono tabular-nums">
                {Object.entries(freeTier.provider_rate_limits).map(([prov, info]) => (
                  <span
                    key={prov}
                    className={
                      info.cooling_down
                        ? 'text-amber-600 dark:text-amber-400'
                        : 'text-slate-600 dark:text-slate-300'
                    }
                  >
                    {prov.replace(/_/g, ' ')}: {info.calls_today} calls
                    {info.cooling_down && info.cooldown_until
                      ? ` · Cooldown until ${formatIst(info.cooldown_until)}`
                      : ''}
                  </span>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      {/* V7 Platform Health Monitor (22 Subsystems) */}
      {isLive && healthReport && (() => {
        const categories = ['all', ...Array.from(new Set(healthReport.subsystems.map((s) => s.category)))];
        const visibleSubsystems =
          healthCategory === 'all'
            ? healthReport.subsystems
            : healthReport.subsystems.filter((s) => s.category === healthCategory);

        const statusStyle = (st: V7SubsystemHealth['status']) => {
          switch (st) {
            case 'healthy':
              return { label: 'Healthy', cls: 'text-emerald-600 dark:text-emerald-400' };
            case 'degraded':
              return { label: 'Degraded', cls: 'text-amber-600 dark:text-amber-400' };
            case 'paused':
              return { label: 'Paused', cls: 'text-blue-600 dark:text-blue-400' };
            case 'error':
              return { label: 'Error', cls: 'text-rose-600 dark:text-rose-400' };
            default:
              return { label: 'Unconfigured', cls: 'text-slate-500 dark:text-slate-400' };
          }
        };

        return (
          <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="space-y-1">
                <div className="flex items-center gap-2.5 flex-wrap">
                  <ShieldCheck className="w-4 h-4 text-emerald-500" />
                  <h2 className="text-sm font-semibold">
                    System Health Monitor ({healthReport.counts.total} Subsystems)
                  </h2>
                  <span
                    className={`text-xs font-mono uppercase font-semibold ${
                      healthReport.overall_status === 'error'
                        ? 'text-rose-600 dark:text-rose-400'
                        : healthReport.overall_status === 'degraded'
                          ? 'text-amber-600 dark:text-amber-400'
                          : 'text-emerald-600 dark:text-emerald-400'
                    }`}
                  >
                    {healthReport.overall_status}
                  </span>
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 font-mono tabular-nums">
                  {healthReport.counts.healthy} healthy · {healthReport.counts.paused} paused ·{' '}
                  {healthReport.counts.degraded} degraded · {healthReport.counts.unconfigured} unconfigured ·{' '}
                  {healthReport.counts.error} error · Checked {formatIst(healthReport.checked_at_ist)}
                </p>
              </div>

              <div className="flex items-center gap-2.5 flex-wrap">
                <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300 cursor-pointer whitespace-nowrap">
                  <input
                    type="checkbox"
                    checked={includeLiveProbes}
                    onChange={(e) => setIncludeLiveProbes(e.target.checked)}
                    className="accent-emerald-600"
                  />
                  Include live probes
                </label>
                <button
                  type="button"
                  disabled={healthTesting}
                  onClick={handleRunHealthTests}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-emerald-500/40 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 disabled:opacity-50 whitespace-nowrap shrink-0"
                >
                  {healthTesting ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <CheckCircle2 className="w-3.5 h-3.5" />
                  )}
                  Run Connection Tests
                </button>
                <button
                  type="button"
                  disabled={healthQuery.isFetching}
                  onClick={() => healthQuery.refetch()}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${healthQuery.isFetching ? 'animate-spin' : ''}`} />
                  Refresh
                </button>
              </div>
            </div>

            {healthTestResult && (
              <div className="p-3 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] space-y-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">
                    Connection Diagnostics ({healthTestResult.live_probes ? 'Live + Config' : 'Safe Local + Config'})
                  </span>
                  <span className="text-[11px] font-mono text-slate-500 tabular-nums">
                    {formatIst(healthTestResult.tested_at_ist)}
                  </span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                  {healthTestResult.results.map((item) => (
                    <div
                      key={item.id}
                      className="px-2.5 py-2 rounded border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0C1527]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium truncate">{item.name}</span>
                        <span
                          className={`text-[11px] font-mono font-semibold ${
                            item.ok ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-600 dark:text-rose-400'
                          }`}
                        >
                          {item.ok ? 'PASS' : 'FAIL'}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 truncate">
                        {item.detail}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="flex items-center gap-1.5 flex-wrap">
              {categories.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setHealthCategory(cat)}
                  className={`px-2.5 py-1 text-xs font-medium rounded-md border whitespace-nowrap ${
                    healthCategory === cat
                      ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                      : 'border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800/60'
                  }`}
                >
                  {cat === 'all' ? `All (${healthReport.subsystems.length})` : cat}
                </button>
              ))}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              {visibleSubsystems.map((sub) => {
                const st = statusStyle(sub.status);
                return (
                  <div
                    key={sub.id}
                    className="p-3 rounded-lg border border-slate-200/80 dark:border-slate-800 bg-slate-50/60 dark:bg-[#060D1A] space-y-1 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-slate-900 dark:text-slate-100 truncate">
                        {sub.name}
                      </span>
                      <span className={`font-mono text-[11px] font-semibold shrink-0 ${st.cls}`}>
                        {st.label}
                      </span>
                    </div>
                    <div className="text-[11px] font-mono text-slate-500 dark:text-slate-400 tabular-nums">
                      {sub.category}
                      {sub.last_run ? ` · Last ${formatIst(sub.last_run)}` : ''}
                      {sub.next_run ? ` · Next ${formatIst(sub.next_run)}` : ''}
                    </div>
                    {(sub.last_error || sub.root_cause) && (
                      <p className="text-[11px] text-rose-600 dark:text-rose-400 truncate">
                        {sub.root_cause ? `${sub.root_cause}: ` : ''}
                        {sub.last_error}
                      </p>
                    )}
                    {sub.recovery_action && (
                      <p className="text-[11px] text-slate-600 dark:text-slate-300">
                        {sub.recovery_action}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
        );
      })()}

      {/* Daily Campaign Planner (Today & Tomorrow IST) */}
      {isLive && (
        <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold">Daily Campaign Plan (IST)</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Selects up to {campaignData?.quotas.max_images_per_day ?? workspace.maxImagesPerDay} verified images &{' '}
                {campaignData?.quotas.max_reels_per_day ?? workspace.maxReelsPerDay} music-only Reels without repeating products or auto-approving drafts.
              </p>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <div className="flex items-center gap-1 p-1 rounded-lg bg-slate-100 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800">
                {(['today', 'tomorrow'] as const).map((dayKey) => {
                  const plan = campaignData ? campaignData[dayKey] : null;
                  return (
                    <button
                      key={dayKey}
                      onClick={() => setCampaignDayTab(dayKey)}
                      className={`px-3 py-1 text-xs font-semibold rounded-md capitalize ${
                        campaignDayTab === dayKey
                          ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100'
                          : 'text-slate-500'
                      }`}
                    >
                      {dayKey} ({plan?.counts.total ?? 0})
                    </button>
                  );
                })}
              </div>
              <button
                type="button"
                disabled={campaignBusy !== null}
                onClick={() => handleRunPreparation('today')}
                className="px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
              >
                Prepare Today
              </button>
              <button
                type="button"
                disabled={campaignBusy !== null}
                onClick={() => handleRunPreparation('tomorrow')}
                className="px-3 py-1.5 text-xs font-medium rounded-lg border border-emerald-500/40 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/10 disabled:opacity-50"
              >
                Prepare Tomorrow
              </button>
              {isAdminOrOwner && (
                <button
                  type="button"
                  disabled={campaignBusy !== null}
                  onClick={handleSendDailyReport}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-blue-500/40 text-blue-600 dark:text-blue-400 hover:bg-blue-500/10 disabled:opacity-50"
                >
                  <Send className="w-3 h-3" />
                  Send 22:00 IST Report
                </button>
              )}
            </div>
          </div>

          {activePlan && (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
                <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                  <p className="text-slate-500">IST Date</p>
                  <p className="font-mono font-semibold mt-0.5">{activePlan.date_ist}</p>
                </div>
                <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                  <p className="text-slate-500">Images / Reels</p>
                  <p className="font-mono font-semibold mt-0.5">
                    {activePlan.counts.images} img · {activePlan.counts.reels} reel
                  </p>
                </div>
                <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                  <p className="text-slate-500">Rendered Media</p>
                  <p className="font-mono font-semibold mt-0.5 text-blue-600 dark:text-blue-400">
                    {activePlan.counts.rendered} / {activePlan.counts.total}
                  </p>
                </div>
                <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                  <p className="text-slate-500">Review Queue</p>
                  <p className="font-mono font-semibold mt-0.5 text-amber-600 dark:text-amber-400">
                    {activePlan.counts.awaiting_review}
                    {activePlan.counts.auto_validated ? (
                      <span className="ml-1.5 text-[10px] text-cyan-600 dark:text-cyan-400">
                        · {activePlan.counts.auto_validated} auto-validated
                      </span>
                    ) : null}
                  </p>
                </div>
                <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                  <p className="text-slate-500">Approved / Live</p>
                  <p className="font-mono font-semibold mt-0.5 text-emerald-600 dark:text-emerald-400">
                    {activePlan.counts.approved} / {activePlan.counts.published_live} live
                  </p>
                </div>
                <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200/80 dark:border-slate-800">
                  <p className="text-slate-500">Skipped</p>
                  <p className="font-mono font-semibold mt-0.5 text-slate-600 dark:text-slate-300">
                    {activePlan.counts.skipped}
                  </p>
                </div>
              </div>

              {activePlan.posts.length === 0 ? (
                <div className="p-5 rounded-xl border border-dashed border-slate-300 dark:border-slate-700 text-xs text-slate-500 dark:text-slate-400 flex flex-wrap items-center justify-between gap-3">
                  <span>
                    No campaign posts prepared yet for {activePlan.date_ist} IST. Click{' '}
                    <b>Run Daily Preparation</b> to select eligible products, generate EN/TA Gemini captions, and queue image &amp; music-only Reel renders.
                  </span>
                </div>
              ) : (
                <div className="overflow-x-auto border border-slate-200/80 dark:border-slate-800 rounded-xl">
                  <table className="w-full text-xs">
                    <thead className="text-slate-500 dark:text-slate-400 border-b border-slate-200 dark:border-slate-800">
                      <tr>
                        <th className="text-left font-medium px-4 py-2.5">IST Slot</th>
                        <th className="text-left font-medium px-3 py-2.5">Product</th>
                        <th className="text-left font-medium px-3 py-2.5">Creative</th>
                        <th className="text-left font-medium px-3 py-2.5">Render</th>
                        <th className="text-left font-medium px-3 py-2.5">Approval</th>
                        <th className="text-left font-medium px-4 py-2.5">Execution / Permalink</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                      {activePlan.posts.map((item: CampaignPostItem) => (
                        <tr key={item.id} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/25">
                          <td className="px-4 py-2.5 font-mono tabular-nums whitespace-nowrap">
                            <span className="font-semibold text-emerald-600 dark:text-emerald-400">
                              {item.time_ist} IST
                            </span>
                            <div className="text-[10px] text-slate-400 uppercase">
                              {item.content_kind} · {item.draft_language}
                            </div>
                          </td>
                          <td className="px-3 py-2.5 max-w-[240px]">
                            <p className="font-medium truncate text-slate-900 dark:text-slate-100">
                              {item.product_title}
                            </p>
                            <p className="text-[10px] text-slate-500 truncate">
                              {item.merchant}
                              {item.public_price_display ? ` · ${item.public_price_display}` : ''}
                            </p>
                          </td>
                          <td className="px-3 py-2.5 text-[11px] text-slate-600 dark:text-slate-300">
                            {item.content_kind === 'reel' ? (
                              <div>
                                <span className="font-medium text-violet-600 dark:text-violet-400">
                                  Music-only Reel
                                </span>
                                <div className="text-[10px] text-slate-400 truncate max-w-[180px]">
                                  {item.animation_style || 'showcase'} · {item.music_track_title || 'original track'}
                                </div>
                              </div>
                            ) : (
                              <div>
                                <span className="font-medium text-blue-600 dark:text-blue-400">
                                  Image Template
                                </span>
                                <div className="text-[10px] text-slate-400">
                                  {item.template_preset || 'varied preset'}
                                </div>
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2.5 whitespace-nowrap">
                            {item.media_asset?.storage_url ? (
                              <a
                                href={item.media_asset.storage_url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400 font-medium hover:underline"
                              >
                                Ready
                                <ExternalLink className="w-3 h-3" />
                              </a>
                            ) : (
                              <span className="font-mono text-[11px] text-slate-500 capitalize">
                                {item.render_status} ({item.render_progress_pct}%)
                              </span>
                            )}
                          </td>
                          <td className="px-3 py-2.5 whitespace-nowrap">
                            <span
                              className={`font-semibold ${
                                item.draft_status === 'approved'
                                  ? 'text-emerald-600 dark:text-emerald-400 capitalize'
                                  : item.auto_validated
                                    ? 'text-cyan-600 dark:text-cyan-400'
                                    : item.draft_status === 'rejected'
                                      ? 'text-rose-600 dark:text-rose-400 capitalize'
                                      : 'text-amber-600 dark:text-amber-400 capitalize'
                              }`}
                            >
                              {item.auto_validated ? 'Auto-Validated' : item.draft_status.replace(/_/g, ' ')}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 whitespace-nowrap">
                            {item.published_url ? (
                              <a
                                href={item.published_url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 font-semibold text-emerald-600 dark:text-emerald-400 hover:underline"
                              >
                                View Instagram Post
                                <ExternalLink className="w-3 h-3" />
                              </a>
                            ) : (
                              <div className="text-[11px]">
                                <span className="font-medium capitalize">{item.status}</span>
                                <span className="ml-1.5 font-mono text-[10px] text-slate-400">
                                  {item.is_dry_run
                                    ? 'DRY_RUN'
                                    : item.live_publish_confirmed
                                      ? 'Live confirmed'
                                      : 'Confirm needed'}
                                </span>
                              </div>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* 9-stage pipeline visualizer */}
      <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <div className="flex items-center gap-2">
            <Cpu className="w-4 h-4 text-emerald-500" />
            <h2 className="text-sm font-semibold">9-stage automation pipeline</h2>
          </div>
          <span className="text-xs font-mono text-slate-500 dark:text-slate-400 tabular-nums">
            {queuedCount} queued · {completedRenders} rendered · {failedCount} failed
          </span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 lg:grid-cols-9 gap-2">
          {pipelineStages.map((stage, idx) => (
            <button
              key={stage.name}
              onClick={() => onNavigate?.(stage.route)}
              className="relative flex flex-col justify-between p-3 rounded-lg border border-slate-200/80 dark:border-slate-800 hover:border-emerald-500/40 bg-slate-50/70 dark:bg-[#091224] text-left transition-colors"
            >
              <div className="flex items-center justify-between gap-1 text-[10px] font-mono text-slate-400">
                <span>0{idx + 1}</span>
                {idx < pipelineStages.length - 1 && (
                  <ArrowRight className="w-3 h-3 hidden lg:block opacity-50" />
                )}
              </div>
              <p className="text-xs font-semibold text-slate-900 dark:text-slate-100 mt-1.5">
                {stage.name}
              </p>
              <p
                className={`text-[10px] font-mono mt-0.5 truncate ${
                  stage.state === 'attention'
                    ? 'text-rose-500'
                    : stage.state === 'gated'
                      ? 'text-amber-600 dark:text-amber-400'
                      : 'text-emerald-600 dark:text-emerald-400'
                }`}
              >
                {stage.metric}
              </p>
            </button>
          ))}
        </div>
      </section>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-6 space-y-5">
          <h2 className="text-base font-semibold">Daily limits & preparation</h2>
          <div className="grid grid-cols-3 gap-4">
            <div>
              <label className="block text-xs text-slate-500 mb-1">Max images / day</label>
              <input
                type="number"
                min={0}
                max={20}
                value={workspace.maxImagesPerDay}
                onChange={(e) => onUpdateWorkspace({ maxImagesPerDay: Number(e.target.value) })}
                className="w-full px-3 py-2 text-sm font-mono tabular-nums rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Max Reels / day</label>
              <input
                type="number"
                min={0}
                max={10}
                value={workspace.maxReelsPerDay}
                onChange={(e) => onUpdateWorkspace({ maxReelsPerDay: Number(e.target.value) })}
                className="w-full px-3 py-2 text-sm font-mono tabular-nums rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Prep lead (min)</label>
              <input
                type="number"
                min={10}
                max={120}
                value={workspace.prepLeadMinutes}
                onChange={(e) => onUpdateWorkspace({ prepLeadMinutes: Number(e.target.value) })}
                className="w-full px-3 py-2 text-sm font-mono tabular-nums rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
          </div>

          <label className="flex items-center justify-between gap-4 pt-3 border-t border-slate-200 dark:border-slate-800/80 text-sm cursor-pointer">
            <span>Block image/Reel render if media rights are unverified</span>
            <input
              type="checkbox"
              checked={workspace.blockRenderWithoutRights}
              onChange={(e) => onUpdateWorkspace({ blockRenderWithoutRights: e.target.checked })}
              className="w-4 h-4 accent-emerald-600"
            />
          </label>
        </div>

        <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <div className="flex items-center gap-2">
            <Shield className="w-4 h-4 text-emerald-500" />
            <h2 className="text-base font-semibold">Publishing safeguard gates</h2>
          </div>
          <div className="divide-y divide-slate-100 dark:divide-slate-800/60 text-sm">
            {[
              [
                'SERVER DRY_RUN',
                safeguards ? String(safeguards.server.dry_run) : String(workspace.dryRun),
                safeguards ? !safeguards.server.dry_run : !workspace.dryRun,
              ],
              [
                'SERVER ALLOW_LIVE_PUBLISHING',
                safeguards ? String(safeguards.server.allow_live_publishing) : String(workspace.allowLivePublishing),
                safeguards ? safeguards.server.allow_live_publishing : workspace.allowLivePublishing,
              ],
              [
                'SERVER ENABLE_SCHEDULED_LIVE_PUBLISHING',
                safeguards ? String(safeguards.server.enable_scheduled_live_publishing) : String(workspace.scheduledLivePublishing),
                safeguards ? safeguards.server.enable_scheduled_live_publishing : workspace.scheduledLivePublishing,
              ],
              [
                'SERVER AUTOMATION_ENABLED',
                safeguards ? String(safeguards.server.automation_enabled) : String(Boolean(workspace.serverAutomationEnabled)),
                safeguards ? safeguards.server.automation_enabled : Boolean(workspace.serverAutomationEnabled),
              ],
              [
                'WORKSPACE preview_mode',
                safeguards ? String(safeguards.workspace.preview_mode) : String(Boolean(workspace.previewMode ?? true)),
                safeguards ? !safeguards.workspace.preview_mode : !workspace.previewMode,
              ],
              [
                'WORKSPACE automation_enabled',
                safeguards ? String(safeguards.workspace.automation_enabled) : String(workspace.automationEnabled),
                safeguards ? safeguards.workspace.automation_enabled : workspace.automationEnabled,
              ],
              [
                'WORKSPACE global_pause',
                safeguards ? String(safeguards.workspace.global_pause) : String(workspace.globalPause),
                safeguards ? !safeguards.workspace.global_pause : !workspace.globalPause,
              ],
            ].map(([env, val, isOpen]) => (
              <div key={String(env)} className="py-2.5 flex items-center justify-between">
                <code className="text-xs font-mono text-slate-600 dark:text-slate-300">{env}</code>
                <span
                  className={`text-xs font-mono font-semibold ${
                    isOpen ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'
                  }`}
                >
                  {val}
                </span>
              </div>
            ))}
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {safeguards
              ? safeguards.live_publishing_allowed
                ? 'All server and workspace gates allow explicit live scheduling (DRY_RUN remains default).'
                : `Effective mode: DRY_RUN only. ${safeguards.blockers.join(' ')}`
              : 'Production live gates are enforced on the Django backend and cannot be bypassed from the browser.'}
          </p>
        </div>
      </div>

      {/* Real Publishing History & Last 22:00 IST Telegram Report */}
      {isLive && campaignData && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <h3 className="text-sm font-semibold">Recent Live Publishing History</h3>
            {campaignData.publishing_history.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">
                No live Instagram posts published yet. Synthetic DRY_RUN post IDs are never recorded.
              </p>
            ) : (
              <div className="divide-y divide-slate-100 dark:divide-slate-800/60 text-xs">
                {campaignData.publishing_history.slice(0, 8).map((pub) => (
                  <div key={pub.id} className="py-2.5 flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="font-medium truncate">{pub.product_title}</p>
                      <p className="text-[10px] font-mono text-slate-400">
                        {formatIst(pub.published_at)} · {pub.content_kind.toUpperCase()} · {pub.platform_post_id}
                      </p>
                    </div>
                    {pub.published_url && (
                      <a
                        href={pub.published_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400 font-medium shrink-0 hover:underline"
                      >
                        Permalink
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold">Latest 22:00 IST Telegram Report</h3>
              <span className="text-[11px] font-mono text-slate-400">
                {campaignData.telegram.ready ? 'Telegram Ready' : 'Telegram Not Configured'}
              </span>
            </div>
            {campaignData.last_daily_report ? (
              <div className="space-y-2 text-xs">
                <p className="text-slate-500 dark:text-slate-400">
                  Date: <span className="font-mono font-semibold">{campaignData.last_daily_report.period_end}</span>
                  {campaignData.last_daily_report.sent_at
                    ? ` · Delivered ${formatIst(campaignData.last_daily_report.sent_at)}`
                    : ' · Compiled locally'}
                </p>
                <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                  <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A]">
                    Live Posts: {String(campaignData.last_daily_report.summary.live_published_count ?? 0)}
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A]">
                    DRY_RUN Sims: {String(campaignData.last_daily_report.summary.dry_run_simulated_count ?? 0)}
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A]">
                    Outbound Clicks: {String(campaignData.last_daily_report.summary.outbound_clicks_local ?? 0)}
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A]">
                    Confirmed INR: ₹{String(campaignData.last_daily_report.summary.confirmed_commissions_inr ?? '0.00')}
                  </div>
                </div>
              </div>
            ) : (
              <p className="text-xs text-slate-500 dark:text-slate-400">
                No 22:00 IST report has been generated yet. Automated Cloudflare ticks send this daily at 22:00 IST.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export type QueueTab = 'review' | 'scheduled' | 'jobs';

interface QueueProps {
  jobs: AutomationJob[];
  drafts?: ContentDraft[];
  liveWorkspaceId?: string | null;
  apiBaseUrl?: string;
  dryRun?: boolean;
  maxImagesPerDay?: number;
  maxReelsPerDay?: number;
  initialTab?: QueueTab;
  onNotify?: (msg: string) => void;
  onRetryJob: (id: string) => void;
  onCancelJob: (id: string) => void;
  onReconcileJob: (id: string) => void;
}

export function PublishingQueueView({
  jobs,
  drafts = [],
  liveWorkspaceId,
  apiBaseUrl,
  dryRun = true,
  maxImagesPerDay = 6,
  maxReelsPerDay = 2,
  initialTab = 'review',
  onNotify,
  onRetryJob,
  onCancelJob,
  onReconcileJob,
}: QueueProps) {
  const queryClient = useQueryClient();
  const isLive = Boolean(liveWorkspaceId && apiBaseUrl);

  const [activeTab, setActiveTab] = useState<QueueTab>(initialTab);
  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  // Content Review tab state
  const [reviewFilter, setReviewFilter] = useState<
    'awaiting_review' | 'auto_validated' | 'draft' | 'approved' | 'rejected' | 'all'
  >('awaiting_review');
  const [reviewBusyId, setReviewBusyId] = useState<string | null>(null);
  const [noteAction, setNoteAction] = useState<{ draftId: string; mode: 'reject' | 'changes' } | null>(null);
  const [noteText, setNoteText] = useState('');
  const [scheduleDraftTarget, setScheduleDraftTarget] = useState<ContentDraft | null>(null);
  const [dryRunBusyId, setDryRunBusyId] = useState<string | null>(null);
  const [cancelBusyId, setCancelBusyId] = useState<string | null>(null);
  const [selectedDraftIds, setSelectedDraftIds] = useState<string[]>([]);
  const [bulkPreviewOpen, setBulkPreviewOpen] = useState(false);
  const [bulkActionMode, setBulkActionMode] = useState<'approve' | 'reject' | 'request_changes' | null>(null);
  const [bulkNote, setBulkNote] = useState('');
  const [bulkConfirmLive, setBulkConfirmLive] = useState(false);
  const [bulkBusy, setBulkBusy] = useState(false);

  // Automation Jobs tab state
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [typeFilter, setTypeFilter] = useState<string>('all');
  const [dateFilter, setDateFilter] = useState('');
  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [showTechDetails, setShowTechDetails] = useState(false);
  const [reconcileNote, setReconcileNote] = useState('');
  const [actionFeedback, setActionFeedback] = useState<{ tone: 'ok' | 'err'; text: string } | null>(
    null
  );

  // Real authenticated queries when connected to Django
  const liveWorkspaceQuery = useQuery({
    queryKey: ['workspace-detail', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceDetail(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveJobsQuery = useQuery({
    queryKey: ['workspace-render-jobs', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchAutomationJobs(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
    refetchInterval: (query) => {
      const rows = (query.state.data ?? []) as AutomationJobRecord[];
      const hasActive = rows.some((j) => j.status === 'queued' || j.status === 'running');
      return hasActive ? 5000 : false;
    },
  });

  const liveDraftsQuery = useQuery({
    queryKey: ['workspace-drafts', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceDrafts(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveScheduledQuery = useQuery({
    queryKey: ['workspace-scheduled-posts', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchScheduledPosts(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveAssetsQuery = useQuery({
    queryKey: ['workspace-media-assets', apiBaseUrl, liveWorkspaceId],
    queryFn: () => fetchMediaAssets(apiBaseUrl!, liveWorkspaceId!),
    enabled: isLive,
  });

  const safeguards = liveWorkspaceQuery.data?.publishing_safeguards ?? null;
  const effectiveLivePermitted = safeguards ? safeguards.live_publishing_allowed : !dryRun;

  const invalidateAll = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] }),
      queryClient.invalidateQueries({ queryKey: ['workspace-scheduled-posts'] }),
      queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] }),
      queryClient.invalidateQueries({ queryKey: ['dashboard-summary'] }),
      queryClient.invalidateQueries({ queryKey: ['daily-campaign'] }),
    ]);
  };

  const handleManualDryRun = async (post: ScheduledPostRecord) => {
    if (!isLive || !apiBaseUrl) {
      setActionFeedback({
        tone: 'err',
        text: 'Sign in to a Django workspace in Integrations to run a dry-run simulation.',
      });
      return;
    }
    setDryRunBusyId(post.id);
    setActionFeedback(null);
    try {
      const res = await runScheduledPostDryRun(apiBaseUrl, post.id);
      await invalidateAll();
      if (res.ok) {
        const msg = `DRY_RUN simulated safely (${post.content_kind} · ${post.channel}). Meta API was NOT called. Global pause remains ${res.global_pause_unchanged ? 'ON' : 'unchanged'}.`;
        setActionFeedback({ tone: 'ok', text: msg });
        onNotify?.(msg);
      } else {
        const errText =
          (res.errors && res.errors.join(' ')) ||
          res.error ||
          'Dry-run validation failed for this scheduled post.';
        setActionFeedback({ tone: 'err', text: `DRY_RUN blocked: ${errText}` });
        onNotify?.(`DRY_RUN blocked: ${errText}`);
      }
    } catch (err) {
      setActionFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to run manual dry-run simulation.',
      });
    } finally {
      setDryRunBusyId(null);
    }
  };

  const handleCancelScheduledPost = async (post: ScheduledPostRecord) => {
    if (!isLive || !apiBaseUrl) {
      setActionFeedback({
        tone: 'err',
        text: 'Sign in to a Django workspace in Integrations to cancel scheduled posts.',
      });
      return;
    }
    setCancelBusyId(post.id);
    setActionFeedback(null);
    try {
      const res = await cancelScheduledPost(apiBaseUrl, post.id);
      await invalidateAll();
      const msg = `Scheduled ${post.content_kind} cancelled (${res.cancelled_jobs} linked job(s) cancelled). Daily quota freed.`;
      setActionFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setActionFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to cancel scheduled post.',
      });
    } finally {
      setCancelBusyId(null);
    }
  };

  const invalidateJobs = () => {
    queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] });
  };

  // Strict live-vs-preview separation for drafts
  const reviewDrafts: ContentDraft[] = isLive ? (liveDraftsQuery.data ?? []) : drafts;
  const scheduledPosts: ScheduledPostRecord[] = isLive ? (liveScheduledQuery.data ?? []) : [];
  const workspaceAssets: MediaAssetRecord[] = isLive ? (liveAssetsQuery.data ?? []) : [];

  const isAutoValidatedDraft = (d: ContentDraft): boolean =>
    d.status === 'awaiting_review' &&
    Boolean(
      d.reviewMetadata?.is_auto_validated ??
        (d.reviewMetadata?.automated_quality_gate_passed &&
          d.reviewMetadata?.approval_basis === 'autopilot_v6_policy')
    );

  const pendingReviewCount = reviewDrafts.filter(
    (d) => d.status === 'awaiting_review' && !isAutoValidatedDraft(d)
  ).length;
  const filteredReviewDrafts = useMemo(() => {
    if (reviewFilter === 'all') return reviewDrafts;
    if (reviewFilter === 'auto_validated') return reviewDrafts.filter((d) => isAutoValidatedDraft(d));
    if (reviewFilter === 'awaiting_review') {
      return reviewDrafts.filter((d) => d.status === 'awaiting_review' && !isAutoValidatedDraft(d));
    }
    return reviewDrafts.filter((d) => d.status === reviewFilter);
  }, [reviewDrafts, reviewFilter]);

  const handleReviewAction = async (
    draftId: string,
    action: 'submit' | 'approve' | 'reject' | 'changes',
    note?: string
  ) => {
    if (!isLive || !apiBaseUrl) {
      setActionFeedback({
        tone: 'err',
        text: 'Sign in to a Django workspace in Integrations to persist review decisions.',
      });
      return;
    }
    if ((action === 'reject' || action === 'changes') && !note?.trim()) {
      setActionFeedback({
        tone: 'err',
        text: action === 'reject' ? 'Enter a rejection reason.' : 'Enter the requested changes note.',
      });
      return;
    }
    setReviewBusyId(draftId);
    setActionFeedback(null);
    try {
      let msg = '';
      if (action === 'submit') {
        await submitDraftForReview(apiBaseUrl, draftId);
        msg = 'Draft submitted for review.';
      } else if (action === 'approve') {
        await approveWorkspaceDraft(apiBaseUrl, draftId, note?.trim() || undefined);
        msg = 'Draft approved. You can now schedule it in IST.';
      } else if (action === 'reject') {
        await rejectWorkspaceDraft(apiBaseUrl, draftId, note!.trim());
        msg = 'Draft rejected and review note saved.';
      } else {
        await requestDraftChanges(apiBaseUrl, draftId, note!.trim());
        msg = 'Changes requested — draft moved back to Draft status.';
      }
      setNoteAction(null);
      setNoteText('');
      await invalidateAll();
      setActionFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setActionFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Unable to update draft review status.',
      });
    } finally {
      setReviewBusyId(null);
    }
  };

  const toggleSelectDraft = (id: string) => {
    setSelectedDraftIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const selectedDrafts = useMemo(
    () => reviewDrafts.filter((d) => selectedDraftIds.includes(d.id)),
    [reviewDrafts, selectedDraftIds]
  );

  const handleBulkReviewSubmit = async (
    actionName: 'approve' | 'reject' | 'request_changes',
    noteValue = bulkNote,
    confirmLive = bulkConfirmLive
  ) => {
    if (!isLive || !apiBaseUrl || !liveWorkspaceId || selectedDraftIds.length === 0) return;
    if ((actionName === 'reject' || actionName === 'request_changes') && !noteValue.trim()) {
      setActionFeedback({
        tone: 'err',
        text: 'Provide review feedback notes before bulk rejecting or requesting changes.',
      });
      return;
    }
    setBulkBusy(true);
    setActionFeedback(null);
    try {
      const res = await bulkReviewDrafts(apiBaseUrl, {
        workspace: liveWorkspaceId,
        draft_ids: selectedDraftIds,
        action: actionName,
        note: noteValue.trim() || undefined,
        confirm_live_publish: actionName === 'approve' ? Boolean(confirmLive && effectiveLivePermitted) : false,
      });
      await invalidateAll();
      setSelectedDraftIds([]);
      setBulkActionMode(null);
      setBulkPreviewOpen(false);
      setBulkNote('');
      setBulkConfirmLive(false);
      const errSuffix = res.errors.length ? ` (${res.errors.length} skipped)` : '';
      const modeSuffix =
        actionName === 'approve'
          ? confirmLive && effectiveLivePermitted
            ? ' Live publishing confirmed for campaign slots.'
            : ' Safe DRY_RUN default retained for campaign slots.'
          : '';
      const msg = `Bulk ${actionName.replace('_', ' ')} updated ${res.updated_count} draft(s)${errSuffix}.${modeSuffix}`;
      setActionFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setActionFeedback({
        tone: 'err',
        text: err instanceof Error ? err.message : 'Bulk review request failed.',
      });
    } finally {
      setBulkBusy(false);
    }
  };

  const retryMutation = useMutation({
    mutationFn: (id: string) => retryAutomationJob(apiBaseUrl!, id),
    onSuccess: () => {
      invalidateJobs();
      setActionFeedback({ tone: 'ok', text: 'Job re-queued on Django worker queue.' });
    },
    onError: (err: Error) => {
      setActionFeedback({ tone: 'err', text: err.message });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (id: string) => cancelAutomationJob(apiBaseUrl!, id),
    onSuccess: () => {
      invalidateAll();
      setActionFeedback({ tone: 'ok', text: 'Job cancelled and linked scheduled post synced.' });
    },
    onError: (err: Error) => {
      setActionFeedback({ tone: 'err', text: err.message });
    },
  });

  const reconcileMutation = useMutation({
    mutationFn: ({ id, note }: { id: string; note: string }) =>
      reconcileAutomationJob(apiBaseUrl!, id, note),
    onSuccess: () => {
      invalidateAll();
      setReconcileNote('');
      setActionFeedback({
        tone: 'ok',
        text: 'Job marked reconciled. No duplicate publish retry triggered.',
      });
    },
    onError: (err: Error) => {
      setActionFeedback({ tone: 'err', text: err.message });
    },
  });

  // Strict live-vs-preview separation: never fall back to preview fixtures when live!
  const normalizedJobs = useMemo<NormalizedQueueJob[]>(() => {
    if (isLive) {
      return (liveJobsQuery.data ?? []).map(normalizeLiveJob);
    }
    return jobs.map(normalizePreviewJob);
  }, [isLive, liveJobsQuery.data, jobs]);

  const counts = useMemo(() => {
    const queued = normalizedJobs.filter((j) => j.status === 'queued' || j.status === 'pending').length;
    const running = normalizedJobs.filter((j) => j.status === 'running').length;
    const completed = normalizedJobs.filter((j) => j.status === 'completed').length;
    const failed = normalizedJobs.filter(
      (j) => j.status === 'failed' || j.status === 'dead_letter'
    ).length;
    const reconcile = normalizedJobs.filter((j) => j.requiresReconciliation).length;
    return {
      total: normalizedJobs.length,
      queued,
      running,
      completed,
      failed,
      reconcile,
    };
  }, [normalizedJobs]);

  const jobTypes = useMemo(
    () => Array.from(new Set(normalizedJobs.map((j) => j.jobType))),
    [normalizedJobs]
  );

  const filteredJobs = useMemo(() => {
    const q = search.trim().toLowerCase();
    return normalizedJobs.filter((j) => {
      if (statusFilter !== 'all') {
        if (statusFilter === 'reconcile') {
          if (!j.requiresReconciliation) return false;
        } else if (statusFilter === 'failed') {
          if (j.status !== 'failed' && j.status !== 'dead_letter') return false;
        } else if (j.status !== statusFilter) {
          return false;
        }
      }
      if (typeFilter !== 'all' && j.jobType !== typeFilter) return false;
      if (dateFilter && !j.scheduledFor.startsWith(dateFilter) && !j.createdAt.startsWith(dateFilter)) {
        return false;
      }
      if (q) {
        const hay = `${j.jobType} ${j.status} ${j.errorClass} ${j.failureReason} ${j.idempotencyKey}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [normalizedJobs, statusFilter, typeFilter, dateFilter, search]);

  const selectedJob = normalizedJobs.find((j) => j.id === selectedJobId) ?? null;

  const isBusy =
    retryMutation.isPending || cancelMutation.isPending || reconcileMutation.isPending;

  const statusTextColor = (job: NormalizedQueueJob) => {
    if (job.requiresReconciliation || job.status === 'needs_review') return 'text-amber-600 dark:text-amber-400';
    switch (job.status) {
      case 'completed':
        return 'text-emerald-600 dark:text-emerald-400';
      case 'running':
        return 'text-blue-600 dark:text-blue-400';
      case 'queued':
      case 'pending':
      case 'waiting_for_provider':
      case 'waiting_for_quota':
        return 'text-violet-600 dark:text-violet-400';
      case 'failed':
      case 'dead_letter':
        return 'text-rose-600 dark:text-rose-400';
      default:
        return 'text-slate-500 dark:text-slate-400';
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Review & Publishing Queue"
        subtitle={
          isLive
            ? 'Review workspace drafts, approve or request changes, schedule approved content in IST, and monitor Django automation jobs.'
            : 'Preview workflow shown. Sign in to Django in Integrations to manage real drafts, scheduled posts, and Neon jobs.'
        }
        action={
          <div className="flex items-center gap-2">
            <span
              className={`text-xs font-mono whitespace-nowrap ${
                effectiveLivePermitted
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : 'text-amber-600 dark:text-amber-400'
              }`}
            >
              {effectiveLivePermitted ? 'LIVE PERMITTED' : 'DRY_RUN ACTIVE'}
            </span>
            {isLive && (
              <button
                onClick={() => invalidateAll()}
                disabled={liveJobsQuery.isFetching || liveDraftsQuery.isFetching || liveScheduledQuery.isFetching}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-60 whitespace-nowrap"
              >
                <RefreshCw
                  className={`w-3.5 h-3.5 ${
                    liveJobsQuery.isFetching || liveDraftsQuery.isFetching || liveScheduledQuery.isFetching
                      ? 'animate-spin'
                      : ''
                  }`}
                />
                Refresh Queue
              </button>
            )}
          </div>
        }
      />

      {/* Section tabs */}
      <div className="flex items-center gap-1 p-1 rounded-xl bg-slate-200/70 dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 w-fit flex-wrap">
        {(
          [
            { id: 'review', label: 'Content Review', count: pendingReviewCount, icon: ClipboardCheck },
            { id: 'scheduled', label: 'Scheduled Posts', count: scheduledPosts.length, icon: CalendarClock },
            { id: 'jobs', label: 'Automation Jobs', count: normalizedJobs.length, icon: ListChecks },
          ] as const
        ).map((tab) => {
          const Icon = tab.icon;
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={`inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg transition-colors ${
                active
                  ? 'bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 shadow-sm'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              <span>{tab.label}</span>
              <span
                className={`font-mono text-[10px] px-1.5 py-0.5 rounded-md tabular-nums ${
                  active
                    ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                    : 'bg-slate-300/60 dark:bg-slate-700/70 text-slate-600 dark:text-slate-300'
                }`}
              >
                {tab.count}
              </span>
            </button>
          );
        })}
      </div>

      {actionFeedback && (
        <div
          className={`flex items-center justify-between gap-3 px-4 py-3 rounded-xl border text-xs ${
            actionFeedback.tone === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{actionFeedback.text}</span>
          <button onClick={() => setActionFeedback(null)} className="underline shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {/* TAB 1: CONTENT REVIEW */}
      {activeTab === 'review' && (
        <div className="space-y-4">
          {isLive && liveDraftsQuery.isError && (
            <ErrorBanner
              message={
                liveDraftsQuery.error instanceof Error
                  ? liveDraftsQuery.error.message
                  : 'Unable to load content drafts from Django.'
              }
              onRetry={() => liveDraftsQuery.refetch()}
            />
          )}

          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="flex items-center gap-1.5 flex-wrap">
              {(
                [
                  ['awaiting_review', 'Awaiting Review'],
                  ['auto_validated', 'Auto-Validated'],
                  ['draft', 'Drafts'],
                  ['approved', 'Approved'],
                  ['rejected', 'Rejected'],
                  ['all', 'All'],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  onClick={() => setReviewFilter(key)}
                  className={`px-3 py-1.5 text-xs font-medium rounded-lg border ${
                    reviewFilter === key
                      ? 'border-emerald-500/50 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                      : 'border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800/60'
                  }`}
                >
                  {label}
                  <span className="ml-1.5 font-mono text-[10px] opacity-80 tabular-nums">
                    {key === 'all'
                      ? reviewDrafts.length
                      : key === 'auto_validated'
                        ? reviewDrafts.filter((d) => isAutoValidatedDraft(d)).length
                        : key === 'awaiting_review'
                          ? reviewDrafts.filter((d) => d.status === 'awaiting_review' && !isAutoValidatedDraft(d)).length
                          : reviewDrafts.filter((d) => d.status === key).length}
                  </span>
                </button>
              ))}
            </div>
            <div className="flex items-center gap-2">
              {isLive && filteredReviewDrafts.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    const visibleIds = filteredReviewDrafts.map((d) => d.id);
                    const allSelected = visibleIds.every((id) => selectedDraftIds.includes(id));
                    setSelectedDraftIds(allSelected ? [] : visibleIds);
                  }}
                  className="px-2.5 py-1 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  {filteredReviewDrafts.every((d) => selectedDraftIds.includes(d.id))
                    ? 'Deselect Visible'
                    : 'Select All Visible'}
                </button>
              )}
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Owner/Admin role required to approve, request changes, or reject drafts.
              </p>
            </div>
          </div>

          {isLive && selectedDrafts.length > 0 && (
            <div className="p-3.5 rounded-xl border border-emerald-500/35 bg-emerald-500/8 flex flex-wrap items-center justify-between gap-3 text-xs">
              <span className="font-semibold text-emerald-800 dark:text-emerald-200">
                {selectedDrafts.length} draft{selectedDrafts.length === 1 ? '' : 's'} selected
              </span>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setBulkPreviewOpen(true)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 font-medium rounded-lg bg-white dark:bg-slate-800 border border-slate-300 dark:border-slate-700"
                >
                  <Eye className="w-3.5 h-3.5" />
                  Bulk Preview
                </button>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => {
                    setBulkConfirmLive(false);
                    setBulkNote('');
                    setBulkActionMode('approve');
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                >
                  <Check className="w-3.5 h-3.5" />
                  Bulk Approve
                </button>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => {
                    setBulkNote('');
                    setBulkActionMode('request_changes');
                  }}
                  className="px-3 py-1.5 font-medium rounded-lg border border-amber-500/40 text-amber-700 dark:text-amber-300 hover:bg-amber-500/10 disabled:opacity-50"
                >
                  Bulk Request Changes
                </button>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => {
                    setBulkNote('');
                    setBulkActionMode('reject');
                  }}
                  className="px-3 py-1.5 font-medium rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50"
                >
                  Bulk Reject
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedDraftIds([])}
                  className="px-2 py-1 text-slate-500 hover:text-slate-900 dark:hover:text-slate-100 underline"
                >
                  Clear
                </button>
              </div>
            </div>
          )}

          {isLive && bulkActionMode && selectedDrafts.length > 0 && (
            <div className="p-4 rounded-xl border border-blue-500/35 bg-blue-500/5 space-y-3 text-xs">
              <div className="flex items-center justify-between">
                <p className="font-semibold text-slate-900 dark:text-slate-100 capitalize">
                  Confirm Bulk {bulkActionMode.replace('_', ' ')} ({selectedDrafts.length} draft
                  {selectedDrafts.length === 1 ? '' : 's'})
                </p>
                <button
                  type="button"
                  onClick={() => setBulkActionMode(null)}
                  className="text-slate-400 hover:text-slate-200"
                >
                  Cancel
                </button>
              </div>
              <textarea
                rows={2}
                value={bulkNote}
                onChange={(e) => setBulkNote(e.target.value)}
                placeholder={
                  bulkActionMode === 'approve'
                    ? 'Optional approval note...'
                    : 'Required feedback explaining why changes or rejection are needed...'
                }
                className="w-full px-3 py-2 rounded-lg bg-white dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
              {bulkActionMode === 'approve' && effectiveLivePermitted && (
                <label className="flex items-start gap-2.5 p-3 rounded-lg border border-amber-500/35 bg-amber-500/10 text-amber-800 dark:text-amber-200 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={bulkConfirmLive}
                    onChange={(e) => setBulkConfirmLive(e.target.checked)}
                    className="mt-0.5 accent-emerald-600"
                  />
                  <span>
                    Confirm <b>explicit live publishing</b> for any daily campaign posts linked to these drafts. Leave unchecked to keep the safe <b>DRY_RUN</b> default.
                  </span>
                </label>
              )}
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  disabled={
                    bulkBusy ||
                    ((bulkActionMode === 'reject' || bulkActionMode === 'request_changes') && !bulkNote.trim())
                  }
                  onClick={() => handleBulkReviewSubmit(bulkActionMode)}
                  className={`px-4 py-1.5 font-semibold rounded-lg text-white disabled:opacity-50 ${
                    bulkActionMode === 'reject'
                      ? 'bg-rose-600 hover:bg-rose-500'
                      : bulkActionMode === 'request_changes'
                        ? 'bg-amber-600 hover:bg-amber-500'
                        : 'bg-emerald-600 hover:bg-emerald-500'
                  }`}
                >
                  {bulkBusy ? 'Processing...' : `Apply to ${selectedDrafts.length} Draft(s)`}
                </button>
              </div>
            </div>
          )}

          {isLive && liveDraftsQuery.isLoading ? (
            <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-xl p-6 text-xs text-slate-500">
              Loading workspace drafts...
            </div>
          ) : filteredReviewDrafts.length === 0 ? (
            <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-xl p-6">
              <EmptyState
                icon={<FileText className="w-5 h-5" />}
                title={
                  reviewFilter === 'awaiting_review'
                    ? 'No drafts awaiting review'
                    : 'No drafts in this status'
                }
                description="Save a draft for review from AI Content Studio or click Send to Review Queue from Image & Reel Studio."
              />
            </div>
          ) : (
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
              {filteredReviewDrafts.map((draft) => {
                const asset = draft.mediaAssetDetail;
                const isBusy = reviewBusyId === draft.id;
                const showNoteBox = noteAction?.draftId === draft.id;
                const isChecked = selectedDraftIds.includes(draft.id);
                return (
                  <div
                    key={draft.id}
                    className={`bg-white dark:bg-[#0C1527] border rounded-xl p-5 flex flex-col gap-4 transition-colors ${
                      isChecked
                        ? 'border-emerald-500/60 ring-1 ring-emerald-500/20'
                        : 'border-slate-200/90 dark:border-slate-800/80'
                    }`}
                  >
                    <div className="flex items-start gap-4">
                      {isLive && (
                        <input
                          type="checkbox"
                          checked={isChecked}
                          onChange={() => toggleSelectDraft(draft.id)}
                          aria-label={`Select draft for ${draft.productTitle}`}
                          className="mt-1 w-4 h-4 accent-emerald-600 shrink-0 cursor-pointer"
                        />
                      )}
                      {asset?.storage_url ? (
                        asset.asset_type === 'video' ? (
                          <video
                            src={asset.storage_url}
                            controls
                            className="w-24 h-36 rounded-lg object-cover bg-black border border-slate-200 dark:border-slate-800 shrink-0"
                          />
                        ) : (
                          <SafeImage
                            src={asset.storage_url}
                            alt={draft.productTitle}
                            className="w-24 h-24 rounded-lg object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                          />
                        )
                      ) : (
                        <div className="w-24 h-24 rounded-lg bg-slate-100 dark:bg-slate-800/70 border border-dashed border-slate-300 dark:border-slate-700 flex flex-col items-center justify-center text-[10px] text-slate-400 shrink-0 gap-1">
                          <ImageIcon className="w-5 h-5" />
                          <span>No media</span>
                        </div>
                      )}

                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="text-sm font-semibold text-slate-900 dark:text-slate-100 truncate">
                              {draft.productTitle}
                            </p>
                            <p className="text-[11px] text-slate-500 dark:text-slate-400 font-mono">
                              {draft.language.toUpperCase()} · {formatIst(draft.updatedAt || draft.createdAt)}
                              {asset ? ` · ${asset.asset_type.toUpperCase()} ${asset.width || '?'}×${asset.height || '?'}` : ''}
                              {draft.reviewMetadata?.campaign_date_ist
                                ? ` · Campaign ${draft.reviewMetadata.campaign_date_ist} ${draft.reviewMetadata.campaign_time_ist || ''} IST`
                                : ''}
                            </p>
                          </div>
                          <span
                            className={`text-[11px] font-semibold shrink-0 ${
                              draft.status === 'approved'
                                ? 'text-emerald-600 dark:text-emerald-400 capitalize'
                                : isAutoValidatedDraft(draft)
                                  ? 'text-cyan-600 dark:text-cyan-400'
                                  : draft.status === 'awaiting_review'
                                    ? 'text-amber-600 dark:text-amber-400 capitalize'
                                    : draft.status === 'rejected'
                                      ? 'text-rose-600 dark:text-rose-400 capitalize'
                                      : 'text-slate-500 dark:text-slate-400 capitalize'
                            }`}
                          >
                            {isAutoValidatedDraft(draft) ? 'Auto-Validated' : draft.status.replace(/_/g, ' ')}
                          </span>
                        </div>

                        <p className="text-xs font-tamil text-slate-700 dark:text-slate-300 whitespace-pre-wrap line-clamp-4">
                          {draft.shortCaption || draft.reelNarration || 'No caption text.'}
                        </p>

                        <div className="flex flex-wrap items-center gap-3 text-[11px] pt-1">
                          {draft.language === 'ta' && (
                            <span
                              className={
                                draft.validationPassed
                                  ? 'text-emerald-600 dark:text-emerald-400 font-medium inline-flex items-center gap-1'
                                  : 'text-rose-600 dark:text-rose-400 font-medium inline-flex items-center gap-1'
                              }
                            >
                              <ShieldCheck className="w-3.5 h-3.5" />
                              {draft.validationPassed ? 'Tamil verified' : 'Tamil issues'}
                            </span>
                          )}
                          <span className="text-slate-500 dark:text-slate-400">
                            {draft.disclosure ? 'Disclosure included' : 'Disclosure missing'}
                          </span>
                          {draft.approvedByEmail ? (
                            <span className="text-emerald-600 dark:text-emerald-400">
                              Approved by {draft.approvedByEmail}
                            </span>
                          ) : isAutoValidatedDraft(draft) ? (
                            <span className="text-cyan-600 dark:text-cyan-400">
                              Validated by Autopilot V6 policy (no human approval)
                            </span>
                          ) : null}
                          {draft.scheduledPostsCount ? (
                            <span className="text-blue-600 dark:text-blue-400 font-mono">
                              {draft.scheduledPostsCount} scheduled
                            </span>
                          ) : null}
                        </div>

                        {draft.reviewMetadata?.review_note && (
                          <div className="mt-2 p-2.5 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 text-[11px] text-slate-600 dark:text-slate-300">
                            <span className="font-semibold">
                              {draft.reviewMetadata.review_state === 'changes_requested'
                                ? 'Changes requested: '
                                : 'Review note: '}
                            </span>
                            {draft.reviewMetadata.review_note}
                          </div>
                        )}
                      </div>
                    </div>

                    {showNoteBox && (
                      <div className="p-3 rounded-xl border border-amber-500/30 bg-amber-500/5 space-y-2 text-xs">
                        <label className="block font-medium text-slate-700 dark:text-slate-300">
                          {noteAction.mode === 'reject'
                            ? 'Rejection reason (required)'
                            : 'Requested changes (required)'}
                        </label>
                        <textarea
                          rows={2}
                          value={noteText}
                          onChange={(e) => setNoteText(e.target.value)}
                          placeholder={
                            noteAction.mode === 'reject'
                              ? 'Explain why this draft cannot be approved...'
                              : 'Describe edits needed before approval...'
                          }
                          className="w-full px-3 py-2 rounded-lg bg-white dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 text-xs"
                        />
                        <div className="flex justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setNoteAction(null);
                              setNoteText('');
                            }}
                            className="px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700"
                          >
                            Cancel
                          </button>
                          <button
                            type="button"
                            disabled={isBusy || !noteText.trim()}
                            onClick={() => handleReviewAction(draft.id, noteAction.mode, noteText)}
                            className={`px-3 py-1.5 font-semibold rounded-lg text-white disabled:opacity-50 ${
                              noteAction.mode === 'reject'
                                ? 'bg-rose-600 hover:bg-rose-500'
                                : 'bg-amber-600 hover:bg-amber-500'
                            }`}
                          >
                            {isBusy
                              ? 'Saving...'
                              : noteAction.mode === 'reject'
                                ? 'Confirm Reject'
                                : 'Send Change Request'}
                          </button>
                        </div>
                      </div>
                    )}

                    <div className="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800/70">
                      {draft.status === 'draft' && (
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => handleReviewAction(draft.id, 'submit')}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-blue-500/40 text-blue-600 dark:text-blue-400 hover:bg-blue-500/10 disabled:opacity-50"
                        >
                          <Send className="w-3.5 h-3.5" />
                          Submit for Review
                        </button>
                      )}
                      {draft.status !== 'approved' && (
                        <>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleReviewAction(draft.id, 'approve')}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                          >
                            <Check className="w-3.5 h-3.5" />
                            Approve
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => {
                              setNoteAction({ draftId: draft.id, mode: 'changes' });
                              setNoteText('');
                            }}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-amber-500/40 text-amber-700 dark:text-amber-300 hover:bg-amber-500/10 disabled:opacity-50"
                          >
                            Request Changes
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => {
                              setNoteAction({ draftId: draft.id, mode: 'reject' });
                              setNoteText('');
                            }}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50"
                          >
                            <X className="w-3.5 h-3.5" />
                            Reject
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        disabled={draft.status !== 'approved' || !isLive}
                        title={
                          draft.status !== 'approved'
                            ? 'Approve this draft before scheduling'
                            : 'Schedule in IST (Asia/Kolkata)'
                        }
                        onClick={() => setScheduleDraftTarget(draft)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-violet-600 hover:bg-violet-500 text-white disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        <CalendarClock className="w-3.5 h-3.5" />
                        Schedule (IST)
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* TAB 2: SCHEDULED POSTS */}
      {activeTab === 'scheduled' && (
        <div className="space-y-4">
          {isLive && liveScheduledQuery.isError && (
            <ErrorBanner
              message={
                liveScheduledQuery.error instanceof Error
                  ? liveScheduledQuery.error.message
                  : 'Unable to load scheduled posts.'
              }
              onRetry={() => liveScheduledQuery.refetch()}
            />
          )}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl overflow-hidden">
            {!isLive ? (
              <div className="p-6">
                <EmptyState
                  icon={<CalendarClock className="w-5 h-5" />}
                  title="Sign in to view scheduled posts"
                  description="Connect your Django workspace in Integrations to inspect persisted IST scheduled posts."
                />
              </div>
            ) : liveScheduledQuery.isLoading ? (
              <div className="p-6 text-xs text-slate-500">Loading scheduled posts...</div>
            ) : scheduledPosts.length === 0 ? (
              <div className="p-6">
                <EmptyState
                  icon={<CalendarClock className="w-5 h-5" />}
                  title="No posts scheduled yet"
                  description="Approve a draft in the Content Review tab and click Schedule (IST) to create a scheduled post and automation job."
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="text-slate-500 dark:text-slate-400 border-b border-slate-200/90 dark:border-slate-800/80">
                    <tr>
                      <th className="text-left font-medium px-5 py-3">Media & Product</th>
                      <th className="text-left font-medium px-3 py-3">Channel</th>
                      <th className="text-left font-medium px-3 py-3">Type</th>
                      <th className="text-left font-medium px-3 py-3">Scheduled (IST)</th>
                      <th className="text-left font-medium px-3 py-3">Status / Mode</th>
                      <th className="text-right font-medium px-5 py-3">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                    {scheduledPosts.map((post) => {
                      const exec = post.execution_summary;
                      const isSimulated = exec?.mode === 'simulated_dry_run';
                      const isLivePub = exec?.mode === 'live_published';
                      const isProcessingContainer = exec?.mode === 'processing_container';
                      const isCancelled =
                        exec?.mode === 'cancelled' ||
                        post.status === 'skipped' ||
                        exec?.last_job_status === 'cancelled';
                      const isRecon = exec?.mode === 'reconciliation_required';
                      const isFailed = exec?.mode === 'failed' || post.status === 'failed';
                      const metaErr = exec?.meta_error;
                      const metaErrTags = metaErr
                        ? [
                            metaErr.stage ? `stage: ${metaErr.stage}` : null,
                            metaErr.http_status != null ? `HTTP ${metaErr.http_status}` : null,
                            metaErr.code != null ? `code ${metaErr.code}` : null,
                            metaErr.error_subcode != null ? `subcode ${metaErr.error_subcode}` : null,
                            metaErr.type || null,
                            metaErr.fbtrace_id ? `fbtrace_id: ${metaErr.fbtrace_id}` : null,
                          ]
                            .filter(Boolean)
                            .join(' · ')
                        : '';
                      const isBusy = dryRunBusyId === post.id;
                      const isCancelling = cancelBusyId === post.id;
                      return (
                        <tr key={post.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/30">
                          <td className="px-5 py-3.5">
                            <div className="flex items-center gap-3 min-w-[220px]">
                              {post.media_asset_detail?.storage_url ? (
                                post.media_asset_detail.asset_type === 'video' ? (
                                  <span className="w-10 h-10 rounded-lg bg-violet-500/15 text-violet-500 flex items-center justify-center shrink-0">
                                    <Film className="w-4 h-4" />
                                  </span>
                                ) : (
                                  <SafeImage
                                    src={post.media_asset_detail.storage_url}
                                    alt={post.product_title || 'Scheduled media'}
                                    className="w-10 h-10 rounded-lg object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                                  />
                                )
                              ) : (
                                <span className="w-10 h-10 rounded-lg bg-slate-100 dark:bg-slate-800 text-slate-400 flex items-center justify-center shrink-0">
                                  <ImageIcon className="w-4 h-4" />
                                </span>
                              )}
                              <div className="min-w-0">
                                <p className="font-semibold text-slate-900 dark:text-slate-100 truncate max-w-[260px]">
                                  {post.product_title || 'Scheduled post'}
                                </p>
                                <p className="text-[11px] font-tamil text-slate-500 dark:text-slate-400 truncate max-w-[260px]">
                                  {post.draft_caption || 'No caption'}
                                </p>
                                {exec?.meta_creation_id && (
                                  <p className="text-[10px] font-mono text-slate-500 dark:text-slate-400 mt-0.5 truncate max-w-[320px]">
                                    Container: {exec.meta_creation_id}
                                    {exec.meta_container_status ? ` · ${exec.meta_container_status}` : ''}
                                    {typeof exec.meta_container_poll_count === 'number' && exec.meta_container_poll_count > 0
                                      ? ` (${exec.meta_container_poll_count} checks)`
                                      : ''}
                                  </p>
                                )}
                                {metaErr ? (
                                  <div className="mt-1 rounded border border-rose-500/25 bg-rose-500/5 px-2 py-1 max-w-[340px]">
                                    {metaErrTags && (
                                      <p className="text-[10px] font-mono text-rose-700 dark:text-rose-300 break-words">
                                        {metaErrTags}
                                      </p>
                                    )}
                                    <p className="text-[10px] text-rose-600 dark:text-rose-400 break-words">
                                      {metaErr.message || exec?.last_job_error || post.skip_reason}
                                      {metaErr.error_user_msg && metaErr.error_user_msg !== metaErr.message
                                        ? ` — ${metaErr.error_user_msg}`
                                        : ''}
                                    </p>
                                  </div>
                                ) : (
                                  (exec?.last_job_error || (isFailed && post.skip_reason)) && (
                                    <p className="text-[10px] text-rose-600 dark:text-rose-400 truncate max-w-[280px] mt-0.5">
                                      {exec?.last_job_error || post.skip_reason}
                                    </p>
                                  )
                                )}
                              </div>
                            </div>
                          </td>
                          <td className="px-3 py-3.5 capitalize">{post.channel.replace('_', ' ')}</td>
                          <td className="px-3 py-3.5 uppercase font-mono">{post.content_kind}</td>
                          <td className="px-3 py-3.5 font-mono tabular-nums whitespace-nowrap text-emerald-600 dark:text-emerald-400">
                            {formatIst(post.scheduled_for)}
                          </td>
                          <td className="px-3 py-3.5">
                            <div className="space-y-0.5">
                              <span
                                className={`font-semibold text-[11px] ${
                                  isLivePub
                                    ? 'text-emerald-600 dark:text-emerald-400'
                                    : isCancelled
                                      ? 'text-slate-500 dark:text-slate-400'
                                      : isProcessingContainer
                                        ? 'text-violet-600 dark:text-violet-400'
                                        : isSimulated
                                          ? 'text-blue-600 dark:text-blue-400'
                                          : isRecon
                                            ? 'text-amber-600 dark:text-amber-400'
                                            : isFailed
                                              ? 'text-rose-600 dark:text-rose-400'
                                              : 'text-slate-700 dark:text-slate-300'
                                }`}
                              >
                                {isLivePub
                                  ? 'Live published'
                                  : isCancelled
                                    ? 'Cancelled'
                                    : isProcessingContainer
                                      ? 'Processing on Meta'
                                      : isSimulated
                                        ? 'Simulated (DRY_RUN)'
                                        : isRecon
                                          ? 'Needs reconciliation'
                                          : isFailed
                                            ? 'Failed'
                                            : `${post.status.charAt(0).toUpperCase()}${post.status.slice(1)}`}
                              </span>
                              <p className="text-[10px] font-mono text-slate-500 dark:text-slate-400">
                                {isLivePub
                                  ? 'Meta post verified'
                                  : isCancelled
                                    ? 'Quota released'
                                    : isProcessingContainer
                                      ? `${exec?.meta_container_status || 'IN_PROGRESS'}${exec?.meta_container_defer_count ? ` · retry ${exec.meta_container_defer_count}` : ''}`
                                      : isSimulated
                                        ? `No Meta API call${exec?.telegram_notified ? ' · TG sent' : ''}`
                                        : post.is_dry_run
                                          ? 'DRY_RUN safeguard'
                                          : 'Live scheduled'}
                              </p>
                            </div>
                          </td>
                          <td className="px-5 py-3.5 text-right whitespace-nowrap">
                            {isLivePub ? (
                              <span className="text-[11px] text-emerald-600 dark:text-emerald-400 font-medium">
                                Published
                              </span>
                            ) : isRecon ? (
                              <span className="text-[11px] text-amber-600 dark:text-amber-400 font-medium">
                                Reconcile in Jobs
                              </span>
                            ) : isCancelled ? (
                              <span className="text-[11px] text-slate-500 dark:text-slate-400">
                                Cancelled
                              </span>
                            ) : (
                              <div className="inline-flex items-center gap-1.5 justify-end">
                                <button
                                  type="button"
                                  disabled={isBusy || isCancelling}
                                  title="Owner/Admin: Run safe validation & DRY_RUN simulation without unpausing automation"
                                  onClick={() => handleManualDryRun(post)}
                                  className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-[11px] font-semibold rounded-lg border border-blue-500/40 text-blue-600 dark:text-blue-400 hover:bg-blue-500/10 disabled:opacity-50"
                                >
                                  <Play className="w-3 h-3" />
                                  {isBusy ? 'Simulating...' : 'Run DRY_RUN'}
                                </button>
                                <button
                                  type="button"
                                  disabled={isBusy || isCancelling}
                                  title="Cancel scheduled post and linked automation jobs (frees daily quota)"
                                  onClick={() => handleCancelScheduledPost(post)}
                                  className="inline-flex items-center gap-1 px-2.5 py-1.5 text-[11px] font-semibold rounded-lg border border-rose-500/35 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50"
                                >
                                  {isCancelling ? 'Cancelling...' : 'Cancel'}
                                </button>
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: AUTOMATION JOBS */}
      {activeTab === 'jobs' && (
        <div className="space-y-6">
          {isLive && liveJobsQuery.isError && (
            <ErrorBanner
              message={
                liveJobsQuery.error instanceof Error
                  ? liveJobsQuery.error.message
                  : 'Unable to load live jobs from /api/v1/automation/jobs/.'
              }
              onRetry={() => liveJobsQuery.refetch()}
            />
          )}

      {/* Real Queue Summary Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <StatCard label="Total jobs" value={counts.total} icon={<Sparkles className="w-4 h-4" />} tone="slate" />
        <StatCard label="Queued" value={counts.queued} icon={<Clock className="w-4 h-4" />} tone="violet" />
        <StatCard label="Processing" value={counts.running} icon={<Loader2 className={`w-4 h-4 ${counts.running > 0 ? 'animate-spin' : ''}`} />} tone="blue" />
        <StatCard label="Completed" value={counts.completed} icon={<CheckCircle2 className="w-4 h-4" />} tone="emerald" />
        <StatCard
          label="Failed / Review"
          value={counts.failed + counts.reconcile}
          sub={counts.reconcile > 0 ? `${counts.reconcile} need reconciliation` : 'No reconciliation holds'}
          icon={<AlertTriangle className="w-4 h-4" />}
          tone={counts.failed + counts.reconcile > 0 ? 'rose' : 'slate'}
        />
      </div>

      {/* Filters */}
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-4 flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search job type, error, or idempotency key..."
            className="w-full pl-8 pr-3 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800"
          />
        </div>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          aria-label="Filter by status"
          className="px-2.5 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800"
        >
          <option value="all">All statuses</option>
          <option value="queued">Queued</option>
          <option value="running">Running</option>
          <option value="waiting_for_provider">Waiting for provider</option>
          <option value="waiting_for_quota">Waiting for quota</option>
          <option value="needs_review">Needs review</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed / Dead-letter</option>
          <option value="cancelled">Cancelled</option>
          <option value="reconcile">Needs reconciliation</option>
        </select>
        <select
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          aria-label="Filter by job type"
          className="px-2.5 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800"
        >
          <option value="all">All job types</option>
          {jobTypes.map((jt) => (
            <option key={jt} value={jt}>
              {jt.replace(/_/g, ' ')}
            </option>
          ))}
        </select>
        <input
          type="date"
          value={dateFilter}
          onChange={(e) => setDateFilter(e.target.value)}
          aria-label="Filter by date"
          className="px-2.5 py-1.5 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800"
        />
      </div>

      {/* Queue Table */}
      <div className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl overflow-hidden">
        {isLive && !liveJobsQuery.isLoading && !liveJobsQuery.isError && normalizedJobs.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Clock className="w-5 h-5" />}
              title="No jobs queued in this workspace yet"
              description="Enqueue an image render or music-only Reel from Image & Reel Studio to inspect real progress, diagnostics, and outputs here."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-slate-500 dark:text-slate-400 border-b border-slate-200/90 dark:border-slate-800/80">
                <tr>
                  <th className="text-left font-medium px-5 py-3">Job & Preview</th>
                  <th className="text-left font-medium px-3 py-3">Status & Progress</th>
                  <th className="text-left font-medium px-3 py-3">Scheduled (IST)</th>
                  <th className="text-left font-medium px-3 py-3">Completed / Updated</th>
                  <th className="text-left font-medium px-3 py-3">Attempts</th>
                  <th className="text-right font-medium px-5 py-3">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                {isLive && liveJobsQuery.isLoading ? (
                  <SkeletonTableRows rows={5} cols={6} />
                ) : filteredJobs.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-5 py-8 text-center text-slate-500 dark:text-slate-400">
                      No jobs match the active filters.
                    </td>
                  </tr>
                ) : (
                  filteredJobs.map((job) => (
                    <tr
                      key={job.id}
                      onClick={() => {
                        setSelectedJobId(job.id);
                        setShowTechDetails(false);
                      }}
                      className="hover:bg-slate-50 dark:hover:bg-slate-800/30 cursor-pointer"
                    >
                      <td className="px-5 py-3.5">
                        <div className="flex items-center gap-3 min-w-[200px]">
                          {job.mediaUrl ? (
                            job.isVideo ? (
                              <span className="w-9 h-9 rounded-lg bg-violet-500/15 text-violet-500 flex items-center justify-center shrink-0">
                                <Film className="w-4 h-4" />
                              </span>
                            ) : (
                              <SafeImage
                                src={job.mediaUrl}
                                alt={job.jobType}
                                className="w-9 h-9 rounded-lg object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                              />
                            )
                          ) : (
                            <span className="w-9 h-9 rounded-lg bg-slate-100 dark:bg-slate-800/80 text-slate-400 flex items-center justify-center shrink-0">
                              {job.jobType.includes('video') || job.jobType.includes('reel') ? (
                                <Film className="w-4 h-4" />
                              ) : (
                                <ImageIcon className="w-4 h-4" />
                              )}
                            </span>
                          )}
                          <div className="min-w-0">
                            <p className="font-semibold text-slate-900 dark:text-slate-100 capitalize truncate">
                              {job.jobType.replace(/_/g, ' ')}
                            </p>
                            {job.failureReason ? (
                              <p className="text-[11px] text-rose-500 truncate max-w-[260px]">
                                {job.failureClassification ? `${job.failureClassification} · ` : job.errorClass ? `${job.errorClass}: ` : ''}
                                {job.failureReason}
                              </p>
                            ) : (
                              <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate">
                                Stage: {job.stage.replace(/_/g, ' ')}
                                {job.nextEligibleAt ? ` · Eligible ${formatIst(job.nextEligibleAt)}` : ''}
                              </p>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-3.5 min-w-[140px]">
                        <div className="space-y-1">
                          <span className={`font-semibold capitalize ${statusTextColor(job)}`}>
                            {job.requiresReconciliation
                              ? 'Needs reconciliation'
                              : job.status.replace(/_/g, ' ')}
                          </span>
                          <ProgressBar
                            value={job.progressPct}
                            max={100}
                            tone={
                              job.status === 'completed'
                                ? 'emerald'
                                : job.status === 'failed' || job.status === 'dead_letter'
                                  ? 'rose'
                                  : job.requiresReconciliation
                                    ? 'amber'
                                    : 'blue'
                            }
                            heightClass="h-1"
                          />
                        </div>
                      </td>
                      <td className="px-3 py-3.5 font-mono text-[11px] tabular-nums text-slate-500 whitespace-nowrap">
                        {formatIst(job.scheduledFor)}
                      </td>
                      <td className="px-3 py-3.5 font-mono text-[11px] tabular-nums text-slate-500 whitespace-nowrap">
                        {formatIst(job.updatedAt)}
                      </td>
                      <td className="px-3 py-3.5 font-mono tabular-nums text-slate-600 dark:text-slate-300">
                        {job.attemptCount}/{job.maxRetries}
                      </td>
                      <td
                        className="px-5 py-3.5 text-right whitespace-nowrap space-x-2"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          onClick={() => {
                            setSelectedJobId(job.id);
                            setShowTechDetails(false);
                          }}
                          className="text-slate-500 hover:text-slate-900 dark:hover:text-slate-100 font-medium"
                        >
                          Details
                        </button>
                        {job.requiresReconciliation ? (
                          <button
                            disabled={isBusy}
                            onClick={() => {
                              setSelectedJobId(job.id);
                            }}
                            className="px-2 py-1 text-[11px] font-semibold rounded-md bg-amber-600 text-white hover:bg-amber-500 disabled:opacity-50"
                          >
                            Reconcile
                          </button>
                        ) : job.status === 'failed' || job.status === 'dead_letter' || job.status === 'cancelled' ? (
                          <button
                            disabled={isBusy}
                            onClick={() =>
                              isLive ? retryMutation.mutate(job.id) : onRetryJob(job.id)
                            }
                            className="inline-flex items-center gap-1 text-blue-600 dark:text-blue-400 font-medium hover:underline disabled:opacity-50"
                          >
                            <RotateCcw className="w-3 h-3" />
                            Retry
                          </button>
                        ) : null}
                        {job.status !== 'completed' && job.status !== 'cancelled' && (
                          <button
                            disabled={isBusy}
                            onClick={() =>
                              isLive ? cancelMutation.mutate(job.id) : onCancelJob(job.id)
                            }
                            className="inline-flex items-center gap-1 text-rose-500 font-medium hover:underline disabled:opacity-50"
                          >
                            <XCircle className="w-3 h-3" />
                            Cancel
                          </button>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
      </div>
      )}

      {/* Job Detail Drawer */}
      <Drawer
        open={Boolean(selectedJob)}
        onClose={() => setSelectedJobId(null)}
        title={selectedJob ? selectedJob.jobType.replace(/_/g, ' ').toUpperCase() : 'Job Details'}
        subtitle={
          selectedJob
            ? `Status: ${selectedJob.requiresReconciliation ? 'Needs reconciliation' : selectedJob.status.replace(/_/g, ' ')} · Attempts ${selectedJob.attemptCount}/${selectedJob.maxRetries}`
            : undefined
        }
        footer={
          selectedJob && (
            <div className="flex flex-wrap items-center justify-end gap-2">
              {selectedJob.requiresReconciliation ? (
                <button
                  disabled={isBusy}
                  onClick={() =>
                    isLive
                      ? reconcileMutation.mutate({ id: selectedJob.id, note: reconcileNote })
                      : onReconcileJob(selectedJob.id)
                  }
                  className="px-3.5 py-2 text-xs font-semibold rounded-lg bg-amber-600 hover:bg-amber-500 text-white disabled:opacity-50"
                >
                  Confirm Manual Reconciliation
                </button>
              ) : (
                (selectedJob.status === 'failed' ||
                  selectedJob.status === 'dead_letter' ||
                  selectedJob.status === 'cancelled' ||
                  selectedJob.status === 'queued') && (
                  <button
                    disabled={isBusy}
                    onClick={() =>
                      isLive ? retryMutation.mutate(selectedJob.id) : onRetryJob(selectedJob.id)
                    }
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    Retry Job
                  </button>
                )
              )}
              {selectedJob.status !== 'completed' && selectedJob.status !== 'cancelled' && (
                <button
                  disabled={isBusy}
                  onClick={() =>
                    isLive ? cancelMutation.mutate(selectedJob.id) : onCancelJob(selectedJob.id)
                  }
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 disabled:opacity-50"
                >
                  <XCircle className="w-3.5 h-3.5" />
                  Cancel
                </button>
              )}
            </div>
          )
        }
      >
        {selectedJob && (
          <div className="space-y-5 text-xs">
            {/* Media Preview */}
            {selectedJob.mediaUrl && (
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="font-semibold text-slate-900 dark:text-slate-100">
                    Rendered Output Preview
                  </h3>
                  <a
                    href={selectedJob.mediaUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400 hover:underline"
                  >
                    Open asset
                    <ExternalLink className="w-3 h-3" />
                  </a>
                </div>
                {selectedJob.isVideo ? (
                  <video
                    src={selectedJob.mediaUrl}
                    controls
                    className="w-full max-h-[340px] rounded-xl border border-slate-200 dark:border-slate-800 bg-black"
                  />
                ) : (
                  <SafeImage
                    src={selectedJob.mediaUrl}
                    alt="Rendered media output"
                    className="w-full max-h-[340px] object-contain rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-black/40"
                  />
                )}
              </div>
            )}

            {/* Execution Timeline */}
            <div className="space-y-2">
              <h3 className="font-semibold text-slate-900 dark:text-slate-100">
                Execution Timeline
              </h3>
              <div className="space-y-2 border-l border-slate-200 dark:border-slate-800 pl-3.5">
                <div>
                  <p className="font-medium">Queued / Created</p>
                  <p className="font-mono text-[11px] text-slate-500">
                    {formatIst(selectedJob.createdAt)}
                  </p>
                </div>
                <div>
                  <p className="font-medium">Scheduled Window</p>
                  <p className="font-mono text-[11px] text-slate-500">
                    {formatIst(selectedJob.scheduledFor)}
                  </p>
                </div>
                <div>
                  <p className="font-medium">Current Stage · {selectedJob.stage}</p>
                  <div className="mt-1 max-w-xs">
                    <ProgressBar value={selectedJob.progressPct} max={100} tone="emerald" />
                  </div>
                </div>
                <div>
                  <p className="font-medium">Last Updated</p>
                  <p className="font-mono text-[11px] text-slate-500">
                    {formatIst(selectedJob.updatedAt)}
                  </p>
                </div>
              </div>
            </div>

            {/* Failure & Deferral diagnostics */}
            {(selectedJob.errorClass || selectedJob.failureReason || selectedJob.failureClassification || selectedJob.nextEligibleAt) && (
              <div className="p-3.5 rounded-xl border border-rose-500/30 bg-rose-500/10 space-y-1">
                <p className="font-semibold text-rose-700 dark:text-rose-300">
                  Diagnostics {selectedJob.failureClassification ? `[${selectedJob.failureClassification}]` : selectedJob.errorClass ? `(${selectedJob.errorClass})` : ''}
                </p>
                {selectedJob.nextEligibleAt && (
                  <p className="text-[11px] font-mono text-amber-700 dark:text-amber-300">
                    Next automatic eligibility: {formatIst(selectedJob.nextEligibleAt)}
                  </p>
                )}
                <p className="text-rose-700/90 dark:text-rose-200 leading-relaxed">
                  {selectedJob.failureReason || 'Deferred or failed without additional diagnostics.'}
                </p>
              </div>
            )}

            {/* Reconciliation note input */}
            {selectedJob.requiresReconciliation && (
              <div className="p-3.5 rounded-xl border border-amber-500/30 bg-amber-500/10 space-y-2">
                <p className="font-semibold text-amber-800 dark:text-amber-300">
                  Reconciliation Protection Active
                </p>
                <p className="text-amber-800/90 dark:text-amber-200 leading-relaxed">
                  Automatic retries are blocked because the external platform response was uncertain. Confirm manually in Meta before marking reconciled.
                </p>
                <input
                  value={reconcileNote}
                  onChange={(e) => setReconcileNote(e.target.value)}
                  placeholder="Optional reconciliation note (e.g., Verified post absent in Instagram)"
                  className="w-full px-3 py-2 rounded-lg bg-white dark:bg-[#060D1A] border border-amber-500/40 text-xs"
                />
              </div>
            )}

            {/* Expandable Technical Details (UUID & idempotency key tucked away) */}
            <div className="border-t border-slate-200 dark:border-slate-800 pt-3">
              <button
                onClick={() => setShowTechDetails((prev) => !prev)}
                className="flex items-center gap-1.5 text-slate-500 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100 font-medium"
              >
                {showTechDetails ? (
                  <ChevronDown className="w-3.5 h-3.5" />
                ) : (
                  <ChevronRight className="w-3.5 h-3.5" />
                )}
                Technical Details
              </button>
              {showTechDetails && (
                <div className="mt-3 p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 space-y-1.5 font-mono text-[11px] break-all">
                  <p>
                    <span className="text-slate-400">Job UUID: </span>
                    {selectedJob.id}
                  </p>
                  <p>
                    <span className="text-slate-400">Idempotency key: </span>
                    {selectedJob.idempotencyKey}
                  </p>
                  <p>
                    <span className="text-slate-400">Worker ID: </span>
                    {selectedJob.workerId || 'None'}
                  </p>
                  {Object.keys(selectedJob.rawPayload).length > 0 && (
                    <pre className="pt-2 border-t border-slate-200 dark:border-slate-800 overflow-x-auto text-[10px] leading-relaxed">
                      {JSON.stringify(selectedJob.rawPayload, null, 2)}
                    </pre>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </Drawer>

      {/* IST Scheduling Modal for Approved Drafts */}
      <SchedulePostModal
        open={Boolean(scheduleDraftTarget)}
        onClose={() => setScheduleDraftTarget(null)}
        apiBaseUrl={apiBaseUrl || ''}
        workspaceId={liveWorkspaceId}
        productId={scheduleDraftTarget?.productId || ''}
        productTitle={scheduleDraftTarget?.productTitle || ''}
        draft={scheduleDraftTarget}
        mediaAssets={workspaceAssets}
        defaultAssetId={scheduleDraftTarget?.mediaAssetId || null}
        defaultContentKind={
          scheduleDraftTarget?.mediaAssetDetail?.asset_type === 'video' ? 'reel' : 'image'
        }
        dryRun={dryRun}
        maxImagesPerDay={maxImagesPerDay}
        maxReelsPerDay={maxReelsPerDay}
        onScheduled={(msg) => {
          setActionFeedback({ tone: 'ok', text: msg });
          onNotify?.(msg);
          setActiveTab('scheduled');
        }}
      />

      {/* Bulk Preview & Review Drawer */}
      <Drawer
        open={bulkPreviewOpen && selectedDrafts.length > 0}
        onClose={() => setBulkPreviewOpen(false)}
        title={`Bulk Preview (${selectedDrafts.length} Draft${selectedDrafts.length === 1 ? '' : 's'})`}
        subtitle="Inspect captions, affiliate disclosures, Tamil verification, and rendered media assets before bulk approving."
        footer={
          <div className="space-y-3 w-full">
            {effectiveLivePermitted && (
              <label className="flex items-start gap-2 text-xs p-2.5 rounded-lg border border-amber-500/35 bg-amber-500/10 text-amber-800 dark:text-amber-200 cursor-pointer">
                <input
                  type="checkbox"
                  checked={bulkConfirmLive}
                  onChange={(e) => setBulkConfirmLive(e.target.checked)}
                  className="mt-0.5 accent-emerald-600"
                />
                <span>
                  Confirm explicit live publishing for linked campaign posts (unchecked keeps DRY_RUN safe default).
                </span>
              </label>
            )}
            <div className="flex flex-wrap items-center justify-end gap-2">
              <button
                type="button"
                disabled={bulkBusy}
                onClick={() => handleBulkReviewSubmit('approve', '', bulkConfirmLive)}
                className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
              >
                <Check className="w-3.5 h-3.5" />
                {bulkBusy ? 'Approving...' : `Approve All (${selectedDrafts.length})`}
              </button>
              <button
                type="button"
                onClick={() => {
                  setBulkPreviewOpen(false);
                  setBulkActionMode('request_changes');
                }}
                className="px-3 py-2 text-xs font-medium rounded-lg border border-amber-500/40 text-amber-700 dark:text-amber-300"
              >
                Request Changes
              </button>
              <button
                type="button"
                onClick={() => {
                  setBulkPreviewOpen(false);
                  setBulkActionMode('reject');
                }}
                className="px-3 py-2 text-xs font-medium rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400"
              >
                Reject Selected
              </button>
            </div>
          </div>
        }
      >
        <div className="space-y-4">
          {selectedDrafts.map((draft) => {
            const asset = draft.mediaAssetDetail;
            return (
              <div
                key={draft.id}
                className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 space-y-3 bg-slate-50/70 dark:bg-[#060D1A]"
              >
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold">{draft.productTitle}</p>
                    <p className="text-[11px] font-mono text-slate-400">
                      {draft.language.toUpperCase()} · {draft.status.replace(/_/g, ' ')}
                      {draft.reviewMetadata?.campaign_time_ist
                        ? ` · ${draft.reviewMetadata.campaign_time_ist} IST`
                        : ''}
                    </p>
                  </div>
                  {draft.language === 'ta' && (
                    <span
                      className={`text-[11px] font-medium ${
                        draft.validationPassed ? 'text-emerald-500' : 'text-rose-500'
                      }`}
                    >
                      {draft.validationPassed ? 'Tamil verified' : 'Tamil issues'}
                    </span>
                  )}
                </div>
                {asset?.storage_url && (
                  asset.asset_type === 'video' ? (
                    <video
                      src={asset.storage_url}
                      controls
                      className="w-full max-h-[260px] rounded-lg bg-black border border-slate-200 dark:border-slate-800"
                    />
                  ) : (
                    <SafeImage
                      src={asset.storage_url}
                      alt={draft.productTitle}
                      className="w-full max-h-[260px] object-contain rounded-lg border border-slate-200 dark:border-slate-800"
                    />
                  )
                )}
                <p className="text-xs font-tamil whitespace-pre-wrap text-slate-700 dark:text-slate-300 leading-relaxed">
                  {draft.shortCaption || draft.reelNarration}
                </p>
              </div>
            );
          })}
        </div>
      </Drawer>
    </div>
  );
}

import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  Clock,
  ExternalLink,
  Eye,
  Film,
  Image as ImageIcon,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Shield,
  Sparkles,
  XCircle,
} from 'lucide-react';
import {
  OrganicContentPost,
  configureOrganicMode,
  dryRunOrganicPost,
  fetchOrganicAnalytics,
  fetchOrganicQueue,
  fetchOrganicStatus,
  generateOrganicPost,
  retryOrganicPost,
  runOrganicCycle,
  skipOrganicPost,
} from '../lib/api';

interface OrganicContentPanelProps {
  apiBaseUrl: string;
  workspaceId: string;
  isOwner: boolean;
  isAdminOrOwner: boolean;
  onNotify?: (msg: string) => void;
}

export function OrganicContentPanel({
  apiBaseUrl,
  workspaceId,
  isOwner,
  isAdminOrOwner,
  onNotify,
}: OrganicContentPanelProps) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [genFormat, setGenFormat] = useState<'image' | 'carousel' | 'reel'>('carousel');
  const [genLang, setGenLang] = useState<'en' | 'ta' | 'bilingual'>('en');
  const [previewPost, setPreviewPost] = useState<OrganicContentPost | null>(null);
  const [liveModalOpen, setLiveModalOpen] = useState(false);
  const [livePhrase, setLivePhrase] = useState('');

  const statusQuery = useQuery({
    queryKey: ['organic-status', apiBaseUrl, workspaceId],
    queryFn: () => fetchOrganicStatus(apiBaseUrl, workspaceId),
  });

  const queueQuery = useQuery({
    queryKey: ['organic-queue', apiBaseUrl, workspaceId],
    queryFn: () => fetchOrganicQueue(apiBaseUrl, workspaceId),
  });

  const analyticsQuery = useQuery({
    queryKey: ['organic-analytics', apiBaseUrl, workspaceId],
    queryFn: () => fetchOrganicAnalytics(apiBaseUrl, workspaceId),
  });

  const refreshAll = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['organic-status', apiBaseUrl, workspaceId] }),
      queryClient.invalidateQueries({ queryKey: ['organic-queue', apiBaseUrl, workspaceId] }),
      queryClient.invalidateQueries({ queryKey: ['organic-analytics', apiBaseUrl, workspaceId] }),
    ]);
  };

  const cfg = statusQuery.data?.config;
  const counts = statusQuery.data?.counts;
  const queueItems = queueQuery.data?.results ?? [];
  const analytics = analyticsQuery.data;

  const handleToggleEnabled = async (nextEnabled: boolean) => {
    setBusy('toggle');
    setFeedback(null);
    try {
      const res = await configureOrganicMode(apiBaseUrl, workspaceId, {
        enabled: nextEnabled,
        ...(nextEnabled ? {} : { live_publishing_enabled: false }),
      });
      if (!res.ok) throw new Error(res.error || 'Failed to update Organic Content Mode.');
      await refreshAll();
      const msg = nextEnabled
        ? `Organic Content Mode enabled (${res.config.effective_mode}).`
        : 'Organic Content Mode paused.';
      setFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Unable to update mode.' });
    } finally {
      setBusy(null);
    }
  };

  const handleAuthorizeLive = async () => {
    setBusy('authorize');
    setFeedback(null);
    try {
      const res = await configureOrganicMode(apiBaseUrl, workspaceId, {
        live_publishing_enabled: true,
        confirmation_phrase: livePhrase.trim(),
      });
      if (!res.ok) throw new Error(res.error || 'Authorization rejected.');
      setLiveModalOpen(false);
      setLivePhrase('');
      await refreshAll();
      const msg = 'Owner live authorization recorded for Organic Content Mode.';
      setFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Authorization failed.' });
    } finally {
      setBusy(null);
    }
  };

  const handleGenerate = async () => {
    setBusy('generate');
    setFeedback(null);
    try {
      const res = await generateOrganicPost(apiBaseUrl, workspaceId, {
        content_format: genFormat,
        language: genLang,
        enqueue_render: false,
      });
      await refreshAll();
      setPreviewPost(res.post);
      const msg = `Generated ${res.post.content_format} preview (${res.post.language}): ${res.post.topic_title}`;
      setFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Generation failed.' });
    } finally {
      setBusy(null);
    }
  };

  const handleRunCycle = async () => {
    setBusy('cycle');
    setFeedback(null);
    try {
      await runOrganicCycle(apiBaseUrl, workspaceId);
      await refreshAll();
      setFeedback({ tone: 'ok', text: 'Organic daily planning cycle completed (DRY_RUN gates preserved).' });
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Cycle failed.' });
    } finally {
      setBusy(null);
    }
  };

  const handleDryRun = async (post: OrganicContentPost) => {
    setBusy(`dry-${post.id}`);
    setFeedback(null);
    try {
      const res = await dryRunOrganicPost(apiBaseUrl, workspaceId, post.id);
      await refreshAll();
      setFeedback({
        tone: res.ok ? 'ok' : 'err',
        text: res.ok
          ? `Dry-run validated for ${post.short_id} (no Instagram post created).`
          : `Dry-run flagged issues for ${post.short_id}: ${(res.errors || []).join('; ') || 'Check media URLs.'}`,
      });
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Dry-run failed.' });
    } finally {
      setBusy(null);
    }
  };

  const handleRetry = async (post: OrganicContentPost) => {
    setBusy(`retry-${post.id}`);
    setFeedback(null);
    try {
      const res = await retryOrganicPost(apiBaseUrl, workspaceId, post.id);
      await refreshAll();
      setFeedback({
        tone: res.ok ? 'ok' : 'err',
        text: res.ok ? `Retry queued (${res.action || 'ok'}) for ${post.short_id}.` : res.error || 'Retry failed.',
      });
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Retry failed.' });
    } finally {
      setBusy(null);
    }
  };

  const handleSkip = async (post: OrganicContentPost) => {
    setBusy(`skip-${post.id}`);
    try {
      await skipOrganicPost(apiBaseUrl, workspaceId, post.id);
      await refreshAll();
      setFeedback({ tone: 'ok', text: `Skipped post ${post.short_id}.` });
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Skip failed.' });
    } finally {
      setBusy(null);
    }
  };

  const formatMetric = (val: number | null | undefined) => (typeof val === 'number' ? val.toLocaleString() : 'Unavailable');

  return (
    <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 flex-wrap">
            <Sparkles className="w-4 h-4 text-emerald-500" />
            <h2 className="text-sm font-semibold">Organic Content Mode (Independent of Affiliate Links)</h2>
            <span
              className={`text-[11px] font-mono px-2 py-0.5 rounded border ${
                cfg?.effective_mode === 'LIVE'
                  ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300'
                  : 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
              }`}
            >
              {cfg?.effective_mode ?? 'DRY_RUN'}
            </span>
            <span className="text-[11px] font-mono px-2 py-0.5 rounded border border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300">
              ₹0 Strict Free Mode
            </span>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Daily original Tamil &amp; English tips, buying guides, and shopping awareness for @{cfg?.instagram_handle ?? 'ismaa_products24l7'} — runs without Amazon API, Cuelinks, or affiliate products.
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {isAdminOrOwner && (
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => handleToggleEnabled(!cfg?.enabled)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
                cfg?.enabled
                  ? 'border-rose-500/30 text-rose-600 dark:text-rose-300 hover:bg-rose-500/10'
                  : 'bg-emerald-600 hover:bg-emerald-700 text-white border-emerald-600'
              }`}
            >
              {busy === 'toggle' ? 'Saving...' : cfg?.enabled ? 'Pause Organic' : 'Enable Organic (DRY_RUN)'}
            </button>
          )}
          {isOwner && cfg?.enabled && !cfg?.live_publishing_enabled && (
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => setLiveModalOpen(true)}
              className="px-3 py-1.5 rounded-lg text-xs font-medium border border-amber-500/40 text-amber-700 dark:text-amber-300 hover:bg-amber-500/10 flex items-center gap-1.5"
            >
              <Shield className="w-3.5 h-3.5" /> Authorize Live
            </button>
          )}
          <button
            type="button"
            disabled={busy !== null}
            onClick={refreshAll}
            className="p-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
            title="Refresh Organic Content status"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${statusQuery.isFetching ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {feedback && (
        <div
          className={`flex items-center justify-between gap-3 px-3 py-2 rounded-lg border text-xs ${
            feedback.tone === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          <span>{feedback.text}</span>
          <button type="button" onClick={() => setFeedback(null)} className="underline shrink-0">
            Dismiss
          </button>
        </div>
      )}

      {/* Default Schedule & Counts */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
        <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
          <div className="text-[11px] text-slate-500 flex items-center gap-1.5">
            <Clock className="w-3.5 h-3.5" /> Daily Schedule ({cfg?.timezone ?? 'Asia/Kolkata'})
          </div>
          <div className="mt-1.5 space-y-1">
            {(cfg?.schedule_slots ?? []).map((slot) => (
              <div key={slot.time_ist} className="text-xs font-mono flex items-center justify-between gap-2">
                <span>{slot.time_ist} IST</span>
                <span className="text-slate-500 capitalize">
                  {slot.content_format} ({slot.language})
                </span>
              </div>
            ))}
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
          <div className="text-[11px] text-slate-500">Pipeline Counts</div>
          <div className="mt-1.5 grid grid-cols-2 gap-1 text-xs font-mono">
            <span>Today: {counts?.today ?? 0}</span>
            <span>Preview: {counts?.preview ?? 0}</span>
            <span>Ready: {counts?.ready ?? 0}</span>
            <span>Published: {counts?.published ?? 0}</span>
            <span className="text-rose-600 dark:text-rose-400">Failed: {counts?.failed ?? 0}</span>
            <span className="text-amber-600 dark:text-amber-400">Reconcile: {counts?.reconciling ?? 0}</span>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
          <div className="text-[11px] text-slate-500">Real Instagram Analytics</div>
          <div className="mt-1.5 grid grid-cols-2 gap-1 text-xs font-mono">
            <span>Reach: {formatMetric(analytics?.reach)}</span>
            <span>Views: {formatMetric(analytics?.impressions)}</span>
            <span>Likes: {formatMetric(analytics?.likes)}</span>
            <span>Saves: {formatMetric(analytics?.saves)}</span>
          </div>
        </div>

        <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-2">
          <div className="text-[11px] text-slate-500">Generate Original Preview</div>
          <div className="flex gap-1.5">
            <select
              value={genFormat}
              onChange={(e) => setGenFormat(e.target.value as 'image' | 'carousel' | 'reel')}
              className="flex-1 text-xs rounded border border-slate-300 dark:border-slate-700 bg-transparent px-1.5 py-1"
            >
              <option value="carousel">Carousel (1080×1350)</option>
              <option value="image">Image (1080×1350)</option>
              <option value="reel">Reel (1080×1920)</option>
            </select>
            <select
              value={genLang}
              onChange={(e) => setGenLang(e.target.value as 'en' | 'ta' | 'bilingual')}
              className="w-24 text-xs rounded border border-slate-300 dark:border-slate-700 bg-transparent px-1.5 py-1"
            >
              <option value="en">EN</option>
              <option value="ta">TA</option>
              <option value="bilingual">EN+TA</option>
            </select>
          </div>
          <div className="flex gap-1.5">
            <button
              type="button"
              disabled={busy !== null}
              onClick={handleGenerate}
              className="flex-1 px-2.5 py-1.5 rounded-lg bg-slate-900 dark:bg-emerald-600 text-white text-xs font-medium flex items-center justify-center gap-1"
            >
              {busy === 'generate' ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
              Preview
            </button>
            {isAdminOrOwner && (
              <button
                type="button"
                disabled={busy !== null}
                onClick={handleRunCycle}
                className="px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 text-xs font-medium flex items-center gap-1"
                title="Plan today's IST slots"
              >
                {busy === 'cycle' ? <Loader2 className="w-3 h-3 animate-spin" /> : <Play className="w-3 h-3" />}
                Plan
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Queue List */}
      <div className="space-y-2">
        <div className="text-xs font-medium text-slate-600 dark:text-slate-300">
          Organic Content Queue ({queueItems.length})
        </div>
        {queueItems.length === 0 ? (
          <div className="text-xs text-slate-500 border border-dashed border-slate-300 dark:border-slate-700 rounded-lg p-4 text-center">
            No organic posts queued yet. Click Preview to generate an original post or Enable Organic (DRY_RUN) to start automated daily planning.
          </div>
        ) : (
          <div className="divide-y divide-slate-200 dark:divide-slate-800 border border-slate-200 dark:border-slate-800 rounded-lg">
            {queueItems.slice(0, 8).map((item) => (
              <div key={item.id} className="p-3 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="flex items-center gap-2 flex-wrap">
                    {item.content_format === 'reel' ? (
                      <Film className="w-3.5 h-3.5 text-sky-500 shrink-0" />
                    ) : item.content_format === 'carousel' ? (
                      <Layers className="w-3.5 h-3.5 text-indigo-500 shrink-0" />
                    ) : (
                      <ImageIcon className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                    )}
                    <span className="text-xs font-medium truncate">{item.topic_title}</span>
                    <span className="text-[10px] font-mono text-slate-500">{item.short_id}</span>
                    <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-slate-300 dark:border-slate-700">
                      {item.language.toUpperCase()} · {item.status}
                    </span>
                    {item.quality_passed ? (
                      <span className="text-[10px] text-emerald-600 flex items-center gap-0.5">
                        <CheckCircle2 className="w-3 h-3" /> {item.quality_score}/100
                      </span>
                    ) : (
                      <span className="text-[10px] text-rose-600 flex items-center gap-0.5">
                        <XCircle className="w-3 h-3" /> QA fail
                      </span>
                    )}
                  </div>
                  {item.last_error && (
                    <div className="text-[11px] text-rose-600 dark:text-rose-400 truncate">{item.last_error}</div>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => setPreviewPost(item)}
                    className="px-2 py-1 text-[11px] rounded border border-slate-300 dark:border-slate-700 flex items-center gap-1"
                  >
                    <Eye className="w-3 h-3" /> Preview
                  </button>
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => handleDryRun(item)}
                    className="px-2 py-1 text-[11px] rounded border border-slate-300 dark:border-slate-700"
                  >
                    Dry-Run
                  </button>
                  {(item.status === 'failed' || item.status === 'reconciling' || item.status === 'preview') && (
                    <button
                      type="button"
                      disabled={busy !== null}
                      onClick={() => handleRetry(item)}
                      className="px-2 py-1 text-[11px] rounded border border-slate-300 dark:border-slate-700 flex items-center gap-1"
                    >
                      <RotateCcw className="w-3 h-3" /> Retry
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => handleSkip(item)}
                    className="px-2 py-1 text-[11px] rounded border border-rose-500/30 text-rose-600 dark:text-rose-400"
                  >
                    Skip
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Slide / Caption Preview Modal */}
      {previewPost && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-700 rounded-xl max-w-2xl w-full max-h-[85vh] overflow-y-auto p-5 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold">{previewPost.topic_title}</h3>
                <p className="text-xs text-slate-500">
                  {previewPost.category} · {previewPost.content_format} · {previewPost.language.toUpperCase()} · Quality {previewPost.quality_score}/100
                </p>
              </div>
              <button
                type="button"
                onClick={() => setPreviewPost(null)}
                className="text-xs underline text-slate-500"
              >
                Close
              </button>
            </div>
            <div className="space-y-2">
              <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Hook</div>
              <div className="text-xs p-2.5 rounded-lg bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                {previewPost.hook}
              </div>
            </div>
            <div className="space-y-2">
              <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                Slides / Scenes ({previewPost.script_slides.length})
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                {previewPost.script_slides.map((s, i) => (
                  <div key={i} className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800 text-xs space-y-1">
                    <div className="font-semibold">
                      {i + 1}. {s.heading}
                    </div>
                    <div className="text-slate-600 dark:text-slate-300">{s.body}</div>
                    {s.subtitle_ta && <div className="text-[11px] text-slate-500">{s.subtitle_ta}</div>}
                  </div>
                ))}
              </div>
            </div>
            <div className="space-y-1">
              <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Caption &amp; Hashtags</div>
              <pre className="text-xs whitespace-pre-wrap font-sans p-2.5 rounded-lg bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                {previewPost.caption}
                {'\n\n'}
                {previewPost.hashtags.join(' ')}
              </pre>
            </div>
            {previewPost.published_url && (
              <a
                href={previewPost.published_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 text-xs text-emerald-600 underline"
              >
                View Live Instagram Post ({previewPost.platform_post_id}) <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>
        </div>
      )}

      {/* Owner Live Authorization Modal */}
      {liveModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-700 rounded-xl max-w-md w-full p-5 space-y-3">
            <h3 className="text-sm font-semibold">Authorize Live Organic Instagram Publishing</h3>
            <p className="text-xs text-slate-500">
              Live publishing also requires server env gates (<code className="font-mono">DRY_RUN=false</code>, <code className="font-mono">ALLOW_LIVE_PUBLISHING=true</code>, <code className="font-mono">ENABLE_SCHEDULED_LIVE_PUBLISHING=true</code>, <code className="font-mono">AUTOMATION_ENABLED=true</code>).
              Type <code className="font-mono font-semibold">ENABLE LIVE ORGANIC</code> to confirm.
            </p>
            <input
              type="text"
              value={livePhrase}
              onChange={(e) => setLivePhrase(e.target.value)}
              placeholder="ENABLE LIVE ORGANIC"
              className="w-full px-3 py-2 text-xs font-mono rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setLiveModalOpen(false);
                  setLivePhrase('');
                }}
                className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busy === 'authorize' || livePhrase.trim().toUpperCase() !== 'ENABLE LIVE ORGANIC'}
                onClick={handleAuthorizeLive}
                className="px-3 py-1.5 text-xs rounded-lg bg-amber-600 text-white font-medium disabled:opacity-50"
              >
                {busy === 'authorize' ? 'Authorizing...' : 'Confirm Authorization'}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

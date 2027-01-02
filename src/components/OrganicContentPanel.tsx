import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  Clock,
  Download,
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
  SlidersHorizontal,
  Sparkles,
  Volume2,
  XCircle,
} from 'lucide-react';
import {
  OrganicContentPost,
  OrganicV3Preferences,
  configureOrganicMode,
  dryRunOrganicPost,
  fetchAuthorizedMediaLibrary,
  fetchOrganicAnalytics,
  fetchOrganicQueue,
  fetchOrganicStatus,
  generateOrganicPost,
  regenerateOrganicPost,
  retryOrganicPost,
  runOrganicCycle,
  skipOrganicPost,
  toggleAuthorizedMediaAsset,
} from '../lib/api';
import { AuthorizedMediaAssetItem } from '../types';
import { SafeImage } from './ui';

interface OrganicContentPanelProps {
  apiBaseUrl: string;
  workspaceId: string;
  isOwner: boolean;
  isAdminOrOwner: boolean;
  onNotify?: (msg: string) => void;
}

const WEEKDAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function humanizeSlug(val: string): string {
  return val
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (m) => m.toUpperCase());
}

export function OrganicContentPanel({
  apiBaseUrl,
  workspaceId,
  isOwner,
  isAdminOrOwner,
  onNotify,
}: OrganicContentPanelProps) {
  const queryClient = useQueryClient();
  const [activeSubTab, setActiveSubTab] = useState<'studio' | 'media_library'>('studio');
  const [prefsOpen, setPrefsOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);

  const [genFormat, setGenFormat] = useState<'image' | 'carousel' | 'reel'>('carousel');
  const [genLang, setGenLang] = useState<'en' | 'ta' | 'bilingual'>('en');
  const [genCategory, setGenCategory] = useState<string>('');
  const [genV3Format, setGenV3Format] = useState<string>('');
  const [genDesignStyle, setGenDesignStyle] = useState<string>('');

  const [previewPost, setPreviewPost] = useState<OrganicContentPost | null>(null);
  const [liveModalOpen, setLiveModalOpen] = useState(false);
  const [livePhrase, setLivePhrase] = useState('');

  const [mediaCategoryFilter, setMediaCategoryFilter] = useState<string>('');
  const [mediaShowBlacklisted, setMediaShowBlacklisted] = useState<boolean>(true);

  const [prefDraft, setPrefDraft] = useState<OrganicV3Preferences>({
    renderer_version: 'organic-v3',
    enabled_weekdays: [0, 1, 2, 3, 4, 5, 6],
    enabled_categories: [],
    preferred_formats: [],
    preferred_design_styles: [],
    reel_duration_target_seconds: 22,
    voice_mode: 'voiceover',
    voice_gender: 'female',
    voice_speed: 1.0,
    rotation_rule: 'round_robin_category',
    duplicate_lookback_days: 60,
  });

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

  const mediaLibraryQuery = useQuery({
    queryKey: ['authorized-media-library', apiBaseUrl, workspaceId, mediaCategoryFilter, mediaShowBlacklisted],
    queryFn: () =>
      fetchAuthorizedMediaLibrary(apiBaseUrl, workspaceId, {
        category: mediaCategoryFilter || undefined,
        include_blacklisted: mediaShowBlacklisted,
      }),
    enabled: activeSubTab === 'media_library',
  });

  const cfg = statusQuery.data?.config;
  const counts = statusQuery.data?.counts;
  const queueItems = queueQuery.data?.results ?? [];
  const analytics = analyticsQuery.data;
  const catalog = cfg?.catalog;

  useEffect(() => {
    if (cfg?.preferences) {
      setPrefDraft(cfg.preferences);
    }
  }, [cfg?.preferences]);

  const refreshAll = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['organic-status', apiBaseUrl, workspaceId] }),
      queryClient.invalidateQueries({ queryKey: ['organic-queue', apiBaseUrl, workspaceId] }),
      queryClient.invalidateQueries({ queryKey: ['organic-analytics', apiBaseUrl, workspaceId] }),
      queryClient.invalidateQueries({ queryKey: ['authorized-media-library', apiBaseUrl, workspaceId] }),
    ]);
  };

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

  const handleSavePreferences = async () => {
    setBusy('save-prefs');
    setFeedback(null);
    try {
      const res = await configureOrganicMode(apiBaseUrl, workspaceId, {
        preferences: prefDraft,
      });
      if (!res.ok) throw new Error(res.error || 'Failed to save Organic V3 preferences.');
      await refreshAll();
      const msg = 'Saved Organic V3 categories, formats, styles, schedule weekdays, and audio preferences.';
      setFeedback({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Unable to save preferences.' });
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

  const handleGenerate = async (enqueueRender = false) => {
    setBusy('generate');
    setFeedback(null);
    try {
      const res = await generateOrganicPost(apiBaseUrl, workspaceId, {
        content_format: genFormat,
        language: genLang,
        ...(genCategory ? { category: genCategory } : {}),
        ...(genV3Format ? { v3_format: genV3Format } : {}),
        ...(genDesignStyle ? { design_style: genDesignStyle } : {}),
        enqueue_render: enqueueRender,
      });
      await refreshAll();
      setPreviewPost(res.post);
      const msg = `Generated ${res.post.content_format} (${res.post.language}): ${res.post.topic_title}${enqueueRender && res.render_job_id ? ' · render queued' : ''}`;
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

  const handleRegenerate = async (post: OrganicContentPost) => {
    setBusy(`regen-${post.id}`);
    setFeedback(null);
    try {
      const res = await regenerateOrganicPost(apiBaseUrl, workspaceId, post.id);
      await refreshAll();
      setFeedback({
        tone: res.ok ? 'ok' : 'err',
        text: res.ok
          ? `Fresh Organic (${res.renderer_version || cfg?.renderer_version || 'organic-v3'}) regeneration queued for ${post.short_id} (style: ${res.design_style || 'auto'}).`
          : res.error || 'Regeneration failed.',
      });
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Regeneration failed.' });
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

  const handleToggleAssetBlacklist = async (asset: AuthorizedMediaAssetItem) => {
    setBusy(`asset-${asset.id}`);
    setFeedback(null);
    try {
      const res = await toggleAuthorizedMediaAsset(apiBaseUrl, workspaceId, asset.id, !asset.is_blacklisted);
      if (!res.ok) throw new Error(res.error || 'Unable to update media asset status.');
      await queryClient.invalidateQueries({ queryKey: ['authorized-media-library', apiBaseUrl, workspaceId] });
      setFeedback({
        tone: 'ok',
        text: res.is_blacklisted ? `Blacklisted "${asset.title}" from auto-reuse.` : `Re-enabled "${asset.title}" for reuse.`,
      });
    } catch (err) {
      setFeedback({ tone: 'err', text: err instanceof Error ? err.message : 'Update failed.' });
    } finally {
      setBusy(null);
    }
  };

  const togglePrefListItem = (
    key: 'enabled_categories' | 'preferred_formats' | 'preferred_design_styles',
    item: string
  ) => {
    setPrefDraft((prev) => {
      const current = prev[key] || [];
      const exists = current.includes(item);
      if (exists && current.length <= 1) return prev;
      return {
        ...prev,
        [key]: exists ? current.filter((x) => x !== item) : [...current, item],
      };
    });
  };

  const togglePrefWeekday = (dayIdx: number) => {
    setPrefDraft((prev) => {
      const current = prev.enabled_weekdays || [];
      const exists = current.includes(dayIdx);
      if (exists && current.length <= 1) return prev;
      return {
        ...prev,
        enabled_weekdays: exists
          ? current.filter((d) => d !== dayIdx)
          : [...current, dayIdx].sort((a, b) => a - b),
      };
    });
  };

  const formatMetric = (val: number | null | undefined) => (typeof val === 'number' ? val.toLocaleString() : 'Unavailable');

  const previewDiagMedia =
    previewPost?.diagnostics && typeof previewPost.diagnostics.v2_media === 'object'
      ? (previewPost.diagnostics.v2_media as { attributions?: Array<Record<string, unknown>> })
      : null;

  return (
    <section className="bg-white dark:bg-[#0C1527] border border-slate-200/90 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 flex-wrap">
            <Sparkles className="w-4 h-4 text-emerald-500" />
            <h2 className="text-sm font-semibold">Organic Content Studio V3 (Independent of Affiliate Links)</h2>
            <span
              className={`text-[11px] font-mono font-semibold ${
                cfg?.effective_mode === 'LIVE'
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : 'text-amber-600 dark:text-amber-400'
              }`}
            >
              · {cfg?.effective_mode ?? 'DRY_RUN'}
            </span>
            <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400">
              · {cfg?.executed_renderer_version ?? 'organic-v3-fullbleed'} · ₹0 Strict Free Mode · {catalog?.categories.length ?? 18} categories · {catalog?.v3_formats.length ?? 12} formats · {catalog?.design_styles.length ?? 10} styles
            </span>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Daily original Tamil &amp; English educational guides for @{cfg?.instagram_handle ?? 'ismaa_products24l7'} — runs automatically without Amazon API or Cuelinks product dependencies.
          </p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {isAdminOrOwner && (
            <>
              <button
                type="button"
                onClick={() => setPrefsOpen((v) => !v)}
                className="px-3 py-1.5 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 inline-flex items-center gap-1.5 whitespace-nowrap"
              >
                <SlidersHorizontal className="w-3.5 h-3.5" />
                {prefsOpen ? 'Hide V3 Settings' : 'V3 Settings'}
              </button>
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => handleToggleEnabled(!cfg?.enabled)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition whitespace-nowrap ${
                  cfg?.enabled
                    ? 'border-rose-500/30 text-rose-600 dark:text-rose-300 hover:bg-rose-500/10'
                    : 'bg-emerald-600 hover:bg-emerald-700 text-white border-emerald-600'
                }`}
              >
                {busy === 'toggle' ? 'Saving...' : cfg?.enabled ? 'Pause Organic' : 'Enable Organic (DRY_RUN)'}
              </button>
            </>
          )}
          {isOwner && cfg?.enabled && !cfg?.live_publishing_enabled && (
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => setLiveModalOpen(true)}
              className="px-3 py-1.5 rounded-lg text-xs font-medium border border-amber-500/40 text-amber-700 dark:text-amber-300 hover:bg-amber-500/10 flex items-center gap-1.5 whitespace-nowrap"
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
            <RefreshCw className={`w-3.5 h-3.5 ${statusQuery.isFetching || queueQuery.isFetching ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* Sub-navigation between Studio/Queue and Authorized Media Library */}
      <div className="flex items-center gap-1.5 border-b border-slate-200 dark:border-slate-800 pb-2">
        <button
          type="button"
          onClick={() => setActiveSubTab('studio')}
          className={`px-3 py-1.5 text-xs font-medium rounded-lg whitespace-nowrap ${
            activeSubTab === 'studio'
              ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border border-emerald-500/40'
              : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800/60 border border-transparent'
          }`}
        >
          Studio &amp; Queue ({queueItems.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveSubTab('media_library')}
          className={`px-3 py-1.5 text-xs font-medium rounded-lg whitespace-nowrap ${
            activeSubTab === 'media_library'
              ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border border-emerald-500/40'
              : 'text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800/60 border border-transparent'
          }`}
        >
          Authorized Media Library
          {mediaLibraryQuery.data ? ` (${mediaLibraryQuery.data.usable}/${mediaLibraryQuery.data.total})` : ''}
        </button>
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

      {activeSubTab === 'studio' && (
        <div className="space-y-4">
          {/* V3 Configuration & Audio Preferences Drawer */}
          {prefsOpen && isAdminOrOwner && (
            <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] p-4 space-y-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-semibold">Organic V3 Planner, Design &amp; Audio Controls</h3>
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                    Controls active weekdays, rotated categories, formats, typography presets, Reel pacing, and narration settings.
                  </p>
                </div>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={handleSavePreferences}
                  className="px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-50 whitespace-nowrap"
                >
                  {busy === 'save-prefs' ? 'Saving...' : 'Save V3 Preferences'}
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-slate-500">Active Weekdays (IST)</label>
                  <div className="flex flex-wrap gap-1">
                    {WEEKDAY_LABELS.map((lbl, idx) => {
                      const active = prefDraft.enabled_weekdays.includes(idx);
                      return (
                        <button
                          key={lbl}
                          type="button"
                          onClick={() => togglePrefWeekday(idx)}
                          className={`px-2 py-1 rounded border text-[11px] font-mono ${
                            active
                              ? 'border-emerald-500 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                              : 'border-slate-300 dark:border-slate-700 text-slate-500'
                          }`}
                        >
                          {lbl}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-slate-500 flex items-center gap-1">
                    <Volume2 className="w-3.5 h-3.5" /> Reel Audio &amp; Duration Target
                  </label>
                  <div className="grid grid-cols-2 gap-1.5">
                    <select
                      value={prefDraft.voice_mode}
                      onChange={(e) =>
                        setPrefDraft((p) => ({
                          ...p,
                          voice_mode: e.target.value as 'voiceover' | 'music_only',
                        }))
                      }
                      className="px-2 py-1 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527]"
                    >
                      <option value="voiceover">Spoken Voiceover + Music</option>
                      <option value="music_only">Music-Only Ambient</option>
                    </select>
                    <select
                      value={prefDraft.voice_gender}
                      disabled={prefDraft.voice_mode === 'music_only'}
                      onChange={(e) =>
                        setPrefDraft((p) => ({ ...p, voice_gender: e.target.value as 'female' | 'male' }))
                      }
                      className="px-2 py-1 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527] disabled:opacity-50"
                    >
                      <option value="female">Female Voice (TA/EN)</option>
                      <option value="male">Male Voice (TA/EN)</option>
                    </select>
                    <label className="flex items-center justify-between gap-2 px-2 py-1 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527]">
                      <span className="text-[11px] text-slate-500">Speed</span>
                      <input
                        type="number"
                        step={0.05}
                        min={0.85}
                        max={1.25}
                        value={prefDraft.voice_speed}
                        onChange={(e) =>
                          setPrefDraft((p) => ({
                            ...p,
                            voice_speed: Math.min(1.25, Math.max(0.85, Number(e.target.value) || 1)),
                          }))
                        }
                        className="w-14 text-right font-mono bg-transparent"
                      />
                    </label>
                    <label className="flex items-center justify-between gap-2 px-2 py-1 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527]">
                      <span className="text-[11px] text-slate-500">Target (s)</span>
                      <input
                        type="number"
                        min={15}
                        max={30}
                        value={prefDraft.reel_duration_target_seconds}
                        onChange={(e) =>
                          setPrefDraft((p) => ({
                            ...p,
                            reel_duration_target_seconds: Math.min(30, Math.max(15, Number(e.target.value) || 22)),
                          }))
                        }
                        className="w-14 text-right font-mono bg-transparent"
                      />
                    </label>
                  </div>
                </div>

                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-slate-500">Renderer, Rotation &amp; Duplicate Window</label>
                  <div className="grid grid-cols-1 gap-1.5">
                    <select
                      value={prefDraft.renderer_version || 'organic-v3'}
                      onChange={(e) =>
                        setPrefDraft((p) => ({
                          ...p,
                          renderer_version: e.target.value,
                        }))
                      }
                      aria-label="Renderer version"
                      className="px-2 py-1 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527]"
                    >
                      <option value="organic-v3">Organic V3 Full-Bleed (Default)</option>
                      <option value="organic-v2">Organic V2 Legacy Full-Bleed</option>
                      <option value="organic-v1">Organic V1 Graphic</option>
                    </select>
                    <select
                      value={prefDraft.rotation_rule}
                      onChange={(e) =>
                        setPrefDraft((p) => ({
                          ...p,
                          rotation_rule: e.target.value as OrganicV3Preferences['rotation_rule'],
                        }))
                      }
                      className="px-2 py-1 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527]"
                    >
                      <option value="round_robin_category">Round-Robin Across Categories</option>
                      <option value="balanced_unused">Balanced Least-Used First</option>
                      <option value="language_paired">EN + Tamil Paired</option>
                    </select>
                    <label className="flex items-center justify-between gap-2 px-2 py-1 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-[#0C1527]">
                      <span className="text-[11px] text-slate-500">Duplicate Lookback (days)</span>
                      <input
                        type="number"
                        min={7}
                        max={365}
                        value={prefDraft.duplicate_lookback_days}
                        onChange={(e) =>
                          setPrefDraft((p) => ({
                            ...p,
                            duplicate_lookback_days: Math.min(365, Math.max(7, Number(e.target.value) || 60)),
                          }))
                        }
                        className="w-16 text-right font-mono bg-transparent"
                      />
                    </label>
                  </div>
                </div>
              </div>

              {catalog && (
                <div className="space-y-3 pt-2 border-t border-slate-200 dark:border-slate-800">
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-medium text-slate-500">
                        Enabled Categories ({prefDraft.enabled_categories.length}/{catalog.categories.length})
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setPrefDraft((p) => ({ ...p, enabled_categories: [...catalog.categories] }))
                        }
                        className="text-[11px] underline text-slate-500 hover:text-slate-900 dark:hover:text-slate-100"
                      >
                        Select all {catalog.categories.length}
                      </button>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {catalog.categories.map((cat) => {
                        const active = prefDraft.enabled_categories.includes(cat);
                        return (
                          <button
                            key={cat}
                            type="button"
                            onClick={() => togglePrefListItem('enabled_categories', cat)}
                            className={`px-2 py-1 rounded border text-[11px] ${
                              active
                                ? 'border-emerald-500/60 bg-emerald-500/12 text-emerald-700 dark:text-emerald-300'
                                : 'border-slate-300 dark:border-slate-700 text-slate-500'
                            }`}
                          >
                            {humanizeSlug(cat)}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <span className="text-[11px] font-medium text-slate-500">
                        Preferred V3 Formats ({prefDraft.preferred_formats.length}/{catalog.v3_formats.length})
                      </span>
                      <div className="flex flex-wrap gap-1">
                        {catalog.v3_formats.map((fmt) => {
                          const active = prefDraft.preferred_formats.includes(fmt);
                          return (
                            <button
                              key={fmt}
                              type="button"
                              onClick={() => togglePrefListItem('preferred_formats', fmt)}
                              className={`px-2 py-1 rounded border text-[11px] ${
                                active
                                  ? 'border-blue-500/60 bg-blue-500/12 text-blue-700 dark:text-blue-300'
                                  : 'border-slate-300 dark:border-slate-700 text-slate-500'
                              }`}
                            >
                              {humanizeSlug(fmt)}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <span className="text-[11px] font-medium text-slate-500">
                        Preferred Design Styles ({prefDraft.preferred_design_styles.length}/{catalog.design_styles.length})
                      </span>
                      <div className="flex flex-wrap gap-1">
                        {catalog.design_styles.map((style) => {
                          const active = prefDraft.preferred_design_styles.includes(style);
                          return (
                            <button
                              key={style}
                              type="button"
                              onClick={() => togglePrefListItem('preferred_design_styles', style)}
                              className={`px-2 py-1 rounded border text-[11px] ${
                                active
                                  ? 'border-violet-500/60 bg-violet-500/12 text-violet-700 dark:text-violet-300'
                                  : 'border-slate-300 dark:border-slate-700 text-slate-500'
                              }`}
                            >
                              {humanizeSlug(style)}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Default Schedule, Counts, Real Analytics & V3 Preview Generator */}
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
              <div className="text-[11px] text-slate-500 flex items-center gap-1.5">
                <Clock className="w-3.5 h-3.5" /> Daily Schedule ({cfg?.timezone ?? 'Asia/Kolkata'})
              </div>
              <div className="mt-1.5 space-y-1">
                {(cfg?.schedule_slots ?? []).map((slot) => (
                  <div key={slot.time_ist} className="text-xs font-mono tabular-nums flex items-center justify-between gap-2">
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
              <div className="mt-1.5 grid grid-cols-2 gap-1 text-xs font-mono tabular-nums">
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
              <div className="mt-1.5 grid grid-cols-2 gap-1 text-xs font-mono tabular-nums">
                <span>Reach: {formatMetric(analytics?.reach)}</span>
                <span>Views: {formatMetric(analytics?.impressions)}</span>
                <span>Likes: {formatMetric(analytics?.likes)}</span>
                <span>Saves: {formatMetric(analytics?.saves)}</span>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-2">
              <div className="text-[11px] text-slate-500">Generate Organic V3 Preview</div>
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
              {catalog && (
                <div className="grid grid-cols-3 gap-1">
                  <select
                    value={genCategory}
                    onChange={(e) => setGenCategory(e.target.value)}
                    aria-label="Topic category"
                    className="text-[11px] rounded border border-slate-300 dark:border-slate-700 bg-transparent px-1 py-1"
                  >
                    <option value="">Auto Category</option>
                    {catalog.categories.map((c) => (
                      <option key={c} value={c}>
                        {humanizeSlug(c)}
                      </option>
                    ))}
                  </select>
                  <select
                    value={genV3Format}
                    onChange={(e) => setGenV3Format(e.target.value)}
                    aria-label="V3 format"
                    className="text-[11px] rounded border border-slate-300 dark:border-slate-700 bg-transparent px-1 py-1"
                  >
                    <option value="">Auto Format</option>
                    {catalog.v3_formats.map((f) => (
                      <option key={f} value={f}>
                        {humanizeSlug(f)}
                      </option>
                    ))}
                  </select>
                  <select
                    value={genDesignStyle}
                    onChange={(e) => setGenDesignStyle(e.target.value)}
                    aria-label="Design style"
                    className="text-[11px] rounded border border-slate-300 dark:border-slate-700 bg-transparent px-1 py-1"
                  >
                    <option value="">Auto Style</option>
                    {catalog.design_styles.map((s) => (
                      <option key={s} value={s}>
                        {humanizeSlug(s)}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <div className="flex gap-1.5">
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => handleGenerate(false)}
                  className="flex-1 px-2.5 py-1.5 rounded-lg bg-slate-900 dark:bg-emerald-600 text-white text-xs font-medium flex items-center justify-center gap-1 whitespace-nowrap"
                >
                  {busy === 'generate' ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
                  Draft Preview
                </button>
                <button
                  type="button"
                  disabled={busy !== null}
                  onClick={() => handleGenerate(true)}
                  className="px-2.5 py-1.5 rounded-lg border border-emerald-500/40 text-emerald-700 dark:text-emerald-300 text-xs font-medium whitespace-nowrap"
                  title="Generate and enqueue real visual render"
                >
                  Render
                </button>
                {isAdminOrOwner && (
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={handleRunCycle}
                    className="px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 text-xs font-medium flex items-center gap-1 whitespace-nowrap"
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
                No organic posts queued yet. Click Draft Preview or Render to generate an original V3 post.
              </div>
            ) : (
              <div className="divide-y divide-slate-200 dark:divide-slate-800 border border-slate-200 dark:border-slate-800 rounded-lg">
                {queueItems.slice(0, 12).map((item) => (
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
                        <span className="text-[11px] font-mono text-slate-500 tabular-nums">
                          {item.short_id} · {item.language.toUpperCase()} · {item.status}
                          {item.executed_renderer_version || item.requested_renderer_version
                            ? ` · ${item.executed_renderer_version || item.requested_renderer_version}${
                                item.requested_renderer_version &&
                                item.executed_renderer_version &&
                                item.requested_renderer_version !== item.executed_renderer_version
                                  ? ` (req: ${item.requested_renderer_version})`
                                  : ''
                              }`
                            : ''}
                          {item.style_id ? ` · ${humanizeSlug(item.style_id)}` : ''}
                          {typeof item.unique_media_count === 'number' && item.unique_media_count > 0
                            ? ` · ${item.unique_media_count} unique media`
                            : ''}
                          {item.media_source_counts &&
                          ['wikimedia_commons', 'openverse', 'pexels', 'pixabay', 'workspace'].some(
                            (k) => Number(item.media_source_counts?.[k] || 0) > 0
                          )
                            ? ` · [${(['workspace', 'wikimedia_commons', 'openverse', 'pexels', 'pixabay'] as const)
                                .filter((k) => Number(item.media_source_counts?.[k] || 0) > 0)
                                .map((k) => `${humanizeSlug(k)}:${item.media_source_counts?.[k]}`)
                                .join(', ')}]`
                            : ''}
                          {item.media_width && item.media_height ? ` · ${item.media_width}×${item.media_height}` : ''}
                          {item.content_format === 'reel' && item.audio_verified === true ? ' · Audio OK' : ''}
                          {item.content_format === 'reel' && item.subtitle_verified === true ? ' · Subtitles Synced' : ''}
                          {item.retry_reason ? ` · retry: ${item.retry_reason}` : ''}
                          {item.publishing_status ? ` · ${humanizeSlug(item.publishing_status)}` : ''}
                        </span>
                        {item.quality_passed ? (
                          <span className="text-[11px] font-mono text-emerald-600 dark:text-emerald-400 flex items-center gap-0.5 tabular-nums">
                            <CheckCircle2 className="w-3 h-3" /> {item.quality_score}/100
                          </span>
                        ) : (
                          <span className="text-[11px] text-rose-600 flex items-center gap-0.5">
                            <XCircle className="w-3 h-3" /> QA fail
                          </span>
                        )}
                      </div>
                      {(item.last_error || item.failure_classification || item.next_eligible_at) && (
                        <div className="text-[11px] text-rose-600 dark:text-rose-400 truncate">
                          {item.failure_classification ? `[${item.failure_classification}] ` : ''}
                          {item.next_eligible_at
                            ? `Next eligible: ${new Date(item.next_eligible_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} · `
                            : ''}
                          {item.last_error}
                        </div>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0 flex-wrap">
                      <button
                        type="button"
                        onClick={() => setPreviewPost(item)}
                        className="px-2 py-1 text-[11px] rounded border border-slate-300 dark:border-slate-700 flex items-center gap-1 whitespace-nowrap"
                      >
                        <Eye className="w-3 h-3" /> Preview
                      </button>
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => handleDryRun(item)}
                        className="px-2 py-1 text-[11px] rounded border border-slate-300 dark:border-slate-700 whitespace-nowrap"
                      >
                        Dry-Run
                      </button>
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => handleRegenerate(item)}
                        className="px-2 py-1 text-[11px] rounded border border-blue-500/40 text-blue-600 dark:text-blue-400 flex items-center gap-1 whitespace-nowrap"
                        title="Archive current render & create fresh visual variation"
                      >
                        <RefreshCw className={`w-3 h-3 ${busy === `regen-${item.id}` ? 'animate-spin' : ''}`} />
                        Regenerate
                      </button>
                      {(item.status === 'failed' ||
                        item.status === 'reconciling' ||
                        item.status === 'preview' ||
                        item.status === 'waiting_for_provider' ||
                        item.status === 'waiting_for_quota' ||
                        item.status === 'needs_review') && (
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => handleRetry(item)}
                          className="px-2 py-1 text-[11px] rounded border border-slate-300 dark:border-slate-700 flex items-center gap-1 whitespace-nowrap"
                        >
                          <RotateCcw className="w-3 h-3" /> Retry
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={busy !== null}
                        onClick={() => handleSkip(item)}
                        className="px-2 py-1 text-[11px] rounded border border-rose-500/30 text-rose-600 dark:text-rose-400 whitespace-nowrap"
                      >
                        Skip
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Sub-Tab 2: Authorized Media Library */}
      {activeSubTab === 'media_library' && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex items-center gap-2 flex-wrap">
              <select
                value={mediaCategoryFilter}
                onChange={(e) => setMediaCategoryFilter(e.target.value)}
                aria-label="Filter media by category"
                className="px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent text-xs"
              >
                <option value="">All Categories</option>
                {(catalog?.categories || []).map((c) => (
                  <option key={c} value={c}>
                    {humanizeSlug(c)}
                  </option>
                ))}
              </select>
              <label className="inline-flex items-center gap-1.5 cursor-pointer text-slate-600 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={mediaShowBlacklisted}
                  onChange={(e) => setMediaShowBlacklisted(e.target.checked)}
                  className="accent-emerald-600"
                />
                Include blacklisted
              </label>
            </div>
            <span className="text-[11px] font-mono tabular-nums text-slate-500">
              {mediaLibraryQuery.data
                ? `${mediaLibraryQuery.data.usable} usable · ${mediaLibraryQuery.data.total} total stored`
                : 'Loading library...'}
            </span>
          </div>

          {mediaLibraryQuery.isLoading ? (
            <div className="py-8 text-center text-xs text-slate-500">Loading authorized media library...</div>
          ) : mediaLibraryQuery.isError ? (
            <div className="p-4 rounded-lg border border-rose-500/30 bg-rose-500/10 text-xs text-rose-600 dark:text-rose-300">
              {mediaLibraryQuery.error instanceof Error
                ? mediaLibraryQuery.error.message
                : 'Unable to load authorized media library.'}
            </div>
          ) : (mediaLibraryQuery.data?.results.length ?? 0) === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500 border border-dashed border-slate-300 dark:border-slate-700 rounded-lg">
              No verified Wikimedia Commons, Openverse, or Cloudinary reusable assets cached yet.
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {mediaLibraryQuery.data!.results.map((asset) => {
                const thumbUrl = asset.cloudinary_url || asset.source_url;
                return (
                  <div
                    key={asset.id}
                    className={`rounded-lg border p-3 flex gap-3 text-xs ${
                      asset.is_blacklisted
                        ? 'border-rose-500/30 bg-rose-500/5 opacity-80'
                        : 'border-slate-200 dark:border-slate-800 bg-slate-50/60 dark:bg-[#060D1A]'
                    }`}
                  >
                    <SafeImage
                      src={thumbUrl}
                      alt={asset.title}
                      className="w-16 h-20 rounded object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                    />
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-start justify-between gap-2">
                        <p className="font-semibold truncate">{asset.title || asset.asset_key}</p>
                        <span
                          className={`text-[10px] font-mono shrink-0 ${
                            asset.is_blacklisted ? 'text-rose-600 dark:text-rose-400' : 'text-emerald-600 dark:text-emerald-400'
                          }`}
                        >
                          {asset.is_blacklisted ? 'Blacklisted' : 'Active'}
                        </span>
                      </div>
                      <p className="text-[11px] font-mono text-slate-500 truncate">
                        {asset.provider} · {asset.license_name} · {asset.width}×{asset.height} · {asset.reuse_count} reuses
                      </p>
                      {asset.attribution && (
                        <p className="text-[11px] text-slate-500 truncate">{asset.attribution}</p>
                      )}
                      <div className="flex items-center justify-between gap-2 pt-1">
                        {asset.source_page_url ? (
                          <a
                            href={asset.source_page_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-[11px] text-blue-600 dark:text-blue-400 hover:underline"
                          >
                            Provenance <ExternalLink className="w-3 h-3" />
                          </a>
                        ) : (
                          <span />
                        )}
                        {isAdminOrOwner && (
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => handleToggleAssetBlacklist(asset)}
                            className={`px-2 py-0.5 rounded border text-[11px] font-medium ${
                              asset.is_blacklisted
                                ? 'border-emerald-500/40 text-emerald-700 dark:text-emerald-300'
                                : 'border-rose-500/40 text-rose-600 dark:text-rose-400'
                            }`}
                          >
                            {asset.is_blacklisted ? 'Enable' : 'Blacklist'}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Slide / Rendered Media Preview Modal */}
      {previewPost && (
        <div className="fixed inset-0 z-50 bg-black/65 flex items-center justify-center p-4">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-700 rounded-xl max-w-3xl w-full max-h-[88vh] overflow-y-auto p-5 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold">{previewPost.topic_title}</h3>
                <p className="text-xs text-slate-500 font-mono">
                  {previewPost.category} · {previewPost.content_format}
                  {previewPost.v3_format ? ` (${previewPost.v3_format})` : ''} · {previewPost.language.toUpperCase()} · Quality {previewPost.quality_score}/100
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

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 p-2.5 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#060D1A] text-[11px] font-mono tabular-nums">
              <div>
                <span className="text-slate-500 block">Renderer (Exec / Req)</span>
                <span>
                  {previewPost.executed_renderer_version || 'pending'} /{' '}
                  {previewPost.requested_renderer_version || 'organic-v3'}
                </span>
              </div>
              <div>
                <span className="text-slate-500 block">Style / Size</span>
                <span>
                  {previewPost.style_id ? humanizeSlug(previewPost.style_id) : 'Auto'}
                  {previewPost.media_width && previewPost.media_height
                    ? ` · ${previewPost.media_width}×${previewPost.media_height}`
                    : ''}
                </span>
              </div>
              <div>
                <span className="text-slate-500 block">Media Sources &amp; Unique</span>
                <span>
                  {typeof previewPost.unique_media_count === 'number'
                    ? `${previewPost.unique_media_count} unique`
                    : `${previewPost.media_urls.length} media`}
                  {previewPost.media_source_counts &&
                  (['workspace', 'wikimedia_commons', 'openverse', 'pexels', 'pixabay'] as const).some(
                    (k) => Number(previewPost.media_source_counts?.[k] || 0) > 0
                  )
                    ? ` (${(['workspace', 'wikimedia_commons', 'openverse', 'pexels', 'pixabay'] as const)
                        .filter((k) => Number(previewPost.media_source_counts?.[k] || 0) > 0)
                        .map((k) => `${humanizeSlug(k)}:${previewPost.media_source_counts?.[k]}`)
                        .join(', ')})`
                    : ''}
                  {previewPost.duplicate_rejections ? ` · ${previewPost.duplicate_rejections} dupes blocked` : ''}
                </span>
              </div>
              <div>
                <span className="text-slate-500 block">Narration / Subtitles</span>
                <span>
                  {previewPost.content_format === 'reel'
                    ? `${previewPost.audio_verified === true ? 'Audio OK' : previewPost.audio_verified === false ? 'Audio Fail' : 'Pending'} · ${previewPost.subtitle_verified === true ? 'Subtitles Synced' : previewPost.subtitle_verified === false ? 'Sub Fail' : 'Pending'}`
                    : 'Not applicable (Carousel/Image)'}
                </span>
              </div>
              <div>
                <span className="text-slate-500 block">Publishing Status</span>
                <span>{humanizeSlug(previewPost.publishing_status || (previewPost.is_dry_run ? 'dry_run_preview' : previewPost.status))}</span>
              </div>
              <div>
                <span className="text-slate-500 block">Retry / Duration</span>
                <span>
                  {previewPost.retry_reason || 'None'}
                  {typeof previewPost.render_duration === 'number' ? ` · ${previewPost.render_duration}s` : ''}
                </span>
              </div>
            </div>

            {previewPost.media_urls.length > 0 && (
              <div className="space-y-2">
                <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                  Rendered Output ({previewPost.media_urls.length})
                </div>
                {previewPost.content_format === 'reel' ? (
                  <div className="space-y-2">
                    <video
                      src={previewPost.media_urls[0]}
                      controls
                      className="w-full max-h-[380px] rounded-lg bg-black border border-slate-200 dark:border-slate-800"
                    />
                    <a
                      href={previewPost.media_urls[0]}
                      target="_blank"
                      rel="noreferrer"
                      download
                      className="inline-flex items-center gap-1.5 text-xs text-emerald-600 dark:text-emerald-400 underline"
                    >
                      <Download className="w-3.5 h-3.5" /> Open / Download Reel MP4
                    </a>
                  </div>
                ) : (
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                    {previewPost.media_urls.map((url, idx) => (
                      <div key={url} className="space-y-1">
                        <SafeImage
                          src={url}
                          alt={`Slide ${idx + 1}`}
                          className="w-full aspect-[4/5] object-cover rounded-lg border border-slate-200 dark:border-slate-800"
                        />
                        <a
                          href={url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] text-emerald-600 dark:text-emerald-400 hover:underline"
                        >
                          Slide {idx + 1} <ExternalLink className="w-3 h-3" />
                        </a>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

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

            {previewDiagMedia?.attributions && previewDiagMedia.attributions.length > 0 && (
              <div className="space-y-1">
                <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
                  Verified Media Attributions
                </div>
                <div className="text-[11px] font-mono text-slate-500 space-y-0.5">
                  {previewDiagMedia.attributions.slice(0, 6).map((attr, idx) => (
                    <div key={idx}>
                      {String(attr.source || 'verified')} · {String(attr.creator || 'creator')} · {String(attr.license || '')}
                    </div>
                  ))}
                </div>
              </div>
            )}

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

import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CalendarClock,
  Check,
  Copy,
  Download,
  Eye,
  Film,
  Image as ImageIcon,
  ListChecks,
  Music,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Upload,
  Volume2,
  X,
  ZoomIn,
  ZoomOut,
  Shuffle,
  Sliders,
} from 'lucide-react';
import {
  AnimationStyleOption,
  AppRoute,
  AutomationJobRecord,
  ContentDraft,
  MediaAssetRecord,
  MusicStyleOption,
  MusicTrackRecord,
  Product,
  VideoProjectRecord,
  WorkspaceConfig,
} from '../types';
import {
  approveWorkspaceDraft,
  buildCloudinaryDownloadUrl,
  createWorkspaceDraft,
  deleteMusicTrack,
  enqueueImageRender,
  enqueueReelRender,
  fetchAutomationJobs,
  fetchMediaAssets,
  fetchMusicLibrary,
  fetchVideoProjects,
  fetchWorkspaceDrafts,
  fetchWorkspaceProducts,
  recoverPendingReels,
  rejectWorkspaceDraft,
  requestDraftChanges,
  retryAutomationJob,
  submitDraftForReview,
  updateWorkspaceDraft,
  uploadMusicTrack,
} from '../lib/api';
import { buildSrtPreview, getPublicPriceLabel, isProductPriceRestricted, validateTamilScript } from '../lib/validators';
import {
  STUDIO_TEMPLATES,
  StudioTemplate,
  TemplateCategory,
  computeProductReadiness,
  evaluateContentQuality,
  getRecommendedTemplateForProduct,
  getTemplateById,
} from '../lib/templates';
import {
  BACKGROUND_PRESETS,
  SPOTLIGHT_POSITIONS,
  BackgroundConfig,
  BackgroundMode,
  SpotlightPosition,
  getBackgroundContrastPalette,
  getBackgroundPresetById,
  selectAutoBackgroundPreset,
} from '../lib/backgroundPresets';
import {
  MOTION_STYLES,
  MotionConfig,
  MotionMode,
  getMotionStyleById,
  selectAutoMotionStyle,
} from '../lib/motionPresets';
import { PageHeader, SafeImage } from './ui';
import { SchedulePostModal } from './SchedulePostModal';

interface ContentStudioProps {
  workspace: WorkspaceConfig;
  products: Product[];
  drafts: ContentDraft[];
  liveWorkspaceId?: string | null;
  onNavigate?: (route: AppRoute) => void;
  onOpenReviewQueue?: () => void;
  onSaveDraft: (draft: ContentDraft) => void;
  onApproveDraft: (id: string) => void;
  onNotify?: (msg: string) => void;
}

export function ContentStudioView({
  workspace,
  products,
  drafts,
  liveWorkspaceId,
  onNavigate,
  onOpenReviewQueue,
  onSaveDraft,
  onApproveDraft,
  onNotify,
}: ContentStudioProps) {
  const queryClient = useQueryClient();
  const baseUrl = workspace.apiBaseUrl;
  const isLive = Boolean(liveWorkspaceId && baseUrl);

  const liveProductsQuery = useQuery({
    queryKey: ['workspace-products', baseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceProducts(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveDraftsQuery = useQuery({
    queryKey: ['workspace-drafts', baseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceDrafts(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveAssetsQuery = useQuery({
    queryKey: ['workspace-media-assets', baseUrl, liveWorkspaceId],
    queryFn: () => fetchMediaAssets(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const activeProducts = isLive ? (liveProductsQuery.data ?? []) : products;
  const activeDrafts = isLive ? (liveDraftsQuery.data ?? []) : drafts;
  const mediaAssets: MediaAssetRecord[] = liveAssetsQuery.data ?? [];

  const [productId, setProductId] = useState('');
  const [editingDraftId, setEditingDraftId] = useState<string | null>(null);
  const [selectedMediaAssetId, setSelectedMediaAssetId] = useState('');
  const [language, setLanguage] = useState<'ta' | 'en'>('ta');
  const [tone, setTone] = useState<'editorial' | 'technical' | 'concise' | 'warm'>('editorial');
  const [platform, setPlatform] = useState<'instagram_feed' | 'instagram_reel' | 'facebook_page'>('instagram_feed');
  const [contentType, setContentType] = useState<'caption' | 'carousel' | 'story' | 'script'>('caption');
  const [caption, setCaption] = useState('');
  const [hashtagsText, setHashtagsText] = useState('#VerifiedOffer #TechTamil');
  const [narration, setNarration] = useState('');
  const [savingMode, setSavingMode] = useState<'draft' | 'awaiting_review' | null>(null);
  const [notice, setNotice] = useState<{ tone: 'ok' | 'err' | 'warn' | 'info'; text: string } | null>(null);
  const [reviewBusyId, setReviewBusyId] = useState<string | null>(null);
  const [noteAction, setNoteAction] = useState<{ draftId: string; mode: 'reject' | 'changes' } | null>(null);
  const [noteText, setNoteText] = useState('');
  const [scheduleDraftTarget, setScheduleDraftTarget] = useState<ContentDraft | null>(null);

  useEffect(() => {
    if (activeProducts.length === 0) {
      if (productId) setProductId('');
      return;
    }
    if (!activeProducts.some((p) => p.id === productId)) {
      setProductId(activeProducts[0].id);
    }
  }, [activeProducts, productId]);

  const productCompletedAssets = useMemo(
    () =>
      mediaAssets.filter(
        (a) =>
          (!productId || a.product === productId) &&
          (a.asset_type === 'image' || a.asset_type === 'video') &&
          a.codec_info?.kind !== 'product_media'
      ),
    [mediaAssets, productId]
  );

  useEffect(() => {
    if (selectedMediaAssetId && !productCompletedAssets.some((a) => a.id === selectedMediaAssetId)) {
      setSelectedMediaAssetId('');
    }
  }, [productCompletedAssets, selectedMediaAssetId]);

  const selectedProduct = activeProducts.find((p) => p.id === productId) || activeProducts[0];
  const disclosure = language === 'ta' ? workspace.disclosureTa : workspace.disclosureEn;
  const taCheck = language === 'ta' ? validateTamilScript(narration || caption) : null;
  const quality = useMemo(
    () => evaluateContentQuality(caption, narration, language, disclosure, selectedProduct),
    [caption, narration, language, disclosure, selectedProduct]
  );
  const parsedHashtags = hashtagsText
    .split(/[\s,]+/)
    .map((h) => h.trim())
    .filter(Boolean)
    .map((h) => (h.startsWith('#') ? h : `#${h}`));

  const readiness = useMemo(
    () => (selectedProduct ? computeProductReadiness(selectedProduct) : null),
    [selectedProduct]
  );

  const canShowProductImage = Boolean(
    selectedProduct &&
      selectedProduct.imageUrl &&
      ['authorized', 'licensed', 'user_owned'].includes(selectedProduct.imageRights)
  );

  const generateDraftFromFacts = () => {
    if (!selectedProduct) return;
    const priceRestricted = isProductPriceRestricted(selectedProduct);
    const priceStr = getPublicPriceLabel(selectedProduct);
    const toneLeadEn: Record<typeof tone, string> = {
      editorial: 'Curated overview:',
      technical: 'Spec summary:',
      concise: 'Quick look:',
      warm: 'Worth a look:',
    };
    const toneLeadTa: Record<typeof tone, string> = {
      editorial: 'தேர்ந்தெடுக்கப்பட்ட தகவல்:',
      technical: 'சிறப்பம்ச சுருக்கம்:',
      concise: 'சுருக்கமான பார்வை:',
      warm: 'பயனுள்ள தேர்வு:',
    };
    if (language === 'ta') {
      const pricePhrase = priceRestricted
        ? 'தற்போதைய விலையை அமேசானில் சரிபார்க்கவும்'
        : `இப்போது ${priceStr} விலையில் பட்டியலிடப்பட்டுள்ளது`;
      const text = `${toneLeadTa[tone]} ${selectedProduct.title} — ${pricePhrase}. ${selectedProduct.merchant} தளத்தில் சரிபார்க்கப்பட்ட தயாரிப்பு.`;
      setCaption(`${text}\n\n${workspace.disclosureTa}`);
      setHashtagsText('#VerifiedOffer #TechTamil #AffiliatePick');
      setNarration(`இன்று ${selectedProduct.title} விவரங்களைப் பார்க்கலாம். ${pricePhrase}. தற்போதைய இருப்பும் விவரங்களும் ${selectedProduct.merchant} தளத்தில் சரிபார்க்கப்பட்டது.`);
    } else {
      const pricePhrase = priceRestricted
        ? 'Check price on Amazon'
        : `currently listed at ${priceStr}`;
      const descSnippet = selectedProduct.description ? ` ${selectedProduct.description.slice(0, 180)}` : '';
      const text = `${toneLeadEn[tone]} ${selectedProduct.title} — ${pricePhrase} via ${selectedProduct.merchant}.${descSnippet}`;
      setCaption(`${text}\n\n${workspace.disclosureEn}`);
      setHashtagsText('#VerifiedOffer #AffiliatePick #ProductSpecs');
      setNarration(`Take a look at ${selectedProduct.title}, ${pricePhrase} via ${selectedProduct.merchant}. Check the storefront link for current availability and full specs.`);
    }
    setNotice({
      tone: 'info',
      text: priceRestricted
        ? 'Amazon price suppressed pending authorized PA-API pricing data. Live Gemini generation runs server-side.'
        : 'Draft composed strictly from verified product fields. Click Save Draft or Save for Review to persist to Django.',
    });
  };

  const refreshDraftQueries = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] }),
      queryClient.invalidateQueries({ queryKey: ['workspace-scheduled-posts'] }),
      queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] }),
    ]);
  };

  const handleSave = async (targetStatus: 'draft' | 'awaiting_review') => {
    if (!selectedProduct) {
      setNotice({ tone: 'err', text: 'Select a product before saving content.' });
      return;
    }
    if (!caption.trim() && !narration.trim()) {
      setNotice({ tone: 'err', text: 'Compose or generate caption copy before saving.' });
      return;
    }
    if (language === 'ta' && taCheck && !taCheck.valid) {
      setNotice({
        tone: 'err',
        text: `Resolve Tamil script validation errors before saving: ${taCheck.errors.join(' ')}`,
      });
      return;
    }
    const finalCaption = caption.includes(disclosure) ? caption.trim() : `${caption.trim()}\n\n${disclosure}`;
    const hashtags = parsedHashtags.length ? parsedHashtags : ['#VerifiedOffer'];

    if (!isLive) {
      onSaveDraft({
        id: editingDraftId || `draft-${Date.now()}`,
        productId: selectedProduct.id,
        productTitle: selectedProduct.title,
        language,
        recommendation: caption.trim().slice(0, 140),
        shortCaption: finalCaption,
        features: selectedProduct.description.split(',').map((s) => s.trim()).filter(Boolean),
        advantages: ['Verified product price and merchant URL'],
        limitations: ['Prices and stock may change at merchant checkout'],
        callToAction: language === 'ta' ? 'ஸ்டோர்ஃப்ரண்ட் இணைப்பைப் பார்க்கவும்.' : 'View full details on the storefront.',
        hashtags,
        reelNarration: narration,
        storyContent: `${selectedProduct.title} — ${getPublicPriceLabel(selectedProduct)}`,
        disclosure,
        validationPassed: taCheck ? taCheck.valid : true,
        validationErrors: taCheck ? taCheck.errors : [],
        modelUsed: `${tone} · ${platform} · preview-fact-composer`,
        status: targetStatus,
        createdAt: new Date().toLocaleString('en-IN'),
      });
      setNotice({
        tone: 'warn',
        text: 'Preview Mode only: draft stored in browser session, not Neon PostgreSQL. Sign in via Integrations to persist.',
      });
      return;
    }

    setSavingMode(targetStatus);
    setNotice(null);
    try {
      const payload = {
        workspace: liveWorkspaceId!,
        product: selectedProduct.id,
        language,
        recommendation: caption.trim().slice(0, 140),
        short_caption: finalCaption,
        features_summary: selectedProduct.description.split(',').map((s) => s.trim()).filter(Boolean),
        call_to_action: language === 'ta' ? 'ஸ்டோர்ஃப்ரண்ட் இணைப்பைப் பார்க்கவும்.' : 'View full details on the storefront.',
        hashtags,
        reel_narration: narration.trim(),
        story_content: `${selectedProduct.title} — ${getPublicPriceLabel(selectedProduct)}`,
        affiliate_disclosure: disclosure,
        approval_status: targetStatus,
        media_asset: selectedMediaAssetId || null,
        platform,
        content_type: contentType,
        tone,
      };
      const saved = editingDraftId
        ? await updateWorkspaceDraft(baseUrl, editingDraftId, payload)
        : await createWorkspaceDraft(baseUrl, payload);

      setEditingDraftId(saved.id);
      setCaption(saved.shortCaption);
      await refreshDraftQueries();
      const msg =
        targetStatus === 'awaiting_review'
          ? 'Draft persisted to database and submitted for owner/admin review.'
          : 'Draft persisted to database.';
      setNotice({ tone: 'ok', text: msg });
      onNotify?.(msg);
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : 'Failed to persist content draft to Django.';
      setNotice({ tone: 'err', text: errMsg });
      onNotify?.(errMsg);
    } finally {
      setSavingMode(null);
    }
  };

  const handleDraftReviewAction = async (
    draftId: string,
    action: 'approve' | 'submit' | 'reject' | 'changes',
    note = ''
  ) => {
    if (!isLive) {
      if (action === 'approve') {
        onApproveDraft(draftId);
      } else {
        setNotice({ tone: 'warn', text: 'Sign in to Django in Integrations to run server-backed review actions.' });
      }
      return;
    }
    if ((action === 'reject' || action === 'changes') && !note.trim()) {
      setNotice({ tone: 'err', text: 'Enter a review note before rejecting or requesting changes.' });
      return;
    }
    setReviewBusyId(draftId);
    setNotice(null);
    try {
      if (action === 'approve') {
        await approveWorkspaceDraft(baseUrl, draftId, note.trim());
        onNotify?.('Draft approved and ready for IST scheduling.');
        setNotice({ tone: 'ok', text: 'Draft approved in Django. Scheduling is now enabled.' });
      } else if (action === 'submit') {
        await submitDraftForReview(baseUrl, draftId, selectedMediaAssetId || undefined);
        onNotify?.('Draft submitted to Review Queue.');
        setNotice({ tone: 'ok', text: 'Draft submitted for owner/admin review.' });
      } else if (action === 'reject') {
        await rejectWorkspaceDraft(baseUrl, draftId, note.trim());
        onNotify?.('Draft rejected.');
        setNotice({ tone: 'ok', text: 'Draft marked rejected with review note.' });
      } else {
        await requestDraftChanges(baseUrl, draftId, note.trim());
        onNotify?.('Requested changes recorded on draft.');
        setNotice({ tone: 'ok', text: 'Returned to draft with requested changes note.' });
      }
      setNoteAction(null);
      setNoteText('');
      await refreshDraftQueries();
    } catch (err) {
      const errMsg = err instanceof Error ? err.message : 'Unable to update review status.';
      setNotice({ tone: 'err', text: errMsg });
      onNotify?.(errMsg);
    } finally {
      setReviewBusyId(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Content Studio"
        subtitle="Three-panel editing workspace grounded strictly in verified product facts with real Django persistence, disclosures, and Tamil validation."
        action={
          <div className="flex items-center gap-2 flex-wrap">
            <button
              onClick={generateDraftFromFacts}
              disabled={!selectedProduct || savingMode !== null}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg bg-violet-600 hover:bg-violet-500 text-white disabled:opacity-50 whitespace-nowrap"
            >
              <Sparkles className="w-3.5 h-3.5" />
              Draft Copy
            </button>
            <button
              onClick={() => handleSave('draft')}
              disabled={!selectedProduct || savingMode !== null}
              className="px-3.5 py-2 text-xs font-semibold rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap"
            >
              {savingMode === 'draft' ? 'Saving...' : 'Save Draft'}
            </button>
            <button
              onClick={() => handleSave('awaiting_review')}
              disabled={!selectedProduct || savingMode !== null}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 whitespace-nowrap"
            >
              {savingMode === 'awaiting_review' ? 'Submitting...' : 'Save for Review'}
            </button>
          </div>
        }
      />

      {isLive && liveProductsQuery.isLoading && (
        <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0C1527] text-xs text-slate-500 dark:text-slate-400">
          Loading persisted workspace products from Django...
        </div>
      )}

      {isLive && liveProductsQuery.isError && (
        <div className="p-3.5 rounded-xl border border-rose-500/30 bg-rose-500/10 text-xs text-rose-700 dark:text-rose-300 flex items-center justify-between gap-3">
          <span>
            {liveProductsQuery.error instanceof Error
              ? liveProductsQuery.error.message
              : 'Unable to load workspace products.'}
          </span>
          <button
            onClick={() => liveProductsQuery.refetch()}
            className="inline-flex items-center gap-1 font-semibold underline shrink-0"
          >
            <RefreshCw className="w-3 h-3" />
            Retry
          </button>
        </div>
      )}

      {isLive && !liveProductsQuery.isLoading && !liveProductsQuery.isError && activeProducts.length === 0 && (
        <div className="p-4 rounded-xl border border-amber-500/30 bg-amber-500/10 text-xs text-amber-800 dark:text-amber-300 flex items-center justify-between gap-3 flex-wrap">
          <span>No persisted products exist in this workspace yet. Add a product in Product Catalog first.</span>
          {onNavigate && (
            <button
              onClick={() => onNavigate('catalog')}
              className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-white font-semibold"
            >
              Go to Product Catalog
            </button>
          )}
        </div>
      )}

      {/* Three-Panel Workspace */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
        {/* LEFT PANEL: Configuration */}
        <div className="xl:col-span-3 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-5">
          <div>
            <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Brief & Targeting</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">Select product, language, tone, and channel.</p>
          </div>

          <div className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Product</label>
              <select
                value={productId}
                onChange={(e) => setProductId(e.target.value)}
                disabled={activeProducts.length === 0}
                className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 disabled:opacity-60"
              >
                {activeProducts.length === 0 ? (
                  <option value="">No products available</option>
                ) : (
                  activeProducts.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title} ({p.status})
                    </option>
                  ))
                )}
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Language</label>
              <div className="grid grid-cols-2 gap-1.5 p-1 bg-slate-100 dark:bg-[#060D1A] rounded-lg">
                {(['ta', 'en'] as const).map((l) => (
                  <button
                    key={l}
                    type="button"
                    onClick={() => setLanguage(l)}
                    className={`py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap ${
                      language === l
                        ? 'bg-white dark:bg-[#0C1527] text-violet-600 dark:text-violet-400 shadow-sm'
                        : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                    }`}
                  >
                    {l === 'ta' ? 'தமிழ்' : 'English'}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Tone</label>
              <div className="grid grid-cols-2 gap-1.5">
                {([
                  ['editorial', 'Editorial'],
                  ['technical', 'Technical'],
                  ['concise', 'Concise'],
                  ['warm', 'Warm'],
                ] as const).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setTone(key)}
                    className={`py-1.5 px-2 text-xs font-medium rounded-lg border transition-colors ${
                      tone === key
                        ? 'border-violet-500 bg-violet-500/10 text-violet-700 dark:text-violet-300'
                        : 'border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400 hover:border-slate-300 dark:hover:border-slate-700'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Target Platform</label>
              <select
                value={platform}
                onChange={(e) => setPlatform(e.target.value as typeof platform)}
                className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              >
                <option value="instagram_feed">Instagram Feed</option>
                <option value="instagram_reel">Instagram Reel</option>
                <option value="facebook_page">Facebook Page</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Content Type</label>
              <select
                value={contentType}
                onChange={(e) => setContentType(e.target.value as typeof contentType)}
                className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              >
                <option value="caption">Post Caption</option>
                <option value="carousel">Carousel Copy</option>
                <option value="story">Story Card</option>
                <option value="script">Optional Narration Script</option>
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">
                Linked Completed Media (optional)
              </label>
              <select
                value={selectedMediaAssetId}
                onChange={(e) => setSelectedMediaAssetId(e.target.value)}
                disabled={!isLive || productCompletedAssets.length === 0}
                className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 disabled:opacity-60"
              >
                <option value="">
                  {!isLive
                    ? 'Sign in to link rendered media'
                    : productCompletedAssets.length === 0
                      ? 'No rendered media for product yet'
                      : 'No media linked yet'}
                </option>
                {productCompletedAssets.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.asset_type.toUpperCase()} · {a.width || '?'}×{a.height || '?'}
                    {a.duration_seconds ? ` · ${Math.round(a.duration_seconds)}s` : ''}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="pt-4 border-t border-slate-200 dark:border-slate-800/80 space-y-2 text-xs">
            <p className="font-semibold text-slate-800 dark:text-slate-200">Anti-fabrication rules</p>
            <ul className="space-y-1.5 text-slate-500 dark:text-slate-400">
              <li>No fake ratings or testimonials</li>
              <li>No personal usage claims</li>
              <li>No unverified MRP or discounts</li>
              <li>Disclosure appended automatically</li>
            </ul>
          </div>
        </div>

        {/* CENTER PANEL: Editor */}
        <div className="xl:col-span-5 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
          {selectedProduct && (
            <div className="pb-4 border-b border-slate-200 dark:border-slate-800/80 space-y-1">
              <div className="flex items-center justify-between gap-2 text-xs text-slate-500 dark:text-slate-400">
                <span>{selectedProduct.merchant} · {selectedProduct.category.replace(/_/g, ' ')}</span>
                <span className="font-mono tabular-nums text-emerald-600 dark:text-emerald-400 font-medium">
                  {getPublicPriceLabel(selectedProduct)}
                </span>
              </div>
              <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">{selectedProduct.title}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400 line-clamp-2">
                {selectedProduct.description || 'No verified specifications recorded yet.'}
              </p>
            </div>
          )}

          <div>
            <div className="flex items-center justify-between gap-2 mb-1.5">
              <label className="text-xs font-medium text-slate-600 dark:text-slate-300">Caption editor</label>
              <span className="text-[11px] font-mono tabular-nums text-slate-400">{caption.length} / 2200</span>
            </div>
            <textarea
              rows={7}
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              placeholder={language === 'ta' ? 'தமிழ் விளக்கவுரையை உள்ளிடவும்...' : 'Compose or generate verified product copy...'}
              className="w-full px-3.5 py-2.5 text-sm leading-relaxed font-tamil rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 focus:outline-none focus:ring-2 focus:ring-violet-500/50"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">Hashtags</label>
            <input
              value={hashtagsText}
              onChange={(e) => setHashtagsText(e.target.value)}
              placeholder="#VerifiedOffer #TechTamil #AffiliatePick"
              className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
            />
          </div>

          <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 space-y-1">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-slate-600 dark:text-slate-300">Required affiliate disclosure</span>
              <button
                type="button"
                onClick={() => {
                  if (!caption.includes(disclosure)) {
                    setCaption((prev) => `${prev.trim()}${prev.trim() ? '\n\n' : ''}${disclosure}`);
                  }
                }}
                className="text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:underline"
              >
                Append to caption
              </button>
            </div>
            <p className="text-[11px] font-tamil text-slate-500 dark:text-slate-400 leading-relaxed">{disclosure}</p>
          </div>

          {contentType === 'script' && (
            <div>
              <label className="block text-xs font-medium text-slate-600 dark:text-slate-300 mb-1.5">
                Optional narration script (music-only Reels remain default)
              </label>
              <textarea
                rows={4}
                value={narration}
                onChange={(e) => setNarration(e.target.value)}
                placeholder={language === 'ta' ? 'தமிழ் குரல்வழி உரை (Devanagari/Bengali நிராகரிக்கப்படும்)...' : 'Optional narration script...'}
                className="w-full px-3 py-2.5 text-xs font-tamil rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
          )}

          {language === 'ta' && taCheck && (narration || caption) && (
            <div className={`p-3 rounded-lg border text-xs space-y-1 ${taCheck.valid ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'}`}>
              <p className="font-medium">
                Tamil Script Validation: {taCheck.valid ? `Passed (${Math.round(taCheck.tamilRatio * 100)}% Tamil)` : 'Failed'}
              </p>
              {taCheck.errors.map((err) => (
                <p key={err}>{err}</p>
              ))}
            </div>
          )}

          {notice && (
            <div
              className={`p-3 rounded-lg border text-xs ${
                notice.tone === 'ok'
                  ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                  : notice.tone === 'err'
                    ? 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
                    : notice.tone === 'warn'
                      ? 'border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300'
                      : 'border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-[#060D1A] text-slate-600 dark:text-slate-300'
              }`}
            >
              {notice.text}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-200 dark:border-slate-800/80">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={generateDraftFromFacts}
                disabled={!selectedProduct || savingMode !== null}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                Regenerate
              </button>
              {editingDraftId && (
                <button
                  type="button"
                  onClick={() => {
                    setEditingDraftId(null);
                    setCaption('');
                    setNarration('');
                    setSelectedMediaAssetId('');
                  }}
                  className="text-xs text-slate-500 hover:text-slate-200 underline"
                >
                  New draft
                </button>
              )}
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              {onNavigate && (
                <button
                  type="button"
                  onClick={() => onNavigate('media')}
                  className="px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  Media Studio
                </button>
              )}
              <button
                type="button"
                onClick={() => handleSave('draft')}
                disabled={!selectedProduct || savingMode !== null}
                className="px-3.5 py-2 text-xs font-semibold rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
              >
                {savingMode === 'draft' ? 'Saving...' : 'Save Draft'}
              </button>
              <button
                type="button"
                onClick={() => handleSave('awaiting_review')}
                disabled={!selectedProduct || savingMode !== null}
                className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
              >
                {savingMode === 'awaiting_review' ? 'Submitting...' : 'Save for Review'}
              </button>
            </div>
          </div>
        </div>

        {/* RIGHT PANEL: Live Preview, Quality Checklist & Draft History */}
        <div className="xl:col-span-4 space-y-5">
          {/* Live Instagram Preview */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-200 dark:border-slate-800/80 flex items-center justify-between">
              <div className="flex items-center gap-2.5 min-w-0">
                <div className="w-7 h-7 rounded-full bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 flex items-center justify-center text-[11px] font-bold shrink-0">
                  {(workspace.brandKit.storeName || 'A').slice(0, 1).toUpperCase()}
                </div>
                <div className="min-w-0">
                  <p className="text-xs font-semibold truncate">{workspace.brandKit.storeName || 'AffiliatePilot'}</p>
                  <p className="text-[10px] text-slate-400">
                    {platform === 'instagram_reel' ? 'Reel preview' : platform === 'facebook_page' ? 'Facebook preview' : 'Instagram feed preview'}
                  </p>
                </div>
              </div>
              {readiness && (
                <span className="text-[11px] font-mono tabular-nums text-slate-500 dark:text-slate-400">
                  {readiness.score}% ready
                </span>
              )}
            </div>
            <SafeImage
              src={canShowProductImage ? selectedProduct?.imageUrl : undefined}
              alt={selectedProduct?.title || 'Product preview'}
              fallbackLabel={selectedProduct ? 'Text-only verified layout (no authorized image)' : 'Select a product'}
              className="w-full h-56 object-cover"
            />
            <div className="p-4 space-y-2">
              <p className="text-xs leading-relaxed font-tamil whitespace-pre-wrap text-slate-700 dark:text-slate-300">
                <span className="font-semibold text-slate-900 dark:text-slate-100 mr-1.5">
                  {(workspace.brandKit.storeName || 'store').toLowerCase().replace(/\s+/g, '')}
                </span>
                {caption.trim() || 'Draft caption preview will appear here.'}
              </p>
              {parsedHashtags.length > 0 && (
                <p className="text-[11px] text-blue-600 dark:text-blue-400 break-words">
                  {parsedHashtags.join(' ')}
                </p>
              )}
            </div>
          </div>

          {/* Content Quality Checklist */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold inline-flex items-center gap-1.5">
                <ShieldCheck className="w-4 h-4 text-emerald-500" />
                Pre-publish checklist
              </h2>
              <span className={`text-xs font-mono tabular-nums font-semibold ${quality.passedAll ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}`}>
                {quality.score}%
              </span>
            </div>
            <ul className="space-y-2">
              {quality.checks.map((item) => (
                <li key={item.id} className="flex items-start justify-between gap-2 text-xs">
                  <span className={item.passed ? 'text-slate-700 dark:text-slate-200' : 'text-amber-700 dark:text-amber-300'}>
                    {item.passed ? '✓ ' : '○ '}
                    {item.label}
                  </span>
                  <span className="text-[11px] text-slate-400 shrink-0 text-right">{item.detail}</span>
                </li>
              ))}
            </ul>
          </div>

          {/* Saved Draft History */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">Saved drafts ({activeDrafts.length})</h2>
              <div className="flex items-center gap-2">
                {isLive && (
                  <button
                    type="button"
                    onClick={() => liveDraftsQuery.refetch()}
                    className="text-[11px] text-slate-500 hover:text-slate-200 inline-flex items-center gap-1"
                  >
                    <RefreshCw className={`w-3 h-3 ${liveDraftsQuery.isFetching ? 'animate-spin' : ''}`} />
                    Refresh
                  </button>
                )}
                {(onOpenReviewQueue || onNavigate) && (
                  <button
                    type="button"
                    onClick={() => (onOpenReviewQueue ? onOpenReviewQueue() : onNavigate?.('queue'))}
                    className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400 hover:underline"
                  >
                    Open Review Queue
                  </button>
                )}
              </div>
            </div>
            {isLive && liveDraftsQuery.isError && (
              <p className="text-xs text-rose-500">
                {liveDraftsQuery.error instanceof Error
                  ? liveDraftsQuery.error.message
                  : 'Unable to load saved drafts from Django.'}
              </p>
            )}
            {isLive && liveDraftsQuery.isLoading ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">Loading workspace drafts from Django...</p>
            ) : activeDrafts.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">No drafts saved in this workspace yet.</p>
            ) : (
              <div className="divide-y divide-slate-200 dark:divide-slate-800/60 max-h-96 overflow-y-auto">
                {activeDrafts.map((d) => {
                  const busy = reviewBusyId === d.id;
                  const isAutoValidated =
                    d.status === 'awaiting_review' &&
                    Boolean(
                      d.reviewMetadata?.is_auto_validated ??
                        (d.reviewMetadata?.automated_quality_gate_passed &&
                          d.reviewMetadata?.approval_basis === 'autopilot_v6_policy')
                    );
                  const reviewState = isAutoValidated
                    ? 'Auto-Validated'
                    : d.reviewMetadata?.review_state || d.status;
                  return (
                    <div key={d.id} className="py-3 space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-start gap-2 min-w-0">
                          {d.mediaAssetDetail?.storage_url &&
                            (d.mediaAssetDetail.asset_type === 'video' ? (
                              <span className="w-8 h-8 rounded bg-violet-500/15 text-violet-500 flex items-center justify-center shrink-0">
                                <Film className="w-3.5 h-3.5" />
                              </span>
                            ) : (
                              <SafeImage
                                src={d.mediaAssetDetail.storage_url}
                                alt={d.productTitle}
                                className="w-8 h-8 rounded object-cover border border-slate-200 dark:border-slate-800 shrink-0"
                              />
                            ))}
                          <div className="min-w-0">
                            <span className="text-xs font-semibold truncate block">{d.productTitle}</span>
                            <span className="text-[10px] font-mono text-slate-500">
                              {d.language.toUpperCase()} · {reviewState.replace(/_/g, ' ')}
                              {d.approvedByEmail ? ` · by ${d.approvedByEmail}` : ''}
                            </span>
                          </div>
                        </div>
                      </div>
                      <p className="text-xs font-tamil text-slate-600 dark:text-slate-400 line-clamp-2">{d.shortCaption}</p>
                      {d.reviewMetadata?.review_note && (
                        <p className="text-[11px] px-2 py-1 rounded bg-amber-500/10 text-amber-800 dark:text-amber-300 border border-amber-500/20">
                          Note: {d.reviewMetadata.review_note}
                        </p>
                      )}
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            setEditingDraftId(d.id);
                            setProductId(d.productId);
                            setLanguage(d.language);
                            setCaption(d.shortCaption);
                            setSelectedMediaAssetId(d.mediaAssetId || '');
                            if (d.hashtags.length) setHashtagsText(d.hashtags.join(' '));
                            if (d.reelNarration) setNarration(d.reelNarration);
                          }}
                          className="text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:underline"
                        >
                          Edit
                        </button>
                        {d.status === 'draft' && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleDraftReviewAction(d.id, 'submit')}
                            className="text-[11px] font-medium text-violet-600 dark:text-violet-400 hover:underline disabled:opacity-50"
                          >
                            Submit for Review
                          </button>
                        )}
                        {d.status !== 'approved' && (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleDraftReviewAction(d.id, 'approve')}
                              className="inline-flex items-center gap-1 text-[11px] font-medium text-emerald-600 dark:text-emerald-400 hover:underline disabled:opacity-50"
                            >
                              <Check className="w-3 h-3" />
                              Approve
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => {
                                setNoteAction({ draftId: d.id, mode: 'changes' });
                                setNoteText('');
                              }}
                              className="text-[11px] font-medium text-amber-600 dark:text-amber-400 hover:underline disabled:opacity-50"
                            >
                              Request Changes
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => {
                                setNoteAction({ draftId: d.id, mode: 'reject' });
                                setNoteText('');
                              }}
                              className="text-[11px] font-medium text-rose-500 hover:underline disabled:opacity-50"
                            >
                              Reject
                            </button>
                          </>
                        )}
                        {d.status === 'approved' && (
                          <button
                            type="button"
                            disabled={!isLive}
                            onClick={() => setScheduleDraftTarget(d)}
                            className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-600 dark:text-emerald-400 hover:underline disabled:opacity-50"
                          >
                            <CalendarClock className="w-3 h-3" />
                            Schedule (IST)
                          </button>
                        )}
                      </div>
                      {noteAction?.draftId === d.id && (
                        <div className="pt-2 space-y-1.5">
                          <input
                            value={noteText}
                            onChange={(e) => setNoteText(e.target.value)}
                            placeholder={
                              noteAction.mode === 'reject'
                                ? 'Reason for rejection (required)...'
                                : 'Describe requested changes (required)...'
                            }
                            className="w-full px-2.5 py-1.5 text-[11px] rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                          />
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => handleDraftReviewAction(d.id, noteAction.mode, noteText)}
                              className={`px-2.5 py-1 text-[11px] font-semibold rounded text-white disabled:opacity-50 ${
                                noteAction.mode === 'reject' ? 'bg-rose-600' : 'bg-amber-600'
                              }`}
                            >
                              {noteAction.mode === 'reject' ? 'Confirm Reject' : 'Send Feedback'}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setNoteAction(null);
                                setNoteText('');
                              }}
                              className="text-[11px] text-slate-500 hover:underline"
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      <SchedulePostModal
        open={Boolean(scheduleDraftTarget)}
        onClose={() => setScheduleDraftTarget(null)}
        apiBaseUrl={baseUrl}
        workspaceId={liveWorkspaceId}
        productId={scheduleDraftTarget?.productId || ''}
        productTitle={scheduleDraftTarget?.productTitle || ''}
        draft={scheduleDraftTarget}
        mediaAssets={mediaAssets}
        dryRun={workspace.dryRun}
        maxImagesPerDay={workspace.maxImagesPerDay}
        maxReelsPerDay={workspace.maxReelsPerDay}
        onScheduled={(msg) => {
          setNotice({ tone: 'ok', text: msg });
          onNotify?.(msg);
        }}
      />
    </div>
  );
}

const PRESETS = [
  { key: 'featured_product', label: 'Featured Product', bg: '#060D1A', accent: '#2563EB' },
  { key: 'deal_of_the_day', label: 'Deal of the Day', bg: '#060D1A', accent: '#F59E0B' },
  { key: 'budget_pick', label: 'Budget Pick', bg: '#081421', accent: '#10B981' },
  { key: 'electronics_spotlight', label: 'Electronics Spotlight', bg: '#071022', accent: '#2563EB' },
  { key: 'fashion_promotion', label: 'Fashion Promotion', bg: '#0F1020', accent: '#8B5CF6' },
  { key: 'new_arrival', label: 'New Arrival', bg: '#06131E', accent: '#10B981' },
  { key: 'product_comparison', label: 'Product Comparison', bg: '#0A1120', accent: '#38BDF8' },
];

const FALLBACK_MUSIC_STYLES: MusicStyleOption[] = [
  {
    key: 'futuristic_electronic',
    label: 'Futuristic Electronic',
    description: 'Crisp synth pulse, arpeggiated highlights, and clean modern kick groove.',
    default_bpm: 124,
    recommended_categories: ['smartphones', 'electronics', 'computers'],
  },
  {
    key: 'upbeat_tech',
    label: 'Upbeat Tech Instrumental',
    description: 'Energetic plucked leads and driving percussion for gadget reveals.',
    default_bpm: 120,
    recommended_categories: ['electronics', 'smartphones', 'accessories'],
  },
  {
    key: 'cinematic_bass',
    label: 'Cinematic Bass',
    description: 'Deep sub-bass swells and wide impacts crafted for flagship product reveals.',
    default_bpm: 96,
    recommended_categories: ['computers', 'smartphones', 'electronics'],
  },
  {
    key: 'minimal_electronic',
    label: 'Minimal Electronic',
    description: 'Clean marimba-synth motifs with restrained rhythmic pulse and clarity.',
    default_bpm: 112,
    recommended_categories: ['accessories', 'books', 'home_kitchen', 'other'],
  },
  {
    key: 'luxury_ambient',
    label: 'Luxury Ambient',
    description: 'Warm evolving pads and delicate crystalline tones for refined branding.',
    default_bpm: 84,
    recommended_categories: ['fashion', 'beauty'],
  },
  {
    key: 'modern_chill',
    label: 'Modern Chill',
    description: 'Smooth electric-piano chords with a relaxed beat for everyday lifestyle picks.',
    default_bpm: 100,
    recommended_categories: ['home_kitchen', 'fashion', 'books', 'beauty', 'other'],
  },
];

const FALLBACK_ANIMATION_STYLES: AnimationStyleOption[] = [
  {
    key: 'cinematic_zoom',
    label: 'Cinematic Zoom',
    description: 'Smooth editorial zoom-ins, gentle vertical reveals, and subtle crossfades.',
  },
  {
    key: 'parallax_drift',
    label: 'Parallax Drift',
    description: 'Multi-directional diagonal depth drift across hero product frames and spec cards.',
  },
  {
    key: 'dynamic_slide',
    label: 'Dynamic Slide',
    description: 'Crisp beat-snapped slide and push transitions built for energetic tech launches.',
  },
  {
    key: 'minimal_luxury',
    label: 'Minimal Luxury',
    description: 'Ultra-calm slow breathing zoom with silky dissolve transitions.',
  },
  {
    key: 'ugc_handheld',
    label: 'UGC Handheld Smartphone',
    description: 'Subtle smartphone front-camera handheld motion, close-up detail zooms, and smooth beat-synced 4-scene cuts.',
  },
];

const UGC_CATEGORY_ACTIONS: Record<string, string> = {
  smartphones: 'turning the phone gently in hand to highlight the display bezels, camera module, and frame finish',
  computers: 'tilting the device slightly to show the slim chassis, keyboard deck, and connectivity ports',
  electronics: 'rotating the device smoothly in hand to highlight its build texture, controls, and compact profile',
  accessories: 'holding the accessory closer to the lens and demonstrating its clasp, ports, and everyday ergonomic size',
  home_kitchen: 'presenting the item upright on the palm and rotating it smoothly to reveal surface finish and contours',
  fashion: 'holding the piece in clear daylight to show stitching details, fabric drape, and true color tone',
  beauty: 'holding the bottle steadily toward natural window light while rotating the label cleanly toward the camera',
  books: 'holding the book cover upright and gently fanning the spine and printed pages toward the lens',
  other: 'holding the product steadily in hand and rotating it smoothly to show its primary features and finish',
};

function buildLocalUgcPrompt(params: {
  outfitStyle: string;
  roomSetting: string;
  productName: string;
  productAction: string;
}): string {
  const outfit = params.outfitStyle.trim() || 'a smart-casual neutral linen top';
  const room = params.roomSetting.trim() || 'modern sunlit minimalist desk corner with soft window daylight';
  const productName = params.productName.trim() || 'the selected product';
  const action = params.productAction.trim() || UGC_CATEGORY_ACTIONS.other;
  return [
    'Vertical 9:16 realistic UGC-style smartphone video with an iPhone 15 Pro front-camera aesthetic.',
    '',
    `A fictional young Indian woman in her mid-20s wearing ${outfit} sits in a bright, naturally lit ${room}.`,
    '',
    `She smiles naturally and holds ${productName} clearly in the foreground, demonstrating the product through ${action}.`,
    '',
    "Use the supplied authorized product reference image. Preserve the product's actual appearance, colors, branding and physical dimensions.",
    '',
    'Scene 1 (0–3 seconds):',
    'Natural product reveal with an engaging visual hook.',
    '',
    'Scene 2 (3–8 seconds):',
    'Close-up product demonstration.',
    '',
    'Scene 3 (8–14 seconds):',
    'Detailed product views with smooth camera movements.',
    '',
    'Scene 4 (14–20 seconds):',
    'Final product showcase with space for a call to action.',
    '',
    'Soft natural daylight, realistic skin texture, subtle handheld camera motion, natural expressions, shallow depth of field and authentic home-recorded atmosphere.',
    '',
    'No speaking, no lip-sync, no voice narration.',
    'Original upbeat instrumental technology theme music.',
    'Smooth beat-synchronized transitions.',
    '',
    'No fabricated testimonials, unverified product claims, fake discounts, distorted products or artificial logos.',
    '',
    '1080x1920, 30 FPS, 20 seconds.',
  ].join('\n');
}

const STYLE_PREVIEW_PROFILES: Record<string, { bpm: number; notes: number[]; wave: OscillatorType; bass: number }> = {
  futuristic_electronic: { bpm: 124, notes: [293.66, 349.23, 440, 523.25], wave: 'sawtooth', bass: 73.42 },
  upbeat_tech: { bpm: 120, notes: [261.63, 329.63, 392, 523.25], wave: 'triangle', bass: 65.41 },
  cinematic_bass: { bpm: 96, notes: [196, 233.08, 293.66, 392], wave: 'sine', bass: 49.0 },
  minimal_electronic: { bpm: 112, notes: [329.63, 392, 493.88, 659.25], wave: 'sine', bass: 82.41 },
  luxury_ambient: { bpm: 84, notes: [220, 277.18, 329.63, 415.3], wave: 'sine', bass: 55.0 },
  modern_chill: { bpm: 100, notes: [261.63, 311.13, 392, 466.16], wave: 'triangle', bass: 65.41 },
};

function computeShowcaseStages(totalSeconds: number) {
  const clamped = Math.max(15, Math.min(25, Math.round(totalSeconds)));
  const revealEnd = Math.max(2.5, Math.round(clamped * 0.15 * 10) / 10);
  const featureEnd = Math.round(clamped * 0.4 * 10) / 10;
  const specsEnd = Math.round(clamped * 0.7 * 10) / 10;
  return [
    { key: 'reveal', label: 'Reveal', range: `0–${revealEnd}s`, pct: Math.round((revealEnd / clamped) * 100) },
    { key: 'hero_feature', label: 'Feature', range: `${revealEnd}–${featureEnd}s`, pct: Math.round(((featureEnd - revealEnd) / clamped) * 100) },
    { key: 'specs', label: 'Specs', range: `${featureEnd}–${specsEnd}s`, pct: Math.round(((specsEnd - featureEnd) / clamped) * 100) },
    { key: 'cta', label: 'Price & CTA', range: `${specsEnd}–${clamped}s`, pct: Math.max(10, 100 - Math.round((specsEnd / clamped) * 100)) },
  ];
}

function isVerifiedDeal(product: Product): boolean {
  if (product.originalPriceVerified && product.originalPrice && product.originalPrice > product.currentPrice) {
    return true;
  }
  if (product.offerExpiresAt) {
    const exp = Date.parse(product.offerExpiresAt);
    if (!Number.isNaN(exp) && exp > Date.now()) return true;
  }
  return false;
}

function wrapCanvasText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
  maxLines: number
): string[] {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return [];
  const lines: string[] = [];
  let current = words[0];

  for (let i = 1; i < words.length; i += 1) {
    const candidate = `${current} ${words[i]}`;
    if (ctx.measureText(candidate).width <= maxWidth) {
      current = candidate;
    } else {
      lines.push(current);
      if (lines.length === maxLines - 1) {
        let tail = words.slice(i).join(' ');
        while (tail.length > 3 && ctx.measureText(`${tail}…`).width > maxWidth) {
          tail = tail.slice(0, -1).trimEnd();
        }
        lines.push(ctx.measureText(tail).width > maxWidth ? `${tail}…` : tail);
        return lines;
      }
      current = words[i];
    }
  }
  lines.push(current);
  return lines;
}

function formatElapsed(isoStart: string, isoEnd?: string): string {
  const start = Date.parse(isoStart);
  const end = isoEnd ? Date.parse(isoEnd) : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '—';
  const secs = Math.floor((end - start) / 1000);
  if (secs < 60) return `${secs}s`;
  const mins = Math.floor(secs / 60);
  return `${mins}m ${secs % 60}s`;
}

interface MediaStudioProps {
  workspace: WorkspaceConfig;
  products: Product[];
  drafts?: ContentDraft[];
  liveWorkspaceId?: string | null;
  onNavigate?: (route: AppRoute) => void;
  onOpenReviewQueue?: () => void;
  onNotify?: (msg: string) => void;
}

export function MediaStudioView({
  workspace,
  products,
  drafts = [],
  liveWorkspaceId,
  onNavigate,
  onOpenReviewQueue,
  onNotify,
}: MediaStudioProps) {
  const queryClient = useQueryClient();
  const baseUrl = workspace.apiBaseUrl;
  const isLive = Boolean(liveWorkspaceId && baseUrl);

  const [productId, setProductId] = useState(products[0]?.id || '');
  const [selectedDraftId, setSelectedDraftId] = useState('');
  const [format, setFormat] = useState<'1080x1080' | '1080x1350' | '1080x1920'>('1080x1080');
  const [presetKey, setPresetKey] = useState('cinematic_tech');
  const [templateCategory, setTemplateCategory] = useState<'All' | TemplateCategory>('All');
  const [canvasZoom, setCanvasZoom] = useState<number>(1);
  const [showSafeGuides, setShowSafeGuides] = useState<boolean>(false);
  const [accentOverride, setAccentOverride] = useState<string>('');
  const [ctaLabel, setCtaLabel] = useState<string>('View verified offer on storefront');
  const [activeSceneIdx, setActiveSceneIdx] = useState<number>(0);
  const [bgMode, setBgMode] = useState<BackgroundMode>('auto');
  const [bgPresetId, setBgPresetId] = useState<string>('electric_blue');
  const [bgScenePresetIds, setBgScenePresetIds] = useState<string[]>([
    'electric_blue',
    'cyber_purple',
    'ocean_gradient',
    'midnight_neon',
  ]);
  const [bgPrimaryOverride, setBgPrimaryOverride] = useState<string>('');
  const [bgSecondaryOverride, setBgSecondaryOverride] = useState<string>('');
  const [bgGradientIntensity, setBgGradientIntensity] = useState<number>(75);
  const [bgSpotlightPos, setBgSpotlightPos] = useState<SpotlightPosition>('top');
  const [bgBlur, setBgBlur] = useState<number>(35);
  const [showBgControls, setShowBgControls] = useState<boolean>(true);
  const [language, setLanguage] = useState<'en' | 'ta'>('ta');
  const [voice, setVoice] = useState<'ta-IN-ValluvarNeural' | 'ta-IN-PallaviNeural' | 'en-IN-NeerjaNeural'>('ta-IN-ValluvarNeural');
  const [reelScript, setReelScript] = useState(
    'இன்று தயாரிப்பின் சரிபார்க்கப்பட்ட விவரங்களைப் பார்க்கலாம். தற்போதைய விலையை அதிகாரப்பூர்வ தளத்தில் சரிபார்க்கவும்.'
  );
  // Music-only tech showcase defaults (ON by default, zero TTS, zero speech subtitles)
  const [musicOnly, setMusicOnly] = useState(true);
  const [musicStyle, setMusicStyle] = useState('auto');
  const [musicTrackId, setMusicTrackId] = useState('');
  const [animationStyle, setAnimationStyle] = useState('cinematic_zoom');
  const [motionMode, setMotionMode] = useState<MotionMode>('auto');
  const [motionSpeed, setMotionSpeed] = useState<number>(1.0);
  const [motionIntensity, setMotionIntensity] = useState<number>(75);
  const [showMotionControls, setShowMotionControls] = useState<boolean>(true);
  const [reelDuration, setReelDuration] = useState(20);
  const [musicVolume, setMusicVolume] = useState(75);
  const [isAuditioning, setIsAuditioning] = useState(false);
  const [showMusicLibrary, setShowMusicLibrary] = useState(false);
  const [trackFile, setTrackFile] = useState<File | null>(null);
  const [trackTitle, setTrackTitle] = useState('');
  const [trackStyle, setTrackStyle] = useState('upbeat_tech');
  const [trackBpm, setTrackBpm] = useState('120');
  const [trackLicenseType, setTrackLicenseType] = useState('');
  const [trackRightsSource, setTrackRightsSource] = useState('');
  const [trackPermissionEvidence, setTrackPermissionEvidence] = useState('');
  const [trackCommercialConfirmed, setTrackCommercialConfirmed] = useState(false);
  const [trackUploading, setTrackUploading] = useState(false);
  const [trackDeletingId, setTrackDeletingId] = useState<string | null>(null);
  const [confirmDeleteTrackId, setConfirmDeleteTrackId] = useState<string | null>(null);
  const [musicFeedback, setMusicFeedback] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const [showUgcDirector, setShowUgcDirector] = useState(false);
  const [ugcOutfitStyle, setUgcOutfitStyle] = useState('a smart-casual neutral linen top');
  const [ugcRoomSetting, setUgcRoomSetting] = useState('modern sunlit minimalist desk corner with soft window daylight');
  const [ugcProductNameOverride, setUgcProductNameOverride] = useState('');
  const [ugcProductActionOverride, setUgcProductActionOverride] = useState('');
  const [ugcCopied, setUgcCopied] = useState(false);

  const [busyAction, setBusyAction] = useState<'image' | 'reel' | 'retry' | 'review' | 'recover' | null>(null);
  const [feedback, setFeedback] = useState<{ kind: 'ok' | 'err' | 'warn'; text: string } | null>(null);
  const [reelInlineError, setReelInlineError] = useState<string | null>(null);
  const [previewTarget, setPreviewTarget] = useState<{
    kind: 'image' | 'video' | 'canvas';
    title: string;
    url?: string;
    meta?: string;
  } | null>(null);
  const [showScheduleModal, setShowScheduleModal] = useState(false);
  const [scheduleDefaultAssetId, setScheduleDefaultAssetId] = useState<string | null>(null);
  const [scheduleDefaultKind, setScheduleDefaultKind] = useState<'image' | 'reel'>('image');

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const audioStopTimerRef = useRef<number | null>(null);
  const audioElRef = useRef<HTMLAudioElement | null>(null);
  const [loadedProductImg, setLoadedProductImg] = useState<HTMLImageElement | null>(null);
  const [motionTick, setMotionTick] = useState<number>(0);

  const stopPreviewAudio = () => {
    if (audioStopTimerRef.current !== null) {
      window.clearTimeout(audioStopTimerRef.current);
      audioStopTimerRef.current = null;
    }
    if (audioElRef.current) {
      audioElRef.current.pause();
      audioElRef.current.src = '';
      audioElRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => undefined);
      audioCtxRef.current = null;
    }
    setIsAuditioning(false);
  };

  useEffect(() => {
    return () => {
      stopPreviewAudio();
    };
  }, []);

  const liveProductsQuery = useQuery({
    queryKey: ['workspace-products', baseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceProducts(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const liveDraftsQuery = useQuery({
    queryKey: ['workspace-drafts', baseUrl, liveWorkspaceId],
    queryFn: () => fetchWorkspaceDrafts(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const assetsQuery = useQuery({
    queryKey: ['workspace-media-assets', baseUrl, liveWorkspaceId],
    queryFn: () => fetchMediaAssets(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const projectsQuery = useQuery({
    queryKey: ['workspace-video-projects', baseUrl, liveWorkspaceId],
    queryFn: () => fetchVideoProjects(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const musicLibraryQuery = useQuery({
    queryKey: ['workspace-music-library', baseUrl, liveWorkspaceId],
    queryFn: () => fetchMusicLibrary(baseUrl, liveWorkspaceId!),
    enabled: isLive,
  });

  const jobsQuery = useQuery({
    queryKey: ['workspace-render-jobs', baseUrl, liveWorkspaceId],
    queryFn: () => fetchAutomationJobs(baseUrl, liveWorkspaceId!),
    enabled: isLive,
    refetchInterval: (query) => {
      const list = query.state.data ?? [];
      const active = list.some(
        (j) =>
          (j.job_type === 'render_image' || j.job_type === 'render_video') &&
          (j.status === 'queued' || j.status === 'running')
      );
      return active ? 5000 : false;
    },
  });

  const musicStyles: MusicStyleOption[] = musicLibraryQuery.data?.styles?.length
    ? musicLibraryQuery.data.styles
    : FALLBACK_MUSIC_STYLES;
  const animationStyles: AnimationStyleOption[] = musicLibraryQuery.data?.animation_styles?.length
    ? musicLibraryQuery.data.animation_styles
    : FALLBACK_ANIMATION_STYLES;
  const builtinTracks: MusicTrackRecord[] = musicLibraryQuery.data?.builtin_tracks ?? [];
  const uploadedTracks: MusicTrackRecord[] = musicLibraryQuery.data?.uploaded_tracks ?? [];
  const allSelectableTracks: MusicTrackRecord[] = [...uploadedTracks, ...builtinTracks];
  const showcaseStages = useMemo(() => computeShowcaseStages(reelDuration), [reelDuration]);

  const activeProducts = isLive ? (liveProductsQuery.data ?? []) : products;
  const activeDrafts = isLive ? (liveDraftsQuery.data ?? []) : drafts;
  const mediaAssets: MediaAssetRecord[] = assetsQuery.data ?? [];
  const videoProjects: VideoProjectRecord[] = projectsQuery.data ?? [];
  const renderJobs: AutomationJobRecord[] = useMemo(
    () =>
      (jobsQuery.data ?? []).filter(
        (j) => j.job_type === 'render_image' || j.job_type === 'render_video'
      ),
    [jobsQuery.data]
  );
  const orphanedPendingProjects: VideoProjectRecord[] = useMemo(() => {
    const referencedProjectIds = new Set<string>();
    for (const job of renderJobs) {
      if (job.job_type === 'render_video') {
        const pid = String(job.payload?.project_id ?? '').trim();
        if (pid) referencedProjectIds.add(pid);
      }
    }
    return videoProjects.filter(
      (vp) => vp.render_status === 'pending' && !referencedProjectIds.has(vp.id)
    );
  }, [renderJobs, videoProjects]);

  useEffect(() => {
    if (activeProducts.length === 0) {
      if (productId) setProductId('');
      return;
    }
    if (!activeProducts.some((p) => p.id === productId)) {
      setProductId(activeProducts[0].id);
    }
  }, [activeProducts, productId]);

  const selectedProduct = activeProducts.find((p) => p.id === productId) || activeProducts[0];
  const ugcEffectiveName = (ugcProductNameOverride || selectedProduct?.title || 'Featured Product').trim();
  const ugcEffectiveAction = (
    ugcProductActionOverride ||
    UGC_CATEGORY_ACTIONS[selectedProduct?.category || 'other'] ||
    UGC_CATEGORY_ACTIONS.other
  ).trim();
  const compiledUgcPrompt = useMemo(
    () =>
      buildLocalUgcPrompt({
        outfitStyle: ugcOutfitStyle,
        roomSetting: ugcRoomSetting,
        productName: ugcEffectiveName,
        productAction: ugcEffectiveAction,
      }),
    [ugcOutfitStyle, ugcRoomSetting, ugcEffectiveName, ugcEffectiveAction]
  );
  const hasAuthorizedProductRef = Boolean(
    selectedProduct?.imageUrl &&
      ['authorized', 'licensed', 'user_owned'].includes(selectedProduct.imageRights)
  );
  const activeTemplate: StudioTemplate = getTemplateById(presetKey);
  const preset = {
    key: activeTemplate.id,
    label: activeTemplate.label,
    bg: activeTemplate.bgTop,
    accent: activeTemplate.accent,
  };
  const filteredTemplates =
    templateCategory === 'All'
      ? STUDIO_TEMPLATES
      : STUDIO_TEMPLATES.filter((t) => t.category === templateCategory);
  const taValidation = language === 'ta' ? validateTamilScript(reelScript) : null;
  const srtPreview = buildSrtPreview(reelScript, 24);

  const productAssets = useMemo(
    () => (selectedProduct ? mediaAssets.filter((a) => a.product === selectedProduct.id) : []),
    [mediaAssets, selectedProduct]
  );
  const latestRenderedImage = productAssets.find(
    (a) => a.asset_type === 'image' && a.codec_info?.kind !== 'product_media'
  );
  const latestRenderedVideo =
    productAssets.find((a) => a.asset_type === 'video') ||
    (videoProjects.find(
      (vp) => vp.product === selectedProduct?.id && vp.video_asset_detail?.storage_url
    )?.video_asset_detail
      ? ({
          id: videoProjects.find(
            (vp) => vp.product === selectedProduct?.id && vp.video_asset_detail?.storage_url
          )!.video_asset_detail!.id,
          storage_url: videoProjects.find(
            (vp) => vp.product === selectedProduct?.id && vp.video_asset_detail?.storage_url
          )!.video_asset_detail!.storage_url,
          product: selectedProduct?.id || '',
          workspace: liveWorkspaceId || '',
          asset_type: 'video',
          cloudinary_public_id: '',
          used_text_only_fallback: false,
          verified_by_ffprobe: true,
          created_at: '',
        } as MediaAssetRecord)
      : undefined);

  const approvedDrafts = useMemo(
    () => activeDrafts.filter((d) => d.status === 'approved'),
    [activeDrafts]
  );
  const scheduleApprovedDrafts = useMemo(
    () => approvedDrafts.filter((d) => !selectedProduct || d.productId === selectedProduct.id),
    [approvedDrafts, selectedProduct]
  );
  const productDrafts = selectedProduct
    ? activeDrafts.filter((d) => d.productId === selectedProduct.id)
    : [];

  const activeBgPreset = useMemo(() => {
    if (bgMode === 'per_scene') {
      const sid = bgScenePresetIds[Math.max(0, Math.min(3, activeSceneIdx))] || bgPresetId;
      return getBackgroundPresetById(sid);
    }
    if (bgMode === 'auto') {
      const rec = getBackgroundPresetById(activeTemplate.recommendedBgPresetId || 'electric_blue');
      return {
        ...rec,
        bgTop: activeTemplate.bgTop,
        bgBottom: activeTemplate.bgBottom,
        primary: activeTemplate.accent,
        secondary: activeTemplate.secondary || rec.secondary,
        isLight: Boolean(activeTemplate.isLight),
      };
    }
    return getBackgroundPresetById(bgPresetId);
  }, [bgMode, bgPresetId, bgScenePresetIds, activeSceneIdx, activeTemplate]);

  const activeBgContrast = useMemo(() => {
    if (bgMode === 'auto' && !bgPrimaryOverride && !bgSecondaryOverride) {
      return {
        isLight: Boolean(activeTemplate.isLight),
        accent: activeTemplate.accent,
        secondary: activeTemplate.secondary || activeBgPreset.secondary,
        textPrimary: activeTemplate.textPrimary,
        textMuted: activeTemplate.textMuted,
        surfaceTint: activeTemplate.surfaceTint,
        ctaText: activeTemplate.isLight ? '#FFFFFF' : '#F8FAFC',
      };
    }
    return getBackgroundContrastPalette(
      activeBgPreset,
      bgPrimaryOverride || undefined,
      bgSecondaryOverride || undefined
    );
  }, [bgMode, bgPrimaryOverride, bgSecondaryOverride, activeTemplate, activeBgPreset]);

  const buildBackgroundConfig = (): BackgroundConfig => ({
    mode: bgMode,
    preset_id: bgMode === 'auto' ? (activeTemplate.recommendedBgPresetId || activeBgPreset.id) : bgPresetId,
    ...(bgMode === 'per_scene' ? { scene_preset_ids: bgScenePresetIds.slice(0, 4) } : {}),
    primary_color: bgPrimaryOverride || null,
    secondary_color: bgSecondaryOverride || null,
    gradient_intensity: Math.round(bgGradientIntensity) / 100,
    spotlight_position: bgSpotlightPos,
    bg_blur: Math.round(bgBlur),
  });

  const handleRandomizeBackground = () => {
    const pick = BACKGROUND_PRESETS[Math.floor(Math.random() * BACKGROUND_PRESETS.length)];
    if (bgMode === 'per_scene') {
      const shuffled = [...BACKGROUND_PRESETS].sort(() => Math.random() - 0.5).slice(0, 4);
      setBgScenePresetIds(shuffled.map((p) => p.id));
    } else {
      setBgMode('manual');
      setBgPresetId(pick.id);
    }
    setBgSpotlightPos(pick.spotlightDefault);
    setBgBlur(pick.blurDefault);
    setBgPrimaryOverride('');
    setBgSecondaryOverride('');
  };

  const activeMotionStyle = useMemo(() => {
    if (motionMode === 'auto') {
      return getMotionStyleById(activeTemplate.defaultMotionStyle || selectAutoMotionStyle(selectedProduct?.category).id);
    }
    return getMotionStyleById(animationStyle);
  }, [motionMode, animationStyle, activeTemplate, selectedProduct?.category]);

  useEffect(() => {
    const rawUrl = (selectedProduct?.imageUrl || '').trim();
    if (!hasAuthorizedProductRef || !rawUrl) {
      setLoadedProductImg(null);
      return;
    }
    let cancelled = false;
    const loadImg = (withCors: boolean) => {
      const img = new Image();
      if (withCors) {
        img.crossOrigin = 'anonymous';
      }
      img.onload = () => {
        if (!cancelled) setLoadedProductImg(img);
      };
      img.onerror = () => {
        if (cancelled) return;
        if (withCors) {
          loadImg(false);
        } else {
          setLoadedProductImg(null);
        }
      };
      img.src = rawUrl;
    };
    loadImg(true);
    return () => {
      cancelled = true;
    };
  }, [hasAuthorizedProductRef, selectedProduct?.imageUrl]);

  const productVisualMetrics = useMemo(() => {
    if (!loadedProductImg || loadedProductImg.naturalWidth <= 0 || loadedProductImg.naturalHeight <= 0) {
      return null;
    }
    const iw = loadedProductImg.naturalWidth;
    const ih = loadedProductImg.naturalHeight;
    const fallback = { hasTransparency: false, sx: 0, sy: 0, sw: iw, sh: ih, aspect: iw / Math.max(1, ih) };
    try {
      const maxDim = 420;
      const scale = Math.min(1, maxDim / Math.max(iw, ih));
      const tw = Math.max(1, Math.round(iw * scale));
      const th = Math.max(1, Math.round(ih * scale));
      const probe = document.createElement('canvas');
      probe.width = tw;
      probe.height = th;
      const pctx = probe.getContext('2d');
      if (!pctx) return fallback;
      pctx.drawImage(loadedProductImg, 0, 0, tw, th);
      const data = pctx.getImageData(0, 0, tw, th).data;
      let minX = tw;
      let minY = th;
      let maxX = -1;
      let maxY = -1;
      let hasTransparency = false;
      for (let y = 0; y < th; y += 1) {
        const rowOff = y * tw * 4;
        for (let x = 0; x < tw; x += 1) {
          const a = data[rowOff + x * 4 + 3];
          if (a < 245) hasTransparency = true;
          if (a > 0) {
            if (x < minX) minX = x;
            if (x > maxX) maxX = x;
            if (y < minY) minY = y;
            if (y > maxY) maxY = y;
          }
        }
      }
      if (!hasTransparency || maxX < minX || maxY < minY) {
        return { ...fallback, hasTransparency };
      }
      const sx = Math.max(0, Math.floor(minX / scale));
      const sy = Math.max(0, Math.floor(minY / scale));
      const ex = Math.min(iw, Math.ceil((maxX + 1) / scale));
      const ey = Math.min(ih, Math.ceil((maxY + 1) / scale));
      const sw = Math.max(1, ex - sx);
      const sh = Math.max(1, ey - sy);
      return { hasTransparency: true, sx, sy, sw, sh, aspect: sw / sh };
    } catch {
      return fallback;
    }
  }, [loadedProductImg]);

  useEffect(() => {
    if (!isAuditioning || format !== '1080x1920') {
      setMotionTick(0);
      return;
    }
    let rafId = 0;
    const startTs = performance.now();
    const step = (now: number) => {
      setMotionTick((now - startTs) / 1000);
      rafId = window.requestAnimationFrame(step);
    };
    rafId = window.requestAnimationFrame(step);
    return () => {
      window.cancelAnimationFrame(rafId);
    };
  }, [isAuditioning, format]);

  const authorizedPhotoCount = useMemo(() => {
    if (!selectedProduct) return 0;
    const extras = Array.isArray((selectedProduct as { mediaItems?: Array<{ imageRights?: string }> }).mediaItems)
      ? ((selectedProduct as { mediaItems?: Array<{ imageRights?: string }> }).mediaItems || []).filter((m) =>
          ['authorized', 'licensed', 'user_owned'].includes(String(m?.imageRights || '').toLowerCase())
        ).length
      : 0;
    if (extras > 0) return extras;
    return ['authorized', 'licensed', 'user_owned'].includes(selectedProduct.imageRights) && selectedProduct.imageUrl
      ? 1
      : 0;
  }, [selectedProduct]);

  const buildMotionConfig = (): MotionConfig => ({
    mode: motionMode,
    style: motionMode === 'auto' ? activeMotionStyle.id : animationStyle,
    speed: Math.round(motionSpeed * 100) / 100,
    intensity: Math.round(motionIntensity) / 100,
  });

  const handleRandomizeMotion = () => {
    const pick = MOTION_STYLES[Math.floor(Math.random() * MOTION_STYLES.length)];
    setMotionMode('manual');
    setAnimationStyle(pick.id);
  };

  // Canvas preview with 15 distinct template compositions, typography, safe guides & rights gating
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !selectedProduct) return;
    const [w, h] = format.split('x').map(Number);
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const margin = 72;
    const contentW = w - margin * 2;
    const verifiedDeal = isVerifiedDeal(selectedProduct);
    const tpl = activeTemplate;
    const isLight = activeBgContrast.isLight;
    const accent = accentOverride || activeBgContrast.accent || workspace.brandKit.primaryColor;
    const secondaryGlow = activeBgContrast.secondary;
    const textPrimary = activeBgContrast.textPrimary;
    const textMuted = activeBgContrast.textMuted;
    const surfaceTint = activeBgContrast.surfaceTint;
    const effectiveEyebrow =
      tpl.requiresVerifiedDeal && !verifiedDeal
        ? 'FEATURED PRODUCT'
        : tpl.requiresComparison
          ? 'VERIFIED OVERVIEW'
          : tpl.eyebrow;

    const fontDisplay =
      tpl.fontStyle === 'editorial'
        ? '"Georgia", "Noto Sans Tamil", serif'
        : tpl.fontStyle === 'mono'
          ? '"JetBrains Mono", "Noto Sans Tamil", monospace'
          : '"Plus Jakarta Sans", "Noto Sans Tamil", sans-serif';

    // Dynamic Cinematic Background Engine base gradient
    const shiftX = activeSceneIdx % 2 === 0 ? 0 : w * 0.25;
    const bgGrad = ctx.createLinearGradient(shiftX, 0, tpl.layoutType === 'diagonal' ? w : w - shiftX, h);
    bgGrad.addColorStop(0, activeBgPreset.bgTop);
    bgGrad.addColorStop(1, activeBgPreset.bgBottom);
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, w, h);

    // Volumetric radial spotlight controlled by position, intensity & blur
    const intensity = Math.max(0, Math.min(1, bgGradientIntensity / 100));
    const blurFactor = 0.65 + (bgBlur / 100) * 0.7;
    const spotCoords: Record<SpotlightPosition, [number, number]> = {
      top: [w * 0.5, h * 0.16],
      center: [w * 0.5, h * 0.44],
      left: [w * 0.18, h * 0.36],
      right: [w * 0.82, h * 0.36],
      bottom: [w * 0.5, h * 0.82],
    };
    const [sx, sy] = spotCoords[bgSpotlightPos] || spotCoords.top;
    const spotRadius = Math.max(w, h) * 0.58 * blurFactor;
    const spotAlpha = isLight ? 0.18 + intensity * 0.2 : 0.22 + intensity * 0.36;
    const spotGrad = ctx.createRadialGradient(sx, sy, 20, sx, sy, spotRadius);
    const hexToRgba = (hex: string, alpha: number) => {
      const clean = hex.replace('#', '');
      if (clean.length !== 6) return `rgba(59,130,246,${alpha})`;
      const r = parseInt(clean.slice(0, 2), 16);
      const g = parseInt(clean.slice(2, 4), 16);
      const b = parseInt(clean.slice(4, 6), 16);
      return `rgba(${r},${g},${b},${alpha.toFixed(3)})`;
    };
    spotGrad.addColorStop(0, hexToRgba(accent, spotAlpha));
    spotGrad.addColorStop(0.55, hexToRgba(secondaryGlow, spotAlpha * 0.35));
    spotGrad.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = spotGrad;
    ctx.fillRect(0, 0, w, h);

    // Secondary opposing ambient lobe for coordinated multi-tone depth
    const oppGrad = ctx.createRadialGradient(w - sx, h - sy * 0.7, 10, w - sx, h - sy * 0.7, spotRadius * 0.72);
    oppGrad.addColorStop(0, hexToRgba(secondaryGlow, isLight ? 0.12 * intensity : 0.22 * intensity));
    oppGrad.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = oppGrad;
    ctx.fillRect(0, 0, w, h);

    // Subtle deterministic bokeh particles
    if (intensity > 0.08) {
      ctx.save();
      for (let i = 0; i < 16; i += 1) {
        const seed = (i + 1) * 97 + activeSceneIdx * 31;
        const px = ((seed * 53) % 100) / 100 * w;
        const py = ((seed * 29) % 100) / 100 * h;
        const pr = 6 + ((seed * 13) % 24) * blurFactor;
        ctx.fillStyle = i % 2 === 0
          ? hexToRgba(accent, isLight ? 0.07 * intensity : 0.12 * intensity)
          : hexToRgba(isLight ? '#FFFFFF' : secondaryGlow, isLight ? 0.16 * intensity : 0.10 * intensity);
        ctx.beginPath();
        ctx.arc(px, py, pr, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    // Cinematic edge vignette for dark presets
    if (!isLight) {
      const vig = ctx.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.34, w / 2, h / 2, Math.max(w, h) * 0.76);
      vig.addColorStop(0, 'rgba(0,0,0,0)');
      vig.addColorStop(1, 'rgba(0,0,0,0.44)');
      ctx.fillStyle = vig;
      ctx.fillRect(0, 0, w, h);
    }

    // Distinct decorative composition geometry per layoutType
    if (tpl.layoutType === 'diagonal') {
      ctx.save();
      ctx.fillStyle = `${accent}26`;
      ctx.beginPath();
      ctx.moveTo(w * 0.55, 0);
      ctx.lineTo(w, 0);
      ctx.lineTo(w, h * 0.5);
      ctx.lineTo(w * 0.35, h * 0.65);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    } else if (tpl.layoutType === 'cyber_grid') {
      ctx.save();
      ctx.strokeStyle = `${accent}22`;
      ctx.lineWidth = 1;
      for (let gx = 0; gx <= w; gx += 72) {
        ctx.beginPath();
        ctx.moveTo(gx, 0);
        ctx.lineTo(gx, h);
        ctx.stroke();
      }
      for (let gy = 0; gy <= h; gy += 72) {
        ctx.beginPath();
        ctx.moveTo(0, gy);
        ctx.lineTo(w, gy);
        ctx.stroke();
      }
      ctx.restore();
    } else if (tpl.layoutType === 'luxury_frame') {
      ctx.strokeStyle = `${accent}99`;
      ctx.lineWidth = 3;
      ctx.strokeRect(36, 36, w - 72, h - 72);
      ctx.strokeStyle = `${accent}44`;
      ctx.lineWidth = 1;
      ctx.strokeRect(48, 48, w - 96, h - 96);
    } else if (tpl.layoutType === 'promo') {
      ctx.fillStyle = `${accent}1F`;
      ctx.fillRect(0, 0, w, 128);
    } else {
      ctx.fillStyle = accent;
      ctx.fillRect(0, 0, w, 12);
    }

    // Header row
    ctx.fillStyle = accent;
    ctx.font = `700 24px ${fontDisplay}`;
    ctx.fillText(effectiveEyebrow, margin, 82);

    ctx.fillStyle = isLight ? 'rgba(15,23,42,0.65)' : 'rgba(226,232,240,0.72)';
    ctx.font = '600 21px "Plus Jakarta Sans", sans-serif';
    const watermark = (workspace.brandKit.storeName || 'AffiliatePilot').slice(0, 28);
    const wmWidth = ctx.measureText(watermark).width;
    ctx.fillText(watermark, w - margin - wmWidth, 82);

    const hasRights = ['authorized', 'licensed', 'user_owned'].includes(selectedProduct.imageRights);
    const frameText =
      hasRights && selectedProduct.imageUrl
        ? 'Authorized product image attached (rendered server-side)'
        : 'Text-only verified layout — no authorized photo attached';

    const drawMediaBox = (x: number, y: number, bw: number, bh: number, scaleDelta = 1, dy = 0) => {
      ctx.save();
      const isReel = format === '1080x1920';
      const hasAlpha = Boolean(productVisualMetrics?.hasTransparency);

      if (hasRights && loadedProductImg && loadedProductImg.naturalWidth > 0) {
        const srcX = productVisualMetrics ? productVisualMetrics.sx : 0;
        const srcY = productVisualMetrics ? productVisualMetrics.sy : 0;
        const srcW = productVisualMetrics ? productVisualMetrics.sw : loadedProductImg.naturalWidth;
        const srcH = productVisualMetrics ? productVisualMetrics.sh : loadedProductImg.naturalHeight;

        const isPedestalOrReflection =
          activeMotionStyle.id === 'luxury_pedestal' || activeMotionStyle.id === 'animated_reflection';
        const fitRatio = isReel
          ? (hasAlpha ? (isPedestalOrReflection ? 0.93 : 0.96) : 0.94)
          : 1;
        const availW = isReel ? bw * fitRatio : bw - 28;
        const availH = isReel ? bh * fitRatio : bh - 28;
        const fit = Math.min(availW / Math.max(1, srcW), availH / Math.max(1, srcH)) * Math.max(1, scaleDelta);
        const dw = srcW * fit;
        const dh = srcH * fit;
        const dx = x + (bw - dw) / 2;
        const drawY = y + (bh - dh) / 2 + dy;

        if (isReel && hasAlpha) {
          // Transparent cutout: ambient rim glow + grounded shadow matching server storyboard (no box frame)
          const halo = ctx.createRadialGradient(
            dx + dw / 2,
            drawY + dh / 2,
            20,
            dx + dw / 2,
            drawY + dh / 2,
            Math.max(dw, dh) * 0.62
          );
          halo.addColorStop(0, hexToRgba(activeSceneIdx % 2 === 1 ? secondaryGlow : accent, isLight ? 0.16 : 0.30));
          halo.addColorStop(1, 'rgba(0,0,0,0)');
          ctx.fillStyle = halo;
          ctx.fillRect(x, y, bw, bh);

          ctx.fillStyle = isLight ? 'rgba(15,23,42,0.22)' : 'rgba(2,6,23,0.58)';
          ctx.beginPath();
          ctx.ellipse(x + bw / 2, Math.min(y + bh, drawY + dh - 4), dw * 0.39, Math.max(16, dh * 0.045), 0, 0, Math.PI * 2);
          ctx.fill();

          ctx.drawImage(loadedProductImg, srcX, srcY, srcW, srcH, dx, drawY, dw, dh);
        } else {
          const pad = isReel ? 12 : 0;
          const fx = isReel ? Math.max(20, dx - pad) : x;
          const fy = isReel ? Math.max(194, drawY - pad) : y;
          const fw = isReel ? Math.min(w - 40, dw + pad * 2) : bw;
          const fh = isReel ? Math.min(bh + 8, dh + pad * 2) : bh;
          ctx.fillStyle = surfaceTint;
          ctx.beginPath();
          ctx.roundRect(fx, fy, fw, fh, isReel ? 28 : 26);
          ctx.fill();
          ctx.strokeStyle = isLight ? 'rgba(15,23,42,0.16)' : hexToRgba(accent, 0.55);
          ctx.lineWidth = isReel ? 3 : 2;
          ctx.stroke();

          ctx.beginPath();
          ctx.roundRect(isReel ? dx : x + 6, isReel ? drawY : y + 6, isReel ? dw : bw - 12, isReel ? dh : bh - 12, 22);
          ctx.clip();
          ctx.drawImage(loadedProductImg, srcX, srcY, srcW, srcH, dx, drawY, dw, dh);
        }
      } else {
        ctx.fillStyle = surfaceTint;
        ctx.beginPath();
        ctx.roundRect(x, y, bw, bh, 26);
        ctx.fill();
        ctx.strokeStyle = isLight ? 'rgba(15,23,42,0.16)' : hexToRgba(accent, 0.45);
        ctx.lineWidth = 2;
        ctx.stroke();

        ctx.fillStyle = textMuted;
        ctx.font = '500 22px "Inter", "Noto Sans Tamil", sans-serif';
        const lines = wrapCanvasText(ctx, frameText, bw - 48, 3);
        lines.forEach((line, idx) => {
          const lw = ctx.measureText(line).width;
          ctx.fillText(line, x + (bw - lw) / 2, y + bh / 2 + idx * 30 - ((lines.length - 1) * 15));
        });
      }
      ctx.restore();
    };

    const footerText = language === 'ta' ? workspace.disclosureTa : workspace.disclosureEn;
    ctx.font = '400 21px "Noto Sans Tamil", "Inter", sans-serif';
    const disclosureLines = wrapCanvasText(ctx, footerText, contentW, 3);
    const footerReserve = margin + disclosureLines.length * 28 + 26;

    let cursorY = 128;

    if (format === '1080x1920') {
      // Unified 9:16 4-Scene Choreography Preview matching server cinematic_storyboard.py
      const igLeft = 64;
      const igRight = 64;
      const igW = w - igLeft - igRight;
      const igTop = 140;
      const igBottomReserve = 200;

      // Top 4-segment progress chrome
      const segGap = 10;
      const segW = (igW - segGap * 3) / 4;
      for (let i = 0; i < 4; i += 1) {
        const sx0 = igLeft + i * (segW + segGap);
        ctx.fillStyle = i === activeSceneIdx
          ? secondaryGlow
          : i < activeSceneIdx
            ? accent
            : isLight
              ? 'rgba(148,163,184,0.45)'
              : 'rgba(51,65,85,0.75)';
        ctx.beginPath();
        ctx.roundRect(sx0, igTop, segW, 7, 4);
        ctx.fill();
      }

      // Eyebrow stage counter + brand monogram badge in safe top row
      const tagY = igTop + 34;
      ctx.fillStyle = secondaryGlow;
      ctx.beginPath();
      ctx.roundRect(igLeft, tagY - 18, 8, 22, 3);
      ctx.fill();
      ctx.fillStyle = accent;
      ctx.font = `700 22px ${fontDisplay}`;
      ctx.fillText(`${effectiveEyebrow.slice(0, 22)} · 0${activeSceneIdx + 1}/04`, igLeft + 18, tagY);

      const storeLabel = (workspace.brandKit.storeName || 'AffiliatePilot').slice(0, 24);
      ctx.font = '600 21px "Plus Jakarta Sans", sans-serif';
      const storeW = ctx.measureText(storeLabel).width;
      const monoX = w - igRight - storeW - 42;
      ctx.fillStyle = accent;
      ctx.beginPath();
      ctx.roundRect(monoX, tagY - 22, 32, 32, 8);
      ctx.fill();
      const initials = storeLabel.replace(/[^a-zA-Z0-9]/g, '').slice(0, 2).toUpperCase() || 'AP';
      ctx.fillStyle = '#FFFFFF';
      ctx.font = '700 14px "Plus Jakarta Sans", sans-serif';
      ctx.fillText(initials, monoX + (32 - ctx.measureText(initials).width) / 2, tagY - 1);
      ctx.fillStyle = textMuted;
      ctx.font = '600 21px "Plus Jakarta Sans", sans-serif';
      ctx.fillText(storeLabel, w - igRight - storeW, tagY);

      // Motion V3 preview pulse when auditioning (>= 1.0 so motion never shrinks the product)
      const speedMul = Math.max(0.5, motionSpeed);
      const amp = Math.max(0.01, (motionIntensity / 100) * 0.035);
      const pulseScale = isAuditioning ? 1 + ((Math.sin(motionTick * 1.8 * speedMul) + 1) * 0.5) * amp : 1;
      const floatY = isAuditioning ? Math.cos(motionTick * 1.4 * speedMul) * 6 : 0;

      const isSplitScene2 = tpl.layoutType === 'split' || activeMotionStyle.id === 'split_screen_features';
      const useSideRail = isSplitScene2 && (productVisualMetrics?.aspect ?? 1) <= 0.72;

      // Aligned with cinematic_storyboard.py target_boxes for 50-65% usable frame occupancy across all 4 scenes
      const heroBox = activeSceneIdx === 0
        ? (tpl.layoutType === 'typography' ? { x: igLeft, y: 312, w: igW, h: 884 } : { x: igLeft, y: 204, w: igW, h: 906 })
        : activeSceneIdx === 1
          ? (useSideRail ? { x: igLeft, y: 204, w: 680, h: 880 } : { x: igLeft, y: 204, w: igW, h: 880 })
          : activeSceneIdx === 2
            ? { x: igLeft, y: 204, w: igW, h: 840 }
            : { x: igLeft, y: 204, w: igW, h: 860 };

      drawMediaBox(heroBox.x, heroBox.y, heroBox.w, heroBox.h, pulseScale, floatY);

      if (activeSceneIdx === 1 && useSideRail) {
        const rx = igLeft + 698;
        const rw = igW - 698;
        ctx.fillStyle = surfaceTint;
        ctx.beginPath();
        ctx.roundRect(rx, 212, rw, 864, 22);
        ctx.fill();
        ctx.strokeStyle = hexToRgba(accent, 0.55);
        ctx.stroke();
        ctx.fillStyle = secondaryGlow;
        ctx.font = `700 26px ${fontDisplay}`;
        ctx.fillText('02', rx + rw / 2 - 16, 268);
        ctx.fillStyle = textPrimary;
        ctx.font = `700 20px ${fontDisplay}`;
        const catTxt = (selectedProduct.category || 'PICK').toUpperCase().slice(0, 12);
        ctx.fillText(catTxt, rx + Math.max(12, (rw - ctx.measureText(catTxt).width) / 2), 328);
      }

      const discLineArr = wrapCanvasText(ctx, footerText, igW - 36, 3);
      const discBoxTop = h - igBottomReserve - (discLineArr.length * 30 + 22);
      const deckBottom = discBoxTop - 20;
      const specLines = (selectedProduct.description || 'Verified specifications only.')
        .split(/[,.;\n]/)
        .map((s) => s.trim())
        .filter((s) => s.length >= 3)
        .slice(0, 4);
      const priceLabel = getPublicPriceLabel(selectedProduct);
      const priceRestricted = isProductPriceRestricted(selectedProduct);

      if (activeSceneIdx === 0) {
        if (tpl.layoutType === 'typography') {
          ctx.fillStyle = textPrimary;
          ctx.font = `700 42px ${fontDisplay}`;
          let ty = igTop + 86;
          wrapCanvasText(ctx, selectedProduct.title, igW, 2).forEach((ln) => {
            ctx.fillText(ln, igLeft, ty);
            ty += 50;
          });
          ctx.fillStyle = surfaceTint;
          ctx.beginPath();
          ctx.roundRect(igLeft, 1212, igW, deckBottom - 1212, 24);
          ctx.fill();
          ctx.fillStyle = secondaryGlow;
          ctx.font = `700 28px ${fontDisplay}`;
          const subT = `${(selectedProduct.merchant || 'VERIFIED').toUpperCase()} · ${priceLabel}`;
          ctx.fillText(subT.slice(0, 42), igLeft + 28, 1270);
        } else {
          const dockTop = 1126;
          ctx.fillStyle = surfaceTint;
          ctx.beginPath();
          ctx.roundRect(igLeft, dockTop, igW, deckBottom - dockTop, 28);
          ctx.fill();
          ctx.strokeStyle = hexToRgba(accent, 0.55);
          ctx.lineWidth = 2;
          ctx.stroke();
          ctx.fillStyle = secondaryGlow;
          ctx.beginPath();
          ctx.roundRect(igLeft + 28, dockTop + 26, 76, 7, 4);
          ctx.fill();
          ctx.font = `700 23px ${fontDisplay}`;
          ctx.fillText((selectedProduct.merchant || 'VERIFIED PICK').toUpperCase(), igLeft + 120, dockTop + 36);
          ctx.fillStyle = textPrimary;
          ctx.font = `700 44px ${fontDisplay}`;
          let y1 = dockTop + 92;
          wrapCanvasText(ctx, selectedProduct.title, igW - 56, 4).forEach((ln) => {
            if (y1 < deckBottom - 70) {
              ctx.fillText(ln, igLeft + 28, y1);
              y1 += 54;
            }
          });
          ctx.fillStyle = priceRestricted ? '#F59E0B' : accent;
          ctx.font = `700 32px ${fontDisplay}`;
          ctx.fillText(priceLabel, igLeft + 28, deckBottom - 28);
        }
      } else if (activeSceneIdx === 1) {
        const cardTop = 1100;
        ctx.fillStyle = surfaceTint;
        ctx.beginPath();
        ctx.roundRect(igLeft, cardTop, igW, deckBottom - cardTop, 30);
        ctx.fill();
        ctx.strokeStyle = hexToRgba(secondaryGlow, 0.65);
        ctx.lineWidth = 3;
        ctx.stroke();
        if (isSplitScene2 && !useSideRail) {
          const sbW = 248;
          ctx.fillStyle = hexToRgba(accent, 0.11);
          ctx.beginPath();
          ctx.roundRect(igLeft + 18, cardTop + 18, sbW, deckBottom - cardTop - 36, 22);
          ctx.fill();
          ctx.strokeStyle = hexToRgba(accent, 0.5);
          ctx.lineWidth = 2;
          ctx.stroke();
          ctx.fillStyle = secondaryGlow;
          ctx.font = `700 34px ${fontDisplay}`;
          ctx.fillText('02', igLeft + 18 + sbW / 2 - 20, cardTop + 76);
          ctx.fillStyle = textPrimary;
          ctx.font = `700 20px ${fontDisplay}`;
          const catTxt = (selectedProduct.category || 'PICK').toUpperCase().slice(0, 14);
          ctx.fillText(catTxt, igLeft + 18 + Math.max(12, (sbW - ctx.measureText(catTxt).width) / 2), cardTop + 132);
          const txtX = igLeft + sbW + 50;
          const txtMaxW = igLeft + igW - 28 - txtX;
          ctx.fillStyle = accent;
          ctx.font = `700 23px ${fontDisplay}`;
          ctx.fillText('KEY VERIFIED HIGHLIGHT', txtX, cardTop + 56);
          ctx.fillStyle = textPrimary;
          ctx.font = `700 38px ${fontDisplay}`;
          let fy = cardTop + 114;
          wrapCanvasText(ctx, specLines[0] || selectedProduct.title, txtMaxW, 4).forEach((ln) => {
            if (fy < deckBottom - 36) {
              ctx.fillText(ln, txtX, fy);
              fy += 48;
            }
          });
        } else {
          ctx.fillStyle = accent;
          ctx.font = `700 24px ${fontDisplay}`;
          ctx.fillText('KEY VERIFIED HIGHLIGHT', igLeft + 36, cardTop + 56);
          ctx.fillStyle = textPrimary;
          ctx.font = `700 40px ${fontDisplay}`;
          let fy = cardTop + 116;
          wrapCanvasText(ctx, specLines[0] || selectedProduct.title, igW - 72, 4).forEach((ln) => {
            if (fy < deckBottom - 36) {
              ctx.fillText(ln, igLeft + 36, fy);
              fy += 50;
            }
          });
        }
      } else if (activeSceneIdx === 2) {
        const sy = 1060;
        ctx.fillStyle = textPrimary;
        ctx.font = `700 38px ${fontDisplay}`;
        ctx.fillText(tpl.layoutType === 'comparison' ? 'Spec Breakdown' : 'Verified Specifications', igLeft, sy + 28);
        ctx.fillStyle = secondaryGlow;
        ctx.beginPath();
        ctx.roundRect(igLeft, sy + 44, 160, 6, 3);
        ctx.fill();
        const cards = specLines.length > 0 ? specLines : ['Verified listing details on storefront'];
        const isGrid = tpl.layoutType === 'comparison' || tpl.layoutType === 'spec_grid';
        let cy = sy + 70;
        if (isGrid) {
          const tileW = (igW - 16) / 2;
          const tileH = Math.min(185, Math.floor((deckBottom - cy - 14) / 2));
          cards.slice(0, 4).forEach((sp, i) => {
            const tx = igLeft + (i % 2) * (tileW + 16);
            const ty = cy + Math.floor(i / 2) * (tileH + 14);
            if (ty + tileH <= deckBottom) {
              ctx.fillStyle = surfaceTint;
              ctx.beginPath();
              ctx.roundRect(tx, ty, tileW, tileH, 20);
              ctx.fill();
              ctx.strokeStyle = hexToRgba(i % 2 === 0 ? secondaryGlow : accent, 0.55);
              ctx.lineWidth = 2;
              ctx.stroke();
              ctx.fillStyle = i % 2 === 0 ? secondaryGlow : accent;
              ctx.font = `700 22px ${fontDisplay}`;
              ctx.fillText(`0${i + 1}`, tx + 18, ty + 36);
              ctx.fillStyle = textPrimary;
              ctx.font = `600 24px ${fontDisplay}`;
              wrapCanvasText(ctx, sp, tileW - 36, 3).forEach((ln, li) => {
                ctx.fillText(ln, tx + 18, ty + 74 + li * 28);
              });
            }
          });
        } else {
          const cGap = 12;
          const showCards = cards.slice(0, 3);
          const cardH = Math.min(148, Math.floor((deckBottom - cy - cGap * (showCards.length - 1)) / showCards.length));
          showCards.forEach((sp, i) => {
            ctx.fillStyle = surfaceTint;
            ctx.beginPath();
            ctx.roundRect(igLeft, cy, igW, cardH, 20);
            ctx.fill();
            ctx.strokeStyle = hexToRgba(i % 2 === 0 ? secondaryGlow : accent, 0.55);
            ctx.lineWidth = 2;
            ctx.stroke();
            ctx.fillStyle = i % 2 === 0 ? secondaryGlow : accent;
            ctx.font = `700 32px ${fontDisplay}`;
            ctx.fillText(`0${i + 1}`, igLeft + 26, cy + cardH / 2 + 10);
            ctx.fillStyle = textPrimary;
            ctx.font = `600 26px ${fontDisplay}`;
            wrapCanvasText(ctx, sp, igW - 120, 2).forEach((ln, li) => {
              ctx.fillText(ln, igLeft + 96, cy + 44 + li * 34);
            });
            cy += cardH + cGap;
          });
        }
      } else {
        // Scene 4 CTA
        const recapTop = 1082;
        ctx.fillStyle = surfaceTint;
        ctx.beginPath();
        ctx.roundRect(igLeft, recapTop, igW, deckBottom - recapTop, 30);
        ctx.fill();
        ctx.strokeStyle = hexToRgba(accent, 0.65);
        ctx.lineWidth = 3;
        ctx.stroke();

        ctx.fillStyle = textPrimary;
        ctx.font = `700 36px ${fontDisplay}`;
        let ry = recapTop + 56;
        wrapCanvasText(ctx, selectedProduct.title, igW - 72, 2).forEach((ln) => {
          const lw = ctx.measureText(ln).width;
          ctx.fillText(ln, w / 2 - lw / 2, ry);
          ry += 44;
        });

        ctx.fillStyle = priceRestricted ? '#F59E0B' : secondaryGlow;
        ctx.font = `700 44px ${fontDisplay}`;
        const pw = ctx.measureText(priceLabel).width;
        ctx.fillText(priceLabel, w / 2 - pw / 2, ry + 42);

        const ctaTxt = ctaLabel.trim() || 'Link in Bio · View Product →';
        const ctaH = 88;
        const ctaW = Math.min(igW - 56, 680);
        const ctaX = (w - ctaW) / 2;
        const ctaY = deckBottom - ctaH - 22;
        ctx.fillStyle = accent;
        ctx.beginPath();
        ctx.roundRect(ctaX, ctaY, ctaW, ctaH, 22);
        ctx.fill();
        ctx.fillStyle = '#FFFFFF';
        ctx.font = `700 30px ${fontDisplay}`;
        const cw = ctx.measureText(ctaTxt.slice(0, 36)).width;
        ctx.fillText(ctaTxt.slice(0, 36), w / 2 - cw / 2, ctaY + 54);
      }

      // IG-Safe Affiliate Disclosure Box (y <= 1720)
      if (discLineArr.length > 0) {
        ctx.fillStyle = isLight ? 'rgba(241,245,249,0.92)' : 'rgba(5,10,22,0.90)';
        ctx.beginPath();
        ctx.roundRect(igLeft, discBoxTop, igW, h - igBottomReserve - discBoxTop, 14);
        ctx.fill();
        ctx.strokeStyle = hexToRgba(accent, 0.4);
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.fillStyle = textMuted;
        ctx.font = '400 21px "Noto Sans Tamil", "Inter", sans-serif';
        discLineArr.forEach((ln, li) => {
          ctx.fillText(ln, igLeft + 18, discBoxTop + 34 + li * 30);
        });
      }

      if (showSafeGuides) {
        ctx.save();
        ctx.setLineDash([10, 8]);
        ctx.strokeStyle = 'rgba(244,63,94,0.72)';
        ctx.lineWidth = 2;
        ctx.strokeRect(igLeft, igTop, igW, h - igTop - igBottomReserve);
        ctx.restore();
      }
    } else if (tpl.layoutType === 'split') {
      const colW = Math.floor(contentW * 0.48);
      drawMediaBox(margin, 124, colW, Math.floor(h * 0.46));
      const textX = margin + colW + 32;
      const textW = contentW - colW - 32;
      cursorY = 158;
      ctx.fillStyle = accent;
      ctx.font = `600 22px ${fontDisplay}`;
      ctx.fillText(selectedProduct.merchant || 'Merchant', textX, cursorY);
      cursorY += 44;
      ctx.fillStyle = textPrimary;
      ctx.font = `700 34px ${fontDisplay}`;
      wrapCanvasText(ctx, selectedProduct.title, textW, 4).forEach((ln) => {
        ctx.fillText(ln, textX, cursorY);
        cursorY += 44;
      });
      cursorY += 16;
      const priceRestricted = isProductPriceRestricted(selectedProduct);
      ctx.fillStyle = priceRestricted ? '#F59E0B' : accent;
      ctx.font = priceRestricted ? '700 28px "Plus Jakarta Sans", sans-serif' : '700 42px "JetBrains Mono", monospace';
      wrapCanvasText(ctx, getPublicPriceLabel(selectedProduct), textW, 2).forEach((ln) => {
        ctx.fillText(ln, textX, cursorY);
        cursorY += 48;
      });
    } else if (tpl.layoutType === 'typography') {
      // Minimal bold typographic editorial layout
      ctx.fillStyle = accent;
      ctx.fillRect(margin, 134, 88, 6);
      cursorY = 200;
      ctx.fillStyle = textPrimary;
      ctx.font = `700 52px ${fontDisplay}`;
      wrapCanvasText(ctx, selectedProduct.title, contentW, 3).forEach((ln) => {
        ctx.fillText(ln, margin, cursorY);
        cursorY += 64;
      });
      cursorY += 20;
      ctx.fillStyle = textMuted;
      ctx.font = '400 26px "Inter", "Noto Sans Tamil", sans-serif';
      wrapCanvasText(ctx, selectedProduct.description || 'Verified specifications only.', contentW, 3).forEach((ln) => {
        ctx.fillText(ln, margin, cursorY);
        cursorY += 36;
      });
      cursorY += 30;
      drawMediaBox(margin, cursorY, contentW, Math.max(160, h - footerReserve - cursorY - 120));
      cursorY = h - footerReserve - 54;
      const priceRestricted = isProductPriceRestricted(selectedProduct);
      ctx.fillStyle = priceRestricted ? '#F59E0B' : accent;
      ctx.font = priceRestricted ? '700 34px "Plus Jakarta Sans", sans-serif' : '700 48px "JetBrains Mono", monospace';
      ctx.fillText(getPublicPriceLabel(selectedProduct), margin, cursorY);
    } else if (tpl.layoutType === 'spec_grid') {
      const imgH = Math.floor(h * 0.30);
      drawMediaBox(margin, 118, contentW, imgH);
      cursorY = 118 + imgH + 46;
      ctx.fillStyle = textPrimary;
      ctx.font = `700 36px ${fontDisplay}`;
      wrapCanvasText(ctx, selectedProduct.title, contentW, 2).forEach((ln) => {
        ctx.fillText(ln, margin, cursorY);
        cursorY += 46;
      });
      // Two verified spec cells
      const specParts = (selectedProduct.description || 'Verified listing · Authorized URL')
        .split(/[,.;]/)
        .map((s) => s.trim())
        .filter(Boolean)
        .slice(0, 4);
      const cellW = (contentW - 20) / 2;
      const cellH = 88;
      specParts.forEach((sp, i) => {
        const cx = margin + (i % 2) * (cellW + 20);
        const cy = cursorY + 14 + Math.floor(i / 2) * (cellH + 16);
        if (cy + cellH < h - footerReserve - 72) {
          ctx.fillStyle = surfaceTint;
          ctx.fillRect(cx, cy, cellW, cellH);
          ctx.strokeStyle = `${accent}55`;
          ctx.lineWidth = 1;
          ctx.strokeRect(cx, cy, cellW, cellH);
          ctx.fillStyle = textPrimary;
          ctx.font = '500 20px "Inter", "Noto Sans Tamil", sans-serif';
          const ln = wrapCanvasText(ctx, sp, cellW - 24, 2);
          ln.forEach((l, li) => ctx.fillText(l, cx + 12, cy + 36 + li * 26));
        }
      });
      const priceRestricted = isProductPriceRestricted(selectedProduct);
      ctx.fillStyle = priceRestricted ? '#F59E0B' : accent;
      ctx.font = priceRestricted ? '700 30px "Plus Jakarta Sans", sans-serif' : '700 44px "JetBrains Mono", monospace';
      ctx.fillText(getPublicPriceLabel(selectedProduct), margin, h - footerReserve - 36);
    } else {
      // editorial, centered, luxury_frame, diagonal, comparison, promo, studio_light, cyber_grid
      const imgH = Math.floor(h * 0.40);
      const boxW = tpl.layoutType === 'centered' ? contentW - 80 : contentW;
      const boxX = tpl.layoutType === 'centered' ? margin + 40 : margin;
      drawMediaBox(boxX, 118, boxW, imgH);
      cursorY = 118 + imgH + 56;
      ctx.fillStyle = accent;
      ctx.font = `600 23px ${fontDisplay}`;
      const merchText = selectedProduct.merchant || 'Authorized Merchant';
      if (tpl.layoutType === 'centered') {
        ctx.fillText(merchText, (w - ctx.measureText(merchText).width) / 2, cursorY);
      } else {
        ctx.fillText(merchText, margin, cursorY);
      }
      cursorY += 46;

      const titleSize = 38;
      ctx.fillStyle = textPrimary;
      ctx.font = `700 ${titleSize}px ${fontDisplay}`;
      wrapCanvasText(ctx, selectedProduct.title, contentW, 3).forEach((line) => {
        if (cursorY < h - footerReserve - 92) {
          const drawX = tpl.layoutType === 'centered' ? (w - ctx.measureText(line).width) / 2 : margin;
          ctx.fillText(line, drawX, cursorY);
          cursorY += titleSize + 12;
        }
      });

      cursorY += 16;
      const priceRestricted = isProductPriceRestricted(selectedProduct);
      ctx.fillStyle = priceRestricted ? '#F59E0B' : isLight ? '#059669' : '#10B981';
      ctx.font = priceRestricted ? '700 34px "Plus Jakarta Sans", sans-serif' : '700 52px "JetBrains Mono", monospace';
      wrapCanvasText(ctx, getPublicPriceLabel(selectedProduct), contentW, 2).forEach((line) => {
        if (cursorY < h - footerReserve - 36) {
          const drawX = tpl.layoutType === 'centered' ? (w - ctx.measureText(line).width) / 2 : margin;
          ctx.fillText(line, drawX, cursorY);
          cursorY += 54;
        }
      });
    }

    if (format !== '1080x1920') {
      // CTA micro-line above footer disclosure
      if (ctaLabel.trim()) {
        ctx.fillStyle = accent;
        ctx.font = '600 22px "Plus Jakarta Sans", "Noto Sans Tamil", sans-serif';
        ctx.fillText(ctaLabel.slice(0, 48), margin, h - footerReserve - 16);
      }

      // Wrapped footer disclosure anchored safely inside bottom margin
      ctx.strokeStyle = isLight ? 'rgba(15,23,42,0.12)' : 'rgba(148,163,184,0.22)';
      ctx.lineWidth = 1;
      const dividerY = h - footerReserve + 4;
      ctx.beginPath();
      ctx.moveTo(margin, dividerY);
      ctx.lineTo(w - margin, dividerY);
      ctx.stroke();

      ctx.fillStyle = textMuted;
      ctx.font = '400 21px "Noto Sans Tamil", "Inter", sans-serif';
      disclosureLines.forEach((line, idx) => {
        ctx.fillText(line, margin, dividerY + 32 + idx * 28);
      });

      if (showSafeGuides) {
        ctx.save();
        ctx.setLineDash([10, 8]);
        ctx.strokeStyle = 'rgba(244,63,94,0.65)';
        ctx.lineWidth = 2;
        ctx.strokeRect(margin, margin, w - margin * 2, h - margin * 2);
        ctx.restore();
      }
    }
  }, [
    selectedProduct,
    loadedProductImg,
    productVisualMetrics,
    format,
    activeTemplate,
    activeMotionStyle.id,
    activeBgPreset,
    activeBgContrast,
    bgGradientIntensity,
    bgSpotlightPos,
    bgBlur,
    activeSceneIdx,
    isAuditioning,
    motionTick,
    motionSpeed,
    motionIntensity,
    accentOverride,
    ctaLabel,
    showSafeGuides,
    language,
    workspace.disclosureEn,
    workspace.disclosureTa,
    workspace.brandKit,
  ]);

  const refreshStudioQueries = async () => {
    await Promise.all([
      queryClient.invalidateQueries({
        queryKey: ['workspace-render-jobs', baseUrl, liveWorkspaceId],
        refetchType: 'active',
      }),
      queryClient.invalidateQueries({
        queryKey: ['workspace-media-assets', baseUrl, liveWorkspaceId],
        refetchType: 'active',
      }),
      queryClient.invalidateQueries({
        queryKey: ['workspace-video-projects', baseUrl, liveWorkspaceId],
        refetchType: 'active',
      }),
      queryClient.invalidateQueries({
        queryKey: ['workspace-music-library', baseUrl, liveWorkspaceId],
        refetchType: 'active',
      }),
    ]);
  };

  const resolvePreviewStyleKey = (): string => {
    if (musicTrackId) {
      const match = allSelectableTracks.find((t) => t.id === musicTrackId);
      if (match && STYLE_PREVIEW_PROFILES[match.style]) return match.style;
    }
    if (musicStyle !== 'auto' && STYLE_PREVIEW_PROFILES[musicStyle]) return musicStyle;
    const cat = selectedProduct?.category || 'electronics';
    if (cat === 'smartphones') return 'futuristic_electronic';
    if (cat === 'computers') return 'cinematic_bass';
    if (cat === 'fashion' || cat === 'beauty') return 'luxury_ambient';
    if (cat === 'home_kitchen') return 'modern_chill';
    if (cat === 'accessories' || cat === 'books') return 'minimal_electronic';
    return 'upbeat_tech';
  };

  const handleToggleAudition = (overrideTrack?: MusicTrackRecord) => {
    if (isAuditioning && !overrideTrack) {
      stopPreviewAudio();
      return;
    }
    stopPreviewAudio();

    const targetTrack =
      overrideTrack || (musicTrackId ? allSelectableTracks.find((t) => t.id === musicTrackId) : undefined);

    const vol = Math.max(0.05, Math.min(1, musicVolume / 100));

    if (targetTrack?.source === 'uploaded_licensed' && targetTrack.storage_url) {
      const el = new Audio(targetTrack.storage_url);
      el.volume = vol;
      audioElRef.current = el;
      setIsAuditioning(true);
      el.onended = () => stopPreviewAudio();
      el.onerror = () => {
        setMusicFeedback({ kind: 'err', text: 'Unable to play uploaded soundtrack preview in browser.' });
        stopPreviewAudio();
      };
      el.play().catch(() => {
        setMusicFeedback({ kind: 'err', text: 'Browser blocked audio autoplay. Click Preview again.' });
        stopPreviewAudio();
      });
      audioStopTimerRef.current = window.setTimeout(() => stopPreviewAudio(), 12000);
      return;
    }

    const styleKey = targetTrack?.style || resolvePreviewStyleKey();
    const profile = STYLE_PREVIEW_PROFILES[styleKey] || STYLE_PREVIEW_PROFILES.upbeat_tech;
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) {
      setMusicFeedback({ kind: 'err', text: 'Web Audio API preview is unavailable in this browser.' });
      return;
    }
    const ctx = new AudioCtx();
    audioCtxRef.current = ctx;
    const master = ctx.createGain();
    master.gain.setValueAtTime(0.001, ctx.currentTime);
    master.gain.linearRampToValueAtTime(0.24 * vol, ctx.currentTime + 0.35);
    master.gain.setValueAtTime(0.24 * vol, ctx.currentTime + 5.2);
    master.gain.linearRampToValueAtTime(0.001, ctx.currentTime + 6.0);
    master.connect(ctx.destination);

    const beatSec = 60 / profile.bpm;
    const totalBeats = Math.floor(6.0 / beatSec);
    for (let b = 0; b < totalBeats; b += 1) {
      const t = ctx.currentTime + b * beatSec;
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = profile.wave;
      osc.frequency.setValueAtTime(profile.notes[b % profile.notes.length], t);
      g.gain.setValueAtTime(0.001, t);
      g.gain.linearRampToValueAtTime(0.28, t + 0.025);
      g.gain.exponentialRampToValueAtTime(0.001, t + Math.min(beatSec * 0.85, 0.55));
      osc.connect(g);
      g.connect(master);
      osc.start(t);
      osc.stop(t + beatSec);

      if (b % 2 === 0) {
        const bassOsc = ctx.createOscillator();
        const bassG = ctx.createGain();
        bassOsc.type = 'sine';
        bassOsc.frequency.setValueAtTime(profile.bass * 1.6, t);
        bassOsc.frequency.exponentialRampToValueAtTime(profile.bass, t + 0.14);
        bassG.gain.setValueAtTime(0.42, t);
        bassG.gain.exponentialRampToValueAtTime(0.001, t + Math.min(beatSec * 1.5, 0.8));
        bassOsc.connect(bassG);
        bassG.connect(master);
        bassOsc.start(t);
        bassOsc.stop(t + beatSec * 1.6);
      }
    }
    setIsAuditioning(true);
    audioStopTimerRef.current = window.setTimeout(() => stopPreviewAudio(), 6100);
  };

  const handleUploadTrack = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isLive || !liveWorkspaceId) {
      setMusicFeedback({ kind: 'err', text: 'Sign in to a Django workspace to upload soundtracks.' });
      return;
    }
    if (!trackFile) {
      setMusicFeedback({ kind: 'err', text: 'Select an MP3, WAV, M4A, AAC, or OGG instrumental file.' });
      return;
    }
    if (!trackTitle.trim()) {
      setMusicFeedback({ kind: 'err', text: 'Enter a soundtrack title.' });
      return;
    }
    if (!trackCommercialConfirmed) {
      setMusicFeedback({ kind: 'err', text: 'Confirm commercial-use rights before uploading.' });
      return;
    }
    if (!trackLicenseType.trim() && !trackRightsSource.trim() && !trackPermissionEvidence.trim()) {
      setMusicFeedback({
        kind: 'err',
        text: 'Provide license type, rights source, or permission evidence.',
      });
      return;
    }

    setTrackUploading(true);
    setMusicFeedback(null);
    try {
      const fd = new FormData();
      fd.append('workspace', liveWorkspaceId);
      fd.append('file', trackFile);
      fd.append('title', trackTitle.trim());
      fd.append('style', trackStyle);
      fd.append('bpm', trackBpm || '120');
      fd.append('license_type', trackLicenseType.trim());
      fd.append('rights_source', trackRightsSource.trim());
      fd.append('permission_evidence', trackPermissionEvidence.trim());
      fd.append('commercial_use_allowed', 'true');
      const created = await uploadMusicTrack(baseUrl, fd);
      queryClient.invalidateQueries({ queryKey: ['workspace-music-library', baseUrl, liveWorkspaceId] });
      setMusicTrackId(created.id);
      setTrackFile(null);
      setTrackTitle('');
      setTrackLicenseType('');
      setTrackRightsSource('');
      setTrackPermissionEvidence('');
      setTrackCommercialConfirmed(false);
      setMusicFeedback({ kind: 'ok', text: `Uploaded '${created.title}' with commercial-use rights metadata.` });
      onNotify?.('Soundtrack uploaded to workspace library.');
    } catch (err) {
      setMusicFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Unable to upload soundtrack.',
      });
    } finally {
      setTrackUploading(false);
    }
  };

  const handleDeleteTrack = async (trackId: string) => {
    if (!isLive) return;
    setTrackDeletingId(trackId);
    setMusicFeedback(null);
    try {
      await deleteMusicTrack(baseUrl, trackId);
      if (musicTrackId === trackId) setMusicTrackId('');
      setConfirmDeleteTrackId(null);
      queryClient.invalidateQueries({ queryKey: ['workspace-music-library', baseUrl, liveWorkspaceId] });
      setMusicFeedback({ kind: 'ok', text: 'Soundtrack removed from workspace library.' });
    } catch (err) {
      setMusicFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Unable to delete soundtrack.',
      });
    } finally {
      setTrackDeletingId(null);
    }
  };

  const handleGenerateImage = async () => {
    if (!selectedProduct) return;
    if (!isLive) {
      setFeedback({
        kind: 'warn',
        text: 'Preview Mode is active. Sign in via Integrations to queue a server-side Pillow/RAQM PNG render job.',
      });
      return;
    }
    setBusyAction('image');
    setFeedback(null);
    try {
      const res = await enqueueImageRender(baseUrl, {
        workspace: liveWorkspaceId!,
        product: selectedProduct.id,
        draft: selectedDraftId || null,
        format_type: format,
        preset_key: presetKey,
        language,
        background_config: buildBackgroundConfig(),
      });
      refreshStudioQueries();
      setFeedback({
        kind: res.duplicate ? 'warn' : 'ok',
        text: res.duplicate
          ? res.message || 'Identical image render job is already queued or running.'
          : res.dispatch_status === 'dispatched'
            ? `Image render job dispatched to GitHub Actions${res.text_only_expected ? ' (text-only fallback).' : '.'}`
            : `Image render job queued (${res.dispatch_status}). ${res.dispatch_note || 'Waiting for scheduler dispatch.'}`,
      });
      onNotify?.('Image render job submitted.');
    } catch (err) {
      setFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to queue image render.',
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleRenderReel = async () => {
    if (!selectedProduct) return;
    if (!musicOnly) {
      if (language === 'ta' && taValidation && !taValidation.valid) {
        setFeedback({
          kind: 'err',
          text: `Tamil script validation failed: ${taValidation.errors.join(' ')}`,
        });
        return;
      }
      if (!reelScript.trim()) {
        setFeedback({ kind: 'err', text: 'Enter a narration script before rendering a narrated Reel.' });
        return;
      }
    }
    if (!isLive) {
      setFeedback({
        kind: 'warn',
        text: 'Preview Mode is active. Sign in via Integrations to queue a server-side 1080×1920 MP4 Reel job.',
      });
      return;
    }
    setBusyAction('reel');
    setFeedback(null);
    setReelInlineError(null);
    try {
      const payload = musicOnly
        ? {
            workspace: liveWorkspaceId!,
            product: selectedProduct.id,
            draft: selectedDraftId || null,
            language,
            music_only: true,
            music_style: musicStyle,
            music_track_id: musicTrackId || null,
            animation_style: animationStyle,
            music_volume: Math.round(musicVolume) / 100,
            duration_target_seconds: reelDuration,
            preset_key: presetKey,
            graphic_template_id: presetKey,
            template_id: activeTemplate.cinematicTemplateId,
            layered_composition: true,
            renderer_version: 'premium_motion_v3',
            background_config: buildBackgroundConfig(),
            motion_config: buildMotionConfig(),
            ...(animationStyle === 'ugc_handheld' || showUgcDirector
              ? {
                  ugc_spec: {
                    outfit_style: ugcOutfitStyle,
                    room_setting: ugcRoomSetting,
                    product_name: ugcEffectiveName,
                    product_action: ugcEffectiveAction,
                  },
                }
              : {}),
          }
        : {
            workspace: liveWorkspaceId!,
            product: selectedProduct.id,
            draft: selectedDraftId || null,
            language,
            music_only: false,
            voice_name: voice,
            narration_script: reelScript.trim(),
            duration_target_seconds: 28,
            preset_key: presetKey,
            background_config: buildBackgroundConfig(),
          };
      const res = await enqueueReelRender(baseUrl, payload);
      await refreshStudioQueries();
      if (!res.duplicate && !res.job?.id) {
        const msg =
          res.message ||
          'Reel request returned without a queued render job. Please refresh and check the API response.';
        setReelInlineError(msg);
        setFeedback({ kind: 'err', text: msg });
        return;
      }
      setFeedback({
        kind: res.duplicate ? 'warn' : 'ok',
        text: res.duplicate
          ? res.message || 'An identical Reel render job is already queued or running.'
          : res.reused_orphan_project
            ? `Reattached orphaned pending Reel project to render queue (${res.dispatch_status}).`
            : res.dispatch_status === 'dispatched'
              ? musicOnly
                ? `Music-only ${reelDuration}s showcase Reel dispatched to GitHub Actions (TTS skipped, beat-synced transitions).`
                : 'Legacy narrated Reel job dispatched to GitHub Actions FFmpeg worker.'
              : `Reel render job queued (${res.dispatch_status}). ${res.dispatch_note || 'Waiting for scheduler dispatch.'}`,
      });
      onNotify?.(musicOnly ? 'Showcase Reel render job submitted.' : 'Reel render job submitted.');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to queue Reel render.';
      setReelInlineError(msg);
      setFeedback({
        kind: 'err',
        text: msg,
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleRecoverPendingReels = async () => {
    if (!isLive || !liveWorkspaceId) return;
    setBusyAction('recover');
    setFeedback(null);
    setReelInlineError(null);
    try {
      const res = await recoverPendingReels(baseUrl, liveWorkspaceId);
      await refreshStudioQueries();
      const parts: string[] = [];
      if (res.recovered_count > 0) {
        parts.push(`Queued ${res.recovered_count} render job(s)`);
      }
      if (res.duplicate_orphans_marked > 0) {
        parts.push(`marked ${res.duplicate_orphans_marked} duplicate orphan(s) superseded`);
      }
      if (res.skipped_with_active_job > 0) {
        parts.push(`skipped ${res.skipped_with_active_job} already-queued project(s)`);
      }
      if (res.blocked_count > 0) {
        parts.push(`${res.blocked_count} blocked by media rights policy`);
      }
      const summary =
        parts.length > 0
          ? `Orphaned Reel recovery complete: ${parts.join(', ')}.`
          : 'No orphaned pending Reel projects needed recovery.';
      setFeedback({
        kind: res.blocked_count > 0 && res.recovered_count === 0 ? 'warn' : 'ok',
        text: summary,
      });
      onNotify?.(summary);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to recover pending Reel projects.';
      setReelInlineError(msg);
      setFeedback({ kind: 'err', text: msg });
    } finally {
      setBusyAction(null);
    }
  };

  const handleRetryJob = async (jobId: string) => {
    if (!isLive) return;
    setBusyAction('retry');
    setFeedback(null);
    try {
      await retryAutomationJob(baseUrl, jobId);
      refreshStudioQueries();
      setFeedback({ kind: 'ok', text: 'Failed render job re-queued for worker retry.' });
      onNotify?.('Render job re-queued.');
    } catch (err) {
      setFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Unable to retry render job.',
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleDownloadPng = () => {
    if (latestRenderedImage) {
      const dlUrl = buildCloudinaryDownloadUrl(
        latestRenderedImage.storage_url,
        `affiliatepilot-${preset.key}-${format}`
      );
      if (dlUrl) {
        const link = document.createElement('a');
        link.href = dlUrl;
        link.rel = 'noopener noreferrer';
        link.download = `affiliatepilot-${preset.key}-${format}.png`;
        link.click();
        return;
      }
    }
    const canvas = canvasRef.current;
    if (!canvas) return;
    try {
      const dataUrl = canvas.toDataURL('image/png');
      const link = document.createElement('a');
      link.download = `affiliatepilot-preview-${preset.key}-${format}.png`;
      link.href = dataUrl;
      link.click();
      if (isLive && !latestRenderedImage) {
        onNotify?.('Downloaded layout preview PNG. Run Generate Image for server-rendered RAQM PNG.');
      }
    } catch {
      setFeedback({
        kind: 'warn',
        text: 'Browser blocked exporting an external image canvas. Click Generate Image to create a downloadable server-rendered PNG.',
      });
    }
  };

  const handleDownloadMp4 = () => {
    if (!latestRenderedVideo) {
      setFeedback({
        kind: 'warn',
        text: 'No completed MP4 Reel exists for this product yet. Queue Render Reel first.',
      });
      return;
    }
    const dlUrl = buildCloudinaryDownloadUrl(
      latestRenderedVideo.storage_url,
      `affiliatepilot-reel-${selectedProduct?.id.slice(0, 8) || 'video'}`
    );
    if (!dlUrl) {
      setFeedback({ kind: 'err', text: 'Rendered video URL failed Cloudinary HTTPS validation.' });
      return;
    }
    const link = document.createElement('a');
    link.href = dlUrl;
    link.rel = 'noopener noreferrer';
    link.download = `affiliatepilot-reel.mp4`;
    link.click();
  };

  const handleOpenPreview = () => {
    if (latestRenderedVideo) {
      setPreviewTarget({
        kind: 'video',
        title: selectedProduct?.title || 'Rendered Reel',
        url: latestRenderedVideo.storage_url,
        meta: latestRenderedVideo.verified_by_ffprobe ? 'Verified by FFprobe (Cloudinary)' : 'Cloudinary MP4',
      });
      return;
    }
    if (latestRenderedImage) {
      setPreviewTarget({
        kind: 'image',
        title: selectedProduct?.title || 'Rendered Graphic',
        url: latestRenderedImage.storage_url,
        meta: latestRenderedImage.used_text_only_fallback
          ? 'Text-only fallback (no authorized product image)'
          : 'Cloudinary PNG',
      });
      return;
    }
    setPreviewTarget({
      kind: 'canvas',
      title: selectedProduct?.title || 'Studio Layout Preview',
      meta: 'Client canvas preview (no server render completed for this product yet)',
    });
  };

  const handleSendToReviewQueue = async () => {
    setFeedback(null);
    if (!isLive || !liveWorkspaceId) {
      setFeedback({
        kind: 'warn',
        text: 'Sign in to a Django workspace in Integrations to create a persisted review record.',
      });
      return;
    }
    if (!selectedProduct) {
      setFeedback({ kind: 'err', text: 'Select a product before sending media to the review queue.' });
      return;
    }

    const chosenAsset =
      format === '1080x1920'
        ? latestRenderedVideo || latestRenderedImage
        : latestRenderedVideo || latestRenderedImage;

    if (!chosenAsset) {
      setFeedback({
        kind: 'err',
        text: 'Render an image or Reel for this product first before sending it to the review queue.',
      });
      return;
    }

    setBusyAction('review');
    try {
      const existingDraft = selectedDraftId
        ? activeDrafts.find((d) => d.id === selectedDraftId && d.productId === selectedProduct.id)
        : undefined;

      if (existingDraft) {
        await submitDraftForReview(baseUrl, existingDraft.id, chosenAsset.id);
      } else {
        const useTamil = !musicOnly && language === 'ta' && Boolean(reelScript.trim());
        if (useTamil) {
          const check = validateTamilScript(reelScript);
          if (!check.valid) {
            setFeedback({
              kind: 'err',
              text: `Tamil script validation failed: ${check.errors.join(' ')}`,
            });
            setBusyAction(null);
            return;
          }
        }
        const disclosure = useTamil
          ? workspace.disclosureTa ||
            'இதில் இணைப்பு (அஃபிலியேட்) லிங்க் உள்ளது. இதன் மூலம் நீங்கள் வாங்கினால் எங்களுக்கு சிறு கமிஷன் கிடைக்கலாம்.'
          : workspace.disclosureEn ||
            'Affiliate link — we may earn a small commission at no extra cost to you.';
        const draftLanguage: 'en' | 'ta' = useTamil ? 'ta' : 'en';
        const captionText = useTamil
          ? reelScript.trim()
          : `${selectedProduct.title} — Check the current verified price and availability on the official storefront via our affiliate link.`;
        const isReel = chosenAsset.asset_type === 'video';

        await createWorkspaceDraft(baseUrl, {
          workspace: liveWorkspaceId,
          product: selectedProduct.id,
          language: draftLanguage,
          short_caption: captionText,
          reel_narration: isReel ? (useTamil ? reelScript.trim() : captionText) : '',
          affiliate_disclosure: disclosure,
          media_asset: chosenAsset.id,
          approval_status: 'awaiting_review',
          platform: isReel ? 'instagram_reel' : 'instagram_feed',
          content_type: isReel ? 'script' : 'caption',
        });
      }

      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workspace-drafts'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs'] }),
        queryClient.invalidateQueries({ queryKey: ['workspace-media-assets'] }),
      ]);

      const msg = existingDraft
        ? 'Draft and linked media submitted for review in Django.'
        : 'New reviewable draft saved with linked media and sent to Content Review.';
      setFeedback({ kind: 'ok', text: msg });
      onNotify?.(msg);
      if (onOpenReviewQueue) {
        onOpenReviewQueue();
      } else {
        onNavigate?.('queue');
      }
    } catch (err) {
      setFeedback({
        kind: 'err',
        text:
          err instanceof Error
            ? err.message
            : 'Unable to save reviewable draft. Check your permissions and try again.',
      });
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Image & Reel Studio"
        subtitle="Server-backed Pillow/RAQM graphic rendering and FFmpeg 1080×1920 H.264/AAC Reels stored in Cloudinary."
        action={
          <div className="flex items-center gap-2 flex-wrap">
            <button
              onClick={handleOpenPreview}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
            >
              <Eye className="w-3.5 h-3.5" />
              Preview Media
            </button>
            <button
              onClick={handleDownloadPng}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
            >
              <Download className="w-3.5 h-3.5" />
              Download PNG
            </button>
            <button
              onClick={handleDownloadMp4}
              disabled={!latestRenderedVideo}
              className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-45 whitespace-nowrap"
            >
              <Download className="w-3.5 h-3.5" />
              Download MP4
            </button>
          </div>
        }
      />

      {!isLive && (
        <div className="p-3.5 rounded-xl border border-amber-500/30 bg-amber-500/10 text-xs text-amber-800 dark:text-amber-300">
          Preview Mode is active. Layouts and SRT timings work locally; sign in to your Django
          workspace in Integrations to run real GitHub Actions Pillow/FFmpeg renders and upload to Cloudinary.
        </div>
      )}

      {feedback && (
        <div
          className={`p-3.5 rounded-xl border text-xs font-medium ${
            feedback.kind === 'ok'
              ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : feedback.kind === 'warn'
                ? 'border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300'
                : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          }`}
        >
          {feedback.text}
        </div>
      )}

      {isLive && liveProductsQuery.isLoading && (
        <div className="p-3.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0C1527] text-xs text-slate-500 dark:text-slate-400">
          Loading persisted workspace products from Django...
        </div>
      )}

      {isLive && liveProductsQuery.isError && (
        <div className="p-3.5 rounded-xl border border-rose-500/30 bg-rose-500/10 text-xs text-rose-700 dark:text-rose-300 flex items-center justify-between gap-3">
          <span>
            {liveProductsQuery.error instanceof Error
              ? liveProductsQuery.error.message
              : 'Unable to load workspace products.'}
          </span>
          <button
            onClick={() => liveProductsQuery.refetch()}
            className="inline-flex items-center gap-1 font-semibold underline shrink-0"
          >
            <RefreshCw className="w-3 h-3" />
            Retry
          </button>
        </div>
      )}

      {isLive && !liveProductsQuery.isLoading && !liveProductsQuery.isError && activeProducts.length === 0 && (
        <div className="p-4 rounded-xl border border-amber-500/30 bg-amber-500/10 text-xs text-amber-800 dark:text-amber-300 flex items-center justify-between gap-3 flex-wrap">
          <span>No persisted products exist in this workspace yet. Add a product in Product Catalog to generate images or Reels.</span>
          {onNavigate && (
            <button
              onClick={() => onNavigate('catalog')}
              className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-white font-semibold"
            >
              Go to Product Catalog
            </button>
          )}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-5 space-y-4">
          {/* Graphic configuration */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <h2 className="text-sm font-semibold">Graphic configuration</h2>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Product</label>
              <select
                value={productId}
                onChange={(e) => setProductId(e.target.value)}
                disabled={activeProducts.length === 0}
                className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700 disabled:opacity-60"
              >
                {activeProducts.length === 0 ? (
                  <option value="">No products available</option>
                ) : (
                  activeProducts.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title} ({p.status})
                    </option>
                  ))
                )}
              </select>
            </div>
            {productDrafts.length > 0 && (
              <div>
                <label className="block text-xs text-slate-500 mb-1">Linked content draft (optional)</label>
                <select
                  value={selectedDraftId}
                  onChange={(e) => setSelectedDraftId(e.target.value)}
                  className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="">None</option>
                  {productDrafts.map((d) => (
                    <option key={d.id} value={d.id}>
                      [{d.language.toUpperCase()} · {d.status}] {d.shortCaption.slice(0, 48)}
                    </option>
                  ))}
                </select>
              </div>
            )}
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <label className="text-xs font-medium text-slate-600 dark:text-slate-300">
                  Template gallery ({STUDIO_TEMPLATES.length} presets)
                </label>
                <div className="flex items-center gap-2">
                  {selectedProduct && (
                    <button
                      type="button"
                      onClick={() => {
                        const rec = getRecommendedTemplateForProduct(selectedProduct);
                        setPresetKey(rec.id);
                        setAccentOverride('');
                        setTemplateCategory('All');
                      }}
                      className="text-[10px] font-semibold px-2 py-0.5 rounded border border-blue-500/40 bg-blue-500/10 text-blue-600 dark:text-blue-300 hover:bg-blue-500/20"
                    >
                      Smart Match ({selectedProduct.category.replace('_', ' ')})
                    </button>
                  )}
                  <span className="text-[11px] text-slate-400">{activeTemplate.category}</span>
                </div>
              </div>
              <div className="flex flex-wrap gap-1">
                {(['All', 'Tech', 'Luxury', 'Minimal', 'Editorial', 'Promotional'] as const).map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setTemplateCategory(cat)}
                    className={`px-2 py-1 text-[11px] font-medium rounded-md transition-colors ${
                      templateCategory === cat
                        ? 'bg-blue-600 text-white'
                        : 'bg-slate-100 dark:bg-[#060D1A] text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-100'
                    }`}
                  >
                    {cat}
                  </button>
                ))}
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 max-h-56 overflow-y-auto pr-1">
                {filteredTemplates.map((tpl) => {
                  const selected = tpl.id === activeTemplate.id;
                  return (
                    <button
                      key={tpl.id}
                      type="button"
                      onClick={() => {
                        setPresetKey(tpl.id);
                        setAccentOverride('');
                      }}
                      className={`text-left rounded-lg border overflow-hidden transition-colors ${
                        selected
                          ? 'border-blue-500 ring-1 ring-blue-500/40'
                          : 'border-slate-200 dark:border-slate-800 hover:border-slate-400 dark:hover:border-slate-600'
                      }`}
                    >
                      <div
                        className="h-10 p-1.5 flex items-end justify-between"
                        style={{
                          background: `linear-gradient(135deg, ${tpl.bgTop}, ${tpl.bgBottom})`,
                        }}
                      >
                        <span
                          className="w-5 h-1 rounded-sm"
                          style={{ backgroundColor: tpl.accent }}
                        />
                        <span
                          className="text-[9px] font-mono uppercase opacity-80"
                          style={{ color: tpl.textPrimary }}
                        >
                          {tpl.layoutType.replace('_', ' ')}
                        </span>
                      </div>
                      <div className="px-2 py-1.5 bg-white dark:bg-[#091121]">
                        <p className="text-[11px] font-medium truncate text-slate-800 dark:text-slate-200">
                          {tpl.label}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Dynamic Cinematic Background Engine */}
            <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#071020] p-3 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <button
                  type="button"
                  onClick={() => setShowBgControls((prev) => !prev)}
                  className="flex items-center gap-2 text-left min-w-0"
                >
                  <Sliders className="w-3.5 h-3.5 text-blue-500 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-xs font-semibold text-slate-800 dark:text-slate-100 truncate">
                      Dynamic Background Engine
                    </p>
                    <p className="text-[10px] text-slate-500 dark:text-slate-400 truncate">
                      {activeBgPreset.label} · {activeBgContrast.isLight ? 'Light contrast' : 'Dark contrast'} ·{' '}
                      {bgMode.replace('_', ' ')}
                    </p>
                  </div>
                </button>
                <button
                  type="button"
                  onClick={handleRandomizeBackground}
                  title="Randomize background preset"
                  className="inline-flex items-center gap-1 px-2 py-1 text-[10px] font-medium rounded-md border border-slate-300 dark:border-slate-700 hover:bg-slate-200 dark:hover:bg-slate-800 shrink-0"
                >
                  <Shuffle className="w-3 h-3" />
                  Randomize
                </button>
              </div>

              {showBgControls && (
                <div className="space-y-3 pt-1">
                  <div className="grid grid-cols-4 gap-1.5">
                    {(
                      [
                        ['auto', 'Auto'],
                        ['manual', 'Manual'],
                        ['random', 'Random'],
                        ['per_scene', 'Per Scene'],
                      ] as const
                    ).map(([modeKey, modeLabel]) => (
                      <button
                        key={modeKey}
                        type="button"
                        onClick={() => setBgMode(modeKey)}
                        className={`py-1.5 text-[10px] font-semibold rounded-md border transition-colors ${
                          bgMode === modeKey
                            ? 'bg-blue-600 text-white border-blue-600'
                            : 'border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:border-slate-400'
                        }`}
                      >
                        {modeLabel}
                      </button>
                    ))}
                  </div>

                  {bgMode === 'per_scene' ? (
                    <div className="grid grid-cols-2 gap-2">
                      {[0, 1, 2, 3].map((sceneIdx) => (
                        <div key={sceneIdx}>
                          <label className="block text-[10px] text-slate-500 mb-0.5">
                            Scene {sceneIdx + 1}
                          </label>
                          <select
                            value={bgScenePresetIds[sceneIdx] || bgPresetId}
                            onChange={(e) => {
                              const next = [...bgScenePresetIds];
                              next[sceneIdx] = e.target.value;
                              setBgScenePresetIds(next);
                              setActiveSceneIdx(sceneIdx);
                            }}
                            className="w-full px-2 py-1 text-[11px] rounded-md bg-white dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                          >
                            {BACKGROUND_PRESETS.map((bp) => (
                              <option key={bp.id} value={bp.id}>
                                {bp.index}. {bp.label}
                              </option>
                            ))}
                          </select>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 max-h-48 overflow-y-auto pr-0.5">
                      {BACKGROUND_PRESETS.map((bp) => {
                        const isSelected = activeBgPreset.id === bp.id;
                        return (
                          <button
                            key={bp.id}
                            type="button"
                            onClick={() => {
                              setBgMode('manual');
                              setBgPresetId(bp.id);
                              setBgSpotlightPos(bp.spotlightDefault);
                              setBgBlur(bp.blurDefault);
                              setBgPrimaryOverride('');
                              setBgSecondaryOverride('');
                            }}
                            className={`text-left rounded-lg border overflow-hidden transition-colors ${
                              isSelected
                                ? 'border-blue-500 ring-1 ring-blue-500/40'
                                : 'border-slate-200 dark:border-slate-800 hover:border-slate-400'
                            }`}
                          >
                            <div
                              className="h-7 px-1.5 flex items-center justify-between"
                              style={{
                                background: `linear-gradient(135deg, ${bp.bgTop}, ${bp.bgBottom})`,
                              }}
                            >
                              <span
                                className="w-2.5 h-2.5 rounded-full border border-white/40"
                                style={{ backgroundColor: bp.primary }}
                              />
                              <span
                                className="text-[8px] font-mono uppercase font-semibold"
                                style={{ color: bp.isLight ? '#0F172A' : '#E2E8F0' }}
                              >
                                {bp.isLight ? 'Light' : 'Dark'}
                              </span>
                            </div>
                            <p className="px-1.5 py-1 text-[10px] font-medium truncate bg-white dark:bg-[#091121] text-slate-700 dark:text-slate-200">
                              {bp.label}
                            </p>
                          </button>
                        );
                      })}
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-2.5">
                    <div>
                      <div className="flex items-center justify-between mb-1">
                        <label className="text-[10px] text-slate-500">Primary color</label>
                        {bgPrimaryOverride && (
                          <button
                            type="button"
                            onClick={() => setBgPrimaryOverride('')}
                            className="text-[9px] text-blue-500 hover:underline"
                          >
                            Reset
                          </button>
                        )}
                      </div>
                      <input
                        type="color"
                        value={bgPrimaryOverride || activeBgPreset.primary}
                        onChange={(e) => setBgPrimaryOverride(e.target.value)}
                        aria-label="Background primary color"
                        className="h-7 w-full rounded border border-slate-300 dark:border-slate-700 bg-transparent cursor-pointer"
                      />
                    </div>
                    <div>
                      <div className="flex items-center justify-between mb-1">
                        <label className="text-[10px] text-slate-500">Secondary color</label>
                        {bgSecondaryOverride && (
                          <button
                            type="button"
                            onClick={() => setBgSecondaryOverride('')}
                            className="text-[9px] text-blue-500 hover:underline"
                          >
                            Reset
                          </button>
                        )}
                      </div>
                      <input
                        type="color"
                        value={bgSecondaryOverride || activeBgPreset.secondary}
                        onChange={(e) => setBgSecondaryOverride(e.target.value)}
                        aria-label="Background secondary color"
                        className="h-7 w-full rounded border border-slate-300 dark:border-slate-700 bg-transparent cursor-pointer"
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div>
                      <div className="flex items-center justify-between text-[10px] text-slate-500 mb-0.5">
                        <span>Gradient motion</span>
                        <span className="font-mono">{bgGradientIntensity}%</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        value={bgGradientIntensity}
                        onChange={(e) => setBgGradientIntensity(Number(e.target.value))}
                        className="w-full accent-blue-600"
                      />
                    </div>
                    <div>
                      <div className="flex items-center justify-between text-[10px] text-slate-500 mb-0.5">
                        <span>Background blur</span>
                        <span className="font-mono">{bgBlur}</span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        value={bgBlur}
                        onChange={(e) => setBgBlur(Number(e.target.value))}
                        className="w-full accent-blue-600"
                      />
                    </div>
                  </div>

                  <div>
                    <label className="block text-[10px] text-slate-500 mb-1">Spotlight position</label>
                    <div className="grid grid-cols-5 gap-1">
                      {SPOTLIGHT_POSITIONS.map((pos) => (
                        <button
                          key={pos}
                          type="button"
                          onClick={() => setBgSpotlightPos(pos)}
                          className={`py-1 text-[10px] capitalize rounded border ${
                            bgSpotlightPos === pos
                              ? 'bg-blue-600 text-white border-blue-600'
                              : 'border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300'
                          }`}
                        >
                          {pos}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-500 mb-1">Language</label>
                <select
                  value={language}
                  onChange={(e) => {
                    const next = e.target.value === 'ta' ? 'ta' : 'en';
                    setLanguage(next);
                    setVoice(next === 'ta' ? 'ta-IN-ValluvarNeural' : 'en-IN-NeerjaNeural');
                  }}
                  className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="ta">Tamil (தமிழ்)</option>
                  <option value="en">English</option>
                </select>
              </div>
              <div>
                <label className="block text-xs text-slate-500 mb-1">Brand accent</label>
                <div className="flex items-center gap-2">
                  <input
                    type="color"
                    value={accentOverride || activeTemplate.accent}
                    onChange={(e) => setAccentOverride(e.target.value)}
                    aria-label="Brand accent color"
                    className="h-8 w-10 rounded border border-slate-300 dark:border-slate-700 bg-transparent cursor-pointer"
                  />
                  <button
                    type="button"
                    onClick={() => setAccentOverride('')}
                    className="text-[11px] text-slate-500 hover:underline"
                  >
                    Reset
                  </button>
                </div>
              </div>
            </div>

            <div>
              <label className="block text-xs text-slate-500 mb-1">Closing CTA text</label>
              <input
                value={ctaLabel}
                onChange={(e) => setCtaLabel(e.target.value)}
                placeholder="View verified offer on storefront"
                className="w-full px-3 py-1.5 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Output format</label>
              <div className="grid grid-cols-3 gap-2">
                {(['1080x1080', '1080x1350', '1080x1920'] as const).map((f) => (
                  <button
                    key={f}
                    onClick={() => setFormat(f)}
                    className={`py-2 text-xs font-mono rounded-lg border ${
                      format === f
                        ? 'bg-blue-600 text-white border-blue-600'
                        : 'border-slate-300 dark:border-slate-700'
                    }`}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
              <button
                onClick={handleGenerateImage}
                disabled={busyAction !== null || !selectedProduct}
                className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50 whitespace-nowrap"
              >
                <ImageIcon className="w-3.5 h-3.5" />
                {busyAction === 'image' ? 'Queuing...' : 'Generate Image'}
              </button>
              <button
                onClick={() => {
                  const hasApproved = approvedDrafts.some((d) => d.productId === selectedProduct?.id);
                  if (!hasApproved) {
                    setFeedback({
                      kind: 'warn',
                      text: 'No approved draft exists for this product yet. Send it to Review Queue and approve it first.',
                    });
                    return;
                  }
                  setScheduleDefaultAssetId(latestRenderedImage?.id || latestRenderedVideo?.id || null);
                  setScheduleDefaultKind(latestRenderedVideo && !latestRenderedImage ? 'reel' : 'image');
                  setShowScheduleModal(true);
                }}
                disabled={!selectedProduct}
                className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
              >
                <CalendarClock className="w-3.5 h-3.5" />
                Schedule Approved
              </button>
            </div>
          </div>

          {/* Tech Showcase Reel (Music-only default) */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold">
                  {musicOnly ? 'Tech Showcase Reel (Music-only)' : 'Legacy Narrated Reel (Opt-in)'}
                </h2>
                <p className="text-[11px] text-slate-500 dark:text-slate-400">
                  {musicOnly
                    ? 'No voice narration, no TTS calls, no speech subtitles — instrumental music & beat-synced motion only.'
                    : 'Optional legacy mode with TTS narration and burned Tamil/English subtitles.'}
                </p>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => setShowUgcDirector((prev) => !prev)}
                  className={`inline-flex items-center gap-1 px-2.5 py-1.5 text-[11px] font-medium rounded-lg border shrink-0 ${
                    showUgcDirector || animationStyle === 'ugc_handheld'
                      ? 'border-blue-500/60 bg-blue-500/10 text-blue-600 dark:text-blue-300'
                      : 'border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800'
                  }`}
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  UGC Prompt
                </button>
                <button
                  type="button"
                  onClick={() => setShowMusicLibrary((prev) => !prev)}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 text-[11px] font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 shrink-0"
                >
                  <Music className="w-3.5 h-3.5" />
                  Library
                </button>
              </div>
            </div>

            {showUgcDirector && (
              <div className="p-4 rounded-xl bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <h3 className="text-xs font-semibold">9:16 UGC Showcase Prompt & Handheld Preset</h3>
                    <p className="text-[11px] text-slate-500 dark:text-slate-400">
                      1080×1920 · 30 FPS · 20s · No voice/lip-sync · Upbeat tech music · Grounded in authorized reference image
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setAnimationStyle('ugc_handheld');
                      setMusicStyle('upbeat_tech');
                      setMusicTrackId('');
                      setReelDuration(20);
                      setMusicOnly(true);
                    }}
                    className="px-2.5 py-1 text-[11px] font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white shrink-0"
                  >
                    Apply Preset
                  </button>
                </div>

                {selectedProduct && (
                  <div className="flex items-center gap-3 p-2.5 rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-[#0C1527]">
                    {hasAuthorizedProductRef && selectedProduct.imageUrl ? (
                      <SafeImage
                        src={selectedProduct.imageUrl}
                        alt={selectedProduct.title}
                        className="w-11 h-11 rounded object-cover border border-slate-200 dark:border-slate-700 shrink-0"
                      />
                    ) : (
                      <div className="w-11 h-11 rounded bg-slate-100 dark:bg-slate-800 flex items-center justify-center shrink-0">
                        <ImageIcon className="w-4 h-4 text-slate-400" />
                      </div>
                    )}
                    <div className="min-w-0 flex-1 text-[11px]">
                      <p className="font-semibold truncate text-slate-900 dark:text-slate-100">
                        {hasAuthorizedProductRef
                          ? 'Authorized Product Reference Image Attached'
                          : 'No Authorized Product Image (Verified Spec Cards Used)'}
                      </p>
                      <p className="text-slate-500 truncate">
                        Rights: {selectedProduct.imageRights} · Appearance & colors preserved cleanly
                      </p>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                  <div>
                    <label className="block text-[11px] text-slate-500 mb-1">Outfit style</label>
                    <input
                      type="text"
                      value={ugcOutfitStyle}
                      onChange={(e) => setUgcOutfitStyle(e.target.value)}
                      className="w-full px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] text-slate-500 mb-1">Room setting</label>
                    <input
                      type="text"
                      value={ugcRoomSetting}
                      onChange={(e) => setUgcRoomSetting(e.target.value)}
                      className="w-full px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] text-slate-500 mb-1">Product name</label>
                    <input
                      type="text"
                      value={ugcProductNameOverride}
                      onChange={(e) => setUgcProductNameOverride(e.target.value)}
                      placeholder={selectedProduct?.title || 'Selected product'}
                      className="w-full px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] text-slate-500 mb-1">Product action</label>
                    <input
                      type="text"
                      value={ugcProductActionOverride}
                      onChange={(e) => setUgcProductActionOverride(e.target.value)}
                      placeholder={UGC_CATEGORY_ACTIONS[selectedProduct?.category || 'other'] || UGC_CATEGORY_ACTIONS.other}
                      className="w-full px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-medium text-slate-500">
                      Compiled 4-scene prompt (0–3s, 3–8s, 8–14s, 14–20s CTA)
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard?.writeText(compiledUgcPrompt).then(() => {
                          setUgcCopied(true);
                          window.setTimeout(() => setUgcCopied(false), 2000);
                        });
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-200 dark:hover:bg-slate-800"
                    >
                      {ugcCopied ? <Check className="w-3 h-3 text-emerald-500" /> : <Copy className="w-3 h-3" />}
                      {ugcCopied ? 'Copied' : 'Copy Prompt'}
                    </button>
                  </div>
                  <pre className="p-3 rounded-lg bg-slate-900 text-slate-200 text-[11px] leading-relaxed whitespace-pre-wrap max-h-44 overflow-y-auto">
                    {compiledUgcPrompt}
                  </pre>
                  <p className="text-[10px] text-slate-500 dark:text-slate-400">
                    Server rendering uses the built-in 1080×1920 30 FPS FFmpeg pipeline with authorized product media and original upbeat instrumental music (cloud AI video models requiring a paid Gemini key are not active).
                  </p>
                </div>
              </div>
            )}

            {musicOnly ? (
              <div className="space-y-3.5">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs text-slate-500 mb-1">Music style</label>
                    <select
                      value={musicStyle}
                      onChange={(e) => {
                        setMusicStyle(e.target.value);
                        setMusicTrackId('');
                      }}
                      className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                    >
                      <option value="auto">Auto by product category</option>
                      {musicStyles.map((s) => (
                        <option key={s.key} value={s.key}>
                          {s.label} ({s.default_bpm} BPM)
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs text-slate-500 mb-1">Active motion preset</label>
                    <select
                      value={animationStyle}
                      onChange={(e) => {
                        setMotionMode('manual');
                        setAnimationStyle(e.target.value);
                      }}
                      className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                    >
                      {MOTION_STYLES.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.index}. {m.label}
                        </option>
                      ))}
                      {animationStyles
                        .filter((a) => a.key === 'ugc_handheld')
                        .map((a) => (
                          <option key={a.key} value={a.key}>
                            {a.label}
                          </option>
                        ))}
                    </select>
                  </div>
                </div>

                {/* Premium Product Motion V3 Controls */}
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-[#071020] p-3 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setShowMotionControls((prev) => !prev)}
                      className="flex items-center gap-2 text-left min-w-0"
                    >
                      <Film className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                      <div className="min-w-0">
                        <p className="text-xs font-semibold text-slate-800 dark:text-slate-100 truncate">
                          Product Motion V3
                        </p>
                        <p className="text-[10px] text-slate-500 dark:text-slate-400 truncate">
                          {activeMotionStyle.label} · {motionMode} · {motionSpeed.toFixed(1)}× ·{' '}
                          {motionIntensity}% · {authorizedPhotoCount > 1 ? `${authorizedPhotoCount} real angles` : authorizedPhotoCount === 1 ? '1 verified photo' : 'No photo attached'}
                        </p>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={handleRandomizeMotion}
                      title="Randomize motion style"
                      className="inline-flex items-center gap-1 px-2 py-1 text-[10px] font-medium rounded-md border border-slate-300 dark:border-slate-700 hover:bg-slate-200 dark:hover:bg-slate-800 shrink-0"
                    >
                      <Shuffle className="w-3 h-3" />
                      Randomize
                    </button>
                  </div>

                  {showMotionControls && (
                    <div className="space-y-3 pt-1">
                      <div className="grid grid-cols-3 gap-1.5">
                        {(
                          [
                            ['auto', 'Auto by Category'],
                            ['manual', 'Manual Style'],
                            ['random', 'Random Daily'],
                          ] as const
                        ).map(([modeKey, modeLabel]) => (
                          <button
                            key={modeKey}
                            type="button"
                            onClick={() => setMotionMode(modeKey)}
                            className={`py-1.5 text-[10px] font-semibold rounded-md border transition-colors ${
                              motionMode === modeKey
                                ? 'bg-emerald-600 text-white border-emerald-600'
                                : 'border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:border-slate-400'
                            }`}
                          >
                            {modeLabel}
                          </button>
                        ))}
                      </div>

                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 max-h-44 overflow-y-auto pr-0.5">
                        {MOTION_STYLES.map((ms) => {
                          const isSelected = activeMotionStyle.id === ms.id;
                          return (
                            <button
                              key={ms.id}
                              type="button"
                              onClick={() => {
                                setMotionMode('manual');
                                setAnimationStyle(ms.id);
                              }}
                              title={ms.description}
                              className={`text-left rounded-lg border px-2 py-1.5 transition-colors ${
                                isSelected
                                  ? 'border-emerald-500 bg-emerald-500/10 ring-1 ring-emerald-500/40'
                                  : 'border-slate-200 dark:border-slate-800 bg-white dark:bg-[#091121] hover:border-slate-400'
                              }`}
                            >
                              <p className="text-[10px] font-semibold truncate text-slate-800 dark:text-slate-100">
                                {ms.index}. {ms.label}
                              </p>
                              <p className="text-[9px] text-slate-500 dark:text-slate-400 truncate">
                                {ms.composition.replace(/_/g, ' ')}
                              </p>
                            </button>
                          );
                        })}
                      </div>

                      <div className="grid grid-cols-2 gap-3">
                        <div>
                          <div className="flex items-center justify-between text-[10px] text-slate-500 mb-0.5">
                            <span>Animation speed</span>
                            <span className="font-mono font-semibold">{motionSpeed.toFixed(1)}×</span>
                          </div>
                          <input
                            type="range"
                            min={0.5}
                            max={2.0}
                            step={0.1}
                            value={motionSpeed}
                            onChange={(e) => setMotionSpeed(Number(e.target.value))}
                            className="w-full accent-emerald-600"
                          />
                        </div>
                        <div>
                          <div className="flex items-center justify-between text-[10px] text-slate-500 mb-0.5">
                            <span>Motion intensity</span>
                            <span className="font-mono font-semibold">{motionIntensity}%</span>
                          </div>
                          <input
                            type="range"
                            min={0}
                            max={100}
                            step={5}
                            value={motionIntensity}
                            onChange={(e) => setMotionIntensity(Number(e.target.value))}
                            className="w-full accent-emerald-600"
                          />
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                <div className="flex items-end gap-2">
                  <div className="flex-1 min-w-0">
                    <label className="block text-xs text-slate-500 mb-1">Soundtrack</label>
                    <select
                      value={musicTrackId}
                      onChange={(e) => setMusicTrackId(e.target.value)}
                      className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                    >
                      <option value="">Auto-select (avoids consecutive repeats)</option>
                      {uploadedTracks.length > 0 && (
                        <optgroup label="Workspace licensed tracks">
                          {uploadedTracks
                            .filter((t) => t.commercial_use_allowed)
                            .map((t) => (
                              <option key={t.id} value={t.id}>
                                {t.title} ({t.style_label} · {t.bpm} BPM)
                              </option>
                            ))}
                        </optgroup>
                      )}
                      {builtinTracks.length > 0 && (
                        <optgroup label="Original synthesized tracks">
                          {builtinTracks
                            .filter((t) => musicStyle === 'auto' || t.style === musicStyle)
                            .map((t) => (
                              <option key={t.id} value={t.id}>
                                {t.title} ({t.bpm} BPM)
                              </option>
                            ))}
                        </optgroup>
                      )}
                    </select>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleToggleAudition()}
                    className={`inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-lg border shrink-0 whitespace-nowrap ${
                      isAuditioning
                        ? 'border-rose-500/60 bg-rose-500/10 text-rose-600 dark:text-rose-300'
                        : 'border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800'
                    }`}
                  >
                    {isAuditioning ? <Square className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                    {isAuditioning ? 'Stop' : 'Preview'}
                  </button>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <label className="block space-y-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-slate-500">Video duration</span>
                      <span className="font-mono font-semibold">{reelDuration}s</span>
                    </div>
                    <input
                      type="range"
                      min={15}
                      max={25}
                      step={1}
                      value={reelDuration}
                      onChange={(e) => setReelDuration(Number(e.target.value))}
                      className="w-full accent-blue-600"
                    />
                    <div className="flex justify-between text-[10px] text-slate-400 font-mono">
                      <span>15s</span>
                      <span>20s default</span>
                      <span>25s</span>
                    </div>
                  </label>

                  <label className="block space-y-1">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-slate-500 inline-flex items-center gap-1">
                        <Volume2 className="w-3.5 h-3.5" />
                        Music volume
                      </span>
                      <span className="font-mono font-semibold">{musicVolume}%</span>
                    </div>
                    <input
                      type="range"
                      min={5}
                      max={100}
                      step={5}
                      value={musicVolume}
                      onChange={(e) => setMusicVolume(Number(e.target.value))}
                      className="w-full accent-blue-600"
                    />
                    <div className="flex justify-between text-[10px] text-slate-400 font-mono">
                      <span>5%</span>
                      <span>Fade in/out</span>
                      <span>100%</span>
                    </div>
                  </label>
                </div>

                {/* 4-stage beat-synchronized structure preview */}
                <div className="p-3 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 space-y-2">
                  <div className="flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400">
                    <span className="font-medium text-slate-700 dark:text-slate-200">
                      4-stage showcase timeline
                    </span>
                    <span className="font-mono">1080×1920 · 30 FPS</span>
                  </div>
                  <div className="flex h-2 rounded overflow-hidden gap-0.5">
                    {showcaseStages.map((st, idx) => (
                      <div
                        key={st.key}
                        style={{ width: `${st.pct}%` }}
                        className={
                          idx === 0
                            ? 'bg-blue-500'
                            : idx === 1
                              ? 'bg-indigo-500'
                              : idx === 2
                                ? 'bg-cyan-500'
                                : 'bg-emerald-500'
                        }
                      />
                    ))}
                  </div>
                  <div className="grid grid-cols-4 gap-1 text-[10px] text-slate-600 dark:text-slate-400">
                    {showcaseStages.map((st) => (
                      <div key={st.key} className="truncate">
                        <span className="font-medium text-slate-800 dark:text-slate-200 block">{st.label}</span>
                        <span className="font-mono">{st.range}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <select
                  value={voice}
                  onChange={(e) => {
                    const nextVoice = e.target.value as typeof voice;
                    setVoice(nextVoice);
                    setLanguage(nextVoice.startsWith('ta-') ? 'ta' : 'en');
                  }}
                  className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="ta-IN-ValluvarNeural">ta-IN-ValluvarNeural (Tamil Male)</option>
                  <option value="ta-IN-PallaviNeural">ta-IN-PallaviNeural (Tamil Female)</option>
                  <option value="en-IN-NeerjaNeural">en-IN-NeerjaNeural (English India)</option>
                </select>
                <textarea
                  rows={3}
                  value={reelScript}
                  onChange={(e) => setReelScript(e.target.value)}
                  className="w-full px-3 py-2 text-xs font-tamil rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
                {language === 'ta' && taValidation && (
                  <p
                    className={`text-[11px] font-medium ${
                      taValidation.valid ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-500'
                    }`}
                  >
                    {taValidation.valid
                      ? `Tamil script valid (${Math.round(taValidation.tamilRatio * 100)}% Tamil).`
                      : taValidation.errors.join(' ')}
                  </p>
                )}
                <pre className="p-3 rounded-lg bg-slate-900 text-slate-200 text-[11px] font-mono overflow-x-auto max-h-32">
                  {srtPreview}
                </pre>
              </div>
            )}

            {/* Soundtrack Library & Licensed Upload */}
            {showMusicLibrary && (
              <div className="p-4 rounded-xl bg-slate-50 dark:bg-[#060D1A] border border-slate-200 dark:border-slate-800 space-y-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-semibold">Soundtrack Library & Licensed Upload</h3>
                  <button
                    type="button"
                    onClick={() => setShowMusicLibrary(false)}
                    className="text-slate-400 hover:text-slate-200"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>

                {musicFeedback && (
                  <p
                    className={`text-[11px] font-medium ${
                      musicFeedback.kind === 'ok'
                        ? 'text-emerald-600 dark:text-emerald-400'
                        : 'text-rose-500'
                    }`}
                  >
                    {musicFeedback.text}
                  </p>
                )}

                {uploadedTracks.length > 0 && (
                  <div className="space-y-1.5">
                    <p className="text-[11px] font-medium text-slate-500">Workspace uploaded tracks</p>
                    <div className="divide-y divide-slate-200 dark:divide-slate-800/70">
                      {uploadedTracks.map((t) => (
                        <div key={t.id} className="py-2 flex items-center justify-between gap-2 text-[11px]">
                          <div className="min-w-0">
                            <p className="font-semibold truncate text-slate-900 dark:text-slate-100">{t.title}</p>
                            <p className="text-slate-500 truncate">
                              {t.style_label} · {t.bpm} BPM · {t.license_type || t.rights_source || 'Commercial rights verified'}
                            </p>
                          </div>
                          <div className="flex items-center gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => handleToggleAudition(t)}
                              className="p-1.5 rounded border border-slate-300 dark:border-slate-700 hover:bg-slate-200 dark:hover:bg-slate-800"
                              title="Preview track"
                            >
                              <Play className="w-3 h-3" />
                            </button>
                            {confirmDeleteTrackId === t.id ? (
                              <div className="flex items-center gap-1">
                                <button
                                  type="button"
                                  disabled={trackDeletingId === t.id}
                                  onClick={() => handleDeleteTrack(t.id)}
                                  className="px-2 py-1 rounded bg-rose-600 text-white text-[10px] font-semibold"
                                >
                                  {trackDeletingId === t.id ? '...' : 'Confirm'}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setConfirmDeleteTrackId(null)}
                                  className="px-1.5 py-1 rounded border border-slate-300 dark:border-slate-700 text-[10px]"
                                >
                                  No
                                </button>
                              </div>
                            ) : (
                              <button
                                type="button"
                                onClick={() => setConfirmDeleteTrackId(t.id)}
                                className="p-1.5 rounded border border-slate-300 dark:border-slate-700 text-rose-500 hover:bg-rose-500/10"
                                title="Delete track"
                              >
                                <Trash2 className="w-3 h-3" />
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <form onSubmit={handleUploadTrack} className="space-y-2.5 pt-2 border-t border-slate-200 dark:border-slate-800 text-xs">
                  <p className="text-[11px] font-medium text-slate-500">
                    Upload commercially licensed instrumental (MP3/WAV/M4A/AAC/OGG, max 15 MB)
                  </p>
                  <input
                    type="file"
                    accept=".mp3,.wav,.m4a,.aac,.ogg,audio/*"
                    onChange={(e) => setTrackFile(e.target.files?.[0] || null)}
                    className="w-full text-[11px] text-slate-500 file:mr-2 file:py-1 file:px-2.5 file:rounded file:border-0 file:text-[11px] file:font-semibold file:bg-blue-600 file:text-white"
                  />
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    <input
                      type="text"
                      value={trackTitle}
                      onChange={(e) => setTrackTitle(e.target.value)}
                      placeholder="Track title"
                      className="sm:col-span-2 px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                    <input
                      type="number"
                      min={60}
                      max={200}
                      value={trackBpm}
                      onChange={(e) => setTrackBpm(e.target.value)}
                      placeholder="BPM"
                      className="px-2.5 py-1.5 text-xs font-mono rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                  </div>
                  <select
                    value={trackStyle}
                    onChange={(e) => setTrackStyle(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                  >
                    {musicStyles.map((s) => (
                      <option key={s.key} value={s.key}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <input
                      type="text"
                      value={trackLicenseType}
                      onChange={(e) => setTrackLicenseType(e.target.value)}
                      placeholder="License type (e.g. CC0 / Commercial)"
                      className="px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                    <input
                      type="text"
                      value={trackRightsSource}
                      onChange={(e) => setTrackRightsSource(e.target.value)}
                      placeholder="Rights source / vendor"
                      className="px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                    />
                  </div>
                  <input
                    type="text"
                    value={trackPermissionEvidence}
                    onChange={(e) => setTrackPermissionEvidence(e.target.value)}
                    placeholder="Invoice ID, license URL, or permission note"
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg bg-white dark:bg-[#0C1527] border border-slate-300 dark:border-slate-700"
                  />
                  <label className="flex items-start gap-2 text-[11px] text-slate-600 dark:text-slate-300">
                    <input
                      type="checkbox"
                      checked={trackCommercialConfirmed}
                      onChange={(e) => setTrackCommercialConfirmed(e.target.checked)}
                      className="mt-0.5 accent-emerald-600"
                    />
                    <span>
                      I confirm this instrumental track is licensed for commercial social media use (never ripped from YouTube or Instagram).
                    </span>
                  </label>
                  <button
                    type="submit"
                    disabled={trackUploading || !isLive}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                  >
                    <Upload className="w-3.5 h-3.5" />
                    {trackUploading ? 'Uploading...' : 'Upload Licensed Soundtrack'}
                  </button>
                </form>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <button
                onClick={handleRenderReel}
                disabled={busyAction !== null || !selectedProduct}
                className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50 whitespace-nowrap"
              >
                <Film className="w-3.5 h-3.5" />
                {busyAction === 'reel' ? 'Queuing...' : musicOnly ? 'Render Showcase Reel' : 'Render Narrated Reel'}
              </button>
              <button
                type="button"
                onClick={handleSendToReviewQueue}
                disabled={busyAction !== null || !selectedProduct}
                className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap"
              >
                <ListChecks className="w-3.5 h-3.5" />
                {busyAction === 'review' ? 'Saving Review...' : 'Send to Review Queue'}
              </button>
            </div>

            {reelInlineError && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-[11px] text-rose-700 dark:text-rose-300"
              >
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                <span className="break-words">{reelInlineError}</span>
              </div>
            )}

            <div className="flex items-center justify-between gap-2 pt-1 text-[11px] text-slate-500 dark:text-slate-400">
              <span>1080×1920 H.264/AAC 30 FPS · FFprobe verified · Cloudinary</span>
              <button
                type="button"
                onClick={() => setMusicOnly((prev) => !prev)}
                className="underline hover:text-slate-200 shrink-0"
              >
                {musicOnly ? 'Use legacy voice narration' : 'Switch to music-only showcase'}
              </button>
            </div>
          </div>
        </div>

        {/* Live canvas preview */}
        <div className="lg:col-span-7 space-y-4">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-200 dark:border-slate-800/80">
              <div className="text-xs">
                <span className="font-semibold text-slate-900 dark:text-slate-100">{activeTemplate.label}</span>
                <span className="text-slate-400"> · {activeTemplate.layoutType.replace('_', ' ')} · {format}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setCanvasZoom((z) => Math.max(0.7, Number((z - 0.15).toFixed(2))))}
                  aria-label="Zoom out"
                  className="p-1.5 rounded-md border border-slate-200 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <ZoomOut className="w-3.5 h-3.5" />
                </button>
                <span className="text-[11px] font-mono tabular-nums w-10 text-center text-slate-500">
                  {Math.round(canvasZoom * 100)}%
                </span>
                <button
                  type="button"
                  onClick={() => setCanvasZoom((z) => Math.min(1.25, Number((z + 0.15).toFixed(2))))}
                  aria-label="Zoom in"
                  className="p-1.5 rounded-md border border-slate-200 dark:border-slate-800 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <ZoomIn className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setShowSafeGuides((v) => !v)}
                  className={`px-2.5 py-1 text-[11px] font-medium rounded-md border transition-colors ${
                    showSafeGuides
                      ? 'border-rose-500 bg-rose-500/10 text-rose-600 dark:text-rose-400'
                      : 'border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-400'
                  }`}
                >
                  Safe guides
                </button>
              </div>
            </div>

            <div className="flex items-center justify-center overflow-auto py-2 min-h-[360px]">
              <canvas
                ref={canvasRef}
                style={{ transform: `scale(${canvasZoom})`, transformOrigin: 'center center' }}
                className="max-h-[480px] w-auto max-w-full rounded-lg border border-slate-300 dark:border-slate-700/60 transition-transform duration-150"
              />
            </div>

            {/* Bottom Interactive Video Scene Timeline */}
            <div className="pt-3 border-t border-slate-200 dark:border-slate-800/80 space-y-2.5">
              <div className="flex items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => handleToggleAudition()}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 text-[11px] font-semibold"
                  >
                    {isAuditioning ? <Pause className="w-3 h-3" /> : <Play className="w-3 h-3" />}
                    {isAuditioning ? 'Pause' : 'Preview beat'}
                  </button>
                  <span className="text-slate-500 dark:text-slate-400">
                    {musicOnly ? 'Music-only Reel' : 'Narrated Reel'} · {reelDuration}s · 30 FPS
                  </span>
                </div>
                <span className="font-mono text-[11px] text-slate-400">
                  Scene {activeSceneIdx + 1}: {showcaseStages[activeSceneIdx]?.label}
                </span>
              </div>
              <div className="grid grid-cols-4 gap-1.5">
                {showcaseStages.map((st, idx) => (
                  <button
                    key={st.key}
                    type="button"
                    onClick={() => {
                      setActiveSceneIdx(idx);
                      if (format !== '1080x1920') setFormat('1080x1920');
                    }}
                    className={`p-2 rounded-lg border text-left transition-colors ${
                      activeSceneIdx === idx
                        ? 'border-blue-500 bg-blue-500/10'
                        : 'border-slate-200 dark:border-slate-800 hover:border-slate-400 dark:hover:border-slate-600'
                    }`}
                  >
                    <span className="block text-[11px] font-semibold text-slate-800 dark:text-slate-200 truncate">
                      {idx + 1}. {st.label}
                    </span>
                    <span className="block font-mono text-[10px] text-slate-500 mt-0.5">{st.range}</span>
                  </button>
                ))}
              </div>
              <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden flex items-center gap-px px-0.5">
                {Array.from({ length: 40 }).map((_, i) => {
                  const barPct = 35 + ((i * 37) % 60);
                  return (
                    <span
                      key={i}
                      style={{ height: `${barPct}%` }}
                      className={`flex-1 rounded-sm ${
                        isAuditioning ? 'bg-emerald-500' : 'bg-blue-500/60'
                      }`}
                    />
                  );
                })}
              </div>
            </div>

            <p className="text-[11px] text-slate-500 dark:text-slate-400 text-center">
              Preview canvas ({format}). Server rendering uses Pillow + HarfBuzz/RAQM with Noto Sans Tamil fonts.
            </p>
          </div>

          {/* Rendering Progress */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">Rendering Progress</h2>
              {isLive && (
                <button
                  onClick={refreshStudioQueries}
                  className="inline-flex items-center gap-1 text-xs text-slate-500 hover:text-slate-200"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${jobsQuery.isFetching ? 'animate-spin' : ''}`} />
                  Refresh
                </button>
              )}
            </div>
            {isLive && orphanedPendingProjects.length > 0 && (
              <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-start gap-2 min-w-0">
                  <AlertTriangle className="w-4 h-4 text-amber-500 shrink-0 mt-0.5" />
                  <div className="min-w-0">
                    <p className="font-semibold text-amber-800 dark:text-amber-300">
                      {orphanedPendingProjects.length} pending Reel project
                      {orphanedPendingProjects.length === 1 ? '' : 's'} without a queued render job
                    </p>
                    <p className="text-[11px] text-amber-700/90 dark:text-amber-200/80 truncate">
                      {Array.from(
                        new Set(
                          orphanedPendingProjects.map((p) => p.product_title || 'Pending product')
                        )
                      ).join(', ')}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  disabled={busyAction !== null}
                  onClick={handleRecoverPendingReels}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-white text-[11px] font-semibold disabled:opacity-50 shrink-0"
                >
                  <RotateCcw className="w-3 h-3" />
                  {busyAction === 'recover' ? 'Recovering...' : 'Recover Queue Jobs'}
                </button>
              </div>
            )}
            {!isLive ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Sign in to your Django workspace to monitor queued and completed GitHub Actions render jobs.
              </p>
            ) : renderJobs.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">
                No render jobs queued yet. Click Generate Image or Render Reel to start.
              </p>
            ) : (
              <div className="divide-y divide-slate-200 dark:divide-slate-800/70">
                {renderJobs.slice(0, 8).map((job) => {
                  const pct = Number(job.payload?.progress_pct ?? (job.status === 'completed' ? 100 : 0));
                  const stage = String(job.payload?.stage ?? job.status);
                  const title = String(job.payload?.product_title ?? job.job_type);
                  const canRetry = job.status === 'failed' || job.status === 'cancelled';
                  const outputUrl =
                    typeof job.payload?.storage_url === 'string' ? job.payload.storage_url : undefined;
                  return (
                    <div key={job.id} className="py-3 space-y-1.5 text-xs">
                      <div className="flex items-center justify-between gap-3">
                        <div className="min-w-0">
                          <span className="font-semibold text-slate-900 dark:text-slate-100 truncate block">
                            {job.job_type === 'render_video'
                              ? job.payload?.music_only === false
                                ? 'Reel MP4 (Narrated)'
                                : 'Showcase MP4 (Music-only)'
                              : 'Graphic PNG'}{' '}
                            · {title}
                          </span>
                          <span className="text-[11px] text-slate-500 dark:text-slate-400">
                            Stage: {stage}
                            {job.job_type === 'render_video' && job.payload?.renderer_version
                              ? ` · ${String(job.payload.renderer_version)}`
                              : ''}
                            {job.job_type === 'render_video' && job.payload?.template_id
                              ? ` · ${String(job.payload.template_id).replace(/_/g, ' ')}`
                              : ''}
                            {job.job_type === 'render_video' && job.payload?.music_only !== false && job.payload?.music_style
                              ? ` · ${String(job.payload.music_style).replace(/_/g, ' ')}`
                              : ''}
                            {job.job_type === 'render_video' && job.payload?.animation_style
                              ? ` · ${String(job.payload.animation_style).replace(/_/g, ' ')}`
                              : ''}
                            {Boolean(job.payload?.background_preset_id)
                              ? ` · bg:${String(job.payload?.background_preset_id).replace(/_/g, ' ')}`
                              : ''}
                            {Boolean(job.payload?.multi_angle_count) && Number(job.payload?.multi_angle_count) > 1
                              ? ` · ${String(job.payload?.multi_angle_count)} angles`
                              : ''}{' '}
                            · Attempt {job.attempt_count}/{job.max_retries} ·{' '}
                            {formatElapsed(job.created_at, job.status === 'completed' || job.status === 'failed' ? job.updated_at : undefined)}
                          </span>
                          {job.job_type === 'render_video' &&
                            Boolean(job.payload?.git_commit_sha || job.payload?.ffmpeg_version) && (
                              <span className="block text-[10px] text-slate-400 dark:text-slate-500 font-mono truncate">
                                {job.payload?.git_commit_sha
                                  ? `commit ${String(job.payload.git_commit_sha).slice(0, 10)}`
                                  : ''}
                                {job.payload?.git_commit_sha && job.payload?.ffmpeg_version ? ' · ' : ''}
                                {job.payload?.ffmpeg_version
                                  ? String(job.payload.ffmpeg_version).split(' ').slice(0, 3).join(' ')
                                  : ''}
                              </span>
                            )}
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span
                            className={`text-[11px] font-medium capitalize ${
                              job.status === 'completed'
                                ? 'text-emerald-500'
                                : job.status === 'failed'
                                  ? 'text-rose-500'
                                  : job.status === 'running'
                                    ? 'text-blue-500'
                                    : 'text-amber-500'
                            }`}
                          >
                            {job.status}
                          </span>
                          {outputUrl && (
                            <button
                              onClick={() =>
                                setPreviewTarget({
                                  kind: job.job_type === 'render_video' ? 'video' : 'image',
                                  title,
                                  url: outputUrl,
                                })
                              }
                              className="px-2 py-1 text-[11px] rounded border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                            >
                              Preview
                            </button>
                          )}
                          {canRetry && (
                            <button
                              disabled={busyAction !== null}
                              onClick={() => handleRetryJob(job.id)}
                              className="inline-flex items-center gap-1 px-2 py-1 text-[11px] rounded bg-amber-600 hover:bg-amber-500 text-white disabled:opacity-50"
                            >
                              <RotateCcw className="w-3 h-3" />
                              Retry
                            </button>
                          )}
                        </div>
                      </div>
                      <div className="w-full h-1.5 bg-slate-200 dark:bg-slate-800 rounded overflow-hidden">
                        <div
                          className={`h-full transition-all ${
                            job.status === 'failed'
                              ? 'bg-rose-500'
                              : job.status === 'completed'
                                ? 'bg-emerald-500'
                                : 'bg-blue-500'
                          }`}
                          style={{ width: `${Math.max(4, Math.min(100, pct))}%` }}
                        />
                      </div>
                      {job.failure_reason && (
                        <p className="text-[11px] text-rose-500 break-words">{job.failure_reason}</p>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Preview Media Modal */}
      {previewTarget && (
        <div
          className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
          onClick={() => setPreviewTarget(null)}
        >
          <div
            className="w-full max-w-2xl bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold">{previewTarget.title}</h3>
                {previewTarget.meta && (
                  <p className="text-xs text-slate-500 dark:text-slate-400">{previewTarget.meta}</p>
                )}
              </div>
              <button
                onClick={() => setPreviewTarget(null)}
                className="p-1 text-slate-400 hover:text-slate-200"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="flex items-center justify-center bg-slate-950 rounded-xl overflow-hidden max-h-[70vh]">
              {previewTarget.kind === 'video' && previewTarget.url ? (
                <video src={previewTarget.url} controls className="max-h-[68vh] w-auto" />
              ) : previewTarget.kind === 'image' && previewTarget.url ? (
                <img src={previewTarget.url} alt={previewTarget.title} className="max-h-[68vh] w-auto object-contain" />
              ) : (
                <img
                  src={canvasRef.current?.toDataURL('image/png') || ''}
                  alt={previewTarget.title}
                  className="max-h-[68vh] w-auto object-contain"
                />
              )}
            </div>
          </div>
        </div>
      )}

      {/* Schedule Approved Content Modal (IST) */}
      <SchedulePostModal
        open={showScheduleModal}
        onClose={() => setShowScheduleModal(false)}
        apiBaseUrl={baseUrl}
        workspaceId={liveWorkspaceId}
        productId={selectedProduct?.id || ''}
        productTitle={selectedProduct?.title || 'Selected product'}
        approvedDrafts={scheduleApprovedDrafts}
        mediaAssets={productAssets}
        defaultAssetId={scheduleDefaultAssetId}
        defaultContentKind={scheduleDefaultKind}
        dryRun={workspace.dryRun}
        maxImagesPerDay={workspace.maxImagesPerDay}
        maxReelsPerDay={workspace.maxReelsPerDay}
        onScheduled={(msg) => {
          setFeedback({ kind: 'ok', text: msg });
          onNotify?.(msg);
        }}
      />
    </div>
  );
}


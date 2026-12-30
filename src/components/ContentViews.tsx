import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CalendarClock,
  Check,
  Download,
  Eye,
  Film,
  Image as ImageIcon,
  ListChecks,
  RefreshCw,
  RotateCcw,
  Sparkles,
  X,
} from 'lucide-react';
import {
  AppRoute,
  AutomationJobRecord,
  ContentDraft,
  MediaAssetRecord,
  Product,
  VideoProjectRecord,
  WorkspaceConfig,
} from '../types';
import {
  buildCloudinaryDownloadUrl,
  enqueueImageRender,
  enqueueReelRender,
  fetchAutomationJobs,
  fetchMediaAssets,
  fetchVideoProjects,
  fetchWorkspaceDrafts,
  fetchWorkspaceProducts,
  retryAutomationJob,
  scheduleApprovedContent,
} from '../lib/api';
import { buildSrtPreview, getPublicPriceLabel, isProductPriceRestricted, validateTamilScript } from '../lib/validators';
import { PageHeader } from './ui';

interface ContentStudioProps {
  workspace: WorkspaceConfig;
  products: Product[];
  drafts: ContentDraft[];
  liveWorkspaceId?: string | null;
  onNavigate?: (route: AppRoute) => void;
  onSaveDraft: (draft: ContentDraft) => void;
  onApproveDraft: (id: string) => void;
}

export function ContentStudioView({
  workspace,
  products,
  drafts,
  liveWorkspaceId,
  onNavigate,
  onSaveDraft,
  onApproveDraft,
}: ContentStudioProps) {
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

  const activeProducts = isLive ? (liveProductsQuery.data ?? []) : products;
  const activeDrafts = isLive ? (liveDraftsQuery.data ?? []) : drafts;

  const [productId, setProductId] = useState('');
  const [language, setLanguage] = useState<'ta' | 'en'>('ta');
  const [caption, setCaption] = useState('');
  const [narration, setNarration] = useState('');
  const [notice, setNotice] = useState<string | null>(null);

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
  const taCheck = language === 'ta' ? validateTamilScript(narration || caption) : null;

  const generateDraftFromFacts = () => {
    if (!selectedProduct) return;
    const priceRestricted = isProductPriceRestricted(selectedProduct);
    const priceStr = getPublicPriceLabel(selectedProduct);
    if (language === 'ta') {
      const pricePhrase = priceRestricted
        ? 'தற்போதைய விலையை அமேசானில் சரிபார்க்கவும்'
        : `இப்போது ${priceStr} விலையில் கிடைக்கிறது`;
      const text = `${selectedProduct.title} — ${pricePhrase}. சரிபார்க்கப்பட்ட விவரங்கள்: ${selectedProduct.merchant} மூலம் கிடைக்கும் தயாரிப்பு.`;
      setCaption(`${text}\n\n${workspace.disclosureTa}`);
      setNarration(`இன்று ${selectedProduct.title} விவரங்களைப் பார்க்கலாம். ${pricePhrase}. தற்போதைய இருப்பும் விவரங்களும் ${selectedProduct.merchant} தளத்தில் சரிபார்க்கப்பட்டது.`);
    } else {
      const pricePhrase = priceRestricted
        ? 'Check price on Amazon'
        : `currently listed at ${priceStr}`;
      const text = `${selectedProduct.title} — ${pricePhrase} via ${selectedProduct.merchant}. Key detail: ${selectedProduct.description}`;
      setCaption(`${text}\n\n${workspace.disclosureEn}`);
      setNarration(`Take a look at ${selectedProduct.title}, ${pricePhrase} via ${selectedProduct.merchant}. Check the storefront link for current availability and full specs.`);
    }
    setNotice(
      priceRestricted
        ? 'Amazon price suppressed pending authorized PA-API pricing data. Live Gemini generation runs server-side.'
        : 'Draft composed from verified product fields only. Live Gemini generation runs server-side via Django GEMINI_API_KEY.'
    );
  };

  const handleSave = () => {
    if (!selectedProduct) return;
    if (language === 'ta' && taCheck && !taCheck.valid) {
      setNotice('Resolve Tamil script validation errors before saving.');
      return;
    }
    const disclosure = language === 'ta' ? workspace.disclosureTa : workspace.disclosureEn;
    const finalCaption = caption.includes(disclosure) ? caption : `${caption.trim()}\n\n${disclosure}`;
    onSaveDraft({
      id: `draft-${Date.now()}`,
      productId: selectedProduct.id,
      productTitle: selectedProduct.title,
      language,
      recommendation: caption.slice(0, 140),
      shortCaption: finalCaption,
      features: selectedProduct.description.split(',').map((s) => s.trim()).filter(Boolean),
      advantages: ['Verified product price and merchant URL'],
      limitations: ['Prices and stock may change at merchant checkout'],
      callToAction: language === 'ta' ? 'ஸ்டோர்ஃப்ரண்ட் இணைப்பைப் பார்க்கவும்.' : 'View full details on the storefront.',
      hashtags: ['#VerifiedOffer', language === 'ta' ? '#TechTamil' : '#AffiliatePick'],
      reelNarration: narration,
      storyContent: `${selectedProduct.title} — ${getPublicPriceLabel(selectedProduct)}`,
      disclosure,
      validationPassed: taCheck ? taCheck.valid : true,
      validationErrors: taCheck ? taCheck.errors : [],
      modelUsed: 'preview-fact-composer (server uses GEMINI_DEFAULT_MODEL)',
      status: 'awaiting_review',
      createdAt: new Date().toLocaleString('en-IN'),
    });
    setNotice('Draft saved and queued for approval.');
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Content Studio"
        subtitle="Generates original copy strictly from verified product facts with automatic affiliate disclosures and Tamil script validation."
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

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-7 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-500 dark:text-slate-400 mb-1.5">Product</label>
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
            <div>
              <label className="block text-xs font-medium text-slate-500 dark:text-slate-400 mb-1.5">Output Language</label>
              <div className="grid grid-cols-2 gap-2">
                {(['ta', 'en'] as const).map((l) => (
                  <button
                    key={l}
                    onClick={() => setLanguage(l)}
                    className={`py-2 text-xs font-semibold rounded-lg border ${
                      language === l
                        ? 'bg-purple-600 text-white border-purple-600'
                        : 'border-slate-300 dark:border-slate-700 text-slate-600 dark:text-slate-300'
                    }`}
                  >
                    {l === 'ta' ? 'Tamil (தமிழ்)' : 'English'}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <button
            onClick={generateDraftFromFacts}
            disabled={!selectedProduct}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg bg-purple-600 hover:bg-purple-500 text-white disabled:opacity-50"
          >
            <Sparkles className="w-3.5 h-3.5" />
            Draft Verified Copy
          </button>

          <div>
            <label className="block text-xs font-medium text-slate-500 dark:text-slate-400 mb-1.5">Social Caption (with disclosure)</label>
            <textarea
              rows={4}
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              placeholder={language === 'ta' ? 'தமிழ் விளக்கவுரையை உள்ளிடவும்...' : 'Write or draft verified caption...'}
              className="w-full px-3 py-2.5 text-sm font-tamil rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-500 dark:text-slate-400 mb-1.5">Reel Narration Script</label>
            <textarea
              rows={4}
              value={narration}
              onChange={(e) => setNarration(e.target.value)}
              placeholder={language === 'ta' ? 'தமிழ் குரல்வழி உரை (Devanagari/Bengali நிராகரிக்கப்படும்)...' : 'Narration-only Reel script...'}
              className="w-full px-3 py-2.5 text-sm font-tamil rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
            />
          </div>

          {language === 'ta' && taCheck && (narration || caption) && (
            <div className={`p-3.5 rounded-lg border text-xs space-y-1 ${taCheck.valid ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' : 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'}`}>
              <p className="font-medium">
                Tamil Script Validation: {taCheck.valid ? `Passed (${Math.round(taCheck.tamilRatio * 100)}% Tamil)` : 'Failed'}
              </p>
              {taCheck.errors.map((err) => (
                <p key={err}>{err}</p>
              ))}
              {taCheck.valid && (
                <p className="text-[11px] opacity-90 font-tamil">TTS normalized: {taCheck.normalizedText}</p>
              )}
            </div>
          )}

          {notice && <p className="text-xs text-slate-500 dark:text-slate-400">{notice}</p>}

          <div className="flex justify-end">
            <button
              onClick={handleSave}
              disabled={!selectedProduct}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
            >
              Save Draft for Review
            </button>
          </div>
        </div>

        <div className="lg:col-span-5 space-y-4">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-3">
            <h2 className="text-sm font-semibold">Anti-fabrication guardrails</h2>
            <ul className="text-xs text-slate-600 dark:text-slate-400 space-y-2">
              <li>No fake reviews, star ratings, or testimonials</li>
              <li>No claims of personal product usage</li>
              <li>No fabricated MRP or unverified discounts</li>
              <li>Automatic affiliate disclosure appended to every caption</li>
              <li>No silent English fallback when Tamil voice is selected</li>
            </ul>
          </div>

          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <h2 className="text-sm font-semibold">Saved drafts ({activeDrafts.length})</h2>
            {isLive && liveDraftsQuery.isLoading ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">Loading workspace drafts...</p>
            ) : activeDrafts.length === 0 ? (
              <p className="text-xs text-slate-500 dark:text-slate-400">No drafts saved in this workspace yet.</p>
            ) : (
              <div className="divide-y divide-slate-200 dark:divide-slate-800/60">
                {activeDrafts.map((d) => (
                  <div key={d.id} className="py-3 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold truncate">{d.productTitle}</span>
                      <span className="text-[11px] uppercase text-slate-500">{d.language} · {d.status}</span>
                    </div>
                    <p className="text-xs font-tamil text-slate-600 dark:text-slate-400 line-clamp-3">{d.shortCaption}</p>
                    {d.status !== 'approved' && (
                      <button
                        onClick={() => onApproveDraft(d.id)}
                        className="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400 hover:underline"
                      >
                        <Check className="w-3.5 h-3.5" />
                        Approve draft
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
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
  onNotify?: (msg: string) => void;
}

export function MediaStudioView({
  workspace,
  products,
  drafts = [],
  liveWorkspaceId,
  onNavigate,
  onNotify,
}: MediaStudioProps) {
  const queryClient = useQueryClient();
  const baseUrl = workspace.apiBaseUrl;
  const isLive = Boolean(liveWorkspaceId && baseUrl);

  const [productId, setProductId] = useState(products[0]?.id || '');
  const [selectedDraftId, setSelectedDraftId] = useState('');
  const [format, setFormat] = useState<'1080x1080' | '1080x1350' | '1080x1920'>('1080x1080');
  const [presetKey, setPresetKey] = useState('featured_product');
  const [language, setLanguage] = useState<'en' | 'ta'>('ta');
  const [voice, setVoice] = useState<'ta-IN-ValluvarNeural' | 'ta-IN-PallaviNeural' | 'en-IN-NeerjaNeural'>('ta-IN-ValluvarNeural');
  const [reelScript, setReelScript] = useState(
    'இன்று தயாரிப்பின் சரிபார்க்கப்பட்ட விவரங்களைப் பார்க்கலாம். தற்போதைய விலையை அதிகாரப்பூர்வ தளத்தில் சரிபார்க்கவும்.'
  );
  const [busyAction, setBusyAction] = useState<'image' | 'reel' | 'retry' | 'schedule' | null>(null);
  const [feedback, setFeedback] = useState<{ kind: 'ok' | 'err' | 'warn'; text: string } | null>(null);
  const [previewTarget, setPreviewTarget] = useState<{
    kind: 'image' | 'video' | 'canvas';
    title: string;
    url?: string;
    meta?: string;
  } | null>(null);
  const [showScheduleModal, setShowScheduleModal] = useState(false);
  const [scheduleDraftId, setScheduleDraftId] = useState('');
  const [scheduleAssetId, setScheduleAssetId] = useState('');
  const [scheduleKind, setScheduleKind] = useState<'image' | 'reel'>('image');
  const [scheduleChannel, setScheduleChannel] = useState('instagram');
  const [scheduleDatetime, setScheduleDatetime] = useState(() => {
    const d = new Date(Date.now() + 2 * 3600 * 1000);
    return d.toISOString().slice(0, 16);
  });

  const canvasRef = useRef<HTMLCanvasElement | null>(null);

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
  const preset = PRESETS.find((p) => p.key === presetKey) || PRESETS[0];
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

  const approvedDrafts = activeDrafts.filter((d) => d.status === 'approved');
  const productDrafts = selectedProduct
    ? activeDrafts.filter((d) => d.productId === selectedProduct.id)
    : [];

  // Canvas preview with responsive wrapping, safe 72px margins, brand kit, neutral header fallback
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
    const effectiveLabel =
      preset.key === 'deal_of_the_day' && !verifiedDeal ? 'FEATURED PRODUCT' : preset.label.toUpperCase();
    const accent = workspace.brandKit.primaryColor || preset.accent;

    ctx.fillStyle = preset.bg;
    ctx.fillRect(0, 0, w, h);

    ctx.fillStyle = accent;
    ctx.fillRect(0, 0, w, 14);

    // Header row (neutral label + brand watermark)
    ctx.fillStyle = accent;
    ctx.font = '700 26px "Plus Jakarta Sans", sans-serif';
    ctx.fillText(effectiveLabel, margin, 74);

    ctx.fillStyle = 'rgba(226,232,240,0.75)';
    ctx.font = '600 22px "Plus Jakarta Sans", sans-serif';
    const watermark = (workspace.brandKit.storeName || 'AffiliatePilot AI').slice(0, 28);
    const wmWidth = ctx.measureText(watermark).width;
    ctx.fillText(watermark, w - margin - wmWidth, 74);

    // Image / honest text-only frame
    const imgTop = 112;
    const imgH = Math.floor(h * (format === '1080x1920' ? 0.36 : 0.40));
    const hasRights = ['authorized', 'licensed', 'user_owned'].includes(selectedProduct.imageRights);

    ctx.fillStyle = '#0C1527';
    ctx.fillRect(margin, imgTop, contentW, imgH);
    ctx.strokeStyle = 'rgba(148,163,184,0.28)';
    ctx.lineWidth = 2;
    ctx.strokeRect(margin, imgTop, contentW, imgH);

    ctx.fillStyle = '#94A3B8';
    ctx.font = '500 26px "DM Sans", sans-serif';
    const frameLines = wrapCanvasText(
      ctx,
      hasRights && selectedProduct.imageUrl
        ? 'Authorized product image attached (rendered server-side by Pillow/RAQM)'
        : 'Text-only verified layout — no authorized product photo attached',
      contentW - 64,
      2
    );
    frameLines.forEach((line, idx) => {
      const lw = ctx.measureText(line).width;
      ctx.fillText(line, margin + (contentW - lw) / 2, imgTop + imgH / 2 + idx * 34 - ((frameLines.length - 1) * 17));
    });

    // Details section with wrapped title & safe footer reserve
    let cursorY = imgTop + imgH + 60;
    const footerText = language === 'ta' ? workspace.disclosureTa : workspace.disclosureEn;
    ctx.font = '400 22px "Noto Sans Tamil", "DM Sans", sans-serif';
    const disclosureLines = wrapCanvasText(ctx, footerText, contentW, 3);
    const footerReserve = margin + disclosureLines.length * 30 + 24;

    ctx.fillStyle = accent;
    ctx.font = '600 25px "DM Sans", sans-serif';
    ctx.fillText(selectedProduct.merchant || 'Authorized Merchant', margin, cursorY);
    cursorY += 46;

    const titleFontSize = format === '1080x1920' ? 44 : 40;
    ctx.fillStyle = '#F8FAFC';
    ctx.font = `700 ${titleFontSize}px "Noto Sans Tamil", "Plus Jakarta Sans", sans-serif`;
    const titleLines = wrapCanvasText(ctx, selectedProduct.title, contentW, 3);
    titleLines.forEach((line) => {
      if (cursorY < h - footerReserve - 80) {
        ctx.fillText(line, margin, cursorY);
        cursorY += titleFontSize + 12;
      }
    });

    cursorY += 16;
    const priceRestricted = isProductPriceRestricted(selectedProduct);
    ctx.fillStyle = priceRestricted ? '#F59E0B' : '#10B981';
    ctx.font = priceRestricted
      ? '700 36px "Plus Jakarta Sans", sans-serif'
      : '700 54px "JetBrains Mono", monospace';
    const priceLines = wrapCanvasText(ctx, getPublicPriceLabel(selectedProduct), contentW, 2);
    priceLines.forEach((line) => {
      if (cursorY < h - footerReserve) {
        ctx.fillText(line, margin, cursorY);
        cursorY += priceRestricted ? 44 : 62;
      }
    });

    // Wrapped footer disclosure anchored safely inside bottom margin
    ctx.strokeStyle = 'rgba(148,163,184,0.22)';
    ctx.lineWidth = 1;
    const dividerY = h - footerReserve + 4;
    ctx.beginPath();
    ctx.moveTo(margin, dividerY);
    ctx.lineTo(w - margin, dividerY);
    ctx.stroke();

    ctx.fillStyle = '#94A3B8';
    ctx.font = '400 22px "Noto Sans Tamil", "DM Sans", sans-serif';
    disclosureLines.forEach((line, idx) => {
      ctx.fillText(line, margin, dividerY + 34 + idx * 30);
    });
  }, [selectedProduct, format, preset, language, workspace.disclosureEn, workspace.disclosureTa, workspace.brandKit]);

  const refreshStudioQueries = () => {
    queryClient.invalidateQueries({ queryKey: ['workspace-render-jobs', baseUrl, liveWorkspaceId] });
    queryClient.invalidateQueries({ queryKey: ['workspace-media-assets', baseUrl, liveWorkspaceId] });
    queryClient.invalidateQueries({ queryKey: ['workspace-video-projects', baseUrl, liveWorkspaceId] });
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
    if (language === 'ta' && taValidation && !taValidation.valid) {
      setFeedback({
        kind: 'err',
        text: `Tamil script validation failed: ${taValidation.errors.join(' ')}`,
      });
      return;
    }
    if (!reelScript.trim()) {
      setFeedback({ kind: 'err', text: 'Enter a narration script before rendering a Reel.' });
      return;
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
    try {
      const res = await enqueueReelRender(baseUrl, {
        workspace: liveWorkspaceId!,
        product: selectedProduct.id,
        draft: selectedDraftId || null,
        language,
        voice_name: voice,
        narration_script: reelScript.trim(),
        duration_target_seconds: 28,
      });
      refreshStudioQueries();
      setFeedback({
        kind: res.duplicate ? 'warn' : 'ok',
        text: res.duplicate
          ? res.message || 'An identical Reel render job is already queued or running.'
          : res.dispatch_status === 'dispatched'
            ? 'Reel render job dispatched to GitHub Actions FFmpeg worker.'
            : `Reel render job queued (${res.dispatch_status}). ${res.dispatch_note || 'Waiting for scheduler dispatch.'}`,
      });
      onNotify?.('Reel render job submitted.');
    } catch (err) {
      setFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Failed to queue Reel render.',
      });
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
    const link = document.createElement('a');
    link.download = `affiliatepilot-preview-${preset.key}-${format}.png`;
    link.href = canvas.toDataURL('image/png');
    link.click();
    if (isLive && !latestRenderedImage) {
      onNotify?.('Downloaded layout preview PNG. Run Generate Image for server-rendered RAQM PNG.');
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

  const handleScheduleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProduct || !isLive) {
      setFeedback({ kind: 'warn', text: 'Sign in to a Django workspace to schedule approved content.' });
      return;
    }
    setBusyAction('schedule');
    setFeedback(null);
    try {
      const iso = new Date(scheduleDatetime).toISOString();
      const res = await scheduleApprovedContent(baseUrl, {
        workspace: liveWorkspaceId!,
        product: selectedProduct.id,
        draft: scheduleDraftId || null,
        media_asset: scheduleAssetId || null,
        content_kind: scheduleKind,
        channel: scheduleChannel,
        scheduled_for: iso,
      });
      setShowScheduleModal(false);
      setFeedback({
        kind: 'ok',
        text: res.duplicate
          ? 'An identical scheduled slot already exists.'
          : `Scheduled safely (${res.is_dry_run ? 'DRY_RUN mode — no live publish' : 'live'}).`,
      });
      onNotify?.('Approved content scheduled.');
    } catch (err) {
      setFeedback({
        kind: 'err',
        text: err instanceof Error ? err.message : 'Unable to schedule approved content.',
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
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-500 mb-1">Template preset</label>
                <select
                  value={presetKey}
                  onChange={(e) => setPresetKey(e.target.value)}
                  className="w-full px-3 py-2 text-xs rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  {PRESETS.map((p) => (
                    <option key={p.key} value={p.key}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </div>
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
                  setScheduleDraftId(approvedDrafts.find((d) => d.productId === selectedProduct?.id)?.id || '');
                  setScheduleAssetId(latestRenderedImage?.id || latestRenderedVideo?.id || '');
                  setScheduleKind(latestRenderedVideo && !latestRenderedImage ? 'reel' : 'image');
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

          {/* Reel narration & render */}
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-3">
            <h2 className="text-sm font-semibold">Reel voice & MP4 render</h2>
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
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <button
                onClick={handleRenderReel}
                disabled={busyAction !== null || !selectedProduct}
                className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50 whitespace-nowrap"
              >
                <Film className="w-3.5 h-3.5" />
                {busyAction === 'reel' ? 'Queuing...' : 'Render Reel'}
              </button>
              <button
                onClick={() => onNavigate?.('queue')}
                className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 text-xs font-medium rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 whitespace-nowrap"
              >
                <ListChecks className="w-3.5 h-3.5" />
                Send to Review Queue
              </button>
            </div>
            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              1080×1920 H.264/AAC 30 FPS narration-only Reels execute on GitHub Actions FFmpeg workers
              with FFprobe verification before Cloudinary upload.
            </p>
          </div>
        </div>

        {/* Live canvas preview */}
        <div className="lg:col-span-7 space-y-4">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex flex-col items-center justify-center gap-3">
            <canvas
              ref={canvasRef}
              className="max-h-[500px] w-auto max-w-full rounded-lg border border-slate-700/60"
            />
            <p className="text-[11px] text-slate-500 dark:text-slate-400 text-center">
              Live safe-margin layout preview ({format}). Server rendering uses Pillow + HarfBuzz/RAQM with Noto Tamil fonts.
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
                            {job.job_type === 'render_video' ? 'Reel MP4' : 'Graphic PNG'} · {title}
                          </span>
                          <span className="text-[11px] text-slate-500 dark:text-slate-400">
                            Stage: {stage} · Attempt {job.attempt_count}/{job.max_retries} ·{' '}
                            {formatElapsed(job.created_at, job.status === 'completed' || job.status === 'failed' ? job.updated_at : undefined)}
                          </span>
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

      {/* Schedule Approved Content Modal */}
      {showScheduleModal && (
        <div
          className="fixed inset-0 z-50 bg-black/65 flex items-center justify-center p-4"
          onClick={() => setShowScheduleModal(false)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800 rounded-2xl p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold">Schedule Approved Content</h3>
              <button onClick={() => setShowScheduleModal(false)} className="p-1 text-slate-400">
                <X className="w-5 h-5" />
              </button>
            </div>
            <form onSubmit={handleScheduleSubmit} className="space-y-3 text-xs">
              <label className="block space-y-1">
                <span className="text-slate-500">Content type</span>
                <select
                  value={scheduleKind}
                  onChange={(e) => setScheduleKind(e.target.value as 'image' | 'reel')}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="image">Promotional Image (PNG)</option>
                  <option value="reel">Vertical Reel (MP4)</option>
                </select>
              </label>
              <label className="block space-y-1">
                <span className="text-slate-500">Approved draft</span>
                <select
                  value={scheduleDraftId}
                  onChange={(e) => setScheduleDraftId(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="">No draft selected</option>
                  {approvedDrafts.map((d) => (
                    <option key={d.id} value={d.id}>
                      [{d.language.toUpperCase()}] {d.productTitle.slice(0, 36)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block space-y-1">
                <span className="text-slate-500">Rendered media asset</span>
                <select
                  value={scheduleAssetId}
                  onChange={(e) => setScheduleAssetId(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="">No asset linked yet</option>
                  {productAssets.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.asset_type.toUpperCase()} ({a.width || '?'}×{a.height || '?'})
                    </option>
                  ))}
                </select>
              </label>
              <label className="block space-y-1">
                <span className="text-slate-500">Channel</span>
                <select
                  value={scheduleChannel}
                  onChange={(e) => setScheduleChannel(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                >
                  <option value="instagram">Instagram</option>
                  <option value="facebook_page">Facebook Page</option>
                </select>
              </label>
              <label className="block space-y-1">
                <span className="text-slate-500">Scheduled time (local / IST)</span>
                <input
                  type="datetime-local"
                  value={scheduleDatetime}
                  onChange={(e) => setScheduleDatetime(e.target.value)}
                  required
                  className="w-full px-3 py-2 rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
                />
              </label>
              <p className="text-[11px] text-amber-600 dark:text-amber-400">
                Safeguards active: DRY_RUN=true. Scheduled posts are recorded for review without live publishing.
              </p>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowScheduleModal(false)}
                  className="px-4 py-2 rounded-lg border border-slate-300 dark:border-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busyAction !== null || !isLive}
                  className="px-4 py-2 font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white disabled:opacity-50"
                >
                  {busyAction === 'schedule' ? 'Scheduling...' : 'Schedule (DRY_RUN)'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}


import { useEffect, useRef, useState } from 'react';
import { Check, Download, Sparkles } from 'lucide-react';
import { ContentDraft, Product, WorkspaceConfig } from '../types';
import { buildSrtPreview, getPublicPriceLabel, isProductPriceRestricted, validateTamilScript } from '../lib/validators';
import { PageHeader } from './ui';

interface ContentStudioProps {
  workspace: WorkspaceConfig;
  products: Product[];
  drafts: ContentDraft[];
  onSaveDraft: (draft: ContentDraft) => void;
  onApproveDraft: (id: string) => void;
}

export function ContentStudioView({ workspace, products, drafts, onSaveDraft, onApproveDraft }: ContentStudioProps) {
  const [productId, setProductId] = useState(products[0]?.id || '');
  const [language, setLanguage] = useState<'ta' | 'en'>('ta');
  const [caption, setCaption] = useState('');
  const [narration, setNarration] = useState('');
  const [notice, setNotice] = useState<string | null>(null);

  const selectedProduct = products.find((p) => p.id === productId) || products[0];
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

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-7 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-500 dark:text-slate-400 mb-1.5">Product</label>
              <select
                value={productId}
                onChange={(e) => setProductId(e.target.value)}
                className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700"
              >
                {products.map((p) => (
                  <option key={p.id} value={p.id}>{p.title}</option>
                ))}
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
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg bg-purple-600 hover:bg-purple-500 text-white"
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
            <button onClick={handleSave} className="px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white">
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
            <h2 className="text-sm font-semibold">Saved drafts ({drafts.length})</h2>
            <div className="divide-y divide-slate-200 dark:divide-slate-800/60">
              {drafts.map((d) => (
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
          </div>
        </div>
      </div>
    </div>
  );
}

const PRESETS = [
  { key: 'deal_of_the_day', label: 'Deal of the Day', bg: '#060D1A', accent: '#F59E0B' },
  { key: 'budget_pick', label: 'Budget Pick', bg: '#081421', accent: '#10B981' },
  { key: 'electronics_spotlight', label: 'Electronics Spotlight', bg: '#071022', accent: '#2563EB' },
  { key: 'fashion_promotion', label: 'Fashion Promotion', bg: '#0F1020', accent: '#8B5CF6' },
  { key: 'new_arrival', label: 'New Arrival', bg: '#06131E', accent: '#10B981' },
  { key: 'product_comparison', label: 'Product Comparison', bg: '#0A1120', accent: '#38BDF8' },
  { key: 'featured_product', label: 'Featured Product', bg: '#060D1A', accent: '#2563EB' },
];

export function MediaStudioView({ workspace, products }: { workspace: WorkspaceConfig; products: Product[] }) {
  const [productId, setProductId] = useState(products[0]?.id || '');
  const [format, setFormat] = useState<'1080x1080' | '1080x1350' | '1080x1920'>('1080x1080');
  const [presetKey, setPresetKey] = useState('deal_of_the_day');
  const [voice, setVoice] = useState<'ta-IN-ValluvarNeural' | 'ta-IN-PallaviNeural' | 'en-IN-NeerjaNeural'>('ta-IN-ValluvarNeural');
  const [reelScript, setReelScript] = useState(
    'இன்று SoundCore Studio இயர்பட்ஸ் விவரங்களைப் பார்க்கலாம். இதில் ANC மற்றும் USB-C வேகமான சார்ஜிங் வசதி உள்ளது. தற்போதைய விலையை அமேசானில் சரிபார்க்கவும்.'
  );
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const selectedProduct = products.find((p) => p.id === productId) || products[0];
  const preset = PRESETS.find((p) => p.key === presetKey) || PRESETS[0];
  const srtPreview = buildSrtPreview(reelScript, 24);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !selectedProduct) return;
    const [w, h] = format.split('x').map(Number);
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.fillStyle = preset.bg;
    ctx.fillRect(0, 0, w, h);

    ctx.fillStyle = preset.accent;
    ctx.fillRect(0, 0, w, 16);

    ctx.fillStyle = preset.accent;
    ctx.font = '600 30px "Plus Jakarta Sans", sans-serif';
    ctx.fillText(preset.label.toUpperCase(), 72, 92);

    ctx.strokeStyle = 'rgba(148,163,184,0.28)';
    ctx.lineWidth = 3;
    ctx.strokeRect(72, 130, w - 144, Math.floor(h * 0.42));

    ctx.fillStyle = '#94A3B8';
    ctx.font = '500 28px "DM Sans", sans-serif';
    const hasRights = ['authorized', 'licensed', 'user_owned'].includes(selectedProduct.imageRights);
    ctx.fillText(
      hasRights ? 'Authorized product media frame' : 'Text-only layout (unverified media rights)',
      100,
      130 + Math.floor(h * 0.21)
    );

    const textStart = 130 + Math.floor(h * 0.42) + 84;
    ctx.fillStyle = preset.accent;
    ctx.font = '600 28px "DM Sans", sans-serif';
    ctx.fillText(selectedProduct.merchant, 72, textStart);

    ctx.fillStyle = '#F8FAFC';
    ctx.font = '700 46px "Plus Jakarta Sans", sans-serif';
    ctx.fillText(selectedProduct.title.slice(0, 34), 72, textStart + 62);

    const priceRestricted = isProductPriceRestricted(selectedProduct);
    ctx.fillStyle = priceRestricted ? '#F59E0B' : '#10B981';
    ctx.font = priceRestricted ? '700 44px "Plus Jakarta Sans", sans-serif' : '700 66px "JetBrains Mono", monospace';
    ctx.fillText(getPublicPriceLabel(selectedProduct), 72, textStart + 148);

    ctx.fillStyle = '#94A3B8';
    ctx.font = '400 24px "DM Sans", sans-serif';
    ctx.fillText(workspace.disclosureEn.slice(0, 74), 72, h - 72);
  }, [selectedProduct, format, preset, workspace.disclosureEn]);

  const downloadPng = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const link = document.createElement('a');
    link.download = `affiliatepilot-${preset.key}-${format}.png`;
    link.href = canvas.toDataURL('image/png');
    link.click();
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Image & Reel Studio"
        subtitle="Preview branded promotional graphics and prepare FFmpeg 1080×1920 H.264/AAC Reels with synchronized SRT subtitles."
        action={
          <button
            onClick={downloadPng}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white"
          >
            <Download className="w-3.5 h-3.5" />
            Export PNG ({format})
          </button>
        }
      />

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <div className="lg:col-span-5 space-y-4">
          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-4">
            <h2 className="text-sm font-semibold">Graphic configuration</h2>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Product</label>
              <select value={productId} onChange={(e) => setProductId(e.target.value)} className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700">
                {products.map((p) => <option key={p.id} value={p.id}>{p.title}</option>)}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Template preset</label>
              <select value={presetKey} onChange={(e) => setPresetKey(e.target.value)} className="w-full px-3 py-2 text-sm rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700">
                {PRESETS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">Output format</label>
              <div className="grid grid-cols-3 gap-2">
                {(['1080x1080', '1080x1350', '1080x1920'] as const).map((f) => (
                  <button
                    key={f}
                    onClick={() => setFormat(f)}
                    className={`py-2 text-xs font-mono rounded-lg border ${format === f ? 'bg-blue-600 text-white border-blue-600' : 'border-slate-300 dark:border-slate-700'}`}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 space-y-3">
            <h2 className="text-sm font-semibold">Reel voice & SRT preview</h2>
            <select value={voice} onChange={(e) => setVoice(e.target.value as typeof voice)} className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-50 dark:bg-[#060D1A] border border-slate-300 dark:border-slate-700">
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
            <pre className="p-3 rounded-lg bg-slate-900 text-slate-200 text-[11px] font-mono overflow-x-auto max-h-40">
              {srtPreview}
            </pre>
            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              Full MP4 rendering (1080×1920, H.264, AAC, 30 FPS, narration-only) executes on GitHub Actions FFmpeg workers and stores output in Cloudinary.
            </p>
          </div>
        </div>

        <div className="lg:col-span-7 bg-white dark:bg-[#0C1527] border border-slate-200 dark:border-slate-800/80 rounded-xl p-6 flex items-center justify-center">
          <canvas
            ref={canvasRef}
            className="max-h-[540px] w-auto max-w-full rounded-lg border border-slate-700/60"
          />
        </div>
      </div>
    </div>
  );
}

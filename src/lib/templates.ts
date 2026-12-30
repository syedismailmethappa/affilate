import { ContentDraft, Product } from '../types';
import { getPublicPriceLabel, isProductPriceRestricted, validateTamilScript } from './validators';

export type TemplateLayoutType =
  | 'editorial'
  | 'split'
  | 'centered'
  | 'spec_grid'
  | 'luxury_frame'
  | 'diagonal'
  | 'typography'
  | 'comparison'
  | 'promo'
  | 'studio_light'
  | 'cyber_grid';

export type TemplateCategory = 'Tech' | 'Luxury' | 'Minimal' | 'Editorial' | 'Promotional';

export interface StudioTemplate {
  id: string;
  label: string;
  eyebrow: string;
  category: TemplateCategory;
  layoutType: TemplateLayoutType;
  bgTop: string;
  bgBottom: string;
  accent: string;
  surfaceTint: string;
  textPrimary: string;
  textMuted: string;
  isLight?: boolean;
  defaultAnimation: string;
  fontStyle: 'geometric' | 'editorial' | 'mono' | 'bold';
  description: string;
  requiresVerifiedDeal?: boolean;
  requiresComparison?: boolean;
}

export const STUDIO_TEMPLATES: StudioTemplate[] = [
  {
    id: 'cinematic_tech',
    label: 'Cinematic Tech',
    eyebrow: 'CINEMATIC TECH',
    category: 'Tech',
    layoutType: 'editorial',
    bgTop: '#040A18',
    bgBottom: '#0B1C3A',
    accent: '#2563EB',
    surfaceTint: '#0D1A33',
    textPrimary: '#F8FAFC',
    textMuted: '#94A3B8',
    defaultAnimation: 'cinematic_reveal',
    fontStyle: 'geometric',
    description: 'Widescreen spotlight framing with crisp lower-third specs.',
  },
  {
    id: 'neon_gaming',
    label: 'Neon Gaming',
    eyebrow: 'NEON GAMING',
    category: 'Tech',
    layoutType: 'diagonal',
    bgTop: '#090616',
    bgBottom: '#180B33',
    accent: '#8B5CF6',
    surfaceTint: '#160F2E',
    textPrimary: '#F8FAFC',
    textMuted: '#C4B5FD',
    defaultAnimation: 'dynamic_zoom',
    fontStyle: 'bold',
    description: 'High-contrast diagonal slash with kinetic corner ticks.',
  },
  {
    id: 'luxury_black_gold',
    label: 'Luxury Black & Gold',
    eyebrow: 'LUXURY EDITION',
    category: 'Luxury',
    layoutType: 'luxury_frame',
    bgTop: '#08080A',
    bgBottom: '#161410',
    accent: '#D4AF37',
    surfaceTint: '#14120F',
    textPrimary: '#FAFAF9',
    textMuted: '#A8A29E',
    defaultAnimation: 'luxury_pan',
    fontStyle: 'editorial',
    description: 'Hairline double border frame on deep obsidian matte.',
  },
  {
    id: 'minimal_showcase',
    label: 'Minimal Showcase',
    eyebrow: 'MINIMAL SHOWCASE',
    category: 'Minimal',
    layoutType: 'centered',
    bgTop: '#0B1220',
    bgBottom: '#142033',
    accent: '#10B981',
    surfaceTint: '#101A2B',
    textPrimary: '#F8FAFC',
    textMuted: '#94A3B8',
    defaultAnimation: 'minimal_fade',
    fontStyle: 'geometric',
    description: 'Quiet centered hero frame with generous negative space.',
  },
  {
    id: 'modern_unboxing',
    label: 'Modern Unboxing',
    eyebrow: 'MODERN UNBOXING',
    category: 'Tech',
    layoutType: 'split',
    bgTop: '#09141E',
    bgBottom: '#102835',
    accent: '#22D3EE',
    surfaceTint: '#0F2230',
    textPrimary: '#F8FAFC',
    textMuted: '#94A3B8',
    defaultAnimation: 'smooth_parallax',
    fontStyle: 'geometric',
    description: 'Asymmetric split layout pairing hero visual and callouts.',
  },
  {
    id: 'clean_white_studio',
    label: 'Clean White Studio',
    eyebrow: 'STUDIO EDITION',
    category: 'Minimal',
    layoutType: 'studio_light',
    bgTop: '#F8FAFC',
    bgBottom: '#E2E8F0',
    accent: '#0F172A',
    surfaceTint: '#FFFFFF',
    textPrimary: '#0F172A',
    textMuted: '#475569',
    isLight: true,
    defaultAnimation: 'minimal_fade',
    fontStyle: 'geometric',
    description: 'Crisp gallery-light backdrop suited for everyday essentials.',
  },
  {
    id: 'gradient_reveal',
    label: 'Gradient Reveal',
    eyebrow: 'GRADIENT REVEAL',
    category: 'Editorial',
    layoutType: 'editorial',
    bgTop: '#091026',
    bgBottom: '#1B1138',
    accent: '#6366F1',
    surfaceTint: '#141633',
    textPrimary: '#F8FAFC',
    textMuted: '#A5B4FC',
    defaultAnimation: 'cinematic_reveal',
    fontStyle: 'geometric',
    description: 'Indigo atmospheric depth with anchored editorial headline.',
  },
  {
    id: 'feature_breakdown',
    label: 'Feature Breakdown',
    eyebrow: 'FEATURE BREAKDOWN',
    category: 'Tech',
    layoutType: 'spec_grid',
    bgTop: '#061417',
    bgBottom: '#0D262B',
    accent: '#10B981',
    surfaceTint: '#0C2126',
    textPrimary: '#F8FAFC',
    textMuted: '#94A3B8',
    defaultAnimation: 'smooth_parallax',
    fontStyle: 'mono',
    description: 'Structured 2×2 verified spec matrix below the hero slot.',
  },
  {
    id: 'dark_cyber_tech',
    label: 'Dark Cyber Tech',
    eyebrow: 'CYBER TECH',
    category: 'Tech',
    layoutType: 'cyber_grid',
    bgTop: '#030914',
    bgBottom: '#071A2E',
    accent: '#06B6D4',
    surfaceTint: '#091828',
    textPrimary: '#ECFEFF',
    textMuted: '#67E8F9',
    defaultAnimation: 'dynamic_zoom',
    fontStyle: 'mono',
    description: 'Blueprint grid lines with crisp HUD coordinates.',
  },
  {
    id: 'elegant_lifestyle',
    label: 'Elegant Lifestyle',
    eyebrow: 'LIFESTYLE EDIT',
    category: 'Luxury',
    layoutType: 'split',
    bgTop: '#141114',
    bgBottom: '#241D22',
    accent: '#C084FC',
    surfaceTint: '#1D171C',
    textPrimary: '#FAF5FF',
    textMuted: '#D8B4FE',
    defaultAnimation: 'luxury_pan',
    fontStyle: 'editorial',
    description: 'Magazine-style sidebar composition with calm spacing.',
  },
  {
    id: 'minimal_typography',
    label: 'Minimal Typography',
    eyebrow: 'EDITORIAL PICK',
    category: 'Editorial',
    layoutType: 'typography',
    bgTop: '#0A0F1A',
    bgBottom: '#111827',
    accent: '#3B82F6',
    surfaceTint: '#111827',
    textPrimary: '#F8FAFC',
    textMuted: '#94A3B8',
    defaultAnimation: 'minimal_fade',
    fontStyle: 'bold',
    description: 'Oversized headline-led card ideal when no photo exists.',
  },
  {
    id: 'verified_comparison',
    label: 'Verified Comparison',
    eyebrow: 'VERIFIED COMPARISON',
    category: 'Editorial',
    layoutType: 'comparison',
    bgTop: '#071120',
    bgBottom: '#0E1D34',
    accent: '#2563EB',
    surfaceTint: '#0F1D33',
    textPrimary: '#F8FAFC',
    textMuted: '#94A3B8',
    defaultAnimation: 'smooth_parallax',
    fontStyle: 'mono',
    description: 'Two-column verified spec table (requires verified data).',
    requiresComparison: true,
  },
  {
    id: 'summer_sale',
    label: 'Summer Sale',
    eyebrow: 'SEASONAL OFFER',
    category: 'Promotional',
    layoutType: 'promo',
    bgTop: '#140F06',
    bgBottom: '#261B0A',
    accent: '#F59E0B',
    surfaceTint: '#211709',
    textPrimary: '#FFFBEB',
    textMuted: '#FDE68A',
    defaultAnimation: 'dynamic_zoom',
    fontStyle: 'bold',
    description: 'Warm amber promotional frame for verified active deals.',
    requiresVerifiedDeal: true,
  },
  {
    id: 'festival_promo',
    label: 'Festival Promotion',
    eyebrow: 'FESTIVAL OFFER',
    category: 'Promotional',
    layoutType: 'promo',
    bgTop: '#1A0B14',
    bgBottom: '#2E1220',
    accent: '#F97316',
    surfaceTint: '#28111B',
    textPrimary: '#FFF7ED',
    textMuted: '#FDBA74',
    defaultAnimation: 'cinematic_reveal',
    fontStyle: 'bold',
    description: 'Celebration banner tuned for seasonal verified offers.',
    requiresVerifiedDeal: true,
  },
  {
    id: 'premium_launch',
    label: 'Premium Launch',
    eyebrow: 'PREMIUM LAUNCH',
    category: 'Luxury',
    layoutType: 'luxury_frame',
    bgTop: '#060B18',
    bgBottom: '#0F1A30',
    accent: '#10B981',
    surfaceTint: '#0B1629',
    textPrimary: '#F8FAFC',
    textMuted: '#94A3B8',
    defaultAnimation: 'cinematic_reveal',
    fontStyle: 'geometric',
    description: 'Launch announcement frame with emerald hairline accents.',
  },
];

export function getTemplateById(id: string): StudioTemplate {
  return STUDIO_TEMPLATES.find((t) => t.id === id) || STUDIO_TEMPLATES[0];
}

export function isProductDealVerified(product?: Product | null): boolean {
  if (!product) return false;
  if (isProductPriceRestricted(product)) return false;
  return Boolean(
    product.originalPriceVerified &&
      product.originalPrice &&
      product.currentPrice &&
      product.originalPrice > product.currentPrice
  );
}

export interface ReadinessCheckItem {
  id: string;
  label: string;
  passed: boolean;
  hint: string;
  weight: number;
}

export interface ProductReadinessResult {
  score: number;
  tier: 'ready' | 'partial' | 'incomplete';
  label: string;
  checks: ReadinessCheckItem[];
  missing: string[];
}

export function computeProductReadiness(product: Product): ProductReadinessResult {
  const hasImage = Boolean(
    product.imageUrl || (product.mediaItems && product.mediaItems.length > 0)
  );
  const authorizedStatuses = new Set(['authorized', 'licensed', 'user_owned']);
  const hasRightsCleared = Boolean(
    authorizedStatuses.has(product.imageRights) ||
      (product.imageRightsStatus && authorizedStatuses.has(product.imageRightsStatus)) ||
      product.mediaItems?.some(
        (m) => m.can_use_in_render || authorizedStatuses.has(m.rights_status)
      )
  );
  const hasUrl = Boolean(product.affiliateUrl && /^https?:\/\//i.test(product.affiliateUrl));
  const hasDesc = Boolean(product.description && product.description.trim().length >= 20);
  const hasCategory = Boolean(product.category && product.category.trim().length > 0);
  const isVerified = Boolean(product.verifiedAt) || product.status === 'approved';
  const isApproved = product.status === 'approved';
  const priceReady =
    isProductPriceRestricted(product) || (typeof product.currentPrice === 'number' && product.currentPrice > 0);

  const checks: ReadinessCheckItem[] = [
    {
      id: 'title',
      label: 'Product title & category',
      passed: Boolean(product.title?.trim() && hasCategory),
      hint: 'Add a clear title and category for storefront filtering.',
      weight: 10,
    },
    {
      id: 'description',
      label: 'Verified specifications',
      passed: hasDesc,
      hint: 'Include at least 20 characters of factual product details.',
      weight: 15,
    },
    {
      id: 'affiliate_url',
      label: 'Valid affiliate URL',
      passed: hasUrl,
      hint: 'Attach a valid https:// merchant affiliate link.',
      weight: 15,
    },
    {
      id: 'price',
      label: 'Pricing policy compliant',
      passed: priceReady,
      hint: 'Enter verified pricing or keep Amazon restricted mode active.',
      weight: 10,
    },
    {
      id: 'media',
      label: 'Product image uploaded',
      passed: hasImage,
      hint: 'Upload an authorized product image (or use text-only template).',
      weight: 15,
    },
    {
      id: 'rights',
      label: 'Media rights verified',
      passed: hasImage ? hasRightsCleared : false,
      hint: 'Confirm license and permission evidence for uploaded media.',
      weight: 15,
    },
    {
      id: 'verified',
      label: 'Facts verified',
      passed: isVerified,
      hint: 'Run verification after checking URL, specs, and merchant.',
      weight: 10,
    },
    {
      id: 'approved',
      label: 'Human approval complete',
      passed: isApproved,
      hint: 'Approve the product before scheduling social posts.',
      weight: 10,
    },
  ];

  const score = checks.reduce((sum, item) => sum + (item.passed ? item.weight : 0), 0);
  const missing = checks.filter((c) => !c.passed).map((c) => c.label);

  if (score >= 85) {
    return { score, tier: 'ready', label: 'Ready to publish', checks, missing };
  }
  if (score >= 55) {
    return { score, tier: 'partial', label: 'Needs review', checks, missing };
  }
  return { score, tier: 'incomplete', label: 'Incomplete', checks, missing };
}

export interface QualityCheckItem {
  id: string;
  label: string;
  passed: boolean;
  detail: string;
}

export function evaluateContentQuality(
  caption: string,
  narration: string,
  language: 'ta' | 'en',
  disclosure: string,
  product?: Product | null
): { score: number; passedAll: boolean; checks: QualityCheckItem[] } {
  const trimmedCaption = caption.trim();
  const hasDisclosure =
    trimmedCaption.includes(disclosure.trim()) ||
    /affiliate|commission|பங்கு|இணைப்பு/i.test(trimmedCaption);
  const hasBannedHype = /\b(guaranteed 100%|free money|lowest price ever|buy now or regret|click here fast)\b/i.test(
    trimmedCaption
  );
  const lengthOk = trimmedCaption.length >= 40 && trimmedCaption.length <= 2200;
  const priceRestricted = product ? isProductPriceRestricted(product) : false;
  const leaksAmazonPrice = priceRestricted && /₹\s*\d/.test(trimmedCaption);
  const taResult = language === 'ta' ? validateTamilScript(narration || trimmedCaption) : { valid: true, errors: [] };
  const productTitleRef = product
    ? trimmedCaption.toLowerCase().includes(product.title.split(' ').slice(0, 2).join(' ').toLowerCase())
    : trimmedCaption.length > 0;

  const checks: QualityCheckItem[] = [
    {
      id: 'length',
      label: 'Caption length (40–2,200 chars)',
      passed: lengthOk,
      detail: `${trimmedCaption.length} characters`,
    },
    {
      id: 'disclosure',
      label: 'Affiliate disclosure included',
      passed: hasDisclosure,
      detail: hasDisclosure ? 'Disclosure detected' : 'Append required disclosure',
    },
    {
      id: 'language',
      label: language === 'ta' ? 'Tamil script validation' : 'Language check',
      passed: taResult.valid,
      detail: taResult.valid ? 'Script clean' : taResult.errors[0] || 'Check Tamil glyphs',
    },
    {
      id: 'amazon_price',
      label: 'Price compliance safeguard',
      passed: !leaksAmazonPrice,
      detail: leaksAmazonPrice
        ? 'Remove numeric ₹ price for restricted Amazon listing'
        : priceRestricted
          ? 'Restricted price properly suppressed'
          : 'Pricing policy compliant',
    },
    {
      id: 'hype',
      label: 'No misleading hype phrases',
      passed: !hasBannedHype,
      detail: hasBannedHype ? 'Remove exaggerated claims' : 'Fact-grounded tone',
    },
    {
      id: 'product_match',
      label: 'References active product',
      passed: productTitleRef,
      detail: productTitleRef ? 'Product matched' : 'Mention the selected product name',
    },
  ];

  const passedCount = checks.filter((c) => c.passed).length;
  const score = Math.round((passedCount / checks.length) * 100);
  return { score, passedAll: passedCount === checks.length, checks };
}

export function formatDraftPriceHint(product?: Product | null): string {
  if (!product) return 'Check merchant site';
  return getPublicPriceLabel(product);
}

export function draftMatchesProduct(draft: ContentDraft, productId: string): boolean {
  return draft.productId === productId;
}

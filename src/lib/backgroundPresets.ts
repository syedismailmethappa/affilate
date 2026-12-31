export type BackgroundMode = 'auto' | 'manual' | 'random' | 'per_scene';
export type SpotlightPosition = 'top' | 'center' | 'left' | 'right' | 'bottom';

export interface BackgroundPreset {
  id: string;
  index: number;
  label: string;
  bgTop: string;
  bgBottom: string;
  primary: string;
  secondary: string;
  isLight: boolean;
  spotlightDefault: SpotlightPosition;
  blurDefault: number;
  recommendedCategories: string[];
  description: string;
}

export interface BackgroundConfig {
  mode: BackgroundMode;
  preset_id?: string | null;
  scene_preset_ids?: string[];
  primary_color?: string | null;
  secondary_color?: string | null;
  gradient_intensity: number; // 0..1
  spotlight_position: SpotlightPosition;
  bg_blur: number; // 0..100
}

export const BACKGROUND_PRESETS: BackgroundPreset[] = [
  {
    id: 'luxury_black_gold',
    index: 1,
    label: 'Luxury Black & Gold',
    bgTop: '#070709',
    bgBottom: '#1C160B',
    primary: '#D4AF37',
    secondary: '#F5D061',
    isLight: false,
    spotlightDefault: 'top',
    blurDefault: 32,
    recommendedCategories: ['fashion', 'beauty', 'accessories', 'jewelry'],
    description: 'Deep obsidian matte swept by warm champagne-gold rays.',
  },
  {
    id: 'clean_white_studio',
    index: 2,
    label: 'Clean White Studio',
    bgTop: '#FFFFFF',
    bgBottom: '#E2E8F0',
    primary: '#0F172A',
    secondary: '#2563EB',
    isLight: true,
    spotlightDefault: 'top',
    blurDefault: 42,
    recommendedCategories: ['home_kitchen', 'books', 'beauty', 'health', 'accessories'],
    description: 'Bright daylight cyclorama backdrop with crisp shadows.',
  },
  {
    id: 'electric_blue',
    index: 3,
    label: 'Electric Blue',
    bgTop: '#04122B',
    bgBottom: '#0B2E6B',
    primary: '#3B82F6',
    secondary: '#22D3EE',
    isLight: false,
    spotlightDefault: 'center',
    blurDefault: 36,
    recommendedCategories: ['smartphones', 'electronics', 'computers', 'gadgets'],
    description: 'High-energy cobalt and cyan commercial tech lighting.',
  },
  {
    id: 'cyber_purple',
    index: 4,
    label: 'Cyber Purple',
    bgTop: '#0B041A',
    bgBottom: '#2B1055',
    primary: '#8B5CF6',
    secondary: '#EC4899',
    isLight: false,
    spotlightDefault: 'right',
    blurDefault: 34,
    recommendedCategories: ['electronics', 'computers', 'gaming', 'smartphones'],
    description: 'Ultraviolet gradient with crisp magenta rim accents.',
  },
  {
    id: 'sunset_orange',
    index: 5,
    label: 'Sunset Orange',
    bgTop: '#240B14',
    bgBottom: '#5C1E0B',
    primary: '#F97316',
    secondary: '#FBBF24',
    isLight: false,
    spotlightDefault: 'left',
    blurDefault: 40,
    recommendedCategories: ['fashion', 'sports', 'fitness', 'accessories', 'other'],
    description: 'Warm amber-to-ember twilight wash for launches.',
  },
  {
    id: 'emerald_green',
    index: 6,
    label: 'Emerald Green',
    bgTop: '#031A14',
    bgBottom: '#0B3B2E',
    primary: '#10B981',
    secondary: '#34D399',
    isLight: false,
    spotlightDefault: 'top',
    blurDefault: 36,
    recommendedCategories: ['home_kitchen', 'health', 'books', 'electronics'],
    description: 'Deep botanical emerald glow with mint highlights.',
  },
  {
    id: 'pastel_pink',
    index: 7,
    label: 'Pastel Pink',
    bgTop: '#FFF1F5',
    bgBottom: '#FBCFE8',
    primary: '#DB2777',
    secondary: '#9333EA',
    isLight: true,
    spotlightDefault: 'center',
    blurDefault: 46,
    recommendedCategories: ['beauty', 'fashion', 'skincare', 'accessories'],
    description: 'Airy blush studio gradient with soft diffused light.',
  },
  {
    id: 'metallic_silver',
    index: 8,
    label: 'Metallic Silver',
    bgTop: '#F1F5F9',
    bgBottom: '#CBD5E1',
    primary: '#334155',
    secondary: '#0284C7',
    isLight: true,
    spotlightDefault: 'left',
    blurDefault: 28,
    recommendedCategories: ['computers', 'smartphones', 'electronics', 'appliances'],
    description: 'Brushed aluminum tones with clean reflections.',
  },
  {
    id: 'crimson_red',
    index: 9,
    label: 'Crimson Red',
    bgTop: '#1A050A',
    bgBottom: '#4A0A1A',
    primary: '#EF4444',
    secondary: '#F59E0B',
    isLight: false,
    spotlightDefault: 'center',
    blurDefault: 32,
    recommendedCategories: ['gaming', 'sports', 'fashion', 'electronics'],
    description: 'Dramatic cinema crimson spotlighting for deals.',
  },
  {
    id: 'ocean_gradient',
    index: 10,
    label: 'Ocean Gradient',
    bgTop: '#031525',
    bgBottom: '#08445E',
    primary: '#06B6D4',
    secondary: '#3B82F6',
    isLight: false,
    spotlightDefault: 'bottom',
    blurDefault: 44,
    recommendedCategories: ['travel', 'sports', 'home_kitchen', 'electronics', 'other'],
    description: 'Deep marine teal to sapphire with caustic bounce.',
  },
  {
    id: 'midnight_neon',
    index: 11,
    label: 'Midnight Neon',
    bgTop: '#030612',
    bgBottom: '#0C1830',
    primary: '#22D3EE',
    secondary: '#A855F7',
    isLight: false,
    spotlightDefault: 'top',
    blurDefault: 30,
    recommendedCategories: ['smartphones', 'gaming', 'electronics', 'computers'],
    description: 'Nocturnal stage lit by electric cyan and violet arcs.',
  },
  {
    id: 'warm_beige_studio',
    index: 12,
    label: 'Warm Beige Studio',
    bgTop: '#FAF6F0',
    bgBottom: '#E7DDD0',
    primary: '#92400E',
    secondary: '#B45309',
    isLight: true,
    spotlightDefault: 'top',
    blurDefault: 42,
    recommendedCategories: ['home_kitchen', 'fashion', 'books', 'beauty', 'furniture'],
    description: 'Architectural sand & linen cyclorama with warm shadows.',
  },
];

export const SPOTLIGHT_POSITIONS: SpotlightPosition[] = ['top', 'center', 'left', 'right', 'bottom'];

export function getBackgroundPresetById(id: string | null | undefined): BackgroundPreset {
  return BACKGROUND_PRESETS.find((p) => p.id === id) || BACKGROUND_PRESETS[2]; // electric_blue fallback
}

export function selectAutoBackgroundPreset(category: string | null | undefined): BackgroundPreset {
  const cat = (category || 'other').toLowerCase();
  return (
    BACKGROUND_PRESETS.find((p) =>
      p.recommendedCategories.some((c) => cat.includes(c) || c.includes(cat))
    ) || BACKGROUND_PRESETS[2]
  );
}

export function computeHexLuminance(hex: string): number {
  const clean = hex.replace('#', '');
  if (clean.length !== 6) return 0.1;
  const rgb = [0, 2, 4].map((i) => {
    const s = parseInt(clean.slice(i, i + 2), 16) / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
}

export function getBackgroundContrastPalette(preset: BackgroundPreset, primaryOverride?: string, secondaryOverride?: string) {
  const avgLum = (computeHexLuminance(preset.bgTop) + computeHexLuminance(preset.bgBottom)) / 2;
  const isLight = avgLum >= 0.44;
  return {
    isLight,
    accent: primaryOverride || preset.primary,
    secondary: secondaryOverride || preset.secondary,
    textPrimary: isLight ? '#0F172A' : '#F8FAFC',
    textMuted: isLight ? '#475569' : '#CBD5E1',
    surfaceTint: isLight ? 'rgba(255,255,255,0.82)' : 'rgba(8,15,32,0.72)',
  };
}

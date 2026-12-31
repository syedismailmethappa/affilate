export type MotionMode = 'auto' | 'manual' | 'random';

export interface MotionStylePreset {
  id: string;
  index: number;
  label: string;
  description: string;
  recommendedCategories: string[];
  composition: string;
}

export interface MotionConfig {
  mode: MotionMode;
  style?: string | null;
  speed: number; // 0.5..2.0
  intensity: number; // 0..1
}

export const MOTION_STYLES: MotionStylePreset[] = [
  {
    id: 'floating_reveal',
    index: 1,
    label: 'Floating Reveal',
    description: 'Airy vertical levitation rise with breathing shadow separation.',
    recommendedCategories: ['smartphones', 'electronics', 'audio', 'gadgets', 'accessories'],
    composition: 'floating_hero',
  },
  {
    id: 'cinematic_zoom',
    index: 2,
    label: 'Cinematic Zoom',
    description: 'Smooth editorial push-ins and pull-backs synced to music.',
    recommendedCategories: ['smartphones', 'computers', 'electronics', 'cameras', 'other'],
    composition: 'editorial_hero',
  },
  {
    id: 'luxury_pedestal',
    index: 3,
    label: 'Luxury Pedestal',
    description: 'Illuminated plinth presentation with slow heroic pedestal rise.',
    recommendedCategories: ['jewelry', 'watches', 'beauty', 'fashion', 'accessories'],
    composition: 'pedestal_stage',
  },
  {
    id: 'spotlight_reveal',
    index: 4,
    label: 'Spotlight Reveal',
    description: 'Focused key-light sweep emerging from deep stage contrast.',
    recommendedCategories: ['gaming', 'audio', 'electronics', 'fashion', 'watches'],
    composition: 'spotlight_stage',
  },
  {
    id: 'macro_detail_zoom',
    index: 5,
    label: 'Macro Detail Zoom',
    description: 'Intimate detail zoom across verified photography without cropping.',
    recommendedCategories: ['cameras', 'smartphones', 'watches', 'jewelry', 'beauty'],
    composition: 'macro_focus',
  },
  {
    id: 'smooth_slide_reveal',
    index: 6,
    label: 'Smooth Slide Reveal',
    description: 'Beat-snapped lateral and vertical glides for energetic launches.',
    recommendedCategories: ['sports', 'fitness', 'gadgets', 'electronics', 'shoes'],
    composition: 'kinetic_slide',
  },
  {
    id: 'dynamic_parallax',
    index: 7,
    label: 'Dynamic Parallax',
    description: 'Counter-moving background, shadow, and hero planes for 3D depth.',
    recommendedCategories: ['computers', 'gaming', 'smartphones', 'travel', 'electronics'],
    composition: 'parallax_depth',
  },
  {
    id: 'diagonal_product_entry',
    index: 8,
    label: 'Diagonal Product Entry',
    description: 'Sweeping corner-to-center kinetic path with staggered cards.',
    recommendedCategories: ['sports', 'gaming', 'fashion', 'shoes', 'gadgets'],
    composition: 'diagonal_stage',
  },
  {
    id: 'animated_reflection',
    index: 9,
    label: 'Animated Reflection',
    description: 'Glossy mirror floor reflection from the real product photo.',
    recommendedCategories: ['beauty', 'smartphones', 'accessories', 'watches', 'home_kitchen'],
    composition: 'reflection_floor',
  },
  {
    id: 'split_screen_features',
    index: 10,
    label: 'Split-Screen Features',
    description: 'Balanced split showcase with animated verified feature cards.',
    recommendedCategories: ['computers', 'appliances', 'home_kitchen', 'electronics', 'books'],
    composition: 'split_features',
  },
  {
    id: 'dramatic_shadow_reveal',
    index: 11,
    label: 'Dramatic Shadow Reveal',
    description: 'Directional cast shadow drifting independently behind the product.',
    recommendedCategories: ['fashion', 'watches', 'furniture', 'home_kitchen', 'fitness'],
    composition: 'shadow_theatre',
  },
  {
    id: 'minimal_studio_motion',
    index: 12,
    label: 'Minimal Studio Motion',
    description: 'Calm gallery breathing motion with silky dissolve transitions.',
    recommendedCategories: ['books', 'health', 'home_kitchen', 'furniture', 'skincare'],
    composition: 'minimal_gallery',
  },
];

const LEGACY_ALIASES: Record<string, string> = {
  parallax_drift: 'dynamic_parallax',
  dynamic_slide: 'smooth_slide_reveal',
  minimal_luxury: 'minimal_studio_motion',
};

export function getMotionStyleById(id: string | null | undefined): MotionStylePreset {
  const key = (id || 'cinematic_zoom').toLowerCase();
  const canonical = LEGACY_ALIASES[key] || key;
  return MOTION_STYLES.find((m) => m.id === canonical) || MOTION_STYLES[1];
}

export function selectAutoMotionStyle(category: string | null | undefined): MotionStylePreset {
  const cat = (category || 'other').toLowerCase();
  return (
    MOTION_STYLES.find((m) =>
      m.recommendedCategories.some((c) => cat.includes(c) || c.includes(cat))
    ) || MOTION_STYLES[1]
  );
}

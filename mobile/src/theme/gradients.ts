import { colors } from './tokens';

export const gradients = {
  brandHero: [colors.primary, colors['primary-container'], colors.primary],
  brandCard: [colors.primary, colors['primary-container']],
  warmCard: [colors['tertiary-fixed'], 'rgba(255, 183, 125, 0.9)'],
  warmHero: [colors.tertiary, colors['tertiary-fixed-dim'], colors.tertiary],
} as const;

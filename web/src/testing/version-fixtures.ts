import type { NewerVersion, StrategyVersions } from '../app/api/models';

/** The newer version a follow shows (REQ-LEAD-LIB-7), one change by default. */
export function newerVersion(overrides: Partial<NewerVersion> = {}): NewerVersion {
  return {
    strategy_id: 'mom_2',
    strategy_name: 'Momentum two',
    strategy_status: 'shadow',
    linked_at: '2026-12-01T00:00:00Z',
    changes: [
      {
        kind: 'changed',
        text: {
          en: '“lookback” went from 90 to 120.',
          el: 'Το «lookback» από 90 έγινε 120.',
        },
      },
    ],
    n_changes: 1,
    move: 'switch',
    ...overrides,
  };
}

/** The versions around a strategy: none unless a test links them. */
export function versions(overrides: Partial<StrategyVersions> = {}): StrategyVersions {
  return {
    strategy_id: 'mom',
    older: null,
    newer: null,
    can_link: false,
    candidates: [],
    suggested: null,
    ...overrides,
  };
}

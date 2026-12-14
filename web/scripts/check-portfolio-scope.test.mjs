// Spec for the portfolio picker check (REQ-UX-SHELL-14). Run by `npm run lint`.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { scopedMethods, unscopedResources } from './check-portfolio-scope.mjs';

const SERVICE = `
export class PnlService {
  private readonly ctx = inject(PortfolioContextService);
  /** Reads (the picked one). */
  series(query?: { limit: number }) {
    return unwrap(getPnl({ query: { ...this.ctx.query(), ...query } }));
  }

  totals() {
    return unwrap(getTotals());
  }
}`;
const scoped = scopedMethods(SERVICE);

const page = (params, call) => `
export class Page {
  private readonly api = inject(PnlService);
  private readonly who = computed(() => ({ portfolio: this.ctx.selectedId() }));
  protected readonly rows = resource({
    params: () => (${params}),
    loader: () => this.api.${call}(),
  });
}`;

test('finds the service methods that read the picked portfolio', () => {
  assert.deepEqual([...scoped.PnlService], ['series']);
});

test('flags a read that does not follow the picker', () => {
  const [hit] = unscopedResources(page('{ day: this.day() }', 'series'), scoped);
  assert.equal(hit.name, 'rows');
  assert.equal(hit.call, 'PnlService.series');
  assert.equal(hit.line, 5);
});

test('accepts the picked id in the params, directly or through a computed', () => {
  for (const params of ['{ p: this.ctx.selectedId() }', 'this.who()', 'this.ctx.query()']) {
    assert.deepEqual(unscopedResources(page(params, 'series'), scoped), [], params);
  }
});

test('leaves reads that are not about one portfolio alone', () => {
  assert.deepEqual(unscopedResources(page('{}', 'totals'), scoped), []);
});

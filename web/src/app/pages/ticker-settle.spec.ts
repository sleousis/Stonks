import { signal } from '@angular/core';

import type { TickerInput } from '../shared/ui/ticker-input/ticker-input';
import { settleTickerFields } from './ticker-settle';

/** A stand-in field: only the count of codes it is still checking. */
function field(checking: number) {
  const count = signal(checking);
  return { field: { pendingChecks: count } as unknown as TickerInput, count };
}

describe('settleTickerFields', () => {
  it('returns at once when no field is checking typed codes', async () => {
    const wait = vi.fn(async () => undefined);
    await settleTickerFields([field(0).field, undefined], wait);
    expect(wait).not.toHaveBeenCalled();
  });

  it('waits until the typed code is checked, so the submit sees it (blur and submit race)', async () => {
    const a = field(1);
    let rounds = 0;
    const wait = vi.fn(async () => {
      rounds += 1;
      // The server answers after the third wait.
      if (rounds === 3) a.count.set(0);
    });
    await settleTickerFields([a.field], wait);
    expect(rounds).toBe(3);
  });

  it('gives up after its limit rather than hold the form for ever', async () => {
    const wait = vi.fn(async () => undefined);
    await settleTickerFields([field(1).field], wait);
    expect(wait.mock.calls.length).toBe(200);
  });
});

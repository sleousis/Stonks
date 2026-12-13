import { convertToParamMap } from '@angular/router';

import { activeCount, filterQuery, filtersFromParams, filtersToParams } from './journal-filters';

describe('journal filters (REQ-BOOKS-JRN-21)', () => {
  it('reads every filter from the URL and drops bad values', () => {
    const f = filtersFromParams(
      convertToParamMap({
        status: 'closed',
        side: 'short',
        outcome: 'loss',
        ticker: 'AAPL.US',
        since: '2026-03-01',
        until: 'yesterday',
        sleeve: 'momentum',
        origin: 'robot',
        tag: 'earnings',
        mistake: 'late entry',
        playbook_id: 'pbk_1',
        plan: 'broke',
        colour: 'red',
      }),
    );
    expect(f).toEqual({
      status: 'closed',
      side: 'short',
      outcome: 'loss',
      ticker: 'AAPL.US',
      since: '2026-03-01',
      sleeve: 'momentum',
      tag: 'earnings',
      mistake: 'late entry',
      playbook_id: 'pbk_1',
      plan: 'broke',
    });
    expect(activeCount(f)).toBe(10);
  });

  it('writes the URL so a reload shows the same list, clearing what is unset', () => {
    const params = filtersToParams({ side: 'long', status: 'all' });
    expect(params['side']).toBe('long');
    expect(params['status']).toBeNull();
    expect(params['outcome']).toBeNull();
    expect(filtersFromParams(convertToParamMap({ side: 'long' }))).toEqual({ side: 'long' });
  });

  it('asks the API with the status only where it applies', () => {
    const f = { status: 'open' as const, outcome: 'win' as const };
    expect(filterQuery(f)).toEqual({ outcome: 'win' });
    expect(filterQuery(f, { status: true })).toEqual({ outcome: 'win', status: 'open' });
    expect(filterQuery({}, { status: true })).toEqual({ status: 'all' });
  });
});

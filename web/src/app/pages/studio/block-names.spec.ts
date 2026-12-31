import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { CATALOGUE } from '../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import type { BlockCatalogue } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { BlockNames } from './block-names';

describe('BlockNames (REQ-FLOW-API-2)', () => {
  function open() {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    const names = TestBed.inject(BlockNames);
    names.measure();
    TestBed.tick();
    return { names, http: TestBed.inject(HttpTestingController) };
  }

  it('takes every name from the server, a brand new measure included', async () => {
    const catalogue: BlockCatalogue = structuredClone(CATALOGUE);
    const rsi = catalogue.blocks.find((b) => b.kind === 'measure.rsi')!;
    catalogue.blocks.push({
      ...structuredClone(rsi),
      kind: 'measure.moon',
      name: { en: 'Moon phase', el: 'Φάση σελήνης' },
    });
    const { names, http } = open();
    (await nextRequest(http, '/api/studio/blocks')).flush(catalogue);
    await tick();
    expect(names.measure()('rsi')).toBe(rsi.name.en);
    expect(names.measure()('moon')).toBe('Moon phase');
  });

  it('reads a plain name while the list is loading or cannot be read', async () => {
    const { names, http } = open();
    expect(names.measure()('fcf_yield')).toBe('Fcf yield');
    (await nextRequest(http, '/api/studio/blocks')).flush('no', { status: 500, statusText: 'x' });
    await tick();
    expect(names.measure()('fcf_yield')).toBe('Fcf yield');
  });
});

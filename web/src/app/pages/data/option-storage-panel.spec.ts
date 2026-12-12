import { TestBed } from '@angular/core/testing';

import type { OptionUnderlyingView } from '../../api/models';
import { OptionsService } from '../../api/options.service';
import { OptionStoragePanel, megabytes } from './option-storage-panel';

const UP: OptionUnderlyingView = {
  underlying: 'UP.US',
  first_day: '2026-01-02',
  last_day: '2026-03-31',
  days: 61,
  contracts: 900,
  sources: ['eodhd'],
  synthetic: false,
  rows: 54_000,
  bytes: 7_400_000,
};

async function render(items: OptionUnderlyingView[]): Promise<HTMLElement> {
  TestBed.configureTestingModule({
    imports: [OptionStoragePanel],
    providers: [
      { provide: OptionsService, useValue: { underlyings: () => Promise.resolve(items) } },
    ],
  });
  const fixture = TestBed.createComponent(OptionStoragePanel);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  return fixture.nativeElement;
}

describe('OptionStoragePanel', () => {
  it('formats megabytes', () => {
    expect(megabytes(7_400_000)).toBe('7.4 MB');
  });

  it('lists rows and size per underlying', async () => {
    const el = await render([UP]);
    const row = el.querySelector('tbody tr')!.textContent!;
    expect(row).toContain('UP.US');
    expect(row).toContain('54,000');
    expect(row).toContain('7.4 MB');
  });

  it('stays hidden with no stored chains', async () => {
    const el = await render([]);
    expect(el.querySelector('section')).toBeNull();
  });
});

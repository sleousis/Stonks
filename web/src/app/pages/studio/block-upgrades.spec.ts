import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import type { BlockUpgrade } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { BlockUpgrades } from './block-upgrades';
import { FlowEditor } from './flow/flow-editor';

const UPGRADE: BlockUpgrade = {
  block: 'gap',
  name: { en: 'Overnight jump', el: '' },
  version: 1,
  newest: 2,
  changed: { en: 'Leaves out days without trading.', el: '' },
  n_names: 20,
  n_days: 252,
  signals_before: 9,
  signals_after: 8,
  n_differ: 1,
  examples: [{ ticker: 'UP.US', day: '2026-01-02', added: false }],
  message: { en: 'The buy signals go from 9 to 8.', el: '' },
};

it('shows the difference in signals before a block moves (REQ-FLOW-VER-4)', async () => {
  const apply = vi.fn().mockResolvedValue(true);
  TestBed.configureTestingModule({
    imports: [BlockUpgrades],
    providers: [
      ...provideApi(),
      provideHttpClientTesting(),
      { provide: FlowEditor, useValue: { apply, settled: () => Promise.resolve() } },
    ],
  });
  const controller = TestBed.inject(HttpTestingController);
  const fixture = TestBed.createComponent(BlockUpgrades);
  fixture.componentRef.setInput('draftId', 'draft_abc123');
  fixture.detectChanges();
  const el: HTMLElement = fixture.nativeElement;
  expect(el.textContent).not.toContain('Use version');

  el.querySelector('button')!.click();
  (await nextRequest(controller, '/api/studio/drafts/draft_abc123/upgrades')).flush([UPGRADE]);
  await tick(2);
  fixture.detectChanges();
  expect(el.textContent).toContain('Overnight jump, version 1 to 2');
  expect(el.textContent).toContain('The buy signals go from 9 to 8.');
  expect(el.textContent).toContain('no buy signal any more');

  el.querySelector('button')!.click();
  await tick(2);
  expect(apply).toHaveBeenCalledWith(
    [{ op: 'upgrade_block', id: 'gap' }],
    expect.objectContaining({ label: 'newer maths of Overnight jump' }),
  );
});

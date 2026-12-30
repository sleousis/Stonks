import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { CATALOGUE, dipFlow } from '../../../testing/block-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import type { StrategyFlow } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { StrategyRules } from './strategy-rules';

const URL = '/api/studio/strategies/dip_v1/flow';

function rules(): StrategyFlow {
  const { document, check, clock, notes } = dipFlow();
  return { strategy_id: 'dip_v1', document, check, clock, notes };
}

describe('StrategyRules (REQ-FLOW-MIG-3)', () => {
  let fixture: ComponentFixture<StrategyRules>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(2);
      fixture.detectChanges();
    }
  }

  async function open(wide: boolean): Promise<void> {
    (globalThis as { matchMedia?: unknown }).matchMedia = () => ({
      matches: wide,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    });
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(StrategyRules);
    fixture.componentRef.setInput('strategyId', 'dip_v1');
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  async function answer(): Promise<void> {
    (await nextRequest(controller, URL)).flush(rules());
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await settle();
  }

  afterEach(() => {
    delete (globalThis as { matchMedia?: unknown }).matchMedia;
    // Reading is all it ever asks for: no edit, no values.
    controller.verify();
  });

  function choose(words: string): void {
    [...el.querySelectorAll<HTMLButtonElement>('app-segmented button')]
      .find((b) => b.textContent!.trim() === words)!
      .click();
  }

  it('draws the map with no way to change it, and reads a block out in full', async () => {
    await open(true);
    await answer();
    for (let i = 0; i < 100 && !el.querySelector('app-flow-map .block'); i++) await settle();
    expect(el.querySelectorAll('app-flow-map .block')).toHaveLength(9);
    // Find a block is there to read with. Nothing that changes the strategy is.
    const changes = '.add-btn, .dot, input:not([type=search]), select, textarea';
    expect(el.querySelector(changes)).toBeNull();
    el.querySelector<HTMLButtonElement>('app-flow-map [data-block="buy"]')!.click();
    await settle();
    expect(el.querySelector('.block h3')!.textContent).toContain('Buy when');
    expect(el.querySelector('div.block')!.textContent).toContain(
      '“How hard it fell or rose” is under 30',
    );
  });

  it('opens on the steps on a phone, with the words one tap away', async () => {
    await open(false);
    await answer();
    expect(el.querySelectorAll('app-flow-steps [data-block]')).toHaveLength(9);
    expect(el.querySelector('.add-btn')).toBeNull();
    choose('In words');
    await settle();
    expect(el.querySelector('app-flow-words')!.textContent).toContain('Buy when.');
  });

  it('says when the rules cannot be read, with Retry', async () => {
    await open(false);
    (await nextRequest(controller, URL)).flush(
      { title: 'No', status: 500 },
      { status: 500, statusText: 'Server Error' },
    );
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await settle();
    expect(el.querySelector('app-error-state')!.textContent).toContain('Could not load its rules');
  });
});

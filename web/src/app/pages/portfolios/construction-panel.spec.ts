import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import type { ConstructionView } from '../../api/models';
import { nextRequest, tick } from '../../../testing/http';
import { ConstructionPanel } from './construction-panel';

function view(overrides: Partial<ConstructionView> = {}): ConstructionView {
  return {
    portfolio_id: 'pf_1',
    recorded: true,
    tick_id: 'tick_2',
    as_of: '2026-12-04',
    method: 'inverse_vol',
    knobs: [
      { name: 'buffer_fraction', value: 0.2, previous: 0.1, changed: true },
      { name: 'lookback', value: 60, previous: 60, changed: false },
    ],
    previous_tick_id: 'tick_1',
    previous_as_of: '2026-12-03',
    method_changed: false,
    ...overrides,
  };
}

describe('ConstructionPanel (REQ-PORT-CON-16)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function render(body: ConstructionView): Promise<HTMLElement> {
    const fixture = TestBed.createComponent(ConstructionPanel);
    fixture.detectChanges();
    (await nextRequest(controller, '/api/portfolio/construction')).flush(body);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('names the constructor, every knob and the old value of each knob that changed', async () => {
    const el = await render(view());
    expect(el.textContent).toContain('inverse_vol');
    expect(el.textContent).toContain('Settings changed since the run of');
    const rows = Array.from(el.querySelectorAll('.knobs li'));
    expect(rows.map((r) => r.querySelector('.name')?.textContent?.trim())).toEqual([
      'buffer_fraction',
      'lookback',
    ]);
    expect(rows[0].classList).toContain('changed');
    expect(rows[0].querySelector('.was')?.textContent).toContain('0.1');
    expect(rows[1].querySelector('.was')).toBeNull();
  });

  it('says when the constructor itself changed', async () => {
    const el = await render(view({ method_changed: true }));
    expect(el.textContent).toContain('The constructor changed since the run before.');
  });

  it('waits for the first run before showing anything', async () => {
    const el = await render({
      portfolio_id: 'pf_1',
      recorded: false,
      knobs: [],
    } as ConstructionView);
    expect(el.textContent).toContain('show here after the next trading run');
    expect(el.querySelector('.knobs')).toBeNull();
  });
});

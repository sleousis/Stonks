import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { nextRequest, tick } from '../../../testing/http';
import { book } from '../../../testing/portfolio-fixtures';
import { provideApi } from '../../api/provide-api';
import { TradingScopeSheet, marketCodes } from './trading-scope-sheet';

const MAIN = book({ id: 'pf_1', name: 'Main' });
const URL = '/api/portfolios/pf_1/trading-scope';

describe('TradingScopeSheet (REQ-EXEC-MAN-16)', () => {
  let controller: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  async function opened(scope: { asset_classes: string[] | null; markets: string[] | null }) {
    const fixture = TestBed.createComponent(TradingScopeSheet);
    fixture.detectChanges();
    void fixture.componentInstance.open(MAIN);
    (await nextRequest(controller, URL)).flush({ portfolio_id: 'pf_1', ...scope });
    await tick();
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const type = (id: string, value: string) => {
      const input = el.querySelector<HTMLInputElement>(id)!;
      input.value = value;
      input.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    };
    const submit = () => {
      el.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }));
      fixture.detectChanges();
    };
    const boxes = [...el.querySelectorAll<HTMLInputElement>('input[type=checkbox]')];
    return { fixture, el, type, submit, boxes };
  }

  it('reads market codes as people type them', () => {
    expect(marketCodes(' us, .lse; US ')).toEqual(['US', 'LSE']);
    expect(marketCodes('')).toEqual([]);
  });

  it('shows no limit as every box ticked and saves the choice with a reason', async () => {
    const { el, type, submit, boxes, fixture } = await opened({
      asset_classes: null,
      markets: null,
    });
    expect(boxes).toHaveLength(4);
    expect(boxes.every((b) => b.checked)).toBe(true);
    for (const box of boxes.slice(1)) box.click();
    type('#scope-markets', 'us, lse');
    submit();
    expect(el.textContent).toContain('Say why, in a few words.');
    type('#scope-reason', 'shares only');
    submit();
    const req = await nextRequest(controller, URL, 'PUT');
    expect(req.request.body).toEqual({
      asset_classes: ['equity'],
      markets: ['US', 'LSE'],
      reason: 'shares only',
    });
    req.flush({ portfolio_id: 'pf_1', asset_classes: ['equity'], markets: ['US', 'LSE'] });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('form')).toBeNull();
  });

  it('refuses no class at all and a market that is no code, and sends nothing', async () => {
    const { el, type, submit, boxes, fixture } = await opened({
      asset_classes: ['equity'],
      markets: ['US'],
    });
    expect(boxes.filter((b) => b.checked)).toHaveLength(1);
    boxes[0].click();
    type('#scope-markets', 'New-York');
    type('#scope-reason', 'shares only');
    submit();
    fixture.detectChanges();
    expect(el.textContent).toContain('Choose at least one.');
    expect(el.textContent).toContain('NEW-YORK is not a market code');
  });

  it('every box ticked and no market is no limit', async () => {
    const { type, submit, boxes } = await opened({ asset_classes: ['equity'], markets: ['US'] });
    for (const box of boxes.slice(1)) box.click();
    type('#scope-markets', '');
    type('#scope-reason', 'everything');
    submit();
    const req = await nextRequest(controller, URL, 'PUT');
    expect(req.request.body).toEqual({ asset_classes: null, markets: null, reason: 'everything' });
    req.flush({ portfolio_id: 'pf_1', asset_classes: null, markets: null });
    await tick();
  });
});

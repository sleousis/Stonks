import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import type { OwnerStepView, RealMoneyPathView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { pathView } from '../../../testing/path-fixtures';
import { BrokerNotes, guideUrl, stepWords } from './broker-notes';

const STEP: OwnerStepView = {
  key: 'phone_approval',
  title: 'Login approval',
  detail: 'Approve it.',
  guide: 'deploy/ibkr/README.md#login',
  done: false,
  at: null,
};

describe('BrokerNotes', () => {
  it('names a broker step in console words, and an unknown one by the server words', () => {
    expect(stepWords({ key: 'phone_approval', title: 'x', detail: 'y' }).title).toBe(
      'Login approval on your phone',
    );
    expect(stepWords({ key: 'new_step', title: 'A new step', detail: 'Do it.' })).toEqual({
      title: 'A new step',
      detail: 'Do it.',
    });
    expect(guideUrl('deploy/ibkr/README.md#market-data')).toBe(
      'https://github.com/sleousis/Stonks/blob/main/deploy/ibkr/README.md#market-data',
    );
  });

  async function render() {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(BrokerNotes);
    fixture.componentRef.setInput('portfolioId', 'pf_b');
    fixture.componentRef.setInput('notes', [STEP]);
    const saved: RealMoneyPathView[] = [];
    fixture.componentInstance.saved.subscribe((v) => saved.push(v));
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const box = el.querySelector<HTMLInputElement>('[data-testid="step-phone_approval"] input')!;
    return { http, fixture, saved, el, box };
  }
  const URL = '/api/portfolios/pf_b/live/path/steps/phone_approval';

  it('are the own notes of the person, with no count that reads as steps (U-15)', async () => {
    const { el } = await render();
    expect(el.querySelector('summary')!.textContent).toContain('opens no gate');
    expect(el.textContent).not.toMatch(/0\s*(\/|of)\s*1/);
  });

  it('stores a mark and hands the path on', async () => {
    const { http, fixture, saved, el, box } = await render();
    expect(box.checked).toBe(false);
    box.click();
    const req = await nextRequest(http, URL, 'PUT');
    expect(req.request.body).toEqual({ done: true });
    const done = { ...STEP, done: true, at: '2026-12-19T10:00:00Z' };
    req.flush(pathView({ owner_steps: [done] }));
    await tick();
    expect(saved).toHaveLength(1);
    fixture.componentRef.setInput('notes', saved[0].owner_steps);
    fixture.detectChanges();
    const li = el.querySelector('[data-testid="step-phone_approval"]')!;
    expect(li.getAttribute('data-done')).toBe('true');
    expect(li.textContent).toContain('Marked done');
    http.verify();
  });

  it('says so when a mark was not saved', async () => {
    const { http, fixture, el, box } = await render();
    box.click();
    (await nextRequest(http, URL, 'PUT')).flush({}, { status: 503, statusText: 'Busy' });
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('[role="alert"]')!.textContent).toContain('not saved');
  });
});

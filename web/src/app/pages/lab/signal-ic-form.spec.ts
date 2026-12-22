import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { CATALOG, MOMENTUM } from '../../../testing/lab-fixtures';
import { setTickers, submitButton } from '../../../testing/ticker-field';
import type { SignalIcRequest } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { SignalIcFormView } from './signal-ic-form';

const allowed = signal(true);

describe('SignalIcFormView', () => {
  let fixture: ComponentFixture<SignalIcFormView>;
  let el: HTMLElement;
  let emitted: SignalIcRequest[];

  beforeEach(() => {
    emitted = [];
    TestBed.configureTestingModule({
      imports: [SignalIcFormView],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed());
    vi.spyOn(session, 'howToGet').mockImplementation(() =>
      allowed() ? null : 'This needs the Trader role. Ask an admin to give it to you.',
    );
    fixture = TestBed.createComponent(SignalIcFormView);
    fixture.componentRef.setInput('classes', CATALOG);
    fixture.componentInstance.submitted.subscribe((r) => emitted.push(r));
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => allowed.set(true));

  function type(selector: string, value: string): void {
    const node = el.querySelector<HTMLInputElement>(selector)!;
    node.value = value;
    node.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function fillBasics(): void {
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'ic-tickers', [
      'A.US',
      'B.US',
      'C.US',
      'D.US',
      'E.US',
      'F.US',
      'G.US',
      'H.US',
      'I.US',
      'J.US',
    ]);
  }

  function submit(): void {
    submitButton(el).click();
    fixture.detectChanges();
  }

  it('asks for a strategy and tickers first', () => {
    submit();
    expect(emitted).toEqual([]);
    expect(el.textContent).toContain('Pick a strategy.');
    expect(el.textContent).toContain('Enter at least one ticker.');
  });

  it('sends the strategy, tickers and window, with the default look-aheads when blank', () => {
    fillBasics();
    submit();
    expect(emitted).toHaveLength(1);
    expect(emitted[0]).toMatchObject({
      strategy: { class_path: MOMENTUM.class_path },
      universe: ['A.US', 'B.US', 'C.US', 'D.US', 'E.US', 'F.US', 'G.US', 'H.US', 'I.US', 'J.US'],
      interval: '1d',
    });
    expect(emitted[0].horizons).toBeUndefined();
  });

  it('says it needs 10 tickers in the form, before running', () => {
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    setTickers(fixture, 'ic-tickers', ['AAPL.US', 'MSFT.US']);
    submit();
    expect(emitted).toEqual([]);
    expect(el.querySelector('#ic-tickers-error')?.textContent).toContain(
      'Needs at least 10 tickers.',
    );
  });

  it('sends typed look-aheads sorted, and explains a wrong one', () => {
    fillBasics();
    type('#ic-horizons', '21, 1 x');
    submit();
    expect(emitted).toEqual([]);
    expect(el.querySelector('#ic-horizons-hint')?.textContent).toContain('Whole numbers of bars');
    type('#ic-horizons', '21, 1 5');
    submit();
    expect(emitted[0].horizons).toEqual([1, 5, 21]);
  });

  it('keeps Measure off without lab access', () => {
    allowed.set(false);
    fixture.detectChanges();
    fillBasics();
    expect(() => submitButton(el)).toThrow('No submit button');
    expect(el.textContent).toContain('This needs the Trader role.');
    // Enter in a field can still send the form: nothing goes out.
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    expect(emitted).toEqual([]);
  });
});

import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { CATALOG, MOMENTUM } from '../../../testing/lab-fixtures';
import { setTickers, setUnresolved, submitButton } from '../../../testing/ticker-field';
import type { SweepRequest, UniverseView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { dayBefore, fallbackLockboxStart } from './lockbox';
import { SweepFormView } from './sweep-form';

const allowed = signal(true);

describe('SweepFormView', () => {
  let fixture: ComponentFixture<SweepFormView>;
  let el: HTMLElement;
  let emitted: SweepRequest[];

  beforeEach(() => {
    emitted = [];
    TestBed.configureTestingModule({ imports: [SweepFormView], providers: [provideRouter([])] });
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockImplementation(() => allowed());
    vi.spyOn(session, 'howToGet').mockImplementation(() =>
      allowed() ? null : 'This needs the Trader role. Ask an admin to give it to you.',
    );
    fixture = TestBed.createComponent(SweepFormView);
    fixture.componentRef.setInput('classes', CATALOG);
    fixture.componentInstance.submitted.subscribe((r) => emitted.push(r));
    el = fixture.nativeElement;
    fixture.detectChanges();
  });

  afterEach(() => allowed.set(true));

  function type(selector: string, value: string, event = 'input'): void {
    const node = el.querySelector<HTMLInputElement>(selector)!;
    node.value = value;
    node.dispatchEvent(new Event(event));
    fixture.detectChanges();
  }

  function submit(): void {
    submitButton(el).click();
    fixture.detectChanges();
  }

  /** REQ-LAB-RUN-12: every sweep says what it looks for and how it could fail. */
  function why(): void {
    type('#sw-hypothesis', 'Trends persist for weeks here');
    type('#sw-premortem', 'Chop');
  }

  it('says what to fix and sends nothing when the basket is empty', () => {
    submit();
    expect(emitted).toEqual([]);
    expect(el.textContent).toContain('Enter at least one ticker.');
  });

  it('sends every strategy on the typed tickers with the quick suite by default', () => {
    setTickers(fixture, 'sw-tickers', ['SPY.US', 'QQQ.US']);
    submit();
    expect(emitted).toEqual([]);
    expect(el.textContent).toContain('Say how the strategies could fail.');
    why();
    submit();
    expect(emitted).toHaveLength(1);
    expect(emitted[0]).toMatchObject({
      universe: ['SPY.US', 'QQQ.US'],
      preset: 'quick',
      hypothesis: 'Trends persist for weeks here',
      premortem: 'Chop',
    });
    expect(emitted[0].strategies).toBeUndefined();
    expect(el.textContent).toContain(`all ${CATALOG.length}`);
  });

  it('holds a window that reaches into the lockbox and ends it before with one click (REQ-LAB-DATA-12)', () => {
    const lockboxStart = fallbackLockboxStart()!;
    expect((el.querySelector('#sw-end') as HTMLInputElement).value < lockboxStart).toBe(true);
    expect(el.querySelector('#sw-lockbox')).toBeNull();
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    type('#sw-end', lockboxStart);
    expect(el.querySelector('#sw-lockbox')!.textContent).toContain('reaches into the lockbox');
    // Others never see the admin's reason field.
    expect(el.querySelector('#sw-lockbox-reason')).toBeNull();
    submit();
    expect(emitted).toEqual([]);
    el.querySelector<HTMLButtonElement>('#sw-lockbox-fix')!.click();
    fixture.detectChanges();
    expect(el.querySelector('#sw-lockbox')).toBeNull();
    submit();
    expect(emitted[0].end).toBe(dayBefore(lockboxStart));
    expect(emitted[0].open_lockbox_reason).toBeUndefined();
  });

  it("sends an admin's reason to open the lockbox", () => {
    vi.spyOn(TestBed.inject(SessionService), 'isAdmin').mockReturnValue(true);
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    type('#sw-end', fallbackLockboxStart()!);
    type('#sw-lockbox-reason', 'Final check of the winners');
    submit();
    expect(emitted[0]).toMatchObject({
      end: fallbackLockboxStart(),
      open_lockbox_reason: 'Final check of the winners',
    });
  });

  it('holds the sweep while a typed ticker matches no instrument', () => {
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    setUnresolved(fixture, 'sw-tickers', ['ZZZQ', 'XXXQ']);
    submit();
    expect(emitted).toEqual([]);
    expect(el.textContent).toContain('2 tickers match no instrument. Fix or remove them.');
  });

  it('offers the named suites in trader words and sends the picked strategies', () => {
    const suite = el.querySelector<HTMLSelectElement>('#sw-suite')!;
    expect([...suite.options].map((o) => o.textContent!.trim())).toEqual([
      'Quick',
      'Standard',
      'Full',
    ]);
    type('#sw-suite', 'promotion', 'change');
    const labels = [...el.querySelectorAll<HTMLLabelElement>('details label.check')];
    // Plain titles, never the code id (R04).
    expect(labels.map((l) => l.textContent!.trim())).toContain(MOMENTUM.title);
    expect(labels.map((l) => l.textContent!.trim())).not.toContain(MOMENTUM.name);
    const box = labels
      .find((l) => l.textContent!.trim() === MOMENTUM.title)!
      .querySelector('input')!;
    box.click();
    fixture.detectChanges();
    expect(el.textContent).toContain('1 picked');
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    why();
    submit();
    expect(emitted[0]).toMatchObject({ preset: 'promotion', strategies: [MOMENTUM.class_path] });
  });

  it('runs on a saved universe', () => {
    const universe: UniverseView = { id: 'sp500', kind: 'index', name: 'S&P 500', spec: {} };
    fixture.componentRef.setInput('universes', [universe]);
    fixture.detectChanges();
    const radio = [...el.querySelectorAll<HTMLLabelElement>('label')]
      .find((l) => l.textContent!.includes('A saved universe'))!
      .querySelector('input')!;
    radio.click();
    fixture.detectChanges();
    submit();
    expect(emitted).toEqual([]);
    expect(el.textContent).toContain('Pick a universe.');
    type('#sw-universe', 'sp500', 'change');
    why();
    submit();
    expect(emitted[0]).toMatchObject({ universe_id: 'sp500' });
    expect(emitted[0].universe).toBeUndefined();
  });

  it('keeps Start off with a reason without lab access', () => {
    allowed.set(false);
    fixture.detectChanges();
    setTickers(fixture, 'sw-tickers', ['SPY.US']);
    expect(() => submitButton(el)).toThrow('No submit button');
    expect(el.textContent).toContain('This needs the Trader role. Ask an admin to give it to you.');
    // Enter in a field can still send the form: nothing goes out.
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    expect(emitted).toEqual([]);
  });
});

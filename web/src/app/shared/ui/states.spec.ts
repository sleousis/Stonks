import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { provideRouter } from '@angular/router';

import { ApiError, toApiError } from '../../core/http/api-error';
import { LoadRetryService } from '../../core/http/load-watch';
import { StaleReasonService } from '../../core/status/stale-reason.service';
import { AsOf, EmptyState, ErrorState, LoadingState, PartialNote } from './states';

@Component({
  imports: [LoadingState, EmptyState, ErrorState],
  template: `
    <app-loading-state label="Loading orders" [rows]="rows()" />
    <app-empty-state title="No orders yet" [message]="message()">
      <a href="/orders/ticks">Try a dry run</a>
    </app-empty-state>
    <app-error-state
      title="Could not load orders"
      [error]="error"
      (retry)="retries = retries + 1"
    />
  `,
})
class Host {
  readonly rows = signal(3);
  readonly message = signal<string | null>('Orders appear after a trading run.');
  error: unknown = new ApiError(500, 'Server error', 'The server failed.');
  retries = 0;
}

describe('shared states', () => {
  function render() {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  it('loading: a labelled status region with one bar per row', () => {
    const { fixture, el } = render();
    const loading = el.querySelector('app-loading-state [role="status"]')!;
    expect(loading.getAttribute('aria-label')).toBe('Loading orders');
    expect(loading.querySelectorAll('.row')).toHaveLength(3);
    fixture.componentInstance.rows.set(6);
    fixture.detectChanges();
    expect(loading.querySelectorAll('.row')).toHaveLength(6);
  });

  describe('loading is never endless (REQ-UX-PAGE-6)', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    function loading() {
      const fixture = TestBed.createComponent(LoadingState);
      fixture.detectChanges();
      return { fixture, el: fixture.nativeElement as HTMLElement };
    }

    it('shows Still loading with Try again at 15 s, then the error state at 60 s', () => {
      const { fixture, el } = loading();
      vi.advanceTimersByTime(14_999);
      fixture.detectChanges();
      expect(el.textContent).not.toContain('Still loading');

      vi.advanceTimersByTime(1);
      fixture.detectChanges();
      expect(el.textContent).toContain('Still loading');
      expect(el.querySelector('.slow button')!.textContent).toContain('Try again');
      expect(el.querySelector('app-error-state')).toBeNull();

      vi.advanceTimersByTime(45_000);
      fixture.detectChanges();
      const error = el.querySelector('app-error-state [role="alert"]')!;
      expect(error.textContent).toContain('Could not load this');
      expect(error.textContent).toContain('Stonks did not answer in time. Try again.');
      expect(el.querySelector('.loading')).toBeNull();
    });

    it('Try again sends the waiting reads again and starts the clock over', () => {
      const { fixture, el } = loading();
      const loads = TestBed.inject(LoadRetryService);
      const restart = vi.spyOn(loads, 'restart');
      let retried = 0;
      fixture.componentInstance.retry.subscribe(() => retried++);
      vi.advanceTimersByTime(15_000);
      fixture.detectChanges();
      el.querySelector<HTMLButtonElement>('.slow button')!.click();
      fixture.detectChanges();
      expect(restart).toHaveBeenCalledTimes(1);
      expect(retried).toBe(1);
      expect(el.textContent).not.toContain('Still loading');

      vi.advanceTimersByTime(59_000);
      fixture.detectChanges();
      expect(el.querySelector('app-error-state')).toBeNull();
      vi.advanceTimersByTime(1_000);
      fixture.detectChanges();
      expect(el.querySelector('app-error-state')).not.toBeNull();
    });

    it('stops its clock when it leaves the page', () => {
      const { fixture } = loading();
      const running = vi.getTimerCount();
      fixture.destroy();
      // Its two timers (15 s and 60 s) are gone.
      expect(vi.getTimerCount()).toBe(running - 2);
    });
  });

  it('empty: title, message and projected action', () => {
    const { fixture, el } = render();
    const empty = el.querySelector('app-empty-state')!;
    expect(empty.querySelector('.title')!.textContent).toContain('No orders yet');
    expect(empty.querySelector('.message')!.textContent).toContain('after a trading run');
    expect(empty.querySelector('a')!.getAttribute('href')).toBe('/orders/ticks');
    fixture.componentInstance.message.set(null);
    fixture.detectChanges();
    expect(empty.querySelector('.message')).toBeNull();
  });

  it('error: an alert with the API message and a retry button', () => {
    const { fixture, el } = render();
    const error = el.querySelector('app-error-state [role="alert"]')!;
    expect(error.textContent).toContain('Could not load orders');
    expect(error.textContent).toContain('The server failed.');
    error.querySelector('button')!.click();
    expect(fixture.componentInstance.retries).toBe(1);
  });

  it('empty: blank board rows led by the rising line, never an icon', () => {
    const { el } = render();
    const empty = el.querySelector('app-empty-state')!;
    const board = empty.querySelector('.board')!;
    expect(board.getAttribute('aria-hidden')).toBe('true');
    expect(board.querySelector('app-brand-mark')!.getAttribute('data-mode')).toBe('line');
    expect(board.querySelectorAll('.row')).toHaveLength(2);
    expect(board.querySelectorAll('.row')[0].querySelectorAll('.cell')).toHaveLength(10);
  });

  it('empty: compact lowers the floor when it is all a panel holds', () => {
    const fixture = TestBed.createComponent(EmptyState);
    fixture.componentRef.setInput('title', 'Nothing yet');
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.classList).not.toContain('compact');
    fixture.componentRef.setInput('compact', true);
    fixture.detectChanges();
    expect(el.classList).toContain('compact');
    expect(el.querySelectorAll('.board .row')).toHaveLength(1);
  });
});

describe('ErrorState for one linked item (REQ-UX-NAV-13)', () => {
  function text(status: number, item: boolean): string {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(ErrorState);
    fixture.componentRef.setInput('error', toApiError({ detail: 'why' }, { status }));
    fixture.componentRef.setInput('item', item);
    fixture.detectChanges();
    return (fixture.nativeElement as HTMLElement).textContent!;
  }

  it.each([403, 404])('says the same No access for %i', (status) => {
    expect(text(status, true)).toContain('No access');
    expect(text(status, true)).not.toContain('Try again');
  });

  it('keeps the error for a failed read and for a list', () => {
    expect(text(500, true)).toContain('Try again');
    expect(text(404, false)).toContain('Try again');
  });
});

describe('AsOf (REQ-UX-RESIL-6, REQ-UX-STATE-2)', () => {
  function render(inputs: Record<string, unknown>) {
    TestBed.configureTestingModule({
      providers: [
        { provide: StaleReasonService, useValue: { prices: () => 'No newer prices came.' } },
      ],
    });
    const fixture = TestBed.createComponent(AsOf);
    for (const [key, value] of Object.entries(inputs)) fixture.componentRef.setInput(key, value);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }
  const daysAgo = (n: number) => new Date(Date.now() - n * 86_400_000).toISOString().slice(0, 10);

  it('states the date quietly while the data is fresh', () => {
    const el = render({ day: daysAgo(0) });
    expect(el.textContent).toContain('As of');
    expect(el.querySelector('.stale')).toBeNull();
    expect(el.textContent).not.toContain('No newer prices');
  });

  it('turns orange and says why once the data is old', () => {
    const el = render({ day: daysAgo(10) });
    expect(el.querySelector('.stale[role="status"]')).not.toBeNull();
    expect(el.textContent).toContain('No newer prices came.');
  });

  it("takes the server's verdict and another reason", () => {
    const el = render({ day: daysAgo(0), stale: true, why: 'The broker is quiet.' });
    expect(el.querySelector('.stale')?.textContent).toContain('The broker is quiet.');
  });

  it('shows nothing without a date', () => {
    expect(render({ day: null }).textContent?.trim()).toBe('');
  });
});

describe('PartialNote (REQ-UX-PAGE-10)', () => {
  function render(missing: string[], total: number, extra: Record<string, unknown> = {}) {
    const fixture = TestBed.createComponent(PartialNote);
    fixture.componentRef.setInput('missing', missing);
    fixture.componentRef.setInput('total', total);
    for (const [key, value] of Object.entries(extra)) fixture.componentRef.setInput(key, value);
    fixture.detectChanges();
    return fixture;
  }

  it('says how many are missing and which', () => {
    const el = render(['AAA.US', 'BBB.US'], 5).nativeElement as HTMLElement;
    expect(el.querySelector('[role="status"]')?.textContent).toContain(
      '2 of 5 did not load: AAA.US, BBB.US.',
    );
    expect(el.querySelector('button')).toBeNull();
  });

  it('counts the rest of a long list', () => {
    const names = Array.from({ length: 9 }, (_, i) => `T${i}`);
    const el = render(names, 20).nativeElement as HTMLElement;
    expect(el.textContent).toContain('T5 and 3 more');
    expect(el.textContent).not.toContain('T6');
  });

  it('offers Try again when the page can, and stays away when nothing is missing', () => {
    const fixture = render(['AAA.US'], 1, { canRetry: true });
    let retried = 0;
    fixture.componentInstance.retry.subscribe(() => retried++);
    (fixture.nativeElement as HTMLElement).querySelector('button')!.click();
    expect(retried).toBe(1);
    expect((render([], 5).nativeElement as HTMLElement).textContent?.trim()).toBe('');
  });
});

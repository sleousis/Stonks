import { HttpErrorResponse } from '@angular/common/http';
import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { HaltsService } from '../../api/halts.service';
import type { HaltView, OrderDraftView } from '../../api/models';
import { OrderDraftsService } from '../../api/order-drafts.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { ToastService } from '../../core/notify/toast.service';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { book } from '../../../testing/portfolio-fixtures';
import { toApiError } from '../../core/http/api-error';
import { BROKER_RUNBOOK_URL } from '../../core/halts/broker-runbook';
import { KILL_ANSWER_MS, KillSheet } from './kill-sheet';

describe('KillSheet', () => {
  function render(books = [book({ id: 'pf_1', name: 'Main', is_default: true })]) {
    const options = signal(books);
    TestBed.configureTestingModule({
      providers: [
        { provide: HaltsService, useValue: { kill: vi.fn() } },
        {
          provide: PortfolioContextService,
          useValue: { options, current: computed(() => options()[0] ?? null) },
        },
        {
          provide: SessionService,
          useValue: {
            can: () => false,
            whyNot: () => 'Admins only.',
            me: () => null,
            canRead: () => false,
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(KillSheet);
    fixture.componentRef.setInput('open', true);
    return fixture;
  }

  it('asks no scope of a trader with one portfolio, and keeps the sheet short (PO-13)', async () => {
    const fixture = render();
    await fixture.whenStable();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).not.toContain('Stop for');
    expect(el.querySelector('input[name="kill-sheet-scope"]')).toBeNull();
    // No ticket repeating scope, stops and reason: only the stamp by the title.
    expect(el.querySelector('[aria-label="Stop trading ticket"]')).toBeNull();
    expect(el.querySelector('.kill-head app-mode-stamp')?.textContent).toContain('PAPER');
    expect(el.textContent).toContain('Resume from the red bar or from Stop and resume.');
    expect(el.querySelector<HTMLInputElement>('#kill-sheet-reason')!.value).toBe('Stopped by me.');
  });

  it('keeps the chosen scope when the portfolio list is read again', async () => {
    const options = signal([
      book({ id: 'pf_1', name: 'Main', is_default: true }),
      book({ id: 'pf_2', name: 'Side' }),
    ]);
    TestBed.configureTestingModule({
      providers: [
        { provide: HaltsService, useValue: { kill: vi.fn() } },
        {
          provide: PortfolioContextService,
          useValue: {
            options,
            current: computed(() => options()[0] ?? null),
          },
        },
        {
          provide: SessionService,
          useValue: { can: () => false, whyNot: () => 'Admins only.', me: () => null },
        },
      ],
    });
    const fixture = TestBed.createComponent(KillSheet);
    fixture.componentRef.setInput('open', true);
    await fixture.whenStable();
    const el = fixture.nativeElement as HTMLElement;
    const all = el.querySelector<HTMLInputElement>('input[value="user"]')!;
    all.click();
    await fixture.whenStable();
    expect(all.checked).toBe(true);
    // A re-read brings the same portfolio as a new object.
    options.set([
      book({ id: 'pf_1', name: 'Main', is_default: true }),
      book({ id: 'pf_2', name: 'Side' }),
    ]);
    await fixture.whenStable();
    expect(el.querySelector<HTMLInputElement>('input[value="user"]')!.checked).toBe(true);
  });

  describe('waiting orders it cancels (ux-ease, flow 3)', () => {
    const draft = (id: string, portfolio_id: string) =>
      ({ id, portfolio_id, status: 'pending' }) as OrderDraftView;

    async function open(opts: {
      books?: ReturnType<typeof book>[];
      drafts?: OrderDraftView[];
      admin?: boolean;
    }) {
      const options = signal(
        opts.books ?? [
          book({ id: 'pf_main', name: 'Main', is_default: true }),
          book({ id: 'pf_side', name: 'Side' }),
        ],
      );
      const kill = vi.fn().mockResolvedValue({
        id: 5,
        kind: 'kill',
        active: true,
        cancels_pending: ['o1', 'o2'],
      });
      const success = vi.fn();
      const add = vi.fn();
      const active = signal<HaltView[]>([]);
      TestBed.configureTestingModule({
        providers: [
          { provide: HaltsService, useValue: { kill } },
          {
            provide: OrderDraftsService,
            useValue: { list: vi.fn().mockResolvedValue(opts.drafts ?? []) },
          },
          {
            provide: HaltStateService,
            useValue: {
              add,
              active,
              refresh: vi.fn().mockResolvedValue(undefined),
              scopeText: () => () => 'Portfolio Main',
            },
          },
          { provide: ToastService, useValue: { success, error: vi.fn() } },
          {
            provide: PortfolioContextService,
            useValue: { options, current: computed(() => options()[0] ?? null) },
          },
          {
            provide: SessionService,
            useValue: {
              can: () => !!opts.admin,
              whyNot: () => (opts.admin ? null : 'Admins only.'),
              me: () => null,
            },
          },
        ],
      });
      const fixture = TestBed.createComponent(KillSheet);
      fixture.componentRef.setInput('open', true);
      await fixture.whenStable();
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      const pick = async (value: string) => {
        el.querySelector<HTMLInputElement>(
          `input[name="kill-sheet-scope"][value="${value}"]`,
        )!.click();
        await fixture.whenStable();
        fixture.detectChanges();
      };
      const line = () => el.querySelector('.waiting-line')?.textContent?.trim() ?? null;
      return { fixture, el, pick, line, kill, success, add, active };
    }

    it('names the waiting orders on the picked portfolio, and the count follows the scope', async () => {
      const { pick, line } = await open({
        drafts: [draft('d1', 'pf_main'), draft('d2', 'pf_main'), draft('d3', 'pf_side')],
      });
      expect(line()).toBe(
        '2 orders waiting for your approval are held and come back when you resume.',
      );
      await pick('user');
      expect(line()).toBe(
        '3 orders waiting for your approval are held and come back when you resume.',
      );
    });

    it('says nothing when the chosen scope holds no waiting order', async () => {
      const { pick, line } = await open({ drafts: [draft('d3', 'pf_side')] });
      expect(line()).toBeNull();
      await pick('user');
      expect(line()).toBe(
        '1 order waiting for your approval is held and comes back when you resume.',
      );
    });

    it("states the cost for every portfolio, where it cannot count other people's orders", async () => {
      const { pick, line } = await open({ admin: true });
      await pick('global');
      expect(line()).toBe(
        'Orders waiting for approval on every portfolio are held and come back when you resume.',
      );
    });

    it('shows no success toast after Stop: the red rail says it', async () => {
      const { fixture, el, kill, success } = await open({});
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      await fixture.whenStable();
      expect(kill).toHaveBeenCalled();
      expect(success).not.toHaveBeenCalled();
    });

    it('hands the rail a plain receipt of what stopped (REQ-UX-SAFE-11)', async () => {
      const { fixture, el, add } = await open({
        drafts: [draft('d1', 'pf_main'), draft('d2', 'pf_main'), draft('d3', 'pf_side')],
      });
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      await fixture.whenStable();
      expect(add).toHaveBeenCalledWith(
        expect.objectContaining({ id: 5 }),
        'Trading stopped for Main. 2 orders waiting for approval are held.',
      );
    });

    it('closes as soon as the halt shows, while the broker still answers (REQ-PORT-HALT-9)', async () => {
      const { fixture, el, kill, add, active } = await open({});
      let answer!: (v: unknown) => void;
      kill.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      const halt = {
        id: 5,
        kind: 'kill',
        scope: 'portfolio',
        portfolio_id: 'pf_main',
        halt: 'all',
        active: true,
      } as HaltView;
      // One that was on before the press is not this press.
      active.set([{ ...halt, id: 4, halt: 'buys' }]);
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      fixture.detectChanges();
      expect(fixture.componentInstance.open()).toBe(true);
      // Another portfolio's halt is not this press either.
      active.update((l) => [...l, { ...halt, id: 6, portfolio_id: 'pf_side' }]);
      fixture.detectChanges();
      expect(fixture.componentInstance.open()).toBe(true);
      active.update((l) => [...l, halt]);
      fixture.detectChanges();
      expect(fixture.componentInstance.open()).toBe(false);
      expect(add).toHaveBeenCalledWith(halt, 'Trading stopped for Main.');
      // The late answer changes nothing: the halt state reads the results.
      answer({ ...halt, cancels: [] });
      await fixture.whenStable();
      expect(add).toHaveBeenCalledTimes(1);
      expect(fixture.componentInstance.open()).toBe(false);
    });

    it('sends once when the button is pressed twice (REQ-UX-MONEY-12)', async () => {
      const { fixture, el, kill } = await open({});
      const form = el.querySelector<HTMLFormElement>('.kill-form')!;
      form.dispatchEvent(new Event('submit'));
      form.dispatchEvent(new Event('submit'));
      fixture.detectChanges();
      await fixture.whenStable();
      expect(kill).toHaveBeenCalledTimes(1);
    });

    it('disables Stop trading from the first tap until the answer (REQ-UX-MONEY-12)', async () => {
      const { fixture, el, kill } = await open({});
      let answer!: (v: unknown) => void;
      kill.mockReturnValue(new Promise((resolve) => (answer = resolve)));
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      fixture.detectChanges();
      const button = el.querySelector<HTMLButtonElement>('.btn-danger')!;
      expect(button.disabled).toBe(true);
      expect(button.getAttribute('aria-busy')).toBe('true');
      answer({ id: 5, kind: 'kill', active: true });
      await fixture.whenStable();
    });
  });

  describe('when the press cannot reach Stonks (REQ-PORT-UX-13)', () => {
    it('says so, keeps the sheet open, and points to stopping at the broker', async () => {
      const fixture = render();
      const kill = TestBed.inject(HaltsService).kill as ReturnType<typeof vi.fn>;
      kill.mockRejectedValue(
        toApiError(new HttpErrorResponse({ status: 0, error: { code: 'write_unknown' } })),
      );
      await fixture.whenStable();
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      await fixture.whenStable();
      fixture.detectChanges();

      expect(kill).toHaveBeenCalledTimes(1);
      const alert = el.querySelector('.unreachable[role="alert"]')!;
      expect(alert.textContent).toContain('not known whether this went through');
      expect(alert.textContent).toContain('stop it at your broker');
      const link = alert.querySelector('a')!;
      expect(link.getAttribute('href')).toBe(BROKER_RUNBOOK_URL);
      expect(link.getAttribute('href')).toContain('broker-outage.md#when-stonks-itself-is-down');
      expect(fixture.componentInstance.open()).toBe(true);
      // The button is back, so the person can press again once connected.
      expect(el.querySelector<HTMLButtonElement>('.btn-danger')!.disabled).toBe(false);
    });

    it('says trading was NOT stopped when Stonks refuses, and offers Try again (REQ-UX-SAFE-10)', async () => {
      const fixture = render();
      const kill = TestBed.inject(HaltsService).kill as ReturnType<typeof vi.fn>;
      kill.mockRejectedValue(
        toApiError(
          new HttpErrorResponse({
            status: 500,
            error: { title: 'Server error', status: 500, detail: 'boom' },
          }),
        ),
      );
      await fixture.whenStable();
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      await fixture.whenStable();
      fixture.detectChanges();
      const alert = el.querySelector('.not-stopped[role="alert"]')!;
      expect(alert.textContent).toContain('Trading was NOT stopped.');
      expect(fixture.componentInstance.open()).toBe(true);
      const button = el.querySelector<HTMLButtonElement>('.btn-danger')!;
      expect(button.textContent!.trim()).toBe('Try again');
      expect(button.disabled).toBe(false);
    });

    it('says trading was NOT stopped when no answer comes in time (REQ-UX-SAFE-10)', async () => {
      TestBed.configureTestingModule({ providers: [{ provide: KILL_ANSWER_MS, useValue: 20 }] });
      const fixture = render();
      const kill = TestBed.inject(HaltsService).kill as ReturnType<typeof vi.fn>;
      kill.mockReturnValue(new Promise(() => undefined));
      await fixture.whenStable();
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      await new Promise((r) => setTimeout(r, 40));
      await fixture.whenStable();
      fixture.detectChanges();
      const alert = el.querySelector('.not-stopped[role="alert"]')!;
      expect(alert.textContent).toContain('Trading was NOT stopped');
      expect(alert.textContent).toContain('did not answer');
      expect(el.querySelector<HTMLButtonElement>('.btn-danger')!.disabled).toBe(false);
      expect(fixture.componentInstance.open()).toBe(true);
    });

    it('says up front that stopping needs a connection, and names Telegram (REQ-UX-RESIL-2)', async () => {
      const online = vi.spyOn(globalThis.navigator, 'onLine', 'get').mockReturnValue(false);
      try {
        const fixture = render();
        await fixture.whenStable();
        fixture.detectChanges();
        const el = fixture.nativeElement as HTMLElement;
        const note = el.querySelector('.offline[role="alert"]')!;
        expect(note.textContent).toContain('You are offline. Stop trading needs a connection.');
        expect(note.textContent).toContain('/kill');
        expect(note.textContent).toContain('Telegram');
      } finally {
        online.mockRestore();
      }
    });

    it('shows nothing extra for a refusal Stonks answered', async () => {
      const fixture = render();
      const kill = TestBed.inject(HaltsService).kill as ReturnType<typeof vi.fn>;
      kill.mockRejectedValue(
        toApiError(
          new HttpErrorResponse({
            status: 409,
            error: { title: 'Conflict', status: 409, detail: 'already stopped' },
          }),
        ),
      );
      await fixture.whenStable();
      fixture.detectChanges();
      const el = fixture.nativeElement as HTMLElement;
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      await fixture.whenStable();
      fixture.detectChanges();
      expect(el.querySelector('.unreachable')).toBeNull();
    });
  });
});

import { HttpErrorResponse } from '@angular/common/http';
import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { HaltsService } from '../../api/halts.service';
import type { OrderDraftView } from '../../api/models';
import { OrderDraftsService } from '../../api/order-drafts.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { ToastService } from '../../core/notify/toast.service';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { book } from '../../../testing/portfolio-fixtures';
import { toApiError } from '../../core/http/api-error';
import { BROKER_RUNBOOK_URL, KillSheet } from './kill-sheet';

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
        { provide: SessionService, useValue: { can: () => false, me: () => null } },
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
        { provide: SessionService, useValue: { can: () => false, me: () => null } },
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
      const kill = vi.fn().mockResolvedValue({ id: 5, kind: 'kill', active: true });
      const success = vi.fn();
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
              add: vi.fn(),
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
            useValue: { can: () => !!opts.admin, me: () => null },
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
      return { fixture, el, pick, line, kill, success };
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

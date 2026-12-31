import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { DeputyPracticeService } from '../../api/deputy-practice.service';
import { HaltsService } from '../../api/halts.service';
import type { HaltView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { OutagesService } from '../../core/status/outages.service';
import { KILL_ANSWER_MS } from '../../shared/ui/kill-sheet';
import { DeputyPage } from './deputy.page';

const halt = (over: Partial<HaltView> = {}) =>
  ({ id: 1, kind: 'kill', scope: 'global', halt: 'all', active: true, ...over }) as HaltView;

describe('DeputyPage (REQ-OPS-ABS-1, REQ-OPS-ABS-2)', () => {
  const active = signal<HaltView[]>([]);
  const readAt = signal<number | null>(1);
  const status = signal<'loading' | 'known' | 'unknown'>('known');
  let kill: ReturnType<typeof vi.fn>;
  let confirm: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    active.set([]);
    readAt.set(1);
    status.set('known');
    kill = vi.fn().mockResolvedValue(halt());
    confirm = vi.fn().mockResolvedValue(true);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: KILL_ANSWER_MS, useValue: 20 },
        { provide: HaltsService, useValue: { kill } },
        {
          provide: DeputyPracticeService,
          useValue: { current: () => Promise.resolve({ status: null }) },
        },
        { provide: ConfirmService, useValue: { confirm } },
        { provide: SessionService, useValue: { logout: vi.fn(), me: () => null } },
        { provide: OutagesService, useValue: { outages: signal([]) } },
        {
          provide: HaltStateService,
          useValue: {
            active,
            readAt,
            status,
            add: (h: HaltView) => active.set([h]),
            refresh: vi.fn().mockResolvedValue(undefined),
          },
        },
      ],
    });
  });

  function render() {
    const fixture = TestBed.createComponent(DeputyPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const button = () => el.querySelector<HTMLButtonElement>('.btn-danger')!;
    return {
      el,
      button,
      state: () => el.querySelector('.state')!.textContent!.trim(),
      press: async (wait = 0) => {
        button().click();
        await new Promise((done) => setTimeout(done, wait));
        await fixture.whenStable();
        fixture.detectChanges();
      },
    };
  }

  it('stops every portfolio after one yes, and says so', async () => {
    const p = render();
    expect(p.state()).toBe('Trading is not stopped.');
    await p.press();
    expect(kill).toHaveBeenCalledWith({
      scope: 'global',
      reason: 'Stopped by the deputy.',
      buys_only: false,
    });
    expect(p.state()).toBe('Trading is stopped for everyone.');
    expect(p.button().textContent).toContain('Send the stop again');
  });

  it('says how many orders the stop left at a broker, and nothing when none is', async () => {
    kill.mockResolvedValue(halt({ cancels_failed_elsewhere: 2 }));
    const p = render();
    expect(p.el.textContent).not.toContain('NOT cancelled');
    await p.press();
    expect(p.el.querySelector('.callout')!.textContent!.trim()).toBe(
      "2 orders in other people's portfolios are NOT cancelled. Stonks tries again every few minutes.",
    );
  });

  it('sends nothing when the question is answered no', async () => {
    confirm.mockResolvedValue(false);
    await render().press();
    expect(kill).not.toHaveBeenCalled();
  });

  it('never claims a stop the server did not confirm', async () => {
    kill.mockReturnValue(new Promise(() => undefined));
    const p = render();
    await p.press(60);
    expect(p.el.querySelector('[role=alert]')!.textContent).toContain(
      'Trading was NOT confirmed stopped.',
    );
    expect(p.state()).toBe('Trading is not stopped.');
  });

  it('offers no way to start trading again', () => {
    active.set([halt()]);
    const text = render().el.textContent ?? '';
    expect(text).not.toContain('Resume');
    expect(text).toContain('An admin does that.');
  });

  it('does not call an unread state running', () => {
    readAt.set(null);
    status.set('unknown');
    const p = render();
    expect(p.state()).toBe('Checking whether trading is stopped…');
    expect(p.el.textContent).toContain('Stonks did not answer');
  });
});

import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { computed, signal } from '@angular/core';
import { DeferBlockBehavior, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { HaltView, MeView, ScheduleView, ScheduledJobView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ScheduleService } from '../../api/schedule.service';
import type { PortfolioRef } from '../../api/portfolios.service';
import { type Permission, allowed, denial } from '../../core/auth/permissions';
import { SessionService } from '../../core/auth/session.service';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { ServerClockService } from '../../core/http/server-clock';
import { type HaltScope, haltScopeText, haltSummary } from '../../core/halts/halt-view';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { ADMIN, TRADER } from '../../../testing/auth-fixtures';
import { StopTradingVisibility } from '../../shell/stop-visibility';
import { ConnectivityService } from '../../core/pwa/connectivity.service';
import { activeFormat, browserFormat } from '../../core/format/format';
import { activeLanguage } from '../../core/i18n/language';
import { DEFAULT_KILL_REASON } from './kill-sheet';
import {
  SCHEDULE_POLL_MS,
  SessionStrip,
  countdown,
  nextJob,
  sessionPhase,
  stripAnnouncement,
} from './session-strip';
import { book } from '../../../testing/portfolio-fixtures';
import { LiveRegion } from '../live-region/live-region';

/** The text a screen reader reads: the aria-label, or the text without aria-hidden parts. */
function spokenText(node: Element): string {
  const label = node.getAttribute('aria-label');
  if (label) return label;
  const copy = node.cloneNode(true) as Element;
  copy.querySelectorAll('[aria-hidden="true"]').forEach((n) => n.remove());
  return (copy.textContent ?? '').replace(/\s+/g, ' ').trim();
}

const NOW = Date.parse('2026-09-26T18:00:00Z');

function schedule(): ScheduleView {
  return {
    backend: 'in_process',
    hosted: true,
    recent: [],
    jobs: [
      {
        name: 'tick',
        action: 'tick',
        trigger: 'close +45m',
        next_run_at: '2026-09-28T20:45:00Z',
        next_as_of: null,
      },
      {
        name: 'ingest_prices',
        action: 'ingest_prices',
        trigger: 'close +30m',
        next_run_at: '2026-09-26T20:05:09Z',
        next_as_of: null,
      },
      { name: 'report', action: 'report', trigger: 'x', next_run_at: null, next_as_of: null },
    ],
  };
}

describe('session strip helpers', () => {
  it('picks the job that fires next', () => {
    expect(nextJob(schedule().jobs, NOW)?.name).toBe('ingest_prices');
    expect(nextJob([], NOW)).toBeNull();
  });

  it('writes a short countdown', () => {
    expect(countdown(0)).toBe('now');
    expect(countdown(12_000)).toBe('12s');
    expect(countdown(4 * 60_000 + 9_000)).toBe('4m 09s');
    expect(countdown(2 * 3_600_000 + 5 * 60_000)).toBe('2h 05m');
    expect(countdown(3 * 86_400_000)).toBe('3d 0h');
  });

  it('says only state changes: never the first reading or a phase that just loaded', () => {
    const calm = { book: 'pf_a', halt: null, unknown: false, phase: 'Market closed' };
    expect(stripAnnouncement(null, { ...calm, halt: 'Trading stopped.' })).toBeNull();
    expect(stripAnnouncement(calm, calm)).toBeNull();
    expect(stripAnnouncement({ ...calm, phase: null }, calm)).toBeNull();
    expect(stripAnnouncement(calm, { ...calm, phase: 'Market open' })).toEqual({
      text: 'Market open',
      how: 'polite',
    });
    expect(stripAnnouncement(calm, { ...calm, unknown: true })).toEqual({
      text: 'Halt state unknown',
      how: 'polite',
    });
    const halted = { ...calm, halt: 'Trading stopped. Every portfolio' };
    expect(stripAnnouncement(calm, halted)?.how).toBe('assertive');
    expect(stripAnnouncement(halted, halted)).toBeNull();
    expect(stripAnnouncement(halted, calm)).toEqual({ text: 'Trading resumed', how: 'polite' });
    // Picking another portfolio is not a halt starting or ending.
    expect(stripAnnouncement(halted, { ...calm, book: 'pf_b' })).toBeNull();
    expect(stripAnnouncement(calm, { ...halted, book: 'pf_b' })).toBeNull();
  });
});

const MARKET = {
  calendar: 'XNYS',
  is_open: false,
  today: {
    date: '2026-09-28',
    pre_open: '2026-09-28T08:00:00Z',
    open: '2026-09-28T13:30:00Z',
    close: '2026-09-28T20:00:00Z',
  },
  next: {
    date: '2026-09-29',
    pre_open: '2026-09-29T08:00:00Z',
    open: '2026-09-29T13:30:00Z',
    close: '2026-09-29T20:00:00Z',
  },
};

describe('sessionPhase', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  it('before pre-open: closed, opens today', () => {
    const p = sessionPhase(MARKET, Date.parse('2026-09-28T06:00:00Z'));
    expect(p.phase).toBe('closed');
    expect(p.event).toBe('Opens');
    expect(p.at).toBe('13:30');
    expect(p.track?.now).toBe(0);
  });

  it('pre-open, then open with the time to the close', () => {
    const pre = sessionPhase(MARKET, Date.parse('2026-09-28T09:00:00Z'));
    expect(pre.phase).toBe('pre');
    expect(pre.label).toBe('Pre-market');
    const open = sessionPhase(MARKET, Date.parse('2026-09-28T19:00:00Z'));
    expect(open.phase).toBe('open');
    expect(open.label).toBe('Market open');
    expect(open.event).toBe('Closes');
    expect(open.at).toBe('20:00');
    expect(open.inMs).toBe(3_600_000);
    expect(open.track?.openAt).toBeCloseTo(5.5 / 12);
  });

  it('after hours for four hours past the close, then closed', () => {
    const post = sessionPhase(MARKET, Date.parse('2026-09-28T21:00:00Z'));
    expect(post.phase).toBe('post');
    expect(post.label).toBe('After hours');
    expect(post.at).toBe('Tue 13:30');
    const late = sessionPhase(MARKET, Date.parse('2026-09-29T00:30:00Z'));
    expect(late.phase).toBe('closed');
  });

  it('after the close or on a day off: the next open with its weekday', () => {
    const after = sessionPhase(MARKET, Date.parse('2026-09-29T01:00:00Z'));
    expect(after.phase).toBe('closed');
    expect(after.at).toBe('Tue 13:30');
    const off = sessionPhase({ ...MARKET, today: null }, Date.parse('2026-09-27T12:00:00Z'));
    expect(off.track).toBeNull();
    expect(off.at).toBe('Tue 13:30');
  });

  it("gives the exchange's own time for the tooltip (REQ-UX-DS-7)", () => {
    activeFormat.set({ locale: 'en-GB', timeZone: 'Europe/Berlin', dateStyle: 'iso' });
    const zoned = { ...MARKET, time_zone: 'America/New_York' };
    const open = sessionPhase(zoned, Date.parse('2026-09-28T19:00:00Z'));
    expect(open.at).toBe('22:00');
    expect(open.atExchange).toBe('Exchange time: 16:00 New York');
    expect(sessionPhase(MARKET, Date.parse('2026-09-28T19:00:00Z')).atExchange).toBeNull();
  });
});

describe('SessionStrip', () => {
  const active = signal<HaltView[]>([]);
  const options = signal<PortfolioRef[]>([]);
  /** The portfolio list was read (empty or not). */
  const listRead = signal(true);
  const me = signal<MeView | null>(TRADER);
  const current = computed(
    () => options().find((p) => p.is_default) ?? (options().length === 1 ? options()[0] : null),
  );
  const portfolios = {
    options,
    hasChoice: () => options().length > 1,
    selectedId: () => null,
    current,
    live: computed(() => current()?.trading === 'live'),
    noBook: computed(() => listRead() && options().length === 0),
    load: vi.fn().mockResolvedValue(undefined),
    select: vi.fn(),
  };
  const names = computed(() => new Map(options().map((p) => [p.id, p.name] as const)));
  /** Halts on portfolios other than the picked one (the service decides; tested there). */
  const others = signal<HaltView[]>([]);
  const status = signal<'loading' | 'known' | 'unknown'>('known');
  const readAt = signal<number | null>(null);
  const receipt = signal<string | null>(null);
  const halts = {
    active,
    status,
    readAt,
    receipt,
    covering: computed(() => active().filter((h) => h.active)),
    others,
    othersText: computed(() => {
      const n = others().length;
      return n ? `${n} other ${n === 1 ? 'portfolio' : 'portfolios'} stopped` : null;
    }),
    kills: computed(() => active().filter((h) => h.kind === 'kill' && h.active)),
    killOn: computed(() => active().some((h) => h.kind === 'kill' && h.active)),
    scopeText: computed(() => (h: HaltScope) => haltScopeText(h, names(), me()?.user_id)),
    summary: computed(() => haltSummary(active(), (h) => haltScopeText(h, names(), me()?.user_id))),
    add: vi.fn((h: HaltView) => active.update((list) => [...list, h])),
    refresh: vi.fn().mockResolvedValue(undefined),
  };
  let overview: ReturnType<typeof vi.fn>;
  const canRead = signal(true);
  /** The rule itself is tested in stop-visibility.spec.ts. */
  const stopShows = computed(() => allowed(me(), 'killswitch.user') && !hideStop());
  const hideStop = signal(false);
  const asked = signal(true);
  const session = {
    canRead,
    status: () => (!asked() ? 'unknown' : canRead() ? 'signed-in' : 'signed-out'),
    me,
    can: (p: Permission) => allowed(me(), p),
    whyNot: (p: Permission) => denial(me(), p),
    isAdmin: () => me()?.role === 'admin',
    viaSession: () => true,
    csrfToken: () => null,
  };

  async function render(
    deferBlockBehavior = DeferBlockBehavior.Playthrough,
    before: () => void = () => undefined,
  ) {
    TestBed.configureTestingModule({
      deferBlockBehavior,
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        { provide: HaltStateService, useValue: halts },
        { provide: ScheduleService, useValue: { overview } },
        { provide: SCHEDULE_POLL_MS, useValue: 0 },
        { provide: PortfolioContextService, useValue: portfolios },
        { provide: SessionService, useValue: session },
        { provide: StopTradingVisibility, useValue: { show: stopShows } },
      ],
    });
    before();
    const fixture = TestBed.createComponent(SessionStrip);
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
    // The halt actions load in a @defer block.
    await fixture.whenStable();
    fixture.detectChanges();
    return fixture;
  }

  async function renderEl() {
    return (await render()).nativeElement as HTMLElement;
  }

  beforeEach(() => {
    vi.useFakeTimers({ now: NOW, toFake: ['Date'] });
    activeFormat.set({ locale: 'en-US', timeZone: 'UTC', dateStyle: 'iso' });
    overview = vi.fn().mockResolvedValue(schedule());
    active.set([]);
    others.set([]);
    status.set('known');
    readAt.set(null);
    receipt.set(null);
    hideStop.set(false);
    options.set([]);
    me.set(TRADER);
    canRead.set(true);
    asked.set(true);
    listRead.set(true);
    halts.add.mockClear();
    halts.refresh.mockClear();
  });

  afterEach(() => {
    vi.useRealTimers();
    activeFormat.set(browserFormat());
  });

  it('asks nothing of the API while signed out (BUG-1)', async () => {
    canRead.set(false);
    await render();
    expect(overview).not.toHaveBeenCalled();
  });

  it('holds both phone lines from the first paint, so pages do not jump (REQ-UX-PAGE-8)', async () => {
    // Before the console knows who is signed in, nothing is read yet.
    asked.set(false);
    canRead.set(false);
    listRead.set(false);
    const fixture = await render();
    const el = fixture.nativeElement as HTMLElement;
    const rail = () => el.querySelector('.rail')!;
    expect(rail().classList).toContain('two-lines');
    expect(rail().querySelector('.pick.hold')!.getAttribute('aria-hidden')).toBe('true');
    expect(overview).not.toHaveBeenCalled();

    // Signed in, the list still loading: the same two lines.
    asked.set(true);
    canRead.set(true);
    fixture.detectChanges();
    expect(rail().classList).toContain('two-lines');

    // The list arrives: the picker takes the place kept for it.
    listRead.set(true);
    options.set([book({ id: 'pf_1', name: 'Main' })]);
    fixture.detectChanges();
    expect(rail().querySelector('.pick.hold')).toBeNull();
    expect(rail().querySelector('app-portfolio-picker')).not.toBeNull();
    expect(rail().classList).toContain('two-lines');
  });

  it('keeps one phone line for a person with no portfolio', async () => {
    const el = await renderEl();
    expect(el.querySelector('.rail')!.classList).not.toContain('two-lines');
    expect(el.querySelector('.pick')).toBeNull();
  });

  it('shows no rail to someone signed out', async () => {
    canRead.set(false);
    me.set(null);
    expect((await renderEl()).querySelector('.strip')).toBeNull();
  });

  it('counts down to the next trading run, read quietly (UX-08)', async () => {
    const el = await renderEl();
    expect(overview).toHaveBeenCalledWith({ limit: 1 }, true);
    const next = el.querySelector<HTMLAnchorElement>('a.next')!;
    // A trader's next run opens Today, never the admin's Schedule page (F11).
    expect(next.getAttribute('href')).toBe('/');
    expect(next.textContent).toContain('Trading run');
    expect(next.textContent).not.toContain('Price update');
    expect(next.textContent).toContain('Mon 20:45');
    expect(next.querySelector('.clock')!.textContent).toBe('2d 2h');
    expect(next.getAttribute('aria-label')).toBeNull();
    expect(spokenText(next)).toBe('Next: Trading run at Mon 20:45. Open Today.');
    expect(el.querySelector('.strip')!.getAttribute('data-tone')).toBe('calm');
  });

  it("counts down on the server's clock when the phone's clock is a day behind (REQ-UX-RESIL-10)", async () => {
    const fixture = await render(DeferBlockBehavior.Playthrough, () => {
      // The server's answer says it is a day later than this device thinks.
      TestBed.inject(ServerClockService).observe(new Date(NOW + 86_400_000).toUTCString(), NOW);
    });
    const next = (fixture.nativeElement as HTMLElement).querySelector('a.next')!;
    expect(next.querySelector('.clock')!.textContent).toBe('1d 2h');
  });

  it('shows a trader no countdown and no scheduler chip when no scheduler is alive (F5, ux-ease)', async () => {
    overview.mockResolvedValue({ ...schedule(), running: false });
    const el = await renderEl();
    expect(el.querySelector('a.next:not(.stopped)')).toBeNull();
    expect(el.querySelector('.clock')).toBeNull();
    // Admins only: Today's next-run sentence tells a trader the run waits for an admin.
    expect(el.querySelector('.next.stopped')).toBeNull();
    expect(el.textContent).not.toContain('Scheduler stopped');
    expect(el.textContent).not.toContain('No trading run scheduled');
  });

  it('links an admin from the "Scheduler stopped" chip to the schedule (F5)', async () => {
    me.set(ADMIN);
    overview.mockResolvedValue({ ...schedule(), running: false });
    const chip = (await renderEl()).querySelector<HTMLAnchorElement>('a.next.stopped')!;
    expect(chip.getAttribute('href')).toBe('/ops/schedule');
    expect(chip.getAttribute('aria-label')).toBe(
      'Scheduler stopped: no run will fire. Open the schedule.',
    );
  });

  it('links an admin from the next run to the schedule', async () => {
    me.set(ADMIN);
    const next = (await renderEl()).querySelector<HTMLAnchorElement>('a.next')!;
    expect(next.getAttribute('href')).toBe('/ops/schedule');
    expect(spokenText(next)).toBe('Next: Trading run at Mon 20:45. Open the schedule.');
  });

  it("with connections_sync at 14:00 and tick at 16:45, the strip shows 'Trading run 16:45'", async () => {
    vi.setSystemTime(Date.parse('2026-09-28T12:00:00Z'));
    overview.mockResolvedValue({
      ...schedule(),
      jobs: [job('connections_sync', '2026-09-28T14:00:00Z'), job('tick', '2026-09-28T16:45:00Z')],
    });
    const el = await renderEl();
    const next = el.querySelector('a.next')!;
    expect(next.querySelector('.job')!.textContent).toBe('Trading run');
    expect(next.querySelector('.at')!.textContent).toBe('16:45');
    expect(el.textContent).not.toContain('Broker sync');
    expect(el.textContent).not.toMatch(/\btick\b/i);
  });

  it('names the next run with its own job label (old session-strip.ts:207)', async () => {
    vi.setSystemTime(Date.parse('2026-09-28T12:00:00Z'));
    overview.mockResolvedValue({
      ...schedule(),
      jobs: [{ ...job('tick', '2026-09-28T16:45:00Z'), name: 'briefing_pre_open' }],
    });
    const el = await renderEl();
    expect(el.querySelector('a.next .job')!.textContent).toBe('Morning briefing');
  });

  it('keeps system jobs out of the trading-day spine, even for admins (p3)', async () => {
    me.set(ADMIN);
    vi.setSystemTime(Date.parse('2026-09-28T12:00:00Z'));
    overview.mockResolvedValue({
      ...schedule(),
      jobs: [
        job('connections_sync', '2026-09-28T14:00:00Z'),
        job('tick', '2026-09-28T16:45:00Z'),
        job('backup', '2026-09-28T23:00:00Z'),
      ],
    });
    const el = await renderEl();
    expect(el.textContent).not.toContain('Broker sync');
    expect(el.textContent).not.toContain('Then ');
    expect(el.querySelector('a.next .job')!.textContent).toBe('Trading run');
  });

  it('holds the phase and countdown places until the schedule is read', async () => {
    let answer!: (v: unknown) => void;
    overview.mockReturnValue(new Promise((r) => (answer = r)));
    const fixture = await render();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelectorAll('.hold').length).toBe(2);
    expect(el.querySelector('.hold')!.getAttribute('aria-hidden')).toBe('true');
    answer(schedule());
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('.hold')).toBeNull();
    expect(el.querySelector('a.next .job')!.textContent).toBe('Trading run');
  });

  it('says so plainly when no trading run is scheduled', async () => {
    overview.mockResolvedValue({ ...schedule(), jobs: [job('health', '2026-09-26T19:00:00Z')] });
    const el = await renderEl();
    expect(el.querySelector('a.next')!.textContent).toContain('No trading run scheduled');
    expect(el.querySelector('.clock')).toBeNull();
  });

  it('shows the market phase and the day spine when the schedule has sessions', async () => {
    overview.mockResolvedValue({ ...schedule(), market: { ...MARKET, today: null } });
    const el = await renderEl();
    expect(el.querySelector('.phase')!.textContent).toContain('Market closed');
    expect(el.querySelector('.phase')!.getAttribute('data-phase')).toBe('closed');
    // A day off draws the next session's hours.
    expect(el.querySelector('app-day-spine .seg[data-kind="regular"]')).not.toBeNull();
  });

  it('QUAL-I18N: in Greek the rail reads in Greek, from the market phase to Stop trading', async () => {
    activeLanguage.set('el');
    try {
      overview.mockResolvedValue({ ...schedule(), market: { ...MARKET, today: null } });
      const el = await renderEl();
      const text = (el.textContent ?? '').replace(/\s+/g, ' ');
      for (const english of ['Market closed', 'Opens', 'Trading run', 'Stop trading', 'Next:']) {
        expect(text).not.toContain(english);
      }
      expect(el.querySelector('.phase')!.textContent).toContain('Αγορά κλειστή');
      expect(el.querySelector('a.next')!.textContent).toContain('Κύκλος συναλλαγών');
      expect(el.querySelector('.stop')!.getAttribute('aria-label')).toBe('Διακοπή συναλλαγών');
    } finally {
      activeLanguage.set('en');
    }
  });

  it('keeps every word of a chip the rail may cut in its title (REQ-UX-SHELL-18)', async () => {
    me.set(ADMIN);
    overview.mockResolvedValue({ ...schedule(), running: false, market: MARKET });
    status.set('unknown');
    others.set([
      { id: 9, kind: 'kill', scope: 'portfolio', halt: 'all', active: true } as HaltView,
    ]);
    const el = await renderEl();
    const title = (chip: string) => el.querySelector(chip)!.getAttribute('title');
    expect(title('.phase')).toContain(el.querySelector('.phase-label')!.textContent!.trim());
    expect(title('.phase')).toContain(el.querySelector('.phase-event')!.textContent!.trim());
    expect(title('.next.stopped')).toBe('Scheduler stopped: no run will fire');
    expect(el.querySelector('.next.stopped .in-short')!.textContent!.trim()).toBe(
      'Scheduler stopped',
    );
    expect(title('.unknown')).toBe('Halt state unknown');
    expect(title('.others')).toBe(el.querySelector('.others .words')!.textContent!.trim());
  });

  it('turns red while a kill switch is on and gives an admin the same resume ticket (F85)', async () => {
    me.set(ADMIN);
    active.set([{ id: 1, kind: 'kill', scope: 'global', halt: 'all', active: true } as HaltView]);
    const el = await renderEl();
    const strip = el.querySelector('.strip')!;
    expect(strip.getAttribute('data-tone')).toBe('kill');
    expect(strip.textContent).toContain('Trading stopped.');
    expect(strip.textContent).toContain('Every portfolio');
    // No link away to the halts page: an admin may end even a global switch here.
    expect(strip.querySelector('a[href="/ops/halts"]')).toBeNull();
    expect(strip.querySelector('button.resume')!.textContent!.trim()).toBe('Resume');
  });

  it("tells a trader who may lift an admin's kill switch, with no link to an admin page (F11)", async () => {
    active.set([{ id: 1, kind: 'kill', scope: 'global', halt: 'all', active: true } as HaltView]);
    const el = await renderEl();
    const strip = el.querySelector('.strip')!;
    expect(strip.getAttribute('data-tone')).toBe('kill');
    expect(strip.querySelector('a[href="/ops/halts"]')).toBeNull();
    expect(strip.textContent).toContain('Only an admin can resume.');
    expect(strip.querySelector('button.resume')).toBeNull();
  });

  it('lets a trader resume their own kill switch from the strip, with the ticket and code', async () => {
    options.set([book({ id: 'pf_main', name: 'Main book', is_default: true })]);
    active.set([
      {
        id: 7,
        kind: 'kill',
        scope: 'portfolio',
        portfolio_id: 'pf_main',
        user_id: 'usr_1',
        halt: 'all',
        active: true,
        reason: 'Checking a fill',
        tripped_at: '2026-09-26T17:00:00Z',
      } as HaltView,
    ]);
    const fixture = await render();
    const el = fixture.nativeElement as HTMLElement;
    const resume = el.querySelector<HTMLButtonElement>('.halt button.resume')!;
    expect(resume.textContent!.trim()).toBe('Resume');
    resume.click();
    fixture.detectChanges();
    const sheet = el.querySelector('app-resume-sheet')!;
    expect(sheet.textContent).toContain('Portfolio Main book');
    // Paper resumes in one tap: no typed words (PO-07).
    expect(sheet.textContent).not.toContain('RESUME TRADING');
  });

  it('keeps the rail calm for a halt on another portfolio, with one neutral chip (ux-ease)', async () => {
    options.set([book({ id: 'pf_main', name: 'Main book', is_default: true })]);
    others.set([
      {
        id: 9,
        kind: 'kill',
        scope: 'portfolio',
        portfolio_id: 'pf_side',
        active: true,
      } as HaltView,
    ]);
    const el = await renderEl();
    const strip = el.querySelector('.strip')!;
    expect(strip.getAttribute('data-tone')).toBe('calm');
    expect(el.querySelector('.halt')).toBeNull();
    const chip = el.querySelector<HTMLAnchorElement>('a.others')!;
    expect(chip.textContent!.trim()).toBe('1 other portfolio stopped');
    expect(chip.getAttribute('href')).toBe('/ops/halts');
    // Stop trading stays on the rail: the picked portfolio still trades.
    expect(el.querySelector('button.stop')).not.toBeNull();
  });

  describe('when the halt state cannot be read (REQ-PORT-UX-12, REQ-UX-RESIL-2)', () => {
    it('says "Halt state unknown" in warning tone with the last read time, never clear', async () => {
      options.set([book({ id: 'pf_main', name: 'Main book', is_default: true })]);
      status.set('unknown');
      readAt.set(Date.parse('2026-01-05T14:02:00Z'));
      const el = await renderEl();
      const chip = el.querySelector('.rail-chip.unknown')!;
      expect(chip.getAttribute('data-tone')).toBe('warn');
      expect(chip.textContent).toContain('Halt state unknown');
      expect(chip.textContent).toContain('Last read 14:02');
      expect(el.querySelector('.strip')!.getAttribute('data-tone')).toBe('unknown');
      // The mode stamp stays beside it, through the portfolio picker.
      expect(el.querySelector('app-portfolio-picker')).not.toBeNull();
    });

    it('keeps the last known kill switch red and still marks it unknown', async () => {
      me.set(ADMIN);
      active.set([{ id: 1, kind: 'kill', scope: 'global', halt: 'all', active: true } as HaltView]);
      status.set('unknown');
      const el = await renderEl();
      expect(el.querySelector('.strip')!.getAttribute('data-tone')).toBe('kill');
      expect(el.querySelector('.rail-chip.unknown')!.textContent).toContain('Halt state unknown');
    });

    it('shows no unknown chip while the first read is still loading', async () => {
      status.set('loading');
      options.set([book({ id: 'pf_main', name: 'Main book', is_default: true })]);
      const el = await renderEl();
      expect(el.querySelector('.rail-chip.unknown')).toBeNull();
    });
  });

  it('names what Stop trading did on the red rail (REQ-UX-SAFE-11)', async () => {
    me.set(ADMIN);
    active.set([{ id: 1, kind: 'kill', scope: 'global', halt: 'all', active: true } as HaltView]);
    receipt.set('Trading stopped for every portfolio. 1 order at your broker is NOT cancelled.');
    const el = await renderEl();
    expect(el.querySelector('.halt')!.textContent).toContain(
      'Trading stopped for every portfolio. 1 order at your broker is NOT cancelled.',
    );
  });

  it('sends an admin from the other-portfolio chip to every halt', async () => {
    me.set(ADMIN);
    others.set([
      { id: 9, kind: 'kill', scope: 'portfolio', portfolio_id: 'pf_a', active: true } as HaltView,
      { id: 10, kind: 'kill', scope: 'portfolio', portfolio_id: 'pf_b', active: true } as HaltView,
    ]);
    const chip = (await renderEl()).querySelector<HTMLAnchorElement>('a.others')!;
    expect(chip.textContent!.trim()).toBe('2 other portfolios stopped');
    expect(chip.getAttribute('href')).toBe('/ops/halts/all');
  });

  describe('below 640px (ux-ease, flow 1)', () => {
    const original = globalThis.matchMedia;
    beforeEach(() => {
      globalThis.matchMedia = ((query: string) => ({
        matches: query.includes('max-width: 639'),
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      })) as unknown as typeof globalThis.matchMedia;
    });
    afterEach(() => {
      globalThis.matchMedia = original;
    });

    it('folds a halt into the rail: a status line and Resume, no separate banner', async () => {
      me.set(ADMIN);
      active.set([{ id: 1, kind: 'kill', scope: 'global', halt: 'all', active: true } as HaltView]);
      const el = await renderEl();
      expect(el.querySelector('.strip')!.getAttribute('data-tone')).toBe('kill');
      expect(el.querySelector('.halt')).toBeNull();
      const line = el.querySelector('.halt-line')!;
      expect(line.textContent).toContain('Trading stopped.');
      expect(line.textContent).toContain('Every portfolio');
      // Resume sits where Stop sits, on the first line.
      expect(el.querySelector('.rail button.resume')!.textContent!.trim()).toBe('Resume');
    });
  });

  it('names the portfolio in the banner, never its id (UX-17)', async () => {
    options.set([book({ id: 'pf_default', name: 'Main', is_default: true })]);
    active.set([
      {
        id: 1,
        kind: 'kill',
        scope: 'portfolio',
        portfolio_id: 'pf_default',
        user_id: null,
        halt: 'buys',
        active: true,
      } as HaltView,
    ]);
    const el = await renderEl();
    const text = el.querySelector('.halt')!.textContent!;
    expect(text).toContain('Portfolio Main');
    expect(text).not.toMatch(/pf_|usr_/);
  });

  it('shows a breaker in amber and hides itself when there is nothing to say', async () => {
    overview.mockRejectedValue(new Error('no scheduler'));
    active.set([
      { id: 2, kind: 'drawdown', scope: 'global', halt: 'buys', active: true } as HaltView,
    ]);
    me.set({ ...TRADER, role: 'viewer', scopes: ['read'] });
    const el = await renderEl();
    expect(el.querySelector('.strip')!.getAttribute('data-tone')).toBe('halt');
    expect(el.querySelector('a.next')).toBeNull();

    TestBed.resetTestingModule();
    active.set([]);
    hideStop.set(false);
    const empty = await renderEl();
    expect(empty.querySelector('.strip')).toBeNull();
  });

  it('holds the portfolio picker when there is more than one portfolio', async () => {
    overview.mockRejectedValue(new Error('no scheduler'));
    options.set([
      book({ id: 'pf_default', name: 'Main', trading: 'paper', is_default: true }),
      book({ id: 'pf_live', name: 'Real money', trading: 'live' }),
    ]);
    const el = await renderEl();
    expect(portfolios.load).toHaveBeenCalled();
    const select = el.querySelector<HTMLSelectElement>('#portfolio-picker')!;
    expect(select).not.toBeNull();
    expect([...select.options].map((o) => o.textContent?.trim())).toEqual([
      'Main',
      'Real money (live)',
    ]);
    expect(el.querySelector('.pick .stamp')!.textContent).toContain('PAPER');
    select.value = 'pf_live';
    select.dispatchEvent(new Event('change'));
    expect(portfolios.select).toHaveBeenCalledWith('pf_live');
  });

  describe('Stop trading (UX-01)', () => {
    it('leaves the control out while nothing trades for you (FR-06)', async () => {
      hideStop.set(true);
      const el = await renderEl();
      expect(el.querySelector('.stop')).toBeNull();
      expect(el.querySelector('app-kill-sheet')).toBeNull();
    });

    it('opens the Stop sheet with no code left to fetch, so it works after the connection drops', async () => {
      // Manual defer blocks never load: like a lazy chunk the browser can no
      // longer fetch because it went offline before the page was idle.
      const fixture = await render(DeferBlockBehavior.Manual);
      const el = fixture.nativeElement as HTMLElement;
      el.querySelector<HTMLButtonElement>('.strip button.stop')!.click();
      fixture.detectChanges();
      expect(el.querySelector('#kill-sheet-title')?.textContent).toBe('Stop trading');
    });

    it('Stop trading opens the kill sheet in one tap at 375px, and the POST carries the picked portfolio', async () => {
      options.set([
        book({ id: 'pf_other', name: 'Side book' }),
        book({ id: 'pf_main', name: 'Main book', is_default: true }),
      ]);
      const fixture = await render();
      const el = fixture.nativeElement as HTMLElement;
      // Not behind a menu or a fold: a labelled button right in the strip.
      const stop = el.querySelector<HTMLButtonElement>('.strip button.stop')!;
      expect(stop.textContent!.trim()).toBe('Stop trading');
      expect(el.querySelector('#kill-sheet-title')).toBeNull();

      stop.click();
      fixture.detectChanges();
      expect(el.querySelector('#kill-sheet-title')!.textContent).toBe('Stop trading');
      const picked = el.querySelector<HTMLInputElement>('input[name="kill-sheet-scope"]:checked')!;
      expect(picked.value).toBe('portfolio');
      expect(picked.closest('label')!.textContent).toContain('Main book');
      // The stamp sits by the title, the reason is filled in.
      expect(el.querySelector('.kill-form .kill-head .stamp')!.textContent).toContain('PAPER');
      expect(el.querySelector<HTMLInputElement>('#kill-sheet-reason')!.value).toBe(
        DEFAULT_KILL_REASON,
      );

      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      const http = TestBed.inject(HttpTestingController);
      const req = await nextRequest(http, '/api/halts/kill', 'POST');
      expect(req.request.body).toEqual({
        scope: 'portfolio',
        portfolio_id: 'pf_main',
        buys_only: false,
        reason: DEFAULT_KILL_REASON,
      });
      const halt = {
        id: 9,
        kind: 'kill',
        scope: 'portfolio',
        portfolio_id: 'pf_main',
        user_id: null,
        halt: 'all',
        active: true,
      } as HaltView;
      req.flush(halt);
      await tick();
      fixture.detectChanges();
      // Red at once, and the control turns into Resume.
      expect(halts.add).toHaveBeenCalledWith(halt, expect.stringContaining('Trading stopped for'));
      expect(el.querySelector('.strip')!.getAttribute('data-tone')).toBe('kill');
      expect(el.querySelector('#kill-sheet-title')).toBeNull();
      // A trader resumes from the strip itself, never from the admin's Halts page.
      const resume = el.querySelector<HTMLButtonElement>('button.stop.resume')!;
      expect(resume.textContent!.trim()).toBe('Resume');
      expect(el.querySelector('a[href="/ops/halts"]')).toBeNull();
    });

    it('stays when the connection drops, and a press that cannot reach Stonks says so (REQ-PORT-UX-13)', async () => {
      options.set([book({ id: 'pf_main', name: 'Main book', is_default: true })]);
      const fixture = await render();
      const el = fixture.nativeElement as HTMLElement;
      // The browser goes offline: the rail and its Stop button stay.
      TestBed.inject(ConnectivityService).online.set(false);
      fixture.detectChanges();
      const stop = el.querySelector<HTMLButtonElement>('.strip button.stop')!;
      expect(stop).not.toBeNull();

      stop.click();
      fixture.detectChanges();
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      const http = TestBed.inject(HttpTestingController);
      const press = await nextRequest(http, '/api/halts/kill', 'POST');
      press.error(new ProgressEvent('error'), { status: 0, statusText: 'Unknown Error' });
      // Never sent again: Stonks is asked what became of it, and cannot answer either.
      const key = press.request.headers.get('Idempotency-Key')!;
      (await nextRequest(http, `/api/requests/${key}`)).error(new ProgressEvent('error'), {
        status: 0,
        statusText: 'Unknown Error',
      });
      await tick();
      fixture.detectChanges();
      http.expectNone((r) => r.url === '/api/halts/kill');

      const alert = el.querySelector('.kill-form .unreachable[role="alert"]')!;
      expect(alert.textContent).toContain("Can't reach Stonks");
      expect(alert.textContent).toContain('stop it at your broker');
      expect(alert.querySelector('a')!.getAttribute('href')).toContain(
        'docs/runbooks/broker-outage.md',
      );
      expect(halts.add).not.toHaveBeenCalled();
      expect(el.querySelector('#kill-sheet-title')).not.toBeNull();
    });

    it('stops new buys only across all your portfolios, with an edited reason', async () => {
      options.set([
        book({ id: 'pf_main', name: 'Main book', is_default: true }),
        book({ id: 'pf_side', name: 'Side book' }),
      ]);
      const fixture = await render();
      const el = fixture.nativeElement as HTMLElement;
      el.querySelector<HTMLButtonElement>('button.stop')!.click();
      fixture.detectChanges();
      const pick = (sel: string) => {
        const input = el.querySelector<HTMLInputElement>(sel)!;
        input.checked = true;
        input.dispatchEvent(new Event('change'));
        fixture.detectChanges();
      };
      pick('input[name="kill-sheet-scope"][value="user"]');
      pick('input[name="kill-sheet-stops"][value="buys"]');
      expect(
        el.querySelector('input[name="kill-sheet-stops"][value="buys"]')!.closest('label')!
          .textContent,
      ).toContain('Stop new buys only');
      const reason = el.querySelector<HTMLInputElement>('#kill-sheet-reason')!;
      reason.value = '';
      reason.dispatchEvent(new Event('input'));
      fixture.detectChanges();
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      await tick();
      fixture.detectChanges();
      const http = TestBed.inject(HttpTestingController);
      expect(http.match('/api/halts/kill')).toEqual([]);
      expect(el.querySelector('#kill-sheet-reason-hint')!.textContent).toContain('Say why');

      reason.value = 'Fed day';
      reason.dispatchEvent(new Event('input'));
      fixture.detectChanges();
      el.querySelector<HTMLFormElement>('.kill-form')!.dispatchEvent(new Event('submit'));
      const req = await nextRequest(http, '/api/halts/kill', 'POST');
      expect(req.request.body).toEqual({
        scope: 'user',
        portfolio_id: null,
        buys_only: true,
        reason: 'Fed day',
      });
      req.flush({ id: 3, kind: 'kill', scope: 'user', halt: 'buys', active: true });
      await tick();
    });

    it('wears the brass ring and a LIVE stamp when the shown portfolio is live', async () => {
      options.set([book({ id: 'pf_live', name: 'Real', trading: 'live', is_default: true })]);
      const fixture = await render();
      const el = fixture.nativeElement as HTMLElement;
      const stop = el.querySelector<HTMLButtonElement>('button.stop')!;
      expect(stop.classList).toContain('live');
      stop.click();
      fixture.detectChanges();
      expect(el.querySelector('.kill-form .kill-head .stamp')!.textContent).toContain('LIVE');
    });

    it('lets admins stop every portfolio; viewers never see the control', async () => {
      me.set(ADMIN);
      const fixture = await render();
      const el = fixture.nativeElement as HTMLElement;
      el.querySelector<HTMLButtonElement>('button.stop')!.click();
      fixture.detectChanges();
      expect(el.querySelector('input[name="kill-sheet-scope"][value="global"]')).not.toBeNull();
      // No portfolio listed: the scope starts on all of the user's portfolios.
      expect(
        el.querySelector<HTMLInputElement>('input[name="kill-sheet-scope"]:checked')!.value,
      ).toBe('user');

      TestBed.resetTestingModule();
      me.set({ ...TRADER, role: 'viewer', scopes: ['read'] });
      const viewer = await renderEl();
      expect(viewer.querySelector('.stop')).toBeNull();
      expect(viewer.querySelector('app-kill-sheet')).toBeNull();
    });
  });

  describe('screen readers (REQ-UX-A11Y-12, REQ-QUAL-A11Y-6)', () => {
    const KILL = { id: 1, kind: 'kill', scope: 'global', halt: 'all', active: true } as HaltView;

    it('keeps the ticking countdown and the rail out of every live region', async () => {
      const el = await renderEl();
      expect(el.querySelector('.clock')).not.toBeNull();
      expect(el.querySelector('[aria-live], [role="timer"], [role="log"]')).toBeNull();
      expect(el.querySelector('.clock')!.closest('[role="status"], [role="alert"]')).toBeNull();
    });

    it('says a new halt at once and its lift politely, each once', async () => {
      options.set([book({ id: 'pf_main', name: 'Main book', is_default: true })]);
      const fixture = await render();
      const live = TestBed.inject(LiveRegion);
      expect(live.assertive()).toBe('');
      active.set([KILL]);
      fixture.detectChanges();
      await fixture.whenStable();
      expect(live.assertive()).toContain('Trading stopped.');
      const said = live.assertive();
      fixture.detectChanges();
      await fixture.whenStable();
      expect(live.assertive()).toBe(said);
      active.set([]);
      fixture.detectChanges();
      await fixture.whenStable();
      expect(live.polite()).toBe('Trading resumed');
    });

    it('says nothing for the halt that was already there when the page opened', async () => {
      active.set([KILL]);
      await render();
      const live = TestBed.inject(LiveRegion);
      expect(live.assertive()).toBe('');
      expect(live.polite()).toBe('');
    });
  });
});

function job(action: string, at: string | null): ScheduledJobView {
  return { name: action, action, trigger: 'x', next_run_at: at, next_as_of: null };
}

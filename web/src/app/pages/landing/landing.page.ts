import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  inject,
  input,
  resource,
  signal,
  viewChild,
} from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { AuthService } from '../../api/auth.service';
import { ScheduleService } from '../../api/schedule.service';
import { activeFormat } from '../../core/format/format';
import { safeNext } from '../../core/auth/auth.guards';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { SessionService } from '../../core/auth/session.service';
import { errorMessage } from '../../core/http/api-error';
import { LanguageSwitch } from '../../core/i18n/language-switch';
import { BusyButton } from '../../shared/ui/busy-button';
import { Disclaimer } from '../../shared/ui/disclaimer';
import { BrandLockup } from '../../shared/ui/brand-mark';
import { LEGAL_LINKS } from '../legal/legal-links';
import { AccountNotReady, type NotReadyCode, isNotReady } from '../signup/account-not-ready';
import { COPY, problemCode } from '../signup/signup-copy';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { SideTag } from '../../shared/ui/side-tag';
import { type FlowLayout, type StillFrame, stillFrame } from './order-flow/layout';
import { LandingMotion, type MotionView } from './order-flow/motion';
import { T_NOW, buildReplay, clockLabel } from './order-flow/replay';
import { flagCodec, readStored, writeStored } from '../../core/storage/stored';
import { type MarketHours, marketRail, msToNextMinute, regularHours } from './market-clock';

/** One line of the sample tape. Static, synthetic, never real results. */
export interface TapeRow {
  time: string;
  event: 'Price check' | 'Signal' | 'Fill' | 'Halt' | 'Ticket';
  side?: 'buy' | 'sell';
  ticker?: string;
  qty?: number;
  price?: string;
  detail: string;
  /** What Stonks did then, in plain words. Shown when the row is read. */
  explain: string;
  halt?: boolean;
}

/** A sample trading day, in time order (Europe/Berlin). Made up to show the flow. */
export const SAMPLE_TAPE: readonly TapeRow[] = [
  {
    time: '15:12:04',
    event: 'Price check',
    detail: msg('Second source agrees on 48 tickers'),
    explain: msg(
      'Before the open, Stonks compared the closes it holds or signals with a second data source. All 48 agreed, so nothing was held back.',
    ),
  },
  {
    time: '15:30:00',
    event: 'Signal',
    side: 'buy',
    ticker: 'AAPL.US',
    qty: 40,
    price: '228.14',
    detail: msg('Momentum, rank 1 of 20'),
    explain: msg(
      'The momentum strategy ranked AAPL first of 20. The signal passed the risk rules and the size limits of the book, then became a paper order.',
    ),
  },
  {
    time: '15:30:41',
    event: 'Fill',
    side: 'buy',
    ticker: 'AAPL.US',
    qty: 40,
    price: '228.21',
    detail: msg('Paper, slippage 0.07'),
    explain: msg(
      'The paper broker filled the order. Stonks logged the fill and its 0.07 slippage against the price the decision was made at.',
    ),
  },
  {
    time: '15:31:09',
    event: 'Signal',
    side: 'sell',
    ticker: 'MSFT.US',
    qty: 15,
    price: '412.60',
    detail: msg('Trend following, trend turned'),
    explain: msg(
      'The trend following strategy saw the trend turn, so it asked to sell the MSFT position it held.',
    ),
  },
  {
    time: '15:31:52',
    event: 'Fill',
    side: 'sell',
    ticker: 'MSFT.US',
    qty: 15,
    price: '412.48',
    detail: msg('Paper, slippage 0.12'),
    explain: msg(
      'Filled on paper. The sale closed the position, and the round trip went to the journal with its costs.',
    ),
  },
  {
    time: '16:04:17',
    event: 'Halt',
    ticker: 'NVDA.US',
    detail: msg('Buys held: price gap against a second source'),
    explain: msg(
      'The price from a second source differed by more than the limit. Buys in NVDA are held until a person clears it.',
    ),
    halt: true,
  },
  {
    time: '16:40:00',
    event: 'Ticket',
    side: 'buy',
    ticker: 'SPY.US',
    qty: 12,
    price: '598.30',
    detail: msg('Waiting for your approval'),
    explain: msg(
      'This book asks before it trades. Stonks wrote a ticket and sends nothing until a person approves it.',
    ),
  },
  {
    time: '17:15:22',
    event: 'Signal',
    side: 'buy',
    ticker: 'ASML.AS',
    qty: 6,
    price: '684.90',
    detail: msg('Value, alert only, no order'),
    explain: msg(
      'This strategy is set to alert only. Stonks sent the signal as a notification and placed no order.',
    ),
  },
];

const FORGOT = msg('Forgot your password? Use the link below to reset it.');

const PAUSED_KEY = 'stonks.landing.paused';
const PAUSED = flagCodec('1', '0');

/** The sample day's replay, shared by the strip, the tape and the background. */
const REPLAY = buildReplay(
  SAMPLE_TAPE.map((r) => r.time),
  SAMPLE_TAPE.findIndex((r) => r.halt),
);

/** How often the real market hours are read again (the calendar can change a day). */
const HOURS_REFRESH_MS = 30 * 60_000;

/** True when the visitor asked for less motion (false where it cannot be known). */
function prefersReducedMotion(): boolean {
  try {
    return globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  } catch {
    return false;
  }
}

/** Whether this browser has what the motion layer needs. Tests run without it. */
function canAnimate(): boolean {
  return (
    typeof globalThis.matchMedia === 'function' &&
    typeof globalThis.requestAnimationFrame === 'function'
  );
}

/**
 * Where every signed-out visitor lands: what Stonks does, shown as a sample
 * trading day, and a sign-in ticket. The password step runs here through the
 * same SessionService as /login; the second factor continues on /login.
 * Shown without the app frame (`data.bare`).
 */
@Component({
  selector: 'app-landing-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    ReactiveFormsModule,
    RouterLink,
    BrandLockup,
    ModeStamp,
    SideTag,
    AccountNotReady,
    TranslatePipe,
    LanguageSwitch,
    Disclaimer,
  ],
  templateUrl: './landing.page.html',
  styleUrls: [
    './landing.page.scss',
    './landing-strip.scss',
    './order-flow/flow-layer.scss',
    './order-flow/stages.scss',
  ],
})
export class LandingPage {
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly fb = inject(NonNullableFormBuilder);

  protected readonly legalLinks = LEGAL_LINKS;

  /** `?next=/path`: where to go after sign-in. */
  readonly next = input<string>();
  /** `?deleted=1`: the account was just deleted (P4). */
  readonly deleted = input<string>();

  protected readonly copy = COPY;
  /** The sign-up mode: no Create account button when closed. A failed call shows it. */
  private readonly auth = inject(AuthService);
  private readonly signupConfig = resource({ loader: () => this.auth.signupConfig() });
  protected readonly signupClosed = computed(
    () => (this.signupConfig.hasValue() ? this.signupConfig.value() : null)?.mode === 'closed',
  );
  /** A correct password on an account that cannot sign in yet (5.2). */
  protected readonly notReady = signal<{ code: NotReadyCode; email: string } | null>(null);

  protected readonly tape = SAMPLE_TAPE;

  // The strip: the real US session on the real clock, in the visitor's zone.
  // Regular hours stand in until the exchange calendar answers.
  private readonly schedule = inject(ScheduleService);
  private readonly now = signal(Date.now());
  private readonly hours = signal<MarketHours | null>(null);
  protected readonly market = computed(() => {
    const now = this.now();
    return marketRail(this.hours() ?? regularHours(now), now, activeFormat().timeZone);
  });
  private clockTimer = 0;
  private hoursAt = 0;

  // The replay, as the hero's line and the tape show it. Settled until the clock runs.
  private readonly reduced = prefersReducedMotion();
  /** The picture is paused, on this device, until Play is pressed (WCAG 2.2.2). */
  protected readonly paused = signal(readStored(PAUSED_KEY, PAUSED, false));
  private readonly still0 = this.reduced || this.paused();
  protected readonly printed = signal(this.still0 ? SAMPLE_TAPE.length - 1 : -1);
  /** The sample day's own time, beside the line: never next to the real clock. */
  protected readonly sampleTime = signal(clockLabel(this.still0 ? T_NOW : 0));
  protected readonly settled = signal(this.still0);
  protected readonly canReplay = signal(!this.reduced);
  /** 'gl' once the canvas draws, 'still' for the SVG frame. */
  protected readonly flowMode = signal<'boot' | 'gl' | 'still'>('boot');
  protected readonly still = signal<StillFrame | null>(null);

  // A tape row being read: hovered wins over focused (keyboard or tap).
  private readonly hovered = signal(-1);
  private readonly focused = signal(-1);
  private focusedAt = 0;
  protected readonly openRow = computed(() =>
    this.hovered() >= 0 ? this.hovered() : this.focused(),
  );

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly flowRef = viewChild.required<ElementRef<HTMLElement>>('flow');
  private readonly railRef = viewChild.required<ElementRef<HTMLElement>>('rail');
  private readonly headRef = viewChild.required<ElementRef<HTMLElement>>('head');
  private readonly leadRef = viewChild.required<ElementRef<HTMLElement>>('lead');
  private readonly thesisRef = viewChild.required<ElementRef<HTMLElement>>('thesis');
  private readonly captionRef = viewChild.required<ElementRef<HTMLElement>>('caption');
  private readonly tapeRef = viewChild.required<ElementRef<HTMLElement>>('tapeBand');
  private readonly ticketRef = viewChild.required<ElementRef<HTMLElement>>('ticket');
  private motion: LandingMotion | null = null;
  private layout: FlowLayout | null = null;
  private flowHead = '';
  private startTimer = 0;
  private destroyed = false;

  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  private failedTries = 0;

  protected readonly form = this.fb.group({
    email: ['', [Validators.required, Validators.maxLength(320)]],
    password: ['', [Validators.required, Validators.maxLength(1024)]],
  });

  constructor() {
    void this.loadHours();
    this.scheduleClock();
    const onVisible = () => {
      if (document.hidden) return;
      this.now.set(Date.now());
      if (Date.now() - this.hoursAt > HOURS_REFRESH_MS) void this.loadHours();
    };
    document.addEventListener('visibilitychange', onVisible);
    inject(DestroyRef).onDestroy(() => {
      this.destroyed = true;
      clearTimeout(this.clockTimer);
      document.removeEventListener('visibilitychange', onVisible);
    });
    // The motion starts after the page's first paint: measuring the hero
    // before it would force the first layout inside the render task (233 ms
    // at 4x CPU in the 2026-12-07 trace) and hold the headline back.
    afterNextRender(() => {
      if (!canAnimate()) return;
      requestAnimationFrame(() => {
        this.startTimer = window.setTimeout(() => this.startMotion());
      });
    });
    inject(DestroyRef).onDestroy(() => {
      clearTimeout(this.startTimer);
      this.motion?.dispose();
      this.motion = null;
    });
  }

  private startMotion(): void {
    if (this.destroyed) return;
    this.motion = new LandingMotion(
      {
        layer: this.flowRef().nativeElement,
        anchors: () => ({
          layer: this.flowRef().nativeElement,
          rail: this.railRef().nativeElement,
          head: this.headRef().nativeElement,
          // The line runs in the band under the replay caption.
          lead: this.captionRef().nativeElement,
          floor: this.tapeRef().nativeElement,
          text: [
            this.thesisRef().nativeElement,
            this.leadRef().nativeElement,
            this.captionRef().nativeElement,
          ],
          panels: [this.ticketRef().nativeElement],
        }),
        onLayout: (l: FlowLayout) => {
          this.layout = l;
          this.flowRef().nativeElement.style.setProperty('--flow-h', `${l.height}px`);
          this.still.set(stillFrame(l, REPLAY.rowTimes, REPLAY.haltIndex));
        },
        onView: (v) => this.show(v),
        onMode: (m) => this.flowMode.set(m),
        colors: () => {
          const css = getComputedStyle(this.host.nativeElement);
          return {
            ink: css.getPropertyValue('--ink'),
            grey: css.getPropertyValue('--muted'),
            line: css.getPropertyValue('--mark'),
            halt: css.getPropertyValue('--halt'),
          };
        },
      },
      REPLAY,
      window,
      this.paused(),
    );
    // Capture and test hook: quality, mode and a contrast probe.
    Object.defineProperty(this.flowRef().nativeElement, 'orderFlow', {
      value: () => this.motion?.inspect(),
      configurable: true,
    });
    void this.motion.boot();
  }

  /** The rail turns over on the minute, and costs nothing in between. */
  private scheduleClock(): void {
    this.clockTimer = window.setTimeout(() => {
      this.now.set(Date.now());
      if (Date.now() - this.hoursAt > HOURS_REFRESH_MS) void this.loadHours();
      this.scheduleClock();
    }, msToNextMinute(Date.now()));
  }

  /** Today's and the next session from the exchange calendar; regular hours if it fails. */
  private async loadHours(): Promise<void> {
    this.hoursAt = Date.now();
    try {
      const m = await this.schedule.marketHours();
      this.hours.set({ today: m.today ?? null, next: m.next });
    } catch {
      // Keep the regular hours: the rail never shows an error.
    }
  }

  /**
   * One frame of the replay: the printed rows and the sample time.
   * Signals change only when their value does, and the still frame's
   * clip is written only while it shows and only when it moves.
   */
  private show(v: MotionView): void {
    this.sampleTime.set(clockLabel(v.day));
    this.printed.set(v.printed);
    this.settled.set(v.done);
    if (this.flowMode() === 'gl') return;
    // The still frame's line is drawn up to Now, on the rail's x.
    const l = this.layout;
    const head =
      v.done && v.focus < 0 ? '100%' : l ? `${(l.railX + v.day * l.railW).toFixed(1)}px` : '0px';
    if (head === this.flowHead) return;
    this.flowHead = head;
    this.flowRef().nativeElement.style.setProperty('--flow-head', head);
  }

  /** "Replay the day". */
  protected replay(): void {
    this.hovered.set(-1);
    this.focused.set(-1);
    // Replaying is a wish to see it move.
    this.setPaused(false);
    this.motion?.replayDay();
  }

  /** "Pause" and "Play": the choice stays on this device. */
  protected togglePause(): void {
    this.setPaused(!this.paused());
  }

  private setPaused(paused: boolean): void {
    this.paused.set(paused);
    writeStored(PAUSED_KEY, paused, PAUSED);
    this.motion?.setPaused(paused);
  }

  protected hoverRow(index: number): void {
    this.hovered.set(index);
    this.motion?.focusRow(this.openRow());
  }

  protected focusRow(index: number): void {
    this.focused.set(index);
    if (index >= 0) this.focusedAt = performance.now();
    this.motion?.focusRow(this.openRow());
  }

  /** A click or tap toggles the row; the tap that focused it does not close it again. */
  protected toggleRow(index: number): void {
    if (performance.now() - this.focusedAt < 400) return;
    this.focusRow(this.focused() === index ? -1 : index);
  }

  /** Password step here, then the second factor on the sign-in page. */
  protected async signIn(): Promise<void> {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    this.notReady.set(null);
    const { email, password } = this.form.getRawValue();
    try {
      await this.session.login(email.trim(), password);
      this.failedTries = 0;
      this.form.controls.password.reset();
      await this.router.navigate(['/login'], {
        queryParams: { step: 'code', next: safeNext(this.next()) },
      });
    } catch (err) {
      const code = problemCode(err);
      if (isNotReady(code)) {
        this.form.controls.password.reset();
        this.notReady.set({ code, email: email.trim() });
        return;
      }
      this.failedTries += 1;
      const message = errorMessage(err);
      this.error.set(this.failedTries < 2 ? message : `${message} ${t(FORGOT)}`);
    } finally {
      this.busy.set(false);
    }
  }

  protected invalid(name: 'email' | 'password'): boolean {
    const control = this.form.controls[name];
    return control.invalid && control.touched;
  }
}

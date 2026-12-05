import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router } from '@angular/router';

import { safeNext } from '../../core/auth/auth.guards';
import { SessionService } from '../../core/auth/session.service';
import { errorMessage } from '../../core/http/api-error';
import { BrandMark } from '../../shared/ui/brand-mark';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { SideTag } from '../../shared/ui/side-tag';

/** One line of the sample tape. Static, synthetic, never real results. */
export interface TapeRow {
  time: string;
  event: 'Price check' | 'Signal' | 'Fill' | 'Halt' | 'Ticket';
  side?: 'buy' | 'sell';
  ticker?: string;
  qty?: number;
  price?: string;
  detail: string;
  halt?: boolean;
}

/** A sample trading day, in time order (Europe/Berlin). Made up to show the flow. */
export const SAMPLE_TAPE: readonly TapeRow[] = [
  { time: '15:12:04', event: 'Price check', detail: 'Second source agrees on 48 tickers' },
  {
    time: '15:30:00',
    event: 'Signal',
    side: 'buy',
    ticker: 'AAPL.US',
    qty: 40,
    price: '228.14',
    detail: 'Momentum, rank 1 of 20',
  },
  {
    time: '15:30:41',
    event: 'Fill',
    side: 'buy',
    ticker: 'AAPL.US',
    qty: 40,
    price: '228.21',
    detail: 'Paper, slippage 0.07',
  },
  {
    time: '15:31:09',
    event: 'Signal',
    side: 'sell',
    ticker: 'MSFT.US',
    qty: 15,
    price: '412.60',
    detail: 'Trend following, trend turned',
  },
  {
    time: '15:31:52',
    event: 'Fill',
    side: 'sell',
    ticker: 'MSFT.US',
    qty: 15,
    price: '412.48',
    detail: 'Paper, slippage 0.12',
  },
  {
    time: '16:04:17',
    event: 'Halt',
    ticker: 'NVDA.US',
    detail: 'Buys held: price gap against a second source',
    halt: true,
  },
  {
    time: '16:40:00',
    event: 'Ticket',
    side: 'buy',
    ticker: 'SPY.US',
    qty: 12,
    price: '598.30',
    detail: 'Waiting for your approval',
  },
  {
    time: '17:15:22',
    event: 'Signal',
    side: 'buy',
    ticker: 'ASML.AS',
    qty: 6,
    price: '684.90',
    detail: 'Value, alert only, no order',
  },
];

const FORGOT = 'Forgot your password? Ask your admin to reset it.';

/**
 * Where every signed-out visitor lands: what Stonks does, shown as a sample
 * trading day, and a sign-in ticket. The password step runs here through the
 * same SessionService as /login; the second factor continues on /login.
 * Shown without the app frame (`data.bare`).
 */
@Component({
  selector: 'app-landing-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ReactiveFormsModule, BrandMark, ModeStamp, SideTag],
  templateUrl: './landing.page.html',
  styleUrl: './landing.page.scss',
})
export class LandingPage {
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly fb = inject(NonNullableFormBuilder);

  /** `?next=/path`: where to go after sign-in. */
  readonly next = input<string>();

  protected readonly tape = SAMPLE_TAPE;
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  private failedTries = 0;

  protected readonly form = this.fb.group({
    email: ['', [Validators.required, Validators.maxLength(320)]],
    password: ['', [Validators.required, Validators.maxLength(1024)]],
  });

  /** Password step here, then the second factor on the sign-in page. */
  protected async signIn(): Promise<void> {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    const { email, password } = this.form.getRawValue();
    try {
      await this.session.login(email.trim(), password);
      this.failedTries = 0;
      this.form.controls.password.reset();
      await this.router.navigate(['/login'], {
        queryParams: { step: 'code', next: safeNext(this.next()) },
      });
    } catch (err) {
      this.failedTries += 1;
      const message = errorMessage(err);
      this.error.set(this.failedTries < 2 ? message : `${message} ${FORGOT}`);
    } finally {
      this.busy.set(false);
    }
  }

  protected invalid(name: 'email' | 'password'): boolean {
    const control = this.form.controls[name];
    return control.invalid && control.touched;
  }
}

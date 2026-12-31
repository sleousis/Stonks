import { ChangeDetectionStrategy, Component, inject, input, output, signal } from '@angular/core';

import { LiveService } from '../../api/live.service';
import type { OwnerStepView, RealMoneyPathView } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { DateTimePipe } from '../../shared/format.pipes';

/** Each step Stonks cannot see, in console words, by its key (REQ-LEAD-START-2). */
const STEP_WORDS: Record<string, { title: string; detail: string }> = {
  account_funded: {
    title: msg('Broker account approved and funded'),
    detail: msg('Your broker approved the account and the money you will trade is in it.'),
  },
  second_username: {
    title: msg('A second username for Stonks'),
    detail: msg(
      'A username of its own for Stonks, with trading rights, so your own login stays yours.',
    ),
  },
  phone_approval: {
    title: msg('Login approval on your phone'),
    detail: msg("The broker's phone app approves that username's login, every week."),
  },
  market_data: {
    title: msg('Market data'),
    detail: msg(
      'Price data for each market you trade is on for that username, as a private person.',
    ),
  },
  trading_permissions: {
    title: msg('Trading permissions'),
    detail: msg('The account may trade what your strategies buy, in each market they buy it.'),
  },
  order_limits: {
    title: msg("The broker's own order limits"),
    detail: msg("The broker's limits per order are set at or below the limits Stonks keeps."),
  },
};

/** The step's title and sentence in console words (the server's otherwise). */
export function stepWords(step: Pick<OwnerStepView, 'key' | 'title' | 'detail'>): {
  title: string;
  detail: string;
} {
  const known = STEP_WORDS[step.key];
  return known
    ? { title: t(known.title), detail: t(known.detail) }
    : { title: step.title, detail: step.detail };
}

/** A guide is a path in this install's docs, read on the public repository. */
export function guideUrl(guide: string): string {
  return `https://github.com/sleousis/Stonks/blob/main/${guide}`;
}

/**
 * What only the broker sees (REQ-LEAD-START-2): the account funded, the
 * second username, the login approval. The owner marks each one as their own
 * note. A note is no step on the way to real money and opens no gate, so it
 * folds under the steps with no count of its own (U-15).
 */
@Component({
  selector: 'app-broker-notes',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DateTimePipe],
  templateUrl: './broker-notes.html',
  styleUrl: './broker-notes.scss',
})
export class BrokerNotes {
  private readonly live = inject(LiveService);

  readonly portfolioId = input.required<string>();
  readonly notes = input.required<readonly OwnerStepView[]>();
  /** The whole path after a mark, checked again by the server. */
  readonly saved = output<RealMoneyPathView>();
  /** A mark was not saved: the notes shown may be old. */
  readonly failed = output<void>();

  protected readonly stepWords = stepWords;
  protected readonly guideUrl = guideUrl;
  /** The step being saved, so its box waits for the answer. */
  protected readonly saving = signal<string | null>(null);
  /** Why the last tick did not save. */
  protected readonly tickError = signal<string | null>(null);

  /** Store the owner's mark. */
  protected async tick(step: OwnerStepView, done: boolean): Promise<void> {
    this.saving.set(step.key);
    this.tickError.set(null);
    try {
      this.saved.emit(await this.live.tickStep(this.portfolioId(), step.key, done));
    } catch {
      this.tickError.set(t('Your answer was not saved. Try again.'));
      this.failed.emit();
    } finally {
      this.saving.set(null);
    }
  }
}

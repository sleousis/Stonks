import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { IntervalInfo, StrategyClassInfo, SweepRequest, UniverseView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { HelpTip } from '../../shared/ui/help-tip';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PermissionNote } from '../../shared/ui/permission-note';
import { TickerInput } from '../../shared/ui/ticker-input/ticker-input';
import {
  SUITES,
  defaultLabWindow,
  parseTickers,
  strategyTitle,
  withUnresolved,
} from './lab-requests';
import { LockboxNote } from './lockbox-note';
import { LabLockboxState } from './lockbox-state.service';
import { COMMON_INTERVALS } from './window-fields';
import {
  type SweepForm,
  buildSweepRequest,
  defaultSweepForm,
  sweepErrors,
} from './research-requests';

/** Pick a basket, the strategies and the suite for a sweep; emits the request body. */
@Component({
  selector: 'app-sweep-form',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    HelpTip,
    PermissionNote,
    RouterLink,
    TickerInput,
    LockboxNote,
    TranslatePipe,
  ],
  templateUrl: './sweep-form.html',
  styleUrls: ['./lab-form.scss', './research-form.scss'],
})
export class SweepFormView {
  readonly classes = input.required<readonly StrategyClassInfo[]>();
  readonly intervals = input<readonly IntervalInfo[]>([]);
  readonly universes = input<readonly UniverseView[]>([]);
  readonly busy = input(false);
  readonly submitted = output<SweepRequest>();

  private readonly session = inject(SessionService);
  protected readonly lockbox = inject(LabLockboxState);
  /** Each strategy by its plain title ("Buy and hold"), never its code id. */
  protected readonly title = strategyTitle;
  protected readonly canRun = computed(() => this.session.can('lab.run'));

  protected readonly suites = SUITES.filter((s) => s.id !== 'custom');
  /** The window ends the day before the server's lockbox (REQ-LAB-DATA-12). */
  protected readonly form = linkedSignal<string | null, SweepForm>({
    source: () => this.lockbox.defaultStart(),
    // Once the server's lockbox is known only the window moves; the rest stays as typed.
    computation: (start, prev) =>
      prev
        ? { ...prev.value, ...defaultLabWindow(undefined, start) }
        : defaultSweepForm(undefined, start),
  });
  protected readonly tried = signal(false);
  /** An admin's reason to open the lockbox. */
  protected readonly lockboxReason = signal('');

  /** Typed codes the ticker field could not match; they hold the submit. */
  protected readonly unresolved = signal<string[]>([]);
  protected readonly tickerList = computed(() => parseTickers(this.form().tickers));
  private readonly allErrors = computed(() => {
    const e = sweepErrors(this.form());
    if (this.lockbox.blocks(this.form().end, this.lockboxReason()))
      e['lockbox'] = t('End the window before the lockbox.');
    return this.form().basket === 'tickers' ? withUnresolved(e, this.unresolved()) : e;
  });
  protected readonly errors = computed(() => (this.tried() ? this.allErrors() : {}));
  protected readonly errorCount = computed(() => Object.keys(this.errors()).length);
  protected readonly suiteHint = computed(
    () => SUITES.find((s) => s.id === this.form().suite)?.description ?? '',
  );
  protected readonly strategiesNote = computed(() => {
    const n = this.form().strategies.length;
    return n ? t('{n} picked', { n }) : t('all {n}', { n: this.classes().length });
  });

  /** Under the legend: what runs when nothing is picked. */
  protected readonly strategiesHint = computed(() => {
    const n = this.form().strategies.length;
    return n
      ? t('Only the {n} you picked run. Untick them all to run every strategy.', { n })
      : t('All {n} run unless you pick some.', { n: this.classes().length });
  });

  protected intervalOptions(): readonly IntervalInfo[] {
    const list = this.intervals().filter(
      (i) => COMMON_INTERVALS.includes(i.code) || i.code === this.form().interval,
    );
    return list.length ? list : [{ code: '1d', is_intraday: false, seconds: 86_400 }];
  }

  protected patch(p: Partial<SweepForm>): void {
    this.form.update((f) => ({ ...f, ...p }));
  }

  protected setBudget(raw: string): void {
    const n = raw.trim() === '' ? null : Number(raw);
    this.patch({ budget: n === null || Number.isNaN(n) ? null : n });
  }

  protected toggleStrategy(classPath: string, on: boolean): void {
    this.form.update((f) => ({
      ...f,
      strategies: on
        ? [...f.strategies.filter((s) => s !== classPath), classPath]
        : f.strategies.filter((s) => s !== classPath),
    }));
  }

  protected submit(): void {
    if (!this.canRun()) return;
    this.tried.set(true);
    const errors = Object.keys(this.allErrors());
    if (errors.includes('lockbox')) document.getElementById('sw-lockbox-fix')?.focus();
    if (errors.length) return;
    const body = buildSweepRequest(this.form());
    const reason = this.lockbox.reason(body.end, this.lockboxReason());
    this.submitted.emit(reason ? { ...body, open_lockbox_reason: reason } : body);
  }
}

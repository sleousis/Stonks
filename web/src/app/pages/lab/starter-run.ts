import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  resource,
} from '@angular/core';

import type { LabRunRequest, StrategyClassInfo } from '../../api/models';
import { SystemService } from '../../api/system.service';
import { SessionService } from '../../core/auth/session.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BusyButton } from '../../shared/ui/busy-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { strategyTitle } from './lab-requests';
import { windowFromMemory } from './lab-memory';
import { LabLockboxState } from './lockbox-state.service';
import { simpleTestRequest, yardstick } from './simple-test-form';

/**
 * The first test a new trader can start with one tap (REQ-LAB-UI-9): the
 * catalog's yardstick (Buy and hold) on the starter funds, with the Quick
 * tests on the default window. Null with no yardstick or no starter funds.
 */
export function starterRequest(
  classes: readonly StrategyClassInfo[],
  tickers: readonly string[],
  lockboxStart: string | null,
  today = new Date(),
): LabRunRequest | null {
  const classPath = yardstick(classes);
  if (!classPath || !tickers.length) return null;
  const idea = classes.find((c) => c.class_path === classPath)?.description ?? '';
  return simpleTestRequest(
    {
      classPath,
      tickers: tickers.join(' '),
      universeId: '',
      suite: 'quick',
      ...windowFromMemory({}, today, lockboxStart),
    },
    today,
    idea,
  );
}

/** "SPY.US, QQQ.US and 8 more". */
export function tickerWords(tickers: readonly string[], shown = 3): string {
  const head = tickers.slice(0, shown).join(', ');
  const more = tickers.length - shown;
  return more > 0 ? t('{head} and {n} more', { head, n: more }) : head;
}

/**
 * One tap to a first lab run, inside the empty state of the Lab history
 * (REQ-LAB-UI-9). It reads the starter funds from the server and emits the
 * request; the page starts it. Someone who cannot run lab jobs reads the
 * role it needs instead (REQ-UX-ROLE-10). Renders nothing while the starter
 * set is unknown.
 *
 *   <app-starter-run [classes]="classes" [busy]="starting()" (start)="run($event)" />
 */
@Component({
  selector: 'app-starter-run',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, PermissionNote],
  template: `
    @if (request(); as r) {
      <div class="starter">
        <button
          type="button"
          class="btn btn-primary"
          aria-describedby="starter-run-what"
          [appBusy]="busy()"
          (click)="start.emit(r)"
        >
          {{ busy() ? ('Starting…' | t) : ('Run a first test' | t) }}
        </button>
        <p class="what" id="starter-run-what">
          {{
            '{strategy} on {tickers}, with the Quick tests. Usually under a minute.'
              | t: { strategy: name(), tickers: tickers() }
          }}
        </p>
      </div>
    } @else if (!canRun()) {
      <app-permission-note permission="lab.run" [action]="action" />
    }
  `,
  styles: `
    :host {
      display: block;
    }
    .starter {
      display: grid;
      justify-items: start;
      gap: var(--space-2);
    }
    .what {
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
      max-width: var(--measure);
    }
  `,
})
export class StarterRun {
  readonly classes = input.required<readonly StrategyClassInfo[]>();
  readonly busy = input(false);
  readonly start = output<LabRunRequest>();

  private readonly session = inject(SessionService);
  private readonly system = inject(SystemService);
  private readonly lockbox = inject(LabLockboxState);
  protected readonly canRun = computed(() => this.session.can('lab.run'));
  /** The hidden button, named in the permission note. */
  protected readonly action = msg('Run a first test');

  /** The starter funds, read only for someone who may run them. */
  private readonly starter = resource({
    params: () => (this.canRun() ? true : undefined),
    loader: () => this.system.starterSet(),
  });
  private readonly funds = computed(() =>
    this.starter.hasValue() ? (this.starter.value()?.universe ?? []) : [],
  );
  protected readonly request = computed(() =>
    this.canRun()
      ? starterRequest(
          this.classes(),
          this.funds(),
          this.lockbox.defaultStart(),
          this.lockbox.today(),
        )
      : null,
  );
  protected readonly name = computed(() => {
    const path = yardstick(this.classes());
    const c = this.classes().find((x) => x.class_path === path);
    return c ? strategyTitle(c) : '';
  });
  protected readonly tickers = computed(() => tickerWords(this.funds()));
}

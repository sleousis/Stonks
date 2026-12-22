import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import type { HaltView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { startedText } from '../../core/halts/halt-view';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { endedText } from './halt-people';
import { HALT_KIND_LABEL, HALT_STOPS_LABEL } from './halt-labels';

/**
 * The halt a notification links to (`/ops/halts?halt=12`), first on the
 * page: what it stopped, why, who started and ended it and when. A halt
 * that does not cover the reader reads "No access" (REQ-UX-NAV-13).
 */
@Component({
  selector: 'app-linked-halt',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <section class="callout" aria-labelledby="linked-halt-title">
      @if (halt(); as h) {
        <h2 id="linked-halt-title" class="callout-title">
          {{ 'The halt from your notification' | t }}: {{ kinds[h.kind] | t }}
        </h2>
        <p>{{ h.reason | t }}</p>
        <p>{{ 'Stops: {what}' | t: { what: stops[h.halt] | t } }}</p>
        <p>{{ 'Started by {who}' | t: { who: started(h) } }}</p>
        @if (h.active) {
          <p>{{ 'It is still on.' | t }}</p>
        } @else {
          <p>{{ 'It ended: {who}' | t: { who: ended(h) } }} {{ h.clear_reason }}</p>
        }
      } @else {
        <h2 id="linked-halt-title" class="callout-title">{{ 'No access' | t }}</h2>
        <p>{{ 'This is not there any more, or it belongs to someone else.' | t }}</p>
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      margin-bottom: var(--space-4);
    }
    h2,
    p {
      margin: 0;
      overflow-wrap: anywhere;
    }
  `,
})
export class LinkedHalt {
  private readonly session = inject(SessionService);

  readonly id = input.required<string>();
  readonly halts = input.required<readonly HaltView[]>();
  /** People's names, for an admin. */
  readonly names = input<ReadonlyMap<string, string>>(new Map());

  protected readonly kinds = HALT_KIND_LABEL;
  protected readonly stops = HALT_STOPS_LABEL;
  protected readonly halt = computed(() => this.halts().find((h) => String(h.id) === this.id()));
  private readonly meId = () => this.session.me()?.user_id ?? null;
  protected readonly started = (h: HaltView) => startedText(h, this.meId(), this.names());
  protected readonly ended = (h: HaltView) => endedText(h, this.meId(), this.names());
}

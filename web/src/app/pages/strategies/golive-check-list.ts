import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import type { GoLiveReport } from '../../api/models';
import { checklistItems, traderChecks } from '../../shared/golive-checks';
import { HelpTip } from '../../shared/ui/help-tip';
import { StatusPill } from '../../shared/ui/status-pill';
import { ValueText } from '../../shared/ui/value-text';

/** Where the approval check read the trial result from, in plain words. */
export function sourceWords(source: GoLiveReport['source']): string {
  if (source === 'shadow') return t('its own test book');
  if (source === 'sleeve') return t('its own part of the shared portfolio');
  if (source === 'portfolio') return t('the shared portfolio');
  return t('nowhere yet (no trial record)');
}

/**
 * The approval check of one strategy as a trader reads it (R13): how many
 * checks pass, then each failing check in one plain sentence with how to fix
 * it. The checklist a reviewer reads before approving folds away below (it
 * never changes the verdict). The strategy page's Review tab.
 */
@Component({
  selector: 'app-golive-check-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, HelpTip, StatusPill, ValueText],
  template: `
    <p class="summary">
      @if (checks().failing.length === 0) {
        {{ 'All {total} checks pass.' | t: { total: checks().total } }}
      } @else {
        {{
          '{passed} of {total} checks pass.' | t: { passed: checks().passed, total: checks().total }
        }}
      }
      <span class="source">{{ 'Trial result from {source}.' | t: { source: source() } }}</span>
    </p>
    @if (checks().failing.length) {
      <ul class="checks" [attr.aria-label]="'Checks that do not pass yet' | t">
        @for (c of checks().failing; track c.name) {
          <li>
            <div class="check-head">
              <span class="check-label">{{ c.label }}</span>
              @if (c.failed) {
                <app-status-pill status="fail" [label]="'Failed' | t" />
              } @else {
                <app-status-pill status="not_yet" />
              }
            </div>
            <div class="check-body">
              <p class="check-detail">{{ c.sentence }}</p>
              @if (c.fix; as f) {
                <div class="check-fix">
                  <p>{{ f.text }}</p>
                  @if (f.link; as l) {
                    <a
                      class="text-link fix-link"
                      [routerLink]="l.commands"
                      [queryParams]="l.query ?? null"
                      >{{ l.label }}</a
                    >
                  }
                </div>
              }
            </div>
          </li>
        }
      </ul>
    }
    <details class="checklist">
      <summary>{{ 'Before you approve' | t }}</summary>
      <p class="muted checklist-lead">
        {{ 'What a reviewer reads before approving. It does not change the verdict.' | t }}
      </p>
      <dl class="checklist-grid">
        @for (item of checklist(); track item.key) {
          <div [class.text]="item.text" [class.missing]="!item.recorded">
            <dt>
              {{ item.label }}
              @if (item.help) {
                <app-help-tip [term]="item.help" />
              }
            </dt>
            <dd [class.num]="!item.text">
              @if (item.text) {
                {{ item.value }}
              } @else {
                <app-value [text]="item.value" />
              }
            </dd>
          </div>
        }
      </dl>
    </details>
  `,
  styles: `
    @use 'breakpoints' as bp;

    /* The count first, then one row per failing check (label and chip, the
       sentence and the fix under it), hairlines between. The reviewer's
       checklist folds below as label and value rows. No boxes. */
    :host {
      display: block;
      min-width: 0;
    }
    .summary {
      display: grid;
      gap: 2px;
      padding: var(--space-4) 0;
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    .source {
      color: var(--muted);
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
    }
    .checks {
      margin: 0;
      padding: 0;
      list-style: none;
      border-top: 1px solid var(--rule);
    }
    .checks li {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    .check-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
    }
    .check-label {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .check-body {
      display: grid;
      gap: var(--space-1);
      max-width: var(--measure);
    }
    .check-detail {
      color: var(--ink);
      font-size: var(--text-md);
      overflow-wrap: anywhere;
    }
    .check-fix {
      display: grid;
      justify-items: start;
      gap: var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    /* The fix is a link in accent, so it reads as the next step, with a
       44px hit box on touch. */
    .fix-link {
      display: inline-flex;
      align-items: center;
      min-height: 32px;
      font-weight: var(--weight-label);

      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .checklist {
      display: grid;
      gap: var(--space-2);
      padding-top: var(--space-2);
    }
    .checklist summary {
      display: flex;
      align-items: center;
      min-height: var(--touch-min);
      font-weight: var(--weight-semibold);
      cursor: pointer;
    }
    .checklist-lead {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .checklist-grid {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: 0 var(--space-6);
      margin: 0;
    }
    @include bp.from-tablet {
      .checklist-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    .checklist-grid > div {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-3);
      min-width: 0;
      padding: 10px 0;
      border-bottom: 1px solid var(--rule);
    }
    .checklist-grid > div.text {
      display: grid;
      gap: 2px;
      grid-column: 1 / -1;
    }
    .checklist-grid dt {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .checklist-grid dd {
      margin: 0;
      font-weight: var(--weight-label);
      text-align: right;
      overflow-wrap: anywhere;
    }
    .checklist-grid .text dd {
      max-width: var(--measure);
      font-weight: var(--weight-regular);
      text-align: left;
    }
    .checklist-grid .missing dd {
      color: var(--muted);
    }
  `,
})
export class GoliveCheckList {
  readonly report = input.required<GoLiveReport>();

  protected readonly checks = computed(() => traderChecks(this.report()));
  protected readonly checklist = computed(() => checklistItems(this.report().checklist));
  protected readonly source = computed(() => sourceWords(this.report().source));
}

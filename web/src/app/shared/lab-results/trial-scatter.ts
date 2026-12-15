import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { ParameterInfo } from '../../api/models';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import {
  type TrialRow,
  rangePosition,
  scoreText,
  settingLabel,
  settingText,
} from './trial-settings';

/** What the scatter needs of a tuned column. */
export interface ScatterColumn {
  name: string;
  label: string;
  param: ParameterInfo | null;
}

export interface ScatterDot {
  key: string;
  x: number;
  y: number;
  best: boolean;
}

export interface ScatterPanel {
  name: string;
  title: string;
  summary: string;
  low: string;
  high: string;
  dots: ScatterDot[];
}

// Plot box inside the 240 by 132 view box.
const LEFT = 42;
const RIGHT = 232;
const TOP = 10;
const BOTTOM = 106;

/**
 * One panel per tuned numeric setting: the score of each trial that ran
 * against where its value sits in the search range (the spec's bounds,
 * not the data's). The score axis is shared, so heights compare across
 * panels. Pure, so it is tested without a DOM.
 */
export function scatterPanels(
  trials: readonly TrialRow[],
  columns: readonly ScatterColumn[],
  best: number | null,
  many = msg('trials'),
): { panels: ScatterPanel[]; top: string; bottom: string } {
  const ran = trials.filter(
    (t): t is TrialRow & { score: number } =>
      t.status === 'ok' && typeof t.score === 'number' && Number.isFinite(t.score),
  );
  const scores = ran.map((t) => t.score);
  const lo = Math.min(...scores);
  const hi = Math.max(...scores);
  const span = hi - lo || 1;
  const y = (s: number) => BOTTOM - ((s - lo) / span) * (BOTTOM - TOP);
  const panels: ScatterPanel[] = [];
  for (const c of columns) {
    const bounds = c.param?.bounds;
    if (!c.param || !Array.isArray(bounds) || bounds.length !== 2) continue;
    const dots: ScatterDot[] = [];
    for (const t of ran) {
      const pos = rangePosition(t.params[c.name], c.param);
      if (pos === null) continue;
      dots.push({
        key: String(t.trial_index),
        x: LEFT + pos * (RIGHT - LEFT),
        y: y(t.score),
        best: t.trial_index === best,
      });
    }
    if (!dots.length) continue;
    const low = settingText(bounds[0], c.param);
    const high = settingText(bounds[1], c.param);
    const bestTrial = ran.find((t) => t.trial_index === best);
    const label = c.label || settingLabel(c.name);
    const values = {
      setting: label.toLowerCase(),
      n: dots.length,
      many: t(many),
      lo: scoreText(lo),
      hi: scoreText(hi),
    };
    panels.push({
      name: c.name,
      title: t('{setting}, searched {low} to {high}', { setting: label, low, high }),
      summary: bestTrial
        ? t('Score against {setting}, {n} {many} from {lo} to {hi}, best at {best}.', {
            ...values,
            best: settingText(bestTrial.params[c.name], c.param),
          })
        : t('Score against {setting}, {n} {many} from {lo} to {hi}.', values),
      low,
      high,
      // the best dot last, so it draws on top
      dots: [...dots.filter((d) => !d.best), ...dots.filter((d) => d.best)],
    });
  }
  return {
    panels,
    top: scores.length ? scoreText(hi) : '',
    bottom: scores.length ? scoreText(lo) : '',
  };
}

/**
 * The "By setting" view of a lab run's trials: small multiples of score
 * against each tuned setting. No lines, no fit, no colour per setting;
 * the best trial is a filled dot with a ring. Each panel has a text
 * summary, and "Show as table" goes back to the table.
 */
@Component({
  selector: 'app-trial-scatter',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="grid">
      @for (p of view().panels; track p.name) {
        <figure class="panel">
          <figcaption>{{ p.title }}</figcaption>
          <svg viewBox="0 0 240 132" role="img" [attr.aria-label]="p.summary">
            <line class="axis" x1="42" y1="106" x2="232" y2="106" />
            <line class="axis" x1="42" y1="10" x2="42" y2="106" />
            <text class="tick" x="38" y="14" text-anchor="end">{{ view().top }}</text>
            <text class="tick" x="38" y="106" text-anchor="end">{{ view().bottom }}</text>
            <text class="tick" x="42" y="124" text-anchor="start">{{ p.low }}</text>
            <text class="tick" x="232" y="124" text-anchor="end">{{ p.high }}</text>
            @for (d of p.dots; track d.key) {
              @if (d.best) {
                <circle class="ring" [attr.cx]="d.x" [attr.cy]="d.y" r="5" />
                <circle class="dot best" [attr.cx]="d.x" [attr.cy]="d.y" r="2.75" />
                <text
                  class="best-label"
                  [attr.x]="d.x > 190 ? d.x - 8 : d.x + 8"
                  [attr.y]="d.y < 22 ? d.y + 10 : d.y - 5"
                  [attr.text-anchor]="d.x > 190 ? 'end' : 'start'"
                >
                  {{ 'Best' | t }}
                </text>
              } @else {
                <circle class="dot" [attr.cx]="d.x" [attr.cy]="d.y" r="2.4" />
              }
            }
          </svg>
        </figure>
      }
    </div>
    <p class="foot">
      <span class="muted">{{
        'Each dot is one of the {many}. Up is a higher {score}.'
          | t: { many: many() | t, score: scoreName() | t }
      }}</span>
      <button type="button" class="btn btn-ghost" (click)="showTable.emit()">
        {{ 'Show as table' | t }}
      </button>
    </p>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    .grid {
      display: grid;
      /* Three panels a row at most, and never narrower than the 240 units of
         the drawing: its 11px labels would shrink below the floor. */
      grid-template-columns: repeat(
        auto-fill,
        minmax(min(100%, max(240px, (100% - 2 * var(--space-5)) / 3)), 1fr)
      );
      gap: var(--space-4) var(--space-5);
    }
    .panel {
      margin: 0;
      padding-top: var(--space-2);
      border-top: 1px solid var(--rule);
    }
    figcaption {
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
    }
    svg {
      display: block;
      width: 100%;
      height: auto;
      overflow: visible;
    }
    .axis {
      stroke: var(--rule);
      stroke-width: 1;
    }
    .tick {
      fill: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
    }
    .dot {
      fill: color-mix(in srgb, var(--ink) 60%, transparent);
    }
    .dot.best {
      fill: var(--ink);
    }
    .ring {
      fill: none;
      stroke: var(--ink);
      stroke-width: 1.5;
    }
    .best-label {
      fill: var(--ink);
      font-family: var(--font-sans);
      font-size: var(--text-2xs);
      font-weight: var(--weight-semibold);
    }
    .foot {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      margin: var(--space-3) 0 0;
      font-size: var(--text-sm);
    }
    @include bp.phone {
      .foot .btn {
        width: 100%;
        min-height: var(--touch-min);
      }
    }
  `,
})
export class TrialScatter {
  readonly trials = input.required<readonly TrialRow[]>();
  readonly columns = input.required<readonly ScatterColumn[]>();
  readonly best = input<number | null>(null);
  readonly objectiveLabel = input<string | null>(null);
  /** What the dots are, after a count: "trials", "settings tried". */
  readonly many = input(msg('trials'));
  readonly showTable = output<void>();

  protected readonly view = computed(() =>
    scatterPanels(this.trials(), this.columns(), this.best(), this.many()),
  );
  protected readonly scoreName = computed(() => this.objectiveLabel() ?? msg('score'));
}

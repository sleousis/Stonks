import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  signal,
  untracked,
  viewChildren,
} from '@angular/core';
import { Router } from '@angular/router';

import type { ParameterInfo } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { glossaryUrl } from '../../core/help/glossary-path';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { HelpTip } from '../ui/help-tip';
import { Segmented, type SegmentOption } from '../ui/segmented';
import { TrialScatter } from './trial-scatter';
import {
  type ScoreBar,
  type SettingGroup,
  type SettingText,
  type TrialRow,
  TRIAL_WORDS,
  type TrialSort,
  type TrialWords,
  type TrialsData,
  bestTrialIndex,
  columnDigits,
  formatSetting,
  orderTrials,
  rangePosition,
  rangeWords,
  scoreBar,
  scoreNoteText,
  scoreText,
  searchedText,
  settingGroups,
  settingLabel,
} from './trial-settings';

/** Rows per page once a run has more trials than fit one screen. */
const PAGE_SIZE = 10;
/** Up to this many trials show on one page, with no pager. */
const ONE_PAGE = 20;
/** The "By setting" view needs this many scored trials. */
const SCATTER_MIN = 5;
/** At most one "New best" announcement this often. */
const ANNOUNCE_MS = 5000;

type View = 'table' | 'scatter';

interface TunedColumn {
  name: string;
  label: string;
  param: ParameterInfo | null;
  help: string;
  digits: number;
}

interface SettingCell {
  name: string;
  value: SettingText;
  /** 0..1 in the search range, or null. */
  position: number | null;
  /** What a screen reader hears after the value. */
  words: string;
}

interface ViewRow {
  trial: TrialRow;
  key: string;
  name: string;
  best: boolean;
  score: string;
  bar: ScoreBar | null;
  trades: string;
  outcome: 'Done' | 'Error';
  /** The card's second line: "18 trades, Done". */
  meta: string;
  cells: SettingCell[];
}

interface GroupView {
  label: string;
  items: { name: string; label: string; value: SettingText; tuned: boolean }[];
}

let nextId = 0;

/** The fixed columns' names in a sentence ("Sorted by score"). */
const SORT_WORDS: Readonly<Record<string, string>> = {
  score: msg('score'),
  trades: msg('trades'),
};

function sortLabel(key: string, label: string): string {
  const word = SORT_WORDS[key];
  return word ? t(word) : label;
}

/** "18 trades, Done", "1 trade, Done", or "Error" when the count is unknown. */
export function metaLine(row: TrialRow): string {
  const outcome = row.status === 'ok' ? t('Done') : t('Error');
  if (typeof row.n_trades !== 'number') return outcome;
  const n = formatNumber(row.n_trades, { digits: 0 });
  return row.n_trades === 1
    ? t('{n} trade, {outcome}', { n, outcome })
    : t('{n} trades, {outcome}', { n, outcome });
}

/**
 * A lab run's trials (docs/design/live-progress.md, section 5). The few
 * settings the search varied get a column each, with a mark for where the
 * value sits in its search range; the settings every trial shared show
 * once, above the table, in a closed group. The best trial is pinned
 * first, scores sort high to low, and a row opens to show all its settings.
 * A note explains scores that cannot be told apart (no trades, all equal).
 * On phones each trial is a card. Used by the lab page while a run tunes
 * and by a Lab history run.
 */
@Component({
  selector: 'app-trials-table',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgTemplateOutlet, HelpTip, Segmented, TrialScatter, TranslatePipe],
  templateUrl: './trials-table.html',
  styleUrl: './trials-table.scss',
})
export class TrialsTable {
  readonly data = input.required<TrialsData>();
  /** The run is still going: the best tag reads "Best so far", and a new best is announced. */
  readonly live = input(false);
  readonly caption = input(msg('Trials, best first'));
  /** What a row is called (Lab history says "setting tried", keeping "trial" for On trial). */
  readonly words = input<TrialWords>(TRIAL_WORDS);

  private readonly router = inject(Router, { optional: true });
  protected readonly id = `trials-${nextId++}`;

  protected readonly params = computed(
    () => new Map((this.data().parameters ?? []).map((p) => [p.name, p])),
  );
  protected readonly best = computed(() => bestTrialIndex(this.data()));
  protected readonly bestLabel = computed(() => (this.live() ? t('Best so far') : t('Best')));
  protected readonly objectiveLabel = computed(
    () => this.data().objective_label ?? this.data().objective ?? null,
  );
  protected readonly scoreHelpUrl = glossaryUrl('is_score');
  protected readonly scoreHelp = computed(() =>
    t("How {self} did on the train window, by the run's objective. Higher is better.", {
      self: this.words().self,
    }),
  );
  protected readonly tradesHelp = computed(() =>
    t('Trades {self} made in the train window.', { self: this.words().self }),
  );

  /** The tuned settings in spec order, each with its column digits. */
  protected readonly tuned = computed<TunedColumn[]>(() => {
    const data = this.data();
    const params = this.params();
    const names = data.tuned ?? [];
    return names.map((name) => {
      const param = params.get(name) ?? null;
      const values = data.trials.map((t) => t.params[name]);
      return {
        name,
        label: settingLabel(name),
        param,
        help: [param?.description ?? '', searchedText(param)].filter(Boolean).join(' '),
        digits: columnDigits(values, param),
      };
    });
  });

  protected readonly fixedGroups = computed<GroupView[]>(() => {
    const fixed = this.data().fixed ?? {};
    return this.groups(Object.keys(fixed), (name) => fixed[name], new Set());
  });
  protected readonly fixedCount = computed(() => Object.keys(this.data().fixed ?? {}).length);

  protected readonly note = computed(() =>
    scoreNoteText(this.data().score_note, this.data().trials, this.words()),
  );

  // ---- view and order ------------------------------------------------------------

  protected readonly viewOptions: readonly SegmentOption<View>[] = [
    { value: 'table', label: msg('Table') },
    { value: 'scatter', label: msg('By setting') },
  ];
  protected readonly view = signal<View>('table');
  /** "By setting" earns its place only with enough trials whose scores differ. */
  protected readonly canScatter = computed(() => {
    const scores = this.data()
      .trials.filter((t) => t.status === 'ok' && typeof t.score === 'number')
      .map((t) => t.score as number);
    const numeric = this.tuned().some((c) => rangePosition(c.param?.default, c.param) !== null);
    return scores.length >= SCATTER_MIN && new Set(scores).size > 1 && numeric;
  });
  protected readonly shownView = computed<View>(() => (this.canScatter() ? this.view() : 'table'));

  protected readonly sort = signal<TrialSort>({ key: 'score', dir: 'desc' });
  protected readonly ordered = computed(() =>
    orderTrials(this.data().trials, this.sort(), this.best()),
  );
  protected readonly paged = computed(() => this.data().trials.length > ONE_PAGE);
  protected readonly pageCount = computed(() =>
    this.paged() ? Math.ceil(this.data().trials.length / PAGE_SIZE) : 1,
  );
  protected readonly page = linkedSignal<number, number>({
    source: () => this.pageCount(),
    computation: (count, prev) => Math.min(prev?.value ?? 0, count - 1),
  });
  protected readonly rangeLabel = computed(() => {
    const total = this.data().trials.length;
    const start = this.page() * PAGE_SIZE + 1;
    return t('{start}–{end} of {total}', {
      start,
      end: Math.min(total, start + PAGE_SIZE - 1),
      total,
    });
  });

  private readonly scores = computed(() =>
    this.data()
      .trials.map((t) => t.score)
      .filter((s): s is number => typeof s === 'number' && Number.isFinite(s)),
  );

  protected readonly rows = computed<ViewRow[]>(() => {
    const ordered = this.ordered();
    const shown = this.paged()
      ? ordered.slice(this.page() * PAGE_SIZE, (this.page() + 1) * PAGE_SIZE)
      : ordered;
    const best = this.best();
    const scores = this.scores();
    const columns = this.tuned();
    const words = this.words();
    return shown.map((t) => ({
      trial: t,
      key: String(t.trial_index),
      name: words.name(t.trial_index + 1),
      best: t.trial_index === best,
      score: scoreText(t.status === 'ok' ? t.score : null),
      bar: t.status === 'ok' ? scoreBar(t.score, scores) : null,
      trades: typeof t.n_trades === 'number' ? formatNumber(t.n_trades, { digits: 0 }) : '–',
      outcome: t.status === 'ok' ? 'Done' : 'Error',
      meta: metaLine(t),
      cells: columns.map((c) => {
        const value = t.params[c.name];
        const position = rangePosition(value, c.param);
        return {
          name: c.name,
          value: formatSetting(value, c.param, c.digits),
          position,
          words: rangeWords(position),
        };
      }),
    }));
  });

  protected ariaSort(key: string): 'ascending' | 'descending' | null {
    const s = this.sort();
    return s.key === key ? (s.dir === 'asc' ? 'ascending' : 'descending') : null;
  }

  protected readonly sortMessage = signal('');

  /** Numbers sort high to low first, the trial number low to high. */
  protected toggleSort(key: string, label: string): void {
    const current = this.sort();
    const first: TrialSort['dir'] = key === 'trial' || key === 'outcome' ? 'asc' : 'desc';
    const dir: TrialSort['dir'] =
      current.key === key ? (current.dir === 'asc' ? 'desc' : 'asc') : first;
    this.sort.set({ key, dir });
    this.page.set(0);
    this.sortMessage.set(
      dir === 'asc'
        ? t('Sorted by {label}, ascending. The best stays first.', { label: sortLabel(key, label) })
        : t('Sorted by {label}, descending. The best stays first.', {
            label: sortLabel(key, label),
          }),
    );
  }

  protected goTo(page: number): void {
    this.page.set(Math.min(Math.max(0, page), this.pageCount() - 1));
    this.open.set(null);
  }

  // ---- opening a row ---------------------------------------------------------------

  protected readonly open = signal<string | null>(null);
  private readonly toggles = viewChildren<ElementRef<HTMLButtonElement>>('toggle');

  protected toggleRow(row: ViewRow): void {
    this.open.update((key) => (key === row.key ? null : row.key));
  }

  /** Esc closes the open row and puts focus back on its button. */
  protected close(row: ViewRow, event: Event): void {
    if (this.open() !== row.key) return;
    event.preventDefault();
    this.open.set(null);
    const button = this.toggles().find((b) => b.nativeElement.dataset['key'] === row.key);
    button?.nativeElement.focus();
  }

  protected detailId(row: ViewRow): string {
    return `${this.id}-detail-${row.key}`;
  }

  /** Every setting of one trial, by area; the tuned ones are marked. */
  protected detailGroups(row: ViewRow): GroupView[] {
    const params = this.data().parameters ?? [];
    const names = [
      ...params.map((p) => p.name).filter((n) => n in row.trial.params),
      ...Object.keys(row.trial.params).filter((n) => !this.params().has(n)),
    ];
    const digits = new Map(this.tuned().map((c) => [c.name, c.digits]));
    return this.groups(names, (name) => row.trial.params[name], new Set(digits.keys()), digits);
  }

  private groups(
    names: readonly string[],
    value: (name: string) => unknown,
    tuned: ReadonlySet<string>,
    digits: ReadonlyMap<string, number> = new Map(),
  ): GroupView[] {
    const params = this.params();
    return settingGroups(names, this.data().parameters ?? []).map((g: SettingGroup) => ({
      label: g.label,
      items: g.names.map((name) => ({
        name,
        label: settingLabel(name),
        value: formatSetting(value(name), params.get(name), digits.get(name)),
        tuned: tuned.has(name),
      })),
    }));
  }

  /** In-app navigation to the glossary, so the page does not reload. */
  protected openHelp(event: MouseEvent): void {
    if (!this.router || event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    void this.router.navigateByUrl(this.scoreHelpUrl);
  }

  // ---- announcing a new best ------------------------------------------------------------

  protected readonly announcement = signal('');
  private lastBest: number | null | undefined = undefined;
  private lastSaid = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      if (this.timer) clearTimeout(this.timer);
    });
    effect(() => {
      const best = this.best();
      const live = this.live();
      untracked(() => this.onBest(best, live));
    });
  }

  private onBest(best: number | null, live: boolean): void {
    const first = this.lastBest === undefined;
    if (best === this.lastBest) return;
    this.lastBest = best;
    if (first || !live || best === null) return;
    const wait = Math.max(0, this.lastSaid + ANNOUNCE_MS - Date.now());
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = null;
      const now = this.best();
      const trial = this.data().trials.find((t) => t.trial_index === now);
      if (!trial) return;
      this.lastSaid = Date.now();
      const name = this.words().ref(trial.trial_index + 1);
      this.announcement.set(
        t('New best: {name}, score {score}', { name, score: scoreText(trial.score) }),
      );
    }, wait);
  }
}
